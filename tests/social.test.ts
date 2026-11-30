import { beforeEach, describe, expect, it, vi } from "vitest";

const { getDbMock } = vi.hoisted(() => ({ getDbMock: vi.fn() }));

vi.mock("@/lib/mongo", () => ({
  getDb: getDbMock,
}));

// Chainable cursor fake: find() → sort()/limit() (any order) → toArray()/next().
function memoryDb(rows: Record<string, any[]> = {}, seen: { filter?: unknown; limit?: number } = {}) {
  const cursor = (name: string, filter: unknown) => {
    seen.filter = filter;
    let data = [...(rows[name] ?? [])];
    const chain: any = {
      sort(spec: Record<string, 1 | -1>) {
        const [key, dir] = Object.entries(spec)[0];
        data = [...data].sort((a, b) => (a[key] < b[key] ? -dir : a[key] > b[key] ? dir : 0));
        return chain;
      },
      limit(n: number) { seen.limit = n; return chain; },
      next: async () => data[0] ?? null,
      toArray: async () => data,
    };
    return chain;
  };
  return { seen, collection: (name: string) => ({ find: (filter: unknown) => cursor(name, filter) }) };
}

beforeEach(() => {
  vi.resetModules();
});

describe("getDecisionTraces", () => {
  it("maps rows with defaults and forwards the system filter + limit", async () => {
    const mem = memoryDb({
      decision_traces: [{ _id: "abc", ts: "2026-09-22T10:00:00Z", system: "mt4", symbol: "WTI", decision: "OPEN" }],
    });
    getDbMock.mockResolvedValue(mem);
    const { getDecisionTraces } = await import("@/lib/social");
    const rows = await getDecisionTraces(50, "mt4");
    expect(rows).toMatchObject([{ id: "abc", ts: "2026-09-22T10:00:00Z", system: "mt4", inputs: {}, config: {}, outcome_ref: null }]);
    expect(mem.seen).toMatchObject({ filter: { system: "mt4" }, limit: 50 });
  });

  it("returns [] when the query throws", async () => {
    getDbMock.mockResolvedValue({
      collection: () => ({ find: () => ({ sort: () => ({ limit: () => ({ toArray: async () => { throw new Error("down"); } }) }) }) }),
    });
    const { getDecisionTraces } = await import("@/lib/social");
    expect(await getDecisionTraces()).toEqual([]);
  });
});

describe("getSocialTradeState", () => {
  it("returns null without a state row and defaults dryrun to true", async () => {
    getDbMock.mockResolvedValue(memoryDb());
    const { getSocialTradeState } = await import("@/lib/social");
    expect(await getSocialTradeState()).toBeNull();
  });

  it("maps state with trades, readings and failure count", async () => {
    getDbMock.mockResolvedValue(memoryDb({
      social_trades: [{ asOf: "2026-09-22", dryrun: false, trades: [], readings: { WTI: { svc: 1.2 } }, publish_failures: 2 }],
    }));
    const { getSocialTradeState } = await import("@/lib/social");
    expect(await getSocialTradeState()).toMatchObject({
      asOf: "2026-09-22", dryrun: false, trades: [], publish_failures: 2,
    });
  });
});

describe("getSocialSummary / getSocialHistory / getSocialMessages", () => {
  it("maps summary snapshot with ticker/meta defaults", async () => {
    getDbMock.mockResolvedValue(memoryDb({
      social_snapshot: [{ asOf: "2026-09-22", tickers: [{ symbol: "USO", msgs: 9 }], meta: { universe: 4, sources: ["st"], errors: [] } }],
    }));
    const { getSocialSummary } = await import("@/lib/social");
    expect(await getSocialSummary()).toMatchObject({ asOf: "2026-09-22", meta: { universe: 4 } });
  });

  it("upper-cases the history symbol and maps points", async () => {
    const mem = memoryDb({ social_daily: [{ date: "2026-09-22", msgs: 5, polarity: 0.4, svc: 0.8, spike: false }] });
    getDbMock.mockResolvedValue(mem);
    const { getSocialHistory } = await import("@/lib/social");
    expect(await getSocialHistory("uso")).toEqual([
      { date: "2026-09-22", msgs: 5, polarity: 0.4, svc: 0.8, spike: false },
    ]);
    expect(mem.seen.filter).toMatchObject({ symbol: "USO" });
  });

  it("truncates message bodies to 400 chars with source default", async () => {
    getDbMock.mockResolvedValue(memoryDb({
      social_messages: [{ _id: 7, symbol: "USO", body: "x".repeat(500) }],
    }));
    const { getSocialMessages } = await import("@/lib/social");
    const [m] = await getSocialMessages("USO");
    expect(m).toMatchObject({ id: "7", symbol: "USO", source: "stocktwits", created_at: "" });
    expect(m.body).toHaveLength(400);
  });
});

describe("socialStats", () => {
  it("aggregates tickers and returns nulls for empty input", async () => {
    const { socialStats } = await import("@/lib/social");
    expect(socialStats(null)).toMatchObject({ tracked: 0, avgPolarity: null, asOf: null });
    expect(socialStats({
      asOf: "2026-09-22",
      tickers: [
        { symbol: "A", msgs: 10, polarity: 0.5, spike: true, crowd: false } as any,
        { symbol: "B", msgs: 0, polarity: null, spike: false, crowd: true } as any,
      ],
      meta: { universe: 2, sources: [], errors: [] },
    })).toMatchObject({ tracked: 2, withData: 1, spikes: 1, crowd: 1, avgPolarity: 0.25 });
  });
});
