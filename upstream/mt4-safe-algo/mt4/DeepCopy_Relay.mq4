//+------------------------------------------------------------------+
//| DeepCopy_Relay.mq4 — thin relay client (v2.02)                    |
//|                                                                   |
//| The EA does NO policy: no lot filters, no sizing, no exits, no    |
//| journal. Every SyncIntervalSec it POSTs follower state to         |
//| POST /api/relay/sync and executes the returned OPEN/CLOSE         |
//| commands, then POSTs results to /api/relay/result. All copy       |
//| decisions (filters, sizing, soft TP/SL, mirror-close, journal)   |
//| live server-side in src/lib/copyEngine.ts, persisted in Mongo     |
//| (relay_copies) — restarts and History-tab filters can no longer   |
//| cause re-copies. Last-mile guards only: trade-allowed, spread     |
//| cap from the command, broker min/max/step clamp.                  |
//| Attach to any ONE chart on the FOLLOWER account (never master).   |
//+------------------------------------------------------------------+
#property strict
#property version   "2.02"

input string ServerBase         = "https://mt4.nexvision.cc";
input string APIKey             = "";   // prod key — SET AT ATTACH (never commit a literal)
input int    SyncIntervalSec    = 5;
input int    RequestTimeoutMs   = 5000;

const int    Magic              = 120013;   // unchanged: server adopts v1.09 DC<master> copies at cutover
const int    HeartbeatAlertSec  = 30;

string TAG = "Relay";
datetime lastOKFetch = 0;

//--- EA log shipping (POST /api/ea-logs, flushed at end of OnTimer) --
string g_logBuf[];
int    g_nLog = 0;
const int MaxLogLines = 60;

void LogMsg(string m){
   Print(TAG," ",m);
   if(g_nLog >= MaxLogLines) return;
   ArrayResize(g_logBuf, g_nLog+1);
   g_logBuf[g_nLog++] = TimeToString(TimeLocal(),TIME_DATE|TIME_SECONDS)+" "+m;
}

void FlushLogs(){
   if(g_nLog == 0) return;
   string body = "{\"accountId\":"+IntegerToString(AccountNumber())+",\"ea\":\"DeepCopy_Relay\",\"version\":\"2.02\",\"logs\":[";
   for(int i=0;i<g_nLog;i++){
      string s = g_logBuf[i];
      StringReplace(s, "\\", "\\\\");
      StringReplace(s, "\"", "\\\"");
      body += (i>0 ? "," : "")+"\""+s+"\"";
   }
   body += "]}";
   g_nLog = 0;
   ArrayResize(g_logBuf, 0);
   if(StringLen(body) > 60000) return;
   char post[];
   StringToCharArray(body, post);
   ArrayResize(post, ArraySize(post)-1);
   char out[];
   string hdr;
   string headers = "X-API-Key: "+APIKey+"\r\nContent-Type: application/json\r\n";
   ResetLastError();
   WebRequest("POST", ServerBase+"/api/ea-logs", headers, RequestTimeoutMs, post, out, hdr);
}

//--- previous-scan snapshot: tickets closed since last sync -----------
long g_prevTickets[];
int  g_nPrev = 0;

void SnapshotPrev(){
   g_nPrev = 0;
   ArrayResize(g_prevTickets, 0);
   for(int i=OrdersTotal()-1;i>=0;i--){
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderMagicNumber()!=Magic) continue;
      ArrayResize(g_prevTickets, g_nPrev+1);
      g_prevTickets[g_nPrev++] = OrderTicket();
   }
}

bool WasPrev(long tk){
   for(int k=0;k<g_nPrev;k++) if(g_prevTickets[k]==tk) return true;
   return false;
}

int  g_lastBodyLen = 0;
int  g_lastNPos = 0;

//--- helpers -------------------------------------------------------
double PipPoint(string s){
   int d=(int)MarketInfo(s,MODE_DIGITS);
   if(d==3||d==5) return 10.0*MarketInfo(s,MODE_POINT);
   if(d==2 && StringFind(s,"XAU")>=0) return 10.0*MarketInfo(s,MODE_POINT);
   return MarketInfo(s,MODE_POINT);
}

int FindLocalByMaster(long mTicket){
   string tag="DC"+IntegerToString(mTicket);
   int tagLen=StringLen(tag);
   for(int i=OrdersTotal()-1;i>=0;i--){
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderMagicNumber()!=Magic) continue;
      string c=OrderComment();
      // Exact-ticket match: a plain prefix test misfires when one master
      // ticket is a string-prefix of another (e.g. seeking DC250093073
      // matches an open DC2500930730), silently SKIPPING a legitimate
      // close/reopen of the same ccy as "already copied".
      if(StringFind(c,tag,0)!=0) continue;
      if(StringLen(c)>tagLen){
         ushort next=StringGetCharacter(c,tagLen);
         if(next>='0' && next<='9') continue; // longer ticket, not ours
      }
      return OrderTicket();
   }
   return -1;
}

string JStr(string obj,string key){
   string needle="\""+key+"\""; int p=StringFind(obj,needle); if(p<0)return "";
   p+=StringLen(needle);
   while(p<StringLen(obj)){
      ushort c=StringGetCharacter(obj,p);
      if(c==' '||c=='\t'||c=='\r'||c=='\n'||c==':') p++; else break;
   }
   if(p>=StringLen(obj)||StringGetCharacter(obj,p)!='"') return "";
   p++;
   int e=StringFind(obj,"\"",p); if(e<0)return "";
   return StringSubstr(obj,p,e-p);
}

string JNum(string obj,string key){
   string needle="\""+key+"\""; int p=StringFind(obj,needle); if(p<0)return "";
   p+=StringLen(needle);
   while(p<StringLen(obj)){
      ushort c=StringGetCharacter(obj,p);
      if(c==' '||c=='\t'||c=='\r'||c=='\n'||c==':') p++; else break;
   }
   int s=p;
   while(p<StringLen(obj)){
      ushort c=StringGetCharacter(obj,p);
      if((c>='0'&&c<='9')||c=='.'||c=='-'||c=='+'||c=='e'||c=='E') p++; else break;
   }
   if(p<=s) return "";
   return StringSubstr(obj,s,p-s);
}

string Esc(string s){
   StringReplace(s, "\\", "\\\\");
   StringReplace(s, "\"", "\\\"");
   return s;
}

// clamp to broker min/max/step (last-mile guard; sizing is server-side)
double ClampLots(string sym,double lots){
   double mn = MarketInfo(sym, MODE_MINLOT);
   double mx = MarketInfo(sym, MODE_MAXLOT);
   double st = MarketInfo(sym, MODE_LOTSTEP);
   if(mn <= 0) mn = 0.01;
   if(mx <= 0) mx = 100.0;
   if(st <= 0) st = 0.01;
   lots = MathRound(lots / st) * st;
   double upper = MathMin(mx, 1.0);   // hard safety cap (server HardMaxLots is authoritative)
   lots = MathMax(mn, MathMin(upper, lots));
   int digits = 2;
   if(st >= 1.0) digits = 0;
   else if(st >= 0.1) digits = 1;
   else if(st >= 0.01) digits = 2;
   else if(st >= 0.001) digits = 3;
   return NormalizeDouble(lots, digits);
}

//--- HTTP ----------------------------------------------------------
string PostJSON(string path,string body){
   char post[];
   StringToCharArray(body, post);
   ArrayResize(post, ArraySize(post)-1);
   char out[];
   string hdr;
   string headers = "X-API-Key: "+APIKey+"\r\nContent-Type: application/json\r\n";
   ResetLastError();
   int rc = WebRequest("POST", ServerBase+path, headers, RequestTimeoutMs, post, out, hdr);
   if(rc == -1){
      int err = GetLastError();
      LogMsg("WebRequest FAILED "+path+" err="+IntegerToString(err)
             +" bodyLen="+IntegerToString(g_lastBodyLen)
             +" nPos="+IntegerToString(g_lastNPos));
      return "";
   }
   if(rc != 200){
      LogMsg("HTTP error "+path+" status="+IntegerToString(rc));
      return "";
   }
   return CharArrayToString(out, 0, ArraySize(out), CP_UTF8);
}

bool EnvelopeOK(string body){
   if(StringFind(body,"\"success\":true")<0){ LogMsg("Invalid envelope: success!=true"); return false; }
   return true;
}

//--- command execution ---------------------------------------------
void ExecOpen(string id,long mTicket,string sym,string typ,double lots,double maxSpread,int slip,string &res[]){
   int n = ArraySize(res);
   // idempotent: already copied (e.g. resent after lost result POST)
   int have = FindLocalByMaster(mTicket);
   if(have >= 0){
      ArrayResize(res, n+1);
      res[n] = "{\"id\":\""+id+"\",\"ok\":true,\"localTicket\":"+IntegerToString(have)+"}";
      LogMsg("OPEN "+id+" master#"+IntegerToString(mTicket)+" already copied as #"+IntegerToString(have));
      return;
   }
   int type=(typ=="buy"||typ=="BUY")?OP_BUY:(typ=="sell"||typ=="SELL")?OP_SELL:-1;
   if(type<0){
      ArrayResize(res, n+1);
      res[n] = "{\"id\":\""+id+"\",\"ok\":false,\"error\":\"unknown type "+Esc(typ)+"\"}";
      return;
   }
   if(MarketInfo(sym,MODE_TRADEALLOWED)==0){
      ArrayResize(res, n+1);
      res[n] = "{\"id\":\""+id+"\",\"ok\":false,\"error\":\"trade not allowed "+Esc(sym)+"\"}";
      return;
   }
   double pip=PipPoint(sym);
   double pt = MarketInfo(sym, MODE_POINT);
   if(maxSpread > 0 && pt > 0 && pip > 0){
      double curSpread = (MarketInfo(sym, MODE_SPREAD) * pt) / pip;
      if(curSpread > maxSpread){
         ArrayResize(res, n+1);
         res[n] = "{\"id\":\""+id+"\",\"ok\":false,\"error\":\"spread "+DoubleToString(curSpread,1)+"p > max "+DoubleToString(maxSpread,1)+"p\"}";
         LogMsg("OPEN "+id+" skipped: spread too wide "+sym);
         return;
      }
   }
   double lotN = ClampLots(sym, lots);
   double price=(type==OP_BUY)?MarketInfo(sym,MODE_ASK):MarketInfo(sym,MODE_BID);
   if(price<=0){
      ArrayResize(res, n+1);
      res[n] = "{\"id\":\""+id+"\",\"ok\":false,\"error\":\"no price "+Esc(sym)+"\"}";
      return;
   }
   ResetLastError();
   int tk=OrderSend(sym,type,lotN,price,slip,0,0,"DC"+IntegerToString(mTicket),Magic,0,
                   (type==OP_BUY)?clrDodgerBlue:clrTomato);
   ArrayResize(res, n+1);
   if(tk<0){
      int err=GetLastError();
      res[n] = "{\"id\":\""+id+"\",\"ok\":false,\"error\":\"OrderSend err="+IntegerToString(err)+"\"}";
      LogMsg("OrderSend FAILED "+id+" "+sym+" err="+IntegerToString(err));
   } else {
      res[n] = "{\"id\":\""+id+"\",\"ok\":true,\"localTicket\":"+IntegerToString(tk)+",\"fillPrice\":"+DoubleToString(price,Digits)+"}";
      LogMsg("SUCCESS "+id+" copied master#"+IntegerToString(mTicket)+" -> #"+IntegerToString(tk));
   }
}

void ExecClose(string id,long localTk,string &res[]){
   int n = ArraySize(res);
   if(!OrderSelect(localTk,SELECT_BY_TICKET)){
      ArrayResize(res, n+1);
      res[n] = "{\"id\":\""+id+"\",\"ok\":true,\"localTicket\":"+IntegerToString(localTk)+"}";
      return; // gone already: desired end state
   }
   if(OrderCloseTime()>0){
      ArrayResize(res, n+1);
      res[n] = "{\"id\":\""+id+"\",\"ok\":true,\"localTicket\":"+IntegerToString(localTk)+"}";
      return;
   }
   if(OrderMagicNumber()!=Magic){
      ArrayResize(res, n+1);
      res[n] = "{\"id\":\""+id+"\",\"ok\":false,\"error\":\"not our magic\"}";
      return;
   }
   bool ok=(OrderType()==OP_BUY)
      ? OrderClose(localTk,OrderLots(),MarketInfo(OrderSymbol(),MODE_BID),5,clrNONE)
      : OrderClose(localTk,OrderLots(),MarketInfo(OrderSymbol(),MODE_ASK),5,clrNONE);
   ArrayResize(res, n+1);
   if(ok){
      res[n] = "{\"id\":\""+id+"\",\"ok\":true,\"localTicket\":"+IntegerToString(localTk)+"}";
      LogMsg("closed #"+IntegerToString(localTk)+" ("+id+")");
   } else {
      int err=GetLastError();
      res[n] = "{\"id\":\""+id+"\",\"ok\":false,\"error\":\"OrderClose err="+IntegerToString(err)+"\"}";
      LogMsg("OrderClose FAILED #"+IntegerToString(localTk)+" err="+IntegerToString(err));
   }
}

// walk commands[] and execute inline, collecting result fragments
void ExecCommands(string body,string &res[]){
   int arr=StringFind(body,"\"commands\"");
   if(arr<0){ LogMsg("JSON parse error: commands array missing"); return; }
   arr=StringFind(body,"[",arr);
   if(arr<0){ LogMsg("JSON parse error: '[' missing"); return; }
   int i=arr+1;
   int count=0;
   while(i<StringLen(body)){
      while(i<StringLen(body)&&StringGetCharacter(body,i)!='{'&&StringGetCharacter(body,i)!=']') i++;
      if(i>=StringLen(body)||StringGetCharacter(body,i)==']') break;
      int s=i,depth=0;
      for(;i<StringLen(body);i++){
         ushort c=StringGetCharacter(body,i);
         if(c=='{') depth++;
         else if(c=='}'){ depth--; if(depth==0) break; }
      }
      string obj=StringSubstr(body,s,i-s+1);
      string id    =JStr(obj,"id");
      string act   =JStr(obj,"action");
      if(act=="") act=JStr(obj,"cmd");
      if(id!="" && act!=""){
         StringToUpper(act);
         if(act=="OPEN"){
            long mt=(long)StringToInteger(JNum(obj,"masterTicket"));
            ExecOpen(id,mt,JStr(obj,"symbol"),JStr(obj,"type"),
                     StringToDouble(JNum(obj,"lots")),
                     StringToDouble(JNum(obj,"maxSpreadPips")),
                     (int)StringToInteger(JNum(obj,"slippage")),res);
         } else if(act=="CLOSE"){
            ExecClose(id,(long)StringToInteger(JNum(obj,"localTicket")),res);
         }
         count++;
      }
      i++;
   }
   if(count>0) LogMsg("executed "+IntegerToString(count)+" command(s)");
}

//--- lifecycle -----------------------------------------------------
int OnInit(){
   SnapshotPrev();
   if(APIKey == "")
      LogMsg("WARNING APIKey is EMPTY — set it in Inputs now; sync will 401 until then");
   // connectivity probe: distinguishes box-level failure from authed-POST failure
   {
      char post[]; char out[]; string hdr;
      string headers = "X-API-Key: "+APIKey+"\r\nContent-Type: application/json\r\n";
      ResetLastError();
      int rc = WebRequest("GET", ServerBase+"/api/relay/ping", headers, RequestTimeoutMs, post, out, hdr);
      if(rc == -1)
         LogMsg("ping FAILED err="+IntegerToString(GetLastError())+" (box cannot reach server; check network/firewall/DNS)");
      else
         LogMsg("ping rc="+IntegerToString(rc)+" "+CharArrayToString(out, 0, MathMin(ArraySize(out), 200), CP_UTF8));
   }
   EventSetTimer(SyncIntervalSec);
   LogMsg("init v2.02 relay base="+ServerBase+" magic="+IntegerToString(Magic)+" (policy is server-side)");
   return INIT_SUCCEEDED;
}

void OnDeinit(const int r){
   EventKillTimer();
}

void OnTick(){}

void OnTimer(){
   // 1. build sync payload from live state
   string pos = "";
   int nPos = 0;
   string specSyms[];
   int nSpec = 0;
   for(int i=OrdersTotal()-1;i>=0;i--){
      if(!OrderSelect(i,SELECT_BY_POS,MODE_TRADES)) continue;
      if(OrderMagicNumber()!=Magic) continue;
      long tk = OrderTicket();
      string sym = OrderSymbol();
      string typ = (OrderType()==OP_BUY) ? "buy" : (OrderType()==OP_SELL ? "sell" : "other");
      double closePx = (OrderType()==OP_BUY) ? MarketInfo(sym,MODE_BID) : MarketInfo(sym,MODE_ASK);
      if(nPos>0) pos += ",";
      pos += "{\"ticket\":"+IntegerToString(tk)
          + ",\"symbol\":\""+sym+"\",\"type\":\""+typ+"\""
          + ",\"lots\":"+DoubleToString(OrderLots(),2)
          + ",\"openPrice\":"+DoubleToString(OrderOpenPrice(),Digits)
          + ",\"openTime\":"+(string)(long)OrderOpenTime()
          + ",\"price\":"+DoubleToString(closePx,Digits)
          + ",\"profit\":"+DoubleToString(OrderProfit(),2)
          + ",\"swap\":"+DoubleToString(OrderSwap(),2)
          + ",\"commission\":"+DoubleToString(OrderCommission(),2)
          + ",\"comment\":\""+Esc(OrderComment())+"\"}";
      nPos++;
      bool seen=false;
      for(int k=0;k<nSpec;k++) if(specSyms[k]==sym){ seen=true; break; }
      if(!seen){
         ArrayResize(specSyms,nSpec+1);
         specSyms[nSpec++]=sym;
      }
   }
   string specs = "";
   for(int k=0;k<nSpec;k++){
      if(k>0) specs += ",";
      specs += "{\"symbol\":\""+specSyms[k]+"\""
          + ",\"tickValue\":"+DoubleToString(MarketInfo(specSyms[k],MODE_TICKVALUE),8)
          + ",\"tickSize\":"+DoubleToString(MarketInfo(specSyms[k],MODE_TICKSIZE),8)+"}";
   }
   string closed = "";
   int nClosed = 0;
   for(int k=0;k<g_nPrev;k++){
      if(OrderSelect(g_prevTickets[k],SELECT_BY_TICKET) && OrderCloseTime()==0) continue;
      // ticket vanished from opens (or now closed): report it
      bool stillOpen=false;
      for(int i=OrdersTotal()-1;i>=0;i--){
         if(OrderSelect(i,SELECT_BY_POS,MODE_TRADES)&&OrderTicket()==g_prevTickets[k]){ stillOpen=true; break; }
      }
      if(!stillOpen){
         if(nClosed>0) closed += ",";
         closed += IntegerToString(g_prevTickets[k]);
         nClosed++;
         if(nClosed>=200) break;
      }
   }
   string body = "{\"accountId\":"+IntegerToString(AccountNumber())
       + ",\"balance\":"+DoubleToString(AccountBalance(),2)
       + ",\"equity\":"+DoubleToString(AccountEquity(),2)
       + ",\"positions\":["+pos+"]"
       + ",\"closedTickets\":["+closed+"]"
       + ",\"specs\":["+specs+"]}";

   // 2. sync
   g_lastBodyLen = StringLen(body);
   g_lastNPos = nPos;
   string resp = PostJSON("/api/relay/sync", body);
   if(resp==""){ FlushLogs(); return; }
   if(!EnvelopeOK(resp)){ FlushLogs(); return; }
   lastOKFetch = TimeLocal();
   SnapshotPrev(); // sync accepted: re-baseline closed-ticket tracking

   // 3. execute commands
   string res[];
   ArrayResize(res, 0);
   ExecCommands(resp, res);

   // 4. report results
   if(ArraySize(res)>0){
      string rb = "{\"accountId\":"+IntegerToString(AccountNumber())+",\"results\":[";
      for(int i=0;i<ArraySize(res);i++) rb += (i>0?",":"")+res[i];
      rb += "]}";
      PostJSON("/api/relay/result", rb);
   }

   if(lastOKFetch>0){
      long age=TimeLocal()-lastOKFetch;
      if(age>HeartbeatAlertSec) LogMsg("WARNING no successful fetch in "+IntegerToString(age)+"s");
   }
   FlushLogs();
}
