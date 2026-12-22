"""Deterministic, parameterized HTML/CSS/GSAP motion & Canva component library.

Produces HyperFrames-compatible compositions grounded in ``BrandTokens`` and
aligned with ClosedEdit's Director Playbooks (``motion-explainer`` and
``brand-graphic-pack``):

- ``kinetic_title``: Bold animated headline + kicker/subtitle.
- ``lower_third``: Speaker name + role accent bar, auto-mirrored for RTL/LTR.
- ``stat_callout``: Animated KPI / metric card with trend badge.
- ``thumbnail_card``: Canva-style high-contrast cover/social card (16:9, 9:16, 1:1, 4:5).

Authoring guarantees:
- Leaves ``html`` and ``body`` backgrounds unset when transparent overlay mode
  is enabled, with explicit ProRes 4444 ``.mov`` / RGBA PNG sequence guidance
  (never VP9 WebM for video-editor compositing).
- Registers a paused, seek-safe timeline on ``window.__timelines[compId]``
  built synchronously (no ``async``/``await``/``setTimeout``/``setInterval``/
  ``Math.random()``/``repeat: -1``), animating ``autoAlpha`` instead of
  ``visibility``/``display``.
- Never assumes CDN access: uses ``window.gsap`` if available (or an optional
  caller-supplied local ``gsap_src``) and falls back cleanly to a tiny
  synchronous GSAP-compatible seekable timeline shim offline.
- HTML-escapes all user text and safely serializes JSON embedded in ``<script>``.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from open_edit.agent.skills.motion_graphics.tokens import (
    ASPECT_RATIO_DIMENSIONS,
    BrandTokens,
    SafeMargins,
    canvas_dimensions,
    resolve_brand_tokens,
    safe_margins,
)
from open_edit.kernel.captions import (
    LRI,
    PDI,
    contains_rtl,
    detect_text_direction,
    format_bidi_line,
)

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


class TemplateSpec(BaseModel):
    """Metadata describing one reusable motion/Canva template."""

    model_config = ConfigDict(frozen=True)

    template_id: str
    name: str
    description: str
    category: Literal["motion", "canva"]
    supported_aspect_ratios: tuple[str, ...] = ("16:9", "9:16", "1:1", "4:5")
    default_duration_sec: float = 4.0
    transparent_default: bool = True
    recommended_output_format: Literal["mov", "png_sequence"] = "mov"
    recommended_alpha_formats: tuple[str, ...] = ("mov", "png_sequence")
    parameters: dict[str, str] = Field(default_factory=dict)


_TEMPLATE_SPECS: dict[str, TemplateSpec] = {
    "kinetic_title": TemplateSpec(
        template_id="kinetic_title",
        name="Kinetic Title",
        description=(
            "Bold animated headline with optional kicker/subtitle, smooth ease-out "
            "entrance, safe-area margins, RTL/Arabic typography, and transparent "
            "overlay or branded backdrop mode."
        ),
        category="motion",
        default_duration_sec=4.0,
        transparent_default=True,
        recommended_output_format="mov",
        parameters={
            "title": "Primary focal headline (required, defaults to sample text).",
            "subtitle": "Optional supporting line or kicker beneath/above headline.",
            "kicker": "Optional short eyebrow pill above the headline.",
            "align": "Text alignment: 'auto', 'center', or 'start' (default 'center').",
            "transparent": "Transparent overlay mode (default True).",
            "rtl": "Explicit RTL toggle; auto-detected from Arabic/RTL text when omitted.",
            "aspect_ratio": "Target frame ratio: '16:9', '9:16', '1:1', or '4:5'.",
            "duration_sec": "Composition duration in seconds (default 4.0).",
            "fps": "Frame rate (default 30).",
        },
    ),
    "lower_third": TemplateSpec(
        template_id="lower_third",
        name="Lower Third",
        description=(
            "Speaker name and role bar with vertical accent indicator, "
            "automatically mirrored (anchor side, accent bar, entrance vector, "
            "and text alignment) for RTL/Arabic vs LTR."
        ),
        category="motion",
        default_duration_sec=4.5,
        transparent_default=True,
        recommended_output_format="mov",
        parameters={
            "name": "Speaker or subject name.",
            "role": "Speaker title, handle, or context line.",
            "accent_label": "Optional micro-label above speaker name.",
            "transparent": "Transparent overlay mode (default True).",
            "rtl": "Explicit RTL toggle; auto-detected from Arabic/RTL text when omitted.",
            "aspect_ratio": "Target frame ratio: '16:9', '9:16', '1:1', or '4:5'.",
            "duration_sec": "Composition duration in seconds (default 4.5).",
            "fps": "Frame rate (default 30).",
        },
    ),
    "stat_callout": TemplateSpec(
        template_id="stat_callout",
        name="Stat Callout",
        description=(
            "Animated KPI / metric card featuring an oversized focal numeral, "
            "concise label, optional trend badge, and RTL-safe numeric isolation."
        ),
        category="motion",
        default_duration_sec=4.0,
        transparent_default=True,
        recommended_output_format="mov",
        parameters={
            "value": "Focal metric string (e.g. '+142%', '3.4x', '2.5M').",
            "label": "Concise explanation of the metric.",
            "trend": "Optional trend badge text (e.g. '+24% YoY').",
            "trend_direction": "'up', 'down', or 'neutral' (default 'up').",
            "kicker": "Optional category label above the card.",
            "transparent": "Transparent overlay mode (default True).",
            "rtl": "Explicit RTL toggle; auto-detected from Arabic/RTL text when omitted.",
            "aspect_ratio": "Target frame ratio: '16:9', '9:16', '1:1', or '4:5'.",
            "duration_sec": "Composition duration in seconds (default 4.0).",
            "fps": "Frame rate (default 30).",
        },
    ),
    "thumbnail_card": TemplateSpec(
        template_id="thumbnail_card",
        name="Thumbnail & Social Card",
        description=(
            "Canva-style high-contrast cover or social promo graphic supporting "
            "16:9, 9:16, 1:1, and 4:5 aspect ratios with brand accents and safe margins."
        ),
        category="canva",
        default_duration_sec=3.0,
        transparent_default=False,
        recommended_output_format="mov",
        parameters={
            "title": "Punchy 3-6 word cover headline.",
            "subtitle": "Optional supporting tagline.",
            "eyebrow": "Optional top brand/series badge.",
            "metric": "Optional highlight pill (e.g. 'EP 04', '2026').",
            "transparent": "Transparent overlay mode (default False for full cover cards).",
            "rtl": "Explicit RTL toggle; auto-detected from Arabic/RTL text when omitted.",
            "aspect_ratio": "Target frame ratio: '16:9', '9:16', '1:1', or '4:5'.",
            "duration_sec": "Composition duration in seconds (default 3.0).",
            "fps": "Frame rate (default 30).",
        },
    ),
}


def list_templates() -> list[TemplateSpec]:
    """Return metadata for all available deterministic motion & Canva templates."""
    return [_TEMPLATE_SPECS[key] for key in sorted(_TEMPLATE_SPECS)]


def get_template_spec(template_id: str) -> TemplateSpec:
    """Look up one template spec by ID, raising ``ValueError`` if unknown."""
    key = (template_id or "").strip()
    if key not in _TEMPLATE_SPECS:
        available = ", ".join(sorted(_TEMPLATE_SPECS))
        raise ValueError(f"Unknown motion template {template_id!r}. Available: {available}")
    return _TEMPLATE_SPECS[key]


def _safe_script_json(payload: Any) -> str:
    """Serialize *payload* as JSON safe for embedding inside an HTML ``<script>`` tag."""
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return (
        raw.replace("<", r"\u003c")
        .replace(">", r"\u003e")
        .replace("&", r"\u0026")
        .replace("\u2028", r"\u2028")
        .replace("\u2029", r"\u2029")
    )


def _safe_id(raw: str, fallback: str) -> str:
    cleaned = _SAFE_ID_RE.sub("_", (raw or "").strip()).strip("_")
    return cleaned[:64] if cleaned else fallback


def _safe_gsap_script_tag(gsap_src: Any) -> str:
    if not isinstance(gsap_src, str) or not gsap_src.strip():
        return ""
    src = gsap_src.strip()
    lowered = src.lower().lstrip()
    if lowered.startswith(("javascript:", "data:", "vbscript:")):
        raise ValueError("Unsafe gsap_src URI scheme rejected")
    return f'  <script src="{html.escape(src, quote=True)}"></script>\n'


def _escape_text(value: Any, *, is_rtl: bool) -> str:
    text = str(value if value is not None else "").strip()
    if not text:
        return ""
    if is_rtl:
        text = format_bidi_line(text, direction="rtl")
    return html.escape(text, quote=True)


def _resolve_rtl(tokens: BrandTokens, *text_samples: str) -> bool:
    if tokens.rtl is not None:
        return bool(tokens.rtl)
    joined = " ".join(s for s in text_samples if s)
    if not joined:
        return False
    return contains_rtl(joined) and detect_text_direction(joined) == "rtl"


def _build_timeline_script(
    comp_id: str,
    duration_sec: float,
    steps: list[dict[str, Any]],
) -> str:
    """Emit a deterministic, synchronous GSAP + offline-fallback timeline script.

    Contract:
    - Uses ``window.gsap.timeline({ paused: true })`` when GSAP is present.
    - Otherwise constructs a zero-dependency synchronous timeline with matching
      ``.seek(t)`` / ``.time(t)`` / ``.progress(p)`` / ``.duration()`` /
      ``.totalDuration()`` / ``.pause()`` semantics using ``autoAlpha``.
    - Registers on ``window.__timelines[compId]`` and seeks immediately to 0.
    - Contains zero ``async``, ``await``, ``setTimeout``, ``setInterval``,
      ``Math.random()``, or ``repeat: -1``.
    """
    config = {
        "compositionId": comp_id,
        "duration": round(float(duration_sec), 4),
        "steps": steps,
    }
    encoded = _safe_script_json(config)
    return (
        "<script>\n"
        "(function () {\n"
        f"  var cfg = {encoded};\n"
        "  var root = document.getElementById(cfg.compositionId + '_clip') || document.getElementById('root');\n"
        "  function resolveTargets(selector) {\n"
        "    if (!root || !selector) { return []; }\n"
        "    return Array.prototype.slice.call(root.querySelectorAll(selector));\n"
        "  }\n"
        "  function easeOutCubic(p) { return 1 - Math.pow(1 - p, 3); }\n"
        "  function easeInOutQuad(p) { return p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2; }\n"
        "  function applyEase(name, p) {\n"
        "    var c = p < 0 ? 0 : (p > 1 ? 1 : p);\n"
        "    if (name === 'power2.inOut') { return easeInOutQuad(c); }\n"
        "    return easeOutCubic(c);\n"
        "  }\n"
        "  function applyState(el, state) {\n"
        "    if (typeof state.autoAlpha === 'number') {\n"
        "      var a = state.autoAlpha < 0 ? 0 : (state.autoAlpha > 1 ? 1 : state.autoAlpha);\n"
        "      el.style.opacity = String(a);\n"
        "      el.style.pointerEvents = a <= 0.001 ? 'none' : '';\n"
        "    }\n"
        "    var tx = typeof state.x === 'number' ? state.x : 0;\n"
        "    var ty = typeof state.y === 'number' ? state.y : 0;\n"
        "    var sc = typeof state.scale === 'number' ? state.scale : 1;\n"
        "    var sx = typeof state.scaleX === 'number' ? state.scaleX : sc;\n"
        "    var sy = typeof state.scaleY === 'number' ? state.scaleY : sc;\n"
        "    el.style.transform = 'translate3d(' + tx.toFixed(2) + 'px, ' + ty.toFixed(2) + 'px, 0) scale(' + sx.toFixed(4) + ', ' + sy.toFixed(4) + ')';\n"
        "  }\n"
        "  function buildGsapTimeline() {\n"
        "    var tl = window.gsap.timeline({ paused: true });\n"
        "    for (var i = 0; i < cfg.steps.length; i += 1) {\n"
        "      var step = cfg.steps[i];\n"
        "      var els = resolveTargets(step.selector);\n"
        "      if (!els.length) { continue; }\n"
        "      var toVars = {};\n"
        "      for (var k in step.to) {\n"
        "        if (Object.prototype.hasOwnProperty.call(step.to, k)) { toVars[k] = step.to[k]; }\n"
        "      }\n"
        "      toVars.duration = step.duration;\n"
        "      toVars.ease = step.ease || 'power3.out';\n"
        "      if (step.from) {\n"
        "        tl.fromTo(els, step.from, toVars, step.at);\n"
        "      } else {\n"
        "        tl.to(els, toVars, step.at);\n"
        "      }\n"
        "    }\n"
        "    if (tl.duration() < cfg.duration) {\n"
        "      tl.to({}, { duration: Math.max(0.01, cfg.duration - tl.duration()) }, tl.duration());\n"
        "    }\n"
        "    tl.pause(0);\n"
        "    return tl;\n"
        "  }\n"
        "  function buildFallbackTimeline() {\n"
        "    var currentTime = 0;\n"
        "    function renderAt(t) {\n"
        "      currentTime = t < 0 ? 0 : (t > cfg.duration ? cfg.duration : t);\n"
        "      var elementStates = [];\n"
        "      var elementRefs = [];\n"
        "      function getState(el) {\n"
        "        var idx = elementRefs.indexOf(el);\n"
        "        if (idx === -1) {\n"
        "          idx = elementRefs.length;\n"
        "          elementRefs.push(el);\n"
        "          elementStates.push({ autoAlpha: 1, x: 0, y: 0, scale: 1 });\n"
        "        }\n"
        "        return elementStates[idx];\n"
        "      }\n"
        "      for (var i = 0; i < cfg.steps.length; i += 1) {\n"
        "        var step = cfg.steps[i];\n"
        "        var els = resolveTargets(step.selector);\n"
        "        var dur = step.duration > 0 ? step.duration : 0.001;\n"
        "        var rawP = (currentTime - step.at) / dur;\n"
        "        var p = applyEase(step.ease, rawP);\n"
        "        for (var j = 0; j < els.length; j += 1) {\n"
        "          var st = getState(els[j]);\n"
        "          var keys = Object.keys(step.to);\n"
        "          for (var m = 0; m < keys.length; m += 1) {\n"
        "            var key = keys[m];\n"
        "            var startVal = (step.from && typeof step.from[key] === 'number') ? step.from[key] : (typeof st[key] === 'number' ? st[key] : 0);\n"
        "            var endVal = step.to[key];\n"
        "            if (currentTime <= step.at) {\n"
        "              if (step.from && typeof step.from[key] === 'number') { st[key] = startVal; }\n"
        "            } else if (currentTime >= step.at + dur) {\n"
        "              st[key] = endVal;\n"
        "            } else {\n"
        "              st[key] = startVal + (endVal - startVal) * p;\n"
        "            }\n"
        "          }\n"
        "        }\n"
        "      }\n"
        "      for (var r = 0; r < elementRefs.length; r += 1) {\n"
        "        applyState(elementRefs[r], elementStates[r]);\n"
        "      }\n"
        "    }\n"
        "    var api = {\n"
        "      paused: function () { return true; },\n"
        "      duration: function () { return cfg.duration; },\n"
        "      totalDuration: function () { return cfg.duration; },\n"
        "      seek: function (t) { renderAt(Number(t) || 0); return api; },\n"
        "      time: function (t) { if (arguments.length) { renderAt(Number(t) || 0); return api; } return currentTime; },\n"
        "      progress: function (p) { if (arguments.length) { renderAt((Number(p) || 0) * cfg.duration); return api; } return cfg.duration > 0 ? currentTime / cfg.duration : 0; },\n"
        "      pause: function (t) { if (arguments.length) { renderAt(Number(t) || 0); } return api; }\n"
        "    };\n"
        "    renderAt(0);\n"
        "    return api;\n"
        "  }\n"
        "  var timeline = (typeof window.gsap !== 'undefined' && typeof window.gsap.timeline === 'function')\n"
        "    ? buildGsapTimeline()\n"
        "    : buildFallbackTimeline();\n"
        "  window.__timelines = window.__timelines || {};\n"
        "  window.__timelines[cfg.compositionId] = timeline;\n"
        "  timeline.seek(0);\n"
        "})();\n"
        "</script>"
    )


def _wrap_document(
    *,
    comp_id: str,
    width: int,
    height: int,
    duration_sec: float,
    fps: int,
    is_rtl: bool,
    transparent: bool,
    style_css: str,
    clip_inner_html: str,
    script_html: str,
    standalone: bool,
    gsap_src: Any = None,
) -> str:
    """Wrap rendered markup in either a standalone HyperFrames HTML doc or an overlay fragment."""
    direction = "rtl" if is_rtl else "ltr"
    lang = "ar" if is_rtl else "en"
    transparent_str = "true" if transparent else "false"
    clip_html = (
        f'<div class="clip ce-template-clip" id="{comp_id}_clip" '
        f'data-start="0" data-duration="{duration_sec:.3f}" data-track-index="0" '
        f'data-transparent="{transparent_str}" data-rtl="{str(is_rtl).lower()}" '
        f'data-recommended-format="mov" '
        f'data-alpha-guidance="prores-4444-mov-or-rgba-png-sequence" '
        f'dir="{direction}">\n'
        f"{clip_inner_html}\n"
        f"</div>"
    )
    if not standalone:
        return f"<style>\n{style_css}\n</style>\n{clip_html}\n{script_html}\n"

    # CRITICAL HyperFrames transparency rule: when transparent=True, leave
    # html and body background properties unset so Chromium captures an RGBA
    # alpha channel (render to ProRes 4444 .mov or RGBA PNG sequence, not VP9 WebM).
    base_css = (
        f"html, body {{ margin: 0; padding: 0; width: {width}px; height: {height}px; overflow: hidden; }}\n"
        f"[data-composition-id] {{ position: relative; width: {width}px; height: {height}px; overflow: hidden; }}\n"
        f".clip {{ position: absolute; inset: 0; width: 100%; height: 100%; }}\n"
        "* { box-sizing: border-box; }\n"
    )
    gsap_tag = _safe_gsap_script_tag(gsap_src)
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="{lang}" dir="{direction}">\n'
        "<head>\n"
        '  <meta charset="UTF-8">\n'
        f'  <meta name="viewport" content="width={width}, height={height}">\n'
        f"  <title>{html.escape(comp_id, quote=False)}</title>\n"
        f"{gsap_tag}"
        "  <style>\n"
        f"{base_css}"
        f"{style_css}\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        f'  <div id="root"\n'
        f'       data-composition-id="{comp_id}"\n'
        f'       data-start="0"\n'
        f'       data-duration="{duration_sec:.3f}"\n'
        f'       data-width="{width}"\n'
        f'       data-height="{height}"\n'
        f'       data-fps="{fps}"\n'
        f'       data-transparent="{transparent_str}"\n'
        f'       data-recommended-format="mov">\n'
        f"    {clip_html}\n"
        "  </div>\n"
        f"  {script_html}\n"
        "</body>\n"
        "</html>\n"
    )


def _exit_start(duration_sec: float, exit_dur: float = 0.4) -> float:
    return round(max(0.6, duration_sec - exit_dur), 3)


def _render_kinetic_title(
    params: dict[str, Any],
    tokens: BrandTokens,
    width: int,
    height: int,
    margins: SafeMargins,
    comp_id: str,
    standalone: bool,
) -> str:
    raw_title = str(
        params.get("title") or params.get("headline") or params.get("text") or "ClosedEdit Studio"
    )
    raw_subtitle = str(params.get("subtitle") or "")
    raw_kicker = str(params.get("kicker") or params.get("badge") or "")
    is_rtl = _resolve_rtl(tokens, raw_title, raw_subtitle, raw_kicker)
    direction = "rtl" if is_rtl else "ltr"
    font_stack = tokens.css_font_stack(is_rtl=is_rtl)

    align_param = str(params.get("align") or "center").strip().lower()
    if align_param == "start":
        text_align = "right" if is_rtl else "left"
        items_align = "flex-end" if is_rtl else "flex-start"
    else:
        text_align = "center"
        items_align = "center"

    is_vertical = height > width
    title_px = 76 if is_vertical else 92 if width >= 1600 else 68
    sub_px = 32 if is_vertical else 36 if width >= 1600 else 30

    title_html = _escape_text(raw_title, is_rtl=is_rtl)
    sub_html = _escape_text(raw_subtitle, is_rtl=is_rtl)
    kicker_html = _escape_text(raw_kicker, is_rtl=is_rtl)

    backdrop_css = (
        ""
        if tokens.transparent
        else (
            f"background: radial-gradient(circle at 20% 20%, {tokens.surface} 0%, "
            f"{tokens.primary} 78%);\n"
        )
    )
    style_css = (
        f"#{comp_id}_clip .kt-stage {{\n"
        f"  position: absolute; inset: 0;\n"
        f"  display: flex; flex-direction: column; justify-content: center; align-items: {items_align};\n"
        f"  padding: {margins.top}px {margins.right}px {margins.bottom}px {margins.left}px;\n"
        f"  font-family: {font_stack};\n"
        f"  color: {tokens.text};\n"
        f"  text-align: {text_align};\n"
        f"  unicode-bidi: plaintext;\n"
        f"  {backdrop_css}"
        "}\n"
        f"#{comp_id}_clip .kt-card {{\n"
        f"  max-width: {max(320, width - margins.left - margins.right)}px;\n"
        f"  display: flex; flex-direction: column; align-items: {items_align}; gap: 22px;\n"
        f"  padding: {28 if tokens.transparent else 0}px {36 if tokens.transparent else 0}px;\n"
        f"  border-radius: {tokens.radius_px}px;\n"
        + (
            f"  background: {tokens.primary}D9; border: 1px solid {tokens.accent}55;\n"
            if tokens.transparent
            else ""
        )
        + "}\n"
        f"#{comp_id}_clip .kt-kicker {{\n"
        f"  display: inline-block; padding: 8px 20px; border-radius: 999px;\n"
        f"  background: {tokens.accent}; color: #FFFFFF;\n"
        f"  font-size: 20px; font-weight: 700; letter-spacing: {'0px' if is_rtl else '0.08em'};\n"
        f"  text-transform: {'none' if is_rtl else 'uppercase'};\n"
        "}\n"
        f"#{comp_id}_clip .kt-title {{\n"
        f"  margin: 0; font-size: {title_px}px; font-weight: 800; line-height: 1.14;\n"
        f"  color: {tokens.text}; unicode-bidi: plaintext;\n"
        "}\n"
        f"#{comp_id}_clip .kt-accent-rule {{\n"
        f"  width: 120px; height: 6px; border-radius: 999px; background: {tokens.accent};\n"
        f"  transform-origin: {'right center' if is_rtl else 'left center'};\n"
        "}\n"
        f"#{comp_id}_clip .kt-subtitle {{\n"
        f"  margin: 0; font-size: {sub_px}px; font-weight: 500; line-height: 1.38;\n"
        f"  color: {tokens.muted_text}; max-width: 92%; unicode-bidi: plaintext;\n"
        "}\n"
    )

    kicker_block = (
        f'      <div class="kt-kicker" dir="{direction}">{kicker_html}</div>\n'
        if kicker_html
        else ""
    )
    sub_block = (
        f'      <p class="kt-subtitle" dir="{direction}">{sub_html}</p>\n'
        if sub_html
        else ""
    )
    inner_html = (
        f'  <div class="kt-stage" dir="{direction}">\n'
        '    <div class="kt-card">\n'
        f"{kicker_block}"
        f'      <h1 class="kt-title" dir="{direction}">{title_html}</h1>\n'
        '      <div class="kt-accent-rule"></div>\n'
        f"{sub_block}"
        "    </div>\n"
        "  </div>"
    )

    exit_at = _exit_start(tokens.duration_sec, 0.38)
    steps: list[dict[str, Any]] = [
        {
            "selector": ".kt-card",
            "at": 0.0,
            "duration": 0.42,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "y": 24, "scale": 0.97},
            "to": {"autoAlpha": 1, "y": 0, "scale": 1},
        },
        {
            "selector": ".kt-kicker",
            "at": 0.06,
            "duration": 0.36,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "y": 16},
            "to": {"autoAlpha": 1, "y": 0},
        },
        {
            "selector": ".kt-title",
            "at": 0.12,
            "duration": 0.48,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "y": 30},
            "to": {"autoAlpha": 1, "y": 0},
        },
        {
            "selector": ".kt-accent-rule",
            "at": 0.28,
            "duration": 0.36,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "scaleX": 0.1},
            "to": {"autoAlpha": 1, "scaleX": 1},
        },
        {
            "selector": ".kt-subtitle",
            "at": 0.32,
            "duration": 0.42,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "y": 18},
            "to": {"autoAlpha": 1, "y": 0},
        },
        {
            "selector": ".kt-card",
            "at": exit_at,
            "duration": 0.36,
            "ease": "power2.inOut",
            "to": {"autoAlpha": 0, "y": -16},
        },
    ]
    script_html = _build_timeline_script(comp_id, tokens.duration_sec, steps)
    return _wrap_document(
        comp_id=comp_id,
        width=width,
        height=height,
        duration_sec=tokens.duration_sec,
        fps=tokens.fps,
        is_rtl=is_rtl,
        transparent=tokens.transparent,
        style_css=style_css,
        clip_inner_html=inner_html,
        script_html=script_html,
        standalone=standalone,
        gsap_src=params.get("gsap_src"),
    )


def _render_lower_third(
    params: dict[str, Any],
    tokens: BrandTokens,
    width: int,
    height: int,
    margins: SafeMargins,
    comp_id: str,
    standalone: bool,
) -> str:
    raw_name = str(params.get("name") or params.get("title") or "Speaker Name")
    raw_role = str(params.get("role") or params.get("subtitle") or "Creative Director")
    raw_label = str(params.get("accent_label") or params.get("kicker") or "")
    is_rtl = _resolve_rtl(tokens, raw_name, raw_role, raw_label)
    direction = "rtl" if is_rtl else "ltr"
    font_stack = tokens.css_font_stack(is_rtl=is_rtl)

    name_html = _escape_text(raw_name, is_rtl=is_rtl)
    role_html = _escape_text(raw_role, is_rtl=is_rtl)
    label_html = _escape_text(raw_label, is_rtl=is_rtl)

    # Mirror anchor, flex direction, text alignment, and slide-in vector for RTL.
    anchor_css = (
        f"right: {margins.right}px;" if is_rtl else f"left: {margins.left}px;"
    )
    anchor_name = "bottom-right" if is_rtl else "bottom-left"
    flex_dir = "row-reverse" if is_rtl else "row"
    text_align = "right" if is_rtl else "left"
    slide_in_x = 56 if is_rtl else -56
    max_bar_w = max(300, int((width - margins.left - margins.right) * (0.92 if height > width else 0.65)))
    name_px = 38 if height > width else 42
    role_px = 24 if height > width else 26

    backdrop_css = "" if tokens.transparent else f"background: {tokens.primary};\n"
    style_css = (
        f"#{comp_id}_clip .lt-stage {{\n"
        f"  position: absolute; inset: 0;\n"
        f"  font-family: {font_stack};\n"
        f"  unicode-bidi: plaintext;\n"
        f"  {backdrop_css}"
        "}\n"
        f"#{comp_id}_clip .lt-container {{\n"
        f"  position: absolute; {anchor_css} bottom: {margins.bottom}px;\n"
        f"  max-width: {max_bar_w}px;\n"
        f"  display: flex; flex-direction: {flex_dir}; align-items: stretch; gap: 0;\n"
        f"  border-radius: {tokens.radius_px}px; overflow: hidden;\n"
        f"  background: {tokens.surface}EB; color: {tokens.text};\n"
        "  box-shadow: 0 18px 42px rgba(0, 0, 0, 0.35);\n"
        "}\n"
        f"#{comp_id}_clip .lt-accent-bar {{\n"
        f"  width: 10px; flex: 0 0 10px; background: {tokens.accent};\n"
        "  transform-origin: center bottom;\n"
        "}\n"
        f"#{comp_id}_clip .lt-body {{\n"
        f"  padding: 20px 30px; text-align: {text_align};\n"
        "  display: flex; flex-direction: column; gap: 6px;\n"
        "  unicode-bidi: plaintext;\n"
        "}\n"
        f"#{comp_id}_clip .lt-label {{\n"
        f"  font-size: 16px; font-weight: 700; color: {tokens.accent};\n"
        f"  letter-spacing: {'0px' if is_rtl else '0.09em'};\n"
        f"  text-transform: {'none' if is_rtl else 'uppercase'};\n"
        "}\n"
        f"#{comp_id}_clip .lt-name {{\n"
        f"  margin: 0; font-size: {name_px}px; font-weight: 800; line-height: 1.18;\n"
        f"  color: {tokens.text}; unicode-bidi: plaintext;\n"
        "}\n"
        f"#{comp_id}_clip .lt-role {{\n"
        f"  margin: 0; font-size: {role_px}px; font-weight: 500; line-height: 1.3;\n"
        f"  color: {tokens.muted_text}; unicode-bidi: plaintext;\n"
        "}\n"
    )

    label_block = (
        f'        <div class="lt-label" dir="{direction}">{label_html}</div>\n'
        if label_html
        else ""
    )
    role_block = (
        f'        <div class="lt-role" dir="{direction}">{role_html}</div>\n'
        if role_html
        else ""
    )
    inner_html = (
        f'  <div class="lt-stage" dir="{direction}" data-anchor="{anchor_name}">\n'
        f'    <div class="lt-container" dir="{direction}" data-anchor="{anchor_name}">\n'
        '      <div class="lt-accent-bar"></div>\n'
        '      <div class="lt-body">\n'
        f"{label_block}"
        f'        <div class="lt-name" dir="{direction}">{name_html}</div>\n'
        f"{role_block}"
        "      </div>\n"
        "    </div>\n"
        "  </div>"
    )

    exit_at = _exit_start(tokens.duration_sec, 0.38)
    steps: list[dict[str, Any]] = [
        {
            "selector": ".lt-container",
            "at": 0.0,
            "duration": 0.44,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "x": slide_in_x},
            "to": {"autoAlpha": 1, "x": 0},
        },
        {
            "selector": ".lt-accent-bar",
            "at": 0.04,
            "duration": 0.34,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "scaleY": 0.1},
            "to": {"autoAlpha": 1, "scaleY": 1},
        },
        {
            "selector": ".lt-name",
            "at": 0.14,
            "duration": 0.36,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "x": slide_in_x * 0.4},
            "to": {"autoAlpha": 1, "x": 0},
        },
        {
            "selector": ".lt-role",
            "at": 0.24,
            "duration": 0.36,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "x": slide_in_x * 0.3},
            "to": {"autoAlpha": 1, "x": 0},
        },
        {
            "selector": ".lt-container",
            "at": exit_at,
            "duration": 0.36,
            "ease": "power2.inOut",
            "to": {"autoAlpha": 0, "x": slide_in_x * 0.6},
        },
    ]
    script_html = _build_timeline_script(comp_id, tokens.duration_sec, steps)
    return _wrap_document(
        comp_id=comp_id,
        width=width,
        height=height,
        duration_sec=tokens.duration_sec,
        fps=tokens.fps,
        is_rtl=is_rtl,
        transparent=tokens.transparent,
        style_css=style_css,
        clip_inner_html=inner_html,
        script_html=script_html,
        standalone=standalone,
        gsap_src=params.get("gsap_src"),
    )


def _render_stat_callout(
    params: dict[str, Any],
    tokens: BrandTokens,
    width: int,
    height: int,
    margins: SafeMargins,
    comp_id: str,
    standalone: bool,
) -> str:
    raw_value = str(params.get("value") or params.get("metric") or "+142%")
    raw_label = str(params.get("label") or params.get("title") or "Retention Growth")
    raw_trend = str(params.get("trend") or "")
    raw_kicker = str(params.get("kicker") or "")
    trend_dir = str(params.get("trend_direction") or "up").strip().lower()
    if trend_dir not in ("up", "down", "neutral"):
        trend_dir = "up"

    is_rtl = _resolve_rtl(tokens, raw_label, raw_trend, raw_kicker)
    direction = "rtl" if is_rtl else "ltr"
    font_stack = tokens.css_font_stack(is_rtl=is_rtl)

    # Isolate metric numerals with LRI/PDI + <bdi dir="ltr"> when inside RTL so
    # signs like "+142%" or "3.4x" never reverse visually.
    escaped_val = html.escape(raw_value.strip(), quote=True)
    value_html = (
        f'{LRI}<bdi dir="ltr">{escaped_val}</bdi>{PDI}'
        if is_rtl and not contains_rtl(raw_value)
        else _escape_text(raw_value, is_rtl=is_rtl)
    )
    label_html = _escape_text(raw_label, is_rtl=is_rtl)
    trend_html = _escape_text(raw_trend, is_rtl=is_rtl)
    kicker_html = _escape_text(raw_kicker, is_rtl=is_rtl)

    trend_colors = {
        "up": ("#10B981", "#052E24"),
        "down": ("#EF4444", "#3B0A0A"),
        "neutral": (tokens.accent, tokens.primary),
    }
    trend_fg, trend_bg = trend_colors[trend_dir]
    trend_arrow = "▲ " if trend_dir == "up" else "▼ " if trend_dir == "down" else "• "

    text_align = "right" if is_rtl else "left"
    items_align = "flex-end" if is_rtl else "flex-start"
    is_vertical = height > width
    val_px = 112 if is_vertical else 128 if width >= 1600 else 96
    label_px = 32 if is_vertical else 34
    card_w = min(780, max(360, width - margins.left - margins.right))

    backdrop_css = (
        ""
        if tokens.transparent
        else f"background: linear-gradient(135deg, {tokens.primary} 0%, {tokens.surface} 100%);\n"
    )
    style_css = (
        f"#{comp_id}_clip .sc-stage {{\n"
        f"  position: absolute; inset: 0;\n"
        f"  display: flex; align-items: center; justify-content: center;\n"
        f"  padding: {margins.top}px {margins.right}px {margins.bottom}px {margins.left}px;\n"
        f"  font-family: {font_stack};\n"
        f"  unicode-bidi: plaintext;\n"
        f"  {backdrop_css}"
        "}\n"
        f"#{comp_id}_clip .sc-card {{\n"
        f"  width: {card_w}px; padding: 44px 48px;\n"
        f"  border-radius: {tokens.radius_px}px;\n"
        f"  background: {tokens.surface}F2;\n"
        f"  border: 2px solid {tokens.accent}88;\n"
        "  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.42);\n"
        f"  display: flex; flex-direction: column; align-items: {items_align}; gap: 18px;\n"
        f"  text-align: {text_align};\n"
        "}\n"
        f"#{comp_id}_clip .sc-kicker {{\n"
        f"  font-size: 18px; font-weight: 700; color: {tokens.accent};\n"
        f"  letter-spacing: {'0px' if is_rtl else '0.1em'};\n"
        f"  text-transform: {'none' if is_rtl else 'uppercase'};\n"
        "}\n"
        f"#{comp_id}_clip .sc-row {{\n"
        f"  display: flex; flex-direction: {'row-reverse' if is_rtl else 'row'};\n"
        "  align-items: baseline; flex-wrap: wrap; gap: 20px;\n"
        "}\n"
        f"#{comp_id}_clip .sc-value {{\n"
        f"  font-size: {val_px}px; font-weight: 900; line-height: 1.0;\n"
        f"  font-variant-numeric: tabular-nums; color: {tokens.text};\n"
        "}\n"
        f"#{comp_id}_clip .sc-trend {{\n"
        f"  display: inline-flex; align-items: center; padding: 8px 18px; border-radius: 999px;\n"
        f"  font-size: 22px; font-weight: 700; color: {trend_fg}; background: {trend_bg};\n"
        f"  border: 1px solid {trend_fg}66;\n"
        "}\n"
        f"#{comp_id}_clip .sc-label {{\n"
        f"  font-size: {label_px}px; font-weight: 600; line-height: 1.32;\n"
        f"  color: {tokens.muted_text}; unicode-bidi: plaintext;\n"
        "}\n"
    )

    kicker_block = (
        f'      <div class="sc-kicker" dir="{direction}">{kicker_html}</div>\n'
        if kicker_html
        else ""
    )
    trend_block = (
        f'        <span class="sc-trend" dir="{direction}">{trend_arrow}{trend_html}</span>\n'
        if trend_html
        else ""
    )
    inner_html = (
        f'  <div class="sc-stage" dir="{direction}">\n'
        f'    <div class="sc-card" dir="{direction}">\n'
        f"{kicker_block}"
        '      <div class="sc-row">\n'
        f'        <div class="sc-value">{value_html}</div>\n'
        f"{trend_block}"
        "      </div>\n"
        f'      <div class="sc-label" dir="{direction}">{label_html}</div>\n'
        "    </div>\n"
        "  </div>"
    )

    exit_at = _exit_start(tokens.duration_sec, 0.36)
    steps: list[dict[str, Any]] = [
        {
            "selector": ".sc-card",
            "at": 0.0,
            "duration": 0.4,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "y": 28, "scale": 0.94},
            "to": {"autoAlpha": 1, "y": 0, "scale": 1},
        },
        {
            "selector": ".sc-value",
            "at": 0.12,
            "duration": 0.44,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "y": 22, "scale": 0.92},
            "to": {"autoAlpha": 1, "y": 0, "scale": 1},
        },
        {
            "selector": ".sc-trend",
            "at": 0.28,
            "duration": 0.34,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "scale": 0.85},
            "to": {"autoAlpha": 1, "scale": 1},
        },
        {
            "selector": ".sc-label",
            "at": 0.3,
            "duration": 0.38,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "y": 14},
            "to": {"autoAlpha": 1, "y": 0},
        },
        {
            "selector": ".sc-card",
            "at": exit_at,
            "duration": 0.34,
            "ease": "power2.inOut",
            "to": {"autoAlpha": 0, "y": -18, "scale": 0.97},
        },
    ]
    script_html = _build_timeline_script(comp_id, tokens.duration_sec, steps)
    return _wrap_document(
        comp_id=comp_id,
        width=width,
        height=height,
        duration_sec=tokens.duration_sec,
        fps=tokens.fps,
        is_rtl=is_rtl,
        transparent=tokens.transparent,
        style_css=style_css,
        clip_inner_html=inner_html,
        script_html=script_html,
        standalone=standalone,
        gsap_src=params.get("gsap_src"),
    )


def _render_thumbnail_card(
    params: dict[str, Any],
    tokens: BrandTokens,
    width: int,
    height: int,
    margins: SafeMargins,
    comp_id: str,
    standalone: bool,
) -> str:
    raw_title = str(
        params.get("title") or params.get("headline") or params.get("text") or "Build Faster With AI"
    )
    raw_subtitle = str(params.get("subtitle") or "")
    raw_eyebrow = str(params.get("eyebrow") or params.get("badge") or "CLOSEDEDIT")
    raw_metric = str(params.get("metric") or "")

    is_rtl = _resolve_rtl(tokens, raw_title, raw_subtitle, raw_eyebrow, raw_metric)
    direction = "rtl" if is_rtl else "ltr"
    font_stack = tokens.css_font_stack(is_rtl=is_rtl)

    title_html = _escape_text(raw_title, is_rtl=is_rtl)
    sub_html = _escape_text(raw_subtitle, is_rtl=is_rtl)
    eyebrow_html = _escape_text(raw_eyebrow, is_rtl=is_rtl)
    metric_html = _escape_text(raw_metric, is_rtl=is_rtl)

    text_align = "right" if is_rtl else "left"
    items_align = "flex-end" if is_rtl else "flex-start"
    is_vertical = height > width
    is_square = width == height
    title_px = 96 if is_vertical else 118 if width >= 1600 else 84
    sub_px = 34 if is_vertical else 40 if width >= 1600 else 32

    stage_bg_css = (
        ""
        if tokens.transparent
        else (
            f"background: radial-gradient(circle at {'15% 20%' if is_rtl else '85% 20%'}, "
            f"{tokens.accent}38 0%, transparent 45%), "
            f"linear-gradient(135deg, {tokens.primary} 0%, {tokens.surface} 100%);\n"
        )
    )
    orb_side = "left: -140px;" if is_rtl else "right: -140px;"

    style_css = (
        f"#{comp_id}_clip .tc-stage {{\n"
        f"  position: absolute; inset: 0;\n"
        f"  display: flex; flex-direction: column; justify-content: space-between; align-items: {items_align};\n"
        f"  padding: {margins.top}px {margins.right}px {margins.bottom}px {margins.left}px;\n"
        f"  font-family: {font_stack};\n"
        f"  color: {tokens.text};\n"
        f"  text-align: {text_align};\n"
        f"  unicode-bidi: plaintext;\n"
        f"  {stage_bg_css}"
        "}\n"
        f"#{comp_id}_clip .tc-orb {{\n"
        f"  position: absolute; top: -140px; {orb_side}\n"
        f"  width: {460 if not is_square else 360}px; height: {460 if not is_square else 360}px;\n"
        f"  border-radius: 50%; border: 2px solid {tokens.accent}55;\n"
        f"  background: radial-gradient(circle, {tokens.accent}2B 0%, transparent 70%);\n"
        "  pointer-events: none;\n"
        "}\n"
        f"#{comp_id}_clip .tc-top {{\n"
        f"  width: 100%; display: flex; flex-direction: {'row-reverse' if is_rtl else 'row'};\n"
        "  justify-content: space-between; align-items: center; gap: 16px; z-index: 2;\n"
        "}\n"
        f"#{comp_id}_clip .tc-eyebrow {{\n"
        f"  display: inline-block; padding: 10px 24px; border-radius: {min(tokens.radius_px, 12)}px;\n"
        f"  background: {tokens.accent}; color: #FFFFFF;\n"
        f"  font-size: 22px; font-weight: 800; letter-spacing: {'0px' if is_rtl else '0.08em'};\n"
        f"  text-transform: {'none' if is_rtl else 'uppercase'};\n"
        "}\n"
        f"#{comp_id}_clip .tc-metric {{\n"
        f"  display: inline-block; padding: 10px 22px; border-radius: 999px;\n"
        f"  background: {tokens.surface}E6; color: {tokens.text};\n"
        f"  border: 2px solid {tokens.accent}; font-size: 24px; font-weight: 800;\n"
        "}\n"
        f"#{comp_id}_clip .tc-main {{\n"
        f"  z-index: 2; max-width: {max(320, width - margins.left - margins.right)}px;\n"
        f"  display: flex; flex-direction: column; align-items: {items_align}; gap: 24px;\n"
        "}\n"
        f"#{comp_id}_clip .tc-title {{\n"
        f"  margin: 0; font-size: {title_px}px; font-weight: 900; line-height: 1.06;\n"
        f"  color: {tokens.text}; text-shadow: 0 8px 32px rgba(0, 0, 0, 0.35);\n"
        "  unicode-bidi: plaintext;\n"
        "}\n"
        f"#{comp_id}_clip .tc-bar {{\n"
        f"  width: 160px; height: 10px; border-radius: 999px; background: {tokens.accent};\n"
        "}\n"
        f"#{comp_id}_clip .tc-subtitle {{\n"
        f"  margin: 0; font-size: {sub_px}px; font-weight: 600; line-height: 1.32;\n"
        f"  color: {tokens.muted_text}; unicode-bidi: plaintext;\n"
        "}\n"
    )

    orb_block = "" if tokens.transparent else '    <div class="tc-orb"></div>\n'
    eyebrow_block = (
        f'      <div class="tc-eyebrow" dir="{direction}">{eyebrow_html}</div>\n'
        if eyebrow_html
        else "      <div></div>\n"
    )
    metric_block = (
        f'      <div class="tc-metric" dir="{direction}">{metric_html}</div>\n'
        if metric_html
        else ""
    )
    sub_block = (
        f'      <p class="tc-subtitle" dir="{direction}">{sub_html}</p>\n'
        if sub_html
        else ""
    )
    inner_html = (
        f'  <div class="tc-stage" dir="{direction}" data-aspect-ratio="{tokens.aspect_ratio}">\n'
        f"{orb_block}"
        '    <div class="tc-top">\n'
        f"{eyebrow_block}"
        f"{metric_block}"
        "    </div>\n"
        '    <div class="tc-main">\n'
        f'      <h1 class="tc-title" dir="{direction}">{title_html}</h1>\n'
        '      <div class="tc-bar"></div>\n'
        f"{sub_block}"
        "    </div>\n"
        "  </div>"
    )

    steps: list[dict[str, Any]] = [
        {
            "selector": ".tc-eyebrow",
            "at": 0.0,
            "duration": 0.34,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "y": -16},
            "to": {"autoAlpha": 1, "y": 0},
        },
        {
            "selector": ".tc-metric",
            "at": 0.08,
            "duration": 0.34,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "scale": 0.9},
            "to": {"autoAlpha": 1, "scale": 1},
        },
        {
            "selector": ".tc-title",
            "at": 0.1,
            "duration": 0.45,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "y": 28},
            "to": {"autoAlpha": 1, "y": 0},
        },
        {
            "selector": ".tc-bar",
            "at": 0.24,
            "duration": 0.32,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "scaleX": 0.15},
            "to": {"autoAlpha": 1, "scaleX": 1},
        },
        {
            "selector": ".tc-subtitle",
            "at": 0.28,
            "duration": 0.38,
            "ease": "power3.out",
            "from": {"autoAlpha": 0, "y": 18},
            "to": {"autoAlpha": 1, "y": 0},
        },
    ]
    script_html = _build_timeline_script(comp_id, tokens.duration_sec, steps)
    return _wrap_document(
        comp_id=comp_id,
        width=width,
        height=height,
        duration_sec=tokens.duration_sec,
        fps=tokens.fps,
        is_rtl=is_rtl,
        transparent=tokens.transparent,
        style_css=style_css,
        clip_inner_html=inner_html,
        script_html=script_html,
        standalone=standalone,
        gsap_src=params.get("gsap_src"),
    )


_RENDERERS = {
    "kinetic_title": _render_kinetic_title,
    "lower_third": _render_lower_third,
    "stat_callout": _render_stat_callout,
    "thumbnail_card": _render_thumbnail_card,
}


def render_template_html(
    template_id: str,
    params: dict[str, Any] | None = None,
    *,
    style_slice: dict[str, Any] | None = None,
    load_from_style_profile: bool = False,
    standalone: bool = True,
) -> str:
    """Render a deterministic HyperFrames-ready HTML composition for *template_id*."""
    spec = get_template_spec(template_id)
    merged_params = dict(params or {})

    # Apply template-specific defaults when the caller did not override them.
    token_overrides = dict(merged_params)
    token_overrides.setdefault("transparent", spec.transparent_default)
    token_overrides.setdefault("duration_sec", spec.default_duration_sec)

    # Validate explicit aspect_ratio early with a clear error message.
    requested_ratio = token_overrides.get("aspect_ratio")
    if requested_ratio is not None and requested_ratio not in ASPECT_RATIO_DIMENSIONS:
        supported = ", ".join(sorted(ASPECT_RATIO_DIMENSIONS))
        raise ValueError(
            f"Unsupported aspect_ratio {requested_ratio!r}. Supported: {supported}"
        )

    tokens = resolve_brand_tokens(
        token_overrides,
        style_slice=style_slice,
        load_from_style_profile=load_from_style_profile,
    )
    width, height = canvas_dimensions(tokens.aspect_ratio)
    margins = safe_margins(tokens.aspect_ratio)
    comp_id = _safe_id(
        str(merged_params.get("composition_id") or f"ce_{spec.template_id}"),
        f"ce_{spec.template_id}",
    )
    renderer = _RENDERERS[spec.template_id]
    return renderer(merged_params, tokens, width, height, margins, comp_id, standalone)


def write_template_html(
    template_id: str,
    output_path: str | Path,
    params: dict[str, Any] | None = None,
    *,
    style_slice: dict[str, Any] | None = None,
    load_from_style_profile: bool = False,
    standalone: bool = True,
) -> Path:
    """Render *template_id* and write UTF-8 HTML to *output_path*."""
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    rendered = render_template_html(
        template_id,
        params,
        style_slice=style_slice,
        load_from_style_profile=load_from_style_profile,
        standalone=standalone,
    )
    dest.write_text(rendered, encoding="utf-8")
    return dest


__all__ = [
    "TemplateSpec",
    "get_template_spec",
    "list_templates",
    "render_template_html",
    "write_template_html",
]
