import { StatementPayload, StatementProvider } from './types.js';
import { MetricPoint, SymbolRecord } from '../../types/stocks.js';
import { readStatementCsv, extractSeries } from './csvUtils.js';
import { createLogger } from '../../logger/index.js';

export class CsvBalanceSheetProvider implements StatementProvider {
  public readonly id = 'csv-balance';
  public readonly kind = 'balance' as const;
  private readonly logger = createLogger({ provider: this.id });

  async fetch(symbol: SymbolRecord): Promise<StatementPayload | null> {
    const content = await readStatementCsv(symbol, 'Balance');
    if (!content) {
      return null;
    }

    const metrics: Record<string, MetricPoint[]> = {
      currentAssets: extractSeries(content, /Total current assets,([^\n]+)/i),
      noncurrentAssets: extractSeries(content, /Total non-current assets,([^\n]+)/i),
      currentLiabilities: extractSeries(content, /Total current liabilities,([^\n]+)/i),
      noncurrentLiabilities: extractSeries(content, /Total non-current liabilities,([^\n]+)/i),
      totalAssets: extractSeries(content, /Total assets,([^\n]+)/i),
      totalStockholdersEquity: extractSeries(content, /Total stockholders' equity,([^\n]+)/i),
    };

    if (Object.values(metrics).every((series) => series.length === 0)) {
      this.logger.warn({ symbol: symbol.ticker }, 'Balance CSV missing data');
      return null;
    }

    return {
      symbol: symbol.ticker,
      kind: this.kind,
      metrics,
    };
  }
}
