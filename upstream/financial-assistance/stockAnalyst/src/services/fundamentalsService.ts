import { FundamentalsProvider } from '../datasources/fundamentals/types.js';
import { getSymbolCollection, upsertFundamental } from '../db/repositories.js';
import { createLogger } from '../logger/index.js';
import { appConfig } from '../config/index.js';
import { SymbolRecord } from '../types/stocks.js';
import { recordSuccessfulSync, recordFailedSync, getSymbolsNeedingData } from './symbolAssignmentService.js';

export class FundamentalsService {
  private readonly logger = createLogger({ service: 'fundamentals-sync' });

  constructor(private readonly providers: FundamentalsProvider[]) {}

  async sync(targetSymbols?: string[]) {
    if (this.providers.length === 0) {
      this.logger.warn('No fundamentals providers configured');
      return 0;
    }

    let symbols: SymbolRecord[] = [];
    const symbolsCollection = await getSymbolCollection();
    const manualTickers = appConfig.fundamentalsSymbols;
    const manualMode = manualTickers.length > 0 || targetSymbols !== undefined;

    if (targetSymbols && targetSymbols.length > 0) {
      // Use provided target symbols
      symbols = targetSymbols
        .map((ticker) => {
          const existing = symbolsCollection.findOne({ ticker });
          if (existing) {
            return existing;
          }
          const nowIso = new Date().toISOString();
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
      const nowIso = new Date().toISOString();
      symbols = manualTickers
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
      // Use smart assignment: get symbols that need fundamentals
      const symbolList = await getSymbolsNeedingData('fundamentals');
      symbols = symbolList
        .map((ticker) => {
          const existing = symbolsCollection.findOne({ ticker });
          if (existing) {
            return existing;
          }
          return undefined;
        })
        .filter((s) => s !== undefined) as SymbolRecord[];
    }

    let updated = 0;
    let successCount = 0;
    let failureCount = 0;
    const providerStats = new Map<string, { success: number; failure: number; consecutiveFails: number }>();

    // Initialize provider stats
    for (const provider of this.providers) {
      providerStats.set(provider.id, { success: 0, failure: 0, consecutiveFails: 0 });
    }

    // Process symbols sequentially for better multi-provider support and fail-fast
    for (let i = 0; i < symbols.length; i++) {
      const symbol = symbols[i];
      if (!symbol) continue;

      let symbolFetched = false;

      // Try each provider until one succeeds
      for (const provider of this.providers) {
        const stats = providerStats.get(provider.id)!;

        // FAIL FAST: Skip provider if it has too many consecutive failures
        if (stats.consecutiveFails >= 100) {
          this.logger.warn(
            {
              provider: provider.id,
              consecutiveFails: stats.consecutiveFails,
              processed: i + 1,
              remaining: symbols.length - i - 1
            },
            'Provider has too many consecutive failures - skipping for remaining symbols'
          );
          continue;
        }

        try {
          const payload = await provider.fetchFundamentals(symbol);

          if (!payload || Object.keys(payload).length === 0) {
            // Ticker not covered by this provider (e.g. Yahoo 404 on junk/OTC
            // tickers). The provider itself is healthy, so count it as a plain
            // failure for this symbol but do NOT increment consecutiveFails —
            // otherwise a run of junk tickers trips the fail-fast and kills a
            // healthy provider for the remaining ~8k symbols.
            stats.failure++;
            continue; // Try next provider
          }

          // Success! Save the data
          await upsertFundamental({
            symbol: symbol.ticker,
            ...payload,
            source: provider.id,
            fetchedAt: new Date().toISOString(),
          });

          updated++;
          stats.success++;
          stats.consecutiveFails = 0; // Reset on success
          symbolFetched = true;

          this.logger.debug(
            { symbol: symbol.ticker, provider: provider.id, progress: `${i + 1}/${symbols.length}` },
            'Updated fundamentals'
          );

          break; // Symbol fetched successfully, move to next symbol
        } catch (error: any) {
          stats.failure++;
          stats.consecutiveFails++;

          const isRateLimit = error?.status === 429 ||
                             error?.message?.includes('429') ||
                             error?.message?.includes('rate limit');

          this.logger.warn(
            {
              symbol: symbol.ticker,
              provider: provider.id,
              isRateLimit,
              consecutiveFails: stats.consecutiveFails,
              progress: `${i + 1}/${symbols.length}`,
              err: error
            },
            'Failed to fetch fundamentals, trying next provider'
          );

          // Continue to next provider
        }
      }

      // Record success/failure for assignment tracking
      if (symbolFetched) {
        successCount++;
        await recordSuccessfulSync(symbol.ticker, 'fundamentals');
      } else {
        failureCount++;
        await recordFailedSync(symbol.ticker, 'fundamentals');
      }

      // Check if ALL providers are exhausted
      const allProvidersExhausted = Array.from(providerStats.values())
        .every(stats => stats.consecutiveFails >= 100);

      if (allProvidersExhausted) {
        this.logger.warn(
          {
            processed: i + 1,
            remaining: symbols.length - i - 1,
            successCount,
            failureCount,
            providerStats: Array.from(providerStats.entries()).map(([id, stats]) => ({ provider: id, ...stats }))
          },
          'All providers exhausted - stopping job (fail-fast)'
        );
        break;
      }
    }

    this.logger.info(
      {
        updated,
        successCount,
        failureCount,
        providers: this.providers.map((p) => p.id),
        providerStats: Array.from(providerStats.entries()).map(([id, stats]) => ({ provider: id, ...stats })),
        manual: manualMode,
        symbols: symbols.length
      },
      'Fundamentals sync complete',
    );
    return updated;
  }
}
