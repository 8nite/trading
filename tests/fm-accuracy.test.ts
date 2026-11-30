// FM analysis-accuracy fixes (memory/fm-analysis-accuracy-plan-2026-09-05.md).
// Pure-function tests only — no network, no Mongo.

import { describe, expect, it } from "vitest";

import {
  alignBenchmarkToEquity,
  isFilledFmOrder,
  isSyntheticFmOrder,
} from "@/lib/fm-guards";
import { mapCalibrationDoc, mapDecisionDoc } from "@/lib/fm-oversight";

describe("isSyntheticFmOrder", () => {
  it("flags TESTCAL and MagicMock broker ids, passes real orders", () => {
    expect(isSyntheticFmOrder({ ticker: "TESTCAL", side: "buy" })).toBe(true);
    expect(isSyntheticFmOrder({ ticker: "testcal", side: "buy" })).toBe(true);
    expect(
      isSyntheticFmOrder({ ticker: "CRUS", alpacaOrderId: "order-<MagicMock id='1'>" }),
    ).toBe(true);
    expect(
      isSyntheticFmOrder({
        ticker: "CRUS",
        side: "buy",
        alpacaOrderId: "5f2c8a9e-1111-2222-3333-444455556666",
        filled_avg_price: 89.1,
      }),
    ).toBe(false);
    expect(isSyntheticFmOrder(null)).toBe(false);
  });
});

describe("isFilledFmOrder", () => {
  it("accepts filled evidence, rejects bare submitted docs", () => {
    expect(isFilledFmOrder({ status: "filled" })).toBe(true);
    expect(isFilledFmOrder({ status: "EXECUTED" })).toBe(true);
    expect(isFilledFmOrder({ status: "submitted", filled_avg_price: 10.5 })).toBe(true);
    expect(
      isFilledFmOrder({ status: "submitted", alpaca_status: "OrderStatus.FILLED" }),
    ).toBe(true);
    // Unfilled GTC limit lingering for days — must not read as a fill.
    expect(isFilledFmOrder({ status: "submitted" })).toBe(false);
    expect(isFilledFmOrder({ status: "submitted", alpaca_status: "NEW" })).toBe(false);
    expect(isFilledFmOrder({})).toBe(false);
  });
});

describe("alignBenchmarkToEquity", () => {
  const bench = [
    { date: "2026-08-03", close: 100 },
    { date: "2026-08-04", close: 110 },
    { date: "2026-08-05", close: 121 },
  ];

  it("normalizes exact matches to % from the first point", () => {
    const r = alignBenchmarkToEquity(["2026-08-03", "2026-08-04", "2026-08-05"], bench);
    expect(r.hasBenchmark).toBe(true);
    expect(r.missingDays).toBe(0);
    expect(r.filled.map((v) => Number(v.toFixed(2)))).toEqual([0, 10, 21]);
  });

  it("bridges a weekend gap within the cap by forward-fill", () => {
    // 2026-08-08/09 is a weekend; nearest bench close (08-05) is 3-4d away.
    const r = alignBenchmarkToEquity(["2026-08-05", "2026-08-08", "2026-08-09"], bench);
    expect(r.hasBenchmark).toBe(true);
    expect(r.missingDays).toBe(0);
    expect(r.filled[1]).toBeCloseTo(r.filled[0], 9);
  });

  it("leaves far gaps missing instead of matching across weeks", () => {
    const r = alignBenchmarkToEquity(["2026-08-03", "2026-09-05"], bench);
    expect(r.hasBenchmark).toBe(true);
    expect(r.missingDays).toBe(1);
    // Flat across the gap (carries the last known level), never a drop to 0.
    expect(r.filled[1]).toBeCloseTo(r.filled[0], 9);
  });

  it("reports no benchmark when nothing is within range", () => {
    const r = alignBenchmarkToEquity(["2026-09-05"], bench);
    expect(r.hasBenchmark).toBe(false);
    expect(r.filled).toEqual([]);
    expect(r.missingDays).toBe(1);
  });

  it("backfills leading gaps flat from the first known level", () => {
    const r = alignBenchmarkToEquity(["2026-08-01", "2026-08-03"], bench);
    expect(r.hasBenchmark).toBe(true);
    // 08-01 is 2d before the first bench point: backfilled flat at the first
    // known normalized level (0% — the normalization base), not a cliff.
    expect(r.filled[0]).toBeCloseTo(r.filled[1], 9);
  });
});

describe("mapCalibrationDoc", () => {
  it("keeps an explicit calibrated=false with no known mode uncalibrated", () => {
    const r = mapCalibrationDoc({
      calibrated: false,
      thresholds: { buy: 0.55, sell: 0.45 },
    });
    expect(r.status).toBe("uncalibrated");
  });

  it("marks explicit true and known platt/isotonic modes calibrated", () => {
    expect(mapCalibrationDoc({ calibrated: true }).status).toBe("calibrated");
    expect(mapCalibrationDoc({ method: "platt" }).status).toBe("calibrated");
    expect(mapCalibrationDoc({ mode: "isotonic" }).status).toBe("calibrated");
  });

  it("renders a missing risk-on threshold as null, never the sell value", () => {
    const r = mapCalibrationDoc({ method: "platt", thresholds: { buy: 0.65, sell: 0.45 } });
    expect(r.thresholds.riskOn).toBeNull();
    const withRisk = mapCalibrationDoc({
      method: "platt",
      thresholds: { buy: 0.65, sell: 0.45, risk_on: 0.6 },
    });
    expect(withRisk.thresholds.riskOn).toBeCloseTo(0.6, 9);
  });
});

describe("mapDecisionDoc", () => {
  it("preserves the action so same-day distinct signals dedupe separately", () => {
    const buy = mapDecisionDoc({ _id: "a", ticker: "CRUS", action: "BUY", as_of: "2026-09-04", status: "pending" });
    const sell = mapDecisionDoc({ _id: "b", ticker: "CRUS", action: "SELL", as_of: "2026-09-04", status: "pending" });
    expect(buy.action).toBe("BUY");
    expect(sell.action).toBe("SELL");
    // The journal dedupe key includes action: these two must differ.
    const key = (c: { ticker: string; asOf: string; status: string; action: string }) =>
      `${c.ticker}:${c.asOf}:${c.status}:${c.action}`;
    expect(key(buy)).not.toBe(key(sell));
  });
});
