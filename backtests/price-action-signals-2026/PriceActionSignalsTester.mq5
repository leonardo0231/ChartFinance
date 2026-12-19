#property strict
#property description "ChartFinance Price Action Signals alone (XAUUSD M15 Strategy Tester)"

input double Lots = 0.10;
input int Strength = 3;
input double Depth = 0.705;
input double RewardRisk = 3.0;
input double StopBufferATR = 0.2;
input double MinRiskATR = 0.5;
input double MaxRiskATR = 4.0;
input bool Breakeven = true;
input int ExpiryBars = 12;
input bool TracePlans = false;

const int WarmupBars = 600;
const int ATRLength = 14;
const ulong Magic = 20261202;

struct Swing
{
   bool active, has_origin, taken;
   double price, origin;
   int pivot_count;
   int sample_indices[];
   double sample_prices[];
};

struct Setup
{
   int side, index;
   datetime time;
   bool has_origin;
   double origin, extreme;
};

struct Plan
{
   int side;
   datetime setup_time;
   double entry, stop, tp1, target;
};

Swing swings[2];
Setup setup;
Plan previous_plan, working_plan;
MqlRates window[];
datetime last_bar, last_fill_signal_time, working_signal_time, first_tick, last_tick;
long last_tick_msc;
int bar_index, atr_samples, trace = INVALID_HANDLE;
int rejected_requests, skipped_marketable, breakeven_moves, plans_issued;
double atr_seed, atr, previous_close, tick_size;
ulong known_position;
double active_tp1;
bool tp1_done;

double Price(const double value)
{
   return NormalizeDouble(MathRound(value / tick_size) * tick_size, _Digits);
}

bool Submit(MqlTradeRequest &request)
{
   MqlTradeResult result = {};
   ResetLastError();
   if(OrderSend(request, result) &&
      (result.retcode == TRADE_RETCODE_DONE || result.retcode == TRADE_RETCODE_PLACED ||
       result.retcode == TRADE_RETCODE_DONE_PARTIAL || result.retcode == TRADE_RETCODE_NO_CHANGES))
      return true;
   ++rejected_requests;
   PrintFormat("Order request rejected: action=%s retcode=%u detail=%s error=%d",
               EnumToString(request.action), result.retcode, result.comment, GetLastError());
   return false;
}

ulong PendingTicket()
{
   for(int i = OrdersTotal() - 1; i >= 0; --i)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket && OrderGetString(ORDER_SYMBOL) == _Symbol && OrderGetInteger(ORDER_MAGIC) == (long)Magic)
         return ticket;
   }
   return 0;
}

bool CancelPending(const ulong ticket)
{
   if(!ticket)
      return true;
   MqlTradeRequest request = {};
   request.action = TRADE_ACTION_REMOVE;
   request.order = ticket;
   request.symbol = _Symbol;
   return Submit(request);
}

void RegisterPivot(Swing &swing, const int side, const double opposite)
{
   if(bar_index < ArraySize(window))
      return;
   double center = side > 0 ? window[Strength].high : window[Strength].low;
   for(int j = 0; j < ArraySize(window); ++j)
   {
      if(j == Strength)
         continue;
      double price = side > 0 ? window[j].high : window[j].low;
      if(side * (center - price) <= 0)
         return;
   }
   int count = 0;
   double origin = opposite;
   for(int j = 0; j < ArraySize(swing.sample_indices); ++j)
   {
      if(bar_index - swing.sample_indices[j] >= Strength)
         continue;
      swing.sample_indices[count] = swing.sample_indices[j];
      swing.sample_prices[count++] = swing.sample_prices[j];
      double price = swing.sample_prices[j];
      if(side * (price - origin) < 0)
         origin = price;
   }
   ArrayResize(swing.sample_indices, count + 1);
   ArrayResize(swing.sample_prices, count + 1);
   swing.sample_indices[count] = bar_index;
   swing.sample_prices[count] = opposite;
   swing.active = true;
   swing.has_origin = ++swing.pivot_count >= Strength;
   swing.taken = false;
   swing.price = center;
   swing.origin = origin;
}

bool StructureBreak(Swing &swing, const int side, const MqlRates &bar)
{
   double opposite = side > 0 ? bar.low : bar.high;
   bool broken = false;
   if(swing.active)
   {
      if(swing.has_origin && side * (opposite - swing.origin) < 0)
         swing.origin = opposite;
      if(!swing.taken && side * (bar.close - swing.price) > 0)
      {
         setup.side = side;
         setup.index = bar_index;
         setup.time = bar.time;
         setup.has_origin = swing.has_origin;
         setup.origin = swing.origin;
         setup.extreme = side > 0 ? bar.high : bar.low;
         swing.taken = true;
         broken = true;
      }
   }
   RegisterPivot(swing, side, opposite);
   return broken;
}

bool SamePlan(const Plan &first, const Plan &second)
{
   if(first.side == 0 || second.side == 0)
      return first.side == second.side;
   return first.setup_time == second.setup_time && first.side == second.side &&
          first.entry == second.entry && first.stop == second.stop &&
          first.tp1 == second.tp1 && first.target == second.target;
}

// ChartFinance evaluates each completed Bid candle and leaves the order active between candles.
bool EvaluateBar(const MqlRates &bar, const bool positioned, Plan &plan)
{
   ++bar_index;
   for(int i = 1; i < ArraySize(window); ++i)
      window[i - 1] = window[i];
   window[ArraySize(window) - 1] = bar;
   double reference = bar_index > 1 ? previous_close : bar.close;
   double range = MathMax(bar.high - bar.low, MathMax(MathAbs(bar.high - reference), MathAbs(bar.low - reference)));
   previous_close = bar.close;
   if(atr_samples < ATRLength)
   {
      atr_seed += range;
      if(++atr_samples == ATRLength)
         atr = atr_seed / ATRLength;
   }
   else
      atr = (1.0 / ATRLength) * range + (1.0 - 1.0 / ATRLength) * atr;

   if(setup.side && last_fill_signal_time >= setup.time)
   {
      setup.side = 0;
      previous_plan.side = 0;
   }
   bool long_break = StructureBreak(swings[0], 1, bar);
   bool short_break = StructureBreak(swings[1], -1, bar);
   if(!long_break && !short_break && setup.side)
   {
      if(bar_index - setup.index >= ExpiryBars ||
         (setup.has_origin && setup.side * (bar.close - setup.origin) < 0))
         setup.side = 0;
      else
         setup.extreme = setup.side > 0 ? MathMax(setup.extreme, bar.high) : MathMin(setup.extreme, bar.low);
   }
   if(bar_index <= WarmupBars)
   {
      if(trace != INVALID_HANDLE)
         FileWrite(trace, (long)bar.time, bar.open, bar.high, bar.low, bar.close, (long)bar.tick_volume,
                   (long)bar.real_volume, 0, 0, 0, 0, 0, 0, 0, 0);
      return false;
   }

   if(setup.side && setup.has_origin && atr > 0 && !positioned)
   {
      int side = setup.side;
      double entry = setup.extreme + (setup.origin - setup.extreme) * Depth;
      double stop = setup.origin - side * StopBufferATR * atr;
      double risk = side * (entry - stop);
      double target = entry + side * (risk * RewardRisk);
      if(MathMin(entry, stop) > 0 && risk >= MinRiskATR * atr && risk <= MaxRiskATR * atr &&
         side * (bar.close - entry) > 0 && target > 0)
      {
         plan.side = side;
         plan.setup_time = setup.time;
         plan.entry = entry;
         plan.stop = stop;
         plan.tp1 = entry + side * risk;
         plan.target = target;
      }
   }
   bool changed = !SamePlan(plan, previous_plan);
   previous_plan = plan;
   if(trace != INVALID_HANDLE)
      FileWrite(trace, (long)bar.time, bar.open, bar.high, bar.low, bar.close, (long)bar.tick_volume,
                (long)bar.real_volume, positioned ? 1 : 0, (long)last_fill_signal_time,
                changed ? (plan.side ? plan.side : 2) : 0, (long)plan.setup_time,
                plan.entry, plan.stop, plan.tp1, plan.target);
   return changed;
}

ENUM_ORDER_TYPE_FILLING MarketFilling()
{
   long modes = SymbolInfoInteger(_Symbol, SYMBOL_FILLING_MODE);
   if((modes & SYMBOL_FILLING_FOK) != 0)
      return ORDER_FILLING_FOK;
   if((modes & SYMBOL_FILLING_IOC) != 0)
      return ORDER_FILLING_IOC;
   return ORDER_FILLING_RETURN;
}

void ApplyPlan(const Plan &plan, const datetime signal_time, const MqlTick &tick)
{
   ulong ticket = PendingTicket();
   if(!plan.side || PositionSelect(_Symbol))
   {
      CancelPending(ticket);
      return;
   }
   ++plans_issued;
   bool buy = plan.side > 0;
   double entry = Price(plan.entry);
   double quote = buy ? tick.ask : tick.bid;
   bool marketable = plan.side * (quote - entry) <= 0;
   ENUM_ORDER_TYPE limit_type = buy ? ORDER_TYPE_BUY_LIMIT : ORDER_TYPE_SELL_LIMIT;
   bool modify = ticket && !marketable && OrderGetInteger(ORDER_TYPE) == limit_type;
   if(ticket && !modify && !CancelPending(ticket))
      return;

   MqlTradeRequest request = {};
   request.symbol = _Symbol;
   request.magic = Magic;
   request.volume = Lots;
   request.sl = Price(plan.stop);
   request.tp = Price(plan.target);
   if(marketable)
   {
      double exit_quote = buy ? tick.bid : tick.ask;
      double risk = plan.side * (quote - request.sl);
      if(risk <= 0 || plan.side * (exit_quote - request.sl) <= 0)
      {
         ++skipped_marketable;
         return;
      }
      double calculated = quote + plan.side * risk * RewardRisk;
      request.tp = Price(buy ? MathMin(plan.target, calculated) : MathMax(plan.target, calculated));
      request.action = TRADE_ACTION_DEAL;
      request.type = buy ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
      request.price = quote;
      request.type_filling = MarketFilling();
   }
   else
   {
      request.action = modify ? TRADE_ACTION_MODIFY : TRADE_ACTION_PENDING;
      if(modify)
         request.order = ticket;
      request.type = limit_type;
      request.price = entry;
      request.type_time = ORDER_TIME_GTC;
      request.type_filling = ORDER_FILLING_RETURN;
   }
   if(Submit(request))
   {
      working_plan = plan;
      working_signal_time = signal_time;
   }
}

void ManagePosition(const MqlTick &tick)
{
   if(!PositionSelect(_Symbol))
   {
      known_position = 0;
      return;
   }
   ulong ticket = (ulong)PositionGetInteger(POSITION_TICKET);
   int side = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? 1 : -1;
   double entry = PositionGetDouble(POSITION_PRICE_OPEN);
   double sl = PositionGetDouble(POSITION_SL);
   double tp = PositionGetDouble(POSITION_TP);
   double quote = side > 0 ? tick.bid : tick.ask;
   if(known_position != ticket)
   {
      known_position = ticket;
      last_fill_signal_time = working_signal_time;
      tp1_done = false;
      double risk = side * (entry - sl);
      active_tp1 = entry + side * risk;
      double calculated = entry + side * risk * RewardRisk;
      double target = Price(side > 0 ? MathMin(working_plan.target, calculated)
                                     : MathMax(working_plan.target, calculated));
      if(risk > 0 && side * (target - quote) > 0)
         tp = target;
   }
   bool move_stop = Breakeven && !tp1_done && side * (quote - active_tp1) >= 0;
   if(!move_stop && tp == PositionGetDouble(POSITION_TP))
      return;
   MqlTradeRequest request = {};
   request.action = TRADE_ACTION_SLTP;
   request.symbol = _Symbol;
   request.position = ticket;
   request.sl = move_stop ? Price(entry) : sl;
   request.tp = tp;
   if(Submit(request) && move_stop)
   {
      tp1_done = true;
      ++breakeven_moves;
   }
}

int OnInit()
{
   if(!MQLInfoInteger(MQL_TESTER) || _Symbol != "XAUUSD" || _Period != PERIOD_M15)
      return INIT_FAILED;
   if(Strength < 1 || Strength > 30 || MinRiskATR > MaxRiskATR || Lots <= 0)
      return INIT_PARAMETERS_INCORRECT;
   tick_size = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tick_size <= 0)
      return INIT_FAILED;
   ArrayResize(window, 2 * Strength + 1);
   if(TracePlans)
   {
      trace = FileOpen("PriceActionSignalsPlans.csv", FILE_WRITE | FILE_CSV | FILE_ANSI, ',');
      if(trace == INVALID_HANDLE)
         return INIT_FAILED;
      FileWrite(trace, "time", "open", "high", "low", "close", "tick_volume", "real_volume",
                "positioned", "last_fill_signal_time", "action", "setup_time", "entry", "stop", "tp1", "target");
   }
   return INIT_SUCCEEDED;
}

void OnTick()
{
   MqlTick tick;
   if(!SymbolInfoTick(_Symbol, tick))
      return;
   bool first = first_tick == 0;
   if(first)
      first_tick = tick.time;
   last_tick = tick.time;
   last_tick_msc = tick.time_msc;
   ManagePosition(tick);
   datetime current_bar = (datetime)(tick.time / PeriodSeconds(_Period) * PeriodSeconds(_Period));
   if(current_bar == last_bar)
      return;

   MqlRates bars[];
   int wanted = first ? WarmupBars : 1;
   int copied = CopyRates(_Symbol, _Period, 1, wanted, bars);
   if(copied != wanted)
   {
      PrintFormat("M15 history read failed: expected %d bars, received %d", wanted, copied);
      TesterStop();
      return;
   }
   last_bar = current_bar;
   bool positioned = PositionSelect(_Symbol);
   for(int i = 0; i < copied; ++i)
   {
      Plan plan = {};
      if(EvaluateBar(bars[i], positioned, plan))
         ApplyPlan(plan, bars[i].time, tick);
   }
}

void OnTradeTransaction(const MqlTradeTransaction &transaction, const MqlTradeRequest &request,
                        const MqlTradeResult &result)
{
   if(transaction.type == TRADE_TRANSACTION_DEAL_ADD && HistoryDealSelect(transaction.deal) &&
      HistoryDealGetInteger(transaction.deal, DEAL_MAGIC) == (long)Magic &&
      HistoryDealGetInteger(transaction.deal, DEAL_ENTRY) == DEAL_ENTRY_IN)
      last_fill_signal_time = working_signal_time;
}

double OnTester()
{
   PrintFormat("PA summary: first=%s last=%s last_msc=%I64d closed_bars=%d plans=%d rejected=%d skipped_marketable=%d breakeven_moves=%d",
               TimeToString(first_tick, TIME_DATE | TIME_SECONDS), TimeToString(last_tick, TIME_DATE | TIME_SECONDS),
               last_tick_msc, bar_index - WarmupBars, plans_issued, rejected_requests, skipped_marketable, breakeven_moves);
   return TesterStatistics(STAT_PROFIT);
}

void OnDeinit(const int reason)
{
   if(trace != INVALID_HANDLE)
      FileClose(trace);
}
