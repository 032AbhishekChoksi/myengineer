"""Robots.txt cache and politeness checker."""

from __future__ import annotations

import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser


class RobotsCache:
    """In-memory TTL cache of parsed robots.txt per origin."""

    def __init__(self, *, user_agent: str = "MyEngineerBot/1.0", ttl_s: int = 3600) -> None:
        self.user_agent = user_agent
        self._ttl_s = ttl_s
        self._cache: dict[str, tuple[float, RobotFileParser]] = {}

    def get_cached(self, origin: str) -> RobotFileParser | None:
        entry = self._cache.get(origin)
        if entry is None:
            return None
        expires_at, parser = entry
        if time.monotonic() > expires_at:
            self._cache.pop(origin, None)
            return None
        return parser

    def set_cached(self, origin: str, body: str) -> RobotFileParser:
        parser = RobotFileParser()
        parser.parse(body.splitlines())
        self._cache[origin] = (time.monotonic() + self._ttl_s, parser)
        return parser

    def can_fetch(self, origin: str, url: str) -> bool:
        parser = self.get_cached(origin)
        if parser is None:
            return True
        return parser.can_fetch(self.user_agent, url)

    @staticmethod
    def origin_for(url: str) -> str:
        p = urlsplit(url)
        return f"{p.scheme.lower()}://{p.netloc.lower()}"
