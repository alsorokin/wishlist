#!/bin/bash
# Server side of update.sh, run from the private upload directory.
set -euo pipefail
umask 022

printf '%s  checkpoint.tar.gz\n' "$1" | sha256sum --check -
base=/srv/checkpoint
state=/var/lib/checkpoint
version=$(date -u +%Y%m%d-%H%M%S)
release=$base/releases/$version
backup=$state/backup-$version.db
[[ -L $base/current && -f $state/checkpoint.db ]] || { echo "Expected an existing Checkpoint installation." >&2; exit 1; }
previous=$(readlink -e "$base/current")
origin=$(sed -n "s/^CHECKPOINT_ORIGIN=['\"]\\?\\([^'\"]*\\)['\"]\\?$/\\1/p" /etc/checkpoint.env)
[[ $origin == https://* ]] || { echo "Missing CHECKPOINT_ORIGIN in /etc/checkpoint.env" >&2; exit 1; }

mkdir "$release"
tar --no-same-owner -xzf checkpoint.tar.gz -C "$release"
cd "$previous/backend"
sudo -u checkpoint env PYTHONPATH="$previous/packages" WISHLIST_DB="$state/checkpoint.db" \
    /usr/bin/python3 -Bs -m app backup "$backup"
echo "Previous release: $previous"
echo "Database backup: $backup"

# A failed restart may already have migrated the database. Do not roll back code alone.
ln -s "$release" "$base/current-$version"
mv -Tf "$base/current-$version" "$base/current"
trap 'echo "Check the service logs before rollback: sudo journalctl -u checkpoint -n 50" >&2' ERR
systemctl restart checkpoint
/usr/bin/python3 -I - "$origin/api/session" <<'PY'
import json
import sys
import time
from urllib.request import urlopen

for attempt in range(10):
    try:
        with urlopen(sys.argv[1], timeout=4) as response:
            if json.load(response).get("hosted") is not True:
                raise ValueError("Not a hosted Checkpoint session")
        break
    except (OSError, ValueError, AttributeError) as error:
        if attempt == 9:
            sys.exit(f"HTTPS check failed: {error}")
        time.sleep(1)
PY
systemctl is-active --quiet checkpoint
echo "Deployed $release to $origin"
