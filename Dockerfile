# The notetaker in one container.
#   docker build -t whatsapp-notetaker .
#   docker run --env-file .env -e DATABASE_PATH=/data/notetaker.db -p 8000:8000 -v notetaker-data:/data whatsapp-notetaker
# (-e wins over .env: only /data is writable in the container)
FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv

COPY pyproject.toml .
COPY app ./app
# Editable install keeps the page templates next to the code.
RUN pip install -e .

RUN useradd --create-home --uid 10001 notetaker && mkdir /data && chown notetaker /data
USER notetaker

# SQLite lives on a volume, so meetings and users survive a restart or redeploy.
ENV DATABASE_PATH=/data/notetaker.db \
    FORWARDED_ALLOW_IPS=*
VOLUME /data

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/health', timeout=3)"

# Hosts that pick the port set PORT; everywhere else it's 8000.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
