#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
exec python3 jeem_server.py serve --host "${HOST:-0.0.0.0}" --port "${PORT:-8002}" "$@"
