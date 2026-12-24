"""
Batch last-price / day-change quotes for a watchlist of CFD / equity symbols.

Provider chain per symbol (first success wins):
  1. HTX    — crypto spot (public, real-time)
  2. Capital— index / FX / gold / oil CFDs (live mid price)
  3. Alpaca — US equities, incl. `.US` CFD labels (IEX, near real-time)
  4. Yahoo  — fallback for everything else (delayed, flagged per row)

Rows carry `source`, `live` and `delayed` so the UI can show which
feed each price came from. NOT the XTB feed — CFD levels can differ
slightly from xStation.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import pandas as pd
import yfinance as yf

from modules import capital_data, disk_cache, market_data
from modules.volume_profile import is_fx_pair, resolve_symbol

logger = logging.getLogger(__name__)

_LIVE_TTL_SEC = 30
_YAHOO_TTL_SEC = 120


def _session_info(display: str, source: str) -> tuple[str, bool]:
    """(session label, stale) for UI badges.

    stale = the price is not from a currently-open live session
    (US equity outside RTH, or any Yahoo-delayed row).
    """
    sym = display.upper().strip()
    if market_data.is_crypto_symbol(sym):
        return "24/7", source == "yahoo"
    if is_fx_pair(sym):
        return "24/5", source == "yahoo"
    if capital_data.capital_epic(sym):
        return "CFD", source == "yahoo"
    plain = sym[:-3] if sym.endswith(".US") else sym
    if re.fullmatch(r"[A-Z]{1,6}", plain or ""):
        try:
            now_et = pd.Timestamp.now(tz="America/New_York")
        except Exception:  # noqa: BLE001
            return "US", source == "yahoo"
        mins = now_et.hour * 60 + now_et.minute
        weekday = now_et.weekday()
        if weekday >= 5:
            session = "închis"
        elif 9 * 60 + 30 <= mins < 16 * 60:
            session = "deschis"
        elif 4 * 60 <= mins < 9 * 60 + 30:
            session = "pre-market"
        elif 16 * 60 <= mins < 20 * 60:
            session = "după închidere"
        else:
            session = "închis"
        return session, session == "închis" or source == "yahoo"
    return "index", source == "yahoo"

_SOURCE_LABEL = {
    "htx": "HTX live",
    "capital": "Capital live",
    "capital_cfd": "Capital live",
    "alpaca": "Alpaca live",
    "yahoo": "Yahoo delayed",
}


def normalize_quote_source(source: str | None) -> str:
    if source == "capital":
        return "capital_cfd"
    return str(source or "")


def _dp_for(display: str, price: float, change: float) -> tuple[int, int]:
    if is_fx_pair(display):
        px_dp = 3 if price >= 20 else 5
        return px_dp, px_dp
    px_dp = 4 if price < 50 else 2
    chg_dp = 4 if abs(change) < 1 else 2
    if market_data.is_crypto_symbol(display):
        # Four decimals turn sub-cent coins (PEPE) into 0.0.
        px_dp = max(px_dp, market_data.price_decimals(display, price))
        chg_dp = max(chg_dp, px_dp)
    return px_dp, chg_dp


def _base_row(
    display: str,
    yahoo: str,
    note: str | None,
    price: float,
    prev_close: float | None,
    source: str,
    as_of: str,
    name: str | None = None,
) -> dict[str, Any]:
    prev = float(prev_close) if prev_close else float(price)
    change = float(price) - prev
    change_pct = (change / prev * 100.0) if prev else 0.0
    px_dp, chg_dp = _dp_for(display, float(price), change)
    live = source != "yahoo"
    session, stale = _session_info(display, source)
    return {
        "symbol": display.upper().strip(),
        "yahoo_symbol": yahoo,
        "proxy_note": note,
        "name": name,
        "price": round(float(price), px_dp),
        "prev_close": round(prev, px_dp),
        "change": round(change, chg_dp),
        "change_pct": round(change_pct, 2),
        "currency": None,
        "as_of": as_of,
        "source": source,
        "source_label": _SOURCE_LABEL.get(source, source),
        "live": live,
        "delayed": not live,
        "session": session,
        "stale": stale,
    }


def _live_quote(display: str, yahoo: str, note: str | None) -> dict[str, Any] | None:
    """HTX -> Capital -> Alpaca. None means: fall back to Yahoo."""
    # 1) Crypto spot on HTX (same feed as Forecast).
    try:
        if market_data.is_crypto_symbol(display):
            hist = None
            # HTX public API rate-limits parallel bursts (esp. btcusdt);
            # retry with growing pauses before giving up to Yahoo.
            for attempt, pause in enumerate((0.0, 0.6, 1.4)):
                if pause:
                    time.sleep(pause)
                hist = market_data._fetch_htx(display, "1m", 1500)
                if hist is not None and len(hist) >= 2:
                    break
                hist = None
            if hist is not None:
                closes = hist["close"].dropna()
                last_ts = closes.index[-1]
                target = last_ts - pd.Timedelta(hours=24)
                pos = int(closes.index.get_indexer([target], method="nearest")[0])
                prev = float(closes.iloc[pos]) if 0 <= pos < len(closes) else float(closes.iloc[0])
                return _base_row(
                    display, yahoo, note, float(closes.iloc[-1]), prev,
                    "htx", pd.Timestamp(last_ts).isoformat(),
                )
    except Exception as exc:  # noqa: BLE001
        logger.warning("HTX quote failed for %s: %s", display, exc)

    # 2) Capital CFD (indices / FX / gold / oil) — live mid.
    try:
        cq = capital_data.fetch_capital_quote(display)
        if cq is not None:
            return _base_row(
                display, yahoo, note, cq["price"], cq.get("prev_close"),
                "capital_cfd", cq.get("as_of") or "",
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Capital quote failed for %s: %s", display, exc)

    # 3) Alpaca US equities (`.US` CFD labels stripped to the ticker).
    try:
        if market_data.alpaca_configured():
            raw = display.upper().strip()
            sym = raw[:-3] if raw.endswith(".US") else raw
            if re.fullmatch(r"[A-Z]{1,6}", sym or ""):
                bars = market_data._fetch_alpaca(sym, "1m", 90)
                if bars is not None and len(bars) >= 1:
                    price = float(bars["close"].iloc[-1])
                    as_of = pd.Timestamp(bars.index[-1]).isoformat()
                    prev_close: float | None = None
                    hourly = market_data._fetch_alpaca(sym, "1h", 160)
                    if hourly is not None and not hourly.empty:
                        h = hourly.copy()
                        try:
                            h.index = h.index.tz_convert("America/New_York")
                        except Exception:  # noqa: BLE001
                            pass
                        days = h.groupby(h.index.normalize())["close"].last()
                        if len(days) >= 2:
                            prev_close = float(days.iloc[-2])
                    return _base_row(
                        display, yahoo, note, price, prev_close,
                        "alpaca", as_of,
                    )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Alpaca quote failed for %s: %s", display, exc)

    return None


def _yahoo_quote(display: str, yahoo: str, note: str | None) -> dict[str, Any]:
    tk = yf.Ticker(yahoo)
    hist = tk.history(period="5d", auto_adjust=True)
    if hist is None or hist.empty or "Close" not in hist.columns:
        raise ValueError(f"No quote data for '{display}' ({yahoo}).")

    closes = hist["Close"].dropna()
    if closes.empty:
        raise ValueError(f"Empty closes for '{display}' ({yahoo}).")

    last = float(closes.iloc[-1])
    prev = float(closes.iloc[-2]) if len(closes) >= 2 else last

    name = None
    try:
        info = getattr(tk, "fast_info", None)
        if info is not None:
            name = getattr(info, "short_name", None) or None
    except Exception:
        name = None

    return _base_row(
        display, yahoo, note, last, prev, "yahoo",
        str(closes.index[-1].date()), name=name,
    )


def _one_quote(display: str) -> dict[str, Any]:
    yahoo, note = resolve_symbol(display)
    cache_key = f"quotes:v3:{display.upper().strip()}"
    cached = disk_cache.get(cache_key)
    if isinstance(cached, dict):
        return {**cached, "symbol": display.upper().strip(), "proxy_note": note}

    row = _live_quote(display, yahoo, note)
    if row is not None:
        disk_cache.set(cache_key, row, _LIVE_TTL_SEC)
        return row

    row = _yahoo_quote(display, yahoo, note)
    disk_cache.set(cache_key, row, _YAHOO_TTL_SEC)
    return row


def live_quote_row(display: str) -> dict[str, Any] | None:
    """Same row as Watchlist (30s cache). None only if every provider fails."""
    try:
        return _one_quote(display)
    except Exception as exc:  # noqa: BLE001
        logger.warning("live quote failed for %s: %s", display, exc)
        return None


def peek_quote_row(display: str) -> dict[str, Any] | None:
    """Cached Watchlist quote only — never hits Capital / Yahoo."""
    yahoo, note = resolve_symbol(display)
    cache_key = f"quotes:v3:{display.upper().strip()}"
    cached = disk_cache.get(cache_key)
    if isinstance(cached, dict):
        return {**cached, "symbol": display.upper().strip(), "proxy_note": note}
    return None


_WARM_LOCK = threading.Lock()
_WARMING = False
_WARM_AT = 0.0
_WARM_MIN_SEC = 20.0


def warm_quotes_async(symbols: list[str]) -> None:
    """Fill the quote cache in a daemon thread so GET /scanner/entries stays fast."""
    global _WARMING, _WARM_AT
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in symbols:
        u = str(raw or "").strip().upper()
        if not u or u in seen:
            continue
        seen.add(u)
        cleaned.append(u)
    if not cleaned:
        return
    now = time.time()
    with _WARM_LOCK:
        if _WARMING or (now - _WARM_AT) < _WARM_MIN_SEC:
            return
        _WARMING = True
        _WARM_AT = now

    def _bg() -> None:
        global _WARMING
        try:
            for i in range(0, len(cleaned), 40):
                chunk = cleaned[i : i + 40]
                try:
                    get_quotes(chunk)
                except Exception:  # noqa: BLE001
                    logger.warning("quote warm failed for %s symbols", len(chunk), exc_info=True)
        finally:
            with _WARM_LOCK:
                _WARMING = False

    threading.Thread(target=_bg, name="mil-quote-warm", daemon=True).start()


def stamp_display_price(
    display: str, payload: Any, *, allow_fetch: bool = True
) -> Any:
    """
    Overwrite the displayed mark with the Watchlist quote (Capital 1m mid
    for CFDs, HTX for crypto, Alpaca for US names). Analysis OHLC stays
    on the chart interval. Never stamps a Yahoo quote over a live feed.

    allow_fetch=False: use the 30s cache only. Scanner GET polls this so
    Capital I/O cannot stall Scan now.
    """
    if not isinstance(payload, dict):
        return payload
    row = live_quote_row(display) if allow_fetch else peek_quote_row(display)
    if not row or row.get("price") is None:
        return payload
    src = normalize_quote_source(row.get("source"))
    if src == "yahoo":
        return payload
    px = float(row["price"])
    out = dict(payload)
    if "current_price" in out:
        out["current_price"] = px
    if "price" in out:
        out["price"] = px
    if "current_price" not in out and "price" not in out:
        out["current_price"] = px
    live = out.get("live")
    if isinstance(live, dict) and "current_price" in live:
        live = dict(live)
        live["current_price"] = px
        plan = live.get("plan")
        if isinstance(plan, dict) and plan.get("entry") is not None:
            try:
                plan = dict(plan)
                plan["distance_to_entry"] = round(abs(px - float(plan["entry"])), 6)
                live["plan"] = plan
            except (TypeError, ValueError):
                pass
        out["live"] = live
    out["quote_source"] = src
    out["quote_as_of"] = row.get("as_of")
    analysis_src = str(out.get("data_source") or "")
    if analysis_src in ("", "yahoo") and src:
        out["data_source"] = src
    return out


def get_quotes(symbols: list[str]) -> dict[str, Any]:
    """Fetch quotes for many display symbols (CFD labels ok)."""
    cleaned = []
    seen = set()
    for s in symbols:
        u = s.strip().upper()
        if not u or u in seen:
            continue
        seen.add(u)
        cleaned.append(u)
    if not cleaned:
        raise ValueError("Provide at least one symbol.")
    if len(cleaned) > 40:
        raise ValueError("Max 40 symbols per request.")

    rows: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    with ThreadPoolExecutor(max_workers=min(8, len(cleaned))) as pool:
        futures = {pool.submit(_one_quote, s): s for s in cleaned}
        for fut in as_completed(futures):
            sym = futures[fut]
            try:
                rows.append(fut.result())
            except Exception as exc:
                errors.append({"symbol": sym, "error": str(exc)})

    order = {s: i for i, s in enumerate(cleaned)}
    rows.sort(key=lambda r: order.get(r["symbol"], 999))
    live_count = sum(1 for r in rows if r.get("live"))
    return {
        "count": len(rows),
        "live_count": live_count,
        "delayed_count": len(rows) - live_count,
        "quotes": rows,
        "errors": errors,
    }
