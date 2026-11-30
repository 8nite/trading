/**
 * Fast quarterly sweep: samples ~10k bars from each quarter,
 * runs the most important parameter configs.
 *
 * Runs in ~8 minutes total (4 quarters × 6 configs × 35s/run).
 */
import { readFileSync } from 'fs';
import { Interpreter } from '../../server/pine/interpreter.js';

const CSV_PATH = '/home/herbert/signal-algo-trade/XAUUSD_GMT+0_NO-DST_M1.csv';
const SCRIPT_PATH = '/home/herbert/signal-algo-trade/tradingview-script.pine';
const code = readFileSync(SCRIPT_PATH, 'utf-8');

// Load bars for a date range, optionally cap at maxBars
function loadRange(startStr, endStr, maxBars = 12000) {
  const start = new Date(startStr + 'T00:00:00Z');
  const end   = new Date(endStr   + 'T23:59:59Z');
  const text = readFileSync(CSV_PATH, 'utf-8');
  const lines = text.split('\n');
  const bars = [];
  for (let i = 1; i < lines.length && bars.length < maxBars; i++) {
    const line = lines[i].trim(); if (!line) continue;
    const parts = line.split(',');
    const ts = new Date(parts[0].replace(/\./g, '-') + 'T' + parts[1] + 'Z');
    if (isNaN(ts) || ts < start || ts > end) continue;
    bars.push({ timestamp: ts, open: +parts[2], high: +parts[3], low: +parts[4], close: +parts[5], volume: +parts[6]||0 });
  }
  return bars;
}

function run(bars, inputs) {
  const interp = new Interpreter();
  const t0 = Date.now();
  const r = interp.execute(code, bars, { inputs });
  const p = r.performance;
  const ms = Date.now() - t0;
  if (!p || p.totalTrades === 0) return null;
  const longs  = (p.trades||[]).filter(t=>t.direction==='long');
  const shorts = (p.trades||[]).filter(t=>t.direction==='short');
  const gpf = v => { const w=v.filter(t=>t.pnl>0).reduce((s,t)=>s+t.pnl,0); const l=Math.abs(v.filter(t=>t.pnl<=0).reduce((s,t)=>s+t.pnl,0)); return l>0?w/l:0; };
  return { pf: p.profitFactor, wr: p.winRate, n: p.totalTrades, net: p.netProfit,
           lPF: gpf(longs), sPF: gpf(shorts), lN: longs.length, sN: shorts.length, ms };
}

const BASE = { 'Enable Debug Logs': false, 'Trading Session (ET)': '', 'Enable False Breakout Exit': false };

const CONFIGS = [
  { tag: 'def',      label: 'Default',                 inputs: {} },
  { tag: 'tp15',     label: 'MinTP=0.15%',             inputs: { 'Min TP Distance (%)': 0.15 } },
  { tag: 'tp30',     label: 'MinTP=0.30%',             inputs: { 'Min TP Distance (%)': 0.30 } },
  { tag: 'tp30rr2',  label: 'MinTP=0.30% RR=2.0',      inputs: { 'Min TP Distance (%)': 0.30, 'Min Risk:Reward Multiplier': 2.0 } },
  { tag: 'tp30lb100',label: 'MinTP=0.30% LB=100',      inputs: { 'Min TP Distance (%)': 0.30, 'Lookback Bars (N)': 100 } },
  { tag: 'tp50rr2',  label: 'MinTP=0.50% RR=2.0',      inputs: { 'Min TP Distance (%)': 0.50, 'Min Risk:Reward Multiplier': 2.0 } },
];

const QUARTERS = [
  { label: 'Q2-2025  Apr–Jun 2025', start: '2025-04-01', end: '2025-06-30' },
  { label: 'Q3-2025  Jul–Sep 2025', start: '2025-07-01', end: '2025-09-30' },
  { label: 'Q4-2025  Oct–Dec 2025', start: '2025-10-01', end: '2025-12-31' },
  { label: 'Q1-2026  Jan–Mar 2026', start: '2026-01-01', end: '2026-03-31' },
];

function f(n, d=3) { return n.toFixed(d); }
function row(r) {
  if (!r) return '  —   |  —   |    — |   —   |   —   |      —';
  return `${f(r.pf)} | ${f(r.wr,1).padStart(5)}% | ${String(r.n).padStart(4)} | ${f(r.lPF)} | ${f(r.sPF)} | ${r.net.toFixed(0).padStart(6)}`;
}

console.log('\nXAUUSD 1-min quarterly sweep (~12k bars per quarter)\n');

// Header
const configWidth = Math.max(...CONFIGS.map(c => c.label.length));
const headers = CONFIGS.map(c => c.label.padEnd(configWidth));

// Run each quarter × config
const results = {}; // results[quarter][config_tag]
for (const q of QUARTERS) {
  console.log(`\n═══ ${q.label} ═══`);
  const bars = loadRange(q.start, q.end);
  if (bars.length < 500) { console.log('  (no data)'); continue; }
  const priceRange = `$${Math.min(...bars.map(b=>b.low)).toFixed(0)}–$${Math.max(...bars.map(b=>b.high)).toFixed(0)}`;
  console.log(`  ${bars.length} bars  ${bars[0].timestamp.toISOString().slice(0,10)} – ${bars[bars.length-1].timestamp.toISOString().slice(0,10)}  gold: ${priceRange}`);
  console.log(`  ${'Config'.padEnd(configWidth)} | PF    |  WR%  |    N | L-PF  | S-PF  |    Net`);
  console.log('  ' + '─'.repeat(configWidth + 50));

  results[q.label] = {};
  for (const cfg of CONFIGS) {
    const r = run(bars, { ...BASE, ...cfg.inputs });
    results[q.label][cfg.tag] = r;
    console.log(`  ${cfg.label.padEnd(configWidth)} | ${row(r)}`);
  }
}

// Summary: which config wins each quarter?
console.log('\n═══ BEST CONFIG PER QUARTER ═══');
for (const q of QUARTERS) {
  const qr = results[q.label];
  if (!qr) continue;
  const best = CONFIGS.map(c => ({ c, r: qr[c.tag] }))
    .filter(x => x.r)
    .sort((a, b) => b.r.pf - a.r.pf)[0];
  if (best) console.log(`  ${q.label}: ${best.c.label} → PF=${f(best.r.pf)} WR=${f(best.r.wr,1)}% N=${best.r.n}`);
}

// Which quarter is best for each config?
console.log('\n═══ BEST QUARTER PER CONFIG ═══');
for (const cfg of CONFIGS) {
  const byQ = QUARTERS.map(q => ({ q, r: results[q.label]?.[cfg.tag] }))
    .filter(x => x.r)
    .sort((a, b) => b.r.pf - a.r.pf)[0];
  if (byQ) console.log(`  ${cfg.label}: best in ${byQ.q.label} → PF=${f(byQ.r.pf)}`);
}

console.log('\nDone.');
