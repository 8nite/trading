import type { NextApiRequest, NextApiResponse } from 'next';
import Database from 'better-sqlite3';
import fs from 'fs';
import path from 'path';
import { buildEventLabResponse, type EventLabResponse, type EventLabUniverseRow } from '../../lib/eventLab';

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

const ensureIndexes = (dbPath: string) => {
  const db = new Database(dbPath);
  try {
    db.exec(`
      CREATE INDEX IF NOT EXISTS idx_documents_type_symbol
        ON documents(type, json_extract(data, '$.symbol'));

      CREATE INDEX IF NOT EXISTS idx_documents_type_ticker
        ON documents(type, json_extract(data, '$.ticker'));

      CREATE INDEX IF NOT EXISTS idx_documents_type_symbol_date
        ON documents(type, json_extract(data, '$.symbol'), json_extract(data, '$.date'));
    `);
    db.pragma('optimize');
  } finally {
    db.close();
  }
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

const dbPath = candidatePaths.find((candidate) => fs.existsSync(candidate));
if (!dbPath) {
  throw new Error('Could not locate stock-analyst.sqlite (checked multiple fallback paths)');
}

ensureIndexes(dbPath);
const db = new Database(dbPath, { readonly: true });

type RequestBody = {
  narrative?: unknown;
  focusTickers?: unknown;
  maxIdeas?: unknown;
};

const coerceTickerList = (value: unknown) => {
  const raw = Array.isArray(value) ? value.join(',') : String(value ?? '');
  return Array.from(
    new Set(
      raw
        .split(',')
        .map((item) => item.trim().toUpperCase())
        .filter((item) => /^[A-Z0-9.-]{1,10}$/.test(item)),
    ),
  ).slice(0, 40);
};

const coerceMaxIdeas = (value: unknown) => {
  const parsed = Number.parseInt(String(value ?? '6'), 10);
  if (!Number.isFinite(parsed)) return 6;
  return Math.min(Math.max(parsed, 3), 12);
};

const baseSelect = `
  SELECT
    json_extract(sym.data, '$.ticker') as symbol,
    json_extract(sym.data, '$.name') as name,
    json_extract(f.data, '$.sector') as sector,
    json_extract(f.data, '$.industry') as industry,
    cast(json_extract(f.data, '$.pe') as real) as pe,
    cast(json_extract(f.data, '$.beta') as real) as beta,
    cast(json_extract(f.data, '$.peg') as real) as peg,
    cast(json_extract(a.data, '$.score') as real) as analysisScore,
    cast(json_extract(json_extract(a.data, '$.notes'), '$.suddenDeath') as integer) as suddenDeath,
    json_extract(t.data, '$.overallSignal') as technicalSignal,
    (
      SELECT cast(json_extract(p.data, '$.close') as real)
      FROM documents p
      WHERE p.type = 'prices'
      AND json_extract(p.data, '$.symbol') = json_extract(sym.data, '$.ticker')
      ORDER BY json_extract(p.data, '$.date') DESC
      LIMIT 1
    ) as lastClose,
    (
      SELECT json_extract(p.data, '$.date')
      FROM documents p
      WHERE p.type = 'prices'
      AND json_extract(p.data, '$.symbol') = json_extract(sym.data, '$.ticker')
      ORDER BY json_extract(p.data, '$.date') DESC
      LIMIT 1
    ) as lastPriceDate
  FROM documents sym
  LEFT JOIN documents f
    ON f.type = 'fundamentals'
    AND json_extract(f.data, '$.symbol') = json_extract(sym.data, '$.ticker')
  LEFT JOIN documents a
    ON a.type = 'analysis'
    AND json_extract(a.data, '$.symbol') = json_extract(sym.data, '$.ticker')
  LEFT JOIN documents t
    ON t.type = 'technicals'
    AND json_extract(t.data, '$.symbol') = json_extract(sym.data, '$.ticker')
  WHERE sym.type = 'symbols'
  AND COALESCE(json_extract(sym.data, '$.active'), 1) = 1
`;

const fetchFocusRows = (symbols: string[]) => {
  if (symbols.length === 0) return [];
  const placeholders = symbols.map(() => '?').join(', ');
  const rows = db
    .prepare(
      `
        ${baseSelect}
        AND json_extract(sym.data, '$.ticker') IN (${placeholders})
      `,
    )
    .all(...symbols) as EventLabUniverseRow[];
  return rows.map((row) => ({ ...row, suddenDeath: Boolean(row.suddenDeath) }));
};

const fetchScanRows = (limit: number) => {
  const rows = db
    .prepare(
      `
        ${baseSelect}
        AND json_extract(a.data, '$.score') IS NOT NULL
        AND COALESCE(cast(json_extract(json_extract(a.data, '$.notes'), '$.suddenDeath') as integer), 0) = 0
        ORDER BY cast(json_extract(a.data, '$.score') as real) DESC
        LIMIT ?
      `,
    )
    .all(limit) as EventLabUniverseRow[];
  return rows.map((row) => ({ ...row, suddenDeath: Boolean(row.suddenDeath) }));
};

export default function handler(req: NextApiRequest, res: NextApiResponse<EventLabResponse | { error: string }>) {
  if (req.method !== 'POST') {
    res.setHeader('Allow', 'POST');
    res.status(405).json({ error: 'Method not allowed' });
    return;
  }

  const body = (req.body ?? {}) as RequestBody;
  const narrative = String(body.narrative ?? '').trim();
  if (narrative.length < 12) {
    res.status(400).json({ error: 'Narrative must be at least 12 characters.' });
    return;
  }

  const focusSymbols = coerceTickerList(body.focusTickers);
  const maxIdeas = coerceMaxIdeas(body.maxIdeas);

  const rows = focusSymbols.length > 0 ? fetchFocusRows(focusSymbols) : fetchScanRows(300);
  const foundSymbols = new Set(rows.map((row) => row.symbol));
  const missingSymbols = focusSymbols.filter((symbol) => !foundSymbols.has(symbol));
  const filteredRows = rows.filter((row) => !row.suddenDeath);

  if (filteredRows.length === 0) {
    res.status(404).json({ error: 'No matching symbols were found in the local dataset.' });
    return;
  }

  const payload = buildEventLabResponse(narrative, filteredRows, focusSymbols, missingSymbols, maxIdeas);
  res.status(200).json(payload);
}
