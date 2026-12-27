"""세션 재사용 — node 스코프(루프 회차 사이)와 run 스코프(같은 agent_ref 끼리) (D108 · M2)."""
from __future__ import annotations

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team


class Sessioned(MockAdapter):
    """호출마다 받은 resume_token 을 기록하고 새 토큰을 돌려준다."""
    calls: list[tuple[str, str | None]] = []

    def __init__(self, entry):
        super().__init__(entry)
        self.supports_session = True

    async def call(self, prompt, node_spec, workspace_dir, *, resume_token=None, **kw):
        Sessioned.calls.append((node_spec["id"], resume_token))
        res = await super().call(prompt, node_spec, workspace_dir, **kw)
        return AdapterResult(text=res.text, duration=res.duration, tokens=res.tokens,
                             session_token=resume_token or f"tok-{len(Sessioned.calls)}")


def _loop_team(**worker_extra):
    worker = node("worker", **worker_extra)
    checker = node("checker", output_contract="structured_json",
                   output_schema={"verdict": "pass|fail"})
    return team([worker, checker],
                [edge("worker", "checker"),
                 edge("checker", "worker", condition="output.verdict != 'pass'", max_iterations=2)],
                "worker")


def test_node_scope_resumes_across_loop_iterations(tmp_path):
    Sessioned.calls = []
    out, r = run(_loop_team(session_scope="node"), tmp_path, factory=lambda e: Sessioned(e))
    assert out["status"] == "completed"
    w = [tok for nid, tok in Sessioned.calls if nid == "worker"]
    assert len(w) == 2 and w[0] is None and w[1] == "tok-1"   # 2회차가 1회차 세션을 잇는다
    assert r._session_tok["worker"] == "tok-1"


def test_default_scope_is_node_when_nothing_is_declared(tmp_path):
    """스키마 기본 `session_scope: node` — 키가 없어도 루프 회차 사이에 세션을 잇는다(검토 루프 1 #6)."""
    Sessioned.calls = []
    out, r = run(_loop_team(), tmp_path, factory=lambda e: Sessioned(e))
    w = [tok for nid, tok in Sessioned.calls if nid == "worker"]
    assert len(w) == 2 and w[0] is None and w[1] == "tok-1"


def test_no_session_when_memory_stateless_is_explicit(tmp_path):
    """`memory: "stateless"` 를 명시하면(session_scope 없이) 회차마다 새 대화다 — D95 의 memory 가 이긴다."""
    Sessioned.calls = []
    out, r = run(_loop_team(memory="stateless"), tmp_path, factory=lambda e: Sessioned(e))
    w = [tok for nid, tok in Sessioned.calls if nid == "worker"]
    assert len(w) == 2 and w == [None, None]


def test_run_scope_shares_one_session_per_agent_ref(tmp_path):
    Sessioned.calls = []
    a = node("a", agent_ref="ghost", session_scope="run")
    b = node("b", agent_ref="ghost", session_scope="run")
    out, r = run(team([a, b], [edge("a", "b")], "b"), tmp_path, factory=lambda e: Sessioned(e))
    assert out["status"] == "completed"
    assert Sessioned.calls == [("a", None), ("b", "tok-1")]   # b 가 a 의 대화를 이어받는다
    assert r._sessions == {}                                  # run() 이 끝나며 전 세션을 회수했다


def test_downgrade_event_when_adapter_cannot_resume(tmp_path):
    def factory(entry):
        a = MockAdapter(entry)
        a.supports_session = False                            # 재개 못 하는 어댑터
        return a

    seen = []
    out, r = run(_loop_team(session_scope="node"), tmp_path, factory=factory,
                 event_cb=lambda t, d: seen.append(t))
    assert seen.count("session_downgrade") == 1              # 노드당 한 번만 경고
