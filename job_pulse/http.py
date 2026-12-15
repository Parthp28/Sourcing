"""Shared, polite HTTP client for public job-board endpoints.

Why one client: every fetcher gets the same timeouts, per-host pacing, bounded retries and
HTTP 429 handling, and failures are typed so the run report can distinguish an empty board
from a broken one.

Policy
- Read-only, unauthenticated public endpoints only. No browser impersonation.
- Per-host minimum gap between requests (slower for Workday) and at most one in-flight request
  per host.
- Timeouts and 5xx responses are retried at most twice with backoff.
- HTTP 429 is never retried: the host is marked rate-limited for the rest of the run
  (circuit breaker) and later requests to it fail fast. A Retry-After value, when sent, is
  recorded in the error message, not waited on.
- A response marked by Cloudflare as a bot challenge (header `cf-mitigated: challenge`, usually
  served as HTTP 403 or 429) is reported as `bot_challenge`, not as a rate limit: it is access
  control, which this client never attempts to get past.
- Circuit breakers are per host. Workday tenants each have their own host, so one tenant's
  failure never suppresses another tenant.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import requests

USER_AGENT = "sourcing-v2/2.0 (public job board reader)"
TIMEOUT = (10, 30)  # connect, read
RETRIES = 2
BACKOFF = (1.0, 3.0)
SLOW_HOST_SUFFIXES = {"myworkdayjobs.com": 1.0, "oraclecloud.com": 0.5}
DEFAULT_GAP = 0.25
# Large public board APIs (CDN-backed) tolerate a few parallel requests; everything else is serial.
HOST_CONCURRENCY = {"boards-api.greenhouse.io": 3, "api.ashbyhq.com": 3, "api.lever.co": 2}


class FetchError(Exception):
    """A request that did not produce a usable response."""

    kind = "http_error"

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class RateLimited(FetchError):
    kind = "rate_limited"


class Timeout(FetchError):
    kind = "timeout"


class ParseError(FetchError):
    kind = "parse_error"


class Forbidden(FetchError):
    kind = "forbidden"


class BotChallenge(FetchError):
    kind = "bot_challenge"


@dataclass
class HttpClient:
    session: requests.Session = field(default_factory=requests.Session)
    sleep: Any = time.sleep
    clock: Any = time.monotonic
    requests_made: int = 0

    def __post_init__(self) -> None:
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
        self._lock = threading.Lock()
        self._host_slots: dict[str, threading.BoundedSemaphore] = {}
        self._last: dict[str, float] = {}
        self.blocked_hosts: dict[str, str] = {}

    # -- pacing ---------------------------------------------------------------------------
    def _gap(self, host: str) -> float:
        for suffix, gap in SLOW_HOST_SUFFIXES.items():
            if host.endswith(suffix):
                return gap
        return DEFAULT_GAP

    def _host_slot(self, host: str) -> threading.BoundedSemaphore:
        with self._lock:
            if host not in self._host_slots:
                self._host_slots[host] = threading.BoundedSemaphore(HOST_CONCURRENCY.get(host, 1))
            return self._host_slots[host]

    def _pace(self, host: str) -> None:
        """Space request *starts* to the same host by at least the host gap."""
        with self._lock:
            now = self.clock()
            start = max(now, self._last.get(host, -1e9) + self._gap(host))
            self._last[host] = start
        if start > now:
            self.sleep(start - now)

    # -- requests -------------------------------------------------------------------------
    def request_json(self, method: str, url: str, _text: bool = False, **kwargs: Any) -> Any:
        host = url.split("/")[2]
        if host in self.blocked_hosts:
            raise self._blocked_error(host)
        last_error: FetchError | None = None
        with self._host_slot(host):
            for attempt in range(RETRIES + 1):
                if host in self.blocked_hosts:
                    raise self._blocked_error(host)
                self._pace(host)
                with self._lock:
                    self.requests_made += 1
                try:
                    response = self.session.request(method, url, timeout=TIMEOUT, **kwargs)
                except requests.Timeout as error:
                    last_error = Timeout(f"timeout: {error}")
                except requests.RequestException as error:
                    last_error = FetchError(f"{type(error).__name__}: {error}")
                else:
                    status = response.status_code
                    headers = {k.lower(): v for k, v in (getattr(response, "headers", None) or {}).items()}
                    if status in (403, 429, 503) and headers.get("cf-mitigated", "").lower() == "challenge":
                        self.blocked_hosts[host] = f"bot challenge (HTTP {status})"
                        raise BotChallenge(f"{host} answered with a bot challenge (HTTP {status}); not bypassed", status)
                    if status == 429:
                        retry_after = headers.get("retry-after", "")
                        note = f"HTTP 429 rate limited (Retry-After: {retry_after})" if retry_after else "HTTP 429 rate limited"
                        self.blocked_hosts[host] = note
                        raise RateLimited(f"{host} returned {note}; not retried", 429)
                    if status in (401, 403):
                        raise Forbidden(f"HTTP {status} from {host}", status)
                    if status >= 500:
                        last_error = FetchError(f"HTTP {status} from {host}", status)
                    elif status >= 400:
                        raise FetchError(f"HTTP {status} from {host}", status)
                    elif _text:
                        return response.text
                    else:
                        try:
                            return response.json()
                        except (ValueError, json.JSONDecodeError) as error:
                            raise ParseError(f"non-JSON response from {host}: {error}", status)
                if attempt < RETRIES:
                    self.sleep(BACKOFF[min(attempt, len(BACKOFF) - 1)])
        assert last_error is not None
        raise last_error

    def _blocked_error(self, host: str) -> FetchError:
        note = self.blocked_hosts[host]
        cls = BotChallenge if note.startswith("bot challenge") else RateLimited
        return cls(f"{host} skipped: {note}", 429)

    def get_text(self, url: str, **kwargs: Any) -> str:
        """GET an HTML/text page (same policy as JSON requests)."""
        return self.request_json("GET", url, _text=True, headers={"Accept": "text/html"}, **kwargs)

    def get_json(self, url: str, **kwargs: Any) -> Any:
        return self.request_json("GET", url, **kwargs)

    def post_json(self, url: str, payload: Any, **kwargs: Any) -> Any:
        return self.request_json("POST", url, json=payload, **kwargs)
