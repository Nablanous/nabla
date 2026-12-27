"""번들이 들이는 모델 선언은 폼 등록과 같은 검증을 지난다(D117, 감사 S-1).

`storage.merge_models` 가 검증 없이 append 하던 때는 남이 만든 `.nabla.zip` 하나로 아무 실행 선언(`command`·`cli.args`)이
카탈로그에 들어갔다. 거절은 **자산을 쓰기 전에** 일어나야 한다 — 뒤에서 거절하면 앞서 쓴 자산이 반쪽 import 로 남는다.
"""
from __future__ import annotations

import io
import json
import zipfile

import pytest

from backend import bundle, storage

GOOD = {"id": "ext-good", "interface": "cli", "adapter": "external", "command": "echo",
        "cli": {"args": ["{prompt}"]}, "cli_model": "m", "submodels": ["m"], "source": "builtin"}
BAD = {"id": "ext-bad", "interface": "cli", "command": "echo"}      # 어댑터·기본 모델이 없다


@pytest.fixture
def reg(tmp_path, monkeypatch):
    d = tmp_path / "registry"
    (d / "souls").mkdir(parents=True)
    (d / "models.json").write_text("[]\n", encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: d)
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    (tmp_path / "structures").mkdir(parents=True)
    return d


def _bundle(models: list[dict]) -> bytes:
    struct = {"meta": {"id": "imp", "name": "imp", "version": 1, "status": "draft",
                       "task_tags": ["general"], "description": "x"},
              "graph": {"nodes": [{"id": "a", "model": {"id": models[0]["id"]}, "role_prompt": "x",
                                   "skills": [], "rubric": None, "soul": "s.md", "output_contract": "prose"}],
                        "edges": [], "parallel_groups": [], "final_output": "a"},
              "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 1}}
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as z:
        z.writestr("manifest.json", json.dumps({"kind": "architecture", "format_version": 1}))
        z.writestr("structure.json", json.dumps(struct))
        z.writestr("models_required.json", json.dumps(models))
        z.writestr("registry/souls/s.md", "# soul")
    return bio.getvalue()


def test_invalid_model_rejects_the_whole_import_before_any_write(reg):
    with pytest.raises(ValueError) as exc:
        bundle.import_bundle_zip(_bundle([BAD]))
    assert "ext-bad" in str(exc.value)
    assert json.loads((reg / "models.json").read_text(encoding="utf-8")) == []
    assert not (reg / "souls" / "s.md").exists(), "거절 전에 자산이 쓰였다 — 반쪽 import"


def test_invalid_model_is_reported_in_dry_run_too(reg):
    with pytest.raises(ValueError):
        bundle.import_bundle_zip(_bundle([BAD]), dry_run=True)


def test_valid_model_is_added_as_a_user_entry(reg):
    res = bundle.import_bundle_zip(_bundle([GOOD]))
    assert res["added_models"] == ["ext-good"]
    rows = json.loads((reg / "models.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in rows] == ["ext-good"]
    assert rows[0]["source"] == storage.USER_SOURCE, "번들이 내장 표시를 주장하면 화면에서 못 지운다"


def test_merge_models_never_touches_existing_rows(reg):
    (reg / "models.json").write_text(json.dumps([{"id": "ext-good", "note": "local"}]), encoding="utf-8")
    assert storage.merge_models([GOOD, BAD | {"id": "ext-good"}]) == []
    assert json.loads((reg / "models.json").read_text(encoding="utf-8")) == [{"id": "ext-good", "note": "local"}]
