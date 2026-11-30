import type { SocialTradeState } from "@/lib/social";

function fmtUsd(n: number | null | undefined): string {
  if (n == null || !isFinite(n)) return "—";
  return n.toLocaleString(undefined, { maximumFractionDigits: 4 });
}

function ageLabel(ts: string | undefined): string {
  if (!ts) return "—";
  const h = (Date.now() - new Date(ts).getTime()) / 3_600_000;
  if (h < 0) return "now";
  if (h < 48) return `${Math.round(h)}h`;
  return `${Math.round(h / 24)}d`;
}

export function SocialTradesPanel({ state }: { state: SocialTradeState | null }) {
  if (!state) {
    return (
      <div className="px-3 py-2 text-xs muted">
        No social-trade state yet — the trigger engine (scripts/social-signals.py) has not run or is not pushing.
      </div>
    );
  }
  const open = state.trades.filter((t) => t.status === "OPEN");
  const closed = state.trades.filter((t) => t.status === "CLOSED").slice(-10).reverse();

  return (
    <div>
      {state.dryrun && (
        <div className="px-3 py-2 border-b border-line-1">
          <span className="badge warn">dry-run</span>{" "}
          <span className="text-xs text-warn">trigger engine is observing only — no signals published. Flip SOCIAL_TRADING_DRYRUN=0 to arm.</span>
        </div>
      )}
      {!state.dryrun && (
        <div className="px-3 py-2 border-b border-line-1">
          <span className="badge up">live</span>{" "}
          <span className="text-xs">trigger engine is armed — signals publish to signal-api (executor executes).</span>
        </div>
      )}
      {open.length === 0 ? (
        <div className="px-3 py-2 text-xs muted">No open social-triggered trades.</div>
      ) : (
        <div className="overflow-auto max-h-[30vh]">
          <table className="tight">
            <thead>
              <tr>
                <th>Symbol</th>
                <th>Dir</th>
                <th className="text-right">Entry</th>
                <th className="text-right">SL</th>
                <th className="text-right">TP</th>
                <th className="text-right">SVC@Entry</th>
                <th className="text-right">Age</th>
                <th>Expires (time stop)</th>
              </tr>
            </thead>
            <tbody>
              {open.map((t) => (
                <tr key={t.signal_id}>
                  <td className="font-mono">{t.symbol}</td>
                  <td className={t.direction === "LONG" ? "up" : "down"}>{t.direction}</td>
                  <td className="num">{fmtUsd(t.entry)}</td>
                  <td className="num down">{fmtUsd(t.sl)}</td>
                  <td className="num up">{fmtUsd(t.tp)}</td>
                  <td className={`num ${(t.svc_at_entry ?? 0) > 0 ? "up" : "down"}`}>{t.svc_at_entry?.toFixed(3) ?? "—"}</td>
                  <td className="num">{ageLabel(t.triggered_at)}</td>
                  <td className="muted text-xs">{t.expires_at?.slice(0, 16) ?? "—"}Z</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {closed.length > 0 && (
        <>
          <div className="px-3 py-1 border-t border-line-1 text-xs text-fg-2 uppercase tracking-wider">Recently closed (social exits)</div>
          <div className="overflow-auto max-h-[20vh]">
            <table className="tight">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Dir</th>
                  <th className="text-right">Entry</th>
                  <th>Exit reason</th>
                  <th>Closed</th>
                </tr>
              </thead>
              <tbody>
                {closed.map((t) => (
                  <tr key={t.signal_id}>
                    <td className="font-mono">{t.symbol}</td>
                    <td className={t.direction === "LONG" ? "up" : "down"}>{t.direction}</td>
                    <td className="num">{fmtUsd(t.entry)}</td>
                    <td className="text-xs"><span className="badge warn">{t.close_reason ?? "—"}</span></td>
                    <td className="muted text-xs">{t.closed_at?.slice(0, 16) ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      <div className="px-3 py-2 border-t border-line-1 text-xs muted">
        Exit plan: SL/TP baked into the order (ATR14(H1) × 1.5 / × 3.0, RR 2:1) · time stop CLOSE after 48h · momentum stop on SVC flip or &gt;60% decay. Engine: scripts/social-signals.py.
      </div>
    </div>
  );
}
