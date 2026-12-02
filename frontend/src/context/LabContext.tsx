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

export type LabTab =
  | "watch"
  | "crypto"
  | "indices"
  | "forex"
  | "signals"
  | "scanner"
  | "alerts"
  | "news"
  | "basis"
  | "smc"
  | "gex"
  | "cot"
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
  | "news"
  | "sentiment";

type LabContextValue = {
  activeSymbol: string;
  setActiveSymbol: (symbol: string) => void;
  tab: LabTab;
  setTab: (tab: LabTab) => void;
  refreshKey: number;
  bumpRefresh: () => void;
  openSymbol: (symbol: string, target: OpenTarget) => void;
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
  "news",
  "basis",
  "smc",
  "gex",
  "cot",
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
    }),
    [
      activeSymbol,
      setActiveSymbol,
      tab,
      setTab,
      refreshKey,
      bumpRefresh,
      openSymbol,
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
