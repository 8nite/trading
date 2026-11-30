/**
 * BTCUSD H1 backtest runner
 * Usage: node scripts/backtests/run-btc-h1-backtest.mjs 2025-03-01 2026-04-24 --script /path/to/script.pine
 */
import { parseArgs, runBacktest, printResults } from './lib/api-runner.mjs';

const DEFAULT_SCRIPT = '/home/herbert/signal-algo-trade/releases/pine/research-2026-04-25-btcusd-h1/tradingview-script.pine';
const { inputs, rest, scriptPath } = parseArgs(process.argv.slice(2), DEFAULT_SCRIPT);

if (rest.length >= 2) {
  const [from, to] = rest;
  const data = await runBacktest({ symbol: 'BTCUSDH1', from, to, scriptPath, inputs, warmupBars: 500 });
  printResults(`${from}→${to}`, data);
} else {
  console.error('Usage: node run-btc-h1-backtest.mjs <from-date> <to-date> [--script path] [--input "Name=Value" ]');
  process.exit(1);
}
