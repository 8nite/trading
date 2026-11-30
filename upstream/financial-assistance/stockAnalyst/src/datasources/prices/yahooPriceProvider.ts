import { PriceProvider } from './types.js';
import type { PriceCandle, SymbolRecord } from '../../types/stocks.js';
import { fetchWithRetry } from '../../utils/http.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { sleep } from '../../utils/sleep.js';

interface YahooSession {
  cookie: string;
  crumb: string;
}

export class YahooPriceProvider implements PriceProvider {
  public readonly id = 'yahoo';
  private readonly logger = createLogger({ provider: 'yahoo-price' });
  private sessionPromise: Promise<YahooSession> | null = null;

  private async getSession(): Promise<YahooSession> {
    await sleep(appConfig.priceRequestDelayMs);
    if (appConfig.yahooCookie && appConfig.yahooCrumb) {
      return { cookie: appConfig.yahooCookie, crumb: appConfig.yahooCrumb };
    }
    if (!this.sessionPromise) {
      this.sessionPromise = this.createSession();
    }
    return this.sessionPromise;
  }

  private async createSession(): Promise<YahooSession> {
    const bootstrap = await fetchWithRetry('https://fc.yahoo.com', {
      timeoutMs: appConfig.requestTimeoutMs,
      retries: appConfig.maxRetries,
      skipOkCheck: true,
      headers: { 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36' },
    });
    const rawCookies =
      typeof bootstrap.headers.getSetCookie === 'function'
        ? bootstrap.headers.getSetCookie()
        : [bootstrap.headers.get('set-cookie') ?? ''];
    // Take the first cookie's name=value pair. Do NOT split the raw header
    // on commas: Expires=Thu, ... contains commas and corrupted the session.
    const cookie = (rawCookies[0] ?? '').split(';')[0]?.trim() ?? '';
    const crumbResponse = await fetchWithRetry('https://query1.finance.yahoo.com/v1/test/getcrumb', {
      timeoutMs: appConfig.requestTimeoutMs,
      retries: appConfig.maxRetries,
      headers: {
        cookie,
        'User-Agent': 'stock-analyst-bot',
      },
    });
    const crumb = (await crumbResponse.text()).trim();
    this.logger.debug({ cookie: Boolean(cookie), crumbLength: crumb.length }, 'Initialized Yahoo session');
    return { cookie, crumb };
  }

  private async download(symbol: SymbolRecord, lookbackDays: number, session: YahooSession) {
    await sleep(appConfig.priceRequestDelayMs);
    const nowSeconds = Math.floor(Date.now() / 1000);
    const startSeconds = Math.floor((Date.now() - lookbackDays * 24 * 60 * 60 * 1000) / 1000);
    const url =
      `https://query1.finance.yahoo.com/v7/finance/download/${symbol.ticker}` +
      `?period1=${startSeconds}&period2=${nowSeconds}&interval=1mo&events=history&includeAdjustedClose=true&crumb=${encodeURIComponent(
        session.crumb,
      )}`;
    const response = await fetchWithRetry(url, {
      timeoutMs: appConfig.requestTimeoutMs,
      retries: appConfig.maxRetries,
      headers: {
        'User-Agent': 'stock-analyst-bot',
        cookie: session.cookie,
      },
    });
    return response;
  }

  async fetchPrices(symbol: SymbolRecord, lookbackDays: number): Promise<PriceCandle[]> {
    try {
      const session = await this.getSession();
      return await this.fetchWithSession(symbol, lookbackDays, session);
    } catch (error) {
      if (error instanceof Error && /401|403/.test(error.message)) {
        this.logger.warn({ symbol: symbol.ticker }, 'Yahoo session expired, refreshing');
        this.sessionPromise = null;
        try {
          const session = await this.getSession();
          return await this.fetchWithSession(symbol, lookbackDays, session);
        } catch (err) {
          this.logger.error({ symbol: symbol.ticker, err }, 'Failed to fetch Yahoo prices after refresh');
          return [];
        }
      }
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch Yahoo prices');
      return [];
    }
  }

  private async fetchWithSession(symbol: SymbolRecord, lookbackDays: number, session: YahooSession) {
    const response = await this.download(symbol, lookbackDays, session);
    const csv = await response.text();
    const lines = csv.trim().split(/\r?\n/);
    if (lines.length <= 1) {
      return [];
    }
    lines.shift();
    const fetchedAt = new Date().toISOString();
    const candles: PriceCandle[] = [];
    for (const line of lines) {
      const [date, open, high, low, close, adjClose, volume] = line.split(',');
      if (!date || date === 'null') {
        continue;
      }
      if ([open, high, low, close].some((value) => value === undefined || value === 'null')) {
        continue;
      }
      const parsedOpen = Number(open);
      const parsedHigh = Number(high);
      const parsedLow = Number(low);
      const parsedClose = Number(close);
      const parsedVolume = Number(volume ?? '0');

      // Skip rows with invalid (NaN/Infinity) values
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
        source: this.id,
        fetchedAt,
      });
    }
    this.logger.debug({ symbol: symbol.ticker, candles: candles.length }, 'Fetched Yahoo candles');
    return candles;
  }
}
