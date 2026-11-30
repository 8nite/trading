import { NextResponse } from "next/server";
import { getActionItems, type ActionItem } from "@/lib/actions";

export const dynamic = "force-dynamic";
export const revalidate = 0;

// Small cross-request TTL cache (mirrors lib/health.ts): the detector fan-out
// re-pays ~2-9s of upstream latency (signal-api signals/positions, quality,
// Mongo) on EVERY call, which made /api/actions the slowest endpoint and the
// one that tripped the AI-team precheck deadline under load. Alerts CronJob
// (5m), overview, and prechecks all tolerate a 30s window; `generatedAt`
// stays honest (computation time, not serve time) and `cached: true` marks it.
const ACTIONS_TTL_MS = Number(process.env.ACTIONS_CACHE_TTL_MS || "30000");
let _cache: { items: ActionItem[]; at: number } | null = null;
let _inflight: Promise<ActionItem[]> | null = null;

export async function GET() {
  try {
    if (_cache && Date.now() - _cache.at < ACTIONS_TTL_MS) {
      return NextResponse.json({
        items: _cache.items,
        generatedAt: new Date(_cache.at).toISOString(),
        cached: true,
      });
    }
    if (!_inflight) {
      _inflight = getActionItems().finally(() => {
        _inflight = null;
      });
    }
    const items = await _inflight;
    _cache = { items, at: Date.now() };
    return NextResponse.json({ items, generatedAt: new Date().toISOString() });
  } catch (e: any) {
    return NextResponse.json({ items: [], error: e?.message, generatedAt: new Date().toISOString() }, { status: 500 });
  }
}
