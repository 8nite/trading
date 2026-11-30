import { NextResponse } from "next/server";
import { getMarketReport, type MarketReport } from "@/lib/market";

export const dynamic = "force-dynamic";
export const revalidate = 0;

// Cross-request TTL + single-flight (mirrors /api/actions + /api/quality):
// getMarketReport() fans out to 8 signal-api bars/history calls (60 M1 bars
// each, ~115KB, ~0.5s+) on EVERY poll, and the overview polls every 60s per
// open tab with zero coalescing. Tabs + prechecks share one compute per TTL
// window; `cached: true` marks shared serves. Tune via MARKET_CACHE_TTL_MS.
const MARKET_TTL_MS = Number(process.env.MARKET_CACHE_TTL_MS || "60000");
let _cache: { report: MarketReport; at: number } | null = null;
let _inflight: Promise<MarketReport> | null = null;

export async function GET() {
  try {
    if (_cache && Date.now() - _cache.at < MARKET_TTL_MS) {
      return NextResponse.json({ ..._cache.report, cached: true });
    }
    if (!_inflight) {
      _inflight = getMarketReport().finally(() => {
        _inflight = null;
      });
    }
    const report = await _inflight;
    _cache = { report, at: Date.now() };
    return NextResponse.json(report);
  } catch (e: any) {
    return NextResponse.json({ error: e?.message ?? "failed" }, { status: 500 });
  }
}
