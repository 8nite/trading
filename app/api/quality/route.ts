import { NextResponse } from "next/server";
import { getQuality, type QualityReport } from "@/lib/dataquality";

export const dynamic = "force-dynamic";
export const revalidate = 0;

// Cross-request TTL cache (mirrors /api/actions + lib/health.ts): getQuality() is
// a full validators + health + Mongo fan-out, measured 12-17s cold — it tripped
// the AI-team precheck's curl deadline at 05:00 ET. Precheck/overview tolerate 30s.
const QUALITY_TTL_MS = Number(process.env.QUALITY_CACHE_TTL_MS || "30000");
let _cache: { report: QualityReport; at: number } | null = null;
let _inflight: Promise<QualityReport> | null = null;

export async function GET() {
  try {
    if (_cache && Date.now() - _cache.at < QUALITY_TTL_MS) {
      return NextResponse.json({
        ..._cache.report,
        generatedAt: new Date(_cache.at).toISOString(),
        cached: true,
      });
    }
    if (!_inflight) {
      _inflight = getQuality().finally(() => {
        _inflight = null;
      });
    }
    const report = await _inflight;
    _cache = { report, at: Date.now() };
    return NextResponse.json(report);
  } catch (e: any) {
    return NextResponse.json({ overall: "down", sources: [], error: e?.message, generatedAt: new Date().toISOString(), fetchMs: 0 }, { status: 500 });
  }
}
