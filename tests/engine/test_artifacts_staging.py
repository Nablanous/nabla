"""산출물 스테이징 → 회수, 노드별 permission 오버라이드 (검토 루프 1 · 실팀 run 7c5736f803d8 후속).

실팀에서 claude 가 run 폴더의 `artifacts/<node>/`(cwd 밖)에 쓰기를 거부당했다. 이제 노드는
**자기 cwd 안**의 스테이징에 쓰고, 러너가 끝난 뒤 run 폴더로 거둔다. 하류 핸드오프와 run.json
은 거둔 경로를 본다. 전부 mock.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, events_of, make_runner, node, run, team


class StagingWriter(MockAdapter):
    """researcher 가 프롬프트가 안내한 **작업 폴더 안** 스테이징에 파일을 남긴다."""

    def __init__(self, entry, seen: dict):
        super().__init__(entry)
        self._seen = seen

    async def call(self, prompt, node_spec, workspace_dir, **kw):
        self._seen[node_spec["id"]] = {"cwd": Path(workspace_dir), "permission": kw.get("permission"),
                                       "prompt": prompt}
        if node_spec["id"] == "researcher":
            staging = Path(workspace_dir) / "artifacts"
            staging.mkdir(parents=True, exist_ok=True)
            (staging / "spec-plan.md").write_text("# plan", encoding="utf-8")
        return await super().call(prompt, node_spec, workspace_dir, **kw)


def _handoff_team(**impl_extra):
    a = node("researcher", role={"title": "Researcher"})
    b = node("implementer", role={"title": "Implementer"}, **impl_extra)
    e = edge("researcher", "implementer")
    e["transfer"]["payload"] = "handoff"
    e["handoff"] = {"goal": "Implement", "done_criteria": "tests pass"}
    return team([a, b], [e], "implementer")


def test_prompt_names_a_staging_dir_inside_the_node_cwd(tmp_path):
    seen: dict = {}
    out, r = run(_handoff_team(), tmp_path, factory=lambda e: StagingWriter(e, seen))
    assert out["status"] == "completed"
    cwd = seen["researcher"]["cwd"]
    staging = cwd / "artifacts"
    assert str(staging) in seen["researcher"]["prompt"]          # 안내된 경로 = cwd 안
    assert str(r._node_artifacts_dir("researcher")) not in seen["researcher"]["prompt"]


def test_staged_files_are_harvested_into_the_run_dir_and_handed_off(tmp_path):
    seen: dict = {}
    out, r = run(_handoff_team(), tmp_path, factory=lambda e: StagingWriter(e, seen))
    harvested = r._node_artifacts_dir("researcher") / "spec-plan.md"
    assert harvested.is_file() and harvested.read_text(encoding="utf-8") == "# plan"
    arts = [e for e in events_of(r) if e["event"] == "artifact"]
    assert len(arts) == 1 and arts[0]["path"] == str(harvested) and arts[0]["kind"] == "spec"
    assert out["artifacts"][0]["path"] == str(harvested)
    # 하류는 **거둔** 경로(run 폴더)를 본다 — 스크래치는 run 이 끝나면 사라진다
    p = next(e["prompt_composed"] for e in out["node_executions"] if e["node"] == "implementer")
    assert "Artifacts:" in p and str(harvested) in p
    # 스크래치 회수본(nodes/NNN_slug)에는 스테이징을 두 번 복사하지 않는다
    slug_dirs = list((r.run_dir / "nodes").glob("*_researcher"))
    assert slug_dirs and not (slug_dirs[0] / "artifacts").exists()


def test_node_permission_overrides_the_run_permission(tmp_path):
    seen: dict = {}
    struct = _handoff_team(permission="full")
    out, r = run(struct, tmp_path, factory=lambda e: StagingWriter(e, seen), permission="edits")
    assert out["status"] == "completed"
    assert seen["researcher"]["permission"] == "edits"           # run 값
    assert seen["implementer"]["permission"] == "full"           # 노드 오버라이드가 이긴다


def test_node_permission_passes_validation_and_flattening(tmp_path):
    from backend.composite import flatten_structure
    from backend.schema.validator import validate_structure

    from _m2_helpers import REGISTRY

    struct = _handoff_team(permission="plan")
    res = validate_structure(struct, registry_dir=REGISTRY, structure_lookup=lambda _r: None)
    assert res.valid, res.errors
    flat, _w = flatten_structure(struct, lambda _r: None)
    impl = next(n for n in flat["graph"]["nodes"] if n["id"] == "implementer")
    assert impl["permission"] == "plan"


def test_trusted_task_section_is_outside_the_fence_and_upstream_inside(tmp_path):
    from backend.executor.team_runner import UNTRUSTED_FENCE

    out, r = run(_handoff_team(), tmp_path)
    p = next(e["prompt_composed"] for e in out["node_executions"] if e["node"] == "implementer")
    i_task = p.index("## 과제 (Task)")
    i_open = p.index(f"<<<{UNTRUSTED_FENCE}:")
    i_close = p.index(f"<<</{UNTRUSTED_FENCE}:")
    assert i_task < i_open                                        # 과제 절은 펜스 앞(밖)
    assert i_open < p.index("[nabla:handoff]") < i_close          # 상류 봉투는 펜스 안
    assert i_open < p.index("### 상류 입력") < i_close
    assert not (i_open < p.index("[산출물 폴더]") < i_close)
    assert not (i_open < p.index("### 원 질문(Query)") < i_close)


def test_chat_mode_has_no_artifact_guidance_or_staging(tmp_path):
    """채팅(로스터 에이전트 직접 대화)에는 산출물 계약이 없다 — 검토 루프 3 #4(답 끝에 `결과물 경로: …answer.txt`)."""
    seen: dict = {}
    out, r = run(_handoff_team(), tmp_path, factory=lambda e: StagingWriter(e, seen), mode="chat")
    assert out["status"] == "completed"
    for nid in ("researcher", "implementer"):
        assert "[산출물 폴더]" not in seen[nid]["prompt"]
        assert "artifacts" not in seen[nid]["prompt"].split("### 원 질문")[0]
    assert not (r.run_dir / "artifacts").exists()                # 수확도 없다
    assert out["artifacts"] == []
