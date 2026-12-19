"""Freeze a bounded, read-only MT5 candle capture for ChartFinance SFT."""
import argparse
from datetime import datetime, timedelta, timezone
from hashlib import file_digest
import json
from pathlib import Path
import tempfile
from time import sleep

import MetaTrader5 as mt5

HERE = Path(__file__).resolve().parent
START = datetime(2026, 11, 2, tzinfo=timezone.utc)
END = datetime(2026, 12, 3, 23, tzinfo=timezone.utc)
OFFSET_SECONDS = 7200
SYMBOLS = ("XAUUSD", "EURUSD")
FRAMES = {"M5": 300, "M15": 900, "H1": 3600}
FIELDS = ("time", "open", "high", "low", "close", "tick_volume", "spread", "real_volume")


def json_line(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def connection():
    terminal = mt5.terminal_info()
    account = mt5.account_info() if terminal and terminal.connected else None
    if account is None:
        raise RuntimeError("The existing MT5 session is disconnected")
    return terminal, (account.login, account.server, account.trade_mode)


def fetch_bars(symbol, frame):
    shift = timedelta(seconds=OFFSET_SECONDS)
    for attempt in range(4):
        rows = mt5.copy_rates_range(
            symbol, getattr(mt5, f"TIMEFRAME_{frame}"),
            START + shift, END + shift - timedelta(seconds=1),
        )
        if rows is not None and len(rows):
            if tuple(rows.dtype.names or ()) != FIELDS:
                raise RuntimeError(f"MT5 returned an unexpected bar schema for {symbol} {frame}")
            return rows
        error_code = mt5.last_error()[0]
        if attempt < 3:
            sleep(2 ** attempt)
    raise RuntimeError(f"No bars for {symbol} {frame}; MT5 error {error_code}")


def capture(terminal_path):
    raw = HERE / "raw"
    raw.mkdir(exist_ok=True)
    target = raw / "mt5_20261102_20261203T230000Z"
    if target.exists():
        manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
        for item in manifest["feeds"]:
            if sha256(target / item["file"]) != item["sha256"]:
                raise ValueError(f"Existing capture hash mismatch: {item['file']}")
        print(f"Existing capture verified: {target}", flush=True)
        return
    if not mt5.initialize(str(terminal_path), timeout=7000):
        raise RuntimeError(f"Could not attach to the open MT5 terminal; error {mt5.last_error()[0]}")
    try:
        terminal, identity = connection()
        offset_checks = {}
        for symbol in SYMBOLS:
            tick = mt5.symbol_info_tick(symbol)
            if tick is None:
                raise RuntimeError(f"Missing broker clock sample for {symbol}")
            difference = tick.time_msc / 1000 - datetime.now(timezone.utc).timestamp()
            if abs(difference - OFFSET_SECONDS) > 180:
                raise RuntimeError(f"Broker tick clock does not confirm the configured offset for {symbol}")
            offset_checks[symbol] = round(difference, 3)

        stage = Path(tempfile.mkdtemp(prefix="mt5-stage-", dir=raw))
        manifest = {
            "schema_version": 1,
            "provider": "MetaTrader 5",
            "platform_version": mt5.version(),
            "python_api_version": mt5.__version__,
            "server": identity[1],
            "account_mode": {0: "demo", 1: "contest", 2: "live"}.get(identity[2], "unknown"),
            "max_bars_in_terminal": terminal.maxbars,
            "requested_start_utc_inclusive": START.isoformat(),
            "decision_cutoff_utc_inclusive": END.isoformat(),
            "raw_timestamp_semantics": "Broker server-clock open time encoded as epoch seconds",
            "normalized_time_policy": "Subtract 7200 seconds, then use aware UTC bar open and nominal open+period close",
            "configured_server_offset_seconds": OFFSET_SECONDS,
            "observed_tick_clock_minus_utc_seconds_at_acquisition": offset_checks,
            "historical_vintage": "Current broker history, retrieved after the decisions. No historical publication or revision tape.",
            "feeds": [],
        }

        for symbol in SYMBOLS:
            info = mt5.symbol_info(symbol)
            if info is None:
                raise RuntimeError(f"Broker has no instrument named {symbol}")
            for frame, seconds in FRAMES.items():
                if connection()[1] != identity:
                    raise RuntimeError("MT5 session changed during capture")
                rows = fetch_bars(symbol, frame)
                if connection()[1] != identity:
                    raise RuntimeError("MT5 session changed during capture")
                filename = f"{symbol}_{frame}.jsonl"
                path = stage / filename
                with path.open("w", encoding="utf-8", newline="\n") as stream:
                    for row in rows:
                        stream.write(json_line({key: row[key].item() for key in FIELDS}) + "\n")
                manifest["feeds"].append({
                    "file": filename, "symbol": symbol, "timeframe": frame, "period_seconds": seconds,
                    "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                    "rows": len(rows), "first_raw_open": int(rows[0]["time"]),
                    "last_raw_open": int(rows[-1]["time"]), "sha256": sha256(path),
                    "instrument": {
                        "path": info.path, "description": info.description,
                        "base_currency": info.currency_base, "quote_currency": info.currency_profit,
                        "digits": info.digits, "point": info.point,
                        "trade_tick_size": info.trade_tick_size, "chart_mode": info.chart_mode,
                        "price_basis": {0: "bid", 1: "last"}.get(info.chart_mode, "unknown"),
                        "tick_volume_unit": "broker tick count", "spread_unit": "symbol points",
                    },
                })
                print(f"{filename}: {len(rows):,} bars", flush=True)
        (stage / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        stage.rename(target)
        print(f"Published {target}", flush=True)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terminal", type=Path, required=True, help="Path to the already running MT5 terminal")
    capture(parser.parse_args().terminal)
