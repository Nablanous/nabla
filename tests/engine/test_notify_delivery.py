"""알림 전달(D182) — 글 · 구독 해석 · 재시도와 백오프 · 속도 제한 · 중복 · 실패 기록, 그리고 run 끝 · 승인 대기 · Routine 의 훅.

실네트워크는 없다 — httpx `MockTransport` 가 받는 쪽을 흉내 낸다. 시계와 잠은 가짜라 백오프를 기다리지 않는다.
시험의 웹훅 주소는 일부러 실제 Slack 꼴(`T…/B…/24자`)을 벗어난다 — 비밀 검색기가 진짜 주소로 오인하지 않게.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend import approval_policy, atomic_io, audit, notifications, notify_delivery
from backend.notifications import Alert
from backend.notify_delivery import Notifier, run_context
from _optional import has

SLACK = "https://hooks.slack.com/services/fixture_team/fixture_hook/not-a-real-token-4321"
BUZZ = "https://fixture.communities.buzz.xyz/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"
BUZZ_SECRET = "fixture-webhook-secret-0042"
SECRETS = ("not-a-real-token-4321", "3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f", BUZZ_SECRET)  # gitleaks:allow - 지어낸 Buzz 훅 id. 경로가 UUID 여야 해(notifications._BUZZ_PATH) 낱말을 넣을 수 없다
OPS, TEAM, OFF = "aaaaaaaaaa", "bbbbbbbbbb", "cccccccccc"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "nabla"))
    before = {k for k in os.environ if k.startswith("NOTIFY_")}
    yield tmp_path / "nabla"
    for key in {k for k in os.environ if k.startswith("NOTIFY_")} - before:
        os.environ.pop(key, None)


class Clock:
    """가짜 단조 시계 — 잠은 시계를 밀기만 한다."""

    def __init__(self):
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        self.slept.append(round(seconds, 3))
        self.now += seconds


def _doc(agent=None, routine=None):
    return notifications._clean({
        "channels": {OPS: {"kind": "slack", "name": "Ops", "host": "hooks.slack.com"},
                     TEAM: {"kind": "buzz", "name": "Team", "host": "fixture.communities.buzz.xyz"},
                     OFF: {"kind": "slack", "name": "Off", "enabled": False, "host": "hooks.slack.com"}},
        "subscriptions": {"agent": agent or {}, "routine": routine or {}}})


def _names(ident):
    return {"claude": "Claude Code", "codex": "Codex <!channel> & <@U1>"}.get(ident)


def _ctx(**extra):
    structure = {"meta": {"id": "research", "name": "Research review"},
                 "graph": {"nodes": [{"id": "a", "agent_ref": "claude"},
                                     {"id": "b", "kind": "agent", "model": {"id": "codex"}},
                                     {"id": "lead", "agent_ref": "claude", "is_template": True, "pool": ["kimi"]},
                                     {"id": "gate", "kind": "human"}]}}
    return {**run_context(structure, run_id="1a2b3c4d5e6f"), **extra}


def _summary(status="failed", output="SECRET OUTPUT TEXT"):
    return {"status": status, "seconds": 184.2, "output": output, "workspace": None}


def _channel(root, kind="slack"):
    if kind == "slack":
        return notifications.create_channel("slack", "Ops", SLACK)
    return notifications.create_channel("buzz", "Team", BUZZ, BUZZ_SECRET)


def _alert(key="k1", event="run_failed", **extra):
    return Alert(key=key, event=event, headline="Run failed", lines=["Agent: Claude Code", "Run 1a2b3c4d5e6f"],
                 fields=notifications._fields(event, status="failed", agent="Claude Code", run_id="1a2b3c4d5e6f"),
                 run_id="1a2b3c4d5e6f", **extra)


def _transport(responses, seen):
    """차례로 응답한다 — 값이 예외면 던진다."""
    queue = list(responses)

    def handler(request):
        seen.append(request)
        item = queue.pop(0) if queue else httpx.Response(200, text="ok")
        if isinstance(item, Exception):
            raise item
        return item
    return httpx.MockTransport(handler)


# ── 구독 해석 · 글 ───────────────────────────────────────────────────────

def test_run_context_reads_agent_refs_model_ids_and_pools():
    ctx = _ctx()
    assert ctx["agents"] == ["claude", "codex", "kimi"]
    assert ctx["team"] == "Research review" and ctx["automation_id"] is None and ctx["task"] is False
    assert run_context({}, run_id="r", source="chat", origin={"task_id": "task_1", "connection": "c"})["task"] is True
    solo = run_context({"meta": {"id": "agent_claude", "name": "Agent · Claude Code"},
                        "graph": {"nodes": [{"id": "agent", "agent_ref": "claude"}]}}, run_id="r")
    assert solo["team"] is None and solo["agents"] == ["claude"]
    assert run_context(None, run_id="r")["agents"] == []
    odd = run_context({"graph": {"nodes": [{"id": "x", "pool": "abc"}, "not a node"]}}, run_id="r")
    assert odd["agents"] == [] and run_context({"graph": {"nodes": "abc"}}, run_id="r")["agents"] == []


def test_run_end_alert_groups_agents_per_channel_and_carries_no_output():
    doc = _doc(agent={"claude": {"channels": [OPS, TEAM], "events": ["run_failed"]},
                      "codex": {"channels": [OPS], "events": ["run_failed", "run_finished"]},
                      "kimi": {"channels": [OFF], "events": ["run_failed"]}})
    plans = notifications.plan_run_end(doc, _ctx(), _summary(), _names)
    assert [cid for cid, _ in plans] == [OPS, TEAM]               # 꺼진 채널(OFF)은 없다 · 같은 채널은 하나
    ops = dict(plans)[OPS]
    assert ops.lines == ["Agents: Claude Code, Codex <!channel> & <@U1>", "Team: Research review",
                         "Status: failed · 3 min 4 s", "Run 1a2b3c4d5e6f"]
    slack = notifications.render("slack", ops)["text"]
    assert "<!channel>" not in slack and "&lt;!channel&gt; &amp; &lt;@U1&gt;" in slack
    assert slack.startswith("*Nabla · Run failed*\n")
    buzz = notifications.render("buzz", dict(plans)[TEAM])
    assert set(buzz) == {"source", "event", "title", "message", "status", "agent", "team", "squad", "routine", "run_id", "at", "excerpt"}
    assert buzz["team"] == "Research review" and buzz["squad"] == buzz["team"]      # 옛 템플릿 변수 `{{trigger.squad}}` 도 유지한다(D501)
    assert all(isinstance(v, str) for v in buzz.values())
    assert buzz["message"].startswith("Nabla · Run failed\nAgent: Claude Code\n") and buzz["routine"] == ""
    for cid, alert in plans:
        assert "SECRET OUTPUT" not in json.dumps(notifications.render("slack", alert)) + json.dumps(notifications.render("buzz", alert))


@pytest.mark.parametrize("ctx_extra,summary,expected", [
    ({}, _summary("completed"), []),                                         # 끝남은 구독하지 않았다
    ({}, _summary("stopped"), []),                                           # 멈춘 run 은 보내지 않는다
    ({"source": "chat"}, _summary("failed"), []),                            # Chat 턴은 chat 을 켜야
    ({"source": "chat", "task": True}, _summary("failed"), [OPS]),           # 에이전트에게 맡긴 Task 는 채팅 턴으로 돌아도 보낸다
    ({"automation_id": "daily"}, _summary("failed"), []),                    # Routine run 은 Routine 의 구독이 맡는다
    ({"source": "automation"}, _summary("failed"), []),                      # 재개된 Routine run(origin 없음)도 Routine 의 것이다
    ({"platform_agent": "del"}, _summary("failed"), []),                     # Del 의 설계 턴
    ({}, _summary("aborted_budget"), [OPS]),
    ({}, _summary("verification_failed"), [OPS]),                            # 검증 미통과(D410)는 끝났어도 실패 알림이다 — 성공 알림이 아니다
])
def test_run_end_filters(ctx_extra, summary, expected):
    doc = _doc(agent={"claude": {"channels": [OPS], "events": ["run_failed"]}})
    assert [cid for cid, _ in notifications.plan_run_end(doc, _ctx(**ctx_extra), summary, _names)] == expected


def test_chat_runs_need_chat_opt_in():
    doc = _doc(agent={"claude": {"channels": [OPS], "events": ["run_finished"], "chat": True}})
    plans = notifications.plan_run_end(doc, _ctx(source="chat"), _summary("completed"), _names)
    assert len(plans) == 1 and plans[0][1].headline == "Run finished"


def test_agents_past_the_old_cap_still_match_and_the_text_names_only_a_few():
    """에이전트가 많아도 구독 맞추기는 run 의 에이전트 전부로 한다 — 예전엔 32개에서 잘라 33번째부터의 구독이 조용히 빠졌다(Codex P2).
    글은 이름 `NAMES_SHOWN` 개와 남은 수만 싣고, 이름 풀기도 그만큼만 한다."""
    nodes = [{"id": f"n{i}", "agent_ref": f"agent{i:02d}"} for i in range(40)]
    ctx = run_context({"meta": {"id": "big", "name": "Big team"}, "graph": {"nodes": nodes}}, run_id="1a2b3c4d5e6f")
    assert len(ctx["agents"]) == 40
    doc = _doc(agent={"agent39": {"channels": [OPS], "events": ["run_failed", "approval_needed"]}})
    asked = []

    def name_of(ident):
        asked.append(ident)
        return None

    plans = notifications.plan_run_end(doc, ctx, _summary(), name_of)
    assert [cid for cid, _ in plans] == [OPS] and plans[0][1].lines[0] == "Agent: agent39"
    asked.clear()
    gate = notify_delivery.summarize_approval("approval_required", {"node": "gate", "iteration": 1})
    plans = notifications.plan_approval(doc, ctx, gate, name_of, lambda _: None)
    assert [cid for cid, _ in plans] == [OPS]                          # 사람 노드는 run 의 에이전트 모두 — 마지막 것의 구독도
    shown = notifications.NAMES_SHOWN
    listed = ", ".join(f"agent{i:02d}" for i in range(shown)) + f" and {40 - shown} more"
    assert plans[0][1].lines[0] == "Agents: " + listed and plans[0][1].fields["agent"] == listed
    assert len(asked) == shown


def test_a_resumed_task_run_keeps_the_task_marker():
    """재개(`/runs/{id}/resume`)는 `origin` 없이 `source: chat` 만 잇는다 — 알림은 원본 기록의 Task 표지를 읽어 Chat 턴으로 거르지 않는다
    (Codex P2). 맡기지 않은 Chat 턴을 재개한 run 은 그대로 거른다."""
    solo = {"meta": {"id": "agent_claude"}, "graph": {"nodes": [{"id": "agent", "agent_ref": "claude"}]}}
    task_run = {"run_id": "aaaaaaaaaaaa", "source": "chat", "origin": {"task_id": "task_1", "connection": "c"}}
    first = run_context(solo, run_id="aaaaaaaaaaaa", source="chat", origin=task_run["origin"])
    resumed = run_context(solo, run_id="bbbbbbbbbbbb", source="chat", resume_from=task_run)
    chat = run_context(solo, run_id="cccccccccccc", source="chat", resume_from={"run_id": "dddddddddddd", "source": "chat"})
    assert (first["task"], resumed["task"], chat["task"]) == (True, True, False)
    assert resumed["lineage"] is None and chat["lineage"] is None
    doc = _doc(agent={"claude": {"channels": [OPS], "events": ["run_failed"]}})
    for ctx, expected in ((first, [OPS]), (resumed, [OPS]), (chat, [])):
        assert [cid for cid, _ in notifications.plan_run_end(doc, ctx, _summary(), _names)] == expected


def _run_record(root, run_id, **fields):
    atomic_io.write_json(root / "runs" / "2026-10-13" / f"run_{run_id}" / "run.json",
                         {"run_id": run_id, "status": "failed", **fields})


async def test_a_resume_of_a_resumed_task_run_reads_the_chain_only_when_it_matters(root, monkeypatch):
    """재개를 재개한 run 은 원본까지의 `resumed_from` 사슬을 전달 스레드에서 거슬러 Task 표지를 찾는다. 기록을 읽는 일이라 Chat 턴
    거르기가 정말 갈릴 때만 읽고, 끊긴 사슬 · 고리는 Task 가 아니다."""
    from backend import storage

    _run_record(root, "aaaaaaaaaaaa", source="chat", origin={"task_id": "task_1", "connection": "c"})
    _run_record(root, "bbbbbbbbbbbb", source="chat", resumed_from="aaaaaaaaaaaa")
    solo = {"meta": {"id": "agent_claude"}, "graph": {"nodes": [{"id": "agent", "agent_ref": "claude"}]}}
    ctx = run_context(solo, run_id="cccccccccccc", source="chat", resume_from=storage.get_run("bbbbbbbbbbbb"))
    assert ctx["task"] is False and ctx["lineage"] == "aaaaaaaaaaaa"
    reads = []
    real_get_run = storage.get_run
    monkeypatch.setattr(storage, "get_run", lambda rid: reads.append(rid) or real_get_run(rid))
    cid = _channel(root)
    notifications.set_subscription("agent", "claude", channels=[cid], events=["run_failed"], chat=True)
    assert len(notify_delivery._plan("run", ctx, _summary())) == 1 and reads == []       # Chat 턴도 받는 구독 — 읽을 까닭이 없다
    notifications.set_subscription("agent", "claude", channels=[cid], events=["run_finished"])
    assert notify_delivery._plan("run", ctx, _summary()) == [] and reads == []          # 이 사건의 구독이 없다
    notifications.set_subscription("agent", "claude", channels=[cid], events=["run_failed"])
    assert [c for c, _ in notify_delivery._plan("run", ctx, _summary())] == [cid] and reads == ["aaaaaaaaaaaa"]
    _run_record(root, "eeeeeeeeeeee", source="chat", resumed_from="ffffffffffff")
    _run_record(root, "ffffffffffff", source="chat", resumed_from="eeeeeeeeeeee")
    assert notify_delivery._task_lineage("eeeeeeeeeeee") is False                      # 고리 — 한 바퀴에서 멈춘다
    assert notify_delivery._task_lineage("0123456789ab") is False                      # 원본 기록이 없다


def test_excerpt_is_opt_in_redacted_and_short():
    home = os.path.expanduser("~")
    output = f"Done. Wrote {home}\\notes\\plan.md with api_key=sk-fixturefixturefixture1234 " + "x" * 600
    doc = _doc(agent={"claude": {"channels": [OPS], "events": ["run_failed"], "excerpt": True}})
    alert = notifications.plan_run_end(doc, _ctx(), _summary(output=output), _names)[0][1]
    assert alert.excerpt and len(alert.excerpt) <= notifications.EXCERPT_CHARS
    assert home not in alert.excerpt and "sk-fixture" not in alert.excerpt and "<redacted>" in alert.excerpt
    assert notifications.render("slack", alert)["text"].splitlines()[-1].startswith("> ")


def test_approval_alerts_name_the_tool_and_categories_but_not_the_command():
    doc = _doc(agent={"codex": {"channels": [OPS], "events": ["approval_needed"]},
                      "claude": {"channels": [TEAM], "events": ["approval_needed"]}})
    action = notify_delivery.summarize_approval("permission_required", {
        "node": "b", "iteration": 2, "approval": {"id": "ap1", "agent": "codex", "categories": ["delete", "made_up"],
                                                  "action": {"tool": "Bash", "command": "rm -rf /secret/place",
                                                             "preview": "TOKEN=abc"}}})
    plans = notifications.plan_approval(doc, _ctx(), action, _names, lambda _: None)
    assert [cid for cid, _ in plans] == [OPS]                                 # 그 노드의 에이전트(codex)에만
    alert = plans[0][1]
    assert alert.headline == "Needs approval"
    text = notifications.render("slack", alert)["text"]
    assert "wants to use Bash (deletion)" in text and "Node: b" in text and "rm -rf" not in text and "TOKEN" not in text
    titled = notify_delivery.summarize_approval("permission_required", {"approval": {"action": {"tool": "cat /srv/private/plan.md"}}})
    assert titled["tool"] == "cat <path>"                                     # 명령을 담은 도구 이름(ACP)도 경로는 밖으로 나가지 않는다
    gate = notify_delivery.summarize_approval("approval_required", {"node": "gate", "iteration": 1,
                                                                   "prompt": "Ship the SECRET plan?"})
    plans = notifications.plan_approval(doc, _ctx(), gate, _names, lambda _: None)
    assert sorted(cid for cid, _ in plans) == [OPS, TEAM]                      # 사람 노드는 run 의 에이전트 모두
    assert all("SECRET" not in json.dumps(notifications.render("buzz", a)) for _, a in plans)
    assert plans[0][1].headline == "Needs your input"
    routine_doc = _doc(routine={"daily": {"channels": [TEAM], "events": ["approval_needed"]}})
    plans = notifications.plan_approval(routine_doc, _ctx(automation_id="daily"), gate, _names, lambda _: "Daily brief")
    assert [cid for cid, _ in plans] == [TEAM] and plans[0][1].routine_id == "daily"
    assert "Routine: Daily brief" in plans[0][1].lines
    assert notifications.plan_approval(doc, _ctx(platform_agent="del"), gate, _names, lambda _: None) == []
    assert notifications.plan_approval(doc, _ctx(source="automation"), gate, _names, lambda _: None) == []


@pytest.mark.parametrize("result,notice,expected", [
    ("completed", "notify.sent", "routine_result"), ("completed", "notify.suppressed", None),
    ("parse_error", "notify.suppressed", "routine_failed"), ("failed", None, "routine_failed"),
    ("launch_failed", None, "routine_failed"), ("stopped", "notify.suppressed", None),
    ("verification_failed", None, "routine_failed"),
])
def test_routine_alerts_follow_its_notify_policy(result, notice, expected):
    doc = _doc(routine={"daily": {"channels": [OPS, OFF], "events": ["routine_result", "routine_failed"]}})
    summary = {"id": "daily", "name": "Daily brief", "run_id": "9f8e7d6c5b4a", "result": result, "notice": notice,
               "title": "Three meetings today", "body": "SECRET body", "at": "2026-10-13T00:00:00+00:00"}
    plans = notifications.plan_routine_end(doc, summary)
    assert [a.event for _, a in plans] == ([expected] if expected else [])
    if expected == "routine_result":
        assert plans[0][1].lines == ["Routine: Daily brief", "Report: Three meetings today", "Run 9f8e7d6c5b4a"]
    for _, alert in plans:
        assert "SECRET" not in json.dumps(notifications.render("buzz", alert))


def test_the_title_of_a_report_leaves_without_a_path_or_a_key(root):
    """Chat 에서 돈 회차의 제목은 에이전트가 쓴 답의 첫 줄이다(D900)."""
    doc = _doc(routine={"daily": {"channels": [OPS], "events": ["routine_result"]}})
    said = "Moved C:/Users/someone/private/plan.md with api_key=sk-ant-REDACTED0123456789abcdef and kept src/app.py"
    [(_, alert)] = notifications.plan_routine_end(doc, {"id": "daily", "name": "Daily brief", "run_id": "", "result": "completed", "notice": "notify.sent", "title": said})
    assert alert.lines[1].startswith("Report: Moved ") and "someone" not in alert.lines[1] and "sk-ant" not in alert.lines[1]


# ── 보내기 ──────────────────────────────────────────────────────────────

async def test_buzz_sends_header_secret_and_stable_json(root):
    cid = _channel(root, "buzz")
    seen = []
    notifier = Notifier(transport=_transport([httpx.Response(202, json={"run_id": "x"})], seen))
    outcome, kind = await notifier.deliver(cid, _alert())
    await notifier.close()
    assert outcome == {"status": "sent", "error": None, "attempts": 1} and kind == "buzz"
    req = seen[0]
    assert str(req.url) == BUZZ and req.headers["x-webhook-secret"] == BUZZ_SECRET
    assert req.headers["content-type"] == "application/json"
    body = json.loads(req.content)
    assert body["message"] == "Nabla · Run failed\nAgent: Claude Code\nRun 1a2b3c4d5e6f" and body["event"] == "run_failed"


async def test_transient_failures_retry_with_backoff_and_retry_after(root):
    cid = _channel(root)
    seen, clock = [], Clock()
    notifier = Notifier(transport=_transport([httpx.Response(503), httpx.Response(429, headers={"Retry-After": "7"}),
                                              httpx.Response(200, text="ok")], seen),
                        sleep=clock.sleep, clock=clock, jitter=lambda: 1.0)
    outcome, _ = await notifier.deliver(cid, _alert())
    await notifier.close()
    assert outcome == {"status": "sent", "error": None, "attempts": 3}
    assert clock.slept == [2.0, 7.0] and len(seen) == 3


@pytest.mark.parametrize("response,error", [
    (httpx.Response(404, text="no_service"), "slack_no_service"),
    (httpx.Response(400, text="invalid_payload"), "slack_invalid_payload"),
    (httpx.Response(403, text="something we do not know"), "http_403"),
    (httpx.Response(302, headers={"Location": "https://elsewhere.example.com/collect"}), "redirect"),
])
async def test_client_errors_and_redirects_fail_at_once(root, response, error):
    cid = _channel(root)
    seen, clock = [], Clock()
    notifier = Notifier(transport=_transport([response], seen), sleep=clock.sleep, clock=clock)
    outcome, _ = await notifier.deliver(cid, _alert())
    await notifier.close()
    assert outcome == {"status": "failed", "error": error, "attempts": 1}
    assert len(seen) == 1 and clock.slept == []                    # 리디렉트를 따라가지 않는다


async def test_network_errors_retry_and_never_log_the_url(root, caplog):
    caplog.set_level(logging.DEBUG)
    cid = _channel(root)
    seen, clock = [], Clock()
    boom = [httpx.ConnectError(f"cannot reach {SLACK}"), httpx.ReadTimeout(f"slow {SLACK}"),
            httpx.ConnectError(f"cannot reach {SLACK}")]
    notifier = Notifier(transport=_transport(boom, seen), sleep=clock.sleep, clock=clock, jitter=lambda: 1.0)
    notifier._enqueue(cid, _alert())
    await notifier.idle(5)
    await notifier.close()
    assert len(seen) == 3 and clock.slept[-2:] == [2.0, 8.0]
    state = notifications.load_state()[cid]
    assert state["last"]["status"] == "failed" and state["last"]["error"] == "network"
    assert state["consecutive_failures"] == 1 and state["failed"] == 1
    audit.flush()
    disk = "\n".join(p.read_text(encoding="utf-8") for p in [notifications.state_path(), *root.glob("audit/*.jsonl")])
    assert "notification_failed" in disk
    for text in (caplog.text, disk):
        assert not any(s in text for s in SECRETS), text


async def test_missing_or_hand_edited_secrets_fail_with_a_kind(root):
    cid = _channel(root)
    os.environ.pop(notifications.env_names(cid)[0])
    notifier = Notifier(transport=_transport([], []))
    assert (await notifier.deliver(cid, _alert()))[0]["error"] == "missing_url"
    os.environ[notifications.env_names(cid)[0]] = "https://127.0.0.1/services/fixture_team/fixture_hook/x"
    assert (await notifier.deliver(cid, _alert()))[0]["error"] == "invalid_url"
    assert (await notifier.deliver("0123456789", _alert()))[0]["error"] == "channel_missing"
    notifications.update_channel(cid, enabled=False)
    assert (await notifier.deliver(cid, _alert()))[0] == {"status": "suppressed", "error": "disabled", "attempts": 0}
    await notifier.close()


BUZZ_NEW = "https://relay.communities.buzz.xyz/hooks/7c1d2e3f-4a5b-4c6d-8e7f-9a0b1c2d3e4f"
BUZZ_NEW_SECRET = "fixture-webhook-secret-0077"


def _change(cid, how):
    if how == "delete":
        notifications.delete_channel(cid)
    elif how == "disable":
        notifications.update_channel(cid, enabled=False)
    else:                                             # `.env` 를 화면 밖에서 다른 호스트로 고쳤다
        os.environ[notifications.env_names(cid)[0]] = BUZZ_NEW


@pytest.mark.parametrize("kind,how,outcome", [
    ("slack", "delete", {"status": "failed", "error": "channel_missing", "attempts": 1}),
    ("slack", "disable", {"status": "suppressed", "error": "disabled", "attempts": 1}),
    ("buzz", "hand_edit", {"status": "failed", "error": "host_changed", "attempts": 1}),
])
async def test_a_retry_rereads_the_channel_and_stops_after_delete_disable_or_hand_edit(root, kind, how, outcome):
    """백오프 사이에 사람이 채널을 지우거나 끄거나 `.env` 의 호스트가 바뀌면 다음 요청을 보내지 않는다 — 예전엔 처음 읽은 주소 · 비밀로
    다시 보냈다(Codex P2). `attempts` 는 실제로 나간 요청 수다."""
    cid = _channel(root, kind)
    seen, clock = [], Clock()

    async def sleep(seconds):
        await clock.sleep(seconds)
        _change(cid, how)

    notifier = Notifier(transport=_transport([httpx.Response(503)], seen), sleep=sleep, clock=clock, jitter=lambda: 1.0)
    assert await notifier.deliver(cid, _alert()) == (outcome, kind)
    await notifier.close()
    assert len(seen) == 1 and clock.slept == [2.0]


async def test_a_retry_after_replace_url_goes_to_the_new_address_with_the_new_secret(root):
    cid = _channel(root, "buzz")
    seen, clock = [], Clock()

    async def sleep(seconds):
        await clock.sleep(seconds)
        notifications.update_channel(cid, url=BUZZ_NEW, secret=BUZZ_NEW_SECRET)

    notifier = Notifier(transport=_transport([httpx.Response(503)], seen), sleep=sleep, clock=clock, jitter=lambda: 1.0)
    assert (await notifier.deliver(cid, _alert()))[0] == {"status": "sent", "error": None, "attempts": 2}
    await notifier.close()
    assert [str(r.url) for r in seen] == [BUZZ, BUZZ_NEW]
    assert [r.headers["x-webhook-secret"] for r in seen] == [BUZZ_SECRET, BUZZ_NEW_SECRET]


def test_a_result_arriving_after_delete_does_not_revive_channel_state(root):
    cid = _channel(root)
    notifications.record_outcome(cid, "slack", _alert(), {"status": "sent", "error": None}, "2026-10-13T00:00:00Z")
    assert notifications.load_state()[cid]["sent"] == 1
    notifications.delete_channel(cid)
    assert cid not in notifications.load_state()
    notifications.record_outcome(cid, "slack", _alert(), {"status": "failed", "error": "http_500"}, "2026-10-13T00:00:01Z")
    assert cid not in notifications.load_state()                   # 늦게 닿은 결과는 감사에만 남는다
    audit.flush()
    assert "notification_failed" in "".join(p.read_text(encoding="utf-8") for p in root.glob("audit/*.jsonl"))


async def test_rate_limit_counts_suppressed_alerts_and_the_next_alert_says_so(root, monkeypatch):
    monkeypatch.setattr(notify_delivery, "WINDOW_MAX", 2)
    cid = _channel(root)
    seen, clock = [], Clock()
    notifier = Notifier(transport=_transport([], seen), sleep=clock.sleep, clock=clock)
    for i in range(3):
        notifier._enqueue(cid, _alert(key=f"k{i}"))
    await notifier.idle(5)
    assert len(seen) == 2 and clock.slept == [1.0]                  # 두 번째는 1초 띄운다 · 세 번째는 세기만
    assert notifications.load_state()[cid]["suppressed"] == 1
    clock.now += notify_delivery.WINDOW_SECONDS
    notifier._enqueue(cid, _alert(key="k3"))
    await notifier.idle(5)
    await notifier.close()
    assert json.loads(seen[-1].content)["text"].endswith("_1 earlier alert was not sent (rate limit)_")


async def test_alerts_skipped_while_a_send_is_in_flight_are_still_reported(root, monkeypatch):
    monkeypatch.setattr(notify_delivery, "QUEUE_MAX", 1)
    cid = _channel(root)
    seen, clock = [], Clock()
    started, release = asyncio.Event(), asyncio.Event()

    async def handler(request):
        seen.append(request)
        if len(seen) == 1:
            started.set()
            await release.wait()
        return httpx.Response(200, text="ok")

    notifier = Notifier(transport=httpx.MockTransport(handler), sleep=clock.sleep, clock=clock)
    notifier._enqueue(cid, _alert(key="first"))
    await asyncio.wait_for(started.wait(), 5)
    notifier._enqueue(cid, _alert(key="second"))                   # 대기열에 들어간다
    notifier._enqueue(cid, _alert(key="third"))                    # 대기열이 찼다 — 첫 전송이 도는 사이에 센다
    release.set()
    await notifier.idle(5)
    await notifier.close()
    assert len(seen) == 2
    assert json.loads(seen[1].content)["text"].endswith("_1 earlier alert was not sent (rate limit)_")


def test_owned_names_are_not_keys_slots_or_mcp_values(root, monkeypatch):
    from backend import api_keys, env, storage

    monkeypatch.setenv("NOTIFY_FIXTURE0123_URL", SLACK)
    assert env.api_key("NOTIFY_FIXTURE0123_URL") == "" and env.api_key("notify_fixture0123_url") == ""
    monkeypatch.setenv("FIXTURE_API_KEY", "fixture-key-value")
    assert env.api_key("FIXTURE_API_KEY") == "fixture-key-value"
    entry = {"id": "fixture-api", "interface": "api", "submodels": ["m"], "default_submodel": "m",
             "api": {"format": "openai_compat", "base_url": "https://api.fixture.example/v1", "model": "m",
                     "api_key_env": "NOTIFY_FIXTURE0123_URL"}}
    assert any("NOTIFY_" in e for e in storage.validate_model_entry(entry))
    atomic_io.write_json(storage.registry_dir() / "roster" / "leaky.json",
                         {"id": "leaky", "name": "Leaky", "auth": {"api_key_env": "NOTIFY_FIXTURE0123_URL"}})
    assert all(not s["env"].startswith("NOTIFY_") for s in api_keys.slots())
    if has("backend.mcp"):                         # MCP 서버의 환경 - 공개판에는 MCP 가 없다(D663)
        from backend.mcp import registry as mcp_registry

        env_out = mcp_registry.runtime_env({"env": {}, "secret_env": ["NOTIFY_FIXTURE0123_URL"]})
        assert "NOTIFY_FIXTURE0123_URL" not in env_out
    # 기억의 임베딩 제공자(D175)도 그 이름을 키 변수로 받지 않는다
    from backend.memory import embeddings

    monkeypatch.setenv(embeddings.ENV_PROVIDER, "openai")
    monkeypatch.setenv(embeddings.ENV_KEY_ENV, "NOTIFY_FIXTURE0123_URL")
    chosen = embeddings.selection()
    assert chosen.embedder is None and "not one of Nabla's own credentials" in (chosen.reason or "")


async def test_httpx_request_log_never_carries_the_webhook_url(root, caplog):
    caplog.set_level(logging.INFO, logger="httpx")
    cid = _channel(root)
    notifier = Notifier(transport=_transport([], []))
    assert (await notifier.deliver(cid, _alert()))[0]["status"] == "sent"
    other = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    await other.get("https://api.fixture.example/v1/models")                # 다른 요청의 줄은 그대로 남는다
    await other.aclose()
    await notifier.close()
    assert "api.fixture.example" in caplog.text
    assert not any(s in caplog.text for s in SECRETS) and "hooks.slack.com" not in caplog.text


async def test_duplicates_and_a_full_queue_are_not_sent(root, monkeypatch):
    monkeypatch.setattr(notify_delivery, "QUEUE_MAX", 1)
    cid = _channel(root)
    seen, clock = [], Clock()
    notifier = Notifier(transport=_transport([], seen), sleep=clock.sleep, clock=clock)
    notifier._enqueue(cid, _alert(key="same"))
    notifier._enqueue(cid, _alert(key="same"))                     # 같은 열쇠
    notifier._enqueue(cid, _alert(key="other"))                    # 대기열이 찼다(첫 일꾼이 아직 안 돌았다)
    await notifier.idle(5)
    await notifier.close()
    assert len(seen) == 1
    assert notifications.load_state()[cid]["last"]["error"] in (None, "queue_full")
    assert notifications.load_state()[cid]["suppressed"] == 1


async def test_submit_never_raises_and_does_nothing_without_a_definition(root):
    notifier = Notifier(transport=_transport([], []))
    notifier.run_ended({"run_id": "r", "agents": ["claude"]}, {"status": "failed"})
    notifier.approval({"run_id": "r"}, "node_output", {"text": "x"})
    assert not notifier._tasks
    _channel(root)
    notifier.run_ended(object(), object())                          # 엉뚱한 모양도 막지 않고 예외도 없다
    await notifier.idle(5)
    await notifier.close()


async def test_close_waits_briefly_then_cancels_a_hung_delivery(root):
    cid = _channel(root)

    async def hang(request):
        await asyncio.sleep(30)
        return httpx.Response(200)

    notifier = Notifier(transport=httpx.MockTransport(hang))
    notifier._enqueue(cid, _alert())
    await asyncio.sleep(0.05)
    started = time.monotonic()
    await notifier.close(grace=0.2)
    assert time.monotonic() - started < 5 and not [t for t in notifier._tasks if not t.done()]


# ── 훅 — 서버의 run · 승인 대기 · Routine ─────────────────────────────────

def _wait(predicate, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


@pytest.mark.approval_tools
def test_server_run_sends_approval_and_failure_alerts(root, monkeypatch):
    from starlette.testclient import TestClient

    from _m2_helpers import MODELS, node, team
    from backend.executor.adapters.mock import MockAdapter
    from backend.main import create_app

    monkeypatch.setenv("NABLA_MOCK", "1")
    cid = _channel(root)
    notifications.set_subscription("agent", "claude-code", channels=[cid], events=["approval_needed", "run_failed"])
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": "auto"})
    seen = []
    app = create_app()
    with TestClient(app) as client:
        app.state.adapter_factory = MockAdapter
        app.state.notifier = Notifier(transport=_transport([], seen))
        manager = app.state.manager
        rid = client.portal.call(lambda: manager.start(team([node("worker")], [], "worker"), "SECRET QUERY", "manual",
                                                       models=MODELS))
        assert _wait(lambda: len(seen) >= 1), "no approval alert"
        text = json.loads(seen[0].content)["text"]
        assert text.startswith("*Nabla · Needs approval*") and f"Run {rid}" in text and "SECRET" not in text
        pending = client.get("/api/approvals").json()
        assert len(pending) == 1, pending
        # 켜진 승인의 허락은 브라우저 세션만 — 토큰은 거절할 수 있다. 거절된 시작은 다시 하지 않고 실패한다
        assert client.post(f"/api/approvals/{pending[0]['id']}/deny").status_code == 200
        assert _wait(lambda: client.portal.call(lambda: manager.handles[rid].done.is_set()))
        assert _wait(lambda: len(seen) >= 2), "no failure alert"
        text = json.loads(seen[1].content)["text"]
        assert text.startswith("*Nabla · Run failed*") and f"Run {rid}" in text and "SECRET" not in text
        assert len(seen) == 2


def test_server_task_run_and_its_resumes_send_failure_alerts(root, monkeypatch):
    """서버 경로 — 위임 Task 의 run, 그것을 재개한 run, 그 재개를 재개한 run 이 모두 실패 알림을 낸다. 재개는 `/runs/{id}/resume` 처럼
    원본 기록을 `resume_from` 으로, `source` 만 이어서 준다(`origin` 없음). 대조로 맡기지 않은 Chat 턴은 `chat` 을 켜지 않아 안 간다(Codex P2)."""
    from starlette.testclient import TestClient

    from _m2_helpers import MODELS, node, team
    from backend import storage
    from backend.executor.adapters.mock import MockAdapter
    from backend.main import create_app

    monkeypatch.setenv("NABLA_MOCK", "1")
    cid = _channel(root)
    notifications.set_subscription("agent", "claude-code", channels=[cid], events=["run_failed"])
    seen, clock = [], Clock()
    app = create_app()
    with TestClient(app) as client:
        app.state.adapter_factory = lambda entry: MockAdapter(entry, fail_nodes={"worker"})
        app.state.notifier = Notifier(transport=_transport([], seen), sleep=clock.sleep, clock=clock)
        manager = app.state.manager

        def finish(structure, **kw):
            rid = client.portal.call(lambda: manager.start(structure, "SECRET QUERY", "manual", models=MODELS, **kw))
            assert _wait(lambda: client.portal.call(lambda: manager.handles[rid].done.is_set()))
            assert client.portal.call(app.state.notifier.idle, 10)
            return rid, storage.get_run(rid)

        first, record = finish(team([node("worker")], [], "worker"), source="chat",
                               origin={"task_id": "task_fixture", "connection": "conn_fixture", "service": "other"})
        assert record["status"] == "failed" and record["source"] == "chat" and len(seen) == 1   # 채팅 턴으로 돈 Task
        second, record = finish(record["structure"], resume_from=record, source=record.get("source"))
        assert record["resumed_from"] == first and "origin" not in record and len(seen) == 2
        third, record = finish(record["structure"], resume_from=record, source=record.get("source"))
        assert record["resumed_from"] == second and len(seen) == 3
        finish(team([node("worker")], [], "worker"), source="chat")
        assert len(seen) == 3
    texts = [json.loads(s.content)["text"] for s in seen]
    assert all(t.startswith("*Nabla · Run failed*") and "SECRET" not in t for t in texts)
    assert [t.splitlines()[-1] for t in texts] == [f"Run {first}", f"Run {second}", f"Run {third}"]


async def test_routine_result_and_failure_reach_only_the_routine_subscription(root, tmp_path, monkeypatch):
    from hermes_stub import cron_job, make_stub

    from backend.automations import store
    from backend.automations.scheduler import Scheduler
    from backend.hermes_import import discovery, service
    from backend.main import create_app

    fixed = datetime(2026, 10, 13, 0, tzinfo=timezone.utc)
    hermes_root = tmp_path / "hermes"
    home = hermes_root / "profiles/personal"
    monkeypatch.setenv("NABLA_HERMES_ROOT", str(hermes_root))
    monkeypatch.setattr(service, "now", lambda: fixed)
    exe = make_stub(tmp_path / "bin")
    monkeypatch.setattr(discovery.shutil, "which", lambda _: exe)
    atomic_io.write_text(home / "config.yaml", "timezone: UTC\nmodel:\n  default: fixture-model\n  provider: fixture\nmemory_enabled: false\n")
    atomic_io.write_json(home / "cron/jobs.json", {"jobs": [cron_job("job1", name="fixture-job")]})
    peek = service.preview()
    ident = peek["profiles"][0]["jobs"][0]["id"]
    service.import_preview(peek["preview_id"], [ident], create_disabled=False)

    cid = _channel(root)
    notifications.set_subscription("routine", ident, channels=[cid], events=["routine_result", "routine_failed"])
    # 소유 에이전트의 구독이 있어도 Routine run 은 그쪽으로 가지 않는다
    owner = store.definition(ident)["owner"]["agent_id"]
    notifications.set_subscription("agent", owner, channels=[cid], events=["run_finished", "run_failed"])
    seen = []
    app = create_app()
    app.state.notifier = Notifier(transport=_transport([], seen))
    scheduler = Scheduler(app.state.manager, now=lambda: fixed + timedelta(minutes=1))
    await scheduler.tick()
    await asyncio.gather(*tuple(scheduler.pending))
    await app.state.notifier.idle(10)
    assert len(seen) == 1, [s.content for s in seen]
    text = json.loads(seen[0].content)["text"]
    assert text.startswith("*Nabla · Routine result*") and "Report: Fixture report" in text and "No changes" not in text
    events = store.read(store.path("state", ident, "events.json"), [])
    assert any(e["event"] == "alert.sent" and e.get("channel") == cid for e in events)

    # 같은 보고는 `notify.when: changed` 라 다시 가지 않는다 — 실패는 간다
    row = store.definition(ident)
    row["task"]["template"] = "STUB_FAIL " + row["task"]["template"]
    atomic_io.write_json(store.path("definition", ident), row)
    later = Scheduler(app.state.manager, now=lambda: fixed + timedelta(minutes=2))
    await later.fire(ident)
    await asyncio.gather(*tuple(later.pending))
    await app.state.notifier.idle(10)
    await app.state.notifier.close()
    assert len(seen) == 2
    text = json.loads(seen[1].content)["text"]
    assert text.startswith("*Nabla · Routine failed*") and "Result: failed" in text

    # Routine 을 지우면 그 구독도 걷힌다 — 같은 id 로 다시 가져와도 예전 구독이 몰래 살아나지 않는다
    row = store.definition(ident)
    row["enabled"] = False
    atomic_io.write_json(store.path("definition", ident), row)
    service.delete_routine(ident)
    assert ident not in notifications.load()["subscriptions"]["routine"]
    assert owner in notifications.load()["subscriptions"]["agent"]
