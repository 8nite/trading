package runtime

import (
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"signal-api/internal/strategy/srbreakout"
)

var inputPattern = regexp.MustCompile(`(?m)^\s*([A-Za-z0-9_]+)\s*=\s*input\.(int|float|bool|session)\(\s*([^,\n]+)`)

type Strategy struct {
	Symbol   string
	PinePath string
	Title    string
	Config   srbreakout.Config
}

type Registry struct {
	Dir       string
	BySymbol  map[string]Strategy
	Warnings  []string
	FileNames []string
}

func LoadDir(strategyDir string) (Registry, error) {
	entries, err := os.ReadDir(strategyDir)
	if err != nil {
		return Registry{}, fmt.Errorf("read strategy dir %q: %w", strategyDir, err)
	}

	grouped := make(map[string][]Strategy)
	fileNames := make([]string, 0)

	for _, entry := range entries {
		if entry.IsDir() {
			continue
		}

		name := entry.Name()
		if !strings.HasSuffix(strings.ToLower(name), ".pine") {
			continue
		}

		symbol := symbolFromFileName(name)
		if symbol == "" {
			continue
		}

		pinePath := filepath.Join(strategyDir, name)
		strategy, err := LoadFile(pinePath)
		if err != nil {
			return Registry{}, err
		}
		strategy.Symbol = symbol

		grouped[symbol] = append(grouped[symbol], strategy)
		fileNames = append(fileNames, name)
	}

	if len(grouped) == 0 {
		return Registry{}, fmt.Errorf("no strategy .pine files found in %q", strategyDir)
	}

	slices.Sort(fileNames)

	registry := Registry{
		Dir:       strategyDir,
		BySymbol:  make(map[string]Strategy, len(grouped)),
		FileNames: fileNames,
	}

	symbols := make([]string, 0, len(grouped))
	for symbol := range grouped {
		symbols = append(symbols, symbol)
	}
	slices.Sort(symbols)

	for _, symbol := range symbols {
		strategies := grouped[symbol]
		slices.SortFunc(strategies, func(a, b Strategy) int {
			return strings.Compare(filepath.Base(a.PinePath), filepath.Base(b.PinePath))
		})

		chosen := strategies[len(strategies)-1]
		registry.BySymbol[symbol] = chosen

		if len(strategies) <= 1 {
			continue
		}

		paths := make([]string, 0, len(strategies))
		for _, strategy := range strategies {
			paths = append(paths, filepath.Base(strategy.PinePath))
		}
		registry.Warnings = append(registry.Warnings,
			fmt.Sprintf("multiple strategy files matched symbol %s in %s: %s; using %s",
				symbol,
				strategyDir,
				strings.Join(paths, ", "),
				filepath.Base(chosen.PinePath),
			),
		)
	}

	return registry, nil
}

func (r Registry) Lookup(symbol string) (Strategy, bool) {
	strategy, ok := r.BySymbol[strings.ToUpper(strings.TrimSpace(symbol))]
	return strategy, ok
}

func (r Registry) Symbols() []string {
	symbols := make([]string, 0, len(r.BySymbol))
	for symbol := range r.BySymbol {
		symbols = append(symbols, symbol)
	}
	slices.Sort(symbols)
	return symbols
}

func LoadFile(pinePath string) (Strategy, error) {
	contentBytes, err := os.ReadFile(pinePath)
	if err != nil {
		return Strategy{}, fmt.Errorf("read Pine strategy %q: %w", pinePath, err)
	}

	content := string(contentBytes)
	values := parseInputs(content)
	cfg, err := buildConfig(values)
	if err != nil {
		return Strategy{}, fmt.Errorf("load Pine strategy %q: %w", pinePath, err)
	}

	return Strategy{
		PinePath: pinePath,
		Title:    parseStrategyTitle(content),
		Config:   cfg,
	}, nil
}

func symbolFromFileName(name string) string {
	name = strings.TrimSpace(filepath.Base(name))
	if name == "" {
		return ""
	}

	name = strings.TrimSuffix(name, filepath.Ext(name))
	if name == "" {
		return ""
	}

	for i, r := range name {
		if r == '_' || r == '-' {
			name = name[:i]
			break
		}
	}

	name = strings.ToUpper(strings.TrimSpace(name))
	if name == "" {
		return ""
	}

	for _, r := range name {
		if (r < 'A' || r > 'Z') && (r < '0' || r > '9') {
			return ""
		}
	}

	return name
}

func parseInputs(content string) map[string]string {
	matches := inputPattern.FindAllStringSubmatch(content, -1)
	values := make(map[string]string, len(matches))
	for _, match := range matches {
		values[match[1]] = strings.TrimSpace(match[3])
	}
	return values
}

func buildConfig(values map[string]string) (srbreakout.Config, error) {
	cfg := srbreakout.DefaultConfig()

	var err error
	if cfg.EnableSignals, err = getBool(values, "i_signals"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.LookbackBars, err = getInt(values, "i_lookback"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.PriceBuckets, err = getInt(values, "i_buckets"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.MergeDistance, err = getInt(values, "i_merge"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.ZoneActiveThresholdPct, err = getFloat(values, "i_active_pct"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.MaxZoneWidthBuckets, err = getInt(values, "i_max_zone_w"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.WeakMin, err = getInt(values, "i_weak_min"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.MediumMin, err = getInt(values, "i_medium_min"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.StrongMin, err = getInt(values, "i_strong_min"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.MajorMin, err = getInt(values, "i_major_min"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.MinZoneStrengthToSignal, err = getInt(values, "i_min_signal"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.MinConsolidationBars, err = getInt(values, "i_min_consol"); err != nil {
		return srbreakout.Config{}, err
	}
	if confirmationBars, ok, parseErr := getOptionalInt(values, "i_confirm_bars"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.ConfirmationBars = confirmationBars
	}
	if cfg.ConfirmationBars == 0 {
		requireConfirmation, ok, boolErr := getOptionalBool(values, "i_confirm")
		if boolErr != nil {
			return srbreakout.Config{}, boolErr
		}
		if ok && requireConfirmation {
			cfg.ConfirmationBars = 1
		}
	}
	cfg.RequireConfirmation = cfg.ConfirmationBars > 0
	if breakoutMargin, ok, parseErr := getOptionalFloat(values, "i_bo_margin"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.BreakoutMarginBuckets = breakoutMargin
	}
	if cfg.MinBreakoutDistancePct, err = getFloat(values, "i_min_break_pct"); err != nil {
		return srbreakout.Config{}, err
	}
	if cooldownBars, ok, parseErr := getOptionalInt(values, "i_cooldown"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.FakeoutCooldownBars = cooldownBars
	}
	if cfg.TradeLongs, err = getBool(values, "i_trade_long"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.TradeShorts, err = getBool(values, "i_trade_short"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.MinTPDistancePct, err = getFloat(values, "i_min_tp_pct"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.MinStopLossTicks, err = getInt(values, "i_min_sl"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.MinRiskRewardMultiplier, err = getFloat(values, "i_min_rr"); err != nil {
		return srbreakout.Config{}, err
	}
	if cfg.TradingSession, err = getString(values, "i_session"); err != nil {
		return srbreakout.Config{}, err
	}
	if maxEntryGap, ok, parseErr := getOptionalFloat(values, "i_max_gap_mult"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.MaxEntryGapMultiplier = maxEntryGap
	}
	if maxStopLoss, ok, parseErr := getOptionalFloat(values, "i_max_sl_pts"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.MaxStopLossPoints = maxStopLoss
	}
	if waitForRetest, ok, parseErr := getOptionalBool(values, "i_use_retest"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.WaitForRetest = waitForRetest
	}
	if retestTimeout, ok, parseErr := getOptionalInt(values, "i_retest_timeout"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.RetestTimeoutBars = retestTimeout
	}
	if bodyConfirmed, ok, parseErr := getOptionalBool(values, "i_body_confirm"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.BodyConfirmedBreakout = bodyConfirmed
	}
	if trendBias, ok, parseErr := getOptionalBool(values, "i_trend_bias"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.TrendBias = trendBias
	}
	if trendLB, ok, parseErr := getOptionalInt(values, "i_trend_lb"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.TrendLookbackBars = trendLB
	}
	if trendMargin, ok, parseErr := getOptionalFloat(values, "i_trend_margin"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.TrendNeutralBandPct = trendMargin
	}
	if useFB, ok, parseErr := getOptionalBool(values, "i_use_fb"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.UseFalseBreakoutExit = useFB
	}
	if fbBars, ok, parseErr := getOptionalInt(values, "i_fb_bars"); parseErr != nil {
		return srbreakout.Config{}, parseErr
	} else if ok {
		cfg.FalseBreakoutBars = fbBars
	}

	return cfg, nil
}

func parseStrategyTitle(content string) string {
	for _, prefix := range []string{"strategy('", "strategy(\""} {
		start := strings.Index(content, prefix)
		if start < 0 {
			continue
		}

		titleStart := start + len(prefix)
		quote := prefix[len(prefix)-1:]
		titleEnd := strings.Index(content[titleStart:], quote)
		if titleEnd < 0 {
			continue
		}
		return content[titleStart : titleStart+titleEnd]
	}

	return ""
}

func getInt(values map[string]string, key string) (int, error) {
	value, err := getRaw(values, key)
	if err != nil {
		return 0, err
	}

	parsed, err := strconv.Atoi(value)
	if err != nil {
		return 0, fmt.Errorf("%s: parse int %q: %w", key, value, err)
	}
	return parsed, nil
}

func getFloat(values map[string]string, key string) (float64, error) {
	value, err := getRaw(values, key)
	if err != nil {
		return 0, err
	}

	parsed, err := strconv.ParseFloat(value, 64)
	if err != nil {
		return 0, fmt.Errorf("%s: parse float %q: %w", key, value, err)
	}
	return parsed, nil
}

func getBool(values map[string]string, key string) (bool, error) {
	value, err := getRaw(values, key)
	if err != nil {
		return false, err
	}

	switch strings.ToLower(value) {
	case "true":
		return true, nil
	case "false":
		return false, nil
	default:
		return false, fmt.Errorf("%s: parse bool %q", key, value)
	}
}

func getString(values map[string]string, key string) (string, error) {
	value, err := getRaw(values, key)
	if err != nil {
		return "", err
	}
	return strings.Trim(value, `"'`), nil
}

func getOptionalInt(values map[string]string, key string) (int, bool, error) {
	value, ok := values[key]
	if !ok {
		return 0, false, nil
	}

	parsed, err := strconv.Atoi(strings.TrimSpace(value))
	if err != nil {
		return 0, true, fmt.Errorf("%s: parse int %q: %w", key, value, err)
	}
	return parsed, true, nil
}

func getOptionalFloat(values map[string]string, key string) (float64, bool, error) {
	value, ok := values[key]
	if !ok {
		return 0, false, nil
	}

	parsed, err := strconv.ParseFloat(strings.TrimSpace(value), 64)
	if err != nil {
		return 0, true, fmt.Errorf("%s: parse float %q: %w", key, value, err)
	}
	return parsed, true, nil
}

func getOptionalBool(values map[string]string, key string) (bool, bool, error) {
	value, ok := values[key]
	if !ok {
		return false, false, nil
	}

	switch strings.ToLower(strings.TrimSpace(value)) {
	case "true":
		return true, true, nil
	case "false":
		return false, true, nil
	default:
		return false, true, fmt.Errorf("%s: parse bool %q", key, value)
	}
}

func getRaw(values map[string]string, key string) (string, error) {
	value, ok := values[key]
	if !ok {
		return "", fmt.Errorf("missing Pine input %q", key)
	}
	return strings.TrimSpace(value), nil
}
