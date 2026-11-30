#property copyright "herbert00775"
#property link      "https://signal-api.nexvision.cc"
#property version   "2.03"
#property strict

//--- Keep in sync with #property version above — reported to the server on
//--- every bar-ingest/log message so the version in use is known.
string EA_VERSION = "2.03";

//--- Settings (only bootstrap credentials — all runtime config is fetched from the server)
extern string ServerBaseURL = "https://signal-api.nexvision.cc";
extern string APIKey        = "";

//--- Identity overrides (optional — auto-derived from account if blank)
string g_cfgFeedID      = "";
string g_cfgCollectorID = "";

//--- Runtime config (populated from GET /api/v1/config on each refresh)
int  g_cfgInstrumentRefreshMin    = 5;
int  g_cfgMaxCatchupBars          = 300;
int  g_cfgMaxRetries              = 3;
int  g_cfgRetryDelayMs            = 1000;
int  g_cfgErrorLogIntervalSeconds = 60;
int  g_cfgLogFlushIntervalSeconds = 30;
bool g_cfgEnableDebugLogs         = true;

//--- Derived URLs
string g_ingestURL      = "";
string g_instrumentsURL = "";
string g_configURL      = "";
string g_logURL         = "";

//--- Per-instrument state
#define MAX_INSTRUMENTS 8

string   g_symbols[MAX_INSTRUMENTS];
string   g_strategyID    = "";
int      g_bootstrapBars = 600;
bool     g_bootstrapDone[MAX_INSTRUMENTS];
datetime g_lastUploaded[MAX_INSTRUMENTS];
int      g_instrumentCount = 0;
datetime g_lastInstrumentRefresh = 0;

//--- Shared
bool     g_isUploading = false;
string   EA_NAME       = "SignalBarCollector";

//--- Last error log times per instrument
datetime g_lastBootstrapErrorLog[MAX_INSTRUMENTS];
datetime g_lastBarErrorLog[MAX_INSTRUMENTS];
datetime g_lastPayloadErrorLog[MAX_INSTRUMENTS];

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
      Print(EA_NAME + ": APIKey is empty. Set the publisher API key before live use.");
      return(INIT_FAILED);
   }

   g_ingestURL      = ServerBaseURL + "/api/v1/bars/ingest";
   g_instrumentsURL = ServerBaseURL + "/api/v1/instruments?scope=collector";
   g_configURL      = ServerBaseURL + "/api/v1/config";
   g_logURL         = ServerBaseURL + "/api/v1/logs";

   ArrayInitialize(g_bootstrapDone, false);
   ArrayInitialize(g_lastUploaded, 0);
   ArrayInitialize(g_lastBootstrapErrorLog, 0);
   ArrayInitialize(g_lastBarErrorLog, 0);
   ArrayInitialize(g_lastPayloadErrorLog, 0);

   EventSetTimer(1);

   LogMessage("Starting [json-escape-v2]. Fetching config+instruments from " + ServerBaseURL);
   FetchConfig();
   if(!FetchInstruments())
   {
      LogMessage("ERROR: Could not load instrument list from server. Will retry on timer.");
   }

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

   for(int i = 0; i < g_instrumentCount; i++)
   {
      if(!g_bootstrapDone[i])
         BootstrapSymbol(i);
      else
         UploadLatestClosedBar(i);
   }

   MaybeFlushLogs();
}

//=============================================================================
//--- Instrument management

bool FetchInstruments()
{
   string response = HttpGet(g_instrumentsURL);
   if(response == "")
      return false;

   string newStrategyID   = ExtractJsonString(response, "strategy_id");
   string bootstrapStr    = ExtractJsonString(response, "bootstrap_bars");
   string symbolsJson     = ExtractJsonArray(response, "symbols");

   if(newStrategyID == "" || symbolsJson == "")
   {
      LogMessage("ERROR: Instrument response missing required fields. Response=" + ClipForLog(response, 200));
      return false;
   }

   string parsedSymbols[MAX_INSTRUMENTS];
   int count = ParseStringArray(symbolsJson, parsedSymbols, MAX_INSTRUMENTS);
   if(count == 0)
   {
      LogMessage("ERROR: No symbols in instrument list");
      return false;
   }

   g_strategyID = newStrategyID;
   if(bootstrapStr != "")
      g_bootstrapBars = (int)StringToInteger(bootstrapStr);

   string newSymbols[MAX_INSTRUMENTS];
   bool newBootstrapDone[MAX_INSTRUMENTS];
   datetime newLastUploaded[MAX_INSTRUMENTS];
   datetime newLastBootstrapErrorLog[MAX_INSTRUMENTS];
   datetime newLastBarErrorLog[MAX_INSTRUMENTS];
   datetime newLastPayloadErrorLog[MAX_INSTRUMENTS];
   int newCount = 0;

   // Replace tracked symbol set with server list while preserving state
   // for symbols that remain in the list.
   for(int n = 0; n < count; n++)
   {
      string sym = parsedSymbols[n];
      if(newCount >= MAX_INSTRUMENTS)
      {
         LogMessage("WARN: MAX_INSTRUMENTS reached, ignoring " + sym);
         continue;
      }

      int existing = FindSymbolIndex(sym);
      newSymbols[newCount] = sym;
      if(existing >= 0)
      {
         newBootstrapDone[newCount] = g_bootstrapDone[existing];
         newLastUploaded[newCount] = g_lastUploaded[existing];
         newLastBootstrapErrorLog[newCount] = g_lastBootstrapErrorLog[existing];
         newLastBarErrorLog[newCount] = g_lastBarErrorLog[existing];
         newLastPayloadErrorLog[newCount] = g_lastPayloadErrorLog[existing];
      }
      else
      {
         newBootstrapDone[newCount] = false;
         newLastUploaded[newCount] = 0;
         newLastBootstrapErrorLog[newCount] = 0;
         newLastBarErrorLog[newCount] = 0;
         newLastPayloadErrorLog[newCount] = 0;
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
         g_bootstrapDone[i] = newBootstrapDone[i];
         g_lastUploaded[i] = newLastUploaded[i];
         g_lastBootstrapErrorLog[i] = newLastBootstrapErrorLog[i];
         g_lastBarErrorLog[i] = newLastBarErrorLog[i];
         g_lastPayloadErrorLog[i] = newLastPayloadErrorLog[i];
      }
      else
      {
         g_symbols[i] = "";
         g_bootstrapDone[i] = false;
         g_lastUploaded[i] = 0;
         g_lastBootstrapErrorLog[i] = 0;
         g_lastBarErrorLog[i] = 0;
         g_lastPayloadErrorLog[i] = 0;
      }
   }
   g_instrumentCount = newCount;

   g_lastInstrumentRefresh = TimeCurrent();
   LogMessage("Instruments loaded: count=" + IntegerToString(g_instrumentCount) +
              " strategy_id=" + g_strategyID +
              " bootstrap_bars=" + IntegerToString(g_bootstrapBars));
   return true;
}

void MaybeRefreshInstruments()
{
   int refreshSeconds = MathMax(60, g_cfgInstrumentRefreshMin * 60);
   if(g_lastInstrumentRefresh > 0 && (TimeCurrent() - g_lastInstrumentRefresh) < refreshSeconds)
      return;
   FetchConfig();
   FetchInstruments();
}

int FindSymbolIndex(string sym)
{
   for(int i = 0; i < g_instrumentCount; i++)
   {
      if(g_symbols[i] == sym)
         return i;
   }
   return -1;
}

//=============================================================================
//--- Config fetch from server

bool FetchConfig()
{
   string response = HttpGet(g_configURL);
   if(response == "") return false;

   string v;
   v = ExtractJsonString(response, "max_catchup_bars");           if(v != "") g_cfgMaxCatchupBars          = (int)StringToInteger(v);
   v = ExtractJsonString(response, "error_log_interval_seconds"); if(v != "") g_cfgErrorLogIntervalSeconds = (int)StringToInteger(v);
   v = ExtractJsonString(response, "instrument_refresh_min");     if(v != "") g_cfgInstrumentRefreshMin    = (int)StringToInteger(v);
   v = ExtractJsonString(response, "max_retries");                if(v != "") g_cfgMaxRetries              = (int)StringToInteger(v);
   v = ExtractJsonString(response, "retry_delay_ms");             if(v != "") g_cfgRetryDelayMs            = (int)StringToInteger(v);
   v = ExtractJsonString(response, "log_flush_interval_seconds"); if(v != "") g_cfgLogFlushIntervalSeconds = (int)StringToInteger(v);
   v = ExtractJsonString(response, "enable_debug_logs");          if(v != "") g_cfgEnableDebugLogs         = (v == "true");

   LogMessage("Config loaded from server. MaxCatchup=" + IntegerToString(g_cfgMaxCatchupBars) +
              " Retries=" + IntegerToString(g_cfgMaxRetries) +
              " Debug=" + (g_cfgEnableDebugLogs ? "true" : "false"));
   return true;
}

//=============================================================================
//--- Bar collection

void BootstrapSymbol(int idx)
{
   string sym = g_symbols[idx];
   if(!SymbolSelect(sym, true))
   {
      LogDataError(g_lastBootstrapErrorLog[idx],
         "Cannot select symbol " + sym + " in Market Watch.");
      return;
   }

   int available = iBars(sym, PERIOD_M1);
   if(available <= 1)
   {
      LogDataError(g_lastBootstrapErrorLog[idx],
         "Cannot bootstrap " + sym + ": only " + IntegerToString(available) +
         " bar(s) available. Broker history is missing or still loading.");
      return;
   }

   int oldestShift = MathMin(g_bootstrapBars, available - 1);
   if(oldestShift < 1)
      return;

   if(UploadBarRange(idx, oldestShift, 1))
   {
      g_bootstrapDone[idx]   = true;
      g_lastUploaded[idx]    = iTime(sym, PERIOD_M1, 1);
      LogMessage("Bootstrap complete for " + sym);
   }
}

void UploadLatestClosedBar(int idx)
{
   string sym = g_symbols[idx];
   datetime latestClosed = iTime(sym, PERIOD_M1, 1);
   if(latestClosed <= 0)
   {
      LogDataError(g_lastBarErrorLog[idx],
         "Cannot read latest closed bar for " + sym + ".");
      return;
   }

   if(latestClosed == g_lastUploaded[idx])
      return;

   // Detect gap: find how far back the last uploaded bar has shifted
   int oldestShift = 1;
   if(g_lastUploaded[idx] > 0)
   {
      int lastShift = iBarShift(sym, PERIOD_M1, g_lastUploaded[idx]);
      if(lastShift > 1)
         oldestShift = MathMin(lastShift - 1, MathMax(1, g_cfgMaxCatchupBars));
   }

   if(UploadBarRange(idx, oldestShift, 1))
   {
      g_lastUploaded[idx] = latestClosed;
      if(oldestShift > 1)
         LogMessage("Catchup: uploaded " + IntegerToString(oldestShift) + " bars for " + sym);
      else
         LogMessage("Uploaded bar " + FormatISO8601(BrokerTimeToUTC(latestClosed)) + " for " + sym);
   }
}

bool UploadBarRange(int idx, int oldestShift, int newestShift)
{
   if(g_isUploading)
      return false;
   if(oldestShift < newestShift)
      return false;

   string sym = g_symbols[idx];
   string payload = BuildPayload(idx, oldestShift, newestShift);
   if(payload == "")
      return false;

   g_isUploading = true;
   bool success  = false;

   int barCount = oldestShift - newestShift + 1;
   LogMessage("Uploading " + IntegerToString(barCount) + " bar(s) for " + sym);

   for(int attempt = 0; attempt < g_cfgMaxRetries; attempt++)
   {
      if(attempt > 0)
         Sleep(g_cfgRetryDelayMs);

      string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey + "\r\n";
      char   post[];
      char   result[];
      string responseHeaders = "";

      StringToCharArray(payload, post, 0, StringLen(payload));
      ResetLastError();
      int status = WebRequest("POST", g_ingestURL, headers, 10000, post, result, responseHeaders);

      if(status == -1)
      {
         int err = GetLastError();
         LogMessage("WebRequest failed for " + sym + ": " + IntegerToString(err));
         if(IsWebRequestSetupIssue(err))
            LogWebRequestSetupHint(g_ingestURL);
         continue;
      }

      string responseText = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
      if((status == 200 || status == 201) && StringFind(responseText, "\"success\":true") >= 0)
      {
         LogMessage("Upload OK for " + sym + ". HTTP=" + IntegerToString(status) +
                    " Response=" + ClipForLog(responseText, 400));
         success = true;
         break;
      }

      LogMessage("Upload failed for " + sym + ". HTTP=" + IntegerToString(status) +
                 " Response=" + ClipForLog(responseText, 400));
   }

   g_isUploading = false;
   return success;
}

string BuildPayload(int idx, int oldestShift, int newestShift)
{
   string sym    = g_symbols[idx];
   double point  = MarketInfo(sym, MODE_POINT);
   int    digits = (int)MarketInfo(sym, MODE_DIGITS);

   if(point <= 0)
   {
      LogDataError(g_lastPayloadErrorLog[idx],
         "Cannot get market info for " + sym + ".");
      return "";
   }

   string barsJson = "[";
   bool   wroteBar = false;

   for(int shift = oldestShift; shift >= newestShift; shift--)
   {
      datetime brokerOpenTime = iTime(sym, PERIOD_M1, shift);
      if(brokerOpenTime <= 0)
         continue;

      double o = iOpen(sym,  PERIOD_M1, shift);
      double h = iHigh(sym,  PERIOD_M1, shift);
      double l = iLow(sym,   PERIOD_M1, shift);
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

   if(!wroteBar)
   {
      LogDataError(g_lastPayloadErrorLog[idx],
         "No valid bar data for " + sym +
         " shifts " + IntegerToString(oldestShift) + "-" + IntegerToString(newestShift));
      return "";
   }

   string payload = "{";
   payload += "\"strategy_id\":\"" + EscapeJSON(g_strategyID)          + "\",";
   payload += "\"feed_id\":\""     + EscapeJSON(ResolveFeedID())        + "\",";
   payload += "\"collector_id\":\"" + EscapeJSON(ResolveCollectorID(sym)) + "\",";
   payload += "\"ea_version\":\""  + EscapeJSON(EA_VERSION)             + "\",";
   payload += "\"symbol\":\""      + EscapeJSON(sym)                    + "\",";
   payload += "\"timeframe\":\"M1\",";
   payload += "\"point_size\":"    + DoubleToJson(point, digits)        + ",";
   payload += "\"digits\":"        + IntegerToString(digits)            + ",";
   payload += "\"spread\":"        + IntegerToString((int)MarketInfo(sym, MODE_SPREAD)) + ",";
   payload += "\"bars\":"          + barsJson;
   payload += "}";
   return payload;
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
      Print(EA_NAME + ": Log WebRequest failed: " + IntegerToString(GetLastError()));
      return;
   }

   string responseText = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
   if((status == 200 || status == 201) && StringFind(responseText, "\"success\":true") >= 0)
   {
      g_logHead  = 0;
      g_logCount = 0;
      return;
   }

   Print(EA_NAME + ": Log upload failed. HTTP=" + IntegerToString(status) +
         " Response=" + ClipForLog(responseText, 200));
}

string BuildLogPayload()
{
   string collectorID = g_cfgCollectorID != "" ? g_cfgCollectorID : "collector-" + IntegerToString(AccountNumber());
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
   payload += "\"source\":\"" + EscapeJSON(EA_NAME)      + "\",";
   payload += "\"ea_id\":\""  + EscapeJSON(collectorID)  + "\",";
   payload += "\"ea_version\":\"" + EscapeJSON(EA_VERSION) + "\",";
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
      if(attempt > 0)
         Sleep(g_cfgRetryDelayMs);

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
      LogMessage("GET HTTP=" + IntegerToString(status) + " url=" + url + " resp=" + ClipForLog(bad, 100));
   }
   return "";
}

//=============================================================================
//--- JSON parsing

string ExtractJsonString(string json, string key)
{
   string searchKey = "\"" + key + "\":";
   int pos = StringFind(json, searchKey);
   if(pos < 0) return "";
   pos += StringLen(searchKey);

   // skip whitespace
   while(pos < StringLen(json) && StringGetChar(json, pos) == ' ')
      pos++;

   if(StringGetChar(json, pos) == '"')
   {
      pos++;
      int end = StringFind(json, "\"", pos);
      if(end < 0) return "";
      return StringSubstr(json, pos, end - pos);
   }

   // bare number
   int end = pos;
   while(end < StringLen(json))
   {
      int ch = StringGetChar(json, end);
      if(ch == ',' || ch == '}' || ch == ' ' || ch == '\n' || ch == '\r')
         break;
      end++;
   }
   return StringSubstr(json, pos, end - pos);
}

// Returns the raw content between [ and ] for the given array key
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

// Parses a JSON array body (content between [ and ]) of quoted strings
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
      outArray[count] = StringSubstr(arrayBody, q1 + 1, q2 - q1 - 1);
      count++;
      pos = q2 + 1;
   }
   return count;
}

//=============================================================================
//--- Resolve IDs

string ResolveFeedID()
{
   if(g_cfgFeedID != "") return g_cfgFeedID;
   return AccountCompany() + "|" + AccountServer();
}

string ResolveCollectorID(string sym)
{
   string base = g_cfgCollectorID != "" ? g_cfgCollectorID : "collector-" + IntegerToString(AccountNumber());
   return base + "-" + sym + "-M1";
}

//=============================================================================
//--- Utilities

datetime BrokerTimeToUTC(datetime brokerTime)
{
   int offsetSeconds = (int)(TimeCurrent() - TimeGMT());
   int roundedOffset = (int)(MathRound((double)offsetSeconds / 60.0) * 60.0);
   return NormalizeToMinute(brokerTime - roundedOffset);
}

datetime NormalizeToMinute(datetime value)
{
   if(value <= 0)
      return value;
   return value - (value % 60);
}

string FormatISO8601(datetime value)
{
   return StringFormat(
      "%04d-%02d-%02dT%02d:%02d:%02dZ",
      TimeYear(value), TimeMonth(value), TimeDay(value),
      TimeHour(value), TimeMinute(value), (int)(value % 60)
   );
}

string DoubleToJson(double value, int digitsValue)
{
   return DoubleToString(NormalizeDouble(value, digitsValue), digitsValue);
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

void LogDataError(datetime &lastLogTime, string message)
{
   datetime now = TimeCurrent();
   int minInterval = MathMax(1, g_cfgErrorLogIntervalSeconds);
   if(lastLogTime > 0 && (now - lastLogTime) < minInterval)
      return;
   lastLogTime = now;
   string full = TimeToString(TimeLocal(), TIME_DATE|TIME_SECONDS) + " - " + message;
   Print(EA_NAME + " ERROR: " + full);
   BufferLog("ERROR", full);
}

string InferLogLevel(string message)
{
   if(StringFind(message, "ERROR:") == 0)
      return "ERROR";
   if(StringFind(message, "WARN:") == 0)
      return "WARN";

   // Connectivity and HTTP failures should surface as warnings.
   if(StringFind(message, "failed") >= 0 ||
      StringFind(message, "GET HTTP=") >= 0 ||
      StringFind(message, "Ingest HTTP=") >= 0)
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
