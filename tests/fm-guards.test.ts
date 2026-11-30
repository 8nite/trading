import { describe, expect, it } from "vitest";

// Fixtures reproduce the exact bad doc shapes documented in mission diagnostics:
//  1. 2026-07-07 phantom equity snapshot (equity=47,037 vs ~99k account) —
//     produced a phantom −53% drawdown in equity-curve consumers.
//  2. Pre-2026-07-23 risk_snapshots with negative positions_value (sign bug) —
//     raw summation corrupts gross-exposure / invested-fraction math.
//  3. Duplicated logical order docs (2026-05-25/26): the same broker fill
//     stored under multiple Mongo docs with different _id/createdAt.

import {
  PHANTOM_EQUITY_DATE,
  LEGACY_POSITIONS_VALUE_CUTOFF,
  equityFlagReason,
  sanitizeEquityCurve,
  isLegacyNegativePositionsValue,
  sanitizePositionsValue,
  sumPositionsValueForExposure,
  brokerOrderKey,
  dedupeOrders,
  type EquityPoint,
} from "@/lib/fm-guards";

// ─── 1. Phantom equity point (2026-07-07 equity=47,037) ───────────────────

describe("phantom equity guard", () => {
  const goodDay1: EquityPoint = { ts: "2026-07-03T20:30:00.000Z", equity: 99600.12 };
  const phantom: EquityPoint = { ts: "2026-07-07T17:00:00.000Z", equity: 47037 };
  const goodDay2: EquityPoint = { ts: "2026-07-08T20:30:00.000Z", equity: 99800.45 };

  it("flags the documented 2026-07-07 equity=47,037 point", () => {
    const reason = equityFlagReason(phantom, goodDay1, goodDay2);
    expect(reason).toBeTruthy();
    expect(reason).toContain("2026-07-07");
    expect(PHANTOM_EQUITY_DATE).toBe("2026-07-07");
  });

  it("flags an isolated >50% dip even on a different date (generic rule)", () => {
    const otherPhantom: EquityPoint = { ts: "2026-06-15T17:00:00.000Z", equity: 30000 };
    expect(equityFlagReason(otherPhantom, goodDay1, goodDay2)).toBeTruthy();
  });

  it("keeps legit points (no flag for normal series)", () => {
    expect(equityFlagReason(goodDay1, undefined, phantom)).toBeNull();
    expect(equityFlagReason(goodDay2, phantom, undefined)).toBeNull();
  });

  it("keeps a real multi-day drawdown (dip sustained, not isolated)", () => {
    const crashDay: EquityPoint = { ts: "2026-07-10T20:30:00.000Z", equity: 48000 };
    const crashNext: EquityPoint = { ts: "2026-07-11T20:30:00.000Z", equity: 47500 };
    // prev=99.6k → 48k dips >50%, but next day stays ~47.5k (recovers no)
    expect(equityFlagReason(crashDay, goodDay2, crashNext)).toBeNull();
  });

  it("sanitizeEquityCurve drops the phantom point so no −53% drawdown survives", () => {
    const curve = [
      goodDay1,
      phantom,
      goodDay2,
      { ts: "2026-07-09T20:30:00.000Z", equity: 99950 },
    ];
    const { kept, flagged } = sanitizeEquityCurve(curve);
    expect(kept.map((p) => p.ts)).not.toContain(phantom.ts);
    expect(kept).toHaveLength(3);
    expect(flagged).toHaveLength(1);
    expect(flagged[0].flagReason).toContain("2026-07-07");
    // Consecutive kept equities never diverge >50% ⇒ no phantom drawdown
    for (let i = 1; i < kept.length; i++) {
      expect(kept[i].equity).toBeGreaterThan(kept[i - 1].equity * 0.5);
    }
  });
});

// ─── 2. Legacy negative positions_value (pre-2026-07-23 sign bug) ─────────

describe("legacy positions_value guard", () => {
  const badDoc = { timestamp: "2026-07-20T17:00:00.000Z", positions_value: -12345.67 };
  const goodDoc = { timestamp: "2026-07-20T17:00:00.000Z", positions_value: 58200 };
  const postCutoffNegative = { timestamp: "2026-07-24T17:00:00.000Z", positions_value: -500 };

  it("detects pre-2026-07-23 negative positions_value docs", () => {
    expect(isLegacyNegativePositionsValue(badDoc)).toBe(true);
    expect(LEGACY_POSITIONS_VALUE_CUTOFF).toBe("2026-07-23");
  });

  it("does not flag pre-cutoff positive or post-cutoff docs as legacy-bad", () => {
    expect(isLegacyNegativePositionsValue(goodDoc)).toBe(false);
    expect(isLegacyNegativePositionsValue(postCutoffNegative)).toBe(false);
    expect(isLegacyNegativePositionsValue({ positions_value: -1 })).toBe(false); // no timestamp
  });

  it("sanitizePositionsValue flags + excludes the legacy-bad doc from sums", () => {
    const s = sanitizePositionsValue(badDoc);
    expect(s.flagged).toBe(true);
    expect(s.excluded).toBe(true);
    expect(s.reason).toContain("sign");
  });

  it("sanitizePositionsValue treats post-cutoff negatives as suspicious but not legacy-bad", () => {
    const s = sanitizePositionsValue(postCutoffNegative);
    expect(s.flagged).toBe(true);
    expect(s.excluded).toBe(true);
    expect(s.reason).not.toContain("sign");
  });

  it("sumPositionsValueForExposure never sums known-bad docs raw", () => {
    const docs = [goodDoc, badDoc, postCutoffNegative, { timestamp: "2026-07-25T17:00:00.000Z", positions_value: 1000 }];
    // only 58,200 + 1,000 count; -12,345.67 and -500 are ignored entirely
    expect(sumPositionsValueForExposure(docs)).toBeCloseTo(59200, 6);
    expect(sumPositionsValueForExposure([badDoc])).toBe(0);
    expect(sumPositionsValueForExposure([])).toBe(0);
  });
});

// ─── 3. Duplicate logical orders (2026-05-25/26) ──────────────────────────

describe("order dedup guard", () => {
  // Same broker fill duplicated under two Mongo docs (different _id/createdAt,
  // same stable broker-order identity: alpacaOrderId + filledAt).
  const dupA = {
    _id: "aaa",
    ticker: "CRUS",
    side: "buy",
    shares: 21,
    alpacaOrderId: "5f2c8a9e-1111-2222-3333-444455556666",
    filledAt: "2026-05-26T13:30:00.000Z",
    createdAt: "2026-05-25T20:15:00.000Z",
    filled_avg_price: 89.1,
  };
  const dupB = {
    _id: "bbb",
    ticker: "CRUS",
    side: "buy",
    shares: 21,
    alpacaOrderId: "5f2c8a9e-1111-2222-3333-444455556666",
    filledAt: "2026-05-26T13:30:00.000Z",
    createdAt: "2026-05-26T13:31:00.000Z",
    filled_avg_price: 89.1,
  };
  const distinct = {
    _id: "ccc",
    ticker: "CTAS",
    side: "buy",
    shares: 14,
    alpacaOrderId: "7b1d0f2a-9999-8888-7777-666655554444",
    filledAt: "2026-05-27T13:30:00.000Z",
    createdAt: "2026-05-27T13:30:00.000Z",
    filled_avg_price: 172.4,
  };

  it("brokerOrderKey is stable across docs of the same broker fill", () => {
    expect(brokerOrderKey(dupA)).toBe(brokerOrderKey(dupB));
    expect(brokerOrderKey(dupA)).not.toBe(brokerOrderKey(distinct));
    expect(brokerOrderKey(dupA)).toContain("5f2c8a9e-1111-2222-3333-444455556666");
  });

  it("dedupeOrders counts the 05-25/26 duplicates once", () => {
    const { kept, flagged } = dedupeOrders([dupA, dupB, distinct]);
    expect(kept).toHaveLength(2);
    expect(kept.map((o: any) => o._id)).toEqual(["aaa", "ccc"]); // first occurrence wins
    expect(flagged).toHaveLength(1);
    expect(flagged[0].dedupeKey).toBe(brokerOrderKey(dupA));
  });

  it("preserves partial fills (same alpacaOrderId, distinct filledAt)", () => {
    const fill1 = { ...dupA, _id: "f1", filledAt: "2026-05-26T13:30:00.000Z" };
    const fill2 = { ...dupA, _id: "f2", filledAt: "2026-05-26T13:32:00.000Z" };
    const { kept } = dedupeOrders([fill1, fill2]);
    expect(kept).toHaveLength(2);
  });

  it("counts duplicate submissions of one signal once (live 05-25/26 shape)", () => {
    // Live shape: same signal_id + shares + run_id + fill price, seconds apart,
    // each retry carrying its OWN alpacaOrderId.
    const sub1 = {
      _id: "sub1", ticker: "DECK", side: "buy", shares: 44, status: "filled",
      signal_id: "6a15ea3fb4e5e99246804a5c", run_id: "20260526-184506",
      alpacaOrderId: "26dc72e1-01ce-44e2-b8bd-d06ef389c1aa", filled_avg_price: 110.01,
      createdAt: "2026-05-26T18:45:09.000Z",
    };
    const sub2 = {
      ...sub1, _id: "sub2",
      alpacaOrderId: "fdfe5be3-8f53-49ba-aac4-72b9bb739301",
      createdAt: "2026-05-26T18:45:12.000Z",
    };
    const { kept, flagged } = dedupeOrders([sub1, sub2]);
    expect(kept).toHaveLength(1);
    expect(flagged).toHaveLength(1);
    expect(flagged[0].dedupeKey).toContain("6a15ea3fb4e5e99246804a5c");
  });

  it("keeps buy and sell referencing the same signal distinct (side in identity)", () => {
    const buy = { _id: "b1", ticker: "G", side: "buy", shares: 157, signal_id: "6a15ea39b4e5e99246804a55" };
    const sell = { _id: "s1", ticker: "G", side: "sell", shares: 157, signal_id: "6a15ea39b4e5e99246804a55" };
    const { kept } = dedupeOrders([buy, sell]);
    expect(kept).toHaveLength(2);
  });

  it("falls back to a documented logical identity when no broker id exists", () => {
    const noIdA = { _id: "x1", ticker: "GOOGL", side: "sell", shares: 5, createdAt: "2026-05-25T14:00:00.000Z" };
    const noIdB = { _id: "x2", ticker: "GOOGL", side: "sell", shares: 5, createdAt: "2026-05-25T14:00:00.000Z" };
    const noIdC = { _id: "x3", ticker: "GOOGL", side: "sell", shares: 5, createdAt: "2026-05-26T14:00:00.000Z" };
    const { kept } = dedupeOrders([noIdA, noIdB, noIdC]);
    expect(kept).toHaveLength(2); // x1+x2 collapse, x3 is a different logical order
  });
});
