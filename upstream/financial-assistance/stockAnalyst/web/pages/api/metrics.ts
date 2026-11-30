import type { NextApiRequest, NextApiResponse } from 'next';
import Database from 'better-sqlite3';
import fs from 'fs';
import path from 'path';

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

const ensureIndexes = (dbPath: string) => {
  const db = new Database(dbPath);
  try {
    const hasIndex = db
      .prepare("SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_documents_type_symbol'")
      .get();
    if (!hasIndex) {
      db.exec(`
        CREATE INDEX IF NOT EXISTS idx_documents_type_symbol
          ON documents(type, json_extract(data, '$.symbol'));
      `);
      db.pragma('optimize');
    }

    const hasTickerIndex = db
      .prepare("SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_documents_type_ticker'")
      .get();
    if (!hasTickerIndex) {
      db.exec(`
        CREATE INDEX IF NOT EXISTS idx_documents_type_ticker
          ON documents(type, json_extract(data, '$.ticker'));
      `);
      db.pragma('optimize');
    }

    const hasSymbolDateIndex = db
      .prepare("SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_documents_type_symbol_date'")
      .get();
    if (!hasSymbolDateIndex) {
      db.exec(`
        CREATE INDEX IF NOT EXISTS idx_documents_type_symbol_date
          ON documents(type, json_extract(data, '$.symbol'), json_extract(data, '$.date'));
      `);
      db.pragma('optimize');
    }
  } finally {
    db.close();
  }
};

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

const candidatePaths = [
  resolveFromRepoRoot(process.env.DATA_PATH),
  resolveFromRepoRoot(process.env.DB_PATH),
  path.resolve(process.cwd(), '..', 'data', 'stock-analyst.sqlite'),
  path.resolve(__dirname, '..', '..', '..', '..', 'data', 'stock-analyst.sqlite'),
  path.resolve(__dirname, '..', '..', 'data', 'stock-analyst.sqlite'),
  path.resolve(__dirname, '..', 'data', 'stock-analyst.sqlite'),
]
  .filter(Boolean)
  .flatMap((candidate) => expandCandidate(candidate as string)) as string[];

const dbPath = candidatePaths.find((p) => fs.existsSync(p));
if (!dbPath) {
  throw new Error('Could not locate stock-analyst.sqlite (checked multiple fallback paths)');
}

ensureIndexes(dbPath);

const db = new Database(dbPath, { readonly: true });
db.pragma('busy_timeout = 5000');

type MetricRow = {
  symbol: string;
  name?: string;
  pe?: number;
  beta?: number;
  peg?: number;
  sector?: string;
  industry?: string;
  fetchedAt?: string;
  lastPriceDate?: string;
  lastClose?: number;
  score?: number;
  scoreUpdatedAt?: string;
  suddenDeath?: boolean | number;
  roe?: number;
  eps?: number;
  grossMargin?: number;
  revenue?: number;
  netIncome?: number;
  operatingExpenses?: number;
  cfo?: number;
  cfi?: number;
  cff?: number;
  currentAssets?: number;
  noncurrentAssets?: number;
  currentLiabilities?: number;
  noncurrentLiabilities?: number;
  totalAssets?: number;
  totalStockholdersEquity?: number;
  technicalSignal?: 'bullish' | 'bearish' | 'neutral';
};

type SortKey = 'symbol' | 'score' | 'suddenDeath' | 'pe' | 'beta' | 'peg' | 'fetchedAt' | 'technicalSignal' | 'sector';

export default function handler(req: NextApiRequest, res: NextApiResponse) {
  const page = Math.max(parseInt(String(req.query.page ?? '1'), 10) || 1, 1);
  const pageSize = Math.min(Math.max(parseInt(String(req.query.pageSize ?? '20'), 10) || 20, 1), 200);
  const search = String(req.query.search ?? '').trim().toUpperCase();
  const sort: SortKey = (['symbol', 'score', 'suddenDeath', 'pe', 'beta', 'peg', 'fetchedAt', 'technicalSignal', 'sector'] as SortKey[]).includes(
    req.query.sort as SortKey,
  )
    ? (req.query.sort as SortKey)
    : 'symbol';
  const direction = String(req.query.direction ?? 'asc').toLowerCase() === 'desc' ? 'DESC' : 'ASC';
  const requireFundamentals =
    String(req.query.requireFundamentals ?? '').toLowerCase() === 'true' ||
    String(req.query.requireFundamentals ?? '') === '1';

  const offset = (page - 1) * pageSize;

  const fundamentalsJoin = requireFundamentals
    ? `
      INNER JOIN documents ffilter
        ON ffilter.type = 'fundamentals'
        AND json_extract(ffilter.data, '$.symbol') = json_extract(symdoc.data, '$.ticker')
        AND json_extract(ffilter.data, '$.pe') IS NOT NULL
        AND json_extract(ffilter.data, '$.beta') IS NOT NULL
        AND json_extract(ffilter.data, '$.peg') IS NOT NULL
    `
    : '';

  const symbolsQuery = `
    FROM (
      SELECT json_extract(symdoc.data, '$.ticker') as symbol
      FROM documents symdoc
      ${fundamentalsJoin}
      WHERE symdoc.type = 'symbols'
      AND json_extract(symdoc.data, '$.ticker') IS NOT NULL
      AND COALESCE(json_extract(symdoc.data, '$.active'), 1) = 1
      ${search ? "AND json_extract(symdoc.data, '$.ticker') LIKE ?" : ''}
    ) s
  `;

  const baseQuery = `
    ${symbolsQuery}
    LEFT JOIN documents sym
      ON sym.type = 'symbols'
      AND json_extract(sym.data, '$.ticker') = s.symbol
    LEFT JOIN documents f
      ON f.type = 'fundamentals'
      AND json_extract(f.data, '$.symbol') = s.symbol
    LEFT JOIN documents a
      ON a.type = 'analysis'
      AND json_extract(a.data, '$.symbol') = s.symbol
    LEFT JOIN documents t
      ON t.type = 'technicals'
      AND json_extract(t.data, '$.symbol') = s.symbol
  `;

  const dataQuery = `
    SELECT
      s.symbol as symbol,
      json_extract(sym.data, '$.name') as name,
      json_extract(a.data, '$.score') as score,
      json_extract(a.data, '$.updatedAt') as scoreUpdatedAt,
      json_extract(json_extract(a.data, '$.notes'), '$.suddenDeath') as suddenDeath,
      json_extract(f.data, '$.pe') as pe,
      json_extract(f.data, '$.beta') as beta,
      json_extract(f.data, '$.peg') as peg,
      json_extract(f.data, '$.sector') as sector,
      json_extract(f.data, '$.industry') as industry,
      json_extract(f.data, '$.fetchedAt') as fetchedAt,
      json_extract(t.data, '$.overallSignal') as technicalSignal
    ${baseQuery}
    ORDER BY ${sort} ${direction}
    LIMIT ? OFFSET ?
  `;

  const countQuery = `SELECT COUNT(*) as cnt ${symbolsQuery}`;

  const likeParam = search ? [`%${search}%`] : [];
  const countParams = likeParam;
  const dataParams = search ? [...likeParam, pageSize, offset] : [pageSize, offset];

  const total = (db.prepare(countQuery).get(...countParams) as { cnt: number } | undefined)?.cnt ?? 0;
  const rows = db.prepare(dataQuery).all(...dataParams) as MetricRow[];
  for (const row of rows) {
    if (row.suddenDeath !== undefined) row.suddenDeath = Boolean(row.suddenDeath);
  }

  // Fetch statements for the symbols on this page to expose balance/cashflow/ratio metrics.
  const symbols = rows.map((r) => r.symbol);
  if (symbols.length) {
    const placeholders = symbols.map(() => '?').join(', ');
    const stmtQuery = `
      SELECT data FROM documents
      WHERE type = 'statements'
      AND json_extract(data, '$.symbol') IN (${placeholders})
    `;
    const stmtRows = db.prepare(stmtQuery).all(...symbols) as { data: string }[];
    const stmtMap: Record<string, MetricRow> = {};

    for (const row of stmtRows) {
      const doc = JSON.parse(row.data) as {
        symbol: string;
        metrics: Record<string, Array<number | { year: number; value: number }>>;
      };
      const metrics = doc.metrics || {};
      const last = (arr?: unknown) => {
        if (!Array.isArray(arr) || arr.length === 0) return undefined;
        const sample = arr[0];
        if (typeof sample === 'number') {
          return Number(arr[arr.length - 1]);
        }
        const points = arr as Array<{ year: number; value: number }>;
        let latest: { year: number; value: number } | undefined;
        for (const point of points) {
          if (!point || typeof point.year !== 'number') continue;
          if (!latest || point.year >= latest.year) latest = point;
        }
        return latest ? Number(latest.value) : undefined;
      };
      const target = (stmtMap[doc.symbol] = stmtMap[doc.symbol] || {});

      // Only assign defined values to avoid overwriting previous metrics
      const roe = last(metrics.ROE);
      if (roe !== undefined) target.roe = roe;
      const eps = last(metrics.EPS);
      if (eps !== undefined) target.eps = eps;
      const grossMargin = last(metrics.grossMargin);
      if (grossMargin !== undefined) target.grossMargin = grossMargin;
      const revenue = last(metrics.revenue);
      if (revenue !== undefined) target.revenue = revenue;
      const netIncome = last(metrics.netIncome);
      if (netIncome !== undefined) target.netIncome = netIncome;
      const operatingExpenses = last(metrics.operatingExpenses);
      if (operatingExpenses !== undefined) target.operatingExpenses = operatingExpenses;
      const cfo = last(metrics.CFO);
      if (cfo !== undefined) target.cfo = cfo;
      const cfi = last(metrics.CFI);
      if (cfi !== undefined) target.cfi = cfi;
      const cff = last(metrics.CFF);
      if (cff !== undefined) target.cff = cff;
      const currentAssets = last(metrics.currentAssets);
      if (currentAssets !== undefined) target.currentAssets = currentAssets;
      const noncurrentAssets = last(metrics.noncurrentAssets);
      if (noncurrentAssets !== undefined) target.noncurrentAssets = noncurrentAssets;
      const currentLiabilities = last(metrics.currentLiabilities);
      if (currentLiabilities !== undefined) target.currentLiabilities = currentLiabilities;
      const noncurrentLiabilities = last(metrics.noncurrentLiabilities);
      if (noncurrentLiabilities !== undefined) target.noncurrentLiabilities = noncurrentLiabilities;
      const totalAssets = last(metrics.totalAssets);
      if (totalAssets !== undefined) target.totalAssets = totalAssets;
      const totalStockholdersEquity = last(metrics.totalStockholdersEquity);
      if (totalStockholdersEquity !== undefined) target.totalStockholdersEquity = totalStockholdersEquity;
    }

    for (const row of rows) {
      Object.assign(row, stmtMap[row.symbol]);
    }
  }

  // Fetch last close for symbols on this page only (avoid scanning the full prices corpus).
  if (symbols.length) {
    const placeholders = symbols.map(() => '?').join(', ');
    const priceQuery = `
      SELECT symbol, lastPriceDate, lastClose
      FROM (
        SELECT
          json_extract(data, '$.symbol') as symbol,
          json_extract(data, '$.date') as lastPriceDate,
          json_extract(data, '$.close') as lastClose,
          ROW_NUMBER() OVER (
            PARTITION BY json_extract(data, '$.symbol')
            ORDER BY json_extract(data, '$.date') DESC
          ) as rn
        FROM documents
        WHERE type = 'prices'
        AND json_extract(data, '$.symbol') IN (${placeholders})
      )
      WHERE rn = 1
    `;
    const priceRows = db.prepare(priceQuery).all(...symbols) as { symbol: string; lastPriceDate?: string; lastClose?: number }[];
    const priceMap: Record<string, { lastPriceDate?: string; lastClose?: number }> = {};
    for (const p of priceRows) priceMap[p.symbol] = { lastPriceDate: p.lastPriceDate, lastClose: p.lastClose };
    for (const row of rows) Object.assign(row, priceMap[row.symbol]);
  }

  res.status(200).json({ page, pageSize, total, data: rows });
}
