// Action-items engine. Rule-based detectors that surface what needs attention.
// Shared by the overview "Attention Required" panel and the alerts evaluator.

import { cachedMT4Health, cachedMT4Signals, cachedMT4Positions, cachedHSISummary, cachedFundOverview, cachedQuality, cachedExposure, cachedSocialTradeState, cachedSameDayRoundTrips, cachedFmMirofishStatus, cachedFmMirofishRuns } from "./cache";
import { isMongoConfigured } from "./mongo";
import { isMT4MarketClosed } from "./mt4";
import type { HealthReport } from "./health";

export type Severity = "critical" | "warning" | "info";

export type ActionItem = {
  id: string;
  severity: Severity;
  system: string;
  category: string;
  title: string;
  detail: string;
  href: string;
};

// ─── Detector constants ──────────────────────────────────────────────────

/**
 * Maximum age in hours for an unacknowledged ACTIVE signal before the
 * stuck-pending detector considers it genuinely stuck. Self-documenting
 * named constant (not inline literal) so the threshold is retuneable.
 */
export const STUCK_PENDING_HOURS = 24;

/** Look-back window in days for the execution-gap detector. */
const EXEC_GAP_WINDOW_DAYS = 7;

/** Live MT4 strategy symbols expected to produce signals (mirrors signal-api INSTRUMENTS). */
const MT4_LIVE_SYMBOLS = ["XAUUSD", "BTCUSD", "USDINDEX", "WTI", "SPX500"];

/** Days without a signal before a symbol counts as starved (warning) / critical. */
const STARVATION_WARN_DAYS = 7;
const STARVATION_CRIT_DAYS = 21;

/** Days without a valid FM MiroFish forecast before the stall detector fires (warning). */
const MIROFISH_STALE_DAYS = 7;

/** SPX500 tick size / contract-implied tick value ($0.10 per 0.01 tick per
 * lot — fill-verified 2026-09-06, matches live /api/v1/symbol-spec). Used to
 * derive per-trade designed risk without an extra upstream fetch. */
export const SPX_TICK_SIZE = 0.01;
export const SPX_TICK_VALUE = 0.1;
/** Net-R trip over rolling 20: original -$30 ÷ ~$8/R ≈ -3.75R, rounded. */
export const SPX_NET_R_TRIP = -4;
/** Single-trade stop overrun: realized worse than 1.5× designed risk. */
export const SPX_OVERRUN_R = 1.5;
/** Minimum signal-joined trades before the R gate is trusted (else dollar fallback). */
export const SPX_MIN_R_COVERAGE = 15;

/**
 * Designed dollar risk of a closed SPX500 position: |SL distance| in ticks ×
 * $0.10 × lots, from the trade's own signal (preferred) or the position's
 * open_price/SL pair. Null when unknowable (pre-v2.09 open_price=0 rows with
 * no joinable signal) — callers must handle null, never default to zero.
 */
export function spxDesignedRisk(p: any, sigById: Map<string, any>): number | null {
  const lots = Number(p?.lots);
  if (!(lots > 0)) return null;
  const sig = sigById.get(p?.signal_id);
  let dist = Math.abs(Number(sig?.entry_price) - Number(sig?.stop_loss));
  if (!(dist > 0)) dist = Math.abs(Number(p?.open_price) - Number(p?.stop_loss));
  if (!(dist > 0)) return null;
  return (dist / SPX_TICK_SIZE) * SPX_TICK_VALUE * lots;
}

/**
 * Decline notes that indicate the EA deliberately chose not to execute
 * (e.g. same-direction skip). The stuck-pending detector suppresses
 * alarm on signals carrying any of these notes in acknowledged_by.
 */
const DECLINE_NOTES = ["same-direction skip", "one_trade_at_a_time", "deliberate decline", "same-direction-skip"];

export async function getActionItems(health?: HealthReport): Promise<ActionItem[]> {
  const items: ActionItem[] = [];

  const [mt4h, mt4signals, mt4pos, hsi, fm, quality, exposure, socialTrades, dayTrades, miroStatus, miroRuns, mt4spx] = await Promise.allSettled([
    cachedMT4Health(),
    cachedMT4Signals(100, undefined, undefined),
    cachedMT4Positions(),
    cachedHSISummary(),
    isMongoConfigured() ? cachedFundOverview().catch(() => null) : Promise.resolve(null),
    cachedQuality().catch(() => null),
    cachedExposure().catch(() => null),
    isMongoConfigured() ? cachedSocialTradeState().catch(() => null) : Promise.resolve(null),
    isMongoConfigured() ? cachedSameDayRoundTrips(7).catch(() => []) : Promise.resolve([]),
    isMongoConfigured() ? cachedFmMirofishStatus().catch(() => null) : Promise.resolve(null),
    isMongoConfigured() ? cachedFmMirofishRuns().catch(() => []) : Promise.resolve([]),
    cachedMT4Signals(200, undefined, "SPX500"),
  ]);

  // ── MT4 detectors ──
  if (mt4h.status === "fulfilled") {
    const h = mt4h.value;

    const agents = Object.values(h.runtime.agents ?? {});

    // Stale symbols
    const bars = h.runtime.bars;
    const stale = bars?.stale_symbols ?? [];
    const marketClosed = isMT4MarketClosed(bars);
    if (marketClosed) {
      items.push({
        id: "mt4-market-closed",
        severity: "info",
        system: "MT4",
        category: "health",
        title: `Market closed — ${stale.length} symbol(s) idle`,
        detail: "Weekend session: bar feed staleness is expected, not a feed fault.",
        href: "/mt4-signals",
      });
    } else if (stale.length > 0) {
      items.push({
        id: "mt4-stale-symbols",
        severity: "warning",
        system: "MT4",
        category: "health",
        title: `${stale.length} stale symbol(s): ${stale.join(", ")}`,
        detail: "Bar feed is not refreshing for these symbols.",
        href: "/mt4-signals",
      });
    }

    // Unhealthy agents (observed only — unobserved entries are legacy EA
    // names superseded by SignalTrader v3.02, e.g. collector/executor)
    const observedAgents = agents.filter((a) => a.observed);
    const errAgents = observedAgents.filter((a) => !a.healthy || a.level === "ERROR");
    const noAgentsReporting = observedAgents.length === 0 && stale.length > 0 && !marketClosed;
    if (noAgentsReporting) {
      items.push({
        id: "mt4-no-agents-reporting",
        severity: "critical",
        system: "MT4",
        category: "health",
        title: "No EA agents reporting",
        detail: `No agents observed for ${stale.length} stale symbol(s). Check the SignalTrader EA.`,
        href: "/mt4-signals",
      });
    } else if (errAgents.length > 0) {
      items.push({
        id: "mt4-unhealthy-agents",
        severity: "critical",
        system: "MT4",
        category: "health",
        title: `${errAgents.length} agent(s) in ERROR`,
        detail: errAgents.map((a) => `${a.ea_id}: ${a.message.slice(0, 100)}`).join(" | "),
        href: "/mt4-signals",
      });
    }
  }

  // ── MT4 signal execution gap ──
  // D21 fix: removed slice(0,50) row cap — counts ALL in-window signals
  // (including social-svc). No source filter added.
  if (mt4signals.status === "fulfilled") {
    const arr: any[] = mt4signals.value?.signals ?? [];
    const cutoff = Date.now() - EXEC_GAP_WINDOW_DAYS * 86_400_000;
    const inWindow = arr.filter((s) => {
      const t = s.signal_time ?? s.published_at;
      return t && new Date(t).getTime() >= cutoff;
    });
    const expiredNoExec = inWindow.filter((s) => {
      const u = String(s.status).toUpperCase();
      const acked = Array.isArray(s.acknowledged_by) && s.acknowledged_by.length > 0;
      // Same noise exclusions as classifySignals (lib/mt4.ts): CLOSE-action
      // signals and upstream-cancelled (cancel_reason) are not missed entries.
      const action = String(s.action ?? "OPEN").toUpperCase();
      if (action === "CLOSE") return false;
      if (u === "CANCELLED" && s.cancel_reason) return false;
      return (u === "EXPIRED" || u === "CANCELLED") && !acked;
    });
    if (expiredNoExec.length >= 3) {
      const bySymbol: Record<string, number> = {};
      for (const s of expiredNoExec) bySymbol[s.symbol] = (bySymbol[s.symbol] ?? 0) + 1;
      const worst = Object.entries(bySymbol).sort((a, b) => b[1] - a[1])[0];
      items.push({
        id: "mt4-signal-execution-gap",
        severity: "warning",
        system: "MT4",
        category: "execution",
        title: `${expiredNoExec.length} signals expired without execution (last ${EXEC_GAP_WINDOW_DAYS}d)`,
        detail: worst ? `Worst: ${worst[0]} (${worst[1]} missed) in last ${EXEC_GAP_WINDOW_DAYS}d. Check suggested_lots and SL distance vs risk cap. All sources counted.` : `Check EA executor logs. Window: last ${EXEC_GAP_WINDOW_DAYS}d.`,
        href: "/mt4-signals",
      });
    }
  }

  // ── MT4 stuck-pending age detector (D22) ──
  // Fires when an unacknowledged ACTIVE signal exceeds STUCK_PENDING_HOURS.
  // Suppresses on signals with deliberate-decline notes in acknowledged_by (H5).
  if (mt4signals.status === "fulfilled") {
    const arr: any[] = mt4signals.value?.signals ?? [];
    const now = Date.now();
    const stuckCandidates: { signal: any; ageHours: number }[] = [];

    for (const s of arr) {
      const status = String(s.status).toUpperCase();
      if (status !== "ACTIVE") continue;

      // Check for deliberate-decline notes (H5 suppression)
      const acks = Array.isArray(s.acknowledged_by) ? s.acknowledged_by : [];
      const hasDeclineNote = acks.some((a: any) => {
        const note = String(a.note ?? "").toLowerCase();
        return DECLINE_NOTES.some((dn) => note.includes(dn.toLowerCase()));
      });
      if (hasDeclineNote) continue;

      // Already acked (without decline note) — skip
      const acked = acks.length > 0;
      if (acked) continue;

      // Check if there's a matching position
      // (signals with positions are classified executed, not stuck)
      // We don't have positions here, but we check signal_time age

      const t = s.signal_time ?? s.published_at;
      if (!t) continue;
      const ageMs = now - new Date(t).getTime();
      const ageHours = ageMs / 3_600_000;
      if (ageHours >= STUCK_PENDING_HOURS) {
        stuckCandidates.push({ signal: s, ageHours });
      }
    }

    if (stuckCandidates.length > 0) {
      const maxAge = Math.max(...stuckCandidates.map((c) => c.ageHours));
      const thresholdMultiple = maxAge / STUCK_PENDING_HOURS;
      const severity: Severity = thresholdMultiple >= 2 ? "critical" : "warning";
      const symbols = [...new Set(stuckCandidates.map((c) => c.signal.symbol))].join(", ");

      items.push({
        id: "mt4-stuck-pending",
        severity,
        system: "MT4",
        category: "execution",
        title: `${stuckCandidates.length} signal(s) stuck pending >${STUCK_PENDING_HOURS}h`,
        detail: `Oldest: ${maxAge.toFixed(0)}h old (threshold: ${STUCK_PENDING_HOURS}h). Symbols: ${symbols}. ${stuckCandidates.length > 1 ? `Total stuck: ${stuckCandidates.length}. ` : ""}Check EA poll/execute path.`,
        href: "/mt4-signals",
      });
    }
  }

  // ── MT4 per-symbol starvation detector ──
  // Fires when a live strategy symbol has produced no signal for
  // STARVATION_WARN_DAYS (warning) or STARVATION_CRIT_DAYS (critical).
  // A symbol with zero rows in the last-100 window counts as starved.
  // The AI team consumes this via precheck actions.json (registry §mt4) and
  // may apply mt4.starvation-loosen. Same 100-signal window as the recon panel.
  if (mt4signals.status === "fulfilled") {
    const arr: any[] = mt4signals.value?.signals ?? [];
    const latestBy = new Map<string, number>();
    for (const s of arr) {
      const t = s.signal_time ?? s.published_at;
      if (!t || !s.symbol) continue;
      const ms = new Date(t).getTime();
      if (!isFinite(ms)) continue;
      if (!latestBy.has(s.symbol) || ms > (latestBy.get(s.symbol) ?? 0)) latestBy.set(s.symbol, ms);
    }
    const nowMs = Date.now();
    const starved: { sym: string; days: number; inWindow: boolean }[] = [];
    for (const sym of MT4_LIVE_SYMBOLS) {
      const ms = latestBy.get(sym);
      if (ms == null) {
        starved.push({ sym, days: Infinity, inWindow: false });
      } else {
        const days = (nowMs - ms) / 86_400_000;
        if (days >= STARVATION_WARN_DAYS) starved.push({ sym, days, inWindow: true });
      }
    }
    if (starved.length > 0) {
      const critical = starved.some((s) => !s.inWindow || s.days >= STARVATION_CRIT_DAYS);
      const detail = starved
        .map((s) => (s.inWindow ? `${s.sym} (${s.days.toFixed(0)}d since last signal)` : `${s.sym} (no signal in last 100)`))
        .join("; ");
      items.push({
        id: "mt4-symbol-starvation",
        severity: critical ? "critical" : "warning",
        system: "MT4",
        category: "execution",
        title: `${starved.length} starved symbol(s): ${starved.map((s) => s.sym).join(", ")}`,
        detail: `${detail}. Engine may show breakouts>0 with signals=0 (filter-bound). AI team: consider mt4.starvation-loosen per registry §mt4.`,
        href: "/mt4-signals",
      });
    }
  }

  // ── MT4 publish-failure detector ──
  // Fires when the publisher's pushed state reports publish failures.
  if (socialTrades.status === "fulfilled" && socialTrades.value) {
    const item = buildPublishFailureItem(socialTrades.value as any);
    if (item) items.push(item);
  }

  // ── MT4 EA-silent detector (VAL-OVERSIGHT-075) ──
  // Fires when the EA's consumer age exceeds a threshold, regardless of log presence.
  // Uses agent age_seconds from healthz, not log absence (H2: FlushLogs destroys logs).
  if (mt4h.status === "fulfilled") {
    const h = mt4h.value;
    const agents = Object.values(h.runtime.agents ?? {});
    const observedAgents = agents.filter((a) => a.observed);
    if (observedAgents.length > 0) {
      const maxAgeSeconds = Math.max(...observedAgents.map((a) => a.age_seconds));
      // Fire if the freshest observed agent is > 1h stale (EA isn't reporting)
      if (maxAgeSeconds > 3600) {
        const maxAgeMin = Math.round(maxAgeSeconds / 60);
        const marketClosed = isMT4MarketClosed(h.runtime.bars);
        // Don't fire if market is closed (expected silence)
        if (!marketClosed) {
          items.push({
            id: "mt4-ea-silent",
            severity: maxAgeSeconds > 7200 ? "critical" : "warning",
            system: "MT4",
            category: "health",
            title: `EA consumer silent: last agent activity ${maxAgeMin}m ago`,
            detail: "SignalTrader EA may not be syncing positions or shipping logs. Check MT4 terminal and EA runtime. Detector uses agent age_seconds, not log absence (H2-safe).",
            href: "/mt4-signals",
          });
        }
      }
    }
  }

  // ── MT4 WTI bleed + EA open_price bug ──
  if (mt4pos.status === "fulfilled") {
    const positions: any[] = mt4pos.value?.positions ?? [];
    const closed = positions.filter((p) => p.status === "CLOSED");

    // EA open_price=0 — historical, unrecoverable (D26 fix).
    // Live EA is v3.04; 230/461 historical positions have open_price==0 from
    // a pre-v2.09 executor. Data is unrecoverable — no EA push will fix it.
    const missingOpenPrice = closed.filter((p) => p.open_price == null || p.open_price === 0);
    if (missingOpenPrice.length >= 5) {
      items.push({
        id: "mt4-ea-open-price-bug",
        severity: "info",
        system: "MT4",
        category: "config",
        title: `${missingOpenPrice.length} historical positions missing open_price (unrecoverable)`,
        detail: "Pre-v2.09 executor bug: closed-position sync omitted open_price. Affected positions are historical — no EA push can recover this data. Live EA is v3.04.",
        href: "/mt4-signals",
      });
    }

    // WTI rolling win-rate
    const wtiClosed = closed
      .filter((p) => p.symbol === "WTI" && p.close_time)
      .sort((a, b) => new Date(b.close_time).getTime() - new Date(a.close_time).getTime())
      .slice(0, 20);
    if (wtiClosed.length >= 10) {
      const wins = wtiClosed.filter((p) => (Number(p.profit) + Number(p.commission) + Number(p.swap)) > 0).length;
      const wr = wins / wtiClosed.length;
      const net = wtiClosed.reduce((s, p) => s + Number(p.profit ?? 0) + Number(p.commission ?? 0) + Number(p.swap ?? 0), 0);
      if (wr < 0.25 || net < -10) {
        items.push({
          id: "mt4-wti-bleed",
          severity: wr < 0.15 ? "critical" : "warning",
          system: "MT4",
          category: "execution",
          title: `WTI bleeding: ${(wr * 100).toFixed(0)}% WR over last ${wtiClosed.length} trades (net $${net.toFixed(2)})`,
          detail: wr < 0.15 ? "Win rate far below 25-30% design band. Verify i_min_sl tick-unit fix is live." : "Win rate below design band. Monitor post-fix verification.",
          href: "/mt4-signals",
        });
      }
    }

    // SPX500 gate-override monitor (override 2026-07-29; R-based since 2026-10-28).
    // The original fixed-dollar gates (net < -$30, single < -$40) were
    // calibrated to 0.07-lot sizing (~$8 designed risk/trade) and silently
    // broke when the 2026-09-06 tick-value fix moved SPX500 to ~0.5 lots
    // (~$59/trade): every normal full stop then "exceeds" $40 by design.
    // R multiples divide out sizing: R = realized pnl / designed risk.
    const spxPnl = (p: any) => Number(p.profit ?? 0) + Number(p.commission ?? 0) + Number(p.swap ?? 0);
    const spxClosed = closed
      .filter((p) => p.symbol === "SPX500" && p.close_time)
      .sort((a, b) => new Date(b.close_time).getTime() - new Date(a.close_time).getTime())
      .slice(0, 20);
    const spxSigList: any[] = mt4spx.status === "fulfilled" ? (mt4spx.value?.signals ?? []) : [];
    const spxSigById = new Map<string, any>(spxSigList.map((s: any) => [s.id, s]));
    const spxR = (p: any): number | null => {
      const d = spxDesignedRisk(p, spxSigById);
      return d != null && d > 0 ? spxPnl(p) / d : null;
    };

    // Stop overrun: lost ≥1.5× what the stop allowed (gap/slippage anomaly).
    // A normal full stop is ~1.0R by construction and must NOT fire this.
    const overruns = spxClosed
      .map((p) => ({ p, r: spxR(p) }))
      .filter((o): o is { p: any; r: number } => o.r != null && o.r < -SPX_OVERRUN_R)
      .sort((a, b) => a.r - b.r);
    if (overruns.length > 0) {
      const worst = overruns[0];
      const loss = spxPnl(worst.p);
      items.push({
        id: "mt4-spx500-catastrophic-loss",
        severity: "warning",
        system: "MT4",
        category: "execution",
        title: `SPX500 stop overrun ${worst.r.toFixed(2)}R ($${loss.toFixed(2)}) — lost >${SPX_OVERRUN_R}× designed risk`,
        detail: "SL-overrun anomaly (gap/slippage past the stop), not a normal full stop (~1.0R). Review execution quality; sizing is capped separately.",
        href: "/mt4-signals",
      });
    }

    if (spxClosed.length >= 20) {
      const grossWin = spxClosed.reduce((s, p) => Math.max(0, spxPnl(p)) + s, 0);
      const grossLoss = spxClosed.reduce((s, p) => Math.max(0, -spxPnl(p)) + s, 0);
      const net = grossWin - grossLoss;
      const pf = grossLoss > 0 ? grossWin / grossLoss : Infinity;
      const wr = spxClosed.filter((p) => spxPnl(p) > 0).length / spxClosed.length;
      const rs = spxClosed.map(spxR).filter((r): r is number => r != null);
      const rCovered = rs.length >= SPX_MIN_R_COVERAGE;
      const netR = rs.reduce((s, r) => s + r, 0);
      const rBit = rCovered ? `, net ${netR.toFixed(1)}R` : `, R n/a (${rs.length}/20 joinable)`;
      const tripped: string[] = [];
      if (pf < 0.5) tripped.push(`PF ${pf.toFixed(2)} < 0.5`);
      if (rCovered && netR < SPX_NET_R_TRIP) tripped.push(`net ${netR.toFixed(1)}R < ${SPX_NET_R_TRIP}R`);
      if (!rCovered && net < -30) tripped.push(`net $${net.toFixed(2)} < -$30 (dollar fallback: signals unavailable)`);
      items.push({
        id: "mt4-spx500-override",
        severity: tripped.length > 0 ? "critical" : "info",
        system: "MT4",
        category: "execution",
        title: tripped.length > 0
          ? `SPX500 override gate tripped: ${tripped.join("; ")} over last ${spxClosed.length} trades`
          : `SPX500 override holding: ${(wr * 100).toFixed(0)}% WR, PF ${pf.toFixed(2)}, net $${net.toFixed(2)}${rBit} over last ${spxClosed.length} trades`,
        detail: tripped.length > 0
          ? "Gate override 2026-07-29 (sizing-invariant R gate since 2026-10-28). Roll back now: remove SPX500 pine + ConfigMap key, drop SPX500 from INSTRUMENTS/COLLECTOR_INSTRUMENTS, kubectl rollout restart."
          : "Gate override 2026-07-29. Sizing-invariant gate (net < -4R or PF < 0.5 over rolling 20) currently clear.",
        href: "/mt4-signals",
      });
    } else if (spxClosed.length >= 10) {
      const net = spxClosed.reduce((s, p) => spxPnl(p) + s, 0);
      const wr = spxClosed.filter((p) => spxPnl(p) > 0).length / spxClosed.length;
      const rs = spxClosed.map(spxR).filter((r): r is number => r != null);
      const rBit = rs.length >= SPX_MIN_R_COVERAGE ? `, netR ${rs.reduce((s, r) => s + r, 0).toFixed(1)}R` : "";
      items.push({
        id: "mt4-spx500-override",
        severity: "info",
        system: "MT4",
        category: "execution",
        title: `SPX500 override warm-up: ${(wr * 100).toFixed(0)}% WR, net $${net.toFixed(2)}${rBit} over ${spxClosed.length}/20 trades (gate evaluates at 20)`,
        detail: "Gate override 2026-07-29. Small sample; formal rollback gate evaluates at 20 closed trades.",
        href: "/mt4-signals",
      });
    }
  }

  // ── HSI limbo ──
  if (hsi.status === "fulfilled") {
    const v = hsi.value;
    if (v.latestTradeDate) {
      const ageDays = (Date.now() - new Date(v.latestTradeDate + "T12:00:00").getTime()) / 86_400_000;
      if (v.totalTrades30d > 0 && ageDays > 7) {
        items.push({
          id: "hsi-no-trades",
          severity: "info",
          system: "HSI",
          category: "execution",
          title: `HSI: ${Math.round(ageDays)}d since last activity, ${v.totalTrades30d} log entries (0 fills)`,
          detail: "System in pre-trade mode (NO_EDGE band). Review threshold relaxation vs decommission.",
          href: "/hsi-options",
        });
      }
    }
  }

  // ── Fund Manager circuit breaker ──
  if (fm.status === "fulfilled" && fm.value) {
    // Fail-closed: unreadable CB state surfaces as its own item — never
    // misread a null from a failed read as "no breaker tripped".
    if (fm.value.cbReadOk === false) {
      items.push({
        id: "fm-circuit-breaker-unknown",
        severity: "warning",
        system: "Fund Manager",
        category: "health",
        title: "Circuit breaker state unreadable",
        detail: "CB read failed — breaker may be tripped. Treat as unknown until Mongo recovers.",
        href: "/fund-manager",
      });
    } else {
    const cb = fm.value.circuitBreaker;
    const cbState = String(cb?.last_action ?? cb?.state ?? "").toLowerCase();
    // Engine emits "halt" (risk/circuit_breakers.py); legacy docs use "halted".
    if (["kill", "tripped", "halt", "halted", "manual_kill"].includes(cbState)) {
      items.push({
        id: "fm-circuit-breaker",
        severity: "critical",
        system: "Fund Manager",
        category: "health",
        title: `Circuit breaker ${cbState}`,
        detail: cb?.last_action_reason ?? "Manual kill or tail-risk trip. New BUYs are blocked.",
        href: "/fund-manager",
      });
    }
    }
  }

  // ── Fund Manager same-day round trips (day trading) ──
  // ponytail: guard went live 2026-08-20 (after FSS) — pre-guard trips are documented
  // history (memory/fund-manager-day-trade-guard-2026-08-20.md), not active breaches.
  const DAY_TRADE_GUARD_LIVE = "2026-08-20";
  const recentDayTrades =
    dayTrades.status === "fulfilled" && dayTrades.value
      ? dayTrades.value.filter((t) => t.date > DAY_TRADE_GUARD_LIVE)
      : [];
  if (recentDayTrades.length > 0) {
    const totalPnl = recentDayTrades.reduce((sum, t) => sum + (t.realizedPnl || 0), 0);
    const names = recentDayTrades.slice(0, 4).map((t) => `${t.ticker} (${t.date}: ${t.realizedPnl >= 0 ? "+" : ""}$${t.realizedPnl.toFixed(2)})`).join(", ");
    items.push({
      id: "fm-day-trade",
      severity: "critical",
      system: "Fund Manager",
      category: "execution",
      title: `${recentDayTrades.length} same-day round trip(s) detected (${totalPnl >= 0 ? "+" : ""}$${totalPnl.toFixed(2)})`,
      detail: `Same-day buy and sell executions detected since the T+1 day-trade guard went live: ${names}${recentDayTrades.length > 4 ? ` +${recentDayTrades.length - 4} more` : ""}. Guard is being bypassed — investigate immediately.`,
      href: "/fund-manager",
    });
  }

  // ── FM MiroFish forecast health (quota/stall/freeze) ──
  // This is why the Oct 2026 Z.AI outage was invisible on overview: nothing
  // watched fm_mirofish_runs/status. Respects the intentional freeze
  // (guard off = info, not alarm).
  if (miroStatus.status === "fulfilled" && miroStatus.value) {
    const st = miroStatus.value;
    const runs = miroRuns.status === "fulfilled" && Array.isArray(miroRuns.value) ? miroRuns.value : [];
    const gwDetail = (st.services ?? []).filter((s: any) => /gateway/i.test(s.name ?? ""))
      .map((s: any) => String(s.detail ?? "")).join(" ");
    const quotaDead = st.quota_auth_blocked === true || /1113|insufficient balance|recharge|opencode[-_ ]?(go)?.*(quota|auth)|quota\/auth blocked/i.test(gwDetail);
    const lastOk = runs.find((r: any) => r.status === "ok");
    const lastOkTs = lastOk ? Date.parse(lastOk.generated_at ?? lastOk.date ?? "") : NaN;
    const okAgeDays = Number.isFinite(lastOkTs) ? (Date.now() - lastOkTs) / 86_400_000 : NaN;
    const lastOkText = lastOk
      ? `${lastOk.date} (${Number.isFinite(okAgeDays) && okAgeDays < 1 ? "today" : Number.isFinite(okAgeDays) ? `${Math.round(okAgeDays)}d ago` : "date unknown"})`
      : "none in 14d";
    const hbTs = Date.parse(st.checked_at ?? "");
    const hbAgeHours = Number.isFinite(hbTs) ? (Date.now() - hbTs) / 3_600_000 : Infinity;
    if (!st.guard_enabled) {
      items.push({
        id: "fm-mirofish-frozen",
        severity: "info",
        system: "Fund Manager",
        category: "stale",
        title: quotaDead
          ? "FM MiroFish frozen — provider quota/auth blocked"
          : "FM MiroFish forecast frozen (intentional — see /mirofish)",
        detail: `Forecast cron OFF; resolver + heartbeat still armed. Last valid forecast ${lastOkText}.`,
        href: "/mirofish",
      });
    } else if (quotaDead) {
      items.push({
        id: "fm-mirofish-quota",
        severity: "warning",
        system: "Fund Manager",
        category: "stale",
        title: "FM MiroFish blocked — provider quota/auth failure",
        detail: "Gateway hard-stopped by quota/auth policy. Restore provider access, verify a 200 probe, then re-arm. Resolver keeps scoring matured forecasts meanwhile.",
        href: "/mirofish",
      });
    } else if (!(Number.isFinite(okAgeDays) && okAgeDays <= MIROFISH_STALE_DAYS)) {
      items.push({
        id: "fm-mirofish-stalled",
        severity: "warning",
        system: "Fund Manager",
        category: "stale",
        title: `FM MiroFish forecast stalled — no valid run in ${Number.isFinite(okAgeDays) ? `${Math.floor(okAgeDays)}d` : "14d"}`,
        detail: `Last valid forecast ${lastOkText}. Check the gateway, sidecar, and cron before trusting crowd sizing.`,
        href: "/mirofish",
      });
    }
    if (hbAgeHours > 1) {
      items.push({
        id: "fm-mirofish-heartbeat",
        severity: "warning",
        system: "Fund Manager",
        category: "stale",
        title: "FM MiroFish heartbeat stale — status cron may be down",
        detail: `No heartbeat for ${Math.round(hbAgeHours)}h. Check fm_mirofish_status.py (5-min cron).`,
        href: "/mirofish",
      });
    }
    const watchdog = st.watchdog;
    const watchdogTs = Date.parse(watchdog?.checked_at ?? "");
    const watchdogAgeMin = Number.isFinite(watchdogTs) ? (Date.now() - watchdogTs) / 60_000 : Infinity;
    if (watchdogAgeMin > 20) {
      items.push({
        id: "mirofish-slot-watchdog-stale",
        severity: "warning",
        system: "MiroFish",
        category: "stale",
        title: "MiroFish slot watchdog stale — daily update monitoring may be down",
        detail: `No watchdog check for ${Number.isFinite(watchdogAgeMin) ? `${Math.round(watchdogAgeMin)}m` : "unknown"}. Check scripts/mirofish-slot-watchdog.py and its ai-manager job.`,
        href: "/mirofish",
      });
    }
    const badSlotStates = new Set([
      "missed_start", "overdue", "failed", "delivery_missing",
      "degraded_stale_seed", "calendar_unknown", "scheduler_missing", "duplicate_job",
    ]);
    for (const [system, slot] of Object.entries(watchdog?.slots ?? {})) {
      if (!badSlotStates.has(slot.state)) continue;
      const label = system === "fund-manager" ? "Fund Manager" : system === "hsi" ? "HSI Options" : system === "polymarket" ? "Polymarket" : system;
      items.push({
        id: `mirofish-slot-${system}`,
        severity: ["overdue", "delivery_missing", "scheduler_missing", "duplicate_job"].includes(slot.state) ? "critical" : "warning",
        system: label,
        category: "stale",
        title: `${label} MiroFish update ${slot.state.replaceAll("_", " ")}`,
        detail: `${slot.session ?? "current slot"} — ${slot.detail ?? slot.state}. Decision influence fails neutral until a fresh validated artifact arrives.`,
        href: "/mirofish",
      });
    }
  }

  // ── Stale sources (from health) ──
  if (health) {
    for (const s of health.sources) {
      if (s.status === "stale" || s.status === "down") {
        items.push({
          id: `stale-${s.id}`,
          severity: s.status === "down" ? "critical" : "warning",
          system: s.label,
          category: "stale",
          title: `${s.label}: ${s.status}${s.reason ? " — " + s.reason : ""}`,
          detail: s.reason ?? "Data source is stale or unreachable.",
          href: s.href,
        });
      }
    }
  }

  // ── Data-quality degradation (schema + plausibility failures) ──
  if (quality.status === "fulfilled" && quality.value) {
    for (const s of quality.value.sources) {
      const fails = s.checks.filter((c) => !c.pass);
      // skip purely-reachability failures (those surface via the stale-source detectors above)
      const schemaFails = fails.filter((c) => c.name !== "reachable" && c.name !== "mongo configured");
      if (schemaFails.length > 0 && s.level !== "down") {
        items.push({
          id: `dq-${s.id}`,
          severity: s.level === "degraded" ? "warning" : "info",
          system: s.label,
          category: "data-quality",
          title: `${s.label}: ${schemaFails.length} quality check(s) failing`,
          detail: schemaFails.map((c) => `${c.name}${c.detail ? ` (${c.detail})` : ""}`).join("; "),
          href: "/",
        });
      }
    }
  }

  // ── Exposure concentration ──
  if (exposure.status === "fulfilled" && exposure.value) {
    const flags = exposure.value.concentrationFlags;
    if (flags.length > 0) {
      const worst = flags[0];
      items.push({
        id: "exposure-concentration",
        severity: worst.pctOfSystemGross > 0.5 ? "warning" : "info",
        system: worst.system,
        category: "risk",
        title: `${flags.length} concentration flag(s): ${worst.symbol} = ${(worst.pctOfSystemGross * 100).toFixed(0)}% of ${worst.system} gross`,
        detail: flags.slice(0, 5).map((f) => `${f.system}:${f.symbol} ${(f.pctOfSystemGross * 100).toFixed(0)}%`).join(", "),
        href: "/",
      });
    }
  }

  // ── Social trade state staleness ──
  if (socialTrades.status === "fulfilled" && socialTrades.value) {
    const st = socialTrades.value;
    if (st.asOf) {
      const ageHours = (Date.now() - new Date(st.asOf).getTime()) / 3_600_000;
      // Disarmed dry-run (since 2026-11-14): overnight/weekend age is expected;
      // only a >24h-old state means its (state-only) push is actually failing.
      const dryrun = (st as any).dryrun === true;
      if (!dryrun && ageHours > 2) {
        items.push({
          id: "social-trades-stale",
          severity: ageHours > 6 ? "warning" : "info",
          system: "Social Signals",
          category: "stale",
          title: `Social trade state ${Math.round(ageHours)}h old — push from social-signals.py may be failing`,
          detail: `Last push at ${st.asOf.slice(0, 19).replace("T", " ")}. Check cron/env: scripts/social-signals.py → DASHBOARD_URL + INGEST_API_KEY.`,
          href: "/social",
        });
      } else if (dryrun && ageHours > 24) {
        items.push({
          id: "social-trades-stale",
          severity: "info",
          system: "Social Signals",
          category: "stale",
          title: `Social signals dry-run state ${Math.round(ageHours)}h old — state push may be failing`,
          detail: `Engine is disarmed (dry-run); only the state push matters. Last push at ${st.asOf.slice(0, 19).replace("T", " ")}. Check INGEST_API_KEY in the social-signals.py cron line.`,
          href: "/social",
        });
      }
    }
  } else if (socialTrades.status === "fulfilled" && socialTrades.value === null && isMongoConfigured()) {
    // Social trades state never pushed (null = no document in Mongo)
    items.push({
      id: "social-trades-missing",
      severity: "info",
      system: "Social Signals",
      category: "stale",
      title: "Social trade state never pushed — social-signals.py may not be running",
      detail: "Run scripts/social-signals.py with DASHBOARD_URL and INGEST_API_KEY set to push trade state.",
      href: "/social",
    });
  }

  const rank: Record<Severity, number> = { critical: 0, warning: 1, info: 2 };
  items.sort((a, b) => rank[a.severity] - rank[b.severity]);
  return items;
}

/**
 * Pure function: decide whether to emit a publish-failure action item
 * based on the social trade state pushed by the publisher.
 * Exported for direct unit testing (VAL-OVERSIGHT-025/026/027).
 */
export function buildPublishFailureItem(
  state: { publish_failures?: number; asOf?: string | null } | null,
): ActionItem | null {
  if (!state) return null;
  const failures = state.publish_failures ?? 0;
  if (failures === 0) return null;
  const lastAsOf = state.asOf
    ? new Date(state.asOf).toISOString().slice(0, 19).replace("T", " ")
    : "unknown time";
  return {
    id: "mt4-publish-failure",
    severity: "warning",
    system: "MT4",
    category: "execution",
    title: `Signal publishing failing: ${failures} publish failure(s) recorded`,
    detail: `Last pushed at ${lastAsOf}. Check scripts/social-signals.py cron, payload keys, and API key. Recent failures may include HTTP 400 from unknown fields.`,
    href: "/mt4-signals",
  };
}
