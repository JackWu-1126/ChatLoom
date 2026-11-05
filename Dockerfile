# ChatLoom: dashboard (Vite build) + API (FastAPI) in one image.

FROM node:22-alpine AS dashboard
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    # Migrations run once in the start command below, not in every worker.
    CHATLOOM_AUTO_MIGRATE=0 \
    WEB_CONCURRENCY=2
WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ ./
COPY --from=dashboard /app/frontend/dist /app/frontend/dist
RUN useradd --system --home /app app && chown -R app /app
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"
# Every worker also runs the journey scheduler; runs are claimed with SKIP LOCKED, so nothing is sent twice.
CMD ["sh", "-c", "python -c 'from app.db import prepare_database; prepare_database()' && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${WEB_CONCURRENCY} --proxy-headers --forwarded-allow-ips='*'"]
