#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

host=${1:-${CHECKPOINT_HOST:-}}
if [[ $# -gt 1 || -z $host || $host == -* ]]; then
    echo "Usage: ./deploy/update.sh [user@]host  (or set CHECKPOINT_HOST)" >&2
    exit 2
fi

./deploy/package-debian.sh
read -r checksum _ < <(sha256sum dist/checkpoint.tar.gz)

# Upload separately so the activation connection has a terminal for sudo.
echo "Uploading Checkpoint to $host..."
stage=$(tar -cf - -C dist checkpoint.tar.gz -C ../deploy activate.sh | ssh "$host" '
    set -eu
    dir=$(mktemp -d /tmp/checkpoint.XXXXXXXXXX)
    if ! tar -xf - -C "$dir"; then
        rm -f "$dir/checkpoint.tar.gz" "$dir/activate.sh"
        rmdir "$dir"
        exit 1
    fi
    echo "$dir"
')
[[ $stage =~ ^/tmp/checkpoint\.[a-zA-Z0-9]{10}$ ]] || { echo "Invalid staging path" >&2; exit 1; }

ssh -t "$host" "
    cd '$stage' || exit 1
    trap 'rm -f checkpoint.tar.gz activate.sh; rmdir \"$stage\"' EXIT
    sudo flock -n -E 75 /run/checkpoint-update.lock /bin/bash ./activate.sh '$checksum' || {
        code=\$?
        if [ \"\$code\" = 75 ]; then echo 'Another Checkpoint update is running.' >&2; fi
        exit \"\$code\"
    }
"
