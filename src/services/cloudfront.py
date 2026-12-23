"""CloudFront, ACM, WAF & FreeTier/Account service helpers (blocking boto3 calls)."""
import os, re, json, time, uuid, glob, datetime as dt
from botocore.exceptions import ClientError
import config
from core import aws

PROTOS = ["http-only", "https-only", "match-viewer"]
VIEWER = {"r": "redirect-to-https", "h": "https-only", "a": "allow-all"}
PRICES = ["PriceClass_All", "PriceClass_200", "PriceClass_100"]
HTTPV = ["http2and3", "http2", "http1.1"]
METHODS = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]


# ---------- reads ----------
def all_dists(cl):
    out = []
    for pg in cl.get_paginator("list_distributions").paginate():
        out += pg.get("DistributionList", {}).get("Items", []) or []
    return out


def get(cl, did):
    r = cl.get_distribution(Id=did)
    return r["Distribution"], r["ETag"]


def dlabel(d):
    return d.get("Comment") or (d.get("Aliases", {}).get("Items") or [d["DomainName"]])[0]


# ---------- backups (last N per distribution, chmod 600) ----------
def _backup(did, cfg):
    os.makedirs(config.BACKUPS, mode=0o700, exist_ok=True)
    path = os.path.join(config.BACKUPS, f"{did}-{int(time.time() * 1000)}.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2, default=str)
    for old in sorted(glob.glob(os.path.join(config.BACKUPS, f"{did}-*.json")))[:-config.KEEP_BACKUPS]:
        try: os.remove(old)
        except OSError: pass
    return path


def list_backups(did):
    files = sorted(glob.glob(os.path.join(config.BACKUPS, f"{did}-*.json")), reverse=True)
    out = []
    for f in files:
        m = re.search(r"-(\d+)\.json$", f)
        if m:
            out.append((int(m.group(1)) / 1000, f))
    return out


def mutate(cl, did, fn):
    """get config -> backup -> fn(cfg) -> update (optimistic concurrency via ETag)."""
    r = cl.get_distribution_config(Id=did)
    cfg = r["DistributionConfig"]
    _backup(did, cfg)
    fn(cfg)
    return cl.update_distribution(Id=did, IfMatch=r["ETag"], DistributionConfig=cfg)["Distribution"]


def backup_cfg(did, cfg):
    return _backup(did, cfg)


def restore(cl, did, path):
    real = os.path.realpath(path)
    if not real.startswith(os.path.realpath(config.BACKUPS) + os.sep) or not os.path.basename(real).startswith(did + "-"):
        raise ValueError("Backup si sahihi kwa distribution hii.")
    with open(real) as f:
        old = json.load(f)
    return mutate(cl, did, lambda cfg: (cfg.clear(), cfg.update(old)))


def clone_dist(cl, did, new_label):
    cfg = cl.get_distribution_config(Id=did)["DistributionConfig"]
    cfg["CallerReference"] = f"{time.time_ns()}-{uuid.uuid4().hex[:8]}"
    cfg["Comment"] = (new_label or did)[:128]
    cfg["Aliases"] = {"Quantity": 0}
    cfg["ViewerCertificate"] = {"CloudFrontDefaultCertificate": True, "MinimumProtocolVersion": "TLSv1"}
    return cl.create_distribution(DistributionConfig=cfg)["Distribution"]["Id"]


def month_invalidations(cl, did, max_pages=10):
    now = dt.datetime.now(dt.timezone.utc)
    start_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    recent = []
    m_cnt = 0
    marker = None
    truncated = False
    for pg_i in range(max_pages):
        kw = {"DistributionId": did, "MaxItems": "50"}
        if marker:
            kw["Marker"] = marker
        inv = cl.list_invalidations(**kw).get("InvalidationList", {})
        items = inv.get("Items", []) or []
        if pg_i == 0:
            recent = items[:5]
        m_cnt += sum(1 for i in items if i["CreateTime"] >= start_month)
        if not inv.get("IsTruncated") or not inv.get("NextMarker"):
            break
        if items and items[-1]["CreateTime"] < start_month:
            break
        marker = inv["NextMarker"]
    else:
        truncated = True
    return m_cnt, recent, truncated


# ---------- config helpers ----------
def origins(cfg): return cfg["Origins"]["Items"]

def origin_group_info(cfg):
    groups = cfg.get("OriginGroups", {}).get("Items") or []
    if not groups:
        return None
    target_id = cfg.get("DefaultCacheBehavior", {}).get("TargetOriginId", "")
    grp = next((g for g in groups if g["Id"] == target_id), groups[0])
    members = [m["OriginId"] for m in (grp.get("Members", {}).get("Items") or [])]
    codes = list(grp.get("FailoverCriteria", {}).get("StatusCodes", {}).get("Items") or [])
    return {
        "id": grp["Id"],
        "primary_id": members[0] if members else "",
        "backup_id": members[1] if len(members) > 1 else "",
        "members": members,
        "codes": codes,
        "active": grp["Id"] == target_id,
    }


def enable_origin_group(cfg, primary_oid, backup_oid, status_codes=(500, 502, 503, 504)):
    valid_ids = {o["Id"] for o in origins(cfg)}
    if primary_oid not in valid_ids or backup_oid not in valid_ids:
        raise ValueError("Origin moja au zote mbili hazipo tena.")
    if primary_oid == backup_oid:
        raise ValueError("Chagua origins mbili tofauti kwa failover.")
    cur_og = origin_group_info(cfg)
    gid = cur_og["id"] if (cur_og and cur_og["active"]) else "og-failover"
    codes = sorted({int(c) for c in status_codes})
    grp = {
        "Id": gid,
        "FailoverCriteria": {"StatusCodes": {"Quantity": len(codes), "Items": codes}},
        "Members": {"Quantity": 2, "Items": [{"OriginId": primary_oid}, {"OriginId": backup_oid}]},
    }
    others = [g for g in (cfg.get("OriginGroups", {}).get("Items") or []) if g["Id"] != gid]
    items = others + [grp]
    cfg["OriginGroups"] = {"Quantity": len(items), "Items": items}
    cfg["DefaultCacheBehavior"]["TargetOriginId"] = gid


def swap_origin_group(cfg):
    og = origin_group_info(cfg)
    if not og or len(og["members"]) < 2:
        raise ValueError("Hakuna Origin Group yenye origins 2 ya kubadilisha.")
    enable_origin_group(cfg, og["backup_id"], og["primary_id"], og["codes"] or (500, 502, 503, 504))


def disable_origin_group(cfg):
    og = origin_group_info(cfg)
    if not og:
        raise ValueError("Hakuna Origin Group iliyowashwa.")
    gid = og["id"]
    fallback_oid = og["primary_id"] or origins(cfg)[0]["Id"]
    for b in behaviors(cfg):
        if b.get("TargetOriginId") == gid:
            b["TargetOriginId"] = fallback_oid
    others = [g for g in (cfg.get("OriginGroups", {}).get("Items") or []) if g["Id"] != gid]
    if others:
        cfg["OriginGroups"] = {"Quantity": len(others), "Items": others}
    else:
        cfg["OriginGroups"] = {"Quantity": 0}


def active_origin(cfg):
    items = origins(cfg)
    active_oid = cfg.get("DefaultCacheBehavior", {}).get("TargetOriginId", "")
    og = origin_group_info(cfg)
    if og and og["id"] == active_oid and og["primary_id"]:
        found = next((x for x in items if x["Id"] == og["primary_id"]), None)
        if found:
            return found
    return next((x for x in items if x["Id"] == active_oid), items[0])

def origin_at(cfg, i):
    items = origins(cfg)
    if i < 0: i = len(items) + i
    if not 0 <= i < len(items):
        raise ValueError("Origin hiyo haipo tena.")
    return items[i]

def custom_of(o):
    co = o.get("CustomOriginConfig")
    if not co:
        raise ValueError("Origin hii ni S3/nyingine: port na protocol hazihaririwi hapa.")
    return co

def eff_port(co):
    p = co.get("OriginProtocolPolicy", "http-only")
    if p == "http-only": return co.get("HTTPPort", 80)
    if p == "https-only": return co.get("HTTPSPort", 443)
    return f"{co.get('HTTPPort', 80)}/{co.get('HTTPSPort', 443)}"

def add_backup_origin(cfg, domain, http_port, https_port=443, proto="http-only"):
    existing = {o["Id"] for o in cfg["Origins"]["Items"]}
    oid = f"origin-{uuid.uuid4().hex[:8]}"
    while oid in existing:
        oid = f"origin-{uuid.uuid4().hex[:8]}"
    cfg["Origins"]["Items"].append({
        "Id": oid,
        "DomainName": domain,
        "CustomHeaders": {"Quantity": 0},
        "CustomOriginConfig": {
            "HTTPPort": int(http_port),
            "HTTPSPort": int(https_port),
            "OriginProtocolPolicy": proto,
            "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]},
            "OriginReadTimeout": 60,
            "OriginKeepaliveTimeout": 60,
        },
    })
    cfg["Origins"]["Quantity"] = len(cfg["Origins"]["Items"])

def del_origin(cfg, i):
    items = cfg["Origins"]["Items"]
    if len(items) <= 1:
        raise ValueError("Huwezi kufuta origin ya pekee.")
    if i < 0:
        i = len(items) + i
    if not 0 <= i < len(items):
        raise ValueError("Origin hiyo haipo tena.")
    oid = items[i]["Id"]
    if any(b.get("TargetOriginId") == oid for b in behaviors(cfg)):
        raise ValueError("Huwezi kufuta origin inayotumika na Cache Behavior. Badili target kwanza.")
    for grp in (cfg.get("OriginGroups", {}).get("Items") or []):
        if any(m.get("OriginId") == oid for m in (grp.get("Members", {}).get("Items") or [])):
            raise ValueError("Huwezi kufuta origin iliyomo kwenye Origin Group.")
    items.pop(i)
    cfg["Origins"]["Quantity"] = len(items)

def set_active_origin(cfg, i):
    target = origin_at(cfg, i)
    og = origin_group_info(cfg)
    if og and og["active"]:
        if target["Id"] == og["primary_id"]:
            return
        backup = og["primary_id"] if target["Id"] == og["backup_id"] else (og["backup_id"] or og["primary_id"])
        enable_origin_group(cfg, target["Id"], backup, og["codes"] or (500, 502, 503, 504))
        return
    cfg["DefaultCacheBehavior"]["TargetOriginId"] = target["Id"]

def set_header(cfg, i, name, value):
    o = origin_at(cfg, i)
    ch = o.setdefault("CustomHeaders", {"Quantity": 0, "Items": []})
    items = [x for x in ch.get("Items", []) if x["HeaderName"].lower() != name.lower()]
    items.append({"HeaderName": name, "HeaderValue": value})
    o["CustomHeaders"] = {"Quantity": len(items), "Items": items}

def clear_headers(cfg, i):
    origin_at(cfg, i)["CustomHeaders"] = {"Quantity": 0}

def behaviors(cfg):
    return [cfg["DefaultCacheBehavior"]] + (cfg.get("CacheBehaviors", {}).get("Items") or [])

def set_viewer(cfg, code):
    for b in behaviors(cfg): b["ViewerProtocolPolicy"] = VIEWER[code]

def viewer_code(cfg):
    inv = {v: k for k, v in VIEWER.items()}
    return inv.get(cfg["DefaultCacheBehavior"].get("ViewerProtocolPolicy"), "r")

def cache_kind(cfg):
    ids = {b.get("CachePolicyId") for b in behaviors(cfg)}
    if ids == {config.CACHING_DISABLED}: return "d"
    if ids == {config.CACHING_OPTIMIZED}: return "o"
    return "x"

def set_cache(cfg, kind):
    pid = config.CACHING_DISABLED if kind == "d" else config.CACHING_OPTIMIZED
    for b in behaviors(cfg):
        b["CachePolicyId"] = pid
        for k in ("ForwardedValues", "MinTTL", "DefaultTTL", "MaxTTL"):
            b.pop(k, None)
        if kind == "d":
            b["Compress"] = False
            b.setdefault("OriginRequestPolicyId", config.ALL_VIEWER)

def set_compress(cfg, on):
    if on and cache_kind(cfg) != "o":
        raise ValueError("Compression inahitaji cache policy ya CachingOptimized (Settings → Cache).")
    for b in behaviors(cfg): b["Compress"] = on

def set_geo(cfg, mode, codes=None):
    uniq = list(dict.fromkeys(codes or []))
    if mode == "none" or not uniq:
        cfg["Restrictions"] = {"GeoRestriction": {"RestrictionType": "none", "Quantity": 0}}
    else:
        cfg["Restrictions"] = {"GeoRestriction": {"RestrictionType": mode, "Quantity": len(uniq), "Items": uniq}}

def aliases(cfg): return cfg.get("Aliases", {}).get("Items") or []

def set_aliases(cfg, doms, arn):
    uniq = list(dict.fromkeys(doms))
    cfg["Aliases"] = {"Quantity": len(uniq), "Items": uniq}
    cfg["ViewerCertificate"] = {"ACMCertificateArn": arn, "SSLSupportMethod": "sni-only",
                                "MinimumProtocolVersion": "TLSv1.2_2021"}

def clear_aliases(cfg):
    cfg["Aliases"] = {"Quantity": 0}
    cfg["ViewerCertificate"] = {"CloudFrontDefaultCertificate": True, "MinimumProtocolVersion": "TLSv1"}

ERROR_CODES_5XX = (500, 502, 503, 504)
ERR_TTL_CHOICES = [None, 0, 5, 10]


def get_err_ttl(cfg):
    items = cfg.get("CustomErrorResponses", {}).get("Items") or []
    found = {int(x["ErrorCode"]): x.get("ErrorCachingMinTTL") for x in items if int(x["ErrorCode"]) in ERROR_CODES_5XX}
    if not found:
        return None
    vals = set(found.values())
    return next(iter(vals)) if len(vals) == 1 else "mixed"


def set_err_ttl(cfg, ttl_sec):
    items = list(cfg.get("CustomErrorResponses", {}).get("Items") or [])
    by_code = {int(x["ErrorCode"]): dict(x) for x in items}
    if ttl_sec is None:
        for code in ERROR_CODES_5XX:
            entry = by_code.get(code)
            if entry and not entry.get("ResponsePagePath") and not entry.get("ResponseCode"):
                by_code.pop(code, None)
    else:
        ttl = max(0, int(ttl_sec))
        for code in ERROR_CODES_5XX:
            entry = by_code.get(code, {"ErrorCode": code})
            entry["ErrorCachingMinTTL"] = ttl
            by_code[code] = entry
    new_items = [by_code[k] for k in sorted(by_code)]
    if new_items:
        cfg["CustomErrorResponses"] = {"Quantity": len(new_items), "Items": new_items}
    else:
        cfg["CustomErrorResponses"] = {"Quantity": 0}


def has_acm_cert(cfg):
    return bool((cfg.get("ViewerCertificate") or {}).get("ACMCertificateArn"))


def tls_min_version(cfg):
    return (cfg.get("ViewerCertificate") or {}).get("MinimumProtocolVersion", "TLSv1")


def set_tls_min(cfg, version="TLSv1.2_2021"):
    if not has_acm_cert(cfg):
        raise ValueError("TLSv1.2_2021 inahitaji cheti cha ACM (Default cert inatumia TLSv1 pekee).")
    cfg["ViewerCertificate"]["MinimumProtocolVersion"] = version


def diff_cfgs(old_cfg, new_cfg):
    """Returns concise human-readable list of differences from old_cfg -> new_cfg."""
    diffs = []

    def _chk(label, a, b):
        if a != b:
            diffs.append(f"{label}: {a} → {b}")

    _chk("Status", "ON" if old_cfg.get("Enabled") else "OFF", "ON" if new_cfg.get("Enabled") else "OFF")
    _chk("Label", old_cfg.get("Comment") or "—", new_cfg.get("Comment") or "—")
    _chk("Target", old_cfg.get("DefaultCacheBehavior", {}).get("TargetOriginId", "—"),
         new_cfg.get("DefaultCacheBehavior", {}).get("TargetOriginId", "—"))

    def _om(c):
        out = {}
        for o in (c.get("Origins", {}).get("Items") or []):
            co = o.get("CustomOriginConfig") or {}
            hdr_n = len(o.get("CustomHeaders", {}).get("Items") or [])
            out[o["Id"]] = (
                o.get("DomainName", ""),
                co.get("OriginProtocolPolicy", "S3"),
                co.get("HTTPPort"),
                co.get("HTTPSPort"),
                co.get("OriginReadTimeout"),
                hdr_n,
            )
        return out

    om_old, om_new = _om(old_cfg), _om(new_cfg)
    for oid in sorted(set(om_old) | set(om_new)):
        if oid not in om_old:
            diffs.append(f"Origin +: {oid} ({om_new[oid][0]})")
        elif oid not in om_new:
            diffs.append(f"Origin -: {oid} ({om_old[oid][0]})")
        elif om_old[oid] != om_new[oid]:
            a, b = om_old[oid], om_new[oid]
            parts = []
            if a[0] != b[0]: parts.append(f"dom {a[0]}→{b[0]}")
            if a[1] != b[1]: parts.append(f"proto {a[1]}→{b[1]}")
            if a[2] != b[2]: parts.append(f"http {a[2]}→{b[2]}")
            if a[3] != b[3]: parts.append(f"https {a[3]}→{b[3]}")
            if a[4] != b[4]: parts.append(f"timeout {a[4]}→{b[4]}s")
            if a[5] != b[5]: parts.append(f"headers {a[5]}→{b[5]}")
            diffs.append(f"Origin {oid}: " + ", ".join(parts))

    def _og_s(c):
        og = origin_group_info(c)
        if not og:
            return "OFF"
        return f"{og['primary_id']}→{og['backup_id']} ({','.join(map(str, og['codes']))})"

    _chk("Origin Group", _og_s(old_cfg), _og_s(new_cfg))
    ck_map = {"d": "Disabled", "o": "Optimized", "x": "Custom"}
    _chk("Cache", ck_map.get(cache_kind(old_cfg), "Custom"), ck_map.get(cache_kind(new_cfg), "Custom"))
    _chk("Viewer Proto", VIEWER.get(viewer_code(old_cfg), "?"), VIEWER.get(viewer_code(new_cfg), "?"))
    _chk("Compress", bool(old_cfg.get("DefaultCacheBehavior", {}).get("Compress")),
         bool(new_cfg.get("DefaultCacheBehavior", {}).get("Compress")))
    _chk("HTTP", old_cfg.get("HttpVersion", "—"), new_cfg.get("HttpVersion", "—"))
    _chk("IPv6", bool(old_cfg.get("IsIPV6Enabled")), bool(new_cfg.get("IsIPV6Enabled")))
    _chk("Price Class", old_cfg.get("PriceClass", "—").replace("PriceClass_", ""),
         new_cfg.get("PriceClass", "—").replace("PriceClass_", ""))
    _chk("Aliases", ",".join(aliases(old_cfg)) or "none", ",".join(aliases(new_cfg)) or "none")

    def _geo_s(c):
        g = c.get("Restrictions", {}).get("GeoRestriction", {})
        t = g.get("RestrictionType", "none")
        its = ",".join(g.get("Items") or [])
        return f"{t}({its})" if its else t

    _chk("Geo", _geo_s(old_cfg), _geo_s(new_cfg))
    _chk("WAF", (old_cfg.get("WebACLId") or "none").split("/")[-1],
         (new_cfg.get("WebACLId") or "none").split("/")[-1])
    _chk("Err TTL (5xx)", str(get_err_ttl(old_cfg) if get_err_ttl(old_cfg) is not None else "default"),
         str(get_err_ttl(new_cfg) if get_err_ttl(new_cfg) is not None else "default"))
    _chk("TLS Min", tls_min_version(old_cfg), tls_min_version(new_cfg))
    return diffs


def build_cfg(origin, port, label):
    return {
        "CallerReference": f"{time.time_ns()}-{uuid.uuid4().hex[:8]}", "Comment": label[:128], "Enabled": True,
        "Origins": {"Quantity": 1, "Items": [{
            "Id": "origin-1", "DomainName": origin,
            "CustomHeaders": {"Quantity": 0},
            "CustomOriginConfig": {
                "HTTPPort": port, "HTTPSPort": 443, "OriginProtocolPolicy": "http-only",
                "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]},
                "OriginReadTimeout": 60, "OriginKeepaliveTimeout": 60}}]},
        "DefaultCacheBehavior": {
            "TargetOriginId": "origin-1", "ViewerProtocolPolicy": "redirect-to-https",
            "AllowedMethods": {"Quantity": 7, "Items": METHODS,
                               "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]}},
            "CachePolicyId": config.CACHING_DISABLED, "OriginRequestPolicyId": config.ALL_VIEWER,
            "Compress": False},
        "HttpVersion": "http2and3", "IsIPV6Enabled": True, "PriceClass": "PriceClass_All"}


# ---------- ACM & WAF ----------
def list_certs(acm):
    def _all(status):
        out = []
        for pg in acm.get_paginator("list_certificates").paginate(CertificateStatuses=[status]):
            out.extend(pg.get("CertificateSummaryList", []) or [])
        return out
    return _all("ISSUED"), _all("PENDING_VALIDATION")

def request_cert(acm, domain):
    arn = acm.request_certificate(DomainName=domain, ValidationMethod="DNS")["CertificateArn"]
    rec = None
    for _ in range(6):
        time.sleep(2)
        opts = acm.describe_certificate(CertificateArn=arn)["Certificate"].get("DomainValidationOptions") or [{}]
        rec = opts[0].get("ResourceRecord")
        if rec: break
    return arn, rec

def list_waf_acls(waf_cl, max_pages=5):
    out, marker = [], None
    for _ in range(max_pages):
        kw = {"Scope": "CLOUDFRONT", "Limit": 100}
        if marker:
            kw["NextMarker"] = marker
        r = waf_cl.list_web_acls(**kw)
        out.extend(r.get("WebACLs", []) or [])
        marker = r.get("NextMarker")
        if not marker or not r.get("WebACLs"):
            break
    return out


# ---------- Account Creation Date & AWS Free Tier Billing API ----------
def calc_ft_expiry(opened_at, ft_months=12):
    if not opened_at:
        return None
    try:
        start_dt = dt.datetime.strptime(opened_at[:10], "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None
    total_days = 365 if ft_months == 12 else int(round(ft_months * 30.4375))
    end_dt = start_dt + dt.timedelta(days=total_days)
    now = dt.datetime.now(dt.timezone.utc)
    days_left = (end_dt.date() - now.date()).days
    days_used = max(0, (now.date() - start_dt.date()).days)
    if days_left <= 0:
        badge, status = "🔴", "IMEKWISHA"
    elif days_left <= 30:
        badge, status = "🟡", "KARIBU KUISHA"
    else:
        badge, status = "🟢", "ACTIVE"
    return {
        "start": start_dt.strftime("%Y-%m-%d"),
        "end": end_dt.strftime("%Y-%m-%d"),
        "total_days": total_days,
        "days_used": min(total_days, days_used),
        "days_left": days_left,
        "months": ft_months,
        "badge": badge,
        "status": status,
    }


def try_account_created_date(ak, sk):
    try:
        cl = aws.temp_client("account", ak, sk, "us-east-1")
        r = cl.get_account_information()
        d = r.get("AccountCreatedDate")
        if isinstance(d, dt.datetime):
            return d.strftime("%Y-%m-%d")
        if isinstance(d, str) and len(d) >= 10:
            return d[:10]
    except Exception:
        pass
    return ""


def try_freetier_api(ak, sk):
    try:
        cl = aws.temp_client("freetier", ak, sk, "us-east-1")
        items, tok = [], None
        for _ in range(3):
            kw = {"nextToken": tok} if tok else {}
            r = cl.get_free_tier_usage(**kw)
            items.extend(r.get("freeTierUsages", []) or [])
            tok = r.get("nextToken")
            if not tok:
                break
        return items, ""
    except ClientError as e:
        code = e.response["Error"]["Code"]
        return (None, "denied") if code in ("AccessDeniedException", "UnauthorizedOperation") else (None, code)
    except Exception as e:
        return None, type(e).__name__
