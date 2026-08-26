#!/usr/bin/env bash
set -euo pipefail

PYTHON_BIN="$1"
SERVICE_SCRIPT="$2"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

cd "$ROOT_DIR"
exec "$PYTHON_BIN" -u "$SERVICE_SCRIPT"
