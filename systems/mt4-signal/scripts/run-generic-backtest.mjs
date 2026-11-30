/**
 * Generic CSV-based Pine strategy backtest runner.
 */
import { readFileSync, existsSync } from 'fs';
import { Interpreter } from '/home/herbert/tradingchart/server/pine/interpreter.js';

function parseInputValue(raw) {
  if (raw === 'true') return true;
  if (raw === 'false') return false;
  if (raw === '') return '';
  const asNumber = Number(raw);
  return Number.isNaN(asNumber) ? raw : asNumber;
}

function parseArgs(args) {
  const options = {
    csv: null,
    script: null,
    inputs: {},
    start: null,
    end: null,
  };

  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    if (arg === '--csv') {
      options.csv = args[++i];
    } else if (arg === '--script') {
      options.script = args[++i];
    } else if (arg === '--input') {
      const pairRaw = args[++i];
      for (const chunk of pairRaw.split(';')) {
        const pair = chunk.trim();
        if (!pair) continue;
        const eq = pair.indexOf('=');
        if (eq !== -1) {
          options.inputs[pair.slice(0, eq).trim()] = parseInputValue(pair.slice(eq + 1).trim());
        }
      }
    } else if (!options.start) {
      options.start = arg;
    } else if (!options.end) {
      options.end = arg;
    }
  }
  return options;
}

function loadCSV(csvPath, startDate, endDate) {
  if (!existsSync(csvPath)) throw new Error(`CSV not found: ${csvPath}`);
  const text = readFileSync(csvPath, 'utf-8');
  const lines = text.trim().split('\n');
  const bars = [];
  
  for (let i = 1; i < lines.length; i++) {
    const parts = lines[i].split(',');
    if (parts.length < 6) continue;
    
    const ts = new Date(parts[0].replace(/\./g, '-') + 'T' + parts[1] + 'Z');
    if (startDate && ts < startDate) continue;
    if (endDate && ts > endDate) break;
    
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
  const sCount = perf.shortTrades || 0;

  console.log(`
┌─────────────────────────────────────────────────────────┐
│  ${label.padEnd(50)} │
├─────────────────────────────────────────────────────────┤
│  Bars       : ${String(barCount).padEnd(12)} Time : ${String(ms).padEnd(8)}ms             │
│  Trades     : ${String(tCount).padEnd(12)} WR   : ${fmt(tWR,1).padEnd(6)}%               │
│  Net P&L    : ${fmt(tNet,2).padEnd(12)} PF   : ${fmt(tPF,3).padEnd(8)}              │
├─────────────────────────────────────────────────────────┤
│  LONG  N=${String(lCount).padEnd(5)}     SHORT N=${String(sCount).padEnd(5)}                         │
└─────────────────────────────────────────────────────────┘`);
}

async function run() {
  const options = parseArgs(process.argv.slice(2));
  if (!options.csv || !options.script || !options.start || !options.end) {
    console.log('Usage: node scripts/run-generic-backtest.mjs YYYY-MM-DD YYYY-MM-DD --csv path --script path [--input "Name=Value;..."]');
    process.exit(1);
  }

  const bars = loadCSV(options.csv, new Date(options.start+'T00:00:00Z'), new Date(options.end+'T00:00:00Z'));
  if (bars.length === 0) {
    console.log('⚠ No bars in range');
    return;
  }

  const code = readFileSync(options.script, 'utf-8');
  const interp = new Interpreter();
  const t0 = Date.now();
  const result = interp.execute(code, bars, { inputs: { 'Enable Debug Logs': false, ...options.inputs } });
  const ms = Date.now() - t0;

  printResults(`${options.start} to ${options.end}`, bars.length, result.performance, ms);
}

run().catch(console.error);
