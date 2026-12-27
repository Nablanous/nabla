"""로딩 · 폴링 계측 - 에이전트 목록 · 상태 · 3초 폴링이 서버에서 얼마나 걸리는가(항목 6, D642).

실제 데이터 폴더 · 계정 폴더 · 벤더 CLI 를 건드리지 않는다. 임시 폴더 하나 아래에 데이터 뿌리(`registry` · `structures` 사본 + 합성 run ·
대화), 빈 홈, 가짜 CLI 폴더를 만들고 환경을 그쪽으로 돌린 뒤 이 레포의 `backend` 를 같은 프로세스에서 불러 잰다. 가짜 CLI 는 상태 ·
목록 명령을 받으면 정해진 시간만큼 쉬었다가 답한다 - 그 시간이 진짜 CLI 기동 비용의 자리다(`--delay` 로 바꾼다).

    python scripts/load_bench.py                      # 표를 찍는다
    python scripts/load_bench.py --json out.json      # 숫자를 파일로도
    python scripts/load_bench.py --runs 500,5000 --sections live

재는 것(구간 이름 = `--sections` 의 낱말):
  registry  `GET /registry/models` · `/registry/roster` · `/registry/profiles` 의 처리 함수 - 캐시가 빈 첫 읽기와 데운 뒤
  status    로스터 전체의 상태 - 화면이 하던 대로 에이전트마다 개별 라우트 한 번(브라우저의 원점당 연결 6개를 흉내 낸 6 갈래)
  stale     캐시를 데운 뒤 나이만 TTL 너머로 돌린 첫 읽기 - 판정용(레지스트리 · Chat 턴 준비)은 dev 처럼 그 자리에서 다시 잰다, 화면의 상태는 낡은 값
  steady    상주 서버의 자리 - 60초 예열이 도는 동안 TTL 이 지날 무렵의 판정용 읽기(앞당겨 잰 값을 쓰는가)
  calls     가짜 시계로 한 시간 - 매분 예열 + 화면의 상태 읽기를 하며 선언 프로브 · 공식 상태 명령을 띄운 수
  live      3초 폴링이 부르는 `runs_active` 의 디스크 훑기 · `session_state.snapshot` - run 수별
  connect   프로바이더 · 계정 연결 화면의 읽기 - CLI 감지(`harness_catalog.scan`)와 run 이 쌓인 뿌리에서 화면의 상태 읽기 한 바퀴
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# 가짜 CLI 의 지연(초). 기본값의 근거: grok 은 저장소 주석(`availability._shared_key` - 1.4초), agy 는 `availability.auth_probe_state` 주석(약 4초),
# codex 는 이 PC 의 `codex --version` 실측(약 1.1초 - npm 셰임 + node 기동), claude 는 네이티브 실행 파일이라 짧게 잡았다(이 PC `--version` 0.07초 + 상태 읽기).
DEFAULT_DELAYS = {"claude": 0.5, "codex": 1.1, "grok": 1.4, "agy": 4.0, "kimi": 0.3, "hermes": 0.3, "opencode": 0.3, "cursor-agent": 0.3}

_FAKE = r'''import json, os, sys, time
name, args = sys.argv[1], sys.argv[2:]
delays = json.loads(%(delays)r)
if args[:1] in (["--version"], ["-v"], ["version"]):
    print(name + " 0.0.0-bench"); sys.exit(0)
calls = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calls")
os.makedirs(calls, exist_ok=True)
# 계측의 calls 구간이 센다 - 판독기를 갈아끼우지 않으려고. 호출마다 파일 하나다: 한 파일에 이어 쓰면 나란히 뜬 CLI 둘이 같은 자리에 써서
# 줄이 사라지거나 찢긴다(Windows 의 이어 쓰기는 "끝으로 가기 + 쓰기" 두 걸음이다 - 2026-12-13 실측: `grok models` 가 `opencode auth list` 를 덮어 `h list` 가 남았다)
with open(os.path.join(calls, str(time.time_ns()) + "-" + str(os.getpid()) + ".txt"), "w", encoding="utf-8") as log:
    log.write(" ".join([name, *args[:2]]) + "\n")
time.sleep(float(delays.get(name, 0.2)))
if name == "claude" and args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "bench@example.invalid", "subscriptionType": "max"})); sys.exit(0)
if name == "codex" and args[:2] == ["login", "status"]:
    print("Logged in using ChatGPT"); sys.exit(0)
if args[:1] == ["models"]:
    print("bench-model-a\nbench-model-b"); sys.exit(0)
sys.exit(0)
'''


def _make_fake_bin(folder: Path, delays: dict[str, float]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "fake_cli.py"
    script.write_text(_FAKE % {"delays": json.dumps(delays)}, encoding="utf-8")
    for name in delays:
        if os.name == "nt":
            (folder / f"{name}.cmd").write_text(f'@echo off\r\n"{sys.executable}" -I -S "{script}" {name} %*\r\n', encoding="utf-8")
        else:
            p = folder / name
            p.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I -S "{script}" {name} "$@"\n', encoding="utf-8")
            p.chmod(0o755)


def _make_runs(root: Path, count: int, *, live: int = 2, chats: int = 150) -> None:
    """합성 run · 대화. 끝난 run 은 `run.json`, 도는 run 은 이 프로세스를 주인으로 적은 `live.json` 만 둔다."""
    from backend import procinfo

    runs = root / "runs"
    for i in range(count):
        # 실제 데이터 폴더처럼 날짜 폴더 하나에 run 이 여럿이다(이 PC 의 상주 뿌리: 날짜 64 · run 516, 2026-11-13)
        day = runs / f"2026-{(i // 224) % 12 + 1:02d}-{(i // 8) % 28 + 1:02d}"
        rid = f"bench{i:06d}"
        d = day / f"run_{rid}"
        d.mkdir(parents=True, exist_ok=True)
        if i < live:
            beat = {"run_id": rid, "pid": os.getpid(), "pid_started_at": procinfo.self_started_at(), "pid_platform": sys.platform,
                    "started_at": time.time(), "structure_id": "bench", "nodes": {}}
            (d / "live.json").write_text(json.dumps(beat), encoding="utf-8")
            continue
        doc = {"run_id": rid, "status": "ok", "timestamp": f"2026-11-{(i % 28) + 1:02d}T00:00:00Z", "structure_id": "single_claude",
               "query": "bench", "node_states": {"n1": {"state": "done"}}, "chat_session_id": f"cs{i % chats:05d}" if i % 3 == 0 else None}
        (d / "run.json").write_text(json.dumps(doc), encoding="utf-8")
    sessions = runs / "chat" / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    for j in range(chats):
        sid = f"cs{j:05d}"
        doc = {"id": sid, "updated_at": "2026-11-13T00:00:00Z", "created_at": "2026-11-01T00:00:00Z",
               "messages": [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "yo", "run_id": f"bench{j * 3:06d}"}]}
        (sessions / f"{sid}.json").write_text(json.dumps(doc), encoding="utf-8")


def _isolate(base: Path, delays: dict[str, float]) -> Path:
    """환경을 임시 폴더로 돌린다 - `backend` 를 불러오기 전에 불러야 한다."""
    root, home, fake = base / "root", base / "home", base / "bin"
    root.mkdir(parents=True)
    for name in ("registry", "structures"):
        # 공개판의 clone 에는 `structures/` 가 없다(자리의 README 는 내부 문서라 싣지 않는다, D663) - 그때는 빈 폴더로 둔다
        if (REPO / name).is_dir():
            shutil.copytree(REPO / name, root / name)
        else:
            (root / name).mkdir()
    home.mkdir()
    _make_fake_bin(fake, delays)
    # 벤더 CLI 가 깔린 폴더(npm 전역 · ~/.local/bin …)는 빼고 OS 폴더만 남긴다 - 가짜 CLI 만 보이게
    windir = os.environ.get("SystemRoot", "C:\\Windows").lower()
    system = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p and p.lower().startswith(windir)] if os.name == "nt" else ["/usr/bin", "/bin"]
    os.environ.update({
        "NABLA_ROOT": str(root), "USERPROFILE": str(home), "HOME": str(home), "APPDATA": str(home / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(home / "AppData" / "Local"), "CLAUDE_CONFIG_DIR": str(home / ".claude"), "CODEX_HOME": str(home / ".codex"),
        "PATH": os.pathsep.join([str(fake), *system]), "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring",
    })
    for name in ("NABLA_MOCK", "NABLA_PATH_REFRESH", "NABLA_DATABASE_URL", *_PROFILE_OVERRIDES):
        os.environ.pop(name, None)
    _placeholder_logins(home)
    sys.path.insert(0, str(REPO))
    # 정본 표의 프로필 변수까지 빠짐없이 지운다 - 표가 늘어도 여기서 따라간다(값이 남으면 판독기가 실제 계정 폴더 · DB 를 읽는다)
    for name in _profile_names():
        os.environ.pop(name, None)
    os.environ["CLAUDE_CONFIG_DIR"] = str(home / ".claude")
    os.environ["CODEX_HOME"] = str(home / ".codex")
    # 격리 실행의 벤더 설정 사본 폴더(`isolation.cli_home_root`) - 지우면 기본이 레포의 `.cli-home` 이다(모델 발견이 그 안의 캐시를 읽는다)
    os.environ["NABLA_CLI_HOME"] = str(base / "cli-home")
    _strip_outside_profiles(root)
    return root


# 판독기가 따로 읽는 프로필 · 자격 폴더 변수(표에 없는 것) - 남아 있으면 임시 홈을 두고도 실제 폴더 · DB 를 읽는다(PR #558 교차 검토 1차 P2).
# 표에 든 것(`agent_login._PROFILE_ENV` · `accounts.store.ENV_NAMES` · `accounts.identity._ENV`)은 `_profile_names` 가 backend 에서 읽어 더한다.
_PROFILE_OVERRIDES = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "KIMI_CODE_HOME", "HERMES_HOME", "OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_DB",
                      "XDG_CONFIG_HOME", "XDG_DATA_HOME", "PRIME_AGENT_CODING_AGENT_DIR", "DSH_HOME", "NABLA_CLI_HOME", "NABLA_HERMES_ROOT",
                      "NABLA_USAGE_HISTORY_ROOT", "NABLA_SEED_DIR")


def _profile_names() -> set[str]:
    """지울 프로필 변수 - 위의 고정 목록과 backend 의 정본 표의 합."""
    from backend import agent_login
    from backend.accounts import identity, store

    names = set(_PROFILE_OVERRIDES)
    for value in agent_login._PROFILE_ENV.values():
        names.update(value)
    names.update(store.ENV_NAMES.values())
    names.update(identity._ENV.values())
    return names


def _strip_outside_profiles(root: Path) -> None:
    """복사한 로스터 선언에서 바깥 프로필 경로를 걷는다 - `engine.env` 의 프로필 변수 · 계정 등록(`account`). 시드에는 보통 없지만 있으면 실제 폴더를 가리킨다."""
    names = _profile_names()
    for path in (root / "registry" / "roster").glob("*.json"):
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            continue
        engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
        env = engine.get("env") if isinstance(engine.get("env"), dict) else {}
        kept = {k: v for k, v in env.items() if k not in names}
        if kept != env or "account" in doc:
            if env:
                engine["env"] = kept
            doc.pop("account", None)
            path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")


def _placeholder_logins(home: Path) -> None:
    """카탈로그 행이 선언한 로그인 판정 파일 자리(`auth_file`)에 빈 파일을 둔다 - 판정은 있음만 본다. 없으면 그 CLI 는 프로브 전에 "로그인 필요" 로 빠져
    로그인된 이 PC 의 비용을 재지 못한다. 이름은 카탈로그에서 읽는다(여기 적지 않는다)."""
    rows = json.loads((REPO / "registry" / "models.json").read_text(encoding="utf-8"))
    for row in rows if isinstance(rows, list) else []:
        spot = row.get("auth_file") if isinstance(row, dict) else None
        if isinstance(spot, str) and spot.startswith("~/"):
            target = home / spot[2:]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch()


def _ms(fn, *args, **kwargs) -> tuple[float, object]:
    t = time.perf_counter()
    out = fn(*args, **kwargs)
    return (time.perf_counter() - t) * 1000.0, out


def _reset_caches() -> None:
    """캐시가 빈 첫 읽기를 다시 만든다 - 프로세스를 새로 띄운 것과 같은 출발선."""
    from backend import availability
    from backend.accounts import identity

    availability.clear_cache()
    identity.clear_cache()
    for mod_name, attrs in (("backend.agent_identity", ("_status_cache",)),):
        mod = sys.modules.get(mod_name)
        for attr in attrs:
            cache = getattr(mod, attr, None)
            if hasattr(cache, "clear"):
                cache.clear()
    for mod_name in ("backend.agent_profiles", "backend.model_discovery", "backend.usage"):
        mod = sys.modules.get(mod_name)
        reset = getattr(mod, "clear_cache", None) or getattr(mod, "_reset_caches", None)
        if callable(reset):
            try:
                reset()
            except TypeError:
                pass


def _models_read():
    """`GET /registry/models` 가 하는 읽기(에이전트 청중) - 라우트 함수를 부르지 않고 같은 일을 한다(라우트 모듈의 가드 이름을 이 파일이 끌어오지 않게)."""
    from backend import agent_profiles, read_scope, storage

    with read_scope.scope():
        return agent_profiles.attach_model_recommendations(storage.list_models(), audience="agent")


def _roster_read():
    """`GET /registry/roster` 가 하는 읽기(에이전트 청중)."""
    from backend import agent_profiles, read_scope, roster

    with read_scope.scope():
        items = [roster.with_harness(d) for d in roster.list_agents()]
        return agent_profiles.attach_roster_eligibility(agent_profiles.attach_roster_recommendations(items, audience="agent"))


def section_registry(out: dict) -> None:
    from backend import agent_profiles, read_scope, storage

    models, roster = _models_read, _roster_read

    def profiles():
        with read_scope.scope():
            return agent_profiles.export_doc("agent")

    rows = {}
    for label, fn in (("models", models), ("roster", roster), ("profiles", profiles), ("list_models", storage.list_models)):
        _reset_caches()
        cold, _ = _ms(fn)
        warm = [_ms(fn)[0] for _ in range(5)]
        rows[label] = {"cold_ms": round(cold, 1), "warm_median_ms": round(statistics.median(warm), 1)}
    # 탭 전환 한 번(`refreshRegistry`)이 셋을 나란히 부른다 - 캐시가 빈 자리에서 셋이 같이 걸리는 시간
    _reset_caches()
    with ThreadPoolExecutor(3) as pool:
        t = time.perf_counter()
        list(pool.map(lambda f: f(), (models, roster, profiles)))
        rows["refresh_registry_cold_parallel"] = {"wall_ms": round((time.perf_counter() - t) * 1000.0, 1)}
    out["registry"] = rows


def _route_status(agent_id):
    """개별 상태 라우트의 처리 함수 - 이 판은 `async def`, 옛 판은 동기다(같은 함수를 두 판에서 잰다)."""
    import asyncio
    import inspect

    from backend import roster_api

    fn = roster_api.roster_agent_status
    return asyncio.run(fn(agent_id)) if inspect.iscoroutinefunction(fn) else fn(agent_id)


def section_status(out: dict) -> None:
    """화면이 하던 대로 로스터의 편마다 개별 상태 라우트를 6 갈래로(브라우저의 원점당 HTTP/1.1 연결 6개) - 캐시가 빈 첫 읽기와 데운 뒤."""
    from backend import roster

    ids = [d.get("id") for d in roster.list_agents()]
    rows = {"agents": len(ids)}
    _reset_caches()
    with ThreadPoolExecutor(6) as pool:
        t = time.perf_counter()
        first = list(pool.map(_route_status, ids))
        rows["per_agent_cold_wall_ms"] = round((time.perf_counter() - t) * 1000.0, 1)
        rows["cold_unknown_logins"] = sum(1 for s in first if s.get("checking"))
        _wait_background()
        t = time.perf_counter()
        list(pool.map(_route_status, ids))
        rows["per_agent_warm_wall_ms"] = round((time.perf_counter() - t) * 1000.0, 1)
    out["status"] = rows


def _wait_background() -> None:
    """뒤에서 도는 재측정 · 상태 계산(D642)이 끝날 때까지 - 그다음 읽기가 데운 캐시를 본다. 옛 판에는 그런 스레드가 없다."""
    import threading

    for t in list(threading.enumerate()):
        if t.name.startswith(("nabla-auth-probe:", "nabla-status:")):
            t.join(30)


def _age_caches(seconds: float, *, probes: bool = True, official: bool = True) -> None:
    """데워 둔 캐시의 나이만 `seconds` 늘린다 - 값은 그대로다. 상주 서버에서 되풀이되는 자리(값은 있는데 TTL 이 지났다)를 기다리지 않고 만든다."""
    from backend import availability
    from backend.accounts import identity

    caches = ([availability._probe_cache] if probes else []) + ([identity._cache] if official else [])
    for cache in caches:
        for key, hit in list(cache.items()):
            cache[key] = (hit[0] - seconds, *hit[1:])
    availability._cache.clear()                      # 15초 가용성 판정 - 이것도 식었다


def _warm_all() -> None:
    from backend import roster, roster_api, storage

    storage.list_models()
    for doc in roster.list_agents():
        roster_api.agent_status(doc)


def _in_thread(fn):
    """판정 길은 스레드풀(`asyncio.to_thread`)에서 돈다 - 요청 범위를 새로 열어 같은 조건에서 잰다."""
    from backend import read_scope

    def run():
        with read_scope.scope():
            return _ms(fn)[0]

    with ThreadPoolExecutor(1) as pool:
        return pool.submit(run).result()


def section_stale(out: dict) -> None:
    """TTL 이 지난 캐시(로그인 프로브 300초 · 공식 상태 600초)에서의 첫 읽기 - 판정용 읽기(레지스트리 · 에이전트 run 준비)는 수명이 지난 값을 받지 않으므로
    그 자리에서 다시 잰다(dev 와 같다). 화면의 상태 읽기는 낡은 값을 바로 낸다. 상주 서버에서는 아래 `steady` 처럼 이 자리가 거의 오지 않는다."""
    from backend import roster, storage

    ids = [d.get("id") for d in roster.list_agents()]
    rows = {}
    for label, fn in (("models", _models_read),
                      ("agent_run_list_models", storage.list_models),
                      ("per_agent_status_6way", lambda: list(ThreadPoolExecutor(6).map(_route_status, ids)))):
        _reset_caches()
        _warm_all()
        _wait_background()
        _age_caches(660)                              # 프로브(300초) · 공식 상태(600초) 수명을 모두 넘겼고 화면의 표시 상한(프로브 900초 · 공식 1,800초) 안
        rows[label + "_ms"] = round(_in_thread(fn), 1)
        _wait_background()
    out["stale"] = rows


def section_steady(out: dict) -> None:
    """상주 서버의 자리 - 기동 예열(`warm_usage`)이 60초마다 목록을 읽는다. 캐시를 데우고 프로브 나이를 `TTL - 30초` 로 돌린 뒤 예열 읽기 한 번,
    뒤 계산이 끝나기를 기다려 60초를 더 흘린다(처음 값이라면 TTL 을 넘겼다). 그다음의 판정용 읽기를 잰다 - dev 는 그 자리에서 잰다, 이 판은 앞당겨
    잰 값(수명 안)을 쓴다."""
    from backend import availability, roster, storage

    ttl = getattr(availability, "_AUTH_PROBE_TTL", 300.0)
    rows = {}
    for label, fn in (("models", _models_read), ("agent_run_list_models", storage.list_models)):
        _reset_caches()
        _warm_all()
        _wait_background()
        _age_caches(ttl - 30, official=False)
        _in_thread(storage.list_models)               # 예열 한 번(`warm_usage`)
        _wait_background()
        _age_caches(60, official=False)
        rows[label + "_ms"] = round(_in_thread(fn), 1)
        _wait_background()
    out["steady"] = rows


def section_calls(out: dict, base: Path, minutes: int = 60) -> None:
    """한 시간 동안의 벤더 호출 수 - 가짜 시계로 1분씩 흘리며 매분 예열 읽기 한 번 + 화면의 상태 읽기(로스터 전체, 6 갈래)를 한다. 가짜 CLI 가 불릴 때마다 남긴
    기록(`bin/calls/` 의 호출마다 한 파일)으로 선언 프로브(명령마다)와 공식 상태 명령(벤더마다)의 수를 센다 - 판독기 함수를 갈아끼우지 않는다(보호 경로 모듈의 속성을 쓰지 않게).
    벤더 인증 끝점을 더 자주 두드리는지 dev 와 나란히 보려는 것이다. 두 경우를 잰다(PR #558 교차 검토 2차):
      idle    예열 · 화면만 열려 있다(판정용 읽기 없음) - 예열은 뒤 작업의 읽기(`availability.background_reads`, 있으면)로 돈다
      active  거기에 매분 판정용 읽기(Chat 턴 준비 `storage.list_models`) 한 번 - 앞당긴 재측정이 걸리는 자리"""
    import threading
    from contextlib import nullcontext

    from backend import availability, roster, roster_api, storage

    calls = base / "bin" / "calls"
    real_clock = time.monotonic
    screen = getattr(roster_api, "screen_status", None)
    background = getattr(availability, "background_reads", None) or nullcontext
    docs = roster.list_agents()

    def warm() -> None:
        with background():
            storage.list_models()

    result: dict = {"minutes": minutes}
    clock = {"t": real_clock()}                       # 두 경우가 한 시계를 이어 쓴다 - 앞 경우의 뒤 계산 기록(`_status_refresh`)이 미래 시각으로 남지 않게
    for case in ("idle", "active"):
        clock["t"] += 3600.0
        _reset_caches()
        shutil.rmtree(calls, ignore_errors=True)
        time.monotonic = lambda: clock["t"]
        try:
            for _ in range(minutes):
                clock["t"] += 60.0
                job = threading.Thread(target=warm)
                job.start()
                job.join()
                with ThreadPoolExecutor(6) as pool:
                    list(pool.map(lambda d: screen(d, wait=4) if screen else roster_api.agent_status(d), docs))
                if case == "active":
                    _in_thread(storage.list_models)
                _wait_background()
        finally:
            time.monotonic = real_clock
        counts: dict[str, dict[str, int]] = {"probe": {}, "official": {}}
        for note in sorted(calls.glob("*.txt")) if calls.is_dir() else []:
            parts = note.read_text(encoding="utf-8").split()
            if parts[:3] in (["claude", "auth", "status"], ["codex", "login", "status"]):
                counts["official"][parts[0]] = counts["official"].get(parts[0], 0) + 1
            elif parts:                                # 그 밖은 선언 프로브다(`agy models` · `grok models` · `cursor-agent status` …) - 이 구간은 run 을 띄우지 않는다
                counts["probe"][parts[0]] = counts["probe"].get(parts[0], 0) + 1
        result[case] = counts
    out["calls_per_hour"] = result


def section_connect(out: dict, runs: int = 2000) -> None:
    """프로바이더 · 계정 연결 화면의 읽기 둘.

    scan    CLI 감지(`harness_catalog.scan`) - 깔린 CLI 마다 로그인 확인을 한 번씩 한다(공식 상태 명령 · 선언 프로브). 캐시가 빈 첫 읽기와 데운 뒤
    status  run 이 `runs` 건 쌓인 뿌리에서 화면의 상태 읽기 한 바퀴(로스터 전체, 표시용 읽기라 서브프로세스가 없다) - 편마다 실행 목록을 읽는 자리다.
            run 요약을 한 번 읽어 둔 뒤의 되풀이를 잰다(상주 서버의 자리)"""
    from backend import harness_catalog, roster, roster_api, storage

    rows: dict = {}
    _reset_caches()
    cold, found = _ms(lambda: harness_catalog.scan(include_missing=True))
    _wait_background()
    warm = [_ms(lambda: harness_catalog.scan(include_missing=True))[0] for _ in range(5)]
    rows["scan"] = {"cold_ms": round(cold, 1), "warm_median_ms": round(statistics.median(warm), 1),
                    "installed": sum(1 for row in found if row.get("path")), "rows": len(found)}

    root = Path(os.environ["NABLA_ROOT"])
    if (root / "runs").exists():
        shutil.rmtree(root / "runs")
    _make_runs(root, runs, live=0)
    cache = getattr(storage, "_runs_cache", None)
    if hasattr(cache, "clear"):
        cache.clear()
    docs = roster.list_agents()
    storage.list_runs()
    listing = [_ms(storage.list_runs)[0] for _ in range(5)]
    laps = [_ms(lambda: [roster_api.agent_status(doc, cached_only=True) for doc in docs])[0] for _ in range(5)]
    rows["status"] = {"runs": runs, "agents": len(docs), "screen_read_median_ms": round(statistics.median(laps), 1),
                      "list_runs_median_ms": round(statistics.median(listing), 1)}
    out["connect"] = rows


def section_live(out: dict, counts: list[int], base: Path) -> None:
    from backend import session_state, storage
    from backend.run_manager import _disk_live_runs

    rows = {}
    root = Path(os.environ["NABLA_ROOT"])
    for n in counts:
        runs = root / "runs"
        if runs.exists():
            shutil.rmtree(runs)
        _make_runs(root, n)
        storage_cache = getattr(storage, "_runs_cache", None)
        if hasattr(storage_cache, "clear"):
            storage_cache.clear()
        live = [_ms(_disk_live_runs, set())[0] for _ in range(7)]
        snap = [_ms(session_state.snapshot, None)[0] for _ in range(7)]
        # 대화를 열 때 화면이 부르는 읽음 표시(`POST /api/session-state/seen`)
        seen = [_ms(session_state.mark_seen, f"chat:cs{k:05d}")[0] for k in range(7)]
        found = len(_disk_live_runs(set()))
        rows[str(n)] = {"runs_active_disk_median_ms": round(statistics.median(live[1:]), 1),
                        "session_state_median_ms": round(statistics.median(snap[1:]), 1),
                        "session_state_first_ms": round(snap[0], 1),
                        "mark_seen_median_ms": round(statistics.median(seen[1:]), 1), "mark_seen_first_ms": round(seen[0], 1),
                        "live_runs_found": found}
    out["live"] = rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Measure registry, agent status and polling costs on a synthetic data root.")
    ap.add_argument("--runs", default="500,2000,5000", help="comma-separated synthetic run counts for the live section")
    ap.add_argument("--sections", default="registry,status,stale,steady,connect,live,calls")
    ap.add_argument("--delay", action="append", default=[], metavar="CLI=SECONDS", help="override a fake CLI delay, e.g. codex=1.5")
    ap.add_argument("--json", metavar="PATH", help="also write the numbers to this file")
    ap.add_argument("--keep", action="store_true", help="keep the temporary folder")
    args = ap.parse_args(argv)
    delays = dict(DEFAULT_DELAYS)
    for item in args.delay:
        name, _, value = item.partition("=")
        delays[name.strip()] = float(value)
    base = Path(tempfile.mkdtemp(prefix="nabla-load-bench-"))
    try:
        _isolate(base, delays)
        out: dict = {"delays_s": delays}
        wanted = {s.strip() for s in args.sections.split(",") if s.strip()}
        if "registry" in wanted:
            section_registry(out)
        if "status" in wanted:
            section_status(out)
        if "stale" in wanted:
            section_stale(out)
        if "steady" in wanted:
            section_steady(out)
        if "connect" in wanted:
            section_connect(out)
        if "live" in wanted:
            section_live(out, [int(x) for x in args.runs.split(",") if x.strip()], base)
        if "calls" in wanted:
            section_calls(out, base)
        text = json.dumps(out, indent=2, ensure_ascii=False)
        print(text)
        if args.json:
            Path(args.json).write_text(text + "\n", encoding="utf-8")
    finally:
        if not args.keep:
            shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
