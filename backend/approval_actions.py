"""도구 인자를 정책 행동으로 바꾼다. 서버나 어댑터 수명에 의존하지 않는다."""
from __future__ import annotations

import json

PATH_KEYS = {"path", "file", "file_path", "filepath", "filename", "directory", "cwd", "target_path"}
COMMAND_KEYS = {"command", "cmd", "shell_command", "script"}


def arguments_action(arguments: dict) -> dict:
    paths, commands, urls = [], [], []

    def visit(value, depth=0):
        if depth > 8:
            return
        if isinstance(value, dict):
            for key, item in value.items():
                name = str(key).lower()
                if isinstance(item, str):
                    if name in PATH_KEYS:
                        paths.append(item)
                    if name in COMMAND_KEYS:
                        commands.append(item)
                    if name in {"url", "uri", "endpoint"}:
                        urls.append(item)
                visit(item, depth + 1)
        elif isinstance(value, list):
            for item in value[:100]:
                visit(item, depth + 1)

    visit(arguments)
    return {"command": "\n".join(commands), "paths": paths, "urls": urls}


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
              "paths": paths or detail["paths"], "preview": title}
    if isinstance(raw, dict) and call.get("kind") in {None, "other"}:
        action["arguments"] = raw                   # 파일 · 명령 · 검색이 아니다: 이름만으로는 무엇을 보내는지 모른다
    return action


def claude_action(tool: str, tool_input: dict) -> dict:
    """벤더 입력은 서버에서만 정규화한다. 파일의 본문과 편집 내용은 싣지 않는다. 앱의 도구와 이름만으로는 모를 도구는 보내는 것을 `arguments` 로 싣는다."""
    action = {"source": "claude", "tool": tool}
    if tool in {"Bash", "PowerShell"}:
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
