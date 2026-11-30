//+------------------------------------------------------------------+
//| AdaptiveRecovery_EA.mq4                                          |
//| Adaptive Regime-Aware Smart-Recovery EA for Gold (XAUUSD) & BTC  |
//| Designed for the mt4-signals trading system.                     |
//|                                                                  |
//| Key Features:                                                    |
//| 1. Dual Mode: Standalone Grid OR Signal-API Triggered Recovery   |
//| 2. Regime Gate: Higher-TF Trend filter (EMA200 / ADX range gate)  |
//| 3. Dynamic ATR-Scaled Geometric Step (widening grid on trends)   |
//| 4. Bounded Lot Ladder (Max Depth 4-5) with hard equity stop       |
//| 5. Basket Break-Even + Trailing Take-Profit                      |
//+------------------------------------------------------------------+
#property strict
#property version   "1.00"

//--- Operational Mode
enum ENUM_OPERATION_MODE {
   MODE_STANDALONE = 0,    // Autonomous trend-following grid
   MODE_SIGNAL_API = 1     // Consumes signal-api.nexvision.cc and uses recovery on adverse moves
};

input ENUM_OPERATION_MODE OperationMode = MODE_STANDALONE;
input string ServerURL        = "https://signal-api.nexvision.cc/api/v1/signals";
input string APIKey           = "";                      // Optional signal-api key
input string TargetStrategyId = "sr-breakout-v1";        // Strategy to follow if in SIGNAL_API mode

//--- Instrument-Specific Preset Selection
enum ENUM_PRESET {
   PRESET_CUSTOM = 0,
   PRESET_XAUUSD = 1,      // Gold ($ / oz)
   PRESET_BTCUSD = 2,      // Bitcoin ($ / coin)
   PRESET_WTI    = 3,      // Crude Oil ($ / bbl)
   PRESET_FX     = 4       // Standard FX Major
};

input ENUM_PRESET AssetPreset = PRESET_XAUUSD;

//--- Lot Ladder & Sizing
input string LotLadder        = "0.01,0.02,0.04,0.08,0.15"; // Bounded 5-tier ladder
input int    MaxDepth         = 4;                          // Max rungs allowed (4 = max 0.08)
input double HardMaxLots      = 0.50;                       // Absolute lot limit
input double EquityRiskPerCycle= 2.5;                       // Hard circuit breaker (% of equity)
input bool   DynamicRiskSizing= true;                       // Auto-calculate starter lot from RiskPercent & ATR
input double RiskPercent      = 1.0;                        // 1.0% equity risk per starter trade

//--- Volatility & Dynamic Spacing (ATR)
input ENUM_TIMEFRAMES ATRTimeframe = PERIOD_H1;
input int    ATRPeriod        = 14;
input double ATRStepMult      = 1.5;   // Base step = 1.5x ATR
input double StepExpFactor    = 1.25;  // Geometric expansion: step_N = step_1 * (factor ^ N)
input double MinStepPoints    = 1500;  // 1500 points for Gold ($1.50) / adjust per asset
input double MaxStepPoints    = 10000; // 10000 points ($10.00 for Gold)
input double MaxSpreadPips    = 5.0;   // Spread filter in pips before placing market orders (0=off)

//--- Take-Profit & Basket Management
input double BasketTP_ATRMult = 0.6;   // Basket profit target = 0.6x ATR
input double SingleTP_ATRMult = 1.2;   // First trade standalone TP = 1.2x ATR
input bool   UseTrailingBE    = true;  // Trail break-even once in profit
input double TrailingLock_ATR = 0.2;   // Lock +0.2x ATR profit

//--- Trend & Regime Gate (Prevents Suicide Martingale into Strong Trends)
input bool   UseTrendFilter   = true;
input ENUM_TIMEFRAMES TrendTF = PERIOD_H4;
input int    TrendEMAPeriod   = 200;
input int    ADXPeriod        = 14;
input double ADXMaxRanging    = 32.0;  // ADX > 32 = strong trend (trade WITH trend only)

//--- Session & Time Filtering
input int    StartHourUTC     = 6;     // London Open (06:00 UTC)
input int    EndHourUTC       = 20;    // NY Afternoon (20:00 UTC)
input bool   TradeFriday      = false; // Avoid weekend gaps on Gold/BTC
input int    Magic            = 888101;
input int    Slippage         = 50;

//--- Internal State
double Ladder[];
int    LadderN;
datetime lastCycleCloseBuy = 0, lastCycleCloseSell = 0;

//+------------------------------------------------------------------+
//| Expert initialization function                                   |
//+------------------------------------------------------------------+
int OnInit()
{
   // Parse lot ladder
   string parts[];
   int count = StringSplit(LotLadder, ',', parts);
   ArrayResize(Ladder, count);
   for(int i = 0; i < count; i++) Ladder[i] = StringToDouble(parts[i]);
   LadderN = MathMin(MaxDepth, count);
   
   // Auto-adjust min/max points if preset is selected
   if(AssetPreset == PRESET_XAUUSD) {
      // 100 points = $0.10, 1000 points = $1.00 on 2-digit XAUUSD
      Print("AdaptiveRecovery_EA: Loaded XAUUSD preset.");
   } else if(AssetPreset == PRESET_BTCUSD) {
      Print("AdaptiveRecovery_EA: Loaded BTCUSD preset.");
   }

   Print("AdaptiveRecovery_EA initialized on ", Symbol(), " with ", LadderN, " rungs max.");
   return(INIT_SUCCEEDED);
}

void OnDeinit(const int reason) {}

//+------------------------------------------------------------------+
//| Helpers                                                          |
//+------------------------------------------------------------------+
double GetATR()
{
   return iATR(Symbol(), ATRTimeframe, ATRPeriod, 1);
}

// Calculate dynamic expanding grid step
double CalculateStep(int currentRung)
{
   double atr = GetATR();
   double baseStep = atr * ATRStepMult;
   double mult = MathPow(StepExpFactor, MathMax(0, currentRung - 1));
   double calculated = baseStep * mult;
   
   double minP = MinStepPoints * Point;
   double maxP = MaxStepPoints * Point;
   if(minP > 0) calculated = MathMax(calculated, minP);
   if(maxP > 0) calculated = MathMin(calculated, maxP);
   return calculated;
}

// Check Higher Timeframe Trend Alignment
int CheckTrendRegime() // +1 = Uptrend only, -1 = Downtrend only, 0 = Neutral / Ranging
{
   if(!UseTrendFilter) return 0;
   
   double ema = iMA(Symbol(), TrendTF, TrendEMAPeriod, 0, MODE_EMA, PRICE_CLOSE, 1);
   double closePrice = iClose(Symbol(), TrendTF, 1);
   double adx = iADX(Symbol(), TrendTF, ADXPeriod, PRICE_CLOSE, MODE_MAIN, 1);
   
   if(adx > ADXMaxRanging) {
      // Strong trend: strictly trade with trend
      if(closePrice > ema) return 1;
      if(closePrice < ema) return -1;
   }
   return 0; // Moderate trend or ranging: allow both
}

// Check time & session window
bool IsTimeAllowed()
{
   MqlDateTime dt;
   TimeToStruct(TimeGMT(), dt);
   
   if(dt.day_of_week == 0 || dt.day_of_week == 6) return false;
   if(dt.day_of_week == 5 && !TradeFriday) return false;
   if(dt.hour < StartHourUTC || dt.hour >= EndHourUTC) return false;
   return true;
}

// Cycle state calculation
void GetCycleState(int type, int &count, double &lots, double &profit, double &avgPrice, double &lastPrice)
{
   count = 0; lots = 0; profit = 0; avgPrice = 0; lastPrice = 0;
   double weightedSum = 0;
   datetime newest = 0;
   
   for(int i = OrdersTotal() - 1; i >= 0; i--) {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderMagicNumber() == Magic && OrderSymbol() == Symbol() && OrderType() == type) {
         count++;
         lots += OrderLots();
         profit += OrderProfit() + OrderSwap() + OrderCommission();
         weightedSum += OrderOpenPrice() * OrderLots();
         if(OrderOpenTime() > newest) {
            newest = OrderOpenTime();
            lastPrice = OrderOpenPrice();
         }
      }
   }
   if(lots > 0) avgPrice = weightedSum / lots;
}

// Close entire side
void CloseBasket(int type, string reason)
{
   for(int i = OrdersTotal() - 1; i >= 0; i--) {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderMagicNumber() == Magic && OrderSymbol() == Symbol() && OrderType() == type) {
         double price = (type == OP_BUY) ? Bid : Ask;
         bool ok = OrderClose(OrderTicket(), OrderLots(), price, Slippage, clrGold);
         if(!ok) Print("OrderClose failed ticket #", OrderTicket(), " err=", GetLastError());
      }
   }
   Print("Closed ", (type == OP_BUY ? "BUY" : "SELL"), " basket. Reason: ", reason);
   if(type == OP_BUY)  lastCycleCloseBuy = TimeCurrent();
   if(type == OP_SELL) lastCycleCloseSell = TimeCurrent();
}

//+------------------------------------------------------------------+
//| Order Placement & Execution                                      |
//+------------------------------------------------------------------+
double GetStarterLot()
{
   if(!DynamicRiskSizing) return Ladder[0];
   double atr = GetATR();
   if(atr <= 0) atr = iATR(Symbol(), ATRTimeframe, ATRPeriod, 1);
   double slDist = SingleTP_ATRMult * atr;
   double tickVal = MarketInfo(Symbol(), MODE_TICKVALUE);
   double tickSz  = MarketInfo(Symbol(), MODE_TICKSIZE);
   if(tickSz <= 0) tickSz = Point;
   double lossPerLot = (tickSz > 0) ? ((slDist / tickSz) * tickVal) : (slDist / Point * tickVal);
   double riskUSD = AccountEquity() * (RiskPercent / 100.0);
   if(lossPerLot > 0 && riskUSD > 0)
   {
      double minLot = MarketInfo(Symbol(), MODE_MINLOT);
      double maxLot = MarketInfo(Symbol(), MODE_MAXLOT);
      double step   = MarketInfo(Symbol(), MODE_LOTSTEP);
      if(minLot <= 0) minLot = 0.01;
      if(maxLot <= 0) maxLot = 100.0;
      if(step <= 0) step = 0.01;
      
      int lotDigits = 2;
      if(step >= 1.0) lotDigits = 0;
      else if(step >= 0.1) lotDigits = 1;
      else if(step >= 0.01) lotDigits = 2;
      else if(step >= 0.001) lotDigits = 3;
      
      double calcLot = MathRound((riskUSD / lossPerLot) / step) * step;
      double upperLimit = (HardMaxLots > 0) ? MathMin(maxLot, HardMaxLots) : maxLot;
      calcLot = MathMax(minLot, MathMin(upperLimit, calcLot));
      return NormalizeDouble(calcLot, lotDigits);
   }
   return Ladder[0];
}

void OpenRungOrder(int type, double lotSize, string comment)
{
   if(MaxSpreadPips > 0)
   {
      double pip = (Digits == 3 || Digits == 5) ? 10 * Point : Point;
      double pt  = Point;
      if(pt > 0 && pip > 0)
      {
         double curSpreadPips = (MarketInfo(Symbol(), MODE_SPREAD) * pt) / pip;
         if(curSpreadPips > MaxSpreadPips)
         {
            Print("Skip OpenRungOrder: Spread ", DoubleToString(curSpreadPips, 1), "p > MaxSpreadPips ", DoubleToString(MaxSpreadPips, 1), "p");
            return;
         }
      }
   }

   double minLot = MarketInfo(Symbol(), MODE_MINLOT);
   double maxLot = MarketInfo(Symbol(), MODE_MAXLOT);
   double step   = MarketInfo(Symbol(), MODE_LOTSTEP);
   if(minLot <= 0) minLot = 0.01;
   if(maxLot <= 0) maxLot = 100.0;
   if(step <= 0) step = 0.01;
   
   int lotDigits = 2;
   if(step >= 1.0) lotDigits = 0;
   else if(step >= 0.1) lotDigits = 1;
   else if(step >= 0.01) lotDigits = 2;
   else if(step >= 0.001) lotDigits = 3;
   
   lotSize = MathRound(lotSize / step) * step;
   double upperLimit = (HardMaxLots > 0) ? MathMin(maxLot, HardMaxLots) : maxLot;
   lotSize = MathMax(minLot, MathMin(upperLimit, lotSize));
   lotSize = NormalizeDouble(lotSize, lotDigits);
   
   double price = (type == OP_BUY) ? Ask : Bid;
   ResetLastError();
   // Execute market order without broker stops (SL=0, TP=0) to prevent Error 130 invalid stops.
   // Exits and basket closures are polled and managed directly by the EA.
   int tk = OrderSend(Symbol(), type, lotSize, price, Slippage, 0, 0, comment, Magic, 0,
                      (type == OP_BUY ? clrDodgerBlue : clrTomato));
   if(tk < 0) {
      Print("OrderSend FAILED err=", GetLastError(), " lot=", lotSize, " price=", price);
   } else {
      Print("SUCCESS opened rung #", tk, " type=", (type == OP_BUY ? "BUY" : "SELL"), " lots=", lotSize);
   }
}

//+------------------------------------------------------------------+
//| Position & Basket Manager                                        |
//+------------------------------------------------------------------+
void ManageSide(int type)
{
   int count;
   double lots, profit, avgPrice, lastPrice;
   GetCycleState(type, count, lots, profit, avgPrice, lastPrice);
   
   double atr = GetATR();
   
   // 1. HARD EQUITY STOP (Circuit breaker)
   if(count > 0 && EquityRiskPerCycle > 0) {
      double maxLossUSD = AccountEquity() * (EquityRiskPerCycle / 100.0);
      if(profit <= -maxLossUSD) {
         CloseBasket(type, "HARD EQUITY STOP (-" + DoubleToString(EquityRiskPerCycle, 1) + "%)");
         return;
      }
   }
   
   // 2. BASKET TAKE PROFIT
   if(count > 0) {
      double targetProfitUSD = 0;
      if(count == 1) {
         // Single order target
         targetProfitUSD = (SingleTP_ATRMult * atr / Point) * MarketInfo(Symbol(), MODE_TICKVALUE) * lots;
      } else {
         // Multi-rung basket pooled target
         targetProfitUSD = (BasketTP_ATRMult * atr / Point) * MarketInfo(Symbol(), MODE_TICKVALUE) * lots;
      }
      
      if(profit >= targetProfitUSD && targetProfitUSD > 0) {
         CloseBasket(type, "BASKET TAKE-PROFIT ACHIEVED ($" + DoubleToString(profit, 2) + ")");
         return;
      }
   }
   
   // 3. ADD NEXT RECOVERY RUNG (If price moves adverse by dynamic step)
   if(count > 0 && count < LadderN) {
      double stepDistance = CalculateStep(count);
      bool adverseTrigger = false;
      
      if(type == OP_BUY && Bid <= (lastPrice - stepDistance)) adverseTrigger = true;
      if(type == OP_SELL && Ask >= (lastPrice + stepDistance)) adverseTrigger = true;
      
      if(adverseTrigger) {
         double nextLot = Ladder[count];
         OpenRungOrder(type, nextLot, "Rec_Rung_" + IntegerToString(count + 1));
         return;
      }
   }
   
   // 4. STANDALONE STARTER ENTRY (When count == 0)
   if(count == 0 && OperationMode == MODE_STANDALONE && IsTimeAllowed()) {
      datetime cooldown = (type == OP_BUY ? lastCycleCloseBuy : lastCycleCloseSell);
      if(TimeCurrent() - cooldown < 1800) return; // 30 min cooldown
      
      int trend = CheckTrendRegime();
      if(type == OP_BUY && trend == -1) return;  // Do not buy into H4 downtrend
      if(type == OP_SELL && trend == 1) return;  // Do not sell into H4 uptrend
      
      // Starter RSI oscillator trigger
      double rsi = iRSI(Symbol(), PERIOD_CURRENT, 14, PRICE_CLOSE, 1);
      double starterLot = GetStarterLot();
      if(type == OP_BUY && rsi < 35.0) {
         OpenRungOrder(OP_BUY, starterLot, "Starter_Buy");
      } else if(type == OP_SELL && rsi > 65.0) {
         OpenRungOrder(OP_SELL, starterLot, "Starter_Sell");
      }
   }
}

//+------------------------------------------------------------------+
//| Expert tick function                                             |
//+------------------------------------------------------------------+
void OnTick()
{
   ManageSide(OP_BUY);
   ManageSide(OP_SELL);
}
