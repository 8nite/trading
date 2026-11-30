package model

import "time"

type Direction string

const (
	DirectionLong  Direction = "LONG"
	DirectionShort Direction = "SHORT"
)

type SignalStatus string

const (
	SignalStatusActive    SignalStatus = "ACTIVE"
	SignalStatusConsumed  SignalStatus = "CONSUMED"
	SignalStatusExpired   SignalStatus = "EXPIRED"
	SignalStatusCancelled SignalStatus = "CANCELLED"
)

type SignalAction string

const (
	SignalActionOpen  SignalAction = "OPEN"
	SignalActionClose SignalAction = "CLOSE"
)

// Bar represents a single OHLCV candle. All timestamps are expected in UTC.
// Fields are validated at ingest (NaN/Infinity/future-time rejected).
type Bar struct {
	FeedID      string            `json:"feed_id,omitempty"`
	CollectorID string            `json:"collector_id,omitempty"`
	Symbol      string            `json:"symbol,omitempty"`
	Timeframe   string            `json:"timeframe,omitempty"`
	PointSize   float64           `json:"point_size,omitempty"`
	Digits      int               `json:"digits,omitempty"`
	Spread      float64           `json:"spread,omitempty"`
	OpenTime    time.Time         `json:"open_time"`
	Open        float64           `json:"open"`
	High        float64           `json:"high"`
	Low         float64           `json:"low"`
	Close       float64           `json:"close"`
	Volume      int64             `json:"volume,omitempty"`
	Metadata    map[string]string `json:"metadata,omitempty"`
}

type IngestBarsRequest struct {
	StrategyID  string            `json:"strategy_id"`
	FeedID      string            `json:"feed_id,omitempty"`
	CollectorID string            `json:"collector_id,omitempty"`
	// EAVersion is the MQL4 #property version of the uploading EA.
	EAVersion string            `json:"ea_version,omitempty"`
	Symbol    string            `json:"symbol"`
	Timeframe string            `json:"timeframe"`
	PointSize float64           `json:"point_size"`
	Digits    int               `json:"digits,omitempty"`
	Spread    float64           `json:"spread,omitempty"`
	Bars      []Bar             `json:"bars"`
	Metadata  map[string]string `json:"metadata,omitempty"`
}

type PublishSignalRequest struct {
	IdempotencyKey string            `json:"idempotency_key,omitempty"`
	StrategyID     string            `json:"strategy_id"`
	Source         string            `json:"source,omitempty"`
	Action         SignalAction      `json:"action,omitempty"`
	Symbol         string            `json:"symbol"`
	Timeframe      string            `json:"timeframe"`
	Direction      Direction         `json:"direction"`
	SignalTime     time.Time         `json:"signal_time"`
	EntryPrice     *float64          `json:"entry_price"`
	StopLoss       *float64          `json:"stop_loss"`
	TakeProfit     *float64          `json:"take_profit,omitempty"`
	ZoneLow        *float64          `json:"zone_low,omitempty"`
	ZoneHigh       *float64          `json:"zone_high,omitempty"`
	Strength       *int              `json:"strength,omitempty"`
	ExpiresAt      *time.Time        `json:"expires_at,omitempty"`
	// SuggestedLots is the lot size the executor should use, computed by the
	// server based on the most recent consumer balance and the signal's stop
	// loss. Optional — the executor falls back to its configured `lots` when
	// this is nil or zero.
	SuggestedLots *float64           `json:"suggested_lots,omitempty"`
	// Quarantine tags the signal for the EA's quarantine lane: the executor
	// places it under the quarantine magic number (reduced size) instead of
	// the live magic, so losing-pattern flow stays analyzable without
	// blocking live entries. Set server-side from QUARANTINE_LANES.
	Quarantine     bool              `json:"quarantine,omitempty"`
	Metadata      map[string]string  `json:"metadata,omitempty"`
}

type Signal struct {
	ID             string            `json:"id"`
	Fingerprint    string            `json:"fingerprint"`
	StrategyID     string            `json:"strategy_id"`
	Source         string            `json:"source"`
	Action         SignalAction      `json:"action"`
	Symbol         string            `json:"symbol"`
	Timeframe      string            `json:"timeframe"`
	Direction      Direction         `json:"direction"`
	SignalTime     time.Time         `json:"signal_time"`
	PublishedAt    time.Time         `json:"published_at"`
	EntryPrice     float64           `json:"entry_price"`
	StopLoss       float64           `json:"stop_loss"`
	TakeProfit     *float64          `json:"take_profit,omitempty"`
	ZoneLow        *float64          `json:"zone_low,omitempty"`
	ZoneHigh       *float64          `json:"zone_high,omitempty"`
	Strength       *int              `json:"strength,omitempty"`
	ExpiresAt      time.Time         `json:"expires_at"`
	Status         SignalStatus      `json:"status"`
	CancelReason   string            `json:"cancel_reason,omitempty"`
	CancelledAt    *time.Time        `json:"cancelled_at,omitempty"`
	// SuggestedLots is the executor-facing lot size, computed by the server
	// at signal publication time using the latest consumer balance and
	// symbol contract specs. The executor uses it directly (no re-check)
	// unless it is nil/zero, in which case the EA's fixed `lots` is used.
	SuggestedLots  *float64          `json:"suggested_lots,omitempty"`
	// Quarantine mirrors the publish-request lane tag (see above). Served
	// on poll/history so the EA and dashboard can split live vs
	// quarantine flow without magic-number constants downstream.
	Quarantine     bool              `json:"quarantine,omitempty"`
	Metadata       map[string]string `json:"metadata,omitempty"`
	AcknowledgedBy []Acknowledgement `json:"acknowledged_by,omitempty"`
}

type AcknowledgeSignalRequest struct {
	SignalID   string `json:"signal_id"`
	ConsumerID string `json:"consumer_id"`
	// EAVersion is the MQL4 #property version of the acknowledging EA.
	EAVersion   string `json:"ea_version,omitempty"`
	OrderTicket string `json:"order_ticket,omitempty"`
	Note        string `json:"note,omitempty"`
}

type CancelSignalRequest struct {
	SignalID string `json:"signal_id"`
	Reason   string `json:"reason,omitempty"`
}

type Acknowledgement struct {
	SignalID    string    `json:"signal_id"`
	ConsumerID  string    `json:"consumer_id"`
	OrderTicket string    `json:"order_ticket,omitempty"`
	Note        string    `json:"note,omitempty"`
	AckedAt     time.Time `json:"acked_at"`
}

type PollFilters struct {
	ConsumerID    string
	Symbol        string
	Timeframe     string
	StrategyID    string
	Direction     Direction
	Source        string
	MaxAge        time.Duration
	RequireActive bool
}

type HistoryFilters struct {
	Symbol     string
	Timeframe  string
	StrategyID string
	Source     string
	Direction  Direction
	Status     SignalStatus
	Limit      int
}

type BarFilters struct {
	FeedID    string
	Symbol    string
	Timeframe string
	Limit     int
}

type LogLevel string

const (
	LogLevelInfo  LogLevel = "INFO"
	LogLevelWarn  LogLevel = "WARN"
	LogLevelError LogLevel = "ERROR"
	LogLevelDebug LogLevel = "DEBUG"
)

type LogEntry struct {
	ID         string    `json:"id"`
	Source     string    `json:"source"`
	EaID       string    `json:"ea_id,omitempty"`
	EAVersion  string    `json:"ea_version,omitempty"`
	Level      LogLevel  `json:"level"`
	Message    string    `json:"message"`
	LoggedAt   time.Time `json:"logged_at"`
	ReceivedAt time.Time `json:"received_at"`
}

type IngestLogsRequest struct {
	Source    string     `json:"source"`
	EaID      string     `json:"ea_id,omitempty"`
	EAVersion string     `json:"ea_version,omitempty"`
	Entries   []LogInput `json:"entries"`
}

type LogInput struct {
	Level    LogLevel  `json:"level"`
	Message  string    `json:"message"`
	LoggedAt time.Time `json:"logged_at"`
}

type LogFilters struct {
	Source string
	EaID   string
	Level  LogLevel
	Since  time.Time
	Limit  int
}

type PositionStatus string

const (
	PositionStatusOpen   PositionStatus = "OPEN"
	PositionStatusClosed PositionStatus = "CLOSED"
)

type Position struct {
	Ticket       string         `json:"ticket"`
	SignalID     string         `json:"signal_id,omitempty"`
	Symbol       string         `json:"symbol"`
	Direction    Direction      `json:"direction"`
	OpenTime     time.Time      `json:"open_time"`
	OpenPrice    float64        `json:"open_price"`
	CloseTime    *time.Time     `json:"close_time,omitempty"`
	ClosePrice   *float64       `json:"close_price,omitempty"`
	StopLoss     float64        `json:"stop_loss"`
	TakeProfit   float64        `json:"take_profit"`
	Lots         float64        `json:"lots"`
	Profit       float64        `json:"profit"`
	Commission   float64        `json:"commission"`
	Swap         float64        `json:"swap"`
	Status       PositionStatus `json:"status"`
	ConsumerID   string         `json:"consumer_id"`
	LastUpdateAt time.Time      `json:"last_update_at"`
	// Magic is the MT4 magic number the EA placed the order under
	// (live vs quarantine lane). Stored raw so MT4-side analysis can
	// filter by magic without server constants.
	Magic int `json:"magic,omitempty"`
	// Quarantine is derived server-side at sync time (magic ==
	// quarantine magic). Recomputed on every sync, so lane splits in
	// the dashboard never depend on downstream magic constants.
	Quarantine   bool           `json:"quarantine,omitempty"`
}

type SyncPositionsRequest struct {
	ConsumerID string     `json:"consumer_id"`
	// EAVersion is the MQL4 #property version of the syncing EA. Recorded
	// per consumer so the API can report which EA build is live.
	EAVersion string     `json:"ea_version,omitempty"`
	Positions []Position `json:"positions"`
	// Balance and Equity are the MT4 account values at the time of the sync.
	// They are optional — when zero, the server keeps whatever it last saw
	// for this consumer (no overwrite with zero). The latest non-zero value
	// per consumer is used to compute SuggestedLots on future signals.
	Balance *float64 `json:"balance,omitempty"`
	Equity  *float64 `json:"equity,omitempty"`
}

// SymbolSpec describes broker contract details for a single symbol. The EA
// posts its current view of these via POST /api/v1/symbol-spec on init and
// on instrument refresh, and the server uses them to compute SuggestedLots.
// Point, Digits, and ContractSize are optional (v3.13+ EA sends them; older
// EAs omit them and sizing still works from tick fields alone).
type SymbolSpec struct {
	Symbol       string    `json:"symbol"`
	TickSize     float64   `json:"tick_size"`
	TickValue    float64   `json:"tick_value"`
	MinLot       float64   `json:"min_lot"`
	MaxLot       float64   `json:"max_lot"`
	LotStep      float64   `json:"lot_step"`
	Point        float64   `json:"point,omitempty"`
	Digits       int       `json:"digits,omitempty"`
	ContractSize float64   `json:"contract_size,omitempty"`
	UpdatedAt    time.Time `json:"updated_at"`
}

// SymbolSpecRequest is the payload sent by the EA to register a symbol's
// broker contract details. The server stores the latest per-symbol spec
// in memory and uses it for SuggestedLots computation.
type SymbolSpecRequest struct {
	// EAVersion is the MQL4 #property version of the uploading EA.
	EAVersion string `json:"ea_version,omitempty"`
	Symbol    string `json:"symbol"`
	// TickSize is the minimum price movement. TickValue is the monetary
	// value of one tick move for 1.0 lot in account currency. Together they
	// define value_per_price_unit_per_lot = tick_value / tick_size, which is
	// what computeSuggestedLots uses for risk sizing.
	//
	// NOTE (fill-verified 2026-09-06): the broker-reported TickValue is
	// wrong by exactly 10x on WTI and SPX500 (opposite directions), while
	// tick_size x contract_size matches every fill on every symbol — so
	// computeSuggestedLots prefers the contract-implied value whenever
	// ContractSize is known and only falls back to TickValue otherwise.
	TickSize  float64 `json:"tick_size"`
	TickValue float64 `json:"tick_value"`
	MinLot    float64 `json:"min_lot"`
	MaxLot    float64 `json:"max_lot"`
	LotStep   float64 `json:"lot_step"`
	// Optional broker fields (EA v3.13+). Point is MODE_POINT, Digits is
	// MODE_DIGITS, ContractSize is MODE_LOTSIZE. Used for diagnostics and
	// to cross-check tick math against broker contract size.
	Point        float64 `json:"point,omitempty"`
	Digits       int     `json:"digits,omitempty"`
	ContractSize float64 `json:"contract_size,omitempty"`
}

// ─── Remote execution queue ─────────────────────────────────────────────
// Lets an operator (or automation holding the admin key) enqueue commands
// the EA runs on the terminal: market orders and info queries such as the
// broker lot spec. The EA polls GET /api/v1/exec/commands/poll on its timer
// tick and reports back via POST /api/v1/exec/results. This is the hook
// that lets the API request anything from the EA at any time.

type ExecCommandType string

const (
	ExecMarketBuy  ExecCommandType = "MARKET_BUY"
	ExecMarketSell ExecCommandType = "MARKET_SELL"
	ExecGetSpec    ExecCommandType = "GET_SPEC"
	ExecGetAccount ExecCommandType = "GET_ACCOUNT"
	ExecGetBars    ExecCommandType = "GET_BARS"
)

type ExecCommandStatus string

const (
	ExecPending ExecCommandStatus = "PENDING"
	ExecDone    ExecCommandStatus = "DONE"
	ExecFailed  ExecCommandStatus = "FAILED"
	// ExecExpired is computed on read (expired with no result), never stored.
	ExecExpired ExecCommandStatus = "EXPIRED"
)

// ExecCommand is a single EA-bound request. Result is embedded so one
// persisted event carries the full lifecycle (see store exec_command).
type ExecCommand struct {
	ID          string            `json:"id"`
	Type        ExecCommandType   `json:"type"`
	Symbol      string            `json:"symbol,omitempty"`
	Direction   Direction         `json:"direction,omitempty"`
	Lots        *float64          `json:"lots,omitempty"`
	StopLoss    *float64          `json:"stop_loss,omitempty"`
	TakeProfit  *float64          `json:"take_profit,omitempty"`
	Note        string            `json:"note,omitempty"`
	Status      ExecCommandStatus `json:"status"`
	CreatedAt   time.Time         `json:"created_at"`
	ExpiresAt   time.Time         `json:"expires_at"`
	DeliveredAt *time.Time        `json:"delivered_at,omitempty"`
	Result      *ExecResult       `json:"result,omitempty"`
}

// ExecResult is the EA's answer. Data carries opaque JSON for info queries
// (spec/account payloads); the server stores it verbatim and parses nothing.
type ExecResult struct {
	OK      bool      `json:"ok"`
	Ticket  string    `json:"ticket,omitempty"`
	Price   float64   `json:"price,omitempty"`
	Lots    float64   `json:"lots,omitempty"`
	Message string    `json:"message,omitempty"`
	Data    string    `json:"data,omitempty"`
	At      time.Time `json:"at"`
}

type EnqueueExecCommandRequest struct {
	Type       string   `json:"type"`
	Symbol     string   `json:"symbol,omitempty"`
	Lots       *float64 `json:"lots,omitempty"`
	StopLoss   *float64 `json:"stop_loss,omitempty"`
	TakeProfit *float64 `json:"take_profit,omitempty"`
	Note       string   `json:"note,omitempty"`
	TTLSeconds *int     `json:"ttl_seconds,omitempty"`
}

type PostExecResultRequest struct {
	CommandID string   `json:"command_id"`
	OK        bool     `json:"ok"`
	Ticket    string   `json:"ticket,omitempty"`
	Price     *float64 `json:"price,omitempty"`
	Lots      *float64 `json:"lots,omitempty"`
	Message   string   `json:"message,omitempty"`
	Data      string   `json:"data,omitempty"`
}
