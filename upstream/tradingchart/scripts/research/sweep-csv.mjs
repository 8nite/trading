/**
 * Parameter sweep against CSV data.
 * Splits by quarter to detect seasonal edge and finds best configs.
 *
 * Usage:
 *   node scripts/research/sweep-csv.mjs                  # quarterly breakdown + full sweep
 *   node scripts/research/sweep-csv.mjs --last 30000     # last N bars only
 */
import { readFileSync } from 'fs';
import { Interpreter } from '../../server/pine/interpreter.js';

const CSV_PATH = '/home/herbert/signal-algo-trade/XAUUSD_GMT+0_NO-DST_M1.csv';
const SCRIPT_PATH = '/home/herbert/signal-algo-trade/tradingview-script.pine';
const code = readFileSync(SCRIPT_PATH, 'utf-8');

// ── CSV loader ─────────────────────────────────────────────────────────────
function loadCSV(startDate, endDate) {
  const text = readFileSync(CSV_PATH, 'utf-8');
  const lines = text.split('\n');
  const bars = [];
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    const parts = line.split(',');
    const iso = parts[0].replace(/\./g, '-') + 'T' + parts[1] + 'Z';
    const ts = new Date(iso);
    if (isNaN(ts)) continue;
    if (startDate && ts < startDate) continue;
    if (endDate   && ts > endDate)   continue;
    bars.push({
      timestamp: ts,
      open:   parseFloat(parts[2]),
      high:   parseFloat(parts[3]),
      low:    parseFloat(parts[4]),
      close:  parseFloat(parts[5]),
      volume: parseInt(parts[6]) || 0,
    });
  }
  return bars;
}

function run(bars, inputs) {
  const interp = new Interpreter();
  const t0 = Date.now();
  const r = interp.execute(code, bars, { inputs });
  const p = r.performance;
  const ms = Date.now() - t0;
  if (!p || p.totalTrades === 0) return { pf: 0, wr: 0, trades: 0, net: 0, lPF: 0, sPF: 0, ms };
  const longs  = (p.trades||[]).filter(t=>t.direction==='long');
  const shorts = (p.trades||[]).filter(t=>t.direction==='short');
  const lPF = (() => { const w=longs.filter(t=>t.pnl>0).reduce((s,t)=>s+t.pnl,0); const l=Math.abs(longs.filter(t=>t.pnl<=0).reduce((s,t)=>s+t.pnl,0)); return l>0?w/l:0; })();
  const sPF = (() => { const w=shorts.filter(t=>t.pnl>0).reduce((s,t)=>s+t.pnl,0); const l=Math.abs(shorts.filter(t=>t.pnl<=0).reduce((s,t)=>s+t.pnl,0)); return l>0?w/l:0; })();
  return { pf: p.profitFactor, wr: p.winRate, trades: p.totalTrades, net: p.netProfit, lPF, sPF, ms };
}

function pct(n) { return n.toFixed(1) + '%'; }
function f3(n)  { return n.toFixed(3); }

// ── Base inputs ─────────────────────────────────────────────────────────────
const base = {
  'Enable Debug Logs':          false,
  'Trading Session (ET)':       '',
  'Enable False Breakout Exit': false,
};

// ── CLI ─────────────────────────────────────────────────────────────────────
const args = process.argv.slice(2);
const lastIdx = args.indexOf('--last');
const lastN = lastIdx !== -1 ? parseInt(args[lastIdx + 1]) || 30000 : 0;

// ── Load data ───────────────────────────────────────────────────────────────
let allBars;
if (lastN > 0) {
  allBars = loadCSV();
  allBars = allBars.slice(allBars.length - lastN);
  console.log(`Mode: last ${lastN} bars (${allBars[0].timestamp.toISOString().slice(0,10)} – ${allBars[allBars.length-1].timestamp.toISOString().slice(0,10)})`);
} else {
  allBars = loadCSV();
  console.log(`Mode: full dataset (${allBars[0].timestamp.toISOString().slice(0,10)} – ${allBars[allBars.length-1].timestamp.toISOString().slice(0,10)}), ${allBars.length} bars`);
}

// ── Phase 1: quarterly breakdown with best known config ─────────────────────
const quarters = [
  { label: 'Q2-2025  Apr–Jun', start: '2025-04-01', end: '2025-06-30' },
  { label: 'Q3-2025  Jul–Sep', start: '2025-07-01', end: '2025-09-30' },
  { label: 'Q4-2025  Oct–Dec', start: '2025-10-01', end: '2025-12-31' },
  { label: 'Q1-2026  Jan–Mar', start: '2026-01-01', end: '2026-03-31' },
  { label: 'FULL YEAR',        start: null,          end: null         },
];

const bestInputs = { ...base, 'Min TP Distance (%)': 0.30 };

console.log('\n── Quarterly breakdown (MinTP=0.30%, noFB) ──────────────────────────────');
console.log('Period           | Bars   | PF    | WR%   | L-PF  | S-PF  | Net    | ms');
console.log('─'.repeat(80));

for (const q of quarters) {
  const bars = lastN > 0 ? allBars
    : loadCSV(q.start ? new Date(q.start + 'T00:00:00Z') : null,
              q.end   ? new Date(q.end   + 'T23:59:59Z') : null);
  if (bars.length < 200) { console.log(`${q.label.padEnd(17)}| (no data)`); continue; }
  const r = run(bars, bestInputs);
  console.log(`${q.label.padEnd(17)}| ${String(bars.length).padStart(6)} | ${f3(r.pf)} | ${pct(r.wr).padStart(5)} | ${f3(r.lPF)} | ${f3(r.sPF)} | ${r.net.toFixed(0).padStart(6)} | ${r.ms}`);
}

// ── Phase 2: param sweep on full / last-N data ──────────────────────────────
const sweepConfigs = [
  { label: 'Default (MinTP=0.05%)',          inputs: {} },
  { label: 'MinTP=0.10%',                    inputs: { 'Min TP Distance (%)': 0.10 } },
  { label: 'MinTP=0.15%',                    inputs: { 'Min TP Distance (%)': 0.15 } },
  { label: 'MinTP=0.20%',                    inputs: { 'Min TP Distance (%)': 0.20 } },
  { label: 'MinTP=0.25%',                    inputs: { 'Min TP Distance (%)': 0.25 } },
  { label: 'MinTP=0.30%',                    inputs: { 'Min TP Distance (%)': 0.30 } },
  { label: 'MinTP=0.30% LB=100',             inputs: { 'Min TP Distance (%)': 0.30, 'Lookback Bars (N)': 100 } },
  { label: 'MinTP=0.30% LB=200',             inputs: { 'Min TP Distance (%)': 0.30, 'Lookback Bars (N)': 200 } },
  { label: 'MinTP=0.30% RR=2.0',             inputs: { 'Min TP Distance (%)': 0.30, 'Min Risk:Reward Multiplier': 2.0 } },
  { label: 'MinTP=0.30% RR=2.5',             inputs: { 'Min TP Distance (%)': 0.30, 'Min Risk:Reward Multiplier': 2.5 } },
  { label: 'MinTP=0.30% MaxSL=15',           inputs: { 'Min TP Distance (%)': 0.30, 'Max Stop Loss (pts)': 15 } },
  { label: 'MinTP=0.30% MaxSL=20',           inputs: { 'Min TP Distance (%)': 0.30, 'Max Stop Loss (pts)': 20 } },
  { label: 'MinTP=0.30% MaxSL=30',           inputs: { 'Min TP Distance (%)': 0.30, 'Max Stop Loss (pts)': 30 } },
  { label: 'MinTP=0.30% Sess0700-1700',      inputs: { 'Min TP Distance (%)': 0.30, 'Trading Session (ET)': '0700-1700' } },
  { label: 'MinTP=0.30% SHORT-only',         inputs: { 'Min TP Distance (%)': 0.30, 'Enable Long Signals': false } },
  { label: 'MinTP=0.40% RR=2.0',             inputs: { 'Min TP Distance (%)': 0.40, 'Min Risk:Reward Multiplier': 2.0 } },
  { label: 'MinTP=0.50% RR=2.0',             inputs: { 'Min TP Distance (%)': 0.50, 'Min Risk:Reward Multiplier': 2.0 } },
];

console.log('\n── Parameter sweep ──────────────────────────────────────────────────────────');
console.log(`(${allBars.length} bars)`);
console.log('Config                           | PF    | WR%   | Trades | L-PF  | S-PF  | Net');
console.log('─'.repeat(88));

const sweepResults = [];
for (const cfg of sweepConfigs) {
  const r = run(allBars, { ...base, ...cfg.inputs });
  sweepResults.push({ label: cfg.label, ...r });
  const label = cfg.label.padEnd(33);
  console.log(`${label}| ${f3(r.pf)} | ${pct(r.wr).padStart(5)} | ${String(r.trades).padStart(6)} | ${f3(r.lPF)} | ${f3(r.sPF)} | ${r.net.toFixed(0)}`);
}

// Top 5 by PF
const top5 = [...sweepResults].sort((a,b) => b.pf - a.pf).slice(0, 5);
console.log('\n── Top 5 by Profit Factor ───────────────────────────────────────────────────');
top5.forEach((r, i) => {
  console.log(`${i+1}. PF=${f3(r.pf)} WR=${pct(r.wr)} trades=${r.trades} net=${r.net.toFixed(0)} — ${r.label}`);
});

console.log('\nDone.');
