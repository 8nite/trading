import { NextResponse } from "next/server";
import { markApprovalExecuted } from "@/lib/ai-team";

export const dynamic = "force-dynamic";
export const revalidate = 0;

// Key-gated: called by the host approval-executor after it runs an approved
// fix. Records the result on the approval + appends to the fix audit trail.
const KEYS = [process.env.ALERTS_API_KEY, process.env.INGEST_API_KEY].filter(Boolean);

export async function POST(req: Request) {
  const headerKey = req.headers.get("x-api-key") || "";
  const url = new URL(req.url);
  const queryKey = url.searchParams.get("key") || "";
  if (KEYS.length && !KEYS.includes(headerKey) && !KEYS.includes(queryKey)) {
    return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  }
  const body = await req.json().catch(() => null);
  const id = body?.id;
  const execution = body?.execution;
  if (!id || typeof execution !== "string" || !execution) {
    return NextResponse.json({ error: "body must be {id, execution: string}" }, { status: 400 });
  }
  try {
    const res = await markApprovalExecuted(id, execution);
    return NextResponse.json({ ok: true, ...res });
  } catch (e: any) {
    return NextResponse.json({ error: e?.message }, { status: 404 });
  }
}
