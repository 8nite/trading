/**
 * Fast focused sweep — 1-month window, run the configs most likely to lift N/PF.
 * Uses parallel interpreter instances to cut wall time.
 *
 * Usage: node scripts/backtest-xauusd-grid.mjs <SYMBOL> <START> <END>
 */
import { readFileSync } from 'fs';
import { Interpreter } from '/home/herbert/tradingchart/server/pine/interpreter.js';
import { Worker, isMainThread, workerData, parentPort } from 'worker_threads';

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

function loadBars() {
  const text = readFileSync(cfg.csv, 'utf-8');
  const lines = text.split('\n');
  const all = [];
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    const [date, time, open, high, low, close, vol] = line.split(',');
    const ts = new Date(date.replace(/\./g, '-') + 'T' + time + 'Z');
    if (isNaN(ts)) continue;
    all.push({ timestamp: ts, open: +open, high: +high, low: +low, close: +close, volume: parseInt(vol) || 0 });
  }
  return all;
}

function sliceBars(all, s, e) {
  const si = all.findIndex(b => b.timestamp >= s);
  if (si === -1) return [];
  let ei = all.findIndex(b => b.timestamp > e);
  if (ei === -1) ei = all.length;
  return all.slice(si, ei);
}

function summarize(trades) {
  let wins = 0, gw = 0, gl = 0, net = 0;
  const longs = [], shorts = [];
  for (const t of trades) {
    const pnl = typeof t.pnl === 'number' ? t.pnl : (t.netProfit ?? t.profit ?? 0);
    net += pnl;
    if (pnl >= 0) { wins++; gw += pnl; } else { gl += -pnl; }
    (t.direction === 'short' ? shorts : longs).push(pnl);
  }
  function sub(arr) {
    if (!arr.length) return { n: 0, wr: null, pf: null, net: 0 };
    let w = 0, gW = 0, gL = 0, n = 0;
    for (const p of arr) { n += p; if (p >= 0) { w++; gW += p; } else gL += -p; }
    return { n: arr.length, wr: (w / arr.length) * 100, pf: gL === 0 ? Infinity : gW / gL, net: n };
  }
  return {
    n: trades.length, wins,
    wr: trades.length ? (wins / trades.length) * 100 : null,
    pf: trades.length ? (gl === 0 ? Infinity : gw / gl) : null,
    net,
    longs: sub(longs), shorts: sub(shorts),
  };
}

if (!isMainThread) {
  // Worker
  const { code, bars, inputs, label } = workerData;
  const result = new Interpreter().execute(code, bars, { inputs: { 'Enable Debug Logs': false, ...inputs } });
  const s = summarize(result.performance?.trades || []);
  parentPort.postMessage({ label, summary: s });
} else {
  process.stderr.write(`Loading CSV ${cfg.csv}... `);
  const all = loadBars();
  process.stderr.write(`${all.length} bars\n`);
  const bars = sliceBars(all, new Date(START + 'T00:00:00Z'), new Date(END + 'T00:00:00Z'));
  process.stderr.write(`Window: ${bars.length} bars\n`);
  const code = readFileSync(cfg.script, 'utf-8');

  const configs = [
    { label: 'baseline (live)',                inputs: {} },
    { label: 'min_signal=5',                   inputs: { 'Min Zone Strength to Signal': 5 } },
    { label: 'min_signal=5 + active=60',       inputs: { 'Min Zone Strength to Signal': 5, 'Zone Active Threshold (%)': 60 } },
    { label: 'min_break=0.0 (off)',            inputs: { 'Min Breakout Distance (%)': 0.0 } },
    { label: 'min_tp=0.10',                    inputs: { 'Min TP Distance (%)': 0.10 } },
    { label: 'min_tp=0.40 + signal=5',         inputs: { 'Min TP Distance (%)': 0.40, 'Min Zone Strength to Signal': 5 } },
    { label: 'FB exit OFF',                    inputs: { 'Enable False Breakout Exit': false } },
    { label: 'FB OFF + signal=5 + break=0.0',  inputs: { 'Enable False Breakout Exit': false, 'Min Zone Strength to Signal': 5, 'Min Breakout Distance (%)': 0.0 } },
    { label: 'confirm_bars=1',                 inputs: { 'Confirmation Bars': 1 } },
    { label: 'lookback=300',                   inputs: { 'Lookback Bars (N)': 300 } },
  ];

  console.log(`\n=== ${SYMBOL} Grid — window ${START}→${END} (${bars.length} bars, ${configs.length} configs parallel) ===\n`);
  const t0 = Date.now();
  const workers = configs.map(c => new Promise((resolve) => {
    const w = new Worker(new URL(import.meta.url), { workerData: { code, bars, inputs: c.inputs, label: c.label } });
    w.on('message', (m) => { resolve(m); w.terminate(); });
    w.on('error', (e) => { resolve({ label: c.label, summary: { n: 0, error: String(e) } }); });
  }));
  const results = await Promise.all(workers);
  results.sort((a, b) => configs.findIndex(c => c.label === a.label) - configs.findIndex(c => c.label === b.label));
  const elapsed = ((Date.now() - t0) / 1000).toFixed(1);

  function fmt(v, d = 2) { if (v == null) return '–'; if (v === Infinity) return '∞'; return Number(v).toFixed(d); }

  console.log(`| Config                          | N   | L/S      | WR%   | PF    | Net      | L-PF  | S-PF  |`);
  console.log(`|--------------------------------|-----|----------|-------|-------|----------|-------|-------|`);
  for (const r of results) {
    const s = r.summary;
    if (s.error) { console.log(`| ${r.label.padEnd(30)} | ERROR: ${s.error}`); continue; }
    const ls = `${s.longs.n || '–'}/${s.shorts.n || '–'}`;
    console.log(`| ${r.label.padEnd(30)} | ${String(s.n).padStart(3)} | ${ls.padStart(8)} | ${(s.wr == null ? '–' : fmt(s.wr, 1)).padStart(5)} | ${(s.n === 0 ? '–' : fmt(s.pf, 2)).padStart(5)} | ${(s.n === 0 ? '–' : (s.net >= 0 ? '+' : '') + fmt(s.net, 1)).padStart(8)} | ${(s.longs.n === 0 ? '–' : fmt(s.longs.pf, 2)).padStart(5)} | ${(s.shorts.n === 0 ? '–' : fmt(s.shorts.pf, 2)).padStart(5)} |`);
  }
  console.log(`\n(elapsed ${elapsed}s wall, parallel)`);
}
