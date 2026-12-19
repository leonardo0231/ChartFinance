"""Readable live view of the local service's rotating log."""

import os
import re
import sys
import time
from functools import cache
from pathlib import Path


LINE = re.compile(r"(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d),\d+Z (\w+) (\S+) (.*)")
LEVEL_COLORS = {"INFO": 96, "WARNING": 93, "ERROR": 91, "CRITICAL": 91, "DEBUG": 97}
LABELS = {
    "brief_started": "Preparing chart snapshot",
    "snapshot_ready": "Chart snapshot ready",
    "gateway_attempt": "Calling gateway",
    "gateway_failed": "Gateway attempt failed",
    "brief_generated": "Brief complete",
    "market_brief_generated": "Brief complete",
    "market_brief_failed": "Gateway attempt failed",
    "service_start": "Service starting",
    "feed_connection": "Feed connection changed",
}


def color_available():
    if "NO_COLOR" in os.environ or not sys.stdout.isatty():
        return False
    if os.name != "nt":
        return os.environ.get("TERM") != "dumb"
    import ctypes
    from ctypes import wintypes
    import msvcrt

    handle = wintypes.HANDLE(msvcrt.get_osfhandle(sys.stdout.fileno()))
    mode = wintypes.DWORD()
    console = ctypes.windll.kernel32
    return bool(console.GetConsoleMode(handle, ctypes.byref(mode)) and console.SetConsoleMode(handle, mode.value | 4))


def tint(value, color, enabled):
    return f"\x1b[{color}m{value}\x1b[0m" if enabled else value


def render(line, color=False):
    line = "".join(char for char in line if char.isprintable())
    match = LINE.fullmatch(line)
    if not match:
        return f"  {line}"
    date, stamp, level, logger, message = match.groups()
    event, _, detail = message.partition(" ")
    if event == "http":
        area, message = "HTTP", detail
    elif logger.startswith("chartfinance.market_brief"):
        area, message = "BRIEF", f"{LABELS.get(event, event)}  |  {detail}"
    elif logger.startswith("uvicorn"):
        area = "SERVER"
    elif logger == "httpx":
        area = "GATEWAY"
    else:
        area = logger.split(".")[1].upper() if "." in logger else "APP"
        if event in LABELS:
            message = f"{LABELS[event]}  |  {detail}"
    severity = tint(level.ljust(8), LEVEL_COLORS.get(level, 97), color)
    return f"{date} {stamp}  {severity} {tint(area.ljust(9), 94, color)} {message}"


@cache
def windows_file_api():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel.CreateFileW
    create_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create_file.restype = wintypes.HANDLE
    close_handle = kernel.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    return create_file, close_handle


def open_log(path):
    if os.name != "nt":
        return path.open("rb")
    import ctypes
    import msvcrt

    create_file, close_handle = windows_file_api()
    generic_read, share_read_write_delete, open_existing = 0x80000000, 7, 3
    # Share delete access so this reader cannot block RotatingFileHandler's rename.
    handle = create_file(str(path), generic_read, share_read_write_delete, None, open_existing, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        close_handle(handle)
        raise
    return os.fdopen(fd, "rb")


class LogTail:
    def __init__(self, path):
        self.path = path
        self.identity = None
        self.offset = 0

    @staticmethod
    def read(handle, offset):
        handle.seek(offset)
        data = handle.read()
        end = data.rfind(b"\n") + 1
        return data[:end].decode("utf-8", errors="replace").splitlines(), offset + end

    def poll(self):
        try:
            with open_log(self.path) as handle:
                stat = os.fstat(handle.fileno())
                identity = (stat.st_dev, stat.st_ino)
                initial = self.identity is None
                changed = not initial and identity != self.identity
                offset = self.offset if not changed and stat.st_size >= self.offset else 0
                lines, next_offset = self.read(handle, offset)
            previous = []
            if changed:
                try:
                    with open_log(Path(f"{self.path}.1")) as handle:
                        stat = os.fstat(handle.fileno())
                        if (stat.st_dev, stat.st_ino) == self.identity:
                            previous, _ = self.read(handle, self.offset)
                except (FileNotFoundError, PermissionError):
                    pass
            self.identity, self.offset = identity, next_offset
            return lines[-24:] if initial else previous + lines
        except (FileNotFoundError, PermissionError):
            return []


def monitor(path, *, once=False):
    color = color_available()
    width = 66
    print(tint("=" * width, 96, color))
    print(tint("  CHARTFINANCE MT5  /  BACKEND LOG", 96, color))
    print(f"  UTC timestamps  |  {'Recent entries' if once else 'Live view  |  Ctrl+C to close'}")
    print(f"  {path}")
    print(tint("=" * width, 96, color), flush=True)
    if not path.exists():
        print("  Waiting for a service log. Start ChartFinance to see activity." if not once
              else "  No service log has been written.", flush=True)
    tail = LogTail(path)
    try:
        while True:
            for line in tail.poll():
                print(render(line, color), flush=True)
            if once:
                return
            time.sleep(0.3)
    except KeyboardInterrupt:
        print("\n  Log monitor closed.")
