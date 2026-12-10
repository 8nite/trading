// Cross-system P&L rollup. Aggregates realized P&L across MT4, Fund Manager, HSI,
// Polymarket (paper). Used by the overview rollup panel + sparkline charts.

import { cachedMT4Positions } from "./cache";
import { cachedHSITrades } from "./cache";
import { cachedPolymarketSummary } from "./cache";
import { isMongoConfigured, getEquityCurve } from "./mongo";

export type DayPnl = { date: string; net: number; trades?: number };

export type SystemPnl = {
  system: string;
  available: boolean;
  reason?: string;
  total7d: number | null;
  total30d: number | null;
  byDay30d: DayPnl[];
  winRate30d?: number;
  count30d?: number;
  // Quarantine-lane subtotals (MT4 only): losing-pattern flow tagged for the
  // quarantine magic. Lets analysis split live edge vs quarantine flow.
  quarantine?: {
    total7d: number | null;
    total30d: number | null;
    winRate30d?: number;
    count30d?: number;
  };
};

export type PnlRollup = {
  mt4: SystemPnl;
  hsi: SystemPnl;
  fundManager: SystemPnl;
  polymarket: SystemPnl;
  combined7d: number;
  combined30d: number;
  generatedAt: string;
};

const DAY_MS = 86_400_000;
function dayKey(iso: string | number): string {
  const d = new Date(iso);
  return d.toISOString().slice(0, 10);
}

export async function getMT4Pnl(): Promise<SystemPnl> {
  try {
    const res = await cachedMT4Positions();
    const positions: any[] = res?.positions ?? [];
    const closed = positions.filter((p) => p.status === "CLOSED" && p.close_time);
    const byDay = new Map<string, { net: number; trades: number; wins: number }>();
    const qByDay = new Map<string, { net: number; trades: number; wins: number }>();
    for (const p of closed) {
      const k = dayKey(p.close_time);
      const net = Number(p.profit ?? 0) + Number(p.commission ?? 0) + Number(p.swap ?? 0);
      const cur = byDay.get(k) ?? { net: 0, trades: 0, wins: 0 };
      cur.net += net;
      cur.trades += 1;
      if (net > 0) cur.wins += 1;
      byDay.set(k, cur);
      if (p.quarantine) {
        const q = qByDay.get(k) ?? { net: 0, trades: 0, wins: 0 };
        q.net += net;
        q.trades += 1;
        if (net > 0) q.wins += 1;
        qByDay.set(k, q);
      }
    }
    const sp = buildSystem("MT4 Signals", byDay);
    const q = buildSystem("MT4 quarantine", qByDay);
    sp.quarantine = { total7d: q.total7d, total30d: q.total30d, winRate30d: q.winRate30d, count30d: q.count30d };
    return sp;
  } catch (e: any) {
    return { system: "MT4 Signals", available: false, reason: e?.message ?? "unreachable", total7d: null, total30d: null, byDay30d: [] };
  }
}

export async function getHSIPnl(): Promise<SystemPnl> {
  try {
    const days = await cachedHSITrades(30, 5000);
    const byDay = new Map<string, { net: number; trades: number; wins: number }>();
    for (const { trades } of days) {
      for (const t of trades) {
        const pnl = Number(t.pnl ?? t.realized_pnl ?? 0);
        if (!isFinite(pnl) || pnl === 0) continue;
        const k = dayKey(t.ts ?? t.timestamp ?? t.time ?? "");
        const cur = byDay.get(k) ?? { net: 0, trades: 0, wins: 0 };
        cur.net += pnl;
        cur.trades += 1;
        if (pnl > 0) cur.wins += 1;
        byDay.set(k, cur);
      }
    }
    return buildSystem("HSI Options", byDay);
  } catch (e: any) {
    return { system: "HSI Options", available: false, reason: e?.message ?? "unreachable", total7d: null, total30d: null, byDay30d: [] };
  }
}

async function getFundManagerPnl(): Promise<SystemPnl> {
  if (!isMongoConfigured()) {
    return { system: "Fund Manager", available: false, reason: "MongoDB not configured", total7d: null, total30d: null, byDay30d: [] };
  }
  try {
    const curve = await getEquityCurve(32);
    // Compute day-over-day equity delta (last point of each day vs prior day)
    const lastPerDay = new Map<string, number>();
    for (const p of curve) {
      const k = p.ts.slice(0, 10);
      lastPerDay.set(k, p.equity);
    }
    const sortedDays = [...lastPerDay.keys()].sort();
    const byDay = new Map<string, { net: number; trades: number; wins: number }>();
    let prev: number | null = null;
    for (const k of sortedDays) {
      const eq = lastPerDay.get(k)!;
      if (prev != null) byDay.set(k, { net: eq - prev, trades: 0, wins: 0 });
      prev = eq;
    }
    const sp: SystemPnl = buildSystem("Fund Manager", byDay);
    sp.winRate30d = undefined;
    sp.count30d = undefined;
    return sp;
  } catch (e: any) {
    return { system: "Fund Manager", available: false, reason: e?.message ?? "unreachable", total7d: null, total30d: null, byDay30d: [] };
  }
}

function buildSystem(system: string, byDay: Map<string, { net: number; trades: number; wins: number }>): SystemPnl {  const now = Date.now();
  const d7 = new Date(now - 7 * DAY_MS);
  const d30 = new Date(now - 30 * DAY_MS);
  let total7d = 0, total30d = 0, count30d = 0, wins30d = 0;
  const dayList: DayPnl[] = [];
  for (const [date, v] of byDay) {
    const t = new Date(date + "T12:00:00").getTime();
    dayList.push({ date, net: v.net, trades: v.trades });
    if (t >= d30.getTime()) {
      total30d += v.net;
      count30d += v.trades;
      wins30d += v.wins;
    }
    if (t >= d7.getTime()) total7d += v.net;
  }
  dayList.sort((a, b) => a.date.localeCompare(b.date));
  return {
    system,
    available: true,
    total7d,
    total30d,
    byDay30d: dayList.filter((d) => new Date(d.date + "T12:00:00").getTime() >= d30.getTime()),
    winRate30d: count30d > 0 ? wins30d / count30d : undefined,
    count30d: count30d || undefined,
  };
}

async function getPolymarketPnl(): Promise<SystemPnl> {
  try {
    const s = await cachedPolymarketSummary();
    // Day-over-day equity delta (same convention as Fund Manager). Paper P&L
    // can jump on fresh deposits, so a >50% single-day equity jump vs deposit
    // is treated as a deposit step, not trading P&L. Prefer the daily series:
    // the raw curve's newest-20k cap spans <1d, so day-over-day on it read a
    // silent $0 for every window.
    const series = s.equityDaily?.length ? s.equityDaily : s.equity;
    const lastPerDay = new Map<string, number>();
    for (const p of series) {
      if (!Number.isFinite(p.ts) || !Number.isFinite(p.equity)) continue;
      lastPerDay.set(new Date(p.ts * 1000).toISOString().slice(0, 10), p.equity);
    }
    const sortedDays = [...lastPerDay.keys()].sort();
    const byDay = new Map<string, { net: number; trades: number; wins: number }>();
    let prev: number | null = null;
    const depositRef = s.broker.deposited > 0 ? s.broker.deposited : null;
    for (const k of sortedDays) {
      const eq = lastPerDay.get(k)!;
      if (prev != null) {
        const delta = eq - prev;
        const isDepositStep = depositRef != null && Math.abs(delta) > depositRef * 0.5;
        if (!isDepositStep) byDay.set(k, { net: delta, trades: 0, wins: 0 });
      }
      prev = eq;
    }
    const sp: SystemPnl = buildSystem("Polymarket (paper)", byDay);
    sp.winRate30d = undefined;
    sp.count30d = undefined;
    return sp;
  } catch (e: any) {
    return { system: "Polymarket (paper)", available: false, reason: e?.message ?? "unreachable", total7d: null, total30d: null, byDay30d: [] };
  }
}

export async function getPnlRollup(): Promise<PnlRollup> {
  const [mt4, hsi, fundManager, polymarket] = await Promise.all([
    getMT4Pnl(),
    getHSIPnl(),
    getFundManagerPnl(),
    getPolymarketPnl(),
  ]);
  const combined7d = [mt4, hsi, fundManager, polymarket].reduce<number>((s, x) => s + (x.available ? (x.total7d ?? 0) : 0), 0);
  const combined30d = [mt4, hsi, fundManager, polymarket].reduce<number>((s, x) => s + (x.available ? (x.total30d ?? 0) : 0), 0);
  return { mt4, hsi, fundManager, polymarket, combined7d, combined30d, generatedAt: new Date().toISOString() };
}
