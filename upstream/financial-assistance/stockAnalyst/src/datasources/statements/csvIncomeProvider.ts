import { StatementPayload, StatementProvider } from './types.js';
import { MetricPoint, SymbolRecord } from '../../types/stocks.js';
import { readStatementCsv, extractSeries } from './csvUtils.js';
import { createLogger } from '../../logger/index.js';

export class CsvIncomeProvider implements StatementProvider {
  public readonly id = 'csv-income';
  public readonly kind = 'income' as const;
  private readonly logger = createLogger({ provider: this.id });

  async fetch(symbol: SymbolRecord): Promise<StatementPayload | null> {
    const content = await readStatementCsv(symbol, 'Income');
    if (!content) {
      return null;
    }

    const metrics: { operatingExpenses: MetricPoint[] } = {
      operatingExpenses: extractSeries(content, /Total operating expenses,([^\n]+)/i),
    };

    if (metrics.operatingExpenses.length === 0) {
      this.logger.warn({ symbol: symbol.ticker }, 'Income CSV missing data');
      return null;
    }

    return {
      symbol: symbol.ticker,
      kind: this.kind,
      metrics,
    };
  }
}
