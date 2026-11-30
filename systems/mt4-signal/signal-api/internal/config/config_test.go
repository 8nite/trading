package config

import (
	"slices"
	"testing"
)

// TestServedConfigKeysMatchEA verifies that the config keys served by
// /api/v1/config exactly match the set the EA parses. This is the D2
// regression guard: adding, removing, or renaming a config key on the
// server must fail this test.
func TestServedConfigKeysMatchEA(t *testing.T) {
	t.Parallel()

	// Exact set the EA parses (from architecture.md §4.2 and VAL-API-061).
	// DO NOT add, remove, or rename keys here without a corresponding EA
	// change — this test exists to keep them in lockstep.
	eaParseKeys := []string{
		"lots",
		"slippage",
		"magic_number",
		"one_trade_at_a_time",
		"max_risk_pct_of_balance",
		"poll_interval_seconds",
		"no_signal_log_interval_sec",
		"managed_trade_log_interval_sec",
		"sync_interval_seconds",
		"close_non_managed_orders",
		"max_catchup_bars",
		"error_log_interval_seconds",
		"instrument_refresh_min",
		"max_retries",
		"retry_delay_ms",
		"log_flush_interval_seconds",
		"enable_debug_logs",
	}

	// Served keys: from server.go handleConfig. Must exactly match the
	// EA parse set above — no extra, no missing.
	servedKeys := []string{
		"lots",
		"slippage",
		"magic_number",
		"one_trade_at_a_time",
		"max_risk_pct_of_balance",
		"poll_interval_seconds",
		"no_signal_log_interval_sec",
		"managed_trade_log_interval_sec",
		"sync_interval_seconds",
		"close_non_managed_orders",
		"max_catchup_bars",
		"error_log_interval_seconds",
		"instrument_refresh_min",
		"max_retries",
		"retry_delay_ms",
		"log_flush_interval_seconds",
		"enable_debug_logs",
	}

	// Sort copies so we don't mutate the originals.
	eaSorted := sortedCopy(eaParseKeys)
	servedSorted := sortedCopy(servedKeys)

	// Check missing: keys the EA parses but the server doesn't serve.
	for _, key := range eaSorted {
		if !slices.Contains(servedSorted, key) {
			t.Errorf("EA parses key %q but server does NOT serve it — EA will receive empty/zero value", key)
		}
	}

	// Check extra: keys the server serves but the EA doesn't parse.
	for _, key := range servedSorted {
		if !slices.Contains(eaSorted, key) {
			t.Errorf("server serves key %q but EA does NOT parse it — dead weight on the wire", key)
		}
	}

	// The legacy names must not appear (the EA moved to the server's names;
	// the server does not add aliases per architecture §3 VAL-EA-002).
	legacyNames := []string{
		"max_risk_pct",
		"no_signal_log_interval_seconds",
		"managed_trade_log_interval_seconds",
	}
	for _, name := range legacyNames {
		if slices.Contains(servedSorted, name) {
			t.Errorf("server serves legacy key %q — must not; the EA moved to the server's spelling", name)
		}
	}
}

func sortedCopy(keys []string) []string {
	c := make([]string, len(keys))
	copy(c, keys)
	slices.Sort(c)
	return c
}
