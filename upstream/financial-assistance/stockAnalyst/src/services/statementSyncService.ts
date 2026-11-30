import pLimit from 'p-limit';
import { StatementProvider } from '../datasources/statements/types.js';
import { appConfig } from '../config/index.js';
import { getSymbolCollection, upsertStatement } from '../db/repositories.js';
import { createLogger } from '../logger/index.js';
import { recordSuccessfulSync, recordFailedSync, getSymbolsNeedingData } from './symbolAssignmentService.js';

export class StatementSyncService {
  private readonly logger = createLogger({ service: 'statements-sync' });

  constructor(private readonly provider: StatementProvider) {}

  async sync() {
    const symbolsCollection = await getSymbolCollection();

    // Use smart assignment: prioritize symbols that need statements (least recently updated)
    const dataType = `statements:${this.provider.kind}` as const;
    const symbolList = await getSymbolsNeedingData(dataType, appConfig.statementsSyncLimit ?? 8802);
    const symbols = symbolList
      .map((ticker) => symbolsCollection.findOne({ ticker }))
      .filter((s): s is NonNullable<typeof s> => s !== undefined && s !== null && s.active);

    const limit = pLimit(appConfig.priceConcurrency);
    let updated = 0;

    await Promise.all(
      symbols.map((symbol) =>
        limit(async () => {
          try {
            const payload = await this.provider.fetch(symbol);
            if (!payload) {
              // Record failure for assignment tracking
              await recordFailedSync(symbol.ticker, dataType);
              return;
            }
            await upsertStatement({
              symbol: payload.symbol,
              kind: this.provider.kind,
              metrics: payload.metrics,
              source: this.provider.id,
              updatedAt: new Date().toISOString(),
            });
            updated += 1;
            this.logger.debug({ symbol: symbol.ticker, provider: this.provider.id }, 'Updated statement');

            // Record success for assignment tracking
            await recordSuccessfulSync(symbol.ticker, dataType);
          } catch (error) {
            this.logger.error({ symbol: symbol.ticker, provider: this.provider.id, err: error }, 'Failed to fetch statement');

            // Record failure for assignment tracking
            await recordFailedSync(symbol.ticker, dataType);
          }
        }),
      ),
    );

    this.logger.info({ updated, provider: this.provider.id }, 'Statement sync complete');
    return updated;
  }
}
