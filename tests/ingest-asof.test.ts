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
          updateOne: vi.fn(async (filter: { _id: string }, update: { $set: any }) => {
            docs.set(filter._id, { ...(docs.get(filter._id) ?? {}), ...update.$set });
          }),
          bulkWrite: vi.fn(async (ops: any[]) => {
            for (const op of ops) {
              const { filter, update } = op.updateOne;
              docs.set(filter._id, { ...(docs.get(filter._id) ?? {}), ...update.$set });
            }
            return { modifiedCount: ops.length };
          }),
        };
      },
    },
  };
}

async function post(type: string, body: unknown, key = "test-ingest-key") {
  const { POST } = await import("@/app/api/ingest/[type]/route");
  return POST(
    new Request(`http://dashboard.test/api/ingest/${type}`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-api-key": key },
      body: JSON.stringify(body),
    }),
    { params: { type } },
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

describe("ingest as_of passthrough", () => {
  it("decision-trace persists the emitted as_of on every trace row", async () => {
    const memory = memoryDb();
    getDbMock.mockResolvedValue(memory.db);

    const response = await post("decision-trace", {
      traces: [
        { id: "tr-1", ts: "2026-09-09T12:00:00Z", as_of: "2026-09-09T12:00:01Z", system: "social", symbol: "WTI", decision: "publish", reason: "gates pass" },
        { id: "tr-2", ts: "2026-09-09T12:05:00Z", system: "social", symbol: "XAUUSD", decision: "block", reason: "hysteresis plateau" },
      ],
    });
    expect(response.status).toBe(200);
    expect(memory.docs.get("decision_traces")?.get("tr-1")).toMatchObject({ as_of: "2026-09-09T12:00:01Z" });
    // Rows without as_of store null explicitly, never a dropped key.
    expect(memory.docs.get("decision_traces")?.get("tr-2")).toMatchObject({ as_of: null });
  });

  it("social-trades state keeps both asOf and the snake_case as_of", async () => {
    const memory = memoryDb();
    getDbMock.mockResolvedValue(memory.db);

    const response = await post("social-trades", {
      asOf: "2026-09-09T13:00:00Z",
      as_of: "2026-09-09T13:00:00Z",
      dryrun: false,
      trades: [],
      readings: {},
    });
    expect(response.status).toBe(200);
    const state = memory.docs.get("social_trades")?.get("state");
    expect(state).toMatchObject({ asOf: "2026-09-09T13:00:00Z", as_of: "2026-09-09T13:00:00Z", dryrun: false });
  });
});
