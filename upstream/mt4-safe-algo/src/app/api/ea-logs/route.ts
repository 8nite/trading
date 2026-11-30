import { NextResponse } from "next/server";
import clientPromise from "@/lib/mongodb";
import { headers } from "next/headers";

const MAX_LINES = 100; // max lines accepted per POST
const KEEP_LINES = 300; // lines retained per follower account
const MAX_LINE_LEN = 300;

interface EaLogEntry {
  ts: Date;
  msg: string;
}

interface EaLogDoc {
  accountId: number;
  ea: string;
  version: string;
  lastPush: Date;
  logs: EaLogEntry[];
}

async function validateApiKey() {
  const headersList = await headers();
  const apiKey = headersList.get("x-api-key") ?? "";
  if (!apiKey || !process.env.API_SECRET) return false;
  return apiKey === process.env.API_SECRET;
}

// Follower-EA log shipping (DeepCopy_REST v1.08+): the skip/copy reasons
// only exist on the MT4 terminal, so the EA buffers its Print lines and
// POSTs them here at the end of each OnTimer flush.
// Body: { accountId, ea, version, logs: string[] }
export async function POST(request: Request) {
  if (!(await validateApiKey())) {
    return NextResponse.json(
      { success: false, code: 401, error: "Unauthorized" },
      { status: 401 }
    );
  }
  const body = await request.json().catch(() => null);
  const accountId = Number(body?.accountId ?? 0);
  const lines = Array.isArray(body?.logs) ? body.logs : null;
  if (!accountId || !lines) {
    return NextResponse.json(
      { success: false, code: 400, error: "Need {accountId, logs[]}" },
      { status: 400 }
    );
  }
  const now = new Date();
  const entries: EaLogEntry[] = lines
    .slice(0, MAX_LINES)
    .map((l: unknown) => ({ ts: now, msg: String(l).slice(0, MAX_LINE_LEN) }));
  const client = await clientPromise;
  const db = client.db(process.env.MONGODB_DB);
  await db.collection<EaLogDoc>("ea_logs").updateOne(
    { accountId },
    {
      $set: {
        accountId,
        ea: String(body.ea ?? "").slice(0, 40),
        version: String(body.version ?? "").slice(0, 20),
        lastPush: now,
      },
      $push: { logs: { $each: entries, $slice: -KEEP_LINES } },
    },
    { upsert: true }
  );
  return NextResponse.json({ success: true, code: 200, stored: entries.length });
}

// Recent EA logs, newest-first: GET /api/ea-logs?accountId=<follower>&limit=100
export async function GET(request: Request) {
  if (!(await validateApiKey())) {
    return NextResponse.json(
      { success: false, code: 401, error: "Unauthorized" },
      { status: 401 }
    );
  }
  const url = new URL(request.url);
  const accountId = parseInt(url.searchParams.get("accountId") || "0");
  const limit = Math.min(
    parseInt(url.searchParams.get("limit") || "100"),
    KEEP_LINES
  );
  if (!accountId) {
    return NextResponse.json(
      { success: false, code: 400, error: "Need ?accountId=" },
      { status: 400 }
    );
  }
  const client = await clientPromise;
  const db = client.db(process.env.MONGODB_DB);
  const doc = await db
    .collection<EaLogDoc>("ea_logs")
    .findOne({ accountId }, { projection: { _id: 0 } });
  const logs = ((doc?.logs ?? []) as EaLogEntry[]).slice(-limit).reverse();
  return NextResponse.json({
    success: true,
    code: 200,
    accountId,
    ea: doc?.ea ?? null,
    version: doc?.version ?? null,
    lastPush: doc?.lastPush ?? null,
    logs,
  });
}
