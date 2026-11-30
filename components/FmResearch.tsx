import { finite, researchHorizons, type ResearchData } from "@/lib/fm-research";

const fmt = (value: unknown, digits = 2) =>
  finite(value) == null ? "—" : (value as number).toFixed(digits);
const label = (value: unknown) => typeof value === "string" ? value.replaceAll("_", " ") : "unknown";
const stamp = (value: unknown) => {
  if (!(value instanceof Date) && typeof value !== "string") return "—";
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date.toISOString().slice(0, 16).replace("T", " ") + " UTC" : "—";
};
const titles = { short: "Short · 5 sessions", medium: "Medium · 63 sessions", long: "Long · 252 sessions" };

function Panel({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="card mb-3">
    <h2 className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">{title}</h2>
    <div className="p-3">{children}</div>
  </section>;
}

export function ResearchContent({ data, ticker }: { data: ResearchData; ticker?: string }) {
  const selected = data.theses.find(t => t.ticker === ticker?.toUpperCase()) ?? data.theses[0];
  const run = data.runs[0];
  const snapshot = data.snapshot;
  const market = Object.entries(snapshot?.market ?? {}) as [string, any][];
  const evidenceById = new Map(selected?.evidence.map(e => [e.id, e]) ?? []);

  return <div>
    <h1 className="text-sm mb-2">Research &amp; Workflow</h1>
    <p className="text-xs text-fg-2 mb-3">
      <span className="badge warn">SHADOW RESEARCH</span>{" "}
      Evidence-backed views, not order instructions. Forecast probabilities are uncalibrated.
      Existing trading limits and strategy permissions are unchanged by these reports.
    </p>
    {data.status !== "ok" && <div className="card p-3 mb-3 text-xs text-warn">
      {data.status === "unconfigured" ? "Fund Manager database is not configured." : "Fund Manager data is unavailable."}
    </div>}
    {data.warnings.length > 0 && <div className="card p-3 mb-3 text-xs text-warn">
      {data.warnings.join(" · ")}
    </div>}

    <Panel title="Decision funnel">
      {!run ? <p className="text-xs text-fg-2">No instrumented run yet. Legacy counts are not presented as funnel measurements.</p> : <>
        <div className="text-xs mb-3 flex flex-wrap gap-3">
          <span className={`badge ${run.status === "completed" ? "up" : "warn"}`}>{label(run.status)}</span>
          <span>Session {run.session_date} · {stamp(run.createdAt)}</span>
          <span>Evaluated: {fmt(run.candidates_processed, 0)}</span>
          <span>Holdings reviewed: {fmt(run.holdings_reviewed, 0)}</span>
        </div>
        <div className="flex flex-wrap gap-2 mb-3">
          {Object.entries(run.funnel ?? {}).map(([stage, count]) => <div key={stage} className="border border-line-1 p-2 min-w-24">
            <div className="text-xs text-fg-2">{label(stage)}</div><div className="font-mono">{fmt(count, 0)}</div>
          </div>)}
        </div>
        {Array.isArray(run.issues) && run.issues.length > 0 &&
          <p className="text-xs text-warn mb-2">{run.issues.map(label).join(" · ")}</p>}
        <div className="overflow-x-auto"><table className="tight">
          <thead><tr><th>Ticker</th><th>Purpose</th><th>Outcome</th><th>Reason</th><th>Decision</th><th>MiroFish</th></tr></thead>
          <tbody>{data.funnel.map(row => <tr key={String(row._id)}>
            <td className="font-mono">{row.ticker}</td><td>{row.held ? "Holding review" : "New candidate"}</td>
            <td>{label(row.status)}</td><td>{label(row.reason)}</td><td>{row.decision ?? "—"}</td>
            <td className="text-xs font-mono">{row.mirofish_tilt?.status === "applied" ? `${fmt(row.mirofish_tilt.tilt, 4)} (${row.mirofish_tilt.session_date ?? "—"})` : row.mirofish_tilt?.reason ?? "—"}</td>
          </tr>)}</tbody>
        </table></div>
        <p className="text-xs text-fg-2 mt-2">Submitted means broker-accepted, not filled. Blocked recommendations do not consume the entry quota.</p>
      </>}
    </Panel>

    <Panel title="Market update & source health">
      {!snapshot ? <p className="text-xs text-fg-2">No research snapshot yet. The collector is opt-in; no data is fabricated.</p> : <>
        <div className="text-xs mb-3 flex flex-wrap gap-3">
          <span className={`badge ${snapshot.status === "ready" ? "up" : "warn"}`}>{label(snapshot.status)}</span>
          <span>Collected {stamp(snapshot.as_of)}</span>
          <span>Macro: {snapshot.macro?.regime ?? "UNKNOWN"}</span>
        </div>
        <div className="overflow-x-auto"><table className="tight">
          <thead><tr><th>Market</th><th>Data status</th><th>Completed close</th><th>1d %</th><th>5d %</th><th>1m %</th><th>Observation date</th></tr></thead>
          <tbody>{market.map(([symbol, row]) => <tr key={symbol}>
            <td className="font-mono">{symbol}</td><td>{label(row.status)}</td><td>{fmt(row.price)}</td>
            <td>{fmt(row.changes_pct?.["1d"])}</td><td>{fmt(row.changes_pct?.["5d"])}</td>
            <td>{fmt(row.changes_pct?.["1m"])}</td><td>{row.observation_date ?? "—"}</td>
          </tr>)}</tbody>
        </table></div>
        <p className="text-xs text-fg-2 mt-2">Analysis uses adjusted, completed daily bars. Intraday quotes are separate and never replace historical observations.</p>
        <div className="flex flex-wrap gap-2 mt-2 text-xs">
          {Object.entries(snapshot.quotes ?? {}).map(([symbol, raw]) => {
            const quote = raw as any;
            return <span key={symbol} className="border border-line-1 px-2 py-1">
              {symbol} {fmt(quote.price)} · {label(quote.status)} · {stamp(quote.as_of)}
            </span>;
          })}
        </div>
        <details className="text-xs mt-3">
          <summary className="cursor-pointer text-fg-2">Source availability</summary>
          <ul className="mt-2">{Object.entries(snapshot.sources ?? {}).map(([source, status]) =>
            <li key={source}>{source}: {label(status)}</li>)}</ul>
        </details>
      </>}
    </Panel>

    <Panel title={`News beneficiaries${data.benefitDate ? ` · ${data.benefitDate}` : ""}`}>
      <p className="text-xs text-fg-2 mb-3">
        <span className="badge warn">ADVISORY ONLY</span>{" "}
        Daily LLM read of the last 24h headlines vs the top-50 universe — review notes, not scores or orders.
        {data.benefitResolved > 0 && data.benefitHitRate != null &&
          ` ${data.benefitResolved} resolved rows, ${fmt(data.benefitHitRate * 100, 0)}% direction hit-rate (unproven).`}
      </p>
      {data.benefits.length === 0 ? <p className="text-xs text-fg-2">No benefit/harm rows for the latest date. Absence means neutral or no material news — no row is owed.</p> :
        <div className="overflow-x-auto"><table className="tight">
          <thead><tr><th>Ticker</th><th>Signal</th><th>Mag</th><th>Horizon</th><th>Reason</th><th>Invalidation</th></tr></thead>
          <tbody>{[...data.benefits].sort((a, b) => b.magnitude - a.magnitude).map(row => <tr key={`${row.date}:${row.ticker}`}>
            <td className="font-mono">{row.ticker}</td>
            <td><span className={`badge ${row.direction === "benefit" ? "up" : "down"}`}>{row.direction}</span></td>
            <td className="num">{fmt(row.magnitude)}</td>
            <td className="font-mono">{row.horizon}</td>
            <td className="text-xs">{row.reason}</td>
            <td className="text-xs text-fg-2">{row.invalidation || "—"}</td>
          </tr>)}</tbody>
        </table></div>}
    </Panel>

    <Panel title="Horizon-specific research">
      {data.theses.length === 0 ? <p className="text-xs text-fg-2">No research theses recorded.</p> : <>
        <div className="flex flex-wrap gap-2 mb-3">
          {Array.from(new Set(data.theses.map(t => t.ticker))).map(symbol =>
            <a key={symbol} href={`?ticker=${encodeURIComponent(symbol)}`}
              className={`border px-2 py-1 text-xs ${selected?.ticker === symbol ? "border-up text-up" : "border-line-1"}`}>
              {symbol}
            </a>)}
        </div>
        {selected && <>
          <div className="text-xs text-fg-2 mb-3">
            {selected.ticker} · {label(selected.status)} · Evidence {stamp(selected.asOf)} · {selected.modelVersion}
            {selected.reason && <span className="text-warn"> · {label(selected.reason)}</span>}
          </div>
          <div className="grid grid-cols-1 xl:grid-cols-3 gap-3">
            {researchHorizons.map(horizon => {
              const view = selected.views.find(v => v.horizon === horizon);
              return <article key={horizon} className="border border-line-1 p-3 text-xs">
                <h3 className="text-fg-2 uppercase tracking-wide mb-3">{titles[horizon]}</h3>
                {!view ? <p>Insufficient evidence or analysis not yet available.</p> : <>
                  <p className="mb-3">{view.thesis}</p>
                  <p className="font-mono mb-3">P(up): {view.probability == null ? "abstain" : `${fmt(view.probability * 100, 0)}% (uncalibrated)`}</p>
                  <dl className="space-y-2">
                    <div><dt className="text-up">Bull scenario</dt><dd>{view.bull}</dd></div>
                    <div><dt className="text-fg-2">Base scenario</dt><dd>{view.base}</dd></div>
                    <div><dt className="text-down">Bear scenario</dt><dd>{view.bear}</dd></div>
                    <div><dt className="text-warn">Invalidation</dt><dd>{view.invalidation}</dd></div>
                    <div><dt className="text-fg-2">Catalysts</dt><dd>{view.catalysts.join(" · ") || "Unknown"}</dd></div>
                    <div><dt className="text-fg-2">Risks</dt><dd>{view.risks.join(" · ") || "Unknown"}</dd></div>
                  </dl>
                  <details className="mt-3">
                    <summary className="cursor-pointer text-fg-2">Evidence &amp; counter-evidence</summary>
                    <ul className="mt-2 space-y-2">
                      {Array.from(new Set([...view.evidenceIds, ...view.counterEvidenceIds])).map(id => {
                        const evidence = evidenceById.get(id);
                        return <li key={id}>
                          {evidence?.url ? <a href={evidence.url} target="_blank" rel="noopener noreferrer" className="underline">{evidence.title}</a>
                            : <span className="text-warn">{evidence?.title || "Source unavailable"}</span>}
                          {view.counterEvidenceIds.includes(id) && <span> (counter-evidence)</span>}
                          {evidence && <div className="text-fg-2">{evidence.source} · first seen {stamp(evidence.firstSeenAt)}</div>}
                        </li>;
                      })}
                    </ul>
                  </details>
                </>}
              </article>;
            })}
          </div>
        </>}
      </>}
    </Panel>

    <Panel title="Forecast accuracy, not trading P&L">
      <p className="text-xs text-fg-2 mb-3">
        Next-session open to the stated horizon close, compared with SPY.
        Latest 2,000 resolved observations, separated by model version. Costs are not included.
        Overlapping observations are not independent trades. These results do not authorize promotion.
      </p>
      {data.metrics.length === 0 ? <p className="text-xs">No mature, resolved forecasts. Long-term accuracy remains unproven.</p> :
        <div className="overflow-x-auto"><table className="tight">
          <thead><tr><th>Version</th><th>Horizon</th><th>N</th><th>Entry dates</th><th>Brier ↓</th><th>50/50 baseline</th><th>Hit %</th><th>Alpha %</th><th>Gate</th></tr></thead>
          <tbody>{data.metrics.map(metric => {
            const gate = data.promotionStatus.find((row: any) =>
              String(row._id) === `${metric.version}|${metric.horizon}`);
            return <tr key={`${metric.version}:${metric.horizon}`}>
              <td>{metric.version}</td><td>{metric.horizon}</td><td>{metric.n}</td><td>{metric.cohorts}</td>
              <td>{fmt(metric.brier, 3)}</td><td>{fmt(metric.baselineBrier, 3)}</td>
              <td>{metric.hitRate == null ? "—" : fmt(metric.hitRate * 100)}</td><td>{fmt(metric.alphaPct)}</td>
              <td>{!gate ? <span className="text-fg-2">not evaluated</span>
                : gate.open ? <span className="badge up">OPEN</span>
                : <span className="text-warn" title={(gate.reasons ?? []).join(" · ")}>closed</span>}</td>
            </tr>;
          })}</tbody>
        </table></div>}
      <details className="text-xs mt-3">
        <summary className="cursor-pointer text-fg-2">What opens the promotion gate</summary>
        <div className="mt-2 space-y-2">
          <p>Fully automatic — no human approval. Bars are computed on the host
            (research/promotion.py — the single source of truth), never in this page.
            Per version and horizon: enough resolved forecasts across enough entry sessions
            (short 60/20, medium 40/12, long 20/8), Brier ≤ 0.23 with margin below the 50/50
            baseline, hit rate ≥ 55%, non-negative mean alpha (costs excluded, so weak evidence).
            Bars must pass on two separate refreshes — one noisy evaluation can never open the
            gate, and any failing refresh closes it at once. Status older than 7 days reads closed.</p>
          <p>An open gate feeds only a bounded ±0.03 score tilt from the short-horizon view.
            It never overrides a veto, a risk check, or an entry cap. Emergency brake:
            FM_RESEARCH_SIGNALS_KILL=1.</p>
        </div>
      </details>
      {data.evaluationStatus.length > 0 && <details className="text-xs mt-3">
        <summary className="cursor-pointer text-fg-2">Pending and deferred evaluations</summary>
        <ul className="mt-2">{data.evaluationStatus.filter(row => row.status !== "resolved").map(row =>
          <li key={String(row._id)}>{row.horizon}: {label(row.status)} · {label(row.reason)}</li>)}</ul>
      </details>}
    </Panel>
  </div>;
}

