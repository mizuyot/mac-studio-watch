#!/usr/bin/env python3
"""定価比など、数値表示の決定論ロジック（推定なし）。"""
from __future__ import annotations

from typing import Optional


def discount_pct(price_jpy: Optional[int], msrp_jpy: Optional[int]) -> Optional[int]:
    """
    定価比（％）。正=値引き、負=定価超え。
    定価または価格が欠ける／定価<=0 のときは None（表示は「—」）。
    """
    if price_jpy is None or msrp_jpy is None:
        return None
    if msrp_jpy <= 0 or price_jpy < 0:
        return None
    return round((1 - price_jpy / msrp_jpy) * 100)


def format_discount(pct: Optional[int]) -> str:
    """
    表示用。値引きは「-15%」、定価超えは「+12%」、不明は「—」。
    二重マイナスにしない。
    """
    if pct is None:
        return "—"
    if pct > 0:
        return f"-{pct}%"
    if pct < 0:
        return f"+{abs(pct)}%"
    return "0%"


def format_discount_label(pct: Optional[int]) -> str:
    """『定価比 -15%』形式。不明時は『定価比 —』。"""
    if pct is None:
        return "定価比 —"
    return f"定価比 {format_discount(pct)}"
