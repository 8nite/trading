// Pure equity-curve helpers (no I/O, no JSX) — shared by every trade tab.
//
// Two curve shapes exist:
// - Cumulative realized P&L from daily nets (MT4/HSI: no equity snapshots
//   exist, so the curve starts at 0) via cumulative().
// - Absolute equity levels (Polymarket paper engine series, up to 20k points)
//   via downsample() before charting.

/** Running sum of a daily-net series. Non-finite entries count as 0. */
export function cumulative(nets: readonly number[]): number[] {
  const out: number[] = [];
  let acc = 0;
  for (const n of nets) {
    acc += Number.isFinite(n) ? n : 0;
    out.push(acc);
  }
  return out;
}

/** Even-stride downsample to at most maxPoints, preserving first + last. */
export function downsample<T>(arr: readonly T[], maxPoints = 400): T[] {
  if (arr.length <= maxPoints) return [...arr];
  if (maxPoints <= 1) return arr.length > 0 ? [arr[arr.length - 1]] : [];
  const out: T[] = [];
  const stride = (arr.length - 1) / (maxPoints - 1);
  for (let i = 0; i < maxPoints; i++) out.push(arr[Math.round(i * stride)]);
  return out;
}
