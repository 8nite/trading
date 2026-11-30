import { fetchWithRetry } from '../../utils/http.js';
import { sleep } from '../../utils/sleep.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { StatementPayload, StatementProvider } from './types.js';
import { MetricPoint, SymbolRecord } from '../../types/stocks.js';
import { cikLookup } from '../../services/cikLookupService.js';
import { extractAnnualPoints, preferLatestSeries, toMetricPoints } from './edgarFactUtils.js';

const logger = createLogger({ provider: 'edgar-ratios' });

export class EdgarRatiosProvider implements StatementProvider {
  public readonly id = 'edgar-ratios';
  public readonly kind = 'ratios' as const;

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

      // Calculate ratios from raw metrics
      const revenuePoints = preferLatestSeries(
        extractAnnualPoints(facts, 'Revenues', 'USD'),
        extractAnnualPoints(facts, 'RevenueFromContractWithCustomerExcludingAssessedTax', 'USD'),
        extractAnnualPoints(facts, 'SalesRevenueNet', 'USD'),
      );
      const netIncomePoints = extractAnnualPoints(facts, 'NetIncomeLoss', 'USD');
      const equityPoints = extractAnnualPoints(facts, 'StockholdersEquity', 'USD');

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

      // EPS uses 'USD/shares' unit type, not 'USD'
      const epsPoints = preferLatestSeries(
        extractAnnualPoints(facts, 'EarningsPerShareBasic', 'USD/shares'),
        extractAnnualPoints(facts, 'EarningsPerShareDiluted', 'USD/shares'),
      );

      const metrics: Record<string, MetricPoint[]> = {};

      const epsSeries = toMetricPoints(epsPoints);
      if (epsSeries.length > 0) {
        metrics.EPS = epsSeries;
      }

      if (netIncomePoints.length > 0 && equityPoints.length > 0) {
        const netIncomeSeries = toMetricPoints(netIncomePoints);
        const equitySeries = toMetricPoints(equityPoints);
        const equityByYear = new Map(equitySeries.map((p) => [p.year, p.value]));
        const roe = netIncomeSeries
          .filter((p) => equityByYear.has(p.year))
          .map((p) => {
            const eq = equityByYear.get(p.year) ?? 0;
            return { year: p.year, value: eq ? (p.value / eq) * 100 : 0 };
          });
        if (roe.length > 0) metrics.ROE = roe;
      }

      if (grossProfitPoints.length > 0 && revenuePoints.length > 0) {
        const grossProfitSeries = toMetricPoints(grossProfitPoints);
        const revenueSeries = toMetricPoints(revenuePoints);
        const revenueByYear = new Map(revenueSeries.map((p) => [p.year, p.value]));
        const grossMargin = grossProfitSeries
          .filter((p) => revenueByYear.has(p.year))
          .map((p) => {
            const rev = revenueByYear.get(p.year) ?? 0;
            return { year: p.year, value: rev ? (p.value / rev) * 100 : 0 };
          });
        if (grossMargin.length > 0) metrics.grossMargin = grossMargin;
      }

      if (Object.keys(metrics).length === 0) {
        return null;
      }

      logger.info({ symbol: symbol.ticker, metrics: Object.keys(metrics) }, 'Calculated ratios');

      return {
        symbol: symbol.ticker,
        kind: this.kind,
        metrics: metrics as any,
      };
    } catch (error) {
      logger.error({ symbol: symbol.ticker, error }, 'Failed to calculate ratios');
      return null;
    }
  }
}
