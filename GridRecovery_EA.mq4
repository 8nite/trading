//+------------------------------------------------------------------+
//| GridRecovery_EA.mq4                                              |
//| Clone of strategy found in DetailedStatement.htm (acct 11632704) |
//|                                                                  |
//| Reverse-engineered mechanics (from 12,002 closed trades):        |
//|  - Per-symbol, per-direction grid/martingale recovery cycles     |
//|  - Lot ladder observed: 0.01,0.02,0.03,0.05,0.07,1.20,1.90,...   |
//|  - Median grid step ~52 pips (IQR 34-78) -> ATR-based step       |
//|  - Basket money take-profit ~ $100-113 per 1.00 lot in cycle     |
//|  - Entries Mon-Thu only, broker hours 02:00-22:00 (no Fridays)   |
//|  - NO stop loss, NO time expiry: recovery via averaging down     |
//|                                                                  |
//| Backtest finding: a time-based EXPIRY destroys this strategy     |
//| (7d expiry turned +$25.8k into -$1.2k). Risk is controlled by    |
//| DEPTH CAP + EQUITY STOP instead.                                 |
//|                                                                  |
//| Attach to ONE chart per symbol. Manages that symbol only.        |
//+------------------------------------------------------------------+
#property strict
#property version   "1.00"

//--- lot ladder exactly as observed in the statement
input string LotLadder        = "0.01,0.02,0.03,0.05,0.07,1.20,1.90,3.00,8.00,12.50";
input int    MaxDepth         = 5;       // cap rungs used (5 = stop at 0.07; statement went 10 deep = 12.50 lots!)
input bool   UseBuyCycles     = true;
input bool   UseSellCycles    = true;

//--- grid spacing (ATR based, clamped; observed median 52 pips, IQR 34-78)
input int    ATRPeriod        = 14;
input ENUM_TIMEFRAMES ATRTF   = PERIOD_H4;
input double ATRMult          = 0.8;
input double MinStepPips      = 30;
input double MaxStepPips      = 110;

//--- basket take profit in account currency per 1.00 lot of total cycle volume
input double BasketTPperLot   = 100.0;   // $ per 1.00 lot (observed median ~$113/lot)
input double SingleTPperLot   = 72.0;    // observed for single-trade cycles

//--- entry filter (approximation; the statement cannot reveal the true signal)
input int    EntryStartHour   = 2;       // broker hour window observed: 2..22
input int    EntryEndHour     = 22;
input bool   TradeMonday      = true;
input bool   TradeTuesday     = true;
input bool   TradeWednesday   = true;
input bool   TradeThursday    = true;    // statement rarely entered Thu (589 of 9042)
input bool   TradeFriday      = false;   // ZERO Friday entries observed
input int    RSIPeriod        = 14;
input double RSIBuyLevel      = 30.0;    // fade extremes: RSI<30 -> buy cycle
input double RSISellLevel     = 70.0;    // RSI>70 -> sell cycle
input int    CooldownMinutes  = 60;      // pause after a cycle closes

//--- risk controls (REPLACEMENT for time expiry - see header note)
input double EquityStopPct    = 2.0;     // close whole cycle if floating loss >= x% of equity
input double MaxCycleLots     = 1.0;     // hard cap on summed lots per cycle (0=off)
input double MaxSpreadPips    = 5.0;     // max spread filter in pips before placing market orders (0=off)
input int    Slippage         = 3;
input int    MagicBase        = 116327;  // buy = MagicBase+1, sell = MagicBase+2

//+------------------------------------------------------------------+
double Ladder[];
int    LadderN;

datetime lastCycleCloseBuy = 0, lastCycleCloseSell = 0;

//+------------------------------------------------------------------+
int OnInit()
{
   // parse ladder
   string parts[];
   LadderN = StringSplit(LotLadder, ',', parts);
   ArrayResize(Ladder, LadderN);
   for(int i=0;i<LadderN;i++) Ladder[i] = StringToDouble(parts[i]);
   if(MaxDepth < LadderN) LadderN = MaxDepth;
   Print("GridRecovery_EA init on ", Symbol(), " ladder rungs: ", LadderN);
   return(INIT_SUCCEEDED);
}

//+------------------------------------------------------------------+
// helpers
//+------------------------------------------------------------------+
double PipPoint() { return (Digits==3 || Digits==5) ? 10*Point : Point; }

double GridStepPrice()
{
   double atr = iATR(Symbol(), ATRTF, ATRPeriod, 0);
   double mn  = MinStepPips*PipPoint();
   double mx  = MaxStepPips*PipPoint();
   double st  = atr*ATRMult;
   if(st < mn) st = mn;
   if(st > mx) st = mx;
   return st;
}

// cycle state for one side: count, total lots, floating P/L, worst(open) price, last entry price
void CycleState(int magic, int &count, double &lots, double &pl, double &lastPrice)
{
   count=0; lots=0; pl=0; lastPrice=0;
   datetime newest=0;
   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderMagicNumber()!=magic || OrderSymbol()!=Symbol()) continue;
      count++;
      lots += OrderLots();
      pl   += OrderProfit()+OrderSwap()+OrderCommission();
      if(OrderOpenTime()>newest){ newest=OrderOpenTime(); lastPrice=OrderOpenPrice(); }
   }
}

void CloseCycle(int magic)
{
   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderMagicNumber()!=magic || OrderSymbol()!=Symbol()) continue;
      bool ok;
      if(OrderType()==OP_BUY)  ok=OrderClose(OrderTicket(),OrderLots(),Bid,Slippage,clrNONE);
      else                     ok=OrderClose(OrderTicket(),OrderLots(),Ask,Slippage,clrNONE);
      if(!ok) Print("close failed ", OrderTicket(), " err ", GetLastError());
   }
   if(magic==MagicBase+1) lastCycleCloseBuy  = TimeCurrent();
   else                   lastCycleCloseSell = TimeCurrent();
}

bool EntryWindowOK()
{
   MqlDateTime dt; TimeToStruct(TimeCurrent(), dt);
   if(dt.day_of_week==1 && !TradeMonday)    return false;
   if(dt.day_of_week==2 && !TradeTuesday)   return false;
   if(dt.day_of_week==3 && !TradeWednesday) return false;
   if(dt.day_of_week==4 && !TradeThursday)  return false;
   if(dt.day_of_week==5 && !TradeFriday)    return false;
   if(dt.day_of_week==0 || dt.day_of_week==6) return false;
   if(dt.hour < EntryStartHour || dt.hour > EntryEndHour) return false;
   return true;
}

int EntrySignal()  // +1 buy, -1 sell, 0 none  (fade RSI extremes)
{
   double r = iRSI(Symbol(), PERIOD_CURRENT, RSIPeriod, PRICE_CLOSE, 0);
   if(r < RSIBuyLevel)  return  1;
   if(r > RSISellLevel) return -1;
   return 0;
}

void OpenRung(int magic, int type, double lots)
{
   if(MaxSpreadPips > 0)
   {
      double pip = PipPoint();
      double pt  = Point;
      if(pt > 0 && pip > 0)
      {
         double curSpreadPips = (MarketInfo(Symbol(), MODE_SPREAD) * pt) / pip;
         if(curSpreadPips > MaxSpreadPips)
         {
            Print("Skip OpenRung: Spread ", DoubleToString(curSpreadPips, 1), "p > MaxSpreadPips ", DoubleToString(MaxSpreadPips, 1), "p");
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

   lots = MathRound(lots / step) * step;
   lots = MathMax(minLot, MathMin(maxLot, lots));
   lots = NormalizeDouble(lots, lotDigits);

   double price = (type==OP_BUY)? Ask : Bid;
   int tk = OrderSend(Symbol(), type, lots, price, Slippage, 0, 0,
                      "GridRec", magic, 0, (type==OP_BUY)?clrDodgerBlue:clrTomato);
   if(tk<0) Print("OrderSend failed lots=",lots," err=",GetLastError());
}

void ManageSide(int magic, int type)
{
   int count; double lots, pl, lastPrice;
   CycleState(magic, count, lots, pl, lastPrice);

   //--- equity stop: the ONLY loss-taking mechanism (replaces time expiry)
   if(count>0 && EquityStopPct>0)
   {
      if(pl <= -AccountEquity()*EquityStopPct/100.0)
      {
         Print("EQUITY STOP hit side ", (type==OP_BUY?"BUY":"SELL"), " floating=",pl);
         CloseCycle(magic);
         return;
      }
   }

   //--- basket take profit
   if(count>0)
   {
      double perLot = (count==1)? SingleTPperLot : BasketTPperLot;
      if(pl >= lots*perLot)
      {
         CloseCycle(magic);
         return;
      }
   }

   //--- add rung if price moved GridStep against last entry
   if(count>0 && count<LadderN)
   {
      double step = GridStepPrice();
      bool adverse = (type==OP_BUY) ? (Bid < lastPrice - step) : (Ask > lastPrice + step);
      if(adverse)
      {
         if(MaxCycleLots>0 && lots+Ladder[count] > MaxCycleLots) return;
         OpenRung(magic, type, Ladder[count]);   // rung index = current depth
      }
      return;
   }

   //--- start new cycle
   if(count==0 && EntryWindowOK())
   {
      datetime cd = (type==OP_BUY)? lastCycleCloseBuy : lastCycleCloseSell;
      if(TimeCurrent()-cd < CooldownMinutes*60) return;
      int sig = EntrySignal();
      if((type==OP_BUY  && sig== 1 && UseBuyCycles) ||
         (type==OP_SELL && sig==-1 && UseSellCycles))
         OpenRung(magic, type, Ladder[0]);
   }
}

//+------------------------------------------------------------------+
void OnTick()
{
   if(UseBuyCycles)  ManageSide(MagicBase+1, OP_BUY);
   if(UseSellCycles) ManageSide(MagicBase+2, OP_SELL);
}
//+------------------------------------------------------------------+
