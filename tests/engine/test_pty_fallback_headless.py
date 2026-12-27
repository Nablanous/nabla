"""PTY 노드의 모델 폴백은 **후보 모델의** TUI 행을 쓰거나 headless 로 돈다 — 원래 에이전트의 TUI 를 다시 띄우지 않는다
(2차 감사 V2-E-14).

TUI 행은 노드의 에이전트(`agent_ref`)로 찾는다. 예전엔 kimi 가 403 으로 실패해 codex 로 폴백하면
`harness_row_for("kimi", codex)` 가 kimi 행을 돌려줘 **kimi TUI 가 다시 떴고**, 기록은 `model: codex` 로 적혔다 — 답한 모델과
기록된 모델이 달랐다(평가자의 `v2_pty_fallback_row.py`). 이제 후보의 행은 러너가 **명령 기준**으로 찾는다
(`harness_row_for(None, cand)`), 띄울 행이나 정확한 답 리더가 없으면 headless 다(D116).
"""
from __future__ import annotations

import asyncio

import pytest

from backend.executor import team_runner
from backend.executor.adapters.base import AdapterResult
from backend.executor.sessions import PtySession

from _m2_helpers import make_runner, node, team

_KIMI = {"id": "kimi", "name": "Kimi TUI", "detect": "kimi", "launch": ["kimi"], "inject": "argv", "yolo": None, "env": {}}
_CODEX = {"id": "codex", "name": "Codex TUI", "detect": "codex", "launch": ["codex"], "inject": "argv", "yolo": None, "env": {}}
_CLAUDE = {"id": "claude", "name": "Claude Code", "detect": "claude", "launch": ["claude"], "inject": "argv", "yolo": None,
           "env": {}}


@pytest.fixture(autouse=True)
def _no_real_tui(monkeypatch):
    """안전망 — 이 파일의 어떤 시험도 실제 TUI 를 띄우지 않는다. 시험마다 가짜 PtySession 으로 바꿔 끼우고, 빠뜨리면 여기서
    멈춘다(ux02 재평가의 첫 탐침이 mock 판정을 빠져나가 실제 claude TUI 를 띄웠다)."""
    def _refuse(*a, **k):
        raise AssertionError("a real TUI (PtySession) would launch here")

    monkeypatch.setattr(team_runner, "PtySession", _refuse)


@pytest.fixture
def cost_calls(monkeypatch):
    """비용 계산에 넘어간 (엔트리 id, 서브모델) — 호출마다(`_invoke`)와 노드 기록(`_record_execution`, 마지막)이 각각 부른다. 시험 모델
    표에는 단가가 없어 `cost_usd` 값으로는 서브모델을 못 재므로 인자를 모은다. 이 시험의 PTY 결과는 토큰이 없어(`{}`) 비용 계산이 단가를 보기 전에
    모름으로 끝나므로(`_call_cost`) 그 입구(`_call_cost`)를 감싼다. **정적 메서드째** 감싼다 — 인스턴스 메서드로 감싸면
    `_invoke` 의 `finally` 에서 인자가 어긋나 예외가 나고 호출이 `failed` 로 기록된다(ux02 X1 재확인의 주의)."""
    calls: list[tuple[str, object]] = []
    real = team_runner.TeamRunner._call_cost

    def spy(model_entry, tokens, submodel=None):
        calls.append((model_entry.get("id"), submodel))
        return real(model_entry, tokens, submodel)

    monkeypatch.setattr(team_runner.TeamRunner, "_call_cost", staticmethod(spy))
    return calls


def _run(tmp_path, monkeypatch, rows):
    made: list[str] = []

    class FakePty(PtySession):
        def __init__(self, row, **kw):
            super().__init__(row, **kw)
            made.append(str(row.get("id")))

        async def send(self, prompt, node_spec, ws, **kw):
            self.calls += 1
            if self.row.get("id") == "kimi":
                r = AdapterResult(text="", duration=0.0, ok=False, error="kimi-wire: provider.auth_error: 403 Forbidden")
            else:
                r = AdapterResult(text=f"answer from the {self.row.get('id')} TUI", duration=0.0, tokens={})
            r.confidence = "exact"
            r.answer_source = f"{self.row.get('id')}-store"
            return r

        def close(self):
            pass

    def row_for(agent_ref, entry):
        if agent_ref:
            return _KIMI if agent_ref == "kimi" else None
        return rows.get((entry or {}).get("command") or (entry or {}).get("id"))

    monkeypatch.setattr(team_runner, "PtySession", FakePty)
    monkeypatch.setattr(team_runner, "harness_row_for", row_for)
    n = node("solver", transport="pty", harness_mode="inherit", agent_ref="kimi", model={"id": "kimi"},
             fallback_models=[{"id": "codex"}])
    out = asyncio.run(make_runner(team([n], [], "solver", policy={"retry_per_node": 1}), tmp_path).run())
    return out, made


def test_a_pty_fallback_launches_the_candidates_own_tui(tmp_path, monkeypatch):
    out, made = _run(tmp_path, monkeypatch, {"codex": _CODEX})
    assert made == ["kimi", "codex"], f"폴백이 원래 에이전트의 TUI 를 다시 띄웠다: {made}"
    assert out["status"] == "completed"
    fb = out["model_fallbacks"]
    assert fb and (fb[0]["from"], fb[0]["to"], fb[0]["reason"]) == ("kimi", "codex", "auth")
    last = out["node_executions"][-1]
    assert last["model"] == "codex" and last["transport"] == "pty"
    assert last["output_raw"] == "answer from the codex TUI" and last["answer_source"] == "codex-store"


def test_a_candidate_without_a_tui_row_falls_back_headless(tmp_path, monkeypatch):
    out, made = _run(tmp_path, monkeypatch, {})
    assert made == ["kimi"], made
    assert out["status"] == "completed"
    last = out["node_executions"][-1]
    assert last["model"] == "codex" and last.get("transport") != "pty"


def test_a_dialog_stop_is_named_as_the_fallback_reason(tmp_path, monkeypatch):
    """PTY 가 대화상자에서 멈춘 실패(`base.DIALOG_ERROR`)는 폴백 사유가 "dialog" 다 — "failure" 로 적으면 화면이 원인을
    보여 주지 못한다(어댑터 인계, 선택 항목)."""
    from backend.executor.adapters.base import DIALOG_ERROR

    made: list[str] = []

    class DialogPty(PtySession):
        def __init__(self, row, **kw):
            super().__init__(row, **kw)
            made.append(str(row.get("id")))

        async def send(self, prompt, node_spec, ws, **kw):
            self.calls += 1
            made.append("send")
            r = AdapterResult(text="", duration=0.0, ok=False, error=f"{DIALOG_ERROR} (trust this folder?)")
            r.confidence = "none"
            return r

        def close(self):
            pass

    monkeypatch.setattr(team_runner, "PtySession", DialogPty)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda agent_ref, entry: _KIMI if agent_ref else None)
    n = node("solver", transport="pty", harness_mode="inherit", agent_ref="kimi", model={"id": "kimi"},
             fallback_models=[{"id": "codex"}])
    out = asyncio.run(make_runner(team([n], [], "solver", policy={"retry_per_node": 2}), tmp_path).run())
    assert made == ["kimi", "send"], f"대화상자에서 멈춘 TUI 에 다시 쳤다: {made}"
    assert out["model_fallbacks"][0]["reason"] == "dialog"


# ── ux02 덧붙임 6 — 터미널로 뜨는 폴백이 모델을 싣지 않으면 기록은 맨 id ─────────────────────────────────────────────
def _fallback_run(tmp_path, monkeypatch, fallback, rows=None):
    """터미널 claude 노드(주 모델은 늘 실패) → 폴백 하나. rows 가 None 이면 실제 하네스 카탈로그 행을 쓴다(codex 는 TUI 로 뜨고
    모델을 싣지 않으며, claude 는 모델을 싣는다 — `hooks.PTY_DIALS`). 가짜 TUI 가 받은 노드의 모델 · 강도를 돌려준다."""
    sent: list[tuple[str, dict, object]] = []

    class FakePty(PtySession):
        async def send(self, prompt, node_spec, ws, **kw):
            self.calls += 1
            model = dict(node_spec.get("model") or {})
            sent.append((str(self.row.get("id")), model, node_spec.get("effort")))
            r = (AdapterResult(text="", duration=0.0, ok=False, error="the main model failed") if model == {"id": "claude-code"}
                 else AdapterResult(text="answer from the fallback", duration=0.0, tokens={}))
            r.confidence = "exact"
            r.answer_source = "store"
            return r

        def close(self):
            pass

    monkeypatch.setattr(team_runner, "PtySession", FakePty)
    if rows is not None:
        monkeypatch.setattr(team_runner, "harness_row_for",
                            lambda agent_ref, entry: rows.get(agent_ref or (entry or {}).get("command")))
    n = node("solver", transport="pty", harness_mode="inherit", agent_ref="claude", model={"id": "claude-code"},
             effort="high", fallback_models=[fallback])
    out = asyncio.run(make_runner(team([n], [], "solver", policy={"retry_per_node": 1}), tmp_path).run())
    assert out["status"] == "completed" and out["model_fallbacks"], out.get("error")
    return out, sent


def test_a_terminal_fallback_that_takes_no_model_is_recorded_by_its_bare_id(tmp_path, monkeypatch, cost_calls):
    out, sent = _fallback_run(tmp_path, monkeypatch, {"id": "codex", "submodel": "gpt-5.6-luna"})
    assert [s[0] for s in sent][-1] == "codex" and set(s[0] for s in sent[:-1]) == {"claude"}, sent
    assert out["model_resolution"]["solver"] == "codex", "codex TUI 는 모델을 싣지 않는다 — 기록이 luna 를 주장하면 안 된다"
    assert sent[-1][1:] == ({"id": "codex"}, None), "TUI 에 넘기는 노드에도 싣지 않는 다이얼은 없다"
    assert out["node_executions"][-1]["model_ref"] == {"id": "codex"}, "노드 기록도 맨 id 와 같은 규칙(TUI 의 답 머리가 읽는다)"
    assert out["call_executions"][-1]["submodel"] is None
    assert cost_calls[-1] == ("codex", None), "노드 기록의 비용도 보내지 않은 서브모델로 셈하지 않는다"
    assert [sub for mid, sub in cost_calls if mid == "codex"] == [None, None], cost_calls      # 호출 하나 + 노드 기록


def test_the_same_fallback_keeps_its_model_when_it_runs_headless(tmp_path, monkeypatch, cost_calls):
    out, sent = _fallback_run(tmp_path, monkeypatch, {"id": "codex", "submodel": "gpt-5.6-luna"}, rows={"claude": _CLAUDE})
    assert {s[0] for s in sent} == {"claude"}, "codex 행이 없으면 headless 로 내려간다"
    assert out["model_resolution"]["solver"] == "codex:gpt-5.6-luna"
    assert out["node_executions"][-1].get("transport") != "pty"
    assert out["node_executions"][-1]["model_ref"] == {"id": "codex", "submodel": "gpt-5.6-luna"}
    assert [sub for mid, sub in cost_calls if mid == "codex"] == ["gpt-5.6-luna", "gpt-5.6-luna"], cost_calls


def test_a_terminal_fallback_that_takes_the_model_keeps_it(tmp_path, monkeypatch, cost_calls):
    out, sent = _fallback_run(tmp_path, monkeypatch, {"id": "claude-code", "submodel": "claude-opus-5-5"})
    assert {s[0] for s in sent} == {"claude"} and sent[-1][1].get("submodel") == "claude-opus-5-5", sent
    assert out["model_resolution"]["solver"] == "claude-code:claude-opus-5-5"
    assert sent[-1][1:] == ({"id": "claude-code", "submodel": "claude-opus-5-5"}, None), "claude 는 모델만 싣는다(강도는 아님)"
    assert out["node_executions"][-1]["model_ref"] == {"id": "claude-code", "submodel": "claude-opus-5-5"}
    assert cost_calls[-1] == ("claude-code", "claude-opus-5-5"), cost_calls


def test_a_mock_run_records_the_terminal_fallback_the_same_way(tmp_path, monkeypatch):
    """mock 실행(`mock_headless` + 이름이 `MockAdapter` 인 어댑터)은 TUI 를 띄우지 않고 headless 로 돌지만 기록은 실제 launch 의
    규칙을 따른다 — 평탄화가 터미널 노드의 값을 mock 과 상관없이 빼는 것과 같다(ux02 재평가의 탐침이 이 모양이었다)."""
    from backend.executor.adapters.mock import MockAdapter as _Mock

    class MockAdapter(_Mock):                 # 이름이 같아야 러너가 mock 으로 본다 — 아니면 실제 TUI 가 뜬다(위 안전망이 막는다)
        async def call(self, prompt, node_spec, ws, **kw):
            if (node_spec.get("model") or {}) == {"id": "claude-code"}:
                return AdapterResult(text="", ok=False, error="the main model failed", duration=0.0)
            return await super().call(prompt, node_spec, ws, **kw)

    n = node("solver", transport="pty", harness_mode="inherit", agent_ref="claude", model={"id": "claude-code"},
             fallback_models=[{"id": "codex", "submodel": "gpt-5.6-luna"}])
    out = asyncio.run(make_runner(team([n], [], "solver", policy={"retry_per_node": 1}), tmp_path,
                                  factory=lambda e: MockAdapter(e), mock_headless=True).run())
    assert out["status"] == "completed" and out["model_fallbacks"]
    assert out["model_resolution"]["solver"] == "codex"
    assert out["node_executions"][-1]["model_ref"] == {"id": "codex"}


# ── ux02 덧붙임 7 — 사전 쿼터 전환 뒤의 세션도 후보의 행으로 ───────────────────────────────────────────────────────
def _proactive_run(tmp_path, monkeypatch, rows=None):
    """터미널 claude 노드의 프로바이더가 임계를 넘어 첫 시도부터 폴백 `{codex, gpt-5.6-luna}` 로 시작한다. 뜬 TUI 행과 받은 노드를
    돌려준다. rows 가 None 이면 실제 하네스 카탈로그 행이다."""
    made: list[str] = []
    sent: list[tuple[str, dict]] = []

    class FakePty(PtySession):
        def __init__(self, row, **kw):
            super().__init__(row, **kw)
            made.append(str(row.get("id")))

        async def send(self, prompt, node_spec, ws, **kw):
            self.calls += 1
            sent.append((str(self.row.get("id")), dict(node_spec.get("model") or {})))
            r = AdapterResult(text="answer", duration=0.0, tokens={})
            r.confidence = "exact"
            r.answer_source = "store"
            return r

        def close(self):
            pass

    monkeypatch.setattr(team_runner, "PtySession", FakePty)
    monkeypatch.setattr(team_runner.TeamRunner, "_provider_over_threshold", lambda self, entry, agent_id=None: entry.get("id") == "claude-code")
    if rows is not None:
        monkeypatch.setattr(team_runner, "harness_row_for",
                            lambda agent_ref, entry: rows.get(agent_ref or (entry or {}).get("command")))
    n = node("solver", transport="pty", harness_mode="inherit", agent_ref="claude", model={"id": "claude-code"},
             fallback_models=[{"id": "codex", "submodel": "gpt-5.6-luna"}])
    out = asyncio.run(make_runner(team([n], [], "solver"), tmp_path).run())
    assert out["status"] == "completed"
    assert [(f["from"], f["to"], f["reason"]) for f in out["model_fallbacks"]] == [("claude-code", "codex", "proactive_quota")]
    return out, made, sent


def test_a_proactive_switch_launches_the_candidates_tui_not_the_agents(tmp_path, monkeypatch, cost_calls):
    out, made, sent = _proactive_run(tmp_path, monkeypatch)
    assert made == ["codex"], f"원래 에이전트의 TUI 가 폴백 모델을 받고 떴다: {made}"
    assert out["model_resolution"]["solver"] == "codex", "codex TUI 는 모델을 싣지 않는다(덧붙임 6)"
    assert out["node_executions"][-1]["transport"] == "pty"
    assert out["node_executions"][-1]["model_ref"] == {"id": "codex"}, "노드 기록도 맨 id 와 같은 규칙"
    assert sent[-1] == ("codex", {"id": "codex"}) and out["call_executions"][-1]["submodel"] is None, "호출 기록 · TUI 에 넘긴 노드도"
    assert cost_calls == [("codex", None), ("codex", None)], "호출과 노드 기록의 비용 모두"


def test_a_proactive_switch_to_a_candidate_without_a_tui_runs_headless(tmp_path, monkeypatch, cost_calls):
    out, made, sent = _proactive_run(tmp_path, monkeypatch, rows={"claude": _CLAUDE})
    assert made == [] and sent == [], "후보의 행이 없으면 headless 다 — claude TUI 를 띄우지 않는다"
    assert out["model_resolution"]["solver"] == "codex:gpt-5.6-luna"
    assert out["node_executions"][-1].get("transport") != "pty"
    assert out["node_executions"][-1]["model_ref"] == {"id": "codex", "submodel": "gpt-5.6-luna"}
    assert out["call_executions"][-1]["submodel"] == "gpt-5.6-luna"
    assert cost_calls == [("codex", "gpt-5.6-luna"), ("codex", "gpt-5.6-luna")], cost_calls
