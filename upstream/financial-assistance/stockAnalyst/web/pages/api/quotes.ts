import type { NextApiRequest, NextApiResponse } from 'next';
import { config as loadEnv } from 'dotenv';
import fs from 'fs';
import path from 'path';

type Quote = { last: number; date?: string; time?: string; source: 'stooq' | 'tiingo' | 'twelvedata' | 'nasdaq' };

type QuoteResponse = {
  data: Record<string, Quote>;
  missing: string[];
  asOf: string;
};

const parseSymbols = (req: NextApiRequest): string[] => {
  const raw = req.query.symbols ?? req.query.symbol ?? '';
  const joined = Array.isArray(raw) ? raw.join(',') : String(raw);
  return joined
    .split(',')
    .map((s) => s.trim().toUpperCase())
    .filter(Boolean)
    .slice(0, 100);
};

const findRepoRoot = () => {
  let currentDir = process.cwd();
  for (let i = 0; i < 10; i += 1) {
    if (fs.existsSync(path.join(currentDir, 'src')) && fs.existsSync(path.join(currentDir, 'web'))) {
      return currentDir;
    }
    const parentDir = path.dirname(currentDir);
    if (parentDir === currentDir) break;
    currentDir = parentDir;
  }
  return process.cwd();
};

const ensureEnvLoaded = () => {
  const g = globalThis as unknown as { __webEnvLoaded?: boolean };
  if (g.__webEnvLoaded) return;
  g.__webEnvLoaded = true;
  const envPath = path.join(findRepoRoot(), '.env');
  if (fs.existsSync(envPath)) {
    loadEnv({ path: envPath });
  }
};

ensureEnvLoaded();

const toStooqSymbol = (symbol: string) => {
  const s = symbol.trim().toLowerCase().replaceAll('.', '-');
  if (!s) return s;
  if (s.endsWith('.us')) return s;
  return `${s}.us`;
};

type CacheEntry = { fetchedAtMs: number; quote: Quote };
const cacheTtlMs = 60_000;
const getCache = (): Map<string, CacheEntry> => {
  const g = globalThis as unknown as { __stooqQuoteCache?: Map<string, CacheEntry> };
  if (!g.__stooqQuoteCache) g.__stooqQuoteCache = new Map();
  return g.__stooqQuoteCache;
};

const parseStooqCsv = (csv: string): Quote | null => {
  const lines = csv.trim().split('\n');
  if (lines.length < 2) return null;
  const parts = lines[1]?.trim().split(',') ?? [];
  if (parts.length < 4) return null;
  const date = parts[1];
  const time = parts[2];
  const closeStr = parts[3];
  if (!closeStr || closeStr === 'N/D') return null;
  const last = Number(closeStr);
  if (!Number.isFinite(last) || last <= 0) return null;
  return { last, date: date && date !== 'N/D' ? date : undefined, time: time && time !== 'N/D' ? time : undefined, source: 'stooq' };
};

const fetchStooqQuote = async (symbol: string): Promise<Quote | null> => {
  const url = `https://stooq.com/q/l/?s=${encodeURIComponent(toStooqSymbol(symbol))}&f=sd2t2c&h&e=csv`;
  const res = await fetch(url, { headers: { 'user-agent': 'stock-analyst-paper/1.0' }, signal: AbortSignal.timeout(8000) });
  if (!res.ok) return null;
  const csv = await res.text();
  return parseStooqCsv(csv);
};

type TiingoPriceRow = { date: string; close?: number; adjClose?: number };

type NasdaqQuoteResponse = {
  data?: {
    primaryData?: { lastSalePrice?: string };
    secondaryData?: { lastSalePrice?: string };
  };
};

const getTwelveDataKey = () =>
  process.env.TWELVEDATA_API_KEY?.trim() || process.env.NEXT_PUBLIC_TWELVEDATA_API_KEY?.trim() || '';

const parseTwelvePrice = (value: unknown): number | null => {
  const num = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(num) && num > 0 ? num : null;
};

const parseNasdaqPrice = (value?: string): number | null => {
  if (!value) return null;
  const normalized = value.replace(/[^0-9.\-]/g, '');
  const num = Number(normalized);
  return Number.isFinite(num) && num > 0 ? num : null;
};

const fetchTiingoQuote = async (symbol: string): Promise<Quote | null> => {
  const token = process.env.TIINGO_API_KEY?.trim();
  if (!token) return null;
  const startDate = new Date(Date.now() - 7 * 24 * 60 * 60 * 1000).toISOString().slice(0, 10);
  const url = `https://api.tiingo.com/tiingo/daily/${encodeURIComponent(symbol)}/prices?startDate=${startDate}&token=${token}`;
  const res = await fetch(url, { headers: { 'user-agent': 'stock-analyst-paper/1.0' }, signal: AbortSignal.timeout(8000) });
  if (!res.ok) return null;
  const contentType = res.headers.get('content-type') || '';
  if (!contentType.includes('application/json')) return null;
  const json = (await res.json()) as TiingoPriceRow[];
  if (!Array.isArray(json) || json.length === 0) return null;
  const row = json[json.length - 1];
  const last = Number(row.close ?? row.adjClose);
  if (!Number.isFinite(last) || last <= 0) return null;
  return { last, date: row.date?.slice(0, 10), source: 'tiingo' };
};

const fetchNasdaqQuote = async (symbol: string): Promise<Quote | null> => {
  const url = `https://api.nasdaq.com/api/quote/${encodeURIComponent(symbol)}/info?assetclass=stocks`;
  const res = await fetch(url, {
    headers: {
      'user-agent': 'Mozilla/5.0 (stock-analyst-paper)',
      accept: 'application/json',
    },
    signal: AbortSignal.timeout(8000),
  });
  if (!res.ok) return null;
  const json = (await res.json()) as NasdaqQuoteResponse;
  const primary = parseNasdaqPrice(json?.data?.primaryData?.lastSalePrice);
  const secondary = parseNasdaqPrice(json?.data?.secondaryData?.lastSalePrice);
  const last = primary ?? secondary;
  if (!last) return null;
  return { last, source: 'nasdaq' };
};

const fetchTwelveDataBatch = async (symbols: string[]): Promise<Record<string, Quote>> => {
  const token = getTwelveDataKey();
  if (!token) return {};
  const unique = Array.from(new Set(symbols.map((s) => s.trim().toUpperCase()).filter(Boolean)));
  if (!unique.length) return {};

  const out: Record<string, Quote> = {};
  const date = new Date().toISOString().slice(0, 10);
  for (let i = 0; i < unique.length; i += 50) {
    const batch = unique.slice(i, i + 50);
    const url = new URL('https://api.twelvedata.com/price');
    url.searchParams.set('symbol', batch.join(','));
    url.searchParams.set('apikey', token);
    try {
      const res = await fetch(url.toString(), { headers: { 'user-agent': 'stock-analyst-paper/1.0' }, signal: AbortSignal.timeout(8000) });
      if (!res.ok) continue;
      const json = (await res.json()) as Record<string, { price?: string | number }> & { price?: string | number; code?: number };
      if (json && typeof json === 'object' && 'code' in json && json.code) continue;

      if (json && typeof json === 'object' && 'price' in json) {
        const last = parseTwelvePrice(json.price);
        if (last && batch[0]) out[batch[0]] = { last, date, source: 'twelvedata' };
        continue;
      }

      for (const symbol of batch) {
        const entry = json?.[symbol];
        const last = parseTwelvePrice(entry?.price);
        if (!last) continue;
        out[symbol] = { last, date, source: 'twelvedata' };
      }
    } catch {
      // ignore batch errors
    }
  }

  return out;
};

const mapLimit = async <T, R>(items: T[], limit: number, fn: (item: T) => Promise<R>): Promise<R[]> => {
  const results: R[] = new Array(items.length);
  let nextIndex = 0;
  const workers = Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (true) {
      const i = nextIndex++;
      if (i >= items.length) return;
      results[i] = await fn(items[i] as T);
    }
  });
  await Promise.all(workers);
  return results;
};

export default async function handler(req: NextApiRequest, res: NextApiResponse<QuoteResponse | { error: string }>) {
  const symbols = parseSymbols(req);
  if (!symbols.length) {
    res.status(400).json({ error: 'Missing symbols query param (comma-separated).' });
    return;
  }

  const cache = getCache();
  const now = Date.now();

  const data: Record<string, Quote> = {};
  const toFetch: string[] = [];

  for (const s of symbols) {
    const cached = cache.get(s);
    if (cached && now - cached.fetchedAtMs < cacheTtlMs) {
      data[s] = cached.quote;
    } else {
      toFetch.push(s);
    }
  }

  const fetched = await mapLimit(toFetch, 6, async (s) => {
    try {
      const q = (await fetchStooqQuote(s)) ?? (await fetchTiingoQuote(s));
      if (!q) return { symbol: s, quote: null as Quote | null };
      cache.set(s, { fetchedAtMs: Date.now(), quote: q });
      return { symbol: s, quote: q };
    } catch {
      return { symbol: s, quote: null as Quote | null };
    }
  });

  for (const item of fetched) {
    if (item.quote) data[item.symbol] = item.quote;
  }

  const missing = symbols.filter((s) => !data[s]);

  if (missing.length) {
    const nasdaqFetched = await mapLimit(missing, 4, async (s) => {
      try {
        const q = await fetchNasdaqQuote(s);
        return { symbol: s, quote: q };
      } catch {
        return { symbol: s, quote: null as Quote | null };
      }
    });
    for (const item of nasdaqFetched) {
      if (item.quote) {
        data[item.symbol] = item.quote;
        cache.set(item.symbol, { fetchedAtMs: Date.now(), quote: item.quote });
      }
    }
  }

  const missingAfterNasdaq = symbols.filter((s) => !data[s]);

  if (missingAfterNasdaq.length) {
    const twelveData = await fetchTwelveDataBatch(missingAfterNasdaq.slice(0, 8));
    for (const [symbol, quote] of Object.entries(twelveData)) {
      data[symbol] = quote;
      cache.set(symbol, { fetchedAtMs: Date.now(), quote });
    }
  }

  const missingFinal = symbols.filter((s) => !data[s]);
  // NOTE: quotes are intentionally NOT persisted to the DB. A previous
  // version wrote synthetic O=H=L=C/volume-0 candles into the shared
  // `prices` docs, corrupting the monthly series the analysis scorer reads
  // (fake momentum + clobbered closes). The 60s in-memory cache above is the
  // only cache.
  res.status(200).json({ data, missing: missingFinal, asOf: new Date().toISOString() });
}
