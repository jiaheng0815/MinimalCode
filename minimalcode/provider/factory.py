"""Provider construction from merged settings."""

from __future__ import annotations

import re

import httpx2

from ..config import Settings
from ..httpclient import is_loopback_url
from .catalog import (
    configured_provider_for_prefix,
    context_window_for_model,
    infer_provider_name,
    model_part,
)
from .client import OpenAICompatibleProvider

_CONTEXT_SUFFIX = re.compile(r"^(?P<model>.+?)\[(?P<size>\d+)(?P<unit>[kKmM])\]$")


def _strip_context_suffix(
    model: str, config: dict[str, object]
) -> tuple[str, int | None]:
    """Strip Claude Code's ``[1m]`` suffix and return the window it selects."""
    if config.get("protocol") != "anthropic_messages":
        return model, None
    match = _CONTEXT_SUFFIX.match(model)
    if match is None:
        return model, None
    multiplier = 1_000 if match.group("unit").lower() == "k" else 1_000_000
    window = max(1, int(match.group("size")) * multiplier)
    return match.group("model"), window


def create_provider(
    settings: Settings,
    *,
    provider_name: str | None = None,
    model: str | None = None,
    thinking: str | None = None,
    transport: httpx2.BaseTransport | None = None,
) -> tuple[OpenAICompatibleProvider, str, str]:
    """Resolve provider/model/effort and return a ready client.

    An explicit argument wins over the provider default, which wins over the
    global model setting.
    """
    requested_provider = provider_name
    if requested_provider is None and model:
        providers = settings.data.get("providers")
        if isinstance(providers, dict):
            requested_provider = infer_provider_name(model, providers)
            if "/" in model:
                prefix = model.split("/", 1)[0]
                if configured_provider_for_prefix(prefix, providers):
                    model = model_part(model, providers)
    name, config = settings.provider_config(requested_provider)
    provider_default_model = config.get("model")
    effective_model = (
        model
        or (str(provider_default_model) if provider_default_model else None)
        or settings.effective_model()
    )
    # An explicit argument (CLI or `/effort`) wins over the provider default,
    # which wins over the global `thinking` setting.
    provider_thinking = config.get("thinking")
    effective_thinking = (
        thinking
        or (str(provider_thinking) if provider_thinking else None)
        or str(settings.get("thinking", "high"))
    )
    effective_model, suffix_window = _strip_context_suffix(effective_model, config)
    if suffix_window is not None:
        # The suffix is a client-side window selector; it must never reach the
        # wire, and it overrides a context_window that was configured without
        # knowing which model suffix the user asked for.
        config["context_window"] = suffix_window
    elif not settings.provider_has_override(name, "context_window"):
        generated_for_model = (
            config.get("context_window_auto") is True
            and config.get("context_window_model") == effective_model
        )
        if generated_for_model:
            known_window = None
        elif is_loopback_url(str(config.get("base_url") or "")):
            # A local server's served window may be much smaller than the model
            # family's training context. Keep the conservative local preset
            # until model-list discovery supplies the actual value.
            known_window = None
        else:
            known_window = context_window_for_model(effective_model, provider=name)
            if known_window is None:
                known_window = settings.provider_preset_value(name, "context_window")
                if not isinstance(known_window, int) or isinstance(known_window, bool):
                    known_window = None
        if known_window is not None:
            # Presets carry a vendor-wide window, while a model can be much
            # smaller or larger. Use the per-model estimate unless the user
            # explicitly pinned this provider's context_window.
            config["context_window"] = known_window
    provider = OpenAICompatibleProvider(
        name=name,
        config=config,
        model=effective_model,
        thinking=effective_thinking,
        transport=transport,
    )
    # The web-search route lives outside the chat provider. A DeepSeek API
    # chat using DeepSeek search gets the built-in free server tools; every
    # other choice uses the local web client and clears any server-side
    # declarations first.
    from ..web import resolve_web_tools

    route = resolve_web_tools(settings, name, config)
    provider.set_server_tools(route.server_tools if route.mode == "server" else ())
    return provider, name, effective_model
    return provider, name, effective_model
