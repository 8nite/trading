import { fetchWithRetry } from '../utils/http.js';
import { createLogger } from '../logger/index.js';

const logger = createLogger({ service: 'cik-lookup' });

interface CompanyTicker {
  cik_str: number;
  ticker: string;
  title: string;
}

class CikLookupService {
  private tickerToCik: Map<string, string> = new Map();
  private initialized = false;
  private initPromise: Promise<void> | null = null;

  async initialize(): Promise<void> {
    if (this.initialized) {
      return;
    }

    if (this.initPromise) {
      return this.initPromise;
    }

    // Reset on failure: otherwise a single failed fetch caches a rejected
    // promise and every getCik for the rest of the run reuses it, so ALL
    // EDGAR providers return null for the whole job.
    this.initPromise = this._fetchMappings().catch((error) => {
      this.initPromise = null;
      throw error;
    });
    return this.initPromise;
  }

  private async _fetchMappings(): Promise<void> {
    try {
      logger.info('Fetching SEC company tickers mapping...');

      const response = await fetchWithRetry('https://www.sec.gov/files/company_tickers.json', {
        headers: {
          'User-Agent': 'Stock-Analyst/1.0 (financial-analysis)',
          'Accept-Encoding': 'gzip, deflate',
          'Accept': 'application/json',
        },
        timeoutMs: 30000,
        retries: 3,
      });

      const data = await response.json();

      // The SEC file format is: { "0": {cik_str, ticker, title}, "1": {...}, ... }
      let count = 0;
      for (const key in data) {
        const entry = data[key] as CompanyTicker;
        if (entry.ticker && entry.cik_str) {
          // Pad CIK to 10 digits with leading zeros
          const cik = String(entry.cik_str).padStart(10, '0');
          this.tickerToCik.set(entry.ticker.toUpperCase(), cik);
          count++;
        }
      }

      this.initialized = true;
      logger.info({ count }, 'SEC company tickers mapping loaded');
    } catch (error) {
      logger.error({ error }, 'Failed to fetch SEC company tickers');
      throw error;
    }
  }

  async getCik(ticker: string): Promise<string | null> {
    if (!this.initialized) {
      await this.initialize();
    }

    const upper = ticker.toUpperCase();
    const direct = this.tickerToCik.get(upper);
    if (direct) return direct;
    // Tolerate dot-form duplicates left by the old dash→dot normalization
    // (e.g. BRK.B): SEC/Yahoo key on the dash form.
    if (upper.includes('.')) {
      const dashed = upper.replace(/\./g, '-');
      const viaDash = this.tickerToCik.get(dashed);
      if (viaDash) return viaDash;
    }
    return null;
  }

  getSize(): number {
    return this.tickerToCik.size;
  }
}

// Singleton instance
export const cikLookup = new CikLookupService();
