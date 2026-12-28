"""로그인 카드의 순수 판정 - `frontend/src/lib/signInCard.js` 를 node 로 불러 잰다(D640).

카드는 서버가 화면에서 찾은 승인 페이지(`auth_prompt`)를 단추로 연다. 서버가 이미 허용 목록으로 거른 주소만 오지만 카드가 세션 정보의 같은 목록에 한 번 더 댄다 -
그 규칙(https · 443 · 정확한 호스트 · 정확한 경로, 사용자 정보 · 조각 · 제어 문자 거절)과, 지금 단계 · 터미널을 펴 둘 단계 · 받은 재료를 합치는 규칙을 표로 잠근다.
"로그인됐다" 는 실제 상태 조회나 0 으로 끝난 것으로만 말한다 - 주소를 받은 것만으로는 말하지 않는다.
본인의 다른 컴퓨터에 하는 로그인(D883)의 단계 · 글 · 승인 페이지도 같은 표로 잰다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

CARD = REPO_ROOT / "frontend" / "src" / "lib" / "signInCard.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [mod_path, calls_path] = process.argv.slice(2)
const mod = await import(pathToFileURL(mod_path).href)
const calls = JSON.parse(readFileSync(calls_path, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => mod[fn](...args) ?? null)))
"""

PAGES = [["claude.com", "/cai/oauth/authorize"], ["claude.ai", "/oauth/authorize"]]
PAGE = "https://claude.com/cai/oauth/authorize?code=true&client_id=SYNTHETIC&state=SYNTHETIC-STATE"


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _js(tmp_path, *calls):
    node = _node()
    runner = tmp_path / "runner.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(CARD), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_the_module_stays_free_of_react_and_network():
    src = CARD.read_text(encoding="utf-8")
    assert "from 'react'" not in src and "fetch(" not in src and "window.open" not in src


ALLOWED = [PAGE, "https://claude.ai/oauth/authorize?state=x", PAGE.replace("claude.com/", "claude.com:443/"),
           PAGE.replace("https://claude.com", "https://CLAUDE.com")]
REFUSED = [
    PAGE.replace("https://", "http://"),
    PAGE.replace("claude.com", "claude.com.evil.example"),
    PAGE.replace("claude.com", "evilclaude.com"),
    PAGE.replace("claude.com", "login.claude.com"),
    PAGE.replace("claude.com", "claude.com:8443"),
    PAGE.replace("https://", "https://user:pw@"),
    PAGE.replace("https://", "https://claude.com@"),
    "https://claude.com/cai/oauth/authorize/../../logout",
    "https://claude.com/docs?state=x",
    PAGE + "#frag",
    PAGE.replace("state=", "st ate="),
    PAGE.replace("state=", "st\\ate="),
    PAGE.replace("state=", "st\u0007ate="),
    "javascript:alert(1)//https://claude.com/cai/oauth/authorize",
    "data:text/html,https://claude.com/cai/oauth/authorize",
    "https://claude.com/cai/oauth/authorize?x=" + "a" * 5000,
    # URL 파서가 풀어 읽어 목록 안으로 들이던 꼴(1차 교차 검토) - 글자로 재면 목록 밖이다
    PAGE.replace("claude.com", "claude%2Ecom"),
    "https://claude.com/cai/x/../oauth/authorize",
    "https://claude.com/cai/./oauth/authorize",
    PAGE.replace("claude.com", "claude.com:"),
    "https://ｃlaude.com/cai/oauth/authorize",
    PAGE.replace("state=", "stéate="),
    PAGE + "#",
    "", None, 42,
]


def test_only_pages_on_the_sessions_list_can_be_opened(tmp_path):
    got = _js(tmp_path, *[("allowedPage", [url, PAGES]) for url in ALLOWED + REFUSED],
              ("allowedPage", [PAGE, []]), ("allowedPage", [PAGE, None]), ("allowedPage", [PAGE, [["claude.com", "/other"]]]))
    assert got[:len(ALLOWED)] == ALLOWED
    assert got[len(ALLOWED):] == [None] * (len(REFUSED) + 3)


def test_the_card_kind_comes_from_the_session_and_old_servers_show_the_terminal(tmp_path):
    got = _js(tmp_path, ("signInKind", [{"sign_in": {"kind": "page"}}]), ("signInKind", [{"sign_in": {"kind": "menu"}}]),
              ("signInKind", [{"sign_in": {"kind": "terminal"}}]), ("signInKind", [{"sign_in": {"kind": "weird"}}]),
              ("signInKind", [{}]), ("signInKind", [None]))
    assert got == ["page", "menu", "terminal", "terminal", "terminal", "terminal"]


PROMPT = {"url": PAGE, "code": None, "paste": False, "rejected": False}
STAGES = [
    ({"state": "starting", "kind": "page"}, "starting"),
    ({"state": "live", "kind": "page"}, "waiting"),
    ({"state": "live", "kind": "page", "prompt": PROMPT}, "approve"),
    ({"state": "reconnecting", "kind": "page", "prompt": PROMPT}, "approve"),
    ({"state": "live", "kind": "menu"}, "menu"),
    ({"state": "live", "kind": "terminal"}, "terminal"),
    ({"state": "exited", "kind": "page", "prompt": PROMPT, "exitCode": 0}, "checking-sign-in"),
    ({"state": "exited", "exitCode": 0, "timedOut": True}, "check-sign-in"),
    ({"state": "exited", "exitCode": 0, "signedIn": True}, "signed-in"),
    ({"state": "exited", "kind": "page", "prompt": PROMPT, "exitCode": 1}, "failed"),
    ({"state": "exited", "kind": "page", "exitCode": None}, "failed"),
    ({"state": "error", "kind": "page"}, "error"),
    ({"state": "disconnected", "kind": "page", "prompt": PROMPT}, "disconnected"),
    ({"state": "live", "kind": "page", "prompt": PROMPT, "signedIn": True}, "signed-in"),
    # 주소를 받은 것만으로는 로그인됐다고 말하지 않는다 - 살아 있는 동안은 승인 단계다
    ({"state": "live", "kind": "page", "prompt": {**PROMPT, "paste": True}}, "approve"),
    # 코드를 보낸 뒤에도 끝나지 않는 CLI 가 있다
    ({"state": "live", "kind": "page", "prompt": PROMPT, "codeSent": True}, "checking-sign-in"),
    ({"state": "live", "kind": "page", "prompt": PROMPT, "codeSent": True, "timedOut": True}, "check-sign-in"),
    ({"state": "live", "kind": "page", "prompt": {**PROMPT, "rejected": True}, "codeSent": True}, "failed"),
    ({"state": "live", "kind": "page", "prompt": {**PROMPT, "rejected": True}, "codeSent": True, "signedIn": True}, "signed-in"),
]


def test_the_stage_follows_the_session_and_only_a_real_check_says_signed_in(tmp_path):
    got = _js(tmp_path, *[("cardStage", [inp]) for inp, _ in STAGES])
    assert got == [want for _, want in STAGES]
    opened = _js(tmp_path, *[("detailsOpenByDefault", [stage]) for stage in
                             ("starting", "waiting", "approve", "menu", "terminal", "signed-in", "failed", "error", "disconnected")])
    # D699 1 - 터미널은 어느 단계에서도 처음부터 펴지 않는다(사람이 Show terminal output 을 누른다). 답해야 하는 단계는 그 단추가 주 동작이다
    assert opened == [False] * 9
    needs = _js(tmp_path, *[("needsTerminal", [stage]) for stage in
                            ("starting", "waiting", "approve", "menu", "terminal", "signed-in", "failed", "error", "disconnected")])
    assert needs == [False, False, False, True, True, False, False, False, False]


def test_each_stage_has_one_line_that_names_the_agent_or_the_page_host(tmp_path):
    stages = ["starting", "waiting", "approve", "menu", "terminal", "signed-in", "checking-sign-in", "check-sign-in", "failed", "error", "disconnected"]
    got = _js(tmp_path, *[("stageCopy", [s, {"name": "Codex", "host": "auth.openai.com", "exitCode": 3}]) for s in stages])
    copy = dict(zip(stages, got))
    assert all(c["title"] for c in got)
    assert copy["approve"]["title"] == "Approve the sign-in in your browser" and copy["approve"]["detail"] == "auth.openai.com"
    assert copy["waiting"]["title"] == "Waiting for browser sign-in…"
    assert "Codex" in copy["starting"]["title"] and "Codex" in copy["menu"]["detail"]
    assert copy["menu"]["title"] == copy["terminal"]["title"] == "Answer a question in the terminal"
    assert copy["checking-sign-in"]["title"] == "Checking sign-in…"
    assert copy["check-sign-in"]["title"] == "Couldn't confirm sign-in"
    # 종료 코드 · 서버의 끝 표지는 글에 없다(D736) - 끝나지 않았다는 사람의 말 한 줄이다
    assert copy["failed"]["title"] == "Sign-in didn't finish" and copy["failed"]["detail"] == "The sign-in stopped before it finished."
    coded, pasted, failed_note, refused, bad_code = _js(
        tmp_path, ("stageCopy", ["approve", {"code": True}]), ("stageCopy", ["approve", {"paste": True}]),
        ("stageCopy", ["failed", {"exitNote": "exited 1"}]), ("stageCopy", ["error", {"reason": "No CLI"}]),
        ("stageCopy", ["failed", {"exitNote": "exited 1", "codeSent": True}]))
    assert coded["title"] == "Enter this code in your browser" and pasted["title"] == "Paste the code from the sign-in page"
    assert failed_note["detail"] == "The sign-in stopped before it finished." and refused["title"] == "Couldn't start the sign-in - No CLI"
    assert bad_code == {"title": "That code didn't work", "detail": "Try again to get a new one."}
    assert "–" not in json.dumps(got, ensure_ascii=False)                     # en-dash 금지
    assert all("state=" not in json.dumps(c) for c in got)                          # 질의 문자열은 글에 싣지 않는다


# ── 본인의 다른 컴퓨터에 하는 로그인(D883) ─────────────────────────────────────────────────────────────────
# 그 컴퓨터가 말한 `stage` 를 이 PC 의 카드와 같은 단계로 읽는다. 됐다는 말은 그 컴퓨터가 확인한 `signed_in` 하나뿐이고, 모르는 말은 아직 시작 전이다.
AWAY_STAGES = [
    ({}, "starting"),
    ({"stage": "starting"}, "starting"),
    ({"stage": "approve", "prompt": PROMPT}, "approve"),
    ({"stage": "approve"}, "new-page"),                                                  # 이 앱의 표에 없는 페이지다 - 열 수 있다고 말하지 않는다
    ({"stage": "approve", "prompt": PROMPT, "codeSent": True}, "checking-sign-in"),
    ({"stage": "approve", "prompt": PROMPT, "codeSent": True, "timedOut": True}, "check-sign-in"),
    ({"stage": "approve", "prompt": {**PROMPT, "rejected": True}, "codeSent": True}, "failed"),
    ({"stage": "checking", "prompt": PROMPT}, "checking-sign-in"),
    ({"stage": "signed_in"}, "signed-in"),
    ({"stage": "duplicate"}, "duplicate"),
    ({"stage": "failed"}, "failed"),
    ({"stage": "unconfirmed"}, "check-sign-in"),
    ({"stage": "ended"}, "ended"),
    ({"stage": "approve", "prompt": PROMPT, "lost": True}, "disconnected"),
    ({"stage": "starting", "lost": True}, "disconnected"),
    ({"stage": "signed_in", "lost": True}, "signed-in"),                                 # 끝난 것은 연결이 끊겨도 끝난 것이다
    ({"stage": "signed-in"}, "starting"), ({"stage": "newer"}, "starting"), ({"stage": "constructor"}, "starting"), ({"stage": None}, "starting"),
]


def test_a_sign_in_on_another_computer_is_done_only_when_that_computer_says_so(tmp_path):
    assert _js(tmp_path, *[("awayStage", [inp]) for inp, _ in AWAY_STAGES]) == [want for _, want in AWAY_STAGES]


def test_a_sign_in_on_another_computer_names_it_at_every_step_before_it_ends(tmp_path):
    there = {"name": "ChatGPT", "computer": "Laptop"}
    asks = [("starting", {}), ("approve", {"code": True}), ("approve", {"paste": True, "host": "claude.com"}), ("approve", {"host": "claude.com"}), ("signed-in", {}),
            ("disconnected", {}), ("ended", {}), ("new-page", {})]
    got = _js(tmp_path, *[("stageCopy", [stage, {**there, **more}]) for stage, more in asks])
    assert all("Laptop" in copy["title"] + copy["detail"] for copy in got), got
    assert got[0]["title"] == "Starting the sign-in to ChatGPT on Laptop…" and got[1] == {"title": "Enter this code in your browser", "detail": "Signs in to ChatGPT on Laptop"}
    # 그 컴퓨터의 까닭은 다른 컴퓨터의 카드에만 선다 - 이 PC 의 카드는 종료 코드를 옮기지 않는다(D736)
    away, bare, here = _js(tmp_path, ("stageCopy", ["failed", {**there, "reason": "Sign in on that computer instead"}]), ("stageCopy", ["failed", there]),
                           ("stageCopy", ["failed", {"name": "ChatGPT", "reason": "exited with code 1"}]))
    assert away == {"title": "Sign-in didn't finish", "detail": "Sign in on that computer instead"}
    assert bare == here == {"title": "Sign-in didn't finish", "detail": "The sign-in stopped before it finished."}


def test_the_page_beside_the_button_never_shows_what_the_address_carries(tmp_path):
    got = _js(tmp_path, *[("pageText", [url]) for url in ("https://auth.openai.com/codex/device", "HTTPS://github.com/login/device", PAGE, "https://claude.com/cai/oauth/authorize?", "", None)])
    assert got == ["auth.openai.com/codex/device", "github.com/login/device", "claude.com", "claude.com", "", ""]


def test_a_code_has_four_or_five_letters_after_the_dash(tmp_path):
    codes = ("CODE-1234", "CODE-12345", "CODE-123456", "CODE-123", "COD-1234", "code-1234", "CODE-1234 x", "CODE 1234", 12345678)
    got = _js(tmp_path, *[("mergePrompt", [None, {"url": PAGE, "code": code}, PAGES]) for code in codes])
    assert [entry["code"] for entry in got] == ["CODE-1234", "CODE-12345"] + [None] * 7


def test_received_prompts_merge_but_the_first_page_and_the_lists_rules_win(tmp_path):
    other = "https://claude.ai/oauth/authorize?state=other"
    got = _js(tmp_path,
              ("mergePrompt", [None, {"url": PAGE, "code": None, "paste": False}, PAGES]),
              ("mergePrompt", [PROMPT, {"url": PAGE, "code": None, "paste": True}, PAGES]),
              ("mergePrompt", [PROMPT, {"url": other, "code": "ABCD-1234", "paste": False}, PAGES]),
              ("mergePrompt", [None, {"url": PAGE.replace("claude.com", "claude.com.evil.example")}, PAGES]),
              ("mergePrompt", [None, {"url": PAGE}, []]),
              ("mergePrompt", [PROMPT, {"url": PAGE, "code": "not a code"}, PAGES]),
              ("mergePrompt", [{**PROMPT, "paste": True}, {"url": PAGE, "paste": False}, PAGES]),
              ("pageHost", [PAGE]), ("pageHost", ["not a url"]),
              ("mergePrompt", [PROMPT, {"url": PAGE, "paste": True, "rejected": True}, PAGES]))
    assert got[0] == PROMPT
    assert got[1] == {**PROMPT, "paste": True}
    assert got[2] == {**PROMPT, "code": "ABCD-1234"}                              # 뒤의 다른 주소는 앞의 주소를 바꾸지 못한다
    assert got[3] is None and got[4] is None                                      # 목록 밖 · 목록 없음은 버린다
    assert got[5] == PROMPT                                                       # 꼴이 아닌 코드는 싣지 않는다
    assert got[6]["paste"] is True                                                # 붙여넣기 물음은 한 번 서면 남는다
    assert got[7:] == ["claude.com", "", {**PROMPT, "paste": True, "rejected": True}]


# ── "로그인됐다" 의 근거(1차 교차 검토) ─────────────────────────────────────────────────────────────────────
# `read` 는 지금 보이는 상태 한 줄이 어느 요청의 답인지(`useAgentStatus.statusRead` - {seq, fresh, loggedIn}), `mark` 는 이 시도의 세션이 만들어진 순간까지 나간 요청의 번호다.
CONFIRMS = [
    ({"seq": 5, "fresh": True, "loggedIn": True}, 4, True),
    ({"seq": 4, "fresh": True, "loggedIn": True}, 4, False),      # 시도가 시작될 때 이미 나가 있던 요청 - 늦게 와도 근거가 아니다
    ({"seq": 3, "fresh": True, "loggedIn": True}, 4, False),
    ({"seq": 9, "fresh": False, "loggedIn": True}, 4, False),     # 서버 fresh 가 아닌 읽기(60초 폴링 · 포커스 · 캐시)
    ({"seq": 9, "fresh": True, "loggedIn": False}, 4, False),
    ({"seq": 9, "fresh": True}, 4, False),
    (None, 4, False),                                             # 어느 요청의 답인지 모른다(실패 · 부모가 넘긴 날 값)
    ({"seq": 9, "fresh": True, "loggedIn": True}, None, False),   # 시도가 아직 시작되지 않았다
    ({"seq": "9", "fresh": True, "loggedIn": True}, 4, False),
    ({"seq": 9, "fresh": "true", "loggedIn": True}, 4, False),
]


def test_only_a_fresh_read_sent_after_the_attempt_started_confirms_the_sign_in(tmp_path):
    got = _js(tmp_path, *[("confirmsSignIn", [read, mark]) for read, mark, _ in CONFIRMS])
    assert got == [want for _, _, want in CONFIRMS]


# ── 받아들인 확인을 붙잡는다(2차 교차 검토) ─────────────────────────────────────────────────────────────────────
# `signInLatch(held, read, mark, attempt)` - 받아들인 뒤 닫기를 기다리는 사이에 온 보통 읽기(브라우저에서 돌아온 포커스 다시 읽기)가 닫기를 취소하던 자리다.
def _read(seq, fresh, logged_in):
    return {"seq": seq, "fresh": fresh, "loggedIn": logged_in is True, "loggedOut": logged_in is False}


HELD = {"seq": 5, "attempt": 0}
LATCH = [
    (None, _read(5, True, True), 4, 0, HELD),                       # 시도 뒤의 fresh 답 - 붙잡는다
    (None, _read(4, True, True), 4, 0, None),                       # 처음 받아들이는 규칙은 그대로(시도 전에 나간 요청)
    (None, _read(9, False, True), 4, 0, None),                      # fresh 가 아닌 읽기로는 붙잡지 않는다
    (HELD, _read(9, False, True), 4, 0, HELD),                      # 검토자의 장면 - 닫기를 기다리는 사이의 포커스 다시 읽기(fresh 아님)는 풀지 않는다
    (HELD, _read(9, False, False), 4, 0, HELD),                     # fresh 가 아닌 "로그인 안 됨" 도 풀지 않는다(낡은 캐시일 수 있다)
    (HELD, _read(3, True, False), 4, 0, HELD),                      # 붙잡은 답보다 먼저 보낸 fresh "로그인 안 됨" 도 풀지 않는다
    (HELD, _read(5, True, False), 4, 0, HELD),
    (HELD, {**_read(9, True, None), "unverified": True}, 4, 0, None),
    (HELD, {**_read(9, True, True), "duplicate": True}, 4, 0, None),
    (HELD, {**_read(9, False, None), "unverified": True}, 4, 0, HELD),
    (HELD, _read(9, True, None), 4, 0, HELD),                       # 모름(null)은 풀지 않는다
    (HELD, None, 4, 0, HELD),                                       # 어느 요청의 답인지 모른다
    (HELD, _read(9, True, False), 4, 0, None),                      # 붙잡은 뒤에 보낸 fresh 가 "로그인 안 됨" - 푼다(로그아웃된 계정을 Signed in 으로 닫지 않는다)
    (HELD, _read(9, True, True), 4, 0, HELD),                       # 이미 붙잡았다 - 새 답으로 바꿔 붙잡지 않는다
    (HELD, _read(5, True, True), 7, 1, None),                       # Try again(새 시도) - 앞 시도의 붙잡음은 없고, 그 답은 새 시도의 경계 전이다
    (HELD, _read(9, True, True), 7, 1, {"seq": 9, "attempt": 1}),   # 새 시도는 자기 경계 뒤의 fresh 답으로만 붙잡는다
]


def test_an_accepted_sign_in_holds_until_a_newer_fresh_read_says_signed_out(tmp_path):
    got = _js(tmp_path, *[("signInLatch", [held, read, mark, attempt]) for held, read, mark, attempt, _ in LATCH])
    assert got == [want for *_, want in LATCH]


# ── 서버 · 화면 · 데스크톱 셸이 한 입력 표에서 같은 답을 낸다(1차 교차 검토) ───────────────────────────────────────
# 같은 규칙(`https://<호스트>[:443]<경로>[?<질의>]` 를 글자로 잰다)이 세 곳에 있다: 서버 `agent_login.page_on_list`(벤더 표 `agent_installers.LOGIN_FLOWS` · `AWAY_LOGINS`),
# 화면 `signInCard.allowedPage`(세션 정보가 실어 준 그 벤더의 표, 다른 컴퓨터의 로그인은 화면이 쥔 사본 `AWAY_PAGES`), 데스크톱 셸 `desktop/src/agent-signin.js` 의
# `signInPage`(셸은 asar 안에서 백엔드 파일을 읽지 않아 모든 벤더의 표를 사본으로 쥔다). 표의 사본과 셋의 답을 여기서 맞춘다 - 어느 한 곳이 느슨해지거나 사본이 낡으면 빨개진다.
SHELL = REPO_ROOT / "desktop" / "src" / "agent-signin.js"
TAURI_SHELL = REPO_ROOT / "desktop-tauri" / "src-tauri" / "src" / "security.rs"
CODEX = "https://auth.openai.com/oauth/authorize?response_type=code&client_id=SYNTHETIC&state=SYNTHETIC-STATE"
CODEX_DEVICE = "https://auth.openai.com/codex/device"
KIMI = "https://www.kimi.ai/code/authorize_device?user_code=WXYZ-2468"
AGY = "https://accounts.google.com/o/oauth2/auth?client_id=SYNTHETIC&state=SYNTHETIC-STATE"
PARITY = [
    *ALLOWED, CODEX, CODEX_DEVICE, KIMI, AGY, AGY.replace("accounts.google.com", "accounts.google.com.evil.example"), "https://www.kimi.com/code/authorize_device", "https://github.com/login/device",
    "HTTPS://Claude.COM/cai/oauth/authorize?x=1", "https://claude.com/cai/oauth/authorize", "https://claude.com/cai/oauth/authorize?",
    CODEX.replace("auth.openai.com", "auth.openai.com:443"),
    *REFUSED,
    PAGE.replace("claude.com", "claude.com:0443"), PAGE.replace("claude.com", "claude.com."), "https://claude.com/CAI/oauth/authorize",
    "https://claude.com/cai/oauth/authorize/", "https://claude.com?/cai/oauth/authorize", "https:\\claude.com/cai/oauth/authorize",
    "https:/claude.com/cai/oauth/authorize", "https://claude.com/cai/oauth/authorize;x", "https://claude.com/cai%2Foauth/authorize",
    "https://[::1]/cai/oauth/authorize", "https://127.0.0.1/cai/oauth/authorize", PAGE.replace("state=", "st\tate="),
    PAGE.replace("state=", "st\nate="), PAGE.replace("state=", "st\u007fate="), CODEX.replace("auth.openai.com", "auth.openai.com.evil.example"),
    CODEX + "#x", KIMI.replace("www.kimi.ai", "kimi.ai"), [PAGE], {"url": PAGE},
    CODEX_DEVICE.replace("auth.openai.com", "auth.openai.com.evil.example"), CODEX_DEVICE + "/x", CODEX_DEVICE.replace("auth.", ""), CODEX_DEVICE.replace("https", "http"),
]

PARITY_RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
const [card_path, shell_path, data_path] = process.argv.slice(2)
const card = await import(pathToFileURL(card_path).href)
const shell = createRequire(import.meta.url)(shell_path)
const { urls, vendors } = JSON.parse(readFileSync(data_path, 'utf8'))
const each = (fn) => urls.map((u) => Object.fromEntries(Object.entries(vendors).map(([v, pages]) => [v, fn(u, pages)])))
process.stdout.write(JSON.stringify({
  pages: shell.SIGN_IN_PAGES,
  away: card.AWAY_PAGES,
  card: each(card.allowedPage),
  shell: each(shell.signInPage),
  shellAny: urls.map((u) => shell.signInPage(u)),
}))
"""


def test_the_server_the_card_and_the_desktop_shell_answer_one_table_alike(tmp_path):
    from backend import agent_login
    from backend.agent_installers import AWAY_LOGINS, LOGIN_FLOWS

    node = _node()
    vendors = {vendor: [list(page) for page in flow.get("pages") or ()] for vendor, flow in LOGIN_FLOWS.items() if flow.get("pages")}
    away = {vendor: [list(page) for page in flow["pages"]] for vendor, (_argv, flow) in AWAY_LOGINS.items()}
    vendors |= {f"away:{vendor}": pages for vendor, pages in away.items()}
    runner = tmp_path / "parity.mjs"
    runner.write_text(PARITY_RUNNER, encoding="utf-8")
    data = tmp_path / "parity.json"
    data.write_text(json.dumps({"urls": PARITY, "vendors": vendors}, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(CARD), str(SHELL), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout)
    assert out["away"] == away                                                     # 다른 컴퓨터의 로그인 - 화면의 사본이 서버의 표다
    server = [{vendor: agent_login.page_on_list(url, pages) for vendor, pages in vendors.items()} for url in PARITY]
    for i, url in enumerate(PARITY):
        assert out["card"][i] == server[i], ("card", url)
        assert out["shell"][i] == server[i], ("shell", url)
        assert out["shellAny"][i] == next((hit for hit in server[i].values() if hit), None), ("shell, every vendor", url)
    # 셸의 사본은 서버 표의 모든 벤더 페이지와 같다(빠진 것도 더한 것도 없다)
    union = {tuple(page) for pages in vendors.values() for page in pages}
    assert {tuple(page) for page in out["pages"]} == union and len(out["pages"]) == len(union)
    tauri = TAURI_SHELL.read_text(encoding="utf-8").split("SIGN_IN_PAGES: ", 1)[1].split("];", 1)[0]
    assert sorted(re.findall(r'\("([^"]+)", "([^"]+)"\)', tauri)) == sorted(union)
    # 표가 헛돌지 않게 - 받는 꼴과 거절하는 꼴이 다 있다
    taken = sum(1 for row in server if any(row.values()))
    assert taken >= 10 and len(PARITY) - taken >= 30, taken


def test_duplicate_sign_in_is_never_confirmed_as_signed_in_and_has_plain_copy(tmp_path):
    got = _js(
        tmp_path,
        ("confirmsSignIn", [{"seq": 10, "fresh": True, "loggedIn": True, "duplicate": True}, 5]),
        ("confirmsSignIn", [{"seq": 10, "fresh": True, "loggedIn": True, "duplicate": False}, 5]),
        ("confirmsSignIn", [{"seq": 10, "fresh": True, "loggedIn": True, "duplicate": False, "unverified": True}, 5]),
        ("signInLatch", [None, {"seq": 10, "fresh": True, "loggedIn": True, "duplicate": False, "unverified": True}, 5, 1]),
        ("confirmsDuplicateSignIn", [{"seq": 10, "fresh": True, "loggedIn": True, "duplicate": True}, 5]),
        ("confirmsDuplicateSignIn", [{"seq": 10, "fresh": True, "loggedIn": False, "duplicate": True}, 5]),
        ("confirmsDuplicateSignIn", [{"seq": 4, "fresh": True, "loggedIn": True, "duplicate": True}, 5]),
        ("confirmsDuplicateSignIn", [{"seq": 10, "fresh": False, "loggedIn": True, "duplicate": True}, 5]),
        ("cardStage", [{"state": "live", "kind": "page", "signedIn": False, "duplicate": True}]),
        ("stageCopy", ["duplicate", {}]),
    )
    assert got[0] is False
    assert got[1] is True
    assert got[2] is False
    assert got[3] is None
    assert got[4] is True
    assert got[5] is True
    assert got[6] is False
    assert got[7] is False
    assert got[8] == "duplicate"
    assert got[9] == {"title": "This account is already connected", "detail": "Your existing account was kept."}


def test_duplicate_receipt_preserves_partial_cleanup_and_never_claims_a_disabled_account_was_removed(tmp_path):
    existing = {"id": "claude", "name": "Claude"}
    got = _js(
        tmp_path,
        ("duplicateSignInOutcome", [{"duplicate_of": existing, "duplicate_removed": True, "cleanup_pending": True}]),
        ("duplicateSignInOutcome", [{"duplicate_of": existing, "duplicate_disabled": True, "cleanup_pending": True}]),
        ("duplicateSignInNotice", [{"removed": True, "cleanupPending": True}]),
        ("duplicateSignInNotice", [{"removed": True, "cleanupPending": False}]),
        ("duplicateSignInNotice", [{"removed": False, "disabled": True, "cleanupPending": True}]),
        ("duplicateSignInOutcome", [{"cleanup_pending": True}]),
        ("duplicateSignInOutcome", [{"duplicate_of": existing, "duplicate_disabled": True, "duplicate_removal_failed": True}]),
        ("duplicateSignInNotice", [{"removed": False, "disabled": True, "removalFailed": True}]),
        ("duplicateSignInNotice", [{"removed": False, "disabled": True, "removalFailed": True, "cleanupPending": True}]),
        ("duplicateSignInNotice", [{"removed": False, "disabled": True}]),
        ("duplicateSignInOutcome", [{"duplicate_of": existing, "duplicate_removed": False, "duplicate_removal_failed": True}]),
        ("duplicateSignInNotice", [{"removed": False, "disabled": False, "removalFailed": True}]),
    )
    assert got[0] == {"duplicateOf": existing, "removed": True, "disabled": False, "cleanupPending": True, "removalFailed": False}
    assert got[1] == {"duplicateOf": existing, "removed": False, "disabled": True, "cleanupPending": True, "removalFailed": False}
    assert got[2] == {"title": "This account is already connected.", "detail": "Account removed. Some settings could not be cleared."}
    assert got[3] == {"title": "This account is already connected.", "detail": ""}
    assert got[4] == {"title": "This account is already connected.", "detail": "Some settings could not be restored."}
    assert got[5] is None
    assert got[6] == {"duplicateOf": existing, "removed": False, "disabled": True, "cleanupPending": False, "removalFailed": True}
    assert got[7] == {"title": "This account is already connected.", "detail": "New account could not be removed."}
    assert got[8] == {"title": "This account is already connected.", "detail": "New account could not be removed. Some settings could not be restored."}
    assert got[9] == {"title": "This account is already connected.", "detail": ""}
    assert got[10] == {"duplicateOf": existing, "removed": False, "disabled": False, "cleanupPending": False, "removalFailed": True}
    assert got[11] == {"title": "This account is already connected.", "detail": "New account could not be removed."}
