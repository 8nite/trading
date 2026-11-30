package riskgate

import (
	"os"
	"strings"
	"sync"
	"time"
)

// TradingState is the nautilus-style kill-switch state machine.
// ACTIVE   — normal operation.
// REDUCING — new entries denied; closes AND exposure-reducing orders allowed.
// HALTED   — closes only; new entries and exposure-increasing orders denied.
type TradingState string

const (
	StateActive  TradingState = "ACTIVE"
	StateReducing TradingState = "REDUCING"
	StateHalted  TradingState = "HALTED"
)

// IsValid returns true if s is a recognized TradingState.
func (s TradingState) IsValid() bool {
	return s == StateActive || s == StateReducing || s == StateHalted
}

// DeniesNewEntries returns true if this state denies new-entry signals.
// Both REDUCING and HALTED deny new entries; ACTIVE allows them.
func (s TradingState) DeniesNewEntries() bool {
	return s == StateReducing || s == StateHalted
}

// AllowsClose returns true if close/flatten signals are allowed in this state.
// All states allow closes (even HALTED allows closes-only).
func (s TradingState) AllowsClose() bool {
	return true
}

// AllowsExposureReduce returns true if exposure-reducing orders (e.g. partial
// reduces of open positions) are allowed. REDUCING and ACTIVE allow them;
// HALTED allows closes only (full flatten), not partial reduces.
func (s TradingState) AllowsExposureReduce() bool {
	return s == StateActive || s == StateReducing
}

// StateManager manages the TradingState, supporting override via env var
// (highest priority), override file, and default ACTIVE. The file is re-read
// on every call to Current() so operators can flip state without restart.
type StateManager struct {
	envOverride string // TRADING_STATE env value, highest priority
	filePath    string // TRADING_STATE_FILE path, re-read each call
	mu         sync.Mutex
	cached     TradingState
	cacheTime  time.Time
}

// NewStateManager creates a state manager. envOverride is the raw env value
// (may be empty); filePath is the override file path (may be empty).
func NewStateManager(envOverride, filePath string) *StateManager {
	return &StateManager{
		envOverride: strings.TrimSpace(strings.ToUpper(envOverride)),
		filePath:   strings.TrimSpace(filePath),
	}
}

// Current returns the effective TradingState. Priority:
//  1. envOverride (if set and valid)
//  2. override file (if set and valid)
//  3. ACTIVE (default)
func (sm *StateManager) Current() TradingState {
	// Env override always wins.
	if sm.envOverride != "" {
		s := TradingState(sm.envOverride)
		if s.IsValid() {
			return s
		}
	}

	// Read the override file (hot-reloadable).
	if sm.filePath != "" {
		data, err := os.ReadFile(sm.filePath)
		if err == nil {
			s := TradingState(strings.TrimSpace(strings.ToUpper(string(data))))
			if s.IsValid() {
				return s
			}
		}
	}

	return StateActive
}

// Set writes the state to the override file (if configured). If no file path
// is set, this is a no-op (env override cannot be changed at runtime).
func (sm *StateManager) Set(s TradingState) error {
	if !s.IsValid() {
		return ErrInvalidState
	}
	if sm.filePath == "" {
		return nil
	}
	return os.WriteFile(sm.filePath, []byte(string(s)), 0o644)
}
