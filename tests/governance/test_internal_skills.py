"""Skill의 비공개 표지는 모든 출구에서 지켜야 한다. 실제 내부 이름은 파일에서만 수집한다.

Del 의 스킬 글(`agents/del/skills`)을 거치는 출구 · Del 의 카탈로그 · 추적되는 `agents/` 파일을 재는 절반은 Del 의 시험 자리
`tests/del_harness/test_del_internal_skills.py` 에 있다 — 이 파일은 Del 을 부르지도 `agents/` 를 읽지도 않아 Del 이 빠진 판에서도 돈다.
"""
from __future__ import annotations

import hashlib
import io
import json
import subprocess
import tarfile

import pytest
from fastapi.testclient import TestClient

from _paths import REPO_ROOT
from backend import bootstrap, bundle, skill_store
from scripts import build_seed
from scripts.internal_skills import sanitize_capture

FIELDS = {"name": "private_sample", "description": "A synthetic privacy check", "when_to_use": "검사할 때",
          "tools": "None", "title": "Privacy check", "task": "파일을 확인한다.", "procedure": "표지를 읽는다.", "checks": "공유를 거절한다."}
PUBLIC = skill_store.compose(FIELDS)
INTERNAL = skill_store.compose({**FIELDS, "visibility": "internal"})
UNKNOWN = [b"---\nvisibility: internal\n", b"---\nvisibility: internal\nvisibility: public\n---\nbody",
           b"---\nvisibility: internal\n  nested: public\n---\nbody", b"body\nvisibility: public\n", b"\xff\xfe",
           b"x" * (skill_store.MAX_FILE_BYTES + 1)]


@pytest.fixture(scope="module")
def archived_source(tmp_path_factory):
    """`build_seed.build()` 가 읽는 추적 경로만 HEAD 에서 보관 사본으로 푼다(`runtime/` · `frontend/` 등 4,500개 불필요 파일 제외)."""
    source = tmp_path_factory.mktemp("private-skill-source")
    paths = ["registry", "pyproject.toml", "desktop/release-hygiene.json"]
    if (REPO_ROOT / "agents").is_dir():
        paths.append("agents")
    blob = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "archive", "--format=tar", "HEAD", "--", *paths],
        capture_output=True,
        check=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        tar.extractall(source, filter="data")
    return source


def test_public_bytes_and_internal_editor_round_trip():
    assert "visibility:" not in PUBLIC
    parsed = skill_store.parse("private_sample", INTERNAL)
    assert not parsed.draft and "unknown_key:visibility" not in parsed.notes
    assert skill_store.visibility_of(parsed) == "internal"
    assert skill_store.compose(skill_store.fields_of(parsed), parsed.head) == INTERNAL
    assert skill_store.compose({**skill_store.fields_of(parsed), "visibility": "public"}, parsed.head) == PUBLIC
    bad = skill_store.parse("private_sample", INTERNAL.replace("visibility: internal", "visibility: invalid"))
    assert "bad_visibility" in bad.notes and skill_store.visibility_of(bad) == "internal"
    assert "visibility: internal" in skill_store.compose(skill_store.fields_of(bad), bad.head)


def test_the_overlay_sweep_catches_an_internal_doc(archived_source, tmp_path):
    overlay = tmp_path / "overlay" / "registry" / "skills"
    overlay.mkdir(parents=True)
    (overlay / "private_sample.md").write_bytes(INTERNAL.encode())
    with pytest.raises(build_seed.SeedBuildError, match="internal skills cannot be shipped"):
        build_seed.build(archived_source, tmp_path / "out", overlay=overlay.parent.parent)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("data,reason", [(INTERNAL.encode(), "internal"), (UNKNOWN[0], "unknown"), (None, "missing")])
def test_a_team_export_preserves_references_by_refusing_private_or_missing_skills(tmp_path, monkeypatch, data, reason):
    registry = tmp_path / "registry" / "skills"
    registry.mkdir(parents=True)
    (tmp_path / "registry" / "models.json").write_bytes(b"[]")
    if data is not None:
        (registry / "private_sample.md").write_bytes(data)
    structures = tmp_path / "structures"
    structures.mkdir()
    doc = {"meta": {"id": "privacy_team", "name": "Privacy team"},
           "graph": {"nodes": [{"id": "writer", "skills": ["private_sample.md"]}], "edges": []}, "policy": {}}
    original = json.dumps(doc).encode()
    (structures / "privacy_team.json").write_bytes(original)
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    with pytest.raises(bundle.ExportBlocked, match=f"private_sample.md.*{reason}"):
        bundle.build_bundle_zip("privacy_team")
    from backend.main import app

    response = TestClient(app).get("/api/structures/privacy_team/export")
    assert response.status_code == 409 and reason in response.text
    assert (structures / "privacy_team.json").read_bytes() == original


def test_capture_sanitizes_only_its_isolated_copy(tmp_path):
    root = tmp_path / "capture"
    roster = root / "registry" / "roster"
    roster.mkdir(parents=True)
    skills = root / "registry" / "skills"
    skills.mkdir()
    (skills / "private_sample.md").write_bytes(INTERNAL.encode())
    (skills / "visible.md").write_bytes(PUBLIC.encode())
    (roster / "writer.json").write_bytes(json.dumps({"id": "writer", "harness": {"skills": ["private_sample.md", "visible.md"]}}).encode())
    assert sanitize_capture(root) == ["private_sample.md"]
    assert (skills / "visible.md").exists() and not (skills / "private_sample.md").exists()
    assert json.loads((roster / "writer.json").read_bytes())["harness"]["skills"] == ["visible.md"]
    (root / ".git").write_bytes(b"gitdir: elsewhere")
    with pytest.raises(ValueError, match="checkout"):
        sanitize_capture(root)


def test_capture_removes_private_evals_and_whole_mixed_units(tmp_path, monkeypatch):
    from backend import eval_store, repository_bundle_store as bundles
    from tests.model.test_repository_bundle_store import definition, members
    from tests.surface.test_repository_bundles_api import evaluation

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    (tmp_path / "registry/roster").mkdir(parents=True)
    eval_store.save({**evaluation("private_eval"), "visibility": "internal"}, create=True)
    eval_store.save(evaluation("public_eval"), create=True)
    bundles.save(definition("private-kit"), members(visibility="internal"), create=True)
    bundles.save(definition("public-kit"), members(), create=True)
    path = tmp_path / "registry/roster/writer.json"
    path.write_bytes(json.dumps({"id": "writer", "harness": {"evals": ["private_eval", "public_eval"],
                              "repository_bundles": ["private-kit", "public-kit"]}}).encode())
    assert set(sanitize_capture(tmp_path)) == {"private_eval.json", "private-kit"}
    assert not (tmp_path / "registry/evals/private_eval.json").exists()
    assert not (tmp_path / "registry/repository_bundles/private-kit").exists()
    assert (tmp_path / "registry/repository_bundles/public-kit/manifest.json").exists()
    assert json.loads(path.read_bytes())["harness"] == {"evals": ["public_eval"], "repository_bundles": ["public-kit"]}


@pytest.mark.parametrize("relative", ["registry/evals/sample.json", "registry/repository_bundles/sample/manifest.json"])
def test_seed_cannot_install_unhandled_repository_definitions(tmp_path, relative):
    seed = tmp_path / "seed"
    file = seed / relative
    file.parent.mkdir(parents=True)
    file.write_bytes(b"{}")
    with pytest.raises(bootstrap.SeedError, match="not supported"):
        bootstrap.verify_seed(seed, {"files": {relative: hashlib.sha256(b"{}").hexdigest()}})
    assert not (tmp_path / "data").exists()
