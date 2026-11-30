#!/usr/bin/env node

import { spawn } from 'child_process';
import { mkdirSync, writeFileSync } from 'fs';
import { dirname, resolve } from 'path';
import {
  DEFAULT_LEDGER,
  appendLedgerRow,
  buildRow,
  ensureLedger,
  validateRequired,
} from './backtest-ledger-lib.mjs';
import { DEFAULT_PROGRESS, updateStrategyProgress } from './strategy-progress-lib.mjs';

function printHelp() {
  console.log(`Usage:
  node /home/herbert/signal-algo-trade/scripts/run-and-log-backtest.mjs \\
    --run-id run-001 \\
    --candidate-id btc-2026-04-07-a \\
    --instrument BTCUSD \\
    --window-start 2025-11-01 \\
    --window-end 2025-11-07 \\
    --main-change "raw copy baseline" \\
    --verdict "keep as baseline" \\
    -- node /home/herbert/tradingchart/scripts/backtests/run-btc-backtest.mjs 2025-11-01 2025-11-07

Required metadata:
  --run-id
  --candidate-id
  --instrument
  --window-start
  --window-end
  --main-change
  --verdict

Optional metadata:
  --ledger /abs/path/backtest-ledger.csv
  --parent btc-2026-04-07-template
  --phase exploratory
  --gate "1 week"
  --window-label "2025-11-01 to 2025-11-07"
  --source-template /abs/path/template.pine
  --script-path /abs/path/tradingview-script.pine
  --input-overrides "Min TP Distance (%)=0.50"
  --trial-count-to-date 3
  --progress-file /abs/path/strategy-progress.md
  --item "Candidate B"
  --status "In progress"
  --mark-best
  --best-window "1 week"
  --next-command "node ..."
  --locked-holdout-window "2025-07-01 to 2025-09-30"
  --next-action "advance to second 1-week window"
  --notes "runner output auto-parsed"
  --save-output /abs/path/raw-output.txt
  --workdir /abs/path
  --allow-empty-metrics
  --skip-progress
  --dry-run

Everything after -- is the backtest command to execute.`);
}

function toKey(flag) {
  return flag.replace(/^--/, '').replace(/-/g, '_');
}

function parseArgs(argv) {
  const splitAt = argv.indexOf('--');
  const left = splitAt === -1 ? argv : argv.slice(0, splitAt);
  const command = splitAt === -1 ? [] : argv.slice(splitAt + 1);
  const values = { ledger: DEFAULT_LEDGER };

  for (let i = 0; i < left.length; i += 1) {
    const arg = left[i];
    if (arg === '--help') {
      values.help = true;
      continue;
    }
    if (arg === '--allow-empty-metrics') {
      values.allow_empty_metrics = true;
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
    if (arg === '--dry-run') {
      values.dry_run = true;
      continue;
    }
    if (!arg.startsWith('--')) {
      throw new Error(`Unexpected argument: ${arg}`);
    }

    const next = left[i + 1];
    if (!next || next.startsWith('--')) {
      throw new Error(`Missing value for ${arg}`);
    }

    values[toKey(arg)] = next;
    i += 1;
  }

  values.command = command;
  return values;
}

function parseNumber(raw) {
  if (raw == null) return '';
  const cleaned = String(raw).replace(/,/g, '').trim();
  const value = Number(cleaned);
  return Number.isFinite(value) ? value : '';
}

function avgTrade(netProfit, trades) {
  const n = Number(trades);
  const pnl = Number(netProfit);
  if (!Number.isFinite(n) || !Number.isFinite(pnl) || n <= 0) return '';
  return pnl / n;
}

function parseOutput(outputText) {
  const text = outputText.replace(/\r/g, '');
  const metrics = {};

  const noTrades = text.match(/No trades/i);
  if (noTrades) {
    metrics.trades_n = 0;
  }

  const detailedTrades = text.match(/Total trades\s*:\s*([0-9.]+)\s*\(L:\s*([0-9.]+)\s*S:\s*([0-9.]+)\)/i);
  if (detailedTrades) {
    metrics.trades_n = parseNumber(detailedTrades[1]);
  }

  const detailedWr = text.match(/Win rate\s*:\s*([0-9.+-]+)%\s*\(L:\s*([0-9.+-]+)%\s*S:\s*([0-9.+-]+)%\)/i);
  if (detailedWr) {
    metrics.wr_long_pct = parseNumber(detailedWr[2]);
    metrics.wr_short_pct = parseNumber(detailedWr[3]);
  }

  const detailedPf = text.match(/Profit Factor\s*:\s*([0-9.+-]+)/i);
  if (detailedPf) {
    metrics.profit_factor = parseNumber(detailedPf[1]);
  }

  const detailedNet = text.match(/Net P&L\s*:\s*([0-9.+-]+)/i);
  if (detailedNet) {
    metrics.net_profit = parseNumber(detailedNet[1]);
  }

  const detailedDd = text.match(/Max drawdown\s*:\s*[0-9.+-]+\s*\(([0-9.+-]+)%\)/i);
  if (detailedDd) {
    metrics.max_drawdown = parseNumber(detailedDd[1]);
  }

  const boxTrades = text.match(/Trades\s*:\s*([0-9.]+)\s+WR\s*:\s*([0-9.+-]+)%/i);
  if (boxTrades) {
    metrics.trades_n = parseNumber(boxTrades[1]);
  }

  const boxNetPf = text.match(/Net P&L\s*:\s*([0-9.+-]+)\s+PF\s*:\s*([0-9.+-]+)/i);
  if (boxNetPf) {
    metrics.net_profit = parseNumber(boxNetPf[1]);
    metrics.profit_factor = parseNumber(boxNetPf[2]);
  }

  const boxLong = text.match(/LONG\s+N=([0-9.]+)\s+WR=([0-9.+-]+)%\s+PF=([0-9.+-A-Za-z]+)\s+net=([0-9.+-]+)/i);
  if (boxLong) {
    metrics.wr_long_pct = parseNumber(boxLong[2]);
  }

  const boxShort = text.match(/SHORT\s+N=([0-9.]+)\s+WR=([0-9.+-]+)%\s+PF=([0-9.+-A-Za-z]+)\s+net=([0-9.+-]+)/i);
  if (boxShort) {
    metrics.wr_short_pct = parseNumber(boxShort[2]);
  }

  if (metrics.avg_trade === undefined || metrics.avg_trade === '') {
    metrics.avg_trade = avgTrade(metrics.net_profit, metrics.trades_n);
  }

  return metrics;
}

function validateMetrics(metrics, allowEmpty) {
  if (allowEmpty) return;
  const hasMetric = ['trades_n', 'profit_factor', 'net_profit', 'wr_long_pct', 'wr_short_pct']
    .some((key) => metrics[key] !== '' && metrics[key] !== undefined);
  if (!hasMetric) {
    throw new Error('Could not parse metrics from runner output. Use --allow-empty-metrics to append metadata only.');
  }
}

function runCommand(command, workdir) {
  return new Promise((resolvePromise, rejectPromise) => {
    const child = spawn(command[0], command.slice(1), {
      cwd: workdir || process.cwd(),
      stdio: ['ignore', 'pipe', 'pipe'],
    });

    let stdout = '';
    let stderr = '';

    child.stdout.on('data', (chunk) => {
      const text = chunk.toString();
      stdout += text;
      process.stdout.write(text);
    });

    child.stderr.on('data', (chunk) => {
      const text = chunk.toString();
      stderr += text;
      process.stderr.write(text);
    });

    child.on('error', (error) => rejectPromise(error));
    child.on('close', (code) => {
      if (code !== 0) {
        rejectPromise(new Error(`Backtest command exited with code ${code}`));
        return;
      }
      resolvePromise({ stdout, stderr, combined: `${stdout}\n${stderr}`.trim() });
    });
  });
}

function maybeSaveOutput(pathname, outputText) {
  if (!pathname) return;
  const fullPath = resolve(pathname);
  mkdirSync(dirname(fullPath), { recursive: true });
  writeFileSync(fullPath, outputText, 'utf8');
}

function show(value) {
  return value === '' || value === undefined ? '-' : value;
}

try {
  const args = parseArgs(process.argv.slice(2));

  if (args.help) {
    printHelp();
    process.exit(0);
  }

  if (args.command.length === 0) {
    throw new Error('Missing backtest command after --');
  }

  validateRequired(args);

  const printable = args.command.map((part) => (part.includes(' ') ? JSON.stringify(part) : part)).join(' ');
  console.log(`Executing: ${printable}`);

  if (args.dry_run) {
    console.log('Dry run only. Command was not executed and nothing was logged.');
    process.exit(0);
  }

  const output = await runCommand(args.command, args.workdir);
  maybeSaveOutput(args.save_output, output.combined);

  const metrics = parseOutput(output.combined);
  validateMetrics(metrics, args.allow_empty_metrics);

  const ledgerPath = ensureLedger(args.ledger);
  const row = buildRow({ ...args, ...metrics });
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
      nextCommand: args.next_command || printable,
      lockedHoldoutWindow: args.locked_holdout_window,
    });
  }

  console.log('');
  console.log(`Appended run ${row.run_id} to ${ledgerPath}`);
  console.log(`Candidate : ${row.candidate_id}`);
  console.log(`Metrics   : trades=${show(row.trades_n)} pf=${show(row.profit_factor)} net=${show(row.net_profit)}`);
  console.log(`Verdict   : ${row.verdict}`);
  if (progressPath) {
    console.log(`Progress  : updated ${progressPath}`);
  }
} catch (error) {
  console.error(error.message);
  console.error('');
  printHelp();
  process.exit(1);
}
