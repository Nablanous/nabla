"""모델 가용성 자동 감지.

원칙: 모든 모델×인터페이스는 **카탈로그에** 항상 노출하고,
가용성(키/CLI 설치/인증 상태)만 활성·비활성을 결정한다. models.json 의 available 은
**수동 강제 비활성 오버라이드**로만 쓴다(예: 벤더 인증 정책 변경으로 CLI 사망) — true 는 무시하고
항상 자동 감지 결과를 쓴다.

⚠️ 2026-08-02 변경 — **UI 픽커는 이 원칙을 따르지 않는다.** 미가용 모델을 '비활성 항목'으로
같이 그리던 것을 그만두고, 연결된 것만 보여준다(frontend/src/lib/models.js). 키를 안 넣은 API
엔트리 5개가 목록의 절반을 차지해 "지금 뭘 쓸 수 있는지"가 안 읽혔기 때문이다.
여기(카탈로그·API 응답)는 그대로 전량 + available/availability_reason 을 내려보낸다 —
무엇이 왜 안 되는지는 사이드바 '활성화된 모델 보기'와 설정 화면이 계속 보여준다.

감지 규칙:
  - interface=cli: 어댑터 구현 여부 → AgentStatus 의 설치 · 인증 판정
  - interface=api: api.format 어댑터 구현 여부 → api_key_env 환경변수 존재
    (api_key_env=null 인 로컬 서버(Ollama)는 포트 응답으로 판정)

결과는 짧은 TTL 로 캐시한다(모든 run/validate 가 list_models 를 부르므로).

모델 은퇴(retirement)
--------------------
위 감지 규칙만으로는 **벤더가 은퇴시킨 모델을 걸러내지 못한다** — CLI 는 설치돼 있고
로그인도 돼 있으므로 "사용 가능"으로 판정되지만, 그 모델명을 넘기면 실행 중에 404 가 난다.
프론티어 모델은 대략 분기마다 회전하고 카탈로그는 손으로 관리하므로, 은퇴일을 적어둘
자리가 없으면 **조용히 깨진다**.

그래서 엔트리에 선택적으로 은퇴일을 단다(모델명 → YYYY-MM-DD):

    {"id": "claude-code", "cli_model": "claude-x", "submodels": ["claude-x", "claude-y"],
     "retire_after": {"claude-y": "2026-08-05"}}

- 기본 모델(cli_model / api.model)이 은퇴일을 지나면 **엔트리 자체가 미가용**이 된다.
- 노드가 `model.submodel` 로 은퇴한 모델을 지목하면 실행 전 프리플라이트가 막는다.
- 은퇴 `RETIRE_WARN_DAYS`일 전부터 `enrich_models` 가 `retiring` 필드로 알린다(차단은 안 함).

은퇴일은 자동으로 알 수 없다 — 벤더 폐기 공지를 보고 손으로 적는다. 분기마다 확인할 것.
"""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from backend import harness_acp, model_catalog
from backend.env import load_env

if TYPE_CHECKING:
    from backend.agent_status import AgentStatus, Purpose

# 어댑터 구현 여부는 adapters.adapter_target() 이 단일 출처다 — 여기서 목록을 복제하면
# 한쪽만 고쳤을 때 "등록은 되는데 픽커에서 사라지는" 무증상 실패가 난다(D62).
def _has_adapter(entry: dict[str, Any]) -> bool:
    from backend.executor.adapters import adapter_target

    return adapter_target(entry) is not None

_TTL_SECONDS = 15.0
_cache: dict[str, tuple[float, bool, str]] = {}
# 표시용 읽기(`display_reads`, D642)의 답만 담는 15초 캐시 - 판정용 `_cache` 와 열쇠 공간이 따로다(판정은 이것을 읽지 않는다)
_display_cache: dict[str, tuple[float, bool, str]] = {}

# 인증 생존 프로브는 서브프로세스라 15s 로는 못 돈다(매 list_models 마다 fork).
_AUTH_PROBE_TTL = 300.0
# `fresh` 읽기(로그인 흐름의 3초 폴링, S7)도 이보다 젊은 결과는 다시 쓴다 — 폴링 3초·프로브 4초라
# 바닥이 없으면 폴링마다 서브프로세스가 쌓인다.
_AUTH_PROBE_FRESH_FLOOR = 10.0
_AUTH_PROBE_TIMEOUT = 10.0
# 기다리는 판정이 없는 측정(화면의 뒤 계산 · 예열 · 앞당긴 재측정)의 상한 — 바쁜 PC 에서 `agy models` 는 20초를 넘긴다. 짧으면 로그인한 사람이 모름으로 보인다
_AUTH_PROBE_PATIENT_TIMEOUT = 45.0
# 시간 안에 못 들은 답("모른다")의 수명 — 5분을 지키면 잠깐 바빴던 PC 가 그동안 내내 모름이다. 로그인됨 다음에 온 "모른다" 도 같다(D864 - 망이 잠깐 끊긴
# 것이다). 앞당김과 `fresh` 의 바닥은 여느 답과 같다
_AUTH_PROBE_LATE_TTL = 120.0
# 로그아웃으로 들은 답의 수명 — 화면이나 Chat 이 그 에이전트를 읽어서 시작한 확인에서만(`background_reads(looking=True)`, D864), `_AUTH_PROBE_OUT_FOR` 동안만이다.
# 5분을 지키면 터미널에서 `agy` 로 마친 로그인을 그동안 모른다. 화면의 뒤 계산 간격(`roster_api._STATUS_REFRESH_EVERY`, 20초)보다 짧아야 계산마다 다시 묻는다 -
# 같으면 한 번 걸러 묻게 돼 40초가 걸린다
_AUTH_PROBE_OUT_TTL = 15.0
# 그렇게 자주 재는 동안 — 로그아웃을 처음 들은 때와 사람이 그 에이전트의 화면을 열거나 창으로 돌아온 때부터다. 그 뒤로는 여느 답처럼 5분을 지킨다. 엔진은 목록을 밤낮없이
# 10초마다 읽고, 열어 둔 Agent Hub 는 사람이 자리를 비워도 1분마다 읽는다(설치본의 창은 가려져도 "보임" 이다) — 끝이 없으면 `agy`(하나에 300~690 MB)가 밤새 1분마다 뜬다
_AUTH_PROBE_OUT_FOR = 600.0
# 수명이 끝나기 전에 미리 다시 잰다(D642) — 그 명령의 가장 새 값(자기 열쇠 · 같은 명령의 공유 열쇠 가운데 새것)의 나이가 `TTL - 이 값` 을 넘긴 읽기는
# 수명 안의 값을 그대로 내고 데몬 스레드에 재측정을 맡긴다. 기동 예열(`warm_usage`)이 60초마다 목록을 읽으므로 이 구간에 읽기가 하나는 들어 수명이
# 끝나기 전에 새 값이 선다 — 판정용 읽기(실행 전 검사 · 등급 고르기)가 TTL 을 넘긴 값을 그 자리에서 기다리는 일이 사라진다. 앞당김은 수명 안의 값을
# 내는 것이라 판정 길을 dev 보다 느슨하게 하지 않는다(dev 의 예외 - 루프 스레드는 식은 값을 낸다, 아래 `auth_probe_state` - 는 그대로다, D642).
# 재측정은 **공유 명령 열쇠마다 하나**만 돌고, 앞당김은 `_AUTH_PROBE_USE_WINDOW` 안에 판정용 읽기가 있었던 명령에만
# 건다(PR #558 교차 검토 2차 P2) — 뒤 작업의 읽기(`background_reads`: 기동 예열 · 화면의 뒤 계산)만 있는 명령은 dev 처럼 수명이 끝난 뒤에 잰다.
# 그래서 벤더 호출은 명령마다 쉬는 동안 시간당 12회(dev 와 같다), 쓰는 동안 많아야 15회다(간격 240초) — 그 명령을 나눠 쓰는 엔트리 수와 무관하다.
_AUTH_PROBE_REFRESH_AHEAD = 60.0
# 앞당김을 거는 "최근에 쓰인 명령" 의 창(초) — 이 안에 판정용 읽기(뒤 작업 · 표시용이 아닌 읽기)가 있었던 명령만 앞당겨 잰다
_AUTH_PROBE_USE_WINDOW = 1800.0
# 표시용 읽기(`display_reads`)가 낡은 값을 받는 상한 — 이보다 오래된 값은 모른다(None)로 읽는다. 재측정이 계속 못 돌아도 옛 답이 끝없이 보이지 않게
_AUTH_PROBE_MAX_STALE = 3 * _AUTH_PROBE_TTL
# {key: (at, state, reason)} — state 는 True · False · None 셋. None("못 물어봤다")도 캐시한다:
# 못 도는 CLI 를 5분에 한 번만 두드린다.
_probe_cache: dict[str, tuple[float, Optional[bool], str]] = {}
_probe_binaries: dict[str, str] = {}
_probe_late: set[str] = set()        # 마지막 물음이 답을 못 들은 명령(공유 열쇠) — 그 답은 `_AUTH_PROBE_LATE_TTL` 만 지킨다
# 공유 열쇠 → 마지막으로 들은 "로그인됨" 의 시각. 다음 물음이 답을 못 들어도 화면은 `_AUTH_PROBE_MAX_STALE` 까지 그 답을 보인다(D864). 로그아웃이라는 답이 오면
# 지운다. 표시용이다 - 판정 길은 읽지 않는다
_probe_signed_in: dict[str, float] = {}
_probe_out_since: dict[str, float] = {}      # 공유 열쇠 → `_AUTH_PROBE_OUT_FOR` 를 재기 시작한 때. 로그인됨이라는 답이 오면 지운다

# 표시용 읽기 범위(D642, D927) — 이 범위 안의 가용성 · 로그인 판정은 서브프로세스를 띄우지도 명령 잠금을 기다리지도 않고 캐시만
# 읽으며, 수명이 지난 값도 `_AUTH_PROBE_MAX_STALE` 까지 받는다. 그 답은 판정용 15초 캐시(`_cache`)에 적지 않는다. 주인의 화면 읽기
# (상태 · 모델 목록 · 로스터 · 고아 배너 · 원격 Agent Hub 등, `test_only_the_status_screen_opens_a_display_read` 가 잠근다)만 이 범위를 열고,
# **판정 길(실행 전 검사 · 비용 문 · 권한 문 · 등급 · 물러남 · 풀 · 자격)은 절대 열지 않는다.**
_display: ContextVar[bool] = ContextVar("nabla_availability_display", default=False)


@contextmanager
def display_reads() -> Iterator[None]:
    """표시용 읽기 범위를 연다 — 위 머리말."""
    token = _display.set(True)
    try:
        yield
    finally:
        _display.reset(token)


def display_only() -> bool:
    """지금 표시용 읽기 범위 안인가(`storage.list_models` 가 판정용과 다른 기억 열쇠를 쓰게 한다)."""
    return _display.get()


# 뒤 작업의 읽기 범위(D642, PR #558 교차 검토 2차) — 기다리는 판정이 없는 읽기(기동 예열 `main.warm_usage` · 화면의 뒤 계산 `roster_api._refresh_status`)다.
# 읽는 규칙(수명 · 판정)은 보통 읽기와 똑같고, 앞당긴 재측정의 "최근에 쓰인 명령" 으로만 세지 않는다 — 아무도 판정하지 않는 동안 예열이 벤더를 dev 보다
# 자주 두드리지 않게. 스레드는 컨텍스트를 물려받지 않으므로 뒤 작업이 제 스레드 안에서 연다.
_background: ContextVar[bool] = ContextVar("nabla_availability_background", default=False)
_looking: ContextVar[bool] = ContextVar("nabla_availability_looking", default=False)
# 공유 명령 열쇠 → 마지막으로 판정용 읽기가 그 명령을 찾은 단조 시각
_probe_used: dict[str, float] = {}


@contextmanager
def background_reads(*, looking: bool = False) -> Iterator[None]:
    """뒤 작업의 읽기 범위를 연다 — 위 머리말. `looking` 은 화면이나 Chat 이 그 에이전트의 상태를 읽어서 시작한 확인이다 - 로그아웃으로 들은 답을
    `_AUTH_PROBE_OUT_FOR` 동안 `_AUTH_PROBE_OUT_TTL` 마다 다시 잰다. 예열은 주지 않는다."""
    token, look = _background.set(True), _looking.set(looking)
    try:
        yield
    finally:
        _looking.reset(look)
        _background.reset(token)


def background_only() -> bool:
    """지금 뒤 작업의 읽기 범위 안인가 - 기다리는 판정이 없으므로 느린 명령을 더 기다려도 된다."""
    return _background.get()


def _note_use(entry: dict[str, Any]) -> None:
    """판정용 읽기가 이 엔트리의 선언 프로브 명령을 찾았다고 적는다(뒤 작업 · 표시용 읽기는 적지 않는다)."""
    if _background.get() or _display.get():
        return
    decl = _probe_decl(entry)
    if decl is not None:
        _probe_used[_shared_key(*decl)] = time.monotonic()


_probe_locks: dict[str, threading.Lock] = {}
_probe_locks_guard = threading.Lock()

# 은퇴 며칠 전부터 경고할지(벤더 공지 정책이 대체로 60일 이상이라 그에 맞춤)
RETIRE_WARN_DAYS = 60


def _cached(key: str, fn, *, store: Optional[dict[str, tuple[float, bool, str]]] = None) -> tuple[bool, str]:
    store = _cache if store is None else store
    now = time.monotonic()
    hit = store.get(key)
    if hit and now - hit[0] < _TTL_SECONDS:
        return hit[1], hit[2]
    with _probe_locks_guard:
        generation = _probe_generation
    ok, reason = fn()
    with _probe_locks_guard:
        if generation == _probe_generation:
            store[key] = (now, ok, reason)
    return ok, reason


def _probe_port(base_url: str) -> bool:
    """로컬 API 서버(Ollama 등) 응답 여부 — TCP 연결만 시도(0.2s). 닫힌 루프백 포트는 바로 답한다 — 이 판정은 모델 목록을 읽는 길에 서 있다."""
    from backend import local_models, loopback_ports

    if str(base_url or "").strip():
        u = local_models.parse_url(base_url)
        if u is None:
            return False
        host, port = u.hostname, loopback_ports.port_of(u.port, u.scheme)
    else:
        host, port = "localhost", 80
    return loopback_ports.port_open(host, port, 0.2)


def _binary_name(command: str) -> str:
    base = re.split(r"[\\/]", command)[-1].lower()
    return re.sub(r"\.(exe|cmd|bat|ps1)$", "", base)


def _is_agy_argv(cmd: Optional[list[str]]) -> bool:
    return bool(cmd) and _binary_name(cmd[0]) == "agy"


def _is_grok_argv(cmd: Optional[list[str]]) -> bool:
    return bool(cmd) and _binary_name(cmd[0]) == "grok"


def _probe_env(cmd: Optional[list[str]] = None) -> dict[str, str]:
    """프로브 서브프로세스 환경 — 실홈 변수(HOME 등)는 그대로, Nabla 의 `.env` 키·DB URL 은 뺀다(D117).

    예전엔 `os.environ` 을 통째로 넘겨 `.env` 의 API 키·DB URL 이 벤더 CLI(`agy models`·`grok models`)에 실렸다.
    실행은 `clean_env` 로 돌므로 프로브만 키를 보면, 예컨대 `XAI_API_KEY` 가 있을 때 grok 이 로그인된 것처럼 답해
    가용성은 초록인데 실제 실행은 미인증인 어긋남이 난다 — 실행과 같은 환경에서 묻는다.

    `cmd` 가 agy 면 자기 업데이트를 끈다(S19, `cli_common.agy_env`) — 어댑터가 같은 이름을 싣는다. 폴링을 꺼도 모델 목록 예열이
    약 5분마다 `agy models` 를 띄운다. grok 도 같다(`cli_common.grok_env`, D862). 다른 가족에는 싣지 않는다(가족마다 프로브 env == 어댑터 env).
    """
    from backend.executor.adapters.cli_common import agy_env, clean_env, grok_env, no_browser_env

    env = no_browser_env({**clean_env(), "NO_COLOR": "1"})
    if _is_grok_argv(cmd):
        return grok_env(env)
    return agy_env(env) if _is_agy_argv(cmd) else env


def _run_auth_probe(cmd: list[str], *, timeout: float = _AUTH_PROBE_TIMEOUT) -> subprocess.CompletedProcess:
    """`auth_probe` 의 서브프로세스 이음매(S7, 2026-09-07) — 테스트와 `tests/conftest.py` 가 여기를 갈아끼운다.

    실홈에서 돈다 — 로그인은 실홈에 있다(환경은 `_probe_env`). 예외(미설치·타임아웃)는 그대로 올린다.
    실행은 `cli_common.run_sync` 한 벌이다 — UTF-8 로 읽고, shim 을 펴고, 타임아웃이면 트리째 끝낸다.
    """
    from backend import command_admission, opencode_cli
    from backend.executor.adapters.cli_common import run_sync

    command_admission.admit(cmd, "auth_probe")        # 서버를 띄우는 쪽이 거는 문 - 없으면(공개 앱 기본) 아무 일도 안 한다
    argv, env = opencode_cli.launch(cmd, _probe_env(cmd))
    return run_sync(argv, timeout=timeout, env=env)


_Markers = str | tuple[str, ...]


def _lists_usable_models(cmd: list[str]) -> bool:
    """`opencode models` 인가 - 쓸 수 있는 모델만 찍는다(저장한 로그인 · 환경 변수의 키 · 설정 파일의 모델 · 로그인 없이 되는 모델을 가리지 않는다).
    하나도 없으면 아무것도 찍지 않아(1.19.6 실측) 로그아웃의 표지가 따로 없다."""
    return _binary_name(cmd[0]) == "opencode" and cmd[1:] == ["models"]


def _probe_decl(entry: dict[str, Any]) -> Optional[tuple[list[str], _Markers]]:
    """온전한 `auth_probe` 선언만 (command, marker) 로. 없거나 망가졌으면 None — 카탈로그 오타가
    멀쩡한 모델을 죽이면 안 된다."""
    probe = entry.get("auth_probe")
    if not isinstance(probe, dict):
        return None
    cmd = probe.get("command")
    marker = probe.get("unauthenticated_marker")
    if not (isinstance(cmd, list) and cmd and all(isinstance(c, str) for c in cmd)):
        return None
    if marker is None and _lists_usable_models(cmd):
        return list(cmd), ()
    if isinstance(marker, str) and marker:
        return list(cmd), marker
    if isinstance(marker, list) and marker and all(isinstance(item, str) and item for item in marker):
        return list(cmd), tuple(marker)
    return None


def _probe_key(entry: dict[str, Any], cmd: list[str]) -> str:
    # 로스터 `auth` 를 얹은 병합본(roster_api._logged_in)은 카탈로그 없는 에이전트에서 `id` 가 빠질 수
    # 있다 — 그때는 명령이 키다(같은 명령은 같은 답이다). 빈 문자열 키를 나눠 갖지 않는다.
    return str(entry.get("id") or " ".join(cmd))


def _shared_key(cmd: list[str], marker: _Markers) -> str:
    """같은 명령·같은 표지의 프로브가 나눠 쓰는 키 — 같은 CLI 를 가리키는 엔트리가 둘이면(argv 와 ACP, D135) 로그인 확인은 한 번만
    돈다. 엔트리마다 따로 물으면 캐시가 빈 직후의 모델 목록이 엔트리 수만큼 느려진다(grok 하나에 1.4초, 2026-09-28 실측).
    엔트리 키와 겹치지 않게 머리를 단다."""
    markers = (marker,) if isinstance(marker, str) else marker
    return "cmd\x1f" + "\x1f".join(cmd) + "\x1f" + "\x1f".join(item.lower() for item in markers)


def _adopt_shared(entry: dict[str, Any], key: str, cmd: list[str], marker: _Markers,
                  limit: float) -> Optional[tuple[float, Optional[bool], str]]:
    """같은 명령을 다른 엔트리가 `limit` 초 안에 쟀으면 그 결과를 이 엔트리의 것으로 적는다. 잰 시각은 그대로 옮긴다(나이를
    되돌리지 않는다). 사유는 이 엔트리의 선언에서 읽는다."""
    with _probe_locks_guard:
        hit = _probe_cache.get(_shared_key(cmd, marker))
        if not hit or time.monotonic() - hit[0] >= limit:
            return None
        reason = str((entry.get("auth_probe") or {}).get("reason") or "Auth expired") if hit[1] is False else ""
        own = (hit[0], hit[1], reason)
        _probe_cache[key] = own
        _probe_binaries[key] = _binary_name(cmd[0])
        return own


def _newest(entry: dict[str, Any], key: str, cmd: list[str], marker: _Markers) -> Optional[tuple[float, Optional[bool], str]]:
    """이 엔트리의 값과 같은 명령의 공유 값 가운데 새것 — 공유 값이 더 새면 이 엔트리의 것으로 옮겨 적는다(잰 시각은 그대로). 없으면 None.
    같은 명령을 나눠 쓰는 엔트리가 엇갈려 읽혀도 "이 명령을 언제 쟀나" 를 하나로 본다(PR #558 교차 검토 2차 P2 - 옛 자기 시각으로 앞당기면 한 명령을 거듭 쟀다)."""
    own = _probe_cache.get(key)
    shared = _probe_cache.get(_shared_key(cmd, marker))
    if shared and (own is None or shared[0] > own[0]):
        return _adopt_shared(entry, key, cmd, marker, float("inf"))
    return own


def _used_recently(cmd: list[str], marker: _Markers, now: float) -> bool:
    used = _probe_used.get(_shared_key(cmd, marker))
    return used is not None and now - used < _AUTH_PROBE_USE_WINDOW


def _on_event_loop_thread() -> bool:
    """이 스레드에서 asyncio 루프가 돌고 있는가 — 그렇다면 여기서 서브프로세스를 기다리면 서버 전체가 선다."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


# 루프 스레드가 부탁한 백그라운드 재측정 · 앞당긴 재측정 — 공유 명령 열쇠마다 하나만 돈다(A-12, D642). 스레드 이름은 부탁한 엔트리의 열쇠다
_bg_probes: dict[str, threading.Thread] = {}
_bg_guard = threading.Lock()
# clear_cache 세대 — 백그라운드 재측정이 비워진 캐시에 옛 결과를 적지 않게 한다
_probe_generation = 0


def _matches_marker(output: str, marker: str) -> bool:
    if marker[0].isdigit():
        return re.search(r"(?<!\d)" + re.escape(marker.lower()), output) is not None
    return marker.lower() in output


def _authenticated_output(cmd: list[str], stdout: str) -> bool:
    """측정된 명령의 성공 출력만 로그인 근거로 쓴다. 모르는 명령이나 출력은 모름이다."""
    binary = _binary_name(cmd[0])
    args = cmd[1:]
    output = re.sub(r"\x1b\[[0-9;]*m", "", stdout)
    if binary in {"agy", "antigravity"} and args == ["models"]:
        return any(re.fullmatch(r"[\w.-]+\t[^\t]+(?:\t.*)?", line) for line in output.splitlines())
    if binary == "grok" and args == ["models"]:
        # grok-build 하나는 비로그인 상태에서도 나오는 폴백이다. 2.x 의 폴백은 `default` 하나이고, 로그인하면 첫 줄이 그렇다고 말한다(D862).
        # API 키로 도는 첫 줄("You are using XAI_API_KEY.")은 로그인이 아니라 여기 걸리지 않는다.
        return bool(re.search(r"(?m)^\s*(?:[-*]\s+)?grok-[0-9][\w.-]*\b", output)
                    or re.search(r"(?m)^\s*You are logged in with\b", output))
    if binary in {"cursor", "cursor-agent", "devin"} and args in (["status"], ["auth", "status"]):
        return bool(re.search(r"(?im)^\s*Logged in\b", output))
    if _lists_usable_models(cmd):
        return bool(re.search(r"(?m)^[\w.@-]+/\S+\s*$", output))
    return False


def _probe_now(entry: dict[str, Any], key: str, cmd: list[str], marker: _Markers, *, patient: bool = False) -> Optional[bool]:
    """명령 잠금 안에서 잰다. 로그인 종료 전에 시작된 프로브가 비운 캐시를 채우면 안 된다. `patient` 와 뒤 작업의 읽기는 느린 명령을 더 기다린다."""
    with _probe_locks_guard:
        generation = _probe_generation
    state: Optional[bool]
    late = False
    try:
        r = _run_auth_probe(cmd, timeout=_AUTH_PROBE_PATIENT_TIMEOUT if patient or _background.get() else _AUTH_PROBE_TIMEOUT)
    except Exception as exc:  # noqa: BLE001 — 못 물어봤다(미설치·타임아웃)는 "안 됐다" 가 아니다
        state, late = None, isinstance(exc, subprocess.TimeoutExpired)
    else:
        output = ((r.stdout or "") + "\n" + (r.stderr or "")).lower()
        markers = (marker,) if isinstance(marker, str) else marker
        if any(_matches_marker(output, item) for item in markers):
            state = False
        elif r.returncode == 0 and _authenticated_output(cmd, r.stdout or ""):
            state = True
            if _is_grok_argv(cmd) and cmd[1:] == ["models"]:
                from backend import model_discovery

                model_discovery.note_grok_models(r.stdout or "")      # 2.x 가 모델 목록을 말하는 유일한 자리다(D862)
        else:
            state = False if r.returncode == 0 and _lists_usable_models(cmd) and not output.strip() else None
    reason = ""
    if state is False:
        reason = str((entry.get("auth_probe") or {}).get("reason") or "Auth expired")
    with _probe_locks_guard:
        if generation == _probe_generation:
            at = time.monotonic()
            shared = _shared_key(cmd, marker)
            if state is True:
                _probe_signed_in[shared] = at
                _probe_out_since.pop(shared, None)
            elif state is False:
                _probe_signed_in.pop(shared, None)
                _probe_out_since.setdefault(shared, at)
            late = late or (state is None and shared in _probe_signed_in)
            (_probe_late.add if late else _probe_late.discard)(shared)
            _probe_cache[key] = (at, state, reason)
            _probe_cache[shared] = (at, state, "")
            _probe_binaries[key] = _probe_binaries[shared] = _binary_name(cmd[0])
            # 뒤 확인이 끝나면 다음 표시 읽기가 15초 표시 캐시를 기다리지 않고 새 답을 바로 본다(D927)
            _display_cache.clear()
    return state


def _refresh_in_background(entry: dict[str, Any], key: str, cmd: list[str], marker: _Markers,
                           *, within: float = _AUTH_PROBE_FRESH_FLOOR) -> None:
    """루프 스레드 대신 데몬 스레드가 재측정한다 — 같은 명령(공유 열쇠)은 한 번에 하나만. 잠금도 명령 단위라 같은 명령의 두 엔트리가
    나란히 묻지 않는다. 잠금을 쥔 뒤 그 명령의 가장 새 값이 `within` 초 안이면 재지 않는다(그 사이 누가 쟀다 - 그 값을 이 엔트리로 옮긴다).
    루프 스레드의 부탁은 dev 대로 `_AUTH_PROBE_FRESH_FLOOR`, 앞당긴 재측정은 `TTL - 앞당김` 이다 — 앞당김 간격이 명령마다 지켜진다."""
    shared_key = _shared_key(cmd, marker)
    with _probe_locks_guard:
        lock = _probe_locks.setdefault(shared_key, threading.Lock())

    def _run() -> None:
        try:
            with lock:
                hit = _newest(entry, key, cmd, marker)
                if hit and time.monotonic() - hit[0] < within:
                    return                        # 그 사이 이 명령을 누가 쟀다(이 엔트리든 같은 명령의 다른 엔트리든)
                _probe_now(entry, key, cmd, marker, patient=True)
        finally:
            with _bg_guard:
                _bg_probes.pop(shared_key, None)

    with _bg_guard:
        if shared_key in _bg_probes:
            return
        t = threading.Thread(target=_run, daemon=True, name=f"nabla-auth-probe:{key}")
        _bg_probes[shared_key] = t
    t.start()


def _disabled_in_background(entry: dict[str, Any]) -> bool:
    """뒤 작업(`background_reads`)에서 비활성화된 프로바이더의 CLI 프로브를 건너뛸지 판정한다."""
    if not _background.get() or model_catalog.endpoint_of(entry) is not None:
        return False
    cmd = entry.get("command")
    binary = _binary_name(cmd) if isinstance(cmd, str) and cmd else ""
    provider = {
        "claude": "claude",
        "codex": "codex",
        "kimi": "kimi",
        "grok": "grok",
        "agy": "antigravity",
        "antigravity": "antigravity",
        "cursor": "cursor",
        "cursor-agent": "cursor",
        "gemini": "gemini",
    }.get(binary)
    if provider is None:
        return False
    from backend import usage

    try:
        return provider in usage.disabled_providers()
    except Exception:  # noqa: BLE001 — 비활성 판정 오류가 가용성 읽기를 깨뜨리지 않게
        return False


def auth_probe_state(entry: dict[str, Any], *, fresh: bool = False) -> Optional[bool]:
    """`auth_probe` 가 말하는 로그인 상태 — True · False · None("못 물어봤다"), S7.

    순서: 캐시(나이 < TTL, `fresh` 면 < FLOOR) → 같은 명령의 캐시(`_shared_key`) → 명령 잠금 → 캐시 재확인 → 실행 → 판정 → 저장.
    판정: 예외 → None · 마커(lower) ∈ stdout+stderr(lower) → False · 종료코드 0 + 확인된 성공 출력 → True · 그 외 → None.
    선언이 없거나 망가졌으면 None.

    ⚠️ **이벤트 루프 스레드에서는 서브프로세스를 띄우지도, 키 잠금을 기다리지도 않는다(A-12).** async 경로
    (`create_run` 의 `model_id` 해석·노드 채팅의 엔트리 조회)가 `storage.list_models()` → `enrich_models` 를 거쳐
    여기 닿으면, 캐시가 식은 5분마다 `agy models`(약 4초, 상한 10초)가 루프를 막아 다른 run 의 스트림·정지 API
    가 굶었다. 거기서는 캐시(식었어도)를 그대로 내고 재측정은 데몬 스레드에 맡긴다 — 캐시가 없으면 None("모른다").

    스레드(스레드풀의 라우트 · 실행 전 판정)에서는 TTL 이 지난 값을 내지 않고 그 자리에서 잰다 — dev 와 같다(D642, PR #558 교차 검토 1차 P1 - 이
    PR 은 판정 길을 dev 보다 느슨하게 하지 않는다. 위 루프 스레드의 예외는 dev 에서 물려받은 것이다). 대신 최근에 판정용 읽기가 있었던 명령은 수명이 끝나기 전에 미리 다시 잰다(`_AUTH_PROBE_REFRESH_AHEAD`): 그 명령의 가장 새 값의
    나이가 `TTL - 앞당김` 을 넘긴 읽기는 수명 안의 값을 그대로 내고 데몬 스레드 하나(공유 명령 열쇠마다)가 다시 잰다(교차 검토 2차 P2). 낡은 값을 받는
    것은 표시용 읽기(`cached_auth_probe_state(stale_ok=True)`)뿐이다.
    """
    decl = _probe_decl(entry)
    if decl is None:
        return None
    if not fresh and _disabled_in_background(entry):
        return cached_auth_probe_state(entry)
    cmd, marker = decl
    key = _probe_key(entry, cmd)
    _note_use(entry)
    hit = _newest(entry, key, cmd, marker)          # 이 엔트리의 값 또는 같은 명령을 다른 엔트리가 더 나중에 잰 값
    ttl = _AUTH_PROBE_LATE_TTL if _shared_key(cmd, marker) in _probe_late else _AUTH_PROBE_TTL
    now = time.monotonic()
    if hit and hit[1] is False and _looking.get() and now - _probe_out_since.get(_shared_key(cmd, marker), now) < _AUTH_PROBE_OUT_FOR:
        ttl = _AUTH_PROBE_OUT_TTL
    limit = _AUTH_PROBE_FRESH_FLOOR if fresh else ttl
    if hit and now - hit[0] < limit:
        lead = ttl - _AUTH_PROBE_REFRESH_AHEAD          # 자주 재는 동안(`_AUTH_PROBE_OUT_TTL`)은 음수다 - 앞당기면 방금 들은 답을 그 자리에서 또 묻는다
        if not fresh and 0 < lead <= now - hit[0] and _used_recently(cmd, marker, now):
            # 수명이 끝나기 전에 새 값을 세운다 - 이 읽기는 수명 안의 값이다
            _refresh_in_background(entry, key, cmd, marker, within=lead)
        return hit[1]
    if _on_event_loop_thread():
        _refresh_in_background(entry, key, cmd, marker)
        return hit[1] if hit else None
    with _probe_locks_guard:
        lock = _probe_locks.setdefault(_shared_key(cmd, marker), threading.Lock())
    # 뒤의 확인은 느린 명령을 오래 쥔다 - 그 답을 기다리는 판정도 제 상한까지만 기다리고, 넘기면 못 물어본 것과 같다
    if not lock.acquire(timeout=_AUTH_PROBE_PATIENT_TIMEOUT if _background.get() else _AUTH_PROBE_TIMEOUT):
        return None
    try:
        hit = _probe_cache.get(key)
        if hit and time.monotonic() - hit[0] < limit:
            return hit[1]                       # 남이 방금 잰 결과 — 단일 비행
        shared = _adopt_shared(entry, key, cmd, marker, limit)
        if shared is not None:
            return shared[1]
        return _probe_now(entry, key, cmd, marker)
    finally:
        lock.release()


def cached_auth_probe_state(entry: dict[str, Any], *, stale_ok: bool = False) -> Optional[bool]:
    """캐시에 있는 프로브 결과만(S12 Setup 띠) — 서브프로세스를 띄우지 않는다. 캐시가 차갑거나 TTL 이 지났으면 None("모른다").
    Setup 띠는 로스터 편 전부를 훑으므로 편마다 최대 `_AUTH_PROBE_TIMEOUT` 초의 프로브를 직렬로 띄우면 안 된다 — 카드가 채운 캐시를 읽는다.
    `stale_ok` 는 표시용 읽기(D642)만 준다 — TTL 이 지난 값도 `_AUTH_PROBE_MAX_STALE` 까지 받고, 마지막 물음이 답을 못 들었으면 그 전에 들은 "로그인됨" 을
    같은 상한까지 받는다(D864). 판정 길은 주지 않는다."""
    decl = _probe_decl(entry)
    if decl is None:
        return None
    limit = _AUTH_PROBE_MAX_STALE if stale_ok else _AUTH_PROBE_TTL
    for key in (_probe_key(entry, decl[0]), _shared_key(*decl)):          # 자기 열쇠가 먼저, 같은 명령의 공유 열쇠가 다음(dev 순서)
        hit = _probe_cache.get(key)
        if hit and time.monotonic() - hit[0] < limit:
            return _last_signed_in(decl) if stale_ok and hit[1] is None else hit[1]
    return None


def _last_signed_in(decl: tuple[list[str], _Markers]) -> Optional[bool]:
    at = _probe_signed_in.get(_shared_key(*decl))
    return True if at is not None and time.monotonic() - at < _AUTH_PROBE_MAX_STALE else None


def person_came(entry: dict[str, Any]) -> None:
    """사람이 그 에이전트의 화면을 열었거나 그 화면이 뜬 창으로 돌아왔다 — 로그아웃으로 들은 답을 다시 `_AUTH_PROBE_OUT_FOR` 동안 자주 잰다. 명령을 띄우지 않는다."""
    decl = _probe_decl(entry)
    if decl is None:
        return
    shared = _shared_key(*decl)
    with _probe_locks_guard:
        if shared in _probe_out_since:
            _probe_out_since[shared] = time.monotonic()


def cached_probe_answer(entry: dict[str, Any]) -> Optional[tuple[float, Optional[bool]]]:
    """이 엔트리(또는 같은 명령)의 캐시된 프로브 답 `(나이 초, 상태)` — 없으면 None. 상태 None 은 "물었는데 못 답했다" 이고 답이 없는 것과 다르다."""
    decl = _probe_decl(entry)
    if decl is None:
        return None
    found = [hit for hit in (_probe_cache.get(_probe_key(entry, decl[0])), _probe_cache.get(_shared_key(*decl))) if hit]
    if not found:
        return None
    newest = max(found, key=lambda hit: hit[0])
    return time.monotonic() - newest[0], newest[1]


def login_state(entry: dict[str, Any], *, fresh: bool = False, probe: bool = True, stale_ok: bool = False) -> Optional[bool]:
    """로그인 판정 규칙 — **한 자리**(S7, D110 보완). 카드(`roster_api`)와 스캔(`harness_catalog`)이 같이 부른다.
    `probe=False` 는 프로브를 새로 띄우지 않고 캐시만 본다(S12 Setup 띠) — 규칙의 순서는 같다: 캐시된 CLI 의 말 → `auth_file` → None.

    CLI 의 말(`auth_probe`)이 먼저다 — `auth_file` 은 "그 CLI 가 토큰을 어디에 두는가" 에 대한
    우리 추측이고 agy 1.1.27 에서 그 추측이 틀렸다(파일이 없는데 로그인돼 있다, 2026-09-07 실측).
    프로브가 못 돌면(None) 파일 선언이 남은 근거이고, 그것도 없으면 None 이다 — "안 됐다" 와
    "모른다" 는 다른 말이다(D110). `stale_ok` 는 `probe=False` 의 캐시 읽기에 표시용 낡은 값을 허락한다(D642, 화면의 상태 읽기만).
    """
    return login_evidence(entry, fresh=fresh, probe=probe, stale_ok=stale_ok)[0]


def login_evidence(entry: dict[str, Any], *, fresh: bool = False, probe: bool = True,
                   stale_ok: bool = False) -> tuple[Optional[bool], str]:
    """`login_state` 의 몸 - 판정과 함께 **무엇이 판정했는가**(`endpoint_key` · `auth_probe` · `auth_file` · `none`)를 낸다.
    상태 스냅숏(`agent_status`)이 근거를 데이터로 싣는 데 쓴다. 규칙과 순서는 `login_state` 독스트링 그대로다."""
    if model_catalog.endpoint_of(entry) is not None:
        return model_catalog.key_present(entry), "endpoint_key"   # 구독 로그인이 아니라 키 변수 — 이 행은 로그인과 무관하다
    if _probe_decl(entry) is not None:
        state = auth_probe_state(entry, fresh=fresh) if probe else cached_auth_probe_state(entry, stale_ok=stale_ok)
        if state is not None:
            return state, "auth_probe"
        if stale_ok:
            # 표시용 읽기(D642, PR #558 교차 검토 2차 P2): 선언된 확인이 답을 못 받았다(아직 · 시간 초과 · 오류 · 표시 상한 넘김) - 파일 추측으로 "로그인됨" ·
            # "로그아웃" 을 단정하지 않는다. 판정 길(못 물으면 파일)은 dev 그대로다
            return None, "auth_probe"
    auth_file = entry.get("auth_file")
    if auth_file:
        from backend import safepath
        from backend.accounts import store as accounts

        raw = str(auth_file)
        if "\0" in raw or safepath.network_path(raw):
            return False, "auth_file"
        path = Path(raw).expanduser()
        if os.name == "nt" and accounts.leads_to_network(path):
            return False, "auth_file"
        return path.is_file(), "auth_file"
    return None, "none"


def _unreadable(field: str) -> tuple[bool, str]:
    """손으로 고친 `models.json` 행의 틀린 꼴 - 그 행만 쓸 수 없고 목록은 선다."""
    return False, f"Its {field} in models.json can't be read"


def _cli_snapshot(entry: dict[str, Any], agent: Optional[dict[str, Any]], *, purpose: Purpose) -> AgentStatus:
    from backend import agent_status

    return agent_status.snapshot(agent or {"id": entry.get("id"), "runtime": "cli"}, entry=entry, purpose=purpose)


def _cli_block(entry: dict[str, Any], agent: Optional[dict[str, Any]], snap: AgentStatus, *, cached_only: bool = False) -> str:
    if snap.unavailable_reason == "not_installed":
        return "CLI not installed"
    if snap.auth.source == "endpoint_key":
        if snap.logged_in is False:
            name = entry["endpoint"].get("api_key_env")
            return ("API key not configured" if cached_only or model_catalog.env_name_problem(name) else
                    f"No API key (add {name} to your .env or in Settings › API keys)")
        return ""
    if snap.auth.source == "harness_key":
        # 팀에서는 하네스가 아니라 Nabla 가 그 키로 요청을 보낸다(D880) - 하네스 자신의 로그인만 있으면(모름) Chat 은 되어도 팀은 안 된다
        harness = harness_acp.by_command(entry.get("command"))
        if snap.logged_in is False or (harness is not None and not harness_acp.nabla_key(harness)):
            name = getattr(harness, "key", None)
            return "API key not configured" if cached_only or not name else f"No API key (add {name} in Agent Hub › Providers)"
    if snap.unavailable_reason == "signed_out":
        if cached_only:
            return "Sign in required"
        if snap.auth.source == "auth_probe":
            from backend import harness_catalog

            merged = harness_catalog.auth_entry(agent or {}, entry)
            return str((merged.get("auth_probe") or {}).get("reason") or "Auth expired")
        return "Auth required (not logged in)"
    return {
        "key_missing": "API key not configured",
        "key_name_missing": "No API key name configured",
        "account_invalid": "Agent account configuration is invalid",
        "status_error": "Agent status could not be checked",
    }.get(snap.unavailable_reason, "")


def _cli_declaration_block(entry: dict[str, Any]) -> str:
    if not _has_adapter(entry):
        return "CLI adapter not implemented"
    if not isinstance(entry.get("command", ""), str):
        return _unreadable("command")[1]
    if why := harness_acp.teams_refusal(entry):
        return why
    auth_file = entry.get("auth_file")
    if auth_file is not None and not isinstance(auth_file, str) and model_catalog.endpoint_of(entry) is None:
        return _unreadable("auth_file")[1]
    return ""


def _check_cli(entry: dict[str, Any], agent: Optional[dict[str, Any]] = None) -> tuple[bool, str]:
    if why := _cli_declaration_block(entry):
        return False, why
    snap = _cli_snapshot(entry, agent, purpose="screen" if display_only() else "preflight")
    why = _cli_block(entry, agent, snap)
    if why:
        return False, why
    return True, "CLI available (custom endpoint)" if snap.auth.source == "endpoint_key" else "CLI available"


INSTALLED_CHECK_TIMEOUT = 0.75   # 초 — 로컬 서버에 그 모델이 설치됐는지 묻는 한 번의 상한(`local_models.installed_model_check`)


def _is_labs_api_entry(entry: dict[str, Any]) -> bool:
    """저장된 엔트리가 Nabla Labs 계약 endpoint URL 을 가리키는 API 모델인가(D720)."""
    if entry.get("interface", "cli") != "api":
        return False
    api = entry.get("api")
    if not isinstance(api, dict):
        return False
    base_url = api.get("base_url")
    if not isinstance(base_url, str):
        return False
    from backend import local_models

    try:
        return local_models.is_labs_endpoint_url(base_url)
    except (ValueError, UnicodeError):
        return False


def _check_api(entry: dict[str, Any]) -> tuple[bool, str]:
    api = entry.get("api") if isinstance(entry.get("api"), dict) else {}
    if not _has_adapter(entry):
        return False, f"API adapter not implemented ({api.get('format') or 'unspecified'})"
    key_env = api.get("api_key_env")
    if key_env is not None and not isinstance(key_env, str):
        return _unreadable("api_key_env")
    base_url = api.get("base_url", "")
    if not isinstance(base_url, str):
        return _unreadable("base_url")
    from backend import local_models

    if base_url.strip() and local_models.parse_url(base_url) is None:
        return _unreadable("base_url")

    if local_models.is_labs_endpoint_url(base_url):
        # Labs endpoint 는 api_key_env 설정 여부 · display_only 여부와 무관하게 항상 실시간 descriptor 판정을 거친다(D720).
        if not local_models.is_loopback_url(base_url):
            return False, "Labs is only read on this computer"
        if not _probe_port(base_url):
            return False, local_models.LABS_OFF
        model = api.get("model")
        target_model = model.strip() if isinstance(model, str) else ""
        if not target_model:
            return False, "Choose a model in Labs"
        present, why, detail = local_models.installed_model_check(base_url, target_model, weights_digest=api.get("weights_digest"),
                                                                  timeout=INSTALLED_CHECK_TIMEOUT)
        if present is not True:
            return False, why or local_models.LABS_UNREADABLE
        if detail and not detail.get("agent_capable", True):
            role = str(detail.get("role") or "specialized")
            return False, f"Model '{target_model}' is a {role} model, not an agent model"
        if key_env:
            return False, "Models in Labs don't use an API key"
        return True, "Local API available"
    if key_env:
        if model_catalog.env_name_problem(key_env):
            return _unreadable("api_key_env")
        if not os.environ.get(key_env):
            # 키를 넣는 자리(S19) — Settings 의 칸은 재시작 없이 먹는다. 손으로 고친 .env 는 기동 때만 읽힌다(`env.load_env`)
            return False, f"No API key (add {key_env} in Settings › API keys)"
        return True, "API available"
    # 키 불필요 = 일반 로컬 서버(Ollama · LM Studio · llama.cpp · vLLM) → 포트 응답 + 실제 모델 설치 확인
    if not _probe_port(base_url):
        return False, "Local server not responding (start Ollama)"
    model = api.get("model")
    target_model = model.strip() if isinstance(model, str) else ""
    if target_model and not display_only():
        if local_models.is_loopback_url(base_url):
            # 목록 · 실행 준비가 늘 부르는 판정이라 짧게 묻는다 - 그 안에 답이 없으면 아래의 포트 판정을 그대로 쓴다
            present, why, detail = local_models.installed_model_check(base_url, target_model, timeout=INSTALLED_CHECK_TIMEOUT)
            if present is False:
                return False, why
            if present is True and detail and not detail.get("agent_capable", True):
                role = str(detail.get("role") or "specialized")
                return False, f"Model '{target_model}' is a {role} model, not an agent model"
    return True, "Local API available"


def default_model_name(entry: dict[str, Any]) -> str | None:
    """submodel 을 지정하지 않은 노드가 실제로 쓰게 되는 모델명. 문자열이 아닌 값은 이름이 아니다."""
    if entry.get("interface") == "api":
        api = entry.get("api")
        name = api.get("model") if isinstance(api, dict) else None
    else:
        name = entry.get("cli_model")
    return name if isinstance(name, str) else None


def retire_map(entry: dict[str, Any]) -> dict[str, date]:
    """{모델명: 은퇴일}. 파싱 불가한 값은 조용히 버린다(카탈로그 오타가 실행을 막으면 안 됨)."""
    out: dict[str, date] = {}
    for name, raw in (entry.get("retire_after") or {}).items():
        try:
            out[str(name)] = date.fromisoformat(str(raw))
        except (TypeError, ValueError):
            continue
    return out


def days_until_retire(
    entry: dict[str, Any], model_name: str | None, *, today: date | None = None
) -> int | None:
    """남은 일수. None = 은퇴일 미기록. 0 = 오늘까지. 음수 = 이미 은퇴."""
    if not isinstance(model_name, str) or not model_name:
        return None
    d = retire_map(entry).get(model_name)
    if d is None:
        return None
    return (d - (today or date.today())).days


def retired_name(entry: dict[str, Any], submodel: Any, effort: Any = None) -> str | None:
    """노드가 적은 서브모델을 은퇴 표의 이름으로 잇는다 - 표에 그대로 있으면 그 이름, 없으면 None.

    표시명에 강도가 박힌 벤더(agy 의 `GPT-OSS 120B (Medium)`)는 화면이 (모델 × 강도) 두 축으로 저장한다(`single.split_submodel_efforts`) - 노드에는
    base(`GPT-OSS 120B`)와 강도만 남아 은퇴 표의 표시명과 글자가 다르다. 그 base 의 변종이 목록에 **하나도 남지 않았을 때만** 은퇴한 변종으로 잇는다
    (고른 강도의 변종, 없으면 첫 변종). 변종이 하나라도 살아 있으면 어댑터가 그 변종으로 돌리므로(`AntigravityCLIAdapter._display_name`) 막지 않는다.
    """
    if not isinstance(submodel, str) or not submodel:
        return None
    table = retire_map(entry)
    if submodel in table:
        return submodel
    from backend.single import split_effort_suffix

    gone = [name for name in table if (parts := split_effort_suffix(name))[1] and parts[0] == submodel]
    if not gone:
        return None
    listed = [s for s in (entry.get("submodels") or []) if isinstance(s, str)]
    if submodel in listed or any(split_effort_suffix(s)[0] == submodel for s in listed):
        return None
    want = str(effort or "").strip().lower()
    return next((name for name in gone if want and split_effort_suffix(name)[1] == want), gone[0])


def retired_reason(entry: dict[str, Any], submodel: Any, effort: Any = None, *, today: date | None = None) -> str | None:
    """노드가 적은 (서브모델, 강도)가 이미 은퇴한 모델을 가리키면 날짜가 든 사유, 아니면 None.

    전체 표시명(`GPT-OSS 120B (Medium)`)과 화면이 저장하는 두 축 표현(`GPT-OSS 120B` + medium)이 같은 답을 낸다(`retired_name`). 실행 전 검사
    (`unavailable_models_in`)와 강도 문(`runs_api` — 은퇴한 base 는 강도 목록이 비어 강도 문구로 먼저 거절되던 자리)이 이 한 판정을 쓴다."""
    name = retired_name(entry, submodel, effort) or (submodel if isinstance(submodel, str) and submodel else None)
    left = days_until_retire(entry, name, today=today)
    return _retired_reason(entry, name or "", left) if left is not None and left < 0 else None


def retiring_models(entry: dict[str, Any], *, today: date | None = None) -> dict[str, int]:
    """{모델명: 남은 일수} — 경고 임계 이내이거나 이미 지난 것만."""
    out: dict[str, int] = {}
    for name in retire_map(entry):
        left = days_until_retire(entry, name, today=today)
        if left is not None and left <= RETIRE_WARN_DAYS:
            out[name] = left
    return out


def _retired_reason(entry: dict[str, Any], name: str, left: int) -> str:
    when = retire_map(entry)[name].isoformat()
    return f"model retired ({name}, {when} — {-left}d ago). Choose another model"


def turned_off(entry: dict[str, Any]) -> bool:
    """사람이 끈 행인가. 가용성을 재지 않은 행은 `available: false` 가 그 표지다."""
    return bool(entry.get("model_disabled", entry.get("available") is False))


def row_ended(entry: dict[str, Any], *, today: date | None = None) -> bool:
    """이 행에 살아 있는 모델이 하나도 없는가 - 기본 모델이 은퇴일을 지났고 목록에 남은 이름도 모두 은퇴했다(새로 고침이 고정한 목록 포함).

    그런 행은 고르는 목록에서 빠진다. 행 자체는 남는다: 이미 그 모델을 적은 에이전트와 팀이 끝난 날을 듣고 멈추려면 이 행의 은퇴 표가 있어야 한다.
    설치 · 로그인 · 키가 없어 지금 못 쓰는 행은 여기 들지 않는다(날짜만 본다)."""
    def gone(name: Any) -> bool:
        left = days_until_retire(entry, name, today=today)
        return left is not None and left < 0

    return gone(default_model_name(entry)) and all(gone(name) for name in entry.get("submodels") or [])


def ended_reason(entry: dict[str, Any], submodel: Any, effort: Any = None, *, today: date | None = None) -> str | None:
    """이 행의 (서브모델, 강도)로 시작하면 은퇴한 모델을 부르게 될 때 그 사유, 아니면 None. 적은 이름이 먼저고, 비웠으면 행의 기본 모델이다."""
    if gone := retired_reason(entry, submodel, effort, today=today):
        return gone
    dflt = default_model_name(entry)
    left = days_until_retire(entry, dflt, today=today)
    if left is None or left >= 0 or (submodel and not row_ended(entry, today=today)):
        return None
    return "Default " + _retired_reason(entry, dflt or "", left)


def agent_ended_model(agent: dict[str, Any], row: dict[str, Any] | None, *, today: date | None = None) -> tuple[str, date] | None:
    """이 에이전트의 설정이 부를 모델이 이미 은퇴했으면 `(모델 이름, 끝난 날)`, 아니면 None. 적은 이름이 먼저고, 비웠으면 모델이 모두 은퇴한 행의 기본 모델이다."""
    engine = agent.get("engine") if isinstance(agent.get("engine"), dict) else {}
    if not isinstance(row, dict) or engine.get("model_source") == "cli":
        return None
    sub = engine.get("submodel")
    name = sub if isinstance(sub, str) and sub.strip() else default_model_name(row) if row_ended(row, today=today) else None
    left = days_until_retire(row, name, today=today)
    return (name, retire_map(row)[name]) if name and left is not None and left < 0 else None


def agent_ended_reason(agent: dict[str, Any], model: Any = None, effort: Any = None, *, today: date | None = None) -> str | None:
    """이 에이전트를 지금 시작하면 은퇴한 모델을 부르게 될 때 그 사유, 아니면 None. `model` 은 그 자리가 고른 `{id, submodel}` 이고 없으면 에이전트의 설정이다.
    CLI 를 재지 않는 행으로 읽는다. 권한 · 설치의 거절이 끝난 날을 가리기 전에 묻는 자리(봇 대화 · 공유 세션)가 쓴다."""
    from backend import roster

    engine = agent.get("engine") if isinstance(agent.get("engine"), dict) else {}
    pick = model if isinstance(model, dict) and model.get("id") else {"id": engine.get("model_id") or agent.get("id"), "submodel": engine.get("submodel")}
    entry = roster.model_row(pick["id"]) if isinstance(pick.get("id"), str) else None
    return ended_reason(entry, pick.get("submodel"), effort, today=today) if entry else None


def _model_block(entry: dict[str, Any], *, today: Optional[date] = None) -> str:
    """모델 자체의 막힘. 목록의 계산 가용성과 등록의 수동 비활성화를 구분한다."""
    if turned_off(entry):
        return str(entry.get("unavailable_reason") or entry.get("availability_reason") or "Manually disabled (see registry notes)")
    # 은퇴는 CLI 설치·로그인 여부보다 먼저 본다 — 설치돼 있어도 그 모델명은 404 가 난다.
    # 캐시하지 않는다(날짜 기반이라 저렴하고, TTL 이 경계일을 넘길 이유가 없다).
    dflt = default_model_name(entry)
    left = days_until_retire(entry, dflt, today=today)
    return "Default " + _retired_reason(entry, dflt or "", left) if left is not None and left < 0 else ""


def check_availability(entry: dict[str, Any]) -> tuple[bool, str]:
    """모델 설정과 현재 실행 환경을 확인한다."""
    if why := _model_block(entry):
        return False, why
    if _is_labs_api_entry(entry):
        # Labs endpoint 는 15초 가용성 캐시 · 표시용 캐시를 타지 않고 매번 실시간 descriptor 판정을 잰다(D720)
        return _check_api(entry)
    iface = entry.get("interface", "cli")
    key = f"{entry.get('id')}|{iface}"
    if display_only():
        # 표시용 읽기(D642)의 답은 판정용 15초 캐시에 적지도 거기서 읽지도 않는다 - 낡은 프로브 값으로 지은 답이 실행 전 판정에 새지 않게. 자기 15초 캐시를 쓴다
        if iface == "cli":
            return _cached(key, lambda: _check_cli(entry), store=_display_cache)
        if iface == "api":
            return _cached(key, lambda: _check_api(entry), store=_display_cache)
        return False, f"Unknown interface: {iface}"
    _note_use(entry)            # 15초 캐시에 가려 프로브까지 안 닿는 판정용 읽기도 "최근에 쓰인 명령" 으로 센다(앞당긴 재측정, D642)
    if iface == "cli":
        return _cached(key, lambda: _check_cli(entry))
    if iface == "api":
        return _cached(key, lambda: _check_api(entry))
    return False, f"Unknown interface: {iface}"


def _cached_result(entry: dict[str, Any], agent: dict[str, Any], snap: Optional[AgentStatus]) -> tuple[bool, str]:
    if agent.get("enabled") is False:
        return False, "Agent disabled"
    if why := _model_block(entry):
        return False, why
    if agent.get("surface") == "pty":
        return False, "Interactive terminal only"
    if snap is not None:
        if "model_disabled" in entry and (why := _cli_declaration_block(entry)):
            return False, why
        why = _cli_block(entry, agent, snap, cached_only=True)
        if why:
            return False, why
        if snap.auth.source != "endpoint_key":
            return True, "Connected" if snap.logged_in else "Connected; authentication checked at run start"
        return True, "Configured; availability checked at run start"
    if entry.get("available") is not None:
        return (True, "Available") if entry["available"] else (False, str(entry.get("availability_reason") or "Unavailable"))
    key = (entry.get("api") or {}).get("api_key_env")
    if key and not os.environ.get(key):
        return False, "API key not configured"
    return True, "Configured; availability checked at run start"


def _cached_cli_snapshot(entry: dict[str, Any], agent: dict[str, Any]) -> Optional[AgentStatus]:
    if entry.get("interface", "cli") == "cli" and (
        "model_disabled" in entry or entry.get("available") is None
    ):
        return _cli_snapshot(entry, agent, purpose="cached")
    return None


def cached_available(entry: dict[str, Any], agent: dict[str, Any]) -> tuple[bool, str]:
    """프로브를 새로 돌리지 않는 캐시 기반 가용성 판정."""
    return _cached_result(entry, agent, _cached_cli_snapshot(entry, agent))


def cached_entry_status(entry: dict[str, Any], agent: dict[str, Any]) -> dict[str, Any]:
    """설치 · 로그인 · 가용성을 같은 캐시 전용 스냅숏에서 읽는다."""
    snap = _cached_cli_snapshot(entry, agent)
    explicit = entry.get("available")
    if snap is not None:
        installed = snap.installed is True
        state = snap.logged_in if installed else None
    elif explicit is not None:
        installed = bool(explicit)
        state = True if explicit else None
    else:
        installed = True
        key = (entry.get("api") or {}).get("api_key_env")
        state = bool(os.environ.get(key)) if key else True
    avail, reason = _cached_result(entry, agent, snap)
    return {"available": avail, "reason": reason, "installed": installed,
            "signed_in": {True: "yes", False: "no"}.get(state, "unknown")}


def cli_provider_id(entry: dict[str, Any], agent: dict[str, Any]) -> Optional[str]:
    """CLI 명령 이름에서 사용량 프로바이더 id 를 찾는다."""
    if entry.get("interface", "cli") != "cli" or agent.get("runtime") != "cli":
        return None
    if model_catalog.endpoint_of(entry) is not None:
        return None      # 구독의 사용량 창은 이 행의 것이 아니다 — 같은 명령(claude)이라도 다른 끝점의 종량 호출이다
    command = Path(str(entry.get("command") or "")).stem.lower()
    return {"claude": "claude", "codex": "codex", "kimi": "kimi", "grok": "grok",
            "agy": "antigravity", "antigravity": "antigravity"}.get(command)


def _declared_probe(entry: dict[str, Any]) -> Optional[tuple[list[str], _Markers]]:
    """이 모델 행을 판정할 때 실제로 도는 선언 프로브 - 행이 인증을 적지 않았으면 그 명령의 하네스 행이 적은 기본값이다(OpenCode 의
    `opencode models` 따위). 판정(`agent_status.auth_status`)이 읽는 병합본(`harness_catalog.auth_entry`)과 같은 것을 본다 - 행의 선언만 보면
    하네스 기본값으로 도는 프로브가 예열에서 빠져 혼자 차례로 돈다(2026-12-13 실측: 식은 목록 읽기에서 `opencode auth list` 가 예열 뒤에 따로 돌았다)."""
    from backend import harness_catalog

    try:
        return _probe_decl(harness_catalog.auth_entry({"id": entry.get("id"), "runtime": "cli"}, entry))
    except Exception:  # noqa: BLE001 - 예열 대상 고르기의 오류가 목록 읽기를 깨면 안 된다(판정 길이 그 행을 제 규칙으로 다시 읽는다)
        return _probe_decl(entry)


def warm_stale_display_probes(models: list[dict[str, Any]], *, skip_shared: frozenset[str] = frozenset()) -> None:
    """표시용 모델 목록이 식거나 빈 선언 프로브를 보았을 때 뒤에서 명령마다 한 번씩만 다시 잰다(D927). 호출자 스레드를 기다리게 하지 않는다."""
    from backend import harness_catalog

    now = time.monotonic()
    seen = set(skip_shared)
    for m in models:
        if not isinstance(m, dict) or turned_off(m):
            continue
        left = days_until_retire(m, default_model_name(m))
        if left is not None and left < 0:
            continue
        if m.get("interface", "cli") != "cli" or model_catalog.endpoint_of(m) is not None:
            continue
        cmd_name = m.get("command", "")
        if not isinstance(cmd_name, str) or not cmd_name or not _has_adapter(m):
            continue
        if not harness_catalog.installed_path(cmd_name):
            continue
        decl = _declared_probe(m)
        if decl is None:
            continue
        with background_reads():
            if _disabled_in_background(m):
                continue
        cmd, marker = decl
        shared = _shared_key(cmd, marker)
        if shared in seen:
            continue
        seen.add(shared)
        key = _probe_key(m, cmd)
        hit = _newest(m, key, cmd, marker)
        ttl = _AUTH_PROBE_LATE_TTL if shared in _probe_late else _AUTH_PROBE_TTL
        if hit is None or now - hit[0] >= ttl:
            _refresh_in_background(m, key, cmd, marker, within=ttl)


def _warm_uncached_cli_probes(models: list[dict[str, Any]]) -> None:
    """만료·미캐시된 서로 다른 CLI auth_probe 가 둘 이상이면 병렬로 한 번씩 미리 잰다(직렬 합산 대기 제거).
    일반 판정 경로(`check_availability` · `_check_cli`)를 그대로 쓰고,
    `background_reads()` 문맥을 작업자 스레드로 그대로 전달한다."""
    if display_only() or _on_event_loop_thread():
        return
    now = time.monotonic()
    pending: dict[str, dict[str, Any]] = {}
    for m in models:
        if m.get("available") is False:
            continue
        left = days_until_retire(m, default_model_name(m))
        if left is not None and left < 0:
            continue
        if m.get("interface", "cli") != "cli":
            continue
        cache_hit = _cache.get(f"{m.get('id')}|cli")
        if cache_hit is not None and now - cache_hit[0] < _TTL_SECONDS:
            continue
        if model_catalog.endpoint_of(m) is not None:
            continue
        if _disabled_in_background(m):
            continue
        cmd = m.get("command", "")
        if not isinstance(cmd, str) or not cmd or not _has_adapter(m):
            continue
        auth = m.get("auth_file")
        if auth is not None and not isinstance(auth, str):
            continue
        decl = _declared_probe(m)
        if decl is None:
            continue
        shared = _shared_key(*decl)
        if shared in pending:
            continue
        key = _probe_key(m, decl[0])
        hit = _newest(m, key, decl[0], decl[1])
        if hit and now - hit[0] < _AUTH_PROBE_TTL:
            continue
        pending[shared] = m
    if len(pending) < 2:
        return
    import contextvars
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(6, len(pending)), thread_name_prefix="nabla-auth-warm") as pool:
        futs = [pool.submit(contextvars.copy_context().run, check_availability, entry) for entry in pending.values()]
        for fut in futs:
            fut.result()


def enrich_models(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """models.json 원본에 계산된 available/availability_reason/efforts 를 얹어 반환(원본 불변)."""
    from backend.model_discovery import apply_discovery, newer_models
    from backend.single import apply_dynamic_workflow, split_submodel_efforts, supported_efforts

    load_env()
    models = apply_discovery(models)  # CLI 동적 발견 병합(D31) — 실패 시 원본 그대로
    _warm_uncached_cli_probes(models)
    out = []
    for m in models:
        # 표시명에 강도가 박힌 게이트웨이(agy)를 모델×effort 두 축으로 — 발견 병합 뒤에
        # 해야 동적으로 늘어난 변종도 함께 쪼개진다
        m = split_submodel_efforts(m)
        e = dict(m)
        avail, reason = check_availability(m)
        e["model_disabled"] = m.get("available") is False
        e["available"] = avail
        e["availability_reason"] = reason
        e["efforts"] = supported_efforts(m)  # 빈 리스트 = effort 미지원(어댑터가 무시)
        # 동적 워크플로(ultracode·swarm·best-of-n…)를 effort 목록에 주입 — supported_efforts
        # 로 목록이 확정된 **뒤**여야 한다(폴백 휴리스틱까지 반영된 최종 목록에 얹는다).
        e = apply_dynamic_workflow(e)
        e["retiring"] = retiring_models(m)  # {모델명: 남은 일수}, 임계 밖이면 빈 dict
        e["newer"] = newer_models(m)  # {모델명: 뒤를 이은 새 모델} - 카탈로그가 아직 모르는 것만
        # 네이티브 팬아웃에 어댑터가 걸 수 있는 것(D130) — 화면이 끄기·상한 칸을 이 목록으로 낸다(계산 필드, 저장 안 함)
        e["fanout_controls"] = list(_fanout_controls(m))
        out.append(e)
    return out


def _fanout_controls(entry: dict[str, Any]) -> tuple[str, ...]:
    try:
        from backend.executor.adapters import fanout_controls

        return fanout_controls(entry)
    except Exception:  # noqa: BLE001 — 능력 조회 실패가 카탈로그 읽기를 막으면 안 된다
        return ()


def run_preflight(struct: dict[str, Any], models: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """실행 전 프리플라이트 — (막을 것, 알리기만 할 것). 보통의 노드는 하나라도 못 돌면 막는다.

    스웜(D765)의 일꾼은 하나라도 돌 수 있으면 막지 않는다: 엔진이 못 도는 자리를 닫고 남은 일꾼에게 맡긴다. 코디네이터도 headless 로 도는 일꾼이 남았으면 그 실행체를
    빌려 돈다. 에이전트 열 가운데 하나가 로그아웃됐다고 큰 일을 시작도 못 하면 안 된다. 은퇴한 모델은 넘기지 않는다: 다시 로그인한다고 돌아오지 않고, 넘기면 사람이 고른 것을
    다른 모델이 말없이 대신한다. 사람이 끈 행은 못 도는 일꾼과 같이 넘긴다."""
    from backend import swarm

    nodes = {n["id"]: n for n in (struct.get("graph") or {}).get("nodes") or [] if isinstance(n, dict) and n.get("id")}
    specs = {nid: spec for nid, node in nodes.items() if (spec := swarm.spec_of(node)) is not None}
    if not specs:
        return unavailable_models_in(struct, models), []
    ended = _ended_rows(struct, models)
    gone = {nid for nid, _ in ended}
    rows = [row for row in _unavailable_nodes(struct, models) if row[0] not in gone]
    down = {nid for nid, _ in rows} | gone
    spared: set[str] = set()
    for nid, spec in specs.items():
        able = [w for w in spec.workers if w in nodes and w not in down]
        if able:
            spared.update(spec.workers)
            if any(nodes[w].get("transport") != "pty" for w in able):
                spared.add(nid)
    return (sorted({text for _, text in ended} | {text for nid, text in rows if nid not in spared}),
            sorted({text for nid, text in rows if nid in spared}))


def unavailable_models_in(
    struct: dict[str, Any], models: list[dict[str, Any]], *, today: date | None = None
) -> list[str]:
    """구조가 참조하는 미가용 모델 목록(사유 포함). 시작을 막을지는 `run_preflight` 가 정한다."""
    return sorted({text for _, text in _unavailable_nodes(struct, models, today=today)})


def ended_nodes(struct: dict[str, Any], models: list[dict[str, Any]], *, today: date | None = None) -> list[str]:
    """은퇴한 모델을 부르게 될 노드만의 사유 문장 - 실행 전 검사와 같은 글이다. 사람이 끈 행은 다루지 않는다(그 까닭이 먼저다).

    `models` 는 가용성을 잰 목록(`storage.list_models`)이든 재지 않은 행(`storage.read_model_rows`)이든 같은 답을 낸다."""
    return sorted({text for _, text in _ended_rows(struct, models, today=today)})


def _ended_rows(struct: dict[str, Any], models: list[dict[str, Any]], *, today: date | None = None) -> list[tuple[str, str]]:
    """은퇴한 모델을 부르게 될 노드마다 `(노드 id, 사유 문장)`. 스웜의 일꾼은 자리마다 정해 둔 모델(`swarm.setups`, D803)도 부르므로 함께 본다."""
    from backend import swarm

    by_id = {m["id"]: m for m in models}
    nodes = [n for n in (struct.get("graph") or {}).get("nodes") or [] if isinstance(n, dict)]
    calls, named = list(nodes), {n.get("id"): n for n in nodes}
    for spec in filter(None, map(swarm.spec_of, nodes)):
        for worker, jobs in spec.setups.items():
            if worker in named and isinstance(jobs, dict):
                # `own` 은 앞의 모델을 그 계정이 못 쓸 때만 돌아갈 자리다 - 부르게 되면 부르기 직전에 잰다(`TeamRunner._dispatch_refusal`)
                calls += [swarm.fit(named[worker], setup) for job, kinds in jobs.items() if job != "own" and isinstance(kinds, dict)
                          for setup in kinds.values() if isinstance(setup, dict)]
    out: list[tuple[str, str]] = []
    for n in calls:
        ref = n.get("model") or {}
        entry = by_id.get(ref.get("id")) if ref.get("id") else None
        if entry is None or turned_off(entry):
            continue
        if gone := ended_reason(entry, ref.get("submodel"), n.get("effort"), today=today):
            out.append((n.get("id"), f"Node '{n.get('id')}' → {ref['id']}: {gone}"))
    return out


def _unavailable_nodes(
    struct: dict[str, Any], models: list[dict[str, Any]], *, today: date | None = None
) -> list[tuple[str, str]]:
    """못 도는 노드마다 `(노드 id, 사유 문장)` — 실행 전 프리플라이트(감사 수정 D21).

    없으면 빈 리스트. 미가용 모델 노드가 앞 노드들의 토큰을 소모한 뒤 중간에 죽는 것을
    실행 시작 전에 차단한다. tier 참조는 resolver 폴백이 처리하므로 여기선 id 만 본다.

    `today` 는 바로 아래 `retirement_warnings_in` 과 같은 뜻이다(기본 None = 실제 오늘).
    **테스트 전용 이음매다.** 없을 때 이 함수만 벽시계를 읽어서, 고정 날짜 픽스처를 쓰는
    테스트가 그 날짜를 지나는 순간 터졌다(2026-08-24 실측 — 은퇴일 2026-08-20 픽스처).
    """
    from backend import roster

    by_id = {m["id"]: m for m in models}
    agent_checks: dict[tuple[str, str], tuple[bool, str]] = {}
    out: list[tuple[str, str]] = []
    for n in (struct.get("graph") or {}).get("nodes", []) or []:
        ref = n.get("model") or {}
        mid = ref.get("id")
        entry = by_id.get(mid) if mid else None
        if entry is None:
            continue
        available, reason = entry.get("available"), entry.get("availability_reason", "unavailable")
        aid = n.get("agent_ref")
        # 노드가 이름으로 적은 모델의 은퇴를 행의 막힘(기본 모델의 은퇴 · 키 없음 · 미설치)보다 먼저 말한다 - 고쳐야 할 것은 그 이름이다. 사람이 끈 행은 끈 까닭이 먼저다
        if entry.get("model_disabled") is False and (gone := retired_reason(entry, ref.get("submodel"), n.get("effort"), today=today)):
            out.append((str(n.get("id")), f"Node '{n.get('id')}' → {mid}: {gone}"))
            continue
        model_block = _model_block(entry, today=today) if "model_disabled" in entry else ""
        if model_block:
            available, reason = False, model_block
        elif aid and "model_disabled" in entry and entry.get("interface", "cli") == "cli":
            key = (aid, mid)
            if key not in agent_checks:
                agent = roster.get_agent(aid)
                if agent is not None:
                    from backend import agent_specs

                    base, refusal = agent_specs.execution_base(agent)
                    agent_checks[key] = (False, refusal) if refusal else _check_cli(entry, base)
                else:
                    agent_checks[key] = (available, reason)
            available, reason = agent_checks[key]
        if available is False:
            out.append((str(n.get("id")), f"Node '{n.get('id')}' → {mid}: {reason}"))
            continue
        # 엔트리는 살아있어도 노드가 지목한 submodel 이 은퇴했을 수 있다. 두 축으로 저장된 노드(base + 강도)도 은퇴 표의 이름으로 이어 읽는다.
        gone = retired_reason(entry, ref.get("submodel"), n.get("effort"), today=today)
        if gone:
            out.append((str(n.get("id")), f"Node '{n.get('id')}' → {mid}: {gone}"))
    return out


def retirement_warnings_in(
    struct: dict[str, Any], models: list[dict[str, Any]], *, today: date | None = None
) -> list[str]:
    """구조가 참조하는 모델 중 곧 은퇴하는 것(아직 살아있음) — 차단하지 않고 알리기만 한다.

    `unavailable_models_in` 이 이미 은퇴한 것을 막는다면, 이쪽은 그 전에 알려서
    카탈로그를 손볼 시간을 준다.
    """
    by_id = {m["id"]: m for m in models}
    out: set[str] = set()
    for n in (struct.get("graph") or {}).get("nodes", []) or []:
        ref = n.get("model") or {}
        entry = by_id.get(ref.get("id")) if ref.get("id") else None
        if entry is None:
            continue
        name = ref.get("submodel") or default_model_name(entry)
        name = retired_name(entry, name, n.get("effort")) or name
        left = days_until_retire(entry, name, today=today)
        if left is not None and 0 <= left <= RETIRE_WARN_DAYS:
            when = retire_map(entry)[name].isoformat()
            out.add(f"Node '{n.get('id')}' → {ref.get('id')}: {name} retires in {left}d ({when})")
    return sorted(out)


def clear_cache() -> None:
    """캐시 초기화(키 저장 직후·테스트). 세대를 올려, 이미 돌고 있는 백그라운드 재측정이 비운 캐시에 옛
    결과를 다시 적지 않게 한다 — 기다리지는 않는다(루프 스레드에서 불릴 수 있다)."""
    global _probe_generation
    with _probe_locks_guard:
        _probe_generation += 1
        _cache.clear()
        _display_cache.clear()
        _probe_cache.clear()
        _probe_binaries.clear()
        _probe_late.clear()
        _probe_signed_in.clear()
        _probe_out_since.clear()
        _probe_used.clear()


def invalidate_probe_cache(agent_id: str, command: str) -> None:
    """로그인 CLI 의 자기 열쇠와 같은 실행 파일을 쓰는 공유 열쇠를 함께 비운다."""
    global _probe_generation
    binary = _binary_name(command)
    with _probe_locks_guard:
        _probe_generation += 1
        keys = [key for key, name in _probe_binaries.items() if name == binary]
        for key in {*keys, agent_id}:
            _probe_binaries.pop(key, None)
            _probe_cache.pop(key, None)
            _probe_signed_in.pop(key, None)
            _probe_out_since.pop(key, None)
        _cache.clear()
        _display_cache.clear()


def forget_checks(*, path_changed: bool = False) -> None:
    """가용성 판정 캐시(15초, `_cache`)를 비운다. 인증 프로브 캐시(300초)의 로그인 판정(True · False)과 그 세대는 둔다 — PATH 와
    API 키는 로그인과 무관하다.

    PATH 를 다시 읽은 뒤(`hostpath.refresh_path`, S19) 부른다 — 방금 PATH 에 들어온 CLI 의 "CLI not installed" 판정이 15초를 더
    살지 않게. `clear_cache()` 를 부르면 프로브 캐시까지 비워 Setup 띠의 로그인 수가 0 으로 떨어지고 카드들이 최대 10초짜리
    프로브를 다시 띄운다.

    `path_changed` 면 프로브 캐시에서 "못 물어봤다"(None)만 지운다(같은 명령의 공유 키 포함). 실행 파일이 PATH 에 없어 못 물은 결과도
    300초를 사는데, 그 사이 CLI 를 깔면 `login_state` 는 None 으로 남고 `_auth_probe` 는 None 을 "살아 있음" 으로 읽는다(S19 검토 B3).
    키 저장(인자 없음)은 PATH 를 바꾸지 않으므로 None 도 남긴다."""
    _cache.clear()
    _display_cache.clear()
    if path_changed:
        with _probe_locks_guard:
            for key, hit in list(_probe_cache.items()):
                if hit[1] is None:
                    _probe_cache.pop(key, None)
                    _probe_binaries.pop(key, None)
