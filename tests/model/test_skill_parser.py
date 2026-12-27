"""스킬 한 편 읽기(`backend/skill_store.py`, K1a 설계 §2.3~§2.7) — 다섯 요소 · 초안의 까닭 · 노트 · 붙일 수 있는가."""
from __future__ import annotations

import pytest

from backend import skill_store
from backend.optional_modules import lazy
from _optional import needs

# Del 은 공개판에 없다(F5) - 이름만 쥐고 처음 쓸 때 읽는다. 그 이름을 쓰는 시험은 `needs` 로 Del 없는 설치에서 빠진다(D663)
platform_skills = lazy("backend.platform_skills")

HEAD = {"name": "unit_check", "description": "Check the units before the numbers",
        "when_to_use": "수치를 다루는 산출물을 낼 때", "tools": "없음"}

BODY = """# Skill: 단위 점검

## 수행할 업무

모든 양의 단위를 맞춘다.

## 작업 절차

1. 양마다 단위를 붙인다.

```python
# 펜스 안의 줄은 제목이 아니다
## 검증 기준
```

## 검증 기준

- 단위가 맞지 않으면 멈춘다.
"""


def _text(body: str = BODY, **head: str | None) -> str:
    h = {**HEAD, **head}
    return skill_store.render({k: v for k, v in h.items() if v is not None}, body)


def _parts(task="할 일.", procedure="1. 한다.", checks="- 확인한다.", order=("task", "procedure", "checks")) -> str:
    text = {"task": task, "procedure": procedure, "checks": checks}
    return "# Skill: 제목\n\n" + "\n\n".join(f"## {skill_store.PART_TITLES[k]}\n\n{text[k]}" for k in order) + "\n"


def test_parse_returns_the_five_parts_and_the_head():
    skill = skill_store.parse("unit_check", _text())
    assert not skill.draft and skill.reasons == () and skill.notes == ()
    assert skill.file == "unit_check.md" and skill.title == "단위 점검"
    assert skill.head == HEAD
    assert set(skill.parts) == set(skill_store.PARTS)
    assert skill.parts["task"] == "모든 양의 단위를 맞춘다."
    assert skill.parts["conditions"] == HEAD["when_to_use"]
    assert skill.parts["tools"] == "없음"
    assert skill.parts["procedure"].startswith("1. 양마다 단위를 붙인다.")
    assert skill.parts["checks"] == "- 단위가 맞지 않으면 멈춘다."
    assert skill.chars == len(skill.text.strip())


def test_a_skill_without_a_check_section_is_a_draft():
    skill = skill_store.parse("unit_check", _text(_parts(order=("task", "procedure"))))
    assert skill.draft and skill.reasons == ("missing_part:checks",)


def test_an_old_format_skill_is_read_as_a_draft_not_an_error():
    old = "# Skill: 수치 검산 (Numerical Sanity Check)\n\n## 언제\n\n수치를 낼 때.\n\n## 점검\n\n- 자릿수.\n"
    skill = skill_store.parse("numerical_check", old)
    assert skill.draft and skill.reasons[0] == "no_head"
    assert skill.title == "수치 검산 (Numerical Sanity Check)"
    assert skill.body == old and skill.text == old
    assert "extra_h2:언제" in skill.notes
    assert skill_store.parse("x", "").draft                      # 빈 글도 예외가 아니다
    assert skill_store.parse("x", None).reasons[0] == "no_head"  # type: ignore[arg-type]


@pytest.mark.parametrize("name", ["../x", "..\\x", "a/b", "a\\b", "x.md/..", "", ".", "C:x", "x y", "Ünit"])
def test_a_path_shaped_name_is_refused(name, tmp_path):
    (tmp_path / "skills").mkdir()
    (tmp_path / "x.md").write_text(_text(), encoding="utf-8", newline="\n")    # 폴더 밖의 편
    assert skill_store.load(name, registry_dir=tmp_path) is None
    assert skill_store.attachable(name, registry_dir=tmp_path) == (False, ("bad_name",))
    assert "bad_name" in skill_store.parse(name, _text()).reasons
    if name not in ("", "."):
        p = skill_store.path_of(name, registry_dir=tmp_path)
        assert p is None or p.parent == tmp_path / "skills"


def test_parse_keeps_the_body_byte_for_byte():
    body = "# Skill: 제목\n\n## 수행할 업무\n\n\t탭 · 끝 공백   \n\n## 작업 절차\n\n  - 들여쓴 줄\n\n\n## 검증 기준\n\n- 끝.\n\n\n"
    text = "---\n" + "\n".join(f"{k}: {v}" for k, v in HEAD.items()) + "\n---\n" + body
    skill = skill_store.parse("unit_check", text)
    assert skill.body == body                         # 정규형이 아니어도(끝 빈 줄) 본문은 그대로
    assert skill.text == text
    assert not skill.draft and "not_canonical" in skill.notes


@pytest.mark.parametrize(("make", "reason"), [
    (lambda: _text(description=None), "missing:description"),
    (lambda: _text(tools=""), "empty:tools"),
    (lambda: _text(when_to_use="가" * 301), "too_long:when_to_use"),
    (lambda: _text(description="d" * 201), "too_long:description"),
    (lambda: _text(name="other_name"), "name_mismatch"),
    (lambda: _text(_parts().replace("# Skill: 제목", "# 제목")), "no_title"),
    (lambda: _text(_parts().replace("# Skill: 제목", "# Skill: ")), "no_title"),
    (lambda: _text(_parts(order=("procedure", "checks"))), "missing_part:task"),
    (lambda: _text(_parts(procedure="### 소제목만\n\n")), "empty_part:procedure"),
    (lambda: _text(_parts(order=("task", "procedure", "checks", "checks"))), "duplicate_part:checks"),
    (lambda: _text(_parts(order=("task", "checks", "procedure"))), "part_order"),
    (lambda: "---\nname: unit_check\nname: unit_check\n---\n" + _parts(), "head:duplicate_key"),
    (lambda: _text().replace("tools: 없음", "tools: 없음\n  - more"), "head:nested_value"),
    (lambda: _text().replace("tools: 없음", "tools: 없음\nloose line"), "head:bad_line"),
    (lambda: _text().replace("tools: 없음", "tools: 없음\nAllowed-Tools: x"), "head:bad_key"),
    (lambda: _text().replace("tools: 없음", 'tools: "a\\tb"'), "head:unsupported_escape"),
    (lambda: _text().replace("tools: 없음", "tools: " + "x" * 2001), "head:value_too_long"),
    (lambda: _parts(), "no_head"),
])
def test_every_draft_reason_is_named(make, reason):
    name = "unit_check"
    skill = skill_store.parse(name, make())
    assert skill.draft
    assert reason in skill.reasons, skill.reasons


def test_a_bad_file_name_and_a_file_past_the_read_limit_are_drafts(tmp_path):
    assert skill_store.parse("Unit-Check", _text(name="Unit-Check")).reasons == ("bad_name",)
    folder = tmp_path / "skills"
    folder.mkdir()
    (folder / "huge.md").write_text(_text(name="huge") + "x" * skill_store.MAX_FILE_BYTES, encoding="utf-8")
    huge = skill_store.load("huge", registry_dir=tmp_path)
    assert huge.draft and huge.reasons == ("too_large",) and huge.text == ""
    (folder / "latin1.md").write_bytes("caf\xe9".encode("latin-1"))
    assert skill_store.load("latin1", registry_dir=tmp_path) is None             # 열지 못하면 None


def test_headings_inside_code_fences_do_not_open_parts():
    skill = skill_store.parse("unit_check", _text())
    assert "duplicate_part:checks" not in skill.reasons and not skill.draft
    assert "## 검증 기준" in skill.parts["procedure"]            # 펜스 안의 줄은 앞 절의 글
    tilde = _parts(procedure="~~~\n## 수행할 업무\n~~~")
    assert not skill_store.parse("unit_check", _text(tilde)).draft
    longer = _parts(procedure="````md\n```\n## 검증 기준\n```\n````")             # 짧은 펜스는 긴 펜스를 닫지 못한다
    parsed = skill_store.parse("unit_check", _text(longer))
    assert not parsed.draft and parsed.parts["checks"] == "- 확인한다."
    unclosed = _parts(procedure="```\n열린 채 끝나는 펜스")
    assert "missing_part:checks" in skill_store.parse("unit_check", _text(unclosed)).reasons


def test_an_extra_level_two_heading_stays_in_the_part_before_it_and_is_noted():
    body = _parts(procedure="1. 한다.\n\n## 참고\n\n출처를 적는다.")
    skill = skill_store.parse("unit_check", _text(body))
    assert not skill.draft and "extra_h2:참고" in skill.notes
    assert skill.parts["procedure"].endswith("## 참고\n\n출처를 적는다.")
    before = _text(_parts().replace("## 수행할 업무", "머리말.\n\n## 수행할 업무"))
    assert "text_before_task" in skill_store.parse("unit_check", before).notes


def test_notes_mark_non_canonical_files_without_making_them_drafts():
    crlf = "\ufeff" + _text().replace("\n", "\r\n")
    skill = skill_store.parse("unit_check", crlf)
    assert not skill.draft and {"bom", "crlf"} <= set(skill.notes)
    assert "\r" not in skill.text and not skill.text.startswith("\ufeff")
    extra = skill_store.parse("unit_check", _text(owner="someone", tags="a, b"))
    assert not extra.draft and extra.notes == ("unknown_key:owner",) and extra.tags == ("a", "b")
    long_tags = skill_store.parse("unit_check", _text(tags="t" * 201))
    assert not long_tags.draft and "too_long:tags" in long_tags.notes
    big = skill_store.parse("unit_check", _text(_parts(procedure="가" * 9000)))
    assert not big.draft and "over_prompt_cap" in big.notes
    plain = _text().replace("tools: 없음", "tools: a: b")
    assert "unsafe_plain" in skill_store.parse("unit_check", plain).notes


def test_tags_are_lowercased_trimmed_and_deduplicated():
    skill = skill_store.parse("unit_check", _text(tags=" Physics, units ,physics,, CAD "))
    assert skill.tags == ("physics", "units", "cad")


def test_render_writes_the_four_head_keys_then_tags_then_the_rest():
    text = skill_store.render({"extra": "x", "tags": "a", "tools": "없음", "name": "k", "when_to_use": "w",
                               "description": "d"}, "# Skill: T")
    assert text.split("\n")[1:7] == ["name: k", "description: d", "when_to_use: w", "tools: 없음", "tags: a", "extra: x"]


def test_attachable_refuses_drafts_unknown_and_path_shaped_names(tmp_path):
    folder = tmp_path / "skills"
    folder.mkdir()
    (folder / "unit_check.md").write_text(_text(), encoding="utf-8", newline="\n")
    (folder / "old_one.md").write_text("# Skill: 옛 편\n\n본문\n", encoding="utf-8", newline="\n")
    assert skill_store.attachable("unit_check", registry_dir=tmp_path) == (True, ())
    assert skill_store.attachable("unit_check.md", registry_dir=tmp_path) == (True, ())
    ok, why = skill_store.attachable("old_one.md", registry_dir=tmp_path)
    assert not ok and why[0] == "no_head"
    assert skill_store.attachable("nope", registry_dir=tmp_path) == (False, ("missing",))
    assert skill_store.attachable("../unit_check", registry_dir=tmp_path) == (False, ("bad_name",))
    assert skill_store.attachable("Unit_Check", registry_dir=tmp_path) == (False, ("bad_name",))
    assert skill_store.attachable(None, registry_dir=tmp_path) == (False, ("bad_name",))
    assert skill_store.names(registry_dir=tmp_path) == ["old_one", "unit_check"]


@needs("backend.platform_skills")
def test_catalog_markers_must_appear_once_in_order():
    begin, end = skill_store.CATALOG_BEGIN, skill_store.CATALOG_END
    doc = f"# 카탈로그\n\n{begin}\n| 옛 표 |\n{end}\n\n## 조합 예\n"
    assert platform_skills.apply_catalog(doc, "| 새 표 |") == f"# 카탈로그\n\n{begin}\n| 새 표 |\n{end}\n\n## 조합 예\n"
    for bad in ("표지가 없다\n", f"{begin}\n표\n", f"{end}\n표\n{begin}\n", f"{begin}\n{begin}\n{end}\n",
                f"{begin}\n{end}\n{end}\n", f"글 안의 {begin} 는 표지가 아니다\n{end}\n"):
        with pytest.raises(ValueError):
            platform_skills.apply_catalog(bad, "| 새 표 |")


@needs("backend.platform_skills")
def test_catalog_table_lists_only_attachable_skills_and_escapes_pipes():
    piped = skill_store.parse("b_check", _text(name="b_check", when_to_use="입력 | 출력 표가 있을 때", tools="명령 실행 | 없음"))
    plain = skill_store.parse("a_check", _text(name="a_check"))
    draft = skill_store.parse("c_old", "# Skill: 옛 편\n\n본문\n")
    assert not piped.draft and not plain.draft and draft.draft
    rows = platform_skills.catalog_table([piped, draft, plain], tracked_files=[piped.file, draft.file, plain.file]).split("\n")
    assert rows[:2] == ["| 파일 | 무엇 | 언제 붙이나 | 필요한 도구 |", "|---|---|---|---|"]
    assert rows[2:] == [
        "| `a_check.md` | 단위 점검 | 수치를 다루는 산출물을 낼 때 | 없음 |",
        r"| `b_check.md` | 단위 점검 | 입력 \| 출력 표가 있을 때 | 명령 실행 \| 없음 |",
    ]
