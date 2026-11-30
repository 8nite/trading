import { NextResponse } from "next/server";
import { getSocialSummary } from "@/lib/social";

export const dynamic = "force-dynamic";

// Key-gated (middleware API_KEY_PATHS) — read by the FM signal engine's
// social overlay (host → dashboard).
export async function GET() {
  const sum = await getSocialSummary().catch(() => null);
  if (!sum) return NextResponse.json({ asOf: null, tickers: [], meta: { universe: 0, sources: [], errors: [] } });
  return NextResponse.json(sum);
}
