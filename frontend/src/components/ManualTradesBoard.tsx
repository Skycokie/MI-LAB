"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  fetchJson,
  postJson,
  putJson,
  withRefresh,
  type FootprintResponse,
  type ManualTrade,
  type ManualTradesResponse,
  type QuoteRow,
  type QuotesResponse,
  type SmcResponse,
} from "@/lib/api";
import { useLab } from "@/context/LabContext";
import { fmtPriceFor } from "@/lib/format";
import TimeframeToggle from "@/components/TimeframeToggle";
import ManualTradeChart from "@/components/ManualTradeChart";
import {
  buildForecastSnapshot,
  evaluateChosenScenario,
  forecastEnd,
  historyPathFromSnapshot,
  prependForecastHistory,
  SCENARIO_META,
  type ChosenScenario,
  type ForecastHistoryEntry,
  type ForecastSnapshot,
  type PositionScenario,
  type ScenarioId,
} from "@/lib/positionScenarios";

const INTERVALS = ["1m", "5m", "15m", "1h"] as const;

const ALL_SCENARIO_IDS: ScenarioId[] = [
  "continuation",
  "fvg_retest",
  "liquidity_sweep",
  "rejection",
  "invalidation",
];

function sourceBadge(source: string | undefined | null): string {
  const s = (source || "").toLowerCase();
  if (s.includes("capital")) return "Capital live";
  if (s.includes("alpaca")) return "Alpaca";
  if (s === "htx") return "HTX";
  if (s === "yahoo") return "Yahoo delayed";
  return source || "—";
}

function fmtDuration(sec: number | null | undefined): string {
  if (sec == null || !Number.isFinite(sec) || sec < 0) return "—";
  const s = Math.floor(sec);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${r}s`;
  return `${r}s`;
}

function pnlColor(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return "text-zinc-400";
  if (v > 0) return "text-emerald-400";
  if (v < 0) return "text-red-400";
  return "text-zinc-400";
}

function livePnl(
  trade: ManualTrade,
  mark: number | null,
): { points: number; pct: number } | null {
  if (mark == null || !Number.isFinite(mark) || trade.entry_price <= 0) return null;
  const points =
    trade.side === "BUY" ? mark - trade.entry_price : trade.entry_price - mark;
  const pct = (points / trade.entry_price) * 100;
  return { points, pct };
}

function structureTone(label: PositionScenario["structure"]): string {
  if (label === "aliniat cu structura") return "text-emerald-400";
  if (label === "contra structurii") return "text-red-400";
  return "text-amber-400";
}

function isForecastSnapshot(v: unknown): v is ForecastSnapshot {
  if (!v || typeof v !== "object") return false;
  const o = v as Record<string, unknown>;
  return (
    o.version === 1 &&
    typeof o.anchor_time === "number" &&
    typeof o.interval === "string" &&
    Array.isArray(o.scenarios)
  );
}

function clockFromRo(ro: string | null | undefined): string {
  if (!ro) return "—";
  const m = ro.match(/(\d{2}:\d{2})/);
  return m ? m[1] : ro;
}

export default function ManualTradesBoard() {
  const { activeSymbol, setActiveSymbol, refreshKey, basisAttentionFor, setTab } =
    useLab();
  const symbol = activeSymbol.toUpperCase();

  const [interval, setInterval] = useState<string>("5m");
  const [autoKey, setAutoKey] = useState(0);
  const [smc, setSmc] = useState<SmcResponse | null>(null);
  const [trend15m, setTrend15m] = useState<"BULLISH" | "BEARISH" | null>(null);
  const [trend1h, setTrend1h] = useState<"BULLISH" | "BEARISH" | null>(null);
  const [quote, setQuote] = useState<QuoteRow | null>(null);
  const [openTrades, setOpenTrades] = useState<ManualTrade[]>([]);
  const [closedTrades, setClosedTrades] = useState<ManualTrade[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmClose, setConfirmClose] = useState(false);
  const [loadedKey, setLoadedKey] = useState<string | null>(null);
  /** Symbol|interval the current `smc` payload was fetched for. */
  const [smcViewKey, setSmcViewKey] = useState<string | null>(null);
  const [visibleIds, setVisibleIds] = useState<Set<ScenarioId>>(
    () => new Set(ALL_SCENARIO_IDS),
  );
  const [pathNote, setPathNote] = useState<string | null>(null);
  const [ofSnap, setOfSnap] = useState<FootprintResponse | null>(null);
  const [savingForecast, setSavingForecast] = useState(false);
  const forecastSaveRef = useRef<number | null>(null);
  /** Dedup auto-restart: `${tradeId}:${anchor_time}` of the forecast being replaced. */
  const restartSaveRef = useRef<string | null>(null);

  useEffect(() => {
    const id = window.setInterval(() => setAutoKey((k) => k + 1), 30_000);
    return () => window.clearInterval(id);
  }, []);

  const viewKey = `${symbol}|${interval}`;
  const requestKey = `${viewKey}|${refreshKey}|${autoKey}`;

  useEffect(() => {
    let cancelled = false;
    const path = withRefresh(
      `/api/smc/${encodeURIComponent(symbol)}?interval=${encodeURIComponent(interval)}&bars=240&min_atr_mult=0.15`,
      refreshKey + autoKey,
    );
    fetchJson<SmcResponse>(path)
      .then((res) => {
        if (cancelled) return;
        setSmc(res);
        setSmcViewKey(
          `${(res.symbol || symbol).toUpperCase()}|${res.interval || interval}`,
        );
        setError(null);
        setLoadedKey(requestKey);
        if (interval === "15m") setTrend15m(res.structure_trend);
        if (interval === "1h") setTrend1h(res.structure_trend);
      })
      .catch((err: Error) => {
        if (cancelled) return;
        setError(err.message);
        setSmc(null);
        setSmcViewKey(null);
        setLoadedKey(requestKey);
      });
    return () => {
      cancelled = true;
    };
  }, [symbol, interval, refreshKey, autoKey, requestKey]);

  const openHere = useMemo(
    () => openTrades.find((t) => t.symbol === symbol) ?? null,
    [openTrades, symbol],
  );

  useEffect(() => {
    if (!openHere) return;
    let cancelled = false;
    const loadTf = (tf: string) =>
      fetchJson<SmcResponse>(
        withRefresh(
          `/api/smc/${encodeURIComponent(symbol)}?interval=${tf}&bars=120&min_atr_mult=0.15`,
          refreshKey + autoKey,
        ),
      ).then((r) => r.structure_trend);

    const tasks: Promise<void>[] = [];
    if (interval !== "15m") {
      tasks.push(
        loadTf("15m").then((t) => {
          if (!cancelled) setTrend15m(t);
        }),
      );
    }
    if (interval !== "1h") {
      tasks.push(
        loadTf("1h").then((t) => {
          if (!cancelled) setTrend1h(t);
        }),
      );
    }
    Promise.all(tasks).catch(() => {
      /* keep last known trends */
    });
    return () => {
      cancelled = true;
    };
  }, [openHere, symbol, interval, refreshKey, autoKey]);

  useEffect(() => {
    let cancelled = false;
    postJson<QuotesResponse>("/api/watchlist/quotes", { symbols: [symbol] })
      .then((res) => {
        if (cancelled) return;
        setQuote(res.quotes.find((q) => q.symbol === symbol) ?? null);
      })
      .catch(() => {
        if (!cancelled) setQuote(null);
      });
    return () => {
      cancelled = true;
    };
  }, [symbol, refreshKey, autoKey]);

  const applyTradesResponse = useCallback((res: ManualTradesResponse) => {
    setOpenTrades(res.open ?? []);
    setClosedTrades(res.closed ?? []);
  }, []);

  function reloadTrades() {
    return fetchJson<ManualTradesResponse>("/api/manual-trades?limit=80")
      .then((res) => {
        applyTradesResponse(res);
      })
      .catch((err: Error) => {
        setActionError(err.message);
      });
  }

  // Tab Manual remounts this board — load trades on open + on global refresh;
  // one retry covers transient 502 / race right after navigation.
  useEffect(() => {
    let cancelled = false;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;

    const load = (attempt: number) => {
      fetchJson<ManualTradesResponse>("/api/manual-trades?limit=80")
        .then((res) => {
          if (cancelled) return;
          applyTradesResponse(res);
        })
        .catch((err: Error) => {
          if (cancelled) return;
          if (attempt === 0) {
            retryTimer = setTimeout(() => load(1), 900);
            return;
          }
          setActionError(err.message);
        });
    };

    load(0);
    return () => {
      cancelled = true;
      if (retryTimer) clearTimeout(retryTimer);
    };
  }, [refreshKey, autoKey, applyTradesResponse]);

  const closedForSymbol = useMemo(
    () => closedTrades.filter((t) => t.symbol === symbol).slice(0, 8),
    [closedTrades, symbol],
  );

  const mark = quote?.price ?? smc?.current_price ?? null;

  const trends = useMemo(
    () => ({
      trend15m:
        interval === "15m" ? (smc?.structure_trend ?? null) : trend15m,
      trend1h: interval === "1h" ? (smc?.structure_trend ?? null) : trend1h,
    }),
    [interval, smc, trend15m, trend1h],
  );

  const htfReady =
    (interval === "15m" || trend15m != null) &&
    (interval === "1h" || trend1h != null);

  const forecast: ForecastSnapshot | null = useMemo(() => {
    if (!openHere) return null;
    if (isForecastSnapshot(openHere.forecast)) return openHere.forecast;
    return null;
  }, [openHere]);

  const smcMatchesView =
    smc != null &&
    smcViewKey === viewKey &&
    (smc.symbol || "").toUpperCase() === symbol &&
    smc.interval === interval;

  const isCapitalCfd = useMemo(() => {
    const q = (quote?.source || "").toLowerCase();
    const s = (smc?.data_source || "").toLowerCase();
    return q.includes("capital") || s === "capital_cfd";
  }, [quote?.source, smc?.data_source]);

  // Order-flow badge: Capital CFD only (bid/ask quote split, not tape).
  useEffect(() => {
    if (!openHere || !isCapitalCfd) {
      setOfSnap(null);
      return;
    }
    let cancelled = false;
    const fpInterval =
      interval === "1m" || interval === "5m" || interval === "15m"
        ? interval
        : "15m";
    const path = withRefresh(
      `/api/footprint/${encodeURIComponent(symbol)}?interval=${encodeURIComponent(fpInterval)}&candles=12&imbalance_ratio=3`,
      refreshKey,
    );
    fetchJson<FootprintResponse>(path)
      .then((res) => {
        if (cancelled) return;
        if (res.data_source === "capital_cfd" && !res.estimated) {
          setOfSnap(res);
        } else {
          setOfSnap(null);
        }
      })
      .catch(() => {
        if (!cancelled) setOfSnap(null);
      });
    return () => {
      cancelled = true;
    };
  }, [openHere, isCapitalCfd, symbol, interval, refreshKey, autoKey]);

  const ofBadge = useMemo(() => {
    if (!ofSnap || !openHere) return null;
    const side = ofSnap.stacked_side;
    const count = ofSnap.stacked_count ?? 0;
    const delta = ofSnap.cvd_delta;
    const deltaTxt =
      delta == null
        ? ""
        : ` · Δ${delta >= 0 ? "+" : ""}${Math.round(delta)}`;
    if (!side || count < 3) {
      return {
        label: `OF —${deltaTxt}`,
        tone: "border-zinc-700 text-zinc-500",
        warn: null as string | null,
        title:
          "Fără stacked ≥3 pe ultima bară — tipic; apare OF N↑/↓ doar la ≥3 dezechilibre diagonale consecutive (Capital volume + OHLC)",
      };
    }
    const tradeBuy = openHere.side === "BUY";
    const stackBuy = side === "BUY";
    const aligned = tradeBuy === stackBuy;
    const arrow = stackBuy ? "↑" : "↓";
    return {
      label: `OF ${count}${arrow}${deltaTxt}`,
      tone: aligned
        ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
        : "border-amber-500/40 bg-amber-500/10 text-amber-300",
      warn: aligned
        ? null
        : "Stack OF e contra poziției — confirmare slabă",
      title: `Stacked ${count} ${side} · Δ ${delta ?? "—"} · Capital CFD (nu agresor tick)`,
    };
  }, [ofSnap, openHere]);

  const persistForecast = useCallback(
    async (
      trade: ManualTrade,
      snap: ForecastSnapshot,
      opts?: { clearRestartKey?: string },
    ) => {
      setSavingForecast(true);
      try {
        const res = await putJson<{ trade: ManualTrade }>(
          `/api/manual-trades/${trade.id}/forecast`,
          snap,
        );
        setOpenTrades((prev) =>
          prev.map((t) => (t.id === res.trade.id ? res.trade : t)),
        );
        return res.trade;
      } catch (err) {
        if (opts?.clearRestartKey && restartSaveRef.current === opts.clearRestartKey) {
          restartSaveRef.current = null;
        }
        throw err;
      } finally {
        setSavingForecast(false);
      }
    },
    [],
  );

  // Persist forecast once when open trade has none and SMC + HTF are ready.
  useEffect(() => {
    if (!openHere || !smcMatchesView || !smc || mark == null || !htfReady) return;
    if (isForecastSnapshot(openHere.forecast)) return;
    if (forecastSaveRef.current === openHere.id) return;
    forecastSaveRef.current = openHere.id;
    const snap = buildForecastSnapshot(smc, openHere, openHere.entry_price, trends, {
      anchorTime: openHere.entry_chart_at ?? smc.candles.at(-1)?.time,
      anchorRo: openHere.entry_ro ?? smc.candles.at(-1)?.ro_time,
    });
    persistForecast(openHere, snap).catch((err: Error) => {
      forecastSaveRef.current = null;
      setActionError(err.message);
    });
  }, [openHere, smc, smcMatchesView, mark, htfReady, trends, persistForecast]);

  useEffect(() => {
    if (!openHere) {
      forecastSaveRef.current = null;
      restartSaveRef.current = null;
    }
  }, [openHere]);

  const chosen: ChosenScenario | null = useMemo(() => {
    if (!forecast || !smcMatchesView || !smc) return null;
    return evaluateChosenScenario(forecast, smc.candles);
  }, [forecast, smc, smcMatchesView]);

  const ended = useMemo(() => {
    if (!forecast || !smcMatchesView || !smc) return null;
    if (smc.interval !== forecast.interval) return null;
    return forecastEnd(forecast, smc.candles);
  }, [forecast, smc, smcMatchesView]);

  // When the current forecast horizon ends, start the next one automatically
  // from the live mark (viewed symbol only; same interval as the snapshot).
  useEffect(() => {
    if (!openHere || !forecast || !ended) return;
    if (!smcMatchesView || !smc || mark == null || !htfReady) return;
    if (smc.interval !== forecast.interval) return;
    const key = `${openHere.id}:${forecast.anchor_time}`;
    if (restartSaveRef.current === key) return;
    restartSaveRef.current = key;

    const chosenAtEnd = evaluateChosenScenario(forecast, smc.candles);
    const historyEntry: ForecastHistoryEntry = {
      anchor_time: forecast.anchor_time,
      anchor_ro: forecast.anchor_ro,
      anchor_price: forecast.anchor_price,
      interval: forecast.interval,
      ended,
      chosen_id: chosenAtEnd.id,
      chosen_reason: chosenAtEnd.reason,
      chosen_confirmed: chosenAtEnd.confirmed,
      chosen_path: historyPathFromSnapshot(forecast, chosenAtEnd.id),
      restart: "auto",
    };
    const last = smc.candles.at(-1);
    const next = buildForecastSnapshot(smc, openHere, mark, trends, {
      anchorTime: last?.time,
      anchorRo: last?.ro_time ?? null,
    });
    next.history = prependForecastHistory(forecast.history, historyEntry);

    persistForecast(openHere, next, { clearRestartKey: key }).catch(
      (err: Error) => {
        setActionError(err.message);
      },
    );
  }, [
    openHere,
    forecast,
    ended,
    smc,
    smcMatchesView,
    mark,
    htfReady,
    trends,
    persistForecast,
  ]);

  const scenarios = forecast?.scenarios ?? [];
  const previousCycle = forecast?.history?.[0] ?? null;
  const intervalMismatch =
    !!forecast && !!smcMatchesView && !!smc && smc.interval !== forecast.interval;

  const unrealized = openHere ? livePnl(openHere, mark) : null;
  const loading = loadedKey !== requestKey;

  const onPathNote = useCallback((note: string | null) => {
    setPathNote(note);
  }, []);

  function toggleScenario(id: ScenarioId) {
    setVisibleIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function onOpen(side: "BUY" | "SELL") {
    setActionError(null);
    setBusy(true);
    setConfirmClose(false);
    try {
      await postJson<{ trade: ManualTrade }>("/api/manual-trades/open", {
        symbol,
        side,
      });
      forecastSaveRef.current = null;
      restartSaveRef.current = null;
      await reloadTrades();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function onClose() {
    if (!openHere) return;
    if (!confirmClose) {
      setConfirmClose(true);
      return;
    }
    setActionError(null);
    setBusy(true);
    try {
      await postJson<{ trade: ManualTrade }>(
        `/api/manual-trades/${openHere.id}/close`,
        {},
      );
      setConfirmClose(false);
      forecastSaveRef.current = null;
      restartSaveRef.current = null;
      await reloadTrades();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function onReanchor() {
    if (!openHere || !smcMatchesView || !smc || mark == null || !htfReady) return;
    setActionError(null);
    try {
      const prev = isForecastSnapshot(openHere.forecast) ? openHere.forecast : null;
      let history = prev?.history;
      if (prev) {
        const chosenNow = evaluateChosenScenario(prev, smc.candles);
        const endedNow = forecastEnd(prev, smc.candles);
        const historyEntry: ForecastHistoryEntry = {
          anchor_time: prev.anchor_time,
          anchor_ro: prev.anchor_ro,
          anchor_price: prev.anchor_price,
          interval: prev.interval,
          ended: endedNow ?? {
            kind: "expired",
            reason: "reancorare manuală",
            at_time: smc.candles.at(-1)?.time ?? prev.anchor_time,
            at_ro: smc.candles.at(-1)?.ro_time ?? null,
          },
          chosen_id: chosenNow.id,
          chosen_reason: chosenNow.reason,
          chosen_confirmed: chosenNow.confirmed,
          chosen_path: historyPathFromSnapshot(prev, chosenNow.id),
          restart: "manual",
        };
        history = prependForecastHistory(prev.history, historyEntry);
      }
      const last = smc.candles.at(-1);
      const snap = buildForecastSnapshot(smc, openHere, mark, trends, {
        anchorTime: last?.time,
        anchorRo: last?.ro_time ?? null,
      });
      snap.history = history;
      restartSaveRef.current = null;
      await persistForecast(openHere, snap);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    }
  }

  const statusLine = useMemo(() => {
    if (!openHere || !forecast) return null;
    if (!chosen || chosen.id == null) {
      return `Nedecis de la ancoră · ${chosen?.reason ?? "aștept mișcare"}`;
    }
    const title = SCENARIO_META[chosen.id].title;
    const when = clockFromRo(chosen.at_ro);
    if (chosen.confirmed) {
      return `Urmat de la ancoră: ${title}, confirmat ${when} (${chosen.reason})`;
    }
    // The reason of an unconfirmed pick already says "neconfirmat".
    return `Urmat de la ancoră: ${title} · ${chosen.reason}`;
  }, [openHere, forecast, chosen]);

  const previousLine = useMemo(() => {
    if (!previousCycle) return null;
    const from = clockFromRo(previousCycle.anchor_ro);
    const to = clockFromRo(previousCycle.ended.at_ro);
    const id = previousCycle.chosen_id;
    const title = id ? SCENARIO_META[id].short : "nedecis";
    const how =
      previousCycle.restart === "manual"
        ? "reancorat manual"
        : "forecast nou pornit automat";
    return `Forecast anterior (${from} → ${to}): ${title}, ${previousCycle.ended.reason} · ${how}`;
  }, [previousCycle]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-zinc-100">
            Manual XTB — {symbol}
          </h2>
          <p className="text-xs text-zinc-500">
            Registru vizual pentru ce deschizi / închizi pe XTB · fără execuție
            la broker · o poziție deschisă per simbol
            {smc?.last_bar_time_ro ? ` · ultima bară ${smc.last_bar_time_ro}` : ""}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <TimeframeToggle
            value={interval}
            options={INTERVALS}
            onChange={setInterval}
          />
          <span
            className={`rounded border px-2 py-1 text-[10px] uppercase tracking-wider ${
              quote?.stale || quote?.delayed
                ? "border-amber-500/40 text-amber-400"
                : "border-emerald-500/40 text-emerald-400"
            }`}
          >
            {sourceBadge(quote?.source ?? smc?.data_source)}
            {quote?.session ? ` · ${quote.session}` : ""}
            {quote?.stale ? " · stale" : quote?.live ? " · live" : ""}
          </span>
          {basisAttentionFor(symbol) && (
            <button
              type="button"
              onClick={() => setTab("basis")}
              className="rounded border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[10px] font-medium text-amber-300"
              title="Offset XTB vechi sau drift — recalibrează pe Calibrare XTB"
            >
              offset vechi — recalibrează
            </button>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={busy || !!openHere}
          onClick={() => onOpen("BUY")}
          className="rounded bg-emerald-500 px-4 py-2 text-sm font-semibold text-black transition hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-40"
        >
          BUY
        </button>
        <button
          type="button"
          disabled={busy || !!openHere}
          onClick={() => onOpen("SELL")}
          className="rounded bg-red-500 px-4 py-2 text-sm font-semibold text-black transition hover:bg-red-400 disabled:cursor-not-allowed disabled:opacity-40"
        >
          SELL
        </button>
        <button
          type="button"
          disabled={busy || !openHere}
          onClick={onClose}
          className={`rounded border px-4 py-2 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-40 ${
            confirmClose
              ? "border-amber-500 bg-amber-500/20 text-amber-300"
              : "border-zinc-600 text-zinc-200 hover:border-zinc-400"
          }`}
        >
          {confirmClose ? "Confirmă CLOSE" : "CLOSE"}
        </button>
        {confirmClose && (
          <button
            type="button"
            onClick={() => setConfirmClose(false)}
            className="text-xs text-zinc-500 hover:text-zinc-300"
          >
            Anulează
          </button>
        )}
        {openHere && (
          <button
            type="button"
            disabled={
              busy ||
              savingForecast ||
              !smcMatchesView ||
              mark == null ||
              !htfReady
            }
            onClick={onReanchor}
            className="rounded border border-amber-500/40 px-3 py-2 text-xs font-medium text-amber-300 transition hover:bg-amber-500/10 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {savingForecast ? "Salvez…" : "Reancorează"}
          </button>
        )}
        {mark != null && (
          <span className="ml-auto font-mono text-sm text-amber-400">
            {fmtPriceFor(mark, symbol)}
          </span>
        )}
      </div>

      {actionError && (
        <p className="rounded border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300">
          {actionError}
        </p>
      )}
      {error && (
        <p className="rounded border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300">
          Grafic: {error}
        </p>
      )}

      {openHere && (
        <div className="rounded border border-zinc-700 bg-black/40 px-3 py-2 text-sm">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <span
              className={`font-semibold ${
                openHere.side === "BUY" ? "text-emerald-400" : "text-red-400"
              }`}
            >
              {openHere.side} #{openHere.id}
            </span>
            <span className="font-mono text-zinc-300">
              intrare {fmtPriceFor(openHere.entry_price, symbol)}
            </span>
            <span className="text-xs text-zinc-500">
              {openHere.entry_ro || "—"} · {sourceBadge(openHere.entry_source)}
            </span>
            {unrealized && (
              <span className={`font-mono ${pnlColor(unrealized.points)}`}>
                P/L {unrealized.points >= 0 ? "+" : ""}
                {fmtPriceFor(unrealized.points, symbol)} (
                {unrealized.pct >= 0 ? "+" : ""}
                {unrealized.pct.toFixed(2)}%)
              </span>
            )}
          </div>
        </div>
      )}

      {openHere && statusLine && (
        <p
          className={`rounded border px-3 py-2 text-xs ${
            chosen?.id
              ? chosen.confirmed
                ? "border-emerald-500/30 bg-emerald-500/5 text-emerald-300"
                : "border-amber-500/30 bg-amber-500/5 text-amber-300"
              : "border-zinc-700 bg-zinc-900/40 text-zinc-400"
          }`}
        >
          {statusLine}
        </p>
      )}

      {openHere && previousLine && (
        <p className="rounded border border-zinc-800 bg-zinc-950/60 px-3 py-2 text-xs text-zinc-400">
          {previousLine}
        </p>
      )}

      {openHere && intervalMismatch && (
        <p className="text-[11px] text-amber-400/90">
          Timeframe-ul afișat ({interval}) diferă de ancora forecastului (
          {forecast?.interval}). Pornirea automată a următorului forecast rulează
          doar pe {forecast?.interval}.
        </p>
      )}

      {openHere && ofBadge && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[10px] uppercase tracking-wider text-zinc-600">
            Orderflow
          </span>
          <span
            className={`rounded border px-2.5 py-1 font-mono text-[11px] font-medium ${ofBadge.tone}`}
            title={ofBadge.title}
          >
            {ofBadge.label}
          </span>
          {ofBadge.warn && (
            <span className="text-[11px] text-amber-400/90">{ofBadge.warn}</span>
          )}
          <span className="text-[10px] text-zinc-600">
            Capital CFD bid/ask · nu agresor tick
          </span>
        </div>
      )}

      {openHere && scenarios.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[10px] uppercase tracking-wider text-zinc-600">
            Scenarii ICT
          </span>
          {scenarios.map((sc) => {
            const on = visibleIds.has(sc.id);
            const meta = SCENARIO_META[sc.id];
            const isChosen = chosen?.id === sc.id;
            const isPrev =
              !isChosen &&
              chosen?.id == null &&
              previousCycle?.chosen_id === sc.id;
            const emphasize = isChosen || isPrev;
            return (
              <button
                key={sc.id}
                type="button"
                disabled={!sc.available}
                onClick={() => toggleScenario(sc.id)}
                className={`rounded border px-2.5 py-1 text-[11px] font-medium transition disabled:cursor-not-allowed disabled:opacity-35 ${
                  emphasize
                    ? "ring-1 ring-offset-0"
                    : on && sc.available
                      ? "border-zinc-500 bg-zinc-900 text-zinc-100"
                      : "border-zinc-800 text-zinc-500"
                }`}
                style={
                  on && sc.available
                    ? {
                        borderColor: `${sc.color}${emphasize ? "ff" : "88"}`,
                        color: sc.color,
                        boxShadow: emphasize
                          ? `0 0 0 1px ${sc.color}`
                          : undefined,
                      }
                    : undefined
                }
                title={
                  isPrev
                    ? `Forecast anterior: ${previousCycle?.chosen_reason ?? sc.pathSummary}`
                    : (sc.unavailableReason ?? sc.pathSummary)
                }
              >
                <span
                  className="mr-1.5 inline-block h-1.5 w-1.5 rounded-full"
                  style={{
                    background: sc.available ? sc.color : "#52525b",
                    opacity: emphasize || (!chosen?.id && !previousCycle?.chosen_id)
                      ? 1
                      : 0.4,
                  }}
                />
                {meta.short}
                {isChosen
                  ? chosen?.confirmed
                    ? " ●"
                    : " ○"
                  : isPrev
                    ? " ✓"
                    : ""}
              </button>
            );
          })}
        </div>
      )}

      <div className="relative">
        {loading && (
          <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/30 text-xs text-zinc-400">
            Actualizare…
          </div>
        )}
        <ManualTradeChart
          data={smc}
          openTrade={openHere}
          closedForSymbol={closedForSymbol}
          mark={mark}
          forecast={forecast}
          chosen={chosen}
          visibleIds={visibleIds}
          onPathNote={onPathNote}
        />
      </div>

      {pathNote && (
        <p className="text-[11px] text-amber-400/90">{pathNote}</p>
      )}

      {openHere && scenarios.length > 0 && (
        <div className="space-y-2">
          <p className="text-[11px] leading-relaxed text-zinc-500">
            Traiectoriile sunt fixate la{" "}
            {clockFromRo(forecast?.anchor_ro)} pe {forecast?.interval ?? "—"}.
            La fiecare lumânare închisă se evaluează ce scenariu a urmat prețul
            de la ancoră. Când un scenariu se confirmă (FVG / sweep /
            respingere), prețul închide peste/sub invalidare, atinge T1 sau
            trec 24 de lumânări, pornește automat un forecast nou de la
            prețul curent. Zonele SMC rămân live. Fără procente de
            probabilitate.
          </p>
          <div className="overflow-x-auto rounded border border-zinc-800">
            <table className="min-w-full text-left text-xs">
              <thead className="bg-zinc-950 text-[10px] uppercase tracking-wider text-zinc-500">
                <tr className="border-b border-zinc-800">
                  <th className="px-3 py-2">Scenariu</th>
                  <th className="px-3 py-2">Traseu</th>
                  <th className="px-3 py-2">P/L la țintă</th>
                  <th className="px-3 py-2">Retragere max</th>
                  <th className="px-3 py-2">Invalidare</th>
                  <th className="px-3 py-2">Structură</th>
                  <th className="px-3 py-2">Stare</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-900">
                {scenarios.map((sc) => {
                  const isChosen = chosen?.id === sc.id;
                  let stare = "—";
                  if (!sc.available) stare = "indisponibil";
                  else if (isChosen && chosen?.confirmed) stare = "confirmat";
                  else if (isChosen) stare = "neconfirmat";
                  else if (chosen?.id) stare = "estompat";
                  return (
                    <tr
                      key={sc.id}
                      className={
                        isChosen
                          ? "bg-zinc-900/80"
                          : sc.available
                            ? "hover:bg-zinc-900/50"
                            : "opacity-60"
                      }
                    >
                      <td className="px-3 py-2">
                        <span
                          className="font-medium"
                          style={{
                            color: sc.available ? sc.color : "#71717a",
                            opacity: isChosen || !chosen?.id ? 1 : 0.45,
                          }}
                        >
                          {sc.title}
                        </span>
                      </td>
                      <td className="max-w-[280px] px-3 py-2 font-mono text-[11px] text-zinc-300">
                        {sc.pathSummary}
                      </td>
                      <td
                        className={`px-3 py-2 font-mono ${pnlColor(sc.pnlPoints)}`}
                      >
                        {sc.pnlPoints == null
                          ? "—"
                          : `${sc.pnlPoints >= 0 ? "+" : ""}${fmtPriceFor(sc.pnlPoints, symbol)} (${
                              sc.pnlPct != null
                                ? `${sc.pnlPct >= 0 ? "+" : ""}${sc.pnlPct.toFixed(2)}%`
                                : "—"
                            })`}
                      </td>
                      <td
                        className={`px-3 py-2 font-mono ${pnlColor(sc.maxAdversePoints)}`}
                      >
                        {sc.maxAdversePoints == null
                          ? "—"
                          : `${sc.maxAdversePoints >= 0 ? "+" : ""}${fmtPriceFor(sc.maxAdversePoints, symbol)}`}
                      </td>
                      <td className="px-3 py-2 font-mono text-zinc-400">
                        {sc.invalidation != null
                          ? `${fmtPriceFor(sc.invalidation, symbol)}${
                              sc.invalidationLabel
                                ? ` · ${sc.invalidationLabel}`
                                : ""
                            }`
                          : "—"}
                      </td>
                      <td
                        className={`px-3 py-2 text-[11px] ${structureTone(sc.structure)}`}
                      >
                        {sc.structure}
                        <span className="ml-1 text-zinc-600">
                          ({sc.structureScore >= 0 ? "+" : ""}
                          {sc.structureScore.toFixed(1)})
                        </span>
                      </td>
                      <td
                        className={`px-3 py-2 text-[11px] ${
                          stare === "confirmat"
                            ? "text-emerald-400"
                            : stare === "neconfirmat"
                              ? "text-amber-400"
                              : "text-zinc-500"
                        }`}
                      >
                        {stare}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <TradeTable
          title="Poziții deschise"
          trades={openTrades}
          empty="Nicio poziție deschisă"
          onSelect={(t) => setActiveSymbol(t.symbol)}
          markBySymbol={
            openHere && mark != null ? { [symbol]: mark } : undefined
          }
        />
        <TradeTable
          title="Istoric închis"
          trades={closedTrades}
          empty="Nicio închidere încă"
          onSelect={(t) => setActiveSymbol(t.symbol)}
          showExit
        />
      </div>
    </div>
  );
}

function TradeTable({
  title,
  trades,
  empty,
  onSelect,
  showExit,
  markBySymbol,
}: {
  title: string;
  trades: ManualTrade[];
  empty: string;
  onSelect: (t: ManualTrade) => void;
  showExit?: boolean;
  markBySymbol?: Record<string, number>;
}) {
  return (
    <div className="overflow-hidden rounded border border-zinc-800">
      <div className="border-b border-zinc-800 bg-zinc-950 px-3 py-2 text-[11px] uppercase tracking-wider text-zinc-500">
        {title}
      </div>
      {trades.length === 0 ? (
        <p className="px-3 py-4 text-xs text-zinc-600">{empty}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="min-w-full text-left text-xs">
            <thead className="text-[10px] uppercase tracking-wider text-zinc-600">
              <tr className="border-b border-zinc-900">
                <th className="px-3 py-2">Simbol</th>
                <th className="px-3 py-2">Side</th>
                <th className="px-3 py-2">Intrare</th>
                {showExit && <th className="px-3 py-2">Ieșire</th>}
                <th className="px-3 py-2">P/L</th>
                <th className="px-3 py-2">Timp</th>
              </tr>
            </thead>
            <tbody>
              {trades.map((t) => {
                const live =
                  !showExit && markBySymbol?.[t.symbol] != null
                    ? livePnl(t, markBySymbol[t.symbol])
                    : null;
                const points = showExit ? t.pnl_points : live?.points;
                const pct = showExit ? t.pnl_pct : live?.pct;
                return (
                  <tr
                    key={t.id}
                    className="cursor-pointer border-b border-zinc-900/80 hover:bg-zinc-900/60"
                    onClick={() => onSelect(t)}
                  >
                    <td className="px-3 py-2 font-mono text-zinc-200">
                      {t.symbol}
                    </td>
                    <td
                      className={`px-3 py-2 font-semibold ${
                        t.side === "BUY" ? "text-emerald-400" : "text-red-400"
                      }`}
                    >
                      {t.side}
                    </td>
                    <td className="px-3 py-2 font-mono">
                      {fmtPriceFor(t.entry_price, t.symbol)}
                    </td>
                    {showExit && (
                      <td className="px-3 py-2 font-mono">
                        {t.exit_price != null
                          ? fmtPriceFor(t.exit_price, t.symbol)
                          : "—"}
                      </td>
                    )}
                    <td className={`px-3 py-2 font-mono ${pnlColor(points)}`}>
                      {points == null
                        ? "—"
                        : `${points >= 0 ? "+" : ""}${fmtPriceFor(points, t.symbol)} (${
                            pct != null
                              ? `${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%`
                              : "—"
                          })`}
                    </td>
                    <td className="px-3 py-2 text-zinc-500">
                      {showExit
                        ? `${t.exit_ro || "—"} · ${fmtDuration(t.duration_sec)}`
                        : t.entry_ro || "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
