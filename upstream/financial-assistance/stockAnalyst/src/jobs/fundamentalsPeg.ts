import { createPegFundamentalsProvider } from '../datasources/providerFactory.js';
import { FundamentalsService } from '../services/fundamentalsService.js';

export const runFundamentalsPegJob = async () => {
  const service = new FundamentalsService([createPegFundamentalsProvider()]);
  return service.sync();
};
