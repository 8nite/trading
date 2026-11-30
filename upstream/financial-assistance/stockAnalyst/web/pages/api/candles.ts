import type { NextApiRequest, NextApiResponse } from 'next';
import Database from 'better-sqlite3';
import fs from 'fs';
import path from 'path';

type Candle = {
  date: string; // YYYY-MM-DD
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
};

type CandlesDoc = {
  symbol: string;
  startDate: string;
  endDate: string;
  fetchedAt: string;
  candles: Candle[];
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

const repoRoot = findRepoRoot();
const resolveFromRepoRoot = (value?: string) => (value ? (path.isAbsolute(value) ? value : path.resolve(repoRoot, value)) : undefined);

const expandCandidate = (candidate: string) => {
  try {
    if (fs.existsSync(candidate) && fs.statSync(candidate).isDirectory()) {
      return [path.join(candidate, 'store.sqlite'), candidate];
    }
  } catch {
    // ignore
  }
  return [candidate];
};

const candidateDbPaths = [
  resolveFromRepoRoot(process.env.DATA_PATH),
  resolveFromRepoRoot(process.env.DB_PATH),
  path.resolve(repoRoot, 'data', 'stock-analyst.sqlite'),
]
  .filter(Boolean)
  .flatMap((candidate) => expandCandidate(candidate as string)) as string[];

const dbPath = candidateDbPaths.find((p) => fs.existsSync(p));
if (!dbPath) {
  throw new Error('Could not locate stock-analyst.sqlite for /api/candles');
}

const ensureIndexes = () => {
  const db = new Database(dbPath);
  try {
    db.exec(`
      CREATE INDEX IF NOT EXISTS idx_documents_type_symbol
        ON documents(type, json_extract(data, '$.symbol'));
    `);
  } finally {
    db.close();
  }
};

ensureIndexes();

const daysAgo = (days: number) => {
  const date = new Date(Date.now() - days * 24 * 60 * 60 * 1000);
  return date.toISOString().slice(0, 10);
};

const isValidSymbol = (symbol: string) => /^[A-Z0-9.-]{1,15}$/.test(symbol);

const CACHE_TTL_MS = 24 * 60 * 60 * 1000;

export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  if (req.method !== 'GET') {
    res.setHeader('Allow', 'GET');
    res.status(405).json({ error: 'Method not allowed' });
    return;
  }

  const symbol = String(req.query.symbol ?? '').trim().toUpperCase();
  if (!symbol || !isValidSymbol(symbol)) {
    res.status(400).json({ error: 'Invalid symbol' });
    return;
  }

  const refresh = String(req.query.refresh ?? '').trim() === '1';
  const id = `candles_daily::${symbol}`;
  const now = Date.now();

  const db = new Database(dbPath);
  try {
    const existing = db
      .prepare('SELECT data, updated_at FROM documents WHERE id = ? AND type = ?')
      .get(id, 'candles_daily') as { data: string; updated_at: string } | undefined;

    if (!refresh && existing?.data && existing.updated_at) {
      const updatedAtMs = Date.parse(existing.updated_at);
      if (!Number.isNaN(updatedAtMs) && now - updatedAtMs < CACHE_TTL_MS) {
        res.status(200).json(JSON.parse(existing.data) as CandlesDoc);
        return;
      }
    }

    const apiKey = process.env.TIINGO_API_KEY || '';
    if (!apiKey) {
      res.status(500).json({ error: 'TIINGO_API_KEY missing' });
      return;
    }

    const startDate = daysAgo(Math.floor(365.25 * 5));
    const url = `https://api.tiingo.com/tiingo/daily/${encodeURIComponent(symbol)}/prices?startDate=${startDate}&resampleFreq=daily&token=${apiKey}`;

    const response = await fetch(url, { signal: AbortSignal.timeout(8000) });
    if (!response.ok) {
      res.status(response.status).json({ error: `Tiingo request failed (${response.status})` });
      return;
    }

    const contentType = response.headers.get('content-type') || '';
    if (!contentType.includes('application/json')) {
      res.status(502).json({ error: 'Tiingo returned non-JSON response' });
      return;
    }

    const json = (await response.json()) as Array<{
      date: string;
      open: number;
      high: number;
      low: number;
      close: number;
      volume?: number;
    }>;

    const candles: Candle[] = Array.isArray(json)
      ? json
          .filter((row) => row && typeof row.date === 'string')
          .map((row) => ({
            date: row.date.slice(0, 10),
            open: Number(row.open),
            high: Number(row.high),
            low: Number(row.low),
            close: Number(row.close),
            volume: row.volume == null ? undefined : Number(row.volume),
          }))
          .filter((c) => Number.isFinite(c.open) && Number.isFinite(c.high) && Number.isFinite(c.low) && Number.isFinite(c.close))
          .sort((a, b) => a.date.localeCompare(b.date))
      : [];

    const fetchedAt = new Date().toISOString();
    const doc: CandlesDoc = {
      symbol,
      startDate,
      endDate: candles.length ? candles[candles.length - 1].date : startDate,
      fetchedAt,
      candles,
    };

    db.prepare(`
      INSERT INTO documents (id, type, data, updated_at)
      VALUES (@id, @type, @data, @updated_at)
      ON CONFLICT(id) DO UPDATE SET
        type = excluded.type,
        data = excluded.data,
        updated_at = excluded.updated_at
    `).run({
      id,
      type: 'candles_daily',
      data: JSON.stringify(doc),
      updated_at: fetchedAt,
    });

    res.status(200).json(doc);
  } catch (error) {
    res.status(500).json({ error: (error as Error).message || 'Unknown error' });
  } finally {
    db.close();
  }
}

