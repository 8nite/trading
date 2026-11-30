import { SymbolRecord } from '../../types/stocks.js';

export interface SymbolProvider {
  fetchSymbols(): Promise<SymbolRecord[]>;
  readonly id: string;
}
