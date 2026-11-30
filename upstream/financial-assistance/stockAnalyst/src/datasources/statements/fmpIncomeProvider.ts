import { fetchWithRetry } from '../../utils/http.js';
import { sleep } from '../../utils/sleep.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { StatementPayload, StatementProvider } from './types.js';
import { MetricPoint, SymbolRecord } from '../../types/stocks.js';
import { seriesFromEntries } from './seriesUtils.js';

interface FmpIncomeResponse {
  date: string;
  revenue?: number;
  netIncome?: number;
}

export class FmpIncomeProvider implements StatementProvider {
  public readonly id = 'fmp-income';
  public readonly kind = 'income' as const;
  private readonly logger = createLogger({ provider: this.id });

  async fetch(symbol: SymbolRecord): Promise<StatementPayload | null> {
    // No demo-key fallback: the FMP demo key only serves AAPL.
    const apiKey = appConfig.fmpApiKey;
    if (!apiKey) {
      this.logger.warn({ symbol: symbol.ticker }, 'FMP API key missing, skipping income fetch');
      return null;
    }
    const url = `https://financialmodelingprep.com/api/v3/income-statement/${symbol.ticker}?period=annual&limit=10&apikey=${apiKey}`;
    try {
      await sleep(appConfig.fundamentalsRequestDelayMs);
      const response = await fetchWithRetry(url, {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
      });
      const json = (await response.json()) as FmpIncomeResponse[];
      const metrics: Record<'revenue' | 'netIncome', MetricPoint[]> = {
        revenue: seriesFromEntries(json ?? [], (entry) => entry.date, (entry) =>
          entry.revenue == null ? NaN : Number(entry.revenue),
        ),
        netIncome: seriesFromEntries(json ?? [], (entry) => entry.date, (entry) =>
          entry.netIncome == null ? NaN : Number(entry.netIncome),
        ),
      };
      if (Object.values(metrics).every((arr) => arr.length === 0)) {
        return null;
      }
      return {
        symbol: symbol.ticker,
        kind: this.kind,
        metrics,
      };
    } catch (error) {
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch income statement');
      return null;
    }
  }
}
