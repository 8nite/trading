/**
 * Generic CSV backtest runner — calls tradingchart API at http://localhost:3000
 * Accepts any symbol that has CSV data loaded.
 *
 * Usage:
 *   node scripts/backtests/run-csv-backtest.mjs --symbol XAUUSD 2025-04-07 2025-04-13 --script /abs/path/script.pine
 *   node scripts/backtests/run-csv-backtest.mjs --symbol BTCUSD 1wk-shock
 *   node scripts/backtests/run-csv-backtest.mjs --symbol USA500 2wk --input "Min Consolidation Bars Before Breakout=3"
 *
 * Available symbols: curl http://localhost:3000/api/backtest/symbols
 */
import { parseArgs, runPresetOrRange } from './lib/api-runner.mjs';

const argv = process.argv.slice(2);
const symIdx = argv.indexOf('--symbol');
if (symIdx === -1) {
  console.error('Usage: run-csv-backtest.mjs --symbol <SYMBOL> [date-range|preset] [--script path] [--input "K=V"]');
  process.exit(1);
}

const symbol = argv[symIdx + 1];
const rest2  = argv.filter((_, i) => i !== symIdx && i !== symIdx + 1);
const { inputs, rest, scriptPath } = parseArgs(rest2, null);

if (!scriptPath) {
  console.error('--script <path> is required for run-csv-backtest.mjs');
  process.exit(1);
}

await runPresetOrRange({ symbol, args: rest, scriptPath, inputs });
