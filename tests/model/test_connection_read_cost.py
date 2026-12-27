"""프로바이더 · 계정 상태 읽기가 같은 답을 덜 기다려 낸다 (2026-12-13).

잠그는 것은 넷이다.

1. 모델 목록의 예열(`availability._warm_uncached_cli_probes`)은 하네스 행이 선언한 로그인 확인(OpenCode 의 `opencode models` 따위)도 함께 잰다 -
   모델 행의 선언만 보던 때는 그 확인이 예열 뒤에 혼자 차례로 돌았다.
2. 스캔(`harness_catalog.scan`)은 깔린 CLI 의 로그인 확인을 나란히 돌린다 - 줄마다 한 번 묻는 것과 그 답은 그대로다. 들이기와 설치 표는 묻지 않는다.
3. 설치 경로 찾기(`harness_catalog.installed_path`)는 예전 식과 같은 답을 내고, 명령마다 PATH 를 한 번만 훑는다.
4. 실행 목록(`storage.list_runs`)은 run 마다 stat 을 한 번만 하고, 에이전트 상태 한 편은 최근 실행을 한 번만 읽는다(`storage.recent_runs`).

실 CLI 는 띄우지 않는다 - 서브프로세스 이음매(`availability._run_auth_probe`)와 PATH 찾기(`shutil.which`)만 갈아끼운다. 나란히 도는지는 시간으로
재지 않는다(부하에 흔들린다) - 가짜 확인들이 서로를 기다리게 해서(`threading.Barrier`) 겹쳐 돌 때만 답이 나오게 한다.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import threading
from types import SimpleNamespace

import pytest

from backend import agent_catalog, agent_readiness, agent_status, harness_catalog, hostpath, read_scope, registry_api, roster, roster_api, run_notes, storage
from backend import availability as av

WAIT = 20      # 초 - 겹쳐 돌지 않으면 이만큼 기다린 뒤 깨진다(겹쳐 돌면 기다리지 않는다)

# 로그인 근거로 읽는 출력은 실측한 명령의 것뿐이라(`availability._authenticated_output`) 명령 꼴은 실물 그대로 쓴다. 출력은 그 CLI 가 찍는 꼴만 흉내 낸다
DEVIN_PROBE = {"command": ["devin", "auth", "status"], "unauthenticated_marker": "Not logged in", "reason": "Devin is not logged in"}
OPENCODE_PROBE = {"command": ["opencode", "models"], "reason": "OpenCode has no model to use yet"}
OUTPUT = {("devin", True): "Logged in\n", ("devin", False): "Not logged in.\n",
          ("opencode", True): "local/qwen\n", ("opencode", False): ""}

# `devin` 은 모델 행이, `opencode` 는 하네스 행이 로그인 확인을 선언했다(같은 명령의 둘째 행 `opencode-acp` 까지 - 오늘의 등록부 꼴이다).
# `hermes` 는 어디에도 선언이 없다
MODELS = [
    {"id": "devin-cli", "interface": "cli", "command": "devin", "tier": "mid", "auth_probe": dict(DEVIN_PROBE)},
    {"id": "opencode", "interface": "cli", "command": "opencode", "tier": "mid"},
    {"id": "opencode-acp", "interface": "cli", "command": "opencode", "tier": "mid"},
    {"id": "hermes", "interface": "cli", "command": "hermes", "tier": "mid"},
]
HARNESSES = [
    {"id": "devin", "name": "Devin", "detect": "devin", "launch": ["devin"]},
    {"id": "opencode", "name": "OpenCode", "detect": "opencode", "launch": ["opencode"], "auth": {"auth_probe": dict(OPENCODE_PROBE)}},
    {"id": "hermes", "name": "Hermes", "detect": "hermes", "launch": ["hermes"]},
]


@pytest.fixture
def reg(tmp_path, monkeypatch):
    d = tmp_path / "registry"
    (d / "roster").mkdir(parents=True)
    (d / "models.json").write_text(json.dumps(MODELS), encoding="utf-8")
    (d / harness_catalog.CATALOG_FILE).write_text(json.dumps({"harnesses": HARNESSES}), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: d)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda command: f"/bin/{command}" if command else None)
    monkeypatch.setattr(av, "_has_adapter", lambda entry: True)
    monkeypatch.setattr(av, "_bg_probes", {})
    monkeypatch.setattr(av, "_probe_locks", {})
    av.clear_cache()
    yield d
    av.clear_cache()


@pytest.fixture
def probe(monkeypatch):
    """로그인 확인의 가짜 - `answers[명령 이름]` 대로 답하고, 부른 명령과 스레드 이름을 남긴다. `together(n)` 을 걸면 n 개가 겹쳐 돌 때까지 서로를 기다린다."""
    box = {"calls": [], "answers": {}, "barrier": None}

    def fake(cmd, *, timeout=None):
        box["calls"].append((cmd[0], threading.current_thread().name))
        if box["barrier"] is not None:
            box["barrier"].wait(timeout=WAIT)
        return subprocess.CompletedProcess(cmd, 0, OUTPUT[(cmd[0], box["answers"].get(cmd[0], True))], "")

    monkeypatch.setattr(av, "_run_auth_probe", fake)

    def together(count: int) -> None:
        box["barrier"] = threading.Barrier(count)

    return SimpleNamespace(calls=box["calls"], answers=box["answers"], together=together)


def _row(models, mid):
    return next(m for m in models if m["id"] == mid)


def _asked(probe) -> dict:
    counts: dict[str, int] = {}
    for name, _thread in probe.calls:
        counts[name] = counts.get(name, 0) + 1
    return counts


# ── 1. 모델 목록의 예열 ─────────────────────────────────────────────────────────────────
def test_the_warm_up_also_takes_the_sign_in_check_a_harness_row_declares(reg, probe):
    """모델 행의 선언(`devin`)과 하네스 행의 선언(`opencode`)이 함께 예열된다 - 둘이 겹쳐 돌 때만 답이 나온다."""
    probe.together(2)
    models = av.enrich_models([dict(row) for row in MODELS])
    assert _asked(probe) == {"devin": 1, "opencode": 1}, "each command is asked once, also for the second row of the same command"
    assert all(thread.startswith("nabla-auth-warm") for _name, thread in probe.calls), probe.calls
    assert {m["id"]: (m["available"], m["availability_reason"]) for m in models} == {
        "devin-cli": (True, "CLI available"), "opencode": (True, "CLI available"),
        "opencode-acp": (True, "CLI available"), "hermes": (True, "CLI available")}
    assert av.auth_probe_state(dict(MODELS[0])) is True, "the warm-up left a signed-in answer, not an unknown one"


def test_the_warmed_answers_are_the_ones_a_row_by_row_read_gives(reg, probe, monkeypatch):
    """예열은 차례만 바꾼다 - 예열 없이 행마다 읽은 답과 같고, 로그아웃한 하네스 선언은 그 사유로 막힌다."""
    probe.answers["opencode"] = False
    warmed = av.enrich_models([dict(row) for row in MODELS])
    asked = _asked(probe)

    av.clear_cache()
    probe.calls.clear()
    monkeypatch.setattr(av, "_warm_uncached_cli_probes", lambda models: None)
    plain = av.enrich_models([dict(row) for row in MODELS])

    def picture(rows):
        return {m["id"]: (m["available"], m["availability_reason"]) for m in rows}

    assert picture(warmed) == picture(plain)
    assert picture(warmed)["opencode"] == picture(warmed)["opencode-acp"] == (False, "OpenCode has no model to use yet")
    assert picture(warmed)["devin-cli"] == (True, "CLI available")
    assert asked == _asked(probe) == {"devin": 1, "opencode": 1}, "the warm-up must not add or drop a vendor call"


def test_a_single_cold_check_is_not_handed_to_a_thread(reg, probe):
    """식은 확인이 하나뿐이면 예열할 것이 없다 - 그 행의 읽기가 그 자리에서 잰다(예전과 같다)."""
    models = av.enrich_models([dict(row) for row in MODELS if row["id"] != "devin-cli"])
    assert _asked(probe) == {"opencode": 1}
    assert [thread for _name, thread in probe.calls] == [threading.current_thread().name]
    assert _row(models, "opencode")["available"] is True


def test_a_warm_cache_asks_nothing(reg, probe):
    av.enrich_models([dict(row) for row in MODELS])
    probe.calls.clear()
    av._cache.clear()                    # 15초 가용성 캐시만 비운다 - 로그인 확인의 수명(5분)은 남는다
    av.enrich_models([dict(row) for row in MODELS])
    assert probe.calls == []


def test_the_harness_declaration_lookup_never_breaks_the_list(reg, probe, monkeypatch):
    """예열 대상을 고르다 난 오류는 목록을 깨지 않는다 - 그 행은 자기 선언으로만 고른다."""
    def boom(*args, **kwargs):
        raise RuntimeError("catalog unreadable")

    monkeypatch.setattr(harness_catalog, "auth_entry", boom)
    assert av._declared_probe(dict(MODELS[0])) == (["devin", "auth", "status"], "Not logged in")
    assert av._declared_probe(dict(MODELS[1])) is None


# ── 2. 스캔의 로그인 확인 ───────────────────────────────────────────────────────────────
def _add_roster():
    for name in ("devin", "opencode", "hermes"):
        auth = {"auth_probe": dict(DEVIN_PROBE)} if name == "devin" else {}
        roster.save_agent({"id": name, "name": name, "runtime": "cli", "surface": "pty", "engine": {"command": name},
                           "provenance": {"source": "harness-catalog"}, "auth": auth})


def test_scan_asks_every_installed_cli_side_by_side_and_keeps_the_answers(reg, probe):
    (reg / "models.json").write_text("[]", encoding="utf-8")
    _add_roster()
    probe.answers["opencode"] = False
    probe.together(2)
    found = {row["id"]: row["logged_in"] for row in harness_catalog.scan()}
    assert found == {"devin": True, "opencode": False, "hermes": None}, "signed in, signed out, and no way to ask"
    assert _asked(probe) == {"devin": 1, "opencode": 1}
    assert all(thread.startswith("nabla-sign-in") for _name, thread in probe.calls), probe.calls


def test_scan_gives_the_answers_a_one_by_one_read_gives(reg, probe, monkeypatch):
    (reg / "models.json").write_text("[]", encoding="utf-8")
    _add_roster()
    probe.answers["devin"] = False
    side_by_side = harness_catalog.scan(include_missing=True)
    asked = _asked(probe)

    av.clear_cache()
    probe.calls.clear()
    monkeypatch.setattr(harness_catalog, "_SIGN_IN_WORKERS", 1)
    one_by_one = harness_catalog.scan(include_missing=True)
    assert side_by_side == one_by_one
    assert {row["id"]: row["logged_in"] for row in side_by_side} == {"devin": False, "opencode": True, "hermes": None}
    assert asked == _asked(probe) == {"devin": 1, "opencode": 1}


def test_finding_the_agents_and_adding_them_waits_for_no_sign_in(reg, probe):
    """처음 여는 화면이 이 둘을 기다린다 - 로그인은 줄이 선 뒤에 그 줄에서 확인한다."""
    assert {a["id"] for a in harness_catalog.adopt_all()["added"]} == {"devin", "opencode", "hermes"}
    assert {row["id"]: row["agent_id"] for row in agent_catalog.snapshot(True)["installed"] if row["agent_id"]} == {"devin": "devin", "opencode": "opencode", "hermes": "hermes"}
    assert probe.calls == []


def test_adding_agents_keeps_the_sign_ins_just_heard(reg, probe):
    """들이는 것은 로그인을 바꾸지 않는다 - 답을 버리면 처음 여는 화면이 CLI 마다 같은 것을 두 번 묻고 몇 초를 더 기다린다."""
    av.enrich_models([dict(row) for row in MODELS])
    assert len(registry_api.adopt_all_agents(None)["added"]) == 3
    av.enrich_models([dict(row) for row in MODELS])
    assert _asked(probe) == {"devin": 1, "opencode": 1}


def test_a_display_read_sends_no_vendor_command_even_on_a_cold_cache(reg, probe, monkeypatch):
    """표시용 읽기 범위(`availability.display_reads`, D642) 안에서는 식은 캐시에서도 벤더 명령이 나가지 않는다(2026-12-13 감사 P3). 스캔의 로그인 확인과
    상태 스냅숏이 어느 목적으로 불려도(`preflight` · `fresh` 포함) 캐시만 읽고 모름으로 답한다 - 선언 프로브도 공식 상태도 띄우지 않는다.
    범위 밖의 같은 읽기는 묻는다(대조군: 이 시험이 가짜 확인에 닿는다는 증거다)."""
    from backend.accounts import identity as account_identity

    (reg / "models.json").write_text("[]", encoding="utf-8")
    _add_roster()
    official: list[bool] = []
    monkeypatch.setattr(account_identity, "for_agent",
                        lambda doc, *, cached_only=False, fresh=False: official.append(cached_only))   # 답은 None - 공식 확인이 없는 CLI 다
    spawned: list[tuple] = []
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: spawned.append(args) or (_ for _ in ()).throw(OSError("no process here")))

    with av.display_reads():
        shown = {row["id"]: row["logged_in"] for row in harness_catalog.scan()}
        for name in ("devin", "opencode", "hermes"):
            for purpose in agent_status.PURPOSES:
                snap = agent_status.snapshot(roster.get_agent(name), purpose=purpose)
                assert snap.logged_in is None and snap.unavailable_reason != "status_error", (name, purpose)
    assert shown == {"devin": None, "opencode": None, "hermes": None}
    assert probe.calls == [] and spawned == []                               # 선언 프로브도 다른 어떤 프로세스도 뜨지 않았다
    assert official and all(official)                                        # 공식 상태는 캐시만 보라고 불렸다(cached_only)

    official.clear()
    asked = {row["id"]: row["logged_in"] for row in harness_catalog.scan()}
    assert asked == {"devin": True, "opencode": True, "hermes": None} and _asked(probe) == {"devin": 1, "opencode": 1}
    assert official and not any(official)                                    # 판정 길은 전과 같이 묻는다


def _asks(count: int) -> list:
    return [(index, {"id": f"agent-{index}", "runtime": "cli"}, {"id": f"agent-{index}"}) for index in range(count)]


@pytest.fixture
def snapshots(monkeypatch):
    """`agent_status.snapshot` 의 가짜 - 부른 스레드 이름을 남기고, 줄 번호가 짝수면 로그인됨이다."""
    threads: list[str] = []

    def fake(doc, *, purpose="preflight", entry=None):
        threads.append(threading.current_thread().name)
        index = int(str(doc["id"]).rsplit("-", 1)[1])
        read_scope.once(("test.sign_in", index), lambda: f"worker-{index}")
        return SimpleNamespace(logged_in=index % 2 == 0)

    monkeypatch.setattr(agent_status, "snapshot", fake)
    return threads


def test_sign_in_states_keep_the_row_order(snapshots):
    assert harness_catalog._sign_in_states(_asks(5)) == [(0, True), (1, False), (2, True), (3, False), (4, True)]
    assert all(name.startswith("nabla-sign-in") for name in snapshots)


def test_one_ask_a_display_read_and_the_loop_thread_stay_on_the_calling_thread(snapshots):
    """하나뿐이면 스레드가 필요 없고, 표시용 읽기와 이벤트 루프 스레드는 캐시만 읽으므로 스레드를 만들지 않는다."""
    here = threading.current_thread().name
    assert harness_catalog._sign_in_states(_asks(1)) == [(0, True)]
    with av.display_reads():
        assert harness_catalog._sign_in_states(_asks(3)) == [(0, True), (1, False), (2, True)]

    async def on_the_loop():
        return harness_catalog._sign_in_states(_asks(3))

    assert asyncio.run(on_the_loop()) == [(0, True), (1, False), (2, True)]
    assert snapshots == [here] * 7


def test_the_workers_read_inside_the_callers_scope(snapshots, monkeypatch):
    """작업자 스레드는 부른 쪽의 읽기 범위 · 뒤 작업 표시를 그대로 쓴다 - 범위를 잃으면 같은 요청 안의 되풀이 읽기가 다시 돈다."""
    seen: list[bool] = []
    fake = agent_status.snapshot

    def noting(doc, **kwargs):
        seen.append(av._background.get())
        return fake(doc, **kwargs)

    monkeypatch.setattr(agent_status, "snapshot", noting)
    with read_scope.scope(), av.background_reads():
        harness_catalog._sign_in_states(_asks(3))
        assert [read_scope.once(("test.sign_in", index), lambda: "caller") for index in range(3)] == ["worker-0", "worker-1", "worker-2"]
    assert seen == [True, True, True]


def test_a_failing_check_still_fails_the_scan_the_same_way(monkeypatch):
    """상태 스냅숏은 예외를 내지 않는 계약이지만, 낸다면 차례로 돌 때처럼 스캔 밖으로 나온다(삼키지 않는다)."""
    def boom(doc, **kwargs):
        raise RuntimeError("status exploded")

    monkeypatch.setattr(agent_status, "snapshot", boom)
    with pytest.raises(RuntimeError, match="status exploded"):
        harness_catalog._sign_in_states(_asks(3))


# ── 3. 설치 경로 찾기 ───────────────────────────────────────────────────────────────────
PATH_TABLE = {"shim": "C:/bin/shim.CMD", "C:/bin/shim.CMD": "C:/bin/shim.CMD", "plain": "/usr/bin/plain", "tool.exe": "C:/bin/tool.exe"}


def _old_installed_path(command):
    """고치기 전의 식 그대로다."""
    return shutil.which(hostpath.resolve_exe(command)) or shutil.which(command)


@pytest.mark.parametrize("windows", [True, False], ids=["windows", "posix"])
@pytest.mark.parametrize("command", ["shim", "plain", "tool.exe", "missing", "C:/bin/shim.CMD", "dir/missing"])
def test_installed_path_answers_what_the_old_expression_answered(monkeypatch, windows, command):
    asked: list[str] = []

    def which(name):
        asked.append(name)
        return PATH_TABLE.get(name)

    monkeypatch.setattr(hostpath, "IS_WINDOWS", windows)
    monkeypatch.setattr(shutil, "which", which)
    expected = _old_installed_path(command)
    before = len(asked)
    asked.clear()
    assert harness_catalog.installed_path(command) == expected
    assert asked == [command] and before >= 1, "one lookup of the name itself, never more than the old expression made"


def test_installed_path_answers_the_same_on_a_real_path(tmp_path, monkeypatch):
    """진짜 `shutil.which` · `hostpath.resolve_exe` 로 견준다 - npm 꼴(확장자 없는 스크립트와 `.cmd` 가 나란히), `.exe`, 스크립트만, 없는 것, 경로로 준 것."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("tool.exe", "shim", "shim.cmd", "script"):
        (bin_dir / name).write_bytes(b"@echo off\n" if name.endswith(".cmd") else b"#!/bin/sh\n")
        (bin_dir / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.chdir(tmp_path)
    found = {}
    for command in ("tool.exe", "tool", "shim", "shim.cmd", "script", "missing", str(bin_dir / "tool.exe"), str(bin_dir / "missing")):
        found[command] = harness_catalog.installed_path(command)
        assert found[command] == _old_installed_path(command), command
    assert found["tool.exe"] and found["shim.cmd"] and found[str(bin_dir / "tool.exe")], found
    assert found["missing"] is None and found[str(bin_dir / "missing")] is None


def test_a_command_is_searched_once(monkeypatch):
    """예전에는 없는 명령을 Windows 에서 세 번(풀기 한 번 + 찾기 두 번), POSIX 에서 두 번 찾았다. 이제 깔렸든 없든 한 번이다."""
    asked: list[str] = []
    monkeypatch.setattr(shutil, "which", lambda name: asked.append(name) or ("/bin/present" if name == "present" else None))
    assert harness_catalog.installed_path("absent") is None
    assert harness_catalog.installed_path("present") == "/bin/present"
    assert harness_catalog.installed_path("") is None
    assert asked == ["absent", "present"]


@pytest.fixture
def real_which(monkeypatch):
    """진짜 `shutil.which` 를 세는 껍데기 - 제품의 지름길은 그것이 그대로일 때만 서므로 두 이름을 함께 바꾼다. 폴더 이름의 기억은 비우고 시작한다."""
    asked: list[str] = []
    plain = shutil.which

    def counted(name, *args, **kwargs):
        asked.append(name)
        return plain(name, *args, **kwargs)

    monkeypatch.setattr(hostpath, "IS_WINDOWS", True)
    monkeypatch.setattr(hostpath, "_FOLDER_NAMES", {})
    monkeypatch.setattr(hostpath, "_WHICH", counted)
    monkeypatch.setattr(shutil, "which", counted)
    return asked


def _program(folder, name):
    path = folder / (name + (".exe" if os.name == "nt" else ""))
    path.write_bytes(b"#!/bin/sh\n")
    path.chmod(0o755)
    return path


def test_an_absent_command_is_known_from_the_folder_names(tmp_path, monkeypatch, real_which):
    """없는 명령은 폴더마다 확장자를 붙여 묻지 않는다. 있는 명령의 답은 늘 `shutil.which` 가 낸다."""
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
    program = _program(tmp_path / "two", "present")
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "one"), str(tmp_path / "gone"), str(tmp_path / "two")]))
    monkeypatch.chdir(tmp_path)
    assert hostpath.which("absent") is None and real_which == []
    assert os.path.normcase(hostpath.which("present")) == os.path.normcase(str(program)) and real_which == ["present"]
    assert hostpath.which(str(program)) == str(program), "a path is never looked up by name"


def test_only_the_folders_that_hold_the_name_are_searched(tmp_path, monkeypatch, real_which):
    """PATH 의 차례와 확장자의 차례는 `shutil.which` 의 것 그대로다. 지금 폴더에 든 이름은 그 차례까지 `shutil.which` 에 맡긴다."""
    folders = [tmp_path / name for name in ("empty", "first", "second", "here")]
    for folder in folders:
        folder.mkdir()
    for folder, names in ((folders[1], ("tool.cmd",)), (folders[2], ("tool.exe", "tool.cmd", "tool")), (folders[3], ("local.cmd",))):
        for name in names:
            (folder / name).write_bytes(b"#!/bin/sh\n")
            (folder / name).chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, folders[:3])))
    monkeypatch.chdir(folders[3])
    searched = []
    plain = shutil._access_check
    monkeypatch.setattr(shutil, "_access_check", lambda path, mode: searched.append(os.path.dirname(path)) or plain(path, mode))
    for name in ("tool", "TOOL", "tool.exe", "tool.cmd", "local", "tool.missing"):
        expected = shutil.which(name)
        searched.clear()
        assert hostpath.which(name) == expected, name
        assert name == "local" or str(folders[0]) not in searched, name
    assert os.name != "nt" or os.path.samefile(hostpath.which("tool"), folders[1] / "tool.cmd")


def test_a_command_installed_or_removed_later_is_seen_at_once(tmp_path, monkeypatch, real_which):
    """앱을 켠 채 깐 CLI 를 다음 찾기가 본다 - 폴더의 수정 시각이 바뀌면 이름을 다시 읽는다. 기억이 선 뒤(오래된 폴더)에도, 막 바뀐 폴더에서도."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(hostpath, "_SETTLED_NS", 3_600 * 10**9)      # 바쁜 기계가 여기서 몇 초 멈춰도 "막 바뀐 폴더" 다
    for settled in (False, True):
        if settled:
            os.utime(folder, (1_600_000_000, 1_600_000_000))
        assert hostpath.which("late") is None
        assert (os.path.abspath(folder) in hostpath._FOLDER_NAMES) is settled, "a folder that just changed is not remembered"
        program = _program(folder, "late")
        assert hostpath.which("late"), "installed while the app is open"
        program.unlink()
        assert hostpath.which("late") is None


def test_a_path_folder_that_points_elsewhere_is_read_again(tmp_path, monkeypatch, real_which):
    """버전을 바꾸는 도구는 PATH 의 폴더(링크)가 가리키는 곳을 바꾼다 - 두 폴더의 수정 시각이 같아도 예전 이름들로 답하지 않는다."""
    for version, name in (("v1", "older"), ("v2", "newer")):
        (tmp_path / version).mkdir()
        _program(tmp_path / version, name)
        os.utime(tmp_path / version, (1_600_000_000, 1_600_000_000))
    link = tmp_path / "current"

    def point(version):
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(tmp_path / version), str(link))
        else:
            link.symlink_to(tmp_path / version, target_is_directory=True)

    monkeypatch.setenv("PATH", str(link))
    monkeypatch.chdir(tmp_path)
    point("v1")
    assert hostpath.which("older") and hostpath.which("newer") is None
    os.rmdir(link) if os.name == "nt" else link.unlink()
    point("v2")
    assert hostpath.which("newer") and hostpath.which("older") is None


@pytest.mark.parametrize("name", ["VERYLO~1", "tool.", "tool ", "tool.exe:stream", "도구", "bin/tool"])
def test_a_name_windows_may_read_differently_is_left_to_the_plain_lookup(tmp_path, monkeypatch, real_which, name):
    """8.3 짧은 이름 · 끝의 점과 빈칸은 폴더의 목록에 그 글자로 없는데 Windows 는 연다 - 목록에 없다고 없다 하지 않는다."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.chdir(tmp_path)
    hostpath.which(name)
    assert real_which == [name]


def test_a_path_read_again_inside_a_request_is_searched_again(tmp_path, monkeypatch):
    """요청 안에서 PATH 를 새로 읽으면(`refresh_path`) 앞의 "없다" 를 다시 쓰지 않는다."""
    program = _program(tmp_path, "fresh")
    monkeypatch.setenv("PATH", str(tmp_path / "gone"))
    with read_scope.scope():
        assert harness_catalog.installed_path("fresh") is None
        monkeypatch.setenv("PATH", str(tmp_path))
        assert os.path.normcase(harness_catalog.installed_path("fresh") or "") == os.path.normcase(str(program))


def test_an_unreadable_folder_falls_back_to_the_plain_lookup(tmp_path, monkeypatch, real_which):
    """이름을 읽지 못한 폴더가 하나라도 있으면 없다고 말하지 않는다 - 예전 찾기가 답한다."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.chdir(tmp_path)

    def refuse(path):
        raise PermissionError(path)

    monkeypatch.setattr(hostpath.os, "listdir", refuse)
    assert hostpath.which("absent") is None and real_which == ["absent"]


def test_folder_names_are_checked_once_per_request(tmp_path, monkeypatch, real_which):
    tmp_path = tmp_path.resolve()                              # `getcwd()` 는 푼 자리를 댄다(macOS 의 임시 폴더는 링크 아래다)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    checked = []
    names = hostpath._names_in
    monkeypatch.setattr(hostpath, "_names_in", lambda folder: checked.append(folder) or names(folder))
    with read_scope.scope():
        for name in ("a", "b", "c"):
            assert hostpath.which(name) is None
        assert len(checked) == len({str(tmp_path)})
        monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + str(tmp_path / "more"))
        assert hostpath.which("a") is None
        assert len(checked) == 3, "a new PATH is read again, also inside the request"
    hostpath.which("a")
    assert len(checked) == 5


def test_the_state_folder_is_resolved_once_per_request(tmp_path, monkeypatch):
    """에이전트마다의 상태 파일 자리는 폴더를 한 번만 풀고 낸다 - 뿌리 밖을 가리키는 폴더와 링크는 여전히 자리를 내지 않는다."""
    monkeypatch.setattr(roster, "state_root", lambda: tmp_path / "root")
    folder = tmp_path / "root" / "config" / "agent-state"
    folder.mkdir(parents=True)
    asked = []
    inside = roster.safepath.inside
    monkeypatch.setattr(roster.safepath, "inside", lambda base, candidate: asked.append(candidate) or inside(base, candidate))
    with read_scope.scope():
        assert [roster.state_path(name) for name in ("a", "b", "c")] == [folder / f"{name}.json" for name in "abc"]
        assert asked == [folder]
        assert roster.state_path("../../x") is None and roster.state_path("con") is None
    assert roster.state_path("a") == folder / "a.json" and asked == [folder, folder], "outside a request it is checked every time"

    outside = tmp_path / "outside"
    outside.mkdir()
    folder.rmdir()
    try:
        os.symlink(outside, folder, target_is_directory=True)
    except OSError:
        if os.name != "nt" or subprocess.run(["cmd", "/c", "mklink", "/J", str(folder), str(outside)], capture_output=True).returncode:
            pytest.skip("this account cannot make links")
    with read_scope.scope():
        assert roster.state_path("a") is None and roster.state_path("b") is None


# ── 4. 실행 목록 ────────────────────────────────────────────────────────────────────────
def _run(root, day: str, run_id: str, **fields):
    path = root / "runs" / day / f"run_{run_id}" / "run.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {"run_id": run_id, "status": "completed", "timestamp": f"{day}T00:00:00Z", "structure": {"meta": {"id": f"agent_{run_id}"}}, **fields}
    path.write_bytes(json.dumps(doc).encode("utf-8"))
    return path


@pytest.fixture
def runs(tmp_path, monkeypatch):
    """run 셋과, 목록에 들지 않아야 하는 것 넷(끝나지 않은 폴더 · 다른 이름의 폴더 · 깨진 파일 · 폴더 밖 파일)."""
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "_runs_cache", {})
    monkeypatch.setattr(storage, "_run_path_cache", {})
    files = [_run(tmp_path, "2026-11-01", "aaa"), _run(tmp_path, "2026-11-02", "bbb"), _run(tmp_path, "2026-11-03", "ccc")]
    (tmp_path / "runs" / "2026-11-02" / "run_unfinished").mkdir()
    (tmp_path / "runs" / "2026-11-02" / "other_dir").mkdir()
    (tmp_path / "runs" / "2026-11-02" / "other_dir" / "run.json").write_bytes(b"{}")
    broken = tmp_path / "runs" / "2026-11-03" / "run_broken" / "run.json"
    broken.parent.mkdir()
    broken.write_bytes(b"{ not json")
    (tmp_path / "runs" / "note.txt").write_bytes(b"x")
    return files


def test_the_run_list_is_what_it_was(runs, tmp_path):
    assert [row["run_id"] for row in storage.list_runs()] == ["ccc", "bbb", "aaa"], "newest first; unfinished, foreign and broken entries are left out"
    assert [path for path, _stat in storage.iter_run_stats(tmp_path / "runs")] == [str(p) for p in storage.iter_run_json(tmp_path / "runs")]
    assert storage._run_path_cache == {**{p.parent.name[4:]: p for p in runs}, "broken": tmp_path / "runs" / "2026-11-03" / "run_broken" / "run.json"}
    assert storage._find_run_file("bbb") == runs[1]


def test_the_run_list_stats_each_run_once(runs, monkeypatch):
    """예전에는 있는지 보고(`exists`) 다시 stat 했다 - run 하나에 두 번. 이제 한 번이고, 바뀌지 않은 run 은 다시 열지 않는다."""
    storage.list_runs()
    stats: list[str] = []
    checks: list[str] = []
    opened: list[str] = []
    real_stat, real_exists, real_parse = os.stat, os.path.exists, run_notes.parse

    def stat(path, *args, **kwargs):
        if str(path).endswith("run.json"):
            stats.append(os.path.basename(os.path.dirname(str(path))))
        return real_stat(path, *args, **kwargs)

    def exists(path):
        if str(path).endswith("run.json"):
            checks.append(str(path))
        return real_exists(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, "stat", stat)
        patch.setattr(os.path, "exists", exists)
        patch.setattr(run_notes, "parse", lambda key, st, **kw: opened.append(os.path.basename(os.path.dirname(key))) or real_parse(key, st, **kw))
        rows = storage.list_runs()
    assert sorted(stats) == ["run_aaa", "run_bbb", "run_broken", "run_ccc", "run_unfinished"], "one stat per run folder, also the one with no file yet"
    assert checks == [], "no separate existence check"
    assert opened == ["run_broken"], "only the file that never parsed is opened again"
    assert [row["run_id"] for row in rows] == ["ccc", "bbb", "aaa"]


def test_the_run_list_cache_keeps_the_keys_other_code_drops(runs):
    """다른 자리(평점 저장 · 러너의 마무리)는 `_runs_cache.pop(str(경로))` 로 그 run 의 요약을 버린다 - 열쇠가 그 글자여야 수정 시각이 같아도 새 값을 읽는다."""
    assert storage.list_runs()[1]["status"] == "completed"
    assert set(storage._runs_cache) == {str(p) for p in runs}
    path = runs[1]
    before = path.stat()
    path.write_bytes(path.read_bytes().replace(b'"completed"', b'"stopped"'))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert storage.list_runs()[1]["status"] == "completed", "same mtime: the remembered summary is still used"
    storage._runs_cache.pop(str(path), None)
    assert storage.list_runs()[1]["status"] == "stopped"


def test_a_removed_run_leaves_the_list_and_a_new_one_joins(runs, tmp_path):
    storage.list_runs()
    shutil.rmtree(runs[0].parent)
    _run(tmp_path, "2026-11-04", "ddd")
    assert [row["run_id"] for row in storage.list_runs()] == ["ddd", "ccc", "bbb"]
    assert str(runs[0]) not in storage._runs_cache


def test_recent_runs_are_the_top_of_the_run_list_without_reading_old_days(tmp_path, monkeypatch):
    """새 날짜의 폴더부터 읽어도 `list_runs()` 의 앞부분과 같다 - 밤을 넘겨 끝난 실행(폴더는 시작한 날, 시각은 끝난 때)도 제자리에 든다."""
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "_runs_cache", {})
    monkeypatch.setattr(storage, "_run_path_cache", {})
    assert storage.recent_runs() == []
    for day in range(1, 21):
        for at in range(3):
            _run(tmp_path, f"2026-11-{day:02d}", f"d{day:02d}{at}", timestamp=f"2026-11-{day:02d}T1{at}:00:00Z")
    _run(tmp_path, "2026-11-17", "overnight", timestamp="2026-11-20T23:00:00Z")
    _run(tmp_path, "imported", "elsewhere", timestamp="2026-11-20T22:00:00Z")
    monkeypatch.setattr(storage, "RECENT_RUNS", 7)
    walked: list[str] = []
    real = storage._day_run_stats
    monkeypatch.setattr(storage, "_day_run_stats", lambda day: walked.append(os.path.basename(day)) or real(day))
    recent = storage.recent_runs()
    assert walked == ["imported", "2026-11-20", "2026-11-19", "2026-11-18", "2026-11-17"], "newest first, two spare days, none older"
    assert [row["run_id"] for row in recent][:2] == ["overnight", "elsewhere"]
    assert recent == storage.list_runs()[:7]


def test_one_agent_status_reads_the_run_list_once(reg, monkeypatch):
    """상태 한 편은 최근 실행을 두 자리에서 읽는다(사용량 한도 · 준비 점) - 요청 범위 안에서는 한 번, 범위 밖과 다음 범위에서는 새로 읽는다."""
    listed: list[int] = []
    rows = [{"run_id": "r1", "structure_id": "agent_devin", "status": "completed", "timestamp": "2026-12-01T00:00:00Z"}]
    monkeypatch.setattr(storage, "_recent_run_files", lambda: listed.append(1) or list(rows))
    doc = {"id": "devin", "runtime": "cli", "engine": {"command": "devin"}}

    def both():
        limited = roster_api._agent_usage_limit(doc, cmd="devin", email=None)
        return limited, agent_readiness.last_chat_run("devin")

    with read_scope.scope():
        assert both() == (None, {"ok": True, "at": "2026-12-01T00:00:00Z", "run_id": "r1", "reason": None})
    assert len(listed) == 1
    rows.insert(0, {"run_id": "r2", "structure_id": "agent_devin", "status": "failed", "timestamp": "2026-12-02T00:00:00Z"})
    with read_scope.scope():
        assert both()[1]["run_id"] == "r2", "the next request sees the new run"
    assert len(listed) == 2
    both()
    assert len(listed) == 4, "outside a request scope every read is fresh, as before"
