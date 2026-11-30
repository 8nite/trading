import { fetchWithRetry } from '../../utils/http.js';
import { sleep } from '../../utils/sleep.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { StatementPayload, StatementProvider } from './types.js';
import { SymbolRecord } from '../../types/stocks.js';
import { cikLookup } from '../../services/cikLookupService.js';
import { extractAnnualPoints, firstNonEmpty, toMetricPoints } from './edgarFactUtils.js';

const logger = createLogger({ provider: 'edgar-balance' });

export class EdgarBalanceSheetProvider implements StatementProvider {
  public readonly id = 'edgar-balance';
  public readonly kind = 'balance' as const;

  async fetch(symbol: SymbolRecord): Promise<StatementPayload | null> {
    const cik = await cikLookup.getCik(symbol.ticker);
    if (!cik) {
      logger.debug({ symbol: symbol.ticker }, 'CIK not found for symbol');
      return null;
    }

    try {
      await sleep(100);

      const url = `https://data.sec.gov/api/xbrl/companyfacts/CIK${cik}.json`;
      const response = await fetchWithRetry(url, {
        headers: {
          'User-Agent': 'Stock-Analyst/1.0 (financial-analysis)',
          'Accept-Encoding': 'gzip, deflate',
        },
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
      });

      const data = await response.json();
      const facts = data.facts?.['us-gaap'];

      if (!facts) {
        return null;
      }

      const currentAssets = extractAnnualPoints(facts, 'AssetsCurrent', 'USD');
      const totalAssets = extractAnnualPoints(facts, 'Assets', 'USD');
      const currentLiabilities = extractAnnualPoints(facts, 'LiabilitiesCurrent', 'USD');
      const totalLiabilities = extractAnnualPoints(facts, 'Liabilities', 'USD');

      const noncurrentAssets = firstNonEmpty(
        extractAnnualPoints(facts, 'AssetsNoncurrent', 'USD'),
        (() => {
          if (totalAssets.length === 0 || currentAssets.length === 0) return [];
          const currentByEnd = new Map(currentAssets.map((p) => [p.end, p.value]));
          return totalAssets
            .filter((p) => currentByEnd.has(p.end))
            .map((p) => ({ end: p.end, value: p.value - (currentByEnd.get(p.end) ?? 0) }));
        })(),
      );

      const noncurrentLiabilities = firstNonEmpty(
        extractAnnualPoints(facts, 'LiabilitiesNoncurrent', 'USD'),
        (() => {
          if (totalLiabilities.length === 0 || currentLiabilities.length === 0) return [];
          const currentByEnd = new Map(currentLiabilities.map((p) => [p.end, p.value]));
          return totalLiabilities
            .filter((p) => currentByEnd.has(p.end))
            .map((p) => ({ end: p.end, value: p.value - (currentByEnd.get(p.end) ?? 0) }));
        })(),
      );

      const metrics = {
        currentAssets: toMetricPoints(currentAssets),
        noncurrentAssets: toMetricPoints(noncurrentAssets),
        totalAssets: toMetricPoints(totalAssets),
        currentLiabilities: toMetricPoints(currentLiabilities),
        noncurrentLiabilities: toMetricPoints(noncurrentLiabilities),
        totalLiabilities: toMetricPoints(totalLiabilities),
        totalStockholdersEquity: toMetricPoints(extractAnnualPoints(facts, 'StockholdersEquity', 'USD')),
      };

      const filteredMetrics = Object.fromEntries(
        Object.entries(metrics).filter(([_, values]) => values.length > 0)
      );

      if (Object.keys(filteredMetrics).length === 0) {
        return null;
      }

      logger.info({ symbol: symbol.ticker, metrics: Object.keys(filteredMetrics) }, 'Fetched balance sheet');

      return {
        symbol: symbol.ticker,
        kind: this.kind,
        metrics: filteredMetrics as any,
      };
    } catch (error) {
      logger.error({ symbol: symbol.ticker, error }, 'Failed to fetch balance sheet');
      return null;
    }
  }
}
