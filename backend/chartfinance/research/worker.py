"""Single-request child process. Owner-authored Python runs with the user's privileges."""

import contextlib
import hashlib
import json
import os
from pathlib import Path
import sys

# The parent starts this file directly with isolated mode and a clean environment.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from chartfinance.research.limits import limit_worker
from chartfinance.research.program import MAX_INPUT_BYTES, MAX_OUTPUT_BYTES, Program, diagnostics
from chartfinance.research.simulator import backtest

def evaluate(program, request):
    bars = request["bars"]
    signal_time = request.get("signal_time")
    emit_from = request.get("emit_from")
    first_closed = last_closed = None
    signals = []
    for bar in bars:
        capture = (signal_time is None or signal_time == bar["time"]) and (
            emit_from is None or bar["time"] >= emit_from
        )
        portfolio = (request.get("portfolio") or {}) if capture else {}
        signals.extend(program.bar(bar, portfolio, capture))
        if bar.get("is_closed", True):
            if first_closed is None:
                first_closed = bar["time"]
            last_closed = bar["time"]
        if len(signals) > 30_000:
            raise ValueError("The evaluation exceeded its 30,000-signal output limit")
    return {
        "plots": list(program.plots.values()),
        "markers": program.markers,
        "visuals": program.visuals,
        "signals": signals,
        "provisional": bool(bars and not bars[-1].get("is_closed", True)),
        **({"research": {
            "records": program.records,
            "market": request.get("market"),
            "parameters": dict(program.parameters),
            "snapshot_id": request.get("snapshot_id"),
            "first_closed_bar": first_closed,
            "last_closed_bar": last_closed,
            "emit_from": emit_from,
        }} if program.records and request.get("include_records", True) else {}),
    }


def run(request, announce):
    program = Program(request["source"], request.get("kind"), request.get("parameters"),
                      market=request.get("market"))
    expected = request.get("expected_dependencies")
    if expected and program.manifest["dependencies"] != expected:
        raise ValueError("A pinned dependency changed since the revision was saved")
    operation = request["operation"]
    if operation == "validate":
        result = {}
    elif operation == "backtest":
        result = backtest(program, request["bars"], request["ticks"], request["snapshot"],
                          request["settings"], announce)
    else:
        result = evaluate(program, request)
    return {
        **result, "manifest": program.manifest, "diagnostics": [],
        "source_hash": hashlib.sha256(request["source"].encode("utf-8")).hexdigest(),
    }


def main():
    try:
        limit_worker()
        payload = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        if len(payload) > MAX_INPUT_BYTES:
            raise ValueError("Calculation input exceeds its size limit")
        request = json.loads(payload)
        del payload
        progress_output = sys.stderr

        def announce(value):
            print(value, file=progress_output, flush=True)

        with open(os.devnull, "w", encoding="utf-8") as discard:
            with contextlib.redirect_stdout(discard), contextlib.redirect_stderr(discard):
                result = run(request, announce)
        encoded = json.dumps(result, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > MAX_OUTPUT_BYTES:
            raise ValueError("Calculation output exceeds its size limit")
    except (Exception, SystemExit) as exc:
        encoded = json.dumps({
            "diagnostics": diagnostics(exc), "manifest": None,
        }, separators=(",", ":")).encode("utf-8")
    sys.stdout.buffer.write(encoded)


if __name__ == "__main__":
    main()
