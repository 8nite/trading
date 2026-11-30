package riskgate

import (
	"errors"
	"fmt"
	"math"
	"strings"
	"sync"
	"time"

	"signal-api/internal/model"
)

var ErrInvalidState = errors.New("invalid trading state")

// SymbolSpecProvider provides contract specs for symbols.
type SymbolSpecProvider interface {
	GetSymbolSpec(symbol string) (model.SymbolSpec, bool)
}

// PositionProvider provides current open positions.
type PositionProvider interface {
	GetPositions(consumerID string) []model.Position
}

// GateConfig holds all configurable thresholds for the risk gate.
// Zero values disable the corresponding check.
type GateConfig struct {
	// MaxNotionalPerSymbol is the per-symbol notional cap. 0 = derive from
	// symbol spec (max_lot * notional_per_lot) or skip if no spec.
	MaxNotionalPerSymbol float64

	// MaxDailySignals is the maximum number of signals allowed per day.
	// 0 = disabled.
	MaxDailySignals int

	// DuplicateWindow is the time window for duplicate-signal rejection.
	// 0 = disabled.
	DuplicateWindow time.Duration

	// RateLimitN is the max publishes allowed in RateLimitWindow.
	// 0 = disabled.
	RateLimitN int

	// RateLimitWindow is the sliding window for rate limiting.
	RateLimitWindow time.Duration

	// LotPrecisionPolicy: "clamp" (default) clamps to lot step,
	// "reject" denies with LotPrecisionClamped code.
	LotPrecisionPolicy string

	// CloseExceedsPolicy: "clamp" (default) clamps to position size,
	// "reject" denies with CloseExceedsPosition code.
	CloseExceedsPolicy string
}

// Gate is the deterministic pre-trade risk gate. It is safe for concurrent use.
// When RISK_GATE_ENABLED is off, the gate is not invoked — zero behavior change.
type Gate struct {
	cfg          GateConfig
	specProvider SymbolSpecProvider
	posProvider  PositionProvider
	state        *StateManager

	mu             sync.Mutex
	rateWindow     []time.Time
	dailyCount     int
	dailyDate      string // YYYY-MM-DD (UTC)
	duplicateCache map[string]time.Time
}

// NewGate creates a risk gate with the given config and providers.
func NewGate(cfg GateConfig, specProvider SymbolSpecProvider, posProvider PositionProvider, state *StateManager) *Gate {
	if cfg.LotPrecisionPolicy == "" {
		cfg.LotPrecisionPolicy = "clamp"
	}
	if cfg.CloseExceedsPolicy == "" {
		cfg.CloseExceedsPolicy = "clamp"
	}
	return &Gate{
		cfg:          cfg,
		specProvider: specProvider,
		posProvider:  posProvider,
		state:        state,
		duplicateCache: make(map[string]time.Time),
	}
}

// State returns the state manager (for healthz surfacing).
func (g *Gate) State() *StateManager {
	return g.state
}

// CheckResult is the outcome of a gate check.
type CheckResult struct {
	Allowed       bool
	DenialCode    DenialCode // empty if allowed (or warning only)
	Reason        string     // human-readable
	ClampedLots   *float64   // non-nil if lot was clamped (precision or close-size)
	Warning       DenialCode // non-empty if signal accepted with a warning (e.g. precision clamp)
	CorrelationID string
}

// Check evaluates a candidate signal against all risk-gate rules.
// It is called on the publish path (POST /api/v1/signals) and on the
// ingest-generated signal path, only when RISK_GATE_ENABLED is on.
//
// Parameters:
//   - req: the signal request about to be published
//   - positions: currently OPEN positions (for reduce-only sanity)
//   - now: the current time (for rate/daily/duplicate windows)
func (g *Gate) Check(req model.PublishSignalRequest, positions []model.Position, now time.Time) CheckResult {
	correlationID := buildCorrelationID(now)
	result := CheckResult{CorrelationID: correlationID}

	// 1. TradingState check
	state := g.state.Current()
	if state.DeniesNewEntries() && req.Action != model.SignalActionClose {
		code := TradingHalted
		if state == StateReducing {
			code = TradingReducing
		}
		result.Allowed = false
		result.DenialCode = code
		result.Reason = fmt.Sprintf("trading_state %s: new entries denied", state)
		return result
	}
	// HALTED allows closes only — partial reduces (exposure-reducing but not
	// full close) are denied under HALTED. We approximate: CLOSE action is
	// always allowed; non-CLOSE under HALTED was already denied above.
	// A partial-reduce would need a distinct action type; for now CLOSE
	// covers flatten/close and is allowed in all states.

	// 2. Rate limit check (CLOSE signals exempt — exiting must never be blocked)
	if g.cfg.RateLimitN > 0 && g.cfg.RateLimitWindow > 0 && req.Action != model.SignalActionClose {
		if denied := g.checkRateLimit(now, correlationID, &result); denied {
			return result
		}
	}

	// 3. Daily signal cap check (CLOSE signals exempt)
	if g.cfg.MaxDailySignals > 0 && req.Action != model.SignalActionClose {
		if denied := g.checkDailyCap(now, correlationID, &result); denied {
			return result
		}
	}

	// 4. Duplicate-signal window check (CLOSE signals exempt)
	if g.cfg.DuplicateWindow > 0 && req.Action != model.SignalActionClose {
		if denied := g.checkDuplicate(req, now, correlationID, &result); denied {
			return result
		}
	}

	// 5. Notional cap check (for OPEN signals with lots)
	if req.Action == model.SignalActionOpen && req.SuggestedLots != nil && *req.SuggestedLots > 0 {
		if denied := g.checkNotional(req, correlationID, &result); denied {
			return result
		}
	}

	// 6. Lot precision clamping (for OPEN signals with lots and a spec)
	if req.Action == model.SignalActionOpen && req.SuggestedLots != nil && *req.SuggestedLots > 0 {
		if denied := g.checkPrecision(req, correlationID, &result); denied {
			return result
		}
	}

	// 7. Reduce-only sanity (for CLOSE signals)
	if req.Action == model.SignalActionClose {
		g.checkReduceOnly(req, positions, correlationID, &result)
		if result.DenialCode.IsDenial() {
			return result
		}
	}

	// All checks passed (or only warnings). Record the publish for
	// rate/daily/duplicate tracking.
	g.recordPublish(req, now)

	result.Allowed = true
	return result
}

// checkRateLimit enforces N publishes per sliding window.
func (g *Gate) checkRateLimit(now time.Time, cid string, result *CheckResult) bool {
	g.mu.Lock()
	defer g.mu.Unlock()

	cutoff := now.Add(-g.cfg.RateLimitWindow)
	// Trim old entries.
	write := 0
	for _, t := range g.rateWindow {
		if t.After(cutoff) {
			g.rateWindow[write] = t
			write++
		}
	}
	g.rateWindow = g.rateWindow[:write]

	if len(g.rateWindow) >= g.cfg.RateLimitN {
		result.Allowed = false
		result.DenialCode = RateLimited
		result.Reason = fmt.Sprintf("rate_limit: %d publishes in %s (limit %d)", len(g.rateWindow), g.cfg.RateLimitWindow, g.cfg.RateLimitN)
		return true
	}
	return false
}

// checkDailyCap enforces max signals per UTC day.
func (g *Gate) checkDailyCap(now time.Time, cid string, result *CheckResult) bool {
	g.mu.Lock()
	defer g.mu.Unlock()

	today := now.UTC().Format("2006-01-02")
	if g.dailyDate != today {
		g.dailyDate = today
		g.dailyCount = 0
	}

	if g.dailyCount >= g.cfg.MaxDailySignals {
		result.Allowed = false
		result.DenialCode = DailySignalCap
		result.Reason = fmt.Sprintf("daily_signal_cap: %d signals today (limit %d), resets at UTC midnight", g.dailyCount, g.cfg.MaxDailySignals)
		return true
	}
	return false
}

// checkDuplicate enforces the duplicate-signal window.
// Key: symbol|direction|strategyID
func (g *Gate) checkDuplicate(req model.PublishSignalRequest, now time.Time, cid string, result *CheckResult) bool {
	g.mu.Lock()
	defer g.mu.Unlock()

	key := duplicateKey(req)
	if lastPub, ok := g.duplicateCache[key]; ok {
		elapsed := now.Sub(lastPub)
		if elapsed < g.cfg.DuplicateWindow {
			result.Allowed = false
			result.DenialCode = DuplicateSignal
			result.Reason = fmt.Sprintf("duplicate_signal: same symbol/direction/strategy published %.0fs ago (window %s)", elapsed.Seconds(), g.cfg.DuplicateWindow)
			return true
		}
		// Window expired — clean up old entry.
		delete(g.duplicateCache, key)
	}
	return false
}

// checkNotional verifies the signal's notional does not exceed the per-symbol cap.
func (g *Gate) checkNotional(req model.PublishSignalRequest, cid string, result *CheckResult) bool {
	if req.EntryPrice == nil || *req.EntryPrice <= 0 {
		return false
	}
	lots := *req.SuggestedLots
	entry := *req.EntryPrice

	// Compute notional.
	notional := computeNotional(lots, entry, g.specProvider, req.Symbol)

	// Determine the cap.
	cap := g.cfg.MaxNotionalPerSymbol
	if cap <= 0 {
		// Derive from symbol spec: max_lot * notional_per_lot.
		if spec, ok := g.specProvider.GetSymbolSpec(req.Symbol); ok && spec.MaxLot > 0 {
			maxNotional := computeNotional(spec.MaxLot, entry, g.specProvider, req.Symbol)
			cap = maxNotional
		}
	}

	if cap <= 0 {
		return false // no cap configured or derivable
	}

	if notional > cap {
		result.Allowed = false
		result.DenialCode = LotExceedsCap
		result.Reason = fmt.Sprintf("lot_exceeds_cap: notional %.2f (lots=%.4f entry=%.2f) exceeds cap %.2f for %s", notional, lots, entry, cap, req.Symbol)
		return true
	}
	return false
}

// checkPrecision clamps the signal's lot to the symbol's lot step.
// If policy is "reject", denies with LotPrecisionClamped. If "clamp",
// modifies result.ClampedLots and sets a warning. Returns true if denied.
func (g *Gate) checkPrecision(req model.PublishSignalRequest, cid string, result *CheckResult) bool {
	spec, ok := g.specProvider.GetSymbolSpec(req.Symbol)
	if !ok || spec.LotStep <= 0 {
		return false
	}

	lots := *req.SuggestedLots
	clamped := clampToLotStep(lots, spec.MinLot, spec.LotStep)

	if clamped != lots {
		if g.cfg.LotPrecisionPolicy == "reject" {
			result.Allowed = false
			result.DenialCode = LotPrecisionClamped
			result.Reason = fmt.Sprintf("lot_precision: %.4f is not a multiple of lot_step %.4f for %s (policy=reject)", lots, spec.LotStep, req.Symbol)
			return true
		}
		// Clamp policy — accept with warning.
		result.ClampedLots = &clamped
		result.Warning = LotPrecisionClamped
	}
	return false
}

// checkReduceOnly validates CLOSE signals against open positions.
func (g *Gate) checkReduceOnly(req model.PublishSignalRequest, positions []model.Position, cid string, result *CheckResult) {
	// Find an open position matching this symbol.
	var openPos *model.Position
	for i := range positions {
		p := &positions[i]
		if p.Status == model.PositionStatusOpen && strings.EqualFold(p.Symbol, req.Symbol) {
			openPos = p
			break
		}
	}

	if openPos == nil {
		result.Allowed = false
		result.DenialCode = UnknownPosition
		result.Reason = fmt.Sprintf("unknown_position: no open position for %s to close", req.Symbol)
		return
	}

	// If the close signal specifies lots and it exceeds the open position's lots,
	// clamp or reject per policy.
	if req.SuggestedLots != nil && *req.SuggestedLots > 0 && openPos.Lots > 0 {
		if *req.SuggestedLots > openPos.Lots {
			if g.cfg.CloseExceedsPolicy == "reject" {
				result.Allowed = false
				result.DenialCode = CloseExceedsPosition
				result.Reason = fmt.Sprintf("close_exceeds_position: close lots %.4f exceeds open position lots %.4f for %s (policy=reject)", *req.SuggestedLots, openPos.Lots, req.Symbol)
				return
			}
			// Clamp to open position size.
			clamped := openPos.Lots
			result.ClampedLots = &clamped
			result.Warning = CloseExceedsPosition
		}
	}
}

// recordPublish updates internal counters after a successful publish.
// CLOSE signals do not count toward rate/daily/duplicate limits.
func (g *Gate) recordPublish(req model.PublishSignalRequest, now time.Time) {
	if req.Action == model.SignalActionClose {
		return
	}

	g.mu.Lock()
	defer g.mu.Unlock()

	// Rate limiter.
	if g.cfg.RateLimitN > 0 && g.cfg.RateLimitWindow > 0 {
		g.rateWindow = append(g.rateWindow, now)
	}

	// Daily cap.
	if g.cfg.MaxDailySignals > 0 {
		today := now.UTC().Format("2006-01-02")
		if g.dailyDate != today {
			g.dailyDate = today
			g.dailyCount = 0
		}
		g.dailyCount++
	}

	// Duplicate cache.
	if g.cfg.DuplicateWindow > 0 {
		key := duplicateKey(req)
		g.duplicateCache[key] = now
		// Prune expired entries.
		cutoff := now.Add(-g.cfg.DuplicateWindow)
		for k, t := range g.duplicateCache {
			if t.Before(cutoff) {
				delete(g.duplicateCache, k)
			}
		}
	}
}

// --- helpers ---

func duplicateKey(req model.PublishSignalRequest) string {
	return strings.ToUpper(req.Symbol) + "|" + string(req.Direction) + "|" + strings.TrimSpace(req.StrategyID)
}

func computeNotional(lots, entry float64, specProvider SymbolSpecProvider, symbol string) float64 {
	// If we have a symbol spec with tick_size and tick_value, compute the
	// actual notional: lots * (entry / tick_size) * tick_value.
	// This encodes the contract size via the tick value.
	if spec, ok := specProvider.GetSymbolSpec(symbol); ok && spec.TickSize > 0 && spec.TickValue > 0 {
		return lots * (entry / spec.TickSize) * spec.TickValue
	}
	// Fallback: simple lots * entry_price.
	return lots * entry
}

func clampToLotStep(lots, minLot, lotStep float64) float64 {
	if lotStep <= 0 {
		return lots
	}
	// Round down to the nearest lot_step multiple, at or above minLot.
	if minLot <= 0 {
		minLot = lotStep
	}
	if lots < minLot {
		return minLot
	}
	steps := math.Floor((lots-minLot)/lotStep + 1e-9)
	clamped := minLot + steps*lotStep
	// 8dp precision, strip FP noise.
	return math.Round(clamped*1e8) / 1e8
}

func buildCorrelationID(now time.Time) string {
	return fmt.Sprintf("gate_%s", now.UTC().Format("20060102T150405.000000"))
}
