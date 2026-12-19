"""Capture non-account instrument specs and the recorded workspace signal fields."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile

from collect_mt5 import FRAMES, HERE, OFFSET_SECONDS, SYMBOLS, connection, json_line, mt5

RAW = HERE / "raw" / "mt5_20261102_20261203T230000Z"


def verified_export(terminal_path, workspace, target):
    manifest = json.loads((RAW / "manifest.json").read_text(encoding="utf-8"))
    if target.exists():
        supplemental = json.loads((target / "instrument_specs.json").read_text(encoding="utf-8"))
        if supplemental["server"] != manifest["server"]:
            raise ValueError("Instrument and candle capture servers differ")
        print(f"Existing supplemental capture: {target}", flush=True)
        return

    if not mt5.initialize(str(terminal_path), timeout=7000):
        raise RuntimeError(f"Cannot attach to running terminal; MT5 error {mt5.last_error()[0]}")
    try:
        _, session = connection()
        if session[1] != manifest["server"]:
            raise RuntimeError("Instrument metadata must come from the candle capture server")
        specs = {}
        for symbol in SYMBOLS:
            info = mt5.symbol_info(symbol)
            if info is None:
                raise RuntimeError(f"Missing instrument specifications: {symbol}")
            specs[symbol] = {
                "point": info.point, "tick_size": info.trade_tick_size, "contract_size": info.trade_contract_size,
                "volume_min": info.volume_min, "volume_max": info.volume_max, "volume_step": info.volume_step,
                "currency_base": info.currency_base, "currency_profit": info.currency_profit,
                "chart_mode": info.chart_mode, "digits": info.digits,
            }
        if connection()[1] != session:
            raise RuntimeError("MT5 session changed during instrument read")
    finally:
        mt5.shutdown()
    retrieved = datetime.now(timezone.utc).isoformat()

    events = []
    revisions = {}
    uri = workspace.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        rows = db.execute("""
            SELECT e.symbol, e.timeframe, e.bar_time, e.side, e.reason, e.disposition,
                   e.created_at, e.source, r.id AS revision_id, r.sha256, r.number, s.title, s.kind
            FROM signal_event e
            JOIN script_revision r ON r.id=e.revision_id
            JOIN script s ON s.id=r.script_id
            WHERE e.symbol IN ('XAUUSD', 'EURUSD') AND e.timeframe IN ('M5', 'M15')
            ORDER BY e.created_at, e.bar_time, e.side
        """)
        for row in rows:
            event = dict(row)
            event["raw_broker_bar_open"] = event.pop("bar_time")
            nominal = event["raw_broker_bar_open"] - OFFSET_SECONDS + FRAMES[event["timeframe"]]
            event["nominal_bar_close_utc"] = datetime.fromtimestamp(nominal, timezone.utc).isoformat()
            event["persisted_at_utc"] = datetime.fromtimestamp(event.pop("created_at"), timezone.utc).isoformat()
            event["timing_delay_seconds"] = int(datetime.fromisoformat(event["persisted_at_utc"]).timestamp()) - nominal
            events.append(event)
            revisions[row["revision_id"]] = {"sha256": row["sha256"], "number": row["number"], "title": row["title"]}
        db.rollback()

    stage = Path(tempfile.mkdtemp(prefix="metadata-stage-", dir=target.parent))
    (stage / "instrument_specs.json").write_text(json.dumps({
        "server": session[1], "retrieved_at_utc": retrieved, "instrument_specs": specs,
        "historical_terms": "Instrument properties observed at retrieval. No historical contract-property ledger.",
    }, indent=2) + "\n", encoding="utf-8")
    (stage / "recorded_signals.jsonl").write_text("".join(json_line(row) + "\n" for row in events), encoding="utf-8")
    (stage / "recorded_signals_manifest.json").write_text(json.dumps({
        "source": "ChartFinance workspace SQLite signal_event and script revision metadata",
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "namespace_filter": "XAUUSD/EURUSD and M5/M15 across the local workspace; no login, account key, JSON payload or broker fills exported",
        "clock_policy": "Nominal UTC close uses the configured +7200-second broker clock offset; persistence uses the original UTC created_at",
        "rows": len(events), "revisions": revisions,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stage.rename(target)
    print(f"Captured specifications for {len(specs)} instruments and {len(events)} recorded signal rows.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terminal", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    args = parser.parse_args()
    verified_export(args.terminal, args.workspace, HERE / "raw" / "source_metadata")
