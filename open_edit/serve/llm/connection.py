"""Hardened provider connectivity checks for the Studio Settings UI.

Uses only the Python standard library (``urllib.request``) so connection
testing works out of the box even before optional SDK packages are
installed, while reporting whether the required SDK package is available.
"""
from __future__ import annotations

import contextlib
import importlib.util
import json
import re
import time
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Any

from .keys import _api_key, _base_url

if TYPE_CHECKING:
    from ..providers import ProviderSpec

DEFAULT_TEST_TIMEOUT_S = 8.0
MIN_TEST_TIMEOUT_S = 1.0
MAX_TEST_TIMEOUT_S = 10.0
_MAX_DISCOVERED_MODELS = 100

_SECRET_PATTERNS = (
    re.compile(r"(Bearer\s+)[^\s\"',;]+", re.IGNORECASE),
    re.compile(r"([?&](?:api_key|key|token)=)[^&\s\"']+", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{10,}\b"),
)


def redact_secrets(text: str, *secrets: str) -> str:
    """Scrub raw API keys and bearer tokens from error strings before returning."""
    cleaned = str(text or "")
    for secret in secrets:
        s = (secret or "").strip()
        if s and len(s) >= 4:
            cleaned = cleaned.replace(s, "[REDACTED]")
    for pattern in _SECRET_PATTERNS:
        if pattern.groups:
            cleaned = pattern.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def _normalize_base_url(url: str) -> str:
    """Validate and strip trailing slashes so path joins never double-slash."""
    from ..llm_config import validate_base_url

    return validate_base_url(url).rstrip("/")


def _openai_models_url(base_url: str) -> str:
    """Build ``<base>/models`` from any normalized OpenAI-compatible base URL."""
    base = _normalize_base_url(base_url)
    return f"{base}/models"


def _ollama_tags_url(base_url: str) -> str:
    """Build ``<ollama_root>/api/tags``, stripping any trailing ``/v1`` segment."""
    base = _normalize_base_url(base_url)
    if base.lower().endswith("/v1"):
        base = base[:-3].rstrip("/")
    return f"{base}/api/tags"


def _http_json_request(
    url: str,
    headers: dict[str, str],
    timeout_s: float,
) -> tuple[int, str]:
    """Perform a bounded GET request and return ``(status_code, body_text)``.

    Isolated as a module-level seam so unit tests can mock network I/O
    deterministically without spinning up sockets.
    """
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            body = resp.read(512 * 1024).decode("utf-8", errors="replace")
            return status, body
    except urllib.error.HTTPError as exc:
        body = ""
        with contextlib.suppress(Exception):
            body = exc.read(64 * 1024).decode("utf-8", errors="replace")
        return int(exc.code), body


def _parse_model_ids(body_text: str) -> list[str]:
    """Extract model IDs from OpenAI ``/models`` or Ollama ``/api/tags`` JSON."""
    try:
        payload = json.loads(body_text)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(payload, dict):
        return []
    raw_items = payload.get("data")
    if not isinstance(raw_items, list):
        raw_items = payload.get("models")
    if not isinstance(raw_items, list):
        return []
    seen: set[str] = set()
    models: list[str] = []
    for item in raw_items:
        model_id = ""
        if isinstance(item, str):
            model_id = item.strip()
        elif isinstance(item, dict):
            val = item.get("id") or item.get("name") or item.get("model") or ""
            if isinstance(val, str):
                model_id = val.strip()
        if model_id and model_id not in seen:
            seen.add(model_id)
            models.append(model_id)
            if len(models) >= _MAX_DISCOVERED_MODELS:
                break
    return models


def _extract_error_detail(body_text: str) -> str:
    """Pull a concise message from an error JSON body if available."""
    try:
        payload = json.loads(body_text)
    except (json.JSONDecodeError, TypeError):
        return body_text.strip()[:200]
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("type") or ""
            if msg:
                return str(msg)[:200]
        elif isinstance(err, str) and err:
            return err[:200]
        msg = payload.get("message") or payload.get("detail") or ""
        if msg:
            return str(msg)[:200]
    return body_text.strip()[:200]


def _sdk_installed(spec: ProviderSpec) -> bool:
    if spec.transport != "sdk":
        return True
    pkg = "anthropic" if spec.api_format == "anthropic" else "openai"
    return importlib.util.find_spec(pkg) is not None


def _sdk_install_hint(spec: ProviderSpec) -> str:
    if spec.transport != "sdk":
        return ""
    pkg = "anthropic" if spec.api_format == "anthropic" else "openai"
    return f" Install Python SDK with `pip install {pkg}` to enable built-in chat."


def test_provider_connection(
    provider: str,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout_s: float = DEFAULT_TEST_TIMEOUT_S,
) -> dict[str, Any]:
    """Run a lightweight connectivity + auth probe for a registered provider.

    Enforces:
    - Bounded timeout clamped to ``[1.0, 10.0]`` seconds (default 8.0s).
    - No ``base_url`` bleed: fixed-endpoint providers always probe their
      canonical endpoint regardless of any custom ``base_url`` passed in.
    - Clean trailing-slash normalization before appending ``/models`` or
      ``/api/tags``.
    - Secret redaction so raw API keys never appear in messages or errors.
    """
    from ..providers import (
        get_provider_models,
        resolve_model_capabilities,
        resolve_provider,
    )

    started = time.monotonic()
    bounded_timeout = max(MIN_TEST_TIMEOUT_S, min(float(timeout_s), MAX_TEST_TIMEOUT_S))
    spec = resolve_provider(provider.strip().lower())
    active_model = (model or "").strip() or spec.default_model
    caps = resolve_model_capabilities(active_model, provider=spec.name).to_dict()
    sdk_ok = _sdk_installed(spec)

    # Fixed-endpoint providers ignore any stray custom base_url.
    effective_base_url = _base_url(
        spec.name,
        override=base_url if spec.supports_custom_base_url else None,
    )
    if effective_base_url:
        effective_base_url = _normalize_base_url(effective_base_url)

    def _result(
        ok: bool,
        message: str,
        discovered: list[str] | None = None,
        secret: str = "",
    ) -> dict[str, Any]:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        safe_msg = redact_secrets(message, secret)
        if ok and not sdk_ok:
            safe_msg = safe_msg.rstrip(".") + "." + _sdk_install_hint(spec)
        return {
            "ok": ok,
            "provider": spec.name,
            "model": active_model,
            "base_url": effective_base_url,
            "latency_ms": elapsed_ms,
            "message": safe_msg,
            "sdk_installed": sdk_ok,
            "discovered_models": discovered or [],
            "capabilities": caps,
        }

    # --- CLI providers -----------------------------------------------------
    if spec.transport == "cli":
        from ..runtimes.registry import find_binary_in_expanded_path

        found = None
        for bname in spec.binary_names:
            found = find_binary_in_expanded_path(bname)
            if found:
                break
        if not found:
            return _result(False, spec.missing_error)
        discovered = get_provider_models(spec.name)
        return _result(
            True,
            f"{spec.label} CLI found at {found}.",
            discovered=discovered,
        )

    # --- Resolve API key (explicit override -> env -> stored key) ----------
    resolved_key = (api_key or "").strip()
    if not resolved_key:
        try:
            resolved_key = _api_key(spec.name)
        except RuntimeError as exc:
            return _result(False, str(exc))

    if spec.requires_api_key and not resolved_key:
        primary_var = spec.env_keys[0] if spec.env_keys else f"{spec.name.upper()}_API_KEY"
        return _result(
            False,
            f"{spec.name} provider: no API key found. Set {primary_var} or paste a key in Settings.",
        )

    # --- Anthropic probe ---------------------------------------------------
    if spec.api_format == "anthropic":
        url = f"{_normalize_base_url(spec.default_base_url or 'https://api.anthropic.com')}/v1/models"
        headers = {
            "x-api-key": resolved_key,
            "anthropic-version": "2023-06-01",
            "Accept": "application/json",
            "User-Agent": "ClosedEdit/0.1",
        }
        try:
            status, body = _http_json_request(url, headers, bounded_timeout)
        except Exception as exc:
            return _result(False, f"Connection to {spec.label} failed: {exc}", secret=resolved_key)
        if 200 <= status < 300:
            models = _parse_model_ids(body)
            suffix = f" ({len(models)} models available)" if models else ""
            return _result(True, f"Connected to {spec.label}{suffix}.", discovered=models, secret=resolved_key)
        if status in (401, 403):
            return _result(False, f"Authentication failed (HTTP {status}): check your API key.", secret=resolved_key)
        detail = _extract_error_detail(body)
        return _result(
            False,
            f"{spec.label} returned HTTP {status}" + (f": {detail}" if detail else "."),
            secret=resolved_key,
        )

    # --- OpenAI-compatible probe (OpenAI, Gemini, OpenRouter, DeepSeek, Ollama, Custom)
    if not effective_base_url:
        return _result(False, f"{spec.label} requires a valid Base URL.")

    headers = {
        "Accept": "application/json",
        "User-Agent": "ClosedEdit/0.1",
    }
    if resolved_key:
        headers["Authorization"] = f"Bearer {resolved_key}"
    for hk, hv in spec.default_headers:
        headers[hk] = hv

    models_url = _openai_models_url(effective_base_url)
    primary_error: str | None = None
    try:
        status, body = _http_json_request(models_url, headers, bounded_timeout)
        if 200 <= status < 300:
            models = _parse_model_ids(body)
            suffix = f" ({len(models)} models available)" if models else ""
            return _result(
                True,
                f"Connected to {spec.label}{suffix}.",
                discovered=models,
                secret=resolved_key,
            )
        if status in (401, 403):
            return _result(
                False,
                f"Authentication failed (HTTP {status}): check your API key.",
                secret=resolved_key,
            )
        detail = _extract_error_detail(body)
        primary_error = f"{spec.label} returned HTTP {status}" + (f": {detail}" if detail else ".")
    except Exception as exc:
        primary_error = f"Connection to {spec.label} failed: {exc}"

    # Ollama fallback: probe native /api/tags when /v1/models fails or is unsupported.
    if spec.name == "ollama":
        tags_url = _ollama_tags_url(effective_base_url)
        try:
            status, body = _http_json_request(tags_url, headers, bounded_timeout)
            if 200 <= status < 300:
                models = _parse_model_ids(body)
                suffix = f" ({len(models)} local models found)" if models else " (no models pulled yet)"
                return _result(
                    True,
                    f"Connected to {spec.label}{suffix}.",
                    discovered=models,
                    secret=resolved_key,
                )
        except Exception:
            pass
        return _result(
            False,
            f"Could not reach {spec.label} at {effective_base_url}. Is Ollama running? Start it with `ollama serve`.",
            secret=resolved_key,
        )

    return _result(False, primary_error or f"Connection to {spec.label} failed.", secret=resolved_key)
