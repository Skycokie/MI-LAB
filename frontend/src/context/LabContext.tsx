"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { fetchJson, type BasisHealthResponse, type BasisItem } from "@/lib/api";

export type LabTab =
  | "watch"
  | "crypto"
  | "indices"
  | "forex"
  | "signals"
  | "scanner"
  | "alerts"
  | "manual"
  | "basis"
  | "smc"
  | "gex"
  | "vp"
  | "fp"
  | "forecast"
  | "sentiment"
  | "research";
export type OpenTarget =
  | "gex"
  | "vp"
  | "fp"
  | "smc"
  | "forecast"
  | "manual"
  | "sentiment"
  | "basis";

type LabContextValue = {
  activeSymbol: string;
  setActiveSymbol: (symbol: string) => void;
  tab: LabTab;
  setTab: (tab: LabTab) => void;
  refreshKey: number;
  bumpRefresh: () => void;
  openSymbol: (symbol: string, target: OpenTarget) => void;
  basisHealth: BasisHealthResponse | null;
  basisAttentionFor: (symbol: string) => BasisItem | null;
  refreshBasisHealth: () => void;
};

const LabContext = createContext<LabContextValue | null>(null);

const LAB_TABS: LabTab[] = [
  "watch",
  "crypto",
  "indices",
  "forex",
  "signals",
  "scanner",
  "alerts",
  "manual",
  "basis",
  "smc",
  "gex",
  "vp",
  "fp",
  "forecast",
  "sentiment",
  "research",
];

function tabFromSearch(search: string): LabTab | null {
  const qTab = new URLSearchParams(search).get("tab")?.trim().toLowerCase();
  if (qTab && (LAB_TABS as string[]).includes(qTab)) return qTab as LabTab;
  return null;
}

export function LabProvider({ children }: { children: ReactNode }) {
  const [activeSymbol, setActiveSymbolState] = useState("US100");
  const [tab, setTabState] = useState<LabTab>("watch");
  const [refreshKey, setRefreshKey] = useState(0);
  const [basisHealth, setBasisHealth] = useState<BasisHealthResponse | null>(
    null,
  );

  const setTab = useCallback((next: LabTab) => {
    setTabState(next);
    if (typeof window === "undefined") return;
    const url = new URL(window.location.href);
    if (next === "watch") url.searchParams.delete("tab");
    else url.searchParams.set("tab", next);
    window.history.replaceState(null, "", url.toString());
  }, []);

  // Read deep-link once after mount (SSR stays on defaults to avoid hydration drift).
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const qSym = params.get("symbol")?.trim().toUpperCase();
    const qTab = tabFromSearch(window.location.search);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- URL bootstrap
    if (qSym) setActiveSymbolState(qSym);
    if (qTab) setTabState(qTab);
  }, []);

  const refreshBasisHealth = useCallback(() => {
    fetchJson<BasisHealthResponse>("/api/basis/health?live=true")
      .then(setBasisHealth)
      .catch(() => null);
  }, []);

  useEffect(() => {
    refreshBasisHealth();
    const id = setInterval(refreshBasisHealth, 10 * 60 * 1000);
    return () => clearInterval(id);
  }, [refreshBasisHealth, refreshKey]);

  const basisAttentionFor = useCallback(
    (symbol: string) => {
      const want = symbol.trim().toUpperCase();
      if (!want || !basisHealth?.needs_attention?.length) return null;
      return (
        basisHealth.needs_attention.find(
          (r) =>
            (r.label || "").toUpperCase() === want ||
            (r.yahoo_symbol || "").toUpperCase() === want,
        ) ?? null
      );
    },
    [basisHealth],
  );

  const setActiveSymbol = useCallback((symbol: string) => {
    const next = symbol.trim().toUpperCase();
    if (next) setActiveSymbolState(next);
  }, []);

  const bumpRefresh = useCallback(() => {
    setRefreshKey((k) => k + 1);
  }, []);

  const openSymbol = useCallback(
    (symbol: string, target: OpenTarget) => {
      const next = symbol.trim().toUpperCase();
      if (!next) return;
      setActiveSymbolState(next);
      setTab(target);
    },
    [setTab],
  );

  const value = useMemo(
    () => ({
      activeSymbol,
      setActiveSymbol,
      tab,
      setTab,
      refreshKey,
      bumpRefresh,
      openSymbol,
      basisHealth,
      basisAttentionFor,
      refreshBasisHealth,
    }),
    [
      activeSymbol,
      setActiveSymbol,
      tab,
      setTab,
      refreshKey,
      bumpRefresh,
      openSymbol,
      basisHealth,
      basisAttentionFor,
      refreshBasisHealth,
    ],
  );

  return <LabContext.Provider value={value}>{children}</LabContext.Provider>;
}

export function useLab(): LabContextValue {
  const ctx = useContext(LabContext);
  if (!ctx) {
    throw new Error("useLab must be used within LabProvider");
  }
  return ctx;
}
