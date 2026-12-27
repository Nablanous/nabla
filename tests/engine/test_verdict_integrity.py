"""판정 노드의 답이 정확한 출처가 아니면 그 판정으로 루프·분기를 닫지 않는다 (D116).

정확한 출처 = headless 어댑터·사람·세션 저장소 리더(`confidence: exact`). PTY 화면 스크랩은 근사다 — 실모델 run
82b3d2feaf65 에서 스크랩이 되비친 프롬프트 속 스키마를 판정으로 넘겼다. 조건이 참조하는 노드(판정 노드)의 답이
근사면: 루프는 돌지도 닫히지도 않고 미해결로 남으며, 정방향 분기는 열리지 않고 미해결로 남는다(종료 코드 1).
"""
from __future__ import annotations

import asyncio
import json

import pytest

from backend.executor import team_runner
from backend.executor.adapters.base import AdapterResult
from backend.executor.sessions import PtySession

from _m2_helpers import edge, make_runner, node, team

_ROW = {"id": "fake", "name": "Fake TUI", "detect": "claude", "launch": ["fake-tui"], "inject": "argv"}
PASS = json.dumps({"verdict": "pass", "feedback": "ok"})
FAIL = json.dumps({"verdict": "fail", "feedback": "redo"})


class FakePty(PtySession):
    """노드마다 답과 confidence 를 정해 준다 — 실제 TUI 없음."""
    answers: dict[str, str] = {}
    confidence: dict[str, str] = {}

    async def send(self, prompt, node_spec, workspace_dir, **kw):
        nid = node_spec["id"]
        self.calls += 1
        res = AdapterResult(text=type(self).answers.get(nid, f"{nid} answer"), duration=0.0, tokens={})
        res.confidence = type(self).confidence.get(nid, "exact")
        res.answer_source = "claude-jsonl" if res.confidence == "exact" else None
        return res

    def close(self):
        return None


@pytest.fixture
def fake_pty(monkeypatch):
    FakePty.answers, FakePty.confidence = {}, {}
    monkeypatch.setattr(team_runner, "PtySession", FakePty)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda agent_ref, entry: _ROW)
    return FakePty


def _pty(nid, **extra):
    return node(nid, transport="pty", harness_mode="inherit", **extra)


def _verifier():
    return _pty("verifier", output_contract="structured_json",
                output_schema={"verdict": "pass|fail", "feedback": "str"})


def test_a_scraped_verdict_does_not_close_the_rework_loop(tmp_path, fake_pty):
    fake_pty.answers["verifier"] = PASS
    fake_pty.confidence["verifier"] = "high"            # 스크랩의 근사 — 겉보기엔 pass
    s = team([_pty("worker"), _verifier()],
             [edge("worker", "verifier"),
              edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=2)],
             "worker")
    out = asyncio.run(make_runner(s, tmp_path).run())
    assert out["loop_counts"].get("verifier->worker", 0) == 0
    un = out["outcome"]["unresolved"]
    assert un and un[0]["checker"] == "verifier" and "screen scrape" in un[0]["gap"]
    ex = next(e for e in out["node_executions"] if e["node"] == "verifier")
    assert ex["confidence"] == "high"


def test_a_scraped_verdict_does_not_open_a_forward_branch(tmp_path, fake_pty):
    fake_pty.answers["verifier"] = PASS
    fake_pty.confidence["verifier"] = "low"
    s = team([_pty("worker"), _verifier(), node("report")],
             [edge("worker", "verifier"), edge("verifier", "report", condition="output.verdict == 'pass'")],
             "report")
    s["graph"]["final_outputs"] = ["report", "verifier"]
    out = asyncio.run(make_runner(s, tmp_path).run())
    assert "report" in out["skipped_nodes"]
    assert out["branches"] == {"verifier->report": False}
    un = out["outcome"]["unresolved"]
    assert len(un) == 1 and un[0]["kind"] == "branch" and un[0]["checker"] == "verifier"


class FailingPty(FakePty):
    """판정자가 벤더 오류로 턴을 닫았다(실모델 run 4ad8626a2503 의 kimi 403) — 실패한 PTY 결과도 exact 가 아니다."""

    async def send(self, prompt, node_spec, workspace_dir, **kw):
        if node_spec["id"] == "verifier":
            res = AdapterResult(text="", duration=0.0, ok=False,
                                error="kimi-wire: provider.auth_error: 403 no access")
            res.confidence = "none"
            res.answer_source = "kimi-wire"
            return res
        return await super().send(prompt, node_spec, workspace_dir, **kw)


def test_a_failed_checker_is_reported_as_failed_not_as_a_screen_scrape(tmp_path, monkeypatch):
    monkeypatch.setattr(team_runner, "PtySession", FailingPty)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda agent_ref, entry: _ROW)
    s = team([_pty("worker"), _verifier(), node("report")],
             [edge("worker", "verifier"), edge("verifier", "report"),
              edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=1)],
             "report")
    s["policy"]["on_node_failure"] = "skip"
    out = asyncio.run(make_runner(s, tmp_path).run())
    un = out["outcome"]["unresolved"]
    assert un and un[0]["checker"] == "verifier"
    assert "failed" in un[0]["gap"] and "403" in un[0]["gap"] and "screen scrape" not in un[0]["gap"]


def test_an_exact_pty_verdict_is_a_normal_verdict(tmp_path, fake_pty):
    fake_pty.answers["verifier"] = FAIL
    s = team([_pty("worker"), _verifier()],
             [edge("worker", "verifier"),
              edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=1)],
             "worker")
    out = asyncio.run(make_runner(s, tmp_path).run())
    assert out["loop_counts"]["verifier->worker"] == 1        # 정확한 fail 은 재작업을 연다
    assert out["outcome"]["unresolved"][0].get("kind") is None  # 상한 소진의 미해결(분기 기록 아님)


def test_resume_keeps_the_scraped_origin_of_a_restored_verdict(tmp_path):
    s = team([node("worker"), node("verifier", output_contract="structured_json",
                                   output_schema={"verdict": "pass|fail", "feedback": "str"}),
              node("report")],
             [edge("worker", "verifier"), edge("verifier", "report", condition="output.verdict == 'pass'")],
             "report")
    s["graph"]["final_outputs"] = ["report", "verifier"]
    prev = {"run_id": "old", "loop_counts": {}, "node_executions": [
        {"node": "worker", "iteration": 1, "status": "ok", "output_raw": "w"},
        {"node": "verifier", "iteration": 1, "status": "ok", "output_raw": PASS,
         "output_parsed": json.loads(PASS), "transport": "pty", "confidence": "low"},
    ]}
    out = asyncio.run(make_runner(s, tmp_path, resume_from=prev).run())
    assert "report" in out["skipped_nodes"], "옛 run 의 스크랩 판정이 재개에서 exact 로 둔갑했다"
    assert out["outcome"]["unresolved"][0]["kind"] == "branch"


class FailingPtyWithText(FakePty):
    """실패로 닫힌 턴이 판정처럼 보이는 텍스트를 남기고, 출처까지 exact 라고 적힌 최악의 경우(2차 감사 테스트 품질 — 위의
    FailingPty 는 빈 텍스트만 내서 '실패한 호출의 텍스트가 판정이 된다'(V2-E-1)를 잡지 못했다)."""

    async def send(self, prompt, node_spec, workspace_dir, **kw):
        if node_spec["id"] == "verifier":
            res = AdapterResult(text=json.dumps({"verdict": "pass", "feedback": "ok"}), duration=0.0, ok=False,
                                error="kimi-wire: provider.auth_error: 403 no access")
            res.confidence = "exact"
            res.answer_source = "kimi-wire"
            return res
        return await super().send(prompt, node_spec, workspace_dir, **kw)


def test_a_failed_checker_with_a_pass_looking_exact_text_does_not_close_the_loop(tmp_path, monkeypatch):
    monkeypatch.setattr(team_runner, "PtySession", FailingPtyWithText)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda agent_ref, entry: _ROW)
    s = team([_pty("worker"), _verifier(), node("report")],
             [edge("worker", "verifier"), edge("verifier", "report"),
              edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=1)],
             "report")
    s["policy"]["on_node_failure"] = "skip"
    out = asyncio.run(make_runner(s, tmp_path).run())
    un = out["outcome"]["unresolved"]
    assert un and un[0]["checker"] == "verifier", "실패한 호출의 판정 텍스트가 루프를 닫았다"
    assert out["outcome"]["verifier_verdict"] != "pass"
