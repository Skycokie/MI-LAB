from fastapi import APIRouter, HTTPException, Query

from modules import basis, sweep_reclaim

router = APIRouter(prefix="/api/sweep", tags=["Sweep & Reclaim"])


@router.get("/{ticker}")
def get_sweep_reclaim(
    ticker: str,
    interval: str = Query("5m", pattern="^(1m|5m|15m|1h)$"),
    bars: int = Query(1000, ge=120, le=1000),
    swing_len: int = Query(3, ge=2, le=8),
    refresh: bool = Query(False, description="Bypass server-side cache"),
):
    """Sweep & Reclaim: live state machine + historical WIN/FAIL/TIMEOUT stats."""
    try:
        data = sweep_reclaim.analyze(
            ticker,
            interval=interval,
            bars=bars,
            swing_len=swing_len,
            force=refresh,
        )
        return basis.present(ticker, data)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=502, detail=f"Sweep & Reclaim failed: {exc}"
        ) from exc
