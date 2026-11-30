import { createPriceProvider } from '../datasources/providerFactory.js';
import { HistoricalSyncService } from '../services/historicalSyncService.js';
import { appConfig } from '../config/index.js';
import { createLogger } from '../logger/index.js';

const logger = createLogger({ service: 'prices-job' });

export const runPricesJob = async () => {
  const service = new HistoricalSyncService(createPriceProvider());

  // Overnight batch: at Polygon free-tier pace (5 req/min) a 1000-symbol
  // batch needs ~3.3h. The old 30-min cap guaranteed the queue never
  // drained (115/1000 per night). Configurable via PRICES_JOB_TIMEOUT_MS.
  const timeoutMs = appConfig.pricesJobTimeoutMs;
  const controller = new AbortController();
  const timer = setTimeout(() => {
    logger.warn({ timeoutMs }, 'Prices job timeout reached — aborting sync');
    controller.abort();
  }, timeoutMs);

  try {
    return await service.sync(undefined, undefined, controller.signal);
  } finally {
    clearTimeout(timer);
  }
};
