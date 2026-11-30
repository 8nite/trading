/**
 * XAUUSD zone visualizer — shows detected S&R zones AND where signals die in
 * the pipeline, on sample periods. Run BEFORE a full backtest to calibrate
 * zone detection and understand regime behavior.
 *
 * Adapted from tradingchart/scripts/research/run-btc-zones.mjs, but uses the
 * richer XAU debug log format (ZONES → BREAKOUT → CONFIRM → TRIGGER → ENTRY
 * → EXIT, plus "Zone touched but no breakout" and "SKIP" lines).
 *
 * Usage:
 *   node scripts/run-xauusd-zones.mjs                       # 3 default regimes
 *   node scripts/run-xauusd-zones.mjs 2026-05-15            # one day
 *   node scripts/run-xauusd-zones.mjs 2026-05-01 2026-05-08 # custom range
 *   node scripts/run-xauusd-zones.mjs 2026-05-01 2026-05-08 '{"Min Consolidation Bars":3}'
 *   node scripts/run-xauusd-zones.mjs 2026-05-01 2026-05-08 '{"Zone Active Threshold (%)":60}'
 */
import { readFileSync } from 'fs';
import { Interpreter } from '/home/herbert/tradingchart/server/pine/interpreter.js';

const CSV_PATH    = '/home/herbert/signal-algo-trade/XAUUSD_GMT+0_NO-DST_M1.csv';
const SCRIPT_PATH = '/home/herbert/signal-algo-trade/signal-api/strategy/XAUUSD_v2026-05-22-recalibrated.pine';
const code = readFileSync(SCRIPT_PATH, 'utf-8');

function loadCSV(startDate, endDate) {
  const text = readFileSync(CSV_PATH, 'utf-8');
  const lines = text.split('\n');
  const bars = [];
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;
    const [date, time, open, high, low, close, vol] = line.split(',');
    const iso = date.replace(/\./g, '-') + 'T' + time + 'Z';
    const ts = new Date(iso);
    if (isNaN(ts)) continue;
    if (startDate && ts < startDate) continue;
    if (endDate && ts > endDate) continue;
    bars.push({ timestamp: ts, open: +open, high: +high, low: +low, close: +close, volume: +vol || 0 });
  }
  return bars;
}

function count(logs, re) {
  return logs.filter(e => re.test(e.message || '')).length;
}

function summarizeRun(label, startDate, endDate, overrides = {}) {
  const bars = loadCSV(startDate, endDate);
  if (bars.length === 0) { console.log(`[${label}] No bars`); return null; }
  const dateRange = `${bars[0].timestamp.toISOString().slice(0,10)} → ${bars[bars.length-1].timestamp.toISOString().slice(0,10)}`;

  console.log(`\n╔══════════════════════════════════════════════════════════════════╗`);
  console.log(`║  ${(label + '   ' + dateRange + '   ' + bars.length + ' bars').padEnd(66)}║`);
  const ovStr = Object.keys(overrides).length ? JSON.stringify(overrides) : 'live defaults';
  console.log(`║  ${('params: ' + ovStr).padEnd(66)}║`);
  console.log(`╚══════════════════════════════════════════════════════════════════╝`);

  const t0 = Date.now();
  const result = new Interpreter().execute(code, bars, {
    inputs: { 'Enable Debug Logs': true, ...overrides }
  });
  const ms = Date.now() - t0;
  const logs = result.logs || [];
  const perf = result.performance || {};
  const trades = perf.trades || [];

  // ── Pipeline funnel: where do signals die? ──────────────────────────────
  const zonesSnap = logs.filter(e => /ZONES extracted=/.test(e.message||'')).slice(-1)[0];
  let zonesExtracted = '?', zoneRange = '?', bucketSz = '?';
  if (zonesSnap) {
    const m = zonesSnap.message.match(/extracted=(\d+).*range=\[([0-9.–]+)\].*bucket_sz=([0-9.]+)/);
    if (m) { zonesExtracted = m[1]; zoneRange = m[2]; bucketSz = m[3]; }
  }
  const breakoutsL = count(logs, /BREAKOUT ▲ LONG/);
  const breakoutsS = count(logs, /BREAKOUT ▼ SHORT/);
  const confirms = count(logs, /CONFIRM/);
  const triggers = count(logs, /TRIGGER/);
  const entries = count(logs, /ENTRY (LONG|SHORT)/);
  const skippedShort = count(logs, /SKIP SHORT — short trading disabled/);
  const touchedNoBreak = count(logs, /Zone touched but no breakout/);
  const cooldownSkip = count(logs, /COOLDOWN SKIP/);
  const ageSkip = count(logs, /SKIP .*zone age/);

  console.log(`\nPipeline funnel:`);
  console.log(`  zones detected (last bar):  ${zonesExtracted}   range=[${zoneRange}]  bucket=$${bucketSz}`);
  console.log(`  breakouts fired:            ${breakoutsL} LONG / ${breakoutsS} SHORT`);
  console.log(`  confirmed (N-bar):          ${confirms}`);
  console.log(`  triggered (passed all gts): ${triggers}`);
  console.log(`  entries executed:           ${entries}   (skipped-short: ${skippedShort})`);
  console.log(`  ---- exits ----`);
  for (const reason of ['TP HIT','SL HIT','CLOSED','FB EXIT','TIMEOUT']) {
    const n = count(logs, new RegExp(`EXIT .*\\(${reason}\\)`));
    if (n) console.log(`    ${reason}: ${n}`);
  }
  console.log(`\n  Diagnostic skips:`);
  console.log(`    zone-touched-no-breakout: ${touchedNoBreak}  (zones forming but price not closing outside)`);
  console.log(`    cooldown skip:            ${cooldownSkip}  (recent fakeout, suppressing)`);
  console.log(`    zone-age skip:            ${ageSkip}  (price drifted from zone)`);

  // ── Trades + PF ─────────────────────────────────────────────────────────
  const n = trades.length;
  let wins = 0, gw = 0, gl = 0, net = 0;
  for (const t of trades) {
    const pnl = typeof t.pnl === 'number' ? t.pnl : (t.netProfit ?? t.profit ?? 0);
    net += pnl;
    if (pnl >= 0) { wins++; gw += pnl; } else { gl += -pnl; }
  }
  const wr = n ? (wins/n*100).toFixed(1) : '–';
  const pf = n ? (gl===0 ? '∞' : (gw/gl).toFixed(2)) : '–';
  console.log(`\nTrades: N=${n}  WR=${wr}%  PF=${pf}  Net=${n?(net>=0?'+':'')+net.toFixed(1):'–'} pts  (${ms}ms)`);

  // ── Sample a few actual entries with their zone geometry ────────────────
  const entryLogs = logs.filter(e => /ENTRY (LONG|SHORT)/.test(e.message||'')).slice(0,5);
  if (entryLogs.length) {
    console.log(`\nSample entries (zone width vs SL distance):`);
    for (const e of entryLogs) {
      const m = e.message.match(/(LONG|SHORT).*close=([0-9.]+).*SL=([0-9.]+) \(([0-9.]+)pts\).*zone=\[([0-9.]+)–([0-9.]+)\]/);
      if (m) {
        const [,dir,close,sl,slPts,zlo,zhi] = m.map((x,i)=>i>1?+x:x);
        const zoneWidth = zhi - zlo;
        console.log(`  ${dir} @${close}  SL=${sl} (${slPts}pts)  zone=[${zlo}–${zhi}] width=${zoneWidth.toFixed(0)}  SL/zoneW=${(slPts/zoneWidth).toFixed(2)}x`);
      }
    }
  }

  // ── Price stats ─────────────────────────────────────────────────────────
  const hi = Math.max(...bars.map(b=>b.high));
  const lo = Math.min(...bars.map(b=>b.low));
  const move = bars[bars.length-1].close - bars[0].open;
  console.log(`\nPrice: ${bars[0].open.toFixed(0)} → ${bars[bars.length-1].close.toFixed(0)} (${move>=0?'+':''}${move.toFixed(0)})  hi-lo=${(hi-lo).toFixed(0)} (${((hi-lo)/bars[0].open*100).toFixed(1)}%)`);
  console.log(`─`.repeat(68));

  return { label, n, pf, wr, net, breakoutsL, breakoutsS, triggers, zonesExtracted, touchedNoBreak, ms };
}

// ── CLI ───────────────────────────────────────────────────────────────────
const args = process.argv.slice(2);
let overrides = {};
// last arg may be JSON overrides
if (args.length && args[args.length-1].startsWith('{')) {
  overrides = JSON.parse(args.pop());
}

const results = [];
if (args.length === 0) {
  // Default: 3 regimes — the shock that works, the rally peak, the 2026 downtrend
  results.push(summarizeRun('2025-04-07 (tariff shock — KNOWN GOOD)', new Date('2025-04-07T00:00:00Z'), new Date('2025-04-09T00:00:00Z'), overrides));
  results.push(summarizeRun('2026-02-15 (rally peak, pre-crash)',      new Date('2026-02-15T00:00:00Z'), new Date('2026-02-17T00:00:00Z'), overrides));
  results.push(summarizeRun('2026-05-15 (2026 downtrend — KNOWN BAD)', new Date('2026-05-15T00:00:00Z'), new Date('2026-05-17T00:00:00Z'), overrides));
} else if (args.length === 1) {
  results.push(summarizeRun(args[0], new Date(args[0]+'T00:00:00Z'), new Date(args[0]+'T23:59:59Z'), overrides));
} else {
  results.push(summarizeRun(`${args[0]}→${args[1]}`, new Date(args[0]+'T00:00:00Z'), new Date(args[1]+'T23:59:59Z'), overrides));
}

// ── Comparison table ──────────────────────────────────────────────────────
if (results.filter(Boolean).length > 1) {
  console.log(`\n${'═'.repeat(68)}`);
  console.log(`COMPARISON${overrides && Object.keys(overrides).length ? ' ('+JSON.stringify(overrides)+')' : ''}`);
  console.log(`${'═'.repeat(68)}`);
  console.log('| Regime                            | zones | brk L/S | trig | entries | N | PF  | touched-no-brk |');
  console.log('|-----------------------------------|-------|---------|------|---------|---|-----|----------------|');
  for (const r of results.filter(Boolean)) {
    console.log(`| ${r.label.padEnd(33)} | ${String(r.zonesExtracted).padStart(5)} | ${String(r.breakoutsL).padStart(3)}/${String(r.breakoutsS).padStart(3)} | ${String(r.triggers).padStart(4)} | ${String(r.n).padStart(7)} | ${String(r.n).padStart(1)} | ${(r.pf+'').padStart(3)} | ${String(r.touchedNoBreak).padStart(14)} |`);
  }
}
