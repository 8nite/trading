import {
  isMongoConfigured,
  getNewsImpactDays,
  getNewsScoresForDay,
  getSignalsForDay,
  getRunLogsForDay,
  getDeployedStrategyVersion,
} from "@/lib/mongo";

export const dynamic = "force-dynamic";
export const revalidate = 0;

function fmt(n: any, digits = 3): string {
  if (n == null || !isFinite(Number(n))) return "—";
  return Number(n).toFixed(digits);
}

function scoreClass(n: number): string {
  return n > 0.1 ? "up" : n < -0.1 ? "down" : "";
}

function decisionClass(d: string): string {
  const u = String(d || "").toUpperCase();
  if (u === "BUY" || u === "STRONG_BUY") return "up";
  if (u === "SELL" || u === "STRONG_SELL") return "down";
  return "muted";
}

function dayUrl(date: string, ticker?: string): string {
  const p = new URLSearchParams();
  p.set("date", date);
  if (ticker) p.set("ticker", ticker);
  return `/fund-manager/news-impact?${p.toString()}`;
}

export default async function NewsImpactPage({
  searchParams,
}: {
  searchParams?: { date?: string; ticker?: string };
}) {
  if (!isMongoConfigured()) {
    return (
      <div className="card p-6">
        <div className="badge warn mb-3">pending</div>
        <div className="text-sm">MongoDB not yet provisioned.</div>
      </div>
    );
  }

  // Strategy weights drive the "decision contribution" math.
  const strat = await getDeployedStrategyVersion().catch(() => null);
  const wN = strat?.weight_news ?? 0.2;
  const wF = strat?.weight_fundamental ?? 0.5;
  const wT = strat?.weight_technical ?? 0.3;

  // Day strip + default selection.
  const days = await getNewsImpactDays(14).catch(() => []);
  const validDate = /^\d{4}-\d{2}-\d{2}$/.test(searchParams?.date ?? "");
  const selected =
    (validDate ? searchParams!.date : undefined) ??
    (days.length > 0 ? days[0].date : new Date().toISOString().slice(0, 10));

  // Day detail (parallel, defensive).
  const [scores, signals, runs] = await Promise.allSettled([
    getNewsScoresForDay(selected, wN),
    getSignalsForDay(selected, wN, wF, wT),
    getRunLogsForDay(selected),
  ]);

  const tickerScores = scores.status === "fulfilled" ? scores.value : [];
  const daySignals = signals.status === "fulfilled" ? signals.value : [];
  const runLogs = runs.status === "fulfilled" ? runs.value : [];

  // Selected signal for drill-down (if ?ticker= matches a signal).
  const focusTicker = searchParams?.ticker?.toUpperCase();
  const focusSignal = focusTicker
    ? daySignals.find((s) => s.ticker.toUpperCase() === focusTicker)
    : undefined;
  const focusScore = focusTicker
    ? tickerScores.find((s) => s.ticker.toUpperCase() === focusTicker)
    : undefined;

  // Day aggregate (recompute from ticker rows when possible; else from days index).
  const dayRollup =
    tickerScores.length > 0
      ? {
          tickers: tickerScores.length,
          articles: tickerScores.reduce((a, s) => a + s.articleCount, 0),
          avg: tickerScores.reduce((a, s) => a + s.score, 0) / tickerScores.length,
          pos: tickerScores.filter((s) => s.score > 0.1).length,
          neg: tickerScores.filter((s) => s.score < -0.1).length,
        }
      : (() => {
          const d = days.find((x) => x.date === selected);
          return d
            ? { tickers: d.tickers, articles: d.totalArticles, avg: d.avgScore, pos: d.pos, neg: d.neg }
            : null;
        })();

  const macro = runLogs.find((r) => r.marketContext)?.marketContext;

  return (
    <div>
      {/* Day strip */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
          <span>Day (UTC)</span>
          <span className="normal-case tracking-normal">news-sentiment rollup · last 14 days</span>
        </div>
        <div className="p-2 flex flex-wrap gap-1">
          {days.length === 0 && <div className="p-2 muted text-xs">no news scores recorded</div>}
          {days.map((d) => (
            <a
              key={d.date}
              href={dayUrl(d.date)}
              className={`px-2 py-1 rounded border text-xs font-mono ${
                d.date === selected
                  ? "border-fg-2 text-fg-0"
                  : "border-line-1 text-fg-1 hover:text-fg-0"
              }`}
              title={`${d.tickers} tickers · ${d.totalArticles} articles · avg ${d.avgScore.toFixed(2)}`}
            >
              <span className={scoreClass(d.avgScore)}>{d.date.slice(5)}</span>{" "}
              <span className="muted">{d.tickers}</span>
            </a>
          ))}
        </div>
      </div>

      {/* Day summary */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-3">
        <Stat label="Avg News Score" value={fmt(dayRollup?.avg, 3)} valueClass={scoreClass(dayRollup?.avg ?? 0)} />
        <Stat label="Bullish / Bearish" value={`${dayRollup?.pos ?? 0} / ${dayRollup?.neg ?? 0}`} />
        <Stat label="Articles (day)" value={(dayRollup?.articles ?? 0).toLocaleString()} />
        <Stat label="Signals (day)" value={daySignals.length.toLocaleString()} />
      </div>

      {/* Macro context + strategy explainer */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 mb-3">
        <div className="card">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">How the decision is made</div>
          <div className="p-3 text-xs space-y-2">
            <div>
              <span className="muted">Final score</span> ={" "}
              <span className="font-mono">{wF.toFixed(2)}</span>·fund +{" "}
              <span className="font-mono">{wN.toFixed(2)}</span>·news +{" "}
              <span className="font-mono">{wT.toFixed(2)}</span>·tech
              {strat && <span className="muted"> ({strat.version})</span>}
            </div>
            <div className="flex gap-2 flex-wrap">
              <span className="badge muted">BUY ≥ {fmt(strat?.buy_threshold, 2)}</span>
              {strat?.strong_buy_threshold != null && (
                <span className="badge up">STRONG ≥ {fmt(strat.strong_buy_threshold, 2)}</span>
              )}
              <span className="badge down">SELL ≤ {fmt(strat?.sell_threshold, 2)}</span>
            </div>
            <div className="muted leading-relaxed">
              The <b>news contribution</b> column below = news_score × {wN.toFixed(2)}, i.e. the
              actual weight news carried into the final decision.
            </div>
          </div>
        </div>

        <div className="card">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">Macro context ({selected})</div>
          <div className="p-3 text-xs">
            {macro ? (
              <div className="grid grid-cols-2 gap-y-1 font-mono">
                <span className="muted">regime</span><span>{macro.macro_regime ?? "—"}</span>
                <span className="muted">macro score</span><span className={scoreClass(Number(macro.macro_score ?? 0))}>{fmt(macro.macro_score, 2)}</span>
                <span className="muted">cross-asset risk</span><span>{macro.cross_asset_risk ?? "—"}</span>
                <span className="muted">dollar</span><span>{macro.cross_asset_dollar ?? "—"}</span>
                <span className="muted">curve</span><span>{macro.cross_asset_curve ?? "—"}</span>
              </div>
            ) : (
              <div className="muted">no run_log for this day</div>
            )}
          </div>
        </div>
      </div>

      {/* Signals table */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">
          Signals — {selected}
        </div>
        <div className="overflow-auto">
          {daySignals.length === 0 ? (
            <div className="p-3 muted text-xs">no signals generated this day</div>
          ) : (
            <table className="tight">
              <thead>
                <tr>
                  <th>Ticker</th>
                  <th>Decision</th>
                  <th>Final</th>
                  <th>News</th>
                  <th>Fund</th>
                  <th>Tech</th>
                  <th>News contrib</th>
                  <th>Social</th>
                  <th>Debate</th>
                  <th>Risk flags</th>
                </tr>
              </thead>
              <tbody>
                {daySignals.map((s) => {
                  const isActive = focusTicker === s.ticker.toUpperCase();
                  const riskCount = s.debate?.riskFlags?.length ?? 0;
                  return (
                    <tr key={s._id} className={isActive ? "bg-line-1/30" : ""}>
                      <td className="font-mono">
                        <a href={dayUrl(selected, s.ticker)} className="hover:text-up">{s.ticker}</a>
                      </td>
                      <td className={decisionClass(s.decision)}>{s.decision}</td>
                      <td className={`num ${scoreClass(s.finalScore)}`}>{fmt(s.finalScore, 3)}</td>
                      <td className={`num ${scoreClass(s.scores.news)}`}>{fmt(s.scores.news, 3)}</td>
                      <td className={`num ${scoreClass(s.scores.fundamental)}`}>{fmt(s.scores.fundamental, 3)}</td>
                      <td className={`num ${scoreClass(s.scores.technical)}`}>{fmt(s.scores.technical, 3)}</td>
                      <td className={`num ${scoreClass(s.newsContribution)}`}>{fmt(s.newsContribution, 3)}</td>
                      <td className="num text-xs">
                        {s.social ? (
                          <span className={Number(s.social.svc) > 0 ? "up" : Number(s.social.svc) < 0 ? "down" : "muted"}>
                            {s.social.svc != null ? `svc ${s.social.svc > 0 ? "+" : ""}${s.social.svc.toFixed(2)}` : "—"}
                            {s.social.spike ? <span className="badge warn ml-1">spike</span> : null}
                            {s.social.crowd ? <span className="badge down ml-1">crowd</span> : null}
                          </span>
                        ) : "—"}
                      </td>
                      <td className="text-xs">
                        {s.debate ? (
                          <span>
                            <span className={decisionClass(s.debate.consensus ?? "")}>{s.debate.consensus ?? "—"}</span>
                            {s.debate.dissentLevel && s.debate.dissentLevel !== "AGREEMENT" && (
                              <span className="badge warn ml-1">{s.debate.dissentLevel}</span>
                            )}
                          </span>
                        ) : "—"}
                      </td>
                      <td className={`num text-xs ${riskCount > 0 ? "down" : "muted"}`}>{riskCount || "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {/* Drill-down: debate + news articles */}
      {focusSignal && (
        <div className="card mb-3">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
            <span>{focusSignal.ticker} — decision detail</span>
            <a href={`/news?ticker=${encodeURIComponent(focusSignal.ticker)}`} className="text-up normal-case tracking-normal">news feed →</a>
          </div>
          <div className="p-3 grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Score breakdown */}
            <div>
              <div className="text-xs muted mb-2">Score breakdown</div>
              <table className="tight">
                <tbody>
                  <tr><td className="muted">final</td><td className={`num ${scoreClass(focusSignal.finalScore)}`}>{fmt(focusSignal.finalScore, 4)}</td></tr>
                  {focusSignal.finalScoreBase != null && focusSignal.finalScoreBase !== focusSignal.finalScore && (
                    <tr><td className="muted">final (pre-social)</td><td className={`num ${scoreClass(focusSignal.finalScoreBase)}`}>{fmt(focusSignal.finalScoreBase, 4)}</td></tr>
                  )}
                  {focusSignal.social && (
                    <tr>
                      <td className="muted">social (SVC)</td>
                      <td className={`num ${scoreClass(Number(focusSignal.social.svc ?? 0))}`}>
                        svc {focusSignal.social.svc != null ? `${focusSignal.social.svc > 0 ? "+" : ""}${focusSignal.social.svc.toFixed(3)}` : "—"}
                        {" · "}pol {focusSignal.social.polarity != null ? focusSignal.social.polarity.toFixed(2) : "—"}
                        {" · "}vol {focusSignal.social.volumeChange != null ? `${focusSignal.social.volumeChange.toFixed(1)}×` : "—"}
                        {focusSignal.social.spike ? " · spike" : ""}
                        {focusSignal.social.crowd ? " · crowd" : ""}
                      </td>
                    </tr>
                  )}
                  <tr><td className="muted">fundamental × {wF.toFixed(2)}</td><td className={`num ${scoreClass(focusSignal.fundamentalContribution)}`}>{fmt(focusSignal.fundamentalContribution, 4)}</td></tr>
                  <tr><td className="muted">news × {wN.toFixed(2)}</td><td className={`num ${scoreClass(focusSignal.newsContribution)}`}>{fmt(focusSignal.newsContribution, 4)}</td></tr>
                  <tr><td className="muted">technical × {wT.toFixed(2)}</td><td className={`num ${scoreClass(focusSignal.technicalContribution)}`}>{fmt(focusSignal.technicalContribution, 4)}</td></tr>
                  <tr><td className="muted">regime</td><td>{focusSignal.regime ?? "—"}</td></tr>
                  <tr><td className="muted">status</td><td>{focusSignal.status ?? "—"}</td></tr>
                </tbody>
              </table>

              {/* Risk flags */}
              {focusSignal.debate?.riskFlags && focusSignal.debate.riskFlags.length > 0 && (
                <>
                  <div className="text-xs muted mt-3 mb-2">Risk flags ({focusSignal.debate.riskFlags.length})</div>
                  <div className="flex flex-wrap gap-1">
                    {focusSignal.debate.riskFlags.map((f) => (
                      <span key={f} className="badge down text-xs">{f}</span>
                    ))}
                  </div>
                </>
              )}
            </div>

            {/* Debate votes */}
            <div>
              <div className="text-xs muted mb-2">
                LLM debate — consensus{" "}
                <span className={decisionClass(focusSignal.debate?.consensus ?? "")}>
                  {focusSignal.debate?.consensus ?? "—"}
                </span>
                {focusSignal.debate?.dissentLevel && (
                  <span className="badge warn ml-1">{focusSignal.debate.dissentLevel}</span>
                )}
                {focusSignal.debate?.avgConfidence != null && (
                  <span className="muted ml-2">conf {fmt(focusSignal.debate.avgConfidence, 2)}</span>
                )}
              </div>
              {focusSignal.debate?.votes ? (
                <div className="space-y-1">
                  {Object.entries(focusSignal.debate.votes).map(([analyst, vote]) => {
                    const conf = focusSignal.debate?.confidences?.[analyst];
                    const reasoning = focusSignal.debate?.reasonings?.[analyst];
                    return (
                      <div key={analyst} className="text-xs border-l-2 border-line-1 pl-2">
                        <div className="flex justify-between">
                          <span className="font-mono">{analyst}</span>
                          <span>
                            <span className={decisionClass(vote)}>{vote}</span>
                            {conf != null && <span className="muted ml-2">{(Number(conf) * 100).toFixed(0)}%</span>}
                          </span>
                        </div>
                        {reasoning && <div className="muted leading-relaxed mt-0.5">{reasoning}</div>}
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div className="muted text-xs">no debate recorded</div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Drilled-in ticker news articles */}
      {focusScore && focusScore.articles.length > 0 && (
        <div className="card mb-3">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">
            {focusScore.ticker} — scored news ({focusScore.articles.length} articles · score {fmt(focusScore.score, 3)})
          </div>
          <div className="overflow-auto max-h-[50vh]">
            <table className="tight">
              <thead>
                <tr>
                  <th>Published</th>
                  <th>Headline</th>
                  <th>Compound</th>
                  <th>Decay</th>
                  <th>Contribution</th>
                </tr>
              </thead>
              <tbody>
                {[...focusScore.articles]
                  .sort((a, b) => Math.abs(b.compound * b.decay) - Math.abs(a.compound * a.decay))
                  .map((a, i) => (
                    <tr key={i}>
                      <td className="muted text-xs whitespace-nowrap">
                        {a.publishedAt ? a.publishedAt.slice(0, 16).replace("T", " ") : "—"}
                      </td>
                      <td className="text-xs">{a.title}</td>
                      <td className={`num ${scoreClass(a.compound)}`}>{fmt(a.compound, 3)}</td>
                      <td className="num muted text-xs">{fmt(a.decay, 3)}</td>
                      <td className={`num ${scoreClass(a.compound * a.decay)}`}>{fmt(a.compound * a.decay, 3)}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* News impact ranking for the day */}
      <div className="card">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
          <span>News impact ranking — {selected}</span>
          <span className="normal-case tracking-normal muted">by |news × {wN.toFixed(2)}|</span>
        </div>
        <div className="overflow-auto">
          {tickerScores.length === 0 ? (
            <div className="p-3 muted text-xs">no news scores this day</div>
          ) : (
            <table className="tight">
              <thead>
                <tr>
                  <th>Ticker</th>
                  <th>Score</th>
                  <th>Articles</th>
                  <th>Contrib</th>
                  <th>Top headline</th>
                  <th>Signal?</th>
                </tr>
              </thead>
              <tbody>
                {[...tickerScores]
                  .sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution))
                  .map((s) => {
                    const sig = daySignals.find((x) => x.ticker.toUpperCase() === s.ticker.toUpperCase());
                    const top = [...s.articles].sort((a, b) => Math.abs(b.compound) - Math.abs(a.compound))[0];
                    return (
                      <tr key={s.ticker}>
                        <td className="font-mono">
                          <a href={dayUrl(selected, s.ticker)} className="hover:text-up">{s.ticker}</a>
                        </td>
                        <td className={`num ${scoreClass(s.score)}`}>{fmt(s.score, 3)}</td>
                        <td className="num">{s.articleCount}</td>
                        <td className={`num ${scoreClass(s.contribution)}`}>{fmt(s.contribution, 3)}</td>
                        <td className="text-xs muted">{top?.title ?? "—"}</td>
                        <td>{sig ? <span className={`badge ${decisionClass(sig.decision)}`}>{sig.decision}</span> : <span className="muted">—</span>}</td>
                      </tr>
                    );
                  })}
              </tbody>
            </table>
          )}
        </div>
      </div>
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
