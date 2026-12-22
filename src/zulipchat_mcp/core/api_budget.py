"""Keep one Zulip account inside its rate limit, using the server's own count.

Zulip reports in every response how many requests the account has left. That
count covers every process using the account, so it is the one shared limiter:
nothing is spaced or refused here until it runs low.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Mapping
from email.utils import parsedate_to_datetime
from typing import IO, Any
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import requests
import zulip
from zulip import API_VERSTRING

from .policy import changes_content, guarded


def principal_key(site: str, email: str) -> tuple[str, str]:
    """Normalize SDK base URLs and principals, excluding API keys entirely."""
    parsed = urlsplit(site if "://" in site else "https://" + site)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("A valid Zulip realm is required")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Zulip realm must not contain user information")
    host = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    if ":" in host:
        host = f"[{host}]"
    port = parsed.port
    if port is not None and (parsed.scheme.lower(), port) not in {
        ("https", 443),
        ("http", 80),
    }:
        host += f":{port}"
    path = parsed.path.rstrip("/")
    if path.endswith("/api"):
        path = path[:-4]
    principal = email.strip().casefold()
    if not principal:
        raise ValueError("A Zulip principal is required")
    return urlunsplit((parsed.scheme.lower(), host, path, "", "")), principal


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def rate_limit_error(delay: float, message: str) -> dict[str, Any]:
    return {
        "result": "error",
        "code": "RATE_LIMIT_HIT",
        "msg": message,
        "retry-after": max(0.0, delay),
        "retryable": True,
    }


class RequestBudget:
    """Admit requests freely until the account is nearly out of them.

    Below LOW_WATER of the limit, requests are spread over the time left until
    the server resets it. A wait longer than the caller's timeout is refused
    with the delay, never slept through.
    """

    LOW_WATER = 0.1

    def __init__(
        self,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        wall_time: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.monotonic = monotonic
        self.wall_time = wall_time
        self.sleep = sleep
        self._lock = threading.Lock()
        self._cooldown_until = 0.0
        self._next_launch = 0.0
        self._remaining = math.inf
        self._low = 0.0
        self._reset_at = 0.0

    def admit(self, timeout: float = 10.0) -> dict[str, Any] | None:
        """None when the request may go now, else a RATE_LIMIT_HIT result."""
        deadline = self.monotonic() + timeout
        while True:
            with self._lock:
                now = self.monotonic()
                if now >= self._reset_at:
                    self._remaining = math.inf
                paced = self._remaining <= self._low
                wait = max(self._cooldown_until, self._next_launch if paced else 0.0)
                wait -= now
                if wait <= 0:
                    if paced:
                        left = max(self._remaining, 1.0)
                        self._next_launch = now + (self._reset_at - now) / left
                    self._remaining -= 1
                    return None
            if now + wait > deadline:
                return rate_limit_error(wait, "Zulip's rate limit is nearly used up")
            # Unlocked: a response arriving meanwhile may impose a cooldown.
            self.sleep(wait)

    def observe(self, response: requests.Response) -> dict[str, Any] | None:
        """SDK-local response hook input: JSON plus official rate-limit headers."""
        try:
            payload = response.json()
        except (ValueError, requests.exceptions.JSONDecodeError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        limited = response.status_code == 429 or payload.get("code") == "RATE_LIMIT_HIT"
        # requests uses case-insensitive headers; normalize also for test doubles.
        headers = {key.lower(): value for key, value in response.headers.items()}
        delays: list[float] = []
        retry = _number(headers.get("retry-after"))
        if retry is None and headers.get("retry-after"):
            try:
                retry = max(
                    0.0,
                    parsedate_to_datetime(headers["retry-after"]).timestamp()
                    - self.wall_time(),
                )
            except (ValueError, TypeError, OverflowError):
                pass
        if retry is not None:
            delays.append(retry)
        json_retry = _number(payload.get("retry-after"))
        if limited and json_retry is not None:
            delays.append(json_retry)
        remaining = _number(headers.get("x-ratelimit-remaining"))
        limit = _number(headers.get("x-ratelimit-limit"))
        reset = _number(headers.get("x-ratelimit-reset"))
        reset_delay = max(0.0, reset - self.wall_time()) if reset is not None else None
        if remaining == 0:
            delays.append(reset_delay if reset_delay is not None else 1.0)
        if limited and not delays:
            delays.append(1.0)
        delay = max(delays, default=0.0)
        now = self.monotonic()
        with self._lock:
            self._cooldown_until = max(self._cooldown_until, now + delay)
            effective_delay = max(0.0, self._cooldown_until - now)
            if remaining is not None and reset_delay:
                self._remaining = remaining
                self._low = self.LOW_WATER * (limit or 0.0)
                self._reset_at = now + reset_delay
        if not limited:
            return None
        error = dict(payload)
        error.setdefault("result", "error")
        error.setdefault("code", "RATE_LIMIT_HIT")
        error.setdefault("msg", "Zulip API usage exceeded rate limit")
        error["retry-after"] = effective_delay
        error["retryable"] = True
        return error


_BUDGETS: dict[tuple[str, str], RequestBudget] = {}
_BUDGETS_LOCK = threading.Lock()


def shared_budget(site: str, email: str) -> RequestBudget:
    key = principal_key(site, email)
    with _BUDGETS_LOCK:
        if key not in _BUDGETS:
            _BUDGETS[key] = RequestBudget()
        return _BUDGETS[key]


# POST /messages accepts an Idempotency-Key from this feature level.
IDEMPOTENT_SEND_LEVEL = 529


class _HeaderAdapter(requests.adapters.HTTPAdapter):
    """Adds the Idempotency-Key of the send this thread is making."""

    def __init__(self, state: threading.local) -> None:
        super().__init__()
        self.state = state

    def add_headers(self, request: requests.PreparedRequest, **kwargs: Any) -> None:
        key = getattr(self.state, "idempotency_key", None)
        if key:
            request.headers["Idempotency-Key"] = key


class PoliteZulipClient(zulip.Client):
    """SDK client that asks the budget before each request and never hides a retry.

    The SDK's own retries are off: they would repeat writes whose first attempt
    may have reached Zulip. Sends are the exception where the server can tell a
    repeat from a new message (see send_message).
    """

    def __init__(
        self,
        email: str | None = None,
        api_key: str | None = None,
        config_file: str | None = None,
        verbose: bool = False,
        retry_on_errors: bool = True,
        site: str | None = None,
        client: str | None = None,
        cert_bundle: str | None = None,
        insecure: bool | None = None,
        client_cert: str | None = None,
        client_cert_key: str | None = None,
    ) -> None:
        self._budget: RequestBudget | None = None
        self._state = threading.local()
        self.on_change: Callable[[], None] | None = None
        super().__init__(
            email=email,
            api_key=api_key,
            config_file=config_file,
            verbose=verbose,
            retry_on_errors=False,
            site=site,
            client=client,
            cert_bundle=cert_bundle,
            insecure=insecure,
            client_cert=client_cert,
            client_cert_key=client_cert_key,
        )

    def ensure_session(self) -> None:
        super().ensure_session()
        assert self.session is not None
        hooks = self.session.hooks.setdefault("response", [])
        if self._observe_response not in hooks:
            hooks.append(self._observe_response)
            for scheme in ("https://", "http://"):
                self.session.mount(scheme, _HeaderAdapter(self._state))

    def _observe_response(
        self, response: requests.Response, **kwargs: Any
    ) -> requests.Response:
        assert self._budget is not None
        self._state.error = self._budget.observe(response)
        self._state.status = response.status_code
        return response

    def do_api_query(
        self,
        orig_request: Mapping[str, Any],
        url: str,
        method: str = "POST",
        longpolling: bool = False,
        files: list[IO[Any]] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        def query(
            method: str, endpoint: str, request: Mapping[str, Any]
        ) -> dict[str, Any]:
            url = API_VERSTRING + endpoint
            return self._query(request, url, method, longpolling, files, timeout)

        endpoint = url.removeprefix(API_VERSTRING)
        try:
            return guarded(query, method, endpoint, orig_request)
        finally:  # also when the outcome is unknown
            if self.on_change and method != "GET" and changes_content(endpoint):
                self.on_change()

    def _query(
        self,
        request: Mapping[str, Any],
        url: str,
        method: str,
        longpolling: bool,
        files: list[IO[Any]] | None,
        timeout: float | None,
    ) -> dict[str, Any]:
        if self._budget is None:
            self._budget = shared_budget(self.base_url, self.email)
        error = self._budget.admit()
        if error is not None:
            return error
        self._state.error = None
        self.retry_on_errors = False
        result = super().do_api_query(
            request,
            url,
            method=method,
            longpolling=False,
            files=files,
            timeout=(90.0 if timeout is None else timeout) if longpolling else timeout,
        )
        return self._state.error or result

    def send_message(self, message_data: dict[str, Any]) -> dict[str, Any]:
        """Send once; repeat a send of unknown outcome only when that is safe.

        With an Idempotency-Key the server recognizes the repeat and returns the
        first message instead of posting a second one.
        """
        if self.feature_level < IDEMPOTENT_SEND_LEVEL:
            return super().send_message(message_data)
        self._state.idempotency_key = str(uuid4())
        try:
            try:
                result = super().send_message(message_data)
                unknown = (
                    getattr(self._state, "status", 200) >= 500
                    or result.get("code") == "IDEMPOTENCY_KEY_IN_USE"
                )
            except (requests.Timeout, requests.ConnectionError):
                unknown = True
            if unknown:
                time.sleep(1)
                result = super().send_message(message_data)
            return result
        finally:
            self._state.idempotency_key = None
