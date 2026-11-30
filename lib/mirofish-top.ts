// MiroFish top layer — shared research supervisor for Fund Manager, HSI
// Options, Polymarket, and MT4 Signals.
//
// The dashboard hooks below are REVIEW REQUESTS, never orders. Bounded
// decision influence lives inside each paper engine's own validated consumer:
// FM score/sizing, HSI entry gate, Polymarket micro-bet advisor. Each engine
// keeps its strategy, sizing, execution gates, freshness rules, and kill switch.
//
// Isolation: one shared service, three isolated configs. Forecasts, prompts,
// calendars, horizons, thresholds, and performance records are never mixed
// across systems. Cross-system exposure is surfaced for awareness only and
// never used to allocate capital (units are not comparable across lots /
// shares / option contracts).

import { getDb } from "./mongo";
import type { FmMiroFishForecast } from "./fm-mirofish";
import { isDecisionGradeMiroFishRun, type MiroFishRun } from "./mirofish";

export type TopSystemId = "fund-manager" | "hsi" | "polymarket" | "mt4";

export type OpportunityKind =
  | "review_requested" // fresh evidence warrants checking a supported setup
  | "risk.review_requested" // an event may threaten a thesis/position
  | "forecast.invalidated"; // supporting evidence/assumptions no longer hold

export type OpportunitySeverity = "info" | "watch" | "high";

export type MiroFishOpportunity = {
  /** stable dedupe key: `${system}:${kind}:${instrument}:${session}` */
  _id: string;
  system: TopSystemId;
  kind: OpportunityKind;
  severity: OpportunitySeverity;
  instrument: string;
  session?: string | null;
  title: string;
  detail: string;
  evidence: {
    forecast_id?: string | null;
    snapshot_sha256?: string | null;
    run_id?: string | null;
    simulation_id?: string | null;
    seed_sha256?: string | null;
    schema_version?: string | null;
    sources: string[];
  };
  created_at: string;
  /** ISO timestamp after which the hook must not become actionable */
  expires_at: string;
  invalidation_conditions: string[];
  /** ingest-only provenance; never an execution directive */
  hook?: { source: string; received_at: string } | null;
  pushedAt?: Date;
};

export type TopLayerSystemStatus = {
  system: TopSystemId;
  label: string;
  mode: "live-pilot" | "shadow" | "context-only";
  detail: string;
  kill_switch: string;
};

export const TOP_LAYER_SYSTEMS: TopLayerSystemStatus[] = [
  {
    system: "fund-manager",
    label: "Fund Manager",
    mode: "live-pilot",
    detail: "Paper: ≤0.02 native-BUY score tilt + ≤10% surviving-BUY size reduction.",
    kill_switch: "FM_MIROFISH_TILT_ENABLED=0; FM_MIROFISH_SIZING_ENABLED=0",
  },
  {
    system: "hsi",
    label: "HSI Options",
    mode: "live-pilot",
    detail: "Paper: risk-off/high-vol verdict shrinks size or blocks quantity-one entries.",
    kill_switch: "mirofish_gate.enabled=false; MIROFISH_ENABLED=0",
  },
  {
    system: "polymarket",
    label: "Polymarket",
    mode: "live-pilot",
    detail: "Paper/mirror: 4h BTC+ETH crowd forecast adjusts directional micro-bet fair value ≤3¢.",
    kill_switch: "ENGINE_MIROFISH_MODE=off; PM_MIROFISH_ENABLED=0",
  },
  {
    system: "mt4",
    label: "MT4 Signals",
    mode: "context-only",
    detail: "Event/crowding context only; per-signal simulation is too slow to gate entries.",
    kill_switch: "MT4_MIROFISH_ENABLED=0",
  },
];

const OPPORTUNITIES = "mirofish_opportunities";

export function dedupeKey(
  system: TopSystemId,
  kind: OpportunityKind,
  instrument: string,
  session: string,
): string {
  const clean = (s: string) =>
    s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 48) || "na";
  return `${system}:${kind}:${clean(instrument)}:${clean(session)}`;
}

export function isExpired(op: Pick<MiroFishOpportunity, "expires_at">, now = new Date()): boolean {
  const ts = Date.parse(op.expires_at);
  return !Number.isFinite(ts) || ts <= now.getTime();
}

// ─── Per-system adapters (pure, testable) ────────────────────────────────

/** FM adapter: only a fresh bearish T+1 (prob_up<0.5 AND exp<0) is actionable. */
export function fmForecastToOpportunities(
  forecast: FmMiroFishForecast | null,
  opts: { created_at?: string; nextSession?: string | null } = {},
): MiroFishOpportunity[] {
  if (!forecast) return [];
  const t1 = forecast.horizons?.t1;
  if (!t1 || typeof t1.prob_up !== "number" || typeof t1.expected_return_bps !== "number") {
    return [];
  }
  const session = forecast.session_date ?? "unknown";
  const createdAt = opts.created_at ?? forecast.as_of ?? `${session}T21:00:00.000Z`;
  const created_at = Number.isFinite(Date.parse(createdAt)) ? createdAt : new Date(0).toISOString();
  if (t1.prob_up < 0.5 && t1.expected_return_bps < 0) {
    return [
      {
        _id: dedupeKey("fund-manager", "risk.review_requested", forecast.target ?? "SPY", session),
        system: "fund-manager",
        kind: "risk.review_requested",
        severity: "watch",
        instrument: forecast.target ?? "SPY",
        session,
        title: `Bearish T+1 crowd outlook for ${forecast.target ?? "SPY"} (${session})`,
        detail: `MiroFish T+1 prob_up=${t1.prob_up}, expected=${t1.expected_return_bps}bps. ` +
          `Eligible new paper BUYs may already be reduced ≤10% by the live pilot. ` +
          `Review thesis exposure before the next session; do not add size on weakness.`,
        evidence: {
          forecast_id: forecast.forecast_id ?? null,
          snapshot_sha256: forecast.input_snapshot_sha256 ?? null,
          sources: ["fm_mirofish_forecasts"],
        },
        created_at,
        expires_at: opts.nextSession
          ? `${opts.nextSession}T21:00:00.000Z`
          : new Date(Date.parse(created_at) + 36 * 3_600_000).toISOString(),
        invalidation_conditions: [
          "forecast superseded by a newer session forecast",
          "official close gaps opposite the bearish lean",
        ],
        hook: null,
      },
    ];
  }
  return [];
}

/** HSI adapter: risk_off gate or high-volatility rehearsal warrants review. */
export function hsiRehearsalToOpportunities(
  run: MiroFishRun | null,
  opts: { created_at?: string } = {},
): MiroFishOpportunity[] {
  if (!run || !isDecisionGradeMiroFishRun(run) || !run.verdict || !run.gate) return [];
  const created_at = opts.created_at ?? run.generated_at;
  const targetExpiry = run.target_session
    ? new Date(`${run.target_session}T16:00:00+08:00`).toISOString()
    : new Date(Date.parse(created_at) + 20 * 3_600_000).toISOString();
  const out: MiroFishOpportunity[] = [];
  if (run.gate.action === "risk_off") {
    out.push({
      _id: dedupeKey("hsi", "risk.review_requested", "HSI", run.date),
      system: "hsi",
      kind: "risk.review_requested",
      severity: "high",
      instrument: "HSI",
      session: run.date,
      title: `HSI crowd risk-off rehearsal (${run.date})`,
      detail: `Panic=${run.verdict.panic.toFixed(2)}, sentiment=${run.verdict.sentiment.toFixed(2)} ` +
        `(${run.gate.reason}). Recheck the native 9-signal model and the live option ` +
        `chain; IV, spread, or conviction gates failing means no trade.`,
      evidence: {
        run_id: run.run_id,
        simulation_id: run.simulation_id,
        seed_sha256: run.seed?.sha256,
        schema_version: run.schema_version,
        sources: ["mirofish_runs"],
      },
      created_at,
      expires_at: targetExpiry,
      invalidation_conditions: [
        "newer rehearsal run supersedes this verdict",
        "native model + chain checks pass with fresh data",
      ],
      hook: null,
    });
  } else if (run.verdict.volatility === "high") {
    out.push({
      _id: dedupeKey("hsi", "review_requested", "HSI", run.date),
      system: "hsi",
      kind: "review_requested",
      severity: "watch",
      instrument: "HSI",
      session: run.date,
      title: `Elevated HSI volatility regime rehearsed (${run.date})`,
      detail: `Crowd expects a high-volatility session with confidence ${run.verdict.confidence.toFixed(2)}. ` +
        `Prefer defined-risk sizing and wider re-price patience per the close-execution policy.`,
      evidence: {
        run_id: run.run_id,
        simulation_id: run.simulation_id,
        seed_sha256: run.seed?.sha256,
        schema_version: run.schema_version,
        sources: ["mirofish_runs"],
      },
      created_at,
      expires_at: targetExpiry,
      invalidation_conditions: ["newer rehearsal run supersedes this verdict"],
      hook: null,
    });
  }
  return out;
}

/**
 * MT4 adapter: there is deliberately NO per-signal simulation — an M1/H1
 * opportunity expires before a crowd run finishes. MT4 hooks arrive only via
 * the validated ingest path (event-driven rehearsal results), never by
 * blocking the signal-api poll/ack flow.
 */
export function mt4ContextToOpportunities(): MiroFishOpportunity[] {
  return [];
}

// ─── Ingested hook validation (advisory-only allowlist) ──────────────────

const SYSTEMS: TopSystemId[] = ["fund-manager", "hsi", "polymarket", "mt4"];
const KINDS: OpportunityKind[] = ["review_requested", "risk.review_requested", "forecast.invalidated"];
const INSTRUMENT_RE = /^[A-Z0-9._-]{1,24}$/;

export function validateIngestedOpportunity(body: any): { errors: string[]; doc: MiroFishOpportunity | null } {
  const errors: string[] = [];
  const system = body?.system;
  const kind = body?.kind;
  const instrumentRaw = String(body?.instrument ?? "").toUpperCase().slice(0, 24);
  const session = String(body?.session ?? body?.date ?? "").slice(0, 10) || null;
  const title = String(body?.title ?? "").slice(0, 140);
  const detail = String(body?.detail ?? "").slice(0, 800);
  const expires_at = String(body?.expires_at ?? "");

  if (!SYSTEMS.includes(system)) errors.push(`system must be one of ${SYSTEMS.join("|")}`);
  if (!KINDS.includes(kind)) errors.push(`kind must be one of ${KINDS.join("|")}`);
  if (!INSTRUMENT_RE.test(instrumentRaw)) errors.push("instrument must match [A-Z0-9._-]{1,24}");
  if (!title) errors.push("title is required (<=140 chars)");
  if (!detail) errors.push("detail is required (<=800 chars)");
  const expTs = Date.parse(expires_at);
  if (!Number.isFinite(expTs)) {
    errors.push("expires_at must be an ISO timestamp");
  } else if (expTs <= Date.now()) {
    errors.push("expires_at is already past — expired hooks are never stored as actionable");
  }
  // Advisory-only allowlist: reject anything shaped like an execution directive.
  for (const banned of ["lots", "shares", "qty", "order", "market_buy", "market_sell", "exec", "shell", "http"]) {
    if (new RegExp(`"${banned}"`, "i").test(JSON.stringify(body ?? {}))) {
      errors.push(`field "${banned}" is not allowed in advisory hooks`);
      break;
    }
  }
  if (errors.length > 0) return { errors, doc: null };

  const created_at = new Date().toISOString();
  const doc: MiroFishOpportunity = {
    _id: dedupeKey(system, kind, instrumentRaw, session ?? created_at.slice(0, 10)),
    system,
    kind,
    severity: body?.severity === "high" ? "high" : body?.severity === "info" ? "info" : "watch",
    instrument: instrumentRaw,
    session,
    title,
    detail,
    evidence: {
      forecast_id: body?.evidence?.forecast_id != null ? String(body.evidence.forecast_id).slice(0, 80) : null,
      snapshot_sha256: body?.evidence?.snapshot_sha256 != null ? String(body.evidence.snapshot_sha256).slice(0, 128) : null,
      run_id: body?.evidence?.run_id != null ? String(body.evidence.run_id).slice(0, 80) : null,
      simulation_id: body?.evidence?.simulation_id != null ? String(body.evidence.simulation_id).slice(0, 80) : null,
      seed_sha256: body?.evidence?.seed_sha256 != null ? String(body.evidence.seed_sha256).slice(0, 64) : null,
      schema_version: body?.evidence?.schema_version != null ? String(body.evidence.schema_version).slice(0, 80) : null,
      sources: Array.isArray(body?.evidence?.sources) ? body.evidence.sources.slice(0, 8).map(String) : [],
    },
    created_at,
    expires_at,
    invalidation_conditions: Array.isArray(body?.invalidation_conditions)
      ? body.invalidation_conditions.slice(0, 5).map((s: any) => String(s).slice(0, 160))
      : [],
    hook: { source: String(body?.hook?.source ?? "external-runner").slice(0, 80), received_at: created_at },
  };
  return { errors: [], doc };
}

// ─── Readers ─────────────────────────────────────────────────────────────

export async function getStoredOpportunities(limit = 30): Promise<MiroFishOpportunity[]> {
  try {
    const db = await getDb();
    return (await db
      .collection(OPPORTUNITIES)
      .find({})
      .sort({ created_at: -1 })
      .limit(limit)
      .toArray()) as unknown as MiroFishOpportunity[];
  } catch {
    return [];
  }
}

export async function getLiveOpportunities(): Promise<{
  generated_at: string;
  opportunities: MiroFishOpportunity[];
  sources: Record<string, string>;
}> {
  const generated_at = new Date().toISOString();
  const opportunities: MiroFishOpportunity[] = [];
  const sources: Record<string, string> = {};
  try {
    const db = await getDb();
    const [canonical, rehearsal, stored] = await Promise.all([
      db.collection("fm_mirofish_forecasts").find({}).sort({ "forecast.session_date": -1 }).limit(1).toArray().catch(() => []),
      db.collection("mirofish_snapshot").find({ _id: "latest" as any }).limit(1).next().catch(() => null),
      getStoredOpportunities(30),
    ]);
    const fc = (canonical[0] as any)?.forecast ?? null;
    if (fc) {
      opportunities.push(...fmForecastToOpportunities(fc));
      sources["fund-manager"] = `fm_mirofish_forecasts:${fc.session_date ?? "?"}`;
    } else {
      sources["fund-manager"] = "fm_mirofish_forecasts:none";
    }
    if (rehearsal) {
      opportunities.push(...hsiRehearsalToOpportunities(rehearsal as unknown as MiroFishRun));
      sources["hsi"] = `mirofish_snapshot:${(rehearsal as any).date ?? "?"}`;
    } else {
      sources["hsi"] = "mirofish_snapshot:none";
    }
    sources["polymarket"] = "engine-advisor:polymarket-mirofish/v1";
    sources["mt4"] = "context-only:no-simulation";
    const live = stored.filter((o) => !isExpired(o, new Date(generated_at)));
    opportunities.push(...live);
    sources["stored"] = `mirofish_opportunities:${live.length}-live`;
  } catch (e: any) {
    sources["error"] = e?.message ?? String(e);
  }
  return {
    generated_at,
    opportunities: opportunities.filter((o) => !isExpired(o, new Date(generated_at))),
    sources,
  };
}
