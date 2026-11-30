/**
 * XAUUSD (Gold) backtest runner — calls tradingchart API at http://localhost:3000
 *
 * Usage:
 *   node scripts/backtests/run-xauusd-backtest.mjs                          # staged windows
 *   node scripts/backtests/run-xauusd-backtest.mjs 1wk-shock                # Apr 7-13 2025
 *   node scripts/backtests/run-xauusd-backtest.mjs 1wk-trend                # May 19-25 2025
 *   node scripts/backtests/run-xauusd-backtest.mjs 1wk-range                # Jun 23-29 2025
 *   node scripts/backtests/run-xauusd-backtest.mjs 2wk                      # Apr 1-14 2025
 *   node scripts/backtests/run-xauusd-backtest.mjs 6mo                      # Apr-Sep 2025
 *   node scripts/backtests/run-xauusd-backtest.mjs 1yr                      # full dataset
 *   node scripts/backtests/run-xauusd-backtest.mjs 2025-05-01 2025-05-07    # custom range
 *   ... --script /abs/path/script.pine
 *   ... --input "Min Consolidation Bars Before Breakout=3; Min Breakout Distance (%)=0.10"
 */
import { parseArgs, runPresetOrRange } from './lib/api-runner.mjs';

const DEFAULT_SCRIPT = '/home/herbert/signal-algo-trade/signal-api/strategy/XAUUSD_v2026-05-22-recalibrated.pine';
const { inputs, rest, scriptPath } = parseArgs(process.argv.slice(2), DEFAULT_SCRIPT);

await runPresetOrRange({ symbol: 'XAUUSD', args: rest, scriptPath, inputs });
