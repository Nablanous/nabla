"""과제 절의 산출물 안내는 쓸 수 있는 실행체에게만 준다 (R-3, 실모델 run 82b3d2feaf65).

계획 권한 run 은 "[계획 모드] 파일을 만들지 마라" 와 "[산출물 폴더] 여기 써라" 를 한 프롬프트에 같이 받았고, 파일 도구가
없는 API 종합자는 답 본문에 존재하지 않는 산출물 경로를 적었다. 계획 권한이면 쓰기 안내·스테이징을 빼고(상류 사본
읽기 안내는 남긴다), API 어댑터에는 산출물 안내·사본을 아예 주지 않는다.
"""
from __future__ import annotations

from pathlib import Path

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team


def _prompt(out: dict, nid: str) -> str:
    return next(e["prompt_composed"] for e in out["node_executions"] if e["node"] == nid)


def test_a_full_permission_cli_node_gets_the_artifact_folder(tmp_path):
    out, _ = run(team([node("a"), node("b")], [edge("a", "b")], "b"), tmp_path)
    assert "[산출물 폴더]" in _prompt(out, "b")


def test_a_plan_run_gets_no_write_guidance(tmp_path):
    out, _ = run(team([node("a"), node("b")], [edge("a", "b")], "b"), tmp_path, permission="plan")
    p = _prompt(out, "b")
    assert "[계획 모드]" in p and "[산출물 폴더]" not in p


def test_a_node_that_names_a_write_permission_is_capped_in_a_plan_run(tmp_path):
    """plan run 은 천장이다(D119, D116 열린 정책 a) — 노드가 edits·full 을 명시해도 그 노드는 plan 으로 돈다.
    예전 판(D108 이 여기서도 이겼다)은 이 노드에 산출물 폴더를 줬고, 그래서 "[계획 모드] 파일을 만들지 마라" 와 "[산출물 폴더]
    여기 써라" 가 한 프롬프트에 섞였다. 어댑터 플래그는 tests/engine/test_plan_run_ceiling.py 가 잰다."""
    s = team([node("a", permission="edits"), node("b")], [edge("a", "b")], "b")
    out, _ = run(s, tmp_path, permission="plan")
    for nid in ("a", "b"):
        assert "[산출물 폴더]" not in _prompt(out, nid) and "[계획 모드]" in _prompt(out, nid)


def test_a_plan_run_still_points_at_the_upstream_copies_for_reading(tmp_path):
    class Writer(MockAdapter):
        async def call(self, prompt, node_spec, ws, **kw):
            if node_spec["id"] == "a":
                (Path(ws) / "artifacts").mkdir(exist_ok=True)
                (Path(ws) / "artifacts" / "notes.md").write_text("n", encoding="utf-8")
            return await super().call(prompt, node_spec, ws, **kw)

    # a 는 full(쓸 수 있는 노드), b 는 계획 노드 — b 는 a 의 사본을 읽으라는 안내만 받는다
    s = team([node("a", permission="full"), node("b", permission="plan")], [edge("a", "b")], "b")
    out, _ = run(s, tmp_path, factory=lambda e: Writer(e))
    assert "[산출물 폴더]" in _prompt(out, "a")
    pb = _prompt(out, "b")
    assert "[산출물 폴더]" not in pb and "[상류 산출물]" in pb and "notes.md" not in pb.split("[상류 산출물]")[0]


def test_an_api_node_gets_no_artifact_guidance(tmp_path):
    s = team([node("a"), node("syn", model={"id": "deepseek-api"})], [edge("a", "syn")], "syn")
    out, _ = run(s, tmp_path)
    p = _prompt(out, "syn")
    assert "[산출물 폴더]" not in p and "[상류 산출물]" not in p
    assert "### 원 질문(Query)" in p
