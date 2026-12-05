# Paper-trading bot + dashboard in one image.
# Stage 1 builds the React dashboard; stage 2 is the Python runtime that serves it.

FROM node:24-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
LABEL project=aethermind-bot
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
# libgomp1: OpenMP runtime needed by lightgbm
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt ./
RUN pip install -r requirements.txt
COPY backend/ backend/
COPY config/ config/
COPY --from=frontend /build/dist frontend/dist

# Run as an unprivileged user; the SQLite ledger lives in /app/data (a mounted volume).
RUN useradd --create-home --uid 1000 bot && mkdir -p data && chown -R bot:bot /app
USER bot

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1
CMD ["python", "-m", "backend.app.main", "--host", "0.0.0.0", "--port", "8000"]
