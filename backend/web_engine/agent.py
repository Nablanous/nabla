"""에이전트가 칸을 모는 길(D554) — 사람의 화면이 보는 그 칸을 같은 CDP 세션으로 몬다.

페이지를 스크립트로 들여다보지 않고 접근성 나무를 읽는다. 누를 수 있는 것에 `e1` 같은 표지를 붙여 돌려주고, 에이전트는 그 표지로 누르고 친다 — 좌표를 짐작하지 않는다.
표지는 그 칸의 마지막 읽기에 묶이고 문서가 바뀌면 사라진다(`Tab.refs`). 암호 칸의 값은 나무에도 점으로 온다(2026-11-03 실측). 임의의 스크립트를 돌리는 도구는 없다.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Optional

from backend.web_engine import policy, stream
from backend.web_engine.engine import SETTLE_POLL_S, Tab, WebEngine

MAX_CHARS = 40_000                      # 한 번 읽기의 크기 - 더 크면 모델의 앱이 자르거나 버린다
ROW_CHARS = 40                          # 줄 하나의 열쇠 글자 몫 - 짧은 줄이 많은 페이지도 같은 크기에서 끝난다
MAX_NAME = 300                          # 누를 것 · 제목의 이름과 값. 그 안의 글은 `StaticText` 줄에 온전히 있다
SETTLE_S = 5.0

_POINT_ROLES = frozenset({"button", "link", "textbox", "searchbox", "combobox", "checkbox", "radio", "switch", "menuitem", "menuitemcheckbox",
                          "menuitemradio", "tab", "option", "slider", "spinbutton", "listbox", "treeitem"})
_TEXT_ROLES = frozenset({"heading", "StaticText", "paragraph", "image", "alert", "status", "cell", "listitem"})
_STATES = frozenset({"checked", "pressed", "expanded"})        # 아닐 때도 뜻이 있다(꺼진 상자 · 접힌 목록)
_MARKS = frozenset({"selected", "disabled"})                   # 그럴 때만 싣는다

_KEYS: dict[str, tuple[str, str, int, str]] = {
    "enter": ("Enter", "Enter", 13, "\r"), "tab": ("Tab", "Tab", 9, ""), "escape": ("Escape", "Escape", 27, ""),
    "backspace": ("Backspace", "Backspace", 8, ""), "delete": ("Delete", "Delete", 46, ""), "space": (" ", "Space", 32, " "),
    "up": ("ArrowUp", "ArrowUp", 38, ""), "down": ("ArrowDown", "ArrowDown", 40, ""), "left": ("ArrowLeft", "ArrowLeft", 37, ""),
    "right": ("ArrowRight", "ArrowRight", 39, ""), "pageup": ("PageUp", "PageUp", 33, ""), "pagedown": ("PageDown", "PageDown", 34, ""),
    "home": ("Home", "Home", 36, ""), "end": ("End", "End", 35, ""),
}
KEY_NAMES = tuple(_KEYS)

_DIALOG_OPEN = "A dialog is open on this page. browser_list shows what it says. Answer it with browser_dialog first"
#: 칸이 하지 않은 일(`Tab.notice`) - 화면은 `WebToolbar.jsx` 가 말로 바꾸고, 에이전트에게는 여기서 바꾼다
_NOTICES = {"popup": "The page tried to open another tab, but too many are open. Close one with browser_close, then try again",
            "engine-download": "The page offered a file. A web tab does not download files",
            "engine-upload": "The page asked for a file. A web tab does not upload files",
            "external": "The page tried to open another app. A web tab does not open other apps"}


class ActError(ValueError):
    """에이전트가 고칠 수 있는 잘못 — 문장은 값을 되비추지 않는 영어다."""


def _notice(tab: Tab) -> Optional[str]:
    kind = (tab.notice or {}).get("kind")
    return _NOTICES.get(kind) or refusal(tab.notice.get("reason") or kind) if kind else None


def view_of(engine: WebEngine, tab: Tab) -> dict:
    return {"id": tab.id, "url": tab.url, "title": tab.title, "state": tab.state, "loading": tab.loading, "can_go_back": tab.can_back,
            "can_go_forward": tab.can_forward, "notice": _notice(tab),
            "dialog": next(({"type": row["type"], "message": row["message"]} for row in engine.dialogs_of(tab)), None)}


def _value(node: dict, key: str, limit: Optional[int] = MAX_NAME) -> str:
    field = node.get(key)
    value = field.get("value") if isinstance(field, dict) else None
    return value[:limit] if isinstance(value, str) else ""


def _states(node: dict) -> dict:
    """켜진 상자 · 고른 탭 · 접힌 목록 · 누를 수 없는 단추 - 사람은 보고 아는 것이다. Chrome 은 어떤 것은 참 · 거짓으로, 어떤 것은 `"true"` 로 준다."""
    out = {}
    for row in node.get("properties") or []:
        key, value = row.get("name"), (row.get("value") or {}).get("value")
        value = {"true": True, "false": False}.get(value, value) if isinstance(value, str) else value
        if (key in _STATES and (value == "mixed" or isinstance(value, bool))) or (key in _MARKS and value is True):
            out[key] = value
    return out


def _row(node: dict, around: str) -> Optional[dict]:
    """노드 하나 → 줄. 무시된 노드, 이름 없는 글 조각, 감싼 줄(`around`)이 이미 말한 글은 줄이 아니다."""
    if node.get("ignored"):
        return None
    role, name = _value(node, "role"), _value(node, "name")
    if role in _POINT_ROLES and isinstance(node.get("backendDOMNodeId"), int):
        value = _value(node, "value")
        return {"role": role, "name": name, **({"value": value} if value else {}), **_states(node)}
    if role == "StaticText":
        name = _value(node, "name", None)
        if around and name.strip() in around:
            return None
    return {"role": role, "name": name} if role in _TEXT_ROLES and name else None


def outline(nodes: list[dict]) -> tuple[list[dict], dict[str, int], bool]:
    """접근성 나무 → (행, 표지 → 노드, 잘렸는가). 읽는 차례는 `childIds` 에 있다 - Chrome 은 목록을 깊이별로(너비 우선) 늘어놓아(2026-12-24 실측), 그대로 실으면 꼬리말이 앞에 오고 절의 제목과
    글이 갈라진다. 글은 온전히 싣고, 크기가 차면 그 자리에서 끝난다."""
    rows: list[dict] = []
    refs: dict[str, int] = {}
    room = MAX_CHARS
    at = {node["nodeId"]: node for node in nodes if "nodeId" in node}
    ahead = [(node, "") for node in reversed(nodes) if node.get("parentId") not in at]
    while ahead:
        node, around = ahead.pop()
        row = _row(node, around)
        if row is not None:
            text = row["role"] == "StaticText"
            size = ROW_CHARS + len(row["name"]) + len(row.get("value", ""))
            if size > room:
                if text and room > ROW_CHARS:
                    rows.append({**row, "name": row["name"][:room - ROW_CHARS]})
                return rows, refs, True
            room -= size
            if row["role"] in _POINT_ROLES:
                ref = f"e{len(refs) + 1}"
                refs[ref] = node["backendDOMNodeId"]
                row = {"ref": ref, **row}
            rows.append(row)
            if not text:
                around = row["name"] + "\n" + row.get("value", "")
        ahead += [(at.pop(child), around) for child in reversed(node.get("childIds") or []) if child in at]
    return rows, refs, False


async def _awake(engine: WebEngine, tab: Tab) -> None:
    """유휴로 내려간 엔진의 칸은 보는 사람이 없으면 다시 실릴 계기가 없다 — 에이전트의 다음 도구가 그 계기다(`set_views` 가 사람에게 하는 일과 같다)."""
    if tab.state != "restored" or not tab.url:
        return
    answer = await engine.navigate(tab, tab.url)
    if answer.get("error"):
        raise ActError(refusal(answer["error"]))
    await engine.settled(tab, SETTLE_S * 3)


async def read_page(engine: WebEngine, tab: Tab) -> dict:
    engine.touch()
    await _awake(engine, tab)
    if engine.dialogs_of(tab):                      # 대화상자가 뜬 페이지는 멈춰 있어 읽기도 답이 없다
        raise ActError(_DIALOG_OPEN)
    cdp, session = engine.session_call(tab)
    tree = await cdp.call("Accessibility.getFullAXTree", {}, session)
    rows, refs, cut = outline(tree.get("nodes") or [])
    tab.refs = refs
    tab.ref_info = {row["ref"]: (row["role"], row["name"]) for row in rows if "ref" in row}
    return {**view_of(engine, tab), "rows": rows, "truncated": cut}


def _node(tab: Tab, ref: Any) -> int:
    if not isinstance(ref, str) or ref not in tab.refs:
        raise ActError("That ref is not on the page any more. Call browser_read and use a ref from it")
    return tab.refs[ref]


async def _centre(engine: WebEngine, tab: Tab, node: int) -> tuple[float, float]:
    cdp, session = engine.session_call(tab)
    await cdp.call("DOM.enable", session=session)
    await cdp.call("DOM.scrollIntoViewIfNeeded", {"backendNodeId": node}, session)
    quads = (await cdp.call("DOM.getContentQuads", {"backendNodeId": node}, session)).get("quads") or []
    if not quads:
        raise ActError("That element is not visible on the page")
    quad = quads[0]
    return sum(quad[0::2]) / 4, sum(quad[1::2]) / 4


async def _click(engine: WebEngine, tab: Tab, node: int) -> Optional[asyncio.Future]:
    x, y = await _centre(engine, tab, node)
    for kind, button, buttons, count in (("mouseMoved", "none", 0, 0), ("mousePressed", "left", 1, 1), ("mouseReleased", "left", 0, 1)):
        event = {"kind": "mouse", "type": kind, "x": x, "y": y, "button": button, "buttons": buttons, "clickCount": count}
        sent = engine.send_input(tab, event, kind == "mouseReleased")
    return sent


async def _type(engine: WebEngine, tab: Tab, node: int, text: Any) -> Optional[asyncio.Future]:
    if not isinstance(text, str) or len(text) > stream.MAX_TEXT:
        raise ActError("Give the text as a string of at most 16384 characters")
    cdp, session = engine.session_call(tab)
    await cdp.call("DOM.enable", session=session)
    await cdp.call("DOM.focus", {"backendNodeId": node}, session)
    cdp.post("Input.dispatchKeyEvent", {"type": "rawKeyDown", "commands": ["selectAll"]}, session)
    cdp.post("Input.dispatchKeyEvent", {"type": "keyUp"}, session)
    return engine.send_input(tab, {"kind": "text", "text": text}, True) if text else _press(engine, tab, "delete")


def _press(engine: WebEngine, tab: Tab, name: Any) -> Optional[asyncio.Future]:
    row = _KEYS.get(name) if isinstance(name, str) else None
    if row is None:
        raise ActError("Unknown key. Use one of: " + ", ".join(KEY_NAMES))
    key, code, virtual, text = row
    down = {"kind": "key", "key": key, "code": code, "windowsVirtualKeyCode": virtual}
    engine.send_input(tab, {**down, "type": "keyDown" if text else "rawKeyDown", "text": text})
    return engine.send_input(tab, {**down, "type": "keyUp"}, True)


async def _taken(engine: WebEngine, tab: Tab, sent: Optional[asyncio.Future]) -> None:
    """페이지가 방금 받은 일을 다 겪고, 그래서 벌어진 일이 여기까지 알려 올 때까지. 시간만 재던 때에는 페이지가 조금만 바빠도 눌러서 벌어진 일을 모른 채 답했다(2026-12-24 실측).
    Chrome 은 입력을 다 겪은 뒤에 답한다. 그 뒤에 묻는 것의 답은 그동안의 사건(새 칸 · 이동)보다 늦게 온다. 대화상자가 뜨면 답할 때까지 둘 다 오지 않는다."""
    cdp, session = engine.session_call(tab)

    async def heard() -> None:
        if sent is not None:
            await sent
        await cdp.request("DOM.enable", session=session)

    asked, end = asyncio.ensure_future(heard()), time.monotonic() + SETTLE_S
    while not asked.done() and not tab.loading and not engine.dialogs_of(tab) and engine.find(tab.id) and time.monotonic() < end:
        await asyncio.wait({asked}, timeout=SETTLE_POLL_S)
    asked.cancel()
    await asyncio.gather(asked, return_exceptions=True)


async def _go(engine: WebEngine, tab: Tab, to: Any) -> None:
    if to == "back":
        await engine.back(tab)
    elif to == "forward":
        await engine.forward(tab)
    elif to == "reload":
        await engine.reload(tab)
    else:
        url = policy.typed_url(to)
        if url is None:
            raise ActError("Give a full http or https address, or back, forward or reload")
        answer = await engine.navigate(tab, url)
        if answer.get("error"):
            raise ActError(refusal(answer["error"]))


def refusal(code: str) -> str:
    return {"app": "Nabla's own address does not open in a web tab", "scheme": "Only http and https addresses open in a web tab",
            "engine": "Nabla could not start Chrome or Edge on this computer"}.get(code, "The web tab refused that")


async def act(engine: WebEngine, tab: Tab, body: dict) -> dict:
    """한 동작을 하고 칸의 지금 상태를 돌려준다. 대화상자가 떠 있으면 페이지가 멈춰 있으므로 그것부터 답해야 한다. 그 동작으로 새 칸이 열렸으면 id 를 함께 준다 - 누른 칸은 그대로라 다른 표지가 없다."""
    engine.touch()
    before = {other.id for other in engine.all_tabs()}
    sent: Optional[asyncio.Future] = None
    action: Optional[str] = body.get("action")
    if action != "navigate" or body.get("to") in ("back", "forward"):      # 새 주소 · 새로고침은 스스로 다시 싣는다
        await _awake(engine, tab)
    if action == "dialog":
        rows = engine.dialogs_of(tab)
        if not rows:
            raise ActError("No dialog is open on this web tab")
        engine.answer_dialog(rows[0]["id"], {"ok": body.get("accept") is True, "text": body.get("text")})
    elif engine.dialogs_of(tab):
        raise ActError(_DIALOG_OPEN)
    elif action == "navigate":
        await _go(engine, tab, body.get("to"))
    elif action == "click":
        sent = await _click(engine, tab, _node(tab, body.get("ref")))
    elif action == "type":
        sent = await _type(engine, tab, _node(tab, body.get("ref")), body.get("text"))
        if body.get("submit") is True:
            sent = _press(engine, tab, "enter")
    elif action == "press":
        sent = _press(engine, tab, body.get("key"))
    elif action == "scroll":
        dy = body.get("dy")
        if isinstance(dy, bool) or not isinstance(dy, int):
            raise ActError("Give dy as a whole number of pixels")
        width, height, _ = tab.metrics or (1280, 800, 1.0)
        engine.send_input(tab, {"kind": "mouse", "type": "mouseWheel", "x": width / 2, "y": height / 2, "deltaX": 0, "deltaY": dy})
    else:
        raise ActError("Unknown action")
    if tab.session is not None:
        await _taken(engine, tab, sent)
    await engine.settled(tab, SETTLE_S)
    opened = [other.id for other in engine.all_tabs() if other.opener == tab.id and other.id not in before]
    return {**view_of(engine, tab), **({"opened": opened} if opened else {})}


async def open_tab(engine: WebEngine, url: Any, owner: Optional[str]) -> dict:
    typed = policy.typed_url(url)
    if typed is None:
        raise ActError("Give a full http or https address")
    tab = engine.add_tab(owner=owner)
    answer = await engine.navigate(tab, typed)
    if answer.get("error"):
        await engine.close_tab(tab.id)
        raise ActError(refusal(answer["error"]))
    await engine.settled(tab, SETTLE_S * 3)
    return view_of(engine, tab)
