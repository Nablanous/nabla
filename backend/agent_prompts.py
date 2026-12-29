"""로스터 에이전트의 시스템 프롬프트 — 그 에이전트의 soul 파일(`registry/souls/<이름>.md`)을 읽고 고친다.

Nabla 에서 로스터 에이전트의 시스템 프롬프트는 soul 이다: `harness.soul`(파일 이름) → `roster.node_overlay` → 노드 `soul` →
`prompt_composer._role_sections` 가 `registry/souls/<이름>` 을 8,000자까지 읽어 그 에이전트의 Chat 턴 · 팀 노드 · handoff 의 역할 자산에
싣는다(Nabla 러너의 에이전트 단독 턴도 `runs_api._agent_solo_structure` 의 `agent_ref` 노드라 평탄화가 soul 을 얹는다). 채팅 엔진의 Chat(D651)에서는
특화 에이전트만 싣는다 — 오버레이(`chat_engine.overlay` 의 soul)가 얹고, 기본 에이전트는 엔진이 자기 기본 instance 로 돌려 싣지 않는다(화면의 안내 줄
`lib/agentDetail.js` 의 `promptHint` 가 그렇게 말한다, D662 4). 싣지 않는 턴은 `/` 명령(`cli_command` 라 raw, D533) · Del 턴(`soul: None`) ·
raw 에이전트(`harness.raw`)의 단일 노드 턴 · 에이전트 없이 모델만 고른 단일 모드(`single.py` 의 raw)다.

쓰기는 copy-on-write 다.
- 이 에이전트의 파일은 `registry/souls/<id>.md`(`agent_specs.soul_path`) 하나다. 가리키는 파일이 그것이면 제자리에서 고치고, 비었거나
  다른(공용) 파일을 가리키면 `<id>.md` 에 쓴 뒤 `harness.soul` 을 바꿔 저장한다. 공용 파일은 고치지 않는다.
- `<id>.md` 가 이미 있는데 이 에이전트가 가리키지 않으면 다른 에이전트나 팀 노드가 그 파일을 쓰는지 본다 — 쓰면 덮지 않고 거절하고,
  아무도 안 쓰면(지운 에이전트가 남긴 파일) 이 에이전트의 것으로 가져온다. Del 의 설계 길(`platform_api._save_agent`)은 같은 자리에서
  늘 거절한다 — 여기서는 지웠다 다시 들인 CLI 에이전트가 프롬프트를 영영 못 쓰게 되지 않도록 쓰는 쪽이 있을 때만 거절한다.
- 빈 글은 `harness.soul` 만 지운다. 자기 파일이었다면 그 판을 로컬 상태에 남겨 등록을 지울 때 다시 확인한다.
- 문서 저장은 `roster.save_agent` 를 지난다(검증 · 계정 등록 · 불변식). 문서 저장이 거절되면 이 요청이 쓴 파일만 앞 상태로 되돌린다.
- 가용성 캐시는 비우지 않는다 — 프롬프트는 고를 수 있는 에이전트를 바꾸지 않는다.

Studio 의 하네스 폼이 지은 편(`roster.is_studio_form`)의 지시문은 soul 이 아니라 그 폼의 것이다(실행 때 그 하네스의 설정으로 간다). 여기서는 그 글을 읽기 전용으로 보이고
고치는 곳(`Edit`)을 말한다. 그 폼을 모르던 때 이 칸에 적어 둔 soul 이 있으면 그것은 전처럼 고치고 지울 수 있다.

판(`version`)은 `[파일 이름, 글]` 의 sha256 이다 — 가리키는 파일만 바뀌어도 판이 바뀐다. 쓰기는 한 `repository_edit.transaction`
안에서 문서를 다시 읽어 판을 대조하고, 어긋나면 409(`DocumentConflict`)다. 거절 문장은 화면에 그대로 뜨는 영어다.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterator, Optional

from backend import agent_specs, atomic_io, repository_edit, roster, safepath, storage

LIMIT = 8000            # `prompt_composer.REGISTRY_FILE_CAP` — 그보다 긴 soul 은 실행이 잘라 읽는다


class PromptError(ValueError):
    """사람이 고칠 수 있는 거절(400). 메시지는 화면에 그대로 뜬다."""


def _harness(doc: dict[str, Any]) -> dict[str, Any]:
    return doc["harness"] if isinstance(doc.get("harness"), dict) else {}


# 여기서 고칠 수 없는 에이전트와 그 까닭 — 위의 줄이 먼저다
_REFUSALS = (
    (lambda doc: doc.get("schema") == roster.SPEC_VERSION, "Agents built in Studio can't be changed on this version"),
    (lambda doc: doc.get("runtime") == "dsh", "Its prompt is part of its build. Rebuild the agent in Studio to change it."),
    (lambda doc: bool(_harness(doc).get("raw")), "This agent sends messages as they are, so it has no system prompt"),
    (lambda doc: doc.get("source") != roster.USER_SOURCE, "Built-in agent — not editable here"),
)


FORM_REASON = "These instructions are part of its Studio settings. Choose Edit to change them."


def _form_text(doc: dict[str, Any]) -> Optional[str]:
    """Studio 의 폼에 적은 지시문. 그 폼이 지은 편이 아니거나 제 soul 을 따로 가졌으면 None."""
    if not roster.is_studio_form(doc) or (doc.get("runtime") != "dsh" and _soul_name(doc)):
        return None
    from backend import studio_harness_builders          # 지연 - 하네스 열의 표를 읽는 큰 모듈이다

    return _normalize((studio_harness_builders.get_spec(doc["id"]) or {}).get("instructions") or "")


def _soul_name(doc: dict[str, Any]) -> Optional[str]:
    soul = _harness(doc).get("soul")
    return soul if isinstance(soul, str) and soul else None


def _normalize(text: str) -> str:
    """화면의 입력칸과 같은 글 — BOM · CRLF 를 걷고 끝의 빈 줄을 뗀다(파일에는 줄바꿈 하나를 붙여 쓴다)."""
    return text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


def _read_soul(name: Optional[str]) -> str:
    path = safepath.child(agent_specs.souls_dir(), name) if name else None
    try:
        return _normalize(atomic_io.read_text(path)) if path is not None and path.is_file() else ""
    except (OSError, UnicodeDecodeError):
        return ""


def _version(file: Optional[str], text: str) -> str:
    return hashlib.sha256(json.dumps([file, text], ensure_ascii=False).encode("utf-8")).hexdigest()


def view(doc: dict[str, Any]) -> dict[str, Any]:
    """화면이 받는 모양. dsh 에이전트의 페르소나는 빌드한 하네스 파일에 구워져 있어 soul 이 없다."""
    form = _form_text(doc)
    reason = FORM_REASON if form is not None else next((why for refused, why in _REFUSALS if refused(doc)), None)
    file = None if doc.get("runtime") == "dsh" else _soul_name(doc)
    text = _read_soul(file) if form is None else form
    return {"agent_id": doc["id"], "editable": reason is None, "reason": reason, "file": file, "text": text,
            "limit": LIMIT, "version": _version(file, text)}


def read(agent_id: str) -> dict[str, Any]:
    doc = roster.get_agent(agent_id)
    if doc is None:
        raise LookupError(agent_id)
    return view(doc)


def save(agent_id: str, text: Any, base_version: Any) -> dict[str, Any]:
    """글을 저장하고 새 모양을 돌려준다. 빈 글은 지우기다. 없는 에이전트는 LookupError(404)."""
    if not isinstance(text, str) or not isinstance(base_version, str):
        raise PromptError("Send the prompt as text together with the base_version you opened")
    with repository_edit.transaction():
        doc = roster.get_agent(agent_id)
        if doc is None:
            raise LookupError(agent_id)
        current = view(doc)
        if base_version != current["version"]:
            raise repository_edit.DocumentConflict("This prompt changed since you opened it. Reload it and try again.")
        text = checked_text(current, text)
        if text.strip():
            _write_own(doc, text)
        elif current["file"] is not None:
            _point(doc, None)
        return view(roster.get_agent(agent_id))


def checked_text(current: dict[str, Any], text: str) -> str:
    if not current["editable"]:
        raise PromptError(current["reason"])
    text = _normalize(text)
    if len(text) > LIMIT:
        raise PromptError("The system prompt is limited to 8,000 characters")
    problems = agent_specs._text_problems("System prompt", text)
    if problems:
        raise PromptError("; ".join(problems))
    return text if text.strip() else ""


def save_with_agent(doc: dict[str, Any], text: str, version: str) -> None:
    """카드의 한 줄은 지침과 나머지 칸을 한 번에 저장한다. 문서가 거절되면 지침도 돌아간다."""
    if text:
        _write_own(doc, text, version=version)
    else:
        _point(doc, None, version=version)


def _point(doc: dict[str, Any], name: Optional[str], *, version: str | None = None) -> None:
    """`harness.soul` 만 바꿔 저장한다(없애려면 None)."""
    harness = {key: value for key, value in _harness(doc).items() if key != "soul"}
    if name:
        harness["soul"] = name
    roster.save_agent({**doc, "harness": harness}, base_version=version or repository_edit.version_of(doc))


def _write_own(doc: dict[str, Any], text: str, *, version: str | None = None) -> None:
    agent_id = doc["id"]
    own_name = f"{agent_id}.md"
    own = agent_specs.soul_path(agent_id)
    if own is None:
        raise PromptError("This agent's id can't name a prompt file")
    if version is None and _soul_name(doc) == own_name:
        atomic_io.write_text(own, text + "\n")
        return
    before = own.read_bytes() if own.is_file() else None
    if before is not None and _used_elsewhere(own_name, agent_id):
        raise PromptError("Another agent or team already uses a prompt file named after this agent")
    atomic_io.write_text(own, text + "\n")
    try:
        _point(doc, own_name, version=version)
    except BaseException:
        # 문서는 여전히 앞 파일을 가리킨다 — 이 요청이 쓴 것만 되돌린다(없던 파일은 지우고, 가져오려던 파일은 원래 바이트로)
        if before is None:
            atomic_io.unlink(own, missing_ok=True)
        else:
            atomic_io.write_bytes(own, before)
        raise


def _used_elsewhere(name: str, agent_id: str) -> bool:
    """이 에이전트 밖에서 `name` 을 soul 로 쓰는 에이전트나 팀 노드가 있는가 — 파일 이름은 파일 시스템의 규칙으로 견준다."""
    key = os.path.normcase(name)
    if any(os.path.normcase(_soul_name(other) or "") == key for other in roster.list_agents() if other.get("id") != agent_id):
        return True
    for folder in (storage.structures_dir() / "generated", storage.structures_dir()):
        for path in sorted(folder.glob("*.json")):
            team = storage._structure_file(path)
            for node in repository_edit.nodes_of(team) if team else []:
                if isinstance(node, dict) and isinstance(node.get("soul"), str) and os.path.normcase(node["soul"]) == key:
                    return True
    return False


def own_stamp(agent_id: str) -> list[int] | None:
    """지침을 비운 뒤 덮어쓰거나 바꾼 파일은 지우지 않는다. 파일의 글은 상태에 옮기지 않는다."""
    own = agent_specs.soul_path(agent_id)
    if own is None or not safepath.inside(storage.registry_dir(), own) or own.is_symlink() or not own.is_file():
        return None
    stat = own.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def _entries(folder: Path) -> list[os.DirEntry]:
    # glob 은 폴더를 읽지 못해도 빈 목록이 된다. 지울 때는 없는 폴더만 비었다고 본다.
    try:
        with os.scandir(folder) as entries:
            return list(entries)
    except FileNotFoundError:
        return []


def _definitions(folder: Path) -> list[Path]:
    return [Path(p.path) for p in _entries(folder) if os.path.normcase(p.name).endswith(".json")]


def _running_teams() -> Iterator[dict | None]:
    """첫 하트비트 전의 실행도 본다. 화면의 목록은 끝난 폴더를 기억하고 죽은 실행을 닫기도 해서 쓰지 않는다."""
    from backend import run_recovery

    runs = storage.runs_dir()
    for day in _entries(runs):
        if not day.is_dir(follow_symlinks=False):
            continue
        for entry in _entries(Path(day.path)):
            if not os.path.normcase(entry.name).startswith("run_") or not entry.is_dir(follow_symlinks=False):
                continue
            if os.path.exists(os.path.join(entry.path, "run.json")):
                continue
            folder = Path(entry.path)
            launch = folder / run_recovery.LAUNCH_FILE
            if not launch.exists() and not (folder / "live.json").exists():
                continue
            if not safepath.inside(runs, launch) or not safepath.inside(runs, folder / "live.json"):
                raise ValueError("Cannot check a running team")
            if run_recovery.owner_alive(folder) is not False:
                doc = storage._read_json(launch)
                yield doc.get("structure") if isinstance(doc, dict) else None


def _in_use(agent_id: str, name: str) -> bool:
    """삭제 전용 검사. 목록에서 빠지는 깨진 파일, 같은 id 에 가려진 팀과 실행 중인 사본까지 본다."""
    from backend import chat_engine
    from backend.accounts import store as accounts

    for folder in (roster.roster_dir(), accounts.directory()):
        for path in _definitions(folder):
            if folder == roster.roster_dir() and path.stem == agent_id:
                continue
            if path.is_symlink():
                return True
            doc = storage._read_json(path)
            if (not isinstance(doc, dict) or doc.get("id") != path.stem
                    or doc.get("harness") is not None and not isinstance(doc["harness"], dict)
                    or chat_engine.agent_uses_soul(doc, name)):
                return True

    def uses(team: Any) -> bool:
        if not isinstance(team, dict) or not storage.graph_readable(team.get("graph")):
            return True
        return any(isinstance(node.get("soul"), str) and node["soul"].casefold() == name.casefold()
                   for node in repository_edit.nodes_of(team))

    for folder in (storage.structures_dir(), storage.structures_dir() / "generated"):
        if any(path.is_symlink() or uses(storage._structure_file(path)) for path in _definitions(folder)):
            return True
    return any(uses(team) for team in _running_teams())


def removable(doc: dict, *, state: bytes | None = None) -> Path | None:
    """확인 창과 실제 삭제가 함께 묻는다. 자기 파일이고 다른 쓰임이 없음을 확인할 때만 돌려준다."""
    aid = doc["id"]
    try:
        own = agent_specs.soul_path(aid)
        if own is None or (stamp := own_stamp(aid)) is None:
            return None
        if _soul_name(doc) != own.name:
            if _soul_name(doc) or (path := roster.state_path(aid)) is None:
                return None
            saved = json.loads(state if state is not None else atomic_io.read_text(path))
            if not isinstance(saved, dict) or saved.get("cleared_prompt") != stamp:
                return None
        return None if _in_use(aid, own.name) else own
    except (OSError, ValueError, RecursionError):
        return None
