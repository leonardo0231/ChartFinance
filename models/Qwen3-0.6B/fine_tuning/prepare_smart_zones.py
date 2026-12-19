"""Replay the attached Smart Zones Pine indicator at closed M15 anchors."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
from tempfile import mkdtemp

from prepare_dataset import HERE, PROJECT, digest, epoch, example, jsonl, partition, read_json, utc, write_json, write_jsonl

RUNNER = HERE / "smart_zones_replay.mjs"
INDICATOR = PROJECT / "examples" / "XAUUSD Pro v3.0 - Smart Zones.pine"
PRODUCTION = PROJECT / "web" / "scripts" / "smart-zones-signals.mjs"
SOURCE_TRANSFORM = PROJECT / "examples" / "pine-sources.mjs"
PINE_TS = PROJECT / "web" / "node_modules" / "pinets" / "dist" / "pinets.min.es.js"
PROMPT = (
    "Interpret the closed-bar Smart Zones snapshot. Return only JSON with support, resistance, "
    "atr, chart_trend, higher_timeframe_trend, and has_confirmed_indicator_alert. Each zone is "
    "null if its center is zero or unavailable. Otherwise give its center, lower, upper, and strength "
    "unchanged. Trends: 1 is rising, -1 is falling, and 0 is neutral. Use null for unavailable values. "
    "The alert describes the indicator state, not broker execution."
)


def to_kline(row, seconds):
    return {
        "openTime": row["time"] * 1000, "closeTime": (row["time"] + seconds) * 1000,
        **{key: row[key] for key in ("open", "high", "low", "close")},
        "volume": row["real_volume"] or row["tick_volume"],
    }


def request_at(primary, secondary, index, specs):
    row = primary[index]
    cutoff = row["time"] + 900
    closed_h1 = [bar for bar in secondary if bar["time"] + 3600 <= cutoff]
    if not closed_h1 or closed_h1[-1]["time"] + 3600 != cutoff:
        return None
    return {
        "symbol": "XAUUSD", "point": specs["point"], "digits": specs["digits"], "parameters": {},
        "bars": [to_kline(bar, 900) for bar in primary[index - 599:index + 1]], "higher": "60",
        "secondary": [to_kline(bar, 3600) for bar in closed_h1[-600:]],
    }


def process_batch(jobs):
    if not jobs:
        return []
    process = subprocess.run(
        ["node", "--max-old-space-size=640", str(RUNNER)], input=json.dumps(jobs),
        capture_output=True, encoding="utf-8", cwd=HERE.parent, timeout=480, check=True,
    )
    results = [json.loads(line) for line in process.stdout.splitlines()]
    if [row["id"] for row in results] != [job["id"] for job in jobs]:
        raise ValueError("Smart Zones output did not reconcile to requested anchors")
    print(f"Smart Zones worker returned {len(results)} closed-bar snapshots.", flush=True)
    return results


def zone(plots, key):
    center = plots[key]
    if center is None or center == 0:
        return None
    floor, ceiling = plots[f"{key}Bot"], plots[f"{key}Top"]
    if floor is None or ceiling is None or not 0 < floor <= center <= ceiling:
        raise ValueError(f"Invalid {key} zone bounds")
    return {"center": center, "lower": floor, "upper": ceiling, "strength": plots[f"{key}Str"]}


def explain(plots, signals):
    trend = {-1: "falling", 0: "neutral", 1: "rising", None: None}
    return {
        "support": zone(plots, "NearSup"), "resistance": zone(plots, "NearRes"), "atr": plots["ATR"],
        "chart_trend": trend[plots["Trend"]], "higher_timeframe_trend": trend[plots["HTFTrend"]],
        "has_confirmed_indicator_alert": bool(signals),
    }


def replay(source, target):
    if target.exists():
        raise FileExistsError(f"Existing Smart Zones output: {target}")
    primary = list(jsonl(source / "normalized" / "XAUUSD_M15.jsonl"))
    secondary = list(jsonl(source / "normalized" / "XAUUSD_H1.jsonl"))
    specs = read_json(HERE / "raw" / "source_metadata" / "instrument_specs.json")["instrument_specs"]["XAUUSD"]
    jobs = []
    candle_matches = {}
    coverage = Counter()
    for index, candle in enumerate(primary):
        cutoff = candle["time"] + 900
        split = partition(cutoff)
        if not split or cutoff % 86400 not in (8 * 3600, 16 * 3600):
            continue
        coverage["scheduled_closed_candidates"] += 1
        request = request_at(primary, secondary, index, specs) if index >= 599 else None
        if request is None:
            coverage["insufficient_closed_context"] += 1
            continue
        job_id = f"XAUUSD-M15-{cutoff}"
        jobs.append({"id": job_id, "request": request})
        candle_matches[job_id] = (candle, split, cutoff)
    print(f"Replaying {len(jobs)} Smart Zones anchors using two local workers.", flush=True)
    with ThreadPoolExecutor(2) as pool:
        results = [result for batch in pool.map(process_batch, (jobs[::2], jobs[1::2])) for result in batch]

    exports, signals, failed = [], [], []
    datasets = {split: [] for split in ("train", "validation", "test")}
    for result in sorted(results, key=lambda row: row["id"]):
        job_id = result["id"]
        candle, split, cutoff = candle_matches[job_id]
        if "error" in result:
            failed.append({"id": job_id, "error": result["error"]})
            continue
        if result["openTime"] != candle["time"] * 1000:
            raise ValueError(f"Smart Zones anchor timestamp mismatch: {job_id}")
        plots, alerts = result["plots"], result["signals"]
        if any(alert["time"] != candle["time"] for alert in alerts):
            raise ValueError(f"Smart Zones output contains an alert for another bar: {job_id}")
        answer = explain(plots, alerts)
        prompt = {
            "symbol": "XAUUSD", "timeframe": "M15", "higher_timeframe": "H1", "indicator": "Smart Zones",
            "as_of_utc": utc(cutoff), "completed_close": candle["close"], "indicator_plots": plots,
            "confirmed_alert_sides": [alert["side"] for alert in alerts],
        }
        meta = {"id": job_id + "-smart-zones", "anchor_id": job_id, "split": split, "symbol": "XAUUSD",
                "timeframe": "M15", "cutoff_utc": utc(cutoff), "target_origin": "normalized indicator plots"}
        exports.append({**meta, **prompt, "analysis": answer, "pine_ts": result["pine_ts"]})
        datasets[split].append(example(PROMPT, prompt, answer, meta))
        for alert in alerts:
            signals.append({**alert, "symbol": "XAUUSD", "timeframe": "M15", "available_at_utc": utc(cutoff),
                            "signal_origin": "offline PineTS replay", "broker_execution": False})
    if any(not rows for rows in datasets.values()):
        raise ValueError("The Smart Zones replay did not populate each chronological split")

    reference_job = next(job for job in jobs if job["id"] == exports[0]["anchor_id"])
    parity = subprocess.run(
        ["node", "--max-old-space-size=256", str(PRODUCTION)], input=json.dumps(reference_job["request"]),
        capture_output=True, encoding="utf-8", cwd=HERE.parent, timeout=30, check=True,
    )
    reference_result = next(row for row in results if row["id"] == reference_job["id"])
    if json.loads(parity.stdout) != reference_result["signals"]:
        raise ValueError("Smart Zones alerts differ from the production runner on the parity sample")

    stage = Path(mkdtemp(prefix="smart-zones-stage-", dir=HERE))
    for split, rows in datasets.items():
        write_jsonl(stage / f"{split}.jsonl", rows)
    write_jsonl(stage / "observations.jsonl", exports)
    write_jsonl(stage / "indicator_alerts.jsonl", signals)
    write_json(stage / "manifest.json", {
        "schema_version": 1,
        "task": "Describe closed-bar Smart Zones plot outputs",
        "input_manifest_sha256": digest(source / "manifest.json"),
        "readiness": "Closed-bar offline replay, rule-generated labels. No historical alert receipt or human review.",
        "selection": "08:00 or 16:00 UTC on eligible XAUUSD M15 decision bars with confirmed native H1 context",
        "replay_contract": "Per-anchor prefix, latest 600 M15 bars, up to 600 completed H1 bars, saved attachment defaults",
        "source_sha256": {path.name: digest(path) for path in (INDICATOR, PRODUCTION, SOURCE_TRANSFORM, PINE_TS, RUNNER, Path(__file__))},
        "complete_prefix_replays": len(exports),
        "production_alert_parity_tested_anchors": 1,
        "production_alert_parity_sample_signal_count": len(reference_result["signals"]),
        "pine_ts": exports[0]["pine_ts"],
        "coverage": dict(coverage),
        "replay_failures": failed,
        "alert_count": len(signals),
        "splits": {split: {"rows": len(rows), "first_decision_utc": rows[0]["metadata"]["cutoff_utc"],
                           "last_decision_utc": rows[-1]["metadata"]["cutoff_utc"]} for split, rows in datasets.items()},
        "artifact_sha256": {path.name: digest(path) for path in sorted(stage.glob("*.jsonl"))},
    })
    stage.rename(target)
    print(f"Published {len(exports)} Smart Zones snapshots, {len(signals)} confirmed alerts, {len(failed)} failures.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-name", default="smart_zones_v1")
    name = parser.parse_args().output_name
    if not name.isascii() or not name.replace("_", "").isalnum():
        parser.error("Use a new directory name made of letters, digits and underscores")
    replay(HERE / "dataset_v1", HERE / name)
