// Unified health model. Computes per-source status with explicit staleness thresholds.
// Used by the overview page + /api/health (polled by the nav health badge).

import { cachedMT4Health } from "./cache";
import { cachedHSISummary } from "./cache";
import { cachedStocksSummary } from "./cache";
import { cachedFundOverview, cachedNewsLatest } from "./cache";
import { cachedSocialSummary } from "./cache";
import { cachedPolymarketSummary, cachedPolymarketLiveSummary } from "./cache";
import { isMongoConfigured } from "./mongo";
import { isMT4MarketClosed } from "./mt4";

export type HealthStatus = "ok" | "warn" | "down" | "stale" | "pending";

export type SourceHealth = {
  id: string;
  label: string;
  href: string;
  status: HealthStatus;
  reason?: string;
  ageHours?: number;
  detail?: Record<string, string | number>;
};

export type HealthReport = {
  overall: HealthStatus;
  sources: SourceHealth[];
  generatedAt: string;
  fetchMs: number;
  cached?: boolean;
  stale?: boolean;
};

// ─── TTL cache for probe traffic ─────────────────────────────────────────
// Readiness/liveness probes hit /api/health every 10–30s, each re-running the
// full 5-upstream model. A short module-level TTL coalesces probes + the overview
// render without introducing meaningful staleness for human viewers.
const HEALTH_TTL_MS = Number(process.env.HEALTH_CACHE_TTL_MS || "8000");
// Probes must never wait on upstream fetchers: kubelet kills the container when
// /api/health exceeds the liveness timeout, and a cold restart recomputes from
// scratch — the slow-upstream → killed → slower loop behind the 2026-08-21 503s.
const HEALTH_DEADLINE_MS = Number(process.env.HEALTH_DEADLINE_MS || "4000");
let _healthCache: HealthReport | null = null;
let _healthCacheAt = 0;
let _computing: Promise<HealthReport> | null = null;

const SEVITY_RANK: Record<HealthStatus, number> = { ok: 0, pending: 1, stale: 2, warn: 3, down: 4 };
function worst(a: HealthStatus, b: HealthStatus): HealthStatus {
  return SEVITY_RANK[a] >= SEVITY_RANK[b] ? a : b;
}
function ageHours(iso: string | number | null | undefined): number | undefined {
  if (!iso) return undefined;
  const t = typeof iso === "number" ? iso : new Date(iso).getTime();
  if (!isFinite(t)) return undefined;
  return Math.max(0, (Date.now() - t) / 3_600_000);
}

function haltedLive(reason: string | null | undefined): boolean {
  return !!reason && reason !== "halt unreadable";
}

// Social collector (pull_social.py) runs US hours only (Mon–Fri ~08–22 ET);
// overnight an 8–15h-old snapshot is expected, not a warn.
function inSocialWindow(now = new Date()): boolean {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York", weekday: "short", hour: "numeric", hour12: false,
  }).formatToParts(now);
  const wd = parts.find((p) => p.type === "weekday")?.value ?? "";
  const hr = Number(parts.find((p) => p.type === "hour")?.value ?? 0);
  return ["Mon", "Tue", "Wed", "Thu", "Fri"].includes(wd) && hr >= 8 && hr < 22;
}

export async function getHealth(): Promise<HealthReport> {
  const now = Date.now();
  if (_healthCache && now - _healthCacheAt < HEALTH_TTL_MS) {
    return { ..._healthCache, cached: true };
  }
  // Single-flight: concurrent callers share one computation. Without this,
  // k8s fires readiness + liveness together and each probe would start its
  // own full upstream sweep, multiplying load exactly when upstreams are slow.
  if (!_computing) {
    _computing = computeHealth()
      .then((report) => {
        _healthCache = report;
        _healthCacheAt = Date.now();
        return report;
      })
      .finally(() => {
        _computing = null;
      });
  }
  const flight = _computing;
  // Stale-while-revalidate: once any report exists, never make a caller wait on
  // a cold upstream sweep — serve the last report and let the in-flight refresh
  // land in the cache. This is what keeps probes from timing out and keeps the
  // deadline's synthetic "down" (below) from surfacing to /api/quality and the
  // AI prechecks during ordinary slowness. The deadline still covers the first
  // call after a cold start, when there is no report to serve.
  if (_healthCache) {
    return { ..._healthCache, cached: true, stale: true };
  }
  // Deadline: answer within the liveness budget no matter what. A timed-out
  // source reports "down" with a deadline reason; kubelet sees a fast 200
  // instead of killing the pod (the slow → killed → colder restart loop of
  // 2026-08-21). The losing flight's result still lands in the cache for the
  // next caller.
  const deadline = new Promise<HealthReport>((resolve) => {
    setTimeout(() => {
      resolve({
        overall: "down",
        sources: [
          {
            id: "health",
            label: "Health",
            href: "/",
            status: "down",
            reason: `compute deadline (${HEALTH_DEADLINE_MS}ms) exceeded — sources still loading`,
          },
        ],
        generatedAt: new Date().toISOString(),
        fetchMs: HEALTH_DEADLINE_MS,
      });
    }, HEALTH_DEADLINE_MS);
  });
  const report = await Promise.race([flight!, deadline]);
  return report;
}

async function computeHealth(): Promise<HealthReport> {
  const t0 = Date.now();
  const isWeekday = [1, 2, 3, 4, 5].includes(new Date().getDay());

  const [mt4, hsi, stocks, fm, news, social, poly] = await Promise.allSettled([
    cachedMT4Health(),
    cachedHSISummary(),
    cachedStocksSummary(),
    isMongoConfigured() ? cachedFundOverview().catch(() => null) : Promise.resolve(null),
    isMongoConfigured() ? cachedNewsLatest().catch(() => null) : Promise.resolve(null),
    isMongoConfigured() ? cachedSocialSummary().catch(() => null) : Promise.resolve(null),
    cachedPolymarketSummary().catch(() => null),
  ]);

  const sources: SourceHealth[] = [];

  // ── MT4 ──
  if (mt4.status === "fulfilled") {
    const v = mt4.value;
    const bars = v.runtime.bars;
    const stale = bars?.stale_symbols ?? [];
    // Only observed agents count: unobserved entries are legacy EA names
    // (collector/executor) superseded by SignalTrader v3.02 and never report.
    const agents = Object.values(v.runtime.agents ?? {}).filter((a) => a.observed);
    const unhealthyAgent = agents.find((a) => !a.healthy || a.level === "ERROR");
    const errorAgents = agents.filter((a) => a.level === "ERROR");
    const marketClosed = isMT4MarketClosed(bars);
    const noAgentsReporting = agents.length === 0 && stale.length > 0 && !marketClosed;
    sources.push({
      id: "mt4",
      label: "MT4 Signals",
      href: "/mt4-signals",
      status: errorAgents.length > 0 || unhealthyAgent || noAgentsReporting ? "down" : marketClosed || stale.length === 0 ? "ok" : "warn",
      reason: errorAgents.length > 0 ? `${errorAgents.length} agent(s) in ERROR`
        : noAgentsReporting ? "no EA agents reporting"
        : unhealthyAgent ? "unhealthy agent"
        : marketClosed ? `market closed (${stale.length} symbols idle)`
        : stale.length > 0 ? `${stale.length} stale symbol(s)`
        : undefined,
      detail: {
        strategies: v.strategies.symbols.length,
        signals_active: v.store.signals_active,
        stale_symbols: stale.length,
      },
    });
  } else {
    sources.push({ id: "mt4", label: "MT4 Signals", href: "/mt4-signals", status: "down", reason: String((mt4 as any).reason?.message ?? "unreachable") });
  }

  // ── HSI ──
  if (hsi.status === "fulfilled") {
    const v = hsi.value;
    const age = ageHours(v.latestTradeDate ? new Date(v.latestTradeDate + "T12:00:00").getTime() : null);
    sources.push({
      id: "hsi",
      label: "HSI Options",
      href: "/hsi-options",
      status: age == null ? "stale" : age > 48 ? "warn" : "ok",
      reason: age == null ? "no trade files" : age > 48 ? `last run ${Math.round(age)}h ago` : undefined,
      ageHours: age,
      detail: { trades_30d: v.totalTrades30d, open_positions: v.openPositions },
    });
  } else {
    sources.push({ id: "hsi", label: "HSI Options", href: "/hsi-options", status: "down", reason: String((hsi as any).reason?.message ?? "unreachable") });
  }

  // ── Stocks ──
  if (stocks.status === "fulfilled") {
    const v = stocks.value;
    const age = ageHours(v.asOf ? new Date(v.asOf + "T12:00:00").getTime() : null);
    sources.push({
      id: "stocks",
      label: "Stocks (US)",
      href: "/stocks",
      status: age == null ? "stale" : age > 72 ? "warn" : "ok",
      reason: age == null ? "no data" : age > 72 ? `data ${Math.round(age)}h old` : undefined,
      ageHours: age,
      detail: { tickers: v.totalTickers, top_score: v.topScore ?? "—" },
    });
  } else {
    sources.push({ id: "stocks", label: "Stocks (US)", href: "/stocks", status: "down", reason: String((stocks as any).reason?.message ?? "unreachable") });
  }

  // ── Fund Manager ──
  if (!isMongoConfigured()) {
    sources.push({ id: "fund-manager", label: "Fund Manager", href: "/fund-manager", status: "pending", reason: "MongoDB not configured" });
  } else if (fm.status === "fulfilled" && fm.value) {
    const v = fm.value;
    const age = ageHours(v.latestRiskTs);
    // Fail-closed: unreadable CB state ≠ "no breaker tripped".
    if (v.cbReadOk === false) {
      sources.push({ id: "fund-manager", label: "Fund Manager", href: "/fund-manager", status: "down", reason: "circuit breaker state unreadable", ageHours: age });
    } else {
    const cbKilled = String(v.circuitBreaker?.last_action ?? v.circuitBreaker?.state ?? "").toLowerCase();
    // Engine emits "halt" (risk/circuit_breakers.py); legacy docs use "halted".
    const cbDown = ["kill", "tripped", "halt", "halted", "manual_kill"].includes(cbKilled);
    sources.push({
      id: "fund-manager",
      label: "Fund Manager",
      href: "/fund-manager",
      status: cbDown ? "down" : isWeekday && (age == null || age > 26) ? "stale" : "ok",
      reason: cbDown ? `circuit breaker ${cbKilled}` : isWeekday && (age == null || age > 26) ? `risk snapshot ${age == null ? "missing" : Math.round(age) + "h old"}` : undefined,
      ageHours: age,
      detail: {
        equity: v.latestRisk?.equity != null ? Number(v.latestRisk.equity) : "—",
        positions: v.positions,
        orders: v.orders,
      },
    });
    }
  } else {
    sources.push({ id: "fund-manager", label: "Fund Manager", href: "/fund-manager", status: "down", reason: String((fm as any).reason?.message ?? "mongo unreachable") });
  }

  // ── News ──
  if (!isMongoConfigured()) {
    sources.push({ id: "news", label: "News", href: "/news", status: "pending", reason: "MongoDB not configured" });
  } else if (news.status === "fulfilled" && news.value) {
    const latest = news.value?.[0];
    const age = ageHours(latest?.published_at);
    sources.push({
      id: "news",
      label: "News",
      href: "/news",
      status: age != null && age > 48 ? "stale" : "ok",
      reason: age != null && age > 48 ? `latest article ${Math.round(age)}h old` : undefined,
      ageHours: age,
    });
  } else {
    sources.push({ id: "news", label: "News", href: "/news", status: "down", reason: String((news as any).reason?.message ?? "mongo unreachable") });
  }

  // ── Social ──
  if (!isMongoConfigured()) {
    sources.push({ id: "social", label: "Social Sentiment", href: "/social", status: "pending", reason: "MongoDB not configured" });
  } else if (social.status === "fulfilled" && social.value) {
    const v = social.value;
    const age = ageHours(v.asOf);
    const spikeCount = (v.tickers ?? []).filter((t) => t.spike).length;
    const collectorDue = age != null && age > 36 ? true : inSocialWindow() && age != null && age > 2;
    sources.push({
      id: "social",
      label: "Social Sentiment",
      href: "/social",
      status: age == null ? "stale" : collectorDue ? "warn" : "ok",
      reason: age == null ? "no snapshot — run scripts/pull-social.py" : collectorDue ? `snapshot ${Math.round(age)}h old` : undefined,
      ageHours: age,
      detail: { tickers: (v.tickers ?? []).length, spikes: spikeCount },
    });
  } else {
    sources.push({ id: "social", label: "Social Sentiment", href: "/social", status: "down", reason: String((social as any).reason?.message ?? "mongo unreachable") });
  }

  // ── Polymarket (paper engine + live pilot, ~/prediction-market) ──
  if (poly.status === "fulfilled" && poly.value) {
    const v = poly.value;
    let live: Awaited<ReturnType<typeof cachedPolymarketLiveSummary>> | null = null;
    try {
      live = await cachedPolymarketLiveSummary();
    } catch {
      live = null;
    }
    const haltReason = live?.status?.halt?.reason;
    sources.push({
      id: "polymarket",
      label: "Polymarket",
      href: "/polymarket",
      status: !v.running ? "down" : haltedLive(haltReason) ? "warn" : v.activeWindows === 0 ? "stale" : "ok",
      reason: !v.running ? "engine not running" : haltedLive(haltReason) ? `live halted: ${haltReason}` : v.activeWindows === 0 ? "no active windows" : undefined,
      detail: {
        equity: v.broker.equity,
        open_positions: v.positions.length,
        active_windows: v.activeWindows,
        ...(live ? { live_fills: live.status?.total_fills ?? live.fills.length, live_notional_today: live.status?.live_notional_today_usd ?? 0 } : {}),
      },
    });
  } else {
    sources.push({ id: "polymarket", label: "Polymarket", href: "/polymarket", status: "down", reason: String((poly as any).reason?.message ?? "unreachable") });
  }

  const overall = sources.reduce<HealthStatus>((acc, s) => worst(acc, s.status), "ok");
  return { overall, sources, generatedAt: new Date().toISOString(), fetchMs: Date.now() - t0 };
}
