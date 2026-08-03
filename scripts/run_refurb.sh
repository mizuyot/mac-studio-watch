#!/bin/bash
# 整備済品チェック（毎時）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export TZ=Asia/Tokyo
export PATH="/usr/local/bin:/usr/bin:/bin:/opt/homebrew/bin:$PATH"
set -a
# shellcheck disable=SC1091
[ -f .env ] && . ./.env
[ -f "$HOME/royalpop/.env" ] && . "$HOME/royalpop/.env"
set +a
exec ./.venv/bin/python -u collect.py --refurb-only >> watch.log 2>> watch.err
