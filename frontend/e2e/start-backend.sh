#!/usr/bin/env bash
# Boot the backend for the browser tests (`make e2e`) on a fresh, throwaway
# encrypted database, so the tests never touch the real dev DB in
# ~/Library/Application Support/FamilyOfficeRecon. The temp dir lives under
# $TMPDIR, which macOS cleans up on its own.
set -euo pipefail
PORT="${1:-8765}"
DATA_DIR="$(mktemp -d "${TMPDIR:-/tmp}/recon-e2e.XXXXXX")"
echo "e2e backend: port $PORT, data dir $DATA_DIR"
cd "$(dirname "$0")/../../backend"
export RECON_DATA_DIR="$DATA_DIR"
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
