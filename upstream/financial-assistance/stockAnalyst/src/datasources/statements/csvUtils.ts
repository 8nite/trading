import fs from 'fs/promises';
import path from 'path';
import { MetricPoint, SymbolRecord } from '../../types/stocks.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';

const logger = createLogger({ provider: 'csv-statement' });

const sanitize = (text: string) =>
  text
    .replace(/"([^"\\]*(?:\\.[^"\\]*)*)"/g, (_, inner: string) => inner.replace(/,/g, ''))
    .replace(/"/g, '')
    .trim();

const extractYears = (content: string): number[] => {
  const header = content.split('\n')[0] ?? '';
  const matches = header.match(/\b(19|20)\d{2}\b/g) ?? [];
  return matches.map((value) => Number(value)).filter((value) => Number.isFinite(value));
};

export const splitSeries = (raw: string, years?: number[]): MetricPoint[] => {
  const sanitized = sanitize(raw);
  const parts = sanitized.split(',');
  const values = parts
    .map((part) => part.trim())
    .filter((part) => part.length > 0)
    .map((part) => {
      const parsed = Number(part);
      // Return null for invalid values instead of defaulting to 0
      return Number.isFinite(parsed) ? parsed : null;
    })
    .filter((v): v is number => v !== null); // Remove null values

  // Keep oldest-first order (don't reverse)
  // CSV headers typically have years like: "2020, 2021, 2022" (oldest to newest)
  if (years && years.length === values.length) {
    return values.map((value, index) => ({ year: years[index] ?? 0, value }));
  }
  return values.map((value) => ({ year: 0, value }));
};

const candidateNames = (symbol: SymbolRecord, type: string) => {
  const safeSymbol = symbol.ticker.toUpperCase();
  const safeExchange = symbol.exchange?.toUpperCase();
  const names = [
    `${safeSymbol}-${type}.csv`,
    `${safeSymbol}_${type}.csv`,
    `${safeSymbol}${type}.csv`,
    `${safeSymbol}.${type}.csv`,
  ];
  if (safeExchange) {
    names.unshift(`${safeExchange},${safeSymbol},${type}.csv`);
    names.unshift(path.join(safeExchange, `${safeSymbol}-${type}.csv`));
  }
  return names;
};

export const readStatementCsv = async (symbol: SymbolRecord, type: string): Promise<string | null> => {
  for (const name of candidateNames(symbol, type)) {
    const filePath = path.join(appConfig.statementsCsvDir, name);
    try {
      const content = await fs.readFile(filePath, 'utf-8');
      logger.debug({ symbol: symbol.ticker, filePath }, 'Loaded statement CSV');
      return content;
    } catch {
      continue;
    }
  }
  logger.warn({ symbol: symbol.ticker, type }, 'Statement CSV not found');
  return null;
};

export const extractSeries = (content: string, pattern: RegExp): MetricPoint[] => {
  const match = pattern.exec(content);
  if (!match || match.length < 2) {
    return [];
  }
  const years = extractYears(content);
  return splitSeries(match[1] ?? '', years.length ? years : undefined);
};
