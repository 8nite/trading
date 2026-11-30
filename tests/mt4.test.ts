import { describe, expect, it } from "vitest";
import { isMT4MarketClosed } from "@/lib/mt4";

// 2026-08-22 is a Saturday, 2026-08-20 a Thursday (UTC).
const SATURDAY = new Date("2026-08-22T12:00:00Z");
const THURSDAY = new Date("2026-08-20T12:00:00Z");

describe("isMT4MarketClosed", () => {
  it("treats uniform weekend staleness as a closed market", () => {
    expect(
      isMT4MarketClosed({ fresh_symbols: [], stale_symbols: ["XAUUSD", "WTI"] }, SATURDAY),
    ).toBe(true);
  });

  it("does not excuse staleness on a weekday", () => {
    expect(
      isMT4MarketClosed({ fresh_symbols: [], stale_symbols: ["XAUUSD", "WTI"] }, THURSDAY),
    ).toBe(false);
  });

  it("does not excuse partial staleness on a weekend", () => {
    expect(
      isMT4MarketClosed({ fresh_symbols: ["XAUUSD"], stale_symbols: ["WTI"] }, SATURDAY),
    ).toBe(false);
  });

  it("returns false when bars are missing", () => {
    expect(isMT4MarketClosed(null, SATURDAY)).toBe(false);
    expect(isMT4MarketClosed(undefined, SATURDAY)).toBe(false);
  });
});
