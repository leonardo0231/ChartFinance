import asyncio
import json
import shutil
from pathlib import Path

from ..pine_market import timeframe_spec
from .broker import TradeError, round_to_tick


SCRIPT = Path(__file__).resolve().parents[3] / "web" / "scripts" / "smart-zones-signals.mjs"


async def smart_zones(market, symbol, bars, parameters, instrument):
    node = shutil.which("node")
    if not node or not SCRIPT.is_file():
        raise TradeError("SMART_ZONES_UNAVAILABLE", "The Smart Zones calculation requires the project's Node dependencies.")
    bars = bars[-600:]
    period = 900
    end = bars[-1]["time"] + period
    higher = parameters.get("htfConfirm") or "60"
    unit, _, seconds = timeframe_spec(higher)
    fixed_cutoff = unit.isdecimal() or unit == "D"
    cutoff = end // seconds * seconds if fixed_cutoff else end
    window = end - bars[0]["time"]
    limit = min(5000, max(600, (window + seconds - 1) // seconds + 300)) if fixed_cutoff else 600
    secondary = await market.pine_bars(symbol, higher, cutoff, limit)
    candles = [{"openTime": row["time"] * 1000, "closeTime": (row["time"] + period) * 1000,
                **{key: row[key] for key in ("open", "high", "low", "close")},
                "volume": row["real_volume"] or row["tick_volume"]} for row in bars]
    request = {"symbol": symbol, "point": instrument["point"], "digits": instrument["digits"],
               "bars": candles, "higher": higher, "secondary": secondary["bars"], "parameters": parameters}
    process = await asyncio.create_subprocess_exec(node, "--max-old-space-size=256", str(SCRIPT), stdin=asyncio.subprocess.PIPE,
                                                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(json.dumps(request).encode()), 8)
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise
    if process.returncode:
        raise TradeError("SMART_ZONES_CALCULATION", f"Smart Zones calculation failed: {stderr.decode(errors='replace')[-300:].strip()}")
    return [{**entry, "sl": round_to_tick(entry["sl"], instrument["tick_size"]),
             "tp": round_to_tick(entry["tp"], instrument["tick_size"])} for entry in json.loads(stdout)]


async def price_action(research, source, bars, instrument):
    bars = bars[-600:]
    current = bars[-1]["time"]
    result = await research.evaluate_revision(source["revision_id"], bars, source["parameters"], signal_time=current)
    error = next((item for item in result.get("diagnostics", ()) if item["severity"] == "error"), None)
    if error:
        raise TradeError("PRICE_ACTION_CALCULATION", error["message"])
    plots = {plot["id"]: {point["time"]: point["value"] for point in plot["points"][-2:]}
             for plot in result["plots"]}

    for side, field in (("buy", "long_signal"), ("sell", "short_signal")):
        entry = plots.get(field, {}).get(current)
        if entry is None:
            continue
        suffix = "long" if side == "buy" else "short"
        if any(row.get("time") == current and row["id"] in {
                f"sl_{suffix}", f"be_{suffix}", f"tp2_{suffix}"} for row in result["visuals"]):
            continue
        zones = {row["id"]: row for row in result["visuals"] if row["kind"] == "zone" and row["start"] == row["end"] == current}
        if not {"risk", "reward"} <= zones.keys():
            raise TradeError("PRICE_ACTION_LEVELS", "The chart entry did not include a stop and target.")
        stop = zones["risk"]["bottom" if side == "buy" else "top"]
        target = zones["reward"]["top" if side == "buy" else "bottom"]
        zone = next((row for row in result["visuals"] if row["kind"] == "zone"
                     and row["id"] == side + "_zone" and row["end"] == current), None)
        if not zone or not zone["bottom"] <= entry <= zone["top"]:
            raise TradeError("PRICE_ACTION_ZONE", "No active retracement zone contains the simulated entry.")
        return [{"time": current, "side": side, "reference": entry,
                 "zone_low": zone["bottom"], "zone_high": zone["top"],
                 "sl": round_to_tick(stop, instrument["tick_size"]),
                 "tp": round_to_tick(target, instrument["tick_size"]), "reason": "Price Action Signals closed-candle entry"}]
    return []
