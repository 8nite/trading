import { beforeEach, describe, expect, it, vi } from "vitest";

const { mt4QuotesMock, stockQuotesMock } = vi.hoisted(() => ({
  mt4QuotesMock: vi.fn(),
  stockQuotesMock: vi.fn(),
}));

vi.mock("@/lib/mt4", () => ({
  getMT4MarketQuotes: mt4QuotesMock,
}));

vi.mock("@/lib/stocks", () => ({
  getStocksMarketQuotes: stockQuotesMock,
}));

const mt4q = (symbol: string, over: Record<string, unknown> = {}) => ({
  symbol,
  price: 100,
  change: 1,
  changePct: 1,
  series: [99, 100],
  asOf: "2026-09-23T10:00:00Z",
  digits: 2,
  available: true,
  ...over,
});

const stockq = (symbol: string, over: Record<string, unknown> = {}) => ({
  symbol,
  price: 600,
  previousClose: 595,
  change: 5,
  changePct: 0.84,
  series: [595, 600],
  asOf: "2026-09-22",
  available: true,
  ...over,
});

beforeEach(() => {
  vi.resetModules();
  mt4QuotesMock.mockReset();
  stockQuotesMock.mockReset();
});

describe("getMarketReport", () => {
  it("builds 5 groups with hrefs, windows and breadth counts", async () => {
    mt4QuotesMock.mockResolvedValue([
      mt4q("BTCUSD", { changePct: 2.5 }),
      mt4q("XAUUSD", { changePct: -1.2 }),
      mt4q("WTI", { changePct: 0.005 }), // |x| <= 0.01 → flat
      mt4q("EURUSD", { changePct: null }), // null → flat
      mt4q("USDJPY", { available: false, price: null, change: null, changePct: null, series: [], asOf: null, reason: "stale" }),
      // GBPUSD, SPX500, USDINDEX missing → unavailable() fallback
    ]);
    stockQuotesMock.mockResolvedValue([stockq("SPY"), stockq("QQQ", { available: false, reason: "no data" })]);
    const { getMarketReport } = await import("@/lib/market");
    const r = await getMarketReport();

    expect(r.groups.map((g) => g.id)).toEqual(["crypto", "fx", "commodity", "index", "equity"]);
    const btc = r.groups[0].quotes[0];
    expect(btc).toMatchObject({ symbol: "BTCUSD", label: "Bitcoin", assetClass: "crypto", window: "1H", href: "/mt4-signals" });
    // Fallback for symbols absent from the MT4 map
    const gbp = r.groups[1].quotes.find((q) => q.symbol === "GBPUSD")!;
    expect(gbp).toMatchObject({ available: false, reason: "no data", window: "1H" });
    // Equity mapping carries the stocks window + href
    expect(r.groups[4].quotes[0]).toMatchObject({ symbol: "SPY", assetClass: "equity", window: "1D", href: "/stocks" });
    // Breadth: up BTC+SPY; down XAUUSD; flat WTI+EURUSD; unavailable USDJPY+GBPUSD+SPX500+USDINDEX+QQQ
    expect(r.breadth).toMatchObject({ up: 2, down: 1, flat: 2, unavailable: 5, total: 10 });
    expect(typeof r.fetchMs).toBe("number");
  });

  it("treats ±0.01 changePct as flat and degrades to empty when both sources throw", async () => {
    mt4QuotesMock.mockRejectedValue(new Error("signal-api down"));
    stockQuotesMock.mockRejectedValue(new Error("db down"));
    const { getMarketReport } = await import("@/lib/market");
    const r = await getMarketReport();
    expect(r.groups).toHaveLength(5);
    expect(r.breadth).toMatchObject({ up: 0, down: 0, flat: 0, unavailable: 8, total: 8 });
    expect(r.groups[4].quotes).toEqual([]);
  });
});
