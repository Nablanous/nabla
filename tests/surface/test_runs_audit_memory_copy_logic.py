"""Runs · Activity · Memory 의 글을 정하는 순수 판정 — `frontend/src/lib/{runsCopy,auditCopy,memoryCopy,fullWhen}.js` 를 node 로 불러 표로 잰다(UI8 S65 · S66 · S67).

id · 열거 값 · 열쇠(`agent:<id>` · `run_start`)가 늘 보이는 자리에서 사람 말로 바뀌는지, 서버가 주는 값(거르기 option 의 value)은 그대로인지, 모르는 값이
화면을 죽이지 않는지를 본다. 화면(JSX)은 Playwright 스펙(audit-activity · memory-tab · v3-ui · spend-approval …)이 잰다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

LIB = REPO_ROOT / "frontend" / "src" / "lib"
MODULES = {"audit": LIB / "auditCopy.js", "memory": LIB / "memoryCopy.js", "runs": LIB / "runsCopy.js", "outcome": LIB / "runOutcome.js", "when": LIB / "fullWhen.js"}
EN_DASH = chr(0x2013)          # 이 저장소는 en dash 를 금지한다 - 부정 단언에서도 글자를 소스에 적지 않는다

# 함수면 부르고 상수면 값을 돌려준다. 인자가 {"$error": {...}} 이면 그 칸을 가진 Error 로 만든다(api.js 의 J 가 만드는 모양 - status · code).
# {"$lookup": {id: 이름}} 은 에이전트 이름을 찾는 함수로, {"$throws": true} 는 던지는 함수로 만든다.
RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [pathsJson, callsPath] = process.argv.slice(2)
const paths = JSON.parse(pathsJson)
const mods = {}
for (const [key, p] of Object.entries(paths)) mods[key] = await import(pathToFileURL(p).href)
const revive = (v) => {
  if (v && typeof v === 'object' && !Array.isArray(v)) {
    if ('$error' in v) { const { message, ...rest } = v.$error; return Object.assign(new Error(message), rest) }
    if ('$lookup' in v) return (id) => v.$lookup[id]
    if ('$throws' in v) return () => { throw new Error('lookup exploded') }
    return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, revive(x)]))
  }
  return Array.isArray(v) ? v.map(revive) : v
}
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([key, name, args]) => {
  const value = mods[key][name]
  return (typeof value === 'function' ? value(...args.map(revive)) : value) ?? null
})))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls):
    runner = tmp_path / "copy-logic.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[key, name, args] for key, name, args in calls], ensure_ascii=False), encoding="utf-8")
    paths = json.dumps({key: str(path) for key, path in MODULES.items()})
    proc = subprocess.run([_node(), str(runner), paths, str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


# 예전 화면의 거르기 목록 그대로 - 서버(`GET /api/audit?kind=`)에 가는 열쇠라 순서도 값도 바뀌면 안 된다
LEGACY_KINDS = [
    "run_start", "run_end", "node_start", "node_end", "tool", "approval_decided", "task_created", "task_approved", "task_rejected",
    "task_auto_started", "task_started", "task_end", "task_expired", "task_request_stale", "policy_saved", "policy_warning",
    "connection_saved", "personal_agent_saved", "notification_channel_saved", "notification_sent", "notification_failed",
    "token_rotated", "login", "logout",
]
LEGACY_LABELS = [
    "Run started", "Run ended", "Node started", "Node ended", "Tool used", "Approval decided", "Task created", "Task approved",
    "Task rejected", "Task started automatically", "Task started", "Task ended", "Task request expired", "Task request out of date",
    "Policy saved", "Policy warning", "Connection saved", "Personal agent saved", "Notification channel saved", "Notification sent",
    "Notification failed", "Token rotated", "Signed in", "Signed out",
]


# ── Activity ────────────────────────────────────────────────────────────────

def test_the_activity_filter_keeps_its_server_values_and_shows_plain_words(tmp_path):
    out = _js(tmp_path, ("audit", "KIND_VALUES", []), ("audit", "KIND_OPTIONS", []), ("audit", "CATEGORY_OPTIONS", []))
    assert out[0] == LEGACY_KINDS                                                    # 값 · 순서가 예전 그대로
    assert [o["value"] for o in out[1]] == LEGACY_KINDS
    assert [o["label"] for o in out[1]] == LEGACY_LABELS                             # 보이는 글만 바뀌었다
    assert out[2] == [{"value": "delete", "label": "Delete"}, {"value": "external_send", "label": "External send"},
                      {"value": "payment", "label": "Payment"}, {"value": "credential_use", "label": "Credential used"}]


def test_every_real_kind_the_server_writes_has_a_hand_written_label(tmp_path):
    """`backend/` 가 실제로 쓰는 종류 - 풀어 쓴 키(`Spend approved`)가 아니라 손으로 쓴 사람 말이 나와야 한다."""
    real = ["task_start_refused", "connection_key_issued", "connection_key_rotated", "connection_key_revoked", "automation_deleted",
            "team_draft_saved", "tracking_settings_saved", "spend_policy_saved", "spend_approved", "spend_denied",
            "spend_billing_declared", "spend_bound_saved", "spend_mismatch", "spend_approval_requested", "spend_overrun", "memory_saved",
            "memory_forgotten", "memory_status", "task.withdrawn", "run.started", "tool.call", "approval.decided", "pr.merged",
            "personal_agent_removed", "memory_locked", "memory_unlocked", "memory_access_asked", "memory_access_decided", "memory_locked_read"]
    labels = _js(tmp_path, *[("audit", "kindLabel", [k]) for k in real])
    assert labels == ["Task start refused", "Connection key issued", "Connection key rotated", "Connection key revoked", "Routine deleted",
                      "Team draft saved", "Tracking settings saved", "Spend policy saved", "Cost approved", "Cost rejected",
                      "Billing type changed", "Output cap saved", "Cost mismatch", "Cost approval requested", "Spend overrun", "Memory saved",
                      "Memory deleted", "Memory status changed", "Task withdrawn", "Run started", "Tool used", "Approval decided",
                      "Pull request merged", "Personal agent removed", "Memory locked", "Memory unlocked", "Asked to read a locked memory",
                      "Memory request answered", "Locked memory read"]
    old_row = _js(tmp_path, ("audit", "kindLabel", ["team_draft_saved"]))              # D501: 이미 쓰인 감사 행의 옛 종류 이름도 같은 사람 말로 읽는다
    assert old_row == ["Team draft saved"]
    for label in labels + LEGACY_LABELS:
        assert EN_DASH not in label and "_" not in label and "." not in label and label == label.strip() and len(label) <= 40, label


def test_an_unknown_kind_is_spelled_out_and_never_throws(tmp_path):
    odd = ["something_new_happened", "checkpoint.created", "WatchStarted", "a-b_c.d", "", None, 5, {"x": 1}, ["run_start"], "constructor", "__proto__", "  "]
    out = _js(tmp_path, *[("audit", "kindLabel", [k]) for k in odd])
    assert out[:4] == ["Something new happened", "Checkpoint created", "Watch started", "A b c d"]
    assert out[4:9] == ["Activity"] * 5                                          # 키가 없거나 문자열이 아니면 Activity
    assert out[9] == "Constructor" and out[10] == "Proto"                          # 객체 프로토타입의 이름이 표 조회를 속이지 않는다
    assert out[11] == "Activity"


def test_categories_and_decisions_read_as_words(tmp_path):
    out = _js(tmp_path,
              ("audit", "categoryLabel", ["external_send"]), ("audit", "categoryLabel", ["credential_use"]), ("audit", "categoryLabel", ["something_else"]),
              ("audit", "categoryLabel", [None]),
              ("audit", "decisionLabel", ["tracked"]), ("audit", "decisionLabel", ["allowed"]), ("audit", "decisionLabel", ["denied"]),
              ("audit", "decisionLabel", ["needs_review"]), ("audit", "decisionLabel", [None]))
    assert out == ["External send", "Credential used", "Something else", "", "Logged", "Allowed", "Denied", "Needs review", ""]


def test_a_summary_that_only_repeats_the_kind_or_an_id_is_left_out_of_the_row(tmp_path):
    rows = [{"kind": "run_end", "summary": "run_end: e156f9599ff7"}, {"kind": "node.started", "summary": "node_start: claude-code"}, {"kind": "logout", "summary": "Signed out"},
            {"kind": "tool", "summary": "delete_file C:\\work\\a.txt"}, {"kind": "login", "summary": "Signed in with Google"}, {"kind": "task_approved", "summary": "Task approved: Ada"},
            {"kind": "tool", "summary": None}, None]
    out = _js(tmp_path, *[("audit", "summaryLine", [row]) for row in rows])
    assert out == ["", "", "", "delete_file C:\\work\\a.txt", "Signed in with Google", "Task approved: Ada", "", ""]


def test_the_actor_is_a_name_never_a_session_id(tmp_path):
    names = {"$lookup": {"claude-code": "Claude Code", "hub-claude": "Hub Claude"}}
    out = _js(tmp_path,
              ("audit", "actorLabel", [{"agent": "claude-code", "actor": {"type": "agent", "id": "x"}}, names]),     # 로스터가 아는 이름
              ("audit", "actorLabel", [{"agent": "my_new_agent"}, names]),                                           # 모르면 id 를 사람 글자로 푼다
              ("audit", "actorLabel", [{"actor": {"type": "agent", "id": "hub-claude"}}, names]),
              ("audit", "actorLabel", [{"actor": {"type": "agent"}}, names]),
              ("audit", "actorLabel", [{"actor": {"type": "session", "id": "3fa9c2d1"}}, names]),
              ("audit", "actorLabel", [{"actor": {"type": "token", "id": "token"}}, names]),
              ("audit", "actorLabel", [{"actor": {"type": "tailnet", "id": "tailnet"}}, names]),
              ("audit", "actorLabel", [{"actor": {"type": "connection", "id": "grok-bot"}}, names]),
              ("audit", "actorLabel", [{"actor": {"type": "connection"}}, names]),
              ("audit", "actorLabel", [{"actor": {"type": "system", "id": "cli"}}, names]),
              ("audit", "actorLabel", [{"actor": {"type": "system", "id": "runner"}}, names]),
              ("audit", "actorLabel", [{"actor": {"type": "robot_vacuum", "id": "r2"}}, names]),
              ("audit", "actorLabel", [{}, names]),
              ("audit", "actorLabel", [None]),
              ("audit", "actorLabel", [{"agent": "claude-code"}, {"$throws": True}]),                                # 이름 찾기가 던져도 id 를 푼 글자
              ("audit", "actorLabel", [{"agent": 7, "actor": "session"}]))
    assert out == ["Claude Code", "My New Agent", "Hub Claude", "An agent", "Browser session", "API token", "Tailscale",
                   "Connection grok-bot", "A connection", "Command line", "Nabla", "Robot vacuum", "Nabla", "Nabla", "Claude Code", "Nabla"]
    for label in out:
        assert not re.search(r"[0-9a-f]{8}", label), label


def test_a_member_is_named_when_the_server_knows_the_name_and_is_just_a_member_when_it_does_not(tmp_path):
    """`audit_api._named` 는 읽을 때 member actor 에 `name` 을 붙인다 - 사람 파일이 모르는 사람은 이름이 없다. 이름은 믿지 않는 글이라 숨은 글자를 걷고 80자로 자른다."""
    def member(**extra):
        return {"actor": {"type": "member", "id": "usr_ada", "via": "google", **extra}}

    out = _js(tmp_path,
              ("audit", "actorLabel", [member(name="Ada Lovelace")]),
              ("audit", "actorLabel", [member()]),                                     # 서버가 이름을 못 붙였다
              ("audit", "actorLabel", [member(name="")]),
              ("audit", "actorLabel", [member(name="  \t ")]),
              ("audit", "actorLabel", [member(name=None)]),
              ("audit", "actorLabel", [member(name=7)]),                               # 글이 아니면 이름이 아니다
              ("audit", "actorLabel", [member(name={"first": "Ada"})]),
              ("audit", "actorLabel", [{"actor": {"type": "member"}}]),                # id 도 없다
              ("audit", "actorLabel", [member(name="Eve‮evil\u0007\n")]),         # 방향 제어 · 제어 문자는 공백이 된다
              ("audit", "actorLabel", [member(name="Mal​l⁠ory\U000e0041؜")]),
              ("audit", "actorLabel", [member(name="N" * 200)]),
              ("audit", "actorLabel", [member(name="<img src=x onerror=alert(1)>")]),  # 글자로만 - 이스케이프는 화면이 한다
              ("audit", "actorLabel", [member(name="Ada Lovelace"), {"$throws": True}]))   # 이름 찾기는 에이전트의 몫이다
    assert out == ["Ada Lovelace", "Member", "Member", "Member", "Member", "Member", "Member", "Member",
                   "Eve evil", "Mal l ory", "N" * 80, "<img src=x onerror=alert(1)>", "Ada Lovelace"]
    assert not any("usr_ada" in label for label in out)                                # 사람 id 는 행의 Details 에 있다


def test_node_labels_show_the_node_and_the_round(tmp_path):
    out = _js(tmp_path,
              ("audit", "nodeLabel", ["writer", 2]), ("audit", "nodeLabel", ["worker#3", None]), ("audit", "nodeLabel", ["blk.final_critic", 1]),
              ("audit", "nodeLabel", [None, 2]), ("audit", "nodeLabel", ["", 2]), ("audit", "nodeLabel", ["writer", 0]), ("audit", "nodeLabel", ["writer", "2"]))
    assert out == ["Writer · Round 2", "Worker 3", "Final Critic · Round 1", "", "", "Writer", "Writer"]


# ── Memory ─────────────────────────────────────────────────────────────────

def test_a_team_memory_card_says_who_saved_it_from_the_side_of_the_person_looking(tmp_path):
    def human(person=None):
        return {"provenance": {"origin": "human", "person": person}}

    assert _js(tmp_path,
               ("memory", "savedBy", [human("usr_a"), None, "usr_a"]),
               ("memory", "savedBy", [human("usr_b"), None, "usr_a"]),
               ("memory", "savedBy", [human(), None, "usr_a"]),                                                        # 주인의 쓰기에는 사람 칸이 없다
               ("memory", "savedBy", [human("usr_a")]),                                                                # 주인의 화면에는 `me` 가 없다
               ("memory", "savedBy", [human()])) == ["Saved by you", "Saved by a team member", "Saved by the owner", "Saved by a team member", "Saved by you"]


def test_a_memory_card_says_who_saved_it_in_words(tmp_path):
    names = {"$lookup": {"claude": "Claude Code"}}
    out = _js(tmp_path,
              ("memory", "savedBy", [{"provenance": {"origin": "agent_api", "agent": "claude", "connection": None}}, names]),
              ("memory", "savedBy", [{"provenance": {"origin": "agent_api", "agent": "gone-agent"}}, names]),         # 로스터에 없다 - 중립 문장
              ("memory", "savedBy", [{"provenance": {"origin": "agent_api", "agent": "claude"}}]),                     # 이름 찾기가 없으면 중립 문장
              ("memory", "savedBy", [{"provenance": {"origin": "agent_api", "agent": "claude"}}, {"$throws": True}]),
              ("memory", "savedBy", [{"provenance": {"origin": "agent_api", "connection": "grok-bot"}}, names]),
              ("memory", "savedBy", [{"provenance": {"origin": "human", "agent": None, "connection": None}}, names]),
              ("memory", "savedBy", [{"provenance": {"origin": "run_promotion"}}, names]),
              ("memory", "savedBy", [{"provenance": {"origin": "run_promotion", "agent": "nabla:run-capture"}}, names]),
              ("memory", "savedBy", [{"provenance": {"origin": "run_promotion", "agent": "nabla:chat-capture"}}, names]),
              ("memory", "savedBy", [{"provenance": {"origin": "import"}}, names]),
              ("memory", "savedBy", [{"provenance": {"origin": "agent_api"}}, names]),
              ("memory", "savedBy", [{"provenance": {"origin": "from_the_future"}}, names]),
              ("memory", "savedBy", [{"agent": "claude"}, names]),                                                     # 옛 모양 - 최상위 agent
              ("memory", "savedBy", [{"provenance": "import"}, names]),                                                # 옛 모양 - 문자열
              ("memory", "savedBy", [{}, names]), ("memory", "savedBy", [None]), ("memory", "savedBy", [{"provenance": 7}, names]))
    assert out == ["Saved by Claude Code", "Saved by an agent", "Saved by an agent", "Saved by an agent", "Saved by connection grok-bot",
                   "Saved by you", "Saved from a run", "Saved from a run", "Saved from a chat", "Imported", "Saved by an agent",
                   "Saved · from the future", "Saved by Claude Code", "Imported", "Saved by you", "Saved by you", "Saved by you"]
    for line in out:
        assert "agent:" not in line and "conn:" not in line and "_" not in line, line


def test_a_memory_an_agent_saved_from_chat_or_an_app_shows_the_name_the_server_found(tmp_path):
    def row(agent_name=None, **prov):
        return {"provenance": {"origin": "agent_api", **prov}, **({"agent_name": agent_name} if agent_name else {})}

    names = {"$lookup": {"claude": "Claude Code"}}
    out = _js(tmp_path,
              ("memory", "savedBy", [row("Claude", agent="basic:claudeAgent"), names]),
              ("memory", "savedBy", [row("Other name", agent="claude"), names]),                                       # 로스터의 이름이 먼저다
              ("memory", "savedBy", [row("Grok Bot", connection="grok-bot"), names]),
              ("memory", "savedBy", [row(agent="basic:claudeAgent"), names]))                                          # 이름을 모르면 열쇠를 쓰지 않는다
    assert out == ["Saved by Claude", "Saved by Claude Code", "Saved by Grok Bot", "Saved by an agent"]


def test_a_memory_names_the_place_it_belongs_to(tmp_path):
    names = {"$lookup": {"codex": "Codex"}}
    project, team, task = "project:0123456789abcdef", "team:release", "task_" + "a" * 32
    out = _js(tmp_path,
              ("memory", "memoryPlace", [{"scope": "personal"}]),
              ("memory", "memoryPlace", [{"scope": "task", "task_id": project, "place_name": "Site"}]),
              ("memory", "memoryPlace", [{"scope": "task", "task_id": project}]),                                      # 지운 프로젝트 - 일반 낱말
              ("memory", "memoryPlace", [{"scope": "task", "task_id": team, "place_name": "Release team"}]),
              ("memory", "memoryPlace", [{"scope": "task", "task_id": "squad:old"}]),
              ("memory", "memoryPlace", [{"scope": "task", "task_id": task}]),
              ("memory", "memoryPlace", [{"scope": "agent", "owner_agent_id": "roster:codex"}, names]),
              ("memory", "memoryPlace", [{"scope": "agent", "owner_agent_id": "personal:grok-bot", "place_name": "Grok Bot"}, names]),
              ("memory", "memoryPlace", [{"scope": "agent", "owner_agent_id": "roster:gone"}, {"$throws": True}]),
              ("memory", "memoryPlace", [{"scope": "workspace"}]), ("memory", "memoryPlace", [None]), ("memory", "memoryPlace", [{}]))
    assert out == ["Personal", "Site", "Project", "Release team", "Team", "Task", "Codex", "Grok Bot", "Agent", "Workspace", "", ""]


def test_the_projects_and_tasks_filters_split_the_task_scope(tmp_path):
    out = _js(tmp_path, *[("memory", "memoryFilter", [value]) for value in ("", "personal", "project", "task", "agent", "org", None)])
    assert out == [{"scope": "", "place": ""}, {"scope": "personal", "place": ""}, {"scope": "task", "place": "project"},
                   {"scope": "task", "place": "task"}, {"scope": "agent", "place": ""}, {"scope": "org", "place": ""}, {"scope": "", "place": ""}]
    kinds = _js(tmp_path, *[("memory", "memoryKeyKind", [key]) for key in ("project:0123456789abcdef", "team:a", "squad:a", "task_1", "chat:1", None)])
    assert kinds == ["project", "team", "team", "task", "task", "task"]


def test_memory_chips_are_words_not_enums(tmp_path):
    # 성격(`memoryNature`)은 category 가 있으면 Decision · Fact · How-to, episodic 이면 Event, 모르는 옛 semantic 기억은 빈 글이다
    out = _js(tmp_path,
              ("memory", "memoryNature", [{"kind": "semantic", "category": "decision"}]),
              ("memory", "memoryNature", [{"kind": "semantic", "category": "fact"}]),
              ("memory", "memoryNature", [{"kind": "semantic", "category": "procedure"}]),
              ("memory", "memoryNature", [{"kind": "episodic"}]),
              ("memory", "memoryNature", [{"kind": "episodic", "category": "decision"}]),
              ("memory", "memoryNature", [{"kind": "semantic"}]),
              ("memory", "memoryNature", [{"kind": "semantic", "category": ""}]),
              ("memory", "memoryNature", [{"category": "other_kind"}]),
              ("memory", "memoryNature", [{}]),
              ("memory", "memoryNature", [None]),
              ("memory", "memoryKindLabel", []),
              ("memory", "memoryStatusLabel", ["confirmed"]), ("memory", "memoryStatusLabel", ["inferred"]), ("memory", "memoryStatusLabel", ["retired"]))
    assert out == ["Decision", "Fact", "How-to", "Event", "Decision", "", "", "Other kind", "", "", None, "Confirmed", "Unconfirmed", "Retired"]
    filters = _js(tmp_path, *[("memory", "memoryNatureFilter", [value]) for value in ("", "decision", "fact", "procedure", "episodic", "unknown", None)])
    assert filters == [{"category": "", "kind": ""}, {"category": "decision", "kind": ""}, {"category": "fact", "kind": ""},
                       {"category": "procedure", "kind": ""}, {"category": "", "kind": "episodic"}, {"category": "", "kind": ""}, {"category": "", "kind": ""}]


# ── Runs ────────────────────────────────────────────────────────────────────

OLD = "2020-03-05T09:15:00"        # 올해가 아니므로 `Mar 5, 2020` - 오늘 날짜에 기대지 않는다


def test_a_run_is_named_by_its_team_and_its_time_never_by_its_id(tmp_path):
    out = _js(tmp_path,
              ("runs", "teamLabel", [{"structure_name": "Docs review", "structure_id": "docs_review"}]),
              ("runs", "teamLabel", [{"structure_id": "docs_review"}]),                                    # 이름 없는 옛 기록은 id 를 푼다
              ("runs", "teamLabel", [{}]), ("runs", "teamLabel", [None]),
              ("runs", "runWording", [{"structure_name": "Docs review", "timestamp": OLD}]),
              ("runs", "runWording", [{"structure_id": "docs_review", "timestamp": OLD}]),
              ("runs", "runWording", [{"structure_name": "Docs review"}]),
              ("runs", "runWording", [{"timestamp": OLD}]),
              ("runs", "runWording", [{}]), ("runs", "runWording", [None]),
              ("runs", "runWording", [{"structure_name": "Odd {name} [x] `y` <z>", "timestamp": OLD}]),   # 오류 줄을 통째로 버리게 하는 글자는 걷는다
              ("runs", "runWording", [{"structure_name": "N" * 80, "timestamp": OLD}]))
    assert out[:4] == ["Docs review", "Docs Review", "", ""]
    assert out[4] == "the Docs review run from Mar 5, 2020"
    assert out[5] == "the Docs Review run from Mar 5, 2020"
    assert out[6] == "the Docs review run" and out[7] == "the run from Mar 5, 2020"
    assert out[8] == "that run" and out[9] == "that run"
    assert out[10] == "the Odd name x y z run from Mar 5, 2020"
    assert out[11] == f"the {'N' * 39}… run from Mar 5, 2020"


def test_failures_are_one_line_with_the_raw_text_kept_for_details(tmp_path):
    missing = {"$error": {"message": "Run not found", "status": 404}}
    boom = {"$error": {"message": "Traceback: boom at C:\\work\\x.py:12", "status": 500}}
    cost = {"$error": {"message": "This uses a paid API. Approve its cost in Inbox, then send it again.", "status": 202, "code": "needs_cost_approval"}}
    held = {"$error": {"message": "run.json is in use by another process — close it or try again in a moment", "status": 409}}
    out = _js(tmp_path,
              ("runs", "failure", [missing, "open the Docs review run from Mar 5, 2020"]),
              ("runs", "failure", [boom, "resume the run"]),
              ("runs", "failure", [cost, "resume the run"]),
              ("runs", "failure", ["Failed to fetch", "load the runs"]),
              ("runs", "deleteFailure", [held, "delete the run"]),
              ("runs", "deleteFailure", [missing, "delete the run"]),
              ("runs", "deleteFailure", [cost]),
              ("runs", "failure", [None, "stop the run"]))
    assert out[0]["line"] == "Couldn't open the Docs review run from Mar 5, 2020 — run not found"
    assert out[0]["detail"] == "HTTP 404 · Run not found" and out[0]["cost"] is False
    assert out[1]["line"] == "Couldn't resume the run"                                              # 서버 원문(스택)은 줄에 없다
    assert "boom" in out[1]["detail"] and "boom" not in out[1]["line"]
    assert out[2] == {"line": cost["$error"]["message"], "detail": "", "cost": True}                      # 비용 승인 대기는 그 문장 그대로 + Inbox 단추
    assert out[3]["line"].startswith("Couldn't load the runs") and out[3]["cost"] is False
    assert out[4]["line"] == "Couldn't delete the run — a file is in use"                                   # 공용 한 줄(`That changed or already exists`)보다 정확하다
    assert out[4]["detail"].startswith("HTTP 409 · run.json is in use")
    assert out[5]["line"] == "Couldn't delete the run — run not found"
    assert out[6]["cost"] is True
    assert out[7]["line"].startswith("Couldn't stop the run")
    for made in out:
        assert "run_" not in made["line"] and "\n" not in made["line"] and len(made["line"]) <= 100 and EN_DASH not in made["line"]


def test_a_run_says_its_numbers_in_one_tooltip(tmp_path):
    out = _js(tmp_path,
              ("runs", "runFacts", [{"calls": 3, "tokens": 12345, "cost_usd": 0.12, "tokens_unknown_calls": 0}]),
              ("runs", "runFacts", [{"calls": 1, "tokens": 0, "cost_usd": 0}]),
              ("runs", "runFacts", [{"calls": 2, "tokens": 12345, "tokens_unknown_calls": 1}]),
              ("runs", "runFacts", [{"calls": 2, "tokens": 0, "tokens_complete": False}]),
              ("runs", "runFacts", [None]))
    assert out == ["3 calls, 12.3k tokens and $0.12", "1 call",
                   "2 calls and ≥12.3k tokens. Some calls reported no tokens, so the real total is higher.",        # 토큰을 못 받은 호출이 있으면 하한이다
                   "2 calls, tokens unknown", "0 calls"]                                                          # 하나도 못 받았으면 하한이 0 이라 모른다고만 한다


def test_an_interrupted_run_says_what_resume_does(tmp_path):
    out = _js(tmp_path,
              ("runs", "interruptedLine", [{"recovered": {}}]),
              ("runs", "interruptedLine", [{"recovered": {}}, {"swarm": True}]),
              ("runs", "interruptedLine", [{"recovered": {}, "escalation_checkpoint": {"loop_counts": {}}}]),
              ("outcome", "tokenText", [0, 7]), ("outcome", "tokenText", [None, -1]), ("outcome", "tokenText", [12345, 2]), ("outcome", "tokenText", [0, 0]))
    assert out[:3] == ["Nabla closed while this was running. Resume starts it again.",
                       "Nabla closed while this was running. Resume finishes the rest.",
                       "Nabla closed while this was running. Resume goes on from the last saved step."]
    assert out[3:] == ["Tokens unknown", "Tokens unknown", "≥12.3k tokens · 2 calls unknown", None]


def test_the_totals_line_shows_today_and_keeps_the_rest_in_its_tooltip(tmp_path):
    out = _js(tmp_path,
              ("runs", "totalsParts", [{"total": {"runs": 12, "tokens": 12345, "cost_usd": 1.234}, "today": {"runs": 3, "cost_usd": 0.5}}]),
              ("runs", "totalsParts", [{"total": {"runs": 1, "tokens": 950, "cost_usd": 0}, "today": {"runs": 1, "cost_usd": 0}}]),
              ("runs", "totalsParts", [{"total": {"runs": 0, "tokens": 0}, "today": {"runs": 0}}]),
              ("runs", "totalsParts", [{"total": {"runs": "x", "tokens": None}, "today": {}}]),
              ("runs", "totalsParts", [{"total": {"runs": 1, "tokens": 2_500_000}, "today": {"runs": 2}}]),
              ("runs", "totalsParts", [None]), ("runs", "totalsParts", [{"total": {"runs": 1}}]),
              ("runs", "totalsParts", [{"total": {"runs": 4, "tokens": 10}, "today": {"runs": 0}}]))
    assert out[0] == {"line": "3 runs today", "tip": "$0.50 spent today. In total 12 runs, 12.3k tokens and $1.23."}
    assert out[1] == {"line": "1 run today", "tip": "In total 1 run and 950 tokens."}                     # 1 이면 단수, 0 원은 말하지 않는다
    assert out[2] is None and out[3] is None                                                              # run 이 없거나 숫자가 아니면 그리지 않는다
    assert out[4]["tip"] == "In total 1 run and 2.50M tokens."
    assert out[5] is None and out[6] is None                                                              # 요약이 덜 와도 그리지 않는다
    assert out[7]["line"] == "No runs today"


# ── 시각 ────────────────────────────────────────────────────────────────────

def test_the_full_time_is_only_a_tooltip_and_only_when_the_value_reads(tmp_path):
    out = _js(tmp_path, ("when", "fullWhen", [OLD]), ("when", "fullWhen", ["garbage"]), ("when", "fullWhen", [""]),
              ("when", "fullWhen", [None]), ("when", "fullWhen", [0]))
    assert isinstance(out[0], str) and len(out[0]) >= 8                      # 로캘 표기라 글자는 기계마다 다르다 - 읽혔다는 것만 본다
    assert out[1:] == [None, None, None, None]                              # 읽을 수 없으면 title 이 아예 안 붙는다(`Invalid Date` 가 뜨지 않는다)
