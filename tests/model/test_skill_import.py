"""파일 · 폴더에서 스킬 가져오기(`skill_store.import_files`) — 옮겨 쓰기 · 덮지 않기 · 경고 · 확인."""
from __future__ import annotations

import pytest

from backend import skill_store

CLAUDE_SKILL = """---
name: pdf-tools
description: Work with PDF files
allowed-tools: Read, Bash
license: MIT
---
# PDF tools

## Steps

1. Open the file.

```bash
# not a heading
pdftotext in.pdf
```
"""

NABLA_SKILL = skill_store.render(
    {"name": "unit_check", "description": "Check units", "when_to_use": "수치를 다룰 때", "tools": "없음"},
    "# Skill: 단위 점검\n\n## 수행할 업무\n\n일.\n\n## 작업 절차\n\n1. 한다.\n\n## 검증 기준\n\n- 확인.\n")


@pytest.fixture
def skills(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    d = tmp_path / "registry" / "skills"
    d.mkdir(parents=True)
    (tmp_path / "registry" / "roster").mkdir()
    (tmp_path / "structures").mkdir()
    return d


def test_a_claude_skill_folder_is_converted_into_the_five_part_form(skills):
    out = skill_store.import_files([
        {"path": "pdf-tools/SKILL.md", "content": CLAUDE_SKILL},
        {"path": "pdf-tools/reference.md", "content": "# Reference\n"},
        {"path": "pdf-tools/scripts/extract.py"},
    ])
    [item] = out["items"]
    assert item["name"] == "pdf_tools" and item["status"] == "imported" and item["converted"] is True
    assert item["supporting"] == ["pdf-tools/reference.md", "pdf-tools/scripts/extract.py"]
    assert out["imported"] == ["pdf_tools"] and out["ignored"] == 0 and out["needs_confirm"] is False
    text = (skills / "pdf_tools.md").read_text(encoding="utf-8")
    skill = skill_store.parse("pdf_tools", text)
    assert skill.head["name"] == "pdf_tools" and skill.head["description"] == "Work with PDF files"
    assert skill.head["tools"] == "Read, Bash" and "license" not in skill.head
    assert skill.title == "PDF tools"
    assert skill.parts["procedure"].startswith("### Steps\n\n1. Open the file.")
    assert "# not a heading" in skill.parts["procedure"]          # 펜스 안은 그대로
    assert skill.draft and {"empty:when_to_use", "empty_part:task", "empty_part:checks"} <= set(skill.reasons)
    assert "not_canonical" not in skill.notes                      # 옮겨 쓴 글은 정규형이다
    assert item["draft"] is True


def test_a_nabla_skill_file_is_kept_byte_for_byte(skills):
    out = skill_store.import_files([{"path": "unit_check.md", "content": NABLA_SKILL}])
    assert out["items"][0]["converted"] is False and out["items"][0]["draft"] is False
    assert (skills / "unit_check.md").read_bytes() == NABLA_SKILL.encode("utf-8")
    assert skill_store.attachable("unit_check") == (True, ())


def test_an_old_nabla_file_keeps_its_text_and_is_a_draft(skills):
    old = "# Skill: 옛 편\n\n## 점검\n\n- 하나.\n"
    out = skill_store.import_files([{"path": "Old Note.md", "content": old}])
    [item] = out["items"]
    assert item["name"] == "old_note" and item["converted"] is False and item["draft"] is True
    assert (skills / "old_note.md").read_text(encoding="utf-8") == old


def test_a_renamed_nabla_head_is_rewritten_to_the_name_rules(skills):
    text = NABLA_SKILL.replace("name: unit_check", "name: Unit-Check")
    out = skill_store.import_files([{"path": "x.md", "content": text}])
    assert out["imported"] == ["unit_check"]
    assert (skills / "unit_check.md").read_text(encoding="utf-8") == NABLA_SKILL


def test_an_existing_name_is_never_overwritten(skills):
    (skills / "unit_check.md").write_bytes(b"# Skill: mine\n")
    out = skill_store.import_files([{"path": "unit_check.md", "content": NABLA_SKILL}])
    assert out["items"][0]["status"] == "exists" and out["imported"] == []
    assert (skills / "unit_check.md").read_bytes() == b"# Skill: mine\n"


def test_two_files_with_the_same_name_import_once(skills):
    out = skill_store.import_files([{"path": "a/unit_check.md", "content": NABLA_SKILL},
                                    {"path": "b/unit_check.md", "content": NABLA_SKILL}])
    assert [i["status"] for i in out["items"]] == ["imported", "duplicate"]


def test_lines_that_look_like_keys_or_home_paths_need_a_confirmation(skills):
    risky = CLAUDE_SKILL + "\nexport OPENAI_API_KEY=sk-proj-" + "abcdefghijklmnop1234\nSee C:\\Users\\someone\\notes.txt\n"
    files = [{"path": "pdf-tools/SKILL.md", "content": risky}]
    first = skill_store.import_files(files)
    assert first["needs_confirm"] is True and first["imported"] == []
    kinds = {w["kind"] for w in first["items"][0]["warnings"]}
    assert kinds == {"secret", "absolute_path"}
    assert all(set(w) == {"kind", "line"} for w in first["items"][0]["warnings"])     # 값을 다시 싣지 않는다
    assert list(skills.iterdir()) == []
    second = skill_store.import_files(files, confirm=True)
    assert second["imported"] == ["pdf_tools"] and second["needs_confirm"] is False


@pytest.mark.parametrize("line", ["max_tokens: 4000000000000", "token budget: plenty of room", "password: <your password>",
                                  "the task-management-system overview", "https://example.com/home/docs"])
def test_ordinary_lines_are_not_flagged(line):
    assert skill_store.warnings_in(line) == []


def test_dry_run_previews_without_writing(skills):
    out = skill_store.import_files([{"path": "pdf-tools/SKILL.md", "content": CLAUDE_SKILL}], dry_run=True)
    assert out["items"][0]["status"] == "new" and out["imported"] == []
    assert list(skills.iterdir()) == []


def test_a_folder_of_notes_imports_only_what_looks_like_a_skill(skills):
    out = skill_store.import_files([
        {"path": "notes/readme.md", "content": "# Readme\n\nJust notes.\n"},
        {"path": "notes/unit_check.md", "content": NABLA_SKILL},
        {"path": "notes/helper.md", "content": "---\ndescription: A helper skill\n---\nDo the thing.\n"},
        {"path": "notes/image.png"},
    ])
    assert sorted(out["imported"]) == ["helper", "unit_check"]
    assert out["ignored"] == 2                                    # readme.md · image.png
    assert skill_store.parse("helper", (skills / "helper.md").read_text(encoding="utf-8")).title == "Helper"


def test_a_single_markdown_file_is_imported_even_without_a_head(skills):
    out = skill_store.import_files([{"path": "Unit Notes.md", "content": "# Unit notes\n\nAlways write units.\n"}])
    assert out["imported"] == ["unit_notes"]
    skill = skill_store.parse("unit_notes", (skills / "unit_notes.md").read_text(encoding="utf-8"))
    assert skill.title == "Unit notes" and skill.parts["procedure"] == "Always write units."


def test_browser_paths_cannot_leave_the_skill_folder(skills):
    out = skill_store.import_files([{"path": "../../evil/SKILL.md", "content": CLAUDE_SKILL},
                                    {"path": "C:\\Windows\\x.md", "content": NABLA_SKILL}])
    assert out["items"][0]["source"] == "evil/SKILL.md"
    assert sorted(p.name for p in skills.iterdir()) == ["pdf_tools.md", "unit_check.md"]
    assert not (skills.parents[1] / "evil").exists() and not (skills.parent / "evil").exists()


def test_reserved_and_oversized_files_are_reported_not_written(skills):
    out = skill_store.import_files([
        {"path": "con.md", "content": NABLA_SKILL.replace("unit_check", "con")},
        {"path": "big.md", "content": NABLA_SKILL.replace("unit_check", "big") + "x" * skill_store.MAX_FILE_BYTES},
    ])
    assert [(i["name"], i["status"]) for i in out["items"]] == [("con", "invalid"), ("big", "invalid")]
    assert out["items"][0]["reasons"][0] == "reserved_name" and out["items"][1]["reasons"] == ["too_large"]
    assert list(skills.iterdir()) == []


def test_import_limits_are_refused_before_anything_is_read(skills):
    with pytest.raises(skill_store.SkillError, match="Choose"):
        skill_store.import_files([])
    with pytest.raises(skill_store.SkillError, match="files"):
        skill_store.import_files([{"path": f"{i}.png"} for i in range(skill_store.MAX_IMPORT_FILES + 1)])
    chunk = "x" * (1024 * 1024)
    with pytest.raises(skill_store.SkillError, match="8 MB"):
        skill_store.import_files([{"path": f"{i}.md", "content": chunk} for i in range(9)])


@pytest.mark.parametrize(("raw", "name"), [("My-Skill v2", "my_skill_v2"), ("__x__", "x"), ("", "imported_skill"),
                                           ("한글만", "imported_skill"), ("a" * 80, "a" * 64)])
def test_foreign_names_follow_the_name_rules(raw, name):
    assert skill_store.normalize_name(raw) == name


def test_foreign_headings_are_demoted_below_the_three_parts():
    _, text, converted = skill_store.convert("# Top\n\n## A\n\n### B\n\n###### Deep\n", "x")
    skill = skill_store.parse("x", text)
    assert converted and skill.title == "Top"
    assert skill.parts["procedure"].split("\n\n") == ["### A", "#### B", "###### Deep"]
    assert not [n for n in skill.notes if n.startswith("extra_h2")]
