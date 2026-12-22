"""LLM provider registry — single source of truth.

Centralises the provider name → implementation mapping that used to
live as a 6-branch if/elif in ``stream_chat`` or duplicated across
``cli_adapter.py``, ``llm_config.py``, and ``runtimes/registry.py``.

Every provider appears in exactly one place (here). API validation,
UI dropdowns, model discovery, auth configuration, capability
resolution, and runtime dispatch all derive from this registry.
"""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal


@dataclass(frozen=True)
class ModelCapabilities:
    """Lightweight capability metadata for an LLM brain.

    Lets ClosedEdit decide whether a brain can inspect rendered frames or
    videos directly, invoke structured editing tools, and how large its
    context window is.
    """

    supports_vision: bool = False
    supports_native_video: bool = False
    supports_tool_use: bool = False
    context_window: int = 32_768
    source: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {
            "supports_vision": self.supports_vision,
            "supports_native_video": self.supports_native_video,
            "supports_tool_use": self.supports_tool_use,
            "context_window": self.context_window,
            "source": self.source,
        }


@dataclass(frozen=True)
class ProviderSpec:
    """One LLM backend.

    All metadata the server, UI, and dispatcher need to work with
    this provider lives in this dataclass.  No other file should
    hardcode a provider name or model list.
    """

    name: str
    label: str
    transport: Literal["sdk", "cli"]

    agent_mode: str = "openedit_loop"
    hidden: bool = False

    stream: Callable[..., Awaitable[Iterator[dict]]] | None = None
    missing_error: str = ""

    default_model: str = ""
    models: tuple[str, ...] = ()

    binary_names: tuple[str, ...] = ()
    env_keys: tuple[str, ...] = ()

    api_format: Literal["anthropic", "openai", "cli"] = "cli"
    default_base_url: str = ""
    base_url_env_keys: tuple[str, ...] = ()
    requires_api_key: bool = True
    supports_custom_base_url: bool = False
    supports_custom_model: bool = False
    default_headers: tuple[tuple[str, str], ...] = ()
    default_context_window: int = 128_000

    supports_tools: bool = False
    supports_images: bool = False
    text_only_models: tuple[str, ...] = ()
    supports_sessions: bool = False
    # How prior turns are supplied to the model:
    # - native_session: provider keeps state via session_id (send last turn)
    # - full_history: serialize role-separated messages each turn
    # - stateless: no conversational memory (must not be an editing agent)
    context_strategy: Literal["native_session", "full_history", "stateless"] = "full_history"


def _anthropic_stream():
    from .llm.sdk_anthropic import _stream_anthropic
    return _stream_anthropic


def _openai_stream():
    from .llm.sdk_openai import _stream_openai
    return _stream_openai


def _openai_compatible_stream_for(name: str):
    """Name-bound OpenAI-compatible SDK stream."""
    async def _stream(messages, tools, system, model=None, base_url=None):
        from .llm.sdk_openai import _stream_openai_compatible

        async for ev in _stream_openai_compatible(
            name, messages, tools, system, model=model, base_url=base_url,
        ):
            yield ev

    return _stream


def _cli_stream_for(name: str):
    """Name-bound CLI stream: resolves its adapter from the registry.

    ``stream_chat`` calls every provider's ``stream`` with the uniform
    shape ``(messages, tools, system, model, session_id=..., project_path=...)``;
    SDK streams take the 4 positional args (plus optional ``base_url`` when
    ``supports_custom_base_url`` is True), CLI streams this closure.
    """
    async def _stream(messages, tools, system, model=None, session_id=None, project_path=None):
        from .cli_adapter import get_adapter
        from .llm.cli import _stream_cli

        async for ev in _stream_cli(
            get_adapter(name), model, messages, tools, system, session_id, project_path,
        ):
            yield ev
    return _stream


PROVIDERS: dict[str, ProviderSpec] = {
    "anthropic": ProviderSpec(
        name="anthropic",
        label="Anthropic Claude API",
        transport="sdk",
        api_format="anthropic",
        agent_mode="openedit_loop",
        stream=_anthropic_stream(),
        missing_error=(
            "anthropic provider: required package not installed or "
            "ANTHROPIC_API_KEY missing. Install with `pip install anthropic` "
            "and set the key in Settings or as ANTHROPIC_API_KEY env var."
        ),
        default_model="claude-sonnet-4-5",
        models=(
            "claude-sonnet-4-5",
            "claude-3-5-sonnet-latest",
            "claude-3-5-haiku-latest",
            "claude-3-opus-latest",
        ),
        env_keys=("ANTHROPIC_API_KEY",),
        default_base_url="https://api.anthropic.com",
        requires_api_key=True,
        supports_custom_base_url=False,
        supports_custom_model=True,
        default_context_window=200_000,
        supports_tools=True,
        supports_images=True,
        context_strategy="full_history",
    ),
    "openai": ProviderSpec(
        name="openai",
        label="OpenAI API",
        transport="sdk",
        api_format="openai",
        agent_mode="openedit_loop",
        stream=_openai_stream(),
        missing_error=(
            "openai provider: required package not installed or "
            "OPENAI_API_KEY missing. Install with `pip install openai` "
            "and set the key in Settings or as OPENAI_API_KEY env var."
        ),
        default_model="gpt-4o",
        models=("gpt-4o", "gpt-4o-mini", "o3-mini"),
        env_keys=("OPENAI_API_KEY",),
        default_base_url="https://api.openai.com/v1",
        requires_api_key=True,
        supports_custom_base_url=False,
        supports_custom_model=True,
        default_context_window=128_000,
        supports_tools=True,
        supports_images=True,
        text_only_models=("o3-mini",),
        context_strategy="full_history",
    ),
    "gemini": ProviderSpec(
        name="gemini",
        label="Google Gemini API",
        transport="sdk",
        api_format="openai",
        agent_mode="openedit_loop",
        stream=_openai_compatible_stream_for("gemini"),
        missing_error=(
            "gemini provider: required package not installed or "
            "GEMINI_API_KEY missing. Install with `pip install openai` "
            "and set the key in Settings or as GEMINI_API_KEY env var."
        ),
        default_model="gemini-2.5-flash",
        models=(
            "gemini-2.5-flash",
            "gemini-2.5-pro",
            "gemini-2.5-flash-lite",
        ),
        env_keys=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        default_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        requires_api_key=True,
        supports_custom_base_url=False,
        supports_custom_model=True,
        default_context_window=1_048_576,
        supports_tools=True,
        supports_images=True,
        context_strategy="full_history",
    ),
    "openrouter": ProviderSpec(
        name="openrouter",
        label="OpenRouter",
        transport="sdk",
        api_format="openai",
        agent_mode="openedit_loop",
        stream=_openai_compatible_stream_for("openrouter"),
        missing_error=(
            "openrouter provider: required package not installed or "
            "OPENROUTER_API_KEY missing. Install with `pip install openai` "
            "and set the key in Settings or as OPENROUTER_API_KEY env var."
        ),
        default_model="anthropic/claude-sonnet-4",
        models=(
            "anthropic/claude-sonnet-4",
            "google/gemini-2.5-flash",
            "openai/gpt-4o",
            "deepseek/deepseek-chat-v3-0324",
        ),
        env_keys=("OPENROUTER_API_KEY",),
        default_base_url="https://openrouter.ai/api/v1",
        requires_api_key=True,
        supports_custom_base_url=False,
        supports_custom_model=True,
        default_headers=(("X-Title", "ClosedEdit"),),
        default_context_window=128_000,
        supports_tools=True,
        supports_images=True,
        text_only_models=("deepseek/deepseek-chat-v3-0324",),
        context_strategy="full_history",
    ),
    "deepseek": ProviderSpec(
        name="deepseek",
        label="DeepSeek API",
        transport="sdk",
        api_format="openai",
        agent_mode="openedit_loop",
        stream=_openai_compatible_stream_for("deepseek"),
        missing_error=(
            "deepseek provider: required package not installed or "
            "DEEPSEEK_API_KEY missing. Install with `pip install openai` "
            "and set the key in Settings or as DEEPSEEK_API_KEY env var."
        ),
        default_model="deepseek-chat",
        models=("deepseek-chat", "deepseek-reasoner"),
        env_keys=("DEEPSEEK_API_KEY",),
        default_base_url="https://api.deepseek.com/v1",
        requires_api_key=True,
        supports_custom_base_url=False,
        supports_custom_model=True,
        default_context_window=65_536,
        supports_tools=True,
        supports_images=False,
        text_only_models=("deepseek-chat", "deepseek-reasoner"),
        context_strategy="full_history",
    ),
    "ollama": ProviderSpec(
        name="ollama",
        label="Local Ollama",
        transport="sdk",
        api_format="openai",
        agent_mode="openedit_loop",
        stream=_openai_compatible_stream_for("ollama"),
        missing_error=(
            "ollama provider: required package `openai` not installed or "
            "local Ollama server unreachable. Install with `pip install openai` "
            "and run `ollama serve`."
        ),
        default_model="qwen2.5-vl",
        models=(
            "qwen2.5-vl",
            "llama3.2-vision",
            "gemma3",
            "qwen2.5",
            "llama3.1",
            "deepseek-r1",
        ),
        env_keys=("OLLAMA_API_KEY",),
        default_base_url="http://localhost:11434/v1",
        base_url_env_keys=("OLLAMA_BASE_URL", "OLLAMA_HOST"),
        requires_api_key=False,
        supports_custom_base_url=True,
        supports_custom_model=True,
        default_context_window=32_768,
        supports_tools=True,
        supports_images=True,
        text_only_models=("qwen2.5", "llama3.1", "deepseek-r1"),
        context_strategy="full_history",
    ),
    "openai_compatible": ProviderSpec(
        name="openai_compatible",
        label="Custom OpenAI-Compatible",
        transport="sdk",
        api_format="openai",
        agent_mode="openedit_loop",
        stream=_openai_compatible_stream_for("openai_compatible"),
        missing_error=(
            "openai_compatible provider: required package `openai` not installed "
            "or endpoint unreachable. Install with `pip install openai` and "
            "configure the Base URL in Settings."
        ),
        default_model="local-model",
        models=("local-model",),
        env_keys=("OPENAI_COMPATIBLE_API_KEY",),
        default_base_url="http://localhost:1234/v1",
        base_url_env_keys=("OPENAI_COMPATIBLE_BASE_URL", "OPEN_EDIT_LLM_BASE_URL"),
        requires_api_key=False,
        supports_custom_base_url=True,
        supports_custom_model=True,
        default_context_window=32_768,
        supports_tools=True,
        supports_images=False,
        context_strategy="full_history",
    ),
    "opencode": ProviderSpec(
        name="opencode",
        label="OpenCode CLI",
        transport="cli",
        api_format="cli",
        agent_mode="native_cli",
        stream=_cli_stream_for("opencode"),
        missing_error=(
            "opencode provider: `opencode` binary not found on PATH. "
            "Install opencode (see https://opencode.ai) and ensure the "
            "binary is on PATH."
        ),
        default_model="opencode-go/minimax-m3",
        models=(
            "opencode-go/minimax-m3",
            "opencode-go/claude-sonnet-4-5",
            "opencode-go/deepseek-v4-pro",
        ),
        binary_names=("opencode",),
        env_keys=("OPENCODE_API_KEY", "OPEN_EDIT_LLM_API_KEY"),
        default_context_window=200_000,
        supports_tools=True,
        supports_images=True,
        context_strategy="full_history",
    ),
    "antigravity": ProviderSpec(
        name="antigravity",
        label="Antigravity (Google)",
        transport="cli",
        api_format="cli",
        agent_mode="chat_only",
        stream=_cli_stream_for("antigravity"),
        missing_error=(
            "antigravity provider: `antigravity` binary not found on "
            "PATH. Install antigravity and ensure the binary is on PATH."
        ),
        default_model="gemini-2.5-flash",
        models=(
            "gemini-2.5-flash",
            "gemini-3.5-flash-high",
            "gemini-3.5-flash-medium",
            "gemini-3.6-flash-high",
            "gemini-3.1-pro-high",
            "claude-sonnet-4.6",
            "claude-opus-4.6",
            "gpt-oss-120b",
        ),
        binary_names=("agy", "antigravity"),
        env_keys=("ANTIGRAVITY_API_KEY", "OPEN_EDIT_ANTIGRAVITY_KEY"),
        default_context_window=128_000,
        supports_tools=False,
        supports_images=False,
        context_strategy="full_history",
    ),
    "jcode": ProviderSpec(
        name="jcode",
        label="JCode CLI",
        transport="cli",
        api_format="cli",
        agent_mode="chat_only",
        hidden=True,
        stream=_cli_stream_for("jcode"),
        missing_error=(
            "jcode provider: `jcode` binary not found on PATH. Install "
            "jcode and ensure the binary is on PATH."
        ),
        default_model="jcode-default",
        models=("jcode-default",),
        binary_names=("jcode",),
        env_keys=("JCODE_API_KEY",),
        default_context_window=32_768,
        supports_tools=False,
        supports_images=False,
        context_strategy="stateless",
    ),
}


# Curated lightweight model capability catalog keyed by lowercased model ID.
# Provider-scoped qualifiers (e.g. ``anthropic/claude-sonnet-4``) and Ollama
# tag suffixes (e.g. ``qwen2.5-vl:7b``) are normalized during resolution.
MODEL_CAPABILITIES: dict[str, ModelCapabilities] = {
    # Anthropic
    "claude-sonnet-4-5": ModelCapabilities(True, False, True, 200_000, "model_registry"),
    "claude-sonnet-4": ModelCapabilities(True, False, True, 200_000, "model_registry"),
    "claude-opus-4-1": ModelCapabilities(True, False, True, 200_000, "model_registry"),
    "claude-opus-4": ModelCapabilities(True, False, True, 200_000, "model_registry"),
    "claude-3-5-sonnet-latest": ModelCapabilities(True, False, True, 200_000, "model_registry"),
    "claude-3-5-haiku-latest": ModelCapabilities(True, False, True, 200_000, "model_registry"),
    "claude-3-opus-latest": ModelCapabilities(True, False, True, 200_000, "model_registry"),
    "claude-3-haiku-20240307": ModelCapabilities(True, False, True, 200_000, "model_registry"),
    # OpenAI
    "gpt-4o": ModelCapabilities(True, False, True, 128_000, "model_registry"),
    "gpt-4o-mini": ModelCapabilities(True, False, True, 128_000, "model_registry"),
    "gpt-4.1": ModelCapabilities(True, False, True, 1_047_576, "model_registry"),
    "gpt-4.1-mini": ModelCapabilities(True, False, True, 1_047_576, "model_registry"),
    "gpt-4-turbo": ModelCapabilities(True, False, True, 128_000, "model_registry"),
    "o1": ModelCapabilities(True, False, True, 200_000, "model_registry"),
    "o3": ModelCapabilities(True, False, True, 200_000, "model_registry"),
    "o3-mini": ModelCapabilities(False, False, True, 200_000, "model_registry"),
    "o4-mini": ModelCapabilities(True, False, True, 200_000, "model_registry"),
    # Google Gemini (native multimodal including video)
    "gemini-2.5-pro": ModelCapabilities(True, True, True, 1_048_576, "model_registry"),
    "gemini-2.5-flash": ModelCapabilities(True, True, True, 1_048_576, "model_registry"),
    "gemini-2.5-flash-lite": ModelCapabilities(True, True, True, 1_048_576, "model_registry"),
    "gemini-2.0-flash": ModelCapabilities(True, True, True, 1_048_576, "model_registry"),
    "gemini-1.5-pro": ModelCapabilities(True, True, True, 2_097_152, "model_registry"),
    "gemini-1.5-flash": ModelCapabilities(True, True, True, 1_048_576, "model_registry"),
    # DeepSeek (text-only)
    "deepseek-chat": ModelCapabilities(False, False, True, 65_536, "model_registry"),
    "deepseek-chat-v3-0324": ModelCapabilities(False, False, True, 131_072, "model_registry"),
    "deepseek-reasoner": ModelCapabilities(False, False, False, 65_536, "model_registry"),
    "deepseek-r1": ModelCapabilities(False, False, False, 65_536, "model_registry"),
    # Local Ollama (vision + text presets)
    "qwen2.5-vl": ModelCapabilities(True, False, True, 32_768, "model_registry"),
    "qwen2.5vl": ModelCapabilities(True, False, True, 32_768, "model_registry"),
    "llama3.2-vision": ModelCapabilities(True, False, True, 131_072, "model_registry"),
    "gemma3": ModelCapabilities(True, False, True, 131_072, "model_registry"),
    "llava": ModelCapabilities(True, False, False, 32_768, "model_registry"),
    "qwen2.5": ModelCapabilities(False, False, True, 32_768, "model_registry"),
    "qwen3": ModelCapabilities(False, False, True, 40_960, "model_registry"),
    "llama3.1": ModelCapabilities(False, False, True, 131_072, "model_registry"),
    "llama3.2": ModelCapabilities(False, False, True, 131_072, "model_registry"),
    "llama3.3": ModelCapabilities(False, False, True, 131_072, "model_registry"),
    "mistral": ModelCapabilities(False, False, True, 32_768, "model_registry"),
}


def _apply_provider_constraints(
    caps: ModelCapabilities, spec: ProviderSpec | None,
) -> ModelCapabilities:
    """Clamp model capabilities by what the selected provider transport allows."""
    if spec is None:
        return caps
    supports_vision = caps.supports_vision and spec.supports_images
    supports_native_video = caps.supports_native_video and supports_vision
    supports_tool_use = caps.supports_tool_use and spec.supports_tools
    if (
        supports_vision == caps.supports_vision
        and supports_native_video == caps.supports_native_video
        and supports_tool_use == caps.supports_tool_use
    ):
        return caps
    return ModelCapabilities(
        supports_vision=supports_vision,
        supports_native_video=supports_native_video,
        supports_tool_use=supports_tool_use,
        context_window=caps.context_window,
        source=caps.source,
    )


def _lookup_models_store(
    model_id: str,
    models_store_path: Path | None,
    spec: ProviderSpec | None,
) -> tuple[ModelCapabilities, list[str]] | None:
    """Read local ``models-store.json`` capability overrides, if present."""
    path = models_store_path
    if path is None:
        path = Path.home() / ".config" / "open_edit" / "models-store.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    default_tools = spec.supports_tools if spec is not None else True
    default_ctx = spec.default_context_window if spec is not None else 32_768
    for _provider, payload in data.items():
        if not isinstance(payload, dict):
            continue
        models = payload.get("models", [])
        if not isinstance(models, list):
            continue
        for model in models:
            if not isinstance(model, dict) or model.get("id") != model_id:
                continue
            inputs = model.get("input", ["text"])
            if not isinstance(inputs, list) or any(not isinstance(item, str) for item in inputs):
                return None
            raw_ctx = model.get("contextWindow", model.get("context_window", default_ctx))
            try:
                ctx = int(raw_ctx) if raw_ctx else default_ctx
            except (TypeError, ValueError):
                ctx = default_ctx
            tool_flag = model.get("supports_tool_use", model.get("toolUse", default_tools))
            caps = ModelCapabilities(
                supports_vision="image" in inputs,
                supports_native_video="video" in inputs,
                supports_tool_use=bool(tool_flag),
                context_window=ctx,
                source="models_store",
            )
            return caps, list(inputs)
    return None


def _heuristic_capabilities(
    normalized_id: str, spec: ProviderSpec | None,
) -> ModelCapabilities | None:
    """Best-effort capability lookup for custom/newer model IDs from known families."""
    low = normalized_id.lower()
    if low.startswith(("gemini-1.5-", "gemini-2.", "gemini-3.")):
        return ModelCapabilities(True, True, True, 1_048_576, "heuristic")
    if low.startswith(("claude-3", "claude-4", "claude-sonnet", "claude-opus", "claude-haiku")):
        return ModelCapabilities(True, False, True, 200_000, "heuristic")
    if low.startswith(("gpt-4o", "gpt-4.1", "gpt-4.5", "gpt-5")):
        ctx = 1_047_576 if low.startswith("gpt-4.1") else 128_000
        return ModelCapabilities(True, False, True, ctx, "heuristic")
    if low.startswith("deepseek-"):
        tool_use = "reasoner" not in low and "-r1" not in low
        return ModelCapabilities(False, False, tool_use, 65_536, "heuristic")
    if any(token in low for token in ("-vl", "vl-", "vision", "llava", "pixtral", "minicpm-v")):
        default_ctx = spec.default_context_window if spec is not None else 32_768
        return ModelCapabilities(True, False, True, default_ctx, "heuristic")
    return None


def resolve_model_capabilities(
    model_id: str,
    provider: str | None = None,
    models_store_path: Path | None = None,
) -> ModelCapabilities:
    """Resolve capability metadata for ``(provider, model_id)``.

    Precedence:
    1. Local ``~/.config/open_edit/models-store.json`` overrides (if present).
    2. Curated :data:`MODEL_CAPABILITIES` (exact ID, ``org/model`` suffix,
       or Ollama ``name:tag`` base name).
    3. Registered :data:`PROVIDERS` model list.
    4. Known model-family heuristics for newer custom model IDs.
    5. Conservative fallback (``supports_vision=False``, ``supports_native_video=False``).
    """
    spec = PROVIDERS.get(provider.lower()) if provider else None

    store_hit = _lookup_models_store(model_id, models_store_path, spec)
    if store_hit is not None:
        return _apply_provider_constraints(store_hit[0], spec)

    cleaned = (model_id or "").strip()
    low = cleaned.lower()
    candidates: list[str] = []
    if low:
        candidates.append(low)
        if "/" in low:
            candidates.append(low.rsplit("/", 1)[-1])
        for candidate in list(candidates):
            if ":" in candidate:
                candidates.append(candidate.split(":", 1)[0])

    for candidate in candidates:
        if candidate in MODEL_CAPABILITIES:
            return _apply_provider_constraints(MODEL_CAPABILITIES[candidate], spec)

    search_specs = [spec] if spec is not None else list(PROVIDERS.values())
    for candidate_spec in search_specs:
        if candidate_spec is not None and cleaned in candidate_spec.models:
            vision = candidate_spec.supports_images and cleaned not in candidate_spec.text_only_models
            return ModelCapabilities(
                supports_vision=vision,
                supports_native_video=False,
                supports_tool_use=candidate_spec.supports_tools,
                context_window=candidate_spec.default_context_window,
                source="provider_registry",
            )

    for candidate in candidates:
        heuristic = _heuristic_capabilities(candidate, spec)
        if heuristic is not None:
            return _apply_provider_constraints(heuristic, spec)

    return ModelCapabilities(
        supports_vision=False,
        supports_native_video=False,
        supports_tool_use=spec.supports_tools if spec is not None else False,
        context_window=spec.default_context_window if spec is not None else 32_768,
        source="unknown",
    )


def resolve_provider(name: str) -> ProviderSpec:
    """Return the :class:`ProviderSpec` for ``name``.

    Raises ``KeyError`` with a helpful message if not registered.
    """
    if name not in PROVIDERS:
        registered = ", ".join(sorted(PROVIDERS))
        raise KeyError(
            f"unknown LLM provider: {name!r}; expected one of: {registered}"
        )
    return PROVIDERS[name]


def list_provider_specs() -> list[ProviderSpec]:
    """All registered providers, sorted by name (including hidden)."""
    return sorted(PROVIDERS.values(), key=lambda s: s.name)


def list_visible_providers() -> list[ProviderSpec]:
    """Non-hidden providers, sorted by name.

    This is the list shown in the UI dropdown and exposed over the API.
    """
    return sorted(
        (s for s in PROVIDERS.values() if not s.hidden),
        key=lambda s: s.name,
    )


def list_provider_ids() -> list[str]:
    """Sorted provider ids (including hidden)."""
    return sorted(PROVIDERS)


def provider_default_model(name: str) -> str:
    """Return the default model for a provider, or ``""`` if unknown."""
    spec = PROVIDERS.get(name)
    return spec.default_model if spec else ""


def get_provider_models(name: str) -> list[str]:
    """Return the model list for a provider.

    For CLI providers, this may shell out to discover models
    (e.g. ``opencode models``).  Returns an empty list for unknown
    providers.
    """
    spec = PROVIDERS.get(name)
    if spec is None:
        return []
    if spec.transport == "cli":
        from .cli_adapter import get_adapter
        try:
            adapter = get_adapter(name)
            return list(adapter.available_models())
        except KeyError:
            pass
    return list(spec.models)
