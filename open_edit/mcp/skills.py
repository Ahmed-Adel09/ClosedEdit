"""Load harness-facing skill markdown for MCP and other agent hosts.

Delegates discovery and frontmatter parsing to :mod:`open_edit.skills` so
both MCP hosts and the built-in agent share one unified registry covering:
- built-in packaged skills in ``open_edit/harness_skills/`` (or ``OPEN_EDIT_SKILLS_DIR``)
- user-installed playbooks in ``~/.closededit/skills/`` (or ``CLOSEDEDIT_SKILLS_DIR``)
"""
from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

from open_edit.skills.registry import (
    SkillRecord,
    builtin_skills_dir,
    discover_skills,
    is_valid_skill_name,
    list_skills,
    load_skill_text,
)

# Stem → filename for built-in legacy reference skills (retained for back-compat).
SKILL_FILES: dict[str, str] = {
    "open-edit-mcp": "open-edit-mcp.md",
    "open-edit-mcp-reference": "open-edit-mcp-reference.md",
    "tool_surface": "tool_surface.md",
    "edit-planning": "edit-planning.md",
    "remotion_motion": "remotion_motion.md",
    "hyperframes_native": "hyperframes_native.md",
    "qc-standards": "qc-standards.md",
    "freeform_and_effects": "freeform_and_effects.md",
    "style-memory": "style-memory.md",
    "review-notes": "review-notes.md",
    "asset_catalog_guide": "asset_catalog_guide.md",
    "reels-retention-cut": "reels-retention-cut.md",
    "motion-explainer": "motion-explainer.md",
    "brand-graphic-pack": "brand-graphic-pack.md",
    "README": "README.md",
}

# Built-in stems exposed over MCP resources by default (plus any dynamic user skills).
MCP_SKILL_STEMS: tuple[str, ...] = (
    "open-edit-mcp",
    "open-edit-mcp-reference",
    "tool_surface",
    "edit-planning",
    "remotion_motion",
    "hyperframes_native",
    "style-memory",
    "review-notes",
    "qc-standards",
    "freeform_and_effects",
    "asset_catalog_guide",
    "reels-retention-cut",
    "motion-explainer",
    "brand-graphic-pack",
)

RESOURCE_URI_PREFIX = "open-edit://skills/"


def skills_dir(env: Mapping[str, str] | None = None) -> Path | None:
    """Resolve the built-in harness skills directory, or None if not found."""
    return builtin_skills_dir(env=env)


def skill_path(stem: str, env: Mapping[str, str] | None = None) -> Path | None:
    """Return path to a discovered built-in or user skill file by stem, or None."""
    if not is_valid_skill_name(stem):
        return None
    record = discover_skills(env=env).get(stem.strip())
    if record is not None:
        return record.path
    if stem == "README":
        root = builtin_skills_dir(env=env)
        if root is not None:
            readme = root / "README.md"
            if readme.is_file():
                return readme
    return None


def load_skill(stem: str, env: Mapping[str, str] | None = None) -> str:
    """Load skill markdown by validated stem. Raises ValueError or FileNotFoundError."""
    return load_skill_text(stem, include_frontmatter=True, env=env)


def list_skill_stems(env: Mapping[str, str] | None = None) -> list[str]:
    """Return sorted stems of all discovered built-in and user skills."""
    return [rec.name for rec in list_skills(env=env)]


def list_mcp_skills(env: Mapping[str, str] | None = None) -> list[SkillRecord]:
    """Return all built-in + user skills exposed as MCP resources."""
    return list_skills(env=env)


def resource_uri(stem: str) -> str:
    return f"{RESOURCE_URI_PREFIX}{stem}"


def stem_from_uri(uri: str, env: Mapping[str, str] | None = None) -> str | None:
    """Extract a safe, known skill stem from an ``open-edit://skills/<name>`` URI."""
    if not uri.startswith(RESOURCE_URI_PREFIX):
        return None
    stem = uri[len(RESOURCE_URI_PREFIX) :]
    if stem.endswith("/"):
        stem = stem[:-1]
    if not is_valid_skill_name(stem):
        return None
    if stem in SKILL_FILES or stem in discover_skills(env=env):
        return stem
    return None


@lru_cache(maxsize=1)
def mcp_instructions() -> str:
    """Models choose the edit; the engine owns timing, storage and rendering."""
    return (
        "Open Edit is pinned to one project. Inspect selection and revision with "
        "query_project get_editing_context; use inspect_media for timestamped frames and "
        "range transcripts. query_project describe provides operation parameters on demand. "
        "Apply edits with edit_project or trusted run_script; use expected_revision for "
        "atomic batches and keep Undo/Redo. The engine handles previews and final exports. "
        "Render jobs are asynchronous; poll or cancel by job_id. "
        "Detailed guides and Director Playbooks are MCP resources under "
        + RESOURCE_URI_PREFIX
        + "."
    )
