/**
 * Momentum regime filter sweep — BTCUSD.
 * Tests the close[N] momentum filter against key BTC months to check if it
 * reduces over-trading in downtrend months without killing the good months.
 *
 * Usage:
 *   node run-btc-momentum-test.mjs
 */
import { readFileSync } from 'fs';
import { Interpreter } from './server/pine/interpreter.js';

const CSV_PATH    = '/home/herbert/signal-algo-trade/Bitcoin_vs_US_Dollar_GMT+0_NO-DST_M1.csv';
const SCRIPT_PATH = '/home/herbert/signal-algo-trade/releases/pine/BTCUSD/v2026-03-28-momentum-regime/tradingview-script.pine';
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
    bars.push({
      timestamp: ts,
      open:   parseFloat(open),
      high:   parseFloat(high),
      low:    parseFloat(low),
      close:  parseFloat(close),
      volume: parseInt(vol) || 0,
    });
  }
  return bars;
}

// Load bars for a window but always prepend warmup bars (for close[N] to work)
function loadCSVWithWarmup(startDate, endDate, warmupBars = 11000) {
  const text  = readFileSync(CSV_PATH, 'utf-8');
  const lines = text.split('\n');
  const allBars = [];
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    const [date, time, open, high, low, close, vol] = line.split(',');
    const iso = date.replace(/\./g, '-') + 'T' + time + 'Z';
    const ts  = new Date(iso);
    if (isNaN(ts)) continue;
    if (endDate && ts > endDate) break;
    allBars.push({
      timestamp: ts,
      open:   parseFloat(open),
      high:   parseFloat(high),
      low:    parseFloat(low),
      close:  parseFloat(close),
      volume: parseInt(vol) || 0,
    });
  }
  // Find the first bar >= startDate
  const startIdx = allBars.findIndex(b => b.timestamp >= startDate);
  if (startIdx === -1) return [];
  // Include warmup bars before startDate so close[10080] has history
  const fromIdx = Math.max(0, startIdx - warmupBars);
  return allBars.slice(fromIdx);
}

function runWindow(label, startDate, endDate, inputs = {}) {
  // Load with 11000-bar warmup so close[10080] is populated
  const bars = loadCSVWithWarmup(startDate, endDate, 11000);
  if (bars.length === 0) return { pf: null, n: 0 };

  const interp = new Interpreter();
  const result = interp.execute(code, bars, {
    inputs: { 'Enable Debug Logs': false, ...inputs }
  });
  const p = result.performance;
  if (!p || p.totalTrades === 0) return { pf: 0, n: 0 };
  return { pf: p.profitFactor, n: p.totalTrades };
}

function fmt(r) {
  if (!r || r.n === 0) return '  –/0   '.padEnd(12);
  const pf = r.pf === Infinity ? '∞' : r.pf.toFixed(2);
  return `${pf}/${r.n}`.padEnd(12);
}

// Key test windows (label, start, end, market context)
const WINDOWS = [
  { label: 'Feb26 (-15%)', start: new Date('2026-02-01T00:00:00Z'), end: new Date('2026-03-01T00:00:00Z') },
  { label: 'Mar25 (flat)', start: new Date('2025-03-01T00:00:00Z'), end: new Date('2025-04-01T00:00:00Z') },
  { label: 'Dec25 (-2%)',  start: new Date('2025-12-01T00:00:00Z'), end: new Date('2026-01-01T00:00:00Z') },
  { label: 'Nov25 (bull)', start: new Date('2025-11-01T00:00:00Z'), end: new Date('2025-12-01T00:00:00Z') },
  { label: 'Apr25 (+14%)', start: new Date('2025-04-01T00:00:00Z'), end: new Date('2025-05-01T00:00:00Z') },
  { label: 'Mar26 (+3%)',  start: new Date('2026-03-01T00:00:00Z'), end: new Date('2026-04-01T00:00:00Z') },
];

const BASE = {
  'Trade Longs': true,
  'Trade Shorts': false,
  'Lookback Bars (N)': 100,
  'Min Breakout Distance (%)': 0.15,
  'Min TP Distance (%)': 0.50,
};

const CONFIGS = [
  { label: 'No filter (baseline)',            inputs: { ...BASE, 'Momentum Regime Filter': false } },
  { label: 'Mom LB=10080 thr=2%',             inputs: { ...BASE, 'Momentum Regime Filter': true,  'Momentum Lookback (bars)': 10080, 'Momentum Threshold (%)': 2.0  } },
  { label: 'Mom LB=10080 thr=1%',             inputs: { ...BASE, 'Momentum Regime Filter': true,  'Momentum Lookback (bars)': 10080, 'Momentum Threshold (%)': 1.0  } },
  { label: 'Mom LB=10080 thr=4%',             inputs: { ...BASE, 'Momentum Regime Filter': true,  'Momentum Lookback (bars)': 10080, 'Momentum Threshold (%)': 4.0  } },
  { label: 'Mom LB=4320  thr=2%',             inputs: { ...BASE, 'Momentum Regime Filter': true,  'Momentum Lookback (bars)': 4320,  'Momentum Threshold (%)': 2.0  } },
  { label: 'Mom LB=1440  thr=2%',             inputs: { ...BASE, 'Momentum Regime Filter': true,  'Momentum Lookback (bars)': 1440,  'Momentum Threshold (%)': 2.0  } },
];

console.log('=== BTC Momentum Regime Filter sweep ===');
console.log('Script:', SCRIPT_PATH);
console.log('');
console.log('Format: PF/N (profit factor / trade count)');
console.log('');

const colW = 14;
const hdr = 'Config'.padEnd(32) + WINDOWS.map(w => w.label.padEnd(colW)).join('');
console.log(hdr);
console.log('─'.repeat(hdr.length));

for (const cfg of CONFIGS) {
  let row = cfg.label.padEnd(32);
  for (const w of WINDOWS) {
    const r = runWindow(w.label, w.start, w.end, cfg.inputs);
    const pf = r.n === 0 ? '–' : (r.pf === Infinity ? '∞' : r.pf.toFixed(2));
    row += `${pf}/${r.n}`.padEnd(colW);
  }
  console.log(row);
}

console.log('');
console.log('Goal: Reduce Feb26 trade count (73 baseline) without killing Nov25 (17 baseline).');
console.log('Best config = lowest Feb26 N + Nov25 N still >= 10.');
