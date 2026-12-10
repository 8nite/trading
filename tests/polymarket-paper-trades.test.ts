import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

// Paper trades (lib/polymarket.ts buildPaperTrades): one row per window with
// entry (BUY legs) + exit (SELL legs + $1.00/share SETTLE credit) + profit.
// Locks the read-only aggregation contract: no invented P&L, settlement
// credit comes only from tape SETTLE meta, OPEN comes only from positions.

const BASE = "http://poly-test";

describe("buildPaperTrades (pure aggregation)", () => {
  beforeEach(() => {
    vi.resetModules();
  });

  it("groups legs by window: entry + sells + settle credit = profit, WON/LOST/CLOSED/OPEN", async () => {
    const mod = await import("@/lib/polymarket");
    const fills: any[] = [
      // w1: buy 10 @ 30c ($3.00) + fee 0.05, settle wins 10 shares (+$10)
      { window_id: "w1", side: "BUY", price_cents: 30, size: 10, fee_usd: 0.05, ts: 100 },
      // w2: buy 5 @ 40c ($2.00), sell 5 @ 60c ($3.00) flat, no settle → CLOSED +$1 minus fees
      { window_id: "w2", side: "BUY", price_cents: 40, size: 5, fee_usd: 0.02, ts: 110 },
      { window_id: "w2", side: "SELL", price_cents: 60, size: 5, fee_usd: 0.02, ts: 120 },
      // w3: buy 5 @ 50c ($2.50), settle loses ($0) → LOST
      { window_id: "w3", side: "BUY", price_cents: 50, size: 5, fee_usd: 0.03, ts: 130 },
      // w4: open position, no settle → OPEN (unrealized excluded from profit note)
      { window_id: "w4", side: "BUY", price_cents: 20, size: 5, fee_usd: 0.01, ts: 140 },
    ];
    const tape: any[] = [
      { ts: 200, kind: "SETTLE", window_id: "w1", meta: { outcome: "UP", credited_usd: 10 } },
      { ts: 210, kind: "SETTLE", window_id: "w3", meta: { outcome: "DOWN", credited_usd: 0 } },
      { ts: 215, kind: "WARN", window_id: "w3", meta: {} },
    ];
    const trades = mod.buildPaperTrades(fills, tape, new Set(["w4"]));
    expect(trades).toHaveLength(4);

    const w1 = trades.find((t) => t.window_id === "w1")!;
    expect(w1.status).toBe("WON");
    expect(w1.buyShares).toBe(10);
    expect(w1.buyAvgCents).toBeCloseTo(30, 6);
    expect(w1.settleCreditedUsd).toBeCloseTo(10, 6);
    expect(w1.proceedsUsd).toBeCloseTo(10, 6);
    expect(w1.profitUsd).toBeCloseTo(10 - 3 - 0.05, 6);

    const w2 = trades.find((t) => t.window_id === "w2")!;
    expect(w2.status).toBe("CLOSED");
    expect(w2.sellAvgCents).toBeCloseTo(60, 6);
    expect(w2.profitUsd).toBeCloseTo(3 - 2 - 0.04, 6);

    const w3 = trades.find((t) => t.window_id === "w3")!;
    expect(w3.status).toBe("LOST");
    expect(w3.profitUsd).toBeCloseTo(0 - 2.5 - 0.03, 6);

    const w4 = trades.find((t) => t.window_id === "w4")!;
    expect(w4.status).toBe("OPEN");
  });

  it("a $0 settle after a full TRIM exit is CLOSED, not LOST", async () => {
    const mod = await import("@/lib/polymarket");
    // Live shape 2026-11-26: risk-cap TRIM sold every share at 99c before
    // settlement; the tape SETTLE then credits $0 (nothing left to redeem).
    const fills: any[] = [
      { window_id: "trim", side: "BUY", price_cents: 30, size: 45, fee_usd: 0.2, ts: 100 },
      { window_id: "trim", side: "SELL", price_cents: 99, size: 45, fee_usd: 0.1, ts: 200 },
    ];
    const tape: any[] = [
      { ts: 300, kind: "SETTLE", window_id: "trim", meta: { outcome: "UP", credited_usd: 0 } },
    ];
    const t = mod.buildPaperTrades(fills, tape, new Set())[0];
    expect(t.status).toBe("CLOSED");
    expect(t.settleOutcome).toBe("UP");
    expect(t.settleCreditedUsd).toBe(0);
    expect(t.profitUsd).toBeCloseTo(45 * 0.99 - 45 * 0.3 - 0.3, 6);
  });

  it("partial trim plus $0 settle stays LOST (unredeemed shares really lost)", async () => {
    const mod = await import("@/lib/polymarket");
    const fills: any[] = [
      { window_id: "partial", side: "BUY", price_cents: 40, size: 50, fee_usd: 0.1, ts: 100 },
      { window_id: "partial", side: "SELL", price_cents: 60, size: 20, fee_usd: 0.1, ts: 200 },
    ];
    const tape: any[] = [
      { ts: 300, kind: "SETTLE", window_id: "partial", meta: { outcome: "DOWN", credited_usd: 0 } },
    ];
    expect(mod.buildPaperTrades(fills, tape, new Set())[0].status).toBe("LOST");
  });

  it("settled windows with no legs in the fills window still get a row", async () => {
    const mod = await import("@/lib/polymarket");
    const trades = mod.buildPaperTrades(
      [],
      [{ ts: 300, kind: "SETTLE", window_id: "w9", meta: { outcome: "UP", credited_usd: 5 } }],
      new Set(),
    );
    expect(trades).toHaveLength(1);
    expect(trades[0].status).toBe("WON");
    expect(trades[0].buyShares).toBe(0);
  });

  it("reads UNKNOWN (never CLOSED) when legs exist but exit info is gone", async () => {
    const mod = await import("@/lib/polymarket");
    const fills: any[] = [
      { window_id: "w8", side: "BUY", price_cents: 40, size: 5, fee_usd: 0.02, ts: 100 },
    ];
    const trades = mod.buildPaperTrades(fills, [], new Set());
    expect(trades).toHaveLength(1);
    expect(trades[0].status).toBe("UNKNOWN");
    // no sells, no settle, not open: exit unknowable, never guessed flat
    expect(trades[0].sellShares).toBe(0);
    expect(trades[0].settleCreditedUsd).toBe(0);
  });

  it("splits paired history from open and unknown", async () => {
    const mod = await import("@/lib/polymarket");
    const trades: any[] = [
      { window_id: "w1", status: "WON" },
      { window_id: "w2", status: "CLOSED" },
      { window_id: "w3", status: "OPEN" },
      { window_id: "w4", status: "UNKNOWN" },
      { window_id: "w5", status: "LOST" },
    ];
    const s = mod.splitPaperTrades(trades);
    expect(s.history.map((t) => t.window_id)).toEqual(["w1", "w2", "w5"]);
    expect(s.open.map((t) => t.window_id)).toEqual(["w3"]);
    expect(s.unknown.map((t) => t.window_id)).toEqual(["w4"]);
  });

  it("computes unrealized vs live mark, null when unquoted", async () => {
    const mod = await import("@/lib/polymarket");
    expect(mod.positionUnrealized({ window_id: "w", side: "UP", shares: 40, avg_price_cents: 30, cost_basis_usd: 12, mark_mid_cents: 45 })).toBeCloseTo((45 - 30) / 100 * 40, 6);
    expect(mod.positionUnrealized({ window_id: "w", side: "DOWN", shares: 10, avg_price_cents: 20, cost_basis_usd: 2, mark_mid_cents: null })).toBeNull();
  });

  it("includes gas_usd in profit (fills wire now carries gas)", async () => {
    const mod = await import("@/lib/polymarket");
    const fills: any[] = [
      { window_id: "g1", side: "BUY", price_cents: 30, size: 10, fee_usd: 0.05, gas_usd: 0.02, ts: 100 },
      { window_id: "g1", side: "SELL", price_cents: 60, size: 10, fee_usd: 0.03, gas_usd: 0.04, ts: 120 },
    ];
    const trades = mod.buildPaperTrades(fills, [], new Set());
    expect(trades).toHaveLength(1);
    // proceeds 6.00 - cost 3.00 - fees 0.08 - gas 0.06
    expect(trades[0].feesUsd).toBeCloseTo(0.14, 6);
    expect(trades[0].profitUsd).toBeCloseTo(6 - 3 - 0.14, 6);
    expect(trades[0].status).toBe("CLOSED");
  });

  it("parses window end + flags stale opens past 24h", async () => {
    const mod = await import("@/lib/polymarket");
    expect(mod.parseWindowEnd("btc-updown-5m-1793410200")).toBe(1793410200 + 300);
    expect(mod.parseWindowEnd("eth-updown-15m-1793410200")).toBe(1793410200 + 900);
    expect(mod.parseWindowEnd("garbage")).toBeNull();
    const now = 1793410200 + 300 + 86401;
    expect(mod.isStaleOpen("btc-updown-5m-1793410200", now)).toBe(true);
    expect(mod.isStaleOpen("btc-updown-5m-1793410200", 1793410200 + 400)).toBe(false);
  });

  it("summarizes shown vs ledger: realized + open + unknown", async () => {
    const mod = await import("@/lib/polymarket");
    const trades: any[] = [
      { window_id: "w1", status: "WON", profitUsd: 7, buyCostUsd: 3 },
      { window_id: "w2", status: "LOST", profitUsd: -2.5, buyCostUsd: 2.5 },
      { window_id: "w3", status: "OPEN", profitUsd: -1.6, buyCostUsd: 1.6 },
      { window_id: "w4", status: "UNKNOWN", profitUsd: -1, buyCostUsd: 1 },
    ];
    const positions: any[] = [
      { window_id: "w3", side: "UP", shares: 5, avg_price_cents: 32, cost_basis_usd: 1.6, mark_mid_cents: 40 },
    ];
    const s = mod.summarizePaperTrades(trades, positions, 1793410500);
    expect(s.historyCount).toBe(2);
    expect(s.realizedProfitUsd).toBeCloseTo(4.5, 6);
    expect(s.realizedWins).toBe(1);
    expect(s.realizedLosses).toBe(1);
    expect(s.openCount).toBe(1);
    expect(s.openCostUsd).toBeCloseTo(1.6, 6);
    expect(s.openUnrealizedUsd).toBeCloseTo((40 - 32) / 100 * 5, 6);
    expect(s.unknownCount).toBe(1);
    expect(s.unknownCostUsd).toBeCloseTo(1, 6);
  });

  it("counts stale positions with aged-out legs (no trade row)", async () => {
    const mod = await import("@/lib/polymarket");
    // position persists but fills-1000 has no legs → no OPEN trade row
    const s = mod.summarizePaperTrades([], [
      { window_id: "btc-updown-5m-1789778400", side: "DOWN", shares: 50, avg_price_cents: 41.6, cost_basis_usd: 20.8, mark_mid_cents: null },
    ] as any, 1793410500);
    expect(s.openCount).toBe(1);
    expect(s.openCostUsd).toBeCloseTo(20.8, 6);
    expect(s.openStaleCount).toBe(1);
    expect(s.openUnrealizedUsd).toBeCloseTo(0, 6);
  });
});

describe("paperWindowPnl (7d/30d from paper equity, mirroring lib/pnl.ts)", () => {
  const DAY = 86400;
  const noon = (isoDate: string) => Date.parse(`${isoDate}T12:00:00Z`) / 1000;
  const NOW = noon("2026-12-10");

  function dailySeries(daysAgoStart: number, step: number, startEquity = 1000) {
    // One point per day at noon UTC, `daysAgoStart` days before 2026-12-10, +step/day.
    const start = noon("2026-12-10") - daysAgoStart * DAY;
    return Array.from({ length: daysAgoStart + 1 }, (_, i) => ({ ts: start + i * DAY, equity: startEquity + i * step }));
  }

  it("sums day-over-day deltas: 7d is the recent slice of 30d", async () => {
    const mod = await import("@/lib/polymarket");
    // 41 noon points (Oct 31 → Dec 10), +$10/day. The pnl.ts convention anchors
    // each day at noon vs now-7d/now-30d inclusive, so at exactly noon the
    // windows hold 8 / 31 daily deltas.
    const w = mod.paperWindowPnl(dailySeries(40, 10), 10000, NOW * 1000);
    expect(w.pnl7d).toBeCloseTo(80, 6);
    expect(w.pnl30d).toBeCloseTo(310, 6);
  });

  it("excludes deposit steps (>50% of deposited in one day), counts the next day from the new level", async () => {
    const mod = await import("@/lib/polymarket");
    const flat = Array.from({ length: 8 }, (_, i) => ({ ts: noon("2026-12-01") + i * DAY, equity: 1000 }));
    const pts = [
      ...flat,
      { ts: noon("2026-12-09"), equity: 1700 }, // +700 deposit step vs deposited=1000 → excluded
      { ts: noon("2026-12-10"), equity: 1710 }, // +10 trading → counted
    ];
    const w = mod.paperWindowPnl(pts, 1000, NOW * 1000);
    expect(w.pnl7d).toBeCloseTo(10, 6);
    expect(w.pnl30d).toBeNull(); // 9d span does not cover a 30d window — never a partial sum
  });

  it("returns null (never a fake $0) when fewer than 2 distinct days are computable", async () => {
    const mod = await import("@/lib/polymarket");
    expect(mod.paperWindowPnl([], 1000, NOW * 1000)).toEqual({ pnl7d: null, pnl30d: null });
    expect(mod.paperWindowPnl([{ ts: noon("2026-12-10"), equity: 1000 }, { ts: noon("2026-12-10") + 3600, equity: 1005 }], 1000, NOW * 1000)).toEqual({ pnl7d: null, pnl30d: null });
  });

  it("tolerates unsorted points and uses the last point of each day", async () => {
    const mod = await import("@/lib/polymarket");
    const pts = [
      { ts: noon("2026-12-10"), equity: 1030 },
      { ts: noon("2026-12-01"), equity: 1000 },
      { ts: noon("2026-12-08"), equity: 1000 },
      { ts: noon("2026-12-10") - 3600, equity: 9999 }, // same day, earlier → must not win
      { ts: noon("2026-12-09"), equity: 1010 },
    ];
    const w = mod.paperWindowPnl(pts, 10000, NOW * 1000);
    expect(w.pnl7d).toBeCloseTo(30, 6);
    expect(w.pnl30d).toBeNull(); // span <29d
  });
});

describe("getPolymarketPaperTrades (fetch wiring, all mocked)", () => {
  beforeEach(() => {
    vi.resetModules();
    process.env.POLYMARKET_BASE_URL = BASE;
    process.env.POLYMARKET_PAPER_TRADES_CACHE_TTL_MS = "0";
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete process.env.POLYMARKET_BASE_URL;
    delete process.env.POLYMARKET_PAPER_TRADES_CACHE_TTL_MS;
  });

  it("joins fills + tape SETTLE + positions into one row per window", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const path = String(url).replace(BASE, "");
      if (path === "/api/engine/fills?limit=1000") {
        return {
          ok: true, status: 200, json: async () => [
            { id: 2, window_id: "w1", side: "BUY", price_cents: 30, size: 5, fee_usd: 0.02, liquidity: "TAKER", ts: 100 },
            { id: 1, window_id: "w1", side: "BUY", price_cents: 30, size: 5, fee_usd: 0.02, liquidity: "TAKER", ts: 90 },
          ],
        };
      }
      if (path === "/api/engine/tape?limit=500") {
        return {
          ok: true, status: 200, json: async () => [
            { id: 9, ts: 200, kind: "SETTLE", window_id: "w1", text: "SETTLED", meta: { outcome: "UP", credited_usd: 10 } },
          ],
        };
      }
      if (path === "/api/engine/positions") {
        return { ok: true, status: 200, json: async () => [] };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    }));
    const mod = await import("@/lib/polymarket");
    const s = await mod.getPolymarketPaperTrades();
    expect(s.available).toBe(true);
    expect(s.trades).toHaveLength(1);
    expect(s.trades[0].status).toBe("WON");
    // 10 shares @ 30c = $3.00 cost + $0.04 fees; +$10 settle → +$6.96
    expect(s.trades[0].profitUsd).toBeCloseTo(10 - 3 - 0.04, 6);
    expect(s.positions).toEqual([]);
  });

  it("marks truncated partial-trim windows UNKNOWN instead of CLOSED", async () => {
    const mod = await import("@/lib/polymarket");
    const rows = mod.buildPaperTrades(
      [
        { id: 1, window_id: "w_part", side: "BUY", price_cents: 40, size: 10, fee_usd: 0.02, liquidity: "TAKER", ts: 100 },
        { id: 2, window_id: "w_part", side: "SELL", price_cents: 25, size: 5, fee_usd: 0.01, liquidity: "TAKER", ts: 120 },
        { id: 3, window_id: "w_full", side: "BUY", price_cents: 40, size: 10, fee_usd: 0.02, liquidity: "TAKER", ts: 200 },
        { id: 4, window_id: "w_full", side: "SELL", price_cents: 25, size: 10, fee_usd: 0.01, liquidity: "TAKER", ts: 220 },
      ],
      [],
      new Set(),
    );
    const byWid = Object.fromEntries(rows.map((r) => [r.window_id, r]));
    expect(byWid.w_part.status).toBe("UNKNOWN");
    expect(byWid.w_full.status).toBe("CLOSED");
  });
});
