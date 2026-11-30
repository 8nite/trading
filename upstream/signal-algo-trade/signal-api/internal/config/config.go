package config

import (
	"errors"
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"
)

const (
	defaultAddr            = ":8080"
	defaultDataFile        = "/data/signals.jsonl"
	defaultStrategyDir     = "strategy"
	defaultSignalTTL       = 5 * time.Minute
	defaultMaxSignalAge    = 24 * time.Hour
	defaultMaxHistoryLimit = 100
	defaultStrategyID      = "sr-breakout-v1"
	defaultBootstrapBars   = 600

	// EA defaults — executor
	defaultEALots                       = 0.01
	defaultEASlippage                   = 10
	defaultEAMagicNumber                = 26032601
	defaultEAQuarantineMagicNumber      = 26032602
	defaultEAOneTradeAtATime            = true
	defaultEAMaxRiskPct                 = 1.0
	defaultEAPollIntervalSeconds        = 5
	defaultEAExecPollSeconds          = 1
	defaultEANoSignalLogIntervalSec     = 60
	defaultEAManagedTradeLogIntervalSec = 60
	defaultEASyncIntervalSeconds        = 15
	defaultEACloseNonManagedOrders      = true

	// EA defaults — collector
	defaultEAMaxCatchupBars          = 300
	defaultEAErrorLogIntervalSeconds = 60

	// EA defaults — shared
	defaultEAInstrumentRefreshMin    = 5
	defaultEAMaxRetries              = 3
	defaultEARetryDelayMs            = 1000
	defaultEALogFlushIntervalSeconds = 30
	defaultEAEnableDebugLogs         = true

	// Risk engine defaults
	// MaxPositionsPerSymbol=1: S&R breakout should hold at most one position per symbol.
	// MinSignalInterval=120s: prevents duplicate signals from the same zone being re-detected
	//     each ingest cycle (observed May 27: XAUUSD generated same breakout repeatedly).
	// MaxNotionalPerSymbol=0: disabled — notional depends on executor lot size configuration.
	defaultRiskMaxPositionsPerSymbol = 1
	defaultRiskMinSignalIntervalSec  = 120
	defaultRiskMaxNotionalPerSymbol  = 0.0

	// Risk gate defaults (architecture B1)
	// RISK_GATE_ENABLED defaults OFF — zero behavior change when off.
	defaultRiskGateEnabled          = false
	defaultRiskGateLotPrecisionPolicy  = "clamp"
	defaultRiskGateCloseExceedsPolicy  = "clamp"

	// Quarantine lane defaults — losing-pattern flow the EA tags with the
	// quarantine magic instead of blocking. Empty lanes = zero behavior
	// change (nothing tagged). Mult scales suggested lots for the lane.
	defaultQuarantineLotMult = 0.5
)

type Config struct {
	Addr                 string
	DataFile             string
	StrategyDir          string
	PublisherAPIKey      string
	ConsumerAPIKey       string
	AdminAPIKey          string
	DefaultSignalTTL     time.Duration
	MaxSignalAge         time.Duration
	MaxHistoryLimit      int
	Instruments          []string
	CollectorInstruments []string
	StrategyID           string
	BootstrapBars        int

	// EA runtime config served via GET /api/v1/config
	EALots                       float64
	EASlippage                   int
	EAMagicNumber                int
	EAQuarantineMagicNumber      int
	EAOneTradeAtATime            bool
	EAMaxRiskPct                 float64
	EAPollIntervalSeconds        int
	EAExecPollSeconds            int
	EANoSignalLogIntervalSec     int
	EAManagedTradeLogIntervalSec int
	EASyncIntervalSeconds        int
	EACloseNonManagedOrders      bool
	EAMaxCatchupBars             int
	EAErrorLogIntervalSeconds    int
	EAInstrumentRefreshMin       int
	EAMaxRetries                 int
	EARetryDelayMs               int
	EALogFlushIntervalSeconds    int
	EAEnableDebugLogs            bool

	// Risk engine configuration
	RiskMaxPositionsPerSymbol int
	RiskMinSignalInterval     time.Duration
	RiskMaxNotionalPerSymbol  float64

	// Risk gate configuration (architecture B1, RISK_GATE_ENABLED default OFF)
	RiskGateEnabled          bool
	RiskGateMaxNotionalPerSymbol float64
	RiskGateMaxDailySignals     int
	RiskGateDuplicateWindow     time.Duration
	RiskGateRateLimitN          int
	RiskGateRateLimitWindow      time.Duration
	RiskGateLotPrecisionPolicy  string
	RiskGateCloseExceedsPolicy  string
	TradingStateFile            string
	TradingStateOverride         string

	// Quarantine lane: losing-pattern flow tagged for the EA's quarantine
	// magic instead of blocked. Lanes map SYMBOL -> set of directions
	// (e.g. {"XAUUSD": {"LONG": true}}). Empty = nothing quarantined.
	QuarantineLanes   map[string]map[string]bool
	QuarantineLotMult float64

	// Per-symbol sizing overrides (SPX500 improvement 2026-10-28). All
	// empty = zero behavior change (nothing scaled, capped, or cooled).
	// EA_SYMBOL_RISK_MULT="SPX500:0.5": scales the risk budget.
	// EA_SYMBOL_RISK_CAP_USD="SPX500:40": max designed-risk dollars/signal.
	// EA_LOSS_COOLDOWN="SPX500:2h": post-loss same-direction re-entry block.
	SymbolRiskMults  map[string]float64
	SymbolRiskCapUSD map[string]float64
	LossCooldowns    map[string]time.Duration
}

func Load() (Config, error) {
	instruments := parseInstruments(os.Getenv("INSTRUMENTS"))

	cfg := Config{
		Addr:                 getEnv("SERVER_ADDR", defaultAddr),
		DataFile:             getEnv("DATA_FILE", defaultDataFile),
		StrategyDir:          getEnv("STRATEGY_DIR", defaultStrategyDir),
		PublisherAPIKey:      os.Getenv("PUBLISHER_API_KEY"),
		ConsumerAPIKey:       os.Getenv("CONSUMER_API_KEY"),
		AdminAPIKey:          os.Getenv("ADMIN_API_KEY"),
		DefaultSignalTTL:     defaultSignalTTL,
		MaxSignalAge:         defaultMaxSignalAge,
		MaxHistoryLimit:      defaultMaxHistoryLimit,
		Instruments:          instruments,
		CollectorInstruments: parseInstruments(os.Getenv("COLLECTOR_INSTRUMENTS")),
		StrategyID:           getEnv("STRATEGY_ID", defaultStrategyID),
		BootstrapBars:        defaultBootstrapBars,

		EALots:                       defaultEALots,
		EASlippage:                   defaultEASlippage,
		EAMagicNumber:                defaultEAMagicNumber,
		EAOneTradeAtATime:            defaultEAOneTradeAtATime,
		EAMaxRiskPct:                 defaultEAMaxRiskPct,
		EAPollIntervalSeconds:        defaultEAPollIntervalSeconds,
		EAExecPollSeconds:            defaultEAExecPollSeconds,
		EANoSignalLogIntervalSec:     defaultEANoSignalLogIntervalSec,
		EAManagedTradeLogIntervalSec: defaultEAManagedTradeLogIntervalSec,
		EASyncIntervalSeconds:        defaultEASyncIntervalSeconds,
		EACloseNonManagedOrders:      defaultEACloseNonManagedOrders,
		EAMaxCatchupBars:             defaultEAMaxCatchupBars,
		EAErrorLogIntervalSeconds:    defaultEAErrorLogIntervalSeconds,
		EAInstrumentRefreshMin:       defaultEAInstrumentRefreshMin,
		EAMaxRetries:                 defaultEAMaxRetries,
		EARetryDelayMs:               defaultEARetryDelayMs,
		EALogFlushIntervalSeconds:    defaultEALogFlushIntervalSeconds,
		EAEnableDebugLogs:            defaultEAEnableDebugLogs,

		RiskMaxPositionsPerSymbol: defaultRiskMaxPositionsPerSymbol,
		RiskMaxNotionalPerSymbol:  defaultRiskMaxNotionalPerSymbol,
	}

	var err error
	if cfg.DefaultSignalTTL, err = getDurationEnv("DEFAULT_SIGNAL_TTL", defaultSignalTTL); err != nil {
		return Config{}, fmt.Errorf("DEFAULT_SIGNAL_TTL: %w", err)
	}

	if cfg.MaxSignalAge, err = getDurationEnv("MAX_SIGNAL_AGE", defaultMaxSignalAge); err != nil {
		return Config{}, fmt.Errorf("MAX_SIGNAL_AGE: %w", err)
	}

	if cfg.MaxHistoryLimit, err = getIntEnv("MAX_HISTORY_LIMIT", defaultMaxHistoryLimit); err != nil {
		return Config{}, fmt.Errorf("MAX_HISTORY_LIMIT: %w", err)
	}

	if cfg.MaxHistoryLimit <= 0 {
		return Config{}, errors.New("MAX_HISTORY_LIMIT must be greater than zero")
	}

	if cfg.PublisherAPIKey == "" {
		return Config{}, errors.New("PUBLISHER_API_KEY is required")
	}

	if cfg.ConsumerAPIKey == "" {
		return Config{}, errors.New("CONSUMER_API_KEY is required")
	}

	// EA config overrides (all optional)
	if cfg.EALots, err = getFloat64Env("EA_LOTS", defaultEALots); err != nil {
		return Config{}, fmt.Errorf("EA_LOTS: %w", err)
	}
	if cfg.EASlippage, err = getIntEnv("EA_SLIPPAGE", defaultEASlippage); err != nil {
		return Config{}, fmt.Errorf("EA_SLIPPAGE: %w", err)
	}
	if cfg.EAMagicNumber, err = getIntEnv("EA_MAGIC_NUMBER", defaultEAMagicNumber); err != nil {
		return Config{}, fmt.Errorf("EA_MAGIC_NUMBER: %w", err)
	}
	if cfg.EAQuarantineMagicNumber, err = getIntEnv("EA_QUARANTINE_MAGIC_NUMBER", defaultEAQuarantineMagicNumber); err != nil {
		return Config{}, fmt.Errorf("EA_QUARANTINE_MAGIC_NUMBER: %w", err)
	}
	cfg.QuarantineLanes = parseQuarantineLanes(os.Getenv("QUARANTINE_LANES"))
	if cfg.QuarantineLotMult, err = getFloat64Env("QUARANTINE_LOT_MULT", defaultQuarantineLotMult); err != nil {
		return Config{}, fmt.Errorf("QUARANTINE_LOT_MULT: %w", err)
	}
	// Per-symbol sizing overrides (SPX500 improvement 2026-10-28). Parsers
	// skip malformed entries fail-open (that symbol's override stays off)
	// so a typo can't block engine start — same convention as lanes above.
	cfg.SymbolRiskMults = parseSymbolFloatMap(os.Getenv("EA_SYMBOL_RISK_MULT"))
	cfg.SymbolRiskCapUSD = parseSymbolFloatMap(os.Getenv("EA_SYMBOL_RISK_CAP_USD"))
	cfg.LossCooldowns = parseSymbolDurationMap(os.Getenv("EA_LOSS_COOLDOWN"))
	cfg.EAOneTradeAtATime = getBoolEnv("EA_ONE_TRADE_AT_A_TIME", defaultEAOneTradeAtATime)
	if cfg.EAMaxRiskPct, err = getFloat64Env("EA_MAX_RISK_PCT", defaultEAMaxRiskPct); err != nil {
		return Config{}, fmt.Errorf("EA_MAX_RISK_PCT: %w", err)
	}
	if cfg.EAPollIntervalSeconds, err = getIntEnv("EA_POLL_INTERVAL_SECONDS", defaultEAPollIntervalSeconds); err != nil {
		return Config{}, fmt.Errorf("EA_POLL_INTERVAL_SECONDS: %w", err)
	}
	if cfg.EAExecPollSeconds, err = getIntEnv("EA_EXEC_POLL_SECONDS", defaultEAExecPollSeconds); err != nil {
		return Config{}, fmt.Errorf("EA_EXEC_POLL_SECONDS: %w", err)
	}
	if cfg.EANoSignalLogIntervalSec, err = getIntEnv("EA_NO_SIGNAL_LOG_INTERVAL_SEC", defaultEANoSignalLogIntervalSec); err != nil {
		return Config{}, fmt.Errorf("EA_NO_SIGNAL_LOG_INTERVAL_SEC: %w", err)
	}
	if cfg.EAManagedTradeLogIntervalSec, err = getIntEnv("EA_MANAGED_TRADE_LOG_INTERVAL_SEC", defaultEAManagedTradeLogIntervalSec); err != nil {
		return Config{}, fmt.Errorf("EA_MANAGED_TRADE_LOG_INTERVAL_SEC: %w", err)
	}
	if cfg.EASyncIntervalSeconds, err = getIntEnv("EA_SYNC_INTERVAL_SECONDS", defaultEASyncIntervalSeconds); err != nil {
		return Config{}, fmt.Errorf("EA_SYNC_INTERVAL_SECONDS: %w", err)
	}
	cfg.EACloseNonManagedOrders = getBoolEnv("EA_CLOSE_NON_MANAGED_ORDERS", defaultEACloseNonManagedOrders)
	if cfg.EAMaxCatchupBars, err = getIntEnv("EA_MAX_CATCHUP_BARS", defaultEAMaxCatchupBars); err != nil {
		return Config{}, fmt.Errorf("EA_MAX_CATCHUP_BARS: %w", err)
	}
	if cfg.EAErrorLogIntervalSeconds, err = getIntEnv("EA_ERROR_LOG_INTERVAL_SECONDS", defaultEAErrorLogIntervalSeconds); err != nil {
		return Config{}, fmt.Errorf("EA_ERROR_LOG_INTERVAL_SECONDS: %w", err)
	}
	if cfg.EAInstrumentRefreshMin, err = getIntEnv("EA_INSTRUMENT_REFRESH_MIN", defaultEAInstrumentRefreshMin); err != nil {
		return Config{}, fmt.Errorf("EA_INSTRUMENT_REFRESH_MIN: %w", err)
	}
	if cfg.EAMaxRetries, err = getIntEnv("EA_MAX_RETRIES", defaultEAMaxRetries); err != nil {
		return Config{}, fmt.Errorf("EA_MAX_RETRIES: %w", err)
	}
	if cfg.EARetryDelayMs, err = getIntEnv("EA_RETRY_DELAY_MS", defaultEARetryDelayMs); err != nil {
		return Config{}, fmt.Errorf("EA_RETRY_DELAY_MS: %w", err)
	}
	if cfg.EALogFlushIntervalSeconds, err = getIntEnv("EA_LOG_FLUSH_INTERVAL_SECONDS", defaultEALogFlushIntervalSeconds); err != nil {
		return Config{}, fmt.Errorf("EA_LOG_FLUSH_INTERVAL_SECONDS: %w", err)
	}
	cfg.EAEnableDebugLogs = getBoolEnv("EA_ENABLE_DEBUG_LOGS", defaultEAEnableDebugLogs)

	// Risk engine config overrides
	if cfg.RiskMaxPositionsPerSymbol, err = getIntEnv("RISK_MAX_POSITIONS_PER_SYMBOL", defaultRiskMaxPositionsPerSymbol); err != nil {
		return Config{}, fmt.Errorf("RISK_MAX_POSITIONS_PER_SYMBOL: %w", err)
	}
	if riskIntervalSec, envErr := getIntEnv("RISK_MIN_SIGNAL_INTERVAL_SEC", defaultRiskMinSignalIntervalSec); envErr != nil {
		return Config{}, fmt.Errorf("RISK_MIN_SIGNAL_INTERVAL_SEC: %w", envErr)
	} else {
		cfg.RiskMinSignalInterval = time.Duration(riskIntervalSec) * time.Second
	}
	if cfg.RiskMaxNotionalPerSymbol, err = getFloat64Env("RISK_MAX_NOTIONAL_PER_SYMBOL", defaultRiskMaxNotionalPerSymbol); err != nil {
		return Config{}, fmt.Errorf("RISK_MAX_NOTIONAL_PER_SYMBOL: %w", err)
	}

	// Risk gate config (architecture B1). RISK_GATE_ENABLED defaults OFF.
	cfg.RiskGateEnabled = getBoolEnv("RISK_GATE_ENABLED", defaultRiskGateEnabled)
	if cfg.RiskGateMaxNotionalPerSymbol, err = getFloat64Env("RISK_GATE_MAX_NOTIONAL_PER_SYMBOL", 0); err != nil {
		return Config{}, fmt.Errorf("RISK_GATE_MAX_NOTIONAL_PER_SYMBOL: %w", err)
	}
	if cfg.RiskGateMaxDailySignals, err = getIntEnv("RISK_GATE_MAX_DAILY_SIGNALS", 0); err != nil {
		return Config{}, fmt.Errorf("RISK_GATE_MAX_DAILY_SIGNALS: %w", err)
	}
	if cfg.RiskGateDuplicateWindow, err = getDurationEnv("RISK_GATE_DUPLICATE_WINDOW", 0); err != nil {
		return Config{}, fmt.Errorf("RISK_GATE_DUPLICATE_WINDOW: %w", err)
	}
	if cfg.RiskGateRateLimitN, err = getIntEnv("RISK_GATE_RATE_LIMIT_N", 0); err != nil {
		return Config{}, fmt.Errorf("RISK_GATE_RATE_LIMIT_N: %w", err)
	}
	if cfg.RiskGateRateLimitWindow, err = getDurationEnv("RISK_GATE_RATE_LIMIT_WINDOW", 0); err != nil {
		return Config{}, fmt.Errorf("RISK_GATE_RATE_LIMIT_WINDOW: %w", err)
	}
	cfg.RiskGateLotPrecisionPolicy = getEnv("RISK_GATE_LOT_PRECISION_POLICY", defaultRiskGateLotPrecisionPolicy)
	cfg.RiskGateCloseExceedsPolicy = getEnv("RISK_GATE_CLOSE_EXCEEDS_POLICY", defaultRiskGateCloseExceedsPolicy)
	cfg.TradingStateFile = os.Getenv("TRADING_STATE_FILE")
	cfg.TradingStateOverride = os.Getenv("TRADING_STATE")

	return cfg, nil
}

func parseInstruments(raw string) []string {
	var out []string
	for _, part := range strings.Split(raw, ",") {
		sym := strings.ToUpper(strings.TrimSpace(part))
		if sym != "" {
			out = append(out, sym)
		}
	}
	return out
}

// parseQuarantineLanes parses QUARANTINE_LANES="XAUUSD:LONG,BTCUSD:LONG" into
// SYMBOL -> direction-set. Malformed entries are skipped (fail-open: that
// lane stays live rather than blocking deploys on a typo).
func parseQuarantineLanes(raw string) map[string]map[string]bool {
	out := map[string]map[string]bool{}
	for _, part := range strings.Split(raw, ",") {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		kv := strings.SplitN(part, ":", 2)
		if len(kv) != 2 {
			continue
		}
		sym := strings.ToUpper(strings.TrimSpace(kv[0]))
		dir := strings.ToUpper(strings.TrimSpace(kv[1]))
		if sym == "" || (dir != "LONG" && dir != "SHORT") {
			continue
		}
		if out[sym] == nil {
			out[sym] = map[string]bool{}
		}
		out[sym][dir] = true
	}
	return out
}

// parseSymbolFloatMap parses "SYM:value,SYM:value" (e.g. "SPX500:0.5").
// Malformed or non-positive entries are skipped (fail-open: that symbol's
// override stays off rather than blocking deploys on a typo).
func parseSymbolFloatMap(raw string) map[string]float64 {
	out := map[string]float64{}
	for _, part := range strings.Split(raw, ",") {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		kv := strings.SplitN(part, ":", 2)
		if len(kv) != 2 {
			continue
		}
		sym := strings.ToUpper(strings.TrimSpace(kv[0]))
		val, err := strconv.ParseFloat(strings.TrimSpace(kv[1]), 64)
		if sym == "" || err != nil || val <= 0 {
			continue
		}
		out[sym] = val
	}
	return out
}

// parseSymbolDurationMap parses "SYM:duration,SYM:duration" (e.g.
// "SPX500:2h"). Malformed or non-positive entries are skipped (fail-open).
func parseSymbolDurationMap(raw string) map[string]time.Duration {
	out := map[string]time.Duration{}
	for _, part := range strings.Split(raw, ",") {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		kv := strings.SplitN(part, ":", 2)
		if len(kv) != 2 {
			continue
		}
		sym := strings.ToUpper(strings.TrimSpace(kv[0]))
		val, err := time.ParseDuration(strings.TrimSpace(kv[1]))
		if sym == "" || err != nil || val <= 0 {
			continue
		}
		out[sym] = val
	}
	return out
}

// SymbolRiskMult returns the per-symbol risk-budget multiplier (1.0 = off).
func (c Config) SymbolRiskMult(symbol string) float64 {
	if m, ok := c.SymbolRiskMults[strings.ToUpper(strings.TrimSpace(symbol))]; ok {
		return m
	}
	return 1.0
}

// RiskCapUSD returns the per-symbol max designed-risk dollars per
// signal (ok=false = uncapped).
func (c Config) RiskCapUSD(symbol string) (float64, bool) {
	cap, ok := c.SymbolRiskCapUSD[strings.ToUpper(strings.TrimSpace(symbol))]
	return cap, ok
}

// LossCooldown returns the post-loss same-direction re-entry block window
// (ok=false = no cooldown).
func (c Config) LossCooldown(symbol string) (time.Duration, bool) {
	window, ok := c.LossCooldowns[strings.ToUpper(strings.TrimSpace(symbol))]
	return window, ok
}
// IsQuarantineLane reports whether a symbol+direction belongs to the
// quarantine lane (losing-pattern flow, tagged not blocked). CLOSE-action
// callers pass the position direction; empty direction never matches.
func (c Config) IsQuarantineLane(symbol, direction string) bool {
	if len(c.QuarantineLanes) == 0 {
		return false
	}
	dirs, ok := c.QuarantineLanes[strings.ToUpper(strings.TrimSpace(symbol))]
	if !ok {
		return false
	}
	return dirs[strings.ToUpper(strings.TrimSpace(direction))]
}

func getEnv(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}

func getDurationEnv(key string, fallback time.Duration) (time.Duration, error) {
	if value := os.Getenv(key); value != "" {
		return time.ParseDuration(value)
	}
	return fallback, nil
}

func getIntEnv(key string, fallback int) (int, error) {
	if value := os.Getenv(key); value != "" {
		parsed, err := strconv.Atoi(value)
		if err != nil {
			return 0, err
		}
		return parsed, nil
	}
	return fallback, nil
}

func getFloat64Env(key string, fallback float64) (float64, error) {
	if value := os.Getenv(key); value != "" {
		parsed, err := strconv.ParseFloat(value, 64)
		if err != nil {
			return 0, err
		}
		return parsed, nil
	}
	return fallback, nil
}

func getBoolEnv(key string, fallback bool) bool {
	value := os.Getenv(key)
	if value == "" {
		return fallback
	}
	parsed, err := strconv.ParseBool(value)
	if err != nil {
		return fallback
	}
	return parsed
}
