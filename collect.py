#!/usr/bin/env python3
"""
Mac Studio 価格監視 — エントリポイント。

用法:
  python collect.py --once              # 4ソース収集 + HTML
  python collect.py --refurb-only       # 整備済品のみ（毎時）
  python collect.py --dashboard-only    # HTML再生成のみ
  python collect.py --report-only       # 朝レポート送信のみ
  python collect.py --test-alert        # Discordテスト通知
  python collect.py --once --skip mercari  # 特定ソース除外
"""
from __future__ import annotations

import argparse
import sys
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import db
import dashboard
import report
import notify
from sources import apple_refurb, apple_new, kakaku, mercari

JST = ZoneInfo("Asia/Tokyo")

SOURCES: dict[str, Callable[[], list]] = {
    "apple_refurb": apple_refurb.fetch,
    "apple_new": apple_new.fetch,
    "kakaku": kakaku.fetch,
    "mercari": mercari.fetch,
}


def _run_source(name: str, fn: Callable[[], list]) -> tuple[str, int, Optional[str], list]:
    """status, count, error, rows — 失敗しても他を止めない。"""
    try:
        # メルカリ当日スキップ
        if name == "mercari" and mercari.should_skip_today():
            db.log_fetch(name, "skip", 0, "連続失敗3回のため当日スキップ")
            print(f"[{name}] skip (fail×3 today)")
            return "skip", 0, "skip", []
        rows = fn()
        n = db.insert_prices(rows)
        db.log_fetch(name, "ok", n, None)
        print(f"[{name}] ok items={n}")
        return "ok", n, None, rows
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        print(f"[{name}] FAIL {err}")
        traceback.print_exc()
        db.log_fetch(name, "fail", 0, err)
        return "fail", 0, err, []


def collect(names: list[str], *, do_dashboard: bool = True, do_report: bool = False) -> int:
    db.ensure_schema()
    all_rows: list = []
    for name in names:
        fn = SOURCES.get(name)
        if not fn:
            print(f"unknown source: {name}")
            continue
        status, _n, _err, rows = _run_source(name, fn)
        all_rows.extend(rows)
        if name == "apple_refurb" and status == "ok":
            report.check_refurb_alerts(rows)

    if do_dashboard:
        try:
            dashboard.generate()
        except Exception as e:
            print(f"[dashboard] FAIL {e}")
            traceback.print_exc()

    if do_report:
        try:
            report.send_morning_report()
        except Exception as e:
            print(f"[report] FAIL {e}")

    print(f"done at {datetime.now(JST).isoformat()} total_rows={len(all_rows)}")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Mac Studio price watch")
    p.add_argument("--once", action="store_true", help="全ソース収集+HTML")
    p.add_argument("--refurb-only", action="store_true", help="整備済品のみ")
    p.add_argument("--dashboard-only", action="store_true")
    p.add_argument("--report-only", action="store_true")
    p.add_argument("--test-alert", action="store_true", help="Discordテスト送信")
    p.add_argument(
        "--skip",
        nargs="*",
        default=[],
        help="スキップするソース名",
    )
    p.add_argument(
        "--with-report",
        action="store_true",
        help="収集後に朝レポートも送る",
    )
    args = p.parse_args(argv)

    if args.test_alert:
        ok = notify.send_discord(
            "🖥️ Mac Studio監視テスト: 通知経路OK "
            f"({datetime.now(JST).strftime('%Y-%m-%d %H:%M JST')})"
        )
        return 0 if ok else 1

    if args.dashboard_only:
        db.ensure_schema()
        dashboard.generate()
        return 0

    if args.report_only:
        db.ensure_schema()
        return 0 if report.send_morning_report() else 1

    if args.refurb_only:
        return collect(["apple_refurb"], do_dashboard=False, do_report=False)

    if not args.once:
        p.print_help()
        return 2

    names = [n for n in SOURCES if n not in set(args.skip or [])]
    hour = datetime.now(JST).hour
    do_report = args.with_report or hour in (7, 8)
    return collect(names, do_dashboard=True, do_report=do_report)


if __name__ == "__main__":
    raise SystemExit(main())
