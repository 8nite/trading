import { FundamentalsProvider } from './types.js';
import { FundamentalsRecord, SymbolRecord } from '../../types/stocks.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { fetchWithRetry } from '../../utils/http.js';
import { sleep } from '../../utils/sleep.js';

type PolygonFinancialsResponse = {
  results?: Array<{
    financials?: {
      income_statement?: {
        net_income_loss?: { value?: number };
        diluted_average_shares?: { value?: number };
      };
    };
  }>;
  status?: string;
  error?: string;
  message?: string;
};

type PolygonPrevCloseResponse = {
  results?: Array<{ c: number }>;
  status?: string;
  error?: string;
  message?: string;
};

export class PolygonFundamentalsProvider implements FundamentalsProvider {
  public readonly id = 'polygon';
  private readonly logger = createLogger({ provider: this.id });

  async fetchFundamentals(symbol: SymbolRecord): Promise<FundamentalsRecord | null> {
    const apiKey = appConfig.polygonApiKey ?? '';
    if (!apiKey) {
      this.logger.warn({ symbol: symbol.ticker }, 'Polygon API key missing');
      return null;
    }

    await sleep(appConfig.fundamentalsRequestDelayMs);
    const financials = await this.getLatestFinancials(symbol.ticker, apiKey);
    // Stagger calls to stay well under free-tier limits.
    await sleep(appConfig.fundamentalsRequestDelayMs);
    const close = await this.getLatestClose(symbol.ticker, apiKey);
    if (!close || !financials) {
      this.logger.warn({ symbol: symbol.ticker }, 'Missing Polygon data for fundamentals');
      return null;
    }

    const { netIncome, dilutedShares } = financials;
    if (!netIncome || !dilutedShares) {
      this.logger.warn({ symbol: symbol.ticker }, 'Incomplete Polygon financials');
      return null;
    }

    const eps = dilutedShares > 0 ? netIncome / dilutedShares : null;
    const pe = eps && eps !== 0 ? close / eps : null;

    const record: FundamentalsRecord = {
      symbol: symbol.ticker,
      ...(pe ? { pe } : {}),
      source: this.id,
      fetchedAt: new Date().toISOString(),
    };

    return record;
  }

  private async getLatestFinancials(ticker: string, apiKey: string) {
    const url = `https://api.polygon.io/vX/reference/financials?ticker=${encodeURIComponent(ticker)}&limit=1&sort=period_of_report_date&order=desc&apiKey=${apiKey}`;
    const response = await fetchWithRetry(url, {
      timeoutMs: appConfig.requestTimeoutMs,
      retries: appConfig.maxRetries,
      retryDelayMs: appConfig.fundamentalsRequestDelayMs,
      retryOnStatus: [429, 500, 502, 503, 504],
    });
    const json = (await response.json()) as PolygonFinancialsResponse;
    const first = json.results?.[0];
    const income = first?.financials?.income_statement;
    const netIncome = income?.net_income_loss?.value ?? null;
    const dilutedShares = income?.diluted_average_shares?.value ?? null;
    return { netIncome, dilutedShares };
  }

  private async getLatestClose(ticker: string, apiKey: string) {
    const url = `https://api.polygon.io/v2/aggs/ticker/${encodeURIComponent(ticker)}/prev?adjusted=true&apiKey=${apiKey}`;
    const response = await fetchWithRetry(url, {
      timeoutMs: appConfig.requestTimeoutMs,
      retries: appConfig.maxRetries,
      retryDelayMs: appConfig.fundamentalsRequestDelayMs,
      retryOnStatus: [429, 500, 502, 503, 504],
    });
    const json = (await response.json()) as PolygonPrevCloseResponse;
    const last = json.results?.[0];
    return last?.c ?? null;
  }
}
