import hashlib
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

COOKIE = "chartfinance_session"
SESSION_TTL = 12 * 60 * 60
TICKET_TTL = 90
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def issue_ticket(home: Path) -> str:
    path = home / "tickets"
    path.mkdir(exist_ok=True, parents=True)
    now = time.time()
    for file in path.glob("*.ticket"):
        try:
            if file.stat().st_mtime < now - TICKET_TTL:
                file.unlink(missing_ok=True)
        except OSError:
            continue
    token = secrets.token_urlsafe(32)
    with (path / (digest(token) + ".ticket")).open("x", encoding="ascii") as f:
        f.write(str(now + TICKET_TTL))
    return token


@dataclass(frozen=True)
class Session:
    csrf: str
    expires: float


class Sessions:
    def __init__(self, home: Path):
        self.path = home / "tickets"
        self.sessions: dict[str, Session] = {}

    def exchange(self, ticket: str):
        if not TOKEN.fullmatch(ticket):
            return None
        path = self.path / (digest(ticket) + ".ticket")
        try:
            expires = float(path.read_text(encoding="ascii"))
            path.unlink()
        except (OSError, ValueError):
            return None
        if expires < time.time():
            return None
        now = time.monotonic()
        self.sessions = {key: value for key, value in self.sessions.items() if value.expires > now}
        token = secrets.token_urlsafe(32)
        session = Session(secrets.token_urlsafe(32), now + SESSION_TTL)
        self.sessions[token] = session
        return token, session

    def get(self, token: str | None) -> Session | None:
        session = self.sessions.get(token or "")
        if session and time.monotonic() < session.expires:
            return session
        return None
