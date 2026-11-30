import { NextResponse } from "next/server";
import { getExposure } from "@/lib/exposure";

export const dynamic = "force-dynamic";
export const revalidate = 0;

export async function GET() {
  try {
    const report = await getExposure();
    return NextResponse.json(report);
  } catch (e: any) {
    return NextResponse.json({ error: e?.message, systems: [], generatedAt: new Date().toISOString() }, { status: 500 });
  }
}
