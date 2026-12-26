"""Model-to-provider inference and context-window discovery.

Provider presets describe endpoints, not every model those endpoints serve.
This module fills that gap without adding a runtime dependency: known model
families have conservative local context windows, and a configured endpoint can
supply richer metadata through its model-list API when asked.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Iterator, Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx2

from ..config import provider_api_key
from ..httpclient import build_client, build_headers

_MAX_MODEL_LIST_BYTES = 8 * 1024 * 1024
_DEFAULT_DISCOVERY_SECONDS = 6.0
_CONTEXT_SUFFIX = re.compile(r"\[(?P<size>\d+(?:\.\d+)?)(?P<unit>[kKmM])\]$")
_HUMAN_NUMBER = re.compile(
    r"^\s*(?P<size>\d+(?:[.,]\d+)?)\s*(?P<unit>[kKmM])?"
    r"(?:\s*(?:tokens?|上下文))?\s*$",
    re.IGNORECASE,
)

# A slash prefix is a strong provider hint. Aliases cover common model-family
# names without changing the explicit ``provider/model`` syntax.
_PROVIDER_ALIASES = {
    "alibaba": "dashscope",
    "anthropic-ai": "anthropic",
    "deepseek-ai": "deepseek",
    "google-ai": "google",
    "google-gemini": "google",
    "meta-llama": "",
    "moonshot-ai": "moonshot",
    "moonshotai": "moonshot",
    "qwen": "dashscope",
    "x-ai": "xai",
    "xai-org": "xai",
    "z-ai": "zhipu",
}

# Patterns are matched against the model ID (and its final slash component for
# aggregator IDs) in order. Values are deliberately conservative: compaction is
# safer with an early estimate than with a window the endpoint cannot accept.
_CONTEXT_RULES: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"(?:^|/)gpt-4\.1(?:$|[-.:])"), 1_047_576),
    (re.compile(r"(?:^|/)gpt-5(?:$|[-.:])"), 400_000),
    (re.compile(r"(?:^|/)(?:o1|o3|o4)(?:$|[-.:])"), 200_000),
    (re.compile(r"(?:^|/)gpt-oss(?:$|[-.:])"), 131_072),
    (re.compile(r"(?:^|/)gpt-4o(?:$|[-.:])"), 128_000),
    (re.compile(r"(?:^|/)gpt-4(?:$|[-.:])"), 128_000),
    (re.compile(r"(?:^|/)claude(?:$|[-.:])"), 200_000),
    (re.compile(r"(?:^|/)gemini(?:$|[-.:])"), 1_048_576),
    (re.compile(r"(?:^|/)deepseek(?:$|[-.:])"), 1_000_000),
    (re.compile(r"(?:^|/)grok(?:$|[-.:])"), 256_000),
    (re.compile(r"(?:^|/)kimi(?:$|[-.:])"), 256_000),
    (re.compile(r"(?:^|/)qwen(?:$|[-.:\d])"), 128_000),
    (re.compile(r"(?:^|/)glm(?:$|[-.:\d])"), 128_000),
    (re.compile(r"(?:^|/)llama-4(?:$|[-.:])"), 1_048_576),
    (re.compile(r"(?:^|/)llama(?:$|[-.:\d])"), 128_000),
    (
        re.compile(
            r"(?:^|/)(?:mistral|ministral|codestral|devstral|magistral|"
            r"pixtral)(?:$|[-.:])"
        ),
        128_000,
    ),
    (re.compile(r"(?:^|/)command(?:$|[-.:])"), 128_000),
    (re.compile(r"(?:^|/)sonar(?:$|[-.:])"), 128_000),
    (re.compile(r"(?:^|/)(?:minimax|abab)(?:$|[-.:])"), 1_000_000),
    (re.compile(r"(?:^|/)step(?:$|[-.:])"), 128_000),
    (re.compile(r"(?:^|/)doubao(?:$|[-.:])"), 128_000),
    (re.compile(r"(?:^|/)hunyuan(?:$|[-.:])"), 128_000),
    (re.compile(r"(?:^|/)yi(?:$|[-.:])"), 128_000),
)

_PROVIDER_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^gpt-|^chatgpt-|^o[1-9](?:$|[-.:])"), "openai"),
    (re.compile(r"^claude-"), "anthropic"),
    (re.compile(r"^gemini-"), "google"),
    (re.compile(r"^deepseek-"), "deepseek"),
    (re.compile(r"^grok-"), "xai"),
    (re.compile(r"^kimi-|^moonshot-"), "moonshot"),
    (re.compile(r"^glm-"), "zhipu"),
    (re.compile(r"^qwen"), "dashscope"),
    (
        re.compile(r"^(?:mistral|ministral|codestral|devstral|magistral|pixtral)-"),
        "mistral",
    ),
    (re.compile(r"^command-"), "cohere"),
    (re.compile(r"^sonar-|^pplx-"), "perplexity"),
    (re.compile(r"^baichuan"), "baichuan"),
    (re.compile(r"^hunyuan"), "hunyuan"),
    (re.compile(r"^doubao"), "volcengine"),
    (re.compile(r"^(?:minimax|abab)"), "minimax"),
    (re.compile(r"^step-"), "stepfun"),
    (re.compile(r"^yi-"), "yi"),
)

_CONTEXT_FIELDS = {
    "contextwindow",
    "contextlength",
    "maxcontextlength",
    "maxmodellen",
    "maxinputtokens",
    "inputtokenlimit",
    "nctx",
    "nctxtrain",
}
_MODEL_ID_FIELDS = ("id", "model", "model_id", "modelid", "name")
_ENDPOINT_SUFFIXES = (
    "/chat/completions",
    "/responses",
    "/messages",
    "/completions",
)


def _provider_names(providers: Mapping[str, Any]) -> set[str]:
    return {str(name) for name in providers}


def configured_provider_for_prefix(
    prefix: str,
    providers: Mapping[str, Any],
) -> str | None:
    """Resolve an explicit provider prefix, including known family aliases."""
    lowered = prefix.strip().lower()
    names = _provider_names(providers)
    if lowered in names:
        return lowered
    alias = _PROVIDER_ALIASES.get(lowered)
    return alias if alias in names else None


def infer_provider_name(
    model: str,
    providers: Mapping[str, Any],
    *,
    current: str | None = None,
) -> str | None:
    """Return the configured provider a bare model ID most likely belongs to.

    A configured slash prefix wins. For a bare ID, known model families select
    their direct vendor preset. Unknown IDs stay with ``current`` when it is a
    configured provider, so arbitrary gateway model names remain usable.
    """
    value = model.strip()
    if not value:
        return None
    if "/" in value:
        prefix, remainder = value.split("/", 1)
        if remainder:
            configured = configured_provider_for_prefix(prefix, providers)
            if configured is not None:
                return configured

    lowered = value.casefold().lstrip("@")
    for pattern, provider in _PROVIDER_RULES:
        if pattern.search(lowered) and provider in providers:
            return provider
    if current in providers:
        return str(current)
    return None


def model_part(value: str, providers: Mapping[str, Any]) -> str:
    """Strip a recognized ``provider/`` prefix from a model selector."""
    text = value.strip()
    if "/" not in text:
        return text
    prefix, remainder = text.split("/", 1)
    if not remainder:
        return text
    if configured_provider_for_prefix(prefix, providers) is not None:
        return remainder.strip()
    return text


def context_window_for_model(model: str, *, provider: str | None = None) -> int | None:
    """Return a local context-window estimate for a model ID.

    The estimate is only a fallback. Remote metadata is preferred when the
    endpoint exposes it, and an explicitly configured provider value still wins
    at construction time.
    """
    value = model.strip().casefold()
    suffix = _CONTEXT_SUFFIX.search(value)
    if suffix is not None:
        multiplier = 1_000 if suffix.group("unit").lower() == "k" else 1_000_000
        return max(1, int(float(suffix.group("size")) * multiplier))
    if not value:
        return None
    candidates = (value, value.rsplit("/", 1)[-1])
    for candidate in candidates:
        for pattern, window in _CONTEXT_RULES:
            if pattern.search(candidate):
                return window
    # A provider can still make its familiar family default useful when the
    # selected model has a proprietary name.
    provider_defaults = {
        "deepseek": 1_000_000,
        "google": 1_048_576,
        "xai": 256_000,
        "moonshot": 256_000,
    }
    return provider_defaults.get((provider or "").casefold())


def _coerce_context_window(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        if not math.isfinite(value) or value < 1:
            return None
        return int(value)
    if not isinstance(value, str):
        return None
    match = _HUMAN_NUMBER.match(value)
    if match is None:
        return None
    number = float(match.group("size").replace(",", "."))
    unit = (match.group("unit") or "").lower()
    multiplier = 1_000 if unit == "k" else 1_000_000 if unit == "m" else 1
    window = int(number * multiplier)
    return window if window > 0 else None


def _context_from_mapping(value: Mapping[str, Any]) -> int | None:
    for key, item in value.items():
        normalized = re.sub(r"[^a-z]", "", str(key).casefold())
        if normalized in _CONTEXT_FIELDS or normalized.endswith("contextlength"):
            window = _coerce_context_window(item)
            if window is not None:
                return window
    for key in (
        "metadata",
        "meta",
        "model_info",
        "modelInfo",
        "limits",
        "top_provider",
    ):
        nested = value.get(key)
        if isinstance(nested, Mapping):
            window = _context_from_mapping(nested)
            if window is not None:
                return window
    return None


def _same_model(left: str, right: str) -> bool:
    def normalize(value: str) -> str:
        lowered = value.strip().casefold()
        return lowered.removeprefix("models/")

    return normalize(left) == normalize(right)


def _walk_mappings(value: Any, *, depth: int = 0) -> Iterator[Mapping[str, Any]]:
    if depth > 5:
        return
    if isinstance(value, Mapping):
        yield value
        for key in ("data", "models", "model_info", "modelInfo", "meta"):
            nested = value.get(key)
            if isinstance(nested, (Mapping, list)):
                yield from _walk_mappings(nested, depth=depth + 1)
    elif isinstance(value, list):
        for item in value[:10_000]:
            yield from _walk_mappings(item, depth=depth + 1)


def context_window_from_payload(payload: Any, model: str) -> int | None:
    """Extract one model's context window from a model-list response."""
    exact: list[Mapping[str, Any]] = []
    for record in _walk_mappings(payload):
        for key in _MODEL_ID_FIELDS:
            identifier = record.get(key)
            if isinstance(identifier, str) and _same_model(identifier, model):
                exact.append(record)
                break
    for record in exact:
        window = _context_from_mapping(record)
        if window is not None:
            return window
    # Some APIs wrap a single model record without an ID, or return the record
    # itself at the top level.
    if isinstance(payload, Mapping) and not exact:
        return _context_from_mapping(payload)
    return None


def _api_root(base_url: str) -> str:
    parsed = urlsplit(base_url.rstrip("/"))
    path = parsed.path.rstrip("/")
    for suffix in _ENDPOINT_SUFFIXES:
        if path.endswith(suffix):
            path = path[: -len(suffix)].rstrip("/")
            break
    return urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, ""))


def _models_url(base_url: str) -> str:
    root = _api_root(base_url)
    parsed = urlsplit(root)
    path = parsed.path.rstrip("/")
    return urlunsplit(
        (parsed.scheme, parsed.netloc, f"{path}/models", parsed.query, "")
    )


def _native_model_requests(
    provider: str,
    config: Mapping[str, Any],
    model: str,
) -> list[tuple[str, str, dict[str, Any] | None]]:
    """Return non-standard metadata endpoints used by common local servers."""
    base_url = str(config.get("base_url") or "")
    parsed = urlsplit(base_url)
    host = (parsed.hostname or "").casefold()
    port = parsed.port
    requests: list[tuple[str, str, dict[str, Any] | None]] = []
    local = host in {"127.0.0.1", "localhost", "::1"}
    if provider == "ollama" or (local and port == 11434):
        root = urlunsplit((parsed.scheme, parsed.netloc, "/api/show", "", ""))
        requests.append(("POST", root, {"model": model}))
    if provider == "lmstudio" or (local and port == 1234):
        root = urlunsplit((parsed.scheme, parsed.netloc, "/api/v0/models", "", ""))
        requests.append(("GET", root, None))
    return requests


def _read_bounded_json(
    response: httpx2.Response,
    *,
    deadline: float | None = None,
) -> Any:
    """Read one metadata response within both its byte and time budgets."""
    body = bytearray()
    for chunk in response.iter_bytes():
        if deadline is not None and time.monotonic() >= deadline:
            return None
        if len(body) + len(chunk) > _MAX_MODEL_LIST_BYTES:
            return None
        body.extend(chunk)
    if deadline is not None and time.monotonic() >= deadline:
        return None
    try:
        return json.loads(body)
    except (RecursionError, ValueError):
        return None


def fetch_model_context(
    provider: str,
    config: Mapping[str, Any],
    model: str,
    *,
    transport: httpx2.BaseTransport | None = None,
    timeout_seconds: float = _DEFAULT_DISCOVERY_SECONDS,
) -> int | None:
    """Best-effort context-window lookup against a provider's model metadata.

    Discovery never follows redirects and never retries, so a broken or slow
    metadata endpoint costs one bounded request rather than delaying every
    chat turn. Failures intentionally return ``None``.
    """
    base_url = str(config.get("base_url") or "").strip()
    if not base_url or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        return None
    api_key = provider_api_key(dict(config))
    key_env = config.get("api_key_env")
    raw_headers = config.get("headers")
    if isinstance(api_key, str) and "${" in api_key:
        return None
    if isinstance(raw_headers, dict) and any(
        isinstance(value, str) and "${" in value for value in raw_headers.values()
    ):
        return None
    if (
        not api_key
        and isinstance(key_env, str)
        and key_env
        and config.get("require_api_key", True)
    ):
        return None

    protocol = str(config.get("protocol") or "openai_chat")
    headers = build_headers(api_key, raw_headers)
    if protocol == "anthropic_messages":
        custom_names = {
            str(key).casefold() for key in raw_headers if isinstance(raw_headers, dict)
        }
        if api_key and "x-api-key" not in custom_names:
            headers["x-api-key"] = api_key
        if "authorization" not in custom_names:
            headers.pop("Authorization", None)
        if "anthropic-version" not in custom_names:
            headers["anthropic-version"] = "2023-06-01"

    try:
        requests: list[tuple[str, str, dict[str, Any] | None]] = [
            ("GET", _models_url(base_url), None)
        ]
        for request in _native_model_requests(provider, config, model):
            if request not in requests:
                requests.append(request)
        client = build_client(
            base_url=base_url,
            headers=headers,
            timeout=timeout_seconds,
            transport=transport,
            trust_env=config.get("trust_env"),
        )
    except (httpx2.InvalidURL, OSError, TypeError, ValueError):
        return None
    deadline = time.monotonic() + timeout_seconds
    try:
        for method, url, body in requests:
            response: httpx2.Response | None = None
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                request = client.build_request(
                    method,
                    url,
                    json=body,
                    timeout=httpx2.Timeout(
                        remaining,
                        connect=min(20.0, remaining),
                    ),
                )
                response = client.send(request, stream=True)
                if response.status_code != 200:
                    continue
                payload = _read_bounded_json(response, deadline=deadline)
                window = context_window_from_payload(payload, model)
                if window is not None:
                    return window
            except (
                httpx2.HTTPError,
                httpx2.InvalidURL,
                OSError,
                RecursionError,
                TypeError,
                ValueError,
            ):
                continue
            finally:
                if response is not None:
                    response.close()
    finally:
        client.close()
    return None


__all__: list[str] = []
