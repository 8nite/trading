
import { createLogger } from '../logger/index.js';
import { getSymbolCollection, getPricesCollection, upsertTechnicals } from '../db/repositories.js';
import { TechnicalAnalysisService } from '../services/technicalAnalysisService.js';
import { appConfig } from '../config/index.js';

const logger = createLogger({ service: 'job:technicals' });

export const runTechnicalsJob = async () => {
  logger.info('Starting technical analysis job');

  const symbolCollection = await getSymbolCollection();
  const pricesCollection = await getPricesCollection();
  const technicalAnalysisService = new TechnicalAnalysisService();

  // Get active symbols
  const activeSymbols = symbolCollection.where((s) => s.active);
  logger.info({ count: activeSymbols.length }, 'Found active symbols');

  let processed = 0;
  let errors = 0;

  for (const symbol of activeSymbols) {
    try {
      const ticker = symbol.ticker;
      
      const result = await technicalAnalysisService.analyze(ticker);
      
      if (result) {
        // Map Result to Record (analyzedAt -> updatedAt)
        const record = {
          ...result,
          updatedAt: result.analyzedAt,
        };
        await upsertTechnicals(record);
        processed++;
      }
    } catch (err) {
      logger.error({ symbol: symbol.ticker, err }, 'Failed to analyze symbol');
      errors++;
    }
    
    // Optional: Add a small delay to avoid hammering DB/CPU if needed? 
    // Probably not needed for local sqlite read/writes but good practice.
    await new Promise(resolve => setTimeout(resolve, 10));
  }

  logger.info({ processed, errors }, 'Technical analysis job completed');
};
