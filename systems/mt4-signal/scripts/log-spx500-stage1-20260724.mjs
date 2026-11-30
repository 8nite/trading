// One-shot: append SPX500 Stage-1 smoke results to backtest-ledger.csv
// from already-collected run outputs (does NOT re-run backtests).
import { appendLedgerRow, buildRow, ensureLedger } from './backtest-ledger-lib.mjs';

const LEDGER = ensureLedger('/home/herbert/signal-algo-trade/backtest-ledger.csv');
const PINE = '/home/herbert/signal-algo-trade/releases/pine/SPX500/v2026-05-11-shorts-only/tradingview-script.pine';
const COMMON = {
  candidate_id: 'spx500-stage1-20260724',
  phase: 'stage-1-smoke',
  gate: '2-week N>=5 PF>=0.5',
  instrument: 'SPX500',
  window_start: '2026-07-06',
  window_end: '2026-07-19',
  window_label: '2026-07-06 to 2026-07-19 (12388 M1 bars)',
  source_template: PINE,
  script_path: PINE,
  parent: 'spx500-v2026-05-11-shorts-only',
};

// rows: [run_id, overrides, main_change, n, wrOverall, pf, net, verdict, next_action, notes]
const R = [
  ['00', '', 'baseline 5/11 untouched', 0, 0, 0, 0, 'starvation', 'isolate binding gate', 'reproduces 2026-07-20 smoke (0 trades)'],
  ['01', 'Min TP Distance (%)=0.05', 'loosest MinTP only', 1, 100, null, 3.41, 'starvation', 'relax MinBreak', 'MinBreak=0.12% kills ~all signals'],
  ['02', 'Min TP Distance (%)=0.05; Min Breakout Distance (%)=0', '+MinBreak=0', 80, 10, 0.03, -565.42, 'noise', 'map MinBreak curve', 'MinBreak is binding gate (1->80 trades)'],
  ['03', 'Min TP Distance (%)=0.05; Min Breakout Distance (%)=0; Wait for Retest Entry=false', '+Retest off', 124, 14, 0.06, -846.13, 'noise', 'map MinBreak curve', 'retest-off adds trades, PF still <0.1'],
  ['04', 'Min TP Distance (%)=0.05; Min Breakout Distance (%)=0; Wait for Retest Entry=false; Trade Longs=true', '+Longs on', 268, 12, 0.06, -1705.66, 'noise', 'map MinBreak curve', 'both directions lose; L136/S132'],
  ['05', 'Min TP Distance (%)=0.05; Min Breakout Distance (%)=0; Wait for Retest Entry=false; Trade Longs=true; Trading Session (ET)=', '+Session blank', 498, 8, 0.03, -3149.33, 'noise', 'session filter helps', 'outside-hours = noise; session ON better'],
  ['mb-0.03', 'Min TP Distance (%)=0.05; Min Breakout Distance (%)=0.03', 'MinBreak curve @0.03% (2.2pts)', 26, 31, 0.18, -151.98, 'fail PF', 'see stage-1 summary', 'WR in band but inverted R:R'],
  ['mb-0.04', 'Min TP Distance (%)=0.05; Min Breakout Distance (%)=0.04', 'MinBreak curve @0.04% (3.0pts)', 18, 22, 0.14, -111.65, 'fail PF', 'see stage-1 summary', ''],
  ['mb-0.05', 'Min TP Distance (%)=0.05; Min Breakout Distance (%)=0.05', 'MinBreak curve @0.05% (3.7pts)', 11, 36, 0.25, -52.97, 'fail PF', 'see stage-1 summary', 'best PF at N>=5; still <0.5'],
  ['mb-0.06', 'Min TP Distance (%)=0.05; Min Breakout Distance (%)=0.06', 'MinBreak curve @0.06% (4.5pts)', 5, 40, 0.23, -25.73, 'fail PF', 'see stage-1 summary', 'N meets gate, PF does not'],
  ['mb-0.07', 'Min TP Distance (%)=0.05; Min Breakout Distance (%)=0.07', 'MinBreak curve @0.07% (5.2pts)', 4, 25, 0.17, -17.18, 'fail N', 'see stage-1 summary', ''],
  ['mb-0.08', 'Min TP Distance (%)=0.05; Min Breakout Distance (%)=0.08', 'MinBreak curve @0.08% (6.0pts)', 2, 50, null, 2.35, 'fail N', 'see stage-1 summary', 'N=2 meaningless'],
];

let trial = 0;
for (const [rid, overrides, change, n, wr, pf, net, verdict, next, notes] of R) {
  trial++;
  const row = buildRow({
    ...COMMON,
    run_id: `spx500-stage1-20260724-${rid}`,
    input_overrides: overrides,
    main_change: change,
    trial_count_to_date: trial,
    trades_n: n,
    wr_long_pct: '',
    wr_short_pct: '',
    profit_factor: pf ?? '',
    net_profit: net,
    max_drawdown: '',
    avg_trade: n > 0 ? Number((net / n).toFixed(2)) : '',
    verdict,
    next_action: next,
    notes: notes ? `${notes} | overall WR=${wr}%` : `overall WR=${wr}%`,
  });
  appendLedgerRow(LEDGER, row);
}
console.log(`Appended ${R.length} rows to ${LEDGER}`);
