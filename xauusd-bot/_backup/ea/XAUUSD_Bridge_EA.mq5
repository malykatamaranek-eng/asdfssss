//+------------------------------------------------------------------+
//|                                         XAUUSD_Bridge_EA.mq5     |
//|                           XAUUSD Pro Signal Bot — MT5 Bridge     |
//|         Connects your MetaTrader 5 to the Telegram Trading Bot   |
//+------------------------------------------------------------------+
#property copyright "XAUUSD Bot"
#property version   "1.00"
#property strict
#property description "Bridge EA — connects MT5 to XAUUSD Telegram Bot"
#property description "Attach to any XAUUSD chart, enter Server URL and Key"

//--- Input parameters
input string   InpServerURL   = "";           // Server URL (from bot)
input string   InpAPIKey      = "";           // Connection Key (from bot)
input int      InpSyncSec     = 2;            // Sync interval (seconds)
input string   InpSymbol      = "XAUUSD";     // Trading symbol
input int      InpSlippage    = 30;           // Max slippage (points)
input int      InpMagic       = 123456;       // Magic number

//--- Globals
string g_pending_results = "";
int    g_sync_errors = 0;
int    g_sync_ok = 0;

//+------------------------------------------------------------------+
int OnInit()
{
   if(InpServerURL == "" || InpAPIKey == "")
   {
      Print("❌ ERROR: Set Server URL and Connection Key in EA inputs!");
      Comment("❌ Set Server URL and Key!");
      return(INIT_PARAMETERS_INCORRECT);
   }

   EventSetTimer(InpSyncSec);
   Comment("🤖 XAUUSD Bridge EA started\nConnecting to: ", InpServerURL);
   Print("🤖 XAUUSD Bridge EA v1.0 started");
   Print("   Server: ", InpServerURL);
   Print("   Symbol: ", InpSymbol);
   Print("   Interval: ", InpSyncSec, "s");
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
   // Build JSON payload (includes pending results from last cycle)
   string payload = BuildPayload();

   // HTTP request
   char   post_data[];
   char   result_data[];
   string result_headers;
   string url = InpServerURL + "/api/sync?key=" + InpAPIKey;
   string headers = "Content-Type: application/json\r\nX-API-Key: " + InpAPIKey + "\r\n";

   StringToCharArray(payload, post_data, 0, WHOLE_ARRAY, CP_UTF8);
   // Remove null terminator added by StringToCharArray
   ArrayResize(post_data, ArraySize(post_data) - 1);

   int res = WebRequest("POST", url, headers, 5000, post_data, result_data, result_headers);

   if(res == -1)
   {
      int err = GetLastError();
      g_sync_errors++;
      if(err == 4014)
      {
         Print("❌ Add URL to allowed list: Tools → Options → Expert Advisors → Allow WebRequest");
         Print("   URL to add: ", InpServerURL);
         Comment("❌ Add URL to allowed WebRequests!\n", InpServerURL);
      }
      else
         Print("❌ WebRequest error: ", err, " (total errors: ", g_sync_errors, ")");
      return;
   }

   if(res != 200)
   {
      g_sync_errors++;
      string resp = CharArrayToString(result_data, 0, WHOLE_ARRAY, CP_UTF8);
      Print("❌ Server error ", res, ": ", StringSubstr(resp, 0, 200));
      return;
   }

   // Success
   g_sync_ok++;
   g_sync_errors = 0;

   // Parse response and execute commands
   string response = CharArrayToString(result_data, 0, WHOLE_ARRAY, CP_UTF8);
   ParseAndExecute(response);

   // Update chart comment
   string status = "🤖 XAUUSD Bridge EA — CONNECTED ✅";
   status += "\nSyncs: " + IntegerToString(g_sync_ok);
   status += " | Errors: " + IntegerToString(g_sync_errors);
   status += "\nBalance: $" + DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE), 2);
   status += " | Equity: $" + DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY), 2);
   Comment(status);
}

//+------------------------------------------------------------------+
string BuildPayload()
{
   string json = "{";

   // ── Account info ──
   json += "\"account\":{";
   json += "\"balance\":" + DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE), 2) + ",";
   json += "\"equity\":" + DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY), 2) + ",";
   json += "\"profit\":" + DoubleToString(AccountInfoDouble(ACCOUNT_PROFIT), 2) + ",";
   json += "\"margin\":" + DoubleToString(AccountInfoDouble(ACCOUNT_MARGIN), 2) + ",";
   json += "\"free_margin\":" + DoubleToString(AccountInfoDouble(ACCOUNT_MARGIN_FREE), 2) + ",";
   json += "\"leverage\":" + IntegerToString(AccountInfoInteger(ACCOUNT_LEVERAGE)) + ",";
   json += "\"currency\":\"" + AccountInfoString(ACCOUNT_CURRENCY) + "\"";
   json += "},";

   // ── Metadata ──
   json += "\"account_name\":\"" + EscapeJson(AccountInfoString(ACCOUNT_NAME)) + "\",";
   json += "\"server\":\"" + EscapeJson(AccountInfoString(ACCOUNT_SERVER)) + "\",";
   json += "\"login\":" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) + ",";
   json += "\"platform\":\"mt5\",";

   // ── Positions ──
   json += "\"positions\":[";
   int total = PositionsTotal();
   bool first = true;
   for(int i = 0; i < total; i++)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket > 0)
      {
         if(!first) json += ",";
         first = false;

         string sym = PositionGetString(POSITION_SYMBOL);
         string ptype = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? "buy" : "sell";

         json += "{";
         json += "\"ticket\":" + IntegerToString(ticket) + ",";
         json += "\"symbol\":\"" + sym + "\",";
         json += "\"type\":\"" + ptype + "\",";
         json += "\"volume\":" + DoubleToString(PositionGetDouble(POSITION_VOLUME), 2) + ",";
         json += "\"open_price\":" + DoubleToString(PositionGetDouble(POSITION_PRICE_OPEN), 5) + ",";
         json += "\"current_price\":" + DoubleToString(PositionGetDouble(POSITION_PRICE_CURRENT), 5) + ",";
         json += "\"sl\":" + DoubleToString(PositionGetDouble(POSITION_SL), 5) + ",";
         json += "\"tp\":" + DoubleToString(PositionGetDouble(POSITION_TP), 5) + ",";
         json += "\"profit\":" + DoubleToString(PositionGetDouble(POSITION_PROFIT), 2) + ",";
         json += "\"swap\":" + DoubleToString(PositionGetDouble(POSITION_SWAP), 2) + ",";
         json += "\"commission\":0.00,";
         json += "\"magic\":" + IntegerToString(PositionGetInteger(POSITION_MAGIC)) + ",";
         json += "\"comment\":\"" + EscapeJson(PositionGetString(POSITION_COMMENT)) + "\"";
         json += "}";
      }
   }
   json += "],";

   // ── Tick data ──
   MqlTick tick;
   if(SymbolInfoTick(InpSymbol, tick))
   {
      double point = SymbolInfoDouble(InpSymbol, SYMBOL_POINT);
      double spread_pips = (point > 0) ? (tick.ask - tick.bid) / point / 10.0 : 0;
      json += "\"tick\":{";
      json += "\"bid\":" + DoubleToString(tick.bid, 5) + ",";
      json += "\"ask\":" + DoubleToString(tick.ask, 5) + ",";
      json += "\"spread\":" + DoubleToString(spread_pips, 1);
      json += "},";
   }

   // ── Results from previous commands ──
   json += "\"results\":[" + g_pending_results + "]";
   g_pending_results = "";  // clear after sending

   json += "}";
   return json;
}

//+------------------------------------------------------------------+
void ParseAndExecute(string response)
{
   // Find "commands":[...] in response
   int cmdStart = StringFind(response, "\"commands\":[");
   if(cmdStart == -1) return;

   cmdStart += 12;  // skip "commands":[
   int cmdEnd = StringFind(response, "]", cmdStart);
   if(cmdEnd == -1 || cmdEnd <= cmdStart) return;

   string cmdsStr = StringSubstr(response, cmdStart, cmdEnd - cmdStart);
   StringTrimLeft(cmdsStr);
   StringTrimRight(cmdsStr);
   if(StringLen(cmdsStr) < 3) return;

   // Parse each command object {...}
   int pos = 0;
   while(pos < StringLen(cmdsStr))
   {
      int objStart = StringFind(cmdsStr, "{", pos);
      if(objStart == -1) break;

      // Find matching closing brace (simple — no nested objects)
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
   long   ticket   = (long)GetJsonDbl(cmdJson, "position_id");
   string comment  = GetJsonStr(cmdJson, "comment");

   if(symbol == "") symbol = InpSymbol;
   if(comment == "") comment = "XAUUSD Bot";
   if(volume <= 0) volume = 0.01;

   Print("📋 Command: ", action, " ", symbol, " ", volume, " lot (cmd:", cmdId, ")");

   // ── BUY / SELL ──
   if(action == "BUY" || action == "SELL")
   {
      double price = (action == "BUY")
                     ? SymbolInfoDouble(symbol, SYMBOL_ASK)
                     : SymbolInfoDouble(symbol, SYMBOL_BID);
      double point = SymbolInfoDouble(symbol, SYMBOL_POINT);

      MqlTradeRequest request = {};
      MqlTradeResult  result  = {};

      request.action    = TRADE_ACTION_DEAL;
      request.symbol    = symbol;
      request.volume    = volume;
      request.type      = (action == "BUY") ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
      request.price     = price;
      request.deviation = InpSlippage;
      request.magic     = InpMagic;
      request.comment   = comment;

      // SL
      if(sl_price > 0)
         request.sl = sl_price;
      else if(sl_pips > 0)
         request.sl = (action == "BUY") ? price - sl_pips * point * 10
                                        : price + sl_pips * point * 10;
      // TP
      if(tp_price > 0)
         request.tp = tp_price;
      else if(tp_pips > 0)
         request.tp = (action == "BUY") ? price + tp_pips * point * 10
                                        : price - tp_pips * point * 10;

      bool ok = OrderSend(request, result);

      if(ok && result.retcode == TRADE_RETCODE_DONE)
      {
         Print("✅ ", action, " #", result.order, " @ ", result.price);
         AppendResult(cmdId, true, (long)result.order, result.price, "");
      }
      else
      {
         string err = IntegerToString(result.retcode) + ": " + result.comment;
         Print("❌ ", action, " failed: ", err);
         AppendResult(cmdId, false, 0, 0, err);
      }
   }
   // ── CLOSE single position ──
   else if(action == "CLOSE")
   {
      if(!PositionSelectByTicket(ticket))
      {
         AppendResult(cmdId, false, 0, 0, "Position not found");
         return;
      }

      MqlTradeRequest request = {};
      MqlTradeResult  result  = {};

      ENUM_ORDER_TYPE closeType = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY)
                                  ? ORDER_TYPE_SELL : ORDER_TYPE_BUY;
      string posSym = PositionGetString(POSITION_SYMBOL);

      request.action    = TRADE_ACTION_DEAL;
      request.position  = ticket;
      request.symbol    = posSym;
      request.volume    = PositionGetDouble(POSITION_VOLUME);
      request.type      = closeType;
      request.price     = (closeType == ORDER_TYPE_BUY)
                          ? SymbolInfoDouble(posSym, SYMBOL_ASK)
                          : SymbolInfoDouble(posSym, SYMBOL_BID);
      request.deviation = InpSlippage;

      bool ok = OrderSend(request, result);
      if(ok && result.retcode == TRADE_RETCODE_DONE)
      {
         Print("✅ Closed #", ticket, " @ ", result.price);
         AppendResult(cmdId, true, (long)result.order, result.price, "");
      }
      else
      {
         string err = IntegerToString(result.retcode) + ": " + result.comment;
         Print("❌ Close #", ticket, " failed: ", err);
         AppendResult(cmdId, false, 0, 0, err);
      }
   }
   // ── CLOSE_ALL ──
   else if(action == "CLOSE_ALL")
   {
      int closed = 0;
      for(int i = PositionsTotal() - 1; i >= 0; i--)
      {
         ulong posTicket = PositionGetTicket(i);
         if(posTicket > 0 && PositionGetString(POSITION_SYMBOL) == symbol)
         {
            MqlTradeRequest req = {};
            MqlTradeResult  res = {};

            ENUM_ORDER_TYPE ct = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY)
                                 ? ORDER_TYPE_SELL : ORDER_TYPE_BUY;

            req.action    = TRADE_ACTION_DEAL;
            req.position  = posTicket;
            req.symbol    = symbol;
            req.volume    = PositionGetDouble(POSITION_VOLUME);
            req.type      = ct;
            req.price     = (ct == ORDER_TYPE_BUY)
                            ? SymbolInfoDouble(symbol, SYMBOL_ASK)
                            : SymbolInfoDouble(symbol, SYMBOL_BID);
            req.deviation = InpSlippage;

            if(OrderSend(req, res) && res.retcode == TRADE_RETCODE_DONE)
               closed++;
         }
      }
      Print("✅ Closed ", closed, " positions");
      AppendResult(cmdId, true, closed, 0, IntegerToString(closed) + " closed");
   }
   // ── MODIFY SL/TP ──
   else if(action == "MODIFY")
   {
      if(!PositionSelectByTicket(ticket))
      {
         AppendResult(cmdId, false, 0, 0, "Position not found");
         return;
      }

      MqlTradeRequest request = {};
      MqlTradeResult  result  = {};

      request.action   = TRADE_ACTION_SLTP;
      request.position = ticket;
      request.symbol   = PositionGetString(POSITION_SYMBOL);
      request.sl       = (sl_price > 0) ? sl_price : PositionGetDouble(POSITION_SL);
      request.tp       = (tp_price > 0) ? tp_price : PositionGetDouble(POSITION_TP);

      bool ok = OrderSend(request, result);
      if(ok && result.retcode == TRADE_RETCODE_DONE)
      {
         Print("✅ Modified #", ticket);
         AppendResult(cmdId, true, ticket, 0, "");
      }
      else
      {
         AppendResult(cmdId, false, 0, 0, "Modify error " + IntegerToString(result.retcode));
      }
   }
   else
   {
      Print("❓ Unknown action: ", action);
      AppendResult(cmdId, false, 0, 0, "Unknown action: " + action);
   }
}

//+------------------------------------------------------------------+
void AppendResult(string cmdId, bool success, long orderId, double price, string error)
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
//  Simple JSON helpers (no external libraries needed)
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
   // Read until comma, } or space
   string val = "";
   for(int i = start; i < StringLen(json); i++)
   {
      ushort ch = StringGetCharacter(json, i);
      if(ch == ',' || ch == '}' || ch == ' ' || ch == ']') break;
      val += ShortToString(ch);
   }
   return StringToDouble(val);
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
