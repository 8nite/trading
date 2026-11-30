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

const parseSymbols = (req: NextApiRequest): string[] => {
  const raw = req.query.symbols ?? req.query.symbol ?? '';
  const joined = Array.isArray(raw) ? raw.join(',') : String(raw);
  return joined
    .split(',')
    .map((s) => s.trim().toUpperCase())
    .filter(Boolean)
    .slice(0, 300);
};

export default function handler(req: NextApiRequest, res: NextApiResponse) {
  const symbols = parseSymbols(req);
  if (symbols.length === 0) {
    res.status(400).json({ error: 'Missing symbols query param (comma-separated).', data: {} });
    return;
  }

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

  const rows = db.prepare(priceQuery).all(...symbols) as { symbol: string; lastPriceDate?: string; lastClose?: number }[];
  const data: Record<string, { lastPriceDate?: string; lastClose?: number }> = {};
  for (const row of rows) data[row.symbol] = { lastPriceDate: row.lastPriceDate, lastClose: row.lastClose };

  const missing = symbols.filter((s) => data[s]?.lastClose === undefined);
  res.status(200).json({ data, missing });
}

