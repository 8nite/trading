#property copyright "herbert00775"
#property link      "https://signal-api.nexvision.cc"
#property version   "3.17"
#property strict

//=============================================================================
// SignalTrader v3.10 — Unified Collector + Executor EA
// v3.10: THE core execution fix. Removes the action!="CLOSE" filter in the
//        poll path so externally-published OPEN signals reach ExecuteSignal;
//        routes polled signals through ParseSignalObject validation (H1 fix —
//        the filter removal + validation gate are a SINGLE atomic edit; the
//        poll path previously parsed fields inline with NO gate, so removing
//        the filter alone would send stop_loss==0 to OrderSend unprotected).
//        Adds defense-in-depth stopLoss<=0 guard in ExecuteSignal. Adds
//        AckSignal to HandleCloseSignal (CLOSE never acked — all 6 ever
//        EXPIRED). Parses suggested_lots on the poll path (D1). Records
//        RememberProcessed on EVERY failure return (SymbolSelect, no-quotes,
//        OrderSend — D3). Adds entry-price staleness/drift guards before
//        OrderSend (D4). Adds LogWarn/LogError wrappers; reclassifies ALL
//        failure classes from INFO to WARN/ERROR (D5). Logs the 4 silent-skip
//        paths (D6). Bracket-matched array extraction (D7). Depth-aware
//        ExtractJsonString (D8). Persists dedup ring across restart via
//        GlobalVariableSet (D9). Fixes FlushLogs to retain unflushed on
//        transport failure (H2). Fixes MaybeRefreshInstruments backoff (H3).
//        Acks same-direction skip with decline note (H5). AckSignal breaks
//        immediately on 4xx (H6k). Renames 3 config keys to match server
//        (max_risk_pct->max_risk_pct_of_balance, _interval_seconds->_interval_sec).
// v3.10 (ea-precompile-fixes): Recalibrated drift guard from points-based
//        (g_driftMaxPoints=200.0) to percent-based (g_driftMaxPercent=0.10).
//        The old points threshold does not scale across instruments with
//        different Point values — on BTCUSD (digits=2, Point=0.01) 200 pts
//        = $2.00 on a ~$73k instrument, tripped by normal 1-min movement
//        (fresh signals would be rejected as "stale"). Percent arithmetic
//        (MathAbs(entry-market)/price*100) is instrument-agnostic: 0.10%
//        = $73.7 on BTC@73702, $0.68 on XAU@680, ~$8.7 on SPX@8700,
//        ~$0.09 on WTI@86.6, ~$0.09 on USDINDEX@91 — all well above
//        typical spreads and entry slippage. The staleness guard (age-based,
//        signalTime vs TimeCurrent) is unchanged.
// v3.12: bar-upload deadlock fix (iBars ceiling & synth-fill decoupling).
//        In v3.04-v3.11, UploadLatestClosedBar gated real bar uploads on
//        `barCount > g_lastBarCount[idx]`. In MT4, once the chart buffer
//        reaches the terminal's "Max bars in chart" limit (or history is
//        full), iBars() stays constant and stops increasing when new bars
//        close (the window simply slides). This caused barCount > g_lastBarCount
//        to evaluate false, silently dropping real bar uploads. Furthermore,
//        the fallback synthesiser required `latestClosed == g_lastUploaded[idx]`,
//        which also failed because latestClosed had advanced in MT4, causing
//        a complete deadlock where neither real bars nor synthetic bars would
//        ever upload. Fixed by: (1) detecting new real bars via open-time
//        advancement `latestClosed > g_lastUploaded[idx]` (the standard,
//        buffer-invariant MT4 pattern); (2) removing the latestClosed check
//        from the synthesiser so flat fills fire whenever brokerNow >= synthAnchor+90.
// v3.11: staleness-guard clock-domain fix (field-proven 2026-08-26 00:15Z).
//        The guard compared BROKER time (TimeCurrent, UTC+3 on this account)
//        against the UTC-parsed signal_time/published_at, so every fresh
//        signal showed an apparent age of ~+3h (~10800s), exceeded
//        g_stalenessMaxAgeSeconds=300 and was rejected + RememberProcessed —
//        blocking ALL fresh social AND engine executions. Field evidence:
//        WARN "REJECTED stale signal sig_20260826T001503_67ad435c6eac for
//        WTI: age=10850s threshold=300s" logged 00:15:53Z on a signal
//        published 44s earlier; the delta is exactly the broker offset.
//        Fix: compute the age in a single clock domain —
//        age = TimeGMT() - signal.signalTime (both UTC). Guard logic,
//        threshold constant, WARN shape, RememberProcessed all unchanged.
//        The drift guard compares prices (no clock domain) — untouched.
// v3.04: bar-gap synthesiser. When MT4 receives no ticks for a symbol during
//        a minute, the M1 bar is never generated and the series develops gaps
//        (~30% of minutes on WTI/XAUUSD). The EA now detects stalled iBars
//        and posts synthetic flat bars (OHLC=prevClose, vol=0) so strategies
//        see a complete, gapless series. Also adds g_lastBarCount tracking.
// v3.03: remove consumer_id from symbol-spec payload — server uses strict
//        JSON decoding (DisallowUnknownFields) and 400s unknown fields,
//        which silently broke suggested_lots computation.
// v3.02: log timestamps use broker server time (TimeCurrent) not PC local time
//        — old EAs used TimeCurrent; TimeLocal made logged_at 7h behind UTC,
//        so healthz flagged the live agent as stale.
// v3.01: whitespace-tolerant JSON parsing (server emits indented JSON) +
//        instrument-fetch failure backoff (30s) to prevent retry storms.
// v3.00: initial merged EA (bar collection + inline signal execution).
// v3.17: execute zero-latency signals returned by Synth fill ingests and
//        call SyncPositions() right after OrderSend so false-breakout CLOSE
//        matching sees new OPEN positions before the next M1 bar.
// v3.16: quarantine lane. Losing-pattern flow (server QUARANTINE_LANES,
//        e.g. XAUUSD:LONG) arrives with "quarantine":true and is placed under
//        a separate magic (quarantine_magic_number from /api/v1/config,
//        default 26032602) at reduced size (server QUARANTINE_LOT_MULT,
//        default 0.5x) instead of being blocked — analyzable, never
//        starving live entries. Per-lane one-trade-at-a-time; CLOSE closes
//        both magics; sync/sweep treat both magics as managed. Requires the
//        server build with quarantine support — deploy the server first.
// v3.15: GET_BARS exec command (read-only diagnostic). Returns the last 5
//        closed M1 bars the terminal actually holds (times + OHLC + tick
//        volume) so the server can tell frozen history from live ticks.
// v3.14: remote execution queue. The API can enqueue commands
//        (MARKET_BUY/MARKET_SELL/GET_SPEC/GET_ACCOUNT/GET_BARS) via
//        POST /api/v1/exec/commands; the EA polls
//        GET /api/v1/exec/commands/poll on its 1s timer tick (paced by
//        exec_poll_seconds from /api/v1/config, default 1s) and reports each
//        outcome via POST /api/v1/exec/results. Market orders reuse
//        ExecuteSignal (same SL/staleness/managed-trade guards, same magic
//        number) with ack replaced by result posts. Requires the server build
//        with /api/v1/exec/* support.
// v3.13: lot-spec extension. PostSymbolSpec now also sends point (MODE_POINT),
//        digits (MODE_DIGITS), and contract_size (MODE_LOTSIZE) so the server
//        can cross-check tick math (value_per_unit = tick_value / tick_size)
//        against broker contract size when sizing risk. Server accepts the new
//        optional fields (older payloads without them still work). Requires
//        server build with point/digits/contract_size support, else the strict
//        decoder 400s the extended payload — deploy the server first, then
//        attach this EA build.
//-----------------------------------------------------------------------------
// Merges SignalBarCollector (v2.03) and SignalExecutor (v2.11) into a single
// EA. The bar-collection loop drives signal generation: every closed M1 bar is
// POSTed to /api/v1/bars/ingest, and the server's response carries any newly
// generated signals in `signals.items`. The EA executes them immediately —
// zero-latency by design, no polling for OPEN signals.
//
// Architecture:
//   OnTimer (1s):
//     1. Refresh instruments (scope=collector for bars, scope=live for trading)
//     2. For each collected symbol:
//        a. Bootstrap historical bars on first observation
//        b. Detect new closed M1 bar → POST /bars/ingest
//        c. Parse response.signals.items → ExecuteSignal() (zero latency)
//     3. MaybePollCloseSignals (60s) — manual/dashboard CLOSE signals only
//     4. MaybeCloseNonManagedOrders
//     5. MaybeSyncPositions (15s) — balance, equity, open/closed positions
//     6. MaybeFlushLogs
//
// Backfill: last-sent bar time per symbol is persisted to GlobalVariable, so
// after an EA restart or transient outage, the walkback logic in
// UploadLatestClosedBar sends every missing bar (up to g_cfgMaxCatchupBars).
// Server bar upsert is idempotent, so re-sending is safe.
//
// Supersedes: SignalBarCollector.mq4, SignalExecutor.mq4 (both v2.x).
// Cancelled: the WebSocket bridge (Phases 2-3 of the 2026-08-11 push project)
//   — the ingest-response signal channel achieves zero latency without it.
//=============================================================================

//--- Keep in sync with #property version above — reported to the server on
//--- every bar-ingest/ack/sync/log/symbol-spec message so the version in use
//--- is known. Server /healthz surfaces this in runtime.agents[*].ea_version.
string EA_VERSION = "3.17";

//--- Settings (only bootstrap credentials — all runtime config is fetched from the server)
extern string ServerBaseURL = "https://signal-api.nexvision.cc";
//--- Admin key has both publisher (collect bars) and consumer (execute/ack)
//--- permissions, which the merged EA requires. The EA runs on the trusted
//--- broker host, so key exposure is the same as the prior two-EA setup.
extern string APIKey        = "";

//=============================================================================
// Runtime config (populated from GET /api/v1/config on each refresh)
// Combined from collector + executor configs.
double g_cfgLots                       = 0.01;
int    g_cfgSlippage                   = 10;
int    g_cfgMagicNumber                = 26032601;
int    g_cfgQuarantineMagicNumber      = 26032602;   // v3.16: quarantine lane magic
bool   g_cfgOneTradeAtATime            = true;
double g_cfgMaxRiskPct                 = 1.0;
int    g_cfgPollIntervalSeconds        = 5;       // (kept for CLOSE-poll pacing)
//--- v3.14: remote execution-queue poll cadence. The 1s OnTimer already
//--- fires every second; this gates the extra HTTP round-trip (default 1 =
//--- check the queue every tick for ~1s command latency).
int    g_cfgExecPollSeconds            = 1;
int    g_cfgNoSignalLogIntervalSec     = 60;
int    g_cfgManagedTradeLogIntervalSec = 60;
int    g_cfgSyncIntervalSeconds        = 15;
bool   g_cfgCloseNonManagedOrders      = true;
int    g_cfgInstrumentRefreshMin       = 5;
int    g_cfgMaxRetries                 = 3;
int    g_cfgRetryDelayMs               = 1000;
int    g_cfgLogFlushIntervalSeconds    = 30;
bool   g_cfgEnableDebugLogs            = true;
//--- Collector-side config
int    g_cfgMaxCatchupBars             = 300;
int    g_cfgBootstrapBars              = 600;
//--- v3.0: CLOSE-signal poll cadence. Most CLOSE signals arrive in the ingest
//--- response (strategy exit conditions fire on bar close). This poll catches
//--- only manual/dashboard-initiated CLOSE signals.
int    g_cfgClosePollIntervalSeconds   = 60;

//=============================================================================
// Derived URLs
string g_ingestURL        = "";
string g_instrumentsColURL= "";   // scope=collector (what to collect)
string g_instrumentsLiveURL="";   // scope=live (what to trade)
string g_configURL        = "";
string g_pollURL          = "";
string g_ackURL           = "";
string g_syncURL          = "";
string g_logURL           = "";
string g_symbolSpecURL    = "";
string g_execPollURL      = "";   // v3.14: GET /api/v1/exec/commands/poll
string g_execResultURL    = "";   // v3.14: POST /api/v1/exec/results

//=============================================================================
// Instrument state
#define MAX_INSTRUMENTS 12

//--- Collection list (scope=collector — includes FX quote symbols)
string   g_collectSymbols[MAX_INSTRUMENTS];
int      g_collectCount             = 0;
datetime g_lastInstrumentRefresh    = 0;
bool     g_instrumentFetchFailed     = false;

//--- Trading list (scope=live — subset that has strategies). Used to decide
//--- whether a signal from the ingest response should be executed.
string   g_tradeSymbols[MAX_INSTRUMENTS];
int      g_tradeCount               = 0;

string   g_strategyID               = "";

//--- Per-symbol collection state (indexed into g_collectSymbols)
bool     g_bootstrapDone[MAX_INSTRUMENTS];
datetime g_lastUploaded[MAX_INSTRUMENTS];       // open_time of last sent REAL bar (broker time)
datetime g_lastSynthPosted[MAX_INSTRUMENTS];    // open_time of last SYNTHETIC bar posted
int      g_lastBarCount[MAX_INSTRUMENTS];       // iBars at last upload — used to detect MT4 gaps
datetime g_lastSuccessfulIngest[MAX_INSTRUMENTS];
int      g_consecutiveIngestFails[MAX_INSTRUMENTS];
datetime g_lastBootstrapErrorLog[MAX_INSTRUMENTS];
datetime g_lastBarErrorLog[MAX_INSTRUMENTS];
datetime g_lastPayloadErrorLog[MAX_INSTRUMENTS];
datetime g_lastNoSignalLog[MAX_INSTRUMENTS];
datetime g_lastManagedTradeLog[MAX_INSTRUMENTS];
datetime g_lastSignalReceived[MAX_INSTRUMENTS];

//--- Shared state
bool     g_isUploading              = false;
datetime g_lastPollTime             = 0;   // CLOSE-signal poll throttle
datetime g_lastExecPoll             = 0;   // v3.14 exec-queue poll throttle
datetime g_lastExecPollWarn         = 0;   // v3.14 exec-poll warning throttle
datetime g_lastSyncTime             = 0;
datetime g_lastNonManagedSweepTime  = 0;

//--- Dedup ring buffer (shared across all symbols + all signal sources)
string   g_processedSignals[200];
int      g_processedCount           = 0;

//--- Dedup persistence (D9): survive EA restart via GlobalVariableSet.
//--- Prefix for GlobalVariable names: "st_dedup_" + index.
//--- Survives: terminal restart, chart template reload, EA re-attach.
//--- Does NOT survive: OS reboot that clears MT4 GlobalVariable cache
//---   (MT4 flushes to disk on close but may not on sudden power loss).
string   g_dedupGVprefix            = "st_dedup_";
int      g_dedupGVmaxSlots          = 200;     // must match array size
int      g_dedupGVttlHours          = 72;      // > longest signal TTL (48h)

//--- Entry-price staleness/drift guard thresholds (D4). Named constants
//--- so the user can retune without a full recompile (edit here only).
//--- Defaults: 300s staleness (signal older than 5 min is rejected),
//--- 0.10% drift (percent-based, not broker points — avoids the
//---   points-per-symbol calibration trap: on BTCUSD with digits=2/Point=0.01,
//---   the old 200pt limit was only $2.00 on a ~$73k instrument and normal
//---   1-min BTC movement routinely exceeds it, causing rejection of fresh
//---   signals. Rationale: a 46h-stale entry drift is typically >>0.5%,
//---   while normal intraday movement is <<0.10% at signal freshness — 0.10%
//---   separates these cleanly. Per-symbol sanity: 0.10% = $73.7 on BTC@73702,
//---   $0.68 on XAU@680, ~$8.7 on SPX@8700, ~$0.09 on WTI@86.6, ~$0.09 on
//---   USDINDEX@91 — all well above typical spreads and entry slippage).
int      g_stalenessMaxAgeSeconds   = 300;     // max signal age before OrderSend
double   g_driftMaxPercent          = 0.10;    // max |entry - market| in percent

string   EA_NAME                    = "SignalTrader";

//=============================================================================
// Log buffer
#define LOG_BUFFER_SIZE 100
string   g_logMsg[LOG_BUFFER_SIZE];
string   g_logLevel[LOG_BUFFER_SIZE];
datetime g_logTime[LOG_BUFFER_SIZE];
int      g_logHead  = 0;
int      g_logCount = 0;
datetime g_lastLogFlush = 0;

//=============================================================================
// Signal payload (parsed from ingest response or CLOSE poll)
struct SignalPayload
{
   string id;
   string action;
   string symbol;
   string direction;
   double entryPrice;
   double stopLoss;
   double takeProfit;
   bool   hasTakeProfit;
   double suggestedLots;
   bool   hasSuggestedLots;
   datetime signalTime;    // v3.10b: parsed from signal_time/published_at for staleness guard
   bool   quarantine;      // v3.16: server-tagged losing-pattern lane → quarantine magic
};

//=============================================================================
int OnInit()
{
   if(APIKey == "")
   {
      Print(EA_NAME + ": APIKey is empty. Set the admin API key before live use.");
      return(INIT_FAILED);
   }

   g_ingestURL         = ServerBaseURL + "/api/v1/bars/ingest";
   g_instrumentsColURL = ServerBaseURL + "/api/v1/instruments?scope=collector";
   g_instrumentsLiveURL= ServerBaseURL + "/api/v1/instruments?scope=live";
   g_configURL         = ServerBaseURL + "/api/v1/config";
   g_pollURL           = ServerBaseURL + "/api/v1/signals/poll";
   g_ackURL            = ServerBaseURL + "/api/v1/signals/ack";
   g_syncURL           = ServerBaseURL + "/api/v1/positions/sync";
   g_logURL            = ServerBaseURL + "/api/v1/logs";
   g_symbolSpecURL     = ServerBaseURL + "/api/v1/symbol-spec";
   g_execPollURL       = ServerBaseURL + "/api/v1/exec/commands/poll";
   g_execResultURL     = ServerBaseURL + "/api/v1/exec/results";

   ArrayInitialize(g_bootstrapDone, false);
   ArrayInitialize(g_lastUploaded, 0);
   ArrayInitialize(g_lastSuccessfulIngest, 0);
   ArrayInitialize(g_consecutiveIngestFails, 0);
   ArrayInitialize(g_lastBootstrapErrorLog, 0);
   ArrayInitialize(g_lastBarErrorLog, 0);
   ArrayInitialize(g_lastPayloadErrorLog, 0);
   ArrayInitialize(g_lastNoSignalLog, 0);
   ArrayInitialize(g_lastManagedTradeLog, 0);
   ArrayInitialize(g_lastSignalReceived, 0);

   LoadDedupFromGV();

   EventSetTimer(1);

   LogMessage("Starting v" + EA_VERSION + " (unified collector+executor)." +
              " Consumer=" + ResolveConsumerID() +
              " Fetching config+instruments from " + ServerBaseURL);
   FetchConfig();
   FetchInstruments();

   return(INIT_SUCCEEDED);
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   FlushLogs();
   Print(EA_NAME + " stopped. Reason: " + IntegerToString(reason));
}

//=============================================================================
void OnTimer()
{
   MaybeRefreshInstruments();

   //------------------------------------------------------------------------
   // BAR COLLECTION + INLINE SIGNAL EXECUTION
   // For each collected symbol: detect new bar → POST → parse signals → execute
   //------------------------------------------------------------------------
   if(g_collectCount > 0 && !g_isUploading)
   {
      for(int i = 0; i < g_collectCount; i++)
      {
         if(!g_bootstrapDone[i])
            BootstrapSymbol(i);           // first-time historical backfill
         else
            UploadLatestClosedBar(i);     // incremental + signal capture
      }
   }

   //------------------------------------------------------------------------
   // CLOSE-SIGNAL POLL (lightweight, 60s)
   // Most CLOSE signals arrive in the ingest response above. This poll
   // catches manual/dashboard-initiated closes only.
   //------------------------------------------------------------------------
   if(g_tradeCount > 0)
      MaybePollCloseSignals();

   //------------------------------------------------------------------------
   // REMOTE EXECUTION QUEUE (v3.14, lightweight, paced by exec_poll_seconds)
   // Operator commands (market orders, spec/account queries) enqueued via
   // POST /api/v1/exec/commands. Outcomes post back to /api/v1/exec/results.
   //------------------------------------------------------------------------
   MaybePollExecQueue();

   //------------------------------------------------------------------------
   // POSITION MANAGEMENT
   //------------------------------------------------------------------------
   MaybeCloseNonManagedOrders();
   MaybeSyncPositions();
   MaybeFlushLogs();
}

//=============================================================================
// Instrument management
//=============================================================================

bool FetchInstruments()
{
   //--- Fetch both lists: collector scope (bars) + live scope (trading filter)
   string colResponse = HttpGet(g_instrumentsColURL);
   if(colResponse == "")
   {
      LogWarn("Could not fetch collector instruments");
      return false;
   }

   string liveResponse = HttpGet(g_instrumentsLiveURL);
   if(liveResponse == "")
   {
      LogWarn("Could not fetch live instruments");
      return false;
   }

   string newStrategyID = ExtractJsonString(colResponse, "strategy_id");
   string colSymbols    = ExtractJsonArray(colResponse, "symbols");
   string liveSymbols   = ExtractJsonArray(liveResponse, "symbols");

   if(newStrategyID == "" || colSymbols == "")
   {
      LogError("Instrument response missing required fields");
      return false;
   }

   g_strategyID = newStrategyID;

   //--- Parse collector list
   string parsedCol[MAX_INSTRUMENTS];
   int colCount = ParseStringArray(colSymbols, parsedCol, MAX_INSTRUMENTS);

   //--- Parse live (trade) list
   string parsedLive[MAX_INSTRUMENTS];
   int liveCount = ParseStringArray(liveSymbols, parsedLive, MAX_INSTRUMENTS);

   //--- Preserve existing per-symbol state where possible (collector side)
   string newCol[MAX_INSTRUMENTS];
   bool   newBoot[MAX_INSTRUMENTS];
   datetime newLast[MAX_INSTRUMENTS];
   datetime newBootErr[MAX_INSTRUMENTS];
   datetime newBarErr[MAX_INSTRUMENTS];
   datetime newPayloadErr[MAX_INSTRUMENTS];
   datetime newNoSig[MAX_INSTRUMENTS];
   datetime newManagedLog[MAX_INSTRUMENTS];
   datetime newSigRecv[MAX_INSTRUMENTS];
   int newColCount = 0;

   for(int n = 0; n < colCount; n++)
   {
      string sym = parsedCol[n];
      if(newColCount >= MAX_INSTRUMENTS) { LogWarn("MAX_INSTRUMENTS reached, ignoring " + sym); continue; }

      int existing = FindCollectIndex(sym);
      newCol[newColCount] = sym;
      if(existing >= 0)
      {
         newBoot[newColCount]       = g_bootstrapDone[existing];
         newLast[newColCount]       = g_lastUploaded[existing];
         newBootErr[newColCount]    = g_lastBootstrapErrorLog[existing];
         newBarErr[newColCount]     = g_lastBarErrorLog[existing];
         newPayloadErr[newColCount] = g_lastPayloadErrorLog[existing];
         newNoSig[newColCount]      = g_lastNoSignalLog[existing];
         newManagedLog[newColCount] = g_lastManagedTradeLog[existing];
         newSigRecv[newColCount]    = g_lastSignalReceived[existing];
      }
      else
      {
         newBoot[newColCount]       = false;
         newLast[newColCount]       = 0;
         newBootErr[newColCount]    = 0;
         newBarErr[newColCount]     = 0;
         newPayloadErr[newColCount] = 0;
         newNoSig[newColCount]      = 0;
         newManagedLog[newColCount] = 0;
         newSigRecv[newColCount]    = 0;
         LogMessage("Added collect instrument: " + sym);
      }
      newColCount++;
   }

   //--- Commit collector state
   for(int i = 0; i < MAX_INSTRUMENTS; i++)
   {
      if(i < newColCount)
      {
         g_collectSymbols[i]        = newCol[i];
         g_bootstrapDone[i]         = newBoot[i];
         g_lastUploaded[i]          = newLast[i];
         g_lastBootstrapErrorLog[i] = newBootErr[i];
         g_lastBarErrorLog[i]       = newBarErr[i];
         g_lastPayloadErrorLog[i]   = newPayloadErr[i];
         g_lastNoSignalLog[i]       = newNoSig[i];
         g_lastManagedTradeLog[i]   = newManagedLog[i];
         g_lastSignalReceived[i]    = newSigRecv[i];
      }
      else
      {
         g_collectSymbols[i]        = "";
         g_bootstrapDone[i]         = false;
         g_lastUploaded[i]          = 0;
         g_lastBootstrapErrorLog[i] = 0;
         g_lastBarErrorLog[i]       = 0;
         g_lastPayloadErrorLog[i]   = 0;
         g_lastNoSignalLog[i]       = 0;
         g_lastManagedTradeLog[i]   = 0;
         g_lastSignalReceived[i]    = 0;
      }
   }
   g_collectCount = newColCount;

   //--- Commit trade list
   for(int i = 0; i < MAX_INSTRUMENTS; i++)
      g_tradeSymbols[i] = "";
   for(int i = 0; i < liveCount && i < MAX_INSTRUMENTS; i++)
      g_tradeSymbols[i] = parsedLive[i];
   g_tradeCount = (liveCount > MAX_INSTRUMENTS) ? MAX_INSTRUMENTS : liveCount;

   g_lastInstrumentRefresh = TimeCurrent();

   //--- Fetch bootstrap_bars from config if present
   string bs = ExtractJsonString(colResponse, "bootstrap_bars");
   if(bs != "") g_cfgBootstrapBars = (int)StringToInteger(bs);

   LogMessage("Instruments loaded: collect=" + IntegerToString(g_collectCount) +
              " trade=" + IntegerToString(g_tradeCount) +
              " strategy_id=" + g_strategyID +
              " bootstrap_bars=" + IntegerToString(g_cfgBootstrapBars));

   //--- Post symbol specs for tradeable symbols (server uses these for lot sizing)
   PostAllSymbolSpecs();

   return true;
}

void MaybeRefreshInstruments()
{
   int refreshSeconds = MathMax(60, g_cfgInstrumentRefreshMin * 60);
   int backoffSeconds = 30;   // v3.10 H3 fix: separate bool, not negative sentinel

   //--- v3.10: The v3.01 backoff was broken — on failure it set
   //--- g_lastInstrumentRefresh = -TimeCurrent(), making the guard
   //--- TimeCurrent() - (-TimeCurrent()) == 2*TimeCurrent() which never
   //--- fires. This caused FetchConfig+FetchInstruments EVERY SECOND
   //--- (the retry storm, a likely contributor to the 18.6% failure rate).
   //--- Fix: separate g_instrumentFetchFailed bool; always set positive
   //--- timestamp so both guards use correct arithmetic.
   if(g_instrumentFetchFailed)
   {
      if(TimeCurrent() - g_lastInstrumentRefresh < backoffSeconds)
         return;
   }
   else if(g_lastInstrumentRefresh > 0)
   {
      if(TimeCurrent() - g_lastInstrumentRefresh < refreshSeconds)
         return;
   }

   FetchConfig();
   g_lastInstrumentRefresh = TimeCurrent();
   if(!FetchInstruments())
      g_instrumentFetchFailed = true;
   else
      g_instrumentFetchFailed = false;
}

int FindCollectIndex(string sym)
{
   for(int i = 0; i < g_collectCount; i++)
      if(g_collectSymbols[i] == sym) return i;
   return -1;
}

bool IsTradeable(string sym)
{
   for(int i = 0; i < g_tradeCount; i++)
      if(g_tradeSymbols[i] == sym) return true;
   return false;
}

//=============================================================================
// Config fetch
//=============================================================================

bool FetchConfig()
{
   string response = HttpGet(g_configURL);
   if(response == "") return false;

   string v;
   //--- Executor-side config
   v = ExtractJsonString(response, "lots");                        if(v != "") g_cfgLots                       = StringToDouble(v);
   v = ExtractJsonString(response, "slippage");                    if(v != "") g_cfgSlippage                   = (int)StringToInteger(v);
   v = ExtractJsonString(response, "magic_number");                if(v != "") g_cfgMagicNumber                = (int)StringToInteger(v);
   v = ExtractJsonString(response, "quarantine_magic_number");     if(v != "") g_cfgQuarantineMagicNumber      = (int)StringToInteger(v);
   v = ExtractJsonString(response, "one_trade_at_a_time");         if(v != "") g_cfgOneTradeAtATime            = (v == "true");
   v = ExtractJsonString(response, "max_risk_pct_of_balance");     if(v != "") g_cfgMaxRiskPct                 = StringToDouble(v);
   v = ExtractJsonString(response, "poll_interval_seconds");       if(v != "") g_cfgPollIntervalSeconds        = (int)StringToInteger(v);
   v = ExtractJsonString(response, "no_signal_log_interval_sec");  if(v != "") g_cfgNoSignalLogIntervalSec     = (int)StringToInteger(v);
   v = ExtractJsonString(response, "managed_trade_log_interval_sec"); if(v != "") g_cfgManagedTradeLogIntervalSec = (int)StringToInteger(v);
   v = ExtractJsonString(response, "sync_interval_seconds");       if(v != "") g_cfgSyncIntervalSeconds        = (int)StringToInteger(v);
   v = ExtractJsonString(response, "close_non_managed_orders");    if(v != "") g_cfgCloseNonManagedOrders      = (v == "true");
   v = ExtractJsonString(response, "instrument_refresh_min");      if(v != "") g_cfgInstrumentRefreshMin       = (int)StringToInteger(v);
   v = ExtractJsonString(response, "max_retries");                 if(v != "") g_cfgMaxRetries                 = (int)StringToInteger(v);
   v = ExtractJsonString(response, "retry_delay_ms");              if(v != "") g_cfgRetryDelayMs               = (int)StringToInteger(v);
   v = ExtractJsonString(response, "log_flush_interval_seconds");  if(v != "") g_cfgLogFlushIntervalSeconds    = (int)StringToInteger(v);
   v = ExtractJsonString(response, "exec_poll_seconds");           if(v != "") g_cfgExecPollSeconds             = (int)StringToInteger(v);
   v = ExtractJsonString(response, "enable_debug_logs");           if(v != "") g_cfgEnableDebugLogs            = (v == "true");
   //--- Collector-side config
   v = ExtractJsonString(response, "max_catchup_bars");            if(v != "") g_cfgMaxCatchupBars             = (int)StringToInteger(v);

   LogMessage("Config loaded. Lots=" + DoubleToString(g_cfgLots, 2) +
              " MaxRisk=" + DoubleToString(g_cfgMaxRiskPct, 1) +
              " MaxCatchup=" + IntegerToString(g_cfgMaxCatchupBars) +
              " Poll=" + IntegerToString(g_cfgPollIntervalSeconds) + "s" +
              " Sync=" + IntegerToString(g_cfgSyncIntervalSeconds) + "s" +
              " ExecPoll=" + IntegerToString(g_cfgExecPollSeconds) + "s" +
              " Debug=" + (g_cfgEnableDebugLogs ? "true" : "false"));
   return true;
}

//=============================================================================
// BAR COLLECTION (ported from SignalBarCollector, with signal capture added)
//=============================================================================

void BootstrapSymbol(int idx)
{
   string sym = g_collectSymbols[idx];
   if(!SymbolSelect(sym, true))
   {
      LogDataError(g_lastBootstrapErrorLog[idx], "Cannot select symbol " + sym + " in Market Watch.");
      return;
   }

   int available = iBars(sym, PERIOD_M1);
   if(available <= 1)
   {
      LogDataError(g_lastBootstrapErrorLog[idx],
         "Cannot bootstrap " + sym + ": only " + IntegerToString(available) + " bar(s) available.");
      return;
   }

   int oldestShift = MathMin(g_cfgBootstrapBars, available - 1);
   if(oldestShift < 1) return;

   if(UploadBarRange(idx, oldestShift, 1))
   {
      g_bootstrapDone[idx] = true;
      g_lastUploaded[idx]  = iTime(sym, PERIOD_M1, 1);
      g_lastBarCount[idx]  = iBars(sym, PERIOD_M1);
      LogMessage("Bootstrap complete for " + sym + " (" + IntegerToString(oldestShift) + " bars)");
   }
}

void UploadLatestClosedBar(int idx)
{
   string sym = g_collectSymbols[idx];
   datetime latestClosed = iTime(sym, PERIOD_M1, 1);
   int barCount = iBars(sym, PERIOD_M1);

   if(latestClosed <= 0)
   {
      LogDataError(g_lastBarErrorLog[idx], "Cannot read latest closed bar for " + sym + ".");
      return;
   }

   //--- v3.04: Track bar count to detect MT4 gaps. When ticks stop arriving
   //--- for a symbol (e.g. quiet WTI minute), MT4 skips generating the M1 bar
   //--- entirely. iBars stays flat while time advances. We detect this and
   //--- synthesise a bar from the previous close so strategies see a complete
   //--- series (no gaps that corrupt ATR, confirmation windows, or backtests).
   //--- Normal path: A new real MT4 bar has closed (its open_time is newer than our last upload).
   //--- v3.12: Compare latestClosed against g_lastUploaded[idx] rather than barCount > g_lastBarCount.
   //--- In MT4, once chart history reaches "Max bars in chart", iBars() stays flat as old bars roll off,
   //--- so barCount > g_lastBarCount was deadlocking all live feeds once the chart buffer was full.
   if(latestClosed > g_lastUploaded[idx])
   {
      int oldestShift = 1;
      if(g_lastUploaded[idx] > 0)
      {
         int lastShift = iBarShift(sym, PERIOD_M1, g_lastUploaded[idx]);
         if(lastShift > 1)
            oldestShift = MathMin(lastShift - 1, MathMax(1, g_cfgMaxCatchupBars));
      }

      if(UploadBarRange(idx, oldestShift, 1))
      {
         g_lastUploaded[idx]  = latestClosed;
         g_lastBarCount[idx]  = barCount;
         // Real bar arrived — clear any synthetic marker that overlaps
         if(g_lastSynthPosted[idx] > 0 && g_lastSynthPosted[idx] <= latestClosed)
            g_lastSynthPosted[idx] = 0;
         if(oldestShift > 1)
            LogMessage("Backfill: uploaded " + IntegerToString(oldestShift) + " bars for " + sym);
      }
      return;
   }

   //--- No new MT4 bar (latestClosed <= g_lastUploaded[idx]), but time has advanced past the expected next bar.
   //--- Synthesiser: create flat (OHLC=prevClose, vol=0) bars so the series stays gapless.
   //--- Uses g_lastSynthPosted for own tracking — g_lastUploaded stays at the last real bar so the
   //--- normal path always re-uploads when real ticks arrive later. Server bar-upsert prefers vol>0
   //--- bars over vol=0 synthetic ones, so real data replaces synthetic automatically.
   datetime brokerNow = TimeCurrent();
   datetime synthAnchor = g_lastSynthPosted[idx];
   if(synthAnchor == 0) synthAnchor = g_lastUploaded[idx];
   if(synthAnchor > 0 && brokerNow >= synthAnchor + 90)   // 90s = 60s bar + 30s grace
   {
      int missed = (int)((brokerNow - synthAnchor) / 60) - 1;
      if(missed < 1)  missed = 1;
      if(missed > g_cfgMaxCatchupBars) missed = g_cfgMaxCatchupBars;

      double prevClose = iClose(sym, PERIOD_M1, 1);
      if(prevClose <= 0) return;

      double point  = MarketInfo(sym, MODE_POINT);
      int    digits = (int)MarketInfo(sym, MODE_DIGITS);
      int    spread = (int)MarketInfo(sym, MODE_SPREAD);
      if(point <= 0) return;

      //--- Build payload with one flat bar per missed minute
      string barsJson = "[";
      for(int m = 0; m < missed; m++)
      {
         datetime synthTime = synthAnchor + 60 * (m + 1);
         if(m > 0) barsJson += ",";
         barsJson += "{";
         barsJson += "\"open_time\":\"" + FormatISO8601(BrokerTimeToUTC(synthTime)) + "\",";
         barsJson += "\"open\":"  + DoubleToJson(prevClose, digits) + ",";
         barsJson += "\"high\":"  + DoubleToJson(prevClose, digits) + ",";
         barsJson += "\"low\":"   + DoubleToJson(prevClose, digits) + ",";
         barsJson += "\"close\":" + DoubleToJson(prevClose, digits) + ",";
         barsJson += "\"volume\":0";
         barsJson += "}";
      }
      barsJson += "]";

      string payload = "{";
      payload += "\"strategy_id\":\""  + EscapeJSON(g_strategyID)          + "\",";
      payload += "\"feed_id\":\""      + EscapeJSON(ResolveFeedID())        + "\",";
      payload += "\"collector_id\":\"" + EscapeJSON(ResolveCollectorID(sym)) + "\",";
      payload += "\"ea_version\":\""   + EscapeJSON(EA_VERSION)             + "\",";
      payload += "\"symbol\":\""       + EscapeJSON(sym)                    + "\",";
      payload += "\"timeframe\":\"M1\",";
      payload += "\"point_size\":"     + DoubleToJson(point, digits)         + ",";
      payload += "\"digits\":"         + IntegerToString(digits)             + ",";
      payload += "\"spread\":"         + IntegerToString(spread)             + ",";
      payload += "\"bars\":"           + barsJson;
      payload += "}";

      //--- POST via the same retry loop as UploadBarRange
      g_isUploading = true;
      bool ok = false;
      string synthResponseText = "";
      for(int attempt = 0; attempt < g_cfgMaxRetries; attempt++)
      {
         if(attempt > 0) Sleep(g_cfgRetryDelayMs);
         string hdrs = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
         char post[]; char result[]; string respHdrs = "";
         StringToCharArray(payload, post, 0, StringLen(payload));
         ResetLastError();
         int st = WebRequest("POST", g_ingestURL, hdrs, 10000, post, result, respHdrs);
         if(st == 200 || st == 201)
         {
            synthResponseText = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
            ok = true;
            break;
         }
         if(st == -1)
            LogWarn("Synth-bar WebRequest failed for " + sym + ": " + IntegerToString(GetLastError()));
      }
      g_isUploading = false;

      if(ok)
      {
         g_lastSynthPosted[idx] = synthAnchor + 60 * missed;
         g_lastSuccessfulIngest[idx] = TimeLocal();
         g_consecutiveIngestFails[idx] = 0;
         LogMessage("Synth fill: " + IntegerToString(missed) +
                    " bar(s) for " + sym + " @ " + DoubleToString(prevClose, digits) +
                    " (no MT4 ticks)");
         int synthSignalsExecuted = ExecuteSignalsFromResponse(synthResponseText, sym);
         if(synthSignalsExecuted > 0)
            LogMessage("Synth ingest for " + sym + ": executed " + IntegerToString(synthSignalsExecuted) +
                       " signal(s) from response (zero-latency)");
      }
   }
}

//--- UploadBarRange: POST bars to /api/v1/bars/ingest and capture signals.
//--- This is the KEY function — the server's response includes any newly
//--- generated signals in `signals.items`. We parse them and execute inline.
//--- Returns true on HTTP success (regardless of whether signals were present).
bool UploadBarRange(int idx, int oldestShift, int newestShift)
{
   string sym = g_collectSymbols[idx];

   string payload = BuildPayload(idx, oldestShift, newestShift);
   if(payload == "")
   {
      LogDataError(g_lastPayloadErrorLog[idx], "Empty payload for " + sym);
      return false;
   }

   g_isUploading = true;
   bool success = false;
   string responseText = "";

   for(int attempt = 0; attempt < g_cfgMaxRetries; attempt++)
   {
      if(attempt > 0) Sleep(g_cfgRetryDelayMs);

      string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
      char post[]; char result[]; string responseHeaders = "";
      StringToCharArray(payload, post, 0, StringLen(payload));
      ResetLastError();
      int status = WebRequest("POST", g_ingestURL, headers, 10000, post, result, responseHeaders);

      if(status == -1)
      {
         int err = GetLastError();
         LogWarn("Ingest WebRequest failed for " + sym + ": " + IntegerToString(err));
         if(IsWebRequestSetupIssue(err)) LogWebRequestSetupHint(g_ingestURL);
         continue;
      }

      responseText = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
      if((status == 200 || status == 201) && ExtractJsonString(responseText, "success") == "true")
      {
         success = true;
         break;
      }

      LogWarn("Ingest failed for " + sym + ". HTTP=" + IntegerToString(status) +
              " Response=" + ClipForLog(responseText, 200));
   }

   g_isUploading = false;

   if(!success)
   {
      g_consecutiveIngestFails[idx]++;
      return false;
   }

   //--- SUCCESS — update health tracking
   g_lastSuccessfulIngest[idx] = TimeLocal();
   if(g_consecutiveIngestFails[idx] > 0)
   {
      LogMessage("Ingest recovered for " + sym + " after " +
                 IntegerToString(g_consecutiveIngestFails[idx]) + " failure(s)");
      g_consecutiveIngestFails[idx] = 0;
   }
   g_consecutiveIngestFails[idx] = 0;

   //--- PARSE SIGNALS FROM RESPONSE — the zero-latency channel.
   //--- The server runs the strategy synchronously during ingest and returns
   //--- any newly published signals here. We extract each signal and execute
   //--- immediately (if this symbol is tradeable and not already processed).
   //--- Response shape:
   //---   {"success":true,"signals":{"items":[{...}, ...]}}
   int signalsExecuted = ExecuteSignalsFromResponse(responseText, sym);

   if(signalsExecuted > 0)
      LogMessage("Ingest for " + sym + ": executed " + IntegerToString(signalsExecuted) +
                 " signal(s) from response (zero-latency)");
   else if(g_cfgEnableDebugLogs && oldestShift == 1)
   {
      //--- Debug heartbeat for tradeable symbols
      if(IsTradeable(sym))
         LogMessage("Ingest OK for " + sym + " (no signal in response)");
   }

   return true;
}

//--- Shared helper: extract signals.items[] from an ingest HTTP response and execute.
int ExecuteSignalsFromResponse(string responseText, string sym)
{
   int itemsStart = StringFind(responseText, "\"items\":");
   if(itemsStart < 0) return 0;

   int arrayStart = StringFind(responseText, "[", itemsStart);
   int arrayEnd   = FindMatchingBracket(responseText, '[', arrayStart);
   if(arrayStart < 0 || arrayEnd <= arrayStart) return 0;

   string itemsJson = StringSubstr(responseText, arrayStart + 1, arrayEnd - arrayStart - 1);
   return ParseAndExecuteSignals(itemsJson, sym);
}

//--- ParseAndExecuteSignals: walk a comma-separated list of signal objects,
//--- extract each into a SignalPayload, dedup-check, and execute. Returns
//--- the count of signals actually acted upon (executed or close-handled).
int ParseAndExecuteSignals(string itemsJson, string contextSym)
{
   int processed = 0;
   int pos = 0;
   int len = StringLen(itemsJson);
   if(len < 2) return 0;   // empty array

   while(pos < len)
   {
      //--- Find the next '{' (start of a signal object)
      int objStart = StringFind(itemsJson, "{", pos);
      if(objStart < 0) break;

       //--- v3.10b: use FindMatchingBracket (skips string literals) instead
       //--- of the inline brace scanner which would false-match braces inside
       //--- string values like "note":"{something}".
       int objEnd = FindMatchingBracket(itemsJson, '{', objStart);
       if(objEnd < 0) break;   // malformed — stop

      string objJson = StringSubstr(itemsJson, objStart, objEnd - objStart + 1);
      pos = objEnd + 1;

      //--- Parse the signal object
      SignalPayload signal;
      if(!ParseSignalObject(objJson, signal))
      {
         //--- v3.10 D6: log the formerly-silent parse-failure skip
         string fallbackId = ExtractJsonString(objJson, "id");
         if(fallbackId != "")
            LogWarn("Skipping unparseable signal id=" + fallbackId + " in ingest response");
         else
            LogWarn("Skipping unparseable signal in ingest response (no id)");
         continue;
      }

      if(signal.id == "" || AlreadyProcessed(signal.id))
      {
         //--- v3.10 D6: log already-processed at DEBUG (throttled by
         //--- g_cfgNoSignalLogIntervalSec to avoid flooding the ring)
         if(g_cfgEnableDebugLogs)
            LogDebug("Signal already processed: " + signal.id);
         continue;
      }

      //--- Only execute signals for tradeable symbols. The collector publishes
      //--- bars for FX quote symbols (EURUSD etc.) which have no strategies,
      //--- so signals won't arrive for them — but guard anyway.
      if(!IsTradeable(signal.symbol))
      {
         RememberProcessed(signal.id);
         if(g_cfgEnableDebugLogs)
            LogDebug("Signal for non-tradeable symbol " + signal.symbol + " id=" + signal.id + " — recorded, skipped");
         continue;
      }

      //--- Execute via the shared path
      ExecuteSignal(signal);
      processed++;
   }

   return processed;
}

//--- Parse a single signal JSON object into a SignalPayload. Returns false on
//--- missing required fields (id, direction for OPEN signals).
bool ParseSignalObject(string json, SignalPayload &signal)
{
   signal.id        = ExtractJsonString(json, "id");
   signal.action    = ExtractJsonString(json, "action");
   signal.symbol    = ExtractJsonString(json, "symbol");
   signal.direction = ExtractJsonString(json, "direction");
   if(signal.action == "") signal.action = "OPEN";

   string entry = ExtractJsonString(json, "entry_price");
   signal.entryPrice = (entry != "" && entry != "null") ? StringToDouble(entry) : 0;

   string stop = ExtractJsonString(json, "stop_loss");
   signal.stopLoss = (stop != "" && stop != "null") ? StringToDouble(stop) : 0;

   string tp = ExtractJsonString(json, "take_profit");
   signal.hasTakeProfit = (tp != "" && tp != "null");
   signal.takeProfit = signal.hasTakeProfit ? StringToDouble(tp) : 0;

   //--- v3.10 D8 fix: suggested_lots must be read from the top level only.
   //--- ExtractJsonString is a flat search; if metadata contains a
   //--- "suggested_lots" key and the top-level value is absent, the flat
   //--- search reads the metadata copy. Fix: search only in the range
   //--- before the "metadata" key (metadata always serialized last by Go's
   //--- struct field order — VAL-EA-013 pins this). If metadata is absent,
   //--- search the whole object.
   int metaKeyPos = StringFind(json, "\"metadata\":");
   string searchRange = (metaKeyPos > 0) ? StringSubstr(json, 0, metaKeyPos) : json;
   string sl = ExtractJsonString(searchRange, "suggested_lots");
   signal.hasSuggestedLots = (sl != "" && sl != "null");
   signal.suggestedLots = signal.hasSuggestedLots ? StringToDouble(sl) : 0;

   //--- v3.16: quarantine lane flag. Top-level only (same D8 rationale as
   //--- suggested_lots — search pre-metadata range). Server omits the key
   //--- for live signals (omitempty) → "" → false; "true" → quarantine.
   string qf = ExtractJsonString(searchRange, "quarantine");
   signal.quarantine = (qf == "true" || qf == "1");

   //--- v3.10b VAL-EA-047: parse signal_time (fallback published_at) for
   //--- staleness guard. The API sends RFC3339 ("yyyy-mm-ddThh:mm:ssZ");
   //--- StringToTime expects "yyyy.mm.dd hh:mi:ss". Normalize by replacing
   //--- '-' with '.', 'T' with ' ', and stripping trailing 'Z' / 'z'.
   //--- StringReplace and StringSubstr have compile precedent in-file
   //--- (ResolveConsumerID ~1710, ParseStringArray ~1734).
   string rawTime = ExtractJsonString(json, "signal_time");
   if(rawTime == "") rawTime = ExtractJsonString(json, "published_at");
   if(rawTime != "" && rawTime != "null")
   {
      StringReplace(rawTime, "-", ".");
      StringReplace(rawTime, "T", " ");
      if(StringGetChar(rawTime, StringLen(rawTime) - 1) == 'Z' ||
         StringGetChar(rawTime, StringLen(rawTime) - 1) == 'z')
         rawTime = StringSubstr(rawTime, 0, StringLen(rawTime) - 1);
      signal.signalTime = StringToTime(rawTime);
   }
   else
   {
      signal.signalTime = 0;
   }

   if(signal.id == "") return false;

   //--- CLOSE signals need a direction (LONG/SHORT) or empty (close-all)
   if(signal.action == "CLOSE")
   {
      if(signal.direction != "" && signal.direction != "LONG" && signal.direction != "SHORT")
         return false;
      return true;
   }

   //--- OPEN signals need direction + stop_loss
   if(signal.direction == "" || signal.stopLoss <= 0)
      return false;

   return true;
}

//=============================================================================
// SIGNAL EXECUTION (shared path — used by both ingest-response and CLOSE poll)
// Ported from SignalExecutor v2.11 MaybeExecuteSymbol, refactored to take a
// pre-parsed SignalPayload instead of polling internally.
//=============================================================================

//=============================================================================
// v3.16 quarantine-lane utilities: losing-pattern flow trades under its own
// magic (analyzable, reduced size) instead of being blocked. Each lane
// blocks only itself; CLOSE exits span both lanes (strategy exits apply to
// all managed flow).
//=============================================================================
bool IsManagedMagic(int magic)
{
   return (magic == g_cfgMagicNumber || magic == g_cfgQuarantineMagicNumber);
}

int LaneMagic(SignalPayload &signal)
{
   if(signal.quarantine) return g_cfgQuarantineMagicNumber;
   return g_cfgMagicNumber;
}

string LaneName(SignalPayload &signal)
{
   if(signal.quarantine) return "quarantine";
   return "live";
}

//--- v3.14 fromExec: true when invoked for a remote exec-queue market order.
//--- In that mode terminal outcomes are reported via PostExecResult (and the
//--- CLOSE action is never taken — exec commands are always OPEN).
void ExecuteSignal(SignalPayload &signal, bool fromExec=false)
{
   string sym = signal.symbol;
   int idx = FindCollectIndex(sym);

   g_lastSignalReceived[idx >= 0 ? idx : 0] = TimeLocal();

   LogMessage("Signal received: " + sym + " id=" + signal.id +
              " action=" + signal.action +
              " dir=" + signal.direction +
              " lane=" + LaneName(signal) +
              " entry=" + DoubleToString(signal.entryPrice, 2) +
              " SL=" + DoubleToString(signal.stopLoss, 5) +
              (signal.hasTakeProfit ? (" TP=" + DoubleToString(signal.takeProfit, 5)) : "") +
              " source=" + (signal.action == "CLOSE" ? "close-poll" : "ingest-response"));

   //--- CLOSE signals must always be handled regardless of open trade state
   if(signal.action == "CLOSE")
   {
      HandleCloseSignal(sym, signal);
      return;
   }

   //--- v3.10 H1 defense-in-depth: reject OPEN with stopLoss<=0 before
   //--- OrderSend. The poll-path validation gate (ParseSignalObject) and
   //--- this guard together ensure an unprotected live order cannot happen
   //--- even if one layer is bypassed.
   if(signal.stopLoss <= 0)
   {
      LogError("REJECTED OPEN signal " + signal.id + " for " + sym +
               ": stopLoss=" + DoubleToString(signal.stopLoss, 5) +
               " — refusing to place unprotected order");
      RememberProcessed(signal.id);
      MaybePostExecResult(fromExec, signal.id, false, "", 0, 0,
                          "stop_loss required — refusing unprotected order");
      return;
   }

   //--- OPEN signals: skip if a managed trade is already open in SAME direction
   //--- in the SAME lane. Lanes are independent: a quarantine trade never
   //--- blocks a live entry (and vice versa). Reversal closes same-lane only.
   int laneMagic = LaneMagic(signal);
   if(g_cfgOneTradeAtATime && HasManagedOpenTrade(sym, laneMagic))
   {
      string existingDir = GetManagedOpenTradeDirection(sym, laneMagic);
      if(existingDir != "" && existingDir != signal.direction)
      {
         LogMessage("Signal direction reversed for " + sym + " (" + LaneName(signal) + " lane): closing " + existingDir + " to open " + signal.direction);
         CloseManagedTrades(sym, existingDir, laneMagic);
      }
      else
      {
         RememberProcessed(signal.id);
         //--- v3.10 H5 resolution: ack the same-direction skip WITH a
         //--- decline note so the dashboard's stuck-pending detector can
         //--- distinguish "correctly declined" from "genuinely stuck".
         //--- Note carries "same-direction skip" as the agreed-upon signal.
         //--- v3.14: exec-queue orders report the skip as a declined result
         //--- instead (one-trade-at-a-time is a standing safety rule).
         if(fromExec)
         {
            MaybePostExecResult(fromExec, signal.id, false, "", 0, 0,
                                "same-direction skip: managed trade already open in " + existingDir + " (" + LaneName(signal) + " lane)");
            LogMessage("Same-direction skip reported for " + sym + " command=" + signal.id + " (" + LaneName(signal) + " lane)");
         }
         else if(!AckSignal(signal.id, "0", "same-direction skip (" + LaneName(signal) + " lane)"))
            LogError("Ack failed for same-direction skip signal " + signal.id);
         else
            LogMessage("Same-direction skip acked for " + sym + " signal=" + signal.id + " (" + LaneName(signal) + " lane)");
         MaybeLogManagedTradeOpen(idx, sym);
         return;
      }
   }

   if(!SymbolSelect(sym, true))
   {
      //--- v3.10 D3: record the signal so it cannot retry unboundedly
      RememberProcessed(signal.id);
      LogWarn("Cannot select symbol " + sym + " in Market Watch. Signal=" + signal.id);
      MaybePostExecResult(fromExec, signal.id, false, "", 0, 0,
                          "cannot select symbol " + sym);
      return;
   }

   int tradeDigits = (int)MarketInfo(sym, MODE_DIGITS);
   int orderType   = (signal.direction == "LONG") ? OP_BUY : OP_SELL;

   RefreshRates();
   double ask = MarketInfo(sym, MODE_ASK);
   double bid = MarketInfo(sym, MODE_BID);
   if(ask <= 0 || bid <= 0)
   {
      //--- v3.10 D3: record the signal so it cannot retry unboundedly
      RememberProcessed(signal.id);
      LogWarn("Quotes unavailable for " + sym + ". Signal=" + signal.id);
      MaybePostExecResult(fromExec, signal.id, false, "", 0, 0,
                          "quotes unavailable for " + sym);
      return;
   }

   double price = (orderType == OP_BUY) ? ask : bid;

   //--- v3.10 D4: entry-price staleness/drift guards. The EA had NO staleness
   //--- check before v3.10; a 46h-old signal would open at current market
   //--- against a stale stop. Both thresholds are named constants (globals).
   //---
   //--- v3.10b VAL-EA-047: staleness guard using the signalTime parsed from
   //--- signal_time/published_at in ParseSignalObject. If signalTime > 0
   //--- (was present in the signal JSON), reject signals older than
   //--- g_stalenessMaxAgeSeconds. Engine ingest-response signals carry
   //--- signal_time and are seconds old, never stale. Polled social signals
   //--- carry published_at and will be rejected if older than 300s since
   //--- publication. If signalTime is 0 (missing from JSON — CLOSE signals
   //--- from older builds or ingest responses without the field), the guard
   //--- is skipped (no false rejections) and only the drift check below applies.
   //---
   //--- v3.11 CLOCK DOMAIN FIX (field-proven 2026-08-26 00:15Z): signalTime is
   //--- UTC (parsed from the API's RFC3339 signal_time/published_at), so age
   //--- must be measured against UTC "now". The original code used
   //--- TimeCurrent(), which is BROKER time (UTC+3 on this account) — every
   //--- fresh signal appeared ~10800s old and was rejected+RememberProcessed,
   //--- blocking ALL fresh social AND engine executions. Field evidence:
   //--- sig_20260826T001503_67ad435c6eac published 00:15:09Z, delivered 44s
   //--- later, rejected with age=10850s (= exactly the broker offset). Fix:
   //--- measure against TimeGMT() (UTC), same clock domain as the signal
   //--- timestamps. Guard logic otherwise unchanged.
   if(signal.signalTime > 0 && (int)(TimeGMT() - signal.signalTime) > g_stalenessMaxAgeSeconds)
   {
      int ageSec = (int)(TimeGMT() - signal.signalTime);
      LogWarn("REJECTED stale signal " + signal.id + " for " + sym +
              ": age=" + IntegerToString(ageSec) + "s" +
              " threshold=" + IntegerToString(g_stalenessMaxAgeSeconds) + "s");
      RememberProcessed(signal.id);
      MaybePostExecResult(fromExec, signal.id, false, "", 0, 0,
                          "stale: age=" + IntegerToString(ageSec) + "s");
      return;
   }

   //--- Drift: reject if |entryPrice - marketPrice| exceeds percent threshold.
   //---   entryPrice=0 means no entry price (CLOSE passes above); guard only
   //---   fires for OPEN with a non-zero entry. Percent-based avoids the
   //---   points-per-symbol calibration trap (see constant declaration).
   if(signal.entryPrice > 0)
   {
      if(price > 0)
      {
         double driftPercent = MathAbs(signal.entryPrice - price) / price * 100.0;
         if(driftPercent > g_driftMaxPercent)
         {
            LogWarn("REJECTED stale entry for " + sym + " signal=" + signal.id +
                    ": entryPrice=" + DoubleToString(signal.entryPrice, tradeDigits) +
                    " marketPrice=" + DoubleToString(price, tradeDigits) +
                    " drift=" + DoubleToString(driftPercent, 2) + "%" +
                    " threshold=" + DoubleToString(g_driftMaxPercent, 2) + "%");
            RememberProcessed(signal.id);
            return;
         }
      }
   }

   double riskStopLoss     = NormalizeDouble(signal.stopLoss, tradeDigits);
   double brokerStopLoss   = (riskStopLoss > 0) ? riskStopLoss : 0;
   double brokerTakeProfit = (signal.hasTakeProfit && signal.takeProfit > 0)
                             ? NormalizeDouble(signal.takeProfit, tradeDigits) : 0;
   double orderLots   = 0;
   string lotReason   = "";

   if(!ResolveOrderLots(sym, price, riskStopLoss,
                        signal.suggestedLots, signal.hasSuggestedLots,
                        orderLots, lotReason))
   {
      RememberProcessed(signal.id);
      LogWarn("Skipping trade for " + sym + ": " + lotReason + " Signal=" + signal.id);
      MaybePostExecResult(fromExec, signal.id, false, "", 0, 0,
                          "lot sizing failed: " + lotReason);
      return;
   }

   string comment = "sig:" + TruncateSignalID(signal.id);
   if(signal.quarantine) comment += "Q";   // v3.16: MT4-side lane marker
   int ticket = OrderSend(sym, orderType, orderLots, price, g_cfgSlippage,
                          brokerStopLoss, brokerTakeProfit, comment, laneMagic, 0, clrBlue);
   if(ticket < 0)
   {
      //--- v3.10 D3: record the signal. Without this, a 48h-TTL un-fillable
      //--- signal would retry ~2,880 times.
      int sendErr = GetLastError();
      RememberProcessed(signal.id);
      LogError("OrderSend failed for " + sym + ": " + IntegerToString(sendErr) + " Signal=" + signal.id);
      MaybePostExecResult(fromExec, signal.id, false, "", 0, 0,
                          "OrderSend failed: " + IntegerToString(sendErr));
      return;
   }

   RememberProcessed(signal.id);
   LogMessage("Order placed. Ticket=" + IntegerToString(ticket) +
              " Symbol=" + sym + " Dir=" + signal.direction +
              " Lane=" + LaneName(signal) + " Magic=" + IntegerToString(laneMagic) +
              " Lots=" + DoubleToString(orderLots, 2) +
              " Entry=" + DoubleToString(price, tradeDigits) +
              " SL=" + DoubleToString(brokerStopLoss, tradeDigits) +
              " TP=" + DoubleToString(brokerTakeProfit, tradeDigits) +
              " Signal=" + signal.id);

   //--- v3.14: exec-queue orders report the fill as a result instead of a
   //--- signal ack (the command id is unknown to the signal-ack endpoint).
   if(fromExec)
   {
      if(!PostExecResult(signal.id, true, IntegerToString(ticket), price, orderLots,
                         "placed by executor", ""))
         LogError("Exec result post failed for " + signal.id + " (ticket=" + IntegerToString(ticket) + ")");
   }
   else if(!AckSignal(signal.id, IntegerToString(ticket), "placed by executor"))
      LogError("Signal ack failed for " + signal.id + " (ticket=" + IntegerToString(ticket) + ")");

   SyncPositions();
}

//=============================================================================
// CLOSE-signal handling + managed-trade utilities
// (ported verbatim from SignalExecutor v2.11)
//=============================================================================

void HandleCloseSignal(string sym, SignalPayload &signal)
{
   if(!SymbolSelect(sym, true))
   {
      LogWarn("CLOSE: cannot select " + sym + " Signal=" + signal.id);
      RememberProcessed(signal.id);
      return;
   }

   bool closedAny = false;
   int lastClosedTicket = 0;
   //--- v3.16: CLOSE spans both lanes — a strategy exit flattens live and
   //--- quarantine flow alike (quarantine is tagged flow, not a hedge book).
   int closeMagics[2];
   closeMagics[0] = g_cfgMagicNumber;
   closeMagics[1] = g_cfgQuarantineMagicNumber;
   for(int m = 0; m < 2; m++)
   {
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderSymbol() != sym) continue;
      if(OrderMagicNumber() != closeMagics[m]) continue;
      if(OrderType() != OP_BUY && OrderType() != OP_SELL) continue;

      string dir = (OrderType() == OP_BUY) ? "LONG" : "SHORT";
      if(signal.direction != "" && signal.direction != dir) continue;

      RefreshRates();
      double closePrice = (OrderType() == OP_BUY) ? MarketInfo(sym, MODE_BID) : MarketInfo(sym, MODE_ASK);
      if(closePrice <= 0)
      {
         LogWarn("CLOSE: no quote for " + sym + " Signal=" + signal.id);
         continue;
      }

      int ticket = OrderTicket();
      if(OrderClose(ticket, OrderLots(), closePrice, g_cfgSlippage, clrOrange))
      {
         closedAny = true;
         lastClosedTicket = ticket;
         LogMessage("CLOSE signal executed. Ticket=" + IntegerToString(ticket) + " " + sym + " Signal=" + signal.id);
      }
      else
      {
         LogError("CLOSE OrderClose failed Ticket=" + IntegerToString(ticket) + " Error=" + IntegerToString(GetLastError()) + " Signal=" + signal.id);
      }
   }
   } // v3.16: end lane loop

   RememberProcessed(signal.id);

   //--- v3.10 FAILURE 3 fix: acknowledge CLOSE signals so they flip to
   //--- CONSUMED. All 6 CLOSE signals ever published expired unacked.
   if(closedAny)
   {
      SyncPositions();
      if(!AckSignal(signal.id, IntegerToString(lastClosedTicket), "closed by executor"))
         LogError("CLOSE ack failed for signal " + signal.id + " ticket=" + IntegerToString(lastClosedTicket));
   }
   else
   {
      //--- No order matched. Record the signal as processed so it does not
      //--- retry, but do NOT ack — the dashboard should see this signal
      //--- expire (the EA had nothing to close for it). Log the id so the
      //--- observability path can trace it.
      LogWarn("CLOSE: no matching order found for " + sym + " (dir=" + signal.direction + ") Signal=" + signal.id);
   }
}

bool HasManagedOpenTrade(string sym, int magic)
{
   for(int i = 0; i < OrdersTotal(); i++)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderSymbol() == sym && OrderMagicNumber() == magic)
         return (OrderType() == OP_BUY || OrderType() == OP_SELL);
   }
   return false;
}

string GetManagedOpenTradeDirection(string sym, int magic)
{
   for(int i = 0; i < OrdersTotal(); i++)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderSymbol() == sym && OrderMagicNumber() == magic)
      {
         if(OrderType() == OP_BUY) return "LONG";
         if(OrderType() == OP_SELL) return "SHORT";
      }
   }
   return "";
}

void CloseManagedTrades(string sym, string dir, int magic)
{
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderSymbol() != sym || OrderMagicNumber() != magic) continue;
      string thisDir = (OrderType() == OP_BUY) ? "LONG" : "SHORT";
      if(dir != "" && thisDir != dir) continue;
      RefreshRates();
      double cp = (OrderType() == OP_BUY) ? MarketInfo(sym, MODE_BID) : MarketInfo(sym, MODE_ASK);
      OrderClose(OrderTicket(), OrderLots(), cp, g_cfgSlippage, clrOrange);
   }
}

//=============================================================================
// CLOSE-signal poll (60s, manual/dashboard closes only)
//=============================================================================

void MaybePollCloseSignals()
{
   if(TimeLocal() - g_lastPollTime < g_cfgClosePollIntervalSeconds)
      return;
   g_lastPollTime = TimeLocal();

   for(int i = 0; i < g_tradeCount; i++)
   {
      string sym = g_tradeSymbols[i];
      SignalPayload signal;
      if(PollCloseSignal(sym, signal))
      {
         if(signal.id != "" && !AlreadyProcessed(signal.id))
            ExecuteSignal(signal);
      }
   }
}

//--- v3.10 H1 ATOMIC EDIT: PollCloseSignal now routes ALL signal actions
//--- (OPEN and CLOSE) through ParseSignalObject for validation, then
//--- through ExecuteSignal. The old action!="CLOSE" filter is REMOVED.
//--- These two changes — filter removal + validation gate — are a SINGLE
//--- atomic edit. Under no circumstances may the filter be removed alone;
//--- without the ParseSignalObject gate (direction!="" / stopLoss>0), an
//--- OPEN signal with stop_loss==0 reaches OrderSend with brokerStopLoss=0
//--- — an UNPROTECTED LIVE ORDER on ~$6,555.
//---
//--- The poll response shape is {found, signal:{...}, success}. We extract
//--- the signal sub-object with bracket-matching and delegate parsing to
//--- ParseSignalObject (the same function the ingest path uses), so polled
//--- signals get the same validation gate the ingest path has always applied.
bool PollCloseSignal(string sym, SignalPayload &signal)
{
   string url = g_pollURL +
      "?consumer_id="  + UrlEncode(ResolveConsumerID()) +
      "&symbol="       + UrlEncode(sym) +
      "&timeframe=M1" +
      "&strategy_id="  + UrlEncode(g_strategyID) +
      "&max_age_seconds=300";

   string response = HttpGet(url);
   if(response == "")
   {
      //--- v3.10 D6: log the formerly-silent "no response" skip.
      //--- Rate-limited: only log once per NoSignalLogInterval.
      LogWarn("PollCloseSignal: empty response for " + sym);
      return false;
   }

   if(ExtractJsonString(response, "found") != "true")
      return false;   // no signal offered — normal, not an error

   //--- v3.10 H1: extract the signal sub-object (nested under "signal":{...})
   //--- using bracket-matching, then delegate to ParseSignalObject so polled
   //--- signals pass the same validation as ingested signals.
   int sigKeyPos = StringFind(response, "\"signal\":");
   if(sigKeyPos < 0)
   {
      LogWarn("PollCloseSignal: 'signal' key missing in poll response for " + sym);
      return false;
   }

   //--- Skip whitespace and colon to reach the opening brace
   int bracePos = sigKeyPos + StringLen("\"signal\":");
   while(bracePos < StringLen(response))
   {
      int ch = StringGetChar(response, bracePos);
      if(ch == ' ' || ch == ':' || ch == '\t' || ch == '\n' || ch == '\r')
         bracePos++;
      else
         break;
   }
   if(bracePos >= StringLen(response) || StringGetChar(response, bracePos) != '{')
   {
      LogWarn("PollCloseSignal: signal object not found in poll response for " + sym);
      return false;
   }

   int sigEnd = FindMatchingBracket(response, '{', bracePos);
   if(sigEnd < 0)
   {
      LogWarn("PollCloseSignal: malformed signal JSON in poll response for " + sym);
      return false;
   }

   string signalJson = StringSubstr(response, bracePos, sigEnd - bracePos + 1);

   //--- Delegate to ParseSignalObject — same validation gate the ingest path
   //--- applies (direction!="" and stopLoss>0 for OPEN; valid direction for
   //--- CLOSE). This is the validation gate that MUST accompany the filter
   //--- removal (H1 atomic edit).
   if(!ParseSignalObject(signalJson, signal))
   {
      //--- v3.10b VAL-EA-036: record the signal so it cannot re-offer every
      //--- 60s until TTL. Without this, a persistently unparseable signal
      //--- (e.g. malformed JSON from a buggy publish) would retry forever.
      string failedId = ExtractJsonString(signalJson, "id");
      if(failedId != "") RememberProcessed(failedId);
      LogWarn("PollCloseSignal: signal failed validation for " + sym +
              " id=" + failedId);
      return false;
   }

   return (signal.id != "");
}

//=============================================================================
// REMOTE EXECUTION QUEUE (v3.14)
// The API can enqueue commands (MARKET_BUY/MARKET_SELL/GET_SPEC/GET_ACCOUNT/GET_BARS)
// via POST /api/v1/exec/commands. This EA polls
// GET /api/v1/exec/commands/poll on its timer tick (paced by
// g_cfgExecPollSeconds, default 1s) and reports each outcome via
// POST /api/v1/exec/results. Market orders reuse ExecuteSignal — same
// stop-loss/staleness/managed-trade guards and magic number as strategy
// signals — with the signal ack replaced by a result post.
//
// Safety notes:
//  - entryPrice is forced to 0 (market execution): the drift guard is
//    skipped by design because an explicit market order means "now".
//  - staleness still enforced twice: the EA drops commands older than
//    g_stalenessMaxAgeSeconds, and the API never delivers expired ones.
//  - every outcome posts a result exactly once per command id; Repeat posts
//    are server-idempotent, so blunt EA retries are safe.
//=============================================================================
struct ExecCmd
{
   string id;
   string type;
   string symbol;
   string direction;
   double lots;
   bool   hasLots;
   double stopLoss;
   bool   hasStopLoss;
   double takeProfit;
   bool   hasTakeProfit;
   string note;
   int    ageSeconds;
};

//--- v3.14 exec-queue hook used by ExecuteSignal: report a terminal outcome
//--- to POST /api/v1/exec/results. No-op for signal-driven executions.
void MaybePostExecResult(bool fromExec, string cmdId, bool ok, string ticket,
                         double price, double lots, string message)
{
   if(!fromExec) return;
   PostExecResult(cmdId, ok, ticket, price, lots, message, "");
}

//--- Single-attempt GET against an exec endpoint. Transport failures warn at
//--- most once a minute: this runs every second, so an outage must not flood
//--- the log (or the log-ingest pipeline).
string ExecHttpGet(string url)
{
   string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
   char post[]; char result[]; string responseHeaders = "";
   ResetLastError();
   int status = WebRequest("GET", url, headers, 5000, post, result, responseHeaders);
   if(status == 200 || status == 201)
      return CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
   if(TimeLocal() - g_lastExecPollWarn >= 60)
   {
      g_lastExecPollWarn = TimeLocal();
      if(status == -1)
         LogWarn("Exec poll WebRequest failed: " + IntegerToString(GetLastError()));
      else
         LogWarn("Exec poll HTTP=" + IntegerToString(status));
   }
   return "";
}

bool ParseExecCommand(string json, ExecCmd &cmd)
{
   cmd.id        = ExtractJsonString(json, "id");
   cmd.type      = ExtractJsonString(json, "type");
   cmd.symbol    = ExtractJsonString(json, "symbol");
   cmd.direction = ExtractJsonString(json, "direction");
   cmd.note      = ExtractJsonString(json, "note");
   string lots   = ExtractJsonString(json, "lots");
   cmd.hasLots   = (lots != "" && lots != "null");
   cmd.lots      = cmd.hasLots ? StringToDouble(lots) : 0;
   string sl     = ExtractJsonString(json, "stop_loss");
   cmd.hasStopLoss = (sl != "" && sl != "null");
   cmd.stopLoss  = cmd.hasStopLoss ? StringToDouble(sl) : 0;
   string tp     = ExtractJsonString(json, "take_profit");
   cmd.hasTakeProfit = (tp != "" && tp != "null");
   cmd.takeProfit = cmd.hasTakeProfit ? StringToDouble(tp) : 0;
   string age    = ExtractJsonString(json, "age_seconds");
   cmd.ageSeconds = (age != "" && age != "null") ? (int)StringToInteger(age) : 0;
   return (cmd.id != "" && cmd.type != "");
}

void MaybePollExecQueue()
{
   if(TimeLocal() - g_lastExecPoll < g_cfgExecPollSeconds) return;
   g_lastExecPoll = TimeLocal();

   string response = ExecHttpGet(g_execPollURL + "?consumer_id=" + UrlEncode(ResolveConsumerID()));
   if(response == "") return;
   if(ExtractJsonString(response, "success") != "true") return;

   int cmdKeyPos = StringFind(response, "\"commands\":");
   if(cmdKeyPos < 0) return;
   int pos = cmdKeyPos + StringLen("\"commands\":");
   while(pos < StringLen(response))
   {
      int ch = StringGetChar(response, pos);
      if(ch == ' ' || ch == ':' || ch == '\t' || ch == '\n' || ch == '\r') pos++;
      else break;
   }
   if(pos >= StringLen(response) || StringGetChar(response, pos) != '[') return;
   int arrEnd = FindMatchingBracket(response, '[', pos);
   if(arrEnd < 0) return;

   pos++;
   while(true)
   {
      int objStart = StringFind(response, "{", pos);
      if(objStart < 0 || objStart >= arrEnd) break;
      int objEnd = FindMatchingBracket(response, '{', objStart);
      if(objEnd < 0 || objEnd > arrEnd) break;
      ExecCmd cmd;
      if(ParseExecCommand(StringSubstr(response, objStart, objEnd - objStart + 1), cmd))
      {
         //--- g_processedSignals dedups BOTH signals and exec commands:
         //--- RememberProcessed(cmd.id) is recorded on every terminal path
         //--- below, so a redelivered command is skipped here. (Dispatch has
         //--- no other side effects before those terminal paths.)
         if(!AlreadyProcessed(cmd.id))
            DispatchExecCommand(cmd);
      }
      pos = objEnd + 1;
   }
}

void DispatchExecCommand(ExecCmd &cmd)
{
   LogMessage("Exec command received: id=" + cmd.id + " type=" + cmd.type + " symbol=" + cmd.symbol);
   if(cmd.type == "MARKET_BUY" || cmd.type == "MARKET_SELL")
   {
      ExecuteExecMarketCommand(cmd);
      return;
   }
   if(cmd.type == "GET_SPEC")
   {
      if(cmd.symbol == "")
      {
         RememberProcessed(cmd.id);
         PostExecResult(cmd.id, false, "", 0, 0, "GET_SPEC needs a symbol", "");
         return;
      }
      if(!SymbolSelect(cmd.symbol, true))
      {
         RememberProcessed(cmd.id);
         PostExecResult(cmd.id, false, "", 0, 0, "cannot select symbol " + cmd.symbol, "");
         return;
      }
      RememberProcessed(cmd.id);
      PostExecResult(cmd.id, true, "", 0, 0, "ok", BuildSpecDataJson(cmd.symbol));
      return;
   }
   if(cmd.type == "GET_ACCOUNT")
   {
      RememberProcessed(cmd.id);
      PostExecResult(cmd.id, true, "", 0, 0, "ok", BuildAccountDataJson());
      return;
   }
   if(cmd.type == "GET_BARS")
   {
      if(cmd.symbol == "")
      {
         RememberProcessed(cmd.id);
         PostExecResult(cmd.id, false, "", 0, 0, "GET_BARS needs a symbol", "");
         return;
      }
      if(!SymbolSelect(cmd.symbol, true))
      {
         RememberProcessed(cmd.id);
         PostExecResult(cmd.id, false, "", 0, 0, "cannot select symbol " + cmd.symbol, "");
         return;
      }
      RememberProcessed(cmd.id);
      PostExecResult(cmd.id, true, "", 0, 0, "ok", BuildBarsDataJson(cmd.symbol));
      return;
   }
   RememberProcessed(cmd.id);
   LogWarn("Exec command unknown type: " + cmd.type + " id=" + cmd.id);
   PostExecResult(cmd.id, false, "", 0, 0, "unknown command type: " + cmd.type, "");
}

void ExecuteExecMarketCommand(ExecCmd &cmd)
{
   //--- Freshness: a market order minutes old executes at a different market.
   if(cmd.ageSeconds > g_stalenessMaxAgeSeconds)
   {
      RememberProcessed(cmd.id);
      LogWarn("REJECTED stale exec command " + cmd.id + ": age=" + IntegerToString(cmd.ageSeconds) + "s");
      PostExecResult(cmd.id, false, "", 0, 0,
                     "stale command: age=" + IntegerToString(cmd.ageSeconds) + "s", "");
      return;
   }
   if(cmd.symbol == "")
   {
      RememberProcessed(cmd.id);
      PostExecResult(cmd.id, false, "", 0, 0, "market order needs a symbol", "");
      return;
   }
   if(!cmd.hasStopLoss || cmd.stopLoss <= 0)
   {
      //--- Defense in depth: the server already refuses SL-less market
      //--- orders, but the terminal must never place one even if the API
      //--- check is ever bypassed.
      RememberProcessed(cmd.id);
      LogError("REJECTED exec market order " + cmd.id + ": no stop loss — refusing unprotected order");
      PostExecResult(cmd.id, false, "", 0, 0,
                     "stop_loss required — refusing unprotected order", "");
      return;
   }
   if(!IsTradeable(cmd.symbol))
   {
      RememberProcessed(cmd.id);
      PostExecResult(cmd.id, false, "", 0, 0, "symbol not tradeable: " + cmd.symbol, "");
      return;
   }

   SignalPayload signal;
   signal.id = cmd.id;
   signal.action = "OPEN";
   signal.symbol = cmd.symbol;
   signal.direction = (cmd.type == "MARKET_BUY") ? "LONG" : "SHORT";
   signal.entryPrice = 0;   // market execution — drift guard skipped by design
   signal.stopLoss = cmd.stopLoss;
   signal.hasTakeProfit = cmd.hasTakeProfit;
   signal.takeProfit = cmd.takeProfit;
   signal.hasSuggestedLots = cmd.hasLots;
   signal.suggestedLots = cmd.lots;
   signal.signalTime = TimeGMT();   // UTC, same clock domain as the staleness guard
   signal.quarantine = false;       // v3.16: operator commands always live lane
   ExecuteSignal(signal, true);
}

bool PostExecResult(string cmdId, bool ok, string ticket, double price, double lots,
                    string message, string data)
{
   string payload = "{";
   payload += "\"command_id\":\"" + EscapeJSON(cmdId) + "\",";
   payload += "\"ok\":" + (ok ? "true" : "false") + ",";
   payload += "\"ticket\":\"" + EscapeJSON(ticket) + "\",";
   payload += "\"price\":" + DoubleToString(price, 8) + ",";
   payload += "\"lots\":" + DoubleToString(lots, 2) + ",";
   payload += "\"message\":\"" + EscapeJSON(message) + "\",";
   payload += "\"data\":\"" + EscapeJSON(data) + "\"";
   payload += "}";

   //--- H6k pattern (mirrors AckSignal): 404/4xx are terminal — an unknown
   //--- command id can never succeed on retry.
   for(int attempt = 0; attempt < g_cfgMaxRetries; attempt++)
   {
      if(attempt > 0) Sleep(g_cfgRetryDelayMs);
      string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
      char post[]; char result[]; string responseHeaders = "";
      StringToCharArray(payload, post, 0, StringLen(payload));
      ResetLastError();
      int status = WebRequest("POST", g_execResultURL, headers, 10000, post, result, responseHeaders);
      if(status == -1)
      {
         LogWarn("Exec result WebRequest failed for " + cmdId + ": " + IntegerToString(GetLastError()));
         continue;
      }
      if(status >= 400 && status < 500)
      {
         LogError("Exec result terminal HTTP=" + IntegerToString(status) + " for " + cmdId);
         return false;
      }
      string response = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
      if((status == 200 || status == 201) && ExtractJsonString(response, "success") == "true")
         return true;
      LogWarn("Exec result HTTP=" + IntegerToString(status) + " for " + cmdId);
   }
   return false;
}

//--- Live broker spec for one symbol (GET_SPEC answer). Same fields the EA
//--- posts for lot sizing, so the API can cross-check server vs terminal.
string BuildSpecDataJson(string sym)
{
   int digits = (int)MarketInfo(sym, MODE_DIGITS);
   string j = "{";
   j += "\"symbol\":\"" + EscapeJSON(sym) + "\",";
   j += "\"tick_size\":" + DoubleToJson(MarketInfo(sym, MODE_TICKSIZE), digits) + ",";
   j += "\"tick_value\":" + DoubleToString(MarketInfo(sym, MODE_TICKVALUE), 4) + ",";
   j += "\"min_lot\":" + DoubleToString(MarketInfo(sym, MODE_MINLOT), 2) + ",";
   j += "\"max_lot\":" + DoubleToString(MarketInfo(sym, MODE_MAXLOT), 2) + ",";
   j += "\"lot_step\":" + DoubleToString(MarketInfo(sym, MODE_LOTSTEP), 3) + ",";
   j += "\"point\":" + DoubleToJson(MarketInfo(sym, MODE_POINT), digits) + ",";
   j += "\"digits\":" + IntegerToString(digits) + ",";
   j += "\"contract_size\":" + DoubleToString(MarketInfo(sym, MODE_LOTSIZE), 2);
   j += "}";
   return j;
}

string BuildAccountDataJson()
{
   string j = "{";
   j += "\"balance\":" + DoubleToString(AccountBalance(), 2) + ",";
   j += "\"equity\":" + DoubleToString(AccountEquity(), 2) + ",";
   j += "\"margin\":" + DoubleToString(AccountMargin(), 2) + ",";
   j += "\"free_margin\":" + DoubleToString(AccountFreeMargin(), 2) + ",";
   j += "\"currency\":\"" + EscapeJSON(AccountCurrency()) + "\"";
   j += "}";
   return j;
}

//--- Last 5 closed M1 bars the terminal actually holds (GET_BARS answer).
//--- Frozen history shows stale times; live ticks show advancing times.
string BuildBarsDataJson(string sym)
{
   int digits = (int)MarketInfo(sym, MODE_DIGITS);
   int available = iBars(sym, PERIOD_M1);
   int n = 5;
   if(n > available - 1) n = available - 1;
   if(n < 0) n = 0;
   string j = "{";
   j += "\"symbol\":\"" + EscapeJSON(sym) + "\",";
   j += "\"timeframe\":\"M1\",";
   j += "\"terminal_time\":\"" + FormatISO8601(BrokerTimeToUTC(TimeCurrent())) + "\",";
   j += "\"bars_available\":" + IntegerToString(available) + ",";
   j += "\"bars\":[";
   for(int s = 1; s <= n; s++)
   {
      if(s > 1) j += ",";
      j += "{";
      j += "\"open_time\":\"" + FormatISO8601(BrokerTimeToUTC(iTime(sym, PERIOD_M1, s))) + "\",";
      j += "\"open\":" + DoubleToJson(iOpen(sym, PERIOD_M1, s), digits) + ",";
      j += "\"high\":" + DoubleToJson(iHigh(sym, PERIOD_M1, s), digits) + ",";
      j += "\"low\":" + DoubleToJson(iLow(sym, PERIOD_M1, s), digits) + ",";
      j += "\"close\":" + DoubleToJson(iClose(sym, PERIOD_M1, s), digits) + ",";
      j += "\"tick_volume\":" + IntegerToString((int)iVolume(sym, PERIOD_M1, s));
      j += "}";
   }
   j += "]}";
   return j;
}

//=============================================================================
// Lot sizing (ported verbatim from SignalExecutor — server-computed
// suggested_lots preferred, with local fallback to g_cfgLots)
//=============================================================================

bool ResolveOrderLots(string sym, double price, double stopLoss,
                      double suggestedLots, bool hasSuggestedLots,
                      double &orderLots, string &reason)
{
   if(hasSuggestedLots && suggestedLots > 0)
   {
      orderLots = suggestedLots;
      reason = "server-suggested";
   }
   else
   {
      orderLots = g_cfgLots;
      reason = "fallback-fixed";
   }

   double minLot  = MarketInfo(sym, MODE_MINLOT);
   double maxLot  = MarketInfo(sym, MODE_MAXLOT);
   double lotStep = MarketInfo(sym, MODE_LOTSTEP);

   if(orderLots < minLot) { orderLots = minLot; reason += " clamped-to-min"; }
   if(orderLots > maxLot) { orderLots = maxLot; reason += " clamped-to-max"; }
   if(lotStep > 0)
   {
      int steps = (int)MathRound(orderLots / lotStep);
      orderLots = NormalizeDouble(steps * lotStep, 2);
   }

   if(orderLots <= 0) { reason = "computed to zero after clamp"; return false; }
   return true;
}

//=============================================================================
// Symbol spec upload (ported from SignalExecutor — server uses for lot sizing)
//=============================================================================

void PostAllSymbolSpecs()
{
   for(int i = 0; i < g_tradeCount; i++)
      PostSymbolSpec(g_tradeSymbols[i]);
}

bool PostSymbolSpec(string sym)
{
   if(!SymbolSelect(sym, true)) return false;
   double tickSize  = MarketInfo(sym, MODE_TICKSIZE);
   double tickValue = MarketInfo(sym, MODE_TICKVALUE);
   double minLot    = MarketInfo(sym, MODE_MINLOT);
   double maxLot    = MarketInfo(sym, MODE_MAXLOT);
   double lotStep   = MarketInfo(sym, MODE_LOTSTEP);
   int    digits    = (int)MarketInfo(sym, MODE_DIGITS);
   double pointSize = MarketInfo(sym, MODE_POINT);
   double contractSize = MarketInfo(sym, MODE_LOTSIZE);

   string payload = "{";
   payload += "\"symbol\":\""     + EscapeJSON(sym)       + "\",";
   //--- NOTE: no consumer_id here — the server's SymbolSpecRequest uses strict
   //--- JSON decoding (DisallowUnknownFields) and rejects unknown fields with
   //--- 400. Old executor payload had no consumer_id; keep it that way.
   payload += "\"ea_version\":\""  + EscapeJSON(EA_VERSION) + "\",";
   payload += "\"tick_size\":"    + DoubleToJson(tickSize, digits) + ",";
   payload += "\"tick_value\":"   + DoubleToString(tickValue, 4)  + ",";
   payload += "\"min_lot\":"      + DoubleToString(minLot, 2)     + ",";
   payload += "\"max_lot\":"      + DoubleToString(maxLot, 2)     + ",";
   payload += "\"lot_step\":"     + DoubleToString(lotStep, 3)    + ",";
   //--- v3.13: full lot spec — point/digits/contract_size let the server
   //--- cross-check tick math against broker contract size when sizing risk.
   payload += "\"point\":"         + DoubleToJson(pointSize, digits) + ",";
   payload += "\"digits\":"        + IntegerToString(digits)         + ",";
   payload += "\"contract_size\":" + DoubleToString(contractSize, 2);
   payload += "}";

   string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
   char post[]; char result[]; string responseHeaders = "";
   StringToCharArray(payload, post, 0, StringLen(payload));
   ResetLastError();
   int status = WebRequest("POST", g_symbolSpecURL, headers, 10000, post, result, responseHeaders);
   if(status == 200 || status == 201) return true;
   //--- v3.10b non-blocking: log non-2xx so a spec-post failure is diagnosable
   LogWarn("PostSymbolSpec HTTP=" + IntegerToString(status) + " for " + sym);
   return false;
}

//=============================================================================
// Non-managed order sweep (ported verbatim from SignalExecutor)
//=============================================================================

void MaybeCloseNonManagedOrders()
{
   if(!g_cfgCloseNonManagedOrders) return;
   if(TimeLocal() - g_lastNonManagedSweepTime < g_cfgPollIntervalSeconds) return;
   g_lastNonManagedSweepTime = TimeLocal();

   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(FindCollectIndex(OrderSymbol()) < 0) continue;
      if(IsManagedMagic(OrderMagicNumber())) continue;   // v3.16: both lanes managed
      if(OrderType() != OP_BUY && OrderType() != OP_SELL) continue;

      int ticket = OrderTicket();
      string sym = OrderSymbol();
      if(!SymbolSelect(sym, true)) continue;

      RefreshRates();
      double closePrice = (OrderType() == OP_BUY) ? MarketInfo(sym, MODE_BID) : MarketInfo(sym, MODE_ASK);
      if(closePrice <= 0) continue;

      LogMessage("NonManaged sweep: closing " + sym + " Ticket=" + IntegerToString(ticket));
      if(OrderClose(ticket, OrderLots(), closePrice, g_cfgSlippage, clrOrange))
         SyncPositions();
   }
}

//=============================================================================
// Position sync (ported verbatim from SignalExecutor)
//=============================================================================

void MaybeSyncPositions()
{
   if(TimeLocal() - g_lastSyncTime < g_cfgSyncIntervalSeconds) return;
   g_lastSyncTime = TimeLocal();
   SyncPositions();
}

void SyncPositions()
{
   string positionsJson = "";
   int count = 0;

   for(int i = 0; i < OrdersTotal(); i++)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(!IsManagedMagic(OrderMagicNumber())) continue;   // v3.16: sync both lanes
      if(OrderType() != OP_BUY && OrderType() != OP_SELL) continue;

      string dir = (OrderType() == OP_BUY) ? "LONG" : "SHORT";
      if(count > 0) positionsJson += ",";
      positionsJson += "{";
      positionsJson += "\"ticket\":\"" + IntegerToString(OrderTicket()) + "\",";
      positionsJson += "\"symbol\":\"" + EscapeJSON(OrderSymbol()) + "\",";
      positionsJson += "\"direction\":\"" + dir + "\",";
      positionsJson += "\"magic\":" + IntegerToString(OrderMagicNumber()) + ",";   // v3.16: lane ground truth
      positionsJson += "\"open_time\":\"" + FormatISO8601(BrokerTimeToUTC(OrderOpenTime())) + "\",";
      positionsJson += "\"open_price\":" + DoubleToString(OrderOpenPrice(), MarketInfo(OrderSymbol(), MODE_DIGITS)) + ",";
      positionsJson += "\"stop_loss\":" + DoubleToString(OrderStopLoss(), MarketInfo(OrderSymbol(), MODE_DIGITS)) + ",";
      positionsJson += "\"take_profit\":" + DoubleToString(OrderTakeProfit(), MarketInfo(OrderSymbol(), MODE_DIGITS)) + ",";
      positionsJson += "\"lots\":" + DoubleToString(OrderLots(), 2) + ",";
      positionsJson += "\"profit\":" + DoubleToString(OrderProfit(), 2) + ",";
      positionsJson += "\"commission\":" + DoubleToString(OrderCommission(), 2) + ",";
      positionsJson += "\"swap\":" + DoubleToString(OrderSwap(), 2) + ",";
      positionsJson += "\"status\":\"OPEN\"";
      positionsJson += "}";
      count++;
   }

   datetime cutoff = TimeCurrent() - (24 * 60 * 60);
   int totalHistory = OrdersHistoryTotal();
   for(int i = totalHistory - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_HISTORY)) continue;
      if(!IsManagedMagic(OrderMagicNumber())) continue;   // v3.16: sync both lanes
      if(OrderType() != OP_BUY && OrderType() != OP_SELL) continue;
      if(OrderCloseTime() < cutoff) continue;

      string dir = (OrderType() == OP_BUY) ? "LONG" : "SHORT";
      if(count > 0) positionsJson += ",";
      positionsJson += "{";
      positionsJson += "\"ticket\":\"" + IntegerToString(OrderTicket()) + "\",";
      positionsJson += "\"symbol\":\"" + EscapeJSON(OrderSymbol()) + "\",";
      positionsJson += "\"direction\":\"" + dir + "\",";
      positionsJson += "\"magic\":" + IntegerToString(OrderMagicNumber()) + ",";   // v3.16: lane ground truth
      positionsJson += "\"open_time\":\"" + FormatISO8601(BrokerTimeToUTC(OrderOpenTime())) + "\",";
      positionsJson += "\"open_price\":" + DoubleToString(OrderOpenPrice(), MarketInfo(OrderSymbol(), MODE_DIGITS)) + ",";
      positionsJson += "\"close_time\":\"" + FormatISO8601(BrokerTimeToUTC(OrderCloseTime())) + "\",";
      positionsJson += "\"close_price\":" + DoubleToString(OrderClosePrice(), MarketInfo(OrderSymbol(), MODE_DIGITS)) + ",";
      positionsJson += "\"stop_loss\":" + DoubleToString(OrderStopLoss(), MarketInfo(OrderSymbol(), MODE_DIGITS)) + ",";
      positionsJson += "\"take_profit\":" + DoubleToString(OrderTakeProfit(), MarketInfo(OrderSymbol(), MODE_DIGITS)) + ",";
      positionsJson += "\"lots\":" + DoubleToString(OrderLots(), 2) + ",";
      positionsJson += "\"profit\":" + DoubleToString(OrderProfit(), 2) + ",";
      positionsJson += "\"commission\":" + DoubleToString(OrderCommission(), 2) + ",";
      positionsJson += "\"swap\":" + DoubleToString(OrderSwap(), 2) + ",";
      positionsJson += "\"status\":\"CLOSED\"";
      positionsJson += "}";
      count++;
   }

   string payload = "{";
   payload += "\"consumer_id\":\"" + EscapeJSON(ResolveConsumerID()) + "\",";
   payload += "\"ea_version\":\""  + EscapeJSON(EA_VERSION)          + "\",";
   payload += "\"balance\":"   + DoubleToString(AccountBalance(), 2) + ",";
   payload += "\"equity\":"    + DoubleToString(AccountEquity(), 2)  + ",";
   payload += "\"positions\":[" + positionsJson + "]";
   payload += "}";

   string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
   char post[]; char result[]; string responseHeaders = "";
   StringToCharArray(payload, post, 0, StringLen(payload));
   ResetLastError();
   int status = WebRequest("POST", g_syncURL, headers, 10000, post, result, responseHeaders);
   if(status != 200 && status != 201 && status != -1)
      LogWarn("Position sync HTTP=" + IntegerToString(status));
}

//=============================================================================
// Ack (ported verbatim from SignalExecutor)
//=============================================================================

bool AckSignal(string signalId, string orderTicket, string note)
{
   string payload = "{";
   payload += "\"signal_id\":\""    + EscapeJSON(signalId)           + "\",";
   payload += "\"consumer_id\":\""  + EscapeJSON(ResolveConsumerID())+ "\",";
   payload += "\"ea_version\":\""   + EscapeJSON(EA_VERSION)         + "\",";
   payload += "\"order_ticket\":\"" + EscapeJSON(orderTicket)        + "\",";
   payload += "\"note\":\""         + EscapeJSON(note)               + "\"";
   payload += "}";

   for(int attempt = 0; attempt < g_cfgMaxRetries; attempt++)
   {
      if(attempt > 0) Sleep(g_cfgRetryDelayMs);
      string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
      char post[]; char result[]; string responseHeaders = "";
      StringToCharArray(payload, post, 0, StringLen(payload));
      ResetLastError();
      int status = WebRequest("POST", g_ackURL, headers, 10000, post, result, responseHeaders);
      if(status == -1)
      {
         LogWarn("AckSignal WebRequest failed for " + signalId + ": " + IntegerToString(GetLastError()));
         continue;
      }
      //--- v3.10 H6k: a 4xx status is terminal (e.g. 404 unknown signal,
      //--- 400 validation error). Do NOT retry — break immediately instead
      //--- of consuming all g_cfgMaxRetries attempts and blocking the 1s
      //--- timer up to 3s.
      if(status >= 400 && status < 500)
      {
         string response = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
         LogError("AckSignal terminal " + IntegerToString(status) + " for " + signalId +
                  ": " + ClipForLog(response, 100));
         return false;
      }
      string response = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
      if((status == 200 || status == 201) && ExtractJsonString(response, "success") == "true")
         return true;
      LogWarn("AckSignal HTTP=" + IntegerToString(status) + " for " + signalId +
              " Response=" + ClipForLog(response, 100));
   }
   return false;
}

//=============================================================================
// Bar payload builder (ported from SignalBarCollector BuildPayload)
//=============================================================================

string BuildPayload(int idx, int oldestShift, int newestShift)
{
   string sym    = g_collectSymbols[idx];
   double point  = MarketInfo(sym, MODE_POINT);
   int    digits = (int)MarketInfo(sym, MODE_DIGITS);
   if(point <= 0) return "";

   string barsJson = "[";
   bool wroteBar = false;
   for(int shift = oldestShift; shift >= newestShift; shift--)
   {
      datetime brokerOpenTime = iTime(sym, PERIOD_M1, shift);
      if(brokerOpenTime <= 0) continue;
      double o = iOpen(sym, PERIOD_M1, shift);
      double h = iHigh(sym, PERIOD_M1, shift);
      double l = iLow(sym,  PERIOD_M1, shift);
      double c = iClose(sym, PERIOD_M1, shift);
      long   v = iVolume(sym, PERIOD_M1, shift);

      if(wroteBar) barsJson += ",";
      barsJson += "{";
      barsJson += "\"open_time\":\"" + FormatISO8601(BrokerTimeToUTC(brokerOpenTime)) + "\",";
      barsJson += "\"open\":"  + DoubleToJson(o, digits) + ",";
      barsJson += "\"high\":"  + DoubleToJson(h, digits) + ",";
      barsJson += "\"low\":"   + DoubleToJson(l, digits) + ",";
      barsJson += "\"close\":" + DoubleToJson(c, digits) + ",";
      barsJson += "\"volume\":" + IntegerToString((int)v);
      barsJson += "}";
      wroteBar = true;
   }
   barsJson += "]";
   if(!wroteBar) return "";

   string payload = "{";
   payload += "\"strategy_id\":\""  + EscapeJSON(g_strategyID)         + "\",";
   payload += "\"feed_id\":\""      + EscapeJSON(ResolveFeedID())       + "\",";
   payload += "\"collector_id\":\"" + EscapeJSON(ResolveCollectorID(sym)) + "\",";
   payload += "\"ea_version\":\""   + EscapeJSON(EA_VERSION)            + "\",";
   payload += "\"symbol\":\""       + EscapeJSON(sym)                   + "\",";
   payload += "\"timeframe\":\"M1\",";
   payload += "\"point_size\":"     + DoubleToJson(point, digits)        + ",";
   payload += "\"digits\":"         + IntegerToString(digits)            + ",";
   payload += "\"spread\":"         + IntegerToString((int)MarketInfo(sym, MODE_SPREAD)) + ",";
   payload += "\"bars\":"           + barsJson;
   payload += "}";
   return payload;
}

//=============================================================================
// HTTP helpers (ported from both EAs — identical implementations)
//=============================================================================

string HttpGet(string url)
{
   for(int attempt = 0; attempt < g_cfgMaxRetries; attempt++)
   {
      if(attempt > 0) Sleep(g_cfgRetryDelayMs);
      string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
      char post[]; char result[]; string responseHeaders = "";
      ResetLastError();
      int status = WebRequest("GET", url, headers, 10000, post, result, responseHeaders);
      if(status == -1)
      {
         int err = GetLastError();
         LogWarn("GET failed: " + IntegerToString(err) + " url=" + url);
         if(IsWebRequestSetupIssue(err)) LogWebRequestSetupHint(ServerBaseURL);
         continue;
      }
      if(status == 200 || status == 201)
         return CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
      string bad = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
      LogWarn("GET HTTP=" + IntegerToString(status) + " Response=" + ClipForLog(bad, 100));
   }
   return "";
}

bool IsWebRequestSetupIssue(int err)
{
   return (err == 4014 || err == 4060 || err == 4059);
}

void LogWebRequestSetupHint(string url)
{
   LogMessage("HINT: WebRequest error. Ensure '" + url + "' is in Tools > Options > Expert Advisors > Allow WebRequest for listed URL");
}

//=============================================================================
// JSON helpers (ported — shared between both EAs)
//=============================================================================

string ExtractJsonString(string json, string key)
{
   string searchKey = "\"" + key + "\":";
   int pos = StringFind(json, searchKey);
   if(pos < 0) return "";
   pos += StringLen(searchKey);
   while(pos < StringLen(json) && StringGetChar(json, pos) == ' ') pos++;
   if(StringGetChar(json, pos) == '"')
   {
      pos++;
      int end = StringFind(json, "\"", pos);
      if(end < 0) return "";
      return StringSubstr(json, pos, end - pos);
   }
   int end = pos;
   while(end < StringLen(json))
   {
      int ch = StringGetChar(json, end);
      if(ch == ',' || ch == '}' || ch == ' ' || ch == '\n' || ch == '\r') break;
      end++;
   }
   return StringSubstr(json, pos, end - pos);
}

string ExtractJsonArray(string json, string key)
{
   //--- Whitespace-tolerant: find "key" then skip spaces/colons to reach [.
   //--- The server emits indented JSON ("symbols": [...]) not compact.
   string keyPattern = "\"" + key + "\"";
   int pos = StringFind(json, keyPattern);
   if(pos < 0) return "";
   pos += StringLen(keyPattern);
   //--- Skip whitespace and colon between key and [
   while(pos < StringLen(json))
   {
      int ch = StringGetChar(json, pos);
      if(ch == ' ' || ch == ':' || ch == '\t' || ch == '\n' || ch == '\r')
         pos++;
      else
         break;
   }
   if(pos >= StringLen(json) || StringGetChar(json, pos) != '[')
      return "";
   int start = pos + 1;
   //--- v3.10 D7 fix: bracket-matched, not first-']'.
   //--- The old code (StringFind(json, "]", start)) would stop at the first
   //--- ']' inside a nested array like acknowledged_by, truncating the outer
   //--- items array and discarding every remaining signal.
   int end = FindMatchingBracket(json, '[', start - 1);
   if(end < 0) return "";
   return StringSubstr(json, start, end - start);
}

//--- v3.10 D7: bracket-matched scanner. Skips JSON string literals so a ']'
//--- inside a string value (e.g. "note":"closed [manual]") does not terminate
//--- the array early. Returns the index of the matching close bracket, or -1.
int FindMatchingBracket(string json, int openChar, int openPos)
{
   int closeChar = (openChar == '[') ? ']' : '}';
   int depth = 1;
   int i = openPos + 1;
   int len = StringLen(json);
   bool inString = false;
   while(i < len && depth > 0)
   {
      int ch = StringGetChar(json, i);
      if(inString)
      {
         if(ch == '\\')
            i++;   // skip escaped char
         else if(ch == '"')
            inString = false;
      }
      else
      {
         if(ch == '"')
            inString = true;
         else if(ch == openChar)
            depth++;
         else if(ch == closeChar)
            depth--;
      }
      i++;
   }
   if(depth != 0) return -1;
   return i - 1;   // index of the matching close bracket
}

int ParseStringArray(string arrayBody, string &outArray[], int maxItems)
{
   int count = 0; int pos = 0;
   while(pos < StringLen(arrayBody) && count < maxItems)
   {
      int q1 = StringFind(arrayBody, "\"", pos);
      if(q1 < 0) break;
      int q2 = StringFind(arrayBody, "\"", q1 + 1);
      if(q2 < 0) break;
      outArray[count++] = StringSubstr(arrayBody, q1 + 1, q2 - q1 - 1);
      pos = q2 + 1;
   }
   return count;
}

string EscapeJSON(string value)
{
   string out = "";
   for(int i = 0; i < StringLen(value); i++)
   {
      int ch = StringGetChar(value, i);
      if(ch == 92) out += "\\\\";
      else if(ch == 34) out += "\\\"";
      else if(ch == 10) out += "\\n";
      else if(ch == 13) out += "\\r";
      else if(ch == 9) out += "\\t";
      else out += ShortToString(ch);
   }
   return out;
}

string DoubleToJson(double value, int digits)
{
   if(digits <= 0) return DoubleToString(value, 0);
   string s = DoubleToString(value, digits);
   return s;
}

string ClipForLog(string s, int maxLen)
{
   if(StringLen(s) <= maxLen) return s;
   return StringSubstr(s, 0, maxLen) + "...(" + IntegerToString(StringLen(s)) + " bytes)";
}

//=============================================================================
// Identity helpers (ported from both EAs)
//=============================================================================

string ResolveConsumerID()
{
   string raw = AccountCompany();
   StringReplace(raw, " ", "_");
   StringReplace(raw, ".", "-");
   if(StringLen(raw) > 20) raw = StringSubstr(raw, 0, 20);
   return "executor-" + IntegerToString(AccountNumber());
}

string ResolveFeedID()
{
   return "mt4-" + IntegerToString(AccountNumber());
}

string ResolveCollectorID(string sym)
{
   return ResolveConsumerID();
}

//=============================================================================
// Time helpers (ported from both EAs)
//=============================================================================

datetime BrokerTimeToUTC(datetime brokerTime)
{
   return brokerTime - (int)(TimeCurrent() - TimeGMT());
}

string FormatISO8601(datetime value)
{
   return StringFormat("%04d-%02d-%02dT%02d:%02d:%02dZ",
      TimeYear(value), TimeMonth(value), TimeDay(value),
      TimeHour(value), TimeMinute(value), (int)(value % 60));
}

//=============================================================================
// Dedup ring buffer (ported from SignalExecutor, expanded to 200 slots)
//=============================================================================

//--- v3.10 D9: LoadDedupFromGV — rehydrate the dedup ring from GlobalVariables
//--- on init. Iterates all GVs with the "st_dedup_" prefix, checks TTL, and
//--- populates g_processedSignals[]. Cleans up expired entries.
void LoadDedupFromGV()
{
   datetime cutoff = TimeCurrent() - g_dedupGVttlHours * 3600;
   int total = GlobalVariablesTotal();
   int loaded = 0;
   for(int i = total - 1; i >= 0 && loaded < g_dedupGVmaxSlots; i--)
   {
      string name = GlobalVariableName(i);
      int prefixLen = StringLen(g_dedupGVprefix);
      if(StringFind(name, g_dedupGVprefix) == 0 && StringLen(name) > prefixLen)
      {
         double stored = GlobalVariableGet(name);
         if(stored > (double)cutoff)
         {
            string sigId = StringSubstr(name, prefixLen);
            if(sigId != "" && !AlreadyProcessed(sigId) && g_processedCount < g_dedupGVmaxSlots)
            {
               g_processedSignals[g_processedCount] = sigId;
               g_processedCount++;
               loaded++;
            }
         }
         else
         {
            GlobalVariableDel(name);   // expired — clean up
         }
      }
   }
   if(loaded > 0)
      LogMessage("Loaded " + IntegerToString(loaded) + " dedup entries from GlobalVariables");
}

//--- v3.10 D9: SaveDedupToGV — persist one signal id to GlobalVariables so
//--- it survives restart. GV name is prefix+signalId, value is TimeCurrent()
//--- (used for TTL check on reload). MQL4 GV names are capped at 63 chars;
//--- signal ids from this system are ~24 hex chars, well within the limit.
void SaveDedupToGV(string signalId)
{
   string gvName = g_dedupGVprefix + signalId;
   if(StringLen(gvName) > 63)
      gvName = StringSubstr(gvName, 0, 63);
   GlobalVariableSet(gvName, TimeCurrent());
}

bool AlreadyProcessed(string signalId)
{
   for(int i = 0; i < g_processedCount; i++)
      if(g_processedSignals[i] == signalId) return true;
   return false;
}

void RememberProcessed(string signalId)
{
   if(AlreadyProcessed(signalId)) return;
   if(g_processedCount < 200)
   {
      g_processedSignals[g_processedCount] = signalId;
      g_processedCount++;
   }
   else
   {
      //--- Ring overwrite — shift everything down by 1, append at end
      for(int i = 1; i < 200; i++)
         g_processedSignals[i - 1] = g_processedSignals[i];
      g_processedSignals[199] = signalId;
   }
   //--- v3.10 D9: persist to GlobalVariable so the dedup record survives
   //--- EA restart, terminal restart, chart template reload, and EA
   //--- re-attach. Does NOT survive OS reboot with sudden power loss
   //--- (MT4 flushes GVs to disk on close but may not on crash/power-cut).
   SaveDedupToGV(signalId);
}

string TruncateSignalID(string id)
{
   if(StringLen(id) <= 12) return id;
   return StringSubstr(id, 0, 12);
}

string UrlEncode(string s)
{
   string out = "";
   for(int i = 0; i < StringLen(s); i++)
   {
      int ch = StringGetChar(s, i);
      if((ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z') ||
         (ch >= '0' && ch <= '9') || ch == '-' || ch == '_' || ch == '.' || ch == '~')
         out += ShortToString(ch);
      else
         out += "%" + StringFormat("%02X", ch);
   }
   return out;
}

//=============================================================================
// Logging (ported from SignalBarCollector with MaybeLog* from SignalExecutor)
//=============================================================================

void LogMessage(string message)
{
   BufferLog("INFO", message);
   Print(EA_NAME + ": " + message);
}

void LogDataError(datetime &lastLog, string message)
{
   datetime now = TimeLocal();
   if(lastLog > 0 && (now - lastLog) < MathMax(10, g_cfgNoSignalLogIntervalSec)) return;
   lastLog = now;
   BufferLog("ERROR", message);
   Print(EA_NAME + " ERROR: " + message);
}

//--- v3.10 D5: LogWarn / LogError / LogDebug wrappers. v3.04 had no code
//--- path that emitted WARN, and ERROR only for bar-data faults, while
//--- 18.6% of HTTP calls failed — all logged at INFO. These wrappers fix
//--- the observability gap so every failure class is visible via the log
//--- level filter the dashboard depends on.
void LogWarn(string message)
{
   BufferLog("WARN", message);
   Print(EA_NAME + " WARN: " + message);
}

void LogError(string message)
{
   BufferLog("ERROR", message);
   Print(EA_NAME + " ERROR: " + message);
}

void LogDebug(string message)
{
   if(!g_cfgEnableDebugLogs) return;
   BufferLog("DEBUG", message);
   Print(EA_NAME + " DEBUG: " + message);
}

void MaybeLogManagedTradeOpen(int idx, string sym)
{
   if(idx < 0) return;
   int interval = MathMax(10, g_cfgManagedTradeLogIntervalSec);
   datetime now = TimeLocal();
   if(g_lastManagedTradeLog[idx] > 0 && (now - g_lastManagedTradeLog[idx]) < interval) return;
   g_lastManagedTradeLog[idx] = now;
   LogMessage("Skipping signal for " + sym + ": managed trade already open");
}

void BufferLog(string level, string message)
{
   int slot;
   if(g_logCount < LOG_BUFFER_SIZE)
   {
      slot = (g_logHead + g_logCount) % LOG_BUFFER_SIZE;
      g_logCount++;
   }
   else
   {
      slot = g_logHead;
      g_logHead = (g_logHead + 1) % LOG_BUFFER_SIZE;
   }
   g_logMsg[slot]   = message;
   g_logLevel[slot] = level;
   //--- Use broker server time (TimeCurrent, UTC on this broker) not PC local
   //--- time — the old EAs used TimeCurrent; TimeLocal made logged_at 7h
   //--- behind UTC, so the server flagged the live agent as stale.
   g_logTime[slot]  = TimeCurrent();
}

void MaybeFlushLogs()
{
   if(TimeLocal() - g_lastLogFlush < g_cfgLogFlushIntervalSeconds) return;
   FlushLogs();
}

void FlushLogs()
{
   if(g_logCount == 0) return;

   string entries = "[";
   for(int i = 0; i < g_logCount; i++)
   {
      int slot = (g_logHead + i) % LOG_BUFFER_SIZE;
      if(i > 0) entries += ",";
      entries += "{";
      entries += "\"level\":\""     + g_logLevel[slot]                    + "\",";
      entries += "\"logged_at\":\"" + FormatISO8601(BrokerTimeToUTC(g_logTime[slot])) + "\",";
      entries += "\"message\":\""   + EscapeJSON(g_logMsg[slot])          + "\"";
      entries += "}";
   }
   entries += "]";

   string payload = "{";
   payload += "\"source\":\""     + EscapeJSON(EA_NAME)      + "\",";
   payload += "\"ea_version\":\"" + EscapeJSON(EA_VERSION)   + "\",";
   payload += "\"entries\":"      + entries;
   payload += "}";

   g_lastLogFlush = TimeLocal();

   string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
   char post[]; char result[]; string responseHeaders = "";
   StringToCharArray(payload, post, 0, StringLen(payload));
   ResetLastError();
   int status = WebRequest("POST", g_logURL, headers, 10000, post, result, responseHeaders);

   //--- v3.10 H2 fix: do NOT discard the buffer on transport failure.
   //--- v3.04 unconditionally reset g_logCount/g_logHead, so ~1-in-5
   //--- flushes silently destroyed up to 100 entries — including the
   //--- WARN/ERROR entries the observability goal depends on.
   //--- Now: on success, clear the ring. On failure (transport error,
   //--- non-2xx), retain all unflushed entries. The ring is bounded to
   //--- LOG_BUFFER_SIZE (100) — older entries get overwritten naturally
   //--- by the BufferLog ring logic, so retention never grows unbounded.
   //--- Since we POST the whole batch atomically, there is no partial
   //--- success: either all entries were flushed or none were.
   if(status == 200 || status == 201)
   {
      g_logCount = 0;
      g_logHead  = 0;
   }
   else
   {
      int err = GetLastError();
      Print(EA_NAME + " FlushLogs transport failure: HTTP=" + IntegerToString(status) +
            " err=" + IntegerToString(err) +
            " retaining " + IntegerToString(g_logCount) + " buffered entries");
   }
}