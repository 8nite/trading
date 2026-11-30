import { createPeFundamentalsProvider } from '../datasources/providerFactory.js';
import { FundamentalsService } from '../services/fundamentalsService.js';

export const runFundamentalsPeJob = async () => {
  const service = new FundamentalsService([createPeFundamentalsProvider()]);
  return service.sync();
};
