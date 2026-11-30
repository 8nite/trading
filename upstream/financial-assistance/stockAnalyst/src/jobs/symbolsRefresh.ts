import { SecSymbolProvider } from '../datasources/symbols/secSymbolProvider.js';
import { SymbolSyncService } from '../services/symbolSyncService.js';

export const runSymbolsRefreshJob = async () => {
  const service = new SymbolSyncService(new SecSymbolProvider());
  return service.sync({ pruneMissing: true });
};

