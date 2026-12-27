"""승인된 에이전트 전용 텍스트 도구. 입력은 치환만 하고 파일·네트워크·코드를 실행하지 않는다."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import re
import sys
from typing import TYPE_CHECKING, Any, Collection

if TYPE_CHECKING:
    from backend.agent_faces import Face


TEMPLATE_SCRIPT = Path(__file__).resolve()
PROFILE_KEYS = {"profileIcon", "profileColor", "profileHead"}


def profile(body: dict[str, Any], *, defaults: bool = False, taken: Collection[Face] = ()) -> dict[str, str]:
    """만들 때 받은 얼굴의 세 칸. `defaults` 면 비운 칸을 역할과 `taken`(다른 에이전트의 얼굴)에서 채운다."""
    from backend import agent_faces              # 이 파일은 저장소 밖의 파이썬으로도 돈다(TEMPLATE_SCRIPT)

    result = {}
    for key, choices in (("profileIcon", agent_faces.FACES), ("profileColor", agent_faces.COLORS), ("profileHead", agent_faces.HEADS)):
        if key in body:
            value = body[key]
            if not isinstance(value, str) or value not in choices:
                raise ValueError(f"Choose a supported {key}")
            result[key] = value
    if defaults:
        face = agent_faces.choose(body.get("name"), body.get("id"), body.get("description"),
                                  icon=result.get("profileIcon"), color=result.get("profileColor"), head=result.get("profileHead"), taken=taken)
        return {"profileIcon": face["icon"], "profileColor": face["color"], "profileHead": face["head"]}
    return result


FIELD = re.compile(r"\{\{([a-z][a-z0-9_]{0,31})(?:\|(upper|lower|length|words|slug|hashtags))?\}\}")


def fields(tool: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys(m[1] for m in FIELD.finditer(tool["template"])))


def validate(tools: Any) -> None:
    if not isinstance(tools, list) or len(tools) > 6:
        raise ValueError("Choose up to six custom tools")
    seen = set()
    for tool in tools:
        if not isinstance(tool, dict) or set(tool) != {"id", "title", "description", "template"}:
            raise ValueError("A custom tool needs an id, title, description and template")
        for key, limit in (("id", 32), ("title", 64), ("description", 160), ("template", 1200)):
            value = tool[key]
            if not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value:
                raise ValueError(f"Check the custom tool {key}")
        if not re.fullmatch("[a-z][a-z0-9_]{0,31}", tool["id"]) or tool["id"] in seen:
            raise ValueError("Choose a unique custom tool id")
        seen.add(tool["id"])
        rest = FIELD.sub("", tool["template"])
        if not fields(tool) or "{{" in rest or "}}" in rest or len(fields(tool)) > 12:
            raise ValueError("Use 1-12 named inputs like {{topic}} in the tool template")


def server(tool: dict[str, Any]) -> dict[str, Any]:
    encoded = base64.urlsafe_b64encode(json.dumps(tool, ensure_ascii=False).encode()).decode("ascii")
    return {"type": "stdio", "command": sys.executable,
            "args": ["-I", "-X", "utf8", str(TEMPLATE_SCRIPT), encoded], "env": {}}


def render(tool: dict[str, Any], inputs: Any) -> str:
    if not isinstance(inputs, dict) or set(inputs) != set(fields(tool)) or any(
        not isinstance(v, str) or len(v) > 4096 for v in inputs.values()
    ):
        raise ValueError("Supply each named input as text of at most 4096 characters")

    def replace(match: re.Match[str]) -> str:
        value = inputs[match[1]]
        op = match[2]
        if op == "upper":
            return value.upper()
        if op == "lower":
            return value.lower()
        if op == "length":
            return str(len(value))
        if op == "words":
            return str(len(value.split()))
        if op == "slug":
            return re.sub(r"[^\w]+", "-", value.lower()).strip("-")
        if op == "hashtags":
            return " ".join("#" + word for word in dict.fromkeys(re.findall(r"\w+", value)))
        return value

    return FIELD.sub(replace, tool["template"])[:32768]


def dispatch(tool: dict[str, Any], method: str, params: dict[str, Any]) -> dict[str, Any]:
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}}, "serverInfo": {"name": tool["id"], "version": "1"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        names = fields(tool)
        return {"tools": [{"name": tool["id"], "title": tool["title"], "description": tool["description"],
                           "annotations": {"readOnlyHint": True, "openWorldHint": False},
                           "inputSchema": {"type": "object", "additionalProperties": False, "required": names,
                                           "properties": {k: {"type": "string", "maxLength": 4096} for k in names}}}]}
    if method == "tools/call" and params.get("name") == tool["id"]:
        try:
            text = render(tool, params.get("arguments"))
        except ValueError as exc:
            return {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
        return {"content": [{"type": "text", "text": text}]}
    raise ValueError("Unknown method or tool")


def serve(tool: dict[str, Any]) -> None:
    validate([tool])
    for line in sys.stdin:
        request_id = None
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or "id" not in request:
                continue
            request_id = request["id"]
            params = request.get("params", {})
            if not isinstance(params, dict):
                raise ValueError("Invalid parameters")
            reply = {"result": dispatch(tool, request.get("method", ""), params)}
        except (ValueError, RecursionError):
            reply = {"error": {"code": -32600, "message": "Invalid Studio tool request"}}
        print(json.dumps({"jsonrpc": "2.0", "id": request_id, **reply}), flush=True)


if __name__ == "__main__":
    serve(json.loads(base64.urlsafe_b64decode(sys.argv[1])))
