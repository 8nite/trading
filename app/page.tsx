import { Suspense } from "react";
import { cachedMT4Health, cachedHSISummary, cachedStocksSummary, cachedFundOverview, cachedQuality, cachedExposure } from "@/lib/cache";
import { cachedPolymarketSummary, cachedPolymarketLiveSummary, cachedPolymarketLivePnl } from "@/lib/cache";
import { cachedSocialSummary, cachedNewsWire } from "@/lib/cache";
import { isMongoConfigured } from "@/lib/mongo";
import { getHealth } from "@/lib/health";
import { getActionItems } from "@/lib/actions";
import { getPnlRollup, HKD_PER_USD } from "@/lib/pnl";
import { socialStats } from "@/lib/social";
import type { SourceQuality } from "@/lib/dataquality";
import type { AssetClass } from "@/lib/exposure";
import { Sparkline } from "@/components/Sparkline";
import { MarketGlance } from "@/components/MarketGlance";
import { EarningsPortfolioPie, type PieDatum } from "@/components/EarningsPortfolioPie";

export const dynamic = "force-dynamic";
export const revalidate = 0;

type Card = { title: string; href: string; status: string; lines: [string, string][] };

// Streams the cash-reconciled live P&L into the Polymarket card without
// blocking the overview shell (cold Gamma fan-out is seconds, not ms).
async function PolyPnlRow() {
  const pnl = await cachedPolymarketLivePnl().catch(() => null);
  if (!pnl?.available) return null;
  return (
    <tr>
      <td className="muted">live realized P&L</td>
      <td className={`num ${(pnl.realizedPnl ?? 0) >= 0 ? "up" : "down"}`}>{fmtUsd(pnl.realizedPnl)}</td>
    </tr>
  );
}

function fmtUsd(n: number | null | undefined): string {
  if (n == null || !isFinite(n)) return "—";
  const sign = n < 0 ? "-" : "";
  return `${sign}$${Math.abs(n).toLocaleString(undefined, { maximumFractionDigits: 2, minimumFractionDigits: 2 })}`;
}

function fmtHkd(n: number | null | undefined): string {
  if (n == null || !isFinite(n)) return "—";
  const sign = n < 0 ? "-" : "";
  return `${sign}HK$${Math.abs(n).toLocaleString(undefined, { maximumFractionDigits: 2, minimumFractionDigits: 2 })}`;
}

function fmtQty(n: number | null | undefined): string {
  if (n == null || !isFinite(n)) return "—";
  return n.toLocaleString(undefined, { maximumFractionDigits: 2 });
}

const QUALITY_BADGE: Record<string, string> = { trusted: "up", stale: "warn", degraded: "warn", down: "down" };
const ASSET_LABEL: Record<AssetClass, string> = {
  fx: "FX", index: "Index", crypto: "Crypto", equity: "Equity", commodity: "Commodity", option: "Option",
};

export default async function OverviewPage() {
  const [mt4, hsi, stocks, fm, health, actions, pnl, quality, exposure, social, poly, polyLive, newsWire] = await Promise.all([
    cachedMT4Health().catch(() => null),
    cachedHSISummary().catch(() => null),
    cachedStocksSummary().catch(() => null),
    isMongoConfigured() ? cachedFundOverview().catch(() => null) : Promise.resolve(null),
    getHealth(),
    getActionItems(),
    getPnlRollup(),
    cachedQuality().catch(() => null),
    cachedExposure().catch(() => null),
    isMongoConfigured() ? cachedSocialSummary().catch(() => null) : Promise.resolve(null),
    cachedPolymarketSummary().catch(() => null),
    cachedPolymarketLiveSummary().catch(() => null),
    isMongoConfigured() ? cachedNewsWire().catch(() => []) : Promise.resolve([]),
  ]);

  // Social spikes (top volume anomalies) for the overview strip — data the
  // Social card only counts today.
  const spikeTickers = (social?.tickers ?? [])
    .filter((t) => t.spike)
    .sort((a, b) => (b.svc ?? 0) - (a.svc ?? 0))
    .slice(0, 10);

  // Per-system "today" P&L = last byDay30d entry (already in the rollup).
  const todayPnl = [pnl.mt4, pnl.hsi, pnl.fundManager, pnl.polymarket].map((s) => {
    const last = s.available ? s.byDay30d[s.byDay30d.length - 1] : undefined;
    return { system: s.system, date: last?.date ?? null, net: last?.net ?? null };
  });

  const sstats = socialStats(social);

  const healthById = new Map(health.sources.map((s) => [s.id, s]));

  const cards: Card[] = [
    {
      title: "MT4 Signal Strategies",
      href: "/mt4-signals",
      status: healthById.get("mt4")?.status ?? (mt4 ? "ok" : "down"),
      lines: mt4
        ? [
            ["active strategies", String(mt4.strategies.symbols.length)],
            ["bars total", String(mt4.store.bars_total)],
            ["signals (total)", String(mt4.store.signals_total)],
            ["active signals", String(mt4.store.signals_active)],
            ["fresh", String(mt4.runtime.bars?.fresh_symbols.length ?? 0)],
            ["stale", (mt4.runtime.bars?.stale_symbols ?? []).join(",") || "none"],
          ]
        : [["error", "unreachable"]],
    },
    {
      title: "HSI Options",
      href: "/hsi-options",
      status: healthById.get("hsi")?.status ?? "down",
      lines: hsi
        ? [
            ["trade files (7d)", String(hsi.tradeFilesLast7d)],
            ["open positions", String(hsi.openPositions)],
            ["latest trade", hsi.latestTradeDate ?? "—"],
            ["net PnL (7d)", hsi.netPnl7d != null ? fmtHkd(hsi.netPnl7d) : "—"],
          ]
        : [["error", "unreachable"]],
    },
    {
      title: "Stocks (US)",
      href: "/stocks",
      status: healthById.get("stocks")?.status ?? "down",
      lines: stocks
        ? [
            ["tickers", String(stocks.totalTickers)],
            ["with quote", String(stocks.withQuote)],
            ["top score", stocks.topScore != null ? String(stocks.topScore) : "—"],
            ["as of", stocks.asOf],
          ]
        : [["error", "unreachable"]],
    },
    {
      title: "Fund Manager",
      href: "/fund-manager",
      status: healthById.get("fund-manager")?.status ?? "pending",
      lines: fm
        ? [
            ["candidates", String(fm.candidates)],
            ["open positions", String(fm.positions)],
            ["orders", String(fm.orders)],
            ["equity", fm.latestEquity != null ? fmtUsd(Number(fm.latestEquity)) : fm.latestRisk?.equity != null ? fmtUsd(Number(fm.latestRisk.equity)) : "—"],
            ["risk ts", fm.latestEquityTs ?? fm.latestRiskTs ?? "—"],
          ]
        : isMongoConfigured()
          ? [["error", "mongo unreachable"]]
          : [["status", "MongoDB pending"]],
    },
    {
      title: "Social Sentiment",
      href: "/social",
      status: healthById.get("social")?.status ?? "pending",
      lines: social
        ? [
            ["tracked", String(sstats.tracked)],
            ["with data", String(sstats.withData)],
            ["volume spikes", String(sstats.spikes)],
            ["crowd flags", String(sstats.crowd)],
            ["avg polarity", sstats.avgPolarity != null ? `${sstats.avgPolarity > 0 ? "+" : ""}${sstats.avgPolarity.toFixed(2)}` : "—"],
            ["sources", (social.meta?.sources ?? []).join("+") || "—"],
          ]
        : isMongoConfigured()
          ? [["status", "run scripts/pull-social.py"]]
          : [["status", "MongoDB pending"]],
    },
    {
      title: "News",
      href: "/news",
      status: healthById.get("news")?.status ?? "pending",
      lines: isMongoConfigured()
        ? [["status", "ok — click to browse"], ["latest", healthById.get("news")?.ageHours != null ? `${Math.round(healthById.get("news")!.ageHours!)}h ago` : "—"]]
        : [["status", "MongoDB pending"]],
    },
    {
      title: "Polymarket",
      href: "/polymarket",
      status: healthById.get("polymarket")?.status ?? (poly ? "ok" : "down"),
      lines: poly
        ? [
            ["paper equity", fmtUsd(poly.broker.equity)],
            ["paper realized", fmtUsd(poly.broker.realized_pnl)],
            ["paper open", String(poly.positions.length)],
            ["live ledger rows", polyLive ? String(polyLive.status?.total_fills ?? polyLive.fills.length) : "needs engine redeploy"],
            ["venue-accepted (FOK)", polyLive ? String(polyLive.filledCount) : "—"],
            ["rejected pre-venue", polyLive ? String(polyLive.rejectedCount) : "—"],
            ["live committed (order basis)", polyLive ? fmtUsd(polyLive.notionalCommittedUsd) : "—"],
            ["live today (UTC) vs cap", polyLive?.status ? `${fmtUsd(polyLive.status.live_notional_today_usd)} / ${fmtUsd(polyLive.status.daily_cap_usd)}` : "—"],
            ["live halt", polyLive?.status?.halt ? `⛔ ${polyLive.status.halt.reason.slice(0, 60)}` : polyLive ? "clear" : "—"],
            ["latency med/p95", poly.latencyMs ? `${Math.round(poly.latencyMs.median_ms)} / ${Math.round(poly.latencyMs.p95_ms)} ms` : "—"],
          ]
        : [["error", "unreachable"]],
    },
  ];

  const sevColor: Record<string, string> = { critical: "down", warning: "warn", info: "muted" };

  // Combined daily P&L series for the rollup sparkline (normalized to USD)
  const combinedByDay: Record<string, number> = {};
  for (const s of [pnl.mt4, pnl.hsi, pnl.fundManager, pnl.polymarket]) {
    if (!s.available) continue;
    const div = s === pnl.hsi ? HKD_PER_USD : 1;
    for (const d of s.byDay30d) combinedByDay[d.date] = (combinedByDay[d.date] ?? 0) + d.net / div;
  }
  const combinedSeries = Object.entries(combinedByDay).sort((a, b) => a[0].localeCompare(b[0])).map(([, v]) => v);

  // Compact exposure summary
  const expOpenLegs = exposure?.openLegsTotal ?? 0;
  const expConcCount = exposure?.concentrationFlags.length ?? 0;

  // Pie chart data: earnings (30d P&L per available system, USD) + portfolio (asset classes)
  const pieEarnings = [pnl.mt4, pnl.hsi, pnl.fundManager, pnl.polymarket]
    .filter((s) => s.available && s.total30d != null && s.total30d !== 0)
    .map((s) => ({ label: s.system, value: s === pnl.hsi ? s.total30d! / HKD_PER_USD : s.total30d! }));
  const expClasses = exposure?.systems.flatMap((sys) =>
    sys.available
      ? (Object.entries(sys.byAssetClass) as [AssetClass, { grossQty: number; netQty: number; count: number }][])
          .filter(([, v]) => v.grossQty > 0)
          .map(([k, v]) => ({ label: ASSET_LABEL[k], value: v.grossQty }))
      : []
  );
  const piePortfolio = (expClasses ?? []).reduce<PieDatum[]>((acc, c) => {
    const ex = acc.find((a) => a.label === c.label);
    if (ex) ex.value += c.value;
    else acc.push({ label: c.label, value: c.value });
    return acc;
  }, []);

  return (
    <div>
      <div className="flex items-center justify-between mb-3">
        <h1 className="text-lg font-medium">Overview</h1>
        <span className="text-xs text-fg-2">generated in {health.fetchMs}ms · {new Date(health.generatedAt).toISOString().slice(0, 19).replace("T", " ")}Z</span>
      </div>

      {/* Attention Required */}
      {actions.length > 0 && (
        <div className="card mb-3">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
            <span>Attention Required ({actions.length})</span>
            <span className="normal-case tracking-normal text-fg-2">auto-detected · click to drill in</span>
          </div>
          <div className="p-2 grid grid-cols-1 md:grid-cols-2 gap-2">
            {actions.map((a) => (
              <a key={a.id} href={a.href} className="block p-2 rounded hover:bg-[#161b25] border border-transparent hover:border-line-1">
                <div className="flex items-center gap-2 mb-0.5">
                  <span className={`badge ${sevColor[a.severity]}`}>{a.severity}</span>
                  <span className="text-xs text-fg-2">{a.system}</span>
                </div>
                <div className="text-xs font-medium">{a.title}</div>
                <div className="text-xs muted mt-0.5">{a.detail}</div>
              </a>
            ))}
          </div>
        </div>
      )}

      {/* Market at a Glance */}
      <MarketGlance />

      {/* Social spikes strip — loudest volume anomalies right now */}
      {spikeTickers.length > 0 && (
        <div className="card mb-3 px-3 py-2 flex items-center gap-2 flex-wrap">
          <span className="text-xs uppercase tracking-wider text-fg-2">Social spikes</span>
          {spikeTickers.map((t) => (
            <a key={t.symbol} href="/social" className="text-xs px-1.5 py-0.5 rounded border border-line-1 hover:border-line-2">
              <b>{t.symbol}</b>{" "}
              <span className={(t.polarity ?? 0) > 0 ? "up" : (t.polarity ?? 0) < 0 ? "down" : "muted"}>
                {(t.polarity ?? 0) > 0 ? "▲" : (t.polarity ?? 0) < 0 ? "▼" : "●"} {t.svc != null ? t.svc.toFixed(1) : ""}
              </span>
              {t.crowd && <span className="text-warn"> crowd</span>}
            </a>
          ))}
        </div>
      )}

      {/* Portfolio Pulse — compact P&L + exposure summary */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
          <span>Portfolio Pulse</span>
          <span className="normal-case tracking-normal text-fg-2">
            {expOpenLegs} open leg(s){expConcCount > 0 && <span className="text-warn"> · {expConcCount} concentration</span>}
          </span>
        </div>
        <div className="p-2 grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-2">
          {[pnl.mt4, pnl.hsi, pnl.fundManager, pnl.polymarket].map((s) => {
            const fmt = s === pnl.hsi ? fmtHkd : fmtUsd;
            return (
              <div key={s.system} className="p-2 rounded border border-line-1">
                <div className="text-xs text-fg-2 mb-0.5">{s.system}</div>
                {s.available ? (
                  <>
                    <div className="text-base font-mono">
                      <span className={(s.total30d ?? 0) >= 0 ? "up" : "down"}>{fmt(s.total30d)}</span>
                      <span className="text-xs text-fg-2 ml-1">30d</span>
                    </div>
                    <div className="text-xs text-fg-2 mt-0.5">
                      7d: <span className={(s.total7d ?? 0) >= 0 ? "up" : "down"}>{fmt(s.total7d)}</span>
                      {s.winRate30d != null && <> · WR {(s.winRate30d * 100).toFixed(0)}%</>}
                    </div>
                    {(() => { const td = todayPnl.find((x) => x.system === s.system); return td?.net != null ? (
                      <div className="text-xs text-fg-2 mt-0.5">
                        today ({td.date?.slice(5)}): <span className={td.net >= 0 ? "up" : "down"}>{fmt(td.net)}</span>
                      </div>) : null; })()}
                  </>
                ) : (
                  <div className="text-xs muted">{s.reason ?? "unavailable"}</div>
                )}
              </div>
            );
          })}
          <div className="p-2 rounded border border-line-1">
            <div className="text-xs text-fg-2 mb-0.5">Combined</div>
            <div className="text-base font-mono">
              <span className={pnl.combined30d >= 0 ? "up" : "down"}>{fmtUsd(pnl.combined30d ?? 0)}</span>
              <span className="text-xs text-fg-2 ml-1">30d</span>
            </div>
            <div className="text-xs text-fg-2 mt-0.5">
              7d: <span className={pnl.combined7d >= 0 ? "up" : "down"}>{fmtUsd(pnl.combined7d ?? 0)}</span>
            </div>
          </div>
        </div>
        {/* Combined sparkline strip */}
        {combinedSeries.length >= 2 && (
          <div className="px-3 pb-2">
            <Sparkline data={combinedSeries} width={800} height={32} />
          </div>
        )}
      </div>

      {/* Open Book + News Wire — what's actually on, and what's moving */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 mb-3">
        <div className="card">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
            <span>Open Book ({exposure?.legs.length ?? 0})</span>
            <span className="normal-case tracking-normal text-fg-2">every open leg, all systems</span>
          </div>
          <div className="overflow-x-auto">
            <table className="tight w-full">
              <thead>
                <tr className="text-xs text-fg-2">
                  <th className="text-left py-1 px-2">System</th>
                  <th className="text-left px-2">Symbol</th>
                  <th className="text-right px-2">Dir</th>
                  <th className="text-right px-2">Qty</th>
                  <th className="text-right px-2">Notional</th>
                </tr>
              </thead>
              <tbody>
                {(exposure?.legs ?? []).slice(0, 20).map((l, i) => (
                  <tr key={i} className="border-t border-line-1">
                    <td className="py-1 px-2 text-xs">{l.system}</td>
                    <td className="px-2 text-xs font-medium">{l.symbol}</td>
                    <td className={`text-right px-2 text-xs ${l.direction === "long" ? "up" : "down"}`}>{l.direction === "long" ? "LONG" : "SHORT"}</td>
                    <td className="text-right num text-xs px-2">{fmtQty(l.qty)} {l.unit}</td>
                    <td className="text-right num text-xs px-2">{l.notionalUsd != null ? fmtUsd(l.notionalUsd) : "—"}</td>
                  </tr>
                ))}
                {(exposure?.legs.length ?? 0) === 0 && (
                  <tr><td colSpan={5} className="px-2 py-2 text-xs muted">flat — no open legs</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
        <div className="card">
          <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
            <span>News Wire</span>
            <a href="/news" className="normal-case tracking-normal text-fg-2 hover:text-fg-0">all news →</a>
          </div>
          <div className="p-2 space-y-1.5">
            {newsWire.map((n) => (
              <div key={n._id} className="flex items-baseline gap-2">
                <span className="text-xs muted shrink-0">{n.published_at ? n.published_at.slice(5, 16).replace("T", " ") : "—"}</span>
                {n.ticker && <span className="text-xs px-1.5 py-0.5 rounded border border-line-1 shrink-0">{n.ticker}</span>}
                {n.url ? (
                  <a href={n.url} target="_blank" rel="noreferrer" className="text-xs hover:text-fg-0 line-clamp-2">{n.title}</a>
                ) : (
                  <span className="text-xs line-clamp-2">{n.title}</span>
                )}
              </div>
            ))}
            {newsWire.length === 0 && <div className="text-xs muted">no recent articles</div>}
          </div>
        </div>
      </div>

      {/* Earnings & Portfolio — AntV Infographic donut */}
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex justify-between">
          <span>Earnings &amp; Portfolio</span>
          <span className="normal-case tracking-normal text-fg-2">AntV Infographic · donut</span>
        </div>
        <div className="p-2">
          <EarningsPortfolioPie earnings={pieEarnings} portfolio={piePortfolio} />
        </div>
      </div>

      {/* System Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 mb-3">
        {cards.map((c) => {
          const sh = healthById.get(c.href.slice(1));
          return (
            <a key={c.href} href={c.href} className="card p-3 block hover:border-line-2">
              <div className="flex items-center justify-between mb-2">
                <span className="text-sm font-medium">{c.title}</span>
                <span className={`badge ${c.status === "ok" ? "up" : c.status === "warn" || c.status === "stale" ? "warn" : c.status === "down" ? "down" : "muted"}`}>
                  {c.status}
                </span>
              </div>
              {sh?.reason && <div className="text-xs text-warn mb-2">{sh.reason}</div>}
              <table className="tight">
                <tbody>
                  {c.lines.map(([k, v], i) => (
                    <tr key={i}>
                      <td className="muted">{k}</td>
                      <td className="num">{v}</td>
                    </tr>
                  ))}
                  {c.href === "/polymarket" && (
                    <Suspense fallback={<tr><td className="muted">live realized P&L</td><td className="num">…</td></tr>}>
                      <PolyPnlRow />
                    </Suspense>
                  )}
                </tbody>
              </table>
            </a>
          );
        })}
      </div>

      {/* Diagnostics — collapsible detail panels */}
      <details className="card mb-3" open={!!(quality && quality.sources.some((s: SourceQuality) => s.level !== "trusted"))}>
        <summary className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 cursor-pointer hover:bg-bg-2 flex justify-between items-center select-none">
          <span>Data Quality {quality && <span className={`badge ${QUALITY_BADGE[quality.overall] ?? "muted"} ml-1`}>{quality.overall}</span>}</span>
          <span className="normal-case tracking-normal text-fg-2">{quality ? `${quality.sources.length} sources · ${quality.fetchMs}ms` : ""}</span>
        </summary>
        {quality && (
          <div className="p-2 grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2">
            {quality.sources.map((s: SourceQuality) => {
              const fails = s.checks.filter((c) => !c.pass);
              return (
                <div key={s.id} className="p-2 rounded border border-line-1">
                  <div className="flex items-center justify-between mb-1">
                    <span className="text-xs font-medium">{s.label}</span>
                    <span className={`badge ${QUALITY_BADGE[s.level] ?? "muted"}`}>{s.level}</span>
                  </div>
                  {s.reason && <div className="text-xs text-warn mb-1">{s.reason}</div>}
                  {s.ageHours != null && <div className="text-xs muted">age {Math.round(s.ageHours)}h</div>}
                  {fails.length > 0 ? (
                    <ul className="text-xs down mt-1 space-y-0.5">
                      {fails.map((c, i) => (
                        <li key={i}>✗ {c.name}{c.detail ? ` — ${c.detail}` : ""}</li>
                      ))}
                    </ul>
                  ) : (
                    <div className="text-xs up mt-1">{s.checks.length} checks passed</div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </details>

      {exposure && (
      <details className="card mb-3">
        <summary className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 cursor-pointer hover:bg-bg-2 flex justify-between items-center select-none">
          <span>Cross-System Exposure <span className="text-fg-2 normal-case tracking-normal">· {exposure.openLegsTotal} open leg(s)</span></span>
          {process.env.DEEPCOPY_ENABLED && <span className="normal-case tracking-normal text-warn">DeepCopy follower: not connected</span>}
        </summary>
        <div className="overflow-x-auto">
          <table className="tight w-full">
            <thead>
              <tr className="text-xs text-fg-2">
                <th className="text-left py-1 px-2">System</th>
                <th className="text-right px-2">Open</th>
                <th className="text-right px-2">Gross</th>
                <th className="text-right px-2">Net</th>
                <th className="text-right px-2">Notional (USD)</th>
                <th className="text-left px-2">By class</th>
              </tr>
            </thead>
            <tbody>
              {exposure.systems.map((sys) => (
                <tr key={sys.system} className="border-t border-line-1">
                  <td className="py-1 px-2">
                    <span className="text-xs font-medium">{sys.system}</span>
                    {sys.reason && <span className="text-xs muted block">{sys.reason}</span>}
                  </td>
                  <td className="text-right num text-xs px-2">{sys.available ? sys.openCount : "—"}</td>
                  <td className="text-right num text-xs px-2">{sys.available ? `${fmtQty(sys.grossQty)} ${sys.unit}` : "—"}</td>
                  <td className={`text-right num text-xs px-2 ${sys.netQty > 0 ? "up" : sys.netQty < 0 ? "down" : ""}`}>
                    {sys.available ? `${sys.netQty > 0 ? "+" : ""}${fmtQty(sys.netQty)} ${sys.unit}` : "—"}
                  </td>
                  <td className="text-right num text-xs px-2">{sys.grossNotionalUsd != null ? fmtUsd(sys.grossNotionalUsd) : "—"}</td>
                  <td className="text-xs px-2 muted">
                    {(Object.entries(sys.byAssetClass) as [AssetClass, { count: number }][])
                      .filter(([, v]) => v.count > 0)
                      .map(([k, v]) => `${ASSET_LABEL[k]}×${v.count}`)
                      .join(" · ") || "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {exposure.concentrationFlags.length > 0 && (
          <div className="px-3 py-2 border-t border-line-1">
            <div className="text-xs down mb-1">⚠ Concentration (&gt;25% of system gross)</div>
            <div className="flex flex-wrap gap-2">
              {exposure.concentrationFlags.slice(0, 8).map((f, i) => (
                <span key={i} className="text-xs px-1.5 py-0.5 rounded border border-line-1">
                  {f.system}: <b>{f.symbol}</b> {(f.pctOfSystemGross * 100).toFixed(0)}% ({fmtQty(f.grossQty)})
                </span>
              ))}
            </div>
          </div>
        )}

        {exposure.topSymbols.length > 0 && (
          <div className="px-3 py-2 border-t border-line-1">
            <div className="text-xs text-fg-2 mb-1">Top symbols by gross size</div>
            <div className="flex flex-wrap gap-2">
              {exposure.topSymbols.slice(0, 10).map((t) => (
                <span key={t.symbol} className="text-xs px-1.5 py-0.5 rounded border border-line-1">
                  <b>{t.symbol}</b> <span className="muted">{ASSET_LABEL[t.assetClass]}</span>{" "}
                  {fmtQty(t.grossQty)}{" "}
                  <span className={t.netQty > 0 ? "up" : t.netQty < 0 ? "down" : "muted"}>
                    net {t.netQty > 0 ? "+" : ""}{fmtQty(t.netQty)}
                  </span>
                </span>
              ))}
            </div>
          </div>
        )}
      </details>
      )}
    </div>
  );
}
