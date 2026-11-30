import dotenv from 'dotenv';
import { promises as fs } from 'fs';
import {
  aggregateBars,
  aggregateTimeframe,
  alignTimestampToTimeframe,
  getTimeframeMinutes,
  normalizeTimeframe,
} from './timeframe-aggregator.js';
import { normalizeInstrumentInput } from './csv-import.js';

dotenv.config();

const DEFAULT_SIGNAL_API_URL = 'https://signal-api.nexvision.cc';
const DEFAULT_SIGNAL_API_MANIFEST_PATH = '/home/herbert/signal-algo-trade/signal-api/k8s/deployment.yaml';
const DEFAULT_SIGNAL_API_TIMEOUT_MS = 10000;
const DEFAULT_SIGNAL_API_CACHE_TTL_MS = 20000;
const DEFAULT_SIGNAL_API_SYMBOL_CACHE_TTL_MS = 60000;
const DEFAULT_SIGNAL_API_MAX_FETCH_BARS = 200000;
const DEFAULT_SIGNAL_API_RANGE_FETCH_BARS = 200000;

let signalApiConfigPromise;
const requestCache = new Map();
const symbolAvailabilityCache = new Map();

export async function getMergedOhlcData({ db, instrument, timeframe = '1m', from = null, to = null, limit = 10000 }) {
  const normalizedInstrument = normalizeInstrumentInput(instrument);
  if (!normalizedInstrument) return [];

  const normalizedTimeframe = normalizeTimeframe(timeframe);
  const safeLimit = toPositiveInteger(limit);
  const hasRange = Boolean(from || to);

  const [localBars, remoteBars] = await Promise.all([
    getLocalOhlcData({ db, instrument: normalizedInstrument, timeframe: normalizedTimeframe, from, to, limit: safeLimit }),
    getSignalApiOhlcData({ instrument: normalizedInstrument, timeframe: normalizedTimeframe, from, to, limit: safeLimit }),
  ]);

  return applyLimit(mergeBars(localBars, remoteBars), safeLimit, hasRange);
}

export async function getMergedOhlcRange({ db, instrument }) {
  const normalizedInstrument = normalizeInstrumentInput(instrument);
  if (!normalizedInstrument) {
    return { instrument: null, totalBars: 0, availableFrom: null, availableTo: null };
  }

  const collection = db.collection('ohlc_data');
  const [firstBar, lastBar, localCount, remoteBars] = await Promise.all([
    collection.find({ instrument: normalizedInstrument }).sort({ timestamp: 1 }).limit(1).project({ _id: 0, timestamp: 1 }).toArray(),
    collection.find({ instrument: normalizedInstrument }).sort({ timestamp: -1 }).limit(1).project({ _id: 0, timestamp: 1 }).toArray(),
    collection.countDocuments({ instrument: normalizedInstrument }),
    getSignalApiOhlcData({
      instrument: normalizedInstrument,
      timeframe: '1m',
      limit: await getSignalApiRangeFetchLimit(),
    }),
  ]);

  const remoteFirst = remoteBars[0]?.timestamp || null;
  const remoteLast = remoteBars[remoteBars.length - 1]?.timestamp || null;

  if (localCount === 0 && remoteBars.length === 0) {
    return {
      instrument: normalizedInstrument,
      totalBars: 0,
      availableFrom: null,
      availableTo: null,
    };
  }

  const overlapCount = remoteBars.length > 0
    ? await countOverlappingLocalBars(collection, normalizedInstrument, remoteBars)
    : 0;

  return {
    instrument: normalizedInstrument,
    totalBars: localCount + remoteBars.length - overlapCount,
    availableFrom: minDate(firstBar[0]?.timestamp || null, remoteFirst),
    availableTo: maxDate(lastBar[0]?.timestamp || null, remoteLast),
  };
}

export async function listMergedInstruments(db) {
  const localInstruments = await db.collection('instruments')
    .find({})
    .sort({ symbol: 1 })
    .project({ _id: 0 })
    .toArray();

  const bySymbol = new Map(
    localInstruments.map((instrument) => [
      instrument.symbol,
      { ...instrument },
    ])
  );

  const signalApiConfig = await getSignalApiConfig();
  if (!signalApiConfig.enabled) {
    return Array.from(bySymbol.values()).sort(compareInstruments);
  }

  const candidateSymbols = new Set([
    ...Array.from(bySymbol.keys()),
    ...signalApiConfig.instrumentCandidates,
  ]);

  const remoteChecks = await Promise.allSettled(
    Array.from(candidateSymbols).map(async (symbol) => ({
      symbol,
      available: await hasSignalApiBars(symbol),
    }))
  );

  for (const result of remoteChecks) {
    if (result.status !== 'fulfilled' || !result.value.available) continue;

    const existing = bySymbol.get(result.value.symbol);
    if (!existing) {
      bySymbol.set(result.value.symbol, {
        symbol: result.value.symbol,
        name: result.value.symbol,
      });
    }
  }

  return Array.from(bySymbol.values()).sort(compareInstruments);
}

async function getLocalOhlcData({ db, instrument, timeframe, from, to, limit }) {
  if (normalizeTimeframe(timeframe) === '1m') {
    return getLocalMinuteBars({ db, instrument, from, to, limit });
  }

  const rows = await aggregateTimeframe(db, instrument, timeframe, from, to, limit);
  return rows.map(normalizeLocalBar).filter(Boolean);
}

async function getLocalMinuteBars({ db, instrument, from, to, limit }) {
  const query = { instrument };
  if (from || to) {
    query.timestamp = {};
    if (from) query.timestamp.$gte = from;
    if (to) query.timestamp.$lte = to;
  }

  const cursor = db.collection('ohlc_data')
    .find(query)
    .project({ _id: 0, instrument: 0 });

  let rows;
  if (!from && !to && limit > 0) {
    rows = await cursor.sort({ timestamp: -1 }).limit(limit).toArray();
    rows.reverse();
  } else {
    if (limit > 0) {
      cursor.limit(limit);
    }
    rows = await cursor.sort({ timestamp: 1 }).toArray();
  }

  return rows.map(normalizeLocalBar).filter(Boolean);
}

async function getSignalApiOhlcData({ instrument, timeframe, from = null, to = null, limit = 10000 }) {
  const signalApiConfig = await getSignalApiConfig();
  if (!signalApiConfig.enabled) return [];

  try {
    const rawLimit = getSignalApiFetchLimit({
      timeframe,
      from,
      to,
      limit,
      maxFetchBars: signalApiConfig.maxFetchBars,
    });

    const minuteBars = await fetchSignalApiMinuteBars(instrument, rawLimit);
    const filteredBars = filterBarsByRange(minuteBars, from, to);
    const normalizedTimeframe = normalizeTimeframe(timeframe);
    const timeframeBars = normalizedTimeframe === '1m'
      ? filteredBars
      : aggregateBars(filteredBars, normalizedTimeframe);

    return applyLimit(timeframeBars, toPositiveInteger(limit), Boolean(from || to));
  } catch (error) {
    console.warn(`Signal API fetch failed for ${instrument}: ${error.message}`);
    return [];
  }
}

async function fetchSignalApiMinuteBars(instrument, limit) {
  const signalApiConfig = await getSignalApiConfig();
  if (!signalApiConfig.enabled) return [];

  const safeLimit = Math.max(1, Math.min(toPositiveInteger(limit) || 1, signalApiConfig.maxFetchBars));
  const cacheKey = `bars:${instrument}:${safeLimit}`;

  return readCached(cacheKey, signalApiConfig.cacheTtlMs, async () => {
    const url = new URL('/api/v1/bars/history', signalApiConfig.url);
    url.searchParams.set('symbol', instrument);
    url.searchParams.set('timeframe', 'M1');
    url.searchParams.set('limit', String(safeLimit));

    const response = await fetchWithTimeout(url, {
      headers: { 'X-API-Key': signalApiConfig.apiKey },
    }, signalApiConfig.timeoutMs);

    if (!response.ok) {
      throw new Error(`Signal API returned ${response.status}`);
    }

    const payload = await response.json();
    return Array.isArray(payload.bars)
      ? dedupeBars(payload.bars.map(normalizeSignalApiBar).filter(Boolean))
      : [];
  });
}

async function hasSignalApiBars(symbol) {
  const signalApiConfig = await getSignalApiConfig();
  if (!signalApiConfig.enabled) return false;

  const cacheKey = `symbol:${symbol}`;
  const cached = symbolAvailabilityCache.get(cacheKey);
  if (cached && cached.expiresAt > Date.now()) {
    return cached.value;
  }

  try {
    const bars = await fetchSignalApiMinuteBars(symbol, 1);
    const available = bars.length > 0;
    symbolAvailabilityCache.set(cacheKey, {
      value: available,
      expiresAt: Date.now() + signalApiConfig.symbolCacheTtlMs,
    });
    return available;
  } catch (error) {
    console.warn(`Signal API symbol probe failed for ${symbol}: ${error.message}`);
    symbolAvailabilityCache.set(cacheKey, {
      value: false,
      expiresAt: Date.now() + signalApiConfig.symbolCacheTtlMs,
    });
    return false;
  }
}

async function getSignalApiConfig() {
  if (!signalApiConfigPromise) {
    signalApiConfigPromise = loadSignalApiConfig();
  }
  return signalApiConfigPromise;
}

async function loadSignalApiConfig() {
  const manifestPath = process.env.SIGNAL_API_MANIFEST_PATH || DEFAULT_SIGNAL_API_MANIFEST_PATH;
  const manifestConfig = await readSignalApiManifest(manifestPath);

  const url = process.env.SIGNAL_API_URL || manifestConfig.url || DEFAULT_SIGNAL_API_URL;
  const apiKey = process.env.SIGNAL_API_KEY || manifestConfig.apiKey || '';

  return {
    enabled: Boolean(url && apiKey),
    url,
    apiKey,
    timeoutMs: toPositiveInteger(process.env.SIGNAL_API_TIMEOUT_MS) || DEFAULT_SIGNAL_API_TIMEOUT_MS,
    cacheTtlMs: toPositiveInteger(process.env.SIGNAL_API_CACHE_TTL_MS) || DEFAULT_SIGNAL_API_CACHE_TTL_MS,
    symbolCacheTtlMs: toPositiveInteger(process.env.SIGNAL_API_SYMBOL_CACHE_TTL_MS) || DEFAULT_SIGNAL_API_SYMBOL_CACHE_TTL_MS,
    maxFetchBars: toPositiveInteger(process.env.SIGNAL_API_MAX_FETCH_BARS) || DEFAULT_SIGNAL_API_MAX_FETCH_BARS,
    rangeFetchBars: toPositiveInteger(process.env.SIGNAL_API_RANGE_FETCH_BARS) || DEFAULT_SIGNAL_API_RANGE_FETCH_BARS,
    instrumentCandidates: parseSymbolList(process.env.SIGNAL_API_SYMBOLS),
  };
}

async function readSignalApiManifest(filePath) {
  try {
    const text = await fs.readFile(filePath, 'utf-8');
    const apiKeyMatch = text.match(/^\s*ADMIN_API_KEY:\s*([A-Za-z0-9+/=]+)\s*$/m);
    const hostMatch = text.match(/^\s*-\s*(signal-api\.[^\s]+)\s*$/m);

    return {
      apiKey: apiKeyMatch ? Buffer.from(apiKeyMatch[1], 'base64').toString('utf-8') : '',
      url: hostMatch ? `https://${hostMatch[1]}` : '',
    };
  } catch (error) {
    return { apiKey: '', url: '' };
  }
}

function normalizeLocalBar(bar) {
  const timestamp = bar?.timestamp instanceof Date ? bar.timestamp : new Date(bar?.timestamp);
  if (Number.isNaN(timestamp?.getTime?.())) return null;

  const normalized = {
    timestamp,
    open: Number(bar.open),
    high: Number(bar.high),
    low: Number(bar.low),
    close: Number(bar.close),
    volume: Number(bar.volume || 0),
    source: bar.source || 'mongodb',
  };

  if ([normalized.open, normalized.high, normalized.low, normalized.close].some(Number.isNaN)) {
    return null;
  }

  return normalized;
}

function normalizeSignalApiBar(bar) {
  const timestamp = alignTimestampToTimeframe(
    bar.open_time || bar.openTime || bar.timestamp,
    '1m'
  );

  if (!timestamp) return null;

  const normalized = {
    timestamp,
    open: Number(bar.open),
    high: Number(bar.high),
    low: Number(bar.low),
    close: Number(bar.close),
    volume: Number(bar.volume || 0),
    source: 'signal-api',
  };

  if ([normalized.open, normalized.high, normalized.low, normalized.close].some(Number.isNaN)) {
    return null;
  }

  return normalized;
}

function mergeBars(localBars, remoteBars) {
  const merged = new Map();

  for (const bar of localBars) {
    merged.set(bar.timestamp.getTime(), bar);
  }

  for (const bar of remoteBars) {
    merged.set(bar.timestamp.getTime(), bar);
  }

  return Array.from(merged.values()).sort((left, right) => left.timestamp - right.timestamp);
}

function dedupeBars(bars) {
  return mergeBars([], bars);
}

function filterBarsByRange(bars, from, to) {
  return bars.filter((bar) => {
    const time = bar.timestamp.getTime();
    if (from && time < from.getTime()) return false;
    if (to && time > to.getTime()) return false;
    return true;
  });
}

function applyLimit(bars, limit, hasRange) {
  if (!limit || bars.length <= limit) return bars;
  return hasRange ? bars.slice(0, limit) : bars.slice(bars.length - limit);
}

function getSignalApiFetchLimit({ timeframe, from, to, limit, maxFetchBars }) {
  const timeframeMinutes = getTimeframeMinutes(timeframe);
  const requestedLimit = toPositiveInteger(limit);
  const baseLimit = requestedLimit || maxFetchBars;

  if (from || to) {
    const effectiveTo = to || new Date();
    const effectiveFrom = from || new Date(effectiveTo.getTime() - (baseLimit * timeframeMinutes * 60 * 1000));
    const estimatedMinutes = Math.ceil((effectiveTo.getTime() - effectiveFrom.getTime()) / 60000) + timeframeMinutes + 5;
    return Math.max(1, Math.min(estimatedMinutes, maxFetchBars));
  }

  return Math.max(1, Math.min(baseLimit * timeframeMinutes, maxFetchBars));
}

async function getSignalApiRangeFetchLimit() {
  const signalApiConfig = await getSignalApiConfig();
  return signalApiConfig.rangeFetchBars;
}

async function countOverlappingLocalBars(collection, instrument, remoteBars) {
  let overlapCount = 0;
  const timestamps = remoteBars.map((bar) => bar.timestamp).filter(Boolean);

  for (let index = 0; index < timestamps.length; index += 500) {
    const batch = timestamps.slice(index, index + 500);
    overlapCount += await collection.countDocuments({
      instrument,
      timestamp: { $in: batch },
    });
  }

  return overlapCount;
}

async function readCached(cacheKey, ttlMs, loader) {
  const cached = requestCache.get(cacheKey);
  if (cached && cached.expiresAt > Date.now()) {
    return cached.value;
  }

  const value = await loader();
  requestCache.set(cacheKey, {
    value,
    expiresAt: Date.now() + ttlMs,
  });
  return value;
}

function fetchWithTimeout(url, options, timeoutMs) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

  return fetch(url, {
    ...(options || {}),
    signal: controller.signal,
  }).finally(() => {
    clearTimeout(timeoutId);
  });
}

function parseSymbolList(value) {
  if (!value) return [];
  return Array.from(new Set(
    value
      .split(',')
      .map((symbol) => normalizeInstrumentInput(symbol))
      .filter(Boolean)
  ));
}

function compareInstruments(left, right) {
  return left.symbol.localeCompare(right.symbol);
}

function toPositiveInteger(value) {
  const parsed = Number.parseInt(value, 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
}

function minDate(left, right) {
  if (!left) return right || null;
  if (!right) return left || null;
  return left <= right ? left : right;
}

function maxDate(left, right) {
  if (!left) return right || null;
  if (!right) return left || null;
  return left >= right ? left : right;
}
