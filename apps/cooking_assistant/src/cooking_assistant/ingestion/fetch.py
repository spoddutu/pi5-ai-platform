from __future__ import annotations

import threading
import time
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

from cooking_assistant.config import IngestionConfig
from cooking_assistant.ingestion.ports import HttpFetchPort, HttpFetchResponse, RobotsPolicyPort


class RateLimiter:
    def __init__(self, min_interval_seconds: float) -> None:
        self._min_interval = max(0.0, min_interval_seconds)
        self._lock = threading.Lock()
        self._last_at = 0.0

    def wait(self) -> None:
        if self._min_interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_at
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_at = time.monotonic()


class UrllibRobotsPolicy(RobotsPolicyPort):
    def __init__(self) -> None:
        self._parsers: dict[str, RobotFileParser] = {}
        self._fetcher = _UrllibBodyFetcher()

    def can_fetch(self, url: str, user_agent: str) -> bool:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return False
        origin = f"{parsed.scheme}://{parsed.netloc}"
        parser = self._parsers.get(origin)
        if parser is None:
            parser = RobotFileParser()
            robots_url = urljoin(origin, "/robots.txt")
            parser.set_url(robots_url)
            try:
                parser.read()
            except OSError:
                parser = _PermissiveRobotParser()
            self._parsers[origin] = parser
        return parser.can_fetch(user_agent, url)


class _PermissiveRobotParser(RobotFileParser):
    def can_fetch(self, user_agent: str | None, url: str) -> bool:
        return True


class _UrllibBodyFetcher:
    def get(self, url: str, *, timeout: float, user_agent: str) -> tuple[int, str, str | None]:
        try:
            import requests
        except ImportError:
            return _urllib_get(url, timeout=timeout, user_agent=user_agent)

        resp = requests.get(
            url,
            timeout=timeout,
            headers={"User-Agent": user_agent},
        )
        return resp.status_code, resp.text, resp.headers.get("Content-Type")


def _urllib_get(
    url: str, *, timeout: float, user_agent: str
) -> tuple[int, str, str | None]:
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    req = Request(url, headers={"User-Agent": user_agent})
    try:
        with urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            ctype = resp.headers.get("Content-Type")
            return int(getattr(resp, "status", 200) or 200), body, ctype
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, body, exc.headers.get("Content-Type")
    except URLError as exc:
        raise OSError(str(exc.reason)) from exc


class RequestsHttpFetch(HttpFetchPort):
    def __init__(
        self,
        config: IngestionConfig,
        *,
        rate_limiter: RateLimiter | None = None,
        robots: RobotsPolicyPort | None = None,
    ) -> None:
        self._config = config
        self._limiter = rate_limiter or RateLimiter(config.rate_limit_seconds)
        self._robots = robots
        self._body = _UrllibBodyFetcher()

    def fetch(self, url: str) -> HttpFetchResponse:
        if self._config.respect_robots_txt:
            if self._robots is not None and not self._robots.can_fetch(
                url, self._config.user_agent
            ):
                raise PermissionError(f"robots.txt disallows fetch: {url}")

        self._limiter.wait()
        status, body, ctype = self._body.get(
            url,
            timeout=self._config.timeout_seconds,
            user_agent=self._config.user_agent,
        )
        return HttpFetchResponse(url=url, status_code=status, body=body, content_type=ctype)


class FixedResponseFetch(HttpFetchPort):
    """Test double: URL → canned response."""

    def __init__(self, responses: dict[str, HttpFetchResponse]) -> None:
        self._responses = responses

    def fetch(self, url: str) -> HttpFetchResponse:
        if url not in self._responses:
            raise KeyError(f"no fixture for url: {url}")
        return self._responses[url]


class DenyAllRobots(RobotsPolicyPort):
    def can_fetch(self, url: str, user_agent: str) -> bool:
        return False


class AllowAllRobots(RobotsPolicyPort):
    def can_fetch(self, url: str, user_agent: str) -> bool:
        return True