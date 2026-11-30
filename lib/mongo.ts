// MongoDB client. Lazy connect, cached. Server-side only.
// Reads from upstream databases: algo_trading (Fund Manager) + HSIFuture (HSI Options).
// Writes to trading_dashboard for cached views / user prefs.

import { MongoClient, Db } from "mongodb";
import { sanitizeEquityCurve, dedupeOrders, isFilledFmOrder, isSyntheticFmOrder } from "./fm-guards";

const URI = process.env.MONGO_URI || "";
const DB = process.env.MONGO_DB || "trading_dashboard";

let _client: MongoClient | null = null;

export function isMongoConfigured(): boolean { return URI.length > 0; }

export async function getDb(): Promise<Db> {
  if (!isMongoConfigured()) throw new Error("MONGO_URI not set — see PLAN.md §6");
  if (!_client) {
    _client = new MongoClient(URI, { serverSelectionTimeoutMS: 5000, socketTimeoutMS: 10000 });
  }
  const db = _client.db(DB);
  try {
    await db.command({ ping: 1 });
  } catch (e) {
    // Client may be dead (e.g. tunnel dropped). Reset and retry once with a fresh client.
    _client = new MongoClient(URI, { serverSelectionTimeoutMS: 5000, socketTimeoutMS: 10000 });
    return _client.db(DB);
  }
  return db;
}

async function upstream(dbName: string): Promise<Db> {
  await getDb(); // ensures a live, pinged client
  return _client!.db(dbName);
}

// Read-only view onto another DB on the same cluster (e.g. algo_trading for FM
// oversight surfaces). Uses the shared, pinged client — no new connections.
export async function getUpstreamDb(dbName: string): Promise<Db> {
  return upstream(dbName);
}

// ─── Fund Manager (algo_trading) ──────────────────────────────────────────

export type FundOverview = {
  candidates: number;
  sleeveCandidates: number;
  positions: number;
  orders: number;
  signals: number;
  tradeLog: number;
  recentOrders: any[];
  topCandidates: any[];
  latestRisk: any | null;
  latestRiskTs: string | null;
  latestEquity: number | null;
  latestEquityTs: string | null;
  circuitBreaker: any | null;
  // Fail-closed flag: false when the CB read itself failed (≠ doc absent).
  // health.ts must treat unreadable as down, never as "no breaker tripped".
  // Optional so existing test mocks without the field still compile.
  cbReadOk?: boolean;
  strategyVersions: any[];
  newsScores: number;
};

export async function getFundOverview(): Promise<FundOverview> {
  const db = await upstream("algo_trading");
  const [candidates, sleeveCandidates, positions, orders, signals, tradeLog, newsScores] = await Promise.all([
    db.collection("candidates").estimatedDocumentCount(),
    db.collection("sleeve_candidates").estimatedDocumentCount(),
    // The FM ownership ledger uses OPEN + ACTIVE (case varies by writer) —
    // counting OPEN alone silently drops half the book.
    db.collection("positions").countDocuments({ status: { $in: ["OPEN", "open", "Open", "ACTIVE", "active", "Active"] } }),
    db.collection("orders").estimatedDocumentCount(),
    db.collection("signals").estimatedDocumentCount(),
    db.collection("trade_log").estimatedDocumentCount(),
    db.collection("news_scores").estimatedDocumentCount(),
  ]);

  const [recentOrders, topCandidates, latestRisk, latestAny, strategyVersions] = await Promise.all([
    db.collection("orders").find().sort({ createdAt: -1 }).limit(10).toArray().catch(() => []),
    db.collection("candidates").find().sort({ fundamental_score: -1 }).limit(20).toArray().catch(() => []),
    // Full risk snapshot (has buying_power/positions_value). EOD docs from
    // write_snapshot (source=eod) only carry equity/daily_pnl and would
    // otherwise win the sort and blank the Cash/Positions cards.
    db.collection("risk_snapshots")
      .find({ buying_power: { $exists: true } })
      .sort({ timestamp: -1 }).limit(1).next().catch(() => null),
    // Absolute latest snapshot of ANY source (intraday hourly job, daily run,
    // or EOD) — freshest equity measurement for the Equity card.
    db.collection("risk_snapshots")
      .find({ equity: { $exists: true } })
      .sort({ timestamp: -1 }).limit(1).next().catch(() => null),
    db.collection("strategy_versions").find().sort({ created_at: -1 }).toArray().catch(() => []),
  ]);

  // Circuit-breaker state is safety-critical: distinguish "no doc" (null, ok)
  // from "read failed" (cbReadOk=false → health reports down).
  let circuitBreaker: any | null = null;
  let cbReadOk = true;
  try {
    circuitBreaker = await db.collection("circuit_breaker_state").find({ _id: "singleton" as any }).limit(1).next();
  } catch {
    cbReadOk = false;
  }

  return {
    candidates, sleeveCandidates, positions, orders, signals, tradeLog, newsScores,
    recentOrders, topCandidates,
    latestRisk,
    latestRiskTs: latestRisk?.timestamp ? new Date(latestRisk.timestamp).toISOString().slice(0, 16) : null,
    latestEquity: latestAny?.equity != null ? Number(latestAny.equity) : null,
    latestEquityTs: latestAny?.timestamp ? new Date(latestAny.timestamp).toISOString().slice(0, 16) : null,
    circuitBreaker,
    cbReadOk,
    strategyVersions,
  };
}

// ─── News (algo_trading.news_articles — real headlines) ───────────────────

export type NewsItem = {
  _id: string;
  ticker: string;
  title: string;
  summary?: string;
  url?: string;
  source?: string;
  published_at?: string;
  fetched_at?: string;
  vader_score?: number;
  additional_tickers?: string[];
};

export async function getNews(opts: { limit?: number; ticker?: string } = {}): Promise<NewsItem[]> {
  const db = await upstream("algo_trading");
  const limit = opts.limit ?? 200;
  const filter: any = {};
  if (opts.ticker) {
    const t = opts.ticker.toUpperCase();
    filter.$or = [{ ticker: t }, { additional_tickers: t }];
  }
  const articles = await db.collection("news_articles")
    .find(filter)
    .sort({ published_at: -1 })
    .limit(limit)
    .toArray();

  // Pull recent VADER scores to attach sentiment
  const articleIds = articles.map((a: any) => a.article_id).filter(Boolean);
  const scoreMap: Record<string, number> = {};
  if (articleIds.length) {
    const scores = await db.collection("news_scores").find({ article_id: { $in: articleIds } }).toArray().catch(() => []);
    for (const s of scores) if (s.article_id) scoreMap[s.article_id] = Number(s.compound ?? s.vader_score ?? s.score ?? 0);
  }

  return articles.map((a: any) => ({
    _id: String(a._id),
    ticker: a.ticker,
    title: a.title,
    summary: a.summary,
    url: a.url,
    source: a.source,
    published_at: a.published_at ? new Date(a.published_at).toISOString() : undefined,
    fetched_at: a.fetched_at ? new Date(a.fetched_at).toISOString() : undefined,
    vader_score: scoreMap[a.article_id] ?? null,
    additional_tickers: a.additional_tickers ?? [],
  }));
}

export async function getNewsScoreSummary() {
  const db = await upstream("algo_trading");
  const cutoff = new Date(Date.now() - 7 * 86_400_000);
  // Aggregate server-side instead of pulling all docs into memory.
  const buckets = await db.collection("news_scores").aggregate([
    { $match: { $or: [{ ts_dt: { $gte: cutoff } }, { fetched_at: { $gte: cutoff } }] } },
    { $project: { s: { $ifNull: ["$compound", { $ifNull: ["$vader_score", "$score"] }] } } },
    {
      $bucket: {
        groupBy: { $toDouble: { $toString: "$s" } },
        boundaries: [-10, -0.1, 0.1, 10],
        default: "neu",
        output: { count: { $sum: 1 } },
      },
    },
  ]).toArray().catch(() => []);
  let neg = 0, neu = 0, pos = 0;
  for (const b of buckets as any[]) {
    const key = b._id;
    if (key < -0.1) neg = b.count;
    else if (key > 0.1) pos = b.count;
    else neu = b.count;
  }
  const total = neg + neu + pos;
  return { total7d: total, positive: pos, negative: neg, neutral: neu };
}

// ─── Fund Manager open positions (for cross-system exposure) ──────────────

export type FundPosition = {
  ticker: string;
  shares: number;
  price?: number;
  side?: string;
  status?: string;
};

export async function getFundPositions(): Promise<FundPosition[]> {
  const db = await upstream("algo_trading");
  const rows = await db.collection("positions")
    .find({ status: { $in: ["OPEN", "open", "Open", "ACTIVE", "active", "Active"] } })
    // FM ownership ledger writes `qty` (core_sleeve.py); `shares` is the
    // legacy/pre-engine field. Reading shares alone dropped the whole book.
    .project({ ticker: 1, qty: 1, shares: 1, price: 1, avg_price: 1, side: 1, status: 1, _id: 0 })
    .toArray()
    .catch(() => []);
  const out: FundPosition[] = [];
  for (const r of rows as any[]) {
    const ticker = String(r.ticker ?? "").toUpperCase();
    if (!ticker) continue;
    const shares = Number(r.qty ?? r.shares ?? 0);
    if (!Number.isFinite(shares) || shares === 0) continue;
    const price = r.price != null ? Number(r.price) : r.avg_price != null ? Number(r.avg_price) : undefined;
    out.push({ ticker, shares, price: Number.isFinite(price as number) ? price : undefined, side: r.side, status: r.status });
  }
  return out;
}

// ─── Fund Manager equity curve (risk_snapshots history) ───────────────────

export async function getEquityCurve(days?: number): Promise<{ ts: string; equity: number }[]> {
  const db = await upstream("algo_trading");
  // No `days` ⇒ full history since inception (first snapshot 2026-05-31).
  const filter: any = days != null
    ? { timestamp: { $gte: new Date(Date.now() - days * 86_400_000) }, equity: { $exists: true } }
    : { equity: { $exists: true } };
  const rows = await db.collection("risk_snapshots")
    .find(filter)
    .sort({ timestamp: 1 })
    .toArray()
    .catch(() => []);
  // One point per UTC day: keep the LAST snapshot of each day. Days get both a
  // ~17:00 intraday snapshot (log_portfolio_snapshot) and a ~20:30 EOD snapshot
  // (write_snapshot source=eod), so the last point of a day is the EOD close.
  const out: { ts: string; equity: number }[] = [];
  const byDay = new Map<string, { ts: string; equity: number }>();
  for (const r of rows) {
    const eq = Number(r.equity);
    if (!isFinite(eq)) continue;
    const ts = new Date(r.timestamp).toISOString();
    const dayKey = ts.slice(0, 10);
    byDay.set(dayKey, { ts, equity: eq });
  }
  const dayKeys = [...byDay.keys()].sort();
  for (const k of dayKeys) out.push(byDay.get(k)!);
  // Data-quality guard: drop/flag phantom equity points (e.g. the documented
  // 2026-07-07 equity=47,037 snapshot) so curve consumers never see the
  // phantom −53% drawdown. Pure, read-only.
  const { kept } = sanitizeEquityCurve(out);
  return kept;
}

// ─── Fund Manager: News Impact / decision attribution ────────────────────

export type DeployedStrategy = {
  version: string;
  description?: string;
  weight_fundamental: number;
  weight_news: number;
  weight_technical: number;
  buy_threshold: number;
  strong_buy_threshold?: number;
  sell_threshold: number;
  risk_per_trade?: number;
  max_positions?: number;
};

export async function getDeployedStrategyVersion(): Promise<DeployedStrategy | null> {
  const db = await upstream("algo_trading");
  const v = await db.collection("strategy_versions").findOne({ deployed: true }).catch(() => null);
  if (!v) return null;
  return {
    version: String(v.version ?? ""),
    description: v.description,
    weight_fundamental: Number(v.weight_fundamental ?? 0.5),
    weight_news: Number(v.weight_news ?? 0.2),
    weight_technical: Number(v.weight_technical ?? 0.3),
    buy_threshold: Number(v.buy_threshold ?? 0.35),
    strong_buy_threshold: v.strong_buy_threshold != null ? Number(v.strong_buy_threshold) : undefined,
    sell_threshold: Number(v.sell_threshold ?? -0.35),
    risk_per_trade: v.risk_per_trade != null ? Number(v.risk_per_trade) : undefined,
    max_positions: v.max_positions != null ? Number(v.max_positions) : undefined,
  };
}

// Per-day news-sentiment rollup, UTC-day grouped on computed_at.
export type NewsImpactDay = {
  date: string;            // YYYY-MM-DD (UTC)
  tickers: number;
  totalArticles: number;
  avgScore: number;        // decay-weighted aggregate mean
  pos: number;             // tickers with score > 0.1
  neg: number;             // tickers with score < -0.1
  neu: number;             // the rest
};

export async function getNewsImpactDays(days = 14): Promise<NewsImpactDay[]> {
  const db = await upstream("algo_trading");
  const since = new Date(Date.now() - days * 86_400_000);
  const rows = await db.collection("news_scores").aggregate([
    { $match: { computed_at: { $gte: since } } },
    {
      $group: {
        _id: { $dateToString: { format: "%Y-%m-%d", date: "$computed_at" } },
        tickers: { $sum: 1 },
        articles: { $sum: { $ifNull: ["$article_count", 0] } },
        avgScore: { $avg: { $ifNull: ["$score", { $ifNull: ["$compound", "$vader_score"] }] } },
        pos: { $sum: { $cond: [{ $gt: [{ $ifNull: ["$score", 0] }, 0.1] }, 1, 0] } },
        neg: { $sum: { $cond: [{ $lt: [{ $ifNull: ["$score", 0] }, -0.1] }, 1, 0] } },
      },
    },
    { $sort: { _id: -1 } },
  ]).toArray().catch(() => []);
  return (rows as any[]).map((r) => ({
    date: r._id,
    tickers: r.tickers,
    totalArticles: r.articles,
    avgScore: Number(r.avgScore ?? 0),
    pos: r.pos,
    neg: r.neg,
    neu: r.tickers - r.pos - r.neg,
  }));
}

export type NewsScoreDoc = {
  ticker: string;
  score: number;
  articleCount: number;
  source?: string;
  computedAt: string;
  contribution: number;   // score × weight_news (deployed) — set by caller
  articles: { title: string; publishedAt?: string; compound: number; decay: number }[];
};

export async function getNewsScoresForDay(dateStr: string, weightNews = 0.2): Promise<NewsScoreDoc[]> {
  const db = await upstream("algo_trading");
  // UTC day window
  const start = new Date(`${dateStr}T00:00:00.000Z`);
  const end = new Date(start.getTime() + 86_400_000);
  const rows = await db.collection("news_scores")
    .find({ computed_at: { $gte: start, $lt: end } })
    .sort({ score: -1 })
    .toArray()
    .catch(() => []);
  return (rows as any[]).map((r) => {
    const score = Number(r.score ?? r.compound ?? r.vader_score ?? 0);
    return {
      ticker: String(r.ticker ?? ""),
      score,
      articleCount: Number(r.article_count ?? 0),
      source: r.source,
      computedAt: r.computed_at ? new Date(r.computed_at).toISOString() : "",
      contribution: score * weightNews,
      articles: Array.isArray(r.articles)
        ? r.articles.map((a: any) => ({
            title: String(a.title ?? ""),
            publishedAt: a.published_at ? String(a.published_at) : undefined,
            compound: Number(a.compound ?? 0),
            decay: Number(a.decay_weight ?? 0),
          }))
        : [],
    };
  });
}

export type SignalDoc = {
  _id: string;
  ticker: string;
  decision: string;
  side?: string;
  finalScore: number;
  scores: { news: number; fundamental: number; technical: number };
  newsContribution: number;  // scores.news × weight_news
  fundamentalContribution: number;
  technicalContribution: number;
  regime?: string;
  latestClose?: number;
  newsDetail?: { articleCount: number; source?: string };
  social?: {
    svc?: number;
    polarity?: number;
    volumeChange?: number;
    spike?: boolean;
    crowd?: boolean;
  };
  finalScoreBase?: number;
  debate?: {
    consensus?: string;
    dissentLevel?: string;
    avgConfidence?: number;
    votes?: Record<string, string>;
    confidences?: Record<string, number>;
    reasonings?: Record<string, string>;
    riskFlags?: string[];
  };
  marketContext?: Record<string, any>;
  status?: string;
  createdAt: string;
  runId?: string;
};

export async function getSignalsForDay(dateStr: string, weightNews = 0.2, weightFund = 0.5, weightTech = 0.3): Promise<SignalDoc[]> {
  const db = await upstream("algo_trading");
  const start = new Date(`${dateStr}T00:00:00.000Z`);
  const end = new Date(start.getTime() + 86_400_000);
  const rows = await db.collection("signals")
    .find({ createdAt: { $gte: start, $lt: end } })
    .sort({ createdAt: -1 })
    .toArray()
    .catch(() => []);
  return (rows as any[]).map((s) => {
    const sc = s.scores ?? {};
    const news = Number(sc.news ?? 0);
    const fund = Number(sc.fundamental ?? 0);
    const tech = Number(sc.technical ?? 0);
    const d = s.debate ?? {};
    return {
      _id: String(s._id),
      ticker: String(s.ticker ?? ""),
      decision: String(s.decision ?? ""),
      side: s.side,
      finalScore: Number(s.final_score ?? 0),
      finalScoreBase: s.final_score_base != null ? Number(s.final_score_base) : undefined,
      social: s.social ?? undefined,
      scores: { news, fundamental: fund, technical: tech },
      newsContribution: news * weightNews,
      fundamentalContribution: fund * weightFund,
      technicalContribution: tech * weightTech,
      regime: s.regime,
      latestClose: s.latest_close != null ? Number(s.latest_close) : undefined,
      newsDetail: s.news_detail,
      debate: {
        consensus: d.consensus,
        dissentLevel: d.dissent_level,
        avgConfidence: d.avg_confidence != null ? Number(d.avg_confidence) : undefined,
        votes: d.votes,
        confidences: d.confidences,
        reasonings: d.reasonings,
        riskFlags: Array.isArray(d.risk_flags) ? d.risk_flags : undefined,
      },
      marketContext: s.market_context,
      status: s.status,
      createdAt: s.createdAt ? new Date(s.createdAt).toISOString() : "",
      runId: s.run_id,
    };
  });
}

export type RunLogDoc = {
  runId: string;
  status?: string;
  candidatesProcessed: number;
  signalsGenerated: number;
  decisions: Record<string, number>;
  signalTickers: string[];
  elapsedSeconds?: number;
  marketContext?: Record<string, any>;
  createdAt: string;
};

export async function getRunLogsForDay(dateStr: string): Promise<RunLogDoc[]> {
  const db = await upstream("algo_trading");
  const start = new Date(`${dateStr}T00:00:00.000Z`);
  const end = new Date(start.getTime() + 86_400_000);
  const rows = await db.collection("run_logs")
    .find({ createdAt: { $gte: start, $lt: end } })
    .sort({ createdAt: -1 })
    .toArray()
    .catch(() => []);
  return (rows as any[]).map((r) => ({
    runId: String(r.run_id ?? ""),
    status: r.status,
    candidatesProcessed: Number(r.candidates_processed ?? 0),
    signalsGenerated: Number(r.signals_generated ?? 0),
    decisions: r.decisions ?? {},
    signalTickers: Array.isArray(r.signal_tickers) ? r.signal_tickers : [],
    elapsedSeconds: r.elapsed_seconds != null ? Number(r.elapsed_seconds) : undefined,
    marketContext: r.market_context,
    createdAt: r.createdAt ? new Date(r.createdAt).toISOString() : "",
  }));
}

// ─── Fund Manager: Same-Day Round Trips (Day-Trading Detection) ──────────

export type SameDayRoundTrip = {
  date: string; // YYYY-MM-DD
  ticker: string;
  buyShares: number;
  buyPrice: number;
  buyTime: string;
  sellShares: number;
  sellPrice: number;
  sellTime: string;
  realizedPnl: number;
  realizedPnlPct: number;
  durationMinutes: number;
  buyRunId?: string;
  sellRunId?: string;
};

export async function getSameDayRoundTrips(days = 14): Promise<SameDayRoundTrip[]> {
  const db = await upstream("algo_trading");
  const since = new Date(Date.now() - days * 86_400_000);
  const orders = await db.collection("orders")
    .find({
      createdAt: { $gte: since },
      // Fill evidence only: a bare `submitted` doc may be an unfilled GTC
      // limit lingering for days — counting it fabricates round trips.
      $or: [
        { status: { $in: ["filled", "executed", "complete"] } },
        { alpaca_status: { $regex: "fill", $options: "i" } },
        { filled_avg_price: { $gt: 0 } },
      ],
    })
    .sort({ createdAt: 1 })
    .toArray()
    .catch(() => []);

  const etFmt = new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/New_York",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });

  const groups = new Map<string, any[]>();
  // Data-quality guard: deduplicate logical orders by the stable broker-order
  // identity (alpacaOrderId + filledAt) so duplicated docs (2026-05-25/26)
  // count once. Pure, read-only.
  for (const o of dedupeOrders(orders).kept) {
    if (!o.createdAt || !o.ticker) continue;
    const dt = new Date(o.createdAt);
    let dateStr = "";
    try {
      dateStr = etFmt.format(dt);
    } catch {
      dateStr = dt.toISOString().slice(0, 10);
    }
    const key = `${dateStr}:${String(o.ticker).toUpperCase()}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(o);
  }

  const trips: SameDayRoundTrip[] = [];
  for (const [key, ords] of groups.entries()) {
    const [dateStr, ticker] = key.split(":");
    // Synthetic test docs and unfilled orders are never executions.
    const real = ords.filter((o) => !isSyntheticFmOrder(o) && isFilledFmOrder(o));
    const buys = real.filter((o) => String(o.side).toLowerCase() === "buy");
    const sells = real.filter((o) => String(o.side).toLowerCase() === "sell");

    if (buys.length > 0 && sells.length > 0) {
      const b = buys[0];
      const s = sells[sells.length - 1];
      const buyPrice = Number(b.filled_avg_price ?? b.entry_price ?? 0);
      const sellPrice = Number(s.filled_avg_price ?? s.exit_price ?? 0);
      // No fill price on either leg ⇒ unknown PnL. Skipping is honest;
      // falling back to entry_price would fabricate a 0 PnL trip.
      if (!(buyPrice > 0) || !(sellPrice > 0)) continue;
      const buyShares = Number(b.shares ?? b.filled_shares ?? 0);
      const sellShares = Number(s.shares ?? s.filled_shares ?? 0);
      const shares = Math.min(buyShares, sellShares) || buyShares || sellShares;

      const buyTime = b.createdAt ? new Date(b.createdAt).toISOString() : "";
      const sellTime = s.createdAt ? new Date(s.createdAt).toISOString() : "";
      const durMin = buyTime && sellTime ? Math.round((new Date(sellTime).getTime() - new Date(buyTime).getTime()) / 60000) : 0;

      const pnl = (sellPrice - buyPrice) * shares;
      const pnlPct = buyPrice > 0 ? ((sellPrice - buyPrice) / buyPrice) * 100 : 0;

      trips.push({
        date: dateStr,
        ticker,
        buyShares,
        buyPrice,
        buyTime,
        sellShares,
        sellPrice,
        sellTime,
        realizedPnl: pnl,
        realizedPnlPct: pnlPct,
        durationMinutes: durMin,
        buyRunId: b.run_id,
        sellRunId: s.run_id,
      });
    }
  }

  return trips.sort((a, b) => b.date.localeCompare(a.date));
}

// ─── HSI cross-check (HSIFuture) ──────────────────────────────────────────

export async function getHSIMongoSummary() {
  const db = await upstream("HSIFuture");
  const [hsifutures, news, h1, master, aiShort, aiLong] = await Promise.all([
    db.collection("hsifutures").estimatedDocumentCount(),
    db.collection("HSInews").estimatedDocumentCount(),
    db.collection("MHImain.H1").estimatedDocumentCount(),
    db.collection("MHImain.MASTER").find().toArray().catch(() => []),
    db.collection("MHImain.ai.short.settings").find().toArray().catch(() => []),
    db.collection("MHImain.ai.long.settings").find().toArray().catch(() => []),
  ]);
  return { hsifutures, news, h1Bars: h1, master, aiShort, aiLong };
}
