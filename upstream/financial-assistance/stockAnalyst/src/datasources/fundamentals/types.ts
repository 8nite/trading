import { FundamentalsRecord, SymbolRecord } from '../../types/stocks.js';

export type FundamentalsPayload = Partial<Omit<FundamentalsRecord, 'symbol' | 'source' | 'fetchedAt'>>;

export interface FundamentalsProvider {
  readonly id: string;
  fetchFundamentals(symbol: SymbolRecord): Promise<FundamentalsPayload | null>;
}
