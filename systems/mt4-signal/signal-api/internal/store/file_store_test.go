package store

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"

	"signal-api/internal/model"
)

func TestPublishDeduplicatesAndPersistsAck(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 3, 26, 12, 0, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	entry := 100.0
	stopLoss := 99.0
	takeProfit := 102.0
	strength := 20

	req := model.PublishSignalRequest{
		StrategyID: "sr-breakout-v1",
		Source:     "mt4-publisher",
		Symbol:     "XAUUSD",
		Timeframe:  "M1",
		Direction:  model.DirectionLong,
		SignalTime: now,
		EntryPrice: &entry,
		StopLoss:   &stopLoss,
		TakeProfit: &takeProfit,
		Strength:   &strength,
	}

	signal, duplicate, err := signalStore.Publish(req, now)
	if err != nil {
		t.Fatalf("Publish() error = %v", err)
	}
	if duplicate {
		t.Fatalf("Publish() duplicate = true, want false")
	}

	duplicateSignal, duplicate, err := signalStore.Publish(req, now.Add(time.Second))
	if err != nil {
		t.Fatalf("Publish(duplicate) error = %v", err)
	}
	if !duplicate {
		t.Fatalf("Publish(duplicate) duplicate = false, want true")
	}
	if duplicateSignal.ID != signal.ID {
		t.Fatalf("duplicate signal ID = %s, want %s", duplicateSignal.ID, signal.ID)
	}

	ack, err := signalStore.Acknowledge(model.AcknowledgeSignalRequest{
		SignalID:   signal.ID,
		ConsumerID: "executor-live-01",
	}, now.Add(2*time.Second))
	if err != nil {
		t.Fatalf("Acknowledge() error = %v", err)
	}
	if ack.ConsumerID != "executor-live-01" {
		t.Fatalf("ack.ConsumerID = %s, want executor-live-01", ack.ConsumerID)
	}

	reloadedStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("reload NewFileStore() error = %v", err)
	}

	reloadedSignal, err := reloadedStore.Get(signal.ID)
	if err != nil {
		t.Fatalf("Get() after reload error = %v", err)
	}
	if len(reloadedSignal.AcknowledgedBy) != 1 {
		t.Fatalf("len(AcknowledgedBy) = %d, want 1", len(reloadedSignal.AcknowledgedBy))
	}
}

func TestPollLatestSkipsAcknowledgedAndExpiredSignals(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 3, 26, 12, 0, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	makeSignal := func(signalTime time.Time, id string, ttl time.Duration) model.PublishSignalRequest {
		entry := 100.0
		stopLoss := 99.0
		return model.PublishSignalRequest{
			IdempotencyKey: id,
			StrategyID:     "sr-breakout-v1",
			Source:         "mt4-publisher",
			Symbol:         "XAUUSD",
			Timeframe:      "M1",
			Direction:      model.DirectionLong,
			SignalTime:     signalTime,
			EntryPrice:     &entry,
			StopLoss:       &stopLoss,
			ExpiresAt:      timePtr(signalTime.Add(ttl)),
		}
	}

	first, _, err := signalStore.Publish(makeSignal(now.Add(-2*time.Minute), "first", 10*time.Minute), now)
	if err != nil {
		t.Fatalf("Publish(first) error = %v", err)
	}
	_, _, err = signalStore.Publish(makeSignal(now.Add(-10*time.Minute), "expired", 1*time.Minute), now)
	if !errors.Is(err, ErrSignalExpired) {
		t.Fatalf("Publish(expired) error = %v, want ErrSignalExpired", err)
	}

	if _, err := signalStore.Acknowledge(model.AcknowledgeSignalRequest{
		SignalID:   first.ID,
		ConsumerID: "executor-live-01",
	}, now.Add(time.Second)); err != nil {
		t.Fatalf("Acknowledge() error = %v", err)
	}

	second, _, err := signalStore.Publish(makeSignal(now.Add(-1*time.Minute), "second", 10*time.Minute), now.Add(2*time.Second))
	if err != nil {
		t.Fatalf("Publish(second) error = %v", err)
	}

	polled, err := signalStore.PollLatest(model.PollFilters{
		ConsumerID:    "executor-live-01",
		Symbol:        "XAUUSD",
		Timeframe:     "M1",
		StrategyID:    "sr-breakout-v1",
		MaxAge:        5 * time.Minute,
		RequireActive: true,
	}, now.Add(3*time.Second))
	if err != nil {
		t.Fatalf("PollLatest() error = %v", err)
	}
	if polled == nil {
		t.Fatal("PollLatest() = nil, want signal")
	}
	if polled.ID != second.ID {
		t.Fatalf("PollLatest().ID = %s, want %s", polled.ID, second.ID)
	}
}

func TestPublishAllowsOldSignalTimeWithFreshTTL(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 3, 26, 12, 0, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	entry := 100.0
	stopLoss := 99.0
	// H1-strategy signals carry signal_time = H1 bar close, which can predate
	// publication by more than the TTL. TTL is measured from publish time, so
	// these must NOT be rejected as expired.
	req := model.PublishSignalRequest{
		StrategyID: "sr-breakout-v1",
		Source:     "mt4-publisher",
		Symbol:     "XAUUSD",
		Timeframe:  "M1",
		Direction:  model.DirectionLong,
		SignalTime: now.Add(-10 * time.Minute),
		EntryPrice: &entry,
		StopLoss:   &stopLoss,
	}

	signal, _, err := signalStore.Publish(req, now)
	if err != nil {
		t.Fatalf("Publish() error = %v, want nil for fresh TTL from publish time", err)
	}
	if !signal.ExpiresAt.After(now) {
		t.Fatalf("ExpiresAt = %v, want after publish time %v", signal.ExpiresAt, now)
	}
}

func TestPublishRejectsExplicitlyExpiredSignal(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 3, 26, 12, 0, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	entry := 100.0
	stopLoss := 99.0
	past := now.Add(-1 * time.Minute)
	req := model.PublishSignalRequest{
		StrategyID: "sr-breakout-v1",
		Source:     "mt4-publisher",
		Symbol:     "XAUUSD",
		Timeframe:  "M1",
		Direction:  model.DirectionLong,
		SignalTime: now.Add(-10 * time.Minute),
		ExpiresAt:  &past,
		EntryPrice: &entry,
		StopLoss:   &stopLoss,
	}

	_, _, err = signalStore.Publish(req, now)
	if !errors.Is(err, ErrSignalExpired) {
		t.Fatalf("Publish() error = %v, want ErrSignalExpired", err)
	}
}

func TestPublishCloseSignalAllowsNoPriceLevels(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 4, 7, 0, 0, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	signal, duplicate, err := signalStore.Publish(model.PublishSignalRequest{
		IdempotencyKey: "close-command",
		StrategyID:     "sr-breakout-v1",
		Source:         "manual-live-test",
		Action:         model.SignalActionClose,
		Symbol:         "XAUUSD",
		Timeframe:      "M1",
		SignalTime:     now,
		ExpiresAt:      timePtr(now.Add(5 * time.Minute)),
	}, now)
	if err != nil {
		t.Fatalf("Publish(close) error = %v", err)
	}
	if duplicate {
		t.Fatal("Publish(close) duplicate = true, want false")
	}
	if signal.Action != model.SignalActionClose {
		t.Fatalf("signal.Action = %s, want %s", signal.Action, model.SignalActionClose)
	}
	if signal.EntryPrice != 0 || signal.StopLoss != 0 {
		t.Fatalf("close signal prices = %.2f/%.2f, want 0/0", signal.EntryPrice, signal.StopLoss)
	}
}

func TestUpsertPositionsLinksSignalFromAckAndDeduplicatesOpenSnapshot(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 4, 5, 12, 0, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	entry := 100.0
	stopLoss := 99.0
	signal, _, err := signalStore.Publish(model.PublishSignalRequest{
		IdempotencyKey: "position-sync-link",
		StrategyID:     "sr-breakout-v1",
		Source:         "api-strategy-engine",
		Symbol:         "XAUUSD",
		Timeframe:      "M1",
		Direction:      model.DirectionLong,
		SignalTime:     now,
		EntryPrice:     &entry,
		StopLoss:       &stopLoss,
	}, now)
	if err != nil {
		t.Fatalf("Publish() error = %v", err)
	}

	if _, err := signalStore.Acknowledge(model.AcknowledgeSignalRequest{
		SignalID:    signal.ID,
		ConsumerID:  "executor-live-01",
		OrderTicket: "123456",
	}, now.Add(time.Second)); err != nil {
		t.Fatalf("Acknowledge() error = %v", err)
	}

	openSnapshot := model.Position{
		Ticket:     "123456",
		Symbol:     "XAUUSD",
		Direction:  model.DirectionLong,
		OpenTime:   now.Add(2 * time.Second),
		OpenPrice:  100.2,
		StopLoss:   99.0,
		TakeProfit: 102.0,
		Lots:       0.01,
		Profit:     0.0,
		Status:     model.PositionStatusOpen,
	}

	inserted, updated, err := signalStore.UpsertPositions(model.SyncPositionsRequest{
		ConsumerID: "executor-live-01",
		Positions:  []model.Position{openSnapshot},
	}, now.Add(2*time.Second))
	if err != nil {
		t.Fatalf("UpsertPositions(first) error = %v", err)
	}
	if inserted != 1 || updated != 0 {
		t.Fatalf("UpsertPositions(first) inserted=%d updated=%d, want 1 and 0", inserted, updated)
	}

	inserted, updated, err = signalStore.UpsertPositions(model.SyncPositionsRequest{
		ConsumerID: "executor-live-01",
		Positions:  []model.Position{openSnapshot},
	}, now.Add(3*time.Second))
	if err != nil {
		t.Fatalf("UpsertPositions(second) error = %v", err)
	}
	if inserted != 0 || updated != 0 {
		t.Fatalf("UpsertPositions(second) inserted=%d updated=%d, want 0 and 0", inserted, updated)
	}

	positions := signalStore.GetPositions("executor-live-01")
	if len(positions) != 1 {
		t.Fatalf("len(GetPositions()) = %d, want 1", len(positions))
	}
	if positions[0].SignalID != signal.ID {
		t.Fatalf("position.SignalID = %q, want %q", positions[0].SignalID, signal.ID)
	}
}

func TestConsumerEAVersionRecordedPersistedAndStampedOnLogs(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 8, 6, 12, 0, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	balance := 1000.0
	if _, _, err := signalStore.UpsertPositions(model.SyncPositionsRequest{
		ConsumerID: "executor-live-01",
		EAVersion:  "2.10",
		Balance:    &balance,
	}, now); err != nil {
		t.Fatalf("UpsertPositions(sync w/ version) error = %v", err)
	}

	consumers := signalStore.Consumers()
	if len(consumers) != 1 {
		t.Fatalf("len(Consumers()) = %d, want 1", len(consumers))
	}
	if consumers[0].EAVersion != "2.10" {
		t.Fatalf("Consumers()[0].EAVersion = %q, want 2.10", consumers[0].EAVersion)
	}
	if consumers[0].Balance != 1000.0 {
		t.Fatalf("Consumers()[0].Balance = %v, want 1000", consumers[0].Balance)
	}

	if _, err := signalStore.IngestLogs(model.IngestLogsRequest{
		Source:    "SignalExecutor",
		EaID:      "executor-live-01",
		EAVersion: "2.10",
		Entries: []model.LogInput{
			{Level: model.LogLevelInfo, Message: "hello from 2.10", LoggedAt: now},
		},
	}, now.Add(time.Minute)); err != nil {
		t.Fatalf("IngestLogs() error = %v", err)
	}

	logs := signalStore.QueryLogs(model.LogFilters{Source: "SignalExecutor", Limit: 10}, now.Add(time.Minute))
	if len(logs) == 0 {
		t.Fatalf("QueryLogs() returned 0 logs")
	}
	if logs[0].EAVersion != "2.10" {
		t.Fatalf("log.EAVersion = %q, want 2.10", logs[0].EAVersion)
	}

	// Version change should persist (balance unchanged) and survive a reload.
	newBalance := 1000.0
	if _, _, err := signalStore.UpsertPositions(model.SyncPositionsRequest{
		ConsumerID: "executor-live-01",
		EAVersion:  "2.11",
		Balance:    &newBalance,
	}, now.Add(2*time.Minute)); err != nil {
		t.Fatalf("UpsertPositions(version bump) error = %v", err)
	}

	reloaded, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore(reload) error = %v", err)
	}
	consumers = reloaded.Consumers()
	if len(consumers) != 1 || consumers[0].EAVersion != "2.11" {
		t.Fatalf("after reload Consumers() = %+v, want single consumer with EAVersion 2.11", consumers)
	}
}

func TestReadViewsMarkExpiredSignals(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	baseTime := time.Now().UTC().Add(-10 * time.Minute)
	entry := 100.0
	stopLoss := 99.0
	published, _, err := signalStore.Publish(model.PublishSignalRequest{
		IdempotencyKey: "expired-read-view",
		StrategyID:     "sr-breakout-v1",
		Source:         "mt4-publisher",
		Symbol:         "XAUUSD",
		Timeframe:      "M1",
		Direction:      model.DirectionLong,
		SignalTime:     baseTime,
		EntryPrice:     &entry,
		StopLoss:       &stopLoss,
		ExpiresAt:      timePtr(baseTime.Add(2 * time.Minute)),
	}, baseTime)
	if err != nil {
		t.Fatalf("Publish() error = %v", err)
	}

	got, err := signalStore.Get(published.ID)
	if err != nil {
		t.Fatalf("Get() error = %v", err)
	}
	if got.Status != model.SignalStatusExpired {
		t.Fatalf("Get().Status = %s, want %s", got.Status, model.SignalStatusExpired)
	}

	expired := signalStore.List(model.HistoryFilters{Status: model.SignalStatusExpired, Limit: 10})
	if len(expired) != 1 {
		t.Fatalf("len(List(EXPIRED)) = %d, want 1", len(expired))
	}
	if expired[0].Status != model.SignalStatusExpired {
		t.Fatalf("List(EXPIRED)[0].Status = %s, want %s", expired[0].Status, model.SignalStatusExpired)
	}

	stats := signalStore.Stats()
	if stats["signals_active"] != 0 {
		t.Fatalf("Stats().signals_active = %v, want 0", stats["signals_active"])
	}
	if stats["signals_expired"] != 1 {
		t.Fatalf("Stats().signals_expired = %v, want 1", stats["signals_expired"])
	}
}

func TestUpsertBarsPersistsAndListsSeries(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 3, 26, 12, 0, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	inserted, updated, err := signalStore.UpsertBars(model.IngestBarsRequest{
		StrategyID:  "sr-breakout-v1",
		FeedID:      "feed-xauusd",
		CollectorID: "collector-01",
		Symbol:      "XAUUSD",
		Timeframe:   "M1",
		PointSize:   0.1,
		Digits:      1,
		Bars: []model.Bar{
			{
				OpenTime: now,
				Open:     100,
				High:     101,
				Low:      99,
				Close:    100.5,
				Volume:   10,
			},
			{
				OpenTime: now.Add(time.Minute),
				Open:     100.5,
				High:     101.5,
				Low:      100.1,
				Close:    101.0,
				Volume:   12,
			},
		},
	}, now)
	if err != nil {
		t.Fatalf("UpsertBars() error = %v", err)
	}
	if inserted != 2 || updated != 0 {
		t.Fatalf("UpsertBars() inserted=%d updated=%d, want 2 and 0", inserted, updated)
	}

	reloadedStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("reload NewFileStore() error = %v", err)
	}

	bars := reloadedStore.GetBars("feed-xauusd", "XAUUSD", "M1", 10)
	if len(bars) != 2 {
		t.Fatalf("len(GetBars()) = %d, want 2", len(bars))
	}
	if bars[0].Close != 100.5 || bars[1].Close != 101.0 {
		t.Fatalf("GetBars() closes = %.1f, %.1f, want 100.5 and 101.0", bars[0].Close, bars[1].Close)
	}

	unscopedBars := reloadedStore.GetBars("", "XAUUSD", "M1", 10)
	if len(unscopedBars) != 2 {
		t.Fatalf("len(GetBars(empty feed)) = %d, want 2", len(unscopedBars))
	}
}

func TestUpsertBarsNormalizesOpenTimeToTimeframeBoundary(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 4, 2, 2, 5, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	inserted, updated, err := signalStore.UpsertBars(model.IngestBarsRequest{
		StrategyID:  "sr-breakout-v1",
		FeedID:      "feed-xauusd",
		CollectorID: "collector-01",
		Symbol:      "XAUUSD",
		Timeframe:   "M1",
		PointSize:   0.01,
		Digits:      2,
		Bars: []model.Bar{
			{
				OpenTime: now.Add(2 * time.Second),
				Open:     100,
				High:     101,
				Low:      99,
				Close:    100.5,
				Volume:   10,
			},
			{
				OpenTime: now.Add(3 * time.Second),
				Open:     100,
				High:     101,
				Low:      99,
				Close:    100.5,
				Volume:   10,
			},
			{
				OpenTime: now.Add(time.Minute + 2*time.Second),
				Open:     100.5,
				High:     102,
				Low:      100.2,
				Close:    101.3,
				Volume:   11,
			},
		},
	}, now)
	if err != nil {
		t.Fatalf("UpsertBars() error = %v", err)
	}
	if inserted != 2 || updated != 0 {
		t.Fatalf("UpsertBars() inserted=%d updated=%d, want 2 and 0", inserted, updated)
	}

	bars := signalStore.GetBars("feed-xauusd", "XAUUSD", "M1", 10)
	if len(bars) != 2 {
		t.Fatalf("len(GetBars()) = %d, want 2", len(bars))
	}
	if !bars[0].OpenTime.Equal(now) {
		t.Fatalf("bars[0].OpenTime = %s, want %s", bars[0].OpenTime.Format(time.RFC3339), now.Format(time.RFC3339))
	}
	if !bars[1].OpenTime.Equal(now.Add(time.Minute)) {
		t.Fatalf("bars[1].OpenTime = %s, want %s", bars[1].OpenTime.Format(time.RFC3339), now.Add(time.Minute).Format(time.RFC3339))
	}
}

func TestLoadNormalizesLegacySecondJitteredBars(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 4, 2, 2, 5, 0, 0, time.UTC)

	events := []storeEvent{
		{
			Type:      "bar_upserted",
			Timestamp: now,
			Bar: &model.Bar{
				FeedID:      "feed-xauusd",
				CollectorID: "collector-01",
				Symbol:      "XAUUSD",
				Timeframe:   "M1",
				PointSize:   0.01,
				Digits:      2,
				OpenTime:    now.Add(2 * time.Second),
				Open:        100,
				High:        101,
				Low:         99,
				Close:       100.5,
				Volume:      10,
			},
		},
		{
			Type:      "bar_upserted",
			Timestamp: now.Add(time.Second),
			Bar: &model.Bar{
				FeedID:      "feed-xauusd",
				CollectorID: "collector-01",
				Symbol:      "XAUUSD",
				Timeframe:   "M1",
				PointSize:   0.01,
				Digits:      2,
				OpenTime:    now.Add(3 * time.Second),
				Open:        100,
				High:        101,
				Low:         99,
				Close:       100.5,
				Volume:      10,
			},
		},
	}

	file, err := os.Create(dataFile)
	if err != nil {
		t.Fatalf("os.Create() error = %v", err)
	}
	for _, event := range events {
		payload, err := json.Marshal(event)
		if err != nil {
			t.Fatalf("json.Marshal() error = %v", err)
		}
		if _, err := file.Write(append(payload, '\n')); err != nil {
			t.Fatalf("file.Write() error = %v", err)
		}
	}
	if err := file.Close(); err != nil {
		t.Fatalf("file.Close() error = %v", err)
	}

	reloadedStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	bars := reloadedStore.GetBars("feed-xauusd", "XAUUSD", "M1", 10)
	if len(bars) != 1 {
		t.Fatalf("len(GetBars()) = %d, want 1", len(bars))
	}
	if !bars[0].OpenTime.Equal(now) {
		t.Fatalf("bars[0].OpenTime = %s, want %s", bars[0].OpenTime.Format(time.RFC3339), now.Format(time.RFC3339))
	}
}

// TestIngestLogsRejectsInvalidLevelAtStore verifies that the store layer
// (not just the HTTP handler) rejects invalid log levels. An internal
// caller (e.g. the engine summary log) must hit the same validation,
// not silently coerce to INFO (H6f, VAL-API-103).
func TestIngestLogsRejectsInvalidLevelAtStore(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	store, err := NewFileStore(filepath.Join(dir, "signals.jsonl"), 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}
	now := time.Now().UTC()

	// Invalid level -> error, zero inserts.
	inserted, err := store.IngestLogs(model.IngestLogsRequest{
		Source: "test-source",
		Entries: []model.LogInput{{
			Level:    "BOGUS",
			Message:  "should be rejected",
			LoggedAt: now,
		}},
	}, now)
	if err == nil {
		t.Fatal("expected error for level:BOGUS, got nil")
	}
	if inserted != 0 {
		t.Errorf("inserted = %d, want 0", inserted)
	}

	// The rejected entry must not be retrievable.
	logs := store.QueryLogs(model.LogFilters{Limit: 50}, now)
	for _, entry := range logs {
		if entry.Message == "should be rejected" {
			t.Fatal("found rejected entry in log store")
		}
	}

	// Omitted level -> defaulted to INFO, no error.
	inserted, err = store.IngestLogs(model.IngestLogsRequest{
		Source: "test-source",
		Entries: []model.LogInput{{
			Level:    "", // omitted
			Message:  "defaulted to INFO",
			LoggedAt: now,
		}},
	}, now)
	if err != nil {
		t.Fatalf("unexpected error for omitted level: %v", err)
	}
	if inserted != 1 {
		t.Fatalf("inserted = %d, want 1", inserted)
	}

	// Defaulted entry must be INFO.
	logs = store.QueryLogs(model.LogFilters{Limit: 50}, now)
	var found bool
	for _, entry := range logs {
		if entry.Message == "defaulted to INFO" {
			found = true
			if entry.Level != model.LogLevelInfo {
				t.Errorf("defaulted level = %s, want INFO", entry.Level)
			}
		}
	}
	if !found {
		t.Fatal("defaulted entry not found in log store")
	}

	// All four valid levels round-trip.
	for _, lvl := range []model.LogLevel{
		model.LogLevelInfo,
		model.LogLevelWarn,
		model.LogLevelError,
		model.LogLevelDebug,
	} {
		inserted, err = store.IngestLogs(model.IngestLogsRequest{
			Source: "test-source",
			Entries: []model.LogInput{{
				Level:    lvl,
				Message:  "valid level " + string(lvl),
				LoggedAt: now,
			}},
		}, now)
		if err != nil {
			t.Errorf("valid level %s returned error: %v", lvl, err)
		}
		if inserted != 1 {
			t.Errorf("valid level %s inserted = %d, want 1", lvl, inserted)
		}
	}

	// Batch with one bad level: all-or-nothing rejection (VAL-API-052).
	inserted, err = store.IngestLogs(model.IngestLogsRequest{
		Source: "test-source",
		Entries: []model.LogInput{
			{Level: model.LogLevelInfo, Message: "good entry", LoggedAt: now},
			{Level: "BOGUS", Message: "bad entry", LoggedAt: now},
		},
	}, now)
	if err == nil {
		t.Fatal("expected error for batch with one invalid level, got nil")
	}
	if inserted != 0 {
		t.Errorf("batch with bad level inserted = %d, want 0", inserted)
	}

	// The good entry from the rejected batch must not be stored.
	logs = store.QueryLogs(model.LogFilters{Limit: 50}, now)
	for _, entry := range logs {
		if entry.Message == "good entry" {
			t.Fatal("good entry from rejected batch found in log store")
		}
	}
}

func timePtr(value time.Time) *time.Time {
	return &value
}

// TestListSourceFilter verifies that FileStore.List applies the Source filter,
// mirroring the PollLatest pattern (case-insensitive EqualFold).
func TestListSourceFilter(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 8, 21, 12, 0, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	entry := 100.0
	stop := 99.0
	strength := 20

	// Publish two signals from different sources.
	_, _, err = signalStore.Publish(model.PublishSignalRequest{
		StrategyID: "sr-breakout-v1",
		Source:     "social-svc",
		Symbol:     "XAUUSD",
		Timeframe:  "M1",
		Direction:  model.DirectionLong,
		SignalTime: now,
		EntryPrice: &entry,
		StopLoss:   &stop,
		Strength:   &strength,
	}, now)
	if err != nil {
		t.Fatalf("Publish(social-svc) error = %v", err)
	}

	entry2 := 101.0
	stop2 := 100.0
	_, _, err = signalStore.Publish(model.PublishSignalRequest{
		StrategyID: "sr-breakout-v1",
		Source:     "api-strategy-engine",
		Symbol:     "XAUUSD",
		Timeframe:  "M1",
		Direction:  model.DirectionLong,
		SignalTime: now.Add(time.Minute),
		EntryPrice: &entry2,
		StopLoss:   &stop2,
		Strength:   &strength,
	}, now.Add(time.Minute))
	if err != nil {
		t.Fatalf("Publish(api-strategy-engine) error = %v", err)
	}

	// List with source=social-svc should return only social-svc.
	results := signalStore.List(model.HistoryFilters{Source: "social-svc", Limit: 10})
	if len(results) != 1 {
		t.Fatalf("List(source=social-svc) len = %d, want 1", len(results))
	}
	if results[0].Source != "social-svc" {
		t.Fatalf("List(source=social-svc)[0].Source = %q, want social-svc", results[0].Source)
	}

	// List with no source filter returns all.
	all := signalStore.List(model.HistoryFilters{Limit: 10})
	if len(all) != 2 {
		t.Fatalf("List(no filters) len = %d, want 2", len(all))
	}
}

// TestListSourceFilterCaseInsensitive verifies case-insensitive source
// matching in FileStore.List (EqualFold).
func TestListSourceFilterCaseInsensitive(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 8, 21, 12, 0, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	entry := 100.0
	stop := 99.0
	strength := 20

	_, _, err = signalStore.Publish(model.PublishSignalRequest{
		StrategyID: "sr-breakout-v1",
		Source:     "social-svc",
		Symbol:     "XAUUSD",
		Timeframe:  "M1",
		Direction:  model.DirectionLong,
		SignalTime: now,
		EntryPrice: &entry,
		StopLoss:   &stop,
		Strength:   &strength,
	}, now)
	if err != nil {
		t.Fatalf("Publish() error = %v", err)
	}

	// Query with uppercase variant.
	results := signalStore.List(model.HistoryFilters{Source: "SOCIAL-SVC", Limit: 10})
	if len(results) != 1 {
		t.Fatalf("List(source=SOCIAL-SVC) len = %d, want 1", len(results))
	}
}

// TestListSourceFilterZeroResults verifies that querying a source with no
// signals returns an empty result set, never the unfiltered set.
func TestListSourceFilterZeroResults(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 8, 21, 12, 0, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	entry := 100.0
	stop := 99.0
	strength := 20

	// Publish only from social-svc.
	_, _, err = signalStore.Publish(model.PublishSignalRequest{
		StrategyID: "sr-breakout-v1",
		Source:     "social-svc",
		Symbol:     "XAUUSD",
		Timeframe:  "M1",
		Direction:  model.DirectionLong,
		SignalTime: now,
		EntryPrice: &entry,
		StopLoss:   &stop,
		Strength:   &strength,
	}, now)
	if err != nil {
		t.Fatalf("Publish() error = %v", err)
	}

	// Querying a nonexistent source must return empty, not unfiltered set.
	results := signalStore.List(model.HistoryFilters{Source: "nonexistent-src", Limit: 10})
	if len(results) != 0 {
		t.Fatalf("List(source=nonexistent-src) len = %d, want 0 (must be empty, not unfiltered)", len(results))
	}
}

// TestListSourceFilterComposability verifies source filter composes with
// other filters (status, symbol, limit) at the store layer.
func TestListSourceFilterComposability(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	dataFile := filepath.Join(dir, "signals.jsonl")
	now := time.Date(2026, 8, 21, 12, 0, 0, 0, time.UTC)

	signalStore, err := NewFileStore(dataFile, 5*time.Minute, 24*time.Hour)
	if err != nil {
		t.Fatalf("NewFileStore() error = %v", err)
	}

	entry := 100.0
	stop := 99.0
	strength := 20

	// social-svc / XAUUSD
	_, _, err = signalStore.Publish(model.PublishSignalRequest{
		StrategyID: "sr-breakout-v1",
		Source:     "social-svc",
		Symbol:     "XAUUSD",
		Timeframe:  "M1",
		Direction:  model.DirectionLong,
		SignalTime: now,
		EntryPrice: &entry,
		StopLoss:   &stop,
		Strength:   &strength,
	}, now)
	if err != nil {
		t.Fatalf("Publish(social-svc/XAUUSD) error = %v", err)
	}

	// social-svc / BTCUSD
	btcEntry := 73000.0
	btcStop := 73200.0
	_, _, err = signalStore.Publish(model.PublishSignalRequest{
		StrategyID: "sr-breakout-v1",
		Source:     "social-svc",
		Symbol:     "BTCUSD",
		Timeframe:  "H1",
		Direction:  model.DirectionShort,
		SignalTime: now.Add(time.Minute),
		EntryPrice: &btcEntry,
		StopLoss:   &btcStop,
		Strength:   &strength,
	}, now.Add(time.Minute))
	if err != nil {
		t.Fatalf("Publish(social-svc/BTCUSD) error = %v", err)
	}

	// api-strategy-engine / XAUUSD
	_, _, err = signalStore.Publish(model.PublishSignalRequest{
		StrategyID: "sr-breakout-v1",
		Source:     "api-strategy-engine",
		Symbol:     "XAUUSD",
		Timeframe:  "M1",
		Direction:  model.DirectionLong,
		SignalTime: now.Add(2 * time.Minute),
		EntryPrice: &entry,
		StopLoss:   &stop,
		Strength:   &strength,
	}, now.Add(2*time.Minute))
	if err != nil {
		t.Fatalf("Publish(api-strategy-engine/XAUUSD) error = %v", err)
	}

	// Compose source + symbol
	results := signalStore.List(model.HistoryFilters{Source: "social-svc", Symbol: "XAUUSD", Limit: 10})
	if len(results) != 1 {
		t.Fatalf("List(source=social-svc,symbol=XAUUSD) len = %d, want 1", len(results))
	}
	if results[0].Symbol != "XAUUSD" || results[0].Source != "social-svc" {
		t.Errorf("composed result: source=%q symbol=%q, want social-svc/XAUUSD", results[0].Source, results[0].Symbol)
	}

	// Compose source + limit
	results = signalStore.List(model.HistoryFilters{Source: "social-svc", Limit: 1})
	if len(results) != 1 {
		t.Fatalf("List(source=social-svc,limit=1) len = %d, want 1", len(results))
	}
}
