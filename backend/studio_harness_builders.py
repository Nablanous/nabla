"""Studio 다중 하네스 에이전트 빌더 — 설치된 CLI 하네스의 내부 설정을 구성해 에이전트를 만들고 Nabla 에 자동 등록한다.

지원 하네스(모두 실측된 공식 CLI 플래그 · 파일 규약만 사용, 미확인 플래그 · 셸 보간 0):
- `dsh`: DeepSeek Harness (기존 `backend/harness.py` · `dsh_presets.py` 위임)
- `hermes`: Hermes 네이티브 프로필(`hermes profile create` + `SOUL.md` + `config.yaml` + 선택적 Personal Agent MCP 자동 연결)
- `claude`: Claude Code (`--append-system-prompt-file` / `--system-prompt-file`, `--model`, `--effort`, `--permission-mode`, 도구 규칙, `--mcp-config`)
- `codex`: Codex (`codex exec`, `--sandbox`, `-m`, `-c model_reasoning_effort`, `-c web_search`, 서브에이전트 · 팬아웃 제어, 지침 파일)
- `opencode`: OpenCode (`OPENCODE_CONFIG_CONTENT` 인라인 에이전트 정의 · 11개 도구 권한 · `--pure` · MCP)
- `kimi`: Kimi Code (`--agent-file` Markdown 정의 · 도구 허용/차단 · `KIMI_MODEL_THINKING_EFFORT` · 팬아웃 제어)
- `grok`: Grok (`--system-prompt-file` / `--rules` · `--permission-mode` · 도구 허용/차단 · 웹/서브에이전트/메모리 스위치)
- `gemini`: Gemini CLI (`GEMINI_SYSTEM_MD` · `--approval-mode` · `-e` 확장 · `--allowed-mcp-server-names`)
- `pi`: Pi (`--append-system-prompt` / `--system-prompt` · `--provider` · `--model` · `--thinking` · 도구/확장/MCP/스킬 스위치)
- `prime-agent`: Prime Agent (`--provider` · `--model` · `--thinking` · 도구/확장/자율 실행 스위치 · 시스템 프롬프트)

보안 · 안정성 불변식:
- 코어 독립(D663): `backend.mcp` 를 맨 위에서 import 하지 않는다(`optional_modules.present` 지연 조회).
- 비밀값은 추적 파일(`registry/`)에 절대 쓰지 않는다(`skill_store.warnings_in` 검사 · MCP `secret_env` 제외).
- 모든 쓰기는 `repository_edit.transaction` + `ExitStack` 롤백으로 원자적으로 처리한다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import yaml

from backend import (
    agent_ids,
    agent_installers,
    atomic_io,
    harness as dsh_harness,
    harness_capabilities,
    harness_catalog,
    hostpath,
    optional_modules,
    repository_edit,
    roster,
    safepath,
    skill_store,
    storage,
)
from backend.default_model import AGENT_DEFAULT
from backend.executor.adapters.cli_common import clean_env, run_sync
from backend.executor.adapters.grok_cli import (
    NO_FANOUT_ENV as GROK_NO_FANOUT_ENV,
    SCHEDULER_TOOLS as GROK_SCHEDULER_TOOLS,
    edits_args as grok_edits_args,
    plan_args as grok_plan_args,
)
from backend.executor.adapters.isolation import grok_binary

HARNESS_DIRNAME = "harness"
_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_./:@+-]{1,120}$")
_SHORT_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_TOOL_TOKEN_RE = re.compile(r"^[A-Za-z0-9_*:+/-]{1,64}$")
_PERSONA_CAP = 8000
_INLINE_PERSONA = 3000                          # 이보다 긴 지시는 명령줄에 글로 싣지 않고 파일로 준다
_MAX_SKILLS = 3
_HERMES_CREATE_TIMEOUT_S = 30.0

# ── 하네스별 실측된 허용 옵션 표(화면 · 검증 단일 정본) ─────────────────────────────
HERMES_TOOLSETS: tuple[str, ...] = (
    "web",
    "browser",
    "terminal",
    "file",
    "code_execution",
    "vision",
    "image_gen",
    "tts",
    "skills",
    "todo",
    "memory",
    "session_search",
    "clarify",
    "delegation",
    "cronjob",
    "computer_use",
)
HERMES_DEFAULT_TOOLSETS: tuple[str, ...] = (
    "web",
    "terminal",
    "file",
    "code_execution",
    "skills",
    "todo",
    "memory",
    "session_search",
)
CLAUDE_TOOLS: tuple[str, ...] = (
    "Read",
    "Glob",
    "Grep",
    "Edit",
    "Write",
    "Bash",
    "WebSearch",
    "WebFetch",
    "Agent",
    "Workflow",
    "NotebookEdit",
    "TodoWrite",
)
CLAUDE_PERMISSIONS: tuple[str, ...] = (
    "default",
    "acceptEdits",
    "auto",
    "dontAsk",
    "plan",
    "bypassPermissions",
)
CLAUDE_EFFORTS: tuple[str, ...] = ("", "low", "medium", "high", "xhigh", "max")
CODEX_SANDBOXES: tuple[str, ...] = ("read-only", "workspace-write", "danger-full-access")
CODEX_EFFORTS: tuple[str, ...] = ("", "low", "medium", "high", "xhigh", "max")
CODEX_WEB_SEARCH: tuple[str, ...] = ("default", "disabled", "cached", "live")
OPENCODE_MODES: tuple[str, ...] = ("primary", "all", "subagent")
OPENCODE_VARIANTS: tuple[str, ...] = ("", "low", "medium", "high", "max")
OPENCODE_TOOLS: tuple[str, ...] = (
    "bash",
    "read",
    "edit",
    "glob",
    "grep",
    "webfetch",
    "task",
    "todowrite",
    "websearch",
    "lsp",
    "skill",
)
OPENCODE_PERM_VALUES: tuple[str, ...] = ("allow", "ask", "deny")
KIMI_TOOLS: tuple[str, ...] = (
    "Read",
    "Grep",
    "Glob",
    "Write",
    "Edit",
    "Bash",
    "ReadMediaFile",
    "WebSearch",
    "FetchURL",
    "TodoList",
    "Agent",
    "AgentSwarm",
)
KIMI_PERMISSIONS: tuple[str, ...] = ("default", "yolo", "auto")
KIMI_EFFORTS: tuple[str, ...] = ("", "low", "high", "max")
GROK_TOOLS: tuple[str, ...] = (
    "read_file",
    "grep",
    "list_dir",
    "write",
    "search_replace",
    "run_terminal_command",
    "web_search",
    "web_fetch",
)
GROK_PERMISSIONS: tuple[str, ...] = (
    "default",
    "acceptEdits",
    "auto",
    "dontAsk",
    "bypassPermissions",
    "plan",
)
GROK_EFFORTS: tuple[str, ...] = ("", "low", "high")
GEMINI_APPROVAL_MODES: tuple[str, ...] = ("default", "auto_edit", "yolo")
PI_THINKING_LEVELS: tuple[str, ...] = ("", "off", "minimal", "low", "medium", "high", "xhigh", "max")
PROMPT_MODES: tuple[str, ...] = ("append", "replace")


HARNESS_SPECS: tuple[dict[str, Any], ...] = (
    {
        "id": "dsh",
        "name": "DeepSeek Harness",
        "command": "dsh",
        "kind": "dsh_builder",
        "tagline": "Presets, 80+ plugin toggles, permissions, knowledge & MCP",
        "catalog_harness": "dsh",
    },
    {
        "id": "hermes",
        "name": "Hermes",
        "command": "hermes",
        "kind": "hermes_profile",
        "tagline": "Native Hermes profile, SOUL.md, toolsets & automatic Personal Agent link",
        "catalog_harness": "hermes",
    },
    {
        "id": "claude",
        "name": "Claude Code",
        "command": "claude",
        "kind": "cli_harness",
        "tagline": "Permission mode, tool allow/deny rules, effort, strict MCP & system prompt",
        "catalog_harness": "claude",
    },
    {
        "id": "codex",
        "name": "Codex",
        "command": "codex",
        "kind": "cli_harness",
        "tagline": "Sandbox policy, reasoning effort, web search, subagent limits & instructions",
        "catalog_harness": "codex",
    },
    {
        "id": "opencode",
        "name": "OpenCode",
        "command": "opencode",
        "kind": "cli_harness",
        "tagline": "Inline agent mode, 11 tool permissions, pure mode, MCP & system prompt",
        "catalog_harness": "opencode",
    },
    {
        "id": "kimi",
        "name": "Kimi Code",
        "command": "kimi",
        "kind": "cli_harness",
        "tagline": "Native agent Markdown file, tool allow/deny, thinking effort & swarm limit",
        "catalog_harness": "kimi",
    },
    {
        "id": "grok",
        "name": "Grok Build",
        "command": "grok",
        "kind": "cli_harness",
        "tagline": "Permission mode, tool rules, reasoning effort, memory/web/subagent switches",
        "catalog_harness": "grok",
    },
    {
        "id": "gemini",
        "name": "Gemini CLI",
        "command": "gemini",
        "kind": "cli_harness",
        "tagline": "Approval mode, GEMINI_SYSTEM_MD prompt, extensions & allowed MCP servers",
        "catalog_harness": "gemini",
    },
    {
        "id": "pi",
        "name": "Pi",
        "command": "pi",
        "kind": "cli_harness",
        "tagline": "Provider/model, thinking level, tool filters, extension/MCP/offline switches",
        "catalog_harness": "pi",
    },
    {
        "id": "prime-agent",
        "name": "Prime Agent",
        "command": "prime-agent",
        "kind": "cli_harness",
        "tagline": "Provider/model, thinking level, tool allowlist & autonomous turn limits",
        "catalog_harness": "prime-agent",
    },
)
HARNESS_BY_ID: dict[str, dict[str, Any]] = {row["id"]: row for row in HARNESS_SPECS}
NON_DSH_HARNESSES: frozenset[str] = frozenset(row["id"] for row in HARNESS_SPECS if row["id"] != "dsh")


# ── 경로 · 검증 ───────────────────────────────────────────────────────────────
def _harness_root() -> Path:
    return storage.registry_dir() / HARNESS_DIRNAME


def artifact_path(harness_id: str, agent_id: str, suffix: str = ".md") -> Path:
    """`registry/harness/<harness_id>/<agent_id><suffix>` — 경로 탈출 불가."""
    if harness_id not in NON_DSH_HARNESSES:
        raise ValueError("Unsupported harness")
    if not isinstance(agent_id, str) or not _ID_RE.fullmatch(agent_id) or safepath.reserved_device_name(agent_id):
        raise ValueError("Invalid agent id")
    sub = safepath.child(_harness_root(), harness_id)
    if sub is None or not safepath.inside(storage.registry_dir(), sub):
        raise ValueError("Invalid harness directory")
    path = safepath.child(sub, agent_id, suffix)
    if path is None or not safepath.inside(storage.registry_dir(), path):
        raise ValueError("Invalid artifact path")
    return path


def _has_secret(text: str) -> bool:
    if not text:
        return False
    return any(w.get("kind") == "secret" for w in skill_store.warnings_in(text))


def _check_safe_text(label: str, value: str, *, max_len: int) -> Optional[str]:
    if "\x00" in value:
        return f"{label} contains an unsafe null character"
    if len(value) > max_len:
        return f"{label} exceeds {max_len} characters"
    if _has_secret(value):
        return f"{label} appears to contain a secret or token; remove credentials before saving"
    return None


def _check_token(label: str, value: str, pattern: re.Pattern[str] = _TOKEN_RE) -> Optional[str]:
    if not value:
        return None
    if not pattern.fullmatch(value) or _has_secret(value):
        return f"{label} contains unsupported characters"
    return None


def _clean_tool_list(raw: Any, *, allowlist: Optional[tuple[str, ...]] = None, label: str) -> tuple[list[str], Optional[str]]:
    if raw is None or raw == "":
        return [], None
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, list):
        if not all(isinstance(item, str) for item in raw):
            return [], f"{label} must be a list of tool names"
        items = [item.strip() for item in raw if item.strip()]
    else:
        return [], f"{label} must be a list of tool names"
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        if allowlist is not None and item not in allowlist:
            return [], f"{label} contains unknown entry '{item}'"
        if allowlist is None and not _TOOL_TOKEN_RE.fullmatch(item):
            return [], f"{label} contains invalid tool token '{item}'"
        if item not in seen:
            seen.add(item)
            out.append(item)
    if len(out) > 40:
        return [], f"{label} has too many entries"
    return out, None


def _clean_int(raw: Any, *, lo: int, hi: int, label: str) -> tuple[Optional[int], Optional[str]]:
    if raw is None or raw == "":
        return None, None
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None, f"{label} must be an integer between {lo} and {hi}"
    if raw < lo or raw > hi:
        return None, f"{label} must be between {lo} and {hi}"
    return raw, None


def _enabled_mcp_servers() -> list[dict[str, Any]]:
    if not optional_modules.present("backend.mcp.registry"):
        return []
    from backend.mcp import registry as mcp_registry

    out: list[dict[str, Any]] = []
    for row in mcp_registry.list_servers():
        if not isinstance(row, dict) or not row.get("id") or row.get("enabled") is False:
            continue
        out.append({
            "id": row["id"],
            "transport": (row.get("transport") or "stdio").lower(),
            "secret_env": list(row.get("secret_env") or []),
            "command": row.get("command"),
            "args": list(row.get("args") or []),
            "env": dict(row.get("env") or {}),
            "url": row.get("url"),
            "headers": dict(row.get("headers") or {}),
        })
    return out


def _safe_mcp_map(selected_ids: list[str]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """선택된 MCP 서버만 비밀 없이 맵으로 묶는다. 잘못된 서버는 오류 목록에 담는다."""
    if not selected_ids:
        return {}, []
    if not optional_modules.present("backend.mcp.registry"):
        return {}, ["MCP servers are not available in this installation"]
    by_id = {row["id"]: row for row in _enabled_mcp_servers()}
    out: dict[str, dict[str, Any]] = {}
    errs: list[str] = []
    for sid in selected_ids:
        row = by_id.get(sid)
        if row is None:
            errs.append(f"MCP server '{sid}' is not enabled or does not exist")
            continue
        if row["transport"] == "stdio":
            if not row.get("command"):
                errs.append(f"MCP server '{sid}' has no command")
                continue
            out[sid] = {
                "transport": "stdio",
                "command": row["command"],
                "args": list(row.get("args") or []),
                "env": dict(row.get("env") or {}),
            }
        elif row["transport"] == "http":
            if not row.get("url"):
                errs.append(f"MCP server '{sid}' has no url")
                continue
            out[sid] = {
                "transport": "http",
                "url": row["url"],
                "headers": dict(row.get("headers") or {}),
            }
        else:
            errs.append(f"MCP server '{sid}' uses unsupported transport '{row['transport']}'")
    return out, errs


# ── 지식 합성(instructions + soul + skills + rubric) ──────────────────────────
def default_settings(harness_id: str) -> dict[str, Any]:
    """그 하네스의 폼에서 아무것도 고르지 않고 저장했을 때의 설정. 폼이 없는 하네스와 dsh(고르지 않은 칸은 비어 있다)는 빈 것이다."""
    return _validate_and_normalize({"harness": harness_id}, which=lambda command: command)[0].get("settings") or {}


def problems(spec: dict[str, Any]) -> list[str]:
    """저장하면 거절될 까닭들 - 쓰지 않고 잰다. 그 CLI 가 이 컴퓨터에 깔려 있는지는 묻지 않는다."""
    return _validate_and_normalize(spec, which=lambda command: command)[1]


def replaces_prompt(harness_id: str, settings: dict[str, Any], persona: str) -> bool:
    """지시가 하네스 자신의 지시 뒤에 붙지 않고 그것을 대신하는가 - 그러라고 골랐거나, 붙일 길이 없는 하네스(gemini)거나, 명령줄에 싣기에 길다."""
    if not persona:
        return False
    return settings.get("prompt_mode") == "replace" or harness_id == "gemini" or harness_id in ("codex", "grok") and len(persona) > _INLINE_PERSONA


def compose_instructions(spec: dict[str, Any]) -> str:
    """직접 적은 지침과 고른 Nabla Soul · Skills · Rubric 을 하나의 본문으로 합친다."""
    sections: list[str] = []
    direct = (spec.get("instructions") or "").strip()
    if direct:
        sections.append(direct[:_PERSONA_CAP])
    knowledge = spec.get("knowledge") if isinstance(spec.get("knowledge"), dict) else {}
    soul_name = (knowledge.get("soul") or "").strip()
    if soul_name:
        p = safepath.child(storage.registry_dir() / "souls", soul_name)
        if p and p.is_file() and not p.is_symlink():
            body = p.read_text(encoding="utf-8").strip()[:_PERSONA_CAP]
            if body:
                sections.append(body)
    for sk in (knowledge.get("skills") or [])[:_MAX_SKILLS]:
        if not isinstance(sk, str) or not sk.strip():
            continue
        p = safepath.child(storage.registry_dir() / "skills", sk.strip())
        if p and p.is_file() and not p.is_symlink():
            body = p.read_text(encoding="utf-8").strip()[:_PERSONA_CAP]
            if body:
                sections.append(f"## Skill: {Path(sk).stem}\n\n{body}")
    rubric_name = (knowledge.get("rubric") or "").strip()
    if rubric_name:
        p = safepath.child(storage.registry_dir() / "rubrics", rubric_name)
        if p and p.is_file() and not p.is_symlink():
            body = p.read_text(encoding="utf-8").strip()[:_PERSONA_CAP]
            if body:
                sections.append(f"## Rubric\n\n{body}")
    return "\n\n---\n\n".join(sections)


# ── 카탈로그 · 목록 조회(빠르고 무부작용) ──────────────────────────────────────
def _model_suggestions_by_harness() -> dict[str, list[str]]:
    """`registry/models.json` + 카탈로그 투영에서 하네스별 추천 모델 후보를 프로브 없이 읽는다. 모델이 아닌 이름 둘은 뺀다 -
    CLI 의 기본(`agent-default`)과, 모델을 고르지 않은 Studio 에이전트의 줄에 D769 전까지 적던 이름(`<하네스>-<id>`)."""
    out: dict[str, list[str]] = {}
    rows_by_cmd: dict[str, str] = {
        "claude": "claude",
        "codex": "codex",
        "opencode": "opencode",
        "kimi": "kimi",
        "grok": "grok",
        "gemini": "gemini",
        "hermes": "hermes",
        "pi": "pi",
        "prime-agent": "prime-agent",
    }
    try:
        rows = storage.read_model_rows()
    except (OSError, ValueError):
        return out
    for entry in rows:
        if not isinstance(entry, dict) or entry.get("interface") != "cli":
            continue
        cmd = Path(str(entry.get("command") or "")).stem.lower()
        hid = rows_by_cmd.get(cmd)
        if not hid:
            continue
        bucket = out.setdefault(hid, [])
        seen = {*bucket, AGENT_DEFAULT, f"{hid}-{entry.get('id')}"}
        for sub in entry.get("submodels") or []:
            if isinstance(sub, str) and sub and sub not in seen:
                seen.add(sub)
                bucket.append(sub)
    return out


def _native_hermes_profiles() -> list[dict[str, Any]]:
    """네이티브 Hermes 프로필만 빠르게 읽는다(WSL 서브프로세스 없음)."""
    from backend import hermes_connect
    from backend.hermes_import import discovery
    from backend.hermes_import.probe import inventory

    profiles: list[dict[str, Any]] = []
    seen: set[str] = set()
    active = None
    for root in discovery.roots():
        try:
            resolved = root.resolve()
        except OSError:
            continue
        if not resolved.is_dir():
            continue
        if active is None:
            active = hermes_connect._active_profile_name(resolved)
        try:
            found = inventory(resolved)
        except (OSError, ValueError):
            continue
        for p in found:
            name = str(p.get("profile") or "").strip()
            home = str(p.get("home") or "").strip()
            if not name or not home or home in seen:
                continue
            seen.add(home)
            profiles.append({
                "name": name,
                "active": bool(active and name.lower() == active),
                "named": discovery.is_named_profile({**p, "host": "native"}),
                "model": str(p.get("model") or ""),
                "provider": str(p.get("provider") or ""),
            })
    return profiles


def _install_hint(harness_id: str) -> dict[str, Any]:
    installer = next((row for row in agent_installers.CATALOG if row["id"] == harness_id), None)
    cat_row = harness_catalog.get(harness_id)
    cmd = None
    if installer:
        cmd = installer.get("windows") if os.name == "nt" else installer.get("unix")
    if not cmd and cat_row:
        cmd = harness_catalog.install_for(cat_row)
    docs_url = (installer or {}).get("source") or (cat_row or {}).get("docs_url")
    return {"install_command": cmd, "docs_url": docs_url}


def _find_sidecar(agent_id: str) -> Optional[tuple[str, Path]]:
    """`registry/harness/<hid>/<agent_id>.studio.json` 을 찾는다."""
    if not isinstance(agent_id, str) or not _ID_RE.fullmatch(agent_id) or safepath.reserved_device_name(agent_id):
        return None
    for hid in sorted(NON_DSH_HARNESSES):
        try:
            p = artifact_path(hid, agent_id, ".studio.json")
        except ValueError:
            continue
        if p.is_file() and not p.is_symlink():
            return hid, p
    return None


def _read_sidecar(agent_id: str) -> Optional[dict[str, Any]]:
    found = _find_sidecar(agent_id)
    if found is None:
        return None
    hid, path = found
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("harness") != hid:
        return None
    return data


def hermes_instructions(entry: dict[str, Any]) -> str:
    """Studio 가 지은 Hermes 에이전트의 지시문 - 저장할 때 그 프로필의 `SOUL.md` 에 적은 글이다. 격리 실행이 읽는다(`external_cli`).
    지시문 없이 지었거나 Studio 의 것이 아니면 빈 글이다 - 사람의 프로필을 들인 에이전트의 SOUL 은 개인 문맥이다(D721)."""
    agent_id = str(entry.get("id") or "")
    sidecar = _read_sidecar(agent_id) or {}
    if sidecar.get("harness") != "hermes" or not (sidecar.get("instructions") or any((sidecar.get("knowledge") or {}).values())):
        return ""
    home = ((entry.get("cli") or {}).get("env") or {}).get("HERMES_HOME")
    soul = Path(str(home)) / "SOUL.md" if home else None
    if soul is None or soul.parent.name != agent_id or soul.is_symlink():
        return ""
    try:
        return soul.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def _scan_sidecars() -> dict[str, dict[str, Any]]:
    """`registry/harness/<hid>/*.studio.json` 을 한 번에 훑어 `{agent_id: sidecar}` 맵을 만든다."""
    base = storage.registry_dir() / HARNESS_DIRNAME
    if not base.is_dir() or base.is_symlink():
        return {}
    out: dict[str, dict[str, Any]] = {}
    for hid in sorted(NON_DSH_HARNESSES):
        sub = base / hid
        if not sub.is_dir() or sub.is_symlink():
            continue
        for p in sub.glob("*.studio.json"):
            if p.is_symlink() or not p.is_file():
                continue
            aid = p.name[: -len(".studio.json")]
            if not _ID_RE.fullmatch(aid) or safepath.reserved_device_name(aid):
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("harness") == hid:
                out[aid] = data
    return out


def list_studio_agents() -> list[dict[str, Any]]:
    """Studio 빌더(`dsh` 또는 `studio_harness_builders`)가 만든 에이전트 목록."""
    sidecars = _scan_sidecars()
    out: list[dict[str, Any]] = []
    for doc in roster.list_agents():
        if not isinstance(doc, dict) or not doc.get("id"):
            continue
        aid = doc["id"]
        if doc.get("runtime") == "dsh":
            hid = "dsh"
            settings = None
        else:
            sidecar = sidecars.get(aid)
            if sidecar is None:
                continue
            hid = str(sidecar["harness"])
            settings = sidecar.get("settings") if isinstance(sidecar.get("settings"), dict) else None
        out.append({
            "id": aid,
            "name": doc.get("name") or aid,
            "description": doc.get("description") or "",
            "harness": hid,
            "harness_name": (HARNESS_BY_ID.get(hid) or {}).get("name") or hid,
            "base_version": repository_edit.version_of(doc),
            "notes": doc.get("notes") or "",
            "settings": settings,
        })
    return out


def catalog(*, which: Optional[Callable[[str], Optional[str]]] = None) -> dict[str, Any]:
    """Studio › Agents 화면이 처음 한 번에 읽는 통합 카탈로그(서브프로세스 호출 없음)."""
    which_fn = which or shutil.which
    models_by_h = _model_suggestions_by_harness()
    hermes_installed = bool(which_fn("hermes"))
    hermes_profiles = _native_hermes_profiles() if hermes_installed else []
    harnesses: list[dict[str, Any]] = []
    for spec in HARNESS_SPECS:
        hid = spec["id"]
        installed = bool(which_fn(spec["command"]))
        hint = _install_hint(hid)
        harnesses.append({
            "id": hid,
            "name": spec["name"],
            "command": spec["command"],
            "kind": spec["kind"],
            "tagline": spec["tagline"],
            "installed": installed,
            "models": models_by_h.get(hid, []),
            **hint,
        })

    def _file_list(sub: str) -> list[str]:
        d = storage.registry_dir() / sub
        return sorted(p.name for p in d.glob("*.md") if p.is_file() and not p.is_symlink()) if d.is_dir() else []

    mcp_rows = [
        {"id": row["id"], "transport": row["transport"], "secret_env": row["secret_env"]}
        for row in _enabled_mcp_servers()
    ]
    return {
        "harnesses": harnesses,
        "agents": list_studio_agents(),
        "knowledge": {
            "souls": _file_list("souls"),
            "skills": _file_list("skills"),
            "rubrics": _file_list("rubrics"),
        },
        "mcp": mcp_rows,
        "options": {
            "hermes": {
                "profiles": hermes_profiles,
                "toolsets": list(HERMES_TOOLSETS),
                "default_toolsets": list(HERMES_DEFAULT_TOOLSETS),
                "efforts": ["", "low", "medium", "high", "max"],
            },
            "claude": {
                "tools": list(CLAUDE_TOOLS),
                "permissions": list(CLAUDE_PERMISSIONS),
                "efforts": list(CLAUDE_EFFORTS),
                "prompt_modes": list(PROMPT_MODES),
            },
            "codex": {
                "sandboxes": list(CODEX_SANDBOXES),
                "efforts": list(CODEX_EFFORTS),
                "web_search": list(CODEX_WEB_SEARCH),
                "prompt_modes": list(PROMPT_MODES),
            },
            "opencode": {
                "modes": list(OPENCODE_MODES),
                "variants": list(OPENCODE_VARIANTS),
                "tools": list(OPENCODE_TOOLS),
                "permission_values": list(OPENCODE_PERM_VALUES),
                "prompt_modes": list(PROMPT_MODES),
            },
            "kimi": {
                "tools": list(KIMI_TOOLS),
                "permissions": list(KIMI_PERMISSIONS),
                "efforts": list(KIMI_EFFORTS),
                "prompt_modes": list(PROMPT_MODES),
            },
            "grok": {
                "tools": list(GROK_TOOLS),
                "permissions": list(GROK_PERMISSIONS),
                "efforts": list(GROK_EFFORTS),
                "prompt_modes": list(PROMPT_MODES),
            },
            "gemini": {
                "approval_modes": list(GEMINI_APPROVAL_MODES),
            },
            "pi": {
                "thinking": list(PI_THINKING_LEVELS),
                "prompt_modes": list(PROMPT_MODES),
            },
            "prime-agent": {
                "thinking": list(PI_THINKING_LEVELS),
                "prompt_modes": list(PROMPT_MODES),
            },
        },
    }


# ── 입력 검증 및 하네스별 정규화 ───────────────────────────────────────────────
def _validate_knowledge(spec: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    errs: list[str] = []
    raw = spec.get("knowledge")
    if raw is None:
        return {"soul": None, "skills": [], "rubric": None}, errs
    if not isinstance(raw, dict):
        return {"soul": None, "skills": [], "rubric": None}, ["knowledge must be an object"]
    soul = (raw.get("soul") or "").strip() or None
    if soul:
        p = safepath.child(storage.registry_dir() / "souls", soul)
        if not p or not p.is_file():
            errs.append(f"Soul '{soul}' not found")
    rubric = (raw.get("rubric") or "").strip() or None
    if rubric:
        p = safepath.child(storage.registry_dir() / "rubrics", rubric)
        if not p or not p.is_file():
            errs.append(f"Rubric '{rubric}' not found")
    skills_in = raw.get("skills") or []
    if not isinstance(skills_in, list) or not all(isinstance(s, str) for s in skills_in):
        errs.append("knowledge.skills must be a list of skill filenames")
        skills_clean: list[str] = []
    else:
        skills_clean = [s.strip() for s in skills_in if s.strip()]
        if len(skills_clean) > _MAX_SKILLS:
            errs.append(f"At most {_MAX_SKILLS} skills can be attached")
        for s in skills_clean:
            p = safepath.child(storage.registry_dir() / "skills", s)
            if not p or not p.is_file():
                errs.append(f"Skill '{s}' not found")
    return {"soul": soul, "skills": skills_clean, "rubric": rubric}, errs


def _validate_and_normalize(
    spec: dict[str, Any],
    *,
    which: Optional[Callable[[str], Optional[str]]] = None,
) -> tuple[dict[str, Any], list[str]]:
    which_fn = which or shutil.which
    errs: list[str] = []
    if not isinstance(spec, dict):
        return {}, ["Invalid request body"]
    hid = str(spec.get("harness") or "").strip()
    if hid not in NON_DSH_HARNESSES:
        return {}, [f"Unsupported Studio harness '{hid}'"]
    meta = HARNESS_BY_ID[hid]
    if not which_fn(meta["command"]):
        errs.append(f"{meta['name']} CLI ('{meta['command']}') is not installed on this computer")

    aid = str(spec.get("id") or "").strip()
    if not aid or not _ID_RE.fullmatch(aid) or safepath.reserved_device_name(aid) or aid in agent_ids.RESERVED:
        errs.append("Agent id must start with a lowercase letter and use only a-z, 0-9, -, _ (max 32 chars)")
    name = str(spec.get("name") or "").strip()
    if not name:
        errs.append("Agent name is required")
    elif (msg := _check_safe_text("Name", name, max_len=80)):
        errs.append(msg)
    desc = str(spec.get("description") or "").strip()
    if desc and (msg := _check_safe_text("Description", desc, max_len=300)):
        errs.append(msg)
    instructions = str(spec.get("instructions") or "").strip()
    if instructions and (msg := _check_safe_text("Instructions", instructions, max_len=_PERSONA_CAP)):
        errs.append(msg)

    knowledge, k_errs = _validate_knowledge(spec)
    errs.extend(k_errs)

    raw_settings = spec.get("settings")
    if raw_settings is None:
        raw_settings = {}
    if not isinstance(raw_settings, dict):
        return {}, [*errs, "settings must be an object"]

    settings: dict[str, Any] = {}
    if hid == "hermes":
        src_profile = str(raw_settings.get("source_profile") or "").strip()
        if src_profile and (msg := _check_token("source_profile", src_profile, _SHORT_TOKEN_RE)):
            errs.append(msg)
        provider = str(raw_settings.get("provider") or "").strip()
        if provider and (msg := _check_token("provider", provider, _SHORT_TOKEN_RE)):
            errs.append(msg)
        model = str(raw_settings.get("model") or "").strip()
        if model and (msg := _check_token("model", model)):
            errs.append(msg)
        effort = str(raw_settings.get("effort") or "").strip()
        if effort not in ("", "low", "medium", "high", "max"):
            errs.append("Invalid Hermes reasoning effort")
        toolsets, ts_err = _clean_tool_list(
            raw_settings.get("toolsets") if "toolsets" in raw_settings else list(HERMES_DEFAULT_TOOLSETS),
            allowlist=HERMES_TOOLSETS,
            label="toolsets",
        )
        if ts_err:
            errs.append(ts_err)
        if not toolsets:
            toolsets = list(HERMES_DEFAULT_TOOLSETS)
        max_turns, mt_err = _clean_int(raw_settings.get("max_turns", 20), lo=1, hi=100, label="max_turns")
        if mt_err:
            errs.append(mt_err)
        settings = {
            "source_profile": src_profile,
            "provider": provider,
            "model": model,
            "effort": effort,
            "toolsets": toolsets,
            "max_turns": max_turns or 20,
            "connect_personal": bool(raw_settings.get("connect_personal", True)),
        }
    elif hid == "claude":
        model = str(raw_settings.get("model") or "").strip()
        if model and (msg := _check_token("model", model)):
            errs.append(msg)
        effort = str(raw_settings.get("effort") or "").strip()
        if effort not in CLAUDE_EFFORTS:
            errs.append("Invalid Claude effort")
        perm = str(raw_settings.get("permission_mode") or "acceptEdits").strip()
        if perm not in CLAUDE_PERMISSIONS:
            errs.append("Invalid Claude permission_mode")
        pmode = str(raw_settings.get("prompt_mode") or "append").strip()
        if pmode not in PROMPT_MODES:
            errs.append("Invalid prompt_mode")
        allowed, e1 = _clean_tool_list(raw_settings.get("allowed_tools"), allowlist=CLAUDE_TOOLS, label="allowed_tools")
        disallowed, e2 = _clean_tool_list(raw_settings.get("disallowed_tools"), allowlist=CLAUDE_TOOLS, label="disallowed_tools")
        mcp_ids, e3 = _clean_tool_list(raw_settings.get("mcp"), label="mcp")
        for msg in (e1, e2, e3):
            if msg:
                errs.append(msg)
        _, mcp_errs = _safe_mcp_map(mcp_ids)
        errs.extend(mcp_errs)
        settings = {
            "model": model,
            "effort": effort,
            "permission_mode": perm,
            "prompt_mode": pmode,
            "allowed_tools": allowed,
            "disallowed_tools": disallowed,
            "strict_mcp": bool(raw_settings.get("strict_mcp", False)),
            "disable_slash_commands": bool(raw_settings.get("disable_slash_commands", False)),
            "mcp": mcp_ids,
        }
    elif hid == "codex":
        model = str(raw_settings.get("model") or "").strip()
        if model and (msg := _check_token("model", model)):
            errs.append(msg)
        effort = str(raw_settings.get("effort") or "").strip()
        if effort not in CODEX_EFFORTS:
            errs.append("Invalid Codex effort")
        sandbox = str(raw_settings.get("sandbox") or "workspace-write").strip()
        if sandbox not in CODEX_SANDBOXES:
            errs.append("Invalid Codex sandbox")
        ws = str(raw_settings.get("web_search") or "default").strip()
        if ws not in CODEX_WEB_SEARCH:
            errs.append("Invalid Codex web_search")
        pmode = str(raw_settings.get("prompt_mode") or "append").strip()
        if pmode not in PROMPT_MODES:
            errs.append("Invalid prompt_mode")
        max_conc, e1 = _clean_int(raw_settings.get("max_concurrent_agents"), lo=1, hi=32, label="max_concurrent_agents")
        max_depth, e2 = _clean_int(raw_settings.get("max_depth"), lo=1, hi=8, label="max_depth")
        for msg in (e1, e2):
            if msg:
                errs.append(msg)
        settings = {
            "model": model,
            "effort": effort,
            "sandbox": sandbox,
            "web_search": ws,
            "prompt_mode": pmode,
            "disable_subagents": bool(raw_settings.get("disable_subagents", False)),
            "max_concurrent_agents": max_conc,
            "max_depth": max_depth,
            "ignore_user_config": bool(raw_settings.get("ignore_user_config", False)),
        }
    elif hid == "opencode":
        mode = str(raw_settings.get("mode") or "primary").strip()
        if mode not in OPENCODE_MODES:
            errs.append("Invalid OpenCode mode")
        model = str(raw_settings.get("model") or "").strip()
        if model and (msg := _check_token("model", model)):
            errs.append(msg)
        variant = str(raw_settings.get("variant") or "").strip()
        if variant not in OPENCODE_VARIANTS:
            errs.append("Invalid OpenCode variant")
        pmode = str(raw_settings.get("prompt_mode") or "append").strip()
        if pmode not in PROMPT_MODES:
            errs.append("Invalid prompt_mode")
        raw_perms = raw_settings.get("permissions") or {}
        perms: dict[str, str] = {}
        if not isinstance(raw_perms, dict):
            errs.append("permissions must be an object")
        else:
            for k, v in raw_perms.items():
                if k not in OPENCODE_TOOLS or v not in OPENCODE_PERM_VALUES:
                    errs.append(f"Invalid OpenCode permission '{k}={v}'")
                else:
                    perms[k] = v
        mcp_ids, e3 = _clean_tool_list(raw_settings.get("mcp"), label="mcp")
        if e3:
            errs.append(e3)
        _, mcp_errs = _safe_mcp_map(mcp_ids)
        errs.extend(mcp_errs)
        settings = {
            "mode": mode,
            "model": model,
            "variant": variant,
            "prompt_mode": pmode,
            "permissions": perms,
            "pure": bool(raw_settings.get("pure", False)),
            "disable_claude_code": bool(raw_settings.get("disable_claude_code", False)),
            "mcp": mcp_ids,
        }
    elif hid == "kimi":
        model = str(raw_settings.get("model") or "").strip()
        if model and (msg := _check_token("model", model)):
            errs.append(msg)
        effort = str(raw_settings.get("effort") or "").strip()
        if effort not in KIMI_EFFORTS:
            errs.append("Invalid Kimi effort")
        perm = str(raw_settings.get("permission_mode") or "default").strip()
        if perm not in KIMI_PERMISSIONS:
            errs.append("Invalid Kimi permission_mode")
        pmode = str(raw_settings.get("prompt_mode") or "append").strip()
        if pmode not in PROMPT_MODES:
            errs.append("Invalid prompt_mode")
        allowed, e1 = _clean_tool_list(raw_settings.get("allowed_tools"), allowlist=KIMI_TOOLS, label="allowed_tools")
        disallowed, e2 = _clean_tool_list(raw_settings.get("disallowed_tools"), allowlist=KIMI_TOOLS, label="disallowed_tools")
        max_swarm, e3 = _clean_int(raw_settings.get("max_swarm_concurrency"), lo=1, hi=64, label="max_swarm_concurrency")
        for msg in (e1, e2, e3):
            if msg:
                errs.append(msg)
        settings = {
            "model": model,
            "effort": effort,
            "permission_mode": perm,
            "prompt_mode": pmode,
            "allowed_tools": allowed,
            "disallowed_tools": disallowed,
            "disable_fanout": bool(raw_settings.get("disable_fanout", False)),
            "max_swarm_concurrency": max_swarm,
        }
    elif hid == "grok":
        model = str(raw_settings.get("model") or "").strip()
        if model and (msg := _check_token("model", model)):
            errs.append(msg)
        effort = str(raw_settings.get("effort") or "").strip()
        if effort not in GROK_EFFORTS:
            errs.append("Invalid Grok Build reasoning effort")
        perm = str(raw_settings.get("permission_mode") or "acceptEdits").strip()
        if perm not in GROK_PERMISSIONS:
            errs.append("Invalid Grok Build permission_mode")
        pmode = str(raw_settings.get("prompt_mode") or "append").strip()
        if pmode not in PROMPT_MODES:
            errs.append("Invalid prompt_mode")
        allowed, e1 = _clean_tool_list(raw_settings.get("allowed_tools"), allowlist=GROK_TOOLS, label="allowed_tools")
        disallowed, e2 = _clean_tool_list(raw_settings.get("disallowed_tools"), allowlist=GROK_TOOLS, label="disallowed_tools")
        max_turns, e3 = _clean_int(raw_settings.get("max_turns"), lo=1, hi=100, label="max_turns")
        for msg in (e1, e2, e3):
            if msg:
                errs.append(msg)
        settings = {
            "model": model,
            "effort": effort,
            "permission_mode": perm,
            "prompt_mode": pmode,
            "allowed_tools": allowed,
            "disallowed_tools": disallowed,
            "disable_web_search": bool(raw_settings.get("disable_web_search", False)),
            "disable_subagents": bool(raw_settings.get("disable_subagents", False)),
            "disable_memory": bool(raw_settings.get("disable_memory", False)),
            "max_turns": max_turns,
        }
    elif hid == "gemini":
        model = str(raw_settings.get("model") or "").strip()
        if model and (msg := _check_token("model", model)):
            errs.append(msg)
        approval = str(raw_settings.get("approval_mode") or "default").strip()
        if approval not in GEMINI_APPROVAL_MODES:
            errs.append("Invalid Gemini approval_mode")
        exts, e1 = _clean_tool_list(raw_settings.get("extensions"), label="extensions")
        mcps, e2 = _clean_tool_list(raw_settings.get("allowed_mcp_servers"), label="allowed_mcp_servers")
        for msg in (e1, e2):
            if msg:
                errs.append(msg)
        settings = {
            "model": model,
            "approval_mode": approval,
            "disable_extensions": bool(raw_settings.get("disable_extensions", False)),
            "extensions": exts,
            "allowed_mcp_servers": mcps,
        }
    elif hid == "pi":
        provider = str(raw_settings.get("provider") or "").strip()
        if provider and (msg := _check_token("provider", provider, _SHORT_TOKEN_RE)):
            errs.append(msg)
        model = str(raw_settings.get("model") or "").strip()
        if model and (msg := _check_token("model", model)):
            errs.append(msg)
        thinking = str(raw_settings.get("thinking") or "").strip()
        if thinking not in PI_THINKING_LEVELS:
            errs.append("Invalid Pi thinking level")
        pmode = str(raw_settings.get("prompt_mode") or "append").strip()
        if pmode not in PROMPT_MODES:
            errs.append("Invalid prompt_mode")
        tools, e1 = _clean_tool_list(raw_settings.get("tools"), label="tools")
        excl, e2 = _clean_tool_list(raw_settings.get("exclude_tools"), label="exclude_tools")
        for msg in (e1, e2):
            if msg:
                errs.append(msg)
        settings = {
            "provider": provider,
            "model": model,
            "thinking": thinking,
            "prompt_mode": pmode,
            "no_builtin_tools": bool(raw_settings.get("no_builtin_tools", False)),
            "tools": tools,
            "exclude_tools": excl,
            "no_extensions": bool(raw_settings.get("no_extensions", False)),
            "no_mcp": bool(raw_settings.get("no_mcp", False)),
            "no_skills": bool(raw_settings.get("no_skills", False)),
            "no_context_files": bool(raw_settings.get("no_context_files", False)),
            "offline": bool(raw_settings.get("offline", False)),
        }
    elif hid == "prime-agent":
        provider = str(raw_settings.get("provider") or "").strip()
        if provider and (msg := _check_token("provider", provider, _SHORT_TOKEN_RE)):
            errs.append(msg)
        model = str(raw_settings.get("model") or "").strip()
        if model and (msg := _check_token("model", model)):
            errs.append(msg)
        thinking = str(raw_settings.get("thinking") or "").strip()
        if thinking not in PI_THINKING_LEVELS:
            errs.append("Invalid Prime Agent thinking level")
        pmode = str(raw_settings.get("prompt_mode") or "append").strip()
        if pmode not in PROMPT_MODES:
            errs.append("Invalid prompt_mode")
        tools, e1 = _clean_tool_list(raw_settings.get("tools"), label="tools")
        max_turns, e2 = _clean_int(raw_settings.get("autonomous_max_turns"), lo=1, hi=100, label="autonomous_max_turns")
        for msg in (e1, e2):
            if msg:
                errs.append(msg)
        settings = {
            "provider": provider,
            "model": model,
            "thinking": thinking,
            "prompt_mode": pmode,
            "no_builtin_tools": bool(raw_settings.get("no_builtin_tools", False)),
            "tools": tools,
            "no_extensions": bool(raw_settings.get("no_extensions", False)),
            "no_skills": bool(raw_settings.get("no_skills", False)),
            "no_context_files": bool(raw_settings.get("no_context_files", False)),
            "offline": bool(raw_settings.get("offline", False)),
            "autonomous": bool(raw_settings.get("autonomous", False)),
            "autonomous_max_turns": max_turns,
        }

    normalized = {
        "harness": hid,
        "id": aid,
        "name": name,
        "description": desc,
        "instructions": instructions,
        "knowledge": knowledge,
        "settings": settings,
        "base_version": spec.get("base_version"),
    }
    return normalized, errs


# ── Hermes 네이티브 프로필 생성 · 설정 반영 ───────────────────────────────────
def _hermes_profiles_root() -> Path:
    from backend.hermes_import import discovery

    roots = discovery.roots()
    for root in roots:
        if root.exists() and not root.is_symlink():
            return root.resolve() / "profiles"
    return roots[0].resolve() / "profiles"


def _create_or_update_hermes_profile(
    spec: dict[str, Any],
    persona: str,
    rollback: ExitStack,
    *,
    is_update: bool = False,
    run: Optional[Callable[..., Any]] = None,
) -> Path:
    from backend.hermes_import import discovery

    run_fn = run or run_sync
    aid = spec["id"]
    st = spec["settings"]
    profiles_dir = _hermes_profiles_root()
    profile_home = safepath.child(profiles_dir, aid)
    if profile_home is None or not safepath.inside(profiles_dir, profile_home):
        raise ValueError("Invalid Hermes profile path")
    if profile_home.is_symlink():
        raise ValueError("Refusing to write to a symlinked Hermes profile")

    if not is_update:
        for root in discovery.roots():
            try:
                existing = safepath.child(root.resolve() / "profiles", aid)
            except OSError:
                continue
            if existing and existing.exists():
                raise ValueError(
                    f"Hermes profile '{aid}' already exists on disk; choose a different agent id or clone from it"
                )

    created_now = False
    if not profile_home.exists():
        cmd = ["hermes", "profile", "create", aid, "--no-alias"]
        desc = spec["description"] or spec["name"]
        if desc:
            cmd += [f"--description={desc}"] if desc.startswith("-") else ["--description", desc]
        src = st.get("source_profile") or ""
        if src:
            if not safepath.plain_name(src) or safepath.reserved_device_name(src) or src.startswith("-"):
                raise ValueError("Invalid Hermes source profile")
            cmd += ["--clone-from", src]
        env = clean_env()
        env.pop("HERMES_YOLO_MODE", None)
        env.pop("HERMES_ACCEPT_HOOKS", None)
        try:
            proc = run_fn(cmd, timeout=_HERMES_CREATE_TIMEOUT_S, env=env)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError("Could not create the Hermes profile; check that `hermes` works in your terminal") from exc
        if getattr(proc, "returncode", 1) != 0:
            raise ValueError("Hermes rejected the profile creation; check the profile name or source profile")
        # 실제 생성된 프로필 위치를 재확인한다(Windows LOCALAPPDATA vs ~/.hermes 모두 대응).
        from backend.hermes_import import discovery

        located = None
        for root in discovery.roots():
            candidate = safepath.child(root.resolve() / "profiles", aid)
            if candidate and candidate.is_dir() and not candidate.is_symlink():
                located = candidate
                break
        if located is None:
            raise ValueError("Hermes profile was not found after creation")
        profile_home = located
        created_now = True

        def _cleanup_profile() -> None:
            if profile_home.is_dir() and not profile_home.is_symlink():
                shutil.rmtree(profile_home, ignore_errors=True)

        rollback.callback(_cleanup_profile)

    # SOUL.md 작성(기존 파일이 있으면 실패 시 복원)
    if persona:
        soul_file = profile_home / "SOUL.md"
        if soul_file.is_symlink():
            raise ValueError("Refusing to write to a symlinked SOUL.md")
        old_soul = soul_file.read_text(encoding="utf-8") if soul_file.is_file() else None
        atomic_io.write_text(soul_file, persona.rstrip() + "\n")
        if not created_now:
            rollback.callback(
                lambda: atomic_io.write_text(soul_file, old_soul) if old_soul is not None else atomic_io.unlink(soul_file)
            )

    # config.yaml 의 모델 · 공급자 · 추론 강도만 안전하게 갱신(.env · auth.json 은 손대지 않는다)
    model_updates = {
        k: v
        for k, v in (
            ("default", st.get("model") or ""),
            ("provider", st.get("provider") or ""),
            ("reasoning_effort", st.get("effort") or ""),
        )
        if v
    }
    if model_updates:
        cfg_file = profile_home / "config.yaml"
        if cfg_file.is_symlink():
            raise ValueError("Refusing to edit a symlinked Hermes config.yaml")
        old_cfg = cfg_file.read_text(encoding="utf-8") if cfg_file.is_file() else None
        data: dict[str, Any] = {}
        if old_cfg:
            parsed = yaml.safe_load(old_cfg)
            if isinstance(parsed, dict):
                data = parsed
        model_sec = data.get("model")
        if isinstance(model_sec, str):
            model_sec = {"default": model_sec}
        elif not isinstance(model_sec, dict):
            model_sec = {}
        model_sec.update(model_updates)
        data["model"] = model_sec
        atomic_io.write_text(cfg_file, yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
        if not created_now:
            rollback.callback(
                lambda: atomic_io.write_text(cfg_file, old_cfg) if old_cfg is not None else atomic_io.unlink(cfg_file)
            )
    return profile_home


# ── 하네스별 아티팩트 + models.json + roster manifest 빌더 ─────────────────────
def _yaml_scalar(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    s = str(v)
    if s == "" or re.search(r"[:#\[\]{}&*!|>'\"%@`,\n\r]", s) or s.strip() != s:
        return json.dumps(s, ensure_ascii=False)
    return s


def _write_artifact_with_rollback(path: Path, text: str, rollback: ExitStack) -> None:
    existed = path.is_file()
    old_text = path.read_text(encoding="utf-8") if existed else None
    atomic_io.write_text(path, text)
    if existed and old_text is not None:
        rollback.callback(atomic_io.write_text, path, old_text)
    else:
        rollback.callback(lambda: atomic_io.unlink(path) if path.is_file() else None)


def _remove_artifact_with_rollback(path: Path, rollback: ExitStack) -> None:
    if not path.is_file() or path.is_symlink():
        return
    old_text = path.read_text(encoding="utf-8")
    atomic_io.unlink(path)
    rollback.callback(atomic_io.write_text, path, old_text)


def _build_cli_bundle(
    spec: dict[str, Any],
    persona: str,
    rollback: ExitStack,
    *,
    is_update: bool = False,
    run: Optional[Callable[..., Any]] = None,
) -> tuple[dict[str, Any], str, Optional[Path]]:
    """하네스 아티팩트 작성 + `models.json` 행 + origin 요약 문자열을 반환한다."""
    run_fn = run or run_sync
    hid = spec["harness"]
    aid = spec["id"]
    st = spec["settings"]
    default_model = st.get("model") or AGENT_DEFAULT          # 고르지 않으면 CLI 의 기본이다
    hermes_home: Optional[Path] = None

    if hid == "hermes":
        hermes_home = _create_or_update_hermes_profile(
            spec, persona, rollback, is_update=is_update, run=run_fn
        )
        native_home = hostpath.to_native(str(hermes_home))
        args = [
            "chat",
            "-q",
            "{prompt}",
            "--max-turns",
            str(st["max_turns"]),
            "--source",
            "tool",
            "-t",
            ",".join(st["toolsets"]),
        ]
        if st.get("model"):
            args += ["-m", st["model"]]
        if st.get("provider"):
            args += ["--provider", st["provider"]]
        if st.get("effort"):
            args += ["--reasoning", st["effort"]]
        cli = {
            "args": args,
            "env": {"HERMES_HOME": native_home},
            "output": "text",
            "family": "hermes",
            "usage_file_args": ["--usage-file", "{usage_file}"],
        }
        origin = f"studio hermes · profile {aid}"
    elif hid == "claude":
        args = ["-p", "{prompt}", "--output-format", "text"]
        if st.get("model"):
            args += ["--model", st["model"]]
        if st.get("effort"):
            args += ["--effort", st["effort"]]
        if st.get("permission_mode") and st["permission_mode"] != "default":
            if st["permission_mode"] == "bypassPermissions":
                args += ["--dangerously-skip-permissions"]
            else:
                args += ["--permission-mode", st["permission_mode"]]
        if st.get("allowed_tools"):
            args += ["--allowedTools", ",".join(st["allowed_tools"])]
        if st.get("disallowed_tools"):
            args += ["--disallowedTools", ",".join(st["disallowed_tools"])]
        if st.get("disable_slash_commands"):
            args += ["--disable-slash-commands"]
        if persona:
            md_path = artifact_path(hid, aid, ".md")
            _write_artifact_with_rollback(md_path, persona + "\n", rollback)
            flag = "--system-prompt-file" if st["prompt_mode"] == "replace" else "--append-system-prompt-file"
            args += [flag, hostpath.to_native(str(md_path))]
        mcp_map, _ = _safe_mcp_map(st.get("mcp") or [])
        if mcp_map:
            mcp_doc: dict[str, Any] = {"mcpServers": {}}
            for sid, cfg in mcp_map.items():
                if cfg["transport"] == "stdio":
                    entry: dict[str, Any] = {"command": cfg["command"], "args": cfg["args"]}
                    if cfg["env"]:
                        entry["env"] = cfg["env"]
                    mcp_doc["mcpServers"][sid] = entry
                else:
                    entry = {"type": "http", "url": cfg["url"]}
                    if cfg["headers"]:
                        entry["headers"] = cfg["headers"]
                    mcp_doc["mcpServers"][sid] = entry
            mcp_path = artifact_path(hid, aid, ".mcp.json")
            _write_artifact_with_rollback(mcp_path, json.dumps(mcp_doc, indent=2, ensure_ascii=False) + "\n", rollback)
            args += ["--mcp-config", hostpath.to_native(str(mcp_path)), "--strict-mcp-config"]
        elif st.get("strict_mcp"):
            args += ["--strict-mcp-config"]
        cli = {"args": args, "output": "text"}
        origin = f"studio claude · {st['permission_mode']}"
    elif hid == "codex":
        args = ["exec"]
        if st.get("ignore_user_config"):
            args += ["--ignore-user-config", "-c", "project_doc_max_bytes=0"]
        if st.get("model"):
            args += ["-m", st["model"]]
        args += ["--sandbox", st["sandbox"]]
        if st.get("effort"):
            args += ["-c", f"model_reasoning_effort={json.dumps(st['effort'])}"]
        if st.get("web_search") and st["web_search"] != "default":
            args += ["-c", f"web_search={json.dumps(st['web_search'])}"]
        if st.get("disable_subagents"):
            args += ["-c", "agents.enabled=false"]
        if st.get("max_concurrent_agents") is not None:
            args += ["-c", f"agents.max_concurrent_threads_per_session={st['max_concurrent_agents']}"]
        if st.get("max_depth") is not None:
            args += ["-c", f"agents.max_depth={st['max_depth']}"]
        if persona:
            md_path = artifact_path(hid, aid, ".md")
            _write_artifact_with_rollback(md_path, persona + "\n", rollback)
            if replaces_prompt(hid, st, persona):
                args += ["-c", f"model_instructions_file={json.dumps(hostpath.to_native(str(md_path)))}"]
            else:
                args += ["-c", f"developer_instructions={json.dumps(persona)}"]
        args += ["-"]
        cli = {"args": args, "stdin": True, "output": "text"}
        origin = f"studio codex · {st['sandbox']}"
    elif hid == "opencode":
        agent_cfg: dict[str, Any] = {
            "description": spec["description"] or spec["name"],
            "mode": st["mode"],
        }
        if st.get("model"):
            agent_cfg["model"] = st["model"]
        if st.get("permissions"):
            agent_cfg["permission"] = dict(st["permissions"])
        inline_cfg: dict[str, Any] = {"agent": {aid: agent_cfg}}
        if persona:
            md_path = artifact_path(hid, aid, ".md")
            _write_artifact_with_rollback(md_path, persona + "\n", rollback)
            native_md = hostpath.to_native(str(md_path))
            if st["prompt_mode"] == "replace":
                agent_cfg["prompt"] = f"{{file:{native_md}}}"
            else:
                inline_cfg["instructions"] = [native_md]
        mcp_map, _ = _safe_mcp_map(st.get("mcp") or [])
        if mcp_map:
            oc_mcp: dict[str, Any] = {}
            for sid, cfg in mcp_map.items():
                if cfg["transport"] == "stdio":
                    entry = {"type": "local", "command": [cfg["command"], *cfg["args"]]}
                    if cfg["env"]:
                        entry["environment"] = cfg["env"]
                    oc_mcp[sid] = entry
                else:
                    entry = {"type": "remote", "url": cfg["url"]}
                    if cfg["headers"]:
                        entry["headers"] = cfg["headers"]
                    oc_mcp[sid] = entry
            inline_cfg["mcp"] = oc_mcp
        args = ["run", "--agent", aid]
        if st.get("pure"):
            args += ["--pure"]
        if st.get("model"):
            args += ["--model", st["model"]]
        if st.get("variant"):
            args += ["--variant", st["variant"]]
        args += ["{prompt}"]
        env: dict[str, str] = {"OPENCODE_CONFIG_CONTENT": json.dumps(inline_cfg, ensure_ascii=False)}
        if st.get("disable_claude_code"):
            env["OPENCODE_DISABLE_CLAUDE_CODE"] = "1"
        cli = {"args": args, "env": env, "output": "text", "family": "opencode"}
        origin = f"studio opencode · {st['mode']}"
    elif hid == "kimi":
        disallowed = list(st.get("disallowed_tools") or [])
        if st.get("disable_fanout"):
            for t in ("Agent", "AgentSwarm"):
                if t not in disallowed:
                    disallowed.append(t)
        front: list[str] = [
            "---",
            f"name: {_yaml_scalar(aid)}",
            f"description: {_yaml_scalar(spec['description'] or spec['name'])}",
        ]
        if st.get("allowed_tools"):
            front.append("tools:")
            front += [f"  - {t}" for t in st["allowed_tools"]]
        if disallowed:
            front.append("disallowedTools:")
            front += [f"  - {t}" for t in disallowed]
        front.append("subagents: []")
        front.append("---")
        front.append("")
        if st["prompt_mode"] == "append":
            body_text = "${base_prompt}" + (f"\n\n{persona}" if persona else "")
        else:
            body_text = persona or "${base_prompt}"
        md_path = artifact_path(hid, aid, ".md")
        _write_artifact_with_rollback(md_path, "\n".join(front) + body_text + "\n", rollback)
        args = ["--agent-file", hostpath.to_native(str(md_path))]
        if st.get("model"):
            args += ["-m", st["model"]]
        if st["permission_mode"] == "yolo":
            args += ["--yolo"]
        elif st["permission_mode"] == "auto":
            args += ["--auto"]
        args += ["-p", "{prompt}", "--output-format", "text"]
        env = {}
        if st.get("effort"):
            env["KIMI_MODEL_THINKING_EFFORT"] = st["effort"]
        if st.get("max_swarm_concurrency") is not None:
            env["KIMI_CODE_AGENT_SWARM_MAX_CONCURRENCY"] = str(st["max_swarm_concurrency"])
        cli = {"args": args, "output": "text", **({"env": env} if env else {})}
        origin = f"studio kimi · {st['permission_mode']}"
    elif hid == "grok":
        args = ["-p", "{prompt}", "--output-format", "plain"]
        if st.get("model"):
            args += ["-m", st["model"]]
        if st.get("effort"):
            args += ["--reasoning-effort", st["effort"]]
        if st.get("permission_mode") and st["permission_mode"] != "default":
            args += ["--permission-mode", st["permission_mode"]]
        # 내장 grok 에이전트와 같은 인자를 건다(D862). plan 은 모드 하나로는 명령을 돌렸고(`mkdir`, 1.0.116 실측), acceptEdits 는 승인을 물을 사람이 없어 모드 하나로는 첫 쓰기에서 턴이
        # `cancelled` 로 끝난다. 인자를 저장할 때의 판으로 적으므로 acceptEdits 는 자식을 늘 끈다: 1.x 로 돌아간 PC 에서 자식은 작업 폴더 밖에서 시작해 거기에 쓸 수 있다
        blocked, alone = list(st.get("disallowed_tools") or []), True
        if st["permission_mode"] == "plan":
            args += grok_plan_args(tools=st.get("allowed_tools") or (), blocked=blocked)
        else:
            if st["permission_mode"] == "acceptEdits":
                args += grok_edits_args(harness_capabilities.current_version(grok_binary("grok")), fanout=False)
            else:
                alone = bool(st.get("disable_subagents"))
            if alone:
                args += ["--no-subagents"]
                blocked += [tool for tool in GROK_SCHEDULER_TOOLS if tool not in blocked]
            if st.get("allowed_tools"):
                args += ["--tools", ",".join(st["allowed_tools"])]
            if blocked:
                args += ["--disallowed-tools", ",".join(blocked)]
        if st.get("disable_web_search"):
            args += ["--disable-web-search"]
        if st.get("disable_memory"):
            args += ["--no-memory"]
        if st.get("max_turns") is not None:
            args += ["--max-turns", str(st["max_turns"])]
        if persona:
            md_path = artifact_path(hid, aid, ".md")
            _write_artifact_with_rollback(md_path, persona + "\n", rollback)
            if replaces_prompt(hid, st, persona):
                args += ["--system-prompt-file", hostpath.to_native(str(md_path))]
            else:
                args += ["--rules", persona]
        cli = {"args": args, "output": "text", **({"env": dict(GROK_NO_FANOUT_ENV)} if alone else {})}
        origin = f"studio grok · {st['permission_mode']}"
    elif hid == "gemini":
        args = ["-p", "{prompt}"]
        if st.get("model"):
            args += ["-m", st["model"]]
        if st.get("approval_mode") and st["approval_mode"] != "default":
            args += ["--approval-mode", st["approval_mode"]]
        if st.get("disable_extensions"):
            args += ["-e", "none"]
        elif st.get("extensions"):
            args += ["-e", ",".join(st["extensions"])]
        if st.get("allowed_mcp_servers"):
            args += ["--allowed-mcp-server-names", ",".join(st["allowed_mcp_servers"])]
        env = {}
        if persona:
            md_path = artifact_path(hid, aid, ".md")
            _write_artifact_with_rollback(md_path, persona + "\n", rollback)
            env["GEMINI_SYSTEM_MD"] = hostpath.to_native(str(md_path))
        cli = {"args": args, "output": "text", **({"env": env} if env else {})}
        origin = f"studio gemini · {st['approval_mode']}"
    elif hid == "pi":
        args = ["-p", "--no-session"]
        if st.get("provider"):
            args += ["--provider", st["provider"]]
        if st.get("model"):
            args += ["--model", st["model"]]
        if st.get("thinking"):
            args += ["--thinking", st["thinking"]]
        if st.get("no_builtin_tools"):
            args += ["--no-builtin-tools"]
        if st.get("tools"):
            args += ["--tools", ",".join(st["tools"])]
        if st.get("exclude_tools"):
            args += ["--exclude-tools", ",".join(st["exclude_tools"])]
        if st.get("no_extensions"):
            args += ["--no-extensions"]
        if st.get("no_mcp"):
            args += ["--no-mcp"]
        if st.get("no_skills"):
            args += ["--no-skills"]
        if st.get("no_context_files"):
            args += ["--no-context-files"]
        if st.get("offline"):
            args += ["--offline"]
        if persona:
            md_path = artifact_path(hid, aid, ".md")
            _write_artifact_with_rollback(md_path, persona + "\n", rollback)
            flag = "--system-prompt" if st["prompt_mode"] == "replace" else "--append-system-prompt"
            args += [flag, hostpath.to_native(str(md_path))]
        args += ["--", "{prompt}"]
        cli = {"args": args, "output": "text"}
        origin = f"studio pi · {st.get('thinking') or 'default'}"
    else:  # prime-agent
        args = ["-p", "--no-session"]
        if st.get("provider"):
            args += ["--provider", st["provider"]]
        if st.get("model"):
            args += ["--model", st["model"]]
        if st.get("thinking"):
            args += ["--thinking", st["thinking"]]
        if st.get("no_builtin_tools"):
            args += ["--no-builtin-tools"]
        if st.get("tools"):
            args += ["--tools", ",".join(st["tools"])]
        if st.get("no_extensions"):
            args += ["--no-extensions"]
        if st.get("no_skills"):
            args += ["--no-skills"]
        if st.get("no_context_files"):
            args += ["--no-context-files"]
        if st.get("offline"):
            args += ["--offline"]
        if st.get("autonomous"):
            args += ["--autonomous"]
        if st.get("autonomous_max_turns") is not None:
            args += ["--autonomous-max-turns", str(st["autonomous_max_turns"])]
        if persona:
            md_path = artifact_path(hid, aid, ".md")
            _write_artifact_with_rollback(md_path, persona + "\n", rollback)
            flag = "--system-prompt" if st["prompt_mode"] == "replace" else "--append-system-prompt"
            # prime-agent 는 --append-system-prompt / --system-prompt 로 텍스트를 받는다(파일도 함께 보관).
            args += [flag, persona[:4000]]
        args += ["--", "{prompt}"]
        cli = {"args": args, "output": "text"}
        origin = f"studio prime-agent · {st.get('thinking') or 'default'}"

    meta = HARNESS_BY_ID[hid]
    entry = {
        "id": aid,
        "name": spec["name"],
        "interface": "cli",
        "adapter": "external",
        "command": meta["command"],
        "cli_model": default_model,
        "submodels": [default_model],
        "pricing": None,
        "cli": cli,
        "source": storage.USER_SOURCE,
        "notes": f"Built in Studio with {meta['name']} ({origin}).",
    }
    return entry, origin, hermes_home


def _manifest(spec: dict[str, Any], origin: str) -> dict[str, Any]:
    hid = spec["harness"]
    aid = spec["id"]
    meta = HARNESS_BY_ID[hid]
    knowledge = spec["knowledge"]
    note_bits: list[str] = []
    if knowledge.get("soul"):
        note_bits.append(f"soul {knowledge['soul']}")
    if knowledge.get("skills"):
        note_bits.append("skills " + ", ".join(knowledge["skills"]))
    if knowledge.get("rubric"):
        note_bits.append(f"rubric {knowledge['rubric']}")
    if spec["settings"].get("mcp"):
        note_bits.append("mcp " + ", ".join(spec["settings"]["mcp"]))
    note = f"Configured in Studio ({meta['name']})" + (": " + " · ".join(note_bits) if note_bits else ".")
    return {
        "id": aid,
        "name": spec["name"],
        "description": spec["description"] or f"Built in Studio on {meta['name']}.",
        "runtime": "cli",
        "engine": {
            "model_id": aid,
        },
        "harness": {},
        "capabilities": {
            "agentic": True,
            "supports_session": False,
            "workspace": "optional",
            "permission": "unenforced",
        },
        "auth": {},
        "provenance": {
            "source": "form",
            "imported_at": datetime.now().isoformat(timespec="seconds"),
            "origin": origin,
            "checksum": None,
            "made_as": roster.BASE,
        },
        "notes": note,
        "source": roster.USER_SOURCE,
    }


def save(
    spec: dict[str, Any],
    *,
    which: Optional[Callable[[str], Optional[str]]] = None,
    run: Optional[Callable[..., Any]] = None,
    connect_hermes: Optional[Callable[[str], dict[str, Any]]] = None,
) -> dict[str, Any]:
    """하네스 에이전트를 원자적으로 생성·수정하고 Nabla 에 자동 등록한다."""
    if isinstance(spec, dict) and str(spec.get("harness") or "").strip() == "dsh":
        return dsh_harness.save(spec)
    which_fn = which or shutil.which
    run_fn = run or run_sync
    with repository_edit.transaction():
        normalized, errs = _validate_and_normalize(spec, which=which_fn)
        if errs:
            raise ValueError("; ".join(errs))
        aid = normalized["id"]
        hid = normalized["harness"]
        previous = roster.get_agent(aid)
        if previous is not None:
            prev_sidecar = _read_sidecar(aid)
            if prev_sidecar is None or prev_sidecar.get("harness") != hid:
                raise ValueError(f"Agent id '{aid}' is already in use by another registration")
        provisional = _manifest(normalized, f"studio {hid}")
        repository_edit.check_version(provisional, previous, normalized.get("base_version"))

        persona = compose_instructions(normalized)
        with ExitStack() as rollback:
            entry, origin, _ = _build_cli_bundle(
                normalized, persona, rollback, is_update=previous is not None, run=run_fn
            )
            if hid not in ("hermes", "kimi") and not persona:
                _remove_artifact_with_rollback(artifact_path(hid, aid, ".md"), rollback)
            if hid == "claude" and not (normalized["settings"].get("mcp") or []):
                _remove_artifact_with_rollback(artifact_path(hid, aid, ".mcp.json"), rollback)

            sidecar_doc = {
                "schema": 1,
                "harness": hid,
                "id": aid,
                "name": normalized["name"],
                "description": normalized["description"],
                "instructions": normalized["instructions"],
                "knowledge": normalized["knowledge"],
                "settings": normalized["settings"],
            }
            _write_artifact_with_rollback(
                artifact_path(hid, aid, ".studio.json"),
                json.dumps(sidecar_doc, indent=2, ensure_ascii=False) + "\n",
                rollback,
            )

            model_errs = storage.validate_model_entry(entry)
            if model_errs:
                raise ValueError("model entry: " + "; ".join(model_errs))
            old_model = next((m for m in storage.read_model_rows() if m.get("id") == aid), None)
            storage.save_model(entry)
            if old_model is not None:
                rollback.callback(storage.save_model, old_model)
            else:
                rollback.callback(
                    lambda: storage.delete_model(aid)
                    if any(m.get("id") == aid for m in storage.read_model_rows())
                    else None
                )

            doc = _manifest(normalized, origin)
            if previous:
                doc["harness"] = {**(previous.get("harness") or {}), **doc["harness"]}
                if isinstance(previous.get("auth"), dict):
                    doc["auth"] = {**previous["auth"], **doc["auth"]}
                if isinstance(previous.get("capabilities"), dict):
                    doc["capabilities"] = {**doc["capabilities"], **previous["capabilities"]}
                for preserve_key in ("enabled", "transport"):
                    if preserve_key in previous:
                        doc[preserve_key] = previous[preserve_key]
            saved = roster.save_agent(doc, base_version=normalized.get("base_version"))
            rollback.pop_all()

    result: dict[str, Any] = {**saved, "harness": hid, "base_version": repository_edit.version_of(saved)}
    # Hermes 프로필은 요청 시 Personal Agent MCP 연결까지 한 번에 시도한다(실패해도 생성된 에이전트는 유지).
    if hid == "hermes" and normalized["settings"].get("connect_personal"):
        try:
            if connect_hermes is not None:
                link_res = connect_hermes(aid)
            else:
                from backend import hermes_connect

                link_res = hermes_connect.connect_hermes(profile=aid)
            result["personal_connected"] = True
            result["personal_connection"] = {"profile": aid, "state": link_res.get("state") or "connected"}
        except Exception as exc:  # noqa: BLE001 — 생성은 완료됐고 MCP 연결만 선택적 후속 단계다
            result["personal_connected"] = False
            result["connect_warning"] = (
                getattr(exc, "title", None)
                or "Profile created and added to Agent Hub, but Personal Agent MCP link could not finish yet."
            )
    return result


def get_spec(agent_id: str) -> Optional[dict[str, Any]]:
    """Studio 빌더가 만든 에이전트의 저장된 설정과 생성된 아티팩트 미리보기."""
    doc = roster.get_agent(agent_id)
    if not isinstance(doc, dict):
        return None
    if doc.get("runtime") == "dsh":
        return {
            "id": agent_id,
            "name": doc.get("name") or agent_id,
            "description": doc.get("description") or "",
            "harness": "dsh",
            **(dsh_harness.read_settings(agent_id) or {"instructions": "", "settings": None, "knowledge": None}),
            "patch": dsh_harness.read_patch(agent_id),
            "base_version": repository_edit.version_of(doc),
        }
    sidecar = _read_sidecar(agent_id)
    if sidecar is None:
        return None
    hid = str(sidecar["harness"])
    preview = None
    if hid != "hermes":
        try:
            p = artifact_path(hid, agent_id, ".md")
            if p.is_file() and not p.is_symlink():
                preview = p.read_text(encoding="utf-8")
        except (ValueError, OSError):
            preview = None
    return {
        "id": agent_id,
        "name": doc.get("name") or sidecar.get("name") or agent_id,
        "description": doc.get("description") or sidecar.get("description") or "",
        "harness": hid,
        "settings": sidecar.get("settings") or {},
        "knowledge": sidecar.get("knowledge") or {"soul": None, "skills": [], "rubric": None},
        "instructions": sidecar.get("instructions") or "",
        "artifact_preview": preview,
        "base_version": repository_edit.version_of(doc),
    }


def delete(agent_id: str) -> dict[str, Any]:
    """Studio 빌더가 만든 에이전트의 아티팩트 · 모델 선언 · 로스터를 원자 순서로 함께 삭제한다."""
    doc = roster.get_agent(agent_id)
    if isinstance(doc, dict) and doc.get("runtime") == "dsh":
        return dsh_harness.delete(agent_id)
    out: dict[str, Any] = {"id": agent_id, "removed": []}
    with repository_edit.transaction():
        found = _find_sidecar(agent_id)
        if found is None:
            return out
        hid, _ = found
        roster.check_deletable(agent_id)
        try:
            roster.delete_agent(agent_id)
            out["removed"].append("roster")
        except roster.AgentNotDeleted:
            raise
        except (KeyError, ValueError):
            pass
        try:
            storage.delete_model(agent_id)
            out["removed"].append("model")
        except (KeyError, ValueError):
            pass
        for suffix in (".studio.json", ".md", ".mcp.json"):
            try:
                p = artifact_path(hid, agent_id, suffix)
                if p.is_file() and not p.is_symlink():
                    atomic_io.unlink(p)
                    out["removed"].append(f"artifact{suffix}")
            except ValueError:
                pass
    return out
