---
name: motion-explainer
description: Code-driven kinetic motion explainer workflow — storyboard beats and timing, author seek-safe HyperFrames or studio graphics segments (with legacy Remotion compatibility only when migrating), layer synced SFX and music, and pass mandatory frame-by-frame visual QC before final export.
category: playbook
triggers:
  - motion graphics
  - explainer
  - kinetic typography
  - animated video
  - code motion
  - hyperframes
required_tools:
  - query_project
  - edit_project
  - run_script
  - trigger_render
  - get_render_job
  - cancel_render_job
qc_required: true
aspect_ratios:
  - "16:9"
  - "9:16"
  - "1:1"
---

# Director Playbook: Motion Explainer (Code-Driven Kinetic Edit)

Build a rhythm-locked motion explainer combining voiceover/narration, code-authored kinetic graphics (HyperFrames HTML/CSS/JS or editable studio graphics), synced SFX accents, and mandatory visual verification.

## Step 1: Storyboard Beats & Inspect Project State
1. Read current state and user constraints:
   - `query_project` with `query="get_editing_context"` (captures `graph_revision`, selected clips, region marks, and instructions).
   - `query_project` with `query="list_assets"` and `query="get_graphics_view"` (`params={"include_source": false}`).
   - `query_project` with `query="get_style_profile"` (`params={"op_type": "AddEffect"}`) to inherit typography, color, pacing, and transition preferences.
   - Use `query_project` (`query="describe"`, `params={"name": "<op_or_query>"}`) whenever you need exact parameter shapes.
2. If narration or voiceover exists, anchor beats to spoken timestamps:
   - `query_project` with `query="get_transcript_packed"` and `query="analyze_narrative"`.
   - Drop timeline beat markers at each visual transition using `edit_project` (`operation="add_marker"`, `params={"timestamp_sec": <t>, "label": "<beat_name>"}`).
3. Plan beat structure explicitly before authoring code:
   - Keep each visual beat 2-5 seconds with clear hierarchy (1 focal headline or metric per beat), ease-out-cubic entrances, and at least 1.0s readability hold on key frames.

## Step 2: Author Kinetic Visual Segments
Prefer native seek-safe engines over legacy paths:
1. **Editable Studio Graphics (primary for editable text/shapes/animation)**:
   - Inspect existing source with `query_project` (`query="get_graphics_view"`, `params={"include_source": true}`).
   - Update properties cleanly via `edit_project` (`operation="apply_graphics_edits"`, `params={"expected_revision": <rev>, "document_id": "<doc_id>", "edits": [...], "label": "<summary>"}`) or prepare a source draft via `operation="rewrite_graphics_source"`.
   - Render a checked graphics artifact with `trigger_render` (`mode="graphics"`, `expected_revision=<rev>`, `graphics={"source": "<jsx>", "duration_sec": <dur>, "fps": 30}`), poll `get_render_job`, verify visually, then publish onto the timeline with `edit_project` (`operation="commit_graphics"`, `params={"job_id": "<job_id>", "expected_revision": <rev>, "track_id": "v1", "position_sec": <t>}`).
2. **Native HyperFrames HTML/CSS/JS Overlays (for rich motion titles, charts, callouts)**:
   - Follow `hyperframes_native` (`data-composition-id`, `data-start`, `data-duration`, `data-width`, `data-height`, `data-fps`, seekable `window.__timelines` — never wall-clock `setInterval` animation).
   - Attach to the timeline with `edit_project` (`operation="add_hyperframes_overlay"`, `params={"template_path": "<project-relative-html>", "position_sec": <t>, "duration_sec": <dur>, "variables": {...}}`).
3. **Fallback / Legacy Paths**:
   - For quick templated visual clips, use `edit_project` (`generate="visual"`) and commit returned ops via `operation="apply_generated_ops"`.
   - Only use `generate="init_remotion"`, `generate="write_remotion"`, and `generate="remotion"` when the user explicitly requests Remotion or is migrating an existing Remotion project.
4. Combine related timeline ops (`AddClipOp`, `AddTransitionOp`, `AddEffectOp`, `AddHtmlOverlayOp`) atomically via `edit_project` (`operation="apply_studio_changes"` or `operation="apply_generated_ops"`) so Undo/Redo remains clean. Use `run_script` only when structured ops cannot express the edit (e.g. `RawMltXmlOp` camera zoom/pan).

## Step 3: Layer Synced SFX & Music
1. Check stock audio first: `query_project` (`query="search_assets"`) + `edit_project` (`operation="import_asset"`).
2. Generate beat-synced hits (whooshes on entrances, ticks on stat reveals, risers before payoff) and background bed:
   - `edit_project` with `generate="sfx"` and `generate="music"`.
   - Commit the returned `AddEffectOp` / `AddClipOp` entries via `edit_project` (`operation="apply_generated_ops"`).
3. Keep voiceover intelligible over music using `edit_project` (`operation="set_audio_gain"`) and `NormalizeAudioOp` (`kind="normalize_audio"` via `apply_generated_ops`).

## Step 4: Mandatory Frame Visual Verification & Self-Fix Loop
Code-authored graphics frequently suffer from text overflow, overlap, off-canvas alignment, or frozen frames unless visually verified:
1. For fast beat-level iteration, render dirty ranges with `trigger_render` (`mode="preview-chunks"`, `ranges=[{"start_sec": <t0>, "end_sec": <t1>}]`), polling `get_render_job` and canceling superseded jobs with `cancel_render_job`.
2. Render a full review cut: `trigger_render` with `mode="overlay"` (when HTML overlays are used) or `mode="proxy"`, polling `get_render_job` (`include_details=true`).
3. Verify both deterministic QC and visual frames:
   - Inspect `qc_report` (`passed`, `complete`, `streams`, `duration`, `audio_sync`, `black_frames`, `frozen_frames`). Frozen frames (`>= 1.0s` static) indicate a stalled animation or missing keyframe.
   - Vision brains inspect verification frames and call `query_project` (`query="inspect_media"` / `query="get_timeline_view"`) at beat transitions and title holds to verify contrast, legibility, safe margins, and timing sync.
   - Text-only brains report deterministic `qc_report` results and ask the user to confirm visual polish rather than claiming visual inspection.
4. **Self-Fix Loop**: For every visual or QC defect, patch only the offending layer/clip (`apply_graphics_edits`, `rewrite_graphics_source`, `apply_studio_changes`, `trim_clip`) and re-verify before final export.

## Step 5: Final Export
1. Run `trigger_render` with `mode="final"`, `profile="1080p30"` (or `"1080p60"` for crisp motion), optional `scale` (`"1920x1080"`, `"1080x1920"`, or `"1080x1080"`), and `quality="high"`.
2. Poll `get_render_job` until `status="succeeded"` and confirm `qc_report.passed` is `true` before reporting the output path and beat summary.
