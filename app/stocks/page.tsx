import { getStocksSummary, getTopStocks, getStocksQuoteMap } from "@/lib/stocks";
import { cachedSocialSummary } from "@/lib/cache";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export default async function StocksPage() {
  const [summary, top, social] = await Promise.allSettled([
    getStocksSummary(),
    getTopStocks({ limit: 100 }),
    cachedSocialSummary().catch(() => null),
  ]);

  const s = summary.status === "fulfilled" ? summary.value : null;
  const err = summary.status === "rejected" ? String((summary as any).reason?.message) : null;
  const t = top.status === "fulfilled" ? top.value : { rows: [], columns: [] };

  const socialMap = new Map((social.status === "fulfilled" ? social.value?.tickers ?? [] : []).map((x) => [x.symbol, x]));

  // Fetch latest quote for each top symbol (best-effort)
  const quoteMap: Record<string, { close: number; date: string }> = await getStocksQuoteMap(t.rows.map((r) => r.symbol)).catch(() => ({}));

  return (
    <div>
      <h1 className="text-lg font-medium mb-3">Stocks (US)</h1>

      {err && (
        <div className="card p-3 mb-3 border-down/40">
          <div className="text-down text-xs font-mono">{err}</div>
        </div>
      )}

      {s && (
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3 mb-3">
          <Stat label="Total Tickers" value={s.totalTickers.toLocaleString()} />
          <Stat label="Active" value={s.activeTickers.toLocaleString()} />
          <Stat label="With Quote" value={s.withQuote.toLocaleString()} />
          <Stat label="With Analysis" value={s.withAnalysis.toLocaleString()} />
          <Stat label="Top Score" value={s.topScore != null ? String(s.topScore) : "—"} valueClass={s.topScore != null ? "up" : ""} />
          <Stat label="As of" value={s.asOf} />
        </div>
      )}

      <div className="card">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
          <span>Top {t.rows.length} by analysis score</span>
          <span className="text-fg-2 normal-case tracking-normal">min score = 0 (showing positive scores only)</span>
        </div>
        <div className="overflow-auto max-h-[70vh]">
          {t.rows.length === 0 ? (
            <div className="p-3 muted text-xs">
              {err ?? "No analysis rows. Source: ~/financial-assistance/stockAnalyst/data/stock-analyst.sqlite"}
            </div>
          ) : (
            <table className="tight">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Score</th>
                  <th>Social</th>
                  <th>Sector</th>
                  <th>Pass</th>
                  <th>Fail</th>
                  <th>Last Close</th>
                  <th>Quote Date</th>
                  <th>Analysis Updated</th>
                </tr>
              </thead>
              <tbody>
                {t.rows.map((r) => {
                  const q = quoteMap[r.symbol];
                  const soc = socialMap.get(r.symbol);
                  return (
                    <tr key={r.symbol}>
                      <td className="font-mono">{r.symbol}</td>
                      <td className={`num ${r.score >= 70 ? "up" : r.score <= 30 ? "down" : ""}`}>{r.score}</td>
                      <td className="text-xs">
                        {soc ? (
                          <a href={`/social?ticker=${r.symbol}`} className="hover:underline">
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
                      <td className="muted text-xs">{r.sector}</td>
                      <td className="num up">{r.passed}</td>
                      <td className="num down">{r.failed}</td>
                      <td className="num">{q ? q.close.toFixed(2) : "—"}</td>
                      <td className="muted text-xs">{q?.date ?? "—"}</td>
                      <td className="muted text-xs">{r.updated?.slice(0, 16)}</td>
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
