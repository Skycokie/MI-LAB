"use client";

import { useEffect, useState } from "react";
import { Bell, BookOpen, FlaskConical } from "lucide-react";
import {
  apiUrl,
  fetchJson,
  type JournalSignal,
  type JournalStats,
  type ResearchVerdict,
} from "@/lib/api";
import { useLab } from "@/context/LabContext";

function fmtR(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return "—";
  return `${v > 0 ? "+" : ""}${v.toFixed(2)}R`;
}

function outcomeClass(o: string): string {
  if (o === "WIN") return "text-emerald-400";
  if (o === "FAIL") return "text-red-400";
  if (o === "TIMEOUT") return "text-amber-400";
  return "text-zinc-400";
}

export default function ResearchBoard() {
  const { refreshKey } = useLab();
  const [verdicts, setVerdicts] = useState<ResearchVerdict[]>([]);
  const [stats, setStats] = useState<JournalStats | null>(null);
  const [signals, setSignals] = useState<JournalSignal[]>([]);
  const [alerts, setAlerts] = useState<JournalSignal[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      fetchJson<{ items: ResearchVerdict[] }>("/api/research/verdicts"),
      fetchJson<JournalStats>("/api/journal/stats"),
      fetchJson<{ items: JournalSignal[] }>("/api/journal?limit=60"),
      fetchJson<{ items: JournalSignal[] }>("/api/journal/alerts?hours=24"),
    ])
      .then(([v, s, j, a]) => {
        if (cancelled) return;
        setVerdicts(v.items);
        setStats(s);
        setSignals(j.items);
        setAlerts(a.items);
        setError(null);
      })
      .catch((e: Error) => {
        if (!cancelled) setError(e.message);
      });
    return () => {
      cancelled = true;
    };
  }, [refreshKey]);

  async function runCycle() {
    setRunning(true);
    try {
      await fetch(apiUrl("/api/journal/run"), { method: "POST" }).catch(
        () => null,
      );
      const [s, j, a] = await Promise.all([
        fetchJson<JournalStats>("/api/journal/stats"),
        fetchJson<{ items: JournalSignal[] }>("/api/journal?limit=60"),
        fetchJson<{ items: JournalSignal[] }>("/api/journal/alerts?hours=24"),
      ]);
      setStats(s);
      setSignals(j.items);
      setAlerts(a.items);
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="space-y-5">
      <div>
        <h2 className="inline-flex items-center gap-2 text-lg font-semibold text-zinc-100">
          <FlaskConical className="h-5 w-5 text-sky-400" />
          Cercetare & Jurnal forward-test
        </h2>
        <p className="mt-1 max-w-3xl text-xs leading-relaxed text-zinc-500">
          Verdicturile sunt din backtest-uri stricte (fără informație din
          viitor, cu costuri). Jurnalul înregistrează automat fiecare
          ENTRY_ZONE de grad A/B cu stopul realist și marchează singur
          WIN/FAIL/TIMEOUT — statistici pe date nevăzute, nu impresii.
        </p>
        {error ? <p className="mt-2 text-xs text-red-400">{error}</p> : null}
      </div>

      <div className="grid gap-3 md:grid-cols-2">
        {verdicts.map((v) => (
          <article
            key={v.name}
            className="rounded border border-zinc-800 bg-zinc-900/40 p-3"
          >
            <div className="flex items-start justify-between gap-2">
              <h3 className="text-sm font-semibold text-zinc-100">{v.name}</h3>
              <span
                className={`rounded px-2 py-0.5 font-mono text-[11px] font-bold ${
                  v.verdict === "GO"
                    ? "bg-emerald-500/15 text-emerald-400"
                    : "bg-red-500/15 text-red-400"
                }`}
              >
                {v.verdict}
              </span>
            </div>
            <p className="mt-1 text-[11px] text-zinc-500">
              {v.market} · OOS {v.oos_trades} tranzacții · expectanță{" "}
              <span className="font-mono text-zinc-300">
                {fmtR(v.expectancy_r)}
              </span>
            </p>
            <p className="mt-2 text-xs leading-relaxed text-zinc-400">{v.idea}</p>
            <p className="mt-1 text-xs leading-relaxed text-zinc-500">{v.note}</p>
            <p className="mt-1 font-mono text-[10px] text-zinc-600">{v.report}</p>
          </article>
        ))}
      </div>

      <div className="rounded border border-zinc-800 bg-zinc-900/40 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="inline-flex items-center gap-2 text-sm font-semibold text-zinc-100">
            <BookOpen className="h-4 w-4 text-amber-400" />
            Jurnal de semnale
          </h3>
          <button
            type="button"
            onClick={runCycle}
            disabled={running}
            className="rounded border border-zinc-700 px-2 py-1 text-[11px] text-zinc-300 hover:bg-zinc-800 disabled:opacity-50"
          >
            {running ? "Se scanează…" : "Rulează un ciclu acum"}
          </button>
        </div>
        {stats ? (
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 font-mono text-xs text-zinc-400">
            <span>
              total <span className="text-zinc-100">{stats.total}</span>
            </span>
            <span>
              deschise <span className="text-zinc-100">{stats.open}</span>
            </span>
            <span>
              rezolvate <span className="text-zinc-100">{stats.resolved}</span>
            </span>
            <span>
              win rate{" "}
              <span className="text-zinc-100">
                {stats.win_rate != null
                  ? `${(stats.win_rate * 100).toFixed(0)}%`
                  : "—"}
              </span>
            </span>
            <span>
              R mediu{" "}
              <span
                className={
                  (stats.avg_r ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                }
              >
                {fmtR(stats.avg_r)}
              </span>
            </span>
            <span>
              grad A {fmtR(stats.by_grade?.A?.avg_r)} (n=
              {stats.by_grade?.A?.n ?? 0})
            </span>
            <span>
              grad B {fmtR(stats.by_grade?.B?.avg_r)} (n=
              {stats.by_grade?.B?.n ?? 0})
            </span>
          </div>
        ) : (
          <p className="mt-2 text-xs text-zinc-500">Se încarcă statisticile…</p>
        )}

        {alerts.length > 0 ? (
          <div className="mt-3 rounded border border-amber-500/30 bg-amber-500/5 p-2">
            <h4 className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-amber-300">
              <Bell className="h-3.5 w-3.5" />
              Setup-uri grad A noi (24h): {alerts.length}
            </h4>
            <ul className="mt-1 space-y-0.5 font-mono text-[11px] text-amber-200/80">
              {alerts.slice(0, 8).map((a) => (
                <li key={a.id}>
                  {a.symbol} {a.interval} {a.side} @ {a.entry} · stop {a.stop}
                  {a.target ? ` · țintă ${a.target}` : ""} ·{" "}
                  {a.detected_ro ?? ""}
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        <div className="mt-3 overflow-x-auto">
          <table className="min-w-full text-left text-xs">
            <thead className="bg-zinc-950 text-[10px] uppercase tracking-wider text-zinc-500">
              <tr className="border-b border-zinc-800">
                <th className="px-2 py-1.5">Detectat (RO)</th>
                <th className="px-2 py-1.5">Simbol</th>
                <th className="px-2 py-1.5">TF</th>
                <th className="px-2 py-1.5">Direcție</th>
                <th className="px-2 py-1.5">Grad</th>
                <th className="px-2 py-1.5">Intrare</th>
                <th className="px-2 py-1.5">Stop realist</th>
                <th className="px-2 py-1.5">Țintă</th>
                <th className="px-2 py-1.5">Rezultat</th>
                <th className="px-2 py-1.5">R</th>
              </tr>
            </thead>
            <tbody>
              {signals.map((s) => (
                <tr key={s.id} className="border-b border-zinc-900">
                  <td className="px-2 py-1.5 font-mono text-zinc-400">
                    {s.detected_ro ?? "—"}
                  </td>
                  <td className="px-2 py-1.5 font-mono text-zinc-100">
                    {s.symbol}
                  </td>
                  <td className="px-2 py-1.5 font-mono text-zinc-400">
                    {s.interval}
                  </td>
                  <td className="px-2 py-1.5 font-mono text-zinc-300">{s.side}</td>
                  <td className="px-2 py-1.5 font-mono text-zinc-100">{s.grade}</td>
                  <td className="px-2 py-1.5 font-mono text-zinc-300">{s.entry}</td>
                  <td className="px-2 py-1.5 font-mono text-red-300">{s.stop}</td>
                  <td className="px-2 py-1.5 font-mono text-emerald-300">
                    {s.target ?? "—"}
                  </td>
                  <td
                    className={`px-2 py-1.5 font-mono font-semibold ${outcomeClass(s.outcome)}`}
                  >
                    {s.outcome}
                  </td>
                  <td className="px-2 py-1.5 font-mono text-zinc-300">
                    {fmtR(s.outcome_r)}
                  </td>
                </tr>
              ))}
              {signals.length === 0 ? (
                <tr>
                  <td colSpan={10} className="px-2 py-3 text-zinc-500">
                    Niciun semnal înregistrat încă. Poller-ul scanează la
                    fiecare 15 minute; sau rulează un ciclu manual.
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
