#!/bin/bash
# 全ソース収集 + HTML（7:00 / 19:00）。7時台は朝レポートも送信。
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
HOUR=$(date +%H)
EXTRA=()
if [ "$HOUR" = "07" ] || [ "$HOUR" = "08" ]; then
  EXTRA+=(--with-report)
fi
exec ./.venv/bin/python -u collect.py --once "${EXTRA[@]}" >> watch.log 2>> watch.err
