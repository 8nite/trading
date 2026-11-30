package riskgate

import (
	"os"
	"testing"
	"time"

	"signal-api/internal/model"
)

// stubSpecProvider is a test SymbolSpecProvider.
type stubSpecProvider struct {
	specs map[string]model.SymbolSpec
}

func (s *stubSpecProvider) GetSymbolSpec(symbol string) (model.SymbolSpec, bool) {
	spec, ok := s.specs[symbol]
	return spec, ok
}

// stubPosProvider is a test PositionProvider.
type stubPosProvider struct {
	positions []model.Position
}

func (s *stubPosProvider) GetPositions(consumerID string) []model.Position {
	return s.positions
}

func floatPtr(v float64) *float64 { return &v }

func defaultSpec(symbol string) model.SymbolSpec {
	return model.SymbolSpec{
		Symbol:    symbol,
		TickSize:  0.01,
		TickValue: 1.0,
		MinLot:    0.01,
		MaxLot:    10.0,
		LotStep:   0.01,
	}
}

func newTestGate(cfg GateConfig, specs map[string]model.SymbolSpec, positions []model.Position) *Gate {
	sp := &stubSpecProvider{specs: specs}
	pp := &stubPosProvider{positions: positions}
	sm := NewStateManager("", "")
	return NewGate(cfg, sp, pp, sm)
}

func openSignal(symbol string, lots float64) model.PublishSignalRequest {
	return model.PublishSignalRequest{
		StrategyID:     "sr-breakout-v1",
		Source:         "test",
		Action:         model.SignalActionOpen,
		Symbol:         symbol,
		Timeframe:      "M1",
		Direction:      model.DirectionLong,
		SignalTime:     time.Now().UTC(),
		EntryPrice:     floatPtr(3000.0),
		StopLoss:       floatPtr(2990.0),
		SuggestedLots:  floatPtr(lots),
	}
}

func closeSignal(symbol string, lots float64) model.PublishSignalRequest {
	return model.PublishSignalRequest{
		StrategyID:    "sr-breakout-v1",
		Source:        "test",
		Action:        model.SignalActionClose,
		Symbol:        symbol,
		Timeframe:     "M1",
		Direction:     model.DirectionLong,
		SignalTime:    time.Now().UTC(),
		SuggestedLots: floatPtr(lots),
	}
}

// --- VAL-MT4-001: Oversized lot rejected ---

func TestOversizedLotDenied(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{
		MaxNotionalPerSymbol: 10000.0, // low cap
	}, specs, nil)

	// 5 lots * 3000 entry = 15000 > 10000 cap
	req := openSignal("XAUUSD", 5.0)
	result := gate.Check(req, nil, time.Now().UTC())

	if result.Allowed {
		t.Fatalf("expected denial, got allowed; code=%s reason=%s", result.DenialCode, result.Reason)
	}
	if result.DenialCode != LotExceedsCap {
		t.Fatalf("expected LOT_EXCEEDS_CAP, got %s (reason: %s)", result.DenialCode, result.Reason)
	}
	if result.CorrelationID == "" {
		t.Fatal("expected non-empty correlation_id")
	}
}

func TestOversizedLotDeniedFromSpecMaxLot(t *testing.T) {
	t.Parallel()
	spec := defaultSpec("XAUUSD")
	spec.MaxLot = 2.0 // cap derived: 2.0 * (3000/0.01) * 1.0 = 600000
	specs := map[string]model.SymbolSpec{"XAUUSD": spec}
	gate := newTestGate(GateConfig{}, specs, nil)

	// 3 lots > max_lot 2.0 → notional exceeds derived cap
	req := openSignal("XAUUSD", 3.0)
	result := gate.Check(req, nil, time.Now().UTC())

	if result.Allowed {
		t.Fatalf("expected denial from spec-derived cap, got allowed")
	}
	if result.DenialCode != LotExceedsCap {
		t.Fatalf("expected LOT_EXCEEDS_CAP, got %s", result.DenialCode)
	}
}

func TestNotionalWithinCapAllowed(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{
		MaxNotionalPerSymbol: 1000000.0, // high cap
	}, specs, nil)

	req := openSignal("XAUUSD", 0.01)
	result := gate.Check(req, nil, time.Now().UTC())

	if !result.Allowed {
		t.Fatalf("expected allowed, got %s: %s", result.DenialCode, result.Reason)
	}
}

// --- VAL-MT4-002: Lot precision clamped ---

func TestLotPrecisionClamped(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{
		LotPrecisionPolicy: "clamp",
	}, specs, nil)

	req := openSignal("XAUUSD", 0.0123) // not a multiple of 0.01
	result := gate.Check(req, nil, time.Now().UTC())

	if !result.Allowed {
		t.Fatalf("expected allowed with clamp, got %s: %s", result.DenialCode, result.Reason)
	}
	if result.ClampedLots == nil {
		t.Fatal("expected clamped lots to be set")
	}
	if *result.ClampedLots != 0.01 {
		t.Fatalf("expected clamped to 0.01, got %.8f", *result.ClampedLots)
	}
	if result.Warning != LotPrecisionClamped {
		t.Fatalf("expected warning LOT_PRECISION_CLAMPED, got %s", result.Warning)
	}
}

func TestLotPrecisionRejectPolicy(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{
		LotPrecisionPolicy: "reject",
	}, specs, nil)

	req := openSignal("XAUUSD", 0.0123)
	result := gate.Check(req, nil, time.Now().UTC())

	if result.Allowed {
		t.Fatal("expected denial with reject policy")
	}
	if result.DenialCode != LotPrecisionClamped {
		t.Fatalf("expected LOT_PRECISION_CLAMPED denial, got %s", result.DenialCode)
	}
}

func TestLotPrecisionAlreadyAligned(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{
		LotPrecisionPolicy: "clamp",
	}, specs, nil)

	req := openSignal("XAUUSD", 0.05) // already aligned to 0.01 step
	result := gate.Check(req, nil, time.Now().UTC())

	if !result.Allowed {
		t.Fatalf("expected allowed, got %s", result.DenialCode)
	}
	if result.ClampedLots != nil {
		t.Fatalf("expected no clamping for aligned lot, got %.8f", *result.ClampedLots)
	}
	if result.Warning != "" {
		t.Fatalf("expected no warning, got %s", result.Warning)
	}
}

// --- VAL-MT4-003: Duplicate-signal window rejection ---

func TestDuplicateSignalWindow(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{
		DuplicateWindow: 5 * time.Minute,
	}, specs, nil)

	now := time.Now().UTC()
	req := openSignal("XAUUSD", 0.01)

	// First publish — allowed.
	result := gate.Check(req, nil, now)
	if !result.Allowed {
		t.Fatalf("first publish should be allowed, got %s: %s", result.DenialCode, result.Reason)
	}

	// Second identical — denied.
	result = gate.Check(req, nil, now.Add(1*time.Minute))
	if result.Allowed {
		t.Fatal("second publish within window should be denied")
	}
	if result.DenialCode != DuplicateSignal {
		t.Fatalf("expected DUPLICATE_SIGNAL, got %s", result.DenialCode)
	}
}

func TestDuplicateSignalWindowExpires(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{
		DuplicateWindow: 5 * time.Minute,
	}, specs, nil)

	now := time.Now().UTC()
	req := openSignal("XAUUSD", 0.01)

	// First — allowed.
	result := gate.Check(req, nil, now)
	if !result.Allowed {
		t.Fatalf("first publish should be allowed, got %s", result.DenialCode)
	}

	// After window — allowed again.
	result = gate.Check(req, nil, now.Add(6*time.Minute))
	if !result.Allowed {
		t.Fatalf("publish after window expiry should be allowed, got %s: %s", result.DenialCode, result.Reason)
	}
}

func TestDuplicateDifferentDirectionAllowed(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{
		DuplicateWindow: 5 * time.Minute,
	}, specs, nil)

	now := time.Now().UTC()
	longReq := openSignal("XAUUSD", 0.01)
	shortReq := longReq
	shortReq.Direction = model.DirectionShort

	// Long first — allowed.
	result := gate.Check(longReq, nil, now)
	if !result.Allowed {
		t.Fatalf("long publish should be allowed, got %s", result.DenialCode)
	}

	// Short immediately — allowed (different direction).
	result = gate.Check(shortReq, nil, now.Add(1*time.Minute))
	if !result.Allowed {
		t.Fatalf("short publish should be allowed (different direction), got %s: %s", result.DenialCode, result.Reason)
	}
}

// --- VAL-MT4-004: Rate limit enforced ---

func TestRateLimitEnforced(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{
		RateLimitN:      3,
		RateLimitWindow: 1 * time.Minute,
	}, specs, nil)

	now := time.Now().UTC()

	// First 3 — allowed.
	for i := 0; i < 3; i++ {
		req := openSignal("XAUUSD", 0.01)
		req.Direction = model.DirectionLong
		if i == 1 {
			req.Direction = model.DirectionShort
		}
		if i == 2 {
			req.Symbol = "WTI"
			specs["WTI"] = defaultSpec("WTI")
		}
		result := gate.Check(req, nil, now.Add(time.Duration(i)*time.Second))
		if !result.Allowed {
			t.Fatalf("publish %d should be allowed, got %s: %s", i+1, result.DenialCode, result.Reason)
		}
	}

	// 4th — denied.
	req := openSignal("XAUUSD", 0.01)
	result := gate.Check(req, nil, now.Add(3*time.Second))
	if result.Allowed {
		t.Fatal("publish 4 should be rate-limited")
	}
	if result.DenialCode != RateLimited {
		t.Fatalf("expected RATE_LIMITED, got %s", result.DenialCode)
	}
}

func TestRateLimitWindowResets(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{
		RateLimitN:      2,
		RateLimitWindow: 1 * time.Minute,
	}, specs, nil)

	now := time.Now().UTC()

	// 2 allowed.
	for i := 0; i < 2; i++ {
		req := openSignal("XAUUSD", 0.01)
		if i == 1 {
			req.Direction = model.DirectionShort
		}
		result := gate.Check(req, nil, now.Add(time.Duration(i)*time.Second))
		if !result.Allowed {
			t.Fatalf("publish %d should be allowed, got %s", i+1, result.DenialCode)
		}
	}

	// 3rd — denied.
	req := openSignal("XAUUSD", 0.01)
	result := gate.Check(req, nil, now.Add(2*time.Second))
	if result.Allowed {
		t.Fatal("publish 3 should be rate-limited")
	}

	// After window — allowed again.
	result = gate.Check(req, nil, now.Add(90*time.Second))
	if !result.Allowed {
		t.Fatalf("publish after window should be allowed, got %s: %s", result.DenialCode, result.Reason)
	}
}

// --- VAL-MT4-006: TradingState HALTED/REDUCING ---

func TestTradingStateHaltedDeniesEntryAllowsClose(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	positions := []model.Position{{
		Symbol:    "XAUUSD",
		Status:    model.PositionStatusOpen,
		Direction: model.DirectionLong,
		Lots:      0.1,
	}}
	sp := &stubSpecProvider{specs: specs}
	pp := &stubPosProvider{positions: positions}
	sm := NewStateManager("HALTED", "") // env override
	gate := NewGate(GateConfig{}, sp, pp, sm)

	// New entry — denied.
	entryReq := openSignal("XAUUSD", 0.01)
	result := gate.Check(entryReq, positions, time.Now().UTC())
	if result.Allowed {
		t.Fatal("HALTED should deny new entries")
	}
	if result.DenialCode != TradingHalted {
		t.Fatalf("expected TRADING_HALTED, got %s", result.DenialCode)
	}

	// Close — allowed.
	closeReq := closeSignal("XAUUSD", 0.1)
	result = gate.Check(closeReq, positions, time.Now().UTC())
	if !result.Allowed {
		t.Fatalf("HALTED should allow closes, got %s: %s", result.DenialCode, result.Reason)
	}
}

func TestTradingStateReducingDeniesEntryAllowsClose(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	positions := []model.Position{{
		Symbol:    "XAUUSD",
		Status:    model.PositionStatusOpen,
		Direction: model.DirectionLong,
		Lots:      0.1,
	}}
	sp := &stubSpecProvider{specs: specs}
	pp := &stubPosProvider{positions: positions}
	sm := NewStateManager("REDUCING", "")
	gate := NewGate(GateConfig{}, sp, pp, sm)

	// New entry — denied.
	entryReq := openSignal("XAUUSD", 0.01)
	result := gate.Check(entryReq, positions, time.Now().UTC())
	if result.Allowed {
		t.Fatal("REDUCING should deny new entries")
	}
	if result.DenialCode != TradingReducing {
		t.Fatalf("expected TRADING_REDUCING, got %s", result.DenialCode)
	}

	// Close — allowed.
	closeReq := closeSignal("XAUUSD", 0.1)
	result = gate.Check(closeReq, positions, time.Now().UTC())
	if !result.Allowed {
		t.Fatalf("REDUCING should allow closes, got %s: %s", result.DenialCode, result.Reason)
	}
}

func TestTradingStateActiveAllowsAll(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{}, specs, nil)

	req := openSignal("XAUUSD", 0.01)
	result := gate.Check(req, nil, time.Now().UTC())
	if !result.Allowed {
		t.Fatalf("ACTIVE should allow entries, got %s: %s", result.DenialCode, result.Reason)
	}
}

// --- VAL-MT4-017: Daily signal cap ---

func TestDailySignalCap(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{
		MaxDailySignals: 3,
	}, specs, nil)

	now := time.Now().UTC()

	// 3 allowed.
	for i := 0; i < 3; i++ {
		req := openSignal("XAUUSD", 0.01)
		req.Direction = model.DirectionLong
		if i == 1 {
			req.Direction = model.DirectionShort
		}
		if i == 2 {
			req.Symbol = "WTI"
			specs["WTI"] = defaultSpec("WTI")
		}
		result := gate.Check(req, nil, now.Add(time.Duration(i)*time.Second))
		if !result.Allowed {
			t.Fatalf("publish %d should be allowed, got %s: %s", i+1, result.DenialCode, result.Reason)
		}
	}

	// 4th — denied.
	req := openSignal("XAUUSD", 0.01)
	result := gate.Check(req, nil, now.Add(3*time.Second))
	if result.Allowed {
		t.Fatal("publish 4 should be denied by daily cap")
	}
	if result.DenialCode != DailySignalCap {
		t.Fatalf("expected DAILY_SIGNAL_CAP, got %s", result.DenialCode)
	}
}

func TestDailySignalCapResetsNextDay(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{
		MaxDailySignals: 2,
	}, specs, nil)

	day1 := time.Date(2026, 8, 21, 10, 0, 0, 0, time.UTC)
	day2 := time.Date(2026, 8, 22, 10, 0, 0, 0, time.UTC)

	// Fill day 1 cap.
	for i := 0; i < 2; i++ {
		req := openSignal("XAUUSD", 0.01)
		if i == 1 {
			req.Direction = model.DirectionShort
		}
		result := gate.Check(req, nil, day1.Add(time.Duration(i)*time.Second))
		if !result.Allowed {
			t.Fatalf("day1 publish %d should be allowed, got %s", i+1, result.DenialCode)
		}
	}

	// Day 1 cap+1 — denied.
	req := openSignal("XAUUSD", 0.01)
	result := gate.Check(req, nil, day1.Add(10*time.Second))
	if result.Allowed {
		t.Fatal("day1 cap+1 should be denied")
	}

	// Day 2 — allowed (reset).
	result = gate.Check(req, nil, day2)
	if !result.Allowed {
		t.Fatalf("day2 publish should be allowed (reset), got %s: %s", result.DenialCode, result.Reason)
	}
}

// --- VAL-MT4-018: Reduce-only sanity ---

func TestCloseExceedsPositionClamped(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	positions := []model.Position{{
		Symbol:    "XAUUSD",
		Status:    model.PositionStatusOpen,
		Direction: model.DirectionLong,
		Lots:      0.05,
	}}
	gate := newTestGate(GateConfig{
		CloseExceedsPolicy: "clamp",
	}, specs, positions)

	// Close with 0.1 lots > position 0.05 → clamped to 0.05.
	req := closeSignal("XAUUSD", 0.1)
	result := gate.Check(req, positions, time.Now().UTC())

	if !result.Allowed {
		t.Fatalf("expected allowed with clamp, got %s: %s", result.DenialCode, result.Reason)
	}
	if result.ClampedLots == nil {
		t.Fatal("expected clamped lots")
	}
	if *result.ClampedLots != 0.05 {
		t.Fatalf("expected clamped to 0.05, got %.8f", *result.ClampedLots)
	}
	if result.Warning != CloseExceedsPosition {
		t.Fatalf("expected CLOSE_EXCEEDS_POSITION warning, got %s", result.Warning)
	}
}

func TestCloseExceedsPositionRejected(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	positions := []model.Position{{
		Symbol:    "XAUUSD",
		Status:    model.PositionStatusOpen,
		Direction: model.DirectionLong,
		Lots:      0.05,
	}}
	gate := newTestGate(GateConfig{
		CloseExceedsPolicy: "reject",
	}, specs, positions)

	req := closeSignal("XAUUSD", 0.1)
	result := gate.Check(req, positions, time.Now().UTC())

	if result.Allowed {
		t.Fatal("expected denial with reject policy")
	}
	if result.DenialCode != CloseExceedsPosition {
		t.Fatalf("expected CLOSE_EXCEEDS_POSITION, got %s", result.DenialCode)
	}
}

func TestCloseUnknownPositionDenied(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	gate := newTestGate(GateConfig{}, specs, nil) // no positions

	req := closeSignal("XAUUSD", 0.01)
	result := gate.Check(req, nil, time.Now().UTC())

	if result.Allowed {
		t.Fatal("expected denial for unknown position")
	}
	if result.DenialCode != UnknownPosition {
		t.Fatalf("expected UNKNOWN_POSITION, got %s", result.DenialCode)
	}
}

func TestCloseMatchingPositionAllowed(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	positions := []model.Position{{
		Symbol:    "XAUUSD",
		Status:    model.PositionStatusOpen,
		Direction: model.DirectionLong,
		Lots:      0.1,
	}}
	gate := newTestGate(GateConfig{}, specs, positions)

	req := closeSignal("XAUUSD", 0.1)
	result := gate.Check(req, positions, time.Now().UTC())

	if !result.Allowed {
		t.Fatalf("expected allowed close matching position, got %s: %s", result.DenialCode, result.Reason)
	}
}

// --- CLOSE-exemption regression tests (rate limit, daily cap, duplicate window) ---
//
// The gate exempts CLOSE signals from the rate-limit, daily-cap, and
// duplicate-window counters (exiting must never be blocked, and a close
// must not consume a new-entry slot). These table-driven cases prove both
// halves of the exemption: (a) a CLOSE is allowed even when the counter is
// at its limit, and (b) the CLOSE did NOT increment the counter — a
// follow-up OPEN with the same key is still denied for the same reason.
// (mt4-milestone2-fixes; code already handles this per review — tests were
// missing.)

func TestCloseExemption(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	positions := []model.Position{{
		Symbol:    "XAUUSD",
		Status:    model.PositionStatusOpen,
		Direction: model.DirectionLong,
		Lots:      0.1,
	}}
	now := time.Now().UTC()

	cases := []struct {
		name       string
		cfg        GateConfig
		setup      func(g *Gate) // fill the relevant counter to its limit via OPENs
		closeReq   model.PublishSignalRequest
		followUp   model.PublishSignalRequest // OPEN after the CLOSE — must still be denied (CLOSE didn't count)
		wantDenial DenialCode                 // expected denial for the follow-up OPEN
	}{
		{
			name: "rate_limit_CLOSE_exempt_and_not_counted",
			cfg:  GateConfig{RateLimitN: 2, RateLimitWindow: 1 * time.Minute},
			setup: func(g *Gate) {
				// Two OPENs fill the sliding window to the limit. Different
				// directions avoid the (disabled here) duplicate check.
				r1 := openSignal("XAUUSD", 0.01)
				g.Check(r1, positions, now)
				r2 := openSignal("XAUUSD", 0.01)
				r2.Direction = model.DirectionShort
				g.Check(r2, positions, now)
			},
			closeReq:   closeSignal("XAUUSD", 0.1),
			followUp:   openSignal("XAUUSD", 0.01),
			wantDenial: RateLimited,
		},
		{
			name: "daily_cap_CLOSE_exempt_and_not_counted",
			cfg:  GateConfig{MaxDailySignals: 2},
			setup: func(g *Gate) {
				r1 := openSignal("XAUUSD", 0.01)
				g.Check(r1, positions, now)
				r2 := openSignal("XAUUSD", 0.01)
				r2.Direction = model.DirectionShort
				g.Check(r2, positions, now)
			},
			closeReq:   closeSignal("XAUUSD", 0.1),
			followUp:   openSignal("XAUUSD", 0.01),
			wantDenial: DailySignalCap,
		},
		{
			name: "duplicate_window_CLOSE_exempt_and_not_recorded",
			cfg:  GateConfig{DuplicateWindow: 5 * time.Minute},
			setup: func(g *Gate) {
				// One OPEN recorded in the duplicate cache.
				g.Check(openSignal("XAUUSD", 0.01), positions, now)
			},
			closeReq:   closeSignal("XAUUSD", 0.1), // same symbol/direction/strategy within window
			followUp:   openSignal("XAUUSD", 0.01), // identical to the setup OPEN
			wantDenial: DuplicateSignal,
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			sp := &stubSpecProvider{specs: specs}
			pp := &stubPosProvider{positions: positions}
			sm := NewStateManager("", "")
			gate := NewGate(tc.cfg, sp, pp, sm)

			// Fill the relevant counter to its limit.
			tc.setup(gate)

			// (a) CLOSE must be allowed even though the limit is full.
			res := gate.Check(tc.closeReq, positions, now.Add(1*time.Second))
			if !res.Allowed {
				t.Fatalf("CLOSE should be exempt and allowed (limit full), got %s: %s",
					res.DenialCode, res.Reason)
			}

			// (b) The CLOSE must NOT have counted: a follow-up OPEN is still
			// denied for the same reason.
			res = gate.Check(tc.followUp, positions, now.Add(2*time.Second))
			if res.Allowed {
				t.Fatalf("follow-up OPEN should still be denied (%s) — CLOSE must not count",
					tc.wantDenial)
			}
			if res.DenialCode != tc.wantDenial {
				t.Fatalf("expected follow-up denial %s, got %s (%s)",
					tc.wantDenial, res.DenialCode, res.Reason)
			}
		})
	}
}

// --- State manager tests ---

func TestStateManagerEnvOverride(t *testing.T) {
	t.Parallel()
	sm := NewStateManager("HALTED", "")
	if sm.Current() != StateHalted {
		t.Fatalf("expected HALTED from env, got %s", sm.Current())
	}
}

func TestStateManagerFileOverride(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	fpath := dir + "/state.txt"
	if err := sm_writeFile(fpath, "REDUCING"); err != nil {
		t.Fatal(err)
	}
	sm := NewStateManager("", fpath)
	if sm.Current() != StateReducing {
		t.Fatalf("expected REDUCING from file, got %s", sm.Current())
	}
}

func TestStateManagerEnvOverridesFile(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	fpath := dir + "/state.txt"
	if err := sm_writeFile(fpath, "REDUCING"); err != nil {
		t.Fatal(err)
	}
	sm := NewStateManager("HALTED", fpath)
	if sm.Current() != StateHalted {
		t.Fatalf("env should override file, expected HALTED, got %s", sm.Current())
	}
}

func TestStateManagerDefaultActive(t *testing.T) {
	t.Parallel()
	sm := NewStateManager("", "")
	if sm.Current() != StateActive {
		t.Fatalf("expected ACTIVE default, got %s", sm.Current())
	}
}

func TestStateManagerSetWritesFile(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	fpath := dir + "/state.txt"
	sm := NewStateManager("", fpath)
	if err := sm.Set(StateHalted); err != nil {
		t.Fatal(err)
	}
	if sm.Current() != StateHalted {
		t.Fatalf("expected HALTED after Set, got %s", sm.Current())
	}
}

func TestStateManagerHotReload(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	fpath := dir + "/state.txt"
	sm := NewStateManager("", fpath)

	// Initially ACTIVE.
	if sm.Current() != StateActive {
		t.Fatalf("expected ACTIVE, got %s", sm.Current())
	}

	// Write HALTED to file — should be picked up without restart.
	if err := sm_writeFile(fpath, "HALTED"); err != nil {
		t.Fatal(err)
	}
	if sm.Current() != StateHalted {
		t.Fatalf("expected HALTED after hot reload, got %s", sm.Current())
	}
}

func TestStateManagerInvalidEnvFallsThrough(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	fpath := dir + "/state.txt"
	if err := sm_writeFile(fpath, "REDUCING"); err != nil {
		t.Fatal(err)
	}
	// Invalid env value should fall through to file.
	sm := NewStateManager("BOGUS", fpath)
	if sm.Current() != StateReducing {
		t.Fatalf("invalid env should fall through to file, expected REDUCING, got %s", sm.Current())
	}
}

// --- Check order / interaction tests ---

func TestTradingStateCheckedBeforeOtherRules(t *testing.T) {
	t.Parallel()
	specs := map[string]model.SymbolSpec{"XAUUSD": defaultSpec("XAUUSD")}
	sp := &stubSpecProvider{specs: specs}
	pp := &stubPosProvider{}
	sm := NewStateManager("HALTED", "")
	gate := NewGate(GateConfig{
		MaxNotionalPerSymbol: 1.0, // would also deny
		RateLimitN:          1,
		RateLimitWindow:     1 * time.Minute,
	}, sp, pp, sm)

	// Entry under HALTED — should get TradingHalted, not LotExceedsCap.
	req := openSignal("XAUUSD", 100.0)
	result := gate.Check(req, nil, time.Now().UTC())
	if result.DenialCode != TradingHalted {
		t.Fatalf("expected TRADING_HALTED (checked first), got %s", result.DenialCode)
	}
}

func TestAllChecksDisabledAllowsEverything(t *testing.T) {
	t.Parallel()
	gate := newTestGate(GateConfig{}, nil, nil)

	req := openSignal("XAUUSD", 999.0)
	result := gate.Check(req, nil, time.Now().UTC())
	if !result.Allowed {
		t.Fatalf("with all checks disabled, should be allowed, got %s: %s", result.DenialCode, result.Reason)
	}
}

// --- Helper for state file tests ---

func sm_writeFile(path, content string) error {
	return os.WriteFile(path, []byte(content), 0o644)
}
