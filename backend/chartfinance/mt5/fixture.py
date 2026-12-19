from math import sin, sqrt
from time import time

from .adapter import PERIODS, MarketError


INSTRUMENTS = {
    "EURUSD": (1.08432, 5, "Euro / US Dollar", "Forex", 100000, 12),
    "GBPUSD": (1.26792, 5, "British Pound / US Dollar", "Forex", 100000, 17),
    "USDJPY": (149.285, 3, "US Dollar / Japanese Yen", "Forex", 100000, 13),
    "XAUUSD": (2673.92, 2, "Gold / US Dollar", "Metals", 100, 26),
}
HISTORY_LIMIT = 30_000


def _noise(index):
    index = (index ^ (index >> 16)) * 0x45D9F3B & 0xFFFFFFFF
    index = (index ^ (index >> 16)) * 0x45D9F3B & 0xFFFFFFFF
    return (index ^ (index >> 16)) / 0xFFFFFFFF


class FixtureSource:
    """Synthetic 24/7 data keyed by absolute UTC time for repeatable snapshots."""

    def __init__(self, clock=time):
        self.clock = clock

    def symbols(self):
        return [{
            "symbol": symbol, "description": description, "group": group, "digits": digits,
            "point": 10 ** -digits, "tick_size": 10 ** -digits, "contract_size": contract,
            "volume_min": 0.01, "volume_max": 100.0, "volume_step": 0.01,
            "currency_base": symbol[:3], "currency_profit": symbol[3:], "currency_margin": symbol[:3],
            "chart_mode": 0,
            "execution_mode": 2, "filling_mode": 3, "trade_mode": 4, "stops_level": 10,
            "freeze_level": 0, "visible": True,
        } for symbol, (_, digits, description, group, contract, _) in INSTRUMENTS.items()]

    def __instrument(self, symbol):
        try:
            base, digits, _, _, _, spread = INSTRUMENTS[symbol]
        except KeyError as error:
            raise MarketError("unknown_symbol", "Choose an instrument available in the fixture feed.") from error
        shift = sum((i + 1) * ord(char) for i, char in enumerate(symbol))
        return base, digits, spread, shift

    @staticmethod
    def _price(base, shift, stamp):
        t = stamp - 1_700_000_000
        return base * (
            1 + 0.00045 * sin(t / 1110 + shift) + 0.00068 * sin(t / 4270 + shift)
            + 0.0013 * sin(t / 15940 + shift / 2) + 0.004 * sin(t / 165140 + shift / 7)
            + 0.01 * sin(t / 2210000 + shift / 19) + 0.00025 * (_noise(int(stamp // 60) + shift) - 0.5)
        )

    def bar(self, symbol, timeframe, stamp, now, *, period=None):
        base, digits, spread, shift = self.__instrument(symbol)
        period = PERIODS[timeframe] if period is None else period
        closed = stamp + period <= now
        open_price = self._price(base, shift, stamp)
        fraction = max(0, min(1, (now - stamp) / period))
        close = self._price(base, shift, stamp + period if closed else int(now))
        width = sqrt(period / 60) * base * 0.00013 * (1 if closed else sqrt(fraction))
        noise = _noise(stamp // 60 + shift * 11)
        volume = int((30 + 160 * noise + 380 * abs(close - open_price) / base) * sqrt(period / 60) * fraction)
        return {
            "time": stamp, "open": round(open_price, digits),
            "high": round(max(open_price, close) + width * (0.3 + noise), digits),
            "low": round(min(open_price, close) - width * (1.3 - noise), digits),
            "close": round(close, digits), "tick_volume": volume, "real_volume": 0,
            "spread_points": spread, "is_closed": closed, "revision": 1,
        }

    def bars(self, symbol, timeframe, start, end, limit, now=None, *, period=None):
        now = int(self.clock()) if now is None else now
        period = PERIODS[timeframe] if period is None else period
        latest = (now // period) * period
        earliest = latest - (HISTORY_LIMIT - 1) * period
        last = min(latest, (end - 1) // period * period) if end is not None else latest
        first = max(earliest, last - (limit - 1) * period)
        if start is not None:
            first = max(first, (start + period - 1) // period * period)
        return [self.bar(symbol, timeframe, stamp, now, period=period) for stamp in range(first, last + 1, period)]

    def quote(self, symbol):
        now = self.clock()
        bar = self.bar(symbol, "M1", int(now // 60) * 60, now)
        _, digits, spread, _ = self.__instrument(symbol)
        return {"time_msc": int(now * 1000), "bid": bar["close"],
                "ask": round(bar["close"] + spread * 10 ** -digits, digits),
                "last": bar["close"], "volume": 10, "volume_real": 10.0, "flags": 6}

    def ticks(self, symbol, start, end, limit):
        now = int(self.clock() * 1000)
        first_available = (now // 60_000 - HISTORY_LIMIT + 1) * 60_000
        _, digits, spread, _ = self.__instrument(symbol)
        first = max(start // 60_000 * 60_000, first_available)
        upper = min(end, now + 1)
        complete = first_available <= start < end <= now + 1
        ticks = []
        for base in range(first, upper, 60_000):
            row = self.bar(symbol, "M1", base // 1000, now / 1000)
            # Same-millisecond rows intentionally exercise stable occurrence ordering.
            path = ["open", "low", "high", "high", "close"] if row["close"] >= row["open"] else ["open", "high", "low", "low", "close"]
            for offset, sequence, key in zip((0, 17_000, 35_000, 35_000, 59_999), (0, 0, 0, 1, 0), path):
                stamp = base + offset
                if start <= stamp < upper:
                    if len(ticks) == limit:
                        return ticks, False, "Tick limit reached. Reduce the requested range."
                    bid = row[key]
                    ticks.append({"time_msc": stamp, "sequence": sequence, "bid": bid,
                                  "ask": round(bid + spread * 10 ** -digits, digits), "last": bid,
                                  "volume": 5 + sequence, "volume_real": float(5 + sequence), "flags": 6,
                                  "source": "fixture"})
        return ticks, complete, None if complete else "The requested interval extends outside the fixture history."
