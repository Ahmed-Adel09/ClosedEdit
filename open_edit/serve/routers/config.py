"""Config routes: llm-config, test-connection, runtimes, keys, ui-config, provider models."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..auth import _check_rate_limit
from ..review_mode import (
    auto_preview_enabled,
    auto_proxy_enabled,
    is_review_only,
    preview_chunks_enabled,
)
from .projects import _require_project

router = APIRouter()


class LLMConfigRequest(BaseModel):
    provider: str
    model: str
    base_url: str | None = None


class LLMConfigResponse(BaseModel):
    provider: str
    model: str
    base_url: str = ""
    available_providers: list[str]
    available_models: list[str]
    provider_capabilities: list[dict[str, Any]] = Field(default_factory=list)
    model_capabilities: dict[str, Any] = Field(default_factory=dict)


class TestConnectionRequest(BaseModel):
    provider: str
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    project_id: str | None = None


class SaveKeyRequest(BaseModel):
    provider: str
    key: str


def _require_agent_mode() -> None:
    if is_review_only():
        raise HTTPException(status_code=404, detail="not available in review-only mode")


def _serialize_provider_capabilities() -> list[dict[str, Any]]:
    from .. import providers as providers_mod

    return [
        {
            "id": spec.name,
            "label": spec.label,
            "transport": spec.transport,
            "api_format": spec.api_format,
            "agent_mode": spec.agent_mode,
            "default_model": spec.default_model,
            "default_base_url": spec.default_base_url,
            "requires_api_key": spec.requires_api_key,
            "supports_custom_base_url": spec.supports_custom_base_url,
            "supports_custom_model": spec.supports_custom_model,
            "supports_tools": spec.supports_tools,
            "supports_images": spec.supports_images,
            "supports_sessions": spec.supports_sessions,
            "context_strategy": spec.context_strategy,
            "env_keys": list(spec.env_keys),
        }
        for spec in providers_mod.list_visible_providers()
    ]


@router.get("/api/ui-config")
async def get_ui_config() -> dict[str, Any]:
    """Frontend mode flags (review studio vs full agent UI)."""
    from open_edit.integrations.readiness import readiness

    setup = await asyncio.to_thread(readiness)
    return {
        "mode": "review" if is_review_only() else "full",
        "review_only": is_review_only(),
        "auto_proxy": auto_proxy_enabled(),
        "auto_preview": auto_preview_enabled(),
        "preview_chunks": preview_chunks_enabled(),
        "capabilities": setup['capabilities'],
    }


@router.get('/api/setup')
async def get_setup() -> dict:
    from open_edit.integrations.readiness import readiness

    return await asyncio.to_thread(readiness)


@router.get("/api/projects/{project_id}/llm-config")
async def get_llm_config(project_id: str) -> LLMConfigResponse:
    """Return the project's LLM provider + model config."""
    _require_agent_mode()
    from .. import llm_config as llm_config_mod
    from .. import providers as providers_mod

    state = await _require_project(project_id)
    project_path = Path(state.path)

    try:
        cfg = llm_config_mod.load_llm_config(project_path)
    except llm_config_mod.LLMConfigError as exc:
        raise HTTPException(status_code=500, detail=f"invalid LLM config: {exc}") from exc
    available_models = await asyncio.to_thread(providers_mod.get_provider_models, cfg.provider)
    model_caps = providers_mod.resolve_model_capabilities(
        cfg.model, provider=cfg.provider,
    ).to_dict()
    return LLMConfigResponse(
        provider=cfg.provider,
        model=cfg.model,
        base_url=cfg.base_url,
        available_providers=[s.name for s in providers_mod.list_visible_providers()],
        available_models=available_models,
        provider_capabilities=_serialize_provider_capabilities(),
        model_capabilities=model_caps,
    )


@router.put("/api/projects/{project_id}/llm-config")
async def put_llm_config(project_id: str, req: LLMConfigRequest) -> LLMConfigResponse:
    """Persist the project's LLM provider + model config."""
    _require_agent_mode()
    from .. import llm_config as llm_config_mod
    from .. import providers as providers_mod

    visible = [s.name for s in providers_mod.list_visible_providers()]
    if req.provider not in visible:
        raise HTTPException(
            status_code=400,
            detail=(
                f"unknown provider {req.provider!r}; "
                f"expected one of: {', '.join(visible)}."
            ),
        )
    if not req.model or not req.model.strip():
        raise HTTPException(status_code=400, detail="model must be a non-empty string")
    state = await _require_project(project_id)
    project_path = Path(state.path)
    spec = providers_mod.resolve_provider(req.provider)
    # Prevent base_url bleed: only persist base_url for providers that support it.
    requested_base_url = (req.base_url or "").strip() if spec.supports_custom_base_url else ""
    try:
        cfg = llm_config_mod.LLMConfig(
            provider=req.provider,
            model=req.model.strip(),
            base_url=requested_base_url,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        llm_config_mod.save_llm_config(project_path, cfg)
    except (llm_config_mod.LLMConfigError, OSError) as exc:
        raise HTTPException(status_code=500, detail=f"failed to save LLM config: {exc}") from exc
    avail_models = await asyncio.to_thread(providers_mod.get_provider_models, cfg.provider)
    model_caps = providers_mod.resolve_model_capabilities(
        cfg.model, provider=cfg.provider,
    ).to_dict()
    return LLMConfigResponse(
        provider=cfg.provider,
        model=cfg.model,
        base_url=cfg.base_url,
        available_providers=visible,
        available_models=avail_models,
        provider_capabilities=_serialize_provider_capabilities(),
        model_capabilities=model_caps,
    )


@router.post("/api/llm/test-connection")
async def post_test_connection(req: TestConnectionRequest) -> JSONResponse:
    """Verify connectivity, credentials, and capabilities for an LLM provider."""
    _require_agent_mode()
    _check_rate_limit("llm:test_connection", max_requests=20, window_sec=60)
    from .. import llm_config as llm_config_mod
    from .. import providers as providers_mod
    from ..llm.connection import test_provider_connection

    provider = req.provider.strip().lower()
    visible = [s.name for s in providers_mod.list_visible_providers()]
    if provider not in visible:
        raise HTTPException(
            status_code=400,
            detail=f"unknown provider {req.provider!r}; expected one of: {', '.join(visible)}.",
        )

    spec = providers_mod.resolve_provider(provider)
    base_url = (req.base_url or "").strip() if spec.supports_custom_base_url else None
    if spec.supports_custom_base_url and not base_url and req.project_id:
        state = await _require_project(req.project_id)
        try:
            cfg = llm_config_mod.load_llm_config(Path(state.path))
            if cfg.provider == provider and cfg.base_url:
                base_url = cfg.base_url
        except llm_config_mod.LLMConfigError:
            pass

    if base_url:
        try:
            llm_config_mod.validate_base_url(base_url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    result = await asyncio.to_thread(
        test_provider_connection,
        provider,
        model=req.model,
        base_url=base_url,
        api_key=req.api_key,
    )
    return JSONResponse(result)


@router.get("/api/runtimes")
async def list_discovered_runtimes() -> JSONResponse:
    """Return auto-discovered CLI runtimes across system PATH and GUI directories."""
    _require_agent_mode()
    from ..runtimes.registry import discover_runtimes
    runtimes = discover_runtimes()
    return JSONResponse({"runtimes": [r.to_dict() for r in runtimes]})


@router.get("/api/settings/keys")
async def get_settings_keys() -> JSONResponse:
    """Return masked status summary of API keys (from env or ~/.open_edit/keys.json)."""
    _require_agent_mode()
    from ..runtimes.keys_store import get_masked_keys_summary
    return JSONResponse(get_masked_keys_summary())


@router.put("/api/settings/keys")
async def put_settings_key(req: SaveKeyRequest) -> JSONResponse:
    """Save an API key to ~/.open_edit/keys.json with 0600 permissions."""
    _require_agent_mode()
    _check_rate_limit("settings:keys", max_requests=10, window_sec=60)
    from ..runtimes.keys_store import get_masked_keys_summary, save_stored_key
    provider = req.provider.strip().lower()
    if not provider:
        raise HTTPException(status_code=400, detail="provider is required")
    save_stored_key(provider, req.key)
    return JSONResponse({
        "status": "saved",
        "provider": provider,
        "keys": get_masked_keys_summary(),
    })


@router.get("/api/llm/providers/{provider}/models")
async def get_provider_models(provider: str) -> dict[str, list[str]]:
    """Return available models for a given provider."""
    _require_agent_mode()
    from .. import providers as providers_mod
    models = await asyncio.to_thread(providers_mod.get_provider_models, provider)
    return {"models": models}
