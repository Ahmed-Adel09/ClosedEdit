"""Tests for Milestone 2: OpenClaw-style Skill Registry & 3 Flagship Director Playbooks."""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import get_args

import pytest
from pydantic import TypeAdapter

from open_edit import cli as cli_mod
from open_edit.ir import api as ir_api
from open_edit.ir import types as ir_types
from open_edit.kernel import pillar_tools
from open_edit.kernel.tool_registry import (
    TOOL_REGISTRY,
    QueryProjectArgs,
    TriggerRenderArgs,
)
from open_edit.mcp import skills as mcp_skills
from open_edit.render.profiles import _PROFILE_BY_NAME
from open_edit.serve.agent.prompts import _build_system_prompt
from open_edit.skills import (
    SkillRecord,
    discover_skills,
    format_prompt_catalog,
    get_skill,
    is_valid_skill_name,
    load_skill_text,
    parse_skill_document,
    validate_skill_name,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FLAGSHIP_PLAYBOOKS = (
    "reels-retention-cut",
    "motion-explainer",
    "brand-graphic-pack",
)


@pytest.fixture(autouse=True)
def isolate_user_skills_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate CLOSEDEDIT_SKILLS_DIR so local ~/.closededit/skills/ never pollutes tests."""
    user_dir = tmp_path / "user_skills"
    user_dir.mkdir()
    monkeypatch.setenv("CLOSEDEDIT_SKILLS_DIR", str(user_dir))
    monkeypatch.delenv("OPEN_EDIT_SKILLS_DIR", raising=False)
    return user_dir


# ---------------------------------------------------------------------------
# 1. Frontmatter parsing & plain-Markdown backward compatibility
# ---------------------------------------------------------------------------

def test_parse_skill_document_with_full_yaml_frontmatter(tmp_path: Path) -> None:
    raw = (
        "\ufeff---\r\n"
        "name: custom-hook\r\n"
        "description: Fast social hook playbook.\r\n"
        "category: playbook\r\n"
        "triggers:\r\n"
        "  - hook\r\n"
        "  - viral clip\r\n"
        "required_tools:\r\n"
        "  - query_project\r\n"
        "  - edit_project\r\n"
        "qc_required: true\r\n"
        "aspect_ratios:\r\n"
        '  - "9:16"\r\n'
        "---\r\n\r\n"
        "# Custom Hook\r\n\r\nBody text here.\r\n"
    )
    p = tmp_path / "custom-hook.md"
    rec = parse_skill_document(raw, fallback_name="custom-hook", source="user", path=p)
    assert isinstance(rec, SkillRecord)
    assert rec.has_frontmatter is True
    assert rec.name == "custom-hook"
    assert rec.description == "Fast social hook playbook."
    assert rec.category == "playbook"
    assert rec.triggers == ("hook", "viral clip")
    assert rec.required_tools == ("query_project", "edit_project")
    assert rec.qc_required is True
    assert rec.aspect_ratios == ("9:16",)
    assert rec.body.startswith("# Custom Hook")


def test_parse_skill_document_plain_markdown_without_frontmatter(tmp_path: Path) -> None:
    raw = "# Legacy Skill\n\nPlain markdown body without any YAML block.\n"
    p = tmp_path / "legacy-skill.md"
    rec = parse_skill_document(raw, fallback_name="legacy-skill", source="builtin", path=p)
    assert rec.has_frontmatter is False
    assert rec.name == "legacy-skill"
    assert rec.description == "Plain markdown body without any YAML block."
    assert rec.category == "reference"
    assert rec.qc_required is False
    assert rec.triggers == ()
    assert rec.body == raw


def test_parse_skill_document_tolerates_malformed_frontmatter(tmp_path: Path) -> None:
    raw = "---\nname: [unclosed\n---\n\n# Fallback Heading\n\nStill loads safely.\n"
    rec = parse_skill_document(
        raw, fallback_name="broken-yaml", source="user", path=tmp_path / "broken-yaml.md",
    )
    assert rec.has_frontmatter is False
    assert rec.name == "broken-yaml"
    assert "Fallback Heading" in rec.body


def test_existing_plain_markdown_harness_skills_still_load() -> None:
    for stem in ("open-edit-mcp", "style-memory", "tool_surface", "remotion_motion"):
        rec = get_skill(stem)
        assert rec is not None, stem
        assert rec.source == "builtin"
        assert rec.body
        assert mcp_skills.load_skill(stem) == rec.raw


# ---------------------------------------------------------------------------
# 2. User skill discovery (<name>.md & <name>/SKILL.md), overrides, and UTF-8/Arabic
# ---------------------------------------------------------------------------

def test_user_skills_discover_flat_and_folder_layouts_and_override_builtin(
    isolate_user_skills_dir: Path,
) -> None:
    # 1. Flat <name>.md custom skill
    (isolate_user_skills_dir / "podcast-chapters.md").write_text(
        "---\n"
        "name: podcast-chapters\n"
        "description: Split long podcasts into titled chapters.\n"
        "category: playbook\n"
        "triggers: [podcast, chapters]\n"
        "qc_required: true\n"
        "---\n\n# Podcast Chapters\n\nUse analyze_narrative.\n",
        encoding="utf-8",
    )
    # 2. Directory <name>/SKILL.md bundle overriding built-in reels-retention-cut
    override_dir = isolate_user_skills_dir / "reels-retention-cut"
    override_dir.mkdir()
    (override_dir / "SKILL.md").write_text(
        "---\n"
        "name: reels-retention-cut\n"
        "description: Custom studio override for 9:16 reels.\n"
        "category: playbook\n"
        "qc_required: true\n"
        "---\n\n# My Custom Reels Playbook\n",
        encoding="utf-8",
    )

    skills = discover_skills()
    assert "podcast-chapters" in skills
    assert skills["podcast-chapters"].source == "user"
    assert skills["podcast-chapters"].overrides_builtin is False

    overridden = skills["reels-retention-cut"]
    assert overridden.source == "user"
    assert overridden.overrides_builtin is True
    assert "My Custom Reels Playbook" in overridden.body
    assert "My Custom Reels Playbook" in mcp_skills.load_skill("reels-retention-cut")


def test_user_skill_utf8_and_arabic_roundtrip(
    isolate_user_skills_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    arabic_dir = isolate_user_skills_dir / "arabic-reels"
    arabic_dir.mkdir()
    arabic_content = (
        "---\n"
        "name: arabic-reels\n"
        "description: دليل مونتاج ريلز سريع بالعربية مع ترجمة واضحة.\n"
        "category: playbook\n"
        "triggers:\n"
        "  - ريلز\n"
        "  - مونتاج سريع\n"
        "qc_required: true\n"
        "aspect_ratios:\n"
        '  - "9:16"\n'
        "---\n\n"
        "# دليل مونتاج الريلز\n\n"
        "استخدم `query_project` ثم `trigger_render` للتحقق البصري قبل التصدير النهائي.\n"
    )
    (arabic_dir / "SKILL.md").write_text(arabic_content, encoding="utf-8")

    rec = get_skill("arabic-reels")
    assert rec is not None
    assert rec.source == "user"
    assert "ريلز" in rec.triggers
    assert "دليل مونتاج" in rec.description
    assert "للتحقق البصري" in load_skill_text("arabic-reels", include_frontmatter=False)

    catalog = format_prompt_catalog()
    assert "arabic-reels" in catalog
    assert "ريلز" in catalog

    rc = cli_mod.main(["skills", "show", "arabic-reels", "--json"])
    assert rc == 0
    captured = capsys.readouterr()
    parsed = json.loads(captured.out)
    assert parsed["name"] == "arabic-reels"
    assert "للتحقق البصري" in parsed["body"]


# ---------------------------------------------------------------------------
# 3. Skill name & URI validation (path traversal prevention)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad_name", [
    "",
    "   ",
    "..",
    "../secret",
    "..\\secret",
    "a/b",
    "a\\b",
    ".hidden",
    "foo..bar",
    "c:/windows/win.ini",
])
def test_invalid_skill_names_rejected_across_registry_mcp_and_cli(
    bad_name: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert is_valid_skill_name(bad_name) is False
    with pytest.raises(ValueError):
        validate_skill_name(bad_name)
    with pytest.raises(ValueError):
        get_skill(bad_name)
    with pytest.raises(ValueError):
        load_skill_text(bad_name)
    assert mcp_skills.stem_from_uri(f"open-edit://skills/{bad_name}") is None
    assert mcp_skills.skill_path(bad_name) is None

    rc = cli_mod.main(["skills", "show", bad_name])
    assert rc == 2
    err = capsys.readouterr().err
    assert "invalid skill name" in err.lower()


# ---------------------------------------------------------------------------
# 4. Parity & wheel packaging check (skills/ vs open_edit/harness_skills/)
# ---------------------------------------------------------------------------

def test_skills_and_harness_skills_stay_byte_identical() -> None:
    repo_skills = REPO_ROOT / "skills"
    pkg_skills = REPO_ROOT / "open_edit" / "harness_skills"

    repo_files = {p.name for p in repo_skills.glob("*.md")}
    pkg_files = {p.name for p in pkg_skills.glob("*.md")}
    assert repo_files == pkg_files, (
        f"skill file mismatch: only_repo={repo_files - pkg_files}, only_pkg={pkg_files - repo_files}"
    )
    for name in sorted(pkg_files):
        assert (pkg_skills / name).read_text(encoding="utf-8") == (
            repo_skills / name
        ).read_text(encoding="utf-8"), f"{name} drifted between skills/ and open_edit/harness_skills/"


def test_wheel_packaging_includes_harness_skills_playbooks() -> None:
    """Hatchling wheel target uses packages=['open_edit'] without excluding .md files."""
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    wheel_cfg = pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]
    assert "open_edit" in wheel_cfg["packages"]
    excludes = wheel_cfg.get("exclude", [])
    assert not any(pat.endswith(".md") for pat in excludes)
    for name in FLAGSHIP_PLAYBOOKS:
        assert (REPO_ROOT / "open_edit" / "harness_skills" / f"{name}.md").is_file()


# ---------------------------------------------------------------------------
# 5. Flagship Director Playbooks — verified tool & IR op audit
# ---------------------------------------------------------------------------

def _valid_operation_union_kinds_and_classes() -> tuple[set[str], set[str]]:
    """Extract every valid op class name and `kind` literal from IR OperationUnion."""
    union_type = get_args(ir_types.OperationUnion)[0]
    op_classes = get_args(union_type)
    class_names: set[str] = set()
    kinds: set[str] = set()
    for cls in op_classes:
        class_names.add(cls.__name__)
        kind_field = cls.model_fields.get("kind")
        if kind_field is not None:
            for literal_val in get_args(kind_field.annotation):
                kinds.add(str(literal_val))
    return class_names, kinds


def test_raw_mlt_xml_op_validates_in_operation_union_and_ir_api() -> None:
    """Confirm RawMltXmlOp is accepted by apply_generated_ops's TypeAdapter and IR.raw_mlt_xml."""
    adapter = TypeAdapter(ir_types.OperationUnion)
    parsed = adapter.validate_python({
        "edit_id": "e1",
        "author": "ai",
        "kind": "raw_mlt_xml",
        "xml": "<filter mlt_service='affine'/>",
        "description": "9:16 crop pan",
    })
    assert isinstance(parsed, ir_types.RawMltXmlOp)
    assert hasattr(ir_api.IR, "raw_mlt_xml")


@pytest.mark.parametrize("playbook_name", FLAGSHIP_PLAYBOOKS)
def test_flagship_playbook_metadata_and_tool_existence_audit(playbook_name: str) -> None:
    rec = get_skill(playbook_name)
    assert rec is not None, f"missing flagship playbook: {playbook_name}"
    assert rec.has_frontmatter is True
    assert rec.category == "playbook"
    assert rec.qc_required is True
    assert len(rec.triggers) >= 3
    assert len(rec.aspect_ratios) >= 1
    assert len(rec.required_tools) >= 4

    # 1. Every required_tool must exist in the canonical TOOL_REGISTRY.
    for tool_name in rec.required_tools:
        assert tool_name in TOOL_REGISTRY, (
            f"{playbook_name}: required_tool {tool_name!r} not in TOOL_REGISTRY"
        )

    # 2. Every query="...", operation="...", generate="...", kind="...", mode="...",
    #    profile="...", and *Op reference in the playbook body must really exist!
    valid_queries = set(get_args(QueryProjectArgs.model_fields["query"].annotation))
    cap_desc = pillar_tools.describe_capability()
    valid_operations = set(cap_desc["operations"])
    valid_generators = set(cap_desc["generators"])
    valid_modes = set(get_args(TriggerRenderArgs.model_fields["mode"].annotation))
    valid_profiles = set(_PROFILE_BY_NAME)
    valid_op_classes, valid_op_kinds = _valid_operation_union_kinds_and_classes()

    body = rec.body

    referenced_queries = re.findall(r'query="([a-z0-9_]+)"', body)
    assert referenced_queries, f"{playbook_name}: expected query references"
    for q in referenced_queries:
        assert q in valid_queries, f"{playbook_name}: unknown query {q!r}"

    referenced_ops = re.findall(r'operation="([a-z0-9_]+)"', body)
    assert referenced_ops, f"{playbook_name}: expected edit operation references"
    for op in referenced_ops:
        assert op in valid_operations, f"{playbook_name}: unknown edit operation {op!r}"

    for gen in re.findall(r'generate="([a-z0-9_]+)"', body):
        assert gen in valid_generators, f"{playbook_name}: unknown generator {gen!r}"

    for kind in re.findall(r'kind="([a-z0-9_]+)"', body):
        assert kind in valid_op_kinds, f"{playbook_name}: unknown IR op kind {kind!r}"

    for op_cls in re.findall(r"\b([A-Z][A-Za-z0-9]+Op)\b", body):
        assert op_cls in valid_op_classes, (
            f"{playbook_name}: unknown IR op class {op_cls!r} (not in OperationUnion)"
        )

    for mode in re.findall(r'mode="([a-z0-9-]+)"', body):
        assert mode in valid_modes, f"{playbook_name}: unknown trigger_render mode {mode!r}"

    for profile in re.findall(r'profile="([a-z0-9_]+)"', body):
        assert profile in valid_profiles, f"{playbook_name}: unknown render profile {profile!r}"


# ---------------------------------------------------------------------------
# 6. Agent prompt integration, MCP surface & CLI subcommands
# ---------------------------------------------------------------------------

class _StubProjectState:
    def __init__(self) -> None:
        self.name = "demo"
        self.assets: list = []
        self.notes: list = []
        self.timeline = None
        self.pending_notes_count = 0
        self.timeline_status = "valid"

    def model_dump(self) -> dict:
        return {"name": self.name, "assets": [], "notes": []}


def test_agent_system_prompt_injects_compact_deterministic_playbook_catalog(
    isolate_user_skills_dir: Path,
) -> None:
    (isolate_user_skills_dir / "my-custom-edit.md").write_text(
        "---\nname: my-custom-edit\ndescription: Custom workflow.\ncategory: playbook\n---\n# Custom\n",
        encoding="utf-8",
    )
    state = _StubProjectState()
    prompt1 = _build_system_prompt(state, supports_tools=True)
    prompt2 = _build_system_prompt(state, supports_tools=True)
    assert prompt1 == prompt2
    assert "## Director Playbooks & Skills" in prompt1
    for name in (*FLAGSHIP_PLAYBOOKS, "my-custom-edit"):
        assert f"`{name}`" in prompt1

    # Text-only prompt remains compact and unaffected.
    text_only = _build_system_prompt(state, supports_tools=False)
    assert "## Director Playbooks & Skills" not in text_only


def test_cli_skills_list_and_show(
    isolate_user_skills_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    rc_list = cli_mod.main(["skills", "list", "--category", "playbook", "--json"])
    assert rc_list == 0
    items = json.loads(capsys.readouterr().out)
    names = {item["name"] for item in items}
    assert set(FLAGSHIP_PLAYBOOKS) <= names

    rc_show = cli_mod.main(["skills", "show", "reels-retention-cut"])
    assert rc_show == 0
    out = capsys.readouterr().out
    assert "Name: reels-retention-cut" in out
    assert "QC Required: yes" in out
    assert "apply_silence_gaps" in out

    rc_missing = cli_mod.main(["skills", "show", "does-not-exist"])
    assert rc_missing == 2
    assert "not found" in capsys.readouterr().err.lower()


def test_mcp_skills_surface_exposes_playbooks_and_user_skills(
    isolate_user_skills_dir: Path,
) -> None:
    (isolate_user_skills_dir / "custom-social.md").write_text(
        "---\nname: custom-social\ndescription: Custom social pack.\n---\n# Social\n",
        encoding="utf-8",
    )
    stems = set(mcp_skills.list_skill_stems())
    assert set(FLAGSHIP_PLAYBOOKS) <= stems
    assert "custom-social" in stems
    assert mcp_skills.stem_from_uri("open-edit://skills/custom-social") == "custom-social"
    assert mcp_skills.stem_from_uri("open-edit://skills/reels-retention-cut") == "reels-retention-cut"
    assert len(mcp_skills.mcp_instructions()) < 800
