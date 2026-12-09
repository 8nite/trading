// Relay policy edit. GET is open (oversight); PUT needs the API key.
// GET  /api/relay/config?accountId=11646258
// PUT  /api/relay/config  (X-API-Key) {"accountId":11646258,"patch":{"dryRun":false,"maxSignalAgeSec":900}}

import { NextResponse } from "next/server";
import clientPromise from "@/lib/mongodb";
import { headers } from "next/headers";

async function validateApiKey() {
  const h = await headers();
  const apiKey = h.get("x-api-key") ?? "";
  if (!apiKey || !process.env.API_SECRET) return false;
  return apiKey === process.env.API_SECRET;
}

const NUM_FIELDS = new Set([
  "masterAccountId", "minMasterLots", "maxMasterLots", "maxSignalAgeSec",
  "maxConcurrent", "ownTPpips", "ownSLpips", "maxHoldHours", "equityStopPct",
  "maxSpreadPips", "slippage",
]);
const BOOL_FIELDS = new Set(["enabled", "dryRun", "onePerSymbol", "mirrorMasterClose", "closeOnly"]);
const STR_FIELDS = new Set(["symbolSuffix", "symbolBlacklist"]);
const SIZING_NUMS = new Set([
  "mode", "balanceForRatio", "lotsForRatio", "baseMasterLots", "hardMaxLots",
  "riskPercent", "baseEquity", "baseProRataRatio", "fixedLots", "masterRatio",
]);
const SIZING_BOOLS = new Set(["scaleWithMasterLots"]);

export async function GET(request: Request) {
  const url = new URL(request.url);
  const accountId = parseInt(url.searchParams.get("accountId") || "0");
  const client = await clientPromise;
  const db = client.db(process.env.MONGODB_DB);
  const q = accountId > 0 ? { followerAccountId: accountId } : {};
  const configs = await db.collection("relay_configs").find(q, { projection: { _id: 0 } }).toArray();
  return NextResponse.json({ success: true, code: 200, configs });
}

export async function PUT(request: Request) {
  if (!(await validateApiKey())) {
    return NextResponse.json(
      { success: false, code: 401, error: "Unauthorized" },
      { status: 401 }
    );
  }
  const body = await request.json().catch(() => null);
  const accountId = Number(body?.accountId ?? 0);
  const patch = body?.patch;
  if (!accountId || !patch || typeof patch !== "object") {
    return NextResponse.json(
      { success: false, code: 400, error: "Need {accountId, patch{...}}" },
      { status: 400 }
    );
  }
  const set: Record<string, unknown> = { updatedAt: new Date() };
  for (const [k, v] of Object.entries(patch)) {
    if (NUM_FIELDS.has(k) && Number.isFinite(Number(v))) set[k] = Number(v);
    else if (BOOL_FIELDS.has(k) && typeof v === "boolean") set[k] = v;
    else if (STR_FIELDS.has(k) && typeof v === "string") set[k] = String(v).slice(0, 120);
    else if (k === "sizing" && v && typeof v === "object") {
      for (const [sk, sv] of Object.entries(v as Record<string, unknown>)) {
        if (SIZING_NUMS.has(sk) && Number.isFinite(Number(sv))) set[`sizing.${sk}`] = Number(sv);
        else if (SIZING_BOOLS.has(sk) && typeof sv === "boolean") set[`sizing.${sk}`] = sv;
      }
    }
  }
  if (Object.keys(set).length <= 1) {
    return NextResponse.json(
      { success: false, code: 400, error: "No valid fields" },
      { status: 400 }
    );
  }
  const client = await clientPromise;
  const db = client.db(process.env.MONGODB_DB);
  const r = await db.collection("relay_configs").updateOne(
    { followerAccountId: accountId },
    { $set: set }
  );
  if (r.matchedCount === 0) {
    return NextResponse.json(
      { success: false, code: 404, error: "No relay config for this follower (sync once first to seed)" },
      { status: 404 }
    );
  }
  return NextResponse.json({ success: true, code: 200, updated: set });
}
