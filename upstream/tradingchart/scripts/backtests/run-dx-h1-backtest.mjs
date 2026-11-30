/**
 * DXUSD H1 backtest runner
 * Usage: node scripts/backtests/run-dx-h1-backtest.mjs <from> <to> [--script path] [--input "Name=Value"]
 */
import { parseArgs, runBacktest, printResults } from './lib/api-runner.mjs';

const DEFAULT_SCRIPT = '/home/herbert/signal-algo-trade/releases/pine/research-2026-04-25-btcusd-h1/tradingview-script.pine';
const { inputs, rest, scriptPath } = parseArgs(process.argv.slice(2), DEFAULT_SCRIPT);

if (rest.length >= 2) {
  const [from, to] = rest;
  const data = await runBacktest({ symbol: 'USDINDEXH1', from, to, scriptPath, inputs, warmupBars: 500 });
  printResults(`${from}→${to}`, data);
} else {
  console.error('Usage: node run-dx-h1-backtest.mjs <from-date> <to-date>');
  process.exit(1);
}
