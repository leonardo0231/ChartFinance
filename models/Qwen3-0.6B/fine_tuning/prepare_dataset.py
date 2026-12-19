"""Prepare causal ChartFinance replay inputs and completion-only SFT JSONL."""
import argparse
import asyncio
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import json
from math import isclose, isfinite
from pathlib import Path
import sys
from tempfile import mkdtemp

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[2]
RAW = HERE / "raw" / "mt5_20261102_20261203T230000Z"
META = HERE / "raw" / "source_metadata"
sys.path.insert(0, str(PROJECT / "backend"))

from chartfinance.market_brief import INSTRUCTIONS, render_sections
from chartfinance.market_brief_indicators import _trend_evidence, _zone_evidence
from chartfinance.market_brief_snapshot import build_snapshot
from chartfinance.mt5.adapter import PERIODS
from chartfinance.research.program import Program
from chartfinance.research.worker import evaluate

START = "2026-11-16T00:00:00+00:00"
VALIDATION_START = "2026-11-27T00:00:00+00:00"
TEST_START = "2026-12-01T00:00:00+00:00"
LANGUAGES = ("English", "Persian")
FRAMES = ("M5", "M15")
PA_EVENTS = {
    "buy_limit_armed": ("limit_armed", "buy"),
    "sell_limit_armed": ("limit_armed", "sell"),
    "long_signal": ("simulated_entry", "buy"),
    "short_signal": ("simulated_entry", "sell"),
}
SIGNAL_PROMPT = (
    "Read a closed-bar Price Action Signals alert from ChartFinance. Return only JSON with "
    "signal_state (limit_armed or simulated_entry), side (buy or sell), reference_price, "
    "and broker_execution. An armed limit is a setup. A long_signal or short_signal is "
    "an OHLC-simulated entry. Neither is an observed broker execution. Use the supplied "
    "indicator price without rounding or inventing fields."
)


def utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat().replace("+00:00", "Z")


def epoch(iso):
    return int(datetime.fromisoformat(iso).timestamp())


def compact(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def jsonl(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


def write_jsonl(path, rows):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(compact(row) + "\n")


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def partition(cutoff):
    for name, boundary in (("test", TEST_START), ("validation", VALIDATION_START), ("train", START)):
        if cutoff >= epoch(boundary):
            return name
    return None


def valid_bar(bar):
    prices = [bar[key] for key in ("open", "high", "low", "close")]
    return (all(type(price) in (float, int) and isfinite(price) and price > 0 for price in prices)
            and bar["low"] <= min(bar["open"], bar["close"])
            <= max(bar["open"], bar["close"]) <= bar["high"]
            and all(type(bar[key]) is int and bar[key] >= 0
                    for key in ("tick_volume", "real_volume", "spread")))


def load_bars(raw):
    capture = read_json(raw / "manifest.json")
    offset = capture["configured_server_offset_seconds"]
    lower, upper = (epoch(capture[key]) for key in ("requested_start_utc_inclusive", "decision_cutoff_utc_inclusive"))
    bars, coverage, gaps = {}, {}, []
    for feed in capture["feeds"]:
        source = raw / feed["file"]
        if digest(source) != feed["sha256"]:
            raise ValueError(f"Raw candle file does not match its manifest: {source.name}")
        key = (feed["symbol"], feed["timeframe"])
        period = PERIODS[key[1]]
        if period != feed["period_seconds"] or key in bars:
            raise ValueError(f"Conflicting feed identity: {key}")
        count, seen, rows = Counter(), {}, []
        previous_open = None
        for line, record in enumerate(jsonl(source), 1):
            count["raw"] += 1
            stamp = record["time"] - offset
            if previous_open is not None and stamp < previous_open:
                count["out_of_order"] += 1
            previous_open = stamp
            existing = seen.get(stamp)
            if existing is not None:
                if existing != record:
                    raise ValueError(f"Conflicting duplicate {key} at {utc(stamp)}")
                count["excluded_duplicate"] += 1
                continue
            seen[stamp] = record
            if not lower <= stamp or stamp + period > upper:
                count["excluded_outside_closed_window"] += 1
                continue
            if stamp % period or not valid_bar(record):
                count["excluded_invalid"] += 1
                continue
            count["accepted"] += 1
            count["zero_real_volume"] += record["real_volume"] == 0
            count["zero_tick_volume"] += record["tick_volume"] == 0
            rows.append({
                "symbol": key[0], "timeframe": key[1], "time": stamp, "open_time_utc": utc(stamp),
                "available_at": utc(stamp + period), "raw_broker_open": record["time"], "raw_line": line,
                "open": record["open"], "high": record["high"], "low": record["low"], "close": record["close"],
                "tick_volume": record["tick_volume"], "real_volume": record["real_volume"],
                "spread_points": record["spread"], "is_closed": True, "revision": 1,
            })
        if not rows or count["raw"] != feed["rows"]:
            raise ValueError(f"Missing or unreconciled bars for {key}")
        rows.sort(key=lambda row: row["time"])
        for before, after in zip(rows, rows[1:]):
            delta = after["time"] - before["time"]
            if delta > period:
                count["timestamp_gap_intervals"] += 1
                count["missing_grid_slots_unclassified"] += (delta // period - 1)
                gaps.append({"symbol": key[0], "timeframe": key[1], "after_open_utc": before["open_time_utc"],
                             "before_open_utc": after["open_time_utc"], "interval_seconds": delta,
                             "unclassified_grid_slots": delta // period - 1})
        bars[key] = rows
        coverage[feed["file"]] = {
            **dict.fromkeys(("raw", "accepted", "excluded_duplicate", "excluded_invalid", "excluded_outside_closed_window",
                             "out_of_order", "timestamp_gap_intervals", "missing_grid_slots_unclassified",
                             "zero_real_volume", "zero_tick_volume"), 0),
            **count, "first_open_utc": rows[0]["open_time_utc"], "last_close_utc": rows[-1]["available_at"],
        }
    return capture, bars, coverage, gaps


def compare_rollups(bars):
    report = {}
    for (symbol, frame), higher in bars.items():
        if frame == "M5":
            continue
        lower = {bar["time"]: bar for bar in bars[(symbol, "M5")]}
        stats = Counter({"complete_m5_groups": 0, "missing_m5_groups": 0, "ohlc_disagreements": 0,
                         "tick_volume_disagreements": 0})
        for bar in higher:
            group = [lower.get(t) for t in range(bar["time"], bar["time"] + PERIODS[frame], 300)]
            if None in group:
                stats["missing_m5_groups"] += 1
                continue
            stats["complete_m5_groups"] += 1
            prices = (group[0]["open"], max(row["high"] for row in group),
                      min(row["low"] for row in group), group[-1]["close"])
            if any(not isclose(bar[key], value, rel_tol=0, abs_tol=1e-9)
                   for key, value in zip(("open", "high", "low", "close"), prices)):
                stats["ohlc_disagreements"] += 1
            if bar["tick_volume"] != sum(row["tick_volume"] for row in group):
                stats["tick_volume_disagreements"] += 1
        report[f"{symbol}_{frame}"] = dict(stats)
    return report


class ReplayMarket:
    def __init__(self, bars, cutoff, key):
        self.history = bars
        self.times = {pair: [bar["time"] for bar in rows] for pair, rows in bars.items()}
        self.cutoff = cutoff
        self.key = key

    def clock(self):
        return self.cutoff

    async def connection(self):
        return {"connection_key": self.key, "generation": 1, "source": "mt5", "connected": True}

    async def bars(self, symbol, timeframe, *, end, limit):
        key = (symbol, timeframe)
        last = bisect_right(self.times[key], min(self.cutoff, end) - PERIODS[timeframe])
        return {"connection_key": self.key, "symbol": symbol,
                "bars": self.history[key][max(0, last - limit):last]}


def queue_program(source, specs, symbol, frame, connection_key):
    market = {**specs[symbol], "symbol": symbol, "timeframe": frame, "period": PERIODS[frame],
              "connection_key": connection_key}
    return Program(source, "indicator", market=market), market


def markov_replay(rows, times, i, symbol, frame, sources, specs, connection_key):
    anchor = rows[i]["time"]
    program, market = queue_program(sources["markov-zones"], specs, symbol, frame, connection_key)
    zones = evaluate(program, {"bars": rows[max(0, i - 1498):i + 1], "emit_from": anchor,
                               "market": market, "include_records": False})
    trend = None
    if frame == "M5":
        program, market = queue_program(sources["markov-trend-channel"], specs, symbol, frame, connection_key)
        emit = anchor - 600
        first = bisect_left(times, emit)
        trend = evaluate(program, {"bars": rows[max(0, first - 2103):i + 1], "emit_from": emit, "market": market})
    return zones, trend


def select_evidence(snapshot):
    usable = {item["id"]: item for item in snapshot["evidence"] if item["status"] != "unavailable"}
    state = snapshot["market_state"]
    primary, higher = state["chart"], state["higher_timeframe"]
    conflict = bool(higher and {primary["regime"], higher["regime"]} == {"rising", "falling"})
    conditions = snapshot["what_to_watch"]["conditions"]
    breakout = any(item["status_at_cutoff"] == "confirmed" for item in conditions)
    change = usable.get("close_change", {}).get("value", 0)
    volume = usable.get("relative_tick_volume", {}).get("value", 1)
    zone = usable.get("markov_zone")
    trend = usable.get("markov_trend")
    ordered = []

    def add(key):
        if key in usable and key not in ordered and len(ordered) < 3:
            ordered.append(key)

    add("close_change" if abs(change) >= 0.06 and not breakout else "closed_price")
    if trend and (conflict or (trend["baseline_bullish"] is not None
                              and abs(trend["p_bullish"] - trend["baseline_bullish"]) >= 0.05)):
        add("markov_trend")
    if zone and len(conditions) == 2:
        span = conditions[0]["level"] - conditions[1]["level"]
        close = snapshot["latest_close"]
        distance = max(zone["lower"] - close, close - zone["upper"], 0)
        if span > 0 and distance <= span / 4:
            add("markov_zone")
    if volume >= 1.35 or volume <= 0.7:
        add("relative_tick_volume")
    for key in ("close_change", "relative_tick_volume", "markov_trend", "markov_zone", "closed_price", "tick_volume"):
        if len(ordered) >= 2:
            break
        add(key)
    return ordered


def example(system, prompt, completion, metadata):
    return {
        "prompt": [{"role": "system", "content": system}, {"role": "user", "content": compact(prompt)}],
        "completion": [{"role": "assistant", "content": compact(completion)}],
        "metadata": metadata,
    }


async def make_brief(market, symbol, frame, row, zones, trend, language):
    anchor = row["time"]
    snapshot = await build_snapshot(market, symbol=symbol, timeframe=frame, connection_key=market.key,
                                    bar_time=anchor, bar_revision=row["revision"], report_language=language)
    persian = language == "Persian"
    snapshot["evidence"].append(_zone_evidence(zones, frame, anchor, row["close"], persian))
    if trend is not None:
        snapshot["evidence"].append(_trend_evidence(trend, symbol, anchor, market.key, persian))
    answer = {"evidence_ids": select_evidence(snapshot)}
    sections = render_sections(snapshot, compact(answer))
    return snapshot, answer, sections


async def briefs(bars, sources, specs, connection_key):
    rows_out, reports, exclusions = [], [], Counter()
    market = ReplayMarket(bars, 0, connection_key)
    for (symbol, frame), rows in bars.items():
        if frame not in FRAMES:
            continue
        times = market.times[(symbol, frame)]
        for index, row in enumerate(rows):
            cutoff = row["time"] + PERIODS[frame]
            split = partition(cutoff)
            if split is None or cutoff % (4 * 3600):
                continue
            exclusions["scheduled_closed_candidates"] += 1
            need = 1505 if frame == "M5" else 900
            if index < need:
                exclusions["insufficient_warmup"] += 1
                continue
            zones, trend = markov_replay(rows, times, index, symbol, frame, sources, specs, connection_key)
            market.cutoff = cutoff
            anchor_id = f"{symbol}-{frame}-{cutoff}"
            for language in LANGUAGES:
                snapshot, answer, sections = await make_brief(market, symbol, frame, row, zones, trend, language)
                data = {"id": f"{anchor_id}-{language.lower()}", "anchor_id": anchor_id, "split": split,
                        "symbol": symbol, "timeframe": frame, "cutoff_utc": utc(cutoff),
                        "target_origin": "deterministic evidence ranking", "language": language}
                rows_out.append(example(INSTRUCTIONS, snapshot, answer, data))
                reports.append({**data, "selected_evidence_ids": answer["evidence_ids"], "sections": sections})
            exclusions["accepted_anchors"] += 1
        print(f"Brief replay finished for {symbol} {frame}. Total {len(rows_out)} examples.", flush=True)
    return rows_out, reports, dict(exclusions)


def price_action(rows, sources, specs, connection_key, symbol="XAUUSD"):
    program, _ = queue_program(sources["pa-signals"], specs, symbol, "M15", connection_key)
    for row in rows:
        program.bar(row, {}, capture=True)
        for key in PA_EVENTS:
            plot = program.plots.get(key)
            if plot and (point := plot["points"][-1])["time"] == row["time"] and point["value"] is not None:
                state, side = PA_EVENTS[key]
                stamp = row["time"] + PERIODS["M15"]
                yield {"indicator": "Price Action Signals", "symbol": symbol, "timeframe": "M15",
                       "available_at_utc": utc(stamp), "bar_open_utc": row["open_time_utc"],
                       "event": key, "indicator_reference_price": point["value"],
                       "completed_bar": {field: row[field] for field in ("open", "high", "low", "close", "tick_volume")},
                       "signal_state": state, "side": side, "broker_execution": False}
        program.plots.clear()
        program.visuals.clear()
        program.markers.clear()
        program.plot_points = 0


def signal_examples(events):
    for event in events:
        cutoff = epoch(event["available_at_utc"])
        split = partition(cutoff)
        if split is None:
            continue
        anchor = f"{event['symbol']}-M15-{cutoff}"
        prompt = {key: value for key, value in event.items() if key not in {"signal_state", "side", "broker_execution"}}
        target = {"signal_state": event["signal_state"], "side": event["side"],
                  "reference_price": event["indicator_reference_price"], "broker_execution": False}
        data = {"id": f"{anchor}-{event['event']}", "anchor_id": anchor, "split": split, "symbol": event["symbol"],
                "timeframe": "M15", "cutoff_utc": event["available_at_utc"], "target_origin": "replayed indicator rule"}
        yield example(SIGNAL_PROMPT, prompt, target, data)


def verify_recorded_events(bars, metadata):
    available = {(symbol, frame, row["raw_broker_open"])
                 for (symbol, frame), rows in bars.items() for row in rows}
    for event in jsonl(metadata / "recorded_signals.jsonl"):
        key = (event["symbol"], event["timeframe"], event["raw_broker_bar_open"])
        yield {**event, "matched_closed_bar_in_capture": key in available,
               "timing_respects_close": event["timing_delay_seconds"] >= 0}


def artifact_stats(rows):
    indexed = sorted(rows, key=lambda row: (row["metadata"]["cutoff_utc"], row["metadata"]["id"]))
    counter = Counter(row["metadata"]["symbol"] + "_" + row["metadata"]["timeframe"] for row in indexed)
    return indexed, {
        "rows": len(indexed), "unique_anchor_count": len({row["metadata"]["anchor_id"] for row in indexed}),
        "first_decision_utc": indexed[0]["metadata"]["cutoff_utc"] if indexed else None,
        "last_decision_utc": indexed[-1]["metadata"]["cutoff_utc"] if indexed else None,
        "rows_by_instrument_timeframe": dict(counter),
    }


def prepare(output):
    if output.exists():
        raise FileExistsError(f"Use a new output name for another immutable preparation: {output}")
    capture, bars, coverage, gaps = load_bars(RAW)
    supplemental = read_json(META / "instrument_specs.json")
    if capture["server"] != supplemental["server"]:
        raise ValueError("Candle and instrument captures use different MT5 servers")
    specs = supplemental["instrument_specs"]
    connection_key = f"mt5:{capture['account_mode']}:{capture['server']}"
    paths = {name: PROJECT / "examples" / f"{name}.py"
             for name in ("markov-zones", "markov-trend-channel", "pa-signals")}
    sources = {name: path.read_text(encoding="utf-8") for name, path in paths.items()}
    script_hashes = {name: sha256(source.encode("utf-8")).hexdigest() for name, source in sources.items()}

    recorded = list(verify_recorded_events(bars, META))
    matching = sum(row["sha256"] == script_hashes["pa-signals"] for row in recorded)
    generated = list(price_action(bars[("XAUUSD", "M15")], sources, specs, connection_key))
    signal_sft = list(signal_examples(generated))
    print(f"Price Action replay emitted {len(generated)} alerts.", flush=True)
    brief_sft, reports, exclusions = asyncio.run(briefs(bars, sources, specs, connection_key))

    stage = Path(mkdtemp(prefix="prepare-stage-", dir=HERE))
    for folder in ("normalized", "market_brief_sft", "price_action_sft"):
        (stage / folder).mkdir()
    for pair, rows in bars.items():
        write_jsonl(stage / "normalized" / ("_".join(pair) + ".jsonl"), rows)
    write_jsonl(stage / "normalized" / "timestamp_gaps.jsonl", gaps)
    write_jsonl(stage / "price_action_replay.jsonl", generated)
    write_jsonl(stage / "recorded_signals_reference.jsonl", recorded)
    write_jsonl(stage / "rendered_market_briefs.jsonl", sorted(reports, key=lambda row: (row["cutoff_utc"], row["id"])))
    splits = {}
    for task, dataset in (("market_brief_sft", brief_sft), ("price_action_sft", signal_sft)):
        splits[task] = {}
        for split in ("train", "validation", "test"):
            samples, info = artifact_stats(row for row in dataset if row["metadata"]["split"] == split)
            if not samples:
                raise ValueError(f"Empty split: {task}/{split}")
            write_jsonl(stage / task / f"{split}.jsonl", samples)
            splits[task][split] = info

    runtime = ["market_brief.py", "market_brief_snapshot.py", "market_brief_indicators.py",
               "research/program.py", "research/worker.py", "research/sdk.py"]
    manifest = {
        "schema_version": 1,
        "use": "Local supervised fine-tuning pilot for expository tasks from completed broker bars",
        "source_capture": RAW.relative_to(HERE).as_posix(),
        "source_manifest_sha256": digest(RAW / "manifest.json"),
        "metadata_hashes": {path.name: digest(path) for path in sorted(META.iterdir()) if path.is_file()},
        "dataset_grain": "One row per symbol/timeframe/decision/language for market brief; one row per replayed alert for Price Action",
        "label_horizon": "Same completed-bar information as the prompt; no future return or realized outcome label",
        "clock": "Current-vintage broker history, reconstructed with configured +02:00; available_at is nominal close, not historical receipt evidence",
        "splitting": {"train_start_utc": START, "validation_start_utc": VALIDATION_START, "test_start_utc": TEST_START,
                      "last_possible_cutoff_utc": capture["decision_cutoff_utc_inclusive"],
                      "shared_history": "Older bars are used as causal warmup across splits. Identical decisions and their language variants stay together."},
        "scope": {"symbols": sorted(specs), "brief_timeframes": list(FRAMES),
                  "brief_anchors": "Completed bars closing on a four-hour UTC grid, with sufficient warmup",
                  "price_action": "XAUUSD M15, bundled Python Price Action Signals revision using script defaults",
                  "indicator_parameters": "Bundled source defaults for all replays"},
        "readiness": "provisional until structural, causal and tokenizer verification",
        "label_quality": "Rule-generated targets. There were no stored human-reviewed market brief labels.",
        "raw_coverage": coverage,
        "native_vs_contiguous_m5_rollups": compare_rollups(bars),
        "brief_candidate_waterfall": exclusions,
        "recorded_signal_rows": len(recorded),
        "recorded_rows_using_same_price_action_source_as_replay": matching,
        "replayed_price_action_alerts_by_event": dict(Counter(row["event"] for row in generated)),
        "splits": splits,
        "script_source_hashes": script_hashes,
        "backend_sha256": {name: digest(PROJECT / "backend" / "chartfinance" / name) for name in runtime},
        "preparer_sha256": digest(Path(__file__)),
        "artifact_sha256": {path.relative_to(stage).as_posix(): digest(path)
                            for path in sorted(stage.rglob("*.jsonl"))},
    }
    write_json(stage / "manifest.json", manifest)
    stage.rename(output)
    print(compact(splits), flush=True)
    print(f"Published {output}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-name", default="dataset_v1", help="New directory name inside fine_tuning")
    name = parser.parse_args().output_name
    if not name.isascii() or not name.replace("_", "").isalnum():
        parser.error("Use an ASCII directory name with letters, digits or underscores")
    prepare(HERE / name)
