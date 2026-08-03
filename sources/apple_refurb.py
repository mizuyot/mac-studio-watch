#!/usr/bin/env python3
"""Apple 整備済品 — Mac Studio 在庫（詳細ページからRAM/SSD抽出）。"""
from __future__ import annotations

import json
import re
from typing import Any

from bs4 import BeautifulSoup

import detail_specs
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
            if not isinstance(it, dict) or it.get("@type") != "Product":
                continue
            name = it.get("name") or ""
            if "Mac Studio" not in name or "Display" in name:
                continue
            offers = it.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            price = None
            if isinstance(offers, dict) and offers.get("price") is not None:
                try:
                    price = int(float(offers["price"]))
                except (TypeError, ValueError):
                    price = None
            out.append({"title_raw": name, "price_jpy": price, "url": it.get("url"), "in_stock": True})
    return out


def _parse_tiles(html: str) -> list[dict[str, Any]]:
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
        price = None
        block = a
        for _ in range(8):
            if block is None:
                break
            m = re.search(r"([\d,]+)\s*円", block.get_text(" ", strip=True))
            if m:
                cand = int(m.group(1).replace(",", ""))
                if cand >= 200000:
                    price = cand
                    break
            block = block.parent
        seen.add(href)
        out.append({"title_raw": text, "price_jpy": price, "url": href, "in_stock": True})
    return out


def _enrich(it: dict[str, Any]) -> dict[str, Any]:
    title = it["title_raw"]
    url = it.get("url")
    blob = title
    if url:
        try:
            html = detail_specs.fetch_html(url)
            spec = detail_specs.apple_spec_blob(html)
            if spec:
                blob = f"{title} / {spec}"
                print(f"[apple_refurb] detail specs: {spec[:120]}")
        except Exception as e:
            print(f"[apple_refurb] detail fail: {e}")
    # 詳細テキストで正規化。辞書キーは元タイトル
    spec_key = normalize.normalize_text(blob, dict_key=title)
    return {
        "source": SOURCE,
        "spec_key": spec_key,
        "title_raw": title,
        "price_jpy": it.get("price_jpy"),
        "condition": "refurb",
        "is_sold": False,
        "in_stock": True if it.get("in_stock") is None else it.get("in_stock"),
        "url": url,
        "item_grade": None,
    }


def fetch() -> list[dict[str, Any]]:
    resp = http_util.get(REFURB_URL)
    html = http_util.decode_html(resp)
    items = _parse_ldjson(html) or _parse_tiles(html)
    return [_enrich(it) for it in items]
