"""스웜 장부의 바깥 모양(D765) — 화면 · CLI · MCP 가 읽는 한 벌.

장부 파일은 엔진이 재개할 때 다시 읽을 것(지문 · 되먹임 · 과제 전문)까지 싣고 있어 그대로 내보내지 않는다. 여기서 줄인 모양만 나간다: 지도 전체는 `public`, 조각 하나의
전문은 `piece`, 에이전트가 읽는 짧은 꼴은 `brief`, 터미널의 글은 `lines` 다. 지금 몇이 돌고 무엇이 더 늘지 못하게 붙잡는지는 `running` 이 한 줄로 짓고 모두가 그 줄을 쓴다(D850).

화면은 도는 스웜의 지도를 몇 초마다 다시 읽는다. 조각이 수천이면 그때마다 전부를 보내지 않는다(D851) — 지도(`Sheet`)마다 판 번호가 있고, 화면이 앞서 받은 판을 대면 그 뒤로 바뀐 조각만 나간다.
"""
from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from typing import Any, Iterable, Optional

from backend import safepath, swarm
from backend.swarm import DONE, READY, RUNNING, WAITING

TASK_CHARS = 280                # 지도 한 장에 싣는 과제 글 — 전문은 조각을 열 때 준다
NOTE_CHARS = 400
FILES_SHOWN = 20
RESULT_BYTES = 1_000_000        # 결과 파일 하나를 읽는 상한
BRIEF_PIECES = 60
LISTED = 100                    # 알림 · 제안 · 넘친 조각은 지도에 이만큼까지 싣고 모두 몇인지는 수로 말한다
OVER = frozenset({"done", "failed", "stopped"})     # 더 움직이지 않는 국면
# 더 늘지 못하게 붙잡는 것(엔진의 `_held`)의 말. 계정과 사람이 정한 수는 이름과 수가 들어 `running` 이 짓는다. `load` · `accounts` 는 0.6.0 까지의 장부에 있다
HELD = {"memory": "this computer has no memory for more", "commit": "this computer is low on virtual memory", "cpu": "this computer's processor is busy",
        "disk": "this computer has no disk space for more", "app": "the app can't keep up with more", "unmeasured": "this computer's load can't be measured", "starting": "more are starting", "widening": "more are starting",
        "swarm": "that is the most a swarm runs at once", "calls": "the run's call limit is reached", "failing": "too many failed in a row, trying a few first",
        "load": "this computer is busy", "accounts": "accounts are at their limit"}
WAITS = {"memory": "this computer has no free memory", "commit": HELD["commit"]}        # 아직 시작하지 못하게 하는 것의 말
MARKS = {"waiting": "·", "ready": "·", "running": "▸", "done": "✓", "failed": "✗", "blocked": "✗", "cancelled": "–"}
_HEAD = ("node", "iteration", "title", "phase", "paused", "finishing", "round", "started_at", "ended_at", "error", "resumed_from", "spec", "limits",
         "plan", "goal", "counts", "usage", "desk", "lanes", "seats", "overflow", "notes", "proposals", "calls")
_ITEM = ("id", "order", "round", "origin", "worker", "needs", "weight", "kind", "state", "reason", "attempts", "tries", "done_by", "checked", "merged",
         "commit", "chars", "started_at", "ended_at", "reused")


def goal(doc: dict[str, Any]) -> list[dict[str, str]]:
    """끝났다고 볼 조건마다 어디까지 왔는가(D808) — 조건을 적지 않은 스웜이면 비었다."""
    return [{"text": str(g["text"]), "state": str(g.get("state") or swarm.UNCHECKED), "why": str(g.get("why") or "")}
            for g in doc.get("goal") or [] if isinstance(g, dict) and g.get("text")]


def running(doc: dict[str, Any], *, names: bool = True) -> Optional[str]:
    """`24 running · this computer has no memory for more` - 조각을 나눠 주는 동안과, 시작할 자리를 기다리는 동안 있다. 붙잡는 것이 없으면(남은 조각이 없거나 막 시작했다) 도는 수만 말한다.
    `names` 가 거짓이면 계정의 이름을 대지 않는다."""
    limits = doc.get("limits") if isinstance(doc.get("limits"), dict) else {}
    if doc.get("phase") == "waiting" and not doc.get("paused") and limits.get("held_by") in WAITS:
        return f"{WAITS[limits['held_by']]} · starts by itself when there is room"
    if doc.get("phase") != "working" or not limits:
        return None
    active, held, who = int(limits.get("active") or 0), None if doc.get("paused") else limits.get("held_by"), limits.get("account")
    who = "one account" if who and not names else who
    if held == "you":
        why = f"your limit is {limits.get('max_workers'):,}"
    elif held == "account":
        why = f"{who} runs {limits.get('account_most'):,} at most" if who else "every account is at its limit"
    elif held == "limited":
        why = f"{who} is rate limited" if who else "every account is rate limited"
    elif held == "away":
        why = f"{who} is not answering" if who else "no account is answering"
    else:
        why = HELD.get(held)
    return " · ".join([f"{active:,} running", *([why] if why else [])]) if active or why else None


def _clip(text: Any, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def row(raw: dict[str, Any]) -> dict[str, Any]:
    """지도에 서는 조각 하나. 다른 조각의 부분이면(D852) `parent` 가 그 조각이다 — 어느 조각이 어떻게 나뉘었는지는 이것으로 안다."""
    files = [f for f in raw.get("files") or [] if isinstance(f, str)]
    return {**{k: raw.get(k) for k in _ITEM}, "title": raw.get("title") or raw.get("id"), "task": _clip(raw.get("task"), TASK_CHARS),
            "task_chars": len(str(raw.get("task") or "")), "preview": _clip(raw.get("preview"), TASK_CHARS), "files": files[:FILES_SHOWN], "file_count": len(files),
            **({"parent": raw["parent"]} if raw.get("parent") else {})}


def public(doc: dict[str, Any], *, live: bool = False) -> dict[str, Any]:
    """지도 한 장. `live` 는 이 서버가 지금 돌리는 스웜이라는 뜻이다 — 화면은 이때만 조작 단추를 보인다."""
    return {**head(doc, live=live), "items": [row(i) for i in doc.get("items") or [] if isinstance(i, dict)]}


def head(doc: dict[str, Any], *, live: bool = False) -> dict[str, Any]:
    """지도에서 조각을 뺀 나머지."""
    out = {k: doc.get(k) for k in _HEAD}
    for key in ("notes", "proposals", "overflow"):
        out[f"{key}_total"] = len(rows := out[key] or [])
        out[key] = rows[:LISTED]
    out["notes"] = [_clip(n, NOTE_CHARS) for n in out["notes"]]
    out["proposals"] = [{**p, "task": _clip(p.get("task"), TASK_CHARS)} for p in out["proposals"] if isinstance(p, dict)]
    out["code"] = {k: v for k, v in doc["code"].items() if k != "worktree"} if isinstance(doc.get("code"), dict) else None
    if isinstance(out["limits"], dict):
        out["limits"] = {**out["limits"], "line": running(doc)}
    out["live"] = bool(live)
    return out


# ── 바뀐 조각만 ──────────────────────────────────────────────────────────
_EDITIONS = count(int(time.time() * 1000))      # 지금 시각(ms)에서 시작한다 — 서버가 다시 떠도 화면이 들고 있던 판보다 크다
_SAVED: "OrderedDict[Path, tuple[tuple[Any, ...], Sheet]]" = OrderedDict()      # 파일로 남은 장부 → (읽었을 때의 파일, 조각을 뺀 지도)
_SAVED_MOST = 32
_SAVED_LOCK = threading.Lock()


def edition() -> int:
    """다음 판 번호 — 지금까지 낸 어느 것보다 크다. 이 서버의 지도들이 모두 함께 쓴다."""
    return next(_EDITIONS)


@dataclass(frozen=True)
class Sheet:
    """화면에 보내는 지도 한 장. `body` 는 JSON 이고, `partial` 이면 화면이 앞서 받은 것 뒤로 바뀐 조각만 들었다."""

    node: str
    started_at: float
    version: int
    body: bytes


def sheet(top: dict[str, Any], rows: Iterable[bytes], *, version: int, partial: bool) -> Sheet:
    """`top` 은 `head`, `rows` 는 `row` 를 `encode` 한 것들이다."""
    return Sheet(str(top["node"]), float(top.get("started_at") or 0), version, splice(encode({**top, "partial": partial}), rows))


def saved_sheet(path: Path, *, done: bool, since: int = 0) -> Optional[Sheet]:
    """파일로 남은 장부의 지도 — 그대로인 파일을 `since` 까지 본 화면이면 다시 읽지 않고 조각 없이 낸다. `done` 은 run 이 끝났다는 뜻이다. 스레드에서 부른다."""
    try:
        at = path.stat()
    except OSError:
        return None
    mark = (at.st_mtime_ns, at.st_size, done)
    known = _SAVED.get(path)
    if known is not None and known[0] != mark:
        known = None
    if known is not None and since >= known[1].version:
        return known[1]
    doc = swarm.read_record(path)
    if doc is None:
        return None
    doc = settled(doc) if done else doc
    top, version = head(doc), known[1].version if known is not None else edition()
    with _SAVED_LOCK:
        _SAVED[path] = mark, sheet(top, (), version=version, partial=True)
        _SAVED.move_to_end(path)
        while len(_SAVED) > _SAVED_MOST:
            _SAVED.popitem(last=False)
    return sheet(top, [encode(row(i)) for i in doc["items"] if isinstance(i, dict)], version=version, partial=False)


def encode(row: dict[str, Any]) -> bytes:
    try:
        return json.dumps(row, ensure_ascii=False).encode()
    except UnicodeEncodeError:              # 모델이 짝 없는 서러게이트를 냈다 — 그 줄만 `\\u` 로 적는다. 글자 하나 때문에 전부를 못 적지 않는다
        return json.dumps(row).encode()


def splice(top: bytes, rows: Iterable[bytes], key: str = "items") -> bytes:
    """이미 지은 줄들을 `top` 의 마지막 칸으로 잇는다 — 수천 줄을 다시 짓지 않는다."""
    return b"".join([top[:-1], f', "{key}": ['.encode(), b", ".join(rows), b"]}"])


def latest(disk: Iterable[dict[str, Any]], live: Iterable[dict[str, Any]]) -> list[tuple[dict[str, Any], bool]]:
    """파일의 장부들과 지금 도는 엔진들이 낸 것을 한 목록으로 `[(장부, 도는 엔진의 것인가)]`. 같은 스웜이면 엔진의 것이 이긴다(파일은 몇 초 늦다)."""
    rows = {(d["node"], int(d.get("iteration") or 1)): (d, False) for d in disk}
    rows.update({(d["node"], int(d.get("iteration") or 1)): (d, True) for d in live})
    return sorted(rows.values(), key=lambda row: (row[0].get("started_at") or 0, row[0]["node"]))


def settled(doc: dict[str, Any]) -> dict[str, Any]:
    """run 이 끝난 장부 — 도는 것은 없다. 돌리던 프로세스가 도중에 죽으면 파일은 도는 중인 채로 남으므로, 그것을 멈춘 스웜으로 읽는다(파일은 고치지 않는다)."""
    if doc.get("phase") in OVER:
        return doc

    def rows(key: str) -> list[dict[str, Any]]:
        return [r for r in doc.get(key) or [] if isinstance(r, dict)]

    def cut(row: dict[str, Any]) -> dict[str, Any]:
        return {**row, "state": "cancelled", "reason": row.get("reason") or "stopped"} if row.get("state") == "running" else row

    counts = {**(doc.get("counts") or {}), "running": 0}
    counts["ready"] = (counts.get("ready") or 0) + ((doc.get("counts") or {}).get("running") or 0)
    return {**doc, "phase": "stopped", "paused": False, "counts": counts, "calls": [cut(c) for c in rows("calls")],
            "items": [{**i, "state": READY if i.get("state") == RUNNING else i.get("state"), "attempts": [cut(a) for a in i.get("attempts") or [] if isinstance(a, dict)]}
                      for i in rows("items")],
            "lanes": [{**lane, "active": 0} for lane in rows("lanes")], "seats": [{**seat, "active": 0} for seat in rows("seats")]}


def find(run_dir: Path, node: str, iteration: Optional[int] = None) -> Optional[dict[str, Any]]:
    """그 노드의 장부 — 회차를 안 적으면 가장 늦은 것."""
    rows = [d for d in swarm.read_records(run_dir) if d["node"] == node and (iteration is None or d.get("iteration") == iteration)]
    return rows[-1] if rows else None


def piece(run_dir: Path, doc: dict[str, Any], item_id: str) -> Optional[dict[str, Any]]:
    """조각 하나의 전문 — 과제 · 받아들일 조건 · 되먹임 · 결과 글, 어느 조각의 부분인가(`part_of`)와 제 부분들(`parts`), 나눈 일꾼이 그 앞에 알아낸 것(`found`). 없는 조각이면 None."""
    items = {i["id"]: i for i in doc.get("items") or [] if isinstance(i, dict) and isinstance(i.get("id"), str)}
    raw = items.get(item_id)
    if raw is None:
        return None

    def named(iid: Any) -> dict[str, Any]:
        one = items.get(iid) or {}
        return {"id": iid, "title": one.get("title") or iid, "state": one.get("state")}
    text, cut = _result_text(run_dir, doc, raw)
    return {**row(raw), "task": str(raw.get("task") or ""), "accept": str(raw.get("accept") or ""), "feedback": raw.get("feedback"),
            "files": [f for f in raw.get("files") or [] if isinstance(f, str)], "result": text, "truncated": cut,
            "part_of": named(raw["parent"]) if raw.get("parent") else None, "parts": [named(p) for p in raw.get("parts") or []], "found": str(raw.get("found") or "")}


def _result_text(run_dir: Path, doc: dict[str, Any], raw: dict[str, Any]) -> tuple[Optional[str], bool]:
    """결과 파일 — 이름은 조각의 id 로 다시 짓는다(장부가 적은 경로를 따라가지 않는다)."""
    if not raw.get("output"):
        return None, False
    folder = swarm.results_dir(run_dir, str(doc["node"]), int(doc.get("iteration") or 1))
    path = safepath.child(folder, str(raw.get("id") or ""), ".md")
    if path is None:
        return None, False
    try:
        with path.open("rb") as fh:
            data = fh.read(RESULT_BYTES + 1)
    except OSError:
        return (str(raw.get("preview") or "") or None), bool(raw.get("chars", 0) > len(str(raw.get("preview") or "")))
    cut = len(data) > RESULT_BYTES
    return data[:RESULT_BYTES].decode("utf-8", errors="ignore" if cut else "replace"), cut


def brief(doc: dict[str, Any], *, shared: bool = True) -> dict[str, Any]:
    """에이전트와 대화의 카드가 읽는 짧은 꼴(MCP `get_task` · Chat) — 과제 글과 결과 글과 계정의 이름은 싣지 않는다. 조각이 많으면 결과가 없는 것과 도는 것이 먼저다.

    `shared` 가 거짓이면(사람이 결과 공유를 껐다) 셈만 낸다 — 조각의 제목과 까닭은 조율자와 일꾼이 쓴 글이라 결과의 일부를 되비출 수 있다."""
    points = goal(doc)
    if not shared:
        return {"node": doc.get("node"), "phase": doc.get("phase"), "round": doc.get("round"), "paused": bool(doc.get("paused")), "counts": doc.get("counts") or {}, **swarm.reached(points)}
    names = {s.get("id"): s.get("agent_name") or s.get("title") for s in doc.get("seats") or [] if isinstance(s, dict)}
    order = {state: n for n, states in enumerate(swarm.FOREMOST) for state in states}
    rows = sorted((i for i in doc.get("items") or [] if isinstance(i, dict)), key=lambda i: (order.get(i.get("state"), 2), not i.get("reason"), i.get("order") or 0))
    total = max(len(rows), (doc.get("counts") or {}).get("total") or 0)         # 도는 엔진은 앞에 올 조각만 골라 준다
    out = {"node": doc.get("node"), "phase": doc.get("phase"), "round": doc.get("round"), "paused": bool(doc.get("paused")), "counts": doc.get("counts") or {}, **swarm.reached(points),
           **({"now": now, "held_by": (doc.get("limits") or {}).get("held_by")} if (now := running(doc, names=False)) else {}),
           **({"goal": [{"text": _clip(g["text"], 160), "state": g["state"], **({"why": _clip(g["why"], 240)} if g["why"] else {})} for g in points]} if points else {}),
           "pieces": [{"id": i.get("id"), "title": _clip(i.get("title"), 80), "state": i.get("state"), "worker": names.get(_worker_of(i)),
                       **({"part_of": i["parent"]} if i.get("parent") else {}), **({"parts": len(i["parts"])} if i.get("parts") else {}),
                       **({"reason": _clip(i.get("reason"), 160)} if i.get("reason") else {})} for i in rows[:BRIEF_PIECES]]}
    if total > BRIEF_PIECES:
        out["pieces_not_shown"] = total - BRIEF_PIECES
    return out


def made_calls(doc: dict[str, Any]) -> tuple[str, ...]:
    """이 스웜이 만든 호출들의 id 가 시작하는 글(`<코디네이터>#` · `<일꾼>#`) — 노드마다 한 줄을 적는 곳은 이것들을 빼고 `brief` 를 싣는다."""
    return tuple(f"{nid}#" for nid in [doc["node"], *(s.get("id") for s in doc.get("seats") or [] if isinstance(s, dict))] if nid)


def _worker_of(item: dict[str, Any]) -> Optional[str]:
    """이 조각을 지금(또는 마지막으로) 맡은 일꾼 — 확인 · 충돌 풀이의 곁일은 세지 않는다."""
    work = [a for a in item.get("attempts") or [] if isinstance(a, dict) and a.get("kind") in swarm.OWN]
    made = next((a for a in work if a.get("instance") == item.get("done_by")), None)
    return (made or (work[-1] if work else {})).get("worker") or item.get("worker")


def tree(items: Iterable[Any]) -> list[tuple[int, dict[str, Any], list[dict[str, Any]]]]:
    """조각들을 적힌 차례대로, 부분은 제 조각 바로 아래에 `(몇 번째 안쪽인가, 조각, 그 부분들)`."""
    rows = sorted((i for i in items if isinstance(i, dict)), key=lambda i: i.get("order") or 0)
    known, below = {i.get("id") for i in rows}, {}
    for one in rows:
        above = one.get("parent")
        below.setdefault(above if above in known and above != one.get("id") else None, []).append(one)
    out, stack = [], [(0, one) for one in reversed(below.get(None, []))]
    while stack:
        deep, one = stack.pop()
        parts = below.get(one.get("id"), []) if one.get("id") is not None else []
        out.append((deep, one, parts))
        stack.extend((deep + 1, part) for part in reversed(parts))
    return out


def changed_on(doc: dict[str, Any]) -> Optional[str]:
    """합친 변경이 있는 브랜치 — 바꾼 것이 없으면 None."""
    code = doc.get("code") if isinstance(doc.get("code"), dict) else {}
    return code.get("branch") if code.get("commit") and code.get("commit") != code.get("base") else None


def lines(doc: dict[str, Any]) -> list[str]:
    """터미널의 글(`nabla swarm status`)."""
    counts = doc.get("counts") or {}
    state = "paused" if doc.get("paused") else str(doc.get("phase") or "?")
    now = running(doc)
    tail = [f"{counts.get(k)} {k}" for k in ("running", "failed", "blocked", "cancelled") if counts.get(k) and not (now and k == "running")]
    if doc.get("phase") in OVER and (left := sum(counts.get(k) or 0 for k in (WAITING, READY))):
        tail.append(f"{left} not finished")
    head = f"{doc.get('title') or doc.get('node')} · {state} · {counts.get('done', 0)}/{counts.get('total', 0)} pieces done"
    out = [" · ".join([head, *tail, *([f"round {doc['round']}"] if (doc.get("round") or 1) > 1 else [])])]
    if now:
        out.append(f"  {now}")
    if doc.get("error"):
        out.append(f"  {doc['error']}")
    if branch := changed_on(doc):
        out.append(f"  changes on the branch {branch}")
    for lane in doc.get("lanes") or []:
        left = "pay-per-use" if lane.get("metered") else f"{lane['remaining']:.0f}% left" if isinstance(lane.get("remaining"), (int, float)) else "usage unknown"
        note = " · left out" if lane.get("aside") else f" · {lane.get('state')}" + (f" ({lane['reason']})" if lane.get("reason") else "") if lane.get("state") != "open" else ""
        out.append(f"  {lane.get('label')} · {left} · {lane.get('active', 0)} of {lane.get('width', 0)} running · {lane.get('done', 0)} done{note}")
    if points := goal(doc):
        out.append(f"  goal · {swarm.reached(points)['goal_met']} of {len(points)} met")
        for g in points:
            waiting = g["state"] == swarm.UNCHECKED and not g["why"]           # 아직 확인할 차례가 아니다
            out.append(f"    {'·' if waiting else swarm.GOAL_MARKS.get(g['state'], '?')} {g['text']}" + (f" — {g['why']}" if g["why"] and g["state"] != swarm.MET else ""))
    names = {s.get("id"): s.get("agent_name") or s.get("title") for s in doc.get("seats") or []}
    for deep, item, parts in tree(doc.get("items") or []):
        who = names.get(_worker_of(item))
        why, state = f" — {item['reason']}" if item.get("reason") else "", str(item.get("state"))
        mark = "⚠" if state == DONE and why else MARKS.get(state, "?")      # 끝난 조각에 까닭이 있으면 확인을 지나지 못한 채 쓴 것이다
        if parts and state == WAITING and not why:
            why = f" — {sum(p.get('state') == DONE for p in parts)} of {len(parts)} parts done"
        out.append(f"  {'  ' * deep}{mark} {item.get('id')}  {item.get('title')}" + (f"  [{who}]" if who else "") + why)
    return out
