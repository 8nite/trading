"use client";
import useSWR from "swr";
import { useEffect, useState } from "react";

type HealthReport = {
  overall: string;
  sources: { id: string; label: string; href: string; status: string; reason?: string }[];
  generatedAt: string;
};

const fetcher = (url: string) => fetch(url).then((r) => r.json());

const STATUS_COLOR: Record<string, string> = {
  ok: "#26a69a",
  warn: "#f5a623",
  down: "#ef5350",
  stale: "#f5a623",
  pending: "#6b7385",
};

export function HealthBadge() {
  const { data } = useSWR<HealthReport>("/api/health", fetcher, { refreshInterval: 60000, revalidateOnFocus: false });
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 10000);
    return () => clearInterval(t);
  }, []);

  const overall = data?.overall ?? "pending";
  const color = STATUS_COLOR[overall] ?? "#6b7385";
  const ageSec = data ? Math.round((now - new Date(data.generatedAt).getTime()) / 1000) : null;
  const problemCount = data?.sources.filter((s) => s.status !== "ok" && s.status !== "pending").length ?? 0;

  return (
    <span className="font-mono text-xs inline-flex items-center gap-1.5" title={data?.sources.map((s) => `${s.label}: ${s.status}`).join("\n")}>
      <span className="inline-block w-2 h-2 rounded-full" style={{ background: color, boxShadow: `0 0 4px ${color}` }} />
      <span style={{ color }}>{overall.toUpperCase()}</span>
      {problemCount > 0 && <span className="text-fg-2">· {problemCount} issue{problemCount > 1 ? "s" : ""}</span>}
      {ageSec != null && ageSec < 60 && <span className="text-fg-2">· {ageSec}s</span>}
    </span>
  );
}
