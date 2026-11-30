import { NextResponse } from "next/server";
import { getMT4Health, getMT4Signals, getMT4SymbolSpec, getMT4Reconciliation } from "@/lib/mt4";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export async function GET() {
  try {
    const [health, signals, specs, recon] = await Promise.allSettled([
      getMT4Health(),
      getMT4Signals({ limit: 30 }),
      Promise.all(["XAUUSD", "BTCUSD", "USDINDEX", "WTI", "SPX500"].map((s) => getMT4SymbolSpec(s).catch(() => null))),
      getMT4Reconciliation(50),
    ]);
    return NextResponse.json({
      health: health.status === "fulfilled" ? health.value : null,
      healthError: health.status === "rejected" ? String((health as any).reason?.message) : null,
      signals: signals.status === "fulfilled" ? signals.value : null,
      specs: specs.status === "fulfilled" ? specs.value : null,
      recon: recon.status === "fulfilled" ? recon.value : null,
      generatedAt: new Date().toISOString(),
    });
  } catch (e: any) {
    return NextResponse.json({ error: e?.message }, { status: 500 });
  }
}
