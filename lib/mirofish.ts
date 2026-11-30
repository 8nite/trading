// MiroFish crowd-rehearsal runs — populated by scripts/mirofish-rehearsal.py
// via POST /api/ingest/mirofish. Decision-grade HSI runs feed the paper option
// gate; this module never executes trades.

import { getDb } from "./mongo";

export type MiroFishVerdict = {
  sentiment: number; // -1..1 net crowd mood
  panic: number; // 0..1
  volatility: "low" | "normal" | "high";
  confidence: number; // 0..1
  summary: string;
};

export type MiroFishGate = {
  action: "normal" | "risk_off";
  triggered: boolean;
  reason: string;
  thresholds: { panic?: number; sentiment?: number };
};

export type MiroFishRun = {
  schema_version?: string;
  run_id?: string;
  date: string;
  run_session?: string;
  target_session?: string;
  generated_at: string;
  status: "ok" | "error" | "dryrun";
  synthetic?: boolean;
  decision_grade?: boolean;
  dashboard_delivered?: boolean;
  project_id?: string | null;
  simulation_id: string | null;
  verdict: MiroFishVerdict | null;
  gate: MiroFishGate | null;
  run: { rounds?: number; total_rounds?: number; actions?: number; runner_status?: string; duration_min?: number } | null;
  seed: {
    news_count?: number;
    top_headlines?: string[];
    iv_tail?: number;
    state_files?: number;
    events?: boolean;
    sha256?: string;
    bytes?: number;
    stale_seed?: boolean;
  } | null;
  summary: string;
  errors: string[];
};

const finite = (v: unknown, lo: number, hi: number) =>
  typeof v === "number" && Number.isFinite(v) && v >= lo && v <= hi;
const positiveInt = (v: unknown) => Number.isInteger(v) && (v as number) > 0;
const isoDate = (v: unknown) => {
  if (typeof v !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(v)) return false;
  const ts = Date.parse(`${v}T00:00:00.000Z`);
  return Number.isFinite(ts) && new Date(ts).toISOString().slice(0, 10) === v;
};

/** Shared dashboard-side gate: only complete, fresh-seeded, delivered runs may become latest/actionable. */
export function isDecisionGradeMiroFishRun(run: MiroFishRun | any): boolean {
  if (!run || run.schema_version !== "hsi-mirofish-rehearsal/v1") return false;
  if (run.status !== "ok" || !Array.isArray(run.errors) || run.errors.length) return false;
  if (run.synthetic !== false || run.decision_grade !== true || run.dashboard_delivered !== true) return false;
  if (typeof run.run_id !== "string" || !run.run_id) return false;
  if (typeof run.project_id !== "string" || !run.project_id) return false;
  if (typeof run.simulation_id !== "string" || !run.simulation_id) return false;
  if (!isoDate(run.run_session) || !isoDate(run.target_session) || !isoDate(run.date)) return false;
  if (run.date !== run.run_session) return false;
  const generated = Date.parse(run.generated_at);
  if (!Number.isFinite(generated)) return false;
  const seed = run.seed;
  if (!seed || typeof seed.sha256 !== "string" || !/^[0-9a-f]{64}$/.test(seed.sha256)) return false;
  if (!positiveInt(seed.bytes) || seed.stale_seed !== false) return false;
  const progress = run.run;
  if (!progress || progress.runner_status !== "completed") return false;
  if (!positiveInt(progress.rounds) || !positiveInt(progress.actions)) return false;
  const v = run.verdict;
  if (!v || !finite(v.sentiment, -1, 1) || !finite(v.panic, 0, 1) || !finite(v.confidence, 0, 1)) return false;
  if (!["low", "normal", "high"].includes(v.volatility)) return false;
  if (typeof v.summary !== "string" || !v.summary || v.summary.length > 200) return false;
  const gate = run.gate;
  if (!gate || !["normal", "risk_off"].includes(gate.action) || typeof gate.reason !== "string") return false;
  return true;
}

export async function getMiroFishLatest(): Promise<MiroFishRun | null> {
  const db = await getDb();
  const snap = await db.collection("mirofish_snapshot").find({ _id: "latest" as any }).limit(1).next().catch(() => null);
  if (!snap) return null;
  return snap as unknown as MiroFishRun;
}

export async function getMiroFishHistory(days = 14): Promise<MiroFishRun[]> {
  const db = await getDb();
  const cutoff = new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);
  const rows = await db
    .collection("mirofish_runs")
    .find({ date: { $gte: cutoff } })
    .sort({ generated_at: -1 })
    .limit(60)
    .toArray()
    .catch(() => []);
  return rows as unknown as MiroFishRun[];
}
