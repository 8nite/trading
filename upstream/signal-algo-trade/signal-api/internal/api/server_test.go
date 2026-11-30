package api

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"signal-api/internal/config"
	"signal-api/internal/model"
	"signal-api/internal/store"
)

func TestPublishPollAndAckFlow(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         filepath.Join(dir, "signals.jsonl"),
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	publishPayload := map[string]any{
		"strategy_id": "sr-breakout-v1",
		"source":      "mt4-publisher",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 3020.5,
		"stop_loss":   3018.5,
		"take_profit": 3025.5,
		"strength":    22,
	}

	publishResponse := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", publishPayload)
	if publishResponse.StatusCode != http.StatusCreated {
		t.Fatalf("publish status = %d, want %d", publishResponse.StatusCode, http.StatusCreated)
	}

	var publishBody struct {
		Success bool `json:"success"`
		Signal  struct {
			ID string `json:"id"`
		} `json:"signal"`
	}
	decodeResponseBody(t, publishResponse.Body, &publishBody)
	if !publishBody.Success {
		t.Fatal("publish success = false, want true")
	}
	if publishBody.Signal.ID == "" {
		t.Fatal("publish signal ID is empty")
	}

	pollRequest, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/poll?consumer_id=executor-live-01&symbol=XAUUSD&timeframe=M1&strategy_id=sr-breakout-v1", nil)
	if err != nil {
		t.Fatalf("NewRequest(poll) error = %v", err)
	}
	pollRequest.Header.Set("X-API-Key", "consumer-key")

	pollResponse, err := http.DefaultClient.Do(pollRequest)
	if err != nil {
		t.Fatalf("poll request error = %v", err)
	}
	defer pollResponse.Body.Close()

	if pollResponse.StatusCode != http.StatusOK {
		t.Fatalf("poll status = %d, want %d", pollResponse.StatusCode, http.StatusOK)
	}

	var pollBody struct {
		Success bool `json:"success"`
		Found   bool `json:"found"`
		Signal  struct {
			ID string `json:"id"`
		} `json:"signal"`
	}
	decodeResponseBody(t, pollResponse.Body, &pollBody)
	if !pollBody.Found {
		t.Fatal("poll found = false, want true")
	}
	if pollBody.Signal.ID != publishBody.Signal.ID {
		t.Fatalf("poll signal ID = %s, want %s", pollBody.Signal.ID, publishBody.Signal.ID)
	}

	ackResponse := doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    publishBody.Signal.ID,
		"consumer_id":  "executor-live-01",
		"order_ticket": "123456",
	})
	if ackResponse.StatusCode != http.StatusOK {
		t.Fatalf("ack status = %d, want %d", ackResponse.StatusCode, http.StatusOK)
	}

	secondPollRequest, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/poll?consumer_id=executor-live-01&symbol=XAUUSD&timeframe=M1&strategy_id=sr-breakout-v1", nil)
	if err != nil {
		t.Fatalf("NewRequest(second poll) error = %v", err)
	}
	secondPollRequest.Header.Set("X-API-Key", "consumer-key")

	secondPollResponse, err := http.DefaultClient.Do(secondPollRequest)
	if err != nil {
		t.Fatalf("second poll request error = %v", err)
	}
	defer secondPollResponse.Body.Close()

	var secondPollBody struct {
		Found bool `json:"found"`
	}
	decodeResponseBody(t, secondPollResponse.Body, &secondPollBody)
	if secondPollBody.Found {
		t.Fatal("second poll found = true, want false")
	}
}

func TestPollIgnoresNonLiveSymbol(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         filepath.Join(dir, "signals.jsonl"),
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
		Instruments:      []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	// Publish a non-live symbol signal (possible via manual publisher path).
	publishResponse := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"source":      "manual-test",
		"symbol":      "WTI",
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 70.1,
		"stop_loss":   69.5,
		"take_profit": 71.2,
	})
	if publishResponse.StatusCode != http.StatusCreated {
		t.Fatalf("publish status = %d, want %d", publishResponse.StatusCode, http.StatusCreated)
	}

	pollRequest, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/poll?consumer_id=executor-live-01&symbol=WTI&timeframe=M1&strategy_id=sr-breakout-v1", nil)
	if err != nil {
		t.Fatalf("NewRequest(poll) error = %v", err)
	}
	pollRequest.Header.Set("X-API-Key", "consumer-key")

	pollResponse, err := http.DefaultClient.Do(pollRequest)
	if err != nil {
		t.Fatalf("poll request error = %v", err)
	}
	defer pollResponse.Body.Close()

	if pollResponse.StatusCode != http.StatusOK {
		t.Fatalf("poll status = %d, want %d", pollResponse.StatusCode, http.StatusOK)
	}

	var pollBody struct {
		Success bool `json:"success"`
		Found   bool `json:"found"`
	}
	decodeResponseBody(t, pollResponse.Body, &pollBody)
	if !pollBody.Success {
		t.Fatal("poll success = false, want true")
	}
	if pollBody.Found {
		t.Fatal("poll found = true for non-live symbol, want false")
	}
}

func TestBarIngestGeneratesSignal(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         filepath.Join(dir, "signals.jsonl"),
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}
	strategy := apiServer.strategies.BySymbol["XAUUSD"]
	strategy.Config.LookbackBars = 20
	strategy.Config.PriceBuckets = 20
	strategy.Config.MinZoneStrengthToSignal = 5
	strategy.Config.MinConsolidationBars = 1
	strategy.Config.ConfirmationBars = 1
	strategy.Config.RequireConfirmation = true
	strategy.Config.BreakoutMarginBuckets = 0.0
	strategy.Config.FakeoutCooldownBars = 0
	strategy.Config.WaitForRetest = false
	strategy.Config.MinTPDistancePct = 0.0
	strategy.Config.MinRiskRewardMultiplier = 1.0
	strategy.Config.MaxEntryGapMultiplier = 0.0
	strategy.Config.MaxStopLossPoints = 0.0
	strategy.Config.MinBreakoutDistancePct = 0.0
	strategy.Config.TradingSession = ""
	strategy.Config.MinStopLossTicks = 5
	strategy.Config.StrongMin = 20
	strategy.Config.MajorMin = 40
	apiServer.strategies.BySymbol["XAUUSD"] = strategy

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	start := time.Now().UTC().Add(-22 * time.Minute).Truncate(time.Minute)
	bars := make([]map[string]any, 0, 22)
	for i := 0; i < 20; i++ {
		bars = append(bars, map[string]any{
			"open_time": start.Add(time.Duration(i) * time.Minute).Format(time.RFC3339),
			"open":      100.0,
			"high":      100.5,
			"low":       99.5,
			"close":     100.0,
			"volume":    100,
		})
	}
	bars = append(bars, map[string]any{
		"open_time": start.Add(20 * time.Minute).Format(time.RFC3339),
		"open":      100.2,
		"high":      101.4,
		"low":       100.1,
		"close":     101.2,
		"volume":    100,
	})
	bars = append(bars, map[string]any{
		"open_time": start.Add(21 * time.Minute).Format(time.RFC3339),
		"open":      101.3,
		"high":      101.8,
		"low":       101.1,
		"close":     101.6,
		"volume":    100,
	})

	ingestPayload := map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-xauusd",
		"collector_id": "collector-01",
		"symbol":       "XAUUSD",
		"timeframe":    "M1",
		"point_size":   0.1,
		"digits":       1,
		"bars":         bars,
	}

	ingestResponse := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", ingestPayload)
	if ingestResponse.StatusCode != http.StatusCreated {
		t.Fatalf("ingest status = %d, want %d", ingestResponse.StatusCode, http.StatusCreated)
	}

	var ingestBody struct {
		Success bool `json:"success"`
		Signals struct {
			NewlyPublished int `json:"newly_published"`
		} `json:"signals"`
	}
	decodeResponseBody(t, ingestResponse.Body, &ingestBody)
	if !ingestBody.Success {
		t.Fatal("ingest success = false, want true")
	}
	if ingestBody.Signals.NewlyPublished == 0 {
		t.Fatal("ingest newly_published = 0, want > 0")
	}

	pollRequest, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/poll?consumer_id=executor-live-01&symbol=XAUUSD&timeframe=M1&strategy_id=sr-breakout-v1", nil)
	if err != nil {
		t.Fatalf("NewRequest(poll after ingest) error = %v", err)
	}
	pollRequest.Header.Set("X-API-Key", "consumer-key")

	pollResponse, err := http.DefaultClient.Do(pollRequest)
	if err != nil {
		t.Fatalf("poll request after ingest error = %v", err)
	}
	defer pollResponse.Body.Close()

	var pollBody struct {
		Found  bool `json:"found"`
		Signal struct {
			Direction string `json:"direction"`
		} `json:"signal"`
	}
	decodeResponseBody(t, pollResponse.Body, &pollBody)
	if !pollBody.Found {
		t.Fatal("poll found = false, want true")
	}
	if pollBody.Signal.Direction != "LONG" {
		t.Fatalf("poll direction = %s, want LONG", pollBody.Signal.Direction)
	}
}

func TestBarIngestRejectsDisabledInstrument(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         filepath.Join(dir, "signals.jsonl"),
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
		Instruments:      []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	response := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-wti",
		"collector_id": "collector-01",
		"symbol":       "WTI",
		"timeframe":    "M1",
		"point_size":   0.01,
		"digits":       2,
		"bars": []map[string]any{{
			"open_time": time.Now().UTC().Truncate(time.Minute).Format(time.RFC3339),
			"open":      91.0,
			"high":      91.1,
			"low":       90.9,
			"close":     91.0,
			"volume":    100,
		}},
	})
	defer response.Body.Close()

	if response.StatusCode != http.StatusBadRequest {
		t.Fatalf("ingest status = %d, want %d", response.StatusCode, http.StatusBadRequest)
	}

	var body struct {
		Success bool   `json:"success"`
		Error   string `json:"error"`
	}
	decodeResponseBody(t, response.Body, &body)
	if body.Success {
		t.Fatal("ingest success = true, want false")
	}
	if body.Error == "" {
		t.Fatal("ingest error is empty")
	}
}

func TestBarIngestAllowsCollectorOnlyInstrumentWithoutSignalGeneration(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD", "WTI"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	ingestResponse := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-wti",
		"collector_id": "collector-01",
		"symbol":       "WTI",
		"timeframe":    "M1",
		"point_size":   0.01,
		"digits":       2,
		"bars": []map[string]any{{
			"open_time": time.Now().UTC().Truncate(time.Minute).Format(time.RFC3339),
			"open":      91.0,
			"high":      91.1,
			"low":       90.9,
			"close":     91.0,
			"volume":    100,
		}},
	})
	defer ingestResponse.Body.Close()

	if ingestResponse.StatusCode != http.StatusCreated {
		t.Fatalf("ingest status = %d, want %d", ingestResponse.StatusCode, http.StatusCreated)
	}

	var ingestBody struct {
		Success bool `json:"success"`
		Signals struct {
			LiveStrategyEnabled bool `json:"live_strategy_enabled"`
			GeneratedTotal      int  `json:"generated_total"`
			NewlyPublished      int  `json:"newly_published"`
		} `json:"signals"`
	}
	decodeResponseBody(t, ingestResponse.Body, &ingestBody)
	if !ingestBody.Success {
		t.Fatal("ingest success = false, want true")
	}
	if ingestBody.Signals.LiveStrategyEnabled {
		t.Fatal("live_strategy_enabled = true, want false for collector-only symbol")
	}
	if ingestBody.Signals.GeneratedTotal != 0 {
		t.Fatalf("generated_total = %d, want 0", ingestBody.Signals.GeneratedTotal)
	}
	if ingestBody.Signals.NewlyPublished != 0 {
		t.Fatalf("newly_published = %d, want 0", ingestBody.Signals.NewlyPublished)
	}

	historyReq, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/bars/history?symbol=WTI&timeframe=M1&limit=10", nil)
	if err != nil {
		t.Fatalf("NewRequest(history) error = %v", err)
	}
	historyReq.Header.Set("X-API-Key", "publisher-key")
	historyResp, err := http.DefaultClient.Do(historyReq)
	if err != nil {
		t.Fatalf("history request error = %v", err)
	}
	defer historyResp.Body.Close()

	var historyBody struct {
		Success bool `json:"success"`
		Count   int  `json:"count"`
	}
	decodeResponseBody(t, historyResp.Body, &historyBody)
	if !historyBody.Success {
		t.Fatal("history success = false, want true")
	}
	if historyBody.Count == 0 {
		t.Fatal("history count = 0, want > 0")
	}
}

func TestInstrumentsAreScopedByRole(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		AdminAPIKey:          "admin-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD", "WTI", "BTCUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	publisherReq, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/instruments", nil)
	if err != nil {
		t.Fatalf("NewRequest(publisher) error = %v", err)
	}
	publisherReq.Header.Set("X-API-Key", "publisher-key")
	publisherResp, err := http.DefaultClient.Do(publisherReq)
	if err != nil {
		t.Fatalf("publisher request error = %v", err)
	}
	defer publisherResp.Body.Close()

	var publisherBody struct {
		Scope   string   `json:"scope"`
		Symbols []string `json:"symbols"`
	}
	decodeResponseBody(t, publisherResp.Body, &publisherBody)
	if publisherBody.Scope != "collector" {
		t.Fatalf("publisher scope = %q, want %q", publisherBody.Scope, "collector")
	}
	if len(publisherBody.Symbols) != 3 {
		t.Fatalf("publisher symbols len = %d, want 3", len(publisherBody.Symbols))
	}

	consumerReq, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/instruments", nil)
	if err != nil {
		t.Fatalf("NewRequest(consumer) error = %v", err)
	}
	consumerReq.Header.Set("X-API-Key", "consumer-key")
	consumerResp, err := http.DefaultClient.Do(consumerReq)
	if err != nil {
		t.Fatalf("consumer request error = %v", err)
	}
	defer consumerResp.Body.Close()

	var consumerBody struct {
		Scope   string   `json:"scope"`
		Symbols []string `json:"symbols"`
	}
	decodeResponseBody(t, consumerResp.Body, &consumerBody)
	if consumerBody.Scope != "live" {
		t.Fatalf("consumer scope = %q, want %q", consumerBody.Scope, "live")
	}
	if len(consumerBody.Symbols) != 1 || consumerBody.Symbols[0] != "XAUUSD" {
		t.Fatalf("consumer symbols = %#v, want [\"XAUUSD\"]", consumerBody.Symbols)
	}

	consumerCollectorReq, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/instruments?scope=collector", nil)
	if err != nil {
		t.Fatalf("NewRequest(consumer collector scope) error = %v", err)
	}
	consumerCollectorReq.Header.Set("X-API-Key", "consumer-key")
	consumerCollectorResp, err := http.DefaultClient.Do(consumerCollectorReq)
	if err != nil {
		t.Fatalf("consumer collector-scope request error = %v", err)
	}
	defer consumerCollectorResp.Body.Close()

	var consumerCollectorBody struct {
		Scope   string   `json:"scope"`
		Symbols []string `json:"symbols"`
	}
	decodeResponseBody(t, consumerCollectorResp.Body, &consumerCollectorBody)
	if consumerCollectorBody.Scope != "live" {
		t.Fatalf("consumer collector-scope override = %q, want %q", consumerCollectorBody.Scope, "live")
	}
	if len(consumerCollectorBody.Symbols) != 1 || consumerCollectorBody.Symbols[0] != "XAUUSD" {
		t.Fatalf("consumer collector-scope symbols = %#v, want [\"XAUUSD\"]", consumerCollectorBody.Symbols)
	}

	publisherLiveReq, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/instruments?scope=live", nil)
	if err != nil {
		t.Fatalf("NewRequest(publisher live scope) error = %v", err)
	}
	publisherLiveReq.Header.Set("X-API-Key", "publisher-key")
	publisherLiveResp, err := http.DefaultClient.Do(publisherLiveReq)
	if err != nil {
		t.Fatalf("publisher live-scope request error = %v", err)
	}
	defer publisherLiveResp.Body.Close()

	var publisherLiveBody struct {
		Scope   string   `json:"scope"`
		Symbols []string `json:"symbols"`
	}
	decodeResponseBody(t, publisherLiveResp.Body, &publisherLiveBody)
	if publisherLiveBody.Scope != "collector" {
		t.Fatalf("publisher live-scope override = %q, want %q", publisherLiveBody.Scope, "collector")
	}
	if len(publisherLiveBody.Symbols) != 3 {
		t.Fatalf("publisher live-scope symbols len = %d, want 3", len(publisherLiveBody.Symbols))
	}

	adminReq, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/instruments?scope=collector", nil)
	if err != nil {
		t.Fatalf("NewRequest(admin) error = %v", err)
	}
	adminReq.Header.Set("X-API-Key", "admin-key")
	adminResp, err := http.DefaultClient.Do(adminReq)
	if err != nil {
		t.Fatalf("admin request error = %v", err)
	}
	defer adminResp.Body.Close()

	var adminBody struct {
		Scope   string   `json:"scope"`
		Symbols []string `json:"symbols"`
	}
	decodeResponseBody(t, adminResp.Body, &adminBody)
	if adminBody.Scope != "collector" {
		t.Fatalf("admin scope = %q, want %q", adminBody.Scope, "collector")
	}
	if len(adminBody.Symbols) != 3 {
		t.Fatalf("admin symbols len = %d, want 3", len(adminBody.Symbols))
	}
}

func TestPositionSyncPersistsExecutorStatus(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         filepath.Join(dir, "signals.jsonl"),
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	publishResponse := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"source":      "api-strategy-engine",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 3020.5,
		"stop_loss":   3018.5,
	})
	if publishResponse.StatusCode != http.StatusCreated {
		t.Fatalf("publish status = %d, want %d", publishResponse.StatusCode, http.StatusCreated)
	}

	var publishBody struct {
		Signal struct {
			ID string `json:"id"`
		} `json:"signal"`
	}
	decodeResponseBody(t, publishResponse.Body, &publishBody)

	ackResponse := doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    publishBody.Signal.ID,
		"consumer_id":  "executor-live-01",
		"order_ticket": "123456",
	})
	if ackResponse.StatusCode != http.StatusOK {
		t.Fatalf("ack status = %d, want %d", ackResponse.StatusCode, http.StatusOK)
	}

	syncResponse := doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-live-01",
		"positions": []map[string]any{{
			"ticket":      "123456",
			"symbol":      "XAUUSD",
			"direction":   "LONG",
			"open_time":   time.Now().UTC().Format(time.RFC3339),
			"open_price":  3020.6,
			"stop_loss":   3018.5,
			"take_profit": 3025.5,
			"lots":        0.01,
			"profit":      0.0,
			"commission":  0.0,
			"swap":        0.0,
			"status":      "OPEN",
		}},
	})
	if syncResponse.StatusCode != http.StatusOK {
		t.Fatalf("position sync status = %d, want %d", syncResponse.StatusCode, http.StatusOK)
	}

	request, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/positions?consumer_id=executor-live-01", nil)
	if err != nil {
		t.Fatalf("NewRequest(positions) error = %v", err)
	}
	request.Header.Set("X-API-Key", "publisher-key")

	response, err := http.DefaultClient.Do(request)
	if err != nil {
		t.Fatalf("positions request error = %v", err)
	}
	defer response.Body.Close()

	if response.StatusCode != http.StatusOK {
		t.Fatalf("positions status = %d, want %d", response.StatusCode, http.StatusOK)
	}

	var body struct {
		Count     int `json:"count"`
		Positions []struct {
			Ticket   string `json:"ticket"`
			SignalID string `json:"signal_id"`
			Status   string `json:"status"`
		} `json:"positions"`
	}
	decodeResponseBody(t, response.Body, &body)

	if body.Count != 1 || len(body.Positions) != 1 {
		t.Fatalf("positions count = %d len = %d, want 1 and 1", body.Count, len(body.Positions))
	}
	if body.Positions[0].Ticket != "123456" {
		t.Fatalf("position ticket = %q, want %q", body.Positions[0].Ticket, "123456")
	}
	if body.Positions[0].SignalID != publishBody.Signal.ID {
		t.Fatalf("position signal_id = %q, want %q", body.Positions[0].SignalID, publishBody.Signal.ID)
	}
	if body.Positions[0].Status != "OPEN" {
		t.Fatalf("position status = %q, want %q", body.Positions[0].Status, "OPEN")
	}
}

func TestPublishPollCloseSignal(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         filepath.Join(dir, "signals.jsonl"),
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	publishResponse := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"source":      "manual-live-test",
		"action":      "CLOSE",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
	})
	if publishResponse.StatusCode != http.StatusCreated {
		t.Fatalf("publish close status = %d, want %d", publishResponse.StatusCode, http.StatusCreated)
	}

	pollRequest, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/poll?consumer_id=executor-live-01&symbol=XAUUSD&timeframe=M1&strategy_id=sr-breakout-v1", nil)
	if err != nil {
		t.Fatalf("NewRequest(close poll) error = %v", err)
	}
	pollRequest.Header.Set("X-API-Key", "consumer-key")

	pollResponse, err := http.DefaultClient.Do(pollRequest)
	if err != nil {
		t.Fatalf("close poll request error = %v", err)
	}
	defer pollResponse.Body.Close()

	var pollBody struct {
		Found  bool `json:"found"`
		Signal struct {
			Action    string `json:"action"`
			Symbol    string `json:"symbol"`
			Direction string `json:"direction"`
		} `json:"signal"`
	}
	decodeResponseBody(t, pollResponse.Body, &pollBody)
	if !pollBody.Found {
		t.Fatal("close poll found = false, want true")
	}
	if pollBody.Signal.Action != "CLOSE" {
		t.Fatalf("close poll action = %q, want %q", pollBody.Signal.Action, "CLOSE")
	}
	if pollBody.Signal.Symbol != "XAUUSD" {
		t.Fatalf("close poll symbol = %q, want %q", pollBody.Signal.Symbol, "XAUUSD")
	}
	if pollBody.Signal.Direction != "" {
		t.Fatalf("close poll direction = %q, want empty", pollBody.Signal.Direction)
	}
}

func TestHistoryAcceptsExpiredStatus(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	seedTime := time.Now().UTC().Add(-10 * time.Minute)
	entry := 3020.5
	stopLoss := 3018.5
	if _, _, err := signalStore.Publish(model.PublishSignalRequest{
		IdempotencyKey: "expired-history",
		StrategyID:     "sr-breakout-v1",
		Source:         "mt4-publisher",
		Symbol:         "XAUUSD",
		Timeframe:      "M1",
		Direction:      model.DirectionLong,
		SignalTime:     seedTime,
		EntryPrice:     &entry,
		StopLoss:       &stopLoss,
		ExpiresAt:      timePtr(seedTime.Add(time.Minute)),
	}, seedTime); err != nil {
		t.Fatalf("Publish(seed expired) error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         filepath.Join(dir, "signals.jsonl"),
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		AdminAPIKey:      "admin-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	request, err := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/history?status=EXPIRED", nil)
	if err != nil {
		t.Fatalf("NewRequest(history) error = %v", err)
	}
	request.Header.Set("X-API-Key", "admin-key")

	response, err := http.DefaultClient.Do(request)
	if err != nil {
		t.Fatalf("history request error = %v", err)
	}
	defer response.Body.Close()

	if response.StatusCode != http.StatusOK {
		t.Fatalf("history status = %d, want %d", response.StatusCode, http.StatusOK)
	}

	var body struct {
		Count   int `json:"count"`
		Signals []struct {
			Status string `json:"status"`
		} `json:"signals"`
	}
	decodeResponseBody(t, response.Body, &body)
	if body.Count != 1 {
		t.Fatalf("history count = %d, want 1", body.Count)
	}
	if len(body.Signals) != 1 || body.Signals[0].Status != string(model.SignalStatusExpired) {
		t.Fatalf("history status = %#v, want [%q]", body.Signals, model.SignalStatusExpired)
	}
}

func TestHealthIncludesRuntimeObservability(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	signalStore, err := store.NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	now := time.Now().UTC()
	freshBarTime := now.Add(-time.Minute).Truncate(time.Minute)
	staleBarTime := now.Add(-10 * time.Minute).Truncate(time.Minute)

	if _, _, err := signalStore.UpsertBars(model.IngestBarsRequest{
		StrategyID:  "sr-breakout-v1",
		FeedID:      "feed-xauusd",
		CollectorID: "collector-xau",
		Symbol:      "XAUUSD",
		Timeframe:   "M1",
		PointSize:   0.01,
		Digits:      2,
		Bars: []model.Bar{{
			OpenTime: freshBarTime,
			Open:     100,
			High:     101,
			Low:      99,
			Close:    100.5,
			Volume:   10,
		}},
	}, now); err != nil {
		t.Fatalf("UpsertBars(XAUUSD) error = %v", err)
	}
	if _, _, err := signalStore.UpsertBars(model.IngestBarsRequest{
		StrategyID:  "sr-breakout-v1",
		FeedID:      "feed-wti",
		CollectorID: "collector-wti",
		Symbol:      "WTI",
		Timeframe:   "M1",
		PointSize:   0.01,
		Digits:      2,
		Bars: []model.Bar{{
			OpenTime: staleBarTime,
			Open:     70,
			High:     71,
			Low:      69,
			Close:    70.5,
			Volume:   10,
		}},
	}, now); err != nil {
		t.Fatalf("UpsertBars(WTI) error = %v", err)
	}

	if _, err := signalStore.IngestLogs(model.IngestLogsRequest{
		Source: "SignalBarCollector",
		EaID:   "collector-01",
		Entries: []model.LogInput{{
			Level:    model.LogLevelInfo,
			Message:  "collector alive",
			LoggedAt: now.Add(-2 * time.Minute),
		}},
	}, now); err != nil {
		t.Fatalf("IngestLogs(collector) error = %v", err)
	}
	if _, err := signalStore.IngestLogs(model.IngestLogsRequest{
		Source: "SignalExecutor",
		EaID:   "executor-01",
		Entries: []model.LogInput{{
			Level:    model.LogLevelInfo,
			Message:  "executor alive",
			LoggedAt: now.Add(-4 * time.Minute),
		}},
	}, now); err != nil {
		t.Fatalf("IngestLogs(executor) error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         dataFile,
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
		Instruments:      []string{"XAUUSD", "WTI"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	response, err := http.Get(server.URL + "/healthz")
	if err != nil {
		t.Fatalf("GET /healthz error = %v", err)
	}
	defer response.Body.Close()

	if response.StatusCode != http.StatusOK {
		t.Fatalf("healthz status = %d, want %d", response.StatusCode, http.StatusOK)
	}

	var body struct {
		Success bool `json:"success"`
		Runtime struct {
			Bars struct {
				Timeframe       string   `json:"timeframe"`
				StaleSymbols    []string `json:"stale_symbols"`
				FreshSymbols    []string `json:"fresh_symbols"`
				AllSymbolsFresh bool     `json:"all_symbols_fresh"`
				ObservedCount   int      `json:"observed_symbol_count"`
				Symbols         map[string]struct {
					Observed       bool   `json:"observed"`
					LatestOpenTime string `json:"latest_open_time"`
					AgeSeconds     int64  `json:"age_seconds"`
					Stale          bool   `json:"stale"`
					CollectorID    string `json:"collector_id"`
					FeedID         string `json:"feed_id"`
				} `json:"symbols"`
			} `json:"bars"`
			Agents struct {
				Collector struct {
					Observed   bool   `json:"observed"`
					Healthy    bool   `json:"healthy"`
					LastLogAt  string `json:"last_log_at"`
					AgeSeconds int64  `json:"age_seconds"`
					EaID       string `json:"ea_id"`
					Message    string `json:"message"`
				} `json:"collector"`
				Executor struct {
					Observed   bool   `json:"observed"`
					Healthy    bool   `json:"healthy"`
					LastLogAt  string `json:"last_log_at"`
					AgeSeconds int64  `json:"age_seconds"`
					EaID       string `json:"ea_id"`
					Message    string `json:"message"`
				} `json:"executor"`
			} `json:"agents"`
		} `json:"runtime"`
	}
	decodeResponseBody(t, response.Body, &body)

	if !body.Success {
		t.Fatal("healthz success = false, want true")
	}
	if body.Runtime.Bars.Timeframe != "M1" {
		t.Fatalf("runtime bars timeframe = %q, want %q", body.Runtime.Bars.Timeframe, "M1")
	}
	if body.Runtime.Bars.ObservedCount != 2 {
		t.Fatalf("observed symbol count = %d, want 2", body.Runtime.Bars.ObservedCount)
	}
	if body.Runtime.Bars.AllSymbolsFresh {
		t.Fatal("all_symbols_fresh = true, want false")
	}
	if len(body.Runtime.Bars.StaleSymbols) != 1 || body.Runtime.Bars.StaleSymbols[0] != "WTI" {
		t.Fatalf("stale_symbols = %#v, want [\"WTI\"]", body.Runtime.Bars.StaleSymbols)
	}
	if len(body.Runtime.Bars.FreshSymbols) != 1 || body.Runtime.Bars.FreshSymbols[0] != "XAUUSD" {
		t.Fatalf("fresh_symbols = %#v, want [\"XAUUSD\"]", body.Runtime.Bars.FreshSymbols)
	}
	if !body.Runtime.Bars.Symbols["XAUUSD"].Observed || body.Runtime.Bars.Symbols["XAUUSD"].Stale {
		t.Fatalf("XAUUSD bar health = %#v, want observed fresh bar", body.Runtime.Bars.Symbols["XAUUSD"])
	}
	if body.Runtime.Bars.Symbols["XAUUSD"].CollectorID != "collector-xau" {
		t.Fatalf("XAUUSD collector_id = %q, want %q", body.Runtime.Bars.Symbols["XAUUSD"].CollectorID, "collector-xau")
	}
	if !body.Runtime.Bars.Symbols["WTI"].Observed || !body.Runtime.Bars.Symbols["WTI"].Stale {
		t.Fatalf("WTI bar health = %#v, want observed stale bar", body.Runtime.Bars.Symbols["WTI"])
	}

	if !body.Runtime.Agents.Collector.Observed || !body.Runtime.Agents.Collector.Healthy {
		t.Fatalf("collector health = %#v, want observed healthy agent", body.Runtime.Agents.Collector)
	}
	if body.Runtime.Agents.Collector.EaID != "collector-01" {
		t.Fatalf("collector ea_id = %q, want %q", body.Runtime.Agents.Collector.EaID, "collector-01")
	}
	if body.Runtime.Agents.Collector.Message != "collector alive" {
		t.Fatalf("collector message = %q, want %q", body.Runtime.Agents.Collector.Message, "collector alive")
	}
	if !body.Runtime.Agents.Executor.Observed || !body.Runtime.Agents.Executor.Healthy {
		t.Fatalf("executor health = %#v, want observed healthy agent", body.Runtime.Agents.Executor)
	}
	if body.Runtime.Agents.Executor.EaID != "executor-01" {
		t.Fatalf("executor ea_id = %q, want %q", body.Runtime.Agents.Executor.EaID, "executor-01")
	}
	if body.Runtime.Agents.Executor.Message != "executor alive" {
		t.Fatalf("executor message = %q, want %q", body.Runtime.Agents.Executor.Message, "executor alive")
	}
}

func TestBarIngestRejectsNaNPrice(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	// Test NaN high price
	response := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-xauusd",
		"collector_id": "collector-01",
		"symbol":       "XAUUSD",
		"timeframe":    "M1",
		"point_size":   0.1,
		"digits":       1,
		"bars": []map[string]any{{
			"open_time": time.Now().UTC().Truncate(time.Minute).Format(time.RFC3339),
			"open":      100.0,
			"high":      "NaN",
			"low":       99.0,
			"close":     99.5,
			"volume":    100,
		}},
	})
	defer response.Body.Close()

	if response.StatusCode != http.StatusBadRequest {
		t.Fatalf("NaN bar ingest status = %d, want %d", response.StatusCode, http.StatusBadRequest)
	}
}

func TestBarIngestRejectsFutureTimestamp(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	// Bar time 10 minutes in the future
	futureTime := time.Now().UTC().Add(10 * time.Minute)
	response := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-xauusd",
		"collector_id": "collector-01",
		"symbol":       "XAUUSD",
		"timeframe":    "M1",
		"point_size":   0.1,
		"digits":       1,
		"bars": []map[string]any{{
			"open_time": futureTime.Format(time.RFC3339),
			"open":      100.0,
			"high":      101.0,
			"low":       99.0,
			"close":     100.5,
			"volume":    100,
		}},
	})
	defer response.Body.Close()

	if response.StatusCode != http.StatusBadRequest {
		t.Fatalf("future bar ingest status = %d, want %d", response.StatusCode, http.StatusBadRequest)
	}
}

func TestBarIngestAcceptsEAVersionField(t *testing.T) {
	t.Parallel()
	// Regression: EA v3.x sends ea_version on every ingest payload. The
	// server must accept it — previously rejected with
	// `json: unknown field "ea_version"` (HTTP 400), blocking all bar
	// ingestion and starving the strategy engine.
	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	response := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-xauusd",
		"collector_id": "collector-01",
		"ea_version":   "3.00",
		"symbol":       "XAUUSD",
		"timeframe":    "M1",
		"point_size":   0.1,
		"digits":       1,
		"bars": []map[string]any{{
			"open_time": time.Now().UTC().Truncate(time.Minute).Format(time.RFC3339),
			"open":      100.0,
			"high":      101.0,
			"low":       99.0,
			"close":     100.5,
			"volume":    100,
		}},
	})
	defer response.Body.Close()

	if response.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(response.Body)
		t.Fatalf("ingest with ea_version status = %d, want %d; body=%s", response.StatusCode, http.StatusCreated, body)
	}
}

func TestSymbolSpecAcceptsEAVersionField(t *testing.T) {
	t.Parallel()
	// Regression: EA v3.x sends ea_version on /api/v1/symbol-spec; the
	// server must accept it (previously 400 unknown field).
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	resp := doJSONRequest(t, server.URL+"/api/v1/symbol-spec", "consumer-key", map[string]any{
		"ea_version": "3.00",
		"symbol":     "WTI",
		"tick_size":  0.01,
		"tick_value": 1.0,
		"min_lot":    0.01,
		"max_lot":    10.0,
		"lot_step":   0.01,
	})
	if resp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("symbol-spec with ea_version status = %d, want 201; body=%s", resp.StatusCode, body)
	}
}

func TestIngestReturnsTraceID(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	response := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-xauusd",
		"collector_id": "collector-01",
		"symbol":       "XAUUSD",
		"timeframe":    "M1",
		"point_size":   0.1,
		"digits":       1,
		"bars": []map[string]any{{
			"open_time": time.Now().UTC().Truncate(time.Minute).Format(time.RFC3339),
			"open":      100.0,
			"high":      101.0,
			"low":       99.0,
			"close":     100.5,
			"volume":    100,
		}},
	})
	defer response.Body.Close()

	if response.StatusCode != http.StatusCreated {
		t.Fatalf("ingest status = %d, want %d", response.StatusCode, http.StatusCreated)
	}

	var body struct {
		Success bool   `json:"success"`
		TraceID string `json:"trace_id"`
	}
	decodeResponseBody(t, response.Body, &body)
	if !body.Success {
		t.Fatal("ingest success = false, want true")
	}
	if body.TraceID == "" {
		t.Fatal("trace_id is empty, want non-empty trace ID")
	}
	if !strings.HasPrefix(body.TraceID, "trace_") {
		t.Fatalf("trace_id = %q, want prefix 'trace_'", body.TraceID)
	}
}

func doJSONRequest(t *testing.T, url, apiKey string, payload map[string]any) *http.Response {
	t.Helper()

	body, err := json.Marshal(payload)
	if err != nil {
		t.Fatalf("json.Marshal() error = %v", err)
	}

	request, err := http.NewRequest(http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		t.Fatalf("NewRequest() error = %v", err)
	}
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("X-API-Key", apiKey)

	response, err := http.DefaultClient.Do(request)
	if err != nil {
		t.Fatalf("request error = %v", err)
	}
	return response
}

func doGETRequest(t *testing.T, url, apiKey string) *http.Response {
	t.Helper()
	request, err := http.NewRequest(http.MethodGet, url, nil)
	if err != nil {
		t.Fatalf("NewRequest() error = %v", err)
	}
	if apiKey != "" {
		request.Header.Set("X-API-Key", apiKey)
	}
	response, err := http.DefaultClient.Do(request)
	if err != nil {
		t.Fatalf("GET request error = %v", err)
	}
	return response
}

func mustStrategyDir(t *testing.T) string {
	t.Helper()

	path, err := filepath.Abs(filepath.Join("..", "..", "strategy"))
	if err != nil {
		t.Fatalf("filepath.Abs() error = %v", err)
	}
	return path
}

func decodeResponseBody(t *testing.T, reader io.Reader, destination any) {
	t.Helper()

	if err := json.NewDecoder(reader).Decode(destination); err != nil {
		t.Fatalf("json decode error = %v", err)
	}
}

func timePtr(value time.Time) *time.Time {
	return &value
}

// newTestServerForLotSizing builds a minimal API server for the dynamic
// lot-sizing tests. It uses the real strategy dir (mustStrategyDir) so the
// loader finds valid .pine files; the test cases don't depend on engine
// output, only on signal-publish plumbing.
func newTestServerForLotSizing(t *testing.T, maxRiskPct float64) (*httptest.Server, *store.FileStore, func()) {
	t.Helper()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         filepath.Join(dir, "signals.jsonl"),
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		AdminAPIKey:      "admin-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
		EAMaxRiskPct:     maxRiskPct,
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	cleanup := func() { server.Close() }
	return server, signalStore, cleanup
}

func TestSymbolSpecEndpointAcceptsValidPayload(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	resp := doJSONRequest(t, server.URL+"/api/v1/symbol-spec", "consumer-key", map[string]any{
		"symbol":     "WTI",
		"tick_size":  0.01,
		"tick_value": 1.0,
		"min_lot":    0.01,
		"max_lot":    10.0,
		"lot_step":   0.01,
	})
	if resp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("status = %d, want 201; body=%s", resp.StatusCode, body)
	}
}

func TestSymbolSpecEndpointRejectsZeroTickSize(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	resp := doJSONRequest(t, server.URL+"/api/v1/symbol-spec", "consumer-key", map[string]any{
		"symbol":     "WTI",
		"tick_size":  0.0, // invalid
		"tick_value": 1.0,
		"min_lot":    0.01,
		"max_lot":    10.0,
		"lot_step":   0.01,
	})
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400", resp.StatusCode)
	}
}

func TestGetSymbolSpecReturnsAllAndSingle(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	// Empty: GET /api/v1/symbol-spec should return count=0
	resp := doGETRequest(t, server.URL+"/api/v1/symbol-spec", "admin-key")
	if resp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("empty GET status = %d, want 200; body=%s", resp.StatusCode, body)
	}
	var empty struct {
		Success bool            `json:"success"`
		Count   int             `json:"count"`
		Specs   map[string]any  `json:"specs"`
	}
	decodeResponseBody(t, resp.Body, &empty)
	if !empty.Success || empty.Count != 0 || len(empty.Specs) != 0 {
		t.Fatalf("empty state: success=%v count=%d specs=%v", empty.Success, empty.Count, empty.Specs)
	}

	// POST two specs
	for _, sym := range []string{"WTI", "XAUUSD"} {
		r := doJSONRequest(t, server.URL+"/api/v1/symbol-spec", "consumer-key", map[string]any{
			"symbol":     sym,
			"tick_size":  0.01,
			"tick_value": 1.0,
			"min_lot":    0.01,
			"max_lot":    10.0,
			"lot_step":   0.01,
		})
		if r.StatusCode != http.StatusCreated {
			body, _ := io.ReadAll(r.Body)
			t.Fatalf("POST %s status = %d, want 201; body=%s", sym, r.StatusCode, body)
		}
	}

	// GET all: should be 2
	resp = doGETRequest(t, server.URL+"/api/v1/symbol-spec", "admin-key")
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("GET all status = %d, want 200", resp.StatusCode)
	}
	var all struct {
		Success bool           `json:"success"`
		Count   int            `json:"count"`
		Specs   map[string]any `json:"specs"`
	}
	decodeResponseBody(t, resp.Body, &all)
	if !all.Success || all.Count != 2 || len(all.Specs) != 2 {
		t.Fatalf("after POST: success=%v count=%d specs=%v", all.Success, all.Count, all.Specs)
	}
	if _, ok := all.Specs["WTI"]; !ok {
		t.Fatalf("expected WTI in specs, got %v", all.Specs)
	}

	// GET single by symbol: 200 with spec
	resp = doGETRequest(t, server.URL+"/api/v1/symbol-spec?symbol=WTI", "consumer-key")
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("GET single status = %d, want 200", resp.StatusCode)
	}
	var single struct {
		Success bool   `json:"success"`
		Symbol  string `json:"symbol"`
		Spec    struct {
			TickSize float64 `json:"tick_size"`
		} `json:"spec"`
	}
	decodeResponseBody(t, resp.Body, &single)
	if !single.Success || single.Symbol != "WTI" || single.Spec.TickSize != 0.01 {
		t.Fatalf("single GET: success=%v symbol=%s tick_size=%v", single.Success, single.Symbol, single.Spec.TickSize)
	}

	// GET missing symbol: 404
	resp = doGETRequest(t, server.URL+"/api/v1/symbol-spec?symbol=ZZZZ", "admin-key")
	if resp.StatusCode != http.StatusNotFound {
		t.Fatalf("GET missing status = %d, want 404", resp.StatusCode)
	}

	// All three roles can read
	for _, key := range []string{"publisher-key", "consumer-key", "admin-key"} {
		resp = doGETRequest(t, server.URL+"/api/v1/symbol-spec", key)
		if resp.StatusCode != http.StatusOK {
			t.Fatalf("GET as %s status = %d, want 200", key, resp.StatusCode)
		}
	}

	// No API key: 401
	resp = doGETRequest(t, server.URL+"/api/v1/symbol-spec", "")
	if resp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("GET no-auth status = %d, want 401", resp.StatusCode)
	}
}

// TestSymbolSpecExtendedLotFields verifies the v3.13 extended lot spec:
// point/digits/contract_size are stored and returned, and legacy payloads
// without them are still accepted (backward compatible with older EAs).
func TestSymbolSpecExtendedLotFields(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	// Extended payload (EA v3.13 shape).
	r := doJSONRequest(t, server.URL+"/api/v1/symbol-spec", "consumer-key", map[string]any{
		"symbol":        "WTI",
		"tick_size":     0.001,
		"tick_value":    1.0,
		"min_lot":       0.01,
		"max_lot":       100.0,
		"lot_step":      0.01,
		"point":         0.001,
		"digits":        3,
		"contract_size": 1000.0,
	})
	if r.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(r.Body)
		t.Fatalf("extended POST status = %d, want 201; body=%s", r.StatusCode, body)
	}
	spec, ok := st.GetSymbolSpec("WTI")
	if !ok {
		t.Fatalf("expected WTI spec to be stored")
	}
	if spec.Point != 0.001 || spec.Digits != 3 || spec.ContractSize != 1000.0 {
		t.Fatalf("extended fields not stored: point=%v digits=%v contract_size=%v",
			spec.Point, spec.Digits, spec.ContractSize)
	}

	// Legacy payload (no extended fields) still accepted.
	r = doJSONRequest(t, server.URL+"/api/v1/symbol-spec", "consumer-key", map[string]any{
		"symbol":     "SPX500",
		"tick_size":  0.01,
		"tick_value": 0.01,
		"min_lot":    0.01,
		"max_lot":    100.0,
		"lot_step":   0.01,
	})
	if r.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(r.Body)
		t.Fatalf("legacy POST status = %d, want 201; body=%s", r.StatusCode, body)
	}

	// Negative extended field rejected.
	r = doJSONRequest(t, server.URL+"/api/v1/symbol-spec", "consumer-key", map[string]any{
		"symbol":        "XAUUSD",
		"tick_size":     0.01,
		"tick_value":    1.0,
		"min_lot":       0.01,
		"max_lot":       50.0,
		"lot_step":      0.01,
		"contract_size": -1.0,
	})
	if r.StatusCode != http.StatusBadRequest {
		t.Fatalf("negative contract_size status = %d, want 400", r.StatusCode)
	}
}

func TestExecQueueLifecycle(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	enqueue := func(key string, payload map[string]any) (int, map[string]any) {
		resp := doJSONRequest(t, server.URL+"/api/v1/exec/commands", key, payload)
		defer resp.Body.Close()
		var body map[string]any
		decodeResponseBody(t, resp.Body, &body)
		return resp.StatusCode, body
	}

	// Publisher key must not enqueue (market-order capability is admin-only).
	if code, _ := enqueue("publisher-key", map[string]any{"type": "GET_ACCOUNT"}); code != http.StatusForbidden {
		t.Fatalf("publisher enqueue status = %d, want 403", code)
	}
	// Unknown type rejected.
	if code, _ := enqueue("admin-key", map[string]any{"type": "BUY_NOW"}); code != http.StatusBadRequest {
		t.Fatalf("bad type status = %d, want 400", code)
	}
	// Market order without stop loss rejected (no unprotected live orders).
	if code, _ := enqueue("admin-key", map[string]any{"type": "MARKET_BUY", "symbol": "WTI"}); code != http.StatusBadRequest {
		t.Fatalf("missing SL status = %d, want 400", code)
	}
	// Market order without symbol rejected.
	if code, _ := enqueue("admin-key", map[string]any{"type": "MARKET_SELL", "stop_loss": 90.0}); code != http.StatusBadRequest {
		t.Fatalf("missing symbol status = %d, want 400", code)
	}
	// GET_SPEC without symbol rejected.
	if code, _ := enqueue("admin-key", map[string]any{"type": "GET_SPEC"}); code != http.StatusBadRequest {
		t.Fatalf("spec without symbol status = %d, want 400", code)
	}

	// Valid market buy.
	code, buyBody := enqueue("admin-key", map[string]any{
		"type": "MARKET_BUY", "symbol": "WTI", "lots": 0.07,
		"stop_loss": 90.5, "take_profit": 92.0, "note": "test-buy",
	})
	if code != http.StatusCreated {
		t.Fatalf("buy enqueue status = %d, want 201; body=%v", code, buyBody)
	}
	buyCmd := buyBody["command"].(map[string]any)
	buyID, _ := buyCmd["id"].(string)
	if buyID == "" || buyCmd["status"] != "PENDING" || buyCmd["direction"] != "LONG" {
		t.Fatalf("unexpected buy command shape: %v", buyCmd)
	}
	// Valid spec query.
	code, specBody := enqueue("admin-key", map[string]any{"type": "GET_SPEC", "symbol": "WTI"})
	if code != http.StatusCreated {
		t.Fatalf("spec enqueue status = %d, want 201", code)
	}
	specID, _ := specBody["command"].(map[string]any)["id"].(string)

	// Poll as consumer sees both, with age_seconds for EA freshness checks.
	resp := doGETRequest(t, server.URL+"/api/v1/exec/commands/poll?consumer_id=ea-test", "consumer-key")
	var poll struct {
		Success  bool             `json:"success"`
		Count    int              `json:"count"`
		Commands []map[string]any `json:"commands"`
	}
	decodeResponseBody(t, resp.Body, &poll)
	resp.Body.Close()
	if resp.StatusCode != http.StatusOK || !poll.Success || poll.Count != 2 {
		t.Fatalf("poll status = %d success=%v count=%d, want 200/true/2", resp.StatusCode, poll.Success, poll.Count)
	}
	seen := map[string]bool{}
	for _, c := range poll.Commands {
		id, _ := c["id"].(string)
		seen[id] = true
		if _, ok := c["age_seconds"]; !ok {
			t.Fatalf("poll item missing age_seconds: %v", c)
		}
	}
	if !seen[buyID] || !seen[specID] {
		t.Fatalf("poll missing enqueued ids: %v", seen)
	}

	postResult := func(key string, payload map[string]any) (int, map[string]any) {
		resp := doJSONRequest(t, server.URL+"/api/v1/exec/results", key, payload)
		defer resp.Body.Close()
		var body map[string]any
		decodeResponseBody(t, resp.Body, &body)
		return resp.StatusCode, body
	}

	// Failure result without message rejected.
	if code, _ := postResult("consumer-key", map[string]any{"command_id": buyID, "ok": false}); code != http.StatusBadRequest {
		t.Fatalf("messageless failure status = %d, want 400", code)
	}
	// Unknown command id → 404.
	if code, _ := postResult("consumer-key", map[string]any{"command_id": "cmd_missing", "ok": true}); code != http.StatusNotFound {
		t.Fatalf("unknown id status = %d, want 404", code)
	}
	// Success result finalizes the buy.
	code, resBody := postResult("consumer-key", map[string]any{
		"command_id": buyID, "ok": true, "ticket": "123456", "price": 91.2, "lots": 0.07,
	})
	if code != http.StatusOK || resBody["duplicate"] != false {
		t.Fatalf("result status = %d body=%v, want 200 duplicate:false", code, resBody)
	}
	if resBody["command"].(map[string]any)["status"] != "DONE" {
		t.Fatalf("expected DONE, got %v", resBody["command"])
	}
	// Repeat post is idempotent.
	code, resBody = postResult("consumer-key", map[string]any{"command_id": buyID, "ok": true, "ticket": "123456"})
	if code != http.StatusOK || resBody["duplicate"] != true {
		t.Fatalf("repeat result status = %d body=%v, want 200 duplicate:true", code, resBody)
	}
	// Failure with message finalizes the spec query as FAILED.
	code, _ = postResult("consumer-key", map[string]any{"command_id": specID, "ok": false, "message": "no quote"})
	if code != http.StatusOK {
		t.Fatalf("failure result status = %d, want 200", code)
	}

	// Poll now returns nothing (both finalized).
	resp = doGETRequest(t, server.URL+"/api/v1/exec/commands/poll", "consumer-key")
	var poll2 struct {
		Success bool `json:"success"`
		Count   int  `json:"count"`
	}
	decodeResponseBody(t, resp.Body, &poll2)
	resp.Body.Close()
	if poll2.Count != 0 {
		t.Fatalf("post-result poll count = %d, want 0", poll2.Count)
	}

	// List shows both with statuses; filter selects DONE only.
	resp = doGETRequest(t, server.URL+"/api/v1/exec/commands?status=DONE", "admin-key")
	var list struct {
		Success  bool             `json:"success"`
		Count    int              `json:"count"`
		Commands []map[string]any `json:"commands"`
	}
	decodeResponseBody(t, resp.Body, &list)
	resp.Body.Close()
	if !list.Success || list.Count != 1 || list.Commands[0]["status"] != "DONE" {
		t.Fatalf("filtered list = %+v, want 1 DONE", list)
	}
	// Publisher key may list (dashboard reads), consumer may not.
	resp = doGETRequest(t, server.URL+"/api/v1/exec/commands", "publisher-key")
	resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("publisher list status = %d, want 200", resp.StatusCode)
	}
	resp = doGETRequest(t, server.URL+"/api/v1/exec/commands", "consumer-key")
	resp.Body.Close()
	if resp.StatusCode != http.StatusForbidden {
		t.Fatalf("consumer list status = %d, want 403", resp.StatusCode)
	}
}

func TestExecQueueStoreExpiry(t *testing.T) {
	t.Parallel()
	_, st, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	now := time.Now().UTC()
	// Already-expired pending command never surfaces in polls.
	expired := model.ExecCommand{
		ID: "cmd_expired", Type: model.ExecGetAccount,
		Status: model.ExecPending, CreatedAt: now.Add(-time.Hour), ExpiresAt: now.Add(-time.Minute),
	}
	if _, err := st.EnqueueExecCommand(expired, now); err != nil {
		t.Fatalf("enqueue expired: %v", err)
	}
	if got := st.PendingExecCommands(now); len(got) != 0 {
		t.Fatalf("pending with expired entry = %d, want 0", len(got))
	}
	// Finalized commands older than retention are pruned on the next enqueue.
	old := model.ExecCommand{
		ID: "cmd_old", Type: model.ExecGetAccount,
		Status: model.ExecPending, CreatedAt: now.Add(-2 * time.Hour), ExpiresAt: now.Add(-time.Hour),
	}
	stored, err := st.EnqueueExecCommand(old, now)
	if err != nil {
		t.Fatalf("enqueue old: %v", err)
	}
	_ = stored
	res := model.ExecResult{OK: true, Message: "old", At: now.Add(-25 * time.Hour)}
	if _, _, err := st.RecordExecResult("cmd_old", res, now); err != nil {
		t.Fatalf("finalize old: %v", err)
	}
	fresh := model.ExecCommand{
		ID: "cmd_fresh", Type: model.ExecGetAccount,
		Status: model.ExecPending, CreatedAt: now, ExpiresAt: now.Add(time.Hour),
	}
	if _, err := st.EnqueueExecCommand(fresh, now); err != nil {
		t.Fatalf("enqueue fresh: %v", err)
	}
	if _, ok := st.GetExecCommand("cmd_old"); ok {
		t.Fatalf("expected cmd_old to be pruned")
	}
	if _, ok := st.GetExecCommand("cmd_fresh"); !ok {
		t.Fatalf("expected cmd_fresh to survive")
	}
}

func TestPositionSyncCapturesBalance(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	resp := doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-live-01",
		"balance":     6498.50,
		"equity":      6510.20,
		"positions":   []map[string]any{},
	})
	if resp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("sync status = %d, want 200; body=%s", resp.StatusCode, body)
	}

	bal, eq, age, ok := st.GetConsumerBalance("executor-live-01")
	if !ok {
		t.Fatalf("expected balance to be stored")
	}
	if bal != 6498.50 {
		t.Errorf("balance = %f, want 6498.50", bal)
	}
	if eq != 6510.20 {
		t.Errorf("equity = %f, want 6510.20", eq)
	}
	if age < 0 || age > 5*time.Second {
		t.Errorf("balance age = %v, want < 5s", age)
	}
}

func TestPositionSyncZeroBalanceDoesNotClobberExisting(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	// First sync with a real balance.
	doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-live-01",
		"balance":     6498.50,
		"equity":      6510.20,
		"positions":   []map[string]any{},
	})

	// Second sync with balance=0 must NOT clobber the last known value.
	doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-live-01",
		"balance":     0.0,
		"equity":      0.0,
		"positions":   []map[string]any{},
	})

	bal, _, _, _ := st.GetConsumerBalance("executor-live-01")
	if bal != 6498.50 {
		t.Errorf("balance after zero-sync = %f, want 6498.50 (last known)", bal)
	}
}

func TestSuggestedLotsComputedAtPublish(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	// Register WTI contract spec (typical WTI contract: $0.01 tick, $1/tick value).
	if _, err := st.UpsertSymbolSpec(model.SymbolSpecRequest{
		Symbol: "WTI", TickSize: 0.01, TickValue: 1.0,
		MinLot: 0.01, MaxLot: 10.0, LotStep: 0.01,
	}, time.Now().UTC()); err != nil {
		t.Fatalf("UpsertSymbolSpec() error = %v", err)
	}

	// Record consumer balance.
	doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-live-01",
		"balance":     6498.00,
		"equity":      6510.00,
		"positions":   []map[string]any{},
	})

	// Publish a WTI SHORT signal: entry 91.601, SL 92.478 (distance 0.877).
	// Expected: risk_cap = 64.98, risk_per_lot = (0.877/0.01)*1.0 = 87.70,
	//           suggested = 0.741, normalized to lot_step 0.01 -> 0.74.
	resp := doJSONRequest(t, server.URL+"/api/v1/signals?consumer_id=executor-live-01", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"symbol":      "WTI",
		"timeframe":   "M1",
		"direction":   "SHORT",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 91.601,
		"stop_loss":   92.478,
	})
	if resp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("publish status = %d, want 201; body=%s", resp.StatusCode, body)
	}
	var body struct {
		Signal struct {
			SuggestedLots *float64 `json:"suggested_lots"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &body)

	if body.Signal.SuggestedLots == nil {
		// diagnostic: re-read balance from store
		bal, _, age, ok := st.GetConsumerBalance("executor-live-01")
		spec, specOK := st.GetSymbolSpec("WTI")
		t.Fatalf("expected suggested_lots to be computed, got nil; balance=(%f, %v, age=%v); spec=(%+v, %v); max_risk_pct=%v", bal, ok, age, spec, specOK, 1.0)
	}
	got := *body.Signal.SuggestedLots
	want := 0.74
	if math.Abs(got-want) > 0.005 {
		t.Errorf("suggested_lots = %f, want ~%f", got, want)
	}
}

func TestSuggestedLotsPrefersContractImpliedTickValue(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	now := time.Now().UTC()
	// Live broker values 2026-09-06 (fill-verified): WTI tick 0.001 /
	// tick_value $1.00 (10x high) / contract 100; SPX500 tick 0.01 /
	// tick_value $0.01 (10x low) / contract 10.
	specs := []model.SymbolSpecRequest{
		{Symbol: "WTI", TickSize: 0.001, TickValue: 1.0, MinLot: 0.01, MaxLot: 100.0, LotStep: 0.01, ContractSize: 100.0},
		{Symbol: "SPX500", TickSize: 0.01, TickValue: 0.01, MinLot: 0.01, MaxLot: 100.0, LotStep: 0.01, ContractSize: 10.0},
		// Legacy spec without contract size keeps the old TickValue behavior.
		{Symbol: "WTIL", TickSize: 0.001, TickValue: 1.0, MinLot: 0.01, MaxLot: 100.0, LotStep: 0.01},
	}
	for _, spec := range specs {
		if _, err := st.UpsertSymbolSpec(spec, now); err != nil {
			t.Fatalf("UpsertSymbolSpec(%s) error = %v", spec.Symbol, err)
		}
	}

	// Live account balance at verification time.
	doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-live-01",
		"balance":     6514.04,
		"equity":      6514.04,
		"positions":   []map[string]any{},
	})

	publish := func(symbol string, entry, stop float64) float64 {
		resp := doJSONRequest(t, server.URL+"/api/v1/signals?consumer_id=executor-live-01", "publisher-key", map[string]any{
			"strategy_id": "sr-breakout-v1",
			"symbol":      symbol,
			"timeframe":   "M1",
			"direction":   "LONG",
			"signal_time": now.Format(time.RFC3339),
			"entry_price": entry,
			"stop_loss":   stop,
		})
		if resp.StatusCode != http.StatusCreated {
			body, _ := io.ReadAll(resp.Body)
			t.Fatalf("publish %s status = %d, want 201; body=%s", symbol, resp.StatusCode, body)
		}
		var body struct {
			Signal struct {
				SuggestedLots *float64 `json:"suggested_lots"`
			} `json:"signal"`
		}
		decodeResponseBody(t, resp.Body, &body)
		if body.Signal.SuggestedLots == nil {
			t.Fatalf("publish %s: expected suggested_lots, got nil", symbol)
		}
		return *body.Signal.SuggestedLots
	}

	// WTI: risk_cap=65.1404, distance 1.0 -> 1000 ticks x $0.10 = $100/lot
	// -> 0.6514 -> step 0.01 -> 0.65. (Old math: $1000/lot -> 0.06.)
	if got := publish("WTI", 91.5, 90.5); math.Abs(got-0.65) > 0.005 {
		t.Errorf("WTI suggested_lots = %f, want ~0.65", got)
	}
	// SPX500 (real 09-05 fill prices): distance 18.02 -> 1802 ticks x $0.10
	// = $180.20/lot -> 0.3615 -> 0.36. (Old math: $18.02/lot -> 3.61.)
	if got := publish("SPX500", 7711.95, 7693.93); math.Abs(got-0.36) > 0.005 {
		t.Errorf("SPX500 suggested_lots = %f, want ~0.36", got)
	}
	// Legacy spec without contract size: raw TickValue math preserved.
	if got := publish("WTIL", 91.5, 90.5); math.Abs(got-0.06) > 0.005 {
		t.Errorf("WTIL suggested_lots = %f, want ~0.06", got)
	}
}

func TestPublishRejectsOverBudgetMinLot(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	now := time.Now().UTC()
	if _, err := st.UpsertSymbolSpec(model.SymbolSpecRequest{
		Symbol: "WTI", TickSize: 0.001, TickValue: 1.0,
		MinLot: 0.01, MaxLot: 100.0, LotStep: 0.01, ContractSize: 100.0,
	}, now); err != nil {
		t.Fatalf("UpsertSymbolSpec() error = %v", err)
	}

	// $50 balance at 1% risk = $0.50 cap. Entry 91.5 / SL 90.5 is 1000
	// ticks x $0.10 = $100/lot, so min_lot 0.01 risks $1.00 — over budget.
	doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-live-01",
		"balance":     50.0,
		"equity":      50.0,
		"positions":   []map[string]any{},
	})

	publish := func(signalTime time.Time) (int, map[string]any) {
		resp := doJSONRequest(t, server.URL+"/api/v1/signals?consumer_id=executor-live-01", "publisher-key", map[string]any{
			"strategy_id": "sr-breakout-v1",
			"symbol":      "WTI",
			"timeframe":   "M1",
			"direction":   "LONG",
			"signal_time": signalTime.Format(time.RFC3339),
			"entry_price": 91.5,
			"stop_loss":   90.5,
		})
		defer resp.Body.Close()
		var body map[string]any
		decodeResponseBody(t, resp.Body, &body)
		return resp.StatusCode, body
	}

	if code, body := publish(now); code != http.StatusConflict {
		t.Fatalf("over-budget publish status = %d, want 409; body=%v", code, body)
	} else if msg, _ := body["error"].(string); !strings.Contains(msg, "min_lot") {
		t.Fatalf("over-budget error = %q, want min_lot mention", msg)
	}

	// Validation still runs first: an over-budget signal with a stale
	// signal_time gets 400 (invalid), not 409.
	if code, _ := publish(now.Add(-48 * time.Hour)); code != http.StatusBadRequest {
		t.Fatalf("stale over-budget publish status = %d, want 400", code)
	}
}

func TestSuggestedLotsClampedToMinLot(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	// Tiny balance, huge SL distance — risk_per_lot > risk_cap so suggested
	// would be a fraction. 1d behavior: the signal is REJECTED (409), not
	// clamped up to a min_lot the account cannot afford (clamping up always
	// implies minLotRisk > cap, so the old clamp-up path is now unreachable
	// and retained only as defense in depth).
	if _, err := st.UpsertSymbolSpec(model.SymbolSpecRequest{
		Symbol: "WTI", TickSize: 0.01, TickValue: 1.0,
		MinLot: 0.01, MaxLot: 10.0, LotStep: 0.01,
	}, time.Now().UTC()); err != nil {
		t.Fatalf("UpsertSymbolSpec() error = %v", err)
	}
	doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-tiny",
		"balance":     100.00,
		"equity":      100.00,
		"positions":   []map[string]any{},
	})

	// SL = $10, tick_size 0.01, tick_value 1.0 => risk_per_lot = $1000.
	// cap = $1.0 (1% of $100). min_lot 0.01 risks $10.00 — over budget.
	resp := doJSONRequest(t, server.URL+"/api/v1/signals?consumer_id=executor-tiny", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"symbol":      "WTI",
		"timeframe":   "M1",
		"direction":   "SHORT",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 100.00,
		"stop_loss":   110.00,
	})
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusConflict {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("over-budget publish status = %d, want 409; body=%s", resp.StatusCode, body)
	}
	var body struct {
		Error string `json:"error"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if !strings.Contains(body.Error, "min_lot") {
		t.Errorf("over-budget error = %q, want min_lot mention", body.Error)
	}
}

func TestSuggestedLotsSkippedWhenNoSymbolSpec(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	// No symbol spec registered. Server should not crash and should leave
	// suggested_lots nil.
	resp := doJSONRequest(t, server.URL+"/api/v1/signals?consumer_id=executor-x", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"symbol":      "WTI",
		"timeframe":   "M1",
		"direction":   "SHORT",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 91.601,
		"stop_loss":   92.478,
	})
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("publish status = %d, want 201", resp.StatusCode)
	}
	var body struct {
		Signal struct {
			SuggestedLots *float64 `json:"suggested_lots"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if body.Signal.SuggestedLots != nil {
		t.Errorf("expected suggested_lots=nil when no spec, got %f", *body.Signal.SuggestedLots)
	}
}

func TestSuggestedLotsPublisherOverride(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	if _, err := st.UpsertSymbolSpec(model.SymbolSpecRequest{
		Symbol: "WTI", TickSize: 0.01, TickValue: 1.0,
		MinLot: 0.01, MaxLot: 10.0, LotStep: 0.01,
	}, time.Now().UTC()); err != nil {
		t.Fatalf("UpsertSymbolSpec() error = %v", err)
	}
	doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-live-01",
		"balance":     6498.00,
		"equity":      6510.00,
		"positions":   []map[string]any{},
	})

	// Publisher-provided suggested_lots must win over server-computed value.
	resp := doJSONRequest(t, server.URL+"/api/v1/signals?consumer_id=executor-live-01", "publisher-key", map[string]any{
		"strategy_id":   "sr-breakout-v1",
		"symbol":        "WTI",
		"timeframe":     "M1",
		"direction":     "SHORT",
		"signal_time":   time.Now().UTC().Format(time.RFC3339),
		"entry_price":   91.601,
		"stop_loss":     92.478,
		"suggested_lots": 0.05, // publisher override
	})
	var body struct {
		Signal struct {
			SuggestedLots *float64 `json:"suggested_lots"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if body.Signal.SuggestedLots == nil {
		t.Fatalf("expected suggested_lots to be set")
	}
	if *body.Signal.SuggestedLots != 0.05 {
		t.Errorf("suggested_lots = %f, want 0.05 (publisher override)", *body.Signal.SuggestedLots)
	}
}

// TestSuggestedLotsAnyConsumerFallback verifies that when the publisher posts a
// bar/signal at ingest without a consumer_id (the real MT4 publisher path), the
// server still computes suggested_lots using the freshest known balance from
// any registered consumer. Regression guard for the 2026-07-20 fix that
// revived dynamic lot sizing after 6 weeks of nil suggested_lots.
func TestSuggestedLotsAnyConsumerFallback(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	if _, err := st.UpsertSymbolSpec(model.SymbolSpecRequest{
		Symbol: "XAUUSD", TickSize: 0.01, TickValue: 1.0,
		MinLot: 0.01, MaxLot: 50.0, LotStep: 0.01,
	}, time.Now().UTC()); err != nil {
		t.Fatalf("UpsertSymbolSpec() error = %v", err)
	}

	// EA reports balance — no consumer_id on the signal endpoint.
	doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-live-01",
		"balance":     6500.00,
		"equity":      6510.00,
		"positions":   []map[string]any{},
	})

	// Publisher calls /signals WITHOUT consumer_id — the production path.
	resp := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 4095.45,
		"stop_loss":   4073.50,
	})
	if resp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("publish status = %d, want 201; body=%s", resp.StatusCode, body)
	}
	var body struct {
		Signal struct {
			SuggestedLots *float64 `json:"suggested_lots"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if body.Signal.SuggestedLots == nil {
		// diagnostic
		bal, _, age, ok := st.GetConsumerBalance("executor-live-01")
		anyID, anyBal, _, anyAge, anyOK := st.AnyConsumerBalance()
		spec, specOK := st.GetSymbolSpec("XAUUSD")
		t.Fatalf("expected suggested_lots via any-consumer fallback, got nil; balance=(%f, %v, age=%v); any=(id=%s bal=%f age=%v ok=%v); spec=(%+v, %v)", bal, ok, age, anyID, anyBal, anyAge, anyOK, spec, specOK)
	}
	// 1% of $6500 = $65 cap; SL dist = 21.95; tick=0.01, tickval=1 → risk/lot = 2195
	// → suggested = 65/2195 = 0.0296 → clamp to min_lot 0.01. We only assert
	// the field is non-nil and positive (the floor dominates for XAUUSD).
	if *body.Signal.SuggestedLots < 0.01 || *body.Signal.SuggestedLots > 0.05 {
		t.Errorf("suggested_lots = %f, want ~0.03 (XAUUSD min_lot floor)", *body.Signal.SuggestedLots)
	}
}

// TestSuggestedLotsNoBalanceStillNil covers the edge case where the publisher
// posts a signal before any consumer has ever synced a balance — must remain
// nil (not crash, not invent a value).
func TestSuggestedLotsNoBalanceStillNil(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	if _, err := st.UpsertSymbolSpec(model.SymbolSpecRequest{
		Symbol: "WTI", TickSize: 0.001, TickValue: 1.0,
		MinLot: 0.01, MaxLot: 100.0, LotStep: 0.01,
	}, time.Now().UTC()); err != nil {
		t.Fatalf("UpsertSymbolSpec() error = %v", err)
	}

	// No balance sync at all — first ingest ever.
	resp := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"symbol":      "WTI",
		"timeframe":   "M1",
		"direction":   "SHORT",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 81.366,
		"stop_loss":   81.650,
	})
	if resp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("publish status = %d, want 201; body=%s", resp.StatusCode, body)
	}
	var body struct {
		Signal struct {
			SuggestedLots *float64 `json:"suggested_lots"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if body.Signal.SuggestedLots != nil {
		t.Errorf("expected suggested_lots=nil with no consumer balance, got %f", *body.Signal.SuggestedLots)
	}
}

// TestAcknowledgeSetsStatusConsumed is a regression guard for the 2026-07-20
// observability fix: a successful /signals/ack must flip the signal status
// from ACTIVE to CONSUMED (not leave it as EXPIRED), so the signal_history
// view reflects that the signal was actually executed.
func TestAcknowledgeSetsStatusConsumed(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	publishResp := doJSONRequest(t, server.URL+"/api/v1/signals?consumer_id=executor-live-01", "publisher-key", map[string]any{
		"strategy_id":   "sr-breakout-v1",
		"symbol":        "WTI",
		"timeframe":     "M1",
		"direction":     "SHORT",
		"signal_time":   time.Now().UTC().Format(time.RFC3339),
		"entry_price":   81.30,
		"stop_loss":     81.60,
		"suggested_lots": 0.07,
	})
	if publishResp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(publishResp.Body)
		t.Fatalf("publish status = %d, want 201; body=%s", publishResp.StatusCode, body)
	}
	var pubBody struct {
		Signal struct {
			ID     string             `json:"id"`
			Status model.SignalStatus `json:"status"`
		} `json:"signal"`
	}
	decodeResponseBody(t, publishResp.Body, &pubBody)
	if pubBody.Signal.ID == "" {
		t.Fatal("publish returned empty signal id")
	}
	if pubBody.Signal.Status != model.SignalStatusActive {
		t.Fatalf("newly published signal status = %s, want ACTIVE", pubBody.Signal.Status)
	}

	ackResp := doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    pubBody.Signal.ID,
		"consumer_id":  "executor-live-01",
		"order_ticket": "248791280",
		"note":         "placed by executor",
	})
	if ackResp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(ackResp.Body)
		t.Fatalf("ack status = %d, want 200; body=%s", ackResp.StatusCode, body)
	}

	// History must now show CONSUMED.
	histResp := doGETRequest(t, server.URL+"/api/v1/signals/history?limit=10", "admin-key")
	var hist struct {
		Signals []struct {
			ID     string             `json:"id"`
			Status model.SignalStatus `json:"status"`
		} `json:"signals"`
	}
	decodeResponseBody(t, histResp.Body, &hist)
	var found bool
	for _, s := range hist.Signals {
		if s.ID == pubBody.Signal.ID {
			found = true
			if s.Status != model.SignalStatusConsumed {
				// diagnostic: direct store fetch
				direct, _ := st.Get(pubBody.Signal.ID)
				t.Errorf("acked signal history status = %s, want CONSUMED; direct store status = %s", s.Status, direct.Status)
			}
		}
	}
	if !found {
		t.Fatalf("signal %s not found in history", pubBody.Signal.ID)
	}
}

// TestEngineLogLineExposesAllSkipCounters is a regression guard for the
// 2026-06-14 P2 fix: the api-strategy-engine log line emitted during bar ingest
// must include duplicate_skipped, expired_skipped, and too_old_skipped so the
// daily-trade-monitor can distinguish why generated signals fail to publish.
func TestEngineLogLineExposesAllSkipCounters(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataPath := filepath.Join(dir, "signals.jsonl")
	signalStore, err := store.NewFileStore(dataPath, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         dataPath,
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
		Instruments:      []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	// Loosen strategy so we can construct a deterministic path that produces
	// >=1 generated signal and exercises the skip counters on a follow-up
	// ingest. The test cares about the log line format, not the strategy math.
	strategy := apiServer.strategies.BySymbol["XAUUSD"]
	strategy.Config.LookbackBars = 20
	strategy.Config.PriceBuckets = 20
	strategy.Config.MinZoneStrengthToSignal = 5
	strategy.Config.MinConsolidationBars = 1
	strategy.Config.ConfirmationBars = 1
	strategy.Config.RequireConfirmation = true
	strategy.Config.BreakoutMarginBuckets = 0.0
	strategy.Config.FakeoutCooldownBars = 0
	strategy.Config.WaitForRetest = false
	strategy.Config.MinTPDistancePct = 0.0
	strategy.Config.MinRiskRewardMultiplier = 1.0
	strategy.Config.MaxEntryGapMultiplier = 0.0
	strategy.Config.MaxStopLossPoints = 0.0
	strategy.Config.MinBreakoutDistancePct = 0.0
	strategy.Config.TradingSession = ""
	strategy.Config.MinStopLossTicks = 5
	strategy.Config.StrongMin = 20
	strategy.Config.MajorMin = 40
	apiServer.strategies.BySymbol["XAUUSD"] = strategy

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	ingestPayload := map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-xauusd",
		"collector_id": "collector-01",
		"symbol":       "XAUUSD",
		"timeframe":    "M1",
		"point_size":   0.1,
		"digits":       1,
		"bars": []map[string]any{{
			"open_time": time.Now().UTC().Truncate(time.Minute).Format(time.RFC3339),
			"open":      100.0,
			"high":      100.0,
			"low":       100.0,
			"close":     100.0,
			"volume":    100,
		}},
	}

	ingestResponse := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", ingestPayload)
	if ingestResponse.StatusCode != http.StatusCreated {
		t.Fatalf("ingest status = %d, want %d", ingestResponse.StatusCode, http.StatusCreated)
	}
	ingestResponse.Body.Close()

	// Read the signals.jsonl directly and find the api-strategy-engine log
	// entry. Assert it contains the three new skip counters required for the
	// daily-trade-monitor to diagnose the "0 published" pattern.
	data, rerr := os.ReadFile(dataPath)
	if rerr != nil {
		t.Fatalf("read signals.jsonl: %v", rerr)
	}
	logLine := ""
	for _, line := range strings.Split(string(data), "\n") {
		if !strings.Contains(line, `"source":"api-strategy-engine"`) {
			continue
		}
		logLine = line
		break
	}
	if logLine == "" {
		t.Fatal("no api-strategy-engine log line found in signals.jsonl")
	}

	required := []string{
		"duplicate_skipped=",
		"expired_skipped=",
		"too_old_skipped=",
		"stale_skipped=",
	}
	for _, field := range required {
		if !strings.Contains(logLine, field) {
			t.Errorf("engine log line missing %q field; line=%s", field, logLine)
		}
	}
}

// --- Risk Engine on External Publish (D10) ---

// newTestServerForRisk builds a test server with risk engine limits set.
func newTestServerForRisk(t *testing.T, maxPositionsPerSymbol int, minSignalIntervalSec int) (*httptest.Server, *store.FileStore, func()) {
	t.Helper()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		AdminAPIKey:          "admin-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		RiskMaxPositionsPerSymbol: maxPositionsPerSymbol,
		RiskMinSignalInterval:     time.Duration(minSignalIntervalSec) * time.Second,
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	cleanup := func() { server.Close() }
	return server, signalStore, cleanup
}

// TestPublishRefusedByMaxPositionsPerSymbol verifies that an external publish
// exceeding max_positions_per_symbol is refused with a non-2xx status (D10,
// VAL-API-009).
func TestPublishRefusedByMaxPositionsPerSymbol(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 1, 0)
	defer cleanup()

	// Register an OPEN position for XAUUSD via the positions sync endpoint.
	doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-01",
		"positions": []map[string]any{{
			"ticket":      "111",
			"symbol":      "XAUUSD",
			"direction":   "LONG",
			"open_time":   time.Now().UTC().Format(time.RFC3339),
			"open_price":  3020.0,
			"stop_loss":   3018.0,
			"take_profit": 3025.0,
			"lots":        0.07,
			"profit":      0.0,
			"commission":  0.0,
			"swap":        0.0,
			"status":      "OPEN",
		}},
	})

	// Try to publish another XAUUSD OPEN — should be refused.
	resp := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 3020.5,
		"stop_loss":   3018.5,
	})
	if resp.StatusCode != http.StatusConflict {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("publish with max_position limit status = %d, want %d; body=%s", resp.StatusCode, http.StatusConflict, body)
	}

	var body struct {
		Success bool   `json:"success"`
		Error   string `json:"error"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if body.Success {
		t.Fatal("refused publish indicated success")
	}
	if body.Error == "" {
		t.Fatal("refused publish had no error message")
	}
	if !strings.Contains(body.Error, "max_positions_per_symbol") {
		t.Errorf("error message didn't name the risk reason: %s", body.Error)
	}

	// History must not contain the refused signal.
	histResp := doGETRequest(t, server.URL+"/api/v1/signals/history?status=ACTIVE&symbol=XAUUSD", "admin-key")
	var hist struct {
		Count   int `json:"count"`
		Signals []struct {
			StrategyID string `json:"strategy_id"`
		} `json:"signals"`
	}
	decodeResponseBody(t, histResp.Body, &hist)
	if hist.Count > 0 {
		t.Fatalf("history count = %d, want 0 (refused signal not stored)", hist.Count)
	}
}

// TestPublishRefusedByMinSignalInterval verifies that a second publish within
// the min_signal_interval is refused (VAL-API-010).
// Uses different idempotency_keys so the second publish is a genuinely NEW
// signal (not a duplicate) whose fingerprint won't match the first — the
// risk engine's min_signal_interval check should reject it.
func TestPublishRefusedByMinSignalInterval(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 0, 120)
	defer cleanup()

	now := time.Now().UTC()
	entry := 3020.5
	sl := 3018.5

	// First publish must succeed.
	payload1 := map[string]any{
		"strategy_id":     "sr-breakout-v1",
		"symbol":          "XAUUSD",
		"timeframe":       "M1",
		"direction":       "LONG",
		"signal_time":     now.Format(time.RFC3339),
		"entry_price":     entry,
		"stop_loss":       sl,
		"idempotency_key": "interval-test-key-1",
	}
	resp1 := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", payload1)
	if resp1.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp1.Body)
		t.Fatalf("first publish status = %d, want 201; body=%s", resp1.StatusCode, body)
	}

	// Second publish within 120s — different idempotency_key so fingerprint
	// differs, but same symbol/timeframe so min_signal_interval applies.
	payload2 := map[string]any{
		"strategy_id":     "sr-breakout-v1",
		"symbol":          "XAUUSD",
		"timeframe":       "M1",
		"direction":       "LONG",
		"signal_time":     now.Format(time.RFC3339),
		"entry_price":     entry + 0.5,
		"stop_loss":       sl + 0.5,
		"idempotency_key": "interval-test-key-2",
	}
	resp2 := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", payload2)
	if resp2.StatusCode != http.StatusConflict {
		body, _ := io.ReadAll(resp2.Body)
		t.Fatalf("second publish within interval status = %d, want %d; body=%s", resp2.StatusCode, http.StatusConflict, body)
	}

	var body struct {
		Error string `json:"error"`
	}
	decodeResponseBody(t, resp2.Body, &body)
	if !strings.Contains(body.Error, "min_signal_interval") {
		t.Errorf("error message didn't name the risk reason: %s", body.Error)
	}
}

// TestCloseNotRefusedByMinSignalInterval verifies that a CLOSE publish is NOT
// refused by min_signal_interval, even if published within the interval of an
// OPEN (VAL-API-104).
func TestCloseNotRefusedByMinSignalInterval(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 0, 120)
	defer cleanup()

	// Publish an OPEN first.
	entry := 3020.5
	sl := 3018.5
	resp := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": entry,
		"stop_loss":   sl,
	})
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("OPEN publish status = %d, want 201", resp.StatusCode)
	}

	// Publish a CLOSE within the interval — must NOT be refused.
	closeResp := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"action":      "CLOSE",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
	})
	if closeResp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(closeResp.Body)
		t.Fatalf("CLOSE publish within interval status = %d, want 201; body=%s", closeResp.StatusCode, body)
	}
}

// TestRiskAllowedPublishUnchanged verifies that a risk-allowed publish still
// returns 201 and the signal is offerable (VAL-API-012).
func TestRiskAllowedPublishUnchanged(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 1, 120)
	defer cleanup()

	resp := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 3020.5,
		"stop_loss":   3018.5,
	})
	if resp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("risk-allowed publish status = %d, want 201; body=%s", resp.StatusCode, body)
	}

	var body struct {
		Success bool `json:"success"`
		Signal  struct {
			ID     string `json:"id"`
			Status string `json:"status"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if !body.Success || body.Signal.Status != "ACTIVE" {
		t.Fatalf("publish response success=%v status=%s, want true ACTIVE", body.Success, body.Signal.Status)
	}
}

// TestPolledOpenSignalCarriesStopLoss verifies that a polled OPEN signal
// carries a non-zero stop_loss matching the published value (VAL-API-101).
func TestPolledOpenSignalCarriesStopLoss(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 0, 0)
	defer cleanup()

	stopLoss := 3018.5
	resp := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 3020.5,
		"stop_loss":   stopLoss,
		"take_profit": 3025.5,
	})
	if resp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("publish status = %d, want 201; body=%s", resp.StatusCode, body)
	}
	var pubBody struct {
		Signal struct {
			ID string `json:"id"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &pubBody)

	// Poll the signal.
	pollReq, _ := http.NewRequest(http.MethodGet,
		server.URL+"/api/v1/signals/poll?consumer_id=harness-1&symbol=XAUUSD&timeframe=M1&strategy_id=sr-breakout-v1&max_age_seconds=300", nil)
	pollReq.Header.Set("X-API-Key", "consumer-key")
	pollResp, err := http.DefaultClient.Do(pollReq)
	if err != nil {
		t.Fatalf("poll request error = %v", err)
	}
	defer pollResp.Body.Close()

	var pollBody struct {
		Found  bool `json:"found"`
		Signal struct {
			ID       string  `json:"id"`
			Action   string  `json:"action"`
			StopLoss float64 `json:"stop_loss"`
		} `json:"signal"`
	}
	decodeResponseBody(t, pollResp.Body, &pollBody)
	if !pollBody.Found {
		t.Fatal("poll found = false, want true")
	}
	if pollBody.Signal.StopLoss != stopLoss {
		t.Errorf("polled stop_loss = %f, want %f", pollBody.Signal.StopLoss, stopLoss)
	}
	if pollBody.Signal.StopLoss <= 0 {
		t.Errorf("polled stop_loss = %f, want non-zero", pollBody.Signal.StopLoss)
	}
}

// TestHistorySignalsCarryStatusField verifies that history signal objects
// carry a status field for client-side CONSUMED filtering (VAL-API-102).
func TestHistorySignalsCarryStatusField(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 0, 0)
	defer cleanup()

	// Publish a signal.
	resp := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 3020.5,
		"stop_loss":   3018.5,
	})
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("publish status = %d, want 201", resp.StatusCode)
	}
	var pubBody struct {
		Signal struct {
			ID string `json:"id"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &pubBody)

	// Ack it so it becomes CONSUMED.
	doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    pubBody.Signal.ID,
		"consumer_id":  "harness-1",
		"order_ticket": "123",
	})

	// History: every signal must have a status field whose value is one of
	// ACTIVE, CONSUMED, EXPIRED, CANCELLED.
	histResp := doGETRequest(t, server.URL+"/api/v1/signals/history?limit=10", "admin-key")
	var hist struct {
		Signals []map[string]any `json:"signals"`
	}
	decodeResponseBody(t, histResp.Body, &hist)
	if len(hist.Signals) == 0 {
		t.Fatal("history returned no signals")
	}

	validStatuses := map[string]bool{
		"ACTIVE": true, "CONSUMED": true, "EXPIRED": true, "CANCELLED": true,
	}
	for _, signal := range hist.Signals {
		status, ok := signal["status"]
		if !ok {
			t.Errorf("signal %v missing status field", signal["id"])
			continue
		}
		statusStr, ok := status.(string)
		if !ok || !validStatuses[statusStr] {
			t.Errorf("signal %v has invalid status: %v", signal["id"], status)
		}
	}

	// Client-side CONSUMED filtering must work.
	consumerFiltered := 0
	for _, signal := range hist.Signals {
		if s, _ := signal["status"].(string); s == "CONSUMED" {
			consumerFiltered++
		}
	}
	if consumerFiltered == 0 {
		t.Fatal("no CONSUMED signals found for client-side filtering")
	}
}

// --- Poll, Ack, Cancel Lifecycle Tests (VAL-API-019 through VAL-API-037) ---

// newTestServerForLifecycle builds a test server with no risk limits for
// poll/ack/cancel lifecycle tests.
func newTestServerForLifecycle(t *testing.T) (*httptest.Server, *store.FileStore, func()) {
	t.Helper()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         filepath.Join(dir, "signals.jsonl"),
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		AdminAPIKey:      "admin-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	cleanup := func() { server.Close() }
	return server, signalStore, cleanup
}

// publishTestSignal publishes a test OPEN signal and returns the signal ID.
func publishTestSignal(t *testing.T, serverURL string, symbol string, entry, sl float64, source string) string {
	t.Helper()
	if source == "" {
		source = "test-harness"
	}
	resp := doJSONRequest(t, serverURL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"source":      source,
		"symbol":      symbol,
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": entry,
		"stop_loss":   sl,
	})
	if resp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("publishTestSignal status = %d, want 201; body=%s", resp.StatusCode, body)
	}
	var body struct {
		Signal struct {
			ID string `json:"id"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if body.Signal.ID == "" {
		t.Fatal("publishTestSignal returned empty signal ID")
	}
	return body.Signal.ID
}

// pollTestSignal polls for a signal and returns the found+id.
func pollTestSignal(t *testing.T, serverURL, consumerID, symbol, source, direction string, maxAge int) (bool, string) {
	t.Helper()
	query := fmt.Sprintf("/api/v1/signals/poll?consumer_id=%s&symbol=%s&timeframe=M1&max_age_seconds=%d",
		consumerID, symbol, maxAge)
	if source != "" {
		query += "&source=" + source
	}
	if direction != "" {
		query += "&direction=" + direction
	}
	req, _ := http.NewRequest(http.MethodGet, serverURL+query, nil)
	req.Header.Set("X-API-Key", "consumer-key")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("poll request error = %v", err)
	}
	defer resp.Body.Close()
	var body struct {
		Found  bool `json:"found"`
		Signal struct {
			ID string `json:"id"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &body)
	return body.Found, body.Signal.ID
}

// TestPollRequiresConsumerID verifies that poll without consumer_id returns 400 (VAL-API-020).
func TestPollRequiresConsumerID(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	req, _ := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/poll?symbol=XAUUSD&timeframe=M1", nil)
	req.Header.Set("X-API-Key", "consumer-key")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("poll request error = %v", err)
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("poll without consumer_id status = %d, want %d", resp.StatusCode, http.StatusBadRequest)
	}
	var body struct {
		Error string `json:"error"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if !strings.Contains(strings.ToLower(body.Error), "consumer_id") {
		t.Errorf("error should mention consumer_id, got: %s", body.Error)
	}
}

// TestPollInvalidMaxAgeReturns400 verifies that max_age_seconds=0 and max_age_seconds=abc return 400 (VAL-API-022).
func TestPollInvalidMaxAgeReturns400(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	for _, bad := range []string{"0", "abc"} {
		req, _ := http.NewRequest(http.MethodGet,
			server.URL+"/api/v1/signals/poll?consumer_id=harness-1&symbol=XAUUSD&timeframe=M1&max_age_seconds="+bad, nil)
		req.Header.Set("X-API-Key", "consumer-key")
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatalf("poll with max_age_seconds=%s: request error = %v", bad, err)
		}
		defer resp.Body.Close()

		if resp.StatusCode != http.StatusBadRequest {
			var body struct{ Error string }
			decodeResponseBody(t, resp.Body, &body)
			t.Errorf("max_age_seconds=%s status = %d, want 400; error=%s", bad, resp.StatusCode, body.Error)
		}
	}
}

// TestPollAgeClampedTo24h verifies that max_age_seconds=999999 is clamped to 24h (VAL-API-023).
func TestPollAgeClampedTo24h(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	signalID := publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	// With a very large max_age_seconds, the signal should be found.
	found, id := pollTestSignal(t, server.URL, "harness-1", "XAUUSD", "", "", 999999)
	if !found {
		t.Fatal("poll with max_age_seconds=999999 returned found=false, want true")
	}
	if id != signalID {
		t.Fatalf("poll returned signal %s, want %s", id, signalID)
	}

	// With max_age_seconds=86400 (24h), same behavior.
	found2, id2 := pollTestSignal(t, server.URL, "harness-2", "XAUUSD", "", "", 86400)
	if !found2 {
		t.Fatal("poll with max_age_seconds=86400 returned found=false, want true")
	}
	if id2 != signalID {
		t.Fatalf("poll returned signal %s, want %s", id2, signalID)
	}
}

// TestPollAgeMeasuredFromPublishedAt verifies age is measured from published_at, and
// a signal older than max_age_seconds is not offered (VAL-API-023).
func TestPollAgeMeasuredFromPublishedAt(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	_ = publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	// Wait 2 seconds so the signal is definitely older than 1 second.
	time.Sleep(2 * time.Second)

	// With max_age_seconds=1, it should NOT be found.
	found, _ := pollTestSignal(t, server.URL, "harness-1", "XAUUSD", "", "", 1)
	if found {
		t.Fatal("poll with max_age_seconds=1 returned found=true after 2s wait, want false")
	}

	// With max_age_seconds=300, it SHOULD be found.
	found2, _ := pollTestSignal(t, server.URL, "harness-2", "XAUUSD", "", "", 300)
	if !found2 {
		t.Fatal("poll with max_age_seconds=300 returned found=false, want true")
	}
}

// TestPollLongExpiresAtDoesNotExtendOfferability verifies that a long expires_at
// does not extend offerability past the age window (VAL-API-024).
func TestPollLongExpiresAtDoesNotExtendOfferability(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	now := time.Now().UTC()
	pastTime := now.Add(-10 * time.Minute) // 10 minutes ago
	entry := 3020.5
	sl := 3018.5
	expiresAt := now.Add(48 * time.Hour) // far future

	signal, _, err := st.Publish(model.PublishSignalRequest{
		IdempotencyKey: "test-long-ttl",
		StrategyID:     "sr-breakout-v1",
		Source:         "social-svc",
		Symbol:         "XAUUSD",
		Timeframe:      "M1",
		Direction:      model.DirectionLong,
		SignalTime:     pastTime,
		EntryPrice:     &entry,
		StopLoss:       &sl,
		ExpiresAt:      &expiresAt,
	}, pastTime) // published 10 minutes ago
	if err != nil {
		t.Fatalf("Publish error = %v", err)
	}

	// With max_age_seconds=300 and signal published 10 minutes ago, should NOT be found.
	found, _ := pollTestSignal(t, server.URL, "harness-1", "XAUUSD", "", "", 300)
	if found {
		t.Fatal("poll found stale signal with long expires_at, want false")
	}

	// The signal should still show ACTIVE in the store — status and offerability are distinct.
	sig, err := st.Get(signal.ID)
	if err != nil {
		t.Fatalf("Get signal error = %v", err)
	}
	if sig.Status != model.SignalStatusActive {
		t.Errorf("stale signal status = %s, want ACTIVE (long expires_at keeps it ACTIVE)", sig.Status)
	}
	// expires_at is far in future, so it should NOT be EXPIRED.
	if sig.ExpiresAt.Before(now) {
		t.Error("signal expired despite long expires_at")
	}
}

// TestPollExpiredSignalNotFound verifies that an expired signal is not offered (VAL-API-025).
func TestPollExpiredSignalNotFound(t *testing.T) {
	t.Parallel()
	server, st, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	now := time.Now().UTC()
	entry := 3020.5
	sl := 3018.5
	expiresAt := now.Add(2 * time.Second) // expires very soon

	signal, _, err := st.Publish(model.PublishSignalRequest{
		IdempotencyKey: "test-expire-soon",
		StrategyID:     "sr-breakout-v1",
		Source:         "social-svc",
		Symbol:         "XAUUSD",
		Timeframe:      "M1",
		Direction:      model.DirectionLong,
		SignalTime:     now,
		EntryPrice:     &entry,
		StopLoss:       &sl,
		ExpiresAt:      &expiresAt,
	}, now)
	if err != nil {
		t.Fatalf("Publish error = %v", err)
	}

	// Wait for expiry.
	time.Sleep(3 * time.Second)

	// Poll should not find it.
	found, _ := pollTestSignal(t, server.URL, "harness-1", "XAUUSD", "", "", 300)
	if found {
		t.Fatal("poll found expired signal, want false")
	}

	// Direct get should show EXPIRED.
	sig, err := st.Get(signal.ID)
	if err != nil {
		t.Fatalf("Get signal error = %v", err)
	}
	if sig.Status != model.SignalStatusExpired {
		t.Errorf("expired signal status = %s, want %s", sig.Status, model.SignalStatusExpired)
	}
}

// TestPollCancelledSignalNotFound verifies that a cancelled signal is never offered (VAL-API-035).
func TestPollCancelledSignalNotFound(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	signalID := publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	// Cancel it with publisher key.
	cancelResp := doJSONRequest(t, server.URL+"/api/v1/signals/cancel", "publisher-key", map[string]any{
		"signal_id": signalID,
		"reason":    "stale entry price",
	})
	if cancelResp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(cancelResp.Body)
		t.Fatalf("cancel status = %d, want 200; body=%s", cancelResp.StatusCode, body)
	}

	// Poll should not find it.
	found, _ := pollTestSignal(t, server.URL, "harness-1", "XAUUSD", "", "", 300)
	if found {
		t.Fatal("poll found cancelled signal, want false")
	}
}

// TestPollFiltersBySourceAndDirection verifies poll filtering by source and direction (VAL-API-026).
func TestPollFiltersBySourceAndDirection(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	_ = publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	// Poll with source=api-strategy-engine should not find social-svc signal.
	found, _ := pollTestSignal(t, server.URL, "harness-1", "XAUUSD", "api-strategy-engine", "", 300)
	if found {
		t.Fatal("poll with source=api-strategy-engine found social-svc signal")
	}

	// Poll with direction=SHORT should not find LONG signal.
	found, _ = pollTestSignal(t, server.URL, "harness-1", "XAUUSD", "", "SHORT", 300)
	if found {
		t.Fatal("poll with direction=SHORT found LONG signal")
	}

	// Poll with source=social-svc and direction=LONG should find it.
	found, id := pollTestSignal(t, server.URL, "harness-1", "XAUUSD", "social-svc", "LONG", 300)
	if !found {
		t.Fatal("poll with matching source+direction returned found=false")
	}
	if id == "" {
		t.Fatal("poll returned empty signal ID")
	}
}

// TestPollInvalidDirectionReturns400 verifies invalid direction returns 400 (VAL-API-026, negative).
func TestPollInvalidDirectionReturns400(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	req, _ := http.NewRequest(http.MethodGet,
		server.URL+"/api/v1/signals/poll?consumer_id=harness-1&symbol=XAUUSD&timeframe=M1&max_age_seconds=300&direction=SIDEWAYS", nil)
	req.Header.Set("X-API-Key", "consumer-key")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("poll request error = %v", err)
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("poll with invalid direction status = %d, want 400", resp.StatusCode)
	}
}

// TestPollReturnsOneSignalNewestFirst verifies poll returns exactly one signal, newest first (VAL-API-021).
func TestPollReturnsOneSignalNewestFirst(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	_ = publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")
	time.Sleep(100 * time.Millisecond)
	_ = publishTestSignal(t, server.URL, "XAUUSD", 3030.5, 3028.5, "social-svc") // newer

	// Poll should return the newer signal (higher entry price = 3030.5).
	found, id := pollTestSignal(t, server.URL, "harness-1", "XAUUSD", "social-svc", "LONG", 300)
	if !found {
		t.Fatal("poll returned found=false, want true")
	}

	// Verify it's the newer one by checking its entry_price.
	req, _ := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/"+id, nil)
	req.Header.Set("X-API-Key", "consumer-key")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("GET signal request error = %v", err)
	}
	defer resp.Body.Close()
	var body struct {
		Signal struct {
			EntryPrice float64 `json:"entry_price"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if body.Signal.EntryPrice != 3030.5 {
		t.Errorf("poll returned signal entry_price = %f, want 3030.5 (newer signal)", body.Signal.EntryPrice)
	}

	// Second poll by same consumer without ack should return the same signal again.
	found2, id2 := pollTestSignal(t, server.URL, "harness-1", "XAUUSD", "social-svc", "LONG", 300)
	if !found2 {
		t.Fatal("second poll (no ack) returned found=false, want true")
	}
	if id2 != id {
		t.Fatalf("second poll returned different signal: %s vs %s", id2, id)
	}
}

// TestAcknowledgeOpenSignal verifies OPEN ack flips to CONSUMED (VAL-API-028).
func TestAcknowledgeOpenSignal(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	signalID := publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	ackResp := doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    signalID,
		"consumer_id":  "harness-1",
		"order_ticket": "T12345",
	})
	if ackResp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(ackResp.Body)
		t.Fatalf("ack status = %d, want 200; body=%s", ackResp.StatusCode, body)
	}

	var ackBody struct {
		Ack struct {
			SignalID    string `json:"signal_id"`
			ConsumerID  string `json:"consumer_id"`
			OrderTicket string `json:"order_ticket"`
			AckedAt     string `json:"acked_at"`
		} `json:"ack"`
	}
	decodeResponseBody(t, ackResp.Body, &ackBody)
	if ackBody.Ack.SignalID != signalID {
		t.Errorf("ack signal_id = %s, want %s", ackBody.Ack.SignalID, signalID)
	}
	if ackBody.Ack.ConsumerID != "harness-1" {
		t.Errorf("ack consumer_id = %s, want harness-1", ackBody.Ack.ConsumerID)
	}
	if ackBody.Ack.OrderTicket != "T12345" {
		t.Errorf("ack order_ticket = %s, want T12345", ackBody.Ack.OrderTicket)
	}
	if ackBody.Ack.AckedAt == "" {
		t.Error("ack acked_at is empty")
	}

	// Verify signal is CONSUMED.
	req, _ := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/"+signalID, nil)
	req.Header.Set("X-API-Key", "consumer-key")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("GET signal request error = %v", err)
	}
	defer resp.Body.Close()
	var getBody struct {
		Signal struct {
			Status string `json:"status"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &getBody)
	if getBody.Signal.Status != "CONSUMED" {
		t.Errorf("signal status after ack = %s, want CONSUMED", getBody.Signal.Status)
	}
}

// TestAcknowledgeCloseSignal verifies CLOSE ack flips to CONSUMED (VAL-API-029).
func TestAcknowledgeCloseSignal(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	// Publish a CLOSE signal.
	closeResp := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"action":      "CLOSE",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
	})
	if closeResp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(closeResp.Body)
		t.Fatalf("CLOSE publish status = %d, want 201; body=%s", closeResp.StatusCode, body)
	}
	var pubBody struct {
		Signal struct {
			ID     string `json:"id"`
			Action string `json:"action"`
		} `json:"signal"`
	}
	decodeResponseBody(t, closeResp.Body, &pubBody)
	if pubBody.Signal.Action != "CLOSE" {
		t.Fatalf("published signal action = %s, want CLOSE", pubBody.Signal.Action)
	}

	// Ack the CLOSE signal.
	ackResp := doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    pubBody.Signal.ID,
		"consumer_id":  "harness-1",
		"order_ticket": "T99999",
	})
	if ackResp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(ackResp.Body)
		t.Fatalf("CLOSE ack status = %d, want 200; body=%s", ackResp.StatusCode, body)
	}

	// Verify CONSUMED.
	req, _ := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/"+pubBody.Signal.ID, nil)
	req.Header.Set("X-API-Key", "consumer-key")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("GET signal request error = %v", err)
	}
	defer resp.Body.Close()
	var getBody struct {
		Signal struct {
			Status string `json:"status"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &getBody)
	if getBody.Signal.Status != "CONSUMED" {
		t.Errorf("CLOSE signal status after ack = %s, want CONSUMED", getBody.Signal.Status)
	}
}

// TestAckedSignalNotReoffered verifies that an acked signal is not re-offered (VAL-API-030).
func TestAckedSignalNotReoffered(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	signalID := publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	// Ack it.
	doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    signalID,
		"consumer_id":  "harness-1",
		"order_ticket": "T1",
	})

	// Same consumer polling should not get it.
	found, _ := pollTestSignal(t, server.URL, "harness-1", "XAUUSD", "social-svc", "LONG", 300)
	if found {
		t.Fatal("poll by acking consumer found CONSUMED signal, want false")
	}

	// Different consumer should also not get it (CONSUMED means terminal).
	found2, _ := pollTestSignal(t, server.URL, "harness-2", "XAUUSD", "social-svc", "LONG", 300)
	if found2 {
		t.Fatal("poll by different consumer found CONSUMED signal, want false")
	}
}

// TestAckRepeatedIdempotent verifies repeated ack is idempotent (VAL-API-031).
func TestAckRepeatedIdempotent(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	signalID := publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	ackPayload := map[string]any{
		"signal_id":    signalID,
		"consumer_id":  "harness-1",
		"order_ticket": "T1",
	}

	ack1 := doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", ackPayload)
	if ack1.StatusCode != http.StatusOK {
		t.Fatalf("first ack status = %d, want 200", ack1.StatusCode)
	}
	var firstAck struct {
		Ack struct {
			AckedAt string `json:"acked_at"`
		} `json:"ack"`
	}
	decodeResponseBody(t, ack1.Body, &firstAck)

	ack2 := doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", ackPayload)
	if ack2.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(ack2.Body)
		t.Fatalf("second ack status = %d, want 200; body=%s", ack2.StatusCode, body)
	}
	var secondAck struct {
		Ack struct {
			AckedAt string `json:"acked_at"`
		} `json:"ack"`
	}
	decodeResponseBody(t, ack2.Body, &secondAck)
	if firstAck.Ack.AckedAt != secondAck.Ack.AckedAt {
		t.Errorf("acked_at differs on repeat: first=%s second=%s (should be same)", firstAck.Ack.AckedAt, secondAck.Ack.AckedAt)
	}

	// Verify only one entry in acknowledged_by.
	req, _ := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/"+signalID, nil)
	req.Header.Set("X-API-Key", "consumer-key")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("GET signal request error = %v", err)
	}
	defer resp.Body.Close()
	var getBody struct {
		Signal struct {
			AcknowledgedBy []struct {
				ConsumerID string `json:"consumer_id"`
			} `json:"acknowledged_by"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &getBody)
	if len(getBody.Signal.AcknowledgedBy) != 1 {
		t.Errorf("acknowledged_by count = %d, want 1", len(getBody.Signal.AcknowledgedBy))
	}
}

// TestAckValidationAndErrors verifies ack validates inputs (VAL-API-032).
func TestAckValidationAndErrors(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	// Empty signal_id -> 400.
	resp := doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    "",
		"consumer_id":  "harness-1",
		"order_ticket": "T1",
	})
	if resp.StatusCode != http.StatusBadRequest {
		t.Errorf("ack with empty signal_id status = %d, want 400", resp.StatusCode)
	}

	// Empty consumer_id -> 400.
	resp = doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    "nonexistent",
		"consumer_id":  "",
		"order_ticket": "T1",
	})
	if resp.StatusCode != http.StatusBadRequest {
		t.Errorf("ack with empty consumer_id status = %d, want 400", resp.StatusCode)
	}

	// Unknown signal_id -> 404.
	resp = doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    "sig-nonexistent-12345",
		"consumer_id":  "harness-1",
		"order_ticket": "T1",
	})
	if resp.StatusCode != http.StatusNotFound {
		var body struct{ Error string }
		decodeResponseBody(t, resp.Body, &body)
		t.Errorf("ack unknown signal status = %d, want 404; error=%s", resp.StatusCode, body.Error)
	}
}

// TestCancelConsumerKeyReturns403 verifies consumer key cannot cancel (VAL-API-033).
func TestCancelConsumerKeyReturns403(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	signalID := publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	resp := doJSONRequest(t, server.URL+"/api/v1/signals/cancel", "consumer-key", map[string]any{
		"signal_id": signalID,
		"reason":    "stale entry price",
	})
	if resp.StatusCode != http.StatusForbidden {
		body, _ := io.ReadAll(resp.Body)
		t.Errorf("cancel with consumer key status = %d, want 403; body=%s", resp.StatusCode, body)
	}
}

// TestCancelPublisherKeyReturns200 verifies publisher key can cancel (VAL-API-033).
func TestCancelPublisherKeyReturns200(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	signalID := publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	resp := doJSONRequest(t, server.URL+"/api/v1/signals/cancel", "publisher-key", map[string]any{
		"signal_id": signalID,
		"reason":    "stale entry price",
	})
	if resp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(resp.Body)
		t.Errorf("cancel with publisher key status = %d, want 200; body=%s", resp.StatusCode, body)
	}
}

// TestCancelAdminKeyReturns200 verifies admin key can cancel (VAL-API-033).
func TestCancelAdminKeyReturns200(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	signalID := publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	resp := doJSONRequest(t, server.URL+"/api/v1/signals/cancel", "admin-key", map[string]any{
		"signal_id": signalID,
		"reason":    "stale entry price",
	})
	if resp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(resp.Body)
		t.Errorf("cancel with admin key status = %d, want 200; body=%s", resp.StatusCode, body)
	}
}

// TestCancelSetsCANCELLEDWithReason verifies cancel sets status and reason (VAL-API-034).
func TestCancelSetsCANCELLEDWithReason(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	signalID := publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	resp := doJSONRequest(t, server.URL+"/api/v1/signals/cancel", "publisher-key", map[string]any{
		"signal_id": signalID,
		"reason":    "stale entry price",
	})
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("cancel status = %d, want 200", resp.StatusCode)
	}

	var body struct {
		Signal struct {
			Status       string `json:"status"`
			CancelReason string `json:"cancel_reason"`
			CancelledAt  string `json:"cancelled_at"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if body.Signal.Status != "CANCELLED" {
		t.Errorf("cancel status = %s, want CANCELLED", body.Signal.Status)
	}
	if body.Signal.CancelReason != "stale entry price" {
		t.Errorf("cancel_reason = %s, want 'stale entry price'", body.Signal.CancelReason)
	}
	if body.Signal.CancelledAt == "" {
		t.Error("cancelled_at is empty")
	}

	// Verify via GET.
	req, _ := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/"+signalID, nil)
	req.Header.Set("X-API-Key", "consumer-key")
	resp2, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("GET signal request error = %v", err)
	}
	defer resp2.Body.Close()
	var getBody struct {
		Signal struct {
			Status       string `json:"status"`
			CancelReason string `json:"cancel_reason"`
			CancelledAt  string `json:"cancelled_at"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp2.Body, &getBody)
	if getBody.Signal.Status != "CANCELLED" {
		t.Errorf("GET signal status = %s, want CANCELLED", getBody.Signal.Status)
	}
	if getBody.Signal.CancelReason != "stale entry price" {
		t.Errorf("GET cancel_reason = %s, want 'stale entry price'", getBody.Signal.CancelReason)
	}
}

// TestCancelIdempotentAndUnknown404 verifies cancel idempotent, unknown 404, empty 400 (VAL-API-036).
func TestCancelIdempotentAndUnknown404(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	signalID := publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	cancelPayload := map[string]any{
		"signal_id": signalID,
		"reason":    "stale entry price",
	}

	// First cancel.
	resp1 := doJSONRequest(t, server.URL+"/api/v1/signals/cancel", "publisher-key", cancelPayload)
	if resp1.StatusCode != http.StatusOK {
		t.Fatalf("first cancel status = %d, want 200", resp1.StatusCode)
	}
	var body1 struct {
		Signal struct {
			CancelledAt string `json:"cancelled_at"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp1.Body, &body1)

	// Second cancel — idempotent, same cancelled_at.
	resp2 := doJSONRequest(t, server.URL+"/api/v1/signals/cancel", "publisher-key", cancelPayload)
	if resp2.StatusCode != http.StatusOK {
		t.Fatalf("second cancel status = %d, want 200", resp2.StatusCode)
	}
	var body2 struct {
		Signal struct {
			CancelledAt string `json:"cancelled_at"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp2.Body, &body2)
	if body1.Signal.CancelledAt != body2.Signal.CancelledAt {
		t.Errorf("cancelled_at changed on repeat: %s vs %s", body1.Signal.CancelledAt, body2.Signal.CancelledAt)
	}

	// Unknown signal_id -> 404.
	resp3 := doJSONRequest(t, server.URL+"/api/v1/signals/cancel", "publisher-key", map[string]any{
		"signal_id": "sig-nonexistent-99999",
		"reason":    "stale",
	})
	if resp3.StatusCode != http.StatusNotFound {
		t.Errorf("cancel unknown signal status = %d, want 404", resp3.StatusCode)
	}

	// Empty signal_id -> 400.
	resp4 := doJSONRequest(t, server.URL+"/api/v1/signals/cancel", "publisher-key", map[string]any{
		"signal_id": "",
		"reason":    "stale",
	})
	if resp4.StatusCode != http.StatusBadRequest {
		t.Errorf("cancel empty signal_id status = %d, want 400", resp4.StatusCode)
	}
}

// TestCancelDoesNotResurrectConsumed verifies cancel does not downgrade CONSUMED (VAL-API-037).
func TestCancelDoesNotResurrectConsumed(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	signalID := publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	// Ack it first.
	ackResp := doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    signalID,
		"consumer_id":  "harness-1",
		"order_ticket": "T1",
	})
	if ackResp.StatusCode != http.StatusOK {
		t.Fatalf("ack status = %d, want 200", ackResp.StatusCode)
	}

	// Now try to cancel it.
	cancelResp := doJSONRequest(t, server.URL+"/api/v1/signals/cancel", "publisher-key", map[string]any{
		"signal_id": signalID,
		"reason":    "stale entry price",
	})
	if cancelResp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(cancelResp.Body)
		t.Fatalf("cancel after ack status = %d, want 200 (idempotent return); body=%s", cancelResp.StatusCode, body)
	}

	// Verify status is still CONSUMED, not CANCELLED.
	req, _ := http.NewRequest(http.MethodGet, server.URL+"/api/v1/signals/"+signalID, nil)
	req.Header.Set("X-API-Key", "consumer-key")
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatalf("GET signal request error = %v", err)
	}
	defer resp.Body.Close()
	var getBody struct {
		Signal struct {
			Status string `json:"status"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &getBody)
	if getBody.Signal.Status == "CANCELLED" {
		t.Error("CONSUMED signal was downgraded to CANCELLED by cancel — should remain CONSUMED")
	}
	if getBody.Signal.Status == "ACTIVE" {
		t.Error("CONSUMED signal was resurrected to ACTIVE by cancel")
	}
	if getBody.Signal.Status != "CONSUMED" {
		t.Errorf("signal status = %s, want CONSUMED (terminal)", getBody.Signal.Status)
	}
}

// TestPollNonLiveSymbolReturnsFoundFalse verifies that polling a non-live symbol
// returns found:false, not a 4xx (VAL-API-027).
func TestPollNonLiveSymbolReturnsFoundFalse(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         filepath.Join(dir, "signals.jsonl"),
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
		Instruments:      []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	found, _ := pollTestSignal(t, server.URL, "harness-1", "EURUSD", "", "", 300)
	if found {
		t.Fatal("poll for non-live symbol EURUSD returned found=true, want false")
	}
}

// TestPollOffersFreshExternalSignal verifies poll finds a freshly published external signal (VAL-API-019).
func TestPollOffersFreshExternalSignal(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLifecycle(t)
	defer cleanup()

	signalID := publishTestSignal(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	found, id := pollTestSignal(t, server.URL, "harness-1", "XAUUSD", "", "", 300)
	if !found {
		t.Fatal("poll did not find freshly published signal")
	}
	if id != signalID {
		t.Fatalf("poll returned signal %s, want %s", id, signalID)
	}
}

// TestHistoryAcceptsConsumedStatus verifies that ?status=CONSUMED no longer
// returns 400 (H6e fix).
func TestHistoryAcceptsConsumedStatus(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 0, 0)
	defer cleanup()

	// Publish and ack to create a CONSUMED signal.
	resp := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 3020.5,
		"stop_loss":   3018.5,
	})
	var pubBody struct {
		Signal struct {
			ID string `json:"id"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &pubBody)
	doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    pubBody.Signal.ID,
		"consumer_id":  "harness-1",
		"order_ticket": "123",
	})

	// ?status=CONSUMED must now return 200 (not 400).
	histResp := doGETRequest(t, server.URL+"/api/v1/signals/history?status=CONSUMED&limit=10", "admin-key")
	if histResp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(histResp.Body)
		t.Fatalf("history ?status=CONSUMED status = %d, want 200; body=%s", histResp.StatusCode, body)
	}

	var hist struct {
		Signals []struct {
			ID     string `json:"id"`
			Status string `json:"status"`
		} `json:"signals"`
	}
	decodeResponseBody(t, histResp.Body, &hist)
	for _, signal := range hist.Signals {
		if signal.Status != "CONSUMED" {
			t.Errorf("?status=CONSUMED returned signal with status=%s", signal.Status)
		}
	}
}

// --- Handler-level log validation tests (D13, H6f, VAL-API-048/049/050/051/052) ---

func TestIngestLogsRejectsInvalidLevelAtHandler(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	now := time.Now().UTC().Format(time.RFC3339)

	// level:BOGUS -> 400 at the handler layer.
	resp := doJSONRequest(t, server.URL+"/api/v1/logs", "publisher-key", map[string]any{
		"source": "test-harness",
		"entries": []map[string]any{{
			"level":     "BOGUS",
			"message":   "should be rejected",
			"logged_at": now,
		}},
	})
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400 for BOGUS level", resp.StatusCode)
	}

	// Verify the rejected entry is not retrievable.
	queryResp := doGETRequest(t, server.URL+"/api/v1/logs?limit=50", "publisher-key")
	var logs struct {
		Logs []struct {
			Message string `json:"message"`
		} `json:"logs"`
	}
	decodeResponseBody(t, queryResp.Body, &logs)
	for _, entry := range logs.Logs {
		if entry.Message == "should be rejected" {
			t.Fatal("found rejected entry in log store via handler")
		}
	}
}

func TestIngestLogsAllFourLevelsRoundTrip(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	now := time.Now().UTC().Format(time.RFC3339)

	// Post one entry each at INFO, WARN, ERROR, DEBUG.
	resp := doJSONRequest(t, server.URL+"/api/v1/logs", "publisher-key", map[string]any{
		"source": "test-harness",
		"entries": []map[string]any{
			{"level": "INFO", "message": "info-msg", "logged_at": now},
			{"level": "WARN", "message": "warn-msg", "logged_at": now},
			{"level": "ERROR", "message": "error-msg", "logged_at": now},
			{"level": "DEBUG", "message": "debug-msg", "logged_at": now},
		},
	})
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("status = %d, want 201", resp.StatusCode)
	}
	var ingestBody struct {
		Inserted int `json:"inserted"`
	}
	decodeResponseBody(t, resp.Body, &ingestBody)
	if ingestBody.Inserted != 4 {
		t.Fatalf("inserted = %d, want 4", ingestBody.Inserted)
	}

	// Verify filtering by each level. Use publisher-key for GET /api/v1/logs.
	for _, tc := range []struct {
		level, msg string
	}{
		{"WARN", "warn-msg"},
		{"ERROR", "error-msg"},
		{"INFO", "info-msg"},
		{"DEBUG", "debug-msg"},
	} {
		queryResp := doGETRequest(t, server.URL+"/api/v1/logs?level="+tc.level+"&limit=50", "publisher-key")
		var q struct {
			Logs []struct{ Level, Message string } `json:"logs"`
		}
		decodeResponseBody(t, queryResp.Body, &q)
		found := false
		for _, e := range q.Logs {
			if e.Level != tc.level {
				t.Errorf("?level=%s returned entry with level=%q", tc.level, e.Level)
			}
			if e.Message == tc.msg {
				found = true
			}
		}
		if !found {
			t.Errorf("?level=%s did not return the %s entry", tc.level, tc.level)
		}
	}
}

func TestIngestLogsLowercaseLevelStoredCanonically(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	now := time.Now().UTC().Format(time.RFC3339)

	resp := doJSONRequest(t, server.URL+"/api/v1/logs", "publisher-key", map[string]any{
		"source": "test-harness",
		"entries": []map[string]any{{
			"level":     "warn",
			"message":   "lowercase-warn",
			"logged_at": now,
		}},
	})
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("status = %d, want 201", resp.StatusCode)
	}

	// Retrievable by ?level=WARN, stored as WARN.
	queryResp := doGETRequest(t, server.URL+"/api/v1/logs?level=WARN&limit=50", "publisher-key")
	var q struct {
		Logs []struct{ Level, Message string } `json:"logs"`
	}
	decodeResponseBody(t, queryResp.Body, &q)
	found := false
	for _, e := range q.Logs {
		if e.Message == "lowercase-warn" {
			found = true
			if e.Level != "WARN" {
				t.Errorf("lowercase level stored as %q, want WARN", e.Level)
			}
		}
	}
	if !found {
		t.Fatal("lowercase-warn entry not found via ?level=WARN")
	}
}

func TestIngestLogsBatchRejectsAllOnOneInvalidLevel(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	now := time.Now().UTC().Format(time.RFC3339)

	// Batch with one bad level: all-or-nothing rejection (VAL-API-052).
	resp := doJSONRequest(t, server.URL+"/api/v1/logs", "publisher-key", map[string]any{
		"source": "test-harness",
		"entries": []map[string]any{
			{"level": "INFO", "message": "good-entry-in-batch", "logged_at": now},
			{"level": "BOGUS", "message": "bad-entry-in-batch", "logged_at": now},
		},
	})
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400 for batch with one invalid level", resp.StatusCode)
	}

	// The good entry from the rejected batch must not be stored.
	queryResp := doGETRequest(t, server.URL+"/api/v1/logs?limit=50", "publisher-key")
	var q struct {
		Logs []struct{ Message string } `json:"logs"`
	}
	decodeResponseBody(t, queryResp.Body, &q)
	for _, e := range q.Logs {
		if e.Message == "good-entry-in-batch" {
			t.Fatal("good entry from rejected batch found in log store")
		}
	}
}

func TestIngestLogsOmittedLevelDefaultsToInfo(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	now := time.Now().UTC().Format(time.RFC3339)

	resp := doJSONRequest(t, server.URL+"/api/v1/logs", "publisher-key", map[string]any{
		"source": "test-harness",
		"entries": []map[string]any{{
			"message":   "omitted-level",
			"logged_at": now,
		}},
	})
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("status = %d, want 201 for omitted level", resp.StatusCode)
	}

	queryResp := doGETRequest(t, server.URL+"/api/v1/logs?level=INFO&limit=50", "publisher-key")
	var q struct {
		Logs []struct{ Level, Message string } `json:"logs"`
	}
	decodeResponseBody(t, queryResp.Body, &q)
	found := false
	for _, e := range q.Logs {
		if e.Message == "omitted-level" {
			found = true
			if e.Level != "INFO" {
				t.Errorf("omitted level stored as %q, want INFO", e.Level)
			}
		}
	}
	if !found {
		t.Fatal("omitted-level entry not found via ?level=INFO")
	}
}

func TestIngestLogsEnvelopeValidation(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	now := time.Now().UTC().Format(time.RFC3339)

	tests := []struct {
		name    string
		payload map[string]any
	}{
		{"missing source", map[string]any{
			"entries": []map[string]any{{"level": "INFO", "message": "x", "logged_at": now}},
		}},
		{"empty entries", map[string]any{
			"source":  "test-harness",
			"entries": []map[string]any{},
		}},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			resp := doJSONRequest(t, server.URL+"/api/v1/logs", "publisher-key", tt.payload)
			if resp.StatusCode != http.StatusBadRequest {
				t.Errorf("status = %d, want 400", resp.StatusCode)
			}
		})
	}
}

func TestIngestLogsConsumerKeyCanWrite(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	now := time.Now().UTC().Format(time.RFC3339)

	resp := doJSONRequest(t, server.URL+"/api/v1/logs", "consumer-key", map[string]any{
		"source": "test-harness",
		"entries": []map[string]any{{
			"level":     "INFO",
			"message":   "consumer-wrote-log",
			"logged_at": now,
		}},
	})
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("status = %d, want 201; consumer key must be able to write logs", resp.StatusCode)
	}
}

func TestQueryLogsFilterComposition(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	now := time.Now().UTC().Format(time.RFC3339)

	// Post entries from two different sources.
	doJSONRequest(t, server.URL+"/api/v1/logs", "publisher-key", map[string]any{
		"source": "source-a",
		"entries": []map[string]any{
			{"level": "ERROR", "message": "a-error", "logged_at": now},
		},
	})
	doJSONRequest(t, server.URL+"/api/v1/logs", "publisher-key", map[string]any{
		"source": "source-b",
		"entries": []map[string]any{
			{"level": "ERROR", "message": "b-error", "logged_at": now},
			{"level": "INFO", "message": "b-info", "logged_at": now},
		},
	})

	// ?source=source-a&level=ERROR returns only source-a ERROR entries.
	queryResp := doGETRequest(t, server.URL+"/api/v1/logs?source=source-a&level=ERROR&limit=50", "publisher-key")
	var q struct {
		Logs []struct{ Source, Level, Message string } `json:"logs"`
	}
	decodeResponseBody(t, queryResp.Body, &q)
	for _, e := range q.Logs {
		if e.Source != "source-a" {
			t.Errorf("?source=source-a returned entry with source=%q", e.Source)
		}
		if e.Level != "ERROR" {
			t.Errorf("?level=ERROR returned entry with level=%q", e.Level)
		}
	}

	// ?since=<not-a-timestamp> returns 400.
	badResp := doGETRequest(t, server.URL+"/api/v1/logs?since=not-a-timestamp", "publisher-key")
	if badResp.StatusCode != http.StatusBadRequest {
		t.Errorf("?since=not-a-timestamp status = %d, want 400", badResp.StatusCode)
	}
	badLimit := doGETRequest(t, server.URL+"/api/v1/logs?limit=0", "publisher-key")
	if badLimit.StatusCode != http.StatusBadRequest {
		t.Errorf("?limit=0 status = %d, want 400", badLimit.StatusCode)
	}
}

// --- Scope validation tests (D14, VAL-API-056/057/058/059) ---

func TestInstrumentsInvalidScopeReturns400(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	// Use publisher-key (GET /api/v1/instruments accepts all three roles).
	resp := doGETRequest(t, server.URL+"/api/v1/instruments?scope=banana", "publisher-key")
	if resp.StatusCode != http.StatusBadRequest {
		t.Fatalf("status = %d, want 400 for invalid scope", resp.StatusCode)
	}
}

func TestInstrumentsAdminScopeCollectorReturnsCollectorSymbols(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		AdminAPIKey:          "admin-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD", "WTI"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	// Admin with ?scope=collector gets collector list.
	resp := doGETRequest(t, server.URL+"/api/v1/instruments?scope=collector", "admin-key")
	if resp.StatusCode != http.StatusOK {
		t.Fatalf("status = %d, want 200", resp.StatusCode)
	}
	var collectorBody struct {
		Scope   string   `json:"scope"`
		Symbols []string `json:"symbols"`
	}
	decodeResponseBody(t, resp.Body, &collectorBody)
	if collectorBody.Scope != "collector" {
		t.Errorf("scope = %q, want %q", collectorBody.Scope, "collector")
	}
	if len(collectorBody.Symbols) != 2 {
		t.Errorf("symbols len = %d, want 2", len(collectorBody.Symbols))
	}

	// Admin with ?scope=live gets live list.
	respLive := doGETRequest(t, server.URL+"/api/v1/instruments?scope=live", "admin-key")
	if respLive.StatusCode != http.StatusOK {
		t.Fatalf("status = %d, want 200", respLive.StatusCode)
	}
	var liveBody struct {
		Scope   string   `json:"scope"`
		Symbols []string `json:"symbols"`
	}
	decodeResponseBody(t, respLive.Body, &liveBody)
	if liveBody.Scope != "live" {
		t.Errorf("scope = %q, want %q", liveBody.Scope, "live")
	}
	if len(liveBody.Symbols) != 1 || liveBody.Symbols[0] != "XAUUSD" {
		t.Errorf("symbols = %#v, want [\"XAUUSD\"]", liveBody.Symbols)
	}

	// Admin with no ?scope defaults to "live".
	respDefault := doGETRequest(t, server.URL+"/api/v1/instruments", "admin-key")
	if respDefault.StatusCode != http.StatusOK {
		t.Fatalf("status = %d, want 200", respDefault.StatusCode)
	}
	var defaultBody struct {
		Scope   string   `json:"scope"`
		Symbols []string `json:"symbols"`
	}
	decodeResponseBody(t, respDefault.Body, &defaultBody)
	if defaultBody.Scope != "live" {
		t.Errorf("default scope = %q, want %q", defaultBody.Scope, "live")
	}
}

// --- Bar Ingest Contract Tests (VAL-API-066 through VAL-API-073) ---

// TestBarIngestResponseStructure validates the full response shape of a
// successful bar ingest: 201, trace_id, counts, and signals block (VAL-API-066).
func TestBarIngestResponseStructure(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	now := time.Now().UTC().Truncate(time.Minute)
	bars := make([]map[string]any, 0, 3)
	for i := 0; i < 3; i++ {
		bars = append(bars, map[string]any{
			"open_time": now.Add(-time.Duration(3-i) * time.Minute).Format(time.RFC3339),
			"open":      100.0,
			"high":      100.5,
			"low":       99.5,
			"close":     100.0,
			"volume":    100,
		})
	}

	resp := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-xauusd",
		"collector_id": "collector-01",
		"symbol":       "XAUUSD",
		"timeframe":    "M1",
		"point_size":   0.1,
		"digits":       1,
		"bars":         bars,
	})
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("ingest status = %d, want %d", resp.StatusCode, http.StatusCreated)
	}

	var body struct {
		Success  bool   `json:"success"`
		TraceID  string `json:"trace_id"`
		Ingested struct {
			Received int `json:"received"`
			Inserted int `json:"inserted"`
			Updated  int `json:"updated"`
		} `json:"ingested"`
		Signals struct {
			LiveStrategyEnabled bool `json:"live_strategy_enabled"`
			GeneratedTotal      int  `json:"generated_total"`
			NewlyPublished      int  `json:"newly_published"`
			DuplicateSkipped    int  `json:"duplicate_skipped"`
			ExpiredSkipped      int  `json:"expired_skipped"`
			TooOldSkipped       int  `json:"too_old_skipped"`
			RiskSkipped         int  `json:"risk_skipped"`
			Items               []map[string]any `json:"items"`
		} `json:"signals"`
	}
	decodeResponseBody(t, resp.Body, &body)

	if !body.Success {
		t.Fatal("ingest success = false, want true")
	}
	if body.TraceID == "" {
		t.Fatal("trace_id is empty")
	}
	if body.Ingested.Received != 3 {
		t.Errorf("ingested.received = %d, want 3", body.Ingested.Received)
	}
	if body.Ingested.Inserted != 3 {
		t.Errorf("ingested.inserted = %d, want 3", body.Ingested.Inserted)
	}
	if !body.Signals.LiveStrategyEnabled {
		t.Error("signals.live_strategy_enabled = false, want true")
	}
	// The signals block must always be present (even if items is empty).
	if body.Signals.Items == nil {
		t.Error("signals.items is nil, want array")
	}
}

// TestBarIngestSignalsItemsNoNestedArrays verifies that no object inside
// signals.items contains a nested array (VAL-API-068). The EA's JSON parser
// uses first-']' truncation, so any nested array (e.g. acknowledged_by)
// would silently discard all remaining items.
func TestBarIngestSignalsItemsNoNestedArrays(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	// Loosen strategy to ensure we get at least one engine signal.
	strategy := apiServer.strategies.BySymbol["XAUUSD"]
	strategy.Config.LookbackBars = 20
	strategy.Config.PriceBuckets = 20
	strategy.Config.MinZoneStrengthToSignal = 5
	strategy.Config.MinConsolidationBars = 1
	strategy.Config.ConfirmationBars = 1
	strategy.Config.RequireConfirmation = true
	strategy.Config.BreakoutMarginBuckets = 0.0
	strategy.Config.FakeoutCooldownBars = 0
	strategy.Config.WaitForRetest = false
	strategy.Config.MinTPDistancePct = 0.0
	strategy.Config.MinRiskRewardMultiplier = 1.0
	strategy.Config.MaxEntryGapMultiplier = 0.0
	strategy.Config.MaxStopLossPoints = 0.0
	strategy.Config.MinBreakoutDistancePct = 0.0
	strategy.Config.TradingSession = ""
	strategy.Config.MinStopLossTicks = 5
	strategy.Config.StrongMin = 20
	strategy.Config.MajorMin = 40
	apiServer.strategies.BySymbol["XAUUSD"] = strategy

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	// Ingest enough bars to trigger signal generation.
	start := time.Now().UTC().Add(-25 * time.Minute).Truncate(time.Minute)
	bars := make([]map[string]any, 0, 25)
	for i := 0; i < 20; i++ {
		bars = append(bars, map[string]any{
			"open_time": start.Add(time.Duration(i) * time.Minute).Format(time.RFC3339),
			"open":      100.0,
			"high":      100.5,
			"low":       99.5,
			"close":     100.0,
			"volume":    100,
		})
	}
	// Add two bars with breakout prices.
	bars = append(bars, map[string]any{
		"open_time": start.Add(20 * time.Minute).Format(time.RFC3339),
		"open":      100.2,
		"high":      101.4,
		"low":       100.1,
		"close":     101.2,
		"volume":    100,
	})
	bars = append(bars, map[string]any{
		"open_time": start.Add(21 * time.Minute).Format(time.RFC3339),
		"open":      101.3,
		"high":      101.8,
		"low":       101.1,
		"close":     101.6,
		"volume":    100,
	})

	resp := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-xauusd",
		"collector_id": "collector-01",
		"symbol":       "XAUUSD",
		"timeframe":    "M1",
		"point_size":   0.1,
		"digits":       1,
		"bars":         bars,
	})
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("ingest status = %d, want %d", resp.StatusCode, http.StatusCreated)
	}

	// Re-read and decode the raw body to inspect for nested arrays.
	rawBody, err := io.ReadAll(resp.Body)
	if err != nil {
		t.Fatalf("read body error = %v", err)
	}

	var body struct {
		Signals struct {
			Items []map[string]json.RawMessage `json:"items"`
		} `json:"signals"`
	}
	if err := json.Unmarshal(rawBody, &body); err != nil {
		t.Fatalf("json decode error = %v", err)
	}

	for i, item := range body.Signals.Items {
		rawBytes, err := json.Marshal(item)
		if err != nil {
			t.Fatalf("marshal item[%d] error = %v", i, err)
		}
		raw := string(rawBytes)
		// Check for any nested array using bracket depth counting.
		// A simple check: ensure no acknowledged_by array is present.
		if strings.Contains(raw, `"acknowledged_by"`) && strings.Contains(raw, `[`) {
			// The acknowledged_by field may be present as `null` or empty array `[]`.
			// An empty array is technically a nested array — verify it's empty.
			if !strings.Contains(raw, `"acknowledged_by":null`) && !strings.Contains(raw, `"acknowledged_by":[]`) {
				t.Errorf("signals.items[%d] contains non-empty acknowledged_by array", i)
			}
			if strings.Contains(raw, `"acknowledged_by":[`) && strings.Contains(raw, `"acknowledged_by":[{`) {
				t.Errorf("signals.items[%d] contains acknowledged_by array with elements — D7 parser constraint violated", i)
			}
		}

		// Additional check: any other nested arrays? Look for arrays that aren't
		// the acknowledged_by empty array or null.
		// We scan for `:[` patterns that indicate array values.
		depth := 0
		inString := false
		escaped := false
		for _, ch := range raw {
			if escaped {
				escaped = false
				continue
			}
			if ch == '\\' {
				escaped = true
				continue
			}
			if ch == '"' {
				inString = !inString
				continue
			}
			if inString {
				continue
			}
			if ch == '[' {
				depth++
			}
			if ch == ']' {
				depth--
			}
		}
		// The item itself is a JSON object, so the outer `{` `}` are at depth 0.
		// If depth != 0, there's a bracket mismatch, but we're looking for arrays.
		// Count occurrences of `":[` which indicate array-valued fields.
		// For engine-generated signals, the only array should be acknowledged_by (which may be null/empty).
		countArrayFields := 0
		for j := 0; j < len(raw)-2; j++ {
			if raw[j:j+3] == `":[` {
				countArrayFields++
			}
		}
		if countArrayFields > 1 {
			t.Errorf("signals.items[%d] contains %d array-valued fields (max 1 expected for acknowledged_by)", i, countArrayFields)
		}
	}
}

// TestBarIngestRejectsMalformedBars validates comprehensive bar-level
// rejection cases (VAL-API-069): empty bars, point_size <= 0, low > high,
// open/close outside [low,high], Infinity, missing required fields.
func TestBarIngestRejectsMalformedBars(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	now := time.Now().UTC().Truncate(time.Minute)

	tests := []struct {
		name    string
		payload map[string]any
	}{
		{
			name: "empty bars array",
			payload: map[string]any{
				"strategy_id": "sr-breakout-v1",
				"symbol":      "XAUUSD",
				"timeframe":   "M1",
				"point_size":  0.1,
				"bars":        []map[string]any{},
			},
		},
		{
			name: "point_size zero",
			payload: map[string]any{
				"strategy_id": "sr-breakout-v1",
				"symbol":      "XAUUSD",
				"timeframe":   "M1",
				"point_size":  0.0,
				"bars": []map[string]any{{
					"open_time": now.Format(time.RFC3339),
					"open":      100.0,
					"high":      101.0,
					"low":       99.0,
					"close":     100.0,
				}},
			},
		},
		{
			name: "point_size negative",
			payload: map[string]any{
				"strategy_id": "sr-breakout-v1",
				"symbol":      "XAUUSD",
				"timeframe":   "M1",
				"point_size":  -0.1,
				"bars": []map[string]any{{
					"open_time": now.Format(time.RFC3339),
					"open":      100.0,
					"high":      101.0,
					"low":       99.0,
					"close":     100.0,
				}},
			},
		},
		{
			name: "low greater than high",
			payload: map[string]any{
				"strategy_id": "sr-breakout-v1",
				"symbol":      "XAUUSD",
				"timeframe":   "M1",
				"point_size":  0.1,
				"bars": []map[string]any{{
					"open_time": now.Format(time.RFC3339),
					"open":      100.0,
					"high":      99.0,
					"low":       101.0,
					"close":     100.0,
				}},
			},
		},
		{
			name: "open outside low-high",
			payload: map[string]any{
				"strategy_id": "sr-breakout-v1",
				"symbol":      "XAUUSD",
				"timeframe":   "M1",
				"point_size":  0.1,
				"bars": []map[string]any{{
					"open_time": now.Format(time.RFC3339),
					"open":      98.0,
					"high":      101.0,
					"low":       99.0,
					"close":     100.0,
				}},
			},
		},
		{
			name: "close outside low-high",
			payload: map[string]any{
				"strategy_id": "sr-breakout-v1",
				"symbol":      "XAUUSD",
				"timeframe":   "M1",
				"point_size":  0.1,
				"bars": []map[string]any{{
					"open_time": now.Format(time.RFC3339),
					"open":      100.0,
					"high":      101.0,
					"low":       99.0,
					"close":     102.0,
				}},
			},
		},
		{
			name: "Infinity price",
			payload: map[string]any{
				"strategy_id": "sr-breakout-v1",
				"symbol":      "XAUUSD",
				"timeframe":   "M1",
				"point_size":  0.1,
				"bars": []map[string]any{{
					"open_time": now.Format(time.RFC3339),
					"open":      "Infinity",
					"high":      101.0,
					"low":       99.0,
					"close":     100.0,
				}},
			},
		},
		{
			name: "negative price",
			payload: map[string]any{
				"strategy_id": "sr-breakout-v1",
				"symbol":      "XAUUSD",
				"timeframe":   "M1",
				"point_size":  0.1,
				"bars": []map[string]any{{
					"open_time": now.Format(time.RFC3339),
					"open":      -100.0,
					"high":      101.0,
					"low":       99.0,
					"close":     100.0,
				}},
			},
		},
		{
			name: "missing open_time",
			payload: map[string]any{
				"strategy_id": "sr-breakout-v1",
				"symbol":      "XAUUSD",
				"timeframe":   "M1",
				"point_size":  0.1,
				"bars": []map[string]any{{
					"open":  100.0,
					"high":  101.0,
					"low":   99.0,
					"close": 100.0,
				}},
			},
		},
		{
			name: "zero price",
			payload: map[string]any{
				"strategy_id": "sr-breakout-v1",
				"symbol":      "XAUUSD",
				"timeframe":   "M1",
				"point_size":  0.1,
				"bars": []map[string]any{{
					"open_time": now.Format(time.RFC3339),
					"open":      0.0,
					"high":      101.0,
					"low":       99.0,
					"close":     100.0,
				}},
			},
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			resp := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", tt.payload)
			defer resp.Body.Close()

			if resp.StatusCode != http.StatusBadRequest {
				var body map[string]any
				decodeResponseBody(t, resp.Body, &body)
				t.Errorf("ingest status = %d, want 400; body=%v", resp.StatusCode, body)
			}
		})
	}
}

// TestBarIngestRejectsMissingRequiredFields validates that bar ingest
// returns 400 when symbol, timeframe, or strategy_id are missing.
func TestBarIngestRejectsMissingRequiredFields(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	now := time.Now().UTC().Truncate(time.Minute)

	baseBars := []map[string]any{{
		"open_time": now.Format(time.RFC3339),
		"open":      100.0,
		"high":      101.0,
		"low":       99.0,
		"close":     100.0,
	}}

	tests := []struct {
		name    string
		payload map[string]any
	}{
		{
			"missing symbol",
			map[string]any{
				"strategy_id": "sr-breakout-v1",
				"timeframe":   "M1",
				"point_size":  0.1,
				"bars":        baseBars,
			},
		},
		{
			"missing timeframe",
			map[string]any{
				"strategy_id": "sr-breakout-v1",
				"symbol":      "XAUUSD",
				"point_size":  0.1,
				"bars":        baseBars,
			},
		},
		{
			"missing strategy_id",
			map[string]any{
				"symbol":     "XAUUSD",
				"timeframe":  "M1",
				"point_size": 0.1,
				"bars":       baseBars,
			},
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			resp := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", tt.payload)
			defer resp.Body.Close()

			if resp.StatusCode != http.StatusBadRequest {
				body, _ := io.ReadAll(resp.Body)
				t.Errorf("%s: ingest status = %d, want 400; body=%s", tt.name, resp.StatusCode, body)
			}
		})
	}
}

// TestBarIngestIdempotentReingest verifies that re-ingesting an identical bar
// batch is idempotent: second response reports inserted=0 and bars_total
// does not increase (VAL-API-071).
func TestBarIngestIdempotentReingest(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	now := time.Now().UTC().Truncate(time.Minute)
	bars := []map[string]any{{
		"open_time": now.Format(time.RFC3339),
		"open":      100.0,
		"high":      101.0,
		"low":       99.0,
		"close":     100.0,
		"volume":    100,
	}}

	payload := map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-xauusd",
		"collector_id": "collector-01",
		"symbol":       "XAUUSD",
		"timeframe":    "M1",
		"point_size":   0.1,
		"digits":       1,
		"bars":         bars,
	}

	// First ingest: should insert.
	resp1 := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", payload)
	if resp1.StatusCode != http.StatusCreated {
		t.Fatalf("first ingest status = %d, want %d", resp1.StatusCode, http.StatusCreated)
	}
	var body1 struct {
		Ingested struct {
			Inserted int `json:"inserted"`
		} `json:"ingested"`
	}
	decodeResponseBody(t, resp1.Body, &body1)
	resp1.Body.Close()

	if body1.Ingested.Inserted == 0 {
		t.Fatal("first ingest inserted = 0, want > 0")
	}

	// Record bars_total from healthz after first ingest.
	healthBefore, _ := http.Get(server.URL + "/healthz")
	var hb1 struct {
		Store struct {
			BarsTotal int `json:"bars_total"`
		} `json:"store"`
	}
	decodeResponseBody(t, healthBefore.Body, &hb1)
	healthBefore.Body.Close()

	// Second ingest: identical payload — should be idempotent.
	resp2 := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", payload)
	if resp2.StatusCode != http.StatusCreated {
		t.Fatalf("second ingest status = %d, want %d", resp2.StatusCode, http.StatusCreated)
	}
	var body2 struct {
		Ingested struct {
			Inserted int `json:"inserted"`
		} `json:"ingested"`
	}
	decodeResponseBody(t, resp2.Body, &body2)
	resp2.Body.Close()

	if body2.Ingested.Inserted != 0 {
		t.Errorf("re-ingest inserted = %d, want 0 (idempotent)", body2.Ingested.Inserted)
	}

	// bars_total should not increase.
	healthAfter, _ := http.Get(server.URL + "/healthz")
	var hb2 struct {
		Store struct {
			BarsTotal int `json:"bars_total"`
		} `json:"store"`
	}
	decodeResponseBody(t, healthAfter.Body, &hb2)
	healthAfter.Body.Close()

	if hb2.Store.BarsTotal != hb1.Store.BarsTotal {
		t.Errorf("bars_total changed: %d -> %d (should be same)", hb1.Store.BarsTotal, hb2.Store.BarsTotal)
	}
}

// TestBarIngestRealReplacesSynthetic verifies that a bar with real volume
// replaces a synthetic (volume=0) bar, but a synthetic bar never overwrites
// a real bar (VAL-API-072).
func TestBarIngestRealReplacesSynthetic(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	signalStore, err := store.NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             dataFile,
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	now := time.Now().UTC().Truncate(time.Minute)
	openTime := now.Format(time.RFC3339)

	// Step 1: Post a synthetic bar (volume=0, flat prices).
	syntheticBar := map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-xauusd",
		"collector_id": "collector-01",
		"symbol":       "XAUUSD",
		"timeframe":    "M1",
		"point_size":   0.1,
		"digits":       1,
		"bars": []map[string]any{{
			"open_time": openTime,
			"open":      100.0,
			"high":      100.0,
			"low":       100.0,
			"close":     100.0,
			"volume":    0,
		}},
	}
	respSync := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", syntheticBar)
	if respSync.StatusCode != http.StatusCreated {
		t.Fatalf("synthetic bar ingest status = %d, want %d", respSync.StatusCode, http.StatusCreated)
	}
	respSync.Body.Close()

	// Verify synth bar is stored.
	histResp := doGETRequest(t, server.URL+"/api/v1/bars/history?symbol=XAUUSD&timeframe=M1&limit=5", "publisher-key")
	var hist1 struct {
		Bars []struct {
			Close  float64 `json:"close"`
			Volume int64   `json:"volume"`
		} `json:"bars"`
	}
	decodeResponseBody(t, histResp.Body, &hist1)
	if len(hist1.Bars) == 0 || hist1.Bars[len(hist1.Bars)-1].Volume != 0 {
		t.Fatal("synthetic bar not stored or has non-zero volume")
	}

	// Step 2: Post a real bar (volume>0, different prices) for same open_time.
	realBar := map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-xauusd",
		"collector_id": "collector-01",
		"symbol":       "XAUUSD",
		"timeframe":    "M1",
		"point_size":   0.1,
		"digits":       1,
		"bars": []map[string]any{{
			"open_time": openTime,
			"open":      101.0,
			"high":      102.0,
			"low":       100.5,
			"close":     101.5,
			"volume":    100,
		}},
	}
	respReal := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", realBar)
	if respReal.StatusCode != http.StatusCreated {
		t.Fatalf("real bar ingest status = %d, want %d", respReal.StatusCode, http.StatusCreated)
	}
	respReal.Body.Close()

	// Verify real bar replaced synthetic.
	histResp2 := doGETRequest(t, server.URL+"/api/v1/bars/history?symbol=XAUUSD&timeframe=M1&limit=5", "publisher-key")
	var hist2 struct {
		Bars []struct {
			Close  float64 `json:"close"`
			Volume int64   `json:"volume"`
		} `json:"bars"`
	}
	decodeResponseBody(t, histResp2.Body, &hist2)
	lastBar := hist2.Bars[len(hist2.Bars)-1]
	if lastBar.Volume != 100 {
		t.Fatalf("real bar did not replace synthetic: volume = %d, want 100", lastBar.Volume)
	}
	if lastBar.Close != 101.5 {
		t.Fatalf("real bar did not replace synthetic: close = %f, want 101.5", lastBar.Close)
	}

	// Step 3: Re-post the synthetic bar — must NOT overwrite the real bar.
	respSync2 := doJSONRequest(t, server.URL+"/api/v1/bars/ingest", "publisher-key", syntheticBar)
	if respSync2.StatusCode != http.StatusCreated {
		t.Fatalf("re-post synthetic bar status = %d, want %d", respSync2.StatusCode, http.StatusCreated)
	}
	respSync2.Body.Close()

	// Verify the real bar is still present.
	histResp3 := doGETRequest(t, server.URL+"/api/v1/bars/history?symbol=XAUUSD&timeframe=M1&limit=5", "publisher-key")
	var hist3 struct {
		Bars []struct {
			Close  float64 `json:"close"`
			Volume int64   `json:"volume"`
		} `json:"bars"`
	}
	decodeResponseBody(t, histResp3.Body, &hist3)
	lastBar = hist3.Bars[len(hist3.Bars)-1]
	if lastBar.Volume != 100 {
		t.Fatalf("synthetic bar overwrote real bar: volume = %d, want 100", lastBar.Volume)
	}
	if lastBar.Close != 101.5 {
		t.Fatalf("synthetic bar overwrote real bar: close = %f, want 101.5", lastBar.Close)
	}
}

// TestBarHistoryValidation verifies that bar history requires symbol and
// timeframe, rejects limit=0 (VAL-API-073).
func TestBarHistoryValidation(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:                 ":0",
		DataFile:             filepath.Join(dir, "signals.jsonl"),
		StrategyDir:          mustStrategyDir(t),
		PublisherAPIKey:      "publisher-key",
		ConsumerAPIKey:       "consumer-key",
		DefaultSignalTTL:     5 * time.Minute,
		MaxSignalAge:         24 * time.Hour,
		MaxHistoryLimit:      100,
		Instruments:          []string{"XAUUSD"},
		CollectorInstruments: []string{"XAUUSD"},
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	server := httptest.NewServer(apiServer.Handler())
	defer server.Close()

	// Missing symbol -> 400.
	resp := doGETRequest(t, server.URL+"/api/v1/bars/history?timeframe=M1&limit=10", "publisher-key")
	if resp.StatusCode != http.StatusBadRequest {
		t.Errorf("missing symbol status = %d, want 400", resp.StatusCode)
	}
	resp.Body.Close()

	// Missing timeframe -> 400.
	resp = doGETRequest(t, server.URL+"/api/v1/bars/history?symbol=XAUUSD&limit=10", "publisher-key")
	if resp.StatusCode != http.StatusBadRequest {
		t.Errorf("missing timeframe status = %d, want 400", resp.StatusCode)
	}
	resp.Body.Close()

	// limit=0 -> 400.
	resp = doGETRequest(t, server.URL+"/api/v1/bars/history?symbol=XAUUSD&timeframe=M1&limit=0", "publisher-key")
	if resp.StatusCode != http.StatusBadRequest {
		t.Errorf("limit=0 status = %d, want 400", resp.StatusCode)
	}
	resp.Body.Close()

	// limit=abc -> 400.
	resp = doGETRequest(t, server.URL+"/api/v1/bars/history?symbol=XAUUSD&timeframe=M1&limit=abc", "publisher-key")
	if resp.StatusCode != http.StatusBadRequest {
		t.Errorf("limit=abc status = %d, want 400", resp.StatusCode)
	}
	resp.Body.Close()

	// Valid request -> 200. Bars may be empty (null or []) if no data ingested.
	resp = doGETRequest(t, server.URL+"/api/v1/bars/history?symbol=XAUUSD&timeframe=M1&limit=10", "publisher-key")
	if resp.StatusCode != http.StatusOK {
		t.Errorf("valid request status = %d, want 200", resp.StatusCode)
	}
	var body struct {
		Success bool `json:"success"`
		Count   int  `json:"count"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if !body.Success {
		t.Error("valid request success = false")
	}
}

// --- Symbol-Spec Contract Tests (VAL-API-074, VAL-API-075) ---

// TestSymbolSpecPublisherReturns403 verifies that the publisher key cannot
// write symbol specs (VAL-API-074).
func TestSymbolSpecPublisherReturns403(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	resp := doJSONRequest(t, server.URL+"/api/v1/symbol-spec", "publisher-key", map[string]any{
		"symbol":     "XAUUSD",
		"tick_size":  0.01,
		"tick_value": 1.0,
		"min_lot":    0.01,
		"max_lot":    10.0,
		"lot_step":   0.01,
	})
	if resp.StatusCode != http.StatusForbidden {
		t.Errorf("publisher key status = %d, want 403", resp.StatusCode)
	}
	resp.Body.Close()
}

// TestSymbolSpecConsumerReturns201 verifies consumer key can write (VAL-API-074).
func TestSymbolSpecConsumerReturns201(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	resp := doJSONRequest(t, server.URL+"/api/v1/symbol-spec", "consumer-key", map[string]any{
		"symbol":     "XAUUSD",
		"tick_size":  0.01,
		"tick_value": 1.0,
		"min_lot":    0.01,
		"max_lot":    10.0,
		"lot_step":   0.01,
	})
	if resp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp.Body)
		t.Errorf("consumer key status = %d, want 201; body=%s", resp.StatusCode, body)
	}
	resp.Body.Close()
}

// TestSymbolSpecRejectsInvalidValues validates that symbol-spec rejects
// various invalid values (VAL-API-075).
func TestSymbolSpecRejectsInvalidValues(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	tests := []struct {
		name    string
		payload map[string]any
	}{
		{
			"tick_value zero",
			map[string]any{
				"symbol": "XAUUSD", "tick_size": 0.01, "tick_value": 0.0,
				"min_lot": 0.01, "max_lot": 10.0, "lot_step": 0.01,
			},
		},
		{
			"min_lot zero",
			map[string]any{
				"symbol": "XAUUSD", "tick_size": 0.01, "tick_value": 1.0,
				"min_lot": 0.0, "max_lot": 10.0, "lot_step": 0.01,
			},
		},
		{
			"max_lot zero",
			map[string]any{
				"symbol": "XAUUSD", "tick_size": 0.01, "tick_value": 1.0,
				"min_lot": 0.01, "max_lot": 0.0, "lot_step": 0.01,
			},
		},
		{
			"lot_step zero",
			map[string]any{
				"symbol": "XAUUSD", "tick_size": 0.01, "tick_value": 1.0,
				"min_lot": 0.01, "max_lot": 10.0, "lot_step": 0.0,
			},
		},
		{
			"max_lot less than min_lot",
			map[string]any{
				"symbol": "XAUUSD", "tick_size": 0.01, "tick_value": 1.0,
				"min_lot": 5.0, "max_lot": 1.0, "lot_step": 0.01,
			},
		},
		{
			"empty symbol",
			map[string]any{
				"symbol": "", "tick_size": 0.01, "tick_value": 1.0,
				"min_lot": 0.01, "max_lot": 10.0, "lot_step": 0.01,
			},
		},
		{
			"negative tick_value",
			map[string]any{
				"symbol": "XAUUSD", "tick_size": 0.01, "tick_value": -1.0,
				"min_lot": 0.01, "max_lot": 10.0, "lot_step": 0.01,
			},
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			resp := doJSONRequest(t, server.URL+"/api/v1/symbol-spec", "consumer-key", tt.payload)
			defer resp.Body.Close()

			if resp.StatusCode != http.StatusBadRequest {
				body, _ := io.ReadAll(resp.Body)
				t.Errorf("%s: status = %d, want 400; body=%s", tt.name, resp.StatusCode, body)
			}
		})
	}
}

// TestSymbolSpecNestedResponse verifies that the symbol-spec response has a
// nested spec object with all required fields (VAL-API-074).
func TestSymbolSpecNestedResponse(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	// Write a spec.
	resp := doJSONRequest(t, server.URL+"/api/v1/symbol-spec", "consumer-key", map[string]any{
		"symbol":     "WTI",
		"tick_size":  0.01,
		"tick_value": 1.0,
		"min_lot":    0.01,
		"max_lot":    10.0,
		"lot_step":   0.01,
	})
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("write spec status = %d, want 201", resp.StatusCode)
	}

	var writeBody struct {
		Success bool   `json:"success"`
		Symbol  string `json:"symbol"`
		Spec    struct {
			TickSize  float64 `json:"tick_size"`
			TickValue float64 `json:"tick_value"`
			MinLot    float64 `json:"min_lot"`
			MaxLot    float64 `json:"max_lot"`
			LotStep   float64 `json:"lot_step"`
			UpdatedAt string  `json:"updated_at"`
		} `json:"spec"`
	}
	decodeResponseBody(t, resp.Body, &writeBody)

	if !writeBody.Success {
		t.Fatal("write success = false")
	}
	if writeBody.Symbol != "WTI" {
		t.Errorf("symbol = %q, want WTI", writeBody.Symbol)
	}
	if writeBody.Spec.TickSize != 0.01 {
		t.Errorf("spec.tick_size = %f, want 0.01", writeBody.Spec.TickSize)
	}
	if writeBody.Spec.TickValue != 1.0 {
		t.Errorf("spec.tick_value = %f, want 1.0", writeBody.Spec.TickValue)
	}
	if writeBody.Spec.MinLot != 0.01 {
		t.Errorf("spec.min_lot = %f, want 0.01", writeBody.Spec.MinLot)
	}
	if writeBody.Spec.MaxLot != 10.0 {
		t.Errorf("spec.max_lot = %f, want 10.0", writeBody.Spec.MaxLot)
	}
	if writeBody.Spec.LotStep != 0.01 {
		t.Errorf("spec.lot_step = %f, want 0.01", writeBody.Spec.LotStep)
	}
	if writeBody.Spec.UpdatedAt == "" {
		t.Error("spec.updated_at is empty")
	}

	// Read single: verify nested spec.
	getResp := doGETRequest(t, server.URL+"/api/v1/symbol-spec?symbol=WTI", "consumer-key")
	if getResp.StatusCode != http.StatusOK {
		t.Fatalf("GET single spec status = %d, want 200", getResp.StatusCode)
	}
	var getBody struct {
		Success bool   `json:"success"`
		Symbol  string `json:"symbol"`
		Spec    struct {
			TickSize  float64 `json:"tick_size"`
			MinLot    float64 `json:"min_lot"`
			UpdatedAt string  `json:"updated_at"`
		} `json:"spec"`
	}
	decodeResponseBody(t, getResp.Body, &getBody)
	if !getBody.Success || getBody.Symbol != "WTI" {
		t.Fatalf("GET single: success=%v symbol=%s", getBody.Success, getBody.Symbol)
	}
	if getBody.Spec.TickSize != 0.01 {
		t.Errorf("GET single spec.tick_size = %f, want 0.01", getBody.Spec.TickSize)
	}
}

// --- Position Sync Contract Tests (VAL-API-078) ---

// TestPositionSyncPublisherReturns403 verifies that the publisher key cannot
// sync positions (VAL-API-078).
func TestPositionSyncPublisherReturns403(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	resp := doJSONRequest(t, server.URL+"/api/v1/positions/sync", "publisher-key", map[string]any{
		"consumer_id": "executor-01",
		"positions":   []map[string]any{},
	})
	if resp.StatusCode != http.StatusForbidden {
		t.Errorf("publisher key sync status = %d, want 403", resp.StatusCode)
	}
	resp.Body.Close()
}

// TestPositionSyncRequiresConsumerId verifies that sync without consumer_id
// returns 400 (VAL-API-078).
func TestPositionSyncRequiresConsumerId(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	resp := doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"positions": []map[string]any{},
	})
	if resp.StatusCode != http.StatusBadRequest {
		t.Errorf("missing consumer_id status = %d, want 400", resp.StatusCode)
	}
	resp.Body.Close()
}

// TestPositionSyncConsumerReturns200 verifies that consumer key can sync (VAL-API-078).
func TestPositionSyncConsumerReturns200(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	resp := doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-01",
		"balance":     6500.0,
		"equity":      6510.0,
		"positions":   []map[string]any{},
	})
	if resp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(resp.Body)
		t.Errorf("consumer key sync status = %d, want 200; body=%s", resp.StatusCode, body)
	}
	resp.Body.Close()
}

// TestPositionSyncLinksToAckingSignal verifies that a synced position's
// signal_id links back to the acking signal (VAL-API-079), via the full
// publish→ack→sync→read flow.
func TestPositionSyncLinksToAckingSignal(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForLotSizing(t, 1.0)
	defer cleanup()

	// Publish a signal.
	pubResp := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"source":      "social-svc",
		"symbol":      "XAUUSD",
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": time.Now().UTC().Format(time.RFC3339),
		"entry_price": 3020.5,
		"stop_loss":   3018.5,
	})
	if pubResp.StatusCode != http.StatusCreated {
		t.Fatalf("publish status = %d, want 201", pubResp.StatusCode)
	}
	var pubBody struct {
		Signal struct {
			ID string `json:"id"`
		} `json:"signal"`
	}
	decodeResponseBody(t, pubResp.Body, &pubBody)
	signalID := pubBody.Signal.ID

	// Ack the signal with an order ticket.
	ackResp := doJSONRequest(t, server.URL+"/api/v1/signals/ack", "consumer-key", map[string]any{
		"signal_id":    signalID,
		"consumer_id":  "executor-01",
		"order_ticket": "T98765",
	})
	if ackResp.StatusCode != http.StatusOK {
		t.Fatalf("ack status = %d, want 200", ackResp.StatusCode)
	}

	// Sync position with the same ticket.
	syncResp := doJSONRequest(t, server.URL+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-01",
		"positions": []map[string]any{{
			"ticket":      "T98765",
			"symbol":      "XAUUSD",
			"direction":   "LONG",
			"open_time":   time.Now().UTC().Format(time.RFC3339),
			"open_price":  3020.6,
			"stop_loss":   3018.5,
			"take_profit": 3025.5,
			"lots":        0.07,
			"profit":      0.0,
			"commission":  0.0,
			"swap":        0.0,
			"status":      "OPEN",
		}},
	})
	if syncResp.StatusCode != http.StatusOK {
		t.Fatalf("sync status = %d, want 200", syncResp.StatusCode)
	}

	// Read positions — the position must link to the signal.
	getResp := doGETRequest(t, server.URL+"/api/v1/positions?consumer_id=executor-01", "publisher-key")
	if getResp.StatusCode != http.StatusOK {
		t.Fatalf("GET positions status = %d, want 200", getResp.StatusCode)
	}
	var posBody struct {
		Positions []struct {
			Ticket   string `json:"ticket"`
			SignalID string `json:"signal_id"`
		} `json:"positions"`
	}
	decodeResponseBody(t, getResp.Body, &posBody)

	found := false
	for _, pos := range posBody.Positions {
		if pos.Ticket == "T98765" {
			found = true
			if pos.SignalID != signalID {
				t.Errorf("position signal_id = %q, want %q", pos.SignalID, signalID)
			}
			if pos.SignalID == "" {
				t.Error("position signal_id is empty — should link to acking signal")
			}
		}
	}
	if !found {
		t.Fatal("synced position T98765 not found in GET /api/v1/positions")
	}
}

// --- Validation order tests (api-publish-validation-order) ---

// TestDuplicateWithinMinSignalIntervalReturns200 verifies that a duplicate
// publish (same fingerprint/idempotency_key) within the min_signal_interval
// returns 200 duplicate:true, not 409 risk-refusal. This preserves publish
// retry idempotency — a network retry must be recognized as a duplicate, not
// mislabeled as risk-refused.
func TestDuplicateWithinMinSignalIntervalReturns200(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 0, 120)
	defer cleanup()

	payload := map[string]any{
		"strategy_id":      "sr-breakout-v1",
		"symbol":           "XAUUSD",
		"timeframe":        "M1",
		"direction":        "LONG",
		"signal_time":      time.Now().UTC().Format(time.RFC3339),
		"entry_price":      3020.5,
		"stop_loss":        3018.5,
		"idempotency_key":  "test-idempotency-key-001",
	}

	// First publish — must succeed with 201.
	resp1 := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", payload)
	if resp1.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp1.Body)
		t.Fatalf("first publish status = %d, want 201; body=%s", resp1.StatusCode, body)
	}

	// Second publish — identical payload within 120s interval.
	// Must return 200 duplicate:true, NOT 409 risk-refusal.
	resp2 := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", payload)
	if resp2.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(resp2.Body)
		t.Fatalf("duplicate publish within interval status = %d, want 200; body=%s", resp2.StatusCode, body)
	}

	var body struct {
		Success   bool `json:"success"`
		Duplicate bool `json:"duplicate"`
	}
	decodeResponseBody(t, resp2.Body, &body)
	if !body.Success {
		t.Fatal("duplicate publish success = false, want true")
	}
	if !body.Duplicate {
		t.Fatal("duplicate publish duplicate = false, want true (retry must be recognized)")
	}

	// History must show exactly one signal.
	histResp := doGETRequest(t, server.URL+"/api/v1/signals/history?status=ACTIVE&symbol=XAUUSD", "admin-key")
	var hist struct {
		Count int `json:"count"`
	}
	decodeResponseBody(t, histResp.Body, &hist)
	if hist.Count != 1 {
		t.Fatalf("history count = %d, want 1 (duplicate must not create a second signal)", hist.Count)
	}
}

// TestInvalidGeometryWithRecentSignalReturns400 verifies that a semantically
// invalid payload (bad geometry: stop_loss >= entry_price for LONG) returns
// 400 even when the symbol already has a recent published signal. Previously
// the risk engine checked first and would return 409 instead of 400.
// Uses distinct idempotency_keys so the second publish has a different
// fingerprint and reaches semantic validation rather than being caught
// as a duplicate.
func TestInvalidGeometryWithRecentSignalReturns400(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 0, 120)
	defer cleanup()

	now := time.Now().UTC()

	// Publish a valid signal first so the symbol has a recent signal.
	resp1 := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id":     "sr-breakout-v1",
		"symbol":          "XAUUSD",
		"timeframe":       "M1",
		"direction":       "LONG",
		"signal_time":     now.Format(time.RFC3339),
		"entry_price":     3020.5,
		"stop_loss":       3018.5,
		"idempotency_key": "geometry-test-key-1",
	})
	if resp1.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp1.Body)
		t.Fatalf("first publish status = %d, want 201; body=%s", resp1.StatusCode, body)
	}

	// Now publish with bad geometry: for LONG, stop_loss must be BELOW entry_price.
	// stop_loss == entry_price is invalid.
	resp2 := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id":     "sr-breakout-v1",
		"symbol":          "XAUUSD",
		"timeframe":       "M1",
		"direction":       "LONG",
		"signal_time":     now.Format(time.RFC3339),
		"entry_price":     3020.5,
		"stop_loss":       3020.5, // invalid: not below entry_price
		"idempotency_key": "geometry-test-key-2",
	})
	if resp2.StatusCode != http.StatusBadRequest {
		body, _ := io.ReadAll(resp2.Body)
		t.Fatalf("invalid geometry publish status = %d, want 400; body=%s", resp2.StatusCode, body)
	}

	var body struct {
		Error string `json:"error"`
	}
	decodeResponseBody(t, resp2.Body, &body)
	if body.Error == "" {
		t.Fatal("invalid geometry publish gave no error message")
	}
}

// TestPastExpiresAtWithRecentSignalReturns400 verifies that a publish with an
// expires_at already in the past returns 400 even when the symbol has a
// recent published signal. Previously the risk engine checked first and would
// return 409 instead of 400.
// Uses distinct idempotency_keys so the second publish has a different
// fingerprint — otherwise the dedup check would return 200 duplicate:true
// before we reach the expiry validation.
func TestPastExpiresAtWithRecentSignalReturns400(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 0, 120)
	defer cleanup()

	now := time.Now().UTC()

	// Publish a valid signal first so the symbol has a recent signal.
	resp1 := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id":     "sr-breakout-v1",
		"symbol":          "XAUUSD",
		"timeframe":       "M1",
		"direction":       "LONG",
		"signal_time":     now.Format(time.RFC3339),
		"entry_price":     3020.5,
		"stop_loss":       3018.5,
		"idempotency_key": "expired-test-key-1",
	})
	if resp1.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp1.Body)
		t.Fatalf("first publish status = %d, want 201; body=%s", resp1.StatusCode, body)
	}

	// Now publish with expires_at already in the past.
	// Different idempotency_key so fingerprint differs — the dedup check
	// passes and we reach the semantic validation that must return 400.
	resp2 := doJSONRequest(t, server.URL+"/api/v1/signals", "publisher-key", map[string]any{
		"strategy_id":     "sr-breakout-v1",
		"symbol":          "XAUUSD",
		"timeframe":       "M1",
		"direction":       "LONG",
		"signal_time":     now.Format(time.RFC3339),
		"entry_price":     3020.5,
		"stop_loss":       3018.5,
		"expires_at":      now.Add(-1 * time.Hour).Format(time.RFC3339),
		"idempotency_key": "expired-test-key-2",
	})
	if resp2.StatusCode != http.StatusBadRequest {
		body, _ := io.ReadAll(resp2.Body)
		t.Fatalf("past expires_at publish status = %d, want 400; body=%s", resp2.StatusCode, body)
	}

	var body struct {
		Error string `json:"error"`
	}
	decodeResponseBody(t, resp2.Body, &body)
	if body.Error == "" {
		t.Fatal("past expires_at publish gave no error message")
	}
}

// --- History Source Filter (VAL-API-105) ---

// TestHistorySourceFilterSingleSource verifies that ?source=social-svc returns
// only social-svc signals — other sources are excluded.
func TestHistorySourceFilterSingleSource(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 0, 0)
	defer cleanup()

	// Publish signals from two different sources.
	publishTestSignalBySource(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")
	publishTestSignalBySource(t, server.URL, "XAUUSD", 3021.0, 3019.0, "api-strategy-engine")

	// Query with source=social-svc should return only social-svc signals.
	resp := doGETRequest(t, server.URL+"/api/v1/signals/history?source=social-svc&limit=20", "admin-key")
	if resp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("history status = %d, want 200; body=%s", resp.StatusCode, body)
	}
	var histBody struct {
		Count   int `json:"count"`
		Signals []struct {
			ID     string `json:"id"`
			Source string `json:"source"`
		} `json:"signals"`
	}
	decodeResponseBody(t, resp.Body, &histBody)
	if histBody.Count != 1 {
		t.Fatalf("count = %d, want 1", histBody.Count)
	}
	for _, s := range histBody.Signals {
		if s.Source != "social-svc" {
			t.Errorf("signal %s has source=%q, want social-svc", s.ID, s.Source)
		}
	}
}

// TestHistorySourceFilterCaseInsensitive verifies that source matching is
// case-insensitive (e.g. SOCIAL-SVC matches social-svc), mirroring PollLatest.
func TestHistorySourceFilterCaseInsensitive(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 0, 0)
	defer cleanup()

	publishTestSignalBySource(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")

	resp := doGETRequest(t, server.URL+"/api/v1/signals/history?source=SOCIAL-SVC&limit=20", "admin-key")
	if resp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("history status = %d, want 200; body=%s", resp.StatusCode, body)
	}
	var histBody struct {
		Count   int `json:"count"`
		Signals []struct {
			Source string `json:"source"`
		} `json:"signals"`
	}
	decodeResponseBody(t, resp.Body, &histBody)
	if histBody.Count != 1 {
		t.Fatalf("count = %d, want 1 (case-insensitive match)", histBody.Count)
	}
}

// TestHistorySourceFilterZeroResults verifies that querying a source with
// zero signals returns count:0 empty list — never the unfiltered set.
func TestHistorySourceFilterZeroResults(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 0, 0)
	defer cleanup()

	// Publish signals from social-svc only, not from nonexistent-src.
	publishTestSignalBySource(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")
	publishTestSignalBySource(t, server.URL, "XAUUSD", 3021.0, 3019.0, "social-svc")

	resp := doGETRequest(t, server.URL+"/api/v1/signals/history?source=nonexistent-src&limit=20", "admin-key")
	if resp.StatusCode != http.StatusOK {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("history status = %d, want 200; body=%s", resp.StatusCode, body)
	}
	var histBody struct {
		Count   int           `json:"count"`
		Signals []interface{} `json:"signals"`
	}
	decodeResponseBody(t, resp.Body, &histBody)
	if histBody.Count != 0 {
		t.Fatalf("count = %d, want 0 (zero-signal source must return empty list)", histBody.Count)
	}
	if len(histBody.Signals) != 0 {
		t.Fatalf("signals length = %d, want 0 (must be empty, not unfiltered set)", len(histBody.Signals))
	}
}

// TestHistorySourceFilterComposability verifies that source filter composes
// correctly with status, symbol, and limit.
func TestHistorySourceFilterComposability(t *testing.T) {
	t.Parallel()
	server, _, cleanup := newTestServerForRisk(t, 0, 0)
	defer cleanup()

	// Publish signals across different sources and symbols.
	publishTestSignalBySource(t, server.URL, "XAUUSD", 3020.5, 3018.5, "social-svc")
	publishTestSignalBySource(t, server.URL, "BTCUSD", 73700.0, 73500.0, "social-svc")
	publishTestSignalBySource(t, server.URL, "XAUUSD", 3022.0, 3020.0, "api-strategy-engine")

	// compose source + symbol
	resp := doGETRequest(t, server.URL+"/api/v1/signals/history?source=social-svc&symbol=XAUUSD&limit=20", "admin-key")
	var histBody struct {
		Count   int `json:"count"`
		Signals []struct {
			Symbol string `json:"symbol"`
			Source string `json:"source"`
		} `json:"signals"`
	}
	decodeResponseBody(t, resp.Body, &histBody)
	if histBody.Count != 1 {
		t.Fatalf("source+symbol count = %d, want 1", histBody.Count)
	}
	for _, s := range histBody.Signals {
		if s.Source != "social-svc" || s.Symbol != "XAUUSD" {
			t.Errorf("composed filter got source=%q symbol=%q, want social-svc/XAUUSD", s.Source, s.Symbol)
		}
	}

	// compose source + limit
	resp = doGETRequest(t, server.URL+"/api/v1/signals/history?source=social-svc&limit=1", "admin-key")
	decodeResponseBody(t, resp.Body, &histBody)
	if histBody.Count != 1 {
		t.Fatalf("source+limit count = %d, want 1", histBody.Count)
	}
}

// publishTestSignalBySource is publishTestSignal with a mandatory source
// parameter for clarity in source-filter tests.
func publishTestSignalBySource(t *testing.T, serverURL string, symbol string, entry, sl float64, source string) string {
	t.Helper()
	return publishTestSignal(t, serverURL, symbol, entry, sl, source)
}

// newTestServerWithSizing builds a lot-sizing test server with per-symbol
// sizing overrides, returning the *Server so unexported helpers
// (cooldownActive) are directly testable. The shared
// newTestServerForLotSizing covers default-config cases; this one covers
// override cases without churning it.
func newTestServerWithSizing(t *testing.T, maxRiskPct float64, mutate func(*config.Config)) (*Server, string, *store.FileStore, func()) {
	t.Helper()

	dir := t.TempDir()
	signalStore, err := store.NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	cfg := config.Config{
		Addr:             ":0",
		DataFile:         filepath.Join(dir, "signals.jsonl"),
		StrategyDir:      mustStrategyDir(t),
		PublisherAPIKey:  "publisher-key",
		ConsumerAPIKey:   "consumer-key",
		AdminAPIKey:      "admin-key",
		DefaultSignalTTL: 5 * time.Minute,
		MaxSignalAge:     24 * time.Hour,
		MaxHistoryLimit:  100,
		EAMaxRiskPct:     maxRiskPct,
	}
	if mutate != nil {
		mutate(&cfg)
	}

	apiServer, err := New(cfg, signalStore, slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatalf("New() error = %v", err)
	}

	srv := httptest.NewServer(apiServer.Handler())
	return apiServer, srv.URL, signalStore, srv.Close
}

func seedSPX500Spec(t *testing.T, st *store.FileStore, now time.Time) {
	t.Helper()
	if _, err := st.UpsertSymbolSpec(model.SymbolSpecRequest{
		Symbol: "SPX500", TickSize: 0.01, TickValue: 0.01,
		MinLot: 0.01, MaxLot: 100.0, LotStep: 0.01, ContractSize: 10.0,
	}, now); err != nil {
		t.Fatalf("UpsertSymbolSpec(SPX500) error = %v", err)
	}
}

func seedTestBalance(t *testing.T, url string, balance float64) {
	t.Helper()
	doJSONRequest(t, url+"/api/v1/positions/sync", "consumer-key", map[string]any{
		"consumer_id": "executor-live-01",
		"balance":     balance,
		"equity":      balance,
		"positions":   []map[string]any{},
	})
}

func publishTestSignalRaw(t *testing.T, url, symbol, direction string, entry, stop float64, signalTime time.Time) (int, map[string]any) {
	t.Helper()
	resp := doJSONRequest(t, url+"/api/v1/signals?consumer_id=executor-live-01", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"symbol":      symbol,
		"timeframe":   "M1",
		"direction":   direction,
		"signal_time": signalTime.Format(time.RFC3339),
		"entry_price": entry,
		"stop_loss":   stop,
	})
	var body map[string]any
	if err := json.NewDecoder(resp.Body).Decode(&body); err != nil {
		t.Fatalf("decode publish body: %v", err)
	}
	return resp.StatusCode, body
}

func suggestedLotsFromBody(t *testing.T, body map[string]any) float64 {
	t.Helper()
	sig, ok := body["signal"].(map[string]any)
	if !ok {
		t.Fatalf("publish body has no signal: %v", body)
	}
	lots, ok := sig["suggested_lots"].(float64)
	if !ok {
		t.Fatalf("signal has no suggested_lots: %v", sig)
	}
	return lots
}

func seedClosedPosition(t *testing.T, st *store.FileStore, sym string, dir model.Direction, pnl float64, closedAgo time.Duration, now time.Time) {
	t.Helper()
	ct := now.Add(-closedAgo)
	if _, _, err := st.UpsertPositions(model.SyncPositionsRequest{
		ConsumerID: "executor-live-01",
		Positions: []model.Position{{
			Ticket:    fmt.Sprintf("t-%s-%s-%.2f-%d", sym, dir, pnl, closedAgo.Nanoseconds()),
			Symbol:    sym,
			Direction: dir,
			OpenTime:  now.Add(-closedAgo - time.Hour),
			CloseTime: &ct,
			Lots:      0.5,
			Profit:    pnl,
			Status:    model.PositionStatusClosed,
		}},
	}, now); err != nil {
		t.Fatalf("UpsertPositions error = %v", err)
	}
}

// TestSymbolRiskMultHalvesSuggestedLots: EA_SYMBOL_RISK_MULT=SPX500:0.5
// halves the risk budget for SPX500 only. Base case (no mult) is pinned by
// TestSuggestedLotsPrefersContractImpliedTickValue at ~0.36 for the same
// 18.02pt stop at balance 6514.04 — here we want ~0.18.
func TestSymbolRiskMultHalvesSuggestedLots(t *testing.T) {
	t.Parallel()
	_, url, st, cleanup := newTestServerWithSizing(t, 1.0, func(c *config.Config) {
		c.SymbolRiskMults = map[string]float64{"SPX500": 0.5}
	})
	defer cleanup()

	now := time.Now().UTC()
	seedSPX500Spec(t, st, now)
	seedTestBalance(t, url, 6514.04)

	status, body := publishTestSignalRaw(t, url, "SPX500", "LONG", 7711.95, 7693.93, now)
	if status != http.StatusCreated {
		t.Fatalf("publish status = %d, want 201; body=%v", status, body)
	}
	if got := suggestedLotsFromBody(t, body); math.Abs(got-0.18) > 0.005 {
		t.Errorf("SPX500 suggested_lots with 0.5 mult = %f, want ~0.18", got)
	}
}

// TestSymbolRiskCapClampsWideStop: EA_SYMBOL_RISK_CAP_USD=SPX500:40 caps a
// wide-stop signal. 25pt stop -> $250/lot risk -> raw 0.26 lots ($65.14
// risk) clamps to 0.16 lots ($40.00 risk).
func TestSymbolRiskCapClampsWideStop(t *testing.T) {
	t.Parallel()
	_, url, st, cleanup := newTestServerWithSizing(t, 1.0, func(c *config.Config) {
		c.SymbolRiskCapUSD = map[string]float64{"SPX500": 40}
	})
	defer cleanup()

	now := time.Now().UTC()
	seedSPX500Spec(t, st, now)
	seedTestBalance(t, url, 6514.04)

	status, body := publishTestSignalRaw(t, url, "SPX500", "LONG", 7700, 7675, now)
	if status != http.StatusCreated {
		t.Fatalf("publish status = %d, want 201; body=%v", status, body)
	}
	if got := suggestedLotsFromBody(t, body); math.Abs(got-0.16) > 0.005 {
		t.Errorf("SPX500 suggested_lots with $40 cap = %f, want ~0.16", got)
	}
}

// TestSymbolRiskMultAndCapCombined: mult halves the budget and the cap
// stays a backstop. 12pt stop at 0.5 mult -> 0.27 lots ($32.57 risk, under
// the $40 cap, so the cap does not bind).
func TestSymbolRiskMultAndCapCombined(t *testing.T) {
	t.Parallel()
	_, url, st, cleanup := newTestServerWithSizing(t, 1.0, func(c *config.Config) {
		c.SymbolRiskMults = map[string]float64{"SPX500": 0.5}
		c.SymbolRiskCapUSD = map[string]float64{"SPX500": 40}
	})
	defer cleanup()

	now := time.Now().UTC()
	seedSPX500Spec(t, st, now)
	seedTestBalance(t, url, 6514.04)

	status, body := publishTestSignalRaw(t, url, "SPX500", "LONG", 7700, 7688, now)
	if status != http.StatusCreated {
		t.Fatalf("publish status = %d, want 201; body=%v", status, body)
	}
	if got := suggestedLotsFromBody(t, body); math.Abs(got-0.27) > 0.005 {
		t.Errorf("SPX500 suggested_lots with 0.5 mult + $40 cap = %f, want ~0.27", got)
	}
}

// TestLossCooldownDeniesManualPublish: a fresh stopped LONG blocks the next
// LONG publish with 409 COOLDOWN_ACTIVE (explicit denial code, not a silent
// skip — the manual path owes the caller a machine-readable reason).
func TestLossCooldownDeniesManualPublish(t *testing.T) {
	t.Parallel()
	_, url, st, cleanup := newTestServerWithSizing(t, 1.0, func(c *config.Config) {
		c.LossCooldowns = map[string]time.Duration{"SPX500": 2 * time.Hour}
	})
	defer cleanup()

	now := time.Now().UTC()
	seedSPX500Spec(t, st, now)
	seedTestBalance(t, url, 6514.04)
	seedClosedPosition(t, st, "SPX500", model.DirectionLong, -58.65, 30*time.Minute, now)

	status, body := publishTestSignalRaw(t, url, "SPX500", "LONG", 7700, 7688, now)
	if status != http.StatusConflict {
		t.Fatalf("publish status = %d, want 409; body=%v", status, body)
	}
	if body["denied"] != true {
		t.Errorf("publish body denied = %v, want true; body=%v", body["denied"], body)
	}
	if body["denial_code"] != "COOLDOWN_ACTIVE" {
		t.Errorf("denial_code = %v, want COOLDOWN_ACTIVE; body=%v", body["denial_code"], body)
	}
}

// TestCooldownActiveCases pins the helper's decision table: CLOSE exempt,
// opposite direction free, expired window free, winners don't count,
// unconfigured symbols unaffected.
func TestCooldownActiveCases(t *testing.T) {
	t.Parallel()
	apiServer, _, st, cleanup := newTestServerWithSizing(t, 1.0, func(c *config.Config) {
		c.LossCooldowns = map[string]time.Duration{"SPX500": 2 * time.Hour}
	})
	defer cleanup()

	now := time.Now().UTC()
	seedClosedPosition(t, st, "SPX500", model.DirectionLong, -58.65, 30*time.Minute, now)
	seedClosedPosition(t, st, "SPX500", model.DirectionShort, -10.00, 3*time.Hour, now)
	seedClosedPosition(t, st, "SPX500", model.DirectionLong, 74.88, 30*time.Minute, now)

	if skip, _ := apiServer.cooldownActive("SPX500", model.DirectionLong, model.SignalActionOpen, now); !skip {
		t.Errorf("fresh stopped LONG should block LONG re-entry")
	}
	if skip, _ := apiServer.cooldownActive("SPX500", model.DirectionShort, model.SignalActionOpen, now); skip {
		t.Errorf("3h-old stopped SHORT must not block (window 2h)")
	}
	if skip, _ := apiServer.cooldownActive("SPX500", model.DirectionLong, model.SignalActionClose, now); skip {
		t.Errorf("CLOSE actions must never be blocked")
	}
	if skip, _ := apiServer.cooldownActive("XAUUSD", model.DirectionLong, model.SignalActionOpen, now); skip {
		t.Errorf("unconfigured symbol must not cool down")
	}

	// Winners don't count: server with only a fresh winning close.
	apiServer2, _, st2, cleanup2 := newTestServerWithSizing(t, 1.0, func(c *config.Config) {
		c.LossCooldowns = map[string]time.Duration{"SPX500": 2 * time.Hour}
	})
	defer cleanup2()
	seedClosedPosition(t, st2, "SPX500", model.DirectionLong, 74.88, 30*time.Minute, now)
	if skip, _ := apiServer2.cooldownActive("SPX500", model.DirectionLong, model.SignalActionOpen, now); skip {
		t.Errorf("fresh winning close must not block re-entry")
	}
}

func TestSocialSignalForcedToQuarantineLane(t *testing.T) {
	t.Parallel()
	_, url, st, cleanup := newTestServerWithSizing(t, 1.0, nil)
	defer cleanup()

	now := time.Now().UTC()
	seedSPX500Spec(t, st, now)
	seedTestBalance(t, url, 6514.04)

	resp := doJSONRequest(t, url+"/api/v1/signals?consumer_id=executor-live-01", "publisher-key", map[string]any{
		"strategy_id": "sr-breakout-v1",
		"source":      "social-svc",
		"symbol":      "SPX500",
		"timeframe":   "M1",
		"direction":   "LONG",
		"signal_time": now.Format(time.RFC3339),
		"entry_price": 7700.0,
		"stop_loss":   7688.0,
	})
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusCreated {
		body, _ := io.ReadAll(resp.Body)
		t.Fatalf("publish status = %d, want 201; body=%s", resp.StatusCode, body)
	}
	var body struct {
		Signal struct {
			Quarantine bool `json:"quarantine"`
		} `json:"signal"`
	}
	decodeResponseBody(t, resp.Body, &body)
	if !body.Signal.Quarantine {
		t.Fatal("social-svc signal Quarantine = false, want true")
	}
}

func TestAggregateH1AllowsMinorMinuteGapInClosedHour(t *testing.T) {
	t.Parallel()
	_, url, st, cleanup := newTestServerWithSizing(t, 1.0, nil)
	defer cleanup()

	closedHour := time.Now().UTC().Truncate(time.Hour).Add(-2 * time.Hour)
	// Seed 45 M1 bars in the closed hour + 20 M1 bars in the previous hour (total 65 >= 60).
	bars := make([]map[string]any, 0, 65)
	for i := 40; i < 60; i++ {
		bars = append(bars, map[string]any{
			"open_time": closedHour.Add(-time.Hour).Add(time.Duration(i) * time.Minute).Format(time.RFC3339),
			"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 10,
		})
	}
	for i := 0; i < 45; i++ {
		bars = append(bars, map[string]any{
			"open_time": closedHour.Add(time.Duration(i) * time.Minute).Format(time.RFC3339),
			"open": 100.5, "high": 102.0, "low": 100.0, "close": 101.5, "volume": 25,
		})
	}

	resp := doJSONRequest(t, url+"/api/v1/bars/ingest", "publisher-key", map[string]any{
		"strategy_id":  "sr-breakout-v1",
		"feed_id":      "feed-btc",
		"collector_id": "collector-01",
		"symbol":       "BTCUSD",
		"timeframe":    "M1",
		"point_size":   0.01,
		"digits":       2,
		"bars":         bars,
	})
	resp.Body.Close()
	if resp.StatusCode != http.StatusCreated {
		t.Fatalf("ingest status = %d, want 201", resp.StatusCode)
	}

	h1Bars := st.GetBars("feed-btc", "BTCUSD", "H1", 10)
	found := false
	for _, b := range h1Bars {
		if b.OpenTime.Equal(closedHour) {
			found = true
			break
		}
	}
	if !found {
		t.Fatalf("expected H1 bar at %s with 45 M1 bars to be aggregated, got %+v", closedHour, h1Bars)
	}
}
