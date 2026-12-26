from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit

import httpx2

from .config import provider_api_key
from .errors import ConfigError, ToolError
from .httpclient import (
    build_client,
    build_headers,
    get_json,
    join_url_path,
    merge_headers,
    post_json,
    resolve_trust_env,
)

_MAX_NESTED_ITEMS = 32
_DEFAULT_WEB_TIMEOUT = 60.0
_DEFAULT_COUNT = 10
_DEFAULT_MAX_COUNT = 20
_DEFAULT_MAX_CONTENT_CHARS = 120_000

# Adapter defaults. A top-level `web_tools.providers.<name>` block normally
# spells these out, but a small custom block can inherit them.
_DEFAULT_BASES = {
    "deepseek": "https://api.deepseek.com/v1/tools",
    "tavily": "https://api.tavily.com",
    "brave": "https://api.search.brave.com/res/v1",
    "serper": "https://google.serper.dev",
    "exa": "https://api.exa.ai",
    "bocha": "https://api.bochaai.com/v1",
    "jina": "https://s.jina.ai",
    "searxng": "",
    "generic": "",
}
_SEARCH_PATHS = {
    "deepseek": "search",
    "generic": "",
    "tavily": "search",
    "brave": "web/search",
    "serper": "search",
    "exa": "search",
    "bocha": "web-search",
    "jina": "",
    "searxng": "search",
}
_FETCH_PATHS = {
    "deepseek": "fetch",
    "generic": "",
    "tavily": "extract",
    "brave": "",
    "serper": "",
    "exa": "contents",
    "bocha": "",
    "jina": "",
    "searxng": "",
}


@dataclass(frozen=True)
class WebRoute:
    """Which web path one session should use.

    ``server`` means the active DeepSeek API provider declares its own free
    ``deepseek_web_search`` / ``deepseek_read_url`` tools. ``client`` means the
    local ``web_search`` / ``web_fetch`` functions call a configured vendor.
    """

    mode: str
    provider: str = ""
    config: dict[str, Any] = field(default_factory=dict)
    server_tools: tuple[str, ...] = ()
    paid: bool = False
    reason: str = ""


class _PageTextExtractor(HTMLParser):
    """Small HTML-to-text fallback used only when a vendor has no fetch API."""

    _SKIP = frozenset({"script", "style", "noscript", "svg", "template"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self._title: list[str] = []
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered in self._SKIP:
            self._skip_depth += 1
        elif lowered == "title":
            self._in_title = True
        elif lowered in {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._text.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif lowered == "title":
            self._in_title = False
        elif lowered in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._text.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_title:
            self._title.append(data)
        else:
            self._text.append(data)

    def result(self) -> tuple[str, str]:
        title = " ".join("".join(self._title).split())
        lines = [" ".join(line.split()) for line in "".join(self._text).splitlines()]
        text = "\n".join(line for line in lines if line)
        return title, text


class ProviderWebClient:
    """Configurable provider-backed web search and page fetching.

    Accepts both the 1.x ``provider_config["web_tools"]`` shape and the new
    flattened ``web_tools.providers.<name>`` block. The flattened block selects
    an adapter through ``kind`` and carries its own credential; this is what
    lets web search run independently of the chat vendor.
    """

    def __init__(
        self,
        name: str,
        config: dict[str, Any],
        *,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        self.name = name
        self.enabled = False
        self.default_count = 0
        self.max_count = 0
        self.max_content_chars = 0
        self.default_need_content = False
        self.min_rerank_score = 0.0
        self.paid = False
        self.kind = "generic"
        self._search_path = ""
        self._fetch_path = ""
        self._client: httpx2.Client | None = None
        self._fetch_client: httpx2.Client | None = None
        self._transport = transport
        self._trust_env: Any = None
        self._api_key: str | None = None
        self._custom_auth = False

        legacy_web = config.get("web_tools")
        if isinstance(legacy_web, dict):
            web = legacy_web
            provider_config = config
            default_enabled = False
        else:
            web = config
            provider_config = {}
            default_enabled = True

        if not isinstance(web, dict):
            raise ToolError(f"provider {name!r} web_tools must be an object")
        enabled = web.get("enabled", default_enabled)
        if not isinstance(enabled, bool):
            raise ToolError(f"provider {name!r} web_tools.enabled must be a boolean")
        if not enabled:
            return

        self.kind = str(
            web.get("kind") or (name if name in _DEFAULT_BASES else "generic")
        )
        if self.kind not in _DEFAULT_BASES:
            raise ToolError(
                f"provider {name!r} has unsupported web_tools.kind {self.kind!r}"
            )
        # The local DeepSeek adapter is the paid standalone API: the free path
        # never creates this client, it stays on the chat provider's server
        # tools. Another caller can still override the informational flag.
        self.paid = self.kind == "deepseek"

        base_url = str(web.get("base_url") or _DEFAULT_BASES[self.kind] or "").rstrip(
            "/"
        )
        try:
            parsed = urlsplit(base_url)
            hostname = parsed.hostname
            _ = parsed.port
        except ValueError as exc:
            raise ToolError(
                f"provider {name!r} has an invalid web_tools.base_url: {exc}"
            ) from exc
        if parsed.scheme not in {"http", "https"} or not hostname:
            raise ToolError(f"provider {name!r} has an invalid web_tools.base_url")

        search_path = web.get("search_path")
        if search_path in (None, ""):
            search_path = _SEARCH_PATHS[self.kind]
        fetch_path = web.get("fetch_path")
        if fetch_path in (None, ""):
            fetch_path = _FETCH_PATHS[self.kind]
        if legacy_web is not None and any(
            web.get(key) in (None, "")
            for key in (
                "search_path",
                "fetch_path",
                "timeout_seconds",
                "default_count",
                "max_count",
                "max_content_chars",
            )
        ):
            raise ToolError(
                f"provider {name!r} web_tools requires paths, timeout, "
                "counts, and max_content_chars"
            )
        if self.kind == "generic" and (
            web.get("search_path") in (None, "") or web.get("fetch_path") in (None, "")
        ):
            raise ToolError(
                f"provider {name!r} web_tools requires search_path and fetch_path"
            )
        self._search_path = str(search_path).strip("/")
        self._fetch_path = str(fetch_path).strip("/")

        try:
            timeout = float(web.get("timeout_seconds", _DEFAULT_WEB_TIMEOUT))
            self.default_count = int(web.get("default_count", _DEFAULT_COUNT))
            self.max_count = int(web.get("max_count", _DEFAULT_MAX_COUNT))
            self.max_content_chars = int(
                web.get("max_content_chars", _DEFAULT_MAX_CONTENT_CHARS)
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise ToolError(
                f"provider {name!r} has invalid web_tools numeric settings"
            ) from exc
        if not math.isfinite(timeout) or timeout <= 0:
            raise ToolError(f"provider {name!r} has invalid web_tools timeout")
        if self.default_count < 1 or self.max_count < self.default_count:
            raise ToolError(f"provider {name!r} has invalid web result limits")
        if self.max_content_chars < 1:
            raise ToolError(f"provider {name!r} has invalid max_content_chars")
        self._timeout_seconds = timeout

        try:
            self.default_need_content = bool(web.get("default_need_content", False))
            self.min_rerank_score = float(web.get("min_rerank_score", 0.0))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ToolError(
                f"provider {name!r} has an invalid web_tools.min_rerank_score"
            ) from exc
        if not math.isfinite(self.min_rerank_score) or self.min_rerank_score < 0:
            raise ToolError(
                f"provider {name!r} has an invalid web_tools.min_rerank_score"
            )

        api_key = provider_api_key(web)
        if api_key is None and legacy_web is not None:
            api_key = provider_api_key(provider_config)
        self._api_key = api_key
        custom_headers = merge_headers(
            provider_config.get("headers") if legacy_web is not None else None,
            web.get("headers"),
        )
        self._custom_auth = any(
            str(key).lower() in {"authorization", "x-api-key", "x-subscription-token"}
            for key in custom_headers
        )
        # Credentials are attached per request by the adapter: Bearer for
        # DeepSeek/Tavily/Bocha/Jina, X-API-KEY for Serper, x-api-key for Exa,
        # and X-Subscription-Token for Brave.
        self._client = build_client(
            base_url=base_url,
            headers=build_headers(None, custom_headers),
            timeout=timeout,
            transport=transport,
            trust_env=web.get(
                "trust_env",
                provider_config.get("trust_env") if legacy_web is not None else None,
            ),
        )
        self._endpoint = base_url
        self._trust_env = web.get(
            "trust_env",
            provider_config.get("trust_env") if legacy_web is not None else None,
        )
        self._fetch_base_url = str(
            web.get("fetch_base_url")
            or (
                "https://scrape.serper.dev"
                if self.kind == "serper"
                else "https://r.jina.ai"
                if self.kind == "jina"
                else base_url
            )
        ).rstrip("/")
        self.enabled = True

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
        if self._fetch_client is not None:
            self._fetch_client.close()

    # -- request helpers -------------------------------------------------
    def _auth_headers(self) -> dict[str, str]:
        key = self._api_key
        if not key or self._custom_auth:
            return {}
        if self.kind == "serper":
            return {"X-API-KEY": key}
        if self.kind == "brave":
            return {"X-Subscription-Token": key}
        if self.kind == "exa":
            return {"x-api-key": key}
        return {"Authorization": f"Bearer {key}"}

    def _post_url(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.enabled or self._client is None:
            raise ToolError(f"web tools are not enabled for provider {self.name!r}")
        auth = self._auth_headers()
        if not auth:
            return post_json(
                self._client,
                url,
                payload,
                label="web",
                timeout=self._timeout_seconds,
                deadline=time.monotonic() + self._timeout_seconds,
            )
        from .httpclient import request_json

        return request_json(
            self._client,
            "POST",
            url,
            payload,
            label="web",
            timeout=self._timeout_seconds,
            deadline=time.monotonic() + self._timeout_seconds,
            headers=auth,
        )

    def _get_url(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self.enabled or self._client is None:
            raise ToolError(f"web tools are not enabled for provider {self.name!r}")
        return get_json(
            self._client,
            url,
            label="web",
            timeout=self._timeout_seconds,
            deadline=time.monotonic() + self._timeout_seconds,
            params=params,
            headers=self._auth_headers() or None,
        )

    # -- search ----------------------------------------------------------
    def search(
        self,
        query: str,
        count: int | None = None,
        need_content: bool | None = None,
        ori_question: str | None = None,
        localization: str | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise ToolError(f"web tools are not enabled for provider {self.name!r}")
        if not isinstance(query, str) or not query.strip() or len(query) > 128:
            raise ToolError("query must contain 1-128 characters")
        if count is not None and (
            not isinstance(count, int) or isinstance(count, bool)
        ):
            raise ToolError("count must be an integer")
        if need_content is not None and not isinstance(need_content, bool):
            raise ToolError("need_content must be a boolean")
        if ori_question is not None and not isinstance(ori_question, str):
            raise ToolError("ori_question must be a string or null")
        if localization is not None and not isinstance(localization, str):
            raise ToolError("localization must be a string or null")
        effective_count = self.default_count if count is None else count
        if not 1 <= effective_count <= self.max_count:
            raise ToolError(f"count must be from 1 to {self.max_count}")
        wants_content = (
            self.default_need_content if need_content is None else need_content
        )
        query = query.strip()
        results = self._search_results(
            query,
            effective_count,
            wants_content,
            ori_question,
            localization,
        )
        if not isinstance(results, list):
            raise ToolError("provider web search results must be a list")
        objects = [item for item in results if isinstance(item, dict)]
        normalized = [
            self._normalize_result(self._map_result(item, wants_content))
            for item in objects
        ]
        return {"status": "success", "results": self._rank(normalized, effective_count)}

    def _search_results(
        self,
        query: str,
        count: int,
        need_content: bool,
        ori_question: str | None,
        localization: str | None,
    ) -> Any:
        kind = self.kind
        if kind == "brave":
            params: dict[str, Any] = {"q": query, "count": count}
            if need_content:
                params["extra_snippets"] = 1
            data = self._get_url(
                join_url_path(self._endpoint, self._search_path), params
            )
            web = data.get("web")
            return web.get("results", []) if isinstance(web, dict) else []
        if kind == "searxng":
            data = self._get_url(
                join_url_path(self._endpoint, self._search_path),
                {"q": query, "format": "json"},
            )
            return data.get("results", [])
        if kind == "jina":
            params = {"q": query}
            if self._search_path:
                data = self._get_url(
                    join_url_path(self._endpoint, self._search_path), params
                )
            else:
                data = self._get_url(self._endpoint, params)
            if isinstance(data.get("data"), list):
                return data["data"]
            return data.get("results", [])
        if kind == "tavily":
            payload: dict[str, Any] = {
                "query": query,
                "max_results": count,
                "include_raw_content": need_content,
            }
            if localization:
                payload["country"] = localization
            data = self._post_url(
                join_url_path(self._endpoint, self._search_path), payload
            )
            return data.get("results", [])
        if kind == "serper":
            payload = {"q": query, "num": count}
            if localization:
                payload["gl"] = localization
            data = self._post_url(
                join_url_path(self._endpoint, self._search_path), payload
            )
            if isinstance(data.get("organic"), list):
                return data["organic"]
            return data.get("results", [])
        if kind == "exa":
            payload = {
                "query": query,
                "numResults": count,
                "contents": {"text": need_content},
            }
            data = self._post_url(
                join_url_path(self._endpoint, self._search_path), payload
            )
            return data.get("results", [])
        if kind == "bocha":
            payload = {"query": query, "count": count, "summary": need_content}
            data = self._post_url(
                join_url_path(self._endpoint, self._search_path), payload
            )
            nested = data.get("data")
            if isinstance(nested, dict):
                pages = nested.get("webPages")
                if isinstance(pages, dict) and isinstance(pages.get("value"), list):
                    return pages["value"]
            return data.get("results", [])
        # DeepSeek standalone API and the generic REST contract.
        payload = {"query": query, "count": count, "need_content": need_content}
        if ori_question:
            payload["ori_question"] = ori_question
        if localization:
            payload["localization"] = localization
        data = self._post_url(join_url_path(self._endpoint, self._search_path), payload)
        return data.get("results", [])

    def _map_result(self, item: dict[str, Any], need_content: bool) -> dict[str, Any]:
        result = dict(item)
        title = item.get("title")
        if not isinstance(title, str):
            title = item.get("name") if isinstance(item.get("name"), str) else ""
        url = item.get("url")
        if not isinstance(url, str):
            url = item.get("link") if isinstance(item.get("link"), str) else ""
        content: Any = ""
        if self.kind == "tavily" and need_content and item.get("raw_content"):
            content = item.get("raw_content")
        if not isinstance(content, str) or not content:
            for key in ("content", "snippet", "description", "summary", "text"):
                value = item.get(key)
                if isinstance(value, str) and value:
                    content = value
                    break
        if self.kind == "exa" and isinstance(item.get("highlights"), list):
            highlights = [
                str(part) for part in item["highlights"] if isinstance(part, str)
            ]
            if highlights and not content:
                content = "\n".join(highlights)
        score = item.get("rerank_score")
        if not isinstance(score, (int, float)) or isinstance(score, bool):
            score = item.get("score", 0.0)
        result["title"] = title
        result["url"] = url
        result["content"] = content
        result["rerank_score"] = score
        return result

    def _rank(self, results: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
        """Deduplicate and order results by the provider's relevance score."""
        seen: set[str] = set()
        scored: list[tuple[float, int, dict[str, Any]]] = []
        for index, item in enumerate(results):
            try:
                score = float(item.get("rerank_score") or 0.0)
            except (TypeError, ValueError, OverflowError):
                score = 0.0
            if not math.isfinite(score):
                score = 0.0
            scored.append((score, index, item))
        # `index` keeps the provider's own order for equal scores.
        scored.sort(key=lambda entry: (-entry[0], entry[1]))
        ranked: list[dict[str, Any]] = []
        cap = min(limit, self.max_count)
        for score, _, item in scored:
            url = item.get("url")
            key = url.strip().rstrip("/").lower() if isinstance(url, str) else ""
            if key:
                if key in seen:
                    continue
                seen.add(key)
            if self.min_rerank_score > 0 and score < self.min_rerank_score:
                continue
            ranked.append(item)
            if len(ranked) >= cap:
                break
        return ranked

    def _normalize_result(self, item: dict[str, Any]) -> dict[str, Any]:
        return {key: self._normalize_value(value) for key, value in item.items()}

    def _normalize_value(self, value: Any, depth: int = 0) -> Any:
        if isinstance(value, str):
            if len(value) > self.max_content_chars:
                return value[: self.max_content_chars] + "\n<content truncated>"
            return value
        if depth >= 32:
            return "<nested value omitted>"
        if isinstance(value, dict):
            items = list(value.items())
            normalized = {
                key: self._normalize_value(item, depth + 1)
                for key, item in items[:_MAX_NESTED_ITEMS]
            }
            if len(items) > _MAX_NESTED_ITEMS:
                normalized.setdefault("<truncated>", "<more object keys omitted>")
            return normalized
        if isinstance(value, list):
            normalized = [
                self._normalize_value(item, depth + 1)
                for item in value[:_MAX_NESTED_ITEMS]
            ]
            if len(value) > _MAX_NESTED_ITEMS:
                normalized.append("<more list items omitted>")
            return normalized
        return value

    # -- fetch -----------------------------------------------------------
    def _validate_url(self, url: Any) -> str:
        try:
            parsed = urlsplit(url) if isinstance(url, str) else None
            hostname = parsed.hostname if parsed is not None else None
            if parsed is not None:
                _ = parsed.port
        except ValueError as exc:
            raise ToolError(
                f"url must be an absolute HTTP or HTTPS URL: {exc}"
            ) from exc
        if parsed is None or parsed.scheme not in {"http", "https"} or not hostname:
            raise ToolError("url must be an absolute HTTP or HTTPS URL")
        return url

    def fetch(self, url: str) -> dict[str, Any]:
        if not self.enabled:
            raise ToolError(f"web tools are not enabled for provider {self.name!r}")
        target = self._validate_url(url)
        kind = self.kind
        if kind in {"deepseek", "generic"}:
            data = self._post_url(
                join_url_path(self._endpoint, self._fetch_path), {"url": target}
            )
            title, content = self._fetch_fields(data)
        elif kind == "tavily":
            data = self._post_url(
                join_url_path(self._endpoint, self._fetch_path),
                {"urls": [target], "extract_depth": "basic"},
            )
            results = data.get("results")
            if not isinstance(results, list) or not results:
                failed = data.get("failed_results")
                detail = ""
                if isinstance(failed, list) and failed and isinstance(failed[0], dict):
                    detail = str(failed[0].get("error") or "")
                raise ToolError(
                    "provider web fetch returned no content"
                    + (f": {detail}" if detail else "")
                )
            first = results[0] if isinstance(results[0], dict) else {}
            title_value = first.get("title")
            title = title_value if isinstance(title_value, str) else ""
            content_value = first.get("raw_content")
            if not isinstance(content_value, str):
                content_value = first.get("content")
            content = "" if content_value is None else content_value
            if not isinstance(content, str):
                raise ToolError("provider web fetch content must be a string")
        elif kind == "exa":
            data = self._post_url(
                join_url_path(self._endpoint, self._fetch_path),
                {"urls": [target], "text": True},
            )
            results = data.get("results")
            if not isinstance(results, list) or not results:
                raise ToolError("provider web fetch returned no content")
            first = results[0] if isinstance(results[0], dict) else {}
            title_value = first.get("title")
            title = title_value if isinstance(title_value, str) else ""
            content_value = first.get("text")
            if content_value is None:
                content_value = first.get("content", "")
            if not isinstance(content_value, str):
                raise ToolError("provider web fetch content must be a string")
            content = content_value
        elif kind == "serper":
            data = self._post_url(
                join_url_path(self._fetch_base_url, self._fetch_path),
                {"url": target},
            )
            title_value = data.get("title")
            if not isinstance(title_value, str):
                metadata = data.get("metadata")
                title_value = (
                    metadata.get("title")
                    if isinstance(metadata, dict)
                    and isinstance(metadata.get("title"), str)
                    else ""
                )
            content_value = data.get("text")
            if content_value is None:
                content_value = data.get("content", data.get("markdown", ""))
            if not isinstance(content_value, str):
                raise ToolError("provider web fetch content must be a string")
            title, content = title_value, content_value
        elif kind == "jina":
            data = self._get_url(f"{self._fetch_base_url}/{target}", {})
            nested = data.get("data")
            if not isinstance(nested, dict):
                nested = {}
            title_value = nested.get("title")
            if not isinstance(title_value, str):
                raw_title = data.get("title")
                title_value = raw_title if isinstance(raw_title, str) else ""
            content_value = nested.get("content")
            if content_value is None:
                content_value = data.get("content", "")
            if not isinstance(content_value, str):
                raise ToolError("provider web fetch content must be a string")
            title, content = title_value, content_value
        else:
            title, content = self._fetch_native(target)
        title_truncated = len(title) > self.max_content_chars
        if title_truncated:
            title = title[: self.max_content_chars] + "...<title truncated>"
        truncated = len(content) > self.max_content_chars
        if truncated:
            content = content[: self.max_content_chars] + "\n<content truncated>"
        return {
            "status": "success",
            "title": title,
            "content": content,
            "truncated": truncated or title_truncated,
        }

    def _fetch_fields(self, data: dict[str, Any]) -> tuple[str, str]:
        title = data.get("title")
        if title is None:
            title = ""
        content = data.get("content")
        if content is None:
            content = ""
        if not isinstance(title, str):
            raise ToolError("provider web fetch title must be a string")
        if not isinstance(content, str):
            raise ToolError("provider web fetch content must be a string")
        return title, content

    def _fetch_native(self, url: str) -> tuple[str, str]:
        if self._fetch_client is None:
            headers = build_headers(
                None,
                {
                    "Accept": (
                        "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5"
                    )
                },
            )
            headers.pop("Content-Type", None)
            self._fetch_client = httpx2.Client(
                timeout=httpx2.Timeout(
                    self._timeout_seconds, connect=min(20.0, self._timeout_seconds)
                ),
                headers=headers,
                transport=self._transport,
                follow_redirects=True,
                trust_env=resolve_trust_env(
                    url,
                    transport=self._transport,
                    configured=self._trust_env,
                ),
            )
        if not self.enabled or self._fetch_client is None:
            raise ToolError(f"web tools are not enabled for provider {self.name!r}")
        limit = min(4_000_000, max(65_536, self.max_content_chars * 4))
        body = bytearray()
        try:
            with self._fetch_client.stream("GET", url) as response:
                if response.status_code >= 400:
                    raise ToolError(
                        "provider web fetch failed with HTTP "
                        f"{response.status_code}: {response.reason_phrase}"
                    )
                if 300 <= response.status_code < 400:
                    raise ToolError(
                        "provider web fetch was redirected; refusing to follow"
                    )
                content_type = response.headers.get("content-type", "")
                for chunk in response.iter_bytes():
                    if len(body) + len(chunk) > limit:
                        break
                    body.extend(chunk)
        except ToolError:
            raise
        except (httpx2.HTTPError, httpx2.InvalidURL, OSError) as exc:
            raise ToolError(f"provider web fetch failed: {exc}") from exc
        text = bytes(body).decode("utf-8", errors="replace")
        if "html" in content_type.lower():
            extractor = _PageTextExtractor()
            extractor.feed(text)
            extractor.close()
            title, content = extractor.result()
            return title, content or text
        return "", text


def _legacy_web_route(
    settings: Any,
    provider_name: str | None,
    provider_config: Mapping[str, Any] | None,
) -> WebRoute | None:
    """Translate a 1.x provider-scoped ``web_tools`` block, if still present."""
    raw = getattr(settings, "raw", None)
    if isinstance(raw, dict) and "web_tools" in raw:
        return None
    from .deepseek import READ_URL_TOOL, WEB_SEARCH_TOOL, is_deepseek_api

    candidates: list[tuple[str, dict[str, Any]]] = []
    if isinstance(provider_config, dict):
        candidates.append((provider_name or "", provider_config))
    try:
        from .deepseek import feature_source

        source = feature_source(settings, provider_name)
    except (ConfigError, KeyError, TypeError, ValueError):
        source = None
    if source is not None:
        candidates.append(source)
    for owner, config in candidates:
        block = config.get("web_tools")
        if not isinstance(block, dict) or block.get("enabled") is not True:
            continue
        active_is_deepseek = bool(
            provider_config is not None and is_deepseek_api(dict(provider_config))
        )
        if is_deepseek_api(config) and active_is_deepseek:
            names = []
            server = config.get("server_tools")
            server = server if isinstance(server, dict) else {}
            if server.get("web_search", True) is not False:
                names.append(WEB_SEARCH_TOOL)
            if server.get("read_url", True) is not False:
                names.append(READ_URL_TOOL)
            return WebRoute(
                "server",
                owner or "deepseek",
                {},
                tuple(names),
                paid=False,
            )
        return WebRoute(
            "client",
            owner or "deepseek",
            config,
            (),
            paid=is_deepseek_api(config),
        )
    return None


def _web_provider_config(
    settings: Any,
    name: str,
    raw_block: Any,
    *,
    active_name: str | None,
    active_config: Mapping[str, Any] | None,
    active_is_deepseek: bool,
    allow_missing_key: bool,
) -> dict[str, Any] | None:
    if not isinstance(raw_block, dict) or raw_block.get("enabled") is False:
        return None
    try:
        if hasattr(settings, "web_tools_provider"):
            block = settings.web_tools_provider(name)
        else:  # pragma: no cover - a plain mapping in an embedding
            block = dict(raw_block)
    except ConfigError:
        # A missing credential is a selection detail for auto mode; a broken
        # block or an unresolved placeholder must not be hidden when the user
        # named that vendor explicitly.
        if allow_missing_key:
            raise
        return None
    if block.get("enabled") is False:
        return None
    kind = str(block.get("kind") or name)
    api_key = provider_api_key(block)
    if api_key is None:
        if kind == "deepseek":
            if active_is_deepseek and isinstance(active_config, Mapping):
                api_key = provider_api_key(dict(active_config))
            if api_key is None:
                try:
                    from .deepseek import feature_source

                    source = feature_source(settings, active_name)
                except (ConfigError, KeyError, TypeError, ValueError):
                    source = None
                if source is not None:
                    api_key = provider_api_key(source[1])
        if (
            api_key is None
            and active_name == name
            and isinstance(active_config, Mapping)
        ):
            api_key = provider_api_key(dict(active_config))
    if api_key is None and block.get("require_api_key", True) and not allow_missing_key:
        return None
    if api_key is not None and not block.get("api_key"):
        block["api_key"] = api_key
    return block


def resolve_web_tools(
    settings: Any,
    provider_name: str | None = None,
    provider_config: Mapping[str, Any] | None = None,
) -> WebRoute:
    """Resolve the web search/fetch route for the active chat provider.

    Routing is independent of the chat model, with one deliberate exception:
    a DeepSeek API chat provider using the DeepSeek web provider takes the
    service's built-in free ``deepseek_web_search`` / ``deepseek_read_url``
    path. Every other combination uses the local ``web_search`` / ``web_fetch``
    client, which for DeepSeek means the paid standalone Search/Fetch API.
    """
    from .deepseek import READ_URL_TOOL, WEB_SEARCH_TOOL, is_deepseek_api

    if provider_name is None:
        try:
            provider_name = str(settings.data.get("provider") or "") or None
        except AttributeError:
            provider_name = None
    if provider_config is None and provider_name:
        try:
            _, provider_config = settings.provider_config(provider_name)
        except (ConfigError, KeyError, TypeError, ValueError):
            provider_config = None
    active_is_deepseek = bool(
        isinstance(provider_config, Mapping) and is_deepseek_api(dict(provider_config))
    )
    legacy = _legacy_web_route(settings, provider_name, provider_config)
    if legacy is not None:
        return legacy

    root = getattr(settings, "data", {}).get("web_tools")
    if not isinstance(root, dict):
        return WebRoute("none", reason="web_tools is not configured")
    if root.get("enabled") is False:
        return WebRoute("none", reason="web_tools.enabled is false")
    providers = root.get("providers")
    if not isinstance(providers, dict) or not providers:
        return WebRoute("none", reason="web_tools.providers is empty")
    selected = str(root.get("provider") or "auto")
    chosen: str | None = None
    chosen_block: dict[str, Any] | None = None
    if selected == "auto":
        priority = ["deepseek", *(name for name in providers if name != "deepseek")]
        for name in priority:
            if name not in providers:
                continue
            allow_missing = active_is_deepseek and name == "deepseek"
            block = _web_provider_config(
                settings,
                name,
                providers[name],
                active_name=provider_name,
                active_config=provider_config,
                active_is_deepseek=active_is_deepseek,
                allow_missing_key=allow_missing,
            )
            if block is not None:
                chosen, chosen_block = name, block
                break
        if chosen_block is None:
            return WebRoute("none", reason="no usable web_tools provider")
    else:
        if selected not in providers:
            return WebRoute(
                "none", reason=f"web tools provider {selected!r} is not defined"
            )
        chosen_block = _web_provider_config(
            settings,
            selected,
            providers[selected],
            active_name=provider_name,
            active_config=provider_config,
            active_is_deepseek=active_is_deepseek,
            allow_missing_key=True,
        )
        if chosen_block is None:
            return WebRoute(
                "none", reason=f"web tools provider {selected!r} is disabled"
            )
        chosen = selected
    assert chosen is not None and chosen_block is not None
    kind = str(chosen_block.get("kind") or chosen)
    if kind == "deepseek" and active_is_deepseek:
        server = {}
        if isinstance(provider_config, Mapping):
            raw_server = provider_config.get("server_tools")
            if isinstance(raw_server, dict):
                server = raw_server
        names: list[str] = []
        if server.get("web_search", True) is not False:
            names.append(WEB_SEARCH_TOOL)
        if server.get("read_url", True) is not False:
            names.append(READ_URL_TOOL)
        return WebRoute(
            "server",
            chosen,
            {},
            tuple(names),
            paid=False,
            reason="DeepSeek chat uses the built-in server-side web tools",
        )
    return WebRoute(
        "client",
        chosen,
        chosen_block,
        (),
        paid=kind == "deepseek",
        reason=(
            "DeepSeek standalone Search/Fetch API (paid)"
            if kind == "deepseek"
            else f"{chosen} web tools"
        ),
    )


def create_web_client(
    settings: Any,
    provider_name: str | None = None,
    provider_config: Mapping[str, Any] | None = None,
    *,
    transport: httpx2.BaseTransport | None = None,
) -> tuple[ProviderWebClient | None, WebRoute]:
    """Build the local web client when the resolved route is a client route."""
    route = resolve_web_tools(settings, provider_name, provider_config)
    if route.mode != "client":
        return None, route
    client = ProviderWebClient(route.provider, route.config, transport=transport)
    client.paid = route.paid
    return client, route


__all__ = [
    "ProviderWebClient",
    "WebRoute",
    "create_web_client",
    "resolve_web_tools",
]
