import { PriceProvider } from './types.js';
import { PriceCandle, SymbolRecord } from '../../types/stocks.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { fetchWithRetry } from '../../utils/http.js';
import { sleep } from '../../utils/sleep.js';

type PolygonAgg = {
  t: number; // millis
  o: number;
  h: number;
  l: number;
  c: number;
  v: number;
};

type PolygonAggResponse = {
  results?: PolygonAgg[];
  status?: string;
  error?: string;
  message?: string;
};

const msInDay = 24 * 60 * 60 * 1000;

export class PolygonPriceProvider implements PriceProvider {
  public readonly id = 'polygon';
  private readonly logger = createLogger({ provider: this.id });

  async fetchPrices(symbol: SymbolRecord, lookbackDays: number): Promise<PriceCandle[]> {
    const apiKey = appConfig.polygonApiKey ?? '';
    if (!apiKey) {
      this.logger.warn({ symbol: symbol.ticker }, 'Polygon API key missing');
      return [];
    }

    const to = new Date();
    const from = new Date(Date.now() - lookbackDays * msInDay);
    const url = `https://api.polygon.io/v2/aggs/ticker/${symbol.ticker}/range/1/day/${from.toISOString().slice(0, 10)}/${to
      .toISOString()
      .slice(0, 10)}?adjusted=true&sort=asc&limit=50000&apiKey=${apiKey}`;

    try {
      // Polygon free tier is 5 req/min; respect a small pause if multiple symbols are queued.
      await sleep(appConfig.priceRequestDelayMs);
      const response = await fetchWithRetry(url, {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
      });
      const json = (await response.json()) as PolygonAggResponse;
      const results = json.results ?? [];
      if (!results.length) {
        const reason = json.message || json.error || json.status || 'No data';
        this.logger.warn({ symbol: symbol.ticker, reason }, 'Polygon returned no data');
        return [];
      }

      const fetchedAt = new Date().toISOString();
      const candles: PriceCandle[] = results.map((row) => ({
        symbol: symbol.ticker,
        date: new Date(row.t).toISOString().slice(0, 10),
        open: row.o,
        high: row.h,
        low: row.l,
        close: row.c,
        volume: row.v,
        source: this.id,
        fetchedAt,
      }));

      this.logger.debug({ symbol: symbol.ticker, candles: candles.length }, 'Fetched Polygon monthly candles');
      return candles;
    } catch (error: any) {
      // Propagate rate-limit errors so the sync loop can fail-fast and leave
      // the remaining symbols for the next run. Other errors are swallowed
      // (return []) and counted as ordinary failures with backoff.
      if (error?.status === 429 || error?.message?.includes('429')) {
        this.logger.warn({ symbol: symbol.ticker }, 'Polygon rate limit (429) — propagating');
        throw error;
      }
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch Polygon prices');
      return [];
    }
  }
}
