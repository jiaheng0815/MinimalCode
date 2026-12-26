"""Model-provider inference and context-window discovery."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx2

from minimalcode.config import load_settings, write_settings_document
from minimalcode.provider import create_provider
from minimalcode.provider.catalog import (
    context_window_for_model,
    context_window_from_payload,
    fetch_model_context,
    infer_provider_name,
)


class ModelCatalogTests(unittest.TestCase):
    def test_known_model_families_select_their_provider(self) -> None:
        providers = {
            "openai": {},
            "anthropic": {},
            "google": {},
            "deepseek": {},
            "dashscope": {},
            "openrouter": {},
        }
        cases = (
            ("gpt-4.1", "openai"),
            ("claude-sonnet-4", "anthropic"),
            ("gemini-2.5-pro", "google"),
            ("deepseek-chat", "deepseek"),
            ("qwen3-coder", "dashscope"),
            ("openai/gpt-4.1", "openai"),
        )
        for model, expected in cases:
            with self.subTest(model=model):
                self.assertEqual(infer_provider_name(model, providers), expected)

    def test_an_unknown_bare_model_stays_on_the_current_provider(self) -> None:
        providers = {"openrouter": {}, "openai": {}}
        self.assertEqual(
            infer_provider_name(
                "house-model",
                providers,
                current="openrouter",
            ),
            "openrouter",
        )

    def test_model_level_context_wins_over_the_vendor_family(self) -> None:
        self.assertEqual(context_window_for_model("gpt-4.1"), 1_047_576)
        self.assertEqual(context_window_for_model("gpt-4o"), 128_000)
        self.assertEqual(context_window_for_model("qwen3-coder"), 128_000)
        self.assertEqual(context_window_for_model("deepseek-chat[1m]"), 1_000_000)

    def test_context_can_be_extracted_from_nested_model_metadata(self) -> None:
        payload = {
            "data": [
                {
                    "id": "other-model",
                    "context_length": 32_000,
                },
                {
                    "id": "models/house-model",
                    "top_provider": {"context_length": "128K"},
                },
            ]
        }
        self.assertEqual(
            context_window_from_payload(payload, "house-model"),
            128_000,
        )

    def test_llama_cpp_reports_the_served_context_window(self) -> None:
        payload = {
            "data": [
                {
                    "id": "local-model",
                    "meta": {
                        "n_ctx": 262_144,
                        "n_ctx_train": 1_048_576,
                    },
                }
            ]
        }
        self.assertEqual(
            context_window_from_payload(payload, "local-model"),
            262_144,
        )

    def test_remote_lookup_uses_the_models_endpoint_and_auth(self) -> None:
        requests: list[httpx2.Request] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            requests.append(request)
            return httpx2.Response(
                200,
                json={"data": [{"id": "house-model", "max_model_len": 65_536}]},
            )

        window = fetch_model_context(
            "gateway",
            {
                "base_url": "https://gateway.test/v1",
                "api_key": "secret",
            },
            "house-model",
            transport=httpx2.MockTransport(handler),
        )
        self.assertEqual(window, 65_536)
        self.assertEqual(str(requests[0].url), "https://gateway.test/v1/models")
        self.assertEqual(requests[0].headers["authorization"], "Bearer secret")

    def test_remote_lookup_keeps_one_deadline_across_native_probes(self) -> None:
        requests: list[httpx2.Request] = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            requests.append(request)
            if len(requests) == 1:
                time.sleep(0.2)
                return httpx2.Response(200, json={"data": [{"id": "other-model"}]})
            return httpx2.Response(
                200,
                json={"model_info": {"context_length": 65_536}},
            )

        window = fetch_model_context(
            "ollama",
            {"base_url": "http://localhost:11434/v1"},
            "house-model",
            transport=httpx2.MockTransport(handler),
            timeout_seconds=1.0,
        )

        self.assertEqual(window, 65_536)
        self.assertEqual(len(requests), 2)
        timeouts = requests[1].extensions.get("timeout")
        self.assertIsInstance(timeouts, dict)
        self.assertLess(timeouts["read"], 0.95)

    def test_remote_lookup_ignores_an_invalid_endpoint(self) -> None:
        self.assertIsNone(
            fetch_model_context(
                "broken",
                {
                    "base_url": "http://[::1",
                    "api_key": "secret",
                },
                "house-model",
            )
        )
        self.assertIsNone(
            fetch_model_context(
                "gateway",
                {
                    "base_url": "https://gateway.test/v1",
                    "api_key": "secret",
                },
                "house-model",
                timeout_seconds=float("inf"),
            )
        )

    def test_factory_infers_the_provider_and_model_window(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            settings = load_settings(Path(temp) / "home")
            with patch.dict(
                os.environ,
                {"OPENAI_API_KEY": "test-key"},
                clear=False,
            ):
                provider, name, model = create_provider(
                    settings,
                    model="gpt-4.1",
                )
            try:
                self.assertEqual(name, "openai")
                self.assertEqual(model, "gpt-4.1")
                self.assertEqual(provider.context_window, 1_047_576)
            finally:
                provider.close()

    def test_factory_strips_a_recognized_provider_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            settings = load_settings(Path(temp) / "home")
            with patch.dict(
                os.environ,
                {"OPENAI_API_KEY": "test-key"},
                clear=False,
            ):
                provider, name, model = create_provider(
                    settings,
                    model="openai/gpt-4.1",
                )
            try:
                self.assertEqual(name, "openai")
                self.assertEqual(model, "gpt-4.1")
                self.assertEqual(provider.context_window, 1_047_576)
            finally:
                provider.close()

    def test_a_local_preset_keeps_its_served_window(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            settings = load_settings(Path(temp) / "home")
            provider, name, model = create_provider(
                settings,
                provider_name="llama",
                model="qwen3-coder",
            )
            try:
                self.assertEqual(name, "llama")
                self.assertEqual(model, "qwen3-coder")
                self.assertEqual(provider.context_window, 262_144)
            finally:
                provider.close()

    def test_an_explicit_context_window_is_not_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / "home"
            write_settings_document(
                {
                    "providers": {
                        "openai": {
                            "context_window": 32_000,
                        }
                    }
                },
                home,
            )
            settings = load_settings(home, require_file=True)
            with patch.dict(
                os.environ,
                {"OPENAI_API_KEY": "test-key"},
                clear=False,
            ):
                provider, _, _ = create_provider(
                    settings,
                    provider_name="openai",
                    model="gpt-4.1",
                )
            try:
                self.assertEqual(provider.context_window, 32_000)
            finally:
                provider.close()

    def test_a_generated_window_is_recomputed_for_the_selected_model(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / "home"
            write_settings_document(
                {
                    "providers": {
                        "openai": {
                            "context_window": 128_000,
                            "context_window_auto": True,
                        }
                    }
                },
                home,
            )
            settings = load_settings(home, require_file=True)
            with patch.dict(
                os.environ,
                {"OPENAI_API_KEY": "test-key"},
                clear=False,
            ):
                provider, _, _ = create_provider(
                    settings,
                    provider_name="openai",
                    model="gpt-4.1",
                )
            try:
                self.assertEqual(provider.context_window, 1_047_576)
            finally:
                provider.close()

    def test_a_generated_window_is_kept_for_the_model_it_describes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / "home"
            write_settings_document(
                {
                    "providers": {
                        "openai": {
                            "context_window": 32_000,
                            "context_window_auto": True,
                            "context_window_model": "gpt-4.1",
                        }
                    }
                },
                home,
            )
            settings = load_settings(home, require_file=True)
            with patch.dict(
                os.environ,
                {"OPENAI_API_KEY": "test-key"},
                clear=False,
            ):
                provider, _, _ = create_provider(
                    settings,
                    provider_name="openai",
                    model="gpt-4.1",
                )
            try:
                self.assertEqual(provider.context_window, 32_000)
            finally:
                provider.close()


if __name__ == "__main__":
    unittest.main()
