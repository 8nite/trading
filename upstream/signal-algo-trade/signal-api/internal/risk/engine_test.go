package risk

import (
	"strings"
	"testing"
	"time"

	"signal-api/internal/model"
)

func floatPtr(v float64) *float64 { return &v }

func TestCheckMaxPositionsPerSymbol(t *testing.T) {
	engine := NewEngine(1, 0, 0)

	req := model.PublishSignalRequest{
		Symbol:     "XAUUSD",
		EntryPrice: floatPtr(3000.0),
	}

	// No open positions → allowed
	now := time.Now().UTC()
	result := engine.Check(req, nil, nil, now)
	if !result.Allowed {
		t.Fatalf("expected allowed with no positions, got: %s", result.Reason)
	}

	// One open position → denied
	activePositions := []model.Position{{
		Symbol: "XAUUSD",
		Status: model.PositionStatusOpen,
	}}
	result = engine.Check(req, activePositions, nil, now)
	if result.Allowed {
		t.Fatal("expected denied with 1 open position and limit=1")
	}
	if !strings.Contains(result.Reason, "max_positions_per_symbol") {
		t.Fatalf("reason should mention max_positions_per_symbol, got: %s", result.Reason)
	}

	// Closed position → allowed
	closedPositions := []model.Position{{
		Symbol: "XAUUSD",
		Status: model.PositionStatusClosed,
	}}
	result = engine.Check(req, closedPositions, nil, now)
	if !result.Allowed {
		t.Fatalf("expected allowed with closed position, got: %s", result.Reason)
	}

	// Different symbol → allowed
	otherSymbol := []model.Position{{
		Symbol: "WTI",
		Status: model.PositionStatusOpen,
	}}
	result = engine.Check(req, otherSymbol, nil, now)
	if !result.Allowed {
		t.Fatalf("expected allowed with different symbol, got: %s", result.Reason)
	}

	// Other lane → allowed (quarantine and live lanes are independent)
	otherLane := []model.Position{{
		Symbol:     "XAUUSD",
		Status:     model.PositionStatusOpen,
		Quarantine: true,
	}}
	result = engine.Check(req, otherLane, nil, now)
	if !result.Allowed {
		t.Fatalf("expected allowed with only other-lane open, got: %s", result.Reason)
	}

	// Same lane → denied
	req.Quarantine = true
	result = engine.Check(req, otherLane, nil, now)
	if result.Allowed {
		t.Fatal("expected denied with same-lane open at limit=1")
	}
}

func TestCheckMaxPositionsCloseExempt(t *testing.T) {
	// Regression test: CLOSE signals must never be blocked by
	// max_positions_per_symbol. A CLOSE at max positions must be allowed
	// so a losing position can always be exited (mirrors the
	// MinSignalInterval CLOSE exemption).
	engine := NewEngine(1, 0, 0)

	closeReq := model.PublishSignalRequest{
		Symbol:     "XAUUSD",
		Action:     model.SignalActionClose,
		EntryPrice: floatPtr(3000.0),
	}
	openReq := model.PublishSignalRequest{
		Symbol:     "XAUUSD",
		Action:     model.SignalActionOpen,
		EntryPrice: floatPtr(3000.0),
	}

	// At max positions (1 open, limit 1): OPEN denied, CLOSE allowed.
	atMax := []model.Position{{
		Symbol: "XAUUSD",
		Status: model.PositionStatusOpen,
	}}
	now := time.Now().UTC()

	// OPEN at max → denied (sanity check the setup)
	openResult := engine.Check(openReq, atMax, nil, now)
	if openResult.Allowed {
		t.Fatal("expected OPEN denied at max positions")
	}
	if !strings.Contains(openResult.Reason, "max_positions_per_symbol") {
		t.Fatalf("OPEN reason should mention max_positions_per_symbol, got: %s", openResult.Reason)
	}

	// CLOSE at max → allowed (the regression fix)
	closeResult := engine.Check(closeReq, atMax, nil, now)
	if !closeResult.Allowed {
		t.Fatalf("expected CLOSE allowed at max positions, got denied: %s", closeResult.Reason)
	}

	// Also verify CLOSE is allowed even when well over the limit.
	overMax := []model.Position{
		{Symbol: "XAUUSD", Status: model.PositionStatusOpen},
		{Symbol: "XAUUSD", Status: model.PositionStatusOpen},
		{Symbol: "XAUUSD", Status: model.PositionStatusOpen},
	}
	closeResult = engine.Check(closeReq, overMax, nil, now)
	if !closeResult.Allowed {
		t.Fatalf("expected CLOSE allowed when over max positions, got denied: %s", closeResult.Reason)
	}
}

func TestCheckMinSignalInterval(t *testing.T) {
	engine := NewEngine(0, 5*time.Minute, 0)

	req := model.PublishSignalRequest{
		Symbol:     "XAUUSD",
		EntryPrice: floatPtr(3000.0),
	}

	now := time.Now().UTC()

	// No last signal → allowed
	result := engine.Check(req, nil, nil, now)
	if !result.Allowed {
		t.Fatalf("expected allowed with no last signal, got: %s", result.Reason)
	}

	// Recent signal → denied
	recent := now.Add(-2 * time.Minute)
	result = engine.Check(req, nil, &recent, now)
	if result.Allowed {
		t.Fatal("expected denied with recent signal")
	}
	if !strings.Contains(result.Reason, "min_signal_interval") {
		t.Fatalf("reason should mention min_signal_interval, got: %s", result.Reason)
	}

	// Old signal → allowed
	old := now.Add(-10 * time.Minute)
	result = engine.Check(req, nil, &old, now)
	if !result.Allowed {
		t.Fatalf("expected allowed with old signal, got: %s", result.Reason)
	}
}

func TestCheckInvalidEntryPrice(t *testing.T) {
	engine := NewEngine(0, 0, 100000.0) // MaxNotional triggers entry price validation

	now := time.Now().UTC()

	// Valid price → allowed
	req := model.PublishSignalRequest{
		Symbol:     "XAUUSD",
		EntryPrice: floatPtr(3000.0),
	}
	result := engine.Check(req, nil, nil, now)
	if !result.Allowed {
		t.Fatalf("expected allowed with valid price, got: %s", result.Reason)
	}

	// Zero price → denied
	zero := 0.0
	req.EntryPrice = &zero
	result = engine.Check(req, nil, nil, now)
	if result.Allowed {
		t.Fatal("expected denied with zero price")
	}

	// Negative price → denied
	neg := -100.0
	req.EntryPrice = &neg
	result = engine.Check(req, nil, nil, now)
	if result.Allowed {
		t.Fatal("expected denied with negative price")
	}
}

func TestCheckAllDisabled(t *testing.T) {
	engine := NewEngine(0, 0, 0)

	req := model.PublishSignalRequest{
		Symbol:     "XAUUSD",
		EntryPrice: floatPtr(3000.0),
	}

	positions := []model.Position{{
		Symbol: "XAUUSD",
		Status: model.PositionStatusOpen,
	}, {
		Symbol: "XAUUSD",
		Status: model.PositionStatusOpen,
	}}

	recent := time.Now().UTC().Add(-1 * time.Second)
	now := time.Now().UTC()

	result := engine.Check(req, positions, &recent, now)
	if !result.Allowed {
		t.Fatalf("expected allowed with all checks disabled, got: %s", result.Reason)
	}
}
