"use client";

import { useCallback, useEffect, useState } from "react";

/**
 * Live-sync ticker shared by the data boards (Volume Profile, Footprint,
 * Forecast). `autoKey` increments every `intervalMs` while sync is on and
 * the browser tab is visible; boards include it in their fetch effect so
 * fresh data lands without the global Refresh button. Pausing (or hiding
 * the tab) stops the ticks; coming back to the tab ticks once immediately
 * so the board does not sit stale for a whole interval.
 */
export type LiveSync = {
  /** Incrementing tick; add to a board's request key to refetch. */
  autoKey: number;
  live: boolean;
  toggleLive: () => void;
  /** Last successful load reported via `markSynced` (null before the first). */
  lastSyncAt: Date | null;
  markSynced: () => void;
};

export function useLiveSync(intervalMs: number, defaultLive = true): LiveSync {
  const [autoKey, setAutoKey] = useState(0);
  const [live, setLive] = useState(defaultLive);
  const [lastSyncAt, setLastSyncAt] = useState<Date | null>(null);

  const tick = useCallback(() => {
    if (live) setAutoKey((k) => k + 1);
  }, [live]);

  useEffect(() => {
    if (!live) return;
    const id = setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      setAutoKey((k) => k + 1);
    }, intervalMs);
    return () => clearInterval(id);
  }, [live, intervalMs]);

  // Returning to a hidden tab: sync once right away instead of waiting
  // out the rest of the interval.
  useEffect(() => {
    const onVisibility = () => {
      if (!document.hidden) tick();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, [tick]);

  const toggleLive = useCallback(() => setLive((v) => !v), []);
  const markSynced = useCallback(() => setLastSyncAt(new Date()), []);

  return { autoKey, live, toggleLive, lastSyncAt, markSynced };
}

/** "14:32:05" in local time, for the LIVE badge. */
export function fmtSyncTime(d: Date | null): string {
  if (!d) return "—";
  return d.toLocaleTimeString("ro-RO", { hour12: false });
}
