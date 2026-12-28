"""카드 로그인은 앱 안 터미널 세션이다(D474). 공식 고정 argv 를 PTY 로 띄우고 Nabla 는 그 화면을 로컬 UI 에 중계한다.

이전 판(별도 호스트 콘솔 — PR #62, 7c62d879)과 같은 것: argv 는 `agent_installers.LOGIN_COMMANDS` 의 고정 표에서만 고른다. manifest 의 command·args 와
카탈로그의 사용자 오버라이드는 실행하지 않고, 셸에는 표의 리터럴만 건네며 경로·manifest 값을 끼우지 않는다. 환경은 `clean_env()` 에 검증된
계정 프로필 폴더(`_PROFILE_ENV`)만 더하고 작업 폴더 규칙(홈, 못 펴는 shim 은 System32)도 같다.

바뀐 것은 전송이다. 자식의 입출력이 새 OS 콘솔이 아니라 `backend/terminal` 의 PTY 세션이고, 그 세션은 `login` 표지로 직접 연결한 로컬 UI 에게만
보인다(`terminal/api.py` 의 `login_denied`). 자격 정책은 다음 넷이다.

1. 자격 파일을 열지 않고, 벤더가 자격을 두는 곳도 바꾸지 않는다 — 저장은 벤더 CLI 의 일이다.
2. 키 입력은 PTY 로 곧장 간다 — 파일·로그·기록 어디에도 남기지 않는다.
3. 화면 조각은 메모리의 링버퍼뿐이고 세션이 닫히면 비운다. 닫힌 세션은 읽기 스레드가 이미 예약한 콜백으로도 조각을 다시 받지 않는다
   (`TerminalSession.close` · `_emit` 이 같은 락 안에서 닫힘을 본다).
4. 서버가 WS 라이브러리의 프레임 로그를 켠 채면(`uvicorn.error` 가 DEBUG 이하) 열지 않는다 — 그 로그가 키 입력을 싣는다.

계정 자격을 쓰는 프로세스 간 잠금(agent-profiles PRD §5.5)은 아직 main 에 없다(AP2·AP4). 등록 삭제와 로그인 세션 생성은 별개의 등록 편집 잠금
(`repository_edit.transaction`)을 공유한다.

## 로그인 카드(D640)

창은 터미널보다 카드를 먼저 보인다 — 승인 페이지를 여는 단추, 장치 코드와 Copy, CLI 가 코드를 기다리면 Paste code 칸. 그 재료를 서버가 화면 조각에서
찾는다(`PromptWatcher`). 규칙은 넷이다.

1. 주소는 벤더별 허용 목록(`agent_installers.LOGIN_FLOWS` 의 `pages`)을 지난 것만 넘긴다 — https · 443 · 정확한 호스트 · 정확한 경로, 사용자 정보 · 다른 포트 ·
   `#` · 제어 문자 · 인코딩된 호스트 · 점 조각은 거절한다(`sign_in_page` · `page_on_list` - 파서 없이 글자로 잰다). CLI 가 찍는 아무 주소나 열지 않는다.
   화면과 데스크톱 셸이 같은 규칙으로 한 번 더 댄다(셸은 `desktop/src/agent-signin.js` 에 같은 표의 사본을 쥐고, 짝 시험이 표와 답을 맞춘다).
2. 처음 받은 주소가 그 세션의 주소다 — 뒤에 찍힌 다른 주소가 바꾸지 못한다. 코드 · 붙여넣기 물음은 뒤에 와도 더한다. 한 세션의 갱신은 `PROMPT_UPDATES` 번까지다.
3. 주소와 코드는 짧게 사는 승인 비밀이다 — 세션 객체의 메모리(`TerminalSession.auth_prompt`)에만 있고 WS 사건으로만 나간다. 로그 · 감사 원장 · `GET /api/terminals/{id}`
   에 싣지 않으며 세션이 닫히면 버린다.
4. 찾지 못해도 아무것도 막지 않는다 — 터미널은 그대로 돌고 카드의 Show details 가 그 화면이다(물러남).
"""
from __future__ import annotations

import asyncio
import logging
import ntpath
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

from backend import _winexec, harness_catalog, hostpath, model_catalog, opencode_cli, repository_edit, roster
from backend.agent_installers import AWAY_LOGINS, LOGIN_COMMANDS, LOGIN_FLOWS, LOGOUT_COMMANDS

if TYPE_CHECKING:
    from backend.terminal.session import TerminalSession

WINDOWS = os.name == "nt"
_PROFILE_ENV = {
    "claude": ("CLAUDE_CONFIG_DIR",), "codex": ("CODEX_HOME",),
    "kimi": ("KIMI_CODE_HOME",), "hermes": ("HERMES_HOME",),
    "opencode": ("OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME"),
}
# 환경변수를 주지 않은 기본 등록이 홈 아래에서 실제로 여는 기본 프로필 자리 - 원격 공유로 이어지는 링크를 띄우기 전에 거절한다
_DEFAULT_PROFILES = {
    "claude": (".claude", ".claude.json"),
    "codex": (".codex",),
    "kimi": (".kimi-code", ".kimi"),
    "hermes": (".hermes",),
    "opencode": (".config/opencode", ".local/share/opencode"),
}


class NotOpened(ValueError):
    """로그인을 띄우지 않은 우리 까닭. 화면은 `detail` 을 그대로 보인다(`api_errors.own_detail`)."""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True)
class LoginPlan:
    """띄우기 직전의 모양 — 시험이 argv·cwd·env 를 읽는 자리이고, 라우트가 스레드에서 계획·열기를 수행한다."""

    agent_id: str
    vendor: str
    argv: tuple[str, ...]
    cwd: Path
    env: dict[str, str]
    label: str
    # 카드가 읽는 이 로그인의 모양(`sign_in_kind`) — 비밀이 아니다(벤더 표의 사실뿐이다)
    sign_in: dict[str, Any] = field(default_factory=dict)
    # 계획과 개통 사이에 삭제 또는 다른 등록으로 바뀌면 거절할 기준 판이다.
    registration_version: str | None = None
    # 이 명령이 화면에 찍는 것(`LOGIN_FLOWS` 의 꼴). 비었으면 벤더 표의 것이다 - 다른 기기에서 시작한 로그인(D883)은 명령이 달라 찍는 것도 다르다
    flow: dict[str, Any] = field(default_factory=dict)


def sign_in_kind(vendor: str, flow: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """카드의 모양 — `page`(승인 페이지를 찾아 넘긴다) · `menu`(터미널 안의 메뉴) · `terminal`(아직 확인하지 못한 CLI — 터미널을 편다).
    `pages` 는 화면이 단추를 켜기 전에 한 번 더 대 보는 허용 목록이다(서버가 이미 거른 주소만 오지만 두 겹으로 둔다)."""
    flow = flow or LOGIN_FLOWS.get(vendor) or {}
    pages = [list(page) for page in flow.get("pages") or ()]
    kind = "page" if pages else "menu" if flow.get("menu") else "terminal"
    return {"kind": kind, "pages": pages, "code": bool(flow.get("code")), "paste": bool(flow.get("paste"))}


# 승인 페이지 주소의 상한 — 이 PC 에서 잰 주소는 465자(claude · codex)다. 더 긴 것은 받지 않는다
SIGN_IN_URL_MAX = 4096
# 주소를 찾는 화면 조각의 창(문자) — 주소가 조각 둘로 갈려 와도 잇는다. 다 찾은 뒤에는 쌓지 않는다
WATCH_CHARS = 16_384
# 한 세션이 카드에 보내는 갱신의 상한 — 주소 · 코드 · 붙여넣기 물음 · 코드 거절이 차례로 오면 많아야 넷이다
PROMPT_UPDATES = 4
# 이스케이프 시퀀스 — 커서를 옮기지 않는 것(색 SGR · `?25l` 커서 숨김 같은 DEC 모드 켜고 끄기)은 지우고 하이퍼링크는 그 대상으로, 나머지(커서 이동 · 화면 지우기 · OSC)는 줄바꿈으로
# 바꾼다. 커서를 옮긴 자리에서 주소가 끝나도 뒤 글이 주소에 붙지 않게, 그리고 ConPTY 가 한 주소를 두 프레임에 나눠 그리며 그 사이에 커서를 숨겼다 켜도 주소가 끊기지 않게
_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_QUIET = re.compile(r"\x1b\[(?:[0-9;:]*m|\?[0-9;]*[hl])")
# 하이퍼링크(OSC 8)의 대상 - 화면의 글은 CLI 가 제 폭에서 접어도 대상은 주소 전체다(agy)
_LINK = re.compile(r"\x1b\]8;[^;]*;(https://[^\x07\x1b]+)")
# 줄의 끝 - ConPTY 는 줄바꿈을 `\r\n` · `\r\r\n` 으로 찍는다(2026-11-28 이 PC 실측). 줄 길이를 재려고 하나로 접는다
_LINE_END = re.compile(r"\r+\n?")
_URL = re.compile(r"https://[^\s\x00-\x1f\x7f<>\"'`]+")
# 접힌 주소의 다음 줄로 받을 글 - RFC 3986 의 URI 글자뿐이다(`'` 는 `_URL` 처럼 뺀다). 공백 · ASCII 밖의 글자가 든 줄은 주소의 이음이 아니다
_URL_CONTINUATION = re.compile(r"[A-Za-z0-9\-._~%!$&()*+,;=:@/?#\[\]]+")
# URI 글자뿐이어도 이음이 아닌 줄의 머리 - 새 주소(스킴)와, 로그인 CLI 가 주소 다음 줄에 한 낱말로 찍는 물음 · 안내.
# 줄 끝 · 문장 부호 앞만 가린다(`-` · `_` · 글자가 이어지는 `Sign-abc` 나 `Tail` 같은 OAuth 질의 꼬리는 자르지 않는다)
_NOT_CONTINUATION = re.compile(
    r"[A-Za-z][A-Za-z0-9+.\-]*://"
    r"|^(?:Paste|Open|Opening|Press|If|Enter|Waiting|Visit|Browser|Sign|Signing|Signed|Log|Login|Logged|Logging|Done|Ready|Success|Successfully"
    r"|Starting|Connecting|Complete|Completed|Finished|Failed|Aborted|Timeout"
    r"|Authentication|Authenticated|Authorize|Authorized|Error|Warning|Copy|Copied|Continue|Use|Or|Please|Note|Hint|Code)(?=$|[.!:?>])")
_URL_TAIL = ".,;:!?)]}'\""
# 장치 코드 — `code` 낱말 뒤의 `XXXX-XXXX`(kimi: `enter code: …`, GitHub: `one-time code: …`, grok: `code in your browser:` 다음 줄). 주소 안의 `user_code=` 는 낱말 경계가 없어 걸리지 않는다
_DEVICE_CODE = re.compile(r"(?i:\bcode(?: in your browser)?\b)[^A-Za-z0-9]{1,12}([A-Z0-9]{4}-[A-Z0-9]{4})\b")
# 뒷자리가 넷이나 다섯인 코드(`"code": "long"`) — codex 는 `one-time code (expires in 15 minutes)` 다음 줄에 `XXXX-XXXXX` 를 찍는다. 다섯째 글자가 다음 조각에 올 수 있어 코드 뒤의 글자까지 본다
_LONG_DEVICE_CODE = re.compile(r"(?i:\bcode\b)(?:[ \t]*\([^()\n]{1,60}\))?[^A-Za-z0-9]{1,12}([A-Z0-9]{4}-[A-Z0-9]{4,5})(?=[^A-Za-z0-9])")


def page_on_list(url: Any, pages: Any) -> Optional[str]:
    """`https://<호스트>[:443]<경로>[?<질의>]` 가 목록의 (호스트, 경로) 한 쌍과 글자 그대로 맞으면 그 주소, 아니면 None.

    URL 파서에 맡기지 않는다 — 파서는 인코딩된 호스트(`claude%2Ecom`) · 점 조각(`/a/../b`) · 빈 포트(`host:`)를 풀어 읽어서, 글자로는 목록 밖인 주소가
    목록 안으로 읽힐 수 있다. 같은 규칙이 화면(`frontend/src/lib/signInCard.js` 의 `allowedPage`)과 데스크톱 셸(`desktop/src/agent-signin.js` 의
    `signInPage`)에 글자 그대로 있고, `tests/surface/test_sign_in_card_logic.py` 가 한 입력 표로 세 곳의 답이 같은지 잰다(D640).
    받는 글자는 인쇄되는 ASCII(공백 없음)뿐이고 역슬래시 · `#` 은 없다. 스킴(`https://`)과 호스트는 대소문자를 가리지 않고 경로는 가린다."""
    if not isinstance(pages, (list, tuple)) or not pages or not isinstance(url, str) or not url or len(url) > SIGN_IN_URL_MAX:
        return None
    if any(not 0x21 <= ord(c) <= 0x7E or c in "\\#" for c in url) or url[:8].lower() != "https://":
        return None
    rest = url[8:]
    cut = min((i for i in (rest.find("/"), rest.find("?")) if i >= 0), default=len(rest))
    authority, tail = rest[:cut].lower(), rest[cut:]
    host = authority[:-4] if authority.endswith(":443") else authority
    path = tail.split("?", 1)[0]
    for page in pages:
        if isinstance(page, (list, tuple)) and len(page) == 2 and page[0] == host and page[1] == path:
            return url
    return None


def sign_in_page(vendor: str, url: Any) -> Optional[str]:
    """그 벤더의 허용 목록(`LOGIN_FLOWS` 의 `pages`)을 지난 승인 페이지 주소면 그 주소, 아니면 None. 호스트는 정확히 같아야 한다(접미사 · 하위 도메인 없음)."""
    return page_on_list(url, (LOGIN_FLOWS.get(vendor) or {}).get("pages") or ())


def _continues(line: str) -> bool:
    """폭에서 접힌 주소의 다음 줄일 수 있는가 - URI 글자뿐이고 새 주소나 CLI 의 한 낱말 안내로 시작하지 않는다. 접힘과 진짜 줄바꿈은 화면 조각만으로
    가릴 수 없어(옛 ConPTY 는 둘 다 줄바꿈으로 그린다) 그 줄의 생김새로 잰다 - 주소가 폭에 딱 맞게 끝난 뒤 찍힌 다른 줄을 승인 주소의 꼬리로 붙이지 않게."""
    return bool(_URL_CONTINUATION.fullmatch(line)) and not _NOT_CONTINUATION.match(line)


def _plain(sequence: "re.Match[str]") -> str:
    link = _LINK.match(sequence.group(0))
    if link:
        return f"\n{link.group(1)} "
    return "" if _QUIET.fullmatch(sequence.group(0)) else "\n"


class PromptWatcher:
    """로그인 세션의 화면 조각에서 승인 페이지 · 장치 코드 · 붙여넣기 물음을 찾는다. 세션의 `_emit` 이 이벤트 루프 위에서만 부른다(한 스레드).

    `feed` 는 카드에 보낼 것이 바뀌었을 때만 새 사전 `{url, code, paste}`(코드를 거절당했으면 `rejected: True` 도)를 돌려준다. 주소가 끝까지 오지 않은 조각(공백 ·
    줄바꿈이 아직 없다)은 다음 조각을 기다린다 — 조각 경계에서 잘린 주소를 넘기지 않게. `cols` 는 세션을 연 터미널 폭이다 - 그 폭에서 접혀 줄바꿈으로 갈린 주소를
    잇는다(`_unwrapped`)."""

    def __init__(self, vendor: str, cols: Optional[int] = None, flow: Optional[dict[str, Any]] = None):
        flow = flow or LOGIN_FLOWS.get(vendor) or {}
        self.vendor = vendor
        self._cols = cols if isinstance(cols, int) and cols > 0 else None
        self._pages = flow.get("pages") or ()
        self._on = bool(self._pages)
        self._code = bool(flow.get("code"))
        self._code_shape = _LONG_DEVICE_CODE if flow.get("code") == "long" else _DEVICE_CODE
        self._paste = flow.get("paste")
        self._rejected = flow.get("rejected") or ()
        choose = flow.get("choose")
        self._choose: tuple[str, ...] = (choose,) if isinstance(choose, str) else tuple(choose or ())
        self._keys = ""
        self._tail = ""
        self._sent = 0
        self.prompt: Optional[dict[str, Any]] = None

    def set_cols(self, cols: Optional[int]) -> None:
        """터미널 폭이 바뀌면(Show terminal output 등) 접힌 주소 이음 폭도 함께 맞춘다."""
        self._cols = cols if isinstance(cols, int) and cols > 0 else None

    def _page(self, text: str) -> Optional[str]:
        for match in _URL.finditer(text):
            if match.end() >= len(text):
                break                                   # 끝까지 안 왔다 — 다음 조각을 기다린다
            url = self._unwrapped(text, match)
            if url is None:
                break                                   # 접힌 다음 줄이 아직 다 오지 않았다
            found = page_on_list(url.rstrip(_URL_TAIL), self._pages)
            if found:
                return found
        return None

    def _unwrapped(self, text: str, match: "re.Match[str]") -> Optional[str]:
        """터미널 폭에서 접혀 줄바꿈으로 갈린 주소를 잇는다. 주소가 제 줄을 폭(`cols`)까지 꽉 채우고 끝났을 때만 다음 줄을 본다 - 그 줄이 이음일 수 있고(`_continues`)
        폭을 넘지 않으면 잇고, 그 줄도 꽉 찼으면 또 다음 줄을 본다. 폭을 모르거나 줄이 덜 찼으면 찾은 그대로다(덜 찬 줄 뒤의 낱말은 주소가 아니다).
        접힌 다음 줄이 아직 끝나지 않았으면 None 이다 - 다음 조각을 기다린다."""
        url, end, cols = match.group(0), match.end(), self._cols
        if not cols or text[end] != "\n" or end - (text.rfind("\n", 0, match.start()) + 1) != cols:
            return url
        pos = end + 1
        while True:
            stop = text.find("\n", pos)
            line = text[pos:] if stop < 0 else text[pos:stop]
            if stop < 0 and (not line or _URL_CONTINUATION.fullmatch(line)):
                return None
            if not line or len(line) > cols or not _continues(line):
                return url
            url += line
            if len(line) < cols:
                return url
            pos = stop + 1

    def feed(self, chunk: str) -> Optional[dict[str, Any]]:
        if not self._on or self._sent >= PROMPT_UPDATES or not chunk:
            return None
        self._tail = (self._tail + chunk)[-WATCH_CHARS:]
        text = _LINE_END.sub("\n", _ESCAPE.sub(_plain, self._tail))
        if self._choose and any(choice in text for choice in self._choose):
            self._choose, self._keys = (), "\r"
        before = self.prompt or {}
        url = before.get("url") or self._page(text)
        if not url:
            return None
        code = before.get("code")
        if self._code and not code:
            hit = self._code_shape.search(text)
            code = hit.group(1) if hit else None
        paste = bool(before.get("paste")) or self._paste is True or bool(self._paste and self._paste.lower() in text.lower())
        found = {"url": url, "code": code, "paste": paste}
        if any(refusal in text for refusal in self._rejected):
            found["rejected"] = True
        if (not self._code or code) and (not self._paste or paste) and (not self._rejected or "rejected" in found):
            self._on, self._tail = False, ""             # 더 찾을 것이 없다 — 화면 조각을 쥐지 않는다
        if found == before:
            return None
        self.prompt = found
        self._sent += 1
        return dict(found)

    def take_keys(self) -> str:
        keys, self._keys = self._keys, ""
        return keys

    def clear(self) -> None:
        """세션이 닫혔다 — 쥔 화면 조각과 찾은 것을 버린다."""
        self._tail = ""
        self.prompt = None
        self._on = False


def _local_harness(doc: dict) -> Optional[str]:
    """앱 안에서 로그인 · 로그아웃할 수 있는 이 PC 의 CLI 등록이면 그 하네스 id, 아니면 None. 실행체 조인은 기존 카탈로그를 쓴다."""
    if not WINDOWS or doc.get("runtime") != "cli" or (doc.get("engine") or {}).get("wsl_distro"):
        return None
    entry = roster.model_entry(doc)
    if model_catalog.endpoint_of(entry) is not None:
        return None              # 이 에이전트는 끝점의 API 키로 돈다 — 로그인할 구독이 없다
    row = roster.harness_row(doc, entry, roster.command_of(doc))
    return row.get("id") if row else None


def command_for(doc: dict) -> tuple[str, tuple[str, ...]] | None:
    """실행 argv는 고정 표에서만 고른다."""
    hid = _local_harness(doc)
    return (hid, LOGIN_COMMANDS[hid][0]) if hid in LOGIN_COMMANDS else None


def away_command_for(doc: dict) -> tuple[str, tuple[str, ...], dict[str, Any]] | None:
    """본인의 다른 기기에서 시작한 로그인(D883)의 (벤더, 고정 argv, 그 명령이 찍는 것) - 다른 기기에서 끝낼 수 없는 CLI 면 None."""
    hid = _local_harness(doc)
    return (hid, *AWAY_LOGINS[hid]) if hid in AWAY_LOGINS else None


def available(doc: dict, logged_in: Optional[bool]) -> bool:
    """로그인 명령이 CLI 그 자체인 벤더(`agy`)는 이미 로그인됐으면 로그인 화면 대신 대화 화면을 연다."""
    selected = command_for(doc)
    return selected is not None and not (logged_in is True and len(selected[1]) == 1)


def logout_command_for(doc: dict) -> tuple[str, tuple[str, ...]] | None:
    """앱 안 Sign out 의 (벤더, 고정 argv) - 로그인 카드와 같은 등록이고 그 벤더가 로그아웃 표(`LOGOUT_COMMANDS`)에 있을 때만. 실행은 `agent_logout.logout` 이다
    (이 모듈은 PTY 로그인 전송이라 프로세스를 직접 띄우지 않는다)."""
    hid = _local_harness(doc)
    return (hid, LOGOUT_COMMANDS[hid][0]) if hid in LOGOUT_COMMANDS else None


def local_path(value: object) -> bool:
    """이 PC 의 절대 로컬 경로를 적은 글인가 - 빈 값 · 상대 · 제어 문자 · UNC 가 아니고, 네트워크 드라이브 위도 원격 공유로 가는 링크(junction · symlink) 아래도
    아니다. 원격 판정(`accounts.store.leads_to_network`)은 서버에 닿지 않고 잰다 - 통과한 뒤에야 CLI 가 그 경로를 연다."""
    from backend.accounts import store as accounts

    return (isinstance(value, str) and bool(value) and Path(value).is_absolute()
            and not any(ord(c) < 32 for c in value)
            and not ntpath.splitdrive(value.replace("/", "\\"))[0].startswith("\\\\")
            and not accounts.leads_to_network(value))


def profile_env(doc: dict, vendor: str) -> dict[str, str]:
    """`clean_env()` 에 그 등록의 계정 프로필 폴더(`_PROFILE_ENV`)만 더한 env - 로그인과 로그아웃이 같이 쓴다. 등록이 적지 않은 프로필 이름은 서버 환경에서
    물려받은 값이 남으므로(기본 등록) 마지막 값을 잰다. 환경변수도 비어 기본 자리를 여는 등록은 그 기본 프로필 경로까지 절대 로컬 경로인지(`local_path`) 잰다."""
    from backend.accounts import store as accounts
    from backend.executor.adapters.cli_common import agy_env, clean_env, grok_env

    quiet = {"antigravity": agy_env, "grok": grok_env}.get(vendor)
    env = quiet(clean_env()) if quiet else clean_env()
    profiles = (doc.get("engine") or {}).get("env") or {}
    profiles = {**profiles, **accounts.launch_env(doc, vendor)}
    names = _PROFILE_ENV.get(vendor, ())
    has_env = False
    for name in names:
        if profiles.get(name) is not None:
            env[name] = profiles[name]
        if name in env:
            has_env = True
            if not local_path(env[name]):
                raise NotOpened("Login profile must use an absolute local path")
    if not has_env:
        home = Path.home()
        for rel in _DEFAULT_PROFILES.get(vendor, ()):
            if not local_path(str(home / rel)):
                raise NotOpened("Login profile must use an absolute local path")
    return env


def plan(doc: dict, *, away: bool = False) -> LoginPlan:
    """고정 표 + 계정 프로필로 띄울 모양을 만든다. 파일·레지스트리를 읽으므로 블로킹이다(라우트는 스레드에서 부른다).
    `away` 는 본인의 다른 기기에서 시작한 로그인(D883)이다 — 승인이 다른 기기의 브라우저에서 끝나는 명령을 고르고, 아무도 없는 이 컴퓨터에 브라우저를 띄우지 말라고 이른다
    (그 말을 듣지 않는 CLI 는 창을 하나 연다. 승인은 거기서 하지 않으므로 그대로 둬도 된다).

    CLI 를 찾기 전에 저장된 PATH 를 다시 읽는다(`hostpath.refresh_path`, 셸이 스위치를 줄 때만 돈다) — 연결의 셸 · 셸 모드와 같다. 앱을 켠 채 깐 CLI 가
    카드에는 Login 으로 서는데(`login_available` 은 깔림을 보지 않는다) 창은 "Install … first" 로 끝나던 자리다(D640)."""
    flow: dict[str, Any] = {}
    if away:
        found = away_command_for(doc)
        if not found:
            raise NotOpened("Sign in to this one on that computer")
        vendor, fixed, flow = found
    else:
        selected = command_for(doc)
        if not selected:
            raise NotOpened("No documented local login command is available for this agent")
        vendor, fixed = selected
    hostpath.refresh_path()
    # manifest의 command·args·카탈로그의 사용자 오버라이드는 실행하지 않는다.
    path = harness_catalog.installed_path(fixed[0])
    if not path:
        raise NotOpened("Install this agent's official CLI before signing in")
    env = profile_env(doc, vendor)
    if away:
        from backend.executor.adapters.cli_common import no_browser_env

        env = {**no_browser_env(env), "NO_OPEN_BROWSER": "1"}        # 뒤의 것은 cursor 의 이름이다
    argv, env = opencode_cli.launch([path, *fixed[1:]], env)
    words = (fixed[0], *argv[1:])
    cwd = Path.home()
    if Path(path).suffix.lower() in {".cmd", ".bat"}:
        direct = _winexec.unwrap(argv)
        if direct:
            argv = direct
        else:
            # 못 펴는 공식 shim도 지원한다. 셸에는 고정 표의 리터럴만 전달하며 경로·manifest 값은 끼우지 않는다.
            # 작업 폴더의 동명 .cmd가 PATH 실행체를 가리지 않게 시스템 폴더에서 시작한다.
            # `/c` 다 — 명령이 끝나면 셸도 끝나야 세션이 끝났다고 말하고 패널이 카드 상태를 다시 읽는다(별도 콘솔 판의 `/k` 는 창을 남기려던 것).
            cwd = Path(os.environ["SystemRoot"]) / "System32"
            argv = [str(cwd / "cmd.exe"), "/d", "/v:off", "/c", " ".join(words)]
    if not local_path(str(cwd)):
        raise NotOpened("Sign-in needs a local working folder (a network drive, or a link to a network share, is not supported)")
    agent_id = str(doc.get("id") or "")
    return LoginPlan(agent_id=agent_id, vendor=vendor, argv=tuple(argv), cwd=cwd, env=env,
                     label=f"Sign in · {doc.get('name') or agent_id}", sign_in=sign_in_kind(vendor, flow),
                     registration_version=repository_edit.version_of(doc), flow=flow)


def frame_logging_on() -> bool:
    """uvicorn 은 WS 라이브러리에 `uvicorn.error` 로거를 물려 준다 — DEBUG 이하면 라이브러리가 프레임(키 입력)을 로그에 남긴다."""
    return logging.getLogger("uvicorn.error").isEnabledFor(logging.DEBUG)


def auth_changed(agent_id: str, vendor: str, env: dict[str, str]) -> None:
    """로그인 · 로그아웃이 끝났다 - 그 등록의 선언 프로브 캐시와 같은 계정 폴더를 보는 공식 상태 캐시를 비운다."""
    from backend import availability, usage
    from backend.accounts import identity

    command = LOGIN_COMMANDS.get(vendor)
    if command is not None:
        availability.invalidate_probe_cache(agent_id, command[0][0])
    folder = next((env[name] for name in _PROFILE_ENV.get(vendor, ()) if name in env), None)
    identity.invalidate(vendor, folder)
    usage.sign_in_changed(vendor)


def _enforce_after_login(
    agent_id: str,
    on_finished: Optional[Callable[[], None]],
    *,
    expected_config_dir: Optional[str] = None,
) -> None:
    """로그인 CLI 가 끝난 뒤 UI 와 무관하게 백엔드에서 중복 계정을 차단 · 정리한다."""
    from backend.accounts import store as accounts

    try:
        outcome = accounts.enforce_unique_account(
            agent_id,
            fresh=True,
            expected_config_dir=expected_config_dir,
        )
        if outcome and on_finished is not None:
            on_finished()
    except Exception:  # noqa: BLE001 — 로그인 정리 실패가 스레드를 깨지 않게
        logging.getLogger("nabla.agent_login").warning("Could not verify account uniqueness after sign-in", exc_info=True)


def _login_finished(login: LoginPlan, on_finished: Optional[Callable[[], None]]) -> None:
    import threading
    from backend.accounts import store as accounts

    auth_changed(login.agent_id, login.vendor, login.env)
    if on_finished is not None:
        on_finished()
    if login.vendor in accounts.ENV_NAMES:
        raw_dir = login.env.get(accounts.ENV_NAMES[login.vendor])
        expected_dir = accounts.normalize_expected_config_dir(raw_dir)
        threading.Thread(
            target=_enforce_after_login,
            args=(login.agent_id, on_finished),
            kwargs={"expected_config_dir": expected_dir},
            daemon=True,
            name=f"nabla-dedupe-{login.agent_id}",
        ).start()


@repository_edit.serialized
def start(login: LoginPlan, *, cols: int | None = None, rows: int | None = None,
          on_finished: Optional[Callable[[], None]] = None,
          loop: Optional[asyncio.AbstractEventLoop] = None) -> "TerminalSession":
    """PTY 세션으로 연다. 라우트는 이벤트 루프를 명시하고 스레드에서 부른다.

    삭제와 같은 잠금 안에서 계획의 등록 판을 다시 확인하고 대장에 세션을 넣는다. 삭제가 먼저 끝났으면 열지 않는다.
    같은 에이전트의 앞선 로그인 세션은 먼저 닫는다(나중 것이 이긴다): 탭을 잃은 낡은 세션이 다시 누른 Login 을 막지 않게.
    세션마다 새 `PromptWatcher` 를 준다 — 앞 세션이 찾은 주소 · 코드가 뒤 세션의 카드에 넘어가지 않는다."""
    from backend.accounts import store as accounts
    from backend.terminal import session as term

    if frame_logging_on():
        raise NotOpened("Sign-in is off while the server logs at debug level — that log would record what you type")
    current = roster.get_agent(login.agent_id)
    if current is None:
        raise KeyError(login.agent_id)
    if login.registration_version != repository_edit.version_of(current):
        raise repository_edit.DocumentConflict("This account changed. Try signing in again.")
    accounts.clear_recent_duplicate(login.agent_id)
    term.registry.close_login(login.agent_id)
    if login.vendor in accounts.ENV_NAMES:
        accounts.note_login_attempt(current)
    cols = cols or term.DEFAULT_COLS
    return term.open_session(
        list(login.argv), cwd=login.cwd, env=dict(login.env), label=login.label,
        cols=cols, rows=rows or term.DEFAULT_ROWS, login=login.agent_id,
        login_watch=PromptWatcher(login.vendor, cols=cols, flow=login.flow), sign_in=dict(login.sign_in or sign_in_kind(login.vendor)),
        on_login_finished=lambda: _login_finished(login, on_finished),
        **({"loop": loop} if loop is not None else {}))
