import type { SocialTicker, SocialSummary } from "@/lib/social";
import { cachedSocialSummary } from "@/lib/cache";
import { getSocialHistory, getSocialMessages, socialStats, MT4_INSTRUMENTS } from "@/lib/social";
import { Sparkline } from "@/components/Sparkline";

export const dynamic = "force-dynamic";
export const revalidate = 0;

function fmtPct(n: number | null | undefined, digits = 0): string {
  if (n == null || !isFinite(n)) return "—";
  return `${n > 0 ? "+" : ""}${(n * 100).toFixed(digits)}%`;
}

function fmtSigned(n: number | null | undefined, digits = 3): string {
  if (n == null || !isFinite(n)) return "—";
  return `${n > 0 ? "+" : ""}${n.toFixed(digits)}`;
}

function polarityClass(n: number | null | undefined): string {
  if (n == null) return "muted";
  return n > 0.15 ? "up" : n < -0.15 ? "down" : "";
}

function flagBadges(t: SocialTicker) {
  return (
    <span className="inline-flex gap-1">
      {t.spike && <span className="badge warn">spike</span>}
      {t.crowd && <span className="badge down">crowd</span>}
    </span>
  );
}

export default async function SocialPage({ searchParams }: { searchParams: { ticker?: string } }) {
  const sum = await cachedSocialSummary().catch(() => null);
  const stats = socialStats(sum);
  const ticker = searchParams.ticker?.toUpperCase() || null;

  const [history, messages] = ticker
    ? await Promise.all([
        getSocialHistory(ticker, 21).catch(() => []),
        getSocialMessages(ticker, 40).catch(() => []),
      ])
    : [null, null];

  const sorted = [...(sum?.tickers ?? [])].sort(
    (a, b) => Math.abs(b.svc ?? 0) - Math.abs(a.svc ?? 0) || (b.msgs ?? 0) - (a.msgs ?? 0),
  );
  const spikes = sorted.filter((t) => t.spike);
  const crowds = sorted.filter((t) => t.crowd);

  return (
    <div>
      <div className="flex items-center justify-between mb-3">
        <h1 className="text-lg font-medium">Social Trading Impact</h1>
        <span className="text-xs text-fg-2">
          {stats.asOf ? `snapshot ${new Date(stats.asOf).toISOString().slice(0, 19).replace("T", " ")}Z` : "no snapshot yet"}
        </span>
      </div>

      {!sum && (
        <div className="card p-3 mb-3 border-down/40">
          <div className="text-down text-xs font-mono">
            No social snapshot yet — run <code>scripts/pull-social.py</code> (StockTwits collector) and push via the ingest API.
          </div>
        </div>
      )}

      {sum && (
        <>
          <div className="grid grid-cols-2 md:grid-cols-6 gap-3 mb-3">
            <Stat label="Tracked" value={String(stats.tracked)} />
            <Stat label="With Data" value={String(stats.withData)} />
            <Stat label="Volume Spikes" value={String(stats.spikes)} valueClass="warn" />
            <Stat label="Crowd Flags" value={String(stats.crowd)} valueClass="down" />
            <Stat label="Avg Polarity" value={stats.avgPolarity != null ? fmtSigned(stats.avgPolarity, 2) : "—"} valueClass={stats.avgPolarity != null ? (stats.avgPolarity >= 0 ? "up" : "down") : ""} />
            <Stat label="Sources" value={(sum.meta?.sources ?? []).join(" + ") || "—"} small />
          </div>

          {/* MT4 signal instruments — social read on the live strategies */}
          <div className="card mb-3">
            <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
              <span>MT4 Signal Instruments</span>
              <span className="normal-case tracking-normal text-fg-2">social read per strategy · click for detail</span>
            </div>
            <div className="overflow-auto">
              <table className="tight">
                <thead>
                  <tr>
                    <th>MT4 Strategy</th>
                    <th>Social Source</th>
                    <th className="text-right">SVC</th>
                    <th className="text-right">Polarity</th>
                    <th className="text-right">Vol vs 20d</th>
                    <th className="text-right">Msgs</th>
                    <th>Read</th>
                  </tr>
                </thead>
                <tbody>
                  {MT4_INSTRUMENTS.map(({ mt4, st }) => {
                    const t = sum.tickers.find((x) => x.symbol === st);
                    return (
                      <tr key={mt4}>
                        <td className="font-mono">{mt4}</td>
                        <td className="text-xs muted">{st}{t?.mt4Symbol ? "" : " (no data)"}</td>
                        <td className={`num ${t && (t.svc ?? 0) > 0 ? "up" : t && (t.svc ?? 0) < 0 ? "down" : "muted"}`}>
                          {t ? fmtSigned(t.svc) : "—"}
                        </td>
                        <td className={`num ${t ? polarityClass(t.polarity) : "muted"}`}>{t ? fmtSigned(t.polarity, 2) : "—"}</td>
                        <td className={`num ${t && t.spike ? "warn" : "muted"}`}>{t ? fmtPct(t.volumeChange) : "—"}</td>
                        <td className={`num ${t ? "" : "muted"}`}>{t ? t.msgs : "—"}</td>
                        <td className="text-xs">
                          {t ? (
                            <a href={`/social?ticker=${st}`} className="hover:underline">
                              {t.spike && t.svc != null && t.svc > 0 ? "momentum confirm / long bias"
                                : t.spike && t.svc != null && t.svc < 0 ? "negative spike / short or oversold watch"
                                : t.crowd ? "crowded — fade risk"
                                : "neutral / no spike"}
                              {t.spike && <span className="badge warn ml-1">spike</span>}
                              {t.crowd && <span className="badge down ml-1">crowd</span>}
                            </a>
                          ) : (
                            <span className="muted">not tracked — check collector</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {/* Research-backed alert strip */}
          <div className="card mb-3">
            <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
              <span>Signals — SVC &gt; 0 &amp; volume spike = retail momentum; crowd = fade risk; SVC &lt; 0 &amp; spike = short/oversold watch</span>
              <span className="normal-case tracking-normal text-fg-2">polarity × volume-change (arXiv 2508.02089)</span>
            </div>
            {spikes.length === 0 ? (
              <div className="p-3 text-xs muted">No volume spikes in the tracked universe.</div>
            ) : (
              <div className="overflow-auto max-h-[40vh]">
                <table className="tight">
                  <thead>
                    <tr>
                      <th>Symbol</th>
                      <th className="text-right">SVC</th>
                      <th className="text-right">Polarity</th>
                      <th className="text-right">Vol vs 20d</th>
                      <th className="text-right">Msgs</th>
                      <th>Read</th>
                    </tr>
                  </thead>
                  <tbody>
                    {spikes.map((t) => (
                      <tr key={t.symbol}>
                        <td className="font-mono"><a href={`/social?ticker=${t.symbol}`} className="hover:underline">{t.symbol}</a> {flagBadges(t)}</td>
                        <td className={`num ${(t.svc ?? 0) >= 0 ? "up" : "down"}`}>{fmtSigned(t.svc)}</td>
                        <td className={`num ${polarityClass(t.polarity)}`}>{fmtSigned(t.polarity, 2)}</td>
                        <td className="num warn">{fmtPct(t.volumeChange)}</td>
                        <td className="num">{t.msgs}</td>
                        <td className="muted text-xs">
                          {t.svc != null && t.svc > 0
                            ? "momentum confirm / long candidate"
                            : t.svc != null && t.svc < 0
                              ? "negative spike / short or oversold watch"
                              : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {crowds.length > 0 && (
              <div className="px-3 py-2 border-t border-line-1">
                <div className="text-xs down mb-1">Crowd warning — extreme bullishness + huge volume (&gt;5× baseline), fade risk:</div>
                <div className="flex flex-wrap gap-2">
                  {crowds.slice(0, 12).map((t) => (
                    <a key={t.symbol} href={`/social?ticker=${t.symbol}`} className="text-xs px-1.5 py-0.5 rounded border border-line-1 hover:border-line-2">
                      <b>{t.symbol}</b> <span className="muted">SVC {fmtSigned(t.svc)} · {t.msgs} msgs</span>
                    </a>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Full ranking */}
          <div className="card mb-3">
            <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
              <span>Universe — ranked by |SVC|</span>
              <span className="normal-case tracking-normal text-fg-2">{sum.meta?.universe ?? 0} tickers · click symbol for detail</span>
            </div>
            <div className="overflow-auto max-h-[70vh]">
              <table className="tight">
                <thead>
                  <tr>
                    <th>Symbol</th>
                    <th className="text-right">SVC</th>
                    <th className="text-right">Polarity</th>
                    <th className="text-right">Bull</th>
                    <th className="text-right">Bear</th>
                    <th className="text-right">Vol vs 20d</th>
                    <th className="text-right">Sent Δ</th>
                    <th className="text-right">Msgs</th>
                    <th className="text-right">News Tone</th>
                    <th>Flags</th>
                  </tr>
                </thead>
                <tbody>
                  {sorted.slice(0, 200).map((t) => (
                    <tr key={t.symbol}>
                      <td className="font-mono"><a href={`/social?ticker=${t.symbol}`} className="hover:underline">{t.symbol}</a></td>
                      <td className={`num ${(t.svc ?? 0) > 0 ? "up" : (t.svc ?? 0) < 0 ? "down" : ""}`}>{fmtSigned(t.svc)}</td>
                      <td className={`num ${polarityClass(t.polarity)}`}>{fmtSigned(t.polarity, 2)}</td>
                      <td className="num up">{t.bull}</td>
                      <td className="num down">{t.bear}</td>
                      <td className={`num ${t.volumeChange != null && t.volumeChange >= 2 ? "warn" : ""}`}>{fmtPct(t.volumeChange)}</td>
                      <td className="num muted">{fmtPct(t.sentimentChange)}</td>
                      <td className="num">{t.msgs}</td>
                      <td className={`num ${t.gdeltTone != null ? (t.gdeltTone > 0 ? "up" : "down") : "muted"}`}>{t.gdeltTone != null ? fmtSigned(t.gdeltTone, 2) : "—"}</td>
                      <td>{flagBadges(t)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Per-ticker detail */}
          {ticker && history && (
            <div className="card mb-3">
              <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
                <span>{ticker} — social detail</span>
                <a href="/social" className="normal-case tracking-normal hover:underline">clear</a>
              </div>
              {history.length >= 2 && (
                <div className="p-3 grid grid-cols-2 gap-3">
                  <div>
                    <div className="text-xs text-fg-2 mb-1">Messages per day (21d)</div>
                    <Sparkline data={history.map((h) => h.msgs)} width={480} height={40} />
                  </div>
                  <div>
                    <div className="text-xs text-fg-2 mb-1">SVC per day (21d)</div>
                    <Sparkline data={history.map((h) => h.svc ?? 0)} width={480} height={40} />
                  </div>
                </div>
              )}
              <div className="px-3 pb-1 text-xs muted">
                last {history.length} day(s) tracked · {history.filter((h) => h.spike).length} spike day(s)
              </div>
              <div className="border-t border-line-1">
                {messages.length === 0 ? (
                  <div className="p-3 text-xs muted">No recent messages stored.</div>
                ) : (
                  <div className="overflow-auto max-h-[45vh]">
                    <table className="tight">
                      <thead>
                        <tr>
                          <th>Time</th>
                          <th>Sentiment</th>
                          <th>Message</th>
                        </tr>
                      </thead>
                      <tbody>
                        {messages.map((m) => (
                          <tr key={m.id}>
                            <td className="muted text-xs">{m.created_at?.slice(0, 16) ?? "—"}</td>
                            <td>
                              <span className={`badge ${m.sentiment === "bullish" ? "up" : m.sentiment === "bearish" ? "down" : "muted"}`}>
                                {m.sentiment ?? "—"}
                              </span>
                            </td>
                            <td className="text-xs whitespace-normal max-w-[60vw]">{m.body}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          )}

          <div className="card p-3">
            <div className="text-xs text-fg-2 uppercase tracking-wider mb-2">How to read this</div>
            <ul className="text-xs muted space-y-1 list-disc pl-4">
              <li><b className="text-fg-1">SVC</b> (sentiment × volume change) is the tradable signal — sentiment alone mostly tracks same-day price (Springer 2023); conditioned on a volume spike it predicts next-day returns (arXiv 2508.02089: +70% vs B&amp;H in 2023).</li>
              <li><b className="text-fg-1">Horizon</b>: 1–3 days, fast decay. Best in high-volatility regimes. Not a daily-trade guarantee — treat as a confirmation/overlay, not a standalone entry.</li>
              <li><b className="text-fg-1">Crowd flag</b>: extreme bullishness + huge volume historically marks retail crowding — expect mean reversion/fade risk.</li>
              <li><b className="text-fg-1">Volume vs 20d</b>: ratio of today&apos;s day-equivalent message count to the 20-day rolling average. ≥3× = spike.</li>
              <li>Data: StockTwits (finance-native social, verified live) + optional GDELT news tone / Mastodon. X/Twitter API is paid-only ($100/mo), so it is not used.</li>
            </ul>
          </div>

          <DecisionTracesSection />
        </>
      )}
    </div>
  );
}

async function DecisionTracesSection() {
  const { cachedDecisionTraces } = await import("@/lib/cache");
  const traces = await cachedDecisionTraces(150).catch(() => []);
  if (traces.length === 0) {
    return (
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">Decision Traces</div>
        <div className="p-3 muted text-xs">no decision traces yet — engines push full input vectors per evaluation</div>
      </div>
    );
  }
  const fmt = (n: any, d = 3) => (n == null || !isFinite(Number(n)) ? "—" : Number(n).toFixed(d));
  const sig = (n: any, d = 3) => {
    if (n == null || !isFinite(Number(n))) return "—";
    const v = Number(n);
    return `${v > 0 ? "+" : ""}${v.toFixed(d)}`;
  };
  return (
    <div className="card mb-3">
      <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
        <span>Decision Traces (last {traces.length})</span>
        <span className="normal-case tracking-normal">full input vector per evaluation · live engines only</span>
      </div>
      <div className="overflow-auto max-h-[50vh]">
        <table className="tight">
          <thead>
            <tr>
              <th>Time (UTC)</th>
              <th>System</th>
              <th>Symbol</th>
              <th>Decision</th>
              <th>Reason</th>
              <th>Inputs</th>
              <th>Ref</th>
            </tr>
          </thead>
          <tbody>
            {traces.map((t) => {
              const i = t.inputs as any;
              const isFm = t.system === "fm-social";
              const isDry = (t.config as any)?.DRYRUN === true;
              const inputsTxt = isFm
                ? `f=${sig(i.fund)} n=${sig(i.news)} t=${sig(i.tech)} → ${sig(i.final ?? i.final_base, 4)}${i.social ? ` svc=${sig(i.social?.svc)}${i.social?.spike ? " spike" : ""}${i.social?.crowd ? " crowd" : ""}` : ""}`
                : `svc=${sig(i.svc)} pol=${sig(i.polarity, 2)} vol=${fmt(i.vol_ratio, 1)}× msgs=${i.msgs ?? "—"}${i.direction ? ` dir=${i.direction}` : ""}${i.entry != null ? ` @${fmt(i.entry, 4)}` : ""}`;
              return (
                <tr key={t.id}>
                  <td className="muted text-xs font-mono">{(t.ts ?? "").replace("T", " ").slice(0, 19)}</td>
                  <td className="text-xs">{t.system}{isDry ? " · dry" : ""}</td>
                  <td className="font-mono text-xs">{t.symbol}</td>
                  <td className={`text-xs ${t.decision === "open" || t.decision === "buy" || t.decision === "strong-buy" ? "up" : t.decision === "blocked" || t.decision === "close" ? "down" : t.decision === "hold" ? "muted" : ""}`}>{t.decision}</td>
                  <td className="muted text-xs">{t.reason}</td>
                  <td className="muted text-xs font-mono">{inputsTxt}</td>
                  <td className="muted text-xs font-mono">{t.outcome_ref ? String(t.outcome_ref).slice(0, 8) : "—"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Stat({ label, value, valueClass = "", small = false }: { label: string; value: string; valueClass?: string; small?: boolean }) {
  return (
    <div className="card p-3">
      <div className="text-xs text-fg-2 mb-1">{label}</div>
      <div className={`font-mono ${small ? "text-sm" : "text-xl"} ${valueClass}`}>{value}</div>
    </div>
  );
}
