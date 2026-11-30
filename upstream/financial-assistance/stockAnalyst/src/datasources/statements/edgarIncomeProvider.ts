import { fetchWithRetry } from '../../utils/http.js';
import { sleep } from '../../utils/sleep.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { StatementPayload, StatementProvider } from './types.js';
import { SymbolRecord } from '../../types/stocks.js';
import { cikLookup } from '../../services/cikLookupService.js';
import { extractAnnualPoints, preferLatestSeries, toMetricPoints } from './edgarFactUtils.js';

const logger = createLogger({ provider: 'edgar-income' });

export class EdgarIncomeProvider implements StatementProvider {
  public readonly id = 'edgar-income';
  public readonly kind = 'income' as const;

  async fetch(symbol: SymbolRecord): Promise<StatementPayload | null> {
    const cik = await cikLookup.getCik(symbol.ticker);
    if (!cik) {
      logger.debug({ symbol: symbol.ticker }, 'CIK not found for symbol');
      return null;
    }

    try {
      await sleep(100); // SEC allows 10 req/sec, we'll be conservative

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
        logger.warn({ symbol: symbol.ticker }, 'No US-GAAP facts found');
        return null;
      }

      const revenuePoints = preferLatestSeries(
        extractAnnualPoints(facts, 'Revenues', 'USD'),
        extractAnnualPoints(facts, 'RevenueFromContractWithCustomerExcludingAssessedTax', 'USD'),
        extractAnnualPoints(facts, 'SalesRevenueNet', 'USD'),
      );

      const netIncomePoints = extractAnnualPoints(facts, 'NetIncomeLoss', 'USD');
      const operatingIncomePoints = extractAnnualPoints(facts, 'OperatingIncomeLoss', 'USD');

      const grossProfitPoints = preferLatestSeries(
        extractAnnualPoints(facts, 'GrossProfit', 'USD'),
        (() => {
          const costPoints = preferLatestSeries(
            extractAnnualPoints(facts, 'CostOfRevenue', 'USD'),
            extractAnnualPoints(facts, 'CostOfGoodsAndServicesSold', 'USD'),
            extractAnnualPoints(facts, 'CostOfGoodsSold', 'USD'),
          );
          if (revenuePoints.length === 0 || costPoints.length === 0) return [];
          const costByEnd = new Map(costPoints.map((p) => [p.end, p.value]));
          return revenuePoints
            .filter((p) => costByEnd.has(p.end))
            .map((p) => ({ end: p.end, value: p.value - (costByEnd.get(p.end) ?? 0) }));
        })(),
      );

      const operatingExpensesPoints = preferLatestSeries(
        extractAnnualPoints(facts, 'OperatingExpenses', 'USD'),
        extractAnnualPoints(facts, 'OperatingCostsAndExpenses', 'USD'),
        (() => {
          if (grossProfitPoints.length === 0 || operatingIncomePoints.length === 0) return [];
          const opIncomeByEnd = new Map(operatingIncomePoints.map((p) => [p.end, p.value]));
          return grossProfitPoints
            .filter((p) => opIncomeByEnd.has(p.end))
            .map((p) => ({ end: p.end, value: p.value - (opIncomeByEnd.get(p.end) ?? 0) }));
        })(),
      );

      const metrics = {
        revenue: toMetricPoints(revenuePoints),
        netIncome: toMetricPoints(netIncomePoints),
        operatingExpenses: toMetricPoints(operatingExpensesPoints),
        grossProfit: toMetricPoints(grossProfitPoints),
      };

      // Filter out empty arrays
      const filteredMetrics = Object.fromEntries(
        Object.entries(metrics).filter(([_, values]) => values.length > 0)
      );

      if (Object.keys(filteredMetrics).length === 0) {
        logger.warn({ symbol: symbol.ticker }, 'No income statement metrics found');
        return null;
      }

      logger.info({ symbol: symbol.ticker, metrics: Object.keys(filteredMetrics) }, 'Fetched income statement');

      return {
        symbol: symbol.ticker,
        kind: this.kind,
        metrics: filteredMetrics as any,
      };
    } catch (error) {
      logger.error({ symbol: symbol.ticker, error }, 'Failed to fetch income statement');
      return null;
    }
  }
}
