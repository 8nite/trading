package api

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"math"
	"net/http"
	"os"
	"slices"
	"strconv"
	"strings"
	"time"

	"signal-api/internal/config"
	"signal-api/internal/model"
	"signal-api/internal/risk"
	"signal-api/internal/riskgate"
	"signal-api/internal/store"
	strategyruntime "signal-api/internal/strategy/runtime"
	"signal-api/internal/strategy/srbreakout"
)

type Server struct {
	cfg        config.Config
	store      *store.FileStore
	logger     *slog.Logger
	strategies strategyruntime.Registry
	risk       *risk.Engine
	gate       *riskgate.Gate
}

type role string

const (
	rolePublisher role = "publisher"
	roleConsumer  role = "consumer"
	roleAdmin     role = "admin"
)

func New(cfg config.Config, signalStore *store.FileStore, logger *slog.Logger) (*Server, error) {
	strategies, err := strategyruntime.LoadDir(cfg.StrategyDir)
	if err != nil {
		return nil, err
	}

	for _, warning := range strategies.Warnings {
		logger.Warn("strategy loader warning", "warning", warning)
	}

	// Wire the package-level logger for srbreakout engine diagnostics.
	srbreakout.SetLogger(logger)

	return &Server{
		cfg:        cfg,
		store:      signalStore,
		logger:     logger,
		strategies: strategies,
		risk:       risk.NewEngine(cfg.RiskMaxPositionsPerSymbol, cfg.RiskMinSignalInterval, cfg.RiskMaxNotionalPerSymbol),
		gate: riskgate.NewGate(
			riskgate.GateConfig{
				MaxNotionalPerSymbol: cfg.RiskGateMaxNotionalPerSymbol,
				MaxDailySignals:      cfg.RiskGateMaxDailySignals,
				DuplicateWindow:      cfg.RiskGateDuplicateWindow,
				RateLimitN:          cfg.RiskGateRateLimitN,
				RateLimitWindow:     cfg.RiskGateRateLimitWindow,
				LotPrecisionPolicy:  cfg.RiskGateLotPrecisionPolicy,
				CloseExceedsPolicy:  cfg.RiskGateCloseExceedsPolicy,
			},
			signalStore,
			signalStore,
			riskgate.NewStateManager(cfg.TradingStateOverride, cfg.TradingStateFile),
		),
	}, nil
}

func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", s.handleHealth)
	mux.HandleFunc("GET /readyz", s.handleReady)
	mux.Handle("POST /api/v1/bars/ingest", s.requireRoles(http.HandlerFunc(s.handleIngestBars), rolePublisher, roleAdmin))
	mux.Handle("GET /api/v1/bars/history", s.requireRoles(http.HandlerFunc(s.handleBarsHistory), rolePublisher, roleAdmin))
	mux.Handle("POST /api/v1/signals", s.requireRoles(http.HandlerFunc(s.handlePublishSignal), rolePublisher, roleAdmin))
	mux.Handle("GET /api/v1/signals/poll", s.requireRoles(http.HandlerFunc(s.handlePollSignal), roleConsumer, roleAdmin))
	mux.Handle("POST /api/v1/signals/ack", s.requireRoles(http.HandlerFunc(s.handleAcknowledgeSignal), roleConsumer, roleAdmin))
	mux.Handle("POST /api/v1/signals/cancel", s.requireRoles(http.HandlerFunc(s.handleCancelSignal), rolePublisher, roleAdmin))
	mux.Handle("GET /api/v1/signals/history", s.requireRoles(http.HandlerFunc(s.handleHistory), rolePublisher, roleAdmin))
	mux.Handle("GET /api/v1/signals/{signalID}", s.requireRoles(http.HandlerFunc(s.handleGetSignal), rolePublisher, roleConsumer, roleAdmin))
	mux.Handle("POST /api/v1/logs", s.requireRoles(http.HandlerFunc(s.handleIngestLogs), rolePublisher, roleConsumer, roleAdmin))
	mux.Handle("GET /api/v1/logs", s.requireRoles(http.HandlerFunc(s.handleQueryLogs), rolePublisher, roleAdmin))
	mux.Handle("GET /api/v1/instruments", s.requireRoles(http.HandlerFunc(s.handleInstruments), rolePublisher, roleConsumer, roleAdmin))
	mux.Handle("GET /api/v1/config", s.requireRoles(http.HandlerFunc(s.handleConfig), rolePublisher, roleConsumer, roleAdmin))
	mux.Handle("POST /api/v1/positions/sync", s.requireRoles(http.HandlerFunc(s.handleSyncPositions), roleConsumer, roleAdmin))
	mux.Handle("GET /api/v1/positions", s.requireRoles(http.HandlerFunc(s.handleGetPositions), rolePublisher, roleAdmin))
	mux.Handle("POST /api/v1/symbol-spec", s.requireRoles(http.HandlerFunc(s.handleUpsertSymbolSpec), roleConsumer, roleAdmin))
	mux.Handle("GET /api/v1/symbol-spec", s.requireRoles(http.HandlerFunc(s.handleGetSymbolSpec), rolePublisher, roleConsumer, roleAdmin))
	mux.Handle("GET /api/v1/consumers", s.requireRoles(http.HandlerFunc(s.handleListConsumers), roleConsumer, roleAdmin))
	mux.Handle("POST /api/v1/exec/commands", s.requireRoles(http.HandlerFunc(s.handleEnqueueExecCommand), roleAdmin))
	mux.Handle("GET /api/v1/exec/commands/poll", s.requireRoles(http.HandlerFunc(s.handlePollExecCommands), roleConsumer, roleAdmin))
	mux.Handle("POST /api/v1/exec/results", s.requireRoles(http.HandlerFunc(s.handlePostExecResult), roleConsumer, roleAdmin))
	mux.Handle("GET /api/v1/exec/commands", s.requireRoles(http.HandlerFunc(s.handleListExecCommands), rolePublisher, roleAdmin))
	mux.Handle("POST /api/v1/admin/compact", s.requireRoles(http.HandlerFunc(s.handleCompact), roleAdmin))
	return s.logRequests(mux)
}

func (s *Server) handleHealth(w http.ResponseWriter, r *http.Request) {
	now := time.Now().UTC()
	stats := s.store.Stats()

	// Risk gate status (VAL-MT4-007): surface trading_state + gate enabled.
	// trading_state is always present (defaults to ACTIVE) so operators can
	// see the kill-switch state even when the gate is off (VAL-MT4-016
	// requires both fields present post-deploy with gate initially off).
	gateStatus := map[string]any{
		"enabled":       s.cfg.RiskGateEnabled,
		"trading_state": string(s.gate.State().Current()),
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"success": true,
		"status":  "ok",
		"store":   stats,
		"strategies": map[string]any{
			"dir":      s.strategies.Dir,
			"symbols":  s.strategies.Symbols(),
			"warnings": s.strategies.Warnings,
		},
		"risk_gate": gateStatus,
		"runtime":   s.runtimeHealth(now),
	})
}

func (s *Server) handleReady(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, map[string]any{
		"success": true,
		"status":  "ready",
	})
}

func (s *Server) runtimeHealth(now time.Time) map[string]any {
	symbols := append([]string(nil), s.cfg.Instruments...)
	if len(symbols) == 0 {
		symbols = s.strategies.Symbols()
	}

	barThreshold := 3 * time.Minute
	barStatuses := make(map[string]any, len(symbols))
	staleSymbols := make([]string, 0)
	freshSymbols := make([]string, 0)
	for _, symbol := range symbols {
		status, stale := s.latestBarHealth(symbol, "M1", now, barThreshold)
		barStatuses[symbol] = status
		if stale {
			staleSymbols = append(staleSymbols, symbol)
		} else {
			freshSymbols = append(freshSymbols, symbol)
		}
	}

	return map[string]any{
		"time_utc": now,
		"bars": map[string]any{
			"timeframe":             "M1",
			"stale_after_seconds":   int64(barThreshold / time.Second),
			"symbols":               barStatuses,
			"stale_symbols":         staleSymbols,
			"fresh_symbols":         freshSymbols,
			"all_symbols_fresh":     len(staleSymbols) == 0,
			"observed_symbol_count": len(symbols),
		},
		"agents": map[string]any{
			"collector": s.latestLogHealth("SignalBarCollector", now, 15*time.Minute),
			"executor":  s.latestLogHealth("SignalExecutor", now, 15*time.Minute),
			"trader":    s.latestLogHealth("SignalTrader", now, 15*time.Minute),
		},
	}
}

func (s *Server) latestBarHealth(symbol, timeframe string, now time.Time, staleAfter time.Duration) (map[string]any, bool) {
	bars := s.store.GetBars("", symbol, timeframe, 1)
	if len(bars) == 0 {
		return map[string]any{
			"observed":         false,
			"latest_open_time": nil,
			"age_seconds":      nil,
			"stale":            true,
		}, true
	}

	latest := bars[len(bars)-1]
	age := now.Sub(latest.OpenTime.UTC())
	if age < 0 {
		age = 0
	}
	stale := age > staleAfter

	return map[string]any{
		"observed":         true,
		"latest_open_time": latest.OpenTime.UTC(),
		"age_seconds":      int64(age / time.Second),
		"stale":            stale,
		"collector_id":     latest.CollectorID,
		"feed_id":          latest.FeedID,
	}, stale
}

func (s *Server) latestLogHealth(source string, now time.Time, staleAfter time.Duration) map[string]any {
	logs := s.store.QueryLogs(model.LogFilters{Source: source, Limit: 1}, now)
	if len(logs) == 0 {
		return map[string]any{
			"source":              source,
			"observed":            false,
			"healthy":             false,
			"last_log_at":         nil,
			"age_seconds":         nil,
			"stale_after_seconds": int64(staleAfter / time.Second),
			"ea_id":               "",
			"level":               "",
			"message":             "",
		}
	}

	latest := logs[0]
	age := now.Sub(latest.LoggedAt.UTC())
	if age < 0 {
		age = 0
	}

	return map[string]any{
		"source":              source,
		"observed":            true,
		"healthy":             age <= staleAfter,
		"last_log_at":         latest.LoggedAt.UTC(),
		"age_seconds":         int64(age / time.Second),
		"stale_after_seconds": int64(staleAfter / time.Second),
		"ea_id":               latest.EaID,
		"ea_version":          latest.EAVersion,
		"level":               latest.Level,
		"message":             latest.Message,
	}
}

func (s *Server) handleIngestBars(w http.ResponseWriter, r *http.Request) {
	var req model.IngestBarsRequest
	if err := decodeJSON(r, &req); err != nil {
		writeError(w, http.StatusBadRequest, err)
		return
	}

	if !s.collectorInstrumentEnabled(req.Symbol) {
		writeError(w, http.StatusBadRequest, fmt.Errorf("symbol %q is not enabled for ingest", strings.ToUpper(strings.TrimSpace(req.Symbol))))
		return
	}

	now := time.Now().UTC()
	traceID := buildTraceID(now)

	liveStrategyEnabled := s.instrumentEnabled(req.Symbol)
	var strategy strategyruntime.Strategy
	if liveStrategyEnabled {
		var ok bool
		strategy, ok = s.strategies.Lookup(req.Symbol)
		if !ok {
			writeError(w, http.StatusBadRequest, fmt.Errorf("no strategy configured for symbol %q", strings.ToUpper(strings.TrimSpace(req.Symbol))))
			return
		}
	}

	inserted, updated, err := s.store.UpsertBars(req, now)
	if err != nil {
		s.logger.Warn("bar ingest rejected",
			"trace_id", traceID,
			"symbol", strings.ToUpper(strings.TrimSpace(req.Symbol)),
			"error", err,
		)
		writeError(w, http.StatusBadRequest, err)
		return
	}

	// Aggregate M1 → H1 bars when M1 bars arrive, so H1 strategies have data.
	if strings.EqualFold(req.Timeframe, "M1") {
		s.aggregateAndUpsertH1(req, now)
	}

	// Determine which timeframe the strategy needs (H1 vs M1).
	strategyTimeframe := req.Timeframe
	if liveStrategyEnabled {
		strategyTimeframe = s.strategyTimeframe(strategy)
	}

	bars := s.store.GetBars(req.FeedID, req.Symbol, strategyTimeframe, 0)
	generatedSignals := make([]model.PublishSignalRequest, 0)
	scanDiag := srbreakout.ScanDiagnostics{}
	skippedStale := 0
	if liveStrategyEnabled {
		generatedSignals, scanDiag = srbreakout.GenerateSignals(req.StrategyID, bars, strategy.Config)
		// Drop signals whose signal_time predates the TTL window: the engine
		// can re-emit a stale breakout (zone coords drift as new bars arrive,
		// so fingerprint dedup never matches) and the EA can't act on it
		// anyway. Keeps the ingest loop from churning expired/too-old noise.
		// Counted as stale_skipped so monitors can tell "0 published because
		// stale" apart from an unaccounted pre-publish drop.
		freshSignals := generatedSignals[:0]
		for _, gs := range generatedSignals {
			if gs.SignalTime.Before(now.UTC().Add(-s.cfg.DefaultSignalTTL)) {
				skippedStale++
				s.logger.Debug("generated signal dropped (stale signal_time)",
					"trace_id", traceID,
					"symbol", strings.ToUpper(strings.TrimSpace(gs.Symbol)),
					"signal_time", gs.SignalTime.Format(time.RFC3339),
				)
				continue
			}
			freshSignals = append(freshSignals, gs)
		}
		generatedSignals = freshSignals
	}

	// Risk checks and signal publication with trace ID propagation.
	newSignals := make([]*model.Signal, 0)
	duplicateSignals := 0
	skippedTooOld := 0
	skippedExpired := 0
	skippedRisk := 0

	// Load active positions for risk checks.
	activePositions := s.store.GetPositions("")
	lastSignal := s.lastPublishedSignal(req.Symbol, strategyTimeframe)

	for _, generatedSignal := range generatedSignals {
		// Default Action to OPEN — the engine builds entry signals and omits
		// the field; sizing, gate, and risk checks all key on OPEN.
		if generatedSignal.Action == "" {
			generatedSignal.Action = model.SignalActionOpen
		}
		// Skip engine CLOSE signals when no matching open position exists in
		// the store (e.g., if the prior OPEN was skipped by cooldown or gate).
		if generatedSignal.Action == model.SignalActionClose &&
			!hasOpenPosition(activePositions, generatedSignal.Symbol, generatedSignal.Direction) {
			continue
		}
		// Tag the quarantine lane BEFORE gate/risk checks: the per-symbol
		// position cap counts same-lane opens only, so quarantine flow
		// never blocks live entries (and vice versa).
		s.tagQuarantineLane(&generatedSignal)
		// Loss cooldown (EA_LOSS_COOLDOWN): skip same-direction re-entry
		// while a fresh stopped trade for this symbol+direction exists.
		if skip, reason := s.cooldownActive(generatedSignal.Symbol, generatedSignal.Direction, generatedSignal.Action, now); skip {
			s.logger.Info("signal skipped: loss cooldown active",
				"trace_id", traceID,
				"symbol", strings.ToUpper(strings.TrimSpace(generatedSignal.Symbol)),
				"reason", reason,
			)
			skippedRisk++
			continue
		}
		// Risk gate check (only when RISK_GATE_ENABLED is on).
		if s.cfg.RiskGateEnabled {
			gateResult := s.gate.Check(generatedSignal, activePositions, now)
			if !gateResult.Allowed {
				s.logger.Info("signal denied by risk gate",
					"trace_id", traceID,
					"symbol", strings.ToUpper(strings.TrimSpace(generatedSignal.Symbol)),
					"denial_code", string(gateResult.DenialCode),
					"reason", gateResult.Reason,
				)
				skippedRisk++
				continue
			}
			if gateResult.ClampedLots != nil {
				generatedSignal.SuggestedLots = gateResult.ClampedLots
			}
		}

		// Pre-trade risk checks (skip before publish).
		if riskResult := s.risk.Check(generatedSignal, activePositions, lastSignal, now); !riskResult.Allowed {
			s.logger.Info("signal skipped by risk engine",
				"trace_id", traceID,
				"symbol", strings.ToUpper(strings.TrimSpace(req.Symbol)),
				"reason", riskResult.Reason,
			)
			skippedRisk++
			continue
		}

		// Compute SuggestedLots if the engine didn't pre-set it. The engine
		// is broker-agnostic so it can only set lots if it has balance/spec
		// context, which it doesn't — the API fills it in here using the
		// most recent consumer balance (any EA) and the symbol's spec.
		// Pass consumerID="" so computeSuggestedLots falls back to the
		// freshest known balance across all consumers — the publisher (bar
		// collector) doesn't know which EA will execute the signal.
		if generatedSignal.SuggestedLots == nil && generatedSignal.Action == model.SignalActionOpen &&
			generatedSignal.EntryPrice != nil && generatedSignal.StopLoss != nil {
			consumerID := r.URL.Query().Get("consumer_id")
			suggested, overBudget, reason := s.computeSuggestedLots(consumerID, generatedSignal.Symbol, *generatedSignal.EntryPrice, *generatedSignal.StopLoss)
			if suggested != nil {
				generatedSignal.SuggestedLots = suggested
				s.logger.Info("suggested_lots computed at ingest",
					"trace_id", traceID,
					"symbol", strings.ToUpper(strings.TrimSpace(generatedSignal.Symbol)),
					"entry", *generatedSignal.EntryPrice,
					"stop_loss", *generatedSignal.StopLoss,
					"suggested_lots", *suggested,
					"consumer_id", consumerID,
				)
			} else if reason != "" {
				// Log at INFO so missing-lot causes are visible
				// without enabling DEBUG (D11).
				s.logger.Info("suggested_lots not computed",
					"trace_id", traceID,
					"symbol", strings.ToUpper(strings.TrimSpace(generatedSignal.Symbol)),
					"reason", reason,
				)
			}
			// 1d: an over-budget signal must not publish — not even with
			// fallback lots, which are no smaller than the minimum.
			if overBudget {
				s.logger.Info("signal rejected: min lot exceeds risk budget",
					"trace_id", traceID,
					"symbol", strings.ToUpper(strings.TrimSpace(generatedSignal.Symbol)),
					"reason", reason,
				)
				skippedRisk++
				continue
			}
		}

		// Quarantine lane runs at reduced size (half lots by default).
		// Tagged above; scaled here once suggested lots are known.
		s.scaleQuarantineLots(&generatedSignal)

		signal, duplicate, err := s.store.Publish(generatedSignal, now)
		if err != nil {
			if errors.Is(err, store.ErrSignalTooOld) {
				skippedTooOld++
				continue
			}
			if errors.Is(err, store.ErrSignalExpired) {
				skippedExpired++
				continue
			}
			writeError(w, http.StatusInternalServerError, err)
			return
		}
		if duplicate {
			duplicateSignals++
			continue
		}
		newSignals = append(newSignals, signal)
		// Track most recent OPEN signal time for MinSignalInterval checks.
		if signal != nil && signal.Action != model.SignalActionClose {
			st := signal.SignalTime
			lastSignal = &st
		}
	}

	sym := strings.ToUpper(strings.TrimSpace(req.Symbol))
	s.logger.Info("bar ingest",
		"trace_id", traceID,
		"symbol", sym,
		"timeframe", req.Timeframe,
		"bars_received", len(req.Bars),
		"bars_inserted", inserted,
		"live_strategy", liveStrategyEnabled,
		"signals_generated", len(generatedSignals),
		"signals_published", len(newSignals),
		"signals_duplicate", duplicateSignals,
		"signals_risk_skipped", skippedRisk,
		"signals_stale_skipped", skippedStale,
	)
	if len(newSignals) > 0 {
		for _, sig := range newSignals {
			s.logger.Info("signal published",
				"trace_id", traceID,
				"symbol", sym,
				"signal_id", sig.ID,
				"direction", sig.Direction,
				"entry", sig.EntryPrice,
				"zone_low", sig.ZoneLow,
				"zone_high", sig.ZoneHigh,
				"strength", sig.Strength,
			)
		}
	}

	if liveStrategyEnabled {
		logMsg := fmt.Sprintf("trace_id=%s symbol=%s timeframe=%s bars_processed=%d cycles=%d zones=%d breakouts=%d signals=%d published=%d risk_skipped=%d session_skipped=%d duplicate_skipped=%d expired_skipped=%d too_old_skipped=%d stale_skipped=%d",
			traceID, sym, strategyTimeframe, scanDiag.BarsTotal, scanDiag.CyclesRun, scanDiag.ZonesFound, scanDiag.BreakoutsSeen, len(generatedSignals), len(newSignals), skippedRisk, scanDiag.SkippedNoSession, duplicateSignals, skippedExpired, skippedTooOld, skippedStale)
		if _, lerr := s.store.IngestLogs(model.IngestLogsRequest{
			Source:  "api-strategy-engine",
			Entries: []model.LogInput{{Level: model.LogLevelInfo, Message: logMsg}},
		}, now); lerr != nil {
			s.logger.Warn("engine log write failed", "error", lerr)
		}
	}

	writeJSON(w, http.StatusCreated, map[string]any{
		"success": true,
		"trace_id": traceID,
		"ingested": map[string]any{
			"received": len(req.Bars),
			"inserted": inserted,
			"updated":  updated,
		},
		"signals": map[string]any{
			"live_strategy_enabled": liveStrategyEnabled,
			"generated_total":       len(generatedSignals),
			"newly_published":       len(newSignals),
			"duplicate_skipped":     duplicateSignals,
			"expired_skipped":       skippedExpired,
			"too_old_skipped":       skippedTooOld,
			"stale_skipped":         skippedStale,
			"risk_skipped":          skippedRisk,
			"items":                 newSignals,
		},
	})
}

// lastPublishedSignal returns the signal_time of the most recent OPEN signal
// for a symbol/timeframe so CLOSE exits never block subsequent OPEN entries on
// MinSignalInterval.
func (s *Server) lastPublishedSignal(symbol, timeframe string) *time.Time {
	signals := s.store.List(model.HistoryFilters{
		Symbol:    symbol,
		Timeframe: timeframe,
		Limit:     10,
	})
	for _, sig := range signals {
		if sig.Action == model.SignalActionClose {
			continue
		}
		t := sig.SignalTime
		return &t
	}
	return nil
}

func hasOpenPosition(positions []model.Position, symbol string, direction model.Direction) bool {
	for _, pos := range positions {
		if pos.Status != model.PositionStatusOpen || !strings.EqualFold(pos.Symbol, symbol) {
			continue
		}
		if direction != "" && pos.Direction != direction {
			continue
		}
		return true
	}
	return false
}

// computeSuggestedLots derives an executor-facing lot size from the most
// recent consumer balance, the signal's stop loss, and the symbol's
// contract spec. Returns nil if any required input is missing — the EA
// will then fall back to its fixed configured lot.
//
// Math:
//
//	risk_cap       = balance * max_risk_pct / 100 * symbol_mult
//	sl_distance    = |entry - stop_loss|
//	risk_per_lot   = (sl_distance / tick_size) * tick_value
//	suggested_lots = risk_cap / risk_per_lot, clamped to [min_lot, max_lot],
//	                 then to the per-symbol risk cap, normalized to lot_step
//
// consumerID selects whose balance to use; pass "" to use any consumer's
// latest known balance as a fallback (the API tracks per-consumer).
func (s *Server) computeSuggestedLots(consumerID, symbol string, entryPrice, stopLoss float64) (*float64, bool, string) {
	if entryPrice <= 0 || stopLoss <= 0 {
		return nil, false, "entry_price or stop_loss is zero"
	}
	if s.cfg.EAMaxRiskPct <= 0 {
		return nil, false, "max_risk_pct_of_balance is disabled"
	}

	spec, ok := s.store.GetSymbolSpec(symbol)
	if !ok {
		return nil, false, "no symbol_spec registered for " + symbol
	}

	// Empty consumerID means "use the freshest known balance from any EA" —
	// the typical case at bar ingest where the publisher doesn't know which
	// consumer will pick up the signal. Falls through to per-consumer lookup
	// when one is supplied.
	var (
		balance   float64
		age       time.Duration
		lookupID  string
		haveBal   bool
	)
	if strings.TrimSpace(consumerID) == "" {
		lookupID, balance, _, age, haveBal = s.store.AnyConsumerBalance()
		if !haveBal {
			return nil, false, "no balance recorded for any consumer"
		}
	} else {
		var balOK bool
		balance, _, age, balOK = s.store.GetConsumerBalance(consumerID)
		if !balOK || balance <= 0 {
			return nil, false, "no balance recorded for consumer " + consumerID
		}
		lookupID = consumerID
	}
	if age > 5*time.Minute {
		s.logger.Warn("consumer balance is stale; using last known value",
			"consumer_id", lookupID,
			"balance_age_seconds", int(age.Seconds()),
		)
	}

	slDistance := entryPrice - stopLoss
	if slDistance < 0 {
		slDistance = -slDistance
	}
	if slDistance <= 0 {
		return nil, false, "stop_loss equals entry_price (zero distance)"
	}

	// Effective tick value (fill-verified 2026-09-06): the broker-reported
	// MODE_TICKVALUE is wrong by exactly 10x on WTI ($1.00 vs $0.10 across
	// 210 fills) and SPX500 ($0.01 vs $0.10 across 12 fills), in opposite
	// directions — while tick_size x contract_size matches every fill on
	// every symbol (XAUUSD/BTCUSD agree under both formulas). Prefer the
	// contract-implied value once the EA has reported a contract size
	// (v3.13+); older specs without one keep the previous behavior.
	tickValue := spec.TickValue
	if spec.ContractSize > 0 {
		tickValue = spec.TickSize * spec.ContractSize
	}

	riskPerLot := (slDistance / spec.TickSize) * tickValue
	if riskPerLot <= 0 {
		return nil, false, "computed risk_per_lot is zero (check tick_size/tick_value)"
	}

	riskCap := balance * s.cfg.EAMaxRiskPct / 100.0
	// Per-symbol risk multiplier (EA_SYMBOL_RISK_MULT, 2026-10-28): scales
	// one symbol's budget without touching the global percent.
	if mult := s.cfg.SymbolRiskMult(symbol); mult != 1.0 {
		riskCap *= mult
	}
	// 1d: reject when even the broker minimum exceeds the risk budget.
	// Without this, clamping publishes a min_lot signal the account cannot
	// afford — breaching the budget at the terminal (EA fallback lots are
	// no smaller). Callers treat overBudget as a risk-class refusal.
	minLotRisk := riskPerLot * spec.MinLot
	if minLotRisk > riskCap {
		return nil, true, fmt.Sprintf("min_lot %g risks %.2f over %.2f budget",
			spec.MinLot, minLotRisk, riskCap)
	}
	suggested := riskCap / riskPerLot

	// Clamp to broker min/max lot.
	if suggested < spec.MinLot {
		suggested = spec.MinLot
	}
	if suggested > spec.MaxLot {
		suggested = spec.MaxLot
	}
	// Per-symbol designed-risk cap (EA_SYMBOL_RISK_CAP_USD, 2026-10-28): no
	// single signal may risk more than cap dollars at its stop. Clamp (not
	// reject), mirroring the max-lot clamp above; the clamp is INFO-logged
	// so capped sizing stays visible in the log stream.
	if capUSD, ok := s.cfg.RiskCapUSD(symbol); ok {
		if maxByCap := capUSD / riskPerLot; suggested > maxByCap {
			from := suggested
			suggested = maxByCap
			s.logger.Info("suggested_lots clamped to per-symbol risk cap",
				"symbol", strings.ToUpper(strings.TrimSpace(symbol)),
				"from", from,
				"to", suggested,
				"cap_usd", capUSD,
			)
		}
	}
	// Normalize down to lot_step (never up — that would push risk over cap).
	if spec.LotStep > 0 {
		steps := math.Floor((suggested-spec.MinLot+1e-9) / spec.LotStep)
		suggested = spec.MinLot + steps*spec.LotStep
		if suggested < spec.MinLot {
			suggested = spec.MinLot
		}
	}

	suggested = math.Round(suggested*1e8) / 1e8 // 8dp precision, strip FP noise

	return &suggested, false, ""
}

// tagQuarantineLane sets req.Quarantine from QUARANTINE_LANES or for
// unvalidated external sources (social-svc). CLOSE-action signals are never
// quarantined — exits must always match live accounting.
func (s *Server) tagQuarantineLane(req *model.PublishSignalRequest) {
	if req.Action == model.SignalActionClose {
		req.Quarantine = false
		return
	}
	if strings.EqualFold(strings.TrimSpace(req.Source), "social-svc") {
		req.Quarantine = true
		return
	}
	req.Quarantine = s.cfg.IsQuarantineLane(req.Symbol, string(req.Direction))
}

// scaleQuarantineLots applies QUARANTINE_LOT_MULT to an already-computed
// suggested lot size, renormalized down to the broker lot step with a
// min_lot floor (the broker rejects below-minimum lots). No-op unless the
// request is quarantined with known lots.
func (s *Server) scaleQuarantineLots(req *model.PublishSignalRequest) {
	if !req.Quarantine || req.SuggestedLots == nil || *req.SuggestedLots <= 0 {
		return
	}
	from := *req.SuggestedLots
	scaled := from * s.cfg.QuarantineLotMult
	if spec, ok := s.store.GetSymbolSpec(req.Symbol); ok && spec.LotStep > 0 {
		if scaled < spec.MinLot {
			scaled = spec.MinLot
		}
		if scaled > spec.MaxLot {
			scaled = spec.MaxLot
		}
		steps := math.Floor((scaled-spec.MinLot+1e-9) / spec.LotStep)
		scaled = spec.MinLot + steps*spec.LotStep
		if scaled < spec.MinLot {
			scaled = spec.MinLot
		}
	}
	scaled = math.Round(scaled*1e8) / 1e8
	req.SuggestedLots = &scaled
	s.logger.Info("quarantine lane: scaled suggested_lots",
		"symbol", strings.ToUpper(strings.TrimSpace(req.Symbol)),
		"direction", string(req.Direction),
		"from", from,
		"to", scaled,
	)
}

// cooldownActive reports whether a new OPEN entry must be skipped: the
// symbol+direction has a CLOSED-at-loss position newer than the configured
// EA_LOSS_COOLDOWN window (Oct-02-style chop re-entries: three SPX500 SHORTs
// into one adverse move). CLOSE actions are never blocked — exits must
// always match live accounting.
func (s *Server) cooldownActive(symbol string, direction model.Direction, action model.SignalAction, now time.Time) (bool, string) {
	if action != model.SignalActionOpen {
		return false, ""
	}
	window, ok := s.cfg.LossCooldown(symbol)
	if !ok {
		return false, ""
	}
	cutoff := now.Add(-window)
	for _, p := range s.store.GetPositions("") {
		if !strings.EqualFold(p.Symbol, symbol) || p.Direction != direction {
			continue
		}
		if p.Status != model.PositionStatusClosed || p.CloseTime == nil || p.CloseTime.Before(cutoff) {
			continue
		}
		if p.Profit+p.Commission+p.Swap >= 0 {
			continue
		}
		return true, fmt.Sprintf("loss cooldown: %s %s stopped %.2f at %s, re-entry blocked for %s",
			strings.ToUpper(strings.TrimSpace(symbol)), direction, p.Profit+p.Commission+p.Swap,
			p.CloseTime.UTC().Format(time.RFC3339), window)
	}
	return false, ""
}

// buildTraceID generates a unique trace identifier for a single ingest pipeline invocation.
func buildTraceID(now time.Time) string {
	sum := sha256.Sum256([]byte(fmt.Sprintf("%s|%d", now.Format(time.RFC3339Nano), time.Now().UnixNano())))
	return "trace_" + now.Format("20060102T150405") + "_" + hex.EncodeToString(sum[:4])
}

func (s *Server) instrumentEnabled(symbol string) bool {
	if len(s.cfg.Instruments) == 0 {
		return true
	}

	symbol = strings.ToUpper(strings.TrimSpace(symbol))
	for _, configured := range s.cfg.Instruments {
		if strings.EqualFold(symbol, strings.TrimSpace(configured)) {
			return true
		}
	}
	return false
}

func (s *Server) collectorInstrumentEnabled(symbol string) bool {
	symbol = strings.ToUpper(strings.TrimSpace(symbol))
	if symbol == "" {
		return false
	}

	// Legacy behavior: if neither allowlist is configured, accept all.
	if len(s.cfg.Instruments) == 0 && len(s.cfg.CollectorInstruments) == 0 {
		return true
	}

	for _, configured := range s.cfg.Instruments {
		if strings.EqualFold(symbol, strings.TrimSpace(configured)) {
			return true
		}
	}
	for _, configured := range s.cfg.CollectorInstruments {
		if strings.EqualFold(symbol, strings.TrimSpace(configured)) {
			return true
		}
	}
	return false
}

func (s *Server) liveSymbols() []string {
	if len(s.cfg.Instruments) > 0 {
		return append([]string(nil), s.cfg.Instruments...)
	}
	return s.strategies.Symbols()
}

func (s *Server) collectorSymbols() []string {
	if len(s.cfg.CollectorInstruments) > 0 {
		return append([]string(nil), s.cfg.CollectorInstruments...)
	}
	return s.liveSymbols()
}

func (s *Server) handleBarsHistory(w http.ResponseWriter, r *http.Request) {
	limit := 200
	if rawLimit := strings.TrimSpace(r.URL.Query().Get("limit")); rawLimit != "" {
		parsedLimit, err := strconv.Atoi(rawLimit)
		if err != nil || parsedLimit <= 0 {
			writeError(w, http.StatusBadRequest, errors.New("limit must be a positive integer"))
			return
		}
		limit = parsedLimit
	}

	filters := model.BarFilters{
		FeedID:    strings.TrimSpace(r.URL.Query().Get("feed_id")),
		Symbol:    strings.TrimSpace(r.URL.Query().Get("symbol")),
		Timeframe: strings.TrimSpace(r.URL.Query().Get("timeframe")),
		Limit:     limit,
	}

	if filters.Symbol == "" {
		writeError(w, http.StatusBadRequest, errors.New("symbol is required"))
		return
	}
	if filters.Timeframe == "" {
		writeError(w, http.StatusBadRequest, errors.New("timeframe is required"))
		return
	}

	bars := s.store.ListBars(filters)
	writeJSON(w, http.StatusOK, map[string]any{
		"success": true,
		"count":   len(bars),
		"bars":    bars,
	})
}

func (s *Server) handlePublishSignal(w http.ResponseWriter, r *http.Request) {
	var req model.PublishSignalRequest
	if err := decodeJSON(r, &req); err != nil {
		writeError(w, http.StatusBadRequest, err)
		return
	}

	// Compute SuggestedLots if the publisher didn't supply one. The publisher
	// is usually the MT4 publisher EA, which doesn't have EA account balance,
	// so this is best-effort: the most recent consumer balance (any EA) is
	// used as a proxy. The publisher can override by setting suggested_lots.
	// Default Action to OPEN if not set — the publisher's MT4 EA omits it.
	if req.Action == "" {
		req.Action = model.SignalActionOpen
	}
	// 1d: the budget verdict is recorded here but enforced after the
	// validation/gate/risk checks below, so an invalid payload still gets
	// 400 (not 409) per the validation-order fix.
	var overBudgetReason string
	if req.SuggestedLots == nil && req.Action == model.SignalActionOpen &&
		req.EntryPrice != nil && req.StopLoss != nil {
		// Use any consumer's latest balance. The publisher (MT4 bar
		// collector, or the direct publish endpoint) usually doesn't know
		// which consumer will execute the signal; passing "" lets
		// computeSuggestedLots fall back to the freshest known balance.
		consumerID := r.URL.Query().Get("consumer_id")
		suggested, overBudget, reason := s.computeSuggestedLots(consumerID, req.Symbol, *req.EntryPrice, *req.StopLoss)
		if suggested != nil {
			req.SuggestedLots = suggested
			s.logger.Info("suggested_lots computed at publish",
				"symbol", req.Symbol, "suggested_lots", *suggested, "consumer_id", consumerID)
		} else if reason != "" {
			// Log at INFO so missing-lot causes are visible without
			// enabling DEBUG — this is why fixed-lot sizing went
			// undiagnosed for months (D11).
			s.logger.Info("suggested_lots not computed", "symbol", req.Symbol, "reason", reason)
		}
		if overBudget {
			overBudgetReason = reason
		}
	}

	now := time.Now().UTC()

	// --- Validation order fix (api-publish-validation-order) ---
	// Semantic validation and dedup MUST run before the risk engine check.
	// Otherwise a duplicate publish (same fingerprint) within the
	// min_signal_interval returns 409 instead of 200 duplicate:true,
	// and a semantically invalid payload returns 409 instead of 400.

	// Step 1: Semantic field validation (geometry, expires_at, signal_time age, etc.)
	normalized, err := s.store.NormalizePublishRequest(req, now)
	if err != nil {
		// On validation error, still check for duplicates via the
		// fingerprint — an already-published signal (even if expired
		// now) is a duplicate, not a validation failure.
		if normalized.Fingerprint != "" {
			if existing, ok := s.store.LookupFingerprint(normalized.Fingerprint); ok {
				writeJSON(w, http.StatusOK, map[string]any{
					"success":   true,
					"duplicate": true,
					"message":   "duplicate publish ignored",
					"signal":    existing,
				})
				return
			}
		}
		writeError(w, http.StatusBadRequest, err)
		return
	}

	// Step 2: Dedup/fingerprint check — idempotent, returns 200, not 409.
	if existing, duplicate := s.store.LookupFingerprint(normalized.Fingerprint); duplicate {
		writeJSON(w, http.StatusOK, map[string]any{
			"success":   true,
			"duplicate": true,
			"message":   "duplicate publish ignored",
			"signal":    existing,
		})
		return
	}

	// Step 2b: Risk gate check (only when RISK_GATE_ENABLED is on).
	// When off, zero behavior change — the existing risk engine runs as before.
	if s.cfg.RiskGateEnabled {
		activePositions := s.store.GetPositions("")
		gateResult := s.gate.Check(req, activePositions, now)
		if !gateResult.Allowed {
			s.logger.Info("publish denied by risk gate",
				"symbol", strings.ToUpper(strings.TrimSpace(req.Symbol)),
				"denial_code", string(gateResult.DenialCode),
				"reason", gateResult.Reason,
				"correlation_id", gateResult.CorrelationID,
			)
			writeJSON(w, http.StatusConflict, map[string]any{
				"success":         false,
				"denied":          true,
				"denial_code":     string(gateResult.DenialCode),
				"denial_reason":   gateResult.Reason,
				"correlation_id":  gateResult.CorrelationID,
			})
			return
		}
		// Apply lot clamping if the gate clamped the lot (precision or close-size).
		if gateResult.ClampedLots != nil {
			req.SuggestedLots = gateResult.ClampedLots
			normalized.SuggestedLots = gateResult.ClampedLots
		}
	}

	// Step 3: Risk engine check — only for genuinely NEW signals (not
	// duplicates) that passed semantic validation. CLOSE signals are exempt
	// from min_signal_interval (exiting a losing position must never be
	// blocked), enforced inside risk.Engine.Check.
	activePositions := s.store.GetPositions("")
	lastSignal := s.lastPublishedSignal(req.Symbol, req.Timeframe)
	if riskResult := s.risk.Check(req, activePositions, lastSignal, now); !riskResult.Allowed {
		s.logger.Info("external publish refused by risk engine",
			"symbol", strings.ToUpper(strings.TrimSpace(req.Symbol)),
			"reason", riskResult.Reason,
		)
		writeError(w, http.StatusConflict, fmt.Errorf("%s", riskResult.Reason))
		return
	}

	// 1d: reject when even the broker minimum exceeds the risk budget.
	// Publishing it would breach the budget at the terminal (EA fallback
	// lots are no smaller than the minimum). 409 matches the other
	// risk-class refusals above.
	if overBudgetReason != "" {
		s.logger.Info("external publish refused: min lot exceeds risk budget",
			"symbol", strings.ToUpper(strings.TrimSpace(req.Symbol)),
			"reason", overBudgetReason,
		)
		writeError(w, http.StatusConflict, fmt.Errorf("%s", overBudgetReason))
		return
	}

	// Quarantine lane: tag from QUARANTINE_LANES / social-svc + scale lots,
	// then sync onto the normalized signal committed below.
	s.tagQuarantineLane(&req)
	s.scaleQuarantineLots(&req)
	normalized.Quarantine = req.Quarantine
	normalized.SuggestedLots = req.SuggestedLots

	// Loss cooldown: same rule as the ingest path, but a manual publish
	// gets an explicit 409 with a denial code (not a silent skip).
	if skip, reason := s.cooldownActive(req.Symbol, req.Direction, req.Action, now); skip {
		cid := fmt.Sprintf("cooldown_%s", now.UTC().Format("20060102T150405.000000"))
		s.logger.Info("publish denied: loss cooldown active",
			"symbol", strings.ToUpper(strings.TrimSpace(req.Symbol)),
			"denial_code", string(riskgate.CooldownActive),
			"reason", reason,
			"correlation_id", cid,
		)
		writeJSON(w, http.StatusConflict, map[string]any{
			"success":         false,
			"denied":          true,
			"denial_code":     string(riskgate.CooldownActive),
			"denial_reason":   reason,
			"correlation_id":  cid,
		})
		return
	}

	// Step 4: Commit — the signal has passed all checks.
	signal, duplicate, err := s.store.CommitPublish(normalized)
	if err != nil {
		writeError(w, http.StatusBadRequest, err)
		return
	}

	status := http.StatusCreated
	message := "signal published"
	if duplicate {
		status = http.StatusOK
		message = "duplicate publish ignored"
	}

	writeJSON(w, status, map[string]any{
		"success":   true,
		"duplicate": duplicate,
		"message":   message,
		"signal":    signal,
	})
}

func (s *Server) handlePollSignal(w http.ResponseWriter, r *http.Request) {
	maxAge := s.cfg.MaxSignalAge
	if rawMaxAge := strings.TrimSpace(r.URL.Query().Get("max_age_seconds")); rawMaxAge != "" {
		seconds, err := strconv.Atoi(rawMaxAge)
		if err != nil || seconds <= 0 {
			writeError(w, http.StatusBadRequest, fmt.Errorf("max_age_seconds must be a positive integer"))
			return
		}
		maxAge = time.Duration(seconds) * time.Second
	}

	filters := model.PollFilters{
		ConsumerID:    strings.TrimSpace(r.URL.Query().Get("consumer_id")),
		Symbol:        strings.TrimSpace(r.URL.Query().Get("symbol")),
		Timeframe:     strings.TrimSpace(r.URL.Query().Get("timeframe")),
		StrategyID:    strings.TrimSpace(r.URL.Query().Get("strategy_id")),
		Source:        strings.TrimSpace(r.URL.Query().Get("source")),
		MaxAge:        maxAge,
		RequireActive: true,
	}

	// Auto-detect strategy timeframe for H1 strategies, so the executor
	// can keep polling with timeframe=M1 while the strategy runs on H1 bars.
	if filters.Symbol != "" {
		if strat, ok := s.strategies.Lookup(filters.Symbol); ok {
			if tf := s.strategyTimeframe(strat); tf != "M1" {
				filters.Timeframe = tf
			}
		}
	}

	if filters.ConsumerID == "" {
		writeError(w, http.StatusBadRequest, errors.New("consumer_id is required"))
		return
	}

	if direction := strings.TrimSpace(strings.ToUpper(r.URL.Query().Get("direction"))); direction != "" {
		filters.Direction = model.Direction(direction)
		if filters.Direction != model.DirectionLong && filters.Direction != model.DirectionShort {
			writeError(w, http.StatusBadRequest, errors.New("direction must be LONG or SHORT"))
			return
		}
	}

	// Safety guard: polling is a live-trading path, so non-live symbols should
	// never be dispatched even if stale executors still request them.
	if filters.Symbol != "" && !s.instrumentEnabled(filters.Symbol) {
		s.logger.Debug("poll request for non-live symbol ignored",
			"consumer_id", filters.ConsumerID,
			"symbol", strings.ToUpper(filters.Symbol),
		)
		writeJSON(w, http.StatusOK, map[string]any{
			"success": true,
			"found":   false,
			"signal":  nil,
		})
		return
	}

	signal, err := s.store.PollLatest(filters, time.Now().UTC())
	if err != nil {
		writeError(w, http.StatusInternalServerError, err)
		return
	}

	if signal == nil {
		writeJSON(w, http.StatusOK, map[string]any{
			"success": true,
			"found":   false,
			"signal":  nil,
		})
		return
	}

	s.logger.Info("signal dispatched",
		"consumer_id", filters.ConsumerID,
		"symbol", signal.Symbol,
		"direction", signal.Direction,
		"signal_id", signal.ID,
		"entry", signal.EntryPrice,
		"zone_low", signal.ZoneLow,
		"zone_high", signal.ZoneHigh,
		"strength", signal.Strength,
	)

	writeJSON(w, http.StatusOK, map[string]any{
		"success": true,
		"found":   true,
		"signal":  signal,
	})
}

func (s *Server) handleAcknowledgeSignal(w http.ResponseWriter, r *http.Request) {
	var req model.AcknowledgeSignalRequest
	if err := decodeJSON(r, &req); err != nil {
		writeError(w, http.StatusBadRequest, err)
		return
	}

	req.SignalID = strings.TrimSpace(req.SignalID)
	req.ConsumerID = strings.TrimSpace(req.ConsumerID)
	if req.SignalID == "" {
		writeError(w, http.StatusBadRequest, errors.New("signal_id is required"))
		return
	}
	if req.ConsumerID == "" {
		writeError(w, http.StatusBadRequest, errors.New("consumer_id is required"))
		return
	}

	ack, err := s.store.Acknowledge(req, time.Now().UTC())
	if err != nil {
		if errors.Is(err, store.ErrSignalNotFound) {
			writeError(w, http.StatusNotFound, err)
			return
		}
		writeError(w, http.StatusInternalServerError, err)
		return
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"success": true,
		"ack":     ack,
	})
}

func (s *Server) handleCancelSignal(w http.ResponseWriter, r *http.Request) {
	var req model.CancelSignalRequest
	if err := decodeJSON(r, &req); err != nil {
		writeError(w, http.StatusBadRequest, err)
		return
	}

	req.SignalID = strings.TrimSpace(req.SignalID)
	if req.SignalID == "" {
		writeError(w, http.StatusBadRequest, errors.New("signal_id is required"))
		return
	}

	signal, err := s.store.Cancel(req, time.Now().UTC())
	if err != nil {
		if errors.Is(err, store.ErrSignalNotFound) {
			writeError(w, http.StatusNotFound, err)
			return
		}
		writeError(w, http.StatusInternalServerError, err)
		return
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"success": true,
		"signal":  signal,
	})
}

func (s *Server) handleHistory(w http.ResponseWriter, r *http.Request) {
	limit := s.cfg.MaxHistoryLimit
	if rawLimit := strings.TrimSpace(r.URL.Query().Get("limit")); rawLimit != "" {
		parsedLimit, err := strconv.Atoi(rawLimit)
		if err != nil || parsedLimit <= 0 {
			writeError(w, http.StatusBadRequest, errors.New("limit must be a positive integer"))
			return
		}
		if parsedLimit > s.cfg.MaxHistoryLimit {
			parsedLimit = s.cfg.MaxHistoryLimit
		}
		limit = parsedLimit
	}

	filters := model.HistoryFilters{
		Symbol:     strings.TrimSpace(r.URL.Query().Get("symbol")),
		Timeframe:  strings.TrimSpace(r.URL.Query().Get("timeframe")),
		StrategyID: strings.TrimSpace(r.URL.Query().Get("strategy_id")),
		Source:     strings.TrimSpace(r.URL.Query().Get("source")),
		Limit:      limit,
	}

	if direction := strings.TrimSpace(strings.ToUpper(r.URL.Query().Get("direction"))); direction != "" {
		filters.Direction = model.Direction(direction)
		if filters.Direction != model.DirectionLong && filters.Direction != model.DirectionShort {
			writeError(w, http.StatusBadRequest, errors.New("direction must be LONG or SHORT"))
			return
		}
	}

	if status := strings.TrimSpace(strings.ToUpper(r.URL.Query().Get("status"))); status != "" {
		filters.Status = model.SignalStatus(status)
		if filters.Status != model.SignalStatusActive && filters.Status != model.SignalStatusExpired &&
			filters.Status != model.SignalStatusCancelled && filters.Status != model.SignalStatusConsumed {
			writeError(w, http.StatusBadRequest, errors.New("status must be ACTIVE, EXPIRED, CANCELLED or CONSUMED"))
			return
		}
	}

	signals := s.store.List(filters)
	writeJSON(w, http.StatusOK, map[string]any{
		"success": true,
		"count":   len(signals),
		"signals": signals,
	})
}

func (s *Server) handleGetSignal(w http.ResponseWriter, r *http.Request) {
	signalID := strings.TrimSpace(r.PathValue("signalID"))
	if signalID == "" {
		writeError(w, http.StatusBadRequest, errors.New("signalID is required"))
		return
	}

	signal, err := s.store.Get(signalID)
	if err != nil {
		if errors.Is(err, store.ErrSignalNotFound) {
			writeError(w, http.StatusNotFound, err)
			return
		}
		writeError(w, http.StatusInternalServerError, err)
		return
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"success": true,
		"signal":  signal,
	})
}

func (s *Server) handleInstruments(w http.ResponseWriter, r *http.Request) {
	scope := strings.ToLower(strings.TrimSpace(r.URL.Query().Get("scope")))
	switch scope {
	case "", "collector", "live":
	default:
		writeError(w, http.StatusBadRequest, errors.New(`scope must be "collector" or "live"`))
		return
	}

	requestRole := s.resolveRole(apiKeyFromRequest(r))
	switch requestRole {
	case rolePublisher:
		scope = "collector"
	case roleConsumer:
		scope = "live"
	case roleAdmin:
		if scope == "" {
			scope = "live"
		}
	}

	symbols := s.liveSymbols()
	if scope == "collector" {
		symbols = s.collectorSymbols()
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"success":        true,
		"scope":          scope,
		"strategy_id":    s.cfg.StrategyID,
		"bootstrap_bars": s.cfg.BootstrapBars,
		"symbols":        symbols,
		"strategy_dir":   s.strategies.Dir,
		"warnings":       s.strategies.Warnings,
	})
}

func (s *Server) handleConfig(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, map[string]any{
		"success": true,
		// --- Executor EA ---
		"lots":                           s.cfg.EALots,
		"slippage":                       s.cfg.EASlippage,
		"magic_number":                   s.cfg.EAMagicNumber,
		"quarantine_magic_number":        s.cfg.EAQuarantineMagicNumber,
		"one_trade_at_a_time":            s.cfg.EAOneTradeAtATime,
		"max_risk_pct_of_balance":        s.cfg.EAMaxRiskPct,
		"poll_interval_seconds":          s.cfg.EAPollIntervalSeconds,
		"exec_poll_seconds":              s.cfg.EAExecPollSeconds,
		"no_signal_log_interval_sec":     s.cfg.EANoSignalLogIntervalSec,
		"managed_trade_log_interval_sec": s.cfg.EAManagedTradeLogIntervalSec,
		"sync_interval_seconds":          s.cfg.EASyncIntervalSeconds,
		"close_non_managed_orders":       s.cfg.EACloseNonManagedOrders,
		// --- Collector EA ---
		"max_catchup_bars":           s.cfg.EAMaxCatchupBars,
		"error_log_interval_seconds": s.cfg.EAErrorLogIntervalSeconds,
		// --- Shared ---
		"instrument_refresh_min":     s.cfg.EAInstrumentRefreshMin,
		"max_retries":                s.cfg.EAMaxRetries,
		"retry_delay_ms":             s.cfg.EARetryDelayMs,
		"log_flush_interval_seconds": s.cfg.EALogFlushIntervalSeconds,
		"enable_debug_logs":          s.cfg.EAEnableDebugLogs,
	})
}

func (s *Server) handleIngestLogs(w http.ResponseWriter, r *http.Request) {
	var req model.IngestLogsRequest
	if err := decodeJSON(r, &req); err != nil {
		writeError(w, http.StatusBadRequest, err)
		return
	}

	inserted, err := s.store.IngestLogs(req, time.Now().UTC())
	if err != nil {
		writeError(w, http.StatusBadRequest, err)
		return
	}

	writeJSON(w, http.StatusCreated, map[string]any{
		"success":  true,
		"inserted": inserted,
	})
}

func (s *Server) handleQueryLogs(w http.ResponseWriter, r *http.Request) {
	limit := 200
	if rawLimit := strings.TrimSpace(r.URL.Query().Get("limit")); rawLimit != "" {
		parsedLimit, err := strconv.Atoi(rawLimit)
		if err != nil || parsedLimit <= 0 {
			writeError(w, http.StatusBadRequest, errors.New("limit must be a positive integer"))
			return
		}
		limit = parsedLimit
	}

	filters := model.LogFilters{
		Source: strings.TrimSpace(r.URL.Query().Get("source")),
		EaID:   strings.TrimSpace(r.URL.Query().Get("ea_id")),
		Limit:  limit,
	}

	if lvl := strings.TrimSpace(strings.ToUpper(r.URL.Query().Get("level"))); lvl != "" {
		filters.Level = model.LogLevel(lvl)
	}

	if sinceStr := strings.TrimSpace(r.URL.Query().Get("since")); sinceStr != "" {
		t, err := time.Parse(time.RFC3339, sinceStr)
		if err != nil {
			writeError(w, http.StatusBadRequest, errors.New("since must be an RFC3339 timestamp"))
			return
		}
		filters.Since = t
	}

	logs := s.store.QueryLogs(filters, time.Now().UTC())
	writeJSON(w, http.StatusOK, map[string]any{
		"success": true,
		"count":   len(logs),
		"logs":    logs,
	})
}

func (s *Server) handleSyncPositions(w http.ResponseWriter, r *http.Request) {
	var req model.SyncPositionsRequest
	if err := decodeJSON(r, &req); err != nil {
		writeError(w, http.StatusBadRequest, err)
		return
	}

	req.ConsumerID = strings.TrimSpace(req.ConsumerID)
	if req.ConsumerID == "" {
		writeError(w, http.StatusBadRequest, errors.New("consumer_id is required"))
		return
	}

	// Derive the quarantine lane from the executing magic — ground truth of
	// which lane placed the order, immune to later QUARANTINE_LANES edits.
	// Pre-v3.16 EAs send no magic (zero) → live lane. Positions re-sync
	// every 15s, so lane flags self-heal after rule changes.
	for i := range req.Positions {
		req.Positions[i].Quarantine = req.Positions[i].Magic != 0 &&
			req.Positions[i].Magic == s.cfg.EAQuarantineMagicNumber
	}

	now := time.Now().UTC()
	inserted, updated, err := s.store.UpsertPositions(req, now)
	if err != nil {
		writeError(w, http.StatusInternalServerError, err)
		return
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"success":  true,
		"inserted": inserted,
		"updated":  updated,
	})
}

func (s *Server) handleGetPositions(w http.ResponseWriter, r *http.Request) {
	consumerID := strings.TrimSpace(r.URL.Query().Get("consumer_id"))
	positions := s.store.GetPositions(consumerID)

	writeJSON(w, http.StatusOK, map[string]any{
		"success":   true,
		"count":     len(positions),
		"positions": positions,
	})
}

// handleUpsertSymbolSpec is the EA's contract-spec registration endpoint.
// The executor EA posts its view of broker contract details (tick_size,
// tick_value, min_lot, max_lot, lot_step, plus optional point, digits,
// contract_size on EA v3.13+) on init and on instrument refresh.
// The server uses them to compute SuggestedLots at signal-publish time.
func (s *Server) handleUpsertSymbolSpec(w http.ResponseWriter, r *http.Request) {
	var req model.SymbolSpecRequest
	if err := decodeJSON(r, &req); err != nil {
		writeError(w, http.StatusBadRequest, err)
		return
	}

	spec, err := s.store.UpsertSymbolSpec(req, time.Now().UTC())
	if err != nil {
		writeError(w, http.StatusBadRequest, err)
		return
	}

	s.logger.Info("symbol spec registered",
		"symbol", spec.Symbol,
		"tick_size", spec.TickSize,
		"tick_value", spec.TickValue,
		"min_lot", spec.MinLot,
		"max_lot", spec.MaxLot,
		"lot_step", spec.LotStep,
		"point", spec.Point,
		"digits", spec.Digits,
		"contract_size", spec.ContractSize,
	)

	writeJSON(w, http.StatusCreated, map[string]any{
		"success": true,
		"symbol":  spec.Symbol,
		"spec":    spec,
	})
}

// handleGetSymbolSpec returns the registered contract specs for diagnostics.
// With ?symbol=XXX returns a single spec (404 if missing).
// Without query returns all registered specs.
func (s *Server) handleGetSymbolSpec(w http.ResponseWriter, r *http.Request) {
	symbol := r.URL.Query().Get("symbol")
	if symbol == "" {
		specs := s.store.AllSymbolSpecs()
		// Make a copy with deterministic ordering for callers / tests.
		ordered := make(map[string]model.SymbolSpec, len(specs))
		for k, v := range specs {
			ordered[k] = v
		}
		writeJSON(w, http.StatusOK, map[string]any{
			"success":     true,
			"count":       len(ordered),
			"specs":       ordered,
		})
		return
	}
	spec, ok := s.store.GetSymbolSpec(symbol)
	if !ok {
		writeJSON(w, http.StatusNotFound, map[string]any{
			"success": false,
			"error":   "no symbol spec registered for " + symbol,
		})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"success": true,
		"symbol":  spec.Symbol,
		"spec":    spec,
	})
}

// ─── Remote execution queue ─────────────────────────────────────────────
// The EA polls for operator commands (market orders, info queries) on its
// timer tick so the API can request anything from the terminal at any time.

const (
	defaultExecCommandTTLSeconds = 300
	minExecCommandTTLSeconds     = 5
	maxExecCommandTTLSeconds     = 3600
)

func buildExecCommandID(now time.Time) string {
	sum := sha256.Sum256([]byte(fmt.Sprintf("exec|%s|%d", now.Format(time.RFC3339Nano), time.Now().UnixNano())))
	return "cmd_" + now.Format("20060102T150405") + "_" + hex.EncodeToString(sum[:4])
}

// handleEnqueueExecCommand validates and stores a new EA-bound command.
// Admin only: a market-order capability must never be publisher-reachable.
func (s *Server) handleEnqueueExecCommand(w http.ResponseWriter, r *http.Request) {
	var req model.EnqueueExecCommandRequest
	if err := decodeJSON(r, &req); err != nil {
		writeError(w, http.StatusBadRequest, err)
		return
	}

	cmdType := model.ExecCommandType(strings.ToUpper(strings.TrimSpace(req.Type)))
	var direction model.Direction
	isEntry := false
	switch cmdType {
	case model.ExecMarketBuy:
		direction, isEntry = model.DirectionLong, true
	case model.ExecMarketSell:
		direction, isEntry = model.DirectionShort, true
	case model.ExecGetSpec, model.ExecGetAccount, model.ExecGetBars:
	default:
		writeError(w, http.StatusBadRequest, errors.New("type must be MARKET_BUY, MARKET_SELL, GET_SPEC, GET_ACCOUNT or GET_BARS"))
		return
	}

	symbol := strings.ToUpper(strings.TrimSpace(req.Symbol))
	if isEntry && symbol == "" {
		writeError(w, http.StatusBadRequest, errors.New("symbol is required for market orders"))
		return
	}
	if cmdType == model.ExecGetSpec && symbol == "" {
		writeError(w, http.StatusBadRequest, errors.New("symbol is required for GET_SPEC"))
		return
	}
	if cmdType == model.ExecGetBars && symbol == "" {
		writeError(w, http.StatusBadRequest, errors.New("symbol is required for GET_BARS"))
		return
	}
	if isEntry && (req.StopLoss == nil || *req.StopLoss <= 0) {
		// Unprotected live orders are refused at the edge, mirroring the
		// EA-side stopLoss<=0 guard in ExecuteSignal.
		writeError(w, http.StatusBadRequest, errors.New("stop_loss is required and must be positive for market orders"))
		return
	}
	if req.Lots != nil && *req.Lots <= 0 {
		writeError(w, http.StatusBadRequest, errors.New("lots must be positive when provided"))
		return
	}
	if req.TakeProfit != nil && *req.TakeProfit <= 0 {
		writeError(w, http.StatusBadRequest, errors.New("take_profit must be positive when provided"))
		return
	}

	ttl := defaultExecCommandTTLSeconds
	if req.TTLSeconds != nil {
		ttl = *req.TTLSeconds
		if ttl < minExecCommandTTLSeconds {
			ttl = minExecCommandTTLSeconds
		}
		if ttl > maxExecCommandTTLSeconds {
			ttl = maxExecCommandTTLSeconds
		}
	}

	now := time.Now().UTC()
	if isEntry && s.gate.State().Current().DeniesNewEntries() {
		// Fail fast when the kill-switch is engaged: queueing an order that
		// can never be delivered would only confuse the operator.
		writeJSON(w, http.StatusConflict, map[string]any{
			"success": false,
			"denied":  true,
			"reason":  fmt.Sprintf("trading_state %s: new entries denied", s.gate.State().Current()),
		})
		return
	}

	cmd := model.ExecCommand{
		ID:         buildExecCommandID(now),
		Type:       cmdType,
		Symbol:     symbol,
		Direction:  direction,
		Lots:       req.Lots,
		StopLoss:   req.StopLoss,
		TakeProfit: req.TakeProfit,
		Note:       strings.TrimSpace(req.Note),
		Status:     model.ExecPending,
		CreatedAt:  now,
		ExpiresAt:  now.Add(time.Duration(ttl) * time.Second),
	}
	stored, err := s.store.EnqueueExecCommand(cmd, now)
	if err != nil {
		writeError(w, http.StatusInternalServerError, err)
		return
	}
	s.logger.Info("exec command enqueued",
		"command_id", stored.ID,
		"type", string(stored.Type),
		"symbol", stored.Symbol,
	)
	writeJSON(w, http.StatusCreated, map[string]any{
		"success": true,
		"command": stored,
	})
}

// handlePollExecCommands returns pending commands for the EA. Entry-type
// commands are withheld while the trading state denies new entries — they
// stay PENDING until their TTL lapses rather than being delivered into a
// halted terminal.
func (s *Server) handlePollExecCommands(w http.ResponseWriter, r *http.Request) {
	consumerID := strings.TrimSpace(r.URL.Query().Get("consumer_id"))
	now := time.Now().UTC()
	pending := s.store.PendingExecCommands(now)

	halted := s.gate.State().Current().DeniesNewEntries()
	items := make([]map[string]any, 0, len(pending))
	delivered := make([]string, 0, len(pending))
	withheld := 0
	for _, cmd := range pending {
		if halted && (cmd.Type == model.ExecMarketBuy || cmd.Type == model.ExecMarketSell) {
			withheld++
			continue
		}
		age := int(now.Sub(cmd.CreatedAt).Seconds())
		if age < 0 {
			age = 0
		}
		item := map[string]any{
			"id":          cmd.ID,
			"type":        string(cmd.Type),
			"symbol":      cmd.Symbol,
			"direction":   string(cmd.Direction),
			"note":        cmd.Note,
			"age_seconds": age,
		}
		if cmd.Lots != nil {
			item["lots"] = *cmd.Lots
		}
		if cmd.StopLoss != nil {
			item["stop_loss"] = *cmd.StopLoss
		}
		if cmd.TakeProfit != nil {
			item["take_profit"] = *cmd.TakeProfit
		}
		items = append(items, item)
		delivered = append(delivered, cmd.ID)
	}
	s.store.MarkExecDelivered(delivered, now)
	if withheld > 0 {
		s.logger.Info("exec poll withheld entry commands (trading halted)",
			"consumer_id", consumerID, "withheld", withheld)
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"success":  true,
		"count":    len(items),
		"commands": items,
	})
}

// handlePostExecResult records the EA's answer. Repeat posts for a finalized
// command are idempotent (200 duplicate:true), so EA retries can be blunt.
func (s *Server) handlePostExecResult(w http.ResponseWriter, r *http.Request) {
	var req model.PostExecResultRequest
	if err := decodeJSON(r, &req); err != nil {
		writeError(w, http.StatusBadRequest, err)
		return
	}
	if strings.TrimSpace(req.CommandID) == "" {
		writeError(w, http.StatusBadRequest, errors.New("command_id is required"))
		return
	}
	if !req.OK && strings.TrimSpace(req.Message) == "" {
		writeError(w, http.StatusBadRequest, errors.New("message is required on failure results"))
		return
	}

	now := time.Now().UTC()
	result := model.ExecResult{
		OK:      req.OK,
		Ticket:  strings.TrimSpace(req.Ticket),
		Message: strings.TrimSpace(req.Message),
		Data:    req.Data,
		At:      now,
	}
	if req.Price != nil {
		result.Price = *req.Price
	}
	if req.Lots != nil {
		result.Lots = *req.Lots
	}
	cmd, duplicate, err := s.store.RecordExecResult(req.CommandID, result, now)
	if err != nil {
		writeError(w, http.StatusNotFound, err)
		return
	}
	s.logger.Info("exec result recorded",
		"command_id", cmd.ID,
		"ok", result.OK,
		"duplicate", duplicate,
	)
	writeJSON(w, http.StatusOK, map[string]any{
		"success":   true,
		"duplicate": duplicate,
		"command":   cmd,
	})
}

// handleListExecCommands lists retained commands newest-first with results.
// EXPIRED is a display status for pending commands past their TTL.
func (s *Server) handleListExecCommands(w http.ResponseWriter, r *http.Request) {
	limit := 100
	if raw := strings.TrimSpace(r.URL.Query().Get("limit")); raw != "" {
		parsed, err := strconv.Atoi(raw)
		if err != nil || parsed <= 0 {
			writeError(w, http.StatusBadRequest, errors.New("limit must be a positive integer"))
			return
		}
		if parsed > 500 {
			parsed = 500
		}
		limit = parsed
	}
	statusFilter := model.ExecCommandStatus(strings.ToUpper(strings.TrimSpace(r.URL.Query().Get("status"))))

	// When filtering, scan everything then cap so the filter is exact.
	fetchLimit := limit
	if statusFilter != "" {
		fetchLimit = 0
	}
	now := time.Now().UTC()
	out := make([]model.ExecCommand, 0, limit)
	for _, cmd := range s.store.ListExecCommands(fetchLimit) {
		if cmd.Status == model.ExecPending && !cmd.ExpiresAt.After(now) {
			cmd.Status = model.ExecExpired
		}
		if statusFilter != "" && cmd.Status != statusFilter {
			continue
		}
		out = append(out, cmd)
		if len(out) >= limit {
			break
		}
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"success":  true,
		"count":    len(out),
		"commands": out,
	})
}

// handleListConsumers returns the latest known EA build version and account
// snapshot per consumer, so operators can see which EA version is live.
func (s *Server) handleListConsumers(w http.ResponseWriter, r *http.Request) {
	consumers := s.store.Consumers()
	items := make([]map[string]any, 0, len(consumers))
	now := time.Now().UTC()
	for _, c := range consumers {
		items = append(items, map[string]any{
			"consumer_id":   c.ConsumerID,
			"ea_version":    c.EAVersion,
			"balance":       c.Balance,
			"equity":        c.Equity,
			"last_seen_at":  c.LastSeenAt,
			"age_seconds":   int64(now.Sub(c.LastSeenAt).Seconds()),
		})
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"success":   true,
		"count":     len(items),
		"consumers": items,
	})
}

func (s *Server) requireRoles(next http.Handler, roles ...role) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		apiKey := apiKeyFromRequest(r)
		if apiKey == "" {
			writeJSON(w, http.StatusUnauthorized, map[string]any{
				"success": false,
				"error":   "missing X-API-Key header",
			})
			return
		}

		requestRole := s.resolveRole(apiKey)
		if requestRole == "" {
			writeJSON(w, http.StatusUnauthorized, map[string]any{
				"success": false,
				"error":   "invalid API key",
			})
			return
		}

		for _, allowed := range roles {
			if requestRole == allowed || requestRole == roleAdmin {
				next.ServeHTTP(w, r)
				return
			}
		}

		writeJSON(w, http.StatusForbidden, map[string]any{
			"success": false,
			"error":   "API key does not have access to this endpoint",
		})
	})
}

func apiKeyFromRequest(r *http.Request) string {
	apiKey := strings.TrimSpace(r.Header.Get("X-API-Key"))
	if apiKey == "" {
		apiKey = strings.TrimSpace(r.Header.Get("x-api-key"))
	}
	return apiKey
}

func (s *Server) resolveRole(apiKey string) role {
	switch {
	case s.cfg.AdminAPIKey != "" && apiKey == s.cfg.AdminAPIKey:
		return roleAdmin
	case apiKey == s.cfg.PublisherAPIKey:
		return rolePublisher
	case apiKey == s.cfg.ConsumerAPIKey:
		return roleConsumer
	default:
		return ""
	}
}

func (s *Server) logRequests(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		started := time.Now()
		recorder := &statusRecorder{ResponseWriter: w, statusCode: http.StatusOK}
		next.ServeHTTP(recorder, r)

		fields := []any{
			"method", r.Method,
			"path", r.URL.Path,
			"status", recorder.statusCode,
			"duration_ms", time.Since(started).Milliseconds(),
			"remote_addr", r.RemoteAddr,
		}
		if q := r.URL.RawQuery; q != "" {
			fields = append(fields, "query", q)
		}
		s.logger.Info("http request", fields...)
	})
}

type statusRecorder struct {
	http.ResponseWriter
	statusCode int
}

func (r *statusRecorder) WriteHeader(code int) {
	r.statusCode = code
	r.ResponseWriter.WriteHeader(code)
}

func decodeJSON(r *http.Request, destination any) error {
	defer r.Body.Close()

	decoder := json.NewDecoder(io.LimitReader(r.Body, 1<<20))
	decoder.DisallowUnknownFields()

	if err := decoder.Decode(destination); err != nil {
		return err
	}

	if err := decoder.Decode(&struct{}{}); err != io.EOF {
		if err == nil {
			return errors.New("request body must contain a single JSON object")
		}
		return err
	}

	return nil
}

func (s *Server) handleCompact(w http.ResponseWriter, r *http.Request) {
	if err := s.store.Compact(); err != nil {
		writeError(w, http.StatusInternalServerError, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"success": true, "message": "compact complete"})
}

func writeError(w http.ResponseWriter, status int, err error) {
	writeJSON(w, status, map[string]any{
		"success": false,
		"error":   err.Error(),
	})
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

// aggregateAndUpsertH1 aggregates stored M1 bars into H1 bars and upserts them.
// This allows H1 strategies to run using M1 data from the publisher EA without
// requiring the EA to send separate H1 bars.
func (s *Server) aggregateAndUpsertH1(req model.IngestBarsRequest, now time.Time) {
	m1Bars := s.store.GetBars(req.FeedID, req.Symbol, "M1", 720)
	if len(m1Bars) < 60 {
		return // need at least 60 M1 bars for one H1 candle
	}

	// Group M1 bars by H1 boundary (hour-aligned)
	type h1Group struct {
		openTime time.Time
		bars     []model.Bar
	}
	groups := make(map[int64]*h1Group)
	for _, bar := range m1Bars {
		// Truncate to hour boundary
		h1Time := bar.OpenTime.Truncate(time.Hour)
		key := h1Time.Unix()
		if g, ok := groups[key]; ok {
			g.bars = append(g.bars, bar)
		} else {
			groups[key] = &h1Group{openTime: h1Time, bars: []model.Bar{bar}}
		}
	}

	// Build H1 candles from grouped M1 bars. Closed hours qualify once the
	// hour has ended (open + 1h <= current UTC hour), at least half of its
	// M1 bars (30+) are present (tolerates minor terminal gaps), and at least
	// one real (volume>0) bar occurred so all-synthetic flat fills never
	// become fake H1 candles.
	currentHour := now.UTC().Truncate(time.Hour)
	h1Bars := make([]model.Bar, 0, len(groups))
	for _, g := range groups {
		if g.openTime.Add(time.Hour).After(currentHour) {
			continue // current/incomplete hour — not closed yet
		}
		if len(g.bars) < 30 {
			continue // skip mostly-missing hours
		}
		slices.SortFunc(g.bars, func(a, b model.Bar) int {
			return a.OpenTime.Compare(b.OpenTime)
		})
		h1Bar := model.Bar{
			FeedID:    req.FeedID,
			Symbol:    req.Symbol,
			Timeframe: "H1",
			OpenTime:  g.openTime,
			Open:      g.bars[0].Open,
			Close:     g.bars[len(g.bars)-1].Close,
		}
		high := g.bars[0].High
		low := g.bars[0].Low
		vol := int64(0)
		for _, b := range g.bars {
			if b.High > high {
				high = b.High
			}
			if b.Low < low {
				low = b.Low
			}
			vol += b.Volume
		}
		h1Bar.High = high
		h1Bar.Low = low
		h1Bar.Volume = vol
		if vol == 0 {
			continue // all-synthetic hour — no real ticks, skip fake H1
		}
		h1Bars = append(h1Bars, h1Bar)
	}

	// Upsert all closed, complete H1 bars in time order (deterministic).
	if len(h1Bars) > 0 {
		slices.SortFunc(h1Bars, func(a, b model.Bar) int {
			return a.OpenTime.Compare(b.OpenTime)
		})
		h1Req := model.IngestBarsRequest{
			StrategyID: req.StrategyID,
			FeedID:     req.FeedID,
			Symbol:     req.Symbol,
			Timeframe:  "H1",
			PointSize:  req.PointSize,
			Bars:       h1Bars,
		}
		if _, _, err := s.store.UpsertBars(h1Req, now); err != nil {
			s.logger.Warn("H1 bar aggregation failed",
				"symbol", req.Symbol,
				"error", err,
			)
		}
	}
}

// strategyTimeframe detects whether a strategy expects H1 or M1 bars by reading
// the Pine file header comments. Returns "H1" if the file header contains
// "TIMEFRAME: H1", otherwise returns "M1".
func (s *Server) strategyTimeframe(strategy strategyruntime.Strategy) string {
	if strategy.PinePath == "" {
		return "M1"
	}
	data, err := os.ReadFile(strategy.PinePath)
	if err != nil {
		return "M1"
	}
	// Look for "TIMEFRAME: H1" in first 500 bytes (header comments)
	head := string(data)
	if len(head) > 500 {
		head = head[:500]
	}
	if strings.Contains(head, "TIMEFRAME: H1") {
		return "H1"
	}
	return "M1"
}
