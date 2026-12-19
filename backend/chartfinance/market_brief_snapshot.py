"""Build an as-of market brief from completed chart candles."""

from datetime import datetime, timezone
from math import isfinite
from statistics import fmean

from .mt5.adapter import MarketError, PERIODS


HIGHER_TIMEFRAME = {"M1": "M5", "M5": "M15", "M15": "H1", "M30": "H1", "H1": "H4", "H4": "D1"}
WINDOW = 20


class SnapshotError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _utc(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat().replace("+00:00", "Z")


def _valid_bar(row):
    return (all(isfinite(row[field]) for field in ("open", "high", "low", "close"))
            and row["low"] <= min(row["open"], row["close"]) <= max(row["open"], row["close"]) <= row["high"])


def _closed_rows(page, timeframe, cutoff):
    return [row for row in page["bars"] if row["is_closed"] and row["time"] + PERIODS[timeframe] <= cutoff]


def _series_state(rows, timeframe, cutoff):
    window = rows[-WINDOW:]
    age = cutoff - (window[-1]["time"] + PERIODS[timeframe]) if window else None
    details = {
        "timeframe": timeframe, "window_bars": WINDOW, "observed_bars": len(window),
        "latest_close_time_utc": _utc(window[-1]["time"] + PERIODS[timeframe]) if window else None,
        "age_seconds_at_cutoff": age, "regime": None,
        "timestamp_gaps": sum(b["time"] - a["time"] > PERIODS[timeframe] for a, b in zip(window, window[1:])),
    }
    if age is not None and age >= PERIODS[timeframe]:
        return {**details, "status": "older_than_interval"}
    if len(window) < WINDOW or any(not _valid_bar(row) for row in window):
        return {**details, "status": "unavailable"}
    previous, recent = window[:WINDOW // 2], window[WINDOW // 2:]
    previous_high, previous_low = max(row["high"] for row in previous), min(row["low"] for row in previous)
    recent_high, recent_low = max(row["high"] for row in recent), min(row["low"] for row in recent)
    if recent_high > previous_high and recent_low > previous_low:
        regime = "rising"
    elif recent_high < previous_high and recent_low < previous_low:
        regime = "falling"
    else:
        regime = "mixed"
    return {**details, "status": "observed", "regime": regime,
            "range_unit": "price", "previous_high": previous_high, "previous_low": previous_low,
            "recent_high": recent_high, "recent_low": recent_low,
            "method": "Compare the highest high and lowest low in consecutive 10-completed-bar windows."}


def _market_state(primary, secondary, source, connected, age_seconds, localized):
    chart_frame = primary["timeframe"]
    regime = primary["regime"]
    direction = {"rising": ("rising", "صعودی"), "falling": ("falling", "نزولی"), "mixed": ("mixed", "ترکیبی")}
    if regime:
        text = localized(
            f"{chart_frame} structure is {direction[regime][0]} based on the highs and lows of two 10-candle windows.",
            f"ساختار {chart_frame} بر اساس سقف‌ها و کف‌های دو بازهٔ ۱۰ کندلی {direction[regime][1]} است.",
        )
    else:
        text = localized(f"There are too few usable completed {chart_frame} candles to classify price structure.",
                         f"تعداد کندل‌های بسته‌شدهٔ قابل‌استفاده در {chart_frame} برای تشخیص ساختار قیمت کافی نیست.")
    if secondary:
        frame = secondary["timeframe"]
        trend = secondary["regime"]
        if trend:
            context = localized(f"{frame} structure is {direction[trend][0]}.",
                                f"ساختار {frame} {direction[trend][1]} است.")
            text = f"{context} {text}"
            if {trend, regime} == {"rising", "falling"}:
                text += localized(" The two timeframes point in opposite directions.",
                                  " جهت حرکت در این دو تایم‌فریم مخالف است.")
        elif secondary["status"] == "older_than_interval":
            text += localized(f" The latest completed {frame} candle is at least one {frame} interval old at this cutoff.",
                              f" در این زمان، از بسته‌شدن آخرین کندل {frame} دست‌کم یک بازهٔ {frame} گذشته است.")
        else:
            text += localized(f" Usable {frame} history is insufficient for context.",
                              f" دادهٔ قابل‌استفادهٔ {frame} برای بررسی تایم‌فریم بالاتر کافی نیست.")
        if trend and secondary["timestamp_gaps"]:
            text += localized(f" The {frame} window spans timestamp gaps.",
                              f" بین کندل‌های بازهٔ {frame} فاصلهٔ زمانی وجود دارد.")
    if source == "fixture":
        feed_status = "synthetic"
        text += localized(" The chart uses synthetic data.", " داده‌های این نمودار مصنوعی هستند.")
    elif not connected:
        feed_status = "cached"
        text += localized(" MT5 is disconnected and these candles are cached.",
                          " اتصال MT5 قطع است و کندل‌ها از داده‌های ذخیره‌شده خوانده شده‌اند.")
    else:
        feed_status = "connected"
    older = age_seconds >= PERIODS[chart_frame]
    if older:
        text += localized(f" The chart cutoff is at least one {chart_frame} interval old.",
                          f" از زمان مبنای گزارش دست‌کم یک بازهٔ {chart_frame} گذشته است.")
    return {
        "text": text, "chart": primary, "higher_timeframe": secondary, "feed_status": feed_status,
        "age_seconds_at_generation": age_seconds, "cutoff_age_status": "older_than_interval" if older else "within_interval",
    }


def _evidence(anchor, prior, timeframe, localized):
    close = anchor["close"]
    tick_volume = anchor["tick_volume"]
    stamp = _utc(anchor["time"] + PERIODS[timeframe])
    result = [
        {"id": "closed_price", "status": "observed", "value": close, "unit": "price", "window_bars": 1,
         "text": localized(f"The completed {timeframe} candle closed at {close}.",
                           f"کندل کامل‌شدهٔ {timeframe} در قیمت {close} بسته شد.")},
        {"id": "tick_volume", "status": "observed", "value": tick_volume, "unit": "tick_volume", "window_bars": 1,
         "text": localized(f"The completed {timeframe} candle recorded {tick_volume:,} ticks.",
                           f"حجم تیک کندل بسته‌شدهٔ {timeframe} برابر با {tick_volume:,} تیک بود.")},
    ]
    if len(prior) >= 5 and _valid_bar(prior[-5]) and prior[-5]["close"] > 0:
        percent = (close - prior[-5]["close"]) / prior[-5]["close"] * 100
        if isfinite(percent):
            if 0 < abs(percent) < 0.01:
                amount = localized("up by less than 0.01%", "کمتر از ۰٫۰۱٪ افزایش یافت") if percent > 0 else localized(
                    "down by less than 0.01%", "کمتر از ۰٫۰۱٪ کاهش یافت")
            else:
                amount = localized(f"{percent:+.2f}%", f"{percent:+.2f}٪ تغییر کرد")
            result.append({
                "id": "close_change", "status": "observed", "value": percent, "unit": "percent", "lookback_bars": 5,
                "text": localized(f"Compared with five observed {timeframe} candles earlier, the price change at the close was {amount}.",
                                  f"قیمت بسته‌شدن در {timeframe} نسبت به پنج کندل مشاهده‌شدهٔ قبل {amount}."),
            })
    if len(prior) == WINDOW and all(type(row["tick_volume"]) is int and row["tick_volume"] >= 0 for row in prior):
        average = fmean(row["tick_volume"] for row in prior)
        if average > 0:
            ratio = tick_volume / average
            amount = localized("less than 0.01×", "کمتر از ۰٫۰۱ برابر") if 0 < ratio < 0.01 else localized(
                f"{ratio:.2f}×", f"{ratio:.2f} برابر")
            result.append({
                "id": "relative_tick_volume", "status": "observed", "value": ratio, "unit": "multiple",
                "baseline_bars": WINDOW,
                "text": localized(f"Tick volume was {amount} the prior {WINDOW}-candle average on {timeframe}.",
                                  f"حجم تیک در {timeframe} معادل {amount} میانگین {WINDOW} کندل قبلی بود."),
            })
    tracked = {"close_change": "percent", "relative_tick_volume": "multiple"}
    observed_ids = {item["id"] for item in result}
    unavailable = [{"id": metric, "status": "unavailable", "value": None, "unit": unit, "timeframe": timeframe}
                   for metric, unit in tracked.items() if metric not in observed_ids]
    return [{"timeframe": timeframe, "close_time_utc": stamp, **item} for item in result], unavailable


def _watch(anchor, prior, timeframe, gaps, localized):
    conditions = []
    if len(prior) == WINDOW and all(_valid_bar(row) for row in prior):
        high = max(row["high"] for row in prior)
        low = min(row["low"] for row in prior)
        close = anchor["close"]
        conditions = [
            {"operator": ">", "level": high, "status_at_cutoff": "confirmed" if close > high else "unconfirmed"},
            {"operator": "<", "level": low, "status_at_cutoff": "confirmed" if close < low else "unconfirmed"},
        ]
        if close > high:
            position = localized("closed above", "بالاتر از")
        elif close < low:
            position = localized("closed below", "پایین‌تر از")
        else:
            position = localized("closed within", "در محدودهٔ")
        text = localized(
            f"Price {position} the prior {WINDOW}-candle range. On the next completed {timeframe} candle, check for a close above {high} or below {low} to confirm whether it finishes outside this same range.",
            f"کندل اخیر {position} بازهٔ {WINDOW} کندل قبلی بسته شد. برای تأیید خروج از همین محدوده، بررسی کنید که کندل بعدی {timeframe} پس از بسته‌شدن بالاتر از {high} یا پایین‌تر از {low} باشد.",
        )
    else:
        text = localized(f"The prior {WINDOW}-candle reference range is unavailable. Watch for more completed {timeframe} candles before assessing a range break.",
                         f"بازهٔ مرجع {WINDOW} کندل قبلی در دسترس نیست. برای ارزیابی شکست محدوده، منتظر کندل‌های بسته‌شدهٔ بیشتری در {timeframe} باشید.")
    if gaps:
        text += localized(" The observed candles span timestamp gaps.", " بین کندل‌های مشاهده‌شده فاصلهٔ زمانی وجود دارد.")
    return {"text": text, "timeframe": timeframe, "window_bars": WINDOW, "unit": "price",
            "confirmation_basis": "completed_candle_close", "status": "observed" if conditions else "unavailable",
            "range_high": conditions[0]["level"] if conditions else None,
            "range_low": conditions[1]["level"] if conditions else None, "conditions": conditions}


async def build_snapshot(market, *, symbol, timeframe, connection_key, bar_time, bar_revision, report_language,
                         include_chart=False):
    if timeframe not in PERIODS or report_language not in {"English", "Persian"}:
        raise SnapshotError(422, "MARKET_BRIEF_INPUT", "Select a supported timeframe and report language.")
    now = int(market.clock())
    cutoff = bar_time + PERIODS[timeframe]
    if not 0 <= bar_time < cutoff <= now:
        raise SnapshotError(422, "MARKET_BRIEF_CANDLE", "A completed chart candle is required.")

    def check_connection(key):
        if not key or key != connection_key:
            raise SnapshotError(409, "MARKET_BRIEF_CHART_CHANGED", "The market connection changed. Refresh the chart and try again.")

    connection = await market.connection()
    check_connection(connection["connection_key"])
    page = await market.bars(symbol, timeframe, end=cutoff, limit=120 if include_chart else WINDOW + 1)
    check_connection(page["connection_key"])
    bars = _closed_rows(page, timeframe, cutoff)
    if not bars or bars[-1]["time"] != bar_time or bars[-1]["revision"] != bar_revision:
        raise SnapshotError(409, "MARKET_BRIEF_CHART_CHANGED", "The chart candle changed. Refresh the chart and try again.")
    anchor, prior = bars[-1], bars[-WINDOW - 1:-1]
    if not _valid_bar(anchor) or type(anchor["tick_volume"]) is not int or anchor["tick_volume"] < 0:
        raise SnapshotError(422, "MARKET_BRIEF_CANDLE", "The completed chart candle has invalid price or volume data.")

    higher_frame = HIGHER_TIMEFRAME.get(timeframe)
    higher = None
    if higher_frame:
        try:
            secondary = await market.bars(symbol, higher_frame, end=cutoff, limit=WINDOW + 1)
        except MarketError:
            higher = _series_state([], higher_frame, cutoff)
        else:
            check_connection(secondary["connection_key"])
            higher = _series_state(_closed_rows(secondary, higher_frame, cutoff), higher_frame, cutoff)
    current = await market.connection()
    check_connection(current["connection_key"])
    if connection["generation"] != current["generation"]:
        raise SnapshotError(409, "MARKET_BRIEF_CHART_CHANGED", "The market connection changed. Refresh the chart and try again.")

    def localized(english, persian):
        return persian if report_language == "Persian" else english

    primary = _series_state(bars, timeframe, cutoff)
    source = current["source"]
    recent = bars[-WINDOW - 1:]
    gaps = any(b["time"] - a["time"] > PERIODS[timeframe] for a, b in zip(recent, recent[1:]))
    evidence, unavailable = _evidence(anchor, prior, timeframe, localized)
    snapshot = {
        "instrument": page["symbol"], "timeframe": timeframe, "as_of_utc": _utc(cutoff), "source": source,
        "report_language": report_language, "latest_closed_bar_time": bar_time,
        "latest_closed_bar_revision": bar_revision, "latest_close": anchor["close"], "price_basis": "native_chart_ohlc",
        "market_state": _market_state(primary, higher, source, current["connected"], now - cutoff, localized),
        "evidence": evidence, "unavailable_metrics": unavailable,
        "what_to_watch": _watch(anchor, prior, timeframe, gaps, localized),
    }
    if include_chart:
        annotations = [{
            "id": "close", "price": anchor["close"], "time": anchor["time"],
            "label": localized("Snapshot close", "قیمت بسته‌شدن"),
            "note": evidence[0]["text"],
        }]
        watch = snapshot["what_to_watch"]
        for condition, kind, english, persian in zip(
            watch["conditions"], ("upper", "lower"), ("Prior range high", "Prior range low"),
            ("سقف محدودهٔ قبلی", "کف محدودهٔ قبلی"),
        ):
            operator, level = condition["operator"], condition["level"]
            direction = localized("above", "بالاتر از") if operator == ">" else localized("below", "پایین‌تر از")
            status = condition["status_at_cutoff"]
            past = localized("The snapshot close was beyond this level.", "کندل مبنا از این سطح عبور کرده است.") if status == "confirmed" else localized(
                "The snapshot close did not confirm this break.", "کندل مبنا این شکست را تأیید نکرد.")
            rule = localized(f"Watch for a completed {timeframe} close {direction} {level}.",
                             f"بسته‌شدن یک کندل {timeframe} {direction} {level} را دنبال کنید.")
            annotations.append({"id": kind, "price": condition["level"], "time": None,
                                "label": localized(english, persian), "note": f"{past} {rule}"})
        snapshot["_chart"] = {
            "bars": [{key: row[key] for key in ("time", "open", "high", "low", "close")}
                     for row in bars if _valid_bar(row)],
            "annotations": annotations,
        }
    return snapshot
