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
  enableAlerts: boolean; // Flag to enable/disable alerts for this account
  telegramChatId?: string; // Optional override for account-specific telegram chat
}

interface MinimalTrade {
  ticket: number;
  symbol: string;
  type: string;
  lots: number;
}

interface TradeResponse {
  success: boolean;
  code: number;
  trades?: MinimalTrade[];
  error?: string;
  modifiedCount?: number;
  upsertedCount?: number;
  deletedCount?: number;
}

// Helper function to check if a trade is open
function isOpenTrade(type: string): boolean {
  const upperType = type.toUpperCase();
  return upperType === "BUY" || upperType === "SELL";
}

// Helper function to update account information
async function updateAccountInfo(
  accountId: number,
  accountName: string,
  balance: number,
  equity: number,
  db: Db,
  session?: ClientSession
) {
  const accountInfo: Account = {
    accountId,
    accountName,
    balance,
    equity,
    lastUpdate: new Date(),
    enableAlerts: true, // Assuming default enableAlerts to true
  };

  const accountsCollection = db.collection("accounts");
  await accountsCollection.updateOne(
    { accountId: accountInfo.accountId },
    { $set: accountInfo },
    { upsert: true, session }
  );

  console.log(`Account ${accountInfo.accountId} information updated`);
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
    console.log("POST /api/trades started");

    // Validate API key
    if (!(await validateApiKey())) {
      return NextResponse.json(
        {
          success: false,
          code: 401,
          error: "Unauthorized",
        } as TradeResponse,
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
        } as TradeResponse,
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
        })
      );

    const client = await clientPromise;
    const session = client.startSession();

    try {
      await session.withTransaction(async () => {
        const db = client.db(process.env.MONGODB_DB);
        const tradesCollection = db.collection(
          process.env.MONGODB_COLLECTION || "trades"
        );

        // Update account information
        await updateAccountInfo(
          body.accountId,
          body.accountName,
          body.balance,
          body.equity,
          db,
          session
        );

        // Get all ticket numbers from the open trades list
        const openTradeTickets = openTrades.map(
          (trade: MinimalTrade) => trade.ticket
        );

        // First, fetch existing trades from database
        const existingTrades = (await tradesCollection
          .find(
            {},
            {
              projection: {
                ticket: 1,
                symbol: 1,
                type: 1,
                lots: 1,
                _id: 0,
              },
            }
          )
          .toArray()) as unknown as MinimalTrade[];
        const existingTickets = existingTrades.map(
          (trade: MinimalTrade) => trade.ticket
        );

        // Find tickets to delete (trades in DB but not in incoming open trades)
        const ticketsToDelete = existingTickets.filter(
          (ticket) => !openTradeTickets.includes(ticket)
        );

        // Find trades to upsert (new trades or potentially modified trades)
        const tradesToUpsert = openTrades.filter(
          (trade: MinimalTrade) =>
            !existingTickets.includes(trade.ticket) ||
            existingTrades.some(
              (existingTrade) =>
                existingTrade.ticket === trade.ticket &&
                existingTrade.lots !== trade.lots
            )
        );

        console.log(
          `Sync summary - Delete: ${ticketsToDelete.length}, Upsert: ${tradesToUpsert.length}`
        );

        // Delete trades that are no longer open
        const deleteResult = await tradesCollection.deleteMany(
          {
            ticket: { $in: ticketsToDelete },
          },
          { session }
        );

        if (tradesToUpsert.length > 0) {
          // Prepare bulk operations for upsert
          const bulkOps = tradesToUpsert.map((trade: MinimalTrade) => ({
            updateOne: {
              filter: { ticket: trade.ticket },
              update: {
                $set: {
                  ...trade,
                  timestamp: new Date(),
                },
              },
              upsert: true,
            },
          }));

          // Execute bulk operations
          const result = await tradesCollection.bulkWrite(bulkOps, { session });
          console.log(
            `Sync complete - Modified: ${result.modifiedCount}, Upserted: ${result.upsertedCount}, Deleted: ${deleteResult.deletedCount}`
          );

          return NextResponse.json({
            success: true,
            code: 200,
            modifiedCount: result.modifiedCount,
            upsertedCount: result.upsertedCount,
            deletedCount: deleteResult.deletedCount,
          } as TradeResponse);
        } else {
          // If no open trades, just return the delete count
          return NextResponse.json({
            success: true,
            code: 200,
            modifiedCount: 0,
            upsertedCount: 0,
            deletedCount: deleteResult.deletedCount,
          } as TradeResponse);
        }
      });

      // If we get here without returning inside withTransaction, it means no trades were processed
      return NextResponse.json({
        success: true,
        code: 200,
        modifiedCount: 0,
        upsertedCount: 0,
        deletedCount: 0,
      } as TradeResponse);
    } catch (error) {
      console.error("Transaction failed:", error);
      return NextResponse.json(
        {
          success: false,
          code: 500,
          error: "Database transaction failed",
        } as TradeResponse,
        { status: 500 }
      );
    } finally {
      await session.endSession();
    }
  } catch (error) {
    console.error("Error processing trades:", error);
    return NextResponse.json(
      {
        success: false,
        code: 500,
        error: "Internal server error",
      } as TradeResponse,
      { status: 500 }
    );
  }
}

export async function GET(request: Request) {
  try {
    console.log("GET /api/trades started");

    // Validate API key
    if (!(await validateApiKey())) {
      return NextResponse.json(
        {
          success: false,
          code: 401,
          error: "Unauthorized",
        } as TradeResponse,
        { status: 401 }
      );
    }

    // Get account information from query parameters
    const url = new URL(request.url);
    const accountId = parseInt(url.searchParams.get("accountId") || "0");
    const accountName = url.searchParams.get("accountName") || "";
    const balance = parseFloat(url.searchParams.get("balance") || "0");
    const equity = parseFloat(url.searchParams.get("equity") || "0");

    const client = await clientPromise;
    const db = client.db(process.env.MONGODB_DB);

    // Update account information if accountId is provided
    if (accountId > 0) {
      await updateAccountInfo(accountId, accountName, balance, equity, db);
    }

    const collection = db.collection(
      process.env.MONGODB_COLLECTION || "trades"
    );

    const trades = (await collection
      .find(
        {},
        {
          projection: {
            ticket: 1,
            symbol: 1,
            type: 1,
            lots: 1,
            _id: 0,
          },
        }
      )
      .sort({ timestamp: -1 })
      .limit(1000)
      .toArray()) as unknown as MinimalTrade[];

    return NextResponse.json({
      success: true,
      code: 200,
      trades: trades || [],
    } as TradeResponse);
  } catch (error) {
    console.error("Error fetching trades:", error);
    return NextResponse.json(
      {
        success: false,
        code: 500,
        error: "Internal server error",
        trades: [],
      } as TradeResponse,
      { status: 500 }
    );
  }
}
