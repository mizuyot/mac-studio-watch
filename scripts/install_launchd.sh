#!/bin/bash
# launchd 登録。plist のパスをこのマシンのホームに展開する。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HOME/Library/LaunchAgents"
mkdir -p "$DEST"
chmod +x "$ROOT/scripts/"*.sh

for name in com.yotabot.macstudio.refurb com.yotabot.macstudio.daily; do
  src="$ROOT/launchd/${name}.plist"
  dst="$DEST/${name}.plist"
  # テンプレの __ROOT__ を実パスに置換
  sed "s|__ROOT__|$ROOT|g" "$src" > "$dst"
  launchctl bootout "gui/$(id -u)/${name}" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$dst"
  launchctl enable "gui/$(id -u)/${name}" 2>/dev/null || true
  echo "loaded $name -> $dst"
done

echo "---"
launchctl list | grep macstudio || true
