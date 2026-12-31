FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ backend/
RUN python -m compileall -q backend
COPY data/guide/ data/guide/
COPY data/inbox/ data/inbox/
COPY data/replies/ data/replies/
COPY data/recordings/ data/recordings/
COPY evals/results/ evals/results/
COPY --from=web /web/dist frontend/dist
COPY docker-entrypoint.sh /usr/local/bin/
RUN useradd --create-home app && mkdir -p /app/var && chmod +x /usr/local/bin/docker-entrypoint.sh
ENV PYTHONPATH=/app/backend HOST=0.0.0.0 PORT=8000 PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK CMD python -c "import os,urllib.request as u; u.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/api/session')"
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["python", "-m", "firstread"]
