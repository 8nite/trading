import { MetricPoint, SymbolRecord } from '../../types/stocks.js';

export type StatementKind = 'ratios' | 'cashflow' | 'balance' | 'income';

export interface StatementPayload {
  symbol: string;
  kind: StatementKind;
  metrics: Record<string, MetricPoint[]>;
}

export interface StatementProvider {
  readonly id: string;
  readonly kind: StatementKind;
  fetch(symbol: SymbolRecord): Promise<StatementPayload | null>;
}
