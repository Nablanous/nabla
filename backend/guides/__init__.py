"""제품 내장 운영 안내서(`backend/guides/`) — `nabla_orchestration` 커널·참고편 읽기 및 발견용 스텁 생성(OR6 · D174)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from backend.version import app_version

GUIDE_ALIASES: dict[str, str] = {
    "orchestration": "orchestration",
    "nabla_orchestration": "orchestration",
    "nabla-orchestration": "orchestration",
    "memory": "memory",
    "nabla_memory": "memory",
    "nabla-memory": "memory",
    "routines": "routines",
    "nabla_routines": "routines",
    "nabla-routines": "routines",
}

ORCHESTRATION_REFERENCES: tuple[str, ...] = (
    "routing",
    "modes",
    "delegation",
    "review",
    "recovery",
    "teams",
    "swarm",
)

#: 옛 참고편 이름(D501) - 에이전트 팀이 팀이 되기 전의 `get_guide` 참고편 이름을 받는다
REFERENCE_ALIASES: dict[str, str] = {"squads": "teams"}

_SLUG_RE = re.compile(r"^[a-z0-9_-]{1,64}$")


def guides_root() -> Path:
    return Path(__file__).resolve().parent


def own_root() -> Path:
    """우리만의 안내서(D807) - 우리만의 엔진들을 쓰는 법을 적은 빌더 스킬이라 공개판에 없다. 같은 이름의 기본판이 `skills/` 에 있으면 엔진이 있는 판에서는 이쪽을 읽는다."""
    return guides_root() / "own"


def read_guide(name: str = "orchestration", reference: Optional[str] = None) -> dict[str, Any]:
    """`get_guide` 의 정본 읽기 함수 — 앱 판 번호(`version`), 커널(`content`)과 참고편 목록(`references`) 또는 개별 참고편 본문을 돌려준다."""
    raw_name = str(name or "orchestration").strip() or "orchestration"
    slug = GUIDE_ALIASES.get(raw_name, raw_name)
    if not _SLUG_RE.fullmatch(slug):
        raise ValueError("Unknown guide name")
    version = app_version()
    guide_dir = guides_root() / slug
    kernel_file = guide_dir / "kernel.md"
    if kernel_file.is_file():
        if reference is not None and str(reference).strip() != "":
            ref_name = str(reference).strip()
            if not _SLUG_RE.fullmatch(ref_name):
                raise ValueError("Unknown guide reference")
            ref_name = REFERENCE_ALIASES.get(ref_name, ref_name)
            ref_file = guide_dir / "refs" / f"{ref_name}.md"
            if not ref_file.is_file():
                return {
                    "name": raw_name,
                    "version": version,
                    "reference": ref_name,
                    "available": False,
                    "status": "not_available_yet",
                    "message": "not available yet",
                }
            return {
                "name": raw_name,
                "version": version,
                "reference": ref_name,
                "available": True,
                "status": "ok",
                "content": ref_file.read_text(encoding="utf-8"),
            }
        refs_dir = guide_dir / "refs"
        refs = sorted(p.stem for p in refs_dir.glob("*.md")) if refs_dir.is_dir() else []
        return {
            "name": raw_name,
            "version": version,
            "available": True,
            "status": "ok",
            "content": kernel_file.read_text(encoding="utf-8"),
            "references": refs,
        }
    out: dict[str, Any] = {
        "name": raw_name,
        "version": version,
        "available": False,
        "status": "not_available_yet",
        "message": "not available yet",
    }
    if reference is not None:
        out["reference"] = reference
    return out


def stub_text() -> str:
    """외부 에이전트 자신의 스킬 폴더(`nabla-orchestration/SKILL.md`)나 지시문에 사람이 붙여 넣을 짧은 발견용 스텁."""
    refs = ", ".join(ORCHESTRATION_REFERENCES)
    lines = [
        "---",
        "name: nabla-orchestration",
        "description: Nabla agent pool routing, usage-aware model selection, and task delegation over MCP (nabla_orchestration).",
        "---",
        "",
        "# Nabla Orchestration (nabla-orchestration)",
        "",
        "Paste this file into your agent's skill folder as `nabla-orchestration/SKILL.md` (kept separate from `orchestration`) or into its instructions.",
        f"Target Nabla version: {app_version()}",
        "",
        "## Read the version-matched guide first",
        "",
        "Before choosing an agent, model, effort, or workflow, call the MCP tool `get_guide` to load the guide that matches the running Nabla server:",
        "",
        '- Kernel (always read first): `get_guide(name="orchestration")`',
        f'- Reference chapters (read when needed: {refs}): `get_guide(name="orchestration", reference="<name>")`',
        "",
        "## Core MCP workflow",
        "",
        "1. Inspect available agents, current usage/capacity, and workspaces with `list_agents` or `get_agent_profile`.",
        "2. Ask the deterministic router for a plan with `recommend_route(task_kind=..., needs=..., prefer=...)`.",
        "3. Before starting several agents at once, call `get_system_load` and start at most `can_start`. Nabla sets no fixed limit on terminals.",
        "   Delegate with `delegate_task(request_id=..., task=..., plan_id=...)` (plus `member` for `swarm` or `team_id` for `team`).",
        "   For many independent pieces, delegate one swarm team instead: Nabla splits the work, spreads it over the owner's accounts and merges it (reference `swarm`).",
        "4. Poll `get_task` with increasing intervals (`waiting` is a healthy human approval gate, not a failure).",
        "5. For independent verification, call `recommend_route(task_kind=\"verification\", review_of=\"<author-agent-id>\")` so another maker reviews the work.",
        "6. Close every terminal you opened with `terminal_close` when its work is done. Nabla never closes a live terminal by time.",
        "",
        "## Local MCP connection setup",
        "",
        "Create a local connection with `--orchestrate` enabled and start the stdio bridge:",
        "",
        "```bash",
        "nabla connections add <connection-id> --kind local --agent codex --agent claude --workspace-root work=<path> --max-permission edits --orchestrate",
        "nabla mcp --connection <connection-id>",
        "```",
    ]
    return "\n".join(lines) + "\n"
