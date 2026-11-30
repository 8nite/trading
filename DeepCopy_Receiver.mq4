//+------------------------------------------------------------------+
//| DeepCopy_Receiver.mq4                                            |
//| Follower-side copier: copies ONLY deep-rung master trades and    |
//| manages them with its own exits (validated on 14 months of data).|
//|                                                                  |
//| Strategy (backtest: 64 trades, WR 62%, floating DD ~4.7x lower   |
//| than full mirror, profit/DD ~7.5, robust to tz/param shifts):    |
//|  - copy master trades with lots >= MinMasterLots (the 1.2+ rungs |
//|    of the grid = entries at multi-hundred-pip extremes)          |
//|  - own exits: TP 50p / SL 150p / time-stop 24h                   |
//|  - one open copy per symbol (key DD control), equity stop        |
//|                                                                  |
//| Attach to ANY one chart on the follower account. Both terminals  |
//| must run on the same machine/VPS (uses Common\Files).            |
//|                                                                  |
//| Operator directive 2026-10-09: NO kill-switch — this EA never    |
//| blocks copying on equity/feed state. All faults are alert-only   |
//| (Print); the next timer may copy again with no manual resume.    |
//+------------------------------------------------------------------+
#property strict
#property version "1.00"

input string FileName        = "DeepCopy_signals.csv";
//--- copy filter
input double MinMasterLots   = 1.19;     // only copy master trades >= this (1.2 rung+)
input string SymbolSuffix    = "";       // e.g. ".r" if your broker uses eurjpy.r
input string SymbolBlacklist = "";       // comma list, e.g. "usdjpy,gbpnzd" (optional)
//--- risk controls (the point of this design - do not disable all at once)
input bool   OnePerSymbol    = true;     // THE key drawdown control
input int    MaxConcurrent   = 8;
input double OwnTPpips       = 50;
input double OwnSLpips       = 150;
input int    MaxHoldHours    = 24;       // time-stop (0=off)
input bool   MirrorMasterClose = false;  // true = also close when master closes (overrides own exits partially)
input double EquityStopPct   = 5.0;      // close ALL copies if floating <= -x% equity
input double MaxSpreadPips   = 5.0;      // max spread filter in pips before order placement (0=off)
//--- sizing: 0=FIXED lots, 1=RISK % of equity per trade (uses OwnSLpips), 2=master ratio
input int    SizingMode      = 1;
input double FixedLots       = 0.10;
input double RiskPercent     = 1.0;      // 1.0% risk of account equity per trade
input double MasterRatio     = 0.1;      // used if SizingMode=2
input double HardMaxLots     = 1.0;
//--- plumbing
input int    Slippage        = 5;
input int    Magic           = 120012;
input int    HeartbeatAlertSec = 30;     // alert if master file older than this

//+------------------------------------------------------------------+
int OnInit() { EventSetTimer(1); return(INIT_SUCCEEDED); }
void OnDeinit(const int reason) { EventKillTimer(); }
void OnTick() { ManageCopies(); }

double PipPoint(string sym) { int d=(int)MarketInfo(sym,MODE_DIGITS); return (d==3||d==5)?10*MarketInfo(sym,MODE_POINT):MarketInfo(sym,MODE_POINT); }

bool Blacklisted(string sym)
{
   string s = SymbolBlacklist; StringToLower(s);
   return (StringLen(s)>0 && StringFind(s, sym, 0)>=0);
}

// map: master ticket -> local ticket via order comment "DC<ticket>"
int FindLocalTicket(long masterTicket)
{
   string tag = "DC"+IntegerToString(masterTicket);
   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderMagicNumber()!=Magic) continue;
      if(OrderComment()==tag) return OrderTicket();
   }
   return -1;
}

int OpenCopiesForSymbol(string sym)
{
   int n=0;
   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderMagicNumber()==Magic && OrderSymbol()==sym) n++;
   }
   return n;
}

int TotalCopies()
{
   int n=0;
   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderMagicNumber()==Magic) n++;
   }
   return n;
}

double CalcLots(string sym, int type, double masterLots)
{
   double lots = FixedLots;
   if(SizingMode==1)
   {
      double tickVal = MarketInfo(sym, MODE_TICKVALUE);
      double tickSz  = MarketInfo(sym, MODE_TICKSIZE);
      double pip     = PipPoint(sym);
      double onePip  = (tickSz > 0) ? (tickVal * pip / tickSz) : (tickVal * 10.0);
      double riskUSD = AccountEquity() * (RiskPercent / 100.0);
      if(OwnSLpips > 0 && onePip > 0)
         lots = riskUSD / (OwnSLpips * onePip);
   }
   else if(SizingMode==2) lots = masterLots * MasterRatio;
   
   double mn = MarketInfo(sym, MODE_MINLOT);
   double mx = MarketInfo(sym, MODE_MAXLOT);
   double st = MarketInfo(sym, MODE_LOTSTEP);
   
   if(mn <= 0) mn = 0.01;
   if(mx <= 0) mx = 100.0;
   if(st <= 0) st = 0.01;
   
   int lotDigits = 2;
   if(st >= 1.0) lotDigits = 0;
   else if(st >= 0.1) lotDigits = 1;
   else if(st >= 0.01) lotDigits = 2;
   else if(st >= 0.001) lotDigits = 3;
   
   lots = MathRound(lots / st) * st;
   double upperLimit = (HardMaxLots > 0) ? MathMin(mx, HardMaxLots) : mx;
   lots = MathMax(mn, MathMin(upperLimit, lots));
   
   return NormalizeDouble(lots, lotDigits);
}

void TryCopy(long mTicket, string msymRaw, int mtype, double mlots, double mopen)
{
   if(mlots < MinMasterLots) return;
   string sym = msymRaw + SymbolSuffix;
   StringToLower(sym);
   if(Blacklisted(msymRaw)) return;
   if(FindLocalTicket(mTicket) >= 0) return;              // already copied
   if(OnePerSymbol && OpenCopiesForSymbol(sym)>0) return; // key DD control
   if(TotalCopies() >= MaxConcurrent) return;
   if(MarketInfo(sym,MODE_TRADEALLOWED)==0) return;

   double pip = PipPoint(sym);
   double pt  = MarketInfo(sym, MODE_POINT);
   
   // Spread filter: avoid entering on wide spreads or excessive slippage
   if(MaxSpreadPips > 0 && pt > 0 && pip > 0)
   {
      double curSpreadPips = (MarketInfo(sym, MODE_SPREAD) * pt) / pip;
      if(curSpreadPips > MaxSpreadPips)
      {
         Print("Skip master#", mTicket, " (", sym, "): Spread ", DoubleToString(curSpreadPips, 1), "p > MaxSpreadPips ", DoubleToString(MaxSpreadPips, 1), "p");
         return;
      }
   }

   double lots = CalcLots(sym, mtype, mlots);
   double price = (mtype==OP_BUY)? MarketInfo(sym,MODE_ASK) : MarketInfo(sym,MODE_BID);
   if(price <= 0) return;

   // Place order directly at market with SL=0, TP=0 to prevent broker StopLevel rejections (Error 130).
   // Soft SL/TP and equity stops are polled and managed locally by ManageCopies().
   ResetLastError();
   int tk = OrderSend(sym, mtype, lots, price, Slippage, 0, 0,
                      "DC"+IntegerToString(mTicket), Magic, 0,
                      (mtype==OP_BUY)?clrDodgerBlue:clrTomato);
   if(tk<0) Print("copy failed master#",mTicket," ",sym," err=",GetLastError());
   else Print("copied master#",mTicket," ",sym," ",lots," lots, SoftTP ",OwnTPpips,"p SoftSL ",OwnSLpips,"p");
}

void CloseLocal(int ticket, string why)
{
   if(!OrderSelect(ticket,SELECT_BY_TICKET)) return;
   if(OrderCloseTime()>0) return;
   bool ok = (OrderType()==OP_BUY)
      ? OrderClose(ticket,OrderLots(),MarketInfo(OrderSymbol(),MODE_BID),Slippage,clrNONE)
      : OrderClose(ticket,OrderLots(),MarketInfo(OrderSymbol(),MODE_ASK),Slippage,clrNONE);
   if(ok) Print("closed #",ticket," (",why,")");
}

void ManageCopies()
{
   //--- equity stop: close-all, alert-only. NEVER arms a lockout — new
   //--- copies are NOT blocked (no kill-switch, directive 2026-10-09).
   double fl=0;
   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderMagicNumber()==Magic) fl += OrderProfit()+OrderSwap()+OrderCommission();
   }
   if(fl <= -AccountEquity()*EquityStopPct/100.0)
   {
      for(int i=OrdersTotal()-1;i>=0;i--)
      {
         if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
         if(OrderMagicNumber()==Magic) CloseLocal(OrderTicket(),"EQUITY STOP");
      }
      return;
   }

   //--- Soft TP / SL polling exit management (market execution without broker stops)
   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderMagicNumber()!=Magic) continue;
      
      string s = OrderSymbol();
      double pip = PipPoint(s);
      double openP = OrderOpenPrice();
      int oType = OrderType();
      
      if(oType == OP_BUY)
      {
         double curBid = MarketInfo(s, MODE_BID);
         if(curBid > 0 && pip > 0)
         {
            if(OwnTPpips > 0 && curBid >= openP + OwnTPpips * pip)
            {
               CloseLocal(OrderTicket(), "Soft TP (+" + DoubleToString(OwnTPpips, 1) + "p)");
               continue;
            }
            if(OwnSLpips > 0 && curBid <= openP - OwnSLpips * pip)
            {
               CloseLocal(OrderTicket(), "Soft SL (-" + DoubleToString(OwnSLpips, 1) + "p)");
               continue;
            }
         }
      }
      else if(oType == OP_SELL)
      {
         double curAsk = MarketInfo(s, MODE_ASK);
         if(curAsk > 0 && pip > 0)
         {
            if(OwnTPpips > 0 && curAsk <= openP - OwnTPpips * pip)
            {
               CloseLocal(OrderTicket(), "Soft TP (+" + DoubleToString(OwnTPpips, 1) + "p)");
               continue;
            }
            if(OwnSLpips > 0 && curAsk >= openP + OwnSLpips * pip)
            {
               CloseLocal(OrderTicket(), "Soft SL (-" + DoubleToString(OwnSLpips, 1) + "p)");
               continue;
            }
         }
      }
   }

   //--- time stop
   if(MaxHoldHours>0)
      for(int i=OrdersTotal()-1;i>=0;i--)
      {
         if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
         if(OrderMagicNumber()==Magic && TimeCurrent()-OrderOpenTime() > MaxHoldHours*3600)
            CloseLocal(OrderTicket(),"time stop "+IntegerToString(MaxHoldHours)+"h");
      }
}

void OnTimer()
{
   int h = FileOpen(FileName, FILE_READ|FILE_CSV|FILE_COMMON|FILE_ANSI, ',');
   if(h==INVALID_HANDLE) return;

   //--- parse master state
   long masterTickets[]; string lines[];
   datetime hb = 0; int n=0;
   while(!FileIsEnding(h))
   {
      string c0 = FileReadString(h);
      if(c0=="#heartbeat") { hb = (datetime)FileReadString(h); continue; }
      long   tk   = StringToInteger(c0);
      string sym  = FileReadString(h);
      int    typ  = (int)StringToInteger(FileReadString(h));
      double lots = StringToDouble(FileReadString(h));
      string ot   = FileReadString(h);   // open time
      double opx  = StringToDouble(FileReadString(h));
      ArrayResize(masterTickets,n+1); masterTickets[n]=tk; n++;
      TryCopy(tk, sym, typ, lots, opx);
   }
   FileClose(h);

   if(hb>0 && TimeCurrent()-hb > HeartbeatAlertSec)
      Print("WARNING: master heartbeat stale ", TimeCurrent()-hb, "s - is the sender EA running? (alert-only, copying NOT blocked)");

   //--- optional mirror-close: if a master ticket vanished, close the copy
   if(MirrorMasterClose)
      for(int i=OrdersTotal()-1;i>=0;i--)
      {
         if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
         if(OrderMagicNumber()!=Magic) continue;
         string tag = OrderComment();
         if(StringFind(tag,"DC",0)!=0) continue;
         long mt = StringToInteger(StringSubstr(tag,2));
         bool still=false;
         for(int j=0;j<ArraySize(masterTickets);j++) if(masterTickets[j]==mt){still=true;break;}
         if(!still) CloseLocal(OrderTicket(),"master closed");
      }

   ManageCopies();
}
//+------------------------------------------------------------------+
