// MT4 signal-api client. Server-side only.

const BASE = process.env.SIGNAL_API_BASE_URL || "https://signal-api.nexvision.cc";
const KEY = process.env.SIGNAL_API_KEY || "";
const TIMEOUT_MS = 8000;

export type MT4Health = {
  pod: string;
  status: string;
  strategies: { symbols: string[]; warnings: string | null };
  store: {
    bars_total: number;
    series_total: number;
    signals_total: number;
    signals_active: number;
    signals_expired: number;
    signals_cancelled: number;
    data_file: string;
  };
  runtime: {
    agents: Record<string, { age_seconds: number; ea_id: string; ea_version?: string; healthy: boolean; last_log_at: string; level: string; message: string; observed: boolean; stale_after_seconds: number }>;
    bars?: {
      all_symbols_fresh: boolean;
      fresh_symbols: string[];
      stale_symbols: string[];
      observed_symbol_count: number;
      symbols: Record<string, { age_seconds: number; feed_id: string; latest_open_time: string; stale: boolean }>;
    };
  };
  time_utc?: string;
  // Risk-gate kill-switch status (signal-api /healthz §VAL-MT4-007). Present on
  // builds with internal/riskgate wired; older builds omit it entirely.
  risk_gate?: { enabled: boolean; trading_state?: string };
};

async function call<T>(path: string, init: RequestInit = {}, allowNoAuth = false): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", ...(init.headers as any) };
  if (KEY && !allowNoAuth) headers["X-API-Key"] = KEY;
  const url = `${BASE}${path}`;
  const res = await fetch(url, {
    ...init,
    headers,
    cache: "no-store",
    signal: AbortSignal.timeout(TIMEOUT_MS),
    ...(init.signal ? { signal: init.signal } : {}),
  }).catch((e: any) => {
    const msg = e?.name === "TimeoutError" ? `timeout after ${TIMEOUT_MS}ms` : (e?.message ?? String(e));
    throw new Error(`signal-api unreachable ${path}: ${msg}`);
  });
  if (!res.ok) {
    throw new Error(`signal-api ${res.status} ${path}`);
  }
  return res.json() as Promise<T>;
}

/**
 * Detect whether MT4 symbol staleness is explained by a closed market rather
 * than a real feed problem. Forex/CFD/equity sessions close Friday ~22:00 UTC
 * and reopen Sunday ~22:00 UTC; while closed, no new bars arrive so every
 * observed symbol goes stale at once. That uniform staleness on a UTC weekend
 * is expected, not degradation.
 *
 * Partial staleness on a weekend (some fresh, some stale) is left to flag — a
 * 24/7 symbol that stopped refreshing is still worth surfacing.
 */
export function isMT4MarketClosed(
  bars: { fresh_symbols?: string[]; stale_symbols?: string[] } | null | undefined,
  now: Date = new Date(),
): boolean {
  if (!bars) return false;
  const fresh = bars.fresh_symbols ?? [];
  const stale = bars.stale_symbols ?? [];
  const dow = now.getUTCDay(); // 0=Sun .. 6=Sat
  const isWeekend = dow === 0 || dow === 6;
  return isWeekend && fresh.length === 0 && stale.length > 0;
}

export async function getMT4Health(): Promise<MT4Health & { pod: string }> {
  // /healthz is unauthenticated; runtime info is embedded in newer builds, fallback to /api/v1/runtime
  const h = await call<any>("/healthz", {}, true);
  let pod = h.pod ?? h.runtime?.pod ?? "—";
  if (pod === "—" && h.runtime?.agents) {
    // derive a pod id from any agent's ea_id region if present
    const first = Object.values(h.runtime.agents)[0] as any;
    pod = first?.ea_id ? first.ea_id.split("-").slice(0, 2).join("-") : "—";
  }
  return { ...h, pod };
}

export async function getMT4Signals(opts: { limit?: number; status?: string; symbol?: string } = {}) {
  const q = new URLSearchParams();
  if (opts.limit) q.set("limit", String(opts.limit));
  if (opts.status) q.set("status", opts.status);
  if (opts.symbol) q.set("symbol", opts.symbol);
  return call<any>(`/api/v1/signals/history?${q.toString()}`);
}

export async function getMT4Instruments() {
  return call<any>("/api/v1/instruments?scope=collector");
}

export async function getMT4SymbolSpec(symbol: string) {
  return call<any>(`/api/v1/symbol-spec?symbol=${encodeURIComponent(symbol)}`);
}

export type MT4Bar = {
  symbol: string;
  timeframe: string;
  open_time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  digits?: number;
};

export type MT4BarsResponse = { bars: MT4Bar[]; count: number; success: boolean };

export async function getMT4BarsHistory(symbol: string, limit = 50, timeframe = "M1"): Promise<MT4BarsResponse> {
  return call<MT4BarsResponse>(`/api/v1/bars/history?symbol=${encodeURIComponent(symbol)}&timeframe=${timeframe}&limit=${limit}`);
}

export type MT4MarketQuote = {
  symbol: string;
  price: number | null;
  change: number | null;
  changePct: number | null;
  series: number[];
  asOf: string | null;
  digits: number | null;
  available: boolean;
  reason?: string;
};

export async function getMT4MarketQuote(symbol: string, barsLimit = 60): Promise<MT4MarketQuote> {
  try {
    const res = await getMT4BarsHistory(symbol, barsLimit);
    const bars = res.bars ?? [];
    if (bars.length === 0) {
      return { symbol, price: null, change: null, changePct: null, series: [], asOf: null, digits: null, available: false, reason: "no bars" };
    }
    const digits = bars[0].digits ?? null;
    const series = bars.map((b) => b.close);
    const price = bars[bars.length - 1].close;
    const first = bars[0].open;
    const change = price - first;
    const changePct = first !== 0 ? (change / first) * 100 : null;
    return { symbol, price, change, changePct, series, asOf: bars[bars.length - 1].open_time, digits, available: true };
  } catch (e: any) {
    return { symbol, price: null, change: null, changePct: null, series: [], asOf: null, digits: null, available: false, reason: e?.message ?? "unreachable" };
  }
}

export async function getMT4MarketQuotes(symbols: string[], barsLimit = 60): Promise<MT4MarketQuote[]> {
  return Promise.all(symbols.map((s) => getMT4MarketQuote(s, barsLimit)));
}

export async function getMT4Positions() {
  return call<any>("/api/v1/positions");
}

// getMT4RuntimeLogs — removed. The upstream /api/v1/runtime/logs returned 404.
// Use getMT4Logs (below) against the working /api/v1/logs endpoint instead.
export async function getMT4Logs(opts: { level?: string; limit?: number; source?: string } = {}) {
  const q = new URLSearchParams();
  if (opts.level) q.set("level", opts.level);
  if (opts.limit) q.set("limit", String(opts.limit));
  if (opts.source) q.set("source", opts.source);
  return call<any>(`/api/v1/logs?${q.toString()}`);
}

// ─── Risk-gate denial log (architecture E1 / B1) ───────────────────────────
// signal-api logs every refused publish as a structured entry whose message is
// either key=value text ("… denial_code=LOT_EXCEEDS_CAP reason=… …") or a JSON
// body ('{"denial_code":…,"reason":…}') — the Go logger emits the same fields
// both ways depending on sink. This classifies those entries for the MT4 page.

export type MT4DenialRow = {
  ts: string;
  level: string;
  source: string;
  symbol?: string;
  denialCode: string;
  reason: string;
  correlationId?: string;
};

// Denial-code enum mirrored from signal-api internal/riskgate/codes.go. Used to
// distinguish real gate denials from noise and to badge known vs unknown codes.
export const KNOWN_MT4_DENIAL_CODES = new Set([
  "LOT_EXCEEDS_CAP",
  "LOT_PRECISION_CLAMPED",
  "DUPLICATE_SIGNAL",
  "RATE_LIMITED",
  "TRADING_HALTED",
  "TRADING_REDUCING",
  "DAILY_SIGNAL_CAP",
  "CLOSE_EXCEEDS_POSITION",
  "UNKNOWN_POSITION",
  "COOLDOWN_ACTIVE",
]);

const DENIAL_MARKER = "denied by risk gate";

function extractField(msg: string, field: string): string | undefined {
  const m = new RegExp(`${field}=("[^"]*"|\\S+)`).exec(msg);
  if (!m) return undefined;
  return m[1].replace(/^"|"$/g, "");
}

/**
 * Classify risk-gate denial rows out of raw signal-api log entries. Accepts
 * both message encodings:
 * - text:  contains "denied by risk gate" + `denial_code=X` (+ optional
 *          symbol= / correlation_id= / reason=)
 * - JSON:  message parses as an object carrying denial_code/reason directly
 *          (the ingest path stores the structured body verbatim)
 * Returns denials sorted newest-first plus the count of skipped non-denial /
 * malformed rows, so the UI can show "N of M log rows were denials".
 */
export function classifyMT4Denials(logs: any[]): { denials: MT4DenialRow[]; scanned: number } {
  const scanned = Array.isArray(logs) ? logs.length : 0;
  const denials: MT4DenialRow[] = [];
  for (const e of logs ?? []) {
    if (!e || typeof e.message !== "string") continue;
    let code: string | undefined;
    let reason = "";
    let symbol: string | undefined;
    let correlationId: string | undefined;
    let ts: string;

    if (e.message.includes(DENIAL_MARKER)) {
      // Text encoding — denial_code may be quoted ("NOT_A_CODE") or bare.
      code = extractField(e.message, "denial_code");
      if (!code || !/^[A-Z][A-Z0-9_]*$/.test(code)) continue;
      reason = extractField(e.message, "reason") ?? "";
      symbol = extractField(e.message, "symbol");
      correlationId = extractField(e.message, "correlation_id");
      // Envelope timestamps are authoritative for plain-text entries.
      ts = String(e.logged_at ?? e.loggedAt ?? e.ts ?? "");
    } else if (e.message.trimStart().startsWith("{")) {
      // JSON encoding — parse defensively; anything without a denial_code or
      // without the marker is ordinary log noise.
      try {
        const j = JSON.parse(e.message);
        if (!j || typeof j !== "object") continue;
        code = typeof j.denial_code === "string" ? j.denial_code : undefined;
        if (!code || !/^[A-Z][A-Z0-9_]*$/.test(code)) continue;
        reason = typeof j.reason === "string" ? j.reason : "";
        symbol = typeof j.symbol === "string" ? j.symbol : undefined;
        correlationId = typeof j.correlation_id === "string" ? j.correlation_id : undefined;
        // For JSON bodies the envelope `ts` is the ingest/receive time, not
        // the event time — only an embedded timestamp is authoritative. Rows
        // without one get "" and sort last (unknown time ≠ newest).
        ts = String(j.logged_at ?? j.loggedAt ?? j.ts ?? "");
      } catch {
        continue; // not valid JSON — plain log line mentioning "{"
      }
    } else {
      continue;
    }

    denials.push({
      ts,
      level: String(e.level ?? ""),
      source: String(e.source ?? ""),
      symbol,
      denialCode: code,
      reason,
      correlationId,
    });
  }
  denials.sort((a, b) => b.ts.localeCompare(a.ts));
  return { denials, scanned };
}

/** Recent risk-gate denials for the MT4 oversight panel. Degrades to [] when
 *  signal-api is unreachable — the page must still render its empty state. */
export async function getRiskGateDenials(limit = 200): Promise<MT4DenialRow[]> {
  try {
    const res = await getMT4Logs({ limit });
    return classifyMT4Denials(res?.logs ?? res ?? []).denials.slice(0, limit);
  } catch {
    return [];
  }
}

// ─── Signal→execution reconciliation ───────────────────────────────────────

export type ReconRow = {
  signalId: string;
  symbol: string;
  direction: string;
  signalTime: string;
  status: string;
  entryPrice?: number;
  stopLoss?: number;
  takeProfit?: number;
  acknowledged: boolean;
  orderTicket?: string;
  positionStatus?: string;
  profit?: number;
  lots?: number;
  // v3.16 quarantine lane: "quarantine" when the signal was server-tagged
  // for the quarantine magic (losing-pattern flow, reduced size).
  lane: "live" | "quarantine";
  magic?: number;
  outcome: "executed" | "missed" | "cancelled" | "pending" | "unknown";
};

export type MT4ReconSummary = {
  executed: number;
  missed: number;
  cancelled: number;
  pending: number;
  error: number;
  unknown: number;
  total: number;
};

// Pure signal→outcome classification. Exported so tests and the exec-gap
// detector share one definition of "missed".
// `cancelled` bucket = not a missed entry trade:
//   - CLOSE-action signals expiring unconsumed (close instruction, no entry)
//   - CANCELLED with cancel_reason (pulled upstream before ever being offered)
export function classifySignals(signals: any[], positions: any[]): { rows: ReconRow[]; summary: MT4ReconSummary } {
  const posBySignal = new Map<string, any>();
  for (const p of positions) if (p.signal_id) posBySignal.set(p.signal_id, p);

  // D20 fix: check acknowledgement/position BEFORE ACTIVE.
  // H6m fix: total = sum of buckets (not signals.length).
  let executed = 0, missed = 0, cancelled = 0, pending = 0, error = 0, unknown = 0;
  const rows: ReconRow[] = signals.map((s) => {
    const acked = Array.isArray(s.acknowledged_by) && s.acknowledged_by.length > 0;
    const ticket = s.acknowledged_by?.[0]?.order_ticket;
    const pos = posBySignal.get(s.id);
    const status = String(s.status).toUpperCase();
    const action = String(s.action ?? "OPEN").toUpperCase();
    let outcome: ReconRow["outcome"] = "unknown";

    // 1. Check ack/position BEFORE ACTIVE — an acked still-ACTIVE signal is executed
    if (acked || pos) {
      outcome = "executed"; executed++;
    } else if (status === "CONSUMED" || status === "FILLED") {
      outcome = "executed"; executed++;
    } else if (
      (status === "EXPIRED" || status === "CANCELLED") &&
      (action === "CLOSE" || (status === "CANCELLED" && s.cancel_reason))
    ) {
      outcome = "cancelled"; cancelled++; // not a missed entry trade
    } else if (status === "EXPIRED" || status === "CANCELLED") {
      outcome = "missed"; missed++;
    } else if (status === "ERROR" || status === "REJECTED") {
      outcome = "unknown"; error++; // named, counted bucket
    } else if (status === "ACTIVE") {
      outcome = "pending"; pending++;
    } else {
      outcome = "unknown"; unknown++; // unrecognised status — still counted
    }

    const lane = (s as any)?.quarantine ? "quarantine" : "live";

    return {
      signalId: s.id,
      symbol: s.symbol,
      direction: s.direction,
      signalTime: s.signal_time ?? s.published_at,
      status,
      entryPrice: s.entry_price,
      stopLoss: s.stop_loss,
      takeProfit: s.take_profit,
      acknowledged: acked,
      orderTicket: ticket,
      positionStatus: pos?.status,
      profit: pos ? Number(pos.profit ?? 0) + Number(pos.commission ?? 0) + Number(pos.swap ?? 0) : undefined,
      lots: pos?.lots ?? s.suggested_lots,
      lane,
      magic: pos?.magic,
      outcome,
    };
  });
  const total = executed + missed + cancelled + pending + error + unknown;
  return { rows, summary: { executed, missed, cancelled, pending, error, unknown, total } };
}

export async function getMT4Reconciliation(limit = 50): Promise<{ rows: ReconRow[]; summary: MT4ReconSummary }> {
  const [sigRes, posRes] = await Promise.all([
    getMT4Signals({ limit }),
    getMT4Positions().catch(() => ({ positions: [] })),
  ]);
  return classifySignals(sigRes?.signals ?? [], (posRes as any)?.positions ?? []);
}

// ─── Paired trade history + open positions ───────────────────────────────
// Positions carry the full round trip (open_* + close_* + profit/commission/
// swap), so pairing is a filter, not a join. Pre-v2.09 executor bug left
// open_price 0/null on ~230/461 historical rows (unrecoverable) — the UI
// renders those entries as "—" rather than a fabricated 0.

export type MT4ClosedTrade = {
  ticket: string;
  signalId?: string;
  symbol: string;
  direction: string;
  lots: number;
  openTime: string;
  openPrice: number | null;
  closeTime: string;
  closePrice: number | null;
  profit: number;
  commission: number;
  swap: number;
  net: number;
  magic?: number;
  quarantine?: boolean;
};

export type MT4OpenPosition = {
  ticket: string;
  signalId?: string;
  symbol: string;
  direction: string;
  lots: number;
  openTime: string;
  openPrice: number | null;
  floating: number;
  magic?: number;
};

function mt4Net(p: any): number {
  return Number(p.profit ?? 0) + Number(p.commission ?? 0) + Number(p.swap ?? 0);
}

// Pure (exported for tests): CLOSED rows with a close_time, newest first.
export function buildMT4TradeHistory(positions: any[]): MT4ClosedTrade[] {
  const out: MT4ClosedTrade[] = [];
  for (const p of positions ?? []) {
    if (String(p.status ?? "").toUpperCase() !== "CLOSED" || !p.close_time) continue;
    const op = Number(p.open_price);
    const cp = Number(p.close_price);
    out.push({
      ticket: String(p.ticket ?? p.order_ticket ?? ""),
      signalId: p.signal_id ? String(p.signal_id) : undefined,
      symbol: String(p.symbol ?? ""),
      direction: String(p.direction ?? p.side ?? p.type ?? ""),
      lots: Number(p.lots ?? p.volume ?? 0),
      openTime: String(p.open_time ?? ""),
      openPrice: Number.isFinite(op) && op > 0 ? op : null,
      closeTime: String(p.close_time ?? ""),
      closePrice: Number.isFinite(cp) && cp > 0 ? cp : null,
      profit: Number(p.profit ?? 0),
      commission: Number(p.commission ?? 0),
      swap: Number(p.swap ?? 0),
      net: mt4Net(p),
      magic: p.magic != null ? Number(p.magic) : undefined,
      ...(p.quarantine || Number(p.magic) === 26032602 ? { quarantine: true } : {}),
    });
  }
  out.sort((a, b) => String(b.closeTime).localeCompare(String(a.closeTime)));
  return out;
}

// Pure (exported for tests): OPEN rows (or no status + no close_time — the
// exposure-rollup convention), oldest first.
export function buildMT4OpenPositions(positions: any[]): MT4OpenPosition[] {
  const out: MT4OpenPosition[] = [];
  for (const p of positions ?? []) {
    const st = String(p.status ?? "").toUpperCase();
    if (!(st === "OPEN" || (!p.status && !p.close_time))) continue;
    const op = Number(p.open_price);
    out.push({
      ticket: String(p.ticket ?? p.order_ticket ?? ""),
      signalId: p.signal_id ? String(p.signal_id) : undefined,
      symbol: String(p.symbol ?? ""),
      direction: String(p.direction ?? p.side ?? p.type ?? ""),
      lots: Number(p.lots ?? p.volume ?? 0),
      openTime: String(p.open_time ?? ""),
      openPrice: Number.isFinite(op) && op > 0 ? op : null,
      floating: mt4Net(p),
      magic: p.magic != null ? Number(p.magic) : undefined,
    });
  }
  out.sort((a, b) => String(a.openTime).localeCompare(String(b.openTime)));
  return out;
}

// ─── Forward-test multi-window & per-symbol analytics ─────────────────────

export type MT4WindowStats = {
  trades: number;
  wins: number;
  losses: number;
  winRate: number | null;
  net: number;
  pf: number | null;
  avgWin: number | null;
  avgLoss: number | null;
  maxDD: number;
  liveNet: number;
  quarantineNet: number;
};

export type MT4StrategyBreakdownRow = {
  key: string;
  symbol: string;
  direction: string;
  lane: "live" | "quarantine";
  stats30d: MT4WindowStats;
  stats90d: MT4WindowStats;
};

export type MT4ForwardSummary = {
  w7d: MT4WindowStats;
  w30d: MT4WindowStats;
  w90d: MT4WindowStats;
  allTime: MT4WindowStats;
  byDay90d: { date: string; net: number }[];
  byStrategy: MT4StrategyBreakdownRow[];
};

const MS_PER_DAY = 86_400_000;

function calcWindowStats(trades: MT4ClosedTrade[]): MT4WindowStats {
  const asc = [...trades].sort((a, b) => String(a.closeTime).localeCompare(String(b.closeTime)));
  let wins = 0, losses = 0, grossWin = 0, grossLoss = 0;
  let net = 0, liveNet = 0, quarantineNet = 0;
  let eq = 0, peak = 0, maxDD = 0;
  for (const t of asc) {
    net += t.net;
    if (t.quarantine || t.magic === 26032602) quarantineNet += t.net;
    else liveNet += t.net;
    if (t.net > 0) { wins++; grossWin += t.net; }
    else if (t.net < 0) { losses++; grossLoss += Math.abs(t.net); }
    eq += t.net;
    if (eq > peak) peak = eq;
    if (peak - eq > maxDD) maxDD = peak - eq;
  }
  return {
    trades: asc.length,
    wins,
    losses,
    winRate: asc.length > 0 ? wins / asc.length : null,
    net,
    pf: grossLoss > 0 ? grossWin / grossLoss : null,
    avgWin: wins > 0 ? grossWin / wins : null,
    avgLoss: losses > 0 ? -grossLoss / losses : null,
    maxDD,
    liveNet,
    quarantineNet,
  };
}

// Pure (exported for tests): narrow closed trades to one forward-test row so
// the history table can prove the aggregate. Direction accepts the broker's
// SELL/BUY aliases; lane is derived from magic like summarizeMT4ForwardTest.
export function filterMT4ClosedTrades(
  trades: MT4ClosedTrade[],
  filter: { symbol?: string; direction?: string; lane?: string },
): MT4ClosedTrade[] {
  const symbol = filter.symbol?.trim().toUpperCase();
  const dir = filter.direction?.trim().toUpperCase();
  const dirs = dir === "SHORT" ? ["SHORT", "SELL"] : dir === "LONG" ? ["LONG", "BUY"] : dir ? [dir] : null;
  const lane = filter.lane === "quarantine" || filter.lane === "live" ? filter.lane : null;
  return trades.filter((t) => {
    if (symbol && t.symbol.toUpperCase() !== symbol) return false;
    if (dirs && !dirs.includes(t.direction.toUpperCase())) return false;
    if (lane) {
      const tLane = t.quarantine || t.magic === 26032602 ? "quarantine" : "live";
      if (tLane !== lane) return false;
    }
    return true;
  });
}

export function summarizeMT4ForwardTest(trades: MT4ClosedTrade[], nowMs: number = Date.now()): MT4ForwardSummary {
  const c7 = nowMs - 7 * MS_PER_DAY;
  const c30 = nowMs - 30 * MS_PER_DAY;
  const c90 = nowMs - 90 * MS_PER_DAY;
  const withTs = trades
    .map((t) => ({ t, ts: new Date(t.closeTime).getTime() }))
    .filter((x) => Number.isFinite(x.ts));

  const t7 = withTs.filter((x) => x.ts >= c7).map((x) => x.t);
  const t30 = withTs.filter((x) => x.ts >= c30).map((x) => x.t);
  const t90 = withTs.filter((x) => x.ts >= c90).map((x) => x.t);

  const dayMap90 = new Map<string, number>();
  for (const t of t90) {
    const d = new Date(t.closeTime).toISOString().slice(0, 10);
    dayMap90.set(d, (dayMap90.get(d) ?? 0) + t.net);
  }
  const byDay90d = [...dayMap90.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([date, net]) => ({ date, net }));

  const groups = new Map<string, { symbol: string; direction: string; lane: "live" | "quarantine"; t30: MT4ClosedTrade[]; t90: MT4ClosedTrade[] }>();
  const ensure = (t: MT4ClosedTrade) => {
    const lane: "live" | "quarantine" = t.quarantine || t.magic === 26032602 ? "quarantine" : "live";
    const key = `${t.symbol}:${t.direction}:${lane}`;
    let g = groups.get(key);
    if (!g) {
      g = { symbol: t.symbol, direction: t.direction, lane, t30: [], t90: [] };
      groups.set(key, g);
    }
    return g;
  };
  for (const t of t90) ensure(t).t90.push(t);
  for (const t of t30) ensure(t).t30.push(t);

  const byStrategy: MT4StrategyBreakdownRow[] = [...groups.entries()]
    .map(([key, g]) => ({
      key,
      symbol: g.symbol,
      direction: g.direction,
      lane: g.lane,
      stats30d: calcWindowStats(g.t30),
      stats90d: calcWindowStats(g.t90),
    }))
    .sort((a, b) => b.stats30d.net - a.stats30d.net || b.stats90d.net - a.stats90d.net);

  return {
    w7d: calcWindowStats(t7),
    w30d: calcWindowStats(t30),
    w90d: calcWindowStats(t90),
    allTime: calcWindowStats(withTs.map((x) => x.t)),
    byDay90d,
    byStrategy,
  };
}

// ─── Server-side Order Decision Engine ─────────────────────────────────────

export type OrderDecision = {
  id: string;
  ticket?: number;
  action: "OPEN" | "CLOSE" | "HOLD";
  symbol: string;
  type: "BUY" | "SELL";
  lots: number;
  entry_price: number;
  stop_loss?: number;
  take_profit?: number;
  max_spread_pips: number;
  slippage: number;
  reason?: string;
  expires_at?: string;
  idempotency_key: string;
};

export function calculateOrderDecision(opts: {
  id: string;
  symbol: string;
  direction: string; // "BUY" | "SELL" | "LONG" | "SHORT"
  entryPrice: number;
  stopLoss?: number;
  takeProfit?: number;
  equity: number;
  riskPercent?: number;
  spec?: {
    tick_size?: number;
    tick_value?: number;
    min_lot?: number;
    max_lot?: number;
    lot_step?: number;
    digits?: number;
  };
}): OrderDecision {
  const {
    id,
    symbol,
    direction,
    entryPrice,
    stopLoss,
    takeProfit,
    equity,
    riskPercent = 1.0,
    spec = {},
  } = opts;

  const isBuy = direction.toUpperCase() === "BUY" || direction.toUpperCase() === "LONG";
  const orderType: "BUY" | "SELL" = isBuy ? "BUY" : "SELL";

  const tickSize = spec.tick_size ?? (symbol.includes("BTC") || symbol.includes("XAU") ? 0.01 : 0.0001);
  const tickValue = spec.tick_value ?? (symbol.includes("BTC") || symbol.includes("XAU") ? 1.0 : 10.0);
  const minLot = spec.min_lot ?? 0.01;
  const maxLot = spec.max_lot ?? 100.0;
  const lotStep = spec.lot_step ?? 0.01;

  // 1% Risk lot calculation from expected SL distance
  let lots = minLot;
  if (stopLoss && Math.abs(entryPrice - stopLoss) > 1e-6 && tickSize > 0) {
    const slDist = Math.abs(entryPrice - stopLoss);
    const lossPerLot = (slDist / tickSize) * tickValue;
    if (lossPerLot > 0) {
      const riskUSD = Math.max(100, equity) * (riskPercent / 100.0);
      const rawLots = riskUSD / lossPerLot;
      const steps = Math.round(rawLots / lotStep);
      lots = Math.max(minLot, Math.min(maxLot, steps * lotStep));
      // Fix floating point precision
      const decimals = lotStep < 1 ? Math.max(0, Math.round(-Math.log10(lotStep))) : 0;
      lots = Number(lots.toFixed(decimals));
    }
  }

  // Instrument-aware maximum allowable spread (in pips)
  let maxSpreadPips = 5.0;
  if (symbol.includes("BTC")) maxSpreadPips = 60.0;
  else if (symbol.includes("XAU")) maxSpreadPips = 6.0;
  else if (symbol.includes("WTI")) maxSpreadPips = 8.0;
  else if (symbol.includes("USD") || symbol.includes("EUR") || symbol.includes("JPY")) maxSpreadPips = 3.0;

  // Maximum allowable execution slippage (in broker points)
  const slippage = symbol.includes("BTC") ? 50 : 10;

  return {
    id,
    action: "OPEN",
    symbol,
    type: orderType,
    lots,
    entry_price: entryPrice,
    stop_loss: stopLoss,
    take_profit: takeProfit,
    max_spread_pips: maxSpreadPips,
    slippage,
    idempotency_key: `order-${symbol}-${id}`,
  };
}

