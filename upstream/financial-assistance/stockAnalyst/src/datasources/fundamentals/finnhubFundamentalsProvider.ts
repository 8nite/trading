import { FundamentalsProvider, FundamentalsPayload } from './types.js';
import { SymbolRecord } from '../../types/stocks.js';
import { fetchWithRetry } from '../../utils/http.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { sleep } from '../../utils/sleep.js';

interface FinnhubMetricResponse {
  symbol: string;
  metric?: {
    beta?: number;
    peAnnual?: number;
    pegTTM?: number;
    epsGrowth5Y?: number;
    epsGrowth3Y?: number;
  };
  series?: unknown;
  metricType?: string;
}

const parseNumber = (value?: number) => {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return undefined;
  }
  return value;
};

export class FinnhubFundamentalsProvider implements FundamentalsProvider {
  public readonly id = 'finnhub-fundamentals';
  private readonly logger = createLogger({ provider: this.id });

  async fetchFundamentals(symbol: SymbolRecord): Promise<FundamentalsPayload | null> {
    if (!appConfig.finnhubApiKey) {
      this.logger.warn('Missing FINNHUB_API_KEY for Finnhub fundamentals');
      return null;
    }

    try {
      await sleep(appConfig.fundamentalsRequestDelayMs);
      const url = `https://finnhub.io/api/v1/stock/metric?symbol=${symbol.ticker}&metric=all&token=${appConfig.finnhubApiKey}`;
      const response = await fetchWithRetry(url, {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
        retryDelayMs: 5000, // 5 second delay between retries for rate limit (429) errors
        retryOnStatus: [429], // Explicitly retry on rate limit errors
      });
      const data = (await response.json()) as FinnhubMetricResponse;

      if (!data.metric) {
        this.logger.warn({ symbol: symbol.ticker }, 'Finnhub returned no metric data');
        return null;
      }

      const payload: FundamentalsPayload = {};
      const beta = parseNumber(data.metric.beta);
      const pe = parseNumber(data.metric.peAnnual);
      const peg = parseNumber(data.metric.pegTTM);
      // Use 5Y growth if available, else 3Y
      const epsGrowth = parseNumber(data.metric.epsGrowth5Y ?? data.metric.epsGrowth3Y);

      if (typeof beta === 'number') payload.beta = beta;
      if (typeof pe === 'number') payload.pe = pe;
      if (typeof peg === 'number') payload.peg = peg;
      if (typeof epsGrowth === 'number') payload.epsGrowth = epsGrowth;

      return Object.keys(payload).length > 0 ? payload : null;
    } catch (error) {
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch Finnhub fundamentals');
      return null;
    }
  }
}
