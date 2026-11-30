import { NextResponse } from "next/server";
import { decideApproval, approveAllApprovals } from "@/lib/ai-team";

export const dynamic = "force-dynamic";
export const revalidate = 0;

// Session-protected (middleware): the dashboard UI's Approve/Reject buttons.
// Body {all: true} approves every pending item.
export async function POST(req: Request) {
  const body = await req.json().catch(() => null);
  if (body?.all === true) {
    try {
      const res = await approveAllApprovals();
      return NextResponse.json({ ok: true, ...res });
    } catch (e: any) {
      return NextResponse.json({ error: e?.message }, { status: 400 });
    }
  }
  const id = body?.id;
  const decision = body?.decision;
  if (!id || (decision !== "approved" && decision !== "rejected")) {
    return NextResponse.json({ error: "body must be {id, decision: approved|rejected}" }, { status: 400 });
  }
  try {
    const res = await decideApproval(id, decision);
    return NextResponse.json({ ok: true, ...res });
  } catch (e: any) {
    return NextResponse.json({ error: e?.message }, { status: 400 });
  }
}
