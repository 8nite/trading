// Read-only Fund Manager research and funnel. Never writes or calls the broker.
import { getUpstreamDb, isMongoConfigured } from "./mongo";

export const researchHorizons = ["short", "medium", "long"] as const;
export type Horizon = typeof researchHorizons[number];

const text = (value: unknown, max = 3000): string =>
  typeof value === "string" ? value.slice(0, max) : "";
export function finite(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}
function iso(value: unknown): string | null {
  if (!(value instanceof Date) && typeof value !== "string") return null;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date.toISOString() : null;
}
export function safeSourceUrl(value: unknown): string | null {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) && !url.username && !url.password ? url.href : null;
  } catch { return null; }
}
const strings = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((s): s is string => typeof s === "string").map(s => s.slice(0, 1000)) : [];

export type ResearchEvidence = {
  id: string; title: string; source: string; url: string | null;
  publishedAt: string | null; firstSeenAt: string | null;
};
export type ResearchView = {
  horizon: Horizon; sessions: number | null; status: string; thesis: string;
  bull: string; base: string; bear: string; invalidation: string;
  risks: string[]; catalysts: string[]; evidenceIds: string[]; counterEvidenceIds: string[];
  probability: number | null; expectedReturnPct: number | null;
};
export type ResearchThesis = {
  id: string; ticker: string; status: string; reason: string;
  asOf: string | null; generatedAt: string | null; modelVersion: string;
  views: ResearchView[]; evidence: ResearchEvidence[];
};

export function mapThesis(doc: any, snapshot: any): ResearchThesis {
  const probability = (value: unknown) => {
    const n = finite(value);
    return n != null && n >= 0 && n <= 1 ? n : null;
  };
  // Citation lookup uses the forecast's frozen snapshot, not today's latest.
  const matches = snapshot && String(snapshot._id) === String(doc.snapshot_id);
  const allowed = new Set(strings(doc.evidence_ids));
  const evidence = matches && Array.isArray(snapshot.evidence)
    ? snapshot.evidence.filter((e: any) => allowed.has(e.id)).map((e: any) => ({
        id: text(e.id), title: text(e.title, 400), source: text(e.source, 100),
        url: safeSourceUrl(e.url), publishedAt: iso(e.published_at),
        firstSeenAt: iso(e.first_seen_at),
      })) : [];
  return {
    id: String(doc._id ?? ""), ticker: text(doc.ticker, 20), status: text(doc.status, 60),
    reason: text(doc.reason, 150), asOf: iso(doc.as_of), generatedAt: iso(doc.generated_at),
    modelVersion: text(doc.model_version, 100), evidence,
    views: Array.isArray(doc.views) ? doc.views
      .filter((v: any) => researchHorizons.includes(v.horizon))
      .map((v: any) => ({
        horizon: v.horizon, sessions: finite(v.sessions), status: text(v.status, 50),
        thesis: text(v.thesis), bull: text(v.bull_case), base: text(v.base_case),
        bear: text(v.bear_case), invalidation: text(v.invalidation),
        risks: strings(v.risks), catalysts: strings(v.catalysts),
        evidenceIds: strings(v.evidence_ids), counterEvidenceIds: strings(v.counter_evidence_ids),
        probability: probability(v.prob_up), expectedReturnPct: finite(v.expected_return_pct),
      })) : [],
  };
}

export type ResearchMetric = {
  horizon: string; version: string; n: number; cohorts: number;
  brier: number | null; baselineBrier: number | null; hitRate: number | null; alphaPct: number | null;
};

export function researchMetrics(rows: any[]): ResearchMetric[] {
  const groups = new Map<string, any[]>();
  for (const row of rows) {
    if (row.status !== "resolved" || !researchHorizons.includes(row.horizon) ||
        finite(row.brier) == null || finite(row.alpha_pct) == null ||
        typeof row.direction_correct !== "boolean") continue;
    const key = `${row.model_version}|${row.horizon}`;
    groups.set(key, [...(groups.get(key) ?? []), row]);
  }
  return Array.from(groups.values()).map(group => ({
    horizon: group[0].horizon, version: text(group[0].model_version, 100), n: group.length,
    cohorts: new Set(group.map(row => row.entry_session)).size,
    brier: group.reduce((sum, row) => sum + row.brier, 0) / group.length,
    baselineBrier: group.every(row => finite(row.baseline_brier) != null)
      ? group.reduce((sum, row) => sum + row.baseline_brier, 0) / group.length : null,
    hitRate: group.filter(row => row.direction_correct).length / group.length,
    alphaPct: group.reduce((sum, row) => sum + row.alpha_pct, 0) / group.length,
  }));
}

export type NewsBenefit = {
  date: string; ticker: string; direction: "benefit" | "harm";
  magnitude: number; horizon: string; reason: string; invalidation: string;
};

export function mapBenefit(doc: any): NewsBenefit | null {
  const ticker = text(doc.ticker, 12).toUpperCase();
  const direction = doc.direction === "benefit" || doc.direction === "harm" ? doc.direction : null;
  const magnitude = finite(doc.magnitude);
  if (!ticker || !direction || magnitude == null || magnitude < 0 || magnitude > 1) return null;
  return {
    date: text(doc.date, 10), ticker, direction, magnitude,
    horizon: text(doc.horizon, 5) || "T+1",
    reason: text(doc.reason, 140), invalidation: text(doc.invalidation, 160),
  };
}

export type ResearchData = {
  status: "ok" | "unconfigured" | "unavailable"; warnings: string[];
  snapshot: any | null; runs: any[]; funnel: any[]; theses: ResearchThesis[];
  metrics: ResearchMetric[]; evaluationStatus: any[];
  promotionStatus: any[];
  benefits: NewsBenefit[]; benefitDate: string | null;
  benefitResolved: number; benefitHitRate: number | null;
};

export async function getFmResearch(): Promise<ResearchData> {
  const empty: ResearchData = {
    status: "unconfigured", warnings: [], snapshot: null, runs: [], funnel: [],
    theses: [], metrics: [], evaluationStatus: [], promotionStatus: [],
    benefits: [], benefitDate: null, benefitResolved: 0, benefitHitRate: null,
  };
  if (!isMongoConfigured()) return empty;
  try {
    const db = await getUpstreamDb("algo_trading");
    const warnings: string[] = [];
    async function read(name: string, query: object, sort: Record<string, 1 | -1>, limit: number) {
      try {
        return await db.collection(name).find(query).sort(sort).limit(limit).maxTimeMS(5000).toArray();
      } catch {
        warnings.push(`${name}: unavailable`);
        return [];
      }
    }
    const [snapshots, runs, theses, outcomes, evaluationStatus, promotionStatus] = await Promise.all([
      read("fm_research_snapshots", {}, { as_of: -1 }, 1),
      read("run_logs", { schema_version: 2 }, { createdAt: -1 }, 14),
      read("fm_research_theses", {}, { generated_at: -1 }, 30),
      read("fm_research_outcomes", { status: "resolved" }, { resolved_at: -1 }, 2000),
      read("fm_research_evaluation_status", {}, { checked_at: -1 }, 90),
      read("fm_research_promotion_status", {}, { checked_at: -1 }, 30),
    ]);
    // Daily news-benefit rows (host news-benefit.sh, advisory-only). Latest
    // date only; invalid rows are dropped, never rendered as zeros.
    const benefitDates = await db.collection("news_benefit").distinct("date").catch(() => []);
    const benefitDate = (Array.isArray(benefitDates) ? benefitDates : [])
      .filter((d): d is string => typeof d === "string").sort().slice(-1)[0] ?? null;
    const benefitRows = benefitDate
      ? await read("news_benefit", { date: benefitDate }, { ticker: 1 }, 50) : [];
    const benefitOutcomes = await read("news_benefit_outcomes", {}, { resolved_at: -1 }, 500);
    const benefits = benefitRows.map(mapBenefit).filter((b): b is NewsBenefit => b !== null);
    const resolved = benefitOutcomes.filter((o: any) => typeof o.direction_correct === "boolean");
    const benefitHitRate = resolved.length
      ? resolved.filter((o: any) => o.direction_correct).length / resolved.length : null;
    const ids = Array.from(new Set(theses.map(t => t.snapshot_id)));
    const [evidenceSnapshots, funnel] = await Promise.all([
      ids.length ? read("fm_research_snapshots", { _id: { $in: ids } }, { as_of: -1 }, 30) : [],
      runs.length ? read("fm_funnel", { run_id: runs[0].run_id }, { evaluated_at: 1 }, 300) : [],
    ]);
    const snapshotById = new Map(evidenceSnapshots.map(s => [String(s._id), s]));
    return {
      status: "ok", warnings, snapshot: snapshots[0] ?? null, runs, funnel,
      theses: theses.map(t => mapThesis(t, snapshotById.get(String(t.snapshot_id)))),
      metrics: researchMetrics(outcomes), evaluationStatus,
      promotionStatus, benefits, benefitDate, benefitResolved: resolved.length,
      benefitHitRate,
    };
  } catch {
    return { ...empty, status: "unavailable", warnings: ["Fund Manager data unavailable."] };
  }
}
