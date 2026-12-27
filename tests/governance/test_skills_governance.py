"""스킬 거버넌스 — 노드 스킬(`registry/skills`)의 형식과 참조.

노드 스킬은 러너가 노드 프롬프트에 그대로 넣는다(파일당 앞 `REGISTRY_FILE_CAP` 자, 노드당 3개). "선언한 것이 실재하는가" 와
"실재하는 것이 선언됐는가" 를 양쪽으로 잰다 — 한쪽만 재면 조용한 드리프트가 남는다. 플랫폼 어시스턴트 스킬(`agents/<platform>/skills`)과
Del 의 노드 스킬 카탈로그를 재는 절반은 Del 의 시험 자리 `tests/del_harness/test_del_skills_governance.py` 에 있다 — 이 파일은 Del 을
부르지 않아 Del 이 빠진 판에서도 돈다.
"""
from __future__ import annotations

import re
import shutil

import pytest

from backend import frontmatter, skill_store
from backend.executor.prompt_composer import REGISTRY_FILE_CAP

from _paths import REPO_ROOT

SKILLS = REPO_ROOT / "registry" / "skills"
NODE_SKILLS = sorted(SKILLS.glob("*.md"))
_HANGUL = re.compile(r"[가-힣]")
# 스킬 본문에서 노드 스킬·루브릭 파일을 가리키는 표기 — 백틱 안의 `이름.md`
_MD_REF = re.compile(r"`([a-z0-9_]+\.md)`")


def _clean_text(path) -> str:
    # 바이트로 읽는다 — read_text 는 줄바꿈을 LF 로 바꿔 읽어서 아래의 "\r" 검사와 정규형 비교가 CRLF 파일을 놓친다
    text = path.read_bytes().decode("utf-8")
    assert "�" not in text, f"{path.name}: Unicode replacement character"
    assert not re.search(r"\?{3,}", text), f"{path.name}: text was replaced by question marks"
    assert "\r" not in text, f"{path.name}: CRLF line endings"
    return text


# ── 노드 스킬 ─────────────────────────────────────────────────────────────
def _node_skill(path) -> skill_store.Skill:
    return skill_store.parse(path.stem, _clean_text(path))


@pytest.mark.parametrize("path", NODE_SKILLS, ids=lambda p: p.name)
def test_node_skill_format(path):
    """러너가 통째로 넣는 규약 — 머리(`---`)가 먼저이고 본문은 제목 한 줄로 시작하며, 잘리지 않을 크기이고, 모델이 읽는 한국어다."""
    text = _clean_text(path)
    assert text.startswith("---\n"), f"{path.name}: must start with a --- header"
    assert frontmatter.read(text).body.startswith("# Skill: "), (
        f"{path.name}: the body must start with a '# Skill: <title>' heading")
    assert len(text.strip()) <= REGISTRY_FILE_CAP, (
        f"{path.name}: {len(text.strip())} chars > {REGISTRY_FILE_CAP} — the runner cuts the rest off")
    assert len(_HANGUL.findall(text)) > 100, f"{path.name}: model-facing skill text must be Korean"


@pytest.mark.parametrize("path", NODE_SKILLS, ids=lambda p: p.name)
def test_node_skill_has_the_five_parts(path):
    """출하 스킬은 초안이 아니다 — 머리의 적용 조건 · 필요한 도구와 본문의 수행할 업무 · 작업 절차 · 검증 기준을 다 들고, 노트도 없다.
    초안이면 에이전트 · 노드에 새로 붙일 수 없다(`skill_store.attachable`)."""
    skill = _node_skill(path)
    assert not skill.draft, f"{path.name}: draft — {list(skill.reasons)}"
    assert not skill.notes, f"{path.name}: notes — {list(skill.notes)}"
    assert all(skill.parts[key].strip() for key in skill_store.PARTS), path.name


@pytest.mark.parametrize("path", NODE_SKILLS, ids=lambda p: p.name)
def test_node_skill_files_are_in_canonical_form(path):
    """파일 == render(read(파일)) — 출하본의 바이트가 흔들리지 않는다. 그래서 Skills 탭 편집기도 글이 아니라 폼으로 연다(`form_ok`)."""
    text = _clean_text(path)
    skill = skill_store.parse(path.stem, text)
    assert skill_store.render(skill.head, skill.body) == text, f"{path.name}: not in canonical form"
    assert skill_store.form_ok(skill, skill.head), f"{path.name}: the Skills editor would open it as text, not as a form"


@pytest.mark.parametrize("path", NODE_SKILLS, ids=lambda p: p.name)
def test_node_skill_heads_keep_the_language_boundary(path):
    """description 은 화면이 보이는 영어(한글 · en-dash 0), when_to_use 는 모델이 읽는 한국어, 칸은 넷과 tags 뿐이다."""
    head = _node_skill(path).head
    description = head["description"]
    assert not _HANGUL.search(description), f"{path.name}: description must be English"
    assert _HANGUL.search(head["when_to_use"]), f"{path.name}: when_to_use must be Korean"
    assert set(head) <= {*skill_store.HEAD_KEYS, skill_store.TAGS_KEY}, f"{path.name}: unknown header keys {sorted(head)}"
    assert not any("–" in value for value in head.values()), f"{path.name}: en-dash in the header"


@pytest.mark.parametrize("path", NODE_SKILLS, ids=lambda p: p.name)
def test_node_skill_heads_name_no_other_skill_file(path):
    """카탈로그의 행마다 `x.md` 가 하나뿐이어야 설치본에서 씨앗에 없는 편의 행이 통째로 빠진다(`drop_missing_refs`) —
    표에 실리는 머리 값과 제목에 스킬 파일 이름을 백틱으로 쓰지 않는다."""
    skill = _node_skill(path)
    for key, value in [*skill.head.items(), ("title", skill.title)]:
        assert not _MD_REF.search(value), f"{path.name}: {key} names a skill file"


def test_validator_accepts_every_node_skill_and_rejects_bad_references(tmp_path):
    """노드 `skills` 참조의 정본 판정은 validator 다 — 레지스트리의 모든 파일은 통과하고, 없는 이름·경로 모양·넷째 스킬은 거절.
    출하 노드 스킬이 없어도 재도록 저장소 레지스트리의 사본에 임시 스킬 넷을 더한다."""
    from backend.schema.validator import validate_structure

    def team(skills):
        return {"meta": {"id": "skills-check", "name": "Skills check", "status": "draft"},
                "graph": {"nodes": [{"id": "n", "model": {"id": "claude-code"}, "role_prompt": "검산하라.",
                                     "skills": skills}], "edges": [], "final_output": "n"},
                "policy": {"max_total_calls": 2}}

    registry = tmp_path / "registry"
    shutil.copytree(REPO_ROOT / "registry", registry)
    (registry / "skills").mkdir(exist_ok=True)
    for c in "abcd":
        (registry / "skills" / f"probe_{c}.md").write_bytes(b"# Skill: probe\n")
    names = sorted(p.name for p in (registry / "skills").glob("*.md"))   # 출하본 + 임시 넷
    for i in range(0, len(names), 3):
        result = validate_structure(team(names[i:i + 3]), registry_dir=registry)
        assert result.valid, result.errors
    for bad in (["no_such_skill.md"], ["../skills/probe_a.md"], ["probe_a"]):
        result = validate_structure(team(bad), registry_dir=registry)
        assert not result.valid and any("skill file" in e for e in result.errors), bad
    four = validate_structure(team(names[:4]), registry_dir=registry)
    assert not four.valid and any("is too long" in e or "maxItems" in e for e in four.errors), four.errors
