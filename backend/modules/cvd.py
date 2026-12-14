"""
Cumulative Volume Delta (CVD) from footprint / orderflow candles.

Uses the same bid/ask volume split as orderflow (Capital bid/ask or Yahoo
OHLC estimate). Not a true aggressor tape.
"""

from __future__ import annotations

from typing import Any

from modules import orderflow


def compute_cvd(
    symbol: str,
    interval: str = "5m",
) -> dict[str, Any]:
    """
    Session CVD series from aggregated orderflow candles.

    GET-compatible payload: symbol, interval, data_source, estimated,
    series [{t, cvd, price, delta}].
    """
    of = orderflow.build_orderflow(symbol, interval=interval)
    series: list[dict[str, Any]] = []
    cvd = 0.0
    for candle in of["candles"]:
        delta = float(candle.get("delta") or 0)
        cvd += delta
        series.append(
            {
                "t": int(candle["time"]),
                "cvd": round(cvd, 2),
                "price": round(float(candle["close"]), 6),
                "delta": round(delta, 2),
            }
        )
    return {
        "symbol": of["symbol"],
        "interval": interval,
        "data_source": of.get("data_source"),
        "estimated": bool(of.get("estimated", True)),
        "feed_symbol": of.get("feed_symbol"),
        "proxy_note": of.get("proxy_note"),
        "cvd": round(cvd, 2),
        "series": series,
    }
