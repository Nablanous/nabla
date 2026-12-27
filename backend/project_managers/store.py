"""누가 어느 프로젝트를 맡았는가(D813) - `config/project-managers.json` 하나다. 비서가 제 사람의 답을 받아 적고(`take`), 주인은 화면에서 거두거나 할 말을 남긴다.

프로젝트마다 비서 하나이고, 한 비서가 여럿을 맡을 수 있다. 연결 문서는 바꾸지 않으므로, 기록을 지우면 맡은 동안의 규칙(`rule`)은 그 순간 사라진다. 읽지 못한 기록은 빈 것으로 보지
않는다(503) - 빈 것으로 보면 다음 저장이 다른 프로젝트의 기록을 지운다.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from backend import atomic_io, filelock, reports, safepath, storage, tasks, text_clean

SCHEMA = 1
GOAL_MAX = 2_000
NOTE_MAX = 2_000
NOTES_KEPT = 20
LOCK_SECONDS = 5.0
CHECK = "PT1H"                             # 비서가 따로 말하지 않으면 1시간마다 확인하고 매일 저녁에 보고한다
REPORT = {"every": "P1D", "at": "18:00"}
UNREADABLE = "Nabla could not read who manages the projects. Fix or remove config/project-managers.json, or try again in a moment"
NO_GOAL = ("goal is needed the first time: what your person wants from this project, in their words. If they did not say, propose one. "
           "They see it in the question")
TAKEN = "Another assistant took this project a moment ago. Ask your person again with a new request_id"

_PROJECT_ID = re.compile(r"[0-9a-f]{16}\Z")
_FIELDS = {"assistant": str, "since": (str, type(None)), "bot": (dict, type(None)), "goal": str, "check": str, "report": dict, "notes": list,
           "report_since": str, "created_at": str, "updated_at": str}

Row = dict[str, Any]


class Unreadable(tasks.TaskError):
    status = 503


def _path() -> Path:
    return storage.root() / "config" / "project-managers.json"


def load() -> dict[str, Row]:
    """프로젝트 id → 기록. 파일이 없을 때만 비어 있다."""
    try:
        doc = json.loads(atomic_io.read_text(_path()))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise Unreadable(UNREADABLE) from exc
    rows = doc.get("managers") if isinstance(doc, dict) and doc.get("schema") == SCHEMA else None
    if not isinstance(rows, dict) or not all(_PROJECT_ID.fullmatch(key) and _whole(row) for key, row in rows.items()):
        raise Unreadable(UNREADABLE)
    return rows


def _whole(row: Any) -> bool:
    return isinstance(row, dict) and all(isinstance(row.get(key), kind) for key, kind in _FIELDS.items())


def _change(project_id: str, make: Callable[[Optional[Row]], Optional[Row]]) -> Optional[Row]:
    """잠금 안에서 기록 하나를 앞의 것에서 다시 짓는다(`None` 이면 지운다). 새 기록을 돌려준다."""
    with filelock.exclusive(_path().with_suffix(".lock"), timeout=LOCK_SECONDS):
        rows = load()
        before = rows.pop(project_id, None)
        after = make(before)
        if after is not None:
            rows[project_id] = after
        if after != before:
            atomic_io.write_json(_path(), {"schema": SCHEMA, "managers": rows})
    return after


#: 비서 하나 - 열쇠(`assistant_threads.Caller.key`)와, 이 PC 의 연결이면 만든 때다. 지웠다가 같은 이름으로 다시 만든 연결은 다른 비서다
Assistant = tuple[str, Optional[str]]


def holder(row: Optional[Mapping[str, Any]]) -> Optional[Assistant]:
    return (row["assistant"], row["since"]) if row else None


def parse(body: Mapping[str, Any]) -> dict[str, Any]:
    """비서가 적은 칸만 - 목표 · 확인 주기 · 보고의 주기와 때. 틀린 칸은 여기서 400 이다."""
    return {**({"goal": _text(body["goal"], "goal", GOAL_MAX)} if body.get("goal") is not None else {}),
            **{key: _cadence(body[key], key) for key in ("check", "report_every") if body.get(key) is not None},
            **({"report_at": _time(body["report_at"])} if body.get("report_at") is not None else {})}


def drafted(before: Optional[Row], work: Mapping[str, Any]) -> dict[str, Any]:
    """앞의 것(`before` 는 이 비서의 기록일 때만)에 적은 칸을 얹은 `{goal, check, report}`. 적지 않은 칸은 앞의 것이고, 처음이면 정해 둔 것이다."""
    last = before or {"goal": None, "check": CHECK, "report": REPORT}
    goal, every = work.get("goal") or last["goal"], work.get("report_every") or last["report"]["every"]
    if goal is None:
        raise tasks.Invalid(NO_GOAL)
    at = work.get("report_at") or last["report"]["at"] or REPORT["at"]
    return {"goal": goal, "check": work.get("check") or last["check"], "report": {"every": every, "at": at if every.endswith("D") else None}}


def put(project_id: str, job: Mapping[str, Any], assistant: Assistant, *, bot: Optional[Mapping[str, str]], instead_of: Optional[Assistant],
        now: datetime) -> Row:
    """맡거나 고친다. `job` 은 `drafted` 의 답이고, `instead_of` 는 사람에게 물을 때 맡고 있던 비서다 - 그새 다른 비서의 것이 되었으면 409 다. 같은 비서가 고치면 맡은 때와 주인의 말이
    그대로다."""
    stamp = reports.stamp(now)

    def make(before: Optional[Row]) -> Row:
        if holder(before) not in (assistant, instead_of):
            raise tasks.Conflict(TAKEN)
        row = {"assistant": assistant[0], "since": assistant[1], "bot": dict(bot) if bot else None, **job, "notes": [], "report_since": stamp,
               "created_at": stamp, "updated_at": stamp}
        if before is None or holder(before) != assistant:
            return row
        # 보고의 때는 주기를 정한 순간부터 잰다 - 주기를 바꾸자마자 늦은 보고가 되지 않는다
        return {**row, "bot": row["bot"] or before["bot"], "notes": before["notes"], "created_at": before["created_at"],
                "report_since": before["report_since"] if before["report"] == row["report"] else stamp}

    return _change(project_id, make)


def drop(project_id: str) -> Optional[Row]:
    """기록을 지우고, 지운 것을 돌려준다."""
    gone: list[Optional[Row]] = []
    _change(project_id, gone.append)       # `append` 의 답은 None 이다 - 기록이 없어진다
    return gone[0]


def note(project_id: str, text: Any, *, now: datetime) -> Optional[Row]:
    """주인이 맡은 비서에게 남기는 말 하나 - 다음 확인 때 비서가 읽는다. 맡은 비서가 없으면 None 이다."""
    said = {"at": reports.stamp(now), "text": _text(text, "text", NOTE_MAX)}
    return _change(project_id, lambda row: row and {**row, "notes": [*row["notes"], said][-NOTES_KEPT:]})


def _text(value: Any, what: str, most: int) -> str:
    text = text_clean.strip(value)[0].strip()
    if not text or len(text) > most:
        raise tasks.Invalid(f"{what} must be 1-{most:,} characters")
    return text


def _cadence(value: Any, what: str) -> str:
    try:
        cadence = reports.normalize_cadence(value)
    except tasks.Invalid:
        cadence = None
    if cadence is None:
        raise tasks.Invalid(f"{what} must be P<n>D (days) or PT<n>H (hours)")
    return cadence


def _time(value: Any) -> str:
    try:
        return reports.normalize_expected_at(value) or REPORT["at"]
    except tasks.Invalid:
        raise tasks.Invalid("report_at must be a time of day as HH:MM (24-hour), on your person's computer") from None


# ── 마지막 확인 ───────────────────────────────────────────────────────────────
def _seen_path(project_id: str) -> Optional[Path]:
    return safepath.child(tasks.inbox_dir() / "project-managers", project_id, ".json")


def checked(project_id: str, assistant: str, *, now: datetime) -> None:
    """맡은 비서가 지금 이 프로젝트를 보았다. 적지 못해도 비서의 읽기는 그대로 답한다."""
    path = _seen_path(project_id)
    if path is not None:
        try:
            atomic_io.write_json(path, {"assistant": assistant, "at": reports.stamp(now)})
        except OSError:
            pass


def last_check(project_id: str, assistant: str) -> Optional[str]:
    doc = tasks._read_obj(_seen_path(project_id)) or {}
    return doc["at"] if doc.get("assistant") == assistant and isinstance(doc.get("at"), str) else None
