import { StatementPayload, StatementProvider } from './types.js';
import { MetricPoint, SymbolRecord } from '../../types/stocks.js';
import { readStatementCsv, extractSeries } from './csvUtils.js';
import { createLogger } from '../../logger/index.js';

export class CsvCashFlowProvider implements StatementProvider {
  public readonly id = 'csv-cashflow';
  public readonly kind = 'cashflow' as const;
  private readonly logger = createLogger({ provider: this.id });

  async fetch(symbol: SymbolRecord): Promise<StatementPayload | null> {
    const content = await readStatementCsv(symbol, 'Cash');
    if (!content) {
      return null;
    }

    const metrics: Record<string, MetricPoint[]> = {
      CFO: extractSeries(content, /Net cash provided by operating activities,([^\n]+)/i),
      CFI: extractSeries(content, /Net cash used for investing activities,([^\n]+)/i),
      CFF: extractSeries(content, /Net cash provided by \(used for\) financing activities,([^\n]+)/i),
    };

    if (Object.values(metrics).every((series) => series.length === 0)) {
      this.logger.warn({ symbol: symbol.ticker }, 'Cash flow CSV missing data');
      return null;
    }

    return {
      symbol: symbol.ticker,
      kind: this.kind,
      metrics,
    };
  }
}
