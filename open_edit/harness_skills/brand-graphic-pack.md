---
name: brand-graphic-pack
description: Canva-style cohesive brand asset generation — ground typography, colors, and safe layouts in the open_edit/style profile and pinned tokens, generate matched thumbnails, lower-thirds, stat callouts, and social cards, visually verify rendered frames, and export.
category: playbook
triggers:
  - brand pack
  - graphic pack
  - thumbnail
  - lower third
  - stat callout
  - social card
  - canva style
required_tools:
  - query_project
  - edit_project
  - trigger_render
  - get_render_job
  - cancel_render_job
qc_required: true
aspect_ratios:
  - "16:9"
  - "9:16"
  - "1:1"
  - "4:5"
---

# Director Playbook: Brand Graphic Pack (Cohesive Multi-Asset Suite)

Produce a visually unified set of branded graphics (thumbnails, lower-thirds, stat callouts, and social promo cards) anchored in the user's persistent `open_edit/style/` profile so every deliverable shares the same palette, typography, spacing, and tone.

## Step 1: Ground in Style Profile & Brand Tokens
1. Read existing style memory and project context before designing anything:
   - `query_project` with `query="get_style_profile"` for `params={"op_type": "AddEffect"}` (visual treatment/color), `params={"op_type": "AddClip"}` (pacing/pins), and `params={"op_type": "AddTransition"}` (motion/transitions).
   - `query_project` with `query="get_editing_context"` and `query="get_graphics_view"` (`params={"include_source": true}`) to inspect existing graphics documents, locks, and user marks.
   - `query_project` with `query="list_assets"` to locate brand logos, background clips, or hero stills already in the project CAS.
2. Extract or establish the brand token kit:
   - Honor any `pinned` keys and confirmed `hints` returned by `get_style_profile` (e.g., `brand.primary_color`, `brand.accent_color`, `brand.font_family`, `aspect_ratio`).
   - If the user provides new explicit brand rules in this session (colors, fonts, corner radius, aspect ratio), persist confirmed preferences with `edit_project` (`operation="capture_style_hint"`, `params={"category": "visual_treatment", "hint": "...", "key": "...", "value": "...", "confirmed": true}`) or hard pins via `operation="set_pinned_value"`. Never fabricate a brand identity when tokens are already pinned.

## Step 2: Gather & Match Supporting Media
1. If hero photography, textures, or icons are needed, check existing project media (`list_assets`) first, then query licensed stock via `query_project` (`query="search_assets"`) and bring chosen items into the project with `edit_project` (`operation="import_asset"` or `operation="ingest_local"` for local brand files).
2. When graphics overlay live footage, harmonize footage tone first via `edit_project` (`operation="auto_color_grade"`, `params={"preset": "subtle"}` or `"neutral_punch"`).

## Step 3: Build the Cohesive Asset Suite
Keep one shared token dictionary (`primary`, `surface`, `accent`, `text`, `font`, `radius`) across every asset in the pack:
1. **Editable Studio Graphics (Thumbnails, Social Cards, Reusable Templates)**:
   - Use `edit_project` (`operation="rewrite_graphics_source"` or `operation="apply_graphics_edits"` with `expected_revision`) to author clean, unlocked editable layers with stable IDs (`index.tsx:title`, `index.tsx:badge`, `index.tsx:stat`).
   - Preview each composition with `trigger_render` (`mode="graphics"`, `expected_revision=<rev>`, `graphics={"source": "<jsx>", "duration_sec": <dur>, "fps": 30}`), poll `get_render_job`, and commit verified outputs with `edit_project` (`operation="commit_graphics"`).
2. **Native HyperFrames Overlays (Lower-Thirds, Stat Callouts, Animated Cards)**:
   - Pass the shared brand tokens and copy through JSON `variables` in `edit_project` (`operation="add_hyperframes_overlay"`, `params={"template_path": "<project-relative-html>", "position_sec": <t>, "duration_sec": <dur>, "variables": {"title": "...", "subtitle": "...", "metric": "...", "brand": {...}}}`).
   - Keep layouts crisp across deliverables:
     - **Thumbnail (16:9 / 1920x1080)**: max 3-5 bold words, high figure-ground contrast, legible at small mobile preview sizes.
     - **Lower-Third (16:9 or 9:16)**: compact bottom-left/safe-zone bar, 3-5s hold, ease-out entrance and clean exit.
     - **Stat Callout**: oversized focal numeral + concise label, single accent highlight color.
     - **Social Card (1:1 / 4:5 / 9:16)**: generous padding (`>= 8%` safe margin), balanced hierarchy, optional logo lockup.
3. Batch related timeline/layer commits with `edit_project` (`operation="apply_studio_changes"`, `params={"expected_revision": <rev>, "changes": [...], "ops": [...], "label": "Brand graphic pack"}`) so the entire update is atomic and undoable.

## Step 4: Mandatory Frame Visual Verification
Every visual asset must be inspected before final export:
1. Render review artifacts (`trigger_render` with `mode="graphics"`, `mode="overlay"`, or `mode="proxy"`) and poll `get_render_job` (`include_details=true`). Cancel stale jobs via `cancel_render_job`.
2. Confirm deterministic `qc_report.passed` (no black frames, no broken streams, valid duration).
3. Inspect rendered frames:
   - Vision brains inspect the sampled verification frames and call `query_project` (`query="inspect_media"` / `query="get_timeline_view"`) across each asset's timestamp to check text clipping, contrast ratio, logo/safe-margin alignment, and token consistency across the pack.
   - Text-only brains report deterministic QC status and layer geometry from `get_graphics_view` / `get_studio` without claiming visual inspection.
4. Fix any layout, wrapping, or contrast issue with `apply_graphics_edits` / `apply_studio_changes` and re-verify before export.

## Step 5: Export Deliverables
1. Export each target aspect ratio via `trigger_render` (`mode="final"`, `profile="1080p30"`, `quality="high"`, and target `scale` such as `"1920x1080"`, `"1080x1920"`, `"1080x1080"`, or `"1080x1350"`).
2. Poll `get_render_job` until `status="succeeded"` with passing `qc_report`, then summarize the exported asset paths, brand tokens applied, and QC result.
