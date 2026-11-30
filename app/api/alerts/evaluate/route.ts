import { NextResponse } from "next/server";
import { evaluateAlerts } from "@/lib/alerts";

export const dynamic = "force-dynamic";
export const revalidate = 0;

const ALERTS_KEY = process.env.ALERTS_API_KEY || process.env.INGEST_API_KEY || "";

export async function GET(req: Request) {
  // Auth via header or query param (called by k8s CronJob)
  const headerKey = req.headers.get("x-api-key") || "";
  const url = new URL(req.url);
  const queryKey = url.searchParams.get("key") || "";
  if (ALERTS_KEY && headerKey !== ALERTS_KEY && queryKey !== ALERTS_KEY) {
    return NextResponse.json({ error: "unauthorized" }, { status: 401 });
  }
  const result = await evaluateAlerts();
  return NextResponse.json(result);
}
