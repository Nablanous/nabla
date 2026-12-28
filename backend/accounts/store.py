"""로컬 계정 manifest 저장. 기존 로스터는 읽기 호환으로 보존한다."""
from __future__ import annotations

import copy
import functools
import hashlib
import hmac
import json
import math
import ntpath
import os
import re
import secrets
import stat
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock

from backend import read_scope, repository_edit, safepath, storage

ENV_NAMES = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "kimi": "KIMI_CODE_HOME"}
#: 계정 폴더 안 자격 파일(폴더 기준 상대 경로)과 CLI 의 기본 폴더 이름(홈 기준). Kimi 는 D721 에서 들어왔다
CREDENTIAL_FILES = {"claude": ".credentials.json", "codex": "auth.json", "kimi": "credentials/kimi-code.json"}
DEFAULT_FOLDERS = {"claude": ".claude", "codex": ".codex", "kimi": ".kimi-code"}
#: Agent Hub 가 계정 화면(Add account · Change folder)을 내거는 벤더 - 프런트 `connectModel.ACCOUNT_HARNESSES` 와 같은 목록이다(D721).
ADVERTISED = ("claude", "codex", "kimi")
_SUPPORTED = "Accounts support Claude Code, Codex and Kimi Code"
DUPLICATE_ACCOUNT_MSG = "This account is already connected."
UNVERIFIED_ACCOUNT_MSG = "Could not check this sign-in. Try again."
_ISOLATED_PREFIX = {"claude": "claude", "codex": "codex", "kimi": "kimi-code-home"}
_PROFILE_MAX_BYTES = 16 * 1024 * 1024
_LOCK = RLock()
# 화면의 캐시 읽기가 느린 CLI 신원 재검증 잠금을 기다리지 않게 한다.
_RECENT_LOCK = RLock()
_RECENT_DUPLICATES: dict[str, tuple[float, dict]] = {}
_RECENT_DUPLICATE_TTL = 60.0
# 디스크 쓰기가 실패해도 확정 차단은 영수증 TTL 과 독립적으로 유지한다.
_REJECTED_FALLBACK: dict[tuple[str, str], dict] = {}
_DEFAULT_CONFIG_SENTINEL = "<default>"


class AccountError(ValueError):
    """쓸 수 없는 계정 등록. 까닭 한 줄(`detail`)은 화면에 그대로 낸다."""

    def __init__(self, message: str):
        super().__init__(message)
        self.detail = message


class DuplicateAccountError(AccountError):
    """같은 제공자의 이미 연결된 계정(동일 이메일 · 신원)을 중복 추가하려 할 때 낸다."""

    def __init__(self, existing_id: str, existing_name: str, message: str = DUPLICATE_ACCOUNT_MSG):
        super().__init__(message)
        self.existing_id = existing_id
        self.existing_name = existing_name


class AccountVerificationError(AccountError):
    """대상 또는 활성 피어의 신원을 확인할 수 없거나 비교 가능한 공통 열쇠가 없어 고유성을 확정할 수 없을 때 낸다."""

    def __init__(self, message: str = UNVERIFIED_ACCOUNT_MSG):
        super().__init__(message)


def directory():
    return storage.root() / "config" / "agent-accounts"


def path(agent_id):
    from backend import roster
    if not isinstance(agent_id, str) or not roster._ID_RE.fullmatch(agent_id):
        return None
    return safepath.child(directory(), agent_id, ".json")


def get(agent_id):
    p = path(agent_id)
    try:
        doc = json.loads(p.read_text(encoding="utf-8")) if p else None
        return doc if isinstance(doc, dict) and doc.get("id") == agent_id and isinstance(doc.get("account"), dict) else None
    except (OSError, ValueError):
        return None


def declaration(agent_id):
    """`config/agent-accounts/<id>.json` 에 사람이 적은 과금 선언을 담은 문서(`billing` 칸) — 없거나 읽을 수 없으면 None. 계정 manifest 의 꼴 검사(`get`)와 따로 읽는다:
    선언만 있는 파일도 있다(Nebula N1 design §6.2). 자격은 이 파일에 없다."""
    p = path(agent_id)
    try:
        doc = json.loads(p.read_text(encoding="utf-8")) if p else None
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc.get("billing") in ("subscription", "metered", "local") else None


@repository_edit.serialized
def declare_billing(agent_id, billing):
    """과금 선언을 쓴다(`None` 이면 지운다) — 파일이 있으면 그 문서에 `billing` 칸만 더하고 없으면 선언만 든 문서를 만든다. 브라우저 세션이 누른 쓰기만 부른다."""
    if billing is not None and billing not in ("subscription", "metered", "local"):
        raise ValueError("billing must be subscription, metered or local")
    p = path(agent_id)
    if p is None:
        raise ValueError("Invalid agent id")
    with _LOCK:
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            doc = doc if isinstance(doc, dict) else {}
        except (OSError, ValueError):
            doc = {}
        if billing is None:
            doc.pop("billing", None)
            if set(doc) <= {"id"}:
                from backend import atomic_io
                atomic_io.unlink(p, missing_ok=True)
                return
        else:
            doc.update(id=agent_id, billing=billing)
        from backend import atomic_io
        atomic_io.write_json(p, doc)


def list_accounts():
    return [doc for p in sorted(directory().glob("*.json")) if (doc := get(p.stem))]


def vendor_of(doc):
    from backend import usage
    return usage._provider_id(doc, usage._catalog())


NETWORK_PATH = ("Account config directory must be an absolute local directory "
                "(a network drive, or a link to a network share, is not supported)")
_DRIVE_REMOTE = 4            # GetDriveTypeW 의 DRIVE_REMOTE
_MAX_LINK_DEPTH = 8


def _drive_is_remote(path):
    """드라이브 글자 경로가 네트워크 드라이브(매핑된 SMB 등) 위인가. `GetDriveTypeW` 는 서버에 닿지 않고 이 PC 의 드라이브 매핑만 읽는다. Windows 가 아니면 거짓이다.
    테스트의 봉인 지점이다 - 원격 드라이브를 모의한다."""
    if os.name != "nt":
        return False
    drive = ntpath.splitdrive(str(path))[0]
    if len(drive) != 2 or drive[1] != ":":
        return False
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == _DRIVE_REMOTE
    except (AttributeError, OSError, ValueError):
        return False


def _link_target(path):
    """`path` 자신이 링크(심볼릭 링크 · junction)면 그 **원본 대상 문자열**, 아니면 None. 대상을 따라가지 않는다 - `lstat` 과 `readlink` 만 읽는다.
    클라우드 폴더 같은 링크 아닌 reparse point 는 `readlink` 가 거절하므로 None 이다. 테스트의 봉인 지점이다 - 원격으로 가는 링크를 모의한다."""
    try:
        info = os.lstat(path)
        if not (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return None
        return os.readlink(path)
    except (OSError, ValueError, NotImplementedError):
        return None


def _plain_target(target):
    r"""`readlink` 가 주는 확장 접두사(`\\?\` · `\??\`)를 벗긴 일반 표기 - `\\?\UNC\서버\공유` 는 `\\서버\공유`, `\\?\C:\x` 는 `C:\x`."""
    for prefix in ("\\\\?\\", "\\??\\"):
        if target.startswith(prefix):
            rest = target[len(prefix):]
            return "\\\\" + rest[4:] if rest[:4].upper() == "UNC\\" else rest
    return target


def leads_to_network(path, _depth=0):
    """로컬 표기의 경로가 원격 대상으로 이어지는가 - 네트워크 드라이브 위의 경로이거나 길 위의 링크(junction · symlink)가 원격 공유를 가리킨다.

    **원격 서버에 닿지 않고** 판정한다: 드라이브 종류와 링크의 원본 대상 문자열만 읽는다(`GetDriveTypeW` · `lstat` · `readlink`) - `resolve` · `exists` 는 링크를
    따라가 서버로 인증을 내보낼 수 있어 그 호출보다 먼저 이 판정을 한다. 링크의 대상도 같은 규칙으로 따라간다(깊이 상한 - 너무 깊거나 도는 링크는 믿지 않는다).

    **루트에서 아래로** 한 구성요소씩 본다. `lstat(경로)` 는 마지막 구성요소만 안 따라가고 **중간 디렉터리 링크는 따라가므로**, 끝에서부터(자식 먼저) 재면 부모가 원격 링크일 때
    그 링크를 찾아 거절하기 전에 자식에 대한 `lstat` 이 이미 공유에 닿는다. 그래서 어떤 구성요소든 그 위의 구성요소가 모두 로컬로 확인된 뒤에만 `lstat` 한다 - 위가 링크였다면
    그 대상을 (같은 규칙으로, 루트부터) 먼저 확인한 뒤에야 남은 하위 경로로 내려간다."""
    from backend import usage
    if _depth > _MAX_LINK_DEPTH:
        return True
    raw = str(path)
    if usage._blocked_network_path(raw) or _drive_is_remote(raw):
        return True
    here = Path(raw)
    for part in reversed((here, *here.parents)):
        target = _link_target(part)
        if target is None:
            continue
        plain = _plain_target(target)
        if not ntpath.isabs(plain) and not os.path.isabs(plain):
            plain = os.path.join(part.parent, plain)           # 상대 대상은 링크 옆에서 읽는다
        if leads_to_network(plain, _depth + 1):
            return True
    return False


def _config_folder(config: str) -> str:
    """사용자가 고른 절대 폴더만 정규화한다. 별칭과 로컬 링크는 계정에 남기고, 링크를 따라가기 전에 원격 여부를 잰다."""
    from backend import usage

    if (not usage._clean_text(config, 1024) or not Path(config).is_absolute()
            or usage._blocked_network_path(config) or ".." in config.replace("\\", "/").split("/")):
        raise AccountError("Account config directory must be an absolute local directory")
    path = os.path.normpath(config)
    if not path.startswith(Path(config).anchor) or (os.name == "nt" and ":" in os.path.splitdrive(path)[1]):
        raise AccountError("Account config directory must be an absolute local directory")
    return path


def validate(account):
    from backend import hostpath, usage
    if not isinstance(account, dict) or set(account) != {"vendor", "label", "config_dir", "credentials_ref"}:
        raise AccountError("Account requires vendor, label, config_dir and credentials_ref")
    vendor = account.get("vendor")
    if not isinstance(vendor, str) or vendor not in ENV_NAMES:
        raise AccountError(_SUPPORTED)
    label, config = account.get("label"), account.get("config_dir")
    if not usage._clean_text(label, 80):
        raise AccountError("Account label must be 1-80 characters")
    folder = _config_folder(config)
    if leads_to_network(folder):                  # `resolve` 가 링크를 따라가기 전에 - 원격 서버에 인증이 나가지 않게
        raise AccountError(NETWORK_PATH)
    from backend.executor.adapters.isolation import cli_home_path
    isolated = cli_home_path()
    if leads_to_network(isolated):
        raise AccountError(NETWORK_PATH)
    try:
        if hostpath._is_link(isolated):
            raise OSError("Private storage cannot be a link or junction")
    except FileNotFoundError:
        pass
    isolated = isolated.resolve()
    resolved = Path(folder).resolve()
    if usage._blocked_network_path(str(resolved)) or _drive_is_remote(str(resolved)):
        raise AccountError(NETWORK_PATH)          # 해석된 경로에도 같은 로컬 경계를 건다
    if resolved.is_relative_to(isolated):
        raise AccountError("Choose the native account directory, outside Nabla's isolated homes")
    expected = credential_ref(vendor, config)
    if account.get("credentials_ref") != expected:
        raise AccountError("Credential reference must point to the account's native credential file")
    return dict(account)


def effective(doc, vendor=None):
    """옛 등록을 새 계정 뷰로 이행한다. ID·필드·파일은 다시 쓰지 않는다."""
    if doc.get("account") is not None:
        account = validate(doc["account"])
        if vendor and account["vendor"] != vendor:
            raise AccountError("Account type does not match the selected agent")
        return account
    vendor = vendor or vendor_of(doc)
    if not isinstance(vendor, str) or vendor not in ENV_NAMES or (doc.get("engine") or {}).get("wsl_distro"):
        return None
    name = ENV_NAMES[vendor]
    config = ((doc.get("engine") or {}).get("env") or {}).get(name)
    config = config or os.environ.get(name) or str(default_folder(vendor))
    return validate({"vendor": vendor, "label": str(doc.get("name") or doc.get("id") or vendor)[:80],
                     "config_dir": config, "credentials_ref": credential_ref(vendor, config)})


def credential_ref(vendor, config):
    """계정 폴더의 자격 파일 경로(`credentials_ref`). 파일을 열지 않는다."""
    return str(Path(config) / CREDENTIAL_FILES[vendor])


def default_folder(vendor):
    """그 CLI 가 환경변수 없이 쓰는 기본 계정 폴더."""
    return Path.home() / DEFAULT_FOLDERS[vendor]


def launch_env(doc, vendor=None):
    # 옛 기본 등록에는 새 환경변수를 만들지 않는다. Claude의 기본 .claude.json 위치를 보존한다.
    if not doc.get("account") and not any(((doc.get("engine") or {}).get("env") or {}).get(k) for k in ENV_NAMES.values()):
        return {}
    account = effective(doc, vendor)
    return {ENV_NAMES[account["vendor"]]: account["config_dir"]} if account else {}


def describe(doc):
    """손상된 한 등록은 계정 정보를 모름으로 표시한다."""
    try:
        return effective(doc)
    except (ValueError, OSError, TypeError, AttributeError):
        return None


def manifest_for_entry(doc, entry):
    """같은 CLI의 모델 전환에 계정 경로만 잇는다. 원본 argv·재개 선언은 옮기지 않는다."""
    from backend import usage
    if not doc or not launch_env(doc):
        return None
    vendor = usage._provider_id({"runtime": "cli", "engine": {"model_id": entry.get("id")}},
                                {entry.get("id"): entry})
    account = effective(doc)
    if account and account["vendor"] == vendor:
        return {"runtime": "cli", "account": account, "engine": {"env": launch_env(doc)}}
    return None


#: 등록된 계정 폴더가 사라졌다 — 어댑터가 CLI 를 띄우기 전에 낸다. 띄우면 격리 사본에 자격이 없어(`_copy_if` 는 없는 파일을 조용히 건너뛴다) 벤더의 막연한 로그인 오류만 남는다
MISSING_FOLDER = "This agent's account folder is missing. Choose Change folder in Agent Hub, or log in again."


def selected(node, vendor):
    """세션이 전달한 계정만 읽는다. 프로세스 전역 환경을 바꾸지 않는다."""
    account = node.get("_account")
    if account:
        account = validate(account)
        if account["vendor"] != vendor:
            raise ValueError("Account type does not match the selected adapter")
        return Path(account["config_dir"])
    return None


def isolated_instance(node, config):
    """격리 사본을 계정별로 갈라 자격 갱신·컨텍스트 경합을 막는다."""
    if config is None:
        return node.get("id")
    digest = hashlib.sha256(os.fsencode(str(config.resolve()))).hexdigest()[:16]
    return "account-" + digest + "-" + str(node.get("id") or "node")


def setup_hint(hid):
    """Add account 폼의 미리 채움 — 환경변수 이름 · 홈 아래 제안 폴더의 머리 · 앱 안 터미널 로그인 가능 여부. 자격은 싣지 않는다."""
    if hid not in ENV_NAMES:
        return None
    from backend import agent_login
    from backend.agent_installers import LOGIN_COMMANDS
    try:
        prefix = str(Path.home() / f"{DEFAULT_FOLDERS[hid]}-")     # claude → ~/.claude-  · codex → ~/.codex-  · kimi → ~/.kimi-code-
    except (RuntimeError, OSError):
        prefix = None
    return {"env": ENV_NAMES[hid], "dir_prefix": prefix, "login": bool(agent_login.WINDOWS and hid in LOGIN_COMMANDS)}


def _has_entries(folder: Path) -> bool:
    """폴더에 무엇이든 있는가 — 읽을 수 없으면 있다고 본다(남의 로그인일 수 있다)."""
    try:
        return next(folder.iterdir(), None) is not None
    except OSError:
        return True


def free_folder(target: Path):
    """`target` 이 이미 있을 때 제안할 같은 자리의 새 이름(`<이름>-2` …). 못 찾으면 None."""
    for n in range(2, 100):
        candidate = target.with_name(f"{target.name}-{n}")
        if not candidate.exists():
            return candidate
    return None


#: 빠른 추가가 차례로 재 보는 번호 - 이름표 `Account <n>` · 아이디 `<hid>-<n>` · 폴더 `~/.<hid>-account-<n>` 가 한 번호를 나눠 가진다
_QUICK_SLOTS = range(2, 100)
HOME_NOT_LOCAL = ("Your home folder is not a local directory (a network drive, or a link to a network share, is not supported). "
                  "Add the account with a custom folder instead")


def _installed(hid):
    """이 PC(WSL 아님)에 깔린 그 CLI 의 탐지 행. 탐지는 WSL 까지 다시 재므로 한 등록에 한 번만 부른다."""
    from backend import agent_catalog
    found = next((r for r in agent_catalog.detections(True)["installed"]
                  if r["id"] == hid and r["distro"] is None), None)
    if found is None:
        raise ValueError("Install this agent locally before adding an account")
    return found


def _quick_fields(hid, found, body):
    """빠른 추가의 빈 칸 셋을 번호 차례로 내놓는다 - 이 CLI 에 아직 없는 이름표, 어느 등록도 쓰지 않는 아이디, 디스크에도 없고 어느 등록도 쥐지 않은 홈 아래 새 폴더.
    셋 다 비어 있는 번호만 낸다. 이름표를 주면 그 이름표를 쓰고(겹치면 등록이 거절한다) 번호는 아이디 · 폴더만 고른다. `_LOCK` 안에서 부른다.

    홈 폴더를 먼저 잰다 - 네트워크 드라이브 위이거나 원격 공유로 가는 링크 아래면 후보를 하나도 만지지 않고 거절한다. 후보 폴더도 같은 판정(`leads_to_network`,
    서버에 닿지 않는다)을 지난 뒤에만 `lexists` · `resolve` 한다 - 둘은 링크를 따라가 서버로 인증을 내보낼 수 있다."""
    from backend import agent_catalog, roster
    if not set(body) <= {"auto", "label"} or body.get("auto", True) is not True:
        raise ValueError("A quick add takes only auto: true and an optional label")
    try:
        home = Path.home()
    except (RuntimeError, OSError):
        raise ValueError(HOME_NOT_LOCAL) from None
    if not home.is_absolute() or leads_to_network(home):
        raise ValueError(HOME_NOT_LOCAL)
    label = body.get("label")
    names = {str(doc.get("name") or "").casefold() for doc in agent_catalog._agents_for(found)}
    held = [Path(account["config_dir"]).resolve() for doc in roster.list_agents() if (account := describe(doc))]
    for n in _QUICK_SLOTS:
        name = label if label is not None else f"Account {n}"
        cid, folder = f"{hid}-{n}", home / f".{hid}-account-{n}"
        record = path(cid)
        if label is None and f"{found['name']} · {name}".casefold() in names:
            continue
        if record is None or record.exists() or roster.exists(cid):
            continue
        if leads_to_network(folder) or os.path.lexists(folder) or folder.resolve() in held:
            continue
        yield {"id": cid, "label": name, "config_dir": str(folder)}


@repository_edit.serialized
def register(hid, body):
    """계정 하나를 등록한다. 기본은 **새 폴더**다 — 비어 있지 않은 기존 폴더는 다른 로그인을 품을 수 있어 받지 않는다(D198).

    이미 로그인된 폴더를 그대로 쓰려면 `existing: true` 를 명시한다(D173 의 네이티브 폴더 등록). 그때 폴더는 있어야 한다.
    `id` · `config_dir` · `existing` 을 하나도 싣지 않은 몸통(`{}` · `{"auto": true}`, 이름표는 골라 실을 수 있다)은 빠른 추가다 - 빈 칸을 잠금 안에서
    서버가 고르고(`_quick_fields`) 명시 등록과 같은 검사 · 저장을 지난다. 화면의 한 번 누름이 폴더 · 아이디를 지어내다 겹쳐 거절당하지 않게 한다.
    빠른 추가는 제가 새로 만든 폴더만 쓴다 - 고른 뒤 다른 프로세스가 그 자리에 만든 폴더는 비었어도 받지 않고 다음 번호로 간다.
    """
    if hid not in ENV_NAMES:
        raise ValueError(_SUPPORTED)
    if isinstance(body, dict) and not set(body) & {"id", "config_dir", "existing"}:
        with _LOCK:
            found = _installed(hid)
            for fields in _quick_fields(hid, found, body):
                try:
                    return _register(hid, fields, found, fresh=True)
                except FileExistsError:
                    continue
            raise ValueError("No free account name and folder is left. Add the account with a custom folder instead")
    if not isinstance(body, dict) or not ({"id", "label", "config_dir"} <= set(body) <= {"id", "label", "config_dir", "existing"}):
        raise ValueError("Provide id, label and config_dir (and optionally existing) only")
    return _register(hid, body)


def _register(hid, body, found=None, fresh=False):
    """`register` 의 몸 - 몸통 꼴은 부른 쪽이 쟀다. `found` 는 빠른 추가가 이미 잰 탐지 행이다.
    `fresh`(빠른 추가)면 폴더를 배타적으로 만든다 - 이미 있으면 `FileExistsError` 를 그대로 올려 부른 쪽이 다음 번호로 가게 한다."""
    from backend import agent_catalog, harness_catalog, roster
    existing = body.get("existing", False)
    if not isinstance(existing, bool):
        raise ValueError("existing must be true or false")
    config = _config_folder(body["config_dir"])
    account = validate({"vendor": hid, "label": body["label"], "config_dir": config,
                        "credentials_ref": credential_ref(hid, config)})
    if path(body["id"]) is None:
        raise ValueError("Account id must be a valid agent id")
    with _LOCK:
        if roster.exists(body["id"]):
            raise ValueError("Agent id already exists")
        found = found or _installed(hid)
        agents = agent_catalog._agents_for(found)
        account_agents = [doc for doc in agents if is_account_registration(doc, hid)]
        target = Path(config)
        create = False
        if fresh:
            create = True
        elif target.exists():
            if not target.is_dir():
                raise ValueError("Account config directory must be a folder")
            resolved_target = target.resolve()
            for doc in account_agents:
                if (a := effective(doc, hid)) and Path(a["config_dir"]).resolve() == resolved_target:
                    raise DuplicateAccountError(doc["id"], str(doc.get("name") or doc["id"]))
            if not existing and _has_entries(target):
                # 제안 폴더가 이미 쓰던 프로필(`~/.claude-personal` 같은)과 겹치면 Login 이 그 로그인을 덮는다.
                other = free_folder(target)
                raise ValueError("This folder already exists and is not empty, so it may hold another sign-in. "
                                 + (f"Choose a new folder such as {other}, " if other else "Choose a new folder, ")
                                 + "or tick 'Use an existing folder' to register this one as it is")
        else:
            if existing:
                raise ValueError("That folder does not exist. Untick 'Use an existing folder' to create a new one")
            if not target.parent.is_dir():
                raise ValueError("Account config directory does not exist and its parent folder is missing")
            if not target.resolve().is_relative_to(Path.home().resolve()):
                raise ValueError("Account config directory does not exist; create it first or choose a new folder inside your home folder")
            create = True
        if existing and target.is_dir():
            _, dup, all_conclusive = _fresh_verified_folder_duplicate(hid, target)
            if dup is not None:
                raise DuplicateAccountError(dup["id"], dup["name"])
            if not all_conclusive:
                raise AccountVerificationError()
        for doc in account_agents:
            if (a := effective(doc, hid)) and Path(a["config_dir"]).resolve() == target.resolve():
                raise DuplicateAccountError(doc["id"], str(doc.get("name") or doc["id"]))
        name = f"{found['name']} · {account['label']}"
        if any(str(doc.get("name") or "").casefold() == name.casefold() for doc in agents):
            raise ValueError(f"An account labeled '{account['label']}' is already registered for {found['name']}")
        if account_agents:
            # `_agents_for` 가 Builder Studio 에이전트(D195)를 이미 뺐다 — 계정은 그 하네스의 계정 등록을 본뜬다
            doc = copy.deepcopy(account_agents[0])
        else:
            # 추가 계정 하나의 승인으로 기본 계정까지 저장하거나 켜지 않는다.
            plan = harness_catalog._plan(hid, agent_id=body["id"], allow_pty=True)
            doc = (harness_catalog._pty_manifest(harness_catalog.get(hid),
                   {"command": found["binary"], "path": found["path"]}, body["id"])
                   if plan.get("new_model") else copy.deepcopy(plan["agent"]))
        doc["harness_mode"] = "inherit"
        doc.update(id=body["id"], name=name,
                   source="user", enabled=True, account=account)
        doc["provenance"] = {**(doc.get("provenance") or {}), "made_as": roster.BASE,
                             "imported_at": datetime.now(timezone.utc).isoformat()}
        doc["engine"]["env"] = {ENV_NAMES[hid]: config}
        doc.pop("last_probe", None)
        # 다른 계정의 로그인 탐침·프로브 결과는 새 계정의 증거가 아니다.
        doc["auth"] = {"auth_file": account["credentials_ref"]}
        # 대기 표지 경로를 사전 검증하고 저장 전에 표지를 먼저 갱신해 표지 실패 시 반쪽 등록이 남지 않게 한다
        _pending_marker_target(body["id"], for_write=not existing)
        if create:
            try:
                target.mkdir()
            except OSError as exc:
                if fresh and isinstance(exc, FileExistsError):
                    raise
                raise ValueError(f"Could not create the account folder: {exc}") from exc
        marker_written = False
        had_pending = False
        from backend import usage
        try:
            if existing:
                if _pending_marker_target(body["id"], for_write=False) is not None:
                    had_pending = True
                    _clear_pending_signin(body["id"])
            else:
                _mark_pending_signin(body["id"])
                marker_written = True
            # 등록 저장과 세대 갱신을 묶어 재등록 전의 조회가 캐시를 다시 채우지 못하게 한다.
            with usage._account_config_guard:
                saved = roster.save_agent(doc, base_version=repository_edit.NEW_DOCUMENT_VERSION, pending_slot=not existing)
                usage._invalidate_account_cache()
        except Exception:
            if marker_written:
                try:
                    _clear_pending_signin(body["id"])
                except OSError:
                    pass
            elif had_pending:
                try:
                    _mark_pending_signin(body["id"])
                except OSError:
                    pass
            if create:
                try:
                    target.rmdir()
                except OSError:
                    pass
            raise
        _clear_recent_duplicate(saved["id"])
        return saved


@repository_edit.serialized
def set_enabled(agent_id, enabled):
    from backend import agent_catalog, roster
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be true or false")
    with _LOCK:
        doc = roster.get_agent(agent_id)
        if doc is None:
            raise ValueError("Unknown account registration")
        vendor = vendor_of(doc)
        if vendor not in ENV_NAMES or (doc.get("engine") or {}).get("wsl_distro"):
            raise ValueError("Accounts support local Claude Code, Codex and Kimi Code registrations")
        if enabled and not any(r["id"] == vendor and r["distro"] is None
                               for r in agent_catalog.detections(True)["installed"]):
            raise ValueError("Agent is no longer installed; rescan")
        if enabled:
            _, dup, all_conclusive = _fresh_verified_duplicate(vendor, agent_id, doc)
            if dup is not None:
                raise DuplicateAccountError(dup["id"], dup["name"])
            if not all_conclusive:
                raise AccountVerificationError(UNVERIFIED_ACCOUNT_MSG)
        roster.save_agent({**doc, "enabled": enabled}, base_version=repository_edit.version_of(doc))
        default = (storage.app_settings().get("chat_defaults") or {}).get("agent")
        if not enabled and default == agent_id:
            storage.save_app_settings({"chat_defaults": {"agent": None}})


def relinkable(doc):
    """폴더를 다시 이을 수 있는 편인가 — `config/agent-accounts` 에 계정 파일이 있는 로컬 등록. 화면이 Change folder 를 보일지 정한다."""
    return isinstance(doc.get("account"), dict) and get(doc.get("id")) is not None


@repository_edit.serialized
def relink(agent_id, body):
    """등록된 로컬 계정 하나를 **이미 있는 다른 폴더**에 다시 잇는다(D483).

    `roster.save_agent` 는 계정의 폴더 변경을 거절한다(다른 쓰기 경로가 폴더를 슬쩍 바꾸지 못하게) — 이 문만 `relink=True` 로 그 가드를 연다.
    쓰는 것은 계정 manifest 의 폴더 칸 셋(`account.config_dir` · `account.credentials_ref` · `engine.env`)과 그에 딸린 `auth.auth_file`,
    그리고 옛 폴더에 대한 증거인 `last_probe` 를 비우는 것뿐이다. 자격 파일은 열지도 옮기지도 복사하지도 않고 옛 폴더도 건드리지 않는다.
    검증은 등록(`register`)과 같은 `validate` 를 지난다 — 절대 로컬 경로, 네트워크 경로 거절, 격리 홈 밖. 폴더는 있어야 하고(새로 만들지 않는다),
    다른 등록이 이미 쓰는 폴더는 받지 않는다. 로컬 계정이 아닌 편(CLI 의 기본 프로필을 쓰는 등록)은 바꿀 폴더가 없다.
    이미 도는 run 과 열린 터미널은 시작할 때 받은 폴더를 그대로 쓴다.
    """
    from backend import roster, usage
    if not isinstance(body, dict) or set(body) != {"config_dir", "existing"}:
        raise ValueError("Provide config_dir and existing: true only")
    if body["existing"] is not True:
        raise ValueError("existing must be true: a re-link points the account at a folder that already exists")
    config = _config_folder(body["config_dir"])
    with _LOCK:
        doc = get(agent_id)
        if doc is None:
            if roster.get_agent(agent_id) is None:
                raise ValueError("Unknown account registration")
            raise ValueError("This registration uses the CLI's own profile, so it has no folder to change")
        current = doc["account"]
        vendor = current.get("vendor")
        if vendor not in ENV_NAMES or not isinstance(doc.get("engine"), dict):
            raise ValueError("This account registration is damaged; add the account again")
        account = validate({"vendor": vendor, "label": current.get("label"), "config_dir": config,
                            "credentials_ref": credential_ref(vendor, config)})
        target = Path(config)
        if not target.exists():
            raise ValueError("That folder does not exist")
        if not target.is_dir():
            raise ValueError("Account config directory must be a folder")
        resolved = target.resolve()
        old = current.get("config_dir")
        # 저장된 옛 폴더는 등록 때만 `validate` 를 지났다 - 그 뒤에 원격 공유로 가는 링크가 됐다면 `resolve` 가 그 링크를 따라 서버에 닿는다. 원격으로 이어지는 옛 경로는
        # 방금 검증한 로컬 대상과 같은 폴더일 수 없으므로 따라가지 않고 "같은 폴더가 아니다" 로 본다 - 바로 그런 등록을 고치려고 쓰는 문이라 다시 잇기는 막지 않는다.
        if isinstance(old, str) and not leads_to_network(old) and Path(old).resolve() == resolved:
            raise ValueError("This account already uses that folder")
        _, dup, all_conclusive = _fresh_verified_folder_duplicate(vendor, target, exclude_agent_id=agent_id)
        if dup is not None:
            raise DuplicateAccountError(dup["id"], dup["name"])
        if not all_conclusive:
            raise AccountVerificationError()
        for other in roster.list_agents():
            if other.get("id") == agent_id:
                continue
            other_eng = other.get("engine")
            if (isinstance(other_eng, dict) and other_eng.get("wsl_distro")) or roster.is_custom_spec(other):
                continue
            if other.get("runtime") not in (None, "cli"):
                continue
            try:
                if vendor_of(other) != vendor or not is_account_registration(other, vendor):
                    continue
                held = effective(other, vendor)
            except (ValueError, OSError, TypeError, AttributeError):       # 손상된 한 등록이 이 검사를 막지 않는다
                continue
            if held and Path(held["config_dir"]).resolve() == resolved:
                raise DuplicateAccountError(str(other["id"]), str(other.get("name") or other["id"]))
        moved = copy.deepcopy(doc)
        env, auth = moved["engine"].get("env"), moved.get("auth")
        moved["account"] = account
        moved["engine"]["env"] = {**(env if isinstance(env, dict) else {}), ENV_NAMES[vendor]: config}
        moved["auth"] = {**(auth if isinstance(auth, dict) else {}), "auth_file": account["credentials_ref"]}
        moved.pop("last_probe", None)       # 옛 폴더의 로그인 탐침은 새 폴더의 증거가 아니다
        # 대기 표지 정리가 실패(링크 · 비정규 파일 · 삭제 불가)하면 등록을 바꾸지 않고 중단한다
        had_pending = False
        if _pending_marker_target(agent_id, for_write=False) is not None:
            had_pending = True
            _clear_pending_signin(agent_id)
        try:
            # 저장과 세대 갱신을 묶어, 옛 폴더로 시작한 조회가 끝난 뒤 캐시를 다시 채우지 못하게 한다(`register` 와 같다)
            with usage._account_config_guard:
                saved = roster.save_agent(moved, base_version=repository_edit.version_of(doc), relink=True)
                usage._invalidate_account_cache()
        except Exception:
            if had_pending:
                try:
                    _mark_pending_signin(agent_id)
                except OSError:
                    pass
            raise
        clear_recent_duplicate(agent_id)
        return saved


def usage_rows():
    """실행 등록과 표시 전용 계정을 경로로 합친다. 값은 자격 경로뿐이다."""
    from backend import roster, usage
    rows = usage.load_account_config()
    keys = {usage._source_key(r["vendor"], r["path"]) for r in rows}
    ids = {(r["vendor"], r["id"]) for r in rows}
    for doc in roster.list_agents():
        try:
            # 기본 등록은 providers의 기본 홈을 쓴다. 테스트에서 바꾼 기본 소스도 보존한다.
            if not doc.get("account") and not any(((doc.get("engine") or {}).get("env") or {}).get(k) for k in ENV_NAMES.values()):
                continue
            account = effective(doc)
            if not account:
                continue
            vendor, config = account["vendor"], account["config_dir"]
            key = usage._source_key(vendor, config)
            if key in keys or key == usage._default_source_key(vendor):
                continue
            ident = base = "agent-" + doc["id"]
            suffix = 2
            while (vendor, ident) in ids:
                ident = f"{base}-{suffix}"
                suffix += 1
            rows.append({"id": ident, "vendor": vendor,
                         "label": account["label"], "path": config})
            keys.add(key)
            ids.add((vendor, ident))
        except (ValueError, OSError):
            continue
    return rows


def usage_id(doc, rows):
    from backend import usage
    if not doc.get("account") and not any(((doc.get("engine") or {}).get("env") or {}).get(k) for k in ENV_NAMES.values()):
        vendor = vendor_of(doc)
        return vendor if vendor in ENV_NAMES else None
    account = effective(doc)
    if not account:
        return None
    vendor, config = account["vendor"], account["config_dir"]
    key = usage._source_key(vendor, config)
    if key == usage._default_source_key(vendor):
        return vendor
    row = next((r for r in rows if r["vendor"] == vendor and usage._source_key(vendor, r["path"]) == key), None)
    return f"{vendor}:{row['id']}" if row else None


def _pending_dir() -> Path:
    return directory() / ".pending"


def _pending_marker_target(agent_id: str, *, for_write: bool = False) -> Path | None:
    """대기 로그인 표지(`config/agent-accounts/.pending/<id>.marker`)를 안전 경계 안에서 검증해 돌려준다.

    - `config/agent-accounts` · `.pending` · `<id>.marker` 어느 층이든 링크 · Windows junction · reparse point ·
      예상 밖 파일 유형이거나 디렉터리 이탈 경로면 `resolve()` 로 따라가기 전에 `OSError` 로 fail-closed 중단한다.
    - `for_write=False` 이고 폴더나 표지 파일이 없으면 `None` 을 돌려준다.
    """
    from backend import roster

    if not isinstance(agent_id, str) or not roster._ID_RE.fullmatch(agent_id) or not safepath.plain_name(agent_id):
        return None
    base = directory()
    if not _validate_managed_dir(base, "Accounts", root=storage.root()):
        if not for_write:
            return None
        if leads_to_network(base):
            raise OSError("Managed accounts directory points to a network path")
    pdir = base / ".pending"
    if not _validate_managed_dir(pdir, "Pending-signin", root=base):
        if not for_write:
            return None
    raw_p = safepath.child_entry(pdir, agent_id, ".marker")
    if raw_p is None:
        raise OSError("Invalid pending-signin marker")
    try:
        info = os.lstat(raw_p)
    except FileNotFoundError:
        info = None
    if info is None:
        if not for_write:
            return None
    else:
        if _is_reparse_or_link(raw_p):
            raise OSError(f"Refusing to access link or reparse point at '{raw_p.name}'")
        if not stat.S_ISREG(info.st_mode):
            raise OSError(f"Managed pending-signin marker '{raw_p.name}' is not a regular file")
    if not safepath.inside(pdir, raw_p):
        raise OSError(f"Managed pending-signin marker '{raw_p.name}' escaped pending directory")
    return raw_p


def _pending_path(agent_id: str) -> Path | None:
    try:
        return _pending_marker_target(agent_id, for_write=False)
    except OSError:
        return None


def is_pending_signin(agent_id: str) -> bool:
    """아직 고유 로그인을 마치지 않은 신규 빈 슬롯인가."""
    return _pending_path(agent_id) is not None


def _mark_pending_signin(agent_id: str) -> None:
    from backend import atomic_io

    with _LOCK:
        p = _pending_marker_target(agent_id, for_write=True)
        if p is None:
            return
        atomic_io.write_text(p, "pending\n")


def check_pending_signin_cleanup(agent_id: str) -> None:
    """격리 저장소 정리 전에 해당 ID 의 대기 로그인 표지 경로가 안전하게 정리 가능한지 사전 검증한다."""
    with _LOCK:
        _pending_marker_target(agent_id, for_write=False)


def clear_pending_signin(agent_id: str) -> None:
    """대기 로그인 표지(`config/agent-accounts/.pending/<id>.marker`)를 안전 경계 안에서만 제거한다."""
    from backend import atomic_io

    with _LOCK:
        p = _pending_marker_target(agent_id, for_write=False)
        if p is not None:
            atomic_io.unlink(p, missing_ok=True)


_clear_pending_signin = clear_pending_signin


def _record_recent_duplicate(
    agent_id: str,
    existing: dict[str, str],
    *,
    removed: bool,
    disabled: bool,
    cleanup_pending: bool = False,
    removal_failed: bool = False,
) -> None:
    now = time.monotonic()
    with _RECENT_LOCK:
        if len(_RECENT_DUPLICATES) >= 64:
            _RECENT_DUPLICATES.clear()
        _RECENT_DUPLICATES[agent_id] = (
            now,
            {"duplicate_of": dict(existing), "removed": bool(removed), "disabled": bool(disabled),
             **({"cleanup_pending": True} if cleanup_pending else {}),
             **({"removal_failed": True} if removal_failed else {})},
        )


def clear_recent_duplicate(agent_id: str) -> None:
    """새 로그인 시도 · 재연결 · 활성화가 시작될 때 이전 중복 차단 기록을 비운다."""
    with _RECENT_LOCK:
        _RECENT_DUPLICATES.pop(agent_id, None)


_clear_recent_duplicate = clear_recent_duplicate


def recent_duplicate_outcome(agent_id: str) -> dict | None:
    """방금 백엔드가 확인한 중복 슬롯의 처리 결과(제거 · 비활성화 성공 여부와 실패도 포함)."""
    now = time.monotonic()
    with _RECENT_LOCK:
        hit = _RECENT_DUPLICATES.get(agent_id)
        if not hit:
            return None
        if now - hit[0] > _RECENT_DUPLICATE_TTL:
            _RECENT_DUPLICATES.pop(agent_id, None)
            return None
        val = hit[1]
        return {
            "duplicate_of": dict(val["duplicate_of"]),
            "removed": bool(val.get("removed")),
            "disabled": bool(val.get("disabled")),
            **({"cleanup_pending": True} if val.get("cleanup_pending") else {}),
            **({"removal_failed": True} if val.get("removal_failed") else {}),
        }


def recent_duplicate(agent_id: str) -> dict[str, str] | None:
    """방금 백엔드가 중복으로 차단한 슬롯의 기존 계정 정보."""
    hit = recent_duplicate_outcome(agent_id)
    return dict(hit["duplicate_of"]) if hit else None


def _read_json_local(target: Path | None) -> dict | None:
    """로컬 경로의 JSON 파일 하나를 안전하게 읽는다. 원격 · 링크 너머 원격 · 크기 초과는 열지 않는다."""
    from backend import usage

    if target is None or not target.is_absolute() or usage._blocked_network_path(target) or leads_to_network(target):
        return None
    try:
        st = target.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size > _PROFILE_MAX_BYTES:
            return None
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, RecursionError):
        return None
    return doc if isinstance(doc, dict) else None


def _epoch_seconds(value: object) -> float | None:
    """초 · 밀리초 유닉스 시각 또는 ISO-8601 문자열을 초 단위 UTC 타임스탬프로 바꾼다. 해석 실패 · 0 이하는 None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if value <= 0 or not math.isfinite(value):
            return None
        return float(value) / 1000.0 if value >= 1e12 else float(value)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            num = float(raw)
        except ValueError:
            pass
        else:
            return _epoch_seconds(num)
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ts = dt.timestamp()
        return ts if ts > 0 else None
    return None


def _official_answer(vendor: str, folder: str | None, *, cached_only: bool, fresh: bool) -> dict | None:
    """그 폴더의 공식 로그인 답. 캐시만 읽는 판정(화면 · Chat 의 스위치)은 다음 답이 올 때까지 마지막으로 들은 "로그인됨" 을 쓴다(D864) - 누구인지는 늘 지금의
    프로필 · 토큰 파일에서 다시 읽으므로, 그사이 다른 계정으로 바뀐 폴더는 여전히 확정되지 않는다."""
    from backend.accounts import identity

    answer = identity.status(vendor, folder, cached_only=cached_only, fresh=fresh)
    return identity.last_answer(vendor, folder) if answer is None and cached_only else answer


def _probe_identity_for_folder(
    vendor: str,
    folder: Path | str | None,
    *,
    is_default: bool = False,
    cached_only: bool = False,
    fresh: bool = False,
    official: dict | None = None,
    email_hint: str | None = None,
) -> tuple[frozenset[tuple[str, str]], bool]:
    """제공자 계정 폴더의 신원 열쇠 집합과 판정 확정 여부(`conclusive`)를 함께 돌려준다.

    - `conclusive=True` + 빈 집합: 로그아웃되었거나 API 키 로그인임이 확정된 상태.
    - `conclusive=False` + 빈 집합: 상태 조회 실패 · 파일 읽기 실패 · 모순 증거 등 결론을 내릴 수 없는 상태(대기 슬롯을 조기 승격하면 안 된다).
    """
    from backend import usage
    from backend.accounts import identity

    if vendor not in ENV_NAMES or usage._mock_sealed():
        return frozenset(), False
    folder_str = str(folder) if folder is not None else None
    keys: set[tuple[str, str]] = set()
    now = time.time()

    if vendor == "claude":
        if official is None:
            official = _official_answer("claude", None if is_default else folder_str, cached_only=cached_only, fresh=fresh)
        if official is None:
            return frozenset(), False
        if official.get("logged_in") is False or official.get("auth_method") in ("api_key", "api_key_helper"):
            return frozenset(), True
        if official.get("logged_in") is not True:
            return frozenset(), False
        official_email = usage._email_of(official.get("email"))
        hint_email = usage._email_of(email_hint)
        if official_email and hint_email and official_email.casefold() != hint_email.casefold():
            return frozenset(), False
        profile = usage._identity_sources().get("claude") if is_default else (usage._claude_source(folder_str)[1] if folder_str else None)
        doc = _read_json_local(profile)
        acct = doc.get("oauthAccount") if isinstance(doc, dict) else None
        profile_email = usage._email_of(acct.get("emailAddress")) if isinstance(acct, dict) else None
        profile_uuid = usage._clean_text(acct.get("accountUuid"), 128) if isinstance(acct, dict) else None
        # 공식 이메일과 프로필 이메일이 서로 어긋나면 낡은 프로필 메타가 섞였으므로 결론을 보류한다(빈 집합 · 미확정)
        if official_email and profile_email and official_email.casefold() != profile_email.casefold():
            return frozenset(), False
        if hint_email and profile_email and hint_email.casefold() != profile_email.casefold():
            return frozenset(), False
        if official_email:
            keys.add(("email", official_email.casefold()))
            # 프로필 이메일이 공식 이메일과 일치할 때만 프로필의 accountUuid 를 함께 묶는다
            if profile_email and profile_uuid:
                keys.add(("claude_uuid", profile_uuid))
        else:
            if hint_email:
                keys.add(("email", hint_email.casefold()))
            if profile_email:
                keys.add(("email", profile_email.casefold()))
            if profile_uuid:
                keys.add(("claude_uuid", profile_uuid))
        frozen = frozenset(keys)
        return frozen, bool(frozen)

    if vendor == "codex":
        if official is None:
            official = _official_answer("codex", None if is_default else folder_str, cached_only=cached_only, fresh=fresh)
        if official is None:
            return frozenset(), False
        if official.get("logged_in") is False or official.get("auth_method") == "api_key":
            return frozenset(), True
        if official.get("logged_in") is not True:
            return frozenset(), False
        auth_path = usage._identity_sources().get("codex") if is_default else (usage._codex_source(folder_str) / "auth.json" if folder_str else None)
        doc = _read_json_local(auth_path)
        tokens = doc.get("tokens") if isinstance(doc, dict) else None
        claims = usage._jwt_claims(tokens.get("id_token")) if isinstance(tokens, dict) else {}
        hint_email = usage._email_of(email_hint)
        claim_email = usage._email_of(claims.get("email"))
        if hint_email and claim_email and hint_email.casefold() != claim_email.casefold():
            return frozenset(), False
        if hint_email:
            keys.add(("email", hint_email.casefold()))
        if claim_email:
            keys.add(("email", claim_email.casefold()))
        auth = claims.get("https://api.openai.com/auth")
        if isinstance(auth, dict) and (uid := usage._clean_text(auth.get("chatgpt_user_id"), 128)):
            keys.add(("codex_user", uid))
        if sub := usage._clean_text(claims.get("sub"), 128):
            keys.add(("codex_sub", sub))
        frozen = frozenset(keys)
        return frozen, bool(frozen)

    if vendor == "kimi":
        if is_default:
            cred_path = usage._identity_sources().get("kimi")
            if cred_path is None:
                return frozenset(), True
        else:
            cred_path = usage._kimi_source(folder_str) if folder_str else None
        if cred_path is None or not cred_path.is_absolute() or usage._blocked_network_path(cred_path) or leads_to_network(cred_path):
            return frozenset(), False
        try:
            st = cred_path.stat()
        except FileNotFoundError:
            return frozenset(), True
        except OSError:
            return frozenset(), False
        if not stat.S_ISREG(st.st_mode) or st.st_size > _PROFILE_MAX_BYTES:
            return frozenset(), False
        try:
            doc = json.loads(cred_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, RecursionError):
            return frozenset(), False
        if not isinstance(doc, dict):
            return frozenset(), False
        token = doc.get("access_token")
        if token is None or (isinstance(token, str) and not token.strip()):
            # 액세스 자격이 비어도 갱신 자격이 남았다면 로그아웃을 확정할 수 없다.
            return frozenset(), doc.get("refresh_token") in (None, "")
        if not isinstance(token, str):
            return frozenset(), False
        claims = usage._jwt_claims(token)
        ident = usage._kimi_identity(token)
        if not claims and not ident:
            return frozenset(), False
        has_exp = False
        if "expires_at" in doc:
            exp_ts = _epoch_seconds(doc.get("expires_at"))
            if exp_ts is None:
                return frozenset(), False
            if exp_ts <= now:
                # Kimi 는 짧은 액세스 자격을 자동 갱신한다. 만료된 신원은 중복도 로그아웃도 증명하지 않는다.
                return frozenset(), False
            has_exp = True
        if "exp" in claims:
            jwt_exp = _epoch_seconds(claims.get("exp"))
            if jwt_exp is None:
                return frozenset(), False
            if jwt_exp <= now:
                return frozenset(), False
            has_exp = True
        if not has_exp:
            return frozenset(), False
        if email := usage._email_of(email_hint):
            keys.add(("email", email.casefold()))
        if email := usage._email_of(claims.get("email")):
            keys.add(("email", email.casefold()))
        if ident:
            sub, user_id = ident
            if sub_clean := usage._clean_text(sub, 128):
                keys.add(("kimi_sub", sub_clean))
            if uid_clean := usage._clean_text(user_id, 128):
                keys.add(("kimi_user_id", uid_clean))
        frozen = frozenset(keys)
        return frozen, bool(frozen)

    return frozenset(), False


def identity_keys_for_folder(
    vendor: str,
    folder: Path | str | None,
    *,
    is_default: bool = False,
    cached_only: bool = False,
    fresh: bool = False,
    official: dict | None = None,
    email_hint: str | None = None,
) -> frozenset[tuple[str, str]]:
    """제공자 계정 폴더의 모든 신원 열쇠 집합. 로그아웃됐거나 유효한 로그인 증거가 없으면 빈 집합이다.

    이메일은 대소문자 무관(`casefold`)으로 정규화하고, 제공자별 불투명 계정 식별자(`accountUuid` · `chatgpt_user_id` · `sub` · `user_id`)는
    대소문자를 보존해 이메일과 함께 모두 유지한다. 토큰 원문은 저장하거나 출력하지 않고 메모리에서 클레임만 뽑아 버린다.
    """
    return _probe_identity_for_folder(
        vendor, folder, is_default=is_default, cached_only=cached_only, fresh=fresh,
        official=official, email_hint=email_hint,
    )[0]


def _probe_agent_identity(
    doc: dict,
    *,
    cached_only: bool = False,
    fresh: bool = False,
    official: dict | None = None,
    email_hint: str | None = None,
) -> tuple[frozenset[tuple[str, str]], bool]:
    """등록된 로컬 CLI 에이전트 하나의 신원 열쇠 집합과 판정 확정 여부(`conclusive`)를 함께 돌려준다."""
    from backend import roster

    if not isinstance(doc, dict) or (doc.get("engine") or {}).get("wsl_distro") or roster.is_custom_spec(doc):
        return frozenset(), True
    if doc.get("runtime") not in (None, "cli"):
        return frozenset(), True
    try:
        vendor = vendor_of(doc)
    except (ValueError, OSError, TypeError, AttributeError):
        return frozenset(), False
    if vendor not in ENV_NAMES or not _is_account_registration(doc, vendor):
        return frozenset(), True
    is_default = not doc.get("account") and not any(((doc.get("engine") or {}).get("env") or {}).get(k) for k in ENV_NAMES.values())
    folder = None
    if not is_default:
        account = describe(doc)
        if not account or account.get("vendor") != vendor:
            return frozenset(), False
        folder = account["config_dir"]
    return _probe_identity_for_folder(
        vendor,
        folder,
        is_default=is_default,
        cached_only=cached_only,
        fresh=fresh,
        official=official,
        email_hint=email_hint,
    )


def identity_keys_for_agent(
    doc: dict,
    *,
    cached_only: bool = False,
    fresh: bool = False,
    official: dict | None = None,
    email_hint: str | None = None,
) -> frozenset[tuple[str, str]]:
    """등록된 로컬 CLI 에이전트 하나의 모든 신원 열쇠 집합."""
    return _probe_agent_identity(
        doc, cached_only=cached_only, fresh=fresh, official=official, email_hint=email_hint,
    )[0]


def _claim_scope(doc: dict) -> tuple[str, str, str | None]:
    account = doc.get("account") if isinstance(doc.get("account"), dict) else {}
    eng = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    env = eng.get("env") if isinstance(eng.get("env"), dict) else {}
    vendor = vendor_of(doc)
    folder = account.get("config_dir") or env.get(ENV_NAMES.get(vendor, "")) or _DEFAULT_CONFIG_SENTINEL
    prov = doc.get("provenance") if isinstance(doc.get("provenance"), dict) else {}
    return os.path.normcase(str(folder)), str(prov.get("imported_at") or ""), vendor


@functools.cache
def _dpapi():
    """DPAPI 의 구조체와 함수 `(Blob, 보호, 해제, 메모리 반환)`. 프로세스당 한 번만 만든다: ctypes 는 `POINTER` 를 만든 구조체 클래스를 끝까지
    붙잡으므로 부를 때마다 새로 정의하면 부를 때마다 약 6KB 가 남는다(로그인된 PC 의 서버에서 하루 1GB 를 넘었다)."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    for fn in (crypt.CryptProtectData, crypt.CryptUnprotectData):
        fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob), ctypes.c_void_p,
                       ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
        fn.restype = wintypes.BOOL
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    return Blob, crypt.CryptProtectData, crypt.CryptUnprotectData, free


def _windows_identity_key(data: bytes, *, decrypt: bool = False) -> bytes:
    """Windows 의 사용자 범위 DPAPI 로 키 파일을 보호한다(별도 키 저장소를 만들지 않는다)."""
    import ctypes

    Blob, protect, unprotect, free = _dpapi()
    fn = unprotect if decrypt else protect
    source = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    incoming, outgoing = Blob(len(data), source), Blob()
    if not fn(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(outgoing)):
        raise OSError("Account identity key protection is unavailable")
    try:
        return ctypes.string_at(outgoing.data, outgoing.length)
    finally:
        if decrypt:
            ctypes.memset(outgoing.data, 0, outgoing.length)
        free(outgoing.data)


def _identity_key(*, create: bool = False) -> bytes:
    """이 설치의 지문 전용 키. 읽기 경로는 만들지 않고 기존 키도 교체하지 않는다."""
    from backend import atomic_io

    folder = directory() / ".identity"
    p = validate_managed_file_for_delete(folder, ".key", root=storage.root(), label="Account identity key")
    new_key = p is None
    if new_key:
        if not create:
            raise OSError("Account identity key is unavailable")
        # 이전 개발판의 비키드 지문은 원문 없이 키드 지문으로 바꿀 수 있다.
        # 이미 키드 파일이 있다면 키를 잃은 것이므로 새 키로 소유권을 무효화하지 않는다.
        legacy = []
        for old in _scan_json_entries(folder, "Account identity", root=storage.root()):
            row = _read_identity_file_raw(old.stem)
            if row.get("schema") != 1:
                raise OSError("Account identity key is unavailable")
            legacy.append((old.stem, row))
        try:
            key = secrets.token_bytes(32)
            protected = _windows_identity_key(key) if os.name == "nt" else key
            atomic_io.write_bytes(folder / ".key", protected, mode=0o600, create_only=True)
        except FileExistsError:
            pass
        p = validate_managed_file_for_delete(folder, ".key", root=storage.root(), label="Account identity key", missing_ok=False)
    else:
        legacy = []
    # POSIX 에서는 타 사용자 읽기를 거절하고 Windows 에서는 현재 사용자의 DPAPI 로 푼다.
    info = p.stat()
    if not 0 < info.st_size <= 64 * 1024 or (os.name != "nt" and stat.S_IMODE(info.st_mode) & 0o077):
        raise OSError("Account identity key is unavailable")
    data = p.read_bytes()
    key = _windows_identity_key(data, decrypt=True) if os.name == "nt" else data
    if len(key) != 32:
        raise OSError("Account identity key is unavailable")
    for aid, row in legacy:
        _write_identity_file(aid, _key_legacy_row(aid, row, key))
    if create and not new_key:
        _resume_identity_conversion(folder, key)
    return key


def _resume_identity_conversion(folder: Path, key: bytes) -> None:
    """키가 이미 있어도 디스크의 구 지문을 다시 찾아 바꾼다. 끈 슬롯도 예외가 아니다."""
    try:
        if not _validate_managed_dir(folder, "Account identity", root=storage.root()):
            return
        with os.scandir(folder) as entries:
            names = sorted(Path(entry.name).stem for entry in entries if _is_json_filename(entry.name))
    except OSError:
        return
    for aid in names:
        try:
            # 각 파일의 링크/관리 경계 및 내용은 원래의 엄격한 읽기 문에서 검증한다.
            row = _read_identity_file_raw(aid)
            if row.get("schema") == 1:
                _write_identity_file(aid, _key_legacy_row(aid, row, key))
        except (OSError, ValueError, TypeError, AttributeError):
            # 잠긴 한 파일 때문에 나머지 구 지문이나 이미 확인한 계정까지 막지 않는다.
            # 다음 쓰기 경로에서 같은 키로 다시 시도한다. 활성 피어의 판정 자체는 여전히 엄격하다.
            continue


def _key_digest(key: bytes, digest: str) -> str:
    return hmac.new(key, bytes.fromhex(digest), hashlib.sha256).hexdigest()


def _fingerprint(value) -> str:
    # 기존 SHA 지문을 HMAC 입력으로 삼아 원문 없이도 이전 개발판의 증거를 보존한다.
    digest = hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()
    # 요청 하나(`read_scope`) 안에서는 키를 한 번만 연다 - 계정 목록 하나가 지문을 열 번 넘게 짓는다. 범위 밖에서는 늘 파일에서 연다.
    return _key_digest(read_scope.once(("accounts.identity_key", str(directory())), _identity_key), digest)


def _identity_fingerprints(keys: frozenset[tuple[str, str]]) -> list[str]:
    return sorted(_fingerprint(key) for key in keys)


def _identity_state_path(agent_id: str, *, for_write: bool = False) -> Path | None:
    """관리 폴더 안의 등록별 지문/차단 파일. 사용자 CLI 폴더를 열거나 따라가지 않는다."""
    from backend import roster

    if not isinstance(agent_id, str) or not roster._ID_RE.fullmatch(agent_id) or not safepath.plain_name(agent_id):
        raise OSError("Invalid account registration id")
    folder = directory() / ".identity"
    target = safepath.child_entry(folder, agent_id, ".json")
    if target is None:
        raise OSError("Invalid account identity filename")
    found = validate_managed_file_for_delete(folder, target.name, root=storage.root(), label="Account identity")
    return found if found is not None else (target if for_write else None)


def _is_fingerprint(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _valid_fingerprints(values) -> bool:
    return isinstance(values, list) and bool(values) and all(_is_fingerprint(value) for value in values)


def _read_identity_file_raw(agent_id: str) -> dict:
    p = _identity_state_path(agent_id)
    if p is None:
        return {}
    try:
        if p.stat().st_size > 16 * 1024:
            raise ValueError()
        # 화면 읽기에는 잠금 재시도/CLI 탐침을 넣지 않는다. 잠긴 파일은 미확정이다.
        row = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(row, dict) or row.get("schema") not in (1, 2) or not _is_fingerprint(row.get("scope")):
            raise ValueError()
        if set(row) - {"schema", "scope", "verified", "claimed_at", "attempt", "rejected"}:
            raise ValueError()
        if "verified" in row and (not _valid_fingerprints(row["verified"])
                                  or type(row.get("claimed_at")) is not int or row["claimed_at"] <= 0):
            raise ValueError()
        if "claimed_at" in row and "verified" not in row:
            raise ValueError()
        if "attempt" in row and (type(row["attempt"]) is not int or row["attempt"] <= 0):
            raise ValueError()
        if "rejected" in row:
            reject = row["rejected"]
            required = {"keeper", "scope", "keys"}
            if row["schema"] == 2:
                required |= {"attempt", "pending"}
            if (not isinstance(reject, dict) or not required <= set(reject) or set(reject) - required - {"outcome"}
                    or not isinstance(reject["keeper"], str) or not safepath.plain_name(reject["keeper"])
                    or not _is_fingerprint(reject["scope"]) or not _valid_fingerprints(reject["keys"])):
                raise ValueError()
            if row["schema"] == 2 and (type(reject["attempt"]) is not int or reject["attempt"] < 0
                                       or type(reject["pending"]) is not bool):
                raise ValueError()
            if "outcome" in reject and (not isinstance(reject["outcome"], dict)
                    or set(reject["outcome"]) - {"disabled", "cleanup_pending", "removal_failed"}
                    or any(type(v) is not bool for v in reject["outcome"].values())):
                raise ValueError()
    except (ValueError, TypeError, RecursionError):
        raise OSError("Cannot verify saved account identity") from None
    return row


def _key_legacy_row(agent_id: str, row: dict, key: bytes) -> dict:
    row = copy.deepcopy(row)
    row.update(schema=2, scope=_key_digest(key, row["scope"]))
    if "verified" in row:
        row["verified"] = sorted(_key_digest(key, value) for value in row["verified"])
    if "rejected" in row:
        reject = row["rejected"]
        reject.update(scope=_key_digest(key, reject["scope"]),
                      keys=sorted(_key_digest(key, value) for value in reject["keys"]),
                      attempt=row.get("attempt", 0), pending=_pending_marker_target(agent_id) is not None)
    return row


def _read_identity_file(agent_id: str, *, upgrade: bool = False) -> dict:
    row = _read_identity_file_raw(agent_id)
    if row.get("schema") == 1:
        key = _identity_key(create=upgrade)
        if upgrade:
            # 키를 여는 동안 전체 변환이 이 파일을 이미 바꿨을 수도 있다.
            row = _read_identity_file_raw(agent_id)
            if row.get("schema") != 1:
                return row
        row = _key_legacy_row(agent_id, row, key)
        if upgrade:
            _write_identity_file(agent_id, row)
    return row


def _fallback_index(agent_id: str) -> tuple[str, str]:
    return str(directory()), agent_id


def _identity_state(doc: dict, *, upgrade: bool = False) -> dict:
    with _RECENT_LOCK:
        fallback = copy.deepcopy(_REJECTED_FALLBACK.get(_fallback_index(doc["id"])))
    try:
        row = _read_identity_file(doc["id"], upgrade=upgrade)
    except OSError:
        if not fallback or fallback["scope"] != _fingerprint(_claim_scope(doc)):
            raise
        row = {}
    if not row and not fallback:
        return {}
    scope = _fingerprint(_claim_scope(doc))
    row = row if row.get("scope") == scope else {}
    if fallback and fallback["scope"] == scope:
        row = row or {"schema": 2, "scope": scope, **({"attempt": fallback["attempt"]} if fallback["attempt"] else {})}
        row["rejected"] = fallback["rejected"]
    return row


def _write_identity_file(agent_id: str, row: dict) -> None:
    from backend import atomic_io

    p = _identity_state_path(agent_id, for_write=bool(row))
    if p is not None:
        if row:
            atomic_io.write_json(p, row, mode=0o600)
        else:
            atomic_io.unlink(p, missing_ok=True)


def _identity_row(doc: dict, **values) -> dict:
    return {"schema": 2, "scope": _fingerprint(_claim_scope(doc)), **values}


def remember_verified_identity(doc: dict, keys: frozenset[tuple[str, str]] | None, *, new: bool = False) -> None:
    """고유성 확정 뒤에만 비밀 아닌 신원 열쇠의 지문을 내구성 있게 남긴다."""
    if keys is None and not new:
        return
    with _LOCK:
        if keys:
            _identity_key(create=True)
        previous = _read_identity_file(doc["id"], upgrade=True)
        row = {}
        if keys:
            fingerprints = _identity_fingerprints(keys)
            row = _identity_row(doc, verified=fingerprints, claimed_at=time.time_ns())
            if (not new and previous.get("scope") == row["scope"] and not previous.get("rejected")
                    and set(previous.get("verified", [])) & set(fingerprints)):
                # 같은 신원을 갱신해서 읽은 시각과 새로 연결한 시각은 다르다.
                row["claimed_at"] = previous["claimed_at"]
        if row != previous:
            _write_identity_file(doc["id"], row)
        with _RECENT_LOCK:
            _REJECTED_FALLBACK.pop(_fallback_index(doc["id"]), None)


@contextmanager
def registration_identity_write(doc: dict, keys: frozenset[tuple[str, str]] | None, *, new: bool):
    """매니페스트 커밋 전에 소유권을 기록하고 커밋 실패 시 이전 지문을 복원한다."""
    if keys is None and (not new or native_account_vendor(doc) is None):
        yield
        return
    with _LOCK:
        try:
            if keys:
                _identity_key(create=True)
            before = _read_identity_file(doc["id"], upgrade=True)
        except OSError:
            raise AccountVerificationError() from None
        index = _fallback_index(doc["id"])
        with _RECENT_LOCK:
            before_fallback = copy.deepcopy(_REJECTED_FALLBACK.get(index))
        def restore() -> None:
            if _read_identity_file(doc["id"]) != before:
                _write_identity_file(doc["id"], before)
            with _RECENT_LOCK:
                if before_fallback is not None:
                    _REJECTED_FALLBACK[index] = before_fallback
        try:
            remember_verified_identity(doc, keys, new=new)
        except OSError:
            restore()
            raise AccountVerificationError() from None
        try:
            yield
        except Exception:
            from backend import roster

            # 교체가 실제로 커밋된 뒤 오류가 난 경우에는 새 등록의 증거를 보존한다.
            current = roster.get_agent(doc["id"])
            if current is None or repository_edit.version_of(current) != repository_edit.version_of(doc):
                restore()
            raise


def forget_verified_identity(agent_id: str) -> None:
    with _LOCK:
        with _RECENT_LOCK:
            _REJECTED_FALLBACK.pop(_fallback_index(agent_id), None)
        _write_identity_file(agent_id, {})


def note_login_attempt(doc: dict) -> None:
    """실제 로그인 창을 열기 전에 시도 순서를 보존한다. 재시작해도 이전 소유권은 그대로다."""
    if native_account_vendor(doc) is None:
        return
    with _LOCK:
        try:
            _identity_key(create=True)
            row = _identity_state(doc, upgrade=True) or _identity_row(doc)
            row["attempt"] = time.time_ns()
            _write_identity_file(doc["id"], row)
            with _RECENT_LOCK:
                hit = _REJECTED_FALLBACK.get(_fallback_index(doc["id"]))
                if hit is not None:
                    hit["attempt"] = row["attempt"]
        except OSError:
            raise AccountVerificationError() from None


def _confirm_rejected_duplicate(loser: dict, keeper: dict, keys: frozenset[tuple[str, str]], *, pending: bool) -> None:
    """입증된 중복 판단은 디스크 쓰기보다 먼저 수명 제한 없는 메모리 증거로 남긴다."""
    row = _identity_state(loser, upgrade=True) or _identity_row(loser)
    reject = {"keeper": keeper["id"], "scope": _fingerprint(_claim_scope(keeper)),
              "keys": _identity_fingerprints(keys), "attempt": row.get("attempt", 0), "pending": pending}
    with _RECENT_LOCK:
        _REJECTED_FALLBACK[_fallback_index(loser["id"])] = {
            "scope": row["scope"], "attempt": reject["attempt"], "rejected": reject, "dirty": True,
        }


def _remember_rejected_duplicate(loser: dict) -> None:
    """메모리의 확정 차단을 관리 저장소에 옮긴다. 실패해도 차단 자체는 남는다."""
    row = _identity_state(loser, upgrade=True)
    if row and row != _read_identity_file(loser["id"], upgrade=True):
        _write_identity_file(loser["id"], row)
    with _RECENT_LOCK:
        hit = _REJECTED_FALLBACK.get(_fallback_index(loser["id"]))
        if hit and row.get("scope") == hit["scope"] and row.get("rejected") == hit["rejected"]:
            hit["dirty"] = False


def _finish_rejected_duplicate(loser: dict, outcome: dict) -> None:
    index = _fallback_index(loser["id"])
    with _RECENT_LOCK:
        if outcome.get("removed"):
            _REJECTED_FALLBACK.pop(index, None)
            return
        hit = _REJECTED_FALLBACK.get(index)
        if hit is not None:
            hit["rejected"]["outcome"] = {key: bool(outcome.get(key)) for key in ("disabled", "cleanup_pending", "removal_failed")}
            hit["dirty"] = True
    try:
        _remember_rejected_duplicate(loser)
    except OSError as exc:
        import logging
        logging.getLogger("nabla.accounts").warning("could not persist duplicate account outcome (%s)", type(exc).__name__)


def _unwritten_rejections() -> list[tuple[str, str]]:
    root = str(directory())
    with _RECENT_LOCK:
        return [(aid, hit["scope"]) for (base, aid), hit in _REJECTED_FALLBACK.items()
                if base == root and hit.get("dirty", True) and "outcome" in hit["rejected"]]


def _retry_rejected_receipts() -> None:
    """집행 잠금 안에서 확정 영수증의 쓰기를 재시도한다. 비활성 등록도 포함한다."""
    from backend import roster

    for aid, scope in _unwritten_rejections():
        try:
            current = roster.get_agent(aid)
            if current is not None and current.get("id") == aid and _fingerprint(_claim_scope(current)) == scope:
                _remember_rejected_duplicate(current)
        except (OSError, ValueError, TypeError, AttributeError):
            # 아직 저장 불가여도 검증 결과/차단은 유지하고 다음 집행 시 다시 시도한다.
            continue


def retry_rejected_receipts(doc: dict) -> None:
    """로그인 증거가 없는 non-cached 상태 판정에서도 남은 관리 기록을 복구한다."""
    try:
        resume = native_account_vendor(doc) is not None and _validate_managed_dir(
            directory() / ".identity", "Account identity", root=storage.root(),
        )
    except (OSError, ValueError, TypeError, AttributeError):
        resume = False
    if not resume and not _unwritten_rejections():
        return
    try:
        with repository_edit.transaction(), _LOCK:
            if resume:
                try:
                    _identity_key(create=True)
                except OSError:
                    pass
            _retry_rejected_receipts()
    except (OSError, TimeoutError, repository_edit.DocumentConflict):
        pass                    # 덤으로 해 보는 복구다. 잠금을 쓸 수 없어도 상태는 답하고(#895), 저장하는 길은 같은 잠금에서 여전히 거절한다


def recovered_duplicate_outcome(doc: dict) -> dict | None:
    """남아 있는 등록의 확정 중복 영수증을 다시 만든다. 새 로그인 시도에는 옛 영수증을 보내지 않는다."""
    from backend import roster

    try:
        state = _identity_state(doc)
        reject = state.get("rejected")
        if not reject or state.get("attempt", 0) != reject["attempt"]:
            return None
        # 집행 중인 임시 결정은 차단 근거이지만 아직 삭제 실패 영수증은 아니다.
        with _RECENT_LOCK:
            active = _REJECTED_FALLBACK.get(_fallback_index(doc["id"]))
            if active and active["scope"] == state["scope"] and "outcome" not in active["rejected"]:
                return None
        keeper = roster.get_agent(reject["keeper"])
        if keeper is None or reject["scope"] != _fingerprint(_claim_scope(keeper)):
            return None
        saved = reject.get("outcome") or {}
        return {"duplicate_of": {"id": keeper["id"], "name": str(keeper.get("name") or keeper["id"])},
                "removed": False, "disabled": doc.get("enabled") is False,
                **({"cleanup_pending": True} if saved.get("cleanup_pending") else {}),
                **({"removal_failed": True} if reject["pending"] or saved.get("removal_failed") else {})}
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return None


def duplicate_outcome(doc: dict) -> dict | None:
    return recent_duplicate_outcome(doc.get("id")) or recovered_duplicate_outcome(doc)


def _rejected_by(loser: dict, keeper: dict, keys: frozenset[tuple[str, str]], *, repair: bool = False) -> bool:
    reject = _identity_state(loser).get("rejected")
    confirmed = bool(reject and reject["keeper"] == keeper["id"]
                and reject["scope"] == _fingerprint(_claim_scope(keeper))
                and set(reject["keys"]) & set(_identity_fingerprints(keys)))
    if confirmed and repair:
        try:
            _remember_rejected_duplicate(loser)
        except OSError:
            pass  # 저장소가 다시 쓰기 가능해지면 다음 fresh 검증에서 복구한다.
    return confirmed


def _keeper_sort_key(doc: dict, keys: frozenset[tuple[str, str]] = frozenset()) -> tuple:
    """먼저 연결된 신원의 소유자를 우선한다. 증거가 없으면 대기 · 로그인 시도 · 등록 순서로 결정한다."""
    aid = str(doc.get("id") or "")
    is_acct = _claim_scope(doc)[0] != _DEFAULT_CONFIG_SENTINEL
    pending = _pending_marker_target(aid) is not None
    state = _identity_state(doc)
    owns = bool(state.get("verified") and set(state["verified"]) & set(_identity_fingerprints(keys)))
    try:
        imported = datetime.fromisoformat(_claim_scope(doc)[1]).timestamp()
    except (ValueError, OSError, OverflowError):
        imported = float("inf")
    # 로그아웃된 옛 슬롯이 다시 같은 신원으로 들어올 때는 그 사이 확정 연결된
    # 슬롯이 새 소유자다. 조회 시각이 아니라 실제로 신원을 획득한 시각을 쓴다.
    claimed_at = -state["claimed_at"] if owns else 0
    return (pending, bool(state.get("rejected")), not owns, claimed_at, state.get("attempt", 0), is_acct, imported, aid)


def _owns_identity(doc: dict, keys: frozenset[tuple[str, str]]) -> bool:
    """이 등록이 그 신원의 저장된 주인인가 - 읽지 못하면 아니다."""
    try:
        state = _identity_state(doc)
        return bool(not state.get("rejected") and state.get("verified") and set(state["verified"]) & set(_identity_fingerprints(keys)))
    except OSError:
        return False


def _invalidate_folder_identity(vendor: str, folder: Path | str | None) -> None:
    """특정 제공자 폴더의 신원 캐시를 비워 쓰기 경계가 낡은 캐시를 쓰지 않게 한다."""
    from backend.accounts import identity

    if vendor not in ENV_NAMES:
        return
    if folder is None:
        identity.invalidate(vendor, None)
        return
    folder_str = str(folder)
    identity.invalidate(vendor, folder_str)
    try:
        if not leads_to_network(folder_str) and Path(folder_str).resolve() == default_folder(vendor).resolve():
            identity.invalidate(vendor, None)
    except OSError:
        pass


def _invalidate_vendor_peers(vendor: str, *, exclude_agent_id: str | None = None) -> None:
    """같은 제공자의 모든 활성 계정 등록의 신원 캐시를 비운다."""
    from backend import roster

    if vendor not in ENV_NAMES:
        return
    for other in roster.list_agents():
        oid = other.get("id")
        if not oid or oid == exclude_agent_id or other.get("enabled") is False:
            continue
        other_eng = other.get("engine")
        if (isinstance(other_eng, dict) and other_eng.get("wsl_distro")) or roster.is_custom_spec(other):
            continue
        if other.get("runtime") not in (None, "cli"):
            continue
        try:
            if vendor_of(other) != vendor or not _is_account_registration(other, vendor):
                continue
        except (ValueError, OSError, TypeError, AttributeError):
            continue
        _invalidate_agent_identity(other)


def _invalidate_agent_identity(doc: dict | None, *, forget: bool = False) -> None:
    """파괴적 중복 집행 직전, 캐시된 공식 상태 대신 최신 상태를 다시 재게 한다. 마지막 답은 화면과 Chat 의 스위치에 남긴다 - 한 계정의 로그인을 확인하느라 다른
    계정이 꺼지지 않는다(D864). `forget` 은 지운 계정이다 - 그 답까지 버린다."""
    from backend.accounts import identity

    drop = identity.invalidate if forget else identity.expire
    if not isinstance(doc, dict):
        return
    try:
        vendor = vendor_of(doc)
    except (ValueError, OSError, TypeError, AttributeError):
        return
    if vendor not in ENV_NAMES:
        return
    eng = doc.get("engine")
    env = eng.get("env") if isinstance(eng, dict) else None
    is_default = not doc.get("account") and not (isinstance(env, dict) and any(env.get(k) for k in ENV_NAMES.values()))
    if is_default:
        drop(vendor, None)
        return
    acc = describe(doc)
    if acc and acc.get("config_dir"):
        drop(vendor, acc["config_dir"])


def find_duplicate_identity(
    vendor: str,
    keys: frozenset[tuple[str, str]],
    *,
    exclude_agent_id: str | None = None,
    cached_only: bool = False,
    fresh: bool = False,
    enabled_only: bool = True,
) -> dict[str, str] | None:
    """같은 제공자에서 동일한 신원 열쇠(이메일 또는 계정 식별자 교집합)로 이미 연결된 다른 등록을 찾는다."""
    from backend import roster

    if vendor not in ENV_NAMES or not keys:
        return None
    candidates = sorted(_strict_registrations_inventory(), key=lambda doc: _keeper_sort_key(doc, keys))
    for other in candidates:
        oid = other.get("id")
        if not oid or oid == exclude_agent_id:
            continue
        if enabled_only and other.get("enabled") is False:
            continue
        other_eng = other.get("engine")
        if (isinstance(other_eng, dict) and other_eng.get("wsl_distro")) or roster.is_custom_spec(other):
            continue
        try:
            if vendor_of(other) != vendor or not _is_account_registration(other, vendor):
                continue
            other_keys = identity_keys_for_agent(other, cached_only=cached_only, fresh=fresh)
        except (ValueError, OSError, TypeError, AttributeError):
            continue
        if other_keys and (other_keys & keys):
            return {"id": str(oid), "name": str(other.get("name") or oid)}
    return None


def account_uniqueness(
    doc: dict,
    *,
    official: dict | None = None,
    email_hint: str | None = None,
    cached_only: bool = False,
) -> tuple[dict[str, str] | None, bool]:
    """읽기 전용 로그인 판정 `(중복 상대, 확인됨)`. 확인됨은 이 신원의 주인(저장된 지문)만이다 - 새로 온 편은 모든 피어가 답한 뒤 집행 경로가 지문을 적어야 주인이 된다.
    그래서 주인은 아직 답하지 않은 피어를 기다리지 않는다: 한 계정의 상태 명령이 늦거나 로그아웃돼도 다른 계정은 그대로다(D864)."""
    from backend import roster

    if not isinstance(doc, dict) or (doc.get("engine") or {}).get("wsl_distro") or roster.is_custom_spec(doc):
        return None, True
    if doc.get("runtime") not in (None, "cli"):
        return None, True
    try:
        vendor = vendor_of(doc)
    except (ValueError, OSError, TypeError, AttributeError):
        return None, False
    if vendor not in ENV_NAMES or not _is_account_registration(doc, vendor):
        return None, True
    try:
        pending = _pending_marker_target(doc.get("id")) is not None
        saved = _identity_state(doc)
        rejected = bool(saved.get("rejected"))
    except (OSError, ValueError, TypeError, AttributeError):
        return None, False
    try:
        keys, conclusive = _probe_agent_identity(doc, cached_only=cached_only, official=official, email_hint=email_hint)
    except (ValueError, OSError, TypeError, AttributeError):
        recovered = recovered_duplicate_outcome(doc)
        return (recovered["duplicate_of"] if recovered else None), False
    if not conclusive or not keys:
        recovered = recovered_duplicate_outcome(doc) if rejected else None
        if recovered is not None:
            return recovered["duplicate_of"], False
        return None, not pending and not rejected and conclusive and (official or {}).get("auth_method") in ("api_key", "api_key_helper")
    dup, peers_conclusive = _compare_against_enabled_peers(
        vendor, keys, exclude_agent_id=doc.get("id"), fresh=False, cached_only=cached_only, keeper_doc=doc, protect_keeper=True,
        silent=set(),
    )
    # 저장된 소유권 없이 화면의 캐시만 성공으로 표시하면 다음 재시작에 원래 계정을
    # 구별할 수 없다. 집행 경로에서 지문을 기록한 뒤에만 연결됨으로 표시한다.
    try:
        owns = bool(saved.get("verified") and set(saved["verified"]) & set(_identity_fingerprints(keys)))
    except OSError:
        return None, False
    return dup, peers_conclusive and not pending and not rejected and owns


def registration_config_dir(doc: dict | None) -> str:
    """등록 문서의 기준 설정 폴더 지문. 기본 CLI 등록이면 센티넬, 명시적 계정이면 정규화된 로컬 경로, 손상 시 빈 문자열."""
    if not isinstance(doc, dict):
        return ""
    env = (doc.get("engine") or {}).get("env") or {}
    if not doc.get("account") and not any(env.get(k) for k in ENV_NAMES.values()):
        return _DEFAULT_CONFIG_SENTINEL
    account = describe(doc)
    config_dir = account.get("config_dir") if isinstance(account, dict) else None
    if not isinstance(config_dir, str) or not config_dir.strip() or leads_to_network(config_dir):
        return ""
    try:
        return os.path.normcase(str(Path(config_dir).resolve()))
    except OSError:
        return ""


def normalize_expected_config_dir(config_dir: str | None) -> str:
    """로그인 계획의 `env` 에서 뽑은 설정 폴더 문자열을 `registration_config_dir` 와 같은 형식으로 정규화한다."""
    if config_dir is None:
        return _DEFAULT_CONFIG_SENTINEL
    if not isinstance(config_dir, str) or not config_dir.strip() or leads_to_network(config_dir):
        return ""
    try:
        return os.path.normcase(str(Path(config_dir).resolve()))
    except OSError:
        return ""


def is_account_registration(doc: dict, vendor: str) -> bool:
    """이 등록이 제공자/계정 등록인가(설치된 CLI 위에서 도는 역할 특화 커스텀 에이전트가 아닌가).

    - 명시적 `account` 메타 또는 `engine.env.<VENDOR_ENV>` 가 있으면 항상 계정 등록이다.
    - 외부 ACP · 끝점 실행 선언은 네이티브 구독 계정 등록이 아니다.
    - Del · Studio · `POST /api/registry/roster` 로 만든 명시적 커스텀 에이전트(`made_as: custom` · `CUSTOM_ORIGINS` · 명세 v2)만
      설치된 CLI 를 공유하는 커스텀 에이전트로 제외하고, 나머지 기반 · 레거시 등록은 모두 계정 등록으로 본다.
    """
    from backend import roster, usage

    if not isinstance(doc, dict):
        return False
    if isinstance(doc.get("account"), dict):
        return True
    eng = doc.get("engine")
    env = eng.get("env") if isinstance(eng, dict) else None
    if isinstance(env, dict) and bool(env.get(ENV_NAMES.get(vendor, ""))):
        return True
    model_id = eng.get("model_id") if isinstance(eng, dict) else None
    entry = usage._catalog().get(model_id) if isinstance(model_id, str) else None
    if entry and entry.get("adapter") in ("acp", "external"):
        return False
    if roster.is_custom_spec(doc):
        return False
    prov = doc.get("provenance") if isinstance(doc.get("provenance"), dict) else {}
    if prov.get("made_as") == roster.CUSTOM:
        return False
    if prov.get("source") == "form" and prov.get("origin") in roster.CUSTOM_ORIGINS:
        return False
    return True


_is_account_registration = is_account_registration


def native_account_vendor(doc: dict) -> str | None:
    """자동 등록 대상인 이 PC 의 구독 계정만 센다(특화 에이전트와 WSL 은 제외)."""
    from backend import roster

    if doc.get("runtime") not in (None, "cli") or (doc.get("engine") or {}).get("wsl_distro") or roster.is_custom_spec(doc):
        return None
    vendor = vendor_of(doc)
    return vendor if vendor in ENV_NAMES and is_account_registration(doc, vendor) else None


def has_native_account(vendor: str, *, exclude_agent_id: str | None = None) -> bool:
    """관리 등록 파일만 엄격하게 읽어 마지막 계정 여부를 판단한다."""
    try:
        return any(doc.get("id") != exclude_agent_id and native_account_vendor(doc) == vendor
                   for doc in _strict_registrations_inventory())
    except (TypeError, AttributeError, ValueError) as exc:
        raise OSError("Cannot verify local account registrations") from exc


_AUTO_ADOPT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _auto_adopt_marker(vendor: str) -> Path:
    if not isinstance(vendor, str) or not _AUTO_ADOPT_ID.fullmatch(vendor) or not safepath.plain_name(vendor):
        raise ValueError("Unsupported account provider")
    return directory() / ".auto-adopt-excluded" / f"{vendor}.marker"


def auto_adopt_excluded(vendor: str) -> bool:
    """자동 발견만 막는 영속 표지. 사람이 고른 Sign in · Add 는 이 표지를 검사하지 않는다."""
    marker = _auto_adopt_marker(vendor)
    return validate_managed_file_for_delete(
        marker.parent, marker.name, root=storage.root(), label="Automatic registration exclusions",
    ) is not None


def exclude_auto_adopt(vendor: str) -> None:
    from backend import atomic_io

    marker = _auto_adopt_marker(vendor)
    if not auto_adopt_excluded(vendor):
        atomic_io.write_text(marker, "excluded\n")


def restore_auto_adopt(vendor: str) -> None:
    """등록 삭제가 커밋되지 않았을 때 이번 삭제가 만들었던 표지만 거둔다."""
    from backend import atomic_io

    marker = _auto_adopt_marker(vendor)
    if auto_adopt_excluded(vendor):
        atomic_io.unlink(marker, missing_ok=True)


def _same_provider_folder_remediation(doc: dict, prev: dict | None, vendor: str) -> bool:
    """이미 같은 제공자의 로컬 계정 등록이던 문서가 같은 실효 폴더를 유지한 채 비활성(`enabled=False`) 구제 저장되는가."""
    from backend import roster

    if doc.get("enabled") is not False or not isinstance(prev, dict):
        return False
    if prev.get("id") != doc.get("id"):
        return False
    prev_eng = prev.get("engine")
    if (isinstance(prev_eng, dict) and prev_eng.get("wsl_distro")) or roster.is_custom_spec(prev):
        return False
    if prev.get("runtime") not in (None, "cli"):
        return False
    try:
        if vendor_of(prev) != vendor or not is_account_registration(prev, vendor):
            return False
        prev_acc = effective(prev, vendor)
        doc_acc = effective(doc, vendor)
        if not isinstance(prev_acc, dict) or not isinstance(doc_acc, dict):
            return False
        prev_dir, doc_dir = prev_acc.get("config_dir"), doc_acc.get("config_dir")
        if not isinstance(prev_dir, str) or not isinstance(doc_dir, str):
            return False
        if leads_to_network(prev_dir) or leads_to_network(doc_dir):
            return False
        return Path(prev_dir).resolve() == Path(doc_dir).resolve()
    except (ValueError, OSError, TypeError, AttributeError):
        return False


def _inventory_peer_vendor(doc: dict) -> str | None:
    """관리 등록의 손상으로 제공자를 모르면 별개 계정으로 건너뛰지 않는다."""
    engine = doc.get("engine")
    account = doc.get("account")
    if engine is not None and not isinstance(engine, dict):
        raise ValueError("Malformed registration engine")
    if account is not None and not isinstance(account, dict):
        raise ValueError("Malformed account registration")
    if doc.get("runtime") in (None, "cli") and not (
        isinstance(engine, dict) and any(isinstance(engine.get(k), str) and engine[k].strip() for k in ("model_id", "command"))
    ):
        raise ValueError("Cannot verify registration provider")
    provider = vendor_of(doc)
    if isinstance(account, dict) and (account.get("vendor") not in ENV_NAMES or account.get("vendor") != provider):
        raise ValueError("Cannot verify registration provider")
    if provider is None and doc.get("runtime") in (None, "cli"):
        from backend import harness_catalog, model_catalog, usage

        # 쿼터 제공자 표에 없는 CLI 라도 정본 카탈로그에 실제 실행 선언이 있으면 별개로 식별된다.
        # 알려지지 않은 비어 있지 않은 문자열만으로는 다른 제공자라는 증거가 되지 않는다.
        entry = usage._catalog().get(engine.get("model_id"))
        if entry and (entry.get("interface") not in (None, "cli") or model_catalog.endpoint_of(entry) is not None
                      or entry.get("adapter") in ("acp", "external")):
            return None
        command = engine.get("command") or (entry or {}).get("command")
        if isinstance(command, str) and command.strip():
            normalized = ntpath.basename(command).casefold()
            normalized = normalized.removesuffix(".exe").removesuffix(".cmd").removesuffix(".bat").removesuffix(".ps1")
            for row in harness_catalog.rows():
                if normalized in {c.casefold() for c in harness_catalog._commands(row)}:
                    if row["id"] in ENV_NAMES:
                        raise ValueError("Cannot verify registration provider")
                    return row["id"]
        if (entry and entry.get("adapter") not in ENV_NAMES and isinstance(entry.get("command"), str)
                and entry["command"].strip() and command == entry["command"]):
            return None
        # 작성 출처가 명확한 특화 에이전트는 계정 등록이 아니다.
        if not is_account_registration(doc, ""):
            return None
        raise ValueError("Cannot verify registration provider")
    return provider


def assert_unique_enabled_agent(doc: dict, *, prev: dict | None = None, pending_slot: bool = False) -> frozenset[tuple[str, str]] | None:
    """권위 있는 저장 경계(`roster.save_agent`) 안에서 제공자/계정 등록의 폴더 · 활성 신원 고유성을 강제한다.

    - 폴더 고유성은 `enabled=False` 로 새로 저장하거나 폴더 · 제공자를 바꾸는 경우에도 항상 강제한다.
      단, 이미 같은 제공자의 로컬 계정 등록이던 문서의 실효 폴더를 바꾸지 않고 `enabled=False` 로 끄는 구제(remediation) 저장은 막지 않는다.
    - 활성 신원 고유성은 `enabled` 가 참인 저장에서만 검사한다.
    """
    from backend import roster

    if not isinstance(doc, dict):
        return
    eng = doc.get("engine")
    if (isinstance(eng, dict) and eng.get("wsl_distro")) or roster.is_custom_spec(doc):
        return
    if doc.get("runtime") not in (None, "cli"):
        return
    try:
        vendor = vendor_of(doc)
    except (ValueError, OSError, TypeError, AttributeError):
        return
    if vendor not in ENV_NAMES:
        return
    if not is_account_registration(doc, vendor):
        return
    aid = doc.get("id")
    is_disabling = doc.get("enabled") is False
    same_folder_remediation = _same_provider_folder_remediation(doc, prev, vendor)
    with _LOCK:
        if same_folder_remediation:
            return None
        others = []
        try:
            registrations = _strict_registrations_inventory()
        except (OSError, ValueError, TypeError, AttributeError):
            raise AccountVerificationError() from None
        for other in registrations:
            oid = other.get("id")
            if not oid or oid == aid:
                continue
            other_eng = other.get("engine")
            if (isinstance(other_eng, dict) and other_eng.get("wsl_distro")) or roster.is_custom_spec(other):
                continue
            try:
                if _inventory_peer_vendor(other) != vendor:
                    continue
            except (ValueError, OSError, TypeError, AttributeError):
                raise AccountVerificationError() from None
            if not is_account_registration(other, vendor):
                continue
            others.append(other)

        if others and not same_folder_remediation:
            try:
                incoming = effective(doc, vendor)
            except (ValueError, OSError, TypeError, AttributeError):
                incoming = None
            raw_dir = incoming.get("config_dir") if isinstance(incoming, dict) else None
            if isinstance(raw_dir, str) and raw_dir.strip() and not leads_to_network(raw_dir):
                try:
                    resolved = Path(raw_dir).resolve()
                except OSError:
                    resolved = None
                if resolved is not None:
                    for other in others:
                        try:
                            held = effective(other)
                        except (ValueError, OSError, TypeError, AttributeError):
                            continue
                        if held and Path(held["config_dir"]).resolve() == resolved:
                            oid = other.get("id")
                            raise DuplicateAccountError(str(oid), str(other.get("name") or oid))

        if is_disabling:
            return
        # 신규 빈 슬롯은 로그인 대기 등록일 뿐 확정된 신원이 아니다.
        if pending_slot and prev is None and is_pending_signin(aid):
            incoming = effective(doc, vendor)
            if incoming and not _has_entries(Path(incoming["config_dir"])):
                return
        # 단독 기본 등록은 충돌할 피어가 없다. 명시적 폴더는 첫 등록도 확인한다.
        if not any(other.get("enabled") is not False for other in others) and not (
            doc.get("account") or any(((eng or {}).get("env") or {}).get(k) for k in ENV_NAMES.values())
            or (prev is not None and prev.get("enabled") is False)
        ):
            return
        keys, dup, all_conclusive = _fresh_verified_duplicate(vendor, str(aid or ""), doc)
        if dup is not None:
            raise DuplicateAccountError(dup["id"], dup["name"])
        if not all_conclusive:
            raise AccountVerificationError(UNVERIFIED_ACCOUNT_MSG)
        return keys


def _keys_comparable_and_distinct(
    left: frozenset[tuple[str, str]],
    right: frozenset[tuple[str, str]],
) -> bool:
    """두 로그인 신원 집합이 같은 종류의 열쇠(예: 둘 다 email 또는 둘 다 sub)를 하나 이상 공유하면서 교집합이 비어 있을 때만 확정적 비동일로 본다."""
    if not left or not right or (left & right):
        return False
    return bool({kind for kind, _ in left} & {kind for kind, _ in right})


def _compare_against_enabled_peers(
    vendor: str,
    verified_keys: frozenset[tuple[str, str]],
    *,
    exclude_agent_id: str | None = None,
    fresh: bool = True,
    cached_only: bool = False,
    keeper_doc: dict | None = None,
    protect_keeper: bool = False,
    matched_keys: set[tuple[str, str]] | None = None,
    silent: set[str] | None = None,
) -> tuple[dict[str, str] | None, bool]:
    """모든 활성 같은-제공자 계정 피어의 캐시를 비우고 fresh 대조해 `(dup, all_peers_conclusive)` 를 돌려준다. `silent` 를 주면 누구인지 아직 답하지 않은 피어를
    거기에 담고 `all_peers_conclusive` 를 내리지 않는다 - 이미 주인인 계정을 판정하는 자리만 준다. 답했지만 견줄 수 없는 피어는 여전히 내린다."""
    from backend import roster

    if fresh and not cached_only:
        # 피어 필터링/탐침 결과와 무관한 이미 확정된 영수증 복구다.
        _retry_rejected_receipts()
    try:
        candidates = []
        for row in _strict_registrations_inventory():
            if row.get("id") == exclude_agent_id or row.get("enabled") is False:
                continue
            eng = row.get("engine")
            if (isinstance(eng, dict) and eng.get("wsl_distro")) or roster.is_custom_spec(row):
                continue
            if row.get("runtime") not in (None, "cli"):
                continue
            if _inventory_peer_vendor(row) == vendor and _is_account_registration(row, vendor):
                candidates.append((_keeper_sort_key(row, verified_keys), row))
        candidates.sort(key=lambda item: item[0])
        own_rank = _keeper_sort_key(keeper_doc, verified_keys) if protect_keeper and keeper_doc is not None else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None, False
    all_peers_conclusive = True
    for other_rank, other in candidates:
        oid = other.get("id")
        try:
            if fresh:
                _invalidate_agent_identity(other)
            other_keys, peer_conclusive = _probe_agent_identity(other, cached_only=cached_only, fresh=fresh)
        except (ValueError, OSError, TypeError, AttributeError):
            other_keys, peer_conclusive = frozenset(), False
        if peer_conclusive and other_keys and (other_keys & verified_keys):
            if own_rank is not None and own_rank < other_rank:
                continue
            if matched_keys is not None:
                matched_keys.update(other_keys & verified_keys)
            return {"id": str(oid), "name": str(other.get("name") or oid)}, True
        if fresh and peer_conclusive and not other_keys:
            # 확인된 로그아웃에서 다른 슬롯이 같은 신원을 연결할 수 있다. 그 때
            # 옛 소유권도 걷어 다음 재인증/재시작에서 과거 소유자가 이기지 않게 한다.
            try:
                state = _identity_state(other)
                if state.get("verified") and set(state["verified"]) & set(_identity_fingerprints(verified_keys)):
                    remember_verified_identity(other, frozenset())
            except (OSError, ValueError, TypeError, AttributeError):
                all_peers_conclusive = False
        if not peer_conclusive or (other_keys and not _keys_comparable_and_distinct(verified_keys, other_keys)):
            # 등록 자체는 읽혔고 해당 신원의 중복으로 이미 차단된 슬롯만 예외다.
            # 화면 영수증의 만료나 재시작은 이 차단을 풀지 않는다.
            try:
                if keeper_doc is not None and _rejected_by(other, keeper_doc, verified_keys, repair=fresh):
                    continue
            except (OSError, ValueError, TypeError, AttributeError):
                pass
            if silent is not None and not peer_conclusive:
                silent.add(str(oid))
                continue
            # 이메일 전용 vs sub 전용처럼 비교 가능한 공통 열쇠 종류가 없으면 서로 다른 계정이라 단정할 수 없다
            all_peers_conclusive = False
    return None, all_peers_conclusive


def _fresh_verified_folder_duplicate(
    vendor: str,
    folder: Path | str,
    *,
    exclude_agent_id: str | None = None,
) -> tuple[frozenset[tuple[str, str]], dict[str, str] | None, bool]:
    """폴더 기준 쓰기 경계(register · relink)에서 대상 폴더와 활성 피어의 캐시를 비우고 최신 신원으로 대조한다."""
    try:
        _retry_rejected_receipts()
        _identity_key(create=True)
        _invalidate_folder_identity(vendor, folder)
        verified_keys, self_conclusive = _probe_identity_for_folder(vendor, folder, cached_only=False, fresh=True)
    except (ValueError, OSError, TypeError, AttributeError):
        return frozenset(), None, False
    if not self_conclusive or not verified_keys:
        return frozenset(), None, self_conclusive
    dup, all_peers_conclusive = _compare_against_enabled_peers(vendor, verified_keys, exclude_agent_id=exclude_agent_id)
    return verified_keys, dup, all_peers_conclusive


def _fresh_verified_duplicate(
    vendor: str,
    agent_id: str,
    doc: dict,
    *,
    protect_keeper: bool = False,
    matched_keys: set[tuple[str, str]] | None = None,
    silent: set[str] | None = None,
) -> tuple[frozenset[tuple[str, str]], dict[str, str] | None, bool]:
    """대상 계정과 모든 활성 상대 계정의 신원 캐시를 비우고 최신 상태로 재검증한다.

    반환값 `(verified_keys, dup, all_peers_conclusive)`:
    - `dup` 이 있으면 확정 중복이다.
    - `dup` 이 `None` 일 때 `all_peers_conclusive` 가 참이어야만 모든 활성 피어와 충돌하지 않음이 확정된 것이며,
      하나라도 상태 조회 실패 · 미확정 · 비교 불가능한 열쇠 종류(email 전용 vs sub 전용)이면 미확정(`False`)이다. `silent` 를 주면 앞의 둘은 거기에 담긴다.
    """
    try:
        _retry_rejected_receipts()
        _identity_key(create=True)
        _invalidate_agent_identity(doc)
        verified_keys, self_conclusive = _probe_agent_identity(doc, cached_only=False, fresh=True)
    except (ValueError, OSError, TypeError, AttributeError):
        return frozenset(), None, False
    if not self_conclusive or not verified_keys:
        return frozenset(), None, self_conclusive
    dup, all_peers_conclusive = _compare_against_enabled_peers(
        vendor, verified_keys, exclude_agent_id=agent_id, keeper_doc=doc, protect_keeper=protect_keeper,
        matched_keys=matched_keys, silent=silent,
    )
    return verified_keys, dup, all_peers_conclusive


@repository_edit.serialized
def enforce_unique_account(
    agent_id: str,
    *,
    official: dict | None = None,
    email_hint: str | None = None,
    fresh: bool = False,
    expected_version: str | None = None,
    expected_config_dir: str | None = None,
    require_signed_in: bool = False,
) -> dict | None:
    """백엔드 단일 잠금 안에서 계정 고유성을 집행한다.

    - 호출부가 넘긴 상태 증거(`official` · `email_hint`)는 반드시 `expected_version` · `expected_config_dir` 와 대조해
      등록이 바뀌지 않았을 때만 받아들이며, 파괴적 삭제 직전에는 현재 디스크/공식 상태로 한 번 더 재검증한다.
    - 신규 대기 슬롯(`.pending/<id>`)이 이미 연결된 계정과 같은 신원으로 로그인되면 백엔드가 그 신규 슬롯을 즉시 삭제한다.
      두 신규 슬롯이 동시에 같은 계정으로 로그인해도 먼저 들어온 쪽이 상대 슬롯을 확정(승격)하고 자기 자신만 제거해 둘 다 사라지지 않는다.
    - 기존 확정 계정이 재인증 등으로 이미 연결된 계정과 충돌하면 삭제하지 않고 비활성화해 기존 설정을 보존하며, 최근 중복 결과를 기록해
      뒤따르는 상태 조회가 안내를 놓치지 않게 한다.
    - 충돌이 없는 신규 대기 슬롯이 로그인에 성공하면 확정 계정으로 승격한다.
    """
    from backend import roster

    with _LOCK:
        doc = roster.get_agent(agent_id)
        unverified = {"duplicate_of": None, "removed": False, "disabled": False, "unverified": True}
        if doc is None:
            return recent_duplicate_outcome(agent_id) or unverified
        current_version = repository_edit.version_of(doc)
        current_config_dir = registration_config_dir(doc)
        if expected_version is not None and current_version != expected_version:
            return unverified
        if expected_config_dir is not None and current_config_dir != expected_config_dir:
            return unverified
        if expected_version is None or expected_config_dir is None:
            official = None
            email_hint = None

        if (doc.get("engine") or {}).get("wsl_distro") or roster.is_custom_spec(doc):
            return None
        if doc.get("runtime") not in (None, "cli"):
            return None
        try:
            vendor = vendor_of(doc)
        except (ValueError, OSError, TypeError, AttributeError):
            return unverified
        if vendor not in ENV_NAMES or not _is_account_registration(doc, vendor):
            return None

        disabled = doc.get("enabled") is False
        # 최근 결과로 일찍 답하거나 이번 탐침이 실패해도 이전 확정 결과의 쓰기는 재시도한다.
        _retry_rejected_receipts()
        recent = recent_duplicate_outcome(agent_id)
        known_failure = recent is not None and ((disabled and recent.get("disabled")) or recent.get("removal_failed"))
        try:
            _identity_key(create=True)
        except OSError:
            return recent if known_failure else unverified
        if known_failure:
            # 제거와 비활성화가 모두 실패해 등록이 그대로여도 검증된 중복 영수증은 보존한다.
            return recent
        recovered = recovered_duplicate_outcome(doc)

        try:
            self_pending = isinstance(doc.get("account"), dict) and _pending_marker_target(agent_id) is not None
        except OSError:
            return recovered or unverified
        try:
            keys, self_conclusive = _probe_agent_identity(
                doc, cached_only=False, fresh=fresh, official=official, email_hint=email_hint,
            )
        except (ValueError, OSError, TypeError, AttributeError):
            return recovered or unverified
        if not self_conclusive:
            return recovered or unverified
        if not keys:
            # 로그인이라고 표시하려던 응답과 실제 로그아웃 증거가 어긋나면 확인을 보류한다.
            if require_signed_in and (official or {}).get("auth_method") not in ("api_key", "api_key_helper"):
                return recovered or unverified
            try:
                remember_verified_identity(doc, keys)
            except OSError:
                return unverified
            return None

        silent: set[str] = set()
        dup, all_conclusive = (None, False) if fresh or self_pending else _compare_against_enabled_peers(
            vendor, keys, exclude_agent_id=agent_id, fresh=False, keeper_doc=doc, silent=silent,
        )
        matched_keys: set[tuple[str, str]] = set()
        if fresh or self_pending or dup is not None:
            silent.clear()
            keys, dup, all_conclusive = _fresh_verified_duplicate(vendor, agent_id, doc, matched_keys=matched_keys, silent=silent)
            if not keys:
                return recovered or unverified
        if dup is None:
            # 답하지 않은 피어는 이 신원의 주인만 기다리지 않는다 - 새로 온 편은 모두가 답해야 연결된다
            if not all_conclusive or (silent and (self_pending or recovered or not _owns_identity(doc, keys))):
                return recovered or unverified
            try:
                remember_verified_identity(doc, keys)
                if self_pending:
                    _clear_pending_signin(agent_id)
            except OSError:
                return unverified
            clear_recent_duplicate(agent_id)
            return None

        if disabled:
            if recovered and recovered["duplicate_of"]["id"] == dup["id"]:
                return recovered
            return {"duplicate_of": dup, "removed": False, "disabled": True}

        dup_id = dup["id"]

        def report_duplicate(
            target_id: str, existing: dict, *, removed: bool, disabled: bool,
            cleanup_pending: bool = False, removal_failed: bool = False,
        ) -> dict:
            _record_recent_duplicate(target_id, existing, removed=removed, disabled=disabled,
                                     cleanup_pending=cleanup_pending, removal_failed=removal_failed)
            return {"duplicate_of": existing, "removed": removed, "disabled": disabled,
                    **({"cleanup_pending": True} if cleanup_pending else {}),
                    **({"removal_failed": True} if removal_failed else {})}

        def remaining_managed_registration(target_id: str) -> dict | None:
            # 링크나 손상된 관리 경로를 다시 읽거나 따라가지 않는다.
            files = (
                validate_managed_file_for_delete(
                    roster.roster_dir(), f"{target_id}.json", root=storage.registry_dir(), label="Roster",
                ),
                validate_managed_file_for_delete(
                    directory(), f"{target_id}.json", root=storage.root(), label="Accounts",
                ),
            )
            if not any(p is not None for p in files):
                return None
            current = roster.get_agent(target_id)
            if current is None:
                raise OSError("Cannot read remaining account registration")
            return current

        def disable_duplicate(
            target: dict, existing: dict, *, cleanup_pending: bool = False, removal_failed: bool = False,
        ) -> dict:
            target_id = target["id"]
            try:
                roster.save_agent({**target, "enabled": False}, base_version=repository_edit.version_of(target))
            except Exception as exc:  # noqa: BLE001 — 실패 자체도 중복 영수증으로 돌려준다.
                import logging
                logging.getLogger("nabla.accounts").warning("could not disable duplicate account (%s)", type(exc).__name__)
                # 쓰기가 끝난 뒤 오류가 났을 수 있다. 안전한 등록의 실제 값만 성공 증거로 삼는다.
                try:
                    current = remaining_managed_registration(target_id)
                except Exception:  # noqa: BLE001 — 읽을 수도 없으면 성공을 단정하지 않는다.
                    current = None
                if current is None or current.get("enabled") is not False:
                    return report_duplicate(target_id, existing, removed=False, disabled=False,
                                            cleanup_pending=cleanup_pending, removal_failed=removal_failed)
                cleanup_pending = True
            try:
                if (storage.app_settings().get("chat_defaults") or {}).get("agent") == target_id:
                    storage.save_app_settings({"chat_defaults": {"agent": None}})
            except (OSError, ValueError, TimeoutError) as exc:
                import logging
                logging.getLogger("nabla.accounts").warning("could not clear disabled account default (%s)", type(exc).__name__)
                cleanup_pending = True
            return report_duplicate(target_id, existing, removed=False, disabled=True,
                                    cleanup_pending=cleanup_pending, removal_failed=removal_failed)

        def remove_or_disable(target_id: str, existing: dict) -> dict:
            recent = recent_duplicate_outcome(target_id)
            if recent and recent.get("removal_failed") and recent["duplicate_of"].get("id") == existing["id"]:
                return recent
            try:
                result = roster.delete_agent(target_id)
            except (roster.AgentNotDeleted, OSError) as exc:
                cleanup_pending = isinstance(exc, roster.AgentDeleteIncomplete)
                try:
                    current = remaining_managed_registration(target_id)
                except Exception:  # noqa: BLE001 — 안전하게 읽지 못한 등록도 실패 영수증을 남긴다.
                    return report_duplicate(target_id, existing, removed=False, disabled=False,
                                            cleanup_pending=cleanup_pending, removal_failed=True)
                if current is not None:
                    return disable_duplicate(current, existing, removal_failed=True,
                                             cleanup_pending=cleanup_pending)
                result = {"deleted": True, "cleanup_pending": True}
            cleanup_pending = bool(result.get("cleanup_pending"))
            return report_duplicate(target_id, existing, removed=True, disabled=False, cleanup_pending=cleanup_pending)

        try:
            other = remaining_managed_registration(dup_id)
            if other is None or not matched_keys:
                return unverified
            self_is_keeper = _keeper_sort_key(doc, keys) < _keeper_sort_key(other, keys)
            keeper, loser = (doc, other) if self_is_keeper else (other, doc)
            loser_pending = _pending_marker_target(loser["id"]) is not None
        except (OSError, ValueError, TypeError, AttributeError):
            return unverified

        # 상태 조회를 먼저 한 편이 아니라 이미 그 신원을 가진 편을 보존한다.
        keeper_info = {"id": keeper["id"], "name": str(keeper.get("name") or keeper["id"])}
        # 삭제와 비활성화가 모두 실패해도 이미 확인한 중복 슬롯의 차단은 남긴다.
        try:
            _confirm_rejected_duplicate(loser, keeper, frozenset(matched_keys), pending=loser_pending)
        except OSError:
            return unverified
        try:
            _remember_rejected_duplicate(loser)
        except OSError as exc:
            import logging
            logging.getLogger("nabla.accounts").warning("could not persist duplicate account decision (%s)", type(exc).__name__)
        outcome = (remove_or_disable(loser["id"], keeper_info) if loser_pending
                   else disable_duplicate(loser, keeper_info))
        _finish_rejected_duplicate(loser, outcome)
        keeper_keys, remaining_dup, all_conclusive = _fresh_verified_duplicate(
            vendor, keeper["id"], keeper, protect_keeper=True,
        )
        keeper_verified = bool(keeper_keys and remaining_dup is None and all_conclusive)
        if keeper_verified:
            try:
                remember_verified_identity(keeper, keeper_keys)
                if _pending_marker_target(keeper["id"]) is not None:
                    _clear_pending_signin(keeper["id"])
            except OSError as exc:
                # 삭제 결과는 이미 확정됐다. 생존 슬롯은 대기로 남겨 다음 확인에서 승격한다.
                import logging
                logging.getLogger("nabla.accounts").warning("could not promote surviving account (%s)", type(exc).__name__)
                keeper_verified = False
            else:
                clear_recent_duplicate(keeper["id"])
        if not self_is_keeper:
            return outcome
        return None if keeper_verified else unverified


def _is_reparse_or_link(target: Path) -> bool:
    """심볼릭 링크 · Windows junction · 미분류 reparse point 를 fail-closed 로 판정한다."""
    from backend import hostpath

    info = os.lstat(target)
    if stat.S_ISLNK(info.st_mode):
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if reparse_flag and (getattr(info, "st_file_attributes", 0) & reparse_flag):
        return True
    return bool(hostpath._is_link(target))


def _link_removal_kind(entry: Path) -> str | None:
    """링크 대상은 따라가지 않고 끊을 수 있는 링크 종류만 확인한다."""
    try:
        info = os.lstat(entry)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode):
        return "symlink"
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if reparse_flag and (getattr(info, "st_file_attributes", 0) & reparse_flag):
        try:
            os.readlink(entry)
        except OSError as exc:
            raise OSError("Refusing to remove unclassified reparse point in managed storage") from exc
        if not stat.S_ISDIR(info.st_mode):
            raise OSError("Refusing to remove non-directory reparse point in managed storage")
        return "junction"
    raise OSError("Refusing to traverse link in managed storage")


def _unlink_link_only(entry: Path) -> None:
    """링크 · junction 자체만 끊는다. 미분류 reparse point 는 따라가지 않는다."""
    kind = _link_removal_kind(entry)
    if kind is None:
        return
    if kind == "symlink":
        try:
            entry.unlink()
        except OSError:
            if stat.S_ISDIR(os.lstat(entry).st_mode):
                os.rmdir(entry)
            else:
                raise
    else:
        os.rmdir(entry)


def _check_remove_tree(dir_path: Path) -> None:
    """삭제 전에 메타데이터만 검사한다. 파일·링크는 하나도 바꾸지 않는다."""
    try:
        info = os.lstat(dir_path)
    except FileNotFoundError:
        return
    if _is_reparse_or_link(dir_path):
        _link_removal_kind(dir_path)
        return
    if not stat.S_ISDIR(info.st_mode):
        return
    for entry in dir_path.iterdir():
        _check_remove_tree(entry)


def _safe_remove_tree(dir_path: Path) -> None:
    """Nabla 격리 홈 안의 슬롯 디렉터리만 정리한다. 링크 · junction 대상은 절대 내려가지 않고, 모든 삭제 실패를 상위로 보고한다."""
    try:
        if _is_reparse_or_link(dir_path):
            raise OSError("Refusing to traverse a link or reparse point in managed storage")
    except FileNotFoundError:
        return
    try:
        entries = list(dir_path.iterdir())
    except FileNotFoundError:
        return
    for entry in entries:
        try:
            is_link = _is_reparse_or_link(entry)
        except FileNotFoundError:
            continue
        if is_link:
            _unlink_link_only(entry)
            continue
        try:
            info = os.lstat(entry)
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(info.st_mode):
            _safe_remove_tree(entry)
        else:
            try:
                entry.unlink()
            except FileNotFoundError:
                pass
    try:
        os.rmdir(dir_path)
    except FileNotFoundError:
        pass


def _is_json_filename(name: str) -> bool:
    """Windows 에서는 `Path.glob('*.json')` 과 동일하게 대소문자 무관으로 `.json` 확장자를 매칭한다."""
    return name.lower().endswith(".json") if os.name == "nt" else name.endswith(".json")


def _validate_managed_dir(folder: Path, label: str, *, root: Path | None = None) -> bool:
    """관리 디렉터리가 존재할 때 링크 · Windows junction · reparse point · 비디렉터리 · 루트 이탈이 없는지 `lstat` 으로 검증한다.

    디렉터리가 아직 없으면 `False`, 안전하게 존재하면 `True`, 경계 위반이면 `OSError` 를 올린다.
    """
    if root is not None:
        try:
            rel = folder.relative_to(root)
        except ValueError:
            rel = None
        if rel is not None:
            cur = root
            for part in (None, *rel.parts):
                if part is not None:
                    cur = cur / part
                try:
                    info = os.lstat(cur)
                except FileNotFoundError:
                    return False
                if _is_reparse_or_link(cur) or not stat.S_ISDIR(info.st_mode):
                    raise OSError(f"{label} directory cannot be a link or non-directory")
            if not safepath.inside(root, folder):
                raise OSError(f"{label} directory escaped managed root")
            if leads_to_network(folder):
                raise OSError(f"{label} directory points to a network path")
            return True
    try:
        info = os.lstat(folder)
    except FileNotFoundError:
        return False
    if _is_reparse_or_link(folder) or not stat.S_ISDIR(info.st_mode):
        raise OSError(f"{label} directory cannot be a link or non-directory")
    if leads_to_network(folder):
        raise OSError(f"{label} directory points to a network path")
    return True


def validate_managed_file_for_delete(
    folder: Path,
    filename: str,
    *,
    root: Path | None = None,
    label: str,
    missing_ok: bool = True,
) -> Path | None:
    """삭제 대상 관리 파일이 링크 · junction · 비정규 파일 · 관리 루트 이탈 없이 안전한지 검증한다."""
    if not safepath.plain_name(filename):
        raise OSError(f"Invalid managed filename '{filename}' in {label}")
    if not _validate_managed_dir(folder, label, root=root):
        if missing_ok:
            return None
        raise OSError(f"{label} directory is missing")
    raw_p = safepath.child_entry(folder, filename)
    if raw_p is None:
        raise OSError(f"Invalid managed filename in {label}")
    try:
        info = os.lstat(raw_p)
    except FileNotFoundError:
        if missing_ok:
            return None
        raise
    if _is_reparse_or_link(raw_p):
        raise OSError(f"Refusing to access link or reparse point at '{filename}' in {label}")
    if not stat.S_ISREG(info.st_mode):
        raise OSError(f"Managed {label} path '{filename}' is not a regular file")
    if not safepath.inside(folder, raw_p):
        raise OSError(f"Managed {label} path '{filename}' escaped {label} directory")
    if root is not None:
        try:
            folder.relative_to(root)
        except ValueError:
            pass
        else:
            if not safepath.inside(root, raw_p):
                raise OSError(f"Managed {label} path '{filename}' escaped managed root")
    return raw_p


def _scan_json_entries(folder: Path, label: str, *, root: Path | None = None) -> list[Path]:
    """`Path.glob()` 대신 `os.scandir()` 로 폴더 스캔 오류와 링크 · junction · 비정규 항목을 숨기지 않고 `.json` 항목만 열거한다."""
    if not _validate_managed_dir(folder, label, root=root):
        return []
    paths: list[Path] = []
    with os.scandir(folder) as it:
        for entry in it:
            if not _is_json_filename(entry.name):
                continue
            p = Path(entry.path)
            try:
                entry_info = os.lstat(p)
            except FileNotFoundError:
                continue
            if _is_reparse_or_link(p):
                raise OSError(f"Refusing to read linked registration '{entry.name}' in {label}")
            if not stat.S_ISREG(entry_info.st_mode):
                raise OSError(f"Non-regular registration entry '{entry.name}' in {label}")
            if not safepath.inside(folder, p):
                raise OSError(f"Registration entry '{entry.name}' escaped {label} directory")
            paths.append(p)
    paths.sort(key=lambda p: p.name)
    return paths


def _is_billing_only_doc(doc: object) -> bool:
    """`declare_billing` 이 만든 과금 선언 전용 문서(`{"id": ..., "billing": ...}`)인가."""
    return (
        isinstance(doc, dict)
        and set(doc) == {"id", "billing"}
        and isinstance(doc.get("id"), str)
        and bool(doc["id"])
        and doc.get("billing") in ("subscription", "metered", "local")
    )


def _billing_declaration_to_remove(agent_id: str) -> Path | None:
    """삭제 대상 등록의 과금 선언 전용 파일(`config/agent-accounts/<id>.json`)을 안전 경계 안에서 검증해 돌려준다.

    - 파일이 없거나 명시적 계정 매니페스트(`account` 객체 보유) 자체이면 `None` 을 돌려준다(명시적 매니페스트는 `roster.delete_agent` 가 직접 삭제).
    - 링크 · reparse point · 비정규 파일 · 손상/ID 불일치 · 디렉터리 이탈 경로는 `resolve()` 로 따라가기 전에 fail-closed(`OSError`)로 거절한다.
    """
    from backend import roster

    if not isinstance(agent_id, str) or not roster._ID_RE.fullmatch(agent_id) or not safepath.plain_name(agent_id):
        return None
    base = directory()
    if not _validate_managed_dir(base, "Accounts", root=storage.root()):
        return None
    raw_p = safepath.child_entry(base, agent_id, ".json")
    if raw_p is None:
        raise OSError("Invalid billing declaration filename")
    try:
        info = os.lstat(raw_p)
    except FileNotFoundError:
        return None
    if _is_reparse_or_link(raw_p):
        raise OSError(f"Refusing to remove link or reparse point at '{raw_p.name}'")
    if not stat.S_ISREG(info.st_mode):
        raise OSError(f"Managed billing declaration path '{raw_p.name}' is not a regular file")
    if not safepath.inside(base, raw_p):
        raise OSError(f"Managed billing declaration path '{raw_p.name}' escaped accounts directory")
    try:
        doc = json.loads(raw_p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise OSError(f"Cannot read managed billing declaration '{raw_p.name}': {exc}") from exc
    if _is_billing_only_doc(doc) and doc.get("id") == agent_id:
        return raw_p
    if isinstance(doc, dict) and doc.get("id") == agent_id and isinstance(doc.get("account"), dict):
        return None
    raise OSError(f"Unexpected account file '{raw_p.name}' during billing declaration cleanup")


def check_billing_declaration_cleanup(agent_id: str) -> None:
    """격리 저장소 정리 전에 해당 ID 의 과금 선언 전용 파일이 안전하게 정리 가능한지 사전 검증한다."""
    with _LOCK:
        _billing_declaration_to_remove(agent_id)


def clear_billing_declaration(agent_id: str) -> None:
    """삭제되는 등록의 과금 선언 전용 파일(`config/agent-accounts/<id>.json`)만 안전하게 제거한다."""
    from backend import atomic_io

    with _LOCK:
        target = _billing_declaration_to_remove(agent_id)
        if target is not None:
            atomic_io.unlink(target, missing_ok=True)


def _strict_registrations_inventory() -> list[dict]:
    """계정 신원 고유성 판정과 격리 저장소 정리를 위한 엄격한 등록 목록.

    `roster.list_agents()` 와 달리 디렉터리 스캔 오류, 읽을 수 없거나 깨진 JSON, 파일명-ID 불일치,
    로스터와 계정 저장소 사이의 중복 ID 를 모두 `OSError` 로 올려 fail-closed 로 중단한다.
    파일명-ID 가 일치하는 과금 선언 전용 파일(`{id, billing}`)만 정상적으로 건너뛴다.
    """
    from backend import roster

    out: list[dict] = []
    seen_ids: set[str] = set()

    for p in _scan_json_entries(roster.roster_dir(), "Roster", root=storage.registry_dir()):
        try:
            doc = roster._read_agent(p)
        except (OSError, ValueError) as exc:
            raise OSError(f"Cannot read roster registration '{p.name}' during managed cleanup") from exc
        if not isinstance(doc, dict) or not isinstance(doc.get("id"), str) or not doc["id"]:
            raise OSError(f"Malformed roster registration '{p.name}' during managed cleanup")
        if doc["id"] != p.stem:
            raise OSError(f"Roster registration id mismatch in '{p.name}' during managed cleanup")
        if doc["id"] in seen_ids:
            raise OSError(f"Duplicate roster registration id '{doc['id']}' during managed cleanup")
        out.append(doc)
        seen_ids.add(doc["id"])

    for p in _scan_json_entries(directory(), "Accounts", root=storage.root()):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise OSError(f"Cannot read account registration '{p.name}' during managed cleanup") from exc
        if not isinstance(doc, dict) or not isinstance(doc.get("id"), str) or not doc["id"]:
            raise OSError(f"Malformed account registration '{p.name}' during managed cleanup")
        if doc["id"] != p.stem:
            raise OSError(f"Account registration id mismatch in '{p.name}' during managed cleanup")
        # 파일명-ID 일치를 확인한 뒤, 과금 선언 전용 파일(`declare_billing`)만 소유권 검사에서 제외한다
        if _is_billing_only_doc(doc):
            continue
        if not isinstance(doc.get("account"), dict):
            raise OSError(f"Malformed account manifest '{p.name}' during managed cleanup")
        if doc["id"] in seen_ids:
            raise OSError(f"Ambiguous duplicate registration id '{doc['id']}' across roster and accounts during managed cleanup")
        out.append(doc)
        seen_ids.add(doc["id"])

    return out


def _cleanup_account_target(doc: dict) -> dict | None:
    """격리 저장소 정리 대상 계정 정보(`vendor` · `config_dir`)를 검증해 돌려준다.

    - 명시적 `account` 매니페스트 또는 제공자별 `engine.env.<VENDOR_ENV>` 폴더를 가진 로컬 CLI 레거시 계정 등록만 대상이다.
    - 대상이 아닌 등록(기본 프로필 · WSL · 비-CLI · 타 제공자)은 `None` 을 돌려준다.
    - 대상 등록의 경로가 손상되었거나 네트워크/격리 홈 내부 등 안전 경계를 위반하면 `OSError` 를 올려 fail-closed 로 중단한다.
    """
    if not isinstance(doc, dict):
        return None
    raw_account = doc.get("account")
    if raw_account is not None:
        try:
            account = validate(raw_account)
        except (ValueError, TypeError, OSError) as exc:
            raise OSError(f"Cannot safely validate managed account path: {exc}") from exc
        if account["vendor"] not in _ISOLATED_PREFIX:
            raise OSError("Cannot safely clean managed storage for unknown vendor")
        return account
    eng = doc.get("engine")
    if isinstance(eng, dict) and eng.get("wsl_distro"):
        return None
    if doc.get("runtime") not in (None, "cli"):
        return None
    env = eng.get("env") if isinstance(eng, dict) else None
    if not isinstance(env, dict) or not any(env.get(k) for k in ENV_NAMES.values()):
        return None
    try:
        vendor = vendor_of(doc)
    except (ValueError, TypeError, OSError, AttributeError) as exc:
        raise OSError(f"Cannot safely identify vendor for legacy account cleanup: {exc}") from exc
    if vendor not in _ISOLATED_PREFIX:
        return None
    if not env.get(ENV_NAMES[vendor]):
        return None
    try:
        account = effective(doc, vendor)
    except (ValueError, TypeError, OSError, AttributeError) as exc:
        raise OSError(f"Cannot safely validate managed account path: {exc}") from exc
    if not account or not isinstance(account.get("config_dir"), str):
        raise OSError("Cannot safely resolve managed account path for legacy account cleanup")
    return account


def _is_macos_system_alias(part: Path) -> bool:
    """macOS(`darwin`)가 OS 차원에서 두는 최상위 시스템 별칭(`/tmp -> private/tmp`, `/var -> private/var`)만 좁게 허용한다."""
    if sys.platform != "darwin":
        return False
    raw = str(part)
    if raw not in ("/tmp", "/var"):
        return False
    try:
        target = os.readlink(part)
    except OSError:
        return False
    expected = f"private{raw}"
    return target in (expected, f"/{expected}")


def _validate_isolated_storage_root(isolated: Path) -> Path | None:
    """격리 홈 루트(`cli_home_path()`)와 모든 조상 디렉터리에 링크 · Windows junction · reparse point · 네트워크 경로가 없는지 검증한다."""
    if not isolated.is_absolute():
        raise OSError("Managed isolated storage path must be absolute")
    if leads_to_network(isolated):
        raise OSError("Managed isolated storage points to a network path")
    # 루트에서 아래로 한 구성요소씩 `lstat` 으로 내려가 조상 junction · symlink 가 정리를 외부 경로로 돌리지 못하게 막는다
    for part in reversed((isolated, *isolated.parents)):
        if part == part.parent:
            continue
        try:
            info = os.lstat(part)
        except FileNotFoundError:
            return None
        if _is_reparse_or_link(part):
            if _is_macos_system_alias(part):
                continue
            raise OSError(f"Managed isolated storage ancestor '{part.name}' cannot be a link or reparse point")
        if not stat.S_ISDIR(info.st_mode):
            raise OSError(f"Managed isolated storage path component '{part.name}' is not a directory")
    return isolated.resolve()


def _isolated_cleanup_targets(agent_id: str, doc: dict) -> list[Path]:
    """Nabla 관리 격리 홈에서 공유하지 않는 계정 슬롯만 찾는다. 삭제는 하지 않는다."""
    from backend.executor.adapters.isolation import cli_home_path

    account = _cleanup_account_target(doc)
    if account is None:
        return []
    vendor = account["vendor"]
    resolved_cfg = Path(account["config_dir"]).resolve()
    # 다른 남은 등록이 같은 폴더를 가리키면 격리 사본을 지우지 않는다.
    # 읽을 수 없거나 손상된 등록 파일이 있으면 소유권을 단정할 수 없으므로 fail-closed 로 중단한다.
    for other in _strict_registrations_inventory():
        if other.get("id") == agent_id:
            continue
        other_eng = other.get("engine")
        if isinstance(other_eng, dict) and other_eng.get("wsl_distro"):
            continue
        if other.get("runtime") not in (None, "cli"):
            continue
        raw_other_account = other.get("account")
        if raw_other_account is not None and not isinstance(raw_other_account, dict):
            raise OSError("Cannot verify managed storage ownership of another account registration")
        if isinstance(raw_other_account, dict):
            raw_vendor = raw_other_account.get("vendor")
            if isinstance(raw_vendor, str) and raw_vendor in ENV_NAMES and raw_vendor != vendor:
                continue
            if raw_vendor != vendor:
                raise OSError("Cannot verify managed storage ownership of another account registration")
        else:
            try:
                other_vendor = vendor_of(other)
            except (ValueError, TypeError, OSError, AttributeError) as exc:
                raise OSError("Cannot verify vendor of another registration before cleaning managed storage") from exc
            if other_vendor != vendor:
                continue
        try:
            other_acc = effective(other, vendor)
        except (ValueError, TypeError, OSError, AttributeError) as exc:
            raise OSError(f"Cannot verify shared managed storage ownership for '{other.get('id')}': {exc}") from exc
        if not other_acc or not isinstance(other_acc.get("config_dir"), str):
            raise OSError(f"Cannot verify shared managed storage folder for '{other.get('id')}'")
        other_resolved = Path(other_acc["config_dir"]).resolve()
        if other_resolved == resolved_cfg:
            return []

    isolated = cli_home_path()
    isolated_resolved = _validate_isolated_storage_root(isolated)
    if isolated_resolved is None:
        return []

    digest = hashlib.sha256(os.fsencode(str(resolved_cfg))).hexdigest()[:16]
    prefix = f"{_ISOLATED_PREFIX[vendor]}-account-{digest}-"
    targets = []
    for child in list(isolated.iterdir()):
        if not child.name.startswith(prefix):
            continue
        try:
            is_link = _is_reparse_or_link(child)
        except FileNotFoundError:
            continue
        if is_link:
            _link_removal_kind(child)
            targets.append(child)
            continue
        try:
            if not stat.S_ISDIR(os.lstat(child).st_mode):
                continue
        except FileNotFoundError:
            continue
        if not child.resolve().is_relative_to(isolated_resolved):
            raise OSError("Managed isolated slot path escaped isolated storage")
        targets.append(child)
    return targets


def check_isolated_storage_cleanup(agent_id: str, doc: dict) -> None:
    """커밋 전에는 소유권과 링크 경계를 확인할 뿐 격리 사본이나 로그인 세션을 건드리지 않는다."""
    for target in _isolated_cleanup_targets(agent_id, doc):
        _check_remove_tree(target)


def cleanup_isolated_storage(agent_id: str, doc: dict) -> None:
    """등록 삭제 커밋 뒤에만 호출한다. 사용자 프로필은 건드리지 않고 Nabla 격리 사본만 정리한다.

    로그인 세션 회수나 파일 정리가 실패하면 호출부가 커밋 이후의 정리 실패로 보고한다.
    커밋 전 검사 결과로 삭제하지 않고 현재 소유권·경계를 다시 확인한다.
    """
    from backend.terminal import registry as term_registry

    term_registry.close_login(agent_id)
    for target in _isolated_cleanup_targets(agent_id, doc):
        try:
            is_link = _is_reparse_or_link(target)
        except FileNotFoundError:
            continue
        if is_link:
            _unlink_link_only(target)
        else:
            _safe_remove_tree(target)


def finish_deleted_account(agent_id: str, doc: dict) -> None:
    """매니페스트 삭제 뒤 공식 상태 캐시를 정리한다. 대기 표지는 커밋 전에 정리했다.

    기본 계정은 경로를 읽거나 해석할 필요 없이 기본 캐시 열쇠만 비운다.
    """
    _invalidate_agent_identity(doc, forget=True)
