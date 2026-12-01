"use client";

import { Pause, Play } from "lucide-react";
import { fmtSyncTime } from "@/lib/useLiveSync";

/**
 * Small "● LIVE · sincronizat HH:MM:SS" indicator with a pause/resume
 * button, matching the live panels (SMC / Sweep). `syncing` shows a
 * subtle pulse while a background refetch is in flight.
 */
export default function LiveSyncBadge({
  live,
  onToggle,
  lastSyncAt,
  syncing = false,
  intervalSec,
}: {
  live: boolean;
  onToggle: () => void;
  lastSyncAt: Date | null;
  syncing?: boolean;
  intervalSec: number;
}) {
  return (
    <span className="inline-flex items-center gap-2 text-[11px]">
      <span
        className={
          live
            ? "inline-flex items-center gap-1.5 font-medium text-emerald-400"
            : "inline-flex items-center gap-1.5 font-medium text-zinc-500"
        }
      >
        <span
          className={`inline-block h-1.5 w-1.5 rounded-full ${
            live
              ? `bg-emerald-400 ${syncing ? "animate-ping" : "animate-pulse"}`
              : "bg-zinc-600"
          }`}
        />
        {live ? "LIVE" : "LIVE oprit"}
      </span>
      <span className="text-zinc-500">
        {live
          ? `sincronizare la ${intervalSec}s · ${fmtSyncTime(lastSyncAt)}`
          : `ultima sincronizare ${fmtSyncTime(lastSyncAt)}`}
      </span>
      <button
        type="button"
        onClick={onToggle}
        aria-label={live ? "Oprește sincronizarea live" : "Pornește sincronizarea live"}
        title={live ? "Oprește sincronizarea live" : "Pornește sincronizarea live"}
        className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-900/60 px-1.5 py-0.5 text-zinc-400 transition hover:border-zinc-500 hover:text-zinc-200"
      >
        {live ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3" />}
        {live ? "Pauză" : "Pornește"}
      </button>
    </span>
  );
}
