"""Studio 라이브러리의 공통 입력과 특화 에이전트 첨부. 둘 다 같은 저장소 잠금 안에서 처리한다."""
from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend import atomic_io, repository_edit, roster, skill_origin, skill_store

ICON = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}")
SLUG = "^[a-z0-9_]{1,64}$"


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=skill_store.LIMITS["description"])
    target_agent_id: str | None = Field(default=None, min_length=1, max_length=128)


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    baseVersion: str = Field(pattern="^[a-f0-9]{64}$")


def target(ident: str) -> dict[str, Any]:
    doc = roster.get_agent(ident)
    if (not doc or doc.get("id") != ident or doc.get("source") != roster.USER_SOURCE or doc.get("account")
            or roster.agent_class(doc) != roster.CUSTOM):
        raise skill_store.SkillError("Choose an existing, editable specialized agent")
    return doc


def save_agent(doc: dict[str, Any], changed: dict[str, Any]) -> None:
    """고친 특화 에이전트를 제 문으로 쓴다 - Studio 가 지은 편(schema 2)은 `agent_specs`, 나머지는 로스터 저장이 검증한다."""
    from backend import agent_specs

    if roster.is_custom_spec(doc):
        body = agent_specs._body_of(changed, agent_specs.read_persona(doc))
        agent_specs.update(doc["id"], {**body, "base_revision": agent_specs.revision_of(doc)})
    else:
        roster.save_agent(changed, base_version=repository_edit.version_of(doc))


def _attach(doc: dict[str, Any], file: str) -> None:
    from backend import repository_attachments

    if file not in ((doc.get("harness") or {}).get("skills") or []):
        save_agent(doc, repository_attachments.apply_patch(doc, field="skills", value=file))


@repository_edit.serialized
def write_skill(text: str, author: skill_origin.Author, target_agent_id: str | None, *,
                current: skill_store.Skill | None = None) -> skill_store.Skill:
    """에이전트 검증은 저장된 스킬을 읽는다. 첨부가 거절되면 앞 판을 바이트 그대로 돌리고 작성 기록은 건드리지 않는다."""
    doc = target(target_agent_id) if target_agent_id is not None else None
    previous = skill_store.text_version(current.text) if current else None
    changed = not current or current.text != text
    if current:
        path = skill_store.path_of(current.name)
        if path is None:
            raise KeyError(current.name)
        backup = path.read_bytes() if doc and changed else None
        saved = skill_store.update(current.name, text, base_version=previous, author=None) if changed else current
    else:
        saved = skill_store.create(text, author=None)
        path = skill_store.path_of(saved.name)
        backup = None
    if doc:
        try:
            _attach(doc, saved.file)
        except Exception as exc:
            if path is not None and changed:
                if backup is None:
                    atomic_io.unlink(path)
                else:
                    atomic_io.write_bytes(path, backup)
            if isinstance(exc, repository_edit.DocumentConflict):
                raise
            if isinstance(exc, (ValueError, LookupError)):
                raise skill_store.SkillError("The selected agent cannot accept this skill") from None
            raise
    if changed:
        skill_origin.record(saved.name, skill_store.text_version(saved.text), author, previous=previous)
    return saved
