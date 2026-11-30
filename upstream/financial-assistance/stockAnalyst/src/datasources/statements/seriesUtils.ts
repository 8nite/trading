import { MetricPoint } from '../../types/stocks.js';

export const parseYear = (value?: string | null): number | null => {
  if (!value) return null;
  const match = /\b(19|20)\d{2}\b/.exec(value);
  if (!match) return null;
  const year = Number(match[0]);
  return Number.isFinite(year) ? year : null;
};

export const dedupeAndSort = (points: MetricPoint[]): MetricPoint[] => {
  const byYear = new Map<number, MetricPoint>();
  for (const point of points) {
    if (!Number.isFinite(point.year) || !Number.isFinite(point.value)) continue;
    byYear.set(point.year, point);
  }
  return [...byYear.values()].sort((a, b) => a.year - b.year);
};

export const seriesFromEntries = <T>(
  entries: T[],
  getDate: (entry: T) => string | undefined,
  getValue: (entry: T) => number,
): MetricPoint[] => {
  const points: MetricPoint[] = [];
  for (const entry of entries ?? []) {
    const year = parseYear(getDate(entry));
    if (!year) continue;
    const value = getValue(entry);
    if (!Number.isFinite(value)) continue;
    points.push({ year, value });
  }
  return dedupeAndSort(points);
};
