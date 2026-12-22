---
name: reels-retention-cut
description: End-to-end 9:16 vertical retention edit — isolate the strongest 30-60s hook from packed transcript, strip dead air and fillers, reframe/track subject for vertical, add captions plus SFX/music, and pass mandatory visual and waveform QC before final export.
category: playbook
triggers:
  - reel
  - shorts
  - tiktok
  - vertical cut
  - retention edit
  - 9:16 clip
required_tools:
  - query_project
  - edit_project
  - run_script
  - trigger_render
  - get_render_job
  - cancel_render_job
qc_required: true
aspect_ratios:
  - "9:16"
  - "4:5"
---

# Director Playbook: Reels Retention Cut (9:16 / 4:5)

Turn raw talking-head, podcast, or vlog footage into a tight 30-60s vertical retention edit with zero dead air, subject-centered framing, punchy captions, synced audio polish, and verified QC.

## Step 1: Inspect Media, Style & Narrative Signals
1. Discover assets and revisions:
   - `query_project` with `query="list_assets"` (never guess `asset_hash` or CAS paths).
   - `query_project` with `query="get_editing_context"` to capture `graph_revision`, selection, and user marks.
   - `query_project` with `query="get_style_profile"` (`params={"op_type": "AddClip"}`) and `query="get_pending_notes"` to honor pinned aspect ratio, pacing, and review notes.
2. Read the spoken content before touching the timeline:
   - `query_project` with `query="get_transcript_packed"` (`params={"asset_hash": "<hash>"}`).
   - `query_project` with `query="get_silence_gaps"` (`params={"asset_hash": "<hash>"}`) to inspect silence tiers and filler spans (`uh`, `um`).
   - `query_project` with `query="analyze_narrative"` (`params={"asset_hash": "<hash>"}`) to score candidate hook segments and sense boundaries.
   - If a tool returns `status="retry"`, background transcription is still finishing; wait briefly and retry rather than hand-rolling silence detection.

## Step 2: Isolate the Strongest 30-60s Hook & Cut Dead Air
1. Select the highest-impact opening 3-5 seconds (curiosity gap, bold claim, or payoff tease) followed by a tight 30-60s arc.
2. Place the selected range(s) with `edit_project` (`operation="add_clip"`, `params={"asset_hash": "<hash>", "track_id": "v1", "position_sec": 0, "in_point_sec": <start>, "out_point_sec": <end>}`) or adjust boundaries with `operation="trim_clip"`.
3. Generate policy-filtered silence and filler cut candidates:
   - `edit_project` with `generate="silence_cuts"` (`generate_params={"asset_hash": "<hash>", "include_fillers": true}`).
   - Commit the kept ranges with `edit_project` (`operation="apply_silence_gaps"`, `params={"clip_id": "<clip_id>", "gaps": [...], "snap_to_words": true, "padding_ms": 60}`).
   - Keep natural breaths (`>= 150ms` caution, default `keep_breath_ms=600`, `min_segment_s=2.0`) so speech never sounds clipped mid-word.

## Step 3: Frame & Track for 9:16 Vertical Delivery
1. Pin target vertical preference only when confirmed by the user (`edit_project` `operation="set_pinned_value"`).
2. Inspect speaker position on key timestamps:
   - Vision brains: call `query_project` (`query="inspect_media"`, `params={"asset_hash": "<hash>", "start_sec": <t0>, "end_sec": <t1>, "frames": 4}`).
   - Text-only brains: rely on source dimensions from `list_assets` and any region marks from `get_editing_context`; do not claim to have inspected frames visually.
3. For moving subjects inside a wider frame, track the selected region with:
   - `edit_project` (`operation="start_tracking"`, `params={"expected_revision": <rev>, "clip_id": "<clip_id>", "region": {...}, "direction": "both", "target_mode": "foreground"}`), poll `query_project` (`query="get_tracking_job"`), then commit with `edit_project` (`operation="apply_tracking_job"`). Fine-tune with `operation="edit_object_track"` if any frames are lost.
4. When reframing 16:9 footage to 9:16 crop/zoom trajectories that the structured effect catalog cannot express, emit a `RawMltXmlOp` (`kind="raw_mlt_xml"`, `xml=...`, `description=...`) via `edit_project` (`operation="apply_generated_ops"`) or `run_script` (using `IR.raw_mlt_xml`), and immediately dry-run via `trigger_render(mode="proxy")` to catch MLT syntax issues early.

## Step 4: Add Captions, Visual Polish & Synced Audio
1. **Captions / Hook Title**:
   - Add animated caption or hook title overlays using `edit_project` (`operation="add_hyperframes_overlay"`, `params={"template_path": "<project-relative-html>", "position_sec": <t>, "duration_sec": <dur>, "variables": {...}}`), or emit `SetCaptionOp` (`kind="set_caption"`) / `AddHtmlOverlayOp` (`kind="add_html_overlay"`) via `edit_project` (`operation="apply_generated_ops"`).
   - Keep captions inside the 9:16 safe zone (avoid the bottom 20% and right edge where social UI overlays sit).
2. **Color Balance**:
   - Run `edit_project` (`operation="auto_color_grade"`, `params={"preset": "auto"}`) for bounded, undoable contrast/gamma/saturation matching.
3. **SFX & Music Bed**:
   - Check stock first with `query_project` (`query="search_assets"`) and import with `edit_project` (`operation="import_asset"`).
   - Otherwise generate synced audio accents and beds via `edit_project` (`generate="sfx"`, `generate="music"`) and commit returned ops via `edit_project` (`operation="apply_generated_ops"`).
   - Balance vocal clarity with `edit_project` (`operation="set_audio_gain"`) and commit a `NormalizeAudioOp` (`kind="normalize_audio"`, `target_dbfs=-16.0`) via `apply_generated_ops` when leveling dialogue.

## Step 5: Mandatory Visual & Waveform QC Loop
Never ship `mode="final"` without verifying the cut first:
1. Render a fast review artifact (use `mode="overlay"` when HTML overlays are present, otherwise `mode="proxy"`):
   - `trigger_render` with `mode="overlay"` or `mode="proxy"`, `scale="1080x1920"` (or default review preview), polling `get_render_job` (`include_details=true`) until `status="succeeded"`. Cancel stale jobs with `cancel_render_job` if you edit again.
2. Check the deterministic `qc_report` returned on the render job:
   - Confirm `qc_report.passed` is `true` and inspect `qc_report.complete` plus `streams`, `duration`, `audio_sync`, `black_frames`, and `frozen_frames`.
3. Inspect visual and waveform alignment:
   - Call `query_project` (`query="get_timeline_view"`, `params={"path": "<rendered_mp4_path>", "start_sec": 0, "end_sec": <dur>}`) to audit waveform continuity, silence gaps, and filmstrip framing.
   - Vision brains inspect sampled frames from `trigger_render` verification and `inspect_media` for caption clipping, bad crops, or overlay timing errors.
4. **Self-Fix Loop**: If any QC check or visual frame fails, fix only the offending op (`trim_clip`, `set_audio_gain`, `apply_studio_changes`, or updated overlay/crop op) and re-run Step 5 before exporting.

## Step 6: Final 9:16 Delivery Render
Once QC passes, run:
- `trigger_render` with `mode="final"`, `profile="1080p30"` (or `"1080p60"`), `scale="1080x1920"`, `quality="high"`, and poll `get_render_job` until `status="succeeded"` with passing `qc_report`.
- Report final duration, file path, applied edits, and QC verdict concisely.
