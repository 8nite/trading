import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { finite, getFmResearch, mapBenefit, mapThesis, researchMetrics, safeSourceUrl, type ResearchData } from "@/lib/fm-research";
import { ResearchContent } from "@/components/FmResearch";

vi.mock("@/lib/mongo", () => ({
  isMongoConfigured: () => false,
  getUpstreamDb: () => { throw new Error("Unit tests must not access Mongo"); },
}));

const empty: ResearchData = {
  status: "ok", warnings: [], snapshot: null, runs: [], funnel: [],
  theses: [], metrics: [], evaluationStatus: [], promotionStatus: [],
  benefits: [], benefitDate: null, benefitResolved: 0, benefitHitRate: null,
};
const snapshot = {
  _id: "frozen", as_of: "2026-09-18T20:00:00Z",
  evidence: [{ id: "sec:one", title: "Quarterly filing", source: "SEC EDGAR",
    url: "https://www.sec.gov/Archives/edgar/data/1/report.html",
    first_seen_at: "2026-09-01T20:00:00Z" }],
};
const rawThesis = {
  _id: "thesis", ticker: "ONE", snapshot_id: "frozen", status: "ready",
  as_of: "2026-09-18T20:00:00Z", model_version: "v1", evidence_ids: ["sec:one"],
  views: [{
    horizon: "long", sessions: 252, status: "forecast", thesis: "Growth, with debt risk",
    bull_case: "Growth continues", base_case: "Margins hold", bear_case: "Margins fall",
    invalidation: "Declining cash flow", risks: ["Debt"], catalysts: ["Earnings"],
    evidence_ids: ["sec:one"], counter_evidence_ids: ["sec:one"], prob_up: .6,
    expected_return_pct: null,
  }],
};

describe("research read model", () => {
  it("does not turn unknown values into zeros", () => {
    for (const value of [null, undefined, "", "0.5", NaN, Infinity, false]) {
      expect(finite(value)).toBeNull();
    }
    expect(finite(0)).toBe(0);
  });

  it("uses the exact frozen evidence snapshot", () => {
    expect(mapThesis(rawThesis, snapshot).evidence).toHaveLength(1);
    expect(mapThesis(rawThesis, { ...snapshot, _id: "today" }).evidence).toEqual([]);
  });

  it("rejects unsafe source links and invalid probability values", () => {
    for (const url of ["javascript:alert(1)", "file:///etc/passwd", "https://user:secret@example.com"]) {
      expect(safeSourceUrl(url)).toBeNull();
    }
    expect(safeSourceUrl("https://example.com/article")).toBe("https://example.com/article");
    const thesis = mapThesis({ ...rawThesis, views: [{ ...rawThesis.views[0], prob_up: 1.1 }] }, snapshot);
    expect(thesis.views[0].probability).toBeNull();
    expect(thesis.views[0].expectedReturnPct).toBeNull();
  });

  it("keeps different model versions and overlapping entry cohorts separate", () => {
    const row = { status: "resolved", horizon: "short", model_version: "v1",
      entry_session: "2026-09-21", brier: .1, baseline_brier: .25,
      alpha_pct: 2, direction_correct: true };
    const metrics = researchMetrics([row, row, { ...row, model_version: "v2", baseline_brier: null }]);
    expect(metrics).toHaveLength(2);
    expect(metrics[0]).toMatchObject({ n: 2, cohorts: 1, brier: .1, baselineBrier: .25 });
    expect(metrics[1].baselineBrier).toBeNull();
  });

  it("returns an explicit unconfigured state without touching the DB", async () => {
    expect((await getFmResearch()).status).toBe("unconfigured");
  });
});

describe("Fund Manager research UI", () => {
  it("renders honest empty states and shadow boundaries", () => {
    const html = renderToStaticMarkup(createElement(ResearchContent, { data: empty }));
    expect(html).toContain("SHADOW RESEARCH");
    expect(html).toContain("No instrumented run yet");
    expect(html).toContain("Long-term accuracy remains unproven");
    expect(html).not.toContain("NaN");
  });

  it("shows funnel reasons, cited scenarios and no invented short-term view", () => {
    const data: ResearchData = {
      ...empty, theses: [mapThesis(rawThesis, snapshot)],
      runs: [{ _id: "run", status: "partial", session_date: "2026-09-18",
        candidates_processed: 2, holdings_reviewed: 1,
        funnel: { vetoed: 1, data_unavailable: 1 }, issues: ["calendar_unavailable"] }],
      funnel: [{ _id: "run:ONE", ticker: "ONE", held: true,
        status: "data_unavailable", reason: "news_unavailable" }],
    };
    const html = renderToStaticMarkup(createElement(ResearchContent, { data }));
    expect(html).toContain("news unavailable");
    expect(html).toContain("Holding review");
    expect(html).toContain("60% (uncalibrated)");
    expect(html).toContain("Insufficient evidence or analysis not yet available");
    expect(html).toContain("counter-evidence");
    expect(html).toContain('rel="noopener noreferrer"');
    expect(html).toContain("Declining cash flow");
  });

  it("escapes article content instead of treating it as HTML", () => {
    const evil = mapThesis({ ...rawThesis, views: [{
      ...rawThesis.views[0], thesis: "<script>alert('test')</script>",
    }] }, snapshot);
    const html = renderToStaticMarkup(createElement(ResearchContent, {
      data: { ...empty, theses: [evil] },
    }));
    expect(html).toContain("&lt;script&gt;");
    expect(html).not.toContain("<script>alert");
  });

  it("shows the automatic promotion gate per version", () => {
    const metric = { version: "v1", horizon: "short", n: 70, cohorts: 25,
      brier: .18, baselineBrier: .25, hitRate: .6, alphaPct: 1.5 };
    const closed = renderToStaticMarkup(createElement(ResearchContent, {
      data: { ...empty, metrics: [metric],
        promotionStatus: [{ _id: "v1|short", open: false, reasons: ["persistence:1/2"] }] },
    }));
    expect(closed).toContain("closed");
    expect(closed).toContain("Fully automatic");
    const open = renderToStaticMarkup(createElement(ResearchContent, {
      data: { ...empty, metrics: [metric],
        promotionStatus: [{ _id: "v1|short", open: true, reasons: ["all_bars_passed"] }] },
    }));
    expect(open).toContain("OPEN");
    expect(open).toContain("FM_RESEARCH_SIGNALS_KILL");
  });
});

describe("news beneficiaries", () => {
  it("drops invalid rows instead of rendering them as zeros", () => {
    expect(mapBenefit({ ticker: "META", direction: "benefit", magnitude: 0.7 })).toMatchObject({ ticker: "META" });
    for (const raw of [
      { ticker: "META", direction: "neutral", magnitude: 0.7 },
      { ticker: "META", direction: "benefit", magnitude: 1.5 },
      { ticker: "META", direction: "benefit", magnitude: NaN },
      { ticker: "", direction: "harm", magnitude: 0.5 },
    ]) {
      expect(mapBenefit(raw)).toBeNull();
    }
  });

  it("renders benefit and harm rows with advisory boundaries", () => {
    const html = renderToStaticMarkup(createElement(ResearchContent, {
      data: {
        ...empty, benefitDate: "2026-10-09", benefitResolved: 4, benefitHitRate: 0.75,
        benefits: [
          { date: "2026-10-09", ticker: "META", direction: "benefit", magnitude: 0.7, horizon: "T+1", reason: "Muse adoption lifts outlook", invalidation: "Rollout paused" },
          { date: "2026-10-09", ticker: "XYZ", direction: "harm", magnitude: 0.6, horizon: "T+5", reason: "Insurer disintermediation risk", invalidation: "" },
        ],
      },
    }));
    expect(html).toContain("News beneficiaries · 2026-10-09");
    expect(html).toContain("ADVISORY ONLY");
    expect(html).toContain("META");
    expect(html).toContain("benefit");
    expect(html).toContain("harm");
    expect(html).toContain("Muse adoption lifts outlook");
    expect(html).toContain("75% direction hit-rate");
  });

  it("renders an honest empty state when there are no rows", () => {
    const html = renderToStaticMarkup(createElement(ResearchContent, { data: empty }));
    expect(html).toContain("News beneficiaries");
    expect(html).toContain("no row is owed");
  });
});
