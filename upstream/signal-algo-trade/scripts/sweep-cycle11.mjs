#!/usr/bin/env node
/**
 * Cycle 11 sweep — SPX500 parameter sweep
 *
 * Tests one configuration per invocation. The ledger is the source of truth
 * for which run IDs are already done — no separate state file needed.
 *
 * Usage:
 *   node scripts/sweep-cycle11.mjs          # run next pending test
 *   node scripts/sweep-cycle11.mjs --dry-run # print next pending without running
 *   node scripts/sweep-cycle11.mjs --all     # run all remaining sequentially
 */
import { readFileSync, existsSync } from 'fs';
import { spawn } from 'child_process';

const LEDGER      = '/home/herbert/signal-algo-trade/backtest-ledger.csv';
const RUN_LOG     = '/home/herbert/signal-algo-trade/scripts/run-and-log-backtest.mjs';
const SPX_SCRIPT  = '/home/herbert/signal-algo-trade/signal-api/strategy/SPX500_v2026-04-16-context-stable.pine';
const USA500_RUN  = '/home/herbert/tradingchart/scripts/backtests/run-usa500-backtest.mjs';

// ── Sweep plan ────────────────────────────────────────────────────────────────
// Candidate: us50-cycle11  Goal: find SPX500 parameter set with PF>=1.0 N>=10
// Baseline: LB=200 MB=0.12% Retest=true Session=0935-1600 Both dirs MinRR=1.5
// → N=13 PF=1.05 on 1yr (very marginal). Try to improve PF or N.
//
// All tests use the 1wk-shock window first (fast smoke test) then expand if promising.

const BASE_INPUT = 'Lookback Bars (N)=200; Min Breakout Distance (%)=0.12; Wait for Retest Entry=true';

const PLAN = [
  // ── XAUUSD re-baseline after dup-fix (quick sanity check) ────────────────
  {
    run_id: 'run-087',
    candidate_id: 'xau-baseline-recheck',
    parent: 'xau-2026-04-09-d',
    instrument: 'XAUUSD',
    phase: 'validation',
    gate: '1 week',
    window_start: '2025-04-07', window_end: '2025-04-13',
    window_label: '1wk-shock Apr 7-13 2025',
    main_change: 'sanity-check XAUUSD LB=200 baseline after dup-fix deployment',
    verdict: 'baseline confirmation',
    next_action: 'if N=7 PF=6.01 confirmed: XAUUSD stable; proceed to SPX500 sweep',
    notes: 'LB=100 promotion was rolled back 2026-04-22 — results were from stale OOM output',
    runner: 'xauusd',
    command_args: ['1wk-shock'],
    input_overrides: '',
    script: '/home/herbert/signal-algo-trade/signal-api/strategy/XAUUSD_v2026-03-25-best.pine',
  },

  // ── SPX500 MinBreak sweep (shock week) ───────────────────────────────────
  // Current MB=0.12% → N=13 PF=1.05 (1yr). Try lower MB for more trades.
  {
    run_id: 'run-088',
    candidate_id: 'us50-cycle11-mb008',
    parent: 'us50-2026-04-16-b',
    instrument: 'US50',
    phase: 'exploratory',
    gate: '1 week',
    window_start: '2025-04-07', window_end: '2025-04-13',
    window_label: '1wk-shock Apr 7-13 2025',
    main_change: 'SPX500 MinBreak 0.12%→0.08% (lower threshold for more signals)',
    verdict: 'pending',
    next_action: 'if N improves: run 6wk; if N same: try 0.06%',
    notes: 'SPX500 daily range ~0.5-1%; 0.08% still meaningful',
    runner: 'usa500',
    command_args: ['1wk-shock'],
    input_overrides: BASE_INPUT + '; Min Breakout Distance (%)=0.08',
    script: SPX_SCRIPT,
  },
  {
    run_id: 'run-089',
    candidate_id: 'us50-cycle11-mb006',
    parent: 'us50-2026-04-16-b',
    instrument: 'US50',
    phase: 'exploratory',
    gate: '1 week',
    window_start: '2025-04-07', window_end: '2025-04-13',
    window_label: '1wk-shock Apr 7-13 2025',
    main_change: 'SPX500 MinBreak 0.12%→0.06%',
    verdict: 'pending',
    next_action: 'if N improves: run 6wk',
    notes: '0.06% is the lowest meaningful threshold to avoid pure noise',
    runner: 'usa500',
    command_args: ['1wk-shock'],
    input_overrides: BASE_INPUT + '; Min Breakout Distance (%)=0.06',
    script: SPX_SCRIPT,
  },
  {
    run_id: 'run-090',
    candidate_id: 'us50-cycle11-mb004',
    parent: 'us50-2026-04-16-b',
    instrument: 'US50',
    phase: 'exploratory',
    gate: '1 week',
    window_start: '2025-04-07', window_end: '2025-04-13',
    window_label: '1wk-shock Apr 7-13 2025',
    main_change: 'SPX500 MinBreak 0.12%→0.04%',
    verdict: 'pending',
    next_action: 'if N improves with PF>=1.0: run 6wk; else close MB sweep',
    notes: 'Lowest plausible MB; expect high N but possibly poor PF',
    runner: 'usa500',
    command_args: ['1wk-shock'],
    input_overrides: BASE_INPUT + '; Min Breakout Distance (%)=0.04',
    script: SPX_SCRIPT,
  },

  // ── SPX500 MinRR sweep (shock week) ──────────────────────────────────────
  // Current MinRR=1.5. Try lower (more trades, looser TP) and higher (fewer, larger).
  {
    run_id: 'run-091',
    candidate_id: 'us50-cycle11-rr10',
    parent: 'us50-2026-04-16-b',
    instrument: 'US50',
    phase: 'exploratory',
    gate: '1 week',
    window_start: '2025-04-07', window_end: '2025-04-13',
    window_label: '1wk-shock Apr 7-13 2025',
    main_change: 'SPX500 MinRR 1.5→1.0 (widen TP to next zone or 1:1)',
    verdict: 'pending',
    next_action: 'if N improves and PF>=1.0: run 6wk',
    notes: 'Lower MinRR = closer TP targets = higher fill rate',
    runner: 'usa500',
    command_args: ['1wk-shock'],
    input_overrides: BASE_INPUT + '; Min Risk:Reward Multiplier=1.0',
    script: SPX_SCRIPT,
  },
  {
    run_id: 'run-092',
    candidate_id: 'us50-cycle11-rr20',
    parent: 'us50-2026-04-16-b',
    instrument: 'US50',
    phase: 'exploratory',
    gate: '1 week',
    window_start: '2025-04-07', window_end: '2025-04-13',
    window_label: '1wk-shock Apr 7-13 2025',
    main_change: 'SPX500 MinRR 1.5→2.0 (require larger moves)',
    verdict: 'pending',
    next_action: 'if PF improves significantly: run 6wk',
    notes: 'Higher MinRR = farther TP = larger wins when they hit',
    runner: 'usa500',
    command_args: ['1wk-shock'],
    input_overrides: BASE_INPUT + '; Min Risk:Reward Multiplier=2.0',
    script: SPX_SCRIPT,
  },

  // ── SPX500 shorts-only (key finding from MB/RR sweep) ────────────────────
  // LONG PF is structurally 0.48 across ALL configs (tariff crash = falling market).
  // SHORT PF is 1.3–2.65. Disable longs to remove the drag.
  {
    run_id: 'run-095',
    candidate_id: 'us50-cycle11-shortsonly',
    parent: 'us50-2026-04-16-b',
    instrument: 'US50',
    phase: 'exploratory',
    gate: '1 week',
    window_start: '2025-04-07', window_end: '2025-04-13',
    window_label: '1wk-shock Apr 7-13 2025',
    main_change: 'SPX500 shorts-only: disable longs (L-PF=0.48 structural loser in crash)',
    verdict: 'pending',
    next_action: 'if N>=5 PF>=1.5: run 1yr to check if shorts-only holds across regimes',
    notes: 'Cycle 11 finding: L-PF=0.48 constant across all params; S-PF=1.3-2.65',
    runner: 'usa500',
    command_args: ['1wk-shock'],
    input_overrides: BASE_INPUT + '; Trade Longs=false; Trade Shorts=true',
    script: SPX_SCRIPT,
  },
  {
    run_id: 'run-096',
    candidate_id: 'us50-cycle11-shortsonly-1yr',
    parent: 'us50-cycle11-shortsonly',
    instrument: 'US50',
    phase: 'expansion4',
    gate: '1 year',
    window_start: '2025-03-03', window_end: '2026-03-20',
    window_label: '1yr full dataset',
    main_change: 'SPX500 shorts-only 1yr gate — does short edge hold beyond shock week?',
    verdict: 'pending',
    next_action: 'if N>=10 PF>=1.0: promote shorts-only; else close',
    notes: 'Expecting N≈6 in shock week; 1yr may add more short signals from other volatile periods',
    runner: 'usa500',
    command_args: ['1yr'],
    input_overrides: BASE_INPUT + '; Trade Longs=false; Trade Shorts=true',
    script: SPX_SCRIPT,
  },

  // ── Cycle 12: shorts-only + lower MB to reach N>=10 gate ────────────────
  // run-090 (MB=0.04%) gave 10 short signals at S-PF=1.29 (from combined run).
  // Shorts-only isolates those 10 signals without long drag.
  {
    run_id: 'run-097',
    candidate_id: 'us50-cycle12-short-mb004',
    parent: 'us50-cycle11-shortsonly',
    instrument: 'US50',
    phase: 'exploratory',
    gate: '1 week',
    window_start: '2025-04-07', window_end: '2025-04-13',
    window_label: '1wk-shock Apr 7-13 2025',
    main_change: 'SPX500 shorts-only + MB=0.04% (run-090 showed 10 shorts at S-PF=1.29)',
    verdict: 'pending',
    next_action: 'if N>=10 PF>=1.0: run 1yr gate',
    notes: 'MB=0.04% gives exactly 10 short signals in shock week; pass N-gate if PF holds',
    runner: 'usa500',
    command_args: ['1wk-shock'],
    input_overrides: 'Lookback Bars (N)=200; Min Breakout Distance (%)=0.04; Wait for Retest Entry=true; Trade Longs=false; Trade Shorts=true',
    script: SPX_SCRIPT,
  },
  {
    run_id: 'run-098',
    candidate_id: 'us50-cycle12-short-mb004',
    parent: 'us50-cycle12-short-mb004',
    instrument: 'US50',
    phase: 'expansion4',
    gate: '1 year',
    window_start: '2025-03-03', window_end: '2026-03-20',
    window_label: '1yr full dataset',
    main_change: 'SPX500 shorts-only MB=0.04% — 1yr gate',
    verdict: 'pending',
    next_action: 'if N>=10 PF>=1.0: promote as SPX500 production config',
    notes: 'Expected: same N as shock week since all signals concentrate in Apr 2025',
    runner: 'usa500',
    command_args: ['1yr'],
    input_overrides: 'Lookback Bars (N)=200; Min Breakout Distance (%)=0.04; Wait for Retest Entry=true; Trade Longs=false; Trade Shorts=true',
    script: SPX_SCRIPT,
  },

  // ── SPX500 MinZoneStrength sweep (shock week) ─────────────────────────────
  // Current i_min_signal=20. Try 15 (more trades) and 25/30 (fewer, higher quality).
  {
    run_id: 'run-093',
    candidate_id: 'us50-cycle11-mz15',
    parent: 'us50-2026-04-16-b',
    instrument: 'US50',
    phase: 'exploratory',
    gate: '1 week',
    window_start: '2025-04-07', window_end: '2025-04-13',
    window_label: '1wk-shock Apr 7-13 2025',
    main_change: 'SPX500 MinZoneStrength 20→15 bars (trade Medium-tier zones)',
    verdict: 'pending',
    next_action: 'if N improves and PF>=1.0: run 6wk',
    notes: '15-bar threshold = trade all Medium+ zones (same as XAUUSD)',
    runner: 'usa500',
    command_args: ['1wk-shock'],
    input_overrides: BASE_INPUT + '; Min Zone Strength to Signal=15',
    script: SPX_SCRIPT,
  },
  {
    run_id: 'run-094',
    candidate_id: 'us50-cycle11-mz30',
    parent: 'us50-2026-04-16-b',
    instrument: 'US50',
    phase: 'exploratory',
    gate: '1 week',
    window_start: '2025-04-07', window_end: '2025-04-13',
    window_label: '1wk-shock Apr 7-13 2025',
    main_change: 'SPX500 MinZoneStrength 20→30 bars (Strong-tier only)',
    verdict: 'pending',
    next_action: 'if N>=5 and PF improves: run 6wk',
    notes: 'Strong-tier zones = high-probability S&R; fewer but better quality trades',
    runner: 'usa500',
    command_args: ['1wk-shock'],
    input_overrides: BASE_INPUT + '; Min Zone Strength to Signal=30',
    script: SPX_SCRIPT,
  },
];

// ── Helpers ───────────────────────────────────────────────────────────────────

function doneRunIds() {
  if (!existsSync(LEDGER)) return new Set();
  const lines = readFileSync(LEDGER, 'utf8').trim().split('\n');
  const ids = new Set();
  for (const line of lines.slice(1)) {
    const col = line.split(',');
    if (col[1]) ids.add(col[1].trim());
  }
  return ids;
}

function buildCommand(test) {
  const runnerPath = test.runner === 'xauusd'
    ? '/home/herbert/tradingchart/scripts/backtests/run-xauusd-backtest.mjs'
    : USA500_RUN;

  const cmd = ['node', runnerPath, ...test.command_args, '--script', test.script];
  if (test.input_overrides) cmd.push('--input', test.input_overrides);
  return cmd;
}

function buildArgs(test) {
  const loggerArgs = [
    RUN_LOG,
    '--run-id',        test.run_id,
    '--candidate-id',  test.candidate_id,
    '--parent',        test.parent,
    '--instrument',    test.instrument,
    '--window-start',  test.window_start,
    '--window-end',    test.window_end,
    '--window-label',  test.window_label,
    '--phase',         test.phase,
    '--gate',          test.gate,
    '--main-change',   test.main_change,
    '--verdict',       test.verdict,
    '--next-action',   test.next_action,
    '--notes',         test.notes,
    '--',
    ...buildCommand(test),
  ];
  return loggerArgs;
}

function runTest(test) {
  return new Promise((resolve, reject) => {
    console.log(`\n${'═'.repeat(70)}`);
    console.log(`${test.run_id}  ${test.candidate_id}  [${test.gate}]`);
    console.log(`  Change: ${test.main_change}`);
    if (test.input_overrides) console.log(`  Input:  ${test.input_overrides}`);
    console.log(`${'═'.repeat(70)}`);

    const child = spawn('node', buildArgs(test), {
      cwd: '/home/herbert/signal-algo-trade',
      stdio: 'inherit',
    });
    child.on('error', reject);
    child.on('close', (code) => {
      if (code !== 0) reject(new Error(`exited with code ${code}`));
      else resolve();
    });
  });
}

// ── Main ──────────────────────────────────────────────────────────────────────

const isDryRun = process.argv.includes('--dry-run');
const runAll   = process.argv.includes('--all');

const done    = doneRunIds();
const pending = PLAN.filter(t => !done.has(t.run_id));

if (pending.length === 0) {
  console.log('✓ Cycle 11 complete — all tests logged to ledger.');
  process.exit(0);
}

const summary = pending.map(t => `  ${t.run_id}: ${t.candidate_id}  ${t.main_change}`).join('\n');
console.log(`\nCycle 11 — pending ${pending.length}/${PLAN.length}:\n${summary}\n`);

if (isDryRun) {
  const next = pending[0];
  console.log(`Next: ${next.run_id}`);
  console.log(`  Cmd: node ${buildCommand(next).slice(1).join(' ')}`);
  process.exit(0);
}

if (runAll) {
  for (const test of pending) {
    try {
      await runTest(test);
    } catch (err) {
      console.error(`\n✗ ${test.run_id} failed: ${err.message}`);
      process.exit(1);
    }
  }
  console.log('\n✓ All Cycle 11 tests complete.');
} else {
  try {
    await runTest(pending[0]);
  } catch (err) {
    console.error(`\n✗ ${pending[0].run_id} failed: ${err.message}`);
    process.exit(1);
  }
}
