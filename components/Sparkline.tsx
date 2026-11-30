// Dependency-free SVG sparkline. Server-renderable (no client JS weight).

type Dataset = { data: number[]; color: string; label?: string };

export function Sparkline({
  data,
  width = 240,
  height = 48,
  color,
  fillOpacity = 0.1,
  showZero = true,
  datasets,
  legend,
  fluid = false,
}: {
  data?: number[];
  width?: number;
  height?: number;
  color?: string;
  fillOpacity?: number;
  showZero?: boolean;
  datasets?: Dataset[];
  legend?: { label: string; color: string }[];
  fluid?: boolean;
}) {
  const series: Dataset[] = datasets ?? (data ? [{ data, color: color ?? (data[data.length - 1] >= 0 ? "#26a69a" : "#ef5350") }] : []);
  if (!series.length || !series[0].data.length) return <div className="muted text-xs">no data</div>;

  const allVals = series.flatMap((s) => s.data);
  const globalMin = Math.min(...allVals, showZero ? 0 : Infinity);
  const globalMax = Math.max(...allVals, showZero ? 0 : -Infinity);
  const range = globalMax - globalMin || 1;
  const pad = 2;
  const w = width - pad * 2;
  const h = height - pad * 2;

  const zeroY = pad + h - ((0 - globalMin) / range) * h;

  const paths = series.map((s) => {
    const xStep = s.data.length > 1 ? w / (s.data.length - 1) : w;
    const pts = s.data.map((v, i) => {
      const x = pad + i * xStep;
      const y = pad + h - ((v - globalMin) / range) * h;
      return [x, y] as const;
    });
    const linePath = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
    const areaPath = `${linePath} L${pts[pts.length - 1][0].toFixed(1)},${(pad + h).toFixed(1)} L${pts[0][0].toFixed(1)},${(pad + h).toFixed(1)} Z`;
    const lastPt = pts[pts.length - 1];
    return { linePath, areaPath, lastPt, stroke: s.color };
  });

  return (
    <div className={fluid ? "w-full" : undefined}>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        style={fluid ? { width: "100%", height, display: "block" } : { width, height }}
        preserveAspectRatio={fluid ? "none" : "xMidYMid meet"}
        className="block"
        role="img"
      >
        {showZero && globalMin < 0 && globalMax > 0 && (
          <line x1={pad} y1={zeroY} x2={width - pad} y2={zeroY} stroke="#2a3344" strokeWidth={0.5} strokeDasharray="2,2" />
        )}
        {paths.map((p, i) => (
          <g key={i}>
            {series.length === 1 && <path d={p.areaPath} fill={p.stroke} fillOpacity={fillOpacity} stroke="none" />}
            <path d={p.linePath} fill="none" stroke={p.stroke} strokeWidth={1.5} vectorEffect={fluid ? "non-scaling-stroke" : undefined} />
            <circle cx={p.lastPt[0]} cy={p.lastPt[1]} r={1.8} fill={p.stroke} />
          </g>
        ))}
      </svg>
      {legend && legend.length > 1 && (
        <div className="flex gap-4 mt-1 text-xs">
          {legend.map((l) => (
            <span key={l.label} className="flex items-center gap-1">
              <span className="inline-block w-3 h-0.5 rounded" style={{ backgroundColor: l.color }} />
              <span className="text-fg-2">{l.label}</span>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
