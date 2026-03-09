//+------------------------------------------------------------------+
//|                                         XAUUSD_Bridge_EA.mq4     |
//|                           XAUUSD Pro Signal Bot — MT4 Bridge     |
//|         Connects your MetaTrader 4 to the Telegram Trading Bot   |
//+------------------------------------------------------------------+
#property copyright "XAUUSD Bot"
#property version   "1.00"
#property strict
#property description "Bridge EA — connects MT4 to XAUUSD Telegram Bot"
#property description "Attach to any XAUUSD chart, enter Server URL and Key"

//--- Input parameters
extern string InpServerURL   = "";           // Server URL (from bot)
extern string InpAPIKey      = "";           // Connection Key (from bot)
extern int    InpSyncSec     = 2;            // Sync interval (seconds)
extern string InpSymbol      = "XAUUSD";     // Trading symbol
extern int    InpSlippage    = 30;           // Max slippage (points)
extern int    InpMagic       = 123456;       // Magic number

//--- Globals
string g_pending_results = "";
int    g_sync_errors = 0;
int    g_sync_ok = 0;

//+------------------------------------------------------------------+
int OnInit()
{
   if(InpServerURL == "" || InpAPIKey == "")
   {
      Print("ERROR: Set Server URL and Connection Key in EA inputs!");
      Comment("Set Server URL and Key!");
      return(INIT_PARAMETERS_INCORRECT);
   }

   EventSetTimer(InpSyncSec);
   Comment("XAUUSD Bridge EA started\nConnecting to: ", InpServerURL);
   Print("XAUUSD Bridge EA v1.0 started (MT4)");
   Print("   Server: ", InpServerURL);
   Print("   Symbol: ", InpSymbol);
   return(INIT_SUCCEEDED);
}

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
   EventKillTimer();
   Comment("");
   Print("Bridge EA stopped. Reason: ", reason);
}

//+------------------------------------------------------------------+
void OnTimer()
{
   DoSync();
}

//+------------------------------------------------------------------+
void DoSync()
{
   string payload = BuildPayload();

   char   post_data[];
   char   result_data[];
   string result_headers;
   string url = InpServerURL + "/api/sync?key=" + InpAPIKey;
   string headers = "Content-Type: application/json\r\nX-API-Key: " + InpAPIKey + "\r\n";

   StringToCharArray(payload, post_data, 0, WHOLE_ARRAY, CP_UTF8);
   ArrayResize(post_data, ArraySize(post_data) - 1);

   int res = WebRequest("POST", url, headers, 5000, post_data, result_data, result_headers);

   if(res == -1)
   {
      int err = GetLastError();
      g_sync_errors++;
      if(err == 4014)
      {
         Print("Add URL to allowed list: Tools > Options > Expert Advisors");
         Print("   URL: ", InpServerURL);
         Comment("Add URL to allowed WebRequests!\n", InpServerURL);
      }
      else
         Print("WebRequest error: ", err);
      return;
   }

   if(res != 200)
   {
      g_sync_errors++;
      return;
   }

   g_sync_ok++;
   g_sync_errors = 0;

   string response = CharArrayToString(result_data, 0, WHOLE_ARRAY, CP_UTF8);
   ParseAndExecute(response);

   string status = "XAUUSD Bridge EA — CONNECTED";
   status += "\nSyncs: " + IntegerToString(g_sync_ok);
   status += " | Balance: $" + DoubleToString(AccountBalance(), 2);
   status += " | Equity: $" + DoubleToString(AccountEquity(), 2);
   Comment(status);
}

//+------------------------------------------------------------------+
string BuildPayload()
{
   string json = "{";

   // Account
   json += "\"account\":{";
   json += "\"balance\":" + DoubleToString(AccountBalance(), 2) + ",";
   json += "\"equity\":" + DoubleToString(AccountEquity(), 2) + ",";
   json += "\"profit\":" + DoubleToString(AccountProfit(), 2) + ",";
   json += "\"margin\":" + DoubleToString(AccountMargin(), 2) + ",";
   json += "\"free_margin\":" + DoubleToString(AccountFreeMargin(), 2) + ",";
   json += "\"leverage\":" + IntegerToString(AccountLeverage()) + ",";
   json += "\"currency\":\"" + AccountCurrency() + "\"";
   json += "},";

   // Metadata
   json += "\"account_name\":\"" + EscapeJson(AccountName()) + "\",";
   json += "\"server\":\"" + EscapeJson(AccountServer()) + "\",";
   json += "\"login\":" + IntegerToString(AccountNumber()) + ",";
   json += "\"platform\":\"mt4\",";

   // Positions (open orders)
   json += "\"positions\":[";
   int total = OrdersTotal();
   bool first = true;
   for(int i = 0; i < total; i++)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      int otype = OrderType();
      if(otype != OP_BUY && otype != OP_SELL) continue;

      if(!first) json += ",";
      first = false;

      string ptype = (otype == OP_BUY) ? "buy" : "sell";
      double curPrice = (otype == OP_BUY) ? MarketInfo(OrderSymbol(), MODE_BID)
                                          : MarketInfo(OrderSymbol(), MODE_ASK);

      json += "{";
      json += "\"ticket\":" + IntegerToString(OrderTicket()) + ",";
      json += "\"symbol\":\"" + OrderSymbol() + "\",";
      json += "\"type\":\"" + ptype + "\",";
      json += "\"volume\":" + DoubleToString(OrderLots(), 2) + ",";
      json += "\"open_price\":" + DoubleToString(OrderOpenPrice(), 5) + ",";
      json += "\"current_price\":" + DoubleToString(curPrice, 5) + ",";
      json += "\"sl\":" + DoubleToString(OrderStopLoss(), 5) + ",";
      json += "\"tp\":" + DoubleToString(OrderTakeProfit(), 5) + ",";
      json += "\"profit\":" + DoubleToString(OrderProfit(), 2) + ",";
      json += "\"swap\":" + DoubleToString(OrderSwap(), 2) + ",";
      json += "\"commission\":" + DoubleToString(OrderCommission(), 2) + ",";
      json += "\"magic\":" + IntegerToString(OrderMagicNumber()) + ",";
      json += "\"comment\":\"" + EscapeJson(OrderComment()) + "\"";
      json += "}";
   }
   json += "],";

   // Tick data
   double bid = MarketInfo(InpSymbol, MODE_BID);
   double ask = MarketInfo(InpSymbol, MODE_ASK);
   double point = MarketInfo(InpSymbol, MODE_POINT);
   double spread_pips = (point > 0) ? (ask - bid) / point / 10.0 : 0;
   json += "\"tick\":{";
   json += "\"bid\":" + DoubleToString(bid, 5) + ",";
   json += "\"ask\":" + DoubleToString(ask, 5) + ",";
   json += "\"spread\":" + DoubleToString(spread_pips, 1);
   json += "},";

   // Results
   json += "\"results\":[" + g_pending_results + "]";
   g_pending_results = "";

   json += "}";
   return json;
}

//+------------------------------------------------------------------+
void ParseAndExecute(string response)
{
   int cmdStart = StringFind(response, "\"commands\":[");
   if(cmdStart == -1) return;

   cmdStart += 12;
   int cmdEnd = StringFind(response, "]", cmdStart);
   if(cmdEnd == -1 || cmdEnd <= cmdStart) return;

   string cmdsStr = StringSubstr(response, cmdStart, cmdEnd - cmdStart);
   if(StringLen(cmdsStr) < 3) return;

   int pos = 0;
   while(pos < StringLen(cmdsStr))
   {
      int objStart = StringFind(cmdsStr, "{", pos);
      if(objStart == -1) break;

      int objEnd = StringFind(cmdsStr, "}", objStart);
      if(objEnd == -1) break;

      string cmdJson = StringSubstr(cmdsStr, objStart, objEnd - objStart + 1);
      ExecuteCommand(cmdJson);

      pos = objEnd + 1;
   }
}

//+------------------------------------------------------------------+
void ExecuteCommand(string cmdJson)
{
   string cmdId    = GetJsonStr(cmdJson, "id");
   string action   = GetJsonStr(cmdJson, "action");
   string symbol   = GetJsonStr(cmdJson, "symbol");
   double volume   = GetJsonDbl(cmdJson, "volume");
   double sl_pips  = GetJsonDbl(cmdJson, "sl_pips");
   double tp_pips  = GetJsonDbl(cmdJson, "tp_pips");
   double sl_price = GetJsonDbl(cmdJson, "sl_price");
   double tp_price = GetJsonDbl(cmdJson, "tp_price");
   int    ticket   = (int)GetJsonDbl(cmdJson, "position_id");
   string comment  = GetJsonStr(cmdJson, "comment");

   if(symbol == "") symbol = InpSymbol;
   if(comment == "") comment = "XAUUSD Bot";
   if(volume <= 0) volume = 0.01;

   Print("Command: ", action, " ", symbol, " ", volume, " lot");

   // ── BUY / SELL ──
   if(action == "BUY" || action == "SELL")
   {
      int cmd = (action == "BUY") ? OP_BUY : OP_SELL;
      double price = (action == "BUY") ? MarketInfo(symbol, MODE_ASK)
                                       : MarketInfo(symbol, MODE_BID);
      double point = MarketInfo(symbol, MODE_POINT);

      double sl = 0, tp = 0;

      if(sl_price > 0)
         sl = sl_price;
      else if(sl_pips > 0)
         sl = (action == "BUY") ? price - sl_pips * point * 10
                                : price + sl_pips * point * 10;

      if(tp_price > 0)
         tp = tp_price;
      else if(tp_pips > 0)
         tp = (action == "BUY") ? price + tp_pips * point * 10
                                : price - tp_pips * point * 10;

      int result = OrderSend(symbol, cmd, volume, price, InpSlippage, sl, tp,
                             comment, InpMagic, 0, (cmd == OP_BUY) ? clrGreen : clrRed);

      if(result > 0)
      {
         Print("OK: ", action, " #", result, " @ ", price);
         AppendResult(cmdId, true, result, price, "");
      }
      else
      {
         int err = GetLastError();
         Print("FAIL: ", action, " error ", err);
         AppendResult(cmdId, false, 0, 0, "Error " + IntegerToString(err));
      }
   }
   // ── CLOSE ──
   else if(action == "CLOSE")
   {
      if(!OrderSelect(ticket, SELECT_BY_TICKET))
      {
         AppendResult(cmdId, false, 0, 0, "Ticket not found");
         return;
      }

      int otype = OrderType();
      double lots = OrderLots();
      double price = (otype == OP_BUY) ? MarketInfo(OrderSymbol(), MODE_BID)
                                       : MarketInfo(OrderSymbol(), MODE_ASK);

      bool ok = OrderClose(ticket, lots, price, InpSlippage, clrYellow);

      if(ok)
      {
         Print("Closed #", ticket, " @ ", price);
         AppendResult(cmdId, true, ticket, price, "");
      }
      else
      {
         int err = GetLastError();
         Print("Close #", ticket, " failed: ", err);
         AppendResult(cmdId, false, 0, 0, "Error " + IntegerToString(err));
      }
   }
   // ── CLOSE_ALL ──
   else if(action == "CLOSE_ALL")
   {
      int closed = 0;
      for(int i = OrdersTotal() - 1; i >= 0; i--)
      {
         if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
         if(OrderSymbol() != symbol) continue;
         int otype = OrderType();
         if(otype != OP_BUY && otype != OP_SELL) continue;

         double price = (otype == OP_BUY) ? MarketInfo(symbol, MODE_BID)
                                          : MarketInfo(symbol, MODE_ASK);
         if(OrderClose(OrderTicket(), OrderLots(), price, InpSlippage, clrYellow))
            closed++;
      }
      Print("Closed ", closed, " positions");
      AppendResult(cmdId, true, closed, 0, IntegerToString(closed) + " closed");
   }
   // ── MODIFY ──
   else if(action == "MODIFY")
   {
      if(!OrderSelect(ticket, SELECT_BY_TICKET))
      {
         AppendResult(cmdId, false, 0, 0, "Ticket not found");
         return;
      }

      double sl = (sl_price > 0) ? sl_price : OrderStopLoss();
      double tp = (tp_price > 0) ? tp_price : OrderTakeProfit();

      bool ok = OrderModify(ticket, OrderOpenPrice(), sl, tp, 0, clrBlue);

      if(ok)
      {
         Print("Modified #", ticket);
         AppendResult(cmdId, true, ticket, 0, "");
      }
      else
      {
         int err = GetLastError();
         AppendResult(cmdId, false, 0, 0, "Error " + IntegerToString(err));
      }
   }
   else
   {
      Print("Unknown action: ", action);
      AppendResult(cmdId, false, 0, 0, "Unknown: " + action);
   }
}

//+------------------------------------------------------------------+
void AppendResult(string cmdId, bool success, int orderId, double price, string error)
{
   string r = "{";
   r += "\"id\":\"" + cmdId + "\",";
   r += "\"success\":" + (success ? "true" : "false") + ",";
   r += "\"order_id\":" + IntegerToString(orderId) + ",";
   r += "\"price\":" + DoubleToString(price, 5) + ",";
   r += "\"error\":\"" + EscapeJson(error) + "\"";
   r += "}";

   if(StringLen(g_pending_results) > 0)
      g_pending_results += ",";
   g_pending_results += r;
}

//+------------------------------------------------------------------+
//  JSON helpers
//+------------------------------------------------------------------+
string GetJsonStr(string json, string key)
{
   string search = "\"" + key + "\":\"";
   int start = StringFind(json, search);
   if(start == -1) return "";
   start += StringLen(search);
   int end = StringFind(json, "\"", start);
   if(end == -1) return "";
   return StringSubstr(json, start, end - start);
}

double GetJsonDbl(string json, string key)
{
   string search = "\"" + key + "\":";
   int start = StringFind(json, search);
   if(start == -1) return 0;
   start += StringLen(search);
   string val = "";
   for(int i = start; i < StringLen(json); i++)
   {
      int ch = StringGetCharacter(json, i);
      if(ch == ',' || ch == '}' || ch == ' ' || ch == ']') break;
      val += CharToString((uchar)ch);
   }
   return StrToDouble(val);
}

string EscapeJson(string s)
{
   StringReplace(s, "\\", "\\\\");
   StringReplace(s, "\"", "\\\"");
   StringReplace(s, "\n", "\\n");
   StringReplace(s, "\r", "");
   StringReplace(s, "\t", " ");
   return s;
}
//+------------------------------------------------------------------+
