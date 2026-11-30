import { FundamentalsProvider, FundamentalsPayload } from './types.js';
import { SymbolRecord } from '../../types/stocks.js';
import { fetchWithRetry } from '../../utils/http.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { sleep } from '../../utils/sleep.js';

interface FmpProfileResponse {
  symbol: string;
  beta?: number;
  pe?: number;
  peg?: number;
  lastDiv?: number;
  changesPercentage?: string;
  companyName?: string;
  range?: string;
  website?: string;
  description?: string;
  ceo?: string;
  sector?: string;
  industry?: string;
}

type FieldKey = 'beta' | 'pe' | 'peg' | 'epsGrowth';

export class FmpFundamentalsProvider implements FundamentalsProvider {
  public readonly id: string;
  private readonly logger: ReturnType<typeof createLogger>;

  constructor(private readonly fields: FieldKey[] = ['beta', 'pe', 'peg', 'epsGrowth'], id = 'fmp') {
    this.id = id;
    this.logger = createLogger({ provider: this.id });
  }

  async fetchFundamentals(symbol: SymbolRecord): Promise<FundamentalsPayload | null> {
    // No demo-key fallback: the FMP demo key only serves AAPL.
    const apiKey = appConfig.fmpApiKey;
    if (!apiKey) {
      this.logger.warn({ symbol: symbol.ticker }, 'FMP API key missing, skipping fundamentals fetch');
      return null;
    }
    const url = `https://financialmodelingprep.com/api/v3/profile/${symbol.ticker}?apikey=${apiKey}`;
    try {
      await sleep(appConfig.fundamentalsRequestDelayMs);
      const response = await fetchWithRetry(url, {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
      });
      const json = (await response.json()) as FmpProfileResponse[];
      const first = json?.[0];
      if (!first) {
        this.logger.warn({ symbol: symbol.ticker }, 'FMP returned no data');
        return null;
      }
      const record: FundamentalsPayload = {};
      if (this.fields.includes('beta') && typeof first.beta === 'number') record.beta = first.beta;
      if (this.fields.includes('pe') && typeof first.pe === 'number') record.pe = first.pe;
      if (this.fields.includes('peg') && typeof first.peg === 'number') record.peg = first.peg;
      if (this.fields.includes('epsGrowth') && first.changesPercentage) {
        const parsed = Number(first.changesPercentage.replace('%', ''));
        if (!Number.isNaN(parsed)) {
          record.epsGrowth = parsed;
        }
      }
      if (typeof first.sector === 'string' && first.sector.trim()) record.sector = first.sector.trim();
      if (typeof first.industry === 'string' && first.industry.trim()) record.industry = first.industry.trim();
      return record;
    } catch (error) {
      this.logger.error({ err: error, symbol: symbol.ticker }, 'Failed to fetch fundamentals');
      return null;
    }
  }
}
