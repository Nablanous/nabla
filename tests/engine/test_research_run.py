"""조사 모드(research, D400)로 팀이 도는 모양 — 러너가 노드마다 무엇을 받는가(꼬리 · 어댑터 단 · 표지 · 기록 · 안내).

실모델은 안 부른다 — 어댑터를 호출을 기록하는 가짜로 갈아끼운다. 가짜가 보는 것은 실제 어댑터가 받는 것과 같다(프롬프트 · 노드 사본 · 어댑터 단 권한).
증거 run 두 개가 이 시험의 뿌리다: `--plan`(run 29c072f5c632)은 모든 노드에 `[계획 모드] … 계획만` 꼬리를 붙여 조사 대신 계획서를 받았고, 편집 모드(run e7cf4cbc8373)의
`[편집 모드]` 꼬리는 "네트워크 접근 … 하지 마라" 로 검증자가 원문을 못 열게 했다.
"""
from __future__ import annotations

import asyncio

import pytest

from backend import permissions, storage
from backend.executor.adapters.base import AdapterResult
from backend.executor.team_runner import TeamRunner

from _paths import REPO_ROOT
from _optional import needs_seed_roster

REGISTRY = REPO_ROOT / "registry"
VERDICT = '{"verdict":"pass","failed_items":[],"feedback":"","verified_summary":"x"}'


def _node(nid, model, **extra):
    return {"id": nid, "model": {"id": model}, "role_prompt": "r", **extra}


def _team(*, policy=None, web=None, summarize=None, fact=None):
    """증거 팀의 모양 — 조사(agy) → 요약(claude) → 사실 확인(codex). 노드 옵션은 인자로 바꾼다."""
    return {
        "meta": {"id": "rs", "name": "rs", "status": "testing"},
        "graph": {
            "nodes": [
                _node("web_research", "antigravity", **(web if web is not None else {"network": True})),
                _node("summarize", "claude-code", **(summarize or {})),
                _node("fact_check", "codex", output_contract="structured_json",
                      output_schema={"verdict": "pass|fail", "failed_items": "list", "feedback": "str", "verified_summary": "str"},
                      **(fact if fact is not None else {"network": True})),
            ],
            "edges": [{"from": "web_research", "to": "summarize"}, {"from": "summarize", "to": "fact_check"}],
            "final_output": "fact_check",
        },
        "policy": {"workspace": "none", **(policy or {})},
    }


class Recorder:
    """호출마다 (노드, 어댑터 단 권한, 비공개 표지, 프롬프트, 어댑터가 받은 재개 열쇠)를 적는 가짜 어댑터. `resumable` 이면 세션을 재개할 수 있다고 말한다(`supports_session`)."""

    def __init__(self, seen, resumable=False):
        self.seen = seen
        self.resumable = resumable

    def __call__(self, entry):
        seen = self.seen
        resumable = self.resumable

        class Rec:
            supports_session = resumable

            def __init__(self, e):
                self.model_entry = e
                self.model_id = e.get("id")

            async def call(self, prompt, node_spec, ws, *, permission="full", **kw):
                seen.append({"node": node_spec.get("id"), "permission": permission, "prompt": prompt,
                             "research": node_spec.get("_research"), "network": node_spec.get("_network"),
                             "has_network_key": "_network" in node_spec, "resume_token": kw.get("resume_token")})
                text = VERDICT if node_spec.get("id") == "fact_check" else "ok"
                return AdapterResult(text=text, duration=0.01, tokens={"input": 1, "output": 1})

        return Rec(entry)


def _run(struct, tmp_path, permission, *, resumable=False, **kw):
    seen: list = []
    events: list = []
    runner = TeamRunner(struct, "q", registry_dir=REGISTRY, runs_root=tmp_path / "runs", adapter_factory=Recorder(seen, resumable),
                        models=storage.list_models(), mode="cli", permission=permission,
                        event_cb=lambda t, d: events.append((t, d)), **kw)
    run = asyncio.run(runner.run())
    return run, {s["node"]: s for s in seen}, events


# ── 조사 모드의 노드가 받는 것 ───────────────────────────────────────
def test_research_nodes_are_told_to_deliver_findings_not_plans(tmp_path):
    run, got, _ = _run(_team(), tmp_path, "research")
    assert run["status"] == "completed"
    for nid, seen in got.items():
        assert "[조사 모드]" in seen["prompt"], nid
        # 계획서를 내라는 말이 한 마디도 없다 — 이 PR 이 고친 사고의 정의다
        assert "계획만" not in seen["prompt"] and "[계획 모드]" not in seen["prompt"], nid
        assert "[편집 모드]" not in seen["prompt"], nid
    assert "결과" in got["web_research"]["prompt"] and "계획이 아니라" in got["web_research"]["prompt"]


def test_the_network_sentence_follows_each_nodes_own_request(tmp_path):
    _, got, _ = _run(_team(), tmp_path, "research")
    for nid in ("web_research", "fact_check"):                     # network: true
        assert "웹 검색과 원문 열람(읽기 요청)은 허용된다" in got[nid]["prompt"], nid
        assert "외부 네트워크에 접근하지 마라" not in got[nid]["prompt"], nid
    assert "외부 네트워크에 접근하지 마라" in got["summarize"]["prompt"]       # 요청이 없으면 조사 모드의 기본은 차단
    assert "웹 검색과 원문 열람" not in got["summarize"]["prompt"]


def test_every_research_node_reaches_the_adapter_as_plan_with_the_markers(tmp_path):
    """다노드에서도 명시 없는 격리 노드가 full 로 새지 않는다 — `--plan` 의 같은 팀은 모든 노드가 full 이었다(실측 run 29c072f5c632)."""
    _, got, _ = _run(_team(), tmp_path, "research")
    assert {s["permission"] for s in got.values()} == {"plan"}
    assert {s["research"] for s in got.values()} == {True}
    assert {nid: s["network"] for nid, s in got.items()} == {"web_research": True, "summarize": False, "fact_check": True}


def test_the_same_team_under_plan_keeps_its_old_behaviour(tmp_path):
    """plan 은 이 변경이 바꾸지 않는다 — 계획 꼬리 · 다노드 기본 권한 · 표지 없음. 네트워크를 적은 노드만 한 줄이 더해진다."""
    _, got, _ = _run(_team(), tmp_path, "plan")
    assert {s["permission"] for s in got.values()} == {"full"}                       # D28 — 다노드 plan 의 명시 없는 격리 노드
    assert all("[계획 모드]" in s["prompt"] and "계획만" in s["prompt"] for s in got.values())
    assert all(s["research"] is None for s in got.values())
    assert "웹 검색과 원문 열람(읽기 요청)은 허용된다" in got["web_research"]["prompt"]
    assert "웹 검색과 원문 열람" not in got["summarize"]["prompt"] and "네트워크에는 접근하지 마라" not in got["summarize"]["prompt"]
    assert got["summarize"]["network"] is None and not got["summarize"]["has_network_key"]       # 요청이 없으면 키도 없다


def test_research_run_caps_nodes_that_ask_for_more(tmp_path):
    team = _team(web={"permission": "full", "network": True}, summarize={"permission": "edits"},
                 fact={"harness_mode": "inherit"})
    run, got, _ = _run(team, tmp_path, "research")
    assert {s["permission"] for s in got.values()} == {"plan"}
    assert {ne["node"]: ne["permission"] for ne in run["node_executions"]} == {
        "web_research": "research", "summarize": "research", "fact_check": "research"}


def test_a_plan_node_inside_a_research_run_is_a_plan_node_but_keeps_the_network_default(tmp_path):
    run, got, _ = _run(_team(summarize={"permission": "plan"}), tmp_path, "research")
    assert "[계획 모드]" in got["summarize"]["prompt"] and "[조사 모드]" not in got["summarize"]["prompt"]
    assert got["summarize"]["research"] is None                                  # 조사 표지는 없다 — 이 노드는 plan 이다
    # 그러나 조사 run 의 기본 차단은 풀리지 않는다(D406) — 더 좁은 노드가 더 열려 있으면 안 된다. 예전에는 이 노드가 벤더의 종전 네트워크로 돌았다
    assert got["summarize"]["network"] is False and got["summarize"]["has_network_key"]
    assert "네트워크에는 접근하지 마라" in got["summarize"]["prompt"]
    rec = {ne["node"]: ne for ne in run["node_executions"]}["summarize"]
    assert rec["permission"] == "plan"
    assert (rec["network"]["requested"], rec["network"]["source"]) == (False, "default")


def test_a_plan_ceiling_agent_in_a_research_run_keeps_the_network_default(tmp_path, monkeypatch):
    """plan 상한 에이전트(D195)가 도는 노드도 같다 — 조사 표지는 없지만(plan) 기본 차단은 그대로다."""
    monkeypatch.setattr(TeamRunner, "_ceiling", lambda self, node: "plan" if (node or {}).get("id") == "summarize" else None)
    run, got, _ = _run(_team(), tmp_path, "research")
    assert got["summarize"]["research"] is None and got["summarize"]["network"] is False
    assert "[계획 모드]" in got["summarize"]["prompt"]
    assert got["fact_check"]["research"] is True                                  # 상한이 없는 노드는 조사 노드 그대로다


def test_plan_run_is_still_a_ceiling_over_a_research_node(tmp_path):
    run, got, _ = _run(_team(summarize={"permission": "research"}), tmp_path, "plan")
    assert "[계획 모드]" in got["summarize"]["prompt"] and "[조사 모드]" not in got["summarize"]["prompt"]
    assert {ne["node"]: ne["permission"] for ne in run["node_executions"]}["summarize"] == "plan"


def test_a_research_node_inside_an_edits_run_is_read_only_and_the_rest_keep_edits(tmp_path):
    run, got, _ = _run(_team(summarize={"permission": "research"}), tmp_path, "edits")
    assert got["summarize"]["permission"] == "plan" and got["summarize"]["research"] is True
    assert "[조사 모드]" in got["summarize"]["prompt"] and "[편집 모드]" not in got["summarize"]["prompt"]
    assert got["fact_check"]["permission"] == "edits" and "[편집 모드]" in got["fact_check"]["prompt"]
    assert got["fact_check"]["research"] is None


def test_the_edits_tail_stops_forbidding_the_network_for_a_node_that_may_use_it(tmp_path):
    """실측 run e7cf4cbc8373 — `[편집 모드]` 꼬리의 "네트워크 접근 … 하지 마라" 에 검증자가 순종해 원문을 열지 못했다."""
    _, got, _ = _run(_team(), tmp_path, "edits")
    assert "패키지 설치·네트워크 접근·서비스 재시작" in got["summarize"]["prompt"]         # 요청 없는 노드: 종전 문구 그대로
    assert "네트워크 접근" not in got["fact_check"]["prompt"]                                # network: true 인 노드
    assert "네트워크 읽기 요청은 허용된다" in got["fact_check"]["prompt"]
    assert "패키지 설치·서비스 재시작" in got["fact_check"]["prompt"]                         # 나머지 금지는 그대로


def test_policy_network_is_the_default_for_nodes_that_say_nothing(tmp_path):
    run, got, _ = _run(_team(policy={"network": True}, web={}, fact={}), tmp_path, "research")
    assert {s["network"] for s in got.values()} == {True}
    sources = {ne["node"]: ne["network"]["source"] for ne in run["node_executions"]}
    assert set(sources.values()) == {"policy"}


def test_the_run_level_choice_beats_the_policy_and_loses_to_a_node(tmp_path):
    """호출자의 선택(`--network`)은 팀 파일의 기본보다 앞서고, 노드가 직접 적은 값은 못 이긴다 — 권한(`from_request`)과 같은 규칙이다."""
    team = _team(policy={"network": False}, summarize={}, web={"network": False}, fact={})
    run, got, _ = _run(team, tmp_path, "research", network=True)
    assert {nid: s["network"] for nid, s in got.items()} == {"web_research": False, "summarize": True, "fact_check": True}
    sources = {ne["node"]: ne["network"]["source"] for ne in run["node_executions"]}
    assert sources == {"web_research": "node", "summarize": "run", "fact_check": "run"}
    assert run["network"] is True
    run, got, _ = _run(_team(web={}, fact={"network": True}), tmp_path, "research", network=False)     # --no-network
    assert {nid: s["network"] for nid, s in got.items()} == {"web_research": False, "summarize": False, "fact_check": True}
    assert run["network"] is False


def test_the_run_level_choice_works_in_the_other_modes_too(tmp_path):
    run, got, _ = _run(_team(web={}, fact={}), tmp_path, "edits", network=True)
    assert {s["network"] for s in got.values()} == {True} and {s["permission"] for s in got.values()} == {"edits"}
    assert run["permission"] == "edits" and run["network"] is True
    run, got, _ = _run(_team(web={}, fact={}), tmp_path, "full")
    assert run["network"] is None and {s["has_network_key"] for s in got.values()} == {False}       # 고르지 않았으면 null — 키도 없다


def test_a_run_started_with_a_network_choice_resumes_with_it(tmp_path):
    """재개가 run 기록의 `network` 를 잇는다 — 안 이으면 `--network` 로 시작한 조사 run 이 재개에서 조용히 차단으로 돌아간다."""
    from backend import permissions

    first, _, _ = _run(_team(web={}, fact={}), tmp_path, "research", network=True)
    again, got, _ = _run(_team(web={}, fact={}), tmp_path, permissions.of_run(first), network=permissions.run_network_of(first))
    assert again["permission"] == "research" and again["network"] is True
    assert {s["network"] for s in got.values()} == {True}


def test_a_node_overrides_the_policy_default(tmp_path):
    run, got, _ = _run(_team(policy={"network": True}, summarize={"network": False}, web={}, fact={}), tmp_path, "research")
    assert got["summarize"]["network"] is False and got["web_research"]["network"] is True
    assert {ne["node"]: ne["network"]["source"] for ne in run["node_executions"]}["summarize"] == "node"


# ── 기록 · 이벤트 ────────────────────────────────────────────────────
def test_run_json_records_the_effective_permission_and_network_per_node(tmp_path):
    run, _, _ = _run(_team(), tmp_path, "research")
    assert run["permission"] == "research" and run["plan_mode"] is False         # 옛 소비처가 읽는 plan_mode 는 research 에서 거짓
    rows = {ne["node"]: ne for ne in run["node_executions"]}
    for ne in rows.values():
        assert ne["permission"] == "research" and ne["native_permission"] == "plan"
        assert set(ne["network"]) == {"requested", "source", "effective", "enforcement", "note"}
    assert rows["fact_check"]["network"] == {"requested": True, "source": "node", "effective": True,
                                            "enforcement": "enforced", "note": None}
    assert rows["summarize"]["network"] == {"requested": False, "source": "default", "effective": False,
                                           "enforcement": "enforced", "note": None}
    # agy 는 네트워크 스위치가 없다 — 걸었다고 하지 않고 기록에 그대로 남긴다
    web = rows["web_research"]["network"]
    assert (web["requested"], web["enforcement"], web["effective"]) == (True, "prompt-only", None)
    assert "only in the prompt" in web["note"]


def test_the_record_shows_the_multi_node_plan_gap(tmp_path):
    """plan run 의 명시 없는 격리 노드는 허락받은 권한이 plan 인데 어댑터 단은 full 이다 — 꼬리만 막는 그 틈이 이제 기록에 보인다."""
    run, _, _ = _run(_team(), tmp_path, "plan")
    rows = {ne["node"]: ne for ne in run["node_executions"]}
    assert {r["permission"] for r in rows.values()} == {"plan"}
    assert {r["native_permission"] for r in rows.values()} == {"full"}


def test_only_the_unheld_requests_raise_a_notice(tmp_path):
    _, _, events = _run(_team(), tmp_path, "research")
    notices = [d for t, d in events if t == "network_notice"]
    assert [n["node"] for n in notices] == ["web_research"]                       # agy 만 — claude · codex 는 벤더 장치로 걸렸다
    assert notices[0]["requested"] is True and notices[0]["enforcement"] == "prompt-only"
    assert "only in the prompt" in notices[0]["note"]


def test_a_fallback_to_a_weaker_vendor_announces_the_request_again_for_the_new_model(tmp_path):
    """claude 는 차단을 벤더 장치로 걸지만(enforced) 폴백 후보 agy 는 스위치가 없다 — 시작 때의 안내만 남으면 갈아탄 뒤의 약해진 수준이 보이지 않는다(D406)."""
    team = {
        "meta": {"id": "fb", "name": "fb", "status": "testing"},
        "graph": {"nodes": [_node("summarize", "claude-code", fallback_models=[{"id": "antigravity"}])], "edges": [],
                  "final_output": "summarize"},
        "policy": {"workspace": "none", "retry_per_node": 0},
    }
    seen: list = []
    events: list = []

    def factory(entry):
        class Rec:
            supports_session = False
            model_entry = entry
            model_id = entry.get("id")

            async def call(self, prompt, node_spec, ws, *, permission="full", **kw):
                seen.append(entry["id"])
                if entry["id"] == "claude-code":
                    return AdapterResult(text="", duration=0.01, ok=False, error="rate limit 429 quota exceeded")
                return AdapterResult(text="ok", duration=0.01, tokens={"input": 1, "output": 1})

        return Rec()

    runner = TeamRunner(team, "q", registry_dir=REGISTRY, runs_root=tmp_path / "runs", adapter_factory=factory,
                        models=storage.list_models(), mode="cli", permission="research",
                        event_cb=lambda t, d: events.append((t, d)))
    run = asyncio.run(runner.run())
    assert run["status"] == "completed" and seen == ["claude-code", "antigravity"]
    notices = [d for t, d in events if t == "network_notice"]
    assert [(n["node"], n["model"], n["enforcement"]) for n in notices] == [("summarize", "antigravity", "prompt-only")]
    final = run["node_executions"][-1]
    assert final["model"] == "antigravity" and final["network"]["enforcement"] == "prompt-only"      # 기록은 실제로 돈 모델 기준이다


def test_a_terminal_node_in_a_research_run_is_refused_before_it_starts(tmp_path):
    """터미널(PTY) 세션은 어댑터 플래그를 못 싣는다 — 읽기 전용을 약속한 조사 모드는 그 노드를 시작 전에 거절한다(D406)."""
    pty = {"transport": "pty", "harness_mode": "inherit"}
    run, got, events = _run(_team(summarize=pty), tmp_path, "research")
    assert run["status"] == "failed" and "summarize" not in got and "fact_check" not in got   # 어댑터는 그 노드를 부르지 않았다
    rec = {ne["node"]: ne for ne in run["node_executions"]}["summarize"]
    assert rec["status"] == "failed" and rec["model"] is None
    assert "terminal" in rec["error"] and "transport to headless" in rec["error"]
    assert [d["status"] for t, d in events if t == "node_end" and d.get("node") == "summarize"] == ["failed"]
    # plan 으로 좁혀진 노드도 조사 run 안에서는 같다 — 약속은 노드가 아니라 run 이 한다
    run, got, _ = _run(_team(summarize={**pty, "permission": "plan"}), tmp_path, "research")
    assert run["status"] == "failed" and "summarize" not in got
    # 노드가 research 를 명시했으면 edits run 에서도 거절한다
    run, got, _ = _run(_team(summarize={**pty, "permission": "research"}), tmp_path, "edits")
    assert run["status"] == "failed" and "summarize" not in got


def test_the_terminal_refusal_leaves_plan_edits_full_headless_and_mock_alone(tmp_path):
    import pytest

    from backend.executor.adapters.mock import MockAdapter
    from backend.executor.team_runner import NodeFailure

    def runner(permission, **kw):
        return TeamRunner(_team(), "q", registry_dir=REGISTRY, runs_root=tmp_path / "runs", adapter_factory=Recorder([]),
                          models=storage.list_models(), mode="cli", permission=permission, **kw)

    node = {"id": "summarize", "transport": "pty", "harness_mode": "inherit", "model": {"id": "claude-code"}}
    for permission in ("plan", "edits", "full"):                   # 종전 그대로 — plan 의 터미널 노드는 프롬프트뿐이던 대로 돈다
        asyncio.run(runner(permission)._refuse_terminal_research(node, 1, object()))
    asyncio.run(runner("edits")._refuse_terminal_research({**node, "permission": "plan"}, 1, object()))
    asyncio.run(runner("research")._refuse_terminal_research({**node, "transport": "headless"}, 1, object()))
    asyncio.run(runner("research")._refuse_terminal_research({k: v for k, v in node.items() if k != "transport"}, 1, object()))
    # mock 인스턴스는 pty 노드도 헤드리스로 돈다(`_session_for`) — 그 경우만 통과한다
    asyncio.run(runner("research", mock_headless=True)._refuse_terminal_research(node, 1, MockAdapter({"id": "m"})))
    with pytest.raises(NodeFailure):
        asyncio.run(runner("research", mock_headless=True)._refuse_terminal_research(node, 1, object()))     # 어댑터가 모형이 아니면 진짜 터미널이다
    with pytest.raises(NodeFailure):
        asyncio.run(runner("research")._refuse_terminal_research(node, 1, MockAdapter({"id": "m"})))         # mock_headless 가 아니면 모형 이름만으로 통과하지 않는다


def test_read_only_research_that_a_vendor_cannot_fully_hold_is_announced(tmp_path):
    """조사 모드는 읽기 전용을 약속한다 — agy(`--mode plan` 에 권한 우회가 같이 붙는다)는 일부만, external CLI 는 프롬프트뿐이라 시작 때 한 줄로 알린다(D406).
    벤더 장치로 거는 claude · codex 는 조용하고, plan 은 종전대로 알리지 않는다."""
    def with_external():
        team = _team()
        team["graph"]["nodes"][1]["model"] = {"id": "hermes"}                   # 요약 노드를 external CLI 로 바꾼다
        return team

    _, _, events = _run(with_external(), tmp_path, "research")
    notices = [d for t, d in events if t == "permission_notice"]
    assert [(n["node"], n["enforcement"], n["granted"]) for n in notices] == [
        ("web_research", "partial", "research"), ("summarize", "prompt-only", "research")]
    assert "only partly enforced" in notices[0]["note"] and "only a request in the prompt" in notices[1]["note"]
    assert notices[0]["model"] == "antigravity" and notices[1]["model"] == "hermes"
    _, _, events = _run(with_external(), tmp_path, "plan")
    assert not [1 for t, _ in events if t == "permission_notice"]                       # plan 은 알리지 않는다 — 이 변경이 기존 출력을 바꾸지 않는다
    _, _, events = _run(_team(web={"permission": "research"}, summarize={}, fact={}), tmp_path, "edits")
    assert [n["node"] for t, n in events if t == "permission_notice"] == ["web_research"]    # edits run 의 research 노드만
    # 조사 run 안에서 plan 으로 좁혀진 노드도 같은 약속 아래라 알린다(`needs_headless` 와 같은 범위)
    narrowed = with_external()
    narrowed["graph"]["nodes"][1]["permission"] = "plan"
    _, _, events = _run(narrowed, tmp_path, "research")
    assert [(n["node"], n["granted"]) for t, n in events if t == "permission_notice"] == [
        ("web_research", "research"), ("summarize", "plan")]


def test_an_inherited_harness_is_never_recorded_as_enforced_read_only(tmp_path):
    """claude 의 `--tools` 는 내장 도구만 거르고 codex 의 읽기 전용 샌드박스는 MCP 서버의 도구를 승인 없이 돌린다 — 상속 모드(사용자의 설정 · MCP 가 같이 돈다)의 읽기 전용은
    `enforced` 가 아니라 `partial` 이다(D406). 격리 모드의 같은 노드는 `enforced` 라 알릴 것이 없다."""
    isolated, _, ev_iso = _run(_team(fact={"network": True}), tmp_path, "research")
    rec = {ne["node"]: ne for ne in isolated["node_executions"]}
    assert rec["summarize"]["permission_enforcement"] == "enforced" and rec["fact_check"]["permission_enforcement"] == "enforced"
    assert not [n for t, n in ev_iso if t == "permission_notice" and n["node"] == "summarize"]
    inherited, _, events = _run(_team(summarize={"harness_mode": "inherit"}, fact={"harness_mode": "inherit", "network": True}),
                                tmp_path, "research")
    rec = {ne["node"]: ne for ne in inherited["node_executions"]}
    assert rec["summarize"]["permission_enforcement"] == "partial" and rec["fact_check"]["permission_enforcement"] == "partial"
    assert rec["web_research"]["permission_enforcement"] == "partial"                    # agy 는 원래 partial 이다 — 더 낮추지 않는다
    notices = {n["node"]: n for t, n in events if t == "permission_notice"}
    assert set(notices) == {"web_research", "summarize", "fact_check"}
    assert "your own settings" in notices["summarize"]["note"] and "your own settings" not in notices["web_research"]["note"]
    # 네트워크 수준과 같은 까닭이다 — 같은 노드의 네트워크 안내도 상속이라 낮춰 적힌다
    assert rec["fact_check"]["network"]["enforcement"] == "partial" and "your own settings" in rec["fact_check"]["network"]["note"]


def test_mcp_servers_on_an_api_chat_model_are_announced_as_not_read_only(tmp_path):
    """API 채팅 모델은 파일을 못 만지지만(`n/a`) 노드가 고른 MCP 서버의 도구는 읽기 전용 가림 없이 부른다 — 쓰기 도구도 포함이다. 조사 모드의 기록은 "해당 없음" 이 아니라
    프롬프트의 부탁뿐이라고 적고 시작 때 알린다(D406). MCP 서버가 없는 같은 모델은 조용하다."""
    def team(mcp):
        t = _team()
        t["graph"]["nodes"][1]["model"] = {"id": "deepseek-api"}
        if mcp:
            t["graph"]["nodes"][1]["mcp"] = ["github"]
        return t

    run, _, events = _run(team(True), tmp_path, "research")
    rec = {ne["node"]: ne for ne in run["node_executions"]}["summarize"]
    assert rec["permission_enforcement"] == "prompt-only"
    notice = next(n for t, n in events if t == "permission_notice" and n["node"] == "summarize")
    assert notice["enforcement"] == "prompt-only" and "MCP servers" in notice["note"]
    run, _, events = _run(team(False), tmp_path, "research")
    assert {ne["node"]: ne for ne in run["node_executions"]}["summarize"]["permission_enforcement"] == "n/a"
    assert not [1 for t, n in events if t == "permission_notice" and n["node"] == "summarize"]
    run, _, events = _run(team(True), tmp_path, "full")                       # 읽기 전용이 아닌 run 은 기록도 안내도 종전 그대로다
    assert {ne["node"]: ne for ne in run["node_executions"]}["summarize"]["permission_enforcement"] == "n/a"
    assert not [1 for t, _ in events if t == "permission_notice"]


def test_the_working_folder_tail_does_not_tell_a_research_node_to_write(tmp_path):
    """작업 폴더를 준 조사 run — 처음 판의 `[작업 폴더]` 꼬리는 모든 노드에게 "파일을 수정·생성해 산출물을 남겨라" 고 하고 바로 뒤에서 `[조사 모드]` 가 "읽기만 한다" 고 했다.
    읽기 전용을 일부만 거는 에이전트(agy · 외부 CLI)에는 그것이 repo 에 쓰라는 초대였다(D406). plan 의 프롬프트는 종전 그대로다."""
    ws = tmp_path / "repo"
    ws.mkdir()
    write_tail = "파일을 직접 읽고 수정·생성해 실제 산출물을 남겨라"
    read_tail = "읽고 참고할 수 있지만 파일을 만들거나 고치지 않는다"
    _, got, _ = _run(_team(), tmp_path, "research", workspace=ws)
    for nid, seen in got.items():
        assert read_tail in seen["prompt"] and write_tail not in seen["prompt"], nid
        assert seen["prompt"].index("[작업 폴더]") < seen["prompt"].index("[조사 모드]"), nid
    # 조사 run 안에서 plan 으로 좁혀진 노드도 조사 run 의 약속을 따른다 · edits run 의 research 노드는 그 노드만 읽기 전용이다
    _, got, _ = _run(_team(summarize={"permission": "plan"}), tmp_path, "research", workspace=ws)
    assert read_tail in got["summarize"]["prompt"] and write_tail not in got["summarize"]["prompt"]
    _, got, _ = _run(_team(summarize={"permission": "research"}), tmp_path, "edits", workspace=ws)
    assert read_tail in got["summarize"]["prompt"] and write_tail in got["fact_check"]["prompt"]
    # plan 도 읽기 전용이라 read_tail 을 받는다(작업 폴더 쓰기 지시와 [계획 모드] 의 충돌 해소) · edits · full 은 write_tail 유지
    _, got_plan, _ = _run(_team(), tmp_path, "plan", workspace=ws)
    assert all(read_tail in s["prompt"] and write_tail not in s["prompt"] for s in got_plan.values())
    for permission in ("edits", "full"):
        _, got, _ = _run(_team(), tmp_path, permission, workspace=ws)
        assert all(write_tail in s["prompt"] and read_tail not in s["prompt"] for s in got.values()), permission
    # edits run 안에서도 plan 을 명시한 노드는 읽기 전용 [작업 폴더] 와 [계획 모드] 를 받는다([편집 모드] 와 충돌하지 않는다)
    _, got_mixed, _ = _run(_team(summarize={"permission": "plan"}), tmp_path, "edits", workspace=ws)
    assert read_tail in got_mixed["summarize"]["prompt"] and write_tail not in got_mixed["summarize"]["prompt"]
    assert "[계획 모드]" in got_mixed["summarize"]["prompt"] and "[편집 모드]" not in got_mixed["summarize"]["prompt"]
    assert write_tail in got_mixed["fact_check"]["prompt"] and "[편집 모드]" in got_mixed["fact_check"]["prompt"]


# 조사 모드 전에 있던 꼬리 문구 그대로(바이트 단위) — plan · edits · full 의 프롬프트를 이 변경이 바꾸지 않는다는 약속을 잠근다(두 번째 델타 검토 P2).
_PLAN_TAIL = ("\n\n[계획 모드] 지금은 '계획만 세우는' 단계다. 파일·코드를 열어 읽고 조사하는 것은 허용하지만, 파일 생성·수정·삭제나 명령 실행 등 어떤 변경도 하지 마라. "
              "실제로 실행하지 말고, 무엇을 어떤 순서로 어떻게 할지 구체적인 단계별 계획만 텍스트로 제시하라.")
_EDITS_TAIL = ("\n\n[편집 모드] 작업 폴더 안의 파일을 읽고 수정·생성하는 것은 허용된다. 다만 작업 폴더 밖 경로 변경, 패키지 설치·네트워크 접근·서비스 재시작 같은 "
               "시스템 변경은 하지 마라. 그런 게 필요하면 답에 무엇이 필요한지 적어라.")
_WORKSPACE_TAIL = ("\n\n[작업 폴더] 현재 폴더가 공유 작업 공간이다. 파일을 직접 읽고 수정·생성해 실제 산출물을 남겨라. "
                   "답변에는 무엇을 했는지와 산출물 경로를 명시하라.")


_READONLY_WORKSPACE_TAIL = "\n\n[작업 폴더] 현재 폴더는 사용자의 작업 폴더다. 읽고 참고할 수 있지만 파일을 만들거나 고치지 않는다."


@pytest.mark.parametrize("permission, workspace, want", [
    ("full", False, ""), ("edits", False, _EDITS_TAIL), ("plan", False, _PLAN_TAIL),
    ("full", True, _WORKSPACE_TAIL), ("edits", True, _WORKSPACE_TAIL + _EDITS_TAIL), ("plan", True, _READONLY_WORKSPACE_TAIL + _PLAN_TAIL),
])
def test_plan_edits_and_full_tails_are_byte_identical_to_before_research_mode(tmp_path, permission, workspace, want):
    """네트워크 요청도 research 도 없는 노드의 꼬리 — edits · full 은 종전 그대로이고, plan+workspace 는 읽기 전용 [작업 폴더] 꼬리로 충돌을 없앴다."""
    ws = tmp_path / "repo"
    ws.mkdir()
    runner = TeamRunner(_team(web={}, fact={}), "q", registry_dir=REGISTRY, runs_root=tmp_path / "runs", adapter_factory=Recorder([]),
                        models=storage.list_models(), mode="cli", permission=permission, workspace=ws if workspace else None)
    assert runner._query_tails(runner.nodes["summarize"]) == want
    assert runner._query_tails() == want                                   # 노드를 안 주는 종전 호출(설계 대화 · 채팅)도 같다


def test_the_plan_tail_is_one_sentence_for_the_runner_and_the_node_chat():
    """러너와 노드 대화(조사 run 안에서 plan 으로 좁혀진 노드의 후속 질문)가 같은 plan 꼬리를 쓴다 - 두 벌이면 갈라진다. 바이트는 위 골든이 잠근다."""
    assert permissions.plan_tail(None) == _PLAN_TAIL
    assert permissions.plan_tail(False) == _PLAN_TAIL + " 네트워크에는 접근하지 마라."
    assert permissions.plan_tail(True) == _PLAN_TAIL + " 웹 검색과 원문 열람(읽기 요청)은 허용된다."
    assert permissions.chat_instructions("plan", False, "research") == permissions.plan_tail(False)
    assert permissions.chat_instructions("plan", False, "plan") == permissions.NETWORK_LINES[False]      # 조사 run 이 아니면 종전 그대로(네트워크 요청뿐)
    assert permissions.chat_instructions("plan", None, "plan") == ""
    assert permissions.chat_instructions("research", False, "research") == permissions.research_tail(False)


def test_a_network_request_always_reaches_the_prompt_even_in_a_full_run(tmp_path):
    """스위치가 없는 에이전트(agy · 외부 CLI · 조사 작업 · 터미널)에는 프롬프트가 그 요청이 닿는 유일한 길이다 — full run 의 `network: false` 노드는 꼬리가 비어 있어서 기록은 "프롬프트로만
    부탁했다" 고 적는데 프롬프트에는 부탁이 없었다(D406). 요청이 없으면 아무것도 안 붙는다."""
    _, got, _ = _run(_team(web={"network": False}, summarize={"network": True}, fact={}), tmp_path, "full")
    assert "[네트워크] 이 단계에서는 외부 네트워크에 접근하지 마라" in got["web_research"]["prompt"]
    assert "[네트워크] 웹 검색과 원문 열람(읽기 요청)은 허용된다" in got["summarize"]["prompt"]
    assert "[네트워크]" not in got["fact_check"]["prompt"]                        # 요청 없음 — 종전 그대로
    # 이미 그 요청을 말하는 꼬리(조사 · 계획 · 편집)는 같은 말을 두 번 하지 않는다
    for permission in ("research", "plan", "edits"):
        _, got, _ = _run(_team(web={"network": False}, summarize={"network": True}, fact={}), tmp_path, permission)
        assert not any("[네트워크]" in s["prompt"] for s in got.values()), permission


def test_a_node_that_asked_for_research_keeps_the_network_default_when_a_ceiling_lowers_it(tmp_path, monkeypatch):
    """노드가 research 를 청했는데 에이전트의 권한 상한(D195)이 plan 으로 눌렀다 — 청한 쪽의 기본 차단은 풀리지 않는다(D406). 예전에는 요청이 없어 kimi 의 plan 도구 목록의
    웹 도구가 그대로 열려 있었다."""
    monkeypatch.setattr(TeamRunner, "_ceiling", lambda self, node: "plan" if (node or {}).get("id") == "summarize" else None)
    run, got, _ = _run(_team(summarize={"permission": "research"}), tmp_path, "edits")
    assert got["summarize"]["research"] is None and got["summarize"]["network"] is False         # plan 이라 표지는 없지만 기본 차단은 있다
    rec = {ne["node"]: ne for ne in run["node_executions"]}["summarize"]
    assert rec["permission"] == "plan" and (rec["network"]["requested"], rec["network"]["source"]) == (False, "default")


def test_node_start_carries_the_granted_permission_and_the_request(tmp_path):
    _, _, events = _run(_team(), tmp_path, "research")
    starts = {d["node"]: d for t, d in events if t == "node_start"}
    assert {d["permission"] for d in starts.values()} == {"plan"}                 # 어댑터 단 — 기존 소비처가 읽는 값
    assert {d["granted"] for d in starts.values()} == {"research"}
    assert {nid: d["network"] for nid, d in starts.items()} == {"web_research": True, "summarize": False, "fact_check": True}


def test_runs_without_a_request_add_no_notice_and_record_an_empty_request(tmp_path):
    run, got, events = _run(_team(web={}, fact={}), tmp_path, "full")
    assert not [1 for t, _ in events if t == "network_notice"]
    assert all(ne["network"]["requested"] is None and ne["network"]["note"] is None for ne in run["node_executions"])
    assert all(not s["has_network_key"] and s["research"] is None for s in got.values())
    assert {s["permission"] for s in got.values()} == {"full"}


@needs_seed_roster
def test_a_registered_agent_team_keeps_its_network_through_preparation_and_runs_as_research(tmp_path):
    """증거 팀의 실제 모양 — 노드가 `agent_ref`(agy · claude · codex)다. 평탄화가 `network`·`policy` 를 지우지 않고, 준비 단계가 agy 의 스위치 없음을 경고한다."""
    from backend import run_prep

    team = {
        "meta": {"id": "research-scan", "name": "rs", "status": "testing"},
        "graph": {
            "nodes": [{"id": "web_research", "agent_ref": "agy", "role_prompt": "r", "network": True, "harness_mode": "isolated"},
                      {"id": "summarize", "agent_ref": "claude", "role_prompt": "r", "harness_mode": "isolated"},
                      {"id": "fact_check", "agent_ref": "codex", "role_prompt": "r", "network": True, "harness_mode": "isolated",
                       "output_contract": "structured_json", "output_schema": {"verdict": "pass|fail", "feedback": "str"}}],
            "edges": [{"from": "web_research", "to": "summarize", "transfer": {"mode": "relay", "payload": "full"}},
                      {"from": "summarize", "to": "fact_check", "transfer": {"mode": "relay", "payload": "full"}}],
            "final_output": "fact_check",
        },
        "policy": {"workspace": "none", "permission": "research"},
    }
    prep = run_prep.prepare_structure(team)
    assert prep.errors == [] and prep.structure["policy"]["permission"] == "research"
    assert any("network allowed is only a request to 'antigravity'" in w for w in prep.warnings)       # claude · codex 는 경고가 없다
    assert not any("claude-code" in w or "'codex'" in w for w in prep.warnings)
    nodes = {n["id"]: n for n in prep.structure["graph"]["nodes"]}
    assert nodes["web_research"]["network"] is True and nodes["fact_check"]["network"] is True and "network" not in nodes["summarize"]
    seen: list = []
    runner = TeamRunner(prep.structure, "q", registry_dir=REGISTRY, runs_root=tmp_path / "runs", adapter_factory=Recorder(seen),
                        models=storage.list_models(), mode="cli", permission="research", mock_headless=True)
    run = asyncio.run(runner.run())
    assert run["status"] == "completed"
    assert {(s["node"], s["permission"], s["research"], s["network"]) for s in seen} == {
        ("web_research", "plan", True, True), ("summarize", "plan", True, False), ("fact_check", "plan", True, True)}


# ── 세션 경계 ────────────────────────────────────────────────────────
def _key(struct, tmp_path, permission, nid="summarize"):
    seen: list = []
    runner = TeamRunner(struct, "q", registry_dir=REGISTRY, runs_root=tmp_path / "runs", adapter_factory=Recorder(seen),
                        models=storage.list_models(), mode="cli", permission=permission)
    node = runner.nodes[nid]
    return runner._session_key(nid, node, next(m for m in runner.models if m["id"] == node["model"]["id"]))


def test_session_keys_separate_research_from_plan_and_network_from_none(tmp_path):
    team = _team(summarize={})
    plan, research = _key(team, tmp_path, "plan"), _key(team, tmp_path, "research")
    assert plan != research                      # 어댑터 단은 같은 plan 이지만 claude 의 플래그가 갈린다 — 세션을 잇지 않는다
    with_net = _key(_team(summarize={"network": True}), tmp_path, "edits")
    without = _key(_team(summarize={}), tmp_path, "edits")
    assert with_net != without
    assert _key(_team(summarize={}), tmp_path, "edits") == without               # 해당 없는 노드의 열쇠는 안 흔들린다


# ── 노드 대화 ────────────────────────────────────────────────────────
def test_node_chat_on_a_research_node_gets_plan_and_the_same_network(tmp_path, monkeypatch):
    from backend import node_chat

    monkeypatch.setattr(storage, "list_models", lambda: [{"id": "fake", "interface": "cli"}])
    seen: dict = {}

    class Fake:
        supports_session = False

        async def call(self, prompt, spec, ws, **kw):
            seen.update(permission=kw.get("permission"), network=spec.get("_network"), research=spec.get("_research"))
            return AdapterResult(text="ok", duration=0.01, ok=True)

    node = {"id": "a", "model": {"id": "fake"}, "role_prompt": "x", "network": True}
    run = {"run_id": "r1", "status": "completed", "permission": "research", "run_dir": str(tmp_path),
           "structure": {"graph": {"nodes": [node]}, "policy": {}},
           "node_executions": [{"node": "a", "model": "fake", "output_raw": "prev", "prompt_composed": "q"}]}
    out = asyncio.run(node_chat._node_turn("r1", "a", "hi", run=run, done=True, adapter_factory=lambda e: Fake()))
    assert out["ok"] and seen == {"permission": "plan", "network": True, "research": True}
    # 요청이 없는 조사 노드는 대화에서도 차단이다
    run["structure"]["graph"]["nodes"] = [{k: v for k, v in node.items() if k != "network"}]
    out = asyncio.run(node_chat._node_turn("r1", "a", "hi", run=run, done=True, adapter_factory=lambda e: Fake()))
    assert out["ok"] and seen["network"] is False and seen["research"] is True


class _Chat:
    """노드 대화 한 턴을 부르는 도구 - 어댑터가 받은 프롬프트 · 노드 사본 · 권한을 모두 적는다(실모델 · 실 CLI 없음)."""

    EXTERNAL = {"id": "ext", "interface": "cli", "adapter": "external", "command": "ext", "cli": {"args": ["{prompt}"]}}   # 프롬프트가 유일한 제한인 어댑터

    def __init__(self, tmp_path, monkeypatch, entry=None, resumable=False):
        from backend import node_chat

        self.node_chat, self.tmp_path, self.calls = node_chat, tmp_path, []
        self.entry = entry or {"id": "fake", "interface": "cli"}
        monkeypatch.setattr(storage, "list_models", lambda: [self.entry])
        calls, resumable_ = self.calls, resumable

        class Fake:
            supports_session = resumable_

            async def call(self, prompt, spec, ws, *, resume_token=None, permission=None, **kw):
                calls.append({"prompt": prompt, "permission": permission, "research": spec.get("_research"), "network": spec.get("_network"),
                              "resume_token": resume_token})
                return AdapterResult(text="ok", duration=0.01, ok=True, session_token=resume_token)

        self.factory = lambda e: Fake()

    def ask(self, node, permission, *, previous="q", policy=None, run_network=None, token=None, message="check your conclusion"):
        record = {"node": "a", "model": self.entry["id"], "output_raw": "prev", "prompt_composed": previous}
        if token:
            record["session_token"] = token
        run = {"run_id": "r1", "status": "completed", "permission": permission, "run_dir": str(self.tmp_path),
               "structure": {"graph": {"nodes": [{"id": "a", "model": {"id": self.entry["id"]}, "role_prompt": "x", **node}]},
                            "policy": policy or {}},
               "node_executions": [record]}
        if run_network is not None:
            run["network"] = run_network
        out = asyncio.run(self.node_chat._node_turn("r1", "a", message, run=run, done=True, adapter_factory=self.factory))
        assert out["ok"], out
        return out, self.calls[-1], run


def test_node_chat_repeats_the_research_and_network_instructions_outside_the_fence(tmp_path, monkeypatch):
    """노드 대화는 같은 노드를 새 프로세스로 다시 부른다 - 어댑터의 네이티브 제한은 플래그로 다시 걸리지만 프롬프트가 유일한 제한인 어댑터(외부 CLI)에는
    처음 run 의 `[조사 모드]` 꼬리가 이어지지 않았고(맥락 모드는 지난 프롬프트의 마지막 1,000자만 싣는다) 읽기 전용도 네트워크 차단도 닿지 않았다(D406 - Codex 검토)."""
    chat = _Chat(tmp_path, monkeypatch, entry=_Chat.EXTERNAL)
    old = TeamRunner._research_tail(False) + ("x" * 5000)                 # 긴 상류 입력 - 처음 꼬리가 마지막 1,000자 밖으로 밀려난다
    out, call, _ = chat.ask({}, "research", previous=old)
    prompt = call["prompt"]
    assert out["mode"] == "context" and "[조사 모드]" in prompt and "외부 네트워크에 접근하지 마라" in prompt
    assert "계획만" not in prompt and "결과" in prompt                      # 계획서가 아니라 조사 결과를 내라고 시킨다
    fence_end = prompt.index("[조사 모드]")                                  # 신뢰 지시는 이전 교환의 불신 펜스 밖, 사용자의 질문 앞에 있다
    assert prompt.index("네가 낸 답(꼬리)") < fence_end < prompt.index("[그 일에 대한 사용자의 질문]")
    assert "[조사 모드]" not in prompt[:prompt.index("[이 run 에서 네가 앞서 한 교환")]
    assert prompt.rstrip().endswith("check your conclusion")
    assert (call["permission"], call["research"], call["network"]) == ("plan", True, False)
    # 허용을 청한 조사 노드는 허용 문장을 받는다
    _, call, _ = chat.ask({"network": True}, "research", previous=old)
    assert "웹 검색과 원문 열람(읽기 요청)은 허용된다 — 출처는 직접 열어" in call["prompt"] and "접근하지 마라" not in call["prompt"].split("[조사 모드]")[1]
    # edits run 의 research 노드도 같은 지시를 받는다. 조사 run 안에서 plan 으로 좁혀진 노드는 **조사 꼬리를 받지 않는다** - 러너가 그 노드에 준 것은 plan 꼬리이고 "계획이 아니라 조사 결과를
    # 내라" 는 그것과 부딪친다(Codex 검토 2라운드). 대신 러너가 준 그 plan 꼬리(읽기 전용 + 조사 run 의 기본 차단)를 다시 받는다 - 안 받으면 프롬프트가 유일한 제한인 어댑터에서 조사 run 의
    # 읽기 전용 약속이 대화에서 사라진다(독립 훑기, D406)
    assert "[조사 모드]" in chat.ask({"permission": "research"}, "edits")[1]["prompt"]
    narrowed = chat.ask({"permission": "plan"}, "research", previous=old)[1]["prompt"]
    assert "[조사 모드]" not in narrowed and "결과(사실·근거·출처)" not in narrowed
    at = narrowed.index("[계획 모드]")                                              # 불신 펜스 밖, 질문 앞이다
    assert narrowed.index("네가 낸 답(꼬리)") < at < narrowed.index("[그 일에 대한 사용자의 질문]")
    assert "어떤 변경도 하지 마라" in narrowed[at:] and narrowed.split("[그 일에 대한 사용자의 질문]")[0].rstrip().endswith("네트워크에는 접근하지 마라.")
    # 에이전트의 plan 상한이 research 노드를 누른 경우: 조사 run 이 아니면(여기는 edits run) 러너도 그 노드에 plan 꼬리를 주지 않으니 대화도 네트워크 문장만이다
    monkeypatch.setattr(chat.node_chat, "_ceiling_for", lambda spec: "plan")
    capped = chat.ask({"permission": "research"}, "edits")
    assert capped[1]["research"] is None and (capped[1]["permission"], capped[1]["network"]) == ("plan", False)
    assert "[조사 모드]" not in capped[1]["prompt"] and "[네트워크] 이 단계에서는 외부 네트워크에 접근하지 마라" in capped[1]["prompt"]
    # 조사 run 에서 plan 상한이 research 노드를 누르면 plan 꼬리를 받는다(러너와 같다)
    pinned = chat.ask({"permission": "research"}, "research")
    assert pinned[1]["research"] is None and "[계획 모드]" in pinned[1]["prompt"] and "[조사 모드]" not in pinned[1]["prompt"]
    resumable = _Chat(tmp_path, monkeypatch, resumable=True)
    out, call, _ = resumable.ask({"permission": "plan"}, "research", token="tok-1", message="why?")
    assert out["mode"] == "resume" and "[조사 모드]" not in call["prompt"] and call["prompt"].startswith("why?")
    assert call["prompt"].endswith(permissions.plan_tail(False)) and "[계획 모드]" in call["prompt"]
    # 조사 run 이 아닌 run 의 plan 노드는 종전 그대로 - 아무것도 안 붙는다
    assert "[계획 모드]" not in resumable.ask({}, "plan", token="tok-1", message="why?")[1]["prompt"]


def test_node_chat_resume_sends_the_same_instructions_after_the_question(tmp_path, monkeypatch):
    chat = _Chat(tmp_path, monkeypatch, resumable=True)
    out, call, _ = chat.ask({}, "research", token="tok-7", message="why?")
    assert out["mode"] == "resume" and call["resume_token"] == "tok-7"
    assert call["prompt"].startswith("why?") and "[조사 모드]" in call["prompt"] and "접근하지 마라" in call["prompt"]
    _, call, _ = chat.ask({"network": True}, "research", token="tok-7", message="why?")
    assert "허용된다" in call["prompt"]


def test_node_chat_states_a_network_request_even_outside_research_mode(tmp_path, monkeypatch):
    """조사 모드가 아닌 노드도 네트워크 요청이 있으면 그 한 문장을 받는다 - 요청이 없으면 대화의 프롬프트가 종전과 한 글자도 다르지 않다."""
    chat = _Chat(tmp_path, monkeypatch, entry=_Chat.EXTERNAL)
    _, call, _ = chat.ask({"network": False}, "edits")
    assert "[네트워크] 이 단계에서는 외부 네트워크에 접근하지 마라" in call["prompt"] and "[조사 모드]" not in call["prompt"]
    _, call, _ = chat.ask({"network": True}, "full")
    assert "[네트워크] 웹 검색과 원문 열람(읽기 요청)은 허용된다" in call["prompt"]
    _, call, run = chat.ask({}, "edits")
    node = run["structure"]["graph"]["nodes"][0]
    assert call["prompt"] == chat.node_chat.context_prompt(node, run["node_executions"][0], "check your conclusion")
    assert "[네트워크]" not in call["prompt"] and "[조사 모드]" not in call["prompt"]
    _, call, _ = chat.ask({}, "plan")                                                # plan 도 종전 그대로 - 네이티브 제한뿐이다
    assert "[조사 모드]" not in call["prompt"] and "[네트워크]" not in call["prompt"]


def test_node_chat_reports_what_the_adapter_cannot_hold(tmp_path, monkeypatch):
    """러너가 노드 시작 때 이벤트로 알리는 것을(`network_notice` · `permission_notice`) 대화는 응답의 `warnings` 와 `node_chat` 이벤트로 알린다(D406). 걸 것이 없으면 키가 없다."""
    import json

    chat = _Chat(tmp_path, monkeypatch, entry=_Chat.EXTERNAL)
    out, _, _ = chat.ask({}, "research")
    assert out["warnings"] == ["network denied — network is denied only in the prompt — this agent has no switch for it",
                               "read-only — read-only research is only a request in the prompt — this agent does not enforce it"]
    logged = [json.loads(line) for line in (tmp_path / "events.ndjson").read_text(encoding="utf-8").splitlines()]
    assert logged[-1]["event"] == "node_chat" and logged[-1]["warnings"] == out["warnings"]
    out, _, _ = chat.ask({"network": True}, "edits")                                  # 요청만 있고 읽기 전용 약속은 없다 - 네트워크 경고 하나
    assert out["warnings"] == ["network allowed — network is allowed only in the prompt — this agent has no switch for it"]
    plain = _Chat(tmp_path, monkeypatch, entry={"id": "claude-code", "command": "claude", "interface": "cli"})
    out, _, _ = plain.ask({"network": True}, "research")                              # claude 격리 노드는 벤더 장치로 건다 - 알릴 것이 없다
    assert "warnings" not in out
    out, _, _ = plain.ask({}, "full")
    assert "warnings" not in out


def test_a_session_planted_from_outside_is_recorded_as_resumed_on_an_agent_that_cannot_rebind_its_tools(tmp_path):
    """채팅의 앞 턴 열쇠로 심은 세션을 상속 모드의 kimi 가 **이으면** 도구 제한(`--agent-file`)이 닿지 않는다 - 기록과 안내가 "웹 도구를 껐다" 고 하면 거짓이다(D406, Codex 4라운드).
    run 안에서 만든 세션이나 격리 모드는 그대로다. 실제 `HeadlessSession.send` 를 지나고, 어댑터가 받은 재개 열쇠가 판정과 같은 쪽을 가리킨다(Codex 5라운드 - 열쇠가 심겼다는
    이유만으로 낮추면 재개하지 못하는 세션이 새 대화를 열어 이번 호출의 제한을 거는데도 거짓으로 적는다)."""
    def team(**extra):
        return {"meta": {"id": "t", "name": "t", "status": "testing"}, "policy": {"workspace": "none"},
                "graph": {"nodes": [_node("a", "kimi", **{"memory": "session", "network": False, **extra})], "final_output": "a"}}

    def go(struct, **kw):
        run, got, events = _run(struct, tmp_path, "research", **kw)
        row = run["node_executions"][0]
        notes = {t: d["note"] for t, d in events if t in ("network_notice", "permission_notice")}
        return row, notes, got["a"]["resume_token"]

    levels = lambda row: (row["network"]["enforcement"], row["permission_enforcement"])  # noqa: E731
    lowered = "the resumed session keeps the tools it started with"
    planted = {"session_tokens": {"a": "tok-from-chat"}}

    row, notes, sent = go(team(harness_mode="inherit"), resumable=True)                         # 심은 세션 없음 - 이 run 의 도구 정책으로 묶인다
    assert levels(row) == ("partial", "partial") and sent is None and lowered not in " ".join(notes.values())
    row, notes, sent = go(team(harness_mode="inherit"), resumable=True, **planted)              # 앞 턴의 세션을 실제로 잇는다
    assert sent == "tok-from-chat" and levels(row) == ("prompt-only", "prompt-only")
    assert row["network"]["effective"] is None and lowered in row["network"]["note"]
    assert lowered in notes["network_notice"] and lowered in notes["permission_notice"]
    row, notes, sent = go(team(harness_mode="inherit"), **planted)                              # 재개하지 못하는 세션 - 심은 열쇠는 어댑터에 안 가고 새 대화가 이번 제한을 건다
    assert sent is None and levels(row) == ("partial", "partial")
    assert lowered not in " ".join(notes.values()) and "your own settings for this agent" in notes["network_notice"]
    row, _, sent = go(team(harness_mode="inherit", memory="stateless"), resumable=True, **planted)  # 재개할 수 있어도 세션을 안 쓰는 노드는 열쇠를 쓰지 않는다
    assert sent is None and levels(row) == ("partial", "partial")
    row, _, sent = go(team(harness_mode="isolated"), resumable=True, **planted)                 # 격리 모드는 호출별 홈의 전역 스위치가 재개한 세션에도 닿는다
    assert sent == "tok-from-chat" and levels(row) == ("enforced", "enforced")
