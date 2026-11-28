# Plumbline API container (Python 3.12 slim + git, non-root, <512 MB RAM friendly)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000 \
    PLUMBLINE_DB=/data/plumbline.db

# Install git (required by hardened read-only fetcher) and ca-certificates only.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user and writable data directory.
RUN groupadd --system plumbline \
    && useradd --system --gid plumbline --create-home --home-dir /home/plumbline plumbline \
    && mkdir -p /app /data \
    && chown -R plumbline:plumbline /app /data

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --upgrade pip \
    && pip install --no-cache-dir .

USER plumbline

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/health', timeout=3)"

CMD ["sh", "-c", "uvicorn plumbline.api.asgi:app --host 0.0.0.0 --port ${PORT:-8000}"]
