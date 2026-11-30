/**
 * BTCUSD (Bitcoin) backtest runner — calls tradingchart API at http://localhost:3000
 *
 * Usage:
 *   node scripts/backtests/run-btc-backtest.mjs                             # staged windows
 *   node scripts/backtests/run-btc-backtest.mjs 1wk-shock                   # Apr 7-13 2025
 *   node scripts/backtests/run-btc-backtest.mjs 2wk                         # Apr 1-14 2025
 *   node scripts/backtests/run-btc-backtest.mjs 1mo                         # Apr 1-30 2025
 *   node scripts/backtests/run-btc-backtest.mjs 1yr                         # full dataset
 *   node scripts/backtests/run-btc-backtest.mjs 2025-04-07 2025-04-18       # custom range
 *   ... --script /abs/path/script.pine
 *   ... --input "Min Consolidation Bars Before Breakout=2; Confirmation Bars=3"
 */
import { parseArgs, runPresetOrRange } from './lib/api-runner.mjs';

const DEFAULT_SCRIPT = '/home/herbert/signal-algo-trade/releases/pine/BTCUSD/v2026-03-28-initial/tradingview-script.pine';
const { inputs, rest, scriptPath } = parseArgs(process.argv.slice(2), DEFAULT_SCRIPT);

await runPresetOrRange({ symbol: 'BTCUSD', args: rest, scriptPath, inputs });
