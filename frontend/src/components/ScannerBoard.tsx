"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { BarChart3, Crosshair, Grid3x3, Layers, Radar } from "lucide-react";
import {
  fetchJson,
  postJson,
  withRefresh,
  type EntryScanHit,
  type EntryScanIctScenario,
  type EntryScanResponse,
  type MomentumHit,
  type MomentumScanResponse,
  type ResearchBrief,
} from "@/lib/api";
import { SCENARIO_META } from "@/lib/positionScenarios";
import { useLab } from "@/context/LabContext";

type ScannerView = "entries" | "momentum";

function fmtPct(n: number): string {
  const sign = n > 0 ? "+" : "";
  return `${sign}${n.toFixed(2)}%`;
}

function fmtVol(n: number): string {
  if (n >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}K`;
  return String(n);
}

function fmtPx(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return "—";
  const abs = Math.abs(n);
  if (abs >= 1000) return n.toFixed(1);
  if (abs >= 10) return n.toFixed(2);
  return n.toFixed(4);
}

function feedLabel(source: string): string {
  if (source === "capital_cfd" || source === "capital") return "Capital";
  if (source === "htx") return "HTX";
  if (source === "alpaca" || source === "alpaca_iex" || source === "alpaca_iex_rest") {
    return "Alpaca";
  }
  return source;
}

function etaLabel(nextDue: string | null, now: number): string {
  if (!nextDue) return "—";
  const ms = new Date(nextDue).getTime() - now;
  if (Number.isNaN(ms) || ms <= 0) return "due";
  const m = Math.floor(ms / 60000);
  const s = Math.floor((ms % 60000) / 1000);
  return `${m}:${String(s).padStart(2, "0")}`;
}

export default function ScannerBoard() {
  const [view, setView] = useState<ScannerView>("entries");

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-1 rounded-lg border border-zinc-800 bg-zinc-950 p-1">
        <ViewTab
          active={view === "entries"}
          onClick={() => setView("entries")}
          label="Intrări"
        />
        <ViewTab
          active={view === "momentum"}
          onClick={() => setView("momentum")}
          label="Momentum US"
        />
      </div>
      {view === "entries" ? <EntriesPanel /> : <MomentumPanel />}
    </div>
  );
}

function ViewTab({
  active,
  onClick,
  label,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`rounded px-3 py-1.5 text-xs font-medium ${
        active
          ? "bg-amber-500/15 text-amber-300"
          : "text-zinc-500 hover:text-zinc-300"
      }`}
    >
      {label}
    </button>
  );
}

const SERIOUS_LS_KEY = "mil.scanner.serious";

function EntriesPanel() {
  const { refreshKey, openSymbol } = useLab();
  const [snap, setSnap] = useState<EntryScanResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [now, setNow] = useState(0);
  const [seriousOnly, setSeriousOnly] = useState(true);
  const hasSnapRef = useRef(false);

  useEffect(() => {
    try {
      const raw = localStorage.getItem(SERIOUS_LS_KEY);
      if (raw === "0") setSeriousOnly(false);
      if (raw === "1") setSeriousOnly(true);
    } catch {
      /* ignore */
    }
  }, []);

  function setSeriousMode(on: boolean) {
    setSeriousOnly(on);
    try {
      localStorage.setItem(SERIOUS_LS_KEY, on ? "1" : "0");
    } catch {
      /* ignore */
    }
  }

  const load = useCallback(async () => {
    const res = await fetchJson<EntryScanResponse>("/api/scanner/entries");
    setSnap(res);
    hasSnapRef.current = true;
    setError(null);
    setLoading(false);
  }, []);

  useEffect(() => {
    let cancelled = false;
    // Keep prior hits visible while refreshing — a blank "loading" row made
    // the cloud Scanner look empty during long entry-scan cycles.
    if (!hasSnapRef.current) setLoading(true);
    load().catch((err: Error) => {
      if (!cancelled) {
        setError(err.message);
        setLoading(false);
      }
    });
    const poll = setInterval(() => {
      load().catch(() => null);
    }, 10 * 60 * 1000);
    return () => {
      cancelled = true;
      clearInterval(poll);
    };
  }, [load, refreshKey]);

  const running = Boolean(snap?.running);
  useEffect(() => {
    if (!running) return;
    const id = setInterval(() => {
      load().catch(() => null);
    }, 4000);
    return () => clearInterval(id);
  }, [running, load]);

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  async function scanNow() {
    setLoading(true);
    try {
      await postJson("/api/scanner/entries/run", {});
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setLoading(false);
    }
  }

  const allHits = snap?.hits ?? [];
  const seriousHits = snap?.hits_serious ?? allHits.filter((h) => h.serious);
  const hits = seriousOnly ? seriousHits : allHits;
  const filters = snap?.serious_filters;
  const scanTotal = snap?.scan_total ?? 0;
  const scanDone = snap?.scanned ?? 0;
  const scanPct =
    scanTotal > 0 ? Math.min(100, Math.round((scanDone / scanTotal) * 100)) : 0;
  const asOf = snap?.as_of
    ? new Date(snap.as_of).toLocaleTimeString("ro-RO", {
        hour: "2-digit",
        minute: "2-digit",
        timeZone: "Europe/Bucharest",
      })
    : null;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="inline-flex items-center gap-2 text-lg font-semibold text-zinc-100">
            <Radar className="h-5 w-5 text-amber-400" />
            Intrări Sweep live
          </h2>
          <p className="text-xs text-zinc-500">
            {seriousOnly
              ? `Serios · depth ≥${filters?.min_depth_atr ?? 0.75} ATR · RR ≥${filters?.min_rr ?? 1.5} · Grade ${(filters?.grades ?? ["A"]).join("/")} · TF ${(filters?.intervals ?? ["5m", "15m", "1h"]).join("/")}`
              : "Toate ENTRY_ZONE A/B · 1m/5m/15m/1h · Capital + HTX + Alpaca · Grade A = ≥3 scenarii ICT"}
            {running && scanTotal > 0
              ? ` · progres ${scanDone}/${scanTotal} (${scanPct}%) · ~15–45 min/ciclu`
              : snap
                ? ` · ${snap.scanned} task-uri / ${snap.universe} simboluri · ${hits.length}/${allHits.length} hit-uri`
                : ""}
            {asOf ? ` · last ${asOf} RO` : ""}
            {snap?.skipped_delayed
              ? ` · ${snap.skipped_delayed} delayed skip`
              : ""}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="flex rounded border border-zinc-800 bg-zinc-950 p-0.5">
            <button
              type="button"
              onClick={() => setSeriousMode(true)}
              className={`rounded px-2.5 py-1 font-medium ${
                seriousOnly
                  ? "bg-amber-500/15 text-amber-300"
                  : "text-zinc-500 hover:text-zinc-300"
              }`}
              title="Doar sweep deep + RR mare + Grade A, fără 1m"
            >
              Serios
            </button>
            <button
              type="button"
              onClick={() => setSeriousMode(false)}
              className={`rounded px-2.5 py-1 font-medium ${
                !seriousOnly
                  ? "bg-zinc-800 text-zinc-200"
                  : "text-zinc-500 hover:text-zinc-300"
              }`}
            >
              Toate
            </button>
          </div>
          <span className="font-mono text-zinc-500">
            {running
              ? "scanning…"
              : `next ${etaLabel(snap?.next_due ?? null, now)}`}
          </span>
          <button
            type="button"
            onClick={() => void scanNow()}
            disabled={running}
            className="rounded border border-zinc-700 bg-black px-3 py-1.5 font-medium text-zinc-300 hover:border-amber-500 hover:text-amber-400 disabled:opacity-50"
          >
            Scan now
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-300">
          {error}
        </div>
      )}

      <div className="overflow-x-auto rounded-lg border border-zinc-800">
        <table className="min-w-full text-left text-sm">
          <thead className="border-b border-zinc-800 bg-zinc-950 text-[11px] uppercase tracking-wider text-zinc-500">
            <tr>
              <th className="px-3 py-2.5 font-medium">Symbol</th>
              <th className="px-3 py-2.5 font-medium">TF</th>
              <th className="px-3 py-2.5 font-medium">Side</th>
              <th className="px-3 py-2.5 font-medium">Grade</th>
              <th className="px-3 py-2.5 font-medium">Scenarii</th>
              <th className="px-3 py-2.5 font-medium">OF</th>
              <th className="px-3 py-2.5 font-medium">Entry</th>
              <th className="px-3 py-2.5 font-medium">Stop</th>
              <th className="px-3 py-2.5 font-medium">T1</th>
              <th className="px-3 py-2.5 font-medium">RR</th>
              <th className="px-3 py-2.5 font-medium">Size</th>
              <th className="px-3 py-2.5 font-medium">Live</th>
              <th className="px-3 py-2.5 font-medium">Last bar</th>
              <th className="px-3 py-2.5 font-medium">Brief</th>
              <th className="px-3 py-2.5 font-medium">Open</th>
            </tr>
          </thead>
          <tbody>
            {hits.length === 0 && (loading || running) && (
              <tr>
                <td
                  colSpan={15}
                  className="px-3 py-10 text-center text-sm text-zinc-500"
                >
                  {running ? (
                    <span>
                      Scan live (1m·5m·15m·1h, scenarii ICT)…
                      {scanTotal > 0 ? (
                        <>
                          {" "}
                          <span className="font-mono text-amber-400/90">
                            {scanDone}/{scanTotal}
                          </span>{" "}
                          ({scanPct}%)
                        </>
                      ) : (
                        " pornire…"
                      )}
                      <span className="mt-2 block text-[11px] text-zinc-600">
                        ~1032 task-uri · Capital + HTX + Alpaca · poate dura 15–45
                        min; lași tab-ul deschis sau revii mai târziu.
                      </span>
                    </span>
                  ) : (
                    "Se încarcă snapshot-ul de intrări…"
                  )}
                </td>
              </tr>
            )}
            {hits.length === 0 && !loading && !running && (
              <tr>
                <td
                  colSpan={15}
                  className="px-3 py-10 text-center text-sm text-zinc-500"
                >
                  {seriousOnly && allHits.length > 0
                    ? `Niciun hit Serios (${allHits.length} în Toate). Comută pe Toate sau așteaptă sweep deep + RR ≥${filters?.min_rr ?? 1.5}.`
                    : "Nicio ENTRY_ZONE A/B live acum. Următorul scan automat e în ~10 min, sau Scan now."}
                </td>
              </tr>
            )}
            {hits.map((h) => (
              <EntryRow
                key={`${h.symbol}-${h.interval}-${h.side}`}
                hit={h}
                onSmc={() => openSymbol(h.symbol, "smc")}
              />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const SCENARIO_COLORS: Record<string, string> = {
  continuation: SCENARIO_META.continuation.color,
  fvg_retest: SCENARIO_META.fvg_retest.color,
  liquidity_sweep: SCENARIO_META.liquidity_sweep.color,
  rejection: SCENARIO_META.rejection.color,
  invalidation: SCENARIO_META.invalidation.color,
};

function OfChip({ hit }: { hit: EntryScanHit }) {
  const side = hit.of_stacked_side;
  const count = hit.of_stacked_count ?? 0;
  if (!side || count < 3) {
    return <span className="text-[10px] text-zinc-600">—</span>;
  }
  const arrow = side === "BUY" ? "↑" : "↓";
  const aligned = hit.of_aligned;
  const tone =
    aligned === true
      ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
      : aligned === false
        ? "border-zinc-600 bg-zinc-900 text-zinc-500"
        : side === "BUY"
          ? "border-orange-500/40 bg-orange-500/10 text-orange-300"
          : "border-rose-500/40 bg-rose-500/10 text-rose-300";
  const title = [
    `Stacked ${count} ${side}`,
    hit.of_delta != null ? `Δ ${hit.of_delta}` : null,
    aligned === true ? "aligned cu side" : aligned === false ? "contra side" : null,
    "Capital CFD bid/ask",
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <span
      className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-medium ${tone}`}
      title={title}
    >
      OF {count}
      {arrow}
    </span>
  );
}

function IctScenarioChips({ hit }: { hit: EntryScanHit }) {
  const legacy = (hit as EntryScanHit & { scenarios?: EntryScanIctScenario[] })
    .scenarios;
  const list = hit.ict_scenarios ?? legacy ?? [];
  const count = hit.ict_scenario_count ?? list.filter((s) => s.available).length;
  const ids = hit.ict_scenario_ids ?? [];
  if (!list.length && count === 0) {
    return <span className="text-[10px] text-zinc-600">—</span>;
  }
  if (!list.length && count > 0 && ids.length > 0) {
    return (
      <span className="font-mono text-[10px] text-zinc-400" title={ids.join(", ")}>
        {count}/5 · {ids.map((id) => SCENARIO_META[id as keyof typeof SCENARIO_META]?.short ?? id).join(" · ")}
      </span>
    );
  }
  return (
    <div className="flex flex-col gap-1">
      <span className="font-mono text-[10px] text-zinc-400">{count}/5</span>
      <div className="flex max-w-[200px] flex-wrap gap-1">
        {list.map((s: EntryScanIctScenario) => {
          const color = SCENARIO_COLORS[s.id] ?? "#71717a";
          const on = s.available;
          return (
            <span
              key={s.id}
              className={`rounded border px-1 py-0.5 text-[9px] font-medium ${
                on ? "" : "border-zinc-800 text-zinc-600 opacity-50"
              }`}
              style={
                on
                  ? {
                      borderColor: `${color}66`,
                      color,
                      backgroundColor: `${color}14`,
                    }
                  : undefined
              }
              title={s.unavailable_reason ?? s.path_summary ?? s.short}
            >
              {s.short}
            </span>
          );
        })}
      </div>
    </div>
  );
}

function stanceTone(stance: string): string {
  if (stance === "CONFIRM") return "text-emerald-300 border-emerald-500/40 bg-emerald-500/10";
  if (stance === "CONTRA") return "text-red-300 border-red-500/40 bg-red-500/10";
  return "text-amber-300 border-amber-500/40 bg-amber-500/10";
}

function EntryRow({
  hit: h,
  onSmc,
}: {
  hit: EntryScanHit;
  onSmc: () => void;
}) {
  const long = h.side === "LONG";
  const [open, setOpen] = useState(false);
  const [brief, setBrief] = useState<ResearchBrief | null>(null);
  const [briefErr, setBriefErr] = useState<string | null>(null);
  const [loadingBrief, setLoadingBrief] = useState(false);

  async function loadBrief(force = false) {
    setLoadingBrief(true);
    setBriefErr(null);
    try {
      const res = await postJson<ResearchBrief>("/api/research/brief", {
        hit: h,
        force,
      });
      setBrief(res);
      setOpen(true);
    } catch (e) {
      setBriefErr(e instanceof Error ? e.message : String(e));
      setOpen(true);
    } finally {
      setLoadingBrief(false);
    }
  }

  return (
    <>
      <tr className="border-b border-zinc-900/80 hover:bg-zinc-900/50">
        <td className="px-3 py-2.5">
          <div className="font-mono font-semibold text-amber-400">{h.symbol}</div>
          <div className="truncate text-[10px] text-zinc-600">
            {h.htf_trend || h.label || "—"}
          </div>
        </td>
        <td className="px-3 py-2.5 font-mono text-zinc-300">{h.interval}</td>
        <td className="px-3 py-2.5 font-mono">
          <span className={long ? "text-emerald-400" : "text-red-400"}>
            {h.side || "—"}
          </span>
        </td>
        <td className="px-3 py-2.5 font-mono">
          <span className={h.grade === "A" ? "text-emerald-400" : "text-amber-400"}>
            {h.grade}
          </span>
          {h.ict_downgraded && (
            <p
              className="mt-0.5 max-w-[140px] text-[9px] leading-tight text-amber-500/90"
              title={h.ict_downgrade_reason ?? ""}
            >
              ICT ↓
            </p>
          )}
        </td>
        <td className="px-3 py-2.5">
          <IctScenarioChips hit={h} />
        </td>
        <td className="px-3 py-2.5">
          <OfChip hit={h} />
        </td>
        <td className="px-3 py-2.5 font-mono text-zinc-200">{fmtPx(h.entry)}</td>
        <td className="px-3 py-2.5 font-mono text-zinc-400">{fmtPx(h.stop)}</td>
        <td className="px-3 py-2.5 font-mono text-zinc-200">{fmtPx(h.target)}</td>
        <td className="px-3 py-2.5 font-mono text-zinc-300">
          {(h.honest_rr ?? h.target_rr) != null
            ? `${(h.honest_rr ?? h.target_rr)!.toFixed(2)}R`
            : "—"}
        </td>
        <td className="px-3 py-2.5 font-mono text-[11px] text-zinc-400">
          {h.depth_atr != null ? (
            <span
              className={
                h.serious
                  ? "text-amber-300"
                  : h.depth_atr >= 0.5
                    ? "text-zinc-300"
                    : "text-zinc-600"
              }
              title={
                h.serious
                  ? "Serios: depth + RR + grade A"
                  : `Sweep ${h.depth_bucket ?? "?"} · ${(h.honest_rr ?? h.target_rr) != null ? `${(h.honest_rr ?? h.target_rr)!.toFixed(2)}R` : "—"}`
              }
            >
              {h.depth_atr.toFixed(2)}ATR
              {(h.honest_rr ?? h.target_rr) != null
                ? ` · ${(h.honest_rr ?? h.target_rr)!.toFixed(1)}R`
                : ""}
            </span>
          ) : (
            "—"
          )}
        </td>
        <td className="px-3 py-2.5">
          <span className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
            {feedLabel(h.data_source)}
          </span>
        </td>
        <td className="px-3 py-2.5 font-mono text-[11px] text-zinc-500">
          {h.last_bar_time_ro || "—"}
        </td>
        <td className="px-3 py-2.5">
          <button
            type="button"
            disabled={loadingBrief}
            onClick={() => {
              if (open && brief) {
                setOpen(false);
                return;
              }
              void loadBrief(false);
            }}
            className="rounded border border-zinc-700 bg-black px-2 py-1 text-[10px] font-medium text-zinc-300 hover:border-sky-500/50 hover:text-sky-300 disabled:opacity-50"
            title="Brief on-demand (nu rulează în ciclul Scanner)"
          >
            {loadingBrief ? "…" : open ? "Hide" : "Brief"}
          </button>
        </td>
        <td className="px-3 py-2.5">
          <OpenBtn label="SMC" icon={Crosshair} onClick={onSmc} />
        </td>
      </tr>
      {open && (
        <tr className="border-b border-zinc-900/80 bg-zinc-950/80">
          <td colSpan={15} className="px-3 py-3">
            {briefErr && (
              <p className="text-xs text-red-300">{briefErr}</p>
            )}
            {brief && (
              <div className="space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded border px-2 py-0.5 font-mono text-[11px] font-medium ${stanceTone(brief.stance)}`}
                  >
                    {brief.stance}
                  </span>
                  <span className="font-mono text-[11px] text-zinc-500">
                    score {brief.score}
                    {brief.cached ? " · cache" : ""}
                    {brief.source === "openai" ? " · LLM" : " · local"}
                  </span>
                  <button
                    type="button"
                    onClick={() => void loadBrief(true)}
                    disabled={loadingBrief}
                    className="text-[10px] text-zinc-500 underline hover:text-zinc-300 disabled:opacity-50"
                  >
                    refresh
                  </button>
                </div>
                <p className="max-w-3xl text-sm leading-relaxed text-zinc-300">
                  {brief.summary}
                </p>
                {brief.bullets.length > 0 && (
                  <ul className="list-inside list-disc text-[12px] text-zinc-400">
                    {brief.bullets.map((b) => (
                      <li key={b}>{b}</li>
                    ))}
                  </ul>
                )}
                {brief.news && brief.news.length > 0 && (
                  <div className="text-[11px] text-zinc-500">
                    News:{" "}
                    {brief.news
                      .slice(0, 3)
                      .map((n) => n.title)
                      .filter(Boolean)
                      .join(" · ")}
                  </div>
                )}
                <p className="text-[10px] text-zinc-600">{brief.disclaimer}</p>
              </div>
            )}
          </td>
        </tr>
      )}
    </>
  );
}

function MomentumPanel() {
  const { refreshKey, openSymbol } = useLab();
  const [minGap, setMinGap] = useState(3);
  const [minRvol, setMinRvol] = useState(2);
  const [minPrice, setMinPrice] = useState(5);
  const [maxPrice, setMaxPrice] = useState(100);
  const [applied, setApplied] = useState({
    minGap: 3,
    minRvol: 2,
    minPrice: 5,
    maxPrice: 100,
  });

  const [hits, setHits] = useState<MomentumHit[]>([]);
  const [meta, setMeta] = useState<{
    scanned: number;
    universe: number;
    asOf: string;
  } | null>(null);
  const [errors, setErrors] = useState<MomentumScanResponse["errors"]>([]);
  const [fetchedFor, setFetchedFor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const requestKey = [
    applied.minGap,
    applied.minRvol,
    applied.minPrice,
    applied.maxPrice,
    refreshKey,
  ].join("|");

  useEffect(() => {
    let cancelled = false;
    const qs = new URLSearchParams({
      min_gap: String(applied.minGap),
      min_rvol: String(applied.minRvol),
      min_price: String(applied.minPrice),
      max_price: String(applied.maxPrice),
    });
    const path = withRefresh(`/api/scanner/momentum?${qs}`, refreshKey);

    fetchJson<MomentumScanResponse>(path)
      .then((res) => {
        if (cancelled) return;
        setHits(res.hits);
        setErrors(res.errors);
        setMeta({
          scanned: res.scanned,
          universe: res.universe_size,
          asOf: res.as_of,
        });
        setError(null);
        setFetchedFor(requestKey);
      })
      .catch((err: Error) => {
        if (cancelled) return;
        setError(err.message);
        setHits([]);
        setFetchedFor(requestKey);
      });

    return () => {
      cancelled = true;
    };
  }, [applied, refreshKey, requestKey]);

  const loading = fetchedFor !== requestKey;

  function onApply(e: FormEvent) {
    e.preventDefault();
    setApplied({
      minGap,
      minRvol,
      minPrice,
      maxPrice,
    });
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="inline-flex items-center gap-2 text-lg font-semibold text-zinc-100">
            <Radar className="h-5 w-5 text-amber-400" />
            US Momentum Scanner
          </h2>
          <p className="text-xs text-zinc-500">
            Liquid universe · gap + relative volume ·{" "}
            <span className="text-amber-500/90">Yahoo delayed ~15m</span>
            {meta
              ? ` · ${meta.scanned}/${meta.universe} scanned · ${hits.length} hits`
              : ""}
          </p>
        </div>
        <form
          onSubmit={onApply}
          className="flex flex-wrap items-end gap-2 text-xs"
        >
          <FilterField
            label="Min |gap| %"
            value={minGap}
            onChange={setMinGap}
            step={0.5}
          />
          <FilterField
            label="Min RVOL"
            value={minRvol}
            onChange={setMinRvol}
            step={0.25}
          />
          <FilterField
            label="Min $"
            value={minPrice}
            onChange={setMinPrice}
            step={1}
          />
          <FilterField
            label="Max $"
            value={maxPrice}
            onChange={setMaxPrice}
            step={1}
          />
          <button
            type="submit"
            className="rounded border border-zinc-700 bg-black px-3 py-1.5 font-medium text-zinc-300 hover:border-amber-500 hover:text-amber-400"
          >
            Scan
          </button>
        </form>
      </div>

      {error && (
        <div className="rounded border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-300">
          {error}
        </div>
      )}

      <div className="overflow-x-auto rounded-lg border border-zinc-800">
        <table className="min-w-full text-left text-sm">
          <thead className="border-b border-zinc-800 bg-zinc-950 text-[11px] uppercase tracking-wider text-zinc-500">
            <tr>
              <th className="px-3 py-2.5 font-medium">Symbol</th>
              <th className="px-3 py-2.5 font-medium">Price</th>
              <th className="px-3 py-2.5 font-medium">Gap</th>
              <th className="px-3 py-2.5 font-medium">RVOL</th>
              <th className="px-3 py-2.5 font-medium">Volume</th>
              <th className="px-3 py-2.5 font-medium">Open</th>
            </tr>
          </thead>
          <tbody>
            {loading && (
              <tr>
                <td
                  colSpan={6}
                  className="px-3 py-10 text-center text-sm text-zinc-500"
                >
                  Scanning universe…
                </td>
              </tr>
            )}
            {!loading && hits.length === 0 && (
              <tr>
                <td
                  colSpan={6}
                  className="px-3 py-10 text-center text-sm text-zinc-500"
                >
                  No hits for current filters. Lower min gap / RVOL or widen
                  price range.
                </td>
              </tr>
            )}
            {!loading &&
              hits.map((h) => {
                const up = h.gap_pct >= 0;
                return (
                  <tr
                    key={h.symbol}
                    className="border-b border-zinc-900/80 hover:bg-zinc-900/50"
                  >
                    <td className="px-3 py-2.5">
                      <div className="font-mono font-semibold text-amber-400">
                        {h.symbol}
                      </div>
                      <div className="truncate text-[10px] text-zinc-600">
                        {h.name || "—"}
                      </div>
                    </td>
                    <td className="px-3 py-2.5 font-mono text-zinc-200">
                      {h.price}
                    </td>
                    <td className="px-3 py-2.5 font-mono">
                      <span
                        className={up ? "text-emerald-400" : "text-red-400"}
                      >
                        {fmtPct(h.gap_pct)}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 font-mono text-zinc-200">
                      {h.rvol.toFixed(2)}×
                    </td>
                    <td className="px-3 py-2.5 font-mono text-zinc-400">
                      {fmtVol(h.volume)}
                      <span className="text-zinc-600">
                        {" "}
                        / avg {fmtVol(h.avg_volume)}
                      </span>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex flex-wrap gap-1">
                        <OpenBtn
                          label="GEX"
                          icon={BarChart3}
                          onClick={() => openSymbol(h.symbol, "gex")}
                        />
                        <OpenBtn
                          label="VP"
                          icon={Layers}
                          onClick={() => openSymbol(h.symbol, "vp")}
                        />
                        <OpenBtn
                          label="FP"
                          icon={Grid3x3}
                          onClick={() => openSymbol(h.symbol, "fp")}
                        />
                      </div>
                    </td>
                  </tr>
                );
              })}
          </tbody>
        </table>
      </div>

      {errors.length > 0 && (
        <p className="text-[11px] text-zinc-600">
          {errors.length} symbols failed to fetch (Yahoo rate / missing data).
        </p>
      )}
    </div>
  );
}

function FilterField({
  label,
  value,
  onChange,
  step,
}: {
  label: string;
  value: number;
  onChange: (n: number) => void;
  step: number;
}) {
  return (
    <label className="flex flex-col gap-1 text-zinc-500">
      <span className="text-[10px] uppercase tracking-wider">{label}</span>
      <input
        type="number"
        value={value}
        step={step}
        onChange={(e) => onChange(Number(e.target.value))}
        className="w-20 rounded border border-zinc-700 bg-black px-2 py-1.5 font-mono text-amber-400 outline-none focus:border-amber-500"
      />
    </label>
  );
}

function OpenBtn({
  label,
  icon: Icon,
  onClick,
}: {
  label: string;
  icon: typeof BarChart3;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex items-center gap-1 rounded border border-zinc-700 px-2 py-1 text-[10px] font-medium text-zinc-400 hover:border-amber-500/50 hover:text-amber-400"
    >
      <Icon className="h-3 w-3" />
      {label}
    </button>
  );
}
