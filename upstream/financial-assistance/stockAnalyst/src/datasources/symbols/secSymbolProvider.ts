import { createLogger } from '../../logger/index.js';
import { fetchWithRetry } from '../../utils/http.js';
import { SymbolRecord } from '../../types/stocks.js';
import { SymbolProvider } from './types.js';

type SecExchangeResponse = {
  fields: string[];
  data: Array<[number, string, string, string]>;
};

const isValidTicker = (ticker: string) => /^[A-Z0-9.-]{1,15}$/.test(ticker);
const normalizeTicker = (ticker: string) => {
  // Keep the SEC dash form as canonical (e.g. BRK-B): CIK lookup, Yahoo and
  // Polygon all key on the dash form. A previous revision normalized to
  // dots (BRK.B), splitting the DB into dash/dot duplicate rows and making
  // every dot-form ticker miss CIK + Yahoo lookups.
  return ticker.trim().toUpperCase();
};

export class SecSymbolProvider implements SymbolProvider {
  public readonly id = 'sec';
  private readonly logger = createLogger({ provider: 'sec-symbol' });

  async fetchSymbols(): Promise<SymbolRecord[]> {
    this.logger.info('Fetching symbol list from SEC company_tickers_exchange.json');
    const response = await fetchWithRetry('https://www.sec.gov/files/company_tickers_exchange.json', {
      headers: {
        'User-Agent': 'Stock-Analyst/1.0 (financial-analysis)',
        'Accept-Encoding': 'gzip, deflate',
        Accept: 'application/json',
      },
      timeoutMs: 30000,
      retries: 3,
    });

    const json = (await response.json()) as SecExchangeResponse;
    if (!json?.fields || !Array.isArray(json.data)) {
      throw new Error('Unexpected SEC exchange symbols response');
    }

    const tickerIndex = json.fields.indexOf('ticker');
    const nameIndex = json.fields.indexOf('name');
    const exchangeIndex = json.fields.indexOf('exchange');
    if (tickerIndex === -1 || nameIndex === -1 || exchangeIndex === -1) {
      throw new Error(`Unexpected SEC exchange symbols schema: ${json.fields.join(',')}`);
    }

    const now = new Date().toISOString();
    const records: SymbolRecord[] = [];
    for (const row of json.data) {
      const tickerRaw = normalizeTicker(String(row[tickerIndex] ?? ''));
      if (!tickerRaw || !isValidTicker(tickerRaw) || tickerRaw.includes('^')) continue;
      const name = String(row[nameIndex] ?? '').trim();
      const exchange = String(row[exchangeIndex] ?? '').trim() || 'US';
      const record: SymbolRecord = {
        ticker: tickerRaw,
        exchange,
        active: true,
        source: this.id,
        fetchedAt: now,
      };
      if (name) {
        record.name = name;
      }
      records.push(record);
    }

    // Deduplicate by ticker (keep first occurrence).
    const seen = new Set<string>();
    const unique = records.filter((r) => {
      if (seen.has(r.ticker)) return false;
      seen.add(r.ticker);
      return true;
    });

    this.logger.info({ count: unique.length }, 'Loaded symbols from SEC');
    return unique;
  }
}
