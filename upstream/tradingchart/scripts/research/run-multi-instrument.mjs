/**
 * Multi-instrument quarterly sweep.
 * Usage:
 *   node scripts/research/run-multi-instrument.mjs USA500    # S&P 500
 *   node scripts/research/run-multi-instrument.mjs DX        # USD Index
 *   node scripts/research/run-multi-instrument.mjs XAUUSD    # Gold
 */
import { readFileSync } from 'fs';
import { Interpreter } from '../../server/pine/interpreter.js';

const SCRIPT_PATH = '/home/herbert/signal-algo-trade/tradingview-script.pine';
const code = readFileSync(SCRIPT_PATH, 'utf-8');

const INSTRUMENTS = {
  USA500: {
    csv: '/home/herbert/signal-algo-trade/USA_500_Index_GMT+0_NO-DST_M1.csv',
    session: '0935-1600',  // NYSE hours
    name: 'USA 500 (S&P 500 CFD)',
    priceScale: 6000,
  },
  DX: {
    csv: '/home/herbert/signal-algo-trade/US_Dollar_Index_GMT+0_NO-DST_M1.csv',
    session: '',            // 24h FX
    name: 'US Dollar Index',
    priceScale: 100,
  },
  XAUUSD: {
    csv: '/home/herbert/signal-algo-trade/XAUUSD_GMT+0_NO-DST_M1.csv',
    session: '',            // 24h gold
    name: 'Gold (XAUUSD)',
    priceScale: 3000,
  },
};

const instrKey = process.argv[2] || 'USA500';
const instr = INSTRUMENTS[instrKey];
if (!instr) { console.error('Unknown instrument. Use: USA500, DX, XAUUSD'); process.exit(1); }

function loadRange(csvPath, startStr, endStr, maxBars = 200000) {
  const start = startStr ? new Date(startStr + 'T00:00:00Z') : null;
  const end   = endStr   ? new Date(endStr   + 'T23:59:59Z') : null;
  const text = readFileSync(csvPath, 'utf-8');
  const lines = text.split('\n');
  const bars = [];
  for (let i = 1; i < lines.length && bars.length < maxBars; i++) {
    const line = lines[i].trim(); if (!line) continue;
    const p = line.split(',');
    const ts = new Date(p[0].replace(/\./g, '-') + 'T' + p[1] + 'Z');
    if (isNaN(ts)) continue;
    if (start && ts < start) continue;
    if (end   && ts > end)   continue;
    bars.push({ timestamp: ts, open: +p[2], high: +p[3], low: +p[4], close: +p[5], volume: +p[6]||0 });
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

const f = (n, d=3) => n?.toFixed(d) ?? '—';
const row = r => r
  ? `${f(r.pf)} | ${f(r.wr,1).padStart(5)}% | ${String(r.n).padStart(4)} | ${f(r.lPF)} | ${f(r.sPF)} | ${r.net.toFixed(0).padStart(6)}`
  : '  —   |    —  |    — |   —   |   —   |      —';

const BASE_NO_SESSION = {
  'Enable Debug Logs':          false,
  'Trading Session (ET)':       '',
  'Enable False Breakout Exit': false,
};

const BASE_SESSION = {
  'Enable Debug Logs':          false,
  'Trading Session (ET)':       instr.session,
  'Enable False Breakout Exit': false,
};

const CONFIGS = [
  { label: 'Default',                 inputs: { ...BASE_NO_SESSION } },
  { label: 'Sess default',            inputs: { ...BASE_SESSION } },
  { label: 'Sess MinTP=0.10%',        inputs: { ...BASE_SESSION, 'Min TP Distance (%)': 0.10 } },
  { label: 'Sess MinTP=0.15%',        inputs: { ...BASE_SESSION, 'Min TP Distance (%)': 0.15 } },
  { label: 'Sess MinTP=0.20%',        inputs: { ...BASE_SESSION, 'Min TP Distance (%)': 0.20 } },
  { label: 'Sess MinTP=0.25%',        inputs: { ...BASE_SESSION, 'Min TP Distance (%)': 0.25 } },
  { label: 'Sess MinTP=0.30%',        inputs: { ...BASE_SESSION, 'Min TP Distance (%)': 0.30 } },
  { label: 'Sess LB=100 MinTP=0.15%', inputs: { ...BASE_SESSION, 'Lookback Bars (N)': 100, 'Min TP Distance (%)': 0.15 } },
  { label: 'Sess LB=100 MinTP=0.20%', inputs: { ...BASE_SESSION, 'Lookback Bars (N)': 100, 'Min TP Distance (%)': 0.20 } },
  { label: 'Sess LB=200 MinTP=0.15%', inputs: { ...BASE_SESSION, 'Lookback Bars (N)': 200, 'Min TP Distance (%)': 0.15 } },
  { label: 'Sess RR=2.0 MinTP=0.20%', inputs: { ...BASE_SESSION, 'Min Risk:Reward Multiplier': 2.0, 'Min TP Distance (%)': 0.20 } },
];

const QUARTERS = [
  { label: 'Q2-2025  Apr–Jun', start: '2025-04-01', end: '2025-06-30' },
  { label: 'Q3-2025  Jul–Sep', start: '2025-07-01', end: '2025-09-30' },
  { label: 'Q4-2025  Oct–Dec', start: '2025-10-01', end: '2025-12-31' },
  { label: 'Q1-2026  Jan–Mar', start: '2026-01-01', end: '2026-03-31' },
];

console.log(`\n${instr.name} — Quarterly parameter sweep`);
console.log(`Session default: "${instr.session || 'all hours'}"\n`);

const allResults = {};

for (const q of QUARTERS) {
  const bars = loadRange(instr.csv, q.start, q.end);
  if (bars.length < 200) continue;
  const priceRange = `${Math.min(...bars.map(b=>b.low)).toFixed(0)}–${Math.max(...bars.map(b=>b.high)).toFixed(0)}`;
  console.log(`\n═══ ${q.label} ═══`);
  console.log(`  ${bars.length} bars  ${bars[0].timestamp.toISOString().slice(0,10)} – ${bars[bars.length-1].timestamp.toISOString().slice(0,10)}  price: ${priceRange}`);
  console.log(`  ${'Config'.padEnd(26)} | PF    |  WR%  |    N | L-PF  | S-PF  |    Net`);
  console.log('  ' + '─'.repeat(76));

  allResults[q.label] = {};
  for (const cfg of CONFIGS) {
    const r = run(bars, cfg.inputs);
    allResults[q.label][cfg.label] = r;
    console.log(`  ${cfg.label.padEnd(26)} | ${row(r)}`);
  }
}

// Summary: top configs by PF across all quarters
console.log('\n\n═══ BEST RESULT PER QUARTER ═══');
for (const q of QUARTERS) {
  const qr = allResults[q.label];
  if (!qr) continue;
  const best = CONFIGS.map(c => ({ c, r: qr[c.label] }))
    .filter(x => x.r && x.r.n >= 10)
    .sort((a, b) => b.r.pf - a.r.pf)[0];
  if (best) console.log(`  ${q.label}: "${best.c.label}" → PF=${f(best.r.pf)} WR=${f(best.r.wr,1)}% N=${best.r.n} net=${best.r.net.toFixed(0)}`);
  else console.log(`  ${q.label}: no config with N≥10`);
}

// Overall champion
const allValid = [];
for (const [ql, qr] of Object.entries(allResults)) {
  for (const [cl, r] of Object.entries(qr)) {
    if (r && r.n >= 15) allValid.push({ quarter: ql, config: cl, ...r });
  }
}
allValid.sort((a, b) => b.pf - a.pf);
console.log('\n═══ TOP 10 RESULTS (N≥15) ACROSS ALL QUARTERS ═══');
allValid.slice(0, 10).forEach((r, i) => {
  console.log(`  ${i+1}. PF=${f(r.pf)} WR=${f(r.wr,1)}% N=${r.n} net=${r.net.toFixed(0)} — ${r.quarter} — ${r.config}`);
});

console.log('\nDone.');
