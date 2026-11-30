/**
 * CSV-based backtest runner for XAUUSD (Gold) 1-minute data.
 */
import { readFileSync, existsSync } from 'fs';
import { Interpreter } from '/home/herbert/tradingchart/server/pine/interpreter.js';

const CSV_PATH    = '/home/herbert/signal-algo-trade/XAUUSD_GMT+0_NO-DST_M1.csv';
const DEFAULT_SCRIPT_PATH = '/home/herbert/signal-algo-trade/signal-api/strategy/XAUUSD_v2026-03-25-best.pine';

function parseInputValue(raw) {
  if (raw === 'true') return true;
  if (raw === 'false') return false;
  if (raw === '') return '';
  const asNumber = Number(raw);
  return Number.isNaN(asNumber) ? raw : asNumber;
}

function parseInputOverrides(args) {
  const inputs = {};
  const rest = [];
  let scriptPath = DEFAULT_SCRIPT_PATH;

  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    if (arg === '--script') {
      const next = args[i + 1];
      if (!next) throw new Error('Missing script path');
      scriptPath = next;
      i += 1;
      continue;
    }
    if (arg === '--input') {
      const pairRaw = args[i + 1];
      if (!pairRaw) throw new Error('Missing input pairs');
      for (const chunk of pairRaw.split(';')) {
        const pair = chunk.trim();
        if (!pair) continue;
        const eq = pair.indexOf('=');
        if (eq === -1) throw new Error(`Expected --input "Name=Value", got "${pair}"`);
        const name = pair.slice(0, eq).trim();
        const value = pair.slice(eq + 1).trim();
        inputs[name] = parseInputValue(value);
      }
      i += 1;
      continue;
    }
    rest.push(arg);
  }

  return { inputs, rest, scriptPath };
}

function loadCSV(startDate, endDate) {
  if (!existsSync(CSV_PATH)) throw new Error(`CSV not found: ${CSV_PATH}`);
  const text = readFileSync(CSV_PATH, 'utf-8');
  const lines = text.trim().split('\n');
  const bars = [];
  
  // Date,Time,Open,High,Low,Close,Tick volume
  for (let i = 1; i < lines.length; i++) {
    const parts = lines[i].split(',');
    if (parts.length < 6) continue;
    
    // 2025.03.02,23:00:00
    const ts = new Date(parts[0].replace(/\./g, '-') + 'T' + parts[1] + 'Z');
    if (ts < startDate) continue;
    if (ts > endDate) break;
    
    bars.push({
      timestamp: ts,
      open:  parseFloat(parts[2]),
      high:  parseFloat(parts[3]),
      low:   parseFloat(parts[4]),
      close: parseFloat(parts[5]),
      volume: parseFloat(parts[6]),
      pointSize: 0.01,
      digits: 2
    });
  }
  return bars;
}

function fmt(n, d=2) {
  if (n === undefined || n === null || isNaN(n)) return '0.00';
  return n.toFixed(d);
}

function printResults(label, barCount, perf, ms) {
  const tCount = perf.totalTrades || 0;
  const tWR = (perf.winRate || 0);
  const tPF = perf.profitFactor || 0;
  const tNet = perf.netProfit || 0;

  const lCount = perf.longTrades || 0;
  const lWins  = perf.longWins || 0;
  const lWR    = lCount > 0 ? (lWins / lCount * 100) : 0;
  
  const sCount = perf.shortTrades || 0;
  const sWins  = perf.shortWins || 0;
  const sWR    = sCount > 0 ? (sWins / sCount * 100) : 0;

  // Estimate long/short P&L and PF (not directly in the object but we can show counts)
  console.log(`
┌─────────────────────────────────────────────────────────┐
│  ${label.padEnd(50)} │
├─────────────────────────────────────────────────────────┤
│  Bars       : ${String(barCount).padEnd(12)} Time : ${String(ms).padEnd(8)}ms             │
│  Trades     : ${String(tCount).padEnd(12)} WR   : ${fmt(tWR,1).padEnd(6)}%               │
│  Net P&L    : ${fmt(tNet,2).padEnd(12)} PF   : ${fmt(tPF,3).padEnd(8)}              │
├─────────────────────────────────────────────────────────┤
│  LONG  N=${String(lCount).padEnd(5)}     WR=${fmt(lWR,1).padEnd(5)}%  (Wins: ${lWins})             │
│  SHORT N=${String(sCount).padEnd(5)}     WR=${fmt(sWR,1).padEnd(5)}%  (Wins: ${sWins})             │
└─────────────────────────────────────────────────────────┘`);
}

function runWindow(label, startDate, endDate, inputs = {}, code) {
  const bars = loadCSV(startDate, endDate);
  if (bars.length === 0) {
    console.log(`[${label}] ⚠  No bars in range`);
    return;
  }
  const dateRange = `${bars[0].timestamp.toISOString().slice(0,10)} → ${bars[bars.length-1].timestamp.toISOString().slice(0,10)}`;
  console.log(`\nRunning [${label}] ${dateRange} (${bars.length} bars)...`);

  const interp = new Interpreter();
  const t0 = Date.now();
  const result = interp.execute(code, bars, { inputs: { 'Enable Debug Logs': true, ...inputs } });
  const ms = Date.now() - t0;

  if (result.logs && result.logs.length > 0) {
    console.log('\n--- Pine Logs ---');
    result.logs.slice(-20).forEach(l => console.log(l));
    console.log('-----------------\n');
  }

  console.log('\n--- Performance ---');
  console.log(JSON.stringify(result.performance, null, 2));
  console.log('-------------------\n');

  printResults(`${label}  ${dateRange}`, bars.length, result.performance, ms);
}

const rawArgs = process.argv.slice(2);
const { inputs, rest: args, scriptPath } = parseInputOverrides(rawArgs);
const code = readFileSync(scriptPath, 'utf-8');

if (args.length === 2) {
  runWindow(`${args[0]}→${args[1]}`, new Date(args[0]+'T00:00:00Z'), new Date(args[1]+'T00:00:00Z'), inputs, code);
} else {
  console.log('Usage: node scripts/run-xau-backtest.mjs YYYY-MM-DD YYYY-MM-DD [--input "Name=Value"] [--script path]');
}
