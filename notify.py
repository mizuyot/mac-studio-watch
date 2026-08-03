#!/usr/bin/env python3
"""Discord Webhook 通知（コード直書き禁止・環境変数のみ）。"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Optional

from dotenv import load_dotenv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
load_dotenv(Path.home() / "royalpop" / ".env")
load_dotenv(Path("/Users/yota/royalpop/.env"))

WEBHOOK_ENVS = ("MACSTUDIO_DISCORD_WEBHOOK", "ROYALPOP_DISCORD_WEBHOOK")


def webhook_url() -> Optional[str]:
    for k in WEBHOOK_ENVS:
        url = (os.environ.get(k) or "").strip()
        if url:
            return url
    return None


def send_discord(content: str) -> bool:
    url = webhook_url()
    if not url:
        print(f"[notify] Webhook未設定 → スキップ: {content[:120]}")
        return False

    body = json.dumps(
        {"content": content, "allowed_mentions": {"parse": []}}
    ).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "macstudio-watch/1.0",
    }
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=20) as resp:
                if 200 <= int(getattr(resp, "status", 200) or 200) < 300:
                    print(f"[notify] 送信OK (attempt={attempt+1})")
                    return True
        except urllib.error.HTTPError as e:
            print(f"[notify] HTTPError {e.code} attempt={attempt+1}")
            if e.code == 429:
                time.sleep(2)
        except Exception as e:
            print(f"[notify] error attempt={attempt+1}: {e}")
        if attempt == 0:
            time.sleep(1.5)
    return False
