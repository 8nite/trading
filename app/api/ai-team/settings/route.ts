import { NextResponse } from "next/server";
import { getAutoApprove, setAutoApprove } from "@/lib/ai-team";

export const dynamic = "force-dynamic";
export const revalidate = 0;

// Session-protected (middleware): dashboard UI toggle for auto-approving
// future approval requests from the AI team.
export async function GET() {
  return NextResponse.json({ autoApprove: await getAutoApprove() });
}

export async function POST(req: Request) {
  const body = await req.json().catch(() => null);
  if (typeof body?.autoApprove !== "boolean") {
    return NextResponse.json({ error: "body must be {autoApprove: boolean}" }, { status: 400 });
  }
  try {
    const value = await setAutoApprove(body.autoApprove);
    return NextResponse.json({ ok: true, autoApprove: value });
  } catch (e: any) {
    return NextResponse.json({ error: e?.message }, { status: 400 });
  }
}
