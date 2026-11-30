"use client";
import useSWR from "swr";
import type { MarketReport, MarketQuote, MarketGroup } from "@/lib/market";
import { Sparkline } from "./Sparkline";

const fetcher = (url: string) => fetch(url).then((r) => r.json());

export function MarketGlance() {
  const { data, error } = useSWR<MarketReport>("/api/market", fetcher, {
    refreshInterval: 60000,
    revalidateOnFocus: false,
  });

  if (error && !data) {
    return (
      <div className="card p-3 mb-3">
        <div className="text-down text-xs font-mono">market feed: {String(error.message ?? error)}</div>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="mb-3">
        <div className="flex items-center justify-between mb-2">
          <h2 className="text-sm font-medium">Market at a Glance</h2>
          <span className="text-xs text-fg-2">loading…</span>
        </div>
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-2">
          {[...Array(5)].map((_, i) => (
            <div key={i} className="card p-2 animate-pulse" style={{ minHeight: 96 }}>
              <div className="h-3 w-16 bg-bg-3 rounded mb-2" />
              <div className="h-4 w-20 bg-bg-3 rounded mb-1" />
              <div className="h-3 w-12 bg-bg-3 rounded" />
            </div>
          ))}
        </div>
      </div>
    );
  }

  const b = data.breadth;

  return (
    <div className="mb-3">
      <div className="flex items-center justify-between mb-2 flex-wrap gap-2">
        <h2 className="text-sm font-medium">Market at a Glance</h2>
        <div className="flex items-center gap-3 text-xs">
          {/* Breadth strip */}
          <span className="flex items-center gap-1.5">
            <BreadthBar up={b.up} down={b.down} flat={b.flat} unavailable={b.unavailable} total={b.total} />
          </span>
          <span className="text-fg-2">
            <span className="up">{b.up} up</span>
            {" · "}
            <span className="down">{b.down} down</span>
            {b.unavailable > 0 && <span className="text-fg-3"> · {b.unavailable} n/a</span>}
          </span>
          <span className="text-fg-3">{data.fetchMs}ms</span>
        </div>
      </div>
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-2">
        {data.groups.map((g) => (
          <MarketGroupCard key={g.id} group={g} />
        ))}
      </div>
    </div>
  );
}

function BreadthBar({ up, down, flat, unavailable, total }: { up: number; down: number; flat: number; unavailable: number; total: number }) {
  if (total === 0) return null;
  const upPct = (up / total) * 100;
  const downPct = (down / total) * 100;
  const flatPct = ((flat + unavailable) / total) * 100;
  return (
    <span className="inline-flex h-2 w-20 rounded overflow-hidden bg-bg-3" role="img" aria-label={`${up} up, ${down} down, ${flat} flat`}>
      <span style={{ width: `${upPct}%`, background: "#26a69a" }} />
      <span style={{ width: `${flatPct}%`, background: "#2a3344" }} />
      <span style={{ width: `${downPct}%`, background: "#ef5350" }} />
    </span>
  );
}

function MarketGroupCard({ group }: { group: MarketGroup }) {
  const available = group.quotes.filter((q) => q.available);
  const allDown = available.length > 0 && available.every((q) => (q.changePct ?? 0) < 0);
  const allUp = available.length > 0 && available.every((q) => (q.changePct ?? 0) > 0);

  return (
    <div
      className={`card overflow-hidden transition-colors duration-200 hover:border-line-2 ${
        allUp ? "border-up/20" : allDown ? "border-down/20" : ""
      }`}
    >
      <div className="px-2.5 py-1.5 border-b border-line-1 flex items-center justify-between">
        <span className="text-xs font-medium text-fg-1">{group.label}</span>
        {available.length === 0 && <span className="text-xs text-fg-3">n/a</span>}
      </div>
      <div className="p-2 space-y-1.5">
        {group.quotes.map((q) => (
          <QuoteRow key={q.symbol} quote={q} />
        ))}
      </div>
    </div>
  );
}

function QuoteRow({ quote: q }: { quote: MarketQuote }) {
  if (!q.available) {
    return (
      <div className="flex items-center justify-between">
        <div>
          <div className="text-xs font-mono text-fg-2">{q.symbol}</div>
          <div className="text-xs text-fg-3">{q.reason ?? "n/a"}</div>
        </div>
        <span className="text-xs text-fg-3">—</span>
      </div>
    );
  }

  const dir = q.changePct == null ? "" : q.changePct > 0.01 ? "up" : q.changePct < -0.01 ? "down" : "muted";
  const sparkColor = dir === "up" ? "#26a69a" : dir === "down" ? "#ef5350" : "#6b7385";

  const content = (
    <div className="flex items-center justify-between gap-2 group/row">
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-1.5">
          <span className="text-xs font-mono text-fg-0">{q.label}</span>
        </div>
        <div className="flex items-baseline gap-1.5">
          <span className={`text-sm font-mono num ${dir}`}>
            {fmtPrice(q.price, q.assetClass)}
          </span>
          <span className={`text-xs num ${dir}`}>
            {q.changePct != null ? `${q.changePct >= 0 ? "+" : ""}${q.changePct.toFixed(2)}%` : "—"}
          </span>
        </div>
      </div>
      {q.series.length >= 2 && (
        <Sparkline
          data={q.series}
          width={56}
          height={24}
          color={sparkColor}
          fillOpacity={0.08}
          showZero={false}
        />
      )}
    </div>
  );

  if (q.href) {
    return (
      <a href={q.href} className="block rounded hover:bg-bg-2 px-1 -mx-1 transition-colors cursor-pointer">
        {content}
      </a>
    );
  }
  return content;
}

function fmtPrice(price: number | null, assetClass: string): string {
  if (price == null || !isFinite(price)) return "—";
  if (assetClass === "fx") return price.toFixed(4);
  if (price >= 10000) return price.toLocaleString(undefined, { maximumFractionDigits: 0 });
  if (price >= 100) return price.toFixed(2);
  return price.toFixed(2);
}
