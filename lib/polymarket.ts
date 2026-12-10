// Polymarket paper-trading engine client (server-side only, read-only).
//
// Canonical system lives in ~/prediction-market (Flask :5002, engine SQLite,
// k8s svc `polymarket` ns `trading`, public https://polymarket.nexvision.cc).
// This dashboard NEVER trades — it reads the engine REST surface for
// oversight (health/quality/P&L/exposure + the /polymarket tab).

const ENV_BASE = process.env.POLYMARKET_BASE_URL || "";
const IN_CLUSTER = "http://polymarket.trading.svc.cluster.local";
const PUBLIC = "https://polymarket.nexvision.cc";
// In-cluster DNS is fastest and avoids TLS/egress; local dev uses the public host.
const PRIMARY = ENV_BASE || (process.env.KUBERNETES_SERVICE_HOST ? IN_CLUSTER : PUBLIC);
const FALLBACK = PRIMARY === IN_CLUSTER ? PUBLIC : IN_CLUSTER;
// Engine p95 ~4.6s (2026-10-16 baseline) clipped the old 4s budget and
// produced intermittent "polymarket unreachable" timeouts on slow responses
// (e.g. 2026-10-16 19:50Z dual-path timeout while the engine logged 200s).
// Page renders stay fast regardless: the cold path is still bounded by
// PAGE_BUDGET_MS below; the flight just gets longer to warm the cache.
const TIMEOUT_MS = Number(process.env.POLYMARKET_TIMEOUT_MS || "10000");

// Page loads are prioritized over fresh engine data: a cold fetch never
// blocks a render longer than this. The flight continues in the background
// and warms the cache for the next render/poll.
const PAGE_BUDGET_MS = 2500;

// ─── Cross-request TTL + single-flight ────────────────────────────────────
// Dashboard /api/health (probes + nav badge) fans out to 5 engine endpoints
// on every compute; without this the engine ate a full state + 20k-row
// equity pull every few seconds. Mirrors lib/health.ts + /api/quality.
const SUMMARY_TTL_MS = Number(process.env.POLYMARKET_CACHE_TTL_MS || "30000");
let _cache: PolymarketSummary | null = null;
let _cacheAt = 0;
let _flight: Promise<PolymarketSummary> | null = null;

export const POLYMARKET_TERMINAL_URL = "https://polymarket.nexvision.cc";

// ─── Live pilot (real money, Gate 5) ───────────────────────────────────
// Read-only oversight of the real-money auto-pilot: outcome rows in
// `engine_live_fills` + halt/slot/notional state. Needs engine image
// v4.48+ (routes added 2026-10-24); older engines 404 and the dashboard
// degrades to paper-only with an explicit "needs redeploy" note.
// Dollar-truth (chain vs venue vs ledger + redemptions) lives in the
// pilot-recon job, not the engine — this surface reports committed
// notionals and outcome counts, never invented P&L.

export type PolymarketLiveFill = {
  id: number;
  arm_id: string | null;
  window_id: string | null;
  token_id: string | null;
  side: string | null;
  kind: string | null;
  limit_cents: number | null;
  size: number | null;
  avg_fill_cents: number | null;
  status: string | null;
  reason: string | null;
  polymarket_order_id: string | null;
  tx_hash: string | null;
  ts: number;
};

export type PolymarketLiveStatus = {
  live_enabled: boolean;
  auto_pilot: boolean;
  parity_mode?: boolean;
  halt: { reason: string; ts: number } | null;
  slot_held: { window_id: string; opened_ts: number; release_ts: number }[];
  live_notional_today_usd: number;
  bets_today_utc?: number;
  daily_cap_usd: number;
  max_gross_usd: number;
  max_single_shares: number;
  taker_max_price_cents: number;
  max_open_windows?: number;
  max_window_usd?: number;
  max_daily_bets?: number;
  equity_floor_usd?: number;
  counts_by_status: Record<string, number>;
  total_fills: number;
  ts: number;
};

export type PolymarketLiveDay = { date: string; count: number; notional: number };

export type PolymarketLiveSummary = {
  available: boolean;
  reason?: string;
  status: PolymarketLiveStatus | null;
  fills: PolymarketLiveFill[];
  byDay: PolymarketLiveDay[];
  notionalCommittedUsd: number;
  filledCount: number;
  rejectedCount: number;
  failedCount: number;
  fetchedAt: string;
};

const LIVE_TTL_MS = Number(process.env.POLYMARKET_LIVE_CACHE_TTL_MS || "30000");
let _liveCache: PolymarketLiveSummary | null = null;
let _liveCacheAt = 0;
let _liveFlight: Promise<PolymarketLiveSummary> | null = null;

// Outcome rows that committed live money (venue saw an order).
function _movedMoney(f: PolymarketLiveFill): boolean {
  return !!f.polymarket_order_id;
}

export async function getPolymarketLiveSummary(): Promise<PolymarketLiveSummary> {
  const now = Date.now();
  if (_liveCache && now - _liveCacheAt < LIVE_TTL_MS) return _liveCache;
  if (!_liveFlight) {
    _liveFlight = fetchLiveSummary()
      .then((s) => {
        _liveCache = s;
        _liveCacheAt = Date.now();
        return s;
      })
      .finally(() => {
        _liveFlight = null;
      });
  }
  if (_liveCache) return _liveCache;
  return Promise.race([
    _liveFlight,
    new Promise<never>((_, reject) =>
      setTimeout(() => reject(new Error("polymarket live budget exceeded")), PAGE_BUDGET_MS)),
  ]);
}

async function fetchLiveSummary(): Promise<PolymarketLiveSummary> {
  const [status, fills] = await Promise.all([
    call<PolymarketLiveStatus>("/api/engine/live/status"),
    call<PolymarketLiveFill[]>("/api/engine/live/fills?limit=100").catch(() => [] as PolymarketLiveFill[]),
  ]);
  const rows = Array.isArray(fills) ? fills : [];
  const counts = status?.counts_by_status ?? {};
  const num = (v: any) => (Number.isFinite(Number(v)) ? Number(v) : 0);
  let notional = 0;
  const byDay = new Map<string, { count: number; notional: number }>();
  for (const f of rows) {
    if (!_movedMoney(f)) continue;
    if (String(f.side ?? "BUY").toUpperCase() !== "BUY") continue;
    const px = num(f.avg_fill_cents ?? f.limit_cents);
    const n = (num(f.size) * px) / 100;
    notional += n;
    if (Number.isFinite(f.ts) && f.ts > 0) {
      const k = new Date(f.ts * 1000).toISOString().slice(0, 10);
      const cur = byDay.get(k) ?? { count: 0, notional: 0 };
      cur.count += 1;
      cur.notional += n;
      byDay.set(k, cur);
    }
  }
  const filled = (counts["FILLED"] ?? 0) + (counts["POSTED_FOK"] ?? 0) + (counts["MATCHED"] ?? 0);
  const rejected = counts["REJECTED"] ?? 0;
  const failed = (counts["POST_FAILED"] ?? 0) + (counts["CANCELLED"] ?? 0) + (counts["TERMINAL"] ?? 0);
  return {
    available: true,
    status,
    fills: rows,
    byDay: [...byDay.entries()]
      .map(([date, v]) => ({ date, count: v.count, notional: v.notional }))
      .sort((a, b) => a.date.localeCompare(b.date)),
    notionalCommittedUsd: notional,
    filledCount: filled,
    rejectedCount: rejected,
    failedCount: failed,
    fetchedAt: new Date().toISOString(),
  };
}

// ─── Live P&L (cash-reconciled, read-only) ─────────────────────────────
// Headline real-money P&L without venue auth or chain-indexer secrets:
//   realized = (pusdNow - FUNDED_PUSD) + pendingCost
// pusdNow is one public ERC20 balanceOf (the deposit wallet is public);
// pendingCost is the ledger cost of tokens in still-open windows, classified
// via public Gamma (settled windows cached forever — settlement is
// immutable). This mirrors scripts/pilot_recon.py legs 1b+2, minus the
// venue leg (needs CLOB auth) and the halt write. Exact modulo ~cents of
// fees on the still-pending orders. All external calls TTL-cached +
// fail-soft: on any failure the panel degrades to the recon note.

import { ProxyAgent, fetch as undiciFetch } from "undici";

// Pilot bankroll + deposit wallet (public: funded on-chain 2026-10-24,
// see prediction-market checklist; address appears in every recon log).
const LIVE_WALLET = "0x34D4F74Ab7cAA5761076b479B1Bdda2B96d4Dd25";
const PUSD_TOKEN = "0xC011a7E12a19f7B1f670d46F03B03f3342E82DFB";
const FUNDED_PUSD = 200.171523;
const ERC20_BALANCEOF = "70a08231"; // bare selector — data is '0x'+this+addr

const GAMMA_BASE = "https://gamma-api.polymarket.com";
const RPC_URLS = (process.env.POLYMARKET_RPC_URLS ||
  "https://polygon-bor.publicnode.com,https://polygon.llamarpc.com,https://polygon-rpc.com")
  .split(",").map((s) => s.trim()).filter(Boolean);
const PNL_TTL_MS = Number(process.env.POLYMARKET_PNL_CACHE_TTL_MS || "60000");
const PNL_BUDGET_MS = 25000;
// Gamma fan-out concurrency: the shared HK proxy is a $5 nano — 38
// parallel TLS CONNECTs truncate POST bodies under load (proven live:
// publicnode rejected the identical eth_call as "invalid hex string of odd
// length" exactly when racing the fan-out, while the isolated call works).
// Bounded batches keep every leg reliable; settled windows cache forever.
const GAMMA_BATCH = 8;

export type WindowOutcome = "won" | "lost" | "open" | "unknown";

export type LivePnl = {
  available: boolean;
  reason?: string;
  pusdNow: number;
  funded: number;
  spent: number;
  pendingCost: number;
  realizedPnl: number;
  closedWins: number;
  closedLosses: number;
  closedCost: number;
  openWindows: { window_id: string; cost: number }[];
  /** per (window_id + token_id) settlement for the fills table */
  tokenStatus: Record<string, WindowOutcome>;
  fetchedAt: string;
};

let _dispatcher: ProxyAgent | null = null;
function proxyDispatcher(): ProxyAgent | undefined {
  const proxy = process.env.HTTPS_PROXY || process.env.HTTP_PROXY;
  if (!proxy) return undefined;
  if (!_dispatcher) _dispatcher = new ProxyAgent(proxy);
  return _dispatcher;
}

// External fetch honoring the HK egress proxy. Undici's OWN fetch is used
// with its own ProxyAgent (version-matched): the dashboard runs on Node 20
// whose built-in fetch is an older undici, and mixing a newer ProxyAgent
// into it corrupts POST bodies (proven live: publicnode rejected the
// identical eth_call as "invalid hex string" while direct worked). Undici's
// fetch is only used when a proxy is configured; everything else (and all
// other dashboard traffic) uses the global fetch untouched.
async function efetch(url: string, init?: RequestInit): Promise<Response> {
  const d = proxyDispatcher();
  if (!d) return fetch(url, init);
  return undiciFetch(url, { ...init, dispatcher: d } as any) as unknown as Promise<Response>;
}

const _gammaCache = new Map<string, { closed: boolean; wonByToken: Record<string, boolean> }>();
let _pusdCache: { v: number; at: number } | null = null;
let _pnlCache: LivePnl | null = null;
let _pnlCacheAt = 0;
let _pnlFlight: Promise<LivePnl> | null = null;

function b32(a: string): string {
  return a.toLowerCase().replace(/^0x/, "").padStart(64, "0");
}

async function fetchPusd(): Promise<number> {
  const now = Date.now();
  if (_pusdCache && now - _pusdCache.at < PNL_TTL_MS) return _pusdCache.v;
  const data = "0x" + ERC20_BALANCEOF + b32(LIVE_WALLET);
  const errs: string[] = [];
  for (const url of RPC_URLS) {
    try {
      const res = await efetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "eth_call", params: [{ to: PUSD_TOKEN, data }, "latest"] }),
        signal: AbortSignal.timeout(15000),
      });
      if (!res.ok) throw new Error(`rpc ${res.status}`);
      const body = (await res.json()) as any;
      if (body?.error) throw new Error(String(body.error?.message ?? body.error).slice(0, 120));
      const v = parseInt(String(body?.result ?? "0x0"), 16) / 1e6;
      if (!Number.isFinite(v)) throw new Error("non-numeric balance");
      _pusdCache = { v, at: Date.now() };
      return v;
    } catch (e: any) {
      errs.push(`${url}: ${e?.message ?? String(e)}`.slice(0, 160));
    }
  }
  throw new Error(`pusd unreadable: ${errs.join("; ")}`);
}

async function fetchWindowOutcomes(windowId: string): Promise<{ closed: boolean; wonByToken: Record<string, boolean> }> {
  const hit = _gammaCache.get(windowId);
  if (hit && hit.closed) return hit; // settlement immutable — cache forever
  if (hit && Date.now() - (hit as any).at < PNL_TTL_MS) return hit;
  const res = await efetch(`${GAMMA_BASE}/events?slug=${encodeURIComponent(windowId)}`, {
    headers: { Accept: "application/json", "User-Agent": "trading-dashboard/1.0" },
    signal: AbortSignal.timeout(15000),
  });
  if (!res.ok) throw new Error(`gamma ${res.status} ${windowId}`);
  const ev = (await res.json()) as any[];
  const m = ev?.[0]?.markets?.[0];
  if (!m) throw new Error(`gamma empty ${windowId}`);
  let oc = m.outcomes ?? [];
  let op = m.outcomePrices ?? [];
  if (typeof oc === "string") oc = JSON.parse(oc);
  if (typeof op === "string") op = JSON.parse(op);
  const px: Record<string, string> = {};
  (oc as string[]).forEach((o, i) => { px[o] = String((op as string[])[i]); });
  let ids: string[] = [];
  try { ids = JSON.parse(m.clobTokenIds ?? "[]"); } catch { ids = []; }
  const wonByToken: Record<string, boolean> = {};
  (oc as string[]).forEach((o, i) => { if (ids[i]) wonByToken[ids[i]] = px[o] === "1"; });
  const out = { closed: !!m.closed, wonByToken };
  _gammaCache.set(windowId, { ...out, at: Date.now() } as any);
  return out;
}

// Pure aggregation (exported for tests): fills + per-token settlement +
// chain cash → realized P&L. Unknown/unreadable windows count as pending
// (conservative: excluded from realized, included in open risk).
export function computeLivePnl(
  fills: PolymarketLiveFill[],
  tokenStatus: Record<string, WindowOutcome>,
  pusdNow: number,
): { realizedPnl: number; spent: number; pendingCost: number; closedWins: number; closedLosses: number; closedCost: number; openWindows: { window_id: string; cost: number }[] } {
  const moved = [...fills].filter(_movedMoney).sort((a, b) => (Number(a.ts) || 0) - (Number(b.ts) || 0));
  const byToken = new Map<string, { windows: Set<string>; buyShares: number; buyCost: number; sellShares: number; sellProceeds: number }>();
  for (const f of moved) {
    const t = String(f.token_id ?? "");
    if (!t) continue;
    const e = byToken.get(t) ?? { windows: new Set<string>(), buyShares: 0, buyCost: 0, sellShares: 0, sellProceeds: 0 };
    e.windows.add(String(f.window_id ?? ""));
    const sh = Number(f.size) || 0;
    const fillPx = Number(f.avg_fill_cents ?? f.limit_cents) || 0;
    const notion = (sh * fillPx) / 100;
    if (String(f.side ?? "BUY").toUpperCase() === "SELL") {
      e.sellShares += sh;
      e.sellProceeds += notion;
    } else {
      e.buyShares += sh;
      e.buyCost += notion;
    }
    byToken.set(t, e);
  }
  let pendingCost = 0, closedWins = 0, closedLosses = 0, closedCost = 0;
  const openByWindow = new Map<string, number>();
  for (const [tid, e] of byToken) {
    const st = tokenStatus[tid] ?? "unknown";
    const wid = [...e.windows].sort()[0] ?? "";
    const remShares = Math.max(0, e.buyShares - e.sellShares);
    const remCost = e.buyShares > 0 ? e.buyCost * (remShares / e.buyShares) : 0;
    if (remShares === 0 && e.buyShares > 0) {
      closedCost += e.buyCost;
      if (e.sellProceeds > e.buyCost) closedWins += 1;
      else closedLosses += 1;
    } else if (st === "won") {
      closedWins += 1;
      closedCost += e.buyCost;
    } else if (st === "lost") {
      closedLosses += 1;
      closedCost += e.buyCost;
    } else {
      pendingCost += remCost;
      if (wid) openByWindow.set(wid, (openByWindow.get(wid) ?? 0) + remCost);
    }
  }
  const spent = FUNDED_PUSD - pusdNow;
  return {
    realizedPnl: (pusdNow - FUNDED_PUSD) + pendingCost,
    spent,
    pendingCost,
    closedWins,
    closedLosses,
    closedCost,
    openWindows: [...openByWindow.entries()]
      .map(([window_id, cost]) => ({ window_id, cost }))
      .sort((a, b) => a.window_id.localeCompare(b.window_id)),
  };
}

export async function getPolymarketLivePnl(): Promise<LivePnl> {
  const now = Date.now();
  if (_pnlCache && now - _pnlCacheAt < PNL_TTL_MS) return _pnlCache;
  if (!_pnlFlight) {
    _pnlFlight = fetchLivePnl()
      .then((s) => {
        _pnlCache = s;
        _pnlCacheAt = Date.now();
        return s;
      })
      .finally(() => {
        _pnlFlight = null;
      });
  }
  if (_pnlCache) return _pnlCache;
  // Generous budget: cold path is pusd + bounded Gamma batches (~10-15s
  // measured through the shared nano proxy); the flight warms all caches
  // behind it, so warm loads resolve in ~1-2s. The page streams via
  // Suspense regardless — this only bounds the worst case.
  return Promise.race([
    _pnlFlight,
    new Promise<never>((_, reject) =>
      setTimeout(() => reject(new Error("polymarket pnl budget exceeded")), PNL_BUDGET_MS)),
  ]);
}

// ─── Live ledger honesty helpers ───────────────────────────────────────
// Status semantics (engine/live_exec.py): REJECTED rows are pre-venue
// refusals (book-fetch failure, depth gate, depth walk — NOT only depth);
// POST_FAILED rows never carry an order id (venue kill or post error, $0
// moved); POSTED_FOK rows are venue-accepted fill-or-kill orders (kills
// surface as POST_FAILED, never silently); MATCHED rows are the two manual
// Gate-3 shakedown fills, not auto-pilot flow.

export type FillClass =
  | "accepted" // venue-accepted FOK (money moved)
  | "manual" // MATCHED: manual Gate-3 shakedown (money moved)
  | "rejected-depth" // REJECTED with a depth reason
  | "rejected-other" // REJECTED for any other pre-venue reason
  | "failed-kill" // POST_FAILED: venue FOK-kill ("couldn't be fulfilled")
  | "failed-other"; // POST_FAILED / TERMINAL / CANCELLED, other reasons

export function classifyFill(f: PolymarketLiveFill): FillClass {
  const st = String(f.status ?? "");
  if (st === "MATCHED") return "manual";
  if (st === "POSTED_FOK" || st === "FILLED") return "accepted";
  if (st === "REJECTED") {
    const r = String(f.reason ?? "").toLowerCase();
    return r.includes("depth") ? "rejected-depth" : "rejected-other";
  }
  const r = String(f.reason ?? "").toLowerCase();
  if (r.includes("couldn't be ful")) return "failed-kill";
  return "failed-other";
}

async function fetchLivePnl(): Promise<LivePnl> {
  // Fills + chain cash in parallel (independent); Gamma fan-out after, since
  // it needs the distinct window list from the fills.
  const [fillsRes, pusdNow] = await Promise.all([
    call<PolymarketLiveFill[]>("/api/engine/live/fills?limit=1000").catch(() => [] as PolymarketLiveFill[]),
    fetchPusd(),
  ]);
  const fills = Array.isArray(fillsRes) ? fillsRes : [];
  const moved = fills.filter(_movedMoney);
  const windows = [...new Set(moved.map((f) => String(f.window_id ?? "")).filter(Boolean))];
  // Bounded batches (see GAMMA_BATCH): settled windows hit the module
  // cache, so steady-state only fetches the few still-open ones.
  const settled: [string, { closed: boolean; wonByToken: Record<string, boolean> } | null][] = [];
  for (let i = 0; i < windows.length; i += GAMMA_BATCH) {
    const batch: [string, { closed: boolean; wonByToken: Record<string, boolean> } | null][] = await Promise.all(
      windows.slice(i, i + GAMMA_BATCH).map(async (wid): Promise<[string, { closed: boolean; wonByToken: Record<string, boolean> } | null]> => {
        try {
          return [wid, await fetchWindowOutcomes(wid)] as const;
        } catch {
          return [wid, null] as const;
        }
      }),
    );
    settled.push(...batch);
  }
  const tokenStatus: Record<string, WindowOutcome> = {};
  const byWindow = new Map(settled.map(([wid, s]) => [wid, s]));
  for (const f of moved) {
    const tid = String(f.token_id ?? "");
    const wid = String(f.window_id ?? "");
    if (!tid || tokenStatus[tid]) continue;
    const s = byWindow.get(wid);
    if (!s) { tokenStatus[tid] = "unknown"; continue; }
    if (!s.closed) { tokenStatus[tid] = "open"; continue; }
    tokenStatus[tid] = s.wonByToken[tid] ? "won" : "lost";
  }
  const agg = computeLivePnl(moved, tokenStatus, pusdNow);
  const out: LivePnl = {
    available: true,
    pusdNow,
    funded: FUNDED_PUSD,
    ...agg,
    tokenStatus,
    fetchedAt: new Date().toISOString(),
  };
  console.log(`[polymarket-pnl] ok realized=${out.realizedPnl.toFixed(2)} pusd=${pusdNow.toFixed(2)} closed=${agg.closedWins}W/${agg.closedLosses}L open=$${agg.pendingCost.toFixed(2)}`);
  return out;
}

// ─── Paper-mirror-live shadow lane ────────────────────────────────
// What the halted/idle live pilot WOULD have done on paper flow: the engine
// evaluates every paper TAKER against the Gate-5 gates (no orders, no keys)
// into `engine_mirror_fills` when ENGINE_PAPER_MIRROR_LIVE=1. Read-only
// oversight: accepts + skip funnel + raw rows. Settled P&L stays offline
// (scripts/mirror_live.py Gamma pass) — these endpoints carry counts only,
// never dollar-truth. Same degrade-to-empty contract as the live surface.

export type PolymarketMirrorFill = {
  id: number;
  window_id: string | null;
  token_id: string | null;
  side: string | null;
  kind: string | null;
  limit_cents: number | null;
  avg_fill_cents?: number | null;
  size: number | null;
  paper_size?: number | null;
  status: string | null;
  reason: string | null;
  ts: number;
};

export type PolymarketMirrorSummary = {
  available: boolean;
  reason?: string;
  enabled: boolean;
  logicVersion?: number;
  accepts: number;
  skips: number;
  todayAccepts: number;
  funnel: { reason: string; count: number }[];
  fills: PolymarketMirrorFill[];
  fetchedAt: string;
};

const MIRROR_TTL_MS = Number(process.env.POLYMARKET_MIRROR_CACHE_TTL_MS || "30000");
let _mirrorCache: PolymarketMirrorSummary | null = null;
let _mirrorCacheAt = 0;
let _mirrorFlight: Promise<PolymarketMirrorSummary> | null = null;

export async function getPolymarketMirrorSummary(): Promise<PolymarketMirrorSummary> {
  const now = Date.now();
  if (_mirrorCache && now - _mirrorCacheAt < MIRROR_TTL_MS) return _mirrorCache;
  if (!_mirrorFlight) {
    _mirrorFlight = fetchMirrorSummary()
      .then((s) => {
        _mirrorCache = s;
        _mirrorCacheAt = Date.now();
        return s;
      })
      .finally(() => {
        _mirrorFlight = null;
      });
  }
  if (_mirrorCache) return _mirrorCache;
  return Promise.race([
    _mirrorFlight,
    new Promise<never>((_, reject) =>
      setTimeout(() => reject(new Error("polymarket mirror budget exceeded")), PAGE_BUDGET_MS)),
  ]);
}

async function fetchMirrorSummary(): Promise<PolymarketMirrorSummary> {
  const [status, fills] = await Promise.all([
    call<any>("/api/engine/mirror/status"),
    call<PolymarketMirrorFill[]>("/api/engine/mirror/fills?limit=100").catch(() => [] as PolymarketMirrorFill[]),
  ]);
  const rows = Array.isArray(fills) ? fills : [];
  const counts: Record<string, number> = status?.counts_by_status ?? {};
  const funnelIn = Array.isArray(status?.skip_funnel) ? status.skip_funnel : [];
  const funnel: { reason: string; count: number }[] = [];
  for (const entry of funnelIn) {
    if (entry && typeof entry === "object") {
      for (const [reason, count] of Object.entries(entry)) {
        const n = Number(count);
        if (reason && Number.isFinite(n)) funnel.push({ reason, count: n });
      }
    }
  }
  funnel.sort((a, b) => b.count - a.count);
  return {
    available: true,
    enabled: !!status?.mirror_enabled,
    logicVersion: typeof status?.logic_version === "number" ? status.logic_version : undefined,
    accepts: counts["MIRROR_ACCEPT"] ?? 0,
    skips: counts["MIRROR_SKIP"] ?? 0,
    todayAccepts: Number(status?.accepts_today_utc ?? 0) || 0,
    funnel,
    fills: rows,
    fetchedAt: new Date().toISOString(),
  };
}

export type PolymarketBroker = {
  deposited: number;
  cash: number;
  realized_pnl: number;
  unrealized_pnl: number;
  equity: number;
};

export type PolymarketPosition = {
  window_id: string;
  side: string;
  shares: number;
  avg_price_cents: number;
  cost_basis_usd: number;
  /** Live book mid in the row's side terms (engine v4.51+; null when unquoted). */
  mark_mid_cents?: number | null;
};

// Pure helper (exported for tests): per-position unrealized vs live mark.
// Null when the engine reports no mark — never fabricated.
export function positionUnrealized(p: PolymarketPosition): number | null {
  const mark = p.mark_mid_cents;
  if (mark == null || !Number.isFinite(Number(mark))) return null;
  return ((Number(mark) - Number(p.avg_price_cents)) / 100) * Number(p.shares);
}

// ─── Paper trades (one row = one window: entry + exit + profit) ────────
// Paper fills are legs (BUY entry, SELL exit); settlement redemption ($1.00
// per winning share, $0 per losing share) lands as a SETTLE tape event with
// meta {outcome, credited_usd}. Grouping legs by window_id recovers the
// round-trip the terminal trade-history panel never shows (it lists legs).
// Gas is stored engine-side but omitted from the /fills wire shape, so
// profit here is proceeds − cost − fills fees (± dust gas, footnoted).

export type PaperFill = {
  id?: number;
  order_id?: string | null;
  window_id: string | null;
  side: string | null;
  price_cents: number | null;
  size: number | null;
  fee_usd: number | null;
  gas_usd?: number | null;
  liquidity: string | null;
  ts: number;
};

export type PaperTapeEvent = {
  id?: number;
  ts: number;
  kind: string | null;
  window_id: string | null;
  text?: string | null;
  meta?: { outcome?: string | null; credited_usd?: number | null } | null;
};

export type PaperTradeStatus = "OPEN" | "WON" | "LOST" | "CLOSED" | "UNKNOWN";

export type PaperTrade = {
  window_id: string;
  buyShares: number;
  buyCostUsd: number;
  buyAvgCents: number | null;
  entryTs: number | null;
  sellShares: number;
  sellProceedsUsd: number;
  sellAvgCents: number | null;
  settleCreditedUsd: number;
  settleOutcome: string | null;
  exitTs: number | null;
  feesUsd: number;
  proceedsUsd: number;
  profitUsd: number;
  status: PaperTradeStatus;
  lastTs: number;
};

// Pure aggregation (exported for tests): fills + SETTLE tape + open set →
/// one row per window. Unknown/unreadable settlement with no open position
// and no sells reads CLOSED (flat exit via sells) only when legs exist.
export function buildPaperTrades(
  fills: PaperFill[],
  tape: PaperTapeEvent[],
  openWindowIds: Set<string>,
  windowsById?: Map<string, { status: string | null; outcome: string | null }>,
): PaperTrade[] {
  const settleByWindow = new Map<string, { credited: number; outcome: string | null; ts: number }>();
  for (const e of tape) {
    if (String(e?.kind ?? "").toUpperCase() !== "SETTLE") continue;
    const wid = String(e?.window_id ?? "");
    if (!wid) continue;
    const credited = Number(e?.meta?.credited_usd);
    const cur = settleByWindow.get(wid);
    if (!cur || Number(e.ts) >= cur.ts) {
      settleByWindow.set(wid, {
        credited: Number.isFinite(credited) ? credited : 0,
        outcome: e?.meta?.outcome != null ? String(e.meta.outcome).toUpperCase() : null,
        ts: Number(e.ts) || 0,
      });
    }
  }
  const byWindow = new Map<string, PaperFill[]>();
  for (const f of fills) {
    const wid = String(f?.window_id ?? "");
    if (!wid) continue;
    const g = byWindow.get(wid);
    if (g) g.push(f);
    else byWindow.set(wid, [f]);
  }
  // Windows that settled with no legs in the fills window still deserve a
  // row (entry outside the fetch limit) — show as settled with no entry.
  for (const wid of settleByWindow.keys()) {
    if (!byWindow.has(wid)) byWindow.set(wid, []);
  }
  const out: PaperTrade[] = [];
  for (const [wid, legs] of byWindow) {
    let buyShares = 0, buyCost = 0, sellShares = 0, sellProceeds = 0, fees = 0;
    let entryTs: number | null = null, lastSellTs: number | null = null, lastTs = 0;
    for (const f of legs) {
      const size = Number(f.size) || 0;
      const px = Number(f.price_cents) || 0;
      const fee = (Number(f.fee_usd) || 0) + (Number((f as any).gas_usd) || 0);
      const ts = Number(f.ts) || 0;
      if (ts > lastTs) lastTs = ts;
      if (String(f.side ?? "").toUpperCase() === "SELL") {
        sellShares += size;
        sellProceeds += (size * px) / 100;
        fees += fee;
        if (ts && (lastSellTs == null || ts > lastSellTs)) lastSellTs = ts;
      } else {
        buyShares += size;
        buyCost += (size * px) / 100;
        fees += fee;
        if (ts && (entryTs == null || ts < entryTs)) entryTs = ts;
      }
    }
    const st = settleByWindow.get(wid);
    const credited = st?.credited ?? 0;
    const proceeds = sellProceeds + credited;
    const profit = proceeds - buyCost - fees;
    const isOpen = openWindowIds.has(wid);
    // No registry fallback: /api/engine/windows rides the full-state
    // deep-copy (244k-fill ledger) and times out even at 60s — it also
    // busted the 2.5s page budget and blanked the table on cold loads.
    // Tape-500 carries ~12 SETTLEs; older windows honestly read UNKNOWN.
    // A risk-cap TRIM can flatten the book before settlement: credited is
    // then $0 because nothing is left to redeem, NOT because the side lost.
    // Sells covering the entry mean CLOSED — otherwise the positive profit
    // column would contradict a LOST badge (seen live 2026-11-26).
    const exitedBeforeSettlement = buyShares > 0 && sellShares >= buyShares;
    const status: PaperTradeStatus = isOpen
      ? "OPEN"
      : st
        ? (credited > 0 ? "WON" : exitedBeforeSettlement ? "CLOSED" : "LOST")
        : exitedBeforeSettlement ? "CLOSED" : "UNKNOWN";
    const outcome = st?.outcome ?? null;
    const exitTs = st && lastSellTs
      ? Math.max(lastSellTs, st.ts || 0)
      : (lastSellTs ?? (st?.ts || null));
    out.push({
      window_id: wid,
      buyShares,
      buyCostUsd: buyCost,
      buyAvgCents: buyShares > 0 ? (buyCost * 100) / buyShares : null,
      entryTs,
      sellShares,
      sellProceedsUsd: sellProceeds,
      sellAvgCents: sellShares > 0 ? (sellProceeds * 100) / sellShares : null,
      settleCreditedUsd: credited,
      settleOutcome: outcome,
      exitTs,
      feesUsd: fees,
      proceedsUsd: proceeds,
      profitUsd: profit,
      status,
      lastTs: Math.max(lastTs, st?.ts || 0),
    });
  }
  out.sort((a, b) => b.lastTs - a.lastTs);
  return out;
}

// Split helper (exported for tests): paired history (entry + exit + P&L)
// vs still-open vs unknowable (settlement outside the tape window).
export function splitPaperTrades(trades: PaperTrade[]): {
  history: PaperTrade[];
  open: PaperTrade[];
  unknown: PaperTrade[];
} {
  return {
    history: trades.filter((t) => t.status === "WON" || t.status === "LOST" || t.status === "CLOSED"),
    open: trades.filter((t) => t.status === "OPEN"),
    unknown: trades.filter((t) => t.status === "UNKNOWN"),
  };
}

// ─── Paper visibility helpers ───────────────────────────────────────
// Window ids are slugs ending in -<epoch>; 15m windows live 900s, else 300s.
export function parseWindowEnd(windowId: string): number | null {
  const m = String(windowId ?? "").match(/-(\d+)\s*$/);
  if (!m) return null;
  const start = Number(m[1]);
  if (!Number.isFinite(start) || start <= 0) return null;
  const dur = String(windowId).includes("15m") ? 900 : 300;
  return start + dur;
}

// Stale open = still in positions long after expiry (settlement overdue,
// not a live holding). Threshold 24h past end keeps intraday holds clean.
export function isStaleOpen(windowId: string, nowSec: number = Date.now() / 1000): boolean {
  const end = parseWindowEnd(windowId);
  if (end == null || !Number.isFinite(nowSec)) return false;
  return nowSec - end > 86400;
}

export type PaperTotals = {
  historyCount: number;
  realizedProfitUsd: number;
  realizedWins: number;
  realizedLosses: number;
  openCount: number;
  openCostUsd: number;
  openUnrealizedUsd: number;
  openStaleCount: number;
  unknownCount: number;
  unknownCostUsd: number;
};

// Pure aggregation (exported for tests): what the three tables show, so the
// page footnote can reconcile shown-profit vs broker realized (fills-1000 +
// tape-500 truncation means shown ⊂ ledger). Positions are the authoritative
// open book — fills-1000 legs may truncate, so open count/cost come from
// positions, not from trade rows (a stale position with aged-out legs has a
// position but no trade row).
export function summarizePaperTrades(
  trades: PaperTrade[],
  positions: PolymarketPosition[],
  nowSec: number = Date.now() / 1000,
): PaperTotals {
  const { history, unknown } = splitPaperTrades(trades);
  const realizedProfitUsd = history.reduce((s, t) => s + (Number(t.profitUsd) || 0), 0);
  const realizedWins = history.filter((t) => t.status === "WON").length;
  const realizedLosses = history.filter((t) => t.status === "LOST").length;
  let openCostUsd = 0, openUnrealizedUsd = 0, openStaleCount = 0;
  for (const p of positions) {
    openCostUsd += Number(p.cost_basis_usd) || 0;
    const u = positionUnrealized(p);
    if (u != null) openUnrealizedUsd += u;
    if (isStaleOpen(p.window_id, nowSec)) openStaleCount += 1;
  }
  const unknownCostUsd = unknown.reduce((s, t) => s + (Number(t.buyCostUsd) || 0), 0);
  return {
    historyCount: history.length,
    realizedProfitUsd,
    realizedWins,
    realizedLosses,
    openCount: positions.length,
    openCostUsd,
    openUnrealizedUsd,
    openStaleCount,
    unknownCount: unknown.length,
    unknownCostUsd,
  };
}

// ─── Paper window P&L (7d / 30d) ──────────────────────────────────────
// Same basis as the overview rollup (lib/pnl.ts getPolymarketPnl): last
// equity point per UTC day, day-over-day delta, single-day jumps >50% of
// everything ever deposited read as deposit steps and are excluded. The
// fills-1000/tape-500 paper-trade rows above are a truncated subset, so
// they must never be summed into a 30d figure. Null when the equity series
// has <2 distinct days (no delta is computable — never show a fake $0), and
// null for a window the series does not span (e.g. 30d while retention has
// only preserved ~2 weeks of daily lasts — a partial sum mislabeled "30d").
export type PaperWindowPnl = { pnl7d: number | null; pnl30d: number | null };

export function paperWindowPnl(
  equity: { ts: number; equity: number }[],
  deposited: number,
  nowMs: number = Date.now(),
): PaperWindowPnl {
  const pts = (Array.isArray(equity) ? equity : [])
    .filter((p) => Number.isFinite(Number(p?.ts)) && Number(p.ts) > 0 && Number.isFinite(Number(p.equity)))
    .sort((a, b) => Number(a.ts) - Number(b.ts));
  const lastPerDay = new Map<string, number>();
  for (const p of pts) lastPerDay.set(new Date(Number(p.ts) * 1000).toISOString().slice(0, 10), Number(p.equity));
  if (lastPerDay.size < 2) return { pnl7d: null, pnl30d: null };
  const dep = Number(deposited) > 0 ? Number(deposited) : null;
  let pnl7d = 0, pnl30d = 0, prev: number | null = null;
  for (const date of [...lastPerDay.keys()].sort()) {
    const eq = lastPerDay.get(date)!;
    if (prev != null) {
      const delta = eq - prev;
      const t = new Date(date + "T12:00:00").getTime(); // noon anchor, as in pnl.ts buildSystem
      if (!(dep != null && Math.abs(delta) > dep * 0.5)) {
        if (t >= nowMs - 30 * 86400000) pnl30d += delta;
        if (t >= nowMs - 7 * 86400000) pnl7d += delta;
      }
    }
    prev = eq;
  }
  const spanSec = Number(pts[pts.length - 1].ts) - Number(pts[0].ts);
  return {
    pnl7d: spanSec >= 6 * 86400 ? pnl7d : null,
    pnl30d: spanSec >= 29 * 86400 ? pnl30d : null,
  };
}

export type PolymarketPaperTrades = {
  available: boolean;
  reason?: string;
  trades: PaperTrade[];
  /** Authoritative open book (shares/avg are exact; fills-1000 legs may truncate). */
  positions: PolymarketPosition[];
  fetchedAt: string;
};

const PAPER_TRADES_TTL_MS = Number(process.env.POLYMARKET_PAPER_TRADES_CACHE_TTL_MS || "30000");
let _paperTradesCache: PolymarketPaperTrades | null = null;
let _paperTradesCacheAt = 0;
let _paperTradesFlight: Promise<PolymarketPaperTrades> | null = null;

export async function getPolymarketPaperTrades(): Promise<PolymarketPaperTrades> {
  const now = Date.now();
  if (_paperTradesCache && now - _paperTradesCacheAt < PAPER_TRADES_TTL_MS) return _paperTradesCache;
  if (!_paperTradesFlight) {
    _paperTradesFlight = fetchPaperTrades()
      .then((s) => {
        _paperTradesCache = s;
        _paperTradesCacheAt = Date.now();
        return s;
      })
      .finally(() => {
        _paperTradesFlight = null;
      });
  }
  if (_paperTradesCache) return _paperTradesCache;
  // Generous budget: cold path is fills-1000 + tape-500 + positions in
  // parallel (~4-6s p95 through the public ingress). The page streams via
  // Suspense regardless — this only bounds the worst case. Same 8s shape
  // as the live-P&L cold path (tag d).
  const budget = Number(process.env.POLYMARKET_PAPER_TRADES_BUDGET_MS || "8000");
  return Promise.race([
    _paperTradesFlight,
    new Promise<never>((_, reject) =>
      setTimeout(() => reject(new Error("polymarket paper trades budget exceeded")), budget)),
  ]);
}

async function fetchPaperTrades(): Promise<PolymarketPaperTrades> {
  // Bounded + fast: fills newest-first (legs), tape capped 500 (SETTLE
  // credit), positions for the OPEN set. Deliberately NO /api/engine/windows:
  // it rides the full-state deep-copy (244k-fill ledger) and times out even
  // at 60s over public ingress — and as the slowest leg it busted the 2.5s
  // page budget and blanked the table on cold loads. Older windows without a
  // tape SETTLE honestly read UNKNOWN (see buildPaperTrades).
  const [fills, tape, positions] = await Promise.all([
    call<PaperFill[]>("/api/engine/fills?limit=1000").catch(() => [] as PaperFill[]),
    call<any[]>("/api/engine/tape?limit=500").catch(() => [] as any[]),
    call<PolymarketPosition[]>("/api/engine/positions").catch(() => [] as PolymarketPosition[]),
  ]);
  const tapeEvents: PaperTapeEvent[] = (Array.isArray(tape) ? tape : []).map((e: any) => ({
    id: typeof e?.id === "number" ? e.id : undefined,
    ts: Number(e?.ts) || 0,
    kind: e?.kind ?? null,
    window_id: e?.window_id ?? null,
    text: e?.text ?? null,
    meta: e?.meta && typeof e.meta === "object" ? e.meta : null,
  }));
  const openIds = new Set(
    (Array.isArray(positions) ? positions : []).map((p) => String(p?.window_id ?? "")).filter(Boolean),
  );
  return {
    available: true,
    trades: buildPaperTrades(Array.isArray(fills) ? fills : [], tapeEvents, openIds),
    positions: Array.isArray(positions) ? positions : [],
    fetchedAt: new Date().toISOString(),
  };
}

export type PolymarketSummary = {
  running: boolean;
  uptime_s: number | null;
  windows: number;
  activeWindows: number;
  spots: Record<string, { price: number | null; ts: number }>;
  broker: PolymarketBroker;
  grossExposureUsd: number;
  drawdownIndex: number;
  residualPct: number;
  wins: number;
  losses: number;
  latencyMs: { median_ms: number; p95_ms: number } | null;
  positions: PolymarketPosition[];
  equity: { ts: number; equity: number }[];
  /** Last point per UTC day, trailing 32d (engine ?daily=1) — the only series
   *  spanning 7d/30d; the raw curve's newest-20k cap covers <1d at the
   *  append rate. Pre-daily engines ignore the param and return the raw
   *  curve here, which paperWindowPnl reads as <2 distinct days → null. */
  equityDaily: { ts: number; equity: number }[];
  marketsTracked: number | null;
  fetchedAt: string;
};

export type PolymarketAdvisorStatus = {
  configured_mode: string;
  effective_mode: "off" | "shadow" | "apply";
  live_guard: boolean;
  max_age_s: number;
  max_delta_cents: number;
  min_confidence: number;
  counters: Record<string, number>;
  latest: null | {
    schema_version: string;
    run_id: string;
    horizon: string;
    as_of: string;
    generated_at: string;
    expires_at: string;
    seed_sha256: string;
    simulation_id: string;
    rounds: number;
    actions: number;
    forecasts: Record<"BTC" | "ETH", { p_up: number; confidence: number }>;
    state: string;
    age_s: number;
    expires_in_s: number;
  };
  load_error: string | null;
};

const ADVISOR_TTL_MS = Number(process.env.POLYMARKET_ADVISOR_CACHE_TTL_MS || "30000");
let _advisorCache: PolymarketAdvisorStatus | null = null;
let _advisorCacheAt = 0;
let _advisorFlight: Promise<PolymarketAdvisorStatus> | null = null;

export async function getPolymarketAdvisorStatus(): Promise<PolymarketAdvisorStatus> {
  const now = Date.now();
  if (_advisorCache && now - _advisorCacheAt < ADVISOR_TTL_MS) return _advisorCache;
  if (!_advisorFlight) {
    _advisorFlight = call<PolymarketAdvisorStatus>("/api/engine/advisor/status")
      .then((status) => {
        _advisorCache = status;
        _advisorCacheAt = Date.now();
        return status;
      })
      .finally(() => { _advisorFlight = null; });
  }
  if (_advisorCache) return _advisorCache;
  return Promise.race([
    _advisorFlight,
    new Promise<never>((_, reject) =>
      setTimeout(() => reject(new Error("polymarket advisor page budget exceeded")), PAGE_BUDGET_MS)),
  ]);
}

async function call<T>(path: string): Promise<T> {
  const errs: string[] = [];
  for (const base of [PRIMARY, FALLBACK]) {
    try {
      const res = await fetch(`${base}${path}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
        signal: AbortSignal.timeout(TIMEOUT_MS),
      });
      if (!res.ok) throw new Error(`polymarket ${res.status} ${path}`);
      return (await res.json()) as T;
    } catch (e: any) {
      const msg = e?.name === "TimeoutError" ? `timeout after ${TIMEOUT_MS}ms` : (e?.message ?? String(e));
      errs.push(`${base}: ${msg}`);
    }
  }
  throw new Error(`polymarket unreachable ${path}: ${errs.join("; ")}`);
}

export async function getPolymarketSummary(): Promise<PolymarketSummary> {
  const now = Date.now();
  if (_cache && now - _cacheAt < SUMMARY_TTL_MS) return _cache;
  if (!_flight) {
    _flight = fetchSummary()
      .then((s) => {
        _cache = s;
        _cacheAt = Date.now();
        return s;
      })
      .finally(() => {
        _flight = null;
      });
  }
  // Stale-while-revalidate: probes + badge polls must never fan out to the
  // engine on every call (5 heavy endpoints incl. full state + 20k equity —
  // that load kill-looped the engine pod in 2026-09).
  if (_cache) return _cache;
  // Cold: bound the wait so page renders stay fast even when the engine is
  // slow or down; the flight continues and warms the cache behind us.
  return Promise.race([
    _flight,
    new Promise<never>((_, reject) =>
      setTimeout(() => reject(new Error("polymarket page budget exceeded")), PAGE_BUDGET_MS)),
  ]);
}

async function fetchSummary(): Promise<PolymarketSummary> {
  // /api/engine/summary is the light oversight snapshot (scalars + counts).
  // Never poll /api/engine/state here: it deep-copies the unbounded window
  // history + fills ledger and exceeds timeouts on long-lived processes.
  const [summary, positions, equity, equityDaily, status] = await Promise.all([
    call<any>("/api/engine/summary"),
    call<PolymarketPosition[]>("/api/engine/positions").catch(() => []),
    call<{ ts: number; equity: number }[]>("/api/engine/equity?limit=20000").catch(() => []),
    call<{ ts: number; equity: number }[]>("/api/engine/equity?daily=1&days=32").catch(() => []),
    call<any>("/api/status").catch(() => null),
  ]);
  const broker = summary?.broker ?? {};
  const risk = summary?.risk ?? {};
  const num = (v: any, d = 0) => (Number.isFinite(Number(v)) ? Number(v) : d);
  return {
    running: summary?.running ?? false,
    uptime_s: summary?.uptime_s ?? null,
    windows: summary?.windows ?? 0,
    activeWindows: summary?.active_windows ?? 0,
    spots: summary?.spots ?? {},
    broker: {
      deposited: num(broker.deposited),
      cash: num(broker.cash),
      realized_pnl: num(broker.realized_pnl),
      unrealized_pnl: num(broker.unrealized_pnl),
      equity: num(broker.equity),
    },
    grossExposureUsd: num(risk.gross_exposure_usd),
    drawdownIndex: num(risk.drawdown_index),
    residualPct: num(risk.residual_pct),
    wins: Math.round(num(risk.wins)),
    losses: Math.round(num(risk.losses)),
    latencyMs: summary?.latency ?? null,
    positions: Array.isArray(positions) ? positions : [],
    equity: Array.isArray(equity) ? equity : [],
    equityDaily: Array.isArray(equityDaily) ? equityDaily : [],
    marketsTracked: status?.total_markets_in_db ?? null,
    fetchedAt: new Date().toISOString(),
  };
}
