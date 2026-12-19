#property description "Show deployed ChartFinance strategy signals for this MT5 chart"
#property indicator_chart_window
#property indicator_plots 0

input bool LogSignalReceipt = false;

const string PREFIX = "ChartFinanceLiveSignals.";
long login = 0;
string server, version;
string displayed[];
ulong retry_at = 0;

int OnInit()
{
   return EventSetMillisecondTimer(25) ? INIT_SUCCEEDED : INIT_FAILED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   ObjectsDeleteAll(0, PREFIX);
   ChartRedraw();
}

int OnCalculate(const int rates_total, const int prev_calculated, const datetime &time[],
                const double &open[], const double &high[], const double &low[], const double &close[],
                const long &tick_volume[], const long &volume[], const int &spread[])
{
   return rates_total;
}

bool Contains(const string &items[], const string value)
{
   for(int i = 0; i < ArraySize(items); ++i)
      if(items[i] == value)
         return true;
   return false;
}

bool DrawSignal(const string &row[])
{
   datetime stamp = (datetime)StringToInteger(row[3]);
   int bar = iBarShift(_Symbol, _Period, stamp, true);
   if(bar < 0)
      return false;
   string side = row[4];
   bool buy = side == "buy", sell = side == "sell";
   double price = buy ? iLow(_Symbol, _Period, bar) : iHigh(_Symbol, _Period, bar);
   if(price == 0)
      return false;
   if(ArraySize(row) > 6 && StringToDouble(row[6]) > 0)
      price = StringToDouble(row[6]);
   string label = side;
   StringToUpper(label);
   if((buy || sell) && ArraySize(row) > 6 && row[6] != "")
      label += " LIMIT";
   string tooltip = label + " · " + row[5];
   string fields[] = {"Limit", "SL", "TP", "Volume", "TP1", "Breakeven"};
   for(int i = 6; i < MathMin(ArraySize(row), 12); ++i)
      if(row[i] != "")
         tooltip += "\n" + fields[i - 6] + " " + row[i];
   string name = PREFIX + row[0];
   color ink = buy ? clrMediumSeaGreen : sell ? clrIndianRed : clrDarkOrange;
   if(!ObjectCreate(0, name, OBJ_ARROW, 0, stamp, price))
      return false;
   ObjectSetInteger(0, name, OBJPROP_ARROWCODE, buy ? 233 : sell ? 234 : 159);
   ObjectSetInteger(0, name, OBJPROP_COLOR, ink);
   ObjectSetInteger(0, name, OBJPROP_ANCHOR, buy ? ANCHOR_TOP : ANCHOR_BOTTOM);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, 2);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, tooltip);
   if(LogSignalReceipt)
      PrintFormat("ChartFinance signal received: %s %s %s", row[0], _Symbol, label);
   return true;
}

void OnTimer()
{
   long account = AccountInfoInteger(ACCOUNT_LOGIN);
   string broker = AccountInfoString(ACCOUNT_SERVER);
   if(account != login || broker != server)
   {
      ObjectsDeleteAll(0, PREFIX);
      ArrayResize(displayed, 0);
      version = "";
      retry_at = 0;
      login = account;
      server = broker;
   }
   if(login == 0)
      return;
   int file = FileOpen("ChartFinanceSignals-" + IntegerToString(login) + ".tsv",
                       FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE, 0, CP_UTF8);
   if(file == INVALID_HANDLE)
      return;
   string header[];
   if(StringSplit(FileReadString(file), '\t', header) != 5 || header[0] != "CF-SIGNALS-1" ||
      header[2] != IntegerToString(login) || header[3] != server ||
      StringToInteger(header[4]) != AccountInfoInteger(ACCOUNT_TRADE_MODE) ||
      (header[1] == version && (retry_at == 0 || GetTickCount64() < retry_at)))
   {
      FileClose(file);
      return;
   }
   string period = StringSubstr(EnumToString(_Period), 7);
   string next[];
   string rows[];
   while(!FileIsEnding(file))
   {
      string line = FileReadString(file);
      string row[];
      if(StringSplit(line, '\t', row) < 6 || row[1] != _Symbol || row[2] != period)
         continue;
      int index = ArraySize(rows);
      ArrayResize(rows, index + 1, 64);
      rows[index] = line;
   }
   FileClose(file);
   bool retry = false;
   for(int i = 0; i < ArraySize(rows); ++i)
   {
      string row[];
      StringSplit(rows[i], '\t', row);
      if(!Contains(displayed, row[0]) && !DrawSignal(row))
      {
         retry = true;
         continue;
      }
      int index = ArraySize(next);
      ArrayResize(next, index + 1, 64);
      next[index] = row[0];
   }
   for(int i = 0; i < ArraySize(displayed); ++i)
      if(!Contains(next, displayed[i]))
         ObjectDelete(0, PREFIX + displayed[i]);
   bool redraw = ArraySize(next) > 0 || ArraySize(displayed) > 0;
   ArraySwap(displayed, next);
   version = header[1];
   retry_at = retry ? GetTickCount64() + 1000 : 0;
   if(redraw)
      ChartRedraw();
}
