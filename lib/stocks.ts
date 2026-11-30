// Stock Analyst reader. Mongo-first (k8s) with SQLite fallback (dev).
// Server-side only.

import Database from "better-sqlite3";
import path from "path";
import fs from "fs";
import { isMongoConfigured, getDb } from "./mongo";

const SQLITE_PRIMARY = path.join(process.env.HOME || "/home/herbert", "financial-assistance", "stockAnalyst", "data", "stock-analyst.sqlite");
const SQLITE_SECONDARY = path.join(process.env.HOME || "/home/herbert", "financial-assistance", "stockAnalyst", "data", "stocks.db");

function pickDb(): string | null {
  for (const p of [SQLITE_PRIMARY, SQLITE_SECONDARY]) {
    if (fs.existsSync(p)) return p;
  }
  return null;
}

function safeJson(s: string | null | undefined): any {
  if (!s) return null;
  try { return JSON.parse(s); } catch { return null; }
}

// ─── Mongo-first (trading_dashboard.stocks_snapshots, populated by host push) ──

async function mongoStocksSnapshot(): Promise<any | null> {
  if (!isMongoConfigured()) return null;
  try {
    const db = await getDb();
    const doc = await db.collection("stocks_snapshots").find().sort({ _id: -1 }).limit(1).next();
    if (!doc) return null;
    return doc;
  } catch { return null; }
}

export type StocksSummary = {
  totalTickers: number;
  activeTickers: number;
  withQuote: number;
  withAnalysis: number;
  topScore: number | null;
  asOf: string;
  source: string;
};

export async function getStocksSummary(): Promise<StocksSummary> {
  // Mongo-first
  const snap = await mongoStocksSnapshot();
  if (snap?.summary) return { ...defaultSummary(), ...snap.summary, source: snap.summary.source ?? "mongo-snapshot" };
  return getStocksSummaryFromSQLite();
}

function defaultSummary(): StocksSummary {
  return { totalTickers: 0, activeTickers: 0, withQuote: 0, withAnalysis: 0, topScore: null, asOf: "—", source: "—" };
}

async function getStocksSummaryFromSQLite(): Promise<StocksSummary> {
  const dbPath = pickDb();
  if (!dbPath) throw new Error("No stocks SQLite found in ~/financial-assistance/stockAnalyst/data/");
  const db = new Database(dbPath, { readonly: true, fileMustExist: true });

  // New schema: documents(id, type, data, updated_at)
  const isDocs = !!db.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='documents'").get();

  if (isDocs) {
    const totalTickers = (db.prepare("SELECT COUNT(*) as c FROM documents WHERE type='symbols'").get() as any).c;
    const activeTickers = (db.prepare("SELECT COUNT(*) as c FROM documents WHERE type='symbols' AND json_extract(data, '$.active') = 1").get() as any).c;
    const withQuote = (db.prepare("SELECT COUNT(DISTINCT json_extract(data, '$.symbol')) as c FROM documents WHERE type='prices'").get() as any).c;
    const withAnalysis = (db.prepare("SELECT COUNT(DISTINCT json_extract(data, '$.symbol')) as c FROM documents WHERE type='analysis'").get() as any).c;
    const topRow = db.prepare("SELECT MAX(CAST(json_extract(data, '$.score') AS INTEGER)) as s FROM documents WHERE type='analysis'").get() as any;
    const lastUpdate = (db.prepare("SELECT MAX(updated_at) as u FROM documents").get() as any).u;

    db.close();
    return {
      totalTickers,
      activeTickers,
      withQuote,
      withAnalysis,
      topScore: topRow?.s ?? null,
      asOf: lastUpdate ? String(lastUpdate).slice(0, 10) : "—",
      source: "stock-analyst.sqlite (documents)",
    };
  }

  // Legacy fallback: any schema with a 'stocks' table
  db.close();
  return {
    totalTickers: 0,
    activeTickers: 0,
    withQuote: 0,
    withAnalysis: 0,
    topScore: null,
    asOf: "—",
    source: "unknown",
  };
}

export type TopRow = {
  symbol: string;
  score: number;
  sector: string;
  passed: number;
  failed: number;
  updated: string;
};

export async function getTopStocks(opts: { limit?: number; minScore?: number } = {}): Promise<{ rows: TopRow[]; columns: string[] }> {
  const limit = opts.limit ?? 100;
  const minScore = opts.minScore ?? 0;
  // Mongo-first
  const snap = await mongoStocksSnapshot();
  if (snap?.topStocks) {
    const rows: TopRow[] = (snap.topStocks as any[])
      .filter((r) => Number(r.score ?? 0) >= minScore)
      .slice(0, limit)
      .map((r) => ({
        symbol: String(r.symbol ?? "—"),
        score: Number(r.score ?? 0),
        sector: String(r.sector ?? "—"),
        passed: Number(r.passed ?? 0),
        failed: Number(r.failed ?? 0),
        updated: String(r.updated ?? snap._id ?? "—"),
      }));
    return { rows, columns: ["symbol", "score", "sector", "passed", "failed", "updated"] };
  }
  // SQLite fallback
  const dbPath = pickDb();
  if (!dbPath) throw new Error("No stocks SQLite found");
  const db = new Database(dbPath, { readonly: true, fileMustExist: true });

  const isDocs = !!db.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='documents'").get();

  if (!isDocs) {
    db.close();
    return { rows: [], columns: ["symbol", "score", "sector", "passed", "failed", "updated"] };
  }

  const raw = db.prepare(
    `SELECT json_extract(data, '$.symbol') as symbol,
            json_extract(data, '$.score') as score,
            json_extract(data, '$.sector') as sector,
            json_extract(data, '$.passedRules') as passedRules,
            json_extract(data, '$.failedRules') as failedRules,
            updated_at
     FROM documents
     WHERE type='analysis' AND CAST(json_extract(data, '$.score') AS INTEGER) >= ?
     ORDER BY CAST(json_extract(data, '$.score') AS INTEGER) DESC
     LIMIT ?`
  ).all(minScore, limit) as any[];

  const rows: TopRow[] = raw.map((r) => {
    const passedArr = safeJson(r.passedRules);
    const failedArr = safeJson(r.failedRules);
    return {
      symbol: String(r.symbol ?? "—"),
      score: Number(r.score ?? 0),
      sector: String(r.sector ?? "—"),
      passed: Array.isArray(passedArr) ? passedArr.length : 0,
      failed: Array.isArray(failedArr) ? failedArr.length : 0,
      updated: String(r.updated_at ?? "—"),
    };
  });

  db.close();
  return { rows, columns: ["symbol", "score", "sector", "passed", "failed", "updated"] };
}

export type StocksMarketQuote = {
  symbol: string;
  price: number | null;
  previousClose: number | null;
  change: number | null;
  changePct: number | null;
  series: number[];
  asOf: string | null;
  available: boolean;
  reason?: string;
};

export async function getStocksMarketQuotes(symbols: string[], historyDays = 20): Promise<StocksMarketQuote[]> {
  if (symbols.length === 0) return [];
  const out: StocksMarketQuote[] = [];

  // Mongo-first: check if the snapshot has a `marketQuotes` section (from extended push-stocks.sh)
  const snap = await mongoStocksSnapshot();
  if (snap?.marketQuotes) {
    for (const sym of symbols) {
      const mq = (snap.marketQuotes as any)?.[sym];
      if (mq && Array.isArray(mq.series) && mq.series.length >= 2) {
        const series = mq.series as number[];
        const price = series[series.length - 1];
        const previousClose = series[series.length - 2];
        const change = price - previousClose;
        out.push({
          symbol: sym,
          price,
          previousClose,
          change,
          changePct: previousClose !== 0 ? (change / previousClose) * 100 : null,
          series,
          asOf: mq.asOf ?? snap._id ?? null,
          available: true,
        });
      } else if (mq?.close != null) {
        out.push({
          symbol: sym,
          price: Number(mq.close),
          previousClose: mq.previousClose != null ? Number(mq.previousClose) : null,
          change: mq.previousClose != null ? Number(mq.close) - Number(mq.previousClose) : null,
          changePct: mq.previousClose != null && mq.previousClose !== 0
            ? ((Number(mq.close) - Number(mq.previousClose)) / Number(mq.previousClose)) * 100
            : null,
          series: Array.isArray(mq.series) ? mq.series : [Number(mq.close)],
          asOf: mq.asOf ?? snap._id ?? null,
          available: true,
        });
      } else {
        out.push({ symbol: sym, price: null, previousClose: null, change: null, changePct: null, series: [], asOf: null, available: false, reason: "no data" });
      }
    }
    return out;
  }

  // SQLite fallback: query price documents ordered by date DESC
  const dbPath = pickDb();
  if (!dbPath) {
    return symbols.map((sym) => ({ symbol: sym, price: null, previousClose: null, change: null, changePct: null, series: [], asOf: null, available: false, reason: "no sqlite" }));
  }
  const db = new Database(dbPath, { readonly: true, fileMustExist: true });
  const placeholders = symbols.map(() => "?").join(",");
  const raw = db.prepare(
    `SELECT json_extract(data, '$.symbol') as symbol,
            CAST(json_extract(data, '$.close') AS REAL) as close,
            json_extract(data, '$.date') as date
     FROM documents
     WHERE type='prices' AND json_extract(data, '$.symbol') IN (${placeholders})
     ORDER BY json_extract(data, '$.symbol'), json_extract(data, '$.date') DESC`
  ).all(...symbols) as any[];
  db.close();

  // Group by symbol, take `historyDays` most recent per symbol
  const bySym = new Map<string, { close: number; date: string }[]>();
  for (const r of raw) {
    const sym = String(r.symbol);
    if (!sym) continue;
    const arr = bySym.get(sym) ?? [];
    arr.push({ close: Number(r.close ?? 0), date: String(r.date ?? "") });
    bySym.set(sym, arr);
  }

  for (const sym of symbols) {
    const rows = (bySym.get(sym) ?? []).slice(0, historyDays);
    if (rows.length === 0) {
      out.push({ symbol: sym, price: null, previousClose: null, change: null, changePct: null, series: [], asOf: null, available: false, reason: "no price rows" });
      continue;
    }
    const series = rows.map((r) => r.close).reverse(); // ascending for sparkline
    const price = series[series.length - 1];
    const previousClose = series.length >= 2 ? series[series.length - 2] : null;
    const change = previousClose != null ? price - previousClose : null;
    out.push({
      symbol: sym,
      price,
      previousClose,
      change,
      changePct: previousClose != null && previousClose !== 0 ? (change! / previousClose) * 100 : null,
      series,
      asOf: rows[0]?.date ?? null,
      available: true,
    });
  }
  return out;
}

export async function getStocksQuoteMap(symbols: string[]): Promise<Record<string, { close: number; date: string }>> {
  if (symbols.length === 0) return {};
  // Mongo-first
  const snap = await mongoStocksSnapshot();
  if (snap?.quotes) {
    const out: Record<string, { close: number; date: string }> = {};
    const q = snap.quotes;
    for (const sym of symbols) {
      const v = (q as any)?.[sym];
      if (v) out[sym] = { close: Number(v.close ?? 0), date: String(v.date ?? "") };
    }
    return out;
  }
  // SQLite fallback
  const dbPath = pickDb();
  if (!dbPath) return {};
  const db = new Database(dbPath, { readonly: true, fileMustExist: true });
  const placeholders = symbols.map(() => "?").join(",");
  // Pick the most recent price doc per symbol (date DESC) so "latest" is real, not arbitrary.
  const raw = db.prepare(
    `SELECT json_extract(data, '$.symbol') as symbol,
            CAST(json_extract(data, '$.close') AS REAL) as close,
            json_extract(data, '$.date') as date
     FROM documents
     WHERE type='prices' AND json_extract(data, '$.symbol') IN (${placeholders})
     ORDER BY json_extract(data, '$.date') DESC`
  ).all(...symbols) as any[];
  db.close();
  const out: Record<string, { close: number; date: string }> = {};
  for (const r of raw) {
    const sym = String(r.symbol);
    if (sym && out[sym] === undefined) out[sym] = { close: Number(r.close ?? 0), date: String(r.date ?? "") };
  }
  return out;
}
