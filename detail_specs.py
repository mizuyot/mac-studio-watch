#!/usr/bin/env python3
"""商品詳細ページから仕様テキストを抜く共通ヘルパ。"""
from __future__ import annotations

import re
from typing import Optional

from bs4 import BeautifulSoup

import http_util


def apple_spec_blob(html: str) -> str:
    """Apple商品ページからメモリ/SSD/チップ周辺を抜粋（『最大』の宣伝値は除外）。"""
    chunks: list[str] = []
    # 実構成: 「96GB ユニファイド」
    for m in re.finditer(r"(\d+)\s*GB\s*ユニファイド", html):
        n = int(m.group(1))
        if n in (32, 36, 48, 64, 96, 128, 192, 256, 512):
            chunks.append(f"{n}GB ユニファイドメモリ")
    for m in re.finditer(r"ユニファイドメモリ[^0-9最大]{0,12}(\d+)\s*GB", html):
        n = int(m.group(1))
        if n in (32, 36, 48, 64, 96, 128, 192, 256, 512):
            chunks.append(f"{n}GB ユニファイドメモリ")

    # SSD: 『最大16TB』のような宣伝は捨て、構成らしい値だけ
    for m in re.finditer(r"(?<!最大)(\d+)\s*TB\s*SSD", html, re.I):
        n = int(m.group(1))
        # 前後に「最大」がないか再確認
        start = max(0, m.start() - 4)
        ctx = html[start : m.end()]
        if "最大" in ctx:
            continue
        if n in (1, 2, 4, 8):
            chunks.append(f"{n}TB SSD")
    for m in re.finditer(r"(?<!最大)(\d+)\s*GB\s*SSD", html, re.I):
        n = int(m.group(1))
        start = max(0, m.start() - 4)
        if "最大" in html[start : m.end()]:
            continue
        if n in (512, 1024, 2048, 4096, 8192):
            chunks.append(f"{n}GB SSD")

    # ドロップダウン選択値（選択中）があれば優先
    m = re.search(
        r'id="dimensionCapacity"[^>]*>[\s\S]{0,800}?selected[^>]*>\s*([^<]+)',
        html,
        re.I,
    )
    if m:
        chunks.insert(0, f"ストレージ {m.group(1).strip()}")
    m = re.search(
        r'id="dimensionMemory"[^>]*>[\s\S]{0,800}?selected[^>]*>\s*([^<]+)',
        html,
        re.I,
    )
    if m:
        chunks.insert(0, f"メモリ {m.group(1).strip()}")

    m = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', html)
    if m:
        chunks.append(m.group(1))
    m = re.search(r"<title>([^<]+)</title>", html)
    if m:
        chunks.append(m.group(1))
    return " / ".join(dict.fromkeys(chunks))


def kakaku_spec_blob(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    chunks: list[str] = []
    for tr in soup.select("tr"):
        t = tr.get_text(" ", strip=True)
        if any(k in t for k in ("メモリ容量", "ストレージ容量", "CPU種類", "ビデオチップ", "チップ")):
            chunks.append(t)
    # メモリ容量 36 GB → 正規化しやすい形に
    text = " / ".join(chunks)
    m = re.search(r"メモリ容量\s*([\d,]+)\s*GB", text)
    if m:
        chunks.insert(0, f"{m.group(1).replace(',', '')}GB ユニファイドメモリ")
    m = re.search(r"SSD[：:]\s*([\d,]+)\s*GB", text, re.I)
    if m:
        chunks.insert(0, f"{m.group(1).replace(',', '')}GB SSD")
    m = re.search(r"SSD[：:]\s*([\d.]+)\s*TB", text, re.I)
    if m:
        chunks.insert(0, f"{m.group(1)}TB SSD")
    return " / ".join(dict.fromkeys(chunks))


def mercari_detail(page) -> tuple[str, Optional[str]]:
    """
    Playwright page（商品詳細）から説明テキストと状態を返す。
    出品者名は取らない。
    """
    blob = ""
    grade = None
    try:
        blob = page.inner_text("body")[:4000]
    except Exception:
        try:
            blob = page.content()[:8000]
        except Exception:
            blob = ""
    # 状態
    for label in (
        "新品、未使用",
        "未使用に近い",
        "目立った傷や汚れなし",
        "やや傷や汚れあり",
        "傷や汚れあり",
        "全体的に状態が悪い",
    ):
        if label in blob:
            grade = label
            break
    # 説明らしき範囲だけ残す（長文抑制）
    keep_lines = []
    for line in blob.split("\n"):
        line = line.strip()
        if not line:
            continue
        if any(
            k in line
            for k in (
                "GB", "TB", "Ultra", "Max", "メモリ", "SSD", "Studio", "コア", "M1", "M2", "M3", "M4",
            )
        ):
            keep_lines.append(line)
        if len(keep_lines) >= 40:
            break
    return " / ".join(keep_lines)[:1500], grade


def fetch_html(url: str) -> str:
    resp = http_util.get(url)
    return http_util.decode_html(resp)
