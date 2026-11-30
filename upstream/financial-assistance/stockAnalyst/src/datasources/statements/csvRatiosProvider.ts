import { StatementPayload, StatementProvider } from './types.js';
import { MetricPoint, SymbolRecord } from '../../types/stocks.js';
import { readStatementCsv, extractSeries } from './csvUtils.js';
import { createLogger } from '../../logger/index.js';

export class CsvRatiosProvider implements StatementProvider {
  public readonly id = 'csv-ratios';
  public readonly kind = 'ratios' as const;
  private readonly logger = createLogger({ provider: this.id });

  async fetch(symbol: SymbolRecord): Promise<StatementPayload | null> {
    const content = await readStatementCsv(symbol, 'Key');
    if (!content) {
      return null;
    }

    const metrics: Record<string, MetricPoint[]> = {
      ROE: extractSeries(content, /Return on Equity %,[^\n]*?([0-9.,"\-]+)/i),
      EPS: extractSeries(content, /Earnings Per Share [A-Z0-9]{3},([^\n]+)/i),
      grossMargin: extractSeries(content, /Gross Margin,([^\n]+)/i),
      netIncome: extractSeries(content, /Net Income [A-Z0-9]{3} Mil,([^\n]+)/i),
      revenue: extractSeries(content, /Revenue [A-Z0-9]{3} Mil,([^\n]+)/i),
    };

    const hasData = Object.values(metrics).some((series) => series.length > 0);
    if (!hasData) {
      this.logger.warn({ symbol: symbol.ticker }, 'Ratios CSV missing data');
      return null;
    }

    return {
      symbol: symbol.ticker,
      kind: this.kind,
      metrics,
    };
  }
}
