"""Read MetaQuotes Demo history only. Save one local archive per week outside the repo."""
from datetime import datetime, UTC, timedelta
from pathlib import Path
import os
import MetaTrader5 as mt5
import numpy as np

YEAR = int(os.environ.get("CF_REPLAY_YEAR", "2026"))
CACHE = Path(os.environ["LOCALAPPDATA"]) / "ChartFinanceMT5" / f"confluence-{YEAR}-v2"
START = datetime(YEAR, 6 if YEAR == 2025 else 1, 1, tzinfo=UTC)
END = datetime(2026, 12, 16, tzinfo=UTC) if YEAR == 2026 else datetime(YEAR + 1, 1, 1, tzinfo=UTC)


def capture():
    if not mt5.initialize(str(Path(os.environ["ProgramFiles"]) / "MetaTrader 5" / "terminal64.exe")):
        raise RuntimeError(mt5.last_error())
    try:
        account = mt5.account_info()
        if account is None or account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO or account.server != "MetaQuotes-Demo":
            raise RuntimeError("Requires MetaQuotes Demo history")
        info = mt5.symbol_info("XAUUSD")
        if (info.point, info.trade_tick_size, info.trade_contract_size) != (0.01, 0.01, 100):
            raise RuntimeError("XAUUSD contract differs from the replay settings")
        CACHE.mkdir(parents=True, exist_ok=True)
        rates = mt5.copy_rates_range("XAUUSD", mt5.TIMEFRAME_M15, START - timedelta(days=22), END)
        if rates is None or len(rates) < 601:
            raise RuntimeError(mt5.last_error())
        np.save(CACHE / "bars.npy", rates[rates["time"] < END.timestamp()])
        start = START
        while start < END:
            end = min(END, start + timedelta(days=7))
            ticks = mt5.copy_ticks_range("XAUUSD", start, end, mt5.COPY_TICKS_ALL)
            if ticks is None or not len(ticks):
                raise RuntimeError((start, mt5.last_error()))
            stop = np.searchsorted(ticks["time_msc"], int(end.timestamp()) * 1000)
            ticks = ticks[:stop]
            if np.any(np.diff(ticks["time_msc"]) < 0) or ticks["time_msc"][0] < start.timestamp() * 1000:
                raise ValueError("Unexpected tick ordering")
            np.savez(CACHE / f"{start:%Y%m%d}.npz", time=ticks["time_msc"], bid=ticks["bid"], ask=ticks["ask"])
            print(start.date(), len(ticks), flush=True)
            del ticks
            start = end
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    capture()
