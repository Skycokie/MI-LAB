"use client";

import { useEffect, useState } from "react";
import { Crosshair, Radar } from "lucide-react";
import {
  fetchJson,
  withRefresh,
  type SweepEvent,
  type SweepResponse,
  type SweepStatCategory,
} from "@/lib/api";
import { fmtPriceFor, isFxSymbol, priceDecimals } from "@/lib/format";

type Props = {
  symbol: string;
  refreshKey: number;
};

function fmt(n: number | null | undefined, symbol: string): string {
  if (n == null || !Number.isFinite(n)) return "—";
  return isFxSymbol(symbol)
    ? fmtPriceFor(n, symbol)
    : n.toFixed(priceDecimals(n, symbol));
}

function pct(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(0)}%`;
}

function gradeClass(g: string): string {
  if (g === "A") return "border-emerald-500/40 bg-emerald-500/10 text-emerald-300";
  if (g === "B") return "border-amber-500/40 bg-amber-500/10 text-amber-300";
  return "border-zinc-700 bg-zinc-900/60 text-zinc-400";
}

function stateClass(state: string): string {
  if (state === "ENTRY_ZONE")
    return "border-emerald-500/40 bg-emerald-500/10 text-emerald-300";
  if (state === "RECLAIMED")
    return "border-sky-500/40 bg-sky-500/10 text-sky-300";
  if (state === "SWEPT")
    return "border-amber-500/40 bg-amber-500/10 text-amber-300";
  return "border-zinc-700 bg-zinc-900/50 text-zinc-400";
}

function resultClass(r: string): string {
  if (r === "WIN") return "text-emerald-400";
  if (r === "FAIL") return "text-red-400";
  return "text-zinc-500";
}

function visibleCategories(cats: SweepStatCategory[]): SweepStatCategory[] {
  return cats.filter(
    (c) => !c.key.startsWith("_") || c.key === "_disp_setups" || c.key === "_all",
  );
}

export default function SweepReclaimPanel({ symbol, refreshKey }: Props) {
  const [data, setData] = useState<SweepResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [autoKey, setAutoKey] = useState(0);
  const requestKey = `${symbol}|${refreshKey}|${autoKey}`;

  useEffect(() => {
    const id = setInterval(() => setAutoKey((k) => k + 1), 30_000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    let cancelled = false;
    // Live tick uses cache; only the global Refresh button bypasses it.
    // Hardcoded refresh=true + autoKey starved Capital during entry scans.
    const path = withRefresh(
      `/api/sweep/${encodeURIComponent(symbol)}?interval=5m&bars=1000`,
      refreshKey,
    );
    fetchJson<SweepResponse>(path)
      .then((json) => {
        if (cancelled) return;
        setData(json);
        setError(null);
      })
      .catch((err: Error) => {
        if (cancelled) return;
        setError(err.message || "Sweep & Reclaim indisponibil");
        setData(null);
      });
    return () => {
      cancelled = true;
    };
  }, [symbol, refreshKey, autoKey, requestKey]);

  if (error) {
    return (
      <section className="rounded-lg border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-300">
        Sweep & Reclaim: {error}
      </section>
    );
  }

  if (!data) {
    return (
      <section className="rounded-lg border border-zinc-800 bg-zinc-900/40 p-4">
        <p className="text-sm text-zinc-500">
          Se calculează Sweep & Reclaim (măturări + statistici)…
        </p>
      </section>
    );
  }

  const live = data.live;
  const plan = live.plan;
  const cats = visibleCategories(data.stats.categories);
  const events = data.events.slice().reverse();

  return (
    <section className="space-y-4 rounded-lg border border-zinc-800 bg-zinc-900/40 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="inline-flex items-center gap-2 text-base font-semibold text-zinc-100">
            <Radar className="h-5 w-5 text-sky-400" />
            Sweep & Reclaim — {data.symbol}
          </h3>
          <p className="mt-1 max-w-3xl text-xs leading-relaxed text-zinc-500">
            Intrare doar după măturarea unui nivel protejat, reclaim și
            displacement. Stopul e în wick-ul sweep-ului. Nota vine din
            statistici pe barele disponibile ({data.stats.total_events}{" "}
            evenimente, orizont {data.stats.horizon_bars} bare).
            {data.data_source === "capital_cfd" && (
              <span className="text-emerald-400">
                {" "}
                ● Capital CFD ({data.feed_symbol}), ultima bară{" "}
                {data.last_bar_time_ro ?? "—"} RO.
              </span>
            )}
          </p>
        </div>
        <div
          className={`rounded border px-3 py-1.5 font-mono text-sm font-semibold ${gradeClass(live.grade)}`}
        >
          Notă {live.grade}
        </div>
      </div>

      <div className="grid gap-2.5 md:grid-cols-2 xl:grid-cols-4">
        <div className={`rounded border px-3 py-2 ${stateClass(live.state)}`}>
          <div className="text-[10px] uppercase tracking-wider text-zinc-500">
            Stare live
          </div>
          <div className="mt-0.5 font-mono text-sm font-semibold">
            {live.state}
          </div>
          <div className="mt-0.5 text-[11px] text-zinc-400">{live.label}</div>
        </div>
        <div className="rounded border border-zinc-800 bg-zinc-900/40 px-3 py-2">
          <div className="text-[10px] uppercase tracking-wider text-zinc-500">
            Ultimul sweep
          </div>
          <div className="mt-0.5 font-mono text-sm font-semibold text-zinc-100">
            {live.sweep
              ? `${live.sweep.label} @ ${fmt(live.sweep.level, symbol)}`
              : "—"}
          </div>
          <div className="mt-0.5 text-[11px] text-zinc-400">
            {live.sweep
              ? `wick ${fmt(live.sweep.wick, symbol)} · adâncime ${live.sweep.depth_atr.toFixed(2)}×ATR · ${live.sweep.ro_time ?? ""}`
              : "niciun sweep recent"}
          </div>
        </div>
        <div className="rounded border border-zinc-800 bg-zinc-900/40 px-3 py-2">
          <div className="text-[10px] uppercase tracking-wider text-zinc-500">
            Context
          </div>
          <div className="mt-0.5 font-mono text-sm font-semibold text-zinc-100">
            1h {data.htf_trend ?? "—"}
          </div>
          <div className="mt-0.5 text-[11px] text-zinc-400">
            {data.killzone.label} · ATR5 {fmt(data.atr, symbol)}
          </div>
        </div>
        <div className="rounded border border-zinc-800 bg-zinc-900/40 px-3 py-2">
          <div className="text-[10px] uppercase tracking-wider text-zinc-500">
            Categorie notă
          </div>
          <div className="mt-0.5 text-sm font-medium text-zinc-200">
            {live.grade_category?.label ?? "eșantion insuficient"}
          </div>
          <div className="mt-0.5 text-[11px] text-zinc-400">
            {live.grade_category
              ? `n=${live.grade_category.n} · WR ${pct(live.grade_category.win_rate)} · R mediu ${live.grade_category.avg_r ?? "—"}`
              : `minim ${data.stats.min_sample} cazuri pentru A/B`}
          </div>
        </div>
      </div>

      {plan ? (
        <div className="rounded border border-zinc-800 bg-black/30 p-3">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <h4 className="inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-zinc-300">
              <Crosshair className="h-4 w-4 text-amber-400" />
              Plan {plan.side}
            </h4>
          </div>
          {plan.sub_atr_stop ? (
            <p className="mb-2 rounded border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[11px] text-amber-300">
              Stopul din wick e sub-ATR ({plan.stop_atr?.toFixed(2)}×ATR) —
              RR-urile brute sunt umflate. Folosește stopul realist.
            </p>
          ) : null}
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5 font-mono text-xs">
            <div>
              <div className="text-[10px] uppercase text-zinc-500">Intrare</div>
              <div className="text-zinc-100">{fmt(plan.entry, symbol)}</div>
            </div>
            <div>
              <div className="text-[10px] uppercase text-zinc-500">
                Stop realist
              </div>
              <div className="text-red-300">
                {fmt(plan.honest_stop ?? plan.stop, symbol)}
              </div>
              <div className="text-[10px] font-sans text-zinc-500">
                wick {fmt(plan.stop, symbol)}
              </div>
            </div>
            <div>
              <div className="text-[10px] uppercase text-zinc-500">T1</div>
              <div className="text-emerald-300">
                {fmt(plan.t1, symbol)}
                {plan.honest_rr1 != null
                  ? ` (${plan.honest_rr1.toFixed(1)}R)`
                  : ""}
              </div>
            </div>
            <div>
              <div className="text-[10px] uppercase text-zinc-500">T2 / EQ</div>
              <div className="text-emerald-300/80">
                {fmt(plan.t2, symbol)}
                {plan.honest_rr2 != null
                  ? ` (${plan.honest_rr2.toFixed(1)}R)`
                  : ""}
              </div>
            </div>
            <div>
              <div className="text-[10px] uppercase text-zinc-500">Distanță</div>
              <div className="text-zinc-300">
                {fmt(live.distance_to_entry, symbol)} pt
              </div>
            </div>
          </div>
          <p className="mt-2 text-[11px] text-zinc-500">{plan.invalidation}</p>
        </div>
      ) : (
        <p className="rounded border border-zinc-800 bg-zinc-950/40 px-3 py-2 text-xs text-zinc-500">
          Nicio zonă de intrare încă — așteaptă reclaim + displacement pe
          ultimul sweep. Nu forța în mijlocul mișcării.
        </p>
      )}

      <div className="overflow-x-auto rounded border border-zinc-800">
        <table className="min-w-full text-left text-xs">
          <thead className="bg-zinc-950 text-[10px] uppercase tracking-wider text-zinc-500">
            <tr className="border-b border-zinc-800">
              <th className="px-3 py-2">Categorie</th>
              <th className="px-3 py-2">n</th>
              <th className="px-3 py-2">WR</th>
              <th className="px-3 py-2">R mediu</th>
              <th className="px-3 py-2">Notă</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-zinc-900">
            {cats.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-3 py-3 text-zinc-500">
                  Încă fără evenimente etichetate.
                </td>
              </tr>
            ) : (
              cats.map((c) => (
                <tr key={c.key} className="hover:bg-zinc-900/50">
                  <td className="px-3 py-2 text-zinc-300">
                    {c.label}
                    {c.small_sample ? (
                      <span className="ml-2 text-[10px] text-amber-500/80">
                        eșantion mic
                      </span>
                    ) : null}
                  </td>
                  <td className="px-3 py-2 font-mono text-zinc-400">{c.n}</td>
                  <td className="px-3 py-2 font-mono text-zinc-200">
                    {pct(c.win_rate)}
                  </td>
                  <td className="px-3 py-2 font-mono text-zinc-200">
                    {c.avg_r ?? "—"}
                  </td>
                  <td className="px-3 py-2">
                    <span
                      className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${gradeClass(c.grade)}`}
                    >
                      {c.grade}
                    </span>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      <div className="overflow-x-auto rounded border border-zinc-800">
        <table className="min-w-full text-left text-xs">
          <thead className="bg-zinc-950 text-[10px] uppercase tracking-wider text-zinc-500">
            <tr className="border-b border-zinc-800">
              <th className="px-3 py-2">Timp RO</th>
              <th className="px-3 py-2">Sweep</th>
              <th className="px-3 py-2">Adâncime</th>
              <th className="px-3 py-2">Reclaim / Disp</th>
              <th className="px-3 py-2">Rezultat</th>
              <th className="px-3 py-2">R</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-zinc-900 font-mono">
            {events.slice(0, 16).map((e: SweepEvent) => (
              <tr key={`${e.time}-${e.type}-${e.level}`} className="hover:bg-zinc-900/50">
                <td className="px-3 py-2 text-zinc-500">
                  {e.ro_time?.slice(5) ?? "—"}
                </td>
                <td className="px-3 py-2 text-zinc-200">
                  {e.label} {fmt(e.level, symbol)}
                </td>
                <td className="px-3 py-2 text-zinc-400">
                  {e.depth_atr.toFixed(2)}× · {e.depth_bucket}
                </td>
                <td className="px-3 py-2 text-zinc-400">
                  {e.reclaim_idx != null
                    ? `${e.reclaim_bars ?? "?"}b`
                    : "—"}
                  {" / "}
                  {e.displacement ? e.displacement_kind ?? "da" : "nu"}
                </td>
                <td className={`px-3 py-2 ${resultClass(e.result)}`}>
                  {e.result}
                </td>
                <td className="px-3 py-2 text-zinc-300">
                  {e.r_multiple ?? "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="text-[11px] leading-relaxed text-zinc-600">
        {data.disclaimer}
      </p>
    </section>
  );
}
