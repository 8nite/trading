// Market-at-a-glance normalization layer.
// Aggregates live quotes across asset classes (crypto, FX, commodities, equities)
// into a common shape for the Overview dashboard.
//
// Honesty rule (mirrors pnl.ts + exposure.ts): unavailable or stale sources are
// reported as `available:false` with a reason — never silently omitted, never
// zero-filled.

import { getMT4MarketQuotes, type MT4MarketQuote } from "./mt4";
import { getStocksMarketQuotes, type StocksMarketQuote } from "./stocks";

export type AssetClass = "crypto" | "fx" | "commodity" | "equity" | "index";

export type MarketQuote = {
  symbol: string;
  label: string;
  assetClass: AssetClass;
  price: number | null;
  change: number | null;
  changePct: number | null;
  series: number[];
  asOf: string | null;
  window: string;
  available: boolean;
  reason?: string;
  href?: string;
};

export type MarketGroup = {
  id: AssetClass;
  label: string;
  quotes: MarketQuote[];
};

export type MarketReport = {
  groups: MarketGroup[];
  breadth: { up: number; down: number; flat: number; unavailable: number; total: number };
  generatedAt: string;
  fetchMs: number;
};

// ─── watchlist config ─────────────────────────────────────────────────────
// MT4 symbols: fetched live from signal-api bar history (M1, 60-bar window ≈ 1h).
const MT4_WATCH: { symbol: string; assetClass: AssetClass; label: string }[] = [
  { symbol: "BTCUSD", assetClass: "crypto", label: "Bitcoin" },
  { symbol: "XAUUSD", assetClass: "commodity", label: "Gold" },
  { symbol: "WTI", assetClass: "commodity", label: "Crude Oil" },
  { symbol: "EURUSD", assetClass: "fx", label: "EUR/USD" },
  { symbol: "USDJPY", assetClass: "fx", label: "USD/JPY" },
  { symbol: "GBPUSD", assetClass: "fx", label: "GBP/USD" },
];

// Index proxies from MT4 (shown in their own group):
const MT4_INDEX_WATCH: { symbol: string; label: string }[] = [
  { symbol: "SPX500", label: "S&P 500" },
  { symbol: "USDINDEX", label: "DXY" },
];

// Stock benchmarks (daily, from stocks snapshot/sqlite):
const STOCK_WATCH = ["SPY", "QQQ"];

const MT4_BARS = 60;
const MT4_WINDOW = "1H";
const STOCK_WINDOW = "1D";

const AC_LABELS: Record<AssetClass, string> = {
  crypto: "Crypto",
  fx: "FX",
  commodity: "Commodities",
  equity: "Stocks",
  index: "Indices",
};

const HREFS: Record<string, string> = {
  BTCUSD: "/mt4-signals",
  XAUUSD: "/mt4-signals",
  WTI: "/mt4-signals",
  EURUSD: "/mt4-signals",
  USDJPY: "/mt4-signals",
  GBPUSD: "/mt4-signals",
  SPX500: "/mt4-signals",
  USDINDEX: "/mt4-signals",
  SPY: "/stocks",
  QQQ: "/stocks",
};

function mt4ToQuote(q: MT4MarketQuote, assetClass: AssetClass, label: string): MarketQuote {
  return {
    symbol: q.symbol,
    label,
    assetClass,
    price: q.price,
    change: q.change,
    changePct: q.changePct,
    series: q.series,
    asOf: q.asOf,
    window: MT4_WINDOW,
    available: q.available,
    reason: q.reason,
    href: HREFS[q.symbol],
  };
}

function stockToQuote(q: StocksMarketQuote): MarketQuote {
  return {
    symbol: q.symbol,
    label: q.symbol,
    assetClass: "equity",
    price: q.price,
    change: q.change,
    changePct: q.changePct,
    series: q.series,
    asOf: q.asOf,
    window: STOCK_WINDOW,
    available: q.available,
    reason: q.reason,
    href: HREFS[q.symbol],
  };
}

// ─── public API ───────────────────────────────────────────────────────────

export async function getMarketReport(): Promise<MarketReport> {
  const t0 = Date.now();

  const mt4Symbols = [...MT4_WATCH.map((w) => w.symbol), ...MT4_INDEX_WATCH.map((w) => w.symbol)];
  const [mt4Quotes, stockQuotes] = await Promise.all([
    getMT4MarketQuotes(mt4Symbols, MT4_BARS).catch(() => [] as MT4MarketQuote[]),
    getStocksMarketQuotes(STOCK_WATCH).catch(() => [] as StocksMarketQuote[]),
  ]);

  const mt4Map = new Map(mt4Quotes.map((q) => [q.symbol, q]));

  const groups: MarketGroup[] = [];

  // Crypto
  groups.push({
    id: "crypto",
    label: AC_LABELS.crypto,
    quotes: MT4_WATCH
      .filter((w) => w.assetClass === "crypto")
      .map((w) => mt4ToQuote(mt4Map.get(w.symbol) ?? unavailable(w.symbol), w.assetClass, w.label)),
  });

  // FX
  groups.push({
    id: "fx",
    label: AC_LABELS.fx,
    quotes: MT4_WATCH
      .filter((w) => w.assetClass === "fx")
      .map((w) => mt4ToQuote(mt4Map.get(w.symbol) ?? unavailable(w.symbol), w.assetClass, w.label)),
  });

  // Commodities
  groups.push({
    id: "commodity",
    label: AC_LABELS.commodity,
    quotes: MT4_WATCH
      .filter((w) => w.assetClass === "commodity")
      .map((w) => mt4ToQuote(mt4Map.get(w.symbol) ?? unavailable(w.symbol), w.assetClass, w.label)),
  });

  // Indices (from MT4)
  groups.push({
    id: "index",
    label: AC_LABELS.index,
    quotes: MT4_INDEX_WATCH.map((w) =>
      mt4ToQuote(mt4Map.get(w.symbol) ?? unavailable(w.symbol), "index", w.label),
    ),
  });

  // Stocks (from stocks snapshot/sqlite)
  groups.push({
    id: "equity",
    label: AC_LABELS.equity,
    quotes: stockQuotes.map(stockToQuote),
  });

  // Breadth
  const allQuotes = groups.flatMap((g) => g.quotes);
  const breadth = { up: 0, down: 0, flat: 0, unavailable: 0, total: allQuotes.length };
  for (const q of allQuotes) {
    if (!q.available) breadth.unavailable++;
    else if (q.changePct == null) breadth.flat++;
    else if (q.changePct > 0.01) breadth.up++;
    else if (q.changePct < -0.01) breadth.down++;
    else breadth.flat++;
  }

  return {
    groups,
    breadth,
    generatedAt: new Date().toISOString(),
    fetchMs: Date.now() - t0,
  };
}

function unavailable(symbol: string): MT4MarketQuote {
  return {
    symbol,
    price: null,
    change: null,
    changePct: null,
    series: [],
    asOf: null,
    digits: null,
    available: false,
    reason: "no data",
  };
}
