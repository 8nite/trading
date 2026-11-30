import { FundamentalsProvider, FundamentalsPayload } from './types.js';
import { SymbolRecord } from '../../types/stocks.js';
import { fetchWithRetry } from '../../utils/http.js';
import { appConfig } from '../../config/index.js';
import { createLogger } from '../../logger/index.js';
import { sleep } from '../../utils/sleep.js';

interface YahooSession {
  cookie: string;
  crumb: string;
}

interface YahooQuoteSummary {
  quoteSummary?: {
    result?: Array<{
      defaultKeyStatistics?: {
        beta?: { raw?: number };
        trailingPE?: { raw?: number };
        forwardPE?: { raw?: number };
        pegRatio?: { raw?: number };
        priceToBook?: { raw?: number };
        enterpriseToEbitda?: { raw?: number };
        enterpriseToRevenue?: { raw?: number };
      };
      financialData?: {
        profitMargins?: { raw?: number };
        operatingMargins?: { raw?: number };
        returnOnEquity?: { raw?: number };
        returnOnAssets?: { raw?: number };
        revenueGrowth?: { raw?: number };
        earningsGrowth?: { raw?: number };
        currentRatio?: { raw?: number };
        debtToEquity?: { raw?: number };
        freeCashflow?: { raw?: number };
        operatingCashflow?: { raw?: number };
        totalRevenue?: { raw?: number };
        grossProfits?: { raw?: number };
        ebitda?: { raw?: number };
        targetMeanPrice?: { raw?: number };
      };
      summaryDetail?: {
        trailingPE?: { raw?: number };
        forwardPE?: { raw?: number };
        priceToSalesTrailing12Months?: { raw?: number };
        marketCap?: { raw?: number };
        dividendYield?: { raw?: number };
        payoutRatio?: { raw?: number };
      };
      assetProfile?: {
        sector?: string;
        industry?: string;
      };
    }>;
    error?: { code?: string; description?: string };
  };
}

const extractNumber = (maybe?: { raw?: number } | null) => {
  if (!maybe || typeof maybe.raw !== 'number' || Number.isNaN(maybe.raw)) {
    return undefined;
  }
  return maybe.raw;
};

export class YahooFundamentalsProvider implements FundamentalsProvider {
  public readonly id = 'yahoo-fundamentals';
  private readonly logger = createLogger({ provider: this.id });
  private sessionPromise: Promise<YahooSession> | null = null;

  private async getSession(): Promise<YahooSession> {
    if (appConfig.yahooCookie && appConfig.yahooCrumb) {
      return { cookie: appConfig.yahooCookie, crumb: appConfig.yahooCrumb };
    }
    if (!this.sessionPromise) {
      this.sessionPromise = this.createSession();
    }
    return this.sessionPromise;
  }

  private async createSession(): Promise<YahooSession> {
    // Longer initial delay to avoid rate limiting
    await sleep(Math.max(appConfig.fundamentalsRequestDelayMs, 1000));
    const bootstrap = await fetchWithRetry('https://fc.yahoo.com', {
      timeoutMs: appConfig.requestTimeoutMs,
      retries: 3,
      skipOkCheck: true,
      retryOnStatus: [429, 500, 502, 503],
      rateLimitBaseDelayMs: 2000,
      headers: { 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36' },
    });
    const rawCookies =
      typeof bootstrap.headers.getSetCookie === 'function'
        ? bootstrap.headers.getSetCookie()
        : [bootstrap.headers.get('set-cookie') ?? ''];
    // Take the first cookie's name=value pair. Do NOT split the raw header
    // on commas: Expires=Thu, ... contains commas and corrupted the session.
    const cookie = (rawCookies[0] ?? '').split(';')[0]?.trim() ?? '';
    
    await sleep(500); // Additional delay between session setup requests
    
    const crumbResponse = await fetchWithRetry('https://query1.finance.yahoo.com/v1/test/getcrumb', {
      timeoutMs: appConfig.requestTimeoutMs,
      retries: 3,
      retryOnStatus: [429, 500, 502, 503],
      rateLimitBaseDelayMs: 2000,
      headers: {
        cookie,
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
      },
    });
    const crumb = (await crumbResponse.text()).trim();
    this.logger.debug({ cookie: Boolean(cookie), crumbLength: crumb.length }, 'Initialized Yahoo fundamentals session');
    return { cookie, crumb };
  }

  async fetchFundamentals(symbol: SymbolRecord): Promise<FundamentalsPayload | null> {
    try {
      const session = await this.getSession();
      const payload = await this.fetchQuoteSummary(symbol, session);
      return payload;
    } catch (error) {
      this.logger.error({ symbol: symbol.ticker, err: error }, 'Failed to fetch Yahoo fundamentals');
      return null;
    }
  }

  private async fetchQuoteSummary(symbol: SymbolRecord, session: YahooSession): Promise<FundamentalsPayload | null> {
    await sleep(appConfig.fundamentalsRequestDelayMs);
    const url = new URL(`https://query1.finance.yahoo.com/v10/finance/quoteSummary/${symbol.ticker}`);
    // Request multiple modules to get comprehensive fundamentals
    url.searchParams.set('modules', 'defaultKeyStatistics,financialData,summaryDetail,assetProfile');
    url.searchParams.set('crumb', session.crumb);
    const response = await fetchWithRetry(url.toString(), {
      timeoutMs: appConfig.requestTimeoutMs,
      retries: 3,
      retryOnStatus: [429, 500, 502, 503],
      rateLimitBaseDelayMs: 2000,
      headers: {
        cookie: session.cookie,
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
      },
    });
    const json = (await response.json()) as YahooQuoteSummary;
    const resultItem = json.quoteSummary?.result?.[0];
    
    if (!resultItem) {
      const note = json.quoteSummary?.error;
      if (note) {
        this.logger.warn({ symbol: symbol.ticker, note }, 'Yahoo fundamentals error');
      } else {
        this.logger.warn({ symbol: symbol.ticker }, 'Yahoo fundamentals missing');
      }
      return null;
    }

    const keyStats = resultItem.defaultKeyStatistics;
    const financialData = resultItem.financialData;
    const summaryDetail = resultItem.summaryDetail;
    const assetProfile = resultItem.assetProfile;

    const payload: FundamentalsPayload = {};

    // From defaultKeyStatistics
    const beta = extractNumber(keyStats?.beta);
    const pegRatio = extractNumber(keyStats?.pegRatio);
    const priceToBook = extractNumber(keyStats?.priceToBook);
    const evToEbitda = extractNumber(keyStats?.enterpriseToEbitda);
    const evToRevenue = extractNumber(keyStats?.enterpriseToRevenue);

    if (typeof beta === 'number') payload.beta = beta;
    if (typeof pegRatio === 'number') payload.peg = pegRatio;
    if (typeof priceToBook === 'number') payload.priceToBookRatio = priceToBook;
    if (typeof evToEbitda === 'number') payload.evToEBITDA = evToEbitda;
    if (typeof evToRevenue === 'number') payload.evToRevenue = evToRevenue;

    // From financialData (key profitability metrics)
    const profitMargins = extractNumber(financialData?.profitMargins);
    const operatingMargins = extractNumber(financialData?.operatingMargins);
    const roe = extractNumber(financialData?.returnOnEquity);
    const roa = extractNumber(financialData?.returnOnAssets);
    const revenueGrowth = extractNumber(financialData?.revenueGrowth);
    const earningsGrowth = extractNumber(financialData?.earningsGrowth);
    const totalRevenue = extractNumber(financialData?.totalRevenue);
    const grossProfits = extractNumber(financialData?.grossProfits);
    const ebitda = extractNumber(financialData?.ebitda);
    const targetPrice = extractNumber(financialData?.targetMeanPrice);

    if (typeof profitMargins === 'number') payload.profitMargin = profitMargins;
    if (typeof operatingMargins === 'number') payload.operatingMargin = operatingMargins;
    if (typeof roe === 'number') payload.returnOnEquity = roe;
    if (typeof roa === 'number') payload.returnOnAssets = roa;
    if (typeof revenueGrowth === 'number') payload.quarterlyRevenueGrowthYOY = revenueGrowth;
    if (typeof earningsGrowth === 'number') payload.quarterlyEarningsGrowthYOY = earningsGrowth;
    if (typeof totalRevenue === 'number') payload.revenueTTM = totalRevenue;
    if (typeof grossProfits === 'number') payload.grossProfitTTM = grossProfits;
    if (typeof ebitda === 'number') payload.ebitda = ebitda;
    if (typeof targetPrice === 'number') payload.analystTargetPrice = targetPrice;

    // From summaryDetail
    const trailingPE = extractNumber(summaryDetail?.trailingPE) ?? extractNumber(keyStats?.trailingPE);
    const forwardPE = extractNumber(summaryDetail?.forwardPE) ?? extractNumber(keyStats?.forwardPE);
    const priceToSales = extractNumber(summaryDetail?.priceToSalesTrailing12Months);
    const marketCap = extractNumber(summaryDetail?.marketCap);
    const dividendYield = extractNumber(summaryDetail?.dividendYield);

    if (typeof trailingPE === 'number') payload.pe = trailingPE;
    if (typeof trailingPE === 'number') payload.trailingPE = trailingPE;
    if (typeof forwardPE === 'number') payload.forwardPE = forwardPE;
    if (typeof priceToSales === 'number') payload.priceToSalesRatio = priceToSales;
    if (typeof marketCap === 'number') payload.marketCap = marketCap;
    if (typeof dividendYield === 'number') payload.dividendYield = dividendYield;

    // From assetProfile
    if (assetProfile?.sector && typeof assetProfile.sector === 'string') {
      payload.sector = assetProfile.sector;
    }
    if (assetProfile?.industry && typeof assetProfile.industry === 'string') {
      payload.industry = assetProfile.industry;
    }

    const fieldCount = Object.keys(payload).length;
    if (fieldCount > 0) {
      this.logger.debug({ symbol: symbol.ticker, fields: fieldCount }, 'Yahoo fundamentals fetched');
    }
    
    return fieldCount > 0 ? payload : null;
  }
}
