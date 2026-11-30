"use client";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import type { ApprovalItem } from "@/lib/ai-team";

export function ApprovalQueue({ approvals }: { approvals: ApprovalItem[] }) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [autoApprove, setAutoApprove] = useState<boolean | null>(null);
  const [savingAuto, setSavingAuto] = useState(false);

  useEffect(() => {
    fetch("/api/ai-team/settings")
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then((j) => {
        if (typeof j?.autoApprove === "boolean") setAutoApprove(j.autoApprove);
      })
      .catch(() => {
        // Settings fetch failed — still show the queue with auto-approve off
        setAutoApprove(false);
      });
  }, []);

  async function decide(id: string, decision: "approved" | "rejected") {
    setBusy(id);
    setError(null);
    try {
      const r = await fetch("/api/ai-team/approve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id, decision }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j?.error ?? `HTTP ${r.status}`);
      router.refresh();
    } catch (e: any) {
      setError(e?.message ?? "failed");
    } finally {
      setBusy(null);
    }
  }

  async function approveAll() {
    setBusy("all");
    setError(null);
    try {
      const r = await fetch("/api/ai-team/approve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ all: true }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j?.error ?? `HTTP ${r.status}`);
      router.refresh();
    } catch (e: any) {
      setError(e?.message ?? "failed");
    } finally {
      setBusy(null);
    }
  }

  async function toggleAuto() {
    if (savingAuto || autoApprove === null) return;
    setSavingAuto(true);
    setError(null);
    const next = !autoApprove;
    try {
      const r = await fetch("/api/ai-team/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ autoApprove: next }),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j?.error ?? `HTTP ${r.status}`);
      setAutoApprove(next);
      router.refresh();
    } catch (e: any) {
      setError(e?.message ?? "failed");
    } finally {
      setSavingAuto(false);
    }
  }

  if (autoApprove === null) {
    // Settings still loading — keep the queue visible (with actions disabled)
    // so a slow /api/ai-team/settings never reads as "no approvals section".
    return (
      <div className="card mb-3 border-warn">
        <div className="px-3 py-2 border-b border-line-1 flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <span className="text-xs uppercase tracking-wider text-warn">Pending Approvals ({approvals.length})</span>
          <span className="text-[11px] text-fg-2 normal-case tracking-normal">loading settings…</span>
        </div>
        <div className="p-2 text-xs muted px-2 py-2">Loading approval settings…</div>
      </div>
    );
  }

  return (
    <div className="card mb-3 border-warn">
      <div className="px-3 py-2 border-b border-line-1 flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <span className="text-xs uppercase tracking-wider text-warn">Pending Approvals ({approvals.length})</span>
        {approvals.length > 0 && (
          <button
            disabled={busy === "all"}
            onClick={approveAll}
            className="px-2.5 py-0.5 text-[11px] rounded bg-[rgba(38,166,154,0.15)] text-up hover:bg-[rgba(38,166,154,0.25)] disabled:opacity-50"
          >
            {busy === "all" ? "…" : "Approve all"}
          </button>
        )}
        {approvals.length === 0 && !autoApprove && (
          <span className="text-[11px] text-fg-2 normal-case tracking-normal">queue empty · nothing awaiting your decision</span>
        )}
        <label className="ml-auto flex items-center gap-2 text-[11px] text-fg-2 cursor-pointer select-none">
          <span>Auto-approve all</span>
          <button
            role="switch"
            aria-checked={autoApprove === true}
            disabled={savingAuto || autoApprove === null}
            onClick={toggleAuto}
            className={`relative w-8 h-[18px] rounded-full transition-colors disabled:opacity-50 ${autoApprove === true ? "bg-[#26a69a]" : "bg-[#2a3343]"}`}
          >
            <span
              className={`absolute top-[2px] w-[14px] h-[14px] rounded-full bg-white transition-all ${autoApprove === true ? "left-[16px]" : "left-[2px]"}`}
            />
          </button>
        </label>
      </div>
      <div className="p-2 grid grid-cols-1 gap-2">
        {approvals.map((a) => (
          <div key={a.id} className="p-2 rounded border border-line-1 flex flex-col md:flex-row md:items-start gap-2">
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 mb-1">
                <span className={`badge ${a.risk_level === "manual_only" ? "down" : "warn"}`}>{a.risk_level}</span>
                <span className="text-xs text-fg-2">{a.system}</span>
                <span className="font-mono text-[10px] text-fg-2 truncate">{a.id}</span>
              </div>
              <div className="text-xs font-medium">{a.proposed_action}</div>
              <div className="text-xs muted mt-0.5">Why: {a.reason}</div>
              <div className="text-xs muted mt-0.5">Impact: {a.impact}</div>
              <div className="text-[10px] text-fg-2 mt-1 font-mono">expires {a.expires_at.slice(0, 16).replace("T", " ")}Z</div>
            </div>
            <div className="flex gap-2 shrink-0">
              <button
                disabled={busy === a.id}
                onClick={() => decide(a.id, "approved")}
                className="px-3 py-1 text-xs rounded bg-[rgba(38,166,154,0.15)] text-up hover:bg-[rgba(38,166,154,0.25)] disabled:opacity-50"
              >
                {busy === a.id ? "…" : "Approve"}
              </button>
              <button
                disabled={busy === a.id}
                onClick={() => decide(a.id, "rejected")}
                className="px-3 py-1 text-xs rounded bg-[rgba(239,83,80,0.15)] text-down hover:bg-[rgba(239,83,80,0.25)] disabled:opacity-50"
              >
                {busy === a.id ? "…" : "Reject"}
              </button>
            </div>
          </div>
        ))}
        {approvals.length === 0 && (
          <div className="text-xs muted px-2 py-2">
            {autoApprove ? "Auto-approve is ON — all requests (incl. manual_only) auto-approve and execute; nothing waits for you." : "No pending approvals right now."}
          </div>
        )}
        {error && <div className="text-xs text-down px-2">{error}</div>}
      </div>
    </div>
  );
}
