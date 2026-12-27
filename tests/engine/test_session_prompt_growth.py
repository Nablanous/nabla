"""이어지는 세션은 앞 회차의 답을 다시 싣지 않고, API 기억 파일은 창 상한만큼만 남는다 (E-16).

세션을 켠 노드는 재개 토큰과 함께 매 회차 전체 합성 프롬프트를 다시 보낸다 — 거기에 `[너의 직전 시도]` 까지 실으면
벤더 대화 안에 같은 글이 회차마다 두 번씩 쌓였다(대화에 이미 그 답이 있다). API 에이전트의 기억 파일은 쌍을 끝없이
덧붙여 매 턴 합성 프롬프트만큼 자랐다.
"""
from __future__ import annotations

import json

from backend.executor import api_memory
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team

V = {"verdict": "pass|fail", "feedback": "str"}
F = json.dumps({"verdict": "fail", "feedback": "no"})


class Resumable(MockAdapter):
    supports_session = True
    prompts: list[tuple[str, str]] = []

    async def call(self, prompt, node_spec, ws, *, resume_token=None, **kw):
        if node_spec["id"] == "worker":
            n = self._counts.get("worker", 0)
            self._counts["worker"] = n + 1
            type(self).prompts.append((resume_token, prompt))
            return AdapterResult(text=f"attempt {n + 1}", duration=0.0, ok=True, session_token="sess-1")
        return await super().call(prompt, node_spec, ws, resume_token=resume_token, **kw)


def _team(memory: str):
    return team([node("worker", "implement", memory=memory),
                 node("verifier", output_contract="structured_json", output_schema=dict(V))],
                [edge("worker", "verifier"),
                 edge("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=2)],
                "worker")


def test_a_resumed_session_does_not_get_the_previous_attempt_again(tmp_path):
    Resumable.prompts = []
    run(_team("session"), tmp_path, factory=lambda e: Resumable(e, scripted={"verifier": [F]}))
    assert [tok for tok, _ in Resumable.prompts] == [None, "sess-1", "sess-1"]
    assert all("[너의 직전 시도]" not in p for _, p in Resumable.prompts[1:]), "이어지는 대화에 앞 답을 또 실었다"
    assert all("[검증 피드백]" in p for _, p in Resumable.prompts[1:])


def test_a_stateless_node_still_gets_the_previous_attempt(tmp_path):
    Resumable.prompts = []
    run(_team("stateless"), tmp_path, factory=lambda e: Resumable(e, scripted={"verifier": [F]}))
    assert all("[너의 직전 시도]\nattempt" in p for _, p in Resumable.prompts[1:])


def test_the_api_memory_file_keeps_only_the_largest_window(tmp_path, monkeypatch):
    from backend import storage

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    tok = api_memory.new_token()
    for i in range(api_memory.MAX_TURNS + 7):
        api_memory.append(tok, f"prompt {i}", f"answer {i}")
    assert api_memory.turn_count(tok) == api_memory.MAX_TURNS
    hist = api_memory.load(tok, window=50)
    assert hist[0]["content"] == "prompt 7" and hist[-1]["content"] == f"answer {api_memory.MAX_TURNS + 6}"
