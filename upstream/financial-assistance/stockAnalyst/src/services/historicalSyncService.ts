import { appConfig } from '../config/index.js';
import { PriceProvider } from '../datasources/prices/types.js';
import { getPricesCollection, getSymbolCollection, upsertPrice } from '../db/repositories.js';
import { createLogger } from '../logger/index.js';
import { aggregateCandles } from '../utils/priceAggregation.js';
import { SymbolRecord } from '../types/stocks.js';
import { recordSuccessfulSync, recordFailedSync, getSymbolsNeedingData } from './symbolAssignmentService.js';
import { sleep } from '../utils/sleep.js';

export class HistoricalSyncService {
  private readonly logger = createLogger({ service: 'historical-sync' });

  constructor(private readonly provider: PriceProvider) {}

  async sync(
    lookbackDays = appConfig.analysisLookbackDays,
    targetSymbols?: string[],
    signal?: AbortSignal,
  ) {
    const symbolsCollection = await getSymbolCollection();
    const pricesCollection = await getPricesCollection();
    const manualTickers = appConfig.priceSymbols;
    const manualMode = manualTickers.length > 0 || targetSymbols !== undefined;
    const nowIso = new Date().toISOString();

    let activeSymbols: SymbolRecord[] = [];

    if (targetSymbols && targetSymbols.length > 0) {
      // Use provided target symbols
      activeSymbols = targetSymbols
        .map((ticker) => {
          const existing = symbolsCollection.findOne({ ticker });
          if (existing) {
            return existing;
          }
          return {
            ticker,
            exchange: 'US',
            active: true,
            source: 'manual',
            fetchedAt: nowIso,
          } satisfies SymbolRecord;
        })
        .filter((s) => s !== undefined) as SymbolRecord[];
    } else if (manualTickers.length > 0) {
      // Use manual configuration
      activeSymbols = manualTickers
        .map((ticker) => {
          const existing = symbolsCollection.findOne({ ticker });
          if (existing) {
            return existing;
          }
          return {
            ticker,
            exchange: 'US',
            active: true,
            source: 'manual',
            fetchedAt: nowIso,
          } satisfies SymbolRecord;
        })
        .filter((s) => s !== undefined) as SymbolRecord[];
    } else {
      // Use smart assignment: get symbols that need prices
      const batchSize = appConfig.priceBatchSize || 8802; // Default to all symbols
      const symbolList = await getSymbolsNeedingData('prices', batchSize);
      activeSymbols = symbolList
        .map((ticker) => {
          const existing = symbolsCollection.findOne({ ticker });
          if (existing) {
            return existing;
          }
          return undefined;
        })
        .filter((s) => s !== undefined) as SymbolRecord[];
    }

    // Use the smart assignment order directly - don't re-sort!
    // The symbolAssignmentService already prioritizes by oldest/missing data
    const prioritizedSymbols = activeSymbols;

    // Sequential by design: Polygon free tier is 5 req/min, so concurrency
    // would just burn quota. Throughput is controlled by
    // PRICE_REQUEST_DELAY_MS + PRICES_JOB_TIMEOUT_MS.
    let totalCandles = 0;
    let successCount = 0;
    let failureCount = 0;
    let rateLimitHitCount = 0;
    let consecutiveRateLimits = 0;

    this.logger.info(
      { symbols: prioritizedSymbols.length, first10: prioritizedSymbols.slice(0, 10).map(s => s.ticker) },
      'Starting price sync with prioritized symbols'
    );

    // Process symbols sequentially to handle rate limits properly
    for (let i = 0; i < prioritizedSymbols.length; i++) {
      // Honor an external abort (e.g. the 30-min prices-job hard cap) so the
      // process can actually exit instead of churning until the queue drains.
      if (signal?.aborted) {
        this.logger.warn(
          { processed: i, remaining: prioritizedSymbols.length - i, successCount, failureCount },
          'Sync aborted by signal — stopping early (remaining symbols will be retried next run)',
        );
        break;
      }
      const symbol = prioritizedSymbols[i];
      if (!symbol) continue;

      try {
        const rawCandles = await this.provider.fetchPrices(symbol, lookbackDays);
        const candles = aggregateCandles(rawCandles, appConfig.priceInterval);

        // Only mark as successful if we actually got data
        if (candles.length > 0) {
          await Promise.all(candles.map((candle) => upsertPrice(candle)));
          totalCandles += candles.length;
          successCount++;
          consecutiveRateLimits = 0; // Reset counter on success

          this.logger.debug(
            {
              symbol: symbol.ticker,
              candles: candles.length,
              interval: appConfig.priceInterval,
              progress: `${i + 1}/${prioritizedSymbols.length}`,
            },
            'Price sync finished',
          );

          // Record success for assignment tracking
          await recordSuccessfulSync(symbol.ticker, 'prices');
        } else {
          // Empty result - record as a failure so the assignment service's
          // exponential backoff can deprioritize persistently-empty tickers
          // (e.g. Polygon "DELAYED" on OTC/pink-sheet/foreign ordinaries).
          // Without this, the same junk tickers clog the top of the queue
          // forever because their lastUpdated stays null.
          this.logger.warn(
            { symbol: symbol.ticker, progress: `${i + 1}/${prioritizedSymbols.length}` },
            'No data returned for symbol (recording failure, will back off)'
          );
          failureCount++;
          await recordFailedSync(symbol.ticker, 'prices');
        }
      } catch (error: any) {
        failureCount++;

        // Check if this is a rate limit error (429)
        const isRateLimit = error?.status === 429 ||
                           error?.message?.includes('429') ||
                           error?.message?.includes('rate limit');

        if (isRateLimit) {
          rateLimitHitCount++;
          consecutiveRateLimits++;

          this.logger.warn(
            {
              symbol: symbol.ticker,
              consecutiveRateLimits,
              progress: `${i + 1}/${prioritizedSymbols.length}`,
              err: error
            },
            'Rate limit hit'
          );

          // Record failure for assignment tracking
          await recordFailedSync(symbol.ticker, 'prices');

          // FAIL FAST: Stop immediately when hitting consecutive rate limits
          // This prevents zombie jobs from running for hours/days
          if (consecutiveRateLimits >= 3) {
            this.logger.warn(
              {
                consecutiveRateLimits,
                processed: i + 1,
                remaining: prioritizedSymbols.length - i - 1,
                successCount,
                rateLimitHitCount
              },
              'Multiple consecutive rate limits detected - stopping job immediately (fail fast strategy)'
            );

            // Break out of the loop to complete the job
            break;
          }
        } else {
          // Non-rate-limit error
          this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to sync price');
          await recordFailedSync(symbol.ticker, 'prices');
          consecutiveRateLimits = 0; // Reset on non-rate-limit errors
        }
      }
    }

    this.logger.info(
      {
        candles: totalCandles,
        symbols: prioritizedSymbols.length,
        successCount,
        failureCount,
        rateLimitHitCount,
        manual: manualMode
      },
      'Historical sync complete',
    );
    return totalCandles;
  }
}
