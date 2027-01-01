"""한 사람의 원격 워크스페이스와 주인의 PC Nabla 를 Connect 터널 너머로 잇는 PC Home 다리(D754) — 게이트웨이(호스트) 쪽 코어.

원격 MCP 호스트(`mcp.nablanous.com`)는 라우팅과 신원 · 자리(D753)만 맡고, 개인 PC 사용자의 실행 에이전트(`chat_agents` · `chat_start` ·
`chat_send` · `agents_list` · `agent_create` · `agent_invoke`)는 주인의 PC Nabla 에서 돈다. 클라우드 설치를 그대로 쓰는 사람은 PC Home 을
짝짓지 않으면 지금처럼 그 호스트의 로컬 에이전트를 쓴다.

보안 경계:
- 바깥 호출자는 `device_id` 만 고르고 릴레이 주소는 고정 상수(`engine_delegation.RELAY`)로만 계산한다(SSRF 차단).
- 짝짓기 제안(`offers/<id>.json`)은 주인의 PC 가 서명된 `ping` 에 200 으로 답한 뒤에만 활성 집(`homes/<person>.json`)으로 승격된다 — 승인되지
  않은 `pc_pair` 호출이 이미 연결된 PC Home 을 덮어쓰거나 끊지 못한다(DoS 차단).
- 한 사람에게 여러 컴퓨터가 연결된다(D870, 기록은 `pc_home_links`). 컴퓨터마다 제 허락을 따로 갖고, 기본 컴퓨터(`homes/<person>.json`)는 사람이 로그인 창이나 Settings 에서 고른다.
  앱은 제 호출이 갈 곳만 바꾼다 - 다른 앱의 것도, 사람의 기본도 바꾸지 못한다.
- PC 쪽 승인(`engine_grants home <id>`)은 호스트 OAuth 의 검증된 Google `sub`+`email` 과 PC Connect 의 Google 계정이 같은 사람임을
  `connect_protocol.engine_account_claim` 으로 대조한다. 요청마다 게이트웨이의 Ed25519 개인키로 본문 전체에
  서명하고(`Authorization: Bearer nbh1.<sig>`), API 키와 저장된 열쇠는 릴레이로 건너가지 않는다. PC 찾기와 자동 짝짓기만 주인의 로그인 증명(`proof_token`)을 보낸다.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import functools
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend import assistants, atomic_io, connect_protocol as cp, engine_delegation as ed, filelock, optional_modules, pc_home_links, redact, reports, storage, tasks

PREFIX = cp.PC_HOME_PREFIX
KIND = "pc_home"
MAX_OFFER_AGE = 600
MAX_OFFERS_PER_PERSON = 4
OFFER_STILL_GOOD = 120               # 이만큼(초) 남은 제안은 같은 컴퓨터를 다시 청해도 그대로 쓴다
MAX_ASKING = 8                       # 제안 하나에 적는, 그 컴퓨터를 청한 앱
RPC_PER_PERSON = 30
WINDOW = 65.0
MEMORY_SYNC_LIMIT = 50
MEMORY_SYNC_MAX_TOTAL = 250
MEMORY_IMPORT_BATCH_MAX_BYTES = 96_000
JWKS_CACHE_TTL_S = 300.0
JWKS_FORCED_GAP_S = 10.0             # 모르는 열쇠의 증명을 쏟아부어도 릴레이에 다시 묻는 것은 이 사이에 한 번이다

OPS_READ = frozenset({"ping", "chat_agents", "chat_list", "chat_get", "agents_list", "memory_export", "memory_search", "memory_read", "memory_core",
                      "thread_agents", "thread_list", "thread_get", "project_status", "project_todos", "overview"})
OPS_WRITE = frozenset({"chat_start", "chat_send", "chat_stop", "chat_settle", "agent_create", "agent_create_live", "team_create", "memory_import"})
# 코딩 스레드의 쓰기(D761) - 그 PC 의 기록(`assistant_threads`)이 되풀이를 가리므로 PC 는 답을 따로 굳혀 두지 않는다(굳히면 허락한 뒤에도 옛 상태가 온다)
OPS_THREAD_WRITE = frozenset({"thread_start", "thread_send", "thread_archive", "thread_stop", "project_manage", "project_report", "project_todo_add"})
OPS_PROJECT_TODOS = frozenset({"project_todos", "project_todo_add"})
OPS = OPS_READ | OPS_WRITE | OPS_THREAD_WRITE

#: PC 를 잇는 보통 길 - 그 PC 의 Nabla 에서 한 번 누르거나(D870), 켜 둔 채 앱에서 다시 로그인하며 고른다(D756). `engine_grants` 명령은 터미널로 Nabla 를 쓰는 주인만 돌릴 수 있고, 설치한 앱에는 없다.
#: 이 말이 든 문장은 모두 300자 안이다 - 비서에게 가는 길이 그 뒤를 자른다(`task_delegation._DETAIL_CAP`)
_PAIR_HOW = ("Ask your owner to open Settings › Computers in Nabla on that computer, turn on Make this computer reachable and press Use this computer. "
             "Or they sign in to Nabla again from this app while it is on")
NOT_PAIRED = "No computer is paired to your owner's workspace yet. " + _PAIR_HOW
LINK_REFUSED = "Your owner's computer refused the link (it may have been disconnected there). " + _PAIR_HOW
TOO_MANY = (f"Your owner's workspace already has {pc_home_links.MAX_LINKED} linked computers. Ask your owner to disconnect one of them in Nabla on that computer "
            "(Settings › Computers), then link this one")

_USAGE_LOCK = threading.Lock()
_USAGE: dict[str, list[float]] = {}
_TRANSPORT: Optional[httpx.AsyncBaseTransport] = None
_JWKS_LOCK = threading.Lock()
_JWKS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_SECURED_DIRS_LOCK = threading.Lock()
_SECURED_DIRS: set[str] = set()
_IN_MEMORY_SYNC_WRITE: contextvars.ContextVar[Optional[tuple[str, str]]] = contextvars.ContextVar(
    "nabla_pc_home_sync_write", default=None,
)
_IN_MEMORY_SYNC_RUN: contextvars.ContextVar[Optional[tuple[str, str]]] = contextvars.ContextVar(
    "nabla_pc_home_sync_run", default=None,
)
_log = logging.getLogger("nabla.pc_home")
_SAFE_DETAIL_RE = re.compile(r"^[A-Za-z0-9_:-]{1,64}$")


def _safe_relay_detail(resp: httpx.Response) -> str:
    if len(resp.content) > 4096:
        return ""
    try:
        body = resp.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    raw = body.get("detail") or body.get("error")
    if isinstance(raw, str) and _SAFE_DETAIL_RE.fullmatch(raw):
        return raw
    return ""


class HomeUnavailable(tasks.TaskError):
    status = 503


class HomeOffline(HomeUnavailable):
    """그 컴퓨터가 지금 붙어 있지 않다 - 켜면 풀린다. 다른 컴퓨터가 켜져 있으면 `pc_home_computers` 가 함께 말한다."""


class RemoteExecutionUnavailable(HomeUnavailable):
    """짝지어진 PC 가 온라인 상태에서 로스터·상태 잠금 등 내부 일시 오류(503)를 돌려준 경우."""


class HomeRecordsUnavailable(HomeUnavailable):
    """게이트웨이의 로컬 PC Home 기록(`homes/` · `offers/` · 감사 원장)을 일시 잠금 등으로 읽거나 쓸 수 없는 경우."""


class HomeTimeout(tasks.TaskError):
    status = 504


SWITCHED_OFF = ("Your owner turned off Allow Remote MCP apps on their computer. "
                "Ask them to turn it on in Nabla on that computer (Settings › Computers)")


class LinkRefused(tasks.Forbidden):
    """그 PC 가 서명된 요청을 받지 않았다 - 짝을 끊었거나, 그 작업을 모르는 옛 앱이다."""


class SwitchedOff(HomeUnavailable):
    """주인이 그 PC 에서 원격 앱을 껐다(`SWITCHED_OFF`). 짝은 살아 있지만 다시 켤 때까지 아무것도 내주지 않는다."""


def encode_json(data: Any) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False).encode("utf-8")


def _path_only(root: Optional[Path] = None) -> Path:
    return (root or storage.root()) / "config" / "pc-home"


def _dir(root: Optional[Path] = None) -> Path:
    base = _path_only(root)
    existed = base.is_dir()
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = str(base)
    with _SECURED_DIRS_LOCK:
        already_secured = existed and key in _SECURED_DIRS
    if not already_secured:
        try:
            from backend import private_paths

            private_paths.private_directory(base)
        except OSError as exc:
            raise HomeUnavailable("Nabla could not secure its PC Home key directory") from exc
        with _SECURED_DIRS_LOCK:
            _SECURED_DIRS.add(key)
    return base


def _memory_links_dir(base: Path) -> Path:
    d = base / "memory-links"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _offers_dir(base: Path) -> Path:
    d = base / "offers"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _homes_dir(base: Path) -> Path:
    d = base / "homes"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _load_or_create_key(base: Path) -> tuple[Ed25519PrivateKey, str]:
    """게이트웨이의 Ed25519 서명 키 — 재시작 뒤에도 같은 공개키를 유지해 PC 의 승인이 풀리지 않는다."""
    key_path = base / "key.json"
    try:
        raw_text = key_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raw_text = None
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not read its PC Home signing key. Try again in a moment") from exc
    if raw_text is not None:
        try:
            doc = json.loads(raw_text)
            priv = Ed25519PrivateKey.from_private_bytes(cp.b64url_decode(doc["private"]))
            pub = cp.b64url_encode(cp.ed25519_public_key_bytes(priv))
            return priv, pub
        except (ValueError, KeyError, TypeError) as exc:
            raise HomeRecordsUnavailable("Nabla could not read its PC Home signing key. Try again in a moment") from exc
    priv = Ed25519PrivateKey.generate()
    raw = priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = cp.b64url_encode(cp.ed25519_public_key_bytes(priv))
    try:
        atomic_io.write_json(key_path, {"private": cp.b64url_encode(raw), "public": pub}, mode=0o600)
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not save its PC Home signing key. Try again in a moment") from exc
    return priv, pub


def person_and_tenant(conn: Any) -> Optional[tuple[str, str]]:
    """연결(사람의 연결 또는 그 자리) → `(person_id, tenant)`. 구역이 없는 로컬 연결은 None, 일시 잠금이면 503(`HomeRecordsUnavailable`)."""
    if not isinstance(conn, dict) or conn.get("revoked_at") or conn.get("kind") != "personal":
        return None
    tenant = conn.get("tenant")
    if not isinstance(tenant, str) or not tenant:
        return None
    seat_of = conn.get("seat_of")
    person = seat_of if isinstance(seat_of, str) and seat_of else conn.get("id")
    if not isinstance(person, str) or not tasks.valid_connection_id(person):
        return None
    base, unreadable = tasks.get_connection_checked(person)
    if unreadable:
        raise HomeRecordsUnavailable("Nabla could not read its workspace connection records. Try again in a moment")
    if not isinstance(base, dict) or base.get("revoked_at") or base.get("kind") != "personal" or base.get("tenant") != tenant:
        return None
    if base.get("seat_of"):
        return None
    return person, tenant


def _verified_oauth_account(person: str) -> tuple[str, str]:
    """원격 OAuth 상태 파일에서 그 사람의 검증된 Google `(engine_account_key(sub), email)` 을 읽는다. 없으면 닫힌 채 거절한다."""
    if not optional_modules.present("backend.mcp_oauth"):
        raise tasks.Conflict("Remote OAuth is not available on this Nabla install")
    from backend import mcp_oauth

    found = mcp_oauth.person_account(person)
    if found == "indeterminate":
        raise HomeUnavailable("Nabla could not read its sign-in records. Try again in a moment")
    if not isinstance(found, tuple) or len(found) != 2:
        raise tasks.Conflict("Sign in once with Google on this Nabla gateway before pairing your computer")
    return found


def create_offer(conn: dict[str, Any], device_id: Any, *, root: Optional[Path] = None,
                 account_override: Optional[tuple[str, str]] = None, here: bool = False) -> dict[str, Any]:
    """그 사람의 PC(`device_id`)로 보낼 10분짜리 짝짓기 제안을 만든다. 활성 집 파일은 아직 건드리지 않는다.

    청한 앱(`conn`)을 함께 적는다 - 사람이 승인하면 그 앱의 호출이 그리로 가고, 그 컴퓨터의 Nabla 가 누가 청했는지 보인다(D870). 같은 컴퓨터를 다시 청하면 앞의 제안을 그대로 준다.
    `here` 는 앱이 아니라 그 컴퓨터가 스스로 청한 것이다(`pc_home_door`) - 새 제안이 그 컴퓨터의 앞 제안을 대신하고, 앞서 청한 앱들을 이어받는다."""
    pt = person_and_tenant(conn)
    if pt is None:
        raise tasks.Forbidden("Only a personal workspace connection can pair a computer")
    person, tenant = pt
    if not isinstance(device_id, str) or not device_id.strip():
        raise tasks.Invalid("device_id is your computer's Nabla Connect device ID (starts with dev_)")
    device = device_id.strip()
    try:
        ed.issuer(device)
    except ValueError:
        raise tasks.Invalid("device_id must be a valid Nabla Connect device ID (starts with dev_)") from None
    account_key, email = account_override if account_override is not None else _verified_oauth_account(person)
    try:
        claim = cp.engine_account_claim(device, account_key, email)
    except ValueError:
        raise tasks.Invalid("Could not build an account claim for that device ID") from None

    now = int(time.time())
    expires = now + MAX_OFFER_AGE
    try:
        base = _dir(root)
        with filelock.exclusive(base / "lock", timeout=5):
            _priv, pub = _load_or_create_key(base)
            public_doc = {
                "kind": KIND,
                "device": device,
                "person": person,
                "tenant": tenant,
                "expires": expires,
                "accountClaim": claim,
                "public": pub,
            }
            offers = _offers_dir(base)
            try:
                offer_names = sorted(os.listdir(offers))
            except FileNotFoundError:
                offer_names = []
            except OSError as exc:
                raise HomeRecordsUnavailable("Nabla could not read its pending computer pairing offers. Try again in a moment") from exc
            active_for_person: list[tuple[int, Path]] = []
            same: list[tuple[int, dict[str, Any], Path]] = []
            for name in offer_names:
                if not os.path.normcase(name).endswith(".json"):
                    continue
                path = offers / name
                try:
                    raw_old = path.read_text(encoding="utf-8")
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    raise HomeRecordsUnavailable("Nabla could not read its pending computer pairing offers. Try again in a moment") from exc
                try:
                    old = json.loads(raw_old)
                    if not isinstance(old, dict):
                        raise ValueError("offer is not an object")
                    old_exp = int((old.get("public_doc") or {}).get("expires") or 0)
                except (ValueError, TypeError):
                    atomic_io.unlink(path, missing_ok=True)
                    continue
                if old_exp <= now:
                    atomic_io.unlink(path, missing_ok=True)
                elif old.get("person") == person and old.get("tenant") == tenant and old.get("device") == device:
                    same.append((int(old.get("created_at") or 0), old, path))
                elif old.get("person") == person:
                    active_for_person.append((int(old.get("created_at") or 0), path))
            if len(active_for_person) >= MAX_OFFERS_PER_PERSON:
                active_for_person.sort(key=lambda item: item[0])
                for _, stale_path in active_for_person[: len(active_for_person) - MAX_OFFERS_PER_PERSON + 1]:
                    atomic_io.unlink(stale_path, missing_ok=True)
            same.sort(key=lambda item: item[0])
            asked = [app for _, old, _ in same for app in old.get("apps") or () if isinstance(app, str)] + ([] if here else [str(conn["id"])])
            latest = same[-1][1]["public_doc"] if same and not here else {"expires": 0}
            if latest["expires"] >= now + OFFER_STILL_GOOD and latest == {**public_doc, "expires": latest["expires"]}:
                public_doc, expires = latest, latest["expires"]
            offer_id = ed.digest(ed.encode(public_doc))
            for _, _, path in same:
                if path.name != f"{offer_id}.json":
                    atomic_io.unlink(path, missing_ok=True)
            record = {
                "id": offer_id,
                "person": person,
                "tenant": tenant,
                "device": device,
                "created_at": now,
                "apps": list(dict.fromkeys(reversed(asked)))[:MAX_ASKING][::-1],
                "public_doc": public_doc,
            }
            atomic_io.write_json(offers / f"{offer_id}.json", record, mode=0o600)
    except HomeRecordsUnavailable:
        raise
    except TimeoutError:
        raise HomeRecordsUnavailable("Nabla is busy updating its computer pairing offers. Try again in a moment") from None
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not save its computer pairing offer. Try again in a moment") from exc
    return {
        "offer_id": offer_id,
        "device_id": device,
        "expires": expires,
        "status": "requires_pc_approval",
        "approve_command": f"python -m backend.engine_grants home {offer_id}",
        "note": ("Nothing is linked until your owner approves it on that computer: in Nabla there they open Settings › Computers and press Use this computer. "
                 "Nabla there also says that you asked. If that Nabla has no such button, they update it, or sign in to Nabla again from this app while that "
                 "computer is on and pick it. On a computer without a screen they run approve_command in a terminal, with Nabla Connect signed in to the "
                 "same Google account. Then call pc_pair again."),
    }


def lookup_header(identifier: Any, *, root: Optional[Path] = None) -> Optional[str]:
    """공개 `/health` 의 `x-nabla-engine-link` 조회 — 유효하고 만료 전인 제안이면 base64url 공개 문서를 돌려준다."""
    if not isinstance(identifier, str) or not ed.HEX.fullmatch(identifier):
        return None
    path = _path_only(root) / "offers" / f"{identifier}.json"
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        public_doc = doc.get("public_doc")
        if not isinstance(public_doc, dict) or public_doc.get("kind") != KIND:
            return None
        if int(public_doc.get("expires") or 0) <= time.time():
            return None
        if ed.digest(ed.encode(public_doc)) != identifier:
            return None
        return cp.b64url_encode(ed.encode(public_doc))
    except (OSError, ValueError, TypeError):
        return None


def active_home(person: str, tenant: str, *, root: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """이미 승격된 그 사람의 활성 PC Home 기록. 없으면 None, 일시 잠금 등 읽기 오류면 503(`HomeRecordsUnavailable`)."""
    if not tasks.valid_connection_id(person):
        return None
    path = _path_only(root) / "homes" / f"{person}.json"
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not read its paired computer records. Try again in a moment") from exc
    try:
        doc = json.loads(raw)
    except ValueError:
        return None
    if (not isinstance(doc, dict) or doc.get("person") != person or doc.get("tenant") != tenant
            or not isinstance(doc.get("home"), str) or not ed.HEX.fullmatch(doc["home"])
            or not isinstance(doc.get("device"), str)):
        return None
    return doc


def computers(person: str, tenant: str, *, root: Optional[Path] = None) -> list[dict[str, Any]]:
    """그 사람에게 연결된 컴퓨터들(D870), 기본이 먼저다. 줄은 집 기록에 `main` 과 마지막으로 본 `name` · `os` · `version` 을 더한 것이다."""
    main = active_home(person, tenant, root=root)
    try:
        doc = pc_home_links.load(_path_only(root), person, tenant)
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not read its paired computer records. Try again in a moment") from exc
    return pc_home_links.rows(doc, main, person, tenant)


def chosen(conn: Mapping[str, Any], person: str, tenant: str, *, root: Optional[Path] = None) -> tuple[Optional[dict[str, Any]], list[dict[str, Any]]]:
    """컴퓨터를 적지 않은 이 앱의 호출이 가는 곳과, 연결된 컴퓨터 모두. 이 앱이 따로 고른 것이 있으면 그것이고 아니면 기본이다."""
    main = active_home(person, tenant, root=root)
    try:
        doc = pc_home_links.load(_path_only(root), person, tenant)
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not read its paired computer records. Try again in a moment") from exc
    rows = pc_home_links.rows(doc, main, person, tenant)
    wanted = doc["apps"].get(str(conn.get("id")))
    return next((row for row in rows if row["device"] == wanted), rows[0] if rows else None), rows


def _edit_computers(person: str, tenant: str, change: Callable[[dict[str, Any], Optional[dict[str, Any]]], Any], *,
                    root: Optional[Path] = None, timeout: float = 5.0, moves: bool = False) -> Any:
    """연결된 컴퓨터의 기록을 잠금 안에서 고친다. `change(doc, main)` 의 `doc["linked"]` 에는 기본 컴퓨터도 들어 있다. `moves` 는 호출이 갈 곳을 바꾸는 일이다 - 새 연결(`_promote_offer`)처럼
    기억을 옮기는 중이면 끝나기를 기다린다."""
    if moves and _IN_MEMORY_SYNC_WRITE.get() == _sync_lock_key(person, root):
        raise HomeRecordsUnavailable("Nabla is busy syncing personal memory with your paired computer. Try again in a moment")
    try:
        base = _dir(root)
        with contextlib.ExitStack() as locks:
            if moves:
                locks.enter_context(filelock.exclusive(_person_sync_lock_path(base, person), timeout=timeout))
            locks.enter_context(filelock.exclusive(base / "lock", timeout=timeout))
            main = active_home(person, tenant, root=root)
            doc = pc_home_links.load(base, person, tenant)
            before = json.dumps(doc, sort_keys=True)
            if main is not None:
                doc["linked"][main["device"]] = {"home": main["home"], "paired_at": int(main.get("paired_at") or 0)}
            out = change(doc, main)
            if json.dumps(doc, sort_keys=True) != before:
                pc_home_links.save(base, person, tenant, doc)
            return out
    except HomeRecordsUnavailable:
        raise
    except TimeoutError:
        raise HomeRecordsUnavailable("Nabla is busy updating its paired computer records. Try again in a moment") from None
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not update its paired computer records. Try again in a moment") from exc


def choose_for_app(conn: Mapping[str, Any], person: str, tenant: str, device: str, *, root: Optional[Path] = None) -> None:
    """이 앱의 호출이 갈 곳을 연결된 컴퓨터 하나로 정한다(D870). 기본 컴퓨터를 고르면 따로 고른 것을 지운다 - 그 뒤로 사람의 기본을 따른다."""
    def change(doc: dict[str, Any], main: Optional[dict[str, Any]]) -> None:
        doc["apps"].pop(conn["id"], None)
        if device in doc["linked"] and (main is None or main["device"] != device):
            doc["apps"][conn["id"]] = device

    _edit_computers(person, tenant, change, root=root, moves=True)


def make_main(person: str, tenant: str, device: str, *, app: Optional[str] = None, every_app: bool = False, root: Optional[Path] = None,
              timeout: float = 5.0) -> bool:
    """연결된 컴퓨터 하나를 그 사람의 기본으로 - 사람이 로그인 창이나 Settings 에서 고른 때만 부른다. 연결되지 않은 것이면 아무것도 바꾸지 않고 거짓이다. `app` 은 지금 로그인하는 앱 - 따로 고른 것을
    지워 사람이 고른 기본을 따르게 한다. Settings 에서 고르면(`every_app`) 모든 앱이 그 기본을 따른다."""
    from backend import audit

    def change(doc: dict[str, Any], main: Optional[dict[str, Any]]) -> bool:
        row = doc["linked"].get(device)
        if row is None:
            return False
        if every_app:
            doc["apps"].clear()
        doc["apps"].pop(app, None)
        for gone in [other for other, seen in doc["seen"].items() if seen.get("left") and other != device]:
            doc["linked"].pop(gone, None)
        if main is None or main["device"] != device:
            base = _path_only(root)
            pc_home_links.save(base, person, tenant, doc)                      # 앞의 기본을 먼저 남긴다 - 사이에 꺼져도 연결을 잃지 않는다
            audit.record("pc_home.main_changed", "The owner chose the main computer for this workspace", data_root=root or storage.root(),
                         connection=person, detail={"device": device, "previous_device": (main or {}).get("device")})
            atomic_io.write_json(_homes_dir(base) / f"{person}.json",
                                 {"home": row["home"], "device": device, "person": person, "tenant": tenant, "paired_at": row["paired_at"]}, mode=0o600)
        return True

    return _edit_computers(person, tenant, change, root=root, timeout=timeout, moves=True)


def _learn(home: Mapping[str, Any], said: dict[str, str], *, root: Optional[Path] = None) -> None:
    """그 컴퓨터가 방금 댄 이름 · 운영체제 · 버전(`pc_home_links.about` 이 거른 것)을 기억한다 - 바뀌었을 때만 적는다. 적지 못해도 이미 온 답은 그대로다."""
    if not said or said == {key: home[key] for key in ("name", "os", "version") if home.get(key)}:
        return

    def change(doc: dict[str, Any], _main: Any) -> None:
        if home["device"] in doc["linked"]:
            doc["seen"][home["device"]] = said

    try:
        _edit_computers(home["person"], home["tenant"], change, root=root, timeout=1.0)
    except HomeUnavailable:
        _log.info("PC Home could not record a computer's name")


def others(person: str, tenant: str, *, root: Optional[Path] = None) -> list[dict[str, Any]]:
    """그 사람의 연결되지 않은 컴퓨터 - 그 사람의 컴퓨터가 알려 주었거나 로그인할 때 사람의 증명으로 읽은 것뿐이다(D870)."""
    try:
        doc = pc_home_links.load(_path_only(root), person, tenant)
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not read its paired computer records. Try again in a moment") from exc
    linked = {row["device"] for row in computers(person, tenant, root=root)}
    return [row for row in doc["others"] if row["device"] not in linked]


def note_others(person: str, tenant: str, rows: list[dict[str, Any]], *, root: Optional[Path] = None) -> list[dict[str, Any]]:
    """방금 들은 연결되지 않은 컴퓨터를 적고, 거른 줄을 돌려준다. 연결된 컴퓨터의 줄은 버린다 - 한 컴퓨터가 다른 연결된 컴퓨터의 이름을 바꾸지 못한다."""
    def change(doc: dict[str, Any], _main: Any) -> list[dict[str, Any]]:
        heard = pc_home_links.elsewhere(rows, doc["linked"])
        doc["others"] = heard
        return heard

    try:
        return _edit_computers(person, tenant, change, root=root, timeout=1.0)
    except HomeUnavailable:
        return pc_home_links.elsewhere(rows, {row["device"] for row in computers(person, tenant, root=root)})


def forget(home: Mapping[str, Any], *, root: Optional[Path] = None) -> None:
    """그 컴퓨터가 짝을 끊었다 - 이름과 버전을 지우고 연결에서 뺀다. 기본 컴퓨터면 그 파일이 남고 끊겼다고 적힌다: 하던 일을 말없이 다른 컴퓨터로 옮기지 않는다."""
    def change(doc: dict[str, Any], main: Optional[dict[str, Any]]) -> None:
        row = doc["linked"].get(home["device"])
        if row is not None and row["home"] == home["home"]:            # 그새 다시 연결했으면 앞의 연결이 끊긴 것이다
            if main is not None and main["device"] == home["device"]:
                doc["seen"][home["device"]] = {"left": True}
            else:
                del doc["linked"][home["device"]]

    try:
        _edit_computers(home["person"], home["tenant"], change, root=root, timeout=1.0)
    except HomeUnavailable:
        _log.info("PC Home could not record a removed link")


def asking(offer: Mapping[str, Any]) -> list[dict[str, Any]]:
    """그 제안을 청한 앱들의 연결, 최근에 청한 것이 뒤다 - 그새 철회됐거나 다른 사람의 것이 된 연결은 뺀다."""
    out = []
    for app in offer.get("apps") or ():
        conn, _unreadable = tasks.get_connection_checked(app) if tasks.valid_connection_id(app) else (None, False)
        if conn is not None and person_and_tenant(conn) == (offer["person"], offer["tenant"]):
            out.append(conn)
    return out


def _pending_candidates(person: str, tenant: str, *, root: Optional[Path] = None) -> list[dict[str, Any]]:
    """승인 대기 중인 그 사람의 제안들(최신순) — PC 가 `ping` 에 답하면 활성 집으로 승격할 후보."""
    offers = _path_only(root) / "offers"
    try:
        names = sorted(os.listdir(offers))
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not read its pending computer pairing offers. Try again in a moment") from exc
    now = time.time()
    out: list[dict[str, Any]] = []
    for name in names:
        if not os.path.normcase(name).endswith(".json"):
            continue
        path = offers / name
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise HomeRecordsUnavailable("Nabla could not read its pending computer pairing offers. Try again in a moment") from exc
        try:
            doc = json.loads(raw)
            pub = doc.get("public_doc") if isinstance(doc, dict) else None
        except ValueError:
            continue
        if (isinstance(doc, dict) and isinstance(pub, dict)
                and doc.get("person") == person and doc.get("tenant") == tenant
                and isinstance(doc.get("id"), str) and ed.HEX.fullmatch(doc["id"])
                and isinstance(doc.get("device"), str) and float(pub.get("expires") or 0) > now):
            out.append(doc)
    out.sort(key=lambda d: int(d.get("created_at") or 0), reverse=True)
    return out


def has_home_or_pending(conn: Any, *, root: Optional[Path] = None) -> bool:
    pt = person_and_tenant(conn)
    if pt is None:
        return False
    person, tenant = pt
    return bool(computers(person, tenant, root=root)) or bool(_pending_candidates(person, tenant, root=root))


def _reserve_budget(person: str) -> None:
    with _USAGE_LOCK:
        now = time.monotonic()
        recent = [t for t in _USAGE.get(person, ()) if t > now - WINDOW]
        if len(recent) >= RPC_PER_PERSON:
            raise tasks.TooManyRequests("Your workspace reached its computer request limit. Wait a minute and try again")
        recent.append(now)
        _USAGE[person] = recent


def _infer_caller_service(name: Any, seat_app: Any = None) -> str:
    words = f"{name or ''} {seat_app or ''}".lower().split()             # 자리의 이름은 앱의 이름과 같을 때가 많다 - `Muse Muse` 도 Muse 다
    low = " ".join(words)
    if not low:
        return "other"
    if "duet" in low or low == "claude" or low.startswith("claude "):
        return "claude-duet"
    if "cursor" in low:
        return "cursor"
    if "grok" in low:
        return "grok-bot"
    if "chatgpt" in low:
        return "chatgpt"
    if words[0] in ("dot", "dots"):
        return "dot"
    if "muse" in words:
        return "muse"
    if "gemini" in low:
        return "gemini"
    return "other"


def app_identity(conn: Mapping[str, Any], name: str, service: Any) -> tuple[str, str]:
    """이 자리의 (이름, 서비스). 서비스를 모르면 이름에서 읽는다. 등록이 적은 이름이 그 앱의 이름이 아닐 때는(`Cursor` 라는 이름으로 오는 Grok Bot, D873) 로그인이 돌아가는 곳으로 안다 -
    그때 앱의 이름뿐인 이름은 그 앱의 이름으로 바꿔 말한다. 등록과 자리에 적힌 이름은 그대로 둔다: 같은 앱이 다시 왔는지를 그것으로 잰다(`mcp_oauth.landing`)."""
    known = service if isinstance(service, str) and service not in ("", "other") else _infer_caller_service(name, conn.get("seat_app"))
    if known in ("cursor", "other") and optional_modules.present("backend.mcp_oauth"):
        from backend import mcp_oauth

        behind = mcp_oauth.app_of(str(conn["id"]))
        if behind is not None:
            return (name if assistants.own_name(behind, name) else assistants.TITLES[behind]), behind
    return name, known


def _sibling_seats(conn: dict[str, Any]) -> tuple[list[str], list[str]]:
    tenant = conn.get("tenant")
    my_id = conn.get("id")
    if not isinstance(tenant, str) or not tenant:
        return [], []
    ids: list[str] = []
    names: list[str] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    try:
        all_conns = tasks.list_connections()
    except Exception:  # noqa: BLE001
        return [], []
    for other in all_conns:
        if not isinstance(other, dict):
            continue
        oid = other.get("id")
        if not isinstance(oid, str) or not oid or oid == my_id or other.get("revoked_at"):
            continue
        if other.get("tenant") != tenant:
            continue
        if oid not in seen_ids and len(ids) < 32:
            seen_ids.add(oid)
            ids.append(oid)
        other_agent = reports.agent_for_connection(oid) or {}
        for cand in (other_agent.get("name"), other.get("seat_app")):
            if isinstance(cand, str) and cand.strip():
                key = cand.strip().lower()
                if key not in seen_names and len(names) < 32:
                    seen_names.add(key)
                    names.append(cand.strip()[:80])
    return ids, names


def _caller_meta(conn: dict[str, Any], person: str) -> dict[str, Any]:
    from backend import pa_confirmation

    agent = reports.agent_for_connection(conn["id"]) or {}
    name = agent.get("name") or conn.get("seat_app") or conn["id"]
    service = agent.get("service")
    if not isinstance(service, str) or service == "other":
        service = conn.get("service") or service or "other"
    name, service = app_identity(conn, str(name), service)
    tier = pa_confirmation.normalize_permission_tier(conn)
    meta: dict[str, Any] = {
        "id": conn["id"],
        "name": name[:80],
        "service": service[:32],
        "main": conn["id"] == person,
        "permission_tier": tier,
    }
    # 새 선택은 서명되는 부르는 이 기록에만 싣는다. 도구 인수와 봇의 자기소개는 쓰지 않는다.
    if (access := pa_confirmation.assistant_access(conn)) is not None:
        meta["assistant_access"] = access
        if isinstance(conn.get("assistant_access_revision"), str):
            meta["assistant_access_revision"] = conn["assistant_access_revision"]
    if isinstance(conn.get("account_email"), str) and conn["account_email"].strip():
        meta["account_email"] = conn["account_email"].strip().lower()[:254]
    if isinstance(conn.get("account_label"), str) and conn["account_label"].strip():
        meta["account_label"] = conn["account_label"].strip()[:60]
    if tier == "full_access" and isinstance(conn.get("full_access_expires_at"), str):
        meta["full_access_expires_at"] = conn["full_access_expires_at"]
    if isinstance(conn.get("full_access_scope"), dict):
        meta["full_access_scope"] = conn["full_access_scope"]
    sibling_ids, sibling_names = _sibling_seats(conn)
    if sibling_ids:
        meta["sibling_ids"] = sibling_ids
    if sibling_names:
        meta["sibling_names"] = sibling_names
    return meta


async def _send_signed(
    priv: Ed25519PrivateKey,
    home_id: str,
    device: str,
    person: str,
    tenant: str,
    caller: dict[str, Any],
    op: str,
    args: dict[str, Any],
    *,
    request_id: Optional[str] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    timeout_s: Optional[float] = None,
    charge_budget: bool = True,
) -> tuple[int, Optional[dict[str, Any]]]:
    url = ed.issuer(device) + "/mcp"
    payload: dict[str, Any] = {
        "home": home_id,
        "audience": url,
        "person": person,
        "tenant": tenant,
        "caller": caller,
        "op": op,
        "issued": int(time.time()),
        "nonce": secrets.token_hex(16),
        "args": args,
    }
    if request_id is not None:
        payload["request_id"] = request_id
    body = encode_json(payload)
    if len(body) > cp.ENGINE_MCP_MAX_REQUEST:
        raise tasks.Invalid("Request to the paired computer is too large")
    if charge_budget:
        _reserve_budget(person)
    auth = PREFIX + cp.b64url_encode(priv.sign(body))
    limit = timeout_s if timeout_s is not None else (5.0 if op == "ping" else float(cp.ENGINE_MCP_TIMEOUT + 2))
    chosen_transport = transport if transport is not None else _TRANSPORT
    try:
        async with asyncio.timeout(limit), httpx.AsyncClient(
            timeout=limit, trust_env=False, follow_redirects=False, transport=chosen_transport,
        ) as client:
            async with client.stream("POST", url, content=body, headers={
                "Authorization": auth, "Content-Type": "application/json", "Accept-Encoding": "identity",
            }) as resp:
                status = resp.status_code
                if status != 200:
                    err_body: Optional[dict[str, Any]] = None
                    if status in (401, 403, 502):
                        raw_err = bytearray()
                        async for chunk in resp.aiter_bytes():
                            raw_err.extend(chunk)
                            if len(raw_err) > 4096:
                                break
                        if len(raw_err) <= 4096:
                            try:
                                parsed_err = json.loads(raw_err)
                                if isinstance(parsed_err, dict):
                                    err_body = parsed_err
                            except ValueError:
                                pass
                    if status == 403 and (err_body or {}).get("error") == "remote_mcp_disabled":
                        return 200, {"ok": False, "status": 502, "error": SWITCHED_OFF}      # 짝은 살아 있다 - 다시 이어도 풀리지 않는다
                    return status, err_body
                raw = bytearray()
                async for chunk in resp.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > cp.ENGINE_MCP_MAX_RESPONSE:
                        raise HomeUnavailable("Response from the paired computer exceeded the size limit")
                named = resp.headers.get(cp.COMPUTER_HEADER)
    except (TimeoutError, httpx.TimeoutException):
        raise HomeTimeout("Your owner's computer timed out before answering. Check the outcome before retrying a write") from None
    except (httpx.HTTPError, OSError):
        raise HomeUnavailable("Your owner's computer is offline or unreachable over Nabla Connect") from None
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise HomeUnavailable("Invalid response from the paired computer") from None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("result"), dict):
        raise HomeUnavailable("Malformed response from the paired computer")
    result = parsed["result"]
    if named and not isinstance(result.get("computer"), dict):                  # 제 이름을 대지 않는 옛 앱 - 릴레이가 아는 등록 이름이다(D870)
        result = {**result, "computer": _relay_named(named)}
    return 200, result


def _relay_named(value: str) -> dict[str, Any]:
    try:
        doc = json.loads(cp.b64url_decode(value)) if len(value) <= 1024 else None
    except ValueError:
        doc = None
    return {key: doc.get(key) for key in ("name", "platform")} if isinstance(doc, dict) else {}


async def _fetch_relay_jwks(
    transport: Optional[httpx.AsyncBaseTransport] = None,
    *,
    force_refresh: bool = False,
) -> tuple[dict[str, Any], bool]:
    """고정된 Connect 릴레이(`ed.RELAY`)의 공개 서명 키 집합(`/.well-known/nabla-connect.json`)을 읽는다."""
    jwks_url = ed.RELAY.rstrip("/") + "/.well-known/nabla-connect.json"
    chosen_transport = transport if transport is not None else _TRANSPORT
    use_cache = chosen_transport is None
    if use_cache:
        with _JWKS_LOCK:
            cached = _JWKS_CACHE.get(jwks_url)
            if cached is not None and cached[0] > time.monotonic() + (JWKS_CACHE_TTL_S - JWKS_FORCED_GAP_S if force_refresh else 0):
                return cached[1], True
    try:
        async with asyncio.timeout(5.0), httpx.AsyncClient(
            timeout=5.0, trust_env=False, follow_redirects=False, transport=chosen_transport,
        ) as client:
            resp = await client.get(jwks_url, headers={"Accept": "application/json", "Accept-Encoding": "identity"})
            if resp.status_code != 200:
                raise HomeUnavailable("Could not verify device ownership with the Nabla Connect relay")
            doc = resp.json()
    except (TimeoutError, httpx.HTTPError, OSError, ValueError):
        raise HomeUnavailable("Could not verify device ownership with the Nabla Connect relay") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("keys"), list):
        raise HomeUnavailable("Invalid public key set from the Nabla Connect relay")
    if use_cache:
        with _JWKS_LOCK:
            _JWKS_CACHE[jwks_url] = (time.monotonic() + JWKS_CACHE_TTL_S, doc)
    return doc, False


async def account_proof_holds(proof: Any, device: str, claim: Any, *, max_age_s: Optional[int] = None,
                              transport: Optional[httpx.AsyncBaseTransport] = None) -> bool:
    """릴레이가 서명한 계정 소유 증명이 그 컴퓨터와 그 계정(`claim`)의 것인가. `max_age_s` 면 릴레이가 그 안에 갓 낸 것이라야 한다. 릴레이의 공개 열쇠를 지금 읽지 못하면 `HomeUnavailable` 이다."""
    if not isinstance(claim, str) or not ed.HEX.fullmatch(claim) or not isinstance(proof, str) or not proof or not proof.isascii():
        return False

    def holds(jwks: dict[str, Any]) -> bool:
        claims = cp.verify_engine_account_proof(proof, jwks, ed.RELAY, device, claim)
        return max_age_s is None or claims["iat"] >= time.time() - max_age_s - cp.CLOCK_SKEW_S

    jwks, from_cache = await _fetch_relay_jwks(transport)
    try:
        return holds(jwks)
    except cp.ProtocolError as exc:
        if not from_cache or exc.code not in ("unknown_kid", "invalid_signature"):
            return False
    jwks, _ = await _fetch_relay_jwks(transport, force_refresh=True)
    try:
        return holds(jwks)
    except cp.ProtocolError:
        return False


async def _verify_offer_promotion(
    offer_doc: dict[str, Any],
    ping_res: dict[str, Any],
    *,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> bool:
    """대기 중인 제안을 활성 PC Home 으로 승격하기 전에 릴레이 EdDSA 계정 소유 증명(`account_proof`)을 검증한다."""
    pub = offer_doc.get("public_doc")
    device = offer_doc.get("device")
    if not isinstance(pub, dict) or not isinstance(ping_res, dict) or not isinstance(device, str) or pub.get("device") != device:
        return False
    try:
        return await account_proof_holds(ping_res.get("account_proof"), device, pub.get("accountClaim"), transport=transport)
    except HomeUnavailable:
        return False


def _sync_lock_key(person: str, root: Optional[Path] = None) -> tuple[str, str]:
    target_root = root or storage.root()
    return os.path.normcase(str(target_root.resolve())), person


def _person_sync_lock_path(base: Path, person: str) -> Path:
    safe_person = re.sub(r"[^A-Za-z0-9_.-]", "_", person).lstrip(".-") or "person"
    sync_dir = base / "sync-locks"
    sync_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    return sync_dir / f"{safe_person}.lock"


def _person_sync_run_lock_path(base: Path, person: str) -> Path:
    safe_person = re.sub(r"[^A-Za-z0-9_.-]", "_", person).lstrip(".-") or "person"
    run_dir = base / "sync-runs"
    run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    return run_dir / f"{safe_person}.lock"


async def _run_thread_uninterruptible(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """`asyncio.to_thread` 와 달리 호출 코루틴이 취소(`CancelledError`)되어도 작업 스레드가 완전히 끝날 때까지 기다린 뒤 취소를 전파한다."""
    ctx = contextvars.copy_context()
    loop = asyncio.get_running_loop()
    fut = loop.run_in_executor(None, functools.partial(ctx.run, fn, *args, **kwargs))
    cancelled = False
    while not fut.done():
        try:
            await asyncio.shield(fut)
        except asyncio.CancelledError:
            cancelled = True
        except BaseException:
            if cancelled:
                raise asyncio.CancelledError() from None
            raise
    if cancelled:
        with contextlib.suppress(BaseException):
            fut.result()
        raise asyncio.CancelledError()
    return fut.result()


@contextlib.asynccontextmanager
async def _person_sync_run_gate(person: str, *, root: Optional[Path] = None, timeout: float = 45.0):
    lock_key = _sync_lock_key(person, root)
    if _IN_MEMORY_SYNC_RUN.get() == lock_key:
        raise HomeRecordsUnavailable("Nabla is busy syncing personal memory with your paired computer. Try again in a moment")

    def _enter() -> Any:
        base = _dir(root)
        lock_file = _person_sync_run_lock_path(base, person)
        ctx = filelock.exclusive(lock_file, timeout=timeout)
        ctx.__enter__()
        return ctx

    def _exit(ctx: Any) -> None:
        with contextlib.suppress(OSError):
            ctx.__exit__(None, None, None)

    try:
        lock_ctx = await _run_thread_uninterruptible(_enter)
    except HomeRecordsUnavailable:
        raise
    except TimeoutError:
        raise HomeRecordsUnavailable("Nabla is busy syncing personal memory with your paired computer. Try again in a moment") from None
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not lock its paired computer sync records. Try again in a moment") from exc
    token = _IN_MEMORY_SYNC_RUN.set(lock_key)
    try:
        yield
    finally:
        _IN_MEMORY_SYNC_RUN.reset(token)
        await _run_thread_uninterruptible(_exit, lock_ctx)


@contextlib.asynccontextmanager
async def _person_sync_gate(person: str, *, root: Optional[Path] = None, timeout: float = 30.0):
    lock_key = _sync_lock_key(person, root)

    def _enter() -> Any:
        base = _dir(root)
        lock_file = _person_sync_lock_path(base, person)
        ctx = filelock.exclusive(lock_file, timeout=timeout)
        ctx.__enter__()
        return ctx

    def _exit(ctx: Any) -> None:
        with contextlib.suppress(OSError):
            ctx.__exit__(None, None, None)

    try:
        lock_ctx = await _run_thread_uninterruptible(_enter)
    except HomeRecordsUnavailable:
        raise
    except TimeoutError:
        raise HomeRecordsUnavailable("Nabla is busy syncing or switching your paired computer. Try again in a moment") from None
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not lock its paired computer sync records. Try again in a moment") from exc
    token = _IN_MEMORY_SYNC_WRITE.set(lock_key)
    try:
        yield
    finally:
        _IN_MEMORY_SYNC_WRITE.reset(token)
        await _run_thread_uninterruptible(_exit, lock_ctx)


def _promote_offer(
    base: Path,
    offer_doc: dict[str, Any],
    *,
    root: Optional[Path] = None,
    lock_timeout: float = 5.0,
    main: Optional[bool] = None,
    about: Any = None,
) -> dict[str, Any]:
    """확인을 마친 컴퓨터를 연결한다. `main` 이 참이면 그 사람의 기본이 되고, 거짓이면 연결만 된다. 적지 않으면(터미널로 승인한 제안) 기본이 없거나 같은 컴퓨터일 때만 기본이다 - 이미 쓰던 컴퓨터가
    있는 사람의 기본은 사람이 고른다(D870). `about` 은 그 컴퓨터가 댄 이름과 버전이다."""
    from backend import audit

    target_root = root or storage.root()
    person_id = str(offer_doc.get("person") or "")
    if _IN_MEMORY_SYNC_WRITE.get() == _sync_lock_key(person_id, target_root):
        raise HomeRecordsUnavailable("Nabla is busy syncing personal memory with your paired computer. Try again in a moment")
    prev_device: Optional[str] = None
    previous: Optional[dict[str, Any]] = None
    try:
        lock_deadline = time.monotonic() + max(0.01, float(lock_timeout))
        sync_lock_file = _person_sync_lock_path(base, person_id)
        with contextlib.ExitStack() as lock_stack:
            lock_stack.enter_context(filelock.exclusive(sync_lock_file, timeout=max(0.01, lock_deadline - time.monotonic())))
            rem_base_lock = lock_deadline - time.monotonic()
            if rem_base_lock <= 0:
                raise TimeoutError("pc home promote lock budget exhausted")
            lock_stack.enter_context(filelock.exclusive(base / "lock", timeout=rem_base_lock))
            home_file = _homes_dir(base) / f"{offer_doc['person']}.json"
            previous = active_home(offer_doc["person"], offer_doc["tenant"], root=target_root)
            prev_device = previous["device"] if previous else None
            known = pc_home_links.load(base, offer_doc["person"], offer_doc["tenant"])
            if previous is not None:
                known["linked"][previous["device"]] = {"home": previous["home"], "paired_at": int(previous.get("paired_at") or 0)}
            if offer_doc["device"] not in known["linked"] and len(known["linked"]) >= pc_home_links.MAX_LINKED:
                raise tasks.Conflict(TOO_MANY)
            becomes_main = main is True or not known["linked"] or prev_device == offer_doc["device"]
            safe_person = re.sub(r"[^A-Za-z0-9_.-]", "_", str(offer_doc.get("person") or "person")).lstrip(".-") or "person"
            rem_audit = lock_deadline - time.monotonic()
            if rem_audit <= 0:
                raise TimeoutError("pc home promote audit budget exhausted")
            recorded = audit.emit(
                "pc_home.promoted" if becomes_main else "pc_home.linked",
                "A verified computer became the active PC Home for this workspace" if becomes_main else "A verified computer was linked to this workspace",
                task_id=f"pc_home_{safe_person[:64]}",
                connection=offer_doc["person"],
                data_root=target_root,
                detail={"device": offer_doc["device"], "previous_device": prev_device, "offer": offer_doc["id"][:12]},
                sync=True,
                lock_timeout=rem_audit,
            )
            if not recorded:
                raise HomeRecordsUnavailable("Nabla could not persist the PC Home promotion audit entry. Try again in a moment")
            home_doc = {
                "home": offer_doc["id"],
                "device": offer_doc["device"],
                "person": offer_doc["person"],
                "tenant": offer_doc["tenant"],
                "paired_at": int(time.time()),
            }
            known["linked"][offer_doc["device"]] = {"home": home_doc["home"], "paired_at": home_doc["paired_at"]}
            said = pc_home_links.about(about)
            if said or known["seen"].get(offer_doc["device"], {}).get("left"):
                known["seen"][offer_doc["device"]] = said
            try:
                pc_home_links.save(base, offer_doc["person"], offer_doc["tenant"], known)      # 앞의 기본을 먼저 남긴다 - 사이에 꺼져도 연결을 잃지 않는다
                if becomes_main:
                    atomic_io.write_json(home_file, home_doc, mode=0o600)
                atomic_io.unlink(_offers_dir(base) / f"{offer_doc['id']}.json", missing_ok=True)
            except OSError as exc:
                raise HomeRecordsUnavailable("Nabla could not update its paired computer records. Try again in a moment") from exc
    except HomeRecordsUnavailable:
        raise
    except TimeoutError:
        raise HomeRecordsUnavailable("Nabla is busy updating its paired computer records. Try again in a moment") from None
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not update its paired computer records. Try again in a moment") from exc
    return {**home_doc, "main": becomes_main, **said}


AUTO_BIND_TIMEOUT_S = 6.0


@contextlib.asynccontextmanager
async def _person_bind_gate(person: str, *, root: Optional[Path] = None, timeout: float = AUTO_BIND_TIMEOUT_S):
    """Serialize concurrent automatic PC Home bind + promote sequences for the same person (D756)."""
    safe_person = re.sub(r"[^A-Za-z0-9_.-]", "_", str(person or "person")).lstrip(".-") or "person"

    def _enter() -> Any:
        base = _dir(root)
        lock_file = base / f"bind-{safe_person[:64]}.lock"
        ctx = filelock.exclusive(lock_file, timeout=timeout)
        ctx.__enter__()
        return ctx

    def _exit(ctx: Any) -> None:
        with contextlib.suppress(OSError):
            ctx.__exit__(None, None, None)

    try:
        lock_ctx = await _run_thread_uninterruptible(_enter)
    except HomeRecordsUnavailable:
        raise
    except TimeoutError:
        raise HomeTimeout("Another automatic PC Home pairing is already in progress. Try again shortly") from None
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not lock its PC Home pairing records. Try again in a moment") from exc
    try:
        yield
    finally:
        await _run_thread_uninterruptible(_exit, lock_ctx)


def can_discover(*, transport: Optional[httpx.AsyncBaseTransport] = None) -> bool:
    """Return False during offline pytest runs unless a test transport is explicitly installed."""
    chosen = transport if transport is not None else _TRANSPORT
    if chosen is None and os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    return True


async def discover_devices(
    proof_type: str,
    proof_token: str,
    *,
    mcp_issuer: str,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    timeout_s: float = 3.0,
) -> Optional[list[dict[str, Any]]]:
    """Query the Nabla Connect Relay for the signed-in user's registered PCs (D756).

    Never raises on network/relay errors, so OAuth sign-in never breaks: None means that nobody could be asked.
    """
    if not can_discover(transport=transport):
        return None
    if proof_type not in ("google_id_token", "supabase_jwt") or not proof_token or not mcp_issuer:
        return None
    url = ed.RELAY.rstrip("/") + "/v1/devices/pc-home/discover"
    chosen_transport = transport if transport is not None else _TRANSPORT
    try:
        async with asyncio.timeout(timeout_s), httpx.AsyncClient(
            timeout=timeout_s,
            trust_env=False,
            follow_redirects=False,
            transport=chosen_transport,
        ) as client:
            resp = await client.post(
                url,
                json={
                    "proof_type": proof_type,
                    "proof_token": proof_token,
                    "mcp_issuer": mcp_issuer.rstrip("/"),
                },
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            )
            if resp.status_code != 200 or len(resp.content) > 65_536:
                _log.warning(
                    "PC Home device discovery returned HTTP %s (%s)",
                    resp.status_code,
                    _safe_relay_detail(resp) or "unexpected",
                )
                return None
            data = resp.json()
    except (TimeoutError, httpx.HTTPError, OSError, ValueError):
        return None
    raw_devices = data.get("devices") if isinstance(data, dict) else None
    if not isinstance(raw_devices, list):
        return None
    out: list[dict[str, Any]] = []
    for item in raw_devices[:16]:
        if not isinstance(item, dict):
            continue
        did = item.get("device_id")
        name = item.get("name")
        platform = item.get("platform")
        if (
            not isinstance(did, str)
            or not cp._DEVICE_ID_RE.fullmatch(did)
            or not isinstance(name, str)
            or not name.strip()
        ):
            continue
        raw_seen = item.get("last_seen_at")
        last_seen = int(raw_seen) if isinstance(raw_seen, (int, float)) and not isinstance(raw_seen, bool) else 0
        out.append(
            {
                "device_id": did,
                "name": name.strip()[:120],
                "platform": str(platform or "").strip()[:32],
                "online": bool(item.get("online")),
                "last_seen_at": last_seen,
            }
        )
    return out


def discover_devices_sync(
    proof_type: str,
    proof_token: str,
    *,
    mcp_issuer: str,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    timeout_s: float = 3.0,
) -> Optional[list[dict[str, Any]]]:
    return asyncio.run(
        discover_devices(
            proof_type,
            proof_token,
            mcp_issuer=mcp_issuer,
            transport=transport,
            timeout_s=timeout_s,
        )
    )


async def home_is_revoked(
    conn: dict[str, Any],
    home: dict[str, Any],
    *,
    root: Optional[Path] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    timeout_s: float = 2.0,
) -> bool:
    """Return True iff the currently saved PC Home explicitly refuses our signed ping (401/403, D756)."""
    if not can_discover(transport=transport):
        return False
    person = str(home.get("person") or "")
    tenant = str(home.get("tenant") or "")
    home_id = str(home.get("home") or "")
    device = str(home.get("device") or "")
    if not (person and tenant and home_id and device):
        return False
    try:
        _, priv, caller = await asyncio.to_thread(_load_signing_context, conn, person, root=root)
        status, _ = await _send_signed(
            priv,
            home_id,
            device,
            person,
            tenant,
            caller,
            "ping",
            {},
            transport=transport,
            timeout_s=timeout_s,
            charge_budget=False,
        )
    except Exception:  # noqa: BLE001
        return False
    return status in (401, 403)


def revoked_homes_sync(
    conn: dict[str, Any],
    homes: list[dict[str, Any]],
    *,
    root: Optional[Path] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    timeout_s: float = 2.0,
) -> set[str]:
    """The devices among `homes` that refuse us (`home_is_revoked`), asked side by side (D870)."""
    async def ask() -> list[bool]:
        return await asyncio.gather(*(home_is_revoked(conn, home, root=root, transport=transport, timeout_s=timeout_s) for home in homes))

    return {home["device"] for home, gone in zip(homes, asyncio.run(ask())) if gone} if homes else set()


async def auto_bind_home(
    *,
    person: str,
    tenant: str,
    device_id: str,
    email: str,
    google_sub: str,
    proof_type: str,
    proof_token: str,
    mcp_issuer: str,
    root: Optional[Path] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    timeout_s: float = AUTO_BIND_TIMEOUT_S,
    main: bool = True,
    about: Any = None,
) -> dict[str, Any]:
    """Link a user's online PC directly during browser OAuth consent (D756), as the main one unless `main` is false (D870)."""
    if (
        not tasks.valid_connection_id(person)
        or not tasks.valid_connection_id(tenant)
        or not isinstance(device_id, str)
        or not cp._DEVICE_ID_RE.fullmatch(device_id)
        or not isinstance(email, str)
        or not email.strip()
        or not isinstance(google_sub, str)
        or not google_sub.strip()
    ):
        raise tasks.Invalid("Invalid PC Home bind parameters")

    total_budget = max(0.2, float(timeout_s))
    deadline = time.monotonic() + total_budget
    promote_reserve = min(1.0, total_budget * 0.25)

    def _remaining() -> float:
        return deadline - time.monotonic()

    def _prepare(lock_timeout: float) -> tuple[Path, Ed25519PrivateKey, str]:
        base = _dir(root)
        with filelock.exclusive(base / "lock", timeout=lock_timeout):
            priv, pub = _load_or_create_key(base)
        return base, priv, pub

    gate_timeout = min(total_budget * 0.3, 1.5)
    async with _person_bind_gate(person, root=root, timeout=gate_timeout):
        rem_prepare = _remaining() - promote_reserve
        if rem_prepare <= 0:
            raise HomeTimeout("Your computer timed out while pairing")
        try:
            base, priv, pub = await _run_thread_uninterruptible(_prepare, min(rem_prepare, 1.0))
        except HomeRecordsUnavailable:
            raise
        except TimeoutError:
            raise HomeTimeout("Your computer timed out while pairing") from None
        except OSError as exc:
            raise HomeRecordsUnavailable("Nabla could not read its PC Home signing key. Try again in a moment") from exc

        now_ts = int(time.time())
        claim = cp.engine_account_claim(device_id, cp.engine_account_key(google_sub), email)
        public_doc = {
            "kind": KIND,
            "device": device_id,
            "person": person,
            "tenant": tenant,
            "public": pub,
            "accountClaim": claim,
            "expires": now_ts + MAX_OFFER_AGE,
        }
        offer_id = ed.digest(ed.encode(public_doc))
        nonce = secrets.token_hex(16)
        clean_issuer = mcp_issuer.strip().rstrip("/")
        sig = cp.sign_pc_home_bind_request(
            priv,
            mcp_issuer=clean_issuer,
            device_id=device_id,
            person=person,
            tenant=tenant,
            offer_id=offer_id,
            issued=now_ts,
            nonce=nonce,
        )
        url = f"{ed.RELAY.rstrip('/')}/v1/devices/{device_id}/pc-home/bind"
        chosen_transport = transport if transport is not None else _TRANSPORT
        net_budget = _remaining() - promote_reserve
        if net_budget <= 0:
            raise HomeTimeout("Your computer timed out while pairing")
        try:
            async with asyncio.timeout(net_budget):
                try:
                    async with httpx.AsyncClient(
                        timeout=net_budget,
                        trust_env=False,
                        follow_redirects=False,
                        transport=chosen_transport,
                    ) as client:
                        resp = await client.post(
                            url,
                            json={
                                "proof_type": proof_type,
                                "proof_token": proof_token,
                                "mcp_issuer": clean_issuer,
                                "mcp_public": pub,
                                "person": person,
                                "tenant": tenant,
                                "offer_id": offer_id,
                                "issued": now_ts,
                                "nonce": nonce,
                                "signature": sig,
                            },
                            headers={"Accept": "application/json", "Accept-Encoding": "identity"},
                        )
                        if resp.status_code != 200 or len(resp.content) > 65_536:
                            _log.warning(
                                "PC Home automatic bind returned HTTP %s (%s)",
                                resp.status_code,
                                _safe_relay_detail(resp) or "unexpected",
                            )
                            raise HomeUnavailable("Your computer could not complete automatic PC Home pairing")
                        result = resp.json()
                except HomeUnavailable:
                    raise
                except (TimeoutError, httpx.TimeoutException):
                    raise HomeTimeout("Your computer timed out while pairing") from None
                except (httpx.HTTPError, OSError, ValueError):
                    raise HomeUnavailable("Your computer is offline or unreachable over Nabla Connect") from None

                if not isinstance(result, dict) or result.get("ok") is not True:
                    raise HomeUnavailable("Your computer declined automatic PC Home pairing")

                offer_doc = {
                    "id": offer_id,
                    "device": device_id,
                    "person": person,
                    "tenant": tenant,
                    "public_doc": public_doc,
                    "created_at": now_ts,
                }
                verified = await _verify_offer_promotion(offer_doc, result, transport=transport)
                if not verified:
                    raise HomeUnavailable("Could not verify your computer's account ownership proof")
        except (TimeoutError, httpx.TimeoutException):
            raise HomeTimeout("Your computer timed out while pairing") from None

        rem_promote = _remaining()
        if rem_promote <= 0:
            raise HomeTimeout("Your computer timed out while pairing")
        # Keep _person_bind_gate held until _promote_offer completes with a bounded lock timeout
        # so cancellation can never release per-person serialization while a write is still active.
        return await _run_thread_uninterruptible(
            _promote_offer,
            base,
            offer_doc,
            root=root,
            lock_timeout=min(rem_promote, promote_reserve),
            main=main,
            about=result.get("computer") or about,
        )


def auto_bind_home_sync(
    *,
    person: str,
    tenant: str,
    device_id: str,
    email: str,
    google_sub: str,
    proof_type: str,
    proof_token: str,
    mcp_issuer: str,
    root: Optional[Path] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    timeout_s: float = AUTO_BIND_TIMEOUT_S,
    main: bool = True,
    about: Any = None,
) -> dict[str, Any]:
    return asyncio.run(
        auto_bind_home(
            person=person,
            tenant=tenant,
            device_id=device_id,
            email=email,
            google_sub=google_sub,
            proof_type=proof_type,
            proof_token=proof_token,
            mcp_issuer=mcp_issuer,
            root=root,
            transport=transport,
            timeout_s=timeout_s,
            main=main,
            about=about,
        )
    )


def _load_signing_context(conn: dict[str, Any], person: str, *, root: Optional[Path] = None) -> tuple[Path, Ed25519PrivateKey, dict[str, Any]]:
    try:
        base = _dir(root)
        with filelock.exclusive(base / "lock", timeout=5):
            priv, _ = _load_or_create_key(base)
    except HomeRecordsUnavailable:
        raise
    except TimeoutError:
        raise HomeRecordsUnavailable("Nabla is busy reading its PC Home signing key. Try again in a moment") from None
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not read its PC Home signing key. Try again in a moment") from exc
    return base, priv, _caller_meta(conn, person)


async def resolve_live_home(
    conn: dict[str, Any],
    *,
    root: Optional[Path] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    probe_active: bool = False,
    promote_pending: bool = False,
    preferred_device: Optional[str] = None,
    charge_budget: bool = True,
    main_only: bool = False,
    _budget_state: Optional[dict[str, bool]] = None,
) -> Optional[dict[str, Any]]:
    """이 앱의 호출이 갈 컴퓨터를 찾고, 연결된 것이 없거나 재확인(`probe_active` · `promote_pending` · `preferred_device`) 중일 때 PC 가 승인한 대기 제안을 `ping` 확인 뒤 승격한다. `main_only` 는 앱이
    고른 것과 상관없이 그 사람의 기본 컴퓨터다(기억 - D870)."""
    pt = await asyncio.to_thread(person_and_tenant, conn)
    if pt is None:
        return None
    person, tenant = pt
    state = _budget_state if _budget_state is not None else {"charged": False}

    def _ensure_budget_charged() -> None:
        if charge_budget and not state.get("charged"):
            _reserve_budget(person)
            state["charged"] = True

    def _ping_rate_limited(st: int, body_res: Optional[dict[str, Any]]) -> bool:
        return st == 429 or (isinstance(body_res, dict) and body_res.get("ok") is False and int(body_res.get("status") or 0) == 429)

    said: dict[str, Any] = {}                                                   # 붙어 있는 PC 가 적어 보낸, 지금 받지 못하는 까닭(5xx) - 짝이 없거나 꺼진 것이 아니다

    def _ping_reason(st: int, body_res: Optional[dict[str, Any]]) -> None:
        if st == 200 and isinstance(body_res, dict) and body_res.get("ok") is False and int(body_res.get("status") or 0) >= 500:
            said.update(body_res)

    async def _promoted(offer_doc: dict[str, Any], res: dict[str, Any]) -> dict[str, Any]:
        """승인된 제안을 연결한다. 지금의 기본이 짝을 끊었으면 이것이 기본이 되고, 아니면 그 컴퓨터를 청한 앱의 호출만 그리로 간다(D870). 적기 시작하면 부른 쪽이 떠나도 끝까지 적는다 -
        반만 적힌 연결은 없다."""
        main, gone = linked[0] if linked else None, False
        if main is not None and main["device"] != offer_doc["device"]:
            with contextlib.suppress(tasks.TaskError):
                gone = (await _send_signed(priv, main["home"], main["device"], person, tenant, caller, "ping", {},
                                           transport=transport, timeout_s=4.0, charge_budget=False))[0] in (401, 403)

        def _written() -> dict[str, Any]:
            home = _promote_offer(base, offer_doc, root=root, main=True if gone else None, about=res.get("computer"))
            if gone:
                forget(main, root=root)
            for app in () if home["main"] else asking(offer_doc):
                choose_for_app(app, person, tenant, home["device"], root=root)
            return home

        return await _run_thread_uninterruptible(_written)

    current, linked = await asyncio.to_thread(chosen, conn, person, tenant, root=root)
    if main_only:
        current = linked[0] if linked else None
    if preferred_device is not None:
        current = next((row for row in linked if row["device"] == preferred_device), None)
        all_pending = await asyncio.to_thread(_pending_candidates, person, tenant, root=root)
        candidates = [c for c in all_pending if c.get("device") == preferred_device]
        if candidates or current is not None:
            base, priv, caller = await asyncio.to_thread(_load_signing_context, conn, person, root=root)
            pref_rate_limited = False
            for offer_doc in candidates:
                _ensure_budget_charged()
                try:
                    status, res = await _send_signed(
                        priv, offer_doc["id"], offer_doc["device"], person, tenant, caller, "ping", {},
                        transport=transport, timeout_s=4.0, charge_budget=False,
                    )
                except tasks.TooManyRequests:
                    raise
                except tasks.TaskError:
                    continue
                if _ping_rate_limited(status, res):
                    pref_rate_limited = True
                    continue
                _ping_reason(status, res)
                if (
                    status == 200
                    and isinstance(res, dict)
                    and res.get("ok") is True
                    and res.get("home") == offer_doc["id"]
                    and await _verify_offer_promotion(offer_doc, res, transport=transport)
                ):
                    return await _promoted(offer_doc, res)
            if current is not None:
                if not probe_active:
                    return current
                _ensure_budget_charged()
                status, res = await _send_signed(
                    priv, current["home"], current["device"], person, tenant, caller, "ping", {},
                    transport=transport, timeout_s=4.0, charge_budget=False,
                )
                if status == 200 and isinstance(res, dict) and res.get("ok") is True:
                    return current
                if _ping_rate_limited(status, res) or pref_rate_limited:
                    raise tasks.TooManyRequests("Your owner's computer is busy handling other remote requests. Try again shortly")
                if status in (401, 403):
                    raise LinkRefused(LINK_REFUSED)
                _ping_reason(status, res)
                if said:
                    _raise_remote_error(said)
                raise HomeOffline("Your owner's computer is currently offline or unreachable over Nabla Connect")
            if pref_rate_limited:
                raise tasks.TooManyRequests("Your owner's computer is busy handling other remote requests. Try again shortly")
            if said:
                _raise_remote_error(said)
        return None

    if current is not None and not probe_active and not promote_pending:
        return current
    candidates = await asyncio.to_thread(_pending_candidates, person, tenant, root=root)
    if current is None and not candidates:
        return None
    base, priv, caller = await asyncio.to_thread(_load_signing_context, conn, person, root=root)
    probe_status: Optional[int] = None
    probe_rate_limited = False
    if current is not None and probe_active and not promote_pending:
        _ensure_budget_charged()
        status, res = await _send_signed(
            priv, current["home"], current["device"], person, tenant, caller, "ping", {},
            transport=transport, timeout_s=4.0, charge_budget=False,
        )
        if status == 200 and isinstance(res, dict) and res.get("ok") is True:
            return current
        if _ping_rate_limited(status, res):
            probe_rate_limited = True
        _ping_reason(status, res)
        probe_status = status
    cand_rate_limited = False
    for offer_doc in candidates:
        _ensure_budget_charged()
        try:
            status, res = await _send_signed(
                priv, offer_doc["id"], offer_doc["device"], person, tenant, caller, "ping", {},
                transport=transport, timeout_s=4.0, charge_budget=False,
            )
        except tasks.TooManyRequests:
            raise
        except tasks.TaskError:
            continue
        if _ping_rate_limited(status, res):
            cand_rate_limited = True
            continue
        _ping_reason(status, res)
        if (
            status == 200
            and isinstance(res, dict)
            and res.get("ok") is True
            and res.get("home") == offer_doc["id"]
            and await _verify_offer_promotion(offer_doc, res, transport=transport)
        ):
            return await _promoted(offer_doc, res)
    if current is not None and probe_active:
        if probe_status is None:
            _ensure_budget_charged()
            probe_status, res = await _send_signed(
                priv, current["home"], current["device"], person, tenant, caller, "ping", {},
                transport=transport, timeout_s=4.0, charge_budget=False,
            )
            if probe_status == 200 and isinstance(res, dict) and res.get("ok") is True:
                return current
            if _ping_rate_limited(probe_status, res):
                probe_rate_limited = True
            _ping_reason(probe_status, res)
        if probe_rate_limited or cand_rate_limited:
            raise tasks.TooManyRequests("Your owner's computer is busy handling other remote requests. Try again shortly")
        if probe_status in (401, 403):
            raise LinkRefused(LINK_REFUSED)
        if said:
            _raise_remote_error(said)
        raise HomeOffline("Your owner's computer is currently offline or unreachable over Nabla Connect")
    if current is None and cand_rate_limited:
        raise tasks.TooManyRequests("Your owner's computer is busy handling other remote requests. Try again shortly")
    if current is None and said:
        _raise_remote_error(said)
    return current


def _raise_remote_error(result: dict[str, Any]) -> None:
    status = int(result.get("status") or 400)
    raw_msg = str(result.get("error") or "The paired computer refused this request")
    msg = redact.audit_text(" ".join(raw_msg.split()), data_root=storage.root())[:240] or "The paired computer refused this request"
    if status == 400:
        raise tasks.Invalid(msg)
    if status == 403:
        raise tasks.Forbidden(msg)
    if status == 404:
        raise tasks.NotFound(msg)
    if status == 429:
        raise tasks.TooManyRequests(msg)
    if 400 <= status < 500:                       # 409 와 그 밖의 4xx 도 PC 가 확실히 거절한 것이다 - 모르는 결과로 옮기면 비서가 같은 요청을 끝없이 다시 보낸다
        raise tasks.Conflict(msg)
    if status == 503:
        raise RemoteExecutionUnavailable(msg)
    raise (SwitchedOff if raw_msg == SWITCHED_OFF else HomeUnavailable)(msg)


def _require_pinned_home(
    conn: Mapping[str, Any],
    person: str,
    tenant: str,
    pinned_home: dict[str, Any],
    *,
    root: Optional[Path] = None,
) -> None:
    """이 앱의 컴퓨터가 처음의 그것인가 - 사람이 기본을 바꿨거나 앱이 다른 컴퓨터를 골랐거나 짝이 새로 맺어졌으면 하던 기억 맞추기를 멈춘다."""
    current, _linked = chosen(conn, person, tenant, root=root)
    if current is None or current["home"] != pinned_home.get("home") or current["device"] != pinned_home.get("device"):
        raise tasks.Conflict("The paired computer changed while personal memory sync was running. Run pc_pair again")


async def call_home(
    conn: dict[str, Any],
    op: str,
    args: dict[str, Any],
    *,
    request_id: Optional[str] = None,
    root: Optional[Path] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    charge_budget: bool = True,
    _budget_state: Optional[dict[str, bool]] = None,
    pinned_home: Optional[dict[str, Any]] = None,
    target_home: Optional[dict[str, Any]] = None,
    used_home_out: Optional[dict[str, Any]] = None,
    bot: Optional[dict[str, Any]] = None,
    stay: bool = False,
) -> dict[str, Any]:
    """짝지어진 주인의 PC 로 서명된 작업을 보낸다. 짝지어진 PC 가 없으면 `NotFound`. `bot` 은 한 연결을 나눠 쓰는 봇이 댄 자기 이름이다(D775). `stay` 는 이름을 대고 고른 컴퓨터라는 뜻이다 -
    거기서 거절당해도 새로 승인된 다른 컴퓨터로 옮기지 않는다(D870)."""
    if op not in OPS:
        raise tasks.Invalid("Unsupported PC Home operation")
    pt = await asyncio.to_thread(person_and_tenant, conn)
    if pt is None:
        raise tasks.Forbidden("Only a personal workspace connection can reach a paired computer")
    person, tenant = pt
    state = _budget_state if _budget_state is not None else {"charged": False}
    if pinned_home is not None:
        await asyncio.to_thread(_require_pinned_home, conn, person, tenant, pinned_home, root=root)
        home: Optional[dict[str, Any]] = pinned_home
    elif target_home is not None:
        home = target_home
    else:
        home = await resolve_live_home(
            conn, root=root, transport=transport, charge_budget=charge_budget, _budget_state=state,
        )
    if home is None:
        raise tasks.NotFound(NOT_PAIRED)
    _base, priv, caller = await asyncio.to_thread(_load_signing_context, conn, person, root=root)
    if bot is not None:
        caller = {**caller, "bot": bot}
    if pinned_home is not None:
        await asyncio.to_thread(_require_pinned_home, conn, person, tenant, pinned_home, root=root)
    if charge_budget and not state.get("charged"):
        _reserve_budget(person)
        state["charged"] = True
    status, result = await _send_signed(
        priv, home["home"], home["device"], person, tenant, caller, op, args,
        request_id=request_id, transport=transport, charge_budget=False,
    )
    if pinned_home is None and not stay and status in (401, 403) and await asyncio.to_thread(_pending_candidates, person, tenant, root=root):
        promoted = await resolve_live_home(
            conn, root=root, transport=transport, promote_pending=True, charge_budget=False, _budget_state=state,
        )
        if promoted is not None and promoted["home"] != home["home"]:
            home = promoted
            status, result = await _send_signed(
                priv, promoted["home"], promoted["device"], person, tenant, caller, op, args,
                request_id=request_id, transport=transport, charge_budget=False,
            )
    # 이름표는 답이 아니라 컴퓨터의 것이다(D870) - 여기서 떼어 부른 쪽에는 `used_home_out` 으로 준다
    said = pc_home_links.about(result.pop("computer", None)) if status == 200 and result is not None else {}
    if used_home_out is not None:
        used_home_out.clear()
        used_home_out.update({**home, **said})
    if status == 504:
        raise HomeTimeout("Your owner's computer timed out before answering. Check the outcome before retrying a write")
    if status == 502 and (result or {}).get("detail") == "invalid_engine_response":
        # PC 는 붙어 있다 - 제 기록을 잠깐 읽지 못한 PC 의 503 을 릴레이가 이렇게 옮긴다(`engine_mcp`)
        raise RemoteExecutionUnavailable("Your owner's computer is busy or could not read its records. Try again in a moment")
    if status in (401, 403):
        raise LinkRefused(LINK_REFUSED)
    if status in (404, 503):                                                    # 릴레이의 503 은 그 PC 가 지금 붙어 있지 않다는 말이다
        raise HomeOffline("Your owner's computer is offline in Nabla Connect. Start Nabla on that computer and try again")
    if status == 429:
        raise tasks.TooManyRequests("Your owner's computer is busy handling other remote requests. Try again shortly")
    if status != 200 or result is None:
        raise HomeUnavailable("Your owner's computer could not be reached over Nabla Connect")
    await asyncio.to_thread(_learn, home, said, root=root)
    if result.get("ok") is False:
        _raise_remote_error(result)
    return result


def call_home_sync(
    conn: dict[str, Any],
    op: str,
    args: dict[str, Any],
    *,
    request_id: Optional[str] = None,
    root: Optional[Path] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> dict[str, Any]:
    return asyncio.run(call_home(conn, op, args, request_id=request_id, root=root, transport=transport))


_POSIX_GLUED_ROOTS = (
    r"Users|home|etc|root|var|opt|srv|tmp|private|mnt|proc|sys|usr|bin|sbin|lib|dev|run|boot|media"
    r"|Library|Volumes|Applications|System|data|workspace|app|proj"
)
_RE_POSIX_PATH = re.compile(
    r"(?:"
    r"(?<![\w/-])/(?!/)\w[\w.-]*/[\w.-]+"
    rf"|(?<=[^\x00-\x7f])/(?!/)(?:(?i:(?:{_POSIX_GLUED_ROOTS}))/[\w.-]+|(?:[\w.-]+/)+(?:\.[\w-]{{2,}}|[\w.-]+\.(?:{redact._URL_FILE_EXTS})|(?:{redact._URL_SECRET_FILENAMES}))(?![A-Za-z0-9_]))"
    r")"
)
_RE_PLAIN_HTTP_URL = re.compile(
    r"(?i)(?<![A-Za-z0-9])https?://(?:\[[0-9a-f:]+\]|[\w.-]+)(?::\d{1,5})?(?:[/?#][\w.~:/?#@$&+%=-]*)?"
)
_RE_PLAIN_SCHEMELESS_URL = re.compile(
    r"(?i)(?<![A-Za-z0-9/@._\\-])[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z]{2,24})+(?::\d{1,5})?/(?:[\w.~:/?#@$&+%=-]*)"
)
_RE_PLAIN_RELATIVE_NAV = re.compile(r"(?:[?&][A-Za-z0-9_.-]+=/|(?<![A-Za-z0-9_/-])#/)[\w.~:/?#@$&+%=-]+")


def looks_sensitive(text: str) -> bool:
    """기억 동기화 DLP 거름망 — 토큰 · 개인키 · 자격증명 · 웹훅 · 절대 경로 꼴이 섞인 글은 자동 동기화로 옮기지 않는다."""
    if not text:
        return False
    if any(rx.search(text) for rx in (
        redact._RE_BEARER, redact._RE_KV_SECRET, redact._RE_CLI_SECRET, redact._RE_NCK, redact._RE_NIV,
        redact._RE_NOSTR, redact._RE_TOKEN_PREFIX, redact._RE_EXTRA_TOKENS, redact._RE_PEM,
    )) or redact.carries_url_cred(text) or redact.carries_local_path(text):
        return True
    without_plain_urls = _RE_PLAIN_HTTP_URL.sub(" ", text)
    without_plain_urls = _RE_PLAIN_SCHEMELESS_URL.sub(" ", without_plain_urls)
    without_plain_urls = _RE_PLAIN_RELATIVE_NAV.sub(" ", without_plain_urls)
    return bool(_RE_POSIX_PATH.search(without_plain_urls))


def entry_looks_sensitive(content: str, tags: list[str]) -> bool:
    return looks_sensitive(content) or any(looks_sensitive(t) for t in tags if isinstance(t, str))


def _sync_entry_looks_sensitive(content: str, raw_tags: list[str], tags: list[str]) -> bool:
    """`content` 는 한 번만, 원본·정규화 태그 합집합도 중복 없이 한 번씩만 DLP 검사한다."""
    if looks_sensitive(content):
        return True
    seen: set[str] = set()
    for tag in (*raw_tags, *tags):
        if isinstance(tag, str) and tag not in seen:
            seen.add(tag)
            if looks_sensitive(tag):
                return True
    return False


def normalize_sync_tags(raw_tags: Any) -> list[str]:
    from backend.memory.models import MemoryInvalid, TAGS_MAX, check_tags

    if not isinstance(raw_tags, list):
        return []
    out: list[str] = []
    for item in raw_tags:
        if not isinstance(item, str):
            continue
        try:
            cleaned = check_tags([item])
        except MemoryInvalid:
            continue
        for t in cleaned:
            if t not in out:
                out.append(t)
        if len(out) >= TAGS_MAX:
            break
    return out[:TAGS_MAX]


def entry_revision(content: str, kind: str, tags: list[str]) -> str:
    from backend.memory.models import BODY_MAX

    norm_body = content.strip().replace("\x00", "")[:BODY_MAX]
    norm_tags = normalize_sync_tags(tags)
    payload = encode_json({"body": norm_body, "kind": kind, "tags": norm_tags})
    return hashlib.sha256(payload).hexdigest()[:16]


def write_sync_candidate_checked(
    store: Any,
    caller: Any,
    *,
    body: str,
    kind: str,
    tags: list[str],
    request_id: str,
    expected_rev: str,
    before_write: Optional[Callable[[], None]] = None,
) -> dict[str, Any]:
    """후보(`inferred`) 기억을 확정본 병합·유사 병합 없이 저장하고, 과거 멱등 키 재사용으로 다른 판의 행이 반환되면 새 행으로 다시 쓴다."""
    from backend.memory.models import BODY_MAX, MemoryDenied, MemoryInvalid, MemoryNotFound, write_request

    clean_body = body.strip().replace("\x00", "")[:BODY_MAX]
    clean_tags = normalize_sync_tags(tags)
    if before_write is not None:
        before_write()
    out = store.write(
        caller,
        write_request({
            "body": clean_body,
            "scope": "personal",
            "kind": kind,
            "tags": clean_tags,
            "request_id": request_id,
        }),
        merge_confirmed=False,
        exact_match_only=True,
    )
    out_id = out.get("id")
    live_matches = False
    if isinstance(out_id, str) and out_id:
        try:
            live_doc = store.read(caller, out_id, scopes=("personal",))
            if isinstance(live_doc, dict) and live_doc.get("status") != "retired":
                l_body = str(live_doc.get("body") or live_doc.get("content") or "").strip()
                l_tags = normalize_sync_tags(live_doc.get("tags") or [])
                l_kind = live_doc.get("kind") if live_doc.get("kind") in ("semantic", "episodic") else "semantic"
                if l_body and entry_revision(l_body, l_kind, l_tags) == expected_rev and live_doc.get("status") != "confirmed":
                    live_matches = True
        except (MemoryNotFound, MemoryDenied, MemoryInvalid):
            live_matches = False
    if not live_matches:
        if before_write is not None:
            before_write()
        out = store.write(
            caller,
            write_request({
                "body": clean_body,
                "scope": "personal",
                "kind": kind,
                "tags": clean_tags,
            }),
            merge_confirmed=False,
            exact_match_only=True,
        )
    return out


def list_roster_checked() -> list[dict[str, Any]]:
    """로스터 · 상태 · 계정 폴더를 파일당 한 번씩 읽어 일시적인 파일 잠금(`PermissionError` 등)을 `HomeUnavailable`(503)로 전파한다."""
    from backend import roster

    try:
        with roster.strict_io():
            return roster.list_agents()
    except OSError as exc:
        raise HomeUnavailable("Nabla could not read its agent roster. Try again in a moment") from exc


def map_memory_error(exc: Exception) -> tasks.TaskError:
    from backend.memory.models import (
        MemoryConflict,
        MemoryDenied,
        MemoryInvalid,
        MemoryNotFound,
        MemoryQuotaExceeded,
        MemoryUnavailable,
        ScopeNotEnabled,
        TierOff,
    )

    if isinstance(exc, MemoryUnavailable):
        return HomeUnavailable(str(exc))
    if isinstance(exc, MemoryQuotaExceeded):
        return tasks.TooManyRequests(str(exc))
    if isinstance(exc, (MemoryDenied, TierOff, ScopeNotEnabled)):
        return tasks.Forbidden(str(exc))
    if isinstance(exc, MemoryNotFound):
        return tasks.NotFound(str(exc))
    if isinstance(exc, MemoryConflict):
        return tasks.Conflict(str(exc))
    if isinstance(exc, MemoryInvalid):
        return tasks.Invalid(str(exc))
    return HomeUnavailable("Personal memory could not be accessed right now")


def _parse_lineage_bucket(bucket: Any) -> tuple[dict[str, dict[str, Any]], dict[str, str], dict[str, str]]:
    if not isinstance(bucket, dict):
        return {}, {}, {}
    links_src = (
        bucket.get("links")
        if isinstance(bucket.get("links"), dict) and ("diverged_pc" in bucket or "diverged_gw" in bucket or "links" in bucket)
        else bucket
    )
    links: dict[str, dict[str, Any]] = {}
    if isinstance(links_src, dict):
        for pc_id, rec in links_src.items():
            if (
                isinstance(pc_id, str)
                and isinstance(rec, dict)
                and isinstance(rec.get("gw_id"), str)
                and isinstance(rec.get("rev"), str)
            ):
                entry_rec: dict[str, Any] = {"gw_id": rec["gw_id"], "rev": rec["rev"]}
                if isinstance(rec.get("pc_ver"), int) and rec["pc_ver"] > 0:
                    entry_rec["pc_ver"] = rec["pc_ver"]
                links[pc_id] = entry_rec
    div_pc = {
        k: v for k, v in (bucket.get("diverged_pc") or {}).items()
        if isinstance(k, str) and isinstance(v, str)
    } if isinstance(bucket.get("diverged_pc"), dict) else {}
    div_gw = {
        k: v for k, v in (bucket.get("diverged_gw") or {}).items()
        if isinstance(k, str) and isinstance(v, str)
    } if isinstance(bucket.get("diverged_gw"), dict) else {}
    return links, div_pc, div_gw


def _load_memory_lineage(
    person: str, device_id: str, *, root: Optional[Path] = None,
) -> tuple[dict[str, dict[str, str]], dict[str, str], dict[str, str]]:
    if not tasks.valid_connection_id(person) or not device_id:
        return {}, {}, {}
    path = _path_only(root) / "memory-links" / f"{person}.json"
    try:
        raw_text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, {}, {}
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not read its memory sync records. Try again in a moment") from exc
    try:
        raw = json.loads(raw_text)
    except ValueError as exc:
        raise HomeRecordsUnavailable("Nabla could not read its memory sync records. Try again in a moment") from exc
    if not isinstance(raw, dict):
        return {}, {}, {}
    devices = raw.get("devices")
    if isinstance(devices, dict):
        return _parse_lineage_bucket(devices.get(device_id))
    if raw.get("device") == device_id:
        return _parse_lineage_bucket(raw)
    return {}, {}, {}


def _save_memory_lineage(
    person: str,
    device_id: str,
    links: dict[str, dict[str, str]],
    diverged_pc: dict[str, str],
    diverged_gw: dict[str, str],
    *,
    expected_home: Optional[str] = None,
    tenant: Optional[str] = None,
    root: Optional[Path] = None,
) -> None:
    if not tasks.valid_connection_id(person) or not device_id:
        return
    try:
        base = _dir(root)
        with filelock.exclusive(base / "lock", timeout=5):
            if expected_home is not None and tenant is not None:                  # 기록은 컴퓨터마다의 것이다 - 앱이 그새 다른 컴퓨터로 갔어도 이미 옮긴 것은 이 컴퓨터의 몫으로 남긴다
                if not any(row["home"] == expected_home and row["device"] == device_id for row in computers(person, tenant, root=root)):
                    raise tasks.Conflict("The paired computer changed while personal memory sync was running. Run pc_pair again")
            path = _memory_links_dir(base) / f"{person}.json"
            devices: dict[str, Any] = {}
            try:
                raw_existing = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                raw_existing = None
            except OSError as exc:
                raise HomeRecordsUnavailable("Nabla could not read its memory sync records. Try again in a moment") from exc
            if raw_existing is not None:
                try:
                    existing = json.loads(raw_existing)
                except ValueError as exc:
                    raise HomeRecordsUnavailable("Nabla could not read its memory sync records. Try again in a moment") from exc
                if not isinstance(existing, dict):
                    raise HomeRecordsUnavailable("Nabla could not read its memory sync records. Try again in a moment")
                if isinstance(existing.get("devices"), dict):
                    devices = dict(existing["devices"])
                elif isinstance(existing.get("device"), str) and existing["device"]:
                    old_links, old_dpc, old_dgw = _parse_lineage_bucket(existing)
                    devices[existing["device"]] = {"links": old_links, "diverged_pc": old_dpc, "diverged_gw": old_dgw}
            devices[device_id] = {"links": links, "diverged_pc": diverged_pc, "diverged_gw": diverged_gw}
            atomic_io.write_json(path, {"devices": devices}, mode=0o600)
    except (HomeRecordsUnavailable, tasks.Conflict):
        raise
    except TimeoutError:
        raise HomeRecordsUnavailable("Nabla is busy updating its memory sync records. Try again in a moment") from None
    except OSError as exc:
        raise HomeRecordsUnavailable("Nabla could not save its memory sync records. Try again in a moment") from exc


def _take_next_memory_batch(
    rows: list[dict[str, Any]],
    start_idx: int,
    claimed_pc_ids: list[str],
) -> tuple[list[dict[str, Any]], int]:
    """현재 `claimed_pc_ids` 크기를 반영해 직렬화 본문이 `MEMORY_IMPORT_BATCH_MAX_BYTES`(96,000 바이트)를 넘지 않는 다음 배치를 뽑는다."""
    current: list[dict[str, Any]] = []
    idx = start_idx
    n = len(rows)
    while idx < n:
        row = rows[idx]
        if len(encode_json({"entries": [row], "claimed_pc_ids": claimed_pc_ids})) > MEMORY_IMPORT_BATCH_MAX_BYTES:
            idx += 1
            continue
        candidate = current + [row]
        if current and len(encode_json({"entries": candidate, "claimed_pc_ids": claimed_pc_ids})) > MEMORY_IMPORT_BATCH_MAX_BYTES:
            break
        current = candidate
        idx += 1
    return current, idx


async def sync_personal_memory(
    conn: dict[str, Any],
    *,
    root: Optional[Path] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    charge_budget: bool = True,
    _budget_state: Optional[dict[str, bool]] = None,
    pinned_home: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """짝지어진 PC 의 개인 기억과 이 게이트웨이 구역(`tenant:<id>`)의 개인 기억을 양방향 DLP 검문 및 계보 연결로 동기화한다."""
    from backend import connection_capabilities
    from backend.memory.models import (
        BODY_MAX,
        Caller,
        MemoryConflict,
        MemoryDenied,
        MemoryInvalid,
        MemoryNotFound,
        MemoryRequestError,
        SearchQuery,
        write_request,
    )
    from backend.memory.store import default_store

    def _prepare_workspace() -> tuple[str, str, str, Any, Caller]:
        pt = person_and_tenant(conn)
        if pt is None:
            raise tasks.Forbidden("Only a personal workspace connection can sync memory")
        p_id, t_id = pt
        base_conn, base_unreadable = tasks.get_connection_checked(p_id)
        if base_unreadable:
            raise HomeRecordsUnavailable("Nabla could not read its workspace connection records. Try again in a moment")
        if base_conn is None:
            raise tasks.NotFound("Workspace connection not found")
        every_conns, unreadable_conns = tasks.list_connections_checked()
        if unreadable_conns:
            raise HomeUnavailable("Nabla could not read its workspace connections. Try again in a moment")
        if any(
            c.get("kind") == "personal"
            and not c.get("revoked_at")
            and not c.get("seat_of")
            and c.get("tenant") == t_id
            and c.get("id") != p_id
            for c in every_conns
        ):
            raise tasks.Conflict(
                "Personal memory sync with a personal computer is available only for a single-person workspace, not a shared tenant"
            )
        mem_owner = tasks.connection_memory_owner(base_conn)
        mem_store = default_store()
        h_caller = Caller(kind="agent", owner_id=mem_owner, agent_id=p_id, connection=p_id, session_id=f"pc-sync:{p_id}")
        return p_id, t_id, mem_owner, mem_store, h_caller

    person, tenant, owner, store, host_caller = await asyncio.to_thread(_prepare_workspace)
    state = _budget_state if _budget_state is not None else {"charged": False}
    home: Optional[dict[str, Any]] = None
    device_id = ""

    def _load_gateway_snapshot() -> tuple[
        dict[str, dict[str, str]],
        dict[str, str],
        dict[str, str],
        list[dict[str, Any]],
        dict[str, dict[str, Any]],
    ]:
        lnks, d_pc, d_gw = _load_memory_lineage(person, device_id, root=root)
        rows_acc: list[dict[str, Any]] = []
        by_id: dict[str, dict[str, Any]] = {}
        gw_offset = 0
        while len(rows_acc) < MEMORY_SYNC_MAX_TOTAL:
            try:
                host_hits = store.search(
                    host_caller,
                    SearchQuery(query="", scopes=["personal"], limit=MEMORY_SYNC_LIMIT, mode="keyword"),
                    offset=gw_offset,
                )
            except MemoryRequestError as exc:
                raise map_memory_error(exc) from None
            raw_page = [
                item for item in (host_hits.get("results") or host_hits.get("entries") or [])
                if isinstance(item, dict)
            ][:MEMORY_SYNC_LIMIT]
            for item in raw_page:
                gid = str(item.get("id") or "").strip()
                if gid and gid not in by_id and len(rows_acc) < MEMORY_SYNC_MAX_TOTAL:
                    by_id[gid] = item
                    rows_acc.append(item)
            if len(raw_page) < MEMORY_SYNC_LIMIT:
                break
            gw_offset += len(raw_page)
        return lnks, d_pc, d_gw, rows_acc, by_id

    links: dict[str, dict[str, str]] = {}
    diverged_pc: dict[str, str] = {}
    diverged_gw: dict[str, str] = {}
    gw_rows: list[dict[str, Any]] = []
    gw_by_id: dict[str, dict[str, Any]] = {}
    gw_to_pc: dict[str, tuple[str, str]] = {}

    def _replace_caller_for(item: dict[str, Any]) -> Caller:
        prov = item.get("provenance") if isinstance(item.get("provenance"), dict) else {}
        orig_conn = prov.get("connection")
        if isinstance(orig_conn, str) and orig_conn and orig_conn != person and tasks.valid_connection_id(orig_conn):
            seat_doc, seat_unreadable = tasks.get_connection_checked(orig_conn)
            if seat_unreadable:
                raise HomeRecordsUnavailable("Nabla could not read its workspace connection records. Try again in a moment")
            if (
                isinstance(seat_doc, dict)
                and not seat_doc.get("revoked_at")
                and seat_doc.get("kind") == "personal"
                and seat_doc.get("tenant") == tenant
                and seat_doc.get("seat_of") == person
                and connection_capabilities.capability_on(seat_doc.get("can"), seat_doc.get("kind"), "memory_write")
            ):
                orig_agent = prov.get("agent") if isinstance(prov.get("agent"), str) and prov.get("agent") else orig_conn
                return Caller(
                    kind="agent",
                    owner_id=owner,
                    agent_id=orig_agent,
                    connection=orig_conn,
                    session_id=f"pc-sync:{person}",
                )
        return host_caller

    def _gw_entry_state(gw_id: str, *, fresh: bool = False) -> tuple[Optional[dict[str, Any]], Optional[str]]:
        item = None if fresh else gw_by_id.get(gw_id)
        if item is None:
            try:
                item = store.read(host_caller, gw_id, scopes=("personal",))
            except (MemoryNotFound, MemoryDenied, MemoryInvalid):
                return None, None
            except MemoryRequestError as exc:
                raise map_memory_error(exc) from None
            if isinstance(item, dict):
                gw_by_id[gw_id] = item
                if all(str(r.get("id") or "").strip() != gw_id for r in gw_rows):
                    gw_rows.append(item)
                else:
                    for idx_r, r in enumerate(gw_rows):
                        if str(r.get("id") or "").strip() == gw_id:
                            gw_rows[idx_r] = item
                            break
        if not isinstance(item, dict) or item.get("status") == "retired":
            return None, None
        body_txt = str(item.get("body") or item.get("content") or "").strip()
        if not body_txt:
            return None, None
        it_tags = normalize_sync_tags(item.get("tags") or [])
        it_kind = item.get("kind") if item.get("kind") in ("semantic", "episodic") else "semantic"
        return item, entry_revision(body_txt, it_kind, it_tags)

    rpc_calls = 0

    def _charge_for_sync_rpc() -> bool:
        nonlocal rpc_calls
        rpc_calls += 1
        if not charge_budget:
            return False
        if rpc_calls == 1:
            return True
        if (rpc_calls - 1) % 4 == 0:
            _reserve_budget(person)
        return False

    pc_entries: list[dict[str, Any]] = []
    seen_pc_ids: set[str] = set()
    skipped_dlp = 0
    lineage_dirty = {"dirty": False}
    lineage_saved = {"done": False}

    def _reconcile_pulled_and_prepare_push() -> tuple[int, int, list[dict[str, Any]]]:
        assert home is not None
        check_pin = lambda: _require_pinned_home(conn, person, tenant, home, root=root)
        check_pin()
        local_pulled = 0
        local_skipped = 0
        handled_gw_ids: set[str] = set()
        pending_out: list[dict[str, Any]] = []

        for row in pc_entries[:MEMORY_SYNC_MAX_TOTAL]:
            if not isinstance(row, dict):
                continue
            content = str(row.get("body") or row.get("content") or "").strip()
            source_id = str(row.get("id") or "").strip()
            if not content or not source_id:
                continue
            src_ver = max(1, int(row.get("version") or 1))
            raw_tags = [t for t in (row.get("tags") or []) if isinstance(t, str)]
            tags = normalize_sync_tags(raw_tags)
            if _sync_entry_looks_sensitive(content, raw_tags, tags):
                local_skipped += 1
                linked = links.get(source_id)
                if linked is not None:
                    handled_gw_ids.add(linked["gw_id"])
                continue
            kind = row.get("kind") if row.get("kind") in ("semantic", "episodic") else "semantic"
            pc_rev = entry_revision(content, kind, tags)
            linked = links.get(source_id)
            if linked is None and source_id in diverged_pc:
                if diverged_pc[source_id] == pc_rev:
                    continue
                diverged_pc.pop(source_id, None)
                lineage_dirty["dirty"] = True
            if linked is not None:
                linked_gw_id = linked["gw_id"]
                last_rev = linked["rev"]
                prev_pc_ver = int(linked.get("pc_ver") or 0)
                if prev_pc_ver > 0 and src_ver < prev_pc_ver:
                    handled_gw_ids.add(linked_gw_id)
                    continue
                gw_item, gw_rev = _gw_entry_state(linked_gw_id)
                if pc_rev == last_rev:
                    handled_gw_ids.add(linked_gw_id)
                    if src_ver > prev_pc_ver:
                        links[source_id] = {"gw_id": linked_gw_id, "rev": last_rev, "pc_ver": src_ver}
                        lineage_dirty["dirty"] = True
                    if gw_item is not None and gw_rev is not None and gw_rev != last_rev:
                        gw_content = str(gw_item.get("body") or gw_item.get("content") or "").strip()
                        gw_raw_tags = [t for t in (gw_item.get("tags") or []) if isinstance(t, str)]
                        gw_tags = normalize_sync_tags(gw_raw_tags)
                        gw_kind = gw_item.get("kind") if gw_item.get("kind") in ("semantic", "episodic") else "semantic"
                        if _sync_entry_looks_sensitive(gw_content, gw_raw_tags, gw_tags):
                            local_skipped += 1
                        else:
                            pending_out.append({
                                "id": linked_gw_id,
                                "source_version": max(1, int(gw_item.get("version") or 1)),
                                "replace_id": source_id,
                                "expected_version": src_ver,
                                "expected_prev_rev": last_rev,
                                "body": gw_content[:BODY_MAX],
                                "kind": gw_kind,
                                "tags": gw_tags,
                            })
                    continue
                if gw_item is not None and gw_rev == pc_rev:
                    handled_gw_ids.add(linked_gw_id)
                    links[source_id] = {"gw_id": linked_gw_id, "rev": pc_rev, "pc_ver": max(src_ver, prev_pc_ver)}
                    gw_to_pc[linked_gw_id] = (source_id, pc_rev)
                    lineage_dirty["dirty"] = True
                    continue
                if gw_item is not None and gw_rev is not None and gw_rev != last_rev and gw_rev != pc_rev:
                    # 양쪽 모두 마지막 동기화 이후 서로 다른 내용으로 수정됨 — 어느 쪽도 덮어쓰지 않고 양쪽 후보를 모두 보존한다
                    check_pin()
                    gw_to_pc.pop(linked_gw_id, None)
                    try:
                        branch_res = write_sync_candidate_checked(
                            store,
                            host_caller,
                            body=content[:BODY_MAX],
                            kind=kind,
                            tags=tags,
                            request_id=f"pc-pull-{source_id[:36]}-v{src_ver}-f{linked_gw_id[-12:]}-{pc_rev}",
                            expected_rev=pc_rev,
                            before_write=check_pin,
                        )
                    except MemoryConflict:
                        continue
                    except MemoryRequestError as exc:
                        raise map_memory_error(exc) from None
                    branch_gw_id = str(branch_res["id"])
                    handled_gw_ids.add(branch_gw_id)
                    links[source_id] = {"gw_id": branch_gw_id, "rev": pc_rev, "pc_ver": max(src_ver, prev_pc_ver)}
                    gw_to_pc[branch_gw_id] = (source_id, pc_rev)
                    lineage_dirty["dirty"] = True
                    if not branch_res.get("merged"):
                        local_pulled += 1
                    continue
                # PC 에서만 수정됨 — 연결된 게이트웨이 항목을 제자리 교체하고, 확정본이면 옛 판을 분기 기록해 역전송을 막으며 동시 수정은 양쪽 보존한다
                replaced_res: Optional[dict[str, Any]] = None
                refused_confirmed = False
                concurrent_gw_edit = False
                if gw_item is not None:
                    cur_item, cur_gw_rev = _gw_entry_state(linked_gw_id, fresh=True)
                    if cur_item is not None:
                        if cur_gw_rev == pc_rev:
                            handled_gw_ids.add(linked_gw_id)
                            links[source_id] = {"gw_id": linked_gw_id, "rev": pc_rev, "pc_ver": max(src_ver, prev_pc_ver)}
                            gw_to_pc[linked_gw_id] = (source_id, pc_rev)
                            lineage_dirty["dirty"] = True
                            continue
                        if cur_gw_rev is not None and cur_gw_rev != last_rev:
                            concurrent_gw_edit = True
                        else:
                            rep_caller = _replace_caller_for(cur_item)
                            check_pin()
                            cur_ver = int(cur_item.get("version") or 1)
                            try:
                                replaced_res = store.write(
                                    rep_caller,
                                    write_request({
                                        "operation": "replace",
                                        "id": linked_gw_id,
                                        "expected_version": cur_ver,
                                        "body": content[:BODY_MAX],
                                        "tags": tags,
                                        "request_id": f"pc-repl-{source_id[:56]}-v{cur_ver}-{pc_rev}",
                                    }),
                                )
                            except MemoryDenied:
                                replaced_res = None
                                refused_confirmed = True
                                if cur_gw_rev is not None:
                                    diverged_gw[linked_gw_id] = cur_gw_rev
                                    lineage_dirty["dirty"] = True
                            except MemoryConflict:
                                replaced_res = None
                                concurrent_gw_edit = True
                                _gw_entry_state(linked_gw_id, fresh=True)
                            except (MemoryNotFound, MemoryInvalid):
                                replaced_res = None
                            except MemoryRequestError as exc:
                                raise map_memory_error(exc) from None
                if replaced_res is None:
                    check_pin()
                    gw_to_pc.pop(linked_gw_id, None)
                    if not concurrent_gw_edit:
                        handled_gw_ids.add(linked_gw_id)
                        if refused_confirmed and gw_rev is not None and linked_gw_id not in diverged_gw:
                            diverged_gw[linked_gw_id] = gw_rev
                            lineage_dirty["dirty"] = True
                    else:
                        diverged_gw.pop(linked_gw_id, None)
                    try:
                        replaced_res = write_sync_candidate_checked(
                            store,
                            host_caller,
                            body=content[:BODY_MAX],
                            kind=kind,
                            tags=tags,
                            request_id=f"pc-pull-{source_id[:36]}-v{src_ver}-f{linked_gw_id[-12:]}-{pc_rev}",
                            expected_rev=pc_rev,
                            before_write=check_pin,
                        )
                    except MemoryConflict:
                        continue
                    except MemoryRequestError as exc:
                        raise map_memory_error(exc) from None
                new_gw_id = str(replaced_res.get("id") or linked_gw_id)
                handled_gw_ids.add(new_gw_id)
                diverged_gw.pop(new_gw_id, None)
                links[source_id] = {"gw_id": new_gw_id, "rev": pc_rev, "pc_ver": max(src_ver, prev_pc_ver)}
                gw_to_pc[new_gw_id] = (source_id, pc_rev)
                lineage_dirty["dirty"] = True
                if replaced_res.get("changed", not replaced_res.get("merged")):
                    local_pulled += 1
                continue

            # 아직 계보에 연결되지 않은 PC 항목 — 게이트웨이에 동일 판이 이미 있으면 연결만 맺고 중복 쓰기를 건너뛴다
            matched_gw_id: Optional[str] = None
            for cand in gw_rows:
                cid = str(cand.get("id") or "").strip()
                if not cid or cid in handled_gw_ids or cid in gw_to_pc or diverged_gw.get(cid) == pc_rev:
                    continue
                c_body = str(cand.get("body") or cand.get("content") or "").strip()
                c_tags = normalize_sync_tags(cand.get("tags") or [])
                c_kind = cand.get("kind") if cand.get("kind") in ("semantic", "episodic") else "semantic"
                if c_body and entry_revision(c_body, c_kind, c_tags) == pc_rev:
                    matched_gw_id = cid
                    break
            if matched_gw_id is not None:
                handled_gw_ids.add(matched_gw_id)
                links[source_id] = {"gw_id": matched_gw_id, "rev": pc_rev, "pc_ver": src_ver}
                gw_to_pc[matched_gw_id] = (source_id, pc_rev)
                lineage_dirty["dirty"] = True
                continue

            check_pin()
            try:
                res = write_sync_candidate_checked(
                    store,
                    host_caller,
                    body=content[:BODY_MAX],
                    kind=kind,
                    tags=tags,
                    request_id=f"pc-pull-{source_id[:44]}-v{src_ver}-{pc_rev}",
                    expected_rev=pc_rev,
                    before_write=check_pin,
                )
            except MemoryConflict:
                continue
            except MemoryRequestError as exc:
                raise map_memory_error(exc) from None
            written_gw_id = str(res["id"])
            handled_gw_ids.add(written_gw_id)
            diverged_gw.pop(written_gw_id, None)
            links[source_id] = {"gw_id": written_gw_id, "rev": pc_rev, "pc_ver": src_ver}
            gw_to_pc[written_gw_id] = (source_id, pc_rev)
            lineage_dirty["dirty"] = True
            if not res.get("merged"):
                local_pulled += 1

        for item in gw_rows:
            mid = str(item.get("id") or "").strip()
            if not mid or mid in handled_gw_ids:
                continue
            content = str(item.get("body") or item.get("content") or "").strip()
            if not content:
                continue
            raw_tags = [t for t in (item.get("tags") or []) if isinstance(t, str)]
            tags = normalize_sync_tags(raw_tags)
            if _sync_entry_looks_sensitive(content, raw_tags, tags):
                local_skipped += 1
                continue
            kind = item.get("kind") if item.get("kind") in ("semantic", "episodic") else "semantic"
            gw_rev = entry_revision(content, kind, tags)
            src_ver = max(1, int(item.get("version") or 1))
            prior = gw_to_pc.get(mid)
            if prior is None and mid in diverged_gw:
                if diverged_gw[mid] == gw_rev:
                    continue
                diverged_gw.pop(mid, None)
                lineage_dirty["dirty"] = True
            if prior is not None:
                prior_pc_id, last_rev = prior
                if gw_rev == last_rev:
                    continue
                pending_out.append({
                    "id": mid,
                    "source_version": src_ver,
                    "replace_id": prior_pc_id,
                    "expected_prev_rev": last_rev,
                    "body": content[:BODY_MAX],
                    "kind": kind,
                    "tags": tags,
                })
            else:
                pending_out.append({
                    "id": mid,
                    "source_version": src_ver,
                    "body": content[:BODY_MAX],
                    "kind": kind,
                    "tags": tags,
                })
        return local_pulled, local_skipped, pending_out[:MEMORY_SYNC_MAX_TOTAL]

    def _flush_partial_lineage() -> None:
        if not lineage_dirty["dirty"] or lineage_saved["done"] or home is None:
            return
        with contextlib.suppress(Exception):
            _save_memory_lineage(
                person,
                device_id,
                links,
                diverged_pc,
                diverged_gw,
                expected_home=str(home["home"]),
                tenant=tenant,
                root=root,
            )
            lineage_saved["done"] = True

    async with _person_sync_run_gate(person, root=root, timeout=45.0):
        if pinned_home is not None:
            await asyncio.to_thread(_require_pinned_home, conn, person, tenant, pinned_home, root=root)
            home = pinned_home
        else:
            home = await resolve_live_home(
                conn, root=root, transport=transport, charge_budget=charge_budget, _budget_state=state,
            )
        if home is None:
            raise tasks.NotFound(NOT_PAIRED)
        device_id = str(home["device"])
        pc_offset = 0
        while len(pc_entries) < MEMORY_SYNC_MAX_TOTAL and pc_offset < MEMORY_SYNC_MAX_TOTAL:
            exported = await call_home(
                conn,
                "memory_export",
                {"limit": MEMORY_SYNC_LIMIT, "offset": pc_offset},
                root=root,
                transport=transport,
                charge_budget=_charge_for_sync_rpc(),
                _budget_state=state,
                pinned_home=home,
            )
            skipped_dlp += int(exported.get("skipped_sensitive") or 0)
            page_entries = exported.get("entries") if isinstance(exported.get("entries"), list) else []
            for entry in page_entries:
                if not isinstance(entry, dict):
                    continue
                eid = str(entry.get("id") or "").strip()
                if eid and eid not in seen_pc_ids and len(pc_entries) < MEMORY_SYNC_MAX_TOTAL:
                    seen_pc_ids.add(eid)
                    pc_entries.append(entry)
            if not exported.get("has_more"):
                break
            pc_offset += MEMORY_SYNC_LIMIT

        async with _person_sync_gate(person, root=root, timeout=30.0):
            try:
                await _run_thread_uninterruptible(_require_pinned_home, conn, person, tenant, home, root=root)
                links, diverged_pc, diverged_gw, gw_rows, gw_by_id = await _run_thread_uninterruptible(_load_gateway_snapshot)
                gw_to_pc = {
                    rec["gw_id"]: (pc_id, rec["rev"])
                    for pc_id, rec in links.items()
                }
                pulled, extra_skipped, out_rows = await _run_thread_uninterruptible(_reconcile_pulled_and_prepare_push)
                skipped_dlp += extra_skipped

                pushed = 0
                if out_rows:
                    sync_id = secrets.token_hex(8)
                    claimed_pc_ids = sorted(pid for pid in links if pid in seen_pc_ids)

                    def _apply_import_mappings(imp_res: dict[str, Any]) -> None:
                        for mapping in imp_res.get("mappings") or []:
                            if (
                                isinstance(mapping, dict)
                                and isinstance(mapping.get("pc_id"), str)
                                and isinstance(mapping.get("gw_id"), str)
                                and isinstance(mapping.get("rev"), str)
                            ):
                                m_pc = mapping["pc_id"]
                                m_gw = mapping["gw_id"]
                                m_rev = mapping["rev"]
                                m_pc_ver = int(mapping.get("pc_ver") or 0)
                                sup_pc = mapping.get("superseded_pc_id")
                                sup_rev = mapping.get("superseded_pc_rev")
                                conc_pc = mapping.get("concurrent_pc_id")
                                if isinstance(sup_pc, str) and isinstance(sup_rev, str) and sup_pc != m_pc:
                                    diverged_pc[sup_pc] = sup_rev
                                    lineage_dirty["dirty"] = True
                                for stale_pc in [k for k, v in links.items() if v.get("gw_id") == m_gw and k != m_pc]:
                                    old_rec = links.pop(stale_pc, None)
                                    lineage_dirty["dirty"] = True
                                    if stale_pc == conc_pc:
                                        diverged_pc.pop(stale_pc, None)
                                    elif isinstance(old_rec, dict) and isinstance(old_rec.get("rev"), str) and stale_pc not in diverged_pc:
                                        diverged_pc[stale_pc] = old_rec["rev"]
                                existing_link = links.get(m_pc)
                                if (
                                    isinstance(existing_link, dict)
                                    and existing_link.get("gw_id") != m_gw
                                    and _gw_entry_state(str(existing_link.get("gw_id") or ""))[1] == m_rev
                                ):
                                    continue
                                diverged_pc.pop(m_pc, None)
                                diverged_gw.pop(m_gw, None)
                                prev_v = int((existing_link or {}).get("pc_ver") or 0) if isinstance(existing_link, dict) else 0
                                new_rec: dict[str, Any] = {"gw_id": m_gw, "rev": m_rev}
                                if max(m_pc_ver, prev_v) > 0:
                                    new_rec["pc_ver"] = max(m_pc_ver, prev_v)
                                links[m_pc] = new_rec
                                lineage_dirty["dirty"] = True
                                seen_pc_ids.add(m_pc)
                                if m_pc not in claimed_pc_ids and len(claimed_pc_ids) < MEMORY_SYNC_MAX_TOTAL * 2:
                                    claimed_pc_ids.append(m_pc)

                    cursor_idx = 0
                    batch_seq = 0
                    while cursor_idx < len(out_rows):
                        batch, next_idx = _take_next_memory_batch(out_rows, cursor_idx, claimed_pc_ids)
                        cursor_idx = next_idx
                        if not batch:
                            break
                        imp = await call_home(
                            conn,
                            "memory_import",
                            {"entries": batch, "claimed_pc_ids": claimed_pc_ids},
                            request_id=f"sync-{sync_id}-{batch_seq}",
                            root=root,
                            transport=transport,
                            charge_budget=_charge_for_sync_rpc(),
                            _budget_state=state,
                            pinned_home=home,
                        )
                        batch_seq += 1
                        pushed += int(imp.get("imported") or 0)
                        await _run_thread_uninterruptible(_apply_import_mappings, imp)

                def _finalize_lineage() -> None:
                    assert home is not None
                    if len(pc_entries) < MEMORY_SYNC_MAX_TOTAL:
                        for dead_pc in [
                            pid for pid, rec in list(links.items())
                            if pid not in seen_pc_ids and _gw_entry_state(str(rec.get("gw_id") or ""))[0] is None
                        ]:
                            links.pop(dead_pc, None)
                    while len(links) > MEMORY_SYNC_MAX_TOTAL * 4:
                        victim = next((pid for pid in links if pid not in seen_pc_ids), next(iter(links)))
                        links.pop(victim, None)
                    while len(diverged_pc) > MEMORY_SYNC_MAX_TOTAL * 4:
                        diverged_pc.pop(next(iter(diverged_pc)), None)
                    while len(diverged_gw) > MEMORY_SYNC_MAX_TOTAL * 4:
                        diverged_gw.pop(next(iter(diverged_gw)), None)
                    _save_memory_lineage(
                        person,
                        device_id,
                        links,
                        diverged_pc,
                        diverged_gw,
                        expected_home=str(home["home"]),
                        tenant=tenant,
                        root=root,
                    )
                    lineage_saved["done"] = True

                await _run_thread_uninterruptible(_finalize_lineage)
            finally:
                if lineage_dirty["dirty"] and not lineage_saved["done"]:
                    await _run_thread_uninterruptible(_flush_partial_lineage)
    return {"pulled_from_pc": pulled, "pushed_to_pc": pushed, "skipped_sensitive": skipped_dlp}
