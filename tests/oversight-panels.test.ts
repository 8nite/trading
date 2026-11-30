// Oversight panels (architecture E1): unit tests for the new data layers.
// - HSI exit-quality events (journal kind=monitor rows with exit_quality codes)
// - MT4 risk-gate denials (structured denial codes) + TradingState badge
// - FM calibration report + decision-journal lessons (Mongo algo_trading.fm_decisions)
//
// Pure-function tests only — no network, no Mongo, no live signal-api.

import { describe, expect, it } from "vitest";
import { extractExitQualityEvents, type ExitQualityEvent } from "@/lib/hsi";
import { classifyMT4Denials, type MT4DenialRow } from "@/lib/mt4";

const NOW = "2026-08-21T14:30:00+08:00";

describe("extractExitQualityEvents", () => {
  it("classifies giveback closes and throttle blocks with reason codes", () => {
    const rows = [
      {
        kind: "monitor",
        ts: NOW,
        code: "HK.HSI26100C25600",
        strategy_id: "s2_spread",
        order_id: 8199999,
        action: "CLOSE_GIVEBACK",
        status: "CLOSED",
        realized_pnl_hkd: 420,
        entry_cost: 120,
        current_bid: 165,
        peak_gain_pct: 0.52,
        giveback_pct: 0.44,
      },
      {
        kind: "monitor",
        ts: "2026-08-21T10:05:00+08:00",
        code: "HK.HSI26900P24800",
        strategy_id: "s1_control",
        action: "HOLD",
        reason_code: "REASON_MIN_HOLD_BLOCK",
        hold_minutes: 22,
      },
    ];
    const events = extractExitQualityEvents(rows as any[]);
    expect(events).toHaveLength(2);
    const byKind: Record<string, ExitQualityEvent | undefined> = Object.fromEntries(events.map((e) => [e.kind, e]));
    expect(byKind.giveback_close?.eventCode).toBe("GIVEBACK_CLOSE");
    expect(byKind.throttle_block?.reasonCode).toBe("REASON_MIN_HOLD_BLOCK");
    expect(byKind.giveback_close?.givebackPct).toBeCloseTo(0.44);
  });

  it("ignores non-monitor rows and monitor rows without exit-quality semantics", () => {
    const rows = [
      { kind: "decision", ts: NOW, reason_code: "REASON_MIN_HOLD_BLOCK" },
      { kind: "skip", ts: NOW },
      { kind: "monitor", ts: NOW }, // heartbeat: no action/reason_code
      { kind: "monitor", ts: NOW, action: "MONITOR" }, // routine sweep
      null,
    ];
    expect(extractExitQualityEvents(rows as any[])).toHaveLength(0);
  });

  it("sorts newest first", () => {
    const rows = [
      { kind: "monitor", ts: "2026-08-20T09:00:00+08:00", action: "HOLD", reason_code: "REASON_NOISE_BAND_BLOCK" },
      { kind: "monitor", ts: "2026-08-21T09:00:00+08:00", action: "HOLD", reason_code: "REASON_MIN_HOLD_BLOCK" },
    ];
    const events = extractExitQualityEvents(rows as any[]);
    expect(events[0].ts > events[1].ts).toBe(true);
  });

  it("respects the limit parameter", () => {
    const rows = Array.from({ length: 40 }, (_, i) => ({
      kind: "monitor",
      ts: `2026-08-20T0${i % 10}:00:00+08:00`,
      action: "HOLD",
      reason_code: "REASON_MIN_HOLD_BLOCK",
      _i: i,
    }));
    expect(extractExitQualityEvents(rows, 5)).toHaveLength(5);
  });
});

describe("classifyMT4Denials", () => {
  it("maps riskgate log entries to structured denial rows", () => {
    const logs = [
      {
        ts: "2026-08-21T13:02:11Z",
        level: "INFO",
        source: "api",
        ea_id: "",
        message:
          'publish denied by risk gate symbol=XAUUSD denial_code=LOT_EXCEEDS_CAP reason="notional 210000 exceeds cap 150000" correlation_id=c-123',
      },
      {
        ts: "2026-08-21T13:04:41Z",
        level: "INFO",
        source: "api",
        ea_id: "",
        message:
          '{"denial_code":"TRADING_HALTED","reason":"trading state HALTED — closes only","correlation_id":"c-124"}',
      },
      { ts: "2026-08-21T13:06:00Z", level: "WARN", source: "executor", ea_id: "SignalTrader", message: "spread too wide" },
    ];
    const { denials } = classifyMT4Denials(logs as any[]);
    expect(denials).toHaveLength(2);
    expect(denials[0]).toMatchObject({
      denialCode: "LOT_EXCEEDS_CAP",
      symbol: "XAUUSD",
      correlationId: "c-123",
      ts: "2026-08-21T13:02:11Z",
    });
    expect(denials[1]?.denialCode).toBe("TRADING_HALTED");
  });

  it("tolerates malformed log rows and non-denial noise", () => {
    const logs = [
      null,
      { ts: "", level: "", source: "", message: "" },
      { ts: "2026-08-21T13:07:00Z", level: "ERROR", source: "api", message: "upstream 500" },
    ];
    const out = classifyMT4Denials(logs as any[]);
    expect(out.denials).toHaveLength(0);
  });

  it("keeps newest first ordering", () => {
    const logs = [
      { ts: "2026-08-21T12:00:00Z", level: "INFO", source: "api", message: 'publish denied by risk gate denial_code=RATE_LIMITED reason="burst"' },
      { ts: "2026-08-21T14:00:00Z", level: "INFO", source: "api", message: 'publish denied by risk gate denial_code=DAILY_SIGNAL_CAP reason="cap"' },
    ];
    const { denials } = classifyMT4Denials(logs as any[]);
    expect(denials[0].denialCode).toBe("DAILY_SIGNAL_CAP");
    expect(denials[1].denialCode).toBe("RATE_LIMITED");
  });
});
