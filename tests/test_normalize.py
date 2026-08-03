#!/usr/bin/env python3
"""タイトル正規化のサンプル20件テスト。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import normalize

SAMPLES = [
    ("Mac Studio [整備済製品] 32コアCPUと80コアGPUを搭載したApple M3 Ultraチップ", "M3Ultra"),
    ("Mac Studio M3 Ultra 28コアCPU 60コアGPU 96GB 2TB", "M3Ultra/28C60G/96/2048"),
    ("Mac Studio M4 Max 14コアCPUと32コアGPU 36GB 512GB", "M4Max"),
    ("Mac Studio M4 Max 16コア 40コアGPU 64GBメモリ 1TB SSD", "M4Max"),
    ("APPLE Mac Studio MJMW3J/A M1 Ultra 64GB 1TB", "M1Ultra"),
    ("Mac Studio M2 Max 32GB 512GB SSD", "M2Max"),
    ("Mac Studio M2 Ultra 128GB 2TB", "M2Ultra"),
    ("整備済 Mac Studio M3 Ultra 192GB 4TB", "M3Ultra"),
    ("Mac Studio（ジャンク）電源入りません", "UNKNOWN"),
    ("Studio Display XDR 標準ガラス", "UNKNOWN"),
    ("Mac Studio用スタンド シルバー", "UNKNOWN"),
    ("Mac Studio 箱のみ", "UNKNOWN"),
    ("【美品】Mac Studio M1 Max 32GB 512GB", "M1Max"),
    ("MacStudio M3Ultra 96GB統一メモリ 1TB", "M3Ultra"),
    ("Mac Studio 28C60G M3 Ultra 96GB/2TB", "M3Ultra/28C60G/96/2048"),
    ("公式定価 Mac Studio M4 Max 14コアCPU 32コアGPU 36GB 512GB SSD", "M4Max"),
    ("Mac Studio M4 Ultra 96GB 2TB（仮）", "M4Ultra"),
    ("Mac mini M4 16GB 256GB", "M4"),  # Studioではないがチップは取れる
    ("Mac Studio 付属品のみ HDMIケーブル", "UNKNOWN"),
    ("Mac Studio M3 Ultra 32コアCPUと80コアGPU 256GB 8TB", "M3Ultra"),
]


def main() -> int:
    ok = 0
    for title, expect in SAMPLES:
        key = normalize.normalize_title(title, use_ai=False)
        # expect がフルキーなら完全一致、チップ名だけなら prefix
        if "/" in expect:
            good = key == expect
        elif expect == "UNKNOWN":
            good = key == "UNKNOWN"
        else:
            good = key.startswith(expect)
        mark = "OK" if good else "NG"
        if good:
            ok += 1
        print(f"[{mark}] {key:28s} ← {title[:60]}")
    print(f"\n{ok}/{len(SAMPLES)} passed")
    return 0 if ok >= 16 else 1  # 20件中概ね妥当なら合格


if __name__ == "__main__":
    raise SystemExit(main())
