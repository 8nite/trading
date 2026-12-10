import { Suspense } from "react";
import { POLYMARKET_TERMINAL_URL, classifyFill, splitPaperTrades, positionUnrealized, summarizePaperTrades, paperWindowPnl, isStaleOpen, getPolymarketAdvisorStatus } from "@/lib/polymarket";
import { downsample } from "@/lib/equity";
import { EquityCurve } from "@/components/EquityCurve";
import { cachedPolymarketSummary, cachedPolymarketLiveSummary, cachedPolymarketLivePnl, cachedPolymarketMirrorSummary, cachedPolymarketPaperTrades } from "@/lib/cache";
import type { PolymarketLiveFill, LivePnl, WindowOutcome, PolymarketMirrorFill, PaperTrade, PolymarketPosition } from "@/lib/polymarket";

export const dynamic = "force-dynamic";
export const revalidate = 0;

function fmtUsd(n: number | null | undefined): string {
  if (n == null || !isFinite(n)) return "—";
  const sign = n < 0 ? "-" : "";
  return `${sign}$${Math.abs(n).toLocaleString(undefined, { maximumFractionDigits: 2, minimumFractionDigits: 2 })}`;
}

function fmtTs(ts: number | null | undefined): string {
  if (!ts || !isFinite(ts)) return "—";
  return new Date(ts * 1000).toISOString().slice(0, 19).replace("T", " ") + "Z";
}

function shortId(s: string | null | undefined): string {
  if (!s) return "—";
  return s.length > 14 ? `${s.slice(0, 8)}…${s.slice(-4)}` : s;
}

function StatusBadge({ status }: { status: string | null | undefined }) {
  const s = String(status ?? "?");
  const cls = s === "FILLED" || s === "POSTED_FOK" || s === "MATCHED" ? "up" : s === "REJECTED" ? "muted" : s === "POST_FAILED" || s === "TERMINAL" ? "down" : "warn";
  return <span className={`badge ${cls}`}>{s}</span>;
}

function OutcomeBadge({ outcome }: { outcome: WindowOutcome | undefined }) {
  if (outcome === "won") return <span className="badge up">WON</span>;
  if (outcome === "lost") return <span className="badge down">LOST</span>;
  if (outcome === "open") return <span className="badge warn">OPEN</span>;
  if (outcome === "unknown") return <span className="muted" title="settlement unreadable — counted as open risk">?</span>;
  return <span className="muted">—</span>;
}

function FillRow({ f, outcome }: { f: PolymarketLiveFill; outcome: WindowOutcome | undefined }) {
  const notional = (Number(f.size) || 0) * (Number(f.limit_cents) || 0) / 100;
  return (
    <tr className="border-t border-line-1">
      <td className="py-1 px-2 text-xs font-mono">{fmtTs(f.ts)}</td>
      <td className="px-2 text-xs font-mono">{shortId(f.window_id)}</td>
      <td className="px-2 text-xs">{f.side} {f.kind}</td>
      <td className="text-right num text-xs px-2">{f.size ?? "—"} @ {f.limit_cents ?? "—"}¢</td>
      <td className="text-right num text-xs px-2">{f.polymarket_order_id ? fmtUsd(notional) : <span className="muted" title="never reached the venue — $0 moved">— not sent</span>}</td>
      <td className="px-2"><StatusBadge status={f.status} /></td>
      <td className="px-2"><OutcomeBadge outcome={outcome} /></td>
      <td className="px-2 text-xs font-mono" title={f.polymarket_order_id ?? ""}>{shortId(f.polymarket_order_id)}</td>
      <td className="px-2 text-xs muted max-w-[220px] truncate" title={f.reason ?? ""}>{f.reason || "—"}</td>
    </tr>
  );
}

// Streaming sections: the cash-reconciled P&L needs a ~40-Gamma cold
// fan-out, so it (and the outcome badges that depend on it) stream in via
// Suspense instead of blocking first paint. Shared module cache +
// single-flight mean the two sections below share one flight.

function LivePnlSkeleton() {
  return <div className="mx-2 mt-2 p-2 rounded border border-line-1 text-xs muted">Loading live P&amp;L (chain + settlements)…</div>;
}

async function LivePnlPanel() {
  const pnl: LivePnl | null = await cachedPolymarketLivePnl().catch((e: any) => {
    console.warn(`[polymarket-pnl] unavailable: ${e?.message ?? e}`);
    return null;
  });
  if (!pnl?.available) {
    return (
      <div className="mx-2 mt-2 p-2 rounded border border-line-1 text-xs muted">
        Live P&amp;L unavailable right now (chain/RPC or settlement reads failing) — exact dollar-truth stays in the pilot-recon job (Telegram + job logs).
      </div>
    );
  }
  return (
    <div className="mx-2 mt-2 p-2 rounded border border-line-1">
      <div className="flex items-baseline gap-3 flex-wrap">
        <span className="text-xs text-fg-2 uppercase tracking-wider">Live realized P&amp;L (closed)</span>
        <span className={`text-xl font-mono ${(pnl.realizedPnl ?? 0) >= 0 ? "up" : "down"}`}>{fmtUsd(pnl.realizedPnl)}</span>
        <span className="text-xs text-fg-2">pUSD {fmtUsd(pnl.pusdNow)} / funded {fmtUsd(pnl.funded)} (cash out {fmtUsd(pnl.spent)})</span>
      </div>
      <div className="text-xs muted mt-1">
        closed bets: {pnl.closedWins} won / {pnl.closedLosses} lost (bet win rate {pnl.closedWins + pnl.closedLosses > 0 ? Math.round((pnl.closedWins / (pnl.closedWins + pnl.closedLosses)) * 100) : "—"}%) · open risk {fmtUsd(pnl.pendingCost)}
        {pnl.openWindows.length > 0 && <> · in play: {pnl.openWindows.map((w) => `${w.window_id} (${fmtUsd(w.cost)})`).join(", ")}</>}
      </div>
      <div className="text-xs muted mt-0.5">One bet = one token position (a window rarely carries two) · cash identity: (pUSD − funded) + open-window cost · exact modulo ~cents of fees on open orders · as of {new Date(pnl.fetchedAt).toISOString().slice(0, 19).replace("T", " ")}Z</div>
    </div>
  );
}

function LiveLedgerSkeleton() {
  return <div className="px-3 py-2 text-xs muted">Loading live ledger…</div>;
}

async function LiveLedgerTable() {
  const [live, pnl] = await Promise.all([
    cachedPolymarketLiveSummary().catch(() => null),
    cachedPolymarketLivePnl().catch(() => null),
  ]);
  if (!live?.available || live.fills.length === 0) return null;
  const recent = live.fills.slice(0, 100);
  const outcomeOf = (f: PolymarketLiveFill) => pnl?.tokenStatus?.[String(f.token_id ?? "")];
  return (
    <div className="overflow-x-auto">
      <div className="px-3 py-1 text-xs text-fg-2">Live ledger, newest first (showing {recent.length} of {live.status?.total_fills ?? live.fills.length}; Outcome = Gamma settlement per token)</div>
      <div className="max-h-96 overflow-y-auto">
      <table className="tight w-full">
        <thead className="sticky top-0 bg-bg-1">
          <tr className="text-xs text-fg-2">
            <th className="text-left py-1 px-2">Time (UTC)</th>
            <th className="text-left px-2">Window</th>
            <th className="text-left px-2">Side/Kind</th>
            <th className="text-right px-2">Size @ limit</th>
            <th className="text-right px-2">Order $ (limit×size)</th>
            <th className="text-left px-2">Status</th>
            <th className="text-left px-2">Outcome</th>
            <th className="text-left px-2">Order</th>
            <th className="text-left px-2">Reason</th>
          </tr>
        </thead>
        <tbody>
          {recent.map((f) => (
            <FillRow key={f.id} f={f} outcome={outcomeOf(f)} />
          ))}
        </tbody>
      </table>
      </div>
      <div className="px-3 py-2 text-xs muted border-t border-line-1">
        Reading this ledger honestly: FOK = fill-or-kill at send — accepted rows filled at the touch, kills appear as failed ($0 moved, never silent). Rejected rows never reached the venue ($0). Order $ = limit×size at send. In unified parity mode, live mirrors paper&apos;s TAKER BUY entries and RiskManager TRIM SELL FOK exits within wallet/window/R1 equity-floor caps. Off-hours / over-cap / cooldown / slot-held intents never reach this ledger (auto_skip notes in engine logs only). Exact dollar-truth (venue tape + fees + redemptions + R1 floor) is enforced by the 6-hourly pilot-recon.
      </div>
    </div>
  );
}

function TradeStatusBadge({ status }: { status: PaperTrade["status"] }) {
  const cls = status === "WON" ? "up" : status === "LOST" ? "down" : status === "OPEN" ? "warn" : "muted";
  return <span className={`badge ${cls}`}>{status}</span>;
}

function PaperTradeRow({ t }: { t: PaperTrade }) {
  const entry = t.buyShares > 0
    ? `${t.buyShares} @ ${t.buyAvgCents != null ? Math.round(t.buyAvgCents) : "—"}¢ (${fmtUsd(t.buyCostUsd)})`
    : <span className="muted">— no legs in window</span>;
  const exitBits: string[] = [];
  if (t.sellShares > 0) exitBits.push(`${t.sellShares} @ ${t.sellAvgCents != null ? Math.round(t.sellAvgCents) : "—"}¢`);
  if (t.settleCreditedUsd > 0) exitBits.push(`settle +${fmtUsd(t.settleCreditedUsd)}${t.settleOutcome ? ` (${t.settleOutcome})` : ""}`);
  else if (t.settleOutcome) exitBits.push(`settle $0 (${t.settleOutcome}${t.status === "CLOSED" ? ", flat before settlement" : ""})`);
  return (
    <tr className="border-t border-line-1">
      <td className="py-1 px-2 text-xs font-mono" title={t.window_id}>{shortId(t.window_id)}</td>
      <td className="px-2 text-xs font-mono" title={t.entryTs ? new Date(t.entryTs * 1000).toISOString() : ""}>{fmtTs(t.entryTs)}</td>
      <td className="px-2 text-xs font-mono">{entry}</td>
      <td className="px-2 text-xs font-mono" title={t.exitTs ? new Date(t.exitTs * 1000).toISOString() : ""}>
        {exitBits.length > 0 ? `${exitBits.join(" + ")} (${fmtUsd(t.proceedsUsd)})` : <span className="muted">— holding</span>}
        <div className="muted">{t.exitTs ? fmtTs(t.exitTs) : ""}</div>
      </td>
      <td className="text-right num text-xs px-2">{fmtUsd(t.feesUsd)}</td>
      <td className={`text-right num text-xs px-2 ${t.profitUsd >= 0 ? "up" : "down"}`} title={t.status === "UNKNOWN" ? "settlement outside the tape window — exit unknown" : ""}>{fmtUsd(t.profitUsd)}</td>
      <td className="px-2"><TradeStatusBadge status={t.status} /></td>
    </tr>
  );
}

function PaperOpenPositionsTable({ positions, entryTsByWindow, brokerRealized }: { positions: PolymarketPosition[]; entryTsByWindow: Map<string, number | null>; brokerRealized?: number | null }) {
  if (positions.length === 0) return null;
  const rows = [...positions].sort((a, b) => String(a.window_id).localeCompare(String(b.window_id)));
  const nowSec = Date.now() / 1000;
  let totalUnreal = 0, totalCost = 0, stale = 0;
  for (const p of rows) {
    totalCost += Number(p.cost_basis_usd) || 0;
    const u = positionUnrealized(p);
    if (u != null) totalUnreal += u;
    if (isStaleOpen(p.window_id, nowSec)) stale += 1;
  }
  return (
    <div className="overflow-x-auto border-t border-line-1">
      <div className="px-3 py-1 text-xs text-fg-2">Open holdings — still holding, not yet exited ({rows.length} positions · cost {fmtUsd(totalCost)} · unrealized {fmtUsd(totalUnreal)}{stale > 0 && <> · {stale} stale (settlement overdue)</>}{brokerRealized != null && <> · broker realized {fmtUsd(brokerRealized)}</>})</div>
      <div className="max-h-64 overflow-y-auto">
      <table className="tight w-full">
        <thead className="sticky top-0 bg-bg-1">
          <tr className="text-xs text-fg-2">
            <th className="text-left py-1 px-2">Window</th>
            <th className="text-left px-2">Side</th>
            <th className="text-right px-2">Shares</th>
            <th className="text-right px-2">Avg entry</th>
            <th className="text-right px-2">Cost basis</th>
            <th className="text-right px-2">Mark</th>
            <th className="text-right px-2">Unrealized</th>
            <th className="text-left px-2">Entered</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((p) => {
            const u = positionUnrealized(p);
            const staleRow = isStaleOpen(p.window_id, nowSec);
            return (
            <tr key={`${p.window_id}-${p.side}`} className="border-t border-line-1">
              <td className="py-1 px-2 text-xs font-mono" title={p.window_id}>{shortId(p.window_id)}{staleRow && <span className="badge warn ml-1" title="expiry +24h passed but position still open — settlement overdue, not a live quote">stale</span>}</td>
              <td className="px-2 text-xs">{p.side}</td>
              <td className="text-right num text-xs px-2">{p.shares}</td>
              <td className="text-right num text-xs px-2">{Math.round(p.avg_price_cents)}¢</td>
              <td className="text-right num text-xs px-2">{fmtUsd(p.cost_basis_usd)}</td>
              <td className="text-right num text-xs px-2">{p.mark_mid_cents != null && Number.isFinite(Number(p.mark_mid_cents)) ? `${Math.round(Number(p.mark_mid_cents))}¢` : <span className="muted" title={staleRow ? "window long expired — no live book" : "no live quote"}>—</span>}</td>
              <td className={`text-right num text-xs px-2 ${u == null ? "" : u >= 0 ? "up" : "down"}`}>{u == null ? <span className="muted">—</span> : fmtUsd(u)}</td>
              <td className="px-2 text-xs font-mono">{fmtTs(entryTsByWindow.get(p.window_id) ?? null)}</td>
            </tr>
            );
          })}
        </tbody>
      </table>
      </div>
    </div>
  );
}

function PaperUnknownTable({ trades }: { trades: PaperTrade[] }) {
  const { unknown } = splitPaperTrades(trades);
  if (unknown.length === 0) return null;
  const recent = [...unknown].sort((a, b) => b.lastTs - a.lastTs).slice(0, 50);
  const cost = unknown.reduce((s, t) => s + (Number(t.buyCostUsd) || 0), 0);
  return (
    <div className="overflow-x-auto border-t border-line-1">
      <div className="px-3 py-1 text-xs text-fg-2">Too old to settle — entry legs aged out of the fills-1000 / tape-500 window ({unknown.length} windows · cost {fmtUsd(cost)} · showing {recent.length})</div>
      <div className="max-h-64 overflow-y-auto">
      <table className="tight w-full">
        <thead className="sticky top-0 bg-bg-1">
          <tr className="text-xs text-fg-2">
            <th className="text-left py-1 px-2">Window</th>
            <th className="text-left px-2">Entry time</th>
            <th className="text-left px-2">Entry (shares @ avg = cost)</th>
            <th className="text-right px-2">Fees</th>
            <th className="text-right px-2">Partial P&amp;L</th>
            <th className="text-left px-2">Result</th>
          </tr>
        </thead>
        <tbody>
          {recent.map((t) => (
            <tr key={t.window_id} className="border-t border-line-1">
              <td className="py-1 px-2 text-xs font-mono" title={t.window_id}>{shortId(t.window_id)}</td>
              <td className="px-2 text-xs font-mono">{fmtTs(t.entryTs)}</td>
              <td className="px-2 text-xs font-mono">{t.buyShares > 0 ? `${t.buyShares} @ ${t.buyAvgCents != null ? Math.round(t.buyAvgCents) : "—"}¢ (${fmtUsd(t.buyCostUsd)})` : <span className="muted">— legs aged out</span>}</td>
              <td className="text-right num text-xs px-2">{fmtUsd(t.feesUsd)}</td>
              <td className="text-right num text-xs px-2 muted" title="exit unknown — settlement outside the tape window">{fmtUsd(t.profitUsd)}</td>
              <td className="px-2"><TradeStatusBadge status={t.status} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
      <div className="px-3 py-2 text-xs muted border-t border-line-1">
        These windows closed before the tape window — settlement credit is unknowable from the bounded reads, so no earn is booked here. Broker realized P&amp;L above is the ledger truth; this table only proves the entries existed.
      </div>
    </div>
  );
}

async function PaperTables({ brokerRealized }: { brokerRealized?: number | null }) {
  const paper = await cachedPolymarketPaperTrades().catch(() => null);
  // Honest empty state (never a blank card): on engine-slow/down cold loads
  // the 8s budget rejects and the aggregates above stay the ledger truth.
  if (!paper?.available) {
    return (
      <div className="px-3 py-2 text-xs muted">
        Paper trades unavailable right now (engine slow or down) — broker equity / realized P&amp;L above are unaffected and stay the ledger truth.
      </div>
    );
  }
  const entryTsByWindow = new Map(paper.trades.map((t) => [t.window_id, t.entryTs] as const));
  // Positions whose legs aged out of fills-1000 still deserve an entry-time
  // lookup miss → "—", honestly shown (not fabricated).
  return (
    <>
      <PaperTradeHistoryTableInner trades={paper.trades} positions={paper.positions} brokerRealized={brokerRealized} />
      <PaperOpenPositionsTable positions={paper.positions} entryTsByWindow={entryTsByWindow} brokerRealized={brokerRealized} />
      <PaperUnknownTable trades={paper.trades} />
    </>
  );
}

function PaperTradeHistoryTableInner({ trades, positions, brokerRealized }: { trades: PaperTrade[]; positions: PolymarketPosition[]; brokerRealized?: number | null }) {
  const { history, open, unknown } = splitPaperTrades(trades);
  const totals = summarizePaperTrades(trades, positions);
  if (history.length === 0 && positions.length === 0 && unknown.length === 0) return null;
  const recent = history.slice(0, 50);
  const settled = history.filter((t) => t.status === "WON" || t.status === "LOST");
  const wins = history.filter((t) => t.status === "WON").length;
  return (
    <div className="overflow-x-auto">
      <div className="px-3 py-1 text-xs text-fg-2">
        Paper trade history (paired entry + exit + profit), newest first (showing {recent.length} of {history.length} closed
        {settled.length > 0 && <> · settled {wins}W/{settled.length - wins}L</>}
        <> · shown realized {fmtUsd(totals.realizedProfitUsd)}</>
        {brokerRealized != null && <> · broker realized {fmtUsd(brokerRealized)} (ledger truth — shown ⊂ ledger: fills-1000 + tape-500 truncation)</>}
        {totals.openCount > 0 && <> · {totals.openCount} still holding below</>}
        {unknown.length > 0 && <> · {unknown.length} too old to settle below</>})
      </div>
      {recent.length > 0 ? (
      <div className="max-h-96 overflow-y-auto">
      <table className="tight w-full">
        <thead className="sticky top-0 bg-bg-1">
          <tr className="text-xs text-fg-2">
            <th className="text-left py-1 px-2">Window</th>
            <th className="text-left px-2">Entry time</th>
            <th className="text-left px-2">Entry (shares @ avg = cost)</th>
            <th className="text-left px-2">Exit (sells + settle = proceeds)</th>
            <th className="text-right px-2">Fees+gas</th>
            <th className="text-right px-2">Profit</th>
            <th className="text-left px-2">Result</th>
          </tr>
        </thead>
        <tbody>
          {recent.map((t) => (
            <PaperTradeRow key={t.window_id} t={t} />
          ))}
        </tbody>
      </table>
      </div>
      ) : (
        <div className="px-3 py-2 text-xs muted">No paired closes in the fills-1000 window — open holdings and aged-out entries are listed below; broker realized above stays the ledger truth.</div>
      )}
      <div className="px-3 py-2 text-xs muted border-t border-line-1">
        One row = one closed window: entry = BUY legs, exit = SELL legs + $1.00/share settlement credit (winners) / $0 (losers). A $0 settle after a SELL that closed the book means the risk-cap TRIM exited before redemption — CLOSED, not LOST; profit is the sell proceeds. Profit = proceeds − cost − fill fees − gas. No exit legs → still holding below (never guessed flat).
      </div>
    </div>
  );
}

function MirrorBadge({ status }: { status: string | null | undefined }) {
  const s = String(status ?? "?");
  return <span className={`badge ${s === "MIRROR_ACCEPT" ? "up" : "muted"}`}>{s}</span>;
}

function MirrorRow({ f }: { f: PolymarketMirrorFill }) {
  const px = f.avg_fill_cents != null ? Number(f.avg_fill_cents).toFixed(1) : (f.limit_cents ?? "—");
  const sz = f.paper_size && f.paper_size !== f.size ? `${f.size ?? "—"}/${f.paper_size}` : (f.size ?? "—");
  return (
    <tr className="border-t border-line-1">
      <td className="py-1 px-2 text-xs font-mono">{fmtTs(f.ts)}</td>
      <td className="px-2 text-xs font-mono">{shortId(f.window_id)}</td>
      <td className="px-2 text-xs">{f.side} {f.kind}</td>
      <td className="text-right num text-xs px-2">{sz} @ {px}¢</td>
      <td className="px-2"><MirrorBadge status={f.status} /></td>
      <td className="px-2 text-xs muted max-w-[260px] truncate" title={f.reason ?? ""}>{f.reason || "—"}</td>
    </tr>
  );
}

// The tab embeds the canonical terminal from ~/prediction-market verbatim —
// same UI, same live stream. Engine/UI work belongs upstream; this page is a
// frame, not a fork. The live panel above the frame is read-only oversight
// of the real-money auto-pilot (Gate 5): cash-reconciled P&L (chain pUSD +
// Gamma settlement + engine ledger, no venue auth needed) plus engine ledger
// rows + halt/slot state. The 6-hourly pilot-recon job remains the exact
// dollar-truth (venue tape + fees + redemptions); this page reconciles the
// same cash identity from public reads.
export default async function PolymarketPage() {
  // Fast reads block the shell (paper + live ledger ~2s). The slow
  // cash-reconciled P&L (~4-12s cold Gamma fan-out) streams in via Suspense
  // below, so first paint never waits on it.
  const [paper, live, mirror, advisor] = await Promise.all([
    cachedPolymarketSummary().catch(() => null),
    cachedPolymarketLiveSummary().catch((e: any) => ({ available: false as const, reason: e?.message ?? "unreachable", status: null, fills: [], byDay: [], notionalCommittedUsd: 0, filledCount: 0, rejectedCount: 0, failedCount: 0, fetchedAt: new Date().toISOString() })),
    cachedPolymarketMirrorSummary().catch((e: any) => ({ available: false as const, reason: e?.message ?? "unreachable", enabled: false, accepts: 0, skips: 0, todayAccepts: 0, funnel: [], fills: [], fetchedAt: new Date().toISOString() })),
    getPolymarketAdvisorStatus().catch(() => null),
  ]);
  const st = live.available ? live.status : null;
  const halted = !!st?.halt;
  // Honest ledger taxonomy (see classifyFill): counts below describe what the
  // venue actually saw, not what the strategy intended.
  const classes = live.available ? live.fills.map(classifyFill) : [];
  const n = (c: string) => classes.filter((x) => x === c).length;
  const nAccepted = n("accepted"), nManual = n("manual");
  const nRejDepth = n("rejected-depth"), nRejOther = n("rejected-other");
  const nKill = n("failed-kill"), nFailOther = n("failed-other");
  const winPnl = paper ? paperWindowPnl(paper.equityDaily?.length ? paper.equityDaily : paper.equity, paper.broker.deposited) : { pnl7d: null, pnl30d: null };

  return (
    <div>
      <div className="flex items-center justify-between mb-3">
        <h1 className="text-lg font-medium">Polymarket <span className="text-xs text-fg-2 font-normal">paper + live pilot</span></h1>
        <a href={POLYMARKET_TERMINAL_URL} target="_blank" rel="noreferrer" className="text-xs text-fg-2 hover:text-fg-0 underline">
          open in new tab ↗
        </a>
      </div>

      {/* Live pilot — real money */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
          <span>Live pilot <span className="text-fg-2 normal-case tracking-normal">· real money{st?.parity_mode ? " · unified parity" : ""}</span></span>
          {st && <span className={`badge ${st.live_enabled ? "up" : "muted"}`}>{st.live_enabled ? (st.auto_pilot ? "auto-pilot ON" : "manual") : "disabled"}</span>}
        </div>
        {!live.available ? (
          <div className="p-3 text-xs text-warn">
            Live ledger unavailable: {live.reason ?? "unreachable"} — paper below is unaffected.
            {String(live.reason ?? "").includes("404") || String(live.reason ?? "").includes("polymarket 404")
              ? " The engine predates the live endpoints: redeploy the engine image to enable live stats."
              : ""}
          </div>
        ) : (
          <>
            {halted && (
              <div className="px-3 py-2 border-b border-line-1 text-xs down">⛔ HALTED — {st!.halt!.reason}</div>
            )}
            {/* Live P&L — streams in via Suspense (slow cold Gamma fan-out) */}
            <Suspense fallback={<LivePnlSkeleton />}>
              <LivePnlPanel />
            </Suspense>
            <div className="p-2 grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-2">
              {[
                ["venue-accepted (FOK)", `${nAccepted + nManual}${nManual > 0 ? ` (incl. ${nManual} manual)` : ""}`],
                ["rejected pre-venue", `${nRejDepth + nRejOther}${nRejOther > 0 ? ` (depth ${nRejDepth}, other ${nRejOther})` : " (all depth)"}`],
                ["venue kills / failures", `${nKill + nFailOther}${nFailOther > 0 ? ` (FOK-kill ${nKill}, other ${nFailOther})` : " (all FOK-kill, $0)"}`],
                ["committed (order basis)", fmtUsd(live.notionalCommittedUsd)],
                ["today (UTC) vs cap", st ? `${fmtUsd(st.live_notional_today_usd)} / ${fmtUsd(st.daily_cap_usd)}` : "—"],
                ["ledger rows", String(st?.total_fills ?? live.fills.length)],
              ].map(([k, v]) => (
                <div key={k} className="p-2 rounded border border-line-1">
                  <div className="text-xs text-fg-2 mb-0.5">{k}</div>
                  <div className="text-base font-mono">{v}</div>
                </div>
              ))}
            </div>
            <div className="px-3 pb-2 text-xs muted">
              slot: {st && st.slot_held.length > 0 ? `held (${st.slot_held.length}/${st.max_open_windows ?? 1}) — ${st.slot_held.map((s) => s.window_id).join(", ")}` : `free (0/${st?.max_open_windows ?? 1} windows)`}
              {" · "}envelope: {st ? `≤${st.max_single_shares} sh/order · ≤${st.taker_max_price_cents}¢ · gross ${fmtUsd(st.max_gross_usd)}${st.max_window_usd ? ` · ${fmtUsd(st.max_window_usd)}/win` : ""}${st.equity_floor_usd ? ` · R1 floor ${fmtUsd(st.equity_floor_usd)}` : ""}` : "—"}
            </div>
            {live.byDay.length > 0 && (
              <div className="px-3 pb-2">
                <div className="text-xs text-fg-2 mb-1">Live activity by day (UTC)</div>
                <div className="flex flex-wrap gap-2">
                  {live.byDay.slice(-14).map((d) => (
                    <span key={d.date} className="text-xs px-1.5 py-0.5 rounded border border-line-1">
                      <b>{d.date}</b> {d.count} orders · {fmtUsd(d.notional)}
                    </span>
                  ))}
                </div>
              </div>
            )}
            {/* Live ledger — streams in with P&L outcomes via Suspense */}
            <Suspense fallback={<LiveLedgerSkeleton />}>
              <LiveLedgerTable />
            </Suspense>
          </>
        )}
      </div>

      {/* MiroFish paper advisor — bounded directional micro-bet overlay */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
          <span>MiroFish paper advisor <span className="text-fg-2 normal-case tracking-normal">· 4h BTC + ETH crowd forecast</span></span>
          <span className={`badge ${advisor?.effective_mode === "apply" ? "up" : advisor?.effective_mode === "shadow" ? "warn" : "muted"}`}>
            {advisor?.effective_mode ?? "unavailable"}
          </span>
        </div>
        {!advisor ? (
          <div className="p-3 text-xs text-warn">Advisor status unavailable — paper trading continues on the baseline model.</div>
        ) : (
          <div className="p-3">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
              {[
                ["artifact", advisor.latest?.state ?? "missing"],
                ["BTC P(up)", advisor.latest ? `${(advisor.latest.forecasts.BTC.p_up * 100).toFixed(1)}%` : "—"],
                ["ETH P(up)", advisor.latest ? `${(advisor.latest.forecasts.ETH.p_up * 100).toFixed(1)}%` : "—"],
                ["decision delta", `≤${advisor.max_delta_cents}¢`],
              ].map(([k, v]) => (
                <div key={k} className="p-2 rounded border border-line-1">
                  <div className="text-xs text-fg-2 mb-0.5">{k}</div>
                  <div className="text-base font-mono">{v}</div>
                </div>
              ))}
            </div>
            <div className="text-xs muted mt-2">
              {advisor.latest
                ? `run ${advisor.latest.run_id} · generated ${advisor.latest.generated_at.replace("T", " ").replace("+00:00", "Z")} · seed ${advisor.latest.seed_sha256.slice(0, 12)}…`
                : "No validated artifact yet."}
              {" · "}applied/suppressed/flipped: {advisor.counters.add ?? 0}/{advisor.counters.suppress ?? 0}/{advisor.counters.flip ?? 0}
              {" · "}live guard: {advisor.live_guard ? "ON (advisor forced off)" : "off"}
            </div>
          </div>
        )}
      </div>

      {/* Mirror shadow — paper flow through the live gates */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
          <span>Mirror shadow <span className="text-fg-2 normal-case tracking-normal">· paper-as-live (no orders, no keys)</span></span>
          {mirror.available && <span className={`badge ${mirror.enabled ? "up" : "muted"}`}>{mirror.enabled ? `recording${mirror.logicVersion ? ` v${mirror.logicVersion}` : ""}` : "off"}</span>}
        </div>
        {!mirror.available ? (
          <div className="p-3 text-xs text-warn">
            Mirror lane unavailable: {mirror.reason ?? "unreachable"} — live + paper above are unaffected.
            {String(mirror.reason ?? "").includes("404")
              ? " The engine predates the mirror endpoints: redeploy the engine image to enable it."
              : ""}
          </div>
        ) : (
          <>
            <div className="p-2 grid grid-cols-2 md:grid-cols-4 gap-2">
              {[
                ["would-send (accepts)", String(mirror.accepts)],
                ["gated out (skips)", String(mirror.skips)],
                ["accepts today (UTC)", String(mirror.todayAccepts)],
                ["verdicts total", String(mirror.accepts + mirror.skips)],
              ].map(([k, v]) => (
                <div key={k} className="p-2 rounded border border-line-1">
                  <div className="text-xs text-fg-2 mb-0.5">{k}</div>
                  <div className="text-base font-mono">{v}</div>
                </div>
              ))}
            </div>
            {mirror.funnel.length > 0 && (
              <div className="px-3 pb-2">
                <div className="text-xs text-fg-2 mb-1">Skip funnel (why live would not have sent)</div>
                <div className="flex flex-wrap gap-2">
                  {mirror.funnel.slice(0, 10).map((e) => (
                    <span key={e.reason} className="text-xs px-1.5 py-0.5 rounded border border-line-1" title={e.reason}>
                      {e.reason.length > 42 ? `${e.reason.slice(0, 42)}…` : e.reason} · <b>{e.count}</b>
                    </span>
                  ))}
                </div>
              </div>
            )}
            {mirror.fills.length > 0 && (
              <div className="overflow-x-auto">
                <div className="px-3 py-1 text-xs text-fg-2">Mirror verdicts, newest first (showing {Math.min(25, mirror.fills.length)} of {mirror.fills.length})</div>
                <div className="max-h-64 overflow-y-auto">
                <table className="tight w-full">
                  <thead className="sticky top-0 bg-bg-1">
                    <tr className="text-xs text-fg-2">
                      <th className="text-left py-1 px-2">Time (UTC)</th>
                      <th className="text-left px-2">Window</th>
                      <th className="text-left px-2">Side/Kind</th>
                      <th className="text-right px-2">Size @ limit</th>
                      <th className="text-left px-2">Verdict</th>
                      <th className="text-left px-2">Gate reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {mirror.fills.slice(0, 25).map((f) => (
                      <MirrorRow key={f.id} f={f} />
                    ))}
                  </tbody>
                </table>
                </div>
              </div>
            )}
            <div className="px-3 py-2 text-xs muted border-t border-line-1">
              Reading this honestly: accepts are the no-kill path (venue FOK-kills are modeled offline, not here). Settled P&amp;L comes from the <span className="font-mono">mirror_live.py</span> Gamma pass, not this panel — this is counts + funnel only, never dollar-truth.
            </div>
          </>
        )}
      </div>

      {/* Paper equity curve (engine-reported absolute equity) */}
      {paper && paper.equity.length > 1 && (
        <EquityCurve
          title="Paper equity curve"
          series={downsample(paper.equity.map((p) => p.equity), 400)}
          summary={
            <span className="flex flex-wrap gap-x-3 gap-y-1 text-fg-2">
              <span>equity <span className="font-mono">{fmtUsd(paper.broker.equity)}</span></span>
              <span>realized <span className={`font-mono ${paper.broker.realized_pnl >= 0 ? "up" : "down"}`}>{fmtUsd(paper.broker.realized_pnl)}</span></span>
            </span>
          }
          footnote="Engine-reported paper equity, sampled to ≤400 points. Steps may include deposits — realized P&L is the trading truth."
        />
      )}

      {/* Paper simulation */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
          <span>Paper simulation <span className="text-fg-2 normal-case tracking-normal">· simulated, not real</span></span>
          {paper && <span className="normal-case tracking-normal text-fg-2">equity {fmtUsd(paper.broker.equity)}</span>}
        </div>
        <div className="p-2 grid grid-cols-2 md:grid-cols-4 gap-2">
          {(paper
            ? ([
                ["equity", fmtUsd(paper.broker.equity)],
                ["realized P&L", fmtUsd(paper.broker.realized_pnl)],
                ["7d P&L", fmtUsd(winPnl.pnl7d), winPnl.pnl7d == null ? "" : winPnl.pnl7d >= 0 ? "up" : "down"],
                ["30d P&L", fmtUsd(winPnl.pnl30d), winPnl.pnl30d == null ? "" : winPnl.pnl30d >= 0 ? "up" : "down"],
                ["open positions", String(paper.positions.length)],
                ["active windows", String(paper.activeWindows)],
                ["gross exposure", fmtUsd(paper.grossExposureUsd)],
                ["latency med/p95", paper.latencyMs ? `${Math.round(paper.latencyMs.median_ms)} / ${Math.round(paper.latencyMs.p95_ms)} ms` : "—"],
              ] as [string, string, string?][])
            : [["error", "unreachable"] as [string, string, string?]]).map(([k, v, cls]) => (
            <div key={k} className="p-2 rounded border border-line-1">
              <div className="text-xs text-fg-2 mb-0.5">{k}</div>
              <div className={`text-base font-mono ${cls ?? ""}`}>{v}</div>
            </div>
          ))}
        </div>
        <div className="px-3 pb-2 text-xs muted">
          7d/30d P&amp;L = day-over-day paper equity change (same basis as the overview rollup; deposit steps excluded) — includes unrealized marks, so it can differ from broker realized P&amp;L (all-time ledger).
        </div>
        <Suspense fallback={<div className="px-3 py-2 text-xs muted">Loading paper trades…</div>}>
          <PaperTables brokerRealized={paper?.broker.realized_pnl ?? null} />
        </Suspense>
      </div>

      <div className="card overflow-hidden">
        <iframe
          src={POLYMARKET_TERMINAL_URL}
          title="Polymarket terminal"
          className="w-full border-0 block"
          style={{ height: "calc(100vh - 140px)", minHeight: 600 }}
          allow="fullscreen"
        />
      </div>
      <div className="text-xs muted mt-2">
        Canonical system: <span className="font-mono">~/prediction-market</span> — engine edits and strategy tuning happen there. Oversight (health, P&amp;L, exposure) stays wired into the Overview rollups.
      </div>
    </div>
  );
}
