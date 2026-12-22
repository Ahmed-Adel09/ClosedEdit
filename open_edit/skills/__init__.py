"""Unified OpenClaw-style skill & director playbook registry.

Pure layer with zero dependencies on ``open_edit.serve``, ``open_edit.mcp``,
``open_edit.ir``, or ``open_edit.storage`` so MCP, serve, and CLI can all
share one canonical discovery and parsing engine cleanly.
"""
from .registry import (
    DEFAULT_USER_SKILLS_DIRNAME,
    SkillRecord,
    builtin_skills_dir,
    discover_skills,
    format_prompt_catalog,
    get_skill,
    is_valid_skill_name,
    list_skills,
    load_skill_text,
    parse_skill_document,
    user_skills_dir,
    validate_skill_name,
)

__all__ = [
    "DEFAULT_USER_SKILLS_DIRNAME",
    "SkillRecord",
    "builtin_skills_dir",
    "discover_skills",
    "format_prompt_catalog",
    "get_skill",
    "is_valid_skill_name",
    "list_skills",
    "load_skill_text",
    "parse_skill_document",
    "user_skills_dir",
    "validate_skill_name",
]
