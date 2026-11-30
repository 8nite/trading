import { FundamentalsProvider, FundamentalsPayload } from './types.js';
import { SymbolRecord } from '../../types/stocks.js';

export class MockFundamentalsProvider implements FundamentalsProvider {
  public readonly id = 'mock';

  async fetchFundamentals(_: SymbolRecord): Promise<FundamentalsPayload> {
    return {
      beta: 1,
      pe: 15,
      peg: 1.2,
      epsGrowth: 5,
    };
  }
}
