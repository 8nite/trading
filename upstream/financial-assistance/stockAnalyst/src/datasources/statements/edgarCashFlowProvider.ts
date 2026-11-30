import { fetchWithRetry } from '../../utils/http.js';
import { sleep } from '../../utils/sleep.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { StatementPayload, StatementProvider } from './types.js';
import { SymbolRecord } from '../../types/stocks.js';
import { cikLookup } from '../../services/cikLookupService.js';
import { extractAnnualPoints, toMetricPoints } from './edgarFactUtils.js';

const logger = createLogger({ provider: 'edgar-cashflow' });

export class EdgarCashFlowProvider implements StatementProvider {
  public readonly id = 'edgar-cashflow';
  public readonly kind = 'cashflow' as const;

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

      const metrics = {
        CFO: toMetricPoints(extractAnnualPoints(facts, 'NetCashProvidedByUsedInOperatingActivities', 'USD')),
        CFI: toMetricPoints(extractAnnualPoints(facts, 'NetCashProvidedByUsedInInvestingActivities', 'USD')),
        CFF: toMetricPoints(extractAnnualPoints(facts, 'NetCashProvidedByUsedInFinancingActivities', 'USD')),
      };

      const filteredMetrics = Object.fromEntries(
        Object.entries(metrics).filter(([_, values]) => values.length > 0)
      );

      if (Object.keys(filteredMetrics).length === 0) {
        return null;
      }

      logger.info({ symbol: symbol.ticker, metrics: Object.keys(filteredMetrics) }, 'Fetched cash flow');

      return {
        symbol: symbol.ticker,
        kind: this.kind,
        metrics: filteredMetrics as any,
      };
    } catch (error) {
      logger.error({ symbol: symbol.ticker, error }, 'Failed to fetch cash flow');
      return null;
    }
  }
}
