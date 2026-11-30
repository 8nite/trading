import { beforeEach, describe, expect, it, vi } from "vitest";

const { getDbMock, getUpstreamDbMock } = vi.hoisted(() => ({
  getDbMock: vi.fn(),
  getUpstreamDbMock: vi.fn(),
}));

vi.mock("@/lib/mongo", () => ({
  isMongoConfigured: () => true,
  getDb: getDbMock,
  getUpstreamDb: getUpstreamDbMock,
}));

// Collection fake: find() → sort() → limit() → next()/toArray().
function collDb(docs: Record<string, any[]> = {}) {
  const chain = (rows: any[]) => {
    const c: any = {
      sort: () => c,
      limit: () => c,
      next: async () => rows[0] ?? null,
      toArray: async () => rows,
    };
    return c;
  };
  return { collection: (name: string) => ({ find: () => chain(docs[name] ?? []) }) };
}

const calDoc = {
  method: "platt",
  calibrated: true,
  generated_at: "2026-09-20T13:00:00Z",
  a: -1,
  b: 0.2,
  thresholds: { buy: 0.6, sell: 0.4 },
  weights: { fund: 0.5, news: 0.2, tech: 0.3 },
  curve: [],
};

const journalDoc = (over: Record<string, unknown> = {}) => ({
  _id: "j1",
  ticker: "NVDA",
  action: "BUY",
  status: "pending",
  as_of: "2026-09-20",
  ...over,
});

beforeEach(() => {
  vi.resetModules();
});

describe("getFmCalibrationReport (multi-db)", () => {
  it("prefers the upstream doc and maps it", async () => {
    getUpstreamDbMock.mockResolvedValue(collDb({ fm_calibration_report: [calDoc] }));
    getDbMock.mockResolvedValue(collDb({}));
    const { getFmCalibrationReport } = await import("@/lib/fm-oversight");
    expect(await getFmCalibrationReport()).toMatchObject({ mode: "platt", status: "calibrated" });
    expect(getUpstreamDbMock).toHaveBeenCalledWith("algo_trading");
  });

  it("falls through to the dev-seed db when upstream is empty", async () => {
    getUpstreamDbMock.mockResolvedValue(collDb({}));
    getDbMock.mockResolvedValue(collDb({ fm_calibration_report: [calDoc] }));
    const { getFmCalibrationReport } = await import("@/lib/fm-oversight");
    expect(await getFmCalibrationReport()).toMatchObject({ status: "calibrated" });
  });

  it("returns null when both dbs are empty or throw", async () => {
    getUpstreamDbMock.mockResolvedValue(collDb({}));
    getDbMock.mockResolvedValue(collDb({}));
    const { getFmCalibrationReport } = await import("@/lib/fm-oversight");
    expect(await getFmCalibrationReport()).toBeNull();
    getUpstreamDbMock.mockRejectedValue(new Error("down"));
    expect(await getFmCalibrationReport()).toBeNull();
  });
});

describe("getFmDecisionJournalCards (merge + dedupe + limit)", () => {
  it("merges both dbs, dedupes by ticker:asOf:status:action, sorts newest first", async () => {
    getUpstreamDbMock.mockResolvedValue(collDb({
      fm_decisions: [journalDoc(), journalDoc({ as_of: "2026-09-19" })],
    }));
    getDbMock.mockResolvedValue(collDb({
      // Exact duplicate of the upstream pending card → deduped
      fm_decisions: [journalDoc(), journalDoc({ status: "resolved", realized_return: 0.03 })],
    }));
    const { getFmDecisionJournalCards } = await import("@/lib/fm-oversight");
    const cards = await getFmDecisionJournalCards();
    expect(cards.map((c) => `${c.asOf}:${c.status}`)).toEqual([
      "2026-09-20:pending",
      "2026-09-20:resolved",
      "2026-09-19:pending",
    ]);
  });

  it("honors the limit and degrades to [] on error", async () => {
    getUpstreamDbMock.mockResolvedValue(collDb({
      fm_decisions: [journalDoc({ as_of: "2026-09-20" }), journalDoc({ as_of: "2026-09-19" })],
    }));
    getDbMock.mockResolvedValue(collDb({ fm_decisions: [] }));
    const { getFmDecisionJournalCards } = await import("@/lib/fm-oversight");
    expect(await getFmDecisionJournalCards(1)).toHaveLength(1);
    getUpstreamDbMock.mockRejectedValue(new Error("down"));
    expect(await getFmDecisionJournalCards()).toEqual([]);
  });
});
