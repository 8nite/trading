/**
 * BTCUSD H1 Trend backtest runner
 * Usage: node run-btc-trend-h1.mjs <from> <to> [--input "Name=Value"]
 */
import { parseArgs, runBacktest, printResults } from './lib/api-runner.mjs';

const DEFAULT_SCRIPT = '/home/herbert/signal-algo-trade/releases/pine/research-2026-04-25-btcusd-trend-h1/tradingview-script.pine';
const { inputs, rest, scriptPath } = parseArgs(process.argv.slice(2), DEFAULT_SCRIPT);

if (rest.length >= 2) {
  const [from, to] = rest;
  const data = await runBacktest({ symbol: 'BTCUSDH1', from, to, scriptPath, inputs, warmupBars: 500 });
  printResults(`${from}→${to}`, data);
} else {
  console.error('Usage: node run-btc-trend-h1.mjs <from-date> <to-date>');
  process.exit(1);
}
