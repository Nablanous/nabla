"""에이전트 handoff 기록(`backend/agent_handoffs.py`) — 꼴 · 글 검사 · 합치기 · 상한 · 만료 · 상태 전이 · 대상 자격 · 첫 프롬프트 · 라우터 근거.

요청은 대기 기록 하나일 뿐이다. 여기서는 기록과 판정만 잰다 — 승인 라우트가 터미널을 띄우는 문은 `tests/surface/test_agent_handoffs_api.py`,
Del 의 도구는 `tests/model/test_platform_handoff_tools.py` 가 잰다. 데이터 뿌리는 시험마다의 tmp 이고 실제 CLI · 모델은 부르지 않는다.
"""
from __future__ import annotations

import contextlib
import json
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from backend import agent_handoffs as handoffs
from backend import audit

NOW = datetime(2026, 10, 28, 9, 0, 0, tzinfo=timezone.utc)
CHAT = {"kind": "chat", "chat_id": "chat-1"}
TASK = "Add a dark-mode toggle to the settings page and run the tests"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    return tmp_path


def make(root, *, target="claude", task=TASK, by="agent:del", origin=CHAT, kind="coding", reason="Best coding score here",
         cwd=None, mode="default", route=None, now=NOW):
    return handoffs.create(requested_by=by, origin=origin, target=target, task=task, task_kind=kind, reason=reason, cwd=cwd,
                           permission_mode=mode, route=route, root=root, now=now)


def audit_rows(root, kind=None):
    audit.flush()
    rows = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [row for row in rows if kind is None or row["kind"] == kind]


# ── 만들기 ───────────────────────────────────────────────────────────────────

def test_a_handoff_is_one_pending_record_and_audits_the_head_of_the_task(root):
    long_task = "Refactor the parser. " * 40
    out = make(root, task=long_task, route={"pick": "named", "rank": 1})
    doc = out["handoff"]
    assert out["merged"] is False and doc["state"] == "pending" and doc["id"].startswith("hof_")
    assert set(doc) == {"schema", "id", "requested_by", "origin", "target", "task", "task_kind", "reason", "cwd", "permission_mode", "surface",
                        "route", "state", "created_at", "expires_at", "updated_at"}
    assert doc["created_at"] == "2026-10-28T09:00:00Z" and doc["expires_at"] == "2026-10-29T09:00:00Z"
    assert doc["task"] == long_task.strip() and doc["permission_mode"] == "default" and doc["cwd"] is None
    stored = json.loads((root / "config" / "agent-handoffs" / f"{doc['id']}.json").read_text(encoding="utf-8"))
    assert stored == doc
    rows = audit_rows(root, "agent_handoff.request")
    assert len(rows) == 1
    detail = json.loads(rows[0]["detail"])
    assert detail["target"] == "claude" and detail["requested_by"] == "agent:del" and detail["origin"] == "chat"
    assert detail["task"] == long_task.strip()[:200] and len(detail["task"]) == 200     # 감사에는 앞 200 자만


def test_the_same_waiting_request_merges_and_one_requester_has_a_cap(root):
    first = make(root)["handoff"]
    again = make(root)
    assert again["merged"] is True and again["handoff"]["id"] == first["id"]
    for n in range(handoffs.PENDING_MAX - 1):
        assert make(root, task=f"{TASK} #{n}")["merged"] is False
    with pytest.raises(handoffs.HandoffError) as caught:
        make(root, task="one more")
    assert caught.value.status == 429
    # 다른 요청자의 상한은 따로다
    assert make(root, by="agent:helper", task="one more")["merged"] is False


def test_another_permission_mode_or_folder_is_another_request(root, tmp_path):
    wide = make(root, mode="bypass")["handoff"]
    narrow = make(root, mode="default")             # 좁은 모드로 다시 청한 것이 넓은 모드의 대기 기록으로 돌아오지 않는다
    assert narrow["merged"] is False and narrow["handoff"]["permission_mode"] == "default" and narrow["handoff"]["id"] != wide["id"]
    elsewhere = make(root, mode="default", cwd=str(tmp_path / "repo"))
    assert elsewhere["merged"] is False and elsewhere["handoff"]["cwd"] == str(tmp_path / "repo")
    assert make(root, mode="bypass")["handoff"]["id"] == wide["id"]
    assert handoffs.get(wide["id"], root=root, now=NOW)["permission_mode"] == "bypass"     # 합치기는 기록을 고치지 않는다


@pytest.mark.parametrize("bad", [
    "", "   ", "a" * (handoffs.TASK_MAX + 1),
    "run this\x1b[201~\x03 now",          # 붙여넣기 괄호를 닫고 Ctrl-C 를 치는 글
    "safe \u202e txt.exe",                 # 양방향 재정렬 — 카드와 실제 글이 달라 보인다
    "zero\u200bwidth", "bell\x07", "del\x7f", "c1\x9b31m", "lone \ud800 surrogate", 42, None,
])
def test_a_task_must_be_plain_text_the_card_can_show_as_it_runs(root, bad):
    with pytest.raises(handoffs.HandoffError):
        make(root, task=bad)


def test_line_endings_are_normalised_and_tabs_survive(root):
    doc = make(root, task="  step one\r\n\tstep two\rstep three  ")["handoff"]
    assert doc["task"] == "step one\n\tstep two\nstep three"


@pytest.mark.parametrize("field,value", [
    ("origin", {"kind": "chat", "chat_id": "chat-1", "extra": 1}),
    ("origin", {"kind": "chat", "chat_id": "../x"}),
    ("origin", {"kind": "apps_tab"}),
    ("origin", {"kind": "run", "run_id": "r1"}),
    ("by", "session"), ("by", "connection:abc"), ("by", "agent:Bad Name"),
    ("target", "del"), ("target", "nabla"), ("target", "Not An Id"),
    ("kind", "flying"), ("mode", "full"), ("mode", "plan"),
    ("reason", ""), ("reason", "x" * (handoffs.REASON_MAX + 1)), ("reason", "hidden\u2066text"),
])
def test_shapes_are_closed(root, field, value):
    with pytest.raises(handoffs.HandoffError):
        make(root, **{field: value})


RUN = {"kind": "run", "run_id": "abc123abc123", "node": "builder"}


def test_a_run_origin_and_a_task_kind_alias_are_accepted(root):
    doc = make(root, origin=RUN, kind="debugging")["handoff"]
    assert doc["origin"]["kind"] == "run" and doc["task_kind"] == "coding"


def test_a_run_hands_off_only_to_a_terminal(root):
    """run 이 청하면 받는 자리는 터미널뿐이다(D568) — 대화 옆 칸은 D651 3단계에 걷혀 누구도 청하지 못한다."""
    with pytest.raises(handoffs.HandoffError, match="terminal"):
        handoffs.create(requested_by="agent:claude", origin=RUN, target="claude", task=TASK, task_kind="coding", reason="why",
                        surface=handoffs.CHAT, root=root, now=NOW)
    assert handoffs.list_handoffs(root=root, now=NOW) == []


def test_a_side_chat_is_no_longer_a_place_to_hand_off_to(root):
    """대화 칸(`surface: chat`, D604)은 Nabla 의 채팅 턴과 함께 걷었다(D651 3단계) - 대화가 청해도 받는 자리는 터미널뿐이다. 기록은 남지 않는다."""
    with pytest.raises(handoffs.HandoffError, match="surface must be 'terminal'") as refused:
        handoffs.create(requested_by="agent:del", origin=CHAT, target="claude", task=TASK, task_kind="coding", reason="why",
                        surface=handoffs.CHAT, root=root, now=NOW)
    assert refused.value.status == 400
    assert handoffs.list_handoffs(root=root, now=NOW) == []


def test_the_list_filters_by_where_the_request_came_from(root):
    """Inbox 는 run 이 청한 것만 읽는다(`origin=run`) — 대화의 카드는 그 대화의 것을 읽는다."""
    chat = make(root)["handoff"]
    run = make(root, origin=RUN, by="agent:claude")["handoff"]
    assert [d["id"] for d in handoffs.list_handoffs(origin_kind="run", root=root, now=NOW)] == [run["id"]]
    assert [d["id"] for d in handoffs.list_handoffs(origin_kind="chat", root=root, now=NOW)] == [chat["id"]]
    with pytest.raises(handoffs.HandoffError):
        handoffs.list_handoffs(origin_kind="connection", root=root, now=NOW)


# ── 만료 · 상태 전이 ───────────────────────────────────────────────────────────

def test_a_waiting_handoff_expires_when_it_is_read_after_a_day(root):
    doc = make(root)["handoff"]
    later = NOW + timedelta(seconds=handoffs.TTL_SEC + 1)
    assert handoffs.get(doc["id"], root=root, now=later)["state"] == "expired"
    assert len(audit_rows(root, "agent_handoff.expire")) == 1
    with pytest.raises(handoffs.HandoffError) as caught:
        handoffs.begin_start(doc["id"], session="sess1234abcd", cwd=None, root=root, now=later)
    assert caught.value.status == 409 and "expired" in str(caught.value)


def test_a_failed_handoff_can_be_tried_again_only_inside_the_same_window(root):
    doc = make(root)["handoff"]
    first = handoffs.begin_start(doc["id"], session="s1", cwd=None, root=root, now=NOW)
    handoffs.finish_start(doc["id"], attempt=first["attempt"], failure="http_400", failure_text="spawn failed", root=root, now=NOW)
    inside = NOW + timedelta(seconds=handoffs.TTL_SEC - 1)
    assert handoffs.get(doc["id"], root=root, now=inside)["state"] == "failed"
    later = NOW + timedelta(seconds=handoffs.TTL_SEC + 1)
    expired = handoffs.get(doc["id"], root=root, now=later)
    assert expired["state"] == "expired" and expired["failure"] == "http_400"
    with pytest.raises(handoffs.HandoffError) as caught:            # 며칠 묵은 실패 기록의 Try again 은 띄우지 못한다
        handoffs.begin_start(doc["id"], session="s2", cwd=None, root=root, now=later)
    assert caught.value.status == 409 and "expired" in str(caught.value)
    assert [row["kind"] for row in audit_rows(root)][-1] == "agent_handoff.expire"


def test_the_clock_is_read_after_the_lock_so_waiting_for_it_cannot_outlive_the_window(root, monkeypatch):
    doc = make(root)["handoff"]
    clock = {"at": NOW + timedelta(seconds=handoffs.TTL_SEC - 1)}          # Approve 가 들어올 때는 기한 안이다
    real_locked = handoffs._locked

    @contextlib.contextmanager
    def slow_lock(base):
        clock["at"] = NOW + timedelta(seconds=handoffs.TTL_SEC + 1)        # 잠금을 기다리는 사이에 기한이 지난다
        with real_locked(base):
            yield

    monkeypatch.setattr(handoffs, "_now", lambda now=None: now if now is not None else clock["at"])
    monkeypatch.setattr(handoffs, "_locked", slow_lock)
    with pytest.raises(handoffs.HandoffError) as caught:
        handoffs.begin_start(doc["id"], session="s1", cwd=None, root=root)
    assert caught.value.status == 409 and "expired" in str(caught.value)
    assert handoffs.get(doc["id"], root=root)["state"] == "expired"


def test_approve_moves_a_waiting_record_to_starting_exactly_once(root):
    doc = make(root)["handoff"]
    started = handoffs.begin_start(doc["id"], session="sess1234abcdefgh", cwd="C:/work/repo", root=root, now=NOW)
    assert started["state"] == "starting" and started["decided_by"] == "sess1234" and started["cwd_used"] == "C:/work/repo"
    with pytest.raises(handoffs.HandoffError) as caught:            # 두 번째 Approve(다른 창 · 두 번 누름)는 띄우지 못한다
        handoffs.begin_start(doc["id"], session="other", cwd=None, root=root, now=NOW)
    assert caught.value.status == 409
    assert len(started["attempt"]) == 32
    done = handoffs.finish_start(doc["id"], attempt=started["attempt"], terminal_id="t-42", root=root, now=NOW)
    assert done["state"] == "started" and done["terminal_id"] == "t-42" and done["started_at"] == "2026-10-28T09:00:00Z"
    kinds = [row["kind"] for row in audit_rows(root)]
    assert kinds == ["agent_handoff.request", "agent_handoff.approve", "agent_handoff.start"]
    with pytest.raises(handoffs.HandoffError):                         # 시작된 것은 취소 · 다시 승인할 수 없다(터미널은 그 칸이 멈춘다)
        handoffs.cancel(doc["id"], by={"by": "session", "session": "s"}, root=root, now=NOW)


def test_a_failed_start_keeps_a_short_reason_and_can_be_tried_again(root):
    doc = make(root)["handoff"]
    first = handoffs.begin_start(doc["id"], session="s1", cwd=None, root=root, now=NOW)
    failed = handoffs.finish_start(doc["id"], attempt=first["attempt"], failure="http 409!",
                                   failure_text="no\x1b[31m terminal " + "x" * 400, root=root, now=NOW)
    assert failed["state"] == "failed" and failed["failure"] == "http_409_"
    assert "\x1b" not in failed["failure_text"] and len(failed["failure_text"]) <= handoffs.FAILURE_MAX
    again = handoffs.begin_start(doc["id"], session="s2", cwd=None, root=root, now=NOW)
    assert again["state"] == "starting" and "failure" not in again and "failure_text" not in again
    assert again["attempt"] != first["attempt"]                       # 승인마다 새 시작 시도
    with pytest.raises(ValueError):
        handoffs.finish_start(doc["id"], attempt=again["attempt"], root=root, now=NOW)


def test_a_late_result_of_an_earlier_start_cannot_land_on_a_newer_approval(root):
    """첫 시작이 120 초를 넘겨 `interrupted` 로 닫히고 다시 승인된 뒤 첫 시도가 끝나도, 그 터미널 · 실패는 두 번째 승인의 기록에 적히지 않는다."""
    doc = make(root)["handoff"]
    slow = handoffs.begin_start(doc["id"], session="first-person", cwd="C:/work/old", root=root, now=NOW)
    late = NOW + timedelta(seconds=handoffs.STARTING_STALE_SEC + 1)
    assert handoffs.get(doc["id"], root=root, now=late)["failure"] == "interrupted"
    fresh = handoffs.begin_start(doc["id"], session="second-person", cwd="C:/work/new", root=root, now=late)
    for result in ({"terminal_id": "t-old"}, {"failure": "http_500", "failure_text": "late failure"}):
        with pytest.raises(handoffs.HandoffError) as caught:
            handoffs.finish_start(doc["id"], attempt=slow["attempt"], root=root, now=late, **result)
        assert caught.value.status == 409 and "newer approval" in str(caught.value)
    current = handoffs.get(doc["id"], root=root, now=late)
    assert current["state"] == "starting" and current["attempt"] == fresh["attempt"] and "terminal_id" not in current
    done = handoffs.finish_start(doc["id"], attempt=fresh["attempt"], terminal_id="t-new", root=root, now=late)
    assert done["terminal_id"] == "t-new" and done["decided_by"] == "second-p" and done["cwd_used"] == "C:/work/new"


def test_a_start_interrupted_by_a_crash_turns_failed_after_the_stale_window(root):
    doc = make(root)["handoff"]
    handoffs.begin_start(doc["id"], session="s1", cwd=None, root=root, now=NOW)
    soon = NOW + timedelta(seconds=handoffs.STARTING_STALE_SEC - 1)
    assert handoffs.get(doc["id"], root=root, now=soon)["state"] == "starting"
    late = NOW + timedelta(seconds=handoffs.STARTING_STALE_SEC + 1)
    assert handoffs.get(doc["id"], root=root, now=late)["failure"] == "interrupted"


def test_cancel_closes_waiting_records_with_the_persons_note(root):
    doc = make(root)["handoff"]
    with pytest.raises(handoffs.HandoffError):
        handoffs.cancel(doc["id"], by={"by": "session", "session": "s"}, note="bad\x1bnote", root=root, now=NOW)
    closed = handoffs.cancel(doc["id"], by={"by": "session", "session": "sess9999zz"}, note="  not now  ", root=root, now=NOW)
    assert closed["state"] == "cancelled" and closed["note"] == "not now" and closed["decided_by"] == "sess9999"
    with pytest.raises(handoffs.HandoffError) as caught:
        handoffs.cancel(doc["id"], by={"by": "session"}, root=root, now=NOW)
    assert caught.value.status == 409
    assert handoffs.list_handoffs(chat_id="chat-1", states=["pending"], root=root, now=NOW) == []
    assert [d["id"] for d in handoffs.list_handoffs(chat_id="chat-1", root=root, now=NOW)] == [doc["id"]]
    assert handoffs.list_handoffs(chat_id="other-chat", root=root, now=NOW) == []


def test_unknown_or_malformed_ids_are_not_found(root):
    assert handoffs.get("hof_" + "0" * 32, root=root) is None
    assert handoffs.get("../hof_x", root=root) is None
    with pytest.raises(handoffs.HandoffError) as caught:
        handoffs.begin_start("hof_" + "0" * 32, session="s", cwd=None, root=root)
    assert caught.value.status == 404


def test_view_says_whether_the_terminal_is_still_alive(root, monkeypatch):
    from backend.terminal import registry as term_registry

    doc = make(root)["handoff"]
    assert "terminal" not in handoffs.view(doc)

    class Alive:
        alive = True

    monkeypatch.setattr(term_registry, "get", lambda sid: Alive() if sid == "t-live" else None)
    assert handoffs.view({**doc, "terminal_id": "t-live"})["terminal"] == {"id": "t-live", "alive": True}
    assert handoffs.view({**doc, "terminal_id": "t-gone"})["terminal"] == {"id": "t-gone", "alive": False}


# ── 폴더 ─────────────────────────────────────────────────────────────────────

def test_the_folder_must_be_a_local_git_work_tree(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    assert handoffs.resolve_cwd(str(repo)) == str(repo.resolve())
    assert handoffs.resolve_cwd(None) is None and handoffs.resolve_cwd("  ") is None
    plain = tmp_path / "plain"
    plain.mkdir()
    for bad in (str(plain), "relative/path", "\\\\server\\share\\repo", "//server/share", str(tmp_path / "missing"),
                str(repo) + "\n", 7):
        with pytest.raises(handoffs.HandoffError):
            handoffs.resolve_cwd(bad)


# ── 대상 ─────────────────────────────────────────────────────────────────────

AGENTS = {
    "claude": ({"id": "claude", "runtime": "cli"}, {"launch": ["claude"], "inject": "argv", "yolo": ["--dangerously-skip-permissions"]}),
    "opencode": ({"id": "opencode", "runtime": "cli"}, {"launch": ["opencode"], "inject": "flag-prompt", "yolo": None}),
    "kimi": ({"id": "kimi", "runtime": "cli"}, {"launch": ["kimi"], "inject": "stdin-after-start", "yolo": ["--yolo"]}),
    "off": ({"id": "off", "runtime": "cli", "enabled": False}, {"launch": ["off"], "inject": "argv"}),
    "endpoint": ({"id": "endpoint", "runtime": "cli", "custom": True}, {"launch": ["claude"], "inject": "argv"}),
    "api": ({"id": "api", "runtime": "openai_compat"}, None),
    # 러너의 판정 — Builder Studio 프로필 · 실행 거절 · 권한 상한(`harness.permission`)
    "profile": ({"id": "profile", "runtime": "cli", "profile": True}, {"launch": ["claude"], "inject": "argv", "yolo": ["--y"]}),
    "unbound": ({"id": "unbound", "runtime": "cli", "refusal": "Needs an account"}, {"launch": ["claude"], "inject": "argv"}),
    "planner": ({"id": "planner", "runtime": "cli", "harness": {"permission": "plan"}},
                {"launch": ["claude"], "inject": "argv", "yolo": ["--y"]}),
    "editor": ({"id": "editor", "runtime": "cli", "harness": {"permission": "edits"}},
               {"launch": ["claude"], "inject": "argv", "yolo": ["--y"]}),
    "fuller": ({"id": "fuller", "runtime": "cli", "harness": {"permission": "full"}},
               {"launch": ["claude"], "inject": "argv", "yolo": ["--y"]}),
}


@pytest.fixture
def fake_roster(monkeypatch):
    from backend import agent_specs, roster

    monkeypatch.setattr(roster, "is_custom_spec", lambda doc: bool(doc.get("profile")))
    monkeypatch.setattr(agent_specs, "run_refusal", lambda doc: doc.get("refusal"))
    monkeypatch.setattr(roster, "get_agent", lambda aid: dict(AGENTS[aid][0]) if aid in AGENTS else None)
    monkeypatch.setattr(roster, "model_entry", lambda doc: {"custom": True} if doc.get("custom") else {"id": doc["id"]})
    monkeypatch.setattr(roster, "on_custom_endpoint", lambda entry: bool(entry and entry.get("custom")))
    monkeypatch.setattr(roster, "command_of", lambda doc: doc["id"])
    monkeypatch.setattr(roster, "harness_row", lambda doc, entry=None, cmd=None: AGENTS[doc["id"]][1])
    monkeypatch.setattr(roster, "has_terminal", lambda doc, entry=None, cmd=None: bool(AGENTS[doc["id"]][1]))


@pytest.mark.parametrize("agent,mode,expected", [
    ("claude", "default", None), ("claude", "bypass", None), ("opencode", "default", None),
    ("opencode", "bypass", "approval-bypass"), ("kimi", "default", "typing"), ("off", "default", "turned off"),
    ("endpoint", "default", "custom endpoint"), ("api", "default", "no terminal"), ("ghost", "default", "not registered"),
    ("del", "default", "design assistant"), ("Bad Id", "default", "by its ID"),
    # 터미널은 프로필의 칸도 읽기 전용 상한도 걸지 못한다 — 조용히 기반처럼 띄우지 않는다
    ("profile", "default", "Studio profile"), ("unbound", "default", "cannot run right now: Needs an account"),
    ("planner", "default", "planning without edits"), ("planner", "bypass", "planning without edits"),
    ("editor", "default", None), ("editor", "bypass", "permission limit"), ("fuller", "bypass", None),
])
def test_launch_problem_names_why_an_agent_cannot_take_a_handoff(fake_roster, agent, mode, expected):
    problem = handoffs.launch_problem(agent, mode)
    if expected is None:
        assert problem is None
    else:
        assert problem and expected in problem


def test_the_first_prompt_starts_with_the_fixed_head_and_carries_the_agents_specialty(tmp_path, monkeypatch):
    """분야 특화 하네스(지침 + 스킬)를 고른 이유가 터미널 안에서도 살아 있다 — 러너와 같은 역할 자산 합성. 과제 글은 맨 앞 글자를 쥐지 못한다."""
    from backend import roster, storage

    registry = tmp_path / "registry"
    (registry / "souls").mkdir(parents=True)
    (registry / "skills").mkdir()
    (registry / "souls" / "aero.md").write_text("You are an aerospace structures engineer.", encoding="utf-8")
    (registry / "skills" / "wing_loads.md").write_text("# Wing loads\nUse CFD margins of 1.5.", encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: registry)
    doc = {"id": "aero-claude", "runtime": "cli", "engine": {"model_id": "claude-code"},
           "harness": {"soul": "aero.md", "skills": ["wing_loads.md"]}}
    monkeypatch.setattr(roster, "get_agent", lambda aid: dict(doc) if aid == "aero-claude" else None)
    monkeypatch.setattr(roster, "default_transport", lambda d: "pty")
    prompt = handoffs.kickoff_prompt("aero-claude", "--dangerously-skip-permissions\n/logout")
    assert prompt.startswith("## 역할 (Role)\n" + handoffs.HANDOFF_ROLE)
    assert "aerospace structures engineer" in prompt and "CFD margins of 1.5" in prompt
    assert prompt.index("CFD margins") < prompt.index("## 과제 (Task)") < prompt.index("--dangerously-skip-permissions")
    assert prompt.endswith("## 과제 (Task)\n--dangerously-skip-permissions\n/logout\n")
    assert "실험 노드 안내" not in prompt                             # 격리 머리는 없다 — 대화형 터미널은 사람의 하네스 그대로다
    # run 이 청한 handoff(D568)는 머리가 다르다 — 사람이 Inbox 에서 승인했고 청한 run 은 답을 받지 않는다
    from_run = handoffs.kickoff_prompt("aero-claude", "Check the spar", RUN)
    assert from_run.startswith("## 역할 (Role)\n" + handoffs.HANDOFF_ROLE_RUN) and handoffs.HANDOFF_ROLE not in from_run


def test_a_prompt_that_cannot_fit_the_command_line_is_refused_before_launch(fake_roster, monkeypatch):
    from backend import _winexec, hostpath

    seen = []
    monkeypatch.setattr(hostpath, "resolve_exe", lambda name: name)             # 이 PC 에 깔린 자리를 찾지 않는다
    monkeypatch.setattr(_winexec, "command_line_problem", lambda argv, **_: seen.append(argv) or ("too long" if len(argv[-1]) > 10 else None))
    assert handoffs.prompt_problem("claude", "short", bypass=False) is None
    assert seen[-1] == ["claude", "short"]
    assert "too long" in handoffs.prompt_problem("claude", "a much longer prompt", bypass=True)
    assert seen[-1] == ["claude", "--dangerously-skip-permissions", "a much longer prompt"]
    assert "typing" in handoffs.prompt_problem("kimi", "x", bypass=False)


def test_a_wsl_agent_is_measured_as_it_starts_inside_wsl(fake_roster, monkeypatch):
    """WSL 의 CLI 는 `wsl.exe` 로 뜨고 Windows 의 턴 훅을 받지 않는다 - 재는 명령도 그렇다. 실행 파일을 모르면 띄우기 전에 거절한다."""
    from backend import _winexec, agent_catalog, hostpath

    seen = []
    monkeypatch.setenv("NABLA_API_BASE", "http://127.0.0.1:8123")
    monkeypatch.setattr(hostpath, "resolve_exe", lambda name: name)
    monkeypatch.setattr(_winexec, "command_line_problem", lambda argv, **_: seen.append(argv) and None)
    assert handoffs.prompt_problem("claude", "short", bypass=False) is None
    assert seen[-1][0] == "claude" and "http://127.0.0.1:8123" in seen[-1][2]    # Windows 의 claude 는 턴 훅과 함께 잰다
    row = AGENTS["claude"][1]
    monkeypatch.setitem(AGENTS, "claude", ({"id": "claude", "engine": {"wsl_distro": "Ubuntu", "command": "/usr/bin/claude"}}, row))
    assert handoffs.prompt_problem("claude", "short", bypass=False) is None
    assert seen[-1] == ["wsl.exe", "-d", "Ubuntu", "--exec", "/usr/bin/claude", "short"]
    monkeypatch.setitem(AGENTS, "claude", ({"id": "claude", "engine": {"wsl_distro": "Ubuntu"}}, row))
    monkeypatch.setattr(agent_catalog, "_wsl_paths", lambda distro, commands: ({}, None))
    assert "no terminal to open" in handoffs.prompt_problem("claude", "short", bypass=False)


# ── 라우터 근거 ───────────────────────────────────────────────────────────────

def _cell(agent, rank, *, score=None, n=0, submodel="m1", tier="public"):
    return {"rank": rank, "agent_id": agent, "model_id": submodel, "submodel": submodel, "effort": "high", "tier": tier,
            "metric": "coding_index" if score is not None else None, "score": score, "source": "epoch" if score is not None else None,
            "as_of": "2026-10-01" if score is not None else None,
            "outcomes": {"n": n, "state": "measured" if n else "none", "first_review_clean": {"rate": 0.9} if n else {}},
            "why": [f"why {agent} {rank}", "second", "third", "fourth"]}


def test_candidates_fold_router_cells_per_agent_and_attach_the_specialty_card(fake_roster, monkeypatch):
    from backend import agent_profiles, assignment, roster

    calls = {}

    def route(kind, **kwargs):
        calls.update(kind=kind, **kwargs)
        return {"metric": "coding_index", "source": "epoch",
                "candidates": [_cell("claude", 1, score=71.5, n=12), _cell("del", 2, score=60), _cell("claude", 3, score=40, submodel="m2"),
                               _cell("opencode", 4), _cell("kimi", 5, score=30)],
                "excluded": [{"agent_id": "off", "reason": "disabled"}, {"agent_id": "claude", "reason": "agent_mismatch"},
                             {"agent_id": "ghost", "reason": "not_installed", "detail": "Not installed on this computer"}]}

    monkeypatch.setattr(agent_profiles, "snapshot_data", lambda: {"snap": True})
    monkeypatch.setattr(assignment, "recommend_route", route)
    monkeypatch.setattr(agent_profiles, "list_profiles", lambda snapshot=None: [{"agent_id": "claude", "persona": {}, "skills": {}}])

    def project(profile, audience, *, sections=None):
        assert audience == "agent" and sections == ["persona", "skills"]
        return {"persona": {"summary": "Claude with aerospace notes", "declared_task_kinds": ["coding", "reasoning"],
                            "private_instructions": True, "soul_text": "never shown"},
                "skills": {"agent_skills": ["wing_loads.md"], "hidden_count": 2}}

    monkeypatch.setattr(agent_profiles, "project", project)
    monkeypatch.setattr(roster, "get_agent", lambda aid: {**AGENTS[aid][0], "name": aid.title()} if aid in AGENTS else None)
    found = handoffs.candidates("code_review", skills=["wing_loads.md", "  "])
    assert calls["kind"] == "coding" and calls["audience"] == "agent" and calls["persist_cache"] is False
    assert calls["needs"] == {"skills": ["wing_loads.md"]} and calls["snapshot"] == {"snap": True}
    assert [row["agent_id"] for row in found["candidates"]] == ["claude", "opencode", "kimi"]   # 에이전트마다 가장 높은 칸 하나 · Del 은 빠진다
    claude, opencode, kimi = found["candidates"]
    assert claude["rank"] == 1 and claude["model"] == "m1" and claude["benchmark"] == {
        "metric": "coding_index", "score": 71.5, "source": "epoch", "as_of": "2026-10-01"}
    assert claude["outcomes"] == {"n": 12, "state": "measured", "first_review_clean": 0.9} and len(claude["why"]) == handoffs.WHY_MAX
    assert claude["specialty"] == {"summary": "Claude with aerospace notes", "task_kinds": ["coding", "reasoning"], "declares_task": True,
                                   "instructions": True, "skills": ["wing_loads.md"], "hidden_skills": 2}
    assert claude["handoff"] == "ok" and claude["permission_modes"] == ["default", "bypass"]
    assert opencode["benchmark"] is None and opencode["outcomes"] is None and opencode["specialty"] is None   # 못 잰 것은 모름이다
    assert opencode["permission_modes"] == ["default"]
    # 순위는 접은 줄 사이의 자리다 — 라우터 칸의 4 · 5 위가 아니라 에이전트 셋 중 2 · 3 위(분모 `ranked` 와 같은 집합)
    assert [row["rank"] for row in found["candidates"]] == [1, 2, 3]
    assert handoffs.evidence_for(found, "opencode", pick="named")["rank"] == 2
    assert kimi["handoff"].startswith("This agent takes its first task by typing") and kimi["permission_modes"] == []
    assert found["unavailable"] == [{"agent_id": "off", "reason": "disabled"},
                                    {"agent_id": "ghost", "reason": "Not installed on this computer"}]
    assert "soul_text" not in json.dumps(found)

    named = handoffs.evidence_for(found, "claude", pick="named")
    assert named["pick"] == "named" and named["rank"] == 1 and named["ranked"] == 3 and named["specialty"]["instructions"] is True
    assert handoffs.evidence_for(found, "ghost", pick="named")["unranked"] == "Not installed on this computer"
    assert handoffs.evidence_for(found, "nobody", pick="routed")["unranked"].startswith("The router has no ranking")


def test_candidates_offer_only_the_modes_a_permission_limit_allows(fake_roster, monkeypatch):
    from backend import agent_profiles, assignment

    monkeypatch.setattr(agent_profiles, "snapshot_data", lambda: {})
    monkeypatch.setattr(agent_profiles, "list_profiles", lambda snapshot=None: [])
    monkeypatch.setattr(assignment, "recommend_route", lambda kind, **kw: {
        "candidates": [_cell("editor", 1), _cell("planner", 2), _cell("fuller", 3), _cell("profile", 4)], "excluded": []})
    editor, planner, fuller, profile = handoffs.candidates("coding")["candidates"]
    assert editor["handoff"] == "ok" and editor["permission_modes"] == ["default"]          # edits 상한 — 승인 우회는 없다
    assert planner["handoff"].startswith("This agent is limited to planning") and planner["permission_modes"] == []
    assert fuller["handoff"] == "ok" and fuller["permission_modes"] == ["default", "bypass"]
    assert profile["handoff"].startswith("This agent is a Studio profile") and profile["permission_modes"] == []


def test_candidates_turn_router_refusals_and_bad_skills_into_handoff_errors(monkeypatch):
    from backend import agent_profiles, assignment

    monkeypatch.setattr(agent_profiles, "snapshot_data", lambda: {})

    def refuse(kind, **kwargs):
        raise ValueError("Unknown audience")

    monkeypatch.setattr(assignment, "recommend_route", refuse)
    with pytest.raises(handoffs.HandoffError):
        handoffs.candidates("coding")
    with pytest.raises(handoffs.HandoffError):
        handoffs.candidates("coding", skills="wing_loads.md")
    with pytest.raises(handoffs.HandoffError):
        handoffs.candidates("dancing")
