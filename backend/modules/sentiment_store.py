"""
SQLite history for Capital.com client sentiment (long/short %).

The Capital API returns only the current snapshot, so we poll and keep
14 days of samples for change metrics (15m / 1h / day).
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from modules import capital_data

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_DB_PATH = _DATA_DIR / "sentiment.db"
_lock = threading.Lock()
_initialized = False

_RETENTION_SEC = 14 * 24 * 3600
_RO = ZoneInfo("Europe/Bucharest")

DEFAULT_SYMBOLS = [
    "US100",
    "USA500",
    "US30",
    "GER40",
    "UK100",
    "GOLD",
    "OIL",
    "EURUSD",
    "GBPUSD",
    "USDJPY",
]


def _connect() -> sqlite3.Connection:
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def _ensure_schema() -> None:
    global _initialized
    if _initialized:
        return
    with _lock:
        if _initialized:
            return
        conn = _connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sentiment_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    epic TEXT NOT NULL,
                    long_pct REAL NOT NULL,
                    short_pct REAL NOT NULL,
                    ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sentiment_symbol_ts
                    ON sentiment_samples(symbol, ts DESC);
                """
            )
            conn.commit()
        finally:
            conn.close()
        _initialized = True


def record_samples(rows: list[dict[str, Any]], ts: float | None = None) -> int:
    """Insert a batch of sentiment snapshots. Returns rows written."""
    if not rows:
        return 0
    _ensure_schema()
    now = ts if ts is not None else time.time()
    cutoff = now - _RETENTION_SEC
    payload = [
        (
            str(r["symbol"]).upper().strip(),
            str(r.get("epic") or ""),
            float(r["long_pct"]),
            float(r["short_pct"]),
            now,
        )
        for r in rows
        if r.get("symbol") is not None
    ]
    with _lock:
        conn = _connect()
        try:
            conn.executemany(
                """
                INSERT INTO sentiment_samples(symbol, epic, long_pct, short_pct, ts)
                VALUES (?,?,?,?,?)
                """,
                payload,
            )
            conn.execute("DELETE FROM sentiment_samples WHERE ts < ?", (cutoff,))
            conn.commit()
        finally:
            conn.close()
    return len(payload)


def poll_once(symbols: list[str] | None = None) -> dict[str, Any]:
    """Fetch live Capital sentiment and persist. Safe to call from a poller."""
    wanted = symbols or DEFAULT_SYMBOLS
    rows = capital_data.fetch_client_sentiment(wanted)
    written = record_samples(rows)
    return {"fetched": len(rows), "written": written, "symbols": [r["symbol"] for r in rows]}


def _nearest_at_or_before(
    conn: sqlite3.Connection, symbol: str, target_ts: float
) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT long_pct, short_pct, ts FROM sentiment_samples
        WHERE symbol = ? AND ts <= ?
        ORDER BY ts DESC LIMIT 1
        """,
        (symbol, target_ts),
    ).fetchone()


def _day_start_ro(now: float | None = None) -> float:
    moment = time.time() if now is None else now
    local = time.localtime(moment)  # fallback if zoneinfo fails
    try:
        from datetime import datetime

        dt = datetime.fromtimestamp(moment, _RO)
        start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
        return start.timestamp()
    except Exception:  # noqa: BLE001
        return moment - (local.tm_hour * 3600 + local.tm_min * 60 + local.tm_sec)


def _delta(now_long: float, then: sqlite3.Row | None) -> float | None:
    if then is None:
        return None
    return round(now_long - float(then["long_pct"]), 2)


def _crowd_label(long_pct: float) -> str:
    if long_pct >= 70:
        return "extreme_long"
    if long_pct <= 30:
        return "extreme_short"
    if long_pct >= 55:
        return "long_bias"
    if long_pct <= 45:
        return "short_bias"
    return "balanced"


def latest_summary(symbols: list[str] | None = None) -> list[dict[str, Any]]:
    """Latest snapshot per symbol with 15m / 1h / day deltas."""
    _ensure_schema()
    wanted = [s.upper().strip() for s in (symbols or DEFAULT_SYMBOLS)]
    now = time.time()
    day_start = _day_start_ro(now)
    out: list[dict[str, Any]] = []
    with _lock:
        conn = _connect()
        try:
            for symbol in wanted:
                latest = conn.execute(
                    """
                    SELECT long_pct, short_pct, epic, ts FROM sentiment_samples
                    WHERE symbol = ?
                    ORDER BY ts DESC LIMIT 1
                    """,
                    (symbol,),
                ).fetchone()
                if latest is None:
                    out.append(
                        {
                            "symbol": symbol,
                            "available": False,
                            "message": "Nicio mostră încă — așteaptă primul poll.",
                        }
                    )
                    continue
                long_pct = float(latest["long_pct"])
                short_pct = float(latest["short_pct"])
                then_15 = _nearest_at_or_before(conn, symbol, now - 15 * 60)
                then_60 = _nearest_at_or_before(conn, symbol, now - 60 * 60)
                then_day = _nearest_at_or_before(conn, symbol, day_start)
                out.append(
                    {
                        "symbol": symbol,
                        "available": True,
                        "epic": latest["epic"],
                        "long_pct": round(long_pct, 2),
                        "short_pct": round(short_pct, 2),
                        "crowd": _crowd_label(long_pct),
                        "extreme": long_pct >= 70 or long_pct <= 30,
                        "delta_15m": _delta(long_pct, then_15),
                        "delta_1h": _delta(long_pct, then_60),
                        "delta_day": _delta(long_pct, then_day),
                        "ts": float(latest["ts"]),
                        "age_sec": round(now - float(latest["ts"]), 1),
                        "source": "capital_cfd_clients",
                    }
                )
        finally:
            conn.close()
    return out


def history(symbol: str, hours: float = 24) -> dict[str, Any]:
    """Time series of long_pct for one symbol."""
    _ensure_schema()
    sym = symbol.upper().strip()
    cutoff = time.time() - max(0.25, float(hours)) * 3600
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                """
                SELECT long_pct, short_pct, ts FROM sentiment_samples
                WHERE symbol = ? AND ts >= ?
                ORDER BY ts ASC
                """,
                (sym, cutoff),
            ).fetchall()
        finally:
            conn.close()
    points = [
        {
            "ts": float(r["ts"]),
            "long_pct": round(float(r["long_pct"]), 2),
            "short_pct": round(float(r["short_pct"]), 2),
        }
        for r in rows
    ]
    return {
        "symbol": sym,
        "hours": hours,
        "count": len(points),
        "points": points,
        "source": "capital_cfd_clients",
    }
