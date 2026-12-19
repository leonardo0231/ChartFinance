import re
import uuid
from dataclasses import dataclass
from time import monotonic


PAIRING_CODE = re.compile(r"^[0-9a-f]{32}$")
# Background browser tabs may run the heartbeat only once a minute.
LEASE_SECONDS = 75
READ_TIMEOUT = 6


@dataclass
class Feed:
    owner: str
    expires: float
    frame: bytes = b""
    version: str = ""
    last_read: float = float("-inf")


class Mirrors:
    """Short-lived, chart-specific feeds. Access runs on the API event loop."""

    def __init__(self):
        self.feeds: dict[str, Feed] = {}

    def get(self, code):
        feed = self.feeds.get(code)
        if feed and feed.expires > monotonic():
            return feed
        self.feeds.pop(code, None)
        return None

    def publish(self, code, owner, frame):
        now = monotonic()
        for expired in [key for key, feed in self.feeds.items() if feed.expires <= now]:
            del self.feeds[expired]
        feed = self.feeds.get(code)
        if feed and feed.owner != owner:
            raise PermissionError
        if feed is None:
            if len(self.feeds) >= 16:
                raise OverflowError
            feed = self.feeds[code] = Feed(owner, now + LEASE_SECONDS)
        feed.expires = now + LEASE_SECONDS
        if frame != feed.frame:
            feed.frame = frame
            feed.version = uuid.uuid4().hex
        return now - feed.last_read < READ_TIMEOUT

    def revoke(self, code, owner):
        feed = self.get(code)
        if feed and feed.owner == owner:
            del self.feeds[code]

    def read(self, code):
        feed = self.get(code) if PAIRING_CODE.fullmatch(code) else None
        if feed:
            feed.last_read = monotonic()
        return feed
