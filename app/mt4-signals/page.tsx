import { getMT4Health, getMT4Signals, getMT4Instruments, getMT4SymbolSpec, getMT4Reconciliation, getRiskGateDenials, KNOWN_MT4_DENIAL_CODES, getMT4Positions, buildMT4TradeHistory, buildMT4OpenPositions, summarizeMT4ForwardTest, filterMT4ClosedTrades, type MT4DenialRow, type MT4ForwardSummary } from "@/lib/mt4";
import { getMT4Pnl } from "@/lib/pnl";
import { cumulative } from "@/lib/equity";
import { EquityCurve } from "@/components/EquityCurve";
import { cachedSocialSummary } from "@/lib/cache";
import { cachedSocialTradeState } from "@/lib/cache";
import { MT4_INSTRUMENTS } from "@/lib/social";
import { SocialTradesPanel } from "@/components/SocialTradesPanel";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export default async function MT4SignalsPage({ searchParams }: { searchParams?: { symbol?: string; direction?: string; lane?: string; days?: string } }) {
  const [health, signals, instruments, specs, recon, social, socialTrades, denials, mt4pnl, mt4pos] = await Promise.allSettled([
    getMT4Health(),
    getMT4Signals({ limit: 30 }),
    getMT4Instruments(),
    Promise.all(["XAUUSD", "BTCUSD", "USDINDEX", "WTI", "SPX500"].map((s) => getMT4SymbolSpec(s).catch(() => null))),
    getMT4Reconciliation(50),
    cachedSocialSummary().catch(() => null),
    cachedSocialTradeState().catch(() => null),
    getRiskGateDenials(200),
    getMT4Pnl(),
    getMT4Positions().catch(() => null),
  ]);

  const h = health.status === "fulfilled" ? health.value : null;
  const err = health.status === "rejected" ? String(health.reason?.message ?? health.reason) : null;
  const socialMap = new Map((social.status === "fulfilled" ? social.value?.tickers ?? [] : []).map((x) => [x.symbol, x]));
  const tradeState = socialTrades.status === "fulfilled" ? socialTrades.value : null;
  // TradingState kill-switch badge (B1/E1): ACTIVE / REDUCING / HALTED from the
  // signal-api healthz risk_gate block. Missing (old build) renders muted.
  const riskGate = h?.risk_gate ?? null;
  const tradingState = riskGate?.trading_state ? String(riskGate.trading_state).toUpperCase() : null;
  const denialRows: MT4DenialRow[] = denials.status === "fulfilled" ? denials.value : [];
  const pnl = mt4pnl.status === "fulfilled" ? mt4pnl.value : null;
  const closedTrades = mt4pos.status === "fulfilled" && mt4pos.value
    ? buildMT4TradeHistory((mt4pos.value as any)?.positions ?? [])
    : [];
  const forwardSummary = closedTrades.length > 0 ? summarizeMT4ForwardTest(closedTrades) : null;
  const historyFilter = {
    symbol: searchParams?.symbol,
    direction: searchParams?.direction,
    lane: searchParams?.lane,
  };
  const historyDays = Number(searchParams?.days);
  const historyDaysValid = Number.isFinite(historyDays) && historyDays > 0 ? historyDays : null;
  const historyFiltered = Boolean(historyFilter.symbol || historyFilter.direction || historyFilter.lane || historyDaysValid);
  const historyCutoff = historyDaysValid ? Date.now() - historyDaysValid * 86_400_000 : null;
  const historyTrades = historyFiltered
    ? filterMT4ClosedTrades(closedTrades, historyFilter).filter(
        (t) => historyCutoff == null || new Date(t.closeTime).getTime() >= historyCutoff,
      )
    : closedTrades;
  const historyLabel = [
    historyFilter.symbol?.toUpperCase(),
    historyFilter.direction?.toUpperCase(),
    historyFilter.lane === "quarantine" ? "Q lane" : historyFilter.lane === "live" ? "live lane" : null,
    historyDaysValid ? `last ${historyDaysValid}d` : null,
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div>
      <div className="flex items-center justify-between mb-3">
        <h1 className="text-lg font-medium flex items-center gap-2">
          MT4 Signal Strategies
          {tradingState ? (
            <>
              <span className={`badge ${tradingState === "ACTIVE" ? "up" : tradingState === "HALTED" ? "down" : "warn"}`} title={`risk gate ${riskGate?.enabled ? "enabled" : "disabled"} · trading state ${tradingState}`}>
                {tradingState}
              </span>
              {!riskGate?.enabled && <span className="text-[10px] text-fg-2">gate off</span>}
            </>
          ) : (
            <span className="badge muted">state unknown</span>
          )}
        </h1>
        <span className="text-xs text-fg-2">
          {h?.time_utc ?? "—"} UTC
        </span>
      </div>

      {err && (
        <div className="card p-3 mb-3 border-down/40">
          <div className="text-down text-xs font-mono">{err}</div>
          {/* Oversight panels degrade independently of the health probe — the
              denial table below still renders its explicit empty state. */}
        </div>
      )}

      <Section title="Risk-Gate Denials (recent)">
        {denialRows.length === 0 ? (
          <div className="muted text-xs">no risk-gate denials logged</div>
        ) : (
          <>
                <div className="flex gap-4 mb-2 text-xs text-fg-2">
                  <span>{denialRows.length} denial(s) in the last 200 log rows</span>
                  <span>
                    gate:{" "}
                    <span className={riskGate?.enabled ? "text-up" : "text-warn"}>
                      {riskGate ? (riskGate.enabled ? "enabled" : "disabled") : "unknown"}
                    </span>
                  </span>
                </div>
                <table className="tight">
                  <thead>
                    <tr>
                      <th>Time</th>
                      <th>Code</th>
                      <th>Symbol</th>
                      <th>Reason</th>
                      <th>Correlation</th>
                      <th>Source</th>
                    </tr>
                  </thead>
                  <tbody>
                    {denialRows.slice(0, 20).map((d, i) => (
                      <tr key={`${d.ts}-${d.correlationId ?? i}`}>
                        <td className="muted text-xs font-mono">{(d.ts || "—").replace("T", " ").slice(0, 19)}</td>
                        <td>{KNOWN_MT4_DENIAL_CODES.has(d.denialCode)
                          ? <span className={d.denialCode === "TRADING_HALTED" || d.denialCode === "TRADING_REDUCING" ? "badge down" : "badge warn"}>{d.denialCode}</span>
                          : <span className="badge muted">{d.denialCode}?</span>}</td>
                        <td className="font-mono">{d.symbol ?? "—"}</td>
                        <td className="muted text-xs font-mono truncate max-w-[420px]" title={d.reason}>{d.reason || "—"}</td>
                        <td className="muted text-xs font-mono">{d.correlationId ?? "—"}</td>
                        <td className="muted text-xs">{d.source || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            )}
      </Section>

      {h && (
        <>
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3 mb-3">
            <div className="card p-3">
              <div className="text-xs text-fg-2 mb-1">Active Strategies</div>
              <div className="text-2xl font-mono">{h.strategies.symbols.length}</div>
              <div className="text-xs text-fg-2 mt-1">{h.strategies.symbols.join(", ")}</div>
            </div>
            <div className="card p-3">
              <div className="text-xs text-fg-2 mb-1">Bars in Store</div>
              <div className="text-2xl font-mono">{h.store.bars_total.toLocaleString()}</div>
              <div className="text-xs text-fg-2 mt-1">{h.store.series_total} series</div>
            </div>
            <div className="card p-3">
              <div className="text-xs text-fg-2 mb-1">Signals</div>
              <div className="text-2xl font-mono">{h.store.signals_total.toLocaleString()}</div>
              <div className="text-xs text-fg-2 mt-1">
                <span className="text-up">{h.store.signals_active} active</span> ·{" "}
                <span className="text-fg-1">{h.store.signals_expired} expired</span> ·{" "}
                <span className="text-fg-1">{h.store.signals_cancelled} cancelled</span>
              </div>
            </div>
            <div className="card p-3">
              <div className="text-xs text-fg-2 mb-1">Data Freshness</div>
              <div className="text-2xl font-mono">
                {h.runtime.bars?.all_symbols_fresh ? (
                  <span className="text-up">ALL FRESH</span>
                ) : (
                  <span className="text-warn">{h.runtime.bars?.stale_symbols.length ?? 0} STALE</span>
                )}
              </div>
              <div className="text-xs text-fg-2 mt-1">
                stale: {h.runtime.bars?.stale_symbols.join(", ") || "none"}
              </div>
            </div>
          </div>

          {pnl?.available && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mb-3">
              <EquityCurve
                title="Equity Curve — cumulative realized P&L (30d)"
                series={cumulative(pnl.byDay30d.map((d) => d.net))}
                summary={
                  <span className="flex flex-wrap gap-x-3 gap-y-1 text-fg-2">
                    <span>30d: <span className={(pnl.total30d ?? 0) >= 0 ? "up" : "down"}>{fmtPnl(pnl.total30d)}</span></span>
                    <span>7d: <span className={(pnl.total7d ?? 0) >= 0 ? "up" : "down"}>{fmtPnl(pnl.total7d)}</span></span>
                    {pnl.count30d != null && <span>{pnl.count30d} trades</span>}
                    {pnl.winRate30d != null && <span>WR {(pnl.winRate30d * 100).toFixed(0)}%</span>}
                  </span>
                }
                footnote="Cumulative realized P&L from closed signal-api positions (profit + commission + swap), USD. Matches the Overview rollup."
              />
              {forwardSummary && (
                <EquityCurve
                  title="Equity Curve — cumulative realized P&L (90d)"
                  series={cumulative(forwardSummary.byDay90d.map((d) => d.net))}
                  summary={
                    <span className="flex flex-wrap gap-x-3 gap-y-1 text-fg-2">
                      <span>90d: <span className={forwardSummary.w90d.net >= 0 ? "up" : "down"}>{fmtPnl(forwardSummary.w90d.net)}</span></span>
                      <span>all: <span className={forwardSummary.allTime.net >= 0 ? "up" : "down"}>{fmtPnl(forwardSummary.allTime.net)}</span></span>
                      <span>{forwardSummary.w90d.trades} trades</span>
                      {forwardSummary.w90d.pf != null && <span>PF {forwardSummary.w90d.pf.toFixed(2)}</span>}
                      <span>maxDD {fmtPnl(-forwardSummary.w90d.maxDD)}</span>
                    </span>
                  }
                  footnote="90-day forward-test trajectory (live + quarantine lanes) so longer-window drawdowns stay visible alongside 30d."
                />
              )}
            </div>
          )}

          {forwardSummary && (
            <Section title="Forward-Test Performance by Symbol & Direction (30d vs 90d)">
              <MT4ForwardBreakdown summary={forwardSummary} />
            </Section>
          )}

          {h.runtime.bars && (
          <Section title="Bar Feed (per symbol)">
            <table className="tight">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Feed</th>
                  <th>Last bar (UTC)</th>
                  <th>Age (s)</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(h.runtime.bars.symbols).map(([sym, b]) => (
                  <tr key={sym}>
                    <td className="font-mono">{sym}</td>
                    <td className="muted text-xs">{b.feed_id}</td>
                    <td className="muted">{b.latest_open_time}</td>
                    <td className="num">{b.age_seconds}</td>
                    <td>{b.stale ? <span className="badge warn">stale</span> : <span className="badge up">fresh</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Section>
          )}

          <Section title="Social Sentiment (per strategy)">
            <table className="tight">
              <thead>
                <tr>
                  <th>Strategy</th>
                  <th>Source</th>
                  <th className="text-right">SVC</th>
                  <th className="text-right">Polarity</th>
                  <th className="text-right">Vol vs 20d</th>
                  <th className="text-right">Msgs</th>
                  <th>Read</th>
                </tr>
              </thead>
              <tbody>
                {MT4_INSTRUMENTS.map(({ mt4, st }) => {
                  const t = socialMap.get(st);
                  return (
                    <tr key={mt4}>
                      <td className="font-mono">{mt4}</td>
                      <td className="muted text-xs">{st}</td>
                      <td className={`num ${t && (t.svc ?? 0) > 0 ? "up" : t && (t.svc ?? 0) < 0 ? "down" : "muted"}`}>
                        {t ? `${(t.svc ?? 0) > 0 ? "+" : ""}${(t.svc ?? 0).toFixed(3)}` : "—"}
                      </td>
                      <td className={`num ${t ? (t.polarity != null && t.polarity > 0.15 ? "up" : t.polarity != null && t.polarity < -0.15 ? "down" : "") : "muted"}`}>
                        {t && t.polarity != null ? `${t.polarity > 0 ? "+" : ""}${t.polarity.toFixed(2)}` : "—"}
                      </td>
                      <td className={`num ${t && t.spike ? "warn" : "muted"}`}>
                        {t && t.volumeChange != null ? `${t.volumeChange > 0 ? "+" : ""}${(t.volumeChange * 100).toFixed(0)}%` : "—"}
                      </td>
                      <td className={`num ${t ? "" : "muted"}`}>{t ? t.msgs : "—"}</td>
                      <td className="text-xs">
                        {t ? (
                          <a href={`/social?ticker=${st}`} className="hover:underline">
                            {t.spike && (t.svc ?? 0) > 0 ? "momentum confirm / long bias"
                              : t.spike && (t.svc ?? 0) < 0 ? "negative spike / short or oversold watch"
                              : t.crowd ? "crowded — fade risk"
                              : "neutral / no spike"}
                            {t.spike && <span className="badge warn ml-1">spike</span>}
                            {t.crowd && <span className="badge down ml-1">crowd</span>}
                          </a>
                        ) : (
                          <span className="muted">not tracked</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <div className="px-3 py-2 border-t border-line-1 text-xs muted">
              SVC = sentiment polarity × volume change vs 20-day baseline. Spike (≥3× vol) + polarity = tradable short-horizon read; crowd = fade risk. Source: StockTwits, updated every 30 min during US hours.
            </div>
          </Section>

          <Section title="Social-Triggered Trades">
            <SocialTradesPanel state={tradeState} />
          </Section>

          <Section title="Symbol Specs">
            <table className="tight">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Digits</th>
                  <th>Tick Size</th>
                  <th>Tick Value</th>
                  <th>Min SL (i_min_sl)</th>
                  <th>Notes</th>
                </tr>
              </thead>
              <tbody>
                {specs.status === "fulfilled"
                  ? specs.value.filter(Boolean).map((s: any) => {
                      // D24 fix: broker spec is nested under s.spec (not the top level)
                      const sp = s.spec ?? s;
                      return (
                        <tr key={s.symbol}>
                          <td className="font-mono">{s.symbol}</td>
                          <td className="num">{sp.digits ?? "—"}</td>
                          <td className="num">{sp.tick_size != null ? sp.tick_size : "—"}</td>
                          <td className="num">{sp.tick_value != null ? sp.tick_value : "—"}</td>
                          <td className="num">{sp.i_min_sl ?? "—"}</td>
                          <td className="muted text-xs">{s.notes ?? ""}</td>
                        </tr>
                      );
                    })
                  : <tr><td colSpan={6} className="muted">unavailable</td></tr>}
              </tbody>
            </table>
          </Section>

          <Section title="Signal → Execution Reconciliation (last 50)">
            {recon.status === "fulfilled" ? (
              <ReconTable recon={recon.value} />
            ) : (
              <div className="text-down text-xs font-mono">{String((recon as any).reason?.message ?? "unavailable")}</div>
            )}
          </Section>

          <Section title="Trade History (paired)" id="trade-history">
            {mt4pos.status === "fulfilled" && mt4pos.value ? (
              <MT4HistoryTable trades={historyTrades} filtered={historyFiltered} filterLabel={historyLabel} />
            ) : (
              <div className="text-down text-xs font-mono">unavailable</div>
            )}
          </Section>

          <Section title="Open Positions (floating)">
            {mt4pos.status === "fulfilled" && mt4pos.value ? (
              <MT4OpenTable positions={buildMT4OpenPositions((mt4pos.value as any)?.positions ?? [])} />
            ) : (
              <div className="text-down text-xs font-mono">unavailable</div>
            )}
          </Section>

          <Section title="Recent Signals (latest 30)">
            {signals.status === "fulfilled" ? (
              <SignalsTable signals={signals.value} />
            ) : (
              <div className="text-down text-xs font-mono">{String((signals as any).reason?.message ?? "unavailable")}</div>
            )}
          </Section>

          <Section title="Agent Runtime">
            <table className="tight">
              <thead>
                <tr>
                  <th>Agent</th>
                  <th>EA ID</th>
                  <th>EA Version</th>
                  <th>Last log (UTC)</th>
                  <th>Age (s)</th>
                  <th>Level</th>
                  <th>Message</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(h.runtime.agents).map(([name, a]) => (
                  <tr key={name}>
                    <td className="font-mono">{name}</td>
                    <td className="muted text-xs">{a.ea_id}</td>
                    <td className="muted text-xs font-mono">{a.ea_version ? `v${a.ea_version}` : "—"}</td>
                    <td className="muted">{a.last_log_at}</td>
                    <td className="num">{a.age_seconds}</td>
                    <td>{a.level === "WARN" || a.level === "ERROR" ? <span className="badge warn">{a.level}</span> : <span className="badge muted">{a.level}</span>}</td>
                    <td className="muted text-xs font-mono truncate max-w-[600px]">{a.message}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Section>
        </>
      )}
    </div>
  );
}

function Section({ title, id, children }: { title: string; id?: string; children: React.ReactNode }) {
  return (
    <div id={id} className="card mb-3">
      <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">{title}</div>
      <div className="p-3">{children}</div>
    </div>
  );
}

function SignalsTable({ signals }: { signals: any }) {
  const arr: any[] = signals?.signals ?? signals?.data ?? signals?.items ?? (Array.isArray(signals) ? signals : []);
  if (arr.length === 0) return <div className="muted text-xs">no signals</div>;
  return (
    <table className="tight">
      <thead>
        <tr>
          <th>ID</th>
          <th>Symbol</th>
          <th>TF</th>
          <th>Strategy</th>
          <th>Direction</th>
          <th>Created</th>
          <th>Status</th>
        </tr>
      </thead>
      <tbody>
        {arr.map((s: any, i: number) => (
          <tr key={s.id ?? s.signal_id ?? i}>
            <td className="muted text-xs font-mono">{s.id ?? s.signal_id ?? "—"}</td>
            <td className="font-mono">{s.symbol}</td>
            <td className="muted">{s.timeframe ?? "—"}</td>
            <td className="muted text-xs">{s.strategy_id ?? "—"}</td>
            <td className={s.direction === "BUY" ? "up" : s.direction === "SELL" ? "down" : ""}>{s.direction ?? "—"}</td>
            <td className="muted text-xs">{s.created_at ?? s.published_at ?? "—"}</td>
            <td>{statusBadge(s.status)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function fmtPnl(n: number | null | undefined): string {
  if (n == null || !isFinite(n)) return "—";
  return `${n < 0 ? "-" : ""}$${Math.abs(n).toLocaleString(undefined, { maximumFractionDigits: 2, minimumFractionDigits: 2 })}`;
}

function MT4ForwardBreakdown({ summary }: { summary: MT4ForwardSummary }) {
  const { w7d, w30d, w90d, allTime, byStrategy } = summary;
  return (
    <>
      <div className="flex flex-wrap gap-x-5 gap-y-1 mb-2 text-xs text-fg-2 font-mono">
        <span>7d: <span className={w7d.net >= 0 ? "up" : "down"}>{fmtPnl(w7d.net)}</span> ({w7d.trades}tr · PF {w7d.pf != null ? w7d.pf.toFixed(2) : "—"})</span>
        <span>30d: <span className={w30d.net >= 0 ? "up" : "down"}>{fmtPnl(w30d.net)}</span> (live {fmtPnl(w30d.liveNet)} / Q {fmtPnl(w30d.quarantineNet)} · DD {fmtPnl(-w30d.maxDD)})</span>
        <span>90d: <span className={w90d.net >= 0 ? "up" : "down"}>{fmtPnl(w90d.net)}</span> (live {fmtPnl(w90d.liveNet)} / Q {fmtPnl(w90d.quarantineNet)} · DD {fmtPnl(-w90d.maxDD)})</span>
        <span>All: <span className={allTime.net >= 0 ? "up" : "down"}>{fmtPnl(allTime.net)}</span> ({allTime.trades}tr)</span>
      </div>
      <table className="tight">
        <thead>
          <tr>
            <th>Symbol</th>
            <th>Dir</th>
            <th>Lane</th>
            <th className="text-right">30d Tr</th>
            <th className="text-right">30d WR</th>
            <th className="text-right">30d PF</th>
            <th className="text-right">30d Net</th>
            <th className="text-right">90d Tr</th>
            <th className="text-right">90d WR</th>
            <th className="text-right">90d PF</th>
            <th className="text-right">90d Net</th>
            <th className="text-right">90d DD</th>
            <th>Verify</th>
          </tr>
        </thead>
        <tbody>
          {byStrategy.map((r) => (
            <tr key={r.key}>
              <td className="font-mono">{r.symbol}</td>
              <td className={r.direction === "LONG" || r.direction === "BUY" ? "up" : "down"}>{r.direction || "—"}</td>
              <td>{r.lane === "quarantine" ? <span className="badge warn">Q</span> : <span className="muted text-xs">live</span>}</td>
              <td className="num">{r.stats30d.trades}</td>
              <td className="num">{r.stats30d.winRate != null ? `${(r.stats30d.winRate * 100).toFixed(0)}%` : "—"}</td>
              <td className="num">{r.stats30d.pf != null ? r.stats30d.pf.toFixed(2) : "—"}</td>
              <td className={`num ${r.stats30d.net >= 0 ? "up" : "down"}`}>{fmtPnl(r.stats30d.net)}</td>
              <td className="num">{r.stats90d.trades}</td>
              <td className="num">{r.stats90d.winRate != null ? `${(r.stats90d.winRate * 100).toFixed(0)}%` : "—"}</td>
              <td className="num">{r.stats90d.pf != null ? r.stats90d.pf.toFixed(2) : "—"}</td>
              <td className={`num ${r.stats90d.net >= 0 ? "up" : "down"}`}>{fmtPnl(r.stats90d.net)}</td>
              <td className="num muted">{fmtPnl(-r.stats90d.maxDD)}</td>
              <td className="text-xs whitespace-nowrap">
                <a
                  className="hover:underline"
                  href={`?symbol=${encodeURIComponent(r.symbol)}&direction=${encodeURIComponent(r.direction)}&lane=${r.lane}&days=30#trade-history`}
                  title="List the 30d closed trades behind this row"
                >
                  30d
                </a>
                {" / "}
                <a
                  className="hover:underline"
                  href={`?symbol=${encodeURIComponent(r.symbol)}&direction=${encodeURIComponent(r.direction)}&lane=${r.lane}&days=90#trade-history`}
                  title="List the 90d closed trades behind this row"
                >
                  90d
                </a>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="text-xs muted mt-1">
        Source: signal-api positions from demo account <span className="font-mono">executor-11646892</span>.
        &quot;live&quot; = main lane (magic 26032601), Q = quarantine lane (26032602) — neither is a real-money account.
        Use verify 30d / 90d to list the trades behind a window; the default history view is capped at the newest 50.
      </div>
    </>
  );
}

function statusBadge(s: string) {
  if (!s) return <span className="badge muted">—</span>;
  const u = s.toUpperCase();
  if (u === "ACTIVE" || u === "OPEN") return <span className="badge up">{u}</span>;
  if (u === "EXPIRED" || u === "CANCELLED" || u === "CONSUMED") return <span className="badge muted">{u}</span>;
  if (u === "ERROR" || u === "REJECTED") return <span className="badge down">{u}</span>;
  return <span className="badge muted">{u}</span>;
}

function MT4HistoryTable({ trades, filtered = false, filterLabel }: { trades: import("@/lib/mt4").MT4ClosedTrade[]; filtered?: boolean; filterLabel?: string }) {
  if (trades.length === 0) return (
    <div className="muted text-xs">
      {filtered ? <>no closed trades match this filter · <a href="/mt4-signals#trade-history" className="hover:underline">clear filter</a></> : "no closed trades"}
    </div>
  );
  const shown = filtered ? trades : trades.slice(0, 50);
  const wins = trades.filter((t) => t.net > 0).length;
  const net = trades.reduce((a, t) => a + t.net, 0);
  return (
    <>
      <div className="flex flex-wrap gap-4 mb-2 text-xs text-fg-2">
        <span>
          {filtered ? `all ${trades.length} matching ${filterLabel ?? ""}` : `newest 50 of ${trades.length} closed`}
        </span>
        <span>{wins}W/{trades.length - wins}L{filtered ? "" : " all-time"}</span>
        <span className={net >= 0 ? "up" : "down"}>net {net >= 0 ? "+" : ""}${net.toFixed(2)}{filtered ? "" : " all-time"}</span>
        {filtered && <a href="/mt4-signals#trade-history" className="hover:underline">clear filter</a>}
      </div>
      <table className="tight">
        <thead>
          <tr>
            <th>Ticket</th>
            <th>Symbol</th>
            <th>Dir</th>
            <th className="text-right">Lots</th>
            <th>Opened</th>
            <th className="text-right">Entry</th>
            <th>Closed</th>
            <th className="text-right">Exit</th>
            <th className="text-right">Net P&amp;L</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((t) => (
            <tr key={t.ticket}>
              <td className="muted text-xs font-mono">{t.ticket}</td>
              <td className="font-mono">{t.symbol}</td>
              <td className={t.direction === "LONG" || t.direction === "BUY" ? "up" : "down"}>{t.direction || "—"}</td>
              <td className="num">{t.lots}</td>
              <td className="muted text-xs font-mono">{t.openTime?.replace("T", " ").slice(0, 19) ?? "—"}</td>
              <td className="num" title="pre-v2.09 rows have no open price — shown as —, never 0">{t.openPrice != null ? t.openPrice : "—"}</td>
              <td className="muted text-xs font-mono">{t.closeTime?.replace("T", " ").slice(0, 19) ?? "—"}</td>
              <td className="num">{t.closePrice != null ? t.closePrice : "—"}</td>
              <td className={`num ${t.net >= 0 ? "up" : "down"}`}>{t.net >= 0 ? "+" : ""}${t.net.toFixed(2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="text-xs muted mt-1">Net = profit + commission + swap, per closed ticket.</div>
    </>
  );
}

function MT4OpenTable({ positions }: { positions: import("@/lib/mt4").MT4OpenPosition[] }) {
  if (positions.length === 0) return <div className="muted text-xs">no open positions</div>;
  const floating = positions.reduce((a, p) => a + p.floating, 0);
  return (
    <>
      <div className="flex gap-4 mb-2 text-xs text-fg-2">
        <span>{positions.length} open</span>
        <span className={floating >= 0 ? "up" : "down"}>floating {floating >= 0 ? "+" : ""}${floating.toFixed(2)}</span>
      </div>
      <table className="tight">
        <thead>
          <tr>
            <th>Ticket</th>
            <th>Symbol</th>
            <th>Dir</th>
            <th className="text-right">Lots</th>
            <th>Opened</th>
            <th className="text-right">Entry</th>
            <th className="text-right">Floating</th>
          </tr>
        </thead>
        <tbody>
          {positions.map((p) => (
            <tr key={p.ticket}>
              <td className="muted text-xs font-mono">{p.ticket}</td>
              <td className="font-mono">{p.symbol}</td>
              <td className={p.direction === "LONG" || p.direction === "BUY" ? "up" : "down"}>{p.direction || "—"}</td>
              <td className="num">{p.lots}</td>
              <td className="muted text-xs font-mono">{p.openTime?.replace("T", " ").slice(0, 19) ?? "—"}</td>
              <td className="num">{p.openPrice != null ? p.openPrice : "—"}</td>
              <td className={`num ${p.floating >= 0 ? "up" : "down"}`}>{p.floating >= 0 ? "+" : ""}${p.floating.toFixed(2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="text-xs muted mt-1">Floating = EA-reported profit + commission + swap.</div>
    </>
  );
}

function ReconTable({ recon }: { recon: any }) {
  const rows: any[] = recon?.rows ?? [];
  const summary = recon?.summary ?? { executed: 0, missed: 0, pending: 0, total: 0 };
  if (rows.length === 0) return <div className="muted text-xs">no signals</div>;
  const qCount = rows.filter((r: any) => r.lane === "quarantine").length;
  return (
    <>
      <div className="flex gap-4 mb-2 text-xs">
        <span className="up">✓ {summary.executed} executed</span>
        <span className="down">✗ {summary.missed} missed/expired</span>
        <span className="text-fg-2">⊘ {summary.cancelled ?? 0} cancelled/n-a</span>
        <span className="text-fg-2">○ {summary.pending} pending</span>
        <span className="text-fg-2">/ {summary.total} total</span>
        {qCount > 0 && <span className="badge warn">Q {qCount} quarantine</span>}
        <span className="text-fg-2">
          exec rate: {summary.executed + summary.missed > 0
            ? ((summary.executed / (summary.executed + summary.missed)) * 100).toFixed(0) + "%"
            : "n/a"}
        </span>
      </div>
      <table className="tight">
        <thead>
          <tr>
            <th>Signal ID</th>
            <th>Symbol</th>
            <th>Dir</th>
            <th>Lane</th>
            <th>Signal Time</th>
            <th>Status</th>
            <th>Outcome</th>
            <th>Ticket</th>
            <th>Lots</th>
            <th>Profit</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={r.signalId ?? i}>
              <td className="muted text-xs font-mono">{r.signalId?.slice(-12) ?? "—"}</td>
              <td className="font-mono">{r.symbol}</td>
              <td className={r.direction === "BUY" ? "up" : r.direction === "SELL" ? "down" : ""}>{r.direction ?? "—"}</td>
              <td>{r.lane === "quarantine" ? <span className="badge warn">Q</span> : <span className="muted text-xs">live</span>}</td>
              <td className="muted text-xs">{r.signalTime?.slice(0, 16).replace("T", " ") ?? "—"}</td>
              <td>{statusBadge(r.status)}</td>
              <td>
                {r.outcome === "executed" ? <span className="badge up">EXEC</span>
                  : r.outcome === "missed" ? <span className="badge down">MISS</span>
                  : r.outcome === "cancelled" ? <span className="badge muted">CANC</span>
                  : r.outcome === "pending" ? <span className="badge warn">PEND</span>
                  : <span className="badge muted">—</span>}
              </td>
              <td className="muted text-xs font-mono">{r.orderTicket ?? "—"}</td>
              <td className="num">{r.lots ?? "—"}</td>
              <td className={`num ${r.profit != null ? (r.profit >= 0 ? "up" : "down") : ""}`}>
                {r.profit != null ? `$${r.profit.toFixed(2)}` : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
