import { isMongoConfigured, getNews, getNewsScoreSummary } from "@/lib/mongo";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export default async function NewsPage({ searchParams }: { searchParams?: { ticker?: string } }) {
  if (!isMongoConfigured()) {
    return (
      <div>
        <h1 className="text-lg font-medium mb-3">News</h1>
        <div className="card p-6">
          <div className="badge warn mb-3">pending</div>
          <div className="text-sm mb-2">MongoDB not yet provisioned.</div>
          <div className="text-xs muted">See PLAN.md §6.</div>
        </div>
      </div>
    );
  }

  const ticker = searchParams?.ticker?.toUpperCase();
  const [news, summary] = await Promise.allSettled([
    getNews({ limit: 200, ticker }),
    getNewsScoreSummary(),
  ]);

  if (news.status === "rejected") {
    return (
      <div>
        <h1 className="text-lg font-medium mb-3">News</h1>
        <div className="card p-3 border-down/40">
          <div className="text-down text-xs font-mono">{(news as any).reason?.message ?? String((news as any).reason)}</div>
        </div>
      </div>
    );
  }

  const items = news.value as any[];
  const sum = summary.status === "fulfilled" ? summary.value : null;

  return (
    <div>
      <div className="flex items-center justify-between mb-3">
        <h1 className="text-lg font-medium">News</h1>
        {ticker && (
          <div className="text-xs text-fg-2">
            filtered by <span className="font-mono">{ticker}</span> ·{" "}
            <a href="/news" className="text-up">clear</a>
          </div>
        )}
      </div>

      {sum && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-3">
          <Stat label="Articles (7d)" value={sum.total7d.toLocaleString()} />
          <Stat label="Positive" value={sum.positive.toLocaleString()} valueClass="up" />
          <Stat label="Negative" value={sum.negative.toLocaleString()} valueClass="down" />
          <Stat label="Neutral" value={sum.neutral.toLocaleString()} />
        </div>
      )}

      <div className="card overflow-auto max-h-[75vh]">
        {items.length === 0 ? (
          <div className="p-3 muted text-xs">no news</div>
        ) : (
          <table className="tight">
            <thead>
              <tr>
                <th>Published</th>
                <th>Headline</th>
                <th>Tickers</th>
                <th>Sentiment</th>
                <th>Source</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {items.map((n: any, i: number) => {
                const score = Number(n.vader_score ?? n.sentiment_score ?? n.score ?? 0);
                const tickers: string[] = [n.ticker, ...(n.additional_tickers ?? [])].filter(Boolean);
                const pub = n.published_at ?? n.fetched_at ?? n.date;
                return (
                  <tr key={n._id ?? i}>
                    <td className="muted text-xs whitespace-nowrap">{pub ? new Date(pub).toISOString().slice(0, 16).replace("T", " ") : "—"}</td>
                    <td className="text-xs">
                      {n.url ? (
                        <a href={n.url} target="_blank" rel="noreferrer" className="hover:text-up">
                          {n.title ?? n.headline ?? "—"}
                        </a>
                      ) : (n.title ?? n.headline ?? "—")}
                    </td>
                    <td className="text-xs font-mono">
                      {tickers.slice(0, 4).map((t: string) => (
                        <a key={t} href={`/news?ticker=${encodeURIComponent(t)}`} className="mr-1 hover:text-up">{t}</a>
                      ))}
                    </td>
                    <td className={`num ${score > 0.1 ? "up" : score < -0.1 ? "down" : ""}`}>{isFinite(score) ? score.toFixed(2) : "—"}</td>
                    <td className="muted text-xs">{n.source ?? n.publisher ?? "—"}</td>
                    <td className="text-xs">
                      {score > 0.3 && <span className="badge up">bullish</span>}
                      {score < -0.3 && <span className="badge down">bearish</span>}
                      {score >= -0.3 && score <= 0.3 && <span className="badge muted">neutral</span>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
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
