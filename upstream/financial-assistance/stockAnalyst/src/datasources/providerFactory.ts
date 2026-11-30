import { appConfig } from '../config/index.js';
import { FileSymbolProvider } from './symbols/fileSymbolProvider.js';
import { MockSymbolProvider } from './symbols/mockSymbolProvider.js';
import { SecSymbolProvider } from './symbols/secSymbolProvider.js';
import { SymbolProvider } from './symbols/types.js';
import { PriceProvider } from './prices/types.js';
import { StooqPriceProvider } from './prices/stooqPriceProvider.js';
import { FmpPriceProvider } from './prices/fmpPriceProvider.js';
import { PolygonPriceProvider } from './prices/polygonPriceProvider.js';
import { TiingoPriceProvider } from './prices/tiingoPriceProvider.js';
import { YahooPriceProvider } from './prices/yahooPriceProvider.js';
import { AlphaVantagePriceProvider } from './prices/alphaVantagePriceProvider.js';
import { FundamentalsProvider } from './fundamentals/types.js';
import { FmpFundamentalsProvider } from './fundamentals/fmpFundamentalsProvider.js';
import { MockFundamentalsProvider } from './fundamentals/mockFundamentalsProvider.js';
import { YahooFundamentalsProvider } from './fundamentals/yahooFundamentalsProvider.js';
import { AlphaVantageFundamentalsProvider } from './fundamentals/alphaVantageFundamentalsProvider.js';
import { PolygonFundamentalsProvider } from './fundamentals/polygonFundamentalsProvider.js';
import { TiingoFundamentalsProvider } from './fundamentals/tiingoFundamentalsProvider.js';
import { FinnhubFundamentalsProvider } from './fundamentals/finnhubFundamentalsProvider.js';
import { StatementProvider } from './statements/types.js';
import { FmpRatiosProvider } from './statements/fmpRatiosProvider.js';
import { FmpCashFlowProvider } from './statements/fmpCashFlowProvider.js';
import { FmpBalanceSheetProvider } from './statements/fmpBalanceSheetProvider.js';
import { FmpIncomeProvider } from './statements/fmpIncomeProvider.js';
import { CsvRatiosProvider } from './statements/csvRatiosProvider.js';
import { CsvCashFlowProvider } from './statements/csvCashFlowProvider.js';
import { CsvBalanceSheetProvider } from './statements/csvBalanceSheetProvider.js';
import { CsvIncomeProvider } from './statements/csvIncomeProvider.js';
import { EdgarRatiosProvider } from './statements/edgarRatiosProvider.js';
import { EdgarCashFlowProvider } from './statements/edgarCashFlowProvider.js';
import { EdgarBalanceSheetProvider } from './statements/edgarBalanceSheetProvider.js';
import { EdgarIncomeProvider } from './statements/edgarIncomeProvider.js';

export const createSymbolProvider = (): SymbolProvider => {
  switch (appConfig.symbolSource) {
    case 'mock':
      return new MockSymbolProvider();
    case 'sec':
      return new SecSymbolProvider();
    case 'file':
    default:
      return new FileSymbolProvider(appConfig.symbolFile);
  }
};

export const createPriceProvider = (): PriceProvider => {
  switch (appConfig.priceSource) {
    case 'tiingo':
      return new TiingoPriceProvider();
    case 'polygon':
      return new PolygonPriceProvider();
    case 'yahoo':
      return new YahooPriceProvider();
    case 'fmp':
      return new FmpPriceProvider();
    case 'alphavantage':
      return new AlphaVantagePriceProvider();
    case 'stooq':
    default:
      return new StooqPriceProvider();
  }
};

const pickFundamentalsProvider = (fields?: ('beta' | 'pe' | 'peg' | 'epsGrowth')[]) => {
  switch (appConfig.fundamentalsSource) {
    case 'mock':
      return new MockFundamentalsProvider();
    case 'yahoo':
      return new YahooFundamentalsProvider();
    case 'tiingo':
      return new TiingoFundamentalsProvider();
    case 'polygon':
      return new PolygonFundamentalsProvider();
    case 'alphavantage':
      return new AlphaVantageFundamentalsProvider();
    case 'finnhub':
      return new FinnhubFundamentalsProvider();
    case 'fmp':
    default:
      return new FmpFundamentalsProvider(fields);
  }
};

export const createFundamentalsProviders = (): FundamentalsProvider[] => {
  const providers: FundamentalsProvider[] = [];

  // Support 'multi' source to use multiple providers for best coverage
  if (appConfig.fundamentalsSource === 'multi') {
    // PRIORITY ORDER (most important for data coverage):
    // 1. Yahoo FIRST: unlimited free API, now provides rich data (profitMargin,
    //    operatingMargin, ROE, EV/EBITDA, P/B, sector, industry, growth metrics)
    // 2. Tiingo LAST: fallback for basic fields (beta, pe, peg) only
    // NOTE: AlphaVantage intentionally excluded — free tier is 25 req/day and
    // OVERVIEW is now a premium endpoint (0% yield, every call returns the
    // "premium endpoint" notice). Including it doubled per-symbol latency for
    // zero coverage and tripped the fail-fast with 100 guaranteed failures.
    providers.push(new YahooFundamentalsProvider());
    providers.push(new TiingoFundamentalsProvider());
  } else {
    // Use the configured provider (single source)
    const mainProvider = pickFundamentalsProvider();
    providers.push(mainProvider);
  }

  return providers;
};

export const createBetaFundamentalsProvider = (): FundamentalsProvider => pickFundamentalsProvider(['beta']);

export const createPeFundamentalsProvider = (): FundamentalsProvider => pickFundamentalsProvider(['pe']);

export const createPegFundamentalsProvider = (): FundamentalsProvider => pickFundamentalsProvider(['peg', 'epsGrowth']);

export const createRatiosStatementProvider = (): StatementProvider => {
  const source = appConfig.statementsSource;
  if (source === 'edgar') return new EdgarRatiosProvider();
  if (source === 'csv') return new CsvRatiosProvider();
  return new FmpRatiosProvider();
};

export const createCashFlowStatementProvider = (): StatementProvider => {
  const source = appConfig.statementsSource;
  if (source === 'edgar') return new EdgarCashFlowProvider();
  if (source === 'csv') return new CsvCashFlowProvider();
  return new FmpCashFlowProvider();
};

export const createBalanceStatementProvider = (): StatementProvider => {
  const source = appConfig.statementsSource;
  if (source === 'edgar') return new EdgarBalanceSheetProvider();
  if (source === 'csv') return new CsvBalanceSheetProvider();
  return new FmpBalanceSheetProvider();
};

export const createIncomeStatementProvider = (): StatementProvider => {
  const source = appConfig.statementsSource;
  if (source === 'edgar') return new EdgarIncomeProvider();
  if (source === 'csv') return new CsvIncomeProvider();
  return new FmpIncomeProvider();
};
