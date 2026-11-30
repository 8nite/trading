import { fetchWithRetry } from '../../utils/http.js';
import { sleep } from '../../utils/sleep.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { StatementPayload, StatementProvider } from './types.js';
import { MetricPoint, SymbolRecord } from '../../types/stocks.js';
import { parseYear, dedupeAndSort } from './seriesUtils.js';

interface FmpBalanceResponse {
  date: string;
  totalCurrentAssets?: number;
  totalNonCurrentAssets?: number;
  totalCurrentLiabilities?: number;
  totalNonCurrentLiabilities?: number;
  totalLiabilities?: number;
  totalAssets?: number;
  totalStockholdersEquity?: number;
}

export class FmpBalanceSheetProvider implements StatementProvider {
  public readonly id = 'fmp-balance';
  public readonly kind = 'balance' as const;
  private readonly logger = createLogger({ provider: this.id });

  async fetch(symbol: SymbolRecord): Promise<StatementPayload | null> {
    // No demo-key fallback: the FMP demo key only serves AAPL.
    const apiKey = appConfig.fmpApiKey;
    if (!apiKey) {
      this.logger.warn({ symbol: symbol.ticker }, 'FMP API key missing, skipping balance sheet fetch');
      return null;
    }
    const url = `https://financialmodelingprep.com/api/v3/balance-sheet-statement/${symbol.ticker}?period=annual&limit=10&apikey=${apiKey}`;
    try {
      await sleep(appConfig.fundamentalsRequestDelayMs);
      const response = await fetchWithRetry(url, {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
      });
      const json = (await response.json()) as FmpBalanceResponse[];
      const metrics: Record<
        'currentAssets' | 'noncurrentAssets' | 'currentLiabilities' | 'noncurrentLiabilities' | 'totalAssets' | 'totalStockholdersEquity',
        MetricPoint[]
      > = {
        currentAssets: [],
        noncurrentAssets: [],
        currentLiabilities: [],
        noncurrentLiabilities: [],
        totalAssets: [],
        totalStockholdersEquity: [],
      };
      for (const entry of json ?? []) {
        const year = parseYear(entry.date);
        if (!year) continue;
        // Skip missing fields (NaN filtered by dedupeAndSort) instead of
        // injecting 0, which drags averages and fakes strict-window passes.
        const num = (v: number | undefined | null): number => (v == null ? NaN : Number(v));
        const totalAssets = num(entry.totalAssets);
        const currentAssets = num(entry.totalCurrentAssets);
        const nonCurrentAssets =
          entry.totalNonCurrentAssets != null
            ? num(entry.totalNonCurrentAssets)
            : Number.isFinite(totalAssets) && Number.isFinite(currentAssets)
              ? totalAssets - currentAssets
              : NaN;
        const currentLiabilities = num(entry.totalCurrentLiabilities);
        const nonCurrentLiabilities =
          entry.totalNonCurrentLiabilities != null
            ? num(entry.totalNonCurrentLiabilities)
            : entry.totalLiabilities != null && Number.isFinite(currentLiabilities)
              ? num(entry.totalLiabilities) - currentLiabilities
              : NaN;
        metrics.currentAssets.push({ year, value: currentAssets });
        metrics.noncurrentAssets.push({ year, value: Number(nonCurrentAssets) });
        metrics.currentLiabilities.push({ year, value: currentLiabilities });
        metrics.noncurrentLiabilities.push({ year, value: Number(nonCurrentLiabilities) });
        metrics.totalAssets.push({ year, value: totalAssets });
        metrics.totalStockholdersEquity.push({ year, value: num(entry.totalStockholdersEquity) });
      }
      for (const key of Object.keys(metrics) as Array<keyof typeof metrics>) {
        metrics[key] = dedupeAndSort(metrics[key]);
      }
      if (Object.values(metrics).every((arr) => arr.length === 0)) {
        return null;
      }
      return {
        symbol: symbol.ticker,
        kind: this.kind,
        metrics,
      };
    } catch (error) {
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch balance sheet');
      return null;
    }
  }
}
