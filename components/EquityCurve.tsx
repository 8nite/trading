// Shared equity-curve card for every trade tab. Dumb: callers compute the
// series (cumulative realized P&L via lib/equity, or absolute equity levels)
// and pass a summary node with the headline stats.

import { Sparkline } from "./Sparkline";

export function EquityCurve({
  title,
  series,
  summary,
  footnote,
  height = 80,
  color,
}: {
  title: string;
  series: number[];
  summary?: React.ReactNode;
  footnote?: string;
  height?: number;
  color?: string;
}) {
  const valid = series.filter(Number.isFinite);
  if (valid.length === 0) {
    return (
      <div className="card mb-3">
        <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2">{title}</div>
        <div className="p-3 muted text-xs">no closed trades in range</div>
      </div>
    );
  }
  const last = valid[valid.length - 1];
  const stroke = color ?? (last >= 0 ? "#26a69a" : "#ef5350");
  return (
    <div className="card mb-3">
      <div className="px-3 py-2 border-b border-line-1 text-xs uppercase tracking-wider text-fg-2 flex flex-wrap gap-x-3 gap-y-1 justify-between">
        <span>{title}</span>
        {summary != null && <span className="normal-case tracking-normal">{summary}</span>}
      </div>
      <div className="p-3 w-full">
        <Sparkline data={valid} width={900} height={height} color={stroke} showZero fluid />
      </div>
      {footnote && <div className="px-3 pb-2 text-xs muted">{footnote}</div>}
    </div>
  );
}
