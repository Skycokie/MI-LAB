"use client";

import { FormEvent, useMemo, useState } from "react";
import {
  Activity,
  BarChart3,
  Bell,
  Bitcoin,
  Bookmark,
  CandlestickChart,
  CircleDollarSign,
  Crosshair,
  FlaskConical,
  Layers,
  RefreshCw,
  Grid3x3,
  Radar,
  Radio,
  Sparkles,
  Users,
  NotebookPen,
  Scale,
} from "lucide-react";
import GexChart from "@/components/GexChart";
import VolumeProfileChart from "@/components/VolumeProfileChart";
import FootprintAlphaChart from "@/components/FootprintAlphaChart";
import WatchlistBoard from "@/components/WatchlistBoard";
import SignalsBoard from "@/components/SignalsBoard";
import ScannerBoard from "@/components/ScannerBoard";
import AlertsBoard from "@/components/AlertsBoard";
import SmcBoard from "@/components/SmcBoard";
import ForecastBoard from "@/components/ForecastBoard";
import SentimentBoard from "@/components/SentimentBoard";
import ResearchBoard from "@/components/ResearchBoard";
import ManualTradesBoard from "@/components/ManualTradesBoard";
import BasisBoard from "@/components/BasisBoard";
import { LabProvider, useLab, type LabTab } from "@/context/LabContext";

const TABS: { id: LabTab; label: string; hint: string; icon: typeof Activity }[] =
  [
    {
      id: "watch",
      label: "Watchlist",
      hint: "CFD daily tracking · price · Δ · absorption",
      icon: Bookmark,
    },
    {
      id: "crypto",
      label: "Crypto",
      hint: "Crypto CFDs · BTC.US ETH.US · HTX bars · price · Δ",
      icon: Bitcoin,
    },
    {
      id: "indices",
      label: "Indici",
      hint: "Index CFDs · USA500 US100 GER40 · Capital live",
      icon: CandlestickChart,
    },
    {
      id: "forex",
      label: "Forex",
      hint: "Forex pairs · EURUSD GBPUSD USDJPY · VP / FP / absorption · CME futures volume",
      icon: CircleDollarSign,
    },
    {
      id: "signals",
      label: "Signals",
      hint: "Absorption feed across your watchlist",
      icon: Radio,
    },
    {
      id: "scanner",
      label: "Scanner",
      hint: "Intrări Sweep live · Capital+HTX · 10 min",
      icon: Radar,
    },
    {
      id: "alerts",
      label: "Alerte",
      hint: "Watchlist rules · breakout / RVOL / RSI · Alpaca risk",
      icon: Bell,
    },
    {
      id: "manual",
      label: "Manual XTB",
      hint: "Registru vizual BUY / SELL / CLOSE · fără execuție la broker · o poziție deschisă per simbol",
      icon: NotebookPen,
    },
    {
      id: "basis",
      label: "Calibrare XTB",
      hint: "Offset XTB − app · stale/drift remind · fără API XTB",
      icon: Scale,
    },
    {
      id: "gex",
      label: "US Equities & ETFs - GEX",
      hint: "Gamma Exposure · Stocks & ETFs",
      icon: BarChart3,
    },
    {
      id: "vp",
      label: "Volume Profile Engine",
      hint: "POC / VAH / VAL + Absorption",
      icon: Layers,
    },
    {
      id: "smc",
      label: "SMC / FVG (ICT)",
      hint: "FVG / iFVG · OB / Breaker · BOS / CHoCH / MSS / CISD · BSL/SSL · OTE",
      icon: Crosshair,
    },
    {
      id: "fp",
      label: "Footprint / Order Flow",
      hint: "Estimated Bid/Ask Imbalances",
      icon: Grid3x3,
    },
    {
      id: "forecast",
      label: "Forecast",
      hint: "Kronos-mini + ICT Forecast: FVG după BOS/CHoCH · sweep EQH/EQL · BSL/SSL · macro",
      icon: Sparkles,
    },
    {
      id: "sentiment",
      label: "Sentiment",
      hint: "Capital.com client long/short % · extreme ≥70% · vs trend 15m/1h",
      icon: Users,
    },
    {
      id: "research",
      label: "Cercetare",
      hint: "Verdicturi backtest · jurnal forward-test · alerte grad A",
      icon: FlaskConical,
    },
  ];

export default function Home() {
  return (
    <LabProvider>
      <LabShell />
    </LabProvider>
  );
}

function LabShell() {
  const {
    activeSymbol,
    setActiveSymbol,
    tab,
    setTab,
    bumpRefresh,
    basisHealth,
  } = useLab();
  /** Local draft while typing; null means show activeSymbol from context. */
  const [draft, setDraft] = useState<string | null>(null);
  const [lastRefresh, setLastRefresh] = useState<string | null>(null);
  const [spinning, setSpinning] = useState(false);

  const inputValue = draft ?? activeSymbol;

  const active = useMemo(() => TABS.find((t) => t.id === tab)!, [tab]);
  const basisAttention = basisHealth?.needs_attention ?? [];

  function selectTab(next: LabTab) {
    setDraft(null);
    setTab(next);
  }

  function applyTicker(value: string) {
    const next = value.trim().toUpperCase();
    if (!next) return;
    setDraft(null);
    setActiveSymbol(next);
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    applyTicker(inputValue);
  }

  function refresh() {
    bumpRefresh();
    setLastRefresh(new Date().toLocaleTimeString("en-GB"));
    setSpinning(true);
    window.setTimeout(() => setSpinning(false), 800);
  }

  return (
    <div className="flex min-h-screen bg-black text-zinc-100">
      <aside className="sticky top-0 flex h-screen w-56 shrink-0 flex-col border-r border-zinc-800 bg-zinc-950">
        <div className="flex items-center gap-2 border-b border-zinc-800 px-4 py-3.5">
          <span className="rounded-sm bg-amber-500 px-1.5 py-0.5 font-mono text-xs font-bold text-black">
            MIL
          </span>
          <span className="text-xs font-semibold tracking-wide text-zinc-100">
            Market Institutional Lab
          </span>
        </div>
        <nav
          className="flex-1 space-y-0.5 overflow-y-auto px-2 py-3"
          role="tablist"
          aria-orientation="vertical"
        >
          {TABS.map((t) => {
            const Icon = t.icon;
            const isActive = t.id === tab;
            return (
              <button
                key={t.id}
                role="tab"
                aria-selected={isActive}
                type="button"
                title={t.hint}
                onClick={() => selectTab(t.id)}
                className={`flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-[13px] font-medium transition ${
                  isActive
                    ? "bg-amber-500/15 text-amber-400"
                    : "text-zinc-500 hover:bg-zinc-900 hover:text-zinc-200"
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" />
                <span className="truncate">{t.label}</span>
              </button>
            );
          })}
        </nav>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 border-b border-zinc-800 bg-zinc-950/95 backdrop-blur">
          <div className="flex flex-wrap items-center gap-3 px-4 py-3 sm:px-6">
            <form onSubmit={onSubmit} className="flex min-w-0 flex-1 items-center gap-2">
              <label className="sr-only" htmlFor="mil-search">
                Search
              </label>
              <input
                id="mil-search"
                value={inputValue}
                onChange={(e) => setDraft(e.target.value.toUpperCase())}
                placeholder="Search symbol · SPY, EURUSD, BTC.US…"
                spellCheck={false}
                className="w-full max-w-md rounded border border-zinc-700 bg-black px-3 py-1.5 font-mono text-sm text-amber-400 outline-none placeholder:text-zinc-600 focus:border-amber-500"
              />
              <button
                type="submit"
                className="shrink-0 rounded border border-zinc-700 px-3 py-1.5 text-xs font-medium text-zinc-300 transition hover:border-amber-500 hover:text-amber-400"
              >
                Load
              </button>
            </form>

            <div className="flex items-center gap-3">
              {lastRefresh && (
                <span className="hidden font-mono text-[11px] text-zinc-500 sm:inline">
                  refreshed {lastRefresh}
                </span>
              )}
              <button
                type="button"
                onClick={refresh}
                className="inline-flex items-center gap-2 rounded bg-amber-500 px-3 py-1.5 text-xs font-semibold text-black transition hover:bg-amber-400"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${spinning ? "animate-spin" : ""}`}
                />
                Refresh Data
              </button>
            </div>
          </div>
        </header>

        <main className="w-full flex-1 px-4 py-6 sm:px-6">
          <p className="mb-4 text-[11px] uppercase tracking-[0.2em] text-zinc-600">
            {active.hint}
          </p>

          {basisAttention.length > 0 && tab !== "basis" && (
            <button
              type="button"
              onClick={() => selectTab("basis")}
              className="mb-4 w-full rounded border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-left text-xs text-amber-200 hover:border-amber-400/60"
            >
              <span className="font-semibold text-amber-300">Calibrare XTB</span>
              {" · "}
              {basisAttention
                .slice(0, 6)
                .map((r) => r.label || r.yahoo_symbol)
                .join(", ")}
              {basisAttention.length > 6
                ? ` +${basisAttention.length - 6}`
                : ""}
              {" — "}
              stale/drift · click pentru recalibrare (introduci prețul XTB)
            </button>
          )}

          {tab === "watch" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <WatchlistBoard />
            </section>
          )}

          {tab === "crypto" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <WatchlistBoard variant="crypto" />
            </section>
          )}

          {tab === "indices" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <WatchlistBoard variant="indices" />
            </section>
          )}

          {tab === "forex" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <WatchlistBoard variant="forex" />
            </section>
          )}

          {tab === "signals" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <SignalsBoard />
            </section>
          )}

          {tab === "scanner" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <ScannerBoard />
            </section>
          )}

          {tab === "alerts" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <AlertsBoard />
            </section>
          )}

          {tab === "manual" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <ManualTradesBoard />
            </section>
          )}

          {tab === "basis" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <BasisBoard />
            </section>
          )}

          {tab === "gex" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <GexChart />
            </section>
          )}

          {tab === "vp" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <VolumeProfileChart />
            </section>
          )}

          {tab === "smc" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <SmcBoard />
            </section>
          )}

          {tab === "fp" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <FootprintAlphaChart />
            </section>
          )}

          {tab === "forecast" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <ForecastBoard />
            </section>
          )}

          {tab === "sentiment" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <SentimentBoard />
            </section>
          )}

          {tab === "research" && (
            <section className="rounded-lg border border-zinc-800 bg-zinc-950 p-4 sm:p-5">
              <ResearchBoard />
            </section>
          )}
        </main>

        <footer className="border-t border-zinc-900 px-4 py-3 text-center text-[11px] text-zinc-600">
          Watchlist saved in browser localStorage · Live quotes (Capital /
          Alpaca / HTX, Yahoo fallback) & estimated absorption · Educational
          use only.
        </footer>
      </div>
    </div>
  );
}
