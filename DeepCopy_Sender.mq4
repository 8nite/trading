//+------------------------------------------------------------------+
//| DeepCopy_Sender.mq4                                              |
//| Runs on the MASTER account (the one from DetailedStatement.htm). |
//| Attach to ANY one chart. Writes open-trade state every second to |
//| Common\Files\DeepCopy_signals.csv for DeepCopy_Receiver.         |
//+------------------------------------------------------------------+
#property strict
#property version "1.00"

input string FileName = "DeepCopy_signals.csv";

int OnInit() { EventSetTimer(1); return(INIT_SUCCEEDED); }
void OnDeinit(const int reason) { EventKillTimer(); }
void OnTick() {}   // timer-driven

void OnTimer()
{
   int h = FileOpen(FileName, FILE_WRITE|FILE_CSV|FILE_COMMON|FILE_ANSI, ',');
   if(h==INVALID_HANDLE) return;
   FileWrite(h, "#heartbeat", TimeCurrent());
   for(int i=0;i<OrdersTotal();i++)
   {
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderType()>OP_SELL) continue;   // skip pending
      FileWrite(h,
         OrderTicket(),
         OrderSymbol(),
         OrderType(),          // 0=buy 1=sell
         DoubleToString(OrderLots(),2),
         OrderOpenTime(),
         DoubleToString(OrderOpenPrice(),Digits));
   }
   FileClose(h);
}
//+------------------------------------------------------------------+
