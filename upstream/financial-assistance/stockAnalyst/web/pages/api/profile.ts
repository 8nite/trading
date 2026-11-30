import type { NextApiRequest, NextApiResponse } from 'next';
import Database from 'better-sqlite3';
import fs from 'fs';
import path from 'path';

type ProfilePayload = {
  symbol: string;
  name?: string;
  sector?: string;
  industry?: string;
  source: 'db' | 'fmp' | 'alphavantage' | 'none';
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

let cachedDb: Database.Database | null = null;

const getDb = () => {
  if (cachedDb) return cachedDb;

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
  if (!dbPath) return null;
  cachedDb = new Database(dbPath, { readonly: true });
  return cachedDb;
};

const fromDb = (symbol: string): Omit<ProfilePayload, 'source'> => {
  const db = getDb();
  if (!db) return { symbol };
  const sym = db
    .prepare("SELECT json_extract(data, '$.name') as name FROM documents WHERE type='symbols' AND json_extract(data,'$.ticker')=? LIMIT 1")
    .get(symbol) as { name?: string } | undefined;
  const fund = db
    .prepare(
      "SELECT json_extract(data,'$.sector') as sector, json_extract(data,'$.industry') as industry FROM documents WHERE type='fundamentals' AND json_extract(data,'$.symbol')=? LIMIT 1",
    )
    .get(symbol) as { sector?: string; industry?: string } | undefined;

  const name = typeof sym?.name === 'string' && sym.name.trim() ? sym.name.trim() : undefined;
  const sector = typeof fund?.sector === 'string' && fund.sector.trim() ? fund.sector.trim() : undefined;
  const industry = typeof fund?.industry === 'string' && fund.industry.trim() ? fund.industry.trim() : undefined;
  return { symbol, name, sector, industry };
};

const trimOrUndefined = (value: unknown) => (typeof value === 'string' && value.trim() ? value.trim() : undefined);

export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  const symbolRaw = String(req.query.symbol ?? '').trim().toUpperCase();
  if (!symbolRaw) {
    res.status(400).json({ error: 'Missing symbol' });
    return;
  }
  if (!/^[A-Z0-9.-]{1,10}$/.test(symbolRaw)) {
    res.status(400).json({ error: 'Invalid symbol' });
    return;
  }

  const base = fromDb(symbolRaw);
  if (base.name || base.sector || base.industry) {
    res.status(200).json({ ...base, source: 'db' } satisfies ProfilePayload);
    return;
  }

  const fmpKey = process.env.FMP_API_KEY;
  if (fmpKey) {
    try {
      const url = `https://financialmodelingprep.com/api/v3/profile/${encodeURIComponent(symbolRaw)}?apikey=${encodeURIComponent(fmpKey)}`;
      const r = await fetch(url, { signal: AbortSignal.timeout(8000) });
      const json = (await r.json()) as unknown;
      const first = Array.isArray(json) ? (json[0] as any) : null;
      const payload: ProfilePayload = {
        symbol: symbolRaw,
        name: trimOrUndefined(first?.companyName),
        sector: trimOrUndefined(first?.sector),
        industry: trimOrUndefined(first?.industry),
        source: 'fmp',
      };
      res.status(200).json(payload);
      return;
    } catch {
      // fall through
    }
  }

  const avKey = process.env.ALPHA_VANTAGE_KEY;
  if (avKey) {
    try {
      const url = new URL('https://www.alphavantage.co/query');
      url.searchParams.set('function', 'OVERVIEW');
      url.searchParams.set('symbol', symbolRaw);
      url.searchParams.set('apikey', avKey);
      const r = await fetch(url.toString(), { signal: AbortSignal.timeout(8000) });
      const json = (await r.json()) as any;
      const payload: ProfilePayload = {
        symbol: symbolRaw,
        name: trimOrUndefined(json?.Name),
        sector: trimOrUndefined(json?.Sector),
        industry: trimOrUndefined(json?.Industry),
        source: 'alphavantage',
      };
      res.status(200).json(payload);
      return;
    } catch {
      // fall through
    }
  }

  res.status(200).json({ symbol: symbolRaw, source: 'none' } satisfies ProfilePayload);
}
