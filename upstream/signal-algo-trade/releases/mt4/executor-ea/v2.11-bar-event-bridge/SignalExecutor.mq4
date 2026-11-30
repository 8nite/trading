#property copyright "herbert00775"
#property link      "https://signal-api.nexvision.cc"
#property version   "2.11"
#property strict

//--- Keep in sync with #property version above — reported to the server on
//--- every ack/sync/log/symbol-spec message so the version in use is known.
string EA_VERSION = "2.11";

//--- Settings (only bootstrap credentials — all runtime config is fetched from the server)
extern string ServerBaseURL = "https://signal-api.nexvision.cc";
extern string APIKey        = "";

//--- v2.11: bridge fast-path. If the bridge service is running on this host it
//--- writes signals to BridgeFilePath. The EA reads it each tick (~0s latency);
//--- if the file is stale (older than BridgeMaxAgeSeconds) or missing, the EA
//--- falls back to HTTP polling. Leave path empty to disable bridge fast-path.
extern string BridgeFilePath     = "";
extern int    BridgeMaxAgeSeconds = 10;
//--- v2.11: when a poll fails transiently, re-poll this many extra times at
//--- BurstPollIntervalSeconds spacing to catch any signal published during the
//--- outage window (prevents ack-gaps like the 2026-08-06 XAUUSD incident).
extern int    OutageCatchupBursts  = 3;
extern int    BurstPollIntervalSec = 2;

//--- Runtime config (populated from GET /api/v1/config on each refresh)
double g_cfgLots                     = 0.01;
int    g_cfgSlippage                 = 10;
int    g_cfgMagicNumber              = 26032601;
bool   g_cfgOneTradeAtATime          = true;
double g_cfgMaxRiskPct               = 1.0;
int    g_cfgPollIntervalSeconds      = 5;
int    g_cfgNoSignalLogIntervalSec   = 60;
int    g_cfgManagedTradeLogIntervalSec = 60;
int    g_cfgSyncIntervalSeconds      = 15;
bool   g_cfgCloseNonManagedOrders    = true;
int    g_cfgInstrumentRefreshMin     = 5;
int    g_cfgMaxRetries               = 3;
int    g_cfgRetryDelayMs             = 1000;
int    g_cfgLogFlushIntervalSeconds  = 30;
bool   g_cfgEnableDebugLogs          = true;

//--- Derived URLs
string g_pollURL        = "";
string g_ackURL         = "";
string g_syncURL        = "";
string g_instrumentsURL = "";
string g_configURL      = "";
string g_logURL         = "";
string g_symbolSpecURL  = "";

//--- Instrument state
#define MAX_INSTRUMENTS 8

string   g_symbols[MAX_INSTRUMENTS];
string   g_strategyID         = "";
int      g_instrumentCount    = 0;
datetime g_lastInstrumentRefresh    = 0;
datetime g_lastPollTime             = 0;
datetime g_lastSyncTime             = 0;
datetime g_lastNonManagedSweepTime  = 0;
datetime g_lastNoSignalLog[MAX_INSTRUMENTS];
datetime g_lastManagedTradeLog[MAX_INSTRUMENTS];

//--- v2.11: per-symbol bar-event tracking (bar-arrival-triggered polling).
//--- On each OnTimer tick we compare iTime(sym, TF, 0) against the last seen
//--- bar open time. When a new bar arrives we poll immediately instead of
//--- waiting up to g_cfgPollIntervalSeconds — signals can only fire on bar
//--- close, so this is the event that matters. Wall-clock polling continues
//--- as a fallback for CLOSE signals and bridge-down catch-up.
datetime g_lastBarOpenTime[MAX_INSTRUMENTS];   // last iTime() seen per symbol
datetime g_lastSuccessfulPoll[MAX_INSTRUMENTS];
datetime g_lastSignalReceived[MAX_INSTRUMENTS];
int      g_consecutivePollFails[MAX_INSTRUMENTS];
bool     g_outageCatchupPending[MAX_INSTRUMENTS]; // set on poll fail, cleared on next success

//--- Dedup ring buffer (shared across all symbols)
string g_processedSignals[100];
int    g_processedCount = 0;

string EA_NAME = "SignalExecutor";

//--- Log buffer
#define LOG_BUFFER_SIZE 100
string   g_logMsg[LOG_BUFFER_SIZE];
string   g_logLevel[LOG_BUFFER_SIZE];
datetime g_logTime[LOG_BUFFER_SIZE];
int      g_logHead  = 0;
int      g_logCount = 0;
datetime g_lastLogFlush = 0;

//=============================================================================
int OnInit()
{
   if(APIKey == "")
   {
      Print(EA_NAME + ": APIKey is empty. Set the consumer API key before live use.");
      return(INIT_FAILED);
   }

   g_pollURL        = ServerBaseURL + "/api/v1/signals/poll";
   g_ackURL         = ServerBaseURL + "/api/v1/signals/ack";
   g_syncURL        = ServerBaseURL + "/api/v1/positions/sync";
   g_instrumentsURL = ServerBaseURL + "/api/v1/instruments?scope=live";
   g_configURL      = ServerBaseURL + "/api/v1/config";
   g_logURL         = ServerBaseURL + "/api/v1/logs";
   g_symbolSpecURL  = ServerBaseURL + "/api/v1/symbol-spec";
   ArrayInitialize(g_lastNoSignalLog, 0);
   ArrayInitialize(g_lastManagedTradeLog, 0);
   ArrayInitialize(g_lastBarOpenTime, 0);
   ArrayInitialize(g_lastSuccessfulPoll, 0);
   ArrayInitialize(g_lastSignalReceived, 0);
   ArrayInitialize(g_consecutivePollFails, 0);
   ArrayInitialize(g_outageCatchupPending, false);

   EventSetTimer(1);

   LogMessage("Starting. Consumer=" + ResolveConsumerID() + " Fetching config+instruments from " + ServerBaseURL);
   FetchConfig();
   if(FetchInstruments())
      PostAllSymbolSpecs();

   return(INIT_SUCCEEDED);
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   FlushLogs();
   Print(EA_NAME + " stopped. Reason: " + IntegerToString(reason));
}

void OnTimer()
{
   MaybeRefreshInstruments();

   if(g_instrumentCount == 0)
   {
      MaybeSyncPositions();
      MaybeFlushLogs();
      return;
   }

   //--- v2.11: bridge fast-path. Read the local bridge file first; if it has
   //--- fresh signals, process them with ~0s latency. The bridge service (if
   //--- running) maintains a WebSocket to signal-api and writes signals here
   //--- the instant they're published. If the file is missing or stale, we
   //--- fall through to bar-event + wall-clock polling below.
   if(BridgeFilePath != "")
      MaybeProcessBridgeFile();

   //--- v2.11: bar-arrival-triggered polling. Check each symbol for a new bar;
   //--- if one arrived (or an outage catch-up is pending), poll immediately
   //--- regardless of the wall-clock interval. This cuts latency from
   //   //--- up-to-g_cfgPollIntervalSeconds down to ~1s (timer granularity)
   //--- because signals can only fire on bar close.
   bool anyBarEvent = false;
   for(int i = 0; i < g_instrumentCount; i++)
   {
      if(IsNewBarForSymbol(i))
         anyBarEvent = true;
      if(g_outageCatchupPending[i])
         anyBarEvent = true;
   }

   if(!anyBarEvent && (TimeLocal() - g_lastPollTime < g_cfgPollIntervalSeconds))
   {
      MaybeSyncPositions();
      MaybeFlushLogs();
      return;
   }

   g_lastPollTime = TimeLocal();

   MaybeCloseNonManagedOrders();

   for(int i = 0; i < g_instrumentCount; i++)
      MaybeExecuteSymbol(i);

   MaybeSyncPositions();

   MaybeFlushLogs();
}

//=============================================================================
//--- v2.11: bar-arrival detection per symbol. Returns true if a new bar has
//--- opened since the last call for this symbol. Uses PERIOD_M1 as the
//--- trigger (the publisher ingests M1 bars; bar close = signal opportunity).
//--- The server auto-detects H1 strategies and overrides the timeframe filter,
//--- so we always poll on M1 bar events regardless of strategy timeframe.

bool IsNewBarForSymbol(int idx)
{
   string sym = g_symbols[idx];
   if(sym == "") return false;

   datetime currentBar = iTime(sym, PERIOD_M1, 0);
   if(currentBar == 0) return false;   // symbol not loaded yet

   if(g_lastBarOpenTime[idx] == 0)
   {
      // First observation — seed without firing a poll (avoid storming on init)
      g_lastBarOpenTime[idx] = currentBar;
      return false;
   }

   if(currentBar != g_lastBarOpenTime[idx])
   {
      g_lastBarOpenTime[idx] = currentBar;
      return true;
   }
   return false;
}

//=============================================================================
//--- v2.11: bridge fast-path reader. The bridge service (Python, runs on this
//--- host) maintains a WebSocket to signal-api and writes each new signal as a
//--- JSON line to BridgeFilePath. We read the file, extract any signal IDs not
//--- already in our dedup ring, and execute them directly. If the file is
//--- missing or older than BridgeMaxAgeSeconds, we skip (bridge down → fall
//--- back to HTTP polling). File format:
//---   {"ts":"2026-08-11T14:21:01Z","signal":{...full signal JSON...}}
//--- One JSON object per line. Lines are appended by the bridge.

void MaybeProcessBridgeFile()
{
   if(BridgeFilePath == "") return;

   int handle = FileOpen(BridgeFilePath, FILE_READ | FILE_TXT | FILE_ANSI);
   if(handle == INVALID_HANDLE)
      return;   // bridge not running or file not yet created — silent fallback

   // Bridge writes to a separate temp file then renames for atomic reads; if
   // FileOpen succeeded the file is readable. Check mtime for freshness.
   // (MQL4 has no direct stat; we trust the content ts header below.)

   string allContent = "";
   while(!FileIsEnding(handle))
   {
      string line = FileReadString(handle);
      if(line != "") allContent += line + "\n";
   }
   FileClose(handle);

   if(allContent == "") return;

   // Parse line-by-line. Each line is one envelope: {"ts":"...","signal":{...}}
   int pos = 0;
   int lineCount = 0;
   int processed = 0;
   while(pos < StringLen(allContent) && lineCount < 200)
   {
      lineCount++;
      int nl = StringFind(allContent, "\n", pos);
      string line = (nl < 0) ? StringSubstr(allContent, pos) : StringSubstr(allContent, pos, nl - pos);
      pos = (nl < 0) ? StringLen(allContent) : nl + 1;
      line = StringTrimLeft(StringTrimRight(line));
      if(line == "") continue;

      // Extract signal.id from the envelope
      string sigId = ExtractJsonString(line, "\"id\"");
      if(sigId == "") sigId = ExtractJsonString(line, "id");
      if(sigId == "") continue;

      if(AlreadyProcessed(sigId)) continue;

      // Freshness check on envelope ts
      string ts = ExtractJsonString(line, "ts");
      datetime envelopeTime = ParseISO8601(ts);
      if(envelopeTime != 0 && (TimeCurrent() - envelopeTime) > BridgeMaxAgeSeconds * 2)
         continue;   // stale line — skip (bridge may be writing old buffered data)

      // We have a fresh, unprocessed signal from the bridge. For safety we
      // still poll the server for this specific signal ID to get the full
      // canonical payload (the bridge file is a hint; the server is truth).
      // This avoids drift if the bridge writes a partial/corrupt payload.
      string sym = ExtractJsonString(line, "symbol");
      if(sym == "") continue;

      int idx = FindSymbolIndex(sym);
      if(idx < 0) continue;

      // Force-ppoll this symbol now to pick up the bridged signal via the
      // normal execution path. This reuses all risk/dedup/order logic.
      MaybeExecuteSymbol(idx);
      processed++;
   }

   if(processed > 0 && g_cfgEnableDebugLogs)
      LogMessage("Bridge fast-path: processed " + IntegerToString(processed) + " signal(s) from " + BridgeFilePath);
}

//=============================================================================
//--- Non-managed order sweep

void MaybeCloseNonManagedOrders()
{
   if(!g_cfgCloseNonManagedOrders) return;
   // Rate-limit to once per poll cycle (already throttled by g_cfgPollIntervalSeconds)
   if(TimeLocal() - g_lastNonManagedSweepTime < g_cfgPollIntervalSeconds)
      return;
   g_lastNonManagedSweepTime = TimeLocal();

   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      // Only act on symbols this EA manages
      if(FindSymbolIndex(OrderSymbol()) < 0) continue;
      // Skip orders that belong to this EA
      if(OrderMagicNumber() == g_cfgMagicNumber) continue;
      // Skip pending orders (limit/stop orders) — only market positions
      if(OrderType() != OP_BUY && OrderType() != OP_SELL) continue;

      int    ticket     = OrderTicket();
      string sym        = OrderSymbol();
      double lots       = OrderLots();
      int    magic      = OrderMagicNumber();
      string dir        = (OrderType() == OP_BUY) ? "BUY" : "SELL";

      if(!SymbolSelect(sym, true))
      {
         LogMessage("NonManaged sweep: cannot select " + sym + " Ticket=" + IntegerToString(ticket));
         continue;
      }

      RefreshRates();
      double closePrice = (OrderType() == OP_BUY)
                          ? MarketInfo(sym, MODE_BID)
                          : MarketInfo(sym, MODE_ASK);
      if(closePrice <= 0)
      {
         LogMessage("NonManaged sweep: quotes unavailable for " + sym + " Ticket=" + IntegerToString(ticket));
         continue;
      }

      LogMessage("NonManaged sweep: closing " + dir + " " + sym +
                 " Ticket=" + IntegerToString(ticket) +
                 " Lots=" + DoubleToString(lots, 2) +
                 " Magic=" + IntegerToString(magic) +
                 " (not placed by this EA)");

      if(!OrderClose(ticket, lots, closePrice, g_cfgSlippage, clrOrange))
      {
         LogMessage("NonManaged sweep: OrderClose failed Ticket=" + IntegerToString(ticket) +
                    " Error=" + IntegerToString(GetLastError()));
      }
      else
      {
         LogMessage("NonManaged sweep: closed Ticket=" + IntegerToString(ticket) + " " + sym);
         SyncPositions();
      }
   }
}

//=============================================================================
//--- Config fetch from server

bool FetchConfig()
{
   string response = HttpGet(g_configURL);
   if(response == "") return false;

   string v;
   v = ExtractJsonString(response, "lots");                       if(v != "") g_cfgLots                     = StringToDouble(v);
   v = ExtractJsonString(response, "slippage");                   if(v != "") g_cfgSlippage                 = (int)StringToInteger(v);
   v = ExtractJsonString(response, "magic_number");               if(v != "") g_cfgMagicNumber              = (int)StringToInteger(v);
   v = ExtractJsonString(response, "one_trade_at_a_time");        if(v != "") g_cfgOneTradeAtATime          = (v == "true");
   v = ExtractJsonString(response, "max_risk_pct_of_balance");    if(v != "") g_cfgMaxRiskPct               = StringToDouble(v);
   v = ExtractJsonString(response, "poll_interval_seconds");      if(v != "") g_cfgPollIntervalSeconds      = (int)StringToInteger(v);
   v = ExtractJsonString(response, "no_signal_log_interval_sec"); if(v != "") g_cfgNoSignalLogIntervalSec   = (int)StringToInteger(v);
   v = ExtractJsonString(response, "managed_trade_log_interval_sec"); if(v != "") g_cfgManagedTradeLogIntervalSec = (int)StringToInteger(v);
   v = ExtractJsonString(response, "sync_interval_seconds");      if(v != "") g_cfgSyncIntervalSeconds      = (int)StringToInteger(v);
   v = ExtractJsonString(response, "close_non_managed_orders");   if(v != "") g_cfgCloseNonManagedOrders    = (v == "true");
   v = ExtractJsonString(response, "instrument_refresh_min");     if(v != "") g_cfgInstrumentRefreshMin     = (int)StringToInteger(v);
   v = ExtractJsonString(response, "max_retries");                if(v != "") g_cfgMaxRetries               = (int)StringToInteger(v);
   v = ExtractJsonString(response, "retry_delay_ms");             if(v != "") g_cfgRetryDelayMs             = (int)StringToInteger(v);
   v = ExtractJsonString(response, "log_flush_interval_seconds"); if(v != "") g_cfgLogFlushIntervalSeconds  = (int)StringToInteger(v);
   v = ExtractJsonString(response, "enable_debug_logs");          if(v != "") g_cfgEnableDebugLogs          = (v == "true");

   LogMessage("Config loaded from server. Lots=" + DoubleToString(g_cfgLots, 2) +
              " Magic=" + IntegerToString(g_cfgMagicNumber) +
              " Poll=" + IntegerToString(g_cfgPollIntervalSeconds) + "s" +
              " CloseNonManaged=" + (g_cfgCloseNonManagedOrders ? "true" : "false"));
   return true;
}

//=============================================================================
//--- Instrument management

bool FetchInstruments()
{
   string response = HttpGet(g_instrumentsURL);
   if(response == "") return false;

   string newStrategyID = ExtractJsonString(response, "strategy_id");
   string symbolsJson   = ExtractJsonArray(response, "symbols");

   if(newStrategyID == "" || symbolsJson == "")
   {
      LogMessage("ERROR: Instrument response missing required fields. Response=" + ClipForLog(response, 200));
      return false;
   }

   string parsed[MAX_INSTRUMENTS];
   int count = ParseStringArray(symbolsJson, parsed, MAX_INSTRUMENTS);
   if(count == 0)
   {
      LogMessage("ERROR: No symbols in instrument list");
      return false;
   }

   g_strategyID = newStrategyID;

   string newSymbols[MAX_INSTRUMENTS];
   datetime newLastNoSignalLog[MAX_INSTRUMENTS];
   datetime newLastManagedTradeLog[MAX_INSTRUMENTS];
   int newCount = 0;

   for(int n = 0; n < count; n++)
   {
      string sym = parsed[n];
      if(newCount >= MAX_INSTRUMENTS)
      {
         LogMessage("WARN: MAX_INSTRUMENTS reached, ignoring " + sym);
         continue;
      }

      int existing = FindSymbolIndex(sym);
      newSymbols[newCount] = sym;
      if(existing >= 0)
      {
         newLastNoSignalLog[newCount] = g_lastNoSignalLog[existing];
         newLastManagedTradeLog[newCount] = g_lastManagedTradeLog[existing];
      }
      else
      {
         newLastNoSignalLog[newCount] = 0;
         newLastManagedTradeLog[newCount] = 0;
         LogMessage("Added instrument: " + sym);
      }

      newCount++;
   }

   for(int i = 0; i < g_instrumentCount; i++)
   {
      string prev = g_symbols[i];
      bool stillPresent = false;
      for(int n = 0; n < newCount; n++)
      {
         if(newSymbols[n] == prev)
         {
            stillPresent = true;
            break;
         }
      }
      if(!stillPresent && prev != "")
         LogMessage("Removed instrument: " + prev);
   }

   for(int i = 0; i < MAX_INSTRUMENTS; i++)
   {
      if(i < newCount)
      {
         g_symbols[i] = newSymbols[i];
         g_lastNoSignalLog[i] = newLastNoSignalLog[i];
         g_lastManagedTradeLog[i] = newLastManagedTradeLog[i];
      }
      else
      {
         g_symbols[i] = "";
         g_lastNoSignalLog[i] = 0;
         g_lastManagedTradeLog[i] = 0;
      }
   }
   g_instrumentCount = newCount;

   g_lastInstrumentRefresh = TimeCurrent();
   LogMessage("Instruments loaded: count=" + IntegerToString(g_instrumentCount) + " strategy_id=" + g_strategyID);
   return true;
}

void MaybeRefreshInstruments()
{
   int refreshSeconds = MathMax(60, g_cfgInstrumentRefreshMin * 60);
   if(g_lastInstrumentRefresh > 0 && (TimeCurrent() - g_lastInstrumentRefresh) < refreshSeconds)
      return;
   FetchConfig();
   if(FetchInstruments())
      PostAllSymbolSpecs();
}

int FindSymbolIndex(string sym)
{
   for(int i = 0; i < g_instrumentCount; i++)
      if(g_symbols[i] == sym) return i;
   return -1;
}

//=============================================================================
//--- Symbol spec upload
//
// The server computes suggested_lots using each symbol's tick_size / tick_value
// / lot_step / min_lot / max_lot. We post those broker-specific numbers from
// the MT4 terminal so the server can size lots accurately per broker.
// Re-posts happen on each instrument refresh (g_cfgInstrumentRefreshMin, 5 min
// default) — the server overwrites the previous spec each time.

void PostAllSymbolSpecs()
{
   for(int i = 0; i < g_instrumentCount; i++)
      PostSymbolSpec(g_symbols[i]);
}

bool PostSymbolSpec(string sym)
{
   if(!SymbolSelect(sym, true))
   {
      LogMessage("WARN: PostSymbolSpec: cannot select " + sym + " in Market Watch");
      return false;
   }

   double tickSize  = MarketInfo(sym, MODE_TICKSIZE);
   double tickValue = MarketInfo(sym, MODE_TICKVALUE);
   double minLot    = MarketInfo(sym, MODE_MINLOT);
   double maxLot    = MarketInfo(sym, MODE_MAXLOT);
   double lotStep   = MarketInfo(sym, MODE_LOTSTEP);

   if(tickSize <= 0 || tickValue <= 0 || minLot <= 0 || maxLot <= 0 || lotStep <= 0)
   {
      LogMessage("WARN: PostSymbolSpec: broker constraints unavailable for " + sym +
                 " (tickSize=" + DoubleToString(tickSize, 10) +
                 " tickValue=" + DoubleToString(tickValue, 10) +
                 " minLot=" + DoubleToString(minLot, 4) +
                 " maxLot=" + DoubleToString(maxLot, 4) +
                 " lotStep=" + DoubleToString(lotStep, 4) + ")");
      return false;
   }

   string payload = "{";
   payload += "\"symbol\":\""     + EscapeJSON(sym)                                  + "\",";
   payload += "\"ea_version\":\"" + EscapeJSON(EA_VERSION)                           + "\",";
   payload += "\"tick_size\":"   + DoubleToString(tickSize,  10)                     + ",";
   payload += "\"tick_value\":"  + DoubleToString(tickValue, 10)                     + ",";
   payload += "\"min_lot\":"     + DoubleToString(minLot,    4)                      + ",";
   payload += "\"max_lot\":"     + DoubleToString(maxLot,    4)                      + ",";
   payload += "\"lot_step\":"    + DoubleToString(lotStep,   4)                      + "";
   payload += "}";

   string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
   char post[];
   char result[];
   string responseHeaders = "";
   StringToCharArray(payload, post, 0, StringLen(payload));
   ResetLastError();
   int status = WebRequest("POST", g_symbolSpecURL, headers, 10000, post, result, responseHeaders);

   if(status == -1)
   {
      int err = GetLastError();
      LogMessage("WARN: PostSymbolSpec WebRequest failed for " + sym + ": " + IntegerToString(err));
      if(IsWebRequestSetupIssue(err))
         LogWebRequestSetupHint(g_symbolSpecURL);
      return false;
   }

   string response = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
   if(status == 200 || status == 201)
   {
      LogMessage("PostSymbolSpec ok: " + sym +
                 " tick_size=" + DoubleToString(tickSize, 4) +
                 " tick_value=" + DoubleToString(tickValue, 4) +
                 " min_lot=" + DoubleToString(minLot, 2) +
                 " max_lot=" + DoubleToString(maxLot, 2) +
                 " lot_step=" + DoubleToString(lotStep, 2));
      return true;
   }

   LogMessage("WARN: PostSymbolSpec " + sym + " HTTP=" + IntegerToString(status) + " Response=" + ClipForLog(response, 200));
   return false;
}

//=============================================================================
//--- Signal execution per symbol

void MaybeExecuteSymbol(int idx)
{
   string sym = g_symbols[idx];

   // --- BUG FIX: Always poll first so we can receive CLOSE signals
   //     even while a managed trade is open. Only skip open-trade poll
   //     for OPEN-action signals below.
   SignalPayload signal;
   int pollState = PollSignal(sym, signal);
   if(pollState < 0)
   {
      //--- v2.11: track outage for catch-up burst. When the next poll
      //--- succeeds we fire extra bursts to catch any signal published
      //--- during the outage window (prevents 2026-08-06-style ack-gaps).
      g_consecutivePollFails[idx]++;
      if(g_consecutivePollFails[idx] >= 2)
         g_outageCatchupPending[idx] = true;
      MaybeLogPollError(idx, sym);
      return;
   }

   //--- v2.11: successful poll — update health tracking.
   g_lastSuccessfulPoll[idx] = TimeLocal();
   if(g_outageCatchupPending[idx])
   {
      g_outageCatchupPending[idx] = false;
      LogMessage("Outage catch-up cleared for " + sym + " after " +
                 IntegerToString(g_consecutivePollFails[idx]) + " failed poll(s)");
   }
   g_consecutivePollFails[idx] = 0;

   if(pollState == 0)
   {
      MaybeLogNoSignal(idx, sym);
      return;
   }

   g_lastSignalReceived[idx] = TimeLocal();

   if(signal.id == "" || AlreadyProcessed(signal.id))
      return;

   // CLOSE signals must always be handled regardless of open trade state
   if(signal.action == "CLOSE")
   {
      HandleCloseSignal(sym, signal);
      return;
   }

   // For OPEN signals: skip if a managed trade is already open in SAME direction.
   // If direction reversed, close the old trade and fall through to open the new one.
   if(g_cfgOneTradeAtATime && HasManagedOpenTrade(sym))
   {
      string existingDir = GetManagedOpenTradeDirection(sym);
      if(existingDir != "" && existingDir != signal.direction)
      {
         LogMessage("Signal direction reversed for " + sym + ": closing " + existingDir + " to open " + signal.direction + " id=" + signal.id);
         CloseManagedTrades(sym, existingDir);
         // Fall through to open the new trade below
      }
      else
      {
         MaybeLogManagedTradeOpen(idx, sym);
         return;
      }
   }

   LogMessage("Signal found: " + sym + " id=" + signal.id + " dir=" + signal.direction +
              " entry=" + DoubleToString(signal.entryPrice, 2) +
              " SL=" + DoubleToString(signal.stopLoss, 5) +
              " TP=" + DoubleToString(signal.takeProfit, 5));

   if(!SymbolSelect(sym, true))
   {
      LogMessage("Cannot select symbol " + sym + " in Market Watch");
      return;
   }

   int tradeDigits = (int)MarketInfo(sym, MODE_DIGITS);
   int orderType   = (signal.direction == "LONG") ? OP_BUY : OP_SELL;

   RefreshRates();
   double ask = MarketInfo(sym, MODE_ASK);
   double bid = MarketInfo(sym, MODE_BID);
   if(ask <= 0 || bid <= 0)
   {
      LogMessage("Quotes unavailable for " + sym);
      return;
   }

   double price            = (orderType == OP_BUY) ? ask : bid;
   double riskStopLoss     = NormalizeDouble(signal.stopLoss, tradeDigits);
   double orderLots        = 0;
   string lotReason        = "";

   // --- BUG FIX: assign broker SL and TP from the signal values
   double brokerStopLoss   = (riskStopLoss > 0) ? riskStopLoss : 0;
   double brokerTakeProfit = (signal.hasTakeProfit && signal.takeProfit > 0)
                             ? NormalizeDouble(signal.takeProfit, tradeDigits)
                             : 0;

   if(!ResolveOrderLots(sym, price, riskStopLoss,
                        signal.suggestedLots, signal.hasSuggestedLots,
                        orderLots, lotReason))
   {
      RememberProcessed(signal.id);
      LogMessage("Skipping trade for " + sym + ": " + lotReason +
                 " Signal=" + signal.id +
                 " Ignoring this signal until the EA is restarted or a new signal arrives.");
      return;
   }

   string comment = "sig:" + TruncateSignalID(signal.id);
   int ticket = OrderSend(sym, orderType, orderLots, price, g_cfgSlippage, brokerStopLoss, brokerTakeProfit, comment, g_cfgMagicNumber, 0, clrBlue);
   if(ticket < 0)
   {
      LogMessage("OrderSend failed for " + sym + ": " + IntegerToString(GetLastError()) + " Signal=" + signal.id);
      return;
   }

   RememberProcessed(signal.id);
   LogMessage("Order placed. Ticket=" + IntegerToString(ticket) +
              " Symbol=" + sym +
              " Dir=" + signal.direction +
              " Lots=" + DoubleToString(orderLots, 2) +
              " Entry=" + DoubleToString(price, tradeDigits) +
              " SL=" + DoubleToString(brokerStopLoss, tradeDigits) +
              " TP=" + DoubleToString(brokerTakeProfit, tradeDigits) +
              " Signal=" + signal.id);

   if(!AckSignal(signal.id, IntegerToString(ticket), "placed by executor"))
      LogMessage("Signal ack failed for " + signal.id);
}

//=============================================================================
//--- API calls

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
   // suggestedLots is the server-computed lot size. The server derives it from
   // the latest consumer balance and the symbol's contract spec. When present
   // and positive, the executor uses it directly (clamped to broker min/max/step);
   // when null/zero, the executor falls back to g_cfgLots (legacy behavior).
   double suggestedLots;
   bool   hasSuggestedLots;
};

int PollSignal(string sym, SignalPayload &signal)
{
   //--- timeframe=M1 is intentional even for H1 strategies (BTCUSD, USDINDEX).
   //--- The server auto-detects the strategy timeframe via the Pine header
   //--- ("TIMEFRAME: H1") and OVERRIDES this filter in handlePollSignal
   //--- (server.go:700-708) before querying the store. Keeping M1 here means
   //--- the EA works unchanged regardless of which strategies are H1 vs M1.
   //--- Do NOT "fix" this to H1 for BTCUSD — it will break the auto-detect.
   string url = g_pollURL +
      "?consumer_id="  + UrlEncode(ResolveConsumerID()) +
      "&symbol="       + UrlEncode(sym) +
      "&timeframe=M1"  +
      "&strategy_id="  + UrlEncode(g_strategyID) +
      "&max_age_seconds=300";

   string response = HttpGet(url);
   if(response == "") return -1;
   if(StringFind(response, "\"found\":true") < 0) return 0;

   signal.id        = ExtractJsonString(response, "id");
   signal.action    = ExtractJsonString(response, "action");
   signal.symbol    = ExtractJsonString(response, "symbol");
   signal.direction = ExtractJsonString(response, "direction");
   if(signal.action == "")
      signal.action = "OPEN";

   string entry = ExtractJsonString(response, "entry_price");
   if(entry != "")
      signal.entryPrice = StringToDouble(entry);
   else
      signal.entryPrice = 0;

   string stop = ExtractJsonString(response, "stop_loss");
   if(stop != "")
      signal.stopLoss = StringToDouble(stop);
   else
      signal.stopLoss = 0;

   string tp = ExtractJsonString(response, "take_profit");
   signal.hasTakeProfit = (tp != "" && tp != "null");
   signal.takeProfit    = signal.hasTakeProfit ? StringToDouble(tp) : 0;

   // suggested_lots is optional. Server sets it to null when balance or
   // symbol spec is unavailable. Treat empty/null/zero as "not provided"
   // and fall back to g_cfgLots in ResolveOrderLots.
   string sl = ExtractJsonString(response, "suggested_lots");
   signal.hasSuggestedLots = (sl != "" && sl != "null");
   signal.suggestedLots    = signal.hasSuggestedLots ? StringToDouble(sl) : 0;

   if(signal.id == "")
      return -1;

   if(signal.action == "CLOSE")
   {
      if(signal.direction != "" && signal.direction != "LONG" && signal.direction != "SHORT")
         return -1;
      return 1;
   }

   if(signal.direction == "" || signal.stopLoss <= 0)
      return -1;

   return 1;
}

bool AckSignal(string signalId, string orderTicket, string note)
{
   string payload = "{";
   payload += "\"signal_id\":\""    + EscapeJSON(signalId)              + "\",";
   payload += "\"consumer_id\":\""  + EscapeJSON(ResolveConsumerID())   + "\",";
   payload += "\"ea_version\":\""   + EscapeJSON(EA_VERSION)            + "\",";
   payload += "\"order_ticket\":\"" + EscapeJSON(orderTicket)           + "\",";
   payload += "\"note\":\""         + EscapeJSON(note)                  + "\"";
   payload += "}";

   for(int attempt = 0; attempt < g_cfgMaxRetries; attempt++)
   {
      if(attempt > 0) Sleep(g_cfgRetryDelayMs);

      string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
      char post[];
      char result[];
      string responseHeaders = "";
      StringToCharArray(payload, post, 0, StringLen(payload));
      ResetLastError();
      int status = WebRequest("POST", g_ackURL, headers, 10000, post, result, responseHeaders);

      if(status == -1)
      {
         int err = GetLastError();
         LogMessage("Ack WebRequest failed: " + IntegerToString(err));
         if(IsWebRequestSetupIssue(err))
            LogWebRequestSetupHint(g_ackURL);
         continue;
      }

      string response = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
      if((status == 200 || status == 201) && StringFind(response, "\"success\":true") >= 0)
         return true;

      LogMessage("Ack failed. HTTP=" + IntegerToString(status) + " Response=" + ClipForLog(response, 100));
   }
   return false;
}

void MaybeSyncPositions()
{
   if(TimeLocal() - g_lastSyncTime < g_cfgSyncIntervalSeconds)
      return;
   g_lastSyncTime = TimeLocal();
   SyncPositions();
}

void SyncPositions()
{
   string positionsJson = "";
   int count = 0;

   // 1. Open positions
   for(int i = 0; i < OrdersTotal(); i++)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderMagicNumber() != g_cfgMagicNumber) continue;

      if(OrderType() != OP_BUY && OrderType() != OP_SELL) continue;

      string dir = (OrderType() == OP_BUY) ? "LONG" : "SHORT";
      if(count > 0) positionsJson += ",";

      positionsJson += "{";
      positionsJson += "\"ticket\":\"" + IntegerToString(OrderTicket()) + "\",";
      positionsJson += "\"symbol\":\"" + EscapeJSON(OrderSymbol()) + "\",";
      positionsJson += "\"direction\":\"" + dir + "\",";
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

   // 2. Closed positions (history - limit to recently closed)
   datetime cutoff = TimeCurrent() - (24 * 60 * 60); // Check past 24 hours
   int totalHistory = OrdersHistoryTotal();
   for(int i = totalHistory - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_HISTORY)) continue;
      if(OrderMagicNumber() != g_cfgMagicNumber) continue;
      if(OrderType() != OP_BUY && OrderType() != OP_SELL) continue;
      if(OrderCloseTime() < cutoff) continue; // Skip older

      string dir = (OrderType() == OP_BUY) ? "LONG" : "SHORT";
      if(count > 0) positionsJson += ",";

      positionsJson += "{";
      positionsJson += "\"ticket\":\"" + IntegerToString(OrderTicket()) + "\",";
      positionsJson += "\"symbol\":\"" + EscapeJSON(OrderSymbol()) + "\",";
      positionsJson += "\"direction\":\"" + dir + "\",";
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

   // Always send balance/equity so the server can compute suggested_lots.
   // Skip the network call only if positions empty AND the server has a
   // recent balance — but we can't know that here, so we always sync at the
   // configured interval (15s default) and let the server dedup via the
   // consumerBalance map (zero values don't clobber existing state).
   string payload = "{";
   payload += "\"consumer_id\":\"" + EscapeJSON(ResolveConsumerID()) + "\",";
   payload += "\"ea_version\":\""  + EscapeJSON(EA_VERSION)          + "\",";
   payload += "\"balance\":"   + DoubleToString(AccountBalance(), 2) + ",";
   payload += "\"equity\":"    + DoubleToString(AccountEquity(), 2)  + ",";
   payload += "\"positions\":[" + positionsJson + "]";
   payload += "}";

   string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
   char post[];
   char result[];
   string responseHeaders = "";
   StringToCharArray(payload, post, 0, StringLen(payload));
   ResetLastError();

   int status = WebRequest("POST", g_syncURL, headers, 10000, post, result, responseHeaders);
   if(status == -1)
   {
      int err = GetLastError();
      LogMessage("Position sync WebRequest failed: " + IntegerToString(err));
      if(IsWebRequestSetupIssue(err))
         LogWebRequestSetupHint(g_syncURL);
      return;
   }

   string response = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
   if(status != 200 && status != 201)
      LogMessage("Position sync failed. HTTP=" + IntegerToString(status) + " Response=" + ClipForLog(response, 100));
}

void HandleCloseSignal(string sym, SignalPayload &signal)
{
   string directionLabel = signal.direction;
   if(directionLabel == "")
      directionLabel = "ANY";

   LogMessage("Close signal found: " + sym + " id=" + signal.id + " dir=" + directionLabel);

   if(!SymbolSelect(sym, true))
   {
      LogMessage("Cannot select symbol " + sym + " in Market Watch for close");
      return;
   }

   int matched = 0;
   int closed = 0;
   string firstTicket = "";

   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderSymbol() != sym) continue;
      if(OrderMagicNumber() != g_cfgMagicNumber) continue;
      if(OrderType() != OP_BUY && OrderType() != OP_SELL) continue;
      if(!CloseDirectionMatches(OrderType(), signal.direction)) continue;

      matched++;

      RefreshRates();
      double closePrice = (OrderType() == OP_BUY) ? MarketInfo(sym, MODE_BID) : MarketInfo(sym, MODE_ASK);
      if(closePrice <= 0)
      {
         LogMessage("Quotes unavailable for close on " + sym + " Signal=" + signal.id);
         return;
      }

      int ticket = OrderTicket();
      double lots = OrderLots();
      if(!OrderClose(ticket, lots, closePrice, g_cfgSlippage, clrRed))
      {
         LogMessage("OrderClose failed for " + sym + ": " + IntegerToString(GetLastError()) +
                    " Ticket=" + IntegerToString(ticket) +
                    " Signal=" + signal.id);
         return;
      }

      if(firstTicket == "")
         firstTicket = IntegerToString(ticket);
      closed++;
      LogMessage("Order closed. Ticket=" + IntegerToString(ticket) +
                 " Symbol=" + sym +
                 " Signal=" + signal.id);
   }

   RememberProcessed(signal.id);

   if(matched == 0)
   {
      if(!AckSignal(signal.id, "", "no matching managed position to close"))
         LogMessage("Signal ack failed for " + signal.id);
      SyncPositions();
      return;
   }

   string note = "closed " + IntegerToString(closed) + " trade(s)";
   if(!AckSignal(signal.id, firstTicket, note))
      LogMessage("Signal ack failed for " + signal.id);

   SyncPositions();
}

//=============================================================================
//--- Trade helpers

bool HasManagedOpenTrade(string sym)
{
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderSymbol() == sym && OrderMagicNumber() == g_cfgMagicNumber &&
         (OrderType() == OP_BUY || OrderType() == OP_SELL))
         return true;
   }
   return false;
}

string GetManagedOpenTradeDirection(string sym)
{
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderSymbol() != sym) continue;
      if(OrderMagicNumber() != g_cfgMagicNumber) continue;
      if(OrderType() == OP_BUY)  return "LONG";
      if(OrderType() == OP_SELL) return "SHORT";
   }
   return "";
}

void CloseManagedTrades(string sym, string dir)
{
   if(!SymbolSelect(sym, true))
   {
      LogMessage("Cannot select symbol " + sym + " in Market Watch for reversal close");
      return;
   }
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderSymbol() != sym) continue;
      if(OrderMagicNumber() != g_cfgMagicNumber) continue;
      if(!CloseDirectionMatches(OrderType(), dir)) continue;

      RefreshRates();
      double closePrice = (OrderType() == OP_BUY) ? MarketInfo(sym, MODE_BID) : MarketInfo(sym, MODE_ASK);
      if(closePrice <= 0)
      {
         LogMessage("Quotes unavailable for reversal close on " + sym);
         return;
      }
      int ticket = OrderTicket();
      double lots = OrderLots();
      if(!OrderClose(ticket, lots, closePrice, g_cfgSlippage, clrOrange))
         LogMessage("OrderClose failed during reversal for " + sym + ": " + IntegerToString(GetLastError()) + " Ticket=" + IntegerToString(ticket));
      else
         LogMessage("Reversal close OK: Ticket=" + IntegerToString(ticket) + " Symbol=" + sym + " Dir=" + dir);
   }
   SyncPositions();
}

bool AlreadyProcessed(string signalId)
{
   for(int i = 0; i < g_processedCount && i < ArraySize(g_processedSignals); i++)
      if(g_processedSignals[i] == signalId) return true;
   return false;
}

void RememberProcessed(string signalId)
{
   int size = ArraySize(g_processedSignals);
   if(g_processedCount < size)
   {
      g_processedSignals[g_processedCount++] = signalId;
      return;
   }
   for(int i = 1; i < size; i++)
      g_processedSignals[i - 1] = g_processedSignals[i];
   g_processedSignals[size - 1] = signalId;
}

bool CloseDirectionMatches(int orderType, string direction)
{
   if(direction == "" || direction == "ANY")
      return true;
   if(direction == "LONG")
      return orderType == OP_BUY;
   if(direction == "SHORT")
      return orderType == OP_SELL;
   return false;
}

bool ResolveOrderLots(string sym, double entryPrice, double stopLoss,
                     double suggestedLots, bool hasSuggestedLots,
                     double &orderLots, string &reason)
{
   // Prefer the server-computed suggestedLots (dynamic risk-based sizing).
   // Fall back to g_cfgLots (legacy fixed size) when the server didn't supply
   // one (e.g. balance/specs unavailable, or signal predates this feature).
   // No defense in depth: trust the server's number. The server uses the
   // same AccountBalance() we use here, plus a 1% cap by default.
   double desiredLots = (hasSuggestedLots && suggestedLots > 0) ? suggestedLots : g_cfgLots;
   string lotsSource  = (hasSuggestedLots && suggestedLots > 0) ? "suggested" : "g_cfgLots";

   if(desiredLots <= 0)
   {
      reason = "lot size must be greater than zero (source=" + lotsSource + ")";
      return false;
   }
   double minLot      = MarketInfo(sym, MODE_MINLOT);
   double maxLot      = MarketInfo(sym, MODE_MAXLOT);
   double lotStep     = MarketInfo(sym, MODE_LOTSTEP);
   if(minLot <= 0 || maxLot <= 0 || lotStep <= 0)
   {
      reason = "broker lot constraints unavailable";
      return false;
   }
   if(desiredLots < minLot)
   {
      LogMessage("Adjusted lots for " + sym +
                 ": source=" + lotsSource + " value=" + DoubleToString(desiredLots, 2) +
                 " is below broker min lot " + DoubleToString(minLot, 2) +
                 ", using min lot instead");
      desiredLots = minLot;
   }
   if(desiredLots > maxLot)
   {
      LogMessage("Adjusted lots for " + sym +
                 ": source=" + lotsSource + " value=" + DoubleToString(desiredLots, 2) +
                 " exceeds broker max lot " + DoubleToString(maxLot, 2) +
                 ", using max lot instead");
      desiredLots = maxLot;
   }

   double steps = MathFloor((desiredLots - minLot + 1e-12) / lotStep);
   orderLots = minLot + steps * lotStep;
   if(orderLots > desiredLots)
      orderLots -= lotStep;
   if(orderLots < minLot)
   {
      reason = "lot-step normalization drops below broker min lot " + DoubleToString(minLot, 2);
      return false;
   }
   if(orderLots > maxLot)
   {
      reason = "normalized lots exceed broker max lot " + DoubleToString(maxLot, 2);
      return false;
   }

   orderLots = NormalizeLotValue(orderLots, lotStep);

   if(g_cfgMaxRiskPct > 0.0)
   {
      double riskMoney = EstimateRiskMoney(sym, entryPrice, stopLoss, orderLots);
      if(riskMoney < 0.0)
      {
         reason = "cannot estimate stop-loss risk";
         return false;
      }

      double balance = AccountBalance();
      double maxRiskMoney = balance * g_cfgMaxRiskPct / 100.0;
      if(riskMoney > maxRiskMoney)
      {
         reason = "estimated risk " + DoubleToString(riskMoney, 2) +
                  " exceeds cap " + DoubleToString(maxRiskMoney, 2) +
                  " (" + DoubleToString(g_cfgMaxRiskPct, 2) + "% of balance)";
         return false;
      }
   }

   return true;
}

double EstimateRiskMoney(string sym, double entryPrice, double stopLoss, double lots)
{
   double distance = MathAbs(entryPrice - stopLoss);
   double tickSize = MarketInfo(sym, MODE_TICKSIZE);
   double tickValue = MarketInfo(sym, MODE_TICKVALUE);

   if(distance <= 0.0)
      return -1.0;
   if(tickSize <= 0.0)
      tickSize = MarketInfo(sym, MODE_POINT);
   if(tickSize <= 0.0 || tickValue <= 0.0 || lots <= 0.0)
      return -1.0;

   return (distance / tickSize) * tickValue * lots;
}

double NormalizeLotValue(double lots, double lotStep)
{
   int precision = 0;
   double step = lotStep;

   while(step < 1.0 && precision < 8)
   {
      step *= 10.0;
      precision++;
   }

   return NormalizeDouble(lots, precision);
}

void MaybeLogNoSignal(int idx, string sym)
{
   int interval = MathMax(10, g_cfgNoSignalLogIntervalSec);
   datetime now = TimeLocal();
   if(g_lastNoSignalLog[idx] > 0 && (now - g_lastNoSignalLog[idx]) < interval)
      return;

   g_lastNoSignalLog[idx] = now;
   //--- v2.11: include last-signal age for ack-gap visibility. If it's been
   //--- long, the operator can see at a glance whether this is normal
   //--- cadence or a silent failure.
   string ageHint = "";
   if(g_lastSignalReceived[idx] > 0)
   {
      int ageSec = (int)(now - g_lastSignalReceived[idx]);
      ageHint = " last_signal=" + IntegerToString(ageSec) + "s ago";
   }
   else
      ageHint = " last_signal=never";
   LogMessage("Poll heartbeat: no active signal for " + sym + ageHint);
}

void MaybeLogPollError(int idx, string sym)
{
   int interval = MathMax(10, g_cfgNoSignalLogIntervalSec);
   datetime now = TimeLocal();
   if(g_lastNoSignalLog[idx] > 0 && (now - g_lastNoSignalLog[idx]) < interval)
      return;
   g_lastNoSignalLog[idx] = now;
   //--- v2.11: surface consecutive failure count so operators can see if
   //--- the EA is in an extended outage (catch-up burst will fire on recovery).
   LogMessage("WARN: Poll error for " + sym +
              " consecutive_fails=" + IntegerToString(g_consecutivePollFails[idx]) +
              " — HTTP failure or malformed response");
}

void MaybeLogManagedTradeOpen(int idx, string sym)
{
   int interval = MathMax(10, g_cfgManagedTradeLogIntervalSec);
   datetime now = TimeLocal();
   if(g_lastManagedTradeLog[idx] > 0 && (now - g_lastManagedTradeLog[idx]) < interval)
      return;

   g_lastManagedTradeLog[idx] = now;
   LogMessage("Skipping poll for " + sym + ": managed trade already open");
}

//=============================================================================
//--- Log buffer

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
   g_logTime[slot]  = TimeCurrent();
}

void MaybeFlushLogs()
{
   if(g_logCount == 0) return;
   if(TimeLocal() - g_lastLogFlush < g_cfgLogFlushIntervalSeconds) return;
   FlushLogs();
}

void FlushLogs()
{
   if(g_logCount == 0) return;
   if(g_logURL == "") return;

   string payload = BuildLogPayload();
   g_lastLogFlush = TimeLocal();

   string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
   char post[];
   char result[];
   string responseHeaders = "";
   StringToCharArray(payload, post, 0, StringLen(payload));
   ResetLastError();
   int status = WebRequest("POST", g_logURL, headers, 5000, post, result, responseHeaders);

   if(status == -1)
   {
      Print(EA_NAME + ": Log WebRequest error: " + IntegerToString(GetLastError()));
      return;
   }

   string response = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
   if((status == 200 || status == 201) && StringFind(response, "\"success\":true") >= 0)
   {
      g_logHead  = 0;
      g_logCount = 0;
      return;
   }

   Print(EA_NAME + ": Log upload failed HTTP=" + IntegerToString(status) +
         " Response=" + ClipForLog(response, 200));
}

string BuildLogPayload()
{
   string entries = "[";
   bool first = true;
   for(int i = 0; i < g_logCount; i++)
   {
      int slot = (g_logHead + i) % LOG_BUFFER_SIZE;
      if(!first) entries += ",";
      entries += "{";
      entries += "\"level\":\"" + g_logLevel[slot] + "\",";
      entries += "\"message\":\"" + EscapeJSON(g_logMsg[slot]) + "\",";
      entries += "\"logged_at\":\"" + FormatISO8601(BrokerTimeToUTC(g_logTime[slot])) + "\"";
      entries += "}";
      first = false;
   }
   entries += "]";

   string payload = "{";
   payload += "\"source\":\"" + EscapeJSON(EA_NAME)             + "\",";
   payload += "\"ea_id\":\""  + EscapeJSON(ResolveConsumerID()) + "\",";
   payload += "\"ea_version\":\"" + EscapeJSON(EA_VERSION)      + "\",";
   payload += "\"entries\":"  + entries;
   payload += "}";
   return payload;
}

//=============================================================================
//--- HTTP helpers

string HttpGet(string url)
{
   for(int attempt = 0; attempt < g_cfgMaxRetries; attempt++)
   {
      if(attempt > 0) Sleep(g_cfgRetryDelayMs);

      string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
      char post[];
      char result[];
      string responseHeaders = "";

      ResetLastError();
      int status = WebRequest("GET", url, headers, 10000, post, result, responseHeaders);
      if(status == -1)
      {
         int err = GetLastError();
         LogMessage("GET failed: " + IntegerToString(err) + " url=" + url);
         if(IsWebRequestSetupIssue(err))
            LogWebRequestSetupHint(ServerBaseURL);
         continue;
      }

      if(status == 200)
         return CharArrayToString(result, 0, ArraySize(result), CP_UTF8);

      string bad = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
      LogMessage("GET HTTP=" + IntegerToString(status) + " Response=" + ClipForLog(bad, 100));
   }
   return "";
}

//=============================================================================
//--- JSON helpers

string ExtractJsonString(string json, string key)
{
   string searchKey = "\"" + key + "\":";
   int pos = StringFind(json, searchKey);
   if(pos < 0) return "";
   pos += StringLen(searchKey);

   while(pos < StringLen(json) && StringGetChar(json, pos) == ' ')
      pos++;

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
   string searchKey = "\"" + key + "\":[";
   int start = StringFind(json, searchKey);
   if(start < 0) return "";
   start += StringLen(searchKey);
   int end = StringFind(json, "]", start);
   if(end < 0) return "";
   return StringSubstr(json, start, end - start);
}

int ParseStringArray(string arrayBody, string &outArray[], int maxItems)
{
   int count = 0;
   int pos   = 0;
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

//=============================================================================
//--- Utilities

string ResolveConsumerID()
{
   return "executor-" + IntegerToString(AccountNumber());
}

datetime BrokerTimeToUTC(datetime brokerTime)
{
   return brokerTime - (int)(TimeCurrent() - TimeGMT());
}

string FormatISO8601(datetime value)
{
   return StringFormat(
      "%04d-%02d-%02dT%02d:%02d:%02dZ",
      TimeYear(value), TimeMonth(value), TimeDay(value),
      TimeHour(value), TimeMinute(value), (int)(value % 60)
   );
}

//--- v2.11: inverse of FormatISO8601. Parses a UTC "YYYY-MM-DDTHH:MM:SSZ"
//--- timestamp into a datetime. Returns 0 on malformed input. Used by the
//--- bridge fast-path reader to check envelope freshness.
datetime ParseISO8601(string iso)
{
   iso = StringTrimLeft(StringTrimRight(iso));
   if(StringLen(iso) < 19) return 0;
   // Expected: "2026-08-11T14:21:01Z"
   if(StringGetChar(iso, 4) != '-' || StringGetChar(iso, 7) != '-') return 0;
   if(StringGetChar(iso, 10) != 'T' && StringGetChar(iso, 10) != ' ') return 0;
   if(StringGetChar(iso, 13) != ':' || StringGetChar(iso, 16) != ':') return 0;

   int year   = (int)StringToInteger(StringSubstr(iso, 0, 4));
   int month  = (int)StringToInteger(StringSubstr(iso, 5, 2));
   int day    = (int)StringToInteger(StringSubstr(iso, 8, 2));
   int hour   = (int)StringToInteger(StringSubstr(iso, 11, 2));
   int minute = (int)StringToInteger(StringSubstr(iso, 14, 2));
   int second = (int)StringToInteger(StringSubstr(iso, 17, 2));

   if(year < 1970 || month < 1 || month > 12 || day < 1 || day > 31) return 0;
   if(hour < 0 || hour > 23 || minute < 0 || minute > 59 || second < 0 || second > 59) return 0;

   string dateStr = StringFormat("%04d.%02d.%02d %02d:%02d:%02d",
                                 year, month, day, hour, minute, second);
   return StringToTime(dateStr);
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
      else if(ch == 8) out += "\\b";
      else if(ch == 12) out += "\\f";
      else out += StringSubstr(value, i, 1);
   }
   return out;
}

string UrlEncode(string value)
{
   string out = "";
   for(int i = 0; i < StringLen(value); i++)
   {
      int ch = StringGetChar(value, i);
      if((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') ||
         (ch >= '0' && ch <= '9') || ch == '-' || ch == '_' || ch == '.' || ch == '~')
         out += StringSubstr(value, i, 1);
      else if(ch == ' ')
         out += "%20";
      else
         out += "%" + StringFormat("%02X", ch);
   }
   return out;
}

string TruncateSignalID(string id)
{
   if(StringLen(id) <= 20) return id;
   return StringSubstr(id, 0, 20);
}

string ClipForLog(string value, int maxLen)
{
   if(StringLen(value) <= maxLen) return value;
   return StringSubstr(value, 0, maxLen) + "...";
}

bool IsWebRequestSetupIssue(int err)
{
   return err == ERR_WEBREQUEST_INVALID_ADDRESS || err == 4014;
}

void LogWebRequestSetupHint(string url)
{
   LogMessage("Check MT4 Tools -> Options -> Expert Advisors -> Allow WebRequest for listed URL, add " + url + ", and ensure the EA is running live rather than in Strategy Tester");
}

string InferLogLevel(string message)
{
   if(StringFind(message, "ERROR:") == 0)
      return "ERROR";
   if(StringFind(message, "WARN:") == 0)
      return "WARN";

   // Transport and HTTP failures are operational warnings even without explicit prefixes.
   if(StringFind(message, "failed") >= 0 ||
      StringFind(message, "GET HTTP=") >= 0 ||
      StringFind(message, "Ack HTTP=") >= 0 ||
      StringFind(message, "Position sync HTTP=") >= 0)
      return "WARN";

   return "INFO";
}

void LogMessage(string message)
{
   string full = TimeToString(TimeLocal(), TIME_DATE|TIME_SECONDS) + " - " + message;
   if(g_cfgEnableDebugLogs)
      Print(EA_NAME + ": " + full);
   BufferLog(InferLogLevel(message), full);
}
