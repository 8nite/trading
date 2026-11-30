package srbreakout

type Config struct {
	EnableSignals           bool
	LookbackBars            int
	PriceBuckets            int
	MergeDistance           int
	ZoneActiveThresholdPct  float64
	MaxZoneWidthBuckets     int
	WeakMin                 int
	MediumMin               int
	StrongMin               int
	MajorMin                int
	MinZoneStrengthToSignal int
	MinConsolidationBars    int
	ConfirmationBars        int
	RequireConfirmation     bool
	BreakoutMarginBuckets   float64
	FakeoutCooldownBars     int
	TradeLongs              bool
	TradeShorts             bool
	MinTPDistancePct        float64
	MinStopLossTicks        int
	MinRiskRewardMultiplier float64
	MaxEntryGapMultiplier   float64
	MaxStopLossPoints       float64
	TradingSession          string
	MinBreakoutDistancePct  float64
	WaitForRetest           bool
	RetestTimeoutBars       int
	TrendBias               bool
	TrendLookbackBars       int
	TrendNeutralBandPct     float64
	BodyConfirmedBreakout   bool
	UseFalseBreakoutExit    bool
	FalseBreakoutBars       int
}

func DefaultConfig() Config {
	return Config{
		EnableSignals:           true,
		LookbackBars:            500,
		PriceBuckets:            150,
		MergeDistance:           0,
		ZoneActiveThresholdPct:  40.0,
		MaxZoneWidthBuckets:     7,
		WeakMin:                 5,
		MediumMin:               15,
		StrongMin:               50,
		MajorMin:                150,
		MinZoneStrengthToSignal: 20,
		MinConsolidationBars:    1,
		ConfirmationBars:        1,
		RequireConfirmation:     true,
		BreakoutMarginBuckets:   0.0,
		FakeoutCooldownBars:     0,
		TradeLongs:              true,
		TradeShorts:             true,
		MinTPDistancePct:        0.20,
		MinStopLossTicks:        12,
		MinRiskRewardMultiplier: 1.5,
		// 1f parity (2026-09-06): an absent Pine input means the filter is
		// OFF, not "default on". Only SPX500 sets i_max_sl_pts (50.0) and
		// i_max_gap_mult (3.0); the other four live files have neither, so
		// the old defaults (50.0/3.0) silently dropped wide-stop and
		// far-from-zone signals the Pine backtests take. 0 disables both
		// (the engine checks > 0 before applying).
		MaxEntryGapMultiplier:   0.0,
		MaxStopLossPoints:       0.0,
		TradingSession:          "",
		MinBreakoutDistancePct:  0.12,
		WaitForRetest:           false,
		RetestTimeoutBars:       30,
		TrendBias:               false,
		TrendLookbackBars:       1500,
		TrendNeutralBandPct:     20.0,
		BodyConfirmedBreakout:   false,
		UseFalseBreakoutExit:    false,
		FalseBreakoutBars:       3,
	}
}
