"""스킬 저장소 라우트(D157) — Skills 탭의 목록 · 상세 · 미리 보기 · 만들기 · 고치기 · 지우기 · 가져오기.

저장은 `backend/skill_store.py` 한 문을 지난다(경로 · LF · 초안 판정). 붙이기는 여기 없다 — 에이전트는 로스터 저장
(`POST /registry/roster` 의 `harness.skills`)이, 노드는 팀 저장이 붙인다. 붙이는 화면에서 스킬을 만들지 않는다.
고정 경로(`/skills/import` · `/skills/preview`)는 `{name}` 보다 먼저 등록한다 — 순서는 `tests/surface/route_order.golden.json` 이 잠근다.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Literal, Optional

from fastapi import Body, Request, APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.api_auth import require_human
from backend.api_auth import require_session
from backend.api_auth import local_decision_access
from backend import decision_tools

from backend import api_errors, script_tools, skill_eval_runner, skill_hub, skill_origin, skill_proposals, skill_store, studio_library, studio_tools

router = APIRouter()
_log = logging.getLogger("nabla.skills_api")


def _detail(exc: BaseException, fallback: str, context: str) -> str:
    return api_errors.safe_api_detail(exc, fallback=fallback, logger=_log, context=context)


class SkillFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[str] = None
    description: Optional[str] = None
    when_to_use: Optional[str] = None
    tools: Optional[str] = None
    tags: Optional[str] = None
    visibility: Optional[Literal["public", "internal"]] = None
    title: Optional[str] = None
    task: Optional[str] = None
    procedure: Optional[str] = None
    checks: Optional[str] = None


class SkillBody(BaseModel):
    content: Optional[str] = None          # 파일 글 그대로(Markdown 편집)
    fields: Optional[SkillFields] = None   # 폼의 칸 — 글은 서버가 짓는다(skill_store.compose)


class SkillCreateBody(SkillBody):
    source: Literal["studio", "builder"] = "studio"
    icon: str | None = Field(default=None, pattern=f"^{studio_library.ICON.pattern}$")
    target_agent_id: str | None = Field(default=None, min_length=1, max_length=128)


class SkillPreviewBody(SkillBody):
    base: Optional[str] = None             # 고치는 편의 이름 — 칸으로 지을 때 그 머리의 모르는 칸을 남긴다(저장과 같은 기준)
    legacy_form: bool = False              # 원문을 쓰지 않고 옛 꼴의 폼 칸만 만든다


class SkillUpdateBody(SkillBody):
    base_version: Optional[str] = None     # 열 때의 판(상세의 `version`) — 주면 그사이 다른 곳이 고쳤을 때 409 다. 없으면 나중에 쓴 쪽이 이긴다


def _text_of(body: SkillBody, base_head: Optional[dict[str, str]] = None) -> str:
    if (body.content is None) == (body.fields is None):
        raise skill_store.SkillError("Send the skill as content or as fields — one of the two")
    if body.fields is not None:
        return skill_store.compose(body.fields.model_dump(), base_head)
    return body.content


class SkillImportFile(BaseModel):
    path: str = Field(max_length=1024)
    content: Optional[str] = None      # md 만 글을 싣는다 — 다른 파일은 이름만(딸린 파일 목록)


class SkillImportBody(BaseModel):
    files: list[SkillImportFile]
    dry_run: bool = False
    confirm: bool = False


def _shown(skill: skill_store.Skill) -> dict[str, Any]:
    out = skill_store.detail(skill.name)
    if out is None:                    # 쓰자마자 사라졌다(다른 프로세스) — 쓴 글로 답한다
        return skill_store.summary(skill)
    return out


def _member(request: Request) -> bool:
    auth = getattr(request.state, "nabla_auth", None) or {}
    return auth.get("kind") == "account"


@contextmanager
def _hub_errors():
    try:
        yield
    except decision_tools.Failure as exc:
        raise HTTPException(exc.status, exc.detail) from None
    except KeyError:
        raise HTTPException(404, "Library item not found") from None
    except (skill_store.SkillInUse, skill_store.SkillExists) as exc:
        raise HTTPException(409, _detail(exc, "Library conflict", "edit studio library")) from None
    except script_tools.CodeProblem as exc:
        raise HTTPException(400, str(exc)) from None
    except script_tools.NotStarted as exc:
        raise HTTPException(503, str(exc)) from None
    except skill_store.SkillError as exc:
        raise HTTPException(400, _detail(exc, "Invalid library item", "edit studio library")) from None


@router.get("/studio/skills")
def studio_skills(request: Request, q: str = ""):
    return skill_hub.listing(q, public_only=_member(request))


@router.get("/studio/skills/{id}")
def studio_skill(id: str, request: Request):
    with _hub_errors():
        return skill_hub.read(id, public_only=_member(request))


@router.post("/studio/skills")
def create_studio_skill(body: skill_hub.SkillCreate):
    with _hub_errors():
        return skill_hub.card(skill_hub.save(body.id, body))


@router.put("/studio/skills/{id}")
def update_studio_skill(id: str, body: skill_hub.SkillUpdate):
    with _hub_errors():
        return skill_hub.card(skill_hub.save(id, body))


@router.post("/studio/skills/{id}/publish")
def publish_studio_skill(id: str, body: skill_hub.Revision, request: Request):
    require_human(request)
    with _hub_errors():
        return skill_hub.card(skill_hub.publish(id, body.baseVersion, True))


@router.post("/studio/skills/{id}/unpublish")
def unpublish_studio_skill(id: str, body: skill_hub.Revision, request: Request):
    require_human(request)
    with _hub_errors():
        return skill_hub.card(skill_hub.publish(id, body.baseVersion, False))


@router.delete("/studio/skills/{id}")
def delete_studio_skill(id: str, baseVersion: str, request: Request):
    require_human(request)
    with _hub_errors():
        return skill_hub.delete(id, baseVersion)


class ToolCreateBody(studio_tools.ToolCreate):
    source: Literal["studio", "builder"] = "studio"


def _by_the_person(request: Request, tool: studio_tools.Definition) -> None:
    """코드는 사람이 제 브라우저에서 누른 것만 돌리고 저장한다(D805) - 승인 정책이 꺼져 있어도 같다."""
    if tool.operation == script_tools.OPERATION:
        require_session(request)
    if tool.operation == "decision" and not local_decision_access.get():
        raise HTTPException(403, "Manage decision tools on this computer")


@router.get("/studio/tools")
def studio_tool_list(request: Request, q: str = ""):
    return studio_tools.listing(q, public_only=_member(request))


@router.get("/studio/tools/{id}")
def studio_tool(id: str, request: Request):
    with _hub_errors():
        return studio_tools.read(id, public_only=_member(request))


@router.post("/studio/tools")
def create_studio_tool(body: ToolCreateBody, request: Request):
    _by_the_person(request, body)
    author = skill_origin.BUILDER if body.source == "builder" else skill_origin.USER
    with _hub_errors():
        return studio_tools.save(body.id, body, author=author)


@router.put("/studio/tools/{id}")
def update_studio_tool(id: str, body: studio_tools.ToolUpdate, request: Request):
    _by_the_person(request, body)
    with _hub_errors():
        return studio_tools.save(id, body)


@router.post("/studio/tools/try")
def try_studio_tool(body: studio_tools.ToolTry, request: Request):
    """저장하기 전의 정의를 한 번 돌려 본다."""
    _by_the_person(request, body)
    with _hub_errors():
        return studio_tools.attempt(body)


@router.post("/studio/tools/{id}/call")
def call_studio_tool(id: str, body: studio_tools.ToolCall):
    with _hub_errors():
        return studio_tools.call(id, body, allow_decision=local_decision_access.get())


@router.post("/studio/tools/{id}/publish")
def publish_studio_tool(id: str, body: skill_hub.Revision, request: Request):
    require_human(request)
    with _hub_errors():
        return studio_tools.publish(id, body.baseVersion, True)


@router.post("/studio/tools/{id}/unpublish")
def unpublish_studio_tool(id: str, body: skill_hub.Revision, request: Request):
    require_human(request)
    with _hub_errors():
        return studio_tools.publish(id, body.baseVersion, False)


@router.delete("/studio/tools/{id}")
def delete_studio_tool(id: str, baseVersion: str, request: Request):
    require_human(request)
    with _hub_errors():
        return studio_tools.delete(id, baseVersion)


@router.post("/studio/attachments")
def equip_agent(body: studio_tools.Equip, request: Request):
    """특화 에이전트에 툴 · MCP 서버를 붙이고 뗀다. 스킬은 로스터의 첨부 라우트가 맡는다."""
    require_human(request)
    with _hub_errors():
        return studio_tools.equip(body)


@router.get("/skills")
def list_skills(request: Request, q: str = "", tag: str = "", activity: bool = False):
    return skill_store.library(q=q, tag=tag, include_activity=activity, public_only=_member(request))


@router.post("/skills/import")
def import_skills(body: SkillImportBody, request: Request):
    if body.confirm:
        require_human(request)
    try:
        return skill_store.import_files([f.model_dump() for f in body.files], confirm=body.confirm,
                                        dry_run=body.dry_run)
    except skill_store.SkillError as e:
        raise HTTPException(400, _detail(e, "Could not import skills", "import skills"))


@router.post("/skills/preview")
def preview_skill(body: SkillPreviewBody):
    base_head = None
    if body.base:
        current = skill_store.load(body.base)
        if current is None:
            raise HTTPException(404, "Skill not found")
        base_head = current.head
        if body.legacy_form:
            if "no_head" not in current.reasons:
                raise HTTPException(400, "Only older skills can be converted")
            return skill_store.legacy_form(current)
        if skill_store.visibility_of(current) != "public":
            base_head = {**base_head, "visibility": "internal"}
    elif body.legacy_form:
        raise HTTPException(400, "Choose a skill to convert")
    try:
        return skill_store.preview(_text_of(body, base_head), base_head)
    except skill_store.SkillError as e:
        raise HTTPException(400, _detail(e, "Could not preview this skill", "preview skill"))


@router.post("/skills")
def create_skill(body: SkillCreateBody):
    try:
        if body.source == "builder":
            if body.fields is None:
                raise skill_store.SkillError("The chat builder requires skill fields")
            body.fields.visibility = "internal"
            head = {"icon": body.icon} if body.icon else None
            skill = studio_library.write_skill(_text_of(body, head), skill_origin.BUILDER, body.target_agent_id)
        else:
            skill = studio_library.write_skill(_text_of(body), skill_origin.USER, body.target_agent_id)
    except skill_store.SkillExists as e:
        raise HTTPException(409, _detail(e, "A skill with that name already exists", "create skill"))
    except skill_store.SkillError as e:
        raise HTTPException(400, _detail(e, "Could not create this skill", "create skill"))
    return _shown(skill)


def _proposal_decision_body(body: Any) -> tuple[Any, Any, Optional[str]]:
    if not isinstance(body, dict) or set(body) - {"revision", "proposal_hash", "reason"}:
        raise skill_proposals.SkillProposalError("Expected revision, proposal_hash, and optional reason")
    if "revision" not in body or "proposal_hash" not in body:
        raise skill_proposals.SkillProposalError("Expected revision and proposal_hash")
    return body["revision"], body["proposal_hash"], body.get("reason")


@router.get("/skill-proposals")
def list_skill_proposals(status: Optional[str] = None, limit: int = 50):
    try:
        return skill_proposals.list_proposals(status=status, limit=limit)
    except skill_proposals.SkillProposalError as e:
        raise HTTPException(e.status, _detail(e, "Could not list skill proposals", "list skill proposals"))


@router.post("/skill-proposals")
def create_skill_proposal(body: Any = Body(...)):
    try:
        return skill_proposals.create_proposal(body)
    except skill_proposals.SkillProposalError as e:
        raise HTTPException(e.status, _detail(e, "Could not propose skill with evals", "create skill proposal"))


@router.get("/skill-proposals/{proposal_id}")
def get_skill_proposal(proposal_id: str):
    try:
        doc = skill_proposals.get_proposal(proposal_id)
    except skill_proposals.SkillProposalError as e:
        raise HTTPException(e.status, _detail(e, "Could not read skill proposal", "get skill proposal"))
    if doc is None:
        raise HTTPException(404, "Skill proposal not found")
    return doc


@router.post("/skill-proposals/{proposal_id}/approve")
def approve_skill_proposal(proposal_id: str, request: Request, body: Any = Body(...)):
    require_session(request)
    proof = require_human(request)
    try:
        revision, proposal_hash, _reason = _proposal_decision_body(body)
        return skill_proposals.approve_proposal(
            proposal_id,
            revision=revision,
            proposal_hash=proposal_hash,
            proof=proof,
        )
    except skill_proposals.SkillProposalError as e:
        raise HTTPException(e.status, _detail(e, "Could not approve skill proposal", "approve skill proposal"))


@router.post("/skill-proposals/{proposal_id}/reject")
def reject_skill_proposal(proposal_id: str, request: Request, body: Any = Body(...)):
    require_session(request)
    proof = require_human(request)
    try:
        revision, proposal_hash, reason = _proposal_decision_body(body)
        return skill_proposals.reject_proposal(
            proposal_id,
            revision=revision,
            proposal_hash=proposal_hash,
            proof=proof,
            reason=reason,
        )
    except skill_proposals.SkillProposalError as e:
        raise HTTPException(e.status, _detail(e, "Could not reject skill proposal", "reject skill proposal"))


@router.get("/skills/{name}")
def get_skill(name: str, request: Request):
    out = skill_store.detail(name, public_only=_member(request))
    if out is None:
        raise HTTPException(404, "Skill not found")
    return out


@router.put("/skills/{name}")
def update_skill(name: str, body: SkillUpdateBody):
    current = skill_store.load(name)
    if current is None:
        raise HTTPException(404, "Skill not found")
    try:
        head = dict(current.head)
        if body.fields is not None and skill_store.visibility_of(current) != "public":
            head["visibility"] = "internal"
        skill = skill_store.update(name, _text_of(body, head), base_version=body.base_version)
    except KeyError:
        raise HTTPException(404, "Skill not found")
    except skill_store.SkillError as e:
        raise HTTPException(400, _detail(e, "Could not save this skill", "update skill"))
    return _shown(skill)


@router.delete("/skills/{name}")
def delete_skill(name: str):
    try:
        skill_store.delete(name)
    except KeyError:
        raise HTTPException(404, "Skill not found")
    except skill_store.SkillInUse as e:
        raise HTTPException(409, _detail(e, "This skill is currently in use", "delete skill"))
    return {"deleted": True, "name": skill_store.stem(name)}


@router.get("/skills/{name}/eval-runs")
def list_skill_eval_runs(name: str, limit: int = 50):
    try:
        return skill_eval_runner.list_runs(name, limit=limit)
    except skill_eval_runner.SkillEvalRunError as e:
        raise HTTPException(e.status, _detail(e, "Could not list skill eval runs", "list skill eval runs"))


@router.post("/skills/{name}/eval-runs")
def run_skill_fixture_eval(name: str, body: Any = Body(...)):
    try:
        return skill_eval_runner.run_fixture_eval(name, body)
    except skill_eval_runner.SkillEvalRunError as e:
        raise HTTPException(e.status, _detail(e, "Could not run fixture skill eval", "run skill fixture eval"))


@router.get("/skills/{name}/eval-runs/{run_id}")
def get_skill_eval_run(name: str, run_id: str):
    try:
        doc = skill_eval_runner.get_run(name, run_id)
    except skill_eval_runner.SkillEvalRunError as e:
        raise HTTPException(e.status, _detail(e, "Could not read skill eval run", "get skill eval run"))
    if doc is None:
        raise HTTPException(404, "Skill eval run not found")
    return doc
