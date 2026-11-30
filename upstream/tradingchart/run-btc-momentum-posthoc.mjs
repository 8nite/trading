/**
 * BTC Momentum Regime Filter — post-hoc sweep.
 *
 * Strategy:
 *   1. Load full CSV into memory once.
 *   2. Run Pine (no momentum filter) once per month to collect all trades + entry times.
 *   3. For each trade, look up close[LB] at entry time using the full dataset.
 *   4. Sweep multiple (LB, threshold) configs instantly — no extra Pine runs needed.
 *
 * This is ~6× faster than re-running Pine for every config.
 *
 * Usage:
 *   node run-btc-momentum-posthoc.mjs
 */
import { readFileSync } from 'fs';
import { Interpreter } from './server/pine/interpreter.js';

const CSV_PATH    = '/home/herbert/signal-algo-trade/Bitcoin_vs_US_Dollar_GMT+0_NO-DST_M1.csv';
const SCRIPT_PATH = '/home/herbert/signal-algo-trade/releases/pine/BTCUSD/v2026-03-28-initial/tradingview-script.pine';
const code = readFileSync(SCRIPT_PATH, 'utf-8');

// ── Load full CSV into memory (once) ──────────────────────────────────────────
console.log('Loading full CSV...');
const t_load = Date.now();
const allBars = [];
const tsToIdx = new Map();  // ISO string → full dataset index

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
    const idx = allBars.length;
    allBars.push({
      timestamp: ts,
      open:   parseFloat(open),
      high:   parseFloat(high),
      low:    parseFloat(low),
      close:  parseFloat(close),
      volume: parseInt(vol) || 0,
    });
    tsToIdx.set(ts.toISOString(), idx);  // use .toISOString() (has .000Z) to match interpreter entryTime
  }
}
console.log(`  Loaded ${allBars.length} bars in ${Date.now() - t_load}ms\n`);

// ── Extract a slice from allBars by date range ───────────────────────────────
function sliceBars(startDate, endDate) {
  const s = allBars.findIndex(b => b.timestamp >= startDate);
  if (s === -1) return [];
  let e = allBars.findIndex(b => b.timestamp > endDate);
  if (e === -1) e = allBars.length;
  return allBars.slice(s, e);
}

// ── Run Pine for a window, return trades with full-dataset entry indices ──────
function collectTrades(label, startDate, endDate) {
  const bars = sliceBars(startDate, endDate);
  if (bars.length === 0) { console.log(`[${label}] no bars`); return []; }

  console.log(`  Running Pine for [${label}] (${bars.length} bars)...`);
  const t0 = Date.now();
  const interp = new Interpreter();
  const result = interp.execute(code, bars, {
    inputs: { 'Enable Debug Logs': false, 'Trade Longs': true, 'Trade Shorts': false }
  });
  const ms = Date.now() - t0;
  const trades = result.performance?.trades || [];
  console.log(`    ${trades.length} trades in ${ms}ms`);

  // Annotate each trade with its full-dataset index
  return trades.map(t => {
    const entryISO = t.entryTime instanceof Date ? t.entryTime.toISOString() : new Date(t.entryTime).toISOString();
    const fullIdx  = tsToIdx.get(entryISO) ?? -1;
    return { ...t, fullIdx };
  });
}

// ── Apply momentum filter to a trade list ────────────────────────────────────
// Returns { filtered trades, trades that had na lookback }
function applyMomentum(trades, lb, threshold) {
  return trades.filter(t => {
    if (t.fullIdx === -1) return true;  // unknown entry — let through
    const pastIdx = t.fullIdx - lb;
    if (pastIdx < 0) return true;  // no history yet — neutral, allow
    const pastClose = allBars[pastIdx].close;
    if (!pastClose || pastClose === 0) return true;
    const momPct = (allBars[t.fullIdx].close - pastClose) / pastClose * 100;
    if (t.direction === 'long')  return momPct > -threshold;   // allow long unless strongly bearish
    if (t.direction === 'short') return momPct < threshold;    // allow short unless strongly bullish
    return true;
  });
}

// Wait — the logic above is inverted. The momentum filter BLOCKS:
//   - Longs when bearish (momPct < -threshold)
//   - Shorts when bullish (momPct > threshold)
// So we ALLOW longs when momPct >= -threshold (not strongly bearish)
// Actually for Long-only: block long when momPct < -threshold
// Rethinking: _t_bear = close < close[N] by threshold → block longs
//             _t_bull = close > close[N] by threshold → block shorts (irrelevant for long-only)
// So: allow long only when NOT (_t_bear) = NOT (momPct < -threshold) = momPct >= -threshold
//     BUT the intent is to ONLY allow longs in uptrend, not neutral+uptrend.
//     Let's offer two modes:
//       'strict': only allow long when momPct > +threshold (must be bullish)
//       'loose': allow long when momPct > -threshold (block only when bearish)
function applyMomentumStrict(trades, lb, threshold) {
  // Strict: only allow Long if price is UP by threshold% vs lb bars ago
  return trades.filter(t => {
    if (t.direction !== 'long') return true;
    if (t.fullIdx === -1) return true;
    const pastIdx = t.fullIdx - lb;
    if (pastIdx < 0) return true;  // no history — neutral, allow
    const pastClose = allBars[pastIdx].close;
    if (!pastClose || pastClose === 0) return true;
    const momPct = (allBars[t.fullIdx].close - pastClose) / pastClose * 100;
    return momPct > threshold;  // only allow if up by threshold%
  });
}

function applyMomentumLoose(trades, lb, threshold) {
  // Loose: block Long only if price is DOWN by threshold% vs lb bars ago
  return trades.filter(t => {
    if (t.direction !== 'long') return true;
    if (t.fullIdx === -1) return true;
    const pastIdx = t.fullIdx - lb;
    if (pastIdx < 0) return true;
    const pastClose = allBars[pastIdx].close;
    if (!pastClose || pastClose === 0) return true;
    const momPct = (allBars[t.fullIdx].close - pastClose) / pastClose * 100;
    return momPct > -threshold;  // allow unless price is down by threshold%
  });
}

// ── Compute PF/WR from a trade list ──────────────────────────────────────────
function calcPF(trades) {
  if (trades.length === 0) return { pf: 0, n: 0, wr: 0 };
  const wins  = trades.filter(t => t.pnl > 0);
  const gross_win  = wins.reduce((s, t) => s + t.pnl, 0);
  const gross_loss = Math.abs(trades.filter(t => t.pnl <= 0).reduce((s, t) => s + t.pnl, 0));
  const pf = gross_loss > 0 ? gross_win / gross_loss : (gross_win > 0 ? Infinity : 0);
  return { pf, n: trades.length, wr: wins.length / trades.length * 100 };
}

function fmtR(r) {
  if (!r || r.n === 0) return '–/0'.padEnd(10);
  const pf = r.pf === Infinity ? '∞' : r.pf.toFixed(2);
  return `${pf}/${r.n}`.padEnd(10);
}

// ── Key test windows ──────────────────────────────────────────────────────────
const WINDOWS = [
  { label: 'Feb26',  start: new Date('2026-02-01T00:00:00Z'), end: new Date('2026-03-01T00:00:00Z'), note: '(-15%)' },
  { label: 'Mar25',  start: new Date('2025-03-01T00:00:00Z'), end: new Date('2025-04-01T00:00:00Z'), note: '(flat)' },
  { label: 'Dec25',  start: new Date('2025-12-01T00:00:00Z'), end: new Date('2026-01-01T00:00:00Z'), note: '(-2%)' },
  { label: 'Nov25',  start: new Date('2025-11-01T00:00:00Z'), end: new Date('2025-12-01T00:00:00Z'), note: '(bull)' },
  { label: 'Apr25',  start: new Date('2025-04-01T00:00:00Z'), end: new Date('2025-05-01T00:00:00Z'), note: '(+14%)' },
  { label: 'Mar26',  start: new Date('2026-03-01T00:00:00Z'), end: new Date('2026-04-01T00:00:00Z'), note: '(+3%)' },
];

// ── Step 1: Collect baseline trades per window ────────────────────────────────
console.log('=== Phase 1: Collecting baseline trades per window ===\n');
const windowTrades = {};
for (const w of WINDOWS) {
  windowTrades[w.label] = await (async () => collectTrades(w.label, w.start, w.end))();
}

// ── Step 2: Sweep momentum configs ───────────────────────────────────────────
const LB_DAYS = [1, 3, 7, 14];  // days
const THRESHOLDS = [1, 2, 3, 5]; // %

const colW = 11;
const headers = WINDOWS.map(w => `${w.label}${w.note}`.padEnd(colW)).join('');

console.log('\n=== Phase 2: Momentum filter sweep (PF/N) ===\n');
console.log('=== STRICT mode (only allow Long if price UP by threshold% vs N days ago) ===\n');
console.log('Config'.padEnd(30) + headers);
console.log('─'.repeat(30 + WINDOWS.length * colW));

// Baseline (no filter)
{
  let row = 'No filter (baseline)'.padEnd(30);
  for (const w of WINDOWS) {
    const r = calcPF(windowTrades[w.label]);
    row += fmtR(r);
  }
  console.log(row);
}

for (const days of LB_DAYS) {
  const lb = days * 24 * 60;
  for (const thr of THRESHOLDS) {
    let row = `LB=${days}d thr=${thr}%`.padEnd(30);
    for (const w of WINDOWS) {
      const filtered = applyMomentumStrict(windowTrades[w.label], lb, thr);
      const r = calcPF(filtered);
      row += fmtR(r);
    }
    console.log(row);
  }
}

console.log('\n=== LOOSE mode (block Long only if price DOWN by threshold% vs N days ago) ===\n');
console.log('Config'.padEnd(30) + headers);
console.log('─'.repeat(30 + WINDOWS.length * colW));

// Baseline again
{
  let row = 'No filter (baseline)'.padEnd(30);
  for (const w of WINDOWS) {
    const r = calcPF(windowTrades[w.label]);
    row += fmtR(r);
  }
  console.log(row);
}

for (const days of LB_DAYS) {
  const lb = days * 24 * 60;
  for (const thr of THRESHOLDS) {
    let row = `LB=${days}d thr=${thr}%`.padEnd(30);
    for (const w of WINDOWS) {
      const filtered = applyMomentumLoose(windowTrades[w.label], lb, thr);
      const r = calcPF(filtered);
      row += fmtR(r);
    }
    console.log(row);
  }
}

console.log('\n');
console.log('Goal: Reduce Feb26 N (baseline=73) with minimal impact on Nov25 N (baseline=17).');
console.log('Best config: lowest Feb26 N + Nov25 N still >= 10 + overall PF improvement.');
