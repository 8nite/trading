#!/usr/bin/env node

import fs from 'node:fs';
import path from 'node:path';

const repoRoot = path.resolve(import.meta.dirname, '..');

const instruments = [
  { symbol: 'XAUUSD', file: 'XAUUSD_GMT+0_NO-DST_M1.csv', pointSize: 0.01, digits: 2 },
  { symbol: 'BTCUSD', file: 'Bitcoin_vs_US_Dollar_GMT+0_NO-DST_M1.csv', pointSize: 0.01, digits: 2 },
  { symbol: 'USDINDEX', file: 'US_Dollar_Index_GMT+0_NO-DST_M1.csv', pointSize: 0.001, digits: 3 },
  { symbol: 'WTI', file: 'WTI_GMT+0_NO-DST_M1.csv', pointSize: 0.01, digits: 2 },
  { symbol: 'SPX500', file: 'USA_500_Index_GMT+0_NO-DST_M1.csv', pointSize: 0.01, digits: 2 },
];

const args = new Set(process.argv.slice(2));
const dryRun = args.has('--dry-run');
const limitArg = process.argv.find((arg) => arg.startsWith('--limit='));
const symbolArg = process.argv.find((arg) => arg.startsWith('--symbol='));
const limit = Number(limitArg?.split('=')[1] ?? process.env.BARS_LIMIT ?? 1000);
const onlySymbol = symbolArg?.split('=')[1]?.toUpperCase();

const apiBase = (process.env.SIGNAL_API_BASE ?? 'https://signal-api.nexvision.cc').replace(/\/$/, '');
const apiKey = process.env.SIGNAL_API_KEY ?? process.env.ADMIN_API_KEY ?? '';

if (!Number.isInteger(limit) || limit <= 0) {
  throw new Error(`invalid --limit value: ${limitArg ?? process.env.BARS_LIMIT}`);
}
if (!dryRun && !apiKey) {
  throw new Error('set SIGNAL_API_KEY or ADMIN_API_KEY');
}

function parseCsvBars(filePath, takeLimit) {
  const lines = fs.readFileSync(filePath, 'utf8').trim().split(/\r?\n/);
  const rows = lines.slice(1).filter(Boolean);
  return rows.slice(-takeLimit).map((line) => {
    const [date, time, open, high, low, close, volume] = line.split(',');
    return {
      open_time: `${date.replaceAll('.', '-') }T${time}Z`,
      open: Number(open),
      high: Number(high),
      low: Number(low),
      close: Number(close),
      volume: Number.parseInt(volume ?? '0', 10) || 0,
    };
  });
}

async function apiGet(pathname) {
  const res = await fetch(`${apiBase}${pathname}`, {
    headers: { 'X-API-Key': apiKey },
  });
  if (!res.ok) {
    throw new Error(`GET ${pathname} failed: ${res.status} ${await res.text()}`);
  }
  return res.json();
}

async function apiPost(pathname, body) {
  const res = await fetch(`${apiBase}${pathname}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-API-Key': apiKey,
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    throw new Error(`POST ${pathname} failed: ${res.status} ${await res.text()}`);
  }
  return res.json();
}

async function metadataFor(spec) {
  if (dryRun) return {};
  const current = await apiGet(`/api/v1/bars/history?symbol=${encodeURIComponent(spec.symbol)}&timeframe=M1&limit=1`);
  return current.bars?.[0] ?? {};
}

for (const spec of instruments) {
  if (onlySymbol && spec.symbol !== onlySymbol) continue;

  const csvPath = path.join(repoRoot, spec.file);
  const bars = parseCsvBars(csvPath, limit);
  if (bars.length === 0) {
    throw new Error(`no bars found in ${spec.file}`);
  }

  const meta = await metadataFor(spec);
  const body = {
    strategy_id: 'sr-breakout-v1',
    feed_id: meta.feed_id ?? 'TF Global Markets (Aust) Pty Ltd|ThinkMarkets-Demo',
    collector_id: meta.collector_id ?? `manual-backfill-${spec.symbol}-M1`,
    symbol: spec.symbol,
    timeframe: 'M1',
    point_size: meta.point_size ?? spec.pointSize,
    digits: meta.digits ?? spec.digits,
    bars,
    metadata: {
      backfill: 'true',
      source: 'scripts/backfill-signal-api-bars.mjs',
      source_file: spec.file,
    },
  };

  if (dryRun) {
    console.log(JSON.stringify({
      symbol: spec.symbol,
      file: spec.file,
      bars: bars.length,
      first: bars[0].open_time,
      last: bars.at(-1).open_time,
    }));
    continue;
  }

  const result = await apiPost('/api/v1/bars/ingest', body);
  console.log(JSON.stringify({
    symbol: spec.symbol,
    bars: bars.length,
    first: bars[0].open_time,
    last: bars.at(-1).open_time,
    inserted: result.ingested?.inserted,
    updated: result.ingested?.updated,
    generated_signals: result.signals?.generated_total,
    new_signals: result.signals?.newly_published,
    duplicate_signals: result.signals?.duplicate_skipped,
    skipped_too_old: result.signals?.too_old_skipped,
    skipped_expired: result.signals?.expired_skipped,
  }));
}
