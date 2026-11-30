/**
 * BTC zone visualizer — shows detected S&R zones on a sample period.
 * Use this BEFORE running a full backtest to calibrate zone detection parameters.
 * Run with different LB / bucket settings until zones look like real S&R levels.
 *
 * Usage:
 *   node scripts/research/run-btc-zones.mjs                   # Apr 7-8 2025 (volatile)
 *   node scripts/research/run-btc-zones.mjs 2025-04-09        # one specific day
 *   node scripts/research/run-btc-zones.mjs 2025-04-07 2025-04-09   # custom range
 */
import { readFileSync } from 'fs';
import { Interpreter } from '../../server/pine/interpreter.js';

const CSV_PATH    = '/home/herbert/signal-algo-trade/Bitcoin_vs_US_Dollar_GMT+0_NO-DST_M1.csv';
const SCRIPT_PATH = '/home/herbert/signal-algo-trade/releases/pine/BTCUSD/v2026-03-28-initial/tradingview-script.pine';
const code = readFileSync(SCRIPT_PATH, 'utf-8');

function loadCSV(startDate, endDate) {
  const text  = readFileSync(CSV_PATH, 'utf-8');
  const lines = text.split('\n');
  const bars  = [];
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    const [date, time, open, high, low, close, vol] = line.split(',');
    const iso = date.replace(/\./g, '-') + 'T' + time + 'Z';
    const ts  = new Date(iso);
    if (isNaN(ts)) continue;
    if (startDate && ts < startDate) continue;
    if (endDate   && ts > endDate)   continue;
    bars.push({ timestamp: ts, open: parseFloat(open), high: parseFloat(high),
                low: parseFloat(low), close: parseFloat(close), volume: parseInt(vol) || 0 });
  }
  return bars;
}

// Extract zone lines from debug log output
function parseZonesFromLogs(logs) {
  const zones = [];
  for (const entry of logs || []) {
    const m = entry.message?.match(/ZONES extracted=(\d+) \| range=\[([0-9.]+)–([0-9.]+)\] \| bucket_sz=([0-9.]+)/);
    if (m) {
      zones.push({ extracted: +m[1], rangeMin: +m[2], rangeMax: +m[3], bucketSz: +m[4], bar: entry.bar });
    }
  }
  return zones;
}

function parseSignalsFromLogs(logs) {
  const signals = [];
  for (const entry of logs || []) {
    const m = entry.message?.match(/BREAKOUT (▲ LONG|▼ SHORT) \| zone=\[([0-9.]+)–([0-9.]+)\] str=(\d+)/);
    if (m) signals.push({ dir: m[1], zlo: +m[2], zhi: +m[3], str: +m[4], bar: entry.bar });
  }
  return signals;
}

function runAndShowZones(label, startDate, endDate, overrides = {}) {
  const bars = loadCSV(startDate, endDate);
  if (bars.length === 0) { console.log(`[${label}] No bars`); return; }
  const dateRange = `${bars[0].timestamp.toISOString().slice(0,10)} → ${bars[bars.length-1].timestamp.toISOString().slice(0,10)}`;

  console.log(`\n╔══════════════════════════════════════════════════════════════╗`);
  console.log(`║  ${(label + '  ' + dateRange).padEnd(62)}║`);
  console.log(`║  ${(bars.length + ' bars').padEnd(62)}║`);
  console.log(`╚══════════════════════════════════════════════════════════════╝\n`);

  // Run with debug ON to capture zone and signal info
  const t0 = Date.now();
  const result = new Interpreter().execute(code, bars, {
    inputs: { 'Enable Debug Logs': true, ...overrides }
  });
  const ms = Date.now() - t0;

  const logs    = result.logs || [];
  const perf    = result.performance;
  const n       = perf?.totalTrades || 0;

  // Show last few zone extraction snapshots (at end of period)
  const zoneSnaps = parseZonesFromLogs(logs).slice(-5);
  console.log(`Zone snapshots (last 5 bars):`);
  for (const z of zoneSnaps) {
    const pct = ((z.rangeMax - z.rangeMin) / z.rangeMin * 100).toFixed(2);
    console.log(`  bar=${z.bar}  range=$${z.rangeMin.toFixed(0)}–$${z.rangeMax.toFixed(0)} (${pct}%)  bucket=$${z.bucketSz.toFixed(1)}  zones=${z.extracted}`);
  }

  // Show all breakout signals detected
  const signals = parseSignalsFromLogs(logs);
  console.log(`\nBreakout signals detected: ${signals.length}`);
  for (const s of signals) {
    const width = (s.zhi - s.zlo).toFixed(0);
    const widthPct = ((s.zhi - s.zlo) / s.zlo * 100).toFixed(3);
    console.log(`  ${s.dir}  zone=[$${s.zlo.toFixed(0)}–$${s.zhi.toFixed(0)}]  width=$${width} (${widthPct}%)  strength=${s.str}bars  bar=${s.bar}`);
  }

  // Trade summary
  console.log(`\nTrades executed: ${n}`);
  if (n > 0) {
    const pf = perf.profitFactor.toFixed(3);
    const wr = perf.winRate.toFixed(1);
    const net = perf.netProfit.toFixed(2);
    console.log(`  PF=${pf}  WR=${wr}%  Net=$${net}  (${ms}ms)`);
  } else {
    console.log(`  (no trades — PF undefined)  ${ms}ms`);
  }

  // Price stats for the period
  const priceRange = bars[bars.length-1].close - bars[0].open;
  const hiLo = Math.max(...bars.map(b=>b.high)) - Math.min(...bars.map(b=>b.low));
  console.log(`\nPrice stats: open=$${bars[0].open.toFixed(0)} close=$${bars[bars.length-1].close.toFixed(0)}`);
  console.log(`  Total move: ${priceRange > 0 ? '+' : ''}$${priceRange.toFixed(0)}`);
  console.log(`  Period hi-lo range: $${hiLo.toFixed(0)} (${(hiLo/bars[0].open*100).toFixed(2)}%)`);
}

// ── CLI ───────────────────────────────────────────────────────────────────────
const args = process.argv.slice(2);

if (args.length === 0) {
  // Default: two sample days — one volatile, one calmer
  runAndShowZones('Apr-07 (volatile)',  new Date('2025-04-07T00:00:00Z'), new Date('2025-04-08T00:00:00Z'));
  runAndShowZones('Apr-14 (calm)',      new Date('2025-04-14T00:00:00Z'), new Date('2025-04-15T00:00:00Z'));
  runAndShowZones('Apr-09 (12% move)',  new Date('2025-04-09T00:00:00Z'), new Date('2025-04-10T00:00:00Z'));
} else if (args.length === 1) {
  runAndShowZones(args[0], new Date(args[0]+'T00:00:00Z'), new Date(args[0]+'T23:59:59Z'));
} else if (args.length === 2) {
  runAndShowZones(`${args[0]}→${args[1]}`, new Date(args[0]+'T00:00:00Z'), new Date(args[1]+'T23:59:59Z'));
} else {
  console.log('Usage: node scripts/research/run-btc-zones.mjs [date] [end-date]');
}
