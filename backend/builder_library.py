"""Studio의 스킬 문서와 읽기 전용 도구 문서를 같은 편집기와 저장 잠금으로 관리한다."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import re
import sys
from typing import Any, Iterator

from backend import builder_templates, optional_modules, skill_origin, skill_store, studio_library

PREFIX = "studio_tool_"
TAG = "studio-tool"
FIELDS = {"name", "title", "description", "when_to_use", "tools", "task", "procedure", "checks"}


def preset_key(server_id: str) -> str:
    # MCP id의 하이픈은 스킬 파일 이름에서 허용하지 않는다.
    if "-" in server_id:
        return "mcp_" + hashlib.sha256(server_id.encode()).hexdigest()[:24]
    return server_id


def preset_server(server_id: str, title: str, template: str) -> dict[str, Any]:
    if not optional_modules.present("backend.mcp.capability_tool"):
        raise ValueError("Tool creation is unavailable")
    from backend.mcp import capability_tool

    if template not in capability_tool.TEMPLATES or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", server_id):
        raise ValueError("Choose a supported text tool")
    return {"id": server_id, "name": title, "transport": "stdio", "enabled": True,
            "command": sys.executable, "args": ["-I", str(capability_tool.__file__), server_id, template]}


def preset_fields(server_id: str, title: str, description: str, template: str) -> dict[str, str]:
    fields = tool_fields({"id": preset_key(server_id), "title": title, "description": description, "template": template})
    return {**fields, "tags": TAG + ", studio-mcp", "tools": server_id,
            "checks": "Verify the result against the original text."}


def tool_fields(tool: dict[str, str]) -> dict[str, str]:
    return {
        "name": PREFIX + tool["id"], "title": tool["title"], "description": tool["description"],
        "tags": TAG, "visibility": "internal", "when_to_use": tool["description"],
        "tools": "studio_" + tool["id"], "task": tool["description"],
        "procedure": tool["template"].strip(),
        "checks": "Check the formatted text against the supplied inputs.",
    }


def is_tool(skill: skill_store.Skill) -> bool:
    return skill.name.startswith(PREFIX) and TAG in skill.tags


def definition(skill: skill_store.Skill) -> dict[str, str]:
    if not is_tool(skill) or skill.draft:
        raise ValueError("Choose a ready Studio tool")
    fields = skill_store.fields_of(skill)
    tool = {"id": skill.name[len(PREFIX):], "title": fields["title"],
            "description": fields["description"], "template": fields["procedure"]}
    if "studio-mcp" in skill.tags:
        if tool["id"] != preset_key(fields["tools"]):
            raise ValueError("Keep the registered tool id")
        preset_server(fields["tools"], tool["title"], tool["template"])
        return {**tool, "serverId": fields["tools"]}
    builder_templates.validate([tool])
    return tool


def resolve(ids: Any) -> list[dict[str, str]]:
    if not isinstance(ids, list) or len(ids) > 6:
        raise ValueError("Choose up to six Studio tools")
    tools = []
    for item in ids:
        if not isinstance(item, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", item):
            raise ValueError("Choose a Studio tool id")
        skill = skill_store.load(PREFIX + item)
        if skill is None:
            raise ValueError("Save the tool to Studio first")
        tools.append(definition(skill))
    if len(set(ids)) != len(ids):
        raise ValueError("Choose distinct Studio tools")
    return tools


def bindings(body: dict[str, Any]) -> tuple[list[str], list[str]]:
    tools = body.get("studioTools", [])
    builder_templates.validate(tools)
    ids = body.get("studioToolIds", [])
    resolve(ids)
    ids = [*ids, *(tool["id"] for tool in tools)]
    if len(ids) > 6 or len(set(ids)) != len(ids):
        raise ValueError("Choose up to six distinct Studio tools")
    skills = body.get("newSkills", [])
    if not isinstance(skills, list) or len(skills) > 3:
        raise ValueError("Choose up to three new skills")
    names = []
    for fields in skills:
        if (not isinstance(fields, dict) or set(fields) - {"icon"} != FIELDS
                or not all(isinstance(value, str) and value.strip() for value in fields.values())
                or "icon" in fields and not studio_library.ICON.fullmatch(fields["icon"])
                or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", fields["name"])
                or fields["name"].startswith(PREFIX)):
            raise ValueError("Check the new skill fields")
        names.append(fields["name"] + ".md")
    if len(set(names)) != len(names):
        raise ValueError("Choose distinct skill names")
    return names, ids


@contextmanager
def publish(body: dict[str, Any], *, presets: tuple[dict[str, str], ...] = ()) -> Iterator[None]:
    """repository_edit 잠금 안에서 등록한다. 실패하면 이번 요청이 만든 미사용 문서만 거둔다."""
    from backend import agent_specs, studio_tools

    created = []
    try:
        for fields in [*presets, *body.get("newSkills", []), *(tool_fields(t) for t in body.get("studioTools", []))]:
            name = fields["name"]
            head = {"icon": fields["icon"]} if fields.get("icon") else {}
            fields = {"visibility": "internal", **fields}
            text = skill_store.compose(fields, base_head=head)
            problems = agent_specs._text_problems("Studio item", text)
            if problems:
                raise ValueError("; ".join(problems))
            doc = skill_store.parse(name, text)
            if doc.draft or skill_store.warnings_in(text):
                raise ValueError(f"Check the Studio item {name}")
            if name.startswith(PREFIX):
                tool = definition(doc)
                if tool["template"] != fields["procedure"] or studio_tools.has_standalone(tool.get("serverId") or tool["id"]):
                    raise ValueError(f"Check the Studio tool {name}")
            existing = skill_store.load(name)
            if existing is not None:
                # 이전 빌더는 공개 상태와 아이콘을 쓰지 않았다. 재시도는 원본을 그대로 재사용한다.
                if name.startswith(PREFIX):
                    same = existing.text == text
                else:
                    visibility = skill_store.visibility_of(existing)
                    prior = {"icon": existing.head["icon"]} if "icon" in existing.head else {}
                    same = (visibility in ("internal", "public")
                            and (not head or not prior or head == prior)
                            and existing.text == skill_store.compose({**fields, "visibility": visibility}, prior))
                if not same:
                    raise ValueError(f"A different item named {name} already exists in Studio")
                continue
            skill_store.create(text, author=skill_origin.BUILDER)
            created.append(name)
        yield
    except Exception:
        for name in reversed(created):
            try:
                skill_store.delete(name)
            except skill_store.SkillInUse:
                # 로스터를 복구하지 못했다면 그 참조를 깨뜨리지 않는다.
                continue
        raise


def create_api_agent(doc: dict[str, Any], studio: Any) -> dict[str, Any]:
    """API 전용 에이전트도 스킬·지침·로스터를 같은 잠금 안에서 새로 만든다."""
    from backend import agent_pictures, agent_prompts, agent_specs, atomic_io, repository_edit, roster

    aid = doc.get("id")
    harness = doc.get("harness", {})
    allowed = {"id", "name", "description", "runtime", "engine", "harness", "capabilities", "auth",
               "source", "provenance"} | builder_templates.PROFILE_KEYS
    if (set(doc) - allowed or not isinstance(studio, dict) or set(studio) != {"instructions", "newSkills"}
            or not isinstance(aid, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", aid)
            or doc.get("source") != roster.USER_SOURCE or doc.get("runtime") not in ("openai_compat", "anthropic")
            or not isinstance(harness, dict) or set(harness) - {"skills", "effort", "mcp"}):
        raise ValueError("Choose a new API agent and its Studio skills")
    doc = {**doc, **builder_templates.profile(doc, defaults=True, taken=agent_pictures.taken())}
    prompt = studio["instructions"]
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > agent_prompts.LIMIT:
        raise ValueError("Enter agent instructions of up to 8,000 characters")
    problems = agent_specs._text_problems("System prompt", prompt)
    if problems:
        raise ValueError("; ".join(problems))
    names, _ = bindings(studio)
    skills = harness.get("skills", [])
    if not isinstance(skills, list) or not all(isinstance(name, str) for name in skills):
        raise ValueError("Choose the skills for this agent")
    combined = list(dict.fromkeys([*skills, *names]))
    if len(combined) > 3:
        raise ValueError("Choose up to three skills")
    with repository_edit.transaction():
        path = agent_specs.soul_path(aid)
        if path is None or agent_specs._taken(aid):
            raise repository_edit.DocumentConflict("This agent id is already in use")
        harness = {**harness, "soul": path.name}
        if combined:
            harness["skills"] = combined
        with publish(studio):
            try:
                atomic_io.create_text(path, prompt.strip() + "\n")
            except FileExistsError:
                raise repository_edit.DocumentConflict("This prompt already exists") from None
            try:
                return roster.save_agent({**doc, "harness": harness})
            except Exception:
                atomic_io.unlink(path, missing_ok=True)
                raise
