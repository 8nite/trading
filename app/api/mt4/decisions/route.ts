import { NextRequest, NextResponse } from "next/server";
import { getMT4Signals, getMT4Positions, getMT4SymbolSpec, calculateOrderDecision, OrderDecision } from "@/lib/mt4";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export async function GET(req: NextRequest) {
  try {
    const { searchParams } = new URL(req.url);
    const accountId = searchParams.get("accountId") || "0";
    const balanceParam = searchParams.get("balance");
    const equityParam = searchParams.get("equity");
    const balance = balanceParam ? parseFloat(balanceParam) : 0;
    const equity = parseFloat(equityParam || balanceParam || "10000");
    const riskPercent = parseFloat(searchParams.get("riskPercent") || "1.0");
    const filterAccountId = searchParams.get("filterAccountId") || "";

    // Fetch active signals and open positions concurrently
    const [signalsRes, positionsRes] = await Promise.allSettled([
      getMT4Signals({ status: "ACTIVE", limit: 20 }),
      getMT4Positions().catch(() => ({ positions: [] })),
    ]);

    const rawSignals: any[] = signalsRes.status === "fulfilled" ? (signalsRes.value?.signals || []) : [];
    const openPositions: any[] = positionsRes.status === "fulfilled" ? (positionsRes.value?.positions || []) : [];

    const openSignalIds = new Set(
      openPositions.filter((p) => p.status === "OPEN" && p.signal_id).map((p) => String(p.signal_id))
    );

    const decisions: OrderDecision[] = [];

    for (const sig of rawSignals) {
      if (sig.status && String(sig.status).toUpperCase() !== "ACTIVE") continue;
      if (filterAccountId && sig.account_id && String(sig.account_id) !== filterAccountId) continue;

      // Skip if already open locally
      if (openSignalIds.has(String(sig.id))) continue;

      // Fetch instrument spec from signal-api
      let spec: any = {};
      try {
        spec = await getMT4SymbolSpec(sig.symbol);
      } catch {
        spec = {};
      }

      const decision = calculateOrderDecision({
        id: String(sig.id || sig.ticket || ""),
        symbol: sig.symbol,
        direction: sig.direction || sig.type || "BUY",
        entryPrice: Number(sig.entry_price || sig.price || 0),
        stopLoss: sig.stop_loss ? Number(sig.stop_loss) : undefined,
        takeProfit: sig.take_profit ? Number(sig.take_profit) : undefined,
        equity,
        riskPercent,
        spec,
      });

      decisions.push(decision);
    }

    return NextResponse.json({
      success: true,
      code: 200,
      accountId,
      balance: balance || equity,
      equity,
      riskPercent,
      count: decisions.length,
      decisions,
      timestamp: new Date().toISOString(),
    });
  } catch (e: any) {
    return NextResponse.json(
      { success: false, error: e?.message ?? "Failed to evaluate order decisions" },
      { status: 500 }
    );
  }
}
