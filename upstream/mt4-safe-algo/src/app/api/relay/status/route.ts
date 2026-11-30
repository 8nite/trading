// Relay oversight (read-only, no key): policy + live copies + queue.
// GET /api/relay/status?accountId=11646258  (or ?all=1)

import { NextResponse } from "next/server";
import clientPromise from "@/lib/mongodb";
import { RelayPolicy, CopyRecord } from "@/lib/copyEngine";

interface CommandView {
  id: string;
  followerAccountId: number;
  action: string;
  masterTicket?: number;
  localTicket?: number;
  symbol?: string;
  type?: string;
  lots?: number;
  reason?: string;
  status: string;
  createdAt?: Date;
}

interface AccountView {
  accountId: number;
  balance?: number;
  equity?: number;
  lastUpdate?: Date;
}

export async function GET(request: Request) {
  const url = new URL(request.url);
  const accountId = parseInt(url.searchParams.get("accountId") || "0");
  const all = url.searchParams.get("all") === "1";
  const client = await clientPromise;
  const db = client.db(process.env.MONGODB_DB);

  const cfgQuery = accountId > 0 ? { followerAccountId: accountId } : {};
  const configs = await db
    .collection<RelayPolicy>("relay_configs")
    .find(cfgQuery, { projection: { _id: 0 } })
    .toArray();
  if (!configs.length) {
    return NextResponse.json({ success: true, code: 200, followers: [] });
  }
  const ids = configs.map((c) => c.followerAccountId);
  const copyQuery =
    all || !accountId
      ? { followerAccountId: { $in: ids } }
      : { followerAccountId: accountId };

  const copies = await db
    .collection<CopyRecord>("relay_copies")
    .find(copyQuery, { projection: { _id: 0 } })
    .sort({ createdAt: -1 })
    .limit(200)
    .toArray();
  const pending = await db
    .collection<CommandView>("relay_commands")
    .find({ ...copyQuery, status: "PENDING" }, { projection: { _id: 0 } })
    .sort({ createdAt: 1 })
    .limit(100)
    .toArray();
  const accounts = await db
    .collection<AccountView>("accounts")
    .find(
      { accountId: { $in: ids } },
      { projection: { _id: 0, accountId: 1, balance: 1, equity: 1, lastUpdate: 1 } }
    )
    .toArray();
  const masterIds = [...new Set(configs.map((c) => c.masterAccountId))];
  const masterOpen = (await db
    .collection("signals")
    .aggregate([
      { $match: { accountId: { $in: masterIds } } },
      { $group: { _id: "$accountId", n: { $sum: 1 } } },
    ])
    .toArray()) as unknown as { _id: number; n: number }[];

  return NextResponse.json({
    success: true,
    code: 200,
    followers: configs.map((c) => ({
      config: c,
      account: accounts.find((a) => a.accountId === c.followerAccountId) || null,
      openCopies: copies.filter(
        (x) => x.followerAccountId === c.followerAccountId && x.status !== "closed"
      ),
      recentClosed: copies
        .filter((x) => x.followerAccountId === c.followerAccountId && x.status === "closed")
        .slice(0, 50),
      pendingCommands: pending.filter((x) => x.followerAccountId === c.followerAccountId),
    })),
    masterOpen,
  });
}
