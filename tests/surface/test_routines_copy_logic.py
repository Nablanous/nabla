"""Routines 목록 줄 상세와 Hermes 가져오기 화면의 글을 정하는 순수 판정 - `frontend/src/lib/routinesCopy.js` 를 node 로 불러 표로 잰다(ui-overhaul UI8 · S63 · S64).

줄 상세의 사실 표(Where it runs · Schedule · Last run · Last result)와 접힌 Technical details 의 줄(원 참조 · 종료 코드 · 남은 원문 칸), Places checked 의 한 줄,
Hermes 가져오기의 단계 · 프로필 줄 · 일정 말 · 기록 한 줄. 서버 값은 고치지 않는다 - 사람 말로 바꾸거나 접힌 곳에 그대로 둔다. node 가 없으면 skip 이다
(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

MODULE = REPO_ROOT / "frontend" / "src" / "lib" / "routinesCopy.js"
EN_DASH = chr(0x2013)          # 이 저장소는 en dash 를 금지한다 - 부정 단언에서도 글자를 소스에 적지 않는다
# 시계와 시간대를 고정한다 - 날짜 글이 시험을 돌리는 날에 흔들리지 않게
CLOCK = {"now": 1792756800000, "timeZone": "UTC"}            # 2026-10-23T12:00:00Z

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([name, args]) => {
  const value = mod[name]
  return (typeof value === 'function' ? value(...args) : value) ?? null
})))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls, module=MODULE):
    runner = tmp_path / "routines-copy.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[name, args] for name, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([_node(), str(runner), str(module), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _row(**over):
    row = {"id": "r", "name": "crontab entry 3", "kind": "routine", "system": False, "source": "wsl_crontab",
           "owner": {"id": None, "kind": "unknown", "name": "Unknown owner", "confidence": "unknown"},
           "schedule": "Every day at 04:00", "next_run": None, "last_result": {"status": "error", "at": "2026-10-22T04:00:00Z", "code": 2},
           "enabled": True, "status": "enabled", "source_ref": "Ubuntu:crontab:3", "read_only_reason": "Read-only source",
           "details": {"distro": "Ubuntu", "distro_ref": "distro-ab12cd"}}
    row.update(over)
    return row


def _facts(items):
    return {f["key"]: f["value"] for f in items}


def _tech(items):
    return {f["key"]: (f["label"], f["value"]) for f in items}


# ── 줄 상세: 사실 표 ────────────────────────────────────────────────────────

def test_facts_say_where_when_and_how_it_ended_in_plain_words(tmp_path):
    out = _js(
        tmp_path,
        ("routineFacts", [_row(), CLOCK]),
        ("routineFacts", [_row(source="hermes", details={"profile": "personal", "timezone": "Asia/Seoul"}, last_result={"status": "ok", "at": "2026-10-23T09:30:00Z"}), CLOCK]),
        ("routineFacts", [_row(source="nabla", details={}, last_result={"status": "never", "at": None}), CLOCK]),
        ("routineFacts", [_row(source="personal", last_result={"status": "unknown", "at": None}), CLOCK]),
        ("routineFacts", [{}, CLOCK]),
        ("routineFacts", [None, CLOCK]),
    )
    crontab, hermes, nabla, personal, bare, nothing = (_facts(o) for o in out)
    assert [f["label"] for f in out[0]] == ["Where it runs", "Schedule", "Next run", "Last run", "Last result"]
    assert crontab == {"where": "WSL Ubuntu (crontab)", "schedule": "Every day at 04:00", "next-run": "", "last-run": "Yesterday 04:00", "last-result": "Failed"}
    assert hermes == {"where": "Hermes (personal)", "schedule": "Every day at 04:00 · Asia/Seoul", "next-run": "", "last-run": "Today 09:30", "last-result": "Done"}
    assert nabla == {"where": "Nabla", "schedule": "Every day at 04:00", "next-run": "", "last-run": "", "last-result": "Never run"}          # 한 번도 안 돌았으면 시각이 없다
    assert personal["where"] == "Bot" and personal["last-run"] == "" and personal["last-result"] == ""            # 모르는 결과는 빈 값이고 화면이 대시를 보인다
    assert bare == nothing == {"where": "Unknown", "schedule": "No schedule", "next-run": "", "last-run": "", "last-result": ""}               # 이상한 입력에도 같은 꼴


def test_the_trigger_says_the_raw_schedule_in_words_and_keeps_the_expression(tmp_path):
    """Trigger 열 - 인벤토리 줄의 원문(`details.schedule_raw`)을 말로 옮기고, 말과 다른 식은 따로 둔다. 못 옮기면 서버 글이다."""
    once = "2026-11-01T09:00:00+09:00"
    out = _js(
        tmp_path,
        ("triggerText", [_row(source="nabla", schedule="0 9 * * 1-5", details={"schedule_raw": "0 9 * * 1-5", "timezone": "Asia/Seoul"}), CLOCK]),
        ("triggerText", [_row(source="nabla", schedule="Every day at 06:00", details={"schedule_raw": "0 6 * * *", "timezone": "UTC"}), CLOCK]),
        ("triggerText", [_row(source="nabla", schedule="0 9 1 * 1", details={"schedule_raw": "0 9 1 * 1"}), CLOCK]),
        ("triggerText", [_row(source="nabla", schedule=once, details={"schedule_raw": once, "timezone": "Asia/Seoul"}), CLOCK]),
        ("triggerText", [_row(source="hermes", schedule="At 2026-11-01T00:00:00+00:00",
                              details={"schedule_raw": "2026-11-01T00:00:00+00:00", "timezone": "UTC"}), CLOCK]),
        ("triggerText", [_row(), CLOCK]),                                                     # 원문이 없는 바깥 줄은 서버 글 그대로
        ("triggerText", [_row(source="personal", schedule="Reports daily at 09:00", details={}), CLOCK]),
        ("triggerText", [{}, CLOCK]), ("triggerText", [None, CLOCK]),
    )
    assert out[0] == {"words": "Weekdays at 09:00", "raw": "0 9 * * 1-5", "timezone": "Asia/Seoul"}
    assert out[1] == {"words": "Every day at 06:00", "raw": "0 6 * * *", "timezone": "UTC"}
    assert out[2] == {"words": "0 9 1 * 1", "raw": "", "timezone": ""}                       # 날짜 · 요일의 OR 은 말로 옮기지 않는다 - 식을 두 번 쓰지 않는다
    assert out[3] == {"words": "Once on Nov 1 at 09:00", "raw": "", "timezone": "Asia/Seoul"}
    assert out[4] == {"words": "Once on Nov 1 at 00:00", "raw": "", "timezone": "UTC"}
    assert out[5] == {"words": "Every day at 04:00", "raw": "", "timezone": ""}
    assert out[6] == {"words": "Reports daily at 09:00", "raw": "", "timezone": ""}
    assert out[7] == out[8] == {"words": "Unknown", "raw": "", "timezone": ""}


CRON_LIKE = re.compile(r"^@\w+$|^[\d*/,-]+ [\d*/,-]+ \S+ \S+ \S+$")


def test_a_list_row_says_its_schedule_in_words_and_never_a_cron(tmp_path):
    """목록 줄의 일정 한 줄 - 말로 옮긴 글 · 못 옮기면 `Custom schedule` · 서비스는 `Always running` · 없으면 `No schedule`. 식 · 매크로 · 시간대는 싣지 않는다."""
    once = "2026-11-01T09:00:00+09:00"
    nabla = lambda raw, schedule=None, tz="Asia/Seoul": _row(source="nabla", schedule=schedule or raw, details={"schedule_raw": raw, "timezone": tz})   # noqa: E731
    cases = [
        ("daily", nabla("0 9 * * *", "Every day at 09:00"), "Every day at 09:00"),
        ("every five minutes", nabla("*/5 * * * *"), "Every 5 minutes"),
        ("weekdays", nabla("0 9 * * 1-5"), "Weekdays at 09:00"),
        ("two weekdays", nabla("30 8 * * mon,wed"), "Mon and Wed at 08:30"),
        ("a macro the cron text knows", nabla("@daily"), "Every day at 00:00"),
        ("a date and weekday mix has no words", nabla("0 9 1 * 1"), "Custom schedule"),
        ("a reboot macro reads as startup", nabla("@reboot", "Unknown schedule"), "At startup"),
        ("an unknown schedule label with nothing raw", _row(source="hermes", schedule="Unknown schedule", details={"profile": "p"}), "Custom schedule"),
        ("an hourly label from Hermes", _row(source="hermes", schedule="Every hour at minute 15", details={"profile": "p"}), "Every hour at minute 15"),
        ("a one-time label from Hermes without a raw field", _row(source="hermes", schedule="At 2026-11-01T00:00:00+00:00", details={}), "One-time run"),
        ("an untranslatable cron on an imported job", _row(source="hermes", schedule="0 9 1 * 1", details={"schedule_raw": "0 9 1 * 1", "profile": "p"}), "Custom schedule"),
        ("a one-time run keeps its date and clock", nabla(once), "Once on Nov 1 at 09:00"),
        ("an unreadable one-time stamp", _row(source="hermes", schedule="At 2026-99-99T00:00:00", details={"schedule_raw": "2026-99-99T00:00:00"}), "One-time run"),
        ("a service", _row(source="hermes_gateway", kind="service", schedule="Always on"), "Always running"),
        ("a service with a cron-looking schedule", _row(kind="service", schedule="0 9 * * *"), "Always running"),
        ("a service that is not enabled", _row(source="wsl_systemd_service", kind="service", schedule="manual"), "Starts manually"),
        ("server prose passes through", _row(source="personal", schedule="Reports daily at 09:00", details={}), "Reports daily at 09:00"),
        ("sign-in prose", _row(source="startup", schedule="At sign-in", details={}), "At sign-in"),
        ("cron text from a source without a raw field, in words", _row(source="wsl_crontab", schedule="0 4 * * *", details={}), "Every day at 04:00"),
        ("cron text from a source without a raw field, no words", _row(source="wsl_crontab", schedule="0 4 1 * 1", details={}), "Custom schedule"),
        # WSL crontab 의 서버 글은 `cron <식>` 이다(`backend/automations/schedule.py` 의 `cron_display`)
        ("a crontab line in words", _row(source="wsl_crontab", schedule="cron 0 4 * * *", details={}), "Every day at 04:00"),
        ("a crontab line with no words", _row(source="wsl_crontab", schedule="cron 0 4 1 * 1", details={}), "Custom schedule"),
        ("a crontab line with a seconds field", _row(source="wsl_crontab", schedule="cron 0 0 4 * * *", details={}), "Custom schedule"),
        ("a crontab line the server could not read", _row(source="wsl_crontab", schedule="cron (unrecognized expression)", details={}), "Custom schedule"),
        # 서버의 cron 모양은 `#` · `L` · `W` · `?` 도 받는다 - 줄의 모양 판정을 못 지나도 원문이 새지 않는다(#381 Codex P2)
        ("a crontab line with a Quartz nth weekday", _row(source="wsl_crontab", schedule="cron 0 9 * * MON#1", details={}), "Custom schedule"),
        ("a crontab line with a lowercase last day", _row(source="wsl_crontab", schedule="cron 0 9 l * *", details={}), "Custom schedule"),
        ("a crontab line with a nearest weekday", _row(source="wsl_crontab", schedule="cron 0 9 15W * *", details={}), "Custom schedule"),
        # `cron ` 표지가 없는 식도 서버의 cron 모양이면 cron 으로 읽는다 - 줄의 판정은 서버의 `CRON_EXPR_RE` 와 같은 글자를 받는다
        ("a bare Quartz nth weekday", _row(source="wsl_crontab", schedule="0 9 * * MON#1", details={}), "Custom schedule"),
        ("a bare lowercase last day", _row(source="wsl_crontab", schedule="0 9 l * *", details={}), "Custom schedule"),
        ("a bare weekday list in lowercase", _row(source="wsl_crontab", schedule="0 9 * * mon,wed,fri", details={}), "Mon, Wed and Fri at 09:00"),
        ("a crontab reboot line, which the server sends as a service", _row(source="wsl_crontab", kind="service", schedule="at boot", details={}), "At startup"),
        # Windows 작업 스케줄러는 트리거마다 `<종류> <시작 시각>[ / <반복 간격>]` 을 `; ` 로 잇는다
        ("a daily Windows task", _row(source="windows_task_scheduler", schedule="Daily 2025-10-21T09:00:00", details={}), "Every day at 09:00"),
        ("a weekly Windows task", _row(source="windows_task_scheduler", schedule="Weekly 2025-10-21T07:30:00", details={}), "Every week at 07:30"),
        ("a monthly Windows task", _row(source="windows_task_scheduler", schedule="MonthlyDOW 2025-10-21T07:30:00", details={}), "Every month at 07:30"),
        ("a repeating Windows task", _row(source="windows_task_scheduler", schedule="Daily 2025-10-21T09:00:00 / PT30M", details={}), "Every 30 minutes"),
        ("an hourly repeat", _row(source="windows_task_scheduler", schedule="Time 2025-10-21T09:00:00 / PT1H", details={}), "Every hour"),
        ("a one-time Windows task", _row(source="windows_task_scheduler", schedule="Time 2026-11-01T09:00:00", details={}), "Once on Nov 1 at 09:00"),
        ("a Windows task at startup", _row(source="windows_task_scheduler", schedule="Boot", details={}), "At startup"),
        ("a Windows task at sign-in", _row(source="windows_task_scheduler", schedule="At sign-in", details={}), "At sign-in"),
        ("two Windows triggers", _row(source="windows_task_scheduler", schedule="Daily 2025-10-21T09:00:00; At sign-in", details={}), "Every day at 09:00 and 1 more"),
        ("a Windows task with no trigger", _row(source="windows_task_scheduler", schedule="On trigger", details={}), "No schedule"),
        ("a Windows trigger the list cannot say", _row(source="windows_task_scheduler", schedule="Custom 2025-10-21T09:00:00", details={}), "Custom schedule"),
        # systemd 타이머는 `OnCalendar=…` · `OnBootSec=…` 를 `; ` 로 잇는다(`wsl.timer_schedule`)
        ("a daily timer", _row(source="wsl_systemd_timer", schedule="OnCalendar=daily", details={}), "Every day"),
        ("a timer at a clock time", _row(source="wsl_systemd_timer", schedule="OnCalendar=*-*-* 04:00:00", details={}), "Every day at 04:00"),
        ("a timer after startup", _row(source="wsl_systemd_timer", schedule="OnBootSec=5min", details={}), "After startup"),
        ("a calendar the list cannot say", _row(source="wsl_systemd_timer", schedule="OnCalendar=Mon *-*-* 09:00:00", details={}), "Custom schedule"),
        ("two timer parts", _row(source="wsl_systemd_timer", schedule="OnCalendar=daily; OnBootSec=5min", details={}), "Every day and 1 more"),
        ("five-word prose is not a cron", _row(source="personal", schedule="Reports every day at noon", details={}), "Reports every day at noon"),
        ("no schedule text", _row(schedule=None, details={}), "No schedule"),
        ("blank schedule text", _row(schedule="   ", details={}), "No schedule"),
        ("nothing at all", {}, "No schedule"),
        ("null", None, "No schedule"),
        ("a number", 5, "No schedule"),
    ]
    got = _js(tmp_path, *(("routineWhen", [row, CLOCK]) for _, row, _ in cases), ("routineWhen", [_row()]))
    for (label, _r, want), have in zip(cases, got):
        assert have == want, label
        assert not CRON_LIKE.match(have), label                                                 # 식도 매크로도 새지 않는다
        assert "Asia/Seoul" not in have and "UTC" not in have, label                           # 시간대는 상세의 몫이다
        assert not re.search(r"\d{4}-\d{2}-\d{2}T|\bcron\b|On\w*=", have), label             # 시각 도장 · cron 표지 · 타이머 원문도 없다
    assert got[-1]                                                                             # 시계를 안 줘도 던지지 않는다


def test_the_row_never_shows_an_expression_the_server_sends_as_cron(tmp_path):
    """서버의 `CRON_EXPR_RE` 가 cron 으로 받는 식은 `cron ` 표지가 있든 없든 줄에 원문으로 서지 않는다 - 말이거나 `Custom schedule` 이다.
    두 쪽의 cron 모양 판정이 어긋난 것이 #381 Codex P2 의 뿌리였다. 서버의 정규식을 직접 읽어 재므로 서버가 받는 글자를 넓히면 이 시험이 먼저 안다."""
    from backend.automations.schedule import CRON_EXPR_RE, cron_display
    exprs = ["0 9 * * *", "*/5 * * * *", "0 9 * * MON-FRI", "0 9 * * mon,wed,fri", "30 4 1,15 * 5", "0 9 * * MON#1", "0 9 * * mon#1",
             "0 9 * * 1#2", "0 9 l * *", "0 9 L * *", "0 9 LW * *", "0 9 15W * *", "0 9 * * 5L", "0 9 ? * MON", "0 0 9 * * ?", "0 0 9 * * ? 2026"]
    assert all(CRON_EXPR_RE.fullmatch(e) for e in exprs)
    rows = [_row(source="wsl_crontab", schedule=text, details={}) for e in exprs for text in (cron_display(e), e)]
    got = _js(tmp_path, *(("routineWhen", [row, CLOCK]) for row in rows))
    for row, have in zip(rows, got):
        expr = row["schedule"].removeprefix("cron ")
        assert expr not in have and "#" not in have and not CRON_LIKE.match(have), (row["schedule"], have)
        assert not re.search(r"\bcron\b", have), (row["schedule"], have)


def test_facts_say_the_schedule_in_words_and_technical_details_keep_the_server_text(tmp_path):
    """상세의 Schedule 은 줄과 같은 사람 말이고, 원문 식이 없는 소스(Windows · crontab)의 서버 글은 Technical details 의 Original schedule 이다."""
    windows = _row(source="windows_task_scheduler", schedule="Daily 2025-10-21T09:00:00; At sign-in", details={})
    crontab = _row(schedule="cron 0 4 * * *", details={"distro": "Ubuntu"})
    quartz = _row(source="wsl_crontab", schedule="cron 0 9 * * MON#1", details={"distro": "Ubuntu"})
    prose = _row(source="personal", schedule="Reports daily at 09:00", details={})
    facts, tech, crontab_facts, crontab_tech, prose_tech, quartz_facts, quartz_tech = _js(
        tmp_path, ("routineFacts", [windows, CLOCK]), ("routineTechnical", [windows]),
        ("routineFacts", [crontab, CLOCK]), ("routineTechnical", [crontab]), ("routineTechnical", [prose]),
        ("routineFacts", [quartz, CLOCK]), ("routineTechnical", [quartz]))
    by = lambda items: {f["key"]: f["value"] for f in items}   # noqa: E731
    assert by(facts)["schedule"] == "Every day at 09:00 and 1 more"
    assert by(tech)["schedule"] == "Daily 2025-10-21T09:00:00; At sign-in"
    assert by(crontab_facts)["schedule"] == "Every day at 04:00"
    assert by(crontab_tech)["schedule"] == "cron 0 4 * * *"
    assert "schedule" not in by(prose_tech)                                                    # 사람 말과 같은 서버 글은 한 번 더 싣지 않는다
    assert by(quartz_facts)["schedule"].startswith("Custom schedule")                          # 말로 못 옮기는 식은 상세에서도 원문이 아니다
    assert by(quartz_tech)["schedule"] == "cron 0 9 * * MON#1"                                 # 원문은 Technical details 에 남는다


def test_a_list_row_describes_its_task_in_one_line_and_never_by_an_id(tmp_path):
    """설명 줄 - Del 과제의 첫 줄 > 서버 요약 > 이름 > 소스별 문장. 자리표시 이름(`Unnamed job`)은 다시 쓰지 않는다."""
    made = {"id": "inbox-digest", "runner": "agent", "task": {"template": "\n\n  Read   yesterday's mail.\nList what needs a reply.  "}}
    empty = {"id": "inbox-digest", "runner": "agent", "task": {"template": " \n \n"}}
    imported = {"id": "hermes-0123456789abcdef01234567", "runner": "hermes_import", "task": {"template": "secret hermes prompt"}}
    hexid = "hermes-0123456789abcdef01234567"
    cases = [
        ("the first non-empty line of a Del task, spaces collapsed", _row(source="nabla", name="Digest"), made, "Read yesterday's mail."),
        ("a Del task beats the server summary", _row(source="nabla", name="Digest", summary="Server words"), made, "Read yesterday's mail."),
        ("an empty Del task falls back to the summary", _row(source="nabla", name="Digest", summary="  Server words  "), empty, "Server words"),
        ("an imported definition is ignored", _row(source="nabla", name="Digest"), imported, "Digest"),
        ("the server summary", _row(name="Digest", summary="  Checks the build  "), None, "Checks the build"),
        ("the name", _row(name="Morning digest"), None, "Morning digest"),
        ("a masked Hermes job", _row(source="hermes", name="job-abc123", source_ref="personal:abc123"), None, "Runs a scheduled task in Hermes."),
        ("an imported Nabla routine", _row(source="nabla", name=hexid, source_ref=hexid), None, "Runs its assigned task on schedule."),
        ("a startup item without a file", _row(source="startup", name="startup-ab12", details={}), None, "Starts an app when you sign in."),
        ("a Windows task without a name", _row(source="windows_task_scheduler", name=""), None, "Runs a Windows scheduled task."),
        ("a Linux timer without a name", _row(source="wsl_systemd_timer", name=""), None, "Runs a Linux task on its timer."),
        ("a service without a name", _row(source="wsl_systemd_service", kind="service", name=""), None, "Keeps its background service running."),
        ("an unknown source without a name", _row(source="elsewhere", name=""), None, "Runs its assigned task automatically."),
        ("nothing at all", {}, None, "Runs its assigned task automatically."),
        ("null", None, None, "Runs its assigned task automatically."),
        ("junk definition", _row(name="Digest"), 5, "Digest"),
    ]
    got = _js(tmp_path, *(("routineBlurb", [row, definition]) for _, row, definition, _ in cases))
    for (label, _r, _d, want), have in zip(cases, got):
        assert have == want, label
        assert "\n" not in have and "  " not in have, label


def test_facts_say_the_next_run_only_for_a_routine_that_is_on(tmp_path):
    on, off, service = _js(
        tmp_path,
        ("routineFacts", [_row(next_run="2026-10-24T06:00:00Z"), CLOCK]),
        ("routineFacts", [_row(next_run="2026-10-24T06:00:00Z", enabled=False), CLOCK]),
        ("routineFacts", [_row(source="hermes_gateway", kind="service", next_run="2026-10-24T06:00:00Z"), CLOCK]),
    )
    assert _facts(on)["next-run"] == "Tomorrow 06:00"
    assert _facts(off)["next-run"] == _facts(service)["next-run"] == ""                            # 멈춘 잡의 next_run 은 멈추기 전 값이다


def test_facts_say_the_schedule_in_words_and_why_a_run_was_skipped(tmp_path):
    nabla = {"source": "nabla", "schedule": "0 9 * * 1-5", "details": {"schedule_raw": "0 9 * * 1-5", "timezone": "Asia/Seoul"}}
    skipped = lambda reason: {**nabla, "last_result": {"status": "skipped", "at": "2026-10-23T09:00:00Z", "reason": reason}}   # noqa: E731
    out = _js(
        tmp_path,
        ("routineFacts", [_row(**nabla), CLOCK]),
        *(("routineFacts", [_row(**skipped(r)), CLOCK]) for r in ("daily_cap", "unsupported", "binding_mismatch", "agent_unavailable",
                                                                  "read_only_unenforced", "not_due")),
        ("routineFacts", [_row(**{**nabla, "last_result": {"status": "ok", "at": "2026-10-23T09:00:00Z", "reason": "daily_cap"}}), CLOCK]),
    )
    facts = [_facts(o) for o in out]
    assert facts[0]["schedule"] == "Weekdays at 09:00 · Asia/Seoul"                         # 원문 식은 접힌 Technical details 에 있다
    assert [f["last-result"] for f in facts[1:]] == [
        "Skipped · Daily run limit reached", "Skipped · Needs a newer version of Nabla", "Skipped · Its saved setup doesn't match",
        "Skipped · Its agent can't run unattended", "Skipped · Its agent can't be held to read-only", "Skipped", "Done"]   # 까닭은 건너뛴 결과에만 붙는다


def test_a_routine_that_works_in_chat_says_what_turning_it_on_allows(tmp_path):
    """D823 - 권한과 대화는 켜기 전에 보이고, 여는 대화는 지금 도는 회차의 것이 먼저다. 특화 에이전트의 권한은 제 상한까지다."""
    saved = {"id": "fix-checks", "kind": "routine", "runner": "agent", "name": "Fix checks", "enabled": True, "owner": {"agent_id": "claude"},
             "trigger": {"kind": "schedule", "cron": "0 9 * * *", "timezone": "Asia/Seoul"}, "task": {"template": "Fix it."}, "network": False,
             "chat": {"permission": "edits", "conversation": "fresh", "worktree": False}, "notify": {"when": "changed"},
             "status": {"last_thread": "nabla-one", "completion": {"result": "skipped", "reason": "agent_unavailable", "detail": "Sign in to Claude."}}}
    running = {**saved, "status": {**saved["status"], "active": "r2", "active_chat": {"thread_id": "nabla-two"}}}
    turned_back = {**saved, "chat": None, "status": {"active": "run-9", "last_thread": "nabla-one"}}
    (kept, live, report), = _js(tmp_path, ("agentRoutineRows", [[saved, running, turned_back]]))
    assert (kept["thread"], kept["activeChat"]) == ("nabla-one", None)
    assert (live["thread"], live["activeChat"], live["activeRun"]) == ("nabla-two", {"thread_id": "nabla-two"}, "r2")
    assert (report["activeChat"], report["activeRun"]) == (None, "run-9")
    chat, plain, *modes = _js(tmp_path, ("routineFacts", [kept, {**CLOCK, "definition": saved}]), ("routineFacts", [report, {**CLOCK, "definition": turned_back}]),
                              *(("chatPermissions", [c]) for c in (None, "approval-required", "auto-accept-edits", "auto", "full-access", "constructor")))
    facts = _facts(chat)
    assert (facts["permission"], facts["thread"], facts["last-result"]) == ("Auto-accept edits", "Same thread, fresh session", "Skipped · Sign in to Claude")
    assert "web" not in facts and "permission" not in _facts(plain) and _facts(plain)["web"] == "Not allowed"
    every = ["plan", "ask", "edits", "auto", "full"]
    assert modes == [every, every[:2], every[:3], every[:4], every, every]


def test_a_routine_every_few_minutes_says_so_without_a_time_zone(tmp_path):
    saved = {"id": "inbox-watch", "kind": "routine", "runner": "agent", "name": "Inbox watch", "enabled": True, "owner": {"agent_id": "claude"},
             "trigger": {"kind": "schedule", "every_minutes": 45, "timezone": "Asia/Seoul", "missed": "latest"}, "task": {"template": "Look."},
             "status": {"next_run": "2026-10-24T06:00:00Z"}}
    (row,), = _js(tmp_path, ("agentRoutineRows", [[saved]]))
    when, facts, technical = _js(tmp_path, ("routineWhen", [row, CLOCK]), ("routineFacts", [row, CLOCK]), ("routineTechnical", [row]))
    assert when == _facts(facts)["schedule"] == "Every 45 minutes"
    assert _facts(facts)["next-run"] == "Tomorrow 06:00"
    assert "schedule" not in [line["key"] for line in technical]                            # 같은 말을 원문으로 되풀이하지 않는다


def test_history_lines_put_the_newest_event_first(tmp_path):
    events = [{"at": "2026-10-23T09:00:00Z", "event": "automation.fired", "run_id": "run_1"},
              {"at": "2026-10-23T09:05:00Z", "event": "automation.completed", "result": "completed", "run_id": "run_1"},
              {"at": "not a time", "event": "automation.changed", "enabled": False}]
    out = _js(tmp_path, ("historyLines", [events, CLOCK]), ("historyLines", [[], CLOCK]), ("historyLines", [None, CLOCK]),
              ("historyLines", ["x", CLOCK]), ("historyLines", [[None, 5], CLOCK]))
    assert out[0] == [{"key": 2, "when": "not a time", "text": "Turned off"}, {"key": 1, "when": "Today 09:05", "text": "Run finished"},
                      {"key": 0, "when": "Today 09:00", "text": "Run started"}]
    assert out[1] == out[2] == out[3] == []
    assert out[4] == [{"key": 1, "when": "", "text": "Event"}, {"key": 0, "when": "", "text": "Event"}]


def test_a_log_line_names_what_del_did_to_a_routine(tmp_path):
    events = [{"event": "automation.changed", "created": True, "by": "del"}, {"event": "automation.changed", "created": True},
              {"event": "automation.changed", "updated": True, "by": "del"}, {"event": "automation.changed", "updated": True},
              {"event": "automation.changed", "restored": True}, {"event": "automation.changed", "deleted": True, "created": True},
              {"event": "automation.skipped", "reason": "unsupported"}, {"event": "automation.skipped", "reason": "agent_unavailable"}]
    out = _js(tmp_path, *[("hermesEventText", [e]) for e in events])
    assert out == ["Created by Del", "Created", "Changed by Del", "Settings changed", "Change undone", "Routine deleted",
                   "Skipped · Needs a newer version of Nabla", "Skipped · Its agent can't run unattended"]


def test_a_row_has_no_creator_so_the_table_does_not_invent_one(tmp_path):
    [facts] = _js(tmp_path, ("routineFacts", [_row(), CLOCK]))
    assert "Created by" not in {f["label"] for f in facts}


def test_last_run_reads_like_the_list_column_not_like_an_iso_string(tmp_path):
    out = _js(
        tmp_path,
        ("routineFacts", [_row(last_result={"status": "ok", "at": "2026-10-23T12:00:00Z"}), CLOCK]),
        ("routineFacts", [_row(last_result={"status": "ok", "at": "2026-01-02T04:00:00Z"}), CLOCK]),
        ("routineFacts", [_row(last_result={"status": "ok", "at": "2025-12-31T23:00:00Z"}), CLOCK]),
        ("routineFacts", [_row(last_result={"status": "ok", "at": "not a time"}), CLOCK]),
    )
    assert _facts(out[0])["last-run"] == "Today 12:00"
    assert _facts(out[1])["last-run"] == "Jan 2 04:00"
    assert _facts(out[2])["last-run"] == "Dec 31, 2025"
    assert _facts(out[3])["last-run"] == ""                                            # 못 읽는 시각은 대시로 남는다 - ISO 를 그대로 보이지 않는다


# ── 줄 상세: Technical details ──────────────────────────────────────────────

def test_technical_details_keep_the_raw_source_and_never_render_json(tmp_path):
    windows = _row(source="windows_task_scheduler", source_ref="/Vendor/Updater", details={"actions": [{"execute": "C:/app/up.exe", "arguments": "--quiet"}, {"execute": "C:/app/b.exe", "arguments": ""}]},
                   last_result={"status": "ok", "at": "2026-10-22T04:00:00Z", "code": 0, "run_id": "run_x1"})
    out = _js(
        tmp_path,
        ("routineTechnical", [_row()]),
        ("routineTechnical", [windows]),
        ("routineTechnical", [_row(details={"shadow": False, "paused_by_nabla": True, "source_profile": "personal", "run_profile": "worker", "timezone": "Asia/Seoul"})]),
        ("routineTechnical", [_row(details={"nested": {"a": 1, "b": {"c": "deep"}}, "list": ["x", "", None, "y"], "weird_key_name": "v", "empty": "", "nothing": None})]),
    )
    plain = _tech(out[0])
    assert plain["source-ref"] == ("Source reference", "Ubuntu:crontab:3")                                  # 원 참조는 접힌 곳에 그대로
    assert "exit-code" not in plain                                                                       # 종료 코드는 화면에 없다(D736)
    assert plain["detail-distro"] == ("Linux environment", "Ubuntu")
    assert plain["detail-distro_ref"] == ("Environment tag", "distro-ab12cd")
    assert list(plain)[0] == "source-ref"
    task = _tech(out[1])
    assert task["run-id"] == ("Run ID", "run_x1")
    assert task["detail-actions"] == ("Runs", "C:/app/up.exe --quiet\nC:/app/b.exe")                       # 명령은 한 줄씩 - JSON 이 아니다
    flags = _tech(out[2])
    assert flags["detail-shadow"] == ("Shadow mode", "No") and flags["detail-paused_by_nabla"] == ("Original paused by Nabla", "Yes")
    assert flags["detail-source_profile"] == ("Source profile", "personal") and flags["detail-run_profile"] == ("Run profile", "worker")
    assert "detail-timezone" not in flags                                                                 # 시간대는 Schedule 사실에 이미 있다
    odd = _tech(out[3])
    assert odd["detail-nested"] == ("Nested", "a: 1, b: c: deep")                                          # 모르는 칸 이름은 읽기 좋게, 객체는 칸: 값
    assert odd["detail-list"] == ("List", "x\ny")
    assert odd["detail-weird_key_name"] == ("Weird key name", "v")
    assert "detail-empty" not in odd and "detail-nothing" not in odd                                       # 빈 값은 줄을 만들지 않는다
    for items in out:
        for item in items:
            assert not re.search(r"[{}\[\]]|undefined|null|\[object", item["value"]), item                 # 값 어디에도 JSON · 빈 값 찌꺼기가 없다


def test_technical_details_of_a_bare_row_are_empty_not_an_error(tmp_path):
    out = _js(tmp_path, ("routineTechnical", [{}]), ("routineTechnical", [None]), ("routineTechnical", [{"details": "x", "last_result": 5}]))
    assert out == [[], [], []]


# ── Places checked ──────────────────────────────────────────────────────────

def test_sources_say_what_each_place_returned_in_plain_words(tmp_path):
    out = _js(
        tmp_path,
        ("sourceSummary", [{"source": "nabla", "status": "ok", "count": 3, "errors": []}]),
        ("sourceSummary", [{"source": "windows_task_scheduler", "status": "not_detected", "count": 0, "errors": []}]),
        ("sourceSummary", [{"source": "wsl", "status": "error", "count": 0, "errors": [{"source": "wsl", "message": "Cannot inspect this source safely"}, {"message": ""}, "plain text"]}]),
        ("sourceSummary", [{"source": "hermes", "status": "error", "count": 2, "errors": []}]),
        ("sourceSummary", [{"source": "owner_rules", "status": "error", "count": 0, "errors": [{"message": "Cannot read owner rules safely"}]}]),
        ("sourceSummary", [{"source": "something_new", "status": "paused", "count": 1}]),
        ("sourceSummary", [{"source": "nabla", "status": "ok", "count": 0}]),
        ("sourceSummary", [{}]),
        ("sourceSummary", [None]),
    )
    assert out[0] == {"name": "Nabla", "text": "3 found", "failed": False, "errors": []}
    assert out[1] == {"name": "Windows Task Scheduler", "text": "Nothing found", "failed": False, "errors": []}
    assert out[2] == {"name": "WSL", "text": "Couldn't read", "failed": True, "errors": ["Cannot inspect this source safely", "plain text"]}   # 서버 문장은 그대로 남는다
    assert out[3]["text"] == "2 found, some could not be read" and out[3]["failed"] is True
    assert out[4]["name"] == "Owner rules"
    assert out[5] == {"name": "Something new", "text": "Paused", "failed": False, "errors": []}                                          # 낯선 값도 사람 말로 다듬는다
    assert out[6]["text"] == "Nothing found"
    assert out[7]["name"] == "Unknown" and out[7]["text"] == "Unknown" and out[8]["name"] == "Unknown"
    for item in out:
        assert not re.search(r"not_detected|\bok\b|\berror\b", item["text"]), item                                                        # 날 status 열거 값이 화면에 없다


def test_the_heading_counts_places_that_could_not_be_read_even_when_folded(tmp_path):
    out = _js(
        tmp_path,
        ("sourcesHeading", [[]]),
        ("sourcesHeading", [None]),
        ("sourcesHeading", [[{"status": "ok"}, {"status": "not_detected"}]]),
        ("sourcesHeading", [[{"status": "error"}, {"status": "ok"}, {"status": "ERROR"}]]),
    )
    assert out == ["Places checked", "Places checked", "Places checked", "Places checked · 2 could not be read"]


# ── Hermes 가져오기 ─────────────────────────────────────────────────────────

def test_the_import_has_three_steps_and_knows_which_one_it_is_on(tmp_path):
    profiles = {"profiles": [{"id": "p"}]}
    out = _js(
        tmp_path,
        ("HERMES_STEPS", []),
        ("hermesStep", [{}]),
        ("hermesStep", [None]),
        ("hermesStep", [{"detected": {"profiles": []}}]),                                                  # 찾았는데 프로필이 없으면 아직 1단계
        ("hermesStep", [{"detected": profiles}]),
        ("hermesStep", [{"detected": profiles, "preview": {"preview_id": "x"}, "selected": []}]),           # 미리보기만 있고 고른 것이 없으면 2단계
        ("hermesStep", [{"detected": profiles, "preview": {"preview_id": "x"}, "selected": ["a"]}]),
    )
    assert out[0] == ["Find Hermes", "Choose jobs", "Import"]
    assert out[1:] == [1, 1, 1, 2, 2, 3]


def test_a_profile_line_says_where_it_lives_and_counts_jobs(tmp_path):
    out = _js(
        tmp_path,
        ("hermesWhere", [{"host": "native", "distro": None}]),
        ("hermesWhere", [{"host": "wsl", "distro": "Ubuntu"}]),
        ("hermesWhere", [{"host": "wsl", "distro": ""}]),
        ("hermesWhere", [{}]),
        ("hermesWhere", [None]),
        ("jobsLabel", [0]), ("jobsLabel", [1]), ("jobsLabel", [3]), ("jobsLabel", [None]), ("jobsLabel", ["2"]),
    )
    assert out[:5] == ["on this computer", "in Ubuntu (WSL)", "in WSL", "on this computer", "on this computer"]
    assert out[5:] == ["0 jobs", "1 job", "3 jobs", "0 jobs", "0 jobs"]


def test_a_job_schedule_reads_in_words_and_the_expression_stays_in_technical_details(tmp_path):
    out = _js(
        tmp_path,
        ("hermesSchedule", [{"cron": "0 6 * * *", "timezone": "UTC"}, CLOCK]),
        ("hermesSchedule", [{"cron": "30 18 * * *"}, CLOCK]),
        ("hermesSchedule", [{"cron": "15 * * * *"}, CLOCK]),
        ("hermesSchedule", [{"cron": "0 9 * * 1"}, CLOCK]),                                                # 말로 못 바꾸는 식은 Custom schedule
        ("hermesSchedule", [{"cron": "*/5 * * * *"}, CLOCK]),
        ("hermesSchedule", [{"cron": "61 6 * * *"}, CLOCK]),
        ("hermesSchedule", [{"cron": "0 25 * * *"}, CLOCK]),
        ("hermesSchedule", [{"once_at": "2026-11-01T09:00:00+09:00", "timezone": "Asia/Seoul"}, CLOCK]),
        ("hermesSchedule", [{"once_at": "garbage"}, CLOCK]),
        ("hermesSchedule", [{}, CLOCK]),
        ("hermesSchedule", [None, CLOCK]),
        ("hermesJobTechnical", [{"cron": "0 9 * * 1", "timezone": "UTC"}]),
        ("hermesJobTechnical", [{"once_at": "2026-11-01T09:00:00+09:00"}]),
        ("hermesJobTechnical", [{}]),
        ("hermesJobTechnical", [None]),
    )
    assert out[:11] == ["Every day at 06:00", "Every day at 18:30", "Every hour at minute 15", "Custom schedule", "Custom schedule",
                        "Custom schedule", "Custom schedule", "Once on Nov 1 09:00", "One-time reminder", "Unsupported schedule", "Unsupported schedule"]
    assert out[11] == [{"label": "Cron expression", "value": "0 9 * * 1"}]
    assert out[12] == [{"label": "Run once at", "value": "2026-11-01T09:00:00+09:00"}]
    assert out[13] == [] and out[14] == []                                                                  # 보일 원문이 없으면 접힌 칸도 없다


def test_a_log_line_reads_as_what_happened_and_unknown_events_are_tidied(tmp_path):
    events = [
        {"event": "automation.fired", "run_id": "run_1"},
        {"event": "automation.completed", "result": "completed"},
        {"event": "automation.completed", "result": "failed"},
        {"event": "automation.completed", "result": "timeout"},
        {"event": "automation.completed", "result": "completed", "reason": "recovered"},
        {"event": "automation.completed"},
        {"event": "automation.skipped", "reason": "daily_cap"},
        {"event": "automation.skipped", "reason": "overlap"},
        {"event": "automation.skipped", "reason": "agent_missing"},
        {"event": "automation.skipped", "reason": "something_else"},
        {"event": "automation.skipped"},
        {"event": "automation.missed", "policy": "latest"},
        {"event": "automation.changed", "enabled": True},
        {"event": "automation.changed", "enabled": False},
        {"event": "automation.changed", "original": "pause"},
        {"event": "automation.changed", "original": "resume"},
        {"event": "automation.changed", "deleted": True},
        {"event": "automation.changed"},
        {"event": "notify.sent"}, {"event": "notify.suppressed"},
        {"event": "alert.sent"}, {"event": "alert.failed"}, {"event": "alert.suppressed"}, {"event": "alert.queued"},
        {"event": "brand.new_event"}, {"event": ""}, {}, None,
    ]
    out = _js(tmp_path, *[("hermesEventText", [e]) for e in events])
    assert out == [
        "Run started", "Run finished", "Run ended · Failed", "Run ended · Timeout", "Run finished · recovered after a restart", "Run ended",
        "Skipped · Daily run limit reached", "Skipped · Already running", "Skipped · Its agent is missing", "Skipped", "Skipped",
        "Missed a scheduled time", "Turned on", "Turned off", "Original cron paused", "Original cron resumed", "Routine deleted", "Settings changed",
        "Report saved in Nabla", "Report unchanged", "Alert sent", "Alert failed", "Alert skipped", "Alert queued",
        "Brand new event", "Event", "Event", "Event",
    ]


def test_a_time_falls_back_to_the_raw_text_then_to_the_fallback(tmp_path):
    out = _js(
        tmp_path,
        ("whenOr", ["2026-10-23T12:00:00Z", "soon", CLOCK]),
        ("whenOr", ["not a time", "soon", CLOCK]),
        ("whenOr", ["", "soon", CLOCK]),
        ("whenOr", [None, "soon", CLOCK]),
        ("whenOr", [None]),
    )
    assert out == ["Today 12:00", "not a time", "soon", "soon", ""]


def test_a_time_inside_a_sentence_starts_small(tmp_path):
    """`Next run tomorrow 09:00` - 날의 말만 작게 시작하고 달의 이름은 그대로다."""
    out = _js(
        tmp_path,
        ("whenInside", ["2026-10-23T12:00:00Z", "—", CLOCK]),
        ("whenInside", ["2026-10-24T09:00:00Z", "—", CLOCK]),
        ("whenInside", ["2026-11-02T09:00:00Z", "—", CLOCK]),
        ("whenInside", [None, "—", CLOCK]),
    )
    assert out == ["today 12:00", "tomorrow 09:00", "Nov 2 09:00", "—"]


# ── 문구 규칙 ───────────────────────────────────────────────────────────────

def test_every_string_the_module_returns_obeys_the_copy_rules(tmp_path):
    """늘 보이는 글 100자 이하(C1) · 느낌표 · `just` 류 · 구현 낱말 · 한글 · en dash 가 없다(C7 · C11 · C13)."""
    jobs = [{"cron": c} for c in ("0 6 * * *", "5 * * * *", "1 2 3 4 5")] + [{"once_at": "2026-11-01T09:00:00+09:00", "timezone": "Asia/Seoul"}, {}]
    rows = [_row(), _row(source="hermes", details={"profile": "p"}), _row(source="personal"), _row(source="nabla"), _row(source="windows_task_scheduler"), {}]
    sources = [{"source": s, "status": st, "count": n} for s in ("nabla", "hermes", "wsl", "owner_rules", "x") for st in ("ok", "error", "not_detected", "paused") for n in (0, 2)]
    events = [{"event": e} for e in ("automation.fired", "automation.completed", "automation.skipped", "automation.changed", "alert.sent", "x.y")]
    events += [{"event": "automation.changed", "created": True, "by": "del"}, {"event": "automation.changed", "restored": True},
               *({"event": "automation.skipped", "reason": r} for r in ("unsupported", "binding_mismatch", "agent_unavailable", "read_only_unenforced"))]
    rows += [_row(source="nabla", schedule=c, details={"schedule_raw": c, "timezone": "Asia/Seoul"}) for c in ("0 9 * * 1-5", "*/15 * * * *", "2026-11-01T09:00:00+09:00")]
    calls = ([("routineFacts", [r, CLOCK]) for r in rows] + [("routineTechnical", [r]) for r in rows] + [("sourceSummary", [s]) for s in sources]
             + [("hermesSchedule", [j, CLOCK]) for j in jobs] + [("hermesEventText", [e]) for e in events] + [("sourcesHeading", [sources]), ("HERMES_STEPS", [])]
             + [("triggerText", [r, CLOCK]) for r in rows] + [("historyLines", [events, CLOCK])]
             + [("routineWhen", [r, CLOCK]) for r in rows + [_row(kind="service"), _row(schedule=None, details={}), _row(source="nabla", details={"schedule_raw": "0 9 1 * 1"})]]
             + [("routineBlurb", [r, None]) for r in rows + [_row(name=""), _row(source="hermes", name="job-x", source_ref="p:x")]]
             + [("routineBlurb", [_row(), {"runner": "agent", "task": {"template": "Read the mail."}}])])
    flat: list[str] = []

    def walk(value):
        if isinstance(value, str):
            flat.append(value)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(_js(tmp_path, *calls))
    assert len(flat) > 100                                                   # 양성 대조: 훑은 글이 비지 않았다
    banned = re.compile(r"\b(?:please|simply|just|harness|headless|roster|argv|pty)\b|\bACP\b|\bNote:|[!\u3131-\u318e\uac00-\ud7a3]", re.IGNORECASE)
    for text in flat:
        assert len(text) <= 100, text
        assert EN_DASH not in text, text
        assert not banned.search(text), text
        assert not re.search(r"\bundefined\b|\bnull\b|\bNaN\b|\[object", text), text


def test_a_run_the_cost_gate_stopped_says_why(tmp_path):
    # 비용 문이 막은 회차(`RunRefused.code`, 스케줄러가 완료 장부 · 기록에 적는다)는 까닭 없는 Failed 로 남지 않는다
    nabla = {"source": "nabla", "schedule": "0 9 * * 1-5", "details": {"schedule_raw": "0 9 * * 1-5", "timezone": "Asia/Seoul"}}
    failed = lambda reason: {**nabla, "last_result": {"status": "failed", "at": "2026-10-23T09:00:00Z", "reason": reason}}   # noqa: E731
    codes = ("needs_cost_approval", "cost_bound_unavailable", "daily_cap_reached", "estimate_grew", "something_else")
    out = _js(
        tmp_path,
        *(("routineFacts", [_row(**failed(r)), CLOCK]) for r in codes),
        ("hermesEventText", [{"event": "automation.completed", "result": "launch_failed", "reason": "needs_cost_approval"}]),
        ("hermesEventText", [{"event": "automation.completed", "result": "launch_failed"}]),
    )
    assert [_facts(o)["last-result"] for o in out[:len(codes)]] == [
        "Failed · Waiting for a cost approval in Inbox", "Failed · Nabla can't cap its cost",
        "Failed · Daily spending limit reached", "Failed · Its cost estimate grew; approve it again in Inbox", "Failed"]
    assert out[len(codes):] == ["Run ended · Failed · Waiting for a cost approval in Inbox", "Run ended · Failed"]


def test_details_show_what_a_del_routine_does_before_it_is_turned_on(tmp_path):
    # 승인은 과제 글을 묶지 않는다 - 사람이 Routines 에서 켜기 전에 과제 · 웹 허용 · 보고를 본다. 가져온 Routine 의 과제는 Hermes 프롬프트라 싣지 않는다
    made = {"id": "inbox-digest", "runner": "agent", "task": {"template": "  Read yesterday's mail.\nList what needs a reply.  "},
            "network": True, "notify": {"when": "every_run", "channels": ["nabla"]}}
    quiet = {**made, "id": "quiet", "network": False, "notify": {"when": "never"}}
    imported = {"id": "hermes-0123456789abcdef01234567", "task": {"template": "secret hermes prompt"}, "notify": {"when": "changed"}}
    listed = {"routines": [made, quiet, imported, {"runner": "agent"}, None, "x"]}
    out = _js(tmp_path, ("delDefinitions", [listed]), ("delDefinitions", [None]),
              ("routineFacts", [_row(source="nabla"), {**CLOCK, "definition": made}]),
              ("routineFacts", [_row(source="nabla"), {**CLOCK, "definition": quiet}]),
              ("routineFacts", [_row(source="nabla"), {**CLOCK, "definition": imported}]),
              ("routineFacts", [_row(source="nabla"), CLOCK]))
    assert sorted(out[0]) == ["inbox-digest", "quiet"] and out[1] == {}
    facts = _facts(out[2])
    assert facts["task"] == "Read yesterday's mail.\nList what needs a reply."
    assert facts["web"] == "Allowed" and facts["report"] == "After every run"
    assert _facts(out[3])["web"] == "Not allowed" and _facts(out[3])["report"] == "Never"
    assert "task" not in _facts(out[4]) and "task" not in _facts(out[5])
    assert [f["key"] for f in out[2]][:2] == ["where", "schedule"]                      # 무엇을 · 언제가 먼저고 어떻게 끝났는지는 뒤다


# ── 바깥의 요청으로 도는 Routine(webhook, D824) - `frontend/src/lib/routineWebhook.js` ──
WEBHOOK = MODULE.with_name("routineWebhook.js")
HOOK = {"kind": "webhook", "timezone": "UTC", "hook": "a1b2c3d4e5f60718",
        "filters": [{"path": "body.action", "op": "in", "values": ["opened", "re, opened"]}, {"path": "headers.x-event", "op": "exists"},
                    {"path": "body.draft", "op": "not_equals", "value": "true"}],
        "signature": {"header": "x-hub-signature-256", "encoding": "hex", "prefix": "sha256="},
        "dedupe_key": "{{headers.x-github-delivery}}", "combine": {"key": "{{body.number}}", "seconds": 60}}


def test_the_webhook_form_sends_back_what_it_was_given(tmp_path):
    [fields, empty] = _js(tmp_path, ("webhookFields", [HOOK]), ("webhookFields", [{"kind": "schedule", "cron": "0 9 * * *"}]), module=WEBHOOK)
    typed = {**fields, "filters": [{**fields["filters"][0], "value": " opened , closed ,"}, {"path": " ", "op": "equals", "value": "left empty"}],
             "header": " X-Sign ", "secret": "hush", "dedupeKey": "", "combineKey": " "}
    [same, nothing, changed] = _js(tmp_path, *(("webhookTerms", [each]) for each in (fields, empty, typed)), module=WEBHOOK)
    assert same == {key: value for key, value in HOOK.items() if key not in ("kind", "timezone", "hook")}      # 쉼표가 든 값도 나뉘지 않는다
    assert nothing == {}
    assert changed == {"filters": [{"path": "body.action", "op": "in", "values": ["opened", "closed"]}],
                       "signature": {"header": "X-Sign", "encoding": "hex", "prefix": "sha256=", "secret": "hush"}}


def test_a_webhook_says_which_requests_run_it_and_what_came(tmp_path):
    row = _row(source="nabla", schedule=None, details={"timezone": "UTC"}, definition={"runner": "agent", "trigger": HOOK, "task": {"template": "Triage"}})
    [when, facts, renewed] = _js(tmp_path, ("routineWhen", [row]), ("routineFacts", [row, {"definition": row["definition"]}]),
                                 ("hermesEventText", [{"event": "automation.changed", "address": True}]))
    assert when == "On a webhook" and next(fact for fact in facts if fact["key"] == "schedule")["value"] == "On a webhook" and renewed == "New webhook address"

    requests = [({"outcome": "waiting"}, "Waiting", "idle"), ({"outcome": "waiting", "reason": "daily_cap"}, "Waiting · Daily run limit reached", "idle"),
                ({"outcome": "skipped", "reason": "changed"}, "Skipped · Routine settings changed", "warn"),
                ({"outcome": "started", "run_id": "r"}, "Started a run", "idle"), ({"outcome": "filtered", "detail": "body.action"}, "Filtered out · body.action", "idle"),
                ({"outcome": "failed", "reason": "needs_cost_approval"}, "Couldn't start · Waiting for a cost approval in Inbox", "err"),
                ({"outcome": "failed", "reason": "launch_failed"}, "Couldn't start", "err"), ({"outcome": "something_new"}, "Received", "unknown")]
    got = _js(tmp_path, ("webhookRules", [HOOK]), ("webhookRules", [{"kind": "webhook"}]), *(("requestWords", [request]) for request, _, _ in requests),
              ("requestText", [{"method": "POST", "query": "a=1", "headers": {"x-event": "push"}, "body": '{"n":1}'}]),
              ("requestText", [{"method": "PUT", "query": "", "headers": {}, "body": '{"n":', "cut": True}]), module=WEBHOOK)
    assert got[0] == ["body.action is one of opened, re, opened", "headers.x-event exists", "body.draft does not equal true", "Signed in x-hub-signature-256",
                      "Skips repeats of {{headers.x-github-delivery}}", "Combines requests with the same {{body.number}} for 60 seconds"] and got[1] == []
    assert got[2:-2] == [{"tone": tone, "text": text} for _, text, tone in requests]
    assert got[-2:] == ['POST ?a=1\nx-event: push\n\n{\n  "n": 1\n}', 'PUT\n\n{"n":\n[cut]']
