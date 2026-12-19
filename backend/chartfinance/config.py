import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Config:
    home: Path
    source: str = "fixture"
    terminal: str | None = None
    port: int = 8765
    dev: bool = False
    llm_api_key: str = field(default="", repr=False)
    mt5_utc_offset: int = 0

    @classmethod
    def from_env(cls):
        return cls(
            home=Path(os.environ.get("CF_HOME") or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ChartFinanceMT5"),
            source=os.environ.get("CF_SOURCE") or "fixture",
            terminal=os.environ.get("CF_MT5_EXE") or None,
            port=int(os.environ.get("CF_PORT") or "8765"),
            dev=os.environ.get("CF_DEV") == "1",
            llm_api_key=(os.environ.get("CF_LLM_API_KEY") or "").strip(),
            mt5_utc_offset=int(os.environ.get("CF_MT5_UTC_OFFSET_SECONDS") or "0"),
        )

    def __post_init__(self):
        if self.source not in {"fixture", "mt5"}:
            raise ValueError("CF_SOURCE must be fixture or mt5")
        if not 1024 <= self.port <= 65535:
            raise ValueError("CF_PORT must be between 1024 and 65535")
        if not -43200 <= self.mt5_utc_offset <= 50400:
            raise ValueError("CF_MT5_UTC_OFFSET_SECONDS must be a UTC offset in seconds")

    @property
    def db(self) -> Path:
        return self.home / "workspace.sqlite3"

    @property
    def instance(self) -> str:
        settings = (str(self.home.resolve()).casefold(), self.source, self.terminal or "", str(self.dev),
                    os.environ.get("CF_ALLOW_LIVE", ""), os.environ.get("CF_DISABLE_BROKER_ORDERS", ""),
                    str(self.mt5_utc_offset))
        return hashlib.sha256("\0".join(settings).encode()).hexdigest()[:24]

    @property
    def origins(self) -> set[str]:
        ports = {self.port, 5173} if self.dev else {self.port}
        return {f"http://127.0.0.1:{port}" for port in ports}
