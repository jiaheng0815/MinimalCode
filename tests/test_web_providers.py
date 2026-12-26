"""Top-level web-tool routing, multi-vendor adapters, and free-vs-paid rules."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx2

from minimalcode.config import (
    ConfigError,
    load_settings,
    write_settings_document,
)
from minimalcode.provider import create_provider
from minimalcode.web import ProviderWebClient, create_web_client, resolve_web_tools


def _vendor(
    kind: str,
    base_url: str,
    *,
    api_key: str = "secret",
    **extra: Any,
) -> dict[str, Any]:
    block: dict[str, Any] = {
        "enabled": True,
        "kind": kind,
        "base_url": base_url,
        "api_key": api_key,
        "timeout_seconds": 10,
        "default_count": 3,
        "max_count": 5,
        "max_content_chars": 100,
        "headers": {},
    }
    block.update(extra)
    return block


class WebRoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        env = patch.dict(
            os.environ,
            {
                "DEEPSEEK_API_KEY": "deepseek-key",
                "OPENAI_API_KEY": "openai-key",
            },
            clear=False,
        )
        env.start()
        self.addCleanup(env.stop)

    def _settings(self, document: dict[str, Any] | None = None) -> Any:
        if document is None:
            return load_settings(self.home)
        write_settings_document(document, self.home)
        return load_settings(self.home, require_file=True)

    def test_deepseek_chat_with_deepseek_search_uses_the_free_server_tools(
        self,
    ) -> None:
        settings = self._settings()
        provider, name, _ = create_provider(settings)
        self.addCleanup(provider.close)
        self.assertEqual(
            provider.server_tools,
            ("deepseek_web_search", "deepseek_read_url"),
        )
        route = resolve_web_tools(settings, name, provider.config)
        self.assertEqual(route.mode, "server")
        self.assertFalse(route.paid)
        self.assertEqual(route.provider, "deepseek")
        client, _ = create_web_client(settings, name, provider.config)
        self.assertIsNone(client)

    def test_another_chat_vendor_using_deepseek_search_is_the_paid_client(
        self,
    ) -> None:
        settings = self._settings()
        provider, name, _ = create_provider(
            settings, provider_name="openai", model="gpt-4.1"
        )
        self.addCleanup(provider.close)
        self.assertEqual(provider.server_tools, ())
        route = resolve_web_tools(settings, name, provider.config)
        self.assertEqual(route.mode, "client")
        self.assertTrue(route.paid)
        self.assertEqual(route.provider, "deepseek")
        client, _ = create_web_client(settings, name, provider.config)
        assert client is not None
        self.addCleanup(client.close)
        self.assertEqual(client.kind, "deepseek")
        self.assertTrue(client.paid)

    def test_auto_selection_falls_back_to_another_configured_vendor(self) -> None:
        with patch.dict(
            os.environ,
            {"DEEPSEEK_API_KEY": "", "TAVILY_API_KEY": "tavily-key"},
            clear=False,
        ):
            settings = self._settings()
            provider, name, _ = create_provider(
                settings, provider_name="openai", model="gpt-4.1"
            )
            self.addCleanup(provider.close)
            route = resolve_web_tools(settings, name, provider.config)
        self.assertEqual(route.mode, "client")
        self.assertEqual(route.provider, "tavily")
        self.assertFalse(route.paid)
        self.assertEqual(route.config["api_key"], "tavily-key")

    def test_explicit_tavily_with_deepseek_chat_clears_server_tools(self) -> None:
        settings = self._settings(
            {
                "web_tools": {
                    "provider": "tavily",
                    "providers": {"tavily": {"api_key": "tavily-key"}},
                }
            }
        )
        provider, name, _ = create_provider(settings)
        self.addCleanup(provider.close)
        self.assertEqual(provider.server_tools, ())
        route = resolve_web_tools(settings, name, provider.config)
        self.assertEqual(route.mode, "client")
        self.assertEqual(route.provider, "tavily")
        self.assertFalse(route.paid)

    def test_disabling_web_tools_removes_both_paths(self) -> None:
        settings = self._settings({"web_tools": {"enabled": False}})
        provider, name, _ = create_provider(settings)
        self.addCleanup(provider.close)
        self.assertEqual(provider.server_tools, ())
        self.assertEqual(
            resolve_web_tools(settings, name, provider.config).mode, "none"
        )

    def test_a_legacy_provider_scoped_web_block_still_routes(self) -> None:
        settings = self._settings(
            {
                "providers": {
                    "deepseek": {
                        "web_tools": _vendor(
                            "deepseek",
                            "https://api.deepseek.com/v1/tools",
                            search_path="search",
                            fetch_path="fetch",
                        )
                    }
                }
            }
        )
        provider, name, _ = create_provider(settings)
        self.addCleanup(provider.close)
        route = resolve_web_tools(settings, name, provider.config)
        # A DeepSeek chat with a legacy DeepSeek web block now takes the free
        # built-in path instead of the paid standalone API.
        self.assertEqual(route.mode, "server")
        self.assertFalse(route.paid)
        self.assertEqual(
            provider.server_tools,
            ("deepseek_web_search", "deepseek_read_url"),
        )

    def test_resolve_without_explicit_provider_uses_the_active_chat_provider(
        self,
    ) -> None:
        settings = self._settings()
        route = resolve_web_tools(settings)
        self.assertEqual(route.mode, "server")
        self.assertEqual(route.provider, "deepseek")
        self.assertFalse(route.paid)

    def test_server_tool_flags_can_disable_one_free_tool(self) -> None:
        settings = self._settings(
            {
                "providers": {
                    "deepseek": {
                        "server_tools": {"web_search": False, "read_url": True}
                    }
                }
            }
        )
        provider, name, _ = create_provider(settings)
        self.addCleanup(provider.close)
        route = resolve_web_tools(settings, name, provider.config)
        self.assertEqual(route.server_tools, ("deepseek_read_url",))
        self.assertEqual(provider.server_tools, ("deepseek_read_url",))

    def test_explicit_vendor_with_unresolved_placeholder_raises(self) -> None:
        settings = self._settings(
            {
                "web_tools": {
                    "provider": "missing-key",
                    "providers": {
                        "missing-key": {
                            "kind": "tavily",
                            "base_url": "https://api.tavily.test",
                            "api_key": "${MISSING_EXPLICIT_TAVILY_KEY}",
                        }
                    },
                }
            }
        )
        with (
            patch.dict(os.environ, {}, clear=True),
            self.assertRaisesRegex(ConfigError, "unset environment variable"),
        ):
            resolve_web_tools(
                settings,
                "openai",
                {
                    "protocol": "openai_responses",
                    "base_url": "https://api.openai.com/v1",
                },
            )

    def test_top_level_web_tools_are_validated(self) -> None:
        cases = (
            {"web_tools": {"provider": "missing"}},
            {"web_tools": {"providers": {"tavily": {"kind": "unknown"}}}},
            {"web_tools": {"providers": {"tavily": {"base_url": "not a url"}}}},
            {"web_tools": {"enabled": "yes"}},
        )
        for index, document in enumerate(cases):
            with self.subTest(document=document):
                home = Path(self.tmp.name) / f"bad-{index}"
                with self.assertRaises(ConfigError):
                    write_settings_document(document, home)
                    load_settings(home, require_file=True)

    def test_unused_web_vendor_placeholder_is_expanded_lazily(self) -> None:
        settings = self._settings(
            {
                "web_tools": {
                    "providers": {"tavily": {"api_key": "${MISSING_TAVILY_TEST_KEY}"}}
                }
            }
        )
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsInstance(settings.data["web_tools"], dict)
            with self.assertRaisesRegex(ConfigError, "unset environment variable"):
                settings.web_tools_provider("tavily")


class WebAdapterTests(unittest.TestCase):
    def test_tavily_search_and_extract(self) -> None:
        requests: list[httpx2.Request] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            requests.append(request)
            if request.url.path.endswith("/extract"):
                return httpx2.Response(
                    200,
                    json={
                        "results": [
                            {
                                "url": "https://example.com",
                                "title": "Example",
                                "raw_content": "Page body",
                            }
                        ]
                    },
                )
            return httpx2.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Result",
                            "url": "https://example.com",
                            "content": "snippet",
                            "raw_content": "full content",
                            "score": 0.9,
                        }
                    ]
                },
            )

        client = ProviderWebClient(
            "tavily",
            _vendor("tavily", "https://api.tavily.test"),
            transport=httpx2.MockTransport(handler),
        )
        try:
            found = client.search("query", count=2, need_content=True)
            fetched = client.fetch("https://example.com")
        finally:
            client.close()
        self.assertEqual(found["results"][0]["content"], "full content")
        self.assertEqual(found["results"][0]["rerank_score"], 0.9)
        self.assertEqual(fetched["title"], "Example")
        self.assertEqual(fetched["content"], "Page body")
        self.assertEqual(requests[0].headers["authorization"], "Bearer secret")
        body = json.loads(requests[0].content)
        self.assertEqual(body["query"], "query")
        self.assertEqual(body["max_results"], 2)
        self.assertTrue(body["include_raw_content"])
        self.assertEqual(
            json.loads(requests[1].content)["urls"],
            ["https://example.com"],
        )

    def test_brave_search_header_and_direct_fetch_fallback(self) -> None:
        requests: list[httpx2.Request] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            requests.append(request)
            if request.url.host == "example.com":
                return httpx2.Response(
                    200,
                    headers={"content-type": "text/html; charset=utf-8"},
                    text=(
                        "<html><head><title>Page title</title></head>"
                        "<body><p>Useful body</p><script>bad()</script></body></html>"
                    ),
                )
            return httpx2.Response(
                200,
                json={
                    "web": {
                        "results": [
                            {
                                "title": "Brave result",
                                "url": "https://example.com",
                                "description": "Brave snippet",
                            }
                        ]
                    }
                },
            )

        client = ProviderWebClient(
            "brave",
            _vendor("brave", "https://api.search.brave.test/res/v1"),
            transport=httpx2.MockTransport(handler),
        )
        try:
            found = client.search("query", count=2)
            page = client.fetch("https://example.com/page")
        finally:
            client.close()
        self.assertEqual(found["results"][0]["title"], "Brave result")
        self.assertEqual(found["results"][0]["content"], "Brave snippet")
        self.assertEqual(requests[0].headers["x-subscription-token"], "secret")
        self.assertIn("/res/v1/web/search", requests[0].url.path)
        self.assertEqual(requests[0].url.params["q"], "query")
        self.assertEqual(requests[0].url.params["count"], "2")
        self.assertEqual(page["title"], "Page title")
        self.assertIn("Useful body", page["content"])
        self.assertNotIn("bad()", page["content"])

    def test_serper_search_and_scrape(self) -> None:
        requests: list[httpx2.Request] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            requests.append(request)
            if request.url.host == "scrape.serper.test":
                return httpx2.Response(
                    200,
                    json={"text": "Scraped body", "metadata": {"title": "Scraped"}},
                )
            return httpx2.Response(
                200,
                json={
                    "organic": [
                        {
                            "title": "Serper result",
                            "link": "https://example.com",
                            "snippet": "Serper snippet",
                            "position": 1,
                        }
                    ]
                },
            )

        client = ProviderWebClient(
            "serper",
            _vendor(
                "serper",
                "https://google.serper.test",
                fetch_base_url="https://scrape.serper.test",
            ),
            transport=httpx2.MockTransport(handler),
        )
        try:
            found = client.search("query", count=2)
            page = client.fetch("https://example.com")
        finally:
            client.close()
        self.assertEqual(found["results"][0]["url"], "https://example.com")
        self.assertEqual(found["results"][0]["content"], "Serper snippet")
        self.assertEqual(requests[0].headers["x-api-key"], "secret")
        self.assertEqual(json.loads(requests[0].content)["q"], "query")
        self.assertEqual(page["title"], "Scraped")
        self.assertEqual(page["content"], "Scraped body")

    def test_exa_search_and_contents(self) -> None:
        requests: list[httpx2.Request] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            requests.append(request)
            if request.url.path.endswith("/contents"):
                return httpx2.Response(
                    200,
                    json={
                        "results": [
                            {
                                "title": "Exa page",
                                "url": "https://example.com",
                                "text": "Exa body",
                            }
                        ]
                    },
                )
            return httpx2.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Exa result",
                            "url": "https://example.com",
                            "text": "Exa snippet",
                            "score": 0.7,
                        }
                    ]
                },
            )

        client = ProviderWebClient(
            "exa",
            _vendor("exa", "https://api.exa.test"),
            transport=httpx2.MockTransport(handler),
        )
        try:
            found = client.search("query", count=2, need_content=True)
            page = client.fetch("https://example.com")
        finally:
            client.close()
        self.assertEqual(found["results"][0]["content"], "Exa snippet")
        self.assertEqual(requests[0].headers["x-api-key"], "secret")
        self.assertEqual(json.loads(requests[0].content)["numResults"], 2)
        self.assertEqual(
            json.loads(requests[1].content)["urls"], ["https://example.com"]
        )
        self.assertEqual(page["title"], "Exa page")
        self.assertEqual(page["content"], "Exa body")

    def test_searxng_search(self) -> None:
        requests: list[httpx2.Request] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            requests.append(request)
            return httpx2.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Local result",
                            "url": "https://example.com",
                            "content": "Local snippet",
                            "score": 1.0,
                        }
                    ]
                },
            )

        client = ProviderWebClient(
            "searxng",
            _vendor(
                "searxng",
                "https://search.test",
                api_key=None,
                require_api_key=False,
            ),
            transport=httpx2.MockTransport(handler),
        )
        try:
            found = client.search("query")
        finally:
            client.close()
        self.assertEqual(found["results"][0]["content"], "Local snippet")
        self.assertEqual(requests[0].url.params["format"], "json")
        self.assertEqual(requests[0].url.params["q"], "query")
        self.assertNotIn("authorization", requests[0].headers)

    def test_bocha_nested_results(self) -> None:
        def handler(request: httpx2.Request) -> httpx2.Response:
            self.assertIn("/v1/web-search", request.url.path)
            return httpx2.Response(
                200,
                json={
                    "data": {
                        "webPages": {
                            "value": [
                                {
                                    "name": "Bocha result",
                                    "url": "https://example.com",
                                    "summary": "Bocha summary",
                                }
                            ]
                        }
                    }
                },
            )

        client = ProviderWebClient(
            "bocha",
            _vendor("bocha", "https://api.bocha.test/v1"),
            transport=httpx2.MockTransport(handler),
        )
        try:
            found = client.search("query")
        finally:
            client.close()
        self.assertEqual(found["results"][0]["title"], "Bocha result")
        self.assertEqual(found["results"][0]["content"], "Bocha summary")


if __name__ == "__main__":
    unittest.main()
