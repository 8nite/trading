import { Readable } from 'stream';
import { basename, extname } from 'path';
import { parse } from 'csv-parse';
import { getDB } from '../db.js';

const POPULAR_SYMBOL_ALIASES = new Map([
  ['bitcoin', 'BTC'],
  ['btc', 'BTC'],
  ['ethereum', 'ETH'],
  ['eth', 'ETH'],
  ['litecoin', 'LTC'],
  ['ltc', 'LTC'],
  ['ripple', 'XRP'],
  ['xrp', 'XRP'],
  ['dogecoin', 'DOGE'],
  ['doge', 'DOGE'],
  ['solana', 'SOL'],
  ['sol', 'SOL'],
  ['cardano', 'ADA'],
  ['ada', 'ADA'],
  ['gold', 'XAU'],
  ['xau', 'XAU'],
  ['silver', 'XAG'],
  ['xag', 'XAG'],
  ['us dollar', 'USD'],
  ['usd', 'USD'],
  ['dollar', 'USD'],
  ['euro', 'EUR'],
  ['eur', 'EUR'],
  ['british pound', 'GBP'],
  ['pound sterling', 'GBP'],
  ['gbp', 'GBP'],
  ['japanese yen', 'JPY'],
  ['yen', 'JPY'],
  ['jpy', 'JPY'],
  ['australian dollar', 'AUD'],
  ['aud', 'AUD'],
  ['new zealand dollar', 'NZD'],
  ['nzd', 'NZD'],
  ['canadian dollar', 'CAD'],
  ['cad', 'CAD'],
  ['swiss franc', 'CHF'],
  ['chf', 'CHF'],
]);

const FILENAME_TIMEFRAME_MAP = {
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

export function parseTimestamp(value) {
  if (!value) return null;

  const num = Number(value);
  if (!Number.isNaN(num)) {
    if (num < 2e10) return new Date(num * 1000);
    return new Date(num);
  }

  let normalized = value.replace(/^(\d{4})\.(\d{2})\.(\d{2})/, '$1-$2-$3');

  if (/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?$/.test(normalized)) {
    normalized = normalized.replace(' ', 'T') + 'Z';
  } else if (/^\d{4}-\d{2}-\d{2}$/.test(normalized)) {
    normalized += 'T00:00:00Z';
  }

  const date = new Date(normalized);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function normalizeInstrumentInput(value) {
  if (!value) return null;
  const symbol = value.toUpperCase().replace(/[^A-Z0-9]/g, '');
  return symbol || null;
}

export function inferImportMetadataFromFilename(filename) {
  if (!filename) return { symbol: null, timeframe: null, timeframeToken: null, sourceName: null };

  const stem = basename(filename, extname(filename));
  const timeframeMatch = stem.match(/_(MN\d+|[MHDW]\d+)$/i);
  const timeframeToken = timeframeMatch?.[1]?.toUpperCase() || null;
  const timeframe = timeframeToken ? FILENAME_TIMEFRAME_MAP[timeframeToken] || null : null;

  let instrumentPart = timeframeMatch ? stem.slice(0, -(`_${timeframeToken}`).length) : stem;
  instrumentPart = instrumentPart
    .replace(/_GMT[+-]\d+.*$/i, '')
    .replace(/_UTC[+-]?\d+.*$/i, '')
    .replace(/_(NO-?DST|DST).*$/i, '');

  const symbol = inferPopularSymbol(instrumentPart);
  const sourceName = prettifyInstrumentName(instrumentPart);

  return { symbol, timeframe, timeframeToken, sourceName };
}

export async function importCsvBuffer({
  buffer,
  instrument,
  filename,
  db = getDB(),
}) {
  if (!buffer?.length) {
    throw new Error('CSV file is empty');
  }

  const inferred = inferImportMetadataFromFilename(filename);
  const symbol = normalizeInstrumentInput(instrument) || inferred.symbol;
  if (!symbol) {
    throw new Error('Instrument/symbol is required');
  }

  if (inferred.timeframe && inferred.timeframe !== '1m') {
    throw new Error(`Only M1 source files are supported for import. Received ${inferred.timeframeToken}.`);
  }

  const content = buffer.toString('utf-8');
  const parsed = await parseCsvRows(content);
  const records = buildOhlcRecords(parsed, symbol);

  if (records.length === 0) {
    throw new Error('No valid OHLC records found in CSV');
  }

  await upsertInstrument(db, {
    symbol,
    name: inferred.sourceName || symbol,
  });

  const { inserted, updated } = await bulkUpsertOhlc(db, records);

  return {
    success: true,
    instrument: symbol,
    symbol,
    totalRecords: records.length,
    inserted,
    updated,
    sourceFilename: filename || null,
    sourceTimeframe: inferred.timeframe || '1m',
    dateRange: {
      from: records[0]?.timestamp,
      to: records[records.length - 1]?.timestamp,
    },
  };
}

async function parseCsvRows(content) {
  return new Promise((resolve, reject) => {
    const rows = [];
    Readable.from(content)
      .pipe(parse({
        columns: true,
        skip_empty_lines: true,
        trim: true,
        relax_column_count: true,
      }))
      .on('data', (row) => rows.push(row))
      .on('end', () => resolve(rows))
      .on('error', reject);
  });
}

function buildOhlcRecords(rows, symbol) {
  const records = [];

  for (const row of rows) {
    let rawTimestamp =
      row.timestamp || row.Timestamp ||
      row.datetime || row.DateTime;

    if (!rawTimestamp) {
      const datePart = row.date || row.Date;
      const timePart = row.time || row.Time;
      if (datePart && timePart) {
        rawTimestamp = `${datePart} ${timePart}`;
      } else {
        rawTimestamp = datePart || timePart;
      }
    }

    const timestamp = parseTimestamp(rawTimestamp);
    if (!timestamp) continue;

    const doc = {
      instrument: symbol,
      timestamp,
      open: parseFloat(row.open || row.Open || row.o || row.O || 0),
      high: parseFloat(row.high || row.High || row.h || row.H || 0),
      low: parseFloat(row.low || row.Low || row.l || row.L || 0),
      close: parseFloat(row.close || row.Close || row.c || row.C || 0),
      volume: parseFloat(row.volume || row.Volume || row.v || row.V || row['Tick volume'] || row['tick volume'] || 0),
    };

    if ([doc.open, doc.high, doc.low, doc.close].some((value) => Number.isNaN(value))) {
      continue;
    }

    records.push(doc);
  }

  records.sort((a, b) => a.timestamp - b.timestamp);
  return records;
}

async function upsertInstrument(db, { symbol, name }) {
  await db.collection('instruments').updateOne(
    { symbol },
    {
      $set: { symbol, name, updatedAt: new Date() },
      $setOnInsert: { createdAt: new Date() },
    },
    { upsert: true }
  );
}

async function bulkUpsertOhlc(db, records) {
  const bulkOps = records.map((record) => ({
    updateOne: {
      filter: { instrument: record.instrument, timestamp: record.timestamp },
      update: { $set: record },
      upsert: true,
    },
  }));

  let inserted = 0;
  let updated = 0;

  for (let index = 0; index < bulkOps.length; index += 1000) {
    const batch = bulkOps.slice(index, index + 1000);
    const result = await db.collection('ohlc_data').bulkWrite(batch, { ordered: false });
    inserted += result.upsertedCount || 0;
    updated += result.modifiedCount || 0;
  }

  return { inserted, updated };
}

function inferPopularSymbol(instrumentPart) {
  if (!instrumentPart) return null;

  const vsMatch = instrumentPart.match(/(.+?)[_-]vs[_-](.+)/i);
  if (vsMatch) {
    const base = normalizeSymbolFragment(vsMatch[1]);
    const quote = normalizeSymbolFragment(vsMatch[2]);
    if (base && quote) return `${base}${quote}`;
  }

  const phraseMatch = normalizeSymbolFragment(instrumentPart);
  if (phraseMatch) return phraseMatch;

  return normalizeInstrumentInput(instrumentPart);
}

function normalizeSymbolFragment(value) {
  const phrase = value
    .replace(/[_-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();

  if (!phrase) return null;
  if (POPULAR_SYMBOL_ALIASES.has(phrase)) return POPULAR_SYMBOL_ALIASES.get(phrase);

  const compact = phrase.replace(/[^a-z0-9]/g, '');
  if (POPULAR_SYMBOL_ALIASES.has(compact)) return POPULAR_SYMBOL_ALIASES.get(compact);
  if (/^[a-z0-9]{2,12}$/.test(compact)) return compact.toUpperCase();

  return null;
}

function prettifyInstrumentName(value) {
  if (!value) return null;
  return value
    .replace(/[_-]+/g, ' ')
    .replace(/\bvs\b/gi, '/')
    .replace(/\s+/g, ' ')
    .trim();
}
