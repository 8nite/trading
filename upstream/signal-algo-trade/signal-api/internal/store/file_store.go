package store

import (
	"bufio"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"signal-api/internal/model"
)

const logRetention = 3 * 24 * time.Hour
const maxLogQueryLimit = 1000
const barRetentionBars = 5000

// Previous: 1000 bars (M1=16.7h, H1=41.7d).
// Bumped to 5000 (M1=83h/3.5d, H1=208d) to prevent H1 cold-start on fresh deployments.
// The H1 aggregator needs lookback bars before strategies fire, and 1000 M1
// bars limited the H1 store to ~41 days which required 4+ days of publisher
// data before strategies could start. With 5000 bars, existing M1 data is
// sufficient to aggregate enough H1 bars for a 100-bar lookback on initial
// deployment. Memory/disk impact is minor for 5 instruments.

// maxFutureBarOffset is the maximum allowed future offset for a bar's open_time.
// MT4 EA clock drift can cause bars to arrive with timestamps slightly ahead.
// We allow up to 5 minutes drift before rejecting.
const maxFutureBarOffset = 5 * time.Minute

var ErrSignalNotFound = errors.New("signal not found")
var ErrSignalTooOld = errors.New("signal too old")
var ErrSignalExpired = errors.New("signal expired")

type FileStore struct {
	mu sync.RWMutex

	dataFile         string
	defaultSignalTTL time.Duration
	maxSignalAge     time.Duration

	signals          map[string]*model.Signal
	orderedSignalIDs []string
	fingerprintIndex map[string]string
	ackIndex         map[string]map[string]model.Acknowledgement

	barsBySeries    map[string]map[int64]model.Bar
	orderedBarTimes map[string][]int64

	logEntries []*model.LogEntry
	positions  map[string]*model.Position

	// Dynamic lot sizing support (added 2026-06-02).
	// symbolSpecs is the latest broker contract spec per symbol, posted by EAs.
	// consumerBalance is the latest MT4 account balance per consumer_id,
	// captured from position sync payloads.
	symbolSpecs    map[string]model.SymbolSpec
	consumerBalance map[string]consumerAccount

	// Remote execution queue (added 2026-09-06). execCommands holds every
	// retained command keyed by ID; orderedExecIDs keeps creation order for
	// listing and pruning.
	execCommands  map[string]*model.ExecCommand
	orderedExecIDs []string
}

// consumerAccount captures the latest known balance/equity for a single EA
// consumer, used to compute SuggestedLots on future signals.
// consumerAccount captures the latest known balance/equity for a single EA
// consumer, used to compute SuggestedLots on future signals. EAVersion is
// the EA build that reported it (from the sync/log payloads).
type consumerAccount struct {
	Balance   float64
	Equity    float64
	EAVersion string
	UpdatedAt time.Time
}

type storeEvent struct {
	Type      string                   `json:"type"`
	Timestamp time.Time                `json:"timestamp"`
	Signal    *model.Signal            `json:"signal,omitempty"`
	Ack       *model.Acknowledgement   `json:"ack,omitempty"`
	Cancel    *cancelSignalEventRecord `json:"cancel,omitempty"`
	Bar       *model.Bar               `json:"bar,omitempty"`
	Log       *model.LogEntry          `json:"log,omitempty"`
	Position  *model.Position          `json:"position,omitempty"`
	// SymbolSpec upserts are persisted so the server can recover contract
	// details after a pod restart without waiting for the next EA refresh.
	SymbolSpec     *model.SymbolSpec     `json:"symbol_spec,omitempty"`
	// ExecCommand events carry the full command object (result embedded when
	// finalized), so one event type covers the whole queue lifecycle and the
	// compactor can rebuild it. Latest event per ID wins on replay.
	ExecCommand *model.ExecCommand `json:"exec_command,omitempty"`
	ConsumerBalance *consumerBalanceEvent `json:"consumer_balance,omitempty"`
	// StatusChange records lifecycle flips (e.g. ACTIVE -> CONSUMED when a
	// signal is acknowledged by an EA) so the history view reflects the
	// actual outcome rather than a stale EXPIRED.
	StatusChange *statusChangeEvent `json:"status_change,omitempty"`
}

// consumerBalanceEvent is the persisted shape of an account snapshot.
// Only non-zero values are persisted, so zero-balance syncs don't clobber
// the last known good value.
type consumerBalanceEvent struct {
	ConsumerID string    `json:"consumer_id"`
	Balance    float64   `json:"balance"`
	Equity     float64   `json:"equity"`
	EAVersion  string    `json:"ea_version,omitempty"`
	UpdatedAt  time.Time `json:"updated_at"`
}

type cancelSignalEventRecord struct {
	SignalID string    `json:"signal_id"`
	Reason   string    `json:"reason,omitempty"`
	At       time.Time `json:"at"`
}

type statusChangeEvent struct {
	SignalID string             `json:"signal_id"`
	From     model.SignalStatus `json:"from"`
	To       model.SignalStatus `json:"to"`
}

func NewFileStore(dataFile string, defaultSignalTTL, maxSignalAge time.Duration) (*FileStore, error) {
	if err := os.MkdirAll(filepath.Dir(dataFile), 0o755); err != nil {
		return nil, fmt.Errorf("create data dir: %w", err)
	}

	store := &FileStore{
		dataFile:         dataFile,
		defaultSignalTTL: defaultSignalTTL,
		maxSignalAge:     maxSignalAge,
		signals:          make(map[string]*model.Signal),
		orderedSignalIDs: make([]string, 0),
		fingerprintIndex: make(map[string]string),
		ackIndex:         make(map[string]map[string]model.Acknowledgement),
		barsBySeries:     make(map[string]map[int64]model.Bar),
		orderedBarTimes:  make(map[string][]int64),
		positions:        make(map[string]*model.Position),
		symbolSpecs:      make(map[string]model.SymbolSpec),
		consumerBalance:  make(map[string]consumerAccount),
		execCommands:     make(map[string]*model.ExecCommand),
	}

	if err := store.load(); err != nil {
		return nil, err
	}

	// 2026-06-14 self-heal: if the data file exists but is owned by a different
	// UID than the running process (e.g. a previous deployment ran as root and
	// left signals.jsonl owned by root while the current distroless nonroot
	// image runs as UID 65532), chown it. Without this, all subsequent bar
	// ingests fail with permission denied — the exact failure mode observed on
	// 2026-06-12T05:03Z. Best-effort; ignore on filesystems that don't support
	// chown (some FUSE mounts).
	if info, statErr := os.Stat(dataFile); statErr == nil && info.Size() > 0 {
		if stat, ok := info.Sys().(*syscall.Stat_t); ok {
			if int(stat.Uid) != os.Getuid() || int(stat.Gid) != os.Getgid() {
				if chErr := os.Chown(dataFile, os.Getuid(), os.Getgid()); chErr != nil {
					fmt.Fprintf(os.Stderr, "signal-api: data file chown warning: %v\n", chErr)
				} else {
					fmt.Fprintf(os.Stderr, "signal-api: data file ownership fixed (uid=%d gid=%d)\n", os.Getuid(), os.Getgid())
				}
			}
		}
	}

	store.pruneAllBarSeries()
	if err := store.compact(); err != nil {
		fmt.Fprintf(os.Stderr, "signal-api: store compact warning: %v\n", err)
	}

	go func() {
		ticker := time.NewTicker(24 * time.Hour)
		defer ticker.Stop()
		for range ticker.C {
			if err := store.Compact(); err != nil {
				fmt.Fprintf(os.Stderr, "signal-api: periodic compact warning: %v\n", err)
			}
		}
	}()

	return store, nil
}

// Compact prunes bar series to the retention limit and rewrites the data file.
func (s *FileStore) Compact() error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.pruneAllBarSeries()
	return s.compact()
}

func (s *FileStore) UpsertBars(req model.IngestBarsRequest, now time.Time) (int, int, error) {
	bars, err := normalizeBars(req)
	if err != nil {
		return 0, 0, err
	}

	s.mu.Lock()
	defer s.mu.Unlock()

	inserted := 0
	updated := 0

	for _, bar := range bars {
		seriesKey := buildSeriesKey(bar.FeedID, bar.Symbol, bar.Timeframe)
		if _, ok := s.barsBySeries[seriesKey]; !ok {
			s.barsBySeries[seriesKey] = make(map[int64]model.Bar)
		}

		openUnix := bar.OpenTime.UTC().Unix()
		existing, exists := s.barsBySeries[seriesKey][openUnix]

		// Idempotent dedup: skip byte-for-byte identical bars.
		if exists && barsEqual(existing, bar) {
			continue
		}

		// Real-data preference: if the existing bar is a synthetic fill
		// (volume=0) and the new bar has real volume, always accept the
		// real bar. Conversely, never downgrade a real bar to synthetic.
		// This handles the EA's synthesiser posting flat bars that later
		// get replaced by actual MT4 bars from ticks.
		if exists && bar.Volume > 0 && existing.Volume == 0 {
			// fall through — update with real data
		} else if exists && bar.Volume == 0 && existing.Volume > 0 {
			// skip — don't overwrite a real bar with synthetic
			continue
		} else if exists {
			// values differ but not a real-vs-synthetic case —
			// still update (bar correction from EA, e.g. spread change)
		}

		if err := s.appendEvent(storeEvent{
			Type:      "bar_upserted",
			Timestamp: now.UTC(),
			Bar:       cloneBarPtr(&bar),
		}); err != nil {
			return inserted, updated, err
		}

		if exists {
			updated++
		} else {
			inserted++
		}

		s.upsertBarInMemory(bar)
	}

	return inserted, updated, nil
}

func (s *FileStore) GetBars(feedID, symbol, timeframe string, limit int) []model.Bar {
	s.mu.RLock()
	defer s.mu.RUnlock()

	seriesKey := buildSeriesKey(feedID, symbol, timeframe)
	barMap, ok := s.barsBySeries[seriesKey]
	if !ok {
		return nil
	}

	times := s.orderedBarTimes[seriesKey]
	if limit > 0 && len(times) > limit {
		times = times[len(times)-limit:]
	}

	bars := make([]model.Bar, 0, len(times))
	for _, openUnix := range times {
		bar, ok := barMap[openUnix]
		if !ok {
			continue
		}
		bars = append(bars, cloneBar(bar))
	}

	return bars
}

func (s *FileStore) ListBars(filters model.BarFilters) []model.Bar {
	return s.GetBars(filters.FeedID, filters.Symbol, filters.Timeframe, filters.Limit)
}

func (s *FileStore) UpsertPositions(req model.SyncPositionsRequest, now time.Time) (int, int, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	inserted := 0
	updated := 0

	for _, pos := range req.Positions {
		pos.ConsumerID = req.ConsumerID
		pos.LastUpdateAt = now.UTC()
		if strings.TrimSpace(pos.SignalID) == "" {
			pos.SignalID = s.findSignalIDByOrderTicket(req.ConsumerID, pos.Ticket)
		}

		key := req.ConsumerID + ":" + pos.Ticket

		existing, exists := s.positions[key]
		if exists && positionsEqual(existing, &pos) {
			continue
		}

		if err := s.appendEvent(storeEvent{
			Type:      "position_upserted",
			Timestamp: now.UTC(),
			Position:  clonePositionPtr(&pos),
		}); err != nil {
			return inserted, updated, err
		}

		if exists {
			updated++
		} else {
			inserted++
		}

		s.upsertPositionInMemory(pos, key)
	}

	// Capture account balance/equity from the sync. Only persists when at
	// least one of balance/equity is positive — a zero-value sync must not
	// clobber the last known good account state.
	consumerID := strings.TrimSpace(req.ConsumerID)
	if consumerID != "" && (req.Balance != nil || req.Equity != nil) {
		newBalance := float64(0)
		newEquity := float64(0)
		if req.Balance != nil {
			newBalance = *req.Balance
		}
		if req.Equity != nil {
			newEquity = *req.Equity
		}
		if newBalance > 0 || newEquity > 0 {
			existing := s.consumerBalance[consumerID]
			if newBalance == 0 {
				newBalance = existing.Balance
			}
			if newEquity == 0 {
				newEquity = existing.Equity
			}
			version := strings.TrimSpace(req.EAVersion)
			if version == "" {
				version = existing.EAVersion
			}
			if existing.Balance != newBalance || existing.Equity != newEquity || existing.EAVersion != version {
				evt := &consumerBalanceEvent{
					ConsumerID: consumerID,
					Balance:    newBalance,
					Equity:     newEquity,
					EAVersion:  version,
					UpdatedAt:  now.UTC(),
				}
				if err := s.appendEvent(storeEvent{
					Type:             "consumer_balance",
					Timestamp:        now.UTC(),
					ConsumerBalance:  evt,
				}); err != nil {
					return inserted, updated, err
				}
				s.consumerBalance[consumerID] = consumerAccount{
					Balance:   newBalance,
					Equity:    newEquity,
					EAVersion: version,
					UpdatedAt: now.UTC(),
				}
			}
		}
	}

	return inserted, updated, nil
}

// UpsertSymbolSpec records the latest broker contract spec for a symbol.
// Called by the EA on init and on instrument refresh.
func (s *FileStore) UpsertSymbolSpec(req model.SymbolSpecRequest, now time.Time) (model.SymbolSpec, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	sym := strings.ToUpper(strings.TrimSpace(req.Symbol))
	if sym == "" {
		return model.SymbolSpec{}, errors.New("symbol is required")
	}
	if req.TickSize <= 0 {
		return model.SymbolSpec{}, errors.New("tick_size must be greater than zero")
	}
	if req.TickValue <= 0 {
		return model.SymbolSpec{}, errors.New("tick_value must be greater than zero")
	}
	if req.MinLot <= 0 {
		return model.SymbolSpec{}, errors.New("min_lot must be greater than zero")
	}
	if req.MaxLot <= 0 {
		return model.SymbolSpec{}, errors.New("max_lot must be greater than zero")
	}
	if req.LotStep <= 0 {
		return model.SymbolSpec{}, errors.New("lot_step must be greater than zero")
	}
	if req.MaxLot < req.MinLot {
		return model.SymbolSpec{}, errors.New("max_lot must be >= min_lot")
	}
	// Optional broker fields (EA v3.13+). Zero means absent (older EA).
	// Negative values are rejected; positive values are stored as-is.
	if req.Point < 0 {
		return model.SymbolSpec{}, errors.New("point must be >= zero")
	}
	if req.Digits < 0 {
		return model.SymbolSpec{}, errors.New("digits must be >= zero")
	}
	if req.ContractSize < 0 {
		return model.SymbolSpec{}, errors.New("contract_size must be >= zero")
	}

	spec := model.SymbolSpec{
		Symbol:       sym,
		TickSize:     req.TickSize,
		TickValue:    req.TickValue,
		MinLot:       req.MinLot,
		MaxLot:       req.MaxLot,
		LotStep:      req.LotStep,
		Point:        req.Point,
		Digits:       req.Digits,
		ContractSize: req.ContractSize,
		UpdatedAt:    now.UTC(),
	}
	if err := s.appendEvent(storeEvent{
		Type:      "symbol_spec",
		Timestamp: now.UTC(),
		SymbolSpec: &spec,
	}); err != nil {
		return model.SymbolSpec{}, err
	}
	s.symbolSpecs[sym] = spec
	return spec, nil
}

// GetSymbolSpec returns the latest spec for a symbol, or false if none has been posted.
func (s *FileStore) GetSymbolSpec(symbol string) (model.SymbolSpec, bool) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	sym := strings.ToUpper(strings.TrimSpace(symbol))
	spec, ok := s.symbolSpecs[sym]
	return spec, ok
}

// GetConsumerBalance returns the latest known balance/equity for a consumer.
// The second return is the age of the snapshot — callers can warn when stale.
func (s *FileStore) GetConsumerBalance(consumerID string) (float64, float64, time.Duration, bool) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	c, ok := s.consumerBalance[strings.TrimSpace(consumerID)]
	if !ok {
		return 0, 0, 0, false
	}
	age := time.Since(c.UpdatedAt)
	return c.Balance, c.Equity, age, true
}

// AnyConsumerBalance returns the freshest known balance/equity across all
// consumers, along with the consumer_id that owns it. Used as a fallback when
// the caller (typically the publisher at bar ingest) does not know which EA
// will consume the signal. Returns ok=false if no consumer has reported yet.
func (s *FileStore) AnyConsumerBalance() (consumerID string, balance, equity float64, age time.Duration, ok bool) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	var best consumerAccount
	var bestID string
	bestT := time.Time{}
	for id, c := range s.consumerBalance {
		if bestT.IsZero() || c.UpdatedAt.After(bestT) {
			best = c
			bestID = id
			bestT = c.UpdatedAt
		}
	}
	if bestID == "" {
		return "", 0, 0, 0, false
	}
	return bestID, best.Balance, best.Equity, time.Since(best.UpdatedAt), true
}

// ConsumerStatus is the last known EA build + account snapshot for a consumer.
type ConsumerStatus struct {
	ConsumerID string
	EAVersion  string
	Balance    float64
	Equity     float64
	LastSeenAt time.Time
}

// Consumers returns the latest known status of every consumer that has ever
// synced (EA version, balance snapshot, last sync time).
func (s *FileStore) Consumers() []ConsumerStatus {
	s.mu.RLock()
	defer s.mu.RUnlock()
	out := make([]ConsumerStatus, 0, len(s.consumerBalance))
	for id, c := range s.consumerBalance {
		out = append(out, ConsumerStatus{
			ConsumerID: id,
			EAVersion:  c.EAVersion,
			Balance:    c.Balance,
			Equity:     c.Equity,
			LastSeenAt: c.UpdatedAt,
		})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].ConsumerID < out[j].ConsumerID })
	return out
}

// AllSymbolSpecs returns a copy of all symbol specs (for diagnostics/health).
func (s *FileStore) AllSymbolSpecs() map[string]model.SymbolSpec {
	s.mu.RLock()
	defer s.mu.RUnlock()
	out := make(map[string]model.SymbolSpec, len(s.symbolSpecs))
	for k, v := range s.symbolSpecs {
		out[k] = v
	}
	return out
}

// ─── Remote execution queue ─────────────────────────────────────────────

const (
	// execRetainAfterFinalize keeps answered commands for a day so operators
	// can audit what the EA did. Older entries are pruned on enqueue.
	execRetainAfterFinalize = 24 * time.Hour
	// execMaxRetained caps memory/disk when callers misbehave. Only
	// finalized or long-expired commands are ever dropped by the cap —
	// pending commands are never silently discarded.
	execMaxRetained = 1000
)

// EnqueueExecCommand persists a new PENDING command and prunes entries that
// aged out of the retention window.
func (s *FileStore) EnqueueExecCommand(cmd model.ExecCommand, now time.Time) (model.ExecCommand, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	if strings.TrimSpace(cmd.ID) == "" {
		return model.ExecCommand{}, errors.New("command id is required")
	}
	if _, exists := s.execCommands[cmd.ID]; exists {
		return model.ExecCommand{}, errors.New("command id already enqueued")
	}

	stored := cloneExecCommand(cmd)
	stored.Status = model.ExecPending
	stored.Result = nil
	stored.DeliveredAt = nil
	if err := s.appendEvent(storeEvent{
		Type:        "exec_command",
		Timestamp:   now.UTC(),
		ExecCommand: &stored,
	}); err != nil {
		return model.ExecCommand{}, err
	}
	s.execCommands[stored.ID] = &stored
	s.orderedExecIDs = append(s.orderedExecIDs, stored.ID)
	s.pruneExecCommandsLocked(now)
	return cloneExecCommand(stored), nil
}

// PendingExecCommands returns PENDING commands whose TTL has not elapsed,
// oldest first. It never mutates stored state.
func (s *FileStore) PendingExecCommands(now time.Time) []model.ExecCommand {
	s.mu.RLock()
	defer s.mu.RUnlock()

	out := make([]model.ExecCommand, 0)
	for _, id := range s.orderedExecIDs {
		cmd := s.execCommands[id]
		if cmd == nil || cmd.Status != model.ExecPending {
			continue
		}
		if !cmd.ExpiresAt.After(now.UTC()) {
			continue
		}
		out = append(out, cloneExecCommand(*cmd))
	}
	return out
}

// GetExecCommand returns a copy of one command, or false when unknown.
func (s *FileStore) GetExecCommand(id string) (model.ExecCommand, bool) {
	s.mu.RLock()
	defer s.mu.RUnlock()

	cmd, ok := s.execCommands[strings.TrimSpace(id)]
	if !ok || cmd == nil {
		return model.ExecCommand{}, false
	}
	return cloneExecCommand(*cmd), true
}

// ListExecCommands returns retained commands newest first, capped at limit
// (limit <= 0 means all).
func (s *FileStore) ListExecCommands(limit int) []model.ExecCommand {
	s.mu.RLock()
	defer s.mu.RUnlock()

	out := make([]model.ExecCommand, 0, len(s.orderedExecIDs))
	for i := len(s.orderedExecIDs) - 1; i >= 0; i-- {
		cmd := s.execCommands[s.orderedExecIDs[i]]
		if cmd == nil {
			continue
		}
		out = append(out, cloneExecCommand(*cmd))
		if limit > 0 && len(out) >= limit {
			break
		}
	}
	return out
}

// MarkExecDelivered stamps first-delivery time (diagnostic only, not
// persisted — a restart simply clears it).
func (s *FileStore) MarkExecDelivered(ids []string, now time.Time) {
	s.mu.Lock()
	defer s.mu.Unlock()

	for _, id := range ids {
		cmd := s.execCommands[strings.TrimSpace(id)]
		if cmd == nil || cmd.DeliveredAt != nil {
			continue
		}
		t := now.UTC()
		cmd.DeliveredAt = &t
	}
}

// RecordExecResult finalizes a command. A second result for an already
// finalized command is idempotent: it returns the stored command with
// duplicate=true and appends nothing.
func (s *FileStore) RecordExecResult(commandID string, result model.ExecResult, now time.Time) (model.ExecCommand, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	cmd := s.execCommands[strings.TrimSpace(commandID)]
	if cmd == nil {
		return model.ExecCommand{}, false, errors.New("unknown command id")
	}
	if cmd.Status == model.ExecDone || cmd.Status == model.ExecFailed {
		return cloneExecCommand(*cmd), true, nil
	}

	stored := *cmd
	stored.Result = &result
	if result.OK {
		stored.Status = model.ExecDone
	} else {
		stored.Status = model.ExecFailed
	}
	if err := s.appendEvent(storeEvent{
		Type:        "exec_command",
		Timestamp:   now.UTC(),
		ExecCommand: &stored,
	}); err != nil {
		return model.ExecCommand{}, false, err
	}
	s.execCommands[stored.ID] = &stored
	return cloneExecCommand(stored), false, nil
}

// pruneExecCommandsLocked drops commands nobody needs any more: finalized
// ones older than the retention window and pending ones whose TTL expired
// over a day ago. Pending commands inside their TTL are never dropped.
// Caller must hold the write lock.
func (s *FileStore) pruneExecCommandsLocked(now time.Time) {
	now = now.UTC()
	kept := s.orderedExecIDs[:0]
	for _, id := range s.orderedExecIDs {
		cmd := s.execCommands[id]
		if cmd == nil {
			continue
		}
		drop := false
		if cmd.Status == model.ExecDone || cmd.Status == model.ExecFailed {
			if cmd.Result != nil && cmd.Result.At.Add(execRetainAfterFinalize).Before(now) {
				drop = true
			}
		} else if cmd.ExpiresAt.Add(execRetainAfterFinalize).Before(now) {
			drop = true
		}
		if drop {
			delete(s.execCommands, id)
			continue
		}
		kept = append(kept, id)
	}
	s.orderedExecIDs = kept

	// Hard cap: shed oldest finalized commands first, never pending ones.
	for len(s.orderedExecIDs) > execMaxRetained {
		dropped := false
		for _, id := range s.orderedExecIDs {
			cmd := s.execCommands[id]
			if cmd != nil && (cmd.Status == model.ExecDone || cmd.Status == model.ExecFailed) {
				delete(s.execCommands, id)
				dropped = true
				break
			}
		}
		if !dropped {
			break
		}
		kept = s.orderedExecIDs[:0]
		for _, id := range s.orderedExecIDs {
			if _, ok := s.execCommands[id]; ok {
				kept = append(kept, id)
			}
		}
		s.orderedExecIDs = kept
	}
}

func (s *FileStore) upsertPositionInMemory(pos model.Position, key string) {
	s.positions[key] = clonePositionPtr(&pos)
}

func (s *FileStore) GetPositions(consumerID string) []model.Position {
	s.mu.RLock()
	defer s.mu.RUnlock()

	var results []model.Position
	for key, pos := range s.positions {
		if consumerID == "" || strings.HasPrefix(key, consumerID+":") {
			results = append(results, clonePosition(*pos))
		}
	}
	return results
}

func (s *FileStore) findSignalIDByOrderTicket(consumerID, orderTicket string) string {
	for signalID, acknowledgements := range s.ackIndex {
		ack, ok := acknowledgements[consumerID]
		if ok && ack.OrderTicket == orderTicket {
			return signalID
		}
	}
	return ""
}

func positionsEqual(left, right *model.Position) bool {
	if left == nil || right == nil {
		return false
	}

	if left.Ticket != right.Ticket ||
		left.SignalID != right.SignalID ||
		left.Symbol != right.Symbol ||
		left.Direction != right.Direction ||
		!left.OpenTime.Equal(right.OpenTime) ||
		left.OpenPrice != right.OpenPrice ||
		left.StopLoss != right.StopLoss ||
		left.TakeProfit != right.TakeProfit ||
		left.Lots != right.Lots ||
		left.Profit != right.Profit ||
		left.Commission != right.Commission ||
		left.Swap != right.Swap ||
		left.Status != right.Status ||
		left.Magic != right.Magic ||
		left.Quarantine != right.Quarantine ||
		left.ConsumerID != right.ConsumerID {
		return false
	}

	if (left.CloseTime == nil) != (right.CloseTime == nil) {
		return false
	}
	if left.CloseTime != nil && !left.CloseTime.Equal(*right.CloseTime) {
		return false
	}
	if (left.ClosePrice == nil) != (right.ClosePrice == nil) {
		return false
	}
	if left.ClosePrice != nil && *left.ClosePrice != *right.ClosePrice {
		return false
	}

	return true
}

// NormalizePublishRequest validates a publish request without storing it.
// It returns the normalized Signal (with Fingerprint set) or an error.
// On validation errors (expired, too-old, bad geometry), the returned
// Signal still carries the Fingerprint so callers can check for duplicates
// before returning the error — an already-stored copy takes precedence.
//
// This method does not lock the store because it accesses no shared state.
// Callers must hold the write lock or call LookupFingerprint separately.
func (s *FileStore) NormalizePublishRequest(req model.PublishSignalRequest, now time.Time) (model.Signal, error) {
	return s.normalizePublishRequest(req, now)
}

// LookupFingerprint checks whether a fingerprint already exists in the store
// and returns the corresponding signal if so. Used for idempotent dedup
// before the risk engine check (so duplicates are 200, not 409).
func (s *FileStore) LookupFingerprint(fingerprint string) (*model.Signal, bool) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	if existingID, ok := s.fingerprintIndex[fingerprint]; ok {
		return cloneSignal(s.signals[existingID]), true
	}
	return nil, false
}

// CommitPublish stores a pre-validated signal that has passed semantic
// validation, dedup, and risk checks. The caller must have already verified
// the fingerprint is not present; this method double-checks under write
// lock to prevent TOCTOU races and returns the existing signal as a
// duplicate if one was inserted concurrently.
func (s *FileStore) CommitPublish(signal model.Signal) (*model.Signal, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	// Double-check fingerprint under write lock to prevent TOCTOU races.
	if existingID, ok := s.fingerprintIndex[signal.Fingerprint]; ok {
		return cloneSignal(s.signals[existingID]), true, nil
	}

	if err := s.appendEvent(storeEvent{
		Type:      "signal_published",
		Timestamp: signal.PublishedAt,
		Signal:    cloneSignalPtr(&signal),
	}); err != nil {
		return nil, false, err
	}

	s.signals[signal.ID] = &signal
	s.orderedSignalIDs = append(s.orderedSignalIDs, signal.ID)
	s.fingerprintIndex[signal.Fingerprint] = signal.ID

	return cloneSignal(&signal), false, nil
}

func (s *FileStore) Publish(req model.PublishSignalRequest, now time.Time) (*model.Signal, bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	normalized, err := s.normalizePublishRequest(req, now)
	if err != nil {
		// normalizePublishRequest computes the fingerprint before the expiry check,
		// so even on ErrSignalExpired we can detect already-published duplicates.
		if normalized.Fingerprint != "" {
			if existingID, ok := s.fingerprintIndex[normalized.Fingerprint]; ok {
				return cloneSignal(s.signals[existingID]), true, nil
			}
		}
		return nil, false, err
	}

	if existingID, ok := s.fingerprintIndex[normalized.Fingerprint]; ok {
		return cloneSignal(s.signals[existingID]), true, nil
	}

	signal := normalized
	if err := s.appendEvent(storeEvent{
		Type:      "signal_published",
		Timestamp: now.UTC(),
		Signal:    cloneSignalPtr(&signal),
	}); err != nil {
		return nil, false, err
	}

	s.signals[signal.ID] = &signal
	s.orderedSignalIDs = append(s.orderedSignalIDs, signal.ID)
	s.fingerprintIndex[signal.Fingerprint] = signal.ID

	return cloneSignal(&signal), false, nil
}

func (s *FileStore) PollLatest(filters model.PollFilters, now time.Time) (*model.Signal, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()

	maxAge := filters.MaxAge
	if maxAge <= 0 || maxAge > s.maxSignalAge {
		maxAge = s.maxSignalAge
	}

	cutoff := now.UTC().Add(-maxAge)

	for index := len(s.orderedSignalIDs) - 1; index >= 0; index-- {
		signal := s.signals[s.orderedSignalIDs[index]]
		if signal == nil {
			continue
		}
		if filters.RequireActive && signal.Status != model.SignalStatusActive {
			continue
		}
		if signal.ExpiresAt.Before(now.UTC()) {
			continue
		}
		// Age is measured from publication, not signal_time: H1 signals carry
		// signal_time = H1 bar close which predates publication.
		if signal.PublishedAt.Before(cutoff) {
			continue
		}
		if filters.Symbol != "" && !strings.EqualFold(signal.Symbol, filters.Symbol) {
			continue
		}
		if filters.Timeframe != "" && !strings.EqualFold(signal.Timeframe, filters.Timeframe) {
			continue
		}
		if filters.StrategyID != "" && !strings.EqualFold(signal.StrategyID, filters.StrategyID) {
			continue
		}
		if filters.Source != "" && !strings.EqualFold(signal.Source, filters.Source) {
			continue
		}
		if filters.Direction != "" && signal.Direction != filters.Direction {
			continue
		}
		if filters.ConsumerID != "" && s.isAcknowledged(signal.ID, filters.ConsumerID) {
			continue
		}

		return cloneSignal(signal), nil
	}

	return nil, nil
}

func (s *FileStore) Acknowledge(req model.AcknowledgeSignalRequest, now time.Time) (*model.Acknowledgement, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	signal, ok := s.signals[req.SignalID]
	if !ok {
		return nil, ErrSignalNotFound
	}

	if _, ok := s.ackIndex[signal.ID]; !ok {
		s.ackIndex[signal.ID] = make(map[string]model.Acknowledgement)
	}

	if ack, ok := s.ackIndex[signal.ID][req.ConsumerID]; ok {
		cloned := ack
		return &cloned, nil
	}

	ack := model.Acknowledgement{
		SignalID:    req.SignalID,
		ConsumerID:  strings.TrimSpace(req.ConsumerID),
		OrderTicket: strings.TrimSpace(req.OrderTicket),
		Note:        strings.TrimSpace(req.Note),
		AckedAt:     now.UTC(),
	}

	if err := s.appendEvent(storeEvent{
		Type:      "signal_acknowledged",
		Timestamp: now.UTC(),
		Ack:       &ack,
	}); err != nil {
		return nil, err
	}

	s.ackIndex[signal.ID][ack.ConsumerID] = ack
	signal.AcknowledgedBy = append(signal.AcknowledgedBy, ack)

	// Record the acknowledging EA's version so the API knows which build is
	// live even if position syncs are sparse (best-effort, not persisted).
	if version := strings.TrimSpace(req.EAVersion); version != "" {
		if existing, ok := s.consumerBalance[ack.ConsumerID]; ok && existing.EAVersion != version {
			existing.EAVersion = version
			existing.UpdatedAt = now.UTC()
			s.consumerBalance[ack.ConsumerID] = existing
		}
	}

	// Flip status to CONSUMED the first time any consumer acknowledges, so
	// the signal_history view reflects that the signal was actually
	// executed (not just expired unused). Don't override an explicit
	// EXPIRED/CANCELLED — preserves the "expired before any ack arrived"
	// race.
	if signal.Status == model.SignalStatusActive {
		signal.Status = model.SignalStatusConsumed
		if err := s.appendEvent(storeEvent{
			Type:      "signal_status_changed",
			Timestamp: now.UTC(),
			StatusChange: &statusChangeEvent{
				SignalID: signal.ID,
				From:     model.SignalStatusActive,
				To:       model.SignalStatusConsumed,
			},
		}); err != nil {
			return nil, err
		}
	}

	cloned := ack
	return &cloned, nil
}

func (s *FileStore) Cancel(req model.CancelSignalRequest, now time.Time) (*model.Signal, error) {
	s.mu.Lock()
	defer s.mu.Unlock()

	signal, ok := s.signals[req.SignalID]
	if !ok {
		return nil, ErrSignalNotFound
	}

	if signal.Status == model.SignalStatusCancelled {
		return cloneSignal(signal), nil
	}

	// Do not downgrade a CONSUMED (executed) signal. Once a signal has been
	// acknowledged and executed, it is permanently recorded as consumed.
	// VAL-API-037: Cancel does not resurrect or downgrade a CONSUMED signal.
	if signal.Status == model.SignalStatusConsumed {
		return cloneSignal(signal), nil
	}

	cancelReason := strings.TrimSpace(req.Reason)
	cancelledAt := now.UTC()

	if err := s.appendEvent(storeEvent{
		Type:      "signal_cancelled",
		Timestamp: cancelledAt,
		Cancel: &cancelSignalEventRecord{
			SignalID: signal.ID,
			Reason:   cancelReason,
			At:       cancelledAt,
		},
	}); err != nil {
		return nil, err
	}

	signal.Status = model.SignalStatusCancelled
	signal.CancelReason = cancelReason
	signal.CancelledAt = &cancelledAt

	return cloneSignal(signal), nil
}

func (s *FileStore) Get(id string) (*model.Signal, error) {
	s.mu.RLock()
	defer s.mu.RUnlock()

	signal, ok := s.signals[id]
	if !ok {
		return nil, ErrSignalNotFound
	}

	return s.cloneSignalForRead(signal, time.Now().UTC()), nil
}

func (s *FileStore) List(filters model.HistoryFilters) []model.Signal {
	s.mu.RLock()
	defer s.mu.RUnlock()

	limit := filters.Limit
	if limit <= 0 {
		limit = 50
	}
	now := time.Now().UTC()

	results := make([]model.Signal, 0, limit)

	for index := len(s.orderedSignalIDs) - 1; index >= 0 && len(results) < limit; index-- {
		signal := s.signals[s.orderedSignalIDs[index]]
		if signal == nil {
			continue
		}
		if filters.Symbol != "" && !strings.EqualFold(signal.Symbol, filters.Symbol) {
			continue
		}
		if filters.Timeframe != "" && !strings.EqualFold(signal.Timeframe, filters.Timeframe) {
			continue
		}
		if filters.StrategyID != "" && !strings.EqualFold(signal.StrategyID, filters.StrategyID) {
			continue
		}
		if filters.Source != "" && !strings.EqualFold(signal.Source, filters.Source) {
			continue
		}
		if filters.Direction != "" && signal.Direction != filters.Direction {
			continue
		}

		effectiveStatus := s.effectiveStatus(signal, now)
		if filters.Status != "" && effectiveStatus != filters.Status {
			continue
		}

		results = append(results, *s.cloneSignalForRead(signal, now))
	}

	return results
}

func (s *FileStore) Stats() map[string]any {
	s.mu.RLock()
	defer s.mu.RUnlock()

	activeSignals := 0
	expiredSignals := 0
	cancelledSignals := 0
	now := time.Now().UTC()
	for _, signal := range s.signals {
		switch s.effectiveStatus(signal, now) {
		case model.SignalStatusExpired:
			expiredSignals++
		case model.SignalStatusCancelled:
			cancelledSignals++
		default:
			activeSignals++
		}
	}

	totalBars := 0
	for _, barMap := range s.barsBySeries {
		totalBars += len(barMap)
	}

	return map[string]any{
		"signals_total":      len(s.signals),
		"signals_active":     activeSignals,
		"signals_expired":    expiredSignals,
		"signals_cancelled":  cancelledSignals,
		"bars_total":         totalBars,
		"series_total":       len(s.barsBySeries),
		"bar_retention_bars": barRetentionBars,
		"logs_total":         len(s.logEntries),
		"log_retention":      logRetention.String(),
		"data_file":          s.dataFile,
		"default_signal_ttl": s.defaultSignalTTL.String(),
		"max_signal_age":     s.maxSignalAge.String(),
	}
}

func (s *FileStore) IngestLogs(req model.IngestLogsRequest, now time.Time) (int, error) {
	source := strings.TrimSpace(req.Source)
	eaID := strings.TrimSpace(req.EaID)
	if source == "" {
		return 0, errors.New("source is required")
	}
	if len(req.Entries) == 0 {
		return 0, errors.New("entries must contain at least one item")
	}
	if len(req.Entries) > 500 {
		return 0, errors.New("entries must not exceed 500 items per request")
	}

	// Validate all levels before inserting any entry (batch atomicity:
	// one invalid level rejects the entire batch — no partial commit).
	// An empty/omitted level defaults to INFO; a present but invalid
	// level is rejected (H6f: store layer must not silently coerce).
	for _, input := range req.Entries {
		raw := strings.TrimSpace(string(input.Level))
		if raw == "" {
			continue // omitted is fine, defaults to INFO below
		}
		lvl := model.LogLevel(strings.ToUpper(raw))
		if lvl != model.LogLevelInfo && lvl != model.LogLevelWarn && lvl != model.LogLevelError && lvl != model.LogLevelDebug {
			return 0, fmt.Errorf("invalid log level: %q (must be INFO, WARN, ERROR or DEBUG)", raw)
		}
	}

	s.mu.Lock()
	defer s.mu.Unlock()

	inserted := 0
	for _, input := range req.Entries {
		msg := strings.TrimSpace(input.Message)
		if msg == "" {
			continue
		}
		if len(msg) > 2000 {
			msg = msg[:2000]
		}
		lvl := model.LogLevel(strings.ToUpper(strings.TrimSpace(string(input.Level))))
		if lvl == "" {
			lvl = model.LogLevelInfo
		}
		loggedAt := input.LoggedAt.UTC()
		if loggedAt.IsZero() {
			loggedAt = now.UTC()
		}

		entry := &model.LogEntry{
			ID:         buildLogID(now),
			Source:     source,
			EaID:       eaID,
			EAVersion:  strings.TrimSpace(req.EAVersion),
			Level:      lvl,
			Message:    msg,
			LoggedAt:   loggedAt,
			ReceivedAt: now.UTC(),
		}
		if err := s.appendEvent(storeEvent{
			Type:      "log_entry",
			Timestamp: now.UTC(),
			Log:       entry,
		}); err != nil {
			return inserted, err
		}
		s.logEntries = append(s.logEntries, entry)
		inserted++
	}

	return inserted, nil
}

func (s *FileStore) QueryLogs(filters model.LogFilters, now time.Time) []model.LogEntry {
	s.mu.RLock()
	defer s.mu.RUnlock()

	limit := filters.Limit
	if limit <= 0 || limit > maxLogQueryLimit {
		limit = maxLogQueryLimit
	}

	cutoff := now.UTC().Add(-logRetention)

	results := make([]model.LogEntry, 0, limit)
	for i := len(s.logEntries) - 1; i >= 0 && len(results) < limit; i-- {
		e := s.logEntries[i]
		if e.ReceivedAt.Before(cutoff) {
			break
		}
		if filters.Source != "" && !strings.EqualFold(e.Source, filters.Source) {
			continue
		}
		if filters.EaID != "" && !strings.EqualFold(e.EaID, filters.EaID) {
			continue
		}
		if filters.Level != "" && e.Level != filters.Level {
			continue
		}
		if !filters.Since.IsZero() && !e.LoggedAt.After(filters.Since) {
			continue
		}
		results = append(results, *e)
	}

	return results
}

func (s *FileStore) normalizePublishRequest(req model.PublishSignalRequest, now time.Time) (model.Signal, error) {
	req.StrategyID = strings.TrimSpace(req.StrategyID)
	req.Source = strings.TrimSpace(req.Source)
	req.Action = model.SignalAction(strings.ToUpper(strings.TrimSpace(string(req.Action))))
	req.Symbol = strings.ToUpper(strings.TrimSpace(req.Symbol))
	req.Timeframe = strings.ToUpper(strings.TrimSpace(req.Timeframe))
	req.Direction = model.Direction(strings.ToUpper(strings.TrimSpace(string(req.Direction))))

	if req.StrategyID == "" {
		return model.Signal{}, errors.New("strategy_id is required")
	}
	if req.Source == "" {
		req.Source = "mt4-publisher"
	}
	if req.Action == "" {
		req.Action = model.SignalActionOpen
	}
	if req.Action != model.SignalActionOpen && req.Action != model.SignalActionClose {
		return model.Signal{}, errors.New("action must be OPEN or CLOSE")
	}
	if req.Symbol == "" {
		return model.Signal{}, errors.New("symbol is required")
	}
	if req.Timeframe == "" {
		return model.Signal{}, errors.New("timeframe is required")
	}
	if req.SignalTime.IsZero() {
		return model.Signal{}, errors.New("signal_time is required")
	}
	if req.ZoneLow != nil && req.ZoneHigh != nil && *req.ZoneLow >= *req.ZoneHigh {
		return model.Signal{}, errors.New("zone_low must be lower than zone_high")
	}
	if req.Strength != nil && *req.Strength < 0 {
		return model.Signal{}, errors.New("strength must be zero or greater")
	}

	switch req.Action {
	case model.SignalActionOpen:
		if req.Direction != model.DirectionLong && req.Direction != model.DirectionShort {
			return model.Signal{}, errors.New("direction must be LONG or SHORT")
		}
		if req.EntryPrice == nil {
			return model.Signal{}, errors.New("entry_price is required")
		}
		if req.StopLoss == nil {
			return model.Signal{}, errors.New("stop_loss is required")
		}
		if *req.EntryPrice <= 0 {
			return model.Signal{}, errors.New("entry_price must be greater than zero")
		}
		if *req.StopLoss <= 0 {
			return model.Signal{}, errors.New("stop_loss must be greater than zero")
		}
		if req.TakeProfit != nil && *req.TakeProfit <= 0 {
			return model.Signal{}, errors.New("take_profit must be greater than zero")
		}
	case model.SignalActionClose:
		if req.Direction != "" && req.Direction != model.DirectionLong && req.Direction != model.DirectionShort {
			return model.Signal{}, errors.New("direction must be LONG or SHORT when provided")
		}
	}

	signalTime := req.SignalTime.UTC()

	if req.Action == model.SignalActionOpen {
		switch req.Direction {
		case model.DirectionLong:
			if *req.StopLoss >= *req.EntryPrice {
				return model.Signal{}, errors.New("for LONG signals stop_loss must be below entry_price")
			}
			if req.TakeProfit != nil && *req.TakeProfit <= *req.EntryPrice {
				return model.Signal{}, errors.New("for LONG signals take_profit must be above entry_price")
			}
		case model.DirectionShort:
			if *req.StopLoss <= *req.EntryPrice {
				return model.Signal{}, errors.New("for SHORT signals stop_loss must be above entry_price")
			}
			if req.TakeProfit != nil && *req.TakeProfit >= *req.EntryPrice {
				return model.Signal{}, errors.New("for SHORT signals take_profit must be below entry_price")
			}
		}
	}

	// Compute fingerprint before expiry check so callers can detect duplicates
	// even for signals whose TTL has since expired.
	metadata := cloneMetadata(req.Metadata)
	fingerprint := strings.TrimSpace(req.IdempotencyKey)
	if fingerprint == "" {
		fingerprint = hashFingerprint(req)
	}

	// Too-old check runs AFTER fingerprint so stale re-generations of an
	// already-published signal dedup as duplicates instead of erroring.
	if signalTime.Before(now.UTC().Add(-s.maxSignalAge)) {
		return model.Signal{Fingerprint: fingerprint}, fmt.Errorf("%w: signal_time is older than max age (%s)", ErrSignalTooOld, s.maxSignalAge)
	}

	// TTL is measured from PUBLISH time, not signal_time. H1-strategy signals
	// carry signal_time = H1 bar close, which can be minutes to an hour before
	// the scan that generates them; a signal_time-based expiry would make them
	// born-expired and the EA would never see them.
	expiresAt := now.UTC().Add(s.defaultSignalTTL)
	if req.ExpiresAt != nil {
		expiresAt = req.ExpiresAt.UTC()
	}
	if !expiresAt.After(signalTime) {
		return model.Signal{Fingerprint: fingerprint}, errors.New("expires_at must be later than signal_time")
	}
	if !expiresAt.After(now.UTC()) {
		return model.Signal{Fingerprint: fingerprint}, fmt.Errorf("%w: expires_at is not later than now", ErrSignalExpired)
	}

	return model.Signal{
		ID:            buildSignalID(signalTime),
		Fingerprint:   fingerprint,
		StrategyID:    req.StrategyID,
		Source:        req.Source,
		Action:        req.Action,
		Symbol:        req.Symbol,
		Timeframe:     req.Timeframe,
		Direction:     req.Direction,
		SignalTime:    signalTime,
		PublishedAt:   now.UTC(),
		EntryPrice:    floatValue(req.EntryPrice),
		StopLoss:      floatValue(req.StopLoss),
		TakeProfit:    cloneFloatPtr(req.TakeProfit),
		ZoneLow:       cloneFloatPtr(req.ZoneLow),
		ZoneHigh:      cloneFloatPtr(req.ZoneHigh),
		Strength:      cloneIntPtr(req.Strength),
		SuggestedLots: cloneFloatPtr(req.SuggestedLots),
		ExpiresAt:     expiresAt,
		Status:        model.SignalStatusActive,
		Quarantine:    req.Quarantine,
		Metadata:      metadata,
	}, nil
}

func (s *FileStore) isAcknowledged(signalID, consumerID string) bool {
	acknowledgementsByConsumer, ok := s.ackIndex[signalID]
	if !ok {
		return false
	}
	_, ok = acknowledgementsByConsumer[consumerID]
	return ok
}

func (s *FileStore) effectiveStatus(signal *model.Signal, now time.Time) model.SignalStatus {
	if signal == nil {
		return ""
	}
	// Terminal statuses (CONSUMED, CANCELLED) are sticky: once an EA has
	// acknowledged the signal (or an operator cancelled it), the read view
	// must reflect that fact even if the TTL has since elapsed.
	if signal.Status == model.SignalStatusCancelled || signal.Status == model.SignalStatusConsumed {
		return signal.Status
	}
	if !signal.ExpiresAt.After(now.UTC()) {
		return model.SignalStatusExpired
	}
	return model.SignalStatusActive
}

func (s *FileStore) cloneSignalForRead(signal *model.Signal, now time.Time) *model.Signal {
	cloned := cloneSignal(signal)
	if cloned == nil {
		return nil
	}
	cloned.Status = s.effectiveStatus(signal, now)
	return cloned
}

func (s *FileStore) load() error {
	file, err := os.OpenFile(s.dataFile, os.O_RDONLY|os.O_CREATE, 0o644)
	if err != nil {
		return fmt.Errorf("open data file: %w", err)
	}
	defer file.Close()

	scanner := bufio.NewScanner(file)
	scanner.Buffer(make([]byte, 0, 64*1024), 1024*1024)

	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if line == "" {
			continue
		}

		var event storeEvent
		if err := json.Unmarshal([]byte(line), &event); err != nil {
			return fmt.Errorf("decode event: %w", err)
		}
		s.applyEvent(event)
	}

	if err := scanner.Err(); err != nil {
		return fmt.Errorf("scan data file: %w", err)
	}

	return nil
}

func (s *FileStore) applyEvent(event storeEvent) {
	switch event.Type {
	case "bar_upserted":
		if event.Bar == nil {
			return
		}
		s.upsertBarInMemory(*event.Bar)
	case "signal_published":
		if event.Signal == nil {
			return
		}
		signal := cloneSignalPtr(event.Signal)
		s.signals[signal.ID] = signal
		s.orderedSignalIDs = append(s.orderedSignalIDs, signal.ID)
		s.fingerprintIndex[signal.Fingerprint] = signal.ID
	case "signal_acknowledged":
		if event.Ack == nil {
			return
		}
		signal := s.signals[event.Ack.SignalID]
		if signal == nil {
			return
		}
		if _, ok := s.ackIndex[signal.ID]; !ok {
			s.ackIndex[signal.ID] = make(map[string]model.Acknowledgement)
		}
		if _, ok := s.ackIndex[signal.ID][event.Ack.ConsumerID]; ok {
			return
		}
		ack := *event.Ack
		s.ackIndex[signal.ID][ack.ConsumerID] = ack
		signal.AcknowledgedBy = append(signal.AcknowledgedBy, ack)
	case "signal_cancelled":
		if event.Cancel == nil {
			return
		}
		signal := s.signals[event.Cancel.SignalID]
		if signal == nil {
			return
		}
		signal.Status = model.SignalStatusCancelled
		signal.CancelReason = event.Cancel.Reason
		cancelledAt := event.Cancel.At.UTC()
		signal.CancelledAt = &cancelledAt
	case "signal_status_changed":
		if event.StatusChange == nil {
			return
		}
		signal := s.signals[event.StatusChange.SignalID]
		if signal == nil {
			return
		}
		// Only honour the forward transition. The replay applies events in
		// file order; an old ACTIVE->CONSUMED event must not clobber a
		// later EXPIRED that already landed in memory.
		if signal.Status == event.StatusChange.From {
			signal.Status = event.StatusChange.To
		}
	case "log_entry":
		if event.Log == nil {
			return
		}
		if !event.Log.ReceivedAt.IsZero() && time.Since(event.Log.ReceivedAt) > logRetention {
			return
		}
		entry := *event.Log
		s.logEntries = append(s.logEntries, &entry)
	case "position_upserted":
		if event.Position == nil {
			return
		}
		key := event.Position.ConsumerID + ":" + event.Position.Ticket
		s.upsertPositionInMemory(*event.Position, key)
	case "symbol_spec":
		if event.SymbolSpec == nil {
			return
		}
		s.symbolSpecs[strings.ToUpper(strings.TrimSpace(event.SymbolSpec.Symbol))] = *event.SymbolSpec
	case "exec_command":
		if event.ExecCommand == nil || strings.TrimSpace(event.ExecCommand.ID) == "" {
			return
		}
		cmd := cloneExecCommand(*event.ExecCommand)
		if _, ok := s.execCommands[cmd.ID]; !ok {
			s.orderedExecIDs = append(s.orderedExecIDs, cmd.ID)
		}
		s.execCommands[cmd.ID] = &cmd
	case "consumer_balance":
		if event.ConsumerBalance == nil {
			return
		}
		// Only overwrite if the persisted value is newer than what we have.
		// Compaction can rewrite events out of order, so a strict newer-than
		// check would lose data — we keep the latest seen value overall.
		cb := event.ConsumerBalance
		s.consumerBalance[strings.TrimSpace(cb.ConsumerID)] = consumerAccount{
			Balance:   cb.Balance,
			Equity:    cb.Equity,
			EAVersion: cb.EAVersion,
			UpdatedAt: cb.UpdatedAt.UTC(),
		}
	}
}

func (s *FileStore) upsertBarInMemory(bar model.Bar) {
	if normalizedOpenTime, err := normalizeBarOpenTime(bar.OpenTime, bar.Timeframe); err == nil {
		bar.OpenTime = normalizedOpenTime
	} else {
		bar.OpenTime = bar.OpenTime.UTC()
	}

	seriesKey := buildSeriesKey(bar.FeedID, bar.Symbol, bar.Timeframe)
	if _, ok := s.barsBySeries[seriesKey]; !ok {
		s.barsBySeries[seriesKey] = make(map[int64]model.Bar)
	}
	openUnix := bar.OpenTime.UTC().Unix()
	if _, exists := s.barsBySeries[seriesKey][openUnix]; !exists {
		s.orderedBarTimes[seriesKey] = insertOrderedTime(s.orderedBarTimes[seriesKey], openUnix)
	}
	s.barsBySeries[seriesKey][openUnix] = cloneBar(bar)

	times := s.orderedBarTimes[seriesKey]
	if len(times) > barRetentionBars {
		oldest := times[0]
		delete(s.barsBySeries[seriesKey], oldest)
		s.orderedBarTimes[seriesKey] = times[1:]
	}
}

func (s *FileStore) appendEvent(event storeEvent) error {
	file, err := os.OpenFile(s.dataFile, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644)
	if err != nil {
		return fmt.Errorf("open data file for append: %w", err)
	}
	defer file.Close()

	payload, err := json.Marshal(event)
	if err != nil {
		return fmt.Errorf("marshal event: %w", err)
	}

	if _, err := file.Write(append(payload, '\n')); err != nil {
		return fmt.Errorf("write event: %w", err)
	}

	return nil
}

func normalizeBars(req model.IngestBarsRequest) ([]model.Bar, error) {
	strategyID := strings.TrimSpace(req.StrategyID)
	if strategyID == "" {
		return nil, errors.New("strategy_id is required")
	}
	normalizedSymbol := strings.ToUpper(strings.TrimSpace(req.Symbol))
	normalizedTimeframe := strings.ToUpper(strings.TrimSpace(req.Timeframe))
	normalizedFeedID := strings.TrimSpace(req.FeedID)
	normalizedCollectorID := strings.TrimSpace(req.CollectorID)

	if normalizedSymbol == "" {
		return nil, errors.New("symbol is required")
	}
	if normalizedTimeframe == "" {
		return nil, errors.New("timeframe is required")
	}
	if req.PointSize <= 0 {
		return nil, errors.New("point_size must be greater than zero")
	}
	if len(req.Bars) == 0 {
		return nil, errors.New("bars must contain at least one item")
	}

	bars := make([]model.Bar, 0, len(req.Bars))
	for _, inputBar := range req.Bars {
		bar := inputBar
		bar.FeedID = normalizedFeedID
		bar.CollectorID = normalizedCollectorID
		bar.Symbol = normalizedSymbol
		bar.Timeframe = normalizedTimeframe
		if bar.PointSize <= 0 {
			bar.PointSize = req.PointSize
		}
		if bar.Digits == 0 {
			bar.Digits = req.Digits
		}
		if bar.Spread <= 0 {
			bar.Spread = req.Spread
		}
		if bar.Metadata == nil && len(req.Metadata) > 0 {
			bar.Metadata = cloneMetadata(req.Metadata)
		} else if len(req.Metadata) > 0 {
			mergedMetadata := cloneMetadata(req.Metadata)
			for key, value := range inputBar.Metadata {
				mergedMetadata[key] = value
			}
			bar.Metadata = mergedMetadata
		}

		if bar.OpenTime.IsZero() {
			return nil, errors.New("bar open_time is required")
		}

		// Reject NaN and Infinity in price fields — corrupt data is worse than no data.
		if !isValidFloat64(bar.Open) || !isValidFloat64(bar.High) || !isValidFloat64(bar.Low) || !isValidFloat64(bar.Close) {
			return nil, errors.New("bar prices must be finite (NaN/Infinity rejected)")
		}
		if bar.Open <= 0 || bar.High <= 0 || bar.Low <= 0 || bar.Close <= 0 {
			return nil, errors.New("bar prices must be greater than zero")
		}
		if bar.Low > bar.High {
			return nil, errors.New("bar low cannot be greater than high")
		}
		if bar.Open < bar.Low || bar.Open > bar.High || bar.Close < bar.Low || bar.Close > bar.High {
			return nil, errors.New("bar open/close must stay within low/high")
		}
		if !isValidFloat64(bar.Spread) {
			return nil, errors.New("bar spread must be finite (NaN/Infinity rejected)")
		}
		if !isValidFloat64(bar.PointSize) {
			return nil, errors.New("bar point_size must be finite (NaN/Infinity rejected)")
		}

		// Reject bars with open_time too far in the future (clock drift protection).
		if bar.OpenTime.After(time.Now().UTC().Add(maxFutureBarOffset)) {
			return nil, fmt.Errorf("bar open_time is too far in the future (max offset %s)", maxFutureBarOffset)
		}

		normalizedOpenTime, err := normalizeBarOpenTime(bar.OpenTime, normalizedTimeframe)
		if err != nil {
			return nil, err
		}
		bar.OpenTime = normalizedOpenTime
		bars = append(bars, bar)
	}

	sort.Slice(bars, func(i, j int) bool {
		return bars[i].OpenTime.Before(bars[j].OpenTime)
	})

	return bars, nil
}

func normalizeBarOpenTime(openTime time.Time, timeframe string) (time.Time, error) {
	if openTime.IsZero() {
		return time.Time{}, errors.New("bar open_time is required")
	}

	duration, err := timeframeToDuration(timeframe)
	if err != nil {
		return time.Time{}, err
	}

	return openTime.UTC().Truncate(duration), nil
}

func timeframeToDuration(timeframe string) (time.Duration, error) {
	timeframe = strings.ToUpper(strings.TrimSpace(timeframe))
	switch {
	case strings.HasPrefix(timeframe, "M"):
		value, err := strconv.Atoi(strings.TrimPrefix(timeframe, "M"))
		if err != nil || value <= 0 {
			return 0, fmt.Errorf("unsupported timeframe %q", timeframe)
		}
		return time.Duration(value) * time.Minute, nil
	case strings.HasPrefix(timeframe, "H"):
		value, err := strconv.Atoi(strings.TrimPrefix(timeframe, "H"))
		if err != nil || value <= 0 {
			return 0, fmt.Errorf("unsupported timeframe %q", timeframe)
		}
		return time.Duration(value) * time.Hour, nil
	case timeframe == "D1":
		return 24 * time.Hour, nil
	default:
		return 0, fmt.Errorf("unsupported timeframe %q", timeframe)
	}
}

func buildSeriesKey(feedID, symbol, timeframe string) string {
	_ = strings.TrimSpace(feedID)
	return strings.ToUpper(strings.TrimSpace(symbol)) + "|" + strings.ToUpper(strings.TrimSpace(timeframe))
}

func insertOrderedTime(values []int64, target int64) []int64 {
	index := sort.Search(len(values), func(i int) bool {
		return values[i] >= target
	})
	if index < len(values) && values[index] == target {
		return values
	}

	values = append(values, 0)
	copy(values[index+1:], values[index:])
	values[index] = target
	return values
}

func barsEqual(left, right model.Bar) bool {
	return left.FeedID == right.FeedID &&
		left.CollectorID == right.CollectorID &&
		left.Symbol == right.Symbol &&
		left.Timeframe == right.Timeframe &&
		left.PointSize == right.PointSize &&
		left.Digits == right.Digits &&
		left.Spread == right.Spread &&
		left.OpenTime.Equal(right.OpenTime) &&
		left.Open == right.Open &&
		left.High == right.High &&
		left.Low == right.Low &&
		left.Close == right.Close &&
		left.Volume == right.Volume &&
		metadataEqual(left.Metadata, right.Metadata)
}

func metadataEqual(left, right map[string]string) bool {
	if len(left) != len(right) {
		return false
	}
	for key, value := range left {
		if right[key] != value {
			return false
		}
	}
	return true
}

func hashFingerprint(req model.PublishSignalRequest) string {
	sum := sha256.Sum256([]byte(fmt.Sprintf(
		"%s|%s|%s|%s|%s|%s|%s|%.8f|%.8f|%s|%s|%s",
		strings.TrimSpace(req.StrategyID),
		strings.TrimSpace(req.Source),
		strings.ToUpper(strings.TrimSpace(string(req.Action))),
		strings.ToUpper(strings.TrimSpace(req.Symbol)),
		strings.ToUpper(strings.TrimSpace(req.Timeframe)),
		strings.ToUpper(strings.TrimSpace(string(req.Direction))),
		req.SignalTime.UTC().Format(time.RFC3339Nano),
		floatValue(req.EntryPrice),
		floatValue(req.StopLoss),
		floatString(req.TakeProfit),
		floatString(req.ZoneLow),
		floatString(req.ZoneHigh),
	)))
	return hex.EncodeToString(sum[:])
}

func buildLogID(receivedAt time.Time) string {
	sum := sha256.Sum256([]byte(fmt.Sprintf("%s|%d", receivedAt.UTC().Format(time.RFC3339Nano), time.Now().UnixNano())))
	return "log_" + receivedAt.UTC().Format("20060102T150405") + "_" + hex.EncodeToString(sum[:4])
}

func buildSignalID(signalTime time.Time) string {
	sum := sha256.Sum256([]byte(fmt.Sprintf("%s|%d", signalTime.UTC().Format(time.RFC3339Nano), time.Now().UnixNano())))
	return "sig_" + signalTime.UTC().Format("20060102T150405") + "_" + hex.EncodeToString(sum[:6])
}

func cloneSignal(signal *model.Signal) *model.Signal {
	if signal == nil {
		return nil
	}
	return cloneSignalPtr(signal)
}

func cloneSignalPtr(signal *model.Signal) *model.Signal {
	cloned := *signal
	cloned.TakeProfit = cloneFloatPtr(signal.TakeProfit)
	cloned.ZoneLow = cloneFloatPtr(signal.ZoneLow)
	cloned.ZoneHigh = cloneFloatPtr(signal.ZoneHigh)
	cloned.Strength = cloneIntPtr(signal.Strength)
	cloned.SuggestedLots = cloneFloatPtr(signal.SuggestedLots)
	cloned.Metadata = cloneMetadata(signal.Metadata)
	if signal.CancelledAt != nil {
		cancelledAt := signal.CancelledAt.UTC()
		cloned.CancelledAt = &cancelledAt
	}
	if len(signal.AcknowledgedBy) > 0 {
		cloned.AcknowledgedBy = make([]model.Acknowledgement, len(signal.AcknowledgedBy))
		copy(cloned.AcknowledgedBy, signal.AcknowledgedBy)
	}
	return &cloned
}

func cloneBarPtr(bar *model.Bar) *model.Bar {
	if bar == nil {
		return nil
	}
	cloned := cloneBar(*bar)
	return &cloned
}

func clonePositionPtr(pos *model.Position) *model.Position {
	if pos == nil {
		return nil
	}
	cloned := clonePosition(*pos)
	return &cloned
}

func clonePosition(pos model.Position) model.Position {
	cloned := pos
	if pos.CloseTime != nil {
		t := pos.CloseTime.UTC()
		cloned.CloseTime = &t
	}
	if pos.ClosePrice != nil {
		p := *pos.ClosePrice
		cloned.ClosePrice = &p
	}
	return cloned
}

func cloneBar(bar model.Bar) model.Bar {
	cloned := bar
	cloned.Metadata = cloneMetadata(bar.Metadata)
	return cloned
}

func cloneMetadata(metadata map[string]string) map[string]string {
	if len(metadata) == 0 {
		return nil
	}
	cloned := make(map[string]string, len(metadata))
	for key, value := range metadata {
		cloned[key] = value
	}
	return cloned
}

func cloneExecCommand(cmd model.ExecCommand) model.ExecCommand {
	cloned := cmd
	cloned.Lots = cloneFloatPtr(cmd.Lots)
	cloned.StopLoss = cloneFloatPtr(cmd.StopLoss)
	cloned.TakeProfit = cloneFloatPtr(cmd.TakeProfit)
	cloned.CreatedAt = cmd.CreatedAt.UTC()
	cloned.ExpiresAt = cmd.ExpiresAt.UTC()
	if cmd.DeliveredAt != nil {
		t := cmd.DeliveredAt.UTC()
		cloned.DeliveredAt = &t
	}
	if cmd.Result != nil {
		r := *cmd.Result
		r.At = cmd.Result.At.UTC()
		cloned.Result = &r
	}
	return cloned
}

func cloneFloatPtr(value *float64) *float64 {
	if value == nil {
		return nil
	}
	cloned := *value
	return &cloned
}

func cloneIntPtr(value *int) *int {
	if value == nil {
		return nil
	}
	cloned := *value
	return &cloned
}

func floatValue(value *float64) float64 {
	if value == nil {
		return 0
	}
	return *value
}

func floatString(value *float64) string {
	if value == nil {
		return ""
	}
	return fmt.Sprintf("%.8f", *value)
}

// isValidFloat64 returns false for NaN and ±Infinity.
func isValidFloat64(v float64) bool {
	return !math.IsNaN(v) && !math.IsInf(v, 0)
}

// pruneAllBarSeries trims every bar series in memory to barRetentionBars.
// Called once after load() to handle historical bars that pre-date the retention limit.
func (s *FileStore) pruneAllBarSeries() {
	for seriesKey, times := range s.orderedBarTimes {
		if len(times) <= barRetentionBars {
			continue
		}
		drop := times[:len(times)-barRetentionBars]
		for _, t := range drop {
			delete(s.barsBySeries[seriesKey], t)
		}
		s.orderedBarTimes[seriesKey] = times[len(times)-barRetentionBars:]
	}
}

// compact rewrites the data file to contain only the current in-memory state.
// This bounds the file size after pruneAllBarSeries has trimmed bars to retention.
func (s *FileStore) compact() error {
	tmpPath := s.dataFile + ".tmp"

	f, err := os.OpenFile(tmpPath, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o644)
	if err != nil {
		return fmt.Errorf("open compact temp file: %w", err)
	}

	w := bufio.NewWriterSize(f, 64*1024)
	now := time.Now().UTC()

	writeEvent := func(event storeEvent) error {
		payload, merr := json.Marshal(event)
		if merr != nil {
			return merr
		}
		if _, werr := w.Write(payload); werr != nil {
			return werr
		}
		return w.WriteByte('\n')
	}

	seriesKeys := make([]string, 0, len(s.orderedBarTimes))
	for k := range s.orderedBarTimes {
		seriesKeys = append(seriesKeys, k)
	}
	sort.Strings(seriesKeys)

	for _, seriesKey := range seriesKeys {
		times := s.orderedBarTimes[seriesKey]
		barMap := s.barsBySeries[seriesKey]
		for _, t := range times {
			bar := barMap[t]
			barCopy := cloneBar(bar)
			if err := writeEvent(storeEvent{Type: "bar_upserted", Timestamp: now, Bar: &barCopy}); err != nil {
				f.Close()
				os.Remove(tmpPath)
				return fmt.Errorf("write bar: %w", err)
			}
		}
	}

	for _, id := range s.orderedSignalIDs {
		sig := s.signals[id]
		if sig == nil {
			continue
		}
		sigCopy := *sig
		sigCopy.AcknowledgedBy = nil
		if err := writeEvent(storeEvent{Type: "signal_published", Timestamp: sig.PublishedAt, Signal: &sigCopy}); err != nil {
			f.Close()
			os.Remove(tmpPath)
			return fmt.Errorf("write signal: %w", err)
		}
		ackKeys := make([]string, 0, len(s.ackIndex[id]))
		for k := range s.ackIndex[id] {
			ackKeys = append(ackKeys, k)
		}
		sort.Strings(ackKeys)
		for _, consumerID := range ackKeys {
			ack := s.ackIndex[id][consumerID]
			ackCopy := ack
			if err := writeEvent(storeEvent{Type: "signal_acknowledged", Timestamp: ack.AckedAt, Ack: &ackCopy}); err != nil {
				f.Close()
				os.Remove(tmpPath)
				return fmt.Errorf("write ack: %w", err)
			}
		}
		if sig.Status == model.SignalStatusCancelled && sig.CancelledAt != nil {
			if err := writeEvent(storeEvent{
				Type:      "signal_cancelled",
				Timestamp: *sig.CancelledAt,
				Cancel:    &cancelSignalEventRecord{SignalID: sig.ID, Reason: sig.CancelReason, At: *sig.CancelledAt},
			}); err != nil {
				f.Close()
				os.Remove(tmpPath)
				return fmt.Errorf("write cancel: %w", err)
			}
		}
	}

	posKeys := make([]string, 0, len(s.positions))
	for k := range s.positions {
		posKeys = append(posKeys, k)
	}
	sort.Strings(posKeys)
	for _, k := range posKeys {
		pos := s.positions[k]
		if pos == nil {
			continue
		}
		posCopy := *pos
		if err := writeEvent(storeEvent{Type: "position_upserted", Timestamp: now, Position: &posCopy}); err != nil {
			f.Close()
			os.Remove(tmpPath)
			return fmt.Errorf("write position: %w", err)
		}
	}

	logCutoff := now.Add(-logRetention)
	for _, entry := range s.logEntries {
		if entry == nil || (!entry.ReceivedAt.IsZero() && entry.ReceivedAt.Before(logCutoff)) {
			continue
		}
		entryCopy := *entry
		if err := writeEvent(storeEvent{Type: "log_entry", Timestamp: entry.ReceivedAt, Log: &entryCopy}); err != nil {
			f.Close()
			os.Remove(tmpPath)
			return fmt.Errorf("write log: %w", err)
		}
	}

	// Retained exec commands ride along so a pending market order or an
	// uncollected result survives compaction. Creation order is already the
	// slice order, which keeps replay deterministic.
	for _, id := range s.orderedExecIDs {
		cmd := s.execCommands[id]
		if cmd == nil {
			continue
		}
		cmdCopy := cloneExecCommand(*cmd)
		if err := writeEvent(storeEvent{Type: "exec_command", Timestamp: cmdCopy.CreatedAt, ExecCommand: &cmdCopy}); err != nil {
			f.Close()
			os.Remove(tmpPath)
			return fmt.Errorf("write exec command: %w", err)
		}
	}

	if err := w.Flush(); err != nil {
		f.Close()
		os.Remove(tmpPath)
		return fmt.Errorf("flush compact file: %w", err)
	}
	if err := f.Sync(); err != nil {
		f.Close()
		os.Remove(tmpPath)
		return fmt.Errorf("sync compact file: %w", err)
	}
	if err := f.Close(); err != nil {
		os.Remove(tmpPath)
		return fmt.Errorf("close compact file: %w", err)
	}
	if err := os.Rename(tmpPath, s.dataFile); err != nil {
		return fmt.Errorf("rename compact file: %w", err)
	}
	// 2026-06-14 fix: ensure the compacted file is owned by the running process
	// UID. On some PVC setups the existing data file is owned by a different UID
	// (e.g. root from an earlier deployment) and os.Rename preserves the
	// source's ownership, but the new tmp file's mode/ownership interaction
	// across bind mounts can leave the destination unwritable for the running
	// nonroot process. Best-effort chown; ignore errors on filesystems that
	// don't support it (e.g. some FUSE mounts).
	if err := os.Chown(s.dataFile, os.Getuid(), os.Getgid()); err != nil {
		fmt.Fprintf(os.Stderr, "signal-api: compact chown warning: %v\n", err)
	}
	return nil
}
