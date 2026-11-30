import { describe, expect, it } from "vitest";

import { firingEvents, isFiring, parseWatchCalendar } from "@/lib/watch-calendar";

describe("watch-calendar", () => {
  it("parses valid JSON and defaults windowMin to 60", () => {
    const evs = parseWatchCalendar(JSON.stringify([{ label: "FOMC", fireAt: "2026-10-03T14:00:00Z" }]));
    expect(evs).toHaveLength(1);
    expect(evs[0].label).toBe("FOMC");
    expect(evs[0].windowMin).toBe(60);
  });

  it("returns [] on garbage input", () => {
    expect(parseWatchCalendar("not json")).toEqual([]);
    expect(parseWatchCalendar(JSON.stringify({ not: "array" }))).toEqual([]);
    expect(parseWatchCalendar()).toEqual([]);
    expect(parseWatchCalendar(JSON.stringify([{ label: "", fireAt: "bad" }]))).toEqual([]);
  });

  it("fires inside [fireAt, fireAt+window], silent outside", () => {
    const evs = [{ label: "X", fireAt: "2026-10-03T14:00:00Z", windowMin: 30 }];
    expect(isFiring(new Date("2026-10-03T13:59:00Z"), evs)).toBe(false);
    expect(isFiring(new Date("2026-10-03T14:00:00Z"), evs)).toBe(true);
    expect(isFiring(new Date("2026-10-03T14:15:00Z"), evs)).toBe(true);
    expect(isFiring(new Date("2026-10-03T14:31:00Z"), evs)).toBe(false);
    expect(firingEvents(new Date("2026-10-03T14:15:00Z"), evs).map((e) => e.label)).toEqual(["X"]);
  });
});
