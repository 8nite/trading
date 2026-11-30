import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import MiroFishTopPage from "@/app/mirofish/page";

vi.mock("@/lib/mirofish-top", () => ({
  TOP_LAYER_SYSTEMS: [
    { system: "fund-manager", label: "Fund Manager", mode: "live-pilot", detail: "d", kill_switch: "K=0" },
    { system: "hsi", label: "HSI Options", mode: "live-pilot", detail: "d", kill_switch: "K=0" },
    { system: "polymarket", label: "Polymarket", mode: "live-pilot", detail: "d", kill_switch: "K=0" },
    { system: "mt4", label: "MT4 Signals", mode: "context-only", detail: "d", kill_switch: "K=0" },
  ],
  getLiveOpportunities: async () => ({ generated_at: new Date().toISOString(), opportunities: [], sources: {} }),
}));

vi.mock("@/lib/fm-mirofish", () => ({
  getFmMiroFishStatus: async () => ({
    _id: "latest",
    services: [{ name: "glm-gateway", up: true, ready: false, detail: "0req/0in/0out used" }],
    guard_enabled: true,
    checked_at: new Date(Date.now() - 5 * 60000).toISOString(),
  }),
  getFmMiroFishRuns: async () => ([
    { _id: "2026-10-08:x", date: "2026-10-08", generated_at: new Date(Date.now() - 60000).toISOString(), status: "error", errors: ["HTTP Error 502"] },
    { _id: "2026-09-18:y", date: "2026-09-18", generated_at: "2026-09-18T20:45:00Z", status: "ok", errors: [] },
  ]),
}));

vi.mock("@/lib/mirofish", () => ({
  getMiroFishLatest: async () => null,
}));

vi.mock("@/lib/polymarket", () => ({
  getPolymarketAdvisorStatus: async () => ({
    configured_mode: "apply", effective_mode: "apply", live_guard: false,
    max_age_s: 16200, max_delta_cents: 3, min_confidence: 0.6,
    counters: {}, latest: null, load_error: null,
  }),
}));

describe("MiroFish top honesty signals", () => {
  it("shows heartbeat age, gateway detail, and last ok/error ages", async () => {
    const html = renderToStaticMarkup(await MiroFishTopPage());
    expect(html).toContain("heartbeat 5m ago");
    expect(html).toContain("0req/0in/0out used");
    expect(html).toContain("last ok 2026-09-18");
    expect(html).toContain("last error 2026-10-08");
    expect(html).toContain("rehearsal: none yet");
    expect(html).toContain("PAPER DECISION ENGINES + ADVISORY HOOKS");
    expect(html).toContain("advisor: apply");
  });
});
