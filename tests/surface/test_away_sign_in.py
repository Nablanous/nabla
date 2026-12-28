"""본인의 다른 컴퓨터에서 건 로그인을 이 컴퓨터가 대신 돌린다(D883).

두 앱 · 릴레이 · 터널 · 터미널은 진짜이고 CLI 만 가짜다. 가짜 CLI 는 공식 원본과 문서가 찍는다고 적은 글을 그대로 찍는다 - codex `codex-rs/login/src/device_code_auth.rs` 의
`device_code_prompt`, copilot 문서의 `copilot login`, grok 문서의 장치 코드, claude 의 붙여 넣기 물음, 로그인을 마치면 대화 화면으로 가는 옛 `agy`. 진짜 CLI · 계정 · 네트워크는 열지 않는다: `PATH` 와 홈을 시험의 폴더로 바꾼다.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest

from _own_world import files_under, make_app, two
from backend import agent_login, audit, away_sign_ins, harness_catalog, hostpath, ingress, own_computers, roster, roster_api, storage
from backend.terminal import session as term

pytestmark = pytest.mark.no_api_auth
SECRET = "sk-NOT-A-REAL-CREDENTIAL-4c1d"
GRAY, BLUE, RESET = "\x1b[90m", "\x1b[94m", "\x1b[0m"
#: 공식 CLI 가 찍는 글 - 여기를 고치려면 위에 적은 원본을 먼저 본다
CODEX = (f"\nWelcome to Codex [v{GRAY}0.180.0{RESET}]\n{GRAY}OpenAI's command-line coding agent{RESET}\n"
         "\nFollow these steps to sign in with ChatGPT using device code authorization:\n"
         f"\n1. Open this link in your browser and sign in to your account\n   {BLUE}https://auth.openai.com/codex/device{RESET}\n"
         f"\n2. Enter this one-time code {GRAY}(expires in 15 minutes){RESET}\n   {BLUE}ABCD-12345{RESET}\n"
         f"\n{GRAY}Continue only if you started this login in Codex. If a website or another person gave you this code, cancel.{RESET}\n")
COPILOT = "To authenticate, visit https://github.com/login/device and enter code WXYZ-2468\nWaiting for authorization...\n"
GROK = ("To sign in, open this page:\n\n  https://accounts.x.ai/oauth2/device?user_code=WXYZ-2468\n\n"
        "and confirm this code in your browser:\n\n  WXYZ-2468\n\nWaiting for approval...\n")
CLAUDE = ("Opening browser to sign in…\nIf the browser didn't open, visit: https://claude.com/cai/oauth/authorize?code=true&state=synthetic\n\n"
          "Paste code here if prompted > ")
AGY = ("Open this page to sign in:\n\nhttps://accounts.google.com/o/oauth2/auth?client_id=synthetic&state=synthetic\n\nEnter the authorization code: ")
PROMPTS = {"codex": CODEX, "copilot": COPILOT, "grok": GROK, "claude": CLAUDE, "agy": AGY}

FAKE = '''
import json, os, sys, threading, time
from pathlib import Path
_t = threading.Timer(60, lambda: os._exit(9)); _t.daemon = True; _t.start()
desk, name, argv = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
with open(desk / "runs.jsonl", "a") as runs:
    runs.write(json.dumps({"name": name, "argv": argv, "pid": os.getpid(), "browser": os.environ.get("BROWSER"),
                           "no_browser": os.environ.get("NO_BROWSER"), "no_open": os.environ.get("NO_OPEN_BROWSER")}) + "\\n")
held = desk / (name + ".credential")
if name == "codex":
    held.unlink(missing_ok=True)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
print((desk / (name + ".prompt")).read_text(encoding="utf-8"), end="", flush=True)
if name == "claude":
    while input() != "good#code":
        print("That doesn't look like the full code. Paste code here if prompted > ", end="", flush=True)
elif name == "agy":
    while True:
        typed = input()
        with open(desk / "typed.jsonl", "a") as log:
            log.write(json.dumps(typed) + "\\n")
        print("> ", end="", flush=True)
else:
    while not (desk / "approved").exists():
        if (desk / "refused").exists():
            print("Error logging in with device code: device auth failed with status 403", flush=True)
            sys.exit(1)
        time.sleep(0.05)
held.write_text("CREDENTIAL")
print("Successfully logged in", flush=True)
'''.replace("CREDENTIAL", SECRET)


class Desk:
    """부탁받는 컴퓨터에 깔린 가짜 CLI 들과 그 자격 폴더."""

    def __init__(self, root) -> None:
        self.root, self.bin = root, root / "bin"
        self.bin.mkdir(parents=True)
        script = root / "fake.py"
        script.write_text(FAKE, encoding="utf-8")
        for name, prompt in PROMPTS.items():
            (root / f"{name}.prompt").write_text(prompt, encoding="utf-8")
            if os.name == "nt":
                (self.bin / f"{name}.cmd").write_text(f'@"{sys.executable}" -I "{script}" "{root}" {name} %*\n', encoding="utf-8")
            else:
                shim = self.bin / name
                shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{script}" "{root}" {name} "$@"\n', encoding="utf-8")
                shim.chmod(shim.stat().st_mode | stat.S_IXUSR)

    def install(self, *names: str, **change) -> None:
        storage.registry_dir().mkdir(parents=True, exist_ok=True)
        shutil.copy(Path(__file__).parents[2] / "registry" / harness_catalog.CATALOG_FILE, storage.registry_dir())
        for name in names:
            roster.save_agent({"id": name, "name": name.title(), "runtime": "cli", "surface": "pty", "engine": {"command": name, "args": ["{prompt}"]}, "source": "user",
                               "provenance": {"source": "harness-catalog", "made_as": "base"}, **change})

    def runs(self) -> list[dict]:
        log = self.root / "runs.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def signed_in(self, name: str) -> bool:
        return (self.root / f"{name}.credential").exists()

    def status(self, doc) -> dict:
        return {"id": doc["id"], "installed": True, "logged_in": self.signed_in(doc["id"]), "email": "pat@example.test" if self.signed_in(doc["id"]) else None,
                "path": str(self.bin), "uniqueness_verified": True}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    found = Desk(tmp_path / "desk")
    system = os.environ.get("SystemRoot", "")
    monkeypatch.setenv("PATH", os.pathsep.join([str(found.bin), *([os.path.join(system, "System32")] if system else ["/usr/bin", "/bin"])]))
    for name in ("HOME", "USERPROFILE", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "GROK_HOME", "COPILOT_HOME"):
        monkeypatch.setenv(name, str(found.root))
    monkeypatch.setattr(agent_login, "WINDOWS", True)
    monkeypatch.setattr(hostpath, "refresh_path", lambda: None)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda name: next((str(p) for p in found.bin.glob(f"{name}*")), None))
    monkeypatch.setattr(agent_login, "_login_finished", lambda login, on_finished: on_finished and on_finished())

    async def screen_status(doc, **_):
        return found.status(doc)

    monkeypatch.setattr(roster_api, "screen_status_async", screen_status)
    monkeypatch.setattr(roster_api, "fresh_status", found.status)
    yield found
    term.registry.close_all()


def attempt() -> str:
    return str(uuid.uuid4())


async def until(ask, path, *stages, seconds=20.0) -> dict:
    deadline = time.monotonic() + seconds
    while True:
        status, found = await ask("GET", path)
        assert status == 200, found
        if found["stage"] in stages:
            return found
        assert found["stage"] in ("starting", "approve", "checking") and time.monotonic() < deadline, found
        await asyncio.sleep(0.05)


@pytest.mark.parametrize("name, argv, url, code", [
    ("codex", ["login", "--device-auth"], "https://auth.openai.com/codex/device", "ABCD-12345"),
    ("grok", ["login", "--device-auth"], "https://accounts.x.ai/oauth2/device?user_code=WXYZ-2468", "WXYZ-2468"),
    ("copilot", ["login", "--device-code"], "https://github.com/login/device", "WXYZ-2468"),
])
async def test_a_sign_in_is_finished_from_the_other_computer(tmp_path, monkeypatch, desk, name, argv, url, code):
    async with two(tmp_path, monkeypatch) as pc:
        desk.install(name)
        status, listed = await pc.ask("GET", "/provider-accounts")
        assert (status, [row["id"] for row in listed["accounts"]]) == (200, [name])
        row = listed["accounts"][0]
        assert (row["harness"], row["account"], row["enabled"], row["sign_in"]) == (name, False, True, {"signs_out": name == "codex"})
        assert row["status"] == {"installed": True, "logged_in": False, "email": None, "uniqueness_verified": True}      # 폴더와 경로는 그 컴퓨터에 남는다

        start = {"agent_id": name, "attempt": attempt()}
        heard = [await pc.ask("POST", "/provider-sign-ins", json=start)]
        assert heard[0][0] == 200 and heard[0][1]["stage"] in ("starting", "approve")
        path = f"/provider-sign-ins/{start['attempt']}"
        found = await until(pc.ask, path, "approve")
        assert (found["url"], found["code"], found["paste"], found["agent_id"]) == (url, code, False, name)

        # 답을 잃은 화면이 같은 번호로 되물으면 하던 것을 보여 줄 뿐이다
        heard.append(await pc.ask("POST", "/provider-sign-ins", json=start))
        assert heard[1] == (200, found) and len(desk.runs()) == 1

        (desk.root / "approved").touch()
        done = await until(pc.ask, path, "signed_in")
        assert (done["url"], done["code"], done["detail"]) == (None, None, "") and desk.signed_in(name)
        heard += [(200, found), (200, done), await pc.ask("POST", "/provider-sign-ins", json=start)]
        assert heard[-1] == (200, done)                                           # 끝난 부탁이 되풀이되어도 로그인이 또 열리지 않는다
        run, = desk.runs()
        assert run["argv"] == argv and (run["browser"] or "", run["no_browser"], run["no_open"]) == ("", "1", "1")
        assert not any(s.login for s in term.registry._by_id.values())

        # 자격은 그 컴퓨터에만 있다 - 답에도, 보는 컴퓨터에도, 릴레이에도 없다
        assert SECRET not in json.dumps(heard) and "Successfully" not in json.dumps(heard) and tmp_path.name not in json.dumps(heard)
        elsewhere = files_under(tmp_path / "here", tmp_path / "here-connect", tmp_path / "relay")
        assert SECRET.encode() not in elsewhere and code.encode() not in elsewhere
        assert (await pc.ask("GET", "/provider-accounts"))[1]["accounts"][0]["status"]["logged_in"] is True

        # 그 컴퓨터의 기록에는 어느 컴퓨터에서 눌렀는지가 한 번 남고, 페이지와 코드는 남지 않는다
        assert audit.flush()
        told, = audit.read(kind="provider_sign_in", data_root=tmp_path / "there")
        assert (told["actor"], told["agent"]) == ({"type": "device", "id": "Laptop"}, name)
        assert url not in json.dumps(told) and code not in json.dumps(told)


@pytest.fixture
async def laptop(tmp_path, monkeypatch, desk):
    """부탁받는 앱 하나를 승인된 컴퓨터의 이름으로 곧바로 부른다 - 릴레이는 위와 `test_connect_own.py` 가 잰다."""
    app = make_app(tmp_path / "there", monkeypatch)
    clients, removed = [], set()

    def computer(name="Laptop", key=None):
        device = ingress.Device(key or f"{name}-key", f"dev_{name}", name, lambda: name not in removed)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=own_computers._Asked(app, device)), base_url="http://127.0.0.1")
        clients.append(client)

        async def ask(method, path, **kwargs):
            answer = await client.request(method, "/api" + path, **kwargs)
            return answer.status_code, answer.json()

        return ask

    ask = computer()
    ask.other = computer
    ask.removed = removed
    ask.app = app
    yield ask
    for client in clients:
        await client.aclose()


async def begin(ask, name) -> str:
    start = {"agent_id": name, "attempt": attempt()}
    assert (await ask("POST", "/provider-sign-ins", json=start))[0] == 200
    return f"/provider-sign-ins/{start['attempt']}"


async def test_a_code_from_the_page_is_pasted_back(laptop, desk):
    desk.install("claude")
    path = await begin(laptop, "claude")
    found = await until(laptop, path, "approve")
    assert found["url"].startswith("https://claude.com/cai/oauth/authorize?") and found["paste"] and not found["code"]
    for odd in ("", "two words", "line\nbreak", "\x1b[A", "x" * 3000, 7, None):
        assert (await laptop("POST", f"{path}/code", json={"code": odd}))[0] == 400
    # 로그인마다 한 번이다. 틀린 코드였으면 새로 시작한다
    status, said = await laptop("POST", f"{path}/code", json={"code": "bad#code"})
    assert (status, said["paste"]) == (200, False)
    deadline = time.monotonic() + 10
    while not (await laptop("GET", path))[1]["rejected"]:
        assert time.monotonic() < deadline
        await asyncio.sleep(0.05)
    assert (await laptop("POST", f"{path}/code", json={"code": "good#code"})) == (409, {"detail": "This sign-in is not waiting for a code"})
    path = await begin(laptop, "claude")
    await until(laptop, path, "approve")
    assert (await laptop("POST", f"{path}/code", json={"code": "good#code"}))[0] == 200
    await until(laptop, path, "signed_in")
    assert (await laptop("POST", f"{path}/code", json={"code": "good#code"}))[0] == 409


async def test_a_cli_that_goes_on_after_the_sign_in_is_closed_and_gets_nothing_else(laptop, desk, monkeypatch):
    """로그인을 마치면 끝나지 않고 대화 화면으로 가는 CLI 다. 그 화면에는 아무것도 칠 수 없고, 로그인된 것은 상태로 안다."""
    monkeypatch.setattr(away_sign_ins, "LOOK_EVERY", 0.3)
    desk.install("agy")
    path = await begin(laptop, "agy")
    assert (await until(laptop, path, "approve"))["paste"]
    assert (await laptop("POST", f"{path}/code", json={"code": "4/0A-synthetic"}))[0] == 200
    for text in ("!calc.exe", "/yolo"):
        assert (await laptop("POST", f"{path}/code", json={"code": text}))[0] == 409
    await asyncio.sleep(1.0)
    assert (await laptop("GET", path))[1]["stage"] == "approve"                # 그 컴퓨터가 확인하기 전에는 됐다고 하지 않는다
    (desk.root / "agy.credential").touch()
    assert (await until(laptop, path, "signed_in"))["detail"] == ""
    assert [json.loads(line) for line in (desk.root / "typed.jsonl").read_text().splitlines()] == ["4/0A-synthetic"]
    assert not [s for s in term.registry._by_id.values() if s.login]

    # 로그인된 채 다시 하는 것은 상태로 끝을 알 수 없다 - 앞의 로그인을 이번 것으로 읽지 않는다
    path = await begin(laptop, "agy")
    await until(laptop, path, "approve")
    assert (await laptop("POST", f"{path}/code", json={"code": "4/0B-synthetic"}))[0] == 200
    await asyncio.sleep(1.0)
    assert (await laptop("GET", path))[1]["stage"] == "approve"


async def test_only_the_computer_that_started_it_sees_the_page_and_the_code(laptop, desk):
    desk.install("codex")
    path = await begin(laptop, "codex")
    await until(laptop, path, "approve")
    # 이름과 id 는 그 컴퓨터가 스스로 말한 것이다 - 열쇠가 다르면 다른 컴퓨터다
    for other in (laptop.other("Tablet"), laptop.other("Laptop", key="another-key")):
        for method, tail, body in (("GET", "", None), ("DELETE", "", None), ("POST", "/code", {"code": "good#code"})):
            status, said = await other(method, path + tail, **({"json": body} if body else {}))
            assert (status, said) == (404, {"detail": "This sign-in is no longer open"})
        assert (await other("POST", "/provider-sign-ins", json={"agent_id": "codex", "attempt": path.rsplit("/", 1)[1]}))[0] == 409
    assert (await laptop("GET", path))[1]["stage"] == "approve"


async def test_the_newest_press_wins(laptop, desk):
    """한 계정의 로그인은 하나다. 다른 컴퓨터에서 다시 누르면 앞의 것이 닫힌다 - 이 컴퓨터에서 누른 것과 같다."""
    desk.install("codex")
    path, tablet = await begin(laptop, "codex"), laptop.other("Tablet")
    await until(laptop, path, "approve")
    newer = await begin(tablet, "codex")
    assert (await until(laptop, path, "ended"))["code"] is None
    assert (await until(tablet, newer, "approve"))["code"] == "ABCD-12345" and len(desk.runs()) == 2


async def test_removing_a_computer_ends_the_sign_in_it_started(laptop, desk):
    desk.install("codex", "grok")
    tablet = laptop.other("Tablet")
    mine, theirs = await begin(laptop, "grok"), await begin(tablet, "codex")
    await until(laptop, mine, "approve")
    await until(tablet, theirs, "approve")
    laptop.removed.add("Tablet")
    assert (await until(tablet, theirs, "ended"))["url"] is None
    assert [s.login for s in term.registry._by_id.values() if s.login and s.alive] == ["grok"]
    (desk.root / "approved").touch()                                            # 코드를 쥔 사람이 뒤늦게 승인해도 그 컴퓨터에 로그인되지 않는다
    await until(laptop, mine, "signed_in")
    assert not desk.signed_in("codex")


@pytest.mark.parametrize("leave", ["revoke", "off", "sign out"])
async def test_the_person_there_can_end_it_by_closing_the_door(tmp_path, monkeypatch, desk, leave):
    """그 컴퓨터 앞의 사람이 승인을 거두거나, 다른 기기를 받지 않게 끄거나, 로그아웃한다."""
    async with two(tmp_path, monkeypatch) as pc:
        desk.install("codex")
        await until(pc.ask, await begin(pc.ask, "codex"), "approve")
        await {"revoke": lambda: pc.asked.revoke_client(pc.jkt), "off": lambda: pc.asked.update_settings({"host_enabled": False}), "sign out": pc.asked.logout}[leave]()
        tasks = pc.there.state.away_sign_ins._tasks
        await asyncio.wait_for(asyncio.gather(*tasks), 5)
        assert not [s for s in term.registry._by_id.values() if s.login] and not desk.signed_in("codex")


async def test_cancelling_ends_the_cli_there(laptop, desk):
    desk.install("codex")
    path = await begin(laptop, "codex")
    await until(laptop, path, "approve")
    session, = [s for s in term.registry._by_id.values() if s.login == "codex"]
    status, found = await laptop("DELETE", path)
    assert (status, found["stage"], found["url"], found["code"]) == (200, "ended", None, None)
    assert not term.registry._by_id.get(session.id) and not session.alive and not desk.signed_in("codex")
    await asyncio.sleep(0.4)
    assert (await laptop("GET", path))[1]["stage"] == "ended"


async def test_what_cannot_be_done_from_here_says_so_in_one_line(laptop, desk, monkeypatch):
    desk.install("codex")
    desk.install("devin")
    desk.install("grok", enabled=False)

    async def ends(name):
        found = await until(laptop, await begin(laptop, name), "failed", "ended", "signed_in", "unconfirmed", "duplicate")
        return found["stage"], found["detail"]

    rows = {row["id"]: row for row in (await laptop("GET", "/provider-accounts"))[1]["accounts"]}
    assert rows["devin"]["sign_in"] is None and rows["grok"]["enabled"] is False
    assert await ends("devin") == ("failed", "Sign in to this one on that computer")
    assert await ends("grok") == ("failed", "Turn this on on that computer first")
    assert await ends("nobody") == ("failed", "This account changed during the sign-in")
    assert not desk.runs()
    # 승인이 거절되면 그 CLI 의 말은 옮기지 않고 실패라고만 한다
    (desk.root / "refused").touch()
    assert await ends("codex") == ("failed", "")
    (desk.root / "refused").unlink()
    # 승인 페이지를 찾지 못하면 기다리게 두지 않는다
    monkeypatch.setattr(away_sign_ins, "PAGE_WAIT", 1.0)
    (desk.root / "codex.prompt").write_text("Something this app does not know yet\n", encoding="utf-8")
    assert await ends("codex") == ("failed", "Sign in on that computer instead")
    for path in desk.bin.glob("codex*"):
        path.unlink()
    assert await ends("codex") == ("failed", "Install this agent's official CLI before signing in")
    # 우리가 지은 까닭이 아니면 옮기지 않는다
    monkeypatch.setattr(away_sign_ins.agent_login, "plan", lambda *_args, **_options: json.loads("C:/Users/someone/.codex"))
    assert await ends("codex") == ("failed", "Could not start the sign-in on that computer")


async def test_signed_in_is_said_only_after_that_computer_checked(laptop, desk, monkeypatch):
    desk.install("codex")
    (desk.root / "approved").touch()
    monkeypatch.setattr(away_sign_ins, "CONFIRM_FOR", 0.5)
    answers = {"logged_in": False}
    monkeypatch.setattr(roster_api, "fresh_status", lambda doc: dict(answers))
    assert (await until(laptop, await begin(laptop, "codex"), "unconfirmed", "signed_in"))["stage"] == "unconfirmed"
    answers.update(logged_in=True, uniqueness_verified=False)
    assert (await until(laptop, await begin(laptop, "codex"), "unconfirmed", "signed_in"))["stage"] == "unconfirmed"
    answers.update(duplicate_of="codex-2")
    assert (await until(laptop, await begin(laptop, "codex"), "duplicate", "signed_in"))["stage"] == "duplicate"


async def test_a_sign_in_nobody_is_looking_at_ends_by_itself(laptop, desk, monkeypatch):
    desk.install("codex")
    path = await begin(laptop, "codex")
    await until(laptop, path, "approve")
    session, = [s for s in term.registry._by_id.values() if s.login == "codex"]
    now = time.time()
    assert term.registry.reap_login(now=now + term.LOGIN_DETACH_TTL + 20) == 0        # 1분에 한 번 묻는 뒤쪽 탭도 보고 있는 것이다
    session.detached_at = now - away_sign_ins.DETACH_TTL - 5                           # 오래 묻지 않았어도 다시 물으면 보고 있는 것이다
    assert (await laptop("GET", path))[1]["stage"] == "approve"
    assert term.registry.reap_login(now=now) == 0 and session.alive
    assert term.registry.reap_login(now=time.time() + away_sign_ins.DETACH_TTL + 5) == 1
    assert (await until(laptop, path, "ended"))["url"] is None


async def test_a_sign_in_started_at_that_computer_takes_over(laptop, desk):
    desk.install("codex")
    path = await begin(laptop, "codex")
    await until(laptop, path, "approve")
    here = agent_login.start(agent_login.plan(roster.get_agent("codex")), loop=asyncio.get_running_loop())
    try:
        assert (await until(laptop, path, "ended"))["stage"] == "ended"
        assert here.alive and here.login_detach_ttl == term.LOGIN_DETACH_TTL
    finally:
        term.registry.close(here.id)


async def test_starts_are_limited_and_odd_requests_are_refused(laptop, desk, monkeypatch):
    desk.install("codex", "copilot", "grok", "claude")
    for body in ({}, {"agent_id": "codex"}, {"agent_id": "codex", "attempt": "short"}, {"agent_id": 3, "attempt": attempt()},
                 {"agent_id": "codex", "attempt": attempt(), "argv": ["calc"]}, {"agent_id": "codex", "attempt": "../" * 8}):
        assert (await laptop("POST", "/provider-sign-ins", json=body))[0] == 400
    assert (await laptop("GET", f"/provider-sign-ins/{attempt()}"))[0] == 404 and not desk.runs()
    paths = [await begin(laptop, name) for name in ("codex", "copilot", "grok", "claude")]
    status, said = await laptop("POST", "/provider-sign-ins", json={"agent_id": "codex", "attempt": attempt()})
    assert (status, said["detail"]) == (429, "Finish the other sign-ins on that computer first")
    await laptop("DELETE", paths[0])
    await begin(laptop, "codex")
    # 끝난 것은 얼마 동안만 기억한다
    monkeypatch.setattr(away_sign_ins, "KEEP", 3)
    for path in paths[1:]:
        await laptop("DELETE", path)
    await begin(laptop, "copilot")
    assert len(laptop.app.state.away_sign_ins._attempts) <= 3


async def test_leaving_before_the_cli_opened_opens_nothing_for_long(laptop, desk, monkeypatch):
    """띄우는 사이에 그만두면 막 뜬 CLI 도 함께 끝난다."""
    desk.install("codex")
    release, real = asyncio.Event(), away_sign_ins.SignIns._open

    async def late(found):
        await release.wait()
        return await real(found)

    monkeypatch.setattr(away_sign_ins.SignIns, "_open", staticmethod(late))
    path = await begin(laptop, "codex")
    assert (await laptop("DELETE", path))[1]["stage"] == "ended"
    release.set()
    desk_ = laptop.app.state.away_sign_ins
    await asyncio.gather(*desk_._tasks)
    assert (await laptop("GET", path))[1]["stage"] == "ended" and not [s for s in term.registry._by_id.values() if s.login]
