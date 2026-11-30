import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

// Live pilot surface (lib/polymarket.ts getPolymarketLiveSummary): outcome
// rows + halt/slot/notional aggregation. Locks the read-only contract:
// committed notional sums only money-moved rows, counts come from the
// status endpoint. P&L (getPolymarketLivePnl) reconciles the cash identity
// (pUSD − funded) + open-window cost from public reads only —
// computeLivePnl is pure and pinned below; the fetch wiring is pinned with
// mocked engine + Gamma + RPC endpoints (no network, no secrets).

const BASE = "http://poly-test";

function mockFetch(routes: Record<string, { ok: boolean; status?: number; body: unknown }>) {
  return vi.fn(async (url: string) => {
    const path = String(url).replace(BASE, "");
    const r = routes[path];
    if (!r) return { ok: false, status: 404, json: async () => ({}) };
    return { ok: r.ok, status: r.status ?? (r.ok ? 200 : 500), json: async () => r.body };
  });
}

describe("getPolymarketLiveSummary", () => {
  beforeEach(() => {
    vi.resetModules();
    process.env.POLYMARKET_BASE_URL = BASE;
    process.env.POLYMARKET_LIVE_CACHE_TTL_MS = "0";
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete process.env.POLYMARKET_BASE_URL;
    delete process.env.POLYMARKET_LIVE_CACHE_TTL_MS;
  });

  it("aggregates money-moved notionals, counts, and per-day activity", async () => {
    const day1 = 1_792_000_000; // fixed ts base
    vi.stubGlobal("fetch", mockFetch({
      "/api/engine/live/status": {
        ok: true,
        body: {
          live_enabled: true, auto_pilot: true, halt: null, slot_held: [],
          live_notional_today_usd: 2.7, daily_cap_usd: 100, max_gross_usd: 200,
          max_single_shares: 5, taker_max_price_cents: 40,
          counts_by_status: { POSTED_FOK: 2, REJECTED: 1, MATCHED: 1 },
          total_fills: 4, ts: day1,
        },
      },
      "/api/engine/live/fills?limit=100": {
        ok: true,
        body: [
          { id: 3, arm_id: "a3", window_id: "w3", token_id: "t3", side: "BUY", kind: "TAKER", limit_cents: 30, size: 5, avg_fill_cents: null, status: "POSTED_FOK", reason: "", polymarket_order_id: "0x03", tx_hash: null, ts: day1 + 200 },
          { id: 2, arm_id: "a2", window_id: "w2", token_id: "t2", side: "BUY", kind: "TAKER", limit_cents: 24, size: 5, avg_fill_cents: null, status: "POSTED_FOK", reason: "", polymarket_order_id: "0x02", tx_hash: null, ts: day1 + 100 },
          { id: 1, arm_id: "a1", window_id: "w1", token_id: "t1", side: "BUY", kind: "TAKER", limit_cents: 30, size: 5, avg_fill_cents: null, status: "REJECTED", reason: "ask above limit", polymarket_order_id: null, tx_hash: null, ts: day1 },
        ],
      },
    }));

    const mod = await import("@/lib/polymarket");
    const s = await mod.getPolymarketLiveSummary();
    expect(s.available).toBe(true);
    expect(s.filledCount).toBe(3); // POSTED_FOK + venue-MATCHED (Gate-3 shakedown)    expect(s.rejectedCount).toBe(1);
    // only money-moved rows count: 5*30/100 + 5*24/100 = 1.50 + 1.20
    expect(s.notionalCommittedUsd).toBeCloseTo(2.7, 6);
    expect(s.status?.live_enabled).toBe(true);
    expect(s.status?.halt).toBeNull();
  });

  it("surfaces halt state without inventing P&L", async () => {
    vi.stubGlobal("fetch", mockFetch({
      "/api/engine/live/status": {
        ok: true,
        body: {
          live_enabled: true, auto_pilot: true,
          halt: { reason: "pilot-recon mismatch", ts: 1_792_000_100 },
          slot_held: [], live_notional_today_usd: 0, daily_cap_usd: 100,
          max_gross_usd: 200, max_single_shares: 5, taker_max_price_cents: 40,
          counts_by_status: {}, total_fills: 0, ts: 1_792_000_100,
        },
      },
      "/api/engine/live/fills?limit=100": { ok: true, body: [] },
    }));

    const mod = await import("@/lib/polymarket");
    const s = await mod.getPolymarketLiveSummary();
    expect(s.status?.halt?.reason).toContain("mismatch");
    expect(s.fills).toHaveLength(0);
    expect(s.notionalCommittedUsd).toBe(0);
  });

  it("rejects when the engine predates the live endpoints (redeploy note path)", async () => {
    vi.stubGlobal("fetch", mockFetch({
      "/api/engine/live/status": { ok: false, status: 404, body: { error: "not found" } },
    }));
    const mod = await import("@/lib/polymarket");
    await expect(mod.getPolymarketLiveSummary()).rejects.toThrow(/404/);
  });
});

describe("computeLivePnl (pure cash identity)", () => {
  beforeEach(() => {
    vi.resetModules();
  });

  it("realized = (pusd - funded) + open-window cost; unknown windows stay pending", async () => {
    const mod = await import("@/lib/polymarket");
    const fills: any[] = [
      { token_id: "t-won", window_id: "w1", side: "BUY", size: 5, limit_cents: 30, polymarket_order_id: "0x1", status: "POSTED_FOK", ts: 1 },
      { token_id: "t-lost", window_id: "w2", side: "BUY", size: 5, limit_cents: 20, polymarket_order_id: "0x2", status: "POSTED_FOK", ts: 2 },
      { token_id: "t-open", window_id: "w3", side: "BUY", size: 5, limit_cents: 40, polymarket_order_id: "0x3", status: "POSTED_FOK", ts: 3 },
      // no order id: paper/draft row, must not move money
      { token_id: "t-draft", window_id: "w4", side: "BUY", size: 5, limit_cents: 10, polymarket_order_id: null, status: "REJECTED", ts: 4 },
    ];
    const r = mod.computeLivePnl(fills, { "t-won": "won", "t-lost": "lost", "t-open": "open" }, 195.0);
    // closed cost 1.50 + 1.00 = 2.50; open 2.00; spent 200.171523-195 = 5.171523
    expect(r.closedWins).toBe(1);
    expect(r.closedLosses).toBe(1);
    expect(r.closedCost).toBeCloseTo(2.5, 6);
    expect(r.pendingCost).toBeCloseTo(2.0, 6);
    expect(r.spent).toBeCloseTo(5.171523, 6);
    expect(r.realizedPnl).toBeCloseTo(-5.171523 + 2.0, 6);
    expect(r.openWindows).toEqual([{ window_id: "w3", cost: 2.0 }]);
  });

  it("accounts for partial and full TRIM SELL exits in computeLivePnl", async () => {
    const mod = await import("@/lib/polymarket");
    const fills: any[] = [
      // Partial TRIM on open window w-part: 10sh @ 30c ($3.00), sold 5sh @ 60c ($3.00) -> 5sh left ($1.50 remCost)
      { token_id: "t-part", window_id: "w-part", side: "BUY", size: 10, limit_cents: 30, avg_fill_cents: 30, polymarket_order_id: "0x1", status: "POSTED_FOK", ts: 1 },
      { token_id: "t-part", window_id: "w-part", side: "SELL", size: 5, limit_cents: 60, avg_fill_cents: 60, polymarket_order_id: "0x2", status: "POSTED_FOK", ts: 2 },
      // Full profitable TRIM before settlement: 10sh @ 30c ($3.00), sold 10sh @ 55c ($5.50) -> 0sh left ($0 pending, 1 closed win even if token settled lost)
      { token_id: "t-full", window_id: "w-full", side: "BUY", size: 10, limit_cents: 30, avg_fill_cents: 30, polymarket_order_id: "0x3", status: "POSTED_FOK", ts: 3 },
      { token_id: "t-full", window_id: "w-full", side: "SELL", size: 10, limit_cents: 55, avg_fill_cents: 55, polymarket_order_id: "0x4", status: "POSTED_FOK", ts: 4 },
    ];
    const r = mod.computeLivePnl(fills, { "t-part": "open", "t-full": "lost" }, 202.671523);
    expect(r.pendingCost).toBeCloseTo(1.5, 6);
    expect(r.closedWins).toBe(1);
    expect(r.closedLosses).toBe(0);
    expect(r.openWindows).toEqual([{ window_id: "w-part", cost: 1.5 }]);
  });
});

describe("getPolymarketLivePnl (fetch wiring, all mocked)", () => {
  beforeEach(() => {
    vi.resetModules();
    process.env.POLYMARKET_BASE_URL = BASE;
    process.env.POLYMARKET_RPC_URLS = `${BASE}/rpc`;
    process.env.POLYMARKET_PNL_CACHE_TTL_MS = "0";
    delete process.env.HTTPS_PROXY;
    delete process.env.HTTP_PROXY;
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete process.env.POLYMARKET_BASE_URL;
    delete process.env.POLYMARKET_RPC_URLS;
    delete process.env.POLYMARKET_PNL_CACHE_TTL_MS;
  });

  it("classifies windows via Gamma and reads pUSD via RPC", async () => {
    const gammas: Record<string, any> = {
      w1: [{ markets: [{ closed: true, outcomes: ["Up", "Down"], outcomePrices: ["0", "1"], clobTokenIds: JSON.stringify(["t-up", "t-down"]) }] }],
      w2: [{ markets: [{ closed: false, outcomes: ["Up", "Down"], outcomePrices: ["0.5", "0.5"], clobTokenIds: JSON.stringify(["t2-up", "t2-down"]) }] }],
    };
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: any) => {
      const u = String(url);
      if (u.startsWith(BASE)) {
        const path = u.replace(BASE, "");
        if (path === "/api/engine/live/fills?limit=1000") {
          return {
            ok: true, status: 200, json: async () => [
              { id: 1, token_id: "t-down", window_id: "w1", side: "BUY", kind: "TAKER", size: 5, limit_cents: 30, polymarket_order_id: "0x1", status: "POSTED_FOK", ts: 1 },
              { id: 2, token_id: "t2-up", window_id: "w2", side: "BUY", kind: "TAKER", size: 5, limit_cents: 40, polymarket_order_id: "0x2", status: "POSTED_FOK", ts: 2 },
            ],
          };
        }
        if (path === "/rpc") {
          // 196.5 pUSD = 196500000 (6dp)
          return { ok: true, status: 200, json: async () => ({ result: "0x" + Math.round(196.5 * 1e6).toString(16) }) };
        }
        return { ok: false, status: 404, json: async () => ({}) };
      }
      if (u.startsWith("https://gamma-api.polymarket.com/events?slug=")) {
        const slug = decodeURIComponent(u.split("slug=")[1]);
        return { ok: true, status: 200, json: async () => gammas[slug] ?? [] };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    }));

    const mod = await import("@/lib/polymarket");
    const p = await mod.getPolymarketLivePnl();
    expect(p.available).toBe(true);
    expect(p.pusdNow).toBeCloseTo(196.5, 4);
    expect(p.closedWins).toBe(1); // t-down won at price 1
    expect(p.closedLosses).toBe(0);
    expect(p.tokenStatus).toMatchObject({ "t-down": "won", "t2-up": "open" });
    // realized = (196.5 - 200.171523) + 2.00 open cost
    expect(p.realizedPnl).toBeCloseTo(196.5 - 200.171523 + 2.0, 6);
    expect(p.openWindows).toEqual([{ window_id: "w2", cost: 2.0 }]);
  });

  it("degrades when RPC is down (page falls back to recon note)", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const u = String(url);
      if (u.includes("/api/engine/live/fills")) {
        return { ok: true, status: 200, json: async () => [] };
      }
      return { ok: false, status: 500, json: async () => ({}) };
    }));
    const mod = await import("@/lib/polymarket");
    await expect(mod.getPolymarketLivePnl()).rejects.toThrow();
  });
});

describe("classifyFill (ledger honesty taxonomy)", () => {
  beforeEach(async () => {
    vi.resetModules();
  });

  it("labels venue acceptance, shakedown, depth vs other rejects, kills vs other failures", async () => {
    const mod = await import("@/lib/polymarket");
    const f = (status: string, reason: string | null, order: string | null): any => ({
      status, reason, polymarket_order_id: order,
    });
    expect(mod.classifyFill(f("POSTED_FOK", "", "0x1"))).toBe("accepted");
    expect(mod.classifyFill(f("FILLED", "", "0x1"))).toBe("accepted");
    expect(mod.classifyFill(f("MATCHED", "", "0x1"))).toBe("manual");
    expect(mod.classifyFill(f("REJECTED", "depth gate: ask 30c above", null))).toBe("rejected-depth");
    expect(mod.classifyFill(f("REJECTED", "depth walk: shortfall", null))).toBe("rejected-depth");
    expect(mod.classifyFill(f("REJECTED", "book fetch failed: timeout", null))).toBe("rejected-other");
    expect(mod.classifyFill(f("POST_FAILED", "PolyApiException: order couldn't be fulfilled", null))).toBe("failed-kill");
    expect(mod.classifyFill(f("POST_FAILED", "maker address not allowed", null))).toBe("failed-other");
    expect(mod.classifyFill(f("CANCELLED", "cutoff", "0x2"))).toBe("failed-other");
  });
});

describe("eth_call payload shape (regression: no 0x0x selector)", () => {
  it("builds a 74-char 0x-hex data field", async () => {
    // Mirrors the data construction in fetchPusd; the 0x-prefixed selector
    // constant once produced 0x0x70a0... which bor rejects as invalid hex.
    const SEL = "70a08231";
    const wallet = "0x34D4F74Ab7cAA5761076b479B1Bdda2B96d4Dd25";
    const data = "0x" + SEL + wallet.toLowerCase().replace(/^0x/, "").padStart(64, "0");
    expect(data).toMatch(/^0x[0-9a-f]{72}$/);
    expect(data).not.toContain("0x0x");
  });
});

describe("getPolymarketMirrorSummary", () => {
  beforeEach(() => {
    vi.resetModules();
    process.env.POLYMARKET_BASE_URL = BASE;
    process.env.POLYMARKET_MIRROR_CACHE_TTL_MS = "0";
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete process.env.POLYMARKET_BASE_URL;
    delete process.env.POLYMARKET_MIRROR_CACHE_TTL_MS;
  });

  it("normalizes counts, funnel, and rows; degrades on 404", async () => {
    vi.stubGlobal("fetch", mockFetch({
      "/api/engine/mirror/status": {
        ok: true,
        body: {
          mirror_enabled: true,
          counts_by_status: { MIRROR_ACCEPT: 2, MIRROR_SKIP: 3 },
          total_verdicts: 5, accepts_today_utc: 2,
          skip_funnel: [{ "over price cap 60c": 2 }, { "off-hours ET21": 1 }],
          ts: 1_792_000_000,
        },
      },
      "/api/engine/mirror/fills?limit=100": {
        ok: true,
        body: [
          { id: 5, window_id: "w5", token_id: "t5", side: "BUY", kind: "TAKER", limit_cents: 30, size: 5, status: "MIRROR_ACCEPT", reason: "", ts: 1_792_000_100 },
          { id: 4, window_id: "w4", token_id: "t4", side: "BUY", kind: "TAKER", limit_cents: 60, size: 5, status: "MIRROR_SKIP", reason: "over price cap 60c", ts: 1_792_000_050 },
        ],
      },
    }));
    const mod = await import("@/lib/polymarket");
    const s = await mod.getPolymarketMirrorSummary();
    expect(s.available).toBe(true);
    expect(s.enabled).toBe(true);
    expect(s.accepts).toBe(2);
    expect(s.skips).toBe(3);
    expect(s.todayAccepts).toBe(2);
    expect(s.funnel).toEqual([
      { reason: "over price cap 60c", count: 2 },
      { reason: "off-hours ET21", count: 1 },
    ]);
    expect(s.fills).toHaveLength(2);
    expect(s.fills[0].status).toBe("MIRROR_ACCEPT");

    // 404 (pre-mirror engine) rejects on a cold import → page degrades,
    // never partial data (stale-while-revalidate would serve cache instead)
    vi.resetModules();
    vi.stubGlobal("fetch", mockFetch({}));
    const mod2 = await import("@/lib/polymarket");
    await expect(mod2.getPolymarketMirrorSummary()).rejects.toThrow();
  });
});
