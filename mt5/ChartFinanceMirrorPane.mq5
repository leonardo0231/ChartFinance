#property description "Display pane for the ChartFinance MT5 mirror"
#property indicator_separate_window
#property indicator_buffers 1
#property indicator_plots 1
#property indicator_type1 DRAW_NONE

input int PaneSlot = 1;
input string PaneTitle = "";
input double Minimum = 0;
input double Maximum = 1;

const ushort RANGE_EVENT = 18431;
double unused[];

int OnInit()
{
   SetIndexBuffer(0, unused, INDICATOR_DATA);
   PlotIndexSetInteger(0, PLOT_SHOW_DATA, false);
   IndicatorSetString(INDICATOR_SHORTNAME, PaneTitle);
   IndicatorSetDouble(INDICATOR_MINIMUM, Minimum);
   IndicatorSetDouble(INDICATOR_MAXIMUM, Maximum);
   return INIT_SUCCEEDED;
}

int OnCalculate(const int rates_total, const int prev_calculated, const int begin, const double &price[])
{
   return rates_total;
}

void OnChartEvent(const int id, const long &slot, const double &maximum, const string &minimum)
{
   if(id != CHARTEVENT_CUSTOM + RANGE_EVENT || slot != PaneSlot)
      return;
   IndicatorSetDouble(INDICATOR_MINIMUM, StringToDouble(minimum));
   IndicatorSetDouble(INDICATOR_MAXIMUM, maximum);
   ChartRedraw();
}
