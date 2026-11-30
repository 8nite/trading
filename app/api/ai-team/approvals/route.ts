import { NextResponse } from "next/server";
import { getPendingApprovals, getApprovedUnexecuted } from "@/lib/ai-team";

export const dynamic = "force-dynamic";
export const revalidate = 0;

// Key-gated: called by host AI-team wrappers (pre-check: inject pending
// approvals into the AI prompt) and the host approval-executor (approved but
// not yet executed items). UI uses the page's server-side reads instead.
const KEYS = [process.env.ALERTS_API_KEY, process.env.INGEST_API_KEY].filter(Boolean);

export async function GET(req: Request) {
  const headerKey = req.headers.get("x-api-key") || "";
  const url = new URL(req.url);
  const queryKey = url.searchParams.get("key") || "";
  if (KEYS.length && !KEYS.includes(headerKey) && !KEYS.includes(queryKey)) {
    return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  }
  const system = url.searchParams.get("system") || undefined;
  const status = url.searchParams.get("status") || "pending";
  const unexecuted = url.searchParams.get("unexecuted") === "1";
  // Fail-closed: readers throw on DB error — surface 503 (unknown queue) so
  // host callers never misread an outage as "queue empty".
  try {
    let approvals: any[] = [];
    if (status === "approved" && unexecuted) {
      approvals = await getApprovedUnexecuted();
      if (system) approvals = approvals.filter((a) => a.system === system);
    } else {
      approvals = await getPendingApprovals(system);
    }
    return NextResponse.json({ approvals, count: approvals.length, generatedAt: new Date().toISOString() });
  } catch (e) {
    return NextResponse.json(
      { approvals: [], count: 0, error: "approval queue unreadable", detail: String((e as any)?.message ?? e) },
      { status: 503 },
    );
  }
}
