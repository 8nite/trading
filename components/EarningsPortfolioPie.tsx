"use client";

// AntV Infographic donut chart (chart-pie-donut-pill-badge) for the overview
// dashboard. One pie chart, two views: Earnings (30d P&L per system) and
// Portfolio (open exposure by asset class). Rendered client-side only.

import { useEffect, useMemo, useRef, useState } from "react";
import { Infographic } from "@antv/infographic";

export type PieDatum = { label: string; value: number };

const EARNINGS_COLORS = "#26a69a #4f46e5 #06b6d4 #f5a623 #ef5350";
const PORTFOLIO_COLORS = "#26a69a #4f46e5 #06b6d4 #f5a623 #ef5350 #8b5cf6";

function fmtUsd(n: number): string {
  const sign = n < 0 ? "-" : "";
  return `${sign}$${Math.abs(n).toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
}

function buildSyntax(title: string, values: { label: string; value: number }[], palette: string, isMoney: boolean): string {
  const rows = values
    .map((v) => `    - label ${v.label}\n      value ${v.value.toFixed(2)}${isMoney ? `\n      desc ${fmtUsd(v.value)}` : ""}`)
    .join("\n");
  return [
    "infographic chart-pie-donut-pill-badge",
    "data",
    `  title ${title}`,
    "  values",
    rows,
    "theme",
    `  palette ${palette}`,
  ].join("\n");
}

export function EarningsPortfolioPie({
  earnings,
  portfolio,
}: {
  /** 30d P&L per system (only available systems). Negative allowed — charted by magnitude. */
  earnings: PieDatum[];
  /** Open exposure by asset class (gross units). */
  portfolio: PieDatum[];
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const infographicRef = useRef<Infographic | null>(null);
  const [view, setView] = useState<"earnings" | "portfolio">("earnings");

  const earningsForChart = useMemo(() => earnings.map((e) => ({ ...e, value: Math.abs(e.value) })), [earnings]);
  const hasEarnings = earningsForChart.some((e) => e.value > 0);
  const hasPortfolio = portfolio.some((p) => p.value > 0);
  const isEmpty = view === "earnings" ? !hasEarnings : !hasPortfolio;

  const syntax = useMemo(() => {
    const isEarnings = view === "earnings";
    return buildSyntax(
      isEarnings ? "Earnings · 30d" : "Portfolio · by asset class",
      isEarnings ? earningsForChart : portfolio,
      isEarnings ? EARNINGS_COLORS : PORTFOLIO_COLORS,
      isEarnings,
    );
  }, [view, earningsForChart, portfolio]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const inf = new Infographic({
      container: el,
      width: "100%",
      height: "100%",
      theme: "dark",
      editable: false,
    });
    infographicRef.current = inf;
    return () => {
      inf.destroy();
      infographicRef.current = null;
    };
  }, []);

  useEffect(() => {
    const inf = infographicRef.current;
    if (!inf || isEmpty) return;
    inf.render(syntax);
  }, [syntax, isEmpty]);

  return (
    <div>
      <div className="flex items-center gap-1 mb-1">
        <button
          onClick={() => setView("earnings")}
          className={`text-xs px-2 py-0.5 rounded border ${view === "earnings" ? "border-line-2 text-fg-1 bg-bg-2" : "border-line-1 text-fg-2 hover:border-line-2"}`}
        >
          Earnings
        </button>
        <button
          onClick={() => setView("portfolio")}
          className={`text-xs px-2 py-0.5 rounded border ${view === "portfolio" ? "border-line-2 text-fg-1 bg-bg-2" : "border-line-1 text-fg-2 hover:border-line-2"}`}
        >
          Portfolio
        </button>
      </div>
      <div ref={containerRef} className="w-full" style={{ height: 300 }} />
      {isEmpty && (
        <div className="text-xs muted text-center pb-2">{view === "earnings" ? "no positive earnings to chart" : "no open positions"}</div>
      )}
    </div>
  );
}
