// Regulatory positioning data collected outside the Fund Manager engine.
// SHADOW ONLY: this module never influences scoring, debate, or orders.

import { getDb } from "./mongo";

export const REGULATORY_SHADOW_SCHEMA = "regulatory-shadow/v1";
const SOURCE_STATUSES = ["ok", "partial", "error", "skipped"] as const;
const MAX_TICKERS = 200;
const MAX_COT_RECORDS = 10;
const MAX_13D_FILINGS = 500;
const MAX_ERRORS = 100;

export type RegulatorySourceStatus = (typeof SOURCE_STATUSES)[number];

export type RegulatorySourceReport = {
  status: RegulatorySourceStatus;
  requested: number;
  received: number;
  errors: string[];
};

export type CotObservation = {
  schema_version: typeof REGULATORY_SHADOW_SCHEMA;
  kind: "cot";
  market: "gold" | "wti";
  market_label: string;
  contract_code: string;
  report_date: string;
  available_at: string;
  availability_basis: "collector_first_seen";
  release_at_estimate: string;
  release_at_estimate_is_estimated: true;
  first_seen_at: string;
  source_url: string;
  raw_sha256: string;
  open_interest: number | null;
  managed_money_long: number | null;
  managed_money_short: number | null;
  managed_money_spread: number | null;
  managed_money_net: number | null;
  managed_money_net_pct_oi: number | null;
  change_managed_money_long: number | null;
  change_managed_money_short: number | null;
};

export type Schedule13DFiling = {
  schema_version: typeof REGULATORY_SHADOW_SCHEMA;
  kind: "schedule13d";
  ticker: string;
  issuer_name: string;
  issuer_cik: string;
  accession: string;
  form: "SCHEDULE 13D" | "SCHEDULE 13D/A" | "SC 13D" | "SC 13D/A";
  filing_date: string;
  report_date: string | null;
  acceptance_at: string;
  available_at: string;
  availability_basis: "sec_acceptance_datetime";
  first_seen_at: string;
  primary_document: string | null;
  source_url: string;
  filing_url: string;
  raw_sha256: string;
  extraction_status: "metadata_only";
};

export type RegulatoryShadowPayload = {
  schema_version: typeof REGULATORY_SHADOW_SCHEMA;
  run_id: string;
  collected_at: string;
  lookback_days: number;
  universe: string[];
  source_status: {
    cftc: RegulatorySourceReport;
    sec: RegulatorySourceReport;
  };
  cot_observations: CotObservation[];
  schedule_13d_filings: Schedule13DFiling[];
  errors: string[];
};

export type RegulatoryShadowRun = RegulatoryShadowPayload & {
  _id: string;
  pushedAt?: Date;
};

export type RegulatoryShadowLatest = {
  _id: "latest";
  schema_version: typeof REGULATORY_SHADOW_SCHEMA;
  run_id: string;
  collected_at: string;
  lookback_days: number;
  universe: string[];
  source_status: RegulatoryShadowPayload["source_status"];
  cot_count: number;
  schedule_13d_count: number;
  errors: string[];
  pushedAt?: Date;
};

export type RegulatoryShadowView = {
  latest: RegulatoryShadowLatest | null;
  cot: CotObservation[];
  schedule13d: Schedule13DFiling[];
  runs: RegulatoryShadowRun[];
};

type UnknownRecord = Record<string, unknown>;

function isRecord(value: unknown): value is UnknownRecord {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function invalid(message: string): never {
  throw new Error(`invalid regulatory-shadow payload: ${message}`);
}

function stringField(value: unknown, name: string, max = 500): string {
  if (typeof value !== "string") invalid(`${name} must be a string`);
  const out = value.trim();
  if (!out || out.length > max) invalid(`${name} must be 1-${max} characters`);
  return out;
}

function optionalString(value: unknown, name: string, max = 500): string | null {
  if (value == null || value === "") return null;
  return stringField(value, name, max);
}

function integerField(value: unknown, name: string, min = 0, max = Number.MAX_SAFE_INTEGER): number {
  if (!Number.isInteger(value) || Number(value) < min || Number(value) > max) {
    invalid(`${name} must be an integer between ${min} and ${max}`);
  }
  return Number(value);
}

function numberOrNull(value: unknown, name: string): number | null {
  if (value == null) return null;
  if (typeof value !== "number" || !Number.isFinite(value)) invalid(`${name} must be a finite number or null`);
  return value;
}

function isoTimestamp(value: unknown, name: string): string {
  const out = stringField(value, name, 64);
  if (!out.includes("T") || !Number.isFinite(Date.parse(out))) invalid(`${name} must be an ISO timestamp`);
  return out;
}

function isoDate(value: unknown, name: string): string {
  const out = stringField(value, name, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(out) || !Number.isFinite(Date.parse(`${out}T00:00:00Z`))) {
    invalid(`${name} must be YYYY-MM-DD`);
  }
  return out;
}

function httpsUrl(value: unknown, name: string, hostname: string): string {
  const out = stringField(value, name, 2_000);
  try {
    const parsed = new URL(out);
    if (parsed.protocol !== "https:" || parsed.hostname !== hostname) {
      invalid(`${name} must be an https URL at ${hostname}`);
    }
  } catch {
    invalid(`${name} must be a valid URL`);
  }
  return out;
}

function sha256(value: unknown, name: string): string {
  const out = stringField(value, name, 64);
  if (!/^[a-f0-9]{64}$/i.test(out)) invalid(`${name} must be a SHA-256 hex digest`);
  return out.toLowerCase();
}

function stringList(value: unknown, name: string, maxItems: number, maxLength = 240): string[] {
  if (!Array.isArray(value) || value.length > maxItems) invalid(`${name} must contain at most ${maxItems} strings`);
  return value.map((item, index) => stringField(item, `${name}[${index}]`, maxLength));
}

function sourceReport(value: unknown, name: string): RegulatorySourceReport {
  if (!isRecord(value)) invalid(`${name} must be an object`);
  const status = stringField(value.status, `${name}.status`, 16) as RegulatorySourceStatus;
  if (!SOURCE_STATUSES.includes(status)) invalid(`${name}.status is not recognized`);
  return {
    status,
    requested: integerField(value.requested, `${name}.requested`, 0, 500),
    received: integerField(value.received, `${name}.received`, 0, 1_000),
    errors: stringList(value.errors ?? [], `${name}.errors`, 50),
  };
}

function cotObservation(value: unknown): CotObservation {
  if (!isRecord(value)) invalid("cot observation must be an object");
  const market = stringField(value.market, "cot.market", 16);
  if (market !== "gold" && market !== "wti") invalid("cot.market must be gold or wti");
  const contract = stringField(value.contract_code, "cot.contract_code", 12);
  const expectedContract = market === "gold" ? "088691" : "067651";
  if (contract !== expectedContract) invalid(`cot.contract_code does not match ${market}`);
  if (value.availability_basis !== "collector_first_seen") invalid("cot.availability_basis must be collector_first_seen");
  if (value.release_at_estimate_is_estimated !== true) {
    invalid("cot.release_at_estimate_is_estimated must be true");
  }
  const availableAt = isoTimestamp(value.available_at, "cot.available_at");
  const firstSeenAt = isoTimestamp(value.first_seen_at, "cot.first_seen_at");
  if (availableAt !== firstSeenAt) invalid("cot.available_at must equal cot.first_seen_at");
  return {
    schema_version: REGULATORY_SHADOW_SCHEMA,
    kind: "cot",
    market,
    market_label: stringField(value.market_label, "cot.market_label", 120),
    contract_code: contract,
    report_date: isoDate(value.report_date, "cot.report_date"),
    available_at: availableAt,
    availability_basis: "collector_first_seen",
    release_at_estimate: isoTimestamp(value.release_at_estimate, "cot.release_at_estimate"),
    release_at_estimate_is_estimated: true,
    first_seen_at: firstSeenAt,
    source_url: httpsUrl(value.source_url, "cot.source_url", "publicreporting.cftc.gov"),
    raw_sha256: sha256(value.raw_sha256, "cot.raw_sha256"),
    open_interest: numberOrNull(value.open_interest, "cot.open_interest"),
    managed_money_long: numberOrNull(value.managed_money_long, "cot.managed_money_long"),
    managed_money_short: numberOrNull(value.managed_money_short, "cot.managed_money_short"),
    managed_money_spread: numberOrNull(value.managed_money_spread, "cot.managed_money_spread"),
    managed_money_net: numberOrNull(value.managed_money_net, "cot.managed_money_net"),
    managed_money_net_pct_oi: numberOrNull(value.managed_money_net_pct_oi, "cot.managed_money_net_pct_oi"),
    change_managed_money_long: numberOrNull(value.change_managed_money_long, "cot.change_managed_money_long"),
    change_managed_money_short: numberOrNull(value.change_managed_money_short, "cot.change_managed_money_short"),
  };
}

function schedule13dFiling(value: unknown): Schedule13DFiling {
  if (!isRecord(value)) invalid("Schedule 13D filing must be an object");
  const ticker = stringField(value.ticker, "schedule13d.ticker", 16).toUpperCase();
  if (!/^[A-Z][A-Z0-9.\-]{0,14}$/.test(ticker)) invalid("schedule13d.ticker is malformed");
  const form = stringField(value.form, "schedule13d.form", 20) as Schedule13DFiling["form"];
  if (!["SCHEDULE 13D", "SCHEDULE 13D/A", "SC 13D", "SC 13D/A"].includes(form)) {
    invalid("schedule13d.form is not a Schedule 13D form");
  }
  const cik = stringField(value.issuer_cik, "schedule13d.issuer_cik", 10);
  if (!/^\d{10}$/.test(cik)) invalid("schedule13d.issuer_cik must be a zero-padded CIK");
  const accession = stringField(value.accession, "schedule13d.accession", 20);
  if (!/^\d{10}-\d{2}-\d{6}$/.test(accession)) invalid("schedule13d.accession is malformed");
  if (value.availability_basis !== "sec_acceptance_datetime") {
    invalid("schedule13d.availability_basis must be sec_acceptance_datetime");
  }
  if (value.extraction_status !== "metadata_only") {
    invalid("schedule13d.extraction_status must be metadata_only");
  }
  const acceptanceAt = isoTimestamp(value.acceptance_at, "schedule13d.acceptance_at");
  const availableAt = isoTimestamp(value.available_at, "schedule13d.available_at");
  const firstSeenAt = isoTimestamp(value.first_seen_at, "schedule13d.first_seen_at");
  if (availableAt !== acceptanceAt) invalid("schedule13d.available_at must equal schedule13d.acceptance_at");
  if (Date.parse(firstSeenAt) < Date.parse(acceptanceAt)) {
    invalid("schedule13d.first_seen_at must not precede schedule13d.acceptance_at");
  }
  return {
    schema_version: REGULATORY_SHADOW_SCHEMA,
    kind: "schedule13d",
    ticker,
    issuer_name: stringField(value.issuer_name, "schedule13d.issuer_name", 240),
    issuer_cik: cik,
    accession,
    form,
    filing_date: isoDate(value.filing_date, "schedule13d.filing_date"),
    report_date: value.report_date == null || value.report_date === ""
      ? null
      : isoDate(value.report_date, "schedule13d.report_date"),
    acceptance_at: acceptanceAt,
    available_at: availableAt,
    availability_basis: "sec_acceptance_datetime",
    first_seen_at: firstSeenAt,
    primary_document: optionalString(value.primary_document, "schedule13d.primary_document", 300),
    source_url: httpsUrl(value.source_url, "schedule13d.source_url", "data.sec.gov"),
    filing_url: httpsUrl(value.filing_url, "schedule13d.filing_url", "www.sec.gov"),
    raw_sha256: sha256(value.raw_sha256, "schedule13d.raw_sha256"),
    extraction_status: "metadata_only",
  };
}

export function normalizeRegulatoryShadowPayload(value: unknown): RegulatoryShadowPayload {
  if (!isRecord(value)) invalid("body must be an object");
  if (value.schema_version !== REGULATORY_SHADOW_SCHEMA) {
    invalid(`schema_version must be ${REGULATORY_SHADOW_SCHEMA}`);
  }
  const runId = stringField(value.run_id, "run_id", 120);
  if (!/^[A-Za-z0-9._:-]+$/.test(runId)) invalid("run_id contains unsupported characters");
  const universe = stringList(value.universe ?? [], "universe", MAX_TICKERS, 16)
    .map((ticker) => ticker.toUpperCase());
  if (new Set(universe).size !== universe.length) invalid("universe must not contain duplicate tickers");
  if (!isRecord(value.source_status)) invalid("source_status must be an object");
  const cot = Array.isArray(value.cot_observations) ? value.cot_observations : invalid("cot_observations must be an array");
  const filings = Array.isArray(value.schedule_13d_filings)
    ? value.schedule_13d_filings
    : invalid("schedule_13d_filings must be an array");
  if (cot.length > MAX_COT_RECORDS) invalid(`cot_observations must contain at most ${MAX_COT_RECORDS} records`);
  if (filings.length > MAX_13D_FILINGS) invalid(`schedule_13d_filings must contain at most ${MAX_13D_FILINGS} records`);
  const sourceStatus = {
    cftc: sourceReport(value.source_status.cftc, "source_status.cftc"),
    sec: sourceReport(value.source_status.sec, "source_status.sec"),
  };
  const cotObservations = cot.map(cotObservation);
  const schedule13dFilings = filings.map(schedule13dFiling);
  if (sourceStatus.cftc.received !== cotObservations.length) {
    invalid("source_status.cftc.received must equal cot_observations length");
  }
  if (sourceStatus.sec.received !== schedule13dFilings.length) {
    invalid("source_status.sec.received must equal schedule_13d_filings length");
  }
  const observationIds = [
    ...cotObservations.map(cotNaturalId),
    ...schedule13dFilings.map(schedule13dNaturalId),
  ];
  if (new Set(observationIds).size !== observationIds.length) invalid("observations must have unique natural identities");
  return {
    schema_version: REGULATORY_SHADOW_SCHEMA,
    run_id: runId,
    collected_at: isoTimestamp(value.collected_at, "collected_at"),
    lookback_days: integerField(value.lookback_days, "lookback_days", 1, 90),
    universe,
    source_status: sourceStatus,
    cot_observations: cotObservations,
    schedule_13d_filings: schedule13dFilings,
    errors: stringList(value.errors ?? [], "errors", MAX_ERRORS),
  };
}

export function cotNaturalId(observation: Pick<CotObservation, "market" | "report_date">): string {
  return `cot:${observation.market}:${observation.report_date}`;
}

export function schedule13dNaturalId(filing: Pick<Schedule13DFiling, "accession">): string {
  return `schedule13d:${filing.accession}`;
}

export function canonicalJson(value: unknown): string {
  if (value === null || value === undefined || typeof value !== "object") return JSON.stringify(value ?? null);
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  const record = value as UnknownRecord;
  return `{${Object.keys(record).sort().map((key) => `${JSON.stringify(key)}:${canonicalJson(record[key])}`).join(",")}}`;
}

function stripServerFields(value: unknown): unknown {
  if (!isRecord(value)) return value;
  const { _id: _unusedId, pushedAt: _unusedPushedAt, ...rest } = value;
  return rest;
}

export function immutableWriteAction(existing: unknown, incoming: unknown): "insert" | "replay" | "conflict" {
  if (!existing) return "insert";
  return canonicalJson(stripServerFields(existing)) === canonicalJson(stripServerFields(incoming))
    ? "replay"
    : "conflict";
}

export function isValidNoSchedule13DFilings(latest: RegulatoryShadowLatest | null): boolean {
  return !!latest
    && latest.source_status.sec.status === "ok"
    && latest.schedule_13d_count === 0;
}

export function regulatoryShadowFreshness(
  latest: RegulatoryShadowLatest | null,
  now = Date.now(),
): "missing" | "fresh" | "stale" | "error" {
  if (!latest) return "missing";
  if (latest.source_status.cftc.status === "error" && latest.source_status.sec.status === "error") return "error";
  const collectedAt = Date.parse(latest.collected_at);
  if (!Number.isFinite(collectedAt) || now - collectedAt > 36 * 60 * 60 * 1000) return "stale";
  return "fresh";
}

export function mapRegulatoryShadowLatest(value: unknown): RegulatoryShadowLatest | null {
  if (!isRecord(value) || value._id !== "latest") return null;
  try {
    const sourceStatus = isRecord(value.source_status) ? value.source_status : {};
    return {
      _id: "latest",
      schema_version: REGULATORY_SHADOW_SCHEMA,
      run_id: stringField(value.run_id, "latest.run_id", 120),
      collected_at: isoTimestamp(value.collected_at, "latest.collected_at"),
      lookback_days: integerField(value.lookback_days, "latest.lookback_days", 1, 90),
      universe: stringList(value.universe ?? [], "latest.universe", MAX_TICKERS, 16),
      source_status: {
        cftc: sourceReport(sourceStatus.cftc, "latest.source_status.cftc"),
        sec: sourceReport(sourceStatus.sec, "latest.source_status.sec"),
      },
      cot_count: integerField(value.cot_count, "latest.cot_count", 0, MAX_COT_RECORDS),
      schedule_13d_count: integerField(value.schedule_13d_count, "latest.schedule_13d_count", 0, MAX_13D_FILINGS),
      errors: stringList(value.errors ?? [], "latest.errors", MAX_ERRORS),
      pushedAt: value.pushedAt instanceof Date ? value.pushedAt : undefined,
    };
  } catch {
    return null;
  }
}

export async function getRegulatoryShadowView(): Promise<RegulatoryShadowView> {
  const db = await getDb();
  const [latestDoc, cot, schedule13d, runs] = await Promise.all([
    db.collection("regulatory_shadow_status").findOne({ _id: "latest" as any }).catch(() => null),
    db.collection("regulatory_shadow_observations")
      .find({ kind: "cot" })
      .sort({ report_date: -1, market: 1 })
      .limit(MAX_COT_RECORDS)
      .toArray()
      .catch(() => []),
    db.collection("regulatory_shadow_observations")
      .find({ kind: "schedule13d" })
      .sort({ acceptance_at: -1 })
      .limit(100)
      .toArray()
      .catch(() => []),
    db.collection("regulatory_shadow_runs")
      .find({})
      .sort({ collected_at: -1 })
      .limit(10)
      .toArray()
      .catch(() => []),
  ]);
  return {
    latest: mapRegulatoryShadowLatest(latestDoc),
    cot: cot as unknown as CotObservation[],
    schedule13d: schedule13d as unknown as Schedule13DFiling[],
    runs: runs as unknown as RegulatoryShadowRun[],
  };
}
