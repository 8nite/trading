/**
 * Timeframe Aggregator
 * Aggregates 1-minute OHLC bars into higher timeframes using MongoDB aggregation pipeline.
 */

export const TIMEFRAME_MINUTES = {
  '1m': 1, '1': 1,
  '3m': 3, '3': 3,
  '5m': 5, '5': 5,
  '15m': 15, '15': 15,
  '30m': 30, '30': 30,
  '1h': 60, '60': 60,
  '2h': 120, '120': 120,
  '4h': 240, '240': 240,
  '1d': 1440, '1D': 1440, 'D': 1440,
  '1w': 10080, '1W': 10080, 'W': 10080,
  '1M': 43200, 'M': 43200
};

export async function aggregateTimeframe(db, instrument, timeframe, from, to, limit = 10000) {
  const normalizedTimeframe = normalizeTimeframe(timeframe);
  const minutes = getTimeframeMinutes(normalizedTimeframe);
  if (!minutes || minutes <= 1) {
    const query = { instrument };
    if (from || to) {
      query.timestamp = {};
      if (from) query.timestamp.$gte = from;
      if (to) query.timestamp.$lte = to;
    }
    const cursor = db.collection('ohlc_data')
      .find(query)
      .project({ _id: 0, instrument: 0 });

    if (!from && !to && limit > 0) {
      const rows = await cursor.sort({ timestamp: -1 }).limit(limit).toArray();
      rows.reverse();
      return rows;
    }

    if (limit > 0) {
      cursor.limit(limit);
    }

    return cursor.sort({ timestamp: 1 }).toArray();
  }

  const msInterval = minutes * 60 * 1000;
  const matchStage = { instrument };
  if (from || to) {
    matchStage.timestamp = {};
    if (from) matchStage.timestamp.$gte = from;
    if (to) matchStage.timestamp.$lte = to;
  }

  const pipeline = [
    { $match: matchStage },
    { $sort: { timestamp: 1 } },
    {
      $group: {
        _id: {
          $subtract: [
            { $toLong: '$timestamp' },
            { $mod: [{ $toLong: '$timestamp' }, msInterval] }
          ]
        },
        timestamp: { $first: '$timestamp' },
        open: { $first: '$open' },
        high: { $max: '$high' },
        low: { $min: '$low' },
        close: { $last: '$close' },
        volume: { $sum: '$volume' }
      }
    },
    { $sort: { _id: 1 } },
    { $project: { _id: 0, timestamp: 1, open: 1, high: 1, low: 1, close: 1, volume: 1 } },
  ];

  if (!from && !to && limit > 0) {
    pipeline.push(
      { $sort: { timestamp: -1 } },
      { $limit: limit },
      { $sort: { timestamp: 1 } }
    );
  } else if (limit > 0) {
    pipeline.push({ $limit: limit });
  }

  return db.collection('ohlc_data').aggregate(pipeline).toArray();
}

export function normalizeTimeframe(timeframe) {
  if (!timeframe) return '1m';
  const value = String(timeframe).trim();
  if (!value) return '1m';

  const upper = value.toUpperCase();
  const lookup = {
    M1: '1m',
    M3: '3m',
    M5: '5m',
    M15: '15m',
    M30: '30m',
    H1: '1h',
    H2: '2h',
    H4: '4h',
    D1: '1d',
    W1: '1w',
    MN1: '1M',
  };

  return lookup[upper] || value;
}

export function getTimeframeMinutes(timeframe) {
  return TIMEFRAME_MINUTES[normalizeTimeframe(timeframe)] || 1;
}

export function alignTimestampToTimeframe(timestamp, timeframe) {
  const date = timestamp instanceof Date ? timestamp : new Date(timestamp);
  if (Number.isNaN(date.getTime())) return null;

  const minutes = getTimeframeMinutes(timeframe);
  const intervalMs = minutes * 60 * 1000;
  return new Date(Math.floor(date.getTime() / intervalMs) * intervalMs);
}

export function aggregateBars(bars, timeframe) {
  const normalizedTimeframe = normalizeTimeframe(timeframe);
  const minutes = getTimeframeMinutes(normalizedTimeframe);
  if (minutes <= 1) {
    return bars.map((bar) => ({
      ...bar,
      timestamp: bar.timestamp instanceof Date ? bar.timestamp : new Date(bar.timestamp),
    }));
  }

  const aggregated = [];
  let current = null;

  for (const inputBar of bars) {
    const timestamp = alignTimestampToTimeframe(inputBar.timestamp, normalizedTimeframe);
    if (!timestamp) continue;

    const bar = {
      ...inputBar,
      timestamp,
    };

    if (!current || current.timestamp.getTime() !== timestamp.getTime()) {
      current = {
        timestamp,
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
        volume: Number(bar.volume || 0),
        source: bar.source,
      };
      aggregated.push(current);
      continue;
    }

    current.high = Math.max(current.high, bar.high);
    current.low = Math.min(current.low, bar.low);
    current.close = bar.close;
    current.volume += Number(bar.volume || 0);
  }

  return aggregated;
}
