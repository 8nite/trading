import { fetchWithRetry } from '../../utils/http.js';
import { sleep } from '../../utils/sleep.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { StatementPayload, StatementProvider } from './types.js';
import { MetricPoint, SymbolRecord } from '../../types/stocks.js';
import { seriesFromEntries } from './seriesUtils.js';

interface FmpRatioResponse {
  date: string;
  returnOnEquity?: number;
  grossMargin?: number;
}

interface FmpIncomeResponse {
  date: string;
  eps?: number;
  operatingExpenses?: number;
}

export class FmpRatiosProvider implements StatementProvider {
  public readonly id = 'fmp-ratios';
  public readonly kind = 'ratios' as const;
  private readonly logger = createLogger({ provider: this.id });

  async fetch(symbol: SymbolRecord): Promise<StatementPayload | null> {
    // No demo-key fallback: the FMP demo key only serves AAPL.
    const apiKey = appConfig.fmpApiKey;
    if (!apiKey) {
      this.logger.warn({ symbol: symbol.ticker }, 'FMP API key missing, skipping ratios fetch');
      return null;
    }
    const ratioUrl = `https://financialmodelingprep.com/api/v3/ratios/${symbol.ticker}?period=annual&limit=10&apikey=${apiKey}`;
    const incomeUrl = `https://financialmodelingprep.com/api/v3/income-statement/${symbol.ticker}?period=annual&limit=10&apikey=${apiKey}`;
    try {
      await sleep(appConfig.fundamentalsRequestDelayMs);
      const ratiosResp = await fetchWithRetry(ratioUrl, {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
      });
      const ratioJson = (await ratiosResp.json()) as FmpRatioResponse[];
      await sleep(appConfig.fundamentalsRequestDelayMs);
      const incomeResp = await fetchWithRetry(incomeUrl, {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
      });
      const incomeJson = (await incomeResp.json()) as FmpIncomeResponse[];

      const metrics: Record<'ROE' | 'EPS' | 'grossMargin' | 'operatingExpenses', MetricPoint[]> = {
        ROE: seriesFromEntries(ratioJson ?? [], (entry) => entry.date, (entry) => {
          if (entry.returnOnEquity == null) return NaN;
          const roe = Number(entry.returnOnEquity);
          return Math.abs(roe) <= 1 ? roe * 100 : roe;
        }),
        grossMargin: seriesFromEntries(ratioJson ?? [], (entry) => entry.date, (entry) => {
          if (entry.grossMargin == null) return NaN;
          const grossMargin = Number(entry.grossMargin);
          return Math.abs(grossMargin) <= 1 ? grossMargin * 100 : grossMargin;
        }),
        EPS: seriesFromEntries(incomeJson ?? [], (entry) => entry.date, (entry) =>
          entry.eps == null ? NaN : Number(entry.eps),
        ),
        operatingExpenses: seriesFromEntries(incomeJson ?? [], (entry) => entry.date, (entry) =>
          entry.operatingExpenses == null ? NaN : Number(entry.operatingExpenses),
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
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch ratios');
      return null;
    }
  }
}
