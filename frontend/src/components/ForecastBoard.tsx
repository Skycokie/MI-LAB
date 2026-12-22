"use client";

import { useEffect, useRef, useState } from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  type UTCTimestamp,
} from "lightweight-charts";
import { Sparkles } from "lucide-react";
import {
  fetchJson,
  isForecastUnavailable,
  withRefresh,
  type ForecastCandle,
  type ForecastResponse,
} from "@/lib/api";
import { useLab } from "@/context/LabContext";
import { useLiveSync } from "@/lib/useLiveSync";
import ChartFrame from "@/components/ChartFrame";
import LiveSyncBadge from "@/components/LiveSyncBadge";
import IctForecastPanel from "@/components/IctForecastPanel";
import SweepReclaimPanel from "@/components/SweepReclaimPanel";
import TokenNoveltyChart from "@/components/TokenNoveltyChart";
import TimeframeToggle from "@/components/TimeframeToggle";
import { priceDecimals, priceMinMove } from "@/lib/format";

const INTERVALS = ["1m", "5m", "15m"] as const;
const PRED_LENS = ["12", "24", "48"] as const;

export default function ForecastBoard() {
  const lab = useLab();
  const symbol = lab.activeSymbol.toUpperCase();
  const refreshKey = lab.refreshKey;

  const [interval, setIntervalTf] = useState("5m");
  const [predLen, setPredLen] = useState("24");
  const [conditioned, setConditioned] = useState(true);
  const [data, setData] = useState<ForecastResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [syncError, setSyncError] = useState<string | null>(null);
  const [fetchedFor, setFetchedFor] = useState<string | null>(null);
  // Live sync la 30s, ca panoul ICT de mai jos. Tick-urile NU trimit
  // refresh=true: inferența Kronos e serializată în backend, iar cache-ul
  // de 90s decide regenerarea — la expirare, următorul tick primește bare
  // noi + predicție nouă. Un poll forțat ar întoarce doar MODEL_BUSY.
  const sync = useLiveSync(30_000);
  const { autoKey, markSynced } = sync;
  const hasDataRef = useRef(false);
  // refresh=true se trimite o singură dată per apăsare de Refresh global,
  // nu la fiecare tick (altfel fiecare minut ar forța o inferență nouă).
  const forcedUpToRef = useRef(0);
  const requestKey = `${symbol}|${interval}|${predLen}|${conditioned}|${refreshKey}|${autoKey}`;

  useEffect(() => {
    let cancelled = false;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    const qs = new URLSearchParams({
      interval,
      // Cap at Railway-safe lookback (backend also clamps via KRONOS_MAX_LOOKBACK).
      lookback: "256",
      pred_len: predLen,
      conditioned: conditioned ? "true" : "false",
      n_traj: "16",
    });
    const forceThisLoad = refreshKey > forcedUpToRef.current;
    // Consume the forced refresh on the first attempt so 30s live ticks and
    // MODEL_BUSY retries do not keep sending refresh=true (that starves the
    // single Kronos lock and leaves the UI on "Loading…" forever).
    if (forceThisLoad) forcedUpToRef.current = refreshKey;
    const path = forceThisLoad
      ? withRefresh(`/api/forecast/${encodeURIComponent(symbol)}?${qs}`, refreshKey)
      : `/api/forecast/${encodeURIComponent(symbol)}?${qs}`;

    const load = (attempt: number) => {
      fetchJson<ForecastResponse>(path)
        .then((json) => {
          if (cancelled) return;
          if (
            isForecastUnavailable(json) &&
            (json.reason === "MODEL_LOADING" ||
              json.reason === "MODEL_BUSY" ||
              json.reason === "SCANNER_BUSY") &&
            attempt < 8
          ) {
            setData(json);
            setError(null);
            setSyncError(null);
            // Stop the full-screen spinner — show BUSY / LOADING card.
            setFetchedFor(requestKey);
            markSynced();
            const wait =
              json.reason === "SCANNER_BUSY"
                ? 20_000
                : json.reason === "MODEL_BUSY"
                  ? 8000
                  : 5000;
            retryTimer = setTimeout(() => load(attempt + 1), wait);
            return;
          }
          hasDataRef.current = !isForecastUnavailable(json);
          setData(json);
          setError(null);
          setSyncError(null);
          markSynced();
          setFetchedFor(requestKey);
        })
        .catch((err: Error) => {
          if (cancelled) return;
          const msg = err.message || "";
          const retryable =
            /internal server error|failed to fetch|timeout|gateway/i.test(msg);
          // At most 2 soft retries — hammering a stuck worker makes it worse.
          if (retryable && attempt < 2) {
            retryTimer = setTimeout(() => load(attempt + 1), 5000 * (attempt + 1));
            return;
          }
          // La re-sincronizare păstrăm forecast-ul vechi pe ecran.
          if (hasDataRef.current) {
            setSyncError(msg);
          } else {
            setError(msg);
            setData(null);
          }
          setFetchedFor(requestKey);
        });
    };

    load(0);

    return () => {
      cancelled = true;
      if (retryTimer) clearTimeout(retryTimer);
    };
  }, [symbol, interval, predLen, conditioned, refreshKey, requestKey, markSynced]);

  // Prima încărcare blochează ecranul; re-sincronizările rulează în fundal
  // și păstrează forecast-ul existent pe ecran.
  const hasForecast = !!data && !isForecastUnavailable(data);
  const loading = fetchedFor !== requestKey && !hasForecast;
  const syncing = fetchedFor !== requestKey && hasForecast;

  const sourceCaption = (() => {
    if (!data || isForecastUnavailable(data)) {
      return "Kronos-mini · experimental · Yahoo delayed ~15m · not trading advice";
    }
    const ictTag = data.conditioned ? " · ICT-conditioned" : "";
    if (data.delayed || data.source.startsWith("yahoo")) {
      return `Kronos-mini${ictTag} · experimental · Yahoo delayed ~15m · not trading advice`;
    }
    if (data.source.startsWith("capital")) {
      return `Kronos-mini${ictTag} · experimental · Capital live · not trading advice`;
    }
    if (data.source.startsWith("alpaca")) {
      return `Kronos-mini${ictTag} · experimental · Alpaca live · not trading advice`;
    }
    if (data.source.startsWith("htx")) {
      return `Kronos-mini${ictTag} · experimental · HTX live · not trading advice`;
    }
    return `Kronos-mini${ictTag} · experimental · ${data.source} · not trading advice`;
  })();

  const header = (
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 className="inline-flex items-center gap-2 text-lg font-semibold text-zinc-100">
          <Sparkles className="h-5 w-5 text-amber-400" />
          Kronos Forecast — {symbol}
        </h2>
        <p className="text-xs text-zinc-500">
          {sourceCaption}
          {hasForecast && typeof data.current_price === "number" ? (
            <span className="ml-2 font-mono text-zinc-300">
              mark {data.current_price}
            </span>
          ) : null}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <LiveSyncBadge
          live={sync.live}
          onToggle={sync.toggleLive}
          lastSyncAt={sync.lastSyncAt}
          syncing={syncing}
          intervalSec={30}
        />
        <button
          type="button"
          onClick={() => setConditioned((v) => !v)}
          className={`rounded border px-2 py-1 text-[11px] font-medium transition ${
            conditioned
              ? "border-sky-500/50 bg-sky-500/10 text-sky-300"
              : "border-zinc-700 bg-zinc-900/60 text-zinc-400 hover:text-zinc-200"
          }`}
          title="Ponderează N traiectorii Kronos pe magneții ICT (FVG/sweep)"
        >
          {conditioned ? "ICT-conditioned ON" : "ICT-conditioned OFF"}
        </button>
        <TimeframeToggle
          value={interval}
          options={INTERVALS}
          onChange={setIntervalTf}
          label="TF"
        />
        <TimeframeToggle
          value={predLen}
          options={PRED_LENS}
          onChange={setPredLen}
          label="Bars"
        />
      </div>
    </div>
  );

  const kronosReady =
    !loading && !error && data != null && !isForecastUnavailable(data);

  return (
    <div className="space-y-3">
      {header}
      {loading && (
        <div className="flex h-[280px] items-center justify-center text-sm text-zinc-500">
          Loading forecast for {symbol}… (first run may download the model)
        </div>
      )}
      {error && (
        <div className="rounded border border-red-500/40 bg-red-500/10 p-4 text-sm text-red-300">
          {error}
        </div>
      )}
      {!loading && !error && data && isForecastUnavailable(data) && (
        <div className="flex min-h-[240px] flex-col justify-center gap-4 rounded-lg border border-zinc-800 bg-zinc-900/60 px-6 py-10">
          <p className="font-mono text-[11px] uppercase tracking-[0.18em] text-zinc-500">
            {data.reason || "Kronos unavailable"}
          </p>
          <h3 className="text-xl font-semibold text-zinc-100">
            Forecast indisponibil
          </h3>
          <p className="max-w-xl text-sm leading-relaxed text-zinc-400">
            {data.message}
          </p>
          {data.install_hint && (
            <code className="w-fit rounded border border-zinc-700 bg-black px-3 py-2 font-mono text-xs text-amber-400">
              {data.install_hint}
            </code>
          )}
        </div>
      )}
      {syncError && hasForecast && (
        <p className="text-[11px] text-amber-500/80">
          Re-sincronizare eșuată ({syncError}) — se afișează ultimul forecast.
          Predicția se regenerează la expirarea cache-ului backend (~90s).
        </p>
      )}
      {kronosReady && data && !isForecastUnavailable(data) && (
        <>
          <p className="text-[11px] text-zinc-600">{data.disclaimer}</p>
          <ForecastChart
            key={`${data.ticker}|${data.interval}|${data.pred_len}|${data.conditioned ? "ict" : "base"}`}
            history={data.history}
            forecast={data.forecast}
            forecastConditioned={data.forecast_conditioned}
            symbol={data.ticker}
          />
          <p className="text-xs text-zinc-500">
            Solid = history · amber = baseline Kronos
            {data.forecast_conditioned
              ? " · sky = ICT-conditioned (mediană ponderată)"
              : ""}
            {" · "}
            next {data.pred_len} × {data.interval} · model {data.model}
            {"generated_at" in data && data.generated_at
              ? ` · predicție generată la ${new Date(
                  data.generated_at * 1000,
                ).toLocaleTimeString("ro-RO", { hour12: false })} (regenerare automată ~90s)`
              : ""}
          </p>
          {data.confluence && (
            <p className="text-[11px] text-sky-300/90">
              Confluență ICT: hit-rate traiectorii{" "}
              {(data.confluence.hit_rate * 100).toFixed(0)}% · scor max{" "}
              {data.confluence.score_max.toFixed(2)} · concentrație{" "}
              {(data.confluence.weight_concentration * 100).toFixed(0)}%
              {data.ict_state?.bias
                ? ` · bias ${data.ict_state.bias}`
                : ""}
              {data.ict_state?.target != null
                ? ` · target ${data.ict_state.target}`
                : ""}
              {data.ict_state?.invalidation != null
                ? ` · invalidare ${data.ict_state.invalidation}`
                : ""}
            </p>
          )}
          <TokenNoveltyChart
            symbol={symbol}
            interval={interval}
            refreshKey={refreshKey}
          />
        </>
      )}
      <IctForecastPanel
        symbol={symbol}
        kronosInterval={interval}
        kronosHistory={kronosReady && data && !isForecastUnavailable(data) ? data.history : undefined}
        kronosForecast={
          kronosReady && data && !isForecastUnavailable(data)
            ? data.forecast_conditioned ?? data.forecast
            : undefined
        }
        refreshKey={refreshKey}
      />
      <SweepReclaimPanel symbol={symbol} refreshKey={refreshKey} />
    </div>
  );
}

function ForecastChart({
  history,
  forecast,
  forecastConditioned,
  symbol,
}: {
  history: ForecastCandle[];
  forecast: ForecastCandle[];
  forecastConditioned?: ForecastCandle[];
  symbol: string;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  // Păstrează zoom-ul între re-sincronizări (componenta e remontată la
  // schimbarea simbolului/intervalului prin key, deci range-ul salvat se
  // aplică doar pe aceeași configurație).
  const rangeRef = useRef<{ from: number; to: number } | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || history.length === 0) return;

    const last = history[history.length - 1]?.close ?? 1;
    const chart = createChart(el, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: "#09090b" },
        textColor: "#a1a1aa",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "#18181b" },
        horzLines: { color: "#18181b" },
      },
      rightPriceScale: { borderColor: "#27272a" },
      timeScale: {
        borderColor: "#27272a",
        timeVisible: true,
        secondsVisible: false,
      },
    });

    const priceFmt = {
      type: "price" as const,
      precision: priceDecimals(last, symbol),
      minMove: priceMinMove(last, symbol),
    };

    const histSeries = chart.addSeries(CandlestickSeries, {
      upColor: "#22c55e",
      downColor: "#ef4444",
      borderUpColor: "#22c55e",
      borderDownColor: "#ef4444",
      wickUpColor: "#22c55e",
      wickDownColor: "#ef4444",
      priceFormat: priceFmt,
    });

    histSeries.setData(
      history.map((c) => ({
        time: c.time as UTCTimestamp,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      })),
    );

    // Baseline Kronos (ghost when conditioned path exists).
    const hasCond = !!forecastConditioned && forecastConditioned.length > 0;
    const fcSeries = chart.addSeries(CandlestickSeries, {
      upColor: hasCond ? "rgba(251, 191, 36, 0.28)" : "rgba(251, 191, 36, 0.55)",
      downColor: hasCond ? "rgba(251, 146, 60, 0.28)" : "rgba(251, 146, 60, 0.55)",
      borderUpColor: hasCond ? "rgba(251, 191, 36, 0.55)" : "#fbbf24",
      borderDownColor: hasCond ? "rgba(249, 115, 22, 0.55)" : "#f97316",
      wickUpColor: hasCond ? "rgba(251, 191, 36, 0.55)" : "#fbbf24",
      wickDownColor: hasCond ? "rgba(249, 115, 22, 0.55)" : "#f97316",
      priceFormat: priceFmt,
    });

    const fcData = forecast.map((c) => ({
      time: c.time as UTCTimestamp,
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
    }));
    if (fcData.length > 0) fcSeries.setData(fcData);

    if (hasCond && forecastConditioned) {
      const condSeries = chart.addSeries(CandlestickSeries, {
        upColor: "rgba(56, 189, 248, 0.55)",
        downColor: "rgba(14, 165, 233, 0.55)",
        borderUpColor: "#38bdf8",
        borderDownColor: "#0ea5e9",
        wickUpColor: "#38bdf8",
        wickDownColor: "#0ea5e9",
        priceFormat: priceFmt,
      });
      condSeries.setData(
        forecastConditioned.map((c) => ({
          time: c.time as UTCTimestamp,
          open: c.open,
          high: c.high,
          low: c.low,
          close: c.close,
        })),
      );
    }

    if (rangeRef.current) {
      try {
        chart.timeScale().setVisibleLogicalRange(rangeRef.current);
      } catch {
        chart.timeScale().fitContent();
      }
    } else {
      chart.timeScale().fitContent();
    }
    return () => {
      try {
        const r = chart.timeScale().getVisibleLogicalRange();
        if (r) rangeRef.current = { from: r.from, to: r.to };
      } catch {
        /* chart already disposed */
      }
      chart.remove();
    };
  }, [history, forecast, forecastConditioned, symbol]);

  return (
    <ChartFrame heightClass="h-[440px]" label={`Kronos ${symbol}`}>
      <div
        ref={containerRef}
        className="h-full w-full overflow-hidden rounded border border-zinc-800"
        role="img"
        aria-label={`Kronos forecast chart for ${symbol}`}
      />
    </ChartFrame>
  );
}
