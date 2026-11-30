import { createLogger } from '../logger/index.js';
import { createSymbolProvider } from '../datasources/providerFactory.js';
import { SymbolSyncService } from '../services/symbolSyncService.js';

const logger = createLogger({ service: 'symbols-job' });

export const runSymbolsJob = async () => {
  logger.info('Symbols job handler started');
  const provider = createSymbolProvider();
  const service = new SymbolSyncService(provider);
  const updated = await service.sync({ pruneMissing: provider.id !== 'mock' });
  logger.info({ updated }, 'Symbols job handler completed successfully');
  return updated;
};
