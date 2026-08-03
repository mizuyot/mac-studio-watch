#!/usr/bin/env python3
"""
Mac Studio 価格監視サイト（静的HTML）。
外部通信は Plotly CDN のみ。数値はDB正本のみ（推定なし）。
"""
from __future__ import annotations

import html as html_lib
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any, Optional
from zoneinfo import ZoneInfo

import db
import normalize

JST = ZoneInfo("Asia/Tokyo")
ROOT = Path(__file__).resolve().parent
OUT_DIR = Path.home() / "Documents" / "yotabot" / "成果物" / "mac_studio_watch"
OUT_FILE = OUT_DIR / "index.html"
# GitHub Pages 用（リポジトリの docs/）
DOCS_FILE = ROOT / "docs" / "index.html"

SOURCE_LABEL = {
    "apple_refurb": "Apple整備済",
    "apple_new": "Apple定価",
    "kakaku": "価格.com",
    "mercari": "メルカリ",
}
COND_LABEL = {"new": "新品", "refurb": "整備済", "used": "中古"}

# 本体としてあり得ない安値は一覧から除外（欠測扱い・捏造しない）
MIN_BODY_JPY = 150_000


def _yen(n: Optional[int]) -> str:
    if n is None:
        return "—"
    return f"¥{n:,}"


def _esc(s: Any) -> str:
    return html_lib.escape("" if s is None else str(s))


def _display_spec(title: str, spec_key: str) -> str:
    """保存時 UNKNOWN でも型番ヒントで表示用キーを補う（DBは書き換えない）。"""
    if spec_key and spec_key != "UNKNOWN":
        return spec_key
    return normalize.normalize_title(title or "", use_ai=False)


def _current_inventory() -> list[dict[str, Any]]:
    rows = db.query(
        """
        SELECT DISTINCT ON (source, COALESCE(url, title_raw))
          source, spec_key, title_raw, price_jpy, condition, is_sold, in_stock, url, fetched_at
        FROM mac_studio_prices
        WHERE fetched_at > now() - interval '36 hours'
          AND COALESCE(is_sold, false) = false
          AND (in_stock IS NULL OR in_stock = true)
          AND source <> 'apple_new'
        ORDER BY source, COALESCE(url, title_raw), fetched_at DESC
        """
    )
    out = []
    for r in rows:
        price = r.get("price_jpy")
        if price is not None and price < MIN_BODY_JPY:
            continue
        r = dict(r)
        r["spec_key"] = _display_spec(r.get("title_raw") or "", r.get("spec_key") or "UNKNOWN")
        # 付属品・不明すぎるものは後ろへ
        out.append(r)
    out.sort(
        key=lambda r: (
            0 if r["spec_key"] != "UNKNOWN" else 1,
            r["price_jpy"] is None,
            r["price_jpy"] or 10**12,
            r["spec_key"],
        )
    )
    return out


def _daily_series() -> dict[str, dict[str, list]]:
    rows = db.query(
        """
        SELECT fetched_at::date AS d, source, spec_key, title_raw, price_jpy, is_sold
        FROM mac_studio_prices
        WHERE price_jpy IS NOT NULL
          AND price_jpy >= %s
          AND fetched_at > now() - interval '90 days'
        ORDER BY d
        """,
        (MIN_BODY_JPY,),
    )
    bucket: dict[tuple, list[int]] = defaultdict(list)
    for r in rows:
        spec = _display_spec(r.get("title_raw") or "", r.get("spec_key") or "UNKNOWN")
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
        series = {"dates": dates, "new_min": [], "refurb_min": [], "sold_med": [], "ask_min": []}
        for d in dates:
            ns = bucket.get((spec, d, "new"), [])
            rs = bucket.get((spec, d, "refurb"), [])
            ss = bucket.get((spec, d, "sold"), [])
            aks = bucket.get((spec, d, "ask"), [])
            series["new_min"].append(min(ns) if ns else None)
            series["refurb_min"].append(min(rs) if rs else None)
            series["sold_med"].append(int(median(ss)) if ss else None)
            series["ask_min"].append(min(aks) if aks else None)
        vals = series["new_min"] + series["refurb_min"] + series["sold_med"] + series["ask_min"]
        if any(x is not None for x in vals):
            out[spec] = series
    return out


def _buy_gauge(current: Optional[int], history: list[int]) -> dict[str, Any]:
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


def _insights() -> dict[str, Any]:
    kakaku = db.query(
        """
        SELECT price_jpy, fetched_at::date AS d, title_raw, spec_key, url
        FROM mac_studio_prices
        WHERE source='kakaku' AND price_jpy IS NOT NULL AND price_jpy >= %s
          AND fetched_at > now() - interval '90 days'
        ORDER BY fetched_at
        """,
        (MIN_BODY_JPY,),
    )
    by_d: dict[str, list[int]] = defaultdict(list)
    for r in kakaku:
        by_d[str(r["d"])].append(r["price_jpy"])
    daily_mins = [min(v) for _, v in sorted(by_d.items())]
    current_min = daily_mins[-1] if daily_mins else None
    gauge = _buy_gauge(current_min, daily_mins)

    # 中古成約中央値
    sold = db.query(
        """
        SELECT price_jpy, title_raw, spec_key FROM mac_studio_prices
        WHERE source='mercari' AND is_sold=true AND price_jpy IS NOT NULL
          AND price_jpy >= %s
          AND fetched_at > now() - interval '7 days'
        """,
        (MIN_BODY_JPY,),
    )
    sold_prices = [r["price_jpy"] for r in sold]
    sold_med = int(median(sold_prices)) if sold_prices else None
    spread = round(sold_med / current_min, 3) if sold_med and current_min else None

    # 整備済 vs 定価
    refurb = db.query(
        """
        SELECT DISTINCT ON (title_raw)
          title_raw, spec_key, price_jpy, url, fetched_at
        FROM mac_studio_prices
        WHERE source='apple_refurb'
          AND fetched_at > now() - interval '24 hours'
          AND COALESCE(in_stock, true)=true
        ORDER BY title_raw, fetched_at DESC
        """
    )
    msrp_rows = db.query(
        """
        SELECT DISTINCT ON (spec_key)
          spec_key, price_jpy FROM mac_studio_prices
        WHERE source='apple_new' AND price_jpy IS NOT NULL
          AND fetched_at > now() - interval '7 days'
        ORDER BY spec_key, fetched_at DESC
        """
    )
    msrp_by_chip: dict[str, int] = {}
    for r in msrp_rows:
        chip = (r["spec_key"] or "").split("/")[0]
        if chip and chip not in msrp_by_chip:
            msrp_by_chip[chip] = r["price_jpy"]
        # より近いフルキーも保持
        msrp_by_chip[r["spec_key"]] = r["price_jpy"]

    refurb_cards = []
    for r in refurb:
        spec = _display_spec(r["title_raw"], r["spec_key"])
        chip = spec.split("/")[0]
        msrp = msrp_by_chip.get(spec) or msrp_by_chip.get(chip)
        price = r["price_jpy"]
        off = None
        if msrp and price and msrp > 0:
            off = round((1 - price / msrp) * 100)
        # 狙い: Ultra + RAM96+
        target = normalize.is_alert_target(spec) or (
            chip in ("M3Ultra", "M4Ultra")
            and (normalize.parse_ram_from_key(spec) or 0) >= 96
        )
        # RAM不明の Ultra も「要確認」としてマーク
        watch = chip in ("M3Ultra", "M4Ultra")
        refurb_cards.append(
            {
                "title": r["title_raw"],
                "spec": spec,
                "price": price,
                "msrp": msrp,
                "off_pct": off,
                "url": r.get("url"),
                "target": target,
                "watch": watch,
            }
        )

    # スペック別の最安スナップショット
    inv = _current_inventory()
    by_spec: dict[str, dict] = {}
    for r in inv:
        spec = r["spec_key"]
        if spec == "UNKNOWN" or r["price_jpy"] is None:
            continue
        cur = by_spec.get(spec)
        if cur is None or r["price_jpy"] < cur["price"]:
            by_spec[spec] = {
                "spec": spec,
                "price": r["price_jpy"],
                "source": r["source"],
                "url": r.get("url"),
                "condition": r.get("condition"),
            }
    cheapest = sorted(by_spec.values(), key=lambda x: x["price"])[:8]

    # 取得ヘルス
    health = db.query(
        """
        SELECT DISTINCT ON (source)
          source, status, items_count, error_msg, fetched_at
        FROM mac_studio_fetch_log
        ORDER BY source, fetched_at DESC
        """
    )

    return {
        "gauge": gauge,
        "spread": spread,
        "sold_med": sold_med,
        "new_min": current_min,
        "refurb_cards": refurb_cards,
        "cheapest": cheapest,
        "health": health,
        "sold_n": len(sold_prices),
    }


def generate(out_path: Optional[Path] = None) -> Path:
    out_path = out_path or OUT_FILE
    out_path.parent.mkdir(parents=True, exist_ok=True)

    inv = _current_inventory()
    series = _daily_series()
    info = _insights()
    now = datetime.now(JST).strftime("%Y-%m-%d %H:%M")

    page = _render_html(inv, series, info, now)
    out_path.write_text(page, encoding="utf-8")
    print(f"[dashboard] wrote {out_path}")

    # GitHub Pages 用にも同じ内容を書く（明示パス指定時はスキップ）
    if out_path.resolve() != DOCS_FILE.resolve():
        DOCS_FILE.parent.mkdir(parents=True, exist_ok=True)
        DOCS_FILE.write_text(page, encoding="utf-8")
        print(f"[dashboard] wrote {DOCS_FILE}")
    return out_path


def _render_html(inv, series, info, now: str) -> str:
    # --- inventory rows ---
    inv_rows = []
    for r in inv:
        url = r.get("url") or ""
        link = f'<a class="btn" href="{_esc(url)}" target="_blank" rel="noopener">見る</a>' if url else ""
        src = SOURCE_LABEL.get(r["source"], r["source"])
        cond = COND_LABEL.get(r.get("condition") or "", r.get("condition") or "")
        spec = r["spec_key"]
        badge = ""
        chip = spec.split("/")[0] if spec != "UNKNOWN" else ""
        if chip in ("M3Ultra", "M4Ultra"):
            ram = normalize.parse_ram_from_key(spec)
            if ram and ram >= 96:
                badge = '<span class="tag tag-hot">狙い</span>'
            else:
                badge = '<span class="tag tag-watch">Ultra</span>'
        inv_rows.append(
            "<tr>"
            f"<td><span class='src src-{_esc(r['source'])}'>{_esc(src)}</span></td>"
            f"<td><code>{_esc(spec)}</code> {badge}</td>"
            f"<td class='price'>{_esc(_yen(r.get('price_jpy')))}</td>"
            f"<td>{_esc(cond)}</td>"
            f"<td class='title'>{_esc((r.get('title_raw') or '')[:90])}</td>"
            f"<td>{link}</td>"
            "</tr>"
        )

    # refurb highlight
    refurb_html = []
    for c in info["refurb_cards"]:
        cls = "refurb-card hot" if c["target"] else ("refurb-card watch" if c["watch"] else "refurb-card")
        off = f"定価比 −{c['off_pct']}%" if c["off_pct"] is not None else "定価比 —"
        url = c.get("url") or "#"
        refurb_html.append(
            f'<a class="{cls}" href="{_esc(url)}" target="_blank" rel="noopener">'
            f'<div class="refurb-kicker">{"狙いスペック" if c["target"] else ("Ultra在庫" if c["watch"] else "整備済品")}</div>'
            f'<div class="refurb-price">{_esc(_yen(c["price"]))}</div>'
            f'<div class="refurb-meta">{_esc(off)} · {_esc(c["spec"])}</div>'
            f'<div class="refurb-title">{_esc(c["title"][:100])}</div>'
            f"</a>"
        )
    if not refurb_html:
        refurb_html.append('<p class="muted">いま整備済品の在庫はありません。</p>')

    # cheapest chips
    cheap_rows = []
    for c in info["cheapest"]:
        url = c.get("url") or ""
        link = (
            f'<a href="{_esc(url)}" target="_blank" rel="noopener">見る</a>'
            if url
            else ""
        )
        cheap_rows.append(
            "<tr>"
            f"<td><code>{_esc(c['spec'])}</code></td>"
            f"<td class='price'>{_esc(_yen(c['price']))}</td>"
            f"<td>{_esc(SOURCE_LABEL.get(c['source'], c['source']))}</td>"
            f"<td>{_esc(COND_LABEL.get(c.get('condition') or '', c.get('condition') or ''))}</td>"
            f"<td>{link}</td>"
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
        health_bits.append(
            f'<span class="health {cls}">{mark} {_esc(label)} ({_esc(st)}/{_esc(n)})</span>'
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
        "中古のほうが安い傾向" if spread is not None and spread < 1
        else ("ほぼ同水準" if spread is not None and spread < 1.05
              else ("中古が高め" if spread is not None else "データ待ち"))
    )

    default_spec = ""
    # 優先表示: M3Ultra / M4Max
    for prefer in ("M3Ultra", "M4Max", "M4Ultra", "M2Ultra", "M1"):
        for k in series:
            if k.startswith(prefer):
                default_spec = k
                break
        if default_spec:
            break
    if not default_spec and series:
        default_spec = next(iter(series))

    plot_payload = json.dumps(series, ensure_ascii=False)
    default_json = json.dumps(default_spec, ensure_ascii=False)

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
      radial-gradient(900px 500px at 85% -10%, rgba(61,214,140,0.18), transparent 55%),
      radial-gradient(700px 480px at -5% 20%, rgba(126,184,255,0.12), transparent 50%),
      linear-gradient(165deg, var(--bg0), var(--bg1) 45%, #101816);
    min-height: 100vh;
  }}
  a {{ color: var(--accent2); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}

  .hero {{
    position: relative;
    padding: 3.5rem 1.5rem 2.5rem;
    overflow: hidden;
    border-bottom: 1px solid var(--line);
  }}
  .hero::before {{
    content: "";
    position: absolute; inset: 0;
    background:
      linear-gradient(90deg, transparent 0%, rgba(61,214,140,0.04) 50%, transparent 100%),
      repeating-linear-gradient(
        -12deg,
        transparent,
        transparent 18px,
        rgba(232,240,234,0.025) 18px,
        rgba(232,240,234,0.025) 19px
      );
    pointer-events: none;
  }}
  .hero-inner {{
    position: relative;
    max-width: 1120px;
    margin: 0 auto;
  }}
  .brand {{
    font-size: clamp(2.4rem, 5vw, 3.6rem);
    font-weight: 700;
    letter-spacing: -0.03em;
    line-height: 1.05;
    margin: 0 0 0.75rem;
  }}
  .brand span {{ color: var(--accent); }}
  .lede {{
    max-width: 34rem;
    font-size: 1.05rem;
    color: var(--muted);
    line-height: 1.55;
    margin: 0 0 1.5rem;
  }}
  .hero-meta {{
    display: flex; flex-wrap: wrap; gap: 0.75rem 1.25rem;
    font-size: 0.9rem; color: var(--muted);
  }}
  .hero-meta strong {{ color: var(--ink); font-weight: 600; }}

  main {{
    max-width: 1120px;
    margin: 0 auto;
    padding: 1.75rem 1.25rem 4rem;
  }}
  .grid-3 {{
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 1rem;
    margin-bottom: 1.25rem;
  }}
  @media (max-width: 840px) {{
    .grid-3 {{ grid-template-columns: 1fr; }}
  }}
  .stat {{
    border: 1px solid var(--line);
    background: var(--panel);
    backdrop-filter: blur(8px);
    border-radius: 14px;
    padding: 1.1rem 1.2rem;
  }}
  .stat h2 {{
    margin: 0 0 0.45rem;
    font-size: 0.78rem;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--muted);
    font-weight: 600;
  }}
  .stat .big {{
    font-size: 1.85rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--accent);
    margin: 0 0 0.35rem;
  }}
  .stat .big.warn {{ color: var(--warn); }}
  .stat .big.hot {{ color: var(--hot); }}
  .muted {{ color: var(--muted); font-size: 0.88rem; line-height: 1.45; margin: 0.35rem 0 0; }}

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
    padding: 1.25rem 1.35rem 1.4rem;
    margin-bottom: 1.15rem;
  }}
  section.block > h2 {{
    margin: 0 0 0.9rem;
    font-size: 1.15rem;
    font-weight: 600;
    letter-spacing: -0.01em;
  }}
  .toolbar {{
    display: flex; flex-wrap: wrap; gap: 0.75rem; align-items: center;
    margin-bottom: 0.75rem;
  }}
  select {{
    font: inherit;
    color: var(--ink);
    background: #0f1915;
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 0.45rem 0.7rem;
  }}
  #chart {{ height: 420px; }}

  .refurb-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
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
    border-color: var(--accent2);
    text-decoration: none;
    transform: translateY(-1px);
  }}
  .refurb-card.hot {{ border-color: rgba(255,107,107,0.55); }}
  .refurb-card.watch {{ border-color: rgba(255,180,84,0.45); }}
  .refurb-kicker {{
    font-size: 0.72rem; letter-spacing: 0.1em; text-transform: uppercase;
    color: var(--muted); margin-bottom: 0.35rem;
  }}
  .refurb-card.hot .refurb-kicker {{ color: var(--hot); }}
  .refurb-card.watch .refurb-kicker {{ color: var(--warn); }}
  .refurb-price {{ font-size: 1.55rem; font-weight: 700; letter-spacing: -0.02em; }}
  .refurb-meta {{ font-size: 0.85rem; color: var(--muted); margin: 0.2rem 0 0.55rem; }}
  .refurb-title {{ font-size: 0.88rem; line-height: 1.4; color: var(--ink); opacity: 0.9; }}

  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 0.9rem;
  }}
  th, td {{
    text-align: left;
    padding: 0.55rem 0.45rem;
    border-bottom: 1px solid var(--line);
    vertical-align: top;
  }}
  th {{
    color: var(--muted);
    font-weight: 600;
    font-size: 0.78rem;
    letter-spacing: 0.04em;
  }}
  td.price {{
    font-family: "Avenir Next Condensed", "Menlo", "Hiragino Sans", monospace;
    font-weight: 600;
    white-space: nowrap;
  }}
  td.title {{ color: rgba(232,240,234,0.88); }}
  code {{
    font-family: "Menlo", "Hiragino Sans", monospace;
    font-size: 0.78rem;
    background: rgba(61,214,140,0.08);
    padding: 0.12rem 0.35rem;
    border-radius: 6px;
  }}
  .btn {{
    display: inline-block;
    padding: 0.25rem 0.6rem;
    border-radius: 999px;
    border: 1px solid var(--line);
    color: var(--ink);
    font-size: 0.78rem;
  }}
  .btn:hover {{ border-color: var(--accent); color: var(--accent); text-decoration: none; }}
  .src {{
    display: inline-block;
    font-size: 0.75rem;
    padding: 0.15rem 0.45rem;
    border-radius: 6px;
    background: rgba(232,240,234,0.06);
  }}
  .src-apple_refurb {{ color: var(--warn); }}
  .src-kakaku {{ color: var(--accent2); }}
  .src-mercari {{ color: #f0a0c0; }}
  .tag {{
    display: inline-block;
    font-size: 0.68rem;
    padding: 0.1rem 0.4rem;
    border-radius: 999px;
    margin-left: 0.25rem;
    vertical-align: middle;
  }}
  .tag-hot {{ background: rgba(255,107,107,0.18); color: var(--hot); }}
  .tag-watch {{ background: rgba(255,180,84,0.15); color: var(--warn); }}

  .health-row {{
    display: flex; flex-wrap: wrap; gap: 0.65rem 1rem;
    font-size: 0.85rem;
  }}
  .health.ok {{ color: var(--accent); }}
  .health.fail {{ color: var(--hot); }}
  .health.skip {{ color: var(--warn); }}

  .filters {{
    display: flex; flex-wrap: wrap; gap: 0.5rem;
    margin-bottom: 0.75rem;
  }}
  .chip {{
    font: inherit;
    font-size: 0.82rem;
    color: var(--muted);
    background: transparent;
    border: 1px solid var(--line);
    border-radius: 999px;
    padding: 0.3rem 0.75rem;
    cursor: pointer;
  }}
  .chip.on, .chip:hover {{
    color: var(--ink);
    border-color: var(--accent);
  }}
  footer {{
    max-width: 1120px;
    margin: 0 auto;
    padding: 0 1.25rem 3rem;
    color: var(--muted);
    font-size: 0.8rem;
  }}
  .table-wrap {{ overflow-x: auto; }}
</style>
</head>
<body>
  <header class="hero">
    <div class="hero-inner">
      <h1 class="brand">Mac Studio <span>Watch</span></h1>
      <p class="lede">国内の在庫と相場を、毎日自動で集めた読み取り専用の価格ボード。買う操作は一切しません。</p>
      <div class="hero-meta">
        <div>更新 <strong>{_esc(now)} JST</strong></div>
        <div>在庫表示 <strong>{len(inv)} 件</strong></div>
        <div>スペック系列 <strong>{len(series)}</strong></div>
      </div>
    </div>
  </header>

  <main>
    <div class="grid-3">
      <div class="stat">
        <h2>買い時ゲージ（新品最安）</h2>
        <div class="big">{_esc(gauge.get("label") or "—")}</div>
        {gauge_bar}
        <p class="muted">いまの新品最安目安 {_esc(_yen(info.get("new_min")))}</p>
      </div>
      <div class="stat">
        <h2>中古 ÷ 新品</h2>
        <div class="big {"warn" if spread is not None and spread >= 1 else ""}">{_esc(spread_txt)}</div>
        <p class="muted">{_esc(spread_note)}。メルカリ成約中央値（7日・{info["sold_n"]}件） {_esc(_yen(info.get("sold_med")))}</p>
      </div>
      <div class="stat">
        <h2>整備済品</h2>
        <div class="big {"hot" if any(c.get("target") for c in info["refurb_cards"]) else ""}">{len(info["refurb_cards"])} 件</div>
        <p class="muted">狙い: RAM 96GB以上の M3/M4 Ultra。出たらDiscordにも通知します。</p>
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
        <span class="muted">線: 新品最安 / 整備済 / メルカリ成約中央値 / メルカリ出品最安</span>
      </div>
      <div id="chart"></div>
    </section>

    <section class="block">
      <h2>スペック別・いま一番安い在庫</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>スペック</th><th>価格</th><th>ソース</th><th>状態</th><th></th></tr></thead>
          <tbody>
            {''.join(cheap_rows) if cheap_rows else '<tr><td colspan="5">まだ十分な在庫データがありません</td></tr>'}
          </tbody>
        </table>
      </div>
    </section>

    <section class="block">
      <h2>国内在庫一覧</h2>
      <div class="filters" id="filters">
        <button type="button" class="chip on" data-filter="all">すべて</button>
        <button type="button" class="chip" data-filter="apple_refurb">整備済</button>
        <button type="button" class="chip" data-filter="kakaku">価格.com</button>
        <button type="button" class="chip" data-filter="mercari">メルカリ</button>
        <button type="button" class="chip" data-filter="ultra">Ultraのみ</button>
      </div>
      <div class="table-wrap">
        <table id="invTable">
          <thead>
            <tr><th>ソース</th><th>スペック</th><th>価格</th><th>状態</th><th>タイトル</th><th></th></tr>
          </thead>
          <tbody>
            {''.join(inv_rows) if inv_rows else '<tr><td colspan="6">在庫データなし（次回収集待ち）</td></tr>'}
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
    Mac Studio Watch · L0読み取り / L1通知のみ · データ正本は収集した一次情報 · Plotly以外の外部通信なし
  </footer>

<script>
const SERIES = {plot_payload};
const DEFAULT_SPEC = {default_json};
const sel = document.getElementById('specSelect');
const keys = Object.keys(SERIES).sort();
keys.forEach(k => {{
  const o = document.createElement('option');
  o.value = k; o.textContent = k;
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
  const traces = [
    {{x:s.dates, y:s.new_min, name:'新品最安', mode:'lines+markers',
      line:{{color:'#7eb8ff', width:2}}, marker:{{size:6}}, connectgaps:false}},
    {{x:s.dates, y:s.refurb_min, name:'整備済品', mode:'lines+markers',
      line:{{color:'#ffb454', width:2}}, marker:{{size:6}}, connectgaps:false}},
    {{x:s.dates, y:s.sold_med, name:'メルカリ成約中央値', mode:'lines+markers',
      line:{{color:'#3dd68c', width:2, dash:'dot'}}, marker:{{size:6}}, connectgaps:false}},
    {{x:s.dates, y:s.ask_min, name:'メルカリ出品最安', mode:'lines+markers',
      line:{{color:'#f0a0c0', width:1.5}}, marker:{{size:5}}, connectgaps:false}},
  ];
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
if (keys.length) draw(sel.value || keys[0]);
else document.getElementById('chart').innerHTML = '<p class="muted">推移データがまだありません。数日たつと線が伸びます。</p>';

/* inventory filters */
const rows = [...document.querySelectorAll('#invTable tbody tr')];
document.getElementById('filters').addEventListener('click', (e) => {{
  const btn = e.target.closest('.chip');
  if (!btn) return;
  document.querySelectorAll('.chip').forEach(c => c.classList.remove('on'));
  btn.classList.add('on');
  const f = btn.dataset.filter;
  rows.forEach(tr => {{
    const src = (tr.querySelector('.src') || {{}}).className || '';
    const spec = (tr.querySelector('code') || {{}}).textContent || '';
    let show = true;
    if (f === 'apple_refurb') show = src.includes('apple_refurb');
    else if (f === 'kakaku') show = src.includes('kakaku');
    else if (f === 'mercari') show = src.includes('mercari');
    else if (f === 'ultra') show = /Ultra/i.test(spec);
    tr.style.display = show ? '' : 'none';
  }});
}});
</script>
</body>
</html>
"""
    return page


if __name__ == "__main__":
    generate()
