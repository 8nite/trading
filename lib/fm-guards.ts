// Reusable, PURE data guards for FM Mongo/query consumers (FM v2 fm-safety).
// Server-side only in spirit but dependency-free and side-effect-free, so they
// are unit-testable without Mongo.
//
// Bad doc shapes documented in mission diagnostics (algo_trading, live data):
//  1. 2026-07-07 phantom equity snapshot: equity=47,037 on a ~$99k account.
//     Equity-curve consumers computed a phantom −53% drawdown from it.
//  2. Pre-2026-07-23 risk_snapshots carry negative positions_value (sign bug,
//     fixed upstream on 2026-07-23). Raw summation corrupts gross-exposure /
//     invested-fraction math.
//  3. Duplicated logical order docs (2026-05-25/26): the same broker fill is
//     stored under multiple Mongo docs with different _id/createdAt.
//
// Guards EXCLUDE or FLAG these shapes; they never mutate or write data.

// ─── Constants (documented cut-offs) ──────────────────────────────────────

/** UTC day of the documented phantom equity snapshot. */
export const PHANTOM_EQUITY_DATE = "2026-07-07";
/** Account equity has plausibly never been below this (live account ~$99k
 *  since data begins 2026-05). A point on the phantom day below this floor is
 *  flagged. */
export const PHANTOM_EQUITY_FLOOR = 60000;
/** First UTC day on which upstream fixed the positions_value sign bug.
 *  Negative positions_value on/after this day is a NEW anomaly, not the
 *  known-bad legacy shape. */
export const LEGACY_POSITIONS_VALUE_CUTOFF = "2026-07-23";

// ─── Time helpers ─────────────────────────────────────────────────────────

/** UTC YYYY-MM-DD of a timestamp; "" when unparseable. */
export function dayKeyOf(ts: unknown): string {
  if (ts == null) return "";
  const d = new Date(ts as any);
  return Number.isFinite(d.getTime()) ? d.toISOString().slice(0, 10) : "";
}

function isoOrNull(ts: unknown): string | null {
  if (ts == null) return null;
  const d = new Date(ts as any);
  return Number.isFinite(d.getTime()) ? d.toISOString() : null;
}

// ─── 1. Phantom equity guard ──────────────────────────────────────────────

export type EquityPoint = { ts: string; equity: number };
export type FlaggedEquityPoint = EquityPoint & { flagReason: string };

/** Reason the point is a phantom, or null when plausible.
 *  Two rules:
 *  - documented: equity below the plausible floor ON the phantom day;
 *  - generic: an isolated >50% one-point dip (crashes are multi-day; the
 *    next point recovers to >50% of the previous equity). */
export function equityFlagReason(
  point: EquityPoint,
  prev?: EquityPoint,
  next?: EquityPoint,
): string | null {
  const day = dayKeyOf(point.ts);
  if (!Number.isFinite(point.equity)) return "implausible: non-finite equity";
  if (day === PHANTOM_EQUITY_DATE && point.equity < PHANTOM_EQUITY_FLOOR) {
    return `phantom: equity ${point.equity} below plausible floor on ${PHANTOM_EQUITY_DATE} (documented bad snapshot)`;
  }
  if (
    prev && next &&
    Number.isFinite(prev.equity) && Number.isFinite(next.equity) &&
    point.equity < prev.equity * 0.5 &&
    point.equity < next.equity * 0.5
  ) {
    return `phantom: isolated >50% one-point equity dip on ${day} (real drawdowns are sustained)`;
  }
  return null;
}

/** Partition a chronologically ordered equity curve into plausible points and
 *  flagged phantoms. Neighbour context comes from the raw series. */
export function sanitizeEquityCurve<T extends EquityPoint>(
  points: readonly T[],
): { kept: T[]; flagged: FlaggedEquityPoint[] } {
  const kept: T[] = [];
  const flagged: FlaggedEquityPoint[] = [];
  for (let i = 0; i < points.length; i++) {
    const reason = equityFlagReason(points[i], points[i - 1], points[i + 1]);
    if (reason) flagged.push({ ...points[i], flagReason: reason });
    else kept.push(points[i]);
  }
  return { kept, flagged };
}

// ─── 2. Legacy negative positions_value guard ─────────────────────────────

export type SanitizedPositionsValue = {
  /** Parsed positions_value; null when absent/unparseable. */
  value: number | null;
  flagged: boolean;
  reason?: string;
  /** true ⇒ consumers MUST exclude this doc from exposure / invested-fraction sums. */
  excluded: boolean;
};

/** Sanitize one risk-snapshot doc's positions_value.
 *  - pre-2026-07-23 negative ⇒ flagged as the known-bad legacy sign bug;
 *  - negative on/after the cut-off ⇒ flagged as an unreviewed new anomaly;
 *  both are excluded so exposure math never sums them raw. */
export function sanitizePositionsValue(doc: any): SanitizedPositionsValue {
  if (doc?.positions_value == null) {
    return { value: null, flagged: false, excluded: true };
  }
  const raw = Number(doc.positions_value);
  if (!Number.isFinite(raw)) {
    return { value: null, flagged: false, excluded: true };
  }
  if (raw < 0) {
    const day = dayKeyOf(doc?.timestamp);
    if (day && day < LEGACY_POSITIONS_VALUE_CUTOFF) {
      return {
        value: raw,
        flagged: true,
        reason: `known-bad: negative positions_value on ${day} (pre-${LEGACY_POSITIONS_VALUE_CUTOFF} sign bug)`,
        excluded: true,
      };
    }
    return {
      value: raw,
      flagged: true,
      reason: `suspicious: negative positions_value (on/after ${LEGACY_POSITIONS_VALUE_CUTOFF} cut-off, unreviewed)`,
      excluded: true,
    };
  }
  return { value: raw, flagged: false, excluded: false };
}

/** true only for the documented legacy shape: negative positions_value on a
 *  doc dated BEFORE the 2026-07-23 sign-bug cut-off. */
export function isLegacyNegativePositionsValue(doc: any): boolean {
  const day = dayKeyOf(doc?.timestamp);
  return (
    !!day &&
    day < LEGACY_POSITIONS_VALUE_CUTOFF &&
    Number(doc?.positions_value) < 0
  );
}

/** Sum positions_value across snapshot docs, skipping known-bad/suspicious
 *  docs entirely (they are NEVER summed raw) and unparseable/absent values. */
export function sumPositionsValueForExposure(docs: readonly any[]): number {
  let sum = 0;
  for (const d of docs ?? []) {
    const s = sanitizePositionsValue(d);
    if (s.flagged || s.value == null) continue;
    sum += s.value;
  }
  return sum;
}

// ─── 3. Order dedup guard ─────────────────────────────────────────────────

/** Stable broker-order identity for logical-order dedup.
 *
 *  IDENTITY HIERARCHY (documented, first match wins):
 *  1. `signal:<signal_id>:<side>` — one FM signal = one logical order per
 *     side. The live 2026-05-25/26 duplicates are duplicate SUBMISSIONS of
 *     the same signal: each retry got its own alpacaOrderId, but the pair
 *     shares signal_id, shares, run_id and fill price (verified live,
 *     read-only). Side is included so a buy and its later sell (which may
 *     reference the same signal context) stay distinct.
 *  2. `broker:<alpacaOrderId>:<filledAt|unfilled>` — re-synced copies of one
 *     broker fill collapse; distinct filledAt (partial fills) stay distinct.
 *  3. `logical:<ticker>|<side>|<shares>|<createdAt>` — fallback when neither
 *     a signal nor a broker id exists (e.g. hand-crafted docs).
 */
export function brokerOrderKey(o: any): string {
  const side = String(o?.side ?? "").toLowerCase();
  const signalId = o?.signalId ?? o?.signal_id;
  if (signalId != null && String(signalId).length > 0) {
    return `signal:${signalId}:${side}`;
  }
  const brokerId = o?.alpacaOrderId ?? o?.alpaca_order_id ?? o?.order_id ?? o?.client_order_id;
  if (brokerId != null && String(brokerId).length > 0) {
    const filledIso = isoOrNull(o?.filledAt ?? o?.filled_at) ?? "unfilled";
    return `broker:${brokerIdStr(brokerId)}:${filledIso}`;
  }
  const logical = [
    String(o?.ticker ?? "").toUpperCase(),
    side,
    Number(o?.shares ?? o?.filled_shares ?? 0),
    isoOrNull(o?.createdAt ?? o?.created_at) ?? String(o?._id ?? ""),
  ].join("|");
  return `logical:${logical}`;
}

function brokerIdStr(v: unknown): string {
  return String(v);
}

export type FlaggedOrder<T> = T & { dedupeKey: string };

/** Deduplicate logical orders by the stable broker-order identity.
 *  First occurrence in the given (caller-ordered) sequence wins; duplicates
 *  are returned with their dedupe key for flagging. Pure: no mutation. */
export function dedupeOrders<T>(orders: readonly T[]): { kept: T[]; flagged: FlaggedOrder<T>[] } {
  const seen = new Set<string>();
  const kept: T[] = [];
  const flagged: FlaggedOrder<T>[] = [];
  for (const o of orders ?? []) {
    const key = brokerOrderKey(o);
    if (seen.has(key)) {
      flagged.push(Object.assign({}, o as any, { dedupeKey: key }));
      continue;
    }
    seen.add(key);
    kept.push(o);
  }
  return { kept, flagged };
}

// ─── 4. FM analysis-accuracy helpers (2026-09-05 plan) ─────────────────────
// Pure, side-effect-free predicates so analysis consumers can separate real
// executions from test contamination without hiding any docs.

/** True for synthetic/test order docs that must never read as real fills
 *  (documented 2026-09-05: `TESTCAL` ticker, `MagicMock` broker ids). */
export function isSyntheticFmOrder(o: any): boolean {
  if (String(o?.ticker ?? "").toUpperCase() === "TESTCAL") return true;
  const ids = [o?.alpacaOrderId, o?.alpaca_order_id, o?.order_id, o?.client_order_id];
  return ids.some((v) => typeof v === "string" && /magicmock/i.test(v));
}

/** True only with positive fill evidence: a filled terminal status, an
 *  Alpaca fill status, or a positive filled_avg_price. A bare `submitted`
 *  doc is NOT fill evidence (unfilled GTC limits linger for days). */
export function isFilledFmOrder(o: any): boolean {
  const status = String(o?.status ?? "").toLowerCase();
  if (["filled", "executed", "complete"].includes(status)) return true;
  if (/fill/i.test(String(o?.alpaca_status ?? ""))) return true;
  return Number(o?.filled_avg_price) > 0;
}

// ─── 5. Benchmark alignment (2026-09-05 plan) ─────────────────────────────
// Aligns a benchmark close series to portfolio equity days WITHOUT
// fabricating points: nearest bench date wins only within maxGapDays, gaps
// forward-fill, leading gaps backfill flat from the first available point
// (never 0 — a 0 would draw a false cliff on the chart).

/** One equity day (UTC YYYY-MM-DD) with its return-vs-first-point pct. */
export type EquityDayPct = { day: string; pct: number };

export function alignBenchmarkToEquity(
  equityDays: readonly string[],
  benchCloses: readonly { date: string; close: number }[],
  maxGapDays = 5,
): { filled: number[]; hasBenchmark: boolean; missingDays: number } {
  const empty = { filled: [] as number[], hasBenchmark: false, missingDays: equityDays.length };
  if (equityDays.length === 0 || benchCloses.length === 0) return empty;
  const bench = [...benchCloses]
    .filter((b) => Number.isFinite(Number(b.close)) && /^\d{4}-\d{2}-\d{2}$/.test(String(b.date ?? "")))
    .sort((a, b) => String(a.date).localeCompare(String(b.date)));
  if (bench.length === 0) return empty;
  const benchMs = bench.map((b) => new Date(`${b.date}T00:00:00Z`).getTime());
  const closes: (number | null)[] = equityDays.map((day) => {
    const t = new Date(`${day}T00:00:00Z`).getTime();
    if (!Number.isFinite(t)) return null;
    let best: number | null = null;
    let bestDist = Infinity;
    for (let i = 0; i < bench.length; i++) {
      const dist = Math.abs(benchMs[i] - t);
      if (dist < bestDist) {
        bestDist = dist;
        best = Number(bench[i].close);
      }
    }
    return bestDist <= maxGapDays * 86_400_000 ? best : null;
  });
  const first = closes.find((v) => v != null);
  if (first == null) return empty;
  const norm = closes.map((v) => (v != null ? ((v - first) / first) * 100 : null));
  // Forward-fill, then backfill any leading gap flat (never 0).
  let last: number | null = null;
  const fwd = norm.map((v) => {
    if (v != null) last = v;
    return last;
  });
  const firstKnown = fwd.find((v) => v != null) ?? 0;
  const filled = fwd.map((v) => v ?? firstKnown);
  return {
    filled,
    hasBenchmark: true,
    missingDays: closes.filter((v) => v == null).length,
  };
}
