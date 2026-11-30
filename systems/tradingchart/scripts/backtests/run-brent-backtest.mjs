/**
 * BRENT (Brent Crude Oil) backtest runner
 * Usage: node run-brent-backtest.mjs <from> <to> [--script path] [--input "Name=Value"]
 */
import { parseArgs, runBacktest, printResults, PRESETS } from './lib/api-runner.mjs';

const DEFAULT_SCRIPT = '/home/herbert/signal-algo-trade/releases/pine/DXUSD/v2026-03-26-initial/tradingview-script.pine';
const { inputs, rest, scriptPath } = parseArgs(process.argv.slice(2), DEFAULT_SCRIPT);

if (rest.length >= 2) {
  const [from, to] = rest;
  const data = await runBacktest({ symbol: 'BRENT', from, to, scriptPath, inputs, warmupBars: 5000 });
  printResults(`${from}→${to}`, data);
} else if (PRESETS[rest[0]]) {
  const [from, to] = PRESETS[rest[0]];
  const data = await runBacktest({ symbol: 'BRENT', from, to, scriptPath, inputs, warmupBars: 5000 });
  printResults(rest[0], data);
} else {
  console.error('Usage: node run-brent-backtest.mjs <from> <to> [--script path]');
  process.exit(1);
}
