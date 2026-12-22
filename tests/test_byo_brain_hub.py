"""Tests for Milestone 1: Universal BYO-Brain Hub.

Covers:
- First-class provider presets (Gemini, OpenRouter, DeepSeek, Ollama, Custom)
- Custom base_url validation & anti-bleed enforcement across fixed endpoints
- Custom model ID support for all SDK providers
- Lightweight ModelCapabilities resolution & visual_verify / agent-loop wiring
- OpenAI-compatible streaming dispatch, keyless local Ollama, and pricing
- Hardened connection testing (timeout bounds, slash normalization, redaction,
  Ollama /api/tags fallback, and POST /api/llm/test-connection route)
"""
from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from open_edit.serve import cost as cost_mod
from open_edit.serve import visual_verify
from open_edit.serve.app import app
from open_edit.serve.llm import connection as conn_mod
from open_edit.serve.llm import stream_chat
from open_edit.serve.llm.keys import _api_key, _base_url
from open_edit.serve.llm_config import (
    LLMConfig,
    LLMConfigError,
    load_llm_config,
    save_llm_config,
)
from open_edit.serve.providers import (
    PROVIDERS,
    ModelCapabilities,
    resolve_model_capabilities,
)


@pytest.fixture
def client_and_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> tuple[TestClient, Path, str]:
    monkeypatch.setenv("OPEN_EDIT_PROJECTS_ROOT", str(tmp_path))
    monkeypatch.setenv("OPEN_EDIT_REVIEW_ONLY", "0")
    from open_edit.serve import projects as projects_mod

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        info = loop.run_until_complete(projects_mod.create_project("brain_hub"))
        state = loop.run_until_complete(projects_mod.get_project_state(info.id))
    finally:
        loop.close()
    return TestClient(app), Path(state.path), info.id


# ---------------------------------------------------------------------------
# 1. Config validation, custom base_url, and anti-bleed enforcement
# ---------------------------------------------------------------------------

def test_llm_config_roundtrips_base_url_for_ollama_and_custom(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPEN_EDIT_LLM_PROVIDER", raising=False)
    monkeypatch.delenv("OPEN_EDIT_LLM_MODEL", raising=False)

    cfg = LLMConfig(
        provider="ollama",
        model="qwen2.5-vl:7b",
        base_url="http://192.168.1.20:11434/v1",
    )
    save_llm_config(tmp_path, cfg)
    loaded = load_llm_config(tmp_path)
    assert loaded.provider == "ollama"
    assert loaded.model == "qwen2.5-vl:7b"
    assert loaded.base_url == "http://192.168.1.20:11434/v1"

    custom = LLMConfig(
        provider="openai_compatible",
        model="my-vllm/qwen-32b",
        base_url="https://llm.internal.example/v1",
    )
    save_llm_config(tmp_path, custom)
    loaded_custom = load_llm_config(tmp_path)
    assert loaded_custom == custom


@pytest.mark.parametrize("bad_url", [
    "file:///etc/passwd",
    "ftp://localhost:11434/v1",
    "not-a-url",
    "http://",
])
def test_llm_config_rejects_invalid_base_url_scheme(bad_url: str) -> None:
    with pytest.raises(ValueError, match="http:// or https://"):
        LLMConfig(provider="ollama", model="qwen2.5", base_url=bad_url)


@pytest.mark.parametrize("fixed_provider,model", [
    ("openai", "gpt-4o"),
    ("anthropic", "claude-sonnet-4-5"),
    ("gemini", "gemini-2.5-flash"),
    ("openrouter", "anthropic/claude-sonnet-4"),
    ("deepseek", "deepseek-chat"),
])
def test_base_url_does_not_bleed_into_fixed_endpoint_providers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixed_provider: str,
    model: str,
) -> None:
    # Even if a stale base_url is present in config.toml or passed explicitly,
    # fixed-endpoint providers must ignore and clear it.
    monkeypatch.setenv("OPEN_EDIT_LLM_BASE_URL", "http://localhost:1234/v1")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")

    cfg = LLMConfig(
        provider=fixed_provider,
        model=model,
        base_url="http://localhost:11434/v1",
    )
    assert cfg.base_url == ""

    cfg_dir = tmp_path / ".open_edit"
    cfg_dir.mkdir(exist_ok=True)
    (cfg_dir / "config.toml").write_text(
        f'[llm]\nprovider = "{fixed_provider}"\nmodel = "{model}"\n'
        'base_url = "http://localhost:11434/v1"\n',
        encoding="utf-8",
    )
    loaded = load_llm_config(tmp_path)
    assert loaded.base_url == ""

    resolved = _base_url(fixed_provider, override="http://localhost:11434/v1")
    assert resolved == PROVIDERS[fixed_provider].default_base_url
    assert "localhost" not in resolved


def test_put_llm_config_clears_base_url_when_switching_from_ollama_to_fixed(
    client_and_project: tuple[TestClient, Path, str],
) -> None:
    client, project_path, project_id = client_and_project

    r1 = client.put(
        f"/api/projects/{project_id}/llm-config",
        json={
            "provider": "ollama",
            "model": "qwen2.5-vl:7b",
            "base_url": "http://127.0.0.1:11434/v1",
        },
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["base_url"] == "http://127.0.0.1:11434/v1"

    # Switch to DeepSeek (even if client mistakenly sends the old base_url).
    r2 = client.put(
        f"/api/projects/{project_id}/llm-config",
        json={
            "provider": "deepseek",
            "model": "deepseek-chat",
            "base_url": "http://127.0.0.1:11434/v1",
        },
    )
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["provider"] == "deepseek"
    assert body["base_url"] == ""
    assert body["model_capabilities"]["supports_vision"] is False
    assert body["model_capabilities"]["supports_tool_use"] is True

    toml_text = (project_path / ".open_edit" / "config.toml").read_text(encoding="utf-8")
    assert "base_url" not in toml_text


@pytest.mark.parametrize("provider,custom_model", [
    ("anthropic", "claude-opus-4-6-custom"),
    ("openai", "gpt-5.4-preview"),
    ("gemini", "gemini-3.0-flash-exp"),
    ("openrouter", "mistralai/pixtral-large-2411"),
    ("deepseek", "deepseek-v4-custom"),
    ("ollama", "qwen2.5-vl:32b-q4_K_M"),
    ("openai_compatible", "org/my-finetuned-model"),
])
def test_custom_model_id_accepted_for_every_sdk_provider(
    client_and_project: tuple[TestClient, Path, str],
    provider: str,
    custom_model: str,
) -> None:
    client, _, project_id = client_and_project
    r = client.put(
        f"/api/projects/{project_id}/llm-config",
        json={"provider": provider, "model": custom_model},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider"] == provider
    assert body["model"] == custom_model
    assert "model_capabilities" in body


def test_load_llm_config_rejects_non_string_base_url(tmp_path: Path) -> None:
    cfg_dir = tmp_path / ".open_edit"
    cfg_dir.mkdir()
    (cfg_dir / "config.toml").write_text(
        '[llm]\nprovider = "ollama"\nmodel = "qwen2.5"\nbase_url = 123\n',
        encoding="utf-8",
    )
    with pytest.raises(LLMConfigError, match="base_url"):
        load_llm_config(tmp_path)


# ---------------------------------------------------------------------------
# 2. Model capability resolution
# ---------------------------------------------------------------------------

def test_resolve_model_capabilities_known_models() -> None:
    gemini = resolve_model_capabilities("gemini-2.5-pro", provider="gemini")
    assert isinstance(gemini, ModelCapabilities)
    assert gemini.supports_vision is True
    assert gemini.supports_native_video is True
    assert gemini.supports_tool_use is True
    assert gemini.context_window == 1_048_576

    claude = resolve_model_capabilities("claude-sonnet-4-5", provider="anthropic")
    assert claude.supports_vision is True
    assert claude.supports_native_video is False
    assert claude.supports_tool_use is True
    assert claude.context_window == 200_000

    deepseek = resolve_model_capabilities("deepseek-chat", provider="deepseek")
    assert deepseek.supports_vision is False
    assert deepseek.supports_native_video is False
    assert deepseek.supports_tool_use is True

    ollama_vl = resolve_model_capabilities("qwen2.5-vl:7b", provider="ollama")
    assert ollama_vl.supports_vision is True
    assert ollama_vl.supports_native_video is False
    assert ollama_vl.supports_tool_use is True

    ollama_text = resolve_model_capabilities("llama3.1:8b", provider="ollama")
    assert ollama_text.supports_vision is False
    assert ollama_text.supports_tool_use is True

    openrouter_gemini = resolve_model_capabilities("google/gemini-2.5-flash", provider="openrouter")
    assert openrouter_gemini.supports_vision is True
    assert openrouter_gemini.supports_native_video is True


def test_resolve_model_capabilities_clamped_by_chat_only_provider() -> None:
    # antigravity is chat-only (supports_tools=False, supports_images=False)
    caps = resolve_model_capabilities("gemini-2.5-flash", provider="antigravity")
    assert caps.supports_vision is False
    assert caps.supports_native_video is False
    assert caps.supports_tool_use is False


def test_resolve_model_capabilities_unknown_and_heuristics() -> None:
    unknown = resolve_model_capabilities("mystery-local-7b", provider="openai_compatible")
    assert unknown.supports_vision is False
    assert unknown.supports_native_video is False
    assert unknown.supports_tool_use is True
    assert unknown.source == "unknown"

    heuristic_vl = resolve_model_capabilities("custom-qwen-vl-72b", provider="ollama")
    assert heuristic_vl.supports_vision is True
    assert heuristic_vl.source == "heuristic"

    heuristic_gemini = resolve_model_capabilities("gemini-3.0-pro-preview", provider="gemini")
    assert heuristic_gemini.supports_vision is True
    assert heuristic_gemini.supports_native_video is True
    assert heuristic_gemini.source == "heuristic"


def test_visual_verify_model_capability_exposes_extended_fields(tmp_path: Path) -> None:
    cap = visual_verify.model_capability(
        "gemini-2.5-flash",
        models_store_path=tmp_path / "missing.json",
        provider="gemini",
    )
    assert cap["supports_images"] is True
    assert cap["supports_vision"] is True
    assert cap["supports_native_video"] is True
    assert cap["supports_tool_use"] is True
    assert cap["context_window"] == 1_048_576
    assert "video" in cap["input_modalities"]


@pytest.mark.asyncio
async def test_agent_loop_skips_query_image_for_text_only_brain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Text-only brains (e.g. DeepSeek) must not receive raw image blocks from inspect_media."""
    from open_edit.serve import agent as agent_mod
    from open_edit.serve import projects as projects_mod

    save_llm_config(tmp_path, LLMConfig(provider="deepseek", model="deepseek-chat"))
    fake_state = projects_mod.ProjectState(
        id="p1",
        name="p1",
        path=str(tmp_path),
        assets=[],
        ops=[],
        timeline=projects_mod.TimelineSummary(),
        pending_notes_count=0,
    )

    async def fake_get_state(_pid: str):
        return fake_state

    async def fake_stream(messages, tools, system, **_kwargs):
        if not any(m.get("role") == "assistant" for m in messages):
            yield {
                "type": "tool_use",
                "id": "q1",
                "name": "query_project",
                "input": {"query": "inspect_media", "params": {}},
            }
            yield {"type": "done", "stop_reason": "tool_use"}
        else:
            yield {"type": "text_delta", "text": "Used transcript metadata."}
            yield {"type": "done", "stop_reason": "end_turn"}

    query_image_called = {"n": 0}

    def spy_query_image(*_args, **_kwargs):
        query_image_called["n"] += 1
        return {"type": "image", "data": "QUJD", "mimeType": "image/jpeg"}

    monkeypatch.setattr(projects_mod, "get_project_state", fake_get_state)
    monkeypatch.setattr(agent_mod, "_resolve_project_path", lambda _pid: tmp_path)
    monkeypatch.setattr(agent_mod, "stream_chat", fake_stream)
    monkeypatch.setattr(
        agent_mod,
        "_execute_tool",
        lambda *_a, **_kw: {"ok": True, "image_path": "frame.jpg", "transcript": "hello"},
    )
    monkeypatch.setattr("open_edit.kernel.media_context.query_image", spy_query_image)

    history: list[dict] = []
    events = [ev async for ev in agent_mod.run_agent_turn("p1", "inspect clip", history)]
    assert any(ev["type"] == "done" for ev in events)
    assert query_image_called["n"] == 0
    assert '"type": "image"' not in json.dumps(history, default=str)


# ---------------------------------------------------------------------------
# 3. Keyless Ollama, OpenAI-compatible streaming, and cost tracking
# ---------------------------------------------------------------------------

def test_ollama_and_custom_do_not_require_api_key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("open_edit.serve.runtimes.keys_store.KEYS_FILE_PATH", tmp_path / "keys.json")
    for var in ("OLLAMA_API_KEY", "OPENAI_COMPATIBLE_API_KEY", "OPEN_EDIT_LLM_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    assert _api_key("ollama") == ""
    assert _api_key("openai_compatible") == ""

    # Fixed cloud providers still require a key.
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        _api_key("gemini")


def test_ollama_host_env_normalized_to_v1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:11434")
    assert _base_url("ollama") == "http://127.0.0.1:11434/v1"


def _install_fake_openai_module(monkeypatch: pytest.MonkeyPatch, *, reject_stream_options: bool = False):
    captured: dict = {"init_kwargs": [], "create_kwargs": []}

    class _FakeUsage:
        prompt_tokens = 1000
        completion_tokens = 500
        prompt_tokens_details = None

    class _FakeStream:
        def __init__(self):
            self._items = iter([
                types.SimpleNamespace(
                    choices=[types.SimpleNamespace(
                        delta=types.SimpleNamespace(content="Hello!", tool_calls=None),
                        finish_reason="stop",
                    )],
                    usage=None,
                ),
                types.SimpleNamespace(choices=[], usage=_FakeUsage()),
            ])

        def __aiter__(self):
            return self

        async def __anext__(self):
            try:
                return next(self._items)
            except StopIteration:
                raise StopAsyncIteration from None

    class _Completions:
        async def create(self, **kwargs):
            captured["create_kwargs"].append(dict(kwargs))
            if reject_stream_options and "stream_options" in kwargs:
                raise RuntimeError("unsupported parameter: stream_options")
            return _FakeStream()

    class _Client:
        def __init__(self, **kwargs):
            captured["init_kwargs"].append(dict(kwargs))
            self.chat = types.SimpleNamespace(completions=_Completions())

    mod = types.ModuleType("openai")
    mod.AsyncOpenAI = _Client
    monkeypatch.setitem(sys.modules, "openai", mod)
    return captured


def test_stream_chat_gemini_and_deepseek_compute_cost(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    captured = _install_fake_openai_module(monkeypatch)
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("OPEN_EDIT_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("OPEN_EDIT_LLM_MODEL", "gemini-2.5-flash")

    async def _run():
        return [e async for e in stream_chat(
            messages=[{"role": "user", "content": "hi"}], tools=[], system="sys",
        )]

    events = asyncio.run(_run())
    assert captured["init_kwargs"][-1]["api_key"] == "test-google-key"
    assert captured["init_kwargs"][-1]["base_url"] == PROVIDERS["gemini"].default_base_url
    usage = next(e for e in events if e["type"] == "usage")
    assert usage["source"] == "computed"
    # 1000 * 0.30 + 500 * 2.50 / 1_000_000 = 0.00155
    assert usage["cost_usd"] == pytest.approx(0.00155, abs=1e-9)

    # DeepSeek pricing check
    tokens, ds_cost = cost_mod.compute_openai_cost(
        {"prompt_tokens": 1000, "completion_tokens": 500},
        "deepseek-chat",
        provider="deepseek",
    )
    assert tokens == 1500
    assert ds_cost == pytest.approx((1000 * 0.27 + 500 * 1.1) / 1_000_000, abs=1e-9)


def test_stream_chat_ollama_keyless_custom_base_url_and_stream_options_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    captured = _install_fake_openai_module(monkeypatch, reject_stream_options=True)
    monkeypatch.setattr("open_edit.serve.runtimes.keys_store.KEYS_FILE_PATH", tmp_path / "keys.json")
    for var in ("OLLAMA_API_KEY", "OPEN_EDIT_LLM_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    save_llm_config(
        tmp_path,
        LLMConfig(
            provider="ollama",
            model="qwen2.5-vl:7b",
            base_url="http://127.0.0.1:11435/v1",
        ),
    )

    async def _run():
        return [e async for e in stream_chat(
            messages=[{"role": "user", "content": "hi"}],
            tools=[],
            system="sys",
            project_path=str(tmp_path),
        )]

    events = asyncio.run(_run())
    assert captured["init_kwargs"][-1]["api_key"] == "ollama"
    assert captured["init_kwargs"][-1]["base_url"] == "http://127.0.0.1:11435/v1"
    # Retried once without stream_options when rejected by local server.
    assert len(captured["create_kwargs"]) == 2
    assert "stream_options" in captured["create_kwargs"][0]
    assert "stream_options" not in captured["create_kwargs"][1]
    assert any(e["type"] == "text_delta" and e["text"] == "Hello!" for e in events)


def test_stream_chat_openrouter_passes_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _install_fake_openai_module(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test123456")
    monkeypatch.setenv("OPEN_EDIT_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPEN_EDIT_LLM_MODEL", "anthropic/claude-sonnet-4")

    async def _run():
        return [e async for e in stream_chat(
            messages=[{"role": "user", "content": "hi"}], tools=[], system="sys",
        )]

    asyncio.run(_run())
    init = captured["init_kwargs"][-1]
    assert init["base_url"] == "https://openrouter.ai/api/v1"
    assert init["default_headers"] == {"X-Title": "ClosedEdit"}


# ---------------------------------------------------------------------------
# 4. Hardened connection testing + POST /api/llm/test-connection
# ---------------------------------------------------------------------------

def test_connection_normalizes_trailing_slashes_and_ollama_tags_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_calls: list[tuple[str, float]] = []

    def fake_http(url: str, headers: dict[str, str], timeout_s: float) -> tuple[int, str]:
        seen_calls.append((url, timeout_s))
        if url.endswith("/v1/models"):
            return 404, "not found"
        if url.endswith("/api/tags"):
            return 200, json.dumps({"models": [{"name": "qwen2.5-vl:7b"}, {"name": "llama3.1:8b"}]})
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr(conn_mod, "_http_json_request", fake_http)
    res = conn_mod.test_provider_connection(
        "ollama",
        model="qwen2.5-vl:7b",
        base_url="http://localhost:11434/v1///",
        timeout_s=99.0,  # must be clamped to MAX_TEST_TIMEOUT_S (10s)
    )
    assert res["ok"] is True
    assert seen_calls == [
        ("http://localhost:11434/v1/models", 10.0),
        ("http://localhost:11434/api/tags", 10.0),
    ]
    assert res["discovered_models"] == ["qwen2.5-vl:7b", "llama3.1:8b"]
    assert res["capabilities"]["supports_vision"] is True


def test_connection_fixed_provider_ignores_custom_base_url_and_redacts_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "sk-super-secret-value-987654321"
    seen_urls: list[str] = []

    def fake_http(url: str, headers: dict[str, str], timeout_s: float) -> tuple[int, str]:
        seen_urls.append(url)
        assert timeout_s == conn_mod.DEFAULT_TEST_TIMEOUT_S
        raise OSError(f"upstream rejected Bearer {secret} for key={secret}")

    monkeypatch.setattr(conn_mod, "_http_json_request", fake_http)
    res = conn_mod.test_provider_connection(
        "gemini",
        model="gemini-2.5-pro",
        base_url="http://evil-override.local:1234/v1/",
        api_key=secret,
    )
    assert res["ok"] is False
    # Fixed-endpoint provider must probe canonical Gemini endpoint, never custom base_url.
    assert seen_urls == ["https://generativelanguage.googleapis.com/v1beta/openai/models"]
    # Secret must never appear in returned message.
    assert secret not in res["message"]
    assert "[REDACTED]" in res["message"]


def test_connection_anthropic_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict = {}

    def fake_http(url: str, headers: dict[str, str], timeout_s: float) -> tuple[int, str]:
        seen["url"] = url
        seen["headers"] = headers
        return 200, json.dumps({"data": [{"id": "claude-sonnet-4-5"}]})

    monkeypatch.setattr(conn_mod, "_http_json_request", fake_http)
    res = conn_mod.test_provider_connection(
        "anthropic",
        model="claude-sonnet-4-5",
        api_key="sk-ant-test-key-0001",
    )
    assert res["ok"] is True
    assert seen["url"] == "https://api.anthropic.com/v1/models"
    assert seen["headers"]["x-api-key"] == "sk-ant-test-key-0001"
    assert res["discovered_models"] == ["claude-sonnet-4-5"]


def test_api_test_connection_route_and_review_mode_gate(
    client_and_project: tuple[TestClient, Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, project_id = client_and_project

    def fake_http(url: str, headers: dict[str, str], timeout_s: float) -> tuple[int, str]:
        return 200, json.dumps({"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}]})

    monkeypatch.setattr(conn_mod, "_http_json_request", fake_http)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ds-test-12345678")

    resp = client.post(
        "/api/llm/test-connection",
        json={"provider": "deepseek", "model": "deepseek-chat", "project_id": project_id},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["provider"] == "deepseek"
    assert body["discovered_models"] == ["deepseek-chat", "deepseek-reasoner"]
    assert body["capabilities"]["supports_vision"] is False
    assert body["capabilities"]["supports_tool_use"] is True

    bad_prov = client.post("/api/llm/test-connection", json={"provider": "nope"})
    assert bad_prov.status_code == 400

    bad_url = client.post(
        "/api/llm/test-connection",
        json={"provider": "ollama", "base_url": "file:///etc/passwd"},
    )
    assert bad_url.status_code == 400

    # Blocked in review-only MCP mode.
    monkeypatch.setenv("OPEN_EDIT_REVIEW_ONLY", "1")
    blocked = client.post("/api/llm/test-connection", json={"provider": "deepseek"})
    assert blocked.status_code == 404


# ---------------------------------------------------------------------------
# 5. Settings UI wiring smoke check
# ---------------------------------------------------------------------------

def test_settings_ui_wires_byo_brain_hub_and_preserves_review_mode_hiding() -> None:
    html = Path("open_edit/serve/static/index.html").read_text(encoding="utf-8")
    css = Path("open_edit/serve/static/style.css").read_text(encoding="utf-8")
    js = Path("open_edit/serve/static/app.js").read_text(encoding="utf-8")

    for dom_id in (
        'id="settings-provider"',
        'id="settings-model-select"',
        'id="settings-model-custom"',
        'id="settings-base-url"',
        'id="settings-model-caps"',
        'id="btn-test-connection"',
        'id="btn-save-brain"',
        'id="settings-test-status"',
        'id="settings-keys-list"',
    ):
        assert dom_id in html, f"missing {dom_id} in index.html"

    assert "/api/llm/test-connection" in js
    assert "supports_custom_base_url" in js
    assert "supports_custom_model" in js
    assert "body.review-only-mode .topbar-provider" in css
    assert "body.review-only-mode #btn-settings" in css


pytestmark = pytest.mark.agent_ui
