import { describe, expect, it, vi } from "vitest";

const { getDbMock } = vi.hoisted(() => ({ getDbMock: vi.fn() }));

vi.mock("@/lib/mongo", () => ({
  isMongoConfigured: () => true,
  getDb: getDbMock,
}));

// find() → sort() → toArray(), honoring the find filter for status queries.
function collDb(docs: Record<string, any[]>) {
  const chain = (rows: any[]) => {
    const c: any = { sort: () => c, limit: () => c, toArray: async () => rows };
    return c;
  };
  return {
    collection: (name: string) => ({
      find: (filter: any = {}) => {
        let rows = docs[name] ?? [];
        if (filter?.status && typeof filter.status === "string")
          rows = rows.filter((r) => r.status === filter.status);
        if (filter?.status?.$ne) rows = rows.filter((r) => r.status !== filter.status.$ne);
        return chain(rows);
      },
      countDocuments: async () => 0,
    }),
  };
}

import { getBriefs, getDecisions } from "@/lib/ai-team";

describe("ai-team fail-soft readers", () => {
  it("getDecisions normalizes legacy '-' sentinels and missing arrays", async () => {
    getDbMock.mockResolvedValue(
      collDb({
        ai_decisions: [
          { _id: "mt4|2026-10-08", system: "mt4", date: "2026-10-08", variant: "-", rules_hash: "-" },
        ],
      }),
    );
    const rows = await getDecisions(14);
    expect(rows).toHaveLength(1);
    expect(rows[0].variant).toBeNull();
    expect(rows[0].rules_hash).toBeNull();
    expect(rows[0].decisions).toEqual([]);
    expect(rows[0].rules_checked).toEqual([]);
    expect(rows[0].errors).toEqual([]);
  });

  it("getBriefs degrades missing arrays to empty and empty phase to null", async () => {
    getDbMock.mockResolvedValue(
      collDb({
        ai_briefs: [{ _id: "mt4|main|2026-10-08", system: "mt4", phase: "", date: "2026-10-08" }],
      }),
    );
    const rows = await getBriefs(14);
    expect(rows).toHaveLength(1);
    expect(rows[0].phase).toBeNull();
    expect(rows[0].summary).toEqual([]);
    expect(rows[0].metrics).toEqual({});
    expect(rows[0].health_checks).toEqual([]);
  });
});
