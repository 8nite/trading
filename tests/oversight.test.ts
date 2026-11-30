import { describe, expect, it, vi } from "vitest";

// Integration-style file: each test fans out through the real lib chain
// (9-way getActionItems). Generous timeout so full-suite + coverage CPU
// contention can't trip the 5s default; the cache-leg stubs above keep the
// typical call ≈1s.
vi.setConfig({ testTimeout: 20000 });

// react.cache is unavailable in vitest's node environment — stub it as a pass-through.
vi.mock("react", () => ({ cache: (fn: Function) => fn }));

// Pin isMT4MarketClosed to false so the stale-symbols detector fires
// regardless of the actual UTC day (the market-closed detector would
// shadow it on weekends otherwise).
vi.mock("@/lib/mt4", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/mt4")>();
  return {
    ...actual,
    isMT4MarketClosed: vi.fn(() => false),
  };
});

// Stub the slow incidental legs (132MB stock-analyst sqlite ≈850ms +
// HSI file scan ≈230ms per getActionItems call). No test in this file
// asserts on stocks/hsi-derived items — detectors under test only need
// the mt4 legs — so instant stubs remove the >5s-timeout flake under
// full-suite + coverage contention without changing what's verified.
vi.mock("@/lib/cache", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/cache")>();
  return {
    ...actual,
    cachedHSISummary: vi.fn(async () => ({
      tradeFilesLast7d: 0,
      openPositions: 0,
      latestTradeDate: null,
      netPnl7d: null,
      totalTrades30d: 0,
      firedSignals30d: 0,
    })),
    cachedStocksSummary: vi.fn(async () => ({
      totalTickers: 0,
      activeTickers: 0,
      withQuote: 0,
      withAnalysis: 0,
      topScore: null,
      asOf: "",
      source: "test-stub",
    })),
  };
});

import { getActionItems, STUCK_PENDING_HOURS, buildPublishFailureItem, spxDesignedRisk, SPX_NET_R_TRIP, SPX_OVERRUN_R, SPX_MIN_R_COVERAGE, type ActionItem } from "@/lib/actions";
import { classifySignals as mt4Classify } from "@/lib/mt4";
import type { MT4Health, ReconRow } from "@/lib/mt4";

// ─── Helpers ──────────────────────────────────────────────────────────────

function makeSignal(overrides: Record<string, any> = {}) {
  return {
    id: overrides.id ?? "sig_test",
    symbol: overrides.symbol ?? "XAUUSD",
    direction: overrides.direction ?? "BUY",
    signal_time: overrides.signal_time ?? new Date().toISOString(),
    published_at: overrides.published_at ?? new Date().toISOString(),
    status: overrides.status ?? "ACTIVE",
    acknowledged_by: overrides.acknowledged_by ?? [],
    entry_price: overrides.entry_price ?? 2000,
    stop_loss: overrides.stop_loss ?? 1990,
    take_profit: overrides.take_profit ?? 2020,
    suggested_lots: overrides.suggested_lots ?? 0.1,
    ...overrides,
  };
}

function makePosition(overrides: Record<string, any> = {}) {
  return {
    signal_id: overrides.signal_id ?? "sig_test",
    ticket: overrides.ticket ?? "T123",
    status: overrides.status ?? "CLOSED",
    profit: overrides.profit ?? 10,
    commission: overrides.commission ?? -1,
    swap: overrides.swap ?? -0.5,
    lots: overrides.lots ?? 0.07,
    open_price: overrides.open_price ?? 2000,
    close_price: overrides.close_price ?? 2010,
    symbol: overrides.symbol ?? "XAUUSD",
    ...overrides,
  };
}

function makeHealth(overrides: Record<string, any> = {}): MT4Health {
  return {
    pod: "test-pod",
    status: "ok",
    strategies: { symbols: ["XAUUSD", "BTCUSD"], warnings: null },
    store: {
      bars_total: 1000,
      series_total: 5,
      signals_total: 50,
      signals_active: 68,
      signals_expired: 10,
      signals_cancelled: 3,
      data_file: "/data/store.jsonl",
    },
    runtime: {
      agents: {
        "SignalTrader": {
          age_seconds: 30,
          ea_id: "executor-11646892",
          ea_version: "3.04",
          healthy: true,
          last_log_at: new Date().toISOString(),
          level: "INFO",
          message: "OK",
          observed: true,
          stale_after_seconds: 60,
        },
      },
      bars: {
        all_symbols_fresh: true,
        fresh_symbols: ["XAUUSD", "BTCUSD"],
        stale_symbols: [],
        observed_symbol_count: 2,
        symbols: {
          XAUUSD: { age_seconds: 10, feed_id: "synthetic", latest_open_time: new Date().toISOString(), stale: false },
          BTCUSD: { age_seconds: 10, feed_id: "synthetic", latest_open_time: new Date().toISOString(), stale: false },
        },
      },
    },
    time_utc: new Date().toISOString(),
    ...overrides,
  };
}

// ─── Classification tests ─────────────────────────────────────────────────

describe("Signal reconciliation classification", () => {
  // Uses the production classifySignals from lib/mt4.ts directly (pure function,
  // no network) — single source of truth, no inline copy to drift.
  const classifySignals = (
    signals: any[],
    positions: any[],
  ): { rows: ReconRow[]; summary: { executed: number; missed: number; cancelled: number; pending: number; error: number; unknown: number; total: number } } =>
    mt4Classify(signals, positions);

  it("acked but still ACTIVE -> executed not pending (D20 / VAL-OVERSIGHT-001)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "ACTIVE", acknowledged_by: [{ consumer_id: "c1", order_ticket: "T1" }] }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].outcome).toBe("executed");
    expect(result.summary.executed).toBe(1);
    expect(result.summary.pending).toBe(0);
  });

  it("quarantine-tagged signal classifies to quarantine lane (quarantine-lane-2026-10-27)", () => {
    const signals = [
      makeSignal({ id: "sigQ", status: "CONSUMED", quarantine: true, acknowledged_by: [] }),
      makeSignal({ id: "sigL", status: "CONSUMED", acknowledged_by: [] }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].lane).toBe("quarantine");
    expect(result.rows[1].lane).toBe("live");
  });

  it("ACTIVE with matching position -> executed (VAL-OVERSIGHT-071)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "ACTIVE", acknowledged_by: [] }),
    ];
    const positions = [
      makePosition({ signal_id: "sig1" }),
    ];
    const result = classifySignals(signals, positions);
    expect(result.rows[0].outcome).toBe("executed");
    expect(result.summary.executed).toBe(1);
  });

  it("CONSUMED classifies as executed (VAL-OVERSIGHT-003)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "CONSUMED", acknowledged_by: [] }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].outcome).toBe("executed");
    expect(result.summary.executed).toBe(1);
  });

  it("FILLED classifies as executed (VAL-OVERSIGHT-004)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "FILLED", acknowledged_by: [] }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].outcome).toBe("executed");
    expect(result.summary.executed).toBe(1);
  });

  it("EXPIRED without ack -> missed (VAL-OVERSIGHT-005)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "EXPIRED", acknowledged_by: [] }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].outcome).toBe("missed");
    expect(result.summary.missed).toBe(1);
  });

  it("CANCELLED without ack -> missed (VAL-OVERSIGHT-006)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "CANCELLED", acknowledged_by: [] }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].outcome).toBe("missed");
    expect(result.summary.missed).toBe(1);
  });

  it("EXPIRED CLOSE-action -> cancelled, not missed (close instruction, no entry trade)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "EXPIRED", action: "CLOSE", direction: "" }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].outcome).toBe("cancelled");
    expect(result.summary.cancelled).toBe(1);
    expect(result.summary.missed).toBe(0);
  });

  it("CANCELLED with cancel_reason -> cancelled, not missed (pulled upstream pre-offer)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "CANCELLED", cancel_reason: "stale entry price" }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].outcome).toBe("cancelled");
    expect(result.summary.cancelled).toBe(1);
    expect(result.summary.missed).toBe(0);
  });

  it("acked CLOSE-action still executed (ack wins over noise rules)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "EXPIRED", action: "CLOSE", acknowledged_by: [{ consumer_id: "c1", order_ticket: "T1" }] }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].outcome).toBe("executed");
  });

  it("ERROR classifies into named bucket, not executed or pending (VAL-OVERSIGHT-007)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "ERROR" }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].outcome).not.toBe("executed");
    expect(result.rows[0].outcome).not.toBe("pending");
    expect(result.summary.error).toBe(1);
    expect(result.summary.executed).toBe(0);
    expect(result.summary.pending).toBe(0);
  });

  it("REJECTED classifies into named bucket, not executed or pending (VAL-OVERSIGHT-007)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "REJECTED" }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].outcome).not.toBe("executed");
    expect(result.rows[0].outcome).not.toBe("pending");
    expect(result.summary.error).toBe(1);
  });

  it("ACTIVE no ack no pos -> only pending case (VAL-OVERSIGHT-008)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "ACTIVE", acknowledged_by: [] }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].outcome).toBe("pending");
    expect(result.summary.pending).toBe(1);
  });

  it("unrecognized status still counted (VAL-OVERSIGHT-009 / VAL-OVERSIGHT-072)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "WEIRD" }),
    ];
    const result = classifySignals(signals, []);
    expect(result.rows[0].outcome).toBe("unknown");
    expect(result.summary.unknown).toBe(1);
    expect(result.summary.total).toBe(1);
  });

  it("buckets sum to total (VAL-OVERSIGHT-010 / H6m)", () => {
    const signals = [
      makeSignal({ id: "sig1", status: "ACTIVE", acknowledged_by: [{ consumer_id: "c1", order_ticket: "T1" }] }),
      makeSignal({ id: "sig2", status: "CONSUMED" }),
      makeSignal({ id: "sig3", status: "EXPIRED", acknowledged_by: [] }),
      makeSignal({ id: "sig4", status: "ACTIVE", acknowledged_by: [] }),
      makeSignal({ id: "sig5", status: "ERROR" }),
      makeSignal({ id: "sig6", status: "WEIRD" }),
      makeSignal({ id: "sig7", status: "CANCELLED", cancel_reason: "stale entry price" }),
    ];
    const result = classifySignals(signals, []);
    const { executed, missed, cancelled, pending, error, unknown, total } = result.summary;
    expect(total).toBe(7);
    expect(executed + missed + cancelled + pending + error + unknown).toBe(total);
    expect(executed).toBe(2); // sig1 (acked) + sig2 (CONSUMED)
    expect(missed).toBe(1);   // sig3 (EXPIRED OPEN)
    expect(cancelled).toBe(1); // sig7 (cancel_reason)
    expect(pending).toBe(1);  // sig4 (ACTIVE no ack)
    expect(error).toBe(1);    // sig5 (ERROR)
    expect(unknown).toBe(1);  // sig6 (WEIRD)
  });
});

// ─── Detector tests ───────────────────────────────────────────────────────

describe("Execution-gap detector (D21)", () => {
  it("counts social-svc misses, not filtered by source (VAL-OVERSIGHT-070)", async () => {
    const now = new Date();
    const hourAgo = new Date(now.getTime() - 3600 * 1000).toISOString();
    const signals = Array.from({ length: 60 }, (_, i) =>
      makeSignal({
        id: `sig_${i}`,
        status: "EXPIRED",
        acknowledged_by: [],
        signal_time: hourAgo,
        published_at: hourAgo,
        source: i % 2 === 0 ? "api-strategy-engine" : "social-svc",
        strategy_id: i % 2 === 0 ? "srbreakout" : "social-svc",
      }),
    );

    // Mock fetch to return signals (no slice limit)
    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals, count: signals.length }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const gap = items.find((i) => i.id === "mt4-signal-execution-gap");
    expect(gap).toBeDefined();
    // Should count ~60 (not capped at 50, and includes social-svc)
    expect(gap!.detail).toContain("60");
  });

  it("silent when no gap (VAL-OVERSIGHT-019)", async () => {
    const now = new Date();
    const hourAgo = new Date(now.getTime() - 3600 * 1000).toISOString();
    const signals = [
      makeSignal({ id: "sig1", status: "EXPIRED", acknowledged_by: [{ consumer_id: "c1" }], signal_time: hourAgo, published_at: hourAgo }),
      makeSignal({ id: "sig2", status: "CANCELLED", acknowledged_by: [{ consumer_id: "c1" }], signal_time: hourAgo, published_at: hourAgo }),
    ];

    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals, count: signals.length }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const gap = items.find((i) => i.id === "mt4-signal-execution-gap");
    expect(gap).toBeUndefined();
  });

  it("names a time window (VAL-OVERSIGHT-017)", async () => {
    const now = new Date();
    const hourAgo = new Date(now.getTime() - 3600 * 1000).toISOString();
    const signals = [
      makeSignal({ id: "sig1", status: "EXPIRED", acknowledged_by: [], signal_time: hourAgo, published_at: hourAgo }),
      makeSignal({ id: "sig2", status: "EXPIRED", acknowledged_by: [], signal_time: hourAgo, published_at: hourAgo }),
      makeSignal({ id: "sig3", status: "EXPIRED", acknowledged_by: [], signal_time: hourAgo, published_at: hourAgo }),
    ];

    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals, count: signals.length }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const gap = items.find((i) => i.id === "mt4-signal-execution-gap");
    expect(gap).toBeDefined();
    // detail should name a time window (e.g. "last 7d")
    expect(gap!.detail).toMatch(/last \d+d/);
  });
});

describe("Stuck-pending detector (D22)", () => {
  it("STUCK_PENDING_HOURS is a named constant, not an inline literal (VAL-OVERSIGHT-074)", () => {
    // Must be a const exported from lib/actions.ts
    expect(STUCK_PENDING_HOURS).toBeDefined();
    expect(typeof STUCK_PENDING_HOURS).toBe("number");
    expect(STUCK_PENDING_HOURS).toBeGreaterThan(0);
  });

  it("fires on 46h ACTIVE (VAL-OVERSIGHT-020)", async () => {
    const now = new Date();
    const ago46h = new Date(now.getTime() - 46 * 3600 * 1000).toISOString();
    const signals = [
      makeSignal({ id: "sig1", status: "ACTIVE", acknowledged_by: [], published_at: ago46h, signal_time: ago46h }),
    ];

    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals, count: signals.length }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const stuck = items.find((i) => i.id === "mt4-stuck-pending");
    expect(stuck).toBeDefined();
    expect(stuck!.severity).toMatch(/^(warning|critical)$/);
  });

  it("silent on 5min ACTIVE (VAL-OVERSIGHT-021)", async () => {
    const now = new Date();
    const ago5min = new Date(now.getTime() - 5 * 60 * 1000).toISOString();
    const signals = [
      makeSignal({ id: "sig1", status: "ACTIVE", acknowledged_by: [], published_at: ago5min, signal_time: ago5min }),
    ];

    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals, count: signals.length }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const stuck = items.find((i) => i.id === "mt4-stuck-pending");
    expect(stuck).toBeUndefined();
  });

  it("suppresses on signal with decline-note ack (H5 / VAL-OVERSIGHT-068)", async () => {
    const now = new Date();
    const ago46h = new Date(now.getTime() - 46 * 3600 * 1000).toISOString();
    const signals = [
      makeSignal({
        id: "sig1",
        status: "ACTIVE",
        acknowledged_by: [{ consumer_id: "c1", note: "same-direction skip (one_trade_at_a_time)" }],
        published_at: ago46h,
        signal_time: ago46h,
      }),
    ];

    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals, count: signals.length }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const stuck = items.find((i) => i.id === "mt4-stuck-pending");
    expect(stuck).toBeUndefined();
  });

  it("zombie ACTIVE past 24h poll clamp fires detector (VAL-OVERSIGHT-069)", async () => {
    const now = new Date();
    // published 25h ago (past 24h poll clamp), expires in 23h (within 48h)
    const ago25h = new Date(now.getTime() - 25 * 3600 * 1000).toISOString();
    const expiresIn23h = new Date(now.getTime() + 23 * 3600 * 1000).toISOString();
    const signals = [
      makeSignal({
        id: "sig1",
        status: "ACTIVE",
        acknowledged_by: [],
        published_at: ago25h,
        signal_time: ago25h,
        expires_at: expiresIn23h,
      }),
    ];

    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals, count: signals.length }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const stuck = items.find((i) => i.id === "mt4-stuck-pending");
    expect(stuck).toBeDefined();
    expect(stuck!.severity).toMatch(/^(warning|critical)$/);
  });

  it("severity escalates with age (VAL-OVERSIGHT-023)", async () => {
    const now = new Date();
    // 4x the threshold (96h) -> should be critical
    const ago96h = new Date(now.getTime() - 96 * 3600 * 1000).toISOString();
    const signals = [
      makeSignal({ id: "sig1", status: "ACTIVE", acknowledged_by: [], published_at: ago96h, signal_time: ago96h }),
    ];

    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals, count: signals.length }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const stuck = items.find((i) => i.id === "mt4-stuck-pending");
    expect(stuck).toBeDefined();
    // Severity for 4x threshold (96h) should be critical
    expect(stuck!.severity).toBe("critical");
  });

  it("href is /mt4-signals (VAL-OVERSIGHT-024)", async () => {
    const now = new Date();
    const ago46h = new Date(now.getTime() - 46 * 3600 * 1000).toISOString();
    const signals = [
      makeSignal({ id: "sig1", status: "ACTIVE", acknowledged_by: [], published_at: ago46h, signal_time: ago46h }),
    ];

    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals, count: signals.length }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const stuck = items.find((i) => i.id === "mt4-stuck-pending");
    expect(stuck).toBeDefined();
    expect(stuck!.href).toBe("/mt4-signals");
  });

  it("detail states threshold (VAL-OVERSIGHT-022)", async () => {
    const now = new Date();
    const ago46h = new Date(now.getTime() - 46 * 3600 * 1000).toISOString();
    const signals = [
      makeSignal({ id: "sig1", status: "ACTIVE", acknowledged_by: [], published_at: ago46h, signal_time: ago46h }),
    ];

    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals, count: signals.length }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const stuck = items.find((i) => i.id === "mt4-stuck-pending");
    expect(stuck).toBeDefined();
    // detail should mention the threshold in hours
    expect(stuck!.detail).toMatch(/24h|24 hours|threshold/i);
  });
});

describe("Publish-failure detector", () => {
  it("fires when publish_failures > 0 (VAL-OVERSIGHT-025)", () => {
    const item = buildPublishFailureItem({ publish_failures: 3, asOf: new Date().toISOString() });
    expect(item).toBeDefined();
    expect(item!.id).toBe("mt4-publish-failure");
    expect(item!.title).toMatch(/publish.*fail/i);
    expect(item!.title).toContain("3");
  });

  it("silent when publish_failures is 0 (VAL-OVERSIGHT-026)", () => {
    const item = buildPublishFailureItem({ publish_failures: 0, asOf: new Date().toISOString() });
    expect(item).toBeNull();
  });

  it("returns null for null state", () => {
    const item = buildPublishFailureItem(null);
    expect(item).toBeNull();
  });

  it("severity at least warning (VAL-OVERSIGHT-027)", () => {
    const item = buildPublishFailureItem({ publish_failures: 1 });
    expect(item).toBeDefined();
    expect(item!.severity).toMatch(/^(warning|critical)$/);
  });
});

describe("mt4-ea-open-price-bug item (D26)", () => {
  it("no longer mentions v2.09 or push pending (VAL-OVERSIGHT-028)", async () => {
    const positions = Array.from({ length: 10 }, (_, i) =>
      makePosition({ signal_id: `sig_${i}`, open_price: 0, status: "CLOSED" }),
    );

    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals: [], count: 0 }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const bug = items.find((i) => i.id === "mt4-ea-open-price-bug");
    expect(bug).toBeDefined();
    // title should not mention v2.09 or push pending
    expect(bug!.title).not.toMatch(/v2\.09/);
    expect(bug!.title).not.toMatch(/push pending/i);
    // Should state historical/unrecoverable
    expect(bug!.title).toMatch(/historical|unrecoverable|zero open_price/i);
  });
});

describe("System invariant: not-executing state yields action item (VAL-OVERSIGHT-030)", () => {
  it("fires at least one warning/critical when no signals executed", async () => {
    const now = new Date();
    const ago46h = new Date(now.getTime() - 46 * 3600 * 1000).toISOString();
    // 0 executed signals, stuck ACTIVE signals
    const signals = [
      makeSignal({ id: "sig1", status: "ACTIVE", acknowledged_by: [], published_at: ago46h, signal_time: ago46h }),
    ];

    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals, count: signals.length }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const mt4Items = items.filter((i) => i.system === "MT4" && (i.severity === "warning" || i.severity === "critical"));
    expect(mt4Items.length).toBeGreaterThanOrEqual(1);
  });
});

describe("Pre-existing detectors still fire (VAL-OVERSIGHT-031)", () => {
  it("stale-symbols detector fires when bars are stale", async () => {
    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals: [], count: 0 }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        // Weekday with stale symbols — should fire
        return new Response(
          JSON.stringify(
            makeHealth({
              runtime: {
                agents: {
                  SignalTrader: {
                    age_seconds: 30,
                    ea_id: "executor-11646892",
                    ea_version: "3.04",
                    healthy: true,
                    last_log_at: new Date().toISOString(),
                    level: "INFO",
                    message: "OK",
                    observed: true,
                    stale_after_seconds: 60,
                  },
                },
                bars: {
                  all_symbols_fresh: false,
                  fresh_symbols: [],
                  stale_symbols: ["XAUUSD", "BTCUSD"],
                  observed_symbol_count: 2,
                  symbols: {
                    XAUUSD: { age_seconds: 999, feed_id: "synthetic", latest_open_time: new Date(Date.now() - 999000).toISOString(), stale: true },
                    BTCUSD: { age_seconds: 999, feed_id: "synthetic", latest_open_time: new Date(Date.now() - 999000).toISOString(), stale: true },
                  },
                },
              },
            }),
          ),
          { status: 200 },
        );
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    const items = await getActionItems();
    const stale = items.find((i) => i.id === "mt4-stale-symbols");
    expect(stale).toBeDefined();
    expect(stale!.severity).toBe("warning");
  });
});

describe("SPX500 sizing-invariant R gate (2026-10-28)", () => {
  function spxSignal(id: string, entry = 7700, sl = 7688) {
    return makeSignal({
      id, symbol: "SPX500", direction: "LONG", entry_price: entry,
      stop_loss: sl, take_profit: entry + 20, status: "CONSUMED",
      acknowledged_by: [{ consumer_id: "c1" }],
    });
  }

  function spxPos(sigId: string, profit: number, lots = 0.5, ageHrs = 1, seq = 0) {
    return makePosition({
      signal_id: sigId, ticket: `T-${sigId}-${seq}`, symbol: "SPX500",
      status: "CLOSED", profit, commission: 0, swap: 0, lots,
      open_price: 7700, close_price: 7700, close_time: new Date(Date.now() - ageHrs * 3600 * 1000).toISOString(),
      stop_loss: 7688,
    });
  }

  function stubSpx(signals: any[], positions: any[]) {
    vi.stubGlobal("fetch", async (url: string) => {
      const urlStr = String(url);
      if (urlStr.includes("/signals/history")) {
        return new Response(JSON.stringify({ signals, count: signals.length }), { status: 200 });
      }
      if (urlStr.includes("/healthz")) {
        return new Response(JSON.stringify(makeHealth()), { status: 200 });
      }
      if (urlStr.includes("/positions")) {
        return new Response(JSON.stringify({ positions }), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });
  }

  it("spxDesignedRisk uses signal SL distance x lots (live Oct-26 shape)", () => {
    const byId = new Map([["s1", spxSignal("s1", 7655.58, 7667.45)]]);
    const d = spxDesignedRisk({ signal_id: "s1", lots: 0.49 }, byId);
    expect(d).toBeCloseTo(58.16, 0); // 1187 ticks x $0.10 x 0.49
  });

  it("spxDesignedRisk falls back to position open/SL, null when unknowable", () => {
    const empty = new Map();
    expect(spxDesignedRisk({ lots: 0.5, open_price: 7700, stop_loss: 7688 }, empty)).toBeCloseTo(60, 5);
    expect(spxDesignedRisk({ lots: 0.07, open_price: 0, stop_loss: 0 }, empty)).toBeNull(); // pre-v2.09 row
    expect(spxDesignedRisk({ lots: 0 }, empty)).toBeNull();
  });

  it("normal full stop at current sizing does NOT fire catastrophic", async () => {
    stubSpx([spxSignal("s1", 7655.58, 7667.45)], [spxPos("s1", -58.65, 0.49)]);
    const items = await getActionItems();
    expect(items.find((i) => i.id === "mt4-spx500-catastrophic-loss")).toBeUndefined();
    expect(items.find((i) => i.id === "mt4-spx500-override")).toBeUndefined(); // n=1, below warm-up
  });

  it("genuine stop overrun (>1.5x designed) fires catastrophic", async () => {
    stubSpx([spxSignal("s1", 7655.58, 7667.45)], [spxPos("s1", -95, 0.49)]);
    const items = await getActionItems();
    const cat = items.find((i) => i.id === "mt4-spx500-catastrophic-loss");
    expect(cat).toBeDefined();
    expect(cat!.severity).toBe("warning");
    expect(cat!.title).toContain("overrun");
  });

  it("net-R trips while PF is clear (sizing-invariant gate)", async () => {
    const signals = [spxSignal("sw"), spxSignal("sl")];
    const positions = [
      ...Array.from({ length: 10 }, (_, i) => spxPos("sw", 33, 0.5, i + 1, i)),
      ...Array.from({ length: 10 }, (_, i) => spxPos("sl", -60, 0.5, i + 11, i + 10)),
    ];
    stubSpx(signals, positions);
    const items = await getActionItems();
    const gate = items.find((i) => i.id === "mt4-spx500-override");
    expect(gate).toBeDefined();
    expect(gate!.severity).toBe("critical");
    // PF = 330/600 = 0.55 (clear), netR = 5.5 - 10 = -4.5R (trips)
    expect(gate!.title).toContain("-4.5R");
    expect(gate!.title).not.toContain("PF");
    expect(items.find((i) => i.id === "mt4-spx500-catastrophic-loss")).toBeUndefined();
  });

  it("PF-only trip still fires when net-R is clear", async () => {
    const signals = [spxSignal("s")];
    const positions = [
      ...Array.from({ length: 19 }, (_, i) => spxPos("s", -6, 0.5, i + 1, i)),
      spxPos("s", 50, 0.5, 21, 19),
    ];
    stubSpx(signals, positions);
    const items = await getActionItems();
    const gate = items.find((i) => i.id === "mt4-spx500-override");
    expect(gate).toBeDefined();
    expect(gate!.severity).toBe("critical");
    // PF = 50/114 = 0.44 (trips), netR = -1.9 + 0.83 = -1.1R (clear)
    expect(gate!.title).toContain("PF 0.44");
    expect(gate!.title).not.toContain("net ");
  });

  it("dollar fallback when signals are unavailable", async () => {
    const positions = Array.from({ length: 20 }, (_, i) =>
      makePosition({
        signal_id: `missing-${i}`, ticket: `T-m-${i}`, symbol: "SPX500",
        status: "CLOSED", profit: -10, commission: 0, swap: 0, lots: 0.5,
        close_time: new Date(Date.now() - (i + 1) * 3600 * 1000).toISOString(),
      }),
    );
    stubSpx([], positions);
    const items = await getActionItems();
    const gate = items.find((i) => i.id === "mt4-spx500-override");
    expect(gate).toBeDefined();
    expect(gate!.severity).toBe("critical");
    expect(gate!.title).toContain("dollar fallback");
  });

  it("holding info when edge is positive", async () => {
    const signals = [spxSignal("s")];
    const positions = [
      ...Array.from({ length: 12 }, (_, i) => spxPos("s", 60, 0.5, i + 1, i)),
      ...Array.from({ length: 8 }, (_, i) => spxPos("s", -60, 0.5, i + 13, i + 12)),
    ];
    stubSpx(signals, positions);
    const items = await getActionItems();
    const gate = items.find((i) => i.id === "mt4-spx500-override");
    expect(gate).toBeDefined();
    expect(gate!.severity).toBe("info");
    expect(gate!.title).toContain("holding");
  });

  it("gate constants encode the 2026-07-29 intent rescaled", () => {
    // -$30 / ~$8-per-R = -3.75R -> -4R trip. If sizing or intent changes,
    // this test names the derivation so the next retune stays honest.
    expect(SPX_NET_R_TRIP).toBe(-4);
    expect(SPX_OVERRUN_R).toBe(1.5);
    expect(SPX_MIN_R_COVERAGE).toBe(15);
  });
});
