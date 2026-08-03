#!/bin/bash
# 整備済品チェック（毎時）
set -euo pipefail
cd /Users/yota/Documents/yotabot/mac_studio_watch
export TZ=Asia/Tokyo
export PATH="/usr/local/bin:/usr/bin:/bin:/opt/homebrew/bin:$PATH"
set -a
# shellcheck disable=SC1091
[ -f .env ] && . ./.env
[ -f /Users/yota/royalpop/.env ] && . /Users/yota/royalpop/.env
set +a
exec ./.venv/bin/python -u collect.py --refurb-only >> watch.log 2>> watch.err
