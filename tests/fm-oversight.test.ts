import { describe, expect, it } from "vitest";

import {
  calibrationDelta,
  getFmCalibrationReport,
  getFmDecisionJournalCards,
  mapCalibrationDoc,
  mapDecisionDoc,
  scoreLine,
} from "@/lib/fm-oversight";

describe("mapCalibrationDoc", () => {
  it("maps a full platt artifact with weights normalization", () => {
    expect(mapCalibrationDoc({
      method: "platt",
      calibrated: true,
      generated_at: "2026-09-20T13:00:00Z",
      a: -1.2,
      b: 0.3,
      thresholds: { buy: 0.6, sell: 0.4, risk_on: 0.5 },
      weights: { fund: 0.5, news: 0.2, tech: 0.3, junk: "x" },
      curve: [{ bin: 1, pred_mean: 0.6, observed: 0.7, count: 10 }],
      n_labels: 120,
    })).toMatchObject({
      mode: "platt",
      status: "calibrated",
      generatedAt: "2026-09-20T13:00:00.000Z",
      platt: { a: -1.2, b: 0.3 },
      thresholds: { buy: 0.6, sell: 0.4, riskOn: 0.5 },
      weights: { fundamental: 0.5, news: 0.2, technical: 0.3 },
      curve: [{ bin: 1, predMean: 0.6, observed: 0.7, count: 10 }],
      nLabels: 120,
    });
  });

  it("stays uncalibrated on explicit false without known mode, with threshold defaults", () => {
    expect(mapCalibrationDoc({ calibrated: false, timestamp: "2026-09-20T13:00:00Z", skip_code: "INSUFFICIENT_LABELS" })).toMatchObject({
      mode: "uncalibrated",
      status: "uncalibrated",
      thresholds: { buy: 0.55, sell: 0.45, riskOn: null },
      weights: undefined,
      curve: [],
      skipCode: "INSUFFICIENT_LABELS",
    });
  });

  it("requires both platt params and drops non-finite numbers", () => {
    const r = mapCalibrationDoc({ mode: "isotonic", thresholds: { buy: "high", sell: null }, a: 1 });
    expect(r.status).toBe("calibrated"); // known mode name counts
    expect(r.platt).toBeUndefined(); // b missing
    // Explicit null behaves like a missing key (not Number(null) === 0).
    expect(r.thresholds).toMatchObject({ buy: 0.55, sell: 0.45 });
  });
});

describe("mapDecisionDoc", () => {
  it("maps a resolved card with lesson, alpha and truncated thesis hash", () => {
    expect(mapDecisionDoc({
      _id: "abc",
      ticker: "NVDA",
      action: "BUY",
      status: "resolved",
      scores: { fundamental: 0.8, junk: "x" },
      thesis_hash: "deadbeefcafe1234",
      as_of: "2026-09-20",
      realized_return: 0.05,
      alpha: 0.01,
      lesson: "  sized right  ",
      lesson_status: "learned",
    })).toMatchObject({
      id: "abc",
      ticker: "NVDA",
      action: "BUY",
      status: "resolved",
      scores: { fundamental: 0.8 },
      thesisHash: "deadbeefcafe",
      asOf: "2026-09-20",
      realizedReturn: 0.05,
      alpha: 0.01,
      lesson: "sized right",
      lessonStatus: "learned",
    });
  });

  it("defaults to pending with nulls for blank/garbage fields", () => {
    expect(mapDecisionDoc({ ticker: "AAPL", lesson: "   ", realized_return: "n/a" })).toMatchObject({
      id: "",
      action: "",
      status: "pending",
      scores: undefined,
      thesisHash: undefined,
      realizedReturn: null,
      alpha: null,
      lesson: null,
    });
  });
});

describe("reader fail-soft contracts (mongo unconfigured under vitest)", () => {
  it("returns null / [] without a configured mongo", async () => {
    await expect(getFmCalibrationReport()).resolves.toBeNull();
    await expect(getFmDecisionJournalCards()).resolves.toEqual([]);
  });
});

describe("calibration score overlay", () => {
  it("passes through doc.score defensively", () => {
    const r = mapCalibrationDoc({
      method: "platt",
      generated_at: "2026-09-20T13:00:00Z",
      thresholds: { buy: 0.6, sell: 0.4 },
      score: {
        brierAgent: 0.2,
        brierBaseline: 0.25,
        buckets: [{ range: "0.5-0.6", n: 50, realized: 0.55, junk: 1 }],
        thresholdSweep: [{ floor: 0.55, n: 100, winRate: 0.6 }],
        n: 109,
      },
    });
    // brierDelta derived as baseline − agent when absent
    expect(r.score?.brierDelta).toBeCloseTo(0.05, 9);
    expect(r.score?.buckets).toEqual([{ range: "0.5-0.6", n: 50, realized: 0.55 }]);
    expect(r.score?.thresholdSweep).toEqual([{ floor: 0.55, n: 100, winRate: 0.6 }]);
    expect(scoreLine(r.score)).toBe("brier_delta +0.050 (n=109)");
  });

  it("accepts top-level snake_case brier variants, drops garbage", () => {
    const r = mapCalibrationDoc({
      thresholds: {},
      brier_agent: 0.21,
      brier_baseline: "bad",
      buckets: "junk",
    });
    expect(r.score?.brierAgent).toBe(0.21);
    expect(r.score?.brierBaseline).toBeUndefined();
    expect(r.score?.buckets).toEqual([]);
    expect(scoreLine(r.score)).toBe("—");
  });

  it("leaves score undefined on legacy artifacts, formats missing as —", () => {
    expect(mapCalibrationDoc({ thresholds: {} }).score).toBeUndefined();
    expect(scoreLine(undefined)).toBe("—");
    expect(scoreLine(null)).toBe("—");
    expect(calibrationDelta([])).toBeUndefined();
    expect(calibrationDelta([
      { predMean: 0.6, observed: 0.7, count: 10 },
      { predMean: 0.5, observed: 0.5, count: 10 },
    ])).toBeCloseTo(0.05, 9);
  });
});
