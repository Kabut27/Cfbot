"""boto3 client pool (thread-safe cached), thread offloading, locks, smart TTL cache + cache age."""
import time, asyncio, threading
import boto3
from botocore.config import Config
import storage

CLIENT_CFG = Config(retries={"max_attempts": 4, "mode": "standard"}, connect_timeout=5, read_timeout=25)
_pool_lock = threading.RLock()
_clients = {}
_locks = {}
_ttl = {}


def temp_client(svc, ak, sk, region="us-east-1"):
    return boto3.client(svc, aws_access_key_id=ak, aws_secret_access_key=sk,
                        region_name=region, config=CLIENT_CFG)


def client(uid, acc, svc="cloudfront", region="us-east-1"):
    key = (uid, acc, svc, region)
    with _pool_lock:
        c = _clients.get(key)
        if c is not None:
            return c
    ak, sk = storage.creds(uid, acc)
    c = temp_client(svc, ak, sk, region)
    with _pool_lock:
        existing = _clients.get(key)
        if existing is not None:
            return existing
        if len(_clients) >= 128:
            _clients.pop(next(iter(_clients)), None)
        _clients[key] = c
    return c


def forget(uid, acc=None):
    with _pool_lock:
        for k in [k for k in _clients if k[0] == uid and (acc is None or k[1] == acc)]:
            _clients.pop(k, None)
        for k in [k for k in _ttl if len(k) >= 2 and k[1] == uid and (acc is None or (len(k) >= 3 and k[2] == acc))]:
            _ttl.pop(k, None)


async def run(fn, *a, **k):
    return await asyncio.to_thread(fn, *a, **k)


def lock(key):
    lk = _locks.get(key)
    if lk is not None:
        return lk
    if len(_locks) > 256:
        for k in [k for k, v in list(_locks.items()) if not v.locked()]:
            _locks.pop(k, None)
    lk = asyncio.Lock()
    _locks[key] = lk
    return lk


async def gather_limited(coros, limit=8):
    sem = asyncio.Semaphore(limit)
    async def one(co):
        async with sem:
            return await co
    return await asyncio.gather(*(one(c) for c in coros))


async def cached(key, ttl, factory, force=False):
    if not force:
        with _pool_lock:
            v = _ttl.get(key)
            if v and time.monotonic() < v[2]:
                return v[1]
    val = await factory()
    now = time.monotonic()
    with _pool_lock:
        _ttl[key] = (now, val, now + ttl)
        if len(_ttl) > 256:
            for k in [k for k, (_, _, exp) in list(_ttl.items()) if now >= exp]:
                _ttl.pop(k, None)
            while len(_ttl) > 256:
                _ttl.pop(next(iter(_ttl)), None)
    return val


def cache_age(key):
    with _pool_lock:
        v = _ttl.get(key)
        return int(time.monotonic() - v[0]) if v else None


def invalidate(prefix):
    with _pool_lock:
        for k in [k for k in _ttl if k[:len(prefix)] == prefix]:
            _ttl.pop(k, None)


def clear_user_cache(uid):
    with _pool_lock:
        for k in [k for k in _ttl if len(k) >= 2 and k[1] == uid]:
            _ttl.pop(k, None)
