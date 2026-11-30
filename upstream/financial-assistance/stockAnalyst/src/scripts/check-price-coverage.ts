
import {
  getPricesCollection,
  getSymbolCollection,
} from '../db/repositories.js';
import { createLogger } from '../logger/index.js';
import { PriceCandle } from '../types/stocks.js';

const logger = createLogger({ service: 'check-price-coverage' });

const ONE_DAY_MS = 24 * 60 * 60 * 1000;
const REQUIRED_DAYS = 365;

const formatDate = (d: Date) => d.toISOString().split('T')[0];

const checkCoverage = async () => {
  const symbols = await getSymbolCollection();
  const pricesCollection = await getPricesCollection();
  
  const activeSymbols = symbols.where((s) => s.active);
  logger.info(`Checking price coverage for ${activeSymbols.length} active symbols...`);

  const results = {
    total: activeSymbols.length,
    passed: 0,
    failed: 0,
    details: [] as any[],
  };

  const now = new Date();
  const oneYearAgo = new Date(now.getTime() - (REQUIRED_DAYS * ONE_DAY_MS));

  for (const symbol of activeSymbols) {
    // Get all prices for this symbol
    const prices = pricesCollection
      .chain()
      .find({ symbol: symbol.ticker })
      .simplesort('date', false) // ascending
      .data();

    if (prices.length === 0) {
      results.failed++;
      results.details.push({
        symbol: symbol.ticker,
        status: 'NO_DATA',
        reason: 'No price data found',
      });
      continue;
    }

    if (!prices[0]?.date || !prices[prices.length - 1]?.date) continue;

    const firstDate = new Date(prices[0]!.date);
    const lastDate = new Date(prices[prices.length - 1]!.date);
    
    // Check coverage duration
    const coverageDays = (lastDate.getTime() - firstDate.getTime()) / ONE_DAY_MS;
    const hasOneYear = firstDate <= oneYearAgo;

    // Check for gaps > 4 days (allow for long weekends/holidays)
    let maxGap = 0;
    let gaps = 0;
    for (let i = 1; i < prices.length; i++) {
        if (!prices[i]?.date || !prices[i-1]?.date) continue;
        const prev = new Date(prices[i-1]!.date);
        const curr = new Date(prices[i]!.date);
        const diffDays = (curr.getTime() - prev.getTime()) / ONE_DAY_MS;
        if (diffDays > 5) { // More than 5 days means a week gap roughly
            maxGap = Math.max(maxGap, diffDays);
            gaps++;
        }
    }

    const status = hasOneYear ? 'OK' : 'INCOMPLETE';
    if (status === 'OK') results.passed++;
    else results.failed++;

    if (status !== 'OK' || gaps > 0) {
        results.details.push({
            symbol: symbol.ticker,
            status,
            firstDate: formatDate(firstDate),
            lastDate: formatDate(lastDate),
            coverageDays: Math.floor(coverageDays),
            count: prices.length,
            gapsCount: gaps,
            maxGapDays: Math.floor(maxGap)
        });
    }
  }

  console.log('\n=== Coverage Check Results ===');
  console.log(`Total Active Symbols: ${results.total}`);
  console.log(`Passed (>= 1 year):   ${results.passed}`);
  console.log(`Failed (< 1 year):    ${results.failed}`);
  console.log('==============================');
  
  if (results.details.length > 0) {
    console.log('\nIssues Found (Incomplete or Gaps):');
    console.table(results.details);
  } else {
    console.log('\nAll active symbols have complete 1-year data!');
  }
};

checkCoverage().catch((err) => {
  logger.error({ err }, 'Script failed');
  process.exit(1);
});
