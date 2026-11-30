import { fetchWithRetry } from '../../utils/http.js';
import { sleep } from '../../utils/sleep.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { StatementPayload, StatementProvider } from './types.js';
import { MetricPoint, SymbolRecord } from '../../types/stocks.js';
import { seriesFromEntries } from './seriesUtils.js';

interface FmpCashFlowResponse {
  date: string;
  netCashProvidedByOperatingActivities?: number;
  netCashUsedForInvestingActivites?: number;
  netCashUsedProvidedByFinancingActivities?: number;
}

export class FmpCashFlowProvider implements StatementProvider {
  public readonly id = 'fmp-cashflow';
  public readonly kind = 'cashflow' as const;
  private readonly logger = createLogger({ provider: this.id });

  async fetch(symbol: SymbolRecord): Promise<StatementPayload | null> {
    // No demo-key fallback: the FMP demo key only serves AAPL.
    const apiKey = appConfig.fmpApiKey;
    if (!apiKey) {
      this.logger.warn({ symbol: symbol.ticker }, 'FMP API key missing, skipping cash flow fetch');
      return null;
    }
    const url = `https://financialmodelingprep.com/api/v3/cash-flow-statement/${symbol.ticker}?period=annual&limit=10&apikey=${apiKey}`;
    try {
      await sleep(appConfig.fundamentalsRequestDelayMs);
      const response = await fetchWithRetry(url, {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
      });
      const json = (await response.json()) as FmpCashFlowResponse[];
      const metrics: Record<'CFO' | 'CFI' | 'CFF', MetricPoint[]> = {
        CFO: seriesFromEntries(json ?? [], (entry) => entry.date, (entry) =>
          entry.netCashProvidedByOperatingActivities == null ? NaN : Number(entry.netCashProvidedByOperatingActivities),
        ),
        CFI: seriesFromEntries(json ?? [], (entry) => entry.date, (entry) =>
          entry.netCashUsedForInvestingActivites == null ? NaN : Number(entry.netCashUsedForInvestingActivites),
        ),
        CFF: seriesFromEntries(json ?? [], (entry) => entry.date, (entry) =>
          entry.netCashUsedProvidedByFinancingActivities == null ? NaN : Number(entry.netCashUsedProvidedByFinancingActivities),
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
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch cash flow');
      return null;
    }
  }
}
