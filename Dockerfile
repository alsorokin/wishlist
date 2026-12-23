FROM docker.io/library/node:24-bookworm-slim AS ui
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:0.13.12 AS uv
FROM docker.io/library/python:3.14-slim-bookworm
WORKDIR /srv/backend
COPY --from=uv /uv /usr/local/bin/uv
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-cache
COPY backend/ ./
COPY --from=ui /build/dist /srv/frontend/dist
ENV WISHLIST_DB=/data/checkpoint.db PYTHONDONTWRITEBYTECODE=1
USER 1000:1000
ENTRYPOINT ["/srv/backend/.venv/bin/python", "-m", "app"]
CMD ["serve", "--container"]
