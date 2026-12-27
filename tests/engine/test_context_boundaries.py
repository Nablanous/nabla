"""노드 간 전달에서 숨김·세션 경계·최신 산출물을 잃지 않는다. 전부 임시 파일과 가짜 어댑터다."""
from __future__ import annotations

import asyncio
import os

import pytest

from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter
from backend.executor.output_parser import ParsedOutput
from backend.executor.sessions import HeadlessSession

from _m2_helpers import edge, make_runner, node, team


@pytest.mark.parametrize("payload", ["handoff", "structured_json"])
@pytest.mark.parametrize("envelope", [False, True])
def test_reasoning_visibility_is_consistent_for_handoff(tmp_path, payload, envelope):
    e = edge("source", "target", transfer={"payload": payload, "visibility": {"reasoning": False}})
    if envelope:
        e["handoff"] = {"goal": "Review the public conclusion"}
    r = make_runner(team([node("source"), node("target")], [e], "target"), tmp_path)
    value = {"answer": "public result", "reasoning": "private-r", "Thinking": "private-t",
             "rationale": "private-why", "results": [{"answer": "nested", "reasoning": "private-n"}]}
    r.outputs["source"] = ParsedOutput("structured_json", value, ok=True, text="unused")
    rendered = r._shape_upstream("source", e)
    assert "public result" in rendered
    assert "private-" not in rendered
    assert r.outputs["source"].value == value


@pytest.mark.parametrize("different", [
    {"permission": "plan"}, {"harness_mode": "inherit"}, {"transport": "pty"},
    {"model": {"id": "claude-code", "submodel": "other-model"}}, {"effort": "high"},
    {"workspace": {"mode": "worktree"}},
])
def test_run_session_is_not_shared_across_execution_boundaries(tmp_path, different):
    a = node("a", agent_ref="ghost", session_scope="run", permission="full", harness_mode="isolated")
    b = {**a, "id": "b", **different}
    r = make_runner(team([a, b], [edge("a", "b")], "b"), tmp_path)
    entry = {"id": "claude-code"}
    assert r._session_key("a", a, entry) != r._session_key("b", b, entry)


async def test_parallel_nodes_share_a_session_in_turn_order(tmp_path):
    class Recorded(MockAdapter):
        supports_session = True

        def __init__(self):
            super().__init__({"id": "claude-code", "supports_session": True})
            self.calls = []
            self.active = self.peak = 0

        async def call(self, prompt, spec, cwd, *, resume_token=None, **kw):
            self.calls.append((spec["id"], resume_token))
            self.active += 1
            self.peak = max(self.peak, self.active)
            await asyncio.sleep(0)
            self.active -= 1
            return AdapterResult(text=prompt, duration=0, session_token=resume_token or "shared-token")

    a, b = node("a"), node("b")
    r = make_runner(team([a, b], [], "b"), tmp_path)
    adapter = Recorded()
    session = HeadlessSession(adapter)
    results = await asyncio.gather(*(
        r._invoke(session, n["id"], n, tmp_path, 5, use_session=True) for n in (a, b)))
    assert all(result.ok for result in results)
    assert adapter.peak == 1
    assert adapter.calls == [("a", None), ("b", "shared-token")]
    assert len(r.call_executions) == 2


def test_handoff_refreshes_same_size_artifacts_with_preserved_mtime(tmp_path):
    e = edge("source", "target")
    r = make_runner(team([node("source"), node("target")], [e], "target"), tmp_path)
    source = r._node_artifacts_dir("source") / "draft.txt"
    source.parent.mkdir(parents=True)
    source.write_text("old plan", encoding="utf-8")
    stamp = source.stat().st_mtime_ns
    inputs = tmp_path / "inputs"
    r._stage_inputs("target", inputs)
    source.write_text("new plan", encoding="utf-8")
    os.utime(source, ns=(stamp, stamp))
    r._stage_inputs("target", inputs)
    assert (inputs / "source" / "draft.txt").read_text(encoding="utf-8") == "new plan"


async def test_cancelled_session_waiter_does_not_record_a_provider_call(tmp_path):
    started, release = asyncio.Event(), asyncio.Event()
    class Blocking(MockAdapter):
        async def call(self, prompt, spec, cwd, **kw):
            started.set()
            await release.wait()
            return AdapterResult(text="done", duration=0)
    n = node("a")
    r = make_runner(team([n], [], "a"), tmp_path)
    session = HeadlessSession(Blocking({"id": "claude-code"}))
    first = asyncio.create_task(r._invoke(session, "first", n, tmp_path, 5))
    await started.wait()
    second = asyncio.create_task(r._invoke(session, "second", n, tmp_path, 5))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    second.cancel()
    with pytest.raises(asyncio.CancelledError):
        await second
    release.set()
    await first
    assert len(r.call_executions) == 1
    assert session.calls == 1


def test_loop_feedback_artifact_is_available_to_the_reentered_worker(tmp_path):
    from _m2_helpers import run
    seen = []
    class Writer(MockAdapter):
        async def call(self, prompt, spec, cwd, **kw):
            if spec["id"] == "reviewer":
                (cwd / "artifacts" / "review.txt").write_text("review detail", encoding="utf-8")
            elif "[검증 피드백]" in prompt:
                copied = cwd / "inputs" / "reviewer" / "review.txt"
                seen.append(copied.read_text(encoding="utf-8") if copied.exists() else None)
            return await super().call(prompt, spec, cwd, **kw)
    loop = edge("reviewer", "worker", max_iterations=1, transfer={"payload": "handoff"})
    struct = team([node("worker"), node("reviewer")], [edge("worker", "reviewer"), loop], "worker")
    run(struct, tmp_path, factory=lambda entry: Writer(entry))
    assert seen == ["review detail"]


async def test_fallback_records_its_own_session_and_never_reuses_the_seed_token(tmp_path):
    from backend.executor.adapters.base import Adapter
    class Fallback(Adapter):
        def __init__(self, entry):
            super().__init__(entry)
            self.supports_session = True
        async def call(self, prompt, spec, cwd, *, resume_token=None, **kw):
            if spec["model"]["id"] == "claude-code":
                assert resume_token == "primary-private-token"
                return AdapterResult(text="", duration=0, ok=False, error="quota exceeded")
            assert resume_token is None
            return AdapterResult(text="fallback answer", duration=0)
    struct = team([node("worker", memory="session", fallback_models=[{"id": "codex"}])], [], "worker")
    r = make_runner(struct, tmp_path, factory=Fallback,
                    session_tokens={"worker": "primary-private-token"})
    result = await r.run()
    rec = result["node_executions"][0]
    assert result["status"] == "completed"
    assert rec["model_ref"] == {"id": "codex"}
    assert rec["session_token"] is None


def test_raw_downstream_keeps_the_handoff_inside_the_untrusted_boundary(tmp_path):
    from _m2_helpers import run
    from backend.executor.team_runner import UNTRUSTED_FENCE
    struct = team([node("source"), node("target", raw=True)], [edge("source", "target")], "target")
    result, _ = run(struct, tmp_path)
    prompt = result["node_executions"][-1]["prompt_composed"]
    assert prompt.index(f"<<<{UNTRUSTED_FENCE}:") < prompt.index("source prose answer")


def test_truncated_registry_instructions_are_disclosed(tmp_path):
    from backend.executor import prompt_composer as composer
    assets = tmp_path / "prompts"
    assets.mkdir()
    text = "x" * (composer.REGISTRY_FILE_CAP + 123)
    (assets / "long.md").write_text(text, encoding="utf-8")
    prompt = composer.compose_prompt(node("worker", role_file="long.md"), "", registry_dir=tmp_path)
    assert "[컨텍스트 절단]" in prompt
    assert str(len(text)) in prompt
    assert "long.md" in prompt


def test_pty_loop_keeps_the_workspace_of_the_live_terminal(tmp_path, monkeypatch):
    from backend.executor import team_runner
    from backend.executor.sessions import PtySession
    from _m2_helpers import run
    seen = []
    class PinnedTerminal(PtySession):
        async def send(self, prompt, spec, cwd, **kw):
            if not hasattr(self, "launch_cwd"):
                self.launch_cwd = cwd
            seen.append((self.launch_cwd, cwd))
            return AdapterResult(text=f"attempt {len(seen)}", duration=0)
    monkeypatch.setattr(team_runner, "PtySession", PinnedTerminal)
    monkeypatch.setattr(team_runner, "harness_row_for", lambda *_: {"launch": ["fixture"], "id": "fixture"})
    loop = edge("reviewer", "worker", max_iterations=1)
    struct = team([node("worker", transport="pty", harness_mode="inherit"), node("reviewer")],
                  [edge("worker", "reviewer"), loop], "worker")
    result, _ = run(struct, tmp_path)
    assert result["status"] == "completed"
    assert len(seen) == 2 and all(launched == requested for launched, requested in seen)


def test_pty_run_scope_cannot_share_different_private_workspaces(tmp_path):
    a = node("a", agent_ref="ghost", session_scope="run", transport="pty", harness_mode="inherit")
    b = {**a, "id": "b"}
    r = make_runner(team([a, b], [edge("a", "b")], "b"), tmp_path)
    assert r._session_key("a", a, {"id": "claude-code"}) != r._session_key("b", b, {"id": "claude-code"})
