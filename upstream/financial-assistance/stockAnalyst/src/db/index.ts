import DatabaseConstructor, { Database } from 'better-sqlite3';
import fs from 'fs/promises';
import path from 'path';
import { appConfig } from '../config/index.js';
import { logger } from '../logger/index.js';
import { MemoryCollection } from './memoryCollection.js';

type StoredDoc = {
  id: string;
  type: string;
  data: string;
};

let database: Database | null = null;
let resolvedDbFile: string | null = null;

const resolveDbFile = async () => {
  if (resolvedDbFile) {
    return resolvedDbFile;
  }
  const targetPath = appConfig.dbPath;
  const ext = path.extname(targetPath);
  try {
    const stats = await fs.stat(targetPath);
    if (stats.isDirectory()) {
      const filePath = path.join(targetPath, 'store.sqlite');
      await fs.mkdir(targetPath, { recursive: true });
      logger.warn({ legacyPath: targetPath, sqliteFile: filePath }, 'Legacy PouchDB directory detected; using nested SQLite file');
      resolvedDbFile = filePath;
      return resolvedDbFile;
    }
    await fs.mkdir(path.dirname(targetPath), { recursive: true });
    resolvedDbFile = targetPath;
    return resolvedDbFile;
  } catch (error) {
    const err = error as NodeJS.ErrnoException;
    if (err.code !== 'ENOENT') {
      throw error;
    }
  }

  if (!ext) {
    await fs.mkdir(targetPath, { recursive: true });
    resolvedDbFile = path.join(targetPath, 'store.sqlite');
  } else {
    await fs.mkdir(path.dirname(targetPath), { recursive: true });
    resolvedDbFile = targetPath;
  }
  return resolvedDbFile;
};

const initDb = async () => {
  if (database) {
    return database;
  }
  const dbFile = await resolveDbFile();
  database = new DatabaseConstructor(dbFile);
  database.pragma('journal_mode = WAL');
  // Parallel subjobs + web readers share this file: wait on locks instead of throwing SQLITE_BUSY.
  // 30s (not 5s): the fundamentals job was observed dying on SQLITE_BUSY at
  // 5s while the 3h prices job held a write txn.
  database.pragma('busy_timeout = 30000');
  database.exec(`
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
  logger.debug({ dbPath: dbFile }, 'SQLite document store ready');
  return database;
};

export const getCollection = async <T extends object>(type: string): Promise<MemoryCollection<T>> => {
  const db = await initDb();
  const stmt = db.prepare('SELECT data FROM documents WHERE type = ?');
  const rows = stmt.all(type) as Array<Pick<StoredDoc, 'data'>>;
  const docs = rows.map((row) => JSON.parse(row.data) as T);
  return new MemoryCollection<T>(docs);
};

export const putDoc = async <T extends object>(type: string, id: string, payload: T) => {
  const db = await initDb();
  // SQLITE_BUSY can still escape busy_timeout under parallel-subjob write
  // contention (observed: fundamentals job crashed on metadata write while
  // the prices job held the DB). Retry with backoff instead of failing the
  // whole job over one contended write.
  const maxAttempts = 4;
  for (let attempt = 1; ; attempt += 1) {
    try {
      const stmt = db.prepare(`
        INSERT INTO documents (id, type, data, updated_at)
        VALUES (@id, @type, @data, @updated_at)
        ON CONFLICT(id) DO UPDATE SET
          type = excluded.type,
          data = excluded.data,
          updated_at = excluded.updated_at
      `);
      const info = stmt.run({
        id,
        type,
        data: JSON.stringify(payload),
        updated_at: new Date().toISOString(),
      });
      return info;
    } catch (error) {
      const code = (error as { code?: string }).code;
      if ((code === 'SQLITE_BUSY' || code === 'SQLITE_LOCKED') && attempt < maxAttempts) {
        await new Promise((resolve) => setTimeout(resolve, 250 * 2 ** (attempt - 1)));
        continue;
      }
      logger.error({ error, type, id }, 'Failed to put document');
      throw error;
    }
  }
};

export const closeDb = async () => {
  if (!database) {
    return;
  }
  database.close();
  database = null;
};
