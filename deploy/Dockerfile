FROM node:24-bookworm-slim AS frontend
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web/ ./
ENV NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_API_URL=""
RUN npm run export

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHON_DOTENV_DISABLED=1 UV_PROJECT_ENVIRONMENT=/opt/mimir-venv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN python -m pip install --no-cache-dir uv==0.13.9 \
    && uv sync --locked --no-dev --no-install-project --no-cache
COPY core/ core/
COPY services/ services/
COPY vibe_trade/ vibe_trade/
COPY skills/ skills/
COPY scripts/staging.py scripts/staging.py
COPY tests/fixtures/optimization_staging_synthetic.csv tests/fixtures/optimization_staging_synthetic.csv
COPY --from=frontend /web/out/ /app/apps/web/out/
USER 65532:65532
EXPOSE 8080
CMD ["/opt/mimir-venv/bin/python", "-m", "scripts.staging"]
