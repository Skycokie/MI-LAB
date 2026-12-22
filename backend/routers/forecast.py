import logging

from fastapi import APIRouter, HTTPException, Query

from modules import basis, kronos_conditioned, kronos_forecast, kronos_tokens

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/forecast", tags=["Forecast"])


@router.get("/{ticker}/tokens")
def get_forecast_tokens(
    ticker: str,
    interval: str = Query("5m", pattern="^(1m|2m|5m|15m|30m|60m|1h)$"),
    lookback: int = Query(256, ge=32, le=2048),
    refresh: bool = Query(False, description="Bypass server cache"),
):
    """Per-bar Kronos s1/s2 token IDs + novelty/regime series."""
    try:
        return basis.present(
            ticker,
            kronos_tokens.compute_token_series(
                ticker,
                interval=interval,
                lookback=lookback,
                force=refresh,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("forecast tokens failed for %s", ticker)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/{ticker}")
def get_forecast(
    ticker: str,
    interval: str = Query("5m", pattern="^(1m|2m|5m|15m|30m|60m|1h)$"),
    lookback: int = Query(400, ge=32, le=2048),
    pred_len: int = Query(24, ge=1, le=128),
    refresh: bool = Query(False, description="Bypass server cache"),
    conditioned: bool = Query(
        False,
        description="ICT-conditioned multi-trajectory forecast (slower)",
    ),
    n_traj: int = Query(16, ge=4, le=32, description="Trajectories when conditioned"),
):
    """
    Kronos-mini OHLCV forecast for a symbol (optional ML stack).

    When conditioned=true, samples N trajectories, scores them against ICT
    magnets on the same bars, and returns a weighted path plus baseline.
    """
    try:
        if conditioned:
            payload = kronos_conditioned.forecast_conditioned(
                ticker,
                interval=interval,
                lookback=lookback,
                pred_len=pred_len,
                n_traj=n_traj,
                force=refresh,
            )
        else:
            payload = kronos_forecast.forecast(
                ticker,
                interval=interval,
                lookback=lookback,
                pred_len=pred_len,
                force=refresh,
            )
        return basis.present(ticker, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("forecast failed for %s conditioned=%s", ticker, conditioned)
        raise HTTPException(status_code=500, detail=str(exc)) from exc
