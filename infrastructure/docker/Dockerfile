# TradeGuard AI - backend image (API + interim UI + document extraction).
# Build context = repository root:  docker compose -f infrastructure/docker/docker-compose.yml up --build
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /repo
COPY configs ./configs
COPY apps/backend ./apps/backend
COPY apps/frontend/static ./apps/frontend/static
COPY datasets/synthetic ./datasets/synthetic
RUN pip install --no-cache-dir -e "./apps/backend[web,postgres,agent]"

RUN useradd --create-home --uid 10001 tradeguard && chown -R tradeguard /repo
USER tradeguard
WORKDIR /repo/apps/backend

ENV TG_REPO_ROOT=/repo \
    PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["sh", "-c", "python -m app serve --host 0.0.0.0 --port 8000 ${TG_SEED:+--seed}"]
