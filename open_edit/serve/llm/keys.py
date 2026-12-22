"""Key / base URL / model / provider resolution for the LLM client."""
from __future__ import annotations

import os
from pathlib import Path


def _api_key(provider: str | None = None) -> str:
    """Resolve an API key for *provider*.

    Resolution order (first non-empty wins):
    1. Provider-declared ``env_keys`` from ``providers.py`` (e.g.
       ``GEMINI_API_KEY``, ``GOOGLE_API_KEY``) plus
       ``<PROVIDER>_API_KEY`` / ``OPEN_EDIT_<PROVIDER>_KEY``.
    2. ``OPEN_EDIT_LLM_API_KEY`` only when ``OPEN_EDIT_LLM_API_KEY_PROVIDER``
       (or ``OPEN_EDIT_LLM_PROVIDER``) explicitly names this provider.
    3. Per-provider stored key from ``~/.open_edit/keys.json``.

    For providers with ``requires_api_key=False`` (e.g. local Ollama or
    custom local endpoints), returns ``""`` instead of raising when no key
    is configured. Never falls through to another provider's key or env var.
    """
    if not provider:
        raise RuntimeError("_api_key requires a provider name")

    from ..providers import PROVIDERS

    p_lower = provider.strip().lower()
    spec = PROVIDERS.get(p_lower)

    # 1. Provider-specific env vars (canonical spec keys first, then conventions).
    provider_upper = p_lower.upper().replace("-", "_")
    env_candidates: list[str] = []
    if spec is not None:
        env_candidates.extend(spec.env_keys)
    for var in (f"{provider_upper}_API_KEY", f"OPEN_EDIT_{provider_upper}_KEY"):
        if var not in env_candidates:
            env_candidates.append(var)
    for var in env_candidates:
        val = os.environ.get(var, "").strip()
        if val:
            return val

    # 2. A generic override is intentionally provider-scoped.  Without the
    # companion selector, a key left over for another provider could be sent
    # to the wrong SDK.
    val = os.environ.get("OPEN_EDIT_LLM_API_KEY", "").strip()
    override_provider = os.environ.get("OPEN_EDIT_LLM_API_KEY_PROVIDER", "").strip().lower()
    selected_provider = _provider()
    if val and (override_provider == p_lower or (
        not override_provider and selected_provider == p_lower
    )):
        return val

    # 3. Stored key.
    from ..runtimes.keys_store import get_stored_key
    val = get_stored_key(p_lower) or ""
    if val:
        return val

    if spec is not None and not spec.requires_api_key:
        return ""

    primary_var = spec.env_keys[0] if (spec and spec.env_keys) else f"{provider_upper}_API_KEY"
    raise RuntimeError(
        f"{p_lower} provider: no API key found. "
        f"Set {primary_var} or configure a key in Settings."
    )


def _normalize_ollama_host(raw: str) -> str:
    """Turn an ``OLLAMA_HOST`` value (e.g. ``127.0.0.1:11434``) into a ``/v1`` URL."""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"http://{cleaned}"
    stripped = cleaned.rstrip("/")
    if not stripped.endswith("/v1"):
        stripped = f"{stripped}/v1"
    return stripped


def _base_url(provider: str, override: str | None = None) -> str:
    """Resolve the API base URL for *provider*.

    Fixed-endpoint providers (``supports_custom_base_url=False``) always
    resolve to their canonical ``spec.default_base_url`` and ignore any
    per-project or custom override, preventing ``base_url`` bleed when
    switching away from Ollama or Custom OpenAI-Compatible.
    """
    from ..providers import PROVIDERS

    p_lower = (provider or "").strip().lower()
    spec = PROVIDERS.get(p_lower)
    if spec is None:
        return ""
    if not spec.supports_custom_base_url:
        return spec.default_base_url

    if override and override.strip():
        return override.strip()

    for var in spec.base_url_env_keys:
        val = os.environ.get(var, "").strip()
        if not val:
            continue
        if var == "OLLAMA_HOST":
            return _normalize_ollama_host(val)
        return val

    return spec.default_base_url


def _model() -> str:
    return os.environ.get("OPEN_EDIT_LLM_MODEL", "claude-sonnet-4-5").strip()


def _provider() -> str:
    return os.environ.get("OPEN_EDIT_LLM_PROVIDER", "anthropic").strip().lower()


def _max_tokens() -> int:
    try:
        return int(os.environ.get("OPEN_EDIT_LLM_MAX_TOKENS", "4096"))
    except ValueError:
        return 4096


def effective_provider(project_path: str | None) -> str:
    """Resolve the provider that ``stream_chat`` would use for this project.

    Mirrors the resolution order inside ``stream_chat``: per-project
    ``.open_edit/config.toml`` (if present and valid) beats the
    ``OPEN_EDIT_LLM_PROVIDER`` env var. The agent loop needs this to
    decide whether the provider owns the agent loop (CLI providers)
    before it starts streaming — it cannot learn it from the event
    stream itself.
    """
    if project_path is not None:
        try:
            proj_dir = Path(project_path)
        except (TypeError, ValueError):
            proj_dir = None  # type: ignore[assignment]
        if proj_dir is not None and (proj_dir / ".open_edit" / "config.toml").is_file():
            try:
                from ..llm_config import load_llm_config
                cfg = load_llm_config(proj_dir)
                if cfg.provider:
                    return cfg.provider
            except Exception:
                pass  # fall back to env on any error
    return _provider()
