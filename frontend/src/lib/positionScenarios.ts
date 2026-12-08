/**
 * ICT scenario paths for an open Manual XTB position.
 * Pure helpers — levels come from /api/smc; P/L is vs the real entry.
 * Forecast is snapshotted at entry / re-anchor and evaluated on closed candles.
 */

import type { ManualTrade, SmcCandle, SmcFvg, SmcLiquidityLevel, SmcResponse } from "@/lib/api";

export type StructureLabel = "aliniat cu structura" | "contra structurii" | "structură mixtă";

export type ScenarioId =
  | "continuation"
  | "fvg_retest"
  | "liquidity_sweep"
  | "rejection"
  | "invalidation";

export type ScenarioWaypoint = {
  bars: number;
  price: number;
  label: string;
};

/** Levels used by evaluateChosenScenario — fixed at snapshot time. */
export type ScenarioEvalLevels = {
  t1: number | null;
  supportTop: number | null;
  supportBottom: number | null;
  supportCe: number | null;
  adverseLiq: number | null;
  obstacle: number | null;
  invalidation: number | null;
};

export type PositionScenario = {
  id: ScenarioId;
  title: string;
  color: string;
  available: boolean;
  unavailableReason: string | null;
  /** Path waypoints in bars from anchor (bar 0 = anchor). */
  waypoints: ScenarioWaypoint[];
  targetPrice: number | null;
  targetLabel: string | null;
  pnlPoints: number | null;
  pnlPct: number | null;
  maxAdversePoints: number | null;
  maxAdversePct: number | null;
  invalidation: number | null;
  invalidationLabel: string | null;
  structure: StructureLabel;
  structureScore: number;
  pathSummary: string;
  /** First key level after the anchor on this path (for proximity fallback). */
  firstLevelPrice: number | null;
};

export type PositionTrends = {
  trend15m: "BULLISH" | "BEARISH" | null;
  trend1h: "BULLISH" | "BEARISH" | null;
};

export type ForecastSnapshot = {
  version: 1;
  anchor_time: number;
  anchor_ro: string | null;
  interval: string;
  anchor_price: number;
  atr: number;
  side: "BUY" | "SELL";
  symbol: string;
  levels: ScenarioEvalLevels;
  scenarios: PositionScenario[];
  trend15m: string | null;
  trend1h: string | null;
  exec_trend: string | null;
  /** Last completed forecasts (newest first), capped at 10. */
  history?: ForecastHistoryEntry[];
};

export type ChosenScenario = {
  id: ScenarioId | null;
  confirmed: boolean;
  reason: string;
  at_time: number | null;
  at_ro: string | null;
};

/** Why a forecast horizon ended — triggers the next automatic snapshot. */
export type ForecastEnd = {
  /** "confirmed" = mid-path scenario (FVG / sweep / rejection) locked in. */
  kind: "invalidation" | "target" | "confirmed" | "expired";
  reason: string;
  at_time: number;
  at_ro: string | null;
};

/** Path kept so the followed scenario stays thick on the chart after restart. */
export type ForecastHistoryPath = {
  id: ScenarioId;
  title: string;
  color: string;
  waypoints: ScenarioWaypoint[];
};

/** One completed forecast cycle kept for the status line + chart. */
export type ForecastHistoryEntry = {
  anchor_time: number;
  anchor_ro: string | null;
  anchor_price: number;
  interval: string;
  ended: ForecastEnd;
  chosen_id: ScenarioId | null;
  chosen_reason: string | null;
  chosen_confirmed: boolean;
  /** Waypoints of the scenario price followed — drawn thick after the cycle ends. */
  chosen_path?: ForecastHistoryPath | null;
  /** "auto" when the next forecast started by itself; "manual" on Reancorează. */
  restart: "auto" | "manual";
};

/** Slim path payload for history from the followed scenario, if any. */
export function historyPathFromSnapshot(
  snapshot: ForecastSnapshot,
  chosenId: ScenarioId | null,
): ForecastHistoryPath | null {
  if (!chosenId) return null;
  const sc = snapshot.scenarios.find((s) => s.id === chosenId && s.available);
  if (!sc || sc.waypoints.length < 2) return null;
  return {
    id: sc.id,
    title: sc.title,
    color: sc.color,
    waypoints: sc.waypoints,
  };
}

export const SCENARIO_META: Record<
  ScenarioId,
  { title: string; color: string; short: string }
> = {
  continuation: {
    title: "1. Continuare directă",
    color: "#22c55e",
    short: "Continuare",
  },
  fvg_retest: {
    title: "2. Retragere în FVG",
    color: "#38bdf8",
    short: "FVG retest",
  },
  liquidity_sweep: {
    title: "3. Sweep lichiditate",
    color: "#a78bfa",
    short: "Sweep",
  },
  rejection: {
    title: "4. Respingere",
    color: "#f59e0b",
    short: "Respingere",
  },
  invalidation: {
    title: "5. Invalidare",
    color: "#ef4444",
    short: "Invalidare",
  },
};

/** Tunable thresholds — not calibrated; keep in one place. */
export const EVAL = {
  HORIZON: 24,
  SWEEP_CONFIRM_BARS: 3,
  REJECTION_CONFIRM_BARS: 3,
  REJECTION_CLOSE_ATR: 0.25,
  /** Below this the unconfirmed pick is labelled as a small move. */
  WEAK_MOVE_ATR: 0.5,
} as const;

const INTERVAL_SEC: Record<string, number> = {
  "1m": 60,
  "5m": 300,
  "15m": 900,
  "1h": 3600,
};

export function intervalSeconds(interval: string): number {
  return INTERVAL_SEC[interval] ?? 300;
}

function activeFvgs(data: SmcResponse): SmcFvg[] {
  return data.fvgs.filter((f) => f.status === "OPEN" || f.status === "PARTIAL");
}

function nearestBullBelow(data: SmcResponse, price: number): SmcFvg | null {
  return (
    activeFvgs(data)
      .filter((f) => f.type === "BULLISH" && f.bottom <= price)
      .sort((a, b) => b.top - a.top)[0] ?? null
  );
}

function nearestBearAbove(data: SmcResponse, price: number): SmcFvg | null {
  return (
    activeFvgs(data)
      .filter((f) => f.type === "BEARISH" && f.top >= price)
      .sort((a, b) => a.bottom - b.bottom)[0] ?? null
  );
}

function levelsAbove(levels: SmcLiquidityLevel[], price: number): SmcLiquidityLevel[] {
  return levels.filter((l) => l.price > price).sort((a, b) => a.price - b.price);
}

function levelsBelow(levels: SmcLiquidityLevel[], price: number): SmcLiquidityLevel[] {
  return levels.filter((l) => l.price < price).sort((a, b) => b.price - a.price);
}

function pnlVsEntry(
  side: "BUY" | "SELL",
  entry: number,
  price: number,
): { points: number; pct: number } {
  const points = side === "BUY" ? price - entry : entry - price;
  const pct = entry > 0 ? (points / entry) * 100 : 0;
  return { points, pct };
}

function maxAdverse(
  side: "BUY" | "SELL",
  entry: number,
  prices: number[],
): { points: number; pct: number } | null {
  if (prices.length === 0) return null;
  let worst = 0;
  for (const p of prices) {
    const { points } = pnlVsEntry(side, entry, p);
    if (points < worst) worst = points;
  }
  if (worst >= 0) return { points: 0, pct: 0 };
  return { points: worst, pct: entry > 0 ? (worst / entry) * 100 : 0 };
}

function structureScore(
  side: "BUY" | "SELL",
  execTrend: string,
  trends: PositionTrends,
  latestSweepType: string | null,
): { score: number; label: StructureLabel } {
  let score = 0;
  const wantBull = side === "BUY";
  const dir = (trend: string | null | undefined, w: number) => {
    if (!trend) return;
    score += (trend === "BULLISH") === wantBull ? w : -w;
  };
  dir(trends.trend1h, 2);
  dir(trends.trend15m, 1.5);
  dir(execTrend, 1);
  if (latestSweepType) {
    const bullSweep = latestSweepType === "BULLISH_SWEEP";
    score += bullSweep === wantBull ? 1 : -1;
  }
  const label: StructureLabel =
    score >= 3
      ? "aliniat cu structura"
      : score <= -3
        ? "contra structurii"
        : "structură mixtă";
  return { score, label };
}

function unavailable(
  id: ScenarioId,
  reason: string,
  structure: StructureLabel,
  structureScoreValue: number,
): PositionScenario {
  const meta = SCENARIO_META[id];
  return {
    id,
    title: meta.title,
    color: meta.color,
    available: false,
    unavailableReason: reason,
    waypoints: [],
    targetPrice: null,
    targetLabel: null,
    pnlPoints: null,
    pnlPct: null,
    maxAdversePoints: null,
    maxAdversePct: null,
    invalidation: null,
    invalidationLabel: null,
    structure,
    structureScore: structureScoreValue,
    pathSummary: reason,
    firstLevelPrice: null,
  };
}

function buildAvailable(
  id: ScenarioId,
  side: "BUY" | "SELL",
  entry: number,
  waypoints: ScenarioWaypoint[],
  invalidation: number | null,
  invalidationLabel: string | null,
  structure: StructureLabel,
  structureScoreValue: number,
  pathSummary: string,
  firstLevelPrice: number | null,
): PositionScenario {
  const meta = SCENARIO_META[id];
  const target = waypoints[waypoints.length - 1];
  const { points, pct } = pnlVsEntry(side, entry, target.price);
  const adverse = maxAdverse(
    side,
    entry,
    waypoints.map((w) => w.price),
  );
  return {
    id,
    title: meta.title,
    color: meta.color,
    available: true,
    unavailableReason: null,
    waypoints,
    targetPrice: target.price,
    targetLabel: target.label,
    pnlPoints: points,
    pnlPct: pct,
    maxAdversePoints: adverse?.points ?? null,
    maxAdversePct: adverse?.pct ?? null,
    invalidation,
    invalidationLabel,
    structure,
    structureScore: structureScoreValue,
    pathSummary,
    firstLevelPrice,
  };
}

/**
 * Five ICT paths from the given mark (entry or re-anchor price).
 */
export function buildPositionScenarios(
  data: SmcResponse,
  trade: Pick<ManualTrade, "side" | "entry_price">,
  mark: number,
  trends: PositionTrends,
): PositionScenario[] {
  const side = trade.side;
  const entry = trade.entry_price;
  const atr = Math.max(data.atr, 1e-9);
  const price = Number.isFinite(mark) ? mark : data.current_price;
  const isBuy = side === "BUY";
  const H = EVAL.HORIZON;

  const bsl = levelsAbove(data.liquidity.bsl, price);
  const ssl = levelsBelow(data.liquidity.ssl, price);
  const bullFvg = nearestBullBelow(data, price);
  const bearFvg = nearestBearAbove(data, price);
  const pdh = data.dealing_range.pdh;
  const pdl = data.dealing_range.pdl;

  const latestSweep = data.sweeps.at(-1) ?? null;
  const { score, label } = structureScore(
    side,
    data.structure_trend,
    trends,
    latestSweep?.type ?? null,
  );

  const t1Level = isBuy ? bsl[0] : ssl[0];
  const t2Level = isBuy ? (bsl[1] ?? null) : (ssl[1] ?? null);
  const t2Alt =
    isBuy && pdh != null && pdh > price
      ? pdh
      : !isBuy && pdl != null && pdl < price
        ? pdl
        : null;
  const t2Price = t2Level?.price ?? t2Alt;
  const t2Label = t2Level
    ? `T2 ${t2Level.kind}`
    : t2Alt != null
      ? isBuy
        ? "T2 PDH"
        : "T2 PDL"
      : null;

  const supportFvg = isBuy ? bullFvg : bearFvg;
  const resistanceFvg = isBuy ? bearFvg : bullFvg;
  const firstAdverseLiq = isBuy ? ssl[0] : bsl[0];
  const secondAdverseLiq = isBuy ? ssl[1] : bsl[1];
  const adverseAlt =
    isBuy && pdl != null && pdl < price
      ? pdl
      : !isBuy && pdh != null && pdh > price
        ? pdh
        : null;

  const invalidationPrice = supportFvg
    ? isBuy
      ? supportFvg.bottom
      : supportFvg.top
    : (firstAdverseLiq?.price ?? null);
  const invalidationLabel = supportFvg
    ? isBuy
      ? "sub BISI"
      : "peste SIBI"
    : firstAdverseLiq
      ? isBuy
        ? `sub SSL (${firstAdverseLiq.kind})`
        : `peste BSL (${firstAdverseLiq.kind})`
      : null;

  const out: PositionScenario[] = [];

  // 1. Continuare
  if (!t1Level) {
    out.push(
      unavailable(
        "continuation",
        isBuy ? "Lipsește BSL deasupra prețului" : "Lipsește SSL sub preț",
        label,
        score,
      ),
    );
  } else {
    const wps: ScenarioWaypoint[] = [
      { bars: 0, price, label: "MARK" },
      { bars: 10, price: t1Level.price, label: `T1 ${t1Level.kind}` },
    ];
    if (t2Price != null && t2Label) {
      wps.push({ bars: H, price: t2Price, label: t2Label });
    } else {
      wps[1] = { ...wps[1], bars: H };
    }
    out.push(
      buildAvailable(
        "continuation",
        side,
        entry,
        wps,
        invalidationPrice,
        invalidationLabel,
        label,
        score,
        wps.map((w) => w.label).join(" → "),
        t1Level.price,
      ),
    );
  }

  // 2. FVG retest
  if (!supportFvg) {
    out.push(
      unavailable(
        "fvg_retest",
        isBuy ? "Niciun BISI activ sub preț" : "Niciun SIBI activ peste preț",
        label,
        score,
      ),
    );
  } else if (!t1Level) {
    out.push(
      unavailable(
        "fvg_retest",
        isBuy
          ? "Există BISI, dar lipsește BSL ca țintă"
          : "Există SIBI, dar lipsește SSL ca țintă",
        label,
        score,
      ),
    );
  } else {
    const barsToFvg = Math.max(
      3,
      Math.min(8, Math.round(Math.abs(price - supportFvg.ce) / (0.55 * atr)) + 3),
    );
    const wps: ScenarioWaypoint[] = [
      { bars: 0, price, label: "MARK" },
      {
        bars: barsToFvg,
        price: supportFvg.ce,
        label: isBuy ? "CE BISI" : "CE SIBI",
      },
      { bars: H, price: t1Level.price, label: `T1 ${t1Level.kind}` },
    ];
    out.push(
      buildAvailable(
        "fvg_retest",
        side,
        entry,
        wps,
        isBuy ? supportFvg.bottom : supportFvg.top,
        isBuy ? "sub BISI" : "peste SIBI",
        label,
        score,
        wps.map((w) => w.label).join(" → "),
        supportFvg.ce,
      ),
    );
  }

  // 3. Sweep
  if (!firstAdverseLiq) {
    out.push(
      unavailable(
        "liquidity_sweep",
        isBuy ? "Lipsește SSL de măturat" : "Lipsește BSL de măturat",
        label,
        score,
      ),
    );
  } else if (!t1Level) {
    out.push(
      unavailable(
        "liquidity_sweep",
        "Există nivel de sweep, dar lipsește ținta de continuare",
        label,
        score,
      ),
    );
  } else {
    const sweepPrice = isBuy
      ? firstAdverseLiq.price - 0.5 * atr
      : firstAdverseLiq.price + 0.5 * atr;
    const wps: ScenarioWaypoint[] = [
      { bars: 0, price, label: "MARK" },
      {
        bars: 8,
        price: sweepPrice,
        label: isBuy
          ? `sweep SSL ${firstAdverseLiq.kind}`
          : `sweep BSL ${firstAdverseLiq.kind}`,
      },
      { bars: H, price: t1Level.price, label: `T1 ${t1Level.kind}` },
    ];
    out.push(
      buildAvailable(
        "liquidity_sweep",
        side,
        entry,
        wps,
        sweepPrice,
        "extremul sweep-ului",
        label,
        score,
        wps.map((w) => w.label).join(" → "),
        firstAdverseLiq.price,
      ),
    );
  }

  // 4. Rejection
  const obstaclePrice =
    resistanceFvg?.ce ??
    (isBuy ? bsl[0]?.price : ssl[0]?.price) ??
    null;
  const bounceTarget = supportFvg?.ce ?? firstAdverseLiq?.price ?? null;
  if (obstaclePrice == null) {
    out.push(
      unavailable(
        "rejection",
        isBuy
          ? "Niciun SIBI / BSL deasupra ca obstacol"
          : "Niciun BISI / SSL sub ca obstacol",
        label,
        score,
      ),
    );
  } else if (bounceTarget == null) {
    out.push(
      unavailable(
        "rejection",
        "Există obstacol, dar lipsește nivelul de bounce (FVG / lichiditate)",
        label,
        score,
      ),
    );
  } else {
    const obstLabel = resistanceFvg
      ? isBuy
        ? "CE SIBI"
        : "CE BISI"
      : isBuy
        ? `BSL ${bsl[0]?.kind ?? ""}`
        : `SSL ${ssl[0]?.kind ?? ""}`;
    const bounceLabel = supportFvg
      ? isBuy
        ? "CE BISI"
        : "CE SIBI"
      : isBuy
        ? `SSL ${firstAdverseLiq?.kind ?? ""}`
        : `BSL ${firstAdverseLiq?.kind ?? ""}`;
    const wps: ScenarioWaypoint[] = [
      { bars: 0, price, label: "MARK" },
      { bars: 10, price: obstaclePrice, label: obstLabel.trim() },
      { bars: H, price: bounceTarget, label: bounceLabel.trim() },
    ];
    out.push(
      buildAvailable(
        "rejection",
        side,
        entry,
        wps,
        obstaclePrice,
        "peste obstacol fără respingere",
        label,
        score,
        wps.map((w) => w.label).join(" → "),
        obstaclePrice,
      ),
    );
  }

  // 5. Invalidation
  if (invalidationPrice == null) {
    out.push(
      unavailable(
        "invalidation",
        "Nu există nivel clar de invalidare (FVG sau lichiditate)",
        label,
        score,
      ),
    );
  } else {
    const nextAdverse =
      secondAdverseLiq?.price ??
      adverseAlt ??
      (isBuy ? invalidationPrice - atr : invalidationPrice + atr);
    const nextLabel = secondAdverseLiq
      ? isBuy
        ? `SSL ${secondAdverseLiq.kind}`
        : `BSL ${secondAdverseLiq.kind}`
      : adverseAlt != null
        ? isBuy
          ? "PDL"
          : "PDH"
        : "extensie 1×ATR";
    const wps: ScenarioWaypoint[] = [
      { bars: 0, price, label: "MARK" },
      {
        bars: 10,
        price: invalidationPrice,
        label: invalidationLabel ?? "invalidare",
      },
      { bars: H, price: nextAdverse, label: nextLabel },
    ];
    out.push(
      buildAvailable(
        "invalidation",
        side,
        entry,
        wps,
        invalidationPrice,
        invalidationLabel,
        label,
        score,
        wps.map((w) => w.label).join(" → "),
        invalidationPrice,
      ),
    );
  }

  return out;
}

/** Build eval levels from the same SMC snapshot used for scenarios. */
export function buildEvalLevels(
  data: SmcResponse,
  side: "BUY" | "SELL",
  mark: number,
): ScenarioEvalLevels {
  const isBuy = side === "BUY";
  const price = Number.isFinite(mark) ? mark : data.current_price;
  const bsl = levelsAbove(data.liquidity.bsl, price);
  const ssl = levelsBelow(data.liquidity.ssl, price);
  const bullFvg = nearestBullBelow(data, price);
  const bearFvg = nearestBearAbove(data, price);
  const supportFvg = isBuy ? bullFvg : bearFvg;
  const resistanceFvg = isBuy ? bearFvg : bullFvg;
  const firstAdverseLiq = isBuy ? ssl[0] : bsl[0];
  const t1 = isBuy ? bsl[0]?.price ?? null : ssl[0]?.price ?? null;
  const obstacle =
    resistanceFvg?.ce ?? (isBuy ? bsl[0]?.price : ssl[0]?.price) ?? null;
  const invalidation = supportFvg
    ? isBuy
      ? supportFvg.bottom
      : supportFvg.top
    : (firstAdverseLiq?.price ?? null);

  return {
    t1,
    supportTop: supportFvg?.top ?? null,
    supportBottom: supportFvg?.bottom ?? null,
    supportCe: supportFvg?.ce ?? null,
    adverseLiq: firstAdverseLiq?.price ?? null,
    obstacle,
    invalidation,
  };
}

export function buildForecastSnapshot(
  data: SmcResponse,
  trade: ManualTrade,
  mark: number,
  trends: PositionTrends,
  opts?: { anchorTime?: number; anchorRo?: string | null },
): ForecastSnapshot {
  const price = Number.isFinite(mark) ? mark : data.current_price;
  const scenarios = buildPositionScenarios(data, trade, price, trends);
  const levels = buildEvalLevels(data, trade.side, price);
  const lastCandle = data.candles.at(-1);
  return {
    version: 1,
    anchor_time: opts?.anchorTime ?? lastCandle?.time ?? data.candles[0]?.time ?? 0,
    anchor_ro: opts?.anchorRo ?? lastCandle?.ro_time ?? trade.entry_ro,
    interval: data.interval,
    anchor_price: price,
    atr: Math.max(data.atr, 1e-9),
    side: trade.side,
    symbol: trade.symbol,
    levels,
    scenarios,
    trend15m: trends.trend15m,
    trend1h: trends.trend1h,
    exec_trend: data.structure_trend,
  };
}

type CandleLike = {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  ro_time?: string;
};

/** Candle spacing in seconds: the smallest gap, so session breaks are ignored. */
function candleStepSec(candles: CandleLike[]): number | null {
  let step: number | null = null;
  for (let i = 1; i < candles.length; i++) {
    const d = candles[i].time - candles[i - 1].time;
    if (d > 0 && (step == null || d < step)) step = d;
  }
  return step;
}

/**
 * Closed candles that count for evaluation after the forecast anchor.
 * Drops the forming last bar. When the entry lands mid-candle, that candle
 * is included once it has closed, but only for the move from the anchor
 * price to its close (real high/low may predate the entry).
 */
export function closedAfterAnchor(
  snapshot: Pick<ForecastSnapshot, "anchor_time" | "anchor_price">,
  candles: CandleLike[],
): CandleLike[] {
  const closed =
    candles.length > 1 ? candles.slice(0, -1) : candles.length === 1 ? [] : [];
  const after = closed.filter((c) => c.time >= snapshot.anchor_time);

  const stepSec = candleStepSec(candles);
  if (stepSec != null) {
    let entryCandle: CandleLike | null = null;
    for (const c of closed) {
      if (c.time < snapshot.anchor_time) entryCandle = c;
      else break;
    }
    if (entryCandle && snapshot.anchor_time < entryCandle.time + stepSec) {
      after.unshift({
        ...entryCandle,
        open: snapshot.anchor_price,
        high: Math.max(snapshot.anchor_price, entryCandle.close),
        low: Math.min(snapshot.anchor_price, entryCandle.close),
      });
    }
  }
  return after;
}

/**
 * First candle that ends the forecast horizon so the next one can start:
 * invalidation close, T1 touch, a mid-path confirmation (FVG / sweep /
 * rejection), or EVAL.HORIZON closed bars. Invalidation wins over T1 over
 * mid-path confirms on the same bar.
 */
export function forecastEnd(
  snapshot: ForecastSnapshot,
  candles: CandleLike[],
): ForecastEnd | null {
  const isBuy = snapshot.side === "BUY";
  const levels = snapshot.levels;
  const atr = Math.max(snapshot.atr, 1e-9);
  const avail = new Set(
    snapshot.scenarios.filter((s) => s.available).map((s) => s.id),
  );
  const after = closedAfterAnchor(snapshot, candles);

  let pendingSweep: { idx: number; level: number } | null = null;
  let pendingReject: { idx: number; level: number } | null = null;

  for (let i = 0; i < after.length; i++) {
    const c = after[i];
    const ro = c.ro_time ?? null;

    if (
      avail.has("invalidation") &&
      levels.invalidation != null &&
      (isBuy ? c.close < levels.invalidation : c.close > levels.invalidation)
    ) {
      return {
        kind: "invalidation",
        reason: isBuy
          ? "închidere sub invalidare"
          : "închidere peste invalidare",
        at_time: c.time,
        at_ro: ro,
      };
    }

    if (
      avail.has("continuation") &&
      levels.t1 != null &&
      (isBuy ? c.high >= levels.t1 : c.low <= levels.t1)
    ) {
      return {
        kind: "target",
        reason: isBuy ? "maximul a atins T1" : "minimul a atins T1",
        at_time: c.time,
        at_ro: ro,
      };
    }

    // Mid-path confirms also end the cycle so a fresh path can start.
    if (
      avail.has("fvg_retest") &&
      levels.supportTop != null &&
      levels.supportBottom != null
    ) {
      const entered = isBuy
        ? c.low <= levels.supportTop && c.low >= levels.supportBottom - 1e-12
        : c.high >= levels.supportBottom && c.high <= levels.supportTop + 1e-12;
      const held = isBuy
        ? c.close >= levels.supportBottom
        : c.close <= levels.supportTop;
      if (entered && held) {
        return {
          kind: "confirmed",
          reason: isBuy ? "a intrat în BISI" : "a intrat în SIBI",
          at_time: c.time,
          at_ro: ro,
        };
      }
    }

    if (avail.has("liquidity_sweep") && levels.adverseLiq != null) {
      const pierced = isBuy
        ? c.low < levels.adverseLiq
        : c.high > levels.adverseLiq;
      const reclaimed = isBuy
        ? c.close > levels.adverseLiq
        : c.close < levels.adverseLiq;
      if (pierced && reclaimed) {
        return {
          kind: "confirmed",
          reason: isBuy ? "sweep SSL + reclaim" : "sweep BSL + reclaim",
          at_time: c.time,
          at_ro: ro,
        };
      }
      if (pierced && !reclaimed) {
        pendingSweep = { idx: i, level: levels.adverseLiq };
      } else if (pendingSweep && i - pendingSweep.idx <= EVAL.SWEEP_CONFIRM_BARS) {
        const ok = isBuy
          ? c.close > pendingSweep.level
          : c.close < pendingSweep.level;
        if (ok) {
          return {
            kind: "confirmed",
            reason: isBuy ? "sweep SSL + reclaim" : "sweep BSL + reclaim",
            at_time: c.time,
            at_ro: ro,
          };
        }
      } else if (pendingSweep && i - pendingSweep.idx > EVAL.SWEEP_CONFIRM_BARS) {
        pendingSweep = null;
      }
    }

    if (avail.has("rejection") && levels.obstacle != null) {
      const touched = isBuy
        ? c.high >= levels.obstacle
        : c.low <= levels.obstacle;
      const closedAway = isBuy
        ? c.close <= levels.obstacle - EVAL.REJECTION_CLOSE_ATR * atr
        : c.close >= levels.obstacle + EVAL.REJECTION_CLOSE_ATR * atr;
      if (touched && closedAway) {
        return {
          kind: "confirmed",
          reason: "respingere la obstacol",
          at_time: c.time,
          at_ro: ro,
        };
      }
      if (touched && !closedAway) {
        pendingReject = { idx: i, level: levels.obstacle };
      } else if (
        pendingReject &&
        i - pendingReject.idx <= EVAL.REJECTION_CONFIRM_BARS
      ) {
        const ok = isBuy
          ? c.close <= pendingReject.level - EVAL.REJECTION_CLOSE_ATR * atr
          : c.close >= pendingReject.level + EVAL.REJECTION_CLOSE_ATR * atr;
        if (ok) {
          return {
            kind: "confirmed",
            reason: "respingere la obstacol",
            at_time: c.time,
            at_ro: ro,
          };
        }
      } else if (
        pendingReject &&
        i - pendingReject.idx > EVAL.REJECTION_CONFIRM_BARS
      ) {
        pendingReject = null;
      }
    }
  }

  if (after.length >= EVAL.HORIZON) {
    const last = after[EVAL.HORIZON - 1];
    return {
      kind: "expired",
      reason: `${EVAL.HORIZON} lumânări fără confirmare, invalidare sau T1`,
      at_time: last.time,
      at_ro: last.ro_time ?? null,
    };
  }
  return null;
}

/** Cap stored completed cycles so the JSON stays small. */
export const FORECAST_HISTORY_CAP = 10;

/**
 * Append a completed cycle to the front of history (newest first).
 */
export function prependForecastHistory(
  previous: ForecastHistoryEntry[] | undefined,
  entry: ForecastHistoryEntry,
): ForecastHistoryEntry[] {
  return [entry, ...(previous ?? [])].slice(0, FORECAST_HISTORY_CAP);
}

/**
 * True when a later close gives back the confirmation level of `id`.
 * BUY/SELL mirrored: close back through T1, FVG far edge, sweep reclaim,
 * rejection obstacle, or invalidation level.
 */
function confirmationBroken(
  id: ScenarioId,
  close: number,
  isBuy: boolean,
  levels: ScenarioEvalLevels,
): boolean {
  switch (id) {
    case "continuation":
      if (levels.t1 == null) return false;
      return isBuy ? close < levels.t1 : close > levels.t1;
    case "fvg_retest":
      if (levels.supportTop == null || levels.supportBottom == null) return false;
      return isBuy
        ? close < levels.supportBottom
        : close > levels.supportTop;
    case "liquidity_sweep":
      if (levels.adverseLiq == null) return false;
      return isBuy ? close < levels.adverseLiq : close > levels.adverseLiq;
    case "rejection":
      if (levels.obstacle == null) return false;
      return isBuy ? close > levels.obstacle : close < levels.obstacle;
    case "invalidation":
      if (levels.invalidation == null) return false;
      return isBuy ? close > levels.invalidation : close < levels.invalidation;
    default:
      return false;
  }
}

/**
 * Pick which scenario price has followed since the forecast anchor.
 * Uses closed candles only (drops the last / forming bar). Once one candle
 * has closed after the entry a scenario is always picked: a confirmed event
 * if there is one, otherwise the direction of the last close (unconfirmed).
 * A confirmed pick is cleared when a later candle closes back through its
 * confirmation level, so the chart can follow a newer path.
 */
export function evaluateChosenScenario(
  snapshot: ForecastSnapshot,
  candles: CandleLike[],
): ChosenScenario {
  const side = snapshot.side;
  const isBuy = side === "BUY";
  const levels = snapshot.levels;
  const atr = Math.max(snapshot.atr, 1e-9);
  const avail = new Set(
    snapshot.scenarios.filter((s) => s.available).map((s) => s.id),
  );

  const after = closedAfterAnchor(snapshot, candles);

  type Ev = {
    id: ScenarioId;
    confirmed: boolean;
    reason: string;
    at_time: number;
    at_ro: string | null;
  };
  const state: { last: Ev | null } = { last: null };
  const record = (ev: Ev) => {
    state.last = ev;
  };

  // Sweep / rejection may confirm a few bars later.
  let pendingSweep: { idx: number; level: number } | null = null;
  let pendingReject: { idx: number; level: number } | null = null;

  for (let i = 0; i < after.length; i++) {
    const c = after[i];
    const ro = c.ro_time ?? null;

    // An old confirmation dies when price closes back through its level.
    if (
      state.last?.confirmed &&
      confirmationBroken(state.last.id, c.close, isBuy, levels)
    ) {
      state.last = null;
    }

    // Invalidate first (strongest structural break).
    if (
      avail.has("invalidation") &&
      levels.invalidation != null &&
      (isBuy ? c.close < levels.invalidation : c.close > levels.invalidation)
    ) {
      record({
        id: "invalidation",
        confirmed: true,
        reason: isBuy
          ? "închidere sub invalidare"
          : "închidere peste invalidare",
        at_time: c.time,
        at_ro: ro,
      });
      pendingSweep = null;
      pendingReject = null;
      continue;
    }

    // Continuation: extreme reaches T1.
    if (
      avail.has("continuation") &&
      levels.t1 != null &&
      (isBuy ? c.high >= levels.t1 : c.low <= levels.t1)
    ) {
      record({
        id: "continuation",
        confirmed: true,
        reason: isBuy ? "maximul a atins T1" : "minimul a atins T1",
        at_time: c.time,
        at_ro: ro,
      });
    }

    // FVG retest: enters support zone, closes still on the right side of the far edge.
    if (
      avail.has("fvg_retest") &&
      levels.supportTop != null &&
      levels.supportBottom != null
    ) {
      const entered = isBuy
        ? c.low <= levels.supportTop && c.low >= levels.supportBottom - 1e-12
        : c.high >= levels.supportBottom && c.high <= levels.supportTop + 1e-12;
      const held = isBuy
        ? c.close >= levels.supportBottom
        : c.close <= levels.supportTop;
      if (entered && held) {
        record({
          id: "fvg_retest",
          confirmed: true,
          reason: isBuy ? "a intrat în BISI" : "a intrat în SIBI",
          at_time: c.time,
          at_ro: ro,
        });
      }
    }

    // Sweep: pierce adverse liquidity, then reclaim within N bars.
    if (avail.has("liquidity_sweep") && levels.adverseLiq != null) {
      const pierced = isBuy
        ? c.low < levels.adverseLiq
        : c.high > levels.adverseLiq;
      const reclaimed = isBuy
        ? c.close > levels.adverseLiq
        : c.close < levels.adverseLiq;
      if (pierced && reclaimed) {
        record({
          id: "liquidity_sweep",
          confirmed: true,
          reason: isBuy
            ? "sweep SSL + reclaim"
            : "sweep BSL + reclaim",
          at_time: c.time,
          at_ro: ro,
        });
        pendingSweep = null;
      } else if (pierced && !reclaimed) {
        pendingSweep = { idx: i, level: levels.adverseLiq };
      } else if (pendingSweep && i - pendingSweep.idx <= EVAL.SWEEP_CONFIRM_BARS) {
        const ok = isBuy
          ? c.close > pendingSweep.level
          : c.close < pendingSweep.level;
        if (ok) {
          record({
            id: "liquidity_sweep",
            confirmed: true,
            reason: isBuy
              ? "sweep SSL + reclaim"
              : "sweep BSL + reclaim",
            at_time: c.time,
            at_ro: ro,
          });
          pendingSweep = null;
        }
      } else if (pendingSweep && i - pendingSweep.idx > EVAL.SWEEP_CONFIRM_BARS) {
        pendingSweep = null;
      }
    }

    // Rejection: touch obstacle, then close back by ≥ 0.25×ATR.
    if (avail.has("rejection") && levels.obstacle != null) {
      const touched = isBuy
        ? c.high >= levels.obstacle
        : c.low <= levels.obstacle;
      const closedAway = isBuy
        ? c.close <= levels.obstacle - EVAL.REJECTION_CLOSE_ATR * atr
        : c.close >= levels.obstacle + EVAL.REJECTION_CLOSE_ATR * atr;
      if (touched && closedAway) {
        record({
          id: "rejection",
          confirmed: true,
          reason: "respingere la obstacol",
          at_time: c.time,
          at_ro: ro,
        });
        pendingReject = null;
      } else if (touched && !closedAway) {
        pendingReject = { idx: i, level: levels.obstacle };
      } else if (
        pendingReject &&
        i - pendingReject.idx <= EVAL.REJECTION_CONFIRM_BARS
      ) {
        const ok = isBuy
          ? c.close <= pendingReject.level - EVAL.REJECTION_CLOSE_ATR * atr
          : c.close >= pendingReject.level + EVAL.REJECTION_CLOSE_ATR * atr;
        if (ok) {
          record({
            id: "rejection",
            confirmed: true,
            reason: "respingere la obstacol",
            at_time: c.time,
            at_ro: ro,
          });
          pendingReject = null;
        }
      } else if (
        pendingReject &&
        i - pendingReject.idx > EVAL.REJECTION_CONFIRM_BARS
      ) {
        pendingReject = null;
      }
    }
  }

  if (state.last) {
    return {
      id: state.last.id,
      confirmed: state.last.confirmed,
      reason: state.last.reason,
      at_time: state.last.at_time,
      at_ro: state.last.at_ro,
    };
  }

  // Directional fallback from last closed close vs anchor.
  if (after.length === 0) {
    return {
      id: null,
      confirmed: false,
      reason: "nedecis — încă nicio lumânare închisă după ancoră",
      at_time: null,
      at_ro: null,
    };
  }
  const lastC = after[after.length - 1];
  const at = { at_time: lastC.time, at_ro: lastC.ro_time ?? null };
  const anchorPrice = snapshot.anchor_price;
  const delta = lastC.close - anchorPrice;
  if (delta === 0) {
    return {
      id: null,
      confirmed: false,
      reason: "nedecis — prețul e exact la nivelul ancorei",
      ...at,
    };
  }

  // No dead zone: any move picks a direction. A small one is only labelled.
  const weak = Math.abs(delta) < EVAL.WEAK_MOVE_ATR * atr;
  const suffix = weak ? ", mișcare mică (sub 0,5×ATR)" : "";
  const favorable = isBuy ? delta > 0 : delta < 0;
  const reason = `${favorable ? "direcție favorabilă" : "direcție adversă"}, neconfirmat${suffix}`;
  const pick = (id: ScenarioId): ChosenScenario => ({
    id,
    confirmed: false,
    reason,
    ...at,
  });

  const distance = (s: PositionScenario) =>
    Math.abs((s.firstLevelPrice as number) - anchorPrice);
  const withLevel = snapshot.scenarios.filter(
    (s) => s.available && s.firstLevelPrice != null,
  );
  // Scenarios whose first level lies where price is heading, nearest first.
  const up = delta > 0;
  const ahead = withLevel
    .filter((s) =>
      up
        ? (s.firstLevelPrice as number) > anchorPrice
        : (s.firstLevelPrice as number) < anchorPrice,
    )
    .sort((a, b) => distance(a) - distance(b));

  if (favorable) {
    if (avail.has("continuation")) return pick("continuation");
    if (ahead[0]) return pick(ahead[0].id);
    if (avail.has("rejection")) return pick("rejection");
  } else {
    if (ahead[0]) return pick(ahead[0].id);
    // No level on that side (price entered inside a zone): nearest adverse path.
    const adverse = withLevel
      .filter(
        (s) =>
          s.id === "fvg_retest" ||
          s.id === "liquidity_sweep" ||
          s.id === "invalidation",
      )
      .sort((a, b) => distance(a) - distance(b));
    if (adverse[0]) return pick(adverse[0].id);
  }

  return {
    id: null,
    confirmed: false,
    reason: "nedecis — niciun scenariu disponibil pe direcția prețului",
    ...at,
  };
}

/**
 * Place scenario waypoints on real candles after the anchor, then extend
 * into the future only past the last visible bar (avoids weekend gaps).
 */
export function interpolateScenarioPath(
  lastTime: number,
  stepSec: number,
  waypoints: ScenarioWaypoint[],
  opts?: {
    anchorTime?: number;
    candleTimes?: number[];
  },
): Array<{ time: number; value: number }> {
  if (waypoints.length === 0) return [];
  if (waypoints.length === 1) {
    const t0 = opts?.anchorTime ?? lastTime;
    return [{ time: t0, value: waypoints[0].price }];
  }

  const anchor = opts?.anchorTime ?? lastTime;
  const times = [...(opts?.candleTimes ?? [])].sort((a, b) => a - b);
  // Start on the candle that contains the anchor (latest candle at or before
  // it). With the market closed, or candles lagging the quote, the anchor is
  // later than the last candle and the path must start on that last candle;
  // otherwise the extended points would run backwards in time.
  let startIdx = -1;
  for (let i = 0; i < times.length; i++) {
    if (times[i] <= anchor) startIdx = i;
    else break;
  }
  const after = startIdx >= 0 ? times.slice(startIdx) : times;

  // Map each waypoint.bars → a real candle time when possible.
  const wpTimes: number[] = waypoints.map((w) => {
    if (w.bars <= 0) return after[0] ?? anchor;
    if (after.length > w.bars) return after[w.bars];
    // Beyond visible history: extend from last bar with stepSec.
    const base =
      after.length > 0 ? after[after.length - 1] : Math.max(lastTime, anchor);
    const overshoot = w.bars - Math.max(0, after.length - 1);
    return base + overshoot * stepSec;
  });

  const path: Array<{ time: number; value: number }> = [];
  for (let i = 0; i < waypoints.length - 1; i++) {
    const a = waypoints[i];
    const b = waypoints[i + 1];
    const tA = wpTimes[i];
    const tB = wpTimes[i + 1];
    const spanBars = Math.max(1, b.bars - a.bars);
    // Interpolate in bar-space, but assign times linearly between tA and tB.
    for (let s = i === 0 ? 0 : 1; s <= spanBars; s++) {
      const k = s / spanBars;
      const ease = 0.5 - 0.5 * Math.cos(Math.PI * k);
      path.push({
        time: Math.round(tA + (tB - tA) * k),
        value: a.price + (b.price - a.price) * ease,
      });
    }
  }
  // lightweight-charts requires strictly ascending times: merge equal times
  // and drop anything that would step backwards.
  const dedup: Array<{ time: number; value: number }> = [];
  for (const p of path) {
    const prev = dedup[dedup.length - 1];
    if (prev && prev.time === p.time) {
      prev.value = p.value;
    } else if (!prev || p.time > prev.time) {
      dedup.push({ ...p });
    }
  }
  return dedup;
}

/** Scale waypoint bar counts when viewing a different interval than the snapshot. */
export function scaleWaypoints(
  waypoints: ScenarioWaypoint[],
  fromInterval: string,
  toInterval: string,
): ScenarioWaypoint[] | null {
  const fromSec = intervalSeconds(fromInterval);
  const toSec = intervalSeconds(toInterval);
  if (fromSec === toSec) return waypoints;
  const ratio = fromSec / toSec;
  const scaled = waypoints.map((w) => ({
    ...w,
    bars: Math.max(0, Math.round(w.bars * ratio)),
  }));
  const maxBars = Math.max(...scaled.map((w) => w.bars));
  if (maxBars < 3) return null;
  return scaled;
}

export type { SmcCandle };
