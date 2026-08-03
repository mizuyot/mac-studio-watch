#!/usr/bin/env python3
"""Mac Studio 価格監視 — PostgreSQL アクセス。"""
from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
# 自前 .env → Royal Pop .env の順で読む（Webhook/DB の流用）
load_dotenv(ROOT / ".env")
load_dotenv(Path.home() / "royalpop" / ".env")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS mac_studio_prices (
    id          SERIAL PRIMARY KEY,
    fetched_at  TIMESTAMPTZ NOT NULL,
    source      TEXT NOT NULL,
    spec_key    TEXT NOT NULL,
    title_raw   TEXT NOT NULL,
    price_jpy   INTEGER,
    condition   TEXT,
    is_sold     BOOLEAN DEFAULT FALSE,
    in_stock    BOOLEAN,
    url         TEXT,
    item_grade  TEXT
);
CREATE TABLE IF NOT EXISTS mac_studio_fetch_log (
    id          SERIAL PRIMARY KEY,
    fetched_at  TIMESTAMPTZ NOT NULL,
    source      TEXT NOT NULL,
    status      TEXT NOT NULL,
    items_count INTEGER,
    error_msg   TEXT
);
CREATE INDEX IF NOT EXISTS idx_msp_fetched ON mac_studio_prices(fetched_at);
CREATE INDEX IF NOT EXISTS idx_msp_source_spec ON mac_studio_prices(source, spec_key);
CREATE INDEX IF NOT EXISTS idx_msp_spec ON mac_studio_prices(spec_key);
CREATE INDEX IF NOT EXISTS idx_msfl_fetched ON mac_studio_fetch_log(fetched_at);
"""

ALTER_SQL = """
ALTER TABLE mac_studio_prices ADD COLUMN IF NOT EXISTS item_grade TEXT;
"""


def database_url() -> str:
    url = (
        os.environ.get("MACSTUDIO_DATABASE_URL")
        or os.environ.get("ROYALPOP_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or ""
    ).strip()
    if not url:
        raise RuntimeError(
            "MACSTUDIO_DATABASE_URL / ROYALPOP_DATABASE_URL が .env にありません"
        )
    return url


@contextmanager
def connect():
    conn = psycopg2.connect(database_url())
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_schema() -> None:
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)
            cur.execute(ALTER_SQL)


def insert_price(
    *,
    source: str,
    spec_key: str,
    title_raw: str,
    price_jpy: Optional[int],
    condition: Optional[str],
    is_sold: bool = False,
    in_stock: Optional[bool] = None,
    url: Optional[str] = None,
    item_grade: Optional[str] = None,
    fetched_at: Optional[datetime] = None,
    conn=None,
) -> None:
    ts = fetched_at or datetime.now(timezone.utc)
    sql = """
    INSERT INTO mac_studio_prices
      (fetched_at, source, spec_key, title_raw, price_jpy, condition, is_sold, in_stock, url, item_grade)
    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """
    args = (
        ts, source, spec_key, title_raw, price_jpy, condition,
        is_sold, in_stock, url, item_grade,
    )

    def _run(c):
        with c.cursor() as cur:
            cur.execute(sql, args)

    if conn is not None:
        _run(conn)
    else:
        with connect() as c:
            _run(c)


def insert_prices(rows: list[dict[str, Any]], fetched_at: Optional[datetime] = None) -> int:
    if not rows:
        return 0
    ts = fetched_at or datetime.now(timezone.utc)
    with connect() as conn:
        for r in rows:
            insert_price(
                source=r["source"],
                spec_key=r["spec_key"],
                title_raw=r["title_raw"],
                price_jpy=r.get("price_jpy"),
                condition=r.get("condition"),
                is_sold=bool(r.get("is_sold", False)),
                in_stock=r.get("in_stock"),
                url=r.get("url"),
                item_grade=r.get("item_grade"),
                fetched_at=ts,
                conn=conn,
            )
    return len(rows)


def log_fetch(
    source: str,
    status: str,
    items_count: Optional[int] = None,
    error_msg: Optional[str] = None,
    fetched_at: Optional[datetime] = None,
) -> None:
    ts = fetched_at or datetime.now(timezone.utc)
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO mac_studio_fetch_log
                  (fetched_at, source, status, items_count, error_msg)
                VALUES (%s,%s,%s,%s,%s)
                """,
                (ts, source, status, items_count, (error_msg or "")[:2000] or None),
            )


def query(sql: str, args: tuple = ()) -> list[dict]:
    with connect() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, args)
            return [dict(r) for r in cur.fetchall()]


def alert_already_sent_today(spec_key: str, price_jpy: int, day: str) -> bool:
    """当日の同一 spec_key+price で apple_refurb を既に通知済みか（フラグファイル）。"""
    flag = ROOT / "data" / f"alert_{day}.txt"
    key = f"{spec_key}|{price_jpy}"
    if not flag.exists():
        return False
    return key in flag.read_text(encoding="utf-8").splitlines()


def mark_alert_sent(spec_key: str, price_jpy: int, day: str) -> None:
    flag = ROOT / "data" / f"alert_{day}.txt"
    flag.parent.mkdir(parents=True, exist_ok=True)
    key = f"{spec_key}|{price_jpy}"
    with open(flag, "a", encoding="utf-8") as f:
        f.write(key + "\n")
