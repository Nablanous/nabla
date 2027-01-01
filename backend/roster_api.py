"""로스터 상태·프로브 API — Del 의 "이 에이전트가 지금 이 기계에서 되는가" (M1, D108).

`backend/main.py` 는 여러 fork 가 같이 만지는 파일이라 새 엔드포인트는 여기 두고
`create_app()` 에서 한 줄로 잇는다. 경로는 `/registry/roster/{agent_id}/…`(세그먼트 넷 — 기존
`/registry/roster/{agent_id}` 와 수가 달라 가림 짝이 생기지 않는다)와 `/registry/prompts`(둘 — 짝 없음, S10)다.

Agents 탭의 Setup 띠(`/registry/setup`, S12)도 여기다 — node · git(S19) · dsh · 로그인. 저장된 PATH 를 먼저 다시 읽고 찾는다
(`hostpath.refresh_path`) — 앱을 켠 채 깐 node · git 이 띠에 바로 보인다.

## 상태 셋을 따로 낸다 — 합치면 거짓 초록이 뜬다

| 칸 | 근거 | 모르면 |
|---|---|---|
| `installed` | PATH 에 실행 파일이 있나(`harness_catalog.installed_path`) | False |
| `logged_in` | `agent_status.auth_status` — 계정 자격 파일 · 공식 상태 명령 · 선언된 `auth_probe`(CLI 의 말) · `auth_file` 순(S7) | **None** — "안 됐다" 와 "모른다" 는 다른 말이다 |
| `key` | 런타임의 자격증명 저장소(`credentials.store_for`)에 이름이 있나 | `not_needed`(구독 CLI) · `needed`(이름 미선언) · `present` · `missing` |

값은 어디에도 안 실린다 — `credentials` 와 같은 규약이다. 세 칸의 근거는 `snapshot` 에 실린다. 제공자 계정의 로그인은 고유성까지 확인돼야 연결로 표시한다.
`uniqueness_verified: false` 는 연결 상태 모름(`logged_in: null`), 확인된 중복은 연결 안 됨이다.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import subprocess
import threading
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from fastapi import APIRouter, Body, HTTPException, Request

from backend import _winexec, api_errors, harness_catalog, model_refresh, read_scope, roster, storage
from backend import agent_status as agent_status_mod

_log = logging.getLogger("nabla.roster_api")

router = APIRouter()
from backend.accounts.api import router as accounts_router
router.include_router(accounts_router)

_model_entry = roster.model_entry
command_of = roster.command_of

# 상태 판정(설치 · 인증 · 키)의 정본은 `backend/agent_status.py` 다 - 아래 둘은 옛 이름을 부르는 자리(Setup 띠 · 시험)를 위한 위임이다.
_profile_auth_file = agent_status_mod._profile_auth_file


def _logged_in(doc: dict[str, Any], entry: Optional[dict[str, Any]],
               *, fresh: bool = False, probe: bool = True, stale_ok: bool = False) -> Optional[bool]:
    """옛 세 값 로그인 판정(True · False · None) - 규칙은 `agent_status.auth_status` 한 자리다(증거 순서 · `stale_ok` 의 뜻은 그 독스트링)."""
    return agent_status_mod.auth_status(doc, entry, fresh=fresh, probe=probe, stale_ok=stale_ok).auth.logged_in


def _public_usage_limit(ul: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if not isinstance(ul, dict):
        return None
    return {**ul, "message": "Usage limit reached. Try again later."}


def _agent_usage_limit(doc: dict[str, Any], *, cmd: Optional[str], email: Optional[str]) -> Optional[dict[str, Any]]:
    """Classify if this agent is currently in a usage-limited state from probe, routine backoff, or latest run."""
    from backend.usage_limit import classify_usage_limit, recorded_time

    agent_id = str(doc.get("id") or "")
    provider_hint = cmd or (doc.get("engine") or {}).get("model_id") or agent_id
    last_probe = doc.get("last_probe")
    probe_ok_at: Optional[str] = None

    if isinstance(last_probe, dict):
        if last_probe.get("ok") is False:
            ul = classify_usage_limit(
                last_probe, email=email, provider=provider_hint, now=recorded_time(last_probe.get("at")),
            )
            if ul is not None:
                return _public_usage_limit(ul)
        elif last_probe.get("ok") is True and isinstance(last_probe.get("at"), str):
            probe_ok_at = last_probe["at"]

    if doc.get("usage_limit") or doc.get("status") == "usage_limited":
        ul = classify_usage_limit(doc, email=email, provider=provider_hint)
        if ul is not None:
            return _public_usage_limit(ul)

    # Check Hermes / automation routines owned by this agent
    try:
        from backend.automations import store as auto_store
        for defn in read_scope.once(("roster_api.routines", str(storage.registry_dir())), auto_store.list_definitions):
            if not isinstance(defn, dict):
                continue
            owner = defn.get("owner") if isinstance(defn.get("owner"), dict) else {}
            target = defn.get("target") if isinstance(defn.get("target"), dict) else {}
            if (
                owner.get("agent_id") != agent_id
                and defn.get("owner_agent_id") != agent_id
                and target.get("id") != agent_id
            ):
                continue
            rid = defn.get("id")
            if not rid:
                continue
            st = auto_store.state(str(rid))
            if not isinstance(st, dict):
                continue
            completion = st.get("completion") if isinstance(st.get("completion"), dict) else {}
            last_run_at = str(completion.get("at") or st.get("last_run_at") or "")
            if probe_ok_at and last_run_at and probe_ok_at > last_run_at:
                continue
            if (
                st.get("last_result") in ("completed", "ok")
                or completion.get("result") in ("completed", "ok")
                or st.get("last_status") in ("completed", "ok")
            ):
                continue
            if (
                st.get("usage_limit")
                or st.get("status_detail") == "usage_limited"
                or st.get("backoff_reason") in ("rate_limited", "quota_exceeded")
                or (
                    (st.get("last_status") or st.get("last_result") or completion.get("result"))
                    in ("failed", "error", "timeout", "usage_limited")
                    and (st.get("last_error") or st.get("error"))
                )
            ):
                ul = classify_usage_limit(
                    st, email=email, provider=provider_hint or "hermes",
                    now=recorded_time(completion.get("at")) or recorded_time(st.get("last_run_at")),
                )
                if ul is not None:
                    return _public_usage_limit(ul)
    except Exception:
        pass

    # Check most recent run for this agent
    try:
        for r in storage.recent_runs()[:20]:
            if not isinstance(r, dict):
                continue
            r_ul = r.get("usage_limit") if isinstance(r.get("usage_limit"), dict) else None
            matches_agent = (
                r.get("structure_id") == f"single_{agent_id}"
                or (r_ul and r_ul.get("agent_id") == agent_id)
            )
            if not matches_agent:
                continue
            ts = str(r.get("timestamp") or "")
            if probe_ok_at and ts and probe_ok_at > ts:
                break
            if r.get("status") in ("ok", "completed"):
                break
            if r_ul:
                return _public_usage_limit(classify_usage_limit(r_ul, email=email, provider=provider_hint))
            break
    except Exception:
        pass

    return None


def agent_status(doc: dict[str, Any], *, fresh: bool = False, cached_only: bool = False) -> dict[str, Any]:
    """한 편의 상태. 값은 안 낸다. `fresh` 는 로그인 흐름의 폴링만 쓴다 — 프로브 캐시의 바닥(10초)을 넘긴 결과를 다시 잰다(S7).
    `cached_only` 는 화면의 상태 읽기(D642, `screen_status`)만 쓴다 — 표시용 읽기 범위에서 모델 목록 · 선언 프로브 · 공식 상태 · 신원 판독 · WSL 검사를
    서브프로세스 없이 캐시로만 읽는다(빈 캐시는 `screen_status` 의 뒤 계산이 채운다). 화면 표시용이다 — 비용 문 · 권한 문은 이 값을 읽지 않는다."""
    if cached_only:
        from backend import availability

        # 표시용 읽기 범위(D642) - 이 안의 모델 목록(`_model_entry` · `command_of` · 로그인 창 · 준비 판정이 읽는다)과 로그인 판정은 캐시만 읽는다.
        # 요청 범위를 같이 열어 그 목록을 한 번만 짓는다(판정용 목록과 다른 열쇠다, `storage.list_models`)
        with read_scope.scope(), availability.display_reads():
            return _agent_status(doc, fresh=False, cached_only=True)
    return _agent_status(doc, fresh=fresh, cached_only=False)


def _agent_status(doc: dict[str, Any], *, fresh: bool, cached_only: bool) -> dict[str, Any]:
    """`agent_status` 의 몸 - 캐시 전용 판은 부르는 쪽이 표시용 읽기 범위를 열어 둔다."""
    from backend import agent_readiness

    # 모델 목록 · 최근 실행을 한 번만 읽는다. 로그인 창의 확인(`fresh`)은 재는 앞뒤의 값이 달라야 하므로 나누지 않는다
    with nullcontext() if fresh else read_scope.scope():
        out, snap, email = _described(doc, fresh=fresh, cached_only=cached_only)
    _settle_account(doc, out, snap, email, fresh=fresh, cached_only=cached_only)
    out["readiness"] = agent_readiness.readiness(doc, out, official=snap.official)
    return out


def _refill(doc: dict[str, Any]) -> None:
    """이 편 자신의 로그인 확인(공식 상태 명령이나 선언 프로브 하나)을 돌려 캐시를 채우고 계정 중복을 정리한다. 뒤 계산(`_refresh_status`)의 몫이다. 모델 목록을 읽지
    않는다 - 그 목록은 다른 CLI 의 확인까지 기다려, 하나가 느리면 모든 편의 답이 함께 늦었다(D864)."""
    from backend import availability, usage

    with read_scope.scope():
        snap = agent_status_mod.snapshot(doc, purpose="preflight")
        email = usage.agent_identity(doc).get("email")
    # 뒤 확인이 끝나면 다음 표시 읽기가 15초 표시 캐시를 기다리지 않고 새 답을 바로 본다(D927)
    with availability._probe_locks_guard:
        availability._display_cache.clear()
    _settle_account(doc, {}, snap, email, fresh=False, cached_only=False)


def _refill_shared(doc: dict[str, Any]) -> None:
    """`agent_status` 가 읽는 나머지 캐시(모델 목록 · 다른 CLI 의 선언 프로브 · WSL 검사)를 채운다. 화면에 보일 칸(사용량 한도 · 준비 점)은 짓지 않는다."""
    with read_scope.scope():
        _described(doc, fresh=False, cached_only=False, shown=False)


def _described(doc: dict[str, Any], *, fresh: bool, cached_only: bool,
               shown: bool = True) -> tuple[dict[str, Any], agent_status_mod.AgentStatus, Optional[str]]:
    """상태의 칸들 - 읽기만 한다. (칸, 판정 스냅숏, 계정 메일)"""
    from backend import agent_login, usage
    from backend.usage_limit import USAGE_LIMITED_STATUS

    entry = _model_entry(doc)
    cmd = command_of(doc)
    # 설치 · 인증 · 키 판정은 스냅숏 하나에서 온다(`agent_status`) - 아래 칸은 그 판정을 옛 이름으로 옮겨 적을 뿐 다시 계산하지 않는다
    snap = agent_status_mod.snapshot(doc, entry=entry or {}, purpose="screen" if cached_only else ("fresh" if fresh else "preflight"))
    ident = usage.agent_identity(doc, cached_only=True) if cached_only else usage.agent_identity(doc)
    last_probe = doc.get("last_probe")
    ul = _agent_usage_limit(doc, cmd=cmd, email=ident.get("email")) if shown else None
    if ul is not None and isinstance(last_probe, dict) and last_probe.get("ok") is False:
        last_probe = {**last_probe, "status": USAGE_LIMITED_STATUS, "usage_limit": ul}
    missing = _model_missing(doc, entry)
    out: dict[str, Any] = {
        "id": doc.get("id"),
        **ident,
        "runtime": doc.get("runtime"),
        "surface": doc.get("surface") or "headless",
        "command": cmd,
        # HTTP 런타임은 깔 것이 없다(예전엔 openai_compat 만 참이라 anthropic 편이 "안 깔림" 으로 보였다). 아직 한 번도 안 잰 WSL 은 모른다(None - "안 깔림" 이 아니다)
        "installed": snap.installed,
        "path": snap.path,
        "logged_in": snap.logged_in,
        "last_probe": last_probe,
        "measured": bool((doc.get("engine") or {}).get("headless")),
        # 실행 선언을 잃은 등록(D526) — `engine.model_id` 가 가리키는 models.json 행이 없다. 이때 `installed` · `setup` 은 명령을 몰라 거짓이므로
        # 채팅의 고칠 단추는 Install 이 아니라 다시 만들기(`rebuild`: dsh 빌더 · 그 에이전트 화면)를 세운다
        "model_missing": missing,
        "rebuild": _rebuild_way(doc) if missing else None,
        # 대화형 터미널을 띄울 수 있나 — 하네스 카탈로그 행이 이 에이전트의 명령을 띄울 때만. dsh·HTTP
        # 런타임은 없다. 화면이 `Terminal` 버튼을 숨기는 근거(검토 루프 2 #2).
        "terminal": _has_terminal(doc, entry, cmd),
        "login_available": agent_login.available(doc, snap.logged_in),
        # 앱 안 Sign out(`POST …/logout`)이 있는가 - 공식 로그아웃 하위 명령의 고정 표(`agent_installers.LOGOUT_COMMANDS`)만 본다
        "logout_available": agent_login.logout_command_for(doc) is not None,
        # 설치 · 갱신 창(D519)의 근거 — 이 에이전트의 카탈로그 행에 공식 문장이 있는가(표만 본다 — 실행 · 파일 읽기 없음)
        "setup": _setup_offer(doc, entry, cmd),
        # 모델 목록을 새로 고칠 원천(S10) — `command`(측정된 목록 명령) · `cache`(discovery 캐시) · None. 버튼이 누르기 전에 안다.
        "models_source": model_refresh.source_for(entry) if entry else None,
    }
    if ul is not None:
        out["status"] = USAGE_LIMITED_STATUS
        out["usage_limit"] = ul
    out.update(snap.key)
    # 판정 자체(가용성 · 인증 근거)는 한 칸에 모아 싣는다 - 옛 칸(`installed` · `logged_in` · `key`)과 같은 스냅숏이다
    out["snapshot"] = snap.public()
    return out, snap, ident.get("email")


def _cached_duplicate_outcome(doc: dict[str, Any], account_store: Any) -> Optional[dict[str, Any]]:
    """캐시된 화면 읽기에서 중복 영수증을 찾는다 - `.identity` 폴더에 파일이 없으면 편마다 폴더 검증을 되풀이하지 않는다(D927)."""
    aid = doc.get("id")
    recent = account_store.recent_duplicate_outcome(aid)
    if recent is not None:
        return recent

    def _has_identity_files() -> bool:
        if account_store._REJECTED_FALLBACK:
            return True
        folder = account_store.directory() / ".identity"
        try:
            return any(p.name.endswith(".json") for p in folder.iterdir())
        except FileNotFoundError:
            return False
        except OSError:
            return True

    if not read_scope.once(("roster_api.has_identity_files", str(storage.root())), _has_identity_files):
        return None
    return account_store.recovered_duplicate_outcome(doc)


def _settle_account(doc: dict[str, Any], out: dict[str, Any], snap: agent_status_mod.AgentStatus, email: Optional[str],
                    *, fresh: bool, cached_only: bool) -> None:
    """계정 고유성을 칸에 얹는다. 화면 읽기가 아니면 확인된 중복 등록을 여기서 정리한다 - 등록이 바뀔 수 있어 앞에서 읽어 둔 것을 쓰지 않는다."""
    # 공식 상태 명령의 답(스냅숏이 판정에 쓴 그 답 - 화면 읽기는 상한 안의 답만)과 카드의 상태 점(D198)
    from backend import repository_edit
    from backend.accounts import store as account_store
    official = snap.official
    if official and official.get("org"):
        out["org"] = official["org"]
    aid = doc.get("id")

    def show_duplicate(outcome):
        out["duplicate_of"] = outcome["duplicate_of"]
        out["duplicate_removed"] = outcome["removed"]
        if outcome.get("disabled"):
            out["duplicate_disabled"] = True
        if outcome.get("cleanup_pending"):
            out["cleanup_pending"] = True
        if outcome.get("removal_failed"):
            out["duplicate_removal_failed"] = True

    if snap.logged_in is True:
        if cached_only:
            recent = _cached_duplicate_outcome(doc, account_store) if isinstance(aid, str) else None
            if recent is not None:
                show_duplicate(recent)
            else:
                dup, conclusive = account_store.account_uniqueness(doc, official=official, email_hint=email, cached_only=True)
                if dup is not None:
                    out["duplicate_of"] = dup
                    if doc.get("enabled") is False:
                        out["duplicate_disabled"] = True
                elif not conclusive or (isinstance(aid, str) and account_store.is_pending_signin(aid)):
                    out["uniqueness_verified"] = False
        else:
            outcome = (
                account_store.enforce_unique_account(
                    aid,
                    official=official,
                    email_hint=email,
                    fresh=fresh,
                    expected_version=repository_edit.version_of(doc),
                    expected_config_dir=account_store.registration_config_dir(doc),
                    require_signed_in=True,
                )
                if isinstance(aid, str)
                else None
            )
            if outcome is not None and outcome.get("duplicate_of") is not None:
                show_duplicate(outcome)
                if outcome.get("removed") or outcome.get("disabled"):
                    invalidate_status_refresh(aid)
            elif (outcome is not None and outcome.get("unverified")) or (
                isinstance(aid, str) and account_store.is_pending_signin(aid)
            ):
                out["uniqueness_verified"] = False
    elif isinstance(aid, str):
        if not cached_only:
            account_store.retry_rejected_receipts(doc)
        recent = _cached_duplicate_outcome(doc, account_store) if cached_only else account_store.duplicate_outcome(doc)
        if recent is not None:
            show_duplicate(recent)
        elif snap.logged_in is None and account_store.is_pending_signin(aid):
            out["uniqueness_verified"] = False
    # 제공자 로그인 근거는 snapshot 에 두되, 고유성을 확인하기 전까지 공개 연결 상태는 모름이다.
    if out.get("uniqueness_verified") is False:
        out["logged_in"] = None
    elif out.get("duplicate_of"):
        out["logged_in"] = False


_harness_row = roster.harness_row
harness_of = roster.harness_of
with_harness = roster.with_harness


def _model_missing(doc: dict[str, Any], entry: Optional[dict[str, Any]]) -> bool:
    """`engine.model_id` 를 적었는데 그 행(가상 행 포함, `roster.model_entry`)이 없다 — 실행 선언을 잃은 등록이다(D526).
    2026-10-29 채팅 점검의 dsh 가 그 꼴이다: 하네스 카탈로그 들이기가 그때 있던 옛 dsh 씨앗 행 `delp` 를 가리켰고, 그 행은 뒤에 지워졌다.
    터미널 편(`engine.command` 만)과 인라인 manifest 는 `model_id` 가 없어 해당하지 않는다."""
    model_id = (doc.get("engine") or {}).get("model_id")
    return isinstance(model_id, str) and bool(model_id.strip()) and entry is None


def _rebuild_way(doc: dict[str, Any]) -> str:
    """다시 만드는 길 — dsh 편(빌더가 만든 `runtime: dsh`, 또는 카탈로그가 `dsh` 실행 파일에서 들인 편)은 dsh 빌더(`dsh`)로 같은 id 를 덮어
    만들고, 그 밖은 그 에이전트 화면(`agent` — 지우고 다시 들인다)이다. 실행 파일은 `provenance.origin` 의 경로에서 읽는다(Windows · POSIX 구분자 둘 다)."""
    import ntpath

    origin = str((doc.get("provenance") or {}).get("origin") or "")
    stem = ntpath.basename(origin).split(".")[0].strip().lower() if origin else ""
    return "dsh" if doc.get("runtime") == "dsh" or stem == "dsh" else "agent"


def _setup_offer(doc: dict[str, Any], entry: Optional[dict[str, Any]], cmd: Optional[str]) -> Optional[dict[str, Any]]:
    """설치 · 갱신 창을 열 행 — 이 PC 의 CLI 편만이다. WSL 편(그 배포판의 셸에서 깐다 — 창은 이 PC 의 셸을 띄운다)과 끝점 행(깔 CLI 가 아니다)은 None."""
    if doc.get("runtime") != "cli" or (doc.get("engine") or {}).get("wsl_distro") or roster.on_custom_endpoint(entry):
        return None
    from backend import agent_setup

    row = _harness_row(doc, entry, cmd)
    return agent_setup.offer(row.get("id")) if row else None


def _has_terminal(doc: dict[str, Any], entry: Optional[dict[str, Any]], cmd: Optional[str]) -> bool:
    if roster.on_custom_endpoint(entry):
        return False                           # 끝점 행의 터미널은 구독 로그인으로 뜬다(`roster.on_custom_endpoint`)
    row = _harness_row(doc, entry, cmd)
    return bool(row and row.get("launch"))


_NODE_VERSION_TTL = 60.0
_node_version_cache: tuple[float, Optional[str]] = (0.0, None)


def _node_version(*, timeout: float = 5.0) -> Optional[str]:
    """`node --version` 의 첫 줄(S12 Setup) — 없거나 실패하면 None. 실기계를 읽는 자리라 테스트는 `setup_status(node_version=)` 로 바꿔 끼운다.
    성공은 60초 캐시한다 — 띠를 다시 읽는 자리가 셋(진입 · 셸 종료 · 카드 상태)이라 그때마다 node 를 띄우지 않는다(code-analyzer 회차 2). 실패는 캐시 안 함(새로 깔면 곧 보인다)."""
    global _node_version_cache
    from backend import hostpath

    ts, cached = _node_version_cache
    if cached is not None and time.monotonic() - ts < _NODE_VERSION_TTL:
        return cached
    exe = shutil.which(hostpath.resolve_exe("node")) or shutil.which("node")
    if not exe:
        return None
    try:
        from backend.executor.adapters.cli_common import clean_env

        out = subprocess.run([exe, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=timeout, env=clean_env(), creationflags=_winexec.NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = (out.stdout or "").strip().splitlines()
    version = lines[0].strip() if lines else None
    if version:
        _node_version_cache = (time.monotonic(), version)
    return version


_GIT_VERSION_TTL = 60.0
_git_version_cache: tuple[float, Optional[str]] = (0.0, None)
_VERSION_NUMBER = re.compile(r"\d+(?:\.\d+)+")


def _git_version(*, timeout: float = 5.0) -> Optional[str]:
    """맨 이름 `git --version` — 실행 경로(`workspace._git`)와 같은 검색. 성공만 60초 캐시(`_node_version` 과 같은 꼴).

    판은 첫 줄(`git version 2.47.1.windows.1`)에서 숫자 판(`2.47.1`)의 첫 일치이고, 일치가 없으면 첫 줄 그대로다. 실행 파일이 없거나
    (FileNotFoundError) 시간을 넘기거나 0 이 아닌 코드로 끝나면 None — 예외가 아니라 "없다" 다(S19). 실기계를 읽는 자리라 시험은
    `setup_status(git_version=)` 로 바꿔 끼운다."""
    global _git_version_cache
    ts, cached = _git_version_cache
    if cached is not None and time.monotonic() - ts < _GIT_VERSION_TTL:
        return cached
    try:
        from backend.executor.adapters.cli_common import clean_env

        out = subprocess.run(["git", "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=timeout, env=clean_env(), creationflags=_winexec.NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = (out.stdout or "").strip().splitlines()
    first = lines[0].strip() if lines else ""
    if out.returncode != 0 or not first:
        return None
    m = _VERSION_NUMBER.search(first)
    version = m.group(0) if m else first
    _git_version_cache = (time.monotonic(), version)
    return version


def setup_status(*, which: Callable[[str], Optional[str]] = shutil.which,
                 node_version: Callable[[], Optional[str]] = _node_version,
                 git_version: Callable[[], Optional[str]] = _git_version,
                 refresh: Optional[Callable[[], Any]] = None) -> dict[str, Any]:
    """Agents 탭의 Setup 띠(S12) — Node · git(S19) · dsh · 로그인 1 이상을 라우트 하나가 낸다. 순수 함수: `which` · `node_version` ·
    `git_version` · `refresh` 를 주입해 실기계를 안 읽는 테스트가 된다(마스터 플랜 §8 위험 17). dsh 판정은 `harness.dsh_path()` 와 같은
    규칙(`resolve_exe` → `which`)이고 설치 문구는 카탈로그 `dsh` 행의 `install` 칸이다(정본 하나). 로그인은 카드와 같은 판정(`_logged_in`)이되
    **캐시만 본다**(`probe=False`) — 편마다 최대 10초의 프로브를 직렬로 띄우면 셸 창을 닫을 때마다 수십 초가 든다(code-analyzer 회차 1).
    카드가 캐시를 채우면 화면이 띠를 다시 읽는다. 모델 호출 0.

    첫 줄에서 저장된 PATH 를 다시 읽는다(`refresh`, 없으면 `hostpath.refresh_path` — 셸이 스위치를 줄 때만 돈다) — 순서가 refresh →
    which 라야 방금 깐 node · git 이 보인다(S19). git 의 판은 `which("git")` 이 찾았을 때만 묻는다 — 주입한 `which` 가 git 을 모르면
    진짜 git 이 뜨지 않는다. `git` 은 `{ok, version, path}` 이고 ok 는 경로와 판이 둘 다 있을 때만 참이다."""
    from backend import harness, hostpath

    (refresh or hostpath.refresh_path)()
    node_path = which(hostpath.resolve_exe("node")) or which("node")
    version = node_version() if node_path else None
    git_path = which("git")
    git_ver = git_version() if git_path else None
    dsh_path = which(hostpath.resolve_exe(harness.DSH_COMMAND)) or which(harness.DSH_COMMAND)
    dsh_install = harness_catalog.install_for(harness_catalog.get("dsh") or {})
    from backend import availability
    # 카드(화면의 상태 읽기)와 같은 표시용 규칙으로 센다(D642, PR #558 교차 검토 2차) - 답을 못 받은 확인을 파일 추측으로 "로그인됨" 에 세지 않고,
    # 모델 목록도 표시용 범위에서 캐시만 읽는다(이 띠가 프로브를 그 자리에서 기다리지 않게)
    with read_scope.scope(), availability.display_reads():
        logged = sorted(str(doc.get("id")) for doc in roster.list_agents()
                        if _logged_in(doc, _model_entry(doc), fresh=False, probe=False, stale_ok=True) is True)
    return {
        "node": {"ok": bool(node_path and version), "version": version, "path": node_path},
        "git": {"ok": bool(git_path and git_ver), "version": git_ver, "path": git_path},
        "dsh": {"ok": bool(dsh_path), "path": dsh_path, "install": dsh_install},
        "logins": {"ok": bool(logged), "count": len(logged), "agents": logged},
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }


@router.get("/registry/setup")
def registry_setup():
    """Setup 띠(S12 · git 은 S19) — 세그먼트 셋이라 `/registry/roster/{agent_id}`(넷)와 가림 짝이 없다. 모델 호출 0."""
    return setup_status()


@router.get("/registry/prompts")
def registry_prompts():
    """역할 md 목록(S10) — 인스펙터 픽커의 원천. `README.md` 는 뺀다. 편집·업로드는 없다(D108: 역할 md 는 손으로)."""
    return {"prompts": model_refresh.prompts_listing()}


@router.post("/registry/roster/{agent_id}/models")
def roster_agent_models(agent_id: str):
    """모델 목록 새로 고침(S10) — 벤더 목록 명령 또는 discovery 캐시로 `submodels` 를 다시 읽는다. 모델 호출 0.
    항상 200(`probe_model` 의 계약과 같다) — 성공·실패는 `ok`·`reason` 이 말한다. 에이전트가 없으면 404."""
    try:
        return model_refresh.refresh_agent(agent_id)
    except KeyError:
        raise HTTPException(404, "Agent not found")


_BULK_STATUS_MAX_IDS = 200


def _duplicate_removed_status(agent_id: str) -> Optional[dict[str, Any]]:
    from backend.accounts import store as account_store

    recent = account_store.recent_duplicate_outcome(agent_id)
    if recent is None:
        return None
    return {
        "id": agent_id,
        "installed": True,
        "logged_in": False,
        "duplicate_of": recent["duplicate_of"],
        "duplicate_removed": recent["removed"],
        **({"duplicate_disabled": True} if recent.get("disabled") else {}),
        **({"cleanup_pending": True} if recent.get("cleanup_pending") else {}),
        **({"duplicate_removal_failed": True} if recent.get("removal_failed") else {}),
    }


def _bulk_status_one(doc: dict[str, Any], *, cached_only: bool, opened: bool) -> dict[str, Any]:
    """한 편의 화면 상태를 기다리지 않고 캐시로 읽는다(D927) - 단건 라우트와 같은 모양, 같은 규칙."""
    if cached_only and not opened:
        return _cached_status(doc, _status_refresh.get(str(doc.get("id") or "")), _first_answer_missing(doc))
    missing, ref = _status_due(doc, opened=opened)
    return _cached_status(doc, ref, missing)


@router.get("/registry/roster/statuses")
async def roster_agent_statuses(ids: str = "", cached_only: bool = False, opened: bool = False):
    """에이전트 여럿의 화면 상태를 한 번에 읽는다(D927).

    첫 답을 기다리지 않는다(`checking: true`, `logged_in: null`). 비-HTTP 편은 모두 `_screen_reads` 한 차례와
    `read_scope` 하나를 나누어 모델 목록 · 최근 실행 · 로스터를 한 번만 읽는다. 한 편이 깨져도 `failed` 에
    이름만 남고 나머지는 그대로 답한다. `fresh` 는 받지 않고, 한 번에 최대 `_BULK_STATUS_MAX_IDS` 편까지다."""
    raw_ids = [part.strip() for part in (ids or "").split(",") if part.strip()]
    if len(raw_ids) > _BULK_STATUS_MAX_IDS:
        raise HTTPException(400, f"At most {_BULK_STATUS_MAX_IDS} agent ids per request")
    unique_ids = list(dict.fromkeys(raw_ids))
    if not unique_ids:
        return {"statuses": {}, "missing": [], "failed": []}

    def read_non_http() -> tuple[dict[str, dict[str, Any]], list[str], list[str], list[tuple[str, dict[str, Any]]]]:
        statuses: dict[str, dict[str, Any]] = {}
        missing: list[str] = []
        failed: list[str] = []
        http_docs: list[tuple[str, dict[str, Any]]] = []
        with read_scope.scope():
            for aid in unique_ids:              # 물은 편의 문서만 읽는다 - 목록을 먼저 읽으면 묻지 않은 계정의 등록 문서까지 열린다
                try:
                    doc = roster.agent_in_scope(aid)
                    if doc is None:
                        dup = _duplicate_removed_status(aid)
                        if dup is not None:
                            statuses[aid] = dup
                        else:
                            missing.append(aid)
                        continue
                    if doc.get("runtime") in roster.HTTP_RUNTIMES:
                        http_docs.append((aid, doc))
                        continue
                    statuses[aid] = _bulk_status_one(doc, cached_only=cached_only, opened=opened)
                except Exception:  # noqa: BLE001 — 한 편이 깨져도 나머지 편을 망치지 않는다
                    failed.append(aid)
        return statuses, missing, failed, http_docs

    statuses, missing, failed, http_docs = await _screen_reads.run(read_non_http)
    if http_docs:
        async def _read_http(aid: str, doc: dict[str, Any]) -> tuple[str, Optional[dict[str, Any]], bool]:
            try:
                return aid, await asyncio.to_thread(_bulk_status_one, doc, cached_only=cached_only, opened=opened), True
            except Exception:  # noqa: BLE001 — HTTP 편 하나가 실패해도 나머지는 살린다
                return aid, None, False

        for aid, status, ok in await asyncio.gather(*(_read_http(aid, doc) for aid, doc in http_docs)):
            if ok and status is not None:
                statuses[aid] = status
            else:
                failed.append(aid)
    return {"statuses": statuses, "missing": missing, "failed": failed}


@router.get("/registry/roster/{agent_id}/status")
async def roster_agent_status(agent_id: str, fresh: bool = False, cached_only: bool = False, opened: bool = False):
    # 경로는 그대로다 — `fresh` 는 쿼리 매개변수라 라우트 골든이 안 바뀐다(S7). `opened` 는 사람이 화면을 열거나 창으로 돌아와서 한 읽기다(화면의 1분 읽기가 아니다, D864).
    # `fresh`(로그인 창의 확인)는 그 자리에서 다시 재고,
    # 그 밖(카드 · Chat 픽커 · 등록 직후)은 캐시에서 답하고 뒤에서 데운다(D642, `screen_status_async`). `async def` 인 까닭: 첫 답을 기다리는 동안
    # 스레드풀 자리를 쥐지 않는다(차가운 편 수십 개가 다른 동기 라우트를 굶기지 않게) - 파일 읽기 · 계산은 화면 읽기의 줄(`_screen_reads`)이 이어서 한다.
    doc = await _screen_reads.run(lambda: roster.get_agent(agent_id))
    if doc is None:
        dup = _duplicate_removed_status(agent_id)
        if dup is not None:
            return dup
        raise HTTPException(404, "Agent not found")
    # 설치 표의 다시 읽기는 화면용 캐시만 읽고 뒤에서 채우는 작업도 시작하지 않는다. 이미 도는 확인이 있으면 그렇다고 말해, 화면이 그 답을 이어 읽는다. 사람이 창으로 돌아온
    # 읽기(`opened`)만 확인을 깨운다 - 터미널에서 로그인하고 돌아온 때다(D864).
    if cached_only:
        if opened:
            return await screen_status_async(doc, opened=True)
        return await _screen_read(doc, lambda: _cached_status(doc, _status_refresh.get(agent_id), _first_answer_missing(doc)))
    if fresh:
        return await asyncio.to_thread(fresh_status, doc)
    return await screen_status_async(doc, wait=_STATUS_WAIT_MAX, opened=opened)


def fresh_status(doc: dict[str, Any]) -> dict[str, Any]:
    """로그인 창의 확인 - 그 자리에서 다시 잰다. 그 답으로 Chat 의 스위치가 바뀌면 엔진에 바로 알린다(D864). 로그인을 마친 사람은 곧 Chat 으로 돌아가는데, 엔진은 목록을 10초마다
    읽는다. 엔진이 목록을 되묻는 동안 이 답을 붙잡지 않는다.

    Nabla 가 띄우는 하네스(D880)는 늘 알리고 엔진이 들은 뒤에 답한다. 방금 넣은 키나 새로 깐 Node 는 앞뒤의 판정에 보이지 않지만, 엔진은 그 말을 들을 때 시작하지 못한 하네스를 다시
    해 본다. 이 답을 받은 화면은 곧 그 확인을 읽는다."""
    from backend import chat_engines

    before = chat_engines.setup_code(doc)
    status = agent_status(doc, fresh=True)
    if chat_engines.engine_driver(doc)["harness"] is not None:
        chat_engines.tell_engine()
    elif chat_engines.setup_code(doc) != before:
        threading.Thread(target=chat_engines.tell_engine, daemon=True, name="nabla-tell-engine").start()
    return status


# ── 화면의 상태 읽기(D642) ────────────────────────────────────────────────
# 화면(Chat 픽커 · Agents 카드)은 로스터의 편마다 이 라우트를 부른다. 예전엔 요청마다 공식 상태 명령(`claude auth status` · `codex login status`, 캐시 600초)과
# WSL 검사가 식었으면 그 자리에서 기다려, 캐시가 식은 뒤 Chat 을 열면 상태 점이 몇 초씩 비었다(10편 6갈래 7초 남짓, 2026-11-13 실측 · `scripts/load_bench.py` 의 stale).
# 지금은 표시용 읽기 범위(`availability.display_reads`)에서 캐시만 읽는다(`agent_status(cached_only=True)` - 모델 목록 · 선언 프로브 · 공식 상태 · WSL 검사 모두
# 서브프로세스 없이). 편마다 데몬 스레드 하나가 옛 계산(`agent_status`, 판정과 같은 엄격한 읽기)을 돌려 각 캐시를 TTL 대로 채운다(넓히지 않는다, 명령을 더 자주
# 띄우지도 않는다 - 수명 안이면 캐시를 쓴다). 동시에 도는 뒤 계산은 `_STATUS_REFRESH_SLOTS` 개까지다. 첫 답이 아직 없는 편(`_first_answer_missing`)만 그 계산을
# `wait` 초까지 기다리고, 그래도 안 끝났으면 `checking: true` 에 `logged_in: null`(모름)이다. 계산이 끝난 뒤에도 필요한 확인이 답을 못 받았으면(시간 초과 ·
# 오류 · 선언 프로브의 "못 물었다") `logged_in: null` 이다 - 빈 캐시의 대체 판정(`auth_file`)으로 "로그아웃" · "로그인됨" 을 단정하지 않는다(`_logged_in` 의
# `stale_ok` 규칙, 교차 검토 2차 P2). 공식 상태로 들은 "로그인됨" 은 다음 답까지 그대로 쓰고, 다시 재기가 `_OFFICIAL_MAX_STALE` 동안 내리
# 실패하면 모름이다(D864). 그 나이는 단조 시계로 잰다(`_official_age`, 교차 검토 2차 P2 - 벽시계를 되돌려도 상한이 늘지 않는다). 화면 표시용이다 - 비용 문(`spend_gate`)과 권한 문은 이 값을 읽지 않고 제 확인을 한다.
_STATUS_REFRESH_EVERY = 20.0          # 한 편의 뒤 계산 사이의 최소 간격(초) - 첫 답이 없는 편은 이 간격을 기다리지 않는다
_STATUS_WAIT_MAX = 20.0               # 첫 답을 기다리는 상한 - 공식 상태 명령의 상한(15초)보다 조금 길다(옛 라우트가 그 자리에서 기다리던 것과 같은 뜻)
_STATUS_REFRESH_SLOTS = threading.BoundedSemaphore(4)   # 동시에 도는 뒤 계산(벤더 상태 명령)의 상한 - 차가운 편이 많아도 벤더를 한꺼번에 두드리지 않는다
_OWN_CHECK_SLOTS = threading.BoundedSemaphore(4)        # 편 자신의 확인만의 상한 - 모델 목록을 채우는 긴 계산이 위의 자리를 다 쥐어도 로그인의 답은 온다(D864)
# 캐시만 읽는 화면 읽기의 줄 - Agent Hub 는 에이전트마다 한 번씩 한꺼번에 묻는다. 모델 목록 · Routine · 최근 실행은 어느 에이전트에게나 같은 값이라 한 번만 읽는다
_screen_reads = read_scope.Lane("nabla-screen-reads")


async def _screen_read(doc: dict[str, Any], read: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """화면 읽기 하나를 줄에 세운다. HTTP 편은 준비 점이 이 PC 의 모델 서버에 목록을 물으며 몇 초를 기다릴 수 있어 제 스레드에서 한다 - 다른 편을 세우지 않는다."""
    if doc.get("runtime") in roster.HTTP_RUNTIMES:
        return await asyncio.to_thread(read)
    return await _screen_reads.run(read)


_status_refresh: dict[str, "_Refresh"] = {}
_status_refresh_guard = threading.Lock()
_sharing: set[str] = set()          # 나머지 캐시(`_refill_shared`)를 채우는 중인 편


def invalidate_status_refresh(agent_id: str) -> None:
    with _status_refresh_guard:
        _status_refresh.pop(agent_id, None)


class _Refresh:
    """한 편의 뒤 계산 하나 - 그 편 자신의 답이 오면 `known` 을 세우고 기다리는 이벤트 루프의 future 들을 그 루프에서 푼다(스레드를 쥐고 기다리지 않게). `done` 은
    나머지 캐시까지 다 채운 것이다."""

    def __init__(self, started: float):
        self.started = started
        self.known = threading.Event()
        self.done = threading.Event()
        self._waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Future]] = []
        self._lock = threading.Lock()

    def finish(self) -> None:
        self.answered()
        self.done.set()

    def answered(self) -> None:
        with self._lock:
            self.known.set()
            waiters, self._waiters = self._waiters, []
        for loop, future in waiters:
            try:
                loop.call_soon_threadsafe(_settle, future)
            except RuntimeError:                       # 닫힌 루프 - 기다리던 요청은 이미 없다
                pass

    def waiter(self) -> "asyncio.Future[None]":
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        with self._lock:
            if self.known.is_set():
                future.set_result(None)
            else:
                self._waiters.append((loop, future))
        return future


def _settle(future: "asyncio.Future[None]") -> None:
    if not future.done():
        future.set_result(None)


def _refresh_status(doc: dict[str, Any], *, urgent: bool, every: float = _STATUS_REFRESH_EVERY) -> Optional[_Refresh]:
    """이 편의 상태 캐시를 뒤에서 채운다 - 자기 확인은 편마다 하나만 돈다. 시작한 지 `every` 초 안이면 다시 띄우지 않는데, 첫 답이 없거나 자격 파일이 바뀐(`urgent`) 편은
    띄운다(로그인 직후의 편이 간격 때문에 옛 판정에 머물지 않게). 도는(또는 방금 띄운) 계산을 돌려준다. 그 답으로 Chat 의 스위치가 바뀌면 엔진에 바로 알린다."""
    agent_id = str(doc.get("id") or "")
    if not agent_id:
        return None
    now = time.monotonic()
    with _status_refresh_guard:
        hit = _status_refresh.get(agent_id)
        if hit and (not hit.known.is_set() or (not urgent and now - hit.started < every)):
            return hit
        ref = _Refresh(now)

        def run() -> None:
            from backend import availability, chat_engines

            before = chat_engines.setup_code(doc)
            try:
                # 뒤 작업의 읽기(D642) - 판정과 같은 엄격한 읽기이되 앞당긴 재측정의 "최근에 쓰인 명령" 으로 세지 않는다(화면만 열린 동안 벤더 호출이 dev 와 같게)
                with availability.background_reads(looking=True):
                    with _OWN_CHECK_SLOTS:
                        _refill(doc)                   # 이 편의 공식 상태나 프로브가 제 캐시를 TTL 대로 채운다
                    ref.answered()
                    if chat_engines.setup_code(doc) != before:
                        chat_engines.tell_engine()     # 엔진은 목록을 10초마다 읽는다 - 켜지거나 꺼질 계정을 그때까지 기다리게 하지 않는다(D864)
                    with _status_refresh_guard:
                        shared = agent_id not in _sharing     # 앞 계산이 아직 나머지를 채우는 중이면 그것 하나로 충분하다
                        if shared:
                            _sharing.add(agent_id)
                    if shared:
                        try:
                            with _STATUS_REFRESH_SLOTS:
                                _refill_shared(doc)
                        finally:
                            with _status_refresh_guard:
                                _sharing.discard(agent_id)
            except Exception:  # noqa: BLE001 — 뒤 계산의 실패가 화면 읽기를 막지 않는다(다음 읽기가 다시 띄운다)
                pass
            finally:
                ref.finish()

        _status_refresh[agent_id] = ref
        # 잠금 안에서 띄운다 - 밖에서 띄우면 시작 전의 틈에 다른 읽기가 "안 돈다" 로 보고 하나를 더 띄운다
        threading.Thread(target=run, daemon=True, name=f"nabla-status:{agent_id}").start()
    return ref


def _probe_command(doc: dict[str, Any], merged: dict[str, Any]) -> Optional[str]:
    """선언 프로브의 실행 명령 이름 — `storage.list_models` 를 부르지 않고 `engine.command` 와 표시용 `merged` 에서만 읽는다(D927)."""
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    for raw in (engine.get("command"), merged.get("command")):
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return None


def _first_answer_missing(doc: dict[str, Any]) -> bool:
    """이 편의 캐시에 아직 쓸 만한 답이 없는가 - 물어야 할 공식 상태(Claude Code · Codex, `_official_asks`)의 답이 없거나 `_OFFICIAL_MAX_STALE` 를 넘겼다,
    선언된 인증 프로브의 답이 없거나 표시 상한을 넘겼다, WSL 검사가 한 번도 안 돌았다. 낡았지만 상한 안의 답은 거짓이다(그 값을 내고 뒤에서 다시 잰다).
    선언 프로브의 "못 물었다"(None)는 물어서 받은 답이라 거짓이다 - 다시 기다려도 수명(300초) 동안은 같은 None 이고, 화면은 그것을 모름으로 그린다
    (`availability.login_state(stale_ok=True)`). 명령을 띄우지 않는다."""
    from backend import availability

    engine = doc.get("engine") or {}
    if engine.get("wsl_distro"):
        from backend import agent_catalog
        return agent_catalog.cached_detections() is None
    if agent_status_mod.official_view(doc)[0] == "ok":
        return False                                   # 상한 안의 공식 답이 있다(물을 수 있는지는 볼 것도 없다 - `which` 를 아낀다)
    if agent_status_mod.official_asks(doc):
        return True                                    # 물어야 할 공식 확인의 답이 없거나 상한을 넘겼다
    merged = _probe_entry(doc)
    if availability._probe_decl(merged) is None:
        return False
    cmd = _probe_command(doc, merged)
    if not cmd or not harness_catalog.installed_path(cmd):
        return False                                   # 깔리지 않은 CLI 는 프로브를 띄울 수 없어 첫 답을 기다리지 않는다(D927)
    answer = availability.cached_probe_answer(merged)
    return answer is None or answer[0] >= availability._AUTH_PROBE_MAX_STALE


def _probe_entry(doc: dict[str, Any]) -> dict[str, Any]:
    """이 편의 선언된 인증 프로브가 실린 엔트리 - 명령을 띄우지 않는다."""
    from backend import availability

    with read_scope.scope(), availability.display_reads():
        entry = _model_entry(doc) or {}
    return harness_catalog.auth_entry(doc, entry)


def _cached_status(doc: dict[str, Any], ref: Optional[_Refresh], missing: bool) -> dict[str, Any]:
    running = ref is not None and not ref.known.is_set()
    status = agent_status(doc, cached_only=True)
    if missing and running and _first_answer_missing(doc):
        status["logged_in"] = None                 # 첫 답 전의 대체 판정은 싣지 않는다 - 모른다
        status["checking"] = True
    elif running:
        status["rechecking"] = True                # 마지막 답을 그대로 내고 지금 다시 재는 중이다 - 화면은 그 답을 그린 채 곧 다시 묻는다(D864)
    return status


def _status_due(doc: dict[str, Any], *, opened: bool = False) -> tuple[bool, Optional[_Refresh]]:
    """(첫 답이 아직 없는가, 이 읽기가 깨운 뒤 계산)."""
    if opened:
        from backend import availability

        availability.person_came(_probe_entry(doc))
    missing = _first_answer_missing(doc)
    return missing, _refresh_status(doc, urgent=missing or agent_status_mod.official_due(doc))


def screen_status(doc: dict[str, Any], *, wait: float = 0.0) -> dict[str, Any]:
    """화면이 읽는 한 편의 상태(동기 판 - 계측 · 시험이 부른다). 순서는 위 머리말."""
    missing, ref = _status_due(doc)
    if missing and ref is not None:
        ref.known.wait(max(0.0, min(float(wait or 0.0), _STATUS_WAIT_MAX)))
    return _cached_status(doc, ref, missing)


async def screen_status_async(doc: dict[str, Any], *, wait: float = 0.0, opened: bool = False, check_local_model: bool = True) -> dict[str, Any]:
    """라우트가 부르는 판 - 첫 답을 기다리는 동안 스레드를 쥐지 않는다(뒤 계산이 끝나면 이벤트 루프의 future 가 풀린다)."""
    missing, ref = await _screen_reads.run(lambda: _status_due(doc, opened=opened))
    if missing and ref is not None:
        try:
            await asyncio.wait_for(ref.waiter(), timeout=max(0.0, min(float(wait or 0.0), _STATUS_WAIT_MAX)))
        except asyncio.TimeoutError:
            pass

    def read() -> dict[str, Any]:
        # 다른 컴퓨터도 로그인 확인은 깨우되, 이 PC 의 모델 목록은 여기서 직접 열었을 때만 묻는다.
        # 판별과 카드 계산이 같은 표시용 모델 행을 읽게 한다.
        with read_scope.scope():
            if not check_local_model and agent_status_mod.on_this_computer(doc, _probe_entry(doc)):
                return {}
            return _cached_status(doc, ref, missing)

    return await _screen_read(doc, read)


def warm_display_checks(docs: Optional[list[dict[str, Any]]] = None) -> frozenset[str]:
    """표시용 화면 읽기가 식거나 빈 로그인 · WSL 확인을 보았을 때 뒤 확인을 대상마다 한 번씩만 깨운다(D927).

    호출자 스레드를 기다리게 하지 않는다. 이미 깬 선언 프로브의 공유 열쇠를 돌려주어
    모델 목록(`registry_models`)이 같은 명령을 두 번 띄우지 않게 한다."""
    from backend import agent_catalog, availability
    from backend.accounts import identity as account_identity

    items = roster.list_agents() if docs is None else docs
    seen_official: set[tuple[str, Optional[str]]] = set()
    seen_probes: set[str] = set()
    warmed_wsl = False
    for doc in items:
        if not isinstance(doc, dict) or doc.get("enabled") is False or doc.get("runtime") in roster.HTTP_RUNTIMES:
            continue
        if (doc.get("engine") or {}).get("wsl_distro"):
            if not warmed_wsl and agent_catalog.cached_detections() is None:
                warmed_wsl = True
                _refresh_status(doc, urgent=True)
            continue
        if agent_status_mod.official_asks(doc):
            target = account_identity.target(doc, include_cursor=True)
            if target is not None and target not in seen_official:
                seen_official.add(target)
                cached = account_identity.for_agent(doc, cached_only=True)
                stale = (
                    cached is None
                    or agent_status_mod._official_age(cached) >= account_identity._ttl(target[0], cached)
                )
                if stale:
                    _refresh_status(
                        doc,
                        urgent=agent_status_mod.official_due(doc) or agent_status_mod.official_view(doc)[0] != "ok",
                    )
            continue
        merged = _probe_entry(doc)
        decl = availability._probe_decl(merged)
        if decl is None:
            continue
        cmd = _probe_command(doc, merged)
        if not cmd or not harness_catalog.installed_path(cmd):
            continue
        shared = availability._shared_key(*decl)
        if shared in seen_probes:
            continue
        seen_probes.add(shared)
        answer = availability.cached_probe_answer(merged)
        ttl = availability._AUTH_PROBE_LATE_TTL if shared in availability._probe_late else availability._AUTH_PROBE_TTL
        if answer is None or answer[0] >= ttl:
            _refresh_status(doc, urgent=answer is None or answer[0] >= availability._AUTH_PROBE_MAX_STALE)
    return frozenset(seen_probes)


@router.put("/registry/roster/{agent_id}/yolo")
async def set_agent_yolo(agent_id: str, request: Request, body: Any = Body(None)):
    """`Start chats with Full access` 스위치(`backend/chat_yolo.py`) — 브라우저 세션만이다. 새 대화의 기본을 넓히는 동작이고 기계 토큰 · 연결 열쇠로 켜지면 안 된다.
    Full access 를 걸 수 없는 에이전트에는 켜지 않는다(켜 둬도 기본이 바뀌지 않는 스위치를 화면에 남기지 않는다). 끄기는 언제나 된다."""
    from backend import chat_permissions, chat_yolo, repository_edit
    from backend.api_auth import require_session

    require_session(request, "Changing how chats start needs the Nabla window on this computer")
    on = body.get("enabled") if isinstance(body, dict) else None
    if not isinstance(on, bool) or set(body) != {"enabled"}:
        raise HTTPException(400, "Send only enabled as true or false")

    def apply() -> bool:
        with repository_edit.transaction():
            doc = roster.get_agent(agent_id)
            if doc is None:
                raise HTTPException(404, "Agent not found")
            if on:
                cell = (chat_permissions.attach([doc])[0].get("chat_permissions") or {}).get("modes", {}).get("full") or {}
                if not cell.get("available"):
                    raise HTTPException(409, cell.get("note") or "This agent can't run with Full access")
            return chat_yolo.set_enabled(agent_id, on)

    return {"id": agent_id, "yolo": await asyncio.to_thread(apply)}


@router.get("/registry/roster/{agent_id}/inventory")
def roster_agent_inventory(agent_id: str):
    """이 에이전트의 하네스가 들고 있는 MCP 서버 · 플러그인(`harness_inventory`) — 서버를 띄우지 않는 설정 층이다.

    에이전트 상세의 `MCP & plugins` 보기가 열려 있는 동안 주기적으로 부른다. 마지막 연결 확인 결과가 있으면 `live` 에 같이 싣는다.
    """
    from backend import harness_inventory

    try:
        return harness_inventory.inventory(agent_id)
    except KeyError:
        raise HTTPException(404, "Agent not found")


@router.get("/registry/roster/{agent_id}/instructions")
def roster_agent_instructions(agent_id: str):
    """이 에이전트의 CLI 가 스스로 읽는 사용자 범위 지시 파일(`harness_instructions`, D692) — 읽기만 하고 경로는 고정 표에서만 나온다.

    에이전트 상세의 System prompt 구역이 Nabla 의 글 위에 보인다. 파일 글은 응답에만 싣는다(기록하지 않는다).
    """
    from backend import harness_instructions

    try:
        return harness_instructions.view(agent_id)
    except KeyError:
        raise HTTPException(404, "Agent not found")


@router.get("/registry/roster/{agent_id}/settings")
def roster_agent_settings(agent_id: str):
    """사용자 범위 CLI 설정에서 허용된 항목을 요약한다(D695)."""
    from backend import harness_settings

    try:
        return harness_settings.view(agent_id)
    except KeyError:
        raise HTTPException(404, "Agent not found")


# `require_session` 은 브라우저 세션 모두를 받는다 - 이 PC 의 앱, tailnet 브라우저 세션(D180), 다른 기기에서 Google 로 들어온 owner 세션(D510)
_SWITCH_SESSION = "Switching an agent's tools needs a browser session. Sign in to Nabla in this browser and try again."


def _inventory_switch(agent_id: str, kind: str, ident: str, body: Any) -> dict:
    """`MCP & plugins` 의 스위치 한 번(D693) - 몸은 `{enabled}` 하나다. 문(세션 · 사람 확인)은 부르는 라우트가 먼저 지난다."""
    from backend.harness_inventory import switches

    on = body.get("enabled") if isinstance(body, dict) else None
    if not isinstance(on, bool) or set(body) != {"enabled"}:
        raise HTTPException(400, "Send only enabled as true or false")
    try:
        return switches.set_enabled(agent_id, kind, ident, on)
    except KeyError:
        raise HTTPException(404, "Agent not found")
    except switches.SwitchError as e:
        raise HTTPException(e.status, str(e))


@router.put("/registry/roster/{agent_id}/inventory/servers/{name}")
def roster_agent_inventory_server(agent_id: str, name: str, request: Request, body: Any = Body(None)):
    """MCP 서버 한 줄을 그 CLI 자기 설정에서 켜고 끈다(D693) - 이 PC 의 그 CLI 전체(터미널 포함)가 바뀐다.

    브라우저 세션만이다(승인 정책과 상관없이) - 에이전트가 기계 토큰이나 연결 열쇠로 자기 도구를 끄고 켜지 못하게. 새로 읽은 인벤토리를 돌려준다.
    """
    from backend.api_auth import require_human, require_session

    require_session(request, _SWITCH_SESSION)
    require_human(request)
    return _inventory_switch(agent_id, "mcp", name, body)


@router.put("/registry/roster/{agent_id}/inventory/plugins/{plugin_id}")
def roster_agent_inventory_plugin(agent_id: str, plugin_id: str, request: Request, body: Any = Body(None)):
    """플러그인 한 줄을 그 CLI 자기 설정에서 켜고 끈다(D693). 주소는 인벤토리 줄의 `id` 다(다른 마켓의 같은 이름 플러그인을 가른다).
    문과 몸은 서버 스위치와 같다."""
    from backend.api_auth import require_human, require_session

    require_session(request, _SWITCH_SESSION)
    require_human(request)
    return _inventory_switch(agent_id, "plugins", plugin_id, body)


@router.post("/registry/roster/{agent_id}/inventory/check")
def roster_agent_inventory_check(agent_id: str):
    """연결 확인 — 하네스가 서버를 실제로 띄워 붙어 본다(stdio 서버 실행 · `npx` 내려받기 가능). 사람이 누를 때만 돈다."""
    from backend import harness_inventory

    try:
        return harness_inventory.check(agent_id)
    except KeyError:
        raise HTTPException(404, "Agent not found")
    except harness_inventory.NoLiveCheck as e:
        raise HTTPException(400, str(e))


@router.post("/registry/roster/{agent_id}/probe")
def roster_agent_probe(agent_id: str):
    """이 에이전트의 headless · stream · resume 을 **실측**한다 (M1).

    ⚠️ 실제 CLI 를 부른다 — 통과하는 후보마다 모델이 한 번 답하므로 과금이 붙는다.
    그래서 등록 때 자동으로 돌지 않고 사용자가 누를 때만 돈다. 결과의 argv 는 저장 전
    응답에 그대로 실린다(D97).
    """
    from backend import availability, harness_probe

    doc = roster.get_agent(agent_id)
    if doc is None:
        raise HTTPException(404, "Agent not found")
    if (doc.get("engine") or {}).get("wsl_distro"):
        raise HTTPException(400, "WSL agents use their interactive terminal; headless probing is unavailable")
    if availability.auth_probe_state(_model_entry(doc) or {}, fresh=True) is False:
        # 로그아웃된 CLI 를 부르면 답 대신 로그인 페이지를 브라우저에 연다(agy) - 그 페이지가 주는 코드를 받을 곳이 없다
        raise HTTPException(400, "Sign in to this agent first")
    try:
        return harness_probe.probe_agent(agent_id)
    except harness_probe.ProbeError as e:
        raise HTTPException(
            400,
            api_errors.safe_api_detail(
                e,
                fallback="Agent probe failed. Try again.",
                logger=_log,
                context=f"roster_probe:{agent_id}",
            ),
        )


def _terminal_dim(value: Any) -> Optional[int]:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


@router.post("/registry/roster/{agent_id}/login")
async def roster_agent_login(agent_id: str, request: Request, body: Optional[dict[str, Any]] = None):
    """앱 안 로그인 터미널(D474) — 전역 API 인증·Host·Origin 검사에 더해 직접 연결한 로컬 UI만 연다.

    공식 고정 argv 를 PTY 세션으로 띄우고(`agent_login`) 세션 정보를 돌려준다. 화면은 이 응답이 아니라 `WS /terminals/{id}/stream` 으로만
    나가며, 그 스트림도 같은 문(`terminal.api.login_denied`)을 지난다. 본문은 창 크기(`cols` · `rows`)만 읽는다 — 명령 · 환경은 받지 않는다.
    세션에 이벤트 루프를 명시하고 스레드에서 연다. 삭제 잠금을 기다려도 이벤트 루프를 막지 않는다.
    """
    from backend import agent_login, repository_edit
    from backend.terminal import session as term
    from backend.terminal.api import login_denied

    reason = login_denied(request.scope, request.headers)
    if reason:
        raise HTTPException(403, reason)
    doc = await asyncio.to_thread(roster.get_agent, agent_id)
    if doc is None:
        raise HTTPException(404, "Agent not found")
    size = body if isinstance(body, dict) else {}
    try:
        plan = await asyncio.to_thread(agent_login.plan, doc)
        session = await asyncio.to_thread(agent_login.start, plan,
                                          cols=_terminal_dim(size.get("cols")), rows=_terminal_dim(size.get("rows")),
                                          on_finished=lambda: invalidate_status_refresh(agent_id), loop=asyncio.get_running_loop())
    except KeyError:
        raise HTTPException(404, "Agent not found") from None
    except repository_edit.DocumentConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except (OSError, term.SessionError):
        raise HTTPException(503, "Could not open the local login terminal")
    return {**session.info(), "opened": True}


@router.post("/registry/roster/{agent_id}/logout")
async def roster_agent_logout(agent_id: str, request: Request):
    """앱 안 Sign out - 그 등록의 공식 로그아웃 하위 명령(`agent_installers.LOGOUT_COMMANDS` 의 고정 argv)을 그 계정 폴더로 한 번 돌린다(`agent_logout.logout`).

    문은 설치 · 갱신 창과 같다: 로그인 창의 문(`terminal.api.login_denied` - 직접 연결한 로컬 UI 또는 D510 의 원격 owner 세션)에 더해 브라우저 세션만
    (`require_session`) 이다. 어느 로그인을 쓸지 바꾸는 일이라 기계 토큰 · 연결 열쇠 · tailnet 신원 머리로는 열지 않는다 - 에이전트가 토큰으로 제 계정을 로그아웃시키지
    못하게. 본문은 읽지 않는다(명령 · 환경 · 경로를 받지 않는다). 끝나면 화면의 상태 읽기가 그 등록을 다시 잰다."""
    from backend import agent_logout
    from backend.api_auth import require_session
    from backend.terminal.api import login_denied

    reason = login_denied(request.scope, request.headers)
    if reason:
        raise HTTPException(403, reason)
    require_session(request, "Signing out an agent needs the Nabla window on this computer")
    doc = await asyncio.to_thread(roster.get_agent, agent_id)
    if doc is None:
        raise HTTPException(404, "Agent not found")
    try:
        await asyncio.to_thread(agent_logout.logout, doc)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    finally:
        invalidate_status_refresh(agent_id)
    return {"signed_out": True, "agent_id": agent_id}


@router.post("/agent-catalog/{harness_id}/setup")
async def agent_catalog_setup(harness_id: str, request: Request, body: Optional[dict[str, Any]] = None):
    """설치 · 갱신 · 갈아타기 창(D519, D862) — 공식 고정 문장(`agent_installers`)을 PTY 세션으로 실행한다. 창이 문장을 보인 뒤 사람이 Enter 를 눌렀을 때만 부른다.

    문은 로그인 창과 같다(`terminal.api.login_denied`)에 더해 브라우저 세션만(`require_session`) 이다: 이 PC 에 프로그램을 깔고 바꾸는 일이라 기계 토큰 ·
    연결 열쇠 · tailnet 신원 머리로는 열지 않는다. 이 PC 에서는 직접 연결한 로컬 UI 이고(LAN · 원격 흔적은 거절), 다른 기기에서는 D510 의 원격 owner 세션
    하나다 — D510 이 그 세션을 이 PC 의 owner 와 같게 받고 원격 전용 제한을 두지 않기로 했고 PC 로그인 터미널도 같은 까닭으로 받는다. 멤버 · 사무실 LAN 의
    계정 세션은 `HOST` 능력표에서 먼저 닫힌다. 본문은 `action`(install | update | switch)과 창 크기만 읽는다 — 명령 · 환경 · 경로는 받지 않는다. 깔린 판이 갱신 하위
    명령을 모르면 `plan` 이 실행하지 않고 400 이다(`agent_setup.update_supported`, 갈아타기는 `switch_supported`). 화면은 응답이 아니라 `WS /terminals/{id}/stream` 으로 나간다. `async def` 인
    까닭은 로그인 창과 같다."""
    from backend import agent_setup
    from backend.api_auth import require_session
    from backend.terminal import session as term
    from backend.terminal.api import login_denied

    reason = login_denied(request.scope, request.headers)
    if reason:
        raise HTTPException(403, reason)
    require_session(request, "Installing, updating or switching an agent needs the Nabla window on this computer")
    size = body if isinstance(body, dict) else {}
    try:
        setup = await asyncio.to_thread(agent_setup.plan, harness_id, size.get("action"))
        session = agent_setup.start(setup, cols=_terminal_dim(size.get("cols")), rows=_terminal_dim(size.get("rows")))
    except KeyError:
        raise HTTPException(404, "Unknown agent CLI")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except (OSError, term.SessionError):
        raise HTTPException(503, "Could not open the local setup terminal")
    return {**session.info(), "opened": True, "action": setup.action, "command": setup.command, "source": setup.source}


@router.get("/agent-catalog/{harness_id}/version")
def agent_catalog_version(harness_id: str):
    """깔린 판(`<CLI> --version`, 모델 호출 없음) — 설치 · 갱신 창이 전후에 한 번씩 읽는다. 문장이 있는지(`offer`)도 같이 싣는다."""
    from backend import agent_setup

    try:
        out = agent_setup.version(harness_id)
    except KeyError:
        raise HTTPException(404, "Unknown agent CLI")
    return {**out, "offer": agent_setup.offer(harness_id)}


@router.get("/agent-catalog")
def agent_catalog_list(refresh: bool = False):
    from backend import agent_catalog
    return agent_catalog.snapshot(refresh)


@router.put("/agent-catalog/{harness_id}/enabled")
def agent_catalog_enabled(harness_id: str, request: Request, body: dict[str, Any]):
    if body.get("enabled") is True:
        from backend.api_auth import require_human
        require_human(request)
    from backend import agent_catalog
    from backend.accounts import store as account_store
    try:
        return agent_catalog.set_enabled(harness_id, body.get("distro"), body.get("enabled"))
    except (account_store.DuplicateAccountError, account_store.AccountVerificationError) as exc:
        raise HTTPException(409, str(exc))
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc))


@router.put("/agent-catalog/default")
def agent_catalog_default(body: dict[str, Any]):
    from backend import agent_catalog
    try:
        return agent_catalog.set_default(body.get("agent_id"))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
