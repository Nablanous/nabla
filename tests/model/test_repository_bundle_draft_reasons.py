"""Bundle 이 미완성 멤버를 거절할 때 무엇을 고칠지 적고, 하이픈 파일 이름에는 바꿀 이름을 알려 준다.

예전엔 설치가 `Finish all Bundle members before installing` 한 줄만 냈다 — 어느 스킬의 어느 칸이 빠졌는지 몰라
CAD 스킬 묶음을 손으로 하나씩 열어 봐야 했다. 파일 이름 줄기가 곧 스킬 이름(`skill_store.NAME_RE`, 하이픈 없음)이라
`blender-hardware-render.md` 는 받지 않는다 — 대신 `blender_hardware_render.md` 로 바꾸라고 말한다.
"""
import json

import pytest

from backend import skill_store
from backend import repository_bundle_store as bundles


def _definition():
    return {"schema_version": 1, "name": "cad-kit", "version": "1.0.0", "revision": 0,
            "description": "CAD helpers", "skills": ["./skills/blender_render.md"],
            "evals": ["./evals/render_check.json"]}


def _skill(**fields):
    base = {"name": "blender_render", "description": "Render a model", "when_to_use": "렌더가 필요할 때",
            "tools": "None", "title": "Blender render", "task": "모델을 렌더한다.",
            "procedure": "장면을 연다.", "checks": "그림이 있다.", "visibility": "public"}
    return skill_store.compose({**base, **fields})


def _members(skill_text):
    evaluation = {"schema_version": 1, "id": "render_check", "display_name": "Render check",
                  "description": "Check output", "kind": "assertion",
                  "checks": [{"op": "contains", "target": "output", "expected": "png"}],
                  "applies_to": "node_output", "version": 0}
    return {"skills/blender_render.md": skill_text, "evals/render_check.json": json.dumps(evaluation)}


@pytest.fixture(autouse=True)
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    return tmp_path


def test_installing_a_draft_skill_names_what_is_missing():
    draft = _skill(procedure="")
    why = skill_store.parse("blender_render", draft).reasons
    assert why, "시험의 전제 — 이 스킬은 초안이어야 한다"
    bundles.save(_definition(), _members(draft), create=True)
    with pytest.raises(bundles.BundleConflict) as caught:
        bundles.install("cad-kit", base_version=1)
    message = str(caught.value)
    assert message.startswith("Finish all Bundle members before installing: ")
    assert f"skills/blender_render.md: finish this skill ({', '.join(why)})" in message
    assert bundles._state("cad-kit") is None


def test_updating_an_installed_bundle_with_a_draft_names_what_is_missing():
    bundles.save(_definition(), _members(_skill()), create=True)
    bundles.install("cad-kit", base_version=1)
    payload = bundles.load("cad-kit")
    draft = _skill(checks="")
    why = skill_store.parse("blender_render", draft).reasons
    payload["members"]["skills/blender_render.md"] = draft
    before = bundles.installed("cad-kit")
    with pytest.raises(bundles.BundleConflict) as caught:
        bundles.save(**payload, base_version=1)
    message = str(caught.value)
    assert message.startswith("Finish all Bundle members before updating an installed Bundle: ")
    assert all(reason in message for reason in why)
    assert bundles.installed("cad-kit") == before


def test_a_finished_bundle_reports_no_reasons():
    payload = {"manifest": {**_definition(), "skills": ["./skills/blender_render.md"], "evals": ["./evals/render_check.json"]},
               "members": _members(_skill())}
    assert bundles.reasons(payload) == []


@pytest.mark.parametrize("path, fixed", [
    ("skills/blender-hardware-render.md", "blender_hardware_render.md"),
    ("skills/cad-tools/blender-render.md", "blender_render.md"),
    ("evals/render-check.json", "render_check.json"),
])
def test_a_hyphenated_member_file_name_is_refused_with_the_name_to_use(path, fixed):
    with pytest.raises(bundles.BundleError, match=f"rename .* to {fixed}"):
        bundles.member_path(path)


@pytest.mark.parametrize("path", [
    "", ".", "/", "./", "skills/Blender-Render.md", "skills/../x.md", "skills/a b.md",
    "skills/render-check.json", "evals/blender-render.md", "skills//render-pass.md",
])
def test_other_bad_member_paths_keep_the_plain_error(path):
    with pytest.raises(bundles.BundleError, match=r"^Invalid Bundle member path$"):
        bundles.member_path(path)


def test_hyphenated_member_with_mismatched_kind_keeps_plain_error():
    with pytest.raises(bundles.BundleError, match=r"^Invalid Bundle member path$"):
        bundles.member_path("skills/blender-render.md", kind="evals")


def test_hyphenated_folders_and_underscored_names_are_accepted():
    assert bundles.member_path("./skills/cad-tools/blender_hardware_render.md") == "skills/cad-tools/blender_hardware_render.md"
