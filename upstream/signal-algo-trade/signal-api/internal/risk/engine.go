package risk

import (
	"fmt"
	"math"
	"strings"
	"time"

	"signal-api/internal/model"
)

// Engine performs pre-trade risk checks before signals are published.
// It is designed to be called between signal generation and publication.
//
// All checks are configurable; zero/disabled values skip the check entirely.
// The engine is stateless — it queries the store for current positions each time.

type Engine struct {
	MaxPositionsPerSymbol   int
	MinSignalInterval       time.Duration
	MaxNotionalPerSymbol    float64 // 0 = disabled
	MaxDailyLoss            float64 // 0 = disabled, not yet implemented
	MaxConsecutiveLosses    int     // 0 = disabled, not yet implemented
}

// CheckResult is returned by Check().
type CheckResult struct {
	Allowed bool
	Reason  string // human-readable skip reason when Allowed=false
}

// Check evaluates a candidate signal against pre-trade risk rules.
// It requires access to active positions to enforce MaxPositionsPerSymbol
// and to recent signals to enforce MinSignalInterval.
//
// Parameters:
//   - req: the signal request about to be published
//   - activePositions: currently OPEN positions for the signal's symbol
//   - lastSignalTime: the signal_time of the most recent published signal for this symbol
//   - currentTime: the "now" reference for interval checks
func (e *Engine) Check(req model.PublishSignalRequest, activePositions []model.Position, lastSignalTime *time.Time, currentTime time.Time) CheckResult {
	// CLOSE signals are never refused by max_positions_per_symbol: exiting
	// a position must always be allowed. A CLOSE blocked here would trap a
	// losing position (mirrors the MinSignalInterval CLOSE exemption below).
	if e.MaxPositionsPerSymbol > 0 && req.Action != model.SignalActionClose {
		openCount := 0
		for _, pos := range activePositions {
			// Per-lane cap: quarantine opens must not block live entries
			// (and vice versa) — lanes are independent by design. Each lane
			// still holds at most MaxPositionsPerSymbol per symbol.
			if pos.Status == model.PositionStatusOpen &&
				strings.EqualFold(pos.Symbol, req.Symbol) &&
				pos.Quarantine == req.Quarantine {
				openCount++
			}
		}
		if openCount >= e.MaxPositionsPerSymbol {
			return CheckResult{
				Allowed: false,
				Reason:  fmt.Sprintf("max_positions_per_symbol: %d open in lane (limit %d)", openCount, e.MaxPositionsPerSymbol),
			}
		}
	}

	// CLOSE signals are never refused by min_signal_interval: exiting a
	// losing position must always be allowed. A CLOSE blocked here would
	// trap a losing position.
	if e.MinSignalInterval > 0 && lastSignalTime != nil && req.Action != model.SignalActionClose {
		elapsed := currentTime.Sub(*lastSignalTime)
		if elapsed < e.MinSignalInterval {
			return CheckResult{
				Allowed: false,
				Reason:  fmt.Sprintf("min_signal_interval: %.0fs since last signal (limit %s)", elapsed.Seconds(), e.MinSignalInterval),
			}
		}
	}

	if e.MaxNotionalPerSymbol > 0 && req.EntryPrice != nil {
		// Notional is computed from the signal's entry price and a default lot size.
		// Real notional requires lot size, which comes from executor config.
		// For now, we check entry price is sane and skip notional until we have lots context.
		if *req.EntryPrice <= 0 || math.IsNaN(*req.EntryPrice) || math.IsInf(*req.EntryPrice, 0) {
			return CheckResult{
				Allowed: false,
				Reason:  "entry_price is invalid (zero, NaN, or Infinity)",
			}
		}
	}

	return CheckResult{Allowed: true}
}

// NewEngine creates a risk engine with the given limits. Zero values disable the check.
func NewEngine(maxPositionsPerSymbol int, minSignalInterval time.Duration, maxNotionalPerSymbol float64) *Engine {
	return &Engine{
		MaxPositionsPerSymbol: maxPositionsPerSymbol,
		MinSignalInterval:     minSignalInterval,
		MaxNotionalPerSymbol:  maxNotionalPerSymbol,
	}
}
