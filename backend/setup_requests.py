"""D894. 사람의 결정을 기다리는 설정 요청. 지금은 Routine 하나라 정의 잠금으로 요청도 함께 직렬화한다."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timedelta

from backend import atomic_io, read_scope, safepath, storage
from backend.automations import agent_authoring, authoring, setup_proposal, store

log = logging.getLogger(__name__)

_HANDLERS = {"routine": setup_proposal}
_ID = re.compile(r"sur_[0-9a-f]{32}")
_STATES = ("pending", "applied", "declined", "replaced", "expired")
_TTL = timedelta(days=7)
_PENDING_MAX = 20
_TOTAL_PENDING_MAX = 100
_PAYLOAD_MAX = 64 * 1024
_TOO_DEEP = "The settings are nested too deeply."
_RETENTION = timedelta(days=30)
_MARKER_FIELDS = ("id", "kind", "target", "state", "created_at", "decided_at")


class RequestError(ValueError):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def _directory():
    return storage.root() / "config" / "setup-requests"


def _path(ident):
    if isinstance(ident, str) and _ID.fullmatch(ident):
        path = safepath.child(_directory(), ident, ".json")
        if path and not path.is_symlink():
            return path
    raise RequestError("Setup request not found", 404)


def _write(row):
    atomic_io.write_json(_path(row["id"]), row)


def _close(row, state, now):
    asked = row.pop("asked_review", None)
    if state != "applied" and asked is not None:
        row["review"] = asked
        row.pop("picked", None)
    row.update(state=state, decided_at=now.isoformat())
    _write(row)


def _expires(row):
    return datetime.fromisoformat(row["created_at"]) + _TTL


def _valid(row):
    if (not isinstance(row.get("kind"), str) or row["kind"] not in _HANDLERS or row.get("state") not in _STATES
            or not isinstance(row.get("target"), str) or not store.ID.fullmatch(row["target"])):
        return False
    try:
        if _expires(row).tzinfo is None:
            return False
        if row["state"] != "pending" and datetime.fromisoformat(row["decided_at"]).tzinfo is None:
            return False
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    if "thread_id" in row:
        return (row["state"] != "pending" and row.keys() == {*_MARKER_FIELDS, "thread_id"}
                and isinstance(row["thread_id"], str) and bool(row["thread_id"].strip()))
    origin = row.get("origin")
    return (row.get("change") in ("create", "update") and type(row.get("turn_on")) is bool
            and isinstance(row.get("payload"), dict) and isinstance(row.get("by"), str) and bool(row["by"].strip())
            and isinstance(origin, dict) and isinstance(origin.get("thread_id"), str) and bool(origin["thread_id"].strip())
            and ("picked" not in row or _HANDLERS[row["kind"]].valid_picks(row["picked"]))
            and ("asked_review" not in row or _valid_review(row, row["asked_review"]))
            and _valid_review(row, row.get("review")))


def _valid_review(row, review):
    return (isinstance(review, dict) and review.keys() - {"warnings"} == {"before", "after", "raises", "mark"}
            and isinstance(review.get("warnings", []), list) and all(isinstance(w, str) for w in review.get("warnings", []))
            and isinstance(review["after"], dict) and review["after"].get("id") == row["target"]
            and type(review["after"].get("enabled")) is bool and isinstance(review["raises"], list)
            and isinstance(review["mark"], str)
            and (review["before"] is None if row["change"] == "create" else isinstance(review["before"], dict)))


def _read(ident, now):
    row = store.read(_path(ident))
    if not isinstance(row, dict) or row.get("id") != ident:
        raise RequestError("Setup request not found", 404)
    if not _valid(row):
        raise RequestError("This setup request cannot be read")
    if row["state"] == "pending":
        # 정의가 먼저 커밋된다. 만료나 거절보다 이미 적용한 사실이 앞선다.
        if _HANDLERS[row["kind"]].applied(row, now):
            _close(row, "applied", now)
        elif now >= _expires(row):
            _close(row, "expired", _expires(row))
    return row


def _all(now, *, state=None):
    """목록에는 해당 상태의 카드만, 새 요청에는 정리 뒤 남은 대기 건만 준다."""
    for path in _directory().glob("sur_*.json"):
        if not _ID.fullmatch(path.stem):
            continue
        try:
            row = _read(path.stem, now)
            if state is not None:
                if row["state"] == state:
                    yield _view(row, now)
            elif row["state"] == "pending":
                yield row
            elif "review" in row and now - datetime.fromisoformat(row["decided_at"]) >= _RETENTION:
                marker = {key: row[key] for key in _MARKER_FIELDS}
                _write({**marker, "thread_id": row["origin"]["thread_id"]})
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
            log.warning("Skipping setup request %s", path.stem)


def _review(row, now, *, asking=False):
    try:
        review, definitions = _HANDLERS[row["kind"]].review(row, now)
    except authoring.RoutineConflictError as exc:
        raise RequestError(str(exc)) from None
    except agent_authoring.RoutineAuthoringError as exc:
        raise RequestError(str(exc), exc.status if asking else 409) from None
    except ValueError as exc:
        raise RequestError(str(exc), 422 if asking else 409) from None
    # D823 의 켜기 지문과 달리 앞뒤 정의 전부, 요청한 값과 출처까지 묶는다.
    fields = {key: row[key] for key in ("id", "kind", "change", "turn_on", "by", "origin", "created_at", "payload")}
    if "picked" in row:
        fields.update(picked=row["picked"], asked_mark=row["asked_review"]["mark"])
    # 카드의 앞쪽은 마지막으로 켜져 있던 정의일 수 있다. 패치에 가린 저장본의 변경도 잡는다.
    raw = json.dumps([fields, review, definitions[0]], sort_keys=True, ensure_ascii=False, allow_nan=False)
    return {**review, "mark": hashlib.sha256(raw.encode("utf-8")).hexdigest()}, definitions


def _prepare(row, now, picked, *, detail=False):
    handler = _HANDLERS[row["kind"]]
    if picked is not None and not handler.valid_picks(picked):
        raise RequestError("Choose a permission or time limit shown on this card.", 422)
    # 앞선 승인이 정의를 쓰기 전에 끊겼을 수 있다. 매번 사본에서 선택 없이 시작한다.
    candidate = row.copy()
    candidate.pop("picked", None)
    candidate.pop("asked_review", None)
    asked, definitions = _review(candidate, now)
    candidate["review"] = asked
    if not detail and picked is None:
        return candidate, definitions, {}
    options = handler.choices(asked["after"])
    extra = {"choices": options, "asked_mark": asked["mark"]}
    if picked is not None:
        if any(value not in options.get(key, ()) for key, value in picked.items()):
            raise RequestError("This choice is unavailable for this routine.", 422)
        changes = handler.changes(asked["after"], picked)
        if changes:
            # 정의를 쓰기 전 중단되면 원안을, 쓴 뒤 중단되면 승인한 한 벌을 복구한다.
            candidate.update(picked=changes, asked_review=asked)
            candidate["review"], definitions = _review(candidate, now)
    return candidate, definitions, extra


def _view(row, now, *, detail=False, picked=None):
    """`picked` 는 기다리는 요청에만 얹는다. 다른 창이 먼저 결정했거나 기한이 지났으면 그 상태를 답한다."""
    if "thread_id" in row:
        # 옛 카드도 대화와 Routine 이 일치하는지 확인한 뒤 상태를 읽는다.
        return {**{key: row[key] for key in ("id", "kind", "state", "created_at", "thread_id")},
                "after": {"id": row["target"]}, "warnings": []}
    review, problem, extra = row["review"], None, {}
    if row["state"] == "pending":
        try:
            candidate, _, extra = _prepare(row, now, picked, detail=detail)
            review = candidate["review"]
        except RequestError as exc:
            if exc.status == 422:
                raise
            if picked is not None:
                raise RequestError("Review the original request before choosing new settings.", 422) from None
            # 승인할 수 없는 요청도 읽고 거절할 수 있게 처음의 앞뒤와 까닭을 보인다.
            review = {**row.get("asked_review", review), "mark": None}
            problem = str(exc)
            if detail:
                extra = {"choices": None, "asked_mark": None}
    asker = agent_authoring.caller_names()(row["by"])
    return {**{key: row[key] for key in ("id", "kind", "change", "state", "created_at", "by")}, **({"by_name": asker} if asker else {}),
            "turns_on": row["turn_on"], "thread_id": row["origin"]["thread_id"],
            "expires_at": _expires(row).isoformat(), "warnings": [], **review, "problem": problem, **extra}


def ask_create(payload, *, origin, by, turn_on=True, now=None):
    return _ask("routine", "create", None, payload, origin, by, turn_on, now)


def ask_update(target, payload, *, origin, by, turn_on=True, now=None):
    if not isinstance(target, str) or not store.ID.fullmatch(target):
        raise RequestError("Invalid routine ID", 400)
    return _ask("routine", "update", target, payload, origin, by, turn_on, now)


def _ask(kind, change, target, payload, origin, by, turn_on, now):
    thread = origin.get("thread_id") if isinstance(origin, dict) else None
    if not isinstance(thread, str) or not thread.strip() or not isinstance(by, str) or not by.strip():
        raise RequestError("A setup request needs a thread and an agent", 400)
    if not isinstance(payload, dict) or type(turn_on) is not bool:
        raise RequestError("Expected a settings object and a boolean turn_on", 400)
    try:
        size = len(json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))
    except RecursionError:
        raise RequestError(_TOO_DEEP, 422) from None
    except (ValueError, TypeError):
        raise RequestError("Send the settings as a valid JSON object.", 400) from None
    if size > _PAYLOAD_MAX:
        raise RequestError("Routine settings exceed 64 KB. Shorten the settings and try again.", 413)
    # JSON 으로 쓸 수 있어도 검증 중 복사는 더 많은 스택을 쓴다. 잠금과 쓰기 전에 깊이를 제한한다.
    pending = [(payload, 1)]
    while pending:
        value, depth = pending.pop()
        if depth > 64:
            raise RequestError(_TOO_DEEP, 422)
        children = value.values() if isinstance(value, dict) else value
        pending.extend((item, depth + 1) for item in children if isinstance(item, (list, dict, tuple)))
    with store.definitions_lock():
        now = now or authoring.clock()
        row = {"id": "sur_" + uuid.uuid4().hex, "kind": kind, "target": target, "change": change,
               "payload": payload, "turn_on": turn_on, "by": by, "origin": origin,
               "created_at": now.isoformat(), "state": "pending", "decided_at": None}
        row["review"], _ = _review(row, now, asking=True)
        count, total, replace = 0, 0, None
        for other in _all(now):
            same_thread = other["origin"]["thread_id"] == thread
            if other["kind"] == kind and other["target"] == row["target"]:
                if not same_thread:
                    raise RequestError("Another conversation already has a request for this routine")
                replace = other
                continue
            total += 1
            if same_thread:
                count += 1
        if total >= _TOTAL_PENDING_MAX:
            raise RequestError("There are 100 pending setup requests. Decline or approve a request and try again.", 429)
        if count >= _PENDING_MAX:
            raise RequestError("This conversation has 20 pending setup requests. Decline or approve one and try again.", 429)
        if replace:
            _close(replace, "replaced", now)
        _write(row)
        return row["id"]


def get(ident, *, picked=None, now=None):
    with store.definitions_lock(), read_scope.scope():
        now = now or authoring.clock()
        return _view(_read(ident, now), now, detail=True, picked=picked)


def list_requests(state="pending", *, now=None):
    if state not in _STATES:
        raise RequestError("Unknown setup request state", 400)
    with store.definitions_lock(), read_scope.scope():         # 요청마다 에이전트 목록을 다시 지으면 Routine 의 잠금을 몇 초씩 쥔다
        now = now or authoring.clock()
        return sorted(_all(now, state=state), key=lambda row: row["created_at"], reverse=True)


def _pending(ident, now):
    row = _read(ident, now)
    if row["state"] != "pending":
        raise RequestError("This setup request is no longer pending")
    return row


def approve(ident, seen, *, picked=None, now=None, recheck=None):
    with store.definitions_lock():
        now = now or authoring.clock()
        pending = _pending(ident, now)
        row, definitions, _ = _prepare(pending, now, picked)
        if not isinstance(seen, str) or seen != row["review"]["mark"]:
            raise RequestError("The settings changed. Review the request again.")
        handler = _HANDLERS[row["kind"]]
        try:
            with handler.lock_target(row["target"]):
                if recheck is not None:
                    recheck()
                if row != pending:
                    # 다시 본 뒤 승인한 경우에도 중단 복구가 그때 본 한 벌을 돌려주도록 남긴다.
                    _write(row)
                handler.apply(row, definitions, now)
        except RequestError:
            raise
        except ValueError as exc:
            raise RequestError(str(exc)) from None
        _close(row, "applied", now)
        return _view(row, now)


def decline(ident, *, now=None, recheck=None):
    with store.definitions_lock():
        now = now or authoring.clock()
        row = _pending(ident, now)
        if recheck is not None:
            recheck()
        _close(row, "declined", now)
        return _view(row, now)
