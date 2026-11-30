import { SymbolProvider } from './types.js';
import { SymbolRecord } from '../../types/stocks.js';

export class MockSymbolProvider implements SymbolProvider {
  public readonly id = 'mock';
  private readonly tickers = ['AAPL', 'MSFT', 'GOOG', 'AMZN', 'TSLA'];

  async fetchSymbols(): Promise<SymbolRecord[]> {
    const now = new Date().toISOString();
    return this.tickers.map((ticker) => ({
      ticker,
      exchange: 'US',
      active: true,
      source: this.id,
      fetchedAt: now,
    }));
  }
}
