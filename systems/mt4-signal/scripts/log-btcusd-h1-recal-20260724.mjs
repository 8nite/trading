// One-shot: append BTCUSD H1 recalibration runs to backtest-ledger.csv
// from already-collected run outputs (does NOT re-run backtests).
import { appendLedgerRow, buildRow, ensureLedger } from './backtest-ledger-lib.mjs';

const LEDGER = ensureLedger('/home/herbert/signal-algo-trade/backtest-ledger.csv');
const PINE = '/home/herbert/signal-algo-trade/signal-api/strategy/BTCUSD_v2026-05-28-h1.pine';
const CSV = '/home/herbert/signal-algo-trade/Bitcoin_vs_US_Dollar_H1_aggregated.csv';
const COMMON = {
  candidate_id: 'btcusd-h1-recal-20260724',
  phase: 'stage-1-to-5',
  gate: 'PF>=1.0 N>=30 + OOS hold',
  instrument: 'BTCUSD',
  source_template: PINE,
  script_path: PINE,
  parent: 'btcusd-v2026-05-28-h1',
};

// rows: [run_id, window_start, window_end, window_label, overrides, change, n, wr, pf, net, verdict, next, notes]
const R = [
  // Stage 1 smoke (2026-07-06..19, 228 H1 bars)
  ['s1-tp070','2026-07-06','2026-07-19','smoke 2wk','Min TP Distance (%)=0.70','baseline MinTP=0.70',4,25,0.54,-605.37,'smoke','relax MinTP','live 0-signal NOT reproduced (4 trades)'],
  ['s1-tp040','2026-07-06','2026-07-19','smoke 2wk','Min TP Distance (%)=0.40','MinTP 0.70->0.40 (smoke winner)',5,40,0.76,-319.94,'smoke PASS','stage 4 quarter','N=5 PF=0.76 meets smoke gate'],
  // Stage 4 Q2 quarter @ MinTP=0.40
  ['s4-q2-rr1.5','2026-04-01','2026-06-30','Q2 quarter','Min TP Distance (%)=0.40','Q2 base MinRR=1.5',53,41.5,0.88,-2894.97,'fail PF','sweep MinRR/MinBreak','N ok but PF<1'],
  ['s4-q2-rr2.0','2026-04-01','2026-06-30','Q2 quarter','Min TP Distance (%)=0.40; Min Risk:Reward Multiplier=2.0','MinRR 1.5->2.0',52,38.5,1.07,1616.10,'Q2 PASS','OOS check','clear Q2 winner'],
  // Stage 5 OOS Q1 full quarter
  ['s5-q1-orig','2026-01-01','2026-03-31','Q1 OOS quarter','Min TP Distance (%)=0.40','orig (MinTP recal) on Q1',62,41.9,1.38,9633.43,'OOS PASS','full-2026','baseline-recal profitable OOS'],
  ['s5-q1-rr2.0','2026-01-01','2026-03-31','Q1 OOS quarter','Min TP Distance (%)=0.40; Min Risk:Reward Multiplier=2.0','MinRR=2.0 OOS Q1',59,30.5,1.03,711.22,'OOS marginal','MinRR=2.0 overfit','Q2 win does NOT generalize; drop MinRR=2.0'],
  // Full 2026 decisive comparison
  ['full2026-orig','2026-01-01','2026-07-24','full 2026 ~7mo','Min TP Distance (%)=0.70','ORIGINAL config',121,41.3,1.13,6867.38,'robust','investigate live engine','original ALREADY profitable — refutes starvation hypothesis'],
  ['full2026-A','2026-01-01','2026-07-24','full 2026 ~7mo','Min TP Distance (%)=0.40','MinTP only',133,42.9,1.19,10186.30,'modest gain','keep original','small improvement'],
  ['full2026-B','2026-01-01','2026-07-24','full 2026 ~7mo','Min TP Distance (%)=0.40; Min Breakout Distance (%)=0.20','MinTP+MinBreak',112,49.1,1.47,21597.80,'2026 winner','2025 OOS check','PF 1.47 but suspect overfit'],
  ['full2026-C','2026-01-01','2026-07-24','full 2026 ~7mo','Min TP Distance (%)=0.40; Min Risk:Reward Multiplier=2.0','MinTP+MinRR',128,35.9,1.12,7207.60,'worse than A','drop','MinRR=2.0 not robust full-year'],
  // 2025 clean OOS (decisive)
  ['oos2025-orig','2025-03-01','2025-12-31','2025 OOS ~10mo','Min TP Distance (%)=0.70','ORIGINAL on 2025',198,38.4,1.09,10798.21,'robust','keep original','original profitable across both years'],
  ['oos2025-B','2025-03-01','2025-12-31','2025 OOS ~10mo','Min TP Distance (%)=0.40; Min Breakout Distance (%)=0.20','candidate B on 2025',185,40.0,1.05,6180.63,'OVERFIT','do NOT deploy','B worse than orig on 2025 -> 2026-specific overfit'],
];

let trial = 0;
for (const [rid, ws, we, wl, overrides, change, n, wr, pf, net, verdict, next, notes] of R) {
  trial++;
  const row = buildRow({
    ...COMMON,
    run_id: `btcusd-h1-recal-20260724-${rid}`,
    window_start: ws,
    window_end: we,
    window_label: wl,
    input_overrides: overrides,
    main_change: change,
    trial_count_to_date: trial,
    trades_n: n,
    wr_long_pct: '',
    wr_short_pct: '',
    profit_factor: pf,
    net_profit: net,
    max_drawdown: '',
    avg_trade: n > 0 ? Number((net / n).toFixed(2)) : '',
    verdict,
    next_action: next,
    notes: `${notes} | overall WR=${wr}%`,
  });
  appendLedgerRow(LEDGER, row);
}
console.log(`Appended ${R.length} rows to ${LEDGER}`);
