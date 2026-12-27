"""Setup 띠와 셸 모드 (S12 · git 과 PATH 다시 읽기는 S19) — **실기계를 안 읽는다.**

`GET /api/registry/setup` 은 `setup_status(which=, node_version=, git_version=, refresh=)` 로 판정을 주입받고 로그인 판정은 `_logged_in`
을 갈아끼운다. git 의 판 조회(`_git_version`)는 가짜 `subprocess.run` 으로 잰다 — 진짜 git 을 띄우지 않는다.
셸 터미널은 가짜 `open_session`·`type_prompt` 로 argv·env·`submit` 을 잰다 — 실 PowerShell 은 상주 Playwright(`catalog-install.spec.js`)가 띄운다.
레지스트리는 tmp 로 복사한다 — dsh 설치 문구의 정본이 카탈로그 행이라 `setup_status` 가 `storage.registry_dir()` 을 읽는다(설계 회차 2).
"""
from __future__ import annotations

import os
import shutil
import subprocess

import pytest
from httpx import ASGITransport, AsyncClient

from backend import _winexec, hostpath, roster_api, storage
from backend.main import create_app

from _paths import REPO_ROOT
from _optional import needs_seed_roster


@pytest.fixture
def app(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    (tmp_path / "structures").mkdir()
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh-home"))
    return create_app()


def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


class _FakeSession:
    def __init__(self, argv, **kw):
        self.argv, self.kw, self.id, self.writes = list(argv), kw, "t-shell", []

    def info(self):
        return {"id": self.id, "argv": self.argv, "label": self.kw.get("label"),
                "agent_id": self.kw.get("agent_id"), "alive": True}

    def write(self, data):
        self.writes.append(data)


# ── Setup ─────────────────────────────────────────────────────────────────────
@needs_seed_roster
def test_setup_reports_node_dsh_and_logins_from_sealed_probes(app, monkeypatch):
    installed = {"node": "/bin/node", "dsh": "/bin/dsh"}
    seen: list[bool] = []

    def fake_logged_in(doc, entry, *, fresh=False, probe=True, stale_ok=False):
        seen.append((probe, stale_ok))
        return doc.get("id") == "claude"

    monkeypatch.setattr(roster_api, "_logged_in", fake_logged_in)
    out = roster_api.setup_status(which=lambda n: installed.get(n), node_version=lambda: "v24.14.0")
    assert seen and all(p is False for p, _ in seen)                       # Setup 띠는 캐시만 본다 — 프로브를 새로 띄우지 않는다
    assert all(s is True for _, s in seen)                                  # 카드와 같은 표시용 규칙으로 센다(D642 — 답 없는 확인을 파일 추측으로 세지 않는다)
    assert out["node"] == {"ok": True, "version": "v24.14.0", "path": "/bin/node"}
    assert out["dsh"]["ok"] is True and out["dsh"]["path"] == "/bin/dsh"
    assert out["dsh"]["install"] == "npm i -g @deepseek-ai/dsh"          # 카탈로그 dsh 행의 install 칸 — 정본 하나
    assert out["logins"] == {"ok": True, "count": 1, "agents": ["claude"]}
    assert out["checked_at"].endswith("Z")


def test_setup_says_what_is_missing(app, monkeypatch):
    monkeypatch.setattr(roster_api, "_logged_in", lambda doc, entry, *, fresh=False, probe=True, stale_ok=False: None)
    out = roster_api.setup_status(which=lambda n: None, node_version=lambda: None)
    assert out["node"] == {"ok": False, "version": None, "path": None}
    assert out["dsh"]["ok"] is False and out["dsh"]["path"] is None and out["dsh"]["install"] == "npm i -g @deepseek-ai/dsh"
    assert out["logins"] == {"ok": False, "count": 0, "agents": []}


async def test_the_setup_route_answers_with_the_three_answers(app, monkeypatch):
    """라우트는 `setup_status` 를 그대로 낸다 — S19 부터 `git` 칸이 하나 더 있다(이름은 S12 때의 것 그대로)."""
    monkeypatch.setattr(roster_api, "setup_status", lambda: {"node": {"ok": True}, "git": {"ok": True}, "dsh": {"ok": True},
                                                             "logins": {"ok": False, "count": 0, "agents": []}, "checked_at": "x"})
    async with _c(app) as c:
        r = await c.get("/api/registry/setup")
    assert r.status_code == 200 and set(r.json()) == {"node", "git", "dsh", "logins", "checked_at"}


# ── git · PATH 다시 읽기 (S19) ─────────────────────────────────────────────────
def _no_logins(monkeypatch):
    monkeypatch.setattr(roster_api, "_logged_in", lambda doc, entry, *, fresh=False, probe=True, stale_ok=False: None)


def _fake_git_run(monkeypatch, result):
    """`git --version` 의 가짜 — 부른 argv · kw 를 적는다. `result` 가 예외면 던진다."""
    seen: list[tuple[list[str], dict]] = []

    def run(argv, **kw):
        seen.append((list(argv), kw))
        if isinstance(result, BaseException):
            raise result
        return result if not callable(result) else result(argv)

    monkeypatch.setattr(roster_api, "_git_version_cache", (0.0, None))
    monkeypatch.setattr(roster_api.subprocess, "run", run)
    return seen


def test_setup_reports_git_missing_without_an_exception(app, monkeypatch):
    """git 이 PATH 에 없으면 `git` 은 ok=false 이고 판 조회를 아예 띄우지 않는다 — 예외가 아니라 답이다. PATH 에는 있는데 판을 못
    읽으면 ok=false 에 경로만 싣고, 판 조회 자체도 실행 파일이 없으면(FileNotFoundError) None 이다."""
    _no_logins(monkeypatch)
    out = roster_api.setup_status(which=lambda n: None, node_version=lambda: None, refresh=lambda: None,
                                  git_version=lambda: pytest.fail("no git on PATH — its version must not be asked"))
    assert out["git"] == {"ok": False, "version": None, "path": None}
    assert {"node", "dsh", "logins", "checked_at"} <= set(out)                     # 다른 칸은 그대로
    out = roster_api.setup_status(which=lambda n: "/usr/bin/git" if n == "git" else None, node_version=lambda: None,
                                  git_version=lambda: None, refresh=lambda: None)
    assert out["git"] == {"ok": False, "version": None, "path": "/usr/bin/git"}
    seen = _fake_git_run(monkeypatch, FileNotFoundError(2, "The system cannot find the file specified"))
    assert roster_api._git_version() is None
    assert roster_api._git_version() is None and len(seen) == 2                   # 실패는 캐시하지 않는다 — 깔면 곧 보인다
    _fake_git_run(monkeypatch, subprocess.TimeoutExpired(["git", "--version"], 5))
    assert roster_api._git_version() is None
    _fake_git_run(monkeypatch, subprocess.CompletedProcess(["git", "--version"], 1, "", "fatal: broken"))
    assert roster_api._git_version() is None


def test_setup_reports_git_present(app, monkeypatch):
    """git 이 PATH 에 있고 판을 읽으면 ok=true. 판 조회는 맨 이름 `git --version`(실행 경로 `workspace._git` 과 같은 검색)을 깨끗한
    환경 · 창 없이 · 시간 상한을 두고 한 번 띄우고, 첫 줄의 숫자 판만 싣는다(없으면 첫 줄 그대로). 성공은 60초 캐시한다."""
    _no_logins(monkeypatch)
    git = r"C:\Program Files\Git\cmd\git.exe"
    out = roster_api.setup_status(which={"git": git}.get, node_version=lambda: None, git_version=lambda: "2.47.1",
                                  refresh=lambda: None)
    assert out["git"] == {"ok": True, "version": "2.47.1", "path": git}

    monkeypatch.setenv("NABLA_PROBE_VENDOR_API_KEY", "sk-should-not-leak")
    seen = _fake_git_run(monkeypatch, lambda argv: subprocess.CompletedProcess(argv, 0, "git version 2.47.1.windows.1\n", ""))
    assert roster_api._git_version() == "2.47.1"
    assert roster_api._git_version() == "2.47.1" and len(seen) == 1               # 성공은 캐시 — 두 번째는 띄우지 않는다
    argv, kw = seen[0]
    assert argv == ["git", "--version"]
    assert kw["creationflags"] == _winexec.NO_WINDOW and kw["timeout"] and "NABLA_PROBE_VENDOR_API_KEY" not in kw["env"]
    _fake_git_run(monkeypatch, lambda argv: subprocess.CompletedProcess(argv, 0, "git version unknown-build\nmore\n", ""))
    assert roster_api._git_version() == "git version unknown-build"


def test_setup_rereads_the_user_path_before_looking(app, monkeypatch):
    """node · git 칩이 방금 깐 것을 본다 — 저장된 PATH 를 다시 읽은(`refresh`) **뒤에** 찾는다. 주입하지 않으면 셸 스위치를 아는
    `hostpath.refresh_path` 를 부를 때 찾아 부른다(시험의 monkeypatch 가 먹는다)."""
    _no_logins(monkeypatch)
    on_path: dict[str, str] = {}
    order: list[str] = []

    def refresh():
        order.append("refresh")
        on_path.update(node=r"C:\Program Files\nodejs\node.exe", git=r"C:\Program Files\Git\cmd\git.exe")

    def which(name):
        order.append(f"which {name}")
        return on_path.get(name)

    out = roster_api.setup_status(which=which, node_version=lambda: "v24.14.0", git_version=lambda: "2.47.1",
                                  refresh=refresh)
    assert order[0] == "refresh" and len(order) > 1
    assert out["node"]["ok"] is True and out["git"] == {"ok": True, "version": "2.47.1", "path": on_path["git"]}

    calls: list[dict] = []
    monkeypatch.setattr(hostpath, "refresh_path", lambda **kw: calls.append(kw) or {"changed": False, "added": 0})
    roster_api.setup_status(which=lambda n: None, node_version=lambda: None, git_version=lambda: None)
    assert calls == [{}]


# ── 셸 모드 ───────────────────────────────────────────────────────────────────
async def test_a_shell_terminal_types_the_command_but_never_presses_enter(app, monkeypatch):
    from backend.terminal import inject
    from backend.terminal import session as term

    opened: list[_FakeSession] = []

    def _open(argv, **kw):
        s = _FakeSession(argv, **kw)
        opened.append(s)
        return s

    typed: list[tuple[str, bool]] = []

    async def _type(session, prompt, *, wait_boot=True, submit=True):
        typed.append((prompt, submit))
        return "skipped"

    monkeypatch.setattr(term, "open_session", _open)
    monkeypatch.setattr(inject, "type_prompt", _type)
    async with _c(app) as c:
        r = await c.post("/api/terminals", json={"shell": True, "type": "npm i -g @openai/codex",
                                                 "label": "Install Codex", "harness_id": "claude"})
    assert r.status_code == 200, r.json()
    assert r.json()["shell"] is True and r.json()["label"] == "Install Codex"
    assert opened[0].argv == term.shell_argv() and opened[0].argv          # 카탈로그 행(harness_id)은 무시 · 빈 argv 아님
    assert opened[0].kw.get("agent_id") is None
    assert "PATH" in {k.upper() for k in opened[0].kw["env"]}             # npm·PATH 는 남는다
    assert typed == [("npm i -g @openai/codex", False)]                    # Enter 는 사용자


async def test_a_shell_terminal_does_not_carry_api_keys(app, monkeypatch):
    """설계 회차 1 critical — `create_app()` 의 `load_env()` 가 `.env` 키를 `os.environ` 에 심어 두므로 셸 env 도 `clean_env()` 여야 한다."""
    from backend.terminal import inject
    from backend.terminal import session as term

    monkeypatch.setenv("SOMEVENDOR_API_KEY", "sk-should-not-leak")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "tok-should-not-leak")
    opened: list[_FakeSession] = []

    def _open(argv, **kw):
        s = _FakeSession(argv, **kw)
        opened.append(s)
        return s

    async def _type(session, prompt, *, wait_boot=True, submit=True):
        return "skipped"

    monkeypatch.setattr(term, "open_session", _open)
    monkeypatch.setattr(inject, "type_prompt", _type)
    async with _c(app) as c:
        r = await c.post("/api/terminals", json={"shell": True, "type": "codex login"})
    assert r.status_code == 200, r.json()
    env = opened[0].kw["env"]
    assert not [k for k in env if k.endswith("_API_KEY")] and "ANTHROPIC_AUTH_TOKEN" not in env
    assert "PATH" in {k.upper() for k in env}


async def test_a_shell_terminal_rereads_the_saved_path_before_building_its_env(app, monkeypatch):
    """S19 — 셸 모드는 env 를 만들기 **전에** 저장된 PATH 를 다시 읽는다(셸 스위치) — Setup 띠의 `Install` 이 방금 깐 node 의 npm 을
    찾게. 레지스트리는 가짜 리더다."""
    from backend.terminal import inject
    from backend.terminal import session as term

    npm = r"C:\Users\u\AppData\Roaming\npm"
    monkeypatch.setenv(hostpath.PATH_REFRESH_ENV, "1")
    monkeypatch.setenv("PATH", r"C:\WINDOWS\system32")                     # 끝에 되돌린다
    monkeypatch.setattr(hostpath, "read_persisted_path", lambda: ([r"C:\WINDOWS\system32"], [npm]))
    opened: list[_FakeSession] = []

    def _open(argv, **kw):
        s = _FakeSession(argv, **kw)
        opened.append(s)
        return s

    async def _type(session, prompt, *, wait_boot=True, submit=True):
        return "skipped"

    monkeypatch.setattr(term, "open_session", _open)
    monkeypatch.setattr(inject, "type_prompt", _type)
    async with _c(app) as c:
        r = await c.post("/api/terminals", json={"shell": True, "type": "npm i -g @openai/codex"})
    assert r.status_code == 200, r.json()
    env_path = next(v for k, v in opened[0].kw["env"].items() if k.upper() == "PATH")
    assert env_path.split(";") == [r"C:\WINDOWS\system32", npm]


def test_the_server_rereads_the_saved_path_once_at_startup(app, monkeypatch):
    """S19 — 설치 직후의 자동 실행 · 재기동은 옛 env 를 물려받으므로 lifespan 이 씨앗 · 복구보다 먼저 한 번 다시 읽는다. 리더가 실패해도
    기동은 막히지 않는다."""
    from starlette.testclient import TestClient

    npm = r"C:\Users\u\AppData\Roaming\npm"
    monkeypatch.setenv(hostpath.PATH_REFRESH_ENV, "1")
    monkeypatch.setenv("NABLA_MOCK", "1")                                  # 예열 루프를 끈다 — 다시 읽기만 센다
    monkeypatch.setenv("PATH", r"C:\WINDOWS\system32")
    calls: list[int] = []
    monkeypatch.setattr(hostpath, "read_persisted_path",
                        lambda: calls.append(1) or ([r"C:\WINDOWS\system32"], [npm]))
    with TestClient(app) as c:
        assert c.get("/health").status_code == 200
    assert calls == [1] and os.environ["PATH"].split(";")[-1] == npm

    def broken():
        raise RuntimeError("registry exploded")

    monkeypatch.setattr(hostpath, "read_persisted_path", broken)
    with TestClient(create_app()) as c:
        assert c.get("/health").status_code == 200


async def test_a_multi_line_type_is_refused_in_shell_mode(app, monkeypatch):
    """셸 프롬프트에 놓는 것은 한 줄이다 — PowerShell 5.1 은 bracketed paste 를 안 켠다(iterate 회차 1). 거절이면 셸을 띄우지도 않는다."""
    from backend.terminal import session as term

    monkeypatch.setattr(term, "open_session", lambda argv, **kw: pytest.fail("a refused request must not open a shell"))
    async with _c(app) as c:
        r = await c.post("/api/terminals", json={"shell": True, "type": "npm i -g x\nnpm i -g y"})
    assert r.status_code == 400 and "one line" in r.json()["detail"]


async def test_a_shell_that_dies_before_typing_is_reaped_and_answers_400(app, monkeypatch, caplog):
    """부팅 대기 중 셸이 죽으면 500 이 아니라 400 이고, 세션은 대장에서 회수된다(고아 없음 — iterate 회차 1)."""
    from backend.terminal import inject
    from backend.terminal import session as term

    closed: list[str] = []
    monkeypatch.setattr(term, "open_session", lambda argv, **kw: _FakeSession(argv, **kw))
    monkeypatch.setattr(term.registry, "close", lambda sid: closed.append(sid) or True)

    async def _boom(session, prompt, *, wait_boot=True, submit=True):
        raise OSError("pty closed")

    monkeypatch.setattr(inject, "type_prompt", _boom)
    with caplog.at_level("WARNING", logger="nabla.terminal"):
        async with _c(app) as c:
            r = await c.post("/api/terminals", json={"shell": True, "type": "codex login"})
    assert r.status_code == 400 and r.json()["detail"] == "Terminal closed. Try again."
    assert "exited before command could be typed" in caplog.text and "pty closed" in caplog.text
    assert closed == ["t-shell"]


async def test_without_the_shell_flag_the_old_catalog_path_is_unchanged(app, monkeypatch):
    from backend.terminal import session as term

    monkeypatch.setattr(term, "open_session", lambda argv, **kw: pytest.fail("no catalog row should open a session"))
    async with _c(app) as c:
        r = await c.post("/api/terminals", json={})
        r2 = await c.post("/api/terminals", json={"harness_id": "no-such-harness"})
    assert r.status_code == 404 and r2.status_code == 404
