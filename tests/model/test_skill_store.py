"""스킬 저장소의 목록 · 상세 · 쓰기 · 참조(`backend/skill_store.py`, D157) — 임시 데이터 뿌리에서만."""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from backend import repository_edit, skill_store

BODY = "# Skill: {title}\n\n## 수행할 업무\n\n일.\n\n## 작업 절차\n\n1. 한다.\n\n## 검증 기준\n\n- 확인.\n"


@pytest.mark.parametrize("content,visibility,converted_visibility", [
    ("# Skill: Old review\n\n## Steps\n검사한다.\n", "public", "public"),
    ("---\nvisibility: internal\n", "internal", "unknown"),
])
def test_legacy_conversion_sets_a_safe_form_visibility(content, visibility, converted_visibility):
    converted = skill_store.legacy_form(skill_store.parse("legacy", content))
    assert converted["fields"]["visibility"] == visibility
    assert skill_store.visibility_of(skill_store.parse("legacy", converted["content"])) == converted_visibility


def _text(name: str, *, title: str = "제목", description: str = "Does a thing", tags: str | None = None,
          when: str = "필요할 때") -> str:
    head = {"name": name, "description": description, "when_to_use": when, "tools": "없음"}
    if tags is not None:
        head["tags"] = tags
    return skill_store.render(head, BODY.format(title=title))


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    for d in ("registry/skills", "registry/roster", "structures"):
        (tmp_path / d).mkdir(parents=True)
    return tmp_path


def _write(root, name: str, text: str) -> None:
    (root / "registry" / "skills" / f"{name}.md").write_bytes(text.encode("utf-8"))


def _agent(root, aid: str, skills: list[str]) -> None:
    doc = {"id": aid, "name": aid.title(), "runtime": "cli", "engine": {"model_id": "m"}, "source": "user",
           "harness": {"skills": skills}}
    (root / "registry" / "roster" / f"{aid}.json").write_text(json.dumps(doc), encoding="utf-8")


def _team(root, sid: str, skills: list[str]) -> None:
    doc = {"meta": {"id": sid, "name": f"Team {sid}"},
           "graph": {"nodes": [{"id": "a", "kind": "agent", "skills": skills}], "edges": []}}
    (root / "structures" / f"{sid}.json").write_text(json.dumps(doc), encoding="utf-8")


def test_library_lists_every_file_with_its_draft_state_and_all_tags(root):
    _write(root, "alpha_skill", _text("alpha_skill", tags="physics, units"))
    _write(root, "beta_skill", _text("beta_skill", tags="cad"))
    _write(root, "old_skill", "# Skill: 옛 편\n\n본문\n")
    lib = skill_store.library()
    assert [s["name"] for s in lib["skills"]] == ["alpha_skill", "beta_skill", "old_skill"]
    assert lib["tags"] == ["cad", "physics", "units"]
    by = {s["name"]: s for s in lib["skills"]}
    assert by["alpha_skill"]["draft"] is False and by["alpha_skill"]["tags"] == ["physics", "units"]
    assert by["old_skill"]["draft"] is True and by["old_skill"]["reasons"][0] == "no_head"
    assert set(by["alpha_skill"]) == {"name", "file", "title", "description", "when_to_use", "tools", "tags",
                                          "draft", "reasons", "notes", "chars", "visibility"}
    assert by["alpha_skill"]["visibility"] == "public"


def test_read_identity_uses_the_actual_file_case(root):
    _write(root, "probe", _text("probe"))
    assert skill_store.load("probe").name == "probe"
    assert skill_store.detail("Probe") is None
    assert skill_store.load("PROBE.md") is None
    _write(root, "LEGACY", "# Skill: Legacy file\n")
    assert skill_store.load("LEGACY").name == "LEGACY"
    assert skill_store.load("legacy") is None


def test_search_matches_every_word_and_the_tag_filter_is_exact(root):
    _write(root, "alpha_skill", _text("alpha_skill", title="단위 점검", description="Check units", tags="physics"))
    _write(root, "beta_skill", _text("beta_skill", title="모델링", description="Model parts", tags="cad, physics"))
    names = lambda **kw: [s["name"] for s in skill_store.library(**kw)["skills"]]  # noqa: E731
    assert names(q="units") == ["alpha_skill"]
    assert names(q="CHECK units") == ["alpha_skill"]
    assert names(q="check parts") == []                 # 낱말마다 다 맞아야 한다
    assert names(q="모델링") == ["beta_skill"]
    assert names(q="beta") == ["beta_skill"]
    assert names(tag="physics") == ["alpha_skill", "beta_skill"]
    assert names(tag="CAD") == ["beta_skill"]
    assert names(tag="phys") == []
    assert names(q="model", tag="physics") == ["beta_skill"]
    assert skill_store.library(tag="cad")["tags"] == ["cad", "physics"]     # 꼬리표 목록은 거르기 전 전체


def test_detail_carries_the_parts_the_content_and_who_uses_it(root):
    text = _text("alpha_skill")
    _write(root, "alpha_skill", text)
    _agent(root, "scout", ["alpha_skill.md"])
    _team(root, "rocket", ["alpha_skill.md", "other.md"])
    d = skill_store.detail("alpha_skill")
    assert d["content"] == text and d["path"] == "registry/skills/alpha_skill.md"
    assert d["parts"]["task"] == "일." and d["parts"]["checks"] == "- 확인."
    assert d["too_large"] is False
    assert d["used_by"]["agents"] == [{"id": "scout", "name": "Scout"}]
    assert d["used_by"]["teams"] == [{"id": "rocket", "name": "Team rocket"}]
    assert skill_store.detail("alpha_skill.md")["name"] == "alpha_skill"
    assert skill_store.detail("missing") is None
    assert skill_store.detail("../registry/skills/alpha_skill") is None


def test_a_leftover_preset_folder_neither_counts_nor_protects(root):
    """출하 팀(패턴)은 없다 — 옛 뿌리에 남은 `structures/presets/` 는 아무도 읽지 않으므로 Used by 에 안 잡히고 지우기도 막지 않는다
    (설치본에 남은 그 폴더는 판 병합이 걷는다). Used by 의 칸은 에이전트와 저장한 팀 둘뿐이다."""
    _write(root, "left_skill", _text("left_skill"))
    folder = root / "structures" / "presets"
    folder.mkdir()
    (folder / "old_pattern.json").write_text(json.dumps({
        "meta": {"id": "old_pattern", "name": "Old pattern"},
        "graph": {"nodes": [{"id": "a", "kind": "agent", "skills": ["left_skill.md"]}], "edges": []}}), encoding="utf-8")
    assert "left_skill.md" not in skill_store.references()
    assert skill_store.detail("left_skill")["used_by"] == {"agents": [], "teams": []}
    skill_store.delete("left_skill")
    assert not (root / "registry" / "skills" / "left_skill.md").exists()


def test_create_writes_a_canonical_lf_file_named_by_the_head(root):
    skill = skill_store.create(_text("new_skill").replace("\n", "\r\n") + "\n\n")
    p = root / "registry" / "skills" / "new_skill.md"
    raw = p.read_bytes()
    assert b"\r" not in raw and raw.endswith(b"- \xed\x99\x95\xec\x9d\xb8.\n")     # "- 확인." + 줄바꿈 하나
    assert skill.name == "new_skill" and not skill.draft
    with pytest.raises(skill_store.SkillExists):
        skill_store.create(_text("new_skill"))
    assert p.read_bytes() == raw                                # 덮지 않는다


@pytest.mark.parametrize(("text", "words"), [
    ("# Skill: 머리 없음\n", "header"),
    ("---\ndescription: x\n---\n# Skill: x\n", "header"),
    ("---\nname: Bad-Name\n---\n# Skill: x\n", "lowercase"),
    ("---\nname: ../escape\n---\n# Skill: x\n", "lowercase"),
    ("---\nname: con\n---\n# Skill: x\n", "Windows"),
    ("   \n\n", "empty"),
    (None, "text"),
])
def test_create_refuses_a_missing_or_unsafe_name(root, text, words):
    with pytest.raises(skill_store.SkillError) as e:
        skill_store.create(text)
    assert words in str(e.value)
    assert list((root / "registry" / "skills").iterdir()) == []
    assert not (root / "registry" / "escape.md").exists()


def test_a_draft_can_be_created_and_saved_but_not_attached(root):
    skill_store.create("---\nname: rough\n---\n# Skill: 거친 편\n")
    ok, why = skill_store.attachable("rough")
    assert not ok and "missing:description" in why
    fixed = skill_store.update("rough.md", _text("rough"))
    assert not fixed.draft and skill_store.attachable("rough") == (True, ())


def test_update_keeps_the_file_name_and_refuses_a_rename(root):
    _write(root, "alpha_skill", _text("alpha_skill"))
    skill_store.update("alpha_skill", _text("alpha_skill", description="Changed"))
    assert "description: Changed" in (root / "registry" / "skills" / "alpha_skill.md").read_text(encoding="utf-8")
    with pytest.raises(skill_store.SkillError, match="cannot be renamed"):
        skill_store.update("alpha_skill", _text("beta_skill"))
    with pytest.raises(KeyError):
        skill_store.update("missing", _text("missing"))
    with pytest.raises(KeyError):
        skill_store.update("../alpha_skill", _text("alpha_skill"))
    with pytest.raises(skill_store.SkillError, match="256 KB"):
        skill_store.update("alpha_skill", _text("alpha_skill") + "x" * skill_store.MAX_FILE_BYTES)
    assert not list((root / "registry" / "skills").glob("*.tmp*"))


def test_an_update_from_a_stale_copy_is_refused_and_one_without_a_version_still_writes(root):
    path = root / "registry" / "skills" / "alpha_skill.md"
    path.write_bytes(_text("alpha_skill").replace("\n", "\r\n").encode("utf-8"))        # 판은 줄바꿈을 맞춘 글로 잰다
    opened = skill_store.detail("alpha_skill")["version"]
    assert opened == skill_store.detail("alpha_skill")["version"]

    skill_store.update("alpha_skill", _text("alpha_skill", description="First"), base_version=opened)
    first = skill_store.detail("alpha_skill")["version"]
    assert first != opened
    raw = path.read_bytes()
    with pytest.raises(repository_edit.DocumentConflict, match="changed since you opened it"):
        skill_store.update("alpha_skill", _text("alpha_skill", description="Second"), base_version=opened)
    assert path.read_bytes() == raw

    skill_store.update("alpha_skill", _text("alpha_skill", description="Third"))                # 판이 없으면 나중에 쓴 쪽이 이긴다
    assert "description: Third" in path.read_text(encoding="utf-8")
    assert skill_store.detail("alpha_skill")["version"] not in (opened, first)


def test_delete_is_refused_while_an_agent_or_a_team_uses_the_skill(root):
    _write(root, "alpha_skill", _text("alpha_skill"))
    _write(root, "beta_skill", _text("beta_skill"))
    _agent(root, "scout", ["alpha_skill.md"])
    _team(root, "rocket", ["beta_skill.md"])
    with pytest.raises(skill_store.SkillInUse) as e:
        skill_store.delete("alpha_skill")
    assert str(e.value) == "alpha_skill is attached to agents: Scout — detach it there first"
    with pytest.raises(skill_store.SkillInUse, match="teams: Team rocket"):
        skill_store.delete("beta_skill.md")
    assert (root / "registry" / "skills" / "alpha_skill.md").is_file()
    _agent(root, "scout", [])
    skill_store.delete("alpha_skill")
    assert not (root / "registry" / "skills" / "alpha_skill.md").exists()
    with pytest.raises(KeyError):
        skill_store.delete("alpha_skill")


def test_a_skill_a_generated_team_uses_cannot_be_deleted(root):
    _write(root, "legacy_skill", "# Skill: 옛 편\n\n본문\n")
    _team(root, "legacy_team", ["legacy_skill.md"])
    generated = root / "structures" / "generated"
    generated.mkdir()
    (root / "structures" / "legacy_team.json").rename(generated / "legacy_team.json")
    with pytest.raises(skill_store.SkillInUse, match="teams: "):
        skill_store.delete("legacy_skill")
    assert (root / "registry" / "skills" / "legacy_skill.md").is_file()


@pytest.mark.parametrize("other", ["create", "import"])
def test_concurrent_new_skills_never_overwrite_the_winner(root, other):
    barrier = Barrier(2)
    texts = [_text("contended", description=desc) for desc in ("First", "Second")]

    def create():
        barrier.wait(timeout=10)
        try:
            skill_store.create(texts[0])
            return "created", texts[0]
        except skill_store.SkillExists:
            return "exists", texts[0]

    def second():
        barrier.wait(timeout=10)
        if other == "import":
            out = skill_store.import_files([{"path": "contended.md", "content": texts[1]}])
            return out["items"][0]["status"], texts[1]
        try:
            skill_store.create(texts[1])
            return "created", texts[1]
        except skill_store.SkillExists:
            return "exists", texts[1]

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(create), pool.submit(second)]
        outcomes = [f.result(timeout=15) for f in futures]
    assert [status for status, _ in outcomes].count("exists") == 1
    [winner] = [text for status, text in outcomes if status != "exists"]
    folder = root / "registry" / "skills"
    assert (folder / "contended.md").read_bytes() == winner.encode("utf-8")
    assert sorted(p.name for p in folder.iterdir()) == ["contended.md"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX 파일 이름은 대소문자를 구별한다")
def test_posix_skill_references_do_not_merge_distinct_files(root):
    _write(root, "probe", _text("probe"))
    _write(root, "PROBE", "# Skill: 옛 편\n")
    _team(root, "case_team", ["PROBE.md"])
    assert skill_store.detail("probe")["used_by"]["teams"] == []
    skill_store.delete("probe")
    assert (root / "registry" / "skills" / "PROBE.md").is_file()
    with pytest.raises(skill_store.SkillInUse):
        skill_store.delete("PROBE")


def test_a_broken_roster_or_team_file_does_not_break_the_library(root):
    _write(root, "alpha_skill", _text("alpha_skill"))
    (root / "registry" / "roster" / "broken.json").write_text("{not json", encoding="utf-8")
    (root / "structures" / "broken.json").write_text("{not json", encoding="utf-8")
    assert skill_store.detail("alpha_skill")["used_by"] == {"agents": [], "teams": []}
    skill_store.delete("alpha_skill")


FIELDS = {"name": "alpha_skill", "description": "Does a thing", "when_to_use": "필요할 때", "tools": "없음",
          "tags": "", "visibility": "public", "title": "제목", "task": "일.", "procedure": "1. 한다.", "checks": "- 확인."}


def test_the_form_fields_compose_the_same_canonical_file_a_person_would_write(root):
    text = skill_store.compose(FIELDS)
    assert text == _text("alpha_skill")                      # 빈 꼬리표는 칸째 빠진다
    skill = skill_store.parse("alpha_skill", text)
    assert not skill.draft and skill.notes == ()
    assert skill_store.fields_of(skill) == FIELDS and skill_store.form_ok(skill, None)
    tagged = skill_store.parse("alpha_skill", skill_store.compose({**FIELDS, "tags": " cad, units "}))
    assert tagged.tags == ("cad", "units") and skill_store.form_ok(tagged, tagged.head)


def test_compose_keeps_unknown_header_keys_and_an_empty_form_is_a_draft(root):
    text = skill_store.compose({"name": "alpha_skill"}, {"name": "old", "license": "MIT", "tags": "dropped"})
    assert "license: MIT" in text and "tags" not in text and "old" not in text
    skill = skill_store.parse("alpha_skill", text)
    assert {"empty:description", "no_title", "empty_part:task", "empty_part:checks"} <= set(skill.reasons)
    assert skill_store.form_ok(skill, skill.head)            # 비어 있어도 칸으로 잃는 것이 없다
    assert not skill_store.form_ok(skill, None)              # 새 편으로 칸에서 저장하면 license 를 잃는다


@pytest.mark.parametrize(("fields", "words"), [
    ({"description": "two\nlines"}, "Description must be one line"),
    ({"title": "a\r\nb"}, "Title must be one line"),
    ({"tags": 3}, "Tags must be text"),
    ({"tools": "bell\x07"}, "control character"),
])
def test_compose_refuses_what_a_header_line_cannot_hold(fields, words):
    with pytest.raises(skill_store.SkillError, match=words):
        skill_store.compose({**FIELDS, **fields})


@pytest.mark.parametrize("text", [
    "# Skill: 옛 편\n\n본문\n",                                        # 머리 없는 옛 꼴
    _text("alpha_skill").replace("## 수행할 업무", "앞 글\n\n## 수행할 업무"),  # 절 밖의 글
    _text("alpha_skill").replace("## 작업 절차\n\n", "## 작업 절차\n\n\n"),    # 정규형이 아니다
])
def test_a_file_the_form_would_change_opens_as_markdown(root, text):
    skill = skill_store.parse("alpha_skill", text)
    assert not skill_store.form_ok(skill, skill.head)
    assert not skill_store.form_ok(skill_store._too_large("alpha_skill"), {})
