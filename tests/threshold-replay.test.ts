import { describe, expect, it } from "vitest";

import { scoreThresholds } from "@/lib/threshold-replay";

const rows = (wins: number[], p = 0.9, start = 1) =>
  wins.map((w, i) => ({ ts: start + i, p, win: w }));

describe("scoreThresholds walk-forward", () => {
  it("skips fold 0 (train-only): scores only the held-out tail", () => {
    // 10 rows, folds=2 → fold0 = first 5 (all wins), held-out = last 5 (all losses)
    const all = [...rows([1, 1, 1, 1, 1], 0.9, 1), ...rows([0, 0, 0, 0, 0], 0.9, 6)];
    const [r] = scoreThresholds(all, [0.5], 2);
    expect(r.nBets).toBe(5);
    expect(r.wins).toBe(0);
    expect(r.winRate).toBe(0);
  });

  it("is monotonic in floor and computes cwReturn as edge minus SE", () => {
    const all = rows([1, 1, 1, 0], 0.8, 1).concat(rows([1, 0], 0.4, 5));
    const [lo, hi] = scoreThresholds(all, [0.3, 0.7], 2);
    expect(hi.nBets).toBeLessThanOrEqual(lo.nBets);
    // held-out = last 3 rows (folds=2, chunk=ceil(6/2)=3): p .8 win0, p .4 win1, p .4 win0
    // floor .7 → 1 bet (p .8, loss): wr=0, se=0, cw=-0.5
    expect(hi.nBets).toBe(1);
    expect(hi.winRate).toBe(0);
    expect(hi.cwReturn).toBeCloseTo(-0.5, 6);
    // brierDelta: agent predicted .8 on a loss → worse than 0.5 baseline → negative
    expect(hi.brierDelta).toBeLessThan(0);
  });

  it("rewards informative probabilities with positive brierDelta", () => {
    // held-out confident + correct beats the 0.5 baseline
    const all = rows([1, 1, 1, 1], 0.1, 1).concat(rows([1, 1, 1, 1], 0.9, 5));
    const [r] = scoreThresholds(all, [0.5], 2);
    expect(r.nBets).toBe(4);
    expect(r.winRate).toBe(1);
    expect(r.brierDelta).toBeGreaterThan(0);
    // wr=1 → SE=0 → cw = 0.5
    expect(r.cwReturn).toBeCloseTo(0.5, 6);
  });

  it("returns zeros on empty input", () => {
    const [r] = scoreThresholds([], [0.5]);
    expect(r.nBets).toBe(0);
    expect(r.brierDelta).toBe(0);
  });
});
