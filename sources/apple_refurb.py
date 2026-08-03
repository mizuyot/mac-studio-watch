#!/usr/bin/env python3
"""Apple 整備済品 — Mac Studio 在庫。"""
from __future__ import annotations

import json
import re
from typing import Any

from bs4 import BeautifulSoup

import http_util
import normalize

REFURB_URL = "https://www.apple.com/jp/shop/refurbished/mac"
SOURCE = "apple_refurb"


def _parse_ldjson(html: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in re.finditer(
        r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
        html,
        re.S,
    ):
        raw = m.group(1).strip()
        try:
            data = json.loads(raw)
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for it in items:
            if not isinstance(it, dict):
                continue
            if it.get("@type") != "Product":
                continue
            name = it.get("name") or ""
            if "Mac Studio" not in name:
                continue
            if "Display" in name:
                continue
            offers = it.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            price = None
            if isinstance(offers, dict):
                p = offers.get("price")
                try:
                    price = int(float(p)) if p is not None else None
                except (TypeError, ValueError):
                    price = None
            out.append(
                {
                    "title_raw": name,
                    "price_jpy": price,
                    "url": it.get("url"),
                    "in_stock": True,
                }
            )
    return out


def _parse_tiles(html: str) -> list[dict[str, Any]]:
    """ld+json 漏れ用のフォールバック（タイル走査）。"""
    soup = BeautifulSoup(html, "html.parser")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for a in soup.select("a[href*='/shop/product/']"):
        text = a.get_text(" ", strip=True)
        if "Mac Studio" not in text or "Display" in text:
            continue
        href = a.get("href") or ""
        if not href.startswith("http"):
            href = "https://www.apple.com" + href
        if href in seen:
            continue
        # 親ブロックから価格
        price = None
        block = a
        for _ in range(8):
            if block is None:
                break
            m = re.search(r"([\d,]+)\s*円", block.get_text(" ", strip=True))
            if m:
                # 近傍の価格が明らかに安い周辺商品の可能性 → タイトル近傍のみ採用
                cand = int(m.group(1).replace(",", ""))
                if cand >= 200000:  # Mac Studio 下限の安全側
                    price = cand
                    break
            block = block.parent
        seen.add(href)
        out.append(
            {
                "title_raw": text,
                "price_jpy": price,
                "url": href,
                "in_stock": True,
            }
        )
    return out


def fetch() -> list[dict[str, Any]]:
    resp = http_util.get(REFURB_URL)
    html = http_util.decode_html(resp)
    items = _parse_ldjson(html)
    if not items:
        items = _parse_tiles(html)

    rows: list[dict[str, Any]] = []
    for it in items:
        title = it["title_raw"]
        spec = normalize.normalize_title(title)
        rows.append(
            {
                "source": SOURCE,
                "spec_key": spec,
                "title_raw": title,
                "price_jpy": it.get("price_jpy"),
                "condition": "refurb",
                "is_sold": False,
                "in_stock": True if it.get("in_stock") is None else it.get("in_stock"),
                "url": it.get("url"),
            }
        )
    # 在庫ゼロも「取得成功・0件」として返す（欠測ではない）
    return rows
