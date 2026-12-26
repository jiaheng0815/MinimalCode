"""Shared HTTP client construction and connection-retry policy.

The provider, web, and vision clients all speak HTTP to a configured endpoint,
so they share two decisions: which proxy settings apply, and how a request that
never produced a response is retried. Both used to be copied per client, which
is how a proxy bug could exist in one copy and not the others.
"""

from __future__ import annotations

import ipaddress
import json
import math
import socket
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx2

from . import __version__
from .errors import ToolError

# A request that never produced a response is safe to repeat: the provider did
# not start a billable generation, so a dropped keep-alive or a proxy reset is
# worth retrying. Failures after streaming starts are handled by the callers and
# are never retried, because the answer may already have been shown or billed.
CONNECTION_ATTEMPTS = 11  # the first try plus 10 retries
CONNECTION_BACKOFF_SECONDS = 0.5
CONNECTION_BACKOFF_CAP_SECONDS = 8.0
RETRYABLE_CONNECTION_ERRORS = (
    httpx2.ConnectError,
    httpx2.ConnectTimeout,
    httpx2.RemoteProtocolError,
)

_BODY_CHUNK_BYTES = 64 * 1024
_MAX_JSON_RESPONSE_BYTES = 8 * 1024 * 1024
_MAX_ERROR_RESPONSE_BYTES = 4 * 1024


def _read_response_body(
    response: httpx2.Response,
    *,
    limit: int,
    deadline: float,
    label: str,
    monotonic: Callable[[], float] | None = None,
) -> bytes:
    """Buffer a streamed response under one byte cap and absolute deadline.

    The cap is checked before extending the buffer, including when a custom
    transport yields a chunk larger than the requested size. Callers own the
    response and close it in a ``finally`` block on both success and failure.
    """
    clock = monotonic or time.monotonic
    body = bytearray()
    if clock() >= deadline:
        raise httpx2.ReadError(
            f"{label} response exceeded timeout_seconds: "
            "the absolute deadline was reached"
        )
    try:
        for chunk in response.iter_bytes(chunk_size=_BODY_CHUNK_BYTES):
            if clock() >= deadline:
                raise httpx2.ReadError(
                    f"{label} response exceeded timeout_seconds: "
                    "the absolute deadline was reached"
                )
            size = len(body) + len(chunk)
            if size > limit:
                raise httpx2.ReadError(
                    f"{label} response exceeded the {limit}-byte body limit"
                )
            body.extend(chunk)
        if clock() >= deadline:
            raise httpx2.ReadError(
                f"{label} response exceeded timeout_seconds: "
                "the absolute deadline was reached"
            )
    except OSError as exc:
        raise httpx2.ReadError(f"{label} response read failed: {exc}") from exc
    return bytes(body)


def connection_backoff(attempt: int) -> float:
    """Return capped exponential backoff for a zero-based retry attempt."""
    delay = CONNECTION_BACKOFF_SECONDS * (2**attempt)
    return min(delay, CONNECTION_BACKOFF_CAP_SECONDS)


def join_url_path(base_url: str, path: str) -> str:
    """Append a path segment before any query string or fragment."""
    parsed = urlsplit(base_url)
    base_path = parsed.path.rstrip("/")
    suffix = path.strip("/")
    joined = f"{base_path}/{suffix}" if suffix else base_path
    return urlunsplit(
        (parsed.scheme, parsed.netloc, joined, parsed.query, parsed.fragment)
    )


def is_loopback_url(url: str) -> bool:
    """Return True when ``url`` targets this machine.

    Environment proxies are routinely configured for remote traffic (Clash on
    ``127.0.0.1:7897``, corporate MITM proxies, and so on). Sending a request for
    ``http://127.0.0.1:11434`` to such a proxy cannot work: a stopped local proxy
    turns every local-provider call into a 502, and a running one has no route to
    the caller's loopback interface. Loopback endpoints therefore opt out of
    environment proxies unconditionally, which is also why the network-failure
    tests no longer depend on the host having no proxy configured.
    """
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return False
    if not host:
        return False
    lowered = host.lower().rstrip(".")
    if lowered == "localhost" or lowered.endswith(".localhost"):
        return True
    if lowered == "0.0.0.0":
        # Connecting to the wildcard address reaches this machine on the
        # platforms where it is accepted, so a proxy would break it the same
        # way it breaks 127.0.0.1.
        return True
    try:
        address = ipaddress.ip_address(lowered)
    except ValueError:
        # ``inet_aton`` accepts the same abbreviated, integer, hexadecimal, and
        # octal IPv4 spellings that the socket layer accepts. It is a numeric
        # parser only: unlike ``getaddrinfo``, it never performs a DNS lookup.
        try:
            address = ipaddress.IPv4Address(socket.inet_aton(lowered))
        except (OSError, ValueError):
            return False
    return address.is_loopback or (
        isinstance(address, ipaddress.IPv4Address) and address.is_unspecified
    )


def merge_headers(*sources: Any) -> dict[str, Any]:
    """Merge header mappings left to right, letting later entries win."""
    merged: dict[str, Any] = {}
    for source in sources:
        if isinstance(source, dict):
            merged.update(source)
    return merged


def build_headers(api_key: str | None, custom: Any) -> dict[str, str]:
    """Build request headers, honouring a caller-supplied Authorization."""
    headers = {
        "Content-Type": "application/json",
        "User-Agent": f"MinimalCode/{__version__}",
    }
    if isinstance(custom, dict):
        headers.update({str(key): str(value) for key, value in custom.items()})
    if api_key and not any(key.lower() == "authorization" for key in headers):
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def resolve_trust_env(
    base_url: str,
    *,
    transport: httpx2.BaseTransport | None,
    configured: Any,
) -> bool:
    """Decide whether environment proxy settings apply to this client.

    An explicit transport means the caller injected the connection (tests and
    embedders); proxy mounts would silently shadow it, so they stay off unless
    asked for. Otherwise loopback targets ignore the environment, and everything
    else keeps the previous default of honouring it.
    """
    if isinstance(configured, bool):
        return configured
    if transport is not None:
        return False
    return not is_loopback_url(base_url)


def build_client(
    *,
    base_url: str,
    headers: dict[str, str],
    timeout: float,
    transport: httpx2.BaseTransport | None = None,
    trust_env: Any = None,
) -> httpx2.Client:
    """Build one pooled client with the shared timeout and proxy policy.

    Redirects are never followed automatically for JSON API calls. A 307/308
    replays the complete request body (conversation, tool output, image data)
    at the new origin, and httpx2 only strips ``Authorization`` on a cross
    origin redirect; ``x-api-key`` and custom credential headers survive.
    Callers surface a 3xx response as a provider error instead.
    """
    # The scalar timeout bounds a whole generation; capping the connect phase
    # keeps an unreachable host from spending that entire budget on a SYN.
    return httpx2.Client(
        timeout=httpx2.Timeout(timeout, connect=min(20.0, timeout)),
        headers=headers,
        transport=transport,
        follow_redirects=False,
        trust_env=resolve_trust_env(
            base_url, transport=transport, configured=trust_env
        ),
    )


def request_json(
    client: httpx2.Client,
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    *,
    label: str,
    timeout: float,
    deadline: float | None = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Send one JSON request and parse the object, retrying connect failures.

    ``deadline`` is an absolute ``time.monotonic()`` value bounding the whole
    call, including backoff sleeps; it defaults to one ``timeout`` window. Only
    failures raised before a response arrives are retried.
    """
    budget_end = deadline if deadline is not None else time.monotonic() + timeout
    attempts = 0
    last_error: httpx2.HTTPError | None = None
    last_status: int | None = None
    status_retried = False
    while attempts < CONNECTION_ATTEMPTS:
        remaining = budget_end - time.monotonic()
        if remaining <= 0:
            break
        attempts += 1
        response: httpx2.Response | None = None
        response_received = False
        try:
            try:
                request_kwargs: dict[str, Any] = {
                    "timeout": httpx2.Timeout(remaining, connect=min(20.0, remaining)),
                }
                if payload is not None:
                    request_kwargs["json"] = payload
                if params is not None:
                    request_kwargs["params"] = params
                if headers is not None:
                    request_kwargs["headers"] = headers
                request = client.build_request(method, url, **request_kwargs)
            except (RecursionError, TypeError, ValueError) as exc:
                raise ToolError(
                    f"provider {label} request serialization failed: {exc}"
                ) from exc
            response = client.send(request, stream=True)
            response_received = True
            if response.status_code in {429, 503} and not status_retried:
                status_retried = True
                status_code = response.status_code
                last_status = status_code
                try:
                    requested_delay = float(response.headers.get("Retry-After", "1"))
                    if not math.isfinite(requested_delay):
                        requested_delay = 1.0
                    delay = min(max(requested_delay, 0.2), 5.0)
                except ValueError:
                    delay = 1.0
                response.close()
                response = None
                remaining = budget_end - time.monotonic()
                if remaining <= 0:
                    # The single status retry needs time to run; without it the
                    # final message would report a connection error that never
                    # happened ("after 1 attempts: None") and drop the status.
                    raise ToolError(
                        f"provider {label} request failed with HTTP {status_code} "
                        "and no time was left to retry"
                    )
                time.sleep(min(delay, remaining))
                continue
            if 300 <= response.status_code < 400:
                location = response.headers.get("Location", "")
                raise ToolError(
                    f"provider {label} request was redirected to "
                    f"{location or 'another location'}; refusing to forward "
                    "credentials and request data"
                )
            if response.status_code >= 400:
                body = _read_response_body(
                    response,
                    limit=_MAX_ERROR_RESPONSE_BYTES,
                    deadline=budget_end,
                    label=f"provider {label}",
                    monotonic=time.monotonic,
                )
                detail = body.decode("utf-8", errors="replace")[:2000]
                raise ToolError(
                    f"provider {label} request failed with HTTP "
                    f"{response.status_code}: {detail}"
                )
            body = _read_response_body(
                response,
                limit=_MAX_JSON_RESPONSE_BYTES,
                deadline=budget_end,
                label=f"provider {label}",
                monotonic=time.monotonic,
            )
            try:
                data = json.loads(body)
            except (ValueError, RecursionError) as exc:
                raise ToolError(
                    f"provider {label} request returned invalid JSON"
                ) from exc
        except RETRYABLE_CONNECTION_ERRORS as exc:
            if response_received:
                # A protocol failure after headers may be a partial, billable
                # answer. Never issue a second POST once a Response exists.
                raise ToolError(
                    f"provider {label} response read failed: {exc}"
                ) from exc
            last_error = exc
            if attempts >= CONNECTION_ATTEMPTS:
                break
            remaining = budget_end - time.monotonic()
            if remaining <= 0:
                break
            delay = min(connection_backoff(attempts - 1), remaining)
            if delay > 0:
                time.sleep(delay)
            continue
        except (httpx2.HTTPError, httpx2.InvalidURL) as exc:
            operation = (
                "response read failed" if response_received else "request failed"
            )
            raise ToolError(f"provider {label} {operation}: {exc}") from exc
        finally:
            if response is not None:
                response.close()
        if not isinstance(data, dict):
            raise ToolError(f"provider {label} request returned an invalid response")
        return data
    if attempts == 0:
        # The budget was already spent before the first request; reporting
        # "after 0 attempts: None" hid that and printed a literal None.
        raise ToolError(
            f"provider {label} request timed out before the first attempt: "
            "the request budget was already spent"
        )
    if last_error is None and last_status is not None:
        raise ToolError(
            f"provider {label} request failed with HTTP {last_status} "
            "and no time was left to retry"
        )
    raise ToolError(
        f"provider {label} request failed after {attempts} attempts: {last_error}"
    ) from last_error


def post_json(
    client: httpx2.Client,
    url: str,
    payload: dict[str, Any],
    *,
    label: str,
    timeout: float,
    deadline: float | None = None,
) -> dict[str, Any]:
    """POST a JSON body and return the parsed object, retrying connect failures."""
    return request_json(
        client,
        "POST",
        url,
        payload,
        label=label,
        timeout=timeout,
        deadline=deadline,
    )


def get_json(
    client: httpx2.Client,
    url: str,
    *,
    label: str,
    timeout: float,
    deadline: float | None = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """GET a JSON object, retrying connect failures under one deadline."""
    return request_json(
        client,
        "GET",
        url,
        label=label,
        timeout=timeout,
        deadline=deadline,
        params=params,
        headers=headers,
    )


__all__ = [
    "CONNECTION_ATTEMPTS",
    "CONNECTION_BACKOFF_CAP_SECONDS",
    "CONNECTION_BACKOFF_SECONDS",
    "RETRYABLE_CONNECTION_ERRORS",
    "build_client",
    "build_headers",
    "connection_backoff",
    "get_json",
    "is_loopback_url",
    "merge_headers",
    "post_json",
    "request_json",
    "resolve_trust_env",
]
