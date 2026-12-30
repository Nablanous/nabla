"""도구 인자를 정책 행동으로 바꾼다. 서버나 어댑터 수명에 의존하지 않는다."""
from __future__ import annotations

import json
from urllib.parse import unquote, urlsplit

from backend.approval_hook import field_of

_ARGS = {"args", "argv"}
_SCRIPTS = {"commands", "script"}       # 목록이면 줄마다 따로 도는 명령이다. 다른 명령 칸의 목록은 한 명령의 낱말이다


def _fields(value, at=("", ""), words=None):
    """(칸, 값, 잇던 낱말). 목록은 바깥 칸의 뜻을 잇고, 객체는 자기 칸의 이름으로 다시 읽는다."""
    if isinstance(value, list):
        for item in value:
            yield at, item, words
        return

    # 실행 파일과 인자는 같은 객체 안에서만 잇는다. 키가 적힌 순서와 무관하다.
    if not isinstance(value, dict):
        return
    rows = [(field_of(key), item) for key, item in value.items()]
    args = [item for (name, _), item in rows if name in _ARGS]
    program = next((i for i, ((name, _), _) in enumerate(rows) if name in {"command", "cmd"}), None) if args else None
    for i, (at, item) in enumerate(rows):
        if program is None or at[0] not in _ARGS:
            yield at, [item, *args] if i == program else item, None


def arguments_action(arguments: dict) -> dict:
    paths, commands, urls = [], [], []
    # 각 층에서 다음에 읽을 자리만 둔다. 긴 목록도 한 번에 한 항목씩 읽는다.
    stack = [_fields(arguments)]
    while stack:
        entry = next(stack[-1], None)
        if entry is None:
            stack.pop()
            continue
        (name, kind), value, words = entry
        if isinstance(value, dict):
            stack.append(_fields(value))
            continue
        if name in _SCRIPTS and isinstance(value, list):
            stack.append(_fields(value, ("command", "command")))
            continue
        if kind == "command" and words is None:
            words = []
            commands.append(words)
        if isinstance(value, list):
            stack.append(_fields(value, (name, kind), words))
        elif isinstance(value, str):
            if words is not None:
                words.append(value)
            elif kind == "path":
                paths.append(value)
            elif kind == "url":
                urls.append(value)
                if value.lower().startswith("file:"):
                    try:
                        paths.append(unquote(urlsplit(value).path))
                    except ValueError:
                        paths.append(value)
    # 명령마다 따로 판정한 것과 같게 잇는다. `;` 는 앞뒤 명령이 한 명령으로 읽히지 않게 하고, 그 앞의 빈칸은 낱말의 끝을 보는 무늬가 그대로 맞게 한다.
    return {"command": " ;\n".join(" ".join(words) for words in commands if words), "paths": paths, "urls": urls}


def acp_action(call: dict, paths: list[str]) -> dict:
    raw = call.get("rawInput") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = {"command": raw}
    detail = arguments_action(raw if isinstance(raw, dict) else {})
    title = str(call.get("title") or call.get("kind") or "tool")
    action = {**detail, "source": "acp", "tool": title, "kind": call.get("kind"),
              "paths": list(dict.fromkeys([*paths, *detail["paths"]])), "preview": title}
    if isinstance(raw, dict) and call.get("kind") in {None, "other"}:
        action["arguments"] = raw                   # 파일 · 명령 · 검색이 아니다: 이름만으로는 무엇을 보내는지 모른다
    return action


def claude_action(tool: str, tool_input: dict) -> dict:
    """벤더 입력은 서버에서만 정규화한다. 파일의 본문과 편집 내용은 싣지 않는다. 앱의 도구와 이름만으로는 모를 도구는 보내는 것을 `arguments` 로 싣는다."""
    action = {"source": "claude", "tool": tool}
    if tool in {"Bash", "PowerShell"} or (tool == "Monitor" and "command" in tool_input):
        action["command"] = str(tool_input.get("command") or "")
    elif tool in {"Write", "Edit", "MultiEdit", "NotebookEdit", "Read", "Glob", "Grep"}:
        action["paths"] = [tool_input[k] for k in ("file_path", "notebook_path", "path")
                           if isinstance(tool_input.get(k), str)]
        if tool in {"Glob", "Grep"}:
            action["preview"] = str(tool_input.get("pattern") or "")
    elif tool == "WebFetch":
        action["urls"] = [tool_input["url"]] if isinstance(tool_input.get("url"), str) else []
    elif tool == "WebSearch":
        action["preview"] = str(tool_input.get("query") or "")
    else:
        action["arguments"] = tool_input
        parts = tool.split("__", 2)
        # 서버 · 도구 이름이 둘 다 있을 때만 나눈다 — `mcp____ToolSearch` 를 서버 없는 `ToolSearch` 로 읽으면 내장 도구로 보인다(D646)
        if len(parts) == 3 and parts[0] == "mcp" and parts[1] and parts[2]:
            action.update(arguments_action(tool_input), server=parts[1], tool=parts[2])
    return action


def node_needs_approval(action: dict, policy: dict) -> tuple[bool, list[str]]:
    """도구를 볼 수 없는 실행체는 노드 전체를 묻는다. plan도 all에서는 묻는다."""
    mode = policy.get("mode", "all")
    needed = mode == "all" or (mode == "auto" and action.get("permission") != "plan")
    return needed, ["node_start"] if needed else []
