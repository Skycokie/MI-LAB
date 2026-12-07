"""
Manual XTB trade mirror (SQLite).

Records BUY/SELL/CLOSE actions the user takes on XTB so we can watch
entries/exits together on a live chart. No broker execution — prices
come from the existing quotes pipeline (Capital / Alpaca / HTX / Yahoo)
with the same basis offset applied to watchlist rows.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import pandas as pd

logger = logging.getLogger("mil.manual_trades")

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "manual_trades.db"

_lock = threading.Lock()

# Cap stored forecast JSON so a runaway client cannot balloon the DB.
_MAX_FORECAST_BYTES = 64_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS manual_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    entry_price REAL NOT NULL,
    entry_at REAL NOT NULL,
    entry_ro TEXT,
    entry_source TEXT,
    status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
    exit_price REAL,
    exit_at REAL,
    exit_ro TEXT,
    exit_source TEXT,
    pnl_points REAL,
    pnl_pct REAL,
    duration_sec REAL,
    forecast_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_manual_trades_status ON manual_trades(status);
CREATE INDEX IF NOT EXISTS idx_manual_trades_entry ON manual_trades(entry_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_manual_trades_one_open
    ON manual_trades(symbol) WHERE status = 'OPEN';
"""


class ManualTradeError(Exception):
    """Domain error with an HTTP-friendly status code."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after the initial schema (idempotent)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(manual_trades)")}
    if "forecast_json" not in cols:
        conn.execute("ALTER TABLE manual_trades ADD COLUMN forecast_json TEXT")


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    _migrate(conn)
    return conn


@contextmanager
def _conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Commit on success, always close (required on Windows file locks)."""
    conn = _connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _now_ro() -> str:
    try:
        return pd.Timestamp.now(tz="Europe/Bucharest").strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        return ""


def _chart_ts(unix_sec: float) -> int:
    """Unix seconds shifted by RO UTC offset — same formula as smc._chart_ts."""
    try:
        ts = pd.Timestamp(unix_sec, unit="s", tz="UTC").tz_convert("Europe/Bucharest")
        off = ts.utcoffset().total_seconds() if ts.utcoffset() else 0.0
        return int(unix_sec + off)
    except Exception:  # noqa: BLE001
        return int(unix_sec)


def _row_to_dict(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    for key in ("entry_price", "exit_price", "pnl_points", "pnl_pct", "duration_sec"):
        if d.get(key) is not None:
            d[key] = float(d[key])
    for key in ("entry_at", "exit_at"):
        if d.get(key) is not None:
            d[key] = float(d[key])

    raw = d.pop("forecast_json", None)
    forecast: Any = None
    if raw:
        try:
            forecast = json.loads(raw) if isinstance(raw, str) else raw
        except (json.JSONDecodeError, TypeError):
            forecast = None
    d["forecast"] = forecast

    entry_at = d.get("entry_at")
    d["entry_chart_at"] = _chart_ts(float(entry_at)) if entry_at is not None else None
    exit_at = d.get("exit_at")
    d["exit_chart_at"] = _chart_ts(float(exit_at)) if exit_at is not None else None
    return d


def _fetch_live_price(symbol: str) -> tuple[float, str]:
    """Return (price, source) after basis offset — same path as watchlist quotes."""
    from modules import basis, quotes

    result = quotes.get_quotes([symbol])
    rows = result.get("quotes") or []
    if not rows:
        raise ManualTradeError(f"No quote available for {symbol}", status_code=502)
    row = basis.apply_quote_row(rows[0])
    price = row.get("price")
    if price is None or not (price == price) or float(price) <= 0:
        raise ManualTradeError(f"Invalid quote for {symbol}", status_code=502)
    source = str(row.get("source") or "unknown")
    return float(price), source


def _pnl(side: str, entry: float, exit_price: float) -> tuple[float, float]:
    points = (exit_price - entry) if side == "BUY" else (entry - exit_price)
    pct = (points / entry) * 100.0 if entry else 0.0
    return round(points, 8), round(pct, 6)


def open_trade(
    symbol: str,
    side: str,
    *,
    db_path: Path | None = None,
    price: float | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    """Open a BUY/SELL at the live (or injected) price. One OPEN per symbol."""
    sym = symbol.strip().upper()
    side_u = side.strip().upper()
    if not sym:
        raise ManualTradeError("Symbol required")
    if side_u not in ("BUY", "SELL"):
        raise ManualTradeError("Side must be BUY or SELL")

    with _lock:
        with _conn(db_path) as conn:
            existing = conn.execute(
                "SELECT id FROM manual_trades WHERE symbol=? AND status='OPEN'",
                (sym,),
            ).fetchone()
            if existing:
                raise ManualTradeError(
                    f"{sym} already has an open manual position (#{existing['id']})",
                    status_code=409,
                )

            if price is None:
                px, src = _fetch_live_price(sym)
            else:
                px, src = float(price), (source or "test")
            if px <= 0:
                raise ManualTradeError("Price must be positive")

            now = time.time()
            ro = _now_ro()
            cur = conn.execute(
                """
                INSERT INTO manual_trades
                (symbol, side, entry_price, entry_at, entry_ro, entry_source, status)
                VALUES (?, ?, ?, ?, ?, ?, 'OPEN')
                """,
                (sym, side_u, px, now, ro, src),
            )
            trade_id = int(cur.lastrowid)
            row = conn.execute(
                "SELECT * FROM manual_trades WHERE id=?", (trade_id,)
            ).fetchone()
            return _row_to_dict(row)


def close_trade(
    trade_id: int,
    *,
    db_path: Path | None = None,
    price: float | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    """Close an OPEN trade at the live (or injected) price."""
    with _lock:
        with _conn(db_path) as conn:
            row = conn.execute(
                "SELECT * FROM manual_trades WHERE id=?", (int(trade_id),)
            ).fetchone()
            if row is None:
                raise ManualTradeError(f"Trade #{trade_id} not found", status_code=404)
            if row["status"] != "OPEN":
                raise ManualTradeError(
                    f"Trade #{trade_id} is already closed", status_code=409
                )

            if price is None:
                px, src = _fetch_live_price(row["symbol"])
            else:
                px, src = float(price), (source or "test")
            if px <= 0:
                raise ManualTradeError("Price must be positive")

            now = time.time()
            ro = _now_ro()
            entry = float(row["entry_price"])
            points, pct = _pnl(row["side"], entry, px)
            duration = max(0.0, now - float(row["entry_at"]))
            conn.execute(
                """
                UPDATE manual_trades
                SET status='CLOSED', exit_price=?, exit_at=?, exit_ro=?, exit_source=?,
                    pnl_points=?, pnl_pct=?, duration_sec=?
                WHERE id=?
                """,
                (px, now, ro, src, points, pct, duration, int(trade_id)),
            )
            closed = conn.execute(
                "SELECT * FROM manual_trades WHERE id=?", (int(trade_id),)
            ).fetchone()
            return _row_to_dict(closed)


def set_forecast(
    trade_id: int,
    forecast: dict[str, Any],
    *,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Persist (or replace) the ICT forecast snapshot on an OPEN trade."""
    if not isinstance(forecast, dict) or not forecast:
        raise ManualTradeError("Forecast payload required")
    try:
        payload = json.dumps(forecast, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise ManualTradeError(f"Forecast is not JSON-serializable: {exc}") from exc
    if len(payload.encode("utf-8")) > _MAX_FORECAST_BYTES:
        raise ManualTradeError(
            f"Forecast exceeds {_MAX_FORECAST_BYTES} bytes", status_code=413
        )

    with _lock:
        with _conn(db_path) as conn:
            row = conn.execute(
                "SELECT * FROM manual_trades WHERE id=?", (int(trade_id),)
            ).fetchone()
            if row is None:
                raise ManualTradeError(f"Trade #{trade_id} not found", status_code=404)
            if row["status"] != "OPEN":
                raise ManualTradeError(
                    f"Trade #{trade_id} is closed — cannot set forecast",
                    status_code=409,
                )
            conn.execute(
                "UPDATE manual_trades SET forecast_json=? WHERE id=?",
                (payload, int(trade_id)),
            )
            updated = conn.execute(
                "SELECT * FROM manual_trades WHERE id=?", (int(trade_id),)
            ).fetchone()
            return _row_to_dict(updated)


def list_trades(
    *,
    status: str | None = None,
    limit: int = 100,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    q = "SELECT * FROM manual_trades"
    args: list[Any] = []
    if status:
        q += " WHERE status=?"
        args.append(status.upper())
    q += " ORDER BY entry_at DESC LIMIT ?"
    args.append(max(1, min(int(limit), 500)))
    with _conn(db_path) as conn:
        return [_row_to_dict(r) for r in conn.execute(q, args)]


def get_open_for_symbol(
    symbol: str, *, db_path: Path | None = None
) -> dict[str, Any] | None:
    sym = symbol.strip().upper()
    with _conn(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM manual_trades WHERE symbol=? AND status='OPEN'",
            (sym,),
        ).fetchone()
        return _row_to_dict(row) if row else None


def unrealized_pnl(
    trade: dict[str, Any], current_price: float
) -> tuple[float, float]:
    """Points and % for an OPEN trade at the given mark."""
    return _pnl(str(trade["side"]), float(trade["entry_price"]), float(current_price))
