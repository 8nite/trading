import { PriceProvider } from './types.js';
import { PriceCandle, SymbolRecord } from '../../types/stocks.js';
import { fetchWithRetry } from '../../utils/http.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { sleep } from '../../utils/sleep.js';

export class StooqPriceProvider implements PriceProvider {
  public readonly id = 'stooq';
  private readonly logger = createLogger({ provider: 'stooq-price' });

  async fetchPrices(symbol: SymbolRecord, lookbackDays: number): Promise<PriceCandle[]> {
    const ticker = symbol.ticker.toLowerCase();
    const url = `https://stooq.com/q/d/l/?s=${ticker}.us&i=m`;
    this.logger.debug({ symbol: symbol.ticker, url }, 'Fetching stooq csv');
    await sleep(appConfig.priceRequestDelayMs);
    const response = await fetchWithRetry(url, {
      timeoutMs: appConfig.requestTimeoutMs,
      retries: appConfig.maxRetries,
    });
    const text = await response.text();
    const lines = text.trim().split(/\r?\n/);
    if (!lines.length) {
      return [];
    }

    const parseVal = (v: string | undefined): number => {
      if (!v) return NaN;
      if (v.toLowerCase() === 'null') return NaN;
      // Handle commas
      return Number(v.replace(/,/g, ''));
    };

    const header = lines.shift();
    if (!header) {
      return [];
    }
    const now = Date.now();
    const cutoff = now - lookbackDays * 24 * 60 * 60 * 1000;
    const fetchedAt = new Date().toISOString();
    const candles: PriceCandle[] = [];
    for (const line of lines) {
      const [date, open, high, low, close, volume] = line.split(',');
      if (!date || date.toLowerCase() === 'null') {
        continue;
      }
      const ts = Date.parse(date);
      if (Number.isNaN(ts) || ts < cutoff) {
        continue;
      }
      
      const parsedOpen = parseVal(open);
      const parsedHigh = parseVal(high);
      const parsedLow = parseVal(low);
      const parsedClose = parseVal(close);
      const parsedVolume = parseVal(volume) || 0; // Handle missing volume as 0

      // Skip rows with invalid (NaN/Infinity) values
      // Note: Volume is optional/can be 0, but prices must be valid
      if (![parsedOpen, parsedHigh, parsedLow, parsedClose].every(Number.isFinite)) {
        continue;
      }
      candles.push({
        symbol: symbol.ticker,
        date,
        open: parsedOpen,
        high: parsedHigh,
        low: parsedLow,
        close: parsedClose,
        volume: Number.isFinite(parsedVolume) ? parsedVolume : 0,
        fetchedAt,
        source: this.id,
      });
    }
    this.logger.debug({ symbol: symbol.ticker, count: candles.length }, 'Fetched price candles');
    return candles;
  }
}
