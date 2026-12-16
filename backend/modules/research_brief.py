"""
On-demand research brief for a Scanner (or Manual) hit.

Not part of entry_scanner.run_cycle — call only when the user asks.
Builds a structured stance from hit fields + Capital sentiment + news;
optionally polishes with OpenAI when OPENAI_API_KEY is set.
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import date, datetime, timezone
from typing import Any

import requests

from modules import disk_cache, news, sentiment_store

logger = logging.getLogger("mil.research_brief")

_CACHE_TTL_SEC = 6 * 3600
_OPENAI_TIMEOUT = 25
_lock = threading.Lock()


def _day_key() -> str:
    return date.today().isoformat()


def _sentiment_blob(symbol: str) -> dict[str, Any] | None:
    try:
        rows = sentiment_store.latest_summary([symbol.upper().strip()])
    except Exception as exc:  # noqa: BLE001
        logger.info("sentiment for brief %s: %s", symbol, exc)
        return None
    if not rows:
        return None
    row = rows[0]
    if not row.get("available"):
        return None
    return row


def _news_headlines(symbol: str, limit: int = 5) -> list[dict[str, Any]]:
    try:
        pack = news.get_news(symbol, limit=limit, source="auto", force=False)
    except Exception as exc:  # noqa: BLE001
        logger.info("news for brief %s: %s", symbol, exc)
        return []
    if not pack.get("available"):
        return []
    items = pack.get("items") or []
    out: list[dict[str, Any]] = []
    for it in items[:limit]:
        out.append(
            {
                "title": it.get("title") or it.get("headline") or "",
                "source": it.get("source") or it.get("publisher"),
                "sentiment": it.get("sentiment"),
                "url": it.get("url"),
            }
        )
    return out


def _local_stance(hit: dict[str, Any], sentiment: dict[str, Any] | None) -> dict[str, Any]:
    """Rule-based confirm / caution / contra from existing MI-LAB signals."""
    side = str(hit.get("side") or "").upper()
    grade = str(hit.get("grade") or "")
    ict_n = int(hit.get("ict_scenario_count") or 0)
    of_aligned = hit.get("of_aligned")
    of_side = hit.get("of_stacked_side")
    of_count = int(hit.get("of_stacked_count") or 0)
    score = 0
    reasons: list[str] = []

    if grade == "A":
        score += 2
        reasons.append("Grade A Sweep ENTRY_ZONE")
    elif grade == "B":
        score += 1
        reasons.append("Grade B Sweep ENTRY_ZONE")

    if ict_n >= 3:
        score += 2
        reasons.append(f"{ict_n} scenarii ICT active")
    elif ict_n > 0:
        score += 1
        reasons.append(f"{ict_n} scenarii ICT")

    if of_aligned is True and of_count >= 3:
        score += 2
        reasons.append(f"OF stack {of_count} {of_side} aliniat cu {side}")
    elif of_aligned is False and of_count >= 3:
        score -= 2
        reasons.append(f"OF stack {of_count} {of_side} contra {side}")
    elif hit.get("of_delta") is not None:
        delta = float(hit.get("of_delta") or 0)
        longish = side in {"LONG", "BUY"}
        if (longish and delta > 0) or (not longish and delta < 0):
            score += 1
            reasons.append(f"OF delta {delta:+.0f} pe direcție")
        elif delta != 0:
            score -= 1
            reasons.append(f"OF delta {delta:+.0f} contra")

    if sentiment:
        long_pct = float(sentiment.get("long_pct") or 50)
        crowd = str(sentiment.get("crowd") or sentiment.get("label") or "")
        # Extreme crowd against trade = mild confirm (contrarian); with trade = caution.
        longish = side in {"LONG", "BUY"}
        if long_pct >= 70:
            if longish:
                score -= 1
                reasons.append(f"Crowd Capital foarte long ({long_pct:.0f}%) — caution")
            else:
                score += 1
                reasons.append(f"Crowd Capital foarte long ({long_pct:.0f}%) — contrarian OK short")
        elif long_pct <= 30:
            if longish:
                score += 1
                reasons.append(f"Crowd Capital foarte short ({100 - long_pct:.0f}%) — contrarian OK long")
            else:
                score -= 1
                reasons.append(f"Crowd Capital foarte short — caution pe short")
        elif crowd:
            reasons.append(f"Crowd Capital: {crowd} ({long_pct:.0f}% long)")

    if hit.get("ict_downgraded"):
        score -= 1
        reasons.append(hit.get("ict_downgrade_reason") or "ICT downgrade A→B")

    if score >= 3:
        stance = "CONFIRM"
    elif score <= -1:
        stance = "CONTRA"
    else:
        stance = "CAUTION"

    bullets = reasons[:8] or ["Semnale insuficiente pentru un verdict puternic."]
    summary = (
        f"{stance} pe {hit.get('symbol')} {side} {hit.get('interval')}: "
        + "; ".join(bullets[:3])
    )
    return {
        "stance": stance,
        "score": score,
        "summary": summary,
        "bullets": bullets,
    }


def _openai_polish(
    hit: dict[str, Any],
    local: dict[str, Any],
    sentiment: dict[str, Any] | None,
    headlines: list[dict[str, Any]],
) -> str | None:
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not key:
        return None
    model = os.getenv("OPENAI_BRIEF_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
    prompt = (
        "Ești un asistent pentru un trader care folosește Sweep+ICT+orderflow pe CFD. "
        "Confirmă sau contrazice setup-ul pe scurt (max 5 propoziții RO). "
        "Nu inventa prețuri. Nu da sfaturi de sizing. Citează doar datele date.\n\n"
        f"Hit: {hit}\nLocal stance: {local}\nSentiment: {sentiment}\nNews: {headlines}"
    )
    try:
        resp = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "temperature": 0.2,
                "max_tokens": 400,
                "messages": [
                    {"role": "system", "content": "Răspunde concis în română."},
                    {"role": "user", "content": prompt},
                ],
            },
            timeout=_OPENAI_TIMEOUT,
        )
        if resp.status_code != 200:
            logger.info("OpenAI brief HTTP %s: %s", resp.status_code, resp.text[:200])
            return None
        choices = resp.json().get("choices") or []
        if not choices:
            return None
        return str(choices[0].get("message", {}).get("content") or "").strip() or None
    except Exception as exc:  # noqa: BLE001
        logger.info("OpenAI brief failed: %s", exc)
        return None


def build_brief(hit: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
    """
    Build / cache a research brief for one hit.

    ``hit`` should include at least symbol, interval, side; ICT/OF fields
    improve the local stance when present.
    """
    symbol = str(hit.get("symbol") or "").upper().strip()
    if not symbol:
        raise ValueError("symbol is required")
    interval = str(hit.get("interval") or "5m").strip().lower()
    side = str(hit.get("side") or "").upper().strip()
    cache_key = f"research_brief|{symbol}|{interval}|{side}|{_day_key()}"
    if not force:
        cached = disk_cache.get(cache_key)
        if isinstance(cached, dict):
            cached["cached"] = True
            return cached

    with _lock:
        if not force:
            cached = disk_cache.get(cache_key)
            if isinstance(cached, dict):
                cached["cached"] = True
                return cached

        sentiment = _sentiment_blob(symbol)
        headlines = _news_headlines(symbol)
        local = _local_stance(hit, sentiment)
        llm_text = _openai_polish(hit, local, sentiment, headlines)
        payload: dict[str, Any] = {
            "symbol": symbol,
            "interval": interval,
            "side": side,
            "as_of": datetime.now(timezone.utc).isoformat(),
            "stance": local["stance"],
            "score": local["score"],
            "summary": llm_text or local["summary"],
            "bullets": local["bullets"],
            "sentiment": sentiment,
            "news": headlines,
            "source": "openai" if llm_text else "local",
            "disclaimer": (
                "Brief on-demand — nu e TradingAgents în ciclul Scanner. "
                "Nu e sfat de investiții; confirmă pe grafic."
            ),
            "cached": False,
        }
        disk_cache.set(cache_key, payload, _CACHE_TTL_SEC)
        return payload
