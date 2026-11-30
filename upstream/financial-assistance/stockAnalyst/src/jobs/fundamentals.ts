import { createFundamentalsProviders } from '../datasources/providerFactory.js';
import { FundamentalsService } from '../services/fundamentalsService.js';

export const runFundamentalsJob = async () => {
  const service = new FundamentalsService(createFundamentalsProviders());
  return service.sync();
};
