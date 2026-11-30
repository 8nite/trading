import { getCollection, putDoc } from './index.js';
import {
  AnalysisRecord,
  FundamentalsRecord,
  PriceCandle,
  StatementRecord,
  SymbolRecord,
  TechnicalAnalysisRecord,
} from '../types/stocks.js';
import { createLogger } from '../logger/index.js';

const logger = createLogger({ service: 'repositories' });

const symbolDocId = (ticker: string) => `symbols::${ticker}`;
const priceDocId = (symbol: string, date: string) => `prices::${symbol}::${date}`;
const fundamentalsDocId = (symbol: string) => `fundamentals::${symbol}`;
const analysisDocId = (symbol: string) => `analysis::${symbol}`;
const statementDocId = (symbol: string, kind: StatementRecord['kind']) => `statements::${symbol}::${kind}`;

/**
 * Validates that a price candle has finite numeric values.
 * Returns true if valid, false if any required numeric field is NaN or Infinity.
 */
const validatePriceCandle = (record: PriceCandle): boolean => {
  const fields = ['open', 'high', 'low', 'close'] as const;
  for (const field of fields) {
    if (!Number.isFinite(record[field])) {
      return false;
    }
  }
  return true;
};

/**
 * Drops invalid entries from statement metric series in place.
 * A single null/NaN year used to reject the entire statement (all metrics,
 * all years) and trigger exponential backoff — parking the symbol for up to
 * 30 days over one bad data point. Returns the number of points removed.
 */
const sanitizeStatementMetrics = (record: StatementRecord): number => {
  let removed = 0;
  for (const [key, values] of Object.entries(record.metrics)) {
    if (!Array.isArray(values)) continue;
    const kept = values.filter((item) => {
      if (item === null || item === undefined) {
        removed += 1;
        return false;
      }
      if (typeof item === 'object' && 'value' in item) {
        if (!Number.isFinite(item.value)) {
          removed += 1;
          return false;
        }
        return true;
      }
      if (typeof item === 'number' && !Number.isFinite(item)) {
        removed += 1;
        return false;
      }
      return true;
    });
    (record.metrics as Record<string, unknown[]>)[key] = kept;
    if (kept.length === 0) {
      delete (record.metrics as Record<string, unknown>)[key];
    }
  }
  return removed;
};

export const getSymbolCollection = async () => getCollection<SymbolRecord>('symbols');
export const getPricesCollection = async () => getCollection<PriceCandle>('prices');
export const getFundamentalsCollection = async () => getCollection<FundamentalsRecord>('fundamentals');
export const getAnalysisCollection = async () => getCollection<AnalysisRecord>('analysis');
export const getStatementsCollection = async () => getCollection<StatementRecord>('statements');

export const upsertSymbol = async (record: SymbolRecord) => {
  await putDoc('symbols', symbolDocId(record.ticker), record);
  return record;
};

export const upsertPrice = async (record: PriceCandle) => {
  // Skip (don't throw): one bad candle used to discard the whole symbol via
  // Promise.all in historicalSyncService and back off a 99%-good ticker.
  if (!validatePriceCandle(record)) {
    logger.warn({ symbol: record.symbol, date: record.date }, 'Skipping invalid price candle');
    return null;
  }
  await putDoc('prices', priceDocId(record.symbol, record.date), record);
  return record;
};

export const upsertFundamental = async (record: FundamentalsRecord) => {
  // Merge strategy: preserve existing fields, only update non-null/non-undefined new values
  const collection = await getFundamentalsCollection();
  const existing = collection.findOne({ symbol: record.symbol });
  
  if (existing) {
    // Merge: start with existing, overlay new non-null values
    const merged: FundamentalsRecord = { ...existing };
    for (const [key, value] of Object.entries(record)) {
      if (value !== undefined && value !== null) {
        (merged as any)[key] = value;
      }
    }
    await putDoc('fundamentals', fundamentalsDocId(record.symbol), merged);
    return merged;
  }
  
  await putDoc('fundamentals', fundamentalsDocId(record.symbol), record);
  return record;
};

export const upsertAnalysis = async (record: AnalysisRecord) => {
  await putDoc('analysis', analysisDocId(record.symbol), record);
  return record;
};

export const upsertStatement = async (record: StatementRecord) => {
  const removed = sanitizeStatementMetrics(record);
  if (removed > 0) {
    logger.warn({ symbol: record.symbol, kind: record.kind, removed }, 'Dropped invalid statement points');
  }
  
  // Merge strategy: preserve existing metrics, only update/add new ones
  const collection = await getStatementsCollection();
  const existing = collection.findOne({ symbol: record.symbol, kind: record.kind });
  
  if (existing) {
    // Merge metrics: start with existing, overlay new metrics
    const mergedMetrics = { ...existing.metrics };
    for (const [key, value] of Object.entries(record.metrics)) {
      if (value !== undefined && value !== null && Array.isArray(value) && value.length > 0) {
        mergedMetrics[key] = value;
      }
    }
    const merged: StatementRecord = {
      ...existing,
      metrics: mergedMetrics,
      source: record.source,
      updatedAt: record.updatedAt,
    };
    await putDoc('statements', statementDocId(record.symbol, record.kind), merged);
    return merged;
  }
  
  await putDoc('statements', statementDocId(record.symbol, record.kind), record);
  return record;
};

export const getTechnicalsCollection = async () => getCollection<TechnicalAnalysisRecord>('technicals');
const technicalsDocId = (symbol: string) => `technicals::${symbol}`;

export const upsertTechnicals = async (record: TechnicalAnalysisRecord) => {
  await putDoc('technicals', technicalsDocId(record.symbol), record);
  return record;
};
