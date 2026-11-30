import { describe, expect, it, vi } from "vitest";

// react.cache is unavailable in vitest's node environment — stub it as a pass-through.
vi.mock("react", () => ({ cache: (fn: Function) => fn }));

import { applyCooldownFilter, buildDigestText, canonicalSystem, digestFingerprint, etParts, groupBySystem, keyFingerprint } from "@/lib/alerts";
import type { ActionItem } from "@/lib/actions";

const item = (id: string, severity: ActionItem["severity"], system: string, title: string): ActionItem => ({
  id,
  severity,
  system,
  category: "health",
  title,
  detail: "long detail that must NOT appear in the telegram digest",
  href: "/",
});

describe("daily telegram digest", () => {
  it("groups by system with critical first", () => {
    const items = [
      item("a", "warning", "MT4", "w"),
      item("b", "critical", "HSI", "c"),
      item("c", "critical", "MT4", "c2"),
    ];
    const grouped = groupBySystem(items);
    expect([...grouped.keys()].sort()).toEqual(["HSI", "MT4"]);
    expect(grouped.get("MT4")!.map((i) => i.id)).toEqual(["c", "a"]);
  });

  it("fingerprints one digest per system per ET date", () => {
    expect(digestFingerprint("MT4", "2026-09-30")).toBe("digest:MT4:2026-09-30");
    // 02:00 UTC = 22:00 ET previous day
    expect(etParts(new Date("2026-09-30T02:00:00Z"))).toEqual({ date: "2026-09-29", hour: 22 });
    // 23:00 UTC = 19:00 ET same day (past the default 18:00 digest hour)
    expect(etParts(new Date("2026-09-30T23:00:00Z"))).toEqual({ date: "2026-09-30", hour: 19 });
  });

  it("builds summary-only text without item detail", () => {
    const text = buildDigestText("MT4", "2026-09-30", [
      item("a", "critical", "MT4", "No EA agents reporting"),
      item("b", "warning", "MT4", "3 signals expired"),
    ]);
    expect(text).toContain("MT4 — daily summary");
    expect(text).toContain("🔴 1 critical · 🟡 1 warning");
    expect(text).toContain("No EA agents reporting");
    expect(text).not.toContain("long detail");
  });

  it("canonicalizes detector vs display labels into one group", () => {
    expect(canonicalSystem("MT4 Signals")).toBe("MT4");
    expect(canonicalSystem("HSI Options")).toBe("HSI");
    expect(canonicalSystem("Social Sentiment")).toBe("Social");
    const grouped = groupBySystem([
      item("a", "warning", "MT4", "w"),
      item("b", "warning", "MT4 Signals", "w2"),
    ]);
    expect([...grouped.keys()]).toEqual(["MT4"]);
  });

  it("builds date-scoped per-item key fingerprints", () => {
    expect(keyFingerprint("mt4-no-agents-reporting", "2026-09-30")).toBe(
      "key:mt4-no-agents-reporting:2026-09-30",
    );
  });

  it("drops cooldown-fired ids, keeps the rest", () => {
    const items = [
      item("a", "critical", "MT4", "c"),
      item("b", "warning", "MT4", "w"),
    ];
    expect(applyCooldownFilter(items, new Set())).toHaveLength(2);
    const kept = applyCooldownFilter(items, new Set(["a"]));
    expect(kept.map((i) => i.id)).toEqual(["b"]);
  });
});
