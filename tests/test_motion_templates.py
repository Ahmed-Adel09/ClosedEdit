"""Tests for ClosedEdit's HyperFrames/GSAP motion graphics & Canva template library."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from open_edit.agent.skills.motion_graphics import (
    BrandTokens,
    MotionTemplateParams,
    list_templates,
    render_template_html,
    resolve_brand_tokens,
    safe_margins,
    write_template_html,
)
from open_edit.agent.skills.motion_graphics import templates as legacy_templates
from open_edit.ir.types import HtmlOverlay, Timeline
from open_edit.render.html_overlay import generate_composition_html
from open_edit.style.aggregate import capture_hint, set_pinned
from open_edit.style.retrieve import get_slice

REQUIRED_IDS = ("kinetic_title", "lower_third", "stat_callout", "thumbnail_card")


def _extract_inline_script(html_doc: str) -> str:
    matches = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html_doc, flags=re.DOTALL)
    assert matches, "Expected inline timeline <script>"
    return "\n".join(matches)


def _extract_html_body_rule(html_doc: str) -> str:
    match = re.search(r"html,\s*body\s*\{([^}]*)\}", html_doc)
    assert match, "Expected html, body CSS rule"
    return match.group(1)


def test_list_templates_returns_all_four_flagship_components_with_alpha_guidance():
    specs = list_templates()
    ids = {s.template_id for s in specs}
    assert set(REQUIRED_IDS).issubset(ids)
    for spec in specs:
        assert spec.recommended_output_format == "mov"
        assert "mov" in spec.recommended_alpha_formats
        assert "png_sequence" in spec.recommended_alpha_formats
        assert "webm" not in spec.recommended_alpha_formats
        assert {"16:9", "9:16", "1:1"}.issubset(set(spec.supported_aspect_ratios))


@pytest.mark.parametrize("template_id", REQUIRED_IDS)
def test_all_templates_are_deterministic_and_satisfy_hyperframes_gsap_rules(template_id):
    params = {
        "title": "Launch Faster",
        "subtitle": "Deterministic motion",
        "name": "Amina Patel",
        "role": "Lead Editor",
        "value": "+142%",
        "label": "Viewer Retention",
        "trend": "+24% MoM",
        "transparent": True,
        "aspect_ratio": "16:9",
        "duration_sec": 4.0,
        "fps": 30,
    }
    first = render_template_html(template_id, params)
    second = render_template_html(template_id, params)
    assert first == second

    # HyperFrames root attributes.
    assert "<!DOCTYPE html>" in first
    assert 'data-composition-id="' in first
    assert 'data-start="0"' in first
    assert 'data-duration="4.000"' in first
    assert 'data-width="1920"' in first
    assert 'data-height="1080"' in first
    assert 'data-fps="30"' in first
    assert 'class="clip ' in first

    # Transparent overlay rule: html/body background must stay unset.
    assert "background" not in _extract_html_body_rule(first).lower()
    assert 'data-transparent="true"' in first
    assert 'data-recommended-format="mov"' in first

    # No hardcoded external CDN assumptions.
    assert "https://cdn" not in first.lower()
    assert "cdnjs" not in first.lower()
    assert "unpkg.com" not in first.lower()

    # Synchronous, seek-safe timeline contract on window.__timelines.
    script = _extract_inline_script(first)
    assert "window.__timelines" in script
    assert "paused: true" in script
    assert "autoAlpha" in script
    for banned in ("async ", "await ", "setTimeout", "setInterval", "Math.random", "repeat: -1", "repeat:-1"):
        assert banned not in script, f"{template_id} violated HyperFrames rule with {banned!r}"


def test_optional_local_gsap_src_included_and_unsafe_scheme_rejected():
    doc = render_template_html(
        "kinetic_title",
        {"title": "Local GSAP", "gsap_src": "./vendor/gsap.min.js"},
    )
    assert '<script src="./vendor/gsap.min.js"></script>' in doc

    with pytest.raises(ValueError, match="Unsafe gsap_src"):
        render_template_html(
            "kinetic_title",
            {"title": "Bad", "gsap_src": "javascript:alert(1)"},
        )


@pytest.mark.parametrize(
    ("aspect_ratio", "expected_w", "expected_h"),
    [("16:9", 1920, 1080), ("9:16", 1080, 1920), ("1:1", 1080, 1080), ("4:5", 1080, 1350)],
)
def test_thumbnail_card_supports_all_aspect_ratios_and_vertical_safe_margins(
    aspect_ratio, expected_w, expected_h
):
    html_doc = render_template_html(
        "thumbnail_card",
        {
            "title": "AI Video Craft",
            "subtitle": "Canva-grade cover cards",
            "eyebrow": "MILESTONE 3",
            "metric": "4K 60fps",
            "aspect_ratio": aspect_ratio,
        },
    )
    assert f'data-width="{expected_w}"' in html_doc
    assert f'data-height="{expected_h}"' in html_doc
    # thumbnail_card defaults to branded opaque cover card.
    assert 'data-transparent="false"' in html_doc

    if aspect_ratio == "9:16":
        margins = safe_margins("9:16")
        assert margins.bottom >= 300
        assert margins.right >= 140
        assert margins.right > margins.left
        assert f"padding: {margins.top}px {margins.right}px {margins.bottom}px {margins.left}px;" in html_doc


def test_lower_third_auto_mirrors_for_arabic_rtl_and_respects_explicit_toggle():
    ar_doc = render_template_html(
        "lower_third",
        {
            "name": "سارة المنصور",
            "role": "مخرجة إبداعية — ClosedEdit",
            "aspect_ratio": "9:16",
        },
    )
    assert 'dir="rtl"' in ar_doc
    assert 'data-rtl="true"' in ar_doc
    assert 'data-anchor="bottom-right"' in ar_doc
    assert "flex-direction: row-reverse" in ar_doc
    assert "text-align: right" in ar_doc
    assert "Cairo" in ar_doc
    # 9:16 right and bottom safe margins applied to anchor.
    margins = safe_margins("9:16")
    assert f"right: {margins.right}px; bottom: {margins.bottom}px;" in ar_doc

    # Slide-in vector is positive X for RTL and negative X for LTR.
    ar_cfg_match = re.search(r"var cfg = (\{.*?\});", ar_doc)
    assert ar_cfg_match
    ar_cfg = json.loads(ar_cfg_match.group(1))
    assert ar_cfg["steps"][0]["from"]["x"] > 0

    en_doc = render_template_html(
        "lower_third",
        {"name": "Alex Rivera", "role": "Motion Designer", "aspect_ratio": "16:9"},
    )
    assert 'dir="ltr"' in en_doc
    assert 'data-anchor="bottom-left"' in en_doc
    assert "flex-direction: row;" in en_doc
    en_cfg = json.loads(re.search(r"var cfg = (\{.*?\});", en_doc).group(1))
    assert en_cfg["steps"][0]["from"]["x"] < 0

    # Explicit rtl=True forces mirroring even on Latin text.
    forced_rtl = render_template_html(
        "lower_third",
        {"name": "Alex Rivera", "role": "Motion Designer", "rtl": True},
    )
    assert 'data-rtl="true"' in forced_rtl
    assert 'data-anchor="bottom-right"' in forced_rtl


def test_stat_callout_isolates_numeric_value_in_arabic_rtl():
    doc = render_template_html(
        "stat_callout",
        {
            "value": "+142%",
            "label": "زيادة في الاحتفاظ بالمشاهدين",
            "trend": "نمو شهري +24%",
            "trend_direction": "up",
        },
    )
    assert 'dir="rtl"' in doc
    assert '<bdi dir="ltr">+142%</bdi>' in doc
    assert "زيادة في الاحتفاظ بالمشاهدين" in doc


def test_html_and_script_json_escaping_prevents_xss_and_script_breakout():
    payload = '</script><img src=x onerror="alert(1)"> & "quotes"'
    doc = render_template_html(
        "kinetic_title",
        {"title": payload, "subtitle": payload, "kicker": payload},
    )
    # Raw payload must never appear unescaped in HTML markup.
    assert '<img src=x onerror="alert(1)">' not in doc
    assert "&lt;/script&gt;&lt;img" in doc
    # Exactly one closing </script> tag (the real script end, never broken by user payload).
    assert doc.count("</script>") == 1


def test_resolve_brand_tokens_matches_style_retrieve_slice_and_tolerates_empty(
    tmp_path, monkeypatch
):
    # Tolerates None, empty, and malformed slices cleanly.
    defaults = resolve_brand_tokens(None, style_slice=None)
    assert isinstance(defaults, BrandTokens)
    assert resolve_brand_tokens({}, style_slice={}) == defaults
    assert resolve_brand_tokens(None, style_slice={"pinned": "not-a-dict", "hints": 123}) == defaults

    # Integration with real open_edit/style persistence & get_slice("AddEffect").
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    set_pinned("brand.primary_color", "#121826")
    set_pinned("brand.accent_color", "#22D3EE")
    set_pinned("brand.surface_color", "#1E293B")
    set_pinned("brand.text_color", "#FFFFFF")
    set_pinned("brand.font_family", "Space Grotesk")
    set_pinned("aspect_ratio", "9:16")
    capture_hint(
        category="visual_treatment",
        hint="Prefer crisp accent #FF00AA on cards",
        key="brand.secondary_hint",
    )

    style_slice = get_slice("AddEffect")
    tokens = resolve_brand_tokens(style_slice=style_slice)
    assert tokens.primary == "#121826"
    assert tokens.accent == "#22D3EE"
    assert tokens.surface == "#1E293B"
    assert tokens.text == "#FFFFFF"
    assert tokens.font_family == "Space Grotesk"
    assert tokens.aspect_ratio == "9:16"

    # Explicit overrides take highest precedence; invalid hex falls back cleanly.
    overridden = resolve_brand_tokens(
        {"accent": "#F43F5E", "primary": "not-a-color", "title": "Copy Text Not Color"},
        style_slice=style_slice,
    )
    assert overridden.accent == "#F43F5E"
    assert overridden.primary == "#121826"
    assert overridden.text == "#FFFFFF"


def test_fragment_template_integrates_with_html_overlay_generator(tmp_path: Path):
    template_file = tmp_path / "overlays" / "lt.html"
    write_template_html(
        "lower_third",
        template_file,
        {"name": "Nadia Haddad", "role": "Producer", "aspect_ratio": "16:9"},
        standalone=False,
    )
    timeline = Timeline(
        overlays=[
            HtmlOverlay(
                overlay_id="ov-lt-1",
                template_path="overlays/lt.html",
                variables={},
                position_sec=1.0,
                duration_sec=4.5,
            )
        ],
        duration_sec=8.0,
    )
    comp_html = generate_composition_html(
        timeline,
        tmp_path,
        {"width": 1920, "height": 1080, "fps": 30, "duration_sec": 8.0},
    )
    assert 'data-composition-id="open_edit_overlay"' in comp_html
    assert "Nadia Haddad" in comp_html
    assert "window.__timelines" in comp_html
    # Timed template emits shell wrapper rather than nested .clip divs.
    assert 'class="hyperframes-overlay-shell"' in comp_html


def test_legacy_motion_graphics_schema_and_seven_beat_templates_remain_intact():
    p = MotionTemplateParams(text="Hello", background_color="#000000", text_color="#FFFFFF")
    assert p.text == "Hello"
    assert len(legacy_templates.__all__) == 7
    for fn_name in legacy_templates.__all__:
        fn = getattr(legacy_templates, fn_name)
        assert callable(fn)
        assert isinstance(fn(p, 2.0), str)
