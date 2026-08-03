#!/usr/bin/env python3
"""
Mac Studio Watch v1.1 — 静的HTMLダッシュボード。
外部通信は Plotly CDN のみ。数値はDB正本のみ（推定・近似禁止）。
"""
from __future__ import annotations

import html as html_lib
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any, List, Optional
from zoneinfo import ZoneInfo

import db
import normalize
import pricing

JST = ZoneInfo("Asia/Tokyo")
ROOT = Path(__file__).resolve().parent
OUT_DIR = Path.home() / "Documents" / "yotabot" / "成果物" / "mac_studio_watch"
OUT_FILE = OUT_DIR / "index.html"
DOCS_FILE = ROOT / "docs" / "index.html"

SOURCE_LABEL = {
    "apple_refurb": "Apple整備済",
    "apple_new": "Apple定価",
    "kakaku": "価格.com",
    "mercari": "メルカリ",
}
COND_LABEL = {"new": "新品", "refurb": "整備済", "used": "中古"}

# チャート用の外れ値フィルタ（在庫一覧には適用しない）
MIN_BODY_JPY = 100_000
# 明らかな付属品・ケーブル等を在庫から除外（UNKNOWNは残す）
MIN_LISTING_JPY = 30_000


def _yen(n: Optional[int]) -> str:
    if n is None:
        return "—"
    return f"¥{n:,}"


def _esc(s: Any) -> str:
    return html_lib.escape("" if s is None else str(s))


def _fmt_ts(dt: Any) -> str:
    """JST の短い日時表示（例: 8/3 19:00）。"""
    if dt is None:
        return "—"
    if getattr(dt, "tzinfo", None) is None:
        # DB が naive の場合は UTC とみなす
        from datetime import timezone

        dt = dt.replace(tzinfo=timezone.utc)
    local = dt.astimezone(JST)
    return f"{local.month}/{local.day} {local.hour}:{local.minute:02d}"


def _next_update_label(now: Optional[datetime] = None) -> str:
    """次回予定: 7:00 / 19:00 JST（整備済は毎時）。"""
    now = now or datetime.now(JST)
    candidates = []
    for day_offset in (0, 1):
        base = (now + timedelta(days=day_offset)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        for h in (7, 19):
            t = base.replace(hour=h)
            if t > now:
                candidates.append(t)
    next_slot = candidates[0] if candidates else now + timedelta(hours=1)
    next_refurb = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    if next_refurb <= now:
        next_refurb += timedelta(hours=1)
    return (
        f"次回収集 {_fmt_ts(next_slot)}（定時 7:00 / 19:00）"
        f" · 整備済は毎時（次 {_fmt_ts(next_refurb)}）"
    )


def _msrp_map() -> dict[str, int]:
    """spec_key 完全一致の apple_new 定価のみ（チップ近似禁止）。"""
    rows = db.query(
        """
        SELECT DISTINCT ON (spec_key)
          spec_key, price_jpy
        FROM mac_studio_prices
        WHERE source = 'apple_new'
          AND price_jpy IS NOT NULL
          AND spec_key <> 'UNKNOWN'
          AND fetched_at > now() - interval '14 days'
        ORDER BY spec_key, fetched_at DESC
        """
    )
    return {r["spec_key"]: r["price_jpy"] for r in rows}


def _msrp_exact(spec_key: str, msrp_by_key: Optional[dict[str, int]] = None) -> Optional[int]:
    if not spec_key or spec_key == "UNKNOWN":
        return None
    if msrp_by_key is not None:
        return msrp_by_key.get(spec_key)
    rows = db.query(
        """
        SELECT price_jpy FROM mac_studio_prices
        WHERE source = 'apple_new' AND price_jpy IS NOT NULL
          AND spec_key = %s
          AND fetched_at > now() - interval '14 days'
        ORDER BY fetched_at DESC
        LIMIT 1
        """,
        (spec_key,),
    )
    return rows[0]["price_jpy"] if rows else None


def _discount_label(price: Optional[int], msrp: Optional[int]) -> str:
    return pricing.format_discount_label(pricing.discount_pct(price, msrp))


def _current_inventory() -> List[dict[str, Any]]:
    """直近36h・未成約・apple_new除外。UNKNOWN含む。付属品級の安値のみ除外。"""
    rows = db.query(
        """
        SELECT DISTINCT ON (source, COALESCE(url, title_raw))
          source, spec_key, title_raw, price_jpy, condition, item_grade,
          is_sold, in_stock, url, fetched_at
        FROM mac_studio_prices
        WHERE fetched_at > now() - interval '36 hours'
          AND COALESCE(is_sold, false) = false
          AND (in_stock IS NULL OR in_stock = true)
          AND source <> 'apple_new'
        ORDER BY source, COALESCE(url, title_raw), fetched_at DESC
        """
    )
    out: List[dict[str, Any]] = []
    for r in rows:
        price = r.get("price_jpy")
        if price is not None and price < MIN_LISTING_JPY:
            continue
        row = dict(r)
        row["spec_key"] = row.get("spec_key") or "UNKNOWN"
        out.append(row)
    out.sort(
        key=lambda r: (
            0 if r["spec_key"] != "UNKNOWN" else 1,
            r["price_jpy"] is None,
            r["price_jpy"] or 10**12,
            r["spec_key"],
        )
    )
    return out


def _sold_listings(days: int = 30) -> List[dict[str, Any]]:
    """メルカリ成約（直近 days 日）。UNKNOWN含む。"""
    rows = db.query(
        """
        SELECT DISTINCT ON (COALESCE(url, title_raw))
          source, spec_key, title_raw, price_jpy, condition, item_grade,
          is_sold, url, fetched_at
        FROM mac_studio_prices
        WHERE source = 'mercari'
          AND is_sold = true
          AND fetched_at > now() - make_interval(days => %s)
        ORDER BY COALESCE(url, title_raw), fetched_at DESC
        """,
        (days,),
    )
    out: List[dict[str, Any]] = []
    for r in rows:
        price = r.get("price_jpy")
        if price is not None and price < MIN_LISTING_JPY:
            continue
        row = dict(r)
        row["spec_key"] = row.get("spec_key") or "UNKNOWN"
        out.append(row)
    out.sort(
        key=lambda r: (
            -(r["fetched_at"].timestamp() if r.get("fetched_at") else 0),
            r["price_jpy"] is None,
            r["price_jpy"] or 10**12,
        )
    )
    return out


def _daily_series() -> dict[str, dict[str, list]]:
    """スペック別日次系列。MIN_BODY_JPY 未満は外れ値として除外。UNKNOWNは出さない。"""
    rows = db.query(
        """
        SELECT fetched_at::date AS d, source, spec_key, price_jpy, is_sold
        FROM mac_studio_prices
        WHERE price_jpy IS NOT NULL
          AND price_jpy >= %s
          AND fetched_at > now() - interval '90 days'
          AND spec_key <> 'UNKNOWN'
        ORDER BY d
        """,
        (MIN_BODY_JPY,),
    )
    bucket: dict[tuple, list[int]] = defaultdict(list)
    for r in rows:
        spec = r.get("spec_key") or "UNKNOWN"
        if spec == "UNKNOWN":
            continue
        d = str(r["d"])
        if r["source"] in ("kakaku", "apple_new"):
            kind = "new"
        elif r["source"] == "apple_refurb":
            kind = "refurb"
        elif r["source"] == "mercari" and r["is_sold"]:
            kind = "sold"
        elif r["source"] == "mercari":
            kind = "ask"
        else:
            continue
        bucket[(spec, d, kind)].append(r["price_jpy"])

    specs = sorted({k[0] for k in bucket})
    out: dict[str, dict[str, list]] = {}
    for spec in specs:
        dates = sorted({k[1] for k in bucket if k[0] == spec})
        series = {
            "dates": dates,
            "new_min": [],
            "refurb_min": [],
            "sold_med": [],
            "ask_min": [],
        }
        for d in dates:
            ns = bucket.get((spec, d, "new"), [])
            rs = bucket.get((spec, d, "refurb"), [])
            ss = bucket.get((spec, d, "sold"), [])
            aks = bucket.get((spec, d, "ask"), [])
            series["new_min"].append(min(ns) if ns else None)
            series["refurb_min"].append(min(rs) if rs else None)
            series["sold_med"].append(int(median(ss)) if ss else None)
            series["ask_min"].append(min(aks) if aks else None)
        vals = (
            series["new_min"]
            + series["refurb_min"]
            + series["sold_med"]
            + series["ask_min"]
        )
        if any(x is not None for x in vals):
            out[spec] = series
    return out


def _buy_gauge(current: Optional[int], history: List[int]) -> dict[str, Any]:
    if current is None or len(history) < 2:
        return {"label": "データ蓄積中", "pct": None, "current": current}
    lo, hi = min(history), max(history)
    if hi <= lo:
        return {"label": "横ばい", "pct": 50.0, "current": current, "lo": lo, "hi": hi}
    pct = (current - lo) / (hi - lo) * 100
    if pct <= 10:
        label = "買い時"
    elif pct <= 30:
        label = "やや安い"
    elif pct <= 70:
        label = "ふつう"
    else:
        label = "高め"
    return {"label": label, "pct": round(pct, 1), "current": current, "lo": lo, "hi": hi}


def _kakaku_daily_mins(days: int = 90) -> List[tuple[str, int]]:
    rows = db.query(
        """
        SELECT price_jpy, fetched_at::date AS d
        FROM mac_studio_prices
        WHERE source = 'kakaku'
          AND price_jpy IS NOT NULL
          AND price_jpy >= %s
          AND fetched_at > now() - make_interval(days => %s)
        ORDER BY d
        """,
        (MIN_BODY_JPY, days),
    )
    by_d: dict[str, list[int]] = defaultdict(list)
    for r in rows:
        by_d[str(r["d"])].append(r["price_jpy"])
    return [(d, min(v)) for d, v in sorted(by_d.items())]


def _day_over_day(daily_mins: List[tuple[str, int]]) -> dict[str, Any]:
    """今日の kakaku 最安 vs 昨日。昨日が無ければ badge なし。"""
    today = datetime.now(JST).date().isoformat()
    by_d = {d: m for d, m in daily_mins}
    today_min = by_d.get(today)
    if today_min is None and daily_mins:
        # 当日バッチがまだ無い場合は最新日を今日扱い
        today_min = daily_mins[-1][1]
        today_key = daily_mins[-1][0]
    else:
        today_key = today if today_min is not None else None

    yday = None
    if today_key and today_key in by_d:
        keys = [d for d, _ in daily_mins]
        if today_key in keys:
            idx = keys.index(today_key)
            if idx > 0:
                yday = by_d[keys[idx - 1]]
    elif len(daily_mins) >= 2:
        today_min = daily_mins[-1][1]
        yday = daily_mins[-2][1]

    if today_min is None or yday is None:
        return {"today": today_min, "yesterday": yday, "delta": None, "badge": None}

    delta = today_min - yday
    if delta > 0:
        badge = f"▲ ¥{delta:,}"
        direction = "up"
    elif delta < 0:
        badge = f"▼ ¥{abs(delta):,}"
        direction = "down"
    else:
        badge = "→ ±0"
        direction = "flat"
    return {
        "today": today_min,
        "yesterday": yday,
        "delta": delta,
        "badge": badge,
        "direction": direction,
    }


def _health() -> List[dict[str, Any]]:
    """ソースごと最新ログ + 最終成功時刻。"""
    latest = db.query(
        """
        SELECT DISTINCT ON (source)
          source, status, items_count, error_msg, fetched_at
        FROM mac_studio_fetch_log
        ORDER BY source, fetched_at DESC
        """
    )
    last_ok = db.query(
        """
        SELECT DISTINCT ON (source)
          source, fetched_at
        FROM mac_studio_fetch_log
        WHERE status = 'ok'
        ORDER BY source, fetched_at DESC
        """
    )
    ok_map = {r["source"]: r["fetched_at"] for r in last_ok}
    out = []
    for h in latest:
        row = dict(h)
        row["last_ok_at"] = ok_map.get(h["source"])
        out.append(row)
    return out


def _per_spec_spread(inv: List[dict], sold: List[dict]) -> List[dict[str, Any]]:
    """出品最安 vs 成約中央値（7日相当の sold 全体から）。"""
    ask_by: dict[str, int] = {}
    for r in inv:
        if r.get("source") != "mercari":
            continue
        spec = r.get("spec_key") or "UNKNOWN"
        if spec == "UNKNOWN" or r.get("price_jpy") is None:
            continue
        cur = ask_by.get(spec)
        if cur is None or r["price_jpy"] < cur:
            ask_by[spec] = r["price_jpy"]

    now = datetime.now(JST)
    cutoff_7d = now - timedelta(days=7)
    sold_by: dict[str, list[int]] = defaultdict(list)
    for r in sold:
        spec = r.get("spec_key") or "UNKNOWN"
        if spec == "UNKNOWN" or r.get("price_jpy") is None:
            continue
        fa = r.get("fetched_at")
        if fa is not None:
            if getattr(fa, "tzinfo", None) is None:
                from datetime import timezone

                fa = fa.replace(tzinfo=timezone.utc)
            if fa.astimezone(JST) < cutoff_7d:
                continue
        sold_by[spec].append(r["price_jpy"])

    rows = []
    for spec in sorted(set(ask_by) | set(sold_by)):
        ask = ask_by.get(spec)
        med = int(median(sold_by[spec])) if sold_by.get(spec) else None
        pct = None
        label = "—"
        if ask is not None and med is not None and med > 0:
            pct = round((ask / med - 1) * 100)
            sign = "+" if pct >= 0 else ""
            label = f"{sign}{pct}% vs 成約"
        rows.append(
            {
                "spec": spec,
                "ask": ask,
                "sold_med": med,
                "pct": pct,
                "label": label,
            }
        )
    rows.sort(key=lambda x: (x["pct"] is None, -(x["pct"] or 0)))
    return rows


def _insights(inv: List[dict], sold: List[dict]) -> dict[str, Any]:
    daily = _kakaku_daily_mins(90)
    daily_vals = [m for _, m in daily]
    current_min = daily_vals[-1] if daily_vals else None
    gauge = _buy_gauge(current_min, daily_vals)
    dod = _day_over_day(daily)

    # 中古成約中央値（7日） / 新品最安
    sold_7 = []
    cutoff = datetime.now(JST) - timedelta(days=7)
    for r in sold:
        if r.get("price_jpy") is None:
            continue
        fa = r.get("fetched_at")
        if fa is not None:
            if getattr(fa, "tzinfo", None) is None:
                from datetime import timezone

                fa = fa.replace(tzinfo=timezone.utc)
            if fa.astimezone(JST) < cutoff:
                continue
        if r["price_jpy"] >= MIN_BODY_JPY:
            sold_7.append(r["price_jpy"])
    sold_med = int(median(sold_7)) if sold_7 else None
    spread = round(sold_med / current_min, 3) if sold_med and current_min else None

    msrp_by = _msrp_map()

    # 整備済ハイライト
    refurb = db.query(
        """
        SELECT DISTINCT ON (COALESCE(url, title_raw))
          title_raw, spec_key, price_jpy, url, fetched_at
        FROM mac_studio_prices
        WHERE source = 'apple_refurb'
          AND fetched_at > now() - interval '24 hours'
          AND COALESCE(in_stock, true) = true
        ORDER BY COALESCE(url, title_raw), fetched_at DESC
        """
    )
    refurb_cards = []
    for r in refurb:
        spec = r.get("spec_key") or "UNKNOWN"
        price = r.get("price_jpy")
        msrp = _msrp_exact(spec, msrp_by)
        disc = _discount_label(price, msrp)
        ultra = normalize.is_ultra(spec)
        refurb_cards.append(
            {
                "title": r.get("title_raw") or "",
                "spec": spec,
                "human": normalize.format_spec_human(spec),
                "ram": normalize.format_ram(spec),
                "price": price,
                "msrp": msrp,
                "discount_label": disc,
                "url": r.get("url"),
                "ultra": ultra,
                "target": normalize.is_alert_target(spec),
            }
        )
    refurb_cards.sort(key=lambda c: (not c["ultra"], c["price"] is None, c["price"] or 10**12))

    # スペック別最安（UNKNOWN除外）
    by_spec: dict[str, dict] = {}
    for r in inv:
        spec = r.get("spec_key") or "UNKNOWN"
        if spec == "UNKNOWN" or r.get("price_jpy") is None:
            continue
        cur = by_spec.get(spec)
        if cur is None or r["price_jpy"] < cur["price"]:
            by_spec[spec] = {
                "spec": spec,
                "human": normalize.format_spec_human(spec),
                "ram": normalize.format_ram(spec),
                "price": r["price_jpy"],
                "source": r["source"],
                "url": r.get("url"),
                "condition": r.get("condition"),
                "ultra": normalize.is_ultra(spec),
            }
    cheapest = sorted(by_spec.values(), key=lambda x: x["price"])[:12]

    return {
        "gauge": gauge,
        "spread": spread,
        "sold_med": sold_med,
        "sold_n": len(sold_7),
        "new_min": current_min,
        "dod": dod,
        "refurb_cards": refurb_cards,
        "cheapest": cheapest,
        "health": _health(),
        "spec_spread": _per_spec_spread(inv, sold),
        "next_update": _next_update_label(),
    }


def generate(out_path: Optional[Path] = None) -> Path:
    out_path = out_path or OUT_FILE
    out_path.parent.mkdir(parents=True, exist_ok=True)

    db.ensure_schema()
    inv = _current_inventory()
    sold = _sold_listings(30)
    series = _daily_series()
    info = _insights(inv, sold)
    now = datetime.now(JST).strftime("%Y-%m-%d %H:%M")

    page = _render_html(inv, sold, series, info, now)
    out_path.write_text(page, encoding="utf-8")
    print(f"[dashboard] wrote {out_path}")

    if out_path.resolve() != DOCS_FILE.resolve():
        DOCS_FILE.parent.mkdir(parents=True, exist_ok=True)
        DOCS_FILE.write_text(page, encoding="utf-8")
        print(f"[dashboard] wrote {DOCS_FILE}")
    return out_path


def _cond_grade(r: dict) -> str:
    grade = (r.get("item_grade") or "").strip()
    cond = r.get("condition") or ""
    cond_h = COND_LABEL.get(cond, cond)
    if grade and cond_h:
        return f"{cond_h} / {grade}"
    return grade or cond_h or "—"


def _ultra_badge(spec: str) -> str:
    if normalize.is_ultra(spec):
        return '<span class="tag tag-ultra">Ultra</span>'
    return ""


def _render_listing_rows(
    rows: List[dict],
    *,
    with_date: bool = False,
    table_id: str = "inv",
) -> str:
    parts = []
    now = datetime.now(JST)
    for r in rows:
        url = r.get("url") or ""
        link = (
            f'<a class="btn" href="{_esc(url)}" target="_blank" rel="noopener">見る</a>'
            if url
            else ""
        )
        src = r.get("source") or ""
        src_label = SOURCE_LABEL.get(src, src)
        spec = r.get("spec_key") or "UNKNOWN"
        human = normalize.format_spec_human(spec)
        ram = normalize.format_ram(spec)
        ram_gb = normalize.parse_ram_from_key(spec)
        ram_sort = ram_gb if ram_gb is not None else -1
        price = r.get("price_jpy")
        price_sort = price if price is not None else 10**12
        badge = _ultra_badge(spec)
        ultra_flag = "1" if normalize.is_ultra(spec) else "0"
        ram_unknown = "1" if ram_gb is None else "0"
        date_cell = ""
        age_days = 0
        if with_date:
            fa = r.get("fetched_at")
            date_cell = f"<td data-sort=\"{_esc(_fmt_ts(fa))}\">{_esc(_fmt_ts(fa))}</td>"
            if fa is not None:
                if getattr(fa, "tzinfo", None) is None:
                    from datetime import timezone

                    fa = fa.replace(tzinfo=timezone.utc)
                age_days = max(0, (now - fa.astimezone(JST)).days)

        parts.append(
            "<tr"
            f' data-source="{_esc(src)}"'
            f' data-ultra="{ultra_flag}"'
            f' data-ram="{ram_sort}"'
            f' data-ram-unknown="{ram_unknown}"'
            f' data-days="{age_days}"'
            f' data-price="{price_sort}"'
            f' data-spec="{_esc(spec)}"'
            ">"
            f"<td data-sort=\"{_esc(src)}\"><span class='src src-{_esc(src)}'>{_esc(src_label)}</span></td>"
            f"<td data-sort=\"{_esc(spec)}\"><span class='spec-h'>{_esc(human)}</span> {badge}"
            f"<div class='spec-key'><code>{_esc(spec)}</code></div></td>"
            f"<td data-sort=\"{ram_sort}\" class='ram'>{_esc(ram)}</td>"
            f"<td data-sort=\"{price_sort}\" class='price'>{_esc(_yen(price))}</td>"
            f"<td>{_esc(_cond_grade(r))}</td>"
            f"{date_cell}"
            f"<td class='title'>{_esc((r.get('title_raw') or '')[:100])}</td>"
            f"<td>{link}</td>"
            "</tr>"
        )
    if not parts:
        cols = 8 if with_date else 7
        return f'<tr class="empty"><td colspan="{cols}">データなし</td></tr>'
    return "".join(parts)


def _render_html(
    inv: List[dict],
    sold: List[dict],
    series: dict,
    info: dict,
    now: str,
) -> str:
    inv_rows = _render_listing_rows(inv, with_date=False, table_id="inv")
    sold_rows = _render_listing_rows(sold, with_date=True, table_id="sold")

    # refurb cards
    refurb_html = []
    for c in info["refurb_cards"]:
        cls = "refurb-card"
        if c.get("target") or c.get("ultra"):
            cls += " ultra"
        url = c.get("url") or "#"
        kicker = "Ultra在庫" if c.get("ultra") else "整備済品"
        refurb_html.append(
            f'<a class="{cls}" href="{_esc(url)}" target="_blank" rel="noopener">'
            f'<div class="refurb-kicker">{_esc(kicker)}'
            f'{_ultra_badge(c["spec"])}</div>'
            f'<div class="refurb-price">{_esc(_yen(c["price"]))}</div>'
            f'<div class="refurb-meta">{_esc(c["discount_label"])}'
            f' · {_esc(c["ram"])}</div>'
            f'<div class="refurb-spec">{_esc(c["human"])}</div>'
            f'<div class="refurb-title">{_esc((c["title"] or "")[:100])}</div>'
            f"</a>"
        )
    if not refurb_html:
        refurb_html.append('<p class="muted">いま整備済品の在庫はありません。</p>')

    # cheapest
    cheap_rows = []
    for c in info["cheapest"]:
        url = c.get("url") or ""
        link = (
            f'<a class="btn" href="{_esc(url)}" target="_blank" rel="noopener">見る</a>'
            if url
            else ""
        )
        cheap_rows.append(
            "<tr>"
            f"<td><span class='spec-h'>{_esc(c['human'])}</span> {_ultra_badge(c['spec'])}"
            f"<div class='spec-key'><code>{_esc(c['spec'])}</code></div></td>"
            f"<td class='ram'>{_esc(c['ram'])}</td>"
            f"<td class='price'>{_esc(_yen(c['price']))}</td>"
            f"<td>{_esc(SOURCE_LABEL.get(c['source'], c['source']))}</td>"
            f"<td>{_esc(COND_LABEL.get(c.get('condition') or '', c.get('condition') or ''))}</td>"
            f"<td>{link}</td>"
            "</tr>"
        )

    # per-spec spread
    spread_rows = []
    for s in info["spec_spread"]:
        cls = ""
        if s.get("pct") is not None:
            cls = "pos" if s["pct"] > 0 else ("neg" if s["pct"] < 0 else "")
        spread_rows.append(
            "<tr>"
            f"<td><span class='spec-h'>{_esc(normalize.format_spec_human(s['spec']))}</span>"
            f" {_ultra_badge(s['spec'])}</td>"
            f"<td class='price'>{_esc(_yen(s['ask']))}</td>"
            f"<td class='price'>{_esc(_yen(s['sold_med']))}</td>"
            f"<td class='spread {cls}'>{_esc(s['label'])}</td>"
            "</tr>"
        )

    # health
    health_bits = []
    for h in info["health"]:
        st = h["status"]
        mark = {"ok": "●", "fail": "▲", "skip": "○"}.get(st, "·")
        cls = {"ok": "ok", "fail": "fail", "skip": "skip"}.get(st, "")
        label = SOURCE_LABEL.get(h["source"], h["source"])
        n = h["items_count"] if h["items_count"] is not None else "—"
        last_ok = h.get("last_ok_at")
        ok_txt = f"最終成功: {_fmt_ts(last_ok)}" if last_ok else "最終成功: —"
        if st == "ok":
            health_bits.append(
                f'<span class="health {cls}">{mark} {_esc(label)}'
                f" ({_esc(st)}/{_esc(n)}) — {_esc(_fmt_ts(h.get('fetched_at')))}</span>"
            )
        else:
            health_bits.append(
                f'<span class="health {cls}">{mark} {_esc(label)}'
                f" {_esc(st)} — {_esc(ok_txt)}</span>"
            )

    gauge = info["gauge"]
    gauge_pct = gauge.get("pct")
    gauge_bar = ""
    if gauge_pct is not None:
        w = min(100, max(0, float(gauge_pct)))
        gauge_bar = (
            f'<div class="gauge-track" aria-hidden="true">'
            f'<div class="gauge-fill" style="width:{w}%"></div>'
            f'<div class="gauge-mark" style="left:{w}%"></div>'
            f"</div>"
            f'<p class="muted">過去の最安〜最高のどこにいるか: {gauge_pct}%　'
            f'{_esc(_yen(gauge.get("lo")))} 〜 {_esc(_yen(gauge.get("hi")))}</p>'
        )

    spread = info["spread"]
    spread_txt = f"{spread:.0%}" if spread is not None else "—"
    spread_note = (
        "中古のほうが安い傾向"
        if spread is not None and spread < 1
        else (
            "ほぼ同水準"
            if spread is not None and spread < 1.05
            else ("中古が高め" if spread is not None else "データ待ち")
        )
    )

    dod = info.get("dod") or {}
    dod_badge = ""
    if dod.get("badge"):
        dcls = {"up": "dod-up", "down": "dod-down", "flat": "dod-flat"}.get(
            dod.get("direction") or "", ""
        )
        dod_badge = f'<span class="dod-badge {dcls}">{_esc(dod["badge"])}</span>'

    # デフォルト: データのある最初の Ultra キー
    default_spec = ""
    ultra_keys = [k for k in series if normalize.is_ultra(k)]
    prefer_order = ("M4Ultra", "M3Ultra", "M2Ultra", "M1Ultra")
    for prefer in prefer_order:
        for k in ultra_keys:
            if k.startswith(prefer):
                default_spec = k
                break
        if default_spec:
            break
    if not default_spec and ultra_keys:
        default_spec = sorted(ultra_keys)[0]
    if not default_spec and series:
        default_spec = sorted(series.keys())[0]

    plot_payload = json.dumps(series, ensure_ascii=False)
    default_json = json.dumps(default_spec, ensure_ascii=False)
    human_labels = {
        k: normalize.format_spec_human(k) for k in series
    }
    human_json = json.dumps(human_labels, ensure_ascii=False)

    page = f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Mac Studio Watch — 国内価格監視</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>
  :root {{
    --bg0: #0e1412;
    --bg1: #15201b;
    --ink: #e8f0ea;
    --muted: #8fa397;
    --line: rgba(232,240,234,0.12);
    --accent: #3dd68c;
    --accent2: #7eb8ff;
    --teal: #2ec4b6;
    --warn: #ffb454;
    --hot: #ff6b6b;
    --panel: rgba(21, 32, 27, 0.72);
  }}
  * {{ box-sizing: border-box; }}
  html {{ scroll-behavior: smooth; }}
  body {{
    margin: 0;
    font-family: "Avenir Next", "Hiragino Sans", "Hiragino Kaku Gothic ProN", sans-serif;
    color: var(--ink);
    background:
      radial-gradient(900px 500px at 85% -10%, rgba(46,196,182,0.16), transparent 55%),
      radial-gradient(700px 480px at -5% 20%, rgba(61,214,140,0.12), transparent 50%),
      linear-gradient(165deg, var(--bg0), var(--bg1) 45%, #101816);
    min-height: 100vh;
  }}
  a {{ color: var(--accent2); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}

  .hero {{
    position: relative;
    padding: 3.2rem 1.5rem 2.2rem;
    overflow: hidden;
    border-bottom: 1px solid var(--line);
  }}
  .hero::before {{
    content: "";
    position: absolute; inset: 0;
    background:
      linear-gradient(90deg, transparent 0%, rgba(46,196,182,0.05) 50%, transparent 100%),
      repeating-linear-gradient(
        -12deg, transparent, transparent 18px,
        rgba(232,240,234,0.025) 18px, rgba(232,240,234,0.025) 19px
      );
    pointer-events: none;
  }}
  .hero-inner {{ position: relative; max-width: 1120px; margin: 0 auto; }}
  .brand {{
    font-size: clamp(2.3rem, 5vw, 3.5rem);
    font-weight: 700;
    letter-spacing: -0.03em;
    line-height: 1.05;
    margin: 0 0 0.7rem;
  }}
  .brand span {{ color: var(--teal); }}
  .lede {{
    max-width: 36rem;
    font-size: 1.02rem;
    color: var(--muted);
    line-height: 1.55;
    margin: 0 0 1.35rem;
  }}
  .hero-meta {{
    display: flex; flex-wrap: wrap; gap: 0.7rem 1.2rem;
    font-size: 0.9rem; color: var(--muted);
  }}
  .hero-meta strong {{ color: var(--ink); font-weight: 600; }}

  main {{
    max-width: 1120px;
    margin: 0 auto;
    padding: 1.75rem 1.25rem 4rem;
  }}
  .grid-stats {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 0.9rem;
    margin-bottom: 1.2rem;
  }}
  @media (max-width: 900px) {{
    .grid-stats {{ grid-template-columns: 1fr 1fr; }}
  }}
  @media (max-width: 520px) {{
    .grid-stats {{ grid-template-columns: 1fr; }}
  }}
  .stat {{
    border: 1px solid var(--line);
    background: var(--panel);
    backdrop-filter: blur(8px);
    border-radius: 14px;
    padding: 1.05rem 1.15rem;
  }}
  .stat h2 {{
    margin: 0 0 0.4rem;
    font-size: 0.72rem;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--muted);
    font-weight: 600;
  }}
  .stat .big {{
    font-size: 1.7rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--accent);
    margin: 0 0 0.3rem;
  }}
  .stat .big.warn {{ color: var(--warn); }}
  .stat .big.hot {{ color: var(--hot); }}
  .muted {{ color: var(--muted); font-size: 0.88rem; line-height: 1.45; margin: 0.3rem 0 0; }}

  .dod-badge {{
    display: inline-block;
    margin-top: 0.35rem;
    font-size: 0.85rem;
    font-weight: 600;
    padding: 0.28rem 0.65rem;
    border-radius: 8px;
    border: 1px solid var(--line);
  }}
  .dod-up {{ color: var(--hot); background: rgba(255,107,107,0.12); }}
  .dod-down {{ color: var(--accent); background: rgba(61,214,140,0.12); }}
  .dod-flat {{ color: var(--muted); }}

  .gauge-track {{
    position: relative;
    height: 10px;
    background: rgba(232,240,234,0.1);
    border-radius: 999px;
    margin: 0.75rem 0 0.35rem;
  }}
  .gauge-fill {{
    height: 100%;
    border-radius: 999px;
    background: linear-gradient(90deg, var(--accent), var(--warn), var(--hot));
    opacity: 0.85;
  }}
  .gauge-mark {{
    position: absolute; top: -3px; width: 3px; height: 16px;
    background: #fff; border-radius: 2px;
    transform: translateX(-50%);
    box-shadow: 0 0 0 2px rgba(14,20,18,0.8);
  }}

  section.block {{
    border: 1px solid var(--line);
    background: var(--panel);
    backdrop-filter: blur(8px);
    border-radius: 16px;
    padding: 1.2rem 1.3rem 1.35rem;
    margin-bottom: 1.1rem;
  }}
  section.block > h2 {{
    margin: 0 0 0.85rem;
    font-size: 1.12rem;
    font-weight: 600;
    letter-spacing: -0.01em;
  }}
  .toolbar {{
    display: flex; flex-wrap: wrap; gap: 0.7rem; align-items: center;
    margin-bottom: 0.7rem;
  }}
  select, .sort-select {{
    font: inherit;
    color: var(--ink);
    background: #0f1915;
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 0.5rem 0.75rem;
    min-height: 44px;
  }}
  #chart {{ height: 420px; }}

  .refurb-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
    gap: 0.85rem;
  }}
  .refurb-card {{
    display: block;
    border: 1px solid var(--line);
    border-radius: 12px;
    padding: 1rem 1.05rem;
    background: rgba(14,20,18,0.55);
    color: inherit;
    text-decoration: none;
    transition: border-color .15s, transform .15s;
  }}
  .refurb-card:hover {{
    border-color: var(--teal);
    text-decoration: none;
    transform: translateY(-1px);
  }}
  .refurb-card.ultra {{ border-color: rgba(255,180,84,0.5); }}
  .refurb-kicker {{
    font-size: 0.72rem; letter-spacing: 0.08em; text-transform: uppercase;
    color: var(--muted); margin-bottom: 0.35rem;
  }}
  .refurb-card.ultra .refurb-kicker {{ color: var(--warn); }}
  .refurb-price {{ font-size: 1.5rem; font-weight: 700; letter-spacing: -0.02em; }}
  .refurb-meta {{ font-size: 0.85rem; color: var(--muted); margin: 0.2rem 0 0.4rem; }}
  .refurb-spec {{ font-size: 0.9rem; margin-bottom: 0.35rem; }}
  .refurb-title {{ font-size: 0.85rem; line-height: 1.4; opacity: 0.88; }}

  .tabs {{
    display: flex; flex-wrap: wrap; gap: 0.45rem;
    margin-bottom: 0.85rem;
  }}
  .tab {{
    font: inherit;
    font-size: 0.9rem;
    color: var(--muted);
    background: transparent;
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 0.55rem 1rem;
    min-height: 44px;
    cursor: pointer;
  }}
  .tab.on {{
    color: var(--ink);
    border-color: var(--teal);
    background: rgba(46,196,182,0.12);
  }}
  .tab-panel {{ display: none; }}
  .tab-panel.on {{ display: block; }}

  .filters {{
    display: flex; flex-wrap: wrap; gap: 0.45rem;
    margin-bottom: 0.7rem;
  }}
  .chip {{
    font: inherit;
    font-size: 0.82rem;
    color: var(--muted);
    background: transparent;
    border: 1px solid var(--line);
    border-radius: 999px;
    padding: 0.4rem 0.85rem;
    min-height: 40px;
    cursor: pointer;
  }}
  .chip.on, .chip:hover {{
    color: var(--ink);
    border-color: var(--accent);
  }}

  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 0.88rem;
  }}
  th, td {{
    text-align: left;
    padding: 0.6rem 0.5rem;
    border-bottom: 1px solid var(--line);
    vertical-align: top;
  }}
  th {{
    color: var(--muted);
    font-weight: 600;
    font-size: 0.75rem;
    letter-spacing: 0.04em;
    white-space: nowrap;
  }}
  th.sortable {{ cursor: pointer; user-select: none; }}
  th.sortable:hover {{ color: var(--ink); }}
  td.price {{
    font-family: "Avenir Next Condensed", "Menlo", "Hiragino Sans", monospace;
    font-weight: 600;
    white-space: nowrap;
  }}
  td.ram {{ white-space: nowrap; font-weight: 600; color: var(--teal); }}
  td.title {{ color: rgba(232,240,234,0.88); min-width: 10rem; }}
  .spec-h {{ font-weight: 500; }}
  .spec-key {{ margin-top: 0.2rem; }}
  code {{
    font-family: "Menlo", "Hiragino Sans", monospace;
    font-size: 0.7rem;
    background: rgba(46,196,182,0.08);
    padding: 0.1rem 0.3rem;
    border-radius: 5px;
    color: var(--muted);
  }}
  .btn {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-height: 36px;
    min-width: 48px;
    padding: 0.35rem 0.7rem;
    border-radius: 999px;
    border: 1px solid var(--line);
    color: var(--ink);
    font-size: 0.8rem;
  }}
  .btn:hover {{ border-color: var(--accent); color: var(--accent); text-decoration: none; }}
  .src {{
    display: inline-block;
    font-size: 0.75rem;
    padding: 0.2rem 0.45rem;
    border-radius: 6px;
    background: rgba(232,240,234,0.06);
  }}
  .src-apple_refurb {{ color: var(--warn); }}
  .src-kakaku {{ color: var(--accent2); }}
  .src-mercari {{ color: #f0a0c0; }}
  .tag {{
    display: inline-block;
    font-size: 0.68rem;
    padding: 0.12rem 0.42rem;
    border-radius: 999px;
    margin-left: 0.25rem;
    vertical-align: middle;
  }}
  .tag-ultra {{ background: rgba(255,180,84,0.18); color: var(--warn); }}

  .spread.pos {{ color: var(--hot); font-weight: 600; }}
  .spread.neg {{ color: var(--accent); font-weight: 600; }}

  .health-row {{
    display: flex; flex-direction: column; gap: 0.45rem;
    font-size: 0.88rem;
  }}
  .health.ok {{ color: var(--accent); }}
  .health.fail {{ color: var(--hot); }}
  .health.skip {{ color: var(--warn); }}

  .table-wrap {{
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    margin: 0 -0.25rem;
    padding: 0 0.25rem;
  }}
  footer {{
    max-width: 1120px;
    margin: 0 auto;
    padding: 0 1.25rem 3rem;
    color: var(--muted);
    font-size: 0.8rem;
  }}
</style>
</head>
<body>
  <header class="hero">
    <div class="hero-inner">
      <h1 class="brand">Mac Studio <span>Watch</span></h1>
      <p class="lede">国内の在庫と相場を、毎日自動で集めた読み取り専用の価格ボード。買う操作は一切しません。</p>
      <div class="hero-meta">
        <div>最終更新 <strong>{_esc(now)} JST</strong></div>
        <div>{_esc(info.get("next_update") or "")}</div>
        <div>出品中 <strong>{len(inv)} 件</strong></div>
        <div>成約(30日) <strong>{len(sold)} 件</strong></div>
      </div>
    </div>
  </header>

  <main>
    <div class="grid-stats">
      <div class="stat">
        <h2>買い時ゲージ（新品最安）</h2>
        <div class="big">{_esc(gauge.get("label") or "—")}</div>
        {gauge_bar}
        <p class="muted">いまの新品最安 {_esc(_yen(info.get("new_min")))}</p>
      </div>
      <div class="stat">
        <h2>中古 ÷ 新品</h2>
        <div class="big {"warn" if spread is not None and spread >= 1 else ""}">{_esc(spread_txt)}</div>
        <p class="muted">{_esc(spread_note)}。成約中央値7日（{info["sold_n"]}件） {_esc(_yen(info.get("sold_med")))}</p>
      </div>
      <div class="stat">
        <h2>整備済件数</h2>
        <div class="big {"hot" if any(c.get("ultra") for c in info["refurb_cards"]) else ""}">{len(info["refurb_cards"])} 件</div>
        <p class="muted">Ultra が出たら Discord に通知します（RAM問わず）。</p>
      </div>
      <div class="stat">
        <h2>前日比（価格.com最安）</h2>
        <div class="big">{_esc(_yen(dod.get("today")))}</div>
        {dod_badge if dod_badge else '<p class="muted">前日データなし</p>'}
      </div>
    </div>

    <section class="block">
      <h2>Apple整備済品ハイライト</h2>
      <div class="refurb-grid">
        {''.join(refurb_html)}
      </div>
    </section>

    <section class="block">
      <h2>スペック別・日次価格推移</h2>
      <div class="toolbar">
        <label>スペック
          <select id="specSelect"></select>
        </label>
        <span class="muted">線: 新品最安 / 整備済 / 成約中央値 / 出品最安（空系列は非表示）</span>
      </div>
      <div id="chart"></div>
    </section>

    <section class="block">
      <h2>スペック別・いま一番安い在庫</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>スペック</th><th>メモリ</th><th>価格</th><th>ソース</th><th>状態</th><th></th></tr></thead>
          <tbody>
            {''.join(cheap_rows) if cheap_rows else '<tr><td colspan="6">まだ十分な在庫データがありません</td></tr>'}
          </tbody>
        </table>
      </div>
    </section>

    <section class="block">
      <h2>一覧</h2>
      <div class="tabs" id="mainTabs" role="tablist">
        <button type="button" class="tab on" data-tab="ask">出品中</button>
        <button type="button" class="tab" data-tab="sold7">成約(7日)</button>
        <button type="button" class="tab" data-tab="sold30">成約(30日)</button>
      </div>

      <div class="tab-panel on" id="panel-ask">
        <div class="filters" id="invFilters">
          <button type="button" class="chip on" data-filter="all">すべて</button>
          <button type="button" class="chip" data-filter="apple_refurb">整備済</button>
          <button type="button" class="chip" data-filter="kakaku">価格.com</button>
          <button type="button" class="chip" data-filter="mercari">メルカリ</button>
          <button type="button" class="chip" data-filter="ultra">Ultra</button>
          <button type="button" class="chip" data-filter="ram64">64GB+</button>
          <button type="button" class="chip" data-filter="ram96">96GB+</button>
          <button type="button" class="chip" data-filter="ramna">RAM不明</button>
        </div>
        <div class="toolbar">
          <label>ソート
            <select class="sort-select" id="invSort">
              <option value="price-asc">価格 安い順</option>
              <option value="price-desc">価格 高い順</option>
              <option value="source">ソース</option>
              <option value="spec">スペック</option>
              <option value="ram-desc">メモリ 多い順</option>
              <option value="ram-asc">メモリ 少ない順</option>
            </select>
          </label>
        </div>
        <div class="table-wrap">
          <table id="invTable">
            <thead>
              <tr>
                <th>ソース</th><th>スペック</th><th>メモリ</th><th>価格</th>
                <th>状態/グレード</th><th>タイトル</th><th>リンク</th>
              </tr>
            </thead>
            <tbody>
              {inv_rows}
            </tbody>
          </table>
        </div>
      </div>

      <div class="tab-panel" id="panel-sold">
        <div class="filters" id="soldFilters">
          <button type="button" class="chip on" data-filter="all">すべて</button>
          <button type="button" class="chip" data-filter="ultra">Ultra</button>
          <button type="button" class="chip" data-filter="ram64">64GB+</button>
          <button type="button" class="chip" data-filter="ram96">96GB+</button>
          <button type="button" class="chip" data-filter="ramna">RAM不明</button>
        </div>
        <div class="toolbar">
          <label>ソート
            <select class="sort-select" id="soldSort">
              <option value="date-desc">日付 新しい順</option>
              <option value="price-asc">価格 安い順</option>
              <option value="price-desc">価格 高い順</option>
              <option value="spec">スペック</option>
              <option value="ram-desc">メモリ 多い順</option>
            </select>
          </label>
        </div>
        <div class="table-wrap">
          <table id="soldTable">
            <thead>
              <tr>
                <th>ソース</th><th>スペック</th><th>メモリ</th><th>価格</th>
                <th>状態/グレード</th><th>日付</th><th>タイトル</th><th>リンク</th>
              </tr>
            </thead>
            <tbody>
              {sold_rows}
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <section class="block">
      <h2>出品最安 vs 成約中央値（スペック別）</h2>
      <p class="muted" style="margin-top:-0.4rem;margin-bottom:0.75rem;">「+X% vs 成約」は出品が成約相場より高いことを示します。</p>
      <div class="table-wrap">
        <table>
          <thead><tr><th>スペック</th><th>出品最安</th><th>成約中央値(7日)</th><th>乖離</th></tr></thead>
          <tbody>
            {''.join(spread_rows) if spread_rows else '<tr><td colspan="4">比較できるデータがまだありません</td></tr>'}
          </tbody>
        </table>
      </div>
    </section>

    <section class="block">
      <h2>取得の健康状態</h2>
      <div class="health-row">
        {' '.join(health_bits) if health_bits else '<span class="muted">ログなし</span>'}
      </div>
      <p class="muted">1ソースが落ちても他は止めません。失敗は欠測のまま残し、数字を埋めません。</p>
    </section>
  </main>

  <footer>
    Mac Studio Watch v1.1 · L0読み取り / L1通知のみ · データ正本は収集した一次情報 · Plotly以外の外部通信なし
  </footer>

<script>
const SERIES = {plot_payload};
const DEFAULT_SPEC = {default_json};
const HUMAN = {human_json};
const sel = document.getElementById('specSelect');

function hasData(arr) {{
  return Array.isArray(arr) && arr.some(v => v !== null && v !== undefined);
}}

const keys = Object.keys(SERIES).filter(k => {{
  const s = SERIES[k];
  return hasData(s.new_min) || hasData(s.refurb_min) || hasData(s.sold_med) || hasData(s.ask_min);
}}).sort();

keys.forEach(k => {{
  const o = document.createElement('option');
  o.value = k;
  o.textContent = HUMAN[k] || k;
  if (k === DEFAULT_SPEC) o.selected = true;
  sel.appendChild(o);
}});

function draw(key) {{
  const s = SERIES[key];
  const el = document.getElementById('chart');
  if (!s) {{
    el.innerHTML = '<p class="muted">このスペックの推移はまだありません</p>';
    return;
  }}
  const defs = [
    {{y:s.new_min, name:'新品最安', color:'#7eb8ff', dash:undefined, w:2}},
    {{y:s.refurb_min, name:'整備済品', color:'#ffb454', dash:undefined, w:2}},
    {{y:s.sold_med, name:'メルカリ成約中央値', color:'#3dd68c', dash:'dot', w:2}},
    {{y:s.ask_min, name:'メルカリ出品最安', color:'#f0a0c0', dash:undefined, w:1.5}},
  ];
  const traces = defs.filter(d => hasData(d.y)).map(d => ({{
    x: s.dates, y: d.y, name: d.name, mode: 'lines+markers',
    line: {{color: d.color, width: d.w, dash: d.dash}},
    marker: {{size: 6}}, connectgaps: false
  }}));
  if (!traces.length) {{
    el.innerHTML = '<p class="muted">このスペックの推移はまだありません</p>';
    return;
  }}
  Plotly.newPlot('chart', traces, {{
    margin: {{t:16, r:16, b:48, l:72}},
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: {{color:'#c5d4c9', family:'Avenir Next, Hiragino Sans, sans-serif'}},
    xaxis: {{title:'日付', gridcolor:'rgba(232,240,234,0.08)', zeroline:false}},
    yaxis: {{title:'円', tickformat:',.0f', gridcolor:'rgba(232,240,234,0.08)', zeroline:false}},
    legend: {{orientation:'h', y:1.12}},
    hovermode: 'x unified',
  }}, {{displayModeBar:false, responsive:true}});
}}
sel.addEventListener('change', () => draw(sel.value));
if (keys.length) {{
  const start = keys.includes(DEFAULT_SPEC) ? DEFAULT_SPEC : keys[0];
  sel.value = start;
  draw(start);
}} else {{
  document.getElementById('chart').innerHTML = '<p class="muted">推移データがまだありません。数日たつと線が伸びます。</p>';
}}

/* tabs */
const soldDays = {{ sold7: 7, sold30: 30 }};
let soldWindow = 7;
document.getElementById('mainTabs').addEventListener('click', (e) => {{
  const btn = e.target.closest('.tab');
  if (!btn) return;
  document.querySelectorAll('#mainTabs .tab').forEach(t => t.classList.remove('on'));
  btn.classList.add('on');
  const tab = btn.dataset.tab;
  const askPanel = document.getElementById('panel-ask');
  const soldPanel = document.getElementById('panel-sold');
  if (tab === 'ask') {{
    askPanel.classList.add('on');
    soldPanel.classList.remove('on');
  }} else {{
    askPanel.classList.remove('on');
    soldPanel.classList.add('on');
    soldWindow = soldDays[tab] || 30;
    applySoldFilter();
  }}
}});

function matchFilter(tr, f) {{
  const src = tr.dataset.source || '';
  const ultra = tr.dataset.ultra === '1';
  const ram = parseInt(tr.dataset.ram, 10);
  const ramUnknown = tr.dataset.ramUnknown === '1';
  if (f === 'all') return true;
  if (f === 'apple_refurb' || f === 'kakaku' || f === 'mercari') return src === f;
  if (f === 'ultra') return ultra;
  if (f === 'ram64') return !ramUnknown && ram >= 64;
  if (f === 'ram96') return !ramUnknown && ram >= 96;
  if (f === 'ramna') return ramUnknown;
  return true;
}}

function sortRows(tbody, mode) {{
  const rows = [...tbody.querySelectorAll('tr')].filter(tr => !tr.classList.contains('empty'));
  const keyNum = (tr, name) => parseInt(tr.dataset[name], 10);
  rows.sort((a, b) => {{
    if (mode === 'price-asc') return keyNum(a,'price') - keyNum(b,'price');
    if (mode === 'price-desc') return keyNum(b,'price') - keyNum(a,'price');
    if (mode === 'ram-asc') return keyNum(a,'ram') - keyNum(b,'ram');
    if (mode === 'ram-desc') return keyNum(b,'ram') - keyNum(a,'ram');
    if (mode === 'source') return (a.dataset.source||'').localeCompare(b.dataset.source||'');
    if (mode === 'spec') return (a.dataset.spec||'').localeCompare(b.dataset.spec||'');
    if (mode === 'date-desc') return keyNum(a,'days') - keyNum(b,'days');
    return 0;
  }});
  rows.forEach(r => tbody.appendChild(r));
}}

let invFilter = 'all';
function applyInvFilter() {{
  const tbody = document.querySelector('#invTable tbody');
  tbody.querySelectorAll('tr').forEach(tr => {{
    if (tr.classList.contains('empty')) return;
    tr.style.display = matchFilter(tr, invFilter) ? '' : 'none';
  }});
}}
document.getElementById('invFilters').addEventListener('click', (e) => {{
  const btn = e.target.closest('.chip');
  if (!btn) return;
  document.querySelectorAll('#invFilters .chip').forEach(c => c.classList.remove('on'));
  btn.classList.add('on');
  invFilter = btn.dataset.filter;
  applyInvFilter();
}});
document.getElementById('invSort').addEventListener('change', (e) => {{
  sortRows(document.querySelector('#invTable tbody'), e.target.value);
  applyInvFilter();
}});

let soldFilter = 'all';
function applySoldFilter() {{
  const tbody = document.querySelector('#soldTable tbody');
  tbody.querySelectorAll('tr').forEach(tr => {{
    if (tr.classList.contains('empty')) return;
    const days = parseInt(tr.dataset.days, 10) || 0;
    const inWindow = days <= soldWindow;
    tr.style.display = (inWindow && matchFilter(tr, soldFilter)) ? '' : 'none';
  }});
}}
document.getElementById('soldFilters').addEventListener('click', (e) => {{
  const btn = e.target.closest('.chip');
  if (!btn) return;
  document.querySelectorAll('#soldFilters .chip').forEach(c => c.classList.remove('on'));
  btn.classList.add('on');
  soldFilter = btn.dataset.filter;
  applySoldFilter();
}});
document.getElementById('soldSort').addEventListener('change', (e) => {{
  sortRows(document.querySelector('#soldTable tbody'), e.target.value);
  applySoldFilter();
}});
</script>
</body>
</html>
"""
    return page


if __name__ == "__main__":
    generate()
