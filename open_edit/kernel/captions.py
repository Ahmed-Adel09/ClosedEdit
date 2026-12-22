"""Subtitle interchange, Arabic/RTL BiDi handling, ASS/HTML/SVG emitters, and transcript conversion."""

from __future__ import annotations

import hashlib
import html
import io
import os
import re
import tempfile
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Literal

from PIL import ImageFont

from open_edit.ir.captions import CaptionCue, CaptionStyle

# Unicode BiDi control characters
RLM = "\u200f"  # Right-to-Left Mark
LRM = "\u200e"  # Left-to-Right Mark
LRI = "\u2066"  # Left-to-Right Isolate
RLI = "\u2067"  # Right-to-Left Isolate
FSI = "\u2068"  # First Strong Isolate
PDI = "\u2069"  # Pop Directional Isolate

ARABIC_PUNCTUATION: tuple[str, ...] = ("؟", "،", "؛")
ARABIC_FONT_STACK = (
    "'Cairo', 'Noto Sans Arabic', 'IBM Plex Sans Arabic', "
    "'Segoe UI', 'Tahoma', sans-serif"
)
ARABIC_ASS_FONT_DEFAULT = "Cairo"
LATIN_ASS_FONT_DEFAULT = "Arial"

# Matches Arabic script characters across Unicode Arabic blocks:
# Arabic (0600-06FF), Supplement (0750-077F), Extended-B (0870-089F),
# Extended-A (08A0-08FF), Presentation Forms-A (FB50-FDFF) and -B (FE70-FEFF).
_ARABIC_CHAR_RE = re.compile(
    r"[\u0600-\u06FF\u0750-\u077F\u0870-\u089F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]"
)

# Matches embedded LTR tokens (Latin words, acronyms, model/version identifiers,
# URLs, percentages, ratios, or ASCII numeric spans) while leaving trailing
# sentence punctuation (.,;:!?؟،؛) outside the isolated span.
_LTR_TOKEN = (
    r"(?:[$#]?\d+(?:[.,:/-]\d+)*[A-Za-z%+]*|"
    r"[A-Za-z][A-Za-z0-9_+#.:/-]*[A-Za-z0-9+#%]|"
    r"[A-Za-z])"
)
_LTR_SPAN_RE = re.compile(
    rf"(?<![\u2066\u2067\u2068A-Za-z0-9]){_LTR_TOKEN}(?:[ \t]+{_LTR_TOKEN})*"
)
_ASCII_ALNUM_RE = re.compile(r"[A-Za-z0-9]")


def contains_arabic(text: str) -> bool:
    """Return True if *text* contains any Arabic-script character."""
    return bool(text and _ARABIC_CHAR_RE.search(text))


def contains_rtl(text: str) -> bool:
    """Return True if *text* contains any strong RTL character (Arabic, Hebrew, etc.)."""
    if not text:
        return False
    if _ARABIC_CHAR_RE.search(text):
        return True
    return any(unicodedata.bidirectional(ch) in ("R", "AL") for ch in text)


def detect_text_direction(
    text: str, *, default: Literal["ltr", "rtl"] = "ltr"
) -> Literal["ltr", "rtl"]:
    """Detect paragraph base direction ('rtl' or 'ltr') for mono- or bilingual text.

    Aligns with Unicode UAX #9 first-strong detection while also handling
    Arabic sentences that open with an English brand, acronym, or metric
    (e.g., ``"AI أداة تحرير الفيديو"``).
    """
    if not text:
        return default
    first_strong: str | None = None
    rtl_count = 0
    ltr_count = 0
    for ch in text:
        bidi = unicodedata.bidirectional(ch)
        if bidi in ("R", "AL"):
            rtl_count += 1
            if first_strong is None:
                first_strong = "rtl"
        elif bidi == "L":
            ltr_count += 1
            if first_strong is None:
                first_strong = "ltr"
    if first_strong == "rtl":
        return "rtl"
    if rtl_count > ltr_count:
        return "rtl"
    if first_strong == "ltr":
        return "ltr"
    if _ARABIC_CHAR_RE.search(text):
        return "rtl"
    return default


def is_mixed_bidi(text: str) -> bool:
    """Return True when *text* mixes RTL script with LTR letters or ASCII digits."""
    return contains_rtl(text) and bool(_ASCII_ALNUM_RE.search(text))


def tokenize_caption_words(text: str) -> list[str]:
    """Split caption text strictly at whitespace word boundaries.

    Never splits Arabic text character-by-character so cursive joins, ligatures,
    and diacritics stay intact across HTML and ASS kinetic highlights.
    """
    return [token for token in text.split() if token]


def _wrap_embedded_ltr_spans(line: str) -> str:
    """Wrap embedded Latin/technical/numeric spans inside an RTL line with LRI/PDI."""
    if not _ASCII_ALNUM_RE.search(line):
        return line
    if LRI in line and PDI in line:
        return line

    def _replace(match: re.Match[str]) -> str:
        span = match.group(0)
        # Skip if already immediately enclosed in LRI/PDI.
        start, end = match.span()
        if start > 0 and line[start - 1] == LRI and end < len(line) and line[end] == PDI:
            return span
        return f"{LRI}{span}{PDI}"

    return _LTR_SPAN_RE.sub(_replace, line)


def format_bidi_line(
    line: str,
    *,
    direction: Literal["auto", "ltr", "rtl"] = "auto",
    isolate_ltr_spans: bool = True,
    prepend_rlm: bool = True,
) -> str:
    """Prepare a single caption line for clean RTL / mixed BiDi rendering.

    - Preserves Arabic punctuation (``؟``, ``،``, ``؛``) verbatim.
    - For RTL lines, wraps embedded LTR English/technical/numeric spans in
      Unicode LRI/PDI (``\\u2066`` / ``\\u2069``) when *isolate_ltr_spans* is True.
    - Prepends RLM (``\\u200f``) on RTL lines (idempotently) so libass and
      mixed-direction renderers anchor paragraph direction to RTL.
    """
    if not line:
        return line
    resolved = detect_text_direction(line) if direction == "auto" else direction
    if resolved != "rtl":
        return line
    out = _wrap_embedded_ltr_spans(line) if isolate_ltr_spans else line
    if prepend_rlm and not out.startswith(RLM):
        out = f"{RLM}{out}"
    return out


def format_bidi_text(
    text: str,
    *,
    direction: Literal["auto", "ltr", "rtl"] = "auto",
    isolate_ltr_spans: bool = True,
    prepend_rlm: bool = True,
) -> str:
    """Apply :func:`format_bidi_line` line-by-line across multiline caption text."""
    cue_dir = detect_text_direction(text) if direction == "auto" else direction
    lines: list[str] = []
    for raw_line in text.splitlines():
        line_dir = (
            detect_text_direction(raw_line, default=cue_dir)
            if direction == "auto"
            else direction
        )
        lines.append(
            format_bidi_line(
                raw_line,
                direction=line_dir,
                isolate_ltr_spans=isolate_ltr_spans,
                prepend_rlm=prepend_rlm,
            )
        )
    return "\n".join(lines)


def parse_srt(source: str) -> list[dict]:
    if len(source.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("Subtitle file exceeds 2 MiB")
    source = source.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    cues = []
    pattern = r"(\d{2,}):(\d{2}):(\d{2})[,.](\d{3})"

    def seconds(parts):
        h, m, s, ms = map(int, parts)
        if m >= 60 or s >= 60:
            raise ValueError("Invalid subtitle timestamp")
        return h * 3600 + m * 60 + s + ms / 1000

    for block in re.split(r"\n\s*\n", source):
        lines = block.splitlines()
        if lines and lines[0].strip().isdigit():
            lines.pop(0)
        if not lines:
            continue
        match = re.fullmatch(pattern + r"\s*-->\s*" + pattern, lines.pop(0).strip())
        if not match:
            raise ValueError("Use SRT timestamps: HH:MM:SS,mmm --> HH:MM:SS,mmm")
        cue = CaptionCue(
            text="\n".join(lines),
            start_sec=seconds(match.groups()[:4]),
            end_sec=seconds(match.groups()[4:]),
        )
        cues.append(
            {
                "kind": "caption",
                "object_id": "caption-" + uuid.uuid4().hex,
                "data": cue.model_dump(mode="json"),
            }
        )
        if len(cues) > 1000:
            raise ValueError("Import at most 1000 captions at a time")
    return cues


def format_srt(
    cues: list[CaptionCue],
    *,
    bidi_isolate: bool = False,
    direction: Literal["auto", "ltr", "rtl"] = "auto",
) -> str:
    """Format caption cues as UTF-8 SRT.

    ``bidi_isolate`` defaults to ``False`` to remain 100% backward-compatible
    with older SRT players that reject Unicode isolate control characters.
    """

    def stamp(seconds: float) -> str:
        value = round(seconds * 1000)
        hours, value = divmod(value, 3600000)
        minutes, value = divmod(value, 60000)
        secs, millis = divmod(value, 1000)
        return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"

    def _cue_text(cue: CaptionCue) -> str:
        if not bidi_isolate:
            return cue.text
        return format_bidi_text(cue.text, direction=direction)

    return (
        "\n\n".join(
            f"{i}\n{stamp(c.start_sec)} --> {stamp(c.end_sec)}\n{_cue_text(c)}"
            for i, c in enumerate(sorted(cues, key=lambda c: (c.start_sec, c.end_sec)), 1)
        )
        + "\n"
    )


def _format_ass_timestamp(seconds: float) -> str:
    """Format seconds as ASS timestamp ``H:MM:SS.cc`` (centiseconds)."""
    total_cs = max(0, round(seconds * 100))
    hours, rem = divmod(total_cs, 360000)
    minutes, rem = divmod(rem, 6000)
    secs, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02}:{secs:02}.{cs:02}"


def _hex_to_ass_color(hex_color: str, *, default: str = "&H00FFFFFF") -> str:
    """Convert ``#RRGGBB`` or ``#RRGGBBAA`` to ASS ``&HAABBGGRR``."""
    raw = (hex_color or "").strip().lstrip("#")
    if len(raw) == 6:
        r, g, b, a = raw[0:2], raw[2:4], raw[4:6], "FF"
    elif len(raw) == 8:
        r, g, b, a = raw[0:2], raw[2:4], raw[4:6], raw[6:8]
    else:
        return default
    try:
        # ASS alpha is inverted: 00 = fully opaque, FF = fully transparent.
        ass_alpha = 255 - int(a, 16)
        int(r, 16)
        int(g, 16)
        int(b, 16)
    except ValueError:
        return default
    return f"&H{ass_alpha:02X}{b.upper()}{g.upper()}{r.upper()}"


def _escape_ass_text(text: str) -> str:
    """Escape literal ASS override delimiters without breaking Unicode/Arabic text."""
    # Inserting ZWSP after a literal backslash stops libass from interpreting
    # user-supplied ``\N`` / ``\n`` / ``\h`` sequences while keeping text intact.
    return text.replace("\\", "\\\u200b").replace("{", r"\{").replace("}", r"\}")


def _ass_alignment(style: CaptionStyle, *, is_rtl: bool) -> int:
    """Map CaptionStyle alignment + vertical position to ASS numpad alignment (1-9)."""
    if style.y < 0.33:
        row_offset = 6  # top: 7, 8, 9
    elif style.y < 0.66:
        row_offset = 3  # middle: 4, 5, 6
    else:
        row_offset = 0  # bottom: 1, 2, 3

    if style.align == "center":
        col = 2
    elif style.align == "right":
        col = 3
    else:
        # Respect explicit left alignment for LTR; mirror to right-aligned for RTL
        # only when callers did not explicitly choose center.
        col = 3 if is_rtl else 1
    return row_offset + col


def _build_ass_highlighted_line(
    line: str,
    *,
    is_rtl: bool,
    highlight_mode: Literal["none", "word", "sweep"],
    cue_duration_sec: float,
    word_entries: list[dict[str, Any]] | None = None,
) -> str:
    """Format one ASS line with optional word-level highlight tags.

    Rules:
    - Never injects ASS override tags inside a word (preserves Arabic ligatures).
    - For RTL/Arabic cues, always uses discrete ``{\\k<cs>}`` rather than
      sweeping ``{\\kf<cs>}`` so libass never sweeps backwards.
    """
    if highlight_mode == "none" and not word_entries:
        escaped = _escape_ass_text(line)
        return format_bidi_line(escaped, direction="rtl" if is_rtl else "ltr")

    words = tokenize_caption_words(line)
    if not words:
        return ""

    # Gate sweeping \kf strictly behind LTR; RTL/Arabic always uses discrete \k.
    use_sweep = highlight_mode == "sweep" and not is_rtl and not contains_arabic(line)
    tag_name = "kf" if use_sweep else "k"

    durations_cs: list[int] = []
    if word_entries and len(word_entries) >= len(words):
        for entry in word_entries[: len(words)]:
            start = float(entry.get("t_start", entry.get("start_sec", 0.0)))
            end = float(entry.get("t_end", entry.get("end_sec", start + 0.25)))
            durations_cs.append(max(1, round(max(0.01, end - start) * 100)))
    else:
        total_cs = max(len(words), round(max(0.1, cue_duration_sec) * 100))
        base_cs = max(1, total_cs // len(words))
        durations_cs = [base_cs] * len(words)
        durations_cs[-1] = max(1, total_cs - base_cs * (len(words) - 1))

    parts: list[str] = []
    for word, cs in zip(words, durations_cs, strict=True):
        safe_word = _escape_ass_text(word)
        if is_rtl:
            safe_word = _wrap_embedded_ltr_spans(safe_word)
        parts.append(f"{{\\{tag_name}{cs}}}{safe_word}")

    joined = " ".join(parts)
    if is_rtl and not joined.startswith(RLM):
        joined = f"{RLM}{joined}"
    return joined


def format_ass(
    cues: list[CaptionCue],
    *,
    play_res_x: int = 1920,
    play_res_y: int = 1080,
    font_name: str | None = None,
    rtl_font_name: str = ARABIC_ASS_FONT_DEFAULT,
    highlight_color: str = "#FFD166",
    direction: Literal["auto", "ltr", "rtl"] = "auto",
    word_timings: dict[int, list[dict[str, Any]]] | None = None,
    highlight_mode: Literal["none", "word", "sweep"] = "none",
    title: str = "ClosedEdit Captions",
) -> str:
    """Emit a UTF-8 ASS subtitle document configured for HarfBuzz / libass shaping.

    - Sets ``Encoding=-1`` on all styles for full UTF-8 / Arabic shaping.
    - Prepends RLM (``U+200F``) and wraps embedded LTR spans in LRI/PDI
      (``\\u2066`` / ``\\u2069``) on RTL/mixed lines.
    - Keeps word-level highlights strictly discrete (``\\k``) on RTL/Arabic cues
      and never injects tags inside a word.
    """
    sorted_cues = sorted(cues, key=lambda c: (c.start_sec, c.end_sec))
    base_style = sorted_cues[0].style if sorted_cues else CaptionStyle()
    primary_ass = _hex_to_ass_color(base_style.color, default="&H00FFFFFF")
    secondary_ass = _hex_to_ass_color(highlight_color, default="&H0066D1FF")
    outline_ass = _hex_to_ass_color(base_style.stroke_color, default="&H00000000")
    back_ass = _hex_to_ass_color(base_style.background, default="&H66000000")
    font_size = max(12, round(base_style.font_size * (play_res_y / 1080)))
    outline_px = max(1, round(base_style.stroke_width * (play_res_y / 1080)))
    margin_v = max(24, round((1.0 - min(0.95, max(0.05, base_style.y))) * play_res_y * 0.4))
    margin_h = max(32, round(base_style.x * play_res_x))

    ltr_font = (font_name or LATIN_ASS_FONT_DEFAULT).replace(",", " ").strip()
    rtl_font = (font_name or rtl_font_name or ARABIC_ASS_FONT_DEFAULT).replace(",", " ").strip()
    ltr_align = _ass_alignment(base_style, is_rtl=False)
    rtl_align = _ass_alignment(base_style, is_rtl=True)

    lines = [
        "[Script Info]",
        f"Title: {title}",
        "ScriptType: v4.00+",
        f"PlayResX: {int(play_res_x)}",
        f"PlayResY: {int(play_res_y)}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding"
        ),
        (
            f"Style: Default,{ltr_font},{font_size},{primary_ass},{secondary_ass},"
            f"{outline_ass},{back_ass},-1,0,0,0,100,100,0,0,1,{outline_px},0,"
            f"{ltr_align},{margin_h},{margin_h},{margin_v},-1"
        ),
        (
            f"Style: DefaultRTL,{rtl_font},{font_size},{primary_ass},{secondary_ass},"
            f"{outline_ass},{back_ass},-1,0,0,0,100,100,0,0,1,{outline_px},0,"
            f"{rtl_align},{margin_h},{margin_h},{margin_v},-1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    for idx, cue in enumerate(sorted_cues):
        if not cue.enabled:
            continue
        cue_dir = detect_text_direction(cue.text) if direction == "auto" else direction
        is_rtl = cue_dir == "rtl"
        style_name = "DefaultRTL" if is_rtl else "Default"
        cue_words = word_timings.get(idx) if word_timings else None
        effective_mode: Literal["none", "word", "sweep"] = (
            "word" if (cue_words and highlight_mode == "none") else highlight_mode
        )
        raw_lines = cue.text.splitlines() or [cue.text]
        cue_dur = max(0.05, cue.end_sec - cue.start_sec)
        per_line_dur = cue_dur / max(1, len(raw_lines))

        formatted_lines: list[str] = []
        word_cursor = 0
        for raw_line in raw_lines:
            line_dir = (
                detect_text_direction(raw_line, default=cue_dir)
                if direction == "auto"
                else cue_dir
            )
            line_is_rtl = line_dir == "rtl"
            line_word_count = len(tokenize_caption_words(raw_line))
            line_word_entries = (
                cue_words[word_cursor : word_cursor + line_word_count]
                if cue_words
                else None
            )
            word_cursor += line_word_count
            formatted_lines.append(
                _build_ass_highlighted_line(
                    raw_line,
                    is_rtl=line_is_rtl,
                    highlight_mode=effective_mode,
                    cue_duration_sec=per_line_dur,
                    word_entries=line_word_entries,
                )
            )

        dialogue_text = r"\N".join(formatted_lines)
        start_ts = _format_ass_timestamp(cue.start_sec)
        end_ts = _format_ass_timestamp(cue.end_sec)
        lines.append(
            f"Dialogue: 0,{start_ts},{end_ts},{style_name},,0,0,0,,{dialogue_text}"
        )

    return "\n".join(lines) + "\n"


def escape_ffmpeg_filter_path(path: str | Path) -> str:
    """Escape a filesystem path for use inside a single-quoted FFmpeg filter option.

    Handles Windows drive letters (``C:/...`` -> ``C\\:/...``), backslashes,
    single quotes (escaped across both FFmpeg filtergraph and option parsing
    passes), commas, semicolons, and brackets ``[`` ``]``.
    """
    normalized = str(path).replace("\\", "/")
    return (
        normalized.replace(":", r"\:")
        .replace("[", r"\[")
        .replace("]", r"\]")
        .replace(",", r"\,")
        .replace(";", r"\;")
        .replace("'", r"'\\\''")
    )


def build_ffmpeg_ass_filter(
    ass_path: str | Path,
    *,
    fonts_dir: str | Path | None = None,
) -> str:
    """Build a Windows-safe FFmpeg ``ass=`` filter string (preferred over ``subtitles=``).

    Example: ``ass='C\\:/path/sub.ass':fontsdir='C\\:/path/fonts'``
    """
    escaped_ass = escape_ffmpeg_filter_path(ass_path)
    if fonts_dir is not None:
        escaped_fonts = escape_ffmpeg_filter_path(fonts_dir)
        return f"ass='{escaped_ass}':fontsdir='{escaped_fonts}'"
    return f"ass='{escaped_ass}'"


def _resolve_css_font_stack(font_family: str | None) -> str:
    if not font_family or not font_family.strip():
        return ARABIC_FONT_STACK
    cleaned = font_family.strip().rstrip(",")
    if "Cairo" in cleaned or "Noto Sans Arabic" in cleaned:
        return cleaned
    return f"{cleaned}, {ARABIC_FONT_STACK}"


def _format_html_word_inner(word: str, *, is_rtl: bool) -> str:
    """HTML-escape a word token and isolate embedded LTR spans when inside RTL."""
    if not is_rtl or not _ASCII_ALNUM_RE.search(word):
        return html.escape(word, quote=True)
    out_parts: list[str] = []
    cursor = 0
    for match in _LTR_SPAN_RE.finditer(word):
        start, end = match.span()
        if start > cursor:
            out_parts.append(html.escape(word[cursor:start], quote=True))
        span_escaped = html.escape(match.group(0), quote=True)
        out_parts.append(f'{LRI}<bdi dir="ltr">{span_escaped}</bdi>{PDI}')
        cursor = end
    if cursor < len(word):
        out_parts.append(html.escape(word[cursor:], quote=True))
    return "".join(out_parts) if out_parts else html.escape(word, quote=True)


def _render_html_word_spans(
    line: str,
    *,
    is_rtl: bool,
    word_entries: list[dict[str, Any]] | None = None,
    start_word_index: int = 0,
) -> str:
    """Render a caption line into word-level HTML spans without breaking Arabic ligatures."""
    words = tokenize_caption_words(line)
    if not words:
        return ""
    spans: list[str] = []
    for offset, word in enumerate(words):
        idx = start_word_index + offset
        timing_attrs = ""
        if word_entries and offset < len(word_entries):
            t_start = float(
                word_entries[offset].get("t_start", word_entries[offset].get("start_sec", 0.0))
            )
            t_end = float(
                word_entries[offset].get("t_end", word_entries[offset].get("end_sec", t_start))
            )
            timing_attrs = f' data-start="{t_start:.3f}" data-end="{t_end:.3f}"'
        inner = _format_html_word_inner(word, is_rtl=is_rtl)
        spans.append(
            f'<span class="caption-word" data-word-index="{idx}"{timing_attrs}>{inner}</span>'
        )
    prefix = RLM if is_rtl else ""
    return prefix + " ".join(spans)


def format_caption_html(
    cues: list[CaptionCue],
    *,
    direction: Literal["auto", "ltr", "rtl"] = "auto",
    font_family: str | None = None,
    word_timings: dict[int, list[dict[str, Any]]] | None = None,
    standalone: bool = False,
) -> str:
    """Render captions as RTL-aware, HyperFrames-ready HTML/CSS with word-level spans.

    - Sets ``dir="rtl"`` / ``dir="ltr"`` and ``unicode-bidi: plaintext``.
    - Uses an Arabic-capable font fallback stack (Cairo, Noto Sans Arabic,
      IBM Plex Sans Arabic, Segoe UI, Tahoma, sans-serif).
    - Keeps Arabic words whole (word-level spans only, preserving cursive ligatures).
    """
    sorted_cues = sorted(cues, key=lambda c: (c.start_sec, c.end_sec))
    stack = _resolve_css_font_stack(font_family)
    safe_stack = html.escape(stack, quote=False)

    cue_blocks: list[str] = []
    for idx, cue in enumerate(sorted_cues):
        if not cue.enabled:
            continue
        cue_dir = detect_text_direction(cue.text) if direction == "auto" else direction
        is_rtl = cue_dir == "rtl"
        align = (
            "center"
            if cue.style.align == "center"
            else "right"
            if (is_rtl or cue.style.align == "right")
            else "left"
        )
        cue_words = word_timings.get(idx) if word_timings else None
        raw_lines = cue.text.splitlines() or [cue.text]
        line_html_parts: list[str] = []
        word_cursor = 0
        for raw_line in raw_lines:
            line_dir = (
                detect_text_direction(raw_line, default=cue_dir)
                if direction == "auto"
                else cue_dir
            )
            line_is_rtl = line_dir == "rtl"
            n_words = len(tokenize_caption_words(raw_line))
            line_entries = (
                cue_words[word_cursor : word_cursor + n_words] if cue_words else None
            )
            word_spans = _render_html_word_spans(
                raw_line,
                is_rtl=line_is_rtl,
                word_entries=line_entries,
                start_word_index=word_cursor,
            )
            word_cursor += n_words
            line_html_parts.append(
                f'    <div class="caption-line" dir="{line_dir}">{word_spans}</div>'
            )

        dur = max(0.01, cue.end_sec - cue.start_sec)
        block = (
            f'  <div class="caption-cue" data-cue-index="{idx}" '
            f'data-start="{cue.start_sec:.3f}" data-duration="{dur:.3f}" '
            f'dir="{cue_dir}" style="text-align: {align}; color: {html.escape(cue.style.color, quote=True)}; '
            f'background: {html.escape(cue.style.background, quote=True)}; '
            f'font-size: {cue.style.font_size:.1f}px;">\n'
            + "\n".join(line_html_parts)
            + "\n  </div>"
        )
        cue_blocks.append(block)

    style_block = (
        "<style>\n"
        ".closededit-captions {\n"
        f"  font-family: {safe_stack};\n"
        "  unicode-bidi: plaintext;\n"
        "  line-height: 1.35;\n"
        "}\n"
        ".closededit-captions .caption-cue {\n"
        "  display: inline-block;\n"
        "  padding: 12px 22px;\n"
        "  border-radius: 10px;\n"
        "  unicode-bidi: plaintext;\n"
        "}\n"
        ".closededit-captions .caption-line {\n"
        "  unicode-bidi: plaintext;\n"
        "}\n"
        ".closededit-captions .caption-word {\n"
        "  display: inline;\n"
        "  white-space: pre-wrap;\n"
        "}\n"
        "</style>"
    )
    overall_dir = (
        detect_text_direction("\n".join(c.text for c in sorted_cues if c.enabled))
        if direction == "auto"
        else direction
    )
    fragment = (
        f"{style_block}\n"
        f'<div class="closededit-captions" dir="{overall_dir}">\n'
        + "\n".join(cue_blocks)
        + "\n</div>"
    )
    if not standalone:
        return fragment
    lang = "ar" if overall_dir == "rtl" else "en"
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="{lang}" dir="{overall_dir}">\n'
        "<head>\n"
        '  <meta charset="UTF-8">\n'
        "  <title>ClosedEdit Captions</title>\n"
        "</head>\n"
        "<body>\n"
        f"{fragment}\n"
        "</body>\n"
        "</html>\n"
    )


def format_caption_svg(
    cue: CaptionCue,
    *,
    width: int = 1920,
    height: int = 1080,
    direction: Literal["auto", "ltr", "rtl"] = "auto",
    font_family: str | None = None,
) -> str:
    """Render one CaptionCue as a UTF-8 SVG fragment with RTL & BiDi metadata."""
    cue_dir = detect_text_direction(cue.text) if direction == "auto" else direction
    is_rtl = cue_dir == "rtl"
    stack = html.escape(_resolve_css_font_stack(font_family), quote=True)
    scale = height / 1080.0
    font_size = max(12.0, cue.style.font_size * scale)
    line_height = font_size * 1.35
    x_left = cue.style.x * width
    box_w = cue.style.width * width
    if cue.style.align == "center":
        anchor = "middle"
        text_x = x_left + box_w / 2.0
    elif is_rtl or cue.style.align == "right":
        anchor = "end"
        text_x = x_left + box_w - 24.0 * scale
    else:
        anchor = "start"
        text_x = x_left + 24.0 * scale
    base_y = cue.style.y * height + font_size

    raw_lines = cue.text.splitlines() or [cue.text]
    tspans: list[str] = []
    for i, raw_line in enumerate(raw_lines):
        line_dir = (
            detect_text_direction(raw_line, default=cue_dir)
            if direction == "auto"
            else cue_dir
        )
        bidi_line = format_bidi_line(raw_line, direction=line_dir)
        escaped_line = html.escape(bidi_line, quote=False)
        dy_attr = f' dy="{line_height:.1f}"' if i > 0 else ""
        tspans.append(
            f'    <tspan x="{text_x:.1f}"{dy_attr} direction="{line_dir}" '
            f'unicode-bidi="plaintext">{escaped_line}</tspan>'
        )

    lang = "ar" if is_rtl else "en"
    color = html.escape(cue.style.color, quote=True)
    stroke_color = html.escape(cue.style.stroke_color, quote=True)
    stroke_w = max(0.0, cue.style.stroke_width * scale)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{int(width)}" height="{int(height)}" '
        f'viewBox="0 0 {int(width)} {int(height)}" xml:lang="{lang}" direction="{cue_dir}">\n'
        f'  <text x="{text_x:.1f}" y="{base_y:.1f}" dir="{cue_dir}" direction="{cue_dir}" '
        f'unicode-bidi="plaintext" text-anchor="{anchor}" '
        f'font-family="{stack}" font-size="{font_size:.1f}" font-weight="700" '
        f'fill="{color}" stroke="{stroke_color}" stroke-width="{stroke_w:.1f}" '
        f'paint-order="stroke fill">\n'
        + "\n".join(tspans)
        + "\n  </text>\n"
        "</svg>\n"
    )


def from_transcript(words, *, position_sec=0, in_sec=0, out_sec=float("inf")) -> list[dict]:
    phrases, phrase = [], []
    for word in words:
        if word.t_end <= in_sec or word.t_start >= out_sec:
            continue
        if phrase and (len(phrase) >= 7 or word.t_start - phrase[-1].t_end > 0.5):
            phrases.append(phrase)
            phrase = []
        phrase.append(word)
    if phrase:
        phrases.append(phrase)
    return [
        {
            "kind": "caption",
            "object_id": "caption-" + uuid.uuid4().hex,
            "data": CaptionCue(
                text=" ".join(w.word.strip() for w in phrase),
                start_sec=position_sec + max(in_sec, phrase[0].t_start) - in_sec,
                end_sec=position_sec + min(out_sec, phrase[-1].t_end) - in_sec,
            ).model_dump(mode="json"),
        }
        for phrase in phrases
    ]


def store_font(root: Path, content: bytes) -> str:
    if not 1 <= len(content) <= 8 * 1024 * 1024:
        raise ValueError("Font must be at most 8 MiB")
    try:
        ImageFont.truetype(io.BytesIO(content), 24).getmask("OpenEdit")
    except OSError as error:
        raise ValueError("Choose a valid TTF, OTF, WOFF or WOFF2 font") from error
    identity = hashlib.sha256(content).hexdigest()
    folder = root / ".open_edit/fonts"
    folder.mkdir(parents=True, exist_ok=True)
    handle, pending = tempfile.mkstemp(dir=folder)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
        os.replace(pending, folder / f"{identity}.font")
    finally:
        Path(pending).unlink(missing_ok=True)
    return identity


__all__ = [
    "ARABIC_ASS_FONT_DEFAULT",
    "ARABIC_FONT_STACK",
    "ARABIC_PUNCTUATION",
    "FSI",
    "LATIN_ASS_FONT_DEFAULT",
    "LRI",
    "LRM",
    "PDI",
    "RLI",
    "RLM",
    "build_ffmpeg_ass_filter",
    "contains_arabic",
    "contains_rtl",
    "detect_text_direction",
    "escape_ffmpeg_filter_path",
    "format_ass",
    "format_bidi_line",
    "format_bidi_text",
    "format_caption_html",
    "format_caption_svg",
    "format_srt",
    "from_transcript",
    "is_mixed_bidi",
    "parse_srt",
    "store_font",
    "tokenize_caption_words",
]

