import { PriceProvider } from './types.js';
import { PriceCandle, SymbolRecord } from '../../types/stocks.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { fetchWithRetry } from '../../utils/http.js';
import { sleep } from '../../utils/sleep.js';

type TiingoPriceRow = {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
};

type TiingoResponse = TiingoPriceRow[];

export class TiingoPriceProvider implements PriceProvider {
  public readonly id = 'tiingo';
  private readonly logger = createLogger({ provider: this.id });

  async fetchPrices(symbol: SymbolRecord, lookbackDays: number): Promise<PriceCandle[]> {
    const apiKey = appConfig.tiingoApiKey ?? '';
    if (!apiKey) {
      this.logger.warn({ symbol: symbol.ticker }, 'Tiingo API key missing');
      return [];
    }

    const startDate = new Date(Date.now() - lookbackDays * 24 * 60 * 60 * 1000).toISOString().slice(0, 10);
    const url = `https://api.tiingo.com/tiingo/daily/${encodeURIComponent(symbol.ticker)}/prices?startDate=${startDate}&resampleFreq=monthly&token=${apiKey}`;

    try {
      await sleep(appConfig.priceRequestDelayMs);
      const response = await fetchWithRetry(url, {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
        retryDelayMs: appConfig.priceRequestDelayMs,
        retryOnStatus: [429, 500, 502, 503, 504],
      });

      // Check content type to ensure we're getting JSON, not HTML error page
      const contentType = response.headers.get('content-type') || '';
      if (!contentType.includes('application/json')) {
        this.logger.warn({ symbol: symbol.ticker, contentType }, 'Tiingo returned non-JSON content (likely rate limited)');
        // Throw error so caller can handle rate limiting properly
        const error = new Error('Request failed with status 429') as any;
        error.status = 429;
        throw error;
      }

      const json = (await response.json()) as TiingoResponse;
      if (!Array.isArray(json) || json.length === 0) {
        this.logger.warn({ symbol: symbol.ticker }, 'Tiingo returned no data');
        return [];
      }
      const fetchedAt = new Date().toISOString();
      const candles: PriceCandle[] = json.map((row) => ({
        symbol: symbol.ticker,
        date: row.date.slice(0, 10),
        open: row.open,
        high: row.high,
        low: row.low,
        close: row.close,
        volume: row.volume ?? 0,
        source: this.id,
        fetchedAt,
      }));
      this.logger.debug({ symbol: symbol.ticker, candles: candles.length }, 'Fetched Tiingo monthly candles');
      return candles.sort((a, b) => a.date.localeCompare(b.date));
    } catch (error: any) {
      // If it's a rate limit error, preserve the status code
      if (error?.status === 429 || error?.message?.includes('429')) {
        this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch Tiingo prices - rate limited');
        throw error; // Re-throw so caller can handle it
      }
      // For other errors, log and return empty
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch Tiingo prices');
      return [];
    }
  }
}
