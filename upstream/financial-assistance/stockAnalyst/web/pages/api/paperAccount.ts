import type { NextApiRequest, NextApiResponse } from 'next';
import Database from 'better-sqlite3';
import fs from 'fs';
import path from 'path';
import { createDefaultAccount, PaperTradeAccount } from '../../lib/paperTrade';

const PAPER_ID = 'paper-account::default';
const PAPER_TYPE = 'paper-account';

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

const ensureSchema = (db: Database.Database) => {
  db.exec(`
    CREATE TABLE IF NOT EXISTS documents (
      id TEXT PRIMARY KEY,
      type TEXT NOT NULL,
      data TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_documents_type ON documents(type);
    CREATE INDEX IF NOT EXISTS idx_documents_type_symbol
      ON documents(type, json_extract(data, '$.symbol'));
  `);
};

const db = new Database(dbPath);
ensureSchema(db);

const parseAccount = (input: unknown): PaperTradeAccount | null => {
  if (!input || typeof input !== 'object') return null;
  const account = input as Partial<PaperTradeAccount>;
  if (account.version !== 1) return null;
  if (typeof account.startingCash !== 'number' || typeof account.cash !== 'number') return null;
  if (!account.positions || typeof account.positions !== 'object') return null;
  if (!Array.isArray(account.trades)) return null;
  return {
    version: 1,
    startingCash: account.startingCash,
    cash: account.cash,
    positions: account.positions as PaperTradeAccount['positions'],
    trades: account.trades as PaperTradeAccount['trades'],
    updatedAt: typeof account.updatedAt === 'string' ? account.updatedAt : new Date().toISOString(),
  };
};

export default function handler(req: NextApiRequest, res: NextApiResponse) {
  if (req.method === 'GET') {
    const row = db.prepare('SELECT data FROM documents WHERE id = ? AND type = ?').get(PAPER_ID, PAPER_TYPE) as
      | { data: string }
      | undefined;
    if (!row) {
      res.status(200).json({ data: createDefaultAccount() });
      return;
    }
    try {
      const parsed = JSON.parse(row.data) as PaperTradeAccount;
      res.status(200).json({ data: parsed });
    } catch {
      res.status(200).json({ data: createDefaultAccount() });
    }
    return;
  }

  if (req.method === 'POST') {
    const payload = typeof req.body === 'string' ? JSON.parse(req.body) : req.body;
    const account = parseAccount(payload);
    if (!account) {
      res.status(400).json({ error: 'Invalid paper account payload.' });
      return;
    }
    const next: PaperTradeAccount = { ...account, updatedAt: new Date().toISOString() };
    const stmt = db.prepare(`
      INSERT INTO documents (id, type, data, updated_at)
      VALUES (@id, @type, @data, @updated_at)
      ON CONFLICT(id) DO UPDATE SET
        type = excluded.type,
        data = excluded.data,
        updated_at = excluded.updated_at
    `);
    stmt.run({
      id: PAPER_ID,
      type: PAPER_TYPE,
      data: JSON.stringify(next),
      updated_at: next.updatedAt,
    });
    res.status(200).json({ data: next });
    return;
  }

  res.setHeader('Allow', 'GET, POST');
  res.status(405).end('Method Not Allowed');
}
