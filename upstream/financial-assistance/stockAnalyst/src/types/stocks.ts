export interface SymbolRecord {
  ticker: string;
  exchange: string;
  name?: string;
  active: boolean;
  source: string;
  fetchedAt: string;
}

export interface PriceCandle {
  symbol: string;
  date: string; // ISO date
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  source: string;
  fetchedAt: string;
}

export interface FundamentalsRecord {
  symbol: string;
  beta?: number;
  pe?: number;
  peg?: number;
  epsGrowth?: number;
  sector?: string;
  industry?: string;
  marketCap?: number;
  ebitda?: number;
  bookValue?: number;
  dividendPerShare?: number;
  dividendYield?: number;
  profitMargin?: number;
  operatingMargin?: number;
  returnOnAssets?: number;
  returnOnEquity?: number;
  revenueTTM?: number;
  grossProfitTTM?: number;
  dilutedEPSTTM?: number;
  quarterlyEarningsGrowthYOY?: number;
  quarterlyRevenueGrowthYOY?: number;
  analystTargetPrice?: number;
  trailingPE?: number;
  forwardPE?: number;
  priceToSalesRatio?: number;
  priceToBookRatio?: number;
  evToRevenue?: number;
  evToEBITDA?: number;
  source: string;
  fetchedAt: string;
}

export interface AnalysisRecord {
  symbol: string;
  passedRules: string[];
  failedRules: string[];
  score: number;
  priceMomentum?: {
    month1: number;
    month3: number;
    month6: number;
    year1: number;
  };
  sector?: string;
  notes?: string;
  updatedAt: string;
}

export interface TechnicalAnalysisRecord {
  symbol: string;
  patterns: Array<{
    pattern: string;
    detected: boolean;
    signal?: 'bullish' | 'bearish' | 'neutral';
  }>;
  indicators: Array<{
    name: string;
    value: number | null;
    signal?: 'bullish' | 'bearish' | 'neutral';
  }>;
  overallSignal: 'bullish' | 'bearish' | 'neutral';
  dataPoints: number;
  updatedAt: string;
}

export type StatementKind = 'ratios' | 'cashflow' | 'balance' | 'income';

export type MetricPoint = {
  year: number;
  value: number;
};

export interface StatementRecord {
  symbol: string;
  kind: StatementKind;
  metrics: Record<string, number[] | MetricPoint[]>;
  source: string;
  updatedAt: string;
}
