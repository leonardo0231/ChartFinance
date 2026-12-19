"""Audit source lineage, cutoff boundaries, split isolation and replay stability."""
from collections import Counter, defaultdict
import json

from prepare_dataset import (
    HERE, INSTRUCTIONS, META, PROJECT, RAW, ReplayMarket, compact, digest, epoch,
    jsonl, load_bars, make_brief, markov_replay, partition, price_action, read_json,
    render_sections, write_json,
)
import asyncio

CORE = HERE / "dataset_v1"
SMART = HERE / "smart_zones_v1"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_hashes(root, manifest):
    for name, expected in manifest["artifact_sha256"].items():
        require(digest(root / name) == expected, f"Artifact SHA-256 mismatch: {name}")


def check_market_brief(prompt, response, metadata, lookup, rendered):
    require(prompt["as_of_utc"] == metadata["cutoff_utc"] and prompt["source"] == "mt5",
            "Market brief source/cutoff mismatch")
    require(prompt["report_language"] == metadata["language"], "Prompt language mismatch")
    pair = (prompt["instrument"], prompt["timeframe"])
    bar = lookup[pair][prompt["latest_closed_bar_time"]]
    require(bar["available_at"] == metadata["cutoff_utc"] and bar["close"] == prompt["latest_close"],
            "Market brief differs from its source bar")
    require(isinstance(response, dict) and set(response) == {"evidence_ids"}, "Unexpected market brief answer")
    eligible = {item["id"] for item in prompt["evidence"] if item["status"] in ("estimated", "observed")}
    require(all(key in eligible for key in response["evidence_ids"]), "Answer selected an unavailable input")
    require(render_sections(prompt, compact(response)) == rendered[metadata["id"]], "Report renderer parity")
    cutoff = epoch(metadata["cutoff_utc"])
    for item in prompt["evidence"]:
        for field in ("as_of_utc", "close_time_utc"):
            if field in item:
                require(epoch(item[field]) <= cutoff, "Indicator evidence newer than its decision")
    for frame in ("chart", "higher_timeframe"):
        context = prompt["market_state"][frame]
        stamp = context.get("latest_close_time_utc") if context else None
        if stamp:
            require(epoch(stamp) <= cutoff, "Market context includes a forming candle")


def check_price_action(prompt, response, metadata, lookup):
    require(prompt["available_at_utc"] == metadata["cutoff_utc"], "Incorrect Price Action decision clock")
    bar = lookup[(prompt["symbol"], prompt["timeframe"])][epoch(prompt["bar_open_utc"])]
    require(bar["available_at"] == metadata["cutoff_utc"], "Incorrect Price Action source bar")
    require(all(bar[key] == value for key, value in prompt["completed_bar"].items()), "Price Action OHLC mismatch")
    mapping = {"buy_limit_armed": ("limit_armed", "buy"), "sell_limit_armed": ("limit_armed", "sell"),
               "long_signal": ("simulated_entry", "buy"), "short_signal": ("simulated_entry", "sell")}
    require((response["signal_state"], response["side"]) == mapping[prompt["event"]]
            and response["reference_price"] == prompt["indicator_reference_price"]
            and response["broker_execution"] is False, "Alert answer mismatch")


def check_smart(prompt, response, metadata, lookup):
    require(prompt["as_of_utc"] == metadata["cutoff_utc"], "Incorrect Smart Zones decision clock")
    cutoff = epoch(metadata["cutoff_utc"])
    bar = lookup[("XAUUSD", "M15")][cutoff - 900]
    higher = lookup[("XAUUSD", "H1")][cutoff - 3600]
    require(bar["close"] == prompt["completed_close"] and higher["available_at"] == metadata["cutoff_utc"],
            "Smart Zones phase has unavailable source context")
    from prepare_smart_zones import explain
    require(response == explain(prompt["indicator_plots"], prompt["confirmed_alert_sides"]),
            "Smart Zones normalized answer mismatch")


async def brief_stability(bars, specs, sources, connection_key):
    pair = ("XAUUSD", "M5")
    closed = bars[pair]
    index = next(i for i, row in enumerate(closed[2300:], start=2300) if (row["time"] + 300) % 3600 == 1800)
    candle = closed[index]
    cutoff = candle["time"] + 300
    original = ReplayMarket(bars, cutoff, connection_key)
    revised_future = {}
    for key, rows in bars.items():
        revised_future[key] = [
            {**row, "high": row["high"] * 10, "close": row["high"] * 10}
            if epoch(row["available_at"]) > cutoff else row
            for row in rows
        ]
    changed = ReplayMarket(revised_future, cutoff, connection_key)

    async def build(market):
        zones, trend = markov_replay(market.history[pair], market.times[pair], index, *pair,
                                     sources, specs, connection_key)
        return await make_brief(market, *pair, candle, zones, trend, "English")

    require(await build(original) == await build(changed), "Future OHLCV perturbation changed a past brief")
    for frame in ("M5", "M15", "H1"):
        result = await changed.bars(pair[0], frame, end=cutoff + 3600, limit=21)
        require(all(epoch(row["available_at"]) <= cutoff for row in result["bars"]), "Causal feed returned future data")
    return cutoff


def verify():
    core = read_json(CORE / "manifest.json")
    smart = read_json(SMART / "manifest.json")
    check_hashes(CORE, core)
    check_hashes(SMART, smart)
    require(digest(CORE / "manifest.json") == smart["input_manifest_sha256"], "Smart Zones input manifest mismatch")
    require(digest(RAW / "manifest.json") == core["source_manifest_sha256"], "MT5 capture manifest mismatch")
    for name, expected in core["metadata_hashes"].items():
        require(digest(META / name) == expected, f"Supplemental source mismatch: {name}")
    capture, bars, coverage, _ = load_bars(RAW)
    lookup = {pair: {row["time"]: row for row in rows} for pair, rows in bars.items()}
    for feed, stats in coverage.items():
        require(stats["raw"] == stats["accepted"] + stats["excluded_invalid"] + stats["excluded_duplicate"]
                + stats["excluded_outside_closed_window"], f"Raw-to-normalized waterfall: {feed}")
    for key, rows in bars.items():
        require(list(jsonl(CORE / "normalized" / ("_".join(key) + ".jsonl"))) == rows,
                f"Published normalized data differs from the raw replay: {key}")

    rendered = {row["id"]: row["sections"] for row in jsonl(CORE / "rendered_market_briefs.jsonl")}
    assignments, labels_by_anchor = {}, defaultdict(dict)
    seen, counts, measured, unique_hashes = set(), {}, Counter(), set()
    for task, root in (("market_brief_sft", CORE / "market_brief_sft"),
                       ("price_action_sft", CORE / "price_action_sft"), ("smart_zones_sft", SMART)):
        counts[task] = {}
        for split in ("train", "validation", "test"):
            samples = list(jsonl(root / f"{split}.jsonl"))
            manifest_entries = smart["splits"] if task == "smart_zones_sft" else core["splits"][task]
            require(len(samples) == manifest_entries[split]["rows"] > 0, "Empty or miscounted split")
            counts[task][split] = len(samples)
            times = [row["metadata"]["cutoff_utc"] for row in samples]
            require(times == sorted(times), "Training examples are out of chronological order")
            for row in samples:
                metadata = row["metadata"]
                anchor, cutoff = metadata["anchor_id"], metadata["cutoff_utc"]
                day_partition = epoch(cutoff) // 86400
                require(metadata["split"] == split == partition(epoch(cutoff)), "Split/date mismatch")
                require(assignments.setdefault(("anchor", anchor), split) == split
                        and assignments.setdefault(("day", day_partition), split) == split, "Decision crossover")
                require(metadata["id"] not in seen, "Duplicate sample ID")
                seen.add(metadata["id"])
                require([message["role"] for message in row["prompt"]] == ["system", "user"]
                        and [message["role"] for message in row["completion"]] == ["assistant"], "Wrong message roles")
                key = compact([row["prompt"], row["completion"]])
                require(key not in unique_hashes, "Duplicate conversation payload")
                unique_hashes.add(key)
                prompt = json.loads(row["prompt"][1]["content"])
                response = json.loads(row["completion"][0]["content"])
                if task == "market_brief_sft":
                    require(row["prompt"][0]["content"] == INSTRUCTIONS, "Market brief prompt drift")
                    check_market_brief(prompt, response, metadata, lookup, rendered)
                    labels_by_anchor[anchor][metadata["language"]] = response
                    for evidence in prompt["evidence"]:
                        if evidence["status"] == "estimated":
                            measured[evidence["id"]] += 1
                elif task == "price_action_sft":
                    check_price_action(prompt, response, metadata, lookup)
                else:
                    check_smart(prompt, response, metadata, lookup)
    require(len(rendered) == sum(counts["market_brief_sft"].values()), "Market report row count mismatch")
    for pair in labels_by_anchor.values():
        require(set(pair) == {"English", "Persian"} and pair["English"] == pair["Persian"], "Bilingual target mismatch")
    require(measured["markov_zone"] > 0 and measured["markov_trend"] > 0, "Markov evidence missing from corpus")

    recorded = list(jsonl(CORE / "recorded_signals_reference.jsonl"))
    require(all(row["matched_closed_bar_in_capture"] and row["timing_respects_close"] for row in recorded),
            "Recorded signals fail to align with closed candles")
    specs = read_json(META / "instrument_specs.json")["instrument_specs"]
    sources = {name: (PROJECT / "examples" / f"{name}.py").read_text(encoding="utf-8")
               for name in ("markov-zones", "markov-trend-channel", "pa-signals")}
    connection_key = f"mt5:{capture['account_mode']}:{capture['server']}"
    cutoff = asyncio.run(brief_stability(bars, specs, sources, connection_key))
    price_rows = bars[("XAUUSD", "M15")]
    expected_signals = list(jsonl(CORE / "price_action_replay.jsonl"))
    require(list(price_action(price_rows, sources, specs, connection_key)) == expected_signals, "Price Action rerun mismatch")
    half = len(price_rows) // 2
    earlier = list(price_action(price_rows[:half], sources, specs, connection_key))
    require(earlier == [row for row in expected_signals
                        if epoch(row["available_at_utc"]) <= price_rows[half - 1]["time"] + 900], "Price Action future leakage")

    audit = {
        "status": "passed structural and retrospective replay checks",
        "verified_source_candles": sum(len(rows) for rows in bars.values()),
        "recorded_signals_matched_to_closed_source_bars": len(recorded),
        "examples_by_split": counts,
        "unique_brief_anchors": len(labels_by_anchor),
        "brief_examples_with_estimated_markov_metrics": dict(measured),
        "future_price_perturbation_checked_at_utc_epoch": cutoff,
        "price_action_deterministic_full_and_prefix_replay": True,
        "smart_zones_engine_alert_parity_anchors": smart["production_alert_parity_tested_anchors"],
        "core_manifest_sha256": digest(CORE / "manifest.json"),
        "smart_zones_manifest_sha256": digest(SMART / "manifest.json"),
    }
    write_json(HERE / "verification.json", audit)
    print(compact(audit), flush=True)


if __name__ == "__main__":
    verify()
