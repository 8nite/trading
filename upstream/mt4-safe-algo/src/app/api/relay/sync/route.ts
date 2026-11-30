// Relay sync: thin EA uploads follower state, server runs the copy engine
// and returns executable OPEN/CLOSE commands.
//
// POST /api/relay/sync  (X-API-Key)
// {
//   "accountId": 11646258, "balance": 2345.67, "equity": 2301.11,
//   "positions": [{"ticket":1,"symbol":"AUDCAD","type":"buy","lots":0.04,
//     "openPrice":0.98272,"openTime":1761115250,"price":0.98523,
//     "profit":7.17,"swap":0,"commission":0,"comment":"DC250093073"}],
//   "closedTickets": [250082438],
//   "specs": [{"symbol":"AUDCAD","tickValue":1.0,"tickSize":0.00001}]
// }
// -> {"success":true,"code":200,"dryRun":false,
//     "commands":[{"id":"...","action":"OPEN","masterTicket":...,...}],
//     "stats":{...}}

import { NextResponse } from "next/server";
import clientPromise from "@/lib/mongodb";
import { headers } from "next/headers";
import {
  decide,
  defaultPolicy,
  RelayPolicy,
  MasterSignal,
  FollowerPosition,
  CopyRecord,
} from "@/lib/copyEngine";

interface JournalDoc extends CopyRecord {
  pendingCloseAt?: Date;
  pendingCloseReason?: string;
}

interface CommandDoc {
  id: string;
  followerAccountId: number;
  action: string;
  masterTicket?: number;
  localTicket?: number;
  symbol?: string;
  type?: string;
  lots?: number;
  maxSpreadPips?: number;
  slippage?: number;
  reason?: string;
  status: string;
  createdAt?: Date;
  expiresAt?: Date;
}

const OPEN_CMD_TTL_MS = 15 * 60 * 1000;
const CLOSE_CMD_TTL_MS = 7 * 24 * 3600 * 1000;
const PENDING_OPEN_RETRY_MS = 15 * 60 * 1000;
const PENDING_CLOSE_RETRY_MS = 30 * 60 * 1000;

function cmdId(): string {
  return (
    "c" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10)
  );
}

async function validateApiKey() {
  const h = await headers();
  const apiKey = h.get("x-api-key") ?? "";
  if (!apiKey || !process.env.API_SECRET) return false;
  return apiKey === process.env.API_SECRET;
}

function num(v: unknown, d = 0): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : d;
}

export async function POST(request: Request) {
  if (!(await validateApiKey())) {
    return NextResponse.json(
      { success: false, code: 401, error: "Unauthorized" },
      { status: 401 }
    );
  }
  const body = await request.json().catch(() => null);
  const accountId = num(body?.accountId);
  if (!accountId) {
    return NextResponse.json(
      { success: false, code: 400, error: "Need {accountId, positions[]}" },
      { status: 400 }
    );
  }
  const balance = num(body?.balance);
  const equity = num(body?.equity);
  const positions: FollowerPosition[] = Array.isArray(body?.positions)
    ? body.positions
        .filter((p: unknown) => p && typeof p === "object")
        .map((p: Record<string, unknown>) => ({
          ticket: num(p.ticket),
          symbol: String(p.symbol || "").toLowerCase(),
          type: String(p.type || "").toLowerCase(),
          lots: num(p.lots),
          openPrice: num(p.openPrice),
          openTime: num(p.openTime),
          price: num(p.price),
          profit: num(p.profit),
          swap: num(p.swap),
          commission: num(p.commission),
          comment: String(p.comment || "").slice(0, 60),
        }))
        .filter((p: FollowerPosition) => p.ticket > 0 && p.symbol)
    : [];
  const closedTickets: number[] = Array.isArray(body?.closedTickets)
    ? body.closedTickets.map((t: unknown) => num(t)).filter((t: number) => t > 0).slice(0, 200)
    : [];
  const specs = Array.isArray(body?.specs)
    ? body.specs
        .filter((s: unknown) => s && typeof s === "object")
        .map((s: Record<string, unknown>) => ({
          symbol: String(s.symbol || ""),
          tickValue: num(s.tickValue),
          tickSize: num(s.tickSize),
        }))
        .filter((s: { symbol: string }) => s.symbol)
        .slice(0, 100)
    : [];

  const client = await clientPromise;
  const db = client.db(process.env.MONGODB_DB);
  const now = new Date();

  // Follower account heartbeat (preserves existing alert/config fields).
  await db.collection("accounts").updateOne(
    { accountId },
    {
      $set: { accountId, balance, equity, lastUpdate: now },
      $setOnInsert: { createdAt: now, enableAlerts: true },
    },
    { upsert: true }
  );

  // Load (or seed) policy. New followers start in dryRun shadow mode:
  // the engine computes, the EA receives nothing, until the operator
  // reviews the dashboard and flips dryRun off.
  const cfgCol = db.collection<RelayPolicy>("relay_configs");
  let policy: RelayPolicy | null = await cfgCol.findOne({ followerAccountId: accountId });
  if (!policy) {
    // Default master: the grid account this relay was built for.
    policy = defaultPolicy(accountId, 11632704);
    await cfgCol.insertOne({ ...policy, updatedAt: now });
  }

  if (!policy.enabled) {
    return NextResponse.json({
      success: true,
      code: 200,
      dryRun: policy.dryRun,
      commands: [],
      stats: { disabled: true },
    });
  }

  // Master open legs (server clock = age basis; firstSeenAt survives re-syncs).
  const signals = await db
    .collection("signals")
    .find(
      { accountId: policy.masterAccountId },
      { projection: { _id: 0, ticket: 1, symbol: 1, type: 1, lots: 1, timestamp: 1, firstSeenAt: 1 } }
    )
    .toArray();
  const masters: MasterSignal[] = signals.map((s: Record<string, unknown>) => ({
    ticket: num(s.ticket),
    symbol: String(s.symbol || "").toLowerCase(),
    type: String(s.type || "").toLowerCase(),
    lots: num(s.lots),
    seenAt: new Date((s.firstSeenAt as Date) || (s.timestamp as Date) || now).getTime(),
  }));

  const journalCol = db.collection<JournalDoc>("relay_copies");
  const journal = await journalCol.find({ followerAccountId: accountId }).toArray();

  const out = decide({
    policy,
    nowMs: now.getTime(),
    masters,
    journal,
    reported: positions,
    closedTickets,
    balance,
    equity,
    specs,
  });

  // Persist reconciliation first (safe in dryRun too: it only records truth).
  // Never blank material fields: fall back to the stored journal row when the
  // live scan or master leg is momentarily missing (previously wrote ""/0,
  // freezing order history as localLots:0 on cutover-adopted rows).
  const existingByMaster = new Map(journal.map((j) => [j.masterTicket, j]));
  for (const a of out.adopted) {
    const mt = a.masterTicket;
    const prev = existingByMaster.get(mt);
    const rep = positions.find((p) => {
      const m = /^DC(\d+)/.exec((p.comment || "").trim());
      return m ? parseInt(m[1], 10) === mt : p.ticket === a.localTicket;
    });
    const m = masters.find((x) => x.ticket === mt);
    await journalCol.updateOne(
      { followerAccountId: accountId, masterTicket: mt },
      {
        $set: {
          followerAccountId: accountId,
          masterTicket: mt,
          localTicket: a.localTicket,
          status: "open",
          // Self-healing: live-reported truth overwrites adoption blanks.
          symbol: (rep?.symbol || prev?.symbol || "").toUpperCase(),
          type: rep?.type || prev?.type || "",
          masterLots: m?.lots ?? prev?.masterLots ?? 0,
          localLots: rep && rep.lots > 0 ? rep.lots : (prev?.localLots ?? 0),
        },
        $setOnInsert: { createdAt: now },
      },
      { upsert: true }
    );
  }
  for (const m of out.markClosed) {
    await journalCol.updateOne(
      { followerAccountId: accountId, masterTicket: m.masterTicket },
      { $set: { status: "closed", closeReason: m.reason, closedAt: now } }
    );
  }

  if (policy.dryRun) {
    console.log(
      `relay dryRun follower=${accountId} masters=${masters.length} wouldOpen=${out.opens.length} wouldClose=${out.closes.length} skippedMin=${out.stats.skippedBelowMin} stale=${out.stats.skippedStale}`
    );
    return NextResponse.json({
      success: true,
      code: 200,
      dryRun: true,
      commands: [],
      stats: {
        ...out.stats,
        wouldOpen: out.opens.length,
        wouldClose: out.closes.length,
        opens: out.opens.slice(0, 20),
        closes: out.closes.slice(0, 20),
      },
    });
  }

  // Emit CLOSE commands first, then OPENs. Close/reopen of the same ccy
  // in one sync is the grid's normal basket-reset: the engine frees the
  // closing leg's symbol slot in the same response (copyEngine exited set),
  // so the EA must execute CLOSE before OPEN — otherwise the follower
  // briefly holds 2x same-symbol exposure and the OPEN consumes margin
  // before the CLOSE frees it. (CLOSE-before-OPEN invariant.)
  const cmdCol = db.collection<CommandDoc>("relay_commands");
  const commands: Record<string, unknown>[] = [];
  for (const c of out.closes) {
    const rec = await journalCol.findOne({
      followerAccountId: accountId,
      masterTicket: c.masterTicket,
    });
    const pendingAt = rec?.pendingCloseAt ? new Date(rec.pendingCloseAt).getTime() : 0;
    if (pendingAt && now.getTime() - pendingAt < PENDING_CLOSE_RETRY_MS) continue;
    const id = cmdId();
    await journalCol.updateOne(
      { followerAccountId: accountId, masterTicket: c.masterTicket },
      { $set: { pendingCloseAt: now, pendingCloseReason: c.reason } }
    );
    const doc = {
      id,
      followerAccountId: accountId,
      action: "CLOSE",
      masterTicket: c.masterTicket,
      localTicket: c.localTicket,
      reason: c.reason,
      status: "PENDING",
      createdAt: now,
      expiresAt: new Date(now.getTime() + CLOSE_CMD_TTL_MS),
    };
    await cmdCol.insertOne(doc);
    commands.push(doc);
  }
  // Emit OPEN commands (skip re-emit for in-flight pending-open).
  for (const o of out.opens) {
    const existing = await journalCol.findOne({
      followerAccountId: accountId,
      masterTicket: o.masterTicket,
      status: "pending-open",
    });
    if (existing?.createdAt && now.getTime() - new Date(existing.createdAt).getTime() < PENDING_OPEN_RETRY_MS) {
      continue; // EA still working it; result will confirm or it ages out
    }
    const id = cmdId();
    await journalCol.updateOne(
      { followerAccountId: accountId, masterTicket: o.masterTicket },
      {
        $set: {
          followerAccountId: accountId,
          masterTicket: o.masterTicket,
          localTicket: 0,
          symbol: o.symbol,
          type: o.type,
          masterLots: masters.find((m) => m.ticket === o.masterTicket)?.lots ?? 0,
          localLots: o.lots,
          status: "pending-open",
          createdAt: now,
        },
      },
      { upsert: true }
    );
    const doc = {
      id,
      followerAccountId: accountId,
      action: "OPEN",
      masterTicket: o.masterTicket,
      symbol: o.symbol,
      type: o.type,
      lots: o.lots,
      maxSpreadPips: o.maxSpreadPips,
      slippage: o.slippage,
      reason: o.reason,
      status: "PENDING",
      createdAt: now,
      expiresAt: new Date(now.getTime() + OPEN_CMD_TTL_MS),
    };
    await cmdCol.insertOne(doc);
    commands.push(doc);
  }
  // Re-send still-pending, unexpired commands the EA may have missed.
  // CLOSE-before-OPEN invariant applies here too: a re-sent CLOSE for a
  // leg the master just closed must execute before any re-sent OPEN of
  // the same ccy's replacement leg.
  const pending = await cmdCol
    .find({ followerAccountId: accountId, status: "PENDING", expiresAt: { $gt: now } })
    .sort({ createdAt: 1 })
    .limit(50)
    .toArray();
  const seen = new Set(commands.map((c) => c.id));
  const resend: typeof pending = [];
  for (const p of pending) {
    if (seen.has(p.id)) continue;
    resend.push(p);
  }
  resend.sort((a, b) => (a.action === b.action ? 0 : a.action === "CLOSE" ? -1 : 1));
  for (const p of resend) {
    commands.push({
      id: p.id,
      action: p.action,
      masterTicket: p.masterTicket,
      localTicket: p.localTicket,
      symbol: p.symbol,
      type: p.type,
      lots: p.lots,
      maxSpreadPips: p.maxSpreadPips,
      slippage: p.slippage,
      reason: p.reason,
      status: p.status,
      createdAt: p.createdAt,
      expiresAt: p.expiresAt,
    });
  }

  console.log(
    `relay sync follower=${accountId} masters=${masters.length} open=${out.stats.openCopies} +${out.opens.length} -${out.closes.length} sent=${commands.length}`
  );
  return NextResponse.json({
    success: true,
    code: 200,
    dryRun: false,
    commands,
    stats: out.stats,
  });
}
