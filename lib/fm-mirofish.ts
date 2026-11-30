// FM MiroFish forecasts — populated by
// ~/financial-assistance/scripts/mirofish/fm_mirofish_forecast.py (+ resolver)
// via POST /api/ingest/fm-mirofish and /api/ingest/fm-mirofish-outcome.
// PAPER PILOT: a fresh bearish T+1 forecast may nudge a native BUY toward HOLD
// (≤0.02 score) and reduce a surviving new BUY by ≤10%. It never creates a
// SELL, initiates a trade, forces an exit, or affects calibrated/core decisions.

import { getDb } from "./mongo";

export type FmMiroFishHorizon = {
  expected_return_bps: number;
  prob_up: number;
  p10_return_bps: number;
  p50_return_bps: number;
  p90_return_bps: number;
  driver_ids: string[];
  invalidation_conditions: string[];
};

export type FmMiroFishForecast = {
  schema_version: string;
  forecast_id: string;
  run_id?: string;
  target: string;
  session_date: string;
  as_of?: string;
  input_snapshot_sha256?: string;
  model?: { name: string; final_reasoning_effort: string; usage?: Record<string, unknown> };
  horizons: Partial<Record<"t1" | "t5" | "t20", FmMiroFishHorizon>>;
};

export type FmMiroFishRun = {
  _id: string;
  date: string;
  generated_at: string;
  status: "ok" | "error" | "dryrun" | "quarantined";
  run_id: string | null;
  simulation_id: string | null;
  forecast: FmMiroFishForecast | null;
  validation_errors: string[];
  snapshot: { sha256?: string; session_date?: string } | null;
  sim: { rounds?: number; actions?: number; runner_status?: string } | null;
  usage_delta: { requests?: number; input_tokens?: number; output_tokens?: number; gateway_stopped?: unknown } | null;
  summary: string;
  errors: string[];
  pushedAt?: Date;
};

export type FmMiroFishOutcome = {
  _id: string;
  forecast_id: string;
  horizon: "t1" | "t5" | "t20";
  session_date: string;
  resolved_for_session: string | null;
  realized_return_bps: number;
  realized_up: boolean;
  prob_up: number | null;
  expected_return_bps: number | null;
  baselines: { zero?: number; prev_dir?: number; trend5?: number };
  resolved_at: string;
};

export type MiroFishSlotStatus = {
  state: "not_due" | "pending" | "running" | "ok" | "clean_skip" | "missed_start" |
    "overdue" | "failed" | "delivery_missing" | "degraded_stale_seed" |
    "calendar_unknown" | "scheduler_missing" | "duplicate_job" | "not_configured";
  session?: string | null;
  detail?: string;
  job_id?: string | null;
  last_run_at?: string | null;
};

export type MiroFishWatchdogStatus = {
  checked_at: string;
  slots: Record<string, MiroFishSlotStatus>;
  retries?: { system: string; session: string; job_id: string; result: string }[];
};

export type FmMiroFishStatus = {
  _id: "latest";
  services: { name: string; up: boolean; ready?: boolean | null; detail: string }[];
  guard_enabled: boolean;
  quota_auth_blocked?: boolean;
  checked_at: string;
  watchdog?: MiroFishWatchdogStatus;
  pushedAt?: Date;
};

export async function getFmMiroFishStatus(): Promise<FmMiroFishStatus | null> {
  const db = await getDb();
  const [doc, watchdog] = await Promise.all([
    db.collection("fm_mirofish_status")
      .find({ _id: "latest" as any }).limit(1).next().catch(() => null),
    db.collection("mirofish_watchdog")
      .find({ _id: "latest" as any }).limit(1).next().catch(() => null),
  ]);
  if (!doc && !watchdog) return null;
  return {
    ...(doc ?? {
      _id: "latest", services: [], guard_enabled: false,
      checked_at: watchdog?.checked_at ?? new Date(0).toISOString(),
    }),
    ...(watchdog ? { watchdog: watchdog as unknown as MiroFishWatchdogStatus } : {}),
  } as FmMiroFishStatus;
}

export async function getFmMiroFishRuns(days = 14, limit = 30): Promise<FmMiroFishRun[]> {
  const db = await getDb();
  const cutoff = new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);
  return db
    .collection("fm_mirofish_runs")
    .find({ date: { $gte: cutoff } })
    .sort({ generated_at: -1 })
    .limit(limit)
    .toArray() as unknown as FmMiroFishRun[];
}

export async function getFmMiroFishOutcomes(days = 90, limit = 200): Promise<FmMiroFishOutcome[]> {
  const db = await getDb();
  const cutoff = new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);
  return db
    .collection("fm_mirofish_outcomes")
    .find({ session_date: { $gte: cutoff } })
    .sort({ session_date: -1 })
    .limit(limit)
    .toArray() as unknown as FmMiroFishOutcome[];
}

// Canonical immutable forecast (plan §7): keyed by the natural identity
// `${target}:${session_date}:${schema_version}` — the embedded forecast inside
// run docs is audit-only and must never be rendered as the forecast of record.
export type FmMiroFishCanonicalForecast = {
  _id: string;
  forecast_id: string;
  forecast: FmMiroFishForecast;
  pushedAt?: Date;
};

export async function getFmMiroFishCanonicalForecasts(
  days = 30,
  limit = 10,
): Promise<FmMiroFishCanonicalForecast[]> {
  const db = await getDb();
  const cutoff = new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);
  return db
    .collection("fm_mirofish_forecasts")
    .find({ "forecast.session_date": { $gte: cutoff } })
    .sort({ "forecast.session_date": -1 })
    .limit(limit)
    .toArray() as unknown as FmMiroFishCanonicalForecast[];
}
