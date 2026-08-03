#!/bin/bash
# launchd 登録（再実行で上書きロード）
set -euo pipefail
ROOT=/Users/yota/Documents/yotabot/mac_studio_watch
DEST="$HOME/Library/LaunchAgents"
mkdir -p "$DEST"
chmod +x "$ROOT/scripts/"*.sh

for name in com.yotabot.macstudio.refurb com.yotabot.macstudio.daily; do
  src="$ROOT/launchd/${name}.plist"
  dst="$DEST/${name}.plist"
  cp "$src" "$dst"
  launchctl bootout "gui/$(id -u)/${name}" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$dst"
  launchctl enable "gui/$(id -u)/${name}" 2>/dev/null || true
  echo "loaded $name"
done

echo "---"
launchctl list | grep macstudio || true
