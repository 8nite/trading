#property copyright "Your Name"
#property link      "https://your-website.com"
#property version   "1.00"
#property strict

// External inputs
extern string   ServerURL = "https://mt4.nexvision.cc/api/signals";  // API Server URL for signals
extern string   APIKey = "";                    // API Key for authentication
extern int      UpdateInterval = 5;                                 // Update interval in seconds
extern int      MaxRetries = 3;                                     // Maximum retry attempts
extern int      RetryDelay = 1000;                                 // Delay between retries in milliseconds
extern string   AccountNameOverride = "";                          // Override for account name if MT4 doesn't provide it

// Global variables
datetime lastUpdate = 0;
bool isProcessing = false;  // Flag to prevent concurrent processing
string EA_NAME = "SignalUploader";

// Initialize the EA
int OnInit()
{
   // Debug log all account information
   LogMessage("Account Details:");
   LogMessage("Account Number: " + IntegerToString(AccountNumber()));
   LogMessage("Account Name from MT4: " + AccountName());
   LogMessage("Account Company: " + AccountCompany());
   LogMessage("Account Server: " + AccountServer());
   LogMessage("Account Currency: " + AccountCurrency());
   LogMessage("Account Balance: " + DoubleToString(AccountBalance(), 2));
   LogMessage("Account Equity: " + DoubleToString(AccountEquity(), 2));
   
   EventSetTimer(1);  // Set timer for 1 second intervals for more precise control
   return(INIT_SUCCEEDED);
}

// Deinitialize the EA
void OnDeinit(const int reason)
{
   EventKillTimer();
   Print(EA_NAME + " stopped. Reason: ", reason);
}

// Timer function - primary execution method
void OnTimer()
{
   // Check if it's time to update using local time
   if(TimeLocal() - lastUpdate >= UpdateInterval)
   {
      UploadSignals();
      lastUpdate = TimeLocal();
   }
}

// OnTick function - kept as backup but not primary execution method
void OnTick()
{
   // This is just a backup in case timer fails
   if(TimeLocal() - lastUpdate >= UpdateInterval * 2)  // Double interval as backup
   {
      Print("Backup upload triggered via tick");
      UploadSignals();
      lastUpdate = TimeLocal();
   }
}

// Function to upload signals
void UploadSignals()
{
   // Wait for trade context to be free before starting
   int waitCount = 0;
   while(IsTradeContextBusy() && waitCount < 5)
   {
      Sleep(100);
      waitCount++;
   }
   
   if(IsTradeContextBusy())
   {
      LogMessage("Trade context still busy after waiting, skipping this update");
      return;
   }
   
   if(isProcessing)
   {
      LogMessage("Already processing signals, skipping this update");
      return;
   }
   
   isProcessing = true;
   bool hasErrors = false;
   
   RefreshRates();  // Refresh rates before processing
   
   string accountName = AccountNameOverride;
   if(accountName == "") {
      accountName = AccountName();
      if(accountName == "" || accountName == "0") {
         // If still empty, try to construct a meaningful name
         accountName = AccountCompany() + "_" + AccountServer() + "_" + IntegerToString(AccountNumber());
      }
   }
   
   int totalTrades = OrdersTotal();
   string trades = StringFormat(
      "{" +
      "\"accountId\":%d," +
      "\"accountName\":\"%s\"," +
      "\"balance\":%.2f," +
      "\"equity\":%.2f," +
      "\"trades\":[",
      AccountNumber(),
      accountName,
      AccountBalance(),
      AccountEquity()
   );
   
   // Add account information logging
   LogMessage(StringFormat(
      "Uploading account info - ID: %d, Name: %s, Balance: %.2f, Equity: %.2f",
      AccountNumber(),
      accountName,
      AccountBalance(),
      AccountEquity()
   ));
   
   int openTradesCount = 0;
   
   // First build the trades JSON string
   for(int i = 0; i < totalTrades; i++)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) {
         int error = GetLastError();
         LogMessage("Error selecting order: " + IntegerToString(error) + " - " + GetErrorText(error));
         hasErrors = true;
         continue;
      }
      
      // Add comma if not first trade
      if(openTradesCount > 0) trades += ",";
      
      trades += StringFormat(
         "{" +
         "\"ticket\":%d," +
         "\"symbol\":\"%s\"," +
         "\"type\":\"%s\"," +
         "\"lots\":%.2f," +
         "\"openPrice\":%.5f," +
         "\"stopLoss\":%.5f," +
         "\"takeProfit\":%.5f," +
         "\"openTime\":\"%s\"," +
         "\"profit\":%.2f" +
         "}",
         OrderTicket(),
         OrderSymbol(),
         OrderTypeToString(OrderType()),
         OrderLots(),
         OrderOpenPrice(),
         OrderStopLoss(),
         OrderTakeProfit(),
         TimeToString(OrderOpenTime(), TIME_DATE|TIME_SECONDS),
         OrderProfit()
      );
      
      openTradesCount++;
   }
   
   trades += "]}";
   
   if(openTradesCount == 0)
   {
      LogMessage("No open trades for account " + IntegerToString(AccountNumber()) + " - sending heartbeat update");
   }
   else
   {
      LogMessage("Found " + IntegerToString(openTradesCount) + " open trades for account " + IntegerToString(AccountNumber()));
   }
   
   LogMessage("Sending signals via POST");
   
   bool requestSuccess = false;
   int retryCount = 0;
   int lastError = 0;
   
   while(!requestSuccess && retryCount < MaxRetries)
   {
      if(retryCount > 0)
      {
         LogMessage("Retry attempt " + IntegerToString(retryCount) + " of " + IntegerToString(MaxRetries));
         Sleep(RetryDelay);  // Wait before retry
         RefreshRates();     // Refresh rates before retry
         
         // Check trade context again
         waitCount = 0;
         while(IsTradeContextBusy() && waitCount < 5)
         {
            Sleep(100);
            waitCount++;
         }
         
         if(IsTradeContextBusy())
         {
            LogMessage("Trade context still busy, trying next retry");
            retryCount++;
            continue;
         }
      }
      
      string headers = "Content-Type: application/json\r\n" +
                      "x-api-key: " + APIKey + "\r\n";
      char post[];
      char result[];
      string result_headers;
      
      // Convert JSON string to char array for POST
      StringToCharArray(trades, post, 0, StringLen(trades));
      
      ResetLastError();
      int res = WebRequest(
         "POST",             // Method
         ServerURL,          // URL
         headers,            // Headers
         5000,              // Timeout
         post,              // POST data
         result,            // Response data
         result_headers     // Response headers
      );
      
      if(res == -1)
      {
         lastError = GetLastError();
         
         if(lastError == ERR_WEBREQUEST_INVALID_ADDRESS)
         {
            LogMessage("Please add the URL '" + ServerURL + "' to the list of allowed URLs in MT4 options");
            hasErrors = true;
            break;  // Fatal error, no retry
         }
         else if(lastError == 5200)  // ERR_TRADE_CONTEXT_BUSY
         {
            LogMessage("Trade context busy during request, waiting before retry...");
            retryCount++;
            continue;  // Try again
         }
         else
         {
            LogMessage("WebRequest error: " + IntegerToString(lastError) + " - " + GetErrorText(lastError));
            retryCount++;
            continue;  // Try again for other errors
         }
      }
      else if(res != 200)
      {
         LogMessage("HTTP Error: " + IntegerToString(res) + " - Response: " + CharArrayToString(result));
         retryCount++;
         continue;  // Try again for non-200 responses
      }
      else
      {
         string response = CharArrayToString(result);
         // Try to parse the response to verify it's valid
         if(StringFind(response, "\"success\":true") >= 0)
         {
            LogMessage("Successfully uploaded " + IntegerToString(openTradesCount) + " signals for account " + IntegerToString(AccountNumber()));
            requestSuccess = true;
         }
         else
         {
            LogMessage("Invalid response format: " + response);
            hasErrors = true;
            retryCount++;
            continue;
         }
      }
   }
   
   if(!requestSuccess)
   {
      LogMessage("Failed to upload signals after " + IntegerToString(MaxRetries) + " attempts. Last error: " + IntegerToString(lastError) + " - " + GetErrorText(lastError));
      hasErrors = true;
   }
   
   LogMessage("Upload process complete" + (hasErrors ? " with errors" : ""));
   isProcessing = false;
}

// Helper function to get error description
string GetErrorText(int error_code)
{
   string error_string;
   switch(error_code)
   {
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
      case 4000: error_string="No URL specified"; break;
      case 4001: error_string="Cannot connect to specified URL"; break;
      case 4002: error_string="Invalid URL"; break;
      case 4003: error_string="HTTP request failed"; break;
      case 4014: error_string="URL access denied"; break;
      case 4015: error_string="Failed to read HTTP response"; break;
      default:  error_string="Unknown error " + IntegerToString(error_code); break;
   }
   return error_string;
}

// Helper function for logging
void LogMessage(string message)
{
   Print(EA_NAME + ": " + TimeToString(TimeLocal(), TIME_DATE|TIME_SECONDS) + " - " + message);
}

// Helper function to convert OrderType to string
string OrderTypeToString(int type)
{
   switch(type)
   {
      case OP_BUY: return "buy";
      case OP_SELL: return "sell";
      case OP_BUYLIMIT: return "buylimit";
      case OP_SELLLIMIT: return "selllimit";
      case OP_BUYSTOP: return "buystop";
      case OP_SELLSTOP: return "sellstop";
      default: return "unknown";
   }
} 
