// Relay execution results: EA reports what each command did.
// Server advances the journal (the authoritative never-re-copy record).
//
// POST /api/relay/result  (X-API-Key)
// {"accountId":11646258,"results":[
//   {"id":"c...","ok":true,"localTicket":250101999,"fillPrice":0.9827},
//   {"id":"c...","ok":false,"error":"spread 7.2p > max 5.0p"}]}

import { NextResponse } from "next/server";
import clientPromise from "@/lib/mongodb";
import { headers } from "next/headers";

async function validateApiKey() {
  const h = await headers();
  const apiKey = h.get("x-api-key") ?? "";
  if (!apiKey || !process.env.API_SECRET) return false;
  return apiKey === process.env.API_SECRET;
}

export async function POST(request: Request) {
  if (!(await validateApiKey())) {
    return NextResponse.json(
      { success: false, code: 401, error: "Unauthorized" },
      { status: 401 }
    );
  }
  const body = await request.json().catch(() => null);
  const accountId = Number(body?.accountId ?? 0);
  const results = Array.isArray(body?.results) ? body.results : [];
  if (!accountId || !results.length) {
    return NextResponse.json(
      { success: false, code: 400, error: "Need {accountId, results[]}" },
      { status: 400 }
    );
  }
  const client = await clientPromise;
  const db = client.db(process.env.MONGODB_DB);
  const cmdCol = db.collection<{
    id: string;
    followerAccountId: number;
    action: string;
    masterTicket?: number;
    localTicket?: number;
    lots?: number;
    reason?: string;
    status: string;
  }>("relay_commands");
  const journalCol = db.collection<{
    followerAccountId: number;
    masterTicket: number;
    localTicket?: number;
    localLots?: number;
    status: string;
    closeReason?: string;
    closedAt?: Date;
  }>("relay_copies");
  const now = new Date();
  let applied = 0;
  let duplicates = 0;

  for (const r of results.slice(0, 100)) {
    if (!r || typeof r !== "object" || !r.id) continue;
    const cmd = await cmdCol.findOne({ id: String(r.id), followerAccountId: accountId });
    if (!cmd) continue;
    if (cmd.status !== "PENDING") {
      duplicates++; // EA retried an already-settled command: harmless
      continue;
    }
    const ok = r.ok === true;
    const localTicket = Number(r.localTicket ?? cmd.localTicket ?? 0) || 0;

    if (cmd.action === "OPEN") {
      if (ok && localTicket > 0) {
        // Includes the restart-resend case: EA found the master already
        // copied open (dedupe by DC comment) and reported its ticket.
        await journalCol.updateOne(
          { followerAccountId: accountId, masterTicket: cmd.masterTicket },
          { $set: { status: "open", localTicket, localLots: Number(cmd.lots) || 0 } }
        );
        await cmdCol.updateOne(
          { id: cmd.id },
          { $set: { status: "DONE", result: { localTicket, fillPrice: Number(r.fillPrice ?? 0) || 0 } } }
        );
      } else {
        // No local ticket to adopt (fill failed: spread/requote/off-quotes,
        // or an empty ok). Journal it closed instead of deleting the row:
        // deleting let the engine re-emit the same leg every 5s for the whole
        // age window (179 err=134 retries on 2026-11-19). "closed" is the
        // authoritative never-re-copy status, so one failed fill = one attempt.
        await journalCol.updateOne(
          { followerAccountId: accountId, masterTicket: cmd.masterTicket },
          {
            $set: {
              status: "closed",
              closeReason: `open failed: ${String(r.error || "unknown").slice(0, 120)}`,
              closedAt: now,
            },
          }
        );
        await cmdCol.updateOne(
          { id: cmd.id },
          { $set: { status: "FAILED", result: { error: String(r.error || "unknown").slice(0, 200) } } }
        );
      }
    } else if (cmd.action === "CLOSE") {
      if (ok) {
        await journalCol.updateOne(
          { followerAccountId: accountId, masterTicket: cmd.masterTicket },
          {
            $set: {
              status: "closed",
              closeReason: String(cmd.reason || "relay close"),
              closedAt: now,
            },
            $unset: { pendingCloseAt: "", pendingCloseReason: "" },
          }
        );
        await cmdCol.updateOne({ id: cmd.id }, { $set: { status: "DONE", result: { localTicket } } });
      } else if (r.error === "already") {
        await journalCol.updateOne(
          { followerAccountId: accountId, masterTicket: cmd.masterTicket },
          {
            $set: { status: "closed", closeReason: String(cmd.reason || "relay close"), closedAt: now },
            $unset: { pendingCloseAt: "", pendingCloseReason: "" },
          }
        );
        await cmdCol.updateOne({ id: cmd.id }, { $set: { status: "DONE", result: { note: "already closed" } } });
      } else {
        // Close failed: clear the pending flag so the engine re-emits.
        // CLOSEs never expire by design — a dead master leg must exit.
        await journalCol.updateOne(
          { followerAccountId: accountId, masterTicket: cmd.masterTicket },
          { $unset: { pendingCloseAt: "", pendingCloseReason: "" } }
        );
        await cmdCol.updateOne(
          { id: cmd.id },
          { $set: { status: "FAILED", result: { error: String(r.error || "unknown").slice(0, 200) } } }
        );
      }
    }
    applied++;
  }
  return NextResponse.json({ success: true, code: 200, applied, duplicates });
}
