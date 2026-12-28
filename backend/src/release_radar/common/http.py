"""Stdlib-only HTTP client with rate limiting, Retry-After support, and backoff."""

from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from release_radar.common.rate_limit import MonotonicRateLimiter, parse_retry_after

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


@dataclass(frozen=True)
class HttpResponse:
    """Decoded HTTP response wrapper."""

    status_code: int
    headers: dict[str, str]
    body: bytes
    url: str

    def text(self, encoding: str = "utf-8") -> str:
        return self.body.decode(encoding, errors="replace")

    def json(self) -> Any:
        if not self.body:
            return None
        return json.loads(self.body.decode("utf-8"))

    def header(self, name: str, default: str | None = None) -> str | None:
        target = name.lower()
        for key, val in self.headers.items():
            if key.lower() == target:
                return val
        return default


class HttpError(RuntimeError):
    """Raised when an HTTP request fails after retries or returns a 4xx/5xx error."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        url: str = "",
        response_body: str = "",
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.url = url
        self.response_body = response_body
        self.headers = headers or {}


TransportFn = Callable[[urllib.request.Request, float], HttpResponse]


def _default_transport(req: urllib.request.Request, timeout: float) -> HttpResponse:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            headers = {k: v for k, v in resp.headers.items()}
            return HttpResponse(
                status_code=int(resp.status),
                headers=headers,
                body=resp.read(),
                url=resp.geturl(),
            )
    except urllib.error.HTTPError as exc:
        err_body = exc.read() if exc.fp is not None else b""
        headers = {k: v for k, v in exc.headers.items()} if exc.headers else {}
        return HttpResponse(
            status_code=int(exc.code),
            headers=headers,
            body=err_body,
            url=req.full_url,
        )


class HttpClient:
    """HTTP client supporting custom User-Agent, rate limiting, and retry backoff."""

    def __init__(
        self,
        *,
        user_agent: str,
        rate_limiter: MonotonicRateLimiter | None = None,
        timeout_seconds: float = 15.0,
        max_retries: int = 3,
        base_backoff_seconds: float = 1.0,
        transport: TransportFn | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        jitter_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self._user_agent = user_agent
        self._rate_limiter = rate_limiter
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._base_backoff = base_backoff_seconds
        self._transport = transport or _default_transport
        self._sleeper = sleeper
        self._jitter_fn = jitter_fn

    @property
    def user_agent(self) -> str:
        return self._user_agent

    @property
    def rate_limiter(self) -> MonotonicRateLimiter | None:
        return self._rate_limiter

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        json_body: Any | None = None,
        form_body: Mapping[str, Any] | None = None,
        raw_body: bytes | str | None = None,
        on_response_headers: Callable[[dict[str, str]], None] | None = None,
    ) -> HttpResponse:
        full_url = url
        if params:
            filtered = {k: str(v) for k, v in params.items() if v is not None}
            if filtered:
                sep = "&" if "?" in full_url else "?"
                full_url = f"{full_url}{sep}{urllib.parse.urlencode(filtered)}"

        req_headers: dict[str, str] = {
            "User-Agent": self._user_agent,
            "Accept": "application/json",
        }
        if headers:
            req_headers.update(headers)

        encoded_body: bytes | None = None
        if json_body is not None:
            encoded_body = json.dumps(json_body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        elif form_body is not None:
            encoded_body = urllib.parse.urlencode(
                {k: str(v) for k, v in form_body.items() if v is not None}
            ).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        elif isinstance(raw_body, str):
            encoded_body = raw_body.encode("utf-8")
        elif isinstance(raw_body, bytes):
            encoded_body = raw_body

        last_network_exc: Exception | None = None

        for attempt in range(self._max_retries + 1):
            if self._rate_limiter is not None:
                self._rate_limiter.acquire()

            req = urllib.request.Request(
                full_url,
                data=encoded_body,
                headers=req_headers,
                method=method.upper(),
            )

            try:
                resp = self._transport(req, self._timeout)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_network_exc = exc
                if attempt < self._max_retries:
                    delay = self._compute_backoff(attempt, retry_after=None)
                    self._sleeper(delay)
                    continue
                raise HttpError(
                    f"Network error requesting {method.upper()} {full_url}: {exc}",
                    url=full_url,
                ) from exc

            if on_response_headers is not None:
                on_response_headers(resp.headers)

            if 200 <= resp.status_code < 300:
                return resp

            if resp.status_code in RETRYABLE_STATUS_CODES and attempt < self._max_retries:
                retry_after = parse_retry_after(resp.header("Retry-After"))
                delay = self._compute_backoff(attempt, retry_after=retry_after)
                if self._rate_limiter is not None and retry_after is not None:
                    self._rate_limiter.defer(retry_after)
                self._sleeper(delay)
                continue

            snippet = resp.text()[:500]
            raise HttpError(
                f"HTTP {resp.status_code} from {method.upper()} {full_url}: {snippet}",
                status_code=resp.status_code,
                url=full_url,
                response_body=snippet,
                headers=resp.headers,
            )

        raise HttpError(
            f"Exhausted retries for {method.upper()} {full_url}: {last_network_exc}",
            url=full_url,
        )

    def _compute_backoff(self, attempt: int, *, retry_after: float | None) -> float:
        if retry_after is not None and retry_after > 0:
            return retry_after + self._jitter_fn(0.05, 0.25)
        exp = self._base_backoff * (2**attempt)
        return min(30.0, exp + self._jitter_fn(0.0, 0.35 * exp))
