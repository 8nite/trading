import { NextResponse } from "next/server";
import { getHealth } from "@/lib/health";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export async function GET() {
  try {
    const report = await getHealth();
    return NextResponse.json(report);
  } catch (e: any) {
    return NextResponse.json({ overall: "down", error: e?.message, sources: [], generatedAt: new Date().toISOString(), fetchMs: 0 }, { status: 500 });
  }
}
