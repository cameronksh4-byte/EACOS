"""Shared HTTP helpers: on-disk JSON cache, polite rate limiting, backoff,
and API-key redaction so keys never land in logs, errors or cache files."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

log = logging.getLogger(__name__)

USER_AGENT = "bidportal-research/1.0 (+local SDVOSB bid research tool)"
_KEY_PATTERN = re.compile(r"(api_key=)[^&\s\"']+", re.IGNORECASE)


def redact(text: str) -> str:
    """Remove api_key values from URLs and messages."""
    return _KEY_PATTERN.sub(r"\1***", text)


class ApiError(RuntimeError):
    """An API call failed after retries. Message is always redacted."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(redact(message))
        self.status_code = status_code


class QuotaExceeded(ApiError):
    """The local daily budget (or the remote rate limit) is exhausted."""


class JsonCache:
    """Tiny file cache: one JSON file per request key, with a TTL."""

    def __init__(self, root: Path, namespace: str):
        self.dir = root / namespace
        self.dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def make_key(*parts: Any) -> str:
        blob = json.dumps(parts, sort_keys=True, default=str)
        return hashlib.sha256(blob.encode()).hexdigest()[:40]

    def _path(self, key: str) -> Path:
        return self.dir / f"{key}.json"

    def get(self, key: str, max_age_hours: Optional[float]) -> Optional[Any]:
        """Return cached data, or None if missing/expired. ``None`` age = never expires."""
        path = self._path(key)
        if not path.exists():
            return None
        if max_age_hours is not None and max_age_hours >= 0:
            age_hours = (time.time() - path.stat().st_mtime) / 3600
            if age_hours > max_age_hours:
                return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def set(self, key: str, data: Any) -> None:
        tmp = self._path(key).with_suffix(".tmp")
        tmp.write_text(json.dumps(data, default=str), encoding="utf-8")
        tmp.replace(self._path(key))


class RateLimiter:
    """Enforce a minimum interval between calls (thread-safe)."""

    def __init__(self, min_interval: float, sleep: Callable[[float], None] = time.sleep):
        self.min_interval = min_interval
        self._sleep = sleep
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            elapsed = time.monotonic() - self._last
            if elapsed < self.min_interval:
                self._sleep(self.min_interval - elapsed)
            self._last = time.monotonic()


RETRY_STATUS = {429, 500, 502, 503, 504}


def request_with_backoff(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any]] = None,
    max_retries: int = 4,
    base_delay: float = 1.5,
    retry_on_429: bool = True,
    limiter: Optional[RateLimiter] = None,
    sleep: Callable[[float], None] = time.sleep,
    on_attempt: Optional[Callable[[], None]] = None,
) -> httpx.Response:
    """Send a request, retrying network errors and 429/5xx with exponential backoff.

    ``on_attempt`` is called before every real network attempt (used to count
    quota). Returns the final response for non-retryable statuses; callers
    decide how to treat 4xx.
    """
    attempt = 0
    while True:
        if limiter:
            limiter.wait()
        if on_attempt:
            on_attempt()
        try:
            response = client.request(method, url, params=params, json=json_body)
        except httpx.HTTPError as exc:
            if attempt >= max_retries:
                raise ApiError(f"{method} {url} failed: {type(exc).__name__}: {exc}") from None
            delay = base_delay * (2 ** attempt)
            log.warning("Network error (%s); retrying in %.1fs", redact(str(exc)), delay)
            sleep(delay)
            attempt += 1
            continue

        retryable = response.status_code in RETRY_STATUS and (retry_on_429 or response.status_code != 429)
        if retryable and attempt < max_retries:
            retry_after = response.headers.get("Retry-After", "")
            delay = float(retry_after) if retry_after.isdigit() else base_delay * (2 ** attempt)
            log.warning("HTTP %s from %s; retrying in %.1fs", response.status_code, redact(url), delay)
            sleep(min(delay, 60.0))
            attempt += 1
            continue
        return response


def make_client(timeout: float = 30.0) -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(timeout, connect=10.0),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        follow_redirects=True,
    )
