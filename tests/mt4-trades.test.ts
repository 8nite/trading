import { describe, it, expect } from "vitest";
import { buildMT4TradeHistory, buildMT4OpenPositions } from "@/lib/mt4";

// Paired MT4 history + open positions (pure transforms over /api/v1/positions
// rows). Locks: CLOSED-with-close_time → history newest-first, net =
// profit+commission+swap; OPEN (or status-less with no close_time) → open
// oldest-first with EA floating; pre-v2.09 zero open_price → null, never 0.

const closed = {
  ticket: "250000001", signal_id: "sig_1", symbol: "XAUUSD", direction: "LONG",
  open_time: "2026-10-28T10:00:00Z", open_price: 4000.5,
  close_time: "2026-10-28T12:00:00Z", close_price: 4010.5,
  lots: 0.1, profit: 100, commission: -2, swap: -1,
  status: "CLOSED", magic: 26032601,
};

describe("buildMT4TradeHistory", () => {
  it("pairs entry/exit with net P&L, newest close first", () => {
    const older = { ...closed, ticket: "1", close_time: "2026-10-27T12:00:00Z", profit: -10, commission: 0, swap: 0 };
    const rows = buildMT4TradeHistory([older, closed, { ticket: "3", status: "OPEN", symbol: "XAUUSD", direction: "LONG", lots: 0.1, open_time: "2026-10-29T00:00:00Z", open_price: 1, profit: 5, commission: 0, swap: 0 }]);
    expect(rows).toHaveLength(2);
    expect(rows[0].ticket).toBe("250000001");
    expect(rows[0].net).toBeCloseTo(97, 6);
    expect(rows[0].openPrice).toBeCloseTo(4000.5, 6);
    expect(rows[0].closePrice).toBeCloseTo(4010.5, 6);
    expect(rows[0].magic).toBe(26032601);
  });

  it("maps legacy zero open_price to null (never fabricated 0)", () => {
    const rows = buildMT4TradeHistory([{ ...closed, ticket: "9", open_price: 0 }]);
    expect(rows).toHaveLength(1);
    expect(rows[0].openPrice).toBeNull();
  });

  it("skips CLOSED rows without close_time", () => {
    expect(buildMT4TradeHistory([{ ...closed, close_time: null }])).toHaveLength(0);
  });
});

describe("buildMT4OpenPositions", () => {
  it("keeps OPEN and status-less rows, oldest first, with floating", () => {
    const rows = buildMT4OpenPositions([
      { ticket: "2", status: "OPEN", symbol: "WTI", direction: "SHORT", lots: 0.2, open_time: "2026-10-28T11:00:00Z", open_price: 60, profit: -3, commission: 0, swap: -0.5 },
      { ticket: "1", symbol: "WTI", direction: "SHORT", lots: 0.2, open_time: "2026-10-28T10:00:00Z", open_price: 61, profit: 4, commission: 0, swap: 0 },
      closed,
    ]);
    expect(rows.map((r) => r.ticket)).toEqual(["1", "2"]);
    expect(rows[0].floating).toBeCloseTo(4, 6);
    expect(rows[1].floating).toBeCloseTo(-3.5, 6);
  });
});
