import { describe, expect, it, vi } from "vitest";

// react.cache is unavailable in vitest's node environment — stub it as a pass-through.
vi.mock("react", () => ({ cache: (fn: Function) => fn }));

import { validateLedgerRows } from "@/lib/dataquality";

const CAPS = { maxStake: 100, minPrice: 10, maxPrice: 200 };

describe("validateLedgerRows", () => {
  it("passes clean rows", () => {
    expect(validateLedgerRows([{ stake: 50, entryPrice: 100, estProb: 0.6 }], CAPS)).toEqual([]);
  });

  it("flags stake over max", () => {
    const errs = validateLedgerRows([{ stake: 150, entryPrice: 100, estProb: 0.6 }], CAPS);
    expect(errs.length).toBe(1);
    expect(errs[0]).toContain("stake");
  });

  it("flags price out of bounds and prob outside (0,1)", () => {
    const errs = validateLedgerRows(
      [{ stake: 10, entryPrice: 5, estProb: 0.5 }],
      CAPS,
    );
    expect(errs.some((e) => e.includes("entryPrice"))).toBe(true);
    const errs2 = validateLedgerRows(
      [
        { stake: 10, entryPrice: 50, estProb: 0 },
        { stake: 10, entryPrice: 50, estProb: 1 },
        { stake: 10, entryPrice: 50, estProb: 1.5 },
      ],
      CAPS,
    );
    expect(errs2).toHaveLength(3);
    expect(errs2.every((e) => e.includes("estProb"))).toBe(true);
  });

  it("flags non-numeric fields", () => {
    const errs = validateLedgerRows([{ stake: "x", entryPrice: NaN, estProb: "y" }], CAPS);
    expect(errs.length).toBe(3);
  });
});
