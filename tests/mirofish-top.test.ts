import { expect, it } from "vitest";
import {
  dedupeKey,
  fmForecastToOpportunities,
  hsiRehearsalToOpportunities,
  isExpired,
  mt4ContextToOpportunities,
  validateIngestedOpportunity,
} from "@/lib/mirofish-top";

it("emits a risk review for a bearish FM T+1 forecast only", () => {
  const bear: any = {
    forecast_id: "fc1",
    target: "SPY",
    session_date: "2026-09-08",
    input_snapshot_sha256: "a".repeat(64),
    horizons: { t1: { prob_up: 0.48, expected_return_bps: -8 } },
  };
  const ops = fmForecastToOpportunities(bear, { created_at: "2026-09-08T21:00:00.000Z" });
  expect(ops).toHaveLength(1);
  expect(ops[0].kind).toBe("risk.review_requested");
  expect(ops[0].system).toBe("fund-manager");
  expect(ops[0]._id).toContain("fund-manager");

  const bull: any = {
    ...bear,
    horizons: { t1: { prob_up: 0.55, expected_return_bps: 12 } },
  };
  expect(fmForecastToOpportunities(bull)).toHaveLength(0);
  expect(fmForecastToOpportunities(null)).toHaveLength(0);
});

it("emits a high-severity hook for an HSI risk_off rehearsal", () => {
  const run: any = {
    schema_version: "hsi-mirofish-rehearsal/v1",
    run_id: "hsi-run-1",
    date: "2026-09-09",
    run_session: "2026-09-09",
    target_session: "2026-09-10",
    generated_at: "2026-09-09T14:00:00.000Z",
    status: "ok",
    synthetic: false,
    decision_grade: true,
    dashboard_delivered: true,
    project_id: "project-1",
    simulation_id: "sim-1",
    seed: { sha256: "a".repeat(64), bytes: 1234, stale_seed: false },
    run: { runner_status: "completed", rounds: 6, actions: 120 },
    verdict: { sentiment: -0.6, panic: 0.7, volatility: "high", confidence: 0.8, summary: "s" },
    gate: { action: "risk_off", triggered: true, reason: "panic", thresholds: {} },
    errors: [],
  };
  const ops = hsiRehearsalToOpportunities(run);
  expect(ops).toHaveLength(1);
  expect(ops[0].severity).toBe("high");
  expect(ops[0].instrument).toBe("HSI");

  const calm: any = {
    ...run,
    verdict: { sentiment: 0.1, panic: 0.1, volatility: "normal", confidence: 0.5, summary: "s" },
    gate: { action: "normal", triggered: false, reason: "below thresholds", thresholds: {} },
  };
  expect(hsiRehearsalToOpportunities(calm)).toHaveLength(0);
  expect(hsiRehearsalToOpportunities(null)).toHaveLength(0);
});

it("keeps MT4 free of per-signal simulation hooks", () => {
  expect(mt4ContextToOpportunities()).toHaveLength(0);
});

it("rejects expired and execution-shaped ingested hooks", () => {
  const base = {
    system: "hsi",
    kind: "risk.review_requested",
    instrument: "HSI",
    session: "2026-09-09",
    title: "Review this",
    detail: "Recheck the native model and chain.",
    expires_at: new Date(Date.now() + 3_600_000).toISOString(),
    evidence: { sources: ["mirofish_runs"] },
  };
  const ok = validateIngestedOpportunity(base);
  expect(ok.errors).toHaveLength(0);
  expect(ok.doc?._id).toBe(dedupeKey("hsi", "risk.review_requested", "HSI", "2026-09-09"));

  const expired = validateIngestedOpportunity({ ...base, expires_at: "2000-01-01T00:00:00.000Z" });
  expect(expired.doc).toBeNull();
  expect(expired.errors.join(" ")).toMatch(/past/i);

  const exec = validateIngestedOpportunity({ ...base, lots: 1 });
  expect(exec.doc).toBeNull();
  expect(exec.errors.join(" ")).toMatch(/not allowed/i);
});

it("does not renew stale FM or HSI opportunities on read", () => {
  const oldFm: any = {
    forecast_id: "old",
    target: "SPY",
    session_date: "2026-09-08",
    as_of: "2026-09-08T21:00:00.000Z",
    horizons: { t1: { prob_up: 0.48, expected_return_bps: -8 } },
  };
  const fm = fmForecastToOpportunities(oldFm);
  expect(fm).toHaveLength(1);
  expect(isExpired(fm[0])).toBe(true);

  const run: any = {
    schema_version: "hsi-mirofish-rehearsal/v1", run_id: "r", date: "2026-09-09",
    run_session: "2026-09-09", target_session: "2026-09-10",
    generated_at: "2026-09-09T14:00:00.000Z", status: "ok", synthetic: false,
    decision_grade: true, dashboard_delivered: true, project_id: "p", simulation_id: "s",
    seed: { sha256: "a".repeat(64), bytes: 10, stale_seed: false },
    run: { runner_status: "completed", rounds: 1, actions: 1 },
    verdict: { sentiment: -0.6, panic: 0.7, volatility: "high", confidence: 0.8, summary: "s" },
    gate: { action: "risk_off", triggered: true, reason: "panic", thresholds: {} }, errors: [],
  };
  const hsi = hsiRehearsalToOpportunities(run);
  expect(hsi).toHaveLength(1);
  expect(hsi[0].expires_at).toBe("2026-09-10T08:00:00.000Z");
  expect(hsiRehearsalToOpportunities({ ...run, dashboard_delivered: false })).toHaveLength(0);
});

it("accepts Polymarket as a top-layer system but still rejects execution fields", () => {
  const hook = validateIngestedOpportunity({
    system: "polymarket", kind: "review_requested", instrument: "BTC",
    session: "2026-11-26", title: "Review", detail: "Check the paper advisor.",
    expires_at: new Date(Date.now() + 60_000).toISOString(),
    evidence: { sources: ["polymarket_advisor"], run_id: "pm-1" },
  });
  expect(hook.errors).toHaveLength(0);
  expect(hook.doc?.system).toBe("polymarket");
  expect(hook.doc?.evidence.run_id).toBe("pm-1");
});

it("detects expiry by timestamp", () => {
  expect(isExpired({ expires_at: "2000-01-01T00:00:00.000Z" })).toBe(true);
  expect(isExpired({ expires_at: new Date(Date.now() + 3_600_000).toISOString() })).toBe(false);
});
