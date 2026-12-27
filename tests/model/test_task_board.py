"""Tasks 보드(D590)의 읽기 — 세 출처(위임 Task · Chat 대화 · run 사슬)를 일 하나로 묶고, 상태 · 귀속 · 거름 · 상세 · Retry 판정을 잰다.

임시 데이터 뿌리 위에 원본과 같은 꼴의 파일을 쓴다 — 위임 Task 는 `inbox/tasks/<id>.json`, run 은 `runs/<날짜>/run_<id>/run.json`, 대화는 `sessions.save_doc`,
프로젝트는 임시 git 레포에 `projects.add_project`. 모델 · CLI · 네트워크는 쓰지 않는다. 보드는 읽기만 하므로 `runs/` 의 어떤 파일도 바뀌지 않아야 한다.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import projects, sessions, storage, task_board, tasks


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    (tmp_path / "registry" / "roster").mkdir(parents=True)
    for aid, name in (("codex", "Codex"), ("claude", "Claude Code"), ("kimi", "Kimi")):
        (tmp_path / "registry" / "roster" / f"{aid}.json").write_text(json.dumps({"id": aid, "name": name}), encoding="utf-8")
    (tmp_path / "structures" / "review-crew.json").write_text(json.dumps({"meta": {"id": "review-crew", "name": "Review crew"}, "graph": {"nodes": []}}),
                                                             encoding="utf-8")
    task_board._view_cache.clear()
    task_board._name_cache.clear()
    return tmp_path


_STAMP = [time.time() - 3600]


def _tick(seconds: float = 10.0) -> float:
    _STAMP[0] += seconds
    return _STAMP[0]


def _local_iso(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(epoch))


def _utc_iso(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def write_run(root: Path, run_id: str, *, status="completed", query="Do the thing", structure=None, at=None, **fields):
    at = at if at is not None else _tick()
    folder = root / "runs" / "2026-11-06" / f"run_{run_id}"
    folder.mkdir(parents=True, exist_ok=True)
    doc = {"run_id": run_id, "timestamp": _local_iso(at), "status": status, "query": query,
           "structure": structure if structure is not None else solo("codex"), **fields}
    path = folder / "run.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    os.utime(path, (at, at))
    return doc


def solo(agent: str) -> dict:
    return {"meta": {"id": f"agent_{agent}", "name": f"Agent · {agent}"},
            "graph": {"nodes": [{"id": "agent", "agent_ref": agent}], "edges": []}}


def team(*nodes, sid="review-crew", name="Review crew") -> dict:
    return {"meta": {"id": sid, "name": name}, "graph": {"nodes": list(nodes), "edges": []}}


def write_task(root: Path, task_id: str, *, status="completed", agent="codex", team_id=None, parent=None, runs=(), brief="Fix the login race",
               workspace=None, created=None, **fields):
    created = created if created is not None else _tick()
    doc = {"schema": 1, "id": task_id, "connection": "grok-bot", "service": "grok", "request_id": task_id[-8:],
           "assignee": {"team_id": team_id} if team_id else {"agent_id": agent}, "brief": {"task": brief, "context": "", "completion_criteria": []},
           "workspace_ref": None, "workspace": workspace, "permission": "plan", "origin": None, "source": {"kind": "chat"},
           "parent_task": parent, "approval": {"state": "approved", "by": "human", "at": None, "comment": None, "fingerprint": None},
           "runs": [{"run_id": r, "kind": "follow_up" if parent else "initial", "resumed": False, "started_at": _utc_iso(created)} for r in runs],
           "status": status, "result": {"summary": "All good", "run_status": status}, "created_at": _utc_iso(created),
           "updated_at": _utc_iso(created + 1), **fields}
    folder = root / "inbox" / "tasks"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{task_id}.json").write_text(json.dumps(doc), encoding="utf-8")
    return doc


def tid(n: int) -> str:
    return "task_" + f"{n:x}".rjust(32, "0")


def write_chat(sid: str, *, agent="claude", structure=None, workspace=None, runs=(), title="Explain the cache"):
    msgs = []
    for rid in runs:
        msgs += [{"role": "user", "text": "question"}, {"role": "assistant", "text": "Here is the answer", "run_id": rid}]
    doc = {"id": sid, "title": title, "messages": msgs, "history": [["question", "Here is the answer"]] * len(runs),
           "turns": len(runs), "workspace": workspace}
    if agent:
        doc["agent"] = agent
    if structure:
        doc["structure"] = structure
    return sessions.save_doc(doc)


def git_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def snapshot(**kwargs):
    return task_board.collect(**kwargs)


def items_by_ref(snap):
    return {item["ref"]: item for item in task_board.build_items(snap)}


def test_a_row_links_a_team_only_when_one_is_saved(root):
    """스웜과 에이전트 하나짜리 Routine 의 run 은 팀의 꼴로 적히지만 열 팀이 없다 - 화면은 이 링크로 `Open team` 을 세우고 얼굴을 고른다."""
    did = [{"node": "a", "agent_id": "codex", "model": "codex", "status": "ok"}, {"node": "b", "agent_id": "claude", "model": "claude-code", "status": "ok"}]
    write_run(root, "r_saved", structure=team({"id": "a", "agent_ref": "codex"}, {"id": "b", "agent_ref": "claude"}), node_executions=did)
    write_run(root, "r_swarm", structure=team({"id": "a", "agent_ref": "codex"}, {"id": "b", "agent_ref": "claude"}, sid="swarm_adhoc", name="Help pages"),
              node_executions=did)
    write_run(root, "r_routine", structure=team({"id": "agent", "agent_ref": "claude"}, sid="korean-check", name="Shop words"),
              node_executions=[{"node": "agent", "agent_id": "claude", "model": "claude-code", "status": "ok"}])
    write_run(root, "r_gone", structure=team({"id": "a", "agent_ref": "codex"}, {"id": "b", "agent_ref": "claude"}, sid="gone-team", name="Old crew"))
    items = items_by_ref(snapshot())
    seen = {ref: (it["assignee"]["name"], it["links"]["team_id"], [a["id"] for a in (it["executor"] or {}).get("agents", [])]) for ref, it in items.items()}
    assert seen == {"run-r_saved": ("Review crew", "review-crew", ["codex", "claude"]), "run-r_swarm": ("Help pages", None, ["codex", "claude"]),
                    "run-r_routine": ("Shop words", None, ["claude"]), "run-r_gone": ("Old crew", None, [])}
    assert {it["kind"] for it in items.values()} == {"team"}


@pytest.mark.parametrize("fields,why", [
    ({"status": "aborted_budget"}, "It reached its call limit"),
    ({"status": "failed", "node_executions": [{"node": "a", "agent_id": "codex", "status": "timeout", "error": "timeout"}]}, "It ran out of time"),
    ({"status": "verification_failed"}, "The checks did not pass"),
    ({"status": "failed", "node_executions": [{"node": "a", "agent_id": "codex", "status": "failed", "error": "permission_denied"}]}, "It did not get approval to start"),
    ({"status": "failed", "node_executions": [{"node": "a", "agent_id": "claude", "status": "failed", "error": "approval_hook_missing"}]}, "It could not ask for approval"),
    ({"status": "failed", "error": "The folder is gone"}, "The folder is gone"),
])
def test_a_failed_task_says_why_even_when_nothing_wrote_an_error(root, fields, why):
    write_run(root, "r_bad", structure=team({"id": "a", "agent_ref": "codex"}), **fields)
    assert task_board.detail_view(snapshot(), "run-r_bad")["failure"] == why


def test_the_first_agent_that_failed_says_why_the_run_did(root):
    """Runs 의 상세도 이 줄을 싣는다 - 앞의 회차에서 넘긴 실패가 아니라 마지막 회차가 실패한 노드이고, 팀이 적힌 차례다."""
    crew = team({"id": "a", "agent_ref": "codex"}, {"id": "b", "agent_ref": "claude"}, {"id": "c", "agent_ref": "kimi"})
    did = [{"node": "a", "status": "failed", "error": "The tests failed"}, {"node": "a", "status": "ok"},
           {"node": "c", "status": "failed", "error": "The page did not open"}, {"node": "b", "status": "failed", "error": "timeout"}]
    doc = {"status": "failed", "structure": crew, "node_executions": did, "error": "The run stopped"}
    assert task_board.why_failed(doc) == "It ran out of time"
    assert task_board.why_failed({**doc, "node_executions": did[:2]}) == "The run stopped"
    assert task_board.why_failed({"status": "aborted_budget"}) is None          # 결말의 낱말이 이미 다 말했다


def test_three_sources_become_one_list_and_each_run_belongs_to_one_task(root):
    write_run(root, "r_task1", chat_session_id=None, origin={"task_id": tid(1), "connection": "grok-bot"})
    write_task(root, tid(1), runs=["r_task1"])
    write_task(root, tid(2), parent=tid(1), runs=["r_task2"], brief="Also fix the logout race")
    write_run(root, "r_task2", origin={"task_id": tid(2), "connection": "grok-bot"})
    write_run(root, "r_chat1", chat_session_id="chat-one", structure=solo("claude"))
    write_chat("chat-one", runs=["r_chat1"])
    write_chat("chat-del", agent="del", runs=["r_del"])
    write_run(root, "r_del", chat_session_id="chat-del", platform_agent="del")
    write_chat("chat-empty", runs=[])
    write_run(root, "r_team1", status="failed", structure=team({"id": "builder", "agent_ref": "codex"}, {"id": "checker", "agent_ref": "claude"}))
    write_run(root, "r_team2", status="completed", resumed_from="r_team1",
              structure=team({"id": "builder", "agent_ref": "codex"}, {"id": "checker", "agent_ref": "claude"}))
    items = items_by_ref(snapshot())
    assert set(items) == {tid(1), "chat-chat-one", "run-r_team1"}
    assert items[tid(1)]["source"] == "delegated" and items[tid(1)]["runs"] == 2         # 후속 사슬이 뿌리 하나로 - run 둘
    assert items[tid(1)]["kind"] == "personal" and items[tid(1)]["assignee"] == {"kind": "agent", "id": "codex", "name": "Codex"}
    assert items[tid(1)]["requester"]["kind"] == "connection" and items[tid(1)]["requester"]["id"] == "grok-bot"
    assert items["chat-chat-one"]["kind"] == "personal" and items["chat-chat-one"]["assignee"]["name"] == "Claude Code"
    team_item = items["run-r_team1"]
    assert team_item["kind"] == "team" and team_item["runs"] == 2 and team_item["status"] == "done"     # 재개가 같은 일의 재시도다
    assert team_item["assignee"] == {"kind": "team", "id": "review-crew", "name": "Review crew"}
    assert team_item["team"] == {"id": "review-crew", "name": "Review crew"}


@pytest.mark.parametrize(("status", "approval", "extra", "expected"), [
    ("requested", "pending", {"start_approval": True}, ("waiting", "approval")),
    ("requested", "pending", {"source": {"kind": "run_request"}}, ("waiting", "run_request")),
    ("requested", "pending", {"cost": {"approval_id": "spa_1", "state": "pending"}}, ("waiting", "cost_approval")),
    ("requested", "pending", {"start_error": {"status": 429, "detail": "Too many runs"}}, ("not_started", None)),
    ("waiting", "approved", {}, ("waiting", "review")),
    ("running", "approved", {}, ("running", None)),
    ("completed", "approved", {}, ("done", None)),
    ("failed", "approved", {}, ("failed", None)),
    ("stopped", "approved", {}, ("stopped", None)),
    ("rejected", "rejected", {}, ("declined", None)),
    ("withdrawn", "withdrawn", {}, ("withdrawn", None)),
])
def test_task_status_words_read_the_closed_task_vocabulary(status, approval, extra, expected):
    task = {"status": status, "approval": {"state": approval}, **extra}
    assert task_board.task_status(task) == expected


@pytest.mark.parametrize(("view", "expected"), [
    ({"live": True, "waiting": None}, ("running", None)),
    ({"live": True, "waiting": "permission"}, ("waiting", "permission")),
    ({"live": False, "status": "completed"}, ("done", None)),
    ({"live": False, "status": "stopped"}, ("stopped", None)),
    ({"live": False, "status": "verification_failed"}, ("failed", None)),
    ({"live": False, "status": "timeout"}, ("failed", None)),
])
def test_run_status_words(view, expected):
    assert task_board.run_status(view) == expected


def test_projects_follow_the_session_state_path_rule(root):
    repo = git_repo(root / "work" / "nabla-dev")
    project = projects.add_project(repo, name="nabla-dev")
    write_run(root, "r_in", workspace=str(repo / "backend"))
    write_run(root, "r_out", workspace=str(root / "elsewhere"))
    write_chat("chat-in", workspace=str(repo), runs=["r_chat"])
    write_run(root, "r_chat", chat_session_id="chat-in", structure=solo("claude"))
    write_task(root, tid(5), workspace=str(repo), runs=[])
    items = items_by_ref(snapshot())
    pid = project["project_id"]
    assert items["run-r_in"]["project"] == {"id": pid, "name": "nabla-dev"}
    assert items["chat-chat-in"]["project"] == {"id": pid, "name": "nabla-dev"}
    assert items[tid(5)]["project"] == {"id": pid, "name": "nabla-dev"}
    assert items["run-r_out"]["project"] is None
    view = task_board.list_view(snapshot())
    assert [p["id"] for p in view["facets"]["projects"]] == [pid, task_board.NO_PROJECT]          # 프로젝트 밖은 늘 끝이다
    assert view["facets"]["projects"][0]["count"] == 3


def test_filters_facets_and_the_most_urgent_state(root):
    write_run(root, "r_p1", status="completed", structure=solo("codex"))
    write_run(root, "r_s1", status="failed", structure=team({"id": "a", "agent_ref": "codex"}, {"id": "b", "agent_ref": "kimi"}))
    write_run(root, "r_s2", status="completed", structure=team({"id": "a", "agent_ref": "codex"}, {"id": "b", "agent_ref": "kimi"}, sid="docs", name="Docs"))
    snap = snapshot()
    everything = task_board.list_view(snap)
    assert everything["total"] == 3 and everything["facets"]["kinds"] == {"personal": 1, "team": 2}
    assert everything["facets"]["projects"] == [{"id": "none", "name": "No project", "count": 3, "state": "failed"}]
    assert {s["id"] for s in everything["facets"]["teams"]} == {"review-crew", "docs"}
    assert [i["ref"] for i in task_board.list_view(snap, kind="personal")["items"]] == ["run-r_p1"]
    teams = task_board.list_view(snap, kind="team", team="docs")
    assert [i["ref"] for i in teams["items"]] == ["run-r_s2"] and teams["total"] == 1
    assert {s["id"] for s in teams["facets"]["teams"]} == {"review-crew", "docs"}        # facets 는 팀 거름 전의 것이다
    limited = task_board.list_view(snap, limit=1)
    assert len(limited["items"]) == 1 and limited["truncated"] is True and limited["total"] == 3
    assert task_board.list_view(snap, project="none")["total"] == 3
    assert task_board.list_view(snap, project="0123456789abcdef")["total"] == 0


@pytest.mark.parametrize(("args", "message"), [
    ({"kind": "everything"}, "kind must be"),
    ({"team": "../etc"}, "team must be"),
    ({"project": "not-a-project"}, "project must be"),
    ({"limit": "lots"}, "limit must be"),
])
def test_invalid_queries_are_refused_without_echoing_the_value(args, message):
    with pytest.raises(task_board.Invalid, match=message) as exc:
        task_board.parse_query(**args)
    assert str(next(iter(args.values()))) not in str(exc.value)


def test_team_detail_has_steps_per_agent_work_and_integration_checks(root):
    nodes = [{"id": "builder", "agent_ref": "codex", "role": {"title": "Builder"}, "workspace": {"mode": "worktree"}},
             {"id": "tester", "agent_ref": "kimi", "role": {"title": "Tester"}, "workspace": {"mode": "worktree"}},
             {"id": "checker", "agent_ref": "claude", "role": {"title": "Checker"}}]
    write_run(root, "r_code", status="verification_failed", structure=team(*nodes),
              node_executions=[{"node": "builder", "status": "ok", "output_raw": "Implemented the fix", "agent_id": "codex"},
                               {"node": "tester", "status": "failed", "error": "3 tests failed: test_login_race", "agent_id": "kimi"},
                               {"node": "checker", "status": "ok", "output_raw": "{\"verdict\": \"fail\"}"},
                               {"node": "checker", "status": "ok", "output_raw": "{\"verdict\": \"fail\"}"}],
              worktrees={"builder": str(root / "runs" / "wt" / "builder")}, worktree_errors={"tester": "fatal: could not create worktree"},
              outcome={"verifier_verdict": "fail", "unresolved": [{"checker": "checker", "reason": "Tests still fail"}]},
              final_output="The checks did not pass", final_output_node="checker", artifacts=[{"path": "artifacts/builder/patch.diff"}])
    detail = task_board.detail_view(snapshot(), "run-r_code")
    steps = {s["node"]: s for s in detail["steps"]}
    assert steps["builder"]["status"] == "done" and steps["builder"]["agent"]["name"] == "Codex" and steps["builder"]["role"] == "Builder"
    assert steps["tester"]["status"] == "failed" and steps["tester"]["error"] == "3 tests failed: test_login_race"
    assert steps["checker"]["iterations"] == 2
    per_agent = {row["node"]: row for row in detail["code"]["per_agent"]}
    assert per_agent["builder"]["folder"] == "builder" and per_agent["builder"]["fallback"] is None
    assert per_agent["tester"]["fallback"] == "fatal: could not create worktree"
    checks = detail["code"]["integration"]
    assert checks["verdict"] == "fail" and checks["verification_failed"] is True
    assert checks["unresolved"] == [{"checker": "checker", "reason": "Tests still fail"}]
    assert detail["status"] == "failed" and detail["failure"] == "3 tests failed: test_login_race"
    assert detail["result"]["text"] == "The checks did not pass" and detail["result"]["artifacts"] == ["patch.diff"]
    assert detail["retry"] == {"available": True, "run_id": "r_code", "reason": None}


def test_retry_appends_to_the_same_task_and_run_chains_and_delegated_tasks_offer_it(root):
    write_run(root, "r_first", status="failed", structure=team({"id": "a", "agent_ref": "codex"}))
    first = task_board.detail_view(snapshot(), "run-r_first")
    assert first["retry"] == {"available": True, "run_id": "r_first", "reason": None}
    # 재개는 앞 run 에서 끝난 노드를 복원한다 - 러너는 `skipped`(reason `resume`)로 적지만 상세는 "앞 run 에서 끝남" 이다(진짜로 건너뛴 노드와 다르다)
    write_run(root, "r_again", status="stopped", resumed_from="r_first",
              structure=team({"id": "a", "agent_ref": "codex"}, {"id": "b", "agent_ref": "claude"}, {"id": "c", "agent_ref": "kimi"}),
              node_states={"a": {"state": "skipped", "reason": "resume"}, "b": {"state": "stopped", "reason": None},
                           "c": {"state": "skipped", "reason": "rejected"}},
              node_executions=[{"node": "b", "status": "stopped", "agent_id": "claude"}])
    again = task_board.detail_view(snapshot(), "run-r_first")
    assert [(h["run_id"], h["kind"]) for h in again["history"]] == [("r_first", "initial"), ("r_again", "retry")]
    assert again["retry"]["run_id"] == "r_again" and again["status"] == "stopped"
    assert [(s["node"], s["status"], s["earlier"]) for s in again["steps"]] == [("a", "done", True), ("b", "stopped", False), ("c", "skipped", False)]
    write_run(root, "r_done", status="completed", resumed_from="r_again", structure=team({"id": "a", "agent_ref": "codex"}))
    done = task_board.detail_view(snapshot(), "run-r_first")
    assert done["retry"]["available"] is False and done["status"] == "done" and len(done["history"]) == 3
    write_task(root, tid(9), status="failed", runs=["r_t9"])
    write_run(root, "r_t9", status="failed", origin={"task_id": tid(9)}, structure={})
    delegated = task_board.detail_view(snapshot(), tid(9))
    # 위임 Task 는 같은 Task 에 붙는 재시도다(TB5, D627) - 이을 체크포인트(팀 기록)가 없으면 까닭, 있으면 `via: task`, 종량 Task 는 그 까닭
    assert delegated["retry"] == {"available": False, "run_id": None, "reason": "This task can't be retried — its run has no saved team to pick up from"}
    write_run(root, "r_t9", status="failed", origin={"task_id": tid(9)}, structure=team({"id": "a", "agent_ref": "codex"}))
    assert task_board.detail_view(snapshot(), tid(9))["retry"] == {"available": True, "run_id": "r_t9", "reason": None, "via": "task"}
    write_task(root, tid(9), status="failed", runs=["r_t9"], cost={"approval_id": "spa_" + "0" * 32, "state": "settled"})
    assert task_board.detail_view(snapshot(), tid(9))["retry"] == {"available": False, "run_id": None, "reason": tasks.RETRY_PAID}
    write_run(root, "r_c9", status="failed", chat_session_id="chat-nine", structure=solo("claude"))
    write_chat("chat-nine", runs=["r_c9"])
    chat = task_board.detail_view(snapshot(), "chat-chat-nine")
    assert chat["retry"]["available"] is False and chat["retry"]["reason"] == "Continue in the chat to try again"


class _Done:
    def __init__(self, value: bool):
        self.value = value

    def is_set(self) -> bool:
        return self.value


def test_live_runs_and_pending_permissions_show_what_is_waiting(root):
    runner = SimpleNamespace(structure=team({"id": "builder", "agent_ref": "codex", "role": {"title": "Builder"}}), query="Ship the release",
                             chat_session_id=None, origin={}, workspace=None, resumed_from=None, source=None, platform_agent=None,
                             node_states={"builder": {"state": "waiting", "reason": "awaiting_permission"}})
    manager = SimpleNamespace(handles={"r_live": SimpleNamespace(done=_Done(False), runner=runner, started_at=time.monotonic() - 30, result=None)},
                              approvals=SimpleNamespace(pending=lambda: [{"run_id": "r_live", "node": "builder", "action": {"tool": "Bash", "command": "git push"}}]))
    snap = snapshot(manager=manager)
    item = items_by_ref(snap)["run-r_live"]
    assert item["status"] == "waiting" and item["waiting_on"] == "permission" and item["live"] is True
    assert item["title"] == "Ship the release"
    detail = task_board.detail_view(snap, "run-r_live")
    assert detail["waiting"]["where"] == "team" and detail["waiting"]["actions"] == [{"node": "builder", "tool": "Bash", "summary": "git push"}]
    # 도는 run 은 run.json 이 없다 - 노드 상태는 러너의 것을 읽어 기다리는 노드를 말한다
    assert detail["waiting"]["nodes"] == [{"node": "builder", "role": "Builder", "on": "permission"}]
    assert [(s["node"], s["status"], s["waiting"]) for s in detail["steps"]] == [("builder", "waiting", "permission")]
    assert detail["retry"]["available"] is False


def test_a_chat_run_waiting_for_permission_says_where_chat_and_names_its_chat(root):
    """대화(봇 대화 포함)의 도는 턴이 권한을 기다리면 그 일의 기다림은 `where: chat` 이고 그 대화 id 를 싣는다 - `nabla.task_board/1` 의 꼴이라 D654 도 바꾸지 않았다.
    Tasks 화면은 대화를 여는 길이 없으므로 이 기다림을 Inbox 로 보낸다(`frontend/src/lib/taskBoard.js` 의 `waitingGo`, `tests/surface/test_task_board_logic.py`)."""
    write_chat("bot1", runs=["r_botturn"], title="Fix the login race")
    runner = SimpleNamespace(structure=solo("claude"), query="Fix the login race", chat_session_id="bot1", origin={}, workspace=None, resumed_from=None,
                             source=None, platform_agent=None, node_states={"agent": {"state": "waiting", "reason": "awaiting_permission"}})
    manager = SimpleNamespace(handles={"r_botturn": SimpleNamespace(done=_Done(False), runner=runner, started_at=time.monotonic() - 30, result=None)},
                              approvals=SimpleNamespace(pending=lambda: [{"run_id": "r_botturn", "node": "agent", "action": {"tool": "Bash", "command": "git push"}}]))
    snap = snapshot(manager=manager)
    item = items_by_ref(snap)["chat-bot1"]
    assert item["status"] == "waiting" and item["waiting_on"] == "permission"
    detail = task_board.detail_view(snap, "chat-bot1")
    assert detail["waiting"]["where"] == "chat" and detail["waiting"]["summary"] == "An agent asks for permission to go on"
    assert detail["waiting"]["actions"] == [{"node": "agent", "tool": "Bash", "summary": "git push"}]
    assert detail["links"]["chat_id"] == "bot1" and detail["links"]["run_id"] == "r_botturn"


def test_waiting_delegated_tasks_point_to_inbox(root):
    write_task(root, tid(3), status="requested", runs=[], approval={"state": "pending", "by": None, "at": None, "comment": None, "fingerprint": None},
               start_approval=True, expires_at=_utc_iso(time.time() + 3600))
    detail = task_board.detail_view(snapshot(), tid(3))
    assert detail["status"] == "waiting" and detail["waiting_on"] == "approval"
    assert detail["waiting"]["where"] == "inbox" and "Inbox" in detail["waiting"]["summary"]
    # Inbox 의 Task 줄이 보이던 사실이 상세로 온다 - 연결 · 서비스 · 출처 · 권한(결과 공유는 실행 요청만)
    assert detail["task"]["connection"] == "grok-bot" and detail["task"]["service"] == "grok" and detail["task"]["source"] == "chat"
    assert detail["task"]["permission"] == "plan" and detail["task"]["share_result"] is None


def test_a_run_request_detail_says_whether_the_result_is_shared_and_why_it_closed(root):
    write_task(root, tid(12), status="withdrawn", runs=[], source={"kind": "run_request"}, team_id="review-crew", share_result=False,
               approval={"state": "withdrawn", "by": "system", "at": None, "comment": None, "fingerprint": None, "reason": "team_changed"},
               origin={"service": "grok", "conversation_ref": "https://example.org/c/9", "claimed": True})
    detail = task_board.detail_view(snapshot(), tid(12))
    assert detail["kind"] == "team" and detail["status"] == "withdrawn"
    assert detail["task"]["source"] == "run_request" and detail["task"]["share_result"] is False
    assert detail["task"]["approval"]["reason"] == "team_changed" and detail["task"]["conversation_ref"] == "https://example.org/c/9"


ENGINE_THREAD = "6f1c2a9e-1b2c-4d3e-8f90-a1b2c3d4e5f6"
ENGINE_ASKED = {"kind": "engine", "agent": "basic:claudeAgent", "agent_name": "Claude", "thread": ENGINE_THREAD, "instance": "claudeAgent",
                "thread_title": "Fix the login redirect"}


def test_an_engine_run_request_row_names_the_engine_agent_and_its_thread_not_the_engine_connection(root):
    """채팅 엔진의 실행 요청(D655)의 맡긴 쪽은 엔진 연결이 아니라 요청한 엔진 에이전트와 그 스레드다(D657) - 줄이 Inbox 카드 · 승인 창 · TaskFacts 가 읽는 칸
    (`agent` · `agent_name` · `thread_title`)을 싣고 화면의 `engineSource` 가 같은 한 줄을 짓는다. 스레드 id · instance 는 싣지 않는다(카드의 Technical details 몫).
    이름을 적지 않은 옛 요청의 이름은 호출자 id(`basic:` 을 뗀다)이고 제목이 없으면 null 이다. 연결이 읽는 꼴 - Task 문서(`get_task`)와 보드 계약 칸(`task_contracts`) -
    은 그대로다."""
    pending = {"state": "pending", "by": None, "at": None, "comment": None, "fingerprint": None}
    asked = dict(source={"kind": "run_request"}, team_id="review-crew", connection="chat-engine", service="other", status="requested", runs=[],
                 approval=pending, expires_at=_utc_iso(time.time() + 3600))
    write_task(root, tid(13), requester=dict(ENGINE_ASKED), **asked)
    write_task(root, tid(14), requester={**ENGINE_ASKED, "agent_name": "", "thread_title": None}, **asked)
    write_task(root, tid(15), status="requested", runs=[], approval=pending, start_approval=True, expires_at=_utc_iso(time.time() + 3600))
    items = items_by_ref(snapshot())
    assert items[tid(13)]["requester"] == {"kind": "engine", "id": "chat-engine", "name": "Claude", "agent": "basic:claudeAgent",
                                           "agent_name": "Claude", "thread_title": "Fix the login redirect"}
    assert items[tid(14)]["requester"] == {"kind": "engine", "id": "chat-engine", "name": "claudeAgent", "agent": "basic:claudeAgent",
                                           "agent_name": None, "thread_title": None}
    assert items[tid(13)]["waiting_on"] == "run_request" and items[tid(13)]["last_actor"] == {"kind": "engine", "id": "chat-engine", "name": "Claude"}
    assert items[tid(15)]["requester"]["kind"] == "connection" and items[tid(15)]["requester"]["id"] == "grok-bot"     # 다른 연결의 Task 는 그대로다
    assert ENGINE_THREAD not in json.dumps(items[tid(13)]) and "instance" not in items[tid(13)]["requester"]
    assert task_board.detail_view(snapshot(), tid(13))["requester"] == items[tid(13)]["requester"]
    # 연결이 읽는 꼴은 그대로다 - Task 문서의 요청자 칸, 보드 계약 칸(맡긴 쪽이 없다)
    assert tasks.read_task(tid(13))["requester"] == ENGINE_ASKED
    assert "requester" not in task_board.task_contracts([tasks.read_task(tid(13))])[tid(13)]


def test_expired_waits_close_on_read_like_the_task_list(root):
    write_task(root, tid(4), status="requested", runs=[], approval={"state": "pending", "by": None, "at": None, "comment": None, "fingerprint": None},
               start_approval=True, expires_at=_utc_iso(time.time() - 60))
    item = items_by_ref(snapshot())[tid(4)]
    assert item["status"] == "withdrawn"
    assert tasks.read_task(tid(4))["approval"]["reason"] == "expired"


def test_delegated_tasks_follow_their_run_through_the_task_service_view(root):
    write_task(root, tid(6), status="running", runs=["r_six"])
    seen = {"r_six": {"run_id": "r_six", "status": "completed", "final_output": "Done and dusted"}}
    item = items_by_ref(snapshot(view=lambda rid: seen.get(rid)))[tid(6)]
    assert item["status"] == "done" and item["result"]["available"] is True and item["result"]["preview"] == "Done and dusted"


def test_a_follow_up_task_id_opens_its_chain(root):
    """Inbox 의 카드는 자기 Task id 로 상세를 연다 - 후속이면 그 사슬의 뿌리(같은 일 · 같은 상세)다."""
    write_task(root, tid(10), runs=["r_ten"])
    write_run(root, "r_ten", origin={"task_id": tid(10)})
    write_task(root, tid(11), parent=tid(10), runs=["r_eleven"], status="failed")
    write_run(root, "r_eleven", status="failed", origin={"task_id": tid(11)})
    snap = snapshot()
    via_follow_up = task_board.detail_view(snap, tid(11))
    assert via_follow_up["ref"] == tid(10) and via_follow_up == task_board.detail_view(snap, tid(10))
    assert [(h["run_id"], h["kind"]) for h in via_follow_up["history"]] == [("r_ten", "initial"), ("r_eleven", "follow_up")]
    assert via_follow_up["status"] == "failed"                  # 사슬의 마지막 Task 의 상태


def test_unknown_refs_are_not_found(root):
    snap = snapshot()
    for ref in ("run-missing", "chat-nobody", tid(77), "../../etc", ""):
        with pytest.raises(task_board.NotFound):
            task_board.detail_view(snap, ref)


def test_reading_the_board_never_writes_runs(root):
    write_run(root, "r_a", status="failed", structure=team({"id": "a", "agent_ref": "codex"}))
    write_run(root, "r_b", status="completed", resumed_from="r_a", structure=team({"id": "a", "agent_ref": "codex"}))
    write_chat("chat-x", runs=["r_c"])
    write_run(root, "r_c", chat_session_id="chat-x", structure=solo("claude"))
    before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in (root / "runs").rglob("*") if p.is_file()}
    snap = snapshot()
    task_board.list_view(snap)
    for ref in ("run-r_a", "chat-chat-x"):
        task_board.detail_view(snap, ref)
    after = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in (root / "runs").rglob("*") if p.is_file()}
    assert after == before


def test_the_chain_root_stays_the_same_when_the_first_run_leaves_the_scan_window(root):
    write_run(root, "r_old", status="failed", structure=team({"id": "a", "agent_ref": "codex"}))
    write_run(root, "r_new", status="completed", resumed_from="r_old", structure=team({"id": "a", "agent_ref": "codex"}))
    snap = task_board.collect(run_scan=1)                # 가장 최근 run 하나만 훑는다
    assert set(items_by_ref(snap)) == {"run-r_old"}


# ── D597: 범위 · 진행 묶음 · 정본 계약 ───────────────────────────────────────
# 범위의 판정은 등록표 하나다(`task_board.register_scopes`). 다른 시험이 `tenancy_api` 를 먼저 읽었는지에 따라 답이 갈리지 않게 시험마다 정하고 끝나면 돌려놓는다.
ORG_ID, WS_ID = "org_" + "a" * 32, "ws_" + "b" * 32
ACME = {"org": {"id": ORG_ID, "name": "Acme"}, "workspace": {"id": WS_ID, "name": "Acme"}}
PENDING = {"state": "pending", "by": None, "at": None, "comment": None, "fingerprint": None}


@pytest.fixture
def scopes_source():
    before = task_board._scope_source
    yield task_board.register_scopes
    task_board.register_scopes(before)


def org_source(places, organizations=()):
    return lambda _root: task_board.Scopes(enabled=True, readable=True, reason=None, places=places, organizations=tuple(organizations))


def _two_projects(root):
    home = projects.add_project(git_repo(root / "work" / "home-app"), name="home-app")
    shared = projects.add_project(git_repo(root / "work" / "acme-site"), name="acme-site")
    return home, shared


def _future() -> str:
    return _utc_iso(time.time() + 3600)


def test_personal_and_organization_split_by_the_projects_assignment(root, scopes_source):
    home, shared = _two_projects(root)
    scopes_source(org_source({shared["project_id"]: ACME}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    write_run(root, "r_home", workspace=str(root / "work" / "home-app"))
    write_run(root, "r_acme", status="failed", workspace=str(root / "work" / "acme-site"),
              structure=team({"id": "builder", "agent_ref": "codex"}, {"id": "checker", "agent_ref": "claude"}))
    write_run(root, "r_loose", workspace=str(root / "elsewhere"))
    write_task(root, tid(30), team_id="review-crew", status="requested", workspace=str(root / "work" / "acme-site"), runs=[],
               approval=PENDING, start_approval=True, expires_at=_future())
    snap = snapshot()
    items = items_by_ref(snap)
    assert items["run-r_home"]["scope"] == {"kind": "personal"}
    assert items["run-r_loose"]["scope"] == {"kind": "personal"}                 # 프로젝트 밖의 일은 늘 personal(조직은 프로젝트에만 걸린다)
    assert items["run-r_acme"]["scope"] == {"kind": "workspace", **ACME} and items[tid(30)]["scope"]["kind"] == "workspace"
    personal = task_board.list_view(snap, scope="personal")
    workspace = task_board.list_view(snap, scope="workspace")
    assert {it["ref"] for it in personal["items"]} == {"run-r_home", "run-r_loose"}        # 조직의 일은 개인 목록에 섞이지 않는다
    assert {it["ref"] for it in workspace["items"]} == {"run-r_acme", tid(30)}           # 개인의 일은 조직 목록에 섞이지 않는다
    assert task_board.list_view(snap, scope="workspace", org=ORG_ID)["total"] == 2
    assert task_board.list_view(snap, scope="workspace", org="org_" + "c" * 32)["total"] == 0
    facet = personal["facets"]["scopes"]
    assert facet["enabled"] is True and facet["reason"] is None and facet["unresolved"] == 0
    assert facet["personal"] == {"total": 2, "in_progress": 0}
    assert facet["organizations"] == [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"], "total": 2, "in_progress": 1}]
    # 판의 프로젝트 목록 · 묶음 수는 그 범위의 것이다
    assert [p["id"] for p in personal["facets"]["projects"]] == [home["project_id"], task_board.NO_PROJECT]
    assert [p["id"] for p in workspace["facets"]["projects"]] == [shared["project_id"]]
    assert workspace["facets"]["phases"] == {"in_progress": 1, "done": 1}


def test_an_organization_with_no_tasks_still_stands_in_the_picker(root, scopes_source):
    scopes_source(org_source({}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    write_run(root, "r_home")
    view = task_board.list_view(snapshot(), scope="workspace")
    assert view["items"] == [] and view["facets"]["scopes"]["organizations"][0]["total"] == 0


def test_without_the_team_layer_a_pro_install_keeps_project_tasks_out_of_both_scopes(root, scopes_source):
    from backend import owner_identity

    if not owner_identity.current().member_allowance(root).allowed:
        pytest.skip("this run has no team identity, so no install here is Pro (tests._core_alone)")
    _two_projects(root)
    scopes_source(None)                                   # 팀 층의 판정이 꽂히지 않은 판 - 시험은 Pro 로 돈다(conftest)
    write_run(root, "r_home", workspace=str(root / "work" / "home-app"))
    write_run(root, "r_loose", workspace=str(root / "elsewhere"))
    snap = snapshot()
    items = items_by_ref(snap)
    assert items["run-r_home"]["scope"] == {"kind": "unresolved", "reason": "organizations_unreadable"} and items["run-r_loose"]["scope"] == {"kind": "personal"}
    assert {it["ref"] for it in task_board.list_view(snap, scope="personal")["items"]} == {"run-r_loose"}
    assert task_board.list_view(snap, scope="workspace")["items"] == []
    everything = task_board.list_view(snap)
    assert {it["ref"] for it in everything["items"]} == {"run-r_home", "run-r_loose"}          # all 만 unresolved 를 낸다
    assert everything["facets"]["scopes"]["reason"] == "unavailable" and everything["facets"]["scopes"]["unresolved"] == 1


@pytest.mark.free_plan
def test_on_free_every_task_is_personal_without_the_team_layer(root, scopes_source, monkeypatch):
    from backend import owner_identity

    monkeypatch.setattr(owner_identity, "_impl", owner_identity.SINGLE_OWNER)
    _two_projects(root)
    scopes_source(None)
    write_run(root, "r_home", workspace=str(root / "work" / "home-app"))
    view = task_board.list_view(snapshot(), scope="personal")
    assert [it["ref"] for it in view["items"]] == ["run-r_home"]
    assert view["facets"]["scopes"]["enabled"] is False and view["facets"]["scopes"]["reason"] == "none"


def test_a_failing_scope_source_hides_project_tasks_until_it_reads_again(root, scopes_source):
    _two_projects(root)

    def broken(_root):
        raise RuntimeError("the organizations file is broken")

    scopes_source(broken)
    write_run(root, "r_home", workspace=str(root / "work" / "home-app"))
    write_run(root, "r_loose", workspace=str(root / "elsewhere"))
    view = task_board.list_view(snapshot(), scope="personal")
    assert [it["ref"] for it in view["items"]] == ["run-r_loose"]
    assert view["facets"]["scopes"]["reason"] == "unreadable" and view["facets"]["scopes"]["unresolved"] == 1


def test_each_row_says_its_phase_outcome_blocker_and_last_actor(root, scopes_source):
    scopes_source(None)
    write_run(root, "r_ok", status="completed")
    write_run(root, "r_bad", status="failed")
    write_run(root, "r_stop", status="stopped")
    write_task(root, tid(40), status="requested", runs=[], approval=PENDING, start_approval=True, expires_at=_future())
    write_task(root, tid(41), status="rejected", runs=[], approval={**PENDING, "state": "rejected"})
    write_task(root, tid(42), status="withdrawn", runs=[], approval={**PENDING, "state": "withdrawn", "reason": "expired"})
    write_task(root, tid(43), status="requested", runs=[], approval=PENDING, start_approval=True, expires_at=_future(),
               start_error={"detail": "The agent is not registered"})
    items = items_by_ref(snapshot())

    def row(ref):
        it = items[ref]
        return it["phase"], it["outcome"], it["blocked"], it["last_actor"]

    codex = {"kind": "agent", "id": "codex", "name": "Codex"}
    assert row("run-r_ok") == ("done", "succeeded", None, codex)
    assert row("run-r_bad") == ("done", "failed", None, codex)                   # 실패는 Done 묶음이어도 성공이 아니다
    assert row("run-r_stop") == ("done", "stopped", None, None)                  # 누가 멈췄는지는 기록에 없다
    assert row(tid(40)) == ("in_progress", None, {"reason": "approval", "needs": "person"}, {"kind": "connection", "id": "grok-bot", "name": "grok-bot"})
    assert row(tid(41)) == ("done", "declined", None, {"kind": "you", "name": "You"})
    assert row(tid(42)) == ("done", "expired", None, {"kind": "system", "name": "Nabla"})
    assert row(tid(43)) == ("in_progress", None, {"reason": "start_error", "needs": "person"}, None)
    for it in items.values():
        assert it["depends_on"] == [] and set(it["links"]) == {"task_id", "chat_id", "team_id", "run_id"}
        assert len(it["revision"]) == 16 and set(it["revision"]) <= set("0123456789abcdef")
    assert items[tid(40)]["links"] == {"task_id": tid(40), "chat_id": None, "team_id": None, "run_id": None}
    assert items["run-r_ok"]["links"]["run_id"] == "r_ok"


def test_the_revision_moves_only_when_the_row_moves(root, scopes_source):
    scopes_source(None)
    at = _tick()
    write_run(root, "r_rev", status="completed", at=at)
    first = items_by_ref(snapshot())["run-r_rev"]["revision"]
    assert items_by_ref(snapshot())["run-r_rev"]["revision"] == first
    write_run(root, "r_rev", status="failed", at=at + 30)
    assert items_by_ref(snapshot())["run-r_rev"]["revision"] != first


def test_the_page_and_the_detail_carry_the_revision_of_the_whole_list(root, scopes_source):
    """목록은 내보낼 줄의 `revision` 만 잰다(D827) - 줄마다 잰 값과 같다."""
    write_run(root, "r_one")
    write_task(root, tid(1), runs=["r_task"], brief="First")
    write_run(root, "r_task", origin={"task_id": tid(1), "connection": "grok-bot"})
    write_chat("chat-one", runs=["r_chat"])
    write_run(root, "r_chat", chat_session_id="chat-one")
    snap = snapshot()
    every = {ref: item["revision"] for ref, item in items_by_ref(snap).items()}
    page = task_board.list_view(snap, limit=2)["items"]
    assert len(every) == 3 and [row["revision"] for row in page] == [every[row["ref"]] for row in page]
    assert {ref: task_board.detail_view(snap, ref)["revision"] for ref in every} == every


def test_a_run_outside_the_window_is_opened_once_while_it_does_not_change(root, scopes_source, monkeypatch):
    """창(최근 600개) 밖의 끝난 run 은 위임 Task 의 실행 주체를 말해 준다. 폴링마다 run.json 을 통째로 풀면 Task 수백 개인 보드가 0.5초씩 걸린다(D827)."""
    write_run(root, "r_old", origin={"task_id": tid(1), "connection": "grok-bot"}, structure=solo("claude"),
              node_executions=[{"node": "agent", "agent_id": "claude", "model": "claude-code", "status": "ok"}])
    write_task(root, tid(1), runs=["r_old"])
    write_task(root, tid(2), runs=["r_gone"])                                       # 기록이 지워진 run
    write_run(root, "r_new")
    opened, real = [], task_board.run_notes.parse
    monkeypatch.setattr(task_board.run_notes, "parse", lambda key, st, **kw: opened.append(Path(key).parent.name) or real(key, st, **kw))
    monkeypatch.setattr(storage, "get_run", lambda rid: pytest.fail(f"the board read all of {rid}"))
    window = lambda: items_by_ref(snapshot(run_scan=1))
    first = window()
    assert first[tid(1)]["executor"]["id"] == "claude" and first[tid(2)]["executor"] is None
    assert sorted(opened) == ["run_r_new", "run_r_old"]
    assert window() == first and len(opened) == 2


def test_a_live_team_run_names_the_step_it_is_on_and_the_next_one(root, scopes_source):
    scopes_source(None)
    structure = team({"id": "builder", "agent_ref": "codex", "role": {"title": "Builder"}},
                      {"id": "checker", "agent_ref": "claude", "role": {"title": "Checker"}},
                      {"id": "shipper", "agent_ref": "kimi", "role": {"title": "Shipper"}})
    runner = SimpleNamespace(structure=structure, query="Ship the release", chat_session_id=None, origin={}, workspace=None, resumed_from=None,
                             source=None, platform_agent=None, node_states={"builder": {"state": "done"}, "checker": {"state": "running"}})
    manager = SimpleNamespace(handles={"r_step": SimpleNamespace(done=_Done(False), runner=runner, started_at=time.monotonic() - 5, result=None)},
                              approvals=None)
    snap = snapshot(manager=manager)
    item = items_by_ref(snap)["run-r_step"]
    assert item["step"] == {"node": "checker", "role": "Checker", "state": "running"} and item["phase"] == "in_progress"
    assert item["last_actor"] == {"kind": "team", "id": "review-crew", "name": "Review crew"}
    detail = task_board.detail_view(snap, "run-r_step")
    assert detail["next_step"] == {"node": "shipper", "role": "Shipper"} and detail["schema"] == task_board.SCHEMA
    assert detail["links"]["run_id"] == "r_step"


def test_phase_status_and_assignee_filters_answer_on_the_server(root, scopes_source):
    scopes_source(None)
    write_run(root, "r_ok", status="completed")
    write_run(root, "r_bad", status="failed", structure=team({"id": "b", "agent_ref": "codex"}, {"id": "c", "agent_ref": "claude"}))
    write_task(root, tid(50), status="requested", runs=[], approval=PENDING, start_approval=True, expires_at=_future())
    snap = snapshot()

    def refs(**query):
        return {it["ref"] for it in task_board.list_view(snap, **task_board.parse_query(**query))["items"]}

    assert refs(phase="in_progress") == {tid(50)}
    assert refs(phase="done") == {"run-r_ok", "run-r_bad"}
    assert refs(status="failed,stopped") == {"run-r_bad"}
    assert refs(assignee="team:review-crew") == {"run-r_bad"}
    assert refs(assignee="agent:codex") == {"run-r_ok", tid(50)}
    view = task_board.list_view(snap, phase="done")
    assert view["facets"]["phases"] == {"in_progress": 1, "done": 2} and view["schema"] == "nabla.task_board/1"


def test_cursor_pages_walk_the_whole_list_once_in_order(root, scopes_source):
    scopes_source(None)
    for n in range(7):
        write_run(root, f"r_page{n}", status="completed")
    snap = snapshot()
    seen, cursor, pages = [], None, 0
    while True:
        page = task_board.list_view(snap, **task_board.parse_query(limit=3, cursor=cursor))
        pages += 1
        assert page["total"] == 7
        seen += [it["ref"] for it in page["items"]]
        cursor = page["next_cursor"]
        assert page["truncated"] is (cursor is not None)
        if cursor is None:
            break
    assert pages == 3 and len(seen) == 7 and len(set(seen)) == 7
    assert seen == [it["ref"] for it in task_board.list_view(snap)["items"]]


def test_since_gives_the_rows_that_moved_from_then(root, scopes_source):
    scopes_source(None)
    now = _tick(0)
    write_run(root, "r_before", status="completed", at=now - 600)
    write_run(root, "r_after", status="completed", at=now)
    snap = snapshot()
    view = task_board.list_view(snap, **task_board.parse_query(since=_utc_iso(now - 60)))
    assert [it["ref"] for it in view["items"]] == ["run-r_after"] and view["generated_at"]


@pytest.mark.parametrize("query", [{"scope": "team"}, {"org": "org_" + "a" * 32}, {"scope": "workspace", "org": "acme"}, {"phase": "finished"},
                                   {"status": "done,happy"}, {"assignee": "person:ada"}, {"assignee": "agent:"}, {"since": "soon"},
                                   {"cursor": "not a cursor"}, {"cursor": "bm90LWpzb24"}])
def test_contract_queries_with_bad_values_are_refused(query):
    with pytest.raises(task_board.Invalid):
        task_board.parse_query(**query)


def test_a_team_task_is_one_row_however_it_is_reached(root, scopes_source):
    scopes_source(None)
    crew = team({"id": "builder", "agent_ref": "codex"}, {"id": "checker", "agent_ref": "claude"})
    write_run(root, "r_crew_task", status="completed", structure=crew, origin={"task_id": tid(60), "connection": "grok-bot"})
    write_task(root, tid(60), team_id="review-crew", runs=["r_crew_task"])
    write_run(root, "r_crew_chat", status="completed", structure=crew, chat_session_id="chat-crew")
    write_chat("chat-crew", agent=None, structure="review-crew", runs=["r_crew_chat"])
    snap = snapshot()
    view = task_board.list_view(snap)
    refs = [it["ref"] for it in view["items"]]
    assert sorted(refs) == sorted([tid(60), "chat-chat-crew"]) and len(refs) == len(set(refs))      # run 은 그 일에만 들고 따로 서지 않는다
    assert all(it["assignee"] == {"kind": "team", "id": "review-crew", "name": "Review crew"} for it in view["items"])
    assert task_board.list_view(snap, assignee=("team", "review-crew"))["total"] == 2
    assert task_board.list_view(snap, assignee=("agent", "codex"))["total"] == 0               # 노드의 에이전트로 다시 세지 않는다


def test_the_connection_view_of_a_task_matches_its_board_row(root, scopes_source):
    scopes_source(None)
    write_task(root, tid(70), status="failed", runs=["r_t70"])
    write_task(root, tid(71), status="requested", parent=tid(70), runs=[], approval=PENDING, start_approval=True, expires_at=_future())
    child = task_board.task_contracts([tasks.read_task(tid(71))])[tid(71)]
    assert child["ref"] == tid(70) and child["phase"] == "in_progress" and child["blocked"] == {"reason": "approval", "needs": "person"}
    # 같은 ref 의 Task 는 모두 그 줄의 칸이다 - 부모만 따로 끝난 결말을 내면 ref 로 합치는 쪽이 사슬의 기다림을 실패로 덮는다(Codex #427 4)
    parent = task_board.task_contracts([tasks.read_task(tid(70))])[tid(70)]
    assert parent == child and parent["run_id"] == "r_t70"
    both = task_board.task_contracts([tasks.read_task(tid(70)), tasks.read_task(tid(71))])
    assert both[tid(70)] == both[tid(71)] == child
    row = items_by_ref(snapshot())[tid(70)]                    # 사슬의 마지막 Task 가 줄의 상태다
    assert (row["phase"], row["outcome"], row["blocked"], row["links"]["run_id"]) == (child["phase"], child["outcome"], child["blocked"], child["run_id"])


def test_a_list_of_tasks_reads_who_ran_them_without_reading_whole_runs(root, scopes_source, monkeypatch):
    """Task 목록(`GET /api/tasks`)은 끝난 run 의 작은 보기로 실행 주체를 읽는다(D827) - run 을 통째로 읽는 상세와 답이 같고, 기록이 없는 run 은 누가 했는지 지어내지 않는다."""
    scopes_source(None)
    ran = [{"node": "agent", "agent_ref": "codex", "model": "gpt", "status": "ok"}]
    for n, rid in enumerate(("r_one", "r_two")):
        write_run(root, rid, task_id=tid(80 + n), node_executions=ran)
        write_task(root, tid(80 + n), runs=[rid])
    write_task(root, tid(82), runs=["r_gone"])
    docs = [tasks.read_task(tid(n)) for n in (80, 81, 82)]
    whole = task_board.task_contracts(docs, view=storage.get_run)
    monkeypatch.setattr(storage, "get_run", lambda rid: pytest.fail(f"{rid} was read whole"))
    small = task_board.task_contracts(docs, ended=task_board.ended_views())
    assert small == whole and small[tid(80)]["executor"]["id"] == "codex" and small[tid(82)]["executor"] is None


def _heartbeat(root, run_id, *, started_ago=60.0):
    """다른 프로세스(`nabla run`)가 도는 run 의 디스크 하트비트 - 이 프로세스의 신원을 적어 살아 있는 것으로 읽힌다. 작업 폴더는 하트비트에 없다."""
    import sys

    from backend import procinfo

    folder = root / "runs" / "2026-11-07" / f"run_{run_id}"
    folder.mkdir(parents=True, exist_ok=True)
    doc = {"pid": os.getpid(), "pid_started_at": procinfo.self_started_at(), "pid_platform": sys.platform, "run_id": run_id,
           "structure_id": "review-crew", "structure_name": "Review crew", "query": "Ship it from the CLI", "started_at": time.time() - started_ago,
           "nodes": {"builder": {"state": "running"}}}
    (folder / "live.json").write_text(json.dumps(doc), encoding="utf-8")


def test_a_cli_run_whose_folder_is_unknown_is_not_counted_personal_where_organizations_can_exist(root, scopes_source):
    scopes_source(org_source({}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    _heartbeat(root, "r_cli")
    snap = snapshot()
    item = items_by_ref(snap)["run-r_cli"]
    assert item["live"] is True and item["scope"] == {"kind": "unresolved", "reason": "workspace_unknown"}
    view = task_board.list_view(snap, scope="personal")
    assert "run-r_cli" not in {it["ref"] for it in view["items"]}
    assert view["facets"]["scopes"]["unresolved_reasons"] == {"workspace_unknown": 1}
    # 조직이 없는 판(Free)에서는 모를 것이 없다 - 개인이다
    scopes_source(lambda _root: task_board.Scopes(enabled=False, readable=True, reason="pro_required"))
    assert items_by_ref(snapshot())["run-r_cli"]["scope"] == {"kind": "personal"}


def test_live_rows_keep_their_place_between_reads_so_the_next_page_does_not_skip_them(root, scopes_source):
    scopes_source(None)

    def handle(rid, ago):
        runner = SimpleNamespace(structure=team({"id": "builder", "agent_ref": "codex"}, sid="review-crew"), query=f"Live {rid}", chat_session_id=None,
                                 origin={}, workspace=None, resumed_from=None, source=None, platform_agent=None, node_states={"builder": {"state": "running"}})
        return SimpleNamespace(done=_Done(False), runner=runner, started_at=time.monotonic() - ago, result=None)

    manager = SimpleNamespace(handles={"r_live_a": handle("r_live_a", 30), "r_live_b": handle("r_live_b", 90)}, approvals=None)
    first = task_board.list_view(snapshot(manager=manager), **task_board.parse_query(limit=1))
    time.sleep(0.05)
    second = task_board.list_view(snapshot(manager=manager), **task_board.parse_query(limit=1, cursor=first["next_cursor"]))
    refs = [it["ref"] for it in first["items"] + second["items"]]
    assert sorted(refs) == ["run-r_live_a", "run-r_live_b"] and second["next_cursor"] is None
    assert first["items"][0]["updated_at"] == items_by_ref(snapshot(manager=manager))[first["items"][0]["ref"]]["updated_at"]


def test_since_always_brings_back_live_rows_and_a_new_assignment_changes_the_scope_version(root, scopes_source):
    home, shared = _two_projects(root)
    scopes_source(org_source({}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    write_run(root, "r_old", status="completed", at=time.time() - 900, workspace=str(root / "work" / "acme-site"))
    runner = SimpleNamespace(structure=team({"id": "builder", "agent_ref": "codex"}), query="Still going", chat_session_id=None, origin={},
                             workspace=None, resumed_from=None, source=None, platform_agent=None, node_states={"builder": {"state": "running"}})
    manager = SimpleNamespace(handles={"r_going": SimpleNamespace(done=_Done(False), runner=runner, started_at=time.monotonic() - 600, result=None)},
                              approvals=None)
    snap = snapshot(manager=manager)
    delta = task_board.list_view(snap, **task_board.parse_query(since=_utc_iso(time.time() - 60)))
    assert [it["ref"] for it in delta["items"]] == ["run-r_going"]          # 도는 줄은 시작이 since 앞이어도 나온다 - 단계가 바뀌어도 시각은 그대로다
    before = delta["facets"]["scopes"]["version"]
    assert task_board.list_view(snapshot(manager=manager))["facets"]["scopes"]["version"] == before
    scopes_source(org_source({shared["project_id"]: ACME}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    moved = task_board.list_view(snapshot(manager=manager))
    assert moved["facets"]["scopes"]["version"] != before                    # 배정이 바뀌면 판이 바뀐다 - 읽는 쪽은 전체를 다시 읽는다
    assert {it["ref"]: it["scope"]["kind"] for it in moved["items"]}["run-r_old"] == "workspace"


def test_the_revision_follows_who_asked_and_who_acted_last(root, scopes_source):
    scopes_source(None)
    snap = snapshot()
    base = {"ref": "task_x", "title": "Same", "project": None, "assignee": {"kind": "agent", "id": "codex", "name": "Codex"},
            "requester": {"kind": "connection", "id": "grok-bot", "name": "Grok Bot"}, "status": "waiting", "waiting_on": "approval",
            "updated_at": "2026-11-07T00:00:00Z", "runs": 0, "live": False, "result": {"available": False}, "links": {}, "_latest": None}
    first = task_board._finish(dict(base), snap)["revision"]
    renamed = task_board._finish({**base, "requester": {**base["requester"], "name": "Grok"}}, snap)["revision"]
    assert first != renamed


def test_an_unreadable_project_registry_keeps_folder_tasks_out_of_personal_where_organizations_can_exist(root, scopes_source):
    scopes_source(org_source({}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "projects.json").write_text("{broken", encoding="utf-8")
    write_run(root, "r_in_folder", workspace=str(root / "work" / "acme-site"))
    write_run(root, "r_scratch")
    snap = snapshot()
    items = items_by_ref(snap)
    # 등록부를 못 읽으면 폴더의 프로젝트를 모른다 - 개인으로 확정하지 않는다(Codex #427 2차 1). 폴더가 없는 일은 그대로 개인이다
    assert items["run-r_in_folder"]["scope"] == {"kind": "unresolved", "reason": "projects_unreadable"}
    assert items["run-r_scratch"]["scope"] == {"kind": "personal"}
    assert [it["ref"] for it in task_board.list_view(snap, scope="personal")["items"]] == ["run-r_scratch"]
    scopes_source(lambda _root: task_board.Scopes(enabled=False, readable=True, reason="pro_required"))
    assert items_by_ref(snapshot())["run-r_in_folder"]["scope"] == {"kind": "personal"}        # 조직이 없는 판에서는 모를 것이 없다


def test_follow_ups_made_in_the_same_second_keep_one_order_for_the_board_and_the_connection(root, scopes_source):
    scopes_source(None)
    same = _tick()
    write_task(root, tid(80), status="completed", runs=["r_t80"], created=same - 30)
    write_task(root, tid(81), status="completed", parent=tid(80), runs=["r_t81"], created=same)
    write_task(root, tid(82), status="failed", parent=tid(80), runs=["r_t82"], created=same, updated_at=_utc_iso(same + 20))
    row = items_by_ref(snapshot())[tid(80)]
    assert (row["status"], row["outcome"], row["links"]["run_id"]) == ("failed", "failed", "r_t82")    # 같은 초면 나중에 움직인 후속이 마지막이다
    contracts = task_board.task_contracts([tasks.read_task(tid(n)) for n in (80, 81, 82)])
    assert {c["outcome"] for c in contracts.values()} == {"failed"} and {c["run_id"] for c in contracts.values()} == {"r_t82"}
    for _ in range(3):                                         # 읽는 차례가 바뀌어도 같다
        again = task_board.task_contracts([tasks.read_task(tid(n)) for n in (82, 80, 81)])
        assert again == contracts


def test_a_new_clone_or_project_changes_the_scope_version(root, scopes_source):
    scopes_source(org_source({}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    write_run(root, "r_any")
    before = task_board.list_view(snapshot())["facets"]["scopes"]["version"]
    assert task_board.list_view(snapshot())["facets"]["scopes"]["version"] == before
    projects.add_project(git_repo(root / "work" / "fresh-clone"), name="fresh-clone")
    assert task_board.list_view(snapshot())["facets"]["scopes"]["version"] != before          # 경로 → 프로젝트 규칙이 바뀌면 옛 일의 범위가 시각 없이 바뀔 수 있다


def test_an_unreadable_worktree_ledger_also_keeps_folder_tasks_unresolved(root, scopes_source):
    scopes_source(org_source({}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "worktrees.json").write_text("[]", encoding="utf-8")          # 원장의 주인(backend/worktrees.py)이 거절하는 꼴
    write_run(root, "r_in_worktree", workspace=str(root / "work" / "acme-wt"))
    assert items_by_ref(snapshot())["run-r_in_worktree"]["scope"] == {"kind": "unresolved", "reason": "projects_unreadable"}
    (root / "config" / "worktrees.json").write_text('{"schema": 1, "worktrees": {}}', encoding="utf-8")
    assert items_by_ref(snapshot())["run-r_in_worktree"]["scope"] == {"kind": "personal"}


@pytest.mark.parametrize("ledger", [
    '{"schema": 1, "worktrees": {"wt_acme": null}}',                                    # 항목이 객체가 아니다
    '{"schema": 2, "worktrees": {}}',                                                    # 모르는 판
    '{"schema": 1, "worktrees": {"wt_acme": {"path": "relative/acme-wt", "project_id": "p"}}}',   # 주인이 거절하는 경로
])
def test_a_worktree_ledger_its_owner_refuses_keeps_folder_tasks_unresolved(root, scopes_source, ledger):
    scopes_source(org_source({}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "worktrees.json").write_text(ledger, encoding="utf-8")
    write_run(root, "r_in_worktree", workspace=str(root / "work" / "acme-wt"))
    # `_load_topology` 는 나쁜 항목만 건너뛰고 나머지를 쓴다 - 그 worktree 의 일이 개인으로 들어가지 않게 원장 전체를 모르는 것으로 둔다(Codex #427 3차 1)
    assert items_by_ref(snapshot())["run-r_in_worktree"]["scope"] == {"kind": "unresolved", "reason": "projects_unreadable"}


def test_the_worktree_ledger_check_of_another_root_reads_the_same_shape(tmp_path):
    other = tmp_path / "elsewhere"
    assert task_board._worktree_ledger_ok(other) is True                                  # 원장이 없으면 빈 원장이다
    (other / "config").mkdir(parents=True)
    ledger = other / "config" / "worktrees.json"
    for text, ok in (('{"schema": 1, "worktrees": {}}', True), ('{"schema": 1, "worktrees": {"a": {}}}', True), ('{"schema": 1, "worktrees": {"a": null}}', False),
                     ('{"schema": true, "worktrees": {}}', False), ('[]', False), ('{broken', False)):
        ledger.write_text(text, encoding="utf-8")
        assert task_board._worktree_ledger_ok(other) is ok, text


def test_the_connection_contract_rereads_the_whole_chain_before_it_picks_the_last_task(root, scopes_source):
    scopes_source(None)
    same = _tick()
    write_task(root, tid(90), status="completed", runs=["r_t90"], created=same - 30)
    # 같은 초의 형제 후속 - A(91)는 저장된 판이 running 이지만 run 은 이미 실패했고, B(92)는 저장된 갱신 시각이 더 늦게 끝났다
    write_task(root, tid(91), status="running", parent=tid(90), runs=["r_t91"], created=same, result={"summary": "", "run_status": None})
    write_task(root, tid(92), status="completed", parent=tid(90), runs=["r_t92"], created=same, updated_at=_utc_iso(same + 20))
    seen = {"r_t91": {"run_id": "r_t91", "status": "failed", "final_output": ""}}
    view = seen.get
    # 연결이 부모 Task 하나를 읽는다(MCP get_task) - 보드보다 먼저 읽어도 A 의 실패를 본다(Codex #427 3차 2)
    first = task_board.task_contracts([tasks.read_task(tid(90))], view=view)[tid(90)]
    assert (first["status"], first["outcome"], first["run_id"]) == ("failed", "failed", "r_t91")
    row = items_by_ref(snapshot(view=view))[tid(90)]
    assert (row["status"], row["outcome"], row["links"]["run_id"]) == ("failed", "failed", "r_t91")
    contracts = task_board.task_contracts([tasks.read_task(tid(n)) for n in (90, 91, 92)], view=view)
    assert {(c["outcome"], c["run_id"]) for c in contracts.values()} == {("failed", "r_t91")}


def test_a_refused_worktree_ledger_row_does_not_place_a_task_in_an_organization(root, scopes_source):
    _, shared = _two_projects(root)
    scopes_source(org_source({shared["project_id"]: ACME}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    notes = root / "work" / "my-notes"                     # 개인 폴더 - 등록된 클론 밖이다
    notes.mkdir(parents=True)
    write_run(root, "r_notes", workspace=str(notes / "draft"))
    # 주인이 모르는 판(2)의 원장인데 그 줄이 조직 프로젝트를 가리킨다 - `_load_topology` 는 그래도 그 줄로 경로 규칙을 만든다(Codex #427 4차 1)
    ledger = {"schema": 2, "worktrees": {"wt_notes": {"path": str(notes), "project_id": shared["project_id"]}}}
    (root / "config" / "worktrees.json").write_text(json.dumps(ledger), encoding="utf-8")
    item = items_by_ref(snapshot())["run-r_notes"]
    assert item["project"] is None and item["scope"] == {"kind": "unresolved", "reason": "projects_unreadable"}
    assert "run-r_notes" not in [it["ref"] for it in task_board.list_view(snapshot(), scope="workspace")["items"]]
    # 주인이 받는 원장(schema 1)이면 그 줄이 정한다 - 그때는 그 조직의 일이다
    ledger["schema"] = 1
    (root / "config" / "worktrees.json").write_text(json.dumps(ledger), encoding="utf-8")
    item = items_by_ref(snapshot())["run-r_notes"]
    assert item["project"]["id"] == shared["project_id"] and item["scope"]["kind"] == "workspace"


@pytest.mark.parametrize("sort", ["1e309", "-1e309", "NaN", "Infinity", "1" + "0" * 400])
def test_a_cursor_whose_sort_value_is_not_a_finite_number_is_refused(sort):
    import base64

    text = base64.urlsafe_b64encode(('{"v":1,"s":%s,"r":"run-r1"}' % sort).encode("utf-8")).decode("ascii").rstrip("=")
    with pytest.raises(task_board.Invalid) as caught:
        task_board.decode_cursor(text)
    assert str(caught.value) == "cursor is not one this server gave"
    assert task_board.decode_cursor(task_board.encode_cursor(12.5, "run-r1")) == (12.5, "run-r1")


def test_a_refused_project_registry_does_not_place_a_task_by_its_rows(root, scopes_source):
    _, shared = _two_projects(root)
    scopes_source(org_source({shared["project_id"]: ACME}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    notes = root / "work" / "my-notes"
    notes.mkdir(parents=True)
    write_run(root, "r_notes", workspace=str(notes / "draft"))
    registry = root / "config" / "projects.json"
    doc = json.loads(registry.read_text(encoding="utf-8"))
    doc["schema"] = 2                                          # 주인(projects.py)이 거절하는 판 - `_load_topology` 는 원문의 줄을 그래도 쓴다
    doc["projects"].append({"project_key": "example.org/x", "project_id": shared["project_id"], "clones": [{"path": str(notes), "repo_id": "f" * 16}]})
    registry.write_text(json.dumps(doc), encoding="utf-8")
    from backend import session_state
    assert any(b[1] == "f" * 16 for b in session_state._load_topology()[1])       # 전제 - 거절된 등록부의 원문 줄로도 경로 규칙이 생긴다
    item = items_by_ref(snapshot())["run-r_notes"]
    # 거절된 등록부의 줄이 개인 폴더를 조직 프로젝트로 가리켜도 그 줄로 일을 놓지 않는다(Codex #427 4차 1 과 같은 규칙)
    assert item["project"] is None and item["scope"] == {"kind": "unresolved", "reason": "projects_unreadable"}
    assert task_board.list_view(snapshot(), scope="workspace")["items"] == []


def test_a_refused_registry_row_that_borrows_a_ledger_id_still_does_not_place_a_task(root, scopes_source):
    _, shared = _two_projects(root)
    scopes_source(org_source({shared["project_id"]: ACME}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    known, notes = root / "work" / "known-wt", root / "work" / "my-notes"
    known.mkdir(parents=True)
    notes.mkdir(parents=True)
    ledger = {"schema": 1, "worktrees": {"wt_known": {"path": str(known), "project_id": shared["project_id"]}}}      # 주인이 받는 원장
    (root / "config" / "worktrees.json").write_text(json.dumps(ledger), encoding="utf-8")
    registry = root / "config" / "projects.json"
    doc = json.loads(registry.read_text(encoding="utf-8"))
    doc["schema"] = 2                                          # 주인이 거절하는 등록부 - 그 줄이 원장의 id 를 빌려 개인 폴더를 조직 프로젝트로 가리킨다(Codex #427 5차 1)
    doc["projects"].append({"project_key": "example.org/x", "project_id": shared["project_id"], "clones": [{"path": str(notes), "repo_id": "wt_known"}]})
    registry.write_text(json.dumps(doc), encoding="utf-8")
    write_run(root, "r_notes", workspace=str(notes / "draft"))
    from backend import session_state
    assert any(b[1] == "wt_known" and "my-notes" in b[0].lower() for b in session_state._load_topology()[1])      # 전제 - 거절된 줄로도 규칙이 생긴다
    item = items_by_ref(snapshot())["run-r_notes"]
    assert item["project"] is None and item["scope"] == {"kind": "unresolved", "reason": "projects_unreadable"}
    assert task_board.list_view(snapshot(), scope="workspace")["items"] == []


def test_a_worktree_ledger_path_that_is_not_a_file_is_refused_like_its_owner_does(root, scopes_source, tmp_path):
    scopes_source(org_source({}, [{"id": ORG_ID, "name": "Acme", "workspace": ACME["workspace"]}]))
    (root / "config" / "worktrees.json").mkdir(parents=True)                     # 파일이 아니라 폴더 - 주인(backend/worktrees.py)은 거절한다
    write_run(root, "r_in_worktree", workspace=str(root / "work" / "acme-wt"))
    assert task_board._worktree_ledger_ok(None) is False
    assert items_by_ref(snapshot())["run-r_in_worktree"]["scope"] == {"kind": "unresolved", "reason": "projects_unreadable"}   # Codex #427 6차 1
    other = tmp_path / "elsewhere"
    (other / "config" / "worktrees.json").mkdir(parents=True)
    assert task_board._worktree_ledger_ok(other) is False                       # 다른 뿌리의 같은 꼴도 거절이다


@pytest.mark.parametrize("since", ["0001-01-01T00:00:00", "0001-01-01T00:00:00Z", "9999-12-31T23:59:59", "1969-12-31T23:00:00"])
def test_since_at_the_edges_of_time_is_a_fixed_400_or_a_finite_time_never_a_crash(since):
    try:
        query = task_board.parse_query(since=since)
    except task_board.Invalid as exc:
        assert str(exc) == "since must be an ISO 8601 time"
    else:
        assert isinstance(query["since"], float) and query["since"] == query["since"] and abs(query["since"]) != float("inf")


def test_a_run_with_a_time_windows_cannot_convert_does_not_break_the_board(root):
    write_run(root, "r_old", timestamp="0001-01-01T00:00:00")
    write_run(root, "r_new")
    items = items_by_ref(snapshot())                       # 시각 하나가 보드 전체를 깨지 않는다(Codex #427 7차 1)
    assert {"run-r_old", "run-r_new"} <= set(items)
    assert task_board._epoch(float("nan")) is None and task_board._epoch(10 ** 400) is None and task_board._epoch(12) == 12.0


def test_member_paths_root_posix_preserves_urls_and_parenthesized_fractions():
    """Codex #4 / D4-P3-1: `include_root_posix=True` 는 URL 과 괄호 분수를 보존하면서 단일 성분 루트 POSIX 경로를 가린다."""
    assert task_board.member_paths("https://example.com/?ref=/-draft", include_root_posix=True) == "https://example.com/?ref=/-draft"
    assert task_board.member_paths('"https://example.com/?ref=/-draft"', include_root_posix=True) == '"https://example.com/?ref=/-draft"'
    assert task_board.member_paths("(1)/(2)", include_root_posix=True) == "(1)/(2)"
    assert task_board.member_paths("1/2 and 2026/11 and src/app.py", include_root_posix=True) == "1/2 and 2026/11 and src/app.py"
    assert task_board.member_paths('Moved "/+draft"', include_root_posix=True) == 'Moved "[path]"'
    assert task_board.member_paths("Moved /-draft", include_root_posix=True) == "Moved [path]"
    assert task_board.member_paths("Moved (/privatefile)", include_root_posix=True) == "Moved ([path])"
    assert task_board.member_paths("Moved /privatefile to /opt/example.txt", include_root_posix=True) == "Moved [path] to [path]"
    assert (
        task_board.member_paths('See https://example.com/?ref=/-draft, (1)/(2), "/+draft", /-draft', include_root_posix=True)
        == 'See https://example.com/?ref=/-draft, (1)/(2), "[path]", [path]'
    )
    assert task_board.member_paths("Moved /-draft") == "Moved /-draft"
