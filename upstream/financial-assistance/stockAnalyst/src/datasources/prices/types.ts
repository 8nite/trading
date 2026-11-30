import { PriceCandle, SymbolRecord } from '../../types/stocks.js';

export interface PriceProvider {
  readonly id: string;
  fetchPrices(symbol: SymbolRecord, lookbackDays: number): Promise<PriceCandle[]>;
}
