# ClosedEdit / Open Edit Skills & Director Playbooks

Markdown skills and end-to-end Director Playbooks for **any** LLM brain driving
ClosedEdit (built-in BYO-Brain agent, MCP hosts such as Cursor / Claude /
OpenCode, or custom harnesses). Prefer these files over exploring `open_edit/**`
source.

> **Packaging & sync note:** `open_edit/harness_skills/` is the canonical
> package-bundled built-in directory (shipped automatically in wheels via
> `packages = ["open_edit"]`). Repo-root `skills/` mirrors those built-in files
> byte-for-byte for external tools and is checked for parity by tests.
> Users can add or override playbooks locally in `~/.closededit/skills/`
> (supporting `<name>.md` and `<name>/SKILL.md`, or `CLOSEDEDIT_SKILLS_DIR`)
> without touching repository files.

## Director Playbooks (End-to-End Workflows)

| Playbook | File | Aspect Ratios | Visual QC |
|---|---|---|---|
| **Reels Retention Cut** | [`reels-retention-cut.md`](reels-retention-cut.md) | `9:16`, `4:5` | Required |
| **Motion Explainer** | [`motion-explainer.md`](motion-explainer.md) | `16:9`, `9:16`, `1:1` | Required |
| **Brand Graphic Pack** | [`brand-graphic-pack.md`](brand-graphic-pack.md) | `16:9`, `9:16`, `1:1`, `4:5` | Required |

## Core Reference Skills

| Skill | File | When to load |
|---|---|---|
| **MCP playbook** | [`open-edit-mcp.md`](open-edit-mcp.md) | Every editing / render session |
| MCP reference | [`open-edit-mcp-reference.md`](open-edit-mcp-reference.md) | Timeline IR / `run_script` details |
| Edit planning | [`edit-planning.md`](edit-planning.md) | General cut & transcript craft |
| Asset catalog & effects | [`asset_catalog_guide.md`](asset_catalog_guide.md) | Stock media & structured effects |
| Tool surface (long) | [`tool_surface.md`](tool_surface.md) | Complete 4-pillar reference |
| Style memory | [`style-memory.md`](style-memory.md) | Capturing and reusing user taste |
| Review notes | [`review-notes.md`](review-notes.md) | Acting on timeline review notes |
| Native HyperFrames route | [`hyperframes_native.md`](hyperframes_native.md) | HTML/CSS/JS motion graphics |
| Legacy Remotion migration | [`remotion_motion.md`](remotion_motion.md) | Porting existing Remotion comps |
| Free-form / effects | [`freeform_and_effects.md`](freeform_and_effects.md) | `RawMltXmlOp` / `FreeFormCodeOp` |
| QC standards | [`qc-standards.md`](qc-standards.md) | Deterministic gate & visual review |

## How hosts & users load them

1. **Unified Registry (Python):** `open_edit.skills.list_skills()`,
   `open_edit.skills.get_skill("reels-retention-cut")`, or
   `open_edit.mcp.skills.load_skill("reels-retention-cut")`.
2. **CLI inspection:** `closed_edit skills list` /
   `closed_edit skills show <name>`.
3. **User Playbooks (OpenClaw-style):** drop `<name>.md` or
   `<name>/SKILL.md` (with optional YAML frontmatter) into
   `~/.closededit/skills/` (override via `CLOSEDEDIT_SKILLS_DIR`). Same-named
   user skills cleanly override built-ins.
4. **MCP resources & prompts:** `open-edit://skills/<name>` and MCP prompts
   surface built-in skills, Director Playbooks, and user skills automatically.

## Not agent skills

Python modules under `open_edit/agent/skills/` (e.g. `silence_cutter.py`) are
**runtime libraries** called by tools — not docs for the LLM. Do not read them
to discover the tool API; use the MCP tools + this registry instead.
