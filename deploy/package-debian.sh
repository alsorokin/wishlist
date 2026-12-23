#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p dist
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
release="$work/release"
mkdir -p "$release/backend" "$release/frontend"

(cd frontend && npm ci && npm run build)
cp -r frontend/dist "$release/frontend/"
cp -r backend/{app,migrations,alembic.ini} "$release/backend/"
cp deploy/checkpoint.service "$release/"
uv export --directory backend --locked --no-dev --no-emit-project > "$work/requirements.txt"
uv pip install --target "$release/packages" --python-version 3.13 \
    --python-platform x86_64-manylinux_2_40 --only-binary :all: --require-hashes \
    --link-mode copy -r "$work/requirements.txt"

tar --exclude='__pycache__' --exclude='*.pyc' -C "$release" \
    -czf "$work/checkpoint.tar.gz" backend frontend packages checkpoint.service
mv "$work/checkpoint.tar.gz" dist/checkpoint.tar.gz
sha256sum dist/checkpoint.tar.gz
