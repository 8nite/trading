import { describe, expect, it } from "vitest";
import { cumulative, downsample } from "@/lib/equity";

describe("cumulative", () => {
  it("running-sums daily nets", () => {
    expect(cumulative([10, -4, 6])).toEqual([10, 6, 12]);
  });
  it("empty in, empty out", () => {
    expect(cumulative([])).toEqual([]);
  });
  it("treats non-finite entries as 0", () => {
    expect(cumulative([5, NaN, Infinity, 5])).toEqual([5, 5, 5, 10]);
  });
});

describe("downsample", () => {
  it("returns a copy when under the cap", () => {
    const a = [1, 2, 3];
    const out = downsample(a, 400);
    expect(out).toEqual([1, 2, 3]);
    expect(out).not.toBe(a);
  });
  it("caps long series while preserving first + last", () => {
    const a = Array.from({ length: 20000 }, (_, i) => i);
    const out = downsample(a, 400);
    expect(out.length).toBeLessThanOrEqual(400);
    expect(out[0]).toBe(0);
    expect(out[out.length - 1]).toBe(19999);
  });
  it("stays strictly increasing on a sorted input", () => {
    const a = Array.from({ length: 1000 }, (_, i) => i);
    const out = downsample(a, 100);
    expect(out.length).toBe(100);
    for (let i = 1; i < out.length; i++) expect(out[i]).toBeGreaterThan(out[i - 1]);
  });
});
