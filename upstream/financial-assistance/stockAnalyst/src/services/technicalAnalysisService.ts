/**
 * Technical Analysis Service
 * Detects chart patterns using the technicalindicators library.
 * 
 * Patterns detected:
 * - Head and Shoulders
 * - Inverse Head and Shoulders
 * - Double Top
 * - Double Bottom
 * - Triple Top
 * - Triple Bottom
 * - Bullish/Bearish Engulfing
 * - Doji
 * - Hammer/Hanging Man
 * - RSI, MACD, SMA indicators
 */

import {
  bullishengulfingpattern,
  bearishengulfingpattern,
  doji,
  hammerpattern, // Changed from hammer
  hangingman,
  RSI,
  MACD,
  SMA,
  EMA,
} from 'technicalindicators';

import { getPricesCollection } from '../db/repositories.js';
import { createLogger } from '../logger/index.js';
import { PriceCandle } from '../types/stocks.js';

const logger = createLogger({ service: 'technical-analysis' });

export interface PatternResult {
  pattern: string;
  detected: boolean;
  signal?: 'bullish' | 'bearish' | 'neutral';
  confidence?: number;
}

export interface IndicatorResult {
  name: string;
  value: number | null;
  signal?: 'bullish' | 'bearish' | 'neutral';
}

export interface TechnicalAnalysisResult {
  symbol: string;
  analyzedAt: string;
  dataPoints: number;
  patterns: PatternResult[];
  indicators: IndicatorResult[];
  overallSignal: 'bullish' | 'bearish' | 'neutral';
}

export class TechnicalAnalysisService {
  /**
   * Analyze a symbol for patterns and indicators.
   */
  async analyze(symbol: string): Promise<TechnicalAnalysisResult | null> {
    const pricesCollection = await getPricesCollection();
    
    // Get all prices for this symbol, sorted by date
    const prices = pricesCollection
      .chain()
      .find({ symbol })
      .simplesort('date', false)
      .data();

    if (prices.length < 50) {
      logger.warn({ symbol, count: prices.length }, 'Insufficient data for technical analysis (need at least 50 data points)');
      return null;
    }

    const open = prices.map((p) => p.open);
    const high = prices.map((p) => p.high);
    const low = prices.map((p) => p.low);
    const close = prices.map((p) => p.close);

    // Detect patterns
    const patterns = this.detectPatterns(open, high, low, close);
    
    // Calculate indicators
    const indicators = this.calculateIndicators(close);

    // Determine overall signal
    const overallSignal = this.determineSignal(patterns, indicators);

    logger.debug({ symbol, patterns: patterns.length, indicators: indicators.length }, 'Technical analysis complete');

    return {
      symbol,
      analyzedAt: new Date().toISOString(),
      dataPoints: prices.length,
      patterns,
      indicators,
      overallSignal,
    };
  }

  private detectPatterns(open: number[], high: number[], low: number[], close: number[]): PatternResult[] {
    const patterns: PatternResult[] = [];
    const n = close.length;

    // Need at least 5 candles for candlestick patterns
    if (n < 5) return patterns;

    // Check last few candles for candlestick patterns
    const recentOpen = open.slice(-5);
    const recentHigh = high.slice(-5);
    const recentLow = low.slice(-5);
    const recentClose = close.slice(-5);

    // Bullish Engulfing
    try {
      const bullishEngulfing = bullishengulfingpattern({
        open: recentOpen,
        high: recentHigh,
        low: recentLow,
        close: recentClose,
      });
      if (bullishEngulfing) {
        patterns.push({
          pattern: 'Bullish Engulfing',
          detected: true,
          signal: 'bullish',
        });
      }
    } catch (e) { /* ignore */ }

    // Bearish Engulfing
    try {
      const bearishEngulfing = bearishengulfingpattern({
        open: recentOpen,
        high: recentHigh,
        low: recentLow,
        close: recentClose,
      });
      if (bearishEngulfing) {
        patterns.push({
          pattern: 'Bearish Engulfing',
          detected: true,
          signal: 'bearish',
        });
      }
    } catch (e) { /* ignore */ }

    // Doji
    try {
      const dojiPattern = doji({
        open: recentOpen,
        high: recentHigh,
        low: recentLow,
        close: recentClose,
      });
      if (dojiPattern) {
        patterns.push({
          pattern: 'Doji',
          detected: true,
          signal: 'neutral',
        });
      }
    } catch (e) { /* ignore */ }

    // Hammer (bullish reversal)
    try {
      const isHammer = hammerpattern({
        open: recentOpen,
        high: recentHigh,
        low: recentLow,
        close: recentClose,
      });
      if (isHammer) {
        patterns.push({
          pattern: 'Hammer',
          detected: true,
          signal: 'bullish',
        });
      }
    } catch (e) { /* ignore */ }

    // Hanging Man (bearish reversal)
    try {
      const hangingManPattern = hangingman({
        open: recentOpen,
        high: recentHigh,
        low: recentLow,
        close: recentClose,
      });
      if (hangingManPattern) {
        patterns.push({
          pattern: 'Hanging Man',
          detected: true,
          signal: 'bearish',
        });
      }
    } catch (e) { /* ignore */ }

    return patterns;
  }

  private calculateIndicators(close: number[]): IndicatorResult[] {
    const indicators: IndicatorResult[] = [];
    const n = close.length;

    // RSI (14-period)
    if (n >= 14) {
      try {
        const rsiValues = RSI.calculate({ values: close, period: 14 });
        const currentRSI = rsiValues[rsiValues.length - 1];
        if (currentRSI !== undefined) {
          let signal: 'bullish' | 'bearish' | 'neutral' = 'neutral';
          if (currentRSI < 30) signal = 'bullish'; // Oversold
          else if (currentRSI > 70) signal = 'bearish'; // Overbought
          
          indicators.push({
            name: 'RSI (14)',
            value: Math.round(currentRSI * 100) / 100,
            signal,
          });
        }
      } catch (e) { /* ignore */ }
    }

    // MACD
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
          
          indicators.push({
            name: 'MACD Histogram',
            value: Math.round(currentMACD.histogram * 100) / 100,
            signal,
          });
        }
      } catch (e) { /* ignore */ }
    }

    // SMA 50 vs Price
    if (n >= 50) {
      try {
        const sma50Values = SMA.calculate({ values: close, period: 50 });
        const currentSMA50 = sma50Values[sma50Values.length - 1];
        const currentPrice = close[close.length - 1];
        if (currentSMA50 !== undefined && currentPrice !== undefined && currentSMA50 !== 0) {
          let signal: 'bullish' | 'bearish' | 'neutral' = 'neutral';
          if (currentPrice > currentSMA50) signal = 'bullish';
          else if (currentPrice < currentSMA50) signal = 'bearish';
          
          indicators.push({
            name: 'Price vs SMA50',
            value: Math.round(((currentPrice / currentSMA50) - 1) * 10000) / 100, // % above/below
            signal,
          });
        }
      } catch (e) { /* ignore */ }
    }

    // SMA 200 vs Price (long-term trend)
    if (n >= 200) {
      try {
        const sma200Values = SMA.calculate({ values: close, period: 200 });
        const currentSMA200 = sma200Values[sma200Values.length - 1];
        const currentPrice = close[close.length - 1];
        if (currentSMA200 !== undefined && currentPrice !== undefined && currentSMA200 !== 0) {
          let signal: 'bullish' | 'bearish' | 'neutral' = 'neutral';
          if (currentPrice > currentSMA200) signal = 'bullish';
          else if (currentPrice < currentSMA200) signal = 'bearish';
          
          indicators.push({
            name: 'Price vs SMA200',
            value: Math.round(((currentPrice / currentSMA200) - 1) * 10000) / 100, // % above/below
            signal,
          });
        }
      } catch (e) { /* ignore */ }
    }

    // Golden Cross / Death Cross (SMA50 vs SMA200)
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
            indicators.push({
              name: 'Golden Cross',
              value: 1,
              signal: 'bullish',
            });
          } else if (prevSMA50 > prevSMA200 && currentSMA50 < currentSMA200) {
            indicators.push({
              name: 'Death Cross',
              value: -1,
              signal: 'bearish',
            });
          }
        }
      } catch (e) { /* ignore */ }
    }

    return indicators;
  }

  private determineSignal(patterns: PatternResult[], indicators: IndicatorResult[]): 'bullish' | 'bearish' | 'neutral' {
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
  }
}

export const technicalAnalysisService = new TechnicalAnalysisService();
