import { appConfig } from '../config/index.js';
import {
  getAnalysisCollection,
  getFundamentalsCollection,
  getPricesCollection,
  getStatementsCollection,
  getSymbolCollection,
  upsertAnalysis,
} from '../db/repositories.js';
import { createLogger } from '../logger/index.js';
import { FundamentalsRecord, MetricPoint, PriceCandle, StatementRecord } from '../types/stocks.js';

type MetricSeries = number[] | MetricPoint[];
type MetricMap = Record<string, MetricSeries>;

export class AnalysisService {
  private readonly logger = createLogger({ service: 'analysis' });
  private readonly relaxedWeight = appConfig.analysisRelaxedWeight;

  async run() {
    const startedAtMs = Date.now();
    const [symbolsCollection, pricesCollection, fundamentalsCollection, statementsCollection, analysisCollection] =
      await Promise.all([
        getSymbolCollection(),
        getPricesCollection(),
        getFundamentalsCollection(),
        getStatementsCollection(),
        getAnalysisCollection(),
      ]);

    const symbols = symbolsCollection.where((s) => s.active);
    let updated = 0;
    let skippedInsufficientData = 0;

    for (const symbol of symbols) {
      const fundamentals = fundamentalsCollection.findOne({ symbol: symbol.ticker }) ?? null;
      const statementMetrics = this.collectMetrics(statementsCollection.data(), symbol.ticker);
      const prices = pricesCollection.chain().find({ symbol: symbol.ticker }).simplesort('date', true).data();

      const scoreCard = this.evaluateSymbol(statementMetrics, prices, fundamentals);
      if (!scoreCard) {
        skippedInsufficientData += 1;
        this.logger.debug({ symbol: symbol.ticker }, 'Insufficient data for analysis');
        continue;
      }

      const { totalScore, breakdown, suddenDeath, returns } = scoreCard;
      await upsertAnalysis({
        symbol: symbol.ticker,
        passedRules: [],
        failedRules: [],
        score: totalScore,
        ...(fundamentals?.sector ? { sector: fundamentals.sector } : {}),
        notes: JSON.stringify({ breakdown, suddenDeath, returns, fundamentals }),
        updatedAt: new Date().toISOString(),
      });
      updated += 1;
    }

    this.logger.info(
      {
        activeSymbols: symbols.length,
        analyzed: updated,
        skippedInsufficientData,
        durationMs: Date.now() - startedAtMs,
      },
      'Analysis finished',
    );
    return updated;
  }

  private collectMetrics(statements: StatementRecord[], ticker: string): MetricMap {
    const metrics: MetricMap = {};
    const forSymbol = statements.filter((s) => s.symbol === ticker);
    for (const stmt of forSymbol) {
      for (const [key, arr] of Object.entries(stmt.metrics)) {
        metrics[key] = arr;
      }
    }
    return metrics;
  }

  private evaluateSymbol(metrics: MetricMap, prices: PriceCandle[], fundamentals: FundamentalsRecord | null) {
    // Normalize all metric series to oldest-first order [oldest...newest]
    // This allows new data to be appended to the end of arrays
    const normalizeSeries = (series: MetricSeries): number[] => {
      if (!Array.isArray(series) || series.length === 0) return [];
      const first = series[0] as unknown;
      if (typeof first === 'number') {
        // Plain number arrays: already in oldest-first order from DB
        return [...(series as number[])];
      }
      const points = series as MetricPoint[];
      const validPoints = points.filter((point) => Number.isFinite(point.value) && Number.isFinite(point.year));
      const hasYears = validPoints.some((point) => point.year > 0);
      if (!hasYears) {
        // Points without years: keep original order (oldest-first)
        return [...validPoints].map((point) => point.value);
      }
      // Points with years: sort ascending (oldest to newest)
      return [...validPoints]
        .sort((a, b) => a.year - b.year)
        .map((point) => point.value);
    };
    const get = (key: string): number[] => normalizeSeries(metrics[key] ?? []);

    const roeScore = this.tenYearHigh(get('ROE'), 'ROE');
    const epsScore = this.tenYearHigh(get('EPS'), 'EPS');
    const gmScore = this.grossMargin(get('grossMargin'));
    const opExScore = this.operatingExpenses(get('operatingExpenses'), get('revenue'));
    const netIncomeScore = this.netIncome(get('netIncome'), get('CFO'));
    const cashflowCFOIF = this.cashFlow(get('CFO'), get('CFI'), get('CFF'), get('netIncome'), 'CFOIF');
    const cashflowCFI = this.cashFlow(get('CFO'), get('CFI'), get('CFF'), get('netIncome'), 'CFI');
    const cashflowCFOI = this.cashFlow(get('CFO'), get('CFI'), get('CFF'), get('netIncome'), 'CFOI');
    const cashflowFCF = this.cashFlow(get('CFO'), get('CFI'), get('CFF'), get('netIncome'), 'freeCashFlow');
    const roeDupontIncome = this.ROEDupont(get('netIncome'), get('revenue'), 1, false);
    const roeDupontAssets = this.ROEDupont(get('revenue'), get('totalAssets'), 1, false);
    const roeDupontEquity = this.ROEDupont(get('totalAssets'), get('totalStockholdersEquity'), 1, true);

    const currentAssets = get('currentAssets');
    const currentLiabilities = get('currentLiabilities');
    const noncurrentLiabilities = get('noncurrentLiabilities');
    const totalAssets = get('totalAssets');

    const roeDupontCAssestsScore =
      this.ROEDupont(currentAssets, currentLiabilities, 1, false).score +
      this.AssetDupontPercent(currentAssets, currentLiabilities);
    const roeDupontCAssests = {
      score: roeDupontCAssestsScore,
      detail: `current-assets dupont (${currentAssets.length}y)`,
    };

    // Use direct totalLiabilities from DB if available, otherwise compute from components.
    // Align from the NEWEST end so mismatched spans pair the same year.
    const directTotalLiabilities = get('totalLiabilities');
    const totalLiabilities = directTotalLiabilities.length > 0
      ? directTotalLiabilities
      : (() => {
          const len = Math.min(currentLiabilities.length, noncurrentLiabilities.length);
          const curOff = currentLiabilities.length - len;
          const nonOff = noncurrentLiabilities.length - len;
          return Array.from({ length: len }, (_, i) => {
            const current = currentLiabilities[curOff + i];
            const noncurrent = noncurrentLiabilities[nonOff + i];
            // Honest missing: either leg absent/NaN makes the year unusable.
            if (current == null || noncurrent == null || !Number.isFinite(current) || !Number.isFinite(noncurrent)) {
              return NaN;
            }
            return current + noncurrent;
          });
        })();

    const roeDupontCLiabilityScore =
      this.ROEDupont(totalLiabilities, totalAssets, 1, true).score +
      this.LiabilitiesDupontPercent(totalLiabilities, totalAssets);
    const roeDupontCLiability = {
      score: roeDupontCLiabilityScore,
      detail: `liabilities/assets dupont (${totalLiabilities.length}y)`,
    };

    const suddenDeath = this.suddenDeath(metrics);

    const returns = this.priceReturns(prices);
    const momentumScore = this.momentumScore(returns);
    const completenessScore = this.completeness(metrics);
    const fundamentalsScore = this.fundamentalsScore(fundamentals);

    // New momentum/turnaround scoring
    const turnaroundScore = this.turnaroundScore(metrics);
    const yoyImprovementScore = this.yoyImprovementScore(metrics);
    
    // New Valuation & Financial Health scoring
    const valuationScore = this.valuationScore(fundamentals);
    const financialHealthScore = this.financialHealthScore(metrics);

    // New research-backed scoring factors
    const piotroskiScore = this.piotroskiScore(metrics, fundamentals);
    const earningsQualityScore = this.earningsQualityScore(metrics);
    const qualityFundamentalsScore = this.qualityFundamentalsScore(fundamentals);
    const enhancedValuationScore = this.enhancedValuationScore(fundamentals);
    
    // Professional investor metrics (Buffett/Lynch principles)
    const debtToEquityScore = this.debtToEquityScore(metrics);
    const fcfYieldScore = this.fcfYieldScore(metrics, fundamentals);

    const totalScore =
      roeScore.score +
      epsScore.score +
      gmScore.score +
      opExScore.score +
      netIncomeScore.score +
      cashflowCFOIF.score +
      cashflowCFI.score +
      cashflowCFOI.score +
      cashflowFCF.score +
      roeDupontIncome.score +
      roeDupontAssets.score +
      roeDupontEquity.score +
      roeDupontCLiability.score +
      roeDupontCAssests.score +
      completenessScore.score +
      fundamentalsScore.score +
      momentumScore.score +
      turnaroundScore.score +
      yoyImprovementScore.score +
      valuationScore.score +
      financialHealthScore.score +
      piotroskiScore.score +
      earningsQualityScore.score +
      qualityFundamentalsScore.score +
      enhancedValuationScore.score +
      debtToEquityScore.score +
      fcfYieldScore.score +
      // suddenDeath was previously computed but never affected scoring or
      // filtering — distressed cash-flow patterns passed through with full
      // points. Apply a hard penalty so distress actually vetoes (mean score
      // is ~7, p90 ~23, so -8 drops flagged names out of the top ranks).
      (suddenDeath ? -8 : 0);

    // Skip only when there is genuinely no data, not when positives cancel
    // negatives (old check dropped real zero-score stocks while passing
    // no-data stocks that happened to get a stray momentum point).
    const hasStatementData = Object.values(metrics).some((s) => Array.isArray(s) && s.length > 0);
    const hasMarketData = prices.length > 0 || fundamentals !== null;
    if (!hasStatementData && !hasMarketData) {
      return null;
    }

    return {
      totalScore,
      breakdown: {
        roeScore,
        epsScore,
        gmScore,
        opExScore,
        netIncomeScore,
        cashflowCFOIF,
        cashflowCFI,
        cashflowCFOI,
        cashflowFCF,
        roeDupontIncome,
        roeDupontAssets,
        roeDupontEquity,
        roeDupontCLiability,
        roeDupontCAssests,
        completenessScore,
        fundamentalsScore,
        momentumScore,
        turnaroundScore,
        yoyImprovementScore,
        valuationScore,
        financialHealthScore,
        piotroskiScore,
        earningsQualityScore,
        qualityFundamentalsScore,
        enhancedValuationScore,
        debtToEquityScore,
        fcfYieldScore,
      },
      suddenDeath,
      returns,
      priceMomentum: {
        month1: returns.month1,
        month3: returns.threeMonth,
        month6: returns.sixMonth,
        year1: returns.year,
      },
    };
  }

  private completeness(metrics: MetricMap) {
    const requiredKeys = [
      'ROE',
      'EPS',
      'grossMargin',
      'operatingExpenses',
      'revenue',
      'netIncome',
      'CFO',
      'CFI',
      'CFF',
      'currentAssets',
      'currentLiabilities',
      'noncurrentLiabilities',
      'totalAssets',
      'totalStockholdersEquity',
    ];
    const missing = requiredKeys.filter((key) => {
      const series = metrics[key];
      return !Array.isArray(series) || series.length === 0;
    });
    const score = missing.length === 0 ? 0 : -1;
    return { score, detail: missing.length === 0 ? 'complete data' : `missing ${missing.length}` };
  }

  private fundamentalsScore(fundamentals: FundamentalsRecord | null) {
    if (!fundamentals) return { score: -1, detail: 'missing fundamentals' };
    const missing: string[] = [];
    if (typeof fundamentals.pe !== 'number') missing.push('pe');
    if (typeof fundamentals.beta !== 'number') missing.push('beta');
    if (typeof fundamentals.peg !== 'number') missing.push('peg');
    if (missing.length === 0) return { score: 0, detail: 'complete fundamentals' };
    const score = Math.max(-1.5, -0.5 * missing.length);
    return { score, detail: `missing ${missing.join(',')}` };
  }

  private tenYearHigh(arr: number[], fn: 'EPS' | 'ROE') {
    if (arr.length < 3) return { score: 0, detail: 'insufficient data' };

    // Partial credit: 1pt for 3y, +1pt for 5y, +1pt for 10y.
    const windows = [3, 5, 10] as const;
    const eligible = (n: number) => arr.length >= n;

    const requiredPasses = (n: number) => {
      // Allow one "bad" year even in 3y windows (avoid being zeroed by a single outlier year).
      return Math.max(2, n - 1);
    };

    const countOk = (n: number, predicate: (v: number, i: number) => boolean) => {
      // Get last n elements (most recent n years) from oldest-first array
      const slice = arr.slice(-n);
      let ok = 0;
      for (let i = 0; i < slice.length; i++) {
        if (predicate(slice[i] ?? 0, i)) ok++;
      }
      return ok;
    };

    // ROE: require most years above the threshold (avoid being zeroed by a single outlier year).
    const roeOkStrict = (n: number) => eligible(n) && countOk(n, (v) => v > 12) === n;
    const roeOkRelaxed = (n: number) => eligible(n) && countOk(n, (v) => v > 12) >= requiredPasses(n);

    // EPS: reward sustained positive growth while tolerating a single bad year in the window.
    // Count "good" year-over-year transitions where both years are positive and growth exceeds the threshold.
    const epsOkRelaxed = (n: number) => {
      if (!eligible(n)) return false;
      // Get last n elements (most recent n years)
      const slice = arr.slice(-n);
      let goodTransitions = 0;
      for (let i = 0; i < slice.length - 1; i++) {
        const older = slice[i] ?? 0;
        const newer = slice[i + 1] ?? 0;
        if (newer > 0 && older > 0 && newer / older > 1.12) {
          goodTransitions += 1;
        }
      }
      const requiredTransitions = n <= 3 ? 1 : n - 2;
      return goodTransitions >= requiredTransitions;
    };
    const epsOkStrict = (n: number) => {
      if (!eligible(n)) return false;
      // Get last n elements (most recent n years)
      const slice = arr.slice(-n);
      for (let i = 0; i < slice.length; i++) {
        if ((slice[i] ?? 0) <= 0) return false;
      }
      for (let i = 0; i < slice.length - 1; i++) {
        const older = slice[i] ?? 0;
        const newer = slice[i + 1] ?? 0;
        if (older <= 0) return false;
        if (newer / older <= 1.12) return false;
      }
      return true;
    };

    let score = 0;
    for (const n of windows) {
      const strictOk = fn === 'ROE' ? roeOkStrict(n) : epsOkStrict(n);
      const relaxedOk = fn === 'ROE' ? roeOkRelaxed(n) : epsOkRelaxed(n);
      if (strictOk) score += 1;
      else if (relaxedOk) score += this.relaxedWeight;
    }
    return { score, detail: `${fn} trend (${arr.length}y)` };
  }

  private grossMargin(arr: number[]) {
    if (arr.length < 3) return { score: 0, detail: 'insufficient data' };
    // With oldest-first: arr[length-1] = newest, arr[length-2] = 2nd newest, arr[length-3] = 3rd newest
    const newest = arr[arr.length - 1] ?? 0;
    const secondNewest = arr[arr.length - 2] ?? 0;
    const thirdNewest = arr[arr.length - 3] ?? 0;

    if (newest <= 0 || secondNewest <= 0 || thirdNewest <= 0) {
      return { score: 0, detail: 'non-positive margin' };
    }

    const three = this.avg(arr.slice(-3)); // Last 3 years
    const six = this.avg(arr.slice(-Math.min(6, arr.length))); // Last 6 years (or fewer)
    const ten = this.avg(arr); // All years

    if (three <= 0 || six <= 0 || ten <= 0) {
      return { score: 0, detail: 'non-positive margin' };
    }

    let score = 0;
    // Award point if margin is increasing: newest > 2nd newest > 3rd newest
    if (newest > secondNewest && secondNewest > thirdNewest) score++;
    // Award point if recent 3y avg > recent 6y avg (improving trend)
    if (three > six) score++;
    // Award point if recent 6y avg > all-time avg (long-term improvement)
    if (six > ten) score++;

    return { score, detail: `gm trend ${newest.toFixed(1)}>${secondNewest.toFixed(1)}>${thirdNewest.toFixed(1)}, ${three.toFixed(1)}>${six.toFixed(1)}>${ten.toFixed(1)}` };
  }

  private operatingExpenses(operatingExpenses: number[], revenue: number[]) {
    const len = Math.min(operatingExpenses.length, revenue.length);
    if (len < 3) return { score: 0, detail: 'insufficient data' };

    // Align from the NEWEST end: series can have different spans (per-kind
    // merge), so pairing by oldest index mixes wrong years.
    const revOff = revenue.length - len;
    const opOff = operatingExpenses.length - len;
    // Calculate ratios maintaining oldest-first order
    const ratios = Array.from({ length: len }, (_, i) => {
      const rev = revenue[revOff + i] ?? 0;
      const op = operatingExpenses[opOff + i] ?? 0;
      if (rev <= 0 || op <= 0) return null;
      const value = op / rev;
      return Number.isFinite(value) && value > 0 ? value : null;
    });

    const windowAvg = (n: number) => {
      // Get last n elements (most recent n years)
      const slice = ratios.slice(-n);
      const values = slice.filter((v): v is number => v !== null);

      // Require at least 2 valid values AND at least 50% of the window
      // (whichever is larger) — 2/6 valid years must not award a trend point.
      const minRequired = Math.max(2, Math.ceil(n * 0.5));
      if (values.length < minRequired) {
        return null;
      }

      return this.avg(values);
    };

    const three = windowAvg(3);
    if (three === null) return { score: 0, detail: 'insufficient data' };
    const six = windowAvg(Math.min(6, ratios.length));
    const ten = windowAvg(Math.min(10, ratios.length));

    // Get most recent 3 ratios (newest at end)
    const newest = ratios[ratios.length - 1];
    const secondNewest = ratios[ratios.length - 2];
    const thirdNewest = ratios[ratios.length - 3];

    let score = 0;
    // Award point if opex ratio is decreasing (lower is better): newest < 2nd < 3rd
    // Only compare if all three values are valid (not null)
    if (
      newest !== null &&
      newest !== undefined &&
      secondNewest !== null &&
      secondNewest !== undefined &&
      thirdNewest !== null &&
      thirdNewest !== undefined &&
      newest < secondNewest &&
      secondNewest < thirdNewest
    ) {
      score++;
    }
    // Award point if recent 3y avg < recent 6y avg (improving efficiency)
    if (six !== null && three < six) score++;
    // Award point if recent 6y avg < all-time avg (long-term improvement)
    if (ten !== null && six !== null && six < ten) score++;

    return {
      score,
      detail: `opex/revenue trend ${newest?.toFixed(3) ?? 'n/a'}<${secondNewest?.toFixed(3) ?? 'n/a'}<${thirdNewest?.toFixed(3) ?? 'n/a'}, ${three.toFixed(3)}<${six?.toFixed(3) ?? 'n/a'}<${ten?.toFixed(3) ?? 'n/a'}`,
    };
  }

  private netIncome(netIncome: number[], CFO: number[]) {
    if (netIncome.length < 3 || CFO.length < 3) return { score: 0, detail: 'insufficient data' };
    const limit = Math.min(10, netIncome.length, CFO.length);

    // Get most recent data (from the end of oldest-first arrays)
    const recentNetIncome = netIncome.slice(-limit);
    const recentCFO = CFO.slice(-limit);

    let threeAvg = 0;
    let threeCount = 0;
    const tenValues: number[] = [];

    for (let i = 0; i < limit; i++) {
      const ni = recentNetIncome[i] ?? 0;
      const cfo = recentCFO[i] ?? 0;
      if (ni <= 0 || cfo <= 0) continue;
      const ratio = ni / cfo;
      if (!Number.isFinite(ratio)) continue;

      // i goes from 0 (oldest in recent window) to limit-1 (newest)
      // Most recent 3 years are at indices [limit-3, limit-2, limit-1]
      if (i >= limit - 3) {
        threeAvg += ratio;
        threeCount++;
      }
      tenValues.push(ratio);
    }

    if (threeCount < 3) return { score: 0, detail: 'insufficient recent data' };
    const tenRequired = Math.min(5, limit);
    if (tenValues.length < tenRequired) return { score: 0, detail: 'insufficient data' };

    threeAvg = threeAvg / threeCount;
    const tenAvg = this.avg(tenValues);
    const score = threeAvg > 0.8 && tenAvg > 0.8 ? 1 : 0;

    return { score, detail: `netIncome/CFO avg ${threeAvg.toFixed(2)} (3y), ${tenAvg.toFixed(2)} (${limit}y)` };
  }

  private cashFlow(CFO: number[], CFI: number[], CFF: number[], netIncome: number[], fn: string) {
    // Each series is oldest-first; index every series from its OWN end so
    // windows always cover the most recent years even when series lengths
    // differ (old code used one shared length, which read the OLDEST years
    // whenever CFF/netIncome were shorter than CFO/CFI).
    const at = (arr: number[], yearFromEnd: number): number | undefined => arr[arr.length - 1 - yearFromEnd];
    const required: number[][] =
      fn === 'CFOIF' ? [CFO, CFI, CFF, netIncome]
      : fn === 'freeCashFlow' ? [CFO, CFI]
      : fn === 'CFOI' ? [CFO, CFI]
      : [CFI];
    if (fn === 'CFOIF' && (!CFO.length || !CFI.length || !CFF.length || !netIncome.length)) {
      return { score: 0, detail: 'missing CFF/NI for CFOIF' };
    }
    if (!CFO.length || !CFI.length) return { score: 0, detail: 'insufficient data' };
    const length = Math.min(...required.map((a) => a.length));
    if (length < 1) return { score: 0, detail: 'insufficient data' };

    // okAt checks a year at yearFromEnd (0 = newest) using each series'
    // own most-recent alignment. Missing entries fail that year (honest:
    // can't confirm the condition), with the relaxed window below tolerating
    // one bad/missing year in 5y/10y windows.
    const okAt = (yearFromEnd: number) => {
      const cfo = at(CFO, yearFromEnd);
      const cfi = at(CFI, yearFromEnd);
      const cff = at(CFF, yearFromEnd);
      const ni = at(netIncome, yearFromEnd);

      if (fn === 'CFOIF') return (cfo ?? 0) > 0 && (cfi ?? 0) < 0 && (cff ?? 0) <= 0;
      if (fn === 'CFI') return (cfi ?? 0) < 0;
      if (fn === 'CFOI') return (cfo ?? 0) - (cfi ?? 0) > 0;
      // Free cash flow shouldn't depend on financing (CFF): focus on CFO - CFI.
      if (fn === 'freeCashFlow') {
        const cfoV = cfo ?? 0;
        const cfiV = cfi ?? 0;
        const niV = ni ?? 0;
        return cfoV > 0 && cfiV < 0 && cfoV - cfiV > 0 && (niV === 0 ? true : cfoV / niV > 0);
      }
      return false;
    };

    // Check if the most recent n years all pass the condition
    const okWindow = (n: number) => length >= n && Array.from({ length: n }, (_, i) => okAt(i)).every(Boolean);

    let score = 0;
    const okWindowRelaxed = (n: number) => {
      if (length < n) return false;
      const required = n <= 3 ? n : n - 1;
      let ok = 0;
      for (let i = 0; i < n; i++) if (okAt(i)) ok++;
      return ok >= required;
    };

    const addWindowScore = (n: number) => {
      if (okWindow(n)) score += 1;
      else if (okWindowRelaxed(n)) score += this.relaxedWeight;
    };

    addWindowScore(3);
    addWindowScore(5);
    addWindowScore(10);
    return { score, detail: `${fn} (${length}y)` };
  }

  private ROEDupont(top: number[], bot: number[], point: number, small: boolean) {
    const len = Math.min(top.length, bot.length);
    if (len < 3) return { score: 0, detail: 'insufficient data' };
    const years = len >= 10 ? 10 : 5;

    // Get last n values (most recent n years) from oldest-first arrays
    // Filter out invalid ratios (division by zero or undefined)
    const vals = (n: number): number[] => {
      const ratios: number[] = [];
      const recentTop = top.slice(-n);
      const recentBot = bot.slice(-n);

      for (let i = 0; i < n && i < recentTop.length && i < recentBot.length; i++) {
        const topVal = recentTop[i];
        const botVal = recentBot[i];

        // Skip if either value is invalid or denominator is zero
        if (
          topVal === undefined ||
          botVal === undefined ||
          !Number.isFinite(topVal) ||
          !Number.isFinite(botVal) ||
          botVal === 0
        ) {
          continue;
        }

        const ratio = topVal / botVal;
        if (Number.isFinite(ratio)) {
          ratios.push(ratio);
        }
      }

      return ratios;
    };

    const threeVals = vals(3);
    const fiveVals = years >= 5 ? vals(5) : [];
    const tenVals = years >= 10 ? vals(10) : [];
    const nowVals = vals(1);

    // Need at least 2 valid ratios in recent 3 years to score
    if (threeVals.length < 2) {
      return { score: 0, detail: 'insufficient valid ratios' };
    }

    const threeAvg = this.avg(threeVals);
    const fiveAvg = fiveVals.length >= 3 ? this.avg(fiveVals) : 0;
    const tenAvg = tenVals.length >= 5 ? this.avg(tenVals) : 0;
    const now = nowVals[0] ?? 0; // Most recent year

    let score = 0;
    if (years === 5) {
      // 5-year logic (simpler scoring)
      if (fiveVals.length < 3) {
        // Not enough data for 5-year comparison
        return { score: 0, detail: 'insufficient 5y data' };
      }

      if (small) {
        if (now < threeAvg) score += point;
        if (threeAvg < fiveAvg) score += point;
      } else {
        if (now > threeAvg) score += point;
        if (threeAvg > fiveAvg) score += point;
      }
    } else {
      // 10-year logic (fixed redundant conditions)
      if (small) {
        // For metrics where smaller is better (e.g., liabilities/assets)
        if (now < threeAvg) score += point;
        if (fiveVals.length >= 3 && threeAvg < fiveAvg) score += point;
        if (tenVals.length >= 5 && fiveAvg < tenAvg) score += point;
      } else {
        // For metrics where larger is better (e.g., profit margins)
        if (now > threeAvg) score += point;
        if (fiveVals.length >= 3 && threeAvg > fiveAvg) score += point;
        if (tenVals.length >= 5 && fiveAvg > tenAvg) score += point;
      }
    }
    return { score, detail: `dupont ${point}` };
  }

  private AssetDupontPercent(top: number[], bot: number[]) {
    const years = Math.min(top.length, bot.length, 10);
    if (years < 3) return 0;

    // Get most recent years (last 'years' elements from oldest-first arrays)
    const recentTop = top.slice(-years);
    const recentBot = bot.slice(-years);

    for (let i = 0; i < years; i++) {
      const t = recentTop[i] ?? 0;
      const b = recentBot[i] ?? 0;
      if (!Number.isFinite(t) || !Number.isFinite(b)) return 0;
      if (t === 0 && b === 0) return 0;
      if (b === 0 || t / b <= 1) return 0;
    }
    return 1;
  }

  private LiabilitiesDupontPercent(top: number[], bot: number[]) {
    const years = Math.min(top.length, bot.length, 10);
    if (years < 3) return 0;

    // Get most recent years (last 'years' elements from oldest-first arrays)
    const recentTop = top.slice(-years);
    const recentBot = bot.slice(-years);

    for (let i = 0; i < years; i++) {
      const t = recentTop[i] ?? 0;
      const b = recentBot[i] ?? 0;
      if (!Number.isFinite(t) || !Number.isFinite(b)) return 0;
      if (t === 0 && b === 0) return 0;
      // Distorted balance sheet (negative equity => negative ratio) must
      // not pass as "low leverage".
      if (b <= 0 || t < 0 || t / b >= 0.5) return 0;
    }
    return 1;
  }

  /**
   * Values for all keys at the most recent year SHARED by every key
   * (offset 0 = newest common year, 1 = year before, ...). Statement kinds
   * merge separately, so CFO-newest and netIncome-newest can be different
   * calendar years; comparing "last element of each" mixed those years.
   * Year-less legacy number[] series fall back to their last element.
   * Returns null when no common year exists or any value is missing.
   */
  private alignedRecent(metrics: MetricMap, keys: string[], offset = 0): Record<string, number> | null {
    const yearMaps = new Map<string, Map<number, number>>();
    for (const key of keys) {
      const series = metrics[key];
      if (!Array.isArray(series) || series.length === 0) return null;
      if (typeof series[0] === 'number') continue; // year-less: handled below
      const map = new Map<number, number>();
      for (const p of series as MetricPoint[]) {
        if (p && Number.isFinite(p.value) && Number.isFinite(p.year) && p.year > 0) {
          map.set(p.year, p.value);
        }
      }
      if (map.size === 0) return null;
      yearMaps.set(key, map);
    }
    // Newest year present in EVERY year-bearing map.
    let newestCommon: number | null = null;
    const maps = [...yearMaps.values()];
    const candidateYears = new Set(maps.flatMap((m) => [...m.keys()]));
    for (const year of candidateYears) {
      if (maps.every((m) => m.has(year)) && (newestCommon === null || year > newestCommon)) {
        newestCommon = year;
      }
    }
    const out: Record<string, number> = {};
    for (const key of keys) {
      const map = yearMaps.get(key);
      if (map) {
        if (newestCommon === null) return null;
        const yearsDesc = [...map.keys()].filter((y) => y <= newestCommon).sort((a, b) => b - a);
        const year = yearsDesc[offset];
        if (year === undefined) return null;
        out[key] = map.get(year) as number;
      } else {
        // Year-less legacy series: last element, offset from the end.
        const series = metrics[key] as number[];
        const v = series[series.length - 1 - offset];
        if (typeof v !== 'number' || !Number.isFinite(v)) return null;
        out[key] = v;
      }
    }
    // When every series is year-less there is no common-year constraint.
    if (maps.length === 0 && newestCommon === null) {
      return out;
    }
    return newestCommon === null ? null : out;
  }

  private suddenDeath(metrics: MetricMap) {
    const cur = this.alignedRecent(metrics, ['CFO', 'CFI', 'CFF', 'netIncome']);
    if (!cur) return false;

    const cfo = cur.CFO ?? 0;
    const cfi = cur.CFI ?? 0;
    const cff = cur.CFF ?? 0;
    const ni = cur.netIncome ?? 0;

    if (ni === 0) return false;

    // Sudden death conditions: negative CFO with concerning cash flow patterns
    // Note: cfo/ni > 0 with cfo < 0 means ni < 0 (both negative)
    if (cfo < 0 && cfi > 0 && cff < 0) return true; // Burning cash, selling investments, reducing debt
    if (cfo < 0 && cfi < 0 && cff > 0) return true; // Burning cash, investing, raising debt
    if (cfo < 0 && cfi < 0 && cff < 0) return true; // All negative cash flows
    if (cfo < 0 && ni < 0 && cfi > 0 && cff > 0) return true; // Negative CFO & NI, selling investments, raising debt
    if (cfo < 0 && ni < 0 && cfi > 0 && cff < 0) return true; // Negative CFO & NI, selling investments
    if (cfo < 0 && ni < 0 && cfi < 0 && cff > 0) return true; // Negative CFO & NI, investing, raising debt
    if (cfo < 0 && ni < 0 && cfi < 0 && cff < 0) return true; // All negative with negative NI

    return false;
  }

  private priceReturns(prices: PriceCandle[]) {
    if (!prices.length) return { month1: 0, threeMonth: 0, sixMonth: 0, year: 0 };
    const latest = prices[0];
    if (!latest) return { month1: 0, threeMonth: 0, sixMonth: 0, year: 0 };

    // Use date-based lookup to handle sparse data (e.g. monthly/quarterly candles)
    const latestTime = new Date(latest.date).getTime();
    
    const findCloseDaysAgo = (days: number) => {
      const targetTime = latestTime - (days * 24 * 60 * 60 * 1000);
      // Find the first candle that is on or before the target time
      // Prices are sorted newest-first (descending date)
      // So we want the first candle where date <= targetTime
      const pastCandle = prices.find(p => new Date(p.date).getTime() <= targetTime);
      // Only use it if history actually spans the window; otherwise the
      // caller treats the window as missing (0) instead of fabricating a
      // 1y/6m return out of e.g. 30 days of data (which used to award
      // undeserved momentum points by aliasing every window to the oldest
      // candle).
      if (!pastCandle) return null;
      if (!Number.isFinite(pastCandle.close) || pastCandle.close === 0) return null;
      return pastCandle.close;
    };

    const close1m = findCloseDaysAgo(30);
    const close3m = findCloseDaysAgo(90);
    const close6m = findCloseDaysAgo(180);
    const close1y = findCloseDaysAgo(365);

    // Missing window (short history) or zero base price yields 0, never
    // garbage from division by a falsy fallback.
    const pct = (now: number, then: number | null) => {
      if (then === null || !Number.isFinite(then) || then === 0) return 0;
      if (!Number.isFinite(now)) return 0;
      return Math.round((now / then) * 100 - 100);
    };
    return {
      month1: pct(latest.close, close1m),
      threeMonth: pct(latest.close, close3m),
      sixMonth: pct(latest.close, close6m),
      year: pct(latest.close, close1y),
    };
  }

  private avg(arr: number[]) {
    if (!arr.length) return 0;
    return arr.reduce((a, b) => a + b, 0) / arr.length;
  }

  /**
   * Momentum scoring: rewards recent price outperformance.
   * Max +3 points for strong recent returns.
   */
  private momentumScore(returns: { month1: number; threeMonth: number; sixMonth: number; year: number }) {
    // Crash veto: no momentum points while in an active drawdown — a stale
    // 1Y high must not promote a stock crashing in the last 1-3M.
    if (returns.threeMonth < -10 || returns.month1 < -15) {
      return {
        score: 0,
        detail: `momentum vetoed (drawdown: 1M=${returns.month1}%, 3M=${returns.threeMonth}%)`,
      };
    }
    let score = 0;
    // Reward recent outperformance (capped to avoid pure momentum chasing)
    // Thresholds adjusted to capture strong performance (beating market significantly)
    // 3M > 10% (approx 40%+ annualized)
    // 6M > 20% (approx 40%+ annualized)
    // 1Y > 25% (beats typical market 2x+)
    if (returns.threeMonth > 10) score += 1;
    if (returns.sixMonth > 20) score += 1;
    if (returns.year > 25) score += 1;
    // Short history (<1y) can't claim a full trend: cap at 1 point.
    if (returns.year === 0 && score > 1) score = 1;
    return {
      score,
      detail: `momentum: 3M=${returns.threeMonth}%, 6M=${returns.sixMonth}%, 1Y=${returns.year}%`,
    };
  }

  /**
   * Turnaround scoring: detects companies recovering from recent losses.
   * Awards points for moving from negative to positive earnings/cash flow.
   * Max +2 points.
   */
  private turnaroundScore(metrics: MetricMap) {
    const cur = this.alignedRecent(metrics, ['netIncome', 'CFO'], 0);
    const prior = this.alignedRecent(metrics, ['netIncome', 'CFO'], 1);
    if (!cur || !prior) return { score: 0, detail: 'insufficient data' };

    let score = 0;
    const details: string[] = [];

    // Check net income turnaround: prior year negative -> current year positive
    if ((prior.netIncome ?? 0) < 0 && (cur.netIncome ?? 0) > 0) {
      score += 1;
      details.push('NI turnaround');
    }

    // Check CFO turnaround: prior year negative -> current year positive
    if ((prior.CFO ?? 0) < 0 && (cur.CFO ?? 0) > 0) {
      score += 1;
      details.push('CFO turnaround');
    }

    return {
      score,
      detail: details.length > 0 ? details.join(', ') : 'no turnaround pattern',
    };
  }

  /**
   * Year-over-Year Improvement scoring: rewards recent year improvements
   * even if absolute levels are still poor.
   * Max +2 points.
   */
  private yoyImprovementScore(metrics: MetricMap) {
    const cur = this.alignedRecent(metrics, ['netIncome', 'revenue'], 0);
    const prior = this.alignedRecent(metrics, ['netIncome', 'revenue'], 1);
    if (!cur || !prior) return { score: 0, detail: 'insufficient data' };

    let score = 0;
    const details: string[] = [];

    // Check if net income is improving year-over-year
    const niPrior = prior.netIncome ?? 0;
    const niCurrent = cur.netIncome ?? 0;
    if (niCurrent > niPrior) {
      score += 1;
      details.push(`NI↑ ${(niPrior / 1e6).toFixed(0)}M→${(niCurrent / 1e6).toFixed(0)}M`);
    }

    // Check if revenue is growing year-over-year
    const revPrior = prior.revenue ?? 0;
    const revCurrent = cur.revenue ?? 0;
    if (revCurrent > revPrior && revPrior > 0) {
      score += 1;
      details.push(`Rev↑ ${(revPrior / 1e9).toFixed(1)}B→${(revCurrent / 1e9).toFixed(1)}B`);
    }

    return {
      score,
      detail: details.length > 0 ? details.join(', ') : 'no YoY improvement',
    };
  }

  /**
   * Valuation Score: Reward reasonably valued companies.
   * Max +2 points.
   */
  private valuationScore(fundamentals: FundamentalsRecord | null) {
    if (!fundamentals) return { score: 0, detail: 'no fundamentals' };
    
    let score = 0;
    const details: string[] = [];

    // PEG < 1.5: Growth at a reasonable price
    if (typeof fundamentals.peg === 'number' && fundamentals.peg > 0 && fundamentals.peg < 1.5) {
      score += 1;
      details.push(`PEG ${fundamentals.peg.toFixed(2)} < 1.5`);
    }

    // PE < 25: avoid overvaluation (25 ≈ growth-at-reasonable-price ceiling;
    // the old <35 bar passed ~90% of the market and barely discriminated).
    // We also want PE > 0 to ensure profitable
    if (typeof fundamentals.pe === 'number' && fundamentals.pe > 0 && fundamentals.pe < 25) {
      score += 1;
      details.push(`PE ${fundamentals.pe.toFixed(1)} < 25`);
    }

    return {
      score,
      detail: details.length > 0 ? details.join(', ') : 'no valuation bonus',
    };
  }

  /**
   * Year-aware recent-value lookup shared by the late scorers.
   * number[] series are oldest-first (take from the end); MetricPoint[]
   * series are sorted by year first so an unsorted DB write can't make "last
   * element" return the wrong year. Returns null when missing/non-finite.
   */
  private recentMetric(metrics: MetricMap, key: string, offset = 0): number | null {    const series = metrics[key];
    if (!Array.isArray(series) || series.length <= offset) return null;
    if (typeof series[0] === 'number') {
      const v = (series as number[])[series.length - 1 - offset];
      return typeof v === 'number' && Number.isFinite(v) ? v : null;
    }
    const points = (series as MetricPoint[]).filter(
      (p) => p && Number.isFinite(p.value) && Number.isFinite(p.year),
    );
    if (points.length <= offset) return null;
    const sorted = points.some((p) => p.year > 0) ? [...points].sort((a, b) => a.year - b.year) : points;
    const v = sorted[sorted.length - 1 - offset];
    return v && Number.isFinite(v.value) ? v.value : null;
  }

  /**
   * Financial Health Score: Reward safe, solvent companies.
   * Max +2 points.
   */
  private financialHealthScore(metrics: MetricMap) {
    const getRecent = (key: string): number | null => this.recentMetric(metrics, key);

    const currentAssets = getRecent('currentAssets');
    const currentLiabilities = getRecent('currentLiabilities');
    
    // Try to get totalLiabilities, or compute it from Assets - Equity
    let totalLiabilities = getRecent('totalLiabilities');
    const totalAssets = getRecent('totalAssets');
    const equity = getRecent('totalStockholdersEquity');

    if (totalLiabilities === null && totalAssets !== null && equity !== null) {
        totalLiabilities = totalAssets - equity;
    }

    let score = 0;
    const details: string[] = [];

    // Current Ratio > 1.2
    if (currentAssets !== null && currentLiabilities !== null && currentLiabilities > 0) {
        const cr = currentAssets / currentLiabilities;
        if (cr > 1.2) {
            score += 1;
            details.push(`CR ${cr.toFixed(2)} > 1.2`);
        }
    }

    // Debt/Equity < 2.0 (Conservative solvency)
    if (totalLiabilities !== null && equity !== null && equity > 0) {
        const de = totalLiabilities / equity;
        if (de < 2.0) {
            score += 1;
            details.push(`D/E ${de.toFixed(2)} < 2.0`);
        }
    }

    return {
        score,
        detail: details.length > 0 ? details.join(', ') : 'no health bonus',
    };
  }

  /**
   * Piotroski F-Score components: Measures financial strength and improvement.
   * Based on the academic Piotroski F-Score methodology.
   * Max +6 points (we skip share dilution check as data not available).
   */
  private piotroskiScore(metrics: MetricMap, fundamentals: FundamentalsRecord | null) {
    const getRecent = (key: string, offset = 0): number | null => this.recentMetric(metrics, key, offset);

    let score = 0;
    const details: string[] = [];

    // 1. Positive ROA (Net Income / Total Assets > 0)
    const netIncome = getRecent('netIncome');
    const totalAssets = getRecent('totalAssets');
    if (netIncome !== null && totalAssets !== null && totalAssets > 0) {
      const roa = netIncome / totalAssets;
      if (roa > 0) {
        score += 1;
        details.push('ROA+');
      }

      // 2. ROA improving YoY
      const netIncomePrior = getRecent('netIncome', 1);
      const totalAssetsPrior = getRecent('totalAssets', 1);
      if (netIncomePrior !== null && totalAssetsPrior !== null && totalAssetsPrior > 0) {
        const roaPrior = netIncomePrior / totalAssetsPrior;
        if (roa > roaPrior) {
          score += 1;
          details.push('ROA↑');
        }
      }
    }

    // 3. Positive CFO
    const cfo = getRecent('CFO');
    if (cfo !== null && cfo > 0) {
      score += 1;
      details.push('CFO+');
    }

    // 4. Lower leverage YoY (totalLiabilities/totalAssets decreasing)
    // Fall back to Assets-Equity like financialHealthScore when the direct
    // totalLiabilities series is absent (else this leg silently never awards).
    const equity = getRecent('totalStockholdersEquity');
    const equityPrior = getRecent('totalStockholdersEquity', 1);
    let totalLiabilities = getRecent('totalLiabilities');
    let totalLiabilitiesPrior = getRecent('totalLiabilities', 1);
    if (totalLiabilities === null && totalAssets !== null && equity !== null) {
      totalLiabilities = totalAssets - equity;
    }
    const totalAssetsPriorForLev = getRecent('totalAssets', 1);
    if (totalLiabilitiesPrior === null && totalAssetsPriorForLev !== null && equityPrior !== null) {
      totalLiabilitiesPrior = totalAssetsPriorForLev - equityPrior;
    }
    const totalAssetsPrior = totalAssetsPriorForLev;
    if (
      totalLiabilities !== null && totalAssets !== null && totalAssets > 0 &&
      totalLiabilitiesPrior !== null && totalAssetsPrior !== null && totalAssetsPrior > 0
    ) {
      const leverage = totalLiabilities / totalAssets;
      const leveragePrior = totalLiabilitiesPrior / totalAssetsPrior;
      if (leverage < leveragePrior) {
        score += 1;
        details.push('Lev↓');
      }
    }

    // 5. Higher current ratio YoY
    const currentAssets = getRecent('currentAssets');
    const currentLiabilities = getRecent('currentLiabilities');
    const currentAssetsPrior = getRecent('currentAssets', 1);
    const currentLiabilitiesPrior = getRecent('currentLiabilities', 1);
    if (
      currentAssets !== null && currentLiabilities !== null && currentLiabilities > 0 &&
      currentAssetsPrior !== null && currentLiabilitiesPrior !== null && currentLiabilitiesPrior > 0
    ) {
      const cr = currentAssets / currentLiabilities;
      const crPrior = currentAssetsPrior / currentLiabilitiesPrior;
      if (cr > crPrior) {
        score += 1;
        details.push('CR↑');
      }
    }

    // 6. Higher asset turnover YoY (revenue/totalAssets)
    const revenue = getRecent('revenue');
    const revenuePrior = getRecent('revenue', 1);
    if (
      revenue !== null && totalAssets !== null && totalAssets > 0 &&
      revenuePrior !== null && totalAssetsPrior !== null && totalAssetsPrior > 0
    ) {
      const turnover = revenue / totalAssets;
      const turnoverPrior = revenuePrior / totalAssetsPrior;
      if (turnover > turnoverPrior) {
        score += 1;
        details.push('ATO↑');
      }
    }

    return {
      score,
      detail: details.length > 0 ? `Piotroski: ${details.join(', ')}` : 'no Piotroski signals',
    };
  }

  /**
   * Earnings Quality Score: Penalizes high accruals (NI >> CFO).
   * High accruals often signal earnings manipulation or low quality earnings.
   * Range: -1 to +1 points.
   */
  private earningsQualityScore(metrics: MetricMap) {
    const getRecent = (key: string): number | null => this.recentMetric(metrics, key);

    const netIncome = getRecent('netIncome');
    const cfo = getRecent('CFO');

    if (netIncome === null || cfo === null) {
      return { score: 0, detail: 'insufficient data' };
    }

    // If CFO > NI: cash-backed earnings (good quality)
    // If NI >> CFO significantly: high accruals (poor quality)
    // Worst case: burning cash (CFO<0) while reporting profits (NI>0) — classic accrual red flag.
    if (cfo < 0 && netIncome > 0) {
      return { score: -1, detail: 'CFO<0<NI (cash burn + reported profit)' };
    }
    if (cfo > 0 && netIncome > 0) {
      if (cfo >= netIncome) {
        return { score: 1, detail: 'CFO≥NI (quality earnings)' };
      }
      // High accruals: NI exceeds CFO by more than 50%
      if (netIncome > cfo * 1.5) {
        return { score: -1, detail: 'NI>>CFO (high accruals)' };
      }
    }

    return { score: 0, detail: 'neutral accruals' };
  }

  /**
   * Quality Fundamentals Score: Uses additional fundamentals data.
   * Rewards high profitability and recent growth signals.
   * Max +4 points.
   */
  private qualityFundamentalsScore(fundamentals: FundamentalsRecord | null) {
    if (!fundamentals) return { score: 0, detail: 'no fundamentals' };

    let score = 0;
    const details: string[] = [];

    // Profit margin > 10% (above average profitability)
    if (typeof fundamentals.profitMargin === 'number' && fundamentals.profitMargin > 0.10) {
      score += 1;
      details.push(`PM ${(fundamentals.profitMargin * 100).toFixed(1)}%`);
    }

    // Operating margin > 15% (strong operating efficiency)
    if (typeof fundamentals.operatingMargin === 'number' && fundamentals.operatingMargin > 0.15) {
      score += 1;
      details.push(`OM ${(fundamentals.operatingMargin * 100).toFixed(1)}%`);
    }

    // ROE > 15% from fundamentals (confirms statement-based ROE)
    if (typeof fundamentals.returnOnEquity === 'number' && fundamentals.returnOnEquity > 0.15) {
      score += 1;
      details.push(`ROE ${(fundamentals.returnOnEquity * 100).toFixed(1)}%`);
    }

    // Quarterly earnings growth > 10% YoY (recent momentum)
    if (typeof fundamentals.quarterlyEarningsGrowthYOY === 'number' && fundamentals.quarterlyEarningsGrowthYOY > 0.10) {
      score += 1;
      details.push(`QEG ${(fundamentals.quarterlyEarningsGrowthYOY * 100).toFixed(1)}%`);
    }

    return {
      score,
      detail: details.length > 0 ? details.join(', ') : 'no quality bonus',
    };
  }

  /**
   * Enhanced Valuation Score: Uses EV/EBITDA and P/B in addition to P/E and PEG.
   * Max +2 additional points.
   */
  private enhancedValuationScore(fundamentals: FundamentalsRecord | null) {
    if (!fundamentals) return { score: 0, detail: 'no fundamentals' };

    let score = 0;
    const details: string[] = [];

    // EV/EBITDA < 12: reasonably valued (lower is better)
    if (typeof fundamentals.evToEBITDA === 'number' && fundamentals.evToEBITDA > 0 && fundamentals.evToEBITDA < 12) {
      score += 1;
      details.push(`EV/EBITDA ${fundamentals.evToEBITDA.toFixed(1)}`);
    }

    // P/B < 3: value factor (lower is better for value stocks)
    if (typeof fundamentals.priceToBookRatio === 'number' && fundamentals.priceToBookRatio > 0 && fundamentals.priceToBookRatio < 3) {
      score += 1;
      details.push(`P/B ${fundamentals.priceToBookRatio.toFixed(2)}`);
    }

    return {
      score,
      detail: details.length > 0 ? details.join(', ') : 'no valuation bonus',
    };
  }

  /**
   * Debt-to-Equity Score: penalty-only (reward side is already covered by
   * financialHealthScore + liabilities dupont + Piotroski leverage leg —
   * rewarding it again here triple-counts one ratio). Range: -1 to 0.
   */
  private debtToEquityScore(metrics: MetricMap) {
    const getRecent = (key: string): number | null => this.recentMetric(metrics, key);

    // Try to get totalLiabilities directly, or compute from current + noncurrent
    let totalLiabilities = getRecent('totalLiabilities');
    const currentLiabilities = getRecent('currentLiabilities');
    const noncurrentLiabilities = getRecent('noncurrentLiabilities');
    
    if (totalLiabilities === null && currentLiabilities !== null && noncurrentLiabilities !== null) {
      totalLiabilities = currentLiabilities + noncurrentLiabilities;
    }
    
    const equity = getRecent('totalStockholdersEquity');

    if (totalLiabilities === null || equity === null || equity <= 0) {
      return { score: 0, detail: 'insufficient data for D/E' };
    }

    const debtToEquity = totalLiabilities / equity;

    if (debtToEquity > 2.0) {
      return { score: -1, detail: `D/E ${debtToEquity.toFixed(2)} (high debt)` };
    }

    return { score: 0, detail: `D/E ${debtToEquity.toFixed(2)} (ok)` };
  }

  /**
   * Free Cash Flow Yield Score: Rewards high FCF relative to market cap.
   * FCF Yield = (CFO - CapEx) / MarketCap
   * FCF Yield > 8%: +1 (excellent cash generation)
   * FCF Yield > 5%: +0.5 (good cash generation)
   * FCF Yield < 0:  -1 (burning cash)
   * Range: -1 to +1 points.
   */
  private fcfYieldScore(metrics: MetricMap, fundamentals: FundamentalsRecord | null) {
    if (!fundamentals || typeof fundamentals.marketCap !== 'number' || fundamentals.marketCap <= 0) {
      return { score: 0, detail: 'no market cap for FCF yield' };
    }

    const getRecent = (key: string): number | null => this.recentMetric(metrics, key);

    const cfo = getRecent('CFO');
    const cfi = getRecent('CFI');
    
    if (cfo === null) {
      return { score: 0, detail: 'no CFO data for FCF yield' };
    }

    // Approximate CapEx as negative CFI (investing outflows)
    // CFI is typically negative for companies investing in growth
    const capex = cfi !== null && cfi < 0 ? Math.abs(cfi) : 0;
    const fcf = cfo - capex;
    const fcfYield = (fcf / fundamentals.marketCap) * 100;

    if (fcf < 0) {
      // Only true cash burn (CFO<=0) is penalized; CFO-positive growth
      // investment (heavy CapEx year) scores 0, not -1.
      if (cfo <= 0) return { score: -1, detail: `FCF Yield ${fcfYield.toFixed(1)}% (cash burn)` };
      return { score: 0, detail: `FCF Yield ${fcfYield.toFixed(1)}% (investing year)` };
    }
    if (fcfYield > 8) {
      return { score: 1, detail: `FCF Yield ${fcfYield.toFixed(1)}% (excellent)` };
    }
    if (fcfYield > 5) {
      return { score: 0.5, detail: `FCF Yield ${fcfYield.toFixed(1)}% (good)` };
    }

    return { score: 0, detail: `FCF Yield ${fcfYield.toFixed(1)}%` };
  }
}
