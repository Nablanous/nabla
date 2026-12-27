"""Studio 카드와 채팅 도구가 함께 쓰는 스킬 편집. 목록도 매번 저장소 원본에서 읽는다."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from pydantic import Field

from backend import builder_library, repository_edit, safepath, skill_origin, skill_store, studio_library
from backend.studio_library import ICON, Revision

DEFAULT_ICON = "book"


class SkillInput(studio_library.Fields):
    instructions: str = Field(min_length=1, max_length=skill_store.MAX_FILE_BYTES)
    icon: str = Field(default=DEFAULT_ICON, pattern=f"^{ICON.pattern}$")


class SkillCreate(SkillInput):
    id: str = Field(pattern=studio_library.SLUG)


class SkillUpdate(SkillInput, Revision):
    pass


def save_payload(payload: dict[str, Any], author: skill_origin.Author) -> skill_store.Skill:
    # CLI와 채팅 도구는 경로 대신 본문에 id를 싣는다. 기준 판을 빼면 기존 파일을 덮을 수 없다.
    if "baseVersion" in payload:
        data = dict(payload)
        ident = data.pop("id", None)
        if not isinstance(ident, str):
            raise skill_store.SkillError("A skill id is required")
        return save(ident, SkillUpdate.model_validate(data), author=author)
    fields = SkillCreate.model_validate(payload)
    return save(fields.id, fields, author=author)


def _load(ident: str, *, public_only: bool = False) -> skill_store.Skill:
    skill = skill_store.load(ident)
    if skill is None or skill.name != ident or (public_only and skill_store.visibility_of(skill) != "public"):
        raise KeyError(ident)
    return skill


def _editable(skill: skill_store.Skill) -> bool:
    return bool(skill_store.NAME_RE.fullmatch(skill.name) and not safepath.reserved_device_name(skill.name)
                and skill_store.visibility_of(skill) != "unknown" and "name_mismatch" not in skill.reasons)


def icon_of(skill: skill_store.Skill) -> str:
    icon = skill.head.get("icon", "")
    return icon if ICON.fullmatch(icon) else DEFAULT_ICON


def card(skill: skill_store.Skill, *, detail: bool = True, public_only: bool = False,
         references: dict | None = None) -> dict[str, Any]:
    published = skill_store.visibility_of(skill) == "public"
    version = skill_store.text_version(skill.text)
    path = skill_store.path_of(skill.name)
    if path is None:
        raise KeyError(skill.name)
    # 멤버에게는 공유한 본문만 보인다. 이 PC의 작성자 정보는 공유 링크에도 싣지 않는다.
    origin = None if public_only else skill_origin.describe(skill.name, version, path)
    if references is None:
        references = {} if public_only else skill_store.references()
    attached = references.get(skill_store.reference_key(skill.file), {}).get("agents", [])
    return {
        "id": skill.name, "name": skill.title or skill.name, "icon": icon_of(skill),
        "description": skill.head.get("description", ""),
        "visibility": "published" if published else "private", "published": published,
        "shareUrl": f"/api/studio/skills/{quote(skill.name, safe='')}" if published else None,
        "provenance": origin, "version": version, "draft": skill.draft,
        "attachedAgentIds": [agent["id"] for agent in attached] if not public_only else [],
        "editable": not public_only and _editable(skill),
        **({"instructions": skill.body.removesuffix("\n")} if detail else {}),
    }


@repository_edit.reading
def listing(q: str, *, public_only: bool = False) -> dict[str, Any]:
    references = {} if public_only else skill_store.references()
    return {"skills": [card(skill, detail=False, public_only=public_only, references=references) for skill in skill_store.list_skills()
                       if not builder_library.is_tool(skill)
                       and (not public_only or skill_store.visibility_of(skill) == "public")
                       and skill_store._matches(skill, q, "")]}


@repository_edit.reading
def read(ident: str, *, public_only: bool = False) -> dict[str, Any]:
    return card(_load(ident, public_only=public_only), public_only=public_only)


def _current(ident: str, version: str) -> skill_store.Skill:
    skill = _load(ident)
    if skill_store.text_version(skill.text) != version:
        raise repository_edit.DocumentConflict("This skill changed. Reload it and try again.")
    if not _editable(skill):
        raise skill_store.SkillError("Repair this skill in the Markdown editor first")
    return skill


def _render(head: dict[str, str], body: str, *, allow_draft: bool = False) -> str:
    try:
        # 머리만 직렬화한다. 본문 끝의 공백도 Markdown 줄바꿈일 수 있다.
        text = skill_store.render(head, "")
        text += body.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n") + "\n"
        skill = skill_store.parse(head["name"], text)
        if skill_store.visibility_of(skill) == "unknown" or (skill.draft and not allow_draft):
            raise skill_store.SkillError("Check the skill format, visibility and file size (256 KB maximum)")
    except ValueError as exc:
        raise skill_store.SkillError(str(exc)) from None
    return text


@repository_edit.serialized
def save(ident: str, fields: SkillInput, *, author: skill_origin.Author = skill_origin.USER) -> skill_store.Skill:
    """새 카드는 비공개다. 기존 다섯 칸 문서의 구조를 그대로 편집하면 폼 호환성을 유지한다."""
    skill_store._check_new_name(ident)
    current = _current(ident, fields.baseVersion) if isinstance(fields, SkillUpdate) else None
    head = dict(current.head) if current else {"visibility": "internal"}
    title, description, body = fields.name.strip(), fields.description.strip(), fields.instructions
    if not title or not description or not body.strip() or "\x00" in body:
        raise skill_store.SkillError("Provide a name, description and Markdown instructions")
    if re.search(r"[\x00-\x1f\x7f]", title + description):
        raise skill_store.SkillError("Name and description must each be one line")
    if "icon" in fields.model_fields_set or not current:
        head["icon"] = fields.icon
    head.update(name=ident, description=description)
    structured = current and not current.draft and current.head.get("skill_format") != skill_store.MARKDOWN_FORMAT
    if structured and body.startswith(skill_store.TITLE_PREFIX):
        body = skill_store.TITLE_PREFIX + title + "\n" + body.partition("\n")[2]
    if not structured or skill_store.parse(ident, _render(head, body, allow_draft=True)).draft:
        # 공개 여부가 생략된 옛 문서는 공개였다. 형식 전환이 묵시적인 게시 취소가 되지 않게 한다.
        if current and current.head.get("skill_format") != skill_store.MARKDOWN_FORMAT:
            head.setdefault("visibility", skill_store.visibility_of(current))
        head.update(skill_format=skill_store.MARKDOWN_FORMAT, display_name=title)
    text = _render(head, body)
    if skill_store.warnings_in(text):
        raise skill_store.SkillError("Remove credentials and local absolute paths before saving a shared skill")
    return studio_library.write_skill(text, author, fields.target_agent_id, current=current)


@repository_edit.serialized
def publish(ident: str, version: str, published: bool) -> skill_store.Skill:
    current = _current(ident, version)
    if published == (skill_store.visibility_of(current) == "public"):
        return current
    if published and (current.draft or skill_store.warnings_in(current.text)):
        raise skill_store.SkillError("Finish this skill and remove credentials and local paths before publishing")
    head = {**current.head, "name": ident, "visibility": "public" if published else "internal"}
    return skill_store.update(ident, _render(head, current.body, allow_draft=not published), base_version=version)


@repository_edit.serialized
def delete(ident: str, version: str) -> dict[str, Any]:
    _current(ident, version)
    skill_store.delete(ident)
    return {"id": ident, "deleted": True}
