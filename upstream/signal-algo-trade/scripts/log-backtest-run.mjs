#!/usr/bin/env node

import {
  DEFAULT_LEDGER,
  HEADER,
  appendLedgerRow,
  buildRow,
  ensureLedger,
  validateRequired,
} from './backtest-ledger-lib.mjs';
import { DEFAULT_PROGRESS, updateStrategyProgress } from './strategy-progress-lib.mjs';

function printHelp() {
  console.log(`Usage:
  node /home/herbert/signal-algo-trade/scripts/log-backtest-run.mjs \\
    --run-id run-001 \\
    --candidate-id btc-2026-04-07-a \\
    --instrument BTCUSD \\
    --window-start 2025-11-01 \\
    --window-end 2025-11-07 \\
    --main-change "raw copy baseline" \\
    --verdict "keep as baseline"

Optional fields:
  --ledger /abs/path/backtest-ledger.csv
  --parent btc-2026-04-07-template
  --phase exploratory
  --gate "1 week"
  --window-label "2025-11-01 to 2025-11-07"
  --source-template /abs/path/template.pine
  --script-path /abs/path/tradingview-script.pine
  --input-overrides "Min TP Distance (%)=0.50; Min Breakout Distance (%)=0.15"
  --trial-count-to-date 4
  --trades-n 7
  --wr-long-pct 71.4
  --wr-short-pct 0
  --profit-factor 1.90
  --net-profit 420
  --max-drawdown 2.1
  --avg-trade 60
  --progress-file /abs/path/strategy-progress.md
  --item "Baseline copy"
  --status "Done"
  --mark-best
  --best-window "1 week"
  --next-command "node ..."
  --locked-holdout-window "2025-07-01 to 2025-09-30"
  --skip-progress
  --next-action "advance to 2-week confirmation"
  --notes "beats prior best on same week"
  --print-template
  --help`);
}

function toKey(flag) {
  return flag.replace(/^--/, '').replace(/-/g, '_');
}

function parseArgs(argv) {
  const values = { ledger: DEFAULT_LEDGER };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--help') {
      values.help = true;
      continue;
    }
    if (arg === '--print-template') {
      values.print_template = true;
      continue;
    }
    if (arg === '--mark-best') {
      values.mark_best = true;
      continue;
    }
    if (arg === '--skip-progress') {
      values.skip_progress = true;
      continue;
    }
    if (!arg.startsWith('--')) {
      throw new Error(`Unexpected argument: ${arg}`);
    }

    const next = argv[i + 1];
    if (!next || next.startsWith('--')) {
      throw new Error(`Missing value for ${arg}`);
    }

    values[toKey(arg)] = next;
    i += 1;
  }

  return values;
}

try {
  const args = parseArgs(process.argv.slice(2));

  if (args.help) {
    printHelp();
    process.exit(0);
  }

  if (args.print_template) {
    console.log(HEADER.join(','));
    process.exit(0);
  }

  validateRequired(args);
  const ledgerPath = ensureLedger(args.ledger);
  const row = buildRow(args);
  appendLedgerRow(ledgerPath, row);
  let progressPath = '';
  if (!args.skip_progress) {
    progressPath = updateStrategyProgress({
      progressPath: args.progress_file || DEFAULT_PROGRESS,
      row,
      item: args.item,
      status: args.status,
      markBest: Boolean(args.mark_best),
      bestWindow: args.best_window,
      nextCommand: args.next_command,
      lockedHoldoutWindow: args.locked_holdout_window,
    });
  }

  console.log(`Appended run ${row.run_id} to ${ledgerPath}`);
  console.log(`Candidate: ${row.candidate_id}`);
  console.log(`Window   : ${row.window_start} -> ${row.window_end}`);
  console.log(`Verdict  : ${row.verdict}`);
  if (progressPath) {
    console.log(`Progress : updated ${progressPath}`);
  }
} catch (error) {
  console.error(error.message);
  console.error('');
  printHelp();
  process.exit(1);
}
