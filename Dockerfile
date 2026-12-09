# Stage 1: dashboard (needs web/src/ds/* present locally; see web/src/ds/README.md)
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --silent
COPY web/ ./
RUN npm run build

# Stage 2: pipeline + API
FROM python:3.12-slim
# rasterio/GDAL wheels need libexpat at runtime
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml ./
# dependencies in their own layer: it only rebuilds when pyproject.toml changes, so a code change
# never re-downloads the whole dependency set (an empty package stands in for the real source)
RUN mkdir -p src/wxp && touch src/wxp/__init__.py \
    && pip install --no-cache-dir --default-timeout=120 --retries 10 . && pip uninstall -y wxp
COPY src ./src
RUN pip install --no-cache-dir --no-deps .
COPY --from=web /web/dist ./web/dist
ENV WXP_DATA=/data WXP_ROOT=/app PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["wxp", "serve", "--host", "0.0.0.0", "--port", "8000"]
