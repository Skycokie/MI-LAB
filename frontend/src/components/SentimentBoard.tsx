"use client";

import { useEffect, useMemo, useState } from "react";
import { Users } from "lucide-react";
import {
  fetchJson,
  withRefresh,
  type SentimentHistoryResponse,
  type SentimentItem,
  type SentimentResponse,
} from "@/lib/api";
import { useLab } from "@/context/LabContext";

function fmtDelta(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return "—";
  const sign = v > 0 ? "+" : "";
  return `${sign}${v.toFixed(1)}`;
}

function crowdLabel(crowd?: string): string {
  switch (crowd) {
    case "extreme_long":
      return "Extrem long";
    case "extreme_short":
      return "Extrem short";
    case "long_bias":
      return "Bias long";
    case "short_bias":
      return "Bias short";
    case "balanced":
      return "Echilibrat";
    default:
      return "—";
  }
}

function vsTrendLabel(v?: string): { text: string; className: string } {
  if (v === "with_trend")
    return { text: "cu trendul", className: "text-emerald-400" };
  if (v === "against_trend")
    return { text: "contra trend", className: "text-amber-400" };
  return { text: "necunoscut", className: "text-zinc-500" };
}

export default function SentimentBoard() {
  const { refreshKey, openSymbol } = useLab();
  const [data, setData] = useState<SentimentResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [history, setHistory] = useState<SentimentHistoryResponse | null>(null);
  const requestKey = `sentiment|${refreshKey}`;

  useEffect(() => {
    let cancelled = false;
    const path = withRefresh("/api/sentiment?with_trend=true", refreshKey);
    fetchJson<SentimentResponse>(path)
      .then((json) => {
        if (cancelled) return;
        setData(json);
        setError(null);
      })
      .catch((err: Error) => {
        if (cancelled) return;
        setError(err.message || "Eroare sentiment");
        setData(null);
      });
    return () => {
      cancelled = true;
    };
  }, [refreshKey, requestKey]);

  useEffect(() => {
    if (!selected) return;
    let cancelled = false;
    fetchJson<SentimentHistoryResponse>(
      `/api/sentiment/${encodeURIComponent(selected)}?hours=24`,
    )
      .then((json) => {
        if (!cancelled) setHistory(json);
      })
      .catch(() => {
        if (!cancelled) setHistory(null);
      });
    return () => {
      cancelled = true;
    };
  }, [selected, refreshKey]);

  const items = data?.items ?? [];
  const historyForSelected =
    selected && history?.symbol === selected ? history : null;
  const spark = useMemo(() => {
    if (!historyForSelected || historyForSelected.points.length < 2) return null;
    const vals = historyForSelected.points.map((p) => p.long_pct);
    const min = Math.min(...vals);
    const max = Math.max(...vals);
    const span = Math.max(1, max - min);
    const w = 280;
    const h = 64;
    const pts = historyForSelected.points
      .map((p, i) => {
        const x = (i / (historyForSelected.points.length - 1)) * w;
        const y = h - ((p.long_pct - min) / span) * (h - 4) - 2;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
    return { pts, min, max, w, h, last: vals[vals.length - 1] };
  }, [historyForSelected]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
            <Users className="h-4 w-4 text-amber-400" />
            Sentiment clienți Capital.com
          </h2>
          <p className="mt-1 max-w-2xl text-xs text-zinc-500">
            {data?.disclaimer ||
              "Procent long/short dintre clienții Capital pe CFD — nu e XTB și nu e volum."}
          </p>
        </div>
        {!data?.available && (
          <span className="rounded border border-amber-700/50 bg-amber-950/40 px-2 py-1 text-[11px] text-amber-300">
            CAPITAL_* neconfigurat
          </span>
        )}
      </div>

      {error && (
        <p className="rounded border border-red-800/60 bg-red-950/40 px-3 py-2 text-sm text-red-300">
          {error}
        </p>
      )}

      <div className="overflow-x-auto rounded border border-zinc-800">
        <table className="min-w-full text-left text-xs">
          <thead className="bg-zinc-900/80 text-[10px] uppercase tracking-wider text-zinc-500">
            <tr>
              <th className="px-3 py-2">Simbol</th>
              <th className="px-3 py-2">Long / Short</th>
              <th className="px-3 py-2">Mulțime</th>
              <th className="px-3 py-2">Δ 15m</th>
              <th className="px-3 py-2">Δ 1h</th>
              <th className="px-3 py-2">Δ zi</th>
              <th className="px-3 py-2">vs 15m/1h</th>
              <th className="px-3 py-2" />
            </tr>
          </thead>
          <tbody>
            {items.map((row) => (
              <SentimentRow
                key={row.symbol}
                row={row}
                selected={selected === row.symbol}
                onSelect={() =>
                  setSelected((s) => (s === row.symbol ? null : row.symbol))
                }
                onOpen={() => openSymbol(row.symbol, "smc")}
              />
            ))}
            {items.length === 0 && !error && (
              <tr>
                <td colSpan={8} className="px-3 py-6 text-center text-zinc-500">
                  Nicio mostră încă — așteaptă primul poll (~60s) sau apasă Refresh.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {selected && (
        <div className="rounded border border-zinc-800 bg-zinc-950/60 p-4">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="font-mono text-sm text-amber-400">{selected} · 24h</h3>
            <span className="text-[11px] text-zinc-500">
              {historyForSelected
                ? `${historyForSelected.count} mostre`
                : "se încarcă…"}
            </span>
          </div>
          {spark ? (
            <div>
              <svg
                viewBox={`0 0 ${spark.w} ${spark.h}`}
                className="h-16 w-full max-w-md text-amber-400"
                preserveAspectRatio="none"
              >
                <polyline
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.5"
                  points={spark.pts}
                />
              </svg>
              <p className="mt-1 text-[11px] text-zinc-500">
                Long %: min {spark.min.toFixed(1)} · max {spark.max.toFixed(1)} · acum{" "}
                {spark.last.toFixed(1)}
              </p>
            </div>
          ) : (
            <p className="text-xs text-zinc-500">
              Istoric insuficient — colectarea începe odată cu poller-ul.
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function SentimentRow({
  row,
  selected,
  onSelect,
  onOpen,
}: {
  row: SentimentItem;
  selected: boolean;
  onSelect: () => void;
  onOpen: () => void;
}) {
  if (!row.available) {
    return (
      <tr className="border-t border-zinc-900 text-zinc-600">
        <td className="px-3 py-2 font-mono">{row.symbol}</td>
        <td className="px-3 py-2" colSpan={7}>
          {row.message || "indisponibil"}
        </td>
      </tr>
    );
  }
  const longPct = row.long_pct ?? 50;
  const shortPct = row.short_pct ?? 50;
  const vs = vsTrendLabel(row.vs_trend);
  return (
    <tr
      className={`border-t border-zinc-900 ${selected ? "bg-amber-500/5" : "hover:bg-zinc-900/50"}`}
    >
      <td className="px-3 py-2">
        <button
          type="button"
          onClick={onSelect}
          className="font-mono text-amber-400 hover:underline"
        >
          {row.symbol}
        </button>
        {row.extreme && (
          <span className="ml-2 rounded border border-rose-700/50 px-1 text-[10px] text-rose-300">
            EXTREM
          </span>
        )}
      </td>
      <td className="px-3 py-2">
        <div className="flex w-40 items-center gap-2">
          <div className="h-2 flex-1 overflow-hidden rounded-sm bg-red-900/40">
            <div
              className="h-full bg-emerald-500/80"
              style={{ width: `${longPct}%` }}
            />
          </div>
          <span className="w-16 shrink-0 font-mono text-[10px] text-zinc-400">
            {longPct.toFixed(0)}/{shortPct.toFixed(0)}
          </span>
        </div>
      </td>
      <td className="px-3 py-2 text-zinc-300">{crowdLabel(row.crowd)}</td>
      <td className="px-3 py-2 font-mono text-zinc-400">{fmtDelta(row.delta_15m)}</td>
      <td className="px-3 py-2 font-mono text-zinc-400">{fmtDelta(row.delta_1h)}</td>
      <td className="px-3 py-2 font-mono text-zinc-400">{fmtDelta(row.delta_day)}</td>
      <td className={`px-3 py-2 ${vs.className}`}>
        {vs.text}
        <div className="text-[10px] text-zinc-600">
          {row.trend_15m ?? "—"} / {row.trend_1h ?? "—"}
        </div>
      </td>
      <td className="px-3 py-2 text-right">
        <button
          type="button"
          onClick={onOpen}
          className="rounded border border-zinc-700 px-2 py-0.5 text-[10px] text-zinc-400 hover:border-amber-500 hover:text-amber-400"
        >
          SMC
        </button>
      </td>
    </tr>
  );
}
