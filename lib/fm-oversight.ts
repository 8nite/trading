// Fund Manager oversight surfaces (architecture E1 / C1 + C3).
// Reads the algo_trading DB written by the FM host system:
// - fm_calibration_report: latest calibration artifact (Platt params, P(win)
//   thresholds, rank-IC weights, calibration curve, cold-start skip codes) —
//   persisted by signals/calibration.py when CALIBRATION_MODE=on.
// - fm_decisions: decision journal (ai/decision_journal.py) — pending entries
//   from Phase A, resolved (realized return + alpha + lesson) from Phase B.
// Both readers degrade to null / [] on any error so panels render explicit
// empty states instead of error boundaries. Server-side only.

import { isMongoConfigured, getDb, getUpstreamDb } from "./mongo";

// The dashboard Mongo credential is read-scoped to algo_trading/HSIFuture but
// writable on trading_dashboard. Calibration artifacts + journal entries are
// seeded into trading_dashboard for dev validation; the host-written docs
// under algo_trading (production) take precedence, so they are read FIRST.
function fmDbs() {
  return [getUpstreamDb("algo_trading"), getDb()];
}

// The host stores weights keyed by its factor names ("fund", "tech", "news");
// the dashboard UI speaks fundamental/news/technical. Normalize defensively —
// unknown keys are ignored rather than guessed.
function normalizeWeights(w: any): { fundamental: number; news: number; technical: number } | undefined {
  if (!w || typeof w !== "object") return undefined;
  const pick = (...keys: string[]): number | undefined => {
    for (const k of keys) {
      const v = Number(w[k]);
      if (Number.isFinite(v)) return v;
    }
    return undefined;
  };
  const fundamental = pick("fundamental", "fund");
  const news = pick("news");
  const technical = pick("technical", "tech");
  if (fundamental == null && news == null && technical == null) return undefined;
  return {
    fundamental: fundamental ?? 0,
    news: news ?? 0,
    technical: technical ?? 0,
  };
}

export type FmCalibrationScoreBucket = { range: string; n: number; realized: number };
export type FmCalibrationSweepPoint = { floor: number; n: number; winRate: number };

export type FmCalibrationScore = {
  brierAgent?: number;
  brierBaseline?: number;
  brierDelta?: number;
  buckets: FmCalibrationScoreBucket[];
  thresholdSweep: FmCalibrationSweepPoint[];
  n?: number;
};

export type FmCalibrationReport = {
  mode: string;            // "platt" | "isotonic" | "uncalibrated"
  status: "calibrated" | "uncalibrated";
  generatedAt: string;     // ISO timestamp of the fit
  platt?: { a: number; b: number };
  thresholds: { buy: number; sell: number; riskOn: number | null };  // P(win) thresholds; riskOn null when the artifact never set it
  weights?: { fundamental: number; news: number; technical: number };
  curve: { bin: number; predMean: number; observed: number; count: number }[];
  skipCode?: string;       // e.g. INSUFFICIENT_LABELS on cold start
  nLabels?: number;
  /** Optional Brier/threshold-sweep overlay (Phil-inspired oversight port).
   *  Absent on older artifacts — panels must treat undefined/null as "no score". */
  score?: FmCalibrationScore | null;
};

/** Latest FM calibration report. Returns null when Mongo is unconfigured, no
 *  report exists in any source DB, or the read fails — callers render an
 *  explicit empty state. */
export async function getFmCalibrationReport(): Promise<FmCalibrationReport | null> {
  if (!isMongoConfigured()) return null;
  try {
    for (const dbp of fmDbs()) {
      const doc = await (await dbp).collection("fm_calibration_report")
        .find({})
        .sort({ generated_at: -1, _id: -1 })
        .limit(1)
        .next();
      if (doc) return mapCalibrationDoc(doc);
    }
    return null;
  } catch {
    return null;
  }
}

export function mapCalibrationDoc(doc: any): FmCalibrationReport {
    const t = doc.thresholds ?? {};
    const num = (v: any): number | undefined => {
      // Explicit null means "absent" (same as a missing key) — it must fall
      // through to the caller default, not coerce via Number(null) === 0.
      if (v == null) return undefined;
      const n = Number(v);
      return Number.isFinite(n) ? n : undefined;
    };
    const curve = Array.isArray(doc.curve)
      ? doc.curve.map((c: any) => ({
          bin: Number(c?.bin ?? 0),
          predMean: Number(c?.pred_mean ?? c?.predMean ?? 0),
          observed: Number(c?.observed ?? 0),
          count: Number(c?.count ?? 0),
        }))
      : [];
    // Explicit `calibrated: true` or a known calibrated mode name counts.
    // An explicit `false` with no known mode stays uncalibrated — a missing
    // `method` field must never flip it to calibrated on its own.
    const mode = String(doc.method ?? doc.mode ?? "uncalibrated");
    const calibrated = doc.calibrated === true || mode === "platt" || mode === "isotonic";
    const report: FmCalibrationReport = {
      mode,
      status: calibrated ? "calibrated" : "uncalibrated",
      generatedAt: doc.generated_at
        ? new Date(doc.generated_at).toISOString()
        : doc.timestamp
          ? new Date(doc.timestamp).toISOString()
          : "",
      thresholds: {
        buy: num(t.buy) ?? 0.55,
        sell: num(t.sell) ?? 0.45,
        // risk_on may be absent in early artifacts — null renders as "—".
        // Falling back to the sell value would mislabel the risk-on line.
        riskOn: num(t.risk_on ?? t.riskOn) ?? null,
      },
      weights: normalizeWeights(doc.weights),
      curve,
      skipCode: typeof doc.skip_code === "string" ? doc.skip_code : undefined,
      nLabels: num(doc.n_labels),
    };
    const a = num(doc.a);
    const b = num(doc.b);
    if (a != null && b != null) report.platt = { a, b };
    const score = mapScoreDoc(doc, num);
    if (score) report.score = score;
    return report;
}

/** Defensive passthrough for the optional Brier/threshold-sweep overlay.
 *  Accepts doc.score (object) plus top-level brier* variants (snake + camel);
 *  numbers only, else undefined. Returns undefined when nothing valid found. */
function mapScoreDoc(doc: any, num: (v: any) => number | undefined): FmCalibrationScore | undefined {
  const src = doc?.score && typeof doc.score === "object" ? doc.score : null;
  const pick = (...vals: any[]): number | undefined => {
    for (const v of vals) {
      const n = num(v);
      if (n != null) return n;
    }
    return undefined;
  };
  const brierAgent = pick(src?.brierAgent, src?.brier_agent, doc?.brierAgent, doc?.brier_agent);
  const brierBaseline = pick(src?.brierBaseline, src?.brier_baseline, doc?.brierBaseline, doc?.brier_baseline);
  let brierDelta = pick(src?.brierDelta, src?.brier_delta, doc?.brierDelta, doc?.brier_delta);
  if (brierDelta == null && brierAgent != null && brierBaseline != null) {
    brierDelta = brierBaseline - brierAgent;
  }
  const rawBuckets = src?.buckets ?? doc?.buckets ?? [];
  const buckets: FmCalibrationScoreBucket[] = Array.isArray(rawBuckets)
    ? rawBuckets.flatMap((b: any) => {
        if (!b || typeof b !== "object") return [];
        const n = num(b.n ?? b.count);
        const realized = num(b.realized ?? b.observed ?? b.rate);
        if (n == null || realized == null) return [];
        return [{ range: String(b.range ?? b.bin ?? ""), n, realized }];
      })
    : [];
  const rawSweep = src?.thresholdSweep ?? src?.threshold_sweep ?? doc?.thresholdSweep ?? doc?.threshold_sweep ?? [];
  const thresholdSweep: FmCalibrationSweepPoint[] = Array.isArray(rawSweep)
    ? rawSweep.flatMap((s: any) => {
        if (!s || typeof s !== "object") return [];
        const floor = num(s.floor ?? s.threshold);
        const n = num(s.n ?? s.count);
        const winRate = num(s.winRate ?? s.win_rate ?? s.rate);
        if (floor == null || n == null || winRate == null) return [];
        return [{ floor, n, winRate }];
      })
    : [];
  const n = pick(src?.n, doc?.score_n, doc?.scoreN);
  if (brierAgent == null && brierBaseline == null && brierDelta == null && buckets.length === 0 && thresholdSweep.length === 0 && n == null) {
    return undefined;
  }
  const out: FmCalibrationScore = { buckets, thresholdSweep };
  if (brierAgent != null) out.brierAgent = brierAgent;
  if (brierBaseline != null) out.brierBaseline = brierBaseline;
  if (brierDelta != null) out.brierDelta = brierDelta;
  if (n != null) out.n = n;
  return out;
}

/** One-line panel rendering of the Brier gap: "brier_delta +0.012 (n=109)" or "—". */
export function scoreLine(score?: FmCalibrationScore | null): string {
  const d = score?.brierDelta;
  if (typeof d !== "number" || !Number.isFinite(d)) return "—";
  const sign = d >= 0 ? "+" : "";
  const n = score?.n;
  const nPart = typeof n === "number" && Number.isFinite(n) ? ` (n=${n})` : "";
  return `brier_delta ${sign}${d.toFixed(3)}${nPart}`;
}

/** Weighted mean |observed − predMean| over a calibration curve (count-weighted).
 *  Tiny Brier-style gap summary for panels. Undefined on empty input. */
export function calibrationDelta(curve: { predMean: number; observed: number; count: number }[]): number | undefined {
  let wSum = 0;
  let acc = 0;
  for (const c of curve ?? []) {
    const pm = Number((c as any)?.predMean ?? (c as any)?.pred_mean);
    const ob = Number((c as any)?.observed);
    const ct = Number((c as any)?.count);
    if (!Number.isFinite(pm) || !Number.isFinite(ob) || !Number.isFinite(ct) || ct <= 0) continue;
    acc += Math.abs(ob - pm) * ct;
    wSum += ct;
  }
  if (wSum <= 0) return undefined;
  return acc / wSum;
}

/** Recent decision-journal cards, newest first. Pending entries (Phase A) and
 *  resolved entries with realized return/alpha/lesson (Phase B). Reads
 *  algo_trading.fm_decisions (host DB) first, then trading_dashboard
 *  (dev seed); merges and de-dupes by ticker+as_of+status+action so distinct
 *  same-day signals for one ticker survive. Degrades to [] on error. */
export async function getFmDecisionJournalCards(limit = 20): Promise<FmDecisionCard[]> {
  if (!isMongoConfigured()) return [];
  try {
    const out: FmDecisionCard[] = [];
    const seen = new Set<string>();
    for (const dbp of fmDbs()) {
      const docs = await (await dbp).collection("fm_decisions")
        .find({})
        .sort({ created_at: -1 })
        .limit(Math.max(limit, 1))
        .toArray();
      for (const doc of docs) {
        const card = mapDecisionDoc(doc);
        const key = `${card.ticker}:${card.asOf}:${card.status}:${card.action}`;
        if (seen.has(key)) continue;
        seen.add(key);
        out.push(card);
      }
      if (out.length >= limit) break;
    }
    return out.sort((a, b) => b.asOf.localeCompare(a.asOf)).slice(0, limit);
  } catch {
    return [];
  }
}

export type FmDecisionCard = {
  id: string;
  ticker: string;
  action: string;
  scores?: Record<string, number>;
  thesisHash?: string;
  asOf: string;
  status: "pending" | "resolved";
  realizedReturn?: number | null;
  alpha?: number | null;
  lesson?: string | null;
  lessonStatus?: string;
  skipCode?: string;
};

function normalizeScores(s: any): Record<string, number> | undefined {
  if (!s || typeof s !== "object") return undefined;
  const out: Record<string, number> = {};
  for (const [k, v] of Object.entries(s)) {
    const n = Number(v);
    if (Number.isFinite(n)) out[k] = n;
  }
  return Object.keys(out).length > 0 ? out : undefined;
}

export function mapDecisionDoc(d: any): FmDecisionCard {
  const status = d.status === "resolved" ? "resolved" : "pending";
  const ret = Number(d.realized_return);
  const alpha = Number(d.alpha);
  const lessonText = typeof d.lesson === "string" ? d.lesson.trim() : "";
  return {
    id: String(d._id ?? ""),
    ticker: String(d.ticker ?? ""),
    action: String(d.action ?? ""),
    scores: normalizeScores(d.scores),
    thesisHash: typeof d.thesis_hash === "string" ? d.thesis_hash.slice(0, 12) : undefined,
    asOf: String(d.as_of ?? d.created_at ?? ""),
    status,
    realizedReturn: Number.isFinite(ret) ? ret : null,
    alpha: Number.isFinite(alpha) ? alpha : null,
    lesson: lessonText ? lessonText : null,
    lessonStatus: typeof d.lesson_status === "string" ? d.lesson_status : undefined,
    skipCode: typeof d.skip_code === "string" ? d.skip_code : undefined,
  };
}

