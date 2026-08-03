#!/usr/bin/env python3
"""HTTP 共通: robots.txt・UA・間隔・リトライ。"""
from __future__ import annotations

import random
import time
import urllib.parse
import urllib.robotparser
from typing import Optional

import requests

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
MIN_INTERVAL_SEC = 5.0
MAX_RETRIES = 2

_last_request_at: float = 0.0
_robots_cache: dict[str, urllib.robotparser.RobotFileParser] = {}


def _throttle() -> None:
    global _last_request_at
    now = time.monotonic()
    wait = MIN_INTERVAL_SEC - (now - _last_request_at)
    if wait > 0:
        time.sleep(wait + random.uniform(0.1, 0.6))
    _last_request_at = time.monotonic()


def robots_allowed(url: str, user_agent: str = UA) -> bool:
    """robots.txt を確認。取得失敗時は安全側で False。"""
    try:
        parts = urllib.parse.urlparse(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in _robots_cache:
            rp = urllib.robotparser.RobotFileParser()
            robots_url = urllib.parse.urljoin(base, "/robots.txt")
            try:
                # urllib の rp.read() は UA なしで 403 になるサイトがあるため requests で取得
                resp = requests.get(
                    robots_url,
                    headers={"User-Agent": user_agent, "Accept": "text/plain,*/*"},
                    timeout=20,
                )
                if resp.status_code >= 400:
                    return False
                rp.parse(resp.text.splitlines())
            except Exception:
                return False
            _robots_cache[base] = rp
        return bool(_robots_cache[base].can_fetch(user_agent, url))
    except Exception:
        return False


def get(
    url: str,
    *,
    timeout: int = 30,
    headers: Optional[dict] = None,
    check_robots: bool = True,
    allow_redirects: bool = True,
) -> requests.Response:
    if check_robots and not robots_allowed(url):
        raise PermissionError(f"robots.txt で禁止: {url}")

    hdrs = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ja,en;q=0.8",
    }
    if headers:
        hdrs.update(headers)

    last_err: Optional[Exception] = None
    for attempt in range(MAX_RETRIES + 1):
        _throttle()
        try:
            resp = requests.get(
                url, headers=hdrs, timeout=timeout, allow_redirects=allow_redirects
            )
            if resp.status_code >= 500:
                raise requests.HTTPError(f"HTTP {resp.status_code}", response=resp)
            return resp
        except Exception as e:
            last_err = e
            if attempt < MAX_RETRIES:
                time.sleep(2 + attempt * 2)
    assert last_err is not None
    raise last_err


def decode_html(resp: requests.Response) -> str:
    """エンコーディング推定（価格.com は cp932 が多い）。"""
    raw = resp.content
    claimed = (resp.encoding or "").lower()
    if claimed and claimed not in ("iso-8859-1", "latin-1"):
        try:
            return raw.decode(claimed)
        except Exception:
            pass
    for enc in ("utf-8", "cp932", "euc-jp", "shift_jis"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")
