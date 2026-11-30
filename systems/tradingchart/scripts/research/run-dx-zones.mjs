/**
 * DX zone visualizer — inspect detected S&R zones before wider backtests.
 * Use this to validate whether DX is forming meaningful consolidation bands
 * on a specific day or sample window.
 *
 * Usage:
 *   node scripts/research/run-dx-zones.mjs
 *   node scripts/research/run-dx-zones.mjs 2025-04-10
 *   node scripts/research/run-dx-zones.mjs 2025-04-10 2025-04-11
 *   node scripts/research/run-dx-zones.mjs 2025-04-10 --input "Lookback Bars (N)=300"
 */
import { readFileSync } from 'fs';
import { Interpreter } from '../../server/pine/interpreter.js';

const CSV_PATH    = '/home/herbert/signal-algo-trade/US_Dollar_Index_GMT+0_NO-DST_M1.csv';
const DEFAULT_SCRIPT_PATH = '/home/herbert/signal-algo-trade/releases/pine/DXUSD/v2026-03-26-initial/tradingview-script.pine';

function parseInputValue(raw) {
  if (raw === 'true') return true;
  if (raw === 'false') return false;
  if (raw === '') return '';
  const asNumber = Number(raw);
  return Number.isNaN(asNumber) ? raw : asNumber;
}

function parseArgs(args) {
  const inputs = {};
  const positional = [];
  let scriptPath = DEFAULT_SCRIPT_PATH;

  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    if (arg === '--script') {
      const next = args[i + 1];
      if (!next) {
        throw new Error('Expected --script <path>');
      }
      scriptPath = next;
      i += 1;
      continue;
    }
    if (arg === '--input') {
      const pair = args[i + 1];
      if (!pair || !pair.includes('=')) {
        throw new Error('Expected --input "Name=Value"');
      }
      const eq = pair.indexOf('=');
      inputs[pair.slice(0, eq)] = parseInputValue(pair.slice(eq + 1));
      i += 1;
      continue;
    }
    positional.push(arg);
  }

  return { inputs, positional, scriptPath };
}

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
    if (Number.isNaN(ts.valueOf())) continue;
    if (startDate && ts < startDate) continue;
    if (endDate && ts > endDate) continue;
    bars.push({
      timestamp: ts,
      open: parseFloat(open),
      high: parseFloat(high),
      low: parseFloat(low),
      close: parseFloat(close),
      volume: parseInt(vol, 10) || 0,
    });
  }

  return bars;
}

function parseZonesFromLogs(logs) {
  const zones = [];
  for (const entry of logs || []) {
    const match = entry.message?.match(/ZONES extracted=(\d+) \| range=\[([0-9.]+)–([0-9.]+)\] \| bucket_sz=([0-9.]+)/);
    if (!match) continue;
    zones.push({
      extracted: Number(match[1]),
      rangeMin: Number(match[2]),
      rangeMax: Number(match[3]),
      bucketSz: Number(match[4]),
      bar: entry.bar ?? entry.barIndex ?? null,
    });
  }
  return zones;
}

function parseSignalsFromLogs(logs) {
  const signals = [];
  for (const entry of logs || []) {
    const match = entry.message?.match(/BREAKOUT (▲ LONG|▼ SHORT) \| zone=\[([0-9.]+)–([0-9.]+)\] str=(\d+)/);
    if (!match) continue;
    signals.push({
      dir: match[1],
      zlo: Number(match[2]),
      zhi: Number(match[3]),
      str: Number(match[4]),
      bar: entry.bar ?? entry.barIndex ?? null,
    });
  }
  return signals;
}

function showZoneWindow(label, startDate, endDate, inputs = {}, code) {
  const bars = loadCSV(startDate, endDate);
  if (bars.length === 0) {
    console.log(`[${label}] No bars loaded.`);
    return;
  }

  const dateRange = `${bars[0].timestamp.toISOString().slice(0, 10)} → ${bars[bars.length - 1].timestamp.toISOString().slice(0, 10)}`;
  console.log(`\n╔══════════════════════════════════════════════════════════════╗`);
  console.log(`║  ${(label + '  ' + dateRange).padEnd(62)}║`);
  console.log(`║  ${(bars.length + ' bars').padEnd(62)}║`);
  console.log(`╚══════════════════════════════════════════════════════════════╝`);
  if (Object.keys(inputs).length > 0) {
    console.log('Input overrides:', inputs);
  }

  const t0 = Date.now();
  const result = new Interpreter().execute(code, bars, {
    inputs: { 'Enable Debug Logs': true, ...inputs },
  });
  const ms = Date.now() - t0;
  const logs = result.logs || [];
  const zoneSnaps = parseZonesFromLogs(logs).slice(-5);
  const signals = parseSignalsFromLogs(logs);
  const perf = result.performance;
  const firstOpen = bars[0].open;
  const lastClose = bars[bars.length - 1].close;
  const hi = Math.max(...bars.map(bar => bar.high));
  const lo = Math.min(...bars.map(bar => bar.low));

  console.log('\nZone snapshots (last 5 bars):');
  if (zoneSnaps.length === 0) {
    console.log('  none');
  } else {
    for (const zone of zoneSnaps) {
      const rangePct = ((zone.rangeMax - zone.rangeMin) / zone.rangeMin) * 100;
      console.log(
        `  bar=${zone.bar} range=${zone.rangeMin.toFixed(3)}-${zone.rangeMax.toFixed(3)} ` +
        `(${rangePct.toFixed(2)}%) bucket=${zone.bucketSz.toFixed(5)} zones=${zone.extracted}`
      );
    }
  }

  console.log(`\nBreakout signals detected: ${signals.length}`);
  if (signals.length === 0) {
    console.log('  none');
  } else {
    for (const signal of signals) {
      const width = signal.zhi - signal.zlo;
      const widthPct = (width / signal.zlo) * 100;
      console.log(
        `  ${signal.dir} zone=[${signal.zlo.toFixed(3)}-${signal.zhi.toFixed(3)}] ` +
        `width=${width.toFixed(3)} (${widthPct.toFixed(3)}%) strength=${signal.str} bar=${signal.bar}`
      );
    }
  }

  console.log('\nTrade summary:');
  if (perf?.totalTrades > 0) {
    console.log(
      `  trades=${perf.totalTrades} pf=${perf.profitFactor.toFixed(3)} ` +
      `wr=${perf.winRate.toFixed(1)}% net=${perf.netProfit.toFixed(2)} (${ms}ms)`
    );
  } else {
    console.log(`  no trades (${ms}ms)`);
  }

  console.log('\nPrice stats:');
  console.log(`  open=${firstOpen.toFixed(3)} close=${lastClose.toFixed(3)} move=${(lastClose - firstOpen).toFixed(3)}`);
  console.log(`  hi-lo=${(hi - lo).toFixed(3)} (${(((hi - lo) / firstOpen) * 100).toFixed(2)}%)`);
}

const { inputs, positional, scriptPath } = parseArgs(process.argv.slice(2));
const code = readFileSync(scriptPath, 'utf-8');

if (positional.length === 0) {
  showZoneWindow('2025-04-10 volatile', new Date('2025-04-10T00:00:00Z'), new Date('2025-04-10T23:59:59Z'), inputs, code);
  showZoneWindow('2025-06-02 calm', new Date('2025-06-02T00:00:00Z'), new Date('2025-06-02T23:59:59Z'), inputs, code);
  showZoneWindow('2026-01-27 shock', new Date('2026-01-27T00:00:00Z'), new Date('2026-01-27T23:59:59Z'), inputs, code);
} else if (positional.length === 1) {
  showZoneWindow(positional[0], new Date(`${positional[0]}T00:00:00Z`), new Date(`${positional[0]}T23:59:59Z`), inputs, code);
} else if (positional.length === 2) {
  showZoneWindow(`${positional[0]}→${positional[1]}`, new Date(`${positional[0]}T00:00:00Z`), new Date(`${positional[1]}T23:59:59Z`), inputs, code);
} else {
  console.log('Usage:');
  console.log('  node scripts/research/run-dx-zones.mjs');
  console.log('  node scripts/research/run-dx-zones.mjs 2025-04-10');
  console.log('  node scripts/research/run-dx-zones.mjs 2025-04-10 2025-04-11');
  console.log('  node scripts/research/run-dx-zones.mjs 2025-04-10 --script /abs/path/to/script.pine');
  console.log('  node scripts/research/run-dx-zones.mjs 2025-04-10 --input "Lookback Bars (N)=300"');
}
