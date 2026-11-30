import { NextResponse } from "next/server";
import { getLiveOpportunities } from "@/lib/mirofish-top";

export const dynamic = "force-dynamic";
export const revalidate = 0;

// Unified MiroFish top-layer read model: derived per-system review requests
// (FM bear T+1, HSI risk_off/high-vol) plus stored advisory hooks that have
// not expired. Advisory-only — this endpoint never triggers trades.
export async function GET() {
  const report = await getLiveOpportunities();
  return NextResponse.json({ ok: true, ...report });
}
