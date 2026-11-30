export function stripCode(value) {
  return String(value ?? '').replace(/`/g, '').trim();
}

export function formatCode(value) {
  return value ? `\`${value}\`` : '';
}

export function formatNumber(value, decimals = 2, suffix = '') {
  if (value === '' || value === undefined || value === null) return '';
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return String(value);
  return `${numeric.toFixed(decimals)}${suffix}`;
}

export function inferStatus(explicitStatus, verdict) {
  if (explicitStatus) return explicitStatus;
  const text = String(verdict ?? '').toLowerCase();
  if (/(reject|rejected|drop|dropped|fail|failed)/.test(text)) return 'Dropped';
  if (/(promote|promoted|best|baseline|keep)/.test(text)) return 'Done';
  if (/(block|blocked)/.test(text)) return 'Blocked';
  return 'In progress';
}

export function summarizeResult(row) {
  const parts = [];
  if (row.profit_factor !== '' && row.profit_factor !== undefined) {
    parts.push(`PF=${formatNumber(row.profit_factor, 2)}`);
  }
  if (row.net_profit !== '' && row.net_profit !== undefined) {
    parts.push(`Net=${formatNumber(row.net_profit, 2)}`);
  }
  if (row.trades_n !== '' && row.trades_n !== undefined) {
    parts.push(`N=${formatNumber(row.trades_n, 0)}`);
  }
  if (row.max_drawdown !== '' && row.max_drawdown !== undefined) {
    parts.push(`DD=${formatNumber(row.max_drawdown, 2, '%')}`);
  }
  return parts.length > 0 ? parts.join(', ') : 'pending';
}

export function normalizeWindow(value) {
  const text = String(value ?? '').trim().toLowerCase();
  if (!text) return '';
  if (['1 week', '1-week', '1wk', 'week 1'].includes(text)) return '1 week';
  if (['2 weeks', '2 week', '2-week', '2wk'].includes(text)) return '2 weeks';
  if (['1 month', '1-month', '1mo'].includes(text)) return '1 month';
  if (['2 months', '2 month', '2-month', '2mo'].includes(text)) return '2 months';
  if (['6 months', '6 month', '6-month', '6mo'].includes(text)) return '6 months';
  if (['1 year', '1-year', '1yr', 'year'].includes(text)) return '1 year';
  return value;
}

export function rowIsTemplateCandidate(cells) {
  return stripCode(cells[1]).includes('instrument-YYYY-MM-DD');
}

export function buildProgressBoardRow(context, formatTableRow) {
  const candidateId = stripCode(context.row.candidate_id);
  const candidateLink = `[[${candidateId}]]`;
  return formatTableRow([
    context.item || context.row.main_change || 'Backtest run',
    candidateLink,
    inferStatus(context.status, context.row.verdict),
    context.row.gate || '',
    formatCode(context.row.run_id),
    summarizeResult(context.row),
    context.row.next_action || '',
    context.row.notes || '',
  ]);
}

export function shouldUpdateBest(existingCells, context, bestWindow) {
  if (context.markBest) return true;
  const existingRunId = stripCode(existingCells[1]);
  if (!existingRunId) return true;
  const verdict = String(context.row.verdict ?? '').toLowerCase();
  if (/\bnew best\b|\bbest so far\b|\bpromote\b/.test(verdict)) return true;
  if (verdict.includes('baseline') && !existingRunId) return true;
  if (bestWindow && normalizeWindow(context.row.gate) === normalizeWindow(bestWindow) && existingRunId === '') return true;
  return false;
}

export function buildBestSoFarRow(windowCell, context, formatTableRow) {
  return formatTableRow([
    windowCell,
    formatCode(context.row.run_id),
    `[[${stripCode(context.row.candidate_id)}]]`,
    formatNumber(context.row.profit_factor, 2),
    formatNumber(context.row.net_profit, 2),
    formatNumber(context.row.max_drawdown, 2, '%'),
    context.row.notes || context.row.verdict || '',
  ]);
}
