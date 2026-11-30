/**
 * Direction-split backtest — runs the LIVE production pine for an instrument
 * across a date window, then separates longs vs shorts to see which side
 * carries (or destroys) the edge.
 *
 * Used to settle the open decision: are BTCUSD shorts negative-expectancy,
 * and how does XAUUSD behave over a full year on the live config?
 *
 * Usage:
 *   node scripts/backtest-direction-split.mjs <SYMBOL> <START> <END>
 *   node scripts/backtest-direction-split.mjs BTCUSD  2025-06-01 2026-06-01
 *   node scripts/backtest-direction-split.mjs XAUUSD  2025-06-01 2026-06-01
 */
import { readFileSync } from 'fs';
import { Interpreter } from '/home/herbert/tradingchart/server/pine/interpreter.js';

const [, , SYMBOL, START, END] = process.argv;
if (!SYMBOL || !START || !END) {
  console.error('Usage: node backtest-direction-split.mjs <SYMBOL> <START-YYYY-MM-DD> <END-YYYY-MM-DD>');
  process.exit(1);
}

// Map symbol -> {csv, script}
const CFG = {
  BTCUSD: {
    csv: '/home/herbert/signal-algo-trade/Bitcoin_vs_US_Dollar_GMT+0_NO-DST_M1.csv',
    script: '/home/herbert/signal-algo-trade/signal-api/strategy/BTCUSD_v2026-05-28-h1.pine',
  },
  XAUUSD: {
    csv: '/home/herbert/signal-algo-trade/XAUUSD_GMT+0_NO-DST_M1.csv',
    script: '/home/herbert/signal-algo-trade/signal-api/strategy/XAUUSD_v2026-05-22-recalibrated.pine',
  },
};
const cfg = CFG[SYMBOL];
if (!cfg) {
  console.error(`No config for symbol ${SYMBOL}. Known: ${Object.keys(CFG).join(', ')}`);
  process.exit(1);
}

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
    allBars.push({
      timestamp: ts,
      open: parseFloat(open),
      high: parseFloat(high),
      low: parseFloat(low),
      close: parseFloat(close),
      volume: parseInt(vol) || 0,
    });
  }
}
process.stderr.write(`${allBars.length} bars loaded\n`);

function sliceBars(startDate, endDate) {
  const s = allBars.findIndex(b => b.timestamp >= startDate);
  if (s === -1) return [];
  let e = allBars.findIndex(b => b.timestamp > endDate);
  if (e === -1) e = allBars.length;
  return allBars.slice(s, e);
}

const code = readFileSync(cfg.script, 'utf-8');

function summarize(trades) {
  if (!trades || trades.length === 0) {
    return { n: 0, wins: 0, wr: null, pf: null, net: 0 };
  }
  let wins = 0, grossWin = 0, grossLoss = 0, net = 0;
  for (const t of trades) {
    const pnl = typeof t.pnl === 'number' ? t.pnl : (t.netProfit ?? t.profit ?? 0);
    net += pnl;
    if (pnl >= 0) { wins++; grossWin += pnl; } else { grossLoss += -pnl; }
  }
  const wr = (wins / trades.length) * 100;
  const pf = grossLoss === 0 ? Infinity : grossWin / grossLoss;
  return { n: trades.length, wins, wr, pf, net };
}

function runWindow(label, startDate, endDate) {
  const bars = sliceBars(new Date(startDate + 'T00:00:00Z'), new Date(endDate + 'T00:00:00Z'));
  if (bars.length === 0) {
    console.error(`  [${label}] no bars in window`);
    return null;
  }
  process.stderr.write(`  [${label}] ${bars.length} bars... `);
  const t0 = Date.now();
  const result = new Interpreter().execute(code, bars, {
    inputs: { 'Enable Debug Logs': false }
  });
  process.stderr.write(`${Date.now() - t0}ms\n`);

  const p = result.performance;
  if (!p) {
    console.error(`  [${label}] no performance object`);
    return null;
  }
  const trades = p.trades || [];
  const longs = trades.filter(t => t.direction === 'long');
  const shorts = trades.filter(t => t.direction === 'short');
  const all = summarize(trades);
  const ls = summarize(longs);
  const ss = summarize(shorts);
  return { label, bars: bars.length, all, longs: ls, shorts: ss,
           maxDD: p.maxDrawdown, avgTrade: trades.length ? (all.net / trades.length) : null };
}

function fmt(v, d = 2) {
  if (v == null) return '–';
  if (v === Infinity) return '∞';
  return Number(v).toFixed(d);
}
function wrStr(s) { return s.n === 0 ? '–' : fmt(s.wr, 1) + '%'; }
function pfStr(s) { return s.n === 0 ? '–' : fmt(s.pf, 2); }
function netStr(s) { return s.n === 0 ? '–' : (s.net >= 0 ? '+' : '') + fmt(s.net, 1); }

// Full window first
console.log(`\n=== ${SYMBOL} — Direction-Split Backtest (LIVE config) ===`);
console.log(`Window: ${START} → ${END}\n`);

const full = runWindow('FULL', START, END);

// Header per CLAUDE.md Performance Reporting Protocol
console.log('| Window | Bars | Trades(N) | WR All | WR L/S | PF All | PF L | PF S | Net All | Net L | Net S | Max DD | Avg Trade |');
console.log('|--------|------|-----------|--------|--------|--------|------|------|---------|-------|-------|--------|-----------|');
if (full) {
  const f = full;
  const wrLS = `${f.longs.n === 0 ? '–' : fmt(f.longs.wr, 0)}/${f.shorts.n === 0 ? '–' : fmt(f.shorts.wr, 0)}`;
  console.log(`| ${f.label} | ${f.bars} | ${f.all.n} | ${wrStr(f.all)} | ${wrLS} | ${pfStr(f.all)} | ${pfStr(f.longs)} | ${pfStr(f.shorts)} | ${netStr(f.all)} | ${netStr(f.longs)} | ${netStr(f.shorts)} | ${fmt(f.maxDD, 2)} | ${f.avgTrade == null ? '–' : fmt(f.avgTrade, 2)} |`);
}

// Direction breakdown detail
if (full) {
  console.log(`\n--- Direction breakdown ---`);
  console.log(`Longs : N=${full.longs.n}  WR=${wrStr(full.longs)}  PF=${pfStr(full.longs)}  Net=${netStr(full.longs)}  Wins=${full.longs.wins}`);
  console.log(`Shorts: N=${full.shorts.n}  WR=${wrStr(full.shorts)}  PF=${pfStr(full.shorts)}  Net=${netStr(full.shorts)}  Wins=${full.shorts.wins}`);
  console.log(`\nVerdict:`);
  if (full.shorts.n > 0 && full.longs.n > 0) {
    if (full.shorts.pf != null && full.shorts.pf < 0.8 && full.longs.pf > full.shorts.pf) {
      console.log(`  SHORTS are dragging: PF ${fmt(full.shorts.pf, 2)} vs longs PF ${fmt(full.longs.pf, 2)}, net ${netStr(full.shorts)}.`);
      console.log(`  Disabling shorts would lift all-PF from ${pfStr(full.all)} toward ${pfStr(full.longs)} and remove ${fmt(full.shorts.net, 1)} of drag.`);
    } else if (full.shorts.pf >= 1.0) {
      console.log(`  Shorts are profitable (PF ${fmt(full.shorts.pf, 2)}). Keep them.`);
    } else {
      console.log(`  Shorts marginal (PF ${fmt(full.shorts.pf, 2)}). Inconclusive.`);
    }
  } else if (full.shorts.n === 0) {
    console.log(`  No shorts in config (long-only).`);
  }
}
