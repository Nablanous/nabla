"""수정 루프 2 — 수확 위생 · 상류 inputs 선복사 (실팀 run 8cfc2db7239b 후속).

실팀에서 구현자가 pytest 를 돌리자 `__pycache__`·`.pytest_cache` 가 산출물로 거둬졌고, 디버거는
상류 산출물을 자기 손으로 절대 경로에서 복사해 왔다. 이제 캐시·바이트코드는 수확에서 빠지고,
러너가 직접 상류 산출물의 사본을 하류 작업 폴더의 `inputs/<상류>/`(산출물 폴더의 형제)에 넣어 준다. 전부 mock.
"""
from __future__ import annotations

from pathlib import Path

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, events_of, node, run, team


class Writer(MockAdapter):
    """researcher 는 산출물과 캐시 잡동사니를, implementer 는 코드 한 파일을 스테이징에 남긴다."""

    def __init__(self, entry, seen: dict):
        super().__init__(entry)
        self._seen = seen

    async def call(self, prompt, node_spec, workspace_dir, **kw):
        nid = node_spec["id"]
        cwd = Path(workspace_dir)
        staging = cwd / "artifacts"
        staging.mkdir(parents=True, exist_ok=True)
        # 상류 사본은 스테이징의 **형제** `inputs/` 에 있어야 한다(수정 루프 3 — pytest 중복 수집 방지)
        inputs = sorted(p.relative_to(cwd).as_posix() for p in (cwd / "inputs").rglob("*") if p.is_file())             if (cwd / "inputs").is_dir() else []
        self._seen[nid] = {"prompt": prompt, "inputs_at_call": inputs,
                           "inputs_inside_staging": (staging / "inputs").exists()}
        if nid == "researcher":
            (staging / "spec.md").write_text("# spec", encoding="utf-8")
            (staging / "__pycache__").mkdir(exist_ok=True)
            (staging / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"\x00")
            (staging / ".pytest_cache" / "v").mkdir(parents=True, exist_ok=True)
            (staging / ".pytest_cache" / "v" / "nodeids").write_text("[]", encoding="utf-8")
            (staging / "notes.pyc").write_bytes(b"\x00")
        if nid == "implementer":
            (staging / "impl.py").write_text("print(1)\n", encoding="utf-8")
        return await super().call(prompt, node_spec, workspace_dir, **kw)


def _chain():
    a = node("researcher", role={"title": "Researcher"})
    b = node("implementer", role={"title": "Implementer"})
    e = edge("researcher", "implementer")
    e["transfer"]["payload"] = "handoff"
    e["handoff"] = {"goal": "Implement"}
    return team([a, b], [e], "implementer")


def test_harvest_skips_caches_and_bytecode(tmp_path):
    seen: dict = {}
    out, r = run(_chain(), tmp_path, factory=lambda e: Writer(e, seen))
    assert out["status"] == "completed"
    rels = sorted(a["rel"] for a in out["artifacts"] if a["node"] == "researcher")
    assert rels == ["spec.md"], rels
    harvested = r._node_artifacts_dir("researcher")
    assert not (harvested / "__pycache__").exists()
    assert not (harvested / ".pytest_cache").exists()
    assert not (harvested / "notes.pyc").exists()
    arts = [e for e in events_of(r) if e["event"] == "artifact" and e["node"] == "researcher"]
    assert [Path(a["path"]).name for a in arts] == ["spec.md"]


def test_upstream_artifacts_are_staged_as_inputs_and_not_reharvested(tmp_path):
    seen: dict = {}
    out, r = run(_chain(), tmp_path, factory=lambda e: Writer(e, seen))
    # 하류가 도는 시점에 상류 사본이 자기 스테이징 안에 이미 있다(캐시 잡동사니는 안 따라온다)
    assert seen["implementer"]["inputs_at_call"] == ["inputs/researcher/spec.md"]
    assert seen["implementer"]["inputs_inside_staging"] is False       # 산출물 폴더 안이 아니다
    p = seen["implementer"]["prompt"]
    assert "(local copy: inputs/researcher/spec.md)" in p
    assert "inputs/researcher/ (1개)" in p
    # 사본은 하류의 산출물로 거두지 않는다
    impl = sorted(a["rel"] for a in out["artifacts"] if a["node"] == "implementer")
    assert impl == ["impl.py"], impl
    assert not (r._node_artifacts_dir("implementer") / "inputs").exists()
