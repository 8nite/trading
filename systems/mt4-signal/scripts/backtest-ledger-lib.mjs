import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'fs';
import { dirname, resolve } from 'path';

export const DEFAULT_LEDGER = '/home/herbert/signal-algo-trade/backtest-ledger.csv';
export const HEADER = [
  'logged_at',
  'run_id',
  'candidate_id',
  'parent',
  'phase',
  'gate',
  'instrument',
  'window_start',
  'window_end',
  'window_label',
  'source_template',
  'script_path',
  'input_overrides',
  'main_change',
  'trial_count_to_date',
  'trades_n',
  'wr_long_pct',
  'wr_short_pct',
  'profit_factor',
  'net_profit',
  'max_drawdown',
  'avg_trade',
  'verdict',
  'next_action',
  'notes',
];

export const REQUIRED = [
  'run_id',
  'candidate_id',
  'instrument',
  'window_start',
  'window_end',
  'main_change',
  'verdict',
];

export function ensureLedger(pathname) {
  const fullPath = resolve(pathname);
  mkdirSync(dirname(fullPath), { recursive: true });

  if (!existsSync(fullPath)) {
    writeFileSync(fullPath, `${HEADER.join(',')}\n`, 'utf8');
    return fullPath;
  }

  const current = readFileSync(fullPath, 'utf8');
  if (current.trim() === '') {
    writeFileSync(fullPath, `${HEADER.join(',')}\n`, 'utf8');
  }

  return fullPath;
}

export function csvEscape(value) {
  const text = String(value ?? '');
  if (text.includes('"') || text.includes(',') || text.includes('\n')) {
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}

export function buildRow(input) {
  const row = { logged_at: new Date().toISOString() };
  for (const key of HEADER) {
    if (key === 'logged_at') continue;
    row[key] = input[key] ?? '';
  }
  return row;
}

export function validateRequired(input) {
  const missing = REQUIRED.filter((key) => !String(input[key] ?? '').trim());
  if (missing.length > 0) {
    throw new Error(`Missing required fields: ${missing.join(', ')}`);
  }
}

export function appendLedgerRow(pathname, row) {
  const ordered = HEADER.map((key) => csvEscape(row[key] ?? ''));
  appendFileSync(pathname, `${ordered.join(',')}\n`, 'utf8');
}
