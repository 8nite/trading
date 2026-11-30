/**
 * WTI (Oil) backtest runner — calls tradingchart API at http://localhost:3000
 *
 * Usage:
 *   node scripts/backtests/run-wti-backtest.mjs                             # staged windows
 *   node scripts/backtests/run-wti-backtest.mjs 1wk-shock                   # Apr 7-13 2025
 *   node scripts/backtests/run-wti-backtest.mjs 2wk                         # Apr 1-14 2025
 *   node scripts/backtests/run-wti-backtest.mjs 1yr                         # full dataset
 *   node scripts/backtests/run-wti-backtest.mjs 2025-04-07 2025-04-13       # custom range
 *   ... --script /abs/path/script.pine
 *   ... --input "Min Consolidation Bars Before Breakout=3"
 */
import { parseArgs, runPresetOrRange } from './lib/api-runner.mjs';

const DEFAULT_SCRIPT = '/home/herbert/signal-algo-trade/signal-api/strategy/WTI_v2026-04-02-placeholder.pine';
const { inputs, rest, scriptPath } = parseArgs(process.argv.slice(2), DEFAULT_SCRIPT);

await runPresetOrRange({ symbol: 'WTI', args: rest, scriptPath, inputs });
