import { FundamentalsProvider, FundamentalsPayload } from './types.js';
import { SymbolRecord } from '../../types/stocks.js';
import { appConfig } from '../../config/index.js';
import { fetchWithRetry } from '../../utils/http.js';
import { createLogger } from '../../logger/index.js';
import { sleep } from '../../utils/sleep.js';

interface AlphaVantageOverviewResponse {
  Beta?: string;
  PERatio?: string;
  PEGRatio?: string;
  EPS?: string;
  Sector?: string;
  Industry?: string;
  MarketCapitalization?: string;
  EBITDA?: string;
  BookValue?: string;
  DividendPerShare?: string;
  DividendYield?: string;
  ProfitMargin?: string;
  OperatingMarginTTM?: string;
  ReturnOnAssetsTTM?: string;
  ReturnOnEquityTTM?: string;
  RevenueTTM?: string;
  GrossProfitTTM?: string;
  DilutedEPSTTM?: string;
  QuarterlyEarningsGrowthYOY?: string;
  QuarterlyRevenueGrowthYOY?: string;
  AnalystTargetPrice?: string;
  TrailingPE?: string;
  ForwardPE?: string;
  PriceToSalesRatioTTM?: string;
  PriceToBookRatio?: string;
  EVToRevenue?: string;
  EVToEBITDA?: string;
  Note?: string;
  Information?: string;
}

interface AlphaVantageEarningsResponse {
  annualEarnings?: { fiscalDateEnding?: string; reportedEPS?: string }[];
  Note?: string;
  Information?: string;
}

const parseNumber = (value?: string) => {
  if (!value) {
    return undefined;
  }
  // Remove commas to handle formats like "1,234.56"
  const cleanValue = value.replace(/,/g, '');
  const asNumber = Number(cleanValue);
  return Number.isFinite(asNumber) ? asNumber : undefined;
};

export class AlphaVantageFundamentalsProvider implements FundamentalsProvider {
  public readonly id = 'alpha-vantage-fundamentals';
  private readonly logger = createLogger({ provider: this.id });

  async fetchFundamentals(symbol: SymbolRecord): Promise<FundamentalsPayload | null> {
    if (!appConfig.alphaVantageKey) {
      this.logger.warn('Missing ALPHA_VANTAGE_KEY for Alpha Vantage fundamentals');
      return null;
    }

    try {
      await sleep(appConfig.fundamentalsRequestDelayMs);
      const url = new URL('https://www.alphavantage.co/query');
      url.searchParams.set('function', 'OVERVIEW');
      url.searchParams.set('symbol', symbol.ticker);
      url.searchParams.set('apikey', appConfig.alphaVantageKey);
      const response = await fetchWithRetry(url.toString(), {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
        retryDelayMs: 5000, // 5 second delay between retries for rate limit (429) errors
        retryOnStatus: [429], // Explicitly retry on rate limit errors
      });
      const data = (await response.json()) as AlphaVantageOverviewResponse;
      if (data.Note || data.Information) {
        this.logger.warn({ symbol: symbol.ticker, note: data.Note ?? data.Information }, 'Alpha Vantage fundamentals throttled');
        return null;
      }
      const payload: FundamentalsPayload = {};
      const beta = parseNumber(data.Beta);
      const pe = parseNumber(data.PERatio);
      const peg = parseNumber(data.PEGRatio);
      if (typeof beta === 'number') payload.beta = beta;
      if (typeof pe === 'number') payload.pe = pe;
      if (typeof peg === 'number') payload.peg = peg;
      if (typeof data.Sector === 'string' && data.Sector.trim()) payload.sector = data.Sector.trim();
      if (typeof data.Industry === 'string' && data.Industry.trim()) payload.industry = data.Industry.trim();

      // Additional fields
      const marketCap = parseNumber(data.MarketCapitalization);
      if (typeof marketCap === 'number') payload.marketCap = marketCap;

      const ebitda = parseNumber(data.EBITDA);
      if (typeof ebitda === 'number') payload.ebitda = ebitda;

      const bookValue = parseNumber(data.BookValue);
      if (typeof bookValue === 'number') payload.bookValue = bookValue;

      const dividendPerShare = parseNumber(data.DividendPerShare);
      if (typeof dividendPerShare === 'number') payload.dividendPerShare = dividendPerShare;

      const dividendYield = parseNumber(data.DividendYield);
      if (typeof dividendYield === 'number') payload.dividendYield = dividendYield;

      const profitMargin = parseNumber(data.ProfitMargin);
      if (typeof profitMargin === 'number') payload.profitMargin = profitMargin;

      const operatingMargin = parseNumber(data.OperatingMarginTTM);
      if (typeof operatingMargin === 'number') payload.operatingMargin = operatingMargin;

      const roa = parseNumber(data.ReturnOnAssetsTTM);
      if (typeof roa === 'number') payload.returnOnAssets = roa;

      const roe = parseNumber(data.ReturnOnEquityTTM);
      if (typeof roe === 'number') payload.returnOnEquity = roe;

      const revenueTTM = parseNumber(data.RevenueTTM);
      if (typeof revenueTTM === 'number') payload.revenueTTM = revenueTTM;

      const grossProfit = parseNumber(data.GrossProfitTTM);
      if (typeof grossProfit === 'number') payload.grossProfitTTM = grossProfit;

      const dilutedEPS = parseNumber(data.DilutedEPSTTM);
      if (typeof dilutedEPS === 'number') payload.dilutedEPSTTM = dilutedEPS;

      const qEarningsGrowth = parseNumber(data.QuarterlyEarningsGrowthYOY);
      if (typeof qEarningsGrowth === 'number') payload.quarterlyEarningsGrowthYOY = qEarningsGrowth;

      const qRevenueGrowth = parseNumber(data.QuarterlyRevenueGrowthYOY);
      if (typeof qRevenueGrowth === 'number') payload.quarterlyRevenueGrowthYOY = qRevenueGrowth;

      const targetPrice = parseNumber(data.AnalystTargetPrice);
      if (typeof targetPrice === 'number') payload.analystTargetPrice = targetPrice;

      const trailingPE = parseNumber(data.TrailingPE);
      if (typeof trailingPE === 'number') payload.trailingPE = trailingPE;

      const forwardPE = parseNumber(data.ForwardPE);
      if (typeof forwardPE === 'number') payload.forwardPE = forwardPE;

      const priceToSales = parseNumber(data.PriceToSalesRatioTTM);
      if (typeof priceToSales === 'number') payload.priceToSalesRatio = priceToSales;

      const priceToBook = parseNumber(data.PriceToBookRatio);
      if (typeof priceToBook === 'number') payload.priceToBookRatio = priceToBook;

      const evToRevenue = parseNumber(data.EVToRevenue);
      if (typeof evToRevenue === 'number') payload.evToRevenue = evToRevenue;

      const evToEbitda = parseNumber(data.EVToEBITDA);
      if (typeof evToEbitda === 'number') payload.evToEBITDA = evToEbitda;

      // Respect AV rate limits before a second call.
      await sleep(appConfig.alphaVantageMinIntervalMs);

      // Fetch earnings to derive a simple EPS growth (latest vs prior annual).
      const earningsUrl = new URL('https://www.alphavantage.co/query');
      earningsUrl.searchParams.set('function', 'EARNINGS');
      earningsUrl.searchParams.set('symbol', symbol.ticker);
      earningsUrl.searchParams.set('apikey', appConfig.alphaVantageKey);
      const earningsResp = await fetchWithRetry(earningsUrl.toString(), {
        timeoutMs: appConfig.requestTimeoutMs,
        retries: appConfig.maxRetries,
        retryDelayMs: 5000, // 5 second delay between retries for rate limit (429) errors
        retryOnStatus: [429], // Explicitly retry on rate limit errors
      });
      const earnings = (await earningsResp.json()) as AlphaVantageEarningsResponse;
      if (earnings.Note || earnings.Information) {
        this.logger.warn(
          { symbol: symbol.ticker, note: earnings.Note ?? earnings.Information },
          'Alpha Vantage earnings throttled',
        );
      } else if (Array.isArray(earnings.annualEarnings) && earnings.annualEarnings.length >= 2) {
        const [latest, prior] = earnings.annualEarnings;
        const latestEps = parseNumber(latest?.reportedEPS);
        const priorEps = parseNumber(prior?.reportedEPS);
        if (typeof latestEps === 'number' && typeof priorEps === 'number' && priorEps !== 0) {
          const epsGrowth = ((latestEps - priorEps) / Math.abs(priorEps)) * 100;
          if (Number.isFinite(epsGrowth)) {
            payload.epsGrowth = epsGrowth;
          }
        }
      }

      return Object.keys(payload).length > 0 ? payload : null;
    } catch (error) {
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch Alpha Vantage fundamentals');
      return null;
    }
  }
}
