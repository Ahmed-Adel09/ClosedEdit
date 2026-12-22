"""Brand style tokens and aspect-ratio safe-area resolution for motion templates.

Bridges persistent style memory from ``open_edit.style.retrieve`` into a typed,
high-contrast token kit shared across kinetic titles, lower-thirds, stat
callouts, and thumbnail/social cards.
"""
from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from open_edit.kernel.captions import ARABIC_FONT_STACK

AspectRatio = Literal["16:9", "9:16", "1:1", "4:5"]

ASPECT_RATIO_DIMENSIONS: dict[str, tuple[int, int]] = {
    "16:9": (1920, 1080),
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
}

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_UNSAFE_CSS_RE = re.compile(r"[;{}<>\\\r\n]")
_HEX_IN_TEXT_RE = re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?\b")

DEFAULT_LATIN_FONT_STACK = "'Inter', 'Segoe UI', 'Helvetica Neue', Arial, sans-serif"


@dataclass(frozen=True)
class SafeMargins:
    """Pixel safe-area insets for a target aspect ratio."""

    top: int
    right: int
    bottom: int
    left: int


# Safe-area insets by aspect ratio:
# - 9:16 (Reels/Shorts/TikTok): extra bottom (360px) and right (160px) padding
#   to clear platform caption bars, audio tickers, and right-side action rails.
# - 16:9 (YouTube/landscape): standard broadcast/title-safe margins.
# - 1:1 & 4:5 (social feeds): >= 8% padding all around with extra bottom room.
SAFE_MARGINS: dict[str, SafeMargins] = {
    "16:9": SafeMargins(top=72, right=96, bottom=96, left=96),
    "9:16": SafeMargins(top=160, right=160, bottom=360, left=72),
    "1:1": SafeMargins(top=88, right=88, bottom=108, left=88),
    "4:5": SafeMargins(top=96, right=96, bottom=140, left=96),
}


def canvas_dimensions(aspect_ratio: str) -> tuple[int, int]:
    """Return ``(width, height)`` in pixels for a supported aspect ratio."""
    if aspect_ratio not in ASPECT_RATIO_DIMENSIONS:
        supported = ", ".join(sorted(ASPECT_RATIO_DIMENSIONS))
        raise ValueError(
            f"Unsupported aspect_ratio {aspect_ratio!r}. Supported: {supported}"
        )
    return ASPECT_RATIO_DIMENSIONS[aspect_ratio]


def safe_margins(aspect_ratio: str) -> SafeMargins:
    """Return safe-area pixel margins for *aspect_ratio*."""
    if aspect_ratio not in SAFE_MARGINS:
        supported = ", ".join(sorted(SAFE_MARGINS))
        raise ValueError(
            f"Unsupported aspect_ratio {aspect_ratio!r}. Supported: {supported}"
        )
    return SAFE_MARGINS[aspect_ratio]


def _sanitize_color(value: Any, fallback: str) -> str:
    if isinstance(value, str):
        cleaned = value.strip()
        if _HEX_COLOR_RE.fullmatch(cleaned):
            return cleaned
    return fallback


def _sanitize_font_family(value: Any, fallback: str) -> str:
    if isinstance(value, str):
        cleaned = _UNSAFE_CSS_RE.sub("", value).strip().strip(",")
        if cleaned:
            return cleaned
    return fallback


class BrandTokens(BaseModel):
    """High-contrast brand/style token kit for ClosedEdit motion & Canva templates."""

    model_config = ConfigDict(extra="ignore")

    primary: str = "#0B1220"
    surface: str = "#111C33"
    accent: str = "#FF5A1F"
    text: str = "#F8FAFC"
    muted_text: str = "#CBD5E1"
    font_family: str = DEFAULT_LATIN_FONT_STACK
    arabic_font_family: str = ARABIC_FONT_STACK
    radius_px: int = Field(default=16, ge=0, le=64)
    aspect_ratio: AspectRatio = "16:9"
    duration_sec: float = Field(default=4.0, gt=0.1, le=60.0)
    fps: int = Field(default=30, ge=1, le=120)
    transparent: bool = True
    rtl: bool | None = None

    @field_validator("primary", "surface", "accent", "text", "muted_text", mode="before")
    @classmethod
    def _validate_hex_color(cls, value: Any, info) -> str:
        defaults = {
            "primary": "#0B1220",
            "surface": "#111C33",
            "accent": "#FF5A1F",
            "text": "#F8FAFC",
            "muted_text": "#CBD5E1",
        }
        return _sanitize_color(value, defaults[info.field_name])

    @field_validator("font_family", "arabic_font_family", mode="before")
    @classmethod
    def _validate_font(cls, value: Any, info) -> str:
        default = (
            ARABIC_FONT_STACK
            if info.field_name == "arabic_font_family"
            else DEFAULT_LATIN_FONT_STACK
        )
        return _sanitize_font_family(value, default)

    def css_font_stack(self, *, is_rtl: bool) -> str:
        """Return a safe CSS font-family stack prioritizing Arabic fonts when RTL."""
        if is_rtl:
            if "Cairo" in self.font_family or "Noto Sans Arabic" in self.font_family:
                return self.font_family
            return f"{self.arabic_font_family}, {self.font_family}"
        return f"{self.font_family}, {self.arabic_font_family}"


def _extract_from_style_slice(style_slice: Any) -> dict[str, Any]:
    """Extract normalized brand tokens from an ``open_edit.style.retrieve`` slice.

    Tolerates ``None``, empty dicts, partial slices, or unexpected types.
    Reads:
    - ``pinned`` keys such as ``brand.primary_color``, ``brand.accent_color``,
      ``brand.surface_color``, ``brand.text_color``, ``brand.font_family``,
      ``brand.radius_px``, ``aspect_ratio`` (plus unprefixed equivalents).
    - ``hints`` entries carrying structured ``key``/``text`` brand preferences.
    - ``export.aspect_ratio`` when present on full style profiles.
    """
    if not isinstance(style_slice, dict) or not style_slice:
        return {}

    extracted: dict[str, Any] = {}

    # 1. Export section fallback (present if a full profile dict is passed).
    export_sec = style_slice.get("export")
    if isinstance(export_sec, dict):
        ar = export_sec.get("aspect_ratio")
        if isinstance(ar, str) and ar.strip() in ASPECT_RATIO_DIMENSIONS:
            extracted["aspect_ratio"] = ar.strip()

    # 2. Confirmed hints (lower precedence than explicit pinned values).
    hints = style_slice.get("hints")
    if isinstance(hints, list):
        for item in hints:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or "").strip().lower()
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            color_match = _HEX_IN_TEXT_RE.search(text)
            if color_match:
                hex_val = color_match.group(0)
                if "accent" in key or "accent" in text.lower():
                    extracted.setdefault("accent", hex_val)
                elif "surface" in key or "background" in key or "card" in text.lower():
                    extracted.setdefault("surface", hex_val)
                elif "text" in key:
                    extracted.setdefault("text", hex_val)
                elif "primary" in key or "brand" in key:
                    extracted.setdefault("primary", hex_val)
            for ar in ASPECT_RATIO_DIMENSIONS:
                if ar in text:
                    extracted.setdefault("aspect_ratio", ar)

    # 3. Pinned values (highest precedence within the style profile).
    pinned = style_slice.get("pinned")
    if isinstance(pinned, dict):
        nested_brand = pinned.get("brand")
        merged_pins: dict[str, Any] = {}
        if isinstance(nested_brand, dict):
            for k, v in nested_brand.items():
                merged_pins[f"brand.{k}"] = v
        merged_pins.update(pinned)

        key_map = {
            "primary": ("brand.primary_color", "brand.primary", "primary_color", "primary"),
            "surface": (
                "brand.surface_color",
                "brand.surface",
                "brand.background_color",
                "surface_color",
                "surface",
            ),
            "accent": ("brand.accent_color", "brand.accent", "accent_color", "accent"),
            "text": ("brand.text_color", "brand.text", "text_color", "text"),
            "muted_text": ("brand.muted_text_color", "brand.muted_text", "muted_text"),
            "font_family": ("brand.font_family", "brand.font", "font_family", "font"),
            "arabic_font_family": (
                "brand.arabic_font_family",
                "brand.arabic_font",
                "arabic_font_family",
            ),
            "radius_px": ("brand.radius_px", "brand.radius", "radius_px", "radius"),
            "aspect_ratio": ("brand.aspect_ratio", "aspect_ratio"),
            "rtl": ("brand.rtl", "rtl"),
        }
        for field_name, aliases in key_map.items():
            for alias in aliases:
                if alias in merged_pins and merged_pins[alias] is not None:
                    val = merged_pins[alias]
                    if field_name == "aspect_ratio":
                        if isinstance(val, str) and val.strip() in ASPECT_RATIO_DIMENSIONS:
                            extracted[field_name] = val.strip()
                    elif field_name == "radius_px":
                        with contextlib.suppress(TypeError, ValueError):
                            extracted[field_name] = max(0, min(64, int(val)))
                    elif field_name == "rtl":
                        if isinstance(val, bool):
                            extracted[field_name] = val
                    elif field_name in ("font_family", "arabic_font_family"):
                        cleaned = _sanitize_font_family(val, "")
                        if cleaned:
                            extracted[field_name] = cleaned
                    else:
                        if isinstance(val, str) and _HEX_COLOR_RE.fullmatch(val.strip()):
                            extracted[field_name] = val.strip()
                    break

    return extracted


def resolve_brand_tokens(
    overrides: dict[str, Any] | None = None,
    *,
    style_slice: dict[str, Any] | None = None,
    load_from_style_profile: bool = False,
) -> BrandTokens:
    """Resolve a validated :class:`BrandTokens` kit.

    Precedence (lowest to highest):
    1. Built-in high-contrast defaults.
    2. ``style_slice`` (or ``open_edit.style.retrieve.get_slice("AddEffect")`` when
       *load_from_style_profile* is True and *style_slice* is None).
    3. Explicit *overrides* (also supporting nested ``overrides["brand"]``).
    """
    active_slice = style_slice
    if active_slice is None and load_from_style_profile:
        try:
            from open_edit.style.retrieve import get_slice

            active_slice = get_slice("AddEffect")
        except Exception:
            active_slice = {}

    merged: dict[str, Any] = _extract_from_style_slice(active_slice)

    if isinstance(overrides, dict):
        nested_brand = overrides.get("brand")
        if isinstance(nested_brand, dict):
            _apply_override_dict(merged, nested_brand)
        _apply_override_dict(merged, overrides)

    return BrandTokens.model_validate(merged)


def _apply_override_dict(target: dict[str, Any], source: dict[str, Any]) -> None:
    alias_map = {
        "primary": ("primary", "primary_color", "brand.primary_color"),
        "surface": ("surface", "surface_color", "background_color", "brand.surface_color"),
        "accent": ("accent", "accent_color", "brand.accent_color"),
        "text": ("text", "text_color", "brand.text_color"),
        "muted_text": ("muted_text", "muted_text_color"),
        "font_family": ("font_family", "font", "brand.font_family"),
        "arabic_font_family": ("arabic_font_family", "arabic_font"),
        "radius_px": ("radius_px", "radius"),
        "aspect_ratio": ("aspect_ratio",),
        "duration_sec": ("duration_sec", "duration"),
        "fps": ("fps",),
        "transparent": ("transparent",),
        "rtl": ("rtl",),
    }
    for field_name, aliases in alias_map.items():
        for alias in aliases:
            if alias in source and source[alias] is not None:
                val = source[alias]
                # Guard against accidentally treating content text ("title"/"text")
                # as a color token unless it's actually a hex color string.
                if field_name in ("primary", "surface", "accent", "text", "muted_text"):
                    if isinstance(val, str) and _HEX_COLOR_RE.fullmatch(val.strip()):
                        target[field_name] = val.strip()
                else:
                    target[field_name] = val
                break


__all__ = [
    "ASPECT_RATIO_DIMENSIONS",
    "DEFAULT_LATIN_FONT_STACK",
    "SAFE_MARGINS",
    "AspectRatio",
    "BrandTokens",
    "SafeMargins",
    "canvas_dimensions",
    "resolve_brand_tokens",
    "safe_margins",
]
