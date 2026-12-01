"""Capital.com client sentiment (long/short %) with local history."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from modules import capital_data, sentiment_store, smc

router = APIRouter(prefix="/api/sentiment", tags=["Sentiment"])


def _with_trend(rows: list[dict]) -> list[dict]:
    """Attach 15m/1h structure trend so the UI can label with/against crowd."""
    out: list[dict] = []
    for row in rows:
        item = dict(row)
        if not item.get("available"):
            out.append(item)
            continue
        symbol = item["symbol"]
        trend_15m = None
        trend_1h = None
        try:
            d15 = smc.compute_smc(symbol, interval="15m", bars=120)
            trend_15m = d15.get("structure_trend")
        except Exception:  # noqa: BLE001
            trend_15m = None
        try:
            d1h = smc.compute_smc(symbol, interval="1h", bars=120)
            trend_1h = d1h.get("structure_trend")
        except Exception:  # noqa: BLE001
            trend_1h = None
        item["trend_15m"] = trend_15m
        item["trend_1h"] = trend_1h
        crowd_long = float(item.get("long_pct") or 50) >= 50
        htf = (
            trend_15m
            if trend_15m and trend_1h and trend_15m == trend_1h
            else None
        )
        if htf is None:
            item["vs_trend"] = "unknown"
        elif (htf == "BULLISH" and crowd_long) or (htf == "BEARISH" and not crowd_long):
            item["vs_trend"] = "with_trend"
        else:
            item["vs_trend"] = "against_trend"
        out.append(item)
    return out


@router.get("")
def get_sentiment(
    symbols: str | None = Query(
        None,
        description="Comma-separated display symbols (default: CFD watchlist)",
    ),
    refresh: bool = Query(False, description="Fetch a fresh Capital snapshot first"),
    with_trend: bool = Query(True, description="Attach 15m/1h structure trend"),
):
    """Latest Capital client long/short % per symbol, with deltas."""
    wanted = (
        [s.strip().upper() for s in symbols.split(",") if s.strip()]
        if symbols
        else None
    )
    if refresh:
        sentiment_store.poll_once(wanted)
    rows = sentiment_store.latest_summary(wanted)
    if with_trend:
        rows = _with_trend(rows)
    return {
        "available": capital_data.capital_configured(),
        "source": "capital_cfd_clients",
        "disclaimer": (
            "Procent din clienții Capital.com pe CFD — nu e poziționarea XTB "
            "și nu e volum. Extremă = long sau short ≥ 70%."
        ),
        "count": len(rows),
        "items": rows,
    }


@router.get("/{symbol}")
def get_sentiment_history(
    symbol: str,
    hours: float = Query(24, ge=0.25, le=24 * 14),
):
    """Historical long/short series for one symbol."""
    try:
        return sentiment_store.history(symbol, hours=hours)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/poll")
def post_poll():
    """Manual poll trigger (also runs on the background timer)."""
    if not capital_data.capital_configured():
        raise HTTPException(status_code=503, detail="CAPITAL_* not configured")
    return sentiment_store.poll_once()
