import { PriceInterval } from '../config/index.js';
import { PriceCandle } from '../types/stocks.js';

const getQuarterKey = (dateString: string) => {
  const date = new Date(dateString);
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  const quarter = Math.floor(date.getUTCMonth() / 3) + 1;
  return `${date.getUTCFullYear()}-Q${quarter}`;
};

const getMonthKey = (dateString: string) => {
  const date = new Date(dateString);
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  const year = date.getUTCFullYear();
  const month = String(date.getUTCMonth() + 1).padStart(2, '0');
  return `${year}-${month}`;
};

const aggregateQuarterly = (candles: PriceCandle[]): PriceCandle[] => {
  const buckets = new Map<string, PriceCandle[]>();
  for (const candle of candles) {
    const key = getQuarterKey(candle.date);
    if (!key) {
      continue;
    }
    const bucket = buckets.get(key);
    if (bucket) {
      bucket.push(candle);
    } else {
      buckets.set(key, [candle]);
    }
  }

  const aggregated: PriceCandle[] = [];
  for (const bucket of buckets.values()) {
    if (bucket.length === 0) {
      continue;
    }
    const sorted = bucket.slice().sort((a, b) => a.date.localeCompare(b.date));
    const first = sorted[0];
    const last = sorted[sorted.length - 1];
    if (!first || !last) {
      continue;
    }
    const anchor = bucket[0] ?? first;
    let high = anchor.high;
    let low = anchor.low;
    let volume = 0;
    for (const candle of bucket) {
      high = Math.max(high, candle.high);
      low = Math.min(low, candle.low);
      volume += candle.volume ?? 0;
    }
    aggregated.push({
      symbol: last.symbol,
      date: last.date,
      open: first.open,
      high,
      low,
      close: last.close,
      volume,
      source: `${last.source}-quarterly`,
      fetchedAt: last.fetchedAt,
    });
  }

  return aggregated.sort((a, b) => a.date.localeCompare(b.date));
};

const aggregateMonthly = (candles: PriceCandle[]): PriceCandle[] => {
  const buckets = new Map<string, PriceCandle[]>();
  for (const candle of candles) {
    const key = getMonthKey(candle.date);
    if (!key) {
      continue;
    }
    const bucket = buckets.get(key);
    if (bucket) {
      bucket.push(candle);
    } else {
      buckets.set(key, [candle]);
    }
  }

  const aggregated: PriceCandle[] = [];
  for (const bucket of buckets.values()) {
    if (bucket.length === 0) {
      continue;
    }
    const sorted = bucket.slice().sort((a, b) => a.date.localeCompare(b.date));
    const first = sorted[0];
    const last = sorted[sorted.length - 1];
    if (!first || !last) {
      continue;
    }
    const anchor = bucket[0] ?? first;
    let high = anchor.high;
    let low = anchor.low;
    let volume = 0;
    for (const candle of bucket) {
      high = Math.max(high, candle.high);
      low = Math.min(low, candle.low);
      volume += candle.volume ?? 0;
    }
    aggregated.push({
      symbol: last.symbol,
      date: last.date,
      open: first.open,
      high,
      low,
      close: last.close,
      volume,
      source: `${last.source}-monthly`,
      fetchedAt: last.fetchedAt,
    });
  }

  return aggregated.sort((a, b) => a.date.localeCompare(b.date));
};

export const aggregateCandles = (candles: PriceCandle[], interval: PriceInterval): PriceCandle[] => {
  switch (interval) {
    case 'quarterly':
      return aggregateQuarterly(candles);
    case 'monthly':
      return aggregateMonthly(candles);
    default:
      // For any other interval (or 'daily'), return candles as-is
      return candles;
  }
};
