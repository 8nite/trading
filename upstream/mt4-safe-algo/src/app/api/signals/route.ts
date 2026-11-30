import { NextResponse } from "next/server";
import clientPromise from "@/lib/mongodb";
import { headers } from "next/headers";
import { Db, ClientSession } from "mongodb";

interface Trade {
  ticket: number;
  symbol: string;
  type: string;
  lots: number;
  openPrice: number;
  stopLoss: number;
  takeProfit: number;
  openTime: string;
  profit: number;
}

interface Account {
  accountId: number;
  accountName: string;
  balance: number;
  equity: number;
  lastUpdate: Date;
  enableAlerts: boolean;
  telegramChatId?: string;
  server?: string; // MT4 server name
  currency?: string; // Account currency
  leverage?: number; // Account leverage
  type?: string; // Account type (demo/live)
  company?: string; // Broker company name
  marginLevel?: number; // Current margin level
  freeMargin?: number; // Free margin
}

interface MinimalTrade {
  ticket: number;
  symbol: string;
  type: string;
  lots: number;
  accountId: number;
}

interface SignalResponse {
  success: boolean;
  code: number;
  signals?: MinimalTrade[];
  error?: string;
  modifiedCount?: number;
  upsertedCount?: number;
  deletedCount?: number;
  accountInfo?: Account; // Added to return updated account info
}

// Helper function to check if a trade is open
function isOpenTrade(type: string): boolean {
  const upperType = type.toUpperCase();
  return upperType === "BUY" || upperType === "SELL";
}

// Enhanced helper function to update account information
async function updateAccountInfo(
  accountId: number,
  accountName: string,
  balance: number,
  equity: number,
  db: Db,
  session?: ClientSession
): Promise<Account | null> {
  try {
    // Validate inputs
    if (!accountId || accountId <= 0) {
      console.error("Invalid account ID:", accountId);
      return null;
    }

    if (balance < 0 || equity < 0) {
      console.warn(
        `Warning: Negative balance (${balance}) or equity (${equity}) for account ${accountId}`
      );
    }

    // Validate and provide default account name if empty
    let validAccountName = accountName?.trim() || "";
    if (!validAccountName) {
      const existingAccount = await db
        .collection("accounts")
        .findOne({ accountId });
      validAccountName =
        existingAccount?.accountName || `MT4_Account_${accountId}`;
      console.log(
        `Using account name: ${validAccountName} for account ${accountId}`
      );
    }

    // Prepare account info with current timestamp
    const accountInfo: Account = {
      accountId,
      accountName: validAccountName,
      balance,
      equity,
      lastUpdate: new Date(),
      enableAlerts: true, // Default to true for new accounts
      marginLevel: equity > 0 ? (balance / equity) * 100 : 0,
      freeMargin: equity - balance,
    };

    // Keep existing fields that shouldn't be overwritten
    const existingAccount = await db
      .collection("accounts")
      .findOne({ accountId }, { session });

    if (existingAccount) {
      // Preserve these fields if they exist
      accountInfo.telegramChatId = existingAccount.telegramChatId;
      accountInfo.enableAlerts = existingAccount.enableAlerts;
      accountInfo.server = existingAccount.server;
      accountInfo.currency = existingAccount.currency;
      accountInfo.leverage = existingAccount.leverage;
      accountInfo.type = existingAccount.type;
      accountInfo.company = existingAccount.company;
    }

    console.log(
      `Updating account ${accountId} - Balance: ${balance}, Equity: ${equity}, MarginLevel: ${accountInfo.marginLevel}%`
    );

    const accountsCollection = db.collection("accounts");
    const result = await accountsCollection.updateOne(
      { accountId: accountInfo.accountId },
      {
        $set: accountInfo,
        $setOnInsert: {
          createdAt: new Date(),
        },
      },
      { upsert: true, session }
    );

    console.log(
      `Account ${accountInfo.accountId} update result - Modified: ${result.modifiedCount}, Upserted: ${result.upsertedCount}`
    );

    return accountInfo;
  } catch (error) {
    console.error("Error updating account info:", error);
    return null;
  }
}

async function validateApiKey() {
  const headersList = await headers();
  const apiKey = headersList.get("x-api-key") ?? "";

  if (!apiKey) {
    console.error("No API key provided");
    return false;
  }

  if (!process.env.API_SECRET) {
    console.error("API_SECRET not configured in environment variables");
    return false;
  }

  const isValid = apiKey === process.env.API_SECRET;
  if (!isValid) {
    console.error("Invalid API key provided");
  }
  return isValid;
}

export async function POST(request: Request) {
  try {
    console.log("POST /api/signals started");

    // Validate API key
    if (!(await validateApiKey())) {
      return NextResponse.json(
        {
          success: false,
          code: 401,
          error: "Unauthorized",
        } as SignalResponse,
        { status: 401 }
      );
    }

    const body = await request.json();

    // Validate the request
    if (!body.trades || !Array.isArray(body.trades) || !body.accountId) {
      console.error("Invalid request format");
      return NextResponse.json(
        {
          success: false,
          code: 400,
          error: "Invalid request format",
        } as SignalResponse,
        { status: 400 }
      );
    }

    // Filter only open trades
    const openTrades = body.trades
      .filter((trade: Trade) => isOpenTrade(trade.type))
      .map(
        (trade: Trade): MinimalTrade => ({
          ticket: trade.ticket,
          symbol: trade.symbol,
          type: trade.type,
          lots: trade.lots,
          accountId: body.accountId,
        })
      );

    const client = await clientPromise;
    const session = client.startSession();

    try {
      await session.withTransaction(async () => {
        const db = client.db(process.env.MONGODB_DB);
        const signalsCollection = db.collection("signals");

        // Update account information
        const accountInfo = await updateAccountInfo(
          body.accountId,
          body.accountName,
          body.balance,
          body.equity,
          db,
          session
        );

        if (!accountInfo) {
          throw new Error("Failed to update account information");
        }

        // Get all ticket numbers from the open trades list
        const openTradeTickets = openTrades.map(
          (trade: MinimalTrade) => trade.ticket
        );

        // First, fetch existing signals from database for this account
        const existingSignals = (await signalsCollection
          .find(
            { accountId: body.accountId },
            {
              projection: {
                ticket: 1,
                symbol: 1,
                type: 1,
                lots: 1,
                accountId: 1,
                _id: 0,
              },
            }
          )
          .toArray()) as unknown as MinimalTrade[];

        const existingTickets = existingSignals.map(
          (signal: MinimalTrade) => signal.ticket
        );

        // Find tickets to delete (signals in DB but not in incoming open trades)
        const ticketsToDelete = existingTickets.filter(
          (ticket) => !openTradeTickets.includes(ticket)
        );

        // Find trades to upsert (new trades or potentially modified trades)
        const tradesToUpsert = openTrades.filter(
          (trade: MinimalTrade) =>
            !existingTickets.includes(trade.ticket) ||
            existingSignals.some(
              (existingSignal) =>
                existingSignal.ticket === trade.ticket &&
                (existingSignal.lots !== trade.lots ||
                  existingSignal.type !== trade.type ||
                  existingSignal.symbol !== trade.symbol)
            )
        );

        console.log(
          `Signal sync summary for account ${body.accountId} - Delete: ${ticketsToDelete.length}, Upsert: ${tradesToUpsert.length}`
        );

        // Delete signals that are no longer open
        const deleteResult = await signalsCollection.deleteMany(
          {
            ticket: { $in: ticketsToDelete },
            accountId: body.accountId,
          },
          { session }
        );

        let upsertResult = { modifiedCount: 0, upsertedCount: 0 };
        if (tradesToUpsert.length > 0) {
          // Prepare bulk operations for upsert
          const bulkOps = tradesToUpsert.map((trade: MinimalTrade) => ({
            updateOne: {
              filter: {
                ticket: trade.ticket,
                accountId: body.accountId,
              },
              update: {
                $set: {
                  ...trade,
                  timestamp: new Date(),
                },
                // First-seen clock for relay age filtering (v1.09 re-copied
                // stale legs because only a refresh timestamp existed).
                $setOnInsert: {
                  firstSeenAt: new Date(),
                },
              },
              upsert: true,
            },
          }));

          // Execute bulk operations
          upsertResult = await signalsCollection.bulkWrite(bulkOps, {
            session,
          });
        }

        return NextResponse.json({
          success: true,
          code: 200,
          modifiedCount: upsertResult.modifiedCount,
          upsertedCount: upsertResult.upsertedCount,
          deletedCount: deleteResult.deletedCount,
          accountInfo: accountInfo,
        } as SignalResponse);
      });

      // If we get here without returning inside withTransaction, it means no trades were processed
      return NextResponse.json({
        success: true,
        code: 200,
        modifiedCount: 0,
        upsertedCount: 0,
        deletedCount: 0,
      } as SignalResponse);
    } catch (error) {
      console.error("Transaction failed:", error);
      return NextResponse.json(
        {
          success: false,
          code: 500,
          error: "Database transaction failed",
        } as SignalResponse,
        { status: 500 }
      );
    } finally {
      await session.endSession();
    }
  } catch (error) {
    console.error("Error processing signals:", error);
    return NextResponse.json(
      {
        success: false,
        code: 500,
        error: "Internal server error",
      } as SignalResponse,
      { status: 500 }
    );
  }
}

export async function GET(request: Request) {
  try {
    console.log("GET /api/signals started");

    // Validate API key
    if (!(await validateApiKey())) {
      return NextResponse.json(
        {
          success: false,
          code: 401,
          error: "Unauthorized",
        } as SignalResponse,
        { status: 401 }
      );
    }

    // Get account information from query parameters
    const url = new URL(request.url);
    const accountId = parseInt(url.searchParams.get("accountId") || "0");
    const filterAccountId = parseInt(
      url.searchParams.get("filterAccountId") || "0"
    );
    const accountName = url.searchParams.get("accountName") || "";
    const balance = parseFloat(url.searchParams.get("balance") || "0");
    const equity = parseFloat(url.searchParams.get("equity") || "0");
    const lots = parseFloat(url.searchParams.get("lots") || "0");

    console.log(
      `Request parameters - AccountId: ${accountId}, FilterAccountId: ${filterAccountId}, Lots: ${lots}`
    );

    const client = await clientPromise;
    const db = client.db(process.env.MONGODB_DB);

    // Update account information if accountId is provided
    let accountInfo = null;
    if (accountId > 0) {
      accountInfo = await updateAccountInfo(
        accountId,
        accountName,
        balance,
        equity,
        db
      );
      if (!accountInfo) {
        return NextResponse.json(
          {
            success: false,
            code: 500,
            error: "Failed to update account information",
          } as SignalResponse,
          { status: 500 }
        );
      }
    }

    const collection = db.collection("signals");

    // Build query based on filterAccountId (or accountId if no filter) and lots
    interface SignalQuery {
      accountId?: number;
      lots?: { $gte?: number; $lte?: number };
    }

    const query: SignalQuery = {};

    // Use filterAccountId for signal filtering if provided, otherwise use accountId
    if (filterAccountId > 0) {
      query.accountId = filterAccountId;
      console.log(`Filtering signals for account: ${filterAccountId}`);
    } else if (accountId > 0) {
      query.accountId = accountId;
      console.log(`Using default account filter: ${accountId}`);
    }

    if (lots > 0) {
      // Add a small tolerance for floating-point comparison
      const tolerance = 0.0001;
      query.lots = {
        $gte: lots - tolerance,
        $lte: lots + tolerance,
      };
      console.log(
        `Filtering signals by lot size: ${lots} (with tolerance: ±${tolerance})`
      );
    }

    console.log("MongoDB Query:", JSON.stringify(query, null, 2));

    const signals = (await collection
      .find(query, {
        projection: {
          ticket: 1,
          symbol: 1,
          type: 1,
          lots: 1,
          accountId: 1,
          timestamp: 1,
          _id: 0,
        },
      })
      .sort({ timestamp: -1 })
      .toArray()) as unknown as MinimalTrade[];

    // Log detailed information about found signals
    console.log(`Found ${signals.length} signals matching criteria`);
    if (signals.length > 0) {
      console.log("Sample signal:", JSON.stringify(signals[0], null, 2));

      // Log unique lot sizes found
      const uniqueLots = [...new Set(signals.map((s) => s.lots))].sort(
        (a, b) => a - b
      );
      console.log("Unique lot sizes in results:", uniqueLots);
    }

    return NextResponse.json({
      success: true,
      code: 200,
      signals: signals || [],
      accountInfo: accountInfo,
    } as SignalResponse);
  } catch (error) {
    console.error("Error fetching signals:", error);
    return NextResponse.json(
      {
        success: false,
        code: 500,
        error: "Internal server error",
        signals: [],
      } as SignalResponse,
      { status: 500 }
    );
  }
}
