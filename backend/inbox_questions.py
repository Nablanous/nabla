"""보고에 붙은 물음(D900). 에이전트는 묻기만 하고 이 PC 의 사람만 답한다."""
from __future__ import annotations

import hashlib
import json
import unicodedata
from typing import Any

from backend import engine_threads, filelock, safepath, tasks, text_clean
from backend.chat_engine import EngineError

OPEN_LIMIT = 3


def _text(value: Any, limit: int, name: str, *, line: bool = True) -> str:
    clean, _ = text_clean.strip(value)
    if not clean.strip() or len(clean) > limit or (line and "\n" in clean) or any(unicodedata.category(c) == "Cs" for c in clean):
        raise tasks.Invalid(f"Send {name} as {'one line' if line else 'text'} of 1 to {limit} characters")
    return clean.strip() if line else clean


def parse(body: dict) -> dict | None:
    if "question" not in body and "choices" not in body:
        return None
    text = _text(body.get("question"), 200, "the question")
    choices = []
    if "choices" in body:
        raw = body["choices"]
        if not isinstance(raw, list) or not 2 <= len(raw) <= 4:
            raise tasks.Invalid("Send two to four choices")
        choices = [_text(value, 60, "each choice") for value in raw]
        if len(set(choices)) != len(choices):
            raise tasks.Invalid("Send distinct choices")
    return {"text": text, "choices": choices, "state": "open", "answered_at": None, "answer": None}


def is_open(doc: dict) -> bool:
    question = doc.get("question")
    return isinstance(question, dict) and question.get("state") == "open"


def _key(text: str) -> str:
    return "".join(c for c in text if not c.isspace() and not unicodedata.category(c).startswith("P"))


def check_new(doc: dict, rows) -> None:
    """보고 잠금 안에서, 같은 reportKey 의 재시도를 먼저 가른 뒤에만 부른다."""
    thread = doc["source"]["thread_id"]
    key = _key(doc["question"]["text"])
    count = 0
    for other in rows:
        if not is_open(other) or (other.get("source") or {}).get("thread_id") != thread:
            continue
        if _key(other["question"]["text"]) == key:
            del doc["question"]  # 같은 물음이 붙은 새 보고도 글과 제출 지문은 남긴다.
            return
        count += 1
    if count >= OPEN_LIMIT:
        raise tasks.Conflict("This chat already has three questions waiting for an answer")


def _card(doc: dict) -> dict | None:
    source = doc.get("source")
    if not is_open(doc) or not isinstance(source, dict) or source.get("kind") != "engine" or not source.get("thread_id"):
        return None
    question = doc["question"]
    card = {"id": doc["id"], "thread_id": source["thread_id"], "sender": doc["personal_agent"],
            "received_at": doc["received_at"], "text": question["text"], "choices": question["choices"]}
    return {**card, "revision": hashlib.sha256(json.dumps(card, sort_keys=True).encode()).hexdigest()}


def waiting(rows, sender) -> list[dict]:
    """답을 기다리는 물음들. `from` 은 화면이 그릴 보낸 이라 판본에 들지 않는다 - 이름을 고쳐도 같은 물음이다."""
    return [{**card, "from": sender(row)} for row in rows if (card := _card(row))]


def _answer(card: dict, body: Any) -> str:
    if isinstance(body, dict):
        if body.keys() == {"text"}:
            return _text(body["text"], 2000, "the answer", line=False)
        if body.keys() == {"choice"}:
            number = body["choice"]
            if type(number) is int and 1 <= number <= len(card["choices"]):
                return card["choices"][number - 1]
    raise tasks.Invalid("Choose one of the answers or send your own text")


def _send(card: dict, answer: str) -> None:
    thread = card["thread_id"]
    message = f'> {card["text"]}\n\n{answer}'
    # 영수증을 잃고 다시 보내도 같은 걸음이다. 이미 있는 대화의 사람 보내기라 비용 문도 Chat 과 같다.
    found, _ = engine_threads.admission_record(thread)
    if found == "ok":
        receipt = engine_threads.send(thread, text=message, sender="person", mode="auto", request_key=f'inbox:{card["id"]}')
    elif found == "absent":
        command = engine_threads.workspace_command_id("inbox", thread, "answer", card["id"])
        receipt = engine_threads.person_message(thread, text=message, mode="auto", command=command,
                                                message_id=engine_threads.derived_uuid(f"{command}:message"))
    else:
        raise tasks.Conflict("Couldn't read this chat's record")
    if receipt.get("delivery") not in {"started", "steered", "queued", "restarted"}:
        raise EngineError(502, "engine_bad_answer", "Chat did not confirm delivery")


def _current(doc: dict, match: str | None) -> dict:
    card = _card(doc)
    if not card or match != f'"{card["revision"]}"':
        raise tasks.Conflict("This question changed. Refresh Inbox")
    return card


def decide(report_id: str, match: str | None, body: Any, *, dismiss: bool = False) -> dict:
    """한 보고의 두 결정만 직렬화한다. 엔진을 기다리는 동안 보고 잠금은 잡지 않는다."""
    from backend import reports

    path = reports.report_path(report_id)
    if path is None or (lock := safepath.child(path.parent, report_id, ".question.lock")) is None:
        raise tasks.NotFound("Report not found")
    try:
        with filelock.exclusive(lock, timeout=0):
            if dismiss:
                return _finish(report_id, match, "dismissed")
            doc = reports.get_report(report_id) or {}
            card = _current(doc, match)
            answer = _answer(card, body)
            # 엔진은 같은 명령에 처음 영수증을 돌려준다. 영수증을 잃으면 다른 답을 보냈다고 잘못 적지 않게 전송 전에 지문만 남긴다.
            digest = hashlib.sha256(answer.encode()).hexdigest()
            pending = doc["question"].get("sending")
            if pending is None:
                def reserve(row: dict):
                    _current(row, match)
                    row["question"]["sending"] = digest

                reports._patch_report(report_id, reserve)
            elif pending != digest:
                raise tasks.Conflict("Check the chat or resend the same answer")
            try:
                _send(card, answer)
            except EngineError as exc:
                if exc.status == 404 and exc.code == "thread_not_found":
                    _finish(report_id, match, "closed")
                    raise tasks.Conflict("This chat was deleted") from None
                if pending is None and (engine_threads.definitive(exc) or exc.code == "engine_not_configured"):
                    _finish(report_id, match, "open")
                if exc.code in ("engine_not_configured", "engine_unreachable"):
                    raise reports.Unavailable("Chat isn't running") from None
                if exc.code == "thread_archived":
                    raise tasks.Conflict("This chat is archived") from None
                raise reports.Unavailable("Couldn't confirm delivery. Check the chat or resend the same answer") from None
            return _finish(report_id, match, "answered", answer)
    except TimeoutError:
        raise tasks.Conflict("Another window is handling this question") from None


def _finish(report_id: str, match: str | None, state: str, answer: str | None = None) -> dict:
    from backend import reports

    def finish(doc: dict):
        _current(doc, match)
        doc["question"].pop("sending", None)
        doc["question"].update(state=state, answer=answer, answered_at=reports.stamp(reports.utc_now()) if answer else None)

    reports._patch_report(report_id, finish)
    return {"state": state}
