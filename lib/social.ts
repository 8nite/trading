// Social trading impact — reads from the trading_dashboard mirror.
// Populated by scripts/pull-social.py via POST /api/ingest/social.
// Primary signal: SVC = polarity × volume-change (arXiv 2508.02089 / Springer 2023):
//   polarity alone is contemporaneous; polarity × volume spike predicts next-day returns.

import { getDb } from "./mongo";

export type SocialTicker = {
  symbol: string;
  msgs: number;
  bull: number;
  bear: number;
  neutral: number;
  polarity: number | null; // (bull - bear) / msgs
  svc: number | null; // polarity × volumeChange
  volumeChange: number | null; // msgs vs 20d rolling baseline (1.0 = at baseline)
  sentimentChange: number | null; // StockTwits-provided Δ vs prior period
  spike: boolean; // volume ≥ 3× baseline
  crowd: boolean; // extreme polarity + huge volume (fade risk)
  gdeltTone: number | null; // GDELT news tone overlay
  mt4Symbol: string | null; // MT4 strategy symbol this instrument backs (e.g. WTI → USO)
  sources: string[];
};

export type SocialMessage = {
  id: string;
  symbol: string;
  body: string;
  sentiment: "bullish" | "bearish" | "neutral" | null;
  created_at: string;
  source: string;
};

export type SocialSummary = {
  asOf: string | null;
  tickers: SocialTicker[];
  meta: { universe: number; sources: string[]; errors: string[] };
};

export type SocialHistoryPoint = {
  date: string;
  msgs: number;
  polarity: number | null;
  svc: number | null;
  spike: boolean;
};

export type SocialTrade = {
  signal_id: string;
  symbol: string;
  direction: "LONG" | "SHORT";
  timeframe: string;
  entry: number;
  sl: number;
  tp: number;
  svc_at_entry: number | null;
  polarity_at_entry: number | null;
  triggered_at: string;
  expires_at: string;
  status: "OPEN" | "CLOSED";
  closed_at?: string;
  close_reason?: "time-stop" | "svc-flip" | "svc-decay" | string;
};

export type SocialTradeState = {
  asOf: string | null;
  dryrun: boolean;
  trades: SocialTrade[];
  readings: Record<string, Record<string, unknown>>;
  publish_failures: number;
};

export type DecisionTrace = {
  id: string;
  ts: string;
  system: string;
  symbol: string;
  decision: string;
  reason: string;
  inputs: Record<string, unknown>;
  config: Record<string, unknown>;
  outcome_ref: string | null;
  outcome: unknown;
};

export async function getDecisionTraces(limit = 200, system?: string): Promise<DecisionTrace[]> {
  const db = await getDb();
  const q: any = system ? { system } : {};
  const rows = await db
    .collection("decision_traces")
    .find(q)
    .sort({ ts: -1 })
    .limit(limit)
    .toArray()
    .catch(() => []);
  return rows.map((r) => ({
    id: String(r._id),
    ts: r.ts ?? "",
    system: r.system ?? "",
    symbol: r.symbol ?? "",
    decision: r.decision ?? "",
    reason: r.reason ?? "",
    inputs: r.inputs ?? {},
    config: r.config ?? {},
    outcome_ref: r.outcome_ref ?? null,
    outcome: r.outcome ?? null,
  }));
}

export async function getSocialTradeState(): Promise<SocialTradeState | null> {
  const db = await getDb();
  const snap = await db.collection("social_trades").find({ _id: "state" as any }).limit(1).next().catch(() => null);
  if (!snap) return null;
  return {
    asOf: snap.asOf ?? null,
    dryrun: snap.dryrun !== false,
    trades: Array.isArray(snap.trades) ? snap.trades : [],
    readings: snap.readings ?? {},
    publish_failures: snap.publish_failures ?? 0,
  };
}

export async function getSocialSummary(): Promise<SocialSummary | null> {
  const db = await getDb();
  const snap = await db.collection("social_snapshot").find({ _id: "latest" as any }).limit(1).next().catch(() => null);
  if (!snap) return null;
  return {
    asOf: snap.asOf ?? null,
    tickers: Array.isArray(snap.tickers) ? snap.tickers : [],
    meta: snap.meta ?? { universe: 0, sources: [], errors: [] },
  };
}

export async function getSocialHistory(symbol: string, days = 21): Promise<SocialHistoryPoint[]> {
  const db = await getDb();
  const cutoff = new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);
  const rows = await db
    .collection("social_daily")
    .find({ symbol: symbol.toUpperCase(), date: { $gte: cutoff } })
    .sort({ date: 1 })
    .toArray()
    .catch(() => []);
  return rows.map((r) => ({
    date: r.date,
    msgs: r.msgs ?? 0,
    polarity: r.polarity ?? null,
    svc: r.svc ?? null,
    spike: !!r.spike,
  }));
}

export async function getSocialMessages(symbol: string, limit = 40): Promise<SocialMessage[]> {
  const db = await getDb();
  const rows = await db
    .collection("social_messages")
    .find({ symbol: symbol.toUpperCase() } as any)
    .sort({ created_at: -1 })
    .limit(limit)
    .toArray()
    .catch(() => []);
  return rows.map((r) => ({
    id: String(r._id),
    symbol: r.symbol,
    body: String(r.body ?? "").slice(0, 400),
    sentiment: r.sentiment ?? null,
    created_at: r.created_at ?? "",
    source: r.source ?? "stocktwits",
  }));
}

export function socialStats(sum: SocialSummary | null) {
  const t = sum?.tickers ?? [];
  return {
    tracked: t.length,
    withData: t.filter((x) => x.msgs > 0).length,
    spikes: t.filter((x) => x.spike).length,
    crowd: t.filter((x) => x.crowd).length,
    avgPolarity: t.length ? t.reduce((a, x) => a + (x.polarity ?? 0), 0) / t.length : null,
    asOf: sum?.asOf ?? null,
  };
}

// MT4 strategy instruments: mt4 symbol → StockTwits symbol (mirrors the collector).
export const MT4_INSTRUMENTS: { mt4: string; st: string }[] = [
  { mt4: "XAUUSD", st: "XAUUSD" },
  { mt4: "BTCUSD", st: "BTCUSD.X" },
  { mt4: "USDINDEX", st: "DXY" },
  { mt4: "WTI", st: "USO" },
];
