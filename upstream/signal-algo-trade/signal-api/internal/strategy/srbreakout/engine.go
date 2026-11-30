package srbreakout

import (
	"fmt"
	"log/slog"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"signal-api/internal/model"
)

const sourceName = "api-strategy-engine"

// Logger is the package-level logger for engine diagnostics.
// Set via SetLogger before calling GenerateSignals.
var Logger *slog.Logger

// SetLogger sets the package-level diagnostic logger.
func SetLogger(logger *slog.Logger) {
	Logger = logger
}

type zone struct {
	low      float64
	high     float64
	strength int
}

type pendingSignal struct {
	zoneLow           float64
	zoneHigh          float64
	direction         int
	strength          int
	confirmationCount int
}

type fakeoutState struct {
	active   bool
	zoneLow  float64
	zoneHigh float64
	barIndex int
}

type breakoutCandidate struct {
	zoneLow   float64
	zoneHigh  float64
	direction int
	strength  int
}

type retestState struct {
	active     bool
	zoneLow    float64
	zoneHigh   float64
	direction  int
	strength   int
	startIndex int
}

type activeTradeState struct {
	active     bool
	direction  int
	zoneLow    float64
	zoneHigh   float64
	entryIndex int
	barsHeld   int
	stopLoss   float64
	takeProfit *float64
}

// ScanDiagnostics holds per-cycle counters from GenerateSignals so callers can
// log richer engine health checks without parsing stdout.
type ScanDiagnostics struct {
	BarsTotal        int
	CyclesRun        int
	ZonesFound       int
	BreakoutsSeen    int
	SkippedNoSession int
}

func GenerateSignals(strategyID string, bars []model.Bar, cfg Config) ([]model.PublishSignalRequest, ScanDiagnostics) {
	diag := ScanDiagnostics{BarsTotal: len(bars)}
	if len(bars) == 0 || !cfg.EnableSignals {
		return nil, diag
	}

	sortedBars := cloneBars(bars)
	slices.SortFunc(sortedBars, func(a, b model.Bar) int {
		return a.OpenTime.Compare(b.OpenTime)
	})

	var (
		pending     pendingSignal
		retest      retestState
		fakeout     fakeoutState
		activeTrade activeTradeState
		signals     []model.PublishSignalRequest

		// Diagnostics counters
		cyclesRun     int
		zonesFound    int
		breakoutsSeen int
		skippedNoSession int
		lastBar       model.Bar
	)

	hasVolumeData := hasRealVolume(sortedBars)

	for i := range sortedBars {
		if i+1 < cfg.LookbackBars {
			continue
		}

		current := sortedBars[i]
		if current.PointSize <= 0 || isSyntheticFlatBar(current, hasVolumeData) {
			continue
		}

		if activeTrade.active && i > activeTrade.entryIndex {
			activeTrade.barsHeld++
			hitSL := (activeTrade.direction == 1 && current.Low <= activeTrade.stopLoss) ||
				(activeTrade.direction == -1 && current.High >= activeTrade.stopLoss)
			hitTP := activeTrade.takeProfit != nil &&
				((activeTrade.direction == 1 && current.High >= *activeTrade.takeProfit) ||
					(activeTrade.direction == -1 && current.Low <= *activeTrade.takeProfit))
			if hitSL || hitTP {
				activeTrade = activeTradeState{}
			} else if cfg.UseFalseBreakoutExit && cfg.FalseBreakoutBars > 0 && activeTrade.barsHeld <= cfg.FalseBreakoutBars {
				reEntered := (activeTrade.direction == 1 && current.Close <= activeTrade.zoneHigh) ||
					(activeTrade.direction == -1 && current.Close >= activeTrade.zoneLow)
				if reEntered {
					signals = append(signals, buildCloseSignal(strategyID, current, activeTrade.direction, activeTrade.zoneLow, activeTrade.zoneHigh, activeTrade.barsHeld))
					if cfg.FakeoutCooldownBars > 0 {
						fakeout = fakeoutState{
							active:   true,
							zoneLow:  activeTrade.zoneLow,
							zoneHigh: activeTrade.zoneHigh,
							barIndex: i,
						}
					}
					activeTrade = activeTradeState{}
				}
			}
		}

		zones, bucketSize, ok := calculateZones(sortedBars[:i+1], cfg)
		if !ok || len(zones) == 0 {
			continue
		}

		cyclesRun++
		zonesFound = len(zones)
		lastBar = current

		inSession := isInSession(current.OpenTime, cfg.TradingSession)
		if !inSession {
			skippedNoSession++
		}

		generated, consumedBar := resolveActiveStates(strategyID, sortedBars, zones, i, cfg, inSession, &pending, &retest, &fakeout)
		if generated != nil {
			signals = append(signals, *generated)
			trackActiveTrade(&activeTrade, *generated, i, cfg.FalseBreakoutBars)
		}

		if consumedBar {
			continue
		}

		candidate := detectBreakout(sortedBars, zones, bucketSize, i, cfg, &fakeout)
		if candidate == nil {
			continue
		}

		breakoutsSeen++

		if confirmationBars(cfg) > 0 {
			pending = pendingSignal{
				zoneLow:           candidate.zoneLow,
				zoneHigh:          candidate.zoneHigh,
				direction:         candidate.direction,
				strength:          candidate.strength,
				confirmationCount: 0,
			}
			continue
		}

		if cfg.WaitForRetest {
			retest = retestState{
				active:     true,
				zoneLow:    candidate.zoneLow,
				zoneHigh:   candidate.zoneHigh,
				direction:  candidate.direction,
				strength:   candidate.strength,
				startIndex: i,
			}
			continue
		}

		generated = buildSignal(strategyID, sortedBars, zones, i, candidate.direction, candidate.zoneLow, candidate.zoneHigh, candidate.strength, cfg, inSession)
		if generated != nil {
			signals = append(signals, *generated)
			trackActiveTrade(&activeTrade, *generated, i, cfg.FalseBreakoutBars)
		}
	}

	// Diagnostic log: emit summary after each scan cycle so we can see why
	// instruments produce zero signals. When a scan is suppressed (cyclesRun==0)
	// we still emit an INFO+ log naming the reason — insufficient bars vs flat
	// window — so every instrument is diagnosable (D12, VAL-API-044/045/047).
	symbol := ""
	if len(sortedBars) > 0 {
		symbol = sortedBars[len(sortedBars)-1].Symbol
	}
	if Logger != nil && cyclesRun > 0 {
		Logger.Info("srbreakout scan summary",
			"strategy_id", strategyID,
			"symbol", symbol,
			"bars_total", len(sortedBars),
			"cycles_run", cyclesRun,
			"last_bar_zones", zonesFound,
			"breakouts_detected", breakoutsSeen,
			"signals_generated", len(signals),
			"skipped_no_session", skippedNoSession,
			"last_bar_time", lastBar.OpenTime,
			"trade_longs", cfg.TradeLongs,
			"trade_shorts", cfg.TradeShorts,
			"session", cfg.TradingSession,
			"lookback", cfg.LookbackBars,
		)
	} else if Logger != nil && len(sortedBars) > 0 {
		// Scan suppressed: emit the reason so no instrument looks "dead."
		if len(sortedBars) < cfg.LookbackBars {
			Logger.Info("srbreakout scan suppressed: insufficient bars",
				"strategy_id", strategyID,
				"symbol", symbol,
				"bars_available", len(sortedBars),
				"lookback_required", cfg.LookbackBars,
			)
		} else {
			// Bars present but calculateZones returned false for every
			// bar — check whether the window is flat (priceRange <= 0).
			lookbackBars := sortedBars[len(sortedBars)-cfg.LookbackBars:]
			lowestLow := lookbackBars[0].Low
			highestHigh := lookbackBars[0].High
			for _, bar := range lookbackBars[1:] {
				if bar.Low < lowestLow {
					lowestLow = bar.Low
				}
				if bar.High > highestHigh {
					highestHigh = bar.High
				}
			}
			priceRange := highestHigh - lowestLow
			if priceRange <= 0 {
				Logger.Info("srbreakout scan suppressed: flat lookback window (zero price range)",
					"strategy_id", strategyID,
					"symbol", symbol,
					"bars_total", len(sortedBars),
					"lookback", cfg.LookbackBars,
					"price_range", priceRange,
				)
			} else {
				Logger.Info("srbreakout scan suppressed: no zones found",
					"strategy_id", strategyID,
					"symbol", symbol,
					"bars_total", len(sortedBars),
					"lookback", cfg.LookbackBars,
					"price_range", priceRange,
				)
			}
		}
	}

	diag.ZonesFound = zonesFound
	diag.BreakoutsSeen = breakoutsSeen
	diag.SkippedNoSession = skippedNoSession
	diag.CyclesRun = cyclesRun
	return signals, diag
}

func resolveActiveStates(strategyID string, bars []model.Bar, zones []zone, index int, cfg Config, inSession bool, pending *pendingSignal, retest *retestState, fakeout *fakeoutState) (*model.PublishSignalRequest, bool) {
	current := bars[index]

	if pending.direction != 0 && !inSession {
		*pending = pendingSignal{}
	}

	if pending.direction != 0 {
		confirmedLong := pending.direction == 1 && current.Close > pending.zoneHigh
		confirmedShort := pending.direction == -1 && current.Close < pending.zoneLow

		if !confirmedLong && !confirmedShort {
			*fakeout = fakeoutState{
				active:   true,
				zoneLow:  pending.zoneLow,
				zoneHigh: pending.zoneHigh,
				barIndex: index,
			}
			*pending = pendingSignal{}
			return nil, false
		}

		pending.confirmationCount++
		if pending.confirmationCount < confirmationBars(cfg) {
			return nil, true
		}

		direction := pending.direction
		zoneLow := pending.zoneLow
		zoneHigh := pending.zoneHigh
		strength := pending.strength
		*pending = pendingSignal{}

		if cfg.WaitForRetest {
			retest.active = true
			retest.direction = direction
			retest.zoneLow = zoneLow
			retest.zoneHigh = zoneHigh
			retest.strength = strength
			retest.startIndex = index
			return nil, true
		}

		return buildSignal(strategyID, bars, zones, index, direction, zoneLow, zoneHigh, strength, cfg, inSession), true
	}

	if !retest.active {
		return nil, false
	}

	zoneWidth := retest.zoneHigh - retest.zoneLow
	elapsed := index - retest.startIndex

	retestFalseBreakLong := retest.direction == 1 && current.Close < retest.zoneLow
	retestFalseBreakShort := retest.direction == -1 && current.Close > retest.zoneHigh
	retestBounceLong := retest.direction == 1 && current.Low <= retest.zoneHigh+zoneWidth*0.5 && current.Close > retest.zoneHigh
	retestBounceShort := retest.direction == -1 && current.High >= retest.zoneLow-zoneWidth*0.5 && current.Close < retest.zoneLow
	retestTimeout := elapsed >= cfg.RetestTimeoutBars

	if retestFalseBreakLong || retestFalseBreakShort {
		*retest = retestState{}
		return nil, false
	}

	if retestBounceLong || retestBounceShort || retestTimeout {
		direction := retest.direction
		zoneLow := retest.zoneLow
		zoneHigh := retest.zoneHigh
		strength := retest.strength
		*retest = retestState{}
		return buildSignal(strategyID, bars, zones, index, direction, zoneLow, zoneHigh, strength, cfg, inSession), true
	}

	return nil, true
}

func detectBreakout(bars []model.Bar, zones []zone, bucketSize float64, index int, cfg Config, fakeout *fakeoutState) *breakoutCandidate {
	if index == 0 {
		return nil
	}

	current := bars[index]
	previous := bars[index-1]
	breakoutMargin := cfg.BreakoutMarginBuckets * bucketSize
	var candidate *breakoutCandidate

	if fakeout.active && cfg.FakeoutCooldownBars > 0 && index-fakeout.barIndex > cfg.FakeoutCooldownBars {
		*fakeout = fakeoutState{}
	}

	for _, currentZone := range zones {
		if currentZone.strength < cfg.MinZoneStrengthToSignal {
			continue
		}
		if shouldSkipZoneForFakeoutCooldown(index, currentZone, cfg, fakeout) {
			continue
		}

		prevInside := previous.Close >= currentZone.low && previous.Close <= currentZone.high
		consolidationOK := prevInside
		if consolidationOK && cfg.MinConsolidationBars > 1 {
			for count := 2; count <= cfg.MinConsolidationBars; count++ {
				checkIndex := index - count
				if checkIndex < 0 {
					consolidationOK = false
					break
				}
				checkBar := bars[checkIndex]
				if checkBar.Close < currentZone.low || checkBar.Close > currentZone.high {
					consolidationOK = false
					break
				}
			}
		}

		breakAbovePct := (current.Close - currentZone.high) / currentZone.high * 100.0
		breakBelowPct := (currentZone.low - current.Close) / currentZone.low * 100.0
		minBreakOKAbove := cfg.MinBreakoutDistancePct <= 0.0 || breakAbovePct >= cfg.MinBreakoutDistancePct
		minBreakOKBelow := cfg.MinBreakoutDistancePct <= 0.0 || breakBelowPct >= cfg.MinBreakoutDistancePct
		bodyLong := !cfg.BodyConfirmedBreakout || current.Close >= current.Open
		bodyShort := !cfg.BodyConfirmedBreakout || current.Close <= current.Open

		brokeAbove := current.Close > currentZone.high+breakoutMargin && consolidationOK && minBreakOKAbove && bodyLong
		brokeBelow := current.Close < currentZone.low-breakoutMargin && consolidationOK && minBreakOKBelow && bodyShort

		if !brokeAbove && !brokeBelow {
			continue
		}

		direction := -1
		if brokeAbove {
			direction = 1
		}

		candidate = &breakoutCandidate{
			zoneLow:   currentZone.low,
			zoneHigh:  currentZone.high,
			direction: direction,
			strength:  currentZone.strength,
		}
	}

	return candidate
}

func shouldSkipZoneForFakeoutCooldown(index int, currentZone zone, cfg Config, fakeout *fakeoutState) bool {
	if cfg.FakeoutCooldownBars <= 0 || !fakeout.active {
		return false
	}

	if index-fakeout.barIndex > cfg.FakeoutCooldownBars {
		return false
	}

	return zonesOverlap(currentZone.low, currentZone.high, fakeout.zoneLow, fakeout.zoneHigh)
}

func confirmationBars(cfg Config) int {
	if cfg.ConfirmationBars > 0 {
		return cfg.ConfirmationBars
	}
	if cfg.RequireConfirmation {
		return 1
	}
	return 0
}

func zonesOverlap(zoneLowA, zoneHighA, zoneLowB, zoneHighB float64) bool {
	return zoneLowA <= zoneHighB && zoneHighA >= zoneLowB
}

func buildSignal(strategyID string, bars []model.Bar, zones []zone, index, direction int, zoneLow, zoneHigh float64, strength int, cfg Config, inSession bool) *model.PublishSignalRequest {
	current := bars[index]
	pointSize := current.PointSize
	if pointSize <= 0 {
		return nil
	}

	if direction == 1 && !cfg.TradeLongs {
		return nil
	}
	if direction == -1 && !cfg.TradeShorts {
		return nil
	}
	if !inSession {
		return nil
	}

	friction := current.Spread * pointSize
	takeProfit, stopLoss, ok := calculateTradeLevels(zones, current.Close, zoneLow, zoneHigh, strength, direction, pointSize, friction, cfg)
	if !ok {
		return nil
	}

	minMove := current.Close * cfg.MinTPDistancePct / 100.0
	if takeProfit != nil && math.Abs(*takeProfit-current.Close) < minMove+friction {
		return nil
	}

	entryGap := 0.0
	if direction == 1 {
		entryGap = current.Close - zoneHigh
	} else {
		entryGap = zoneLow - current.Close
	}
	zoneWidth := zoneHigh - zoneLow
	if cfg.MaxEntryGapMultiplier > 0 && zoneWidth > 0 && entryGap > zoneWidth*cfg.MaxEntryGapMultiplier {
		return nil
	}

	stopLossDistance := current.Close - stopLoss
	if direction == -1 {
		stopLossDistance = stopLoss - current.Close
	}
	if cfg.MaxStopLossPoints > 0 && stopLossDistance > cfg.MaxStopLossPoints {
		return nil
	}

	if cfg.TrendBias {
		trendHigh, trendLow, ok := highestHighLowestLow(bars, index, cfg.TrendLookbackBars)
		if ok && trendHigh > trendLow {
			rangeMid := (trendHigh + trendLow) / 2.0
			rangeHalf := (trendHigh - trendLow) * cfg.TrendNeutralBandPct / 100.0
			trendBull := current.Close > rangeMid+rangeHalf
			trendBear := current.Close < rangeMid-rangeHalf
			if direction == 1 && trendBear {
				return nil
			}
			if direction == -1 && trendBull {
				return nil
			}
		}
	}

	entryPrice := current.Close
	signalTime := current.OpenTime.UTC()
	if duration, err := timeframeDuration(current.Timeframe); err == nil {
		signalTime = signalTime.Add(duration)
	}

	metadata := map[string]string{
		"tier":         tier(strength, cfg),
		"strength":     strconv.Itoa(strength),
		"engine":       "sr-breakout",
		"engine_ver":   "v1",
		"feed_id":      current.FeedID,
		"collector_id": current.CollectorID,
	}
	for key, value := range current.Metadata {
		metadata[key] = value
	}

	request := &model.PublishSignalRequest{
		StrategyID: strategyID,
		Source:     sourceName,
		Action:     model.SignalActionOpen,
		Symbol:     current.Symbol,
		Timeframe:  current.Timeframe,
		Direction:  directionValue(direction),
		SignalTime: signalTime,
		EntryPrice: floatPtr(entryPrice),
		StopLoss:   floatPtr(stopLoss),
		TakeProfit: cloneFloatPtr(takeProfit),
		ZoneLow:    floatPtr(zoneLow),
		ZoneHigh:   floatPtr(zoneHigh),
		Strength:   intPtr(strength),
		Metadata:   metadata,
	}

	return request
}

func trackActiveTrade(active *activeTradeState, sig model.PublishSignalRequest, barIndex, fbBars int) {
	if sig.Action != model.SignalActionOpen || sig.ZoneLow == nil || sig.ZoneHigh == nil || sig.StopLoss == nil {
		return
	}
	dir := 1
	if sig.Direction == model.DirectionShort {
		dir = -1
	}
	if active.active && active.direction == dir && active.barsHeld <= fbBars {
		return
	}
	*active = activeTradeState{
		active:     true,
		direction:  dir,
		zoneLow:    *sig.ZoneLow,
		zoneHigh:   *sig.ZoneHigh,
		entryIndex: barIndex,
		barsHeld:   0,
		stopLoss:   *sig.StopLoss,
		takeProfit: cloneFloatPtr(sig.TakeProfit),
	}
}

func buildCloseSignal(strategyID string, current model.Bar, direction int, zoneLow, zoneHigh float64, barsHeld int) model.PublishSignalRequest {
	signalTime := current.OpenTime.UTC()
	if duration, err := timeframeDuration(current.Timeframe); err == nil {
		signalTime = signalTime.Add(duration)
	}
	metadata := map[string]string{
		"reason":       "false_breakout",
		"bars_held":    strconv.Itoa(barsHeld),
		"engine":       "sr-breakout",
		"engine_ver":   "v1",
		"feed_id":      current.FeedID,
		"collector_id": current.CollectorID,
	}
	return model.PublishSignalRequest{
		StrategyID: strategyID,
		Source:     sourceName,
		Action:     model.SignalActionClose,
		Symbol:     current.Symbol,
		Timeframe:  current.Timeframe,
		Direction:  directionValue(direction),
		SignalTime: signalTime,
		ZoneLow:    floatPtr(zoneLow),
		ZoneHigh:   floatPtr(zoneHigh),
		Metadata:   metadata,
	}
}

func hasRealVolume(bars []model.Bar) bool {
	for _, bar := range bars {
		if bar.Volume > 0 {
			return true
		}
	}
	return false
}

func isSyntheticFlatBar(bar model.Bar, hasVolumeData bool) bool {
	return hasVolumeData && bar.Volume == 0 && bar.High == bar.Low && bar.Open == bar.Close
}

func calculateTradeLevels(zones []zone, closePrice, zoneLow, zoneHigh float64, strength, direction int, pointSize, friction float64, cfg Config) (*float64, float64, bool) {
	stopLoss := zoneLow
	if direction == -1 {
		stopLoss = zoneHigh
	}

	var takeProfit *float64

	if direction == 1 {
		var best float64
		found := false
		for _, currentZone := range zones {
			if currentZone.strength < cfg.MinZoneStrengthToSignal {
				continue
			}
			if currentZone.low > zoneHigh && currentZone.low > closePrice {
				if !found || currentZone.low < best {
					best = currentZone.low
					found = true
				}
			}
		}
		if found {
			takeProfit = floatPtr(best)
		}

		minStopLoss := closePrice - float64(cfg.MinStopLossTicks)*pointSize
		if stopLoss > minStopLoss {
			stopLoss = minStopLoss
		}

		if cfg.MinRiskRewardMultiplier > 0 {
			risk := closePrice - stopLoss + friction
			requiredTP := closePrice + risk*cfg.MinRiskRewardMultiplier + friction
			if takeProfit == nil || *takeProfit < requiredTP {
				takeProfit = floatPtr(requiredTP)
			}
		}
	} else {
		var best float64
		found := false
		for _, currentZone := range zones {
			if currentZone.strength < cfg.MinZoneStrengthToSignal {
				continue
			}
			if currentZone.high < zoneLow && currentZone.high < closePrice {
				if !found || currentZone.high > best {
					best = currentZone.high
					found = true
				}
			}
		}
		if found {
			takeProfit = floatPtr(best)
		}

		minStopLoss := closePrice + float64(cfg.MinStopLossTicks)*pointSize
		if stopLoss < minStopLoss {
			stopLoss = minStopLoss
		}

		if cfg.MinRiskRewardMultiplier > 0 {
			risk := stopLoss - closePrice + friction
			requiredTP := closePrice - risk*cfg.MinRiskRewardMultiplier - friction
			if takeProfit == nil || *takeProfit > requiredTP {
				takeProfit = floatPtr(requiredTP)
			}
		}
	}

	return takeProfit, stopLoss, true
}

func calculateZones(bars []model.Bar, cfg Config) ([]zone, float64, bool) {
	if len(bars) < cfg.LookbackBars {
		return nil, 0, false
	}

	lookbackBars := bars[len(bars)-cfg.LookbackBars:]
	lowestLow := lookbackBars[0].Low
	highestHigh := lookbackBars[0].High
	for _, bar := range lookbackBars[1:] {
		if bar.Low < lowestLow {
			lowestLow = bar.Low
		}
		if bar.High > highestHigh {
			highestHigh = bar.High
		}
	}

	priceRange := highestHigh - lowestLow
	if priceRange <= 0 {
		return nil, 0, false
	}

	bucketSize := priceRange / float64(cfg.PriceBuckets)
	if bucketSize <= 0 {
		return nil, 0, false
	}

	hasVol := hasRealVolume(lookbackBars)
	histogram := make([]float64, cfg.PriceBuckets)
	for _, bar := range lookbackBars {
		if isSyntheticFlatBar(bar, hasVol) {
			continue
		}
		start := int(math.Floor((bar.Low - lowestLow) / bucketSize))
		end := int(math.Floor((bar.High - lowestLow) / bucketSize))
		if start < 0 {
			start = 0
		}
		if end >= cfg.PriceBuckets {
			end = cfg.PriceBuckets - 1
		}
		for bucket := start; bucket <= end; bucket++ {
			histogram[bucket]++
		}
	}

	maxVisits := 0.0
	for _, value := range histogram {
		if value > maxVisits {
			maxVisits = value
		}
	}

	relativeFloor := math.Max(float64(cfg.WeakMin), maxVisits*cfg.ZoneActiveThresholdPct/100.0)
	zones := make([]zone, 0)

	inZone := false
	zoneStart := 0
	zoneVisits := 0
	gapCount := 0

	for bucket := 0; bucket < cfg.PriceBuckets; bucket++ {
		visits := int(histogram[bucket])
		active := float64(visits) >= relativeFloor

		if inZone && bucket-zoneStart >= cfg.MaxZoneWidthBuckets {
			zoneHigh := lowestLow + float64(bucket)*bucketSize
			zones = append(zones, zone{
				low:      lowestLow + float64(zoneStart)*bucketSize,
				high:     zoneHigh,
				strength: zoneVisits,
			})
			inZone = false
			gapCount = 0
			zoneVisits = 0
		}

		if active {
			if !inZone {
				inZone = true
				zoneStart = bucket
				zoneVisits = visits
				gapCount = 0
			} else {
				zoneVisits += visits
				gapCount = 0
			}
			continue
		}

		if !inZone {
			continue
		}

		if gapCount < cfg.MergeDistance {
			gapCount++
			zoneVisits += visits
			continue
		}

		zoneHigh := lowestLow + float64(maxInt(zoneStart+1, bucket-gapCount))*bucketSize
		zones = append(zones, zone{
			low:      lowestLow + float64(zoneStart)*bucketSize,
			high:     zoneHigh,
			strength: zoneVisits,
		})
		inZone = false
		gapCount = 0
		zoneVisits = 0
	}

	if inZone {
		zoneHigh := math.Min(highestHigh, lowestLow+float64(cfg.PriceBuckets)*bucketSize)
		zones = append(zones, zone{
			low:      lowestLow + float64(zoneStart)*bucketSize,
			high:     zoneHigh,
			strength: zoneVisits,
		})
	}

	return zones, bucketSize, len(zones) > 0
}

func highestHighLowestLow(bars []model.Bar, index, lookback int) (float64, float64, bool) {
	if lookback <= 0 || index+1 < lookback {
		return 0, 0, false
	}

	start := index + 1 - lookback
	highestHigh := bars[start].High
	lowestLow := bars[start].Low
	for currentIndex := start + 1; currentIndex <= index; currentIndex++ {
		if bars[currentIndex].High > highestHigh {
			highestHigh = bars[currentIndex].High
		}
		if bars[currentIndex].Low < lowestLow {
			lowestLow = bars[currentIndex].Low
		}
	}

	return highestHigh, lowestLow, true
}

func isInSession(barTime time.Time, session string) bool {
	session = strings.TrimSpace(session)
	if session == "" {
		return true
	}
	parts := strings.Split(session, "-")
	if len(parts) != 2 || len(parts[0]) != 4 || len(parts[1]) != 4 {
		return true
	}

	location, err := time.LoadLocation("America/New_York")
	if err != nil {
		return true
	}

	localTime := barTime.In(location)
	currentMinutes := localTime.Hour()*60 + localTime.Minute()
	startMinutes := hhmmToMinutes(parts[0])
	endMinutes := hhmmToMinutes(parts[1])

	if startMinutes < 0 || endMinutes < 0 {
		return true
	}

	if endMinutes >= startMinutes {
		return currentMinutes >= startMinutes && currentMinutes <= endMinutes
	}

	return currentMinutes >= startMinutes || currentMinutes <= endMinutes
}

func hhmmToMinutes(value string) int {
	hours, err := strconv.Atoi(value[:2])
	if err != nil {
		return -1
	}
	minutes, err := strconv.Atoi(value[2:])
	if err != nil {
		return -1
	}
	return hours*60 + minutes
}

func timeframeDuration(timeframe string) (time.Duration, error) {
	timeframe = strings.ToUpper(strings.TrimSpace(timeframe))
	switch {
	case strings.HasPrefix(timeframe, "M"):
		value, err := strconv.Atoi(strings.TrimPrefix(timeframe, "M"))
		if err != nil {
			return 0, err
		}
		return time.Duration(value) * time.Minute, nil
	case strings.HasPrefix(timeframe, "H"):
		value, err := strconv.Atoi(strings.TrimPrefix(timeframe, "H"))
		if err != nil {
			return 0, err
		}
		return time.Duration(value) * time.Hour, nil
	case timeframe == "D1":
		return 24 * time.Hour, nil
	default:
		return 0, fmt.Errorf("unsupported timeframe %q", timeframe)
	}
}

func tier(strength int, cfg Config) string {
	switch {
	case strength >= cfg.MajorMin:
		return "MAJOR"
	case strength >= cfg.StrongMin:
		return "STRONG"
	case strength >= cfg.MediumMin:
		return "MEDIUM"
	default:
		return "WEAK"
	}
}

func directionValue(direction int) model.Direction {
	if direction == 1 {
		return model.DirectionLong
	}
	return model.DirectionShort
}

func cloneBars(bars []model.Bar) []model.Bar {
	cloned := make([]model.Bar, len(bars))
	copy(cloned, bars)
	return cloned
}

func cloneFloatPtr(value *float64) *float64 {
	if value == nil {
		return nil
	}
	cloned := *value
	return &cloned
}

func floatPtr(value float64) *float64 {
	cloned := value
	return &cloned
}

func intPtr(value int) *int {
	cloned := value
	return &cloned
}

func maxInt(a, b int) int {
	if a > b {
		return a
	}
	return b
}
