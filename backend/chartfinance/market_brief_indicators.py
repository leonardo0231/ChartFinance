"""Extract compact evidence from the trusted bundled indicators on a chart."""

import asyncio
import hashlib
import logging
from datetime import datetime, timezone
from math import isclose, isfinite

from .mt5.adapter import MarketError, PERIODS
from .research.service import EXAMPLES, ResearchError

LOG = logging.getLogger(__name__)
INDICATORS = {"markov-zones": "markov_zone", "markov-trend-channel": "markov_trend"}
M5 = PERIODS["M5"]
M15 = PERIODS["M15"]


def _utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _probability(value):
    return type(value) in (int, float) and 0 <= value <= 1


def _count(value):
    return type(value) is int and value >= 0


def _approved_revision(research, revision_id):
    try:
        revision = research.get_revision(revision_id)
        script_id = revision["script_id"]
        if script_id not in INDICATORS or revision["manifest"].get("kind") != "indicator":
            return None
        bundled = (EXAMPLES / f"{script_id}.py").read_text(encoding="utf-8")
    except (ResearchError, OSError, UnicodeError):
        return None
    digest = hashlib.sha256(bundled.encode("utf-8")).hexdigest()
    if revision["source"] == bundled and revision["sha256"] == digest:
        return script_id, digest
    return None


def _missing(script_id, persian, *, reason="calculation_unavailable"):
    if script_id == "markov-zones":
        text = ("برآورد جاری نواحی مارکوف برای این کندل در دسترس نیست." if persian else
                "A current Markov zone estimate is unavailable at this candle.")
        metrics = {"bounce": None, "break": None, "unresolved": None}
    else:
        text = ("برآورد جهت‌گیری مارکوف در M15 با داده‌های فعلی در دسترس نیست." if persian else
                "A current M15 Markov direction estimate is unavailable from the available data.")
        metrics = {"p_bullish": None, "p_bearish": None, "baseline_bullish": None}
    return {"id": INDICATORS[script_id], "text": text, "status": "unavailable",
            "reason": reason, "probability_unit": "ratio", **metrics}


def _zone_evidence(result, timeframe, anchor, close, persian):
    zones = [visual for visual in result.get("visuals", ()) if (
        visual.get("kind") == "zone" and visual.get("time") == anchor
        and (stats := visual.get("stats")) and stats.get("active") is True
        and stats["side"] in ("support", "resistance") and stats["scope"] in ("zone", "side")
        and all(_count(stats[key]) for key in ("samples", "touches", "horizon")) and stats["horizon"] > 0
        and all(type(visual[key]) in (int, float) and isfinite(visual[key]) for key in ("bottom", "top"))
        and visual["bottom"] <= visual["top"]
    )]
    if not zones:
        return _missing("markov-zones", persian, reason="no_current_zone")
    zone = min(zones, key=lambda item: max(item["bottom"] - close, close - item["top"], 0)) if close is not None else zones[0]
    stats = zone["stats"]
    bounce, broken, unresolved = (stats[field] for field in ("bounce", "break", "unresolved"))
    observed = all(_probability(value) for value in (bounce, broken, unresolved)) and isclose(
        bounce + broken + unresolved, 1, abs_tol=1e-9,
    )
    side = stats["side"]
    lower, upper = zone["bottom"], zone["top"]
    bounds = f"{lower:.12g}–{upper:.12g}"
    horizon, samples, touches = (stats[field] for field in ("horizon", "samples", "touches"))
    if persian:
        side_label = "حمایت" if side == "support" else "مقاومت"
        scope = "همین ناحیه" if stats["scope"] == "zone" else f"ناحیه‌های {side_label} این نمودار"
        text = f"ناحیهٔ {side_label} مارکوف {bounds}، {touches} برخورد ثبت‌شده دارد."
        if observed:
            text += (f" برآورد مدل برای برخورد تازه طی {horizon} کندل {timeframe} با {samples} نمونه از {scope}، "
                     f"بازگشت {bounce:.1%}، شکست {broken:.1%} و بی‌نتیجه {unresolved:.1%} است.")
        else:
            text += f" با {samples} نمونه از {scope}، داده برای برآورد احتمالات کافی نیست."
    else:
        scope = "this zone" if stats["scope"] == "zone" else f"pooled {side} zones on this chart"
        text = f"The {bounds} Markov {side} zone has {touches} completed touches."
        if observed:
            text += (f" For a fresh touch, the model estimates {bounce:.1%} bounce, {broken:.1%} break and "
                     f"{unresolved:.1%} unresolved within {horizon} {timeframe} bars, using {samples} samples from {scope}.")
        else:
            text += f" Its probability estimates need more history ({samples} samples from {scope})."
    return {
        "id": INDICATORS["markov-zones"], "text": text, "status": "estimated" if observed else "unavailable",
        "timeframe": timeframe, "as_of_utc": _utc(anchor + PERIODS[timeframe]), "side": side,
        "price_unit": "chart_price", "lower": lower, "upper": upper,
        "horizon_bars": horizon, "touches": touches, "samples": samples, "sample_scope": stats["scope"],
        "condition": "fresh zone touch", "probability_unit": "ratio",
        "bounce": bounce if observed else None, "break": broken if observed else None,
        "unresolved": unresolved if observed else None,
    }


def _trend_evidence(result, instrument, anchor, connection_key, persian):
    study = result.get("research", {})
    market = study.get("market", {})
    if (study.get("last_closed_bar") != anchor or market.get("connection_key") != connection_key
            or market.get("symbol") != instrument or market.get("timeframe") != "M5"):
        return _missing("markov-trend-channel", persian)
    as_of = anchor + M5
    record = next((row for row in reversed(study.get("records", ())) if row.get("event") == "markov"), None)
    if not record:
        return _missing("markov-trend-channel", persian, reason="no_completed_m15_group")
    fields = record["fields"]
    close_at = fields.get("m15_close_time")
    if type(close_at) is not int or not as_of - M15 < close_at <= as_of or close_at != record["time"] + M5:
        return _missing("markov-trend-channel", persian, reason="stale_m15_group")
    direction = fields.get("direction")
    names = ("bull_bull", "bull_bear") if direction == 1 else ("bear_bull", "bear_bear")
    counts = [fields.get(name) for name in names]
    slots = fields.get("window_slots")
    window = study.get("parameters", {}).get("markov_window")
    if direction not in (-1, 0, 1) or not all(_count(value) for value in (*counts, slots, window)):
        return _missing("markov-trend-channel", persian)
    samples = sum(counts) if direction else 0
    bullish, bearish, baseline = (fields.get(key) for key in ("p_bullish", "p_bearish", "baseline_bullish"))
    observed = (_probability(bullish) and _probability(bearish)
                and isclose(bullish + bearish, 1, abs_tol=1e-9) and direction != 0 and samples > 0)
    baseline = baseline if _probability(baseline) else None
    if observed and persian:
        label = "صعودی" if direction > 0 else "نزولی"
        text = (f"پس از کندل {label} M15، مدل مارکوف برای کندل پیوستهٔ بعدی با بدنهٔ غیرصفر، "
                f"احتمال صعود {bullish:.1%} و نزول {bearish:.1%} را از {samples} گذار با همین جهت آغازین "
                f"در پنجرهٔ {slots} جفت کندل برآورد می‌کند.")
        if baseline is not None:
            text += f" فراوانی صعود بدون شرط {baseline:.1%} است."
    elif observed:
        label = "bullish" if direction > 0 else "bearish"
        text = (f"After a {label} M15 candle, Markov estimates {bullish:.1%} bullish and {bearish:.1%} bearish "
                f"for the next contiguous non-doji candle, using {samples} transitions from that state in a "
                f"{slots}-pair window.")
        if baseline is not None:
            text += f" The unconditional bullish frequency is {baseline:.1%}."
    else:
        text = ("برآورد شرطی مارکوف در M15 به کندل جهت‌دار و نمونهٔ کافی نیاز دارد." if persian else
                "The M15 Markov estimate needs a directional candle and enough eligible transitions.")
    return {
        "id": INDICATORS["markov-trend-channel"], "text": text,
        "status": "estimated" if observed else "unavailable", "timeframe": "M15", "as_of_utc": _utc(close_at),
        "window_slots": slots, "target_window_slots": window, "transition_samples": samples,
        "current_candle": {-1: "bearish", 0: "doji", 1: "bullish"}[direction],
        "condition": "next contiguous non-doji M15 candle", "probability_unit": "ratio",
        "p_bullish": bullish if observed else None, "p_bearish": bearish if observed else None,
        "baseline_bullish": baseline,
    }


async def add_markov_evidence(research, snapshot, attachments, connection_key):
    """Add at most one bounded item for each verified attached indicator."""
    instrument, timeframe = snapshot["instrument"], snapshot["timeframe"]
    anchor = snapshot["latest_closed_bar_time"]
    persian = snapshot["report_language"] == "Persian"
    seen = set()
    for attachment in attachments[:4]:
        revision_id = attachment["revision_id"]
        approved = await asyncio.to_thread(_approved_revision, research, revision_id)
        if approved is None:
            continue
        script_id, digest = approved
        if script_id in seen:
            continue
        seen.add(script_id)
        is_zones = script_id == "markov-zones"
        if not is_zones and timeframe != "M5":
            continue
        request = {
            "symbol": instrument, "timeframe": timeframe, "revision_id": revision_id,
            "parameters": attachment.get("parameters"), "cutoff": anchor,
            # On the first reporting bar the zone study publishes all current selections.
            # Trend records may last have been emitted two M5 bars before the anchor.
            "start": anchor if is_zones else max(0, anchor - 2 * M5),
            "warmup": 1498 if is_zones else 2103, "include_records": not is_zones,
        }
        try:
            async with asyncio.timeout(10):
                result = await research.preview(request)
        except (ResearchError, MarketError, TimeoutError) as exc:
            LOG.info("market_brief_indicator_unavailable indicator=%s error=%s",
                     script_id, getattr(exc, "code", type(exc).__name__))
            result = {}
        if research.market.connection_key != connection_key:
            return
        if result.get("source_hash") != digest or result.get("provisional") is not False or result.get("diagnostics"):
            item = _missing(script_id, persian)
        elif is_zones:
            close = snapshot["latest_close"]
            item = _zone_evidence(result, timeframe, anchor, close, persian)
        else:
            item = _trend_evidence(result, instrument, anchor, connection_key, persian)
        snapshot["evidence"].append(item)
