import { beforeEach, describe, expect, it, vi } from "vitest";

const { getDbMock } = vi.hoisted(() => ({ getDbMock: vi.fn() }));

vi.mock("@/lib/mongo", () => ({
  getDb: getDbMock,
}));

// Minimal cursor fake supporting the two chains used by lib/hsi-social.ts:
// find().limit(1).next() and find().sort().toArray().
function memoryDb(rows: Record<string, any[]> = {}) {
  const cursor = (name: string, _filter: unknown) => {
    let data = [...(rows[name] ?? [])];
    return {
      limit(_n: number) { return this; },
      sort(spec: Record<string, 1 | -1>) {
        const [key, dir] = Object.entries(spec)[0];
        data = [...data].sort((a, b) => (a[key] < b[key] ? -dir : a[key] > b[key] ? dir : 0));
        return this;
      },
      next: async () => data[0] ?? null,
      toArray: async () => data,
    };
  };
  return { collection: (name: string) => ({ find: (filter: unknown) => cursor(name, filter) }) };
}

beforeEach(() => {
  vi.resetModules();
});

describe("getHsiSocialSummary", () => {
  it("returns null when no snapshot exists", async () => {
    getDbMock.mockResolvedValue(memoryDb());
    const { getHsiSocialSummary } = await import("@/lib/hsi-social");
    expect(await getHsiSocialSummary()).toBeNull();
  });

  it("maps snapshot fields with tickers and meta", async () => {
    getDbMock.mockResolvedValue(memoryDb({
      hsi_social_snapshot: [{
        asOf: "2026-09-22T08:00:00Z",
        tickers: [{ symbol: "HSI", polarity: 0.3, spike: true }],
        meta: { universe: 50, sources: ["guba"], errors: [] },
      }],
    }));
    const { getHsiSocialSummary } = await import("@/lib/hsi-social");
    expect(await getHsiSocialSummary()).toMatchObject({
      asOf: "2026-09-22T08:00:00Z",
      tickers: [{ symbol: "HSI", polarity: 0.3, spike: true }],
      meta: { universe: 50 },
    });
  });

  it("defaults non-array tickers and missing meta", async () => {
    getDbMock.mockResolvedValue(memoryDb({
      hsi_social_snapshot: [{ asOf: null, tickers: "oops" }],
    }));
    const { getHsiSocialSummary } = await import("@/lib/hsi-social");
    expect(await getHsiSocialSummary()).toMatchObject({
      asOf: null,
      tickers: [],
      meta: { universe: 0, sources: [], errors: [] },
    });
  });
});

describe("getHsiSocialHistory", () => {
  it("maps rows with per-field defaults and date-ascending sort", async () => {
    getDbMock.mockResolvedValue(memoryDb({
      hsi_social_daily: [
        { date: "2026-09-22", msgs: 40, polarity: -0.2, svc: 1.1, spike: true },
        { date: "2026-09-21", msgs: 12 },
      ],
    }));
    const { getHsiSocialHistory } = await import("@/lib/hsi-social");
    expect(await getHsiSocialHistory("HSI", 365)).toEqual([
      { date: "2026-09-21", msgs: 12, polarity: null, svc: null, spike: false },
      { date: "2026-09-22", msgs: 40, polarity: -0.2, svc: 1.1, spike: true },
    ]);
  });

  it("returns [] when the query throws", async () => {
    // Contract matches lib/social.ts: getDb() itself propagates, only the
    // cursor chain fails soft.
    getDbMock.mockResolvedValue({
      collection: () => ({
        find: () => ({ sort: () => ({ toArray: async () => { throw new Error("query down"); } }) }),
      }),
    });
    const { getHsiSocialHistory } = await import("@/lib/hsi-social");
    expect(await getHsiSocialHistory("HSI")).toEqual([]);
  });
});
