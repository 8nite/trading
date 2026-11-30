// HSI Options reader. Mongo-first (k8s) with local-file fallback (dev).
// Server-side only — uses Node fs.

import fs from "fs/promises";
import path from "path";
import { isMongoConfigured, getDb } from "./mongo";

const ROOT = path.join(process.env.HOME || "/home/herbert", "financial-assistance", "hsi");
const TRADES_DIR = path.join(ROOT, "memory", "trades");
const PROCESSED_DIR = path.join(ROOT, "data", "processed");

// ─── Mongo-first helpers (trading_dashboard cache, populated by host push) ──

async function mongoHSITrades(): Promise<{ date: string; trades: HSITrade[] }[] | null> {
  if (!isMongoConfigured()) return null;
  try {
    const db = await getDb();
    // 91d read window to match the push side's rolling 90d upserts
    // (scripts/push-hsi.py): the dashboard's overall P&L must cover the
    // full journal, not just the last month. Consumers window down by date.
    const since = new Date(Date.now() - 91 * 86_400_000);
    const docs = await db.collection("hsi_trades").find({ pushedAt: { $gte: since } }).toArray();
    if (docs.length === 0) return null;
    return docs
      .map((d: any) => ({ date: d._id, trades: (d.trades ?? []) as HSITrade[] }))
      .sort((a, b) => b.date.localeCompare(a.date));
  } catch { return null; }
}

async function mongoHSIState(): Promise<HSIPosition[] | null> {
  if (!isMongoConfigured()) return null;
  // Open positions are reconstructed from the journal (hsi_trades collection),
  // NOT the hsi_state collection — hsi_state only stores trailing-stop
  // high-water markers ({high_water, updated_at}) with no position fields.
  // Mirrors _load_entry_costs in position_monitor.py.
  const byDay = await mongoHSITrades();
  if (!byDay) return null;
  const rows: any[] = [];
  for (const d of byDay) for (const t of d.trades) rows.push(t);
  return positionsFromJournal(rows);
}

export type HSITrade = {
  ts: string;
  symbol?: string;
  side?: string;
  qty?: number;
  price?: number;
  pnl?: number;
  [k: string]: any;
};

// A real fill: execution.py writes these with NO "kind" key (pnl.py defaults
// kind to "trade"). Skip/decision/monitor/reconcile rows are excluded.
export function isRealTrade(t: any): boolean {
  if (!t) return false;
  const k = t.kind;
  return k === undefined || k === null || k === "" || k === "trade";
}

// A confirmed exit row: position_monitor.py writes these with kind="monitor",
// status="CLOSED" + realized_pnl_hkd. Not a "real trade" per isRealTrade (no
// entry semantics), but must appear in trade history so closed trades and
// their realized PnL are visible. CLOSING rows (order sent, unconfirmed) are
// excluded — the CLOSED row supersedes them.
export function isClosedTrade(t: any): boolean {
  if (!t || t.kind !== "monitor") return false;
  return String(t.status ?? "").toUpperCase() === "CLOSED";
}

// Position monitor can re-confirm an already-closed order on a later day
// (same order_id re-written to a newer day's journal). Dedupe closes by
// code+order_id so PnL isn't double-counted and history shows one exit row.
function dedupeClosedRows(trades: HSITrade[]): HSITrade[] {
  const seen = new Set<string>();
  const out: HSITrade[] = [];
  for (const t of trades) {
    if (!isClosedTrade(t)) { out.push(t); continue; }
    const key = `${t.code ?? t._code}:${t.order_id ?? t.ts}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(t);
  }
  return out;
}

// Per-day list → dedupe closes across the whole window, keep the FIRST
// occurrence (chronologically earliest day is the true close), drop dupes
// from later days' journals. byDay arrives newest-first; process ascending
// so the earliest (real) close wins the dedupe.
function dedupeClosedAcrossDays(byDay: { date: string; trades: HSITrade[] }[], limit: number): { date: string; trades: HSITrade[] }[] {
  const seen = new Set<string>();
  const keep = new Map<string, { date: string; trades: HSITrade[] }>();
  for (let i = byDay.length - 1; i >= 0; i--) {
    const d = byDay[i];
    const out: HSITrade[] = [];
    for (const t of d.trades) {
      if (!isClosedTrade(t)) { out.push(t); continue; }
      const key = `${t.code ?? t._code}:${t.order_id ?? t.ts}`;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(t);
    }
    keep.set(d.date, { date: d.date, trades: out.slice(-limit) });
  }
  return byDay.map((d) => keep.get(d.date)!).filter((d) => d.trades.length > 0);
}

// Normalize journal rows for the trades table. execution.py writes code /
// direction / ask / mid / est_cost_hkd (not symbol / side / price / pnl);
// position_monitor.py close rows carry current_bid / current_ask /
// realized_pnl_hkd. Map the source fields to what the table renders.
function normalizeTradeRow(t: any): HSITrade {
  const qty = Number(t.qty ?? t.quantity ?? 0);
  const closed = isClosedTrade(t);
  const price = Number(
    t.price ?? t.ask ?? t.mid ?? t.current_bid ?? t.current_ask ??
      (qty > 0 ? t.est_cost_hkd / qty : 0),
  );
  const pnl = Number(t.pnl ?? t.realized_pnl_hkd ?? t.realized_pnl ?? 0);
  return {
    ...t,
    symbol: t.symbol ?? t.code ?? t._code,
    // execution.py only ever BUYs to open, so entry side = direction
    // (PUT/CALL); a confirmed close is a SELL.
    side: t.side ?? (closed ? "SELL" : t.direction),
    qty: isFinite(qty) ? qty : undefined,
    price: isFinite(price) && price > 0 ? price : undefined,
    pnl: closed && isFinite(pnl) ? pnl : undefined,
  };
}

// A decision that fired a CALL/PUT signal AND was not blocked by a gate. Such a
// decision should have produced a fill; >0 of these with 0 real fills is the
// real "broken fill pipe" signal — distinct from a legitimate NO_EDGE stretch
// where nothing fires and nothing fills.
export function isFiredSignal(t: any): boolean {
  if (!t || t.kind !== "decision") return false;
  const dir = t.direction;
  if (dir !== "CALL" && dir !== "PUT") return false;
  return !t.trade_blocked;
}

// Sleeve attribution for fills. s5_explore is the learning-budget forced fill
// (one/PM after HOLD days, rationale carries "[forced]"); anything else counts
// as the s1 control arm. Used to split fill counts so a month of forced
// 1-lots can't masquerade as control-arm activity.
export function fillSleeve(t: any): "s5" | "s1" {
  return t?.strategy_id === "s5_explore" ? "s5" : "s1";
}

export function isForcedExplore(t: any): boolean {
  if (!t) return false;
  if (t.strategy_id === "s5_explore") return true;
  return /\[forced\]/i.test(String(t.rationale ?? ""));
}

// Direction of a fill/close row: explicit `direction` first, else parsed from
// the Futu option code (HK.HSI261016C… → CALL, …P… → PUT). "?" when unknown.
export function fillDirection(t: any): "CALL" | "PUT" | "?" {
  const d = String(t?.direction ?? "").toUpperCase();
  if (d === "CALL" || d === "PUT") return d;
  const m = /HK\.HSI\d+([CP])/.exec(String(t?.code ?? t?.symbol ?? t?._code ?? ""));
  if (m) return m[1] === "C" ? "CALL" : "PUT";
  return "?";
}

export type HSIDecisionRow = {
  ts: string;
  variant?: string;
  direction?: string; // CALL | PUT | HOLD
  final_prob?: number;
  confidence?: number;
  agreement?: string;
  trade_blocked?: boolean;
  block_reason?: string;
  size_multiplier?: number;
  mirofish?: {
    status?: string;
    applied?: boolean;
    bypassed?: boolean;
    factor?: number;
    detail?: string;
    run_id?: string | null;
    simulation_id?: string | null;
    seed_sha256?: string | null;
    target_session?: string | null;
  };
  signals?: Record<string, number | null>;
  weights?: Record<string, number>;
  [k: string]: any;
};

export type HSISkipRow = {
  ts: string;
  variant?: string;
  reason_code?: string;
  direction?: string | null;
  code?: string | null;
  qty?: number | null;
  confidence?: number | null;
  final_prob?: number | null;
  detail?: string | null;
  [k: string]: any;
};

export type HSIDayDecisions = {
  date: string;
  decisions: HSIDecisionRow[];
  skips: HSISkipRow[];
};

export type HSISummary = {
  tradeFilesLast7d: number;
  openPositions: number;
  latestTradeDate: string | null;
  netPnl7d: number | null;
  netPnl30d: number | null;
  totalTrades30d: number;
  firedSignals30d: number;
  s1Fills30d: number;
  s5Fills30d: number;
  s5PutFills30d: number;
  s5CallFills30d: number;
  lastS1FillDate: string | null;
};

async function safeLs(dir: string): Promise<string[]> {
  try { return await fs.readdir(dir); } catch { return []; }
}

export async function getHSISummary(): Promise<HSISummary> {
  // Mongo-first (k8s); fall back to files (dev)
  const mongoTrades = await mongoHSITrades();
  if (mongoTrades) {
    return summarize(mongoTrades, await mongoHSIState());
  }
  return getHSISummaryFromFiles();
}

export function summarize(tradesByDay: { date: string; trades: HSITrade[] }[], positions: HSIPosition[] | null): HSISummary {
  const now = Date.now();
  const dayMs = 86_400_000;
  const dated = tradesByDay.map((d) => ({ m: d.date, t: new Date(d.date + "T12:00:00").getTime(), trades: d.trades }));
  const last7 = dated.filter((x) => now - x.t < 7 * dayMs);
  const last30 = dated.filter((x) => now - x.t < 30 * dayMs);
  let pnl7 = 0, pnl30 = 0;
  let count30 = 0;
  let fired30 = 0;
  let s1Fills30d = 0;
  let s5Fills30d = 0;
  let s5PutFills30d = 0;
  let s5CallFills30d = 0;
  let lastS1FillDate: string | null = null;
  for (const d of last30) {
    for (const t of d.trades) {
      if (isFiredSignal(t)) fired30++;
      if (!isRealTrade(t)) continue;
      count30++;
      if (fillSleeve(t) === "s5") {
        s5Fills30d++;
        const dir = fillDirection(t);
        if (dir === "PUT") s5PutFills30d++;
        else if (dir === "CALL") s5CallFills30d++;
      }
      else {
        s1Fills30d++;
        if (!lastS1FillDate) lastS1FillDate = d.m; // dated is newest-first
      }
      if (last7.includes(d)) {
        const pnl = Number(t.pnl ?? t.realized_pnl ?? 0);
        if (isFinite(pnl)) pnl7 += pnl;
      }
      {
        const pnl = Number(t.pnl ?? t.realized_pnl ?? 0);
        if (isFinite(pnl)) pnl30 += pnl;
      }
    }
  }
  // Add realized PnL from confirmed closes (kind="monitor" + status CLOSED) —
  // 30d into pnl30, 7d subset into pnl7. They carry realized_pnl_hkd, not
  // pnl. Dedupe by order_id across days: a re-confirmed close can appear in
  // a later day's journal (same order_id, newer ts).
  {
    const closed7: any[] = [];
    const closed30: any[] = [];
    for (const d of last30) for (const t of d.trades) if (isClosedTrade(t)) {
      closed30.push(t);
      if (last7.includes(d)) closed7.push(t);
    }
    for (const t of dedupeClosedRows(closed30)) {
      const pnl = Number(t.realized_pnl_hkd ?? t.realized_pnl ?? 0);
      if (isFinite(pnl)) pnl30 += pnl;
    }
    for (const t of dedupeClosedRows(closed7)) {
      const pnl = Number(t.realized_pnl_hkd ?? t.realized_pnl ?? 0);
      if (isFinite(pnl)) pnl7 += pnl;
    }
  }
  const openPositions = (positions ?? []).filter((p) => p.fresh).length;
  return {
    tradeFilesLast7d: last7.length,
    openPositions,
    latestTradeDate: dated[0]?.m ?? null,
    netPnl7d: Number.isFinite(pnl7) ? pnl7 : null,
    netPnl30d: Number.isFinite(pnl30) ? pnl30 : null,
    totalTrades30d: count30,
    firedSignals30d: fired30,
    s1Fills30d,
    s5Fills30d,
    s5PutFills30d,
    s5CallFills30d,
    lastS1FillDate,
  };
}

async function getHSISummaryFromFiles(): Promise<HSISummary> {
  const now = Date.now();
  const dayMs = 86_400_000;
  const files = (await safeLs(TRADES_DIR)).filter((f) => f.startsWith("trades-") && f.endsWith(".jsonl"));
  // Anchor file dates to local midday to avoid UTC-midnight boundary misclassification.
  const dated = files
    .map((f) => ({ f, m: f.match(/trades-(\d{4}-\d{2}-\d{2})/)?.[1] ?? "" }))
    .filter((x): x is { f: string; m: string } => !!x.m)
    .map((x) => ({ ...x, t: new Date(x.m + "T12:00:00").getTime() }))
    .sort((a, b) => b.m.localeCompare(a.m));

  const last7 = dated.filter((x) => now - x.t < 7 * dayMs);
  const last30 = dated.filter((x) => now - x.t < 30 * dayMs);
  const last7set = new Set(last7.map((x) => x.f));
  const last30set = new Set(last30.map((x) => x.f));

  let pnl7 = 0, pnl30 = 0;
  let count30 = 0;
  let fired30 = 0;
  let s1Fills30d = 0;
  let s5Fills30d = 0;
  let s5PutFills30d = 0;
  let s5CallFills30d = 0;
  let lastS1FillDate: string | null = null;
  await Promise.all(
    last30.map(async ({ f, m }) => {
      const lines = await fs.readFile(path.join(TRADES_DIR, f), "utf8").catch(() => "");
      for (const line of lines.split("\n")) {
        if (!line.trim()) continue;
        let j: any;
        try { j = JSON.parse(line); } catch { continue; /* malformed line — don't inflate counts */ }
        if (isFiredSignal(j)) fired30++;
        if (!isRealTrade(j)) continue;
        count30++;
        if (fillSleeve(j) === "s5") {
          s5Fills30d++;
          const dir = fillDirection(j);
          if (dir === "PUT") s5PutFills30d++;
          else if (dir === "CALL") s5CallFills30d++;
        }
        else {
          s1Fills30d++;
          if (!lastS1FillDate || m > lastS1FillDate) lastS1FillDate = m;
        }
        if (last7set.has(f)) {
          const pnl = Number(j.pnl ?? j.realized_pnl ?? 0);
          if (isFinite(pnl)) pnl7 += pnl;
        }
        {
          const pnl = Number(j.pnl ?? j.realized_pnl ?? 0);
          if (isFinite(pnl)) pnl30 += pnl;
        }
      }
    }),
  );
  // Same realized-PnL pass for confirmed closes (file path): 30d into
  // pnl30, 7d subset into pnl7.
  {
    const closed7: any[] = [];
    const closed30: any[] = [];
    await Promise.all(
      last30.map(async ({ f }) => {
        const lines = await fs.readFile(path.join(TRADES_DIR, f), "utf8").catch(() => "");
        const rows: any[] = [];
        for (const line of lines.split("\n")) {
          if (!line.trim()) continue;
          try {
            const j = JSON.parse(line);
            if (isClosedTrade(j)) rows.push(j);
          } catch { continue; }
        }
        closed30.push(...rows);
        if (last7set.has(f)) closed7.push(...rows);
      }),
    );
    for (const j of dedupeClosedRows(closed30)) {
      const pnl = Number(j.realized_pnl_hkd ?? j.realized_pnl ?? 0);
      if (isFinite(pnl)) pnl30 += pnl;
    }
    for (const j of dedupeClosedRows(closed7)) {
      const pnl = Number(j.realized_pnl_hkd ?? j.realized_pnl ?? 0);
      if (isFinite(pnl)) pnl7 += pnl;
    }
  }

  const openPositions = (await getHSIPositions()).filter((p) => p.fresh).length;

  return {
    tradeFilesLast7d: last7.length,
    openPositions,
    latestTradeDate: dated[0]?.m ?? null,
    netPnl7d: Number.isFinite(pnl7) ? pnl7 : null,
    netPnl30d: Number.isFinite(pnl30) ? pnl30 : null,
    totalTrades30d: count30,
    firedSignals30d: fired30,
    s1Fills30d,
    s5Fills30d,
    s5PutFills30d,
    s5CallFills30d,
    lastS1FillDate,
  };
}

export async function getHSITrades(opts: { days?: number; limit?: number } = {}): Promise<{ date: string; trades: HSITrade[] }[]> {
  const days = opts.days ?? 7;
  const limit = opts.limit ?? 500;
  // Mongo-first
  const mongo = await mongoHSITrades();
  if (mongo) {
    const cutoff = Date.now() - (days + 1) * 86_400_000;
    const byDay = mongo
      .filter((d) => new Date(d.date + "T12:00:00").getTime() >= cutoff)
      .map((d) => ({ date: d.date, trades: d.trades.filter((t) => isRealTrade(t) || isClosedTrade(t)).map(normalizeTradeRow) }));
    return dedupeClosedAcrossDays(byDay, limit);
  }
  // File fallback
  const cutoff = Date.now() - (days + 1) * 86_400_000;
  const files = (await safeLs(TRADES_DIR)).filter((f) => f.startsWith("trades-") && f.endsWith(".jsonl"));
  const dated = files
    .map((f) => ({ f, m: f.match(/trades-(\d{4}-\d{2}-\d{2})/)?.[1] ?? "" }))
    .filter((x): x is { f: string; m: string } => !!x.m && new Date(x.m + "T12:00:00").getTime() >= cutoff)
    .sort((a, b) => b.m.localeCompare(a.m));

    const out: { date: string; trades: HSITrade[] }[] = [];
  for (const { f, m } of dated) {
    const raw = await fs.readFile(path.join(TRADES_DIR, f), "utf8").catch(() => "");
    const trades: HSITrade[] = [];
    for (const line of raw.split("\n")) {
      if (!line.trim()) continue;
      try {
        const j = JSON.parse(line);
        if (!isRealTrade(j) && !isClosedTrade(j)) continue;
        trades.push(normalizeTradeRow(j));
      } catch { /* skip malformed */ }
    }
    if (trades.length) out.push({ date: m, trades });
  }
  return dedupeClosedAcrossDays(out, limit);
  return out;
}

export type HSIPosition = { id: string; fresh: boolean; data: any };

export async function getHSIDecisions(opts: { days?: number } = {}): Promise<HSIDayDecisions[]> {
  const days = opts.days ?? 14;
  const cutoff = Date.now() - (days + 1) * 86_400_000;

  // Mongo-first: hsi_trades docs contain the full trades JSONL rows (incl.
  // kind:'decision' and kind:'skip'). Split per day.
  const mongo = await mongoHSITrades();
  if (mongo) {
    return mongo
      .filter((d) => new Date(d.date + "T12:00:00").getTime() >= cutoff)
      .map((d) => {
        const decisions: HSIDecisionRow[] = [];
        const skips: HSISkipRow[] = [];
        for (const row of d.trades) {
          const k = row?.kind;
          if (k === "decision") decisions.push(row);
          else if (k === "skip") skips.push(row);
        }
        decisions.sort((a, b) => (a.ts < b.ts ? -1 : 1));
        skips.sort((a, b) => (a.ts < b.ts ? -1 : 1));
        return { date: d.date, decisions, skips };
      })
      .filter((d) => d.decisions.length > 0 || d.skips.length > 0);
  }

  // File fallback
  const files = (await safeLs(TRADES_DIR)).filter((f) => f.startsWith("trades-") && f.endsWith(".jsonl"));
  const dated = files
    .map((f) => ({ f, m: f.match(/trades-(\d{4}-\d{2}-\d{2})/)?.[1] ?? "" }))
    .filter((x): x is { f: string; m: string } => !!x.m && new Date(x.m + "T12:00:00").getTime() >= cutoff)
    .sort((a, b) => b.m.localeCompare(a.m));

  const out: HSIDayDecisions[] = [];
  for (const { f, m } of dated) {
    const raw = await fs.readFile(path.join(TRADES_DIR, f), "utf8").catch(() => "");
    const decisions: HSIDecisionRow[] = [];
    const skips: HSISkipRow[] = [];
    for (const line of raw.split("\n")) {
      if (!line.trim()) continue;
      try {
        const j = JSON.parse(line);
        if (j?.kind === "decision") decisions.push(j);
        else if (j?.kind === "skip") skips.push(j);
      } catch { /* skip malformed */ }
    }
    if (decisions.length || skips.length) {
      decisions.sort((a, b) => (a.ts < b.ts ? -1 : 1));
      skips.sort((a, b) => (a.ts < b.ts ? -1 : 1));
      out.push({ date: m, decisions, skips });
    }
  }
  return out;
}

export async function getHSIPositions(): Promise<HSIPosition[]> {
  // Mongo-first
  const mongo = await mongoHSIState();
  if (mongo) return mongo;
  // File fallback — read the journal (memory/trades/trades-*.jsonl) and
  // reconstruct open positions. The data/state/*.json files only hold
  // trailing-stop high-water markers ({high_water, updated_at}), not real
  // position data, so reading them produced rows where every field except id
  // was null.
  const rows: any[] = [];
  const files = (await safeLs(TRADES_DIR)).filter((f) => f.startsWith("trades-") && f.endsWith(".jsonl"));
  for (const f of files) {
    const raw = await fs.readFile(path.join(TRADES_DIR, f), "utf8").catch(() => "");
    for (const line of raw.split("\n")) {
      if (!line.trim()) continue;
      try { rows.push(JSON.parse(line)); } catch { /* skip malformed */ }
    }
  }
  return positionsFromJournal(rows);
}

// Journal dates are HKT days. A position whose expiry is strictly before
// today (HKT) can no longer exist — it expired worthless or was settled /
// manually closed without a journaled CLOSED row (position_monitor.py never
// journals a close for a position that quietly leaves the broker).
function hktToday(): string {
  return new Date(Date.now() + 8 * 3_600_000).toISOString().slice(0, 10);
}

// Expiry from the SUBMITTED row's `expiry` field; fall back to parsing the
// Futu code (HK.HSI260629C25200000 → 2026-06-29).
function optionExpiry(code: string, submit?: any): string | null {
  const s = String(submit?.expiry ?? "").slice(0, 10);
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
  const m = /HK\.HSI(\d{6})[CP]/.exec(code);
  if (!m) return null;
  const d = m[1];
  return `20${d.slice(0, 2)}-${d.slice(2, 4)}-${d.slice(4, 6)}`;
}

/**
 * Reconstruct currently-open HSI option positions from journal rows.
 *
 * Mirrors _load_entry_costs in position_monitor.py:243 — a code is "open" iff
 * it has at least one SUBMITTED/MONITOR row with a positive entry cost AND no
 * later CLOSED/CLOSING/ERROR row supersedes it. The SUBMITTED row (from
 * execution.py) carries direction/expiry; the latest MONITOR row (from
 * position_monitor.py) carries the current mark + pnl_pct.
 *
 * Additionally drops positions whose expiry date is in the past — the
 * broker removes expired options without the monitor ever journaling a
 * CLOSED row, so without this filter stale positions would show as open
 * forever and diverge from the trades table.
 *
 * Maps to the fields the HSI options page expects: symbol, side, qty,
 * entry_price, mark, pnl (absolute HKD), expiry.
 */
function positionsFromJournal(rows: any[]): HSIPosition[] {
  const sorted = [...rows].sort((a, b) => {
    const ta = a?.ts ?? "";
    const tb = b?.ts ?? "";
    return ta < tb ? -1 : ta > tb ? 1 : 0;
  });
  // Per-code: keep the SUBMITTED (entry) row + the latest MONITOR row.
  const opened: Record<string, { submit?: any; monitor?: any }> = {};
  for (const r of sorted) {
    if (!r) continue;
    // Skip attribution rows that carry no position semantics.
    if (r.kind === "skip" || r.kind === "decision") continue;
    const code = r.code ?? r._code;
    if (!code) continue;
    const status = String(r.status ?? "").toUpperCase();
    // A close or recorded error supersedes any prior open for this code.
    // Match Python _load_entry_costs on CLOSED, and also drop ERROR-prefixed
    // statuses (e.g. "ERROR: <reason>") — those are failed orders, not opens.
    if (status === "CLOSED" || status === "ERROR" || status.startsWith("ERROR")) {
      delete opened[code];
      continue;
    }
    // DRY_RUN entries never placed an order — don't count them as open.
    if (status === "DRY_RUN") continue;
    const slot = (opened[code] ??= {});
    if (r.kind === "monitor") {
      slot.monitor = r;
    } else {
      // SUBMIT-side row (execution.py). Keep the first SUBMITTED as the
      // canonical entry (idempotency guarantees at most one per code/day);
      // later non-monitor, non-close rows would be retried SUBMITTED rows.
      if (!slot.submit) slot.submit = r;
    }
  }

  const out: HSIPosition[] = [];
  for (const [code, { submit, monitor }] of Object.entries(opened)) {
    const entry = monitor ?? submit;
    if (!entry) continue;
    const expiry = optionExpiry(code, submit);
    if (expiry && expiry < hktToday()) continue;
    const qty = Number(monitor?.qty ?? submit?.qty ?? 0);
    const entryCost = Number(
      monitor?.entry_cost ?? submit?.ask ?? submit?.mid ?? submit?.est_cost_hkd ?? 0,
    );
    if (entryCost <= 0 || qty <= 0) continue;
    const bid = Number(monitor?.current_bid ?? 0);
    const ask = Number(monitor?.current_ask ?? 0);
    const mark = bid > 0 && ask > 0 ? (bid + ask) / 2 : bid || ask || 0;
    const pnlPct = Number(monitor?.pnl_pct ?? 0);
    const pnl = isFinite(pnlPct) ? pnlPct * entryCost * qty : 0;
    const direction = submit?.direction ?? monitor?.direction;
    // Monitor rows (position_monitor.py) carry kind="monitor" + an action but
    // historically omit status; derive a human label from them.
    const rawAction = String(monitor?.action ?? "").toUpperCase();
    const status = monitor
      ? rawAction.startsWith("CLOSE_") ? "CLOSING" : "MONITOR"
      : String(submit?.status ?? "MONITOR").toUpperCase();
    out.push({
      id: code,
      fresh: true,
      data: {
        symbol: code,
        // execution.py only ever BUYs to open, so every open position is LONG.
        side: "LONG",
        direction,
        qty,
        entry_price: entryCost,
        mark: mark || undefined,
        bid: bid || undefined,
        ask: ask || undefined,
        pnl,
        pnl_pct: pnlPct || undefined,
        expiry: expiry ?? undefined,
        opened_at: submit?.ts ?? monitor?.ts ?? undefined,
        action: monitor?.action ?? undefined,
        status,
      },
    });
  }
  out.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  return out;
}

export async function getHSIIVHistory(limit = 200) {
  const mongo = await mongoHSITimeSeries("hsi_iv", "ts", limit);
  if (mongo) return mongo;
  return readJsonlTail(path.join(PROCESSED_DIR, "iv_history.jsonl"), limit);
}

// Latest IV percentile from the decision journal rows (run_signal.py now writes
// iv_percentile on every decision row). Mongo-first, file fallback.
export async function getHSICurrentIVPct(): Promise<number | null> {
  const mongo = await mongoHSITrades();
  if (mongo) {
    for (const d of mongo) {
      for (const t of d.trades) {
        if (t?.kind === "decision" && typeof t.iv_percentile === "number") return t.iv_percentile;
      }
    }
    return null;
  }
  const files = (await safeLs(TRADES_DIR)).filter((f) => f.startsWith("trades-") && f.endsWith(".jsonl"));
  for (const f of [...files].reverse()) {
    const raw = await fs.readFile(path.join(TRADES_DIR, f), "utf8").catch(() => "");
    for (const line of raw.split("\n")) {
      if (!line.trim()) continue;
      try {
        const j = JSON.parse(line);
        if (j?.kind === "decision" && typeof j.iv_percentile === "number") return j.iv_percentile;
      } catch { continue; }
    }
  }
  return null;
}

export type HSITradeOutcome = {
  code: string;
  direction: string;
  qty: number;
  entry: number;
  exit: number;
  pnl: number;
  pnlPct: number;
  reason: string;
  closeDate: string;
  orderId?: string;
  expired?: boolean;
  strategyId?: string;
  entryTs?: string;
  exitTs?: string;
};

export type HSIStrategyPnL = {
  strategyId: string;
  realized: number;
  unrealized: number;
  trades: number;
  contracts: number; // total option contracts across closed windows (qty-aware size denominator)
  perContract: number; // realized / contracts (size-normalized sleeve comparison)
  wins: number;
  losses: number;
  avgWin: number;
  avgLoss: number;
  winRate: number;
  putTrades: number;
  putRealized: number;
  callTrades: number;
  callRealized: number;
  exitMix: Record<string, number>;
  outcomes: HSITradeOutcome[];
};

// Raw journal rows (mongo first, jsonl files in dev). Shared by the sleeve
// attribution and the paired-history table so both see identical inputs.
async function loadHsiJournalRows(): Promise<any[]> {
  const rows: any[] = [];
  const mongo = await mongoHSITrades();
  if (mongo) {
    for (const d of mongo) for (const t of d.trades) rows.push(t);
  } else {
    const files = (await safeLs(TRADES_DIR)).filter((f) => f.startsWith("trades-") && f.endsWith(".jsonl"));
    for (const f of files) {
      const raw = await fs.readFile(path.join(TRADES_DIR, f), "utf8").catch(() => "");
      for (const line of raw.split("\n")) {
        if (!line.trim()) continue;
        try { rows.push(JSON.parse(line)); } catch { continue; }
      }
    }
  }
  return rows;
}

// Pure open→close matching (exported for tests): chronological code-keyed
// opens, confirmed closes consume the key, closes deduped by code+order_id
// (earliest wins), past-expiry opens auto-realize worthless. Entry/exit
// timestamps ride along for the paired-history table.
export function matchHsiOutcomes(rows: any[], today: string): HSITradeOutcome[] {
  const sorted = [...rows].sort((a, b) => String(a.ts ?? "").localeCompare(String(b.ts ?? "")));
  const closes: any[] = [];
  const opensByCode: Record<string, any> = {};
  // Entry timestamps: closes consume (delete) the open key, so the `if (o)`
  // branch below almost never fires — but the open row still tells us WHEN
  // the position was entered. Track every open ts per code (never deleted);
  // the paired row uses the nearest open at-or-before the close.
  const openTsByCode: Record<string, string[]> = {};
  for (const r of sorted) {
    if (!r) continue;
    if (r.kind === "skip" || r.kind === "decision") continue;
    const code = r.code ?? r._code;
    if (!code) continue;
    const oid = r.order_id;
    if (r.kind === "monitor" && isClosedTrade(r) && oid != null) {
      closes.push(r);
      delete opensByCode[code];
      continue;
    }
    if (oid != null && r.status !== "DRY_RUN") {
      opensByCode[code] = r;
      const ts = String(r.ts ?? r.timestamp ?? "");
      if (ts) (openTsByCode[code] ??= []).push(ts);
    }
  }
  // Dedupe closes by code+order_id (earliest wins).
  const seenCloses = new Set<string>();
  const uniqCloses: any[] = [];
  for (const c of closes) {
    const key = `${c.code ?? c._code}:${c.order_id}`;
    if (seenCloses.has(key)) continue;
    seenCloses.add(key);
    uniqCloses.push(c);
  }

  const outcomes: HSITradeOutcome[] = [];
  const consumedCodes = new Set<string>();
  for (const c of uniqCloses) {
    const code = c.code ?? c._code;
    const o = opensByCode[code];
    consumedCodes.add(code);
    let entry: number, exit: number, qty: number, pnl: number, sid: string, dir: string;
    let entryTs = "", exitTs = "";
    if (o) {
      entry = Number(o.ask ?? o.mid ?? 0);
      qty = Number(c.qty ?? o.qty ?? 0);
      sid = o.strategy_id ?? "s1_control";
      dir = o.direction ?? c.direction ?? "";
      entryTs = String(o.ts ?? o.timestamp ?? "");
    } else {
      entry = Number(c.entry_cost ?? 0);
      qty = Number(c.qty ?? 0);
      sid = c.strategy_id ?? "s1_control";
      dir = c.direction ?? "";
      // The open row was consumed by the close, but its timestamp survives
      // in openTsByCode: nearest open at-or-before this close (same round).
      const cts = String(c.ts ?? "");
      const cands = (openTsByCode[code] ?? []).filter((t) => !cts || t <= cts);
      entryTs = cands.length > 0 ? cands[cands.length - 1] : "";
    }
    exit = Number(c.current_bid ?? 0);
    exitTs = String(c.ts ?? c.date ?? "");
    if (entry <= 0 || qty <= 0) continue;
    pnl = Number(c.realized_pnl_hkd ?? c.realized_pnl ?? (exit - entry) * qty);
    outcomes.push({
      code, direction: dir, qty, entry, exit, pnl,
      pnlPct: entry > 0 ? (exit - entry) / entry : 0,
      reason: c.action ?? "CLOSE", closeDate: c.date ?? "", orderId: c.order_id,
      strategyId: sid, entryTs, exitTs,
    });
  }

  // Auto-expire: opens whose expiry passed with no confirmed close.
  for (const [code, o] of Object.entries(opensByCode)) {
    if (consumedCodes.has(code)) continue;
    const expiry = optionExpiry(code, o);
    if (!expiry || expiry >= today) continue;
    const entry = Number(o.ask ?? o.mid ?? 0);
    const qty = Number(o.qty ?? 0);
    if (entry <= 0 || qty <= 0) continue;
    const pnl = -entry * qty;
    outcomes.push({
      code, direction: o.direction ?? "", qty, entry, exit: 0, pnl, pnlPct: -1,
      reason: "EXPIRED_WORTHLESS", closeDate: expiry, orderId: o.order_id,
      expired: true, strategyId: o.strategy_id ?? "s1_control",
      entryTs: String(o.ts ?? o.timestamp ?? ""), exitTs: expiry,
    });
  }
  return outcomes;
}

// Flat paired history (one row per closed window), newest exit first.
export async function getHSIPairedTrades(limit = 50): Promise<HSITradeOutcome[]> {
  const rows = await loadHsiJournalRows();
  if (rows.length === 0) return [];
  const outcomes = matchHsiOutcomes(rows, hktToday());
  outcomes.sort((a, b) => String(b.exitTs || b.closeDate).localeCompare(String(a.exitTs || a.closeDate)));
  return outcomes.slice(0, limit);
}

// Per-sleeve P&L attribution (Phase 1/5). Reads the full journal, dedupes
// closes by code+order_id (earliest wins — the 2026-08-07 order 8195217 was
// re-confirmed 08-10), auto-realizes positions whose expiry has passed with no
// close (the June CALLs, invisible before), and groups by strategy_id. Mirrors
// compute_cumulative_pnl in host pnl.py.
export async function getHSIStrategyPnL(): Promise<{ strategies: HSIStrategyPnL[]; totalRealized: number; totalExpired: number }> {
  const rows = await loadHsiJournalRows();
  if (rows.length === 0) return { strategies: [], totalRealized: 0, totalExpired: 0 };

  const outcomes = matchHsiOutcomes(rows, hktToday());
  let totalExpired = 0;
  for (const o of outcomes) if (o.expired) totalExpired += o.pnl;

  // Registered HSI sleeve IDs per config/settings.yaml (s1_control, s2_spread, s4_ivsell)
  const REGISTERED_SLEEVES = ["s1_control", "s2_spread", "s4_ivsell"] as const;

  // Group by strategy_id captured at construction time.
  // Pre-populate registered sleeve IDs so zero-history sleeves always render.
  const groups = new Map<string, HSITradeOutcome[]>();
  for (const sid of REGISTERED_SLEEVES) {
    groups.set(sid, []);
  }
  for (const oc of outcomes) {
    const key = oc.strategyId ?? "s1_control";
    const list = groups.get(key) ?? [];
    list.push(oc);
    groups.set(key, list);
  }

  const strategies: HSIStrategyPnL[] = [];
  let totalRealized = 0;
  for (const [sid, list] of groups) {
    const realized = list.reduce((a, o) => a + o.pnl, 0);
    totalRealized += realized;
    const contracts = list.reduce((a, o) => a + (Number.isFinite(o.qty) ? o.qty : 0), 0);
    const wins = list.filter((o) => o.pnl > 0);
    const losses = list.filter((o) => o.pnl < 0);
    const puts = list.filter((o) => fillDirection({ direction: o.direction, code: o.code }) === "PUT");
    const calls = list.filter((o) => fillDirection({ direction: o.direction, code: o.code }) === "CALL");
    const exitMix: Record<string, number> = {};
    for (const o of list) exitMix[o.reason ?? "?"] = (exitMix[o.reason ?? "?"] ?? 0) + 1;
    strategies.push({
      strategyId: sid,
      realized,
      unrealized: 0,
      trades: list.length,
      contracts,
      perContract: contracts > 0 ? realized / contracts : 0,
      wins: wins.length,
      losses: losses.length,
      avgWin: wins.length ? wins.reduce((a, o) => a + o.pnl, 0) / wins.length : 0,
      avgLoss: losses.length ? losses.reduce((a, o) => a + o.pnl, 0) / losses.length : 0,
      winRate: list.length ? wins.length / list.length : 0,
      putTrades: puts.length,
      putRealized: puts.reduce((a, o) => a + o.pnl, 0),
      callTrades: calls.length,
      callRealized: calls.reduce((a, o) => a + o.pnl, 0),
      exitMix,
      outcomes: list,
    });
  }
  strategies.sort((a, b) => b.realized - a.realized);
  return { strategies, totalRealized, totalExpired };
}

export async function getHSINewsSentiment(limit = 200) {
  const mongo = await mongoHSITimeSeries("hsi_sentiment", "timestamp", limit);
  if (mongo) return mongo;
  return readJsonlTail(path.join(PROCESSED_DIR, "news_sentiment.jsonl"), limit);
}

// ─── Exit-quality events (architecture E1 / A3) ────────────────────────────
// position_monitor.py journals kind="monitor" rows with exit-quality reason
// codes (REASON_MIN_HOLD_BLOCK, REASON_NOISE_BAND_BLOCK, REASON_GIVEBACK_CLOSE,
// REASON_BYPASS_LOSS/GAIN …). push-hsi.py carries them verbatim inside
// hsi_trades.trades; this extracts the oversight surface.

export type ExitQualityEvent = {
  ts: string;
  kind: "throttle_block" | "giveback_close";
  eventCode: string;      // THROTTLE_BLOCK | GIVEBACK_CLOSE | BYPASS_LOSS | BYPASS_GAIN
  reasonCode: string;     // journal reason_code (e.g. REASON_MIN_HOLD_BLOCK)
  code?: string;          // HK.HSI… option code
  strategyId?: string;
  orderId?: string | number;
  peakGainPct?: number;   // giveback rows: armed peak gain (price basis)
  givebackPct?: number;   // giveback rows: fraction given back from peak
  realizedPnlHkd?: number;
  detail?: string;
};

const EXIT_QUALITY_BLOCK_CODES = new Set([
  "REASON_MIN_HOLD_BLOCK",
  "REASON_NOISE_BAND_BLOCK",
]);
const EXIT_QUALITY_BYPASS_CODES = new Set([
  "REASON_BYPASS_LOSS",
  "REASON_BYPASS_GAIN",
]);

function isExitQualityRow(t: any): boolean {
  return !!t && t.kind === "monitor";
}

/**
 * Extract exit-quality events from raw journal monitor rows.
 * Two event classes:
 * - giveback_close: a close row (status CLOSED, action CLOSE_*) or any monitor
 *   row carrying a giveback_pct / REASON_GIVEBACK_CLOSE marker.
 * - throttle_block: min-hold/noise-band block reason codes, incl. their
 *   bypass cousins (REASON_BYPASS_* shown as immediate-close events).
 */
export function extractExitQualityEvents(rows: any[], limit = 30): ExitQualityEvent[] {
  const events: ExitQualityEvent[] = [];
  for (const t of rows ?? []) {
    if (!isExitQualityRow(t)) continue;
    const base = {
      ts: String(t.ts ?? ""),
      code: t.code ?? t._code,
      strategyId: t.strategy_id,
      orderId: t.order_id,
    };
    const status = String(t.status ?? "").toUpperCase();
    const action = String(t.action ?? "").toUpperCase();
    const rc = String(t.reason_code ?? "");
    const isClose = status === "CLOSED" || action.startsWith("CLOSE");
    const hasGiveback =
      t.giveback_pct != null ||
      rc === "REASON_GIVEBACK_CLOSE" ||
      action.includes("GIVEBACK");
    const bypass = EXIT_QUALITY_BYPASS_CODES.has(rc);

    if ((isClose || hasGiveback) && !EXIT_QUALITY_BLOCK_CODES.has(rc)) {
      // Routine confirmed closes (plain take-profit/stop exits) are NOT
      // exit-quality events — they already render in the trades table. Only
      // giveback closes and threshold-bypass closes belong on this panel;
      // heartbeats (no action/reason) and routine sweeps are skipped above.
      if (!hasGiveback && !bypass) continue;
      events.push({
        ...base,
        kind: "giveback_close",
        eventCode: bypass ? rc.replace(/^REASON_/, "") : "GIVEBACK_CLOSE",
        reasonCode: rc || "REASON_GIVEBACK_CLOSE",
        peakGainPct: Number.isFinite(Number(t.peak_gain_pct)) ? Number(t.peak_gain_pct) : undefined,
        givebackPct: Number.isFinite(Number(t.giveback_pct)) ? Number(t.giveback_pct) : undefined,
        realizedPnlHkd: Number.isFinite(Number(t.realized_pnl_hkd ?? t.realized_pnl))
          ? Number(t.realized_pnl_hkd ?? t.realized_pnl)
          : undefined,
        detail: typeof t.detail === "string" ? t.detail.slice(0, 200) : undefined,
      });
      continue;
    }
    if (EXIT_QUALITY_BLOCK_CODES.has(rc)) {
      events.push({
        ...base,
        kind: "throttle_block",
        eventCode: "THROTTLE_BLOCK",
        reasonCode: rc,
        detail: [
          t.hold_minutes != null ? `held ${t.hold_minutes}m` : null,
          t.pnl_pct != null ? `pnl ${(Number(t.pnl_pct) * 100).toFixed(1)}%` : null,
        ].filter(Boolean).join(" · ") || undefined,
      });
    }
  }
  return events.sort((a, b) => b.ts.localeCompare(a.ts)).slice(0, limit);
}

export type HSIExploreBudget = {
  maxPerDay: number;
  minGapMinutes: number;
  reason: string;
  updatedAt: string | null;
};

// Pure parse of the watcher budget doc (scripts/watch_explore.py). Null on
// missing/invalid so callers degrade to silence.
export function parseExploreBudget(data: any): HSIExploreBudget | null {
  if (!data || typeof data !== "object") return null;
  const maxPerDay = Number(data.max_per_day);
  if (!isFinite(maxPerDay) || maxPerDay < 1) return null;
  const gap = Number(data.min_gap_minutes);
  return {
    maxPerDay,
    minGapMinutes: isFinite(gap) && gap > 0 ? gap : 60,
    reason: String(data.reason ?? ""),
    updatedAt: typeof data.updated_at === "string" ? data.updated_at : null,
  };
}

/** Watcher budget: Mongo hsi_state 'explore_budget' (k8s), file fallback (dev). */
export async function getHSIExploreBudget(): Promise<HSIExploreBudget | null> {
  if (isMongoConfigured()) {
    try {
      const db = await getDb();
      const doc = await db.collection("hsi_state").findOne({ _id: "explore_budget" as any });
      const parsed = parseExploreBudget((doc as any)?.data);
      if (parsed) return parsed;
    } catch { /* fall through to files */ }
  }
  try {
    const raw = await fs.readFile(path.join(ROOT, "data", "state", "explore_budget.json"), "utf8");
    return parseExploreBudget(JSON.parse(raw));
  } catch { return null; }
}

/** Mongo-first read of recent journal rows across hsi_trades days (all kinds),
 *  for exit-quality extraction. Falls back to local trade files in dev. */
export async function getHSIJournalRows(days = 14): Promise<any[]> {
  const cutoff = Date.now() - (days + 1) * 86_400_000;
  const mongo = await mongoHSITrades();
  if (mongo) {
    const out: any[] = [];
    for (const d of mongo) {
      if (new Date(d.date + "T12:00:00").getTime() < cutoff) continue;
      out.push(...d.trades);
    }
    return out;
  }
  const files = (await safeLs(TRADES_DIR)).filter((f) => f.startsWith("trades-") && f.endsWith(".jsonl"));
  const dated = files
    .map((f) => ({ f, m: f.match(/trades-(\d{4}-\d{2}-\d{2})/)?.[1] ?? "" }))
    .filter((x): x is { f: string; m: string } => !!x.m && new Date(x.m + "T12:00:00").getTime() >= cutoff)
    .sort((a, b) => b.m.localeCompare(a.m));
  const out: any[] = [];
  for (const { f } of dated) {
    const raw = await fs.readFile(path.join(TRADES_DIR, f), "utf8").catch(() => "");
    for (const line of raw.split("\n")) {
      if (!line.trim()) continue;
      try { out.push(JSON.parse(line)); } catch { /* skip malformed */ }
    }
  }
  return out;
}

// Generic Mongo-first reader for pushed time-series (hsi_iv / hsi_sentiment).
// Returns the newest `limit` rows sorted ascending by timestamp.
async function mongoHSITimeSeries(coll: string, tsField: string, limit: number): Promise<any[] | null> {
  if (!isMongoConfigured()) return null;
  try {
    const db = await getDb();
    const rows = await db.collection(coll).find({}).sort({ [tsField]: -1 }).limit(limit).toArray();
    if (rows.length === 0) return null;
    return rows.map(({ _id, ...r }) => r).reverse(); // → ascending for sparkline use
  } catch { return null; }
}

async function readJsonlTail(file: string, n: number) {
  try {
    const raw = await fs.readFile(file, "utf8");
    const lines = raw.split("\n").filter(Boolean);
    return lines.slice(-n).map((l) => { try { return JSON.parse(l); } catch { return null; } }).filter(Boolean);
  } catch { return []; }
}
