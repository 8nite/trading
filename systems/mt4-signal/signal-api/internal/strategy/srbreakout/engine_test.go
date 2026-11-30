package srbreakout

import (
	"testing"
	"time"

	"signal-api/internal/model"
)

func TestGenerateSignalsProducesConfirmedBreakout(t *testing.T) {
	t.Parallel()

	cfg := DefaultConfig()
	cfg.LookbackBars = 20
	cfg.PriceBuckets = 20
	cfg.MinZoneStrengthToSignal = 5
	cfg.MinConsolidationBars = 1
	cfg.ConfirmationBars = 1
	cfg.RequireConfirmation = true
	cfg.BreakoutMarginBuckets = 0.0
	cfg.FakeoutCooldownBars = 0
	cfg.WaitForRetest = false
	cfg.MinTPDistancePct = 0.0
	cfg.MinRiskRewardMultiplier = 1.0
	cfg.MaxEntryGapMultiplier = 0.0
	cfg.MaxStopLossPoints = 0.0
	cfg.MinBreakoutDistancePct = 0.0
	cfg.TradingSession = ""
	cfg.StrongMin = 20
	cfg.MajorMin = 40
	cfg.MinStopLossTicks = 5

	start := time.Date(2026, 3, 26, 12, 0, 0, 0, time.UTC)
	bars := make([]model.Bar, 0, 24)

	for i := 0; i < 20; i++ {
		bars = append(bars, model.Bar{
			FeedID:      "feed-xauusd",
			CollectorID: "collector-01",
			Symbol:      "XAUUSD",
			Timeframe:   "M1",
			PointSize:   0.1,
			Digits:      1,
			OpenTime:    start.Add(time.Duration(i) * time.Minute),
			Open:        100.0,
			High:        100.5,
			Low:         99.5,
			Close:       100.0,
		})
	}

	bars = append(bars, model.Bar{
		FeedID:      "feed-xauusd",
		CollectorID: "collector-01",
		Symbol:      "XAUUSD",
		Timeframe:   "M1",
		PointSize:   0.1,
		Digits:      1,
		OpenTime:    start.Add(20 * time.Minute),
		Open:        100.2,
		High:        101.4,
		Low:         100.1,
		Close:       101.2,
	})
	bars = append(bars, model.Bar{
		FeedID:      "feed-xauusd",
		CollectorID: "collector-01",
		Symbol:      "XAUUSD",
		Timeframe:   "M1",
		PointSize:   0.1,
		Digits:      1,
		OpenTime:    start.Add(21 * time.Minute),
		Open:        101.3,
		High:        101.8,
		Low:         101.1,
		Close:       101.6,
	})

	signals, _ := GenerateSignals("sr-breakout-test", bars, cfg)
	if len(signals) == 0 {
		t.Fatal("GenerateSignals() returned no signals")
	}

	got := signals[len(signals)-1]
	if got.Direction != model.DirectionLong {
		t.Fatalf("Direction = %s, want LONG", got.Direction)
	}
	if got.EntryPrice == nil || *got.EntryPrice <= 101.0 {
		t.Fatalf("EntryPrice = %v, want > 101.0", got.EntryPrice)
	}
	if got.StopLoss == nil || *got.StopLoss >= *got.EntryPrice {
		t.Fatalf("StopLoss = %v, want below entry", got.StopLoss)
	}
	if got.Strength == nil || *got.Strength < cfg.MinZoneStrengthToSignal {
		t.Fatalf("Strength = %v, want >= %d", got.Strength, cfg.MinZoneStrengthToSignal)
	}
}

func TestGenerateSignalsSupportsMultiBarConfirmation(t *testing.T) {
	t.Parallel()

	cfg := DefaultConfig()
	cfg.LookbackBars = 20
	cfg.PriceBuckets = 20
	cfg.MinZoneStrengthToSignal = 5
	cfg.MinConsolidationBars = 1
	cfg.ConfirmationBars = 2
	cfg.RequireConfirmation = true
	cfg.BreakoutMarginBuckets = 0.0
	cfg.FakeoutCooldownBars = 0
	cfg.WaitForRetest = false
	cfg.MinTPDistancePct = 0.0
	cfg.MinRiskRewardMultiplier = 1.0
	cfg.MaxEntryGapMultiplier = 0.0
	cfg.MaxStopLossPoints = 0.0
	cfg.MinBreakoutDistancePct = 0.0
	cfg.TradingSession = ""
	cfg.StrongMin = 20
	cfg.MajorMin = 40
	cfg.MinStopLossTicks = 5

	start := time.Date(2026, 3, 26, 12, 0, 0, 0, time.UTC)
	bars := make([]model.Bar, 0, 23)

	for i := 0; i < 20; i++ {
		bars = append(bars, model.Bar{
			FeedID:      "feed-xauusd",
			CollectorID: "collector-01",
			Symbol:      "XAUUSD",
			Timeframe:   "M1",
			PointSize:   0.1,
			Digits:      1,
			OpenTime:    start.Add(time.Duration(i) * time.Minute),
			Open:        100.0,
			High:        100.5,
			Low:         99.5,
			Close:       100.0,
		})
	}

	for i, closePrice := range []float64{101.2, 101.4, 101.7} {
		bars = append(bars, model.Bar{
			FeedID:      "feed-xauusd",
			CollectorID: "collector-01",
			Symbol:      "XAUUSD",
			Timeframe:   "M1",
			PointSize:   0.1,
			Digits:      1,
			OpenTime:    start.Add(time.Duration(20+i) * time.Minute),
			Open:        closePrice - 0.1,
			High:        closePrice + 0.2,
			Low:         closePrice - 0.2,
			Close:       closePrice,
		})
	}

	signals, _ := GenerateSignals("sr-breakout-test", bars, cfg)
	if len(signals) != 1 {
		t.Fatalf("GenerateSignals() signals = %d, want 1", len(signals))
	}

	got := signals[0]
	if got.SignalTime != start.Add(23*time.Minute) {
		t.Fatalf("SignalTime = %s, want %s", got.SignalTime, start.Add(23*time.Minute))
	}
}

func TestGenerateSignalsAppliesFakeoutCooldown(t *testing.T) {
	t.Parallel()

	cfg := DefaultConfig()
	cfg.LookbackBars = 20
	cfg.PriceBuckets = 20
	cfg.MinZoneStrengthToSignal = 5
	cfg.MinConsolidationBars = 1
	cfg.ConfirmationBars = 1
	cfg.RequireConfirmation = true
	cfg.BreakoutMarginBuckets = 0.0
	cfg.FakeoutCooldownBars = 3
	cfg.WaitForRetest = false
	cfg.MinTPDistancePct = 0.0
	cfg.MinRiskRewardMultiplier = 1.0
	cfg.MaxEntryGapMultiplier = 0.0
	cfg.MaxStopLossPoints = 0.0
	cfg.MinBreakoutDistancePct = 0.0
	cfg.TradingSession = ""
	cfg.StrongMin = 20
	cfg.MajorMin = 40
	cfg.MinStopLossTicks = 5

	start := time.Date(2026, 3, 26, 12, 0, 0, 0, time.UTC)
	bars := make([]model.Bar, 0, 24)

	for i := 0; i < 20; i++ {
		bars = append(bars, model.Bar{
			FeedID:      "feed-xauusd",
			CollectorID: "collector-01",
			Symbol:      "XAUUSD",
			Timeframe:   "M1",
			PointSize:   0.1,
			Digits:      1,
			OpenTime:    start.Add(time.Duration(i) * time.Minute),
			Open:        100.0,
			High:        100.5,
			Low:         99.5,
			Close:       100.0,
		})
	}

	bars = append(bars,
		model.Bar{
			FeedID:      "feed-xauusd",
			CollectorID: "collector-01",
			Symbol:      "XAUUSD",
			Timeframe:   "M1",
			PointSize:   0.1,
			Digits:      1,
			OpenTime:    start.Add(20 * time.Minute),
			Open:        100.2,
			High:        101.4,
			Low:         100.1,
			Close:       101.2,
		},
		model.Bar{
			FeedID:      "feed-xauusd",
			CollectorID: "collector-01",
			Symbol:      "XAUUSD",
			Timeframe:   "M1",
			PointSize:   0.1,
			Digits:      1,
			OpenTime:    start.Add(21 * time.Minute),
			Open:        101.0,
			High:        101.1,
			Low:         99.9,
			Close:       100.0,
		},
		model.Bar{
			FeedID:      "feed-xauusd",
			CollectorID: "collector-01",
			Symbol:      "XAUUSD",
			Timeframe:   "M1",
			PointSize:   0.1,
			Digits:      1,
			OpenTime:    start.Add(22 * time.Minute),
			Open:        100.2,
			High:        101.5,
			Low:         100.1,
			Close:       101.3,
		},
		model.Bar{
			FeedID:      "feed-xauusd",
			CollectorID: "collector-01",
			Symbol:      "XAUUSD",
			Timeframe:   "M1",
			PointSize:   0.1,
			Digits:      1,
			OpenTime:    start.Add(23 * time.Minute),
			Open:        101.2,
			High:        101.8,
			Low:         101.1,
			Close:       101.6,
		},
	)

	signals, _ := GenerateSignals("sr-breakout-test", bars, cfg)
	if len(signals) != 0 {
		t.Fatalf("GenerateSignals() signals = %d, want 0 after fakeout cooldown", len(signals))
	}
}

func TestGenerateSignalsDiagnosticsOnSuppressedScanInsufficientBars(t *testing.T) {
	t.Parallel()

	cfg := DefaultConfig()
	cfg.LookbackBars = 100
	cfg.EnableSignals = true

	start := time.Date(2026, 3, 26, 12, 0, 0, 0, time.UTC)
	bars := make([]model.Bar, 0, 10)
	for i := 0; i < 10; i++ {
		bars = append(bars, model.Bar{
			FeedID:      "feed-xauusd",
			CollectorID: "collector-01",
			Symbol:      "XAUUSD",
			Timeframe:   "M1",
			PointSize:   0.1,
			Digits:      1,
			OpenTime:    start.Add(time.Duration(i) * time.Minute),
			Open:        100.0,
			High:        100.5,
			Low:         99.5,
			Close:       100.0,
		})
	}

	_, diag := GenerateSignals("sr-breakout-test", bars, cfg)
	if diag.CyclesRun != 0 {
		t.Errorf("CyclesRun = %d, want 0 (insufficient bars for lookback %d)", diag.CyclesRun, cfg.LookbackBars)
	}
	if diag.BarsTotal != 10 {
		t.Errorf("BarsTotal = %d, want 10", diag.BarsTotal)
	}
}

func TestGenerateSignalsDiagnosticsOnSuppressedScanFlatWindow(t *testing.T) {
	t.Parallel()

	cfg := DefaultConfig()
	cfg.LookbackBars = 10
	cfg.PriceBuckets = 20
	cfg.EnableSignals = true

	start := time.Date(2026, 3, 26, 12, 0, 0, 0, time.UTC)
	bars := make([]model.Bar, 0, 15)
	// All bars have identical OHLC — a perfectly flat window with priceRange == 0.
	for i := 0; i < 15; i++ {
		bars = append(bars, model.Bar{
			FeedID:      "feed-xauusd",
			CollectorID: "collector-01",
			Symbol:      "XAUUSD",
			Timeframe:   "M1",
			PointSize:   0.1,
			Digits:      1,
			OpenTime:    start.Add(time.Duration(i) * time.Minute),
			Open:        100.0,
			High:        100.0,
			Low:         100.0,
			Close:       100.0,
		})
	}

	_, diag := GenerateSignals("sr-breakout-test", bars, cfg)
	if diag.CyclesRun != 0 {
		t.Errorf("CyclesRun = %d, want 0 (flat window, priceRange == 0)", diag.CyclesRun)
	}
	if diag.BarsTotal != 15 {
		t.Errorf("BarsTotal = %d, want 15", diag.BarsTotal)
	}
}

func TestGenerateSignalsScanSummaryWhenSuccessful(t *testing.T) {
	t.Parallel()

	cfg := DefaultConfig()
	cfg.LookbackBars = 20
	cfg.PriceBuckets = 20
	cfg.MinZoneStrengthToSignal = 5
	cfg.MinConsolidationBars = 1
	cfg.ConfirmationBars = 1
	cfg.RequireConfirmation = true
	cfg.BreakoutMarginBuckets = 0.0
	cfg.FakeoutCooldownBars = 0
	cfg.WaitForRetest = false
	cfg.MinTPDistancePct = 0.0
	cfg.MinRiskRewardMultiplier = 1.0
	cfg.MaxEntryGapMultiplier = 0.0
	cfg.MaxStopLossPoints = 0.0
	cfg.MinBreakoutDistancePct = 0.0
	cfg.TradingSession = ""
	cfg.StrongMin = 20
	cfg.MajorMin = 40
	cfg.MinStopLossTicks = 5

	start := time.Date(2026, 3, 26, 12, 0, 0, 0, time.UTC)
	bars := make([]model.Bar, 0, 24)
	for i := 0; i < 20; i++ {
		bars = append(bars, model.Bar{
			FeedID:      "feed-xauusd",
			CollectorID: "collector-01",
			Symbol:      "XAUUSD",
			Timeframe:   "M1",
			PointSize:   0.1,
			Digits:      1,
			OpenTime:    start.Add(time.Duration(i) * time.Minute),
			Open:        100.0,
			High:        100.5,
			Low:         99.5,
			Close:       100.0,
		})
	}
	// Add breakout bars
	bars = append(bars,
		model.Bar{FeedID: "feed-xauusd", CollectorID: "collector-01", Symbol: "XAUUSD", Timeframe: "M1", PointSize: 0.1, Digits: 1, OpenTime: start.Add(20 * time.Minute), Open: 100.2, High: 101.4, Low: 100.1, Close: 101.2},
		model.Bar{FeedID: "feed-xauusd", CollectorID: "collector-01", Symbol: "XAUUSD", Timeframe: "M1", PointSize: 0.1, Digits: 1, OpenTime: start.Add(21 * time.Minute), Open: 101.3, High: 101.8, Low: 101.1, Close: 101.6},
	)

	_, diag := GenerateSignals("sr-breakout-test", bars, cfg)
	if diag.CyclesRun == 0 {
		t.Error("CyclesRun = 0, want > 0 (successful scan should have at least one cycle)")
	}
	if diag.BarsTotal != 22 {
		t.Errorf("BarsTotal = %d, want 22", diag.BarsTotal)
	}
}



