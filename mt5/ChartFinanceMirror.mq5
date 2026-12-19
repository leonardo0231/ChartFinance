#property description "Display-only bridge for live ChartFinance analysis on this chart"

input int ServerPort = 8765;
input string PairingCode = "";

const string PREFIX = "ChartFinanceMirror.";
const ushort RANGE_EVENT = 18431;
const int MAX_PANES = 16;
const int REQUEST_TIMEOUT_MS = 800;
const ulong STALE_AFTER_MS = 5000;

struct Pane
{
   int handle;
   int window;
   string name;
   double minimum;
   double maximum;
   ulong requested_at;
};

struct ObjectRow
{
   string key;
   string row;
};

Pane panes[];
ObjectRow displayed[];
string feed_url;
string pairing_code;
string version;
string status_text;
ulong last_reply = 0;
bool started = false;

int OnInit()
{
   pairing_code = PairingCode;
   StringTrimLeft(pairing_code);
   StringTrimRight(pairing_code);
   StringToLower(pairing_code);
   if(ServerPort < 1024 || ServerPort > 65535 || StringLen(pairing_code) != 32)
   {
      PrintFormat("ChartFinance Mirror: invalid inputs (port %d, pairing code length %d). Enter the port and 32-character code shown on the web chart.",
         ServerPort, StringLen(pairing_code));
      return INIT_PARAMETERS_INCORRECT;
   }
   for(int i = 0; i < 32; ++i)
   {
      ushort character = StringGetCharacter(pairing_code, i);
      if(!((character >= '0' && character <= '9') || (character >= 'a' && character <= 'f')))
      {
         Print("ChartFinance Mirror: the pairing code must contain only hexadecimal characters.");
         return INIT_PARAMETERS_INCORRECT;
      }
   }
   feed_url = "http://127.0.0.1:" + IntegerToString(ServerPort) + "/api/v1/mt5-mirror/feed";
   if(!EventSetTimer(1))
      return INIT_FAILED;
   started = true;
   PrintFormat("ChartFinance Mirror: polling 127.0.0.1:%d. Algo Trading is %s.",
      ServerPort, TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) ? "on" : "off");
   ShowStatus("Waiting for ChartFinance");
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   if(!started)
      return;
   EventKillTimer();
   ClearAnalysis();
   ObjectDelete(0, PREFIX + "status");
   ChartRedraw();
}

void ShowStatus(const string text)
{
   if(text == status_text)
      return;
   status_text = text;
   Print(text);
   string name = PREFIX + "status";
   ObjectCreate(0, name, OBJ_LABEL, 0, 0, 0);
   ObjectSetInteger(0, name, OBJPROP_CORNER, CORNER_RIGHT_UPPER);
   ObjectSetInteger(0, name, OBJPROP_ANCHOR, ANCHOR_RIGHT_UPPER);
   ObjectSetInteger(0, name, OBJPROP_XDISTANCE, 10);
   ObjectSetInteger(0, name, OBJPROP_YDISTANCE, 15);
   ObjectSetInteger(0, name, OBJPROP_COLOR, ChartGetInteger(0, CHART_COLOR_FOREGROUND));
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, 9);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetString(0, name, OBJPROP_TEXT, text);
   ChartRedraw();
}

void RemovePane(const int index)
{
   int window = ChartWindowFind(0, panes[index].name);
   if(window > 0)
      ChartIndicatorDelete(0, window, panes[index].name);
   if(panes[index].handle != INVALID_HANDLE)
      IndicatorRelease(panes[index].handle);
}

void ClearAnalysis()
{
   if(ArraySize(displayed) > 0)
      ObjectsDeleteAll(0, PREFIX + "obj.");
   ArrayResize(displayed, 0);
   for(int i = ArraySize(panes) - 1; i >= 0; --i)
      RemovePane(i);
   ArrayResize(panes, 0);
   version = "";
}

bool SetPane(const int slot, const string title, const double minimum, const double maximum, bool &layout_changed)
{
   int index = slot - 1;
   string name = StringSubstr(title, 0, 48) + " [CF " + IntegerToString(slot) + "]";
   bool same = panes[index].name == name;
   int window = same ? ChartWindowFind(0, name) : -1;
   if(window < 1)
   {
      if(same && panes[index].handle != INVALID_HANDLE && GetTickCount64() - panes[index].requested_at < 4000)
         return false;
      if(panes[index].name != "")
         RemovePane(index);
      panes[index].name = name;
      panes[index].handle = iCustom(_Symbol, _Period, "ChartFinanceMirrorPane", slot, name, minimum, maximum);
      if(panes[index].handle == INVALID_HANDLE)
         return false;
      int new_window = (int)ChartGetInteger(0, CHART_WINDOWS_TOTAL);
      if(!ChartIndicatorAdd(0, new_window, panes[index].handle))
      {
         IndicatorRelease(panes[index].handle);
         panes[index].handle = INVALID_HANDLE;
         return false;
      }
      panes[index].requested_at = GetTickCount64();
      panes[index].minimum = minimum;
      panes[index].maximum = maximum;
      window = ChartWindowFind(0, name);
      if(window < 1)
         return false;
      layout_changed = true;
   }
   else if(minimum != panes[index].minimum || maximum != panes[index].maximum)
      EventChartCustom(0, RANGE_EVENT, slot, maximum, StringFormat("%.17g", minimum));
   if(window != panes[index].window)
      layout_changed = true;
   panes[index].window = window;
   panes[index].minimum = minimum;
   panes[index].maximum = maximum;
   return true;
}

void RemoveObject(const string key)
{
   string name = PREFIX + "obj." + key;
   ObjectDelete(0, name);
   ObjectDelete(0, name + ".text");
}

void DrawObject(const string &row)
{
   string fields[];
   int count = StringSplit(row, '\t', fields);
   if(count < 11)
      return;
   int pane = (int)StringToInteger(fields[2]);
   if(pane < 0 || pane > ArraySize(panes))
      return;
   int window = pane == 0 ? 0 : panes[pane - 1].window;
   string name = PREFIX + "obj." + fields[1];
   string kind = fields[3];
   datetime time1 = (datetime)StringToInteger(fields[4]);
   double price1 = StringToDouble(fields[5]);
   datetime time2 = (datetime)StringToInteger(fields[6]);
   double price2 = StringToDouble(fields[7]);
   color ink = (color)StringToInteger(fields[8]);
   int width = (int)StringToInteger(fields[9]);
   string label = count > 11 ? fields[11] : "";
   bool arrow = kind == "A" || kind == "B";
   ENUM_OBJECT type = OBJ_TREND;
   if(kind == "H")
      type = OBJ_HLINE;
   else if(kind == "Z")
      type = OBJ_RECTANGLE;
   else if(arrow)
      type = OBJ_ARROW;
   if(!ObjectCreate(0, name, type, window, time1, price1, time2, price2))
      return;
   ObjectSetInteger(0, name, OBJPROP_COLOR, ink);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, width);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, label == "" ? "\n" : label);
   if(type == OBJ_TREND)
   {
      ObjectSetInteger(0, name, OBJPROP_RAY_LEFT, false);
      ObjectSetInteger(0, name, OBJPROP_RAY_RIGHT, false);
      ObjectSetInteger(0, name, OBJPROP_STYLE, kind == "D" ? STYLE_DASH : STYLE_SOLID);
   }
   if(type == OBJ_HLINE)
      ObjectSetInteger(0, name, OBJPROP_STYLE, STYLE_DASH);
   if(type == OBJ_RECTANGLE)
   {
      ObjectSetInteger(0, name, OBJPROP_FILL, true);
      ObjectSetInteger(0, name, OBJPROP_BACK, true);
   }
   if(arrow)
   {
      ObjectSetInteger(0, name, OBJPROP_ARROWCODE, StringToInteger(fields[10]));
      ObjectSetInteger(0, name, OBJPROP_ANCHOR, kind == "A" ? ANCHOR_BOTTOM : ANCHOR_TOP);
   }
   if(arrow || kind == "D")
   {
      string text_name = name + ".text";
      if(label == "")
         ObjectDelete(0, text_name);
      else
      {
         ObjectCreate(0, text_name, OBJ_TEXT, window, arrow ? time1 : time2, arrow ? price1 : price2);
         ObjectSetInteger(0, text_name, OBJPROP_ANCHOR, kind == "B" ? ANCHOR_LEFT_UPPER : ANCHOR_LEFT_LOWER);
         ObjectSetInteger(0, text_name, OBJPROP_COLOR, ink);
         ObjectSetInteger(0, text_name, OBJPROP_FONTSIZE, 8);
         ObjectSetInteger(0, text_name, OBJPROP_SELECTABLE, false);
         ObjectSetString(0, text_name, OBJPROP_TEXT, " " + label);
      }
   }
}

bool Render(const string &payload)
{
   string lines[], header[];
   int count = StringSplit(payload, '\n', lines);
   if(count < 2 || StringSplit(lines[1], '\t', header) != 4 || header[0] != "CF1")
      return false;
   string period = StringSubstr(EnumToString(_Period), 7);
   if(header[1] != _Symbol || header[2] != period)
   {
      ClearAnalysis();
      ShowStatus("ChartFinance: open " + header[1] + " " + header[2]);
      version = lines[0];
      return true;
   }

   int first_object = 2;
   while(first_object < count && StringFind(lines[first_object], "P\t") == 0)
      ++first_object;
   int pane_count = first_object - 2;
   if(pane_count > MAX_PANES)
      return false;
   int previous_panes = ArraySize(panes);
   bool layout_changed = pane_count != previous_panes;
   for(int i = previous_panes - 1; i >= pane_count; --i)
      RemovePane(i);
   ArrayResize(panes, pane_count);
   bool panes_ready = true;
   bool pane_unavailable = false;
   for(int i = 0; i < pane_count; ++i)
   {
      if(i >= previous_panes)
         panes[i].handle = INVALID_HANDLE;
      string fields[];
      if(StringSplit(lines[i + 2], '\t', fields) != 5 || StringToInteger(fields[1]) != i + 1)
         return false;
      if(!SetPane(i + 1, fields[4], StringToDouble(fields[2]), StringToDouble(fields[3]), layout_changed))
      {
         panes_ready = false;
         pane_unavailable = pane_unavailable || panes[i].handle == INVALID_HANDLE;
      }
   }
   if(!panes_ready)
   {
      // ChartIndicatorAdd queues the new subwindow. Keep its handle and retry the frame.
      version = "";
      ShowStatus(pane_unavailable ? "ChartFinance: check ChartFinanceMirrorPane in Indicators" :
         "ChartFinance: preparing analysis panes");
      return true;
   }
   // Removing a pane can shift the indices of other panes. Resolve them again before drawing.
   for(int i = 0; i < pane_count; ++i)
   {
      int window = ChartWindowFind(0, panes[i].name);
      if(window != panes[i].window)
         layout_changed = true;
      panes[i].window = window;
   }
   if(layout_changed)
   {
      ObjectsDeleteAll(0, PREFIX + "obj.");
      ArrayResize(displayed, 0);
   }

   // Object keys are sorted on the web. A merge keeps unchanged historical shapes in place.
   ObjectRow next[];
   ArrayResize(next, count - first_object);
   int size = 0;
   int old = 0;
   for(int i = first_object; i < count; ++i)
   {
      if(StringFind(lines[i], "O\t") != 0)
         continue;
      int end = StringFind(lines[i], "\t", 2);
      if(end <= 2)
         continue;
      string key = StringSubstr(lines[i], 2, end - 2);
      while(old < ArraySize(displayed) && StringCompare(displayed[old].key, key, true) < 0)
         RemoveObject(displayed[old++].key);
      if(old < ArraySize(displayed) && displayed[old].key == key)
      {
         if(displayed[old].row != lines[i])
            DrawObject(lines[i]);
         ++old;
      }
      else
         DrawObject(lines[i]);
      next[size].key = key;
      next[size++].row = lines[i];
   }
   while(old < ArraySize(displayed))
      RemoveObject(displayed[old++].key);
   ArrayResize(next, size);
   ArraySwap(displayed, next);
   version = lines[0];
   ShowStatus(header[3] == "1" ? "ChartFinance: forming candle" : "ChartFinance: connected");
   ChartRedraw();
   return true;
}

void OnTimer()
{
   char empty[], response[];
   string response_headers;
   string headers = "X-Mirror-Code: " + pairing_code + "\r\n";
   if(version != "")
      headers += "If-None-Match: \"" + version + "\"\r\n";
   ResetLastError();
   int status = WebRequest("GET", feed_url, headers, REQUEST_TIMEOUT_MS, empty, response, response_headers);
   int request_error = GetLastError();
   if(status == 200 || status == 304)
   {
      last_reply = GetTickCount64();
      if(status == 200 && !Render(CharArrayToString(response, 0, ArraySize(response), CP_UTF8)))
      {
         ClearAnalysis();
         ShowStatus("ChartFinance: invalid mirror data");
      }
      return;
   }
   if(status == 404 || status == 204 || GetTickCount64() - last_reply >= STALE_AFTER_MS)
   {
      ClearAnalysis();
      if(status == -1)
         ShowStatus(StringFormat("ChartFinance: WebRequest error %d on port %d", request_error, ServerPort));
      else if(status == 404)
         ShowStatus("ChartFinance: pairing code has no active web mirror");
      else
         ShowStatus(StringFormat("ChartFinance: feed returned HTTP %d", status));
   }
}
