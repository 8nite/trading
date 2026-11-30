import { getAiTeamReport, SYSTEMS, type BehaviorStatus, type BriefRow, type HealthCheck, type AiTeamReport, type DecisionRow } from "@/lib/ai-team";
import { getFmDecisionJournalCards, type FmDecisionCard } from "@/lib/fm-oversight";
import { ApprovalQueue } from "@/components/ApprovalQueue";
import { ApprovalHistory } from "@/components/ApprovalHistory";

export const dynamic = "force-dynamic";
export const revalidate = 0;

const BEHAVIOR_LABEL: Record<BehaviorStatus, string> = { ok: "OK", degraded: "DEGRADED", broken: "BROKEN" };
const BEHAVIOR_BADGE: Record<BehaviorStatus, string> = { ok: "up", degraded: "warn", broken: "down" };
const CHECK_BADGE: Record<HealthCheck["status"], string> = { pass: "up", warn: "warn", fail: "down" };
const FIX_BADGE: Record<string, string> = { applied: "up", proposed: "warn", failed: "down", skipped: "muted" };
const ACTION_BADGE: Record<string, string> = { BUY: "up", SELL: "down", HOLD: "muted", CALL: "up", PUT: "down", REVIEW: "warn" };
const RULE_BADGE: Record<string, string> = { pass: "up", warn: "warn", block: "down" };

function fmtTs(iso: string | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  const ago = Math.floor((Date.now() - d.getTime()) / 1000);
  const agoStr =
    ago < 60 ? `${ago}s ago` : ago < 3600 ? `${Math.floor(ago / 60)}m ago` : ago < 86400 ? `${Math.floor(ago / 3600)}h ago` : `${Math.floor(ago / 86400)}d ago`;
  return `${d.toISOString().slice(0, 16).replace("T", " ")}Z (${agoStr})`;
}

function metricValue(v: string | number | null | undefined): string {
  if (v == null) return "—";
  if (typeof v === "number") {
    if (Math.abs(v) >= 1000) return v.toLocaleString(undefined, { maximumFractionDigits: 0 });
    return v.toLocaleString(undefined, { maximumFractionDigits: 3 });
  }
  return String(v);
}

function BehaviorDot({ status }: { status: BehaviorStatus }) {
  const color = { ok: "#26a69a", degraded: "#f5a623", broken: "#ef5350" }[status];
  return <span className="inline-block w-2 h-2 rounded-full" style={{ background: color, boxShadow: `0 0 4px ${color}` }} />;
}

function HealthChecks({ checks }: { checks: HealthCheck[] }) {
  const fails = checks.filter((c) => c.status !== "pass");
  if (!checks.length) return null;
  return (
    <div className="mt-2 border-t border-line-1 pt-2">
      <details>
        <summary className="text-[10px] uppercase tracking-wider text-fg-2 cursor-pointer select-none">
          Health checks ({fails.length}/{checks.length} failing)
        </summary>
        <div className="mt-1.5 grid gap-1">
          {fails.length === 0 && <div className="text-xs muted">All checks passed</div>}
          {fails.map((c, i) => (
            <div key={`${c.id}-${i}`} className="text-xs rounded px-2 py-1 bg-[#141922]">
              <div className="flex items-center gap-1.5">
                <span className={`badge ${CHECK_BADGE[c.status]}`}>{c.status}</span>
                <span className="font-medium">{c.name}</span>
                <span className="ml-auto text-[10px] text-fg-2">{c.source}</span>
              </div>
              <div className="muted mt-0.5">expected: {c.expected}</div>
              <div className={c.status === "pass" ? "muted mt-0.5" : "text-warn mt-0.5"}>actual: {c.actual}</div>
            </div>
          ))}
          {checks.filter((c) => c.status === "pass").length > 0 && (
            <div className="text-[10px] text-fg-2">+ {checks.filter((c) => c.status === "pass").length} passed (hidden)</div>
          )}
        </div>
      </details>
    </div>
  );
}

function FixLog({ fixes }: { fixes: BriefRow["fix_attempts"] }) {
  if (!fixes?.length) return null;
  const active = fixes.filter((f) => f.status !== "skipped");
  if (!active.length) return null;
  return (
    <div className="mt-2 border-t border-line-1 pt-2">
      <details open={active.some((f) => f.status === "failed")}>
        <summary className="text-[10px] uppercase tracking-wider text-fg-2 cursor-pointer select-none">
          Fix log ({active.length})
        </summary>
        <div className="mt-1.5 grid gap-1">
          {active.map((f, i) => (
            <div key={`${f.id}-${i}`} className="text-xs rounded px-2 py-1 bg-[#141922]">
              <div className="flex items-center gap-1.5">
                <span className={`badge ${FIX_BADGE[f.status]}`}>{f.status}</span>
                <span className={`badge ${f.risk_level === "manual_only" ? "down" : f.risk_level === "risky" ? "warn" : "up"}`}>{f.risk_level}</span>
                <span className="font-medium">{f.action}</span>
                {f.applied_at && <span className="ml-auto font-mono text-[10px] text-fg-2">{f.applied_at.slice(0, 16).replace("T", " ")}Z</span>}
              </div>
              <div className="muted mt-0.5">trigger: {f.trigger}</div>
              {f.verification && <div className="muted mt-0.5">verify: {f.verification}</div>}
              {f.error && <div className="text-down mt-0.5">error: {f.error}</div>}
              {f.rollback_cmd && <div className="font-mono text-[10px] text-fg-2 mt-0.5">rollback: {f.rollback_cmd}</div>}
            </div>
          ))}
        </div>
      </details>
    </div>
  );
}

function PhaseCard({ phase, brief }: { phase: { id: string | null; label: string; timeEt: string }; brief: BriefRow | undefined }) {
  if (!brief) {
    return (
      <div className="p-2 rounded border border-line-1 opacity-70">
        <div className="text-xs text-fg-2 mb-1">{phase.label} · {phase.timeEt}</div>
        <div className="text-xs muted">No brief yet today — AI team runs Mon–Fri at this slot</div>
      </div>
    );
  }
  return (
    <div className="p-2 rounded border border-line-1">
      <div className="flex items-center gap-2 mb-1">
        <BehaviorDot status={brief.behavior_status} />
        <span className="text-xs text-fg-2">{phase.label}</span>
        <span className={`badge ${BEHAVIOR_BADGE[brief.behavior_status]}`}>{BEHAVIOR_LABEL[brief.behavior_status]}</span>
        <span className="ml-auto font-mono text-[10px] text-fg-2">{fmtTs(brief.generated_at)}</span>
      </div>
      <div className="text-xs font-medium">{brief.headline}</div>
      <ul className="mt-1 space-y-0.5">
        {brief.summary.map((s, i) => (
          <li key={i} className="text-xs muted">· {s}</li>
        ))}
      </ul>
      {Object.keys(brief.metrics).length > 0 && (
        <div className="mt-1.5 grid grid-cols-3 md:grid-cols-4 gap-x-3 gap-y-0.5">
          {Object.entries(brief.metrics).map(([k, v]) => (
            <div key={k} className="flex justify-between gap-1">
              <span className="text-[10px] text-fg-2 uppercase tracking-wider truncate">{k}</span>
              <span className="font-mono text-xs">{metricValue(v)}</span>
            </div>
          ))}
        </div>
      )}
      {brief.anomalies.length > 0 && (
        <div className="mt-1.5 text-xs">
          <span className="text-warn">Anomalies:</span>
          <ul className="ml-3 space-y-0.5">
            {brief.anomalies.map((a, i) => (
              <li key={i} className="muted">· {a}</li>
            ))}
          </ul>
        </div>
      )}
      {brief.errors.length > 0 && (
        <div className="mt-1.5 text-xs text-down">errors: {brief.errors.join(" · ")}</div>
      )}
      <HealthChecks checks={brief.health_checks} />
      <FixLog fixes={brief.fix_attempts} />
      <div className="mt-1.5 text-[10px] text-fg-2 font-mono truncate" title={brief.memory_path}>
        details: {brief.memory_path || "—"}
      </div>
    </div>
  );
}

function SystemSection({ system, briefs }: { system: (typeof SYSTEMS)[number]; briefs: BriefRow[] }) {
  const today = new Date().toISOString().slice(0, 10);
  const sysBriefs = briefs.filter((b) => b.system === system.id);
  return (
    <div className="card p-3 mb-3">
      <div className="flex items-center justify-between mb-2">
        <span className="text-sm font-medium">{system.label}</span>
        <span className="text-[10px] text-fg-2 font-mono">
          {system.phases.map((p) => p.timeEt).join(" · ")}
        </span>
      </div>
      <div className="grid grid-cols-1 gap-2">
        {system.phases.map((p) => {
          const brief = sysBriefs.find((b) => (b.phase ?? "main") === (p.id ?? "main"));
          return <PhaseCard key={p.id ?? "main"} phase={p} brief={brief} />;
        })}
        {sysBriefs.length === 0 && (
          <div className="text-xs muted px-2 py-4 text-center border border-dashed border-line-1 rounded">
            No AI briefs yet for {system.label}. First run: {today} {system.phases[0].timeEt}.
          </div>
        )}
      </div>
    </div>
  );
}

function DecisionCard({ d }: { d: DecisionRow }) {
  const label: Record<string, string> = { mt4: "MT4 Signals", "fund-manager": "Fund Manager", hsi: "HSI Options" };
  const blocks = d.rules_checked.filter((r) => r.status === "block");
  return (
    <div className="rounded border border-line-1 p-2">
      <div className="flex items-center gap-2 mb-1">
        <span className="text-xs font-medium">{label[d.system] ?? d.system}</span>
        <span className={`badge ${ACTION_BADGE[d.overall]}`}>{d.overall}</span>
        <span className="text-[10px] text-fg-2">{d.date}</span>
        <span className="ml-auto font-mono text-[10px] text-fg-2">{fmtTs(d.generated_at)}</span>
      </div>
      <div className="text-xs muted mb-1.5">{d.market_context}</div>
      {d.adjudication && (
        <div className="mb-1.5 flex items-center gap-1.5 text-[11px]">
          <span className={`badge ${d.adjudication.verdict === "challenge" ? "warn" : "muted"}`}>
            critic: {d.adjudication.verdict}
          </span>
          {(d.adjudication.notes ?? []).slice(0, 2).map((n, i) => (
            <span key={i} className="muted truncate" title={n}>{n}</span>
          ))}
          {(d.adjudication.flips?.length ?? 0) > 0 && (
            <span className="text-warn">{d.adjudication.flips!.length} flip(s)</span>
          )}
        </div>
      )}
      <div className="grid gap-1.5">
        {d.decisions.map((c, i) => (
          <div key={`${c.symbol}-${i}`} className="rounded bg-[#141922] px-2 py-1.5">
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs font-medium">{c.symbol}</span>
              <span className={`badge ${ACTION_BADGE[c.action]}`}>{c.action}</span>
              {c.confidence != null && (
                <span className="font-mono text-[10px] text-fg-2">{Math.round(c.confidence * 100)}%</span>
              )}
              {c.size_hint && <span className="text-[10px] text-fg-2">{c.size_hint}</span>}
            </div>
            <div className="text-xs muted mt-0.5">{c.rationale}</div>
            {c.risk_flags.length > 0 && (
              <div className="mt-0.5 flex flex-wrap gap-1">
                {c.risk_flags.map((f, j) => (
                  <span key={j} className="text-[10px] text-warn rounded bg-[#1d2330] px-1 py-px">{f}</span>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>
      {d.rules_checked.length > 0 && (
        <div className="mt-1.5">
          <details>
            <summary className="text-[10px] uppercase tracking-wider text-fg-2 cursor-pointer select-none">
              Rules checked ({blocks.length} blocked)
            </summary>
            <div className="mt-1 grid gap-0.5">
              {d.rules_checked.map((r, i) => (
                <div key={`${r.rule}-${i}`} className="flex items-start gap-1.5 text-xs">
                  <span className={`badge ${RULE_BADGE[r.status]}`}>{r.status}</span>
                  <span className="font-mono text-[10px] text-fg-2 mt-px">{r.rule}</span>
                  <span className="muted text-[11px]">{r.detail}</span>
                </div>
              ))}
            </div>
          </details>
        </div>
      )}
      {d.errors.length > 0 && <div className="mt-1 text-xs text-down">errors: {d.errors.join(" · ")}</div>}
      <div className="mt-1.5 text-[10px] text-fg-2 font-mono truncate" title={d.memory_path}>
        details: {d.memory_path || "—"}
      </div>
    </div>
  );
}

const DECISION_OPEN_DAYS = 3;

function DecisionSection({ decisions }: { decisions: DecisionRow[] }) {
  if (!decisions.length) return null;
  // Recent days render inline; older days collapse so the 14-day window
  // doesn't bury today's calls (the page had grown to ~750KB of HTML).
  const dates = [...new Set(decisions.map((d) => d.date))];
  const openDates = new Set(dates.slice(0, DECISION_OPEN_DAYS));
  const older = decisions.filter((d) => !openDates.has(d.date));
  return (
    <div className="card p-3 mb-3">
      <div className="text-xs uppercase tracking-wider text-fg-2 mb-2 flex justify-between">
        <span>LLM decisions — muse-spark-1.3-contributor (advisory, never executes)</span>
        <span className="normal-case tracking-normal text-fg-2">BUY · SELL · HOLD · REVIEW</span>
      </div>
      <div className="grid gap-2">
        {decisions
          .filter((d) => openDates.has(d.date))
          .map((d) => (
            <DecisionCard key={`${d.system}-${d.date}`} d={d} />
          ))}
      </div>
      {older.length > 0 && (
        <div className="mt-2">
          <details>
            <summary className="text-[10px] uppercase tracking-wider text-fg-2 cursor-pointer select-none">
              Older decisions — {older.length} card(s), {dates.length - DECISION_OPEN_DAYS} day(s) back to {dates[dates.length - 1]}
            </summary>
            <div className="mt-2 grid gap-2">
              {older.map((d) => (
                <DecisionCard key={`${d.system}-${d.date}`} d={d} />
              ))}
            </div>
          </details>
        </div>
      )}
    </div>
  );
}

function DecisionJournalSection({ cards }: { cards: FmDecisionCard[] }) {
  if (!cards.length) {
    return (
      <div className="card p-3 mb-3">
        <div className="text-xs uppercase tracking-wider text-fg-2 mb-2">Decision Journal — pending → resolved</div>
        <div className="muted text-xs">No decision-journal cards yet (FM_DECISION_JOURNAL flag off or no decisions journaled).</div>
      </div>
    );
  }
  const pending = cards.filter((c) => c.status === "pending");
  const resolved = cards.filter((c) => c.status === "resolved");
  const fmtPct = (v: number | null | undefined): string =>
    v == null ? "—" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(2)}%`;

  return (
    <div className="card p-3 mb-3">
      <div className="text-xs uppercase tracking-wider text-fg-2 mb-2 flex justify-between">
        <span>Decision Journal — pending → resolved</span>
        <span className="normal-case tracking-normal text-fg-2">
          {pending.length} pending · {resolved.length} resolved
        </span>
      </div>

      {pending.length > 0 && (
        <>
          <div className="text-[10px] uppercase tracking-wider text-warn mt-1 mb-1">Pending (awaiting resolution)</div>
          <div className="grid gap-1.5 mb-2">
            {pending.map((c) => (
              <div key={c.id} className="rounded border border-line-1 px-2 py-1.5 opacity-90">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className={`badge ${ACTION_BADGE[c.action] ?? "muted"}`}>{c.action}</span>
                  <span className="font-mono text-xs font-medium">{c.ticker}</span>
                  <span className="text-[10px] text-fg-2">as_of {c.asOf || "—"}</span>
                  <span className="badge warn ml-auto">pending</span>
                </div>
                <div className="flex items-center gap-3 mt-0.5 text-[10px] text-fg-2 font-mono">
                  {c.scores && Object.entries(c.scores).map(([k, v]) => (
                    <span key={k}>{k} {v.toFixed(2)}</span>
                  ))}
                  {c.thesisHash && <span title={c.thesisHash}>thesis {c.thesisHash.slice(0, 8)}</span>}
                </div>
              </div>
            ))}
          </div>
        </>
      )}

      {resolved.length > 0 && (
        <>
          <div className="text-[10px] uppercase tracking-wider text-up mt-1 mb-1">Resolved (return · alpha · lesson)</div>
          <div className="grid gap-1.5">
            {resolved.map((c) => (
              <div key={c.id} className="rounded border border-line-1 px-2 py-1.5">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className={`badge ${ACTION_BADGE[c.action] ?? "muted"}`}>{c.action}</span>
                  <span className="font-mono text-xs font-medium">{c.ticker}</span>
                  <span className="text-[10px] text-fg-2">as_of {c.asOf || "—"}</span>
                  <span className={`font-mono text-[11px] ${(c.realizedReturn ?? 0) >= 0 ? "up" : "down"}`}>ret {fmtPct(c.realizedReturn)}</span>
                  <span className={`font-mono text-[11px] ${(c.alpha ?? 0) >= 0 ? "up" : "down"}`}>α {fmtPct(c.alpha)}</span>
                  <span className="badge up ml-auto">resolved</span>
                </div>
                {c.lesson ? (
                  <div className="text-xs muted mt-0.5">{c.lesson}</div>
                ) : (
                  <div className="text-[10px] text-fg-2 mt-0.5">
                    lesson deferred{c.lessonStatus ? ` (${c.lessonStatus})` : ""}{c.skipCode ? ` · skip: ${c.skipCode}` : ""}
                  </div>
                )}
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function DayStrip({ days }: { days: AiTeamReport["days"] }) {
  if (!days.length) return null;
  const color: Record<BehaviorStatus | "none", string> = { ok: "#26a69a", degraded: "#f5a623", broken: "#ef5350", none: "#1d2330" };
  return (
    <div className="card p-3 mb-3">
      <div className="text-xs uppercase tracking-wider text-fg-2 mb-2 flex justify-between">
        <span>Behavior — last 14 workdays (worst per day)</span>
        <span className="normal-case tracking-normal text-fg-2">ok · degraded · broken · no run</span>
      </div>
      <div className="flex gap-1.5 overflow-x-auto pb-1">
        {days.map((d) => (
          <div key={d.date} className="flex flex-col items-center gap-1 shrink-0">
            <div
              className="w-5 h-8 rounded-sm cursor-pointer"
              style={{ background: color[d.status ?? "none"] }}
              title={`${d.date}: ${Object.entries(d.systems).map(([s, v]) => `${s}=${v ?? "none"}`).join(", ")}`}
            />
            <span className="text-[9px] text-fg-2 font-mono">{d.date.slice(5)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export default async function AiTeamPage() {
  const [reportRes, journalRes] = await Promise.allSettled([
    getAiTeamReport(14),
    getFmDecisionJournalCards(20),
  ]);
  const report = reportRes.status === "fulfilled" ? reportRes.value : null;
  if (!report) {
    const msg = reportRes.status === "rejected" ? String((reportRes as any).reason?.message ?? reportRes.reason) : "no data";
    return (
      <div className="card p-3 border-down/40">
        <div className="text-down text-xs font-mono">{msg}</div>
      </div>
    );
  }
  // Decision journal (E1/C3): pending → resolved cards from algo_trading.fm_decisions.
  const journalCards = journalRes.status === "fulfilled" ? journalRes.value : [];
  const today = new Date().toISOString().slice(0, 10);
  const briefsToday = report.briefs.filter((b) => b.date === today);
  const broken = briefsToday.some((b) => b.behavior_status === "broken");
  const degraded = briefsToday.some((b) => b.behavior_status === "degraded");

  return (
    <div>
      <div className="flex items-center justify-between mb-3">
        <h1 className="text-lg font-medium">AI Team</h1>
        <span className="text-xs text-fg-2">daily AI briefs · behavior + fixes · details in memory · {report.generatedAt.slice(0, 16).replace("T", " ")}Z</span>
      </div>

      <div className="card mb-3 px-3 py-2 flex items-center gap-3">
        <span className={`badge ${broken ? "down" : degraded ? "warn" : "up"}`}>
          {broken ? "BROKEN" : degraded ? "DEGRADED" : "OK"}
        </span>
        <span className="text-xs text-fg-2">
          {briefsToday.length} brief(s) today · {report.approvals.length} pending approval(s)
        </span>
        <span className="ml-auto text-[10px] text-fg-2">latest run: {fmtTs(report.briefs[0]?.generated_at)}</span>
      </div>

      <ApprovalQueue approvals={report.approvals} />

      <ApprovalHistory history={report.history} counts={report.historyCounts} />

      <DecisionJournalSection cards={journalCards} />

      <DayStrip days={report.days} />

      <DecisionSection decisions={report.decisions} />

      {SYSTEMS.map((s) => (
        <SystemSection key={s.id} system={s} briefs={report.briefs} />
      ))}
    </div>
  );
}
