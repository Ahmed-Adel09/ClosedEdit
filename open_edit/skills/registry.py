"""Canonical skill & director playbook loader for ClosedEdit.

Discovers Markdown skills from two layers:
1. Built-in packaged skills in ``open_edit/harness_skills/`` (overridable
   via ``OPEN_EDIT_SKILLS_DIR``, with repo-root ``skills/`` fallback).
2. User-installed playbooks in ``~/.closededit/skills/`` (overridable via
   ``CLOSEDEDIT_SKILLS_DIR``), supporting both ``<name>.md`` and
   ``<name>/SKILL.md`` layouts.

User skills cleanly extend or override same-named built-in skills without
modifying package or repository files. Plain Markdown files without YAML
frontmatter remain 100% supported.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from importlib import resources
from pathlib import Path
from typing import Any, Literal

import yaml

DEFAULT_USER_SKILLS_DIRNAME = ".closededit"

# Safe skill identifier: starts with alnum, contains only alnum/._-, no path
# separators, no leading dot, and never contains "..".
_SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_FRONTMATTER_RE = re.compile(
    r"\A---[ \t]*\r?\n(.*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z)",
    re.DOTALL,
)


@dataclass(frozen=True)
class SkillRecord:
    """One discovered Markdown skill or Director Playbook."""

    name: str
    description: str
    category: str = "reference"
    triggers: tuple[str, ...] = ()
    required_tools: tuple[str, ...] = ()
    qc_required: bool = False
    aspect_ratios: tuple[str, ...] = ()
    source: Literal["builtin", "user"] = "builtin"
    path: Path = Path()
    body: str = ""
    raw: str = ""
    has_frontmatter: bool = False
    overrides_builtin: bool = False

    def to_dict(self, *, include_body: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "triggers": list(self.triggers),
            "required_tools": list(self.required_tools),
            "qc_required": self.qc_required,
            "aspect_ratios": list(self.aspect_ratios),
            "source": self.source,
            "path": str(self.path),
            "has_frontmatter": self.has_frontmatter,
            "overrides_builtin": self.overrides_builtin,
        }
        if include_body:
            data["body"] = self.body
        return data


def is_valid_skill_name(name: str) -> bool:
    """Return True iff *name* is a safe skill identifier without path traversal."""
    if not isinstance(name, str):
        return False
    cleaned = name.strip()
    if not cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned:
        return False
    return _SKILL_NAME_RE.fullmatch(cleaned) is not None


def validate_skill_name(name: str) -> str:
    """Validate *name* and return the stripped identifier, or raise ``ValueError``."""
    if not is_valid_skill_name(name):
        raise ValueError(
            f"invalid skill name {name!r}: must match [A-Za-z0-9][A-Za-z0-9._-]* "
            "and must not contain path separators or '..'"
        )
    return name.strip()


def _coerce_str_tuple(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
        return tuple(items)
    if isinstance(raw, (list, tuple)):
        out: list[str] = []
        for item in raw:
            text = str(item).strip()
            if text:
                out.append(text)
        return tuple(out)
    text = str(raw).strip()
    return (text,) if text else ()


def _coerce_bool(raw: Any, default: bool = False) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in ("true", "yes", "1", "on"):
            return True
        if low in ("false", "no", "0", "off"):
            return False
    if isinstance(raw, (int, float)):
        return bool(raw)
    return default


def _infer_description(body: str, fallback_name: str) -> str:
    """Extract a short description from plain Markdown without frontmatter."""
    heading = ""
    paragraph_lines: list[str] = []
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            if paragraph_lines:
                break
            continue
        if line.startswith("#"):
            if not heading:
                heading = line.lstrip("#").strip()
            continue
        if line.startswith((">", "```", "|", "---")):
            if paragraph_lines:
                break
            continue
        paragraph_lines.append(line)
        if len(" ".join(paragraph_lines)) >= 140:
            break
    candidate = " ".join(paragraph_lines).strip() or heading or fallback_name
    if len(candidate) > 160:
        return candidate[:157].rstrip() + "..."
    return candidate


def parse_skill_document(
    raw: str,
    *,
    fallback_name: str,
    source: Literal["builtin", "user"],
    path: Path,
) -> SkillRecord:
    """Parse a Markdown skill with optional YAML frontmatter into a :class:`SkillRecord`."""
    cleaned_raw = raw.removeprefix("\ufeff")
    meta: dict[str, Any] = {}
    body = cleaned_raw
    has_frontmatter = False

    match = _FRONTMATTER_RE.match(cleaned_raw)
    if match:
        yaml_block = match.group(1)
        try:
            parsed = yaml.safe_load(yaml_block)
        except yaml.YAMLError:
            parsed = None
        if isinstance(parsed, dict):
            meta = parsed
            body = cleaned_raw[match.end() :].lstrip("\r\n")
            has_frontmatter = True

    raw_name = str(meta.get("name") or "").strip()
    name = raw_name if is_valid_skill_name(raw_name) else fallback_name

    description = str(meta.get("description") or "").strip()
    if not description:
        description = _infer_description(body, name)

    default_category = "user" if source == "user" else "reference"
    category = str(meta.get("category") or default_category).strip().lower() or default_category

    return SkillRecord(
        name=name,
        description=description,
        category=category,
        triggers=_coerce_str_tuple(meta.get("triggers")),
        required_tools=_coerce_str_tuple(meta.get("required_tools")),
        qc_required=_coerce_bool(meta.get("qc_required"), default=False),
        aspect_ratios=_coerce_str_tuple(meta.get("aspect_ratios")),
        source=source,
        path=path,
        body=body,
        raw=cleaned_raw,
        has_frontmatter=has_frontmatter,
    )


def builtin_skills_dir(env: Mapping[str, str] | None = None) -> Path | None:
    """Resolve the canonical built-in skills directory.

    Resolution order:
    1. ``OPEN_EDIT_SKILLS_DIR`` env override (if set and an existing directory).
    2. Packaged ``open_edit/harness_skills/`` (ships inside wheels automatically).
    3. Repo-root ``skills/`` mirror (when running from a checkout without packaged copy).
    4. ``importlib.resources`` fallback for zipped/wheel installs.
    """
    environ = env if env is not None else os.environ
    override = (environ.get("OPEN_EDIT_SKILLS_DIR") or "").strip()
    if override:
        path = Path(override).expanduser().resolve()
        return path if path.is_dir() else None

    packaged = Path(__file__).resolve().parent.parent / "harness_skills"
    if (packaged / "open-edit-mcp.md").is_file():
        return packaged.resolve()

    here = Path(__file__).resolve()
    for parent in [here.parent, *here.parents]:
        candidate = parent / "skills"
        if (candidate / "open-edit-mcp.md").is_file():
            return candidate.resolve()

    try:
        root = resources.files("open_edit.harness_skills")
        marker = root.joinpath("open-edit-mcp.md")
        if marker.is_file():
            return Path(str(root)).resolve()
    except (TypeError, ModuleNotFoundError, AttributeError, OSError):
        pass

    return None


def user_skills_dir(env: Mapping[str, str] | None = None) -> Path | None:
    """Resolve the user-installed playbooks directory.

    Defaults to ``~/.closededit/skills``. Set ``CLOSEDEDIT_SKILLS_DIR`` to
    override (or set it to an empty string to disable user skill discovery).
    """
    environ = env if env is not None else os.environ
    if "CLOSEDEDIT_SKILLS_DIR" in environ:
        override = (environ.get("CLOSEDEDIT_SKILLS_DIR") or "").strip()
        if not override:
            return None
        return Path(override).expanduser().resolve()
    return (Path.home() / DEFAULT_USER_SKILLS_DIRNAME / "skills").resolve()


def _safe_contained_file(candidate: Path, root_resolved: Path) -> Path | None:
    """Return resolved *candidate* only if it is an existing file inside *root_resolved*."""
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if not resolved.is_file():
        return None
    if not resolved.is_relative_to(root_resolved):
        return None
    return resolved


def _scan_skills_dir(
    directory: Path | None,
    *,
    source: Literal["builtin", "user"],
) -> dict[str, SkillRecord]:
    """Discover ``<name>.md`` and ``<name>/SKILL.md`` files inside *directory*."""
    if directory is None or not directory.is_dir():
        return {}
    root_resolved = directory.resolve()
    records: dict[str, SkillRecord] = {}

    try:
        entries = sorted(directory.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return {}

    # Pass 1: flat <name>.md files (excluding README.md)
    for entry in entries:
        if not entry.is_file() or entry.suffix.lower() != ".md":
            continue
        if entry.name.lower() == "readme.md":
            continue
        stem = entry.stem
        if not is_valid_skill_name(stem):
            continue
        safe_path = _safe_contained_file(entry, root_resolved)
        if safe_path is None:
            continue
        try:
            raw = safe_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rec = parse_skill_document(raw, fallback_name=stem, source=source, path=safe_path)
        records[rec.name] = rec

    # Pass 2: directory-based <name>/SKILL.md bundles
    for entry in entries:
        if not entry.is_dir():
            continue
        folder_name = entry.name
        if not is_valid_skill_name(folder_name):
            continue
        skill_file = entry / "SKILL.md"
        if not skill_file.is_file():
            skill_file = entry / "skill.md"
        safe_path = _safe_contained_file(skill_file, root_resolved)
        if safe_path is None:
            continue
        try:
            raw = safe_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rec = parse_skill_document(
            raw, fallback_name=folder_name, source=source, path=safe_path,
        )
        records[rec.name] = rec

    return records


def discover_skills(env: Mapping[str, str] | None = None) -> dict[str, SkillRecord]:
    """Discover all built-in and user-installed skills.

    User skills from ``~/.closededit/skills/`` (or ``CLOSEDEDIT_SKILLS_DIR``)
    extend the registry and override same-named built-in skills cleanly.
    """
    builtins = _scan_skills_dir(builtin_skills_dir(env=env), source="builtin")
    merged: dict[str, SkillRecord] = dict(builtins)

    users = _scan_skills_dir(user_skills_dir(env=env), source="user")
    for name, rec in users.items():
        if name in builtins:
            rec = replace(rec, overrides_builtin=True)
        merged[name] = rec

    return merged


def list_skills(
    *,
    category: str | None = None,
    source: Literal["builtin", "user"] | None = None,
    env: Mapping[str, str] | None = None,
) -> list[SkillRecord]:
    """Return discovered skills sorted deterministically by name."""
    records = list(discover_skills(env=env).values())
    if category:
        cat_low = category.strip().lower()
        records = [r for r in records if r.category == cat_low]
    if source:
        records = [r for r in records if r.source == source]
    return sorted(records, key=lambda r: r.name)


def get_skill(
    name: str,
    *,
    env: Mapping[str, str] | None = None,
) -> SkillRecord | None:
    """Return a single :class:`SkillRecord` by validated name, or ``None``."""
    clean = validate_skill_name(name)
    return discover_skills(env=env).get(clean)


def load_skill_text(
    name: str,
    *,
    include_frontmatter: bool = True,
    env: Mapping[str, str] | None = None,
) -> str:
    """Load the UTF-8 Markdown content of a skill by validated name.

    Raises ``ValueError`` for unsafe skill names and ``FileNotFoundError``
    when the skill does not exist.
    """
    clean = validate_skill_name(name)
    record = discover_skills(env=env).get(clean)
    if record is not None:
        return record.raw if include_frontmatter else record.body

    # Preserve backward compatibility for loading README via MCP helpers.
    if clean == "README":
        root = builtin_skills_dir(env=env)
        if root is not None:
            safe = _safe_contained_file(root / "README.md", root.resolve())
            if safe is not None:
                return safe.read_text(encoding="utf-8")

    raise FileNotFoundError(
        f"skill {clean!r} not found in built-in skills or user skills directory "
        "(set OPEN_EDIT_SKILLS_DIR or CLOSEDEDIT_SKILLS_DIR)"
    )


def format_prompt_catalog(
    env: Mapping[str, str] | None = None,
    *,
    max_entries: int = 24,
) -> str:
    """Format a compact, deterministic prompt catalog of playbooks & user skills.

    Surfaces Director Playbooks (``category == "playbook"``) and any
    user-installed skills (``source == "user"``) without dumping full
    skill bodies or low-level reference docs into the startup system prompt.
    """
    skills = list_skills(env=env)
    featured = [
        s for s in skills
        if s.category == "playbook" or s.source == "user"
    ][:max_entries]
    if not featured:
        return ""
    lines = [
        "## Director Playbooks & Skills",
        "Load full steps via MCP resource `open-edit://skills/<name>` or `closed_edit skills show <name>`.",
    ]
    for rec in featured:
        tags: list[str] = []
        if rec.source == "user":
            tags.append("user")
        if rec.qc_required:
            tags.append("qc-required")
        if rec.aspect_ratios:
            tags.append("/".join(rec.aspect_ratios))
        tag_str = f" ({', '.join(tags)})" if tags else ""
        desc = rec.description[:120].rstrip(".")
        trigger_str = ""
        if rec.triggers:
            trigger_str = f" [triggers: {', '.join(rec.triggers[:4])}]"
        lines.append(f"- `{rec.name}`{tag_str}: {desc}.{trigger_str}")
    return "\n".join(lines)
