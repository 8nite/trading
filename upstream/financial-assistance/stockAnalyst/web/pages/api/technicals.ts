import type { NextApiRequest, NextApiResponse } from 'next';
import { config as loadEnv } from 'dotenv';
import Database from 'better-sqlite3';
import fs from 'fs';
import path from 'path';

// Technical indicators (inline to avoid ESM issues in Next.js API routes)
import {
  bullishengulfingpattern,
  bearishengulfingpattern,
  doji,
  hammerpattern, // Changed from hammer
  hangingman,
  RSI,
  MACD,
  SMA,
} from 'technicalindicators';

type PatternResult = {
  pattern: string;
  detected: boolean;
  signal?: 'bullish' | 'bearish' | 'neutral';
};

type IndicatorResult = {
  name: string;
  value: number | null;
  signal?: 'bullish' | 'bearish' | 'neutral';
};

type TechnicalAnalysisResult = {
  symbol: string;
  analyzedAt: string;
  dataPoints: number;
  patterns: PatternResult[];
  indicators: IndicatorResult[];
  overallSignal: 'bullish' | 'bearish' | 'neutral';
};

type TechnicalsResponse = {
  data: TechnicalAnalysisResult | null;
  error?: string;
};

type PriceCandle = {
  symbol: string;
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
};

const findRepoRoot = () => {
  let currentDir = process.cwd();
  for (let i = 0; i < 10; i += 1) {
    if (fs.existsSync(path.join(currentDir, 'src')) && fs.existsSync(path.join(currentDir, 'web'))) {
      return currentDir;
    }
    const parentDir = path.dirname(currentDir);
    if (parentDir === currentDir) break;
    currentDir = parentDir;
  }
  return process.cwd();
};

const ensureEnvLoaded = () => {
  const g = globalThis as unknown as { __webEnvLoaded?: boolean };
  if (g.__webEnvLoaded) return;
  g.__webEnvLoaded = true;
  const envPath = path.join(findRepoRoot(), '.env');
  if (fs.existsSync(envPath)) {
    loadEnv({ path: envPath });
  }
};

ensureEnvLoaded();

const resolveDbPath = () => {
  const repoRoot = findRepoRoot();
  const candidates = [
    path.resolve(repoRoot, process.env.DB_PATH || './data/stock-analyst.sqlite'),
    path.resolve(repoRoot, 'data', 'stock-analyst.sqlite'),
  ];
  return candidates.find((p) => fs.existsSync(p));
};

const getPrices = (symbol: string): PriceCandle[] => {
  const dbPath = resolveDbPath();
  if (!dbPath) return [];

  const db = new Database(dbPath, { readonly: true });
  try {
    const stmt = db.prepare(`
      SELECT data FROM documents 
      WHERE type = 'prices' AND json_extract(data, '$.symbol') = ?
      ORDER BY json_extract(data, '$.date') ASC
    `);
    const rows = stmt.all(symbol) as Array<{ data: string }>;
    return rows.map((row) => JSON.parse(row.data) as PriceCandle);
  } finally {
    db.close();
  }
};

const detectPatterns = (open: number[], high: number[], low: number[], close: number[]): PatternResult[] => {
  const patterns: PatternResult[] = [];
  const n = close.length;
  if (n < 5) return patterns;

  const recentOpen = open.slice(-5);
  const recentHigh = high.slice(-5);
  const recentLow = low.slice(-5);
  const recentClose = close.slice(-5);

  try {
    if (bullishengulfingpattern({ open: recentOpen, high: recentHigh, low: recentLow, close: recentClose })) {
      patterns.push({ pattern: 'Bullish Engulfing', detected: true, signal: 'bullish' });
    }
  } catch { /* ignore */ }

  try {
    if (bearishengulfingpattern({ open: recentOpen, high: recentHigh, low: recentLow, close: recentClose })) {
      patterns.push({ pattern: 'Bearish Engulfing', detected: true, signal: 'bearish' });
    }
  } catch { /* ignore */ }

  try {
    if (doji({ open: recentOpen, high: recentHigh, low: recentLow, close: recentClose })) {
      patterns.push({ pattern: 'Doji', detected: true, signal: 'neutral' });
    }
  } catch { /* ignore */ }

  try {
    if (hammerpattern({ open: recentOpen, high: recentHigh, low: recentLow, close: recentClose })) {
      patterns.push({ pattern: 'Hammer', detected: true, signal: 'bullish' });
    }
  } catch { /* ignore */ }

  try {
    if (hangingman({ open: recentOpen, high: recentHigh, low: recentLow, close: recentClose })) {
      patterns.push({ pattern: 'Hanging Man', detected: true, signal: 'bearish' });
    }
  } catch { /* ignore */ }

  return patterns;
};

const calculateIndicators = (close: number[]): IndicatorResult[] => {
  const indicators: IndicatorResult[] = [];
  const n = close.length;

  if (n >= 14) {
    try {
      const rsiValues = RSI.calculate({ values: close, period: 14 });
      const currentRSI = rsiValues[rsiValues.length - 1];
      if (currentRSI !== undefined) {
        let signal: 'bullish' | 'bearish' | 'neutral' = 'neutral';
        if (currentRSI < 30) signal = 'bullish';
        else if (currentRSI > 70) signal = 'bearish';
        indicators.push({ name: 'RSI (14)', value: Math.round(currentRSI * 100) / 100, signal });
      }
    } catch { /* ignore */ }
  }

  if (n >= 26) {
    try {
      const macdValues = MACD.calculate({
        values: close,
        fastPeriod: 12,
        slowPeriod: 26,
        signalPeriod: 9,
        SimpleMAOscillator: false,
        SimpleMASignal: false,
      });
      const currentMACD = macdValues[macdValues.length - 1];
      if (currentMACD?.histogram !== undefined) {
        let signal: 'bullish' | 'bearish' | 'neutral' = 'neutral';
        if (currentMACD.histogram > 0) signal = 'bullish';
        else if (currentMACD.histogram < 0) signal = 'bearish';
        indicators.push({ name: 'MACD Histogram', value: Math.round(currentMACD.histogram * 100) / 100, signal });
      }
    } catch { /* ignore */ }
  }

  if (n >= 50) {
    try {
      const sma50Values = SMA.calculate({ values: close, period: 50 });
      const currentSMA50 = sma50Values[sma50Values.length - 1];
      const currentPrice = close[close.length - 1];
      if (currentSMA50 !== undefined) {
        let signal: 'bullish' | 'bearish' | 'neutral' = 'neutral';
        if (currentPrice > currentSMA50) signal = 'bullish';
        else if (currentPrice < currentSMA50) signal = 'bearish';
        indicators.push({
          name: 'Price vs SMA50',
          value: Math.round(((currentPrice / currentSMA50) - 1) * 10000) / 100,
          signal,
        });
      }
    } catch { /* ignore */ }
  }

  if (n >= 200) {
    try {
      const sma50Values = SMA.calculate({ values: close, period: 50 });
      const sma200Values = SMA.calculate({ values: close, period: 200 });
      const currentSMA50 = sma50Values[sma50Values.length - 1];
      const currentSMA200 = sma200Values[sma200Values.length - 1];
      const prevSMA50 = sma50Values[sma50Values.length - 2];
      const prevSMA200 = sma200Values[sma200Values.length - 2];

      if (currentSMA50 && currentSMA200 && prevSMA50 && prevSMA200) {
        if (prevSMA50 < prevSMA200 && currentSMA50 > currentSMA200) {
          indicators.push({ name: 'Golden Cross', value: 1, signal: 'bullish' });
        } else if (prevSMA50 > prevSMA200 && currentSMA50 < currentSMA200) {
          indicators.push({ name: 'Death Cross', value: -1, signal: 'bearish' });
        }
      }

      const currentPrice = close[close.length - 1];
      if (currentSMA200) {
        let signal: 'bullish' | 'bearish' | 'neutral' = 'neutral';
        if (currentPrice > currentSMA200) signal = 'bullish';
        else if (currentPrice < currentSMA200) signal = 'bearish';
        indicators.push({
          name: 'Price vs SMA200',
          value: Math.round(((currentPrice / currentSMA200) - 1) * 10000) / 100,
          signal,
        });
      }
    } catch { /* ignore */ }
  }

  return indicators;
};

const determineSignal = (patterns: PatternResult[], indicators: IndicatorResult[]): 'bullish' | 'bearish' | 'neutral' => {
  let bullishCount = 0;
  let bearishCount = 0;

  for (const p of patterns) {
    if (p.signal === 'bullish') bullishCount++;
    else if (p.signal === 'bearish') bearishCount++;
  }

  for (const i of indicators) {
    if (i.signal === 'bullish') bullishCount++;
    else if (i.signal === 'bearish') bearishCount++;
  }

  if (bullishCount > bearishCount + 1) return 'bullish';
  if (bearishCount > bullishCount + 1) return 'bearish';
  return 'neutral';
};

export default async function handler(
  req: NextApiRequest,
  res: NextApiResponse<TechnicalsResponse>
) {
  const symbol = (req.query.symbol as string)?.trim().toUpperCase();
  if (!symbol) {
    res.status(400).json({ data: null, error: 'Missing symbol query param' });
    return;
  }

  const prices = getPrices(symbol);
  if (prices.length < 50) {
    res.status(200).json({
      data: null,
      error: `Insufficient data: ${prices.length} candles (need at least 50)`,
    });
    return;
  }

  const open = prices.map((p) => p.open);
  const high = prices.map((p) => p.high);
  const low = prices.map((p) => p.low);
  const close = prices.map((p) => p.close);

  const patterns = detectPatterns(open, high, low, close);
  const indicators = calculateIndicators(close);
  const overallSignal = determineSignal(patterns, indicators);

  const result: TechnicalAnalysisResult = {
    symbol,
    analyzedAt: new Date().toISOString(),
    dataPoints: prices.length,
    patterns,
    indicators,
    overallSignal,
  };

  res.status(200).json({ data: result });
}
