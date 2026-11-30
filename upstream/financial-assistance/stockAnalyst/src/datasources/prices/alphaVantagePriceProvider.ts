import pLimit from 'p-limit';
import { PriceProvider } from './types.js';
import { PriceCandle, SymbolRecord } from '../../types/stocks.js';
import { fetchWithRetry } from '../../utils/http.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { sleep } from '../../utils/sleep.js';

interface TimeSeriesMonthlyResponse {
  'Monthly Time Series': Record<
    string,
    {
      '1. open': string;
      '2. high': string;
      '3. low': string;
      '4. close': string;
      '6. volume': string;
    }
  >;
  Information?: string;
  Note?: string;
}

export class AlphaVantagePriceProvider implements PriceProvider {
  public readonly id = 'alphavantage';
  private readonly logger = createLogger({ provider: this.id });
  private readonly limiter = pLimit(1);
  private lastRequestAt = 0;

  private async withThrottle<T>(task: () => Promise<T>): Promise<T> {
    const minInterval = Math.max(appConfig.priceRequestDelayMs, appConfig.alphaVantageMinIntervalMs);
    return this.limiter(async () => {
      const now = Date.now();
      const elapsed = now - this.lastRequestAt;
      const waitMs = Math.max(0, minInterval - elapsed);
      if (waitMs > 0) {
        await sleep(waitMs);
      }
      const result = await task();
      this.lastRequestAt = Date.now();
      return result;
    });
  }

  async fetchPrices(symbol: SymbolRecord, lookbackDays: number): Promise<PriceCandle[]> {
    // No demo-key fallback: the 'demo' key only serves AAPL, so every other
    // ticker burned a request and stored "no data".
    const apiKey = appConfig.alphaVantageKey;
    if (!apiKey) {
      this.logger.warn({ symbol: symbol.ticker }, 'Alpha Vantage API key missing, skipping');
      return [];
    }
    const url = `https://www.alphavantage.co/query?function=TIME_SERIES_MONTHLY&symbol=${symbol.ticker}&apikey=${apiKey}`;
    try {
      const response = await this.withThrottle(() =>
        fetchWithRetry(url, {
          timeoutMs: appConfig.requestTimeoutMs,
          retries: appConfig.maxRetries,
        }),
      );
      const json = (await response.json()) as TimeSeriesMonthlyResponse;
      if (!json['Monthly Time Series']) {
        const reason = json.Information || json.Note || 'No data';
        this.logger.warn({ symbol: symbol.ticker, reason }, 'Alpha Vantage returned no data');
        return [];
      }
      const now = Date.now();
      const cutoff = now - lookbackDays * 24 * 60 * 60 * 1000;
      const fetchedAt = new Date().toISOString();
      const candles: PriceCandle[] = [];
      for (const [date, values] of Object.entries(json['Monthly Time Series'])) {
        const ts = Date.parse(date);
        if (Number.isNaN(ts) || ts < cutoff) {
          continue;
        }
        // Skip rows with missing fields: coercing to 0 used to store
        // zero-OHLC candles that pollute price history and scoring.
        const open = Number(values['1. open']);
        const high = Number(values['2. high']);
        const low = Number(values['3. low']);
        const close = Number(values['4. close']);
        if (![open, high, low, close].every(Number.isFinite)) {
          continue;
        }
        candles.push({
          symbol: symbol.ticker,
          date,
          open,
          high,
          low,
          close,
          volume: Number(values['6. volume'] ?? '0'),
          source: this.id,
          fetchedAt,
        });
      }
      this.logger.debug({ symbol: symbol.ticker, candles: candles.length }, 'Fetched Alpha Vantage candles');
      return candles.sort((a, b) => a.date.localeCompare(b.date));
    } catch (error) {
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch Alpha Vantage prices');
      return [];
    }
  }
}
