"""CLI 의 공식 로그인 상태 명령(D198, D696).

모델을 부르지 않는 가벼운 확인이다. 계정 등록이면 그 폴더를 문서화된 env(`CLAUDE_CONFIG_DIR` · `CODEX_HOME`)로 주고, 기본
등록이면 env 를 바꾸지 않는다 — 그 에이전트가 실제로 도는 환경 그대로 묻는다(기본 Claude 의 `~/.claude.json` 위치를 옮기지 않는다, D173).

- Claude: 종료 코드는 로그인이면 0, 아니면 1 이고 JSON 의 `loggedIn` · `authMethod` · `email` · `orgName` · `subscriptionType`
  을 읽는다(https://code.claude.com/docs/en/cli-reference). 둘이 어긋난 답은 믿지 않는다.
- Codex: 종료 코드(0 = 로그인)와, 출력(표준 출력이 비었으면 표준 오류)의 첫 줄에 있는 **로그인 방식 구절 둘** - `Logged in using ChatGPT`(구독) · `Logged in using an API key`(종량) - 만 대조한다
  (Nebula N1 design §6.2). 출력에는 API 키의 가린 꼬리가 실릴 수 있어 구절 밖의 글자는 읽은 즉시 버린다 - 남기지도 기록하지도 않는다. 구절이 맞지 않으면(판이 바뀌었다) 방식을 모르는 것이고
  비용 문은 그것을 종량으로 다룬다. 이 두 구절은 공식 문서의 표현이다 - 이 PC 의 CLI 를 돌려 확인한 값이 아니다.
- Cursor: `cursor-agent status --format json` 에서 `isAuthenticated` 와 로그인한 경우의 `userInfo.email` 을 읽는다.

자격 파일(`.credentials.json` · `auth.json`)은 열지 않는다 — stat 으로 바뀐 시각 · 크기만 보고 캐시를 다시 잴 때를 정한다(로그인이
끝나면 그 파일이 생기거나 바뀐다). CLI 가 없거나 시간이 넘거나 답이 이상하면 None 이고, 호출부는 예전 규칙(파일 존재 · 프로필의
메일)으로 내려간다. 결과에는 로그인 여부 · 메일 · 조직 이름 · 플랜 · 로그인 방식 · 잰 시각만 남고 CLI 출력 원문은 남지 않는다.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Any, Optional

VENDORS = ("claude", "codex", "cursor")
#: 계정 폴더의 환경 이름 - `store.ENV_NAMES` 와 같은 표다(Kimi 는 계정을 받지만 공식 상태 명령이 없어 `VENDORS` 밖이다, D721)
_ENV = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "kimi": "KIMI_CODE_HOME"}
_STAMP_FILE = {"claude": ".credentials.json", "codex": "auth.json"}
# 로그아웃으로 잰 답만 깨우는 파일 - Claude 는 로그인할 때 설정 파일(`.claude.json`)을 고쳐 쓰고, 자격을 OS 의 자격 증명 저장소에 두면 `.credentials.json`
# 은 생기지 않는다(2026-11-28 이 PC: 로그인된 계정 폴더 여럿에 그 파일이 없다). 설정 파일은 도는 세션마다 바뀌어(활성 계정은 30초 전이었다) 로그인된 답의
# 캐시는 깨지 않는다. 상태 명령은 빈 폴더에서 처음 한 번 이 파일을 만들고 그 뒤로는 다시 쓰지 않는다(같은 날 세 번 잰 나노초 시각 · 크기가 같았다)
_PENDING_FILE = {"claude": ".claude.json"}
_ARGV = {"claude": ("auth", "status", "--json"), "codex": ("login", "status"),
         "cursor": ("status", "--format", "json")}
_TTL = 600.0           # 로그인된 신원은 잘 안 바뀐다 — 자격 파일 stamp 가 바뀌면 그 전에라도 다시 잰다
_TTL_PENDING = 20.0    # 로그인 전이거나 메일을 아직 모를 때 — 로그인 직후의 반쯤 쓴 상태를 오래 들지 않는다
_FRESH_FLOOR = 10.0    # `fresh`(로그인 폴링 · Rescan)도 이보다 자주 CLI 를 띄우지 않는다 — auth_probe 의 바닥과 같다
_FRESH_FLOOR_PENDING = 2.5   # 로그아웃으로 잰 답의 `fresh` 바닥 - 로그인 카드의 3초 폴링이 매번 다시 재어 브라우저에서 마친 로그인을 바로 본다
_TIMEOUT = 15.0
_PATIENT_TIMEOUT = 45.0   # 기다리는 판정이 없는 확인(`availability.background_reads`)의 상한 - 바쁜 PC 의 늦은 답을 버리고 다시 묻지 않게(`availability._AUTH_PROBE_PATIENT_TIMEOUT` 과 같다)
_FAILED_TTL = 30.0     # 못 물은 답(시간 초과 · 이상한 답)도 잠깐 기억한다 — 상태 조회마다 15초씩 기다리지 않게. 30초는 T3 Code 가 실패한 확인을 다시 하는 간격이다
_CACHE_MAX = 64
# 문서의 `authMethod` 값 — 밖의 값은 모름으로 둔다
_METHODS = frozenset({"none", "claude.ai", "oauth_token", "api_key", "api_key_helper", "third_party"})
_guard = Lock()
_locks: dict[str, Lock] = {}
_generation = 0
_key_generation: dict[str, int] = {}     # 열쇠마다의 세대 - 한 계정을 다시 재게 하는 일이 다른 계정의 도는 확인까지 버리지 않게(D864)
# 파일 하나의 (바뀐 시각, 크기) · 없으면 None
_FileStamp = Optional[tuple[int, int]]
# (자격 파일, 로그아웃으로 잰 답만 보는 파일들) - `_stamp`
_Stamp = tuple[_FileStamp, Optional[tuple[_FileStamp, ...]]]
# 열쇠 → (잰 시각(monotonic), stamp, 값). 값은 `_parse_*` 의 모양에 잰 시각(`checked_at`)을 더한 것이다. 세 칸의 꼴은 `roster_api._official_age` 가 읽는다
_cache: dict[str, tuple[float, _Stamp, dict[str, Any]]] = {}
# 열쇠 → (못 물은 시각, 그때의 stamp) — `_FAILED_TTL` 안에서는 다시 띄우지 않고 모름이다(자격 파일이 바뀌면 바로 다시 묻는다)
_failed: dict[str, tuple[float, _Stamp]] = {}
# 다시 재야 하는 칸(`expire`) - 엄격한 읽기에는 없는 답이고 `last_answer` 에는 아직 마지막 답이다
_due: set[str] = set()
# 마지막 답 뒤로 물음이 실패해 온 칸(`failing`) - 화면은 이때만 오래된 답을 거둔다. 잠자기에서 깬 PC 의 여덟 시간 된 답은 아직 다시 묻지 않은 답일 뿐이다(D864)
_failing: set[str] = set()


def clear_cache() -> None:
    global _generation
    with _guard:
        _generation += 1
        _cache.clear()
        _failed.clear()
        _due.clear()
        _failing.clear()


def _default_folder(vendor: str) -> Path:
    """기본 등록이 실제로 쓰는 폴더 — 서버 env 의 값, 없으면 CLI 의 기본 자리."""
    if vendor == "cursor":
        return Path.home()
    from backend.accounts import store

    return Path(os.environ.get(_ENV[vendor]) or store.default_folder(vendor))


def _file_stamp(path: Path) -> _FileStamp:
    from backend import usage
    from backend.accounts import store

    if usage._blocked_network_path(path) or store.leads_to_network(path):
        return None
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _stamp(vendor: str, folder: Path, *, default: bool = False) -> _Stamp:
    """(자격 파일의 (바뀐 시각, 크기), 로그아웃으로 잰 답만 보는 파일들의 (바뀐 시각, 크기)). 파일을 열지 않는다 - stat 만 한다.
    기본 등록의 Claude 는 홈의 `.claude.json` 도 본다 - 설정 폴더를 env 로 주지 않으면 CLI 가 그 자리에 쓴다."""
    name = _STAMP_FILE.get(vendor)
    creds = _file_stamp(folder / name) if name else None
    extra = _PENDING_FILE.get(vendor)
    if extra is None:
        return creds, None
    files = [folder / extra]
    if default and not os.environ.get(_ENV[vendor]):
        files.append(Path.home() / extra)
    return creds, tuple(_file_stamp(path) for path in files)


def _matches(hit: Optional[tuple[float, _Stamp, dict[str, Any]]], stamp: _Stamp) -> bool:
    """캐시 칸이 지금 파일들과 맞는가 - 자격 파일은 늘 보고, 로그아웃으로 잰 답은 설정 파일도 본다(로그인이 그 파일을 고쳐 쓴다)."""
    if not hit:
        return False
    (creds, pending), value = hit[1], hit[2]
    return creds == stamp[0] and (value["logged_in"] is True or pending == stamp[1])


def executable(vendor: str) -> str:
    return "cursor-agent" if vendor == "cursor" else vendor


def _key(vendor: str, target: Path, *, account: bool) -> str:
    return f"{vendor}:{'account' if account else 'default'}:{os.path.normcase(os.path.abspath(target))}"


def _drop(vendor: str, folder: Optional[str], *, keep_last: bool) -> None:
    if vendor not in VENDORS:
        return
    target = Path(folder) if folder else _default_folder(vendor)
    with _guard:
        for account in (False, True):
            key = _key(vendor, target, account=account)
            _key_generation[key] = _key_generation.get(key, 0) + 1
            _failed.pop(key, None)
            if keep_last and key in _cache:
                _due.add(key)
            else:
                _cache.pop(key, None)
                _due.discard(key)
                _failing.discard(key)


def invalidate(vendor: str, folder: Optional[str] = None) -> None:
    """같은 계정 폴더를 보는 기본 등록과 추가 등록의 옛 상태를 함께 비운다 - 로그인 · 로그아웃 · 계정 삭제처럼 옛 답이 더는 그 계정의 것이 아닌 자리다."""
    _drop(vendor, folder, keep_last=False)


def expire(vendor: str, folder: Optional[str] = None) -> None:
    """다음 엄격한 읽기가 그 자리에서 다시 재게 한다. `invalidate` 와 달리 마지막 답(`last_answer`)은 남는다(D864) - 이미 연결된 계정을 다시 확인하는 자리가
    부른다. 그 확인이 바쁜 PC 에서 답을 못 받아도, 다른 계정의 로그인 확인에 딸려 온 것이어도, 그 계정이 꺼지지 않는다."""
    _drop(vendor, folder, keep_last=True)


def _patience() -> float:
    from backend import availability

    return _PATIENT_TIMEOUT if availability.background_only() else _TIMEOUT


def _run_status(vendor: str, exe: str, folder: Optional[Path]) -> subprocess.CompletedProcess:
    """공식 상태 명령 한 번 — 테스트의 봉인 지점이다(tests/conftest.py). `folder` 가 None 이면 env 를 바꾸지 않는다."""
    from backend.executor.adapters.cli_common import clean_env, no_browser_env, run_sync

    env = no_browser_env(clean_env())
    if folder is not None:
        env[_ENV[vendor]] = str(folder)
    # 작업 폴더는 계정 폴더(없으면 홈) — 서버의 작업 폴더(레포)의 프로젝트 설정이 답을 바꾸지 않게.
    cwd = folder if folder is not None and folder.is_dir() else Path.home()
    return run_sync([exe, *_ARGV[vendor]], timeout=_patience(), env=env, cwd=cwd)


def _parse_claude(stdout: str, returncode: int) -> Optional[dict[str, Any]]:
    from backend import usage

    try:
        doc = json.loads(stdout)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("loggedIn"), bool):
        return None
    logged_in = doc["loggedIn"]
    if logged_in != (returncode == 0):        # 문서의 계약(0 = 로그인)과 어긋난 답은 믿지 않는다
        return None
    method = doc.get("authMethod")
    return {"logged_in": logged_in,
            "auth_method": method if method in _METHODS else None,
            "email": usage._email_of(doc.get("email")) if logged_in else None,
            "org": usage._clean_text(doc.get("orgName"), 120) if logged_in else None,
            "plan": usage._plan_text(doc.get("subscriptionType")) if logged_in else None}


#: Codex 가 `codex login status` 첫 줄에 쓰는 로그인 방식 구절 → 방식 이름. 이 구절 앞부분만 대조하고 그 뒤(가린 키 꼬리 따위)는 읽지 않는다
_CODEX_METHODS = (("Logged in using ChatGPT", "chatgpt"), ("Logged in using an API key", "api_key"))


def _codex_method(*streams: Any) -> Optional[str]:
    """출력(표준 출력, 비었으면 표준 오류)의 첫 줄이 알려진 방식 구절로 시작하는가 - 이름 하나만 돌려주고 출력은 아무 데도 남기지 않는다. 구절이 아니면 None."""
    for text in streams:
        first = (text if isinstance(text, str) else "").lstrip()[:64]          # 구절은 짧다 - 그 뒤의 글자는 슬라이스 밖이라 여기서 끊긴다
        if not first:
            continue
        for phrase, name in _CODEX_METHODS:
            if first.startswith(phrase):
                return name
        return None                                                              # 비지 않은 첫 스트림이 구절이 아니면 모름이다
    return None


def _parse_codex(returncode: int, stdout: Any = None, stderr: Any = None) -> Optional[dict[str, Any]]:
    if returncode not in (0, 1):
        return None
    method = _codex_method(stdout, stderr) if returncode == 0 else None
    return {"logged_in": returncode == 0, "auth_method": method, "email": None, "org": None, "plan": None}


def _parse_cursor(stdout: str, returncode: int) -> Optional[dict[str, Any]]:
    from backend.owner_identity import normalize_email

    try:
        doc = json.loads(stdout)
    except (TypeError, ValueError, RecursionError):
        return None
    signed_in = doc.get("isAuthenticated") if isinstance(doc, dict) else None
    if type(signed_in) is not bool or returncode not in ((0,) if signed_in else (0, 1)):
        return None
    user = doc.get("userInfo")
    email = normalize_email(user.get("email")) if signed_in and isinstance(user, dict) else None
    return {"logged_in": signed_in, "auth_method": None, "email": email, "org": None, "plan": None}


def _age(hit: tuple[float, _Stamp, dict[str, Any]]) -> float:
    """답의 나이(초) - 단조 시각과 벽시계(`checked_at`) 가운데 큰 쪽이다. 잠자기 동안 단조 시계가 멈추는 OS 에서도 깬 뒤의 첫 읽기가 다시 묻게 한다(D864)."""
    age = time.monotonic() - hit[0]
    try:
        return max(age, (datetime.now() - datetime.fromisoformat(str(hit[2].get("checked_at") or ""))).total_seconds())
    except (TypeError, ValueError):
        return age


def _ttl(vendor: str, value: dict[str, Any]) -> float:
    if not value["logged_in"]:
        return _TTL_PENDING
    settled = vendor != "claude" or value["email"] or value["auth_method"] not in (None, "claude.ai")
    return _TTL if settled else _TTL_PENDING


def _seat(vendor: str, folder: Optional[str]) -> Optional[tuple[Optional[Path], Path, str]]:
    """(계정 폴더 - 기본 등록이면 None, 실제로 보는 폴더, 캐시 열쇠). 물을 수 없는 등록이면 None."""
    from backend import usage
    from backend.accounts import store

    if vendor not in VENDORS or (vendor == "cursor" and folder is not None) or usage._mock_sealed():
        return None
    if folder is not None:
        if not isinstance(folder, str) or not usage._clean_text(folder, 1024) or usage._blocked_network_path(folder):
            return None
        path: Optional[Path] = Path(folder)
        if not path.is_absolute() or store.leads_to_network(path):
            return None
        target = path
    else:
        path, target = None, _default_folder(vendor)
        if usage._blocked_network_path(str(target)) or store.leads_to_network(target):
            return None
    return path, target, _key(vendor, target, account=path is not None)


def last_answer(vendor: str, folder: Optional[str] = None) -> Optional[dict[str, Any]]:
    """마지막으로 들은 "로그인됨" 답 - 다음 답이 올 때까지 화면과 Chat 의 계정 스위치가 읽는다(D864). 없으면 None 이고 명령을 띄우지 않는다.

    CLI 는 토큰을 갱신할 때마다 자격 파일을 새로 쓴다. 그 순간 답을 버리면 로그인된 계정이 상태 명령이 답할 때까지(바쁜 PC 에서 수십 초) 꺼진다. T3 Code 처럼
    마지막 답을 두고 뒤에서 다시 잰다. 로그아웃으로 잰 답과, 있던 자격 파일이 사라진 답은 주지 않는다 - 그때는 모름이다. **비용 문(`spend_gate`)은 이 답을
    읽지 않는다** - 모름은 종량이라는 규칙(D165)은 `status` 가 그대로 지킨다."""
    seat = _seat(vendor, folder)
    hit = _cache.get(seat[2]) if seat else None
    if seat is None or hit is None or hit[2]["logged_in"] is not True:
        return None
    path, target, _ = seat
    if hit[1][0] is not None and _stamp(vendor, target, default=path is None)[0] is None:
        return None
    return dict(hit[2])


def status(vendor: str, folder: Optional[str] = None, *, cached_only: bool = False,
           fresh: bool = False) -> Optional[dict[str, Any]]:
    """공식 로그인 상태 `{logged_in, auth_method, email, org, plan, checked_at}`. 모르면 None.

    `folder` 는 계정 폴더(None 이면 기본 등록 — env 를 바꾸지 않는다). `cached_only` 는 CLI 를 띄우지 않고 캐시만 본다(채팅 ·
    러너 · 캐시 사용량 경로) — 자격 파일이 그 뒤로 바뀌었으면 모름이다. `fresh` 는 TTL 을 무시하되 `_FRESH_FLOOR`(로그아웃으로 잰 답은
    `_FRESH_FLOOR_PENDING`)보다 자주 재지 않는다.
    """
    from backend import harness_catalog

    seat = _seat(vendor, folder)
    if seat is None:
        return None
    path, target, key = seat
    stamp = _stamp(vendor, target, default=path is None)

    def usable(hit) -> bool:
        if key in _due or not _matches(hit, stamp):
            return False
        age = _age(hit)
        if fresh:
            return age < (_FRESH_FLOOR if hit[2]["logged_in"] is True else _FRESH_FLOOR_PENDING)
        return age < _ttl(vendor, hit[2])

    hit = _cache.get(key)
    if cached_only:
        return dict(hit[2]) if key not in _due and _matches(hit, stamp) else None
    if usable(hit):
        return dict(hit[2])

    def failed_recently() -> bool:
        miss = _failed.get(key)
        return bool(miss and miss[1] == stamp and time.monotonic() - miss[0] < _FAILED_TTL)

    def generation() -> tuple[int, int]:
        return _generation, _key_generation.get(key, 0)

    def remember_failure() -> None:
        with _guard:
            if started != generation():
                return
            if len(_failed) >= _CACHE_MAX:
                _failed.clear()
            _failed[key] = (time.monotonic(), stamp)
            _failing.add(key)

    if failed_recently():
        return None
    with _guard:
        lock = _locks.setdefault(key, Lock())
    # 뒤의 확인은 느린 명령을 오래 쥔다 - 그 답을 기다리는 판정도 제 상한까지만 기다리고, 넘기면 못 물은 것과 같다
    if not lock.acquire(timeout=_patience()):
        return None
    try:
        hit = _cache.get(key)          # 기다리는 동안 다른 요청이 쟀으면 그 값을 쓴다
        if usable(hit):
            return dict(hit[2])
        if failed_recently():
            return None
        exe = harness_catalog.installed_path(executable(vendor))
        if not exe or (path is not None and not path.is_dir()):
            return None
        with _guard:
            started = generation()
        try:
            done = _run_status(vendor, exe, path)
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
            remember_failure()
            return None
        if vendor == "cursor":
            value = _parse_cursor(done.stdout, done.returncode)
        elif vendor == "claude":
            value = _parse_claude(done.stdout, done.returncode)
        else:
            value = _parse_codex(done.returncode, done.stdout, done.stderr)
        done = None                       # 출력 원문은 여기서 놓는다 - 결과에는 구절이 고른 방식 이름만 남는다
        if value is None:
            remember_failure()
            return None
        value["checked_at"] = datetime.now().isoformat(timespec="seconds")
        with _guard:
            if started != generation():
                return None
            if len(_cache) >= _CACHE_MAX:
                _cache.clear()
                _due.clear()
                _failing.clear()
            # 잰 뒤가 아니라 재기 **전**의 stamp 로 둔다 — 도는 사이 로그인이 끝났으면 다음 조회가 다시 잰다
            _cache[key] = (time.monotonic(), stamp, value)
            _due.discard(key)
            _failing.discard(key)
        return dict(value)
    finally:
        lock.release()


def target(doc: dict[str, Any], catalog: Optional[dict[str, dict]] = None,
           *, include_cursor: bool = False) -> Optional[tuple[str, Optional[str]]]:
    """로컬 CLI 등록의 (벤더, 계정 폴더). 폴더 None 은 기본 등록이다. WSL · 다른 런타임 · 손상된 등록은 None.

    `catalog` 는 호출부가 이미 읽은 모델 표다 — 넘겨받으면 다시 읽지 않는다(`usage.agent_identity` 의 호출 계약 그대로)."""
    from backend import usage
    from backend.accounts import store

    try:
        if (doc.get("engine") or {}).get("wsl_distro") or doc.get("runtime") not in (None, "cli"):
            return None
        vendor = usage._provider_id(doc, usage._catalog() if catalog is None else catalog)
        if vendor not in VENDORS:
            return None
        if vendor == "cursor":
            env = (doc.get("engine") or {}).get("env") or {}
            return (vendor, None) if include_cursor and not env else None
        folder = store.launch_env(doc, vendor).get(_ENV[vendor])
    except (ValueError, OSError, TypeError, AttributeError):
        return None
    return vendor, (folder or None)


def for_agent(doc: dict[str, Any], *, cached_only: bool = False, fresh: bool = False) -> Optional[dict[str, Any]]:
    """에이전트 한 편의 공식 로그인 상태. 지원하는 명령이 없으면 None."""
    found = target(doc, include_cursor=True)
    return status(found[0], found[1], cached_only=cached_only, fresh=fresh) if found else None


def failing_for_agent(doc: dict[str, Any]) -> bool:
    """마지막 답 뒤로 이 편의 상태 명령이 답을 못 해 왔는가."""
    found = target(doc, include_cursor=True)
    seat = _seat(*found) if found else None
    return seat is not None and seat[2] in _failing


def last_for_agent(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    """에이전트 한 편의 `last_answer`."""
    found = target(doc, include_cursor=True)
    return last_answer(*found) if found else None
