import { readFileSync } from 'fs';
import { MongoClient } from 'mongodb';
import { Interpreter } from '../../server/pine/interpreter.js';
import dotenv from 'dotenv';
dotenv.config();

const code = readFileSync('/home/herbert/signal-algo-trade/tradingview-script.pine', 'utf-8');

async function fetchBars() {
  const client = new MongoClient(process.env.MONGODB_URI);
  await client.connect();
  const db = client.db(process.env.MONGODB_DB || 'tradingchart');
  let bars = await db.collection('ohlc_data')
    .find({ instrument: 'XAUUSD' }).sort({ timestamp: 1 })
    .project({ _id: 0, instrument: 0 }).toArray();
  await client.close();
  return bars.slice(bars.length - 5000);
}

const bars = await fetchBars();
console.log(`Running sweep on ${bars.length} bars…\n`);

// Base: no session filter (XAUUSD is 24h, default '0935-1600' blocks most bars)
const noSession = { 'Trading Session (ET)': '' };

const configs = [
  { label: 'NoSess Default',               inputs: { ...noSession } },
  { label: 'NoSess LB=100',                inputs: { ...noSession, 'Lookback Bars (N)': 100 } },
  { label: 'NoSess LB=200',                inputs: { ...noSession, 'Lookback Bars (N)': 200 } },
  { label: 'NoSess MinSig=10',             inputs: { ...noSession, 'Min Zone Strength': 10 } },
  { label: 'NoSess MinSig=15',             inputs: { ...noSession, 'Min Zone Strength': 15 } },
  { label: 'NoSess LB=100+MS=10',          inputs: { ...noSession, 'Lookback Bars (N)': 100, 'Min Zone Strength': 10 } },
  { label: 'NoSess LB=100+MS=15',          inputs: { ...noSession, 'Lookback Bars (N)': 100, 'Min Zone Strength': 15 } },
  { label: 'NoSess LB=200+MS=10',          inputs: { ...noSession, 'Lookback Bars (N)': 200, 'Min Zone Strength': 10 } },
  { label: 'NoSess LB=200+MS=15',          inputs: { ...noSession, 'Lookback Bars (N)': 200, 'Min Zone Strength': 15 } },
  { label: 'NoSess LB=100+MS=10+SL=15',    inputs: { ...noSession, 'Lookback Bars (N)': 100, 'Min Zone Strength': 10, 'Max Stop Loss (pts)': 15 } },
  { label: 'NoSess LB=100+MS=10+SL=20',    inputs: { ...noSession, 'Lookback Bars (N)': 100, 'Min Zone Strength': 10, 'Max Stop Loss (pts)': 20 } },
  { label: 'NoSess LB=100+MS=10+SL=30',    inputs: { ...noSession, 'Lookback Bars (N)': 100, 'Min Zone Strength': 10, 'Max Stop Loss (pts)': 30 } },
  // Gold session hours (London + NY overlap)
  { label: 'Sess 0700-1700',               inputs: { 'Trading Session (ET)': '0700-1700' } },
  { label: 'Sess 0700-1700 LB=100',        inputs: { 'Trading Session (ET)': '0700-1700', 'Lookback Bars (N)': 100 } },
  { label: 'Sess 0700-1700 MS=10',         inputs: { 'Trading Session (ET)': '0700-1700', 'Min Zone Strength': 10 } },
  { label: 'Sess 0800-1700 LB=100 MS=10',  inputs: { 'Trading Session (ET)': '0800-1700', 'Lookback Bars (N)': 100, 'Min Zone Strength': 10 } },
];

const noDebug = { 'Enable Debug Logs': false };

const results = [];
for (const cfg of configs) {
  const interp = new Interpreter();
  const r = interp.execute(code, bars, { inputs: { ...noDebug, ...cfg.inputs } });
  const p = r.performance;
  const pf = p?.profitFactor ?? 0;
  const wr = p?.winRate ?? 0;
  const trades = p?.totalTrades ?? 0;
  const net = p?.netProfit ?? 0;
  results.push({ label: cfg.label, pf, wr, trades, net });
}

results.sort((a, b) => b.pf - a.pf);
console.log('Label                              | PF     | WR%   | Trades | Net P&L');
console.log('─'.repeat(75));
for (const r of results) {
  const label = r.label.padEnd(34);
  const pf = r.pf.toFixed(3).padStart(6);
  const wr = r.wr.toFixed(1).padStart(5);
  const trades = String(r.trades).padStart(6);
  const net = r.net.toFixed(0).padStart(8);
  console.log(`${label} | ${pf} | ${wr} | ${trades} | ${net}`);
}
