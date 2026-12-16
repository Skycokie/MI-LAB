from typing import Any

from fastapi import APIRouter, HTTPException, Query

from modules import signal_journal

router = APIRouter(tags=["Journal & Research"])


@router.get("/api/journal")
def get_journal(
    limit: int = Query(100, ge=1, le=500),
    outcome: str | None = Query(None, description="OPEN | WIN | FAIL | TIMEOUT"),
) -> dict[str, Any]:
    items = signal_journal.list_signals(limit=limit, outcome=outcome)
    return {"count": len(items), "items": items}


@router.get("/api/journal/stats")
def get_journal_stats() -> dict[str, Any]:
    return signal_journal.stats()


@router.get("/api/journal/alerts")
def get_journal_alerts(hours: int = Query(24, ge=1, le=168)) -> dict[str, Any]:
    items = signal_journal.grade_a_alerts(hours=hours)
    return {"count": len(items), "items": items}


@router.post("/api/journal/run")
def run_journal() -> dict[str, Any]:
    return signal_journal.run_once()


# Measured verdicts from the offline research gates (Dec 2026). Static so
# the page also works where the local eval reports were never generated.
_VERDICTS: list[dict[str, Any]] = [
    {
        "name": "Inducție → Recoltare",
        "market": "Acțiuni US (Alpaca IEX, 5m)",
        "idea": "Run artificial pe volum slab spre un pool, climax de recoltare, fade la CHoCH",
        "verdict": "NO-GO",
        "oos_trades": 105,
        "expectancy_r": -0.03,
        "baseline": "Fade simplu pe run: +0.37R (doar cu lookahead)",
        "note": "Scorul «artificial» a ieșit invers: tertila mare −0.17R, tertila mică +0.06R.",
        "report": "backend/data/eval/inducement/report.json",
    },
    {
        "name": "Fade simplu pe run-uri (cauzal)",
        "market": "Acțiuni US (5m)",
        "idea": "Fade la bara care completează un run ≥1.5 ATR într-un pool",
        "verdict": "NO-GO",
        "oos_trades": 8344,
        "expectancy_r": -0.13,
        "baseline": "—",
        "note": "+0.37R inițial venea din alegerea capătului de run cu bare viitoare.",
        "report": "backend/data/eval/inducement/report.json",
    },
    {
        "name": "Momentum după spargerea pool-ului",
        "market": "Acțiuni US (5m / 15m / 1h)",
        "idea": "Intrare în direcția run-ului la spargerea PDH/PDL/swing, ținte 1–3R",
        "verdict": "NO-GO",
        "oos_trades": 5093,
        "expectancy_r": -0.06,
        "baseline": "Fără costuri: +0.09R doar în ultimele 3 luni (regim, nu regulă)",
        "note": "Pe 5m, costul dus-întors e ~0.43R la un stop de 0.75 ATR.",
        "report": "backend/data/eval/inducement/report_momentum_5m_c0.0003.json",
    },
    {
        "name": "Rotație în range (Initial Balance)",
        "market": "GER40 + US100 (Capital, 5m, spread real)",
        "idea": "IB de 60/100 min ≥3 ATR, al doilea test al marginii cu respingere, țintă opusă",
        "verdict": "NO-GO",
        "oos_trades": 18,
        "expectancy_r": 0.15,
        "baseline": "Sub baseline-ul fără filtru de lățime",
        "note": "Eșantion prea mic (18 tranzacții OOS), t-stat 0.34. Tranzacțiile «manuale» de pe 1 dec erau în interiorul IB-ului.",
        "report": "backend/data/eval/range_rotation/report.json",
    },
]


@router.get("/api/research/verdicts")
def get_research_verdicts() -> dict[str, Any]:
    return {"count": len(_VERDICTS), "items": _VERDICTS}


@router.post("/api/research/brief")
def post_research_brief(body: dict[str, Any]) -> dict[str, Any]:
    """
    On-demand brief for one Scanner/Manual hit (not part of entry scan).

    Body: hit fields (symbol, interval, side, grade, ict_*, of_*) + optional force.
    """
    from modules import research_brief

    hit = dict(body.get("hit") or body)
    force = bool(body.get("force") or False)
    if not str(hit.get("symbol") or "").strip():
        raise HTTPException(status_code=400, detail="symbol is required")
    try:
        return research_brief.build_brief(hit, force=force)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
