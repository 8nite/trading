import React from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const { renderToStaticMarkup } = require("react-dom/server");

const { statusMock, canonicalMock, runsMock, orders } = vi.hoisted(() => ({
  statusMock: vi.fn(),
  canonicalMock: vi.fn(),
  runsMock: vi.fn(),
  orders: [] as any[],
}));

vi.mock("@/lib/mongo", () => ({
  isMongoConfigured: () => true,
  getFundOverview: async () => ({
    candidates: 0, sleeveCandidates: 0, positions: 0, orders: orders.length,
    signals: 0, newsScores: 0, latestRisk: null, circuitBreaker: null,
    topCandidates: [], recentOrders: orders, strategyVersions: [],
  }),
  getNewsScoreSummary: async () => null,
  getEquityCurve: async () => [],
}));
vi.mock("@/lib/fm-oversight", () => ({
  getFmCalibrationReport: async () => null,
  getFmDecisionJournalCards: async () => [],
}));
vi.mock("@/lib/spx", () => ({ getSpxHistory: async () => [] }));
vi.mock("@/lib/cache", () => ({
  cachedSocialSummary: async () => null,
  cachedSameDayRoundTrips: async () => [],
}));
vi.mock("@/lib/fm-mirofish", () => ({
  getFmMiroFishRuns: runsMock,
  getFmMiroFishOutcomes: async () => [],
  getFmMiroFishStatus: statusMock,
  getFmMiroFishCanonicalForecasts: canonicalMock,
}));

import FundManagerPage from "@/app/fund-manager/page";

function heartbeat(ready?: boolean) {
  return {
    _id: "latest", guard_enabled: true,
    checked_at: new Date().toISOString(),
    services: [{ name: "glm-gateway", up: true, ready, detail: "day 2026-09-07 · 1req" }],
  };
}

beforeEach(() => {
  vi.stubGlobal("React", React);
  orders.length = 0;
  runsMock.mockResolvedValue([]);
  canonicalMock.mockResolvedValue([]);
  statusMock.mockResolvedValue(heartbeat(true));
});

afterEach(() => vi.unstubAllGlobals());

it("shows a paper-only pilot and no influence without a canonical forecast", async () => {
  const html = renderToStaticMarkup(await FundManagerPage());
  expect(html).toContain("PAPER PILOT · ≤0.02 SCORE TILT + ≤10% BUY SIZE");
  expect(html).toContain("No valid live forecast yet");
  expect(html).toContain("day 2026-09-07");
});

it("does not render a reachable but blocked gateway as green", async () => {
  statusMock.mockResolvedValue(heartbeat(false));
  const html = renderToStaticMarkup(await FundManagerPage());
  expect(html).toMatch(/class="badge warn"[^>]*>glm-gateway NOT READY/);
});

it("reports unknown readiness from an older heartbeat", async () => {
  statusMock.mockResolvedValue(heartbeat());
  const html = renderToStaticMarkup(await FundManagerPage());
  expect(html).toMatch(/class="badge muted"[^>]*>glm-gateway READINESS UNKNOWN/);
});

it("never renders green from a stale heartbeat", async () => {
  statusMock.mockResolvedValue({ ...heartbeat(true), checked_at: "2000-01-01T00:00:00Z" });
  const html = renderToStaticMarkup(await FundManagerPage());
  expect(html).toMatch(/class="badge muted"[^>]*>glm-gateway STALE\?/);
});

it("keeps audit-only forecasts out of the canonical forecast cards", async () => {
  runsMock.mockResolvedValue([{
    date: "2026-09-04", status: "error", validation_errors: [],
    forecast: { horizons: { t1: { prob_up: 0.01, expected_return_bps: -999 } } },
  }]);
  const html = renderToStaticMarkup(await FundManagerPage());
  expect(html).toContain("No valid live forecast yet");
  expect(html).not.toContain("-999 bps");
});

it("shows the reduced share count and forecast session on an attributed order", async () => {
  orders.push({
    ticker: "AAPL", side: "buy", shares: 90, status: "filled",
    sizing: { mirofish: { applied: true, reduction: 10, session_date: "2026-09-04", reason: "bear_t1" } },
  });
  const html = renderToStaticMarkup(await FundManagerPage());
  expect(html).toContain("<th>MiroFish</th>");
  expect(html).toContain("-10 (2026-09-04)");
});
