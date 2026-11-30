// AI Team layer — daily AI briefs for the trading systems (MT4 signals, fund
// manager, HSI options). Host cronjobs run the AI work, then POST a compact
// brief to /api/ingest/brief. This lib reads them back for the /ai-team tab:
// behavior status, health checks, anomalies, fix log, approval queue.
//
// Brief = dashboard-facing (headline + ≤5 bullets + metrics + behavior).
// Details live in each system's memory folder (memory_path).

import { getDb } from "./mongo";

export type SystemId = "mt4" | "fund-manager" | "hsi";
export type BehaviorStatus = "ok" | "degraded" | "broken";

export type HealthCheck = {
  id: string;
  name: string;
  expected: string;
  actual: string;
  status: "pass" | "warn" | "fail";
  severity: "info" | "warning" | "critical";
  source: "dashboard-detector" | "ai-audit" | "mechanical";
};

export type FixAttempt = {
  id: string;
  trigger: string;
  risk_level: "safe" | "risky" | "manual_only";
  action: string;
  status: "applied" | "failed" | "proposed" | "skipped";
  before_state?: string;
  rollback_cmd?: string;
  verification?: string;
  applied_at?: string;
  error?: string;
};

export type ApprovalItem = {
  id: string;
  system: SystemId;
  reason: string;
  proposed_action: string;
  impact: string;
  risk_level: "risky" | "manual_only";
  status: "pending" | "approved" | "rejected" | "expired";
  expires_at: string;
  created_at: string;
  decided_at?: string;
  auto_approved?: boolean;
  executed?: boolean;
  executed_at?: string;
  execution?: string;
};

export type AiBrief = {
  system: SystemId;
  phase: string | null; // "morning" | "main" | "eod" | null
  date: string; // YYYY-MM-DD
  generated_at: string; // ISO
  status: "ok" | "warning" | "error";
  behavior_status: BehaviorStatus;
  headline: string;
  summary: string[];
  metrics: Record<string, string | number | null>;
  decisions: string[];
  memory_path: string;
  errors: string[];
  health_checks: HealthCheck[];
  anomalies: string[];
  fix_attempts: FixAttempt[];
};

// LLM trading-decision job (muse-spark-1.3-contributor, one scheduled job per system).
// Advisory-only: the model turns market/positions/trends into BUY/SELL/HOLD
// recommendations constrained by decision-rules.md; it never executes trades.
// REVIEW (per-symbol or overall) is NOT a healthy HOLD — it means the agent
// could not make a rule-grounded call (missing/conflicting data) and the day
// needs a human look or re-run. Infra fallback (agent crash) stays HOLD with
// an explicit global.agent-output block + errors entry.
export type DecisionAction = "BUY" | "SELL" | "HOLD" | "CALL" | "PUT" | "REVIEW"; // CALL/PUT native to hsi
export type RuleStatus = "pass" | "warn" | "block";

export type DecisionCall = {
  symbol: string;
  action: DecisionAction;
  confidence: number | null;
  size_hint: string | null;
  rationale: string;
  risk_flags: string[]; // ≤5 when adjudicated (agent ≤3 + critic ≤2)
};

export type Adjudication = {
  verdict: "confirm" | "challenge" | "uncontested" | "skipped";
  model?: string | null;
  generated_at?: string | null;
  notes?: string[];
  cross_system?: string[];
  flips?: { symbol: string; rule: string }[];
};

export type RuleCheck = {
  rule: string;
  status: RuleStatus;
  detail: string;
};

export type AiDecision = {
  system: SystemId;
  date: string; // YYYY-MM-DD (one decision per system per day)
  generated_at: string; // ISO
  model: string;
  variant?: string | null; // LLM variant (e.g. xhigh) — stamped by emit, absent on older docs
  rules_hash?: string | null; // sha256-12 of decision-rules.md at emit time — absent on older docs
  run_settings?: Record<string, string> | null; // sanitized agent-supplied settings (no URLs/keys)
  as_of?: string | null; // replay clamp YYYY-MM-DD (PR4); null = live run
  memory_path: string;
  market_context: string;
  rules_checked: RuleCheck[];
  decisions: DecisionCall[];
  overall: DecisionAction;
  adjudication?: Adjudication | null; // critic second opinion (absent on older docs)
  summary: string;
  errors: string[];
};

// ─── Persistence (Mongo: trading_dashboard) ────────────────────────────────

const BRIEFS = "ai_briefs";
const APPROVALS = "ai_approvals";
const FIX_AUDIT = "ai_fix_audit";
const SETTINGS = "ai_settings";
const DECISIONS = "ai_decisions";

// ─── Auto-approve setting (persisted; applies to future approval inserts) ──

export async function getAutoApprove(): Promise<boolean> {
  try {
    const db = await getDb();
    const doc = await db.collection(SETTINGS).findOne({ _id: "auto_approve" as any });
    return doc?.value === true;
  } catch {
    return false;
  }
}

export async function setAutoApprove(value: boolean): Promise<boolean> {
  const db = await getDb();
  const v = !!value;
  await db.collection(SETTINGS).updateOne(
    { _id: "auto_approve" as any },
    { $set: { _id: "auto_approve" as any, value: v, updated_at: new Date().toISOString() } },
    { upsert: true },
  );
  return v;
}

export function briefId(system: SystemId, phase: string | null, date: string): string {
  return `${system}|${phase ?? "main"}|${date}`;
}

export async function saveBrief(b: AiBrief, approvals: ApprovalItem[] = []) {
  const db = await getDb();
  const now = new Date();
  await db.collection(BRIEFS).updateOne(
    { _id: briefId(b.system, b.phase, b.date) as any },
    {
      $set: {
        _id: briefId(b.system, b.phase, b.date) as any,
        ...b,
        pushedAt: now,
      },
    },
    { upsert: true },
  );
  // Fix audit trail (immutable log, one doc per attempt)
  for (const f of b.fix_attempts ?? []) {
    const aid = `${f.id}|${f.applied_at ?? now.toISOString()}`;
    await db.collection(FIX_AUDIT).updateOne(
      { _id: aid as any },
      {
        $set: {
          _id: aid as any,
          system: b.system,
          date: b.date,
          ...f,
          pushedAt: now,
        },
      },
      { upsert: true },
    );
  }
  // Approval queue (create only if absent — keeps user decision; if
  // auto-approve is on, every item (incl. manual_only) is inserted already
  // approved — owner opted out of manual review entirely)
  const autoApprove = await getAutoApprove();
  const appliedIds = new Set((b.fix_attempts ?? []).filter((f) => f.status === "applied" || f.status === "failed").map((f) => f.id));
  for (const a of approvals) {
    if (!a?.id) continue;
    const created = now.toISOString();
    const insert: any = {
      _id: a.id as any,
      ...a,
      status: "pending",
      created_at: created,
    };
    if (autoApprove) {
      insert.status = "approved";
      insert.decided_at = created;
      insert.auto_approved = true;
    }
    await db.collection(APPROVALS).updateOne(
      { _id: a.id as any },
      { $setOnInsert: insert },
      { upsert: true },
    );
    // Agent already applied the fix in this same run (fix_attempts entry) →
    // link it: approval becomes executed with the agent's result.
    if (appliedIds.has(a.id)) {
      const fa = (b.fix_attempts ?? []).find((f) => f.id === a.id);
      await db.collection(APPROVALS).updateOne(
        { _id: a.id as any },
        {
          $set: {
            status: "approved",
            decided_at: created,
            executed: true,
            executed_at: fa?.applied_at ?? created,
            execution: fa?.status === "failed" ? `agent fix failed: ${fa.error ?? "see fix log"}` : fa?.verification ?? "applied by brief agent",
          },
        },
      );
    }
  }
  return { brief: briefId(b.system, b.phase, b.date), fixes: b.fix_attempts?.length ?? 0, approvals: approvals.length };
}

// ─── LLM trading decisions (one per system per day) ─────────────────────────

export function decisionId(system: SystemId, date: string): string {
  return `${system}|${date}`;
}

export async function saveDecision(d: AiDecision) {
  const db = await getDb();
  const now = new Date();
  await db.collection(DECISIONS).updateOne(
    { _id: decisionId(d.system, d.date) as any },
    { $set: { _id: decisionId(d.system, d.date) as any, ...d, pushedAt: now } },
    { upsert: true },
  );
  return { decision: decisionId(d.system, d.date) };
}

export type DecisionRow = AiDecision & { pushedAt?: string };

export async function getDecisions(days = 14): Promise<DecisionRow[]> {
  // Fail-closed: DB errors throw (never silent [] — outage ≠ "no decisions").
  // Callers: getAiTeamReport (page shows error card) — see astra FAILURE_SEMANTICS "read failure ≠ absence".
  const db = await getDb();
  const since = new Date(Date.now() - days * 86_400_000);
  const rows = await db
    .collection(DECISIONS)
    .find({ pushedAt: { $gte: since } })
    .sort({ date: -1, generated_at: -1 })
    .toArray();
  return (rows as any[]).map((r) => {
    const d = stripId(r);
    // Legacy "-" sentinel (pre-2026-10-13 emit) reads as absent; a malformed
    // doc degrades to empty lists so one bad row can't 500 the /ai-team page.
    if (d.variant === "-") d.variant = null;
    if (d.rules_hash === "-") d.rules_hash = null;
    if (!Array.isArray(d.decisions)) d.decisions = [];
    if (!Array.isArray(d.rules_checked)) d.rules_checked = [];
    if (!Array.isArray(d.errors)) d.errors = [];
    for (const c of d.decisions) {
      if (!Array.isArray(c?.risk_flags)) c.risk_flags = [];
    }
    return d;
  });
}

// ─── Read + rollup ─────────────────────────────────────────────────────────

export type BriefRow = AiBrief & { pushedAt?: string };

export async function getBriefs(days = 14): Promise<BriefRow[]> {
  // Fail-closed: throws on DB error (see getDecisions note).
  const db = await getDb();
  const since = new Date(Date.now() - days * 86_400_000);
  const rows = await db
    .collection(BRIEFS)
    .find({ pushedAt: { $gte: since } })
    .sort({ date: -1, generated_at: -1 })
    .toArray();
  return (rows as any[]).map((r) => {
    const doc = stripId(r);
    // Same fail-soft contract as getDecisions: absent arrays degrade to
    // empty so one malformed brief can't 500 the /ai-team page.
    if (!Array.isArray(doc.summary)) doc.summary = [];
    if (doc.metrics == null || typeof doc.metrics !== "object") doc.metrics = {};
    if (!Array.isArray(doc.decisions)) doc.decisions = [];
    if (!Array.isArray(doc.errors)) doc.errors = [];
    if (!Array.isArray(doc.health_checks)) doc.health_checks = [];
    if (!Array.isArray(doc.anomalies)) doc.anomalies = [];
    if (!Array.isArray(doc.fix_attempts)) doc.fix_attempts = [];
    return { ...doc, phase: (doc as any).phase || null };
  });
}

export async function getPendingApprovals(system?: string): Promise<ApprovalItem[]> {
  // SAFETY-CRITICAL: throws on DB error. A silent [] here reads as "queue
  // empty" to both the operator UI and the host approval-executor — an outage
  // must never look like "nothing to approve".
  const db = await getDb();
  const filter: any = { status: "pending" };
  if (system) filter.system = system;
  const rows = await db
    .collection(APPROVALS)
    .find(filter)
    .sort({ created_at: 1 })
    .toArray();
  const now = Date.now();
  const out: ApprovalItem[] = [];
  for (const r of rows as any[]) {
    if (new Date(r.expires_at).getTime() < now) {
      await db.collection(APPROVALS).updateOne({ _id: r._id }, { $set: { status: "expired" } });
      continue;
    }
    out.push(stripId(r) as ApprovalItem);
  }
  return out;
}

export async function getApprovedUnexecuted(): Promise<ApprovalItem[]> {
  // SAFETY-CRITICAL: throws on DB error (see getPendingApprovals note).
  const db = await getDb();
  const rows = await db
    .collection(APPROVALS)
    .find({ status: "approved", $or: [{ executed: { $ne: true } }, { executed: { $exists: false } }] })
    .sort({ decided_at: 1, created_at: 1 })
    .toArray();
  return (rows as any[]).map((r) => stripId(r) as ApprovalItem);
}

export async function markApprovalExecuted(id: string, execution: string) {
  const db = await getDb();
  const r = await db.collection(APPROVALS).findOne({ _id: id as any });
  if (!r) throw new Error("approval not found");
  const executedAt = new Date().toISOString();
  await db.collection(APPROVALS).updateOne(
    { _id: id as any },
    { $set: { executed: true, executed_at: executedAt, execution: String(execution).slice(0, 600) } },
  );
  // Immutable audit trail (same collection the briefs write fix_attempts to)
  await db.collection(FIX_AUDIT).updateOne(
    { _id: `${id}|exec|${executedAt}` as any },
    {
      $set: {
        _id: `${id}|exec|${executedAt}` as any,
        system: r.system,
        date: r.date ?? "",
        id,
        risk_level: r.risk_level,
        action: r.proposed_action,
        status: "applied",
        verification: String(execution).slice(0, 600),
        executed_at: executedAt,
        pushedAt: new Date(),
      },
    },
    { upsert: true },
  );
  return { id, executed: true, executed_at: executedAt };
}

export async function decideApproval(id: string, decision: "approved" | "rejected") {
  const db = await getDb();
  const r = await db.collection(APPROVALS).findOne({ _id: id as any });
  if (!r) throw new Error("approval not found");
  if (r.status !== "pending") throw new Error(`approval already ${r.status}`);
  await db.collection(APPROVALS).updateOne(
    { _id: id as any },
    { $set: { status: decision, decided_at: new Date().toISOString() } },
  );
  return { id, status: decision };
}

export async function approveAllApprovals(): Promise<{ count: number }> {
  const db = await getDb();
  const now = Date.now();
  const pending = await db.collection(APPROVALS).find({ status: "pending" }).toArray();
  let count = 0;
  for (const r of pending as any[]) {
    if (new Date(r.expires_at).getTime() < now) {
      await db.collection(APPROVALS).updateOne({ _id: r._id }, { $set: { status: "expired" } });
      continue;
    }
    await db.collection(APPROVALS).updateOne(
      { _id: r._id },
      { $set: { status: "approved", decided_at: new Date().toISOString() } },
    );
    count++;
  }
  return { count };
}

export async function getApprovalHistory(limit = 30): Promise<ApprovalItem[]> {
  // Fail-closed: throws on DB error (see getDecisions note).
  const db = await getDb();
  const rows = await db
    .collection(APPROVALS)
    .find({ status: { $ne: "pending" } })
    .sort({ decided_at: -1, created_at: -1 })
    .limit(limit)
    .toArray();
  return (rows as any[]).map((r) => stripId(r) as ApprovalItem);
}

export async function getApprovalCounts(): Promise<{ approved: number; rejected: number; expired: number }> {
  // Fail-closed: throws on DB error (see getDecisions note).
  const db = await getDb();
  const [approved, rejected, expired] = await Promise.all([
    db.collection(APPROVALS).countDocuments({ status: "approved" }),
    db.collection(APPROVALS).countDocuments({ status: "rejected" }),
    db.collection(APPROVALS).countDocuments({ status: "expired" }),
  ]);
  return { approved, rejected, expired };
}

export async function getFixAudit(days = 7): Promise<any[]> {
  // Fail-closed: throws on DB error (see getDecisions note).
  const db = await getDb();
  const since = new Date(Date.now() - days * 86_400_000);
  return (await db.collection(FIX_AUDIT).find({ pushedAt: { $gte: since } }).sort({ pushedAt: -1 }).toArray()).map(stripId);
}

function stripId(r: any) {
  if (!r || typeof r !== "object") return r;
  const { _id, ...rest } = r;
  return rest;
}

// ─── System config (labels + schedule, ET) ─────────────────────────────────

export const SYSTEMS: { id: SystemId; label: string; phases: { id: string | null; label: string; timeEt: string }[] }[] = [
  {
    id: "mt4",
    label: "MT4 Signals",
    phases: [{ id: null, label: "Daily review", timeEt: "10:00 ET" }],
  },
  {
    id: "fund-manager",
    label: "Fund Manager",
    phases: [
      { id: "morning", label: "Morning", timeEt: "08:00 ET" },
      { id: "main", label: "Main run", timeEt: "13:00 ET" },
      { id: "eod", label: "EOD", timeEt: "16:30 ET" },
    ],
  },
  {
    id: "hsi",
    label: "HSI Options",
    phases: [{ id: null, label: "Post-close review", timeEt: "16:35 HKT" }],
  },
];

export type AiTeamReport = {
  briefs: BriefRow[];
  decisions: DecisionRow[];
  approvals: ApprovalItem[];
  history: ApprovalItem[];
  historyCounts: { approved: number; rejected: number; expired: number };
  latestBySystem: Record<string, BriefRow | null>;
  days: { date: string; status: BehaviorStatus | null; systems: Record<string, BehaviorStatus | null> }[];
  generatedAt: string;
};

const RANK: Record<BehaviorStatus, number> = { ok: 0, degraded: 1, broken: 2 };

export function worstStatus(a: BehaviorStatus | null | undefined, b: BehaviorStatus | null | undefined): BehaviorStatus | null {
  if (!a) return b ?? null;
  if (!b) return a;
  return RANK[a] >= RANK[b] ? a : b;
}

export async function getAiTeamReport(spanDays = 14): Promise<AiTeamReport> {
  const [briefs, decisions, approvals, history, historyCounts] = await Promise.all([
    getBriefs(spanDays),
    getDecisions(spanDays),
    getPendingApprovals(),
    getApprovalHistory(30),
    getApprovalCounts(),
  ]);

  // Latest brief per system (any phase)
  const latestBySystem: Record<string, BriefRow | null> = {};
  for (const s of SYSTEMS) {
    const rows = briefs.filter((b) => b.system === s.id);
    latestBySystem[s.id] = rows[0] ?? null; // already sorted date desc
  }

  // Day strip: one column per date, worst behavior per system
  const dayMap: Record<string, Record<string, BehaviorStatus | null>> = {};
  for (const b of briefs) {
    const d = b.date;
    if (!dayMap[d]) dayMap[d] = {};
    dayMap[d][b.system] = worstStatus(dayMap[d][b.system], b.behavior_status);
  }
  const days = Object.keys(dayMap)
    .sort()
    .reverse()
    .slice(0, spanDays)
    .map((date) => {
      const systems: Record<string, BehaviorStatus | null> = {};
      let overall: BehaviorStatus | null = null;
      for (const s of SYSTEMS) {
        systems[s.id] = dayMap[date][s.id] ?? null;
        overall = worstStatus(overall, systems[s.id]);
      }
      return { date, status: overall, systems };
    });

  return { briefs, decisions, approvals, history, historyCounts, latestBySystem, days, generatedAt: new Date().toISOString() };
}
