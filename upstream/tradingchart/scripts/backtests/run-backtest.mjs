/**
 * Universal backtest runner — calls tradingchart API at http://localhost:3000
 * Replaces the old direct MongoDB+interpreter runner.
 *
 * Usage:
 *   node scripts/backtests/run-backtest.mjs --symbol XAUUSD 1wk-shock --script /abs/path/script.pine
 *   node scripts/backtests/run-backtest.mjs --symbol BTCUSD 2025-04-07 2025-04-13 --script /abs/path/script.pine
 *   node scripts/backtests/run-backtest.mjs --symbol USA500 2wk --input "Min Consolidation Bars Before Breakout=3"
 *
 * Available symbols: curl http://localhost:3000/api/backtest/symbols
 */
import { parseArgs, runPresetOrRange } from './lib/api-runner.mjs';

const argv   = process.argv.slice(2);
const symIdx = argv.indexOf('--symbol');

if (symIdx === -1) {
  console.error('Usage: run-backtest.mjs --symbol <SYMBOL> [preset|date-range] [--script path] [--input "K=V"]');
  console.error('');
  console.error('Symbols with CSV data: XAUUSD, BTCUSD, USA500, USDINDEX, WTI');
  console.error('Presets: 1wk-shock, 1wk-trend, 1wk-range, 2wk, 1mo, 3mo, 6mo, 1yr');
  process.exit(1);
}

const symbol = argv[symIdx + 1];
const rest2  = argv.filter((_, i) => i !== symIdx && i !== symIdx + 1);
const { inputs, rest, scriptPath, timeframe } = parseArgs(rest2, null);

if (!scriptPath) {
  console.error('--script <path> is required');
  process.exit(1);
}

await runPresetOrRange({ symbol, args: rest, scriptPath, inputs, timeframe });
