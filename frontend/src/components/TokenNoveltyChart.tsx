"use client";

import { useEffect, useRef, useState } from "react";
import {
  ColorType,
  createChart,
  createSeriesMarkers,
  LineSeries,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from "lightweight-charts";
import {
  fetchJson,
  isTokenSeriesUnavailable,
  withRefresh,
  type TokenSeriesResponse,
} from "@/lib/api";
import { useLiveSync } from "@/lib/useLiveSync";
import ChartFrame from "@/components/ChartFrame";
import LiveSyncBadge from "@/components/LiveSyncBadge";

/**
 * Chart 3 in Forecast Board: Kronos token novelty/regime series with ICT
 * markers (sweeps / FVG CE) on the same time axis as the Kronos candles.
 */
export default function TokenNoveltyChart({
  symbol,
  interval,
  refreshKey,
}: {
  symbol: string;
  interval: string;
  refreshKey: number;
}) {
  const sync = useLiveSync(30_000);
  const { autoKey, markSynced } = sync;
  const [data, setData] = useState<TokenSeriesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fetchedFor, setFetchedFor] = useState<string | null>(null);
  const hasDataRef = useRef(false);
  const forcedUpToRef = useRef(0);
  const requestKey = `${symbol}|${interval}|${refreshKey}|${autoKey}`;

  useEffect(() => {
    let cancelled = false;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    const qs = new URLSearchParams({ interval, lookback: "256" });
    // Only force-bypass cache on the global Refresh button — never on the
    // 30s live tick. Tokens share Kronos' inference lock; refresh=true every
    // 30s keeps MODEL_BUSY and blocks the main forecast chart.
    const forceThisLoad = refreshKey > forcedUpToRef.current;
    if (forceThisLoad) forcedUpToRef.current = refreshKey;
    const path = forceThisLoad
      ? withRefresh(
          `/api/forecast/${encodeURIComponent(symbol)}/tokens?${qs}`,
          refreshKey,
        )
      : `/api/forecast/${encodeURIComponent(symbol)}/tokens?${qs}`;

    const load = (attempt: number) => {
      fetchJson<TokenSeriesResponse>(path)
        .then((json) => {
          if (cancelled) return;
          if (
            isTokenSeriesUnavailable(json) &&
            (json.reason === "MODEL_LOADING" || json.reason === "MODEL_BUSY") &&
            attempt < 8
          ) {
            setData(json);
            setError(null);
            setFetchedFor(requestKey);
            markSynced();
            retryTimer = setTimeout(
              () => load(attempt + 1),
              json.reason === "MODEL_BUSY" ? 8000 : 5000,
            );
            return;
          }
          hasDataRef.current = !isTokenSeriesUnavailable(json);
          setData(json);
          setError(null);
          markSynced();
          setFetchedFor(requestKey);
        })
        .catch((err: Error) => {
          if (cancelled) return;
          if (hasDataRef.current) {
            setError(err.message);
          } else {
            setError(err.message);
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
  }, [symbol, interval, refreshKey, requestKey, markSynced]);

  const ready = !!data && !isTokenSeriesUnavailable(data);
  const loading = fetchedFor !== requestKey && !ready;
  const syncing = fetchedFor !== requestKey && ready;

  return (
    <div className="space-y-2 rounded-lg border border-zinc-800 bg-zinc-950/40 p-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-zinc-100">
            Kronos tokens × ICT — noutate / regim
          </h3>
          <p className="text-[11px] text-zinc-500">
            Vârfurile = bare pe care codebook-ul le găsește surprinzătoare
            (reconstrucție + flip s1/s2). Markeri = sweep / FVG pe aceleași bare.
          </p>
        </div>
        <LiveSyncBadge
          live={sync.live}
          onToggle={sync.toggleLive}
          lastSyncAt={sync.lastSyncAt}
          syncing={syncing}
          intervalSec={30}
        />
      </div>

      {loading && (
        <div className="flex h-[200px] items-center justify-center text-xs text-zinc-500">
          Se încarcă tokenii Kronos…
        </div>
      )}
      {error && !ready && (
        <div className="rounded border border-red-500/40 bg-red-500/10 p-3 text-xs text-red-300">
          {error}
        </div>
      )}
      {!loading && data && isTokenSeriesUnavailable(data) && (
        <div className="rounded border border-zinc-800 bg-zinc-900/50 p-4 text-xs text-zinc-400">
          {data.message || data.reason}
        </div>
      )}
      {ready && data && !isTokenSeriesUnavailable(data) && (
        <>
          <NoveltyChart
            key={`${data.ticker}|${data.interval}`}
            bars={data.bars}
            markers={data.markers}
          />
          <div className="flex flex-wrap gap-3 text-[10px] text-zinc-500">
            <span>
              novelty mean {data.stats?.novelty_mean ?? "—"} · p90{" "}
              {data.stats?.novelty_p90 ?? "—"} · flip rate{" "}
              {data.stats
                ? `${(data.stats.token_change_rate * 100).toFixed(1)}%`
                : "—"}
            </span>
            {data.ict_state?.bias ? (
              <span className="text-amber-400/90">
                ICT bias {data.ict_state.bias}
                {data.ict_state.target != null
                  ? ` · target ${data.ict_state.target}`
                  : ""}
              </span>
            ) : null}
            <span>
              {data.delayed ? "Yahoo delayed" : `live ${data.source}`} ·{" "}
              {data.markers.length} markeri
            </span>
          </div>
        </>
      )}
    </div>
  );
}

function NoveltyChart({
  bars,
  markers,
}: {
  bars: Array<{ time: number; novelty: number; token_changed: boolean }>;
  markers: Array<{
    time: number;
    kind: string;
    label: string;
    side: string;
    level: number;
  }>;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Line"> | null>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el || bars.length === 0) return;

    const chart = createChart(el, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: "#09090b" },
        textColor: "#a1a1aa",
        fontSize: 10,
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
    const series = chart.addSeries(LineSeries, {
      color: "#38bdf8",
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
    });
    series.setData(
      bars.map((b) => ({
        time: b.time as UTCTimestamp,
        value: b.novelty,
      })),
    );

    // ICT markers as markers on the novelty line.
    const mk = markers
      .filter((m) => bars.some((b) => b.time === m.time))
      .map((m) => {
        const bull = m.side === "bull";
        const isSweep = m.kind === "sweep";
        return {
          time: m.time as UTCTimestamp,
          position: bull ? ("belowBar" as const) : ("aboveBar" as const),
          color: isSweep
            ? bull
              ? "#22c55e"
              : "#ef4444"
            : bull
              ? "#4ade80"
              : "#fb923c",
          shape: isSweep
            ? bull
              ? ("arrowUp" as const)
              : ("arrowDown" as const)
            : ("circle" as const),
          text: m.label,
        };
      });
    if (mk.length) createSeriesMarkers(series, mk);

    chart.timeScale().fitContent();
    chartRef.current = chart;
    seriesRef.current = series;
    return () => {
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
    };
  }, [bars, markers]);

  return (
    <ChartFrame heightClass="h-[220px]" label="Token novelty">
      <div
        ref={ref}
        className="h-full w-full overflow-hidden rounded border border-zinc-800"
        role="img"
        aria-label="Kronos token novelty chart"
      />
    </ChartFrame>
  );
}
