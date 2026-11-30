package riskgate

// DenialCode is a machine-readable enum value returned when the risk gate
// denies a publish. It is always accompanied by a human-readable reason and
// a correlation id in the HTTP response.
// (architecture B1, validation contract VAL-MT4-001..008, 017, 018).
type DenialCode string

const (
	// DenialNone is the zero value — no denial occurred.
	DenialNone DenialCode = ""

	// LotExceedsCap: the signal's notional exceeds the per-symbol cap
	// derived from the symbol spec or the configured max notional.
	LotExceedsCap DenialCode = "LOT_EXCEEDS_CAP"

	// LotPrecisionClamped: the signal's lot was clamped to the symbol's
	// lot step. This is a warning, not a denial — the signal is accepted
	// with the clamped value.
	LotPrecisionClamped DenialCode = "LOT_PRECISION_CLAMPED"

	// DuplicateSignal: the same signal (symbol + direction + strategy)
	// was published within the duplicate window.
	DuplicateSignal DenialCode = "DUPLICATE_SIGNAL"

	// RateLimited: the publish rate limit (N per window) was exceeded.
	RateLimited DenialCode = "RATE_LIMITED"

	// TradingHalted: TradingState is HALTED — new entries denied, closes only.
	TradingHalted DenialCode = "TRADING_HALTED"

	// TradingReducing: TradingState is REDUCING — new entries denied,
	// closes and exposure-reducing orders allowed.
	TradingReducing DenialCode = "TRADING_REDUCING"

	// DailySignalCap: the max-daily-signals cap was exceeded.
	DailySignalCap DenialCode = "DAILY_SIGNAL_CAP"

	// CloseExceedsPosition: a CLOSE signal's size exceeds the open
	// position's size (clamped or rejected per policy).
	CloseExceedsPosition DenialCode = "CLOSE_EXCEEDS_POSITION"

	// UnknownPosition: a CLOSE signal references a position that does
	// not exist (no open position for this symbol/direction).
	UnknownPosition DenialCode = "UNKNOWN_POSITION"

	// CooldownActive: re-entry blocked — a same-symbol-direction position
	// stopped out within the EA_LOSS_COOLDOWN window (chop guard).
	CooldownActive DenialCode = "COOLDOWN_ACTIVE"
)

// IsDenial returns true for codes that represent a hard denial (signal rejected).
// LotPrecisionClamped is a warning, not a denial.
func (c DenialCode) IsDenial() bool {
	switch c {
	case LotPrecisionClamped, DenialNone:
		return false
	default:
		return true
	}
}
