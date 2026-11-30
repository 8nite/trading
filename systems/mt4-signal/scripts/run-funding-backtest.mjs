/**
 * Funding-aware backtest runner.
 * Fork of run-generic-backtest.mjs that loads Binance perp funding rate (8h cadence),
 * forward-fills onto each H1 bar as bar.funding, and runs the Pine strategy.
 * The interpreter exposes `funding` as a Pine built-in (0 when no data loaded).
 */
import { readFileSync, existsSync } from 'fs';
import { Interpreter } from '/home/herbert/tradingchart/server/pine/interpreter.js';

function parseInputValue(raw) {
  if (raw === 'true') return true;
  if (raw === 'false') return false;
  if (raw === '') return '';
  const n = Number(raw);
  return Number.isNaN(n) ? raw : n;
}
function parseArgs(args) {
  const o = { csv: null, script: null, funding: null, inputs: {}, start: null, end: null };
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--csv') o.csv = args[++i];
    else if (args[i] === '--script') o.script = args[++i];
    else if (args[i] === '--funding') o.funding = args[++i];
    else if (args[i] === '--input') {
      for (const chunk of args[++i].split(';')) {
        const pair = chunk.trim(); if (!pair) continue;
        const eq = pair.indexOf('=');
        if (eq !== -1) o.inputs[pair.slice(0, eq).trim()] = parseInputValue(pair.slice(eq + 1).trim());
      }
    } else if (!o.start) o.start = args[i];
    else if (!o.end) o.end = args[i];
  }
  return o;
}
function loadCSV(path, startDate, endDate) {
  if (!existsSync(path)) throw new Error(`CSV not found: ${path}`);
  const lines = readFileSync(path, 'utf-8').trim().split('\n');
  const bars = [];
  for (let i = 1; i < lines.length; i++) {
    const p = lines[i].split(',');
    if (p.length < 6) continue;
    const ts = new Date(p[0].replace(/\./g, '-') + 'T' + p[1] + 'Z');
    if (startDate && ts < startDate) continue;
    if (endDate && ts > endDate) break;
    bars.push({ timestamp: ts, open: parseFloat(p[2]), high: parseFloat(p[3]),
                low: parseFloat(p[4]), close: parseFloat(p[5]), volume: parseFloat(p[6]),
                pointSize: 0.01, digits: 2 });
  }
  return bars;
}
function loadFunding(path) {
  // Returns array of {time: Date, rate: number} sorted ascending.
  if (!path || !existsSync(path)) return [];
  const lines = readFileSync(path, 'utf-8').trim().split('\n');
  const out = [];
  for (let i = 1; i < lines.length; i++) {
    const [ts, rate] = lines[i].split(',');
    const t = Number(ts);
    if (!Number.isNaN(t)) out.push({ time: new Date(t), rate: parseFloat(rate) });
  }
  return out.sort((a, b) => a.time - b.time);
}
function mergeFunding(bars, funding) {
  if (funding.length === 0) return { merged: 0 };
  let fi = 0, lastRate = 0, merged = 0;
  for (const bar of bars) {
    while (fi < funding.length && funding[fi].time <= bar.timestamp) { lastRate = funding[fi].rate; fi++; }
    bar.funding = lastRate;
    if (lastRate !== 0) merged++;
  }
  return { merged, total: bars.length, coverage: merged / bars.length };
}
function fmt(n, d = 2) { return (n == null || isNaN(n)) ? '0.00' : n.toFixed(d); }
function printResults(label, barCount, cov, perf, ms) {
  const tN = perf.totalTrades || 0, tWR = perf.winRate || 0, tPF = perf.profitFactor || 0, tNet = perf.netProfit || 0;
  console.log(`
┌─────────────────────────────────────────────────────────┐
│  ${label.padEnd(50)} │
├─────────────────────────────────────────────────────────┤
│  Bars:${String(barCount).padEnd(8)} Funding-cov:${(cov*100).toFixed(1).padEnd(6)}%  Time:${String(ms).padEnd(7)}ms       │
│  Trades:${String(tN).padEnd(7)} WR:${fmt(tWR,1).padEnd(6)}%  Net:${fmt(tNet,2).padEnd(10)} PF:${fmt(tPF,3).padEnd(7)}   │
└─────────────────────────────────────────────────────────┘`);
}
async function run() {
  const o = parseArgs(process.argv.slice(2));
  if (!o.csv || !o.script || !o.start || !o.end) {
    console.log('Usage: node scripts/run-funding-backtest.mjs START END --csv p --script p --funding p [--input "Name=Value;..."]');
    process.exit(1);
  }
  const bars = loadCSV(o.csv, new Date(o.start + 'T00:00:00Z'), new Date(o.end + 'T00:00:00Z'));
  if (bars.length === 0) { console.log('No bars in range'); return; }
  const funding = loadFunding(o.funding || 'BTCUSDT_funding_2025-03_2026-03.csv');
  const cov = mergeFunding(bars, funding);
  const code = readFileSync(o.script, 'utf-8');
  const interp = new Interpreter();
  const t0 = Date.now();
  const result = interp.execute(code, bars, { inputs: { 'Enable Debug Logs': false, ...o.inputs } });
  const ms = Date.now() - t0;
  printResults(`${o.start} to ${o.end}`, bars.length, cov.coverage || 0, result.performance, ms);
}
run().catch(e => { console.error('ERROR:', e.message); process.exit(1); });
