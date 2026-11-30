import { existsSync, readFileSync, writeFileSync } from 'fs';
import { resolve } from 'path';
import {
  buildBestSoFarRow,
  buildProgressBoardRow,
  normalizeWindow,
  rowIsTemplateCandidate,
  shouldUpdateBest,
  stripCode,
} from './strategy-progress-state-machine.mjs';

function readLines(pathname) {
  const fullPath = resolve(pathname);
  if (!existsSync(fullPath)) {
    throw new Error(`Progress file not found: ${fullPath}`);
  }
  return { fullPath, lines: readFileSync(fullPath, 'utf8').replace(/\r/g, '').split('\n') };
}

function writeLines(pathname, lines) {
  writeFileSync(pathname, lines.join('\n'), 'utf8');
}

function findSectionIndex(lines, heading) {
  return lines.findIndex((line) => line.trim() === heading);
}

function findTableBounds(lines, sectionHeading) {
  const sectionIndex = findSectionIndex(lines, sectionHeading);
  if (sectionIndex === -1) {
    throw new Error(`Missing section: ${sectionHeading}`);
  }

  let headerIndex = -1;
  for (let i = sectionIndex + 1; i < lines.length; i += 1) {
    if (lines[i].trim().startsWith('|')) {
      headerIndex = i;
      break;
    }
    if (lines[i].startsWith('## ')) break;
  }
  if (headerIndex === -1) {
    throw new Error(`Missing table in section: ${sectionHeading}`);
  }

  let endIndex = headerIndex + 2;
  while (endIndex < lines.length && lines[endIndex].trim().startsWith('|')) {
    endIndex += 1;
  }

  return {
    headerIndex,
    dividerIndex: headerIndex + 1,
    bodyStart: headerIndex + 2,
    bodyEnd: endIndex,
  };
}

function parseTableRow(line) {
  return line.trim().split('|').slice(1, -1).map((cell) => cell.trim());
}

function formatTableRow(cells) {
  return `| ${cells.join(' | ')} |`;
}

function updateProgressBoard(lines, context) {
  const bounds = findTableBounds(lines, '## Progress Board');
  const candidateId = stripCode(context.row.candidate_id);
  const candidateLink = `[[${candidateId}]]`;
  const newRow = buildProgressBoardRow(context, formatTableRow);

  let targetIndex = -1;
  for (let i = bounds.bodyStart; i < bounds.bodyEnd; i += 1) {
    const cells = parseTableRow(lines[i]);
    const cellValue = cells[1].trim();
    if (stripCode(cellValue) === candidateId || cellValue === candidateLink) {
      targetIndex = i;
      break;
    }
  }

  if (targetIndex !== -1) {
    lines[targetIndex] = newRow;
    return;
  }

  if (bounds.bodyEnd - bounds.bodyStart === 1 && rowIsTemplateCandidate(parseTableRow(lines[bounds.bodyStart]))) {
    lines[bounds.bodyStart] = newRow;
    return;
  }

  lines.splice(bounds.bodyEnd, 0, newRow);
}

function updateBestSoFar(lines, context) {
  const requestedWindow = normalizeWindow(context.bestWindow || context.row.gate);
  if (!requestedWindow) return;

  const bounds = findTableBounds(lines, '## Best So Far');
  for (let i = bounds.bodyStart; i < bounds.bodyEnd; i += 1) {
    const cells = parseTableRow(lines[i]);
    if (normalizeWindow(cells[0]) !== requestedWindow) continue;
    if (!shouldUpdateBest(cells, context, requestedWindow)) return;

    lines[i] = buildBestSoFarRow(cells[0], context, formatTableRow);
    return;
  }
}

function updateFocusLines(lines, context) {
  const sectionIndex = findSectionIndex(lines, '## Current Focus');
  if (sectionIndex === -1) return;

  const updates = {
    '- Instrument:': context.row.instrument || '',
    '- Active candidate:': context.row.candidate_id || '',
    '- Baseline template:': context.row.source_template || null,
    '- Locked holdout window:': context.lockedHoldoutWindow || null,
    '- Next command:': context.nextCommand || null,
  };

  for (let i = sectionIndex + 1; i < lines.length; i += 1) {
    if (lines[i].startsWith('## ')) break;
    for (const [prefix, value] of Object.entries(updates)) {
      if (lines[i].startsWith(prefix) && value !== null) {
        lines[i] = `${prefix} ${value}`;
      }
    }
  }
}

export function applyStrategyProgressUpdate(pathname, context) {
  const { fullPath, lines } = readLines(pathname);
  updateProgressBoard(lines, context);
  updateBestSoFar(lines, context);
  updateFocusLines(lines, context);
  writeLines(fullPath, lines);
  return fullPath;
}
