import { NextResponse } from "next/server";
import { getPnlRollup } from "@/lib/pnl";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export async function GET() {
  try {
    const rollup = await getPnlRollup();
    return NextResponse.json(rollup);
  } catch (e: any) {
    return NextResponse.json({ error: e?.message }, { status: 500 });
  }
}
