"""HTTP client with timeouts, request pacing and retries with exponential backoff."""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

import requests

from pipeline.config import HttpConfig

log = logging.getLogger(__name__)

# Status codes worth retrying: rate limiting and temporary server problems.
# Any other 4xx (for example 404 for a date before the data starts) is a
# permanent answer and is raised immediately.
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class HttpClient:
    """Thin wrapper around ``requests.Session``.

    - keeps at least ``min_interval_seconds`` between requests,
    - retries connection errors, timeouts and ``RETRYABLE_STATUS`` responses,
    - waits for ``Retry-After`` when the server sends it, otherwise
      ``backoff_base * 2**attempt`` capped at ``backoff_max``.

    ``sleep`` and ``clock`` are injectable so tests run without waiting.
    """

    def __init__(
        self,
        cfg: HttpConfig,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cfg = cfg
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = cfg.user_agent
        self._sleep = sleep
        self._clock = clock
        self._last_request: float | None = None

    def _pace(self) -> None:
        if self._last_request is not None:
            wait = self.cfg.min_interval_seconds - (self._clock() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    def _backoff(self, attempt: int, response: requests.Response | None) -> float:
        if response is not None:
            retry_after = response.headers.get("Retry-After", "")
            if retry_after.strip().isdigit():
                return min(float(retry_after), self.cfg.backoff_max_seconds)
        return min(self.cfg.backoff_base_seconds * 2**attempt, self.cfg.backoff_max_seconds)

    def get(self, url: str, params: dict[str, Any] | None = None) -> requests.Response:
        """GET ``url`` and return the successful response.

        Raises ``requests.HTTPError`` for non-retryable status codes or when
        all retries are used up, and the last network error otherwise.
        """
        timeout = (self.cfg.connect_timeout_seconds, self.cfg.read_timeout_seconds)
        for attempt in range(self.cfg.max_retries + 1):
            self._pace()
            response: requests.Response | None = None
            try:
                response = self.session.get(url, params=params, timeout=timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt == self.cfg.max_retries:
                    raise
                reason = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code not in RETRYABLE_STATUS:
                    response.raise_for_status()
                    return response
                if attempt == self.cfg.max_retries:
                    response.raise_for_status()
                reason = f"HTTP {response.status_code}"
            wait = self._backoff(attempt, response)
            log.warning("GET %s failed (%s); retry %d in %.0fs", url, reason, attempt + 1, wait)
            self._sleep(wait)
        raise AssertionError("unreachable")
