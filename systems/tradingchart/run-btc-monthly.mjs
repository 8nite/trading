/**
 * BTC month-by-month breakdown — full dataset.
 * Runs the confirmed config on every calendar month to identify profitable regimes.
 *
 * Usage:
 *   node run-btc-monthly.mjs
 */
import { readFileSync } from 'fs';
import { Interpreter } from './server/pine/interpreter.js';

const CSV_PATH    = '/home/herbert/signal-algo-trade/Bitcoin_vs_US_Dollar_GMT+0_NO-DST_M1.csv';
const SCRIPT_PATH = '/home/herbert/signal-algo-trade/releases/pine/BTCUSD/v2026-03-28-initial/tradingview-script.pine';
const code = readFileSync(SCRIPT_PATH, 'utf-8');

// ── Load full CSV once ────────────────────────────────────────────────────────
process.stderr.write('Loading CSV... ');
const allBars = [];
{
  const text  = readFileSync(CSV_PATH, 'utf-8');
  const lines = text.split('\n');
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    const [date, time, open, high, low, close, vol] = line.split(',');
    const iso = date.replace(/\./g, '-') + 'T' + time + 'Z';
    const ts  = new Date(iso);
    if (isNaN(ts)) continue;
    allBars.push({
      timestamp: ts,
      open:   parseFloat(open),
      high:   parseFloat(high),
      low:    parseFloat(low),
      close:  parseFloat(close),
      volume: parseInt(vol) || 0,
    });
  }
}
process.stderr.write(`${allBars.length} bars\n`);

function sliceBars(startDate, endDate) {
  const s = allBars.findIndex(b => b.timestamp >= startDate);
  if (s === -1) return [];
  let e = allBars.findIndex(b => b.timestamp > endDate);
  if (e === -1) e = allBars.length;
  return allBars.slice(s, e);
}

function runMonth(label, startDate, endDate) {
  const bars = sliceBars(startDate, endDate);
  if (bars.length === 0) return null;

  const openPrice  = bars[0].open;
  const closePrice = bars[bars.length - 1].close;
  const pricePct   = ((closePrice - openPrice) / openPrice * 100).toFixed(1);
  const trend      = parseFloat(pricePct) > 3 ? '↑' : parseFloat(pricePct) < -3 ? '↓' : '→';

  process.stderr.write(`  [${label}] ${bars.length} bars... `);
  const t0 = Date.now();
  const result = new Interpreter().execute(code, bars, {
    inputs: { 'Enable Debug Logs': false }
  });
  const ms = Date.now() - t0;
  process.stderr.write(`${ms}ms\n`);

  const p = result.performance;
  if (!p || p.totalTrades === 0) {
    return { label, pricePct, trend, n: 0, pf: null, wr: null, net: null, nL: 0, nS: 0 };
  }

  const longs  = (p.trades || []).filter(t => t.direction === 'long');
  const shorts = (p.trades || []).filter(t => t.direction === 'short');

  return {
    label,
    pricePct,
    trend,
    n:   p.totalTrades,
    pf:  p.profitFactor,
    wr:  p.winRate,
    net: p.netProfit,
    nL:  longs.length,
    nS:  shorts.length,
  };
}

// All calendar months in dataset (Mar 2025 – Mar 2026)
const months = [
  ['Mar-25', '2025-03-01', '2025-04-01'],
  ['Apr-25', '2025-04-01', '2025-05-01'],
  ['May-25', '2025-05-01', '2025-06-01'],
  ['Jun-25', '2025-06-01', '2025-07-01'],
  ['Jul-25', '2025-07-01', '2025-08-01'],
  ['Aug-25', '2025-08-01', '2025-09-01'],
  ['Sep-25', '2025-09-01', '2025-10-01'],
  ['Oct-25', '2025-10-01', '2025-11-01'],
  ['Nov-25', '2025-11-01', '2025-12-01'],
  ['Dec-25', '2025-12-01', '2026-01-01'],
  ['Jan-26', '2026-01-01', '2026-02-01'],
  ['Feb-26', '2026-02-01', '2026-03-01'],
  ['Mar-26', '2026-03-01', '2026-04-01'],
];

process.stderr.write('\nRunning month-by-month backtest...\n');
const results = [];
for (const [label, s, e] of months) {
  const r = runMonth(label, new Date(s + 'T00:00:00Z'), new Date(e + 'T00:00:00Z'));
  results.push(r);
}

// ── Print results ─────────────────────────────────────────────────────────────
const fmt = (v, d=2) => v == null ? '   –  ' : Number(v).toFixed(d).padStart(6);
const fmtN = (v) => v == null || v === 0 ? '  –' : String(v).padStart(3);

console.log('\n=== BTCUSD — Month-by-Month Breakdown (Long-only, LB=100, MB=0.15%, TP=0.50%) ===\n');
console.log('Month   BTC%    N    PF     WR%   Net($)  Direction');
console.log('─────────────────────────────────────────────────────────');

let totalN = 0, totalNet = 0;
for (const r of results) {
  if (!r) continue;
  const pfStr  = r.pf == null ? '    –  ' : (r.pf === Infinity ? '   ∞   ' : r.pf.toFixed(3).padStart(7));
  const wrStr  = r.wr == null ? '    – ' : r.wr.toFixed(1).padStart(5) + '%';
  const netStr = r.net == null ? '       –' : (r.net >= 0 ? '+' : '') + r.net.toFixed(0).padStart(7);
  const nStr   = String(r.n).padStart(4);
  const dir    = r.nS > 0 ? `L${r.nL}/S${r.nS}` : `L${r.nL}`;

  const flag = r.pf != null && r.pf > 1.0 ? ' ✓' : r.n === 0 ? '  ' : '';
  console.log(`${r.label}  ${r.trend}${r.pricePct.padStart(5)}%  ${nStr}  ${pfStr}  ${wrStr}  ${netStr}  ${dir}${flag}`);
  totalN   += r.n;
  totalNet += r.net ?? 0;
}

console.log('─────────────────────────────────────────────────────────');
console.log(`TOTAL          ${String(totalN).padStart(4)}                  ${(totalNet >= 0 ? '+' : '') + totalNet.toFixed(0).padStart(7)}`);
console.log('');
console.log('✓ = PF > 1.0 (profitable month)');
console.log('↑ = BTC up >3%  ↓ = down >3%  → = flat (±3%)');
