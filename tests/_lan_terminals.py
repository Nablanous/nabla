"""LAN 터미널 시험(`test_lan_terminals.py` · `test_lan_terminals_e2e.py`)의 공용 토대 - 가짜 터미널, 호출 센서, 요청 표.

- **가짜 터미널**: 자식 프로세스가 없는 PTY(`FakePty`)를 단 `TerminalSession` 을 전역 대장에 꽂는다. 일반 세션과 로그인 세션(D474) 하나씩이 늘 쓰는 짝이다.
- **센서(`Reach`)**: 자격 · 프로필 · 터미널 대장을 건드리는 자리마다 호출을 센다. LAN 요청이 거절되기 전에 어디까지 갔는지를 함수 호출로 본다 - 프로세스를 띄우는 자리만 가짜로 바꾸고
  나머지는 실물을 부르므로, 같은 요청이 루프백에서는 센서를 울린다(센서가 살아 있다는 대조).
- **요청 표(`CASES`)**: 터미널을 열고 · 보고 · 쓰고(훅 신호 · `input`) · 닫고 · 로그인을 시작하는 HTTP 길의 전부. WS 는 `/api/terminals/{sid}/stream` 하나다.
"""
from __future__ import annotations

import sys

from backend import agent_login, api_auth, connection_keys, harness_catalog, hostpath, roster
from backend.accounts import store as accounts
from backend.terminal import session as term

LOGIN_AGENT = "test-agent"
LOGIN_URL = f"/api/registry/roster/{LOGIN_AGENT}/login"
SID, LOGIN_SID = "ordinary01", "loginterm01"
#: (이름, 메서드, 경로, 본문) - 열기 둘 · 목록 · 읽기 · 닫기 · 일괄 닫기 · 훅 신호 · 로그인. 본문은 시험이 아는 가짜 값뿐이다.
CASES = [
    ("list", "GET", "/api/terminals", None),
    ("open a shell", "POST", "/api/terminals", {"shell": True}),
    ("open an agent", "POST", "/api/terminals", {"agent_id": LOGIN_AGENT}),
    ("read", "GET", f"/api/terminals/{SID}?screen=true", None),
    ("read a sign-in terminal", "GET", f"/api/terminals/{LOGIN_SID}", None),
    ("close", "DELETE", f"/api/terminals/{SID}", None),
    ("close a sign-in terminal", "DELETE", f"/api/terminals/{LOGIN_SID}", None),
    ("type into", "POST", f"/api/terminals/{SID}/input", {"text": "ls", "keys": ["enter"]}),
    ("type into a sign-in terminal", "POST", f"/api/terminals/{LOGIN_SID}/input", {"text": "x"}),
    ("close all", "POST", "/api/terminals/close-all", {}),
    ("turn signal", "POST", f"/api/terminals/{SID}/turn", {"state": "start"}),
    ("start a sign-in", "POST", LOGIN_URL, {"cols": 80, "rows": 24}),
]
#: 루프백 대조 - 같은 요청이 루프백에서는 이 센서를 울린다(센서가 죽어 있어서 LAN 이 조용한 것이 아니라는 증거).
CONTROL = {"list": "registry.list", "open a shell": "term.open_session", "open an agent": "roster.get_agent", "read": "registry.get",
           "read a sign-in terminal": "registry.get", "close": "registry.close", "close a sign-in terminal": "registry.close",
           "close all": "registry.close_all", "turn signal": "registry.get", "start a sign-in": "agent_login.start",
           "type into": "registry.get", "type into a sign-in terminal": "registry.get"}


class FakePty:
    """자식 프로세스가 없는 PTY - 쓴 것과 크기만 적는다."""

    def __init__(self):
        self.running, self.written, self.size = True, [], None

    def isalive(self):
        return self.running

    def terminate(self, force=False):
        self.running = False

    def write(self, data):
        self.written.append(data)

    def setwinsize(self, rows, cols):
        self.size = (rows, cols)


def fake_session(directory, sid, *, login=None):
    s = term.TerminalSession([sys.executable], cwd=directory, env={}, session_id=sid, login=login)
    s._pty = FakePty()
    return term.registry.add(s)


def seed_sessions(directory):
    """대장을 비우고 일반 세션 하나와 로그인 세션 하나를 심는다 - (일반, 로그인)."""
    term.registry.close_all()
    return fake_session(directory, SID), fake_session(directory, LOGIN_SID, login=LOGIN_AGENT)


class Reach:
    """자격 · 프로필 · 터미널 대장을 건드리는 자리마다 호출을 센다. 센 이름의 목록이 `calls` 다."""

    def __init__(self):
        self.calls: list[str] = []

    def take(self) -> list[str]:
        out, self.calls = self.calls, []
        return out


def install_reach(monkeypatch, directory) -> Reach:
    """LAN 요청이 거절되기 전에 어디까지 갔는지 본다. **프로세스를 띄우는 자리만** 가짜로 바꾸고(루프백 대조가 끝까지 가게) 나머지는 실물을 부른다. `monkeypatch` 가 끝나면 되돌아간다."""
    seen = Reach()

    def watch(label, owner, name, replacement=None):
        original = getattr(owner, name)

        def spy(*args, **kwargs):
            seen.calls.append(label)
            return (replacement or original)(*args, **kwargs)

        monkeypatch.setattr(owner, name, spy)

    # 로그인이 읽는 에이전트 문서 · 계정 프로필 · 설치 경로 - 시험용 에이전트 하나만 있는 것처럼 보이게 한다(`test_agent_login_api.py` 와 같은 방식)
    monkeypatch.setattr(agent_login, "WINDOWS", True)
    monkeypatch.setattr(roster, "model_entry", lambda doc: None)
    monkeypatch.setattr(roster, "harness_row", lambda doc, entry, cmd: {"id": "claude"})
    monkeypatch.setattr(hostpath, "refresh_path", lambda: None)                                   # 셸 모드가 부르는 PATH 다시 읽기 - 프로세스 환경을 건드리지 않게
    watch("roster.get_agent", roster, "get_agent", lambda ident: {"id": ident, "name": "Test Agent", "runtime": "cli"} if ident == LOGIN_AGENT else None)
    watch("harness_catalog.installed_path", harness_catalog, "installed_path", lambda cmd: sys.executable)
    watch("accounts.launch_env", accounts, "launch_env")
    watch("agent_login.plan", agent_login, "plan")
    watch("agent_login.start", agent_login, "start", lambda plan, **_: fake_session(directory, LOGIN_SID, login=plan.agent_id))
    watch("term.open_session", term, "open_session", lambda *argv, **kw: fake_session(directory, "opened001"))
    for name in ("get", "list", "close", "close_all", "close_login"):
        watch(f"registry.{name}", term.registry, name)
    # 자격 층 - 토큰 · 세션 · 열쇠를 읽는 자리
    for name in ("credentials", "accepts", "session", "token"):
        watch(f"AuthStore.{name}", api_auth.AuthStore, name)
    watch("connection_keys.verify", connection_keys, "verify")
    return seen
