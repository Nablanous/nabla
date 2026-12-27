"""에이전트 한 편의 상태 스냅숏 — 설치 · 인증 · 가용성을 한 자리에서 판정한다(채팅 엔진의 `ServerProvider` 스냅숏과 같은 모양).

예전에는 같은 판정을 `roster_api._logged_in`(카드) · `harness_catalog.scan`(스캔) · `availability.cached_available`(실행 전 점검)이 서로 다른 규칙으로
계산했다. 화면 · 실행 전 점검 · 스캔은 이 모듈에서 같은 증거를 읽는다.

## 규칙

- **서버가 끝낸 로그인이 먼저다**(`ended_sign_ins`). 공식 상태 명령은 이 PC 에 저장된 로그인만 보므로, 서버가 거둬들인 것을 모르고 "로그인됨" 이라 답한다.
- **증거 순서**(옛 `roster_api._logged_in` 그대로): 계정 등록의 자격 파일(`credentials_ref`) 이 프로브 캐시를 대신한다 → 공식 상태 명령
  (`claude auth status` · `codex login status` · `cursor-agent status`, `accounts.identity`) → 선언된 로그인 확인 명령(`auth_probe`) →
  `auth_file` → 모름. 엔드포인트 행은 로그인이 아니라 키 변수다(`endpoint_key`). Nabla 가 키를 넘겨 띄우는 하네스도 키다(`harness_key`, D880).
- **설치 · 판 확인 · 종료 코드는 인증 근거가 아니다.** 사람이 누른 Probe(`last_probe`)와 실행 파일의 존재는 `auth` 를 `authenticated` 로
  만들지 않는다 — 로그인을 확인하는 명령의 답이나 자격 파일만이 근거다. `auth.source` 가 어떤 근거가 판정했는지 데이터로 싣는다.
- **실패는 예외가 아니라 데이터다.** 판정 중의 오류는 `availability: "unavailable"` · `unavailable_reason: "status_error"` 로 돌아온다.
- **"안 됐다" 와 "모른다" 는 다르다.** 답을 못 받은 확인은 `unknown` 이고, 화면 읽기(`screen`)는 파일 추측으로 내려가 단정하지 않는다(D642).

## 목적(`purpose`)

| 값 | 쓰는 곳 | 읽기 |
|---|---|---|
| `screen` | 화면의 상태 읽기(카드 · Chat 픽커 · Setup 띠) | 서브프로세스 없이 캐시만, 낡은 답은 표시 상한까지(`stale_ok`) |
| `cached` | 후보 · 프로필 판정 | 서브프로세스 없이 정상 TTL 안의 답만 |
| `preflight` | 뒤 계산 · 판정 | 캐시 수명이 지났으면 그 자리에서 다시 잰다 |
| `fresh` | 로그인 창의 확인 | 프로브 캐시의 바닥(10초)을 넘긴 답을 다시 잰다 |

값(토큰 · 키 · 자격 원문)은 어디에도 싣지 않는다 — 근거의 **종류**와 판정만 싣는다.
"""
from __future__ import annotations

import os
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from backend import credentials, harness_acp, harness_catalog, roster

Purpose = Literal["screen", "cached", "preflight", "fresh"]
AuthState = Literal["authenticated", "unauthenticated", "unknown"]
AuthSource = Literal["account", "official", "server", "auth_probe", "auth_file", "endpoint_key", "harness_key", "none"]
Availability = Literal["available", "unavailable", "unknown"]
# 가용성이 아니라고 말하는 이유 — 기계가 읽는 낱말이다(화면 문구는 부르는 쪽이 짓는다)
UnavailableReason = Literal["not_installed", "install_unknown", "signed_out", "key_missing", "key_name_missing",
                            "account_invalid", "status_error", "model_disabled"]

_OFFICIAL_MAX_STALE = 1800.0          # 공식 상태의 옛 답을 화면에 쓰는 상한(초) - 캐시 수명(600초)의 세 배. 그 뒤로는 확인 안 됨(모름)이다

PURPOSES: frozenset[str] = frozenset({"screen", "cached", "preflight", "fresh"})

# dsh 런타임의 기본 키 이름 — manifest 가 이름을 안 적었을 때만 쓴다(dsh 의 기본 프로바이더)
_DSH_DEFAULT_KEY = "DEEPSEEK_API_KEY"

# 프로필 폴더를 쓰는 벤더의 로그인 판정 파일(D640) — 카탈로그의 `auth_file` 은 기본 폴더 아래를 가리킨다. 로그인 창은 그 등록의 프로필 변수(없으면 서버 환경의
# 같은 변수)가 가리키는 폴더에 쓰므로(`agent_login._PROFILE_ENV`) 판정도 같은 파일을 그 폴더에서 찾는다 - 기본 폴더를 보면 로그인해도 카드가 바뀌지 않는다.
# 값: 하네스 행 id → (프로필 변수, 기본 폴더). Claude Code · Codex 는 계정 판정(`accounts.identity`)이 이미 그 폴더를 묻는다.
# Hermes 는 없다 - 판정할 파일 · 명령이 카탈로그에 없어(`hermes auth` 는 자격 풀 메뉴) 로그인 여부를 모른다(None)가 그대로다.
_PROFILE_AUTH = {"kimi": ("KIMI_CODE_HOME", "~/.kimi-code")}


@dataclass(frozen=True)
class AuthStatus:
    status: AuthState
    source: AuthSource
    checked_at: Optional[str] = None             # 공식 상태 명령의 답을 잰 시각, `server` 면 로그인이 끝난 것을 안 시각

    @property
    def logged_in(self) -> Optional[bool]:
        """옛 세 값 판정(`True` · `False` · `None`) - 기존 응답 칸 `logged_in` 이 이것이다."""
        return {"authenticated": True, "unauthenticated": False}.get(self.status)


@dataclass(frozen=True)
class AuthEvidence:
    """인증 판정 하나와 그 판정이 본 공식 답(준비 점 · 조직 이름이 같은 답을 읽는다 - 다시 묻지 않는다)."""
    auth: AuthStatus
    official: Optional[dict[str, Any]] = None
    error: Optional[str] = None                  # 판정 자체가 실패한 이유(`account_invalid`) - 예외 대신 데이터


@dataclass(frozen=True)
class AgentStatus:
    agent_id: str
    purpose: Purpose
    installed: Optional[bool]                    # None = 아직 못 쟀다(한 번도 안 훑은 WSL)
    path: Optional[str]
    auth: AuthStatus
    key: dict[str, Any]                          # `{key, key_name, key_path}` - 키 런타임만 의미가 있다
    availability: Availability
    unavailable_reason: Optional[UnavailableReason]
    checked_at: str
    official: Optional[dict[str, Any]] = None    # 직렬화하지 않는다(이메일 · 조직은 `usage.agent_identity` 가 따로 싣는다)

    model_disabled: bool = False

    @property
    def logged_in(self) -> Optional[bool]:
        return self.auth.logged_in

    def public(self) -> dict[str, Any]:
        """화면 응답에 얹는 모양 - 경로 · 키 이름 · 공식 답은 응답의 기존 칸이 이미 나르므로 여기서는 판정만 싣는다."""
        return {"installed": self.installed, "auth": asdict(self.auth), "availability": self.availability,
                "unavailable_reason": self.unavailable_reason, "checked_at": self.checked_at,
                "model_disabled": self.model_disabled}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _state(value: Optional[bool]) -> AuthState:
    return "unknown" if value is None else ("authenticated" if value else "unauthenticated")


# ── 설치 ──────────────────────────────────────────────────────────────────

def installation(doc: dict[str, Any], *, cached_only: bool, entry: Optional[dict[str, Any]] = None) -> tuple[Optional[bool], Optional[str]]:
    """`(installed, path)` - HTTP 런타임은 깔 것이 없어 참, WSL 편은 그 배포판의 마지막 훑기(아직 없으면 모름), 그 밖은
    `harness_catalog.installed_path`(`resolve_exe` 로 `.cmd` shim 을 푼다 - 실행과 같은 규칙)."""
    cmd = (doc.get("engine") or {}).get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        cmd = (entry or {}).get("command")
    cmd = cmd.strip() if isinstance(cmd, str) else None
    if doc.get("runtime") in roster.HTTP_RUNTIMES:
        return True, harness_catalog.installed_path(cmd) if cmd else None
    distro = (doc.get("engine") or {}).get("wsl_distro")
    if distro:
        from backend import agent_catalog

        scan = agent_catalog.cached_detections() if cached_only else agent_catalog.detections()
        if scan is None:
            return None, None
        path = next((r["path"] for r in scan.get("installed") or []
                     if r["distro"] == distro and r["binary"] == cmd), None)
        return bool(path), path
    path = harness_catalog.installed_path(cmd) if cmd else None
    return bool(path), path


# ── 인증 ──────────────────────────────────────────────────────────────────

def _profile_auth_file(doc: dict[str, Any], entry: Optional[dict[str, Any]], auth_file: Any) -> Optional[str]:
    """`auth_file` 을 이 등록의 프로필 폴더로 옮긴 경로 - 옮길 것이 없으면 None(기본 폴더 그대로)."""
    if not isinstance(auth_file, str) or not auth_file:
        return None
    row = roster.harness_row(doc, entry, (doc.get("engine") or {}).get("command")) or {}
    name, default = _PROFILE_AUTH.get(str(row.get("id") or ""), (None, None))
    if not name:
        return None
    home = ((doc.get("engine") or {}).get("env") or {}).get(name) or os.environ.get(name)
    if not isinstance(home, str) or not home.strip() or not Path(home).is_absolute():
        return None
    try:
        rest = Path(auth_file).expanduser().relative_to(Path(default).expanduser())
    except ValueError:
        return None                                    # 카탈로그가 다른 폴더를 적었다 - 짐작으로 옮기지 않는다
    return str(Path(home) / rest)


def official_view(doc: dict[str, Any]) -> tuple[str, Optional[dict[str, Any]]]:
    """공식 상태의 캐시된 답 - `("ok", 답)` · `("expired", 옛 답)`(잰 지 `_OFFICIAL_MAX_STALE` 초를 넘겼고 다시 묻기가 실패해 왔다) · `("none", None)`(답이 없다 ·
    이 등록에는 공식 상태가 없다). 명령을 띄우지 않는다. 로그인으로 들은 답은 자격 파일이 바뀌었어도(CLI 의 토큰 갱신), PC 가 밤새 잤어도 다음 답까지 그대로다(D864) -
    다시 재는 일은 이 읽기가 깨운 뒤 계산이 한다."""
    from backend.accounts import identity as account_identity

    value = account_identity.for_agent(doc, cached_only=True) or account_identity.last_for_agent(doc)
    if value is None:
        return "none", None
    fresh_enough = _official_age(value) <= _OFFICIAL_MAX_STALE or not account_identity.failing_for_agent(doc)
    return ("ok" if fresh_enough else "expired"), value


def official_due(doc: dict[str, Any]) -> bool:
    """마지막으로 들은 "로그인됨" 을 지금 다시 확인할 때인가 - 그 뒤로 자격 파일이 바뀌었거나 다시 재라고 표시됐다. 명령을 띄우지 않는다."""
    from backend.accounts import identity as account_identity

    return account_identity.for_agent(doc, cached_only=True) is None and account_identity.last_for_agent(doc) is not None


def _default_account_known(doc: dict[str, Any], entry: Optional[dict[str, Any]]) -> Optional[bool]:
    """에이전트 없이 읽는 모델 행(`availability.check_availability`)에게, 그 CLI 의 기본 계정에 대해 이미 들은 공식 답 - 없으면 None. 명령을 띄우지 않는다.
    자격을 OS 의 저장소에 둔 계정은 자격 파일이 없어, 파일만 보면 로그인된 CLI 의 모델 행이 "Auth required" 다(D864)."""
    from backend import availability
    from backend.accounts import identity as account_identity

    command = (entry or {}).get("command")
    if doc.get("engine") or not isinstance(command, str) or not command:
        return None
    vendor = availability._binary_name(command)
    if vendor not in account_identity._STAMP_FILE:
        return None
    known = account_identity.status(vendor, None, cached_only=True) or account_identity.last_answer(vendor, None)
    return known.get("logged_in") if known and _official_age(known) <= _OFFICIAL_MAX_STALE else None


def _official_age(value: dict[str, Any]) -> float:
    """공식 답의 나이(초) - 신원 캐시가 그 답을 적을 때 함께 둔 단조 시각으로 잰다(PR #558 교차 검토 2차 P2 - 벽시계 · 시간대를 되돌려도 상한이 늘지 않는다.
    누가 쟀든 - 화면의 뒤 계산 · 예열 · 판정 - 화면이 그 답을 언제 처음 봤든 같다). 그 캐시
    (`identity._cache`: 열쇠 → (단조 시각, 자격 stamp, 값))를 잠금 안에서 읽기만 한다 - 받은 답과 같은 값(`checked_at` 포함)을 든 칸 가운데 가장 이른 시각이다.
    벽시계 나이(`checked_at`)와 견줘 **큰 쪽**을 쓴다 - 단조 시계가 절전 동안 멈추는 플랫폼에서도 "오래됐을 수 있다" 쪽으로 틀린다. 그 칸이 그새 바뀌었거나
    `checked_at` 이 깨졌으면 무한(수명 지남 - 다음 읽기가 새 칸을 본다)이다. 캐시 모양이 바뀌면 `test_roster_screen_status_table.py` 가 빨갛다."""
    from backend.accounts import identity as account_identity

    try:
        wall = (datetime.now() - datetime.fromisoformat(str(value.get("checked_at") or ""))).total_seconds()
    except (TypeError, ValueError):
        return float("inf")
    with account_identity._guard:
        measured = [hit[0] for hit in account_identity._cache.values() if hit[2] == value]
    if not measured:
        return float("inf")
    return max(time.monotonic() - min(measured), wall)


def official_asks(doc: dict[str, Any]) -> bool:
    """이 등록에 공식 상태 명령(`claude auth status` · `codex login status`)을 물어야 하고 이 PC 에서 물을 수 있는가 - `identity.status` 가 명령을 띄우기
    전에 보는 조건(봉인된 mock 인스턴스 · CLI 설치 · 계정 폴더)과 같다. 거짓이면 공식 답은 오지 않는 것이 정상이고 dev 처럼 옛 규칙(선언 프로브 · 파일)이
    근거다. 참인데 답이 없으면 그 확인은 아직 · 시간 초과 · 오류다(화면은 모름). 명령을 띄우지 않는다(조건이 어긋나면 `test_roster_screen_status_table.py`)."""
    from backend import usage
    from backend.accounts import identity as account_identity

    found = account_identity.target(doc, include_cursor=True)
    if found is None or usage._mock_sealed():
        return False
    vendor, folder = found
    if not harness_catalog.installed_path(account_identity.executable(vendor)):
        return False
    return folder is None or (Path(folder).is_absolute() and Path(folder).is_dir())


def auth_status(doc: dict[str, Any], entry: Optional[dict[str, Any]], *, fresh: bool = False,
                probe: bool = True, stale_ok: bool = False) -> AuthEvidence:
    """인증 판정 하나 - 규칙은 모듈 머리말의 증거 순서다. 나머지 판정 규칙(선언 프로브 → 파일)은 `availability.login_evidence` 한 자리다(S7).

    옛 판정은 `auth_file` 이 없으면 프로브를 물어보지도 않고 False 를 냈다. agy 1.1.27 은 그 파일 없이 로그인돼 있어 카드가 거짓 빨강이었다
    (2026-09-07). 병합본에 `id` 를 먼저 넣는 이유는 카탈로그 없는 에이전트도 프로브 캐시 키를 가져야 해서다.

    `stale_ok` 는 화면 읽기(`screen`)와 Setup 띠(D642, `probe=False` 와 함께)만 준다 — 공식 상태는 캐시만, 그 옛 답은
    `_OFFICIAL_MAX_STALE` 까지만 쓰고 그 뒤로는 모름이다. 물어야 할 공식 확인(`official_asks`)이 답을 못 받았으면(아직 ·
    시간 초과 · 오류) 역시 모름이다 — 대체 판정(파일 추측)으로 내려가 "로그아웃" 을 단정하지 않는다(PR #558 교차 검토 2차 P2). 판정 길에는
    주지 않는다 — 판정 길의 규칙(못 물으면 파일)은 dev 그대로다."""
    from backend import availability, ended_sign_ins, model_catalog
    from backend.accounts import identity as account_identity
    from backend.accounts import store as accounts

    merged = harness_catalog.auth_entry(doc, entry)
    if model_catalog.endpoint_of(merged) is not None:
        return AuthEvidence(AuthStatus(_state(model_catalog.key_present(merged)), "endpoint_key"))
    if (harness := harness_acp.by_command((doc.get("engine") or {}).get("command") or merged.get("command"))) is not None:
        return AuthEvidence(AuthStatus(_state(harness_acp.key_state(harness)), "harness_key"))
    moved = _profile_auth_file(doc, entry, merged.get("auth_file"))
    if moved:
        merged["auth_file"] = moved
    on_account = False
    if doc.get("account") or any(((doc.get("engine") or {}).get("env") or {}).get(k) for k in accounts.ENV_NAMES.values()):
        try:
            account = accounts.effective(doc)
        except (ValueError, OSError, TypeError, AttributeError):
            return AuthEvidence(AuthStatus("unknown", "account"), error="account_invalid")
        if account:
            # 전역 기본 계정의 프로브 캐시를 다른 계정의 로그인 증거로 쓰지 않는다
            merged["auth_probe"] = None
            merged["auth_file"] = account["credentials_ref"]
            on_account = True
    ended = ended_sign_ins.ended_at(doc)
    if ended is not None:
        return AuthEvidence(AuthStatus("unauthenticated", "server", ended))
    unanswered = False
    # Claude Code · Codex 는 공식 상태 명령의 답이 먼저다(D198) — 계정 등록은 그 폴더로, 기본 등록은 도는 환경 그대로 묻는다. 못 물으면(CLI 없음 ·
    # 시간 초과 · 이상한 답) 아래의 옛 규칙으로 내려간다
    if stale_ok:
        seen, official = official_view(doc)
        if seen == "expired" or (seen == "none" and official_asks(doc)):
            return AuthEvidence(AuthStatus("unknown", "official"))   # 옛 답은 기록일 뿐이고, 물어야 할 확인이 답을 못 받았다
    else:
        cached_only = not probe or availability._on_event_loop_thread()
        official = account_identity.for_agent(doc, cached_only=cached_only, fresh=fresh)
        if cached_only and official is not None:
            target = account_identity.target(doc, include_cursor=True)
            if target is None or _official_age(official) >= account_identity._ttl(target[0], official):
                official = None
        if official is None and not cached_only and official_asks(doc):
            # 물었는데 답을 못 들었다(바쁜 PC 의 시간 초과 · 오류). 마지막으로 들은 "로그인됨" 을 쓴다(D864). `fresh` 는 방금 마친 로그인의 근거라 옛 답을 쓰지 않는다
            unanswered = True
            last = None if fresh else account_identity.last_for_agent(doc)
            official = last if last is not None and _official_age(last) <= _OFFICIAL_MAX_STALE else None
    if official is not None:
        return AuthEvidence(AuthStatus(_state(official.get("logged_in")), "official", official.get("checked_at")), official)
    state, source = availability.login_evidence(merged, fresh=fresh, probe=probe, stale_ok=stale_ok)
    if state is False and source == "auth_file":
        if unanswered:
            return AuthEvidence(AuthStatus("unknown", "official"))   # 자격을 OS 의 저장소에 둔 계정은 그 파일이 없다 - 답을 못 들은 채 로그아웃이라 하지 않는다
        if _default_account_known(doc, entry) is True:
            return AuthEvidence(AuthStatus("authenticated", "official"))
    if on_account and source == "auth_file":
        source = "account"                            # 그 파일은 계정 등록의 자격 파일이다
    return AuthEvidence(AuthStatus(_state(state), source))   # type: ignore[arg-type]


def on_this_computer(doc: dict[str, Any], entry: Optional[dict[str, Any]]) -> bool:
    """이 PC 의 모델 서버(Ollama · LM Studio · Nabla Labs …)에서 키 없이 도는 편인가 - `entry` 는 그 편의 모델 행이다."""
    from backend import local_models

    engine, api = doc.get("engine") or {}, (entry or {}).get("api")
    api = api if isinstance(api, dict) else {}
    named = (doc.get("auth") or {}).get("api_key_env") or engine.get("api_key_env") or api.get("api_key_env")
    return (doc.get("runtime") in roster.HTTP_RUNTIMES and not named
            and local_models.is_loopback_url(engine.get("base_url") or api.get("base_url") or ""))


def key_status(doc: dict[str, Any], entry: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """런타임 자격 저장소(`credentials.store_for`)에 키 이름이 있나 - 값은 읽지 않는다. 구독 CLI 와 이 PC 의 모델로 도는 편은 `not_needed`."""
    runtime = doc.get("runtime")
    store = credentials.store_for(runtime)
    if store is None or on_this_computer(doc, entry):
        return {"key": "not_needed", "key_name": None, "key_path": None}
    engine = doc.get("engine") or {}
    name = ((doc.get("auth") or {}).get("api_key_env") or engine.get("api_key_env")
            or (_DSH_DEFAULT_KEY if runtime == "dsh" else None))
    if not name or not credentials.is_env_name(name):
        return {"key": "needed", "key_name": name, "key_path": None}
    st = credentials.status(store, name)
    return {"key": "present" if st["configured"] else "missing", "key_name": name, "key_path": st["path"]}


# ── 가용성 ────────────────────────────────────────────────────────────────

def _availability(installed: Optional[bool], auth: AuthStatus, key: dict[str, Any],
                  error: Optional[str]) -> tuple[Availability, Optional[UnavailableReason]]:
    """판정 셋을 가용성 하나로 접는다 - 알 수 있는 막힘이 먼저, 모르는 것은 모름이다(거짓 초록을 내지 않는다)."""
    if installed is False:
        return "unavailable", "not_installed"
    if key.get("key") == "missing":
        return "unavailable", "key_missing"
    if key.get("key") == "needed":
        return "unavailable", "key_name_missing"
    if error:
        return "unavailable", error          # type: ignore[return-value]
    if auth.status == "unauthenticated":
        return "unavailable", "key_missing" if auth.source == "harness_key" else "signed_out"
    if installed is None:
        return "unknown", "install_unknown"
    if auth.status == "authenticated" or key.get("key") == "present":
        return "available", None
    return "unknown", None


def snapshot(doc: dict[str, Any], *, purpose: Purpose = "preflight",
             entry: Optional[dict[str, Any]] = None) -> AgentStatus:
    """에이전트 한 편의 상태 스냅숏 - 예외를 내지 않는다(판정 중 오류는 `status_error`). `screen` 은 표시용 읽기 범위를 스스로 연다."""
    if purpose not in PURPOSES:
        raise ValueError(f"unknown status purpose: {purpose!r}")     # 부르는 쪽의 코드 오류 - 상태가 아니다
    if purpose == "screen":
        from backend import availability, read_scope

        # 표시용 읽기 범위(D642) - 모델 목록 · 선언 프로브 · 공식 상태 · WSL 검사를 서브프로세스 없이 캐시로만 읽는다. 이미 열린 범위 안이면 겹쳐 열어도 같다.
        # 이 문을 여는 자리는 `test_availability_decision_reads` 가 잠근다
        with read_scope.scope(), availability.display_reads():
            return _snapshot(doc, purpose, entry)
    return _snapshot(doc, purpose, entry)


def _snapshot(doc: dict[str, Any], purpose: Purpose, entry: Optional[dict[str, Any]]) -> AgentStatus:
    from backend import availability

    # 표시용 읽기 범위(D642) 안에서는 어느 목적으로 불려도 캐시만 읽는다 - 그 범위에서 판정 판(`preflight` · `fresh`)으로 불려도 공식 상태 · 선언 프로브 ·
    # WSL 훑기가 벤더 명령을 띄우지 않는다. 낡은 값을 받는 것(`stale_ok`)은 여전히 화면 판뿐이다
    cached_only = purpose in ("screen", "cached") or availability.display_only()
    agent_id = str(doc.get("id") or "")
    # 판정마다 따로 받는다 - 한 판정의 실패가 다른 판정의 멀쩡한 답을 지우지 않는다. 실패는 데이터다(화면 · 라우트가 500 으로 죽지 않는다)
    failed: Optional[UnavailableReason] = None
    try:
        if entry is None:
            # 계산된 모델 목록을 읽으면 모델 행 스냅숏에서 재귀한다.
            entry = roster.model_row((doc.get("engine") or {}).get("model_id"))
        installed, path = installation(doc, cached_only=cached_only, entry=entry)
    except Exception:  # noqa: BLE001
        installed, path, failed = None, None, "status_error"
    try:
        if (doc.get("engine") or {}).get("wsl_distro"):
            evidence = AuthEvidence(AuthStatus("unknown", "none"))    # WSL 의 로그인은 이 PC 에서 묻지 않는다
        else:
            evidence = auth_status(doc, entry, fresh=purpose == "fresh",
                                   probe=not cached_only and installed is not False, stale_ok=(purpose == "screen"))
    except Exception:  # noqa: BLE001
        evidence, failed = AuthEvidence(AuthStatus("unknown", "none")), "status_error"
    try:
        key = key_status(doc, entry)
    except Exception:  # noqa: BLE001
        key, failed = {"key": None, "key_name": None, "key_path": None}, "status_error"   # 모름 - "키 없음" 으로 단정하지 않는다
    if failed:
        evidence = AuthEvidence(evidence.auth, evidence.official, evidence.error or failed)
    # 화면 읽기의 공식 답은 상한 안의 답뿐이다(`auth_status(stale_ok=True)` 가 넘긴 옛 답은 싣지 않는다) - 준비 점 · 조직 이름이 같은 답을 읽는다
    availability_, reason = _availability(installed, evidence.auth, key, evidence.error)
    model = entry or {}
    disabled = model.get("model_disabled", model.get("available") is False)
    if disabled:
        availability_, reason = "unavailable", "model_disabled"
    return AgentStatus(agent_id, purpose, installed, path, evidence.auth, key, availability_, reason, _now(),
                       evidence.official, disabled)
