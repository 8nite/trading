import { MetricPoint } from '../../types/stocks.js';
import { dedupeAndSort, parseYear } from './seriesUtils.js';

type FactItem = {
  form?: string;
  frame?: string;
  fp?: string;
  start?: string;
  end?: string;
  filed?: string;
  val?: unknown;
};

export type AnnualPoint = {
  end: string;
  value: number;
};

const isAnnual10K = (item: FactItem) => {
  if (item.form !== '10-K') return false;
  if (typeof item.end !== 'string') return false;
  if (typeof item.start === 'string') {
    const startMs = Date.parse(item.start);
    const endMs = Date.parse(item.end);
    if (Number.isFinite(startMs) && Number.isFinite(endMs)) {
      const days = (endMs - startMs) / (1000 * 60 * 60 * 24);
      // Annual 10-K duration facts are roughly a year; exclude quarterly frames sometimes embedded in 10-K filings.
      return days >= 330;
    }
    return false;
  }
  const fp = typeof item.fp === 'string' ? item.fp : '';
  if (fp === 'FY') return true;
  const frame = typeof item.frame === 'string' ? item.frame : '';
  // Prefer full-year frames (avoid Q* frames).
  return /^CY\d{4}$/.test(frame) || /^FY\d{4}$/.test(frame) || frame === '';
};

export const extractAnnualPoints = (
  facts: Record<string, any> | undefined,
  factName: string,
  unitType: string,
  limit: number = 10,
): AnnualPoint[] => {
  const fact = facts?.[factName];
  const unit: FactItem[] | undefined = fact?.units?.[unitType];
  if (!Array.isArray(unit)) return [];

  const rows = unit
    .filter((item) => isAnnual10K(item))
    .map((item) => ({
      end: item.end as string,
      filed: typeof item.filed === 'string' ? item.filed : '',
      value: typeof item.val === 'string' ? Number(item.val.replace(/,/g, '')) : Number(item.val),
    }))
    .filter((row) => Number.isFinite(row.value));

  // Deduplicate by end date; keep the latest filed value for each end.
  const byEnd = new Map<string, { filed: string; value: number }>();
  for (const row of rows) {
    const existing = byEnd.get(row.end);
    if (!existing || row.filed.localeCompare(existing.filed) > 0) {
      byEnd.set(row.end, { filed: row.filed, value: row.value });
    }
  }

  return [...byEnd.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .slice(-limit)
    .map(([end, v]) => ({ end, value: v.value }));
};

export const firstNonEmpty = <T>(...items: T[][]) => items.find((arr) => Array.isArray(arr) && arr.length > 0) ?? [];

export const preferLatestSeries = <T extends { end: string }>(...series: T[][]) => {
  const nonEmpty = series.filter((arr) => Array.isArray(arr) && arr.length > 0);
  if (nonEmpty.length === 0) return [];
  return nonEmpty.reduce((best, current) => {
    const bestEnd = best[best.length - 1]?.end ?? '';
    const currentEnd = current[current.length - 1]?.end ?? '';
    return currentEnd.localeCompare(bestEnd) > 0 ? current : best;
  });
};

export const toMetricPoints = (points: AnnualPoint[]): MetricPoint[] => {
  const mapped = points
    .map((point) => ({
      year: parseYear(point.end) ?? 0,
      value: point.value,
    }))
    .filter((point) => point.year > 0);
  return dedupeAndSort(mapped);
};
