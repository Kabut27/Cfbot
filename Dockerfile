FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
RUN useradd -m -u 1000 bot && mkdir /data && chown bot:bot /data
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY src/ .
USER bot
ENV DATA_DIR=/data
VOLUME /data
HEALTHCHECK --interval=60s --timeout=5s --retries=3 CMD ["python", "-c", "import sys; sys.exit(0 if b'main.py' in open('/proc/1/cmdline','rb').read() else 1)"]
CMD ["python", "main.py"]
