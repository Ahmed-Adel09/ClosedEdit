"""Tests for Arabic RTL / bilingual captions, ASS/HTML/SVG emitters, and Windows FFmpeg escaping."""
from __future__ import annotations

import re
import shutil
import subprocess

import pytest

from open_edit.ir.captions import CaptionCue, CaptionStyle
from open_edit.kernel.captions import (
    ARABIC_FONT_STACK,
    LRI,
    PDI,
    RLM,
    build_ffmpeg_ass_filter,
    contains_arabic,
    contains_rtl,
    detect_text_direction,
    escape_ffmpeg_filter_path,
    format_ass,
    format_bidi_line,
    format_bidi_text,
    format_caption_html,
    format_caption_svg,
    format_srt,
    parse_srt,
    tokenize_caption_words,
)


def test_rtl_and_arabic_detection_handles_mono_and_bilingual_lines():
    assert contains_arabic("مرحبا بالعالم")
    assert contains_rtl("مرحبا بالعالم")
    assert not contains_arabic("Hello world 123")
    assert not contains_rtl("Hello world 123")

    assert detect_text_direction("مرحبا بكم في الاستوديو") == "rtl"
    assert detect_text_direction("استخدم ClosedEdit v1.4 لتحرير الفيديو؟") == "rtl"
    # Arabic sentence opening with an English acronym/brand still resolves RTL.
    assert detect_text_direction("AI أداة تحرير الفيديو في 2026") == "rtl"
    assert detect_text_direction("Hello world from ClosedEdit") == "ltr"
    assert detect_text_direction("Say مرحبا to everyone today") == "ltr"
    assert detect_text_direction("2026 - 100%", default="ltr") == "ltr"
    assert detect_text_direction("2026 - 100%", default="rtl") == "rtl"


def test_bidi_isolation_prepends_rlm_wraps_ltr_and_preserves_arabic_punctuation():
    line = "هل جربت ClosedEdit v1.4.0 لتحرير 4K 60fps، ثم التصدير؛ رائع؟"
    formatted = format_bidi_line(line)

    assert formatted.startswith(RLM)
    assert f"{LRI}ClosedEdit v1.4.0{PDI}" in formatted
    assert f"{LRI}4K 60fps{PDI}" in formatted
    # Arabic punctuation must remain verbatim and outside LRI/PDI wrappers.
    for mark in ("؟", "،", "؛"):
        assert mark in formatted
    assert f"60fps{PDI}،" in formatted

    # Idempotency: re-applying does not double-wrap controls.
    assert format_bidi_line(formatted) == formatted
    # Pure LTR lines are untouched.
    assert format_bidi_line("Pure English caption!") == "Pure English caption!"


def test_bidi_text_handles_multiline_bilingual_subtitles():
    text = "مرحبا بكم في ClosedEdit\nFast AI video studio"
    out = format_bidi_text(text)
    lines = out.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith(RLM)
    assert f"{LRI}ClosedEdit{PDI}" in lines[0]
    assert lines[1] == "Fast AI video studio"


def test_format_srt_backward_compatible_by_default_and_optional_bidi_flag():
    cue = CaptionCue(
        text="استخدم ClosedEdit 2.0، سريع جداً؟",
        start_sec=0.5,
        end_sec=2.5,
    )
    plain_srt = format_srt([cue])
    assert RLM not in plain_srt
    assert LRI not in plain_srt
    assert PDI not in plain_srt
    assert "استخدم ClosedEdit 2.0، سريع جداً؟" in plain_srt
    # Round-trips cleanly through parse_srt.
    parsed = parse_srt(plain_srt)
    assert parsed[0]["data"]["text"] == cue.text

    isolated_srt = format_srt([cue], bidi_isolate=True)
    assert RLM in isolated_srt
    assert f"{LRI}ClosedEdit 2.0{PDI}" in isolated_srt
    assert "،" in isolated_srt and "؟" in isolated_srt


def test_tokenize_caption_words_never_splits_arabic_ligatures_per_character():
    arabic = "لا تتوقف عن الإبداع، جرّب ClosedEdit اليوم؟"
    words = tokenize_caption_words(arabic)
    assert words == ["لا", "تتوقف", "عن", "الإبداع،", "جرّب", "ClosedEdit", "اليوم؟"]
    # Every Arabic word stays whole (no single-letter character splitting).
    assert "لا" in words
    assert "الإبداع،" in words


def test_format_ass_uses_encoding_minus_one_bidi_controls_and_discrete_rtl_highlights():
    ar_cue = CaptionCue(
        text="لا تضيع وقتك مع المونتاج اليدوي، جرب ClosedEdit؟",
        start_sec=1.0,
        end_sec=4.0,
        style=CaptionStyle(align="right", font_size=54),
    )
    en_cue = CaptionCue(
        text="Fast kinetic captions",
        start_sec=4.5,
        end_sec=6.5,
        style=CaptionStyle(align="center", font_size=54),
    )

    ass = format_ass([ar_cue, en_cue], highlight_mode="sweep")
    assert "[V4+ Styles]" in ass
    style_lines = [line for line in ass.splitlines() if line.startswith("Style:")]
    assert len(style_lines) == 2
    for style_line in style_lines:
        # Last column in ASS V4+ Style is Encoding; must be -1 for libass/HarfBuzz.
        assert style_line.endswith(",-1"), style_line

    dialogues = [line for line in ass.splitlines() if line.startswith("Dialogue:")]
    assert len(dialogues) == 2
    ar_line, en_line = dialogues

    assert ",DefaultRTL," in ar_line
    assert RLM in ar_line
    assert f"{LRI}ClosedEdit{PDI}" in ar_line
    assert "،" in ar_line and "؟" in ar_line
    # CRITICAL Adjustment #2: RTL/Arabic must NEVER use sweeping \kf (always discrete \k).
    assert r"{\k" in ar_line
    assert r"{\kf" not in ar_line
    # Every Arabic word stays completely intact with no override tag injected mid-word.
    for whole_word in ("لا", "تضيع", "وقتك", "اليدوي،", "جرب"):
        assert whole_word in ar_line

    # LTR cue with highlight_mode="sweep" is allowed to use \kf.
    assert ",Default," in en_line
    assert r"{\kf" in en_line


def test_format_caption_html_and_svg_emit_rtl_plaintext_font_stack_and_word_spans():
    cue = CaptionCue(
        text="مرحبا بك في ClosedEdit؛ تجربة <رائعة>؟",
        start_sec=0.0,
        end_sec=3.0,
        style=CaptionStyle(align="left"),
    )
    html_out = format_caption_html([cue], standalone=True)
    assert 'dir="rtl"' in html_out
    assert "unicode-bidi: plaintext" in html_out
    assert "text-align: right" in html_out
    for font in ("Cairo", "Noto Sans Arabic", "IBM Plex Sans Arabic", "Segoe UI", "Tahoma"):
        assert font in html_out
    assert ARABIC_FONT_STACK.split(",")[0] in html_out
    # HTML escaping prevents injection while keeping Arabic words whole.
    assert "&lt;رائعة&gt;؟" in html_out
    assert "<رائعة>" not in html_out
    # Strictly word-level spans (6 words), never character-by-character.
    word_spans = re.findall(r'class="caption-word"', html_out)
    assert len(word_spans) == len(tokenize_caption_words(cue.text))
    assert f'{LRI}<bdi dir="ltr">ClosedEdit</bdi>{PDI}' in html_out

    svg_out = format_caption_svg(cue, width=1080, height=1920)
    assert 'direction="rtl"' in svg_out
    assert 'unicode-bidi="plaintext"' in svg_out
    assert 'text-anchor="end"' in svg_out
    assert "Cairo" in svg_out
    assert "&lt;رائعة&gt;؟" in svg_out


def test_escape_ffmpeg_filter_path_handles_realistic_windows_path():
    win_path = r"C:\Users\Editor\My [Clip], Take 1; it's final\sub [ar]'s.ass"
    fonts_dir = r"D:\Brand Fonts\Arabic [Cairo], v2; user's"

    escaped = escape_ffmpeg_filter_path(win_path)
    assert "\\" not in escaped.replace(r"\:", "").replace(r"\[", "").replace(r"\]", "").replace(r"\,", "").replace(r"\;", "").replace(r"'\\\''", "")
    assert escaped.startswith(r"C\:/Users/Editor/")
    assert r"\[Clip\]" in escaped
    assert r"\, Take 1\; it'\\\''s final" in escaped
    assert r"sub \[ar\]'\\\''s.ass" in escaped

    vf = build_ffmpeg_ass_filter(win_path, fonts_dir=fonts_dir)
    assert vf.startswith("ass='")
    assert "subtitles=" not in vf
    assert ":fontsdir='D\\:/Brand Fonts/Arabic \\[Cairo\\]\\, v2\\; user'\\\\\\''s'" in vf


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_ffmpeg_ass_filter_runs_cleanly_on_windows_special_chars_and_arabic(tmp_path):
    """End-to-end FFmpeg + libass verification with spaces, brackets, comma, semicolon, and apostrophe."""
    fonts_dir = tmp_path / "fonts [ar], pack; it's"
    fonts_dir.mkdir()
    ass_file = fonts_dir / "reel [1], hook; editor's.ass"
    cue = CaptionCue(
        text="مرحبا بكم في ClosedEdit 2.0، جاهز للمونتاج؟",
        start_sec=0.0,
        end_sec=0.5,
    )
    ass_file.write_text(format_ass([cue], highlight_mode="word"), encoding="utf-8")

    vf = build_ffmpeg_ass_filter(ass_file, fonts_dir=fonts_dir)
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x90:r=10:d=0.3",
            "-vf",
            vf,
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        shell=False,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, f"ffmpeg failed with vf={vf!r}: {proc.stderr}"
