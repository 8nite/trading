import { isMongoConfigured, getFundOverview, getNewsScoreSummary, getEquityCurve, type SameDayRoundTrip } from "@/lib/mongo";
import { sanitizePositionsValue, alignBenchmarkToEquity, isSyntheticFmOrder } from "@/lib/fm-guards";
import { getFmCalibrationReport, getFmDecisionJournalCards } from "@/lib/fm-oversight";
import { getFmMiroFishRuns, getFmMiroFishOutcomes, getFmMiroFishCanonicalForecasts, getFmMiroFishStatus, type FmMiroFishRun, type FmMiroFishOutcome, type FmMiroFishCanonicalForecast, type FmMiroFishStatus } from "@/lib/fm-mirofish";
import { getSpxHistory } from "@/lib/spx";
import { cachedSocialSummary, cachedSameDayRoundTrips } from "@/lib/cache";
import { Sparkline } from "@/components/Sparkline";

export const dynamic = "force-dynamic";
export const revalidate = 0;

function fmtUsd(n: any): string {
  if (n == null || !isFinite(Number(n))) return "—";
  const v = Number(n);
  const sign = v < 0 ? "-" : "";
  return `${sign}$${Math.abs(v).toLocaleString(undefined, { maximumFractionDigits: 2, minimumFractionDigits: 2 })}`;
}

function fmtPct(n: any): string {
  if (n == null || !isFinite(Number(n))) return "—";
  return `${(Number(n) * 100).toFixed(2)}%`;
}

export default async function FundManagerPage() {
  if (!isMongoConfigured()) {
    return <PendingMongo />;
  }

  const [overview, news, equityCurve, social, dayTrades, calibration, journalCards, mfRuns, mfOutcomes, mfStatus, mfCanonical] = await Promise.allSettled([
    getFundOverview(),
    getNewsScoreSummary(),
    getEquityCurve(),
    cachedSocialSummary().catch(() => null),
    cachedSameDayRoundTrips(14).catch(() => []),
    getFmCalibrationReport(),
    getFmDecisionJournalCards(20),
    getFmMiroFishRuns(14, 10).catch(() => []),
    getFmMiroFishOutcomes(120, 400).catch(() => []),
    getFmMiroFishStatus().catch(() => null),
    getFmMiroFishCanonicalForecasts(30, 10).catch(() => []),
  ]);

  if (overview.status === "rejected") {
    return (
      <div className="card p-3 border-down/40">
        <div className="text-down text-xs font-mono">{(overview as any).reason?.message ?? String((overview as any).reason)}</div>
      </div>
    );
  }

  const o = overview.value;
  const n = news.status === "fulfilled" ? news.value : null;
  const ec = equityCurve.status === "fulfilled" ? equityCurve.value : [];
  // SPX window matches the equity curve (since inception) + 5d buffer for
  // weekend/holiday alignment gaps. Sequential — needs ec[0] first.
  const spxDays = ec.length > 0
    ? Math.ceil((Date.now() - Date.parse(ec[0].ts)) / 86_400_000) + 5
    : 365;
  const spx = await getSpxHistory(spxDays).catch(() => []);
  const socialMap = new Map((social.status === "fulfilled" ? social.value?.tickers ?? [] : []).map((x) => [x.symbol, x]));
  const r = o.latestRisk;
  const cb = o.circuitBreaker;
  const cbRaw = String(cb?.last_action ?? cb?.state ?? cb?.status ?? "—").toLowerCase();
  const cbState = cbRaw === "—" ? "—" : cbRaw;
  // Known-good states are green; known-bad are red; anything unknown is amber (never silently green).
  const cbClass =
    cbRaw === "kill" || cbRaw === "tripped" || cbRaw === "halt" || cbRaw === "halted" || cbRaw === "manual_kill" ? "down"
    : cbRaw === "warn" || cbRaw === "warning" || cbRaw === "caution" ? "warn"
    : cbRaw === "ok" || cbRaw === "healthy" || cbRaw === "active" || cbRaw === "none" || cbRaw === "—" ? "up"
    : "warn";
  const equity = o.latestEquity != null ? Number(o.latestEquity) : r?.equity != null ? Number(r.equity) : null;
  // Data-quality guard: legacy (pre-2026-07-23) snapshots can carry negative
  // positions_value (upstream sign bug) — render the flag, never the raw value.
  const pv = sanitizePositionsValue(r);
  const positionsValue = pv.flagged || pv.value == null ? null : pv.value;
  const buyingPower = r?.buying_power != null ? Number(r.buying_power) : null;
  // Cash and buying power are distinct (cash = settled funds; buying power
  // includes margin). Snapshots before 2026-09-18 carry no cash field.
  const cash = r?.cash != null ? Number(r.cash) : null;
  const rtTrips: SameDayRoundTrip[] = dayTrades.status === "fulfilled" ? (dayTrades.value ?? []) : [];
  const rtNetPnl = rtTrips.reduce((acc, t) => acc + (t.realizedPnl || 0), 0);
  const cal = calibration.status === "fulfilled" ? calibration.value : null;
  const cards = journalCards.status === "fulfilled" ? journalCards.value : [];
  const lessons = cards.filter((c) => c.status === "resolved" && c.lesson);

  // MiroFish PAPER PILOT panel data — native BUY score tilt + surviving-BUY size reduction.
  const mf: FmMiroFishRun[] = mfRuns.status === "fulfilled" ? (mfRuns.value ?? []) : [];
  const mfOut: FmMiroFishOutcome[] = mfOutcomes.status === "fulfilled" ? (mfOutcomes.value ?? []) : [];
  const mfStat: FmMiroFishStatus | null = mfStatus.status === "fulfilled" ? mfStatus.value : null;
  const mfCanonicalList: FmMiroFishCanonicalForecast[] = mfCanonical.status === "fulfilled" ? (mfCanonical.value ?? []) : [];
  // Forecast of record comes from the immutable canonical collection, never the
  // run-embedded copy (plan §7) — runs are audit records.
  const mfForecast = mfCanonicalList[0]?.forecast ?? null;
  const mfLatest = mf[0] ?? null;
  const mfH = (h: "t1" | "t5" | "t20") => mfForecast?.horizons?.[h] ?? null;
  // A heartbeat older than 15 minutes means stack state is unknown — never
  // render green from stale data.
  const mfStale = (() => {
    if (!mfStat) return false;
    const ts = mfStat.pushedAt ? new Date(mfStat.pushedAt).getTime()
      : mfStat.checked_at ? Date.parse(mfStat.checked_at) : NaN;
    return !Number.isFinite(ts) || Date.now() - ts > 15 * 60_000;
  })();
  const brier = (probs: number[], ups: boolean[]) =>
    probs.length ? probs.reduce((a, p, i) => a + (p - (ups[i] ? 1 : 0)) ** 2, 0) / probs.length : null;
  const mfEval = (["t1", "t5", "t20"] as const).map((h) => {
    const rows = mfOut.filter((x) => x.horizon === h && x.prob_up != null);
    const ups = rows.map((x) => x.realized_up);
    const mp = rows.map((x) => x.prob_up as number);
    // Zero-baseline Brier only over rows that actually store a baseline —
    // inventing 0.5 when absent would rig the comparison either way.
    const zrows = rows.filter((x) => x.baselines?.zero != null);
    const zp = zrows.map((x) => x.baselines?.zero as number);
    const zups = zrows.map((x) => x.realized_up);
    return {
      h, n: rows.length,
      hit: rows.length ? rows.filter((x, i) => (mp[i] >= 0.5) === ups[i]).length / rows.length : null,
      brierModel: brier(mp, ups),
      brierZero: zrows.length ? brier(zp, zups) : null,
    };
  });

  return (
    <div>
      <div className="flex items-center justify-end mb-3 text-xs text-fg-2 gap-3">
        <span>circuit breaker: <span className={`badge ${cbClass}`}>{cbState}</span></span>
        <span>{cb?.last_action_reason ?? ""}</span>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-6 gap-3 mb-3">
        <Stat label="Candidates" value={o.candidates.toLocaleString()} />
        <Stat label="Sleeve Cand" value={o.sleeveCandidates.toLocaleString()} />
        <Stat label="Open Positions" value={o.positions.toLocaleString()} />
        <Stat label="Orders" value={o.orders.toLocaleString()} />
        <Stat label="Signals" value={o.signals.toLocaleString()} />
        <Stat label="News Scores" value={o.newsScores.toLocaleString()} />
      </div>

      {r && (
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3 mb-3">
          <Stat label="Equity" value={fmtUsd(equity)} valueClass={(equity ?? 0) >= 0 ? "up" : "down"} />
          <Stat label="Cash" value={fmtUsd(cash)} />
          <Stat label="Buying Power" value={fmtUsd(buyingPower)} />
          <Stat label="Positions Value" value={fmtUsd(positionsValue) + (pv.flagged ? " (flagged)" : "")} valueClass={(positionsValue ?? 0) >= 0 ? "up" : "down"} />
          <Stat label="Risk Snapshot" value={o.latestEquityTs ?? o.latestRiskTs ?? "—"} />
        </div>
      )}

      {ec.length > 1 && (() => {
        const baseEquity = ec[0].equity;
        const startDay = ec[0].ts.slice(0, 10);
        const endDay = ec[ec.length - 1].ts.slice(0, 10);
        const portfolioPct = ec.map((p) => ((p.equity - baseEquity) / baseEquity) * 100);

        // Benchmark alignment is gap-capped and never fabricates points
        // (lib/fm-guards.ts): nearest SPX date wins only within 5 days,
        // gaps forward-fill, leading gaps backfill flat — never 0.
        const spxAlign = alignBenchmarkToEquity(
          ec.map((p) => p.ts.slice(0, 10)),
          spx,
        );
        const hasSpx = spxAlign.hasBenchmark;
        const spxFilled = spxAlign.filled;

        const portfolioReturn = portfolioPct[portfolioPct.length - 1];
        const spxReturn = hasSpx ? spxFilled[spxFilled.length - 1] : null;

        return (
          <div className="card mb-3">
            <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex flex-wrap gap-x-3 gap-y-1 justify-between">
              <span>Equity Curve (since inception · {startDay} → {endDay} · {ec.length}d)</span>
              <span className="normal-case tracking-normal text-fg-2 flex flex-wrap gap-x-3 gap-y-1">
                <span>
                  Portfolio: <span className={portfolioReturn >= 0 ? "up" : "down"}>
                    {portfolioReturn >= 0 ? "+" : ""}{portfolioReturn.toFixed(2)}%
                  </span>
                </span>
                {hasSpx ? (
                  <span>
                    SPX: <span className={(spxReturn ?? 0) >= 0 ? "up" : "down"}>
                      {(spxReturn ?? 0) >= 0 ? "+" : ""}{(spxReturn ?? 0).toFixed(2)}%
                    </span>
                  </span>
                ) : (
                  <span className="warn">SPX benchmark unavailable</span>
                )}
                {hasSpx && spxAlign.missingDays > 0 && (
                  <span className="muted">SPX gaps: {spxAlign.missingDays}d</span>
                )}
              </span>
            </div>
            <div className="p-3 w-full">
              {hasSpx ? (
                <Sparkline
                  datasets={[
                    { data: portfolioPct, color: "#26a69a" },
                    { data: spxFilled, color: "#78909c" },
                  ]}
                  legend={[
                    { label: "Portfolio", color: "#26a69a" },
                    { label: "SPX", color: "#78909c" },
                  ]}
                  width={900}
                  height={80}
                  showZero
                  fluid
                />
              ) : (
                <Sparkline data={portfolioPct} width={900} height={80} color="#26a69a" showZero fluid />
              )}
            </div>
          </div>
        );
      })()}

      {/* Calibration Report (architecture E1 / C1) */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between items-center">
          <span>Calibration Report — P(win) thresholds &amp; rank-IC weights</span>
          {cal && (
            <span className="normal-case tracking-normal">
              <span className={`badge ${cal.status === "calibrated" ? "up" : "warn"}`}>{cal.mode}</span>
              {" "}· {cal.generatedAt ? cal.generatedAt.slice(0, 16).replace("T", " ") + "Z" : "—"}
              {cal.nLabels != null && ` · ${cal.nLabels} labels`}
            </span>
          )}
        </div>
        {!cal ? (
          <div className="p-3 muted text-xs">Calibration report not generated yet (CALIBRATION_MODE=off or no fit run).</div>
        ) : (
          <div className="p-3">
            <div className="flex flex-wrap gap-x-6 gap-y-2 mb-2">
              <span className="text-xs text-fg-2">Buy ≥ <span className="font-mono text-up">{(cal.thresholds.buy * 100).toFixed(0)}%</span> P(win)</span>
              <span className="text-xs text-fg-2">Sell ≤ <span className="font-mono text-down">{(cal.thresholds.sell * 100).toFixed(0)}%</span> P(win)</span>
              {cal.thresholds.riskOn != null ? (
                <span className="text-xs text-fg-2">Risk-on ≥ <span className="font-mono">{(cal.thresholds.riskOn * 100).toFixed(0)}%</span> P(win)</span>
              ) : (
                <span className="text-xs text-fg-2">Risk-on <span className="font-mono">—</span> (not in artifact)</span>
              )}
              {cal.platt && (
                <span className="text-xs text-fg-2 font-mono">platt: P = σ({cal.platt.a.toFixed(3)}·x + {cal.platt.b.toFixed(3)})</span>
              )}
            </div>
            {cal.weights && (
              <div className="grid grid-cols-3 gap-3 mb-2 max-w-md">
                <Stat label="W Fundamental" value={`${(cal.weights.fundamental * 100).toFixed(0)}%`} />
                <Stat label="W News" value={`${(cal.weights.news * 100).toFixed(0)}%`} />
                <Stat label="W Technical" value={`${(cal.weights.technical * 100).toFixed(0)}%`} />
              </div>
            )}
            {cal.skipCode && (
              <div className="text-xs text-warn">cold start: {cal.skipCode} — uncalibrated (legacy) thresholds in use</div>
            )}
            {cal.curve.length > 0 && (
              <table className="tight mt-2">
                <thead>
                  <tr><th>Bin</th><th>Pred P(win)</th><th>Observed win</th><th>N</th></tr>
                </thead>
                <tbody>
                  {cal.curve.map((c) => (
                    <tr key={c.bin}>
                      <td className="num">{c.bin}</td>
                      <td className="num">{(c.predMean * 100).toFixed(1)}%</td>
                      <td className={`num ${Math.abs(c.observed - c.predMean) <= 0.1 ? "" : "warn"}`}>{(c.observed * 100).toFixed(1)}%</td>
                      <td className="num muted">{c.count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </div>

      {/* Recent Lessons (architecture E1 / C3 decision journal reflection) */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between items-center">
          <span>Recent Lessons — decision journal</span>
          <span className="normal-case tracking-normal text-fg-2">{cards.filter((c) => c.status === "pending").length} pending</span>
        </div>
        {lessons.length === 0 ? (
          <div className="p-3 muted text-xs">No lessons recorded yet (journal resolves pending decisions after the holding horizon).</div>
        ) : (
          <div className="p-3 grid gap-2">
            {lessons.slice(0, 5).map((c) => (
              <div key={c.id} className="rounded bg-[#141922] px-2 py-1.5">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-mono text-xs font-medium">{c.ticker}</span>
                  <span className={`badge ${c.action === "BUY" || c.action === "STRONG_BUY" ? "up" : c.action === "SELL" || c.action === "STRONG_SELL" ? "down" : "muted"}`}>{c.action}</span>
                  <span className="text-[10px] text-fg-2">as_of {c.asOf}</span>
                  {c.realizedReturn != null && (
                    <span className={`font-mono text-[11px] ${c.realizedReturn >= 0 ? "up" : "down"}`}>
                      ret {(c.realizedReturn * 100).toFixed(2)}%
                    </span>
                  )}
                  {c.alpha != null && (
                    <span className={`font-mono text-[11px] ${c.alpha >= 0 ? "up" : "down"}`}>
                      α {(c.alpha * 100).toFixed(2)}%
                    </span>
                  )}
                  {c.skipCode && <span className="badge warn ml-auto">{c.skipCode}</span>}
                </div>
                <div className="text-xs muted mt-0.5">{c.lesson}</div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 mb-3">
        <div className="card">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
            <span>Top 20 Candidates</span>
            <span className="text-fg-2 normal-case tracking-normal">by fundamental_score</span>
          </div>
          <div className="overflow-auto max-h-[60vh]">
            {o.topCandidates.length === 0 ? (
              <div className="p-3 muted text-xs">no candidates</div>
            ) : (
              <table className="tight">
                <thead>
                  <tr>
                    <th>Ticker</th>
                    <th>Fund</th>
                    <th>Raw</th>
                    <th>Social</th>
                    <th>Sector</th>
                    <th>1m / 3m / 1y %</th>
                    <th>Updated</th>
                  </tr>
                </thead>
                <tbody>
                  {o.topCandidates.map((c: any, i: number) => {
                    const ret = c.returns ?? {};
                    const sym = String(c.ticker ?? "").toUpperCase();
                    const soc = socialMap.get(sym);
                    return (
                      <tr key={c._id ?? c.ticker ?? i}>
                        <td className="font-mono">{c.ticker ?? "—"}</td>
                        <td className={`num ${(c.fundamental_score ?? 0) >= 0.6 ? "up" : (c.fundamental_score ?? 0) <= 0.3 ? "down" : ""}`}>
                          {c.fundamental_score != null ? Number(c.fundamental_score).toFixed(3) : "—"}
                        </td>
                        <td className="num">{c.raw_score != null ? Number(c.raw_score).toFixed(1) : "—"}</td>
                        <td className="text-xs">
                          {soc ? (
                            <a href={`/social?ticker=${sym}`} className="hover:underline">
                              <span className={soc.svc != null ? (soc.svc > 0 ? "up" : soc.svc < 0 ? "down" : "muted") : "muted"}>
                                SVC {soc.svc != null ? `${soc.svc > 0 ? "+" : ""}${soc.svc.toFixed(2)}` : "—"}
                              </span>
                              {soc.spike && <span className="badge warn ml-1">spike</span>}
                              {soc.crowd && <span className="badge down ml-1">crowd</span>}
                            </a>
                          ) : (
                            <span className="muted">—</span>
                          )}
                        </td>
                        <td className="muted text-xs">{c.sector ?? "—"}</td>
                        <td className="num text-xs">
                          {ret.month1 != null ? `${ret.month1}` : "—"} / {ret.month3 != null ? `${ret.month3}` : "—"} / {ret.year1 != null ? `${ret.year1}` : "—"}
                        </td>
                        <td className="muted text-xs">{(c.updatedAt ?? c.updated_at ?? "—")?.toString?.()?.slice(0, 16) ?? "—"}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        </div>

        <div className="card">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">Recent Orders (latest 10)</div>
          <div className="overflow-auto max-h-[60vh]">
            {o.recentOrders.length === 0 ? (
              <div className="p-3 muted text-xs">no orders</div>
            ) : (
              <table className="tight">
                <thead>
                  <tr>
                    <th>Created</th>
                    <th>Ticker</th>
                    <th>Side</th>
                    <th>Shares</th>
                    <th>Type</th>
                    <th>Entry</th>
                    <th>Stop</th>
                    <th>MiroFish</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {o.recentOrders.map((o: any, i: number) => (
                    <tr key={o._id ?? o.alpacaOrderId ?? i}>
                      <td className="muted text-xs">{(o.createdAt ?? "—")?.toString?.()?.slice(0, 16) ?? "—"}</td>
                      <td className="font-mono">{o.ticker ?? "—"}</td>
                      <td className={o.side === "buy" ? "up" : o.side === "sell" ? "down" : ""}>{o.side ?? o.decision ?? "—"}</td>
                      <td className="num">{o.shares == null || isNaN(Number(o.shares)) ? "—" : Number(Number(o.shares).toFixed(4))}</td>
                      <td className="muted text-xs">{o.order_type ?? "—"}</td>
                      <td className="num">{o.entry_price != null ? Number(o.entry_price).toFixed(2) : "—"}</td>
                      <td className="num">{o.stop_price != null ? Number(o.stop_price).toFixed(2) : "—"}</td>
                      <td className="text-xs font-mono" title={o.sizing?.mirofish?.reason ?? o.mirofish_tilt?.reason}>
                        {o.sizing?.mirofish_score_tilt?.applied ? `score ${o.sizing.mirofish_score_tilt.tilt}` : o.mirofish_tilt?.applied ? `score ${o.mirofish_tilt.tilt}` : ""}
                        {(o.sizing?.mirofish_score_tilt?.applied || o.mirofish_tilt?.applied) && o.sizing?.mirofish?.applied ? " · " : ""}
                        {o.sizing?.mirofish?.applied ? `-${o.sizing.mirofish.reduction} (${o.sizing.mirofish.session_date})` : ""}
                        {!(o.sizing?.mirofish_score_tilt?.applied || o.mirofish_tilt?.applied || o.sizing?.mirofish?.applied) ? "—" : ""}
                      </td>
                      <td>{orderStatusBadge(o.status)}{isSyntheticFmOrder(o) && <span className="badge warn ml-1">test</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </div>

      {/* Same-Day Round Trips (Day-Trading Detection) */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between items-center">
          <span>Same-Day Round Trips (14d) — Day-Trading Monitor</span>
          <span className="normal-case tracking-normal">
            {rtTrips.length === 0 ? (
              <span className="badge up">0 detected (T+1 guard clean)</span>
            ) : (
              <span className="badge down">{rtTrips.length} detected ({fmtUsd(rtNetPnl)})</span>
            )}
          </span>
        </div>
        <div className="overflow-auto">
          {rtTrips.length === 0 ? (
            <div className="p-3 text-xs text-up font-mono">No same-day buy &amp; sell round trips in the last 14 days. T+1 day-trade guard active.</div>
          ) : (
            <table className="tight">
              <thead>
                <tr>
                  <th>Date (ET)</th>
                  <th>Ticker</th>
                  <th>Buy Time</th>
                  <th>Buy Price</th>
                  <th>Sell Time</th>
                  <th>Sell Price</th>
                  <th>Shares</th>
                  <th>Duration</th>
                  <th>Realized P&amp;L</th>
                  <th>Run / Source</th>
                </tr>
              </thead>
              <tbody>
                {rtTrips.map((t, i) => (
                  <tr key={`${t.date}-${t.ticker}-${i}`}>
                    <td className="font-mono text-xs">{t.date}</td>
                    <td className="font-mono font-bold">{t.ticker}</td>
                    <td className="muted text-xs">{t.buyTime ? t.buyTime.slice(11, 16) + "Z" : "—"}</td>
                    <td className="num">{t.buyPrice ? fmtUsd(t.buyPrice) : "—"}</td>
                    <td className="muted text-xs">{t.sellTime ? t.sellTime.slice(11, 16) + "Z" : "—"}</td>
                    <td className="num">{t.sellPrice ? fmtUsd(t.sellPrice) : "—"}</td>
                    <td className="num">{t.buyShares || t.sellShares}</td>
                    <td className="text-xs muted font-mono">{t.durationMinutes}m</td>
                    <td className={`num font-bold ${t.realizedPnl >= 0 ? "up" : "down"}`}>
                      {fmtUsd(t.realizedPnl)} ({t.realizedPnlPct >= 0 ? "+" : ""}{t.realizedPnlPct.toFixed(2)}%)
                    </td>
                    <td className="muted text-xs font-mono">{t.sellRunId || t.buyRunId || "market-close"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">Strategy Versions</div>
        <div className="overflow-auto">
          {o.strategyVersions.length === 0 ? (
            <div className="p-3 muted text-xs">no versions</div>
          ) : (
            <table className="tight">
              <thead>
                <tr>
                  <th>Version</th>
                  <th>Description</th>
                  <th>Risk/Trade</th>
                  <th>Max Pos</th>
                  <th>Wts (F/N/T)</th>
                  <th>Deployed</th>
                </tr>
              </thead>
              <tbody>
                {o.strategyVersions.map((v: any, i: number) => (
                  <tr key={v._id ?? v.version ?? i}>
                    <td className="font-mono">{v.version ?? "—"}</td>
                    <td className="text-xs">{v.description ?? "—"}</td>
                    <td className="num">{v.risk_per_trade != null ? fmtPct(v.risk_per_trade) : "—"}</td>
                    <td className="num">{v.max_positions ?? "—"}</td>
                    <td className="num text-xs">
                      {v.weight_fundamental ?? "—"} / {v.weight_news ?? "—"} / {v.weight_technical ?? "—"}
                    </td>
                    <td>{v.deployed ? <span className="badge up">deployed</span> : <span className="badge muted">draft</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {/* MiroFish paper pilot — native-BUY score tilt + surviving-BUY size reduction */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between items-center">
          <span>MiroFish Crowd Forecast (SPY, after close)</span>
          <span className="badge warn normal-case tracking-normal">PAPER PILOT · ≤0.02 SCORE TILT + ≤10% BUY SIZE</span>
        </div>
        {!mfStat && !mfLatest ? (
          <div className="p-3 muted text-xs">no heartbeat and no runs yet — host pushes stack status via <span className="font-mono">fm_mirofish_status.py</span> (cron wrapper or manual probe)</div>
        ) : (
          <div className="p-3 grid gap-3">
            {mfStat && (
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span className="muted">stack:</span>
                {(mfStat.services ?? []).map((s) => (
                  <span key={s.name} className={`badge ${mfStale ? "muted" : !s.up ? "down" : s.ready === false ? "warn" : s.name === "glm-gateway" && s.ready !== true ? "muted" : "up"}`} title={mfStale ? `stale heartbeat: ${s.detail}` : s.detail}>
                    {s.name}{mfStale ? " STALE?" : !s.up ? " DOWN" : s.ready === false ? " NOT READY" : s.name === "glm-gateway" && s.ready !== true ? " READINESS UNKNOWN" : ""}
                  </span>
                ))}
                <span className={`badge ${mfStale ? "muted" : mfStat.guard_enabled ? "warn" : "muted"}`} title="FM_MIROFISH_ENABLED cron guard">
                  guard {mfStale ? "STALE (heartbeat old)" : mfStat.guard_enabled ? "ARMED (cron live)" : "OFF"}
                </span>
                <span className="muted font-mono">
                  checked {mfStat.checked_at?.slice(11, 16)}Z
                  {mfStat.pushedAt ? ` · pushed ${new Date(mfStat.pushedAt).toISOString().slice(11, 16)}Z` : ""}
                </span>
              </div>
            )}
            {!mfForecast && (
              <div className="text-xs warn">No valid live forecast yet. MiroFish cannot affect paper scores or order sizes until a validated forecast is delivered.</div>
            )}
            {mfStat?.services?.find((s) => s.name === "glm-gateway")?.detail && (
              <div className="text-xs muted font-mono">{mfStat.services.find((s) => s.name === "glm-gateway")!.detail}</div>
            )}
            {mfLatest && (
              <>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <Stat label="Last Run" value={mfLatest.date} valueClass={mfLatest.status === "ok" ? "up" : mfLatest.status === "quarantined" ? "warn" : "down"} />
              <Stat label="Status" value={mfLatest.status + (mfLatest.sim?.rounds != null ? ` · ${mfLatest.sim.rounds}r/${mfLatest.sim.actions ?? "?"}a` : "")} />
              <Stat label="Tokens (run Δ)" value={mfLatest.usage_delta ? `${(mfLatest.usage_delta.input_tokens ?? 0).toLocaleString()} in / ${(mfLatest.usage_delta.output_tokens ?? 0).toLocaleString()} out` : "—"} />
              <Stat label="Snapshot" value={mfLatest.snapshot?.sha256 ? mfLatest.snapshot.sha256.slice(0, 12) + "…" : "—"} />
            </div>
            {mfH("t1") && (
              <div className="grid grid-cols-3 gap-3">
                {(["t1", "t5", "t20"] as const).map((h) => {
                  const v = mfH(h);
                  return v ? (
                    <div key={h} className="border border-line-1 rounded p-2">
                      <div className="text-xs muted mb-1">{h.toUpperCase()} · prob(up) {((v.prob_up ?? 0) * 100).toFixed(1)}%</div>
                      <div className={`font-mono text-sm font-bold ${(v.expected_return_bps ?? 0) >= 0 ? "up" : "down"}`}>
                        {(v.expected_return_bps ?? 0) >= 0 ? "+" : ""}{(v.expected_return_bps ?? 0).toFixed(0)} bps
                      </div>
                      <div className="text-xs muted font-mono">
                        p10–p90: {(v.p10_return_bps ?? 0).toFixed(0)} … {(v.p90_return_bps ?? 0).toFixed(0)} bps
                      </div>
                    </div>
                  ) : null;
                })}
              </div>
            )}
            {mfLatest.validation_errors.length > 0 && (
              <div className="text-xs warn">quarantined: {mfLatest.validation_errors.length} schema violation(s) — {mfLatest.validation_errors[0]}</div>
            )}
            <div className="overflow-auto">
              <table className="tight">
                <thead>
                  <tr>
                    <th>Horizon</th>
                    <th>Resolved</th>
                    <th>Dir Hit</th>
                    <th>Brier (model)</th>
                    <th>Brier (zero baseline)</th>
                  </tr>
                </thead>
                <tbody>
                  {mfEval.map((e) => (
                    <tr key={e.h}>
                      <td className="font-mono font-bold">{e.h.toUpperCase()}</td>
                      <td className="num">{e.n}</td>
                      <td className="num">{e.hit != null ? (e.hit * 100).toFixed(1) + "%" : "—"}</td>
                      <td className="num">{e.brierModel != null ? e.brierModel.toFixed(4) : "—"}</td>
                      <td className="num">{e.brierZero != null ? e.brierZero.toFixed(4) : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="text-xs muted">
              Paper pilot — a validated, delivered T+1 bear forecast may nudge a native new BUY toward HOLD by at most 0.02 score points, then reduce any surviving new BUY by at most 10% during the next confirmed NYSE session. It never creates or strengthens a SELL, initiates a trade, forces an exit, or affects calibrated/core decisions. Attribution is stored on workflow, signal, sizing, and order records.
            </div>
            </>
            )}
          </div>
        )}
      </div>

      {n && (
        <div className="card">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">News Sentiment (7d, by news_scores doc)</div>
          <div className="p-3 grid grid-cols-4 gap-3">
            <Stat label="Score Docs" value={n.total7d.toLocaleString()} />
            <Stat label="Positive" value={n.positive.toLocaleString()} valueClass="up" />
            <Stat label="Negative" value={n.negative.toLocaleString()} valueClass="down" />
            <Stat label="Neutral" value={n.neutral.toLocaleString()} />
          </div>
        </div>
      )}
    </div>
  );
}

function Stat({ label, value, valueClass = "" }: { label: string; value: string; valueClass?: string }) {
  return (
    <div className="card p-3">
      <div className="text-xs text-fg-2 mb-1">{label}</div>
      <div className={`text-xl font-mono ${valueClass}`}>{value}</div>
    </div>
  );
}

function orderStatusBadge(s: string) {
  if (!s) return <span className="badge muted">—</span>;
  const u = String(s).toUpperCase();
  if (["FILLED", "EXECUTED", "COMPLETE"].includes(u)) return <span className="badge up">{u}</span>;
  if (["NEW", "PENDING", "ACCEPTED", "ACCEPTED_FOR_BIDDING", "WORKING"].includes(u)) return <span className="badge muted">{u}</span>;
  if (["REJECTED", "CANCELLED", "EXPIRED", "CANCELED"].includes(u)) return <span className="badge down">{u}</span>;
  return <span className="badge muted">{u}</span>;
}

function PendingMongo() {
  return (
    <div className="card p-6">
      <div className="badge warn mb-3">pending</div>
      <div className="text-sm mb-2">MongoDB not yet provisioned for this dashboard.</div>
      <div className="text-xs muted leading-relaxed">See <code className="font-mono">~/trading-dashboard/PLAN.md</code> §6.</div>
    </div>
  );
}
