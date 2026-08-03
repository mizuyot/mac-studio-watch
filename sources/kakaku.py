#!/usr/bin/env python3
"""価格.com — Mac Studio 新品最安・取扱店舗数・仕様。"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

import detail_specs
import http_util
import normalize

# カテゴリ寄り検索（パソコン Mac Studio）
SEARCH_URLS = [
    "https://kakaku.com/search_results/" + quote("Mac Studio") + "/?category=0001",
    "https://kakaku.com/search_results/" + quote("Mac Studio") + "/",
    "https://search.kakaku.com/" + quote("Mac Studio") + "/",
]
SOURCE = "kakaku"
ACCESSORY_RE = re.compile(
    r"スタンド|ケース|カバー|ロック|マウント|ドック|ケーブル|変換|アダプタ|Display",
    re.I,
)


def _item_urls(html: str) -> list[tuple[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for a in soup.select("a[href*='/item/K']"):
        title = a.get_text(" ", strip=True)
        href = a.get("href") or ""
        if "Mac Studio" not in title and "マックスタジオ" not in title:
            continue
        if ACCESSORY_RE.search(title):
            continue
        if not href.startswith("http"):
            href = urljoin("https://kakaku.com", href)
        href = href.split("?")[0]
        if href in seen:
            continue
        seen.add(href)
        out.append((title, href))
    return out


def _parse_item(html: str, fallback_title: str, url: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    title_el = soup.select_one("h2, .p-item_name, title")
    title = fallback_title
    if title_el:
        t = re.sub(r"\s*価格比較.*$", "", title_el.get_text(" ", strip=True))
        if t:
            title = t

    price = None
    low = soup.select_one(".p-prdInfoLowprice")
    if low:
        m = re.search(r"([\d,]+)\s*円", low.get_text(" ", strip=True))
        if m:
            price = int(m.group(1).replace(",", ""))
    if price is None:
        m = re.search(r"最安価格[^\d]*([\d,]+)", html)
        if m:
            price = int(m.group(1).replace(",", ""))

    shops = None
    m = re.search(r"(\d+)\s*店舗", html)
    if m:
        shops = int(m.group(1))
    if shops is not None:
        title = f"{title}（取扱{shops}店舗）"

    spec_blob = detail_specs.kakaku_spec_blob(html)
    return {
        "title_raw": title,
        "spec_blob": spec_blob,
        "price_jpy": price,
        "url": url,
        "in_stock": True if (price is not None and (shops is None or shops > 0)) else None,
    }


def fetch() -> list[dict[str, Any]]:
    urls: list[tuple[str, str]] = []
    last_err: Exception | None = None
    for search in SEARCH_URLS:
        try:
            resp = http_util.get(search)
            html = http_util.decode_html(resp)
            urls = _item_urls(html)
            if urls:
                print(f"[kakaku] search hit via {search} n={len(urls)}")
                break
        except Exception as e:
            last_err = e
            print(f"[kakaku] search fail {search}: {e}")
    if not urls:
        raise RuntimeError(
            f"価格.com検索で Mac Studio 商品が見つかりません ({last_err})"
        )

    rows: list[dict[str, Any]] = []
    for title, url in urls[:8]:
        try:
            ir = http_util.get(url)
            item_html = http_util.decode_html(ir)
            it = _parse_item(item_html, title, url)
        except Exception as e:
            print(f"[kakaku] item fail {url}: {e}")
            continue
        blob = it["title_raw"]
        if it.get("spec_blob"):
            blob = f"{it['title_raw']} / {it['spec_blob']}"
        spec = normalize.normalize_text(blob, dict_key=it["title_raw"])
        rows.append(
            {
                "source": SOURCE,
                "spec_key": spec,
                "title_raw": it["title_raw"],
                "price_jpy": it.get("price_jpy"),
                "condition": "new",
                "is_sold": False,
                "in_stock": it.get("in_stock"),
                "url": it.get("url"),
                "item_grade": None,
            }
        )
    if not rows:
        raise RuntimeError("価格.com: 商品ページから価格を取得できませんでした")
    return rows
