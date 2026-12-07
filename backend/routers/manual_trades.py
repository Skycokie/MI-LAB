"""Manual XTB trade mirror API — no broker execution."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from modules import manual_trades

router = APIRouter(tags=["Manual XTB"])


class OpenBody(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=32)
    side: Literal["BUY", "SELL", "buy", "sell"]


@router.get("/api/manual-trades")
def get_manual_trades(
    status: str | None = Query(None, description="OPEN | CLOSED"),
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    try:
        items = manual_trades.list_trades(status=status, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    open_items = [t for t in items if t["status"] == "OPEN"] if status is None else (
        items if (status or "").upper() == "OPEN" else []
    )
    closed_items = [t for t in items if t["status"] == "CLOSED"] if status is None else (
        items if (status or "").upper() == "CLOSED" else []
    )
    if status is None:
        # Always surface all opens even if limit was filled by closed history.
        all_open = manual_trades.list_trades(status="OPEN", limit=100)
        closed_only = manual_trades.list_trades(status="CLOSED", limit=limit)
        return {
            "count": len(all_open) + len(closed_only),
            "open": all_open,
            "closed": closed_only,
            "items": all_open + closed_only,
        }
    return {
        "count": len(items),
        "open": open_items,
        "closed": closed_items,
        "items": items,
    }


@router.post("/api/manual-trades/open")
def post_open(body: OpenBody) -> dict[str, Any]:
    try:
        trade = manual_trades.open_trade(body.symbol, body.side)
        return {"trade": trade}
    except manual_trades.ManualTradeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/api/manual-trades/{trade_id}/close")
def post_close(trade_id: int) -> dict[str, Any]:
    try:
        trade = manual_trades.close_trade(trade_id)
        return {"trade": trade}
    except manual_trades.ManualTradeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.put("/api/manual-trades/{trade_id}/forecast")
def put_forecast(trade_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """Save / replace the ICT forecast snapshot for an OPEN trade."""
    try:
        trade = manual_trades.set_forecast(trade_id, body)
        return {"trade": trade}
    except manual_trades.ManualTradeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
