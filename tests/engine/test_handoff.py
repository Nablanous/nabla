"""핸드오프 봉투와 산출물 (D108 · M2)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.executor.adapters.mock import MockAdapter
from backend.executor.output_parser import ParsedOutput

from _m2_helpers import edge, events_of, make_runner, node, run, team


def _handoff_team():
    a = node("researcher", role={"title": "Researcher", "scope": "prior art"})
    b = node("implementer", role={"title": "Implementer"})
    e = edge("researcher", "implementer")
    e["transfer"]["payload"] = "handoff"
    e["handoff"] = {"goal": "Implement the plan", "done_criteria": "tests pass",
                    "inputs": ["the plan"], "expects_reply": False}
    return team([a, b], [e], "implementer")


def _prompt_of(out, nid):
    return next(e["prompt_composed"] for e in out["node_executions"] if e["node"] == nid)


def test_handoff_envelope_is_rendered_in_downstream_prompt(tmp_path):
    out, r = run(_handoff_team(), tmp_path)
    p = _prompt_of(out, "implementer")
    assert "[nabla:handoff] from Researcher (node researcher)" in p
    assert "Goal: Implement the plan" in p
    assert "Done when: tests pass" in p
    assert "Inputs (declared): the plan" in p
    assert "researcher prose answer" in p          # 상류 출력 본문이 Inputs 아래에 있다
    assert "[산출물 폴더]" in p                       # 자기 artifacts 경로 안내


def test_handoff_object_alone_triggers_envelope(tmp_path):
    s = _handoff_team()
    s["graph"]["edges"][0]["transfer"]["payload"] = "full"   # payload 는 full 이지만 handoff 객체가 있다
    out, r = run(s, tmp_path)
    assert "[nabla:handoff]" in _prompt_of(out, "implementer")


@pytest.mark.parametrize("payload,brief,structured", [
    (None, False, False), ("full", False, False), ("structured_json", False, True),
    ("full", True, True), ("structured_json", True, True), ("handoff", False, True),
])
@pytest.mark.parametrize("reasoning", [None, True, False])
@pytest.mark.parametrize("identity", [None, True, False])
def test_visibility_in_plain_and_enveloped_output(tmp_path, payload, brief, structured, reasoning, identity):
    """두 스위치가 독립적이다. 일반 full은 파싱에 성공해도 원문, 봉투는 구조화 값을 쓴다."""
    runner = make_runner(_handoff_team(), tmp_path)
    transfer = {"mode": "relay"}
    if payload is not None:
        transfer["payload"] = payload
    visibility = {k: v for k, v in (("reasoning", reasoning), ("source_identity", identity)) if v is not None}
    if visibility:
        transfer["visibility"] = visibility
    link = edge("researcher", "implementer", transfer=transfer)
    if brief:
        link["handoff"] = {"goal": "Check"}
    value = {"Reasoning": "detail", "items": [[{"thinking": ["step"], "answer": "keep"}],
                                            {"nested": {"RATIONALE": "why", "other": 2}}]}
    raw = "Preamble\n" + json.dumps(value)
    runner.outputs["researcher"] = ParsedOutput("structured_json", value, True, raw)
    block = runner._shape_upstream("researcher", link, anon_label="Candidate A")
    head, body = block.split("\n", 1)
    envelope = brief or payload == "handoff"
    assert head.startswith("[nabla:handoff]") is envelope
    assert ("researcher" in head) is (identity is not False)
    assert ("Researcher" in head) is (envelope and identity is not False)
    assert ("Candidate A" in head) is (identity is False)
    if structured:
        expected = {"items": [[{"answer": "keep"}], {"nested": {"other": 2}}]} if reasoning is False else value
        assert json.loads(body.removeprefix("Inputs:\n")) == expected
    else:
        assert body == raw
    assert "Preamble\n" + json.dumps(value) == raw  # 원 출력은 다음 엣지에서도 그대로다.


@pytest.mark.parametrize("payload", ["full", "structured_json", "handoff"])
@pytest.mark.parametrize("contract", ["prose", "structured_json"])
def test_unstructured_body_is_never_redacted_by_visibility(tmp_path, payload, contract):
    runner = make_runner(_handoff_team(), tmp_path)
    link = edge("researcher", "implementer", transfer={
        "mode": "relay", "payload": payload, "visibility": {"reasoning": False, "source_identity": False},
    })
    raw = 'researcher wrote "thinking" in prose'
    prose = contract == "prose"
    runner.outputs["researcher"] = ParsedOutput(contract, raw if prose else None, prose, raw)
    runner._last_status["researcher"] = {"status": "failed", "error": "error from researcher"}
    block = runner._shape_upstream("researcher", link)
    assert block.endswith(raw)
    assert "status=failed" in block and "error from researcher" not in block
    assert "researcher" not in block.removesuffix(raw)


def test_artifacts_are_detected_and_listed_downstream(tmp_path):
    class Writer(MockAdapter):
        def __init__(self, entry, runner_ref):
            super().__init__(entry)
            self._runner_ref = runner_ref

        async def call(self, prompt, node_spec, workspace_dir, **kw):
            r = self._runner_ref["r"]
            if node_spec["id"] == "researcher":
                d = r._node_artifacts_dir("researcher")
                (d / "spec-plan.md").write_text("# plan", encoding="utf-8")
            return await super().call(prompt, node_spec, workspace_dir, **kw)

    ref: dict = {}
    import asyncio

    r = make_runner(_handoff_team(), tmp_path, factory=lambda e: Writer(e, ref))
    ref["r"] = r
    out = asyncio.run(r.run())
    arts = [e for e in events_of(r) if e["event"] == "artifact"]
    assert len(arts) == 1 and arts[0]["kind"] == "spec" and arts[0]["node"] == "researcher"
    assert out["artifacts"][0]["rel"] == "spec-plan.md"
    p = _prompt_of(out, "implementer")
    assert "Artifacts:" in p and "spec-plan.md" in p
    end = next(e for e in events_of(r) if e["event"] == "node_end" and e["node"] == "researcher")
    assert end["artifacts"] and end["artifacts"][0].endswith("spec-plan.md")


def test_handoff_truncation_is_recorded(tmp_path):
    s = _handoff_team()
    s["graph"]["edges"][0]["transfer"]["cap"] = 10
    out, r = run(s, tmp_path)
    assert out["outcome"]["truncated"] and out["outcome"]["truncated"][0]["cap"] == 10
