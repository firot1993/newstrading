#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8765}"
PYTHON="${PYTHON:-$ROOT_DIR/.venv/bin/python}"

if [[ ! -x "$PYTHON" ]]; then
  echo "Python interpreter not found: $PYTHON" >&2
  echo 'Run: python -m venv .venv && .venv/bin/python -m pip install -e ".[dev]"' >&2
  exit 1
fi

if [[ "${1:-}" == "--install" ]]; then
  "$PYTHON" -m pip install -e ".[dev]"
  shift
fi

exec "$PYTHON" -m uvicorn app.main:app --host "$HOST" --port "$PORT" "$@"
