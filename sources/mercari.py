#!/usr/bin/env python3
"""メルカリ — 出品中 + 売り切れ（Playwright）。連続失敗3回で当日スキップ。"""
from __future__ import annotations

import json
import re
import time
from datetime import date
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

import http_util
import normalize

ROOT = Path(__file__).resolve().parent.parent
FAIL_FLAG = ROOT / "data" / f"mercari_skip_{date.today().isoformat()}.flag"
FAIL_COUNT = ROOT / "data" / f"mercari_fail_{date.today().isoformat()}.json"

SOURCE = "mercari"
SEARCH_BASE = "https://jp.mercari.com/search?keyword=" + quote("Mac Studio")
MAX_PAGES = 3
ACCESSORY_RE = re.compile(
    r"スタンド|ケース|カバー|ロック|マウント|ドック|ケーブル|Display|箱のみ|付属品のみ",
    re.I,
)


def _fail_count() -> int:
    if not FAIL_COUNT.exists():
        return 0
    try:
        return int(json.loads(FAIL_COUNT.read_text()).get("n", 0))
    except Exception:
        return 0


def _bump_fail() -> int:
    n = _fail_count() + 1
    FAIL_COUNT.parent.mkdir(parents=True, exist_ok=True)
    FAIL_COUNT.write_text(json.dumps({"n": n}), encoding="utf-8")
    if n >= 3:
        FAIL_FLAG.write_text("skip\n", encoding="utf-8")
    return n


def _reset_fail() -> None:
    if FAIL_COUNT.exists():
        FAIL_COUNT.unlink()


def should_skip_today() -> bool:
    return FAIL_FLAG.exists()


def _parse_price(text: str) -> Optional[int]:
    m = re.search(r"[¥￥]\s*([\d,]+)", text)
    if not m:
        m = re.search(r"([\d,]+)\s*円", text)
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _scrape_status(status: str) -> list[dict[str, Any]]:
    """status: on_sale | sold_out"""
    from playwright.sync_api import sync_playwright

    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=http_util.UA,
            locale="ja-JP",
            extra_http_headers={"Accept-Language": "ja,en;q=0.8"},
        )
        page = context.new_page()
        try:
            for page_i in range(1, MAX_PAGES + 1):
                url = f"{SEARCH_BASE}&status={status}&page={page_i}"
                if not http_util.robots_allowed(url):
                    raise PermissionError(f"robots禁止: {url}")
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2500)
                # 商品リンク
                links = page.query_selector_all('a[href*="/item/"]')
                if not links:
                    # セレクタ変更時のフォールバック
                    links = page.query_selector_all("a[data-testid='thumbnail-link'], a[href*='/item/m']")
                batch = 0
                for a in links:
                    href = a.get_attribute("href") or ""
                    if "/item/" not in href:
                        continue
                    if not href.startswith("http"):
                        href = "https://jp.mercari.com" + href
                    # 正規化URL
                    m = re.search(r"(/item/[a-zA-Z0-9]+)", href)
                    if m:
                        href = "https://jp.mercari.com" + m.group(1)
                    if href in seen:
                        continue
                    try:
                        text = a.inner_text() if a else ""
                    except Exception:
                        text = ""
                    # 親カードからタイトル・価格を取る
                    parent_text = text
                    try:
                        parent_text = a.evaluate(
                            """el => {
                              const c = el.closest('li, article, [data-testid]') || el.parentElement;
                              return (c && c.innerText) ? c.innerText : (el.innerText || '');
                            }"""
                        ) or text
                    except Exception:
                        parent_text = text
                    if "Mac Studio" not in parent_text and "MacStudio" not in parent_text:
                        # 画像alt等で取れない場合はスキップ
                        if "Mac" not in parent_text:
                            continue
                    title_line = parent_text.strip().split("\n")[0].strip()
                    if ACCESSORY_RE.search(title_line) or ACCESSORY_RE.search(parent_text[:120]):
                        continue
                    if "Mac Studio" not in title_line and "Mac Studio" not in parent_text:
                        continue
                    # タイトル候補: Mac Studio を含む行
                    title = title_line
                    for line in parent_text.split("\n"):
                        if "Mac Studio" in line or "MacStudio" in line:
                            title = line.strip()
                            break
                    price = _parse_price(parent_text)
                    seen.add(href)
                    items.append(
                        {
                            "title_raw": title[:300],
                            "price_jpy": price,
                            "url": href,
                            "is_sold": status == "sold_out",
                            "in_stock": status == "on_sale",
                        }
                    )
                    batch += 1
                if batch == 0 and page_i > 1:
                    break
                time.sleep(http_util.MIN_INTERVAL_SEC)
        finally:
            context.close()
            browser.close()
    return items


def fetch() -> list[dict[str, Any]]:
    if should_skip_today():
        raise RuntimeError("メルカリ: 当日スキップ（連続失敗3回）")

    try:
        on_sale = _scrape_status("on_sale")
        time.sleep(http_util.MIN_INTERVAL_SEC)
        sold = _scrape_status("sold_out")
        raw_items = on_sale + sold
        if not raw_items:
            # 0件は成功扱い（在庫なし）。bot検知で空の可能性もあるが捏造しない。
            _reset_fail()
            return []

        rows: list[dict[str, Any]] = []
        for it in raw_items:
            spec = normalize.normalize_title(it["title_raw"])
            rows.append(
                {
                    "source": SOURCE,
                    "spec_key": spec,
                    "title_raw": it["title_raw"],
                    "price_jpy": it.get("price_jpy"),
                    "condition": "used",
                    "is_sold": bool(it.get("is_sold")),
                    "in_stock": it.get("in_stock"),
                    "url": it.get("url"),
                }
            )
        _reset_fail()
        return rows
    except Exception:
        n = _bump_fail()
        print(f"[mercari] fail count today={n}")
        raise
