import { getHSISummary, getHSIPositions, getHSIIVHistory, getHSINewsSentiment, getHSIStrategyPnL, getHSICurrentIVPct, getHSIJournalRows, extractExitQualityEvents, getHSIExploreBudget, getHSIPairedTrades } from "@/lib/hsi";
import { getHSIPnl } from "@/lib/pnl";
import { cumulative } from "@/lib/equity";
import { EquityCurve } from "@/components/EquityCurve";
import { getHsiSocialSummary } from "@/lib/hsi-social";
import { getMiroFishLatest, getMiroFishHistory } from "@/lib/mirofish";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export default async function HSIOptionsPage() {
  const [summary, positions, iv, sentiment, hsiSocial, strategyPnl, ivPct, mfLatest, mfHistory, journalRows, budget, hsipnl, paired] = await Promise.allSettled([
    getHSISummary(),
    getHSIPositions(),
    getHSIIVHistory(50),
    getHSINewsSentiment(30),
    getHsiSocialSummary(),
    getHSIStrategyPnL(),
    getHSICurrentIVPct(),
    getMiroFishLatest(),
    getMiroFishHistory(14),
    getHSIJournalRows(14),
    getHSIExploreBudget(),
    getHSIPnl(),
    getHSIPairedTrades(50),
  ]);

  const s = summary.status === "fulfilled" ? summary.value : null;
  const sumErr = summary.status === "rejected" ? String((summary as any).reason?.message) : null;
  const hsiPnl = hsipnl.status === "fulfilled" ? hsipnl.value : null;
  const overallPnl = strategyPnl.status === "fulfilled" ? strategyPnl.value.totalRealized : null;
  const currentIvPct = ivPct.status === "fulfilled" ? ivPct.value : null;
  // Exit-quality events (E1/A3): throttle blocks + giveback closes from the
  // journal's kind=monitor rows. Extraction is a pure transform of the fetched
  // rows — it can only fail if the fetch itself failed.
  const exitQuality = journalRows.status === "fulfilled" ? extractExitQualityEvents(journalRows.value) : [];

  return (
    <div>
      {sumErr && (
        <div className="card p-3 mb-3 border-down/40">
          <div className="text-down text-xs font-mono">{sumErr}</div>
        </div>
      )}

      {s && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-3">
          <Stat label="Trade files (7d)" value={String(s.tradeFilesLast7d)} />
          <Stat label="Open positions" value={String(s.openPositions)} />
          <Stat label="Total fills (30d)" value={String(s.totalTrades30d)} />
          <Stat label="Net PnL (7d)" value={s.netPnl7d != null ? fmtHkd(s.netPnl7d) : "—"} valueClass={s.netPnl7d == null ? "" : s.netPnl7d >= 0 ? "up" : "down"} />
          <Stat label="Net PnL (30d)" value={s.netPnl30d != null ? fmtHkd(s.netPnl30d) : "—"} valueClass={s.netPnl30d == null ? "" : s.netPnl30d >= 0 ? "up" : "down"} />
          <Stat label="Net PnL (overall)" value={overallPnl != null ? fmtHkd(overallPnl) : "—"} valueClass={overallPnl == null ? "" : overallPnl >= 0 ? "up" : "down"} />
          <Stat label="s1 control fills (30d)" value={String(s.s1Fills30d)} valueClass={s.s1Fills30d === 0 ? "warn" : ""} />
          <Stat label="s5 explore fills (30d)" value={`${s.s5Fills30d} (P${s.s5PutFills30d}/C${s.s5CallFills30d})`} />
          <Stat label="Fired signals (30d)" value={String(s.firedSignals30d)} />
          <Stat label="Last s1 fill" value={s.lastS1FillDate ?? "none in 30d"} valueClass={s.lastS1FillDate ? "" : "warn"} />
        </div>
      )}

      {hsiPnl?.available && (
        <EquityCurve
          title="Equity Curve — cumulative realized P&L (30d)"
          series={cumulative(hsiPnl.byDay30d.map((d) => d.net))}
          summary={
            <span className="flex flex-wrap gap-x-3 gap-y-1 text-fg-2">
              <span>30d: <span className={(hsiPnl.total30d ?? 0) >= 0 ? "up" : "down"}>{fmtHkd(hsiPnl.total30d)}</span></span>
              <span>7d: <span className={(hsiPnl.total7d ?? 0) >= 0 ? "up" : "down"}>{fmtHkd(hsiPnl.total7d)}</span></span>
              {hsiPnl.count30d != null && <span>{hsiPnl.count30d} closes</span>}
              {hsiPnl.winRate30d != null && <span>WR {(hsiPnl.winRate30d * 100).toFixed(0)}%</span>}
            </span>
          }
          footnote="Cumulative realized P&L from journaled closes (realized_pnl_hkd), HKD. Matches the Overview rollup."
        />
      )}

      {budget.status === "fulfilled" && budget.value && (
        <div className="card px-3 py-2 mb-3 text-xs muted">
          Explore budget (watcher):{" "}
          <span className="font-mono text-fg-1">{budget.value.maxPerDay}/day · gap {budget.value.minGapMinutes}m</span>
          {budget.value.updatedAt && (
            <span className="font-mono"> · {budget.value.updatedAt.replace("T", " ").slice(0, 16)}Z</span>
          )}
          {budget.value.reason && <span> · {budget.value.reason}</span>}
        </div>
      )}

      <Section title="Strategy P&L (per-sleeve attribution)">
        {strategyPnl.status === "fulfilled" ? (
          <StrategyPnlCard result={strategyPnl.value} currentIvPct={currentIvPct} />
        ) : <div className="text-down text-xs font-mono">{String((strategyPnl as any).reason?.message)}</div>}
      </Section>

      <Section title="Exit Quality (last 14 days)">
        {exitQuality.length === 0 ? (
          <div className="muted text-xs">No exit-quality events in the last 14 days.</div>
        ) : (
          <table className="tight">
            <thead>
              <tr>
                <th>Time</th>
                <th>Event</th>
                <th>Reason</th>
                <th>Symbol</th>
                <th>Sleeve</th>
                <th className="text-right">Peak Gain</th>
                <th className="text-right">Giveback</th>
                <th className="text-right">Realized</th>
              </tr>
            </thead>
            <tbody>
              {exitQuality.map((e, i) => {
                const isGiveback = e.kind === "giveback_close";
                return (
                  <tr key={`${e.ts}-${i}`}>
                    <td className="muted text-xs font-mono">{e.ts.replace("T", " ").slice(0, 19)}</td>
                    <td>{isGiveback
                      ? <span className={e.eventCode.startsWith("BYPASS") ? "badge warn" : "badge up"}>{e.eventCode}</span>
                      : <span className="badge warn">{e.eventCode}</span>}</td>
                    <td className="muted text-xs font-mono">{e.reasonCode}</td>
                    <td className="font-mono">{e.code ?? "—"}</td>
                    <td className="muted text-xs">{e.strategyId ?? "—"}</td>
                    <td className="num">{e.peakGainPct != null ? `${(e.peakGainPct * 100).toFixed(1)}%` : "—"}</td>
                    <td className={`num ${isGiveback && e.givebackPct != null && e.givebackPct >= 0.4 ? "down" : ""}`}>
                      {e.givebackPct != null ? `${(e.givebackPct * 100).toFixed(0)}%` : "—"}
                    </td>
                    <td className={`num ${e.realizedPnlHkd != null ? (e.realizedPnlHkd >= 0 ? "up" : "down") : ""}`}>
                      {e.realizedPnlHkd != null ? `$${e.realizedPnlHkd.toFixed(2)}` : "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Section>

      <Section title="Open Positions">
        {positions.status === "fulfilled" ? (
          positions.value.length === 0 ? <div className="muted text-xs">no open positions</div> : (
            <table className="tight">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Symbol</th>
                  <th>Side</th>
                  <th>Qty</th>
                  <th>Entry</th>
                  <th>Mark</th>
                  <th>PnL</th>
                  <th>Opened</th>
                  <th>Expiry</th>
                </tr>
              </thead>
              <tbody>
                {positions.value.map(({ id, data }) => {
                  const pnl = Number(data.pnl ?? data.unrealized_pnl ?? 0);
                  return (
                    <tr key={id}>
                      <td className="muted text-xs font-mono">{id}</td>
                      <td className="font-mono">{data.symbol ?? "—"}</td>
                      <td className={data.side === "BUY" || data.side === "LONG" ? "up" : "down"}>{data.side ?? "—"}</td>
                      <td className="num">{data.qty ?? data.quantity ?? "—"}</td>
                      <td className="num">{data.entry_price ?? "—"}</td>
                      <td className="num">{data.mark ?? data.last_price ?? "—"}</td>
                      <td className={`num ${pnl >= 0 ? "up" : "down"}`}>{isFinite(pnl) ? pnl.toFixed(2) : "—"}</td>
                      <td className="muted text-xs font-mono">{String(data.opened_at ?? "").replace("T", " ").slice(0, 19) || "—"}</td>
                      <td className="muted">{data.expiry ?? "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )
        ) : <div className="text-down text-xs font-mono">{String((positions as any).reason?.message)}</div>}
      </Section>

      <Section title="Trade History (paired)">
        {paired.status === "fulfilled" ? (
          paired.value.length === 0 ? <div className="muted text-xs">no closed trades</div> : (
            <table className="tight">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Sleeve</th>
                  <th>Side</th>
                  <th>Entry time</th>
                  <th className="text-right">Entry</th>
                  <th>Exit time</th>
                  <th className="text-right">Exit</th>
                  <th className="text-right">Qty</th>
                  <th className="text-right">Profit</th>
                  <th>Exit reason</th>
                </tr>
              </thead>
              <tbody>
                {paired.value.map((o) => (
                  <tr key={`${o.code}-${o.orderId ?? o.closeDate}`}>
                    <td className="font-mono text-xs">{o.code}</td>
                    <td className="text-xs">{o.strategyId === "s5_explore" ? <span className="badge warn">s5</span> : <span className="muted font-mono">s1</span>}</td>
                    <td className={o.direction === "PUT" ? "down" : "up"}>{o.direction || "—"}</td>
                    <td className="muted text-xs font-mono">{(o.entryTs || "").replace("T", " ").slice(0, 19) || "—"}</td>
                    <td className="num">{o.entry > 0 ? o.entry.toFixed(0) : "—"}</td>
                    <td className="muted text-xs font-mono">{(o.exitTs || o.closeDate || "").replace("T", " ").slice(0, 19) || "—"}</td>
                    <td className="num">{o.exit > 0 ? o.exit.toFixed(0) : "—"}</td>
                    <td className="num">{o.qty}</td>
                    <td className={`num ${o.pnl > 0 ? "up" : o.pnl < 0 ? "down" : ""}`}>{o.pnl !== 0 ? `${o.pnl > 0 ? "+" : ""}${o.pnl.toFixed(0)}` : "—"}</td>
                    <td className="muted text-xs font-mono">{o.expired ? <span className="badge down">EXPIRED</span> : o.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )
        ) : <div className="text-down text-xs font-mono">{String((paired as any).reason?.message)}</div>}
      </Section>

      <Section title="Implied Volatility (last 50)">
        {iv.status === "fulfilled" ? <IvTable rows={iv.value} /> : <div className="text-down text-xs font-mono">{String((iv as any).reason?.message)}</div>}
      </Section>

      <Section title="News Sentiment (last 30)">
        {sentiment.status === "fulfilled" ? <SentimentTable rows={sentiment.value} /> : <div className="text-down text-xs font-mono">{String((sentiment as any).reason?.message)}</div>}
      </Section>

      <Section title="MiroFish Rehearsal — paper decision gate">
        {mfLatest.status === "fulfilled" ? (
          <MiroFishCard latest={mfLatest.value} history={mfHistory.status === "fulfilled" ? mfHistory.value : []} />
        ) : <div className="text-down text-xs font-mono">{String((mfLatest as any).reason?.message)}</div>}
      </Section>

      <Section title="Social Sentiment — HK boards (guba lexicon)">
        {hsiSocial.status === "fulfilled" && hsiSocial.value ? (
          <div>
            <div className="muted text-xs mb-2">
              {hsiSocial.value.meta.sources.join(", ")} · {hsiSocial.value.tickers.length} tickers · asOf{" "}
              {hsiSocial.value.asOf ? hsiSocial.value.asOf.replace("T", " ").slice(0, 16) : "—"} · polarity = (bull−bear)/msgs, SVC = polarity × (volChange − 1)
            </div>
            <HsiSocialTable tickers={hsiSocial.value.tickers} />
          </div>
        ) : hsiSocial.status === "fulfilled" ? (
          <div className="muted text-xs">no social data yet (collector not deployed — cron: pull-hsi-social.py)</div>
        ) : (
          <div className="text-down text-xs font-mono">{String((hsiSocial as any).reason?.message)}</div>
        )}
      </Section>
    </div>
  );
}

function fmtHkd(n: number | null | undefined): string {
  if (n == null || !isFinite(n)) return "—";
  return `${n < 0 ? "-" : ""}HK$${Math.abs(n).toLocaleString(undefined, { maximumFractionDigits: 2, minimumFractionDigits: 2 })}`;
}

function Stat({ label, value, valueClass = "" }: { label: string; value: string; valueClass?: string }) {
  return (
    <div className="card p-3">
      <div className="text-xs text-fg-2 mb-1">{label}</div>
      <div className={`text-xl font-mono ${valueClass}`}>{value}</div>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="card mb-3">
      <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">{title}</div>
      <div className="p-3">{children}</div>
    </div>
  );
}

function StrategyPnlCard({ result, currentIvPct }: { result: any; currentIvPct: number | null }) {
  const { strategies, totalRealized, totalExpired } = result;
  if (!strategies.length) return <div className="muted text-xs">no journal data yet</div>;
  const totalNet = totalRealized;
  return (
    <div>
      {currentIvPct != null && (
        <div className="mb-3 text-sm">
          <span className="text-fg-2">Live IV percentile: </span>
          <span className={`font-mono font-bold ${currentIvPct >= 0.75 ? "text-down" : currentIvPct >= 0.60 ? "text-warn" : "text-up"}`}>
            {(currentIvPct * 100).toFixed(0)}%
          </span>
          {currentIvPct >= 0.75 && <span className="muted text-xs ml-2">(IV_EXTREME — v07v gate blocks new entries)</span>}
          {currentIvPct >= 0.60 && currentIvPct < 0.75 && <span className="muted text-xs ml-2">(elevated — entries half-sized)</span>}
        </div>
      )}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3">
        {strategies.map((st: any) => (
          <div key={st.strategyId} className="card p-3 border-line-1">
            <div className="text-xs text-fg-2 mb-1 font-mono">{st.strategyId}</div>
            <div className={`text-xl font-mono ${st.realized >= 0 ? "text-up" : "text-down"}`}>
              {st.realized >= 0 ? "+" : ""}{st.realized.toFixed(0)} HKD
            </div>
            {st.trades === 0 ? (
              <div className="text-xs text-fg-2 mt-1 muted">
                0 trades · no paper trades yet (zero-history)
              </div>
            ) : (
              <>
                <div className="text-xs text-fg-2 mt-1">
                  {st.trades} trades · {st.wins}W/{st.losses}L · WR {(st.winRate * 100).toFixed(0)}%
                </div>
                <div className="text-xs muted">
                  avg win {st.avgWin.toFixed(0)} · avg loss {st.avgLoss.toFixed(0)}
                </div>
                {st.trades > 0 && (
                  <div className="text-xs muted font-mono">
                    {st.contracts} contracts · {st.perContract >= 0 ? "+" : ""}{st.perContract.toFixed(1)}/contract
                  </div>
                )}
                {(st.putTrades > 0 || st.callTrades > 0) && (
                  <div className="text-xs muted">
                    PUT {st.putTrades} ({st.putRealized >= 0 ? "+" : ""}{st.putRealized.toFixed(0)}) · CALL {st.callTrades} ({st.callRealized >= 0 ? "+" : ""}{st.callRealized.toFixed(0)})
                  </div>
                )}
                {st.exitMix && Object.keys(st.exitMix).length > 0 && (
                  <div className="text-xs muted font-mono">
                    {Object.entries(st.exitMix).map(([k, v]) => `${String(k).replace(/^CLOSE_/, "")} ${v}`).join(" · ")}
                  </div>
                )}
              </>
            )}
          </div>
        ))}
        <div className="card p-3 border-line-1">
          <div className="text-xs text-fg-2 mb-1 font-mono">TOTAL REALIZED</div>
          <div className={`text-xl font-mono ${totalNet >= 0 ? "text-up" : "text-down"}`}>
            {totalNet >= 0 ? "+" : ""}{totalNet.toFixed(0)} HKD
          </div>
          {totalExpired < 0 && (
            <div className="text-xs text-down mt-1">
              incl. {totalExpired.toFixed(0)} expired-unclosed (no close row)
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function IvTable({ rows }: { rows: any[] }) {
  if (rows.length === 0) return <div className="muted text-xs">no data</div>;
  return (
    <table className="tight">
      <thead>
        <tr>
          <th>Date</th>
          <th>ATM IV</th>
          <th>25Δ Call</th>
          <th>25Δ Put</th>
          <th>Notes</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i}>
            <td className="muted text-xs">{r.date ?? r.ts ?? "—"}</td>
            <td className="num">{r.atm_iv ?? r.iv ?? "—"}</td>
            <td className="num">{r.c25_iv ?? r.call_25d ?? "—"}</td>
            <td className="num">{r.p25_iv ?? r.put_25d ?? "—"}</td>
            <td className="muted text-xs">{r.notes ?? ""}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function SentimentTable({ rows }: { rows: any[] }) {
  if (rows.length === 0) return <div className="muted text-xs">no data</div>;
  return (
    <table className="tight">
      <thead>
        <tr>
          <th>Date</th>
          <th>Headline</th>
          <th>Score</th>
          <th>Source</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => {
          const score = Number(r.score ?? r.sentiment ?? 0);
          return (
            <tr key={i}>
              <td className="muted text-xs">{r.date ?? r.published_at ?? "—"}</td>
              <td className="text-xs">{r.title ?? r.headline ?? "—"}</td>
              <td className={`num ${score > 0 ? "up" : score < 0 ? "down" : ""}`}>{isFinite(score) ? score.toFixed(2) : "—"}</td>
              <td className="muted text-xs">{r.source ?? "—"}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function MiroFishCard({ latest, history }: { latest: any | null; history: any[] }) {
  if (!latest) {
    return <div className="muted text-xs">no rehearsal runs yet (sidecar: ~/mirofish, driver: scripts/mirofish-rehearsal.py, cron guard MIROFISH_ENABLED)</div>;
  }
  const v = latest.verdict;
  const g = latest.gate;
  const statusBadge = latest.status === "ok" ? "up" : latest.status === "dryrun" ? "" : "down";
  const gateBadge = g?.action === "risk_off" ? "down" : "up";
  return (
    <div>
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3 mb-3">
        <Stat label="Crowd sentiment" value={v ? `${v.sentiment > 0 ? "+" : ""}${v.sentiment.toFixed(2)}` : "—"} valueClass={v ? (v.sentiment > 0 ? "up" : v.sentiment < 0 ? "down" : "") : ""} />
        <Stat label="Panic index" value={v ? v.panic.toFixed(2) : "—"} valueClass={v ? (v.panic >= (g?.thresholds?.panic ?? 0.6) ? "down" : "") : ""} />
        <Stat label="Volatility regime" value={v?.volatility ?? "—"} valueClass={v?.volatility === "high" ? "down" : v?.volatility === "low" ? "up" : ""} />
        <Stat label="Paper gate" value={g ? g.action.toUpperCase() : "—"} valueClass={gateBadge} />
        <Stat label="Run" value={latest.status === "dryrun" ? "DRY-RUN" : `${latest.run?.rounds ?? "—"} rounds`} valueClass={statusBadge} />
      </div>
      {v?.summary && <div className="text-xs mb-2">{v.summary}</div>}
      {g && <div className="muted text-xs mb-2">gate reason: {g.reason} · thresholds panic≥{g.thresholds?.panic ?? "—"} sentiment≤{g.thresholds?.sentiment ?? "—"} · paper only — quantity-one entries block when the size factor floors below one contract</div>}
      <div className="muted text-xs font-mono mb-2">
        target session {latest.target_session ?? "—"} · sim {latest.simulation_id ?? "—"} ·
        seed {latest.seed?.stale_seed === false ? "fresh" : "stale/unknown"}
        {latest.seed?.sha256 ? ` ${latest.seed.sha256.slice(0, 12)}…` : ""} ·
        decision grade {latest.decision_grade ? "yes" : "no"}
      </div>
      {latest.errors?.length > 0 && (
        <div className="text-down text-xs font-mono mb-2">{latest.errors.join(" | ")}</div>
      )}
      {latest.seed?.top_headlines?.length > 0 && (
        <div className="muted text-xs mb-3">seed: {latest.seed.news_count} headlines (last 3d) · {latest.seed.iv_tail} IV · top: {latest.seed.top_headlines.slice(0, 3).join(" / ").slice(0, 200)}</div>
      )}
      {history.length > 0 && (
        <table className="tight">
          <thead>
            <tr>
              <th>Date</th>
              <th>Sentiment</th>
              <th>Panic</th>
              <th>Vol</th>
              <th>Gate</th>
              <th>Rounds</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {history.slice(0, 10).map((r: any, i: number) => (
              <tr key={`${r.date}-${r.generated_at}-${i}`}>
                <td className="muted text-xs">{r.date} {r.generated_at?.replace("T", " ").slice(11, 16)}</td>
                <td className={`num ${r.verdict?.sentiment > 0 ? "up" : r.verdict?.sentiment < 0 ? "down" : ""}`}>{r.verdict ? `${r.verdict.sentiment > 0 ? "+" : ""}${r.verdict.sentiment.toFixed(2)}` : "—"}</td>
                <td className="num">{r.verdict ? r.verdict.panic.toFixed(2) : "—"}</td>
                <td className="muted text-xs">{r.verdict?.volatility ?? "—"}</td>
                <td className={r.gate?.action === "risk_off" ? "down" : ""}>{r.gate?.action ?? "—"}</td>
                <td className="num">{r.run?.rounds ?? "—"}</td>
                <td className="muted text-xs">{r.status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function HsiSocialTable({ tickers }: { tickers: any[] }) {
  if (tickers.length === 0) return <div className="muted text-xs">no data</div>;
  const sorted = [...tickers].sort((a, b) => Math.abs(b.svc ?? 0) - Math.abs(a.svc ?? 0));
  return (
    <table className="tight">
      <thead>
        <tr>
          <th>Symbol</th>
          <th>Name</th>
          <th>Msgs</th>
          <th>Polarity</th>
          <th>Vol×</th>
          <th>SVC</th>
          <th>Flags</th>
        </tr>
      </thead>
      <tbody>
        {sorted.map((t) => {
          const svc = Number(t.svc);
          const pol = Number(t.polarity);
          return (
            <tr key={t.symbol}>
              <td className="font-mono">{String(t.symbol).padStart(5, "0")}.HK</td>
              <td className="text-xs">{t.name ?? "—"}</td>
              <td className="num">{t.msgs ?? 0}</td>
              <td className={`num ${pol > 0 ? "up" : pol < 0 ? "down" : ""}`}>{pol != null ? `${pol > 0 ? "+" : ""}${pol.toFixed(2)}` : "—"}</td>
              <td className="num">{t.volumeChange != null ? `${t.volumeChange.toFixed(1)}×` : "—"}</td>
              <td className={`num ${svc > 0 ? "up" : svc < 0 ? "down" : ""}`}>{t.svc != null ? `${svc > 0 ? "+" : ""}${svc.toFixed(2)}` : "—"}</td>
              <td className="text-xs">
                {t.spike ? <span className="badge up mr-1">spike</span> : null}
                {t.crowd ? <span className="badge down">crowd</span> : null}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
