import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { getDbMock } = vi.hoisted(() => ({ getDbMock: vi.fn() }));

vi.mock("@/lib/mongo", () => ({
  getDb: getDbMock,
}));

const digest = "a".repeat(64);
let savedIngestKey: string | undefined;

function payload(runId = "regulatory-shadow-run-1"): any {
  return {
    schema_version: "regulatory-shadow/v1",
    run_id: runId,
    collected_at: "2026-09-05T20:00:00Z",
    lookback_days: 14,
    universe: ["ABC"],
    source_status: {
      cftc: { status: "ok", requested: 2, received: 2, errors: [] },
      sec: { status: "ok", requested: 1, received: 0, errors: [] },
    },
    cot_observations: [
      {
        market: "gold",
        market_label: "COMEX Gold",
        contract_code: "088691",
        report_date: "2026-09-01",
        available_at: "2026-09-05T20:00:00Z",
        availability_basis: "collector_first_seen",
        release_at_estimate: "2026-09-04T19:30:00Z",
        release_at_estimate_is_estimated: true,
        first_seen_at: "2026-09-05T20:00:00Z",
        source_url: "https://publicreporting.cftc.gov/resource/72hh-3qpy.json",
        raw_sha256: digest,
        open_interest: 1,
        managed_money_long: 1,
        managed_money_short: 0,
        managed_money_spread: 0,
        managed_money_net: 1,
        managed_money_net_pct_oi: 1,
        change_managed_money_long: 0,
        change_managed_money_short: 0,
      },
      {
        market: "wti",
        market_label: "NYMEX WTI Physical",
        contract_code: "067651",
        report_date: "2026-09-01",
        available_at: "2026-09-05T20:00:00Z",
        availability_basis: "collector_first_seen",
        release_at_estimate: "2026-09-04T19:30:00Z",
        release_at_estimate_is_estimated: true,
        first_seen_at: "2026-09-05T20:00:00Z",
        source_url: "https://publicreporting.cftc.gov/resource/72hh-3qpy.json",
        raw_sha256: digest,
        open_interest: 1,
        managed_money_long: 1,
        managed_money_short: 0,
        managed_money_spread: 0,
        managed_money_net: 1,
        managed_money_net_pct_oi: 1,
        change_managed_money_long: 0,
        change_managed_money_short: 0,
      },
    ],
    schedule_13d_filings: [],
    errors: [],
  };
}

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
    new Request("http://dashboard.test/api/ingest/regulatory-shadow", {
      method: "POST",
      headers: { "content-type": "application/json", "x-api-key": key },
      body: JSON.stringify(body),
    }),
    { params: { type: "regulatory-shadow" } },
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

describe("POST /api/ingest/regulatory-shadow", () => {
  it("writes an immutable run and canonical COT rows, then accepts an exact replay", async () => {
    const memory = memoryDb();
    getDbMock.mockResolvedValue(memory.db);

    const first = await post(payload());
    expect(first.status).toBe(200);
    expect(await first.json()).toMatchObject({
      ok: true,
      run: "inserted",
      observations: 2,
      inserted_observations: 2,
    });
    expect(memory.docs.get("regulatory_shadow_runs")?.size).toBe(1);
    expect(memory.docs.get("regulatory_shadow_observations")?.size).toBe(2);
    expect(memory.docs.get("regulatory_shadow_status")?.get("latest")).toMatchObject({
      run_id: "regulatory-shadow-run-1",
      cot_count: 2,
      schedule_13d_count: 0,
    });

    const replay = await post(payload());
    expect(replay.status).toBe(200);
    expect(await replay.json()).toMatchObject({
      ok: true,
      run: "replayed",
      inserted_observations: 0,
    });
    expect(memory.docs.get("regulatory_shadow_runs")?.size).toBe(1);
    expect(memory.docs.get("regulatory_shadow_observations")?.size).toBe(2);
  });

  it("rejects a changed canonical observation before writing a second run", async () => {
    const memory = memoryDb();
    getDbMock.mockResolvedValue(memory.db);
    await post(payload());

    const conflicting = payload("regulatory-shadow-run-2");
    conflicting.cot_observations[0].raw_sha256 = "b".repeat(64);
    const response = await post(conflicting);
    expect(response.status).toBe(409);
    expect(await response.json()).toMatchObject({
      error: "conflicting regulatory-shadow observation",
      id: "cot:gold:2026-09-01",
    });
    expect(memory.docs.get("regulatory_shadow_runs")?.size).toBe(1);
  });

  it("allows a later collection run to replay unchanged canonical observations", async () => {
    const memory = memoryDb();
    getDbMock.mockResolvedValue(memory.db);
    await post(payload());

    const laterRun = payload("regulatory-shadow-run-2");
    laterRun.collected_at = "2026-09-06T20:00:00Z";
    const response = await post(laterRun);
    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({
      ok: true,
      run: "inserted",
      observations: 2,
      inserted_observations: 0,
    });
    expect(memory.docs.get("regulatory_shadow_runs")?.size).toBe(2);
    expect(memory.docs.get("regulatory_shadow_observations")?.size).toBe(2);
  });

  it("rejects unauthenticated and malformed writes", async () => {
    const memory = memoryDb();
    getDbMock.mockResolvedValue(memory.db);

    const unauthenticated = await post(payload(), "wrong-key");
    expect(unauthenticated.status).toBe(401);

    const malformed = payload();
    malformed.cot_observations[0].available_at = "not-a-timestamp";
    const invalid = await post(malformed);
    expect(invalid.status).toBe(400);
    expect(memory.docs.get("regulatory_shadow_runs")?.size ?? 0).toBe(0);
  });
});
