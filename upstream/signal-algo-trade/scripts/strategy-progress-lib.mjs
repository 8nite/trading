import { applyStrategyProgressUpdate } from './strategy-progress-store.mjs';

export const DEFAULT_PROGRESS = '/home/herbert/signal-algo-trade/strategy-progress.md';

export function updateStrategyProgress({
  progressPath = DEFAULT_PROGRESS,
  row,
  item,
  status,
  markBest = false,
  bestWindow,
  nextCommand,
  lockedHoldoutWindow,
}) {
  const context = { row, item, status, markBest, bestWindow, nextCommand, lockedHoldoutWindow };
  return applyStrategyProgressUpdate(progressPath, context);
}
