"""토큰을 얻을 원천이 없는 재개 방식은 재개 가능으로 광고하지 않는다 (A-15).

opencode 는 `supports_session: true` 이지만 manifest 재개가 `token_path: last`("가장 최근 대화")라 세션 층이 토큰을
발급하지 않고, 외부 CLI 어댑터에 세션 id 를 꺼내는 경로(`cli.session_path`)도 없다 — 매 호출이 새 대화인데 재개
가능으로 광고해 세션을 명시한 노드에 `session_downgrade` 경고가 나지 않았다.
"""
from __future__ import annotations

import asyncio

from backend.executor.adapters.mock import MockAdapter
from backend.executor.sessions import HeadlessSession

from _m2_helpers import events_of, make_runner, node, team

LAST = {"engine": {"resume": {"args": ["run", "-c", "{prompt}"], "token_path": "last"}}}


class Declares(MockAdapter):
    supports_manifest_resume = True

    def __init__(self, entry, *, cli=None):
        super().__init__({**entry, "supports_session": True})
        self.cli = cli or {}


def test_a_last_token_path_without_an_id_source_cannot_resume():
    assert HeadlessSession(Declares({"id": "opencode"}), manifest=LAST).capabilities["resume"] is False


def test_an_adapter_that_reports_the_session_id_still_resumes():
    ad = Declares({"id": "opencode"}, cli={"session_path": "sessionID"})
    assert HeadlessSession(ad, manifest=LAST).capabilities["resume"] is True


def test_other_token_paths_are_unchanged():
    cwd = {"engine": {"resume": {"args": ["--in", "{cwd}", "--resume", "latest"], "token_path": "cwd"}}}
    assert HeadlessSession(Declares({"id": "hermes"}), manifest=cwd).capabilities["resume"] is True


def test_the_runner_warns_when_a_session_was_asked_for_but_cannot_resume(tmp_path, monkeypatch):
    from backend import roster

    monkeypatch.setattr(roster, "get_agent", lambda aid: {"id": aid, "engine": {"model_id": "claude-code", **LAST["engine"]}})
    s = team([node("a", agent_ref="oc", memory="session")], [], "a")
    r = make_runner(s, tmp_path, factory=lambda e: Declares(e))
    asyncio.run(r.run())
    assert [e for e in events_of(r) if e["event"] == "session_downgrade"], "재개 못 하는데 강등 경고가 없다"
