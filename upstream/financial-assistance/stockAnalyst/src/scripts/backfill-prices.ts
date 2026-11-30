/**
 * Backfill historical daily prices for technical analysis.
 * Prioritizes top symbols by market cap or a custom list.
 * 
 * Usage:
 *   npx tsx src/scripts/backfill-prices.ts [--all | --top=500 | --symbols=AAPL,MSFT,GOOGL]
 */

import { appConfig } from '../config/index.js';
import { PolygonPriceProvider } from '../datasources/prices/polygonPriceProvider.js';
import {
  getPricesCollection,
  getSymbolCollection,
  getFundamentalsCollection,
  upsertPrice,
} from '../db/repositories.js';
import { createLogger } from '../logger/index.js';
import { SymbolRecord } from '../types/stocks.js';

const logger = createLogger({ service: 'backfill-prices' });
const provider = new PolygonPriceProvider();

const LOOKBACK_DAYS = 730; // 2 years
const RATE_LIMIT_DELAY_MS = 12500; // 12.5 seconds for 5 req/min

const parseArgs = () => {
  const args = process.argv.slice(2);
  for (const arg of args) {
    if (arg === '--all') return { mode: 'all' as const };
    if (arg.startsWith('--top=')) {
      const parts = arg.split('=');
      if (parts[1]) {
        const count = parseInt(parts[1], 10);
        return { mode: 'top' as const, count };
      }
    }
    if (arg.startsWith('--symbols=')) {
      const parts = arg.split('=');
      if (parts[1]) {
        const symbols = parts[1].split(',').map(s => s.trim().toUpperCase());
        return { mode: 'symbols' as const, symbols };
      }
    }
  }
  // Default: top 100 by market cap
  return { mode: 'top' as const, count: 100 };
};
// ...
// In the loop


const getTopSymbolsByMarketCap = async (limit: number): Promise<string[]> => {
  const fundamentals = await getFundamentalsCollection();
  const all = fundamentals.data();
  
  // Sort by market cap descending, take top N
  const sorted = all
    .filter((f) => f.marketCap && f.marketCap > 0)
    .sort((a, b) => (b.marketCap ?? 0) - (a.marketCap ?? 0))
    .slice(0, limit);
  
  return sorted.map((f) => f.symbol);
};

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

const backfill = async () => {
  const args = parseArgs();
  logger.info({ args }, 'Starting backfill');

  const symbolsCollection = await getSymbolCollection();
  let targetSymbols: string[] = [];

  if (args.mode === 'symbols') {
    targetSymbols = args.symbols;
  } else if (args.mode === 'top') {
    targetSymbols = await getTopSymbolsByMarketCap(args.count);
    logger.info(`Fetched top ${targetSymbols.length} symbols by market cap`);
  } else {
    // All active symbols
    const active = symbolsCollection.where((s) => s.active);
    targetSymbols = active.map((s) => s.ticker);
  }

  logger.info(`Will backfill ${targetSymbols.length} symbols with ${LOOKBACK_DAYS} days of data`);

  let successCount = 0;
  let failCount = 0;
  let totalCandles = 0;

  for (let i = 0; i < targetSymbols.length; i++) {
    const ticker = targetSymbols[i]!;
    const existing = symbolsCollection.findOne({ ticker });
    const symbolRecord: SymbolRecord = existing ? existing : {
      ticker,
      exchange: 'US',
      active: true,
      source: 'backfill',
      fetchedAt: new Date().toISOString(),
    };

    try {
      logger.info({ progress: `${i + 1}/${targetSymbols.length}`, ticker }, 'Fetching...');
      
      const candles = await provider.fetchPrices(symbolRecord, LOOKBACK_DAYS);
      
      if (candles.length > 0) {
        await Promise.all(candles.map((c) => upsertPrice(c)));
        totalCandles += candles.length;
        successCount++;
        logger.info({ ticker, candles: candles.length }, 'Done');
      } else {
        failCount++;
        logger.warn({ ticker }, 'No data returned');
      }
    } catch (error: any) {
      failCount++;
      logger.error({ ticker, err: error }, 'Failed');
    }

    // Rate limiting (skip delay on last symbol)
    if (i < targetSymbols.length - 1) {
      await sleep(RATE_LIMIT_DELAY_MS);
    }
  }

  console.log('\n=== Backfill Complete ===');
  console.log(`Symbols processed: ${targetSymbols.length}`);
  console.log(`Success: ${successCount}`);
  console.log(`Failed: ${failCount}`);
  console.log(`Total candles stored: ${totalCandles}`);
};

backfill().catch((err) => {
  logger.error({ err }, 'Backfill failed');
  process.exit(1);
});
