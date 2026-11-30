// Phase-1 instrumented analysis: run the SPX500 pine with debug ON,
// tally signal-decision skip reasons, and measure zone geometry.
// Usage: node scripts/spx500-phase1-analyze.mjs <window-start> <window-end> [label]
import { readFileSync, writeFileSync } from 'fs';
import { Interpreter } from '/home/herbert/tradingchart/server/pine/interpreter.js';

const CSV = '/home/herbert/signal-algo-trade/USA_500_Index_GMT+0_NO-DST_M1.csv';
const PINE = '/home/herbert/signal-algo-trade/releases/pine/SPX500/v2026-05-11-shorts-only/tradingview-script.pine';
const [START, END, LABEL] = [process.argv[2], process.argv[3], process.argv[4] || `${START}_to_${END}`];

function loadCSV(path, s, e) {
  const text = readFileSync(path, 'utf-8');
  const lines = text.trim().split('\n');
  const sd = new Date(s + 'T00:00:00Z'), ed = new Date(e + 'T00:00:00Z');
  const bars = [];
  for (let i = 1; i < lines.length; i++) {
    const p = lines[i].split(',');
    if (p.length < 6) continue;
    const ts = new Date(p[0].replace(/\./g, '-') + 'T' + p[1] + 'Z');
    if (ts < sd) continue;
    if (ts > ed) break;
    bars.push({ timestamp: ts, open: +p[2], high: +p[3], low: +p[4], close: +p[5], volume: +p[6], pointSize: 0.01, digits: 2 });
  }
  return bars;
}

const bars = loadCSV(CSV, START, END);
const code = readFileSync(PINE, 'utf-8');
const interp = new Interpreter();
const t0 = Date.now();
// Base validated config, debug ON
const res = interp.execute(code, bars, { inputs: { 'Enable Debug Logs': true } });
const ms = Date.now() - t0;
const logs = res.logs || [];
const perf = res.performance || {};
// dump full logs for offline mining
const OUTDIR = '/home/herbert/signal-algo-trade/logs/spx500-stage1-20260724';
writeFileSync(`${OUTDIR}/debug-${LABEL}.txt`, logs.map(l => l.message).join('\n'));

// strip leading "[baridx] " prefix before categorizing
const strip = (m) => m.replace(/^\[\d+\]\s*/, '');

const cat = {};
let bucketSum = 0, bucketN = 0, extractedSum = 0;
const bucketSamples = [];
const triggerRR = [], triggerRisk = [], triggerTPclose = { yes: 0, no: 0 };
for (const l of logs) {
  const raw = l.message;
  const m = strip(raw);
  let key;
  if (m.startsWith('ZONES')) {
    key = 'ZONES';
    const bsz = m.match(/bucket_sz=([\d.]+)/); const ex = m.match(/extracted=(\d+)/);
    if (bsz) { bucketSum += +bsz[1]; bucketN++; } if (ex) extractedSum += +ex[1];
    if (bucketSamples.length < 3 && bsz) bucketSamples.push(m);
  } else if (m.startsWith('BREAKOUT')) key = 'BREAKOUT';
  else if (m.startsWith('TRIGGER')) {
    key = 'TRIGGER';
    const rr = m.match(/R:R=([\d.]+)/), rk = m.match(/risk=([\d.]+)/), tpc = m.match(/tp_too_close=(\w+)/);
    if (rr && rr[1] !== 'none') triggerRR.push(+rr[1]);
    if (rk) triggerRisk.push(+rk[1]);
    if (tpc) { tpc.groups = null; (tpc[1] === 'true' ? triggerTPclose.yes++ : triggerTPclose.no++); }
  }
  else if (m.startsWith('FAKEOUT')) key = 'FAKEOUT(confirm-fail)';
  else if (m.startsWith('RETEST WAIT')) key = 'RETEST_WAIT';
  else if (m.startsWith('RETEST BOUNCE') || m.startsWith('RETEST TIMEOUT')) key = 'RETEST_FIRE';
  else if (m.startsWith('RETEST CANCELLED')) key = 'RETEST_CANCELLED';
  else if (m.includes('distance too small')) key = 'SKIP_dist_too_small';
  else if (m.startsWith('Zone touched')) key = 'ZONE_TOUCHED_NOBREAK';
  else if (m.startsWith('EXIT')) key = 'EXIT';
  else if (m.startsWith('FALSE BREAKOUT')) key = 'FALSE_BREAKOUT_EXIT';
  else if (m.startsWith('SKIP')) key = 'SKIP_other';
  else if (m.startsWith('PENDING cleared')) key = 'PENDING_CLEARED';
  else key = 'other';
  cat[key] = (cat[key] || 0) + 1;
}
const avg = (a) => a.length ? (a.reduce((x, y) => x + y, 0) / a.length) : NaN;

console.log(`\n╔══ Phase-1 analysis: ${LABEL}`);
console.log(`║ window ${START} → ${END} | ${bars.length} bars | ${ms}ms | ${logs.length} log lines`);
console.log(`║ trades=${perf.totalTrades || 0} PF=${(perf.profitFactor||0).toFixed(3)} net=${(perf.netProfit||0).toFixed(2)} WR=${(perf.winRate||0).toFixed(1)}%`);
console.log(`║ avg bucket_sz=${bucketN?(bucketSum/bucketN).toFixed(3):'n/a'} | avg zones extracted=${bucketN?(extractedSum/bucketN).toFixed(1):'n/a'}`);
if (bucketSamples[0]) console.log(`║ sample zone log: ${bucketSamples[0]}`);
console.log(`╚  decision tally:`);
const sorted = Object.entries(cat).sort((a,b)=>b[1]-a[1]);
for (const [k,v] of sorted) console.log(`    ${String(v).padStart(6)}  ${k}`);
if (triggerRisk.length) console.log(`  TRIGGER stats: n=${triggerRisk.length} | avg risk=${avg(triggerRisk).toFixed(2)}pts | avg R:R=${avg(triggerRR).toFixed(2)} | tp_too_close: ${triggerTPclose.yes} kill / ${triggerTPclose.no} pass`);
