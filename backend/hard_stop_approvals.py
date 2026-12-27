"""하드 스톱 승인 기록. 판정한 서버만 요청하며 소비자는 현재 head/명세로 다시 잰다."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import time
from pathlib import Path
from typing import Any

from backend import atomic_io, audit, filelock, storage
from backend.private_paths import private_directory

_HEX = re.compile(r"^[0-9a-f]{64}$")
_HEAD = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_ID = re.compile(r"^hsa_[0-9a-f]{64}$")
_MAX_SECONDS = 86400


class ApprovalError(ValueError):
    """값과 호스트 경로를 싣지 않는 공개 오류."""

    def __init__(self, reason: str, message: str, status: int = 409):
        super().__init__(message)
        self.reason, self.status = reason, status


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _subject(value: dict) -> tuple[dict, dict]:
    """대상의 신원과 판에 묶이는 값을 나눈다. 모르는 필드는 거절한다."""
    if not isinstance(value, dict):
        raise ApprovalError("invalid_subject", "Invalid hard-stop approval subject", 400)
    kind = value.get("kind")
    if kind == "pr" and set(value) == {"kind", "repository", "number", "head"}:
        repository, number, head = value["repository"], value["number"], value["head"]
        if (isinstance(repository, str) and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
                and isinstance(number, int) and not isinstance(number, bool) and number > 0
                and isinstance(head, str) and _HEAD.fullmatch(head)):
            bound = {"kind": "pr", "repository": repository.lower(), "number": number, "head": head}
            return {key: bound[key] for key in ("kind", "repository", "number")}, bound
    if kind == "task" and set(value) == {"kind", "task_id", "spec_hash"}:
        ident, spec_hash = value["task_id"], value["spec_hash"]
        if (isinstance(ident, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", ident)
                and isinstance(spec_hash, str) and _HEX.fullmatch(spec_hash)):
            return {"kind": "task", "task_id": ident}, dict(value)
    raise ApprovalError("invalid_subject", "Invalid hard-stop approval subject", 400)


def _assessment(value: dict) -> tuple[list[dict], str]:
    if not isinstance(value, dict) or value.get("status") != "approval_required":
        raise ApprovalError("invalid_assessment", "A hard-stop assessment is required", 400)
    reasons = value.get("reasons")
    if not isinstance(reasons, list) or not reasons or not all(isinstance(item, dict) for item in reasons):
        raise ApprovalError("invalid_assessment", "Hard-stop reasons are required", 400)
    try:
        # 이유의 순서만으로는 무효화하지 않는다. 영역과 줄 범위까지 내용 전체에 묶는다.
        normalized = sorted(copy.deepcopy(reasons), key=lambda item: json.dumps(item, sort_keys=True, ensure_ascii=False))
        return normalized, _digest(normalized)
    except (TypeError, ValueError, RecursionError):
        raise ApprovalError("invalid_assessment", "Invalid hard-stop assessment", 400) from None


def _binding(subject: dict, assessment: dict) -> tuple[dict, dict, list[dict], str, str]:
    target, bound = _subject(subject)
    reasons, reason_hash = _assessment(assessment)
    return target, bound, reasons, reason_hash, _digest({"subject": bound, "reasons_hash": reason_hash})


def _directory() -> Path:
    return storage.root() / "config" / "hard-stop-approvals"


def _paths(target: dict) -> tuple[Path, Path]:
    key = _digest(target)
    return _directory() / (key + ".current.json"), _directory() / (key + ".lock")


def _load(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError
        return doc
    except FileNotFoundError:
        raise ApprovalError("not_found", "Hard-stop approval not found", 404) from None
    except (OSError, UnicodeError, ValueError, RecursionError):
        raise ApprovalError("unreadable", "Hard-stop approval storage is unavailable") from None


def _record(approval_id: str) -> tuple[Path, dict]:
    if not isinstance(approval_id, str) or not _ID.fullmatch(approval_id):
        raise ApprovalError("not_found", "Hard-stop approval not found", 404)
    path = _directory() / (approval_id + ".json")
    doc = _load(path)
    try:
        _, subject = _subject(doc["subject"])
        _, reasons_hash = _assessment({"status": "approval_required", "reasons": doc["reasons"]})
        binding = _digest({"subject": subject, "reasons_hash": reasons_hash})
        if (doc.get("schema") != 1 or doc.get("kind") != "hard_stop" or doc.get("id") != approval_id
                or doc.get("binding") != binding or approval_id != "hsa_" + binding
                or doc.get("reasons_hash") != reasons_hash
                or doc.get("state") not in {"pending", "approved", "rejected"}
                or isinstance(doc["expires_at"], bool) or not math.isfinite(doc["expires_at"])):
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise ApprovalError("unreadable", "Hard-stop approval storage is unavailable") from None
    return path, doc


def _current(doc: dict) -> bool:
    target, _ = _subject(doc["subject"])
    current, _ = _paths(target)
    return _load(current).get("id") == doc["id"]


def _view(doc: dict) -> dict:
    out = copy.deepcopy(doc)
    if not _current(doc):
        out["state"] = "superseded"
    elif time.time() >= doc["expires_at"]:
        out["state"] = "expired"
    return out


def request_approval(subject: dict, assessment: dict, *, timeout_sec: int = 3600) -> dict:
    """신뢰하는 판정기의 출력으로만 부른다. HTTP로 판정이나 표와 기한을 받지 않는다."""
    target, bound, reasons, reason_hash, binding = _binding(subject, assessment)
    if isinstance(timeout_sec, bool) or not isinstance(timeout_sec, int) or not 1 <= timeout_sec <= _MAX_SECONDS:
        raise ApprovalError("invalid_expiry", "Hard-stop approval expiry must be between 1 and 86400 seconds", 400)
    private_directory(_directory())
    current, lock = _paths(target)
    ident = "hsa_" + binding
    path = _directory() / (ident + ".json")
    with filelock.exclusive(lock):
        if path.exists():
            _, doc = _record(ident)
            # 다른 판의 요청이 왔다면 옛 판의 승인을 다시 요청해도 되살리지 않는다.
            return _view(doc)
        wall = time.time()
        doc = {"schema": 1, "id": ident, "kind": "hard_stop", "subject": bound,
               "binding": binding, "reasons": reasons, "reasons_hash": reason_hash,
               "state": "pending", "created_at": wall, "expires_at": wall + timeout_sec}
        atomic_io.write_json(path, doc, mode=0o600)
        atomic_io.write_json(current, {"id": ident}, mode=0o600)
        return copy.deepcopy(doc)


def get_approval(approval_id: str) -> dict:
    _, doc = _record(approval_id)
    return _view(doc)


def pending_approvals() -> list[dict]:
    if not _directory().exists():
        return []
    records = [get_approval(path.stem) for path in sorted(_directory().glob("hsa_*.json"))]
    return [doc for doc in records if doc["state"] == "pending"]


def decide(approval_id: str, *, binding: str, session: str, approve: bool = True) -> dict:
    """require_session을 지난 API가 부른다. 무효 확인과 쓰기를 같은 대상 잠금 안에서 한다."""
    if not isinstance(session, str) or not session:
        raise ApprovalError("session_required", "A browser session is required", 403)
    _, initial = _record(approval_id)
    target, _ = _subject(initial["subject"])
    _, lock = _paths(target)
    with filelock.exclusive(lock):
        path, doc = _record(approval_id)
        wall = time.time()
        if not _current(doc) or doc["binding"] != binding:
            raise ApprovalError("stale", "The hard-stop approval no longer matches the current request")
        if wall >= doc["expires_at"]:
            raise ApprovalError("expired", "The hard-stop approval has expired")
        state = "approved" if approve else "rejected"
        if doc["state"] == state:
            return copy.deepcopy(doc)
        if doc["state"] != "pending":
            raise ApprovalError("resolved", "The hard-stop approval is already resolved")
        proof = {"by": "session", "session": session[:8], "at": wall}
        doc = {**doc, "state": state, "decision": proof}
        atomic_io.write_json(path, doc, mode=0o600)
        audit.record("hard_stop_decided", "Hard-stop approval " + state,
                     actor=audit.actor(proof), decision=state,
                     detail={"approval_id": approval_id, "binding": binding}, data_root=storage.root())
        return copy.deepcopy(doc)


def approved(subject: dict, assessment: dict) -> bool:
    """G8과 위임이 소비할 때 현재 입력을 준다. 읽기 실패, 기한, 판 변경은 모두 거절한다."""
    try:
        target, _, _, _, binding = _binding(subject, assessment)
        current, lock = _paths(target)
        if not current.exists():
            return False
        with filelock.exclusive(lock):
            _, doc = _record("hsa_" + binding)
            return (_current(doc) and doc["state"] == "approved"
                    and doc.get("decision", {}).get("by") == "session" and time.time() < doc["expires_at"])
    except Exception:
        return False
