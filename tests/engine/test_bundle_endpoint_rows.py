"""팀 번들(.nabla.zip)과 모델 카탈로그의 끝점 행 - 끝점은 기계별 설정이라 번들에 실리지 않고, 그 끝점이 없는 기계에서는 깨끗하게 거절된다.

카탈로그가 만드는 합성 행(내장 끝점의 DeepSeek 행, 사용자가 등록한 끝점의 행)은 `registry/models.json` 에 없다. 번들 export 는 팀이 가리킨
모델 중 `models.json` 에 실제로 있는 행만 싣기 때문에 합성 행은 따라가지 않는다 - 끝점의 주소와 키 변수 이름은 그 기계의 설정이고, 다른 기계의
`.env` 에는 그 키가 없다. 이 시험은 그 계약을 잠근다: (1) export 는 깨지지 않고 합성 행을 싣지 않는다, (2) 끝점이 없는 기계의 import 는 모르는
모델이라는 사유로 거절되고 아무것도 쓰지 않는다, (3) 같은 끝점이 등록된 기계에서는 그대로 들어온다.
"""
from __future__ import annotations

import json
import os
import zipfile
import io
from pathlib import Path

import pytest

from backend import bundle, model_catalog, storage

from _paths import REPO_ROOT

USER_ROW = "claude-code-my-gateway"
BUILTIN_ENDPOINT_ROW = "claude-code-deepseek-anthropic"


def _root(root: Path) -> Path:
    (root / "registry").mkdir(parents=True)
    (root / "registry" / "models.json").write_text((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8"), encoding="utf-8")
    (root / "structures").mkdir()
    return root


def _team() -> dict:
    return {
        "meta": {"id": "gw-team", "name": "Gateway team", "status": "draft", "version": 1},
        "graph": {
            "nodes": [
                {"id": "a", "model": {"id": USER_ROW, "submodel": "gw-large"}, "role_prompt": "draft"},
                {"id": "b", "model": {"id": BUILTIN_ENDPOINT_ROW, "submodel": "deepseek-flash"}, "role_prompt": "review"},
                {"id": "c", "model": {"id": "claude-code", "submodel": "claude-sonnet-5-5"}, "role_prompt": "finish"},
            ],
            "edges": [{"from": "a", "to": "b", "transfer": {"mode": "relay", "payload": "full"}},
                      {"from": "b", "to": "c", "transfer": {"mode": "relay", "payload": "full"}}],
            "final_output": "c",
        },
        "policy": {},
    }


def _register(monkeypatch) -> None:
    monkeypatch.setenv("MY_GATEWAY_KEY", "sk-test-not-a-real-key")           # 키 이름이 가리키는 변수 - 값은 시험이 만든 가짜
    model_catalog.register_endpoint({
        "harness": "claude-code", "id": "my-gateway", "label": "My gateway", "base_url": "https://gw.example.com/anthropic",
        "api_key_env": "MY_GATEWAY_KEY", "models": [{"model": "gw-large", "price": {"input": 1, "output": 3}}]})


@pytest.fixture
def roots(tmp_path, monkeypatch):
    """src(끝점이 등록된 기계) / dst(등록 안 된 기계) - 끝점 파일은 루트마다 따로 둔다."""
    src, dst = _root(tmp_path / "src"), _root(tmp_path / "dst")
    monkeypatch.setattr(model_catalog, "_user_path", lambda: Path(os.environ["NABLA_ROOT"]) / "config" / "model-endpoints.json")

    def use(root: Path) -> Path:
        monkeypatch.setenv("NABLA_ROOT", str(root))
        model_catalog.clear_cache()
        return root

    use(src)
    _register(monkeypatch)
    (src / "structures" / "gw-team.json").write_text(json.dumps(_team()), encoding="utf-8")
    return src, dst, use


def test_export_does_not_ship_synthesized_endpoint_rows(roots):
    src, _, use = roots
    use(src)
    raw = {r["id"] for r in json.loads((src / "registry" / "models.json").read_text(encoding="utf-8"))}
    assert {USER_ROW, BUILTIN_ENDPOINT_ROW} <= {r["id"] for r in storage.list_models()}      # 합성 행은 목록에 있고
    assert USER_ROW not in raw and BUILTIN_ENDPOINT_ROW not in raw                           # 파일에는 없다
    data = bundle.build_bundle_zip("gw-team")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        shipped = {m["id"] for m in json.loads(zf.read("models_required.json"))}
    assert shipped == {"claude-code"}                                                        # 파일에 실제로 있는 행만 - 합성 행은 따라가지 않는다
    assert "gw.example.com" not in data.decode("latin-1") and "MY_GATEWAY_KEY" not in data.decode("latin-1")   # 끝점 주소와 키 변수 이름도 번들에 없다


def test_a_machine_without_the_endpoint_refuses_the_import_and_writes_nothing(roots):
    src, dst, use = roots
    use(src)
    data = bundle.build_bundle_zip("gw-team")
    use(dst)
    before = (dst / "registry" / "models.json").read_text(encoding="utf-8")
    with pytest.raises(ValueError) as err:
        bundle.import_bundle_zip(data)
    assert USER_ROW in str(err.value)                                                       # 모르는 모델이라는 사유가 모델 id 와 함께 나온다
    assert storage.get_structure("gw-team") is None
    assert (dst / "registry" / "models.json").read_text(encoding="utf-8") == before


def test_a_machine_with_the_same_endpoint_imports_the_team(roots, monkeypatch):
    src, dst, use = roots
    use(src)
    data = bundle.build_bundle_zip("gw-team")
    use(dst)
    _register(monkeypatch)                                                                   # 같은 끝점을 이 기계에도 등록했다
    res = bundle.import_bundle_zip(data)
    assert res["structure"]["meta"]["id"] == "gw-team" and storage.get_structure("gw-team") is not None
