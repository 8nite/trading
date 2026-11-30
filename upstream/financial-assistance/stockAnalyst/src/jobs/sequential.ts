import { appConfig } from '../config/index.js';
import { createFundamentalsProviders, createPriceProvider } from '../datasources/providerFactory.js';
import { getFundamentalsCollection, getPricesCollection, getSymbolCollection, upsertFundamental, upsertPrice } from '../db/repositories.js';
import { createLogger } from '../logger/index.js';
import { AnalysisService } from '../services/analysisService.js';
import { aggregateCandles } from '../utils/priceAggregation.js';
import { runSymbolsJob } from './symbols.js';

const logger = createLogger({ job: 'sequential-all' });

export const runSequentialJob = async () => {
  // Ensure symbols are populated first
  await runSymbolsJob();
  const symbolsCollection = await getSymbolCollection();
  const pricesCollection = await getPricesCollection();
  const fundamentalsCollection = await getFundamentalsCollection();
  const manualTickers = appConfig.priceSymbols.length > 0 ? appConfig.priceSymbols : appConfig.fundamentalsSymbols;
  const manualMode = manualTickers.length > 0;
  const rawSymbols = manualMode ? symbolsCollection.where((s) => manualTickers.includes(s.ticker)) : symbolsCollection.where((s) => s.active);

  const getLastUpdated = (ticker: string) => {
    const latestPrice = pricesCollection
      .chain()
      .find({ symbol: ticker })
      .simplesort('fetchedAt', true)
      .limit(1)
      .data()[0] as { fetchedAt?: string } | undefined;
    const fundamentals = fundamentalsCollection.findOne({ symbol: ticker }) as { fetchedAt?: string } | null;
    const priceTs = latestPrice?.fetchedAt ? Date.parse(latestPrice.fetchedAt) : 0;
    const fundTs = fundamentals?.fetchedAt ? Date.parse(fundamentals.fetchedAt) : 0;
    return Math.min(priceTs || 0, fundTs || 0) || Math.max(priceTs, fundTs);
  };

  const symbols = [...rawSymbols].sort((a, b) => getLastUpdated(a.ticker) - getLastUpdated(b.ticker));

  const priceProvider = createPriceProvider();
  const fundamentalsProviders = createFundamentalsProviders();

  let priceCandles = 0;
  let fundamentalsUpdated = 0;

  for (const symbol of symbols) {
    logger.info({ symbol: symbol.ticker }, 'Processing symbol');

    const priceTask = (async () => {
      try {
        const rawCandles = await priceProvider.fetchPrices(symbol, appConfig.analysisLookbackDays);
        const candles = aggregateCandles(rawCandles, appConfig.priceInterval);
        for (const candle of candles) {
          await upsertPrice(candle);
          priceCandles += 1;
        }
        logger.info({ symbol: symbol.ticker, candles: candles.length, provider: priceProvider.id }, 'Sequential price sync done');
      } catch (error) {
        logger.error({ symbol: symbol.ticker, err: error }, 'Sequential price sync failed');
      }
    })();

    const fundamentalsTask = (async () => {
      for (const provider of fundamentalsProviders) {
        try {
          const payload = await provider.fetchFundamentals(symbol);
          if (!payload || Object.keys(payload).length === 0) {
            continue;
          }
          await upsertFundamental({
            symbol: symbol.ticker,
            ...payload,
            source: provider.id,
            fetchedAt: new Date().toISOString(),
          });
          fundamentalsUpdated += 1;
          logger.info({ symbol: symbol.ticker, provider: provider.id }, 'Sequential fundamentals sync done');
        } catch (error) {
          logger.error({ symbol: symbol.ticker, provider: provider.id, err: error }, 'Sequential fundamentals sync failed');
        }
      }
    })();

    await Promise.all([priceTask, fundamentalsTask]);
  }

  const analysisService = new AnalysisService();
  const analyzed = await analysisService.run();

  logger.info({ symbols: symbols.length, priceCandles, fundamentalsUpdated, analyzed }, 'Sequential all job complete');
  return { symbols: symbols.length, priceCandles, fundamentalsUpdated, analyzed };
};
