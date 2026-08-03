#!/usr/bin/env python3
"""定価比のユニットテスト。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pricing


def test_with_msrp():
    # 定価 1,000,000 / 整備済 850,000 → 15%引き
    assert pricing.discount_pct(850_000, 1_000_000) == 15
    assert pricing.format_discount(15) == "-15%"
    assert pricing.format_discount_label(15) == "定価比 -15%"


def test_without_msrp():
    assert pricing.discount_pct(850_000, None) is None
    assert pricing.discount_pct(None, 1_000_000) is None
    assert pricing.format_discount(None) == "—"
    assert pricing.format_discount_label(None) == "定価比 —"


def test_same_price():
    assert pricing.discount_pct(900_000, 900_000) == 0
    assert pricing.format_discount(0) == "0%"
    assert pricing.format_discount_label(0) == "定価比 0%"


def test_above_msrp_no_double_minus():
    # 定価より高い場合も一重符号
    pct = pricing.discount_pct(2_140_800, 899_800)
    assert pct is not None and pct < 0
    s = pricing.format_discount(pct)
    assert s.startswith("+")
    assert "--" not in s
    assert "−−" not in s
    label = pricing.format_discount_label(pct)
    assert "定価比 +" in label


def main() -> int:
    test_with_msrp()
    test_without_msrp()
    test_same_price()
    test_above_msrp_no_double_minus()
    print("pricing tests: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
