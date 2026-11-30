import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { getDbMock } = vi.hoisted(() => ({ getDbMock: vi.fn() }));

vi.mock("@/lib/mongo", () => ({
  getDb: getDbMock,
}));

let savedIngestKey: string | undefined;

function memoryDb() {
  const collections = new Map<string, Map<string, any>>();
  const documents = (name: string) => {
    if (!collections.has(name)) collections.set(name, new Map());
    return collections.get(name)!;
  };
  return {
    docs: collections,
    db: {
      collection(name: string) {
        const docs = documents(name);
        return {
          findOne: vi.fn(async (filter: { _id: string }) => docs.get(filter._id) ?? null),
          insertOne: vi.fn(async (document: any) => {
            if (docs.has(document._id)) throw new Error("duplicate _id");
            docs.set(document._id, document);
          }),
          updateOne: vi.fn(async (filter: { _id: string }, update: { $set: any }) => {
            docs.set(filter._id, { ...(docs.get(filter._id) ?? {}), ...update.$set });
          }),
        };
      },
    },
  };
}

async function post(body: unknown, key = "test-ingest-key") {
  const { POST } = await import("@/app/api/ingest/[type]/route");
  return POST(
    new Request("http://dashboard.test/api/ingest/stocks", {
      method: "POST",
      headers: { "content-type": "application/json", "x-api-key": key },
      body: JSON.stringify(body),
    }),
    { params: { type: "stocks" } },
  );
}

beforeEach(() => {
  savedIngestKey = process.env.INGEST_API_KEY;
  process.env.INGEST_API_KEY = "test-ingest-key";
  vi.resetModules();
});

afterEach(() => {
  if (savedIngestKey == null) delete process.env.INGEST_API_KEY;
  else process.env.INGEST_API_KEY = savedIngestKey;
  vi.restoreAllMocks();
});

describe("POST /api/ingest/stocks", () => {
  it("persists marketQuotes so /api/market benchmark quotes survive", async () => {
    const memory = memoryDb();
    getDbMock.mockResolvedValue(memory.db);

    const response = await post({
      asOf: "2026-09-09",
      summary: { totalTickers: 17398, activeTickers: 4211 },
      topStocks: [{ symbol: "ABC", score: 90, sector: "Tech", passed: 5, failed: 0, updated: "2026-09-09" }],
      quotes: { ABC: { close: 12.5, date: "2026-09-09" } },
      marketQuotes: {
        SPY: { series: [649.1, 651.2], close: 651.2, previousClose: 649.1, asOf: "2026-09-08" },
        QQQ: { series: [570.0, 573.4], close: 573.4, previousClose: 570.0, asOf: "2026-09-08" },
      },
    });
    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({ ok: true, asOf: "2026-09-09", topStocks: 1, marketQuotes: 2 });

    const snap = memory.docs.get("stocks_snapshots")?.get("2026-09-09");
    expect(snap).toBeDefined();
    // Regression: the route used to drop marketQuotes, leaving the k8s
    // overview equities group stuck on "no sqlite" (SPY/QQQ null for weeks).
    expect(snap.marketQuotes).toMatchObject({
      SPY: { close: 651.2, previousClose: 649.1 },
      QQQ: { close: 573.4 },
    });
    expect(snap.quotes).toMatchObject({ ABC: { close: 12.5 } });
  });

  it("stores an empty marketQuotes object when the push omits it", async () => {
    const memory = memoryDb();
    getDbMock.mockResolvedValue(memory.db);

    const response = await post({
      asOf: "2026-09-08",
      summary: { totalTickers: 1 },
      topStocks: [],
      quotes: {},
    });
    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({ ok: true, marketQuotes: 0 });
    expect(memory.docs.get("stocks_snapshots")?.get("2026-09-08")?.marketQuotes).toEqual({});
  });
});
