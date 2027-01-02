"""봇 대화의 화자 신원(D593)의 저장 쪽 - 연결마다의 등록부, 그림의 내용 주소 저장, 화면에 싣는 data: URL.

규칙(이름 · id · 그림 검사 · 인자 읽기)은 `backend/bot_identity.py` 이고, 시작 · 보내기가 이 모듈을 부르는 자리는 `chat_operate` 다.

- **그림.** 내용 주소(`sha256:<hex>`)로 `inbox/avatars/<hex>.<확장자>` 에 한 번만 쓰고, 대화 문서 · 등록부는 주소만 든다. 그림이 `AVATARS_MAX` 를 넘으면 어느 등록부도
  가리키지 않는 오래된 것부터 지운다 - 지워진 그림을 가리키던 옛 줄은 그 연결 서비스의 기본 얼굴로 선다.
- **등록부.** `inbox/callers/<연결 id>.json` - 봇 id → `{name, avatar, updated_at}`. 이름 · 그림을 한 번 보낸 봇은 다음부터 `caller: {"id": …}` 만 보내도 된다. 연결마다
  `CALLERS_MAX` 이고 넘으면 가장 오래 쓰지 않은 것을 뺀다. 연결을 지웠다가 같은 id 로 다시 만들면(만든 시각이 다르다) 옛 등록부는 버린다. 쓰기는 `inbox/.callers.lock` 안이다
  (Task · 연결의 `inbox/.lock` 과 다른 파일이고 그 잠금 안에서 잡지 않는다).
- **남의 이름.** 다른 연결에 묶인 봇의 이름(사람이 정한 개인 에이전트 이름)은 받지 않는다 - 그 봇 행세를 못 하게. 같은 연결의 봇끼리는 열쇠를 나눠 쓰므로 서로를 막지 않는다.
- **화면에 싣기.** 목록(`sessions.list_summaries` · `search_ex`)은 한 응답에서 그 그림을 처음 쓰는 줄에만 data: URL 을 단다(`with_faces`) - 같은 봇의 대화가 많아도
  그림은 한 번 간다. 대화 하나 읽기는 그 대화가 쓰는 그림을 덧칸에 싣는다(`doc_avatars`). 둘 다 그림 수에 상한이 있다. 그림 파일은 바뀌지 않으므로(내용 주소) 읽은 data:
  URL 을 기억해 둔다.
- **지금의 얼굴(D873).** 다른 컴퓨터를 거쳐 온 비서의 그림은 그 비서의 등록부(`pc_home_callers`)에 있다. 대화에는 저장하지 않고 읽을 때 얹으므로(`_faced`), 봇이 사진을 나중에
  보내거나 주인이 바꿔도 옛 대화까지 같은 얼굴이다. 앱의 캐릭터(`mark:…`)는 파일이 없고 `bot_marks` 가 그린다.

오류는 `tasks.Invalid`(400)이고 문장은 영어 고정이며 요청의 값을 되비추지 않는다.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from backend import atomic_io, bot_identity, bot_marks, filelock, safepath, storage, tasks
from backend.bot_identity import MISSING, TYPES, Claim, CallerError

SCHEMA = 1
AVATARS_MAX = 256                    # `inbox/avatars/` 에 두는 그림 수
CALLERS_MAX = 32                     # 연결 하나의 등록부에 두는 봇 수
LIST_AVATARS_MAX = 16                # 목록 응답 하나가 싣는 그림 수 - 넘는 봇의 줄은 서비스의 기본 얼굴로 선다
LIST_PICTURES_MAX = 32               # 비서 목록(Agent Hub · Settings) 하나가 싣는 그림 수
DOC_AVATARS_MAX = 8                  # 대화 하나 읽기가 싣는 그림 수
URL_CACHE = 64                       # 기억해 두는 data: URL 수

TAKEN_HINT = "caller.name is the name of a bot on another connection. Pick your own name"
UNKNOWN_ID = "Nabla does not know this caller.id yet. Send caller.name (and caller.avatar) with it once"
INTRO_HINT = "The body holds name, and optionally id, shape with color, and new_picture (true or false)"
OUTDATED = "Nabla on your owner's computer cannot show the names of single bots yet. Ask your owner to update Nabla there. Everything else works as before"
KEPT_NOTE = "Your owner sees this name. Send the same name as caller when you start or message a chat or a coding thread"
APP_NOTE = "That is the app's name, or a name that another assistant already uses, so your owner sees this name instead"
PICTURE_HOW = ("Nabla does not have your profile picture yet. Run the command below once in your shell with the file of your own current profile picture. "
               f"It takes a PNG, JPEG or WebP of at most {bot_identity.AVATAR_BYTES // 1024} KB and {bot_identity.AVATAR_SIDE} pixels a side: if yours is larger, send a square "
               "copy of 256 by 256 pixels. The answer accepted means that your owner sees it. If your picture is one of the app's own simple characters, call "
               "introduce_yourself again with its shape and color instead. If you cannot find the file, ask your owner once to drop the picture into this chat, and send "
               "that file. Never draw, search for or choose another picture")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def claim(caller: Any, client: Any) -> Optional[Claim]:
    """본문의 `caller` · `client` → Claim(`bot_identity.claim_of`). 틀린 `caller` 는 400 이다(`client` 는 틀려도 None)."""
    try:
        return bot_identity.claim_of(caller, client)
    except CallerError as exc:
        raise tasks.Invalid(str(exc)) from None


# ── 저장 ────────────────────────────────────────────────────────────────────────────────────
def avatars_dir() -> Path:
    return tasks.inbox_dir() / "avatars"


def callers_dir() -> Path:
    return tasks.inbox_dir() / "callers"


def _lock():
    return filelock.exclusive(tasks.inbox_dir() / ".callers.lock")


def _registry_path(conn_id: Any) -> Optional[Path]:
    return safepath.child(callers_dir(), conn_id, ".json") if tasks.valid_connection_id(conn_id) else None


def read_registry(conn: dict[str, Any]) -> dict[str, Any]:
    """이 연결의 등록부 - 없거나 깨졌거나 다른 연결(같은 id 로 다시 만든 것)의 것이면 빈 등록부. 꼴이 어긋난 줄은 버린다."""
    blank = {"schema": SCHEMA, "connection": conn.get("id"), "since": conn.get("created_at"), "callers": {}}
    path = _registry_path(conn.get("id"))
    if path is None or not path.exists():
        return blank
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return blank
    if not isinstance(doc, dict) or doc.get("since") != conn.get("created_at") or not isinstance(doc.get("callers"), dict):
        return blank
    callers: dict[str, dict[str, Any]] = {}
    for key, entry in doc["callers"].items():
        if not (bot_identity.valid_id(key) and isinstance(entry, dict)):
            continue
        try:
            name = bot_identity.clean_name(entry.get("name"))
        except CallerError:
            continue
        ref = entry.get("avatar")
        stamp = entry.get("updated_at")
        callers[key] = {"name": name, "avatar": ref if bot_identity.ref_digest(ref) else None,
                        "updated_at": stamp if isinstance(stamp, str) else ""}
    return {**blank, "callers": callers}


def _referenced() -> set[str]:
    """모든 등록부가 가리키는 그림의 해시."""
    from backend import pc_home_callers

    used = pc_home_callers.picture_digests()
    folder = callers_dir()
    if not folder.is_dir():
        return used
    for path in folder.glob("*.json"):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        callers = doc.get("callers") if isinstance(doc, dict) else None
        for entry in callers.values() if isinstance(callers, dict) else ():
            ref = entry.get("avatar") if isinstance(entry, dict) else None
            digest = bot_identity.ref_digest(ref)
            if digest:
                used.add(digest)
    return used


def _prune(keep: str = "") -> None:
    """그림이 `AVATARS_MAX` 를 넘으면 어느 등록부도 가리키지 않는 것을 오래된 것부터 지운다(잠금 안 - 등록부를 쓴 뒤에 부른다. 그 전이면 방금 바뀐 앞 그림이 아직
    쓰이는 것으로 읽힌다). `keep` 은 곧 등록부에 적힐 그림의 해시다. 등록부를 읽지 못하면 아무것도 지우지 않는다."""
    folder = avatars_dir()
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix[1:] in TYPES.values()] if folder.is_dir() else []
    if len(files) <= AVATARS_MAX:
        return
    try:
        used = _referenced() | {keep}
    except tasks.TaskError:
        return
    spare = [p for p in files if p.stem not in used]
    spare.sort(key=lambda p: p.stat().st_mtime)
    for path in spare[:len(files) - AVATARS_MAX]:
        try:
            atomic_io.unlink(path, missing_ok=True)
        except OSError:
            pass


def _store(kind: str, data: bytes) -> tuple[str, bool]:
    """그림을 내용 주소로 한 번만 쓴다 → (`sha256:<hex>`, 새로 썼는가)(잠금 안)."""
    digest = hashlib.sha256(data).hexdigest()
    path = avatars_dir() / f"{digest}.{TYPES[kind]}"
    if path.exists():
        return "sha256:" + digest, False
    atomic_io.write_bytes(path, data)
    return "sha256:" + digest, True


def keep_picture(kind: str, data: bytes) -> str:
    """이미 검사한 사진(`bot_identity.check_picture`)을 저장하고 등록부에 적을 주소를 준다(D873)."""
    with _lock():
        ref, added = _store(kind, data)
        if added:
            _prune(keep=ref.partition(":")[2])
    return ref


def _taken_names(conn_id: Any) -> set[str]:
    """다른 연결에 묶인 봇(개인 에이전트)의 이름 열쇠 - 사람이 정한 이름이다."""
    from backend import reports

    return {bot_identity.name_key(agent["name"]) for agent in reports.list_agents()
            if agent.get("connection") != conn_id and isinstance(agent.get("name"), str) and agent["name"].strip()}


def commit(conn: dict[str, Any], who: Optional[Claim]) -> Optional[dict[str, Any]]:
    """Claim → 이 연결의 등록부에 적고(그림은 저장한다) 대화 줄에 실을 신원 `{id, name, avatar?}`. None 이면 None.
    clientInfo 에서 온 것(`lenient`)은 막히면(모르는 id · 다른 연결의 봇 이름) 버린다 - 그 지시는 연결의 이름으로 선다."""
    if who is None:
        return None
    try:
        return _commit(conn, who)
    except tasks.TaskError:
        if who.lenient:
            return None
        raise


async def introduce(conn: dict[str, Any], body: Any) -> dict[str, Any]:
    """비서의 자기소개(D775) - 이 연결을 나눠 쓰는 봇이 제 이름을 댄다. 이름은 주인의 화면이 있는 곳에 적는다: 연결된 컴퓨터가 있으면 그 컴퓨터들(D870), 없으면 이 설치다.
    답의 `name` 이 주인의 화면에 서는 이름이다 - 앱의 이름만 댔거나 다른 비서의 이름이면 댄 이름과 다르다. 그 봇의 그림이 아직 없는 컴퓨터가 있으면 `picture` 가 올리는 길을 준다(D873)."""
    from backend import assistants, chat_operate, pc_home_computers as places

    if not isinstance(body, dict) or not {"name"} <= set(body) <= {"name", "id", "shape", "color", "new_picture"}:
        raise tasks.Invalid(INTRO_HINT)
    look = {key: body[key] for key in ("shape", "color") if body.get(key) is not None}
    if len(look) == 1 or not all(isinstance(word, str) for word in look.values()) or type(body.get("new_picture", False)) is not bool:
        raise tasks.Invalid(INTRO_HINT)
    who = claim({key: body[key] for key in ("name", "id") if key in body}, None)
    if who is None or who.name is None:
        raise tasks.Invalid(INTRO_HINT)
    route = await places.route(conn)
    if route is not None:
        bot = {"name": who.name, **({"id": who.id} if who.id else {})}
        said = {"picture": {"new": body.get("new_picture", False), **look}}
        rest = route.rest()
        answer, *others = await asyncio.gather(route.call("ping", said, bot=bot), *(route.ask(row, "ping", said, bot=bot) for row in rest))
        shown = answer.get("name")                               # 다른 컴퓨터에 못 적은 이름은 거기서 일을 시작할 때 함께 간다
        if not isinstance(shown, str) or not shown:
            raise tasks.Conflict(OUTDATED)
        picture = _picture_step([(route.home, answer), *zip(rest, others)])
        return {"name": shown, "note": KEPT_NOTE if shown == who.name else APP_NOTE, **({"picture": picture} if picture else {})}
    if not assistants.own_name(str(conn.get("service") or "other"), who.name):
        return {"name": chat_operate._display_name(conn), "note": APP_NOTE}
    return {"name": (await asyncio.to_thread(_commit, conn, who))["name"], "note": KEPT_NOTE}


def _picture_step(answers: list[tuple[dict[str, Any], Any]]) -> Optional[dict[str, Any]]:
    """컴퓨터마다의 답 → 비서가 그림에 대해 할 일. 비서의 셸에 들어갈 명령은 여기서만 짓는다 - 컴퓨터의 답에서는 토큰만, 그것도 꼴이 맞을 때만 쓴다."""
    from backend import connect_hooks, engine_delegation

    said = [(row, one["picture"]) for row, one in answers if isinstance(one, dict) and isinstance(one.get("picture"), dict)]
    open_at = [connect_hooks.address(engine_delegation.RELAY, row["device"], picture["token"]) for row, picture in said
               if isinstance(picture.get("token"), str) and connect_hooks.TOKEN.fullmatch(picture["token"])]
    if open_at:
        return {"state": "needed", "how": PICTURE_HOW, "command": " ".join(["curl -sS --data-binary @PICTURE_FILE", *(f"'{address}'" for address in open_at)]), "valid_minutes": 15}
    return {"state": "saved"} if any(picture.get("saved") is True for _, picture in said) else None


def _commit(conn: dict[str, Any], who: Claim) -> dict[str, Any]:
    if who.name is not None and bot_identity.name_key(who.name) in _taken_names(conn.get("id")):
        raise tasks.Invalid(TAKEN_HINT)
    path = _registry_path(conn.get("id"))
    if path is None:
        raise tasks.Invalid(UNKNOWN_ID)
    with _lock():
        reg = read_registry(conn)
        callers = reg["callers"]
        key = who.id or bot_identity.derived_id(who.name or "")
        entry = callers.get(key) or {}
        name = who.name or entry.get("name")
        if not name:
            raise tasks.Invalid(UNKNOWN_ID)
        added = False
        if who.avatar is MISSING:
            ref = entry.get("avatar")
        elif who.avatar is None:
            ref = None
        else:
            ref, added = _store(*who.avatar)
        callers[key] = {"name": name, "avatar": ref, "updated_at": _now()}
        if len(callers) > CALLERS_MAX:
            stale = sorted((k for k in callers if k != key), key=lambda k: callers[k]["updated_at"])
            for old in stale[:len(callers) - CALLERS_MAX]:
                del callers[old]
        atomic_io.write_json(path, reg)
        if added:
            _prune()
    return {"id": key, "name": name, **({"avatar": ref} if ref else {})}


# ── 화면에 싣기 ──────────────────────────────────────────────────────────────────────────────
_URLS: "OrderedDict[tuple[str, str], str]" = OrderedDict()
_URLS_LOCK = threading.Lock()


def avatar_url(ref: Any) -> Optional[str]:
    """그림 주소 → data: URL(화면이 `<img>` 로 그린다). 주소가 틀렸거나 파일이 없거나 내용이 주소 · 받는 그림과 다르면 None."""
    if bot_marks.valid(ref):
        return bot_marks.url(ref)
    digest = bot_identity.ref_digest(ref)
    if digest is None:
        return None
    key = (str(storage.root()), ref)
    with _URLS_LOCK:
        if key in _URLS:
            _URLS.move_to_end(key)
            return _URLS[key]
    folder = avatars_dir()
    for ext in TYPES.values():
        try:
            data = (folder / f"{digest}.{ext}").read_bytes()
        except OSError:
            continue
        if hashlib.sha256(data).hexdigest() != digest:
            return None
        try:
            url = bot_identity.data_url(data)
        except CallerError:
            return None
        with _URLS_LOCK:
            _URLS[key] = url
            while len(_URLS) > URL_CACHE:
                _URLS.popitem(last=False)
        return url
    return None


def agent_services() -> dict[str, str]:
    """연결 id → 그 연결에 묶인 개인 에이전트의 서비스 — Agent Hub › Bots 카드와 Inbox 의 보낸 이가 얼굴을 고르는 값이다(`reports.agent_overview` 와 같은 규칙: 연결 하나에 첫
    에이전트 하나, 서비스 표 `reports.SERVICES` 의 값만, `other` 는 뺀다). 연결의 서비스(`grok` 처럼 사람이 적은 글)와 다를 수 있어 봇 대화의 얼굴은 이것을 먼저 본다.
    저장하지 않고 읽을 때 붙인다 — 사람이 봇의 서비스를 바꾸면 옛 대화의 얼굴도 따라간다."""
    from backend import reports

    out: dict[str, str] = {}
    for agent in reports.list_agents():
        conn_id, service = agent.get("connection"), agent.get("service")
        if isinstance(conn_id, str) and service in reports.SERVICES and service != "other":
            out.setdefault(conn_id, service)
    return out


def _faced(remote: dict[str, Any], caller: Any) -> Any:
    """대화에 적힌 화자 → 등록부에 지금 선 이름과 그림을 단 것. 제 이름을 댄 봇의 이름은 그대로이고, 앱의 이름만 적힌 화자는 그 연결이 지금 불리는 이름으로 선다. 주인이 그림을 뺐으면
    대화에 실려 온 그림도 떼고, 등록부에 그림이 없으면 실려 온 것이 남는다."""
    from backend import assistants, pc_home_callers

    if not isinstance(caller, dict):
        return caller
    out, face = dict(caller), pc_home_callers.face_of(remote, caller)
    if face in (None, remote) and (remote["has_name_override"] or not assistants.own_name(remote["service"], str(caller.get("name") or ""))):
        out["name"] = remote["name"]
    if face is not None and (face["picture"] or face["has_picture_override"]):
        out.pop("avatar", None)
        if face["picture"]:
            out["avatar"] = face["picture"]
    return out


def with_current_faces(doc: dict[str, Any]) -> dict[str, Any]:
    """대화 하나의 사본 - 화자마다 지금의 이름과 그림을 단다. 이 PC 의 연결이 연 대화이거나 등록부를 읽지 못하면 받은 문서 그대로다."""
    from backend import pc_home_callers

    op = doc.get("operator") if isinstance(doc.get("operator"), dict) else {}
    try:
        remote = pc_home_callers.effective_caller(op.get("remote_caller_id"))
    except tasks.TaskError:
        remote = None
    if remote is None:
        return doc

    def row(value: Any) -> Any:
        return {**value, "caller": _faced(remote, value["caller"])} if isinstance(value, dict) and isinstance(value.get("caller"), dict) else value

    lists = {key: [row(value) for value in doc[key]] for key in ("queue", "messages") if isinstance(doc.get(key), list)}
    return {**doc, "operator": row(op), **({"running": row(doc["running"])} if "running" in doc else {}), **lists}


def with_pictures(callers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """비서 목록(`pc_home_callers.list_callers`)의 그림 주소 → 화면이 그리는 data: URL. 넘는 사진(`LIST_PICTURES_MAX`)과 읽지 못한 사진은 null 이고 그 앱의 얼굴로 선다."""
    drawn: dict[str, Optional[str]] = {}

    def shown(row: dict[str, Any]) -> dict[str, Any]:
        ref = row.get("picture")
        if ref is not None and ref not in drawn:
            drawn[ref] = avatar_url(ref) if bot_marks.valid(ref) or len(drawn) < LIST_PICTURES_MAX else None
        return {**row, "picture": drawn.get(ref)}

    return [{**shown(caller), "bots": [shown(bot) for bot in caller["bots"]]} for caller in callers]


def with_faces(rows: list[Any]) -> list[Any]:
    """목록의 줄들 → 봇 대화의 얼굴 · 계정 · 권한 단계 재료를 단다(저장하지 않는 칸). (1) 줄의 `agent_service` — 그 연결에 묶인 개인 에이전트의 서비스(`agent_services`)
    또는 PC Home 원격 봇 덮어쓰기. (2) 봇 대화를 시작한 봇의 그림을, 한 응답에서 그 그림을 처음 쓰는 줄에만 data: URL(`operator.caller.avatar_url`)로. 같은 그림의
    다음 줄은 주소(`avatar`)만 든다 - 화면이 줄들에서 주소 → URL 표를 모은다. 응답 하나의 그림은 `LIST_AVATARS_MAX` 까지(넘는 봇의 줄은 서비스의 기본 얼굴로 선다)."""
    from backend import pa_confirmation, tasks

    services: Optional[dict[str, str]] = None
    pc_callers_map: Optional[dict[str, dict[str, Any]]] = None
    conn_cache: dict[str, Optional[dict[str, Any]]] = {}
    seen: set[str] = set()
    out = []
    for row in rows:
        op = row.get("operator") if isinstance(row, dict) else None
        if not isinstance(op, dict):
            out.append(row)
            continue
        if services is None:
            services = agent_services()
        cid = op.get("id")
        if isinstance(cid, str) and cid not in conn_cache:
            conn_cache[cid] = tasks.get_connection(cid)
        conn_doc = conn_cache.get(cid) if isinstance(cid, str) else None
        resolved_service = services.get(cid) or op.get("caller_service")
        resolved_tier = pa_confirmation.effective_permission_tier(
            conn_doc, agent_id=row.get("agent"), workspace_ref=row.get("workspace_ref"),
        ) if isinstance(conn_doc, dict) else None
        resolved_label = (conn_doc or {}).get("account_label") or op.get("account_label")
        remote_id, rc = op.get("remote_caller_id"), None
        if isinstance(remote_id, str) and remote_id:
            if pc_callers_map is None:
                try:
                    from backend import pc_home_callers

                    pc_callers_map = {c["id"]: c for c in pc_home_callers.list_callers(include_removed=True) if isinstance(c, dict) and c.get("id")}
                except Exception:  # noqa: BLE001
                    pc_callers_map = {}
            rc = pc_callers_map.get(remote_id)
            if isinstance(rc, dict):
                if rc.get("service") and rc["service"] != "other":
                    resolved_service = rc["service"]
                if rc.get("account_label"):
                    resolved_label = str(rc["account_label"])
                if pa_confirmation.valid_permission_tier(rc.get("permission_tier")):
                    resolved_tier = str(rc["permission_tier"])
        extra: dict[str, Any] = {}
        if resolved_service and resolved_service != "other":
            extra["agent_service"] = resolved_service
        if resolved_tier:
            extra["permission_tier"] = resolved_tier
        if resolved_label:
            extra["account_label"] = resolved_label
        if extra:
            row = {**row, **extra}
        caller = op.get("caller")
        next_op = op
        if isinstance(rc, dict) and isinstance(caller, dict):
            caller = _faced(rc, caller)
            next_op = {**next_op, "caller": caller}
        ref = caller.get("avatar") if isinstance(caller, dict) else None
        if isinstance(ref, str) and ref not in seen and len(seen) < LIST_AVATARS_MAX:
            seen.add(ref)
            url = avatar_url(ref)
            if url:
                next_op = {**next_op, "caller": {**caller, "avatar_url": url}}
        if next_op is not op:
            row = {**row, "operator": next_op}
        out.append(row)
    return out


def _refs(doc: dict[str, Any]) -> Iterator[str]:
    """대화 하나가 쓰는 그림의 주소 - 시작한 봇, 그다음 최근 줄부터(도는 차례 · 큐 · 대화록)."""
    op = doc.get("operator") if isinstance(doc.get("operator"), dict) else {}
    queue = doc.get("queue") if isinstance(doc.get("queue"), list) else []
    messages = doc.get("messages") if isinstance(doc.get("messages"), list) else []
    for row in [op, doc.get("running"), *reversed(queue), *reversed(messages)]:
        caller = row.get("caller") if isinstance(row, dict) else None
        ref = caller.get("avatar") if isinstance(caller, dict) else None
        if isinstance(ref, str):
            yield ref


def doc_avatars(doc: dict[str, Any]) -> dict[str, str]:
    """대화 하나 읽기의 덧칸 - 그 대화가 쓰는 그림의 주소 → data: URL, `DOC_AVATARS_MAX` 까지."""
    out: dict[str, str] = {}
    for ref in _refs(doc):
        if ref in out:
            continue
        if len(out) >= DOC_AVATARS_MAX:
            break
        url = avatar_url(ref)
        if url:
            out[ref] = url
    return out
