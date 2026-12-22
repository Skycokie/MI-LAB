// Prefer same-origin `/api` (Next rewrite → Railway). Fallback: direct Railway URL.
const API_URL = (
  process.env.NEXT_PUBLIC_API_URL ||
  "https://backend-production-35920.up.railway.app"
).replace(/\/$/, "");

export function apiUrl(path: string): string {
  // When calling from the browser, use same-origin proxy path to avoid CORS.
  // Server components / SSR can use absolute BACKEND via rewrite destination.
  if (typeof window !== "undefined") {
    return path.startsWith("/") ? path : `/${path}`;
  }
  return `${API_URL}${path.startsWith("/") ? path : `/${path}`}`;
}

/** Appends `refresh=true` (server cache bypass) once the user hit Refresh. */
export function withRefresh(path: string, refreshKey: number): string {
  if (refreshKey <= 0) return path;
  return `${path}${path.includes("?") ? "&" : "?"}refresh=true`;
}

export async function fetchJson<T>(path: string): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    const res = await fetch(apiUrl(path), { cache: "no-store" });
    if (res.ok) return res.json() as Promise<T>;

    let detail = res.statusText;
    let fromApi = false;
    try {
      const body = await res.json();
      detail = body.detail ?? JSON.stringify(body);
      fromApi = true;
    } catch {
      /* not JSON: the proxy answered, not the API */
    }
    // A 5xx without a JSON body means the proxy hop failed (typically the API
    // closed an idle keep-alive socket just as the proxy reused it: ECONNRESET,
    // shown as a bare "Internal Server Error"). GETs are idempotent, so retry
    // once on a fresh connection before surfacing it.
    if (!fromApi && res.status >= 500 && attempt === 0) {
      await new Promise((resolve) => setTimeout(resolve, 300));
      continue;
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
}

export type GexLevel = {
  strike: number;
  gex_call: number;
  gex_put: number;
  total_gex: number;
};

export type GexUnavailable = {
  available: false;
  reason: "EUROPEAN_NO_US_OPTIONS" | "NO_OPTIONS_CHAIN" | string;
  ticker: string;
  yahoo_symbol: string;
  proxy_note?: string | null;
  message: string;
  suggested_tabs: Array<"vp" | "fp" | string>;
};

export type GexAvailable = {
  available?: true;
  ticker: string;
  yahoo_symbol?: string;
  proxy_note?: string | null;
  spot_price: number;
  expiration: string;
  expirations: string[];
  net_gex: number;
  gamma_flip: number | null;
  call_wall: number | null;
  put_wall: number | null;
  interest_source?: "open_interest" | "volume_fallback";
  levels: GexLevel[];
};

export type GexResponse = GexUnavailable | GexAvailable;

export function isGexUnavailable(data: GexResponse): data is GexUnavailable {
  return data.available === false;
}

export type CotWeek = {
  report_date: string;
  non_commercials_long: number;
  non_commercials_short: number;
  non_commercials_net: number;
  commercials_long: number;
  commercials_short: number;
  commercials_net: number;
  retail_long: number;
  retail_short: number;
  retail_net: number;
  open_interest: number;
};

export type CotResponse = {
  currency: string;
  market: string;
  market_code: string;
  market_name: string;
  report_date: string;
  weeks: number;
  commercials_net: number;
  non_commercials_net: number;
  retail_net: number;
  weekly_change: {
    commercials_net: number;
    non_commercials_net: number;
    retail_net: number;
  };
  sentiment: string;
  history: CotWeek[];
  source: string;
};

export type VolumeProfileLevel = {
  price: number;
  volume: number;
  is_poc: boolean;
  in_value_area: boolean;
};

export type Candle = {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  session: string;
};

export type VwapSignalType =
  | "VWAP_BREAKOUT_UP"
  | "VWAP_BREAKOUT_DOWN"
  | "VWAP_PULLBACK_LONG"
  | "VWAP_PULLBACK_SHORT"
  | string;

export type VwapSignal = {
  time: number;
  price: number;
  type: VwapSignalType;
};

export type VwapPoint = {
  time: number;
  vwap: number;
};

export type VolumeProfileResponse = {
  symbol: string;
  yahoo_symbol: string;
  proxy_note: string | null;
  /** capital_cfd, then the Forecast chain: htx | alpaca | alpaca_iex | yahoo. */
  data_source?: string;
  live?: boolean;
  session_date: string;
  interval: string;
  bins: number;
  current_price: number;
  poc: number;
  vah: number;
  val: number;
  inside_value_area: boolean;
  retest_poc_signal: boolean;
  total_volume: number;
  levels: VolumeProfileLevel[];
  candles: Candle[];
  vwap?: number | null;
  vwap_series?: VwapPoint[];
  vwap_signals?: VwapSignal[];
};

export type AbsorptionSignal = {
  time: number | null;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  delta: number;
  absorption_type: "BULLISH_ABSORPTION" | "BEARISH_ABSORPTION" | string;
};

export type AbsorptionResponse = {
  symbol: string;
  yahoo_symbol: string;
  proxy_note: string | null;
  interval: string;
  window: number;
  volume_mult: number;
  estimated: boolean;
  candle_count: number;
  signal_count: number;
  signals: AbsorptionSignal[];
};

export type FootprintLevel = {
  price: number;
  bid: number;
  ask: number;
  buying_imbalance: boolean;
  selling_imbalance: boolean;
  stacked?: boolean;
};

export type FootprintCandle = {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  delta: number;
  poc: number | null;
  buying_imbalances: number;
  selling_imbalances: number;
  stacked_side?: "BUY" | "SELL" | null;
  stacked_count?: number;
  levels: FootprintLevel[];
};

export type FootprintResponse = {
  symbol: string;
  yahoo_symbol: string;
  feed_symbol?: string | null;
  proxy_note: string | null;
  interval: string;
  tick_size: number;
  imbalance_ratio: number;
  estimated: boolean;
  data_source?: string;
  cvd?: number;
  cvd_delta?: number;
  stacked_side?: "BUY" | "SELL" | null;
  stacked_count?: number;
  candles: FootprintCandle[];
};

export type QuoteRow = {
  symbol: string;
  yahoo_symbol: string;
  proxy_note: string | null;
  name: string | null;
  price: number;
  prev_close: number;
  change: number;
  change_pct: number;
  as_of: string;
  /** Provider that served the price: htx | capital | alpaca | yahoo. */
  source?: string;
  source_label?: string;
  live?: boolean;
  delayed?: boolean;
  /** Market session: deschis | pre-market | după închidere | închis | CFD | 24/5 | 24/7 | index. */
  session?: string;
  /** True when the price is not from a currently-open live session. */
  stale?: boolean;
};

export type QuotesResponse = {
  count: number;
  live_count?: number;
  delayed_count?: number;
  quotes: QuoteRow[];
  errors: Array<{ symbol: string; error: string }>;
};

/** Manual XTB mirror — no broker execution. */
export type ManualTrade = {
  id: number;
  symbol: string;
  side: "BUY" | "SELL";
  entry_price: number;
  entry_at: number;
  entry_ro: string | null;
  entry_source: string | null;
  status: "OPEN" | "CLOSED";
  exit_price: number | null;
  exit_at: number | null;
  exit_ro: string | null;
  exit_source: string | null;
  pnl_points: number | null;
  pnl_pct: number | null;
  duration_sec: number | null;
  /** ICT forecast snapshot fixed at entry / re-anchor (opaque JSON). */
  forecast?: unknown | null;
  /** Chart-time (RO-shifted unix) for markers — matches SMC candle times. */
  entry_chart_at?: number | null;
  exit_chart_at?: number | null;
};

export type ManualTradesResponse = {
  count: number;
  open: ManualTrade[];
  closed: ManualTrade[];
  items: ManualTrade[];
};

export type SearchResult = {
  symbol: string;
  name: string;
  exchange: string;
  type: string;
};

export type SearchResponse = {
  query: string;
  results: SearchResult[];
};

export type EntryScanIctScenario = {
  id: string;
  title: string;
  short: string;
  available: boolean;
  unavailable_reason?: string | null;
  structure?: string;
  structure_score?: number;
  path_summary?: string | null;
};

export type EntryScanHit = {
  symbol: string;
  interval: string;
  side: string;
  grade: string;
  entry: number | null;
  stop: number | null;
  target: number | null;
  target_rr: number | null;
  honest_rr?: number | null;
  depth_atr?: number | null;
  depth_bucket?: string | null;
  serious?: boolean;
  price: number | null;
  htf_trend: string | null;
  data_source: string;
  feed_symbol: string | null;
  last_bar_time_ro: string | null;
  label: string | null;
  killzone: string | null;
  ict_scenario_count?: number;
  ict_scenario_ids?: string[];
  ict_scenarios?: EntryScanIctScenario[];
  ict_structure?: string | null;
  ict_downgraded?: boolean;
  ict_downgrade_reason?: string | null;
  /** Capital CFD order-flow only (stacked diagonal imbalance). */
  of_stacked_side?: "BUY" | "SELL" | null;
  of_stacked_count?: number;
  of_delta?: number | null;
  of_cvd?: number | null;
  of_aligned?: boolean | null;
  of_data_source?: string | null;
  of_estimated?: boolean | null;
};

export type EntryScanSeriousFilters = {
  min_depth_atr: number;
  min_rr: number;
  grades: string[];
  intervals: string[];
};

export type EntryScanResponse = {
  as_of: string | null;
  as_of_unix: number | null;
  next_due: string | null;
  scanned: number;
  /** Expected tasks in the current/last cycle (symbols × intervals). */
  scan_total?: number;
  skipped_delayed: number;
  errors: number;
  universe: number;
  intervals: string[];
  hits: EntryScanHit[];
  /** Hits that pass Serios thresholds (depth / RR / grade A / TF). */
  hits_serious?: EntryScanHit[];
  serious_filters?: EntryScanSeriousFilters;
  running: boolean;
};

export type MomentumHit = {
  symbol: string;
  name: string | null;
  price: number;
  prev_close: number;
  gap_pct: number;
  volume: number;
  avg_volume: number;
  rvol: number;
};

export type MomentumScanResponse = {
  as_of: string;
  delayed: boolean;
  source: string;
  filters: {
    min_gap_pct: number;
    min_rvol: number;
    min_price: number;
    max_price: number;
  };
  universe_size: number;
  scanned: number;
  hit_count: number;
  hits: MomentumHit[];
  errors: Array<{ symbol: string; error: string }>;
};

export type ForecastCandle = {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
};

export type ForecastUnavailable = {
  available: false;
  reason?:
    | "KRONOS_NOT_INSTALLED"
    | "KRONOS_INFERENCE_FAILED"
    | "KRONOS_LOAD_FAILED"
    | "KRONOS_TIMEOUT"
    | "MODEL_LOADING"
    | "MODEL_BUSY"
    | string;
  ticker: string;
  yahoo_symbol?: string;
  proxy_note?: string | null;
  message: string;
  install_hint?: string;
  model?: string;
};

export type ForecastAvailable = {
  available: true;
  ticker: string;
  yahoo_symbol: string;
  proxy_note: string | null;
  interval: string;
  lookback: number;
  pred_len: number;
  model: string;
  tokenizer?: string;
  delayed: boolean;
  source: string;
  /** Watchlist/Capital live mark, stamped on the response. */
  current_price?: number;
  /** Epoch seconds when the backend ran this inference. */
  generated_at?: number;
  disclaimer: string;
  history: ForecastCandle[];
  forecast: ForecastCandle[];
  /** Present when ?conditioned=true */
  conditioned?: boolean;
  forecast_conditioned?: ForecastCandle[];
  band_p25?: ForecastCandle[];
  band_p75?: ForecastCandle[];
  ict_state?: {
    bias?: string;
    trend?: string;
    target?: number | null;
    invalidation?: number | null;
    magnet_bsl?: number | null;
    magnet_ssl?: number | null;
    atr?: number;
    nearest_fvg?: {
      type: string;
      ce: number;
      top: number;
      bottom: number;
      status: string;
    } | null;
    recent_sweep?: Record<string, unknown> | null;
  };
  confluence?: {
    score_mean: number;
    score_max: number;
    hit_rate: number;
    weight_concentration: number;
    traj_scores?: number[];
  };
};

export type ForecastResponse = ForecastUnavailable | ForecastAvailable;

export function isForecastUnavailable(
  data: ForecastResponse,
): data is ForecastUnavailable {
  return data.available === false;
}

export type TokenBar = {
  time: number;
  s1: number;
  s2: number;
  recon_err: number;
  token_changed: boolean;
  novelty: number;
};

export type TokenMarker = {
  time: number;
  idx?: number;
  kind: "sweep" | "fvg" | string;
  label: string;
  side: "bull" | "bear" | string;
  level: number;
  top?: number;
  bottom?: number;
};

export type TokenSeriesAvailable = {
  available: true;
  ticker: string;
  yahoo_symbol: string;
  proxy_note: string | null;
  interval: string;
  lookback: number;
  source: string;
  delayed: boolean;
  model: string;
  novelty_definition?: string;
  bars: TokenBar[];
  markers: TokenMarker[];
  ict_state?: {
    bias?: string;
    trend?: string;
    target?: number | null;
    invalidation?: number | null;
    atr?: number;
  } | null;
  stats?: {
    novelty_mean: number;
    novelty_p90: number;
    token_change_rate: number;
    unique_s1: number;
    unique_s2: number;
  };
};

export type TokenSeriesResponse = ForecastUnavailable | TokenSeriesAvailable;

export function isTokenSeriesUnavailable(
  data: TokenSeriesResponse,
): data is ForecastUnavailable {
  return data.available === false;
}

export type WatchSignal = AbsorptionSignal & {
  symbol: string;
  yahoo_symbol?: string;
};

export type WatchlistSignalsResponse = {
  interval: string;
  window: number;
  volume_mult: number;
  estimated: boolean;
  scanned: number;
  per_symbol: Array<{
    symbol: string;
    yahoo_symbol?: string;
    proxy_note?: string | null;
    signal_count: number;
    latest: AbsorptionSignal | null;
    signals: AbsorptionSignal[];
  }>;
  signals: WatchSignal[];
  errors: Array<{ symbol: string; error: string }>;
};

export async function postJson<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(apiUrl(path), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    cache: "no-store",
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const json = await res.json();
      detail = json.detail ?? JSON.stringify(json);
    } catch {
      /* ignore */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json() as Promise<T>;
}

/**
 * Absorption scan in small batches. One request for a whole watchlist can
 * exceed the proxy timeout (~30s), which surfaces as a bare "Internal Server
 * Error". Batches run in parallel and are merged; `onPartial` fires as each
 * batch lands so the UI fills progressively.
 */
export async function scanSignalsChunked(
  symbols: string[],
  opts: { interval: string; limit_per: number; refresh: boolean },
  onPartial?: (merged: WatchlistSignalsResponse) => void,
  batchSize = 6,
): Promise<WatchlistSignalsResponse> {
  const batches: string[][] = [];
  for (let i = 0; i < symbols.length; i += batchSize) {
    batches.push(symbols.slice(i, i + batchSize));
  }

  const merged: WatchlistSignalsResponse = {
    interval: opts.interval,
    window: 20,
    volume_mult: 1.8,
    estimated: true,
    scanned: 0,
    per_symbol: [],
    signals: [],
    errors: [],
  };
  const order = new Map(symbols.map((s, i) => [s.toUpperCase(), i]));

  const absorb = (res: WatchlistSignalsResponse) => {
    merged.window = res.window;
    merged.volume_mult = res.volume_mult;
    merged.scanned += res.scanned;
    merged.per_symbol.push(...res.per_symbol);
    merged.signals.push(...res.signals);
    merged.errors.push(...res.errors);
    merged.per_symbol.sort(
      (a, b) => (order.get(a.symbol) ?? 999) - (order.get(b.symbol) ?? 999),
    );
    merged.signals.sort((a, b) => (b.time ?? 0) - (a.time ?? 0));
    onPartial?.({ ...merged });
  };

  // Two batches in flight at a time: keeps Yahoo happy, still much faster.
  let next = 0;
  const worker = async () => {
    while (next < batches.length) {
      const batch = batches[next++];
      try {
        absorb(
          await postJson<WatchlistSignalsResponse>("/api/watchlist/signals", {
            symbols: batch,
            interval: opts.interval,
            limit_per: opts.limit_per,
            refresh: opts.refresh,
          }),
        );
      } catch (err) {
        const msg = err instanceof Error ? err.message : "scan failed";
        absorb({
          ...merged,
          scanned: 0,
          per_symbol: [],
          signals: [],
          errors: batch.map((symbol) => ({ symbol, error: msg })),
        });
      }
    }
  };
  await Promise.all([worker(), worker()]);
  return merged;
}

export async function putJson<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(apiUrl(path), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    cache: "no-store",
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const json = await res.json();
      detail = json.detail ?? JSON.stringify(json);
    } catch {
      /* ignore */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json() as Promise<T>;
}

export type BasisItem = {
  yahoo_symbol: string;
  label: string | null;
  offset: number;
  app_price: number | null;
  xtb_price: number | null;
  bar_time: string | null;
  updated_at: number | null;
  age_hours: number;
  stale?: boolean;
  possible_drift?: boolean;
  needs_attention?: boolean;
  raw_app_now?: number | null;
  atr?: number | null;
};

export type BasisHealthResponse = {
  stale_hours: number;
  drift_atr: number;
  count: number;
  attention_count: number;
  items: BasisItem[];
  needs_attention: BasisItem[];
};

export type BasisPreview = {
  symbol: string;
  yahoo_symbol: string;
  proxy_note: string | null;
  source: string;
  bar_time: string;
  bar_tz: string;
  app_price: number;
  current_offset: number;
};

export type SmcFvg = {
  id: string;
  type: "BULLISH" | "BEARISH";
  label: "BISI" | "SIBI" | string;
  time: number;
  impulse_time: number;
  end_time: number;
  ro_time: string;
  mitigated_ro_time: string | null;
  top: number;
  bottom: number;
  ce: number;
  size: number;
  atr_mult: number;
  displaced: boolean;
  status: "OPEN" | "PARTIAL" | "MITIGATED";
  fill_pct: number;
  ce_touched: boolean;
  inverted: boolean;
  distance: number;
};

export type SmcOrderBlock = {
  id: string;
  kind?: "ORDER_BLOCK" | "BREAKER" | string;
  type: "BULLISH" | "BEARISH";
  origin_type?: "BULLISH" | "BEARISH" | string;
  time: number;
  end_time: number;
  ro_time: string;
  break_ro_time?: string | null;
  top: number;
  bottom: number;
  ce: number;
  size: number;
  status: "OPEN" | "TESTED" | string;
};

export type SmcIfvg = {
  id: string;
  type: "BULLISH" | "BEARISH";
  origin_type: "BULLISH" | "BEARISH" | string;
  label: "iFVG" | string;
  source_label: string;
  time: number;
  impulse_time: number;
  end_time: number;
  ro_time: string;
  mitigated_ro_time: string | null;
  top: number;
  bottom: number;
  ce: number;
  size: number;
  role_flipped: boolean;
  distance: number;
};

export type SmcStructureEvent = {
  type:
    | "BOS_BULL"
    | "BOS_BEAR"
    | "CHOCH_BULL"
    | "CHOCH_BEAR"
    | "MSS_BULL"
    | "MSS_BEAR"
    | "CISD_BULL"
    | "CISD_BEAR"
    | string;
  direction: "BULLISH" | "BEARISH";
  time: number;
  swing_time: number;
  ro_time: string;
  price: number;
  mss?: boolean;
};

export type SmcSweep = {
  type: "BULLISH_SWEEP" | "BEARISH_SWEEP" | string;
  label: string;
  time: number;
  ro_time: string;
  price: number;
  wick: number;
};

export type SmcLiquidityLevel = {
  side: "BSL" | "SSL";
  kind: "EQH" | "EQL" | "SWING_HIGH" | "SWING_LOW" | "PDH" | "PDL" | string;
  touches: number;
  price: number;
  time: number;
  ro_time: string;
  distance: number;
};

export type SmcDealingRange = {
  range_high: number;
  range_low: number;
  equilibrium: number;
  position_pct: number;
  zone: "PREMIUM" | "DISCOUNT";
  ote_direction: "BULLISH" | "BEARISH";
  ote_low: number;
  ote_high: number;
  ote_sweet: number;
  pdh: number | null;
  pdl: number | null;
};

export type SmcKillzone = {
  active: boolean;
  id: string | null;
  label: string;
  window_ro: string | null;
  silver_bullet: string | null;
  ro_now: string;
  ny_now: string;
};

export type SmcCandle = {
  time: number;
  ro_time: string;
  open: number;
  high: number;
  low: number;
  close: number;
};

export type SmcResponse = {
  symbol: string;
  yahoo_symbol: string;
  proxy_note: string | null;
  data_source?: string;
  feed_symbol?: string;
  last_bar_time_ro?: string | null;
  interval: string;
  timezone: string;
  current_price: number;
  atr: number;
  min_atr_mult: number;
  basis_offset?: number;
  structure_trend: "BULLISH" | "BEARISH";
  last_structure_event: SmcStructureEvent | null;
  killzone: SmcKillzone;
  dealing_range: SmcDealingRange;
  summary: {
    open_bull_fvg_count: number;
    open_bear_fvg_count: number;
    mitigated_fvg_count: number;
    ifvg_count?: number;
    active_ob_count: number;
    breaker_count?: number;
    nearest_bear_fvg: SmcFvg | null;
    nearest_bull_fvg: SmcFvg | null;
    nearest_bsl: SmcLiquidityLevel | null;
    nearest_ssl: SmcLiquidityLevel | null;
  };
  fvgs: SmcFvg[];
  ifvgs?: SmcIfvg[];
  order_blocks: SmcOrderBlock[];
  structure_events: SmcStructureEvent[];
  sweeps: SmcSweep[];
  liquidity: {
    bsl: SmcLiquidityLevel[];
    ssl: SmcLiquidityLevel[];
  };
  candles: SmcCandle[];
};

export type SweepEvent = {
  idx: number;
  time: number;
  ro_time: string | null;
  type: string;
  label: string;
  side: "LONG" | "SHORT" | string;
  level: number;
  wick: number;
  depth_atr: number;
  depth_bucket: string;
  target: number | null;
  reclaim_idx: number | null;
  reclaim_bars: number | null;
  displacement: boolean;
  displacement_kind: string | null;
  aligned_htf: boolean | null;
  in_killzone: boolean | null;
  category: string;
  result: "WIN" | "FAIL" | "TIMEOUT" | string;
  bars_to_result: number | null;
  r_multiple: number | null;
};

export type SweepStatCategory = {
  key: string;
  label: string;
  n: number;
  wins: number;
  fails: number;
  timeouts: number;
  win_rate: number | null;
  avg_r: number | null;
  small_sample: boolean;
  grade: "A" | "B" | "C" | string;
};

export type JournalSignal = {
  id: number;
  symbol: string;
  interval: string;
  side: string;
  grade: string;
  htf_trend?: string | null;
  entry: number;
  stop: number;
  target?: number | null;
  target_rr?: number | null;
  sweep_time?: string | null;
  detected_ro?: string | null;
  data_source?: string | null;
  outcome: "OPEN" | "WIN" | "FAIL" | "TIMEOUT" | string;
  outcome_r?: number | null;
  outcome_ro?: string | null;
};

export type JournalStats = {
  total: number;
  open: number;
  resolved: number;
  wins: number;
  fails: number;
  timeouts: number;
  win_rate: number | null;
  avg_r: number | null;
  by_grade: Record<string, { n: number; avg_r: number | null }>;
  by_symbol: Record<string, { n: number; avg_r: number }>;
};

export type ResearchVerdict = {
  name: string;
  market: string;
  idea: string;
  verdict: string;
  oos_trades: number;
  expectancy_r: number;
  baseline: string;
  note: string;
  report: string;
};

/** On-demand Scanner/Manual brief (not part of entry scan cycle). */
export type ResearchBrief = {
  symbol: string;
  interval: string;
  side: string;
  as_of: string;
  stance: "CONFIRM" | "CAUTION" | "CONTRA" | string;
  score: number;
  summary: string;
  bullets: string[];
  sentiment?: {
    long_pct?: number;
    short_pct?: number;
    crowd?: string;
    available?: boolean;
  } | null;
  news?: Array<{
    title?: string;
    source?: string | null;
    sentiment?: string | null;
    url?: string | null;
  }>;
  source: "local" | "openai" | string;
  disclaimer?: string;
  cached?: boolean;
};

export type SweepPlan = {
  side: "LONG" | "SHORT" | string;
  entry: number;
  stop: number;
  t1: number | null;
  t2: number | null;
  rr1: number | null;
  rr2: number | null;
  /** Realistic stop: min 0.75 ATR from entry and 0.3 ATR beyond the wick. */
  honest_stop?: number | null;
  honest_rr1?: number | null;
  honest_rr2?: number | null;
  /** Original (wick) stop distance in ATR units. */
  stop_atr?: number | null;
  /** True when the original wick stop is tighter than 0.75 ATR. */
  sub_atr_stop?: boolean;
  invalidation: string;
};

export type SweepLive = {
  state: "WAIT" | "SWEPT" | "RECLAIMED" | "ENTRY_ZONE" | string;
  label: string;
  sweep: SweepEvent | null;
  plan: SweepPlan | null;
  current_price?: number;
  distance_to_entry?: number;
  grade: "A" | "B" | "C" | string;
  grade_category: SweepStatCategory | null;
};

export type SweepResponse = {
  symbol: string;
  interval: string;
  timezone: string;
  data_source?: string;
  feed_symbol?: string;
  yahoo_symbol?: string;
  proxy_note?: string | null;
  last_bar_time_ro?: string | null;
  current_price: number;
  atr: number;
  htf_trend: string | null;
  killzone: SmcKillzone;
  live: SweepLive;
  stats: {
    min_sample: number;
    horizon_bars: number;
    total_events: number;
    categories: SweepStatCategory[];
  };
  events: SweepEvent[];
  disclaimer: string;
};

export type NewsItem = {
  title: string;
  summary: string | null;
  source: string | null;
  author: string | null;
  published_at: string | null;
  url: string | null;
  tickers: string[];
  sentiment: string | null;
  provider: "financial-datasets" | "alpaca" | string;
};

export type NewsResponse = {
  available: boolean;
  ticker: string;
  symbol: string;
  message?: string;
  proxy_note?: string | null;
  provider?: string | null;
  count?: number;
  items: NewsItem[];
  errors?: string[];
  providers?: { financial_datasets: boolean; alpaca: boolean };
  as_of?: string;
};

export type SentimentItem = {
  symbol: string;
  available: boolean;
  message?: string;
  epic?: string;
  long_pct?: number;
  short_pct?: number;
  crowd?: string;
  extreme?: boolean;
  delta_15m?: number | null;
  delta_1h?: number | null;
  delta_day?: number | null;
  ts?: number;
  age_sec?: number;
  trend_15m?: string | null;
  trend_1h?: string | null;
  vs_trend?: "with_trend" | "against_trend" | "unknown";
  source?: string;
};

export type SentimentResponse = {
  available: boolean;
  source: string;
  disclaimer: string;
  count: number;
  items: SentimentItem[];
};

export type SentimentHistoryResponse = {
  symbol: string;
  hours: number;
  count: number;
  points: Array<{ ts: number; long_pct: number; short_pct: number }>;
  source: string;
};

export type AlertSeverity = "info" | "warn" | "critical";

export type LabAlert = {
  id: string;
  symbol: string;
  rule: string;
  severity: AlertSeverity;
  message: string;
  payload?: Record<string, unknown>;
  created_at: number;
  read: boolean;
};

export type AlertsListResponse = {
  alerts: LabAlert[];
  unread: number;
  count: number;
};

export type AlertsRiskResponse =
  | {
      available: false;
      reason?: string;
      message?: string;
    }
  | {
      available: true;
      paper: boolean;
      account: {
        equity: number;
        cash: number;
        buying_power: number;
        multiplier: number;
        long_market_value: number;
        short_market_value: number;
        margin_used_pct: number;
        day_pl_pct: number;
        status?: string;
        pattern_day_trader?: boolean;
      };
      positions: Array<{
        symbol: string;
        qty: number;
        side?: string;
        market_value: number;
        unrealized_pl: number;
        unrealized_plpc: number;
        avg_entry_price: number;
        current_price: number;
        has_stop_loss: boolean;
      }>;
      positions_without_stop: Array<{
        symbol: string;
        qty: number;
        market_value: number;
        unrealized_plpc: number;
      }>;
      positions_without_stop_count: number;
      open_orders: number;
    };
