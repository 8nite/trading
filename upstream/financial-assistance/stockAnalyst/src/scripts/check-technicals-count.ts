
import Database from 'better-sqlite3';
import path from 'path';

const dbPath = path.resolve('data/stock-analyst.sqlite');
const db = new Database(dbPath, { readonly: true });

try {
  const rows = db.prepare("SELECT json_extract(data, '$.symbol') as symbol FROM documents WHERE type='technicals'").all() as { symbol: string }[];
  console.log('Symbols with technicals:', rows.map(r => r.symbol).join(', '));
} catch (e) {
  console.error(e);
} finally {
  db.close();
}
