import { describe, expect, it } from "vitest";
import { getHSIStrategyPnL, getHSISummary, fillSleeve, fillDirection, isForcedExplore, parseExploreBudget, summarize, matchHsiOutcomes } from "@/lib/hsi";

describe("getHSIStrategyPnL", () => {
  it("always returns all registered sleeve IDs (s1_control, s2_spread, s4_ivsell) including zero-history entries", async () => {
    const res = await getHSIStrategyPnL();
    expect(res).toBeDefined();
    expect(res.strategies).toBeDefined();

    const sleeveIds = res.strategies.map((s) => s.strategyId);
    expect(sleeveIds).toContain("s1_control");
    expect(sleeveIds).toContain("s2_spread");
    expect(sleeveIds).toContain("s4_ivsell");

    // Check that s2_spread and s4_ivsell exist with zero trades / zero realized PnL
    const s2 = res.strategies.find((s) => s.strategyId === "s2_spread");
    expect(s2).toBeDefined();
    expect(s2?.trades).toBe(0);
    expect(s2?.realized).toBe(0);
    expect(s2?.wins).toBe(0);
    expect(s2?.losses).toBe(0);

    const s4 = res.strategies.find((s) => s.strategyId === "s4_ivsell");
    expect(s4).toBeDefined();
    expect(s4?.trades).toBe(0);
    expect(s4?.realized).toBe(0);
    expect(s4?.wins).toBe(0);
    expect(s4?.losses).toBe(0);
  });
});

describe("fillSleeve / isForcedExplore", () => {
  it("attributes s5_explore fills to s5, everything else to s1", () => {
    expect(fillSleeve({ strategy_id: "s5_explore" })).toBe("s5");
    expect(fillSleeve({ strategy_id: "s1_control" })).toBe("s1");
    expect(fillSleeve({})).toBe("s1");
    expect(fillSleeve(null)).toBe("s1");
  });

  it("flags forced fills by sleeve or [forced] rationale", () => {
    expect(isForcedExplore({ strategy_id: "s5_explore" })).toBe(true);
    expect(isForcedExplore({ rationale: "prob_up=0.49 [forced] conf=0.013" })).toBe(true);
    expect(isForcedExplore({ strategy_id: "s1_control", rationale: "model signal" })).toBe(false);
    expect(isForcedExplore({})).toBe(false);
    expect(isForcedExplore(null)).toBe(false);
  });
});

describe("getHSISummary sleeve split", () => {
  it("s1 + s5 fills always equal total fills", async () => {
    const s = await getHSISummary();
    expect(s.s1Fills30d + s.s5Fills30d).toBe(s.totalTrades30d);
  });

  it("s5 PUT + CALL fills never exceed s5 fills", async () => {
    const s = await getHSISummary();
    expect(s.s5PutFills30d + s.s5CallFills30d).toBeLessThanOrEqual(s.s5Fills30d);
  });
});

describe("fillDirection", () => {
  it("prefers explicit direction, falls back to Futu code, ? when unknown", () => {
    expect(fillDirection({ direction: "PUT", code: "HK.HSI261016C24300000" })).toBe("PUT");
    expect(fillDirection({ direction: "call" })).toBe("CALL");
    expect(fillDirection({ code: "HK.HSI261016P24000000" })).toBe("PUT");
    expect(fillDirection({ code: "HK.HSI261016C24300000" })).toBe("CALL");
    expect(fillDirection({})).toBe("?");
    expect(fillDirection(null)).toBe("?");
  });
});

describe("getHSIStrategyPnL PUT/CALL split", () => {
  it("split counts never exceed sleeve totals and fields are finite", async () => {
    const res = await getHSIStrategyPnL();
    for (const st of res.strategies) {
      expect(st.putTrades + st.callTrades).toBeLessThanOrEqual(st.trades);
      for (const v of [st.putRealized, st.callRealized]) expect(Number.isFinite(v)).toBe(true);
    }
  });
});

describe("getHSIStrategyPnL exit mix", () => {
  it("exit counts sum to sleeve totals", async () => {
    const res = await getHSIStrategyPnL();
    for (const st of res.strategies) {
      const mixTotal = Object.values(st.exitMix).reduce((a: number, v) => a + (v as number), 0);
      expect(mixTotal).toEqual(st.trades);
    }
  });

  it("per-contract figures are finite, contracts cover trades, perContract matches realized/contracts", async () => {
    const res = await getHSIStrategyPnL();
    for (const st of res.strategies) {
      expect(Number.isFinite(st.contracts)).toBe(true);
      expect(Number.isFinite(st.perContract)).toBe(true);
      expect(st.contracts).toBeGreaterThanOrEqual(st.trades); // qty >= 1 per window
      expect(st.perContract).toBeCloseTo(st.contracts > 0 ? st.realized / st.contracts : 0, 10);
    }
  });
});

describe("summarize HSI PnL windows", () => {
  const dstr = (agoDays: number) => new Date(Date.now() - agoDays * 86_400_000).toISOString().slice(0, 10);
  const close = (agoDays: number, pnl: number, order: string) => ({
    kind: "monitor",
    status: "CLOSED",
    code: "HK.HSI260129C26000000",
    order_id: order,
    realized_pnl_hkd: pnl,
    ts: `${dstr(agoDays)}T07:00:00.000Z`,
    qty: 1,
  });

  it("windows 7d vs 30d and excludes older closes", () => {
    const s = summarize([
      { date: dstr(2), trades: [close(2, 100, "o1")] },
      { date: dstr(20), trades: [close(20, -30, "o2")] },
      { date: dstr(60), trades: [close(60, 1000, "o3")] },
    ], null);
    expect(s.netPnl7d).toBe(100);
    expect(s.netPnl30d).toBe(70);
  });

  it("dedupes re-confirmed closes across days", () => {
    const s = summarize([
      { date: dstr(2), trades: [close(2, 100, "o1")] },
      { date: dstr(5), trades: [close(5, 100, "o1")] },
    ], null);
    expect(s.netPnl7d).toBe(100);
    expect(s.netPnl30d).toBe(100);
  });
});

describe("parseExploreBudget", () => {
  it("parses the watcher doc, null on missing/invalid", () => {
    expect(parseExploreBudget({
      max_per_day: 3, min_gap_minutes: 60,
      reason: "drought — step up", updated_at: "2026-10-09T13:48:00+00:00",
    })).toEqual({ maxPerDay: 3, minGapMinutes: 60, reason: "drought — step up", updatedAt: "2026-10-09T13:48:00+00:00" });
    expect(parseExploreBudget(null)).toBeNull();
    expect(parseExploreBudget({})).toBeNull();
    expect(parseExploreBudget({ max_per_day: 0 })).toBeNull();
    expect(parseExploreBudget("junk")).toBeNull();
  });
});

describe("matchHsiOutcomes (paired entry→exit)", () => {
  const open = (code: string, ts: string) => ({
    kind: "trade", status: "SUBMITTED", code, direction: "PUT",
    ask: 170, qty: 1, order_id: "111", strategy_id: "s5_explore", ts,
  });
  const close = (code: string, ts: string, oid: string, bid: number, pnl: number) => ({
    kind: "monitor", status: "CLOSED", action: "CLOSE_TRAIL", code,
    qty: 1, entry_cost: 170, current_bid: bid, realized_pnl_hkd: pnl,
    order_id: oid, confirmed: true, date: ts.slice(0, 10), ts,
  });

  it("pairs an open with its close, carrying both timestamps", () => {
    const out = matchHsiOutcomes(
      [open("HK.C1", "2026-10-20T01:00:00Z"),
       { ...close("HK.C1", "2026-10-21T02:00:00Z", "222", 220, 50),
         entry_cost: 170, strategy_id: "s5_explore" }],
      "2026-10-29",
    );
    expect(out).toHaveLength(1);
    expect(out[0]).toMatchObject({
      code: "HK.C1", entry: 170, exit: 220, qty: 1, pnl: 50,
      strategyId: "s5_explore", entryTs: "2026-10-20T01:00:00Z",
      exitTs: "2026-10-21T02:00:00Z",
    });
  });

  it("dedupes re-confirmed closes by code+order_id, earliest wins", () => {
    const out = matchHsiOutcomes(
      [open("HK.C1", "2026-10-20T01:00:00Z"),
       close("HK.C1", "2026-10-21T02:00:00Z", "222", 220, 50),
       close("HK.C1", "2026-10-24T02:00:00Z", "222", 220, 50)],
      "2026-10-29",
    );
    expect(out).toHaveLength(1);
    expect(out[0].exitTs).toBe("2026-10-21T02:00:00Z");
  });

  it("auto-expires past-expiry opens with no close", () => {
    const out = matchHsiOutcomes(
      [open("HK.HSI260601P10000000", "2026-05-20T01:00:00Z")],
      "2026-10-29",
    );
    expect(out).toHaveLength(1);
    expect(out[0].expired).toBe(true);
    expect(out[0].pnl).toBe(-170);
  });

  it("ignores unconfirmed CLOSING rows and DRY_RUN opens", () => {
    const out = matchHsiOutcomes(
      [{ kind: "trade", status: "DRY_RUN", code: "HK.D1", ask: 100, qty: 1, order_id: "1", ts: "2026-10-20T01:00:00Z" },
       { kind: "monitor", status: "CLOSING", code: "HK.D2", current_bid: 200, order_id: "2", ts: "2026-10-20T01:00:00Z" }],
      "2026-10-29",
    );
    expect(out).toHaveLength(0);
  });
});
