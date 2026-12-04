import { describe, it, expect } from "vitest";
import { buildMT4TradeHistory, filterMT4ClosedTrades, summarizeMT4ForwardTest } from "../lib/mt4";
import { readFileSync } from "fs";
import { join } from "path";

describe("summarizeMT4ForwardTest", () => {
  const now = new Date("2026-12-04T12:00:00Z").getTime();

  it("splits 30d vs 90d windows, live vs quarantine lanes, and per-symbol rows", () => {
    const trades = buildMT4TradeHistory([
      {
        ticket: "1",
        symbol: "BTCUSD",
        direction: "SHORT",
        lots: 0.03,
        open_time: "2026-11-25T05:00:00Z",
        open_price: 55000,
        close_time: "2026-11-25T08:00:00Z",
        close_price: 53000,
        profit: 60,
        commission: 0,
        swap: -1,
        status: "CLOSED",
        magic: 26032601,
      },
      {
        ticket: "2",
        symbol: "XAUUSD",
        direction: "LONG",
        lots: 0.02,
        open_time: "2026-11-26T05:00:00Z",
        open_price: 3800,
        close_time: "2026-11-26T06:00:00Z",
        close_price: 3785,
        profit: -30,
        commission: 0,
        swap: 0,
        status: "CLOSED",
        magic: 26032602,
      },
      {
        ticket: "3",
        symbol: "WTI",
        direction: "LONG",
        lots: 0.3,
        open_time: "2026-10-10T10:00:00Z",
        open_price: 84,
        close_time: "2026-10-10T12:00:00Z",
        close_price: 83,
        profit: -90,
        commission: 0,
        swap: 0,
        status: "CLOSED",
        magic: 26032601,
      },
    ]);

    const res = summarizeMT4ForwardTest(trades, now);
    expect(res.w30d.trades).toBe(2);
    expect(res.w30d.net).toBeCloseTo(29);
    expect(res.w30d.liveNet).toBeCloseTo(59);
    expect(res.w30d.quarantineNet).toBeCloseTo(-30);

    expect(res.w90d.trades).toBe(3);
    expect(res.w90d.net).toBeCloseTo(-61);
    expect(res.w90d.maxDD).toBeGreaterThanOrEqual(30);

    expect(res.byStrategy.map((r) => r.key)).toEqual([
      "BTCUSD:SHORT:live",
      "WTI:LONG:live",
      "XAUUSD:LONG:quarantine",
    ]);
  });

  it("filters the history by symbol, direction alias, and lane", () => {
    const trades = buildMT4TradeHistory([
      { ticket: "1", symbol: "BTCUSD", direction: "SHORT", lots: 0.03, open_time: "2026-11-25T05:00:00Z", open_price: 55000, close_time: "2026-11-25T08:00:00Z", close_price: 53000, profit: 60, commission: 0, swap: -1, status: "CLOSED", magic: 26032601 },
      { ticket: "2", symbol: "BTCUSD", direction: "SELL", lots: 0.02, open_time: "2026-11-26T05:00:00Z", open_price: 55000, close_time: "2026-11-26T08:00:00Z", close_price: 54000, profit: 20, commission: 0, swap: 0, status: "CLOSED", magic: 26032601 },
      { ticket: "3", symbol: "BTCUSD", direction: "LONG", lots: 0.02, open_time: "2026-11-26T09:00:00Z", open_price: 55000, close_time: "2026-11-26T10:00:00Z", close_price: 54000, profit: -20, commission: 0, swap: 0, status: "CLOSED", magic: 26032602 },
      { ticket: "4", symbol: "WTI", direction: "LONG", lots: 0.3, open_time: "2026-11-26T11:00:00Z", open_price: 84, close_time: "2026-11-26T12:00:00Z", close_price: 83, profit: -90, commission: 0, swap: 0, status: "CLOSED", magic: 26032601 },
    ]);

    expect(filterMT4ClosedTrades(trades, { symbol: "btcusd", direction: "SHORT", lane: "live" }).map((t) => t.ticket)).toEqual(["2", "1"]);
    expect(filterMT4ClosedTrades(trades, { symbol: "BTCUSD", direction: "LONG", lane: "quarantine" }).map((t) => t.ticket)).toEqual(["3"]);
    expect(filterMT4ClosedTrades(trades, { lane: "live" }).map((t) => t.ticket)).toEqual(["4", "2", "1"]);
    expect(filterMT4ClosedTrades(trades, {})).toHaveLength(4);
  });

  it("ships SignalTrader EA v3.18 with +150s synth-bar threshold and H1-capable poll", () => {
    const src = readFileSync(join(process.cwd(), "ea", "SignalTrader.mq4"), "utf8");
    expect(src).toContain('string EA_VERSION = "3.18";');
    expect(src).toContain("brokerNow >= synthAnchor + 150");
    expect(src).not.toContain('"&timeframe=M1"');
    expect(src).toContain("AccountFreeMarginCheck");
    expect(src).toContain("MODE_STOPLEVEL");
  });
});
