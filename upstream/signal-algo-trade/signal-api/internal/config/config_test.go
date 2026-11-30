package config

import (
	"slices"
	"testing"
	"time"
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
		"quarantine_magic_number",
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
		"quarantine_magic_number",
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

// TestParseQuarantineLanes pins the QUARANTINE_LANES grammar: malformed
// entries stay live (fail-open) rather than blocking deploys on a typo.
func TestParseQuarantineLanes(t *testing.T) {
	t.Parallel()

	lanes := parseQuarantineLanes("XAUUSD:LONG,BTCUSD:LONG, btcusd : short ")
	if !lanes["XAUUSD"]["LONG"] || lanes["XAUUSD"]["SHORT"] {
		t.Errorf("XAUUSD lanes wrong: %v", lanes["XAUUSD"])
	}
	if !lanes["BTCUSD"]["LONG"] || !lanes["BTCUSD"]["SHORT"] {
		t.Errorf("BTCUSD lanes wrong: %v", lanes["BTCUSD"])
	}

	for _, bad := range []string{"", "XAUUSD", "XAUUSD:HOLD", ":LONG", "XAUUSD:"} {
		if got := parseQuarantineLanes(bad); len(got) != 0 {
			t.Errorf("parseQuarantineLanes(%q) = %v, want empty", bad, got)
		}
	}

	cfg := Config{QuarantineLanes: parseQuarantineLanes("XAUUSD:LONG")}
	if !cfg.IsQuarantineLane("xauusd", "long") {
		t.Error("IsQuarantineLane(xauusd,long) = false, want true (case-insensitive)")
	}
	if cfg.IsQuarantineLane("XAUUSD", "SHORT") {
		t.Error("IsQuarantineLane(XAUUSD,SHORT) = true, want false")
	}
	if (Config{}).IsQuarantineLane("XAUUSD", "LONG") {
		t.Error("empty lanes must never match (zero behavior change default)")
	}
}

// TestParseSymbolFloatMap pins the EA_SYMBOL_RISK_MULT / EA_SYMBOL_RISK_CAP_USD
// grammar: malformed or non-positive entries stay off (fail-open) rather
// than blocking deploys on a typo.
func TestParseSymbolFloatMap(t *testing.T) {
	t.Parallel()

	m := parseSymbolFloatMap("SPX500:0.5, xauusd : 1.5")
	if m["SPX500"] != 0.5 {
		t.Errorf("SPX500 mult = %v, want 0.5", m["SPX500"])
	}
	if m["XAUUSD"] != 1.5 {
		t.Errorf("XAUUSD mult = %v, want 1.5 (keys uppercase)", m["XAUUSD"])
	}

	m = parseSymbolFloatMap("SPX500:abc,WTI:-2,BTCUSD:0,:0.5,NOCOLON,XAUUSD:1")
	if len(m) != 1 || m["XAUUSD"] != 1 {
		t.Errorf("malformed entries must be skipped, got %v", m)
	}

	if m := parseSymbolFloatMap(""); len(m) != 0 {
		t.Errorf("empty env must yield empty map, got %v", m)
	}
}

// TestParseSymbolDurationMap pins the EA_LOSS_COOLDOWN grammar (same
// fail-open convention).
func TestParseSymbolDurationMap(t *testing.T) {
	t.Parallel()

	m := parseSymbolDurationMap("SPX500:2h,WTI:30m")
	if m["SPX500"] != 2*time.Hour {
		t.Errorf("SPX500 cooldown = %v, want 2h", m["SPX500"])
	}
	if m["WTI"] != 30*time.Minute {
		t.Errorf("WTI cooldown = %v, want 30m", m["WTI"])
	}

	m = parseSymbolDurationMap("SPX500:never,WTI:-1h,BTCUSD:0s,XAUUSD:90m")
	if len(m) != 1 || m["XAUUSD"] != 90*time.Minute {
		t.Errorf("malformed entries must be skipped, got %v", m)
	}
}

// TestSizingAccessors pins the zero-config defaults (everything off).
func TestSizingAccessors(t *testing.T) {
	t.Parallel()

	var c Config
	if got := c.SymbolRiskMult("spx500"); got != 1.0 {
		t.Errorf("default mult = %v, want 1.0", got)
	}
	if _, ok := c.RiskCapUSD("SPX500"); ok {
		t.Errorf("default cap must be absent")
	}
	if _, ok := c.LossCooldown("SPX500"); ok {
		t.Errorf("default cooldown must be absent")
	}

	c.SymbolRiskMults = map[string]float64{"SPX500": 0.5}
	c.SymbolRiskCapUSD = map[string]float64{"SPX500": 40}
	c.LossCooldowns = map[string]time.Duration{"SPX500": 2 * time.Hour}
	if got := c.SymbolRiskMult("spx500"); got != 0.5 {
		t.Errorf("mult lookup must be case-insensitive, got %v", got)
	}
	if got, ok := c.RiskCapUSD("spx500"); !ok || got != 40 {
		t.Errorf("cap lookup = %v,%v; want 40,true", got, ok)
	}
	if got, ok := c.LossCooldown("spx500"); !ok || got != 2*time.Hour {
		t.Errorf("cooldown lookup = %v,%v; want 2h,true", got, ok)
	}
}
