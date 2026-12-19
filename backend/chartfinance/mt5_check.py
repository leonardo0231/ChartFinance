"""Read UTC candle data from the Demo terminal selected by the user."""
import argparse
import csv
import sys
from datetime import datetime, timezone
from pathlib import Path


def main():
    args = argparse.ArgumentParser()
    args.add_argument("terminal", type=Path)
    args.add_argument("symbol")
    cfg = args.parse_args()
    try:
        import MetaTrader5 as mt5
    except ImportError as exc:
        raise SystemExit("MetaTrader5 is unavailable in the project's Python environment.") from exc

    if not mt5.initialize(str(cfg.terminal.resolve(strict=True)), timeout=10_000):
        raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")
    try:
        terminal, account = mt5.terminal_info(), mt5.account_info()
        if not terminal or not terminal.connected or not account:
            raise SystemExit("Connect the specified terminal to the expected Demo account.")
        if account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
            raise SystemExit("This check requires a Demo account.")
        if not mt5.symbol_select(cfg.symbol, True):
            raise SystemExit(f"Select the exact broker symbol: {mt5.last_error()}")
        bars = mt5.copy_rates_from_pos(cfg.symbol, mt5.TIMEFRAME_M1, 1, 20)
        instrument = mt5.symbol_info(cfg.symbol)
        print(f"MT5 build {terminal.build}, binding {mt5.__version__}, "
              f"symbol {cfg.symbol}, terminal Max bars {terminal.maxbars}", file=sys.stderr)
        if bars is None or len(bars) < 20 or instrument is None:
            raise SystemExit("The terminal returned fewer than 20 closed M1 bars or lacks symbol details.")
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(("open_time_utc", "open", "high", "low", "close", "tick_volume"))
        for row in sorted(bars, key=lambda item: item["time"]):
            writer.writerow([
                datetime.fromtimestamp(int(row["time"]), tz=timezone.utc).isoformat(),
                *(format(row[name], f".{instrument.digits}f") for name in ("open", "high", "low", "close")),
                int(row["tick_volume"]),
            ])
        print("Compare the 20 timestamp and OHLC rows with the terminal export for the same timeframe.", file=sys.stderr)
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()

