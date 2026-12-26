from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from minimalcode.config import (
    DEFAULT_SETTINGS,
    ConfigError,
    ensure_config,
    expand_env,
    file_settings,
    load_settings,
    redact_config,
    save_settings,
    settings_path,
)


def _mutate_models(home: Path, mutate) -> None:
    path = home / "models.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    mutate(document["providers"])
    path.write_text(json.dumps(document), encoding="utf-8")


class ConfigTests(unittest.TestCase):
    def test_defaults_and_created_config(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            settings = load_settings(home)
            self.assertEqual(settings.get("provider"), DEFAULT_SETTINGS["provider"])
            self.assertFalse(settings.source.exists())

            path = ensure_config(home)
            self.assertEqual(path, settings_path(home))
            created = load_settings(home, require_file=True)
            self.assertEqual(created.get("model"), DEFAULT_SETTINGS["model"])
            self.assertTrue(created.get("output.markdown_highlight"))
            self.assertEqual(created.get("output.theme"), "dark")
            self.assertFalse(created.get("sandbox.enabled"))
            self.assertEqual(created.get("sandbox.network_policy"), "deny")
            self.assertFalse(created.get("sandbox.allow_sensitive_files"))
            _, provider = created.provider_config()
            self.assertEqual(provider["protocol"], "openai_responses")
            anthropic_name, anthropic = created.provider_config("deepseek-anthropic")
            self.assertEqual(anthropic_name, "deepseek-anthropic")
            self.assertEqual(anthropic["protocol"], "anthropic_messages")
            self.assertEqual(
                json.loads(path.read_text(encoding="utf-8"))["max_turns"],
                1000,
            )

    def test_builtin_providers_use_vendor_key_variables(self) -> None:
        expected = {
            "deepseek": "DEEPSEEK_API_KEY",
            "deepseek-anthropic": "DEEPSEEK_API_KEY",
            "openai": "OPENAI_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
            "google": "GEMINI_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
            "groq": "GROQ_API_KEY",
            "mistral": "MISTRAL_API_KEY",
            "xai": "XAI_API_KEY",
            "moonshot": "MOONSHOT_API_KEY",
            "zhipu": "ZHIPUAI_API_KEY",
            "dashscope": "DASHSCOPE_API_KEY",
            "siliconflow": "SILICONFLOW_API_KEY",
            "together": "TOGETHER_API_KEY",
            "fireworks": "FIREWORKS_API_KEY",
            "perplexity": "PERPLEXITY_API_KEY",
            "cerebras": "CEREBRAS_API_KEY",
            "sambanova": "SAMBANOVA_API_KEY",
            "nebius": "NEBIUS_API_KEY",
            "deepinfra": "DEEPINFRA_TOKEN",
            "novita": "NOVITA_API_KEY",
            "cohere": "COHERE_API_KEY",
            "github": "GITHUB_TOKEN",
            "volcengine": "ARK_API_KEY",
            "minimax": "MINIMAX_API_KEY",
            "hunyuan": "HUNYUAN_API_KEY",
            "qianfan": "QIANFAN_API_KEY",
            "modelscope": "MODELSCOPE_API_KEY",
            "baichuan": "BAICHUAN_API_KEY",
            "yi": "YI_API_KEY",
            "stepfun": "STEP_API_KEY",
            "spark": "SPARK_API_PASSWORD",
            "ppio": "PPIO_API_KEY",
        }
        with tempfile.TemporaryDirectory() as temp:
            settings = load_settings(Path(temp) / ".MinimalCode")
            for name, env_name in expected.items():
                with self.subTest(name=name):
                    resolved_name, provider = settings.provider_config(name)
                    self.assertEqual(resolved_name, name)
                    self.assertEqual(provider["api_key_env"], env_name)
            for name in ("ollama", "lmstudio", "vllm", "ninfer", "llama"):
                with self.subTest(name=name):
                    _, provider = settings.provider_config(name)
                    self.assertFalse(provider["require_api_key"])
                    self.assertNotIn("api_key_env", provider)
                    self.assertTrue(provider["base_url"].startswith("http://localhost"))

    def test_builtin_presets_build_a_complete_endpoint(self) -> None:
        from minimalcode.provider import OpenAICompatibleProvider

        with tempfile.TemporaryDirectory() as temp:
            settings = load_settings(Path(temp) / ".MinimalCode")
            for name in settings.data["providers"]:
                with self.subTest(name=name):
                    _, provider_config = settings.provider_config(name)
                    env_name = provider_config.get("api_key_env")
                    patch_env = {env_name: "test-key"} if env_name else {}
                    with patch.dict(os.environ, patch_env, clear=False):
                        provider = OpenAICompatibleProvider(
                            name=name,
                            config=provider_config,
                            model="test-model",
                            thinking="high",
                        )
                        try:
                            endpoint = provider._endpoint()
                        finally:
                            provider.close()
                    self.assertTrue(endpoint.startswith(("https://", "http://")))
                    expected = {
                        "openai_chat": "/chat/completions",
                        "openai_responses": "/responses",
                        "anthropic_messages": "/messages",
                    }.get(provider_config.get("protocol", "openai_chat"))
                    self.assertIsNotNone(expected, provider_config)
                    self.assertTrue(endpoint.endswith(expected), endpoint)

    def test_home_environment_override(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.dict(os.environ, {"MINIMALCODE_HOME": temp}),
        ):
            self.assertEqual(settings_path(), Path(temp).resolve() / "settings.json")

    def test_invalid_home_is_reported_as_config_error(self) -> None:
        with (
            patch(
                "minimalcode.config.Path.expanduser",
                side_effect=RuntimeError("no home"),
            ),
            self.assertRaisesRegex(ConfigError, "invalid home"),
        ):
            settings_path("~missing")

    def test_environment_expansion(self) -> None:
        with patch.dict(os.environ, {"TEST_PROVIDER_KEY": "secret-value"}):
            self.assertEqual(expand_env("${TEST_PROVIDER_KEY}"), "secret-value")
            self.assertEqual(expand_env("${MISSING_KEY}"), "${MISSING_KEY}")

    def test_environment_values_are_coerced_to_their_configured_types(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            provider = settings.data["providers"]["deepseek"]
            provider["stream"] = "${TEST_STREAM}"
            provider["require_api_key"] = "${TEST_REQUIRE_KEY}"
            provider["max_tokens"] = "${TEST_MAX_TOKENS}"
            with patch.dict(
                os.environ,
                {
                    "TEST_STREAM": "false",
                    "TEST_REQUIRE_KEY": "false",
                    "TEST_MAX_TOKENS": "4096",
                },
            ):
                _, expanded = settings.provider_config("deepseek")
            self.assertIs(expanded["stream"], False)
            self.assertIs(expanded["require_api_key"], False)
            self.assertEqual(expanded["max_tokens"], 4096)

    def test_prompt_cache_placeholder_is_coerced_to_a_bool(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            provider = settings.data["providers"]["deepseek"]
            provider["prompt_cache"] = "${TEST_PROMPT_CACHE}"
            with patch.dict(os.environ, {"TEST_PROMPT_CACHE": "true"}):
                _, expanded = settings.provider_config("deepseek")
            # A leftover "true" string would be truthy for the wrong reason and
            # invisible to the `is True` check the payload code makes.
            self.assertIs(expanded["prompt_cache"], True)

    def test_environment_values_are_coerced_inside_web_and_vision_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            ensure_config(home)
            settings = load_settings(home, require_file=True)
            provider = settings.data["providers"]["deepseek"]
            provider["trust_env"] = "${TEST_TRUST_ENV}"
            # Replace the block here so this test only checks environment
            # coercion, independent of the default agent web path.
            provider["web_tools"] = {"enabled": True, "trust_env": "${TEST_WEB}"}
            provider["vision"]["trust_env"] = "${TEST_VISION_TRUST_ENV}"
            with patch.dict(
                os.environ,
                {
                    "TEST_TRUST_ENV": "true",
                    "TEST_WEB": "false",
                    "TEST_VISION_TRUST_ENV": "0",
                },
            ):
                _, expanded = settings.provider_config("deepseek")
            # A string left in any of the three places is silently ignored by
            # resolve_trust_env, so an expanded placeholder has to become a bool.
            self.assertIs(expanded["trust_env"], True)
            self.assertIs(expanded["web_tools"]["trust_env"], False)
            self.assertIs(expanded["vision"]["trust_env"], False)

    def test_utf8_bom_settings_file_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = ensure_config(home)
            data = json.loads(path.read_text(encoding="utf-8"))
            path.write_bytes(b"\xef\xbb\xbf" + json.dumps(data).encode("utf-8"))
            loaded = load_settings(home, require_file=True)
            self.assertEqual(loaded.get("model"), DEFAULT_SETTINGS["model"])

    def test_non_utf8_settings_file_has_clear_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = ensure_config(home)
            path.write_bytes(b"\xff\xfe\x00")
            with self.assertRaisesRegex(ConfigError, "cannot read"):
                load_settings(home, require_file=True)

    def test_invalid_provider_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = ensure_config(home)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["provider"] = "missing"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_settings(home, require_file=True)

    def test_invalid_output_theme_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = ensure_config(home)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["output"]["theme"] = "solarized"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_settings(home, require_file=True)

    def test_non_string_output_theme_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = ensure_config(home)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["output"]["theme"] = ["dark"]
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ConfigError, "output.theme"):
                load_settings(home, require_file=True)

    def test_invalid_subagent_parallelism_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = ensure_config(home)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["subagent"]["max_parallel"] = 0
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ConfigError, "subagent.max_parallel"):
                load_settings(home, require_file=True)

    def test_invalid_thinking_level_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = ensure_config(home)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["thinking"] = "maximum"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ConfigError, "thinking"):
                load_settings(home, require_file=True)

    def test_invalid_provider_settings_are_rejected(self) -> None:
        cases = (
            ("protocol", "native"),
            ("base_url", "not a url"),
            ("context_window", 0),
            ("max_tokens", 0),
            ("timeout_seconds", 0),
            ("stream", "yes"),
            ("prompt_cache", "yes"),
            ("headers", "not-an-object"),
        )
        for key, value in cases:
            with (
                self.subTest(key=key),
                tempfile.TemporaryDirectory() as temp,
            ):
                home = Path(temp)
                ensure_config(home)

                def mutate(providers, key=key, value=value):
                    providers["deepseek"][key] = value

                _mutate_models(home, mutate)
                with self.assertRaises(ConfigError):
                    load_settings(home, require_file=True)

    def test_invalid_nested_settings_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = ensure_config(home)
            original = json.loads(path.read_text(encoding="utf-8"))
            cases = (
                (("shell", "timeout_seconds"), "120"),
                (("tools", "allow_outside_workspace"), "false"),
                (("tools", "max_results"), True),
                (("tools", "allow"), "read"),
                (("tools", "allow"), []),
                (("tools", "max_parallel"), 0),
                (("context", "compact_at"), 1.5),
                (("context", "keep_messages"), 2),
                (("session", "save"), "yes"),
            )
            for keys, value in cases:
                with self.subTest(keys=keys):
                    data = json.loads(json.dumps(original))
                    target = data
                    for key in keys[:-1]:
                        target = target[key]
                    target[keys[-1]] = value
                    path.write_text(json.dumps(data), encoding="utf-8")
                    with self.assertRaises(ConfigError):
                        load_settings(home, require_file=True)

    def test_invalid_sandbox_settings_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = ensure_config(home)
            original = json.loads(path.read_text(encoding="utf-8"))
            cases = (
                (("enabled",), "yes"),
                (("backend",), "chroot"),
                (("network_policy",), "maybe"),
                (("network_policy",), "allowlist"),
                (("allowed_roots",), "/tmp"),
                (("allowed_hosts",), [1]),
                (("timeout_seconds",), 0),
                (("max_output_chars",), 0),
                (("allow_sensitive_files",), "no"),
                (("max_memory_mb",), -1),
                (("max_processes",), -1),
                (("docker_image",), ""),
            )
            for keys, value in cases:
                with self.subTest(keys=keys, value=value):
                    data = json.loads(json.dumps(original))
                    target = data["sandbox"]
                    for key in keys[:-1]:
                        target = target[key]
                    target[keys[-1]] = value
                    path.write_text(json.dumps(data), encoding="utf-8")
                    with self.assertRaises(ConfigError):
                        load_settings(home, require_file=True)

    def test_safety_check_level_is_validated(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            ensure_config(home)
            _mutate_models(
                home,
                lambda providers: providers["deepseek"].__setitem__(
                    "safety_check", {"level": "extreme"}
                ),
            )
            with self.assertRaisesRegex(ConfigError, "safety_check.level"):
                load_settings(home, require_file=True)

    def test_deeply_nested_settings_are_a_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            nested = "[" * 2_000 + "0" + "]" * 2_000
            (home / "settings.json").write_text(
                '{"unknown":' + nested + "}",
                encoding="utf-8",
            )

            with self.assertRaises(ConfigError):
                load_settings(home, require_file=True)

    def test_non_string_reminder_platform_is_a_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / "settings.json").write_text(
                json.dumps({"reminder": {"platform": ["App"]}}),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ConfigError, "reminder.platform"):
                load_settings(home)

    def test_non_string_protocol_is_a_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            ensure_config(home)
            _mutate_models(
                home,
                lambda providers: providers["deepseek"].__setitem__("protocol", []),
            )
            with self.assertRaisesRegex(ConfigError, "unsupported protocol"):
                load_settings(home, require_file=True)
                load_settings(home, require_file=True)

    def test_latest_reminder_is_a_boolean_and_expands_from_environment(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            ensure_config(home)
            _mutate_models(
                home,
                lambda providers: providers["deepseek"].__setitem__(
                    "latest_reminder", "false"
                ),
            )
            with self.assertRaisesRegex(ConfigError, "latest_reminder"):
                load_settings(home, require_file=True)

            _mutate_models(
                home,
                lambda providers: providers["deepseek"].__setitem__(
                    "latest_reminder", "${TEST_REMINDER}"
                ),
            )
            with patch.dict(os.environ, {"TEST_REMINDER": "false"}):
                settings = load_settings(home, require_file=True)
                _, provider = settings.provider_config("deepseek")
            self.assertIs(provider["latest_reminder"], False)

    def test_computer_use_is_opt_in_and_validates_its_limits(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = ensure_config(home)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertFalse(data["computer_use"]["enabled"])
            self.assertTrue(data["computer_use"]["vision"])
            self.assertEqual(data["computer_use"]["observation_ttl_seconds"], 60)
            self.assertEqual(data["computer_use"]["settle_ms"], 80)
            data["computer_use"]["max_depth"] = 0
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ConfigError, "computer_use.max_depth"):
                load_settings(home, require_file=True)

            data["computer_use"]["max_depth"] = 10
            data["computer_use"]["allowed_apps"] = ["notepad", 7]
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ConfigError, "allowed_apps"):
                load_settings(home, require_file=True)

            data["computer_use"]["allowed_apps"] = []
            data["computer_use"]["enabled"] = "${COMPUTER_USE_ENABLED}"
            path.write_text(json.dumps(data), encoding="utf-8")
            with patch.dict(os.environ, {"COMPUTER_USE_ENABLED": "true"}):
                settings = load_settings(home, require_file=True)
            self.assertIs(settings.data["computer_use"]["enabled"], True)

    def test_unresolved_provider_environment_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            ensure_config(home)

            def mutate(providers):
                for block in providers.values():
                    headers = block.get("headers")
                    if isinstance(headers, dict):
                        headers["X-Test"] = "${MINIMALCODE_TEST_MISSING_VALUE}"

            # Inject the unresolved placeholder into every bundled provider so
            # the test does not depend on which one happens to be the default.
            _mutate_models(home, mutate)
            with patch.dict(os.environ, {}, clear=True):
                settings = load_settings(home, require_file=True)
                with self.assertRaisesRegex(ConfigError, "unset environment variable"):
                    settings.provider_config()

    def test_unreadable_settings_file_is_not_silently_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            ensure_config(home)
            with (
                patch(
                    "minimalcode.config.Path.read_text",
                    side_effect=PermissionError("denied"),
                ),
                self.assertRaisesRegex(ConfigError, "cannot read"),
            ):
                load_settings(home, require_file=True)

    def test_redaction(self) -> None:
        data = {
            "api_key": "abc",
            "apiKey": "camel",
            "api_key_env": "SAFE_VARIABLE_NAME",
            "nested": {"authorization": "Bearer x", "name": "ok"},
        }
        redacted = redact_config(data)
        self.assertEqual(redacted["api_key"], "<redacted>")
        self.assertEqual(redacted["apiKey"], "<redacted>")
        self.assertEqual(redacted["api_key_env"], "SAFE_VARIABLE_NAME")
        self.assertEqual(redacted["nested"]["authorization"], "<redacted>")
        self.assertEqual(redacted["nested"]["name"], "ok")

    def test_redaction_keeps_token_counts_and_redacts_tokens(self) -> None:
        data = {
            "max_tokens": 100,
            "prompt_tokens": 5,
            "reasoning_tokens": 2,
            "tokenizer": "bpe",
            "access_token": "secret",
            "X-Api-Key": "secret",
            "client_secret": "secret",
            "api_key_env": "SAFE_VARIABLE_NAME",
        }
        redacted = redact_config(data)
        self.assertEqual(redacted["max_tokens"], 100)
        self.assertEqual(redacted["prompt_tokens"], 5)
        self.assertEqual(redacted["reasoning_tokens"], 2)
        self.assertEqual(redacted["tokenizer"], "bpe")
        self.assertEqual(redacted["access_token"], "<redacted>")
        self.assertEqual(redacted["X-Api-Key"], "<redacted>")
        self.assertEqual(redacted["client_secret"], "<redacted>")
        self.assertEqual(redacted["api_key_env"], "SAFE_VARIABLE_NAME")

    def test_root_placeholders_are_expanded_and_coerced(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            path = home / "settings.json"
            path.write_text(
                json.dumps(
                    {
                        "sandbox": {"enabled": "${MC_TEST_ENABLED}"},
                        "tools": {"max_parallel": "${MC_TEST_PARALLEL}"},
                        "shell": {"path": "${MC_TEST_SHELL}"},
                    }
                ),
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {
                    "MC_TEST_ENABLED": "false",
                    "MC_TEST_PARALLEL": "7",
                    "MC_TEST_SHELL": "/opt/test/bash",
                },
            ):
                settings = load_settings(home)
            self.assertIs(settings.get("sandbox.enabled"), False)
            self.assertEqual(settings.get("tools.max_parallel"), 7)
            self.assertEqual(settings.get("shell.path"), "/opt/test/bash")

    def test_unset_root_placeholder_names_the_variable(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / "settings.json").write_text(
                json.dumps({"shell": {"path": "${MC_MISSING_SHELL}"}}),
                encoding="utf-8",
            )
            with (
                patch.dict(os.environ, {}, clear=True),
                self.assertRaisesRegex(ConfigError, "MC_MISSING_SHELL"),
            ):
                load_settings(home)

    def test_plain_string_boolean_is_still_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / "settings.json").write_text(
                json.dumps({"sandbox": {"enabled": "false"}}),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ConfigError, "sandbox.enabled"):
                load_settings(home)

    def test_saved_settings_keep_only_the_user_delta(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            ensure_config(home)
            settings = load_settings(home)
            self.assertEqual(json.loads(settings.source.read_text())["max_turns"], 1000)
            save_settings(settings, {"model": "new-model"}, home)
            saved = json.loads(settings.source.read_text(encoding="utf-8"))
            self.assertEqual(saved, {"model": "new-model"})
            self.assertEqual(file_settings(settings)["max_turns"], 1000)

    def test_automatic_first_run_does_not_freeze_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            ensure_config(home, minimal=True)
            saved = json.loads((home / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(set(saved), {"provider", "model"})
            self.assertNotIn("providers", saved)
            self.assertEqual(load_settings(home).get("max_turns"), 1000)

    def test_redaction_hides_custom_headers_and_bad_env_values(self) -> None:
        data = {
            "providers": {
                "p": {
                    "headers": {
                        "X-Auth": "Bearer secret",
                        "Content-Type": "application/json",
                    }
                }
            },
            "auth_token_env": "literal-secret",
            "api_key_env": "SAFE_VARIABLE_NAME",
        }
        redacted = redact_config(data)
        headers = redacted["providers"]["p"]["headers"]
        self.assertEqual(headers["X-Auth"], "<redacted>")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(redacted["auth_token_env"], "<redacted>")
        self.assertEqual(redacted["api_key_env"], "SAFE_VARIABLE_NAME")

    def test_split_defaults_seed_the_home_and_stay_editable(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            ensure_config(home, minimal=True)
            template = json.loads((home / "settings.json").read_text(encoding="utf-8"))
            self.assertNotIn("providers", template)
            self.assertNotIn("web_tools", template)
            settings = load_settings(home, require_file=True)
            self.assertEqual(
                len(settings.data["providers"]),
                len(DEFAULT_SETTINGS["providers"]),
            )

            defaults = json.loads((home / "defaults.json").read_text(encoding="utf-8"))
            defaults["thinking"] = "low"
            (home / "defaults.json").write_text(json.dumps(defaults), encoding="utf-8")
            models = json.loads((home / "models.json").read_text(encoding="utf-8"))
            models["providers"]["deepseek"]["context_window"] = 123456
            (home / "models.json").write_text(json.dumps(models), encoding="utf-8")
            search = json.loads((home / "search.json").read_text(encoding="utf-8"))
            search["web_tools"]["provider"] = "tavily"
            (home / "search.json").write_text(json.dumps(search), encoding="utf-8")

            reloaded = load_settings(home, require_file=True)
            self.assertEqual(reloaded.get("thinking"), "low")
            self.assertEqual(
                reloaded.data["providers"]["deepseek"]["context_window"], 123456
            )
            self.assertEqual(reloaded.data["web_tools"]["provider"], "tavily")

    def test_missing_home_default_files_fall_back_to_builtin(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            home.mkdir(parents=True, exist_ok=True)
            (home / "settings.json").write_text("{}", encoding="utf-8")
            settings = load_settings(home, require_file=True)
            self.assertEqual(
                len(settings.data["providers"]),
                len(DEFAULT_SETTINGS["providers"]),
            )
            self.assertEqual(
                settings.data["web_tools"]["providers"].keys(),
                DEFAULT_SETTINGS["web_tools"]["providers"].keys(),
            )

    def test_malformed_home_defaults_file_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            ensure_config(home)
            (home / "models.json").write_text("{not json", encoding="utf-8")
            with self.assertRaisesRegex(ConfigError, "models.json"):
                load_settings(home, require_file=True)

    def test_legacy_mcp_server_alias_is_normalized(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / "settings.json").write_text(
                json.dumps({"mcp": {"server": {"fake": {"command": "echo"}}}}),
                encoding="utf-8",
            )
            settings = load_settings(home, require_file=True)
        self.assertEqual(settings.get("mcp.servers.fake.command"), "echo")
        self.assertNotIn("server", settings.raw["mcp"])
        self.assertEqual(
            file_settings(settings)["mcp"]["servers"]["fake"]["command"], "echo"
        )

    def test_mcp_inherit_env_must_be_a_boolean(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / "settings.json").write_text(
                json.dumps(
                    {
                        "mcp": {
                            "servers": {
                                "fake": {
                                    "command": "echo",
                                    "inherit_env": "yes",
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ConfigError, "inherit_env"):
                load_settings(home, require_file=True)


if __name__ == "__main__":
    unittest.main()


class ThinkingSpellingTests(unittest.TestCase):
    def test_capitalised_thinking_level_is_accepted(self) -> None:
        # `--thinking High` is lowercased by argparse, so the same spelling in
        # settings.json must not be a fatal config error.
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / ".MinimalCode"
            home.mkdir()
            (home / "settings.json").write_text(
                json.dumps({"thinking": " High "}), encoding="utf-8"
            )
            settings = load_settings(home)
        self.assertEqual(settings.get("thinking"), "high")
