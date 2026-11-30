/**
 * Parameter sweep — find what's starving XAUUSD (and by how much each knob lifts N/PF).
 * Runs the live pine with input overrides over a fixed window, prints a table.
 *
 * Usage: node scripts/backtest-sweep.mjs <SYMBOL> <START> <END>
 */
import { readFileSync } from 'fs';
import { Interpreter } from '/home/herbert/tradingchart/server/pine/interpreter.js';

const [, , SYMBOL, START, END] = process.argv;
const CFG = {
  XAUUSD: {
    csv: '/home/herbert/signal-algo-trade/XAUUSD_GMT+0_NO-DST_M1.csv',
    script: '/home/herbert/signal-algo-trade/signal-api/strategy/XAUUSD_v2026-05-22-recalibrated.pine',
  },
  BTCUSD: {
    csv: '/home/herbert/signal-algo-trade/Bitcoin_vs_US_Dollar_GMT+0_NO-DST_M1.csv',
    script: '/home/herbert/signal-algo-trade/signal-api/strategy/BTCUSD_v2026-05-28-h1.pine',
  },
};
const cfg = CFG[SYMBOL];

process.stderr.write(`Loading CSV ${cfg.csv}... `);
const allBars = [];
{
  const text = readFileSync(cfg.csv, 'utf-8');
  const lines = text.split('\n');
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    const [date, time, open, high, low, close, vol] = line.split(',');
    const iso = date.replace(/\./g, '-') + 'T' + time + 'Z';
    const ts = new Date(iso);
    if (isNaN(ts)) continue;
    allBars.push({ timestamp: ts, open: +open, high: +high, low: +low, close: +close, volume: parseInt(vol) || 0 });
  }
}
process.stderr.write(`${allBars.length} bars\n`);

function sliceBars(s, e) {
  const si = allBars.findIndex(b => b.timestamp >= s);
  if (si === -1) return [];
  let ei = allBars.findIndex(b => b.timestamp > e);
  if (ei === -1) ei = allBars.length;
  return allBars.slice(si, ei);
}

const code = readFileSync(cfg.script, 'utf-8');
const bars = sliceBars(new Date(START + 'T00:00:00Z'), new Date(END + 'T00:00:00Z'));
process.stderr.write(`Window: ${bars.length} bars\n`);

function runWith(inputs, label) {
  const t0 = Date.now();
  const result = new Interpreter().execute(code, bars, { inputs: { 'Enable Debug Logs': false, ...inputs } });
  const ms = Date.now() - t0;
  const p = result.performance;
  const trades = p?.trades || [];
  let wins = 0, gw = 0, gl = 0, net = 0;
  for (const t of trades) {
    const pnl = typeof t.pnl === 'number' ? t.pnl : (t.netProfit ?? t.profit ?? 0);
    net += pnl;
    if (pnl >= 0) { wins++; gw += pnl; } else { gl += -pnl; }
  }
  const wr = trades.length ? (wins / trades.length) * 100 : null;
  const pf = trades.length ? (gl === 0 ? Infinity : gw / gl) : null;
  return { label, ms, n: trades.length, wins, wr, pf, net };
}

function fmt(v, d = 2) {
  if (v == null) return '–';
  if (v === Infinity) return '∞';
  return Number(v).toFixed(d);
}

console.log(`\n=== ${SYMBOL} Parameter Sweep — window ${START}→${END} (${bars.length} bars) ===\n`);

const sweeps = [
  { label: 'baseline (live)',            inputs: {} },
  { label: 'active_pct=60',              inputs: { 'Zone Active Threshold (%)': 60 } },
  { label: 'active_pct=70',              inputs: { 'Zone Active Threshold (%)': 70 } },
  { label: 'min_signal=5',               inputs: { 'Min Zone Strength to Signal': 5 } },
  { label: 'min_signal=5 + active=60',   inputs: { 'Min Zone Strength to Signal': 5, 'Zone Active Threshold (%)': 60 } },
  { label: 'min_break=0.05',             inputs: { 'Min Breakout Distance (%)': 0.05 } },
  { label: 'min_break=0.0 (off)',        inputs: { 'Min Breakout Distance (%)': 0.0 } },
  { label: 'min_tp=0.10',                inputs: { 'Min TP Distance (%)': 0.10 } },
  { label: 'min_tp=0.30',                inputs: { 'Min TP Distance (%)': 0.30 } },
  { label: 'min_tp=0.50',                inputs: { 'Min TP Distance (%)': 0.50 } },
  { label: 'lookback=100',               inputs: { 'Lookback Bars (N)': 100 } },
  { label: 'lookback=300',               inputs: { 'Lookback Bars (N)': 300 } },
  { label: 'buckets=100',                inputs: { 'Price Buckets': 100 } },
  { label: 'buckets=200',                inputs: { 'Price Buckets': 200 } },
  { label: 'confirm_bars=1',             inputs: { 'Confirmation Bars': 1 } },
  { label: 'confirm_bars=0',             inputs: { 'Confirmation Bars': 0 } },
  { label: 'FB exit OFF',                inputs: { 'Enable False Breakout Exit': false } },
];

console.log('| Config                          | ms     | N  | WR%   | PF    | Net      |');
console.log('|--------------------------------|--------|-----|-------|-------|----------|');
for (const sw of sweeps) {
  const r = runWith(sw.inputs, sw.label);
  console.log(`| ${sw.label.padEnd(30)} | ${String(r.ms).padStart(6)} | ${String(r.n).padStart(3)} | ${(r.wr == null ? '–' : fmt(r.wr, 1)).padStart(5)} | ${(r.n === 0 ? '–' : fmt(r.pf, 2)).padStart(5)} | ${(r.n === 0 ? '–' : (r.net >= 0 ? '+' : '') + fmt(r.net, 1)).padStart(8)} |`);
}
