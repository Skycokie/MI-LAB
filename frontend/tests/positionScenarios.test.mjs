/**
 * Node built-in test runner for evaluateChosenScenario.
 * Imports the TS module via --experimental-strip-types (Node 24).
 */
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import {
  evaluateChosenScenario,
  forecastEnd,
  interpolateScenarioPath,
  EVAL,
} from "../src/lib/positionScenarios.ts";

function isStrictlyAscending(path) {
  for (let i = 1; i < path.length; i++) {
    if (path[i].time <= path[i - 1].time) return false;
  }
  return true;
}

describe("interpolateScenarioPath", () => {
  const times = Array.from({ length: 240 }, (_, i) => 1_000_000 + i * 300);
  const last = times.at(-1);
  const wps = [
    { bars: 0, price: 100, label: "M" },
    { bars: 10, price: 110, label: "T1" },
    { bars: 24, price: 120, label: "T2" },
  ];

  it("anchor after the last candle (market closed) starts on the last candle", () => {
    const path = interpolateScenarioPath(last, 300, wps, {
      anchorTime: last + 150_000,
      candleTimes: times,
    });
    assert.equal(path[0].time, last);
    assert.equal(path.at(-1).time, last + 24 * 300);
    assert.ok(isStrictlyAscending(path));
  });

  it("anchor inside the last candle starts on that candle", () => {
    const path = interpolateScenarioPath(last, 300, wps, {
      anchorTime: last + 17,
      candleTimes: times,
    });
    assert.equal(path[0].time, last);
    assert.ok(isStrictlyAscending(path));
  });

  it("anchor in history rides real candles, then extends past the last one", () => {
    const anchor = times[230];
    const path = interpolateScenarioPath(last, 300, wps, {
      anchorTime: anchor,
      candleTimes: times,
    });
    assert.equal(path[0].time, anchor);
    assert.equal(path.at(-1).time, last + (24 - 9) * 300);
    assert.ok(isStrictlyAscending(path));
  });
});

function candle(time, o, h, l, c) {
  return {
    time,
    open: o,
    high: h,
    low: l,
    close: c,
    ro_time: `t-${time}`,
  };
}

function snap(side, levels, availableIds, overrides = {}) {
  const all = [
    "continuation",
    "fvg_retest",
    "liquidity_sweep",
    "rejection",
    "invalidation",
  ];
  return {
    version: 1,
    anchor_time: 1000,
    anchor_ro: "anchor",
    interval: "5m",
    anchor_price: 100,
    atr: 10,
    side,
    symbol: "TEST",
    levels: {
      t1: null,
      supportTop: null,
      supportBottom: null,
      supportCe: null,
      adverseLiq: null,
      obstacle: null,
      invalidation: null,
      ...levels,
    },
    scenarios: all.map((id) => ({
      id,
      title: id,
      color: "#fff",
      available: availableIds.includes(id),
      unavailableReason: availableIds.includes(id) ? null : "n/a",
      waypoints: availableIds.includes(id)
        ? [
            { bars: 0, price: 100, label: "M" },
            { bars: 10, price: 110, label: "T" },
          ]
        : [],
      targetPrice: 110,
      targetLabel: "T",
      pnlPoints: 0,
      pnlPct: 0,
      maxAdversePoints: 0,
      maxAdversePct: 0,
      invalidation: levels.invalidation ?? null,
      invalidationLabel: null,
      structure: "structură mixtă",
      structureScore: 0,
      pathSummary: id,
      firstLevelPrice:
        id === "fvg_retest"
          ? levels.supportCe ?? 95
          : id === "liquidity_sweep"
            ? levels.adverseLiq ?? 90
            : id === "invalidation"
              ? levels.invalidation ?? 88
              : id === "rejection"
                ? levels.obstacle ?? 105
                : levels.t1 ?? 110,
    })),
    trend15m: null,
    trend1h: null,
    exec_trend: null,
    ...overrides,
  };
}

describe("evaluateChosenScenario BUY", () => {
  it("continuation when high reaches T1", () => {
    const s = snap("BUY", { t1: 110 }, ["continuation"]);
    // forming bar at end is ignored
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 100, 111, 100, 109),
      candle(1600, 109, 110, 108, 109), // forming
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "continuation");
    assert.equal(r.confirmed, true);
    assert.match(r.reason, /T1/);
  });

  it("fvg_retest when low enters BISI and close holds", () => {
    const s = snap(
      "BUY",
      { supportTop: 98, supportBottom: 94, supportCe: 96 },
      ["fvg_retest"],
    );
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 100, 100, 95, 97),
      candle(1600, 97, 98, 96, 97),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "fvg_retest");
    assert.equal(r.confirmed, true);
  });

  it("liquidity_sweep pierce + reclaim same bar", () => {
    const s = snap("BUY", { adverseLiq: 90 }, ["liquidity_sweep"]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 95, 96, 88, 92),
      candle(1600, 92, 93, 91, 92),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "liquidity_sweep");
    assert.equal(r.confirmed, true);
  });

  it("liquidity_sweep reclaim within N bars", () => {
    const s = snap("BUY", { adverseLiq: 90 }, ["liquidity_sweep"]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 95, 95, 88, 89), // pierce, no reclaim
      candle(1600, 89, 90, 88, 89),
      candle(1900, 89, 93, 89, 92), // reclaim
      candle(2200, 92, 93, 91, 92),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "liquidity_sweep");
    assert.equal(r.confirmed, true);
  });

  it("rejection at obstacle", () => {
    const s = snap("BUY", { obstacle: 108 }, ["rejection"]);
    const closeAway = 108 - EVAL.REJECTION_CLOSE_ATR * 10; // 105.5
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 105, 109, 104, closeAway),
      candle(1600, closeAway, closeAway + 1, closeAway - 1, closeAway),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "rejection");
    assert.equal(r.confirmed, true);
  });

  it("invalidation on close below level", () => {
    const s = snap("BUY", { invalidation: 94 }, ["invalidation"]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 96, 97, 92, 93),
      candle(1600, 93, 94, 92, 93),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "invalidation");
    assert.equal(r.confirmed, true);
  });

  it("last confirmed event wins", () => {
    const s = snap(
      "BUY",
      { t1: 110, invalidation: 94 },
      ["continuation", "invalidation"],
    );
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 105, 111, 104, 110), // continuation
      candle(1600, 100, 101, 92, 93), // then invalidation
      candle(1900, 93, 94, 92, 93),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "invalidation");
  });

  it("a small move still picks a direction, labelled as small", () => {
    const s = snap("BUY", { t1: 120 }, ["continuation", "fvg_retest"]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 100, 103, 99, 102), // +2 < 0.5 ATR (5)
      candle(1600, 102, 103, 101, 102),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "continuation");
    assert.equal(r.confirmed, false);
    assert.match(r.reason, /mișcare mică/);
  });

  it("a small adverse move picks the nearest level below", () => {
    const s = snap(
      "BUY",
      { supportCe: 96, supportTop: 98, supportBottom: 94, adverseLiq: 90 },
      ["continuation", "fvg_retest", "liquidity_sweep"],
    );
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 100, 100, 98.5, 99), // -1, stays above the BISI
      candle(1600, 99, 100, 98.5, 99),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "fvg_retest");
    assert.equal(r.confirmed, false);
    assert.match(r.reason, /adversă.*mișcare mică/);
  });

  it("undecided only when the close equals the anchor price", () => {
    const s = snap("BUY", { t1: 120 }, ["continuation", "fvg_retest"]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 100, 101, 99, 100),
      candle(1600, 100, 101, 99, 100),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, null);
    assert.match(r.reason, /nedecis/i);
  });

  it("unconfirmed continuation on favorable move", () => {
    const s = snap("BUY", { t1: 130 }, ["continuation", "fvg_retest"]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 100, 108, 100, 107), // +7 > 5
      candle(1600, 107, 108, 106, 107),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "continuation");
    assert.equal(r.confirmed, false);
  });

  it("unconfirmed adverse picks nearest first level", () => {
    const s = snap(
      "BUY",
      { supportCe: 96, supportTop: 98, supportBottom: 94, adverseLiq: 90 },
      ["fvg_retest", "liquidity_sweep"],
    );
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 100, 100, 92, 93), // -7, no zone entry held
      candle(1600, 93, 94, 92, 93),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.confirmed, false);
    assert.ok(r.id === "fvg_retest" || r.id === "liquidity_sweep");
  });
});

describe("evaluateChosenScenario — entry lands inside a candle", () => {
  // Anchor 3 s into the 900 candle, as when BUY is clicked at 09:00:03.
  const mid = { anchor_time: 903 };

  it("the entry candle counts once it closes", () => {
    const s = snap("BUY", { t1: 130 }, ["continuation", "fvg_retest"], mid);
    const candles = [
      candle(600, 99, 100, 98, 100),
      candle(900, 100, 108, 100, 107), // entry candle, closed +7
      candle(1200, 107, 108, 106, 107), // forming
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "continuation");
    assert.equal(r.confirmed, false);
    assert.equal(r.at_time, 900);
  });

  it("still undecided while the entry candle is forming", () => {
    const s = snap("BUY", { t1: 130 }, ["continuation"], mid);
    const candles = [
      candle(600, 99, 100, 98, 100),
      candle(900, 100, 108, 100, 107), // forming
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, null);
    assert.match(r.reason, /nicio lumânare închisă/);
  });

  it("a wick of the entry candle does not confirm on its own", () => {
    // High 111 is above T1, but it may predate the entry; the close is not.
    const s = snap("BUY", { t1: 110 }, ["continuation"], mid);
    const candles = [
      candle(600, 99, 100, 98, 100),
      candle(900, 100, 111, 100, 107),
      candle(1200, 107, 108, 106, 107), // forming
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "continuation");
    assert.equal(r.confirmed, false);
  });

  it("an entry-candle close through T1 confirms", () => {
    const s = snap("BUY", { t1: 110 }, ["continuation"], mid);
    const candles = [
      candle(600, 99, 100, 98, 100),
      candle(900, 100, 112, 100, 111),
      candle(1200, 111, 112, 110, 111), // forming
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "continuation");
    assert.equal(r.confirmed, true);
  });

  it("anchor later than every candle (market closed) stays undecided", () => {
    const s = snap("BUY", { t1: 130 }, ["continuation"], {
      anchor_time: 900 + 50_000,
    });
    const candles = [
      candle(600, 99, 100, 98, 100),
      candle(900, 100, 108, 100, 107),
      candle(1200, 107, 108, 106, 107),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, null);
  });
});

describe("evaluateChosenScenario SELL (mirrored)", () => {
  it("adverse move picks a level above, not the obstacle below", () => {
    // SELL at 100: obstacle 98 is the nearest level but lies below the entry;
    // price going up is heading for the BSL at 106, not for the obstacle.
    const s = snap(
      "SELL",
      {
        t1: 90,
        obstacle: 98,
        adverseLiq: 106,
        supportCe: 112,
        supportTop: 113,
        supportBottom: 111,
        invalidation: 113,
      },
      ["continuation", "fvg_retest", "liquidity_sweep", "rejection", "invalidation"],
    );
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 100, 104, 100, 103),
      candle(1600, 103, 104, 102, 103),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "liquidity_sweep");
    assert.equal(r.confirmed, false);
    assert.match(r.reason, /adversă/);
  });

  it("entry candle closing lower counts as favorable", () => {
    const s = snap("SELL", { t1: 70 }, ["continuation"], { anchor_time: 903 });
    const candles = [
      candle(600, 101, 102, 100, 100),
      candle(900, 100, 100, 92, 93),
      candle(1200, 93, 94, 92, 93), // forming
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "continuation");
    assert.equal(r.confirmed, false);
  });

  it("continuation when low reaches T1", () => {
    const s = snap("SELL", { t1: 90 }, ["continuation"]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 100, 100, 88, 91),
      candle(1600, 91, 92, 90, 91),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "continuation");
    assert.equal(r.confirmed, true);
  });

  it("invalidation on close above level", () => {
    const s = snap("SELL", { invalidation: 106 }, ["invalidation"]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 104, 108, 103, 107),
      candle(1600, 107, 108, 106, 107),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "invalidation");
    assert.equal(r.confirmed, true);
  });

  it("sweep BSL + reclaim", () => {
    const s = snap("SELL", { adverseLiq: 110 }, ["liquidity_sweep"]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 105, 112, 104, 108),
      candle(1600, 108, 109, 107, 108),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.id, "liquidity_sweep");
    assert.equal(r.confirmed, true);
  });

  it("rejection confirmation is lost when close goes back through the obstacle", () => {
    // SELL: confirm rejection (touch 98, close ≥ 100.5), then close back below 98.
    const s = snap(
      "SELL",
      { obstacle: 98, t1: 90, adverseLiq: 106, invalidation: 110 },
      ["continuation", "rejection", "liquidity_sweep", "invalidation"],
    );
    const closeAway = 98 + EVAL.REJECTION_CLOSE_ATR * 10; // 100.5
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 100, 100, 97, closeAway), // rejection confirmed
      candle(1600, closeAway, closeAway + 1, 99, 100),
      candle(1900, 100, 100, 96, 97), // close back through obstacle
      candle(2200, 97, 98, 96, 97),
    ];
    const r = evaluateChosenScenario(s, candles);
    assert.equal(r.confirmed, false);
    assert.notEqual(r.id, "rejection");
  });

  it("continuation confirmation is lost when close gives back T1", () => {
    const s = snap("BUY", { t1: 110, invalidation: 90 }, [
      "continuation",
      "invalidation",
    ]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 105, 111, 104, 110), // T1 hit
      candle(1600, 110, 111, 108, 109),
      candle(1900, 109, 109, 107, 108), // close back below T1
      candle(2200, 108, 109, 107, 108),
    ];
    const r = evaluateChosenScenario(s, candles);
    // Confirmation dies; directional fallback may still pick continuation.
    assert.equal(r.confirmed, false);
    assert.match(r.reason, /neconfirmat/);
  });
});

describe("forecastEnd", () => {
  it("SELL closes above invalidation", () => {
    const s = snap("SELL", { invalidation: 106, t1: 90 }, [
      "invalidation",
      "continuation",
    ]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 104, 108, 103, 107),
      candle(1600, 107, 108, 106, 107), // forming
    ];
    const r = forecastEnd(s, candles);
    assert.equal(r?.kind, "invalidation");
    assert.match(r.reason, /peste invalidare/);
    assert.equal(r.at_time, 1300);
  });

  it("BUY closes below invalidation", () => {
    const s = snap("BUY", { invalidation: 94, t1: 110 }, [
      "invalidation",
      "continuation",
    ]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 96, 97, 92, 93),
      candle(1600, 93, 94, 92, 93),
    ];
    const r = forecastEnd(s, candles);
    assert.equal(r?.kind, "invalidation");
    assert.match(r.reason, /sub invalidare/);
  });

  it("wick through invalidation without a close does not end", () => {
    const s = snap("SELL", { invalidation: 106, t1: 90 }, [
      "invalidation",
      "continuation",
    ]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 104, 108, 103, 105), // high above, close below
      candle(1600, 105, 106, 104, 105),
    ];
    const r = forecastEnd(s, candles);
    assert.equal(r, null);
  });

  it("T1 reached ends as target", () => {
    const s = snap("BUY", { t1: 110, invalidation: 90 }, [
      "continuation",
      "invalidation",
    ]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 105, 111, 104, 109),
      candle(1600, 109, 110, 108, 109),
    ];
    const r = forecastEnd(s, candles);
    assert.equal(r?.kind, "target");
    assert.match(r.reason, /T1/);
  });

  it("invalidation beats T1 on the same candle", () => {
    const s = snap("BUY", { t1: 110, invalidation: 94 }, [
      "continuation",
      "invalidation",
    ]);
    const candles = [
      candle(1000, 100, 101, 99, 100),
      // high hits T1 and close breaks invalidation in one bar
      candle(1300, 100, 111, 92, 93),
      candle(1600, 93, 94, 92, 93),
    ];
    const r = forecastEnd(s, candles);
    assert.equal(r?.kind, "invalidation");
  });

  it("23 closed bars do not expire; 24 do", () => {
    const s = snap("BUY", { t1: 200, invalidation: 10 }, [
      "continuation",
      "invalidation",
    ]);
    const mk = (nClosed) => {
      const out = [];
      for (let i = 0; i < nClosed; i++) {
        out.push(candle(1000 + i * 300, 100, 101, 99, 100));
      }
      out.push(candle(1000 + nClosed * 300, 100, 101, 99, 100)); // forming
      return out;
    };
    assert.equal(forecastEnd(s, mk(23)), null);
    const ended = forecastEnd(s, mk(24));
    assert.equal(ended?.kind, "expired");
    assert.match(ended.reason, /24/);
  });

  it("forming candle is ignored for ending", () => {
    const s = snap("SELL", { invalidation: 106 }, ["invalidation"]);
    // Only one closed bar at the anchor; the second (forming) closes above
    // invalidation but must not count yet.
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 104, 108, 103, 107), // forming
    ];
    assert.equal(forecastEnd(s, candles), null);
  });

  it("pre-entry wick on the entry candle does not end as target", () => {
    // Anchor mid-candle: high 111 may predate entry; close is 107 < T1.
    const s = snap(
      "BUY",
      { t1: 110, invalidation: 90 },
      ["continuation", "invalidation"],
      { anchor_time: 903 },
    );
    const candles = [
      candle(600, 99, 100, 98, 100),
      candle(900, 100, 111, 100, 107),
      candle(1200, 107, 108, 106, 107), // forming
    ];
    assert.equal(forecastEnd(s, candles), null);
  });

  it("rejection confirmation ends the cycle so a new path can start", () => {
    const s = snap(
      "SELL",
      { obstacle: 98, t1: 90, invalidation: 110 },
      ["rejection", "continuation", "invalidation"],
    );
    const closeAway = 98 + EVAL.REJECTION_CLOSE_ATR * 10; // 100.5
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 100, 100, 97, closeAway),
      candle(1600, closeAway, closeAway + 1, closeAway - 1, closeAway),
    ];
    const r = forecastEnd(s, candles);
    assert.equal(r?.kind, "confirmed");
    assert.match(r.reason, /respingere/);
    assert.equal(r.at_time, 1300);
  });

  it("FVG retest confirmation ends the cycle", () => {
    const s = snap(
      "BUY",
      { supportTop: 98, supportBottom: 94, supportCe: 96, t1: 120, invalidation: 90 },
      ["fvg_retest", "continuation", "invalidation"],
    );
    const candles = [
      candle(1000, 100, 101, 99, 100),
      candle(1300, 100, 100, 95, 97),
      candle(1600, 97, 98, 96, 97),
    ];
    const r = forecastEnd(s, candles);
    assert.equal(r?.kind, "confirmed");
    assert.match(r.reason, /BISI/);
  });
});
