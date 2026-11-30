#!/usr/bin/env node

import { readFileSync } from 'fs';
import { Interpreter } from '/home/herbert/tradingchart/server/pine/interpreter.js';

const CSV_PATH = '/home/herbert/signal-algo-trade/Bitcoin_vs_US_Dollar_GMT+0_NO-DST_M1.csv';
const DEFAULT_SCRIPT = '/home/herbert/signal-algo-trade/tradingview-script.pine';

function parseArgs(argv) {
  const out = {
    scriptPath: DEFAULT_SCRIPT,
    start: '2025-11-08',
    end: '2025-11-15',
    maxLogs: 80,
    inputs: {},
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--script') {
      out.scriptPath = argv[++i];
      continue;
    }
    if (arg === '--start') {
      out.start = argv[++i];
      continue;
    }
    if (arg === '--end') {
      out.end = argv[++i];
      continue;
    }
    if (arg === '--max-logs') {
      out.maxLogs = Number(argv[++i]) || out.maxLogs;
      continue;
    }
    if (arg === '--input') {
      const raw = argv[++i];
      for (const chunk of raw.split(';')) {
        const pair = chunk.trim();
        if (!pair) continue;
        const eq = pair.indexOf('=');
        if (eq === -1) {
          throw new Error(`Invalid --input override: ${pair}`);
        }
        const key = pair.slice(0, eq).trim();
        const value = pair.slice(eq + 1).trim();
        out.inputs[key] = parseInputValue(value);
      }
      continue;
    }
    throw new Error(`Unexpected arg: ${arg}`);
  }

  return out;
}

function parseInputValue(value) {
  if (/^(true|false)$/i.test(value)) return value.toLowerCase() === 'true';
  if (/^-?\d+(\.\d+)?$/.test(value)) return Number(value);
  return value;
}

function loadBars(start, end) {
  const text = readFileSync(CSV_PATH, 'utf8');
  const bars = [];
  const startTs = new Date(`${start}T00:00:00Z`);
  const endTs = new Date(`${end}T23:59:59Z`);

  for (const raw of text.split('\n').slice(1)) {
    const line = raw.trim();
    if (!line) continue;
    const [date, time, open, high, low, close, vol] = line.split(',');
    const ts = new Date(date.replace(/\./g, '-') + 'T' + time + 'Z');
    if (ts < startTs || ts > endTs) continue;
    bars.push({
      timestamp: ts,
      open: Number(open),
      high: Number(high),
      low: Number(low),
      close: Number(close),
      volume: parseInt(vol, 10) || 0,
    });
  }

  return bars;
}

function logType(message = '') {
  if (message.includes('ENTRY ')) return 'ENTRY';
  if (message.includes('EXIT ')) return 'EXIT';
  if (message.includes('TRIGGER ')) return 'TRIGGER';
  if (message.includes('BREAKOUT ')) return 'BREAKOUT';
  if (message.includes('SKIP ')) return 'SKIP';
  if (message.includes('FAKEOUT')) return 'FAKEOUT';
  if (message.includes('RETEST ')) return 'RETEST';
  if (message.includes('FALSE BREAKOUT')) return 'FALSE_BREAKOUT';
  return 'OTHER';
}

function shortMessage(message = '') {
  return message.replace(/\s+/g, ' ').trim();
}

function printSection(title) {
  console.log(`\n${title}`);
  console.log('-'.repeat(title.length));
}

function summarizeLogs(logs, maxLogs) {
  const interesting = logs
    .map((entry) => ({
      bar: entry.bar ?? entry.barIndex ?? '',
      type: logType(entry.message),
      level: entry.level ?? '',
      message: shortMessage(entry.message),
    }))
    .filter((entry) => entry.type !== 'OTHER');

  const counts = new Map();
  for (const entry of interesting) {
    counts.set(entry.type, (counts.get(entry.type) || 0) + 1);
  }

  printSection('Log Counts');
  for (const type of ['BREAKOUT', 'TRIGGER', 'ENTRY', 'EXIT', 'SKIP', 'FAKEOUT', 'RETEST', 'FALSE_BREAKOUT']) {
    console.log(`${type.padEnd(15)} ${counts.get(type) || 0}`);
  }

  printSection(`Interesting Logs (last ${Math.min(maxLogs, interesting.length)})`);
  for (const entry of interesting.slice(-maxLogs)) {
    console.log(`[bar ${entry.bar}] ${entry.type.padEnd(13)} ${entry.message}`);
  }

  const keyFlow = interesting.filter((entry) =>
    ['BREAKOUT', 'TRIGGER', 'ENTRY', 'EXIT', 'FAKEOUT', 'FALSE_BREAKOUT'].includes(entry.type)
  );
  printSection('Trade Flow Logs');
  for (const entry of keyFlow) {
    console.log(`[bar ${entry.bar}] ${entry.type.padEnd(13)} ${entry.message}`);
  }
}

function summarizeTrades(trades = []) {
  printSection(`Trades (${trades.length})`);
  if (trades.length === 0) {
    console.log('No executed trades.');
    return;
  }

  for (const [idx, trade] of trades.entries()) {
    const entryTime = trade.entryTime || trade.entry_time || '';
    const exitTime = trade.exitTime || trade.exit_time || '';
    const direction = trade.direction || '';
    const entry = trade.entryPrice ?? trade.entry_price ?? '';
    const exit = trade.exitPrice ?? trade.exit_price ?? '';
    const pnl = trade.pnl ?? '';
    const bars = trade.barsInTrade ?? trade.bars_in_trade ?? '';
    const reason = trade.exitReason || trade.exit_reason || '';
    console.log(
      `${idx + 1}. ${direction} entry=${entry} exit=${exit} pnl=${pnl} bars=${bars} reason=${reason} ` +
      `entryTime=${entryTime} exitTime=${exitTime}`
    );
  }
}

function summarizePerformance(perf) {
  printSection('Performance');
  if (!perf) {
    console.log('No performance object returned.');
    return;
  }
  console.log(`Trades       ${perf.totalTrades}`);
  console.log(`Win rate     ${perf.winRate}`);
  console.log(`ProfitFactor ${perf.profitFactor}`);
  console.log(`Net Profit   ${perf.netProfit}`);
  console.log(`Max DD       ${perf.maxDrawdownPercent}`);
}

const args = parseArgs(process.argv.slice(2));
const bars = loadBars(args.start, args.end);
const code = readFileSync(args.scriptPath, 'utf8');

console.log(`Script: ${args.scriptPath}`);
console.log(`Window: ${args.start} to ${args.end}`);
console.log(`Bars  : ${bars.length}`);

const result = new Interpreter().execute(code, bars, {
  inputs: { 'Enable Debug Logs': true, ...args.inputs },
});

summarizePerformance(result.performance);
summarizeTrades(result.performance?.trades || []);
summarizeLogs(result.logs || [], args.maxLogs);
