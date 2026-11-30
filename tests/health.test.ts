import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

// getHealth must answer inside the probe budget even when upstream fetchers
// hang: kubelet kills the container when /api/health exceeds the liveness
// timeout (the slow-upstream → killed → 503 loop of 2026-08-21). These tests
// pin the deadline + single-flight behavior in lib/health.ts.

function hang<T>(ms: number): Promise<T> {
  return new Promise((_, reject) => {
    setTimeout(() => reject(new Error("upstream timeout")), ms);
  });
}

// Minimal MT4 health shape so the MT4 branch of computeHealth() can render
// once a flight resolves (single-flight test).
function mt4HealthFixture(): Record<string, unknown> {
  return {
    healthy: true,
    runtime: { bars: { stale_symbols: [] }, agents: {} },
    strategies: { symbols: [] },
    store: { signals_active: 0 },
  };
}

// Shared per-test call counter for the single-flight test.
const count = { calls: 0 };

type Pending = Promise<unknown>;

function mockFetchers(pending: Pending) {
  const mk = () => vi.fn(() => pending);
  vi.doMock("@/lib/cache", () => ({
    cachedMT4Health: mk(),
    cachedHSISummary: vi.fn(async () => mt4HealthFixture()),
    cachedStocksSummary: mk(),
    cachedFundOverview: mk(),
    cachedNewsLatest: mk(),
    cachedSocialSummary: mk(),
    cachedPolymarketSummary: mk(),
  }));
  vi.doMock("@/lib/mt4", () => ({
    isMT4MarketClosed: () => true,
  }));
  vi.doMock("@/lib/hsi", () => ({ cachedHSISummary: mk() }));
  vi.doMock("@/lib/stocks", () => ({ cachedStocksSummary: mk() }));
  vi.doMock("@/lib/fm", () => ({
    isMongoConfigured: () => true,
    cachedFundOverview: mk(),
  }));
  vi.doMock("@/lib/news", () => ({
    isMongoConfigured: () => true,
    cachedNewsLatest: mk(),
  }));
  vi.doMock("@/lib/social", () => ({
    isMongoConfigured: () => true,
    cachedSocialSummary: mk(),
  }));
}

function mockFetchersCounted(pending: Pending) {
  const counted = () => {
    count.calls += 1;
    return pending;
  };
  vi.doMock("@/lib/cache", () => ({
    cachedMT4Health: vi.fn(async () => mt4HealthFixture()),
    cachedHSISummary: counted,
    cachedStocksSummary: counted,
    cachedPolymarketSummary: vi.fn(async () => null),
  }));
  vi.doMock("@/lib/mt4", () => ({
    isMT4MarketClosed: () => true,
  }));
  vi.doMock("@/lib/hsi", () => ({ cachedHSISummary: counted }));
  vi.doMock("@/lib/stocks", () => ({ cachedStocksSummary: counted }));
  // Mongo not configured → FM/news/social short-circuit without fetching.
  vi.doMock("@/lib/mongo", () => ({
    isMongoConfigured: () => false,
  }));
  vi.doMock("@/lib/fm", () => ({ cachedFundOverview: async () => null }));
  vi.doMock("@/lib/news", () => ({ cachedNewsLatest: async () => [] }));
  vi.doMock("@/lib/social", () => ({ cachedSocialSummary: async () => null }));
}

// First sweep resolves (report lands in cache); later sweeps hang, so the
// next getHealth() can only answer instantly if stale-while-revalidate works.
function mockFetchersResolveThenHang() {
  const mk = () => {
    let calls = 0;
    return vi.fn(() => {
      calls += 1;
      return calls === 1 ? Promise.resolve({}) : hang(60_000);
    });
  };
  vi.doMock("@/lib/cache", () => ({
    cachedMT4Health: vi.fn(async () => mt4HealthFixture()),
    cachedHSISummary: mk(),
    cachedStocksSummary: mk(),
    cachedPolymarketSummary: vi.fn(async () => null),
  }));
  vi.doMock("@/lib/mt4", () => ({
    isMT4MarketClosed: () => true,
  }));
  vi.doMock("@/lib/mongo", () => ({
    isMongoConfigured: () => false,
  }));
  vi.doMock("@/lib/fm", () => ({ cachedFundOverview: async () => null }));
  vi.doMock("@/lib/news", () => ({ cachedNewsLatest: async () => [] }));
  vi.doMock("@/lib/social", () => ({ cachedSocialSummary: async () => null }));
}

describe("getHealth probe deadline", () => {
  beforeEach(() => {
    vi.resetModules();
    // Fresh cache per test — module-level state is shared otherwise.
    process.env.HEALTH_DEADLINE_MS = "150";
    process.env.HEALTH_CACHE_TTL_MS = "0";
  });

  afterEach(() => {
    delete process.env.HEALTH_DEADLINE_MS;
    delete process.env.HEALTH_CACHE_TTL_MS;
  });

  it("returns within HEALTH_DEADLINE_MS even when every upstream hangs", async () => {
    mockFetchers(hang(60_000));

    const mod = await import("@/lib/health");
    const t0 = Date.now();
    const report = await mod.getHealth();
    const elapsed = Date.now() - t0;

    expect(elapsed).toBeLessThan(5_000); // hard probe-budget bound
    expect(report.overall).toBe("down");
    expect(report.sources).toHaveLength(1);
    expect(report.sources[0].id).toBe("health");
    expect(report.sources[0].status).toBe("down");
    expect(report.sources[0].reason).toContain("deadline");
  });

  it("coalesces concurrent callers through a single flight", async () => {
    let resolveFirst!: (v: unknown) => void;
    const once = new Promise((resolve) => {
      resolveFirst = resolve;
    });
    count.calls = 0;
    mockFetchersCounted(once);

    const mod = await import("@/lib/health");
    void mod.getHealth();
    void mod.getHealth();
    void mod.getHealth();
    await new Promise((r) => setTimeout(r, 20));
    // Snapshot the call count while all three callers are still in flight.
    const duringFlight = count.calls;
    resolveFirst({});
    // Give the flight's .then chain a microtask turn to land in the cache.
    await new Promise((r) => setTimeout(r, 20));

    // Single flight: HSI + Stocks fetched once each no matter how many
    // concurrent getHealth() callers (3 here) — never per caller.
    expect(duringFlight).toBe(2);
    expect(count.calls).toBe(2);
  });

  it("serves the last report immediately while refreshing (stale-while-revalidate)", async () => {
    mockFetchersResolveThenHang();

    const mod = await import("@/lib/health");
    const first = await mod.getHealth();
    // TTL is 0 in this suite, so the cache is stale immediately; upstream now
    // hangs. The second call must return the cached report, not deadline-down.
    const t0 = Date.now();
    const second = await mod.getHealth();
    const elapsed = Date.now() - t0;

    expect(elapsed).toBeLessThan(100);
    expect(second.stale).toBe(true);
    expect(second.overall).toBe(first.overall);
    expect(second.sources).toHaveLength(first.sources.length);
  });
});

// Fail-closed reads (astra port 2026-10-03): a fulfilled-null news read is a
// DB failure swallowed by .catch(() => null) — it must report down, never ok.
// Regression: the news branch had no null check, so a news/Mongo outage
// rendered as healthy (age undefined → ok).
describe("getHealth fail-closed news", () => {
  beforeEach(() => {
    vi.resetModules();
    process.env.HEALTH_DEADLINE_MS = "5000";
    process.env.HEALTH_CACHE_TTL_MS = "0";
  });

  afterEach(() => {
    delete process.env.HEALTH_DEADLINE_MS;
    delete process.env.HEALTH_CACHE_TTL_MS;
  });

  it("reports news down when the news read resolves null (read failure, not empty)", async () => {
    const today = new Date().toISOString().slice(0, 10);
    vi.doMock("@/lib/cache", () => ({
      cachedMT4Health: vi.fn(async () => mt4HealthFixture()),
      cachedHSISummary: vi.fn(async () => ({ latestTradeDate: today, totalTrades30d: 1, openPositions: 0 })),
      cachedStocksSummary: vi.fn(async () => ({ asOf: today, totalTickers: 10, topScore: 50 })),
      cachedFundOverview: vi.fn(async () => null),
      cachedNewsLatest: vi.fn(async () => null),
      cachedSocialSummary: vi.fn(async () => null),
      cachedPolymarketSummary: vi.fn(async () => null),
    }));
    vi.doMock("@/lib/mongo", () => ({ isMongoConfigured: () => true }));
    vi.doMock("@/lib/mt4", () => ({ isMT4MarketClosed: () => true }));

    const mod = await import("@/lib/health");
    const report = await mod.getHealth();
    const news = report.sources.find((s) => s.id === "news");
    expect(news).toBeDefined();
    expect(news!.status).toBe("down");
  });

  it("reports fund-manager down when the circuit-breaker read failed (cbReadOk false)", async () => {
    const today = new Date().toISOString().slice(0, 10);
    vi.doMock("@/lib/cache", () => ({
      cachedMT4Health: vi.fn(async () => mt4HealthFixture()),
      cachedHSISummary: vi.fn(async () => ({ latestTradeDate: today, totalTrades30d: 1, openPositions: 0 })),
      cachedStocksSummary: vi.fn(async () => ({ asOf: today, totalTickers: 10, topScore: 50 })),
      cachedFundOverview: vi.fn(async () => ({
        latestRiskTs: new Date().toISOString().slice(0, 16),
        latestRisk: { equity: 100000 },
        positions: 3,
        orders: 10,
        circuitBreaker: null,
        cbReadOk: false,
      })),
      cachedNewsLatest: vi.fn(async () => [{ published_at: new Date().toISOString() }]),
      cachedSocialSummary: vi.fn(async () => null),
      cachedPolymarketSummary: vi.fn(async () => null),
    }));
    vi.doMock("@/lib/mongo", () => ({ isMongoConfigured: () => true }));
    vi.doMock("@/lib/mt4", () => ({ isMT4MarketClosed: () => true }));

    const mod = await import("@/lib/health");
    const report = await mod.getHealth();
    const fm = report.sources.find((s) => s.id === "fund-manager");
    expect(fm).toBeDefined();
    expect(fm!.status).toBe("down");
    expect(fm!.reason).toContain("unreadable");
  });
});
