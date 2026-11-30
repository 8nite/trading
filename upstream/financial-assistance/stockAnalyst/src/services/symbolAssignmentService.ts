import { getCollection, putDoc } from '../db/index.js';
import { createLogger } from '../logger/index.js';
import { SymbolRecord } from '../types/stocks.js';

const logger = createLogger({ service: 'symbol-assignment' });

interface DataSourceMetadata {
  symbol: string;
  prices: {
    lastUpdated: string | null;
    failedCount: number;
  };
  fundamentals: {
    lastUpdated: string | null;
    failedCount: number;
  };
  statements: {
    lastUpdated: string | null;
    failedCount: number;
  };
  statementKinds?: {
    income: {
      lastUpdated: string | null;
      failedCount: number;
    };
    ratios: {
      lastUpdated: string | null;
      failedCount: number;
    };
    cashflow: {
      lastUpdated: string | null;
      failedCount: number;
    };
    balance: {
      lastUpdated: string | null;
      failedCount: number;
    };
  };
}

const metadataDocId = (symbol: string) => `metadata::${symbol}`;

type StatementKindKey = 'income' | 'ratios' | 'cashflow' | 'balance';
type DataTypeKey = 'prices' | 'fundamentals' | 'statements' | `statements:${StatementKindKey}`;

const ensureStatementKinds = (metadata: DataSourceMetadata) => {
  if (metadata.statementKinds) return;
  metadata.statementKinds = {
    income: { lastUpdated: null, failedCount: 0 },
    ratios: { lastUpdated: null, failedCount: 0 },
    cashflow: { lastUpdated: null, failedCount: 0 },
    balance: { lastUpdated: null, failedCount: 0 },
  };
};

const getDataInfo = (metadata: DataSourceMetadata, dataType: DataTypeKey) => {
  if (dataType.startsWith('statements:')) {
    ensureStatementKinds(metadata);
    const kind = dataType.split(':', 2)[1] as StatementKindKey;
    return metadata.statementKinds![kind];
  }
  if (dataType === 'prices' || dataType === 'fundamentals' || dataType === 'statements') {
    return metadata[dataType];
  }
  // Should be unreachable due to the `startsWith` guard above.
  return metadata.statements;
};

/**
 * Initialize metadata for a symbol (create if not exists)
 */
async function initializeMetadata(symbol: string): Promise<DataSourceMetadata> {
  const existing = await getMetadata(symbol);
  if (existing) {
    return existing;
  }

  const metadata: DataSourceMetadata = {
    symbol,
    prices: { lastUpdated: null, failedCount: 0 },
    fundamentals: { lastUpdated: null, failedCount: 0 },
    statements: { lastUpdated: null, failedCount: 0 },
    statementKinds: {
      income: { lastUpdated: null, failedCount: 0 },
      ratios: { lastUpdated: null, failedCount: 0 },
      cashflow: { lastUpdated: null, failedCount: 0 },
      balance: { lastUpdated: null, failedCount: 0 },
    },
  };

  await putDoc('metadata', metadataDocId(symbol), metadata);
  return metadata;
}

/**
 * Get metadata for a symbol
 */
async function getMetadata(symbol: string): Promise<DataSourceMetadata | null> {
  try {
    const collection = await getCollection<DataSourceMetadata>('metadata');
    const result = collection.where((doc) => doc.symbol === symbol);
    return result.length > 0 ? result[0]! : null;
  } catch {
    return null;
  }
}

/**
 * Update metadata after successful data sync
 */
export async function recordSuccessfulSync(symbol: string, dataType: DataTypeKey) {
  const metadata = await initializeMetadata(symbol);

  const target = getDataInfo(metadata, dataType);
  target.lastUpdated = new Date().toISOString();
  target.failedCount = 0;

  await putDoc('metadata', metadataDocId(symbol), metadata);
}

/**
 * Record a failed attempt
 */
export async function recordFailedSync(symbol: string, dataType: DataTypeKey) {
  const metadata = await initializeMetadata(symbol);

  // Mark as updated even on failure (to avoid retry storms)
  const target = getDataInfo(metadata, dataType);
  target.lastUpdated = new Date().toISOString();
  target.failedCount = (target.failedCount || 0) + 1;

  await putDoc('metadata', metadataDocId(symbol), metadata);
}

// Exponential backoff for repeatedly failing symbols.
// A symbol that has failed N consecutive times is skipped until
// `lastUpdated + min(2^N, MAX_BACKOFF_DAYS) days` has elapsed.
// This stops the queue from being permanently clogged by tickers the
// provider genuinely doesn't cover (OTC/pink-sheet/foreign ordinaries),
// so liquid tickers actually get reached.
const MIN_BACKOFF_DAYS = 1;
const MAX_BACKOFF_DAYS = 30;

const backoffDaysFor = (failedCount: number): number => {
  if (failedCount <= 0) return MIN_BACKOFF_DAYS;
  const days = Math.pow(2, failedCount);
  return Math.max(MIN_BACKOFF_DAYS, Math.min(days, MAX_BACKOFF_DAYS));
};

/**
 * Get symbols that need a specific data type, sorted by priority.
 *
 * Priority order:
 *   1. Never updated — top priority.
 *   2. Updated long ago (older = higher priority).
 *
 * Symbols currently in a failure-backoff window are SKIPPED entirely
 * (they will be retried on a later run once their backoff elapses).
 * Failures never add priority — that was the old buggy behavior that
 * caused 999 persistently-failing junk tickers to block the queue forever.
 */
export async function getSymbolsNeedingData(
  dataType: DataTypeKey,
  limit: number = 8802,
): Promise<string[]> {
  try {
    const symbolCollection = await getCollection<SymbolRecord>('symbols');
    const metadataCollection = await getCollection<DataSourceMetadata>('metadata');

    const allSymbols = symbolCollection
      .data()
      // Inactive/delisted tickers must not consume quota: they previously
      // filled entire batches (e.g. 200/200 statements slots) with zero
      // possible yield while liquid tickers starved.
      .filter((s) => s.active)
      .map((s) => s.ticker);
    const metadataData = metadataCollection.data();
    const now = Date.now();
    let skippedByBackoff = 0;

    // Score each symbol based on how much it needs data
    const scored = allSymbols
      .map((symbol) => {
        const metadata = metadataData.find((m) => m.symbol === symbol);

        if (!metadata) {
          // Never been updated - highest priority
          return { symbol, score: Infinity, reason: 'never_updated' };
        }

        const dataInfo = getDataInfo(metadata, dataType);
        if (!dataInfo.lastUpdated) {
          // Explicit null means never updated
          return { symbol, score: Infinity, reason: 'never_updated' };
        }

        const msSinceUpdate = now - new Date(dataInfo.lastUpdated).getTime();

        // Backoff: skip symbols that failed recently. They will become
        // eligible again once 2^failedCount days (capped) have passed.
        if (dataInfo.failedCount > 0) {
          const backoffMs = backoffDaysFor(dataInfo.failedCount) * 24 * 60 * 60 * 1000;
          if (msSinceUpdate < backoffMs) {
            skippedByBackoff++;
            return null;
          }
        }

        // Priority is purely age-based. Failures do NOT boost priority.
        return { symbol, score: msSinceUpdate, reason: `${(msSinceUpdate / (24 * 60 * 60 * 1000)).toFixed(1)}d_ago` };
      })
      .filter((s): s is { symbol: string; score: number; reason: string } => s !== null);

    // Sort by score (highest priority first) and take top N
    const sorted = scored
      .sort((a, b) => b.score - a.score)
      .slice(0, limit)
      .map((s) => s.symbol);

    logger.info(
      {
        dataType,
        total: allSymbols.length,
        considered: scored.length,
        skippedByBackoff,
        assigned: sorted.length,
        oldestFirst: sorted.slice(0, 5),
      },
      'Symbol assignment for data type',
    );

    return sorted;
  } catch (error) {
    logger.error({ error, dataType }, 'Error getting symbols needing data');
    // Fallback: return active symbols only (fail-open to full sweep burns quota).
    const symbolCollection = await getCollection<SymbolRecord>('symbols');
    return symbolCollection.data().filter((s) => s.active).map((s) => s.ticker);
  }
}

/**
 * Get assignment plan for all data types
 */
export async function getAssignmentPlan() {
  return {
    prices: await getSymbolsNeedingData('prices'),
    fundamentals: await getSymbolsNeedingData('fundamentals'),
    statements: await getSymbolsNeedingData('statements'),
  };
}

/**
 * Get summary statistics
 */
export async function getDataCoverageSummary() {
  try {
    const symbolCollection = await getCollection<SymbolRecord>('symbols');
    const metadataCollection = await getCollection<DataSourceMetadata>('metadata');

    const allSymbols = symbolCollection.data().length;

    const coverage = {
      prices: 0,
      fundamentals: 0,
      statements: 0,
    };

    for (const metadata of metadataCollection.data()) {
      if (metadata.prices.lastUpdated) coverage.prices++;
      if (metadata.fundamentals.lastUpdated) coverage.fundamentals++;
      const statementsUpdated =
        metadata.statements.lastUpdated ||
        metadata.statementKinds?.income.lastUpdated ||
        metadata.statementKinds?.ratios.lastUpdated ||
        metadata.statementKinds?.cashflow.lastUpdated ||
        metadata.statementKinds?.balance.lastUpdated;
      if (statementsUpdated) coverage.statements++;
    }

    return {
      totalSymbols: allSymbols,
      coverage: {
        prices: { count: coverage.prices, percentage: ((coverage.prices / allSymbols) * 100).toFixed(2) },
        fundamentals: { count: coverage.fundamentals, percentage: ((coverage.fundamentals / allSymbols) * 100).toFixed(2) },
        statements: { count: coverage.statements, percentage: ((coverage.statements / allSymbols) * 100).toFixed(2) },
      },
    };
  } catch (error) {
    logger.error({ error }, 'Error getting data coverage summary');
    return null;
  }
}
