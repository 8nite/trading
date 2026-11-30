import { describe, expect, it, vi } from "vitest";

vi.mock("react", () => ({ cache: (fn: Function) => fn }));

vi.mock("@/lib/mongo", () => ({ isMongoConfigured: () => true }));

vi.mock("@/lib/mt4", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/mt4")>();
  return { ...actual, isMT4MarketClosed: vi.fn(() => false) };
});

vi.mock("@/lib/cache", () => ({
  cachedMT4Health: vi.fn(async () => ({ runtime: { agents: {}, bars: { stale_symbols: [] } } })),
  cachedMT4Signals: vi.fn(async () => []),
  cachedMT4Positions: vi.fn(async () => []),
  cachedHSISummary: vi.fn(async () => ({
    tradeFilesLast7d: 0, openPositions: 0, latestTradeDate: null,
    netPnl7d: null, totalTrades30d: 0, firedSignals30d: 0,
  })),
  cachedFundOverview: vi.fn(async () => null),
  cachedQuality: vi.fn(async () => null),
  cachedExposure: vi.fn(async () => null),
  cachedSocialTradeState: vi.fn(async () => null),
  cachedSameDayRoundTrips: vi.fn(async () => []),
  cachedFmMirofishStatus: vi.fn(async () => null),
  cachedFmMirofishRuns: vi.fn(async () => []),
}));

import { getActionItems } from "@/lib/actions";
import { cachedFmMirofishRuns, cachedFmMirofishStatus } from "@/lib/cache";

const agoH = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();
const agoD = (d: number) => new Date(Date.now() - d * 86_400_000).toISOString();

function miroStatus(overrides: Record<string, any> = {}) {
  return {
    _id: "latest",
    services: [{ name: "glm-gateway", up: true, ready: true, detail: "1req used" }],
    guard_enabled: true,
    checked_at: agoH(0.05),
    ...overrides,
  };
}

describe("fm-mirofish overview detectors", () => {
  it("reports frozen-as-info (not alarm) when guard is off and quota is dead", async () => {
    vi.mocked(cachedFmMirofishStatus).mockResolvedValue(miroStatus({
      guard_enabled: false,
      services: [{ name: "glm-gateway", up: true, ready: false, detail: "hard-stopped: upstream quota code 1113 (insufficient balance — recharge needed)" }],
    }) as any);
    vi.mocked(cachedFmMirofishRuns).mockResolvedValue([
      { date: "2026-09-18", generated_at: agoD(21), status: "ok" },
    ] as any);
    const items = await getActionItems();
    const ids = items.map((i) => i.id);
    expect(ids).toContain("fm-mirofish-frozen");
    expect(items.find((i) => i.id === "fm-mirofish-frozen")?.severity).toBe("info");
    expect(ids).not.toContain("fm-mirofish-stalled");
    expect(ids).not.toContain("fm-mirofish-quota");
  });

  it("warns recharge-needed when guard is on and quota is dead", async () => {
    vi.mocked(cachedFmMirofishStatus).mockResolvedValue(miroStatus({
      services: [{ name: "glm-gateway", up: true, ready: false, detail: "hard-stopped: upstream HTTP 429" }],
    }) as any);
    vi.mocked(cachedFmMirofishRuns).mockResolvedValue([] as any);
    const items429 = await getActionItems();
    expect(items429.map((i) => i.id)).not.toContain("fm-mirofish-quota");
    vi.mocked(cachedFmMirofishStatus).mockResolvedValue(miroStatus({
      services: [{ name: "glm-gateway", up: false, ready: false, detail: "code 1113" }],
    }) as any);
    const items = await getActionItems();
    expect(items.find((i) => i.id === "fm-mirofish-quota")?.severity).toBe("warning");
  });

  it("reports frozen-as-info even with a generic gateway reason", async () => {
    vi.mocked(cachedFmMirofishStatus).mockResolvedValue(miroStatus({
      guard_enabled: false,
      services: [{ name: "glm-gateway", up: true, ready: false, detail: "hard-stopped: upstream HTTP 429" }],
    }) as any);
    vi.mocked(cachedFmMirofishRuns).mockResolvedValue([] as any);
    const items = await getActionItems();
    const frozen = items.find((i) => i.id === "fm-mirofish-frozen");
    expect(frozen?.severity).toBe("info");
    expect(frozen?.detail).toContain("none in 14d");
    expect(items.map((i) => i.id)).not.toContain("fm-mirofish-stalled");
  });

  it("warns stalled when guard is on with no recent ok run", async () => {
    vi.mocked(cachedFmMirofishStatus).mockResolvedValue(miroStatus() as any);
    vi.mocked(cachedFmMirofishRuns).mockResolvedValue([
      { date: "2026-09-18", generated_at: agoD(21), status: "ok" },
      { date: "2026-10-08", generated_at: agoH(2), status: "error" },
    ] as any);
    const items = await getActionItems();
    const stalled = items.find((i) => i.id === "fm-mirofish-stalled");
    expect(stalled?.severity).toBe("warning");
    expect(stalled?.href).toBe("/mirofish");
  });

  it("stays quiet when a fresh ok run exists", async () => {
    vi.mocked(cachedFmMirofishStatus).mockResolvedValue(miroStatus() as any);
    vi.mocked(cachedFmMirofishRuns).mockResolvedValue([
      { date: "today", generated_at: agoH(2), status: "ok" },
    ] as any);
    const ids = (await getActionItems()).map((i) => i.id);
    expect(ids.filter((id) => id.startsWith("fm-mirofish"))).toEqual([]);
  });

  it("warns when the heartbeat itself goes stale", async () => {
    vi.mocked(cachedFmMirofishStatus).mockResolvedValue(miroStatus({ checked_at: agoH(5) }) as any);
    vi.mocked(cachedFmMirofishRuns).mockResolvedValue([
      { date: "today", generated_at: agoH(2), status: "ok" },
    ] as any);
    const items = await getActionItems();
    expect(items.find((i) => i.id === "fm-mirofish-heartbeat")?.severity).toBe("warning");
  });

  it("surfaces missed producer slots and a stale watchdog", async () => {
    vi.mocked(cachedFmMirofishStatus).mockResolvedValue(miroStatus({
      watchdog: {
        checked_at: agoH(1),
        slots: {
          "fund-manager": { state: "ok", session: "2026-11-26" },
          hsi: { state: "missed_start", session: "2026-11-26", detail: "no run started" },
          polymarket: { state: "delivery_missing", session: "2026-11-26T04:00:00+00:00", detail: "artifact missing" },
        },
      },
    }) as any);
    vi.mocked(cachedFmMirofishRuns).mockResolvedValue([
      { date: "today", generated_at: agoH(2), status: "ok" },
    ] as any);
    const items = await getActionItems();
    expect(items.find((i) => i.id === "mirofish-slot-hsi")?.severity).toBe("warning");
    expect(items.find((i) => i.id === "mirofish-slot-polymarket")?.severity).toBe("critical");
    expect(items.find((i) => i.id === "mirofish-slot-watchdog-stale")).toBeTruthy();
  });
});
