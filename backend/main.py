"""
Institutional Market Insights API

Run from the backend/ directory:
    uvicorn main:app --reload --port 8000

Routers:
    /api/gex/{ticker}            Gamma Exposure (yfinance options chain)
    /api/cot/{currency}          CFTC COT via Socrata (EUR, GBP, JPY, CAD, AUD, ...)
    /api/volume-profile/{ticker} Volume Profile (POC / VAH / VAL)
    /api/absorption/{ticker}     Institutional absorption (effort vs result)
    /api/footprint/{ticker}      Footprint imbalances (Capital CFD bid/ask or Yahoo estimate)
    /api/watchlist/search        Yahoo symbol autocomplete
    /api/watchlist/quotes        Batch quotes for a CFD watchlist
    /api/watchlist/signals       Absorption scan across a watchlist
    /api/scanner/entries         Live Sweep ENTRY_ZONE scan (Capital + HTX + Alpaca)
    /api/scanner/momentum        US momentum scan (Yahoo delayed)
    /api/forecast/{ticker}       Kronos-mini OHLCV forecast (optional)
    /api/alerts                  Watchlist alerts + Alpaca Paper risk
    /api/news/{ticker}           Headlines (Financial Datasets, Alpaca fallback)
    /api/smc/{ticker}            SMC / ICT: Fair Value Gaps, Order Blocks, BOS/CHoCH, BSL/SSL
    /api/sweep/{ticker}          Sweep & Reclaim: sweep → reclaim → displacement plans
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

# Load backend/.env so Alpaca (and optional HTX) keys are available via os.environ.
load_dotenv(Path(__file__).resolve().parent / ".env")

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from modules import alerts_engine, alpaca_stream, cvd, kronos_forecast, sentiment_store, signal_journal
from routers import (
    absorption,
    alerts,
    basis,
    cot,
    forecast,
    footprint,
    gex,
    journal,
    manual_trades,
    news,
    scanner,
    sentiment,
    smc,
    sweep,
    volume_profile,
    watchlist,
)

logger = logging.getLogger("mil.alerts")

_ALERT_POLL_SEC = float(os.getenv("ALERT_POLL_SEC", "60"))
_SENTIMENT_POLL_SEC = float(os.getenv("SENTIMENT_POLL_SEC", "60"))
_JOURNAL_POLL_SEC = float(os.getenv("JOURNAL_POLL_SEC", "600"))


async def _alerts_poller() -> None:
    """Background watchlist scan every ALERT_POLL_SEC seconds."""
    # Small delay so the app finishes booting.
    await asyncio.sleep(5)
    while True:
        try:
            result = await asyncio.to_thread(alerts_engine.run_scan)
            if result.get("fired_count"):
                logger.info(
                    "alerts scan: scanned=%s fired=%s",
                    result.get("scanned"),
                    result.get("fired_count"),
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("alerts poller error")
        await asyncio.sleep(_ALERT_POLL_SEC)


async def _sentiment_poller() -> None:
    """Poll Capital.com client sentiment every SENTIMENT_POLL_SEC seconds."""
    await asyncio.sleep(3)
    while True:
        try:
            result = await asyncio.to_thread(sentiment_store.poll_once)
            if result.get("written"):
                logger.info(
                    "sentiment poll: written=%s symbols=%s",
                    result.get("written"),
                    result.get("symbols"),
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("sentiment poller error")
        await asyncio.sleep(_SENTIMENT_POLL_SEC)


async def _journal_poller() -> None:
    """Forward-test journal: scan ENTRY_ZONE A/B + resolve outcomes."""
    # Give Kronos warmup (~1–2 min) a quiet window before the 400+ task entry scan.
    await asyncio.sleep(120)
    while True:
        try:
            result = await asyncio.to_thread(signal_journal.run_once)
            if result.get("recorded") or result.get("closed"):
                logger.info("journal poll: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("journal poller error")
        await asyncio.sleep(_JOURNAL_POLL_SEC)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Preload Kronos-mini off the request path so the first forecast does not
    # exceed Railway / Next proxy timeouts (plain "Internal Server Error").
    kronos_forecast.warmup_in_background()
    task = asyncio.create_task(_alerts_poller())
    sentiment_task = asyncio.create_task(_sentiment_poller())
    journal_task = asyncio.create_task(_journal_poller())
    stream_task = asyncio.create_task(alpaca_stream.run_forever())
    try:
        yield
    finally:
        task.cancel()
        sentiment_task.cancel()
        journal_task.cancel()
        stream_task.cancel()
        for t in (task, sentiment_task, journal_task, stream_task):
            try:
                await t
            except asyncio.CancelledError:
                pass


app = FastAPI(
    title="Institutional Market Insights API",
    version="0.9.0",
    description=(
        "GEX, CFTC COT, Volume Profile, Footprint, absorption, "
        "watchlist tracking, US momentum scanner, Kronos forecast, "
        "Capital client sentiment and Sweep & Reclaim."
    ),
    lifespan=lifespan,
)

# Frontend origins (override with CORS_ORIGINS=a,b,c or CORS_ORIGINS=*).
# Also allow localhost / private LAN via regex so phone/PC network URLs work.
_default_origins = "http://localhost:3000,http://127.0.0.1:3000"
_cors_raw = os.getenv("CORS_ORIGINS", _default_origins).strip()
_allow_all = _cors_raw == "*"
_allow_origins = (
    ["*"]
    if _allow_all
    else [o.strip() for o in _cors_raw.split(",") if o.strip()]
)
_LAN_ORIGIN_RE = (
    r"https?://("
    r"localhost|127\.0\.0\.1|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}"
    r")(:\d+)?"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allow_origins,
    allow_origin_regex=None if _allow_all else _LAN_ORIGIN_RE,
    allow_credentials=not _allow_all,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(gex.router)
app.include_router(cot.router)
app.include_router(volume_profile.router)
app.include_router(absorption.router)
app.include_router(footprint.router)
app.include_router(watchlist.router)
app.include_router(scanner.router)
app.include_router(forecast.router)
app.include_router(alerts.router)
app.include_router(news.router)
app.include_router(basis.router)
app.include_router(smc.router)
app.include_router(sweep.router)
app.include_router(sentiment.router)
app.include_router(journal.router)
app.include_router(manual_trades.router)

@app.get("/")
def root():
    return {
        "status": "API funcțional",
        "docs": "/docs",
        "endpoints": [
            "/api/gex/{ticker}",
            "/api/cot/{currency}",
            "/api/volume-profile/{ticker}",
            "/api/absorption/{ticker}",
            "/api/footprint/{ticker}",
            "/api/smc/{ticker}",
            "/api/sweep/{ticker}",
            "/api/watchlist/search",
            "/api/watchlist/quotes",
            "/api/watchlist/signals",
            "/api/scanner/entries",
            "/api/scanner/momentum",
            "/api/forecast/{ticker}",
            "/api/alerts",
            "/api/alerts/risk",
            "/api/alerts/run",
            "/api/news/{ticker}",
            "/api/news/status",
            "/api/sentiment",
            "/api/sentiment/{symbol}",
            "/api/journal",
            "/api/journal/stats",
            "/api/journal/alerts",
            "/api/research/verdicts",
            "/api/research/brief",
            "/api/basis",
            "/api/basis/health",
            "/api/manual-trades",
            "/api/manual-trades/open",
        ],
    }


@app.get("/api/cvd/{symbol}", tags=["CVD"])
def get_cvd(symbol: str, interval: str = "5m"):
    """Cumulative volume delta from orderflow candles (Capital bid/ask or Yahoo estimate)."""
    try:
        return cvd.compute_cvd(symbol, interval=interval)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
