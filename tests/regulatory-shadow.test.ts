import { describe, expect, it } from "vitest";

import {
  REGULATORY_SHADOW_SCHEMA,
  cotNaturalId,
  immutableWriteAction,
  isValidNoSchedule13DFilings,
  mapRegulatoryShadowLatest,
  normalizeRegulatoryShadowPayload,
  regulatoryShadowFreshness,
  schedule13dNaturalId,
} from "@/lib/regulatory-shadow";

const digest = "a".repeat(64);

function payload(): any {
  const gold = {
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
    open_interest: 415196,
    managed_money_long: 149721,
    managed_money_short: 12950,
    managed_money_spread: 27264,
    managed_money_net: 136771,
    managed_money_net_pct_oi: 0.3294,
    change_managed_money_long: -10098,
    change_managed_money_short: -2122,
  };
  return {
    schema_version: REGULATORY_SHADOW_SCHEMA,
    run_id: "regulatory-shadow-20260905T200000Z",
    collected_at: "2026-09-05T20:00:00Z",
    lookback_days: 14,
    universe: ["abc"],
    source_status: {
      cftc: { status: "ok", requested: 2, received: 2, errors: [] },
      sec: { status: "ok", requested: 1, received: 0, errors: [] },
    },
    cot_observations: [
      gold,
      {
        ...gold,
        market: "wti",
        market_label: "NYMEX WTI Physical",
        contract_code: "067651",
      },
    ],
    schedule_13d_filings: [],
    errors: [],
  };
}

describe("regulatory shadow contract", () => {
  it("keeps COT and 13D natural identities stable", () => {
    expect(cotNaturalId({ market: "gold", report_date: "2026-09-01" })).toBe("cot:gold:2026-09-01");
    expect(schedule13dNaturalId({ accession: "0000123456-26-000001" }))
      .toBe("schedule13d:0000123456-26-000001");
  });

  it("accepts a valid no-filing SEC collection result", () => {
    const normalized = normalizeRegulatoryShadowPayload(payload());
    expect(normalized.schedule_13d_filings).toEqual([]);
    expect(normalized.source_status.sec.status).toBe("ok");
  });

  it("preserves point-in-time observation timestamps", () => {
    const normalized = normalizeRegulatoryShadowPayload(payload());
    expect(normalized.cot_observations[0].available_at).toBe("2026-09-05T20:00:00Z");
    expect(normalized.cot_observations[0].first_seen_at).toBe("2026-09-05T20:00:00Z");
    expect(normalized.cot_observations[0].release_at_estimate_is_estimated).toBe(true);
  });

  it("rejects a malformed SEC acceptance timestamp", () => {
    const bad = payload();
    bad.schedule_13d_filings = [{
      ticker: "ABC",
      issuer_name: "ABC Corp",
      issuer_cik: "0000123456",
      accession: "0000123456-26-000001",
      form: "SCHEDULE 13D",
      filing_date: "2026-09-05",
      report_date: null,
      acceptance_at: "not-a-timestamp",
      available_at: "2026-09-05T20:00:00Z",
      availability_basis: "sec_acceptance_datetime",
      first_seen_at: "2026-09-05T20:00:00Z",
      primary_document: "primary.xml",
      source_url: "https://data.sec.gov/submissions/CIK0000123456.json",
      filing_url: "https://www.sec.gov/Archives/edgar/data/123456/000012345626000001/primary.xml",
      raw_sha256: digest,
      extraction_status: "metadata_only",
    }];
    expect(() => normalizeRegulatoryShadowPayload(bad)).toThrow("acceptance_at");
  });
});

describe("regulatory shadow immutable semantics", () => {
  it("distinguishes insert, replay, and conflict", () => {
    const doc = { _id: "cot:gold:2026-09-01", report_date: "2026-09-01", raw_sha256: digest };
    expect(immutableWriteAction(null, doc)).toBe("insert");
    expect(immutableWriteAction({ ...doc, pushedAt: new Date("2026-09-05") }, doc)).toBe("replay");
    expect(immutableWriteAction(doc, { ...doc, raw_sha256: "b".repeat(64) })).toBe("conflict");
  });
});

describe("regulatory shadow dashboard mapping", () => {
  it("maps valid latest status and treats zero 13D rows as valid", () => {
    const doc = {
      _id: "latest",
      run_id: "regulatory-shadow-1",
      collected_at: "2026-09-05T20:00:00Z",
      lookback_days: 14,
      universe: ["ABC"],
      source_status: {
        cftc: { status: "ok", requested: 2, received: 2, errors: [] },
        sec: { status: "ok", requested: 1, received: 0, errors: [] },
      },
      cot_count: 2,
      schedule_13d_count: 0,
      errors: [],
    };
    const mapped = mapRegulatoryShadowLatest(doc);
    expect(mapped?.source_status.sec.received).toBe(0);
    expect(isValidNoSchedule13DFilings(mapped)).toBe(true);
    expect(regulatoryShadowFreshness(mapped, Date.parse("2026-09-06T07:00:00Z"))).toBe("fresh");
    expect(regulatoryShadowFreshness(mapped, Date.parse("2026-09-08T12:00:00Z"))).toBe("stale");
  });
});
