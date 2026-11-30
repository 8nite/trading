#property copyright "Your Name"
#property link      "https://your-website.com"
#property version   "1.00"
#property strict

// Allow WebRequest for our server URL
#property tester_everytick_calculate

// External inputs
extern string   ServerURL = "https://mt4.nexvision.cc/api/trades";  // API Server URL
extern string   APIKey = "";                   // API Key for authentication
extern int      SyncInterval = 5;                                   // Sync interval in seconds
extern int      MaxRetries = 3;                                     // Maximum retry attempts
extern int      RetryDelay = 1000;                                 // Delay between retries in milliseconds
extern double   DefaultLots = 0.01;                                // Default lot size if not specified
extern int      Slippage = 3;                                      // Maximum slippage in points
extern double   OpenOnlyLot = 0;                                   // If > 0, sync only trades with this lot size
extern int      TradeMultiplier = 1;                              // Lot size multiplier

// Trade structure to match server data (simplified)
struct TradeInfo {
   int ticket;
   string symbol;
   string type;
   double lots;
};

// Global variables
datetime lastSyncTime = 0;
bool isSyncing = false;
string EA_NAME = "TradeSyncer";

// Helper function to get error description
string GetErrorText(int error_code)
{
   string error_string;
   switch(error_code)
   {
      // Trade server errors
      case 0:   error_string="No error"; break;
      case 1:   error_string="No error, trade conditions not changed"; break;
      case 2:   error_string="Common error"; break;
      case 3:   error_string="Invalid trade parameters"; break;
      case 4:   error_string="Trade server is busy"; break;
      case 5:   error_string="Old version of the client terminal"; break;
      case 6:   error_string="No connection with trade server"; break;
      case 7:   error_string="Not enough rights"; break;
      case 8:   error_string="Too frequent requests"; break;
      case 9:   error_string="Malfunctional trade operation"; break;
      case 64:  error_string="Account disabled"; break;
      case 65:  error_string="Invalid account"; break;
      // Trade errors
      case 128: error_string="Trade timeout"; break;
      case 129: error_string="Invalid price"; break;
      case 130: error_string="Invalid stops"; break;
      case 131: error_string="Invalid trade volume"; break;
      case 132: error_string="Market is closed"; break;
      case 133: error_string="Trade is disabled"; break;
      case 134: error_string="Not enough money"; break;
      case 135: error_string="Price changed"; break;
      case 136: error_string="Off quotes"; break;
      case 137: error_string="Broker is busy"; break;
      case 138: error_string="Requote"; break;
      case 139: error_string="Order is locked"; break;
      case 140: error_string="Long positions only allowed"; break;
      case 141: error_string="Too many requests"; break;
      case 145: error_string="Modification denied because order too close to market"; break;
      case 146: error_string="Trade context is busy"; break;
      case 147: error_string="Expirations are denied by broker"; break;
      // Web request errors
      case 4000: error_string="No URL specified"; break;
      case 4001: error_string="Cannot connect to specified URL"; break;
      case 4002: error_string="Invalid URL"; break;
      case 4003: error_string="HTTP request failed"; break;
      case 4014: error_string="URL access denied"; break;
      case 4015: error_string="Failed to read HTTP response"; break;
      default:  error_string="Unknown error "+error_code; break;
   }
   return error_string;
}

// Helper function for logging
void LogMessage(string message) {
   Print(EA_NAME + ": " + TimeToString(TimeLocal(), TIME_DATE|TIME_SECONDS) + " - " + message);
}

// Helper function for logging long strings
void LogLongString(string prefix, string content) {
   int chunkSize = 900; // MT4 has a limit on string length in logs
   int length = StringLen(content);
   int chunks = (int)MathCeil(length / chunkSize);
   
   for(int i = 0; i < chunks; i++) {
      int start = i * chunkSize;
      int size = MathMin(chunkSize, length - start);
      string chunk = StringSubstr(content, start, size);
      LogMessage(prefix + " (Part " + (i+1) + "/" + chunks + "): " + chunk);
   }
}

// Function to send HTTP GET request
string HttpGet() {
   LogMessage("Initiating HTTP GET request to " + ServerURL);
   
   // Add account information to URL
   string requestURL = StringFormat("%s?accountId=%d&accountName=%s&balance=%.2f&equity=%.2f",
      ServerURL,
      AccountNumber(),
      AccountName(),
      AccountBalance(),
      AccountEquity()
   );
   
   string headers = "Content-Type: application/json\r\nX-API-Key: " + APIKey;
   char post[], result[];
   string resultHeaders;
   string resultString = "";
   
   ResetLastError();
   LogMessage("Sending WebRequest...");
   int res = WebRequest(
      "GET",              // Method
      requestURL,         // URL with account info
      headers,           // Headers
      5000,              // Timeout
      post,              // POST data (empty for GET)
      result,            // Result
      resultHeaders      // Response headers
   );
   
   if(res == -1) {
      int error = GetLastError();
      if(error == ERR_WEBREQUEST_INVALID_ADDRESS) {
         string message = "Please allow web requests for " + ServerURL + " in MT4 settings!\n";
         message += "Tools -> Options -> Expert Advisors -> 'Allow WebRequest for listed URL'";
         MessageBox(message, "WebRequest Error", MB_ICONERROR);
         LogMessage("WebRequest failed: URL not allowed. Error " + error);
      } else {
         LogMessage("WebRequest failed. Error code: " + error + " - Skipping sync, will retry later");
      }
      return "";
   }
   
   if(res == 200) {
      resultString = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
      if(StringLen(resultString) == 0) {
         LogMessage("Warning: Empty response received from server - Skipping sync, will retry later");
      } else {
         LogMessage("Received response of length: " + StringLen(resultString));
      }
   } else {
      LogMessage("HTTP Error: " + res + " - Skipping sync, will retry later");
   }
   
   return resultString;
}

// Function to parse trade from JSON string
bool ParseTrade(string& json, int& pos, TradeInfo& trade) {
   // Skip any whitespace and find the start of the trade object
   while(pos < StringLen(json) && StringGetCharacter(json, pos) <= 32) pos++;
   
   // Check if we're at the start of an object
   if(pos >= StringLen(json) || StringGetCharacter(json, pos) != '{') return false;
   pos++;
   
   string key, value;
   bool hasTicket = false, hasSymbol = false, hasType = false, hasLots = false;
   
   while(pos < StringLen(json)) {
      // Find the next key
      int keyStart = StringFind(json, "\"", pos) + 1;
      if(keyStart <= 0) break;
      
      int keyEnd = StringFind(json, "\"", keyStart);
      if(keyEnd <= 0) break;
      
      key = StringSubstr(json, keyStart, keyEnd - keyStart);
      
      // Skip to the value
      pos = StringFind(json, ":", keyEnd) + 1;
      if(pos <= 0) break;
      
      // Skip whitespace
      while(pos < StringLen(json) && StringGetCharacter(json, pos) <= 32) pos++;
      
      // Parse only the essential fields
      if(key == "ticket") {
         value = "";
         while(pos < StringLen(json) && StringGetCharacter(json, pos) >= '0' && StringGetCharacter(json, pos) <= '9') {
            value = value + StringSubstr(json, pos, 1);
            pos++;
         }
         trade.ticket = StringToInteger(value);
         hasTicket = true;
      }
      else if(key == "symbol") {
         if(StringGetCharacter(json, pos) != '"') break;
         int valueStart = pos + 1;
         int valueEnd = StringFind(json, "\"", valueStart);
         if(valueEnd <= 0) break;
         trade.symbol = StringSubstr(json, valueStart, valueEnd - valueStart);
         pos = valueEnd + 1;
         hasSymbol = true;
      }
      else if(key == "type") {
         if(StringGetCharacter(json, pos) != '"') break;
         int valueStart = pos + 1;
         int valueEnd = StringFind(json, "\"", valueStart);
         if(valueEnd <= 0) break;
         trade.type = StringSubstr(json, valueStart, valueEnd - valueStart);
         pos = valueEnd + 1;
         hasType = true;
      }
      else if(key == "lots") {
         value = "";
         while(pos < StringLen(json) && ((StringGetCharacter(json, pos) >= '0' && StringGetCharacter(json, pos) <= '9') || StringGetCharacter(json, pos) == '.')) {
            value = value + StringSubstr(json, pos, 1);
            pos++;
         }
         trade.lots = StringToDouble(value);
         hasLots = true;
      }
      else {
         // Skip all other fields
         while(pos < StringLen(json) && StringGetCharacter(json, pos) != ',' && StringGetCharacter(json, pos) != '}') pos++;
      }
      
      // Skip to next field or end of object
      while(pos < StringLen(json) && StringGetCharacter(json, pos) != ',' && StringGetCharacter(json, pos) != '}') pos++;
      if(pos < StringLen(json) && StringGetCharacter(json, pos) == ',') pos++;
      
      // If we have all required fields, we can stop parsing this object
      if(hasTicket && hasSymbol && hasType && hasLots) break;
   }
   
   // Skip to end of object if we haven't already
   while(pos < StringLen(json) && StringGetCharacter(json, pos) != '}') pos++;
   if(pos < StringLen(json)) pos++;
   
   return hasTicket && hasSymbol && hasType && hasLots;
}

// Function to parse server response and get trades
void GetServerTrades(TradeInfo& trades[], int& tradeCount) {
   string response = HttpGet();
   if(response == "") {
      tradeCount = -1;  // Signal invalid response
      return;
   }
   
   // Find the start of the response object
   int pos = StringFind(response, "{");
   if(pos < 0) {
      LogMessage("Invalid response format (no opening brace) - Skipping sync");
      tradeCount = -1;
      return;
   }
   pos++;
   
   // Parse response metadata
   bool success = false;
   int code = 0;
   bool foundTrades = false;
   
   while(pos < StringLen(response)) {
      // Find the next key
      while(pos < StringLen(response) && StringGetCharacter(response, pos) <= 32) pos++;
      if(StringGetCharacter(response, pos) != '"') break;
      
      int keyStart = pos + 1;
      int keyEnd = StringFind(response, "\"", keyStart);
      if(keyEnd <= 0) break;
      
      string key = StringSubstr(response, keyStart, keyEnd - keyStart);
      
      // Skip to the value
      pos = StringFind(response, ":", keyEnd) + 1;
      if(pos <= 0) break;
      
      // Skip whitespace before value
      while(pos < StringLen(response) && StringGetCharacter(response, pos) <= 32) pos++;
      
      if(key == "success") {
         string value = StringSubstr(response, pos, 4); // "true" or "fals"
         success = (value == "true");
         pos += StringLen(value);
      }
      else if(key == "code") {
         string value = "";
         while(pos < StringLen(response) && StringGetCharacter(response, pos) >= '0' && StringGetCharacter(response, pos) <= '9') {
            value = value + StringSubstr(response, pos, 1);
            pos++;
         }
         code = StringToInteger(value);
      }
      else if(key == "trades") {
         foundTrades = true;
         break;
      }
      
      // Skip to next field
      while(pos < StringLen(response) && StringGetCharacter(response, pos) != ',') pos++;
      if(pos < StringLen(response)) pos++;
   }
   
   // Verify response is valid
   if(!success || code != 200) {
      LogMessage("Invalid response - Success: " + success + ", Code: " + code + " - Skipping sync");
      tradeCount = -1;
      return;
   }
   
   // If we didn't find the trades array in a successful response
   if(!foundTrades) {
      LogMessage("No trades array found in response - Skipping sync");
      tradeCount = -1;
      return;
   }
   
   // Find the start of trades array
   pos = StringFind(response, "[", pos);
   if(pos < 0) {
      LogMessage("Invalid response format (no trades array) - Skipping sync");
      tradeCount = -1;
      return;
   }
   pos++;
   
   tradeCount = 0;
   
   // Parse each trade in the array
   while(pos < StringLen(response) && StringGetCharacter(response, pos) != ']') {
      TradeInfo trade;
      if(ParseTrade(response, pos, trade)) {
         ArrayResize(trades, tradeCount + 1);
         trades[tradeCount] = trade;
         tradeCount++;
      }
      
      // Skip to the next trade or end of array
      while(pos < StringLen(response) && StringGetCharacter(response, pos) != ',' && StringGetCharacter(response, pos) != ']') pos++;
      if(pos < StringLen(response) && StringGetCharacter(response, pos) == ',') pos++;
   }
   
   LogMessage("Successfully parsed " + tradeCount + " trades from response");
}

// Function to check if a trade exists locally
bool TradeExists(int ticket) {
   for(int i = OrdersTotal() - 1; i >= 0; i--) {
      if(OrderSelect(i, SELECT_BY_POS)) {
         if(OrderTicket() == ticket) {
            LogMessage("Found existing trade: Ticket=" + ticket);
            return true;
         }
      }
   }
   LogMessage("Trade not found locally: Ticket=" + ticket);
   return false;
}

// Function to open a new trade
bool OpenTrade(TradeInfo& trade) {
   LogMessage("Attempting to open trade: Symbol=" + trade.symbol + 
             " Type=" + trade.type + 
             " Lots=" + DoubleToString(trade.lots * TradeMultiplier, 2));
             
   int cmd = trade.type == "buy" ? OP_BUY : OP_SELL;
   double lots = trade.lots * TradeMultiplier;
   
   if(OpenOnlyLot > 0 && lots != OpenOnlyLot) {
      LogMessage("Skipping trade - lot size " + DoubleToString(lots, 2) + 
                " doesn't match OpenOnlyLot " + DoubleToString(OpenOnlyLot, 2));
      return true;
   }
   
   RefreshRates();
   double price = cmd == OP_BUY ? MarketInfo(trade.symbol, MODE_ASK) : MarketInfo(trade.symbol, MODE_BID);
   
   LogMessage("Sending order at market price " + DoubleToString(price, 5));
             
   int ticket = OrderSend(trade.symbol, cmd, lots, price, Slippage, 0, 0); // No SL/TP
   if(ticket < 0) {
      int error = GetLastError();
      LogMessage("Error opening trade: " + error + " - " + GetErrorText(error));
      return false;
   }
   LogMessage("Successfully opened trade with ticket " + ticket);
   return true;
}

// Function to close a trade
bool CloseTrade(int ticket) {
   LogMessage("Attempting to close trade: Ticket=" + ticket);
   
   if(!OrderSelect(ticket, SELECT_BY_TICKET)) {
      LogMessage("Failed to select order " + ticket + " for closing");
      return false;
   }
   
   if(OpenOnlyLot > 0 && OrderLots() != OpenOnlyLot) {
      LogMessage("Skipping close - lot size " + DoubleToString(OrderLots(), 2) + 
                " doesn't match OpenOnlyLot " + DoubleToString(OpenOnlyLot, 2));
      return true;
   }
   
   RefreshRates();
   double price = OrderType() == OP_BUY ? MarketInfo(OrderSymbol(), MODE_BID) : MarketInfo(OrderSymbol(), MODE_ASK);
   
   LogMessage("Closing order at price " + DoubleToString(price, 5));
   bool result = OrderClose(ticket, OrderLots(), price, Slippage);
   
   if(!result) {
      int error = GetLastError();
      LogMessage("Error closing trade: " + error + " - " + GetErrorText(error));
   } else {
      LogMessage("Successfully closed trade " + ticket);
   }
   
   return result;
}

// Function to sync trades
void SyncTrades() {
   if(isSyncing) return;
   isSyncing = true;
   
   TradeInfo serverTrades[];
   int serverTradeCount = 0;
   GetServerTrades(serverTrades, serverTradeCount);
   
   // Only process trades if we got a valid response
   if(serverTradeCount >= 0) {
      LogMessage("Found " + serverTradeCount + " trades on server");
      
      // Create a fast lookup array for server tickets
      int serverTickets[];
      ArrayResize(serverTickets, serverTradeCount);
      for(int i = 0; i < serverTradeCount; i++) {
         serverTickets[i] = serverTrades[i].ticket;
      }
      
      // First pass: Open missing trades
      RefreshRates();
      int openedCount = 0;
      
      for(int i = 0; i < serverTradeCount; i++) {
         if(OpenOnlyLot > 0 && serverTrades[i].lots != OpenOnlyLot) continue;
         
         bool exists = false;
         for(int j = OrdersTotal() - 1; j >= 0; j--) {
            if(OrderSelect(j, SELECT_BY_POS)) {
               string orderType = OrderType() == OP_BUY ? "buy" : "sell";
               if(OrderSymbol() == serverTrades[i].symbol && 
                  orderType == serverTrades[i].type &&
                  MathAbs(OrderLots() - serverTrades[i].lots * TradeMultiplier) < 0.001) {
                  exists = true;
                  break;
               }
            }
         }
         
         if(!exists) {
            int cmd = serverTrades[i].type == "buy" ? OP_BUY : OP_SELL;
            LogMessage("Opening new trade: Symbol=" + serverTrades[i].symbol + 
                      " Type=" + serverTrades[i].type + 
                      " Lots=" + DoubleToString(serverTrades[i].lots * TradeMultiplier, 2));
            
            if(!MarketInfo(serverTrades[i].symbol, MODE_DIGITS)) {
               LogMessage("Error: Symbol " + serverTrades[i].symbol + " not found in market watch");
               continue;
            }
            
            double openPrice = cmd == OP_BUY ? MarketInfo(serverTrades[i].symbol, MODE_ASK) : MarketInfo(serverTrades[i].symbol, MODE_BID);
            if(OrderSend(serverTrades[i].symbol, cmd, serverTrades[i].lots * TradeMultiplier, openPrice, Slippage, 0, 0) >= 0) {
               openedCount++;
            } else {
               LogMessage("Error opening trade: " + GetLastError() + " - " + GetErrorText(GetLastError()));
            }
         }
      }
      
      LogMessage("Opened " + openedCount + " new trades");
      
      // Second pass: Close extra local trades
      RefreshRates();
      int closedCount = 0;
      
      for(int i = OrdersTotal() - 1; i >= 0; i--) {
         if(!OrderSelect(i, SELECT_BY_POS)) continue;
         
         string orderType = OrderType() == OP_BUY ? "buy" : "sell";
         string orderSymbol = OrderSymbol();
         double orderLots = OrderLots();
         
         // Close trades that don't match our lot filter
         if(OpenOnlyLot > 0) {
            if(MathAbs(orderLots - OpenOnlyLot) >= 0.001) {
               LogMessage("Closing trade with non-matching lot size: " + DoubleToString(orderLots, 2) + 
                         " (OpenOnlyLot=" + DoubleToString(OpenOnlyLot, 2) + ")");
               double closePrice = OrderType() == OP_BUY ? MarketInfo(orderSymbol, MODE_BID) : MarketInfo(orderSymbol, MODE_ASK);
               if(OrderClose(OrderTicket(), orderLots, closePrice, Slippage)) {
                  closedCount++;
               } else {
                  LogMessage("Error closing trade: " + GetLastError() + " - " + GetErrorText(GetLastError()));
               }
               continue;
            }
         }
         
         bool found = false;
         for(int j = 0; j < serverTradeCount; j++) {
            if(orderSymbol == serverTrades[j].symbol && 
               orderType == serverTrades[j].type &&
               MathAbs(orderLots - serverTrades[j].lots * TradeMultiplier) < 0.001) {
               found = true;
               break;
            }
         }
         
         if(!found) {
            LogMessage("Closing extra trade: Symbol=" + orderSymbol + 
                      " Type=" + orderType + 
                      " Lots=" + DoubleToString(orderLots, 2));
                      
            double closePrice = OrderType() == OP_BUY ? MarketInfo(orderSymbol, MODE_BID) : MarketInfo(orderSymbol, MODE_ASK);
            if(OrderClose(OrderTicket(), orderLots, closePrice, Slippage)) {
               closedCount++;
            } else {
               LogMessage("Error closing trade: " + GetLastError() + " - " + GetErrorText(GetLastError()));
            }
         }
      }
      
      LogMessage("Closed " + closedCount + " extra local trades");
      LogMessage("Sync complete");
   } else {
      LogMessage("Skipping trade sync due to invalid response - Will retry on next interval");
   }
   
   isSyncing = false;
}

// Initialize the EA
int OnInit()
{
   LogMessage("Initializing " + EA_NAME + " v1.00");
   LogMessage("Server URL: " + ServerURL);
   LogMessage("Sync Interval: " + SyncInterval + " seconds");
   LogMessage("Trade Multiplier: " + TradeMultiplier);
   if(OpenOnlyLot > 0) {
      LogMessage("Filtering for lot size: " + DoubleToString(OpenOnlyLot, 2));
   }
   
   // Set timer to run every second for more precise control
   EventSetTimer(1);  // 1 second intervals
   // Run initial sync
   SyncTrades();
   lastSyncTime = TimeLocal();  // Use local time instead of server time
   
   return(INIT_SUCCEEDED);
}

// Deinitialize the EA
void OnDeinit(const int reason)
{
   LogMessage("Shutting down EA. Reason: " + reason);
   EventKillTimer();
}

// Timer function - primary execution method
void OnTimer()
{
   // Check if sync interval has elapsed (using local time)
   if(TimeLocal() - lastSyncTime >= SyncInterval)
   {
      LogMessage("Sync interval reached, starting sync");
      SyncTrades();
      lastSyncTime = TimeLocal();  // Update with local time
   }
}

// OnTick function - kept as backup but not primary execution method
void OnTick()
{
   // No need to check on every tick since we have the timer
   // This is just a backup in case timer fails
   if(TimeLocal() - lastSyncTime >= SyncInterval * 2) // Double interval as backup
   {
      LogMessage("Backup sync triggered via tick");
      SyncTrades();
      lastSyncTime = TimeLocal();  // Update with local time
   }
}
