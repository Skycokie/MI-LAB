"use client";

import { useEffect, useRef } from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
  LineSeries,
  LineStyle,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from "lightweight-charts";
import type { ManualTrade, SmcResponse } from "@/lib/api";
import { fmtPriceFor, priceDecimals, priceMinMove } from "@/lib/format";
import {
  interpolateScenarioPath,
  intervalSeconds,
  scaleWaypoints,
  SCENARIO_META,
  type ChosenScenario,
  type ForecastSnapshot,
  type ScenarioId,
} from "@/lib/positionScenarios";
import ChartFrame from "@/components/ChartFrame";
import { ZonesPrimitive, type ZoneBox } from "@/components/IctForecastChart";

type Props = {
  data: SmcResponse | null;
  openTrade: ManualTrade | null;
  closedForSymbol: ManualTrade[];
  mark: number | null;
  forecast: ForecastSnapshot | null;
  chosen: ChosenScenario | null;
  visibleIds: Set<ScenarioId>;
  onPathNote?: (note: string | null) => void;
};

/** Candles kept in view before the forecast anchor, and padding after the path. */
const FOCUS_BARS_BEFORE = 60;
const FOCUS_BARS_PAD = 3;

function hexToRgba(hex: string, alpha: number): string {
  const h = hex.replace("#", "");
  const full =
    h.length === 3
      ? h
          .split("")
          .map((c) => c + c)
          .join("")
      : h;
  const n = parseInt(full, 16);
  if (!Number.isFinite(n)) return `rgba(161,161,170,${alpha})`;
  const r = (n >> 16) & 255;
  const g = (n >> 8) & 255;
  const b = n & 255;
  return `rgba(${r},${g},${b},${alpha})`;
}

export default function ManualTradeChart({
  data,
  openTrade,
  closedForSymbol,
  mark,
  forecast,
  chosen,
  visibleIds,
  onPathNote,
}: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);

  const visibleKey = [...visibleIds].sort().join(",");
  const chosenKey = chosen
    ? `${chosen.id}:${chosen.confirmed}:${chosen.at_time ?? ""}`
    : "none";
  const prevPath = forecast?.history?.[0]?.chosen_path ?? null;
  const prevAnchor = forecast?.history?.[0]?.anchor_time ?? null;
  const prevInterval = forecast?.history?.[0]?.interval ?? null;
  const forecastKey = forecast
    ? `${forecast.anchor_time}|${forecast.interval}|${forecast.scenarios.map((s) => s.id).join(",")}|${prevPath?.id ?? ""}:${prevAnchor ?? ""}`
    : "none";

  useEffect(() => {
    const el = containerRef.current;
    if (!el || !data || data.candles.length === 0) return;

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
      crosshair: { mode: 1 },
    });

    const series = chart.addSeries(CandlestickSeries, {
      upColor: "#22c55e",
      downColor: "#ef4444",
      borderUpColor: "#22c55e",
      borderDownColor: "#ef4444",
      wickUpColor: "#22c55e",
      wickDownColor: "#ef4444",
      priceFormat: {
        type: "price",
        precision: priceDecimals(data.current_price, data.symbol),
        minMove: priceMinMove(data.current_price, data.symbol),
      },
    });

    series.setData(
      data.candles.map((c) => ({
        time: c.time as UTCTimestamp,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      })),
    );

    const candleTimes = data.candles.map((c) => c.time);
    const first = candleTimes[0];
    const last = candleTimes[candleTimes.length - 1];
    const lastTime = last as UTCTimestamp;
    const stepSec = intervalSeconds(data.interval);
    const futureEnd = (last + 24 * stepSec) as UTCTimestamp;

    function nearestTime(unixSec: number | null | undefined): number | null {
      if (unixSec == null || !Number.isFinite(unixSec)) return null;
      let best = first;
      let bestDist = Math.abs(first - unixSec);
      for (const t of candleTimes) {
        const d = Math.abs(t - unixSec);
        if (d < bestDist) {
          best = t;
          bestDist = d;
        }
      }
      if (unixSec < first - 3600) return null;
      if (unixSec > last + 7200) return last;
      return best;
    }

    // ── SMC zones when a position is open ────────────────────────────────
    const boxes: ZoneBox[] = [];
    if (openTrade) {
      for (const fvg of data.fvgs) {
        if (fvg.status !== "OPEN" && fvg.status !== "PARTIAL") continue;
        const bull = fvg.type === "BULLISH";
        boxes.push({
          id: `fvg-${fvg.id}`,
          startTime: fvg.time as UTCTimestamp,
          endTime: futureEnd,
          top: fvg.top,
          bottom: fvg.bottom,
          ce: fvg.ce,
          fillColor: bull ? "rgba(34,197,94,0.12)" : "rgba(239,68,68,0.12)",
          borderColor: bull ? "rgba(34,197,94,0.55)" : "rgba(239,68,68,0.55)",
        });
      }
      if (boxes.length > 0) {
        series.attachPrimitive(new ZonesPrimitive(boxes));
      }

      series.createPriceLine({
        price: data.dealing_range.equilibrium,
        title: "EQ 50%",
        color: "#a78bfa",
        lineStyle: LineStyle.Dashed,
        lineWidth: 1,
        axisLabelVisible: true,
      });
      const nearBsl = data.summary.nearest_bsl;
      if (nearBsl) {
        series.createPriceLine({
          price: nearBsl.price,
          title: `BSL (${nearBsl.kind})`,
          color: "#22c55e",
          lineStyle: LineStyle.Dotted,
          lineWidth: 1,
          axisLabelVisible: true,
        });
      }
      const nearSsl = data.summary.nearest_ssl;
      if (nearSsl) {
        series.createPriceLine({
          price: nearSsl.price,
          title: `SSL (${nearSsl.kind})`,
          color: "#ef4444",
          lineStyle: LineStyle.Dotted,
          lineWidth: 1,
          axisLabelVisible: true,
        });
      }
      if (data.dealing_range.pdh != null) {
        series.createPriceLine({
          price: data.dealing_range.pdh,
          title: "PDH",
          color: "#71717a",
          lineStyle: LineStyle.SparseDotted,
          lineWidth: 1,
          axisLabelVisible: true,
        });
      }
      if (data.dealing_range.pdl != null) {
        series.createPriceLine({
          price: data.dealing_range.pdl,
          title: "PDL",
          color: "#71717a",
          lineStyle: LineStyle.SparseDotted,
          lineWidth: 1,
          axisLabelVisible: true,
        });
      }
    }

    const markers: Array<{
      time: UTCTimestamp;
      position: "aboveBar" | "belowBar";
      color: string;
      shape: "arrowUp" | "arrowDown" | "circle";
      text: string;
    }> = [];

    if (openTrade) {
      series.createPriceLine({
        price: openTrade.entry_price,
        title: `${openTrade.side} ${fmtPriceFor(openTrade.entry_price, data.symbol)}`,
        color: openTrade.side === "BUY" ? "#22c55e" : "#ef4444",
        lineStyle: LineStyle.Dashed,
        lineWidth: 2,
        axisLabelVisible: true,
      });
      const entryChart =
        openTrade.entry_chart_at ?? openTrade.entry_at;
      const t = nearestTime(entryChart);
      if (t != null) {
        markers.push({
          time: t as UTCTimestamp,
          position: openTrade.side === "BUY" ? "belowBar" : "aboveBar",
          color: openTrade.side === "BUY" ? "#22c55e" : "#ef4444",
          shape: openTrade.side === "BUY" ? "arrowUp" : "arrowDown",
          text: openTrade.side,
        });
      }
      if (mark != null) {
        series.createPriceLine({
          price: mark,
          title: "MARK",
          color: "#f59e0b",
          lineStyle: LineStyle.Dotted,
          lineWidth: 1,
          axisLabelVisible: true,
        });
      }
    }

    for (const t of closedForSymbol) {
      const entryChart = t.entry_chart_at ?? t.entry_at;
      const entryT = nearestTime(entryChart);
      if (entryT != null) {
        markers.push({
          time: entryT as UTCTimestamp,
          position: t.side === "BUY" ? "belowBar" : "aboveBar",
          color: "#71717a",
          shape: t.side === "BUY" ? "arrowUp" : "arrowDown",
          text: t.side,
        });
      }
      const exitChart = t.exit_chart_at ?? t.exit_at;
      const exitT = nearestTime(exitChart);
      if (exitT != null) {
        markers.push({
          time: exitT as UTCTimestamp,
          position: "aboveBar",
          color: "#a1a1aa",
          shape: "circle",
          text: "CLOSE",
        });
      }
    }

    markers.sort((a, b) => Number(a.time) - Number(b.time));
    if (markers.length > 0) {
      createSeriesMarkers(series, markers);
    }

    // ── Fixed forecast trajectories ──────────────────────────────────────
    let pathNote: string | null = null;
    // With all 240 candles fitted, a 24-bar trajectory is a few pixels wide
    // and thick / thin lines look the same. Zoom on the anchor instead.
    let focus: { from: number; to: number } | null = null;
    if (openTrade && forecast) {
      const viewInterval = data.interval;
      const snapInterval = forecast.interval;
      let skipAll = false;

      if (forecast.anchor_time < first - 60) {
        pathNote =
          "Ancora forecastului a ieșit din ferestrele de 240 de lumânări — folosește Reancorează.";
        skipAll = true;
      }

      if (!skipAll) {
        let pathEnd: number | null = null;
        const pathStep = intervalSeconds(viewInterval);

        // Previous cycle's followed path stays thick after the move / restart.
        if (
          prevPath &&
          prevAnchor != null &&
          prevPath.waypoints.length >= 2 &&
          prevAnchor >= first - 60
        ) {
          const prevScaled = scaleWaypoints(
            prevPath.waypoints,
            prevInterval ?? snapInterval,
            viewInterval,
          );
          if (prevScaled) {
            const prevDrawn = interpolateScenarioPath(
              lastTime,
              pathStep,
              prevScaled,
              { anchorTime: prevAnchor, candleTimes },
            );
            if (prevDrawn.length >= 2) {
              const endTime = prevDrawn[prevDrawn.length - 1].time;
              if (pathEnd == null || endTime > pathEnd) pathEnd = endTime;
              const color = prevPath.color || SCENARIO_META[prevPath.id].color;
              const line = chart.addSeries(LineSeries, {
                color,
                lineWidth: 3,
                lineStyle: LineStyle.Solid,
                priceLineVisible: false,
                lastValueVisible: chosen?.id == null,
                crosshairMarkerVisible: false,
              });
              line.setData(
                prevDrawn.map((p) => ({
                  time: p.time as UTCTimestamp,
                  value: p.value,
                })),
              );
              const end = prevDrawn[prevDrawn.length - 1];
              const prevName = prevPath.title
                .replace(/^\d+\.\s*/, "")
                .slice(0, 12);
              createSeriesMarkers(line, [
                {
                  time: end.time as UTCTimestamp,
                  position: "aboveBar",
                  shape: "circle",
                  color,
                  text: `Forecast ant. · ${prevName} ✓`.slice(0, 28),
                },
              ]);
            }
          }
        }

        for (const sc of forecast.scenarios) {
          if (!sc.available || !visibleIds.has(sc.id) || sc.waypoints.length < 2) {
            continue;
          }
          const scaled = scaleWaypoints(
            sc.waypoints,
            snapInterval,
            viewInterval,
          );
          if (!scaled) {
            pathNote = `Timeframe ${viewInterval} e prea gros față de ancora ${snapInterval} — traiectoriile nu se pot afișa.`;
            continue;
          }
          const path = interpolateScenarioPath(lastTime, pathStep, scaled, {
            anchorTime: forecast.anchor_time,
            candleTimes,
          });
          if (path.length < 2) continue;
          const endTime = path[path.length - 1].time;
          if (pathEnd == null || endTime > pathEnd) pathEnd = endTime;

          const isChosen = chosen?.id === sc.id;
          // While the new forecast is still undecided, keep other paths muted so
          // the previous thick path remains the visual focus.
          const muted =
            (chosen?.id != null && !isChosen) ||
            (chosen?.id == null && !!prevPath);
          const confirmed = isChosen && !!chosen?.confirmed;
          const line = chart.addSeries(LineSeries, {
            color: muted ? hexToRgba(sc.color, 0.35) : sc.color,
            lineWidth: isChosen ? 3 : muted ? 1 : 2,
            lineStyle: isChosen
              ? confirmed
                ? LineStyle.Solid
                : LineStyle.Dashed
              : LineStyle.Dashed,
            priceLineVisible: false,
            lastValueVisible: isChosen,
            crosshairMarkerVisible: false,
          });
          line.setData(
            path.map((p) => ({
              time: p.time as UTCTimestamp,
              value: p.value,
            })),
          );
          if (isChosen || (!chosen?.id && !prevPath)) {
            const end = path[path.length - 1];
            createSeriesMarkers(line, [
              {
                time: end.time as UTCTimestamp,
                position: "aboveBar",
                shape: "circle",
                color: sc.color,
                text: sc.title.replace(/^\d+\.\s*/, "").slice(0, 18),
              },
            ]);
          }
        }
        if (pathEnd != null) {
          let anchorIdx = 0;
          const focusAnchor =
            prevAnchor != null && prevAnchor < forecast.anchor_time
              ? prevAnchor
              : forecast.anchor_time;
          for (let i = 0; i < candleTimes.length; i++) {
            if (candleTimes[i] <= focusAnchor) anchorIdx = i;
            else break;
          }
          const lastIdx = candleTimes.length - 1;
          const futureBars = Math.max(0, Math.ceil((pathEnd - last) / stepSec));
          focus = {
            from: Math.max(0, anchorIdx - FOCUS_BARS_BEFORE),
            to: lastIdx + futureBars + FOCUS_BARS_PAD,
          };
        }
      }
    }
    onPathNote?.(pathNote);

    if (focus) chart.timeScale().setVisibleLogicalRange(focus);
    else chart.timeScale().fitContent();
    chartRef.current = chart;
    seriesRef.current = series;

    return () => {
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
    };
  }, [
    data,
    openTrade,
    closedForSymbol,
    mark,
    forecastKey,
    chosenKey,
    visibleKey,
    forecast,
    chosen,
    visibleIds,
    prevPath,
    prevAnchor,
    prevInterval,
    onPathNote,
  ]);

  return (
    <ChartFrame heightClass="h-[420px]" label="Manual XTB chart">
      <div
        ref={containerRef}
        className="h-full w-full rounded border border-zinc-800 bg-zinc-950"
      />
    </ChartFrame>
  );
}
