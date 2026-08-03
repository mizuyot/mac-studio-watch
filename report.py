#!/usr/bin/env python3
"""即時アラート + 朝レポート文面。"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any, Optional
from zoneinfo import ZoneInfo

import db
import normalize
import notify
import pricing

JST = ZoneInfo("Asia/Tokyo")


def _fmt_yen(n: Optional[int]) -> str:
    if n is None:
        return "—"
    return f"¥{n:,}"


def _msrp_exact(spec_key: str) -> Optional[int]:
    """spec_key 完全一致の apple_new 定価のみ。無ければ None（近似禁止）。"""
    if not spec_key or spec_key == "UNKNOWN":
        return None
    rows = db.query(
        """
        SELECT price_jpy FROM mac_studio_prices
        WHERE source='apple_new' AND price_jpy IS NOT NULL
          AND spec_key = %s
          AND fetched_at > now() - interval '14 days'
        ORDER BY fetched_at DESC
        LIMIT 1
        """,
        (spec_key,),
    )
    return rows[0]["price_jpy"] if rows else None


def check_refurb_alerts(rows: list[dict[str, Any]]) -> list[str]:
    """整備済に Ultra が出たら RAM 問わず通知。"""
    sent: list[str] = []
    day = datetime.now(JST).date().isoformat()
    for r in rows:
        if r.get("source") != "apple_refurb":
            continue
        spec = r.get("spec_key") or "UNKNOWN"
        price = r.get("price_jpy")
        if price is None:
            continue
        if not normalize.is_alert_target(spec):
            continue
        if db.alert_already_sent_today(spec, price, day):
            continue
        msrp = _msrp_exact(spec)
        pct = pricing.discount_pct(price, msrp)
        diff = ""
        if pct is not None:
            diff = f"（{pricing.format_discount_label(pct)}）"
        human = normalize.format_spec_human(spec)
        ram = normalize.format_ram(spec)
        msg = (
            f"🖥️ 整備済品入荷: {human}（{ram}） {_fmt_yen(price)}{diff}"
            f" <{r.get('url') or ''}>"
        )
        if notify.send_discord(msg):
            db.mark_alert_sent(spec, price, day)
            sent.append(msg)
    return sent


def build_morning_section(as_of: Optional[date] = None) -> str:
    """朝レポート用セクション（数値はDB正本のみ・推定なし）。"""
    d = as_of or datetime.now(JST).date()
    lines = ["■Mac Studio相場"]

    # 整備済品: 当日〜直近24h
    refurb = db.query(
        """
        SELECT spec_key, price_jpy, title_raw FROM mac_studio_prices
        WHERE source='apple_refurb'
          AND fetched_at > now() - interval '24 hours'
          AND COALESCE(in_stock, true) = true
        ORDER BY fetched_at DESC
        """
    )
    # 最新バッチのみ（同一fetched_at秒丸め）
    if refurb:
        # ユニーク by url/title
        seen = set()
        uniq = []
        for r in refurb:
            k = (r["spec_key"], r["price_jpy"], r["title_raw"])
            if k in seen:
                continue
            seen.add(k)
            uniq.append(r)
        # M3U/96GB 相当
        m3u96 = [
            r["price_jpy"]
            for r in uniq
            if r["price_jpy"]
            and r["spec_key"].startswith("M3Ultra")
            and (normalize.parse_ram_from_key(r["spec_key"]) or 0) >= 96
        ]
        m3u_txt = _fmt_yen(min(m3u96)) if m3u96 else "—"
        lines.append(f"・整備済品: 在庫{len(uniq)}件(M3U/96GB: {m3u_txt})")
    else:
        lines.append("・整備済品: 在庫0件(M3U/96GB: —)")

    # 新品最安（価格.com）直近 — 全体最安は UNKNOWN も含める（欠測にしない）
    kakaku = db.query(
        """
        SELECT price_jpy, fetched_at::date AS d FROM mac_studio_prices
        WHERE source='kakaku' AND price_jpy IS NOT NULL
        ORDER BY fetched_at DESC
        LIMIT 40
        """
    )
    today_min = None
    yday_min = None
    if kakaku:
        today_prices = [r["price_jpy"] for r in kakaku if str(r["d"]) == str(d)]
        yday = d - timedelta(days=1)
        yday_prices = [r["price_jpy"] for r in kakaku if str(r["d"]) == str(yday)]
        # 直近取得の最安を今日扱い
        today_min = min(r["price_jpy"] for r in kakaku[:8]) if kakaku else None
        if not today_prices:
            today_min = min(r["price_jpy"] for r in kakaku[:8])
        else:
            today_min = min(today_prices)
        if yday_prices:
            yday_min = min(yday_prices)
        else:
            # 前日バッチが無い場合は2番目の日付
            dates = sorted({str(r["d"]) for r in kakaku})
            if len(dates) >= 2:
                prev = dates[-2] if str(d) in dates else dates[-1]
                yday_min = min(r["price_jpy"] for r in kakaku if str(r["d"]) == prev)

    if today_min is not None:
        delta = ""
        if yday_min is not None:
            diff = today_min - yday_min
            sign = "+" if diff > 0 else ""
            delta = f" (前日比 {sign}{diff:,})"
        lines.append(f"・新品最安(価格.com): {_fmt_yen(today_min)}{delta}")
    else:
        lines.append("・新品最安(価格.com): —")

    # メルカリ成約中央値 7日 M3U/96GB
    sold = db.query(
        """
        SELECT price_jpy, spec_key FROM mac_studio_prices
        WHERE source='mercari' AND is_sold = true
          AND price_jpy IS NOT NULL
          AND fetched_at > now() - interval '7 days'
          AND spec_key <> 'UNKNOWN'
        """
    )
    m3u_sold = [
        r["price_jpy"]
        for r in sold
        if r["spec_key"].startswith("M3Ultra")
        and (normalize.parse_ram_from_key(r["spec_key"]) or 0) >= 96
    ]
    if m3u_sold:
        lines.append(
            f"・メルカリ成約(直近7日中央値・M3U/96GB): {_fmt_yen(int(median(m3u_sold)))}"
        )
    else:
        lines.append("・メルカリ成約(直近7日中央値・M3U/96GB): —")

    # 取得失敗
    fails = db.query(
        """
        SELECT source, status FROM mac_studio_fetch_log
        WHERE fetched_at::date = %s AND status IN ('fail','skip')
        """,
        (d,),
    )
    if fails:
        names = sorted({r["source"] for r in fails})
        label = {"mercari": "メルカリ", "kakaku": "価格.com",
                 "apple_refurb": "整備済品", "apple_new": "公式定価"}
        lines.append("・取得失敗: " + ", ".join(label.get(n, n) for n in names))
    else:
        lines.append("・取得失敗: なし")

    return "\n".join(lines)


def send_morning_report() -> bool:
    return notify.send_discord(build_morning_section())
