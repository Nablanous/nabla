"""승인형 Skill + Eval 제작 제안 저장소(Free 포함, DB 마이그레이션 없음).

스킬은 Pro 잠금이 아니며(`backend/route_capabilities.py`), 이 모듈은 코어(OSS)에서 Free · Pro 모든 설치가
같은 검증 · 승인 · 영수증 경로로 재사용 스킬과 평가(Eval) 정의를 함께 제안하고 사람의 브라우저 세션 승인 뒤
정본 저장소(`registry/skills/<name>.md`, `registry/evals/<id>.json`)에 커밋한다.

- **제안 단계(`create_proposal`)**: 공개 `skill_store.preview()`(`draft == False`, 비어 있지 않은 `Checks`)와
  `eval_store.validate()`(초안 사유 0건, 1..16개)를 통과한 묶음만 정규화해 `config/skill_proposals/<id>.json` 에
  `status: "pending_approval"` 로 저장한다. 정본 저장소에는 한 바이트도 쓰지 않는다.
- **무결성 · 바인딩 검증(`_verify_stored_proposal_integrity`)**: 승인/거절 직전에 디스크의 실제 저장 페이로드를
  다시 `skill_store.preview()` · `eval_store.validate()` 로 재검증하고 정규 다이제스트를 재계산해
  `proposal_hash` 및 요청의 `(revision, proposal_hash)` 와 대조한다(파일 변조/손상 시 fail-closed).
- **직렬화 · 보상 트랜잭션(`approve_proposal`)**: 정본 잠금 순서 `repository_edit.transaction()`(바깥) →
  제안 파일 락(안쪽) 안에서 충돌 재검증 · 스킬/평가 커밋 · 최종 영수증 저장(`_write_unlocked`)까지
  모두 수행한다. 중간 평가 저장 또는 최종 영수증 저장이 실패하면 같은 Repository 트랜잭션 안에서
  방금 쓴 버전에 조건부로 보상 복구한다.
  - 새로 만든(`create`) 스킬·평가는 방금 쓴 버전과 일치할 때만 삭제한다(`compensation_mode: "exact_delete"`).
  - 기존 평가(`update`)의 보상 복구는 `eval_store.save()` 의 단조 증가 버전 불변식을 지켜 **이전 본문을 새 단조
    버전(`version + 1`)으로 복원**한다(`compensation_mode: "content_restored_monotonic_eval_versions"`,
    `eval_version_monotonic: True`).
  - 단일 호스트 파일 원자적 쓰기와 조건부 보상 계약이며 전원 차단(power-loss) 복구 로그까지 보장하지는 않는다.
- **거절 단계(`reject_proposal`)**: `status: "rejected"` 로 닫고 정본 저장소는 건드리지 않는다.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend import atomic_io, audit, eval_store, filelock, repository_edit, safepath, skill_origin, skill_store, storage

PROPOSAL_ID_RE = re.compile(r"^skp_[0-9a-f]{32}$")
STATUSES = ("pending_approval", "registered", "rejected", "failed")
MODES = ("create", "update")
MAX_EVALS_PER_PROPOSAL = 16
MAX_SUMMARY_CHARS = 500
MAX_REASON_CHARS = 500
LIST_MAX = 200

_TOP_KEYS = frozenset({"skill", "evals", "mode", "base_version", "summary", "source"})
_SKILL_FIELD_KEYS = frozenset({
    "name", "title", "description", "when_to_use", "tools",
    "task", "procedure", "checks", "tags", "visibility",
})
_SKILL_OBJ_KEYS = _SKILL_FIELD_KEYS | frozenset({"content", "fields", "mode", "base_version"})
_EVAL_WRAPPER_KEYS = frozenset({"definition", "mode", "base_version"})
_SOURCE_KEYS = frozenset({"surface", "thread_id", "agent_id"})


class SkillProposalError(ValueError):
    status = 400


class SkillProposalConflict(SkillProposalError):
    status = 409


class SkillProposalMissing(SkillProposalError):
    status = 404


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_link_or_reparse(path: Path) -> bool:
    if not path.exists():
        return False
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _dir() -> Path:
    root = storage.root().resolve()
    config_dir = root / "config"
    folder = config_dir / "skill_proposals"
    for component in (config_dir, folder):
        if _is_link_or_reparse(component):
            raise SkillProposalConflict("The skill proposals folder cannot contain links")
    return folder


def _lock_path() -> Path:
    root = storage.root().resolve()
    folder = _dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = safepath.child(folder, ".lock")
    if path is None or not safepath.inside(root, path) or _is_link_or_reparse(path):
        raise SkillProposalConflict("The skill proposals lock path cannot be used safely")
    return path


def _proposal_path(proposal_id: Any) -> Path:
    if not isinstance(proposal_id, str) or not PROPOSAL_ID_RE.fullmatch(proposal_id):
        raise SkillProposalError("Invalid skill proposal id")
    root = storage.root().resolve()
    folder = _dir()
    path = safepath.child(folder, f"{proposal_id}.json")
    if path is None or not safepath.inside(root, path) or _is_link_or_reparse(path):
        raise SkillProposalError("Invalid skill proposal path")
    return path


def _canonical_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_proposal_digest(skill: dict[str, Any], evals: list[dict[str, Any]]) -> str:
    """실제 실행될 정규화 스킬·평가 본문으로부터 승인 바인딩 다이제스트를 계산한다."""
    payload = {
        "skill": {
            "name": skill.get("name"),
            "mode": skill.get("mode"),
            "base_version": skill.get("base_version"),
            "content": skill.get("content"),
        },
        "evals": [
            {
                "id": e.get("id"),
                "mode": e.get("mode"),
                "base_version": e.get("base_version"),
                "definition": e.get("definition"),
            }
            for e in evals
        ],
    }
    return _canonical_hash(payload)


def _check_mode(raw: Any) -> str:
    mode = "create" if raw is None else raw
    if mode not in MODES:
        raise SkillProposalError("mode must be 'create' or 'update'")
    return str(mode)


def _check_skill_base_version(raw: Any) -> Optional[str]:
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9a-f]{64}", raw.strip()):
        raise SkillProposalError("skill base_version must be a 64-character sha256 hex digest")
    return raw.strip()


def _check_eval_base_version(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise SkillProposalError("eval base_version must be a positive integer")
    return raw


def _normalize_source(raw: Any) -> dict[str, str]:
    if raw is None:
        return {"surface": "api"}
    if not isinstance(raw, dict) or set(raw) - _SOURCE_KEYS:
        raise SkillProposalError("source may only contain surface, thread_id, and agent_id")
    out: dict[str, str] = {}
    for key in ("surface", "thread_id", "agent_id"):
        val = raw.get(key)
        if val is not None:
            if not isinstance(val, str) or len(val.strip()) > 160:
                raise SkillProposalError(f"source.{key} must be a short string")
            if val.strip():
                out[key] = val.strip()
    out.setdefault("surface", "api")
    return out


def _validate_complete_skill_text(text: Any) -> dict[str, Any]:
    """공개 `skill_store.preview()` 로 스킬의 비초안 · 이름 · 명시적 Checks 불변식을 검증한다."""
    try:
        preview = skill_store.preview(text)
    except skill_store.SkillError as exc:
        raise SkillProposalError(str(exc)) from exc
    raw_name = str(preview.get("name") or "").strip()
    name = skill_store.stem(raw_name)
    if not name or not skill_store.NAME_RE.fullmatch(name) or safepath.reserved_device_name(name):
        raise SkillProposalError("Skill name must use 1-64 lowercase letters, digits, or underscores")
    reasons = list(preview.get("reasons") or [])
    if preview.get("draft") is not False or reasons:
        raise SkillProposalError(
            "Skill must be complete (not a draft) before proposing: " + ", ".join(str(r) for r in reasons)
        )
    fields = preview.get("fields") if isinstance(preview.get("fields"), dict) else {}
    if not str(fields.get("checks") or "").strip():
        raise SkillProposalError("Skill must include a non-empty Checks section (## 검증 기준)")
    return preview


def _normalize_skill(raw: Any, *, default_mode: str, default_base_version: Optional[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise SkillProposalError("skill must be a JSON object")
    unknown = set(raw) - _SKILL_OBJ_KEYS
    if unknown:
        raise SkillProposalError(f"Unknown skill fields: {', '.join(sorted(unknown))}")
    mode = _check_mode(raw.get("mode", default_mode))
    base_version = _check_skill_base_version(raw.get("base_version", default_base_version))
    has_content = raw.get("content") is not None
    has_fields_obj = raw.get("fields") is not None
    inline_fields = {k: raw[k] for k in _SKILL_FIELD_KEYS if k in raw and raw[k] is not None}

    if has_content and (has_fields_obj or inline_fields):
        raise SkillProposalError("Provide skill as content or structured fields, not both")
    if has_fields_obj and inline_fields:
        raise SkillProposalError("Provide skill fields either inside 'fields' or directly on 'skill', not both")

    base_head: Optional[dict[str, str]] = None
    if has_content:
        content = raw["content"]
        if not isinstance(content, str) or not content.strip():
            raise SkillProposalError("skill.content must be non-empty Markdown text")
        text = content
    else:
        fields_raw = raw["fields"] if has_fields_obj else inline_fields
        if not isinstance(fields_raw, dict) or not fields_raw:
            raise SkillProposalError("skill requires structured fields or Markdown content")
        unknown_fields = set(fields_raw) - _SKILL_FIELD_KEYS
        if unknown_fields:
            raise SkillProposalError(f"Unknown skill fields: {', '.join(sorted(unknown_fields))}")
        normalized_fields: dict[str, Any] = {}
        for k, v in fields_raw.items():
            if k in ("tags", "tools") and isinstance(v, list):
                if not all(isinstance(item, str) for item in v):
                    raise SkillProposalError(f"skill.{k} items must be strings")
                normalized_fields[k] = ", ".join(item.strip() for item in v if item.strip())
            else:
                normalized_fields[k] = v
        if mode == "update" and isinstance(normalized_fields.get("name"), str):
            existing_skill = skill_store.load(normalized_fields["name"])
            if existing_skill is not None:
                base_head = dict(existing_skill.head)
        try:
            text = skill_store.compose(normalized_fields, base_head)
        except skill_store.SkillError as exc:
            raise SkillProposalError(str(exc)) from exc

    preview = _validate_complete_skill_text(text)
    name = skill_store.stem(str(preview["name"]))
    cleaned = str(preview["content"])
    fields = preview.get("fields") if isinstance(preview.get("fields"), dict) else {}

    existing = skill_store.load(name)
    if mode == "create":
        if existing is not None:
            raise SkillProposalConflict(f"Skill '{name}' already exists")
    else:
        if existing is None:
            raise SkillProposalMissing(f"Skill '{name}' does not exist")
        current_version = skill_store.text_version(existing.text)
        if base_version is not None and base_version != current_version:
            raise SkillProposalConflict(f"Skill '{name}' changed since you opened it (version mismatch)")
        base_version = current_version

    return {
        "name": name,
        "file": str(preview.get("file") or f"{name}.md"),
        "title": str(preview.get("title") or name),
        "description": str(preview.get("description") or ""),
        "when_to_use": str(preview.get("when_to_use") or ""),
        "tools": str(fields.get("tools") or ""),
        "checks": str(fields.get("checks") or ""),
        "visibility": str(preview.get("visibility") or "internal"),
        "tags": list(preview.get("tags") or []),
        "mode": mode,
        "base_version": base_version,
        "content": cleaned,
        "content_hash": skill_store.text_version(cleaned),
    }


def _normalize_eval_item(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise SkillProposalError(f"evals[{index}] must be a JSON object")
    if "definition" in raw:
        unknown = set(raw) - _EVAL_WRAPPER_KEYS
        if unknown:
            raise SkillProposalError(f"Unknown keys on evals[{index}]: {', '.join(sorted(unknown))}")
        definition = raw.get("definition")
        mode = _check_mode(raw.get("mode"))
        base_version = _check_eval_base_version(raw.get("base_version"))
    else:
        mode = _check_mode(raw.get("mode"))
        base_version = _check_eval_base_version(raw.get("base_version"))
        definition = {k: v for k, v in raw.items() if k not in ("mode", "base_version")}

    if not isinstance(definition, dict):
        raise SkillProposalError(f"evals[{index}].definition must be a JSON object")
    doc = copy.deepcopy(definition)
    doc.setdefault("schema_version", 1)
    doc.setdefault("applies_to", "node_output")
    doc.setdefault("version", 0 if mode == "create" else (base_version or 1))

    try:
        validated = eval_store.validate(doc)
    except eval_store.EvalError as exc:
        raise SkillProposalError(f"evals[{index}]: {exc}") from exc

    draft_reasons = eval_store.reasons(validated)
    if draft_reasons:
        raise SkillProposalError(
            f"evals[{index}] ('{validated['id']}') is incomplete: {', '.join(draft_reasons)}"
        )

    eid = validated["id"]
    existing = eval_store.load(eid)
    if mode == "create":
        if existing is not None:
            raise SkillProposalConflict(f"Eval '{eid}' already exists")
    else:
        if existing is None:
            raise SkillProposalMissing(f"Eval '{eid}' does not exist")
        current_ver = int(existing["version"])
        if base_version is not None and base_version != current_ver:
            raise SkillProposalConflict(f"Eval '{eid}' changed since you opened it (version mismatch)")
        base_version = current_ver
        validated["version"] = current_ver

    return {
        "id": eid,
        "display_name": validated["display_name"],
        "kind": validated["kind"],
        "mode": mode,
        "base_version": base_version,
        "definition": validated,
    }


def _normalize_evals(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) == 0:
        raise SkillProposalError("At least one eval definition is required in 'evals'")
    if len(raw) > MAX_EVALS_PER_PROPOSAL:
        raise SkillProposalError(f"At most {MAX_EVALS_PER_PROPOSAL} eval definitions may be proposed at once")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw):
        norm = _normalize_eval_item(item, idx)
        if norm["id"] in seen:
            raise SkillProposalError(f"Duplicate eval id '{norm['id']}' in proposal")
        seen.add(norm["id"])
        out.append(norm)
    return out


def _verify_stored_proposal_integrity(doc: dict[str, Any]) -> str:
    """저장된 제안 파일의 실제 스킬·평가 본문을 재검증하고 정규 다이제스트를 재계산해 변조/손상을 차단한다."""
    skill_spec = doc.get("skill")
    eval_specs = doc.get("evals")
    if not isinstance(skill_spec, dict) or not isinstance(eval_specs, list) or not eval_specs:
        raise SkillProposalConflict("Stored proposal payload is missing skill or eval definitions")
    if len(eval_specs) > MAX_EVALS_PER_PROPOSAL:
        raise SkillProposalConflict("Stored proposal exceeds maximum eval count")
    if skill_spec.get("mode") not in MODES:
        raise SkillProposalConflict("Stored proposal skill mode is invalid")

    try:
        preview = _validate_complete_skill_text(skill_spec.get("content"))
    except SkillProposalError as exc:
        raise SkillProposalConflict(f"Stored proposal skill failed revalidation: {exc}") from exc
    if skill_store.stem(str(preview["name"])) != skill_spec.get("name"):
        raise SkillProposalConflict("Stored proposal skill name does not match its content")

    seen_evals: set[str] = set()
    for idx, ev in enumerate(eval_specs):
        if not isinstance(ev, dict) or ev.get("mode") not in MODES or not isinstance(ev.get("definition"), dict):
            raise SkillProposalConflict(f"Stored proposal evals[{idx}] is malformed")
        try:
            validated = eval_store.validate(ev["definition"])
        except eval_store.EvalError as exc:
            raise SkillProposalConflict(f"Stored proposal evals[{idx}] failed revalidation: {exc}") from exc
        reasons = eval_store.reasons(validated)
        if reasons:
            raise SkillProposalConflict(f"Stored proposal evals[{idx}] is incomplete: {', '.join(reasons)}")
        if validated["id"] != ev.get("id") or validated["id"] in seen_evals:
            raise SkillProposalConflict(f"Stored proposal evals[{idx}] id mismatch or duplicate")
        seen_evals.add(validated["id"])

    computed = compute_proposal_digest(skill_spec, eval_specs)
    if computed != doc.get("proposal_hash"):
        raise SkillProposalConflict("Stored proposal content does not match its recorded proposal_hash")
    return computed


def _public_view(doc: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(doc)
    out.setdefault("validated", True)
    out["evals_defined"] = len(out.get("evals") or [])
    out["evals_executed"] = False
    out.setdefault("review_surface", "Studio › Skills")
    return out


def _read_unlocked(proposal_id: str) -> Optional[dict[str, Any]]:
    path = _proposal_path(proposal_id)
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SkillProposalError("Stored skill proposal cannot be read") from exc
    if not isinstance(doc, dict) or doc.get("id") != proposal_id:
        raise SkillProposalError("Stored skill proposal is malformed")
    return doc


def _write_unlocked(doc: dict[str, Any]) -> dict[str, Any]:
    doc["updated_at"] = _now()
    atomic_io.write_json(_proposal_path(doc["id"]), doc)
    return doc


def create_proposal(body: Any, *, source: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """스킬 + 1개 이상의 Eval 제안을 검증하고 `pending_approval` 로 저장한다. 정본 저장소에는 쓰지 않는다."""
    if not isinstance(body, dict):
        raise SkillProposalError("Proposal body must be a JSON object")
    unknown = set(body) - _TOP_KEYS
    if unknown:
        raise SkillProposalError(f"Unknown proposal fields: {', '.join(sorted(unknown))}")

    default_mode = _check_mode(body.get("mode"))
    default_base_version = _check_skill_base_version(body.get("base_version"))
    summary_raw = body.get("summary")
    if summary_raw is not None and (not isinstance(summary_raw, str) or len(summary_raw.strip()) > MAX_SUMMARY_CHARS):
        raise SkillProposalError(f"summary must be text of at most {MAX_SUMMARY_CHARS} characters")
    summary = summary_raw.strip() if isinstance(summary_raw, str) and summary_raw.strip() else ""
    src = _normalize_source(source if source is not None else body.get("source"))
    # Del의 출처는 설계 도구가 전달한 세션으로만 확인한다.
    if source is None and src["surface"] == "del":
        src = {"surface": "api"}

    # 정본 잠금 순서: repository_edit.transaction() -> skill_proposals._lock_path()
    with repository_edit.transaction(write=False):
        with filelock.exclusive(_lock_path()):
            skill = _normalize_skill(body.get("skill"), default_mode=default_mode, default_base_version=default_base_version)
            evals = _normalize_evals(body.get("evals"))
            proposal_hash = compute_proposal_digest(skill, evals)
            proposal_id = f"skp_{uuid.uuid4().hex}"
            now = _now()
            doc: dict[str, Any] = {
                "schema_version": 1,
                "id": proposal_id,
                "status": "pending_approval",
                "revision": 1,
                "proposal_hash": proposal_hash,
                "validated": True,
                "evals_defined": len(evals),
                "evals_executed": False,
                "summary": summary or f"Register skill '{skill['name']}' with {len(evals)} eval definition(s)",
                "source": src,
                "review_surface": "Studio › Skills",
                "approval_route": f"/api/skill-proposals/{proposal_id}/approve",
                "skill": skill,
                "evals": evals,
                "receipt": None,
                "created_at": now,
                "updated_at": now,
            }
            _write_unlocked(doc)

    audit.record(
        "skill_proposal_created",
        f"Skill proposal created: {skill['name']} (+{len(evals)} evals)",
        decision="pending",
        detail={
            "proposal_id": proposal_id,
            "skill": skill["name"],
            "skill_mode": skill["mode"],
            "eval_ids": [e["id"] for e in evals],
            "surface": src.get("surface"),
        },
    )
    return _public_view(doc)


def get_proposal(proposal_id: str) -> Optional[dict[str, Any]]:
    with filelock.exclusive(_lock_path()):
        doc = _read_unlocked(proposal_id)
        return _public_view(doc) if doc is not None else None


def list_proposals(*, status: Optional[str] = None, limit: int = 50) -> dict[str, Any]:
    if status is not None and status not in STATUSES:
        raise SkillProposalError(f"status must be one of: {', '.join(STATUSES)}")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= LIST_MAX:
        raise SkillProposalError(f"limit must be an integer between 1 and {LIST_MAX}")
    folder = _dir()
    rows: list[dict[str, Any]] = []
    if folder.is_dir():
        with filelock.exclusive(_lock_path()):
            for path in folder.glob("skp_*.json"):
                if _is_link_or_reparse(path):
                    continue
                try:
                    doc = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(doc, dict) or not isinstance(doc.get("id"), str):
                    continue
                if status is not None and doc.get("status") != status:
                    continue
                rows.append(_public_view(doc))
    rows.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
    return {"proposals": rows[:limit]}


def _check_decision_binding(doc: dict[str, Any], revision: Any, proposal_hash: Any) -> str:
    if doc.get("status") != "pending_approval":
        raise SkillProposalConflict(f"Proposal '{doc['id']}' is already {doc.get('status')}")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision != doc.get("revision"):
        raise SkillProposalConflict("Proposal revision does not match the current pending proposal")
    if not isinstance(proposal_hash, str) or proposal_hash != doc.get("proposal_hash"):
        raise SkillProposalConflict("Proposal hash does not match the reviewed proposal")
    verified_digest = _verify_stored_proposal_integrity(doc)
    if verified_digest != proposal_hash:
        raise SkillProposalConflict("Stored proposal digest does not match the reviewed hash")
    return verified_digest


def _rollback_commit(
    *,
    skill_committed: bool,
    skill_name: str,
    skill_mode: str,
    written_skill_version: Optional[str],
    prev_skill_text: Optional[str],
    committed_evals: list[tuple[str, str, Optional[dict[str, Any]], int]],
) -> tuple[list[str], bool]:
    """커밋 또는 최종 영수증 저장 실패 시 방금 쓴 버전에 조건부로 보상 복구한다.

    반환값: `(rollback_problems, eval_version_monotonic)`
    - `create` 항목은 방금 쓴 버전과 일치할 때만 삭제한다.
    - `update` 평가 항목은 `eval_store.publish()` 로 이전 본문을 새 단조 증가 버전(`new_version + 1`)에 복원한다
      (`eval_version_monotonic = True`).
    """
    problems: list[str] = []
    eval_version_monotonic = False
    for eid, mode, prev_doc, new_version in reversed(committed_evals):
        try:
            if mode == "create":
                eval_store.delete(eid, base_version=new_version)
            elif prev_doc is not None:
                restored = dict(prev_doc, version=new_version)
                eval_store.publish(restored, base_version=new_version, create=False)
                eval_version_monotonic = True
        except Exception as exc:  # noqa: BLE001
            problems.append(f"eval '{eid}' compensation failed ({type(exc).__name__})")
    if skill_committed:
        try:
            current = skill_store.load(skill_name)
            current_ver = skill_store.text_version(current.text) if current is not None else None
            if written_skill_version is None or current_ver != written_skill_version:
                problems.append(f"skill '{skill_name}' changed unexpectedly; skipped compensation to avoid clobbering")
            elif skill_mode == "create":
                skill_store.delete(skill_name)
            elif prev_skill_text is not None:
                skill_store.update(skill_name, prev_skill_text, base_version=written_skill_version, author=None)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"skill '{skill_name}' compensation failed ({type(exc).__name__})")
    return problems, eval_version_monotonic


def approve_proposal(
    proposal_id: str,
    *,
    revision: Any,
    proposal_hash: Any,
    proof: dict[str, Any],
) -> dict[str, Any]:
    """사람의 승인(브라우저 세션)으로 제안된 스킬과 평가 정의를 정본 저장소에 커밋하고 영수증을 반환한다.

    `repository_edit.transaction()`(바깥) → 제안 락(안쪽)으로 일반 Studio/Repository 편집과 직렬화하며,
    스킬·평가 커밋뿐 아니라 최종 제안 상태·영수증 기록(`_write_unlocked`)까지 같은 보상 경계 안에서 처리한다.
    """
    with repository_edit.transaction():
        with filelock.exclusive(_lock_path()):
            doc = _read_unlocked(proposal_id)
            if doc is None:
                raise SkillProposalMissing("Skill proposal not found")
            _check_decision_binding(doc, revision, proposal_hash)

            skill_spec = doc["skill"]
            eval_specs = doc["evals"]
            skill_name = skill_spec["name"]
            skill_mode = skill_spec["mode"]

            # 커밋 직전 충돌 재검증 (Repository 트랜잭션 안에서 일반 편집과 직렬화됨)
            existing_skill = skill_store.load(skill_name)
            prev_skill_text: Optional[str] = existing_skill.text if existing_skill is not None else None
            if skill_mode == "create":
                if existing_skill is not None:
                    raise SkillProposalConflict(f"Skill '{skill_name}' already exists")
            else:
                if existing_skill is None:
                    raise SkillProposalMissing(f"Skill '{skill_name}' no longer exists")
                if skill_spec.get("base_version") != skill_store.text_version(existing_skill.text):
                    raise SkillProposalConflict(f"Skill '{skill_name}' changed before approval")

            prev_evals: dict[str, Optional[dict[str, Any]]] = {}
            for ev in eval_specs:
                eid = ev["id"]
                cur = eval_store.load(eid)
                prev_evals[eid] = cur
                if ev["mode"] == "create":
                    if cur is not None:
                        raise SkillProposalConflict(f"Eval '{eid}' already exists")
                else:
                    if cur is None:
                        raise SkillProposalMissing(f"Eval '{eid}' no longer exists")
                    if ev.get("base_version") != int(cur["version"]):
                        raise SkillProposalConflict(f"Eval '{eid}' changed before approval")

            skill_committed = False
            written_skill_version: Optional[str] = None
            committed_evals: list[tuple[str, str, Optional[dict[str, Any]], int]] = []
            in_flight_eval: Optional[dict[str, Any]] = None
            saved_eval_receipts: list[dict[str, Any]] = []
            stage = "skill_commit"
            try:
                if skill_mode == "create":
                    saved_skill = skill_store.create(skill_spec["content"], author=None)
                else:
                    saved_skill = skill_store.update(
                        skill_name,
                        skill_spec["content"],
                        base_version=skill_spec.get("base_version"),
                        author=None,
                    )
                written_skill_version = skill_store.text_version(saved_skill.text)
                skill_committed = True

                stage = "eval_commit"
                for ev in eval_specs:
                    eid = ev["id"]
                    ev_mode = ev["mode"]
                    ev_doc = copy.deepcopy(ev["definition"])
                    flight: dict[str, Any] = {
                        "eid": eid,
                        "mode": ev_mode,
                        "prev": copy.deepcopy(prev_evals[eid]),
                        "intended": None,
                    }
                    in_flight_eval = flight

                    def _record_intended(prepared: dict[str, Any], _flight: dict[str, Any] = flight) -> None:
                        _flight["intended"] = copy.deepcopy(prepared)

                    if ev_mode == "create":
                        ev_doc["version"] = 0
                        saved_ev = eval_store.publish(ev_doc, create=True, on_prepare=_record_intended)
                    else:
                        saved_ev = eval_store.publish(
                            ev_doc,
                            base_version=ev.get("base_version"),
                            create=False,
                            on_prepare=_record_intended,
                        )
                    new_ver = int(saved_ev["version"])
                    committed_evals.append((eid, ev_mode, prev_evals[eid], new_ver))
                    in_flight_eval = None
                    saved_eval_receipts.append({
                        "id": saved_ev["id"],
                        "version": new_ver,
                        "kind": saved_ev["kind"],
                        "mode": ev_mode,
                    })

                stage = "proposal_finalize"
                receipt = {
                    "skill": {
                        "name": saved_skill.name,
                        "file": saved_skill.file,
                        "version": written_skill_version,
                        "mode": skill_mode,
                    },
                    "evals": saved_eval_receipts,
                }
                finalized = copy.deepcopy(doc)
                finalized["status"] = "registered"
                finalized["approved_at"] = _now()
                finalized["approved_by"] = audit.actor(proof)
                finalized["receipt"] = receipt
                finalized["evals_executed"] = False
                _write_unlocked(finalized)
                doc = finalized
            except Exception as exc:  # noqa: BLE001
                pre_rollback_problems: list[str] = []
                if in_flight_eval is not None:
                    if_eid = in_flight_eval["eid"]
                    if_mode = in_flight_eval["mode"]
                    if_prev = in_flight_eval["prev"]
                    if_intended = in_flight_eval["intended"]
                    try:
                        observed = eval_store.load(if_eid)
                    except Exception as probe_exc:  # noqa: BLE001
                        pre_rollback_problems.append(
                            f"eval '{if_eid}' post-failure state could not be verified ({type(probe_exc).__name__}); "
                            "cannot confirm rollback"
                        )
                    else:
                        if if_mode == "create" and observed is None:
                            pass  # 발행 전 실패 확인 — 보상 불필요
                        elif if_mode == "update" and observed is not None and if_prev is not None and observed == if_prev:
                            pass  # 이전 원형과 바이트·버전 일치 — 발행 전 실패 확인
                        elif if_intended is not None and observed is not None and observed == if_intended:
                            # 의도된 정규화 정의·버전과 정확히 일치할 때만 방금 발행한 것으로 보고 조건부 보상한다
                            committed_evals.append((if_eid, if_mode, if_prev, int(if_intended["version"])))
                        else:
                            pre_rollback_problems.append(
                                f"eval '{if_eid}' observed state does not match preimage or intended publication; "
                                "skipped compensation to avoid clobbering (cannot confirm rollback)"
                            )
                rollback_problems, eval_version_monotonic = _rollback_commit(
                    skill_committed=skill_committed,
                    skill_name=skill_name,
                    skill_mode=skill_mode,
                    written_skill_version=written_skill_version,
                    prev_skill_text=prev_skill_text,
                    committed_evals=committed_evals,
                )
                rollback_problems = [*pre_rollback_problems, *rollback_problems]
                compensation_mode = (
                    "content_restored_monotonic_eval_versions"
                    if eval_version_monotonic
                    else "exact_delete_or_restore"
                )
                failure_info = {
                    "stage": stage,
                    "message": str(exc) or type(exc).__name__,
                    "rolled_back": not rollback_problems,
                    "compensation_mode": compensation_mode,
                    "eval_version_monotonic": eval_version_monotonic,
                    "rollback_problems": rollback_problems,
                }
                disposition_persisted = True
                failed_doc = copy.deepcopy(doc)
                failed_doc["status"] = "failed"
                failed_doc["receipt"] = None
                failed_doc["failure"] = failure_info
                try:
                    _write_unlocked(failed_doc)
                except Exception:  # noqa: BLE001
                    disposition_persisted = False

                audit.record(
                    "skill_proposal_failed",
                    f"Skill proposal commit failed ({stage}): {skill_name}",
                    actor=audit.actor(proof),
                    decision="failed",
                    detail={
                        "proposal_id": proposal_id,
                        "stage": stage,
                        "rolled_back": not rollback_problems,
                        "eval_version_monotonic": eval_version_monotonic,
                        "disposition_persisted": disposition_persisted,
                    },
                )
                if isinstance(exc, (skill_store.SkillExists, eval_store.EvalConflict, repository_edit.DocumentConflict)):
                    raise SkillProposalConflict(str(exc)) from exc
                if isinstance(exc, (skill_store.SkillError, eval_store.EvalError)):
                    raise SkillProposalError(str(exc)) from exc
                raise SkillProposalConflict(
                    f"Commit failed at {stage} ({type(exc).__name__}); "
                    f"rolled_back={not rollback_problems}, disposition_persisted={disposition_persisted}"
                ) from exc

            # 최종 영수증이 남아야 작성자를 기록한다. 보상 복구 때는 이전 기록을 그대로 쓴다.
            source = doc.get("source") or {}
            author = (skill_origin.DESIGN if source.get("surface") == "del" and source.get("agent_id") == "del"
                      else skill_origin.Author("user", "proposal"))
            skill_origin.record(skill_name, written_skill_version, author, previous=skill_spec.get("base_version"))

    audit.record(
        "skill_proposal_approved",
        f"Skill registered with evals: {skill_name}",
        actor=audit.actor(proof),
        decision="allowed",
        detail={
            "proposal_id": proposal_id,
            "skill": skill_name,
            "eval_ids": [e["id"] for e in saved_eval_receipts],
        },
    )
    return _public_view(doc)


def reject_proposal(
    proposal_id: str,
    *,
    revision: Any,
    proposal_hash: Any,
    proof: dict[str, Any],
    reason: Optional[str] = None,
) -> dict[str, Any]:
    """사람이 제안을 거절한다. 정본 저장소에는 아무것도 쓰지 않는다."""
    if reason is not None and (not isinstance(reason, str) or len(reason.strip()) > MAX_REASON_CHARS):
        raise SkillProposalError(f"reason must be text of at most {MAX_REASON_CHARS} characters")
    with filelock.exclusive(_lock_path()):
        doc = _read_unlocked(proposal_id)
        if doc is None:
            raise SkillProposalMissing("Skill proposal not found")
        _check_decision_binding(doc, revision, proposal_hash)
        doc["status"] = "rejected"
        doc["rejected_at"] = _now()
        doc["rejected_by"] = audit.actor(proof)
        if isinstance(reason, str) and reason.strip():
            doc["rejection_reason"] = reason.strip()
        _write_unlocked(doc)

    audit.record(
        "skill_proposal_rejected",
        f"Skill proposal rejected: {doc['skill']['name']}",
        actor=audit.actor(proof),
        decision="denied",
        detail={"proposal_id": proposal_id, "skill": doc["skill"]["name"]},
    )
    return _public_view(doc)
