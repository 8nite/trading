package runtime

import (
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func TestLoadDirParsesReleasedXAUStrategy(t *testing.T) {
	t.Parallel()

	dir, err := filepath.Abs(filepath.Join("..", "..", "..", "strategy"))
	if err != nil {
		t.Fatalf("filepath.Abs() error = %v", err)
	}

	registry, err := LoadDir(dir)
	if err != nil {
		t.Fatalf("LoadDir() error = %v", err)
	}

	strategy, ok := registry.Lookup("XAUUSD")
	if !ok {
		t.Fatal("Lookup(XAUUSD) = false, want true")
	}

	if strategy.Title != "S&R Consolidation Zone Breakout" {
		t.Fatalf("Title = %q, want %q", strategy.Title, "S&R Consolidation Zone Breakout")
	}
	if strategy.Config.LookbackBars != 200 {
		t.Fatalf("LookbackBars = %d, want 200", strategy.Config.LookbackBars)
	}
	if strategy.Config.ConfirmationBars != 3 {
		t.Fatalf("ConfirmationBars = %d, want 3", strategy.Config.ConfirmationBars)
	}
	if strategy.Config.BreakoutMarginBuckets != 0.3 {
		t.Fatalf("BreakoutMarginBuckets = %v, want 0.3", strategy.Config.BreakoutMarginBuckets)
	}
	if strategy.Config.FakeoutCooldownBars != 3 {
		t.Fatalf("FakeoutCooldownBars = %d, want 3", strategy.Config.FakeoutCooldownBars)
	}
	if strategy.Config.TradingSession != "" {
		t.Fatalf("TradingSession = %q, want blank", strategy.Config.TradingSession)
	}
	if !strategy.Config.TradeLongs || strategy.Config.TradeShorts {
		t.Fatalf("TradeLongs/TradeShorts = %t/%t, want true/false", strategy.Config.TradeLongs, strategy.Config.TradeShorts)
	}
	if !strategy.Config.UseFalseBreakoutExit || strategy.Config.FalseBreakoutBars != 3 {
		t.Fatalf("FalseBreakout = (%t, %d), want (true, 3)", strategy.Config.UseFalseBreakoutExit, strategy.Config.FalseBreakoutBars)
	}
	if got := filepath.Base(strategy.PinePath); got != "XAUUSD_v2026-05-22-recalibrated.pine" {
		t.Fatalf("strategy file = %q, want %q", got, "XAUUSD_v2026-05-22-recalibrated.pine")
	}
}

func TestLoadDirWarnsOnDuplicateSymbolFiles(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	sourcePath, err := filepath.Abs(filepath.Join("..", "..", "..", "strategy", "XAUUSD_v2026-05-22-recalibrated.pine"))
	if err != nil {
		t.Fatalf("filepath.Abs() error = %v", err)
	}

	content, err := os.ReadFile(sourcePath)
	if err != nil {
		t.Fatalf("os.ReadFile() error = %v", err)
	}

	for _, name := range []string{"XAUUSD_v2026-05-22-recalibrated.pine", "XAUUSD_v2026-05-23-test.pine"} {
		if err := os.WriteFile(filepath.Join(dir, name), content, 0o644); err != nil {
			t.Fatalf("os.WriteFile(%q) error = %v", name, err)
		}
	}

	registry, err := LoadDir(dir)
	if err != nil {
		t.Fatalf("LoadDir() error = %v", err)
	}

	if len(registry.Warnings) != 1 {
		t.Fatalf("warnings = %d, want 1", len(registry.Warnings))
	}
	if !strings.Contains(registry.Warnings[0], "multiple strategy files matched symbol XAUUSD") {
		t.Fatalf("warning = %q, want duplicate-symbol warning", registry.Warnings[0])
	}

	strategy, ok := registry.Lookup("XAUUSD")
	if !ok {
		t.Fatal("Lookup(XAUUSD) = false, want true")
	}
	if filepath.Base(strategy.PinePath) != "XAUUSD_v2026-05-23-test.pine" {
		t.Fatalf("chosen file = %q, want %q", filepath.Base(strategy.PinePath), "XAUUSD_v2026-05-23-test.pine")
	}
	if got := registry.Symbols(); !slices.Equal(got, []string{"XAUUSD"}) {
		t.Fatalf("Symbols() = %v, want [XAUUSD]", got)
	}
}

func TestLoadDirParsesTrendBiasInputs(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	pine := `
strategy("Test Trend Bias", overlay=true)
i_signals        = input.bool(true, 'Enable Signals', group="g")
i_lookback       = input.int(200, 'Lookback Bars (N)', group="g")
i_buckets        = input.int(150, 'Price Buckets', group="g")
i_merge          = input.int(0, 'Merge Distance', group="g")
i_active_pct     = input.float(40.0, 'Zone Active Threshold (%)', group="g")
i_max_zone_w     = input.int(7, 'Max Zone Width', group="g")
i_weak_min       = input.int(5, 'Weak', group="g")
i_medium_min     = input.int(15, 'Medium', group="g")
i_strong_min     = input.int(50, 'Strong', group="g")
i_major_min      = input.int(150, 'Major', group="g")
i_min_signal     = input.int(15, 'Min Zone Strength', group="g")
i_min_consol     = input.int(2, 'Min Consolidation Bars', group="g")
i_confirm_bars   = input.int(1, 'Confirmation Bars', group="g")
i_min_break_pct  = input.float(0.12, 'Min Breakout Distance (%)', group="g")
i_trade_long     = input.bool(true, 'Trade Longs', group="g")
i_trade_short    = input.bool(false, 'Trade Shorts', group="g")
i_min_tp_pct     = input.float(0.20, 'Min TP Distance (%)', group="g")
i_min_sl         = input.int(12, 'Min Stop Loss (ticks)', group="g")
i_min_rr         = input.float(2.0, 'Min Risk:Reward', group="g")
i_session        = input.session('', 'Trading Session', group="g")
i_trend_bias     = input.bool(true, 'Trend Bias', group="g")
i_trend_lb       = input.int(800, 'Trend Lookback Bars', group="g")
i_trend_margin   = input.float(15.0, 'Trend Neutral Band (%)', group="g")
`
	if err := os.WriteFile(filepath.Join(dir, "TEST_v1.pine"), []byte(pine), 0o644); err != nil {
		t.Fatalf("write pine: %v", err)
	}

	registry, err := LoadDir(dir)
	if err != nil {
		t.Fatalf("LoadDir() error = %v", err)
	}

	strategy, ok := registry.Lookup("TEST")
	if !ok {
		t.Fatal("Lookup(TEST) = false, want true")
	}

	if !strategy.Config.TrendBias {
		t.Fatal("TrendBias = false, want true")
	}
	if strategy.Config.TrendLookbackBars != 800 {
		t.Fatalf("TrendLookbackBars = %d, want 800", strategy.Config.TrendLookbackBars)
	}
	if strategy.Config.TrendNeutralBandPct != 15.0 {
		t.Fatalf("TrendNeutralBandPct = %v, want 15.0", strategy.Config.TrendNeutralBandPct)
	}
}

func TestLoadDirParsesCurrentBTCStrategyInputs(t *testing.T) {
	t.Parallel()

	dir, err := filepath.Abs(filepath.Join("..", "..", "..", "strategy"))
	if err != nil {
		t.Fatalf("filepath.Abs() error = %v", err)
	}

	registry, err := LoadDir(dir)
	if err != nil {
		t.Fatalf("LoadDir() error = %v", err)
	}

	strategy, ok := registry.Lookup("BTCUSD")
	if !ok {
		t.Fatal("Lookup(BTCUSD) = false, want true")
	}

	if got := filepath.Base(strategy.PinePath); got != "BTCUSD_v2026-09-30-learn.pine" {
		t.Fatalf("strategy file = %q, want %q", got, "BTCUSD_v2026-09-30-learn.pine")
	}
	if strategy.Title != "S&R Consolidation Zone Breakout — BTCUSD H1 LEARN" {
		t.Fatalf("Title = %q, want BTCUSD H1 LEARN title", strategy.Title)
	}
	if strategy.Config.LookbackBars != 100 {
		t.Fatalf("LookbackBars = %d, want 100", strategy.Config.LookbackBars)
	}
	if strategy.Config.ConfirmationBars != 3 {
		t.Fatalf("ConfirmationBars = %d, want 3", strategy.Config.ConfirmationBars)
	}
	if !strategy.Config.RequireConfirmation {
		t.Fatal("RequireConfirmation = false, want true")
	}
	// 1f parity: the BTC pine has no i_max_sl_pts / i_max_gap_mult inputs,
	// so both filters must be OFF (0 = disabled). The old Go defaults
	// (50.0/3.0) silently dropped BTC signals the Pine backtest takes.
	if strategy.Config.MaxStopLossPoints != 0.0 {
		t.Fatalf("MaxStopLossPoints = %v, want 0.0 (no cap in BTC pine)", strategy.Config.MaxStopLossPoints)
	}
	if strategy.Config.MaxEntryGapMultiplier != 0.0 {
		t.Fatalf("MaxEntryGapMultiplier = %v, want 0.0 (no gap filter in BTC pine)", strategy.Config.MaxEntryGapMultiplier)
	}
	if strategy.Config.TradeLongs != false || strategy.Config.TradeShorts != true {
		t.Fatalf("TradeLongs/TradeShorts = %t/%t, want false/true (2026-11-14 BTC LONG kill)", strategy.Config.TradeLongs, strategy.Config.TradeShorts)
	}
	if strategy.Config.MinBreakoutDistancePct != 0.02 {
		t.Fatalf("MinBreakoutDistancePct = %v, want 0.02 (learn 2026-09-30)", strategy.Config.MinBreakoutDistancePct)
	}
	if strategy.Config.MinTPDistancePct != 0.10 {
		t.Fatalf("MinTPDistancePct = %v, want 0.10 (learn 2026-09-30)", strategy.Config.MinTPDistancePct)
	}
}

func TestLoadDirParsesCurrentSPXStrategyInputs(t *testing.T) {
	t.Parallel()

	dir, err := filepath.Abs(filepath.Join("..", "..", "..", "strategy"))
	if err != nil {
		t.Fatalf("filepath.Abs() error = %v", err)
	}

	registry, err := LoadDir(dir)
	if err != nil {
		t.Fatalf("LoadDir() error = %v", err)
	}

	strategy, ok := registry.Lookup("SPX500")
	if !ok {
		t.Fatal("Lookup(SPX500) = false, want true")
	}

	if got := filepath.Base(strategy.PinePath); got != "SPX500_v2026-07-29-minsl-fix.pine" {
		t.Fatalf("strategy file = %q, want %q", got, "SPX500_v2026-07-29-minsl-fix.pine")
	}
	// SPX is the only live file that sets these two inputs explicitly —
	// the explicit values must survive the 1f default change (0 = disabled).
	if strategy.Config.MaxStopLossPoints != 50.0 {
		t.Fatalf("MaxStopLossPoints = %v, want 50.0", strategy.Config.MaxStopLossPoints)
	}
	if strategy.Config.MaxEntryGapMultiplier != 3.0 {
		t.Fatalf("MaxEntryGapMultiplier = %v, want 3.0", strategy.Config.MaxEntryGapMultiplier)
	}
}

func TestLoadDirParsesCurrentWTIStrategyInputs(t *testing.T) {
	t.Parallel()

	dir, err := filepath.Abs(filepath.Join("..", "..", "..", "strategy"))
	if err != nil {
		t.Fatalf("filepath.Abs() error = %v", err)
	}

	registry, err := LoadDir(dir)
	if err != nil {
		t.Fatalf("LoadDir() error = %v", err)
	}

	strategy, ok := registry.Lookup("WTI")
	if !ok {
		t.Fatal("Lookup(WTI) = false, want true")
	}

	if got := filepath.Base(strategy.PinePath); got != "WTI_v2026-10-14-flip-long.pine" {
		t.Fatalf("strategy file = %q, want %q", got, "WTI_v2026-10-14-flip-long.pine")
	}
	if strategy.Config.MinZoneStrengthToSignal != 150 {
		t.Fatalf("MinZoneStrengthToSignal = %d, want 150 (Major+ only)", strategy.Config.MinZoneStrengthToSignal)
	}
	if !strategy.Config.TrendBias {
		t.Fatal("TrendBias = false, want true")
	}
	if !strategy.Config.UseFalseBreakoutExit || strategy.Config.FalseBreakoutBars != 3 {
		t.Fatalf("FalseBreakout = (%t, %d), want (true, 3)", strategy.Config.UseFalseBreakoutExit, strategy.Config.FalseBreakoutBars)
	}
}
