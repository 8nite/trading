import { beforeEach, describe, expect, it, vi } from "vitest";

const { getDbMock } = vi.hoisted(() => ({ getDbMock: vi.fn() }));

vi.mock("@/lib/mongo", () => ({
  isMongoConfigured: () => true,
  getDb: getDbMock,
}));

// stocks_snapshots latest-doc fake: find() → sort() → limit() → next().
function snapDb(doc: any) {
  const chain: any = {
    sort: () => chain,
    limit: () => chain,
    next: async () => doc,
  };
  return { collection: () => ({ find: () => chain }) };
}

beforeEach(() => {
  vi.resetModules();
});

describe("getStocksSummary (mongo-first)", () => {
  it("merges snapshot summary over defaults", async () => {
    getDbMock.mockResolvedValue(snapDb({
      _id: "2026-09-09",
      summary: { totalTickers: 100, activeTickers: 50, topScore: 92 },
    }));
    const { getStocksSummary } = await import("@/lib/stocks");
    expect(await getStocksSummary()).toMatchObject({
      totalTickers: 100, activeTickers: 50, topScore: 92,
      withQuote: 0, source: "mongo-snapshot",
    });
  });

  // NOTE: the no-summary fallthrough goes to SQLite (real 132MB read) —
  // intentionally untested here; sqlite paths are a separate iteration.
});

describe("getTopStocks (mongo-first)", () => {
  const doc = {
    _id: "2026-09-09",
    topStocks: [
      { symbol: "AAA", score: 95, sector: "Tech", passed: 5, failed: 0, updated: "2026-09-09" },
      { symbol: "BBB", score: 70, sector: "Energy", passed: 3, failed: 2, updated: "2026-09-09" },
      { symbol: "CCC", score: 40, sector: "Retail", passed: 1, failed: 4, updated: "2026-09-09" },
    ],
  };

  it("filters by minScore and caps at limit", async () => {
    getDbMock.mockResolvedValue(snapDb(doc));
    const { getTopStocks } = await import("@/lib/stocks");
    const { rows, columns } = await getTopStocks({ limit: 1, minScore: 60 });
    expect(columns).toEqual(["symbol", "score", "sector", "passed", "failed", "updated"]);
    expect(rows).toEqual([
      { symbol: "AAA", score: 95, sector: "Tech", passed: 5, failed: 0, updated: "2026-09-09" },
    ]);
  });

  it("defaults missing fields and falls back to snapshot _id for updated", async () => {
    getDbMock.mockResolvedValue(snapDb({ _id: "2026-09-08", topStocks: [{ symbol: "ZZZ" }] }));
    const { getTopStocks } = await import("@/lib/stocks");
    const { rows } = await getTopStocks();
    expect(rows).toEqual([
      { symbol: "ZZZ", score: 0, sector: "—", passed: 0, failed: 0, updated: "2026-09-08" },
    ]);
  });
});

describe("getStocksMarketQuotes (mongo-first)", () => {
  it("returns [] for empty symbols without touching mongo", async () => {
    getDbMock.mockRejectedValue(new Error("must not be called"));
    const { getStocksMarketQuotes } = await import("@/lib/stocks");
    expect(await getStocksMarketQuotes([])).toEqual([]);
  });

  it("computes change from series tails and nulls changePct on zero previousClose", async () => {
    getDbMock.mockResolvedValue(snapDb({
      _id: "2026-09-09",
      marketQuotes: {
        SPY: { series: [649.1, 651.2], asOf: "2026-09-08" },
        ZERO: { series: [0, 5], asOf: "2026-09-08" },
      },
    }));
    const { getStocksMarketQuotes } = await import("@/lib/stocks");
    const [spy, zero] = await getStocksMarketQuotes(["SPY", "ZERO"]);
    expect(spy).toMatchObject({ symbol: "SPY", price: 651.2, previousClose: 649.1, available: true });
    expect(spy.change).toBeCloseTo(2.1);
    expect(zero.changePct).toBeNull();
  });

  it("handles close-only quotes and missing symbols", async () => {
    getDbMock.mockResolvedValue(snapDb({
      _id: "2026-09-09",
      marketQuotes: { QQQ: { close: 573.4, asOf: "2026-09-08" } },
    }));
    const { getStocksMarketQuotes } = await import("@/lib/stocks");
    const [qqq, missing] = await getStocksMarketQuotes(["QQQ", "NOPE"]);
    expect(qqq).toMatchObject({ symbol: "QQQ", price: 573.4, previousClose: null, change: null, available: true });
    expect(qqq.series).toEqual([573.4]);
    expect(missing).toMatchObject({ symbol: "NOPE", available: false, reason: "no data" });
  });
});

describe("getStocksQuoteMap (mongo-first)", () => {
  it("returns {} for empty symbols and maps present quotes only", async () => {
    const { getStocksQuoteMap } = await import("@/lib/stocks");
    expect(await getStocksQuoteMap([])).toEqual({});
    getDbMock.mockResolvedValue(snapDb({
      quotes: { ABC: { close: 12.5, date: "2026-09-09" } },
    }));
    expect(await getStocksQuoteMap(["ABC", "XYZ"])).toEqual({
      ABC: { close: 12.5, date: "2026-09-09" },
    });
  });
});
