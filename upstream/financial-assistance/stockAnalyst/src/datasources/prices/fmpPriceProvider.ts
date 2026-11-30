import { PriceProvider } from './types.js';
import type { PriceCandle, SymbolRecord } from '../../types/stocks.js';
import { fetchWithRetry } from '../../utils/http.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { sleep } from '../../utils/sleep.js';

interface FmpHistoricalResponse {
  symbol: string;
  historical: Array<{
    date: string;
    open: number;
    high: number;
    low: number;
    close: number;
    volume: number;
  }>;
}

export class FmpPriceProvider implements PriceProvider {
  public readonly id = 'fmp';
  private readonly logger = createLogger({ provider: 'fmp-price' });

  async fetchPrices(symbol: SymbolRecord, lookbackDays: number): Promise<PriceCandle[]> {
    // No demo-key fallback: the FMP demo key only serves AAPL.
    const apiKey = appConfig.fmpApiKey;
    if (!apiKey) {
      this.logger.warn({ symbol: symbol.ticker }, 'FMP API key missing, skipping price fetch');
      return [];
    }
    const url = `https://financialmodelingprep.com/api/v3/historical-price-full/${symbol.ticker}?timeseries=${lookbackDays}&apikey=${apiKey}`;
    this.logger.debug({ symbol: symbol.ticker, url }, 'Fetching historical prices');
    try {
      await sleep(appConfig.priceRequestDelayMs);
      const response = await fetchWithRetry(url, {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
      });
      const json = (await response.json()) as FmpHistoricalResponse;
      const history = json?.historical ?? [];
      if (!history.length) {
        return [];
      }
      // FMP returns most recent first; capture the last close for each month.
      const monthlyMap = new Map<string, PriceCandle>();
      const cutoff = Date.now() - lookbackDays * 24 * 60 * 60 * 1000;
      const fetchedAt = new Date().toISOString();

      for (const row of history) {
        const ts = Date.parse(row.date);
        if (Number.isNaN(ts) || ts < cutoff) {
          continue;
        }
        const monthKey = row.date.slice(0, 7); // YYYY-MM
        if (monthlyMap.has(monthKey)) {
          continue;
        }
        monthlyMap.set(monthKey, {
          symbol: symbol.ticker,
          date: row.date,
          open: row.open,
          high: row.high,
          low: row.low,
          close: row.close,
          volume: row.volume,
          source: this.id,
          fetchedAt,
        });
      }

      const candles = Array.from(monthlyMap.values()).sort((a, b) => a.date.localeCompare(b.date));
      this.logger.debug({ symbol: symbol.ticker, candles: candles.length }, 'Fetched monthly candles');
      return candles;
    } catch (error) {
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch prices');
      return [];
    }
  }
}
