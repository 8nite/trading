import type { ApprovalItem } from "@/lib/ai-team";

const BADGE: Record<ApprovalItem["status"], string> = { approved: "up", rejected: "down", expired: "muted", pending: "warn" };

function fmtTs(iso: string | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  return `${d.toISOString().slice(0, 16).replace("T", " ")}Z`;
}

export function ApprovalHistory({
  history,
  counts,
}: {
  history: ApprovalItem[];
  counts: { approved: number; rejected: number; expired: number };
}) {
  if (!history.length) return null;
  const { approved, rejected, expired } = counts;
  const showingAll = history.length >= approved + rejected + expired;
  return (
    <div className="card mb-3">
      <details>
        <summary className="px-3 py-2 text-xs uppercase tracking-wider text-fg-2 cursor-pointer select-none flex items-center gap-2">
          <span>Approval history ({history.length}{showingAll ? "" : ` of ${approved + rejected + expired}`})</span>
          <span className="normal-case tracking-normal text-[10px] text-fg-2">
            {approved} approved · {rejected} rejected · {expired} expired
          </span>
        </summary>
        <div className="p-2 grid grid-cols-1 gap-1">
          {history.map((a) => (
            <div key={a.id} className="p-2 rounded border border-line-1 flex flex-col md:flex-row md:items-start gap-2">
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2 mb-1">
                  <span className={`badge ${BADGE[a.status]}`}>{a.status}</span>
                  {a.auto_approved && <span className="badge up">auto</span>}
                  {a.executed && <span className="badge up">executed</span>}
                  <span className="text-xs text-fg-2">{a.system}</span>
                  <span className="font-mono text-[10px] text-fg-2 truncate">{a.id}</span>
                  <span className="ml-auto font-mono text-[10px] text-fg-2 shrink-0">{fmtTs(a.executed_at ?? a.decided_at)}</span>
                </div>
                <div className="text-xs font-medium">{a.proposed_action}</div>
                <div className="text-xs muted mt-0.5">Why: {a.reason}</div>
                {a.execution && <div className="text-xs mt-0.5 font-mono text-fg-2">{a.execution}</div>}
              </div>
            </div>
          ))}
        </div>
      </details>
    </div>
  );
}
