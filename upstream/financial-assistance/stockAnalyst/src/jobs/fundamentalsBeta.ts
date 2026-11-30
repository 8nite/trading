import { createBetaFundamentalsProvider } from '../datasources/providerFactory.js';
import { FundamentalsService } from '../services/fundamentalsService.js';

export const runFundamentalsBetaJob = async () => {
  const service = new FundamentalsService([createBetaFundamentalsProvider()]);
  return service.sync();
};
