#!/usr/bin/env python3
"""Apple 公式ストア — Mac Studio 定価（ベースライン）。"""
from __future__ import annotations

import re
from typing import Any

import http_util
import normalize

BUY_URL = "https://www.apple.com/jp/shop/buy-mac/mac-studio"
SOURCE = "apple_new"

# ページ内 prices オブジェクトのキー → 人間向けタイトル部品
CONFIG_LABELS = {
    "m4max-14-32": "Mac Studio M4 Max 14コアCPU 32コアGPU",
    "m4max-16-40": "Mac Studio M4 Max 16コアCPU 40コアGPU",
    "m3ultra-28-60": "Mac Studio M3 Ultra 28コアCPU 60コアGPU",
    "m3ultra-32-80": "Mac Studio M3 Ultra 32コアCPU 80コアGPU",
}


def _extract_prices(html: str) -> list[dict[str, Any]]:
    """buy-mac ページの prices JSON 断片から base amount を拾う。"""
    out: list[dict[str, Any]] = []
    # "m4max-14-32":{..."amount":419800.00...}
    for m in re.finditer(
        r'"(m[34](?:max|ultra)-\d+-\d+)"\s*:\s*\{([^}]{0,800})\}',
        html,
        re.I,
    ):
        key = m.group(1).lower()
        blob = m.group(2)
        am = re.search(r'"amount"\s*:\s*([\d.]+)', blob)
        if not am:
            continue
        try:
            price = int(float(am.group(1)))
        except ValueError:
            continue
        if price < 100000:
            continue
        label = CONFIG_LABELS.get(key)
        if not label:
            # キーから構成を復元
            parts = key.split("-")
            if len(parts) >= 3:
                chip = parts[0].replace("m4max", "M4 Max").replace("m3ultra", "M3 Ultra")
                chip = chip.replace("m4ultra", "M4 Ultra")
                label = f"Mac Studio {chip} {parts[1]}コアCPU {parts[2]}コアGPU"
            else:
                label = f"Mac Studio {key}"
        # ベース構成の定価（RAM/SSD はタイトルに無い → NA）
        # 既知ベース RAM/SSD を付与（公式ベースライン）
        base_ram_ssd = {
            "m4max-14-32": (36, 512),
            "m4max-16-40": (36, 512),
            "m3ultra-28-60": (96, 1024),
            "m3ultra-32-80": (96, 1024),
        }
        ram, ssd = base_ram_ssd.get(key, (None, None))
        title = label
        if ram and ssd:
            title = f"{label} {ram}GB {ssd}GB SSD（公式定価ベース）"
        out.append({"title_raw": title, "price_jpy": price, "url": BUY_URL, "config": key})

    # 重複キーは後勝ちでユニーク化
    seen: dict[str, dict] = {}
    for it in out:
        seen[it["config"]] = it
    return list(seen.values())


def fetch() -> list[dict[str, Any]]:
    resp = http_util.get(BUY_URL)
    html = http_util.decode_html(resp)
    items = _extract_prices(html)
    rows: list[dict[str, Any]] = []
    for it in items:
        spec = normalize.normalize_title(it["title_raw"])
        rows.append(
            {
                "source": SOURCE,
                "spec_key": spec,
                "title_raw": it["title_raw"],
                "price_jpy": it["price_jpy"],
                "condition": "new",
                "is_sold": False,
                "in_stock": True,
                "url": it.get("url") or BUY_URL,
            }
        )
    if not rows:
        raise RuntimeError("Apple公式から定価を抽出できませんでした")
    return rows
