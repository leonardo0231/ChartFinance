import json
import logging
from pathlib import Path
from uuid import uuid4

from .broker import connection_account_key


LOG = logging.getLogger(__name__)


def field(value):
    return "" if value is None else str(value).replace("\r", " ").replace("\n", " ").replace("\t", " ").replace("\0", " ")


class SignalMirror:
    """Project durable signals into the connected terminal's local MQL5 sandbox."""

    def __init__(self, ledger):
        self.ledger = ledger
        self.published = None

    def publish(self, connection, *, changed=False):
        root = connection.get("_terminal_data_path")
        login = connection.get("login")
        if not connection.get("connected") or not root or not login:
            return
        account = connection_account_key(connection)
        path = Path(root) / "MQL5" / "Files" / f"ChartFinanceSignals-{int(login)}.tsv"
        if not changed and self.published == (account, path) and path.is_file():
            return
        self.published = None
        rows = self.ledger.query(
            "SELECT id,symbol,timeframe,bar_time,side,reason,payload_json FROM signal_event "
            "WHERE account_key=? OR mirror_account=? ORDER BY created_at DESC,rowid DESC LIMIT 500",
            (account, account),
        )
        version = uuid4().hex
        lines = [f"CF-SIGNALS-1\t{version}\t{login}\t{field(connection['server'])}\t{connection['trade_mode']}"]
        for row in reversed(rows):
            payload = json.loads(row["payload_json"])
            lines.append("\t".join(map(field, (
                row["id"], row["symbol"], row["timeframe"], row["bar_time"], row["side"],
                row["reason"], payload.get("limit"), payload.get("sl"), payload.get("tp"),
                payload.get("volume"), payload.get("tp1"), payload.get("breakeven"),
            ))))
        pending = path.with_suffix(".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            pending.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\r\n")
            pending.replace(path)
        except OSError as exc:
            LOG.warning("MT5 signal mirror file unavailable: %s", type(exc).__name__)
            return
        self.published = (account, path)
