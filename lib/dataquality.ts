// Data-quality layer. Composes on top of the health report (freshness/reachability)
// and adds schema-validity + plausibility checks that the health model doesn't cover.
// Catches the "silent corruption" class: data that looks present but is malformed,
// zeroed-out, or out-of-range. See memory/INDEX.md §Accuracy fixes for the failure
// modes this generalizes (stale-files-as-open, arbitrary-row quotes, masked staleness).

import {
  cachedMT4Health,
  cachedMT4Positions,
  cachedHSISummary,
  cachedStocksSummary,
  cachedFundOverview,
  cachedNewsLatest,
  cachedPolymarketSummary,
  cachedPolymarketLiveSummary,
} from "./cache";
import { getHealth, type HealthStatus } from "./health";
import { isMongoConfigured } from "./mongo";
import { isMT4MarketClosed } from "./mt4";

export type QualityLevel = "trusted" | "stale" | "degraded" | "down";

export type CheckResult = { name: string; pass: boolean; detail?: string };

export type SourceQuality = {
  id: string;
  label: string;
  level: QualityLevel;
  ageHours?: number;
  checks: CheckResult[];
  /** combined reason for non-trusted levels */
  reason?: string;
};

export type QualityReport = {
  overall: QualityLevel;
  sources: SourceQuality[];
  generatedAt: string;
  fetchMs: number;
};

// ─── helpers ─────────────────────────────────────────────────────────────

const RANK: Record<QualityLevel, number> = { trusted: 0, stale: 1, degraded: 2, down: 3 };
function worst(a: QualityLevel, b: QualityLevel): QualityLevel {
  return RANK[a] >= RANK[b] ? a : b;
}

/** Map a health status into the quality domain. */
function fromHealth(s: HealthStatus): QualityLevel {
  switch (s) {
    case "ok": return "trusted";
    case "stale": return "stale";
    case "warn": return "degraded";
    case "pending": return "degraded";
    case "down": return "down";
  }
}

function roll(checks: CheckResult[]): { level: QualityLevel; reason?: string } {
  // A failing check degrades at most to "degraded" (schema/plausibility issues are
  // serious but the source is still reachable). Reachability/freshness come from health.
  const fails = checks.filter((c) => !c.pass);
  if (fails.length === 0) return { level: "trusted" };
  return {
    level: "degraded",
    reason: fails.map((f) => `${f.name}${f.detail ? ` (${f.detail})` : ""}`).join("; "),
  };
}

// ─── per-source validators ───────────────────────────────────────────────
// Each returns a list of named, independent checks. Keeping them granular lets
// the dashboard show *which* invariant broke, not just that something is wrong.

async function mt4Checks(): Promise<CheckResult[]> {
  const checks: CheckResult[] = [];
  let h: Awaited<ReturnType<typeof cachedMT4Health>>;
  try {
    h = await cachedMT4Health();
  } catch (e: any) {
    checks.push({ name: "reachable", pass: false, detail: e?.message ?? "unreachable" });
    return checks;
  }
  checks.push({ name: "reachable", pass: true });

  const store = h.store ?? ({} as any);
  checks.push({
    name: "store fields present",
    pass: Number.isFinite(store.signals_total) && Number.isFinite(store.bars_total),
    detail: !(Number.isFinite(store.signals_total)) ? "signals_total missing" : undefined,
  });

  const agents = Object.values(h.runtime?.agents ?? {});
  checks.push({
    name: "agents observed",
    pass: agents.length > 0,
    detail: agents.length === 0 ? "no EA agents reporting" : undefined,
  });

  const bars = h.runtime?.bars;
  const fresh = bars?.fresh_symbols ?? [];
  const stale = bars?.stale_symbols ?? [];
  const marketClosed = isMT4MarketClosed(bars);
  const staleOnly = stale;
  checks.push({
    name: "bar feed fresh",
    pass: marketClosed || staleOnly.length === 0,
    detail: marketClosed
      ? `market closed — ${staleOnly.length} idle`
      : staleOnly.length > 0 ? `${staleOnly.length} stale: ${staleOnly.join(",")}` : `${fresh.length} fresh`,
  });

  // Plausibility: signals_active should be a non-negative finite number.
  checks.push({
    name: "signals_active plausible",
    pass: Number.isFinite(store.signals_active) && store.signals_active >= 0,
  });

  return checks;
}

async function hsiChecks(): Promise<CheckResult[]> {
  const checks: CheckResult[] = [];
  let s: Awaited<ReturnType<typeof cachedHSISummary>>;
  try {
    s = await cachedHSISummary();
  } catch (e: any) {
    checks.push({ name: "reachable", pass: false, detail: e?.message ?? "unreachable" });
    return checks;
  }
  checks.push({ name: "reachable", pass: true });

  checks.push({
    // The real "broken fill pipe" signal: a CALL/PUT decision fired unblocked
    // but produced no fill. A no-edge stretch (0 fired signals, 0 fills) is
    // correct behavior, not degradation — so don't flag it.
    name: "fired signals filled",
    pass: s.totalTrades30d > 0 || s.firedSignals30d === 0,
    detail: s.totalTrades30d === 0 && s.firedSignals30d > 0
      ? `${s.firedSignals30d} fired signal(s), 0 fills`
      : undefined,
  });

  // Plausibility: open positions should not be negative.
  checks.push({
    name: "open positions plausible",
    pass: Number.isFinite(s.openPositions) && s.openPositions >= 0,
  });

  // netPnl7d being exactly null (vs a number) is fine; NaN would be corruption.
  checks.push({
    name: "netPnl7d finite-or-null",
    pass: s.netPnl7d == null || Number.isFinite(s.netPnl7d),
    detail: s.netPnl7d != null && !Number.isFinite(s.netPnl7d) ? "NaN/Infinity" : undefined,
  });

  return checks;
}

async function stocksChecks(): Promise<CheckResult[]> {
  const checks: CheckResult[] = [];
  let s: Awaited<ReturnType<typeof cachedStocksSummary>>;
  try {
    s = await cachedStocksSummary();
  } catch (e: any) {
    checks.push({ name: "reachable", pass: false, detail: e?.message ?? "unreachable" });
    return checks;
  }
  checks.push({ name: "reachable", pass: true });

  checks.push({
    name: "tickers > 0",
    pass: s.totalTickers > 0,
    detail: s.totalTickers === 0 ? "empty dataset" : undefined,
  });

  checks.push({
    name: "topScore in band [0,100]",
    pass: s.topScore == null || (s.topScore >= 0 && s.topScore <= 100),
    detail: s.topScore != null && (s.topScore < 0 || s.topScore > 100) ? `score=${s.topScore}` : undefined,
  });

  // asOf must not be the sentinel "—" when tickers exist (that would mask staleness).
  checks.push({
    name: "asOf not sentinel",
    pass: !(s.totalTickers > 0 && s.asOf === "—"),
    detail: s.asOf === "—" && s.totalTickers > 0 ? "tickers present but no timestamp" : undefined,
  });

  return checks;
}

async function fundChecks(): Promise<CheckResult[]> {
  const checks: CheckResult[] = [];
  if (!isMongoConfigured()) {
    checks.push({ name: "mongo configured", pass: false, detail: "MONGO_URI unset" });
    return checks;
  }
  let v: Awaited<ReturnType<typeof cachedFundOverview>> | null;
  try {
    v = await cachedFundOverview();
  } catch (e: any) {
    checks.push({ name: "reachable", pass: false, detail: e?.message ?? "unreachable" });
    return checks;
  }
  if (!v) {
    checks.push({ name: "data present", pass: false, detail: "overview null" });
    return checks;
  }
  checks.push({ name: "reachable", pass: true });

  const eq = v.latestRisk?.equity != null ? Number(v.latestRisk.equity) : NaN;
  checks.push({
    name: "equity positive",
    pass: Number.isFinite(eq) && eq > 0,
    detail: !Number.isFinite(eq) ? "equity missing/non-numeric" : eq <= 0 ? `equity=${eq}` : undefined,
  });

  checks.push({
    name: "positions count plausible",
    pass: Number.isFinite(v.positions) && v.positions >= 0,
  });

  return checks;
}

async function newsChecks(): Promise<CheckResult[]> {
  const checks: CheckResult[] = [];
  if (!isMongoConfigured()) {
    checks.push({ name: "mongo configured", pass: false, detail: "MONGO_URI unset" });
    return checks;
  }
  let latest: any[] | null;
  try {
    latest = await cachedNewsLatest();
  } catch (e: any) {
    checks.push({ name: "reachable", pass: false, detail: e?.message ?? "unreachable" });
    return checks;
  }
  checks.push({ name: "reachable", pass: true });

  const head = latest?.[0];
  checks.push({
    name: "latest has title",
    pass: !!head && typeof head.title === "string" && head.title.length > 0,
    detail: !head ? "no articles" : undefined,
  });

  if (head?.published_at) {
    const t = new Date(head.published_at).getTime();
    checks.push({
      name: "published_at parseable",
      pass: Number.isFinite(t),
      detail: Number.isFinite(t) ? undefined : `bad date: ${head.published_at}`,
    });
  }

  return checks;
}

// ─── public API ──────────────────────────────────────────────────────────

async function polymarketChecks(): Promise<CheckResult[]> {
  const checks: CheckResult[] = [];
  let s: Awaited<ReturnType<typeof cachedPolymarketSummary>>;
  try {
    s = await cachedPolymarketSummary();
  } catch (e: any) {
    checks.push({ name: "reachable", pass: false, detail: e?.message ?? "unreachable" });
    return checks;
  }
  checks.push({ name: "reachable", pass: true });

  checks.push({
    name: "engine running",
    pass: s.running,
    detail: s.running ? undefined : "engine not running",
  });

  checks.push({
    name: "equity finite",
    pass: Number.isFinite(s.broker.equity) && s.broker.equity >= 0,
    detail: Number.isFinite(s.broker.equity) ? undefined : "equity missing/non-numeric",
  });

  checks.push({
    name: "exposure within cap",
    pass: s.broker.deposited <= 0 || s.grossExposureUsd <= s.broker.deposited * 10,
    detail: `gross $${s.grossExposureUsd.toFixed(0)} vs deposit $${s.broker.deposited.toFixed(0)}`,
  });

  // Live pilot (real money): halt must be clear; endpoints missing means the
  // engine predates the live surface and needs a redeploy for live stats.
  try {
    const live = await cachedPolymarketLiveSummary();
    const halt = live.status?.halt;
    checks.push({
      name: "live halt clear",
      pass: !halt,
      detail: !halt ? undefined : `halted: ${halt.reason.slice(0, 120)}`,
    });
  } catch (e: any) {
    checks.push({
      name: "live surface reachable",
      pass: false,
      detail: "engine predates live endpoints — redeploy engine image for live stats",
    });
  }

  return checks;
}

// ─── offline ledger validator (future CI) ────────────────────────────────
// Pure, no behavior change to existing checks. Validates prospective ledger
// rows against stake/price caps: stake > maxStake, entryPrice outside
// [minPrice, maxPrice], estProb outside the open interval (0,1).

export type LedgerCaps = { maxStake: number; minPrice: number; maxPrice: number };

export function validateLedgerRows(
  rows: { stake: any; entryPrice: any; estProb: any }[],
  caps: LedgerCaps,
): string[] {
  const errors: string[] = [];
  if (!Array.isArray(rows)) return ["rows is not an array"];
  rows.forEach((r, i) => {
    const stake = Number(r?.stake);
    const price = Number(r?.entryPrice);
    const prob = Number(r?.estProb);
    if (!Number.isFinite(stake)) {
      errors.push(`row ${i}: stake non-numeric`);
    } else if (stake > caps.maxStake) {
      errors.push(`row ${i}: stake ${stake} > max ${caps.maxStake}`);
    }
    if (!Number.isFinite(price)) {
      errors.push(`row ${i}: entryPrice non-numeric`);
    } else if (price < caps.minPrice || price > caps.maxPrice) {
      errors.push(`row ${i}: entryPrice ${price} outside [${caps.minPrice},${caps.maxPrice}]`);
    }
    if (!Number.isFinite(prob) || prob <= 0 || prob >= 1) {
      errors.push(`row ${i}: estProb ${String((r as any)?.estProb)} outside (0,1)`);
    }
  });
  return errors;
}

export async function getQuality(): Promise<QualityReport> {
  const t0 = Date.now();

  // Health report carries freshness/reachability verdicts (cached, no extra cost).
  const health = await getHealth();
  const healthById = new Map(health.sources.map((s) => [s.id, s]));

  const [mt4, hsi, stocks, fund, news, poly] = await Promise.allSettled([
    mt4Checks(),
    hsiChecks(),
    stocksChecks(),
    fundChecks(),
    newsChecks(),
    polymarketChecks(),
  ]);

  const pick = <T>(p: PromiseSettledResult<T[]>, fallback: T[]): T[] =>
    p.status === "fulfilled" ? p.value : [{ name: "validator", pass: false, detail: String((p as any).reason?.message ?? "threw") } as T];

  const defs: { id: string; label: string; checks: CheckResult[] }[] = [
    { id: "mt4", label: "MT4 Signals", checks: pick(mt4, []) },
    { id: "hsi", label: "HSI Options", checks: pick(hsi, []) },
    { id: "stocks", label: "Stocks (US)", checks: pick(stocks, []) },
    { id: "fund-manager", label: "Fund Manager", checks: pick(fund, []) },
    { id: "news", label: "News", checks: pick(news, []) },
    { id: "polymarket", label: "Polymarket", checks: pick(poly, []) },
  ];

  const sources: SourceQuality[] = defs.map(({ id, label, checks }) => {
    const hs = healthById.get(id);
    const base = hs ? fromHealth(hs.status) : "down";
    // Health verdict surfaced as a NAMED check — otherwise a health-side
    // "down" (e.g. the liveness compute-deadline fallback) yields a source
    // that reads down with every check passing and nothing named (the
    // "no failing check named" precheck complaint of 2026-09).
    const healthChecks: CheckResult[] =
      hs && hs.status !== "ok"
        ? [{ name: "source status", pass: false, detail: `${hs.status}${hs.reason ? `: ${hs.reason}` : ""}` }]
        : [];
    const allChecks = [...checks, ...healthChecks];
    const { level: checkLevel, reason: checkReason } = roll(allChecks);
    // Freshness/reachability dominates: if health says "down", the whole source is down.
    const level = base === "down" ? "down" : base === "trusted" ? checkLevel : worst(base, checkLevel);
    const reason = hs?.reason && checkReason ? `${hs.reason}; ${checkReason}` : hs?.reason ?? checkReason;
    return { id, label, level, ageHours: hs?.ageHours, checks: allChecks, reason };
  });

  const overall = sources.reduce<QualityLevel>((acc, s) => worst(acc, s.level), "trusted");
  return { overall, sources, generatedAt: new Date().toISOString(), fetchMs: Date.now() - t0 };
}
