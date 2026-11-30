import { FundamentalsProvider } from './types.js';
import { FundamentalsRecord, SymbolRecord } from '../../types/stocks.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { fetchWithRetry } from '../../utils/http.js';
import { sleep } from '../../utils/sleep.js';

// Helper for safe parsing
const parseNumber = (value: number | string | undefined | null): number | undefined => {
  if (value === undefined || value === null) return undefined;
  if (typeof value === 'number') return Number.isFinite(value) ? value : undefined;
  if (typeof value === 'string') {
    const clean = value.replace(/,/g, '');
    const num = Number(clean);
    return Number.isFinite(num) ? num : undefined;
  }
  return undefined;
};

type TiingoMetaResponse = {
  ticker: string;
  beta?: number | string;
  peRatio?: number | string;
  pegRatio?: number | string;
  eps?: number | string;
  marketCap?: number | string;
};

export class TiingoFundamentalsProvider implements FundamentalsProvider {
  public readonly id = 'tiingo';
  private readonly logger = createLogger({ provider: this.id });

  async fetchFundamentals(symbol: SymbolRecord): Promise<FundamentalsRecord | null> {
    const apiKey = appConfig.tiingoApiKey ?? '';
    if (!apiKey) {
      this.logger.warn({ symbol: symbol.ticker }, 'Tiingo API key missing');
      return null;
    }
    await sleep(appConfig.fundamentalsRequestDelayMs);

    const url = `https://api.tiingo.com/tiingo/daily/${encodeURIComponent(symbol.ticker)}?token=${apiKey}`;
    try {
      const response = await fetchWithRetry(url, {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
        retryDelayMs: appConfig.fundamentalsRequestDelayMs,
        retryOnStatus: [429, 500, 502, 503, 504],
        skipOkCheck: true,
      });
      if (!response.ok) {
        const status = response.status;
        // 404 = ticker simply not covered: clean miss, try next provider.
        if (status === 404) {
          this.logger.warn({ symbol: symbol.ticker, status }, 'Tiingo fundamentals unavailable');
          return null;
        }
        // 429/5xx after retries = provider exhausted: throw so the
        // fundamentals fail-fast counter trips instead of grinding ~8k symbols.
        if (status === 429 || status >= 500) {
          const error = new Error(`Request failed with status ${status}`) as Error & { status?: number };
          error.status = status;
          throw error;
        }
        this.logger.warn({ symbol: symbol.ticker, status }, 'Tiingo fundamentals unavailable');
        return null;
      }

      // Check content type to ensure we're getting JSON, not an HTML error page
      const contentType = response.headers.get('content-type') || '';
      if (!contentType.includes('application/json')) {
        const error = new Error('Tiingo returned non-JSON content (likely rate limited)') as Error & { status?: number };
        error.status = 429;
        throw error;
      }

      const json = (await response.json()) as TiingoMetaResponse;
      if (!json || !json.ticker) {
        this.logger.warn({ symbol: symbol.ticker }, 'Tiingo returned no fundamentals');
        return null;
      }

      const record: FundamentalsRecord = {
        symbol: symbol.ticker,
        source: this.id,
        fetchedAt: new Date().toISOString(),
      };

      // Map Tiingo fields to our record
      const beta = parseNumber(json.beta);
      if (beta !== undefined) record.beta = beta;

      const pe = parseNumber(json.peRatio);
      if (pe !== undefined) record.pe = pe;

      const peg = parseNumber(json.pegRatio);
      if (peg !== undefined) record.peg = peg;

      // Accept record if we have ANY fundamentals data


      // Accept record if we have ANY fundamentals data
      // Log if we're missing expected fields but still return the record
      if (!record.beta && !record.pe && !record.peg) {
        this.logger.debug({ symbol: symbol.ticker }, 'Tiingo returned minimal fundamentals (no beta/pe/peg)');
      }

      return record;
    } catch (error) {
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch Tiingo fundamentals');
      return null;
    }
  }
}
