import { NextResponse } from "next/server";
import { getDecisions } from "@/lib/ai-team";

export const dynamic = "force-dynamic";
export const revalidate = 0;

// Key-gated: host settle job (scripts/ai-team/settle-decisions.py) reads past
// decisions to score settled outcomes vs benchmark. UI uses page server reads.
const KEYS = [process.env.ALERTS_API_KEY, process.env.INGEST_API_KEY].filter(Boolean);

export async function GET(req: Request) {
  const headerKey = req.headers.get("x-api-key") || "";
  const url = new URL(req.url);
  const queryKey = url.searchParams.get("key") || "";
  if (KEYS.length && !KEYS.includes(headerKey) && !KEYS.includes(queryKey)) {
    return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  }
  const system = url.searchParams.get("system") || undefined;
  const days = Math.min(Math.max(parseInt(url.searchParams.get("days") || "14", 10) || 14, 1), 90);
  let decisions = await getDecisions(days);
  if (system) decisions = decisions.filter((d) => d.system === system);
  return NextResponse.json({ decisions, count: decisions.length, generatedAt: new Date().toISOString() });
}
