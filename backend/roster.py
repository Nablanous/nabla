"""에이전트 로스터 — `registry/roster/<id>.json` 파일당 한 편 (D94).

**이름이 겹치는 곳이 셋이라 먼저 읽어라**(`AGENTS.md` 어휘표 · D92).

| 개념 | 여기서 부르는 이름 | 사는 곳 |
|---|---|---|
| 가져온 에이전트 한 편 | **agent** | `registry/roster/<id>.json` — 이 모듈 |
| 노드에 붙는 개별 모델 | `kind: "agent"` | Structure JSON 스키마 |
| 이름 붙은 협업 구조 ∇ Ψ χ Φ Δ ε | **named MoA** | (D108 에서 걷힘 — 옛 `registry/agents.json`) |

옛 `registry/agents.json`(named MoA)은 D108 에서 표면과 함께 없어졌다. 그것은 `kind: "structure"` 인 협업
구조였고 이 모듈이 다루는 것과 정반대 뜻이었다 — 같은 이름을 다시 들일 때 **섞지 마라**(D94).

**파일당 한 편인 이유**는 `registry/{skills,souls,rubrics}/` 와 같다 — 에이전트 하나를
내보내는 것이 파일 하나 + 참조 md 몇 편의 이동이 되어 D25 번들 규약이 그대로 붙는다.
단일 배열이면 한 편을 고치는 데 전체를 읽고 다시 써야 하고, 그 read-modify-write 가
D62 가 금지한 패턴이다.

가용성 같은 계산 필드는 저장하지 않는다. 이 PC의 켜짐과 실측은
`config/agent-state/<id>.json`에 두고 정의를 읽을 때 겹친다.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import stat
import unicodedata
from pathlib import Path
from typing import Any, Optional

from backend import agent_faces, atomic_io, read_scope, repository_edit, safepath, storage
from backend.executor.adapters.isolation import HARNESS_MODES, INHERIT, ISOLATED

ROSTER_DIRNAME = "roster"
USER_SOURCE = "user"
_STATE_FIELDS = ("enabled", "last_probe")
_STRICT_IO: contextvars.ContextVar[bool] = contextvars.ContextVar("roster_strict_io", default=False)


@contextlib.contextmanager
def strict_io():
    """로스터 · 에이전트 상태 · 계정 파일의 일시 읽기 잠금(`PermissionError` 등)을 삼키지 않고 `OSError` 로 그대로 전파한다."""
    token = _STRICT_IO.set(True)
    try:
        yield
    finally:
        _STRICT_IO.reset(token)

_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
# HTTP 런타임 — 띄울 명령이 없고 키는 Nabla 의 `.env` 에 산다. 낱말은 카탈로그의 `api.format` 과 같다: anthropic 은
# Messages API(S13), 뒤의 둘은 작업형 API(D134). 런타임을 가르는 자리(자격증명 라우팅·프로브 거절·상태)가 이 튜플을 읽는다.
HTTP_RUNTIMES = ("openai_compat", "anthropic", "gemini_interactions", "openai_responses")
_RUNTIMES = ("cli", *HTTP_RUNTIMES, "dsh")
_PERMISSIONS = ("enforced", "unenforced")
_WORKSPACES = ("none", "optional", "required")

# 명세 v2(D195 · AP1) — Builder Studio 가 짓는 에이전트(문서의 낱말로 agent profile)의 형식 판. 없으면 1(옛 파일 전부)이다.
# 이 칸들은 저장소 `agent_specs` 의 쓰기 문만 쓴다(`save_agent` 의 `spec_write`) — 다른 등록 길이 v2 를 쓰면 판 · 바인딩 · 켜짐 판정을 건너뛴다.
SPEC_VERSION = 2
SPEC_HARNESS_KEYS = ("soul_mode", "permission", "base_layer", "tool_rules", "harness_plugins", "hooks", "subagents",
                     "fanout_limits")
SOUL_MODES = ("append", "replace")
PERMISSION_CEILINGS = ("plan", "edits", "full")
BASE_LAYERS = ("clean", "inherit")
# 프로필 훅의 닫힌 이벤트 넷(⟨결정 3⟩) — 권한을 정하는 이벤트와 멈춤을 막는 `Stop` 은 없다. 하네스의 이름으로 옮기는 표는 PRD §6.9.
HOOK_EVENTS = ("session_start", "prompt_submit", "post_tool", "session_end")
MAX_TOOL_RULES = 32
MAX_HARNESS_PLUGINS = 16
MAX_HOOKS = 8
MAX_SUBAGENTS = 8
SUBAGENT_PROMPT_CAP = 8000
# 노드의 `fanout_limits` 와 같은 꼴 — 프로필 값은 노드의 기본으로 흘러가므로 깊이는 노드 스키마의 상한(8)을 넘지 않는다.
FANOUT_CAPS = {"max_concurrent": 128, "max_depth": 8}

# harness 에 올 수 있는 키 — 스키마와 같이 움직인다.
# ⚠️ rubric·memory 는 **여기 없다.** 배역의 것이라 노드에 남는다(D95 실측 보완). 스킬은 둘 다에 붙는다(D157) — 여기의 `skills` 는
# 역할과 무관한 에이전트 스킬이고 노드에서는 `agent_skills` 로 실린다(노드 자기 `skills` 는 그 자리의 절차다).
HARNESS_KEYS = ("soul", "effort", "dynamic_workflow", "raw", "mcp", "fallback_models", "skills", "evals", "repository_bundles",
                *SPEC_HARNESS_KEYS)
MAX_AGENT_SKILLS = 3
MAX_AGENT_BUNDLES = 8
_SKILL_FILE_RE = re.compile(r"^[a-z0-9_]{1,64}\.md$")

# 기반 · 커스텀(D172 §5.5, D195) — 이 PC 의 등록 길이 지은 편이 기반, 짓는 길(Builder Studio · Del · 바깥 정의)이 지은 편이 커스텀이다.
# 새 파일은 만든 길이 `provenance.made_as` 를 찍고(요청 본문이 적은 값은 받지 않는다), 표지 없는 옛 파일은 다시 쓰지 않고 출처의 표로 읽는다.
BASE = "base"
CUSTOM = "custom"
MADE_AS = (BASE, CUSTOM)
STUDIO_ORIGIN = "Builder Studio"
# 짓는 길이 써 온 출처 문자열 — Del 의 둘(`platform_agents.py` 의 `git log -S`, D172 §5.5)과 Builder Studio 의 쓰기 문.
CUSTOM_ORIGINS = ("Del platform assistant", "Del design assistant", STUDIO_ORIGIN)
_HARNESS_PLUGIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@+-]{0,127}$")
_SUBAGENT_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_ARGV_VALUE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+\[\]-]{0,127}$")

# manifest v2 (M1, D108) — 프로브가 채우는 실측 필드. 스키마 enum 과 같이 움직인다.
_SURFACES = ("headless", "pty")
# 전송로(S9, D111) — manifest 최상위 `transport` 가 노드 기본을 정한다. 기본값은 파일이 아니라 `default_transport` 가 낸다.
TRANSPORTS = ("headless", "pty")
# 에이전트 기억 공급자(Persistent Agent v2 Phase 2) — 새 사용자 에이전트는 `nabla` 기본값, 기존 에이전트는 설정 보존.
MEMORY_PROVIDERS = ("nabla", "native", "hybrid")
DEFAULT_MEMORY_PROVIDER = "nabla"
STREAM_FORMATS = ("text", "claude-stream-json", "codex-jsonl", "kimi-stream-json",
                  "grok-acp-ndjson", "grok-json", "grok-messages-json", "hermes-text", "opencode-text",
                  "opencode-json", "agy-stream-json", "dsh-text")
# resume.token_path 의 특별값 — 토큰이 아니라 "같은 작업 폴더" · "가장 최근 세션" 이 곧 세션이다.
RESUME_NO_TOKEN = ("cwd", "last")


_HERMES_PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_HERMES_AUTO_NAME_RE = re.compile(r"^hermes(?:\s*(?:·|\()\s*[a-z0-9_-]+\)?|-[a-z0-9_-]+)?$", re.I)


def is_hermes_command(command: Any) -> bool:
    """실행 명령이 hermes 바이너리인가 (`hermes` · `.../hermes.exe` 등)."""
    if not isinstance(command, str) or not command.strip():
        return False
    base = re.split(r"[\\/]", command.strip())[-1].lower()
    base = re.sub(r"\.(exe|cmd|bat|ps1)$", "", base)
    return base == "hermes"


def _valid_hermes_profile(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    val = raw.strip().lower()
    if not val or val == "default" or not _HERMES_PROFILE_RE.fullmatch(val) or safepath.reserved_device_name(val):
        return None
    return val


def hermes_profile_from_env_home(home: Any) -> Optional[str]:
    """`HERMES_HOME` 경로(`.../profiles/<profile>`)에서 명시된 프로필 이름을 읽는다."""
    if not isinstance(home, str) or not home.strip():
        return None
    parts = [p for p in re.split(r"[\\/]+", home.strip().rstrip("/\\")) if p]
    if len(parts) >= 2 and parts[-2].lower() == "profiles":
        return _valid_hermes_profile(parts[-1])
    return None


def hermes_profile_from_args(args: Any) -> Optional[str]:
    """argv 목록에서 `--profile <name>` · `-p <name>` · `--profile=<name>` · `HERMES_HOME=...` 프로필을 추출한다."""
    if not isinstance(args, list):
        return None
    for i, item in enumerate(args):
        if not isinstance(item, str):
            continue
        if item == "--":
            break
        if item in ("--profile", "-p"):
            nxt = args[i + 1] if i + 1 < len(args) else None
            if isinstance(nxt, str) and not nxt.startswith("-") and "{" not in nxt:
                return _valid_hermes_profile(nxt)
            return None
        for prefix in ("--profile=", "-p="):
            if item.startswith(prefix):
                val = item[len(prefix):]
                return _valid_hermes_profile(val) if "{" not in val else None
        if item.startswith("HERMES_HOME="):
            prof = hermes_profile_from_env_home(item[len("HERMES_HOME="):])
            if prof:
                return prof
    return None


def hermes_profile_of_model(entry: Any) -> Optional[str]:
    """`models.json` 엔트리에서 명시된 Hermes 프로필을 읽는다."""
    if not isinstance(entry, dict) or entry.get("interface") != "cli":
        return None
    if not is_hermes_command(entry.get("command")):
        return None
    cli = entry.get("cli") if isinstance(entry.get("cli"), dict) else {}
    acp = entry.get("acp") if isinstance(entry.get("acp"), dict) else {}
    cli_env = cli.get("env") if isinstance(cli.get("env"), dict) else {}
    acp_env = acp.get("env") if isinstance(acp.get("env"), dict) else {}
    return (
        hermes_profile_from_args(cli.get("args"))
        or hermes_profile_from_args(acp.get("args"))
        or hermes_profile_from_env_home(cli_env.get("HERMES_HOME"))
        or hermes_profile_from_env_home(acp_env.get("HERMES_HOME"))
    )


def hermes_profile_of_agent(doc: Any, entry: Optional[dict[str, Any]] = None) -> Optional[str]:
    """로스터 에이전트 문서(또는 연결된 모델 엔트리)에서 Hermes 프로필을 추출한다."""
    if not isinstance(doc, dict):
        return None
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    hl = engine.get("headless") if isinstance(engine.get("headless"), dict) else {}
    env = engine.get("env") if isinstance(engine.get("env"), dict) else {}
    args = engine.get("args") if isinstance(engine.get("args"), list) else []
    prov = doc.get("provenance") if isinstance(doc.get("provenance"), dict) else {}
    stream = engine.get("stream") if isinstance(engine.get("stream"), dict) else {}
    aid = str(doc.get("id") or "").strip().lower()
    mid = str(engine.get("model_id") or "").strip().lower()
    is_hermes = (
        is_hermes_command(engine.get("command"))
        or is_hermes_command(prov.get("origin"))
        or aid == "hermes" or aid.startswith("hermes-")
        or mid == "hermes" or mid.startswith("hermes-")
        or stream.get("format") == "hermes-text"
        or is_hermes_command((entry or {}).get("command"))
        or any(is_hermes_command(a) or (isinstance(a, str) and a.startswith("HERMES_HOME=")) for a in args)
    )
    if not is_hermes:
        return None
    prof = (
        hermes_profile_from_args(hl.get("args"))
        or hermes_profile_from_args(args)
        or hermes_profile_from_env_home(env.get("HERMES_HOME"))
        or hermes_profile_of_model(entry)
    )
    if prof:
        return prof
    if entry is None and engine.get("model_id"):
        try:
            linked = declared_entry(doc)            # 이름만 고른다 - 목록을 읽는 것이 CLI 의 로그인을 묻게 하지 않는다
        except Exception:  # noqa: BLE001
            linked = None
        if linked is not None:
            return hermes_profile_of_model(linked)
    return None


def hermes_display_name(profile: Optional[str], current_name: Any = None, agent_id: Any = None) -> str:
    """모든 등록 경로(Hermes import · Command 폼 · 기존 엔트리)가 공유하는 표시 이름 규칙: `Hermes · <profile>`."""
    prof = _valid_hermes_profile(profile)
    cur = str(current_name or "").strip()
    aid = str(agent_id or "").strip()
    if not prof:
        return cur or aid or "Hermes"
    canonical = f"Hermes · {prof}"
    if not cur or cur.lower() == aid.lower() or _HERMES_AUTO_NAME_RE.fullmatch(cur):
        return canonical
    return cur


def normalize_hermes_agent(doc: dict[str, Any], entry: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Hermes 에이전트의 자동 생성 이름을 `Hermes · <profile>` 로 통일한다(사용자 지정 별칭은 보존)."""
    if not isinstance(doc, dict):
        return doc
    prof = hermes_profile_of_agent(doc, entry)
    if not prof:
        return doc
    name = hermes_display_name(prof, doc.get("name"), doc.get("id"))
    return {**doc, "name": name} if name != doc.get("name") else doc


def normalize_names(doc: dict[str, Any], entry: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """자동으로 붙은 이름만 지금 규칙으로 읽는다 - Hermes 의 프로필 이름과, 이름이 바뀐 하네스(Grok → Grok Build, D862). 사람이 지은 이름은 그대로다."""
    from backend import grok_build

    return grok_build.named(normalize_hermes_agent(doc, entry))


def roster_dir() -> Path:
    return storage.registry_dir() / ROSTER_DIRNAME


_SCHEMA_PATH = Path(__file__).resolve().parent / "schema" / "agent.schema.json"


def schema_path() -> Path:
    return _SCHEMA_PATH


def state_root() -> Path:
    return storage.root()


def state_file(folder: Path, name: str) -> Optional[Path]:
    """상태 폴더(`config/agent-state` 와 그 아래)의 `<name>.json` - 파일은 그 폴더 안이고 폴더는 이 데이터 뿌리 안일 때만. 폴더의 자리는 요청 범위마다 한 번만
    푼다 - 목록 하나가 같은 폴더를 에이전트마다 다시 풀었다."""
    path = safepath.child(folder, name, ".json")
    root = state_root()
    if path is None or not read_scope.once(("roster.state_folder", str(root), str(folder)), lambda: safepath.inside(root, folder)):
        return None
    return path


def state_path(agent_id: str) -> Optional[Path]:
    if not _ID_RE.fullmatch(agent_id) or safepath.reserved_device_name(agent_id):
        return None
    return state_file(state_root() / "config" / "agent-state", agent_id)


def _read_agent(p: Path) -> dict[str, Any]:
    doc = json.loads(atomic_io.read_text(p))
    if not isinstance(doc, dict):
        return doc
    root = state_root()
    if doc.get("id") == p.stem and (root / "config" / "agent-state").is_dir():
        _apply_state(doc, state_path(p.stem))
    return normalize_names(doc)


def _apply_state(doc: dict[str, Any], path: Optional[Path]) -> None:
    if path is None:
        return
    try:
        state = json.loads(atomic_io.read_text(path))
    except (FileNotFoundError, ValueError):
        return
    except OSError:
        if _STRICT_IO.get():
            raise
        return
    if not isinstance(state, dict):
        return
    if isinstance(state.get("enabled"), bool):
        doc["enabled"] = state["enabled"]
    if "last_probe" in state and (state["last_probe"] is None or isinstance(state["last_probe"], dict)):
        doc["last_probe"] = state["last_probe"]
    if isinstance(state.get("headless"), dict) and isinstance(doc.get("engine"), dict):
        doc["engine"]["headless"] = state["headless"]


def _save_roster(p: Path, row: dict[str, Any]) -> None:
    path = state_path(p.stem)
    if path is None:
        raise ValueError("Invalid agent state path")
    try:
        previous = json.loads(atomic_io.read_text(p))
    except (FileNotFoundError, ValueError):
        previous = None
    definition = {key: value for key, value in row.items() if key not in _STATE_FIELDS}
    state = {key: row[key] for key in _STATE_FIELDS if key in row}
    headless = (row.get("engine") or {}).get("headless")
    if isinstance(headless, dict) and headless.get("measured_on"):
        state["headless"] = headless
        engine = {**row["engine"]}
        engine.pop("headless")
        if isinstance(previous, dict) and isinstance(previous.get("engine"), dict):
            declared = (previous.get("engine") or {}).get("headless")
            if isinstance(declared, dict) and not declared.get("measured_on"):
                engine["headless"] = declared
        definition["engine"] = engine

    try:
        before = path.read_bytes()
    except FileNotFoundError:
        before = None
    # 요청 본문에서는 받지 않는다. 지침을 비웠을 때 자기 파일이었던 판만 삭제 때까지 기억한다.
    if isinstance(previous, dict) and not (row.get("harness") or {}).get("soul"):
        from backend import agent_prompts

        try:
            old = (previous.get("harness") or {}).get("soul")
            if old == f"{p.stem}.md":
                if stamp := agent_prompts.own_stamp(p.stem):
                    state["cleared_prompt"] = stamp
            elif not old and before:
                saved = json.loads(before)
                if isinstance(saved, dict) and "cleared_prompt" in saved:
                    state["cleared_prompt"] = saved["cleared_prompt"]
        except (OSError, ValueError):
            pass
    # 기존 정의를 갱신하기 전에 실측을 보존한다. 새 편의 상태는 정의가 생긴 뒤에만 읽힌다.
    if state or before is not None:
        _write_atomic(path, state)
    try:
        if previous != definition:
            _write_atomic(p, definition)
    except OSError:
        if before is not None:
            atomic_io.write_bytes(path, before)
        elif state:
            atomic_io.unlink(path, missing_ok=True)
        raise


def _write_atomic(p: Path, doc: dict[str, Any]) -> None:
    """storage._write_json_atomic 과 같은 규약 — tmp + os.replace, 그리고 **LF 고정**.

    `newline` 을 빼면 Windows 에서 `\\n` 이 `\\r\\n` 으로 번역돼 git 추적 파일이 통째로
    뒤집힌다. `AGENTS.md` 「알려진 함정」 참조. 구현은 `backend/atomic_io.py` 한 곳이다(Windows 공유 위반 재시도·tmp 정리).
    """
    atomic_io.write_json(p, doc)


# `GET /registry/roster` 가 얹는 파생 필드 — 저장본·스키마에는 없다(S1 node-edge-diet, 2026-09-04).
# 응답에만 있는 파생 칸(S1 조인 둘 + S10 의 유효 모드·전송로 둘). `save_agent` 가 벗긴다 — 그래서 이름이 manifest 칸
# (`harness_mode`·`transport`)과 **다르다**: 같으면 사용자가 손으로 적은 manifest 값까지 저장에서 사라진다.
DERIVED_KEYS = ("harness_id", "harness_name", "effective_harness_mode", "effective_transport", "pty_carries", "recommended",
                "eligibility", "chat_permissions", "chat_commands", "chat_resume", "agent_class", "specialized", "on_local_model", "local_model", *agent_faces.PROFILE)


def model_entry(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    """manifest 의 `engine.model_id` 가 가리키는 `models.json` 엔트리. 없으면 None."""
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}     # 손편집 파일 - 목록의 파생 칸이 이 읽기를 지난다
    mid = engine.get("model_id")
    if not isinstance(mid, str) or not mid:
        return None
    from backend import availability

    by_id = read_scope.once(
        ("roster.models_by_id", availability.display_only()),
        lambda: {m["id"]: m for m in storage.list_models() if isinstance(m, dict) and isinstance(m.get("id"), str)},
    )
    return by_id.get(mid)


_model_entry = model_entry


def model_rows() -> list[dict[str, Any]]:
    """카탈로그를 채운 등록 모델 행 전부(`registry/models.json`) — 프로브 없이 파일과 카탈로그, 그 CLI 가 이미 말한 새 모델(`model_discovery.with_new_models`)만 읽는다.

    `storage.list_models()` 는 인증 CLI 프로브를 실행할 수 있다. 대화 · 위임 판정 경로는 선언과 기존 관측만 읽고,
    최종 프리플라이트는 기존 실행 경로에 맡긴다. 파일이 없거나 깨졌으면 빈 목록이다."""
    from backend import model_discovery

    def _load() -> list[dict[str, Any]]:
        try:
            rows = storage.read_model_rows()
        except (OSError, ValueError):
            return []
        return model_discovery.with_new_models(rows)

    # 요청 범위 안에서는 `storage.read_model_rows()` 투영본과 발견 병합을 한 번만 짓는다(D927)
    return list(read_scope.once(("roster.model_rows", str(storage.registry_dir())), _load))


def model_row(model_id: Any) -> Optional[dict[str, Any]]:
    """등록 모델 한 행 — 없으면 None. 프로브를 돌리지 않는다(`model_rows` 와 같은 읽기).

    에이전트 문서를 받아 `storage.list_models()` 를 읽는 `model_entry(doc)` 와 달리 모델 id 를 받는다."""
    if not isinstance(model_id, str) or not model_id:
        return None
    # 같은 id 가 두 줄이면 첫 줄이 그 모델이다 - `storage.save_model` 도 첫 줄을 고친다
    by_id = read_scope.once(
        ("roster.model_row_by_id", str(storage.registry_dir())),
        lambda: {row["id"]: row for row in reversed(model_rows()) if isinstance(row.get("id"), str)},
    )
    return by_id.get(model_id)


def declared_entry(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    """`model_entry` 와 같은 행의 선언만 - 가용성을 계산하지 않아 벤더 명령을 띄우지도 기다리지도 않는다. 엔진이 10초마다 읽는 목록이 쓴다(D864)."""
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    mid = engine.get("model_id")
    if not isinstance(mid, str) or not mid:
        return None
    return read_scope.once("roster.declared_by_id", lambda: {row["id"]: row for row in model_rows() if isinstance(row.get("id"), str)}).get(mid)


def command_of(doc: dict[str, Any]) -> Optional[str]:
    """manifest 가 가리키는 실행 파일 이름. `engine.command` 가 우선, 없으면 models.json 행. 문자열이 아닌 값은 이름이 아니다."""
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    cmd = engine.get("command")
    if isinstance(cmd, str) and cmd.strip():
        return cmd.strip()
    cmd = (model_entry(doc) or {}).get("command")           # 행은 명령이 없을 때만 읽는다(`storage.list_models` 는 프로브를 띄울 수 있다)
    return cmd.strip() if isinstance(cmd, str) and cmd.strip() else None


def harness_row(doc: dict[str, Any], entry: Optional[dict[str, Any]] = None,
                cmd: Optional[str] = None) -> Optional[dict[str, Any]]:
    """이 에이전트가 닿는 하네스 카탈로그 행 — pty 전송로와 **같은 조인**(`harness_row_for`).

    로스터 id → 카탈로그 id → `models.json` 의 `command` ↔ `detect`. 여기 말고 다른 곳에서
    다시 계산하지 않는다(화면이 자기 표를 들면 두 벌이 되어 갈라진다). CLI·dsh 런타임만 —
    HTTP 런타임은 띄울 명령이 없다.
    """
    if doc.get("runtime") not in ("cli", "dsh"):
        return None
    from backend.executor.sessions import harness_row_for

    merged = {**(entry or {}), **({"command": cmd} if cmd else {})}
    return harness_row_for(str(doc.get("id") or ""), merged)


_harness_row = harness_row


def has_terminal(doc: dict[str, Any], entry: Optional[dict[str, Any]] = None,
                 cmd: Optional[str] = None) -> bool:
    if on_custom_endpoint(entry) if entry is not None else agent_on_custom_endpoint(doc):
        return False
    row = harness_row(doc, entry, cmd)
    return bool(row and row.get("launch"))


def on_custom_endpoint(entry: Optional[dict[str, Any]]) -> bool:
    """이 모델 행이 다른 벤더의 끝점으로 향한 하네스 행인가(모델 카탈로그, D487). 그런 에이전트의 대화형 터미널은 하네스의 TUI 를 **구독 로그인**으로 띄운다 -
    끝점의 주소 · 키가 실리지 않아 사용자는 DeepSeek 을 쓴다고 믿는데 구독 쿼터가 쓰인다. 그래서 터미널 · PTY 기본 전송은 이 행에 없다."""
    from backend import model_catalog

    return model_catalog.endpoint_of(entry) is not None


def agent_on_custom_endpoint(doc: dict[str, Any]) -> bool:
    """에이전트의 모델 행이 카탈로그가 합성하는 끝점 행(`<하네스>-<끝점>`)인가 - `models.json` 을 읽지 않고 카탈로그(stat 캐시)만 본다. `default_transport` 가 노드마다
    불리므로 행을 찾으려고 목록을 매번 읽으면 실행 시작이 카탈로그를 여러 번 읽는다(`tests/surface/test_chat_dials.py` 가 한 번뿐임을 잰다)."""
    from backend import model_catalog

    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    mid = engine.get("model_id")
    return isinstance(mid, str) and mid in model_catalog.synthesized_row_ids()


_has_terminal = has_terminal


def harness_of(doc: dict[str, Any]) -> dict[str, Any]:
    """`{harness_id, harness_name}` — 캔버스 캡션 2행이 쓰는 하네스 표시명(S1 node-edge-diet, 2026-09-04).

    행이 없으면(예 `delp` 는 `runtime: dsh` 라 카탈로그에 없다) 둘 다 None 이고 화면이 폴백을 그린다.
    """
    return _harness_fields(harness_row(doc, model_entry(doc), command_of(doc)))


def _harness_fields(row: Optional[dict[str, Any]]) -> dict[str, Any]:
    if not row:
        return {"harness_id": None, "harness_name": None}
    return {"harness_id": row.get("id"), "harness_name": row.get("name") or row.get("id")}


def chat_commands_of(row: Optional[dict[str, Any]]) -> list[dict[str, str]]:
    """Chat 입력창의 `/` 목록(D523) — 하네스 카탈로그 행의 `chat.commands` 그대로(`[{name, action}]`, CLI 에 글 그대로 가는 `cli` 줄은
    화면 문구 `label` 까지 — D533). 행이 없거나 적지 않았으면 빈 목록이다.

    정본은 `registry/harnesses.json` 한 곳이다. 지금 쓸 수 있는가(모델 칩이 보이나 · 앱 안 로그인이 있나)는 화면이 그 에이전트의 칩 · 상태로
    가른다(`frontend/src/lib/chatCommands.js`) — 여기는 이름과 동작만 옮긴다. 모양이 틀린 줄은 건너뛴다(governance 시험이 표를 잰다)."""
    chat = row.get("chat") if isinstance(row, dict) else None
    items = chat.get("commands") if isinstance(chat, dict) else None
    if not isinstance(items, list):
        return []
    return [{"name": c["name"], "action": c["action"],
             **({"label": c["label"]} if c["action"] == "cli" and isinstance(c.get("label"), str) else {})}
            for c in items if isinstance(c, dict) and isinstance(c.get("name"), str) and isinstance(c.get("action"), str)]


def slash_command_refusal(doc: dict[str, Any], node: dict[str, Any], models: list[dict[str, Any]], *,
                          run_permission: str, run_network: Optional[bool]) -> Optional[str]:
    """Chat 의 `/` 명령을 이 에이전트의 CLI 에 글 그대로 넘길 수 있는가(D533) — 넘기면 None, 아니면 까닭(영어, 400 에 실린다).

    `node` 는 평탄화가 끝난 즉석 노드, `models` 는 같은 요청이 읽은 모델 목록이다(목록을 다시 읽지 않는다). 다섯이 다 서야 한다 —
    (1) 하네스 행이 `cli` 줄을 적었다(그 CLI 가 헤드리스에서 명령을 펼친다고 공식 문서로 확인했다), (2) 노드가 실제로 도는 모델 행의 어댑터가
    프롬프트를 글 그대로 넘긴다(`passes_slash_commands`), (3) 실효 하네스 모드가 상속이다 — 격리 모드의 claude 는 `--disable-slash-commands` 를
    단다(불변식 7). 다른 벤더의 끝점으로 향한 행은 어댑터가 상속을 받지 않고 격리로 돈다. (4) 헤드리스 턴이다 — 터미널(`transport: pty`)은 플래그를
    받지 않는다. (5) 그 턴의 권한 단과 네트워크 요청을 어댑터가 프롬프트
    밖의 장치로 건다 — 명령 턴은 패스스루의 꼬리(계획 · 조사 모드 · 네트워크 안내)를 싣지 못하므로, 그 꼬리가 유일한 길(`prompt-only`)인 선택은
    명령 턴에서 사라진다(Antigravity 의 네트워크 허용 · 차단). 판정은 러너와 같은 `permissions` 한 벌이다(`run_permission` · `run_network` 는 요청의 값)."""
    from backend import permissions
    from backend.executor.adapters import network_enforcement, passes_slash_commands, permission_enforcement
    from backend.executor.adapters.isolation import harness_mode_of

    def entry(mid: Any) -> Optional[dict[str, Any]]:
        return next((m for m in models if isinstance(m, dict) and m.get("id") == mid), None) if mid else None

    engine = doc.get("engine") or {}
    row = harness_row(doc, entry(engine.get("model_id")), (engine.get("command") or "").strip() or None)
    if not any(c["action"] == "cli" for c in chat_commands_of(row)):
        return "its CLI doesn't run slash commands in headless mode"
    runs = entry((node.get("model") or {}).get("id"))
    if runs is None or not passes_slash_commands(runs):
        return "its adapter doesn't hand the message to the CLI unchanged"
    if harness_mode_of(node) != INHERIT or on_custom_endpoint(runs):
        return "slash commands reach its CLI only when it runs with its own settings (inherit mode)"
    if node.get("transport") == "pty":
        # 명령 펼침은 헤드리스에서 확인했고, 터미널(TUI)은 권한 · 네트워크 플래그를 받지 않는다 — 꼬리도 없는 명령 턴에서는 그 선택이 다 사라진다
        return "slash commands reach its CLI only in headless turns, and a terminal (pty) turn carries no permission or network flags"
    ceiling = permission_ceiling(doc)
    granted = permissions.granted(node, run_permission, ceiling=ceiling)
    native = permissions.native(node, run_permission, single_model=True, ceiling=ceiling)
    if permission_enforcement(runs, native) == "prompt-only":
        return f"its '{granted}' permission is only an instruction in the prompt, and a slash command carries no instructions"
    network, _ = permissions.network_request(node, None, granted, run_network, run_permission)
    if network is not None and network_enforcement(runs, native, network) == "prompt-only":
        choice = "allowing" if network else "blocking"
        return f"{choice} the network is only an instruction in the prompt for this agent, and a slash command carries no instructions"
    return None


def _pty_carries(doc: dict[str, Any]) -> tuple[str, ...]:
    from backend import default_model
    from backend.terminal import hooks

    if not hooks.PTY_DIALS:                  # 실측 전 — 행을 찾을 것도 없다(목록 조회를 늘리지 않는다)
        return ()
    return default_model.dials_for("pty", harness_row(doc, None, command_of(doc)))


def with_harness(doc: dict[str, Any]) -> dict[str, Any]:
    """로스터 문서 + 파생 필드(하네스 표시명 · 유효 모드 · 전송로 · PTY 다이얼 · `/` 목록 · 기반/커스텀). 저장본에는 없다 — `roster.save_agent` 가 되돌아온 문서에서 벗긴다.

    `effective_harness_mode`·`effective_transport`(S10) 는 화면이 "이 에이전트의 노드는 어떤 모드·전송로로 도는가" 를
    알아야 인스펙터 가족과 pane 판정을 할 수 있어서다 — 기본은 파일이 아니라 `roster.default_*` 함수가 내므로 화면이
    다시 계산하면 두 벌이 된다(D106). 노드가 `harness_mode`·`transport` 를 명시하면 그것이 이긴다.
    `agent_class`(D705) · `specialized`(D769)는 판정 그대로다 — Agent Hub 홈은 특화만, Providers 는 그 밖의 기반을 싣는다(화면이 다시 짓지 않는다).
    `on_local_model` 은 로컬 모델로 도는 편이고(D768) `local_model` 은 그 모델의 이름이다(D810) — 얼굴의 작은 로고가 그 모델의 로고가 된다. 그 모델이 어느
    컴퓨터에서 도는가는 여기 없다(D811 — Labs 의 모델은 옮길 수 있어 `local_models.runs_here` 가 부를 때 묻는다).
    """
    entry = model_entry(doc)
    row = harness_row(doc, entry, command_of(doc))                 # 하네스 조인은 한 번 — 표시명과 `/` 목록이 같은 행을 읽는다
    from backend import agent_pictures, chat_local_agents
    local = chat_local_agents.runs_on(doc, entry)
    caps = {"capabilities": {**doc["capabilities"], "permission": "enforced"}} if isinstance(doc.get("capabilities"), dict) and _on_own_harness(entry) else {}
    return {**doc, **caps, **agent_pictures.profile(doc), **_harness_fields(row), "base_version": repository_edit.version_of(doc),
            "chat_commands": chat_commands_of(row),
            "effective_harness_mode": default_harness_mode(doc),
            "effective_transport": default_transport(doc),
            # 터미널 launch 가 싣는 다이얼(`hooks.PTY_DIALS`, 실측) — 화면이 PTY 노드의 기본 모델 · 강도를 말할지 정한다.
            # 서버 평탄화(`default_model.node_carries`)와 같은 행 · 같은 표다.
            "pty_carries": list(_pty_carries(doc)),
            "agent_class": agent_class(doc),
            "specialized": is_specialized(doc),
            "on_local_model": local,
            "local_model": chat_local_agents.model_name(entry) if local else None}


def _launch_only(doc: dict[str, Any], engine: dict[str, Any]) -> bool:
    """`surface: pty` 이고 하네스 카탈로그에 **띄울 argv 가 있는 행**이 있나 (D110).

    면제의 근거가 `registry/harnesses.json` 이라는 **파일**이지 호출자의 주장이 아니다 —
    `surface: "pty"` 만 적으면 통과시키면 누구나 그 한 줄로 검증을 우회한다.
    (지연 임포트 — `harness_catalog` 가 이 모듈을 임포트한다.)
    """
    if doc.get("surface") != "pty":
        return False
    try:
        from backend import harness_catalog
    except Exception:  # noqa: BLE001 — 카탈로그를 못 읽으면 면제도 없다(엄격한 쪽으로)
        return False
    row = harness_catalog.row_for(doc.get("id"), (engine.get("command") or "").strip())
    return bool(row and row.get("launch"))


def validate_agent(doc: dict[str, Any]) -> list[str]:
    """manifest 검증 — 오류 문자열 목록(빈 리스트 = 통과).

    `storage.validate_model_entry` 와 같은 관용구다(예외가 아니라 목록). JSON Schema 는
    모양만 보므로 여기서 의미를 더한다 — 스키마가 표현 못 하는 것만.
    """
    errs: list[str] = []
    if not isinstance(doc, dict):
        return ["agent manifest must be an object"]
    if doc.get("account") is not None:
        from backend.accounts import store as accounts
        try:
            account = accounts.validate(doc["account"])
            if accounts.vendor_of(doc) != account["vendor"]:
                errs.append("Account type does not match the agent")
            env = (doc.get("engine") or {}).get("env") or {}
            if env.get(accounts.ENV_NAMES[account["vendor"]]) != account["config_dir"]:
                errs.append("Account directory must match the native config environment")
        except (ValueError, TypeError, AttributeError) as exc:
            errs.append(str(exc))
    if "enabled" in doc and not isinstance(doc["enabled"], bool):
        errs.append("enabled must be true or false")

    aid = (doc.get("id") or "").strip()
    if not aid:
        errs.append("id is empty")
    elif not _ID_RE.fullmatch(aid):
        errs.append(f"id '{aid}': lowercase letters, digits, - _ only; must start with a letter; 32 chars max")

    if not isinstance(doc.get("name"), str) or not visible_name(doc["name"]):
        errs.append("name is empty")

    runtime = doc.get("runtime")
    if runtime not in _RUNTIMES:
        errs.append("runtime must be one of " + "|".join(_RUNTIMES))

    engine = doc.get("engine")
    if not isinstance(engine, dict) or not engine:
        errs.append("engine is empty")
        engine = {}

    # runtime 별 최소 요구. dsh 는 실측 전이라 preset 만 본다(D96).
    if runtime == "cli":
        # ⚠️ 아래 문자열들은 **사용자가 읽는다**(400 응답의 detail 로 화면에 그대로 뜬다).
        # 그래서 영어다 — 개발자에게 하는 말은 이런 주석 자리로 옮긴다.
        # `model_id` 는 내장 어댑터를 재사용한다는 뜻이고, `args` 를 문자열로 받지 않는 것은
        # 셸 인용 규칙이 되살아나 주입면이 되기 때문이다(D62).
        if not engine.get("model_id") and not (engine.get("command") or "").strip():
            errs.append("runtime=cli needs engine.model_id or engine.command")
        args = engine.get("args")
        if engine.get("command") and not engine.get("model_id"):
            if _launch_only(doc, engine):
                # `surface: pty` + 카탈로그에 `launch` 가 있는 행 → 실행 선언이 **표에** 있다
                # (D110). args 를 요구하면 짐작해서 채우게 되고, 그것이 D106 이 막은 자리다.
                pass
            elif not isinstance(args, list) or not args:
                errs.append("engine.args must be a non-empty array of argv items, not a string")
            elif not any("{prompt}" in a for a in args) and not engine.get("stdin"):
                errs.append("engine.args must contain {prompt}, or set engine.stdin=true")
    elif runtime in HTTP_RUNTIMES:
        # model_id 가 있으면 base_url·model 은 그 엔트리에서 온다 — cli 와 같은 단락. HTTP 런타임 전부가 같은 칸을 쓴다(S13·D134).
        if not engine.get("model_id"):
            base = (engine.get("base_url") or "").strip()
            if not base.startswith(("http://", "https://")):
                errs.append(f"runtime={runtime} needs engine.model_id or engine.base_url (http/https)")
            if not (engine.get("model") or "").strip():
                errs.append(f"runtime={runtime} needs engine.model_id or engine.model")
    elif runtime == "dsh":
        if not (engine.get("preset") or "").strip():
            errs.append("runtime=dsh needs engine.preset")

    # manifest v2 — 프로브 실측 필드(M1). 짐작으로 채운 모양을 여기서 걸러낸다.
    if doc.get("surface") not in (None, *_SURFACES):
        errs.append("surface must be headless|pty")
    if doc.get("harness_mode") not in (None, *HARNESS_MODES):
        errs.append("harness_mode must be inherit|isolated")
    if doc.get("transport") not in (None, *TRANSPORTS):
        errs.append("transport must be headless|pty")
    if doc.get("memory_provider") not in (None, *MEMORY_PROVIDERS):
        errs.append("memory_provider must be nabla|native|hybrid")
    hl = engine.get("headless")
    distro = engine.get("wsl_distro")
    if distro is not None:
        if not isinstance(distro, str) or not distro or len(distro) > 128 or any(ord(c) < 32 for c in distro):
            errs.append("engine.wsl_distro must be a distribution name")
        if (doc.get("surface") != "pty" or doc.get("harness_mode") != "inherit"
                or doc.get("transport") == "headless" or hl or engine.get("model_id")):
            errs.append("WSL agents require an inherited terminal launch without a headless declaration")
    if hl is not None:
        if not isinstance(hl, dict) or not isinstance(hl.get("args"), list) or not hl["args"]:
            errs.append("engine.headless.args must be a non-empty array")
        elif (not any("{prompt}" in a for a in hl["args"] if isinstance(a, str))
              and not engine.get("stdin")):
            errs.append("engine.headless.args must contain {prompt}, or set engine.stdin=true")
    st = engine.get("stream")
    if st is not None:
        if not isinstance(st, dict) or st.get("format") not in STREAM_FORMATS:
            errs.append("engine.stream.format must be one of " + "|".join(STREAM_FORMATS))
        elif not isinstance(st.get("args", []), list):
            errs.append("engine.stream.args must be an array")
    rs = engine.get("resume")
    if rs is not None:
        if not isinstance(rs, dict) or not isinstance(rs.get("args"), list) or not rs["args"]:
            errs.append("engine.resume.args must be a non-empty array")
        elif (rs.get("token_path") not in RESUME_NO_TOKEN
              and not any("{session}" in a for a in rs["args"] if isinstance(a, str))):
            errs.append("engine.resume.args must contain {session} unless token_path is cwd|last")
    if doc.get("last_probe") is not None and not isinstance(doc.get("last_probe"), dict):
        errs.append("last_probe must be an object")

    # 참조 자산 실재 — validator._check_registry 와 같은 판정을 여기서도 한다.
    soul = (doc.get("harness") or {}).get("soul")
    if soul:
        # 한 조각 이름만(D117) — 파일 존재만 보면 `../../.env` 같은 이름이 통과해 프롬프트에 실린다(감사 S-3)
        sp = safepath.child(storage.registry_dir() / "souls", soul)
        if sp is None or not sp.is_file():
            errs.append(f"harness.soul '{soul}' not found in registry/souls/")

    caps = doc.get("capabilities") or {}
    if caps.get("permission") not in (None, *_PERMISSIONS):
        errs.append("capabilities.permission must be enforced|unenforced")
    if caps.get("workspace") not in (None, *_WORKSPACES):
        errs.append("capabilities.workspace must be none|optional|required")

    # 에이전트 스킬(D157) — 모양만 본다. 저장소에 있는가 · 초안이 아닌가는 **새로 붙이는** 편만 `save_agent` 가 잰다: 이미 붙은 편이
    # 나중에 초안이 되거나 손으로 지워져도 프로브 · 기본 모델 저장이 이 에이전트를 다시 쓸 수 있어야 한다(K1a-D6).
    skills = (doc.get("harness") or {}).get("skills")
    if skills is not None:
        if not isinstance(skills, list) or not all(isinstance(s, str) and _SKILL_FILE_RE.fullmatch(s) for s in skills):
            errs.append("harness.skills must list skill file names from the library (name.md)")
        elif len(skills) > MAX_AGENT_SKILLS:
            errs.append(f"An agent can hold at most {MAX_AGENT_SKILLS} skills")
        elif len(set(skills)) != len(skills):
            errs.append("harness.skills lists the same skill twice")
    for key, cap, pattern in (("evals", 16, re.compile(r"[a-z0-9_]{1,64}")),
                              ("repository_bundles", MAX_AGENT_BUNDLES, re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*"))):
        values = (doc.get("harness") or {}).get(key)
        if values is not None and (not isinstance(values, list) or len(values) > cap
                                   or not all(isinstance(value, str) and len(value) <= 64 and pattern.fullmatch(value) for value in values)
                                   or (isinstance(values, list) and len(set(values)) != len(values))):
            errs.append(f"harness.{key} must contain at most {cap} unique library identifiers")

    # ⚠️ 배역의 것을 에이전트에 담으려는 시도를 여기서 막는다(D95).
    stray = [k for k in ("rubric", "memory", "role_prompt")
             if k in (doc.get("harness") or {})]
    if stray:
        errs.append("harness cannot hold " + "·".join(stray)
                    + " — those belong to the node that plays the role (D95)")
    errs += _spec_problems(doc)
    # CLI 자기 설정 표지(engine.model_source) — 규칙 한 벌은 backend/default_model.py
    from backend import default_model

    errs += default_model.manifest_problems(doc)
    return errs


def _whole(value: Any, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _plain(value: Any, cap: int, *, flag_safe: bool = False) -> bool:
    """한 줄 글자 1~cap 자, 제어 문자 없음. `flag_safe` 면 `-` 로 시작하지 않는다 — 덮개가 그 값을 argv 한 칸으로 넘기므로
    `--foo` 꼴의 값이 플래그로 읽히지 않게 한다."""
    return (isinstance(value, str) and 0 < len(value) <= cap and not any(ord(c) < 32 for c in value)
            and not (flag_safe and value.startswith("-")))


def _spec_problems(doc: dict[str, Any]) -> list[str]:
    """명세 v2 의 판 · 칸 모양(D195 · PRD §4.2). 의미 검사(정의 위생 · 바인딩 · 켜짐 판정)는 쓰기 문 `agent_specs` 가 한다.

    여기 문자열은 저장 거절의 detail 로 화면에 뜬다 — 영어다."""
    errs: list[str] = []
    schema, revision = doc.get("schema"), doc.get("revision")
    if schema is not None and (schema is True or schema != SPEC_VERSION):
        errs.append(f"schema must be {SPEC_VERSION}")
    if schema == SPEC_VERSION and schema is not True:
        if not _whole(revision, 1, 10**9):
            errs.append("revision must be a whole number from 1")
    elif revision is not None:
        errs.append(f"revision needs schema {SPEC_VERSION}")
    made = (doc.get("provenance") or {}).get("made_as") if isinstance(doc.get("provenance"), dict) else None
    if made is not None and made not in MADE_AS:
        errs.append("provenance.made_as must be base|custom")
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    present = [k for k in SPEC_HARNESS_KEYS if k in harness]
    if present and schema != SPEC_VERSION:
        errs.append("harness." + "·".join(present) + f" need schema {SPEC_VERSION} (agents built in Studio)")
    for key, allowed in (("soul_mode", SOUL_MODES), ("permission", PERMISSION_CEILINGS), ("base_layer", BASE_LAYERS)):
        if key in harness and harness[key] not in allowed:
            errs.append(f"harness.{key} must be " + "|".join(allowed))
    rules = harness.get("tool_rules")
    if "tool_rules" in harness:
        if not isinstance(rules, dict) or set(rules) - {"allow", "deny"}:
            errs.append("harness.tool_rules takes allow and deny lists only")
        else:
            for side in ("allow", "deny"):
                lines = rules.get(side, [])
                if (not isinstance(lines, list) or len(lines) > MAX_TOOL_RULES
                        or not all(_plain(x, 200, flag_safe=True) for x in lines)):
                    errs.append(f"harness.tool_rules.{side} must list up to {MAX_TOOL_RULES} rules of 200 characters, "
                                "one rule per line in the harness's own syntax")
    plugins = harness.get("harness_plugins")
    if "harness_plugins" in harness and (
            not isinstance(plugins, list) or len(plugins) > MAX_HARNESS_PLUGINS
            or not all(isinstance(p, str) and _HARNESS_PLUGIN_RE.fullmatch(p) for p in plugins)
            or len(set(plugins)) != len(plugins)):
        errs.append(f"harness.harness_plugins must list up to {MAX_HARNESS_PLUGINS} unique plugin names as the harness shows them")
    if "hooks" in harness:
        errs += _hook_problems(harness.get("hooks"))
    if "subagents" in harness:
        errs += _subagent_problems(harness.get("subagents"))
    limits = harness.get("fanout_limits")
    if "fanout_limits" in harness and (
            not isinstance(limits, dict) or set(limits) - set(FANOUT_CAPS)
            or not all(_whole(limits[k], 1, FANOUT_CAPS[k]) for k in limits)):
        errs.append("harness.fanout_limits takes max_concurrent (1-128) and max_depth (1-8)")
    return errs


def _hook_problems(hooks: Any) -> list[str]:
    if not isinstance(hooks, list) or len(hooks) > MAX_HOOKS:
        return [f"harness.hooks must list up to {MAX_HOOKS} hooks"]
    errs: list[str] = []
    for i, hook in enumerate(hooks, 1):
        if not isinstance(hook, dict) or set(hook) - {"event", "matcher", "command", "timeout_s"}:
            errs.append(f"Hook {i} takes event, matcher, command and timeout_s only")
            continue
        if hook.get("event") not in HOOK_EVENTS:
            errs.append(f"Hook {i}: event must be " + "|".join(HOOK_EVENTS))
        command = hook.get("command")
        if isinstance(command, str):
            errs.append(f"Hook {i}: command must be a list of arguments, not a shell string")
        elif (not isinstance(command, list) or not 1 <= len(command) <= 32
              or not all(_plain(a, 1000) for a in command)):
            errs.append(f"Hook {i}: command must be 1-32 arguments of one line each")
        if "matcher" in hook and not _plain(hook["matcher"], 200):
            errs.append(f"Hook {i}: matcher must be one line of up to 200 characters")
        if "timeout_s" in hook and not _whole(hook["timeout_s"], 1, 600):
            errs.append(f"Hook {i}: timeout_s must be 1-600 seconds")
    return errs


def _subagent_problems(subagents: Any) -> list[str]:
    if not isinstance(subagents, list) or len(subagents) > MAX_SUBAGENTS:
        return [f"harness.subagents must list up to {MAX_SUBAGENTS} subagents"]
    errs: list[str] = []
    names: list[str] = []
    for i, sub in enumerate(subagents, 1):
        if not isinstance(sub, dict) or set(sub) - {"name", "description", "prompt", "tools", "model"}:
            errs.append(f"Subagent {i} takes name, description, prompt, tools and model only")
            continue
        name = sub.get("name")
        if not isinstance(name, str) or not _SUBAGENT_NAME_RE.fullmatch(name):
            errs.append(f"Subagent {i}: name must be lowercase letters, digits and -, starting with a letter, 32 characters max")
        else:
            names.append(name)
        if not _plain(sub.get("description"), 1000):
            errs.append(f"Subagent {i}: description must be one line of up to 1000 characters")
        prompt = sub.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > SUBAGENT_PROMPT_CAP or "\x00" in prompt:
            errs.append(f"Subagent {i}: instructions must be 1-{SUBAGENT_PROMPT_CAP} characters")
        tools = sub.get("tools")
        if "tools" in sub and (not isinstance(tools, list) or len(tools) > MAX_TOOL_RULES
                               or not all(_plain(t, 200, flag_safe=True) for t in tools)):
            errs.append(f"Subagent {i}: tools must list up to {MAX_TOOL_RULES} tool names")
        if "model" in sub and not (isinstance(sub["model"], str) and _ARGV_VALUE_RE.fullmatch(sub["model"])):
            errs.append(f"Subagent {i}: model must be a model name the harness accepts")
    if len(set(names)) != len(names):
        errs.append("Two subagents share a name")
    return errs


_MADE_UP = re.compile(r".+ on this machine(?: \(.*\))?\.")


def about(doc: dict[str, Any]) -> str:
    """사람이 읽을 설명. 카탈로그로 등록할 때 지은 문장(`<이름> on this machine (<경로>).`, `harness_catalog`)은 이름을 되풀이하고 이 PC 의 경로를 보일 뿐이라 빈 글이다."""
    text = " ".join(str(doc.get("description") or "").split())
    made = isinstance(doc.get("provenance"), dict) and doc["provenance"].get("source") == "harness-catalog"
    return "" if made and _MADE_UP.fullmatch(text) else text


def agent_class(doc: Any) -> str:
    """기반(`base`)인가 커스텀(`custom`)인가 — 판정 한 곳(D172 §5.5 · D195). `schema` 판도 바인딩 유무도 보지 않는다.

    1. 만든 길이 찍은 표지(`provenance.made_as`)가 있으면 그것이다 — 쓰기 길이 찍고, 요청 본문이 적은 값은 받지 않는다.
    2. 표지 없는 옛 파일은 다시 쓰지 않고 서버가 써 온 출처의 표로 읽는다 — `harness-catalog` · `scan` 은 기반, `form` 은
       dsh 빌더(`runtime: dsh`)와 등록 폼(`from_model_entry` — 출처가 그 모델 행의 명령 · 주소)이면 기반이고 짓는 길의 출처
       (`CUSTOM_ORIGINS`)는 커스텀이다. 출처가 없는 가져온 Hermes 프로필은 가져오기의 근거 둘(기록 + 실행 정체성)이 설 때만 기반이다.
    3. 그 밖(출처 없음 · 표 밖 · `bundle` · `file`)은 커스텀이다 — 모르는 것은 닫힌 쪽이다.
    """
    if not isinstance(doc, dict):
        return CUSTOM
    prov = doc.get("provenance") if isinstance(doc.get("provenance"), dict) else {}
    if prov.get("made_as") in MADE_AS:
        return str(prov["made_as"])
    source = prov.get("source")
    if source in ("harness-catalog", "scan"):
        return BASE
    if source == "form":
        origin = prov.get("origin")
        if origin in CUSTOM_ORIGINS:
            return CUSTOM
        if doc.get("runtime") == "dsh":
            return BASE
        entry = declared_entry(doc) or {}
        api = entry.get("api") if isinstance(entry.get("api"), dict) else {}
        # 표지는 문자열만 - 손으로 고친 행의 목록 · 객체 값을 집합에 넣으면 `TypeError` 로 로스터 목록 전체가 죽는다(D705 가 목록마다 부른다)
        marks = {mark for mark in (entry.get("command"), api.get("base_url")) if isinstance(mark, str) and mark}
        return BASE if isinstance(origin, str) and origin in marks else CUSTOM
    if not source:
        from backend.hermes_import import service as hermes_import   # 지연 — 가져오기가 이 모듈을 부른다

        if hermes_import.is_imported_agent(doc):
            return BASE
    return CUSTOM


def is_studio_form(doc: Any) -> bool:
    """Studio 의 하네스 폼(dsh · 아홉 하네스)이 지은 편인가 - 제 명령줄을 든 등록이라 분류는 기반(`agent_class`)이지만, 사람이 이름과 지시로 지었다."""
    prov = doc.get("provenance") if isinstance(doc, dict) else None
    if not isinstance(prov, dict) or prov.get("source") != "form":
        return False
    origin = prov.get("origin")
    return doc.get("runtime") == "dsh" or isinstance(origin, str) and origin.startswith("studio ")


def is_specialized(doc: Any) -> bool:
    """사람이 역할을 주어 지은 에이전트인가(D769) - 커스텀 편과 Studio 의 폼이 지은 편. 이들만 Agent Hub 홈에 서고 제 얼굴을 가진다.
    `agent_class` 는 실행의 근거(계정 · Chat 의 기반)라 그대로 두고, 화면의 자리는 이것이 정한다."""
    return agent_class(doc) == CUSTOM or is_studio_form(doc)


def is_custom_spec(doc: Any) -> bool:
    """Builder Studio 의 쓰기 문(`agent_specs`)이 지은 명세 v2 커스텀 에이전트인가(D195) — 기반 등록의 목록 · 토글에는 들지 않는다."""
    return isinstance(doc, dict) and doc.get("schema") == SPEC_VERSION and agent_class(doc) == CUSTOM


def permission_ceiling(doc: Any) -> Optional[str]:
    """이 에이전트로 도는 노드의 권한 상한(D195 · D172 §2.3) — 정의의 `harness.permission`. 없으면 None(상한 없음).

    러너 · 노드 대화의 권한 파생(`permissions.within`)이 그 노드를 돌 에이전트에서 이것을 읽는다. 판정(`agent_specs.run_refusal`)과
    따로 읽는다 — 상한은 좁히기만 하므로 꼴이 어긋난 손편집 파일이 적은 값이어도 그대로 얹는다."""
    harness = doc.get("harness") if isinstance(doc, dict) and isinstance(doc.get("harness"), dict) else {}
    value = harness.get("permission")
    return str(value) if value in PERMISSION_CEILINGS else None


def _read_accounts_strict(existing_ids: set[str]) -> list[dict[str, Any]]:
    from backend.accounts import store as accounts

    adir = accounts.directory()
    if not adir.exists():
        return []
    try:
        names = sorted(os.listdir(adir))
    except FileNotFoundError:
        return []
    out: list[dict[str, Any]] = []
    for name in names:
        if not os.path.normcase(name).endswith(".json"):
            continue
        ap = adir / name
        stem = ap.stem
        try:
            raw = ap.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        if accounts.path(stem) is None or stem in existing_ids:
            continue
        try:
            doc = json.loads(raw)
        except ValueError:
            continue
        if isinstance(doc, dict) and doc.get("id") == stem and isinstance(doc.get("account"), dict):
            existing_ids.add(stem)
            out.append(doc)
    return out


def list_agents() -> list[dict[str, Any]]:
    """로스터 전량. 파일이 깨져 있으면 그 편만 건너뛴다 — 한 편 때문에 목록이 죽지 않는다."""

    d = roster_dir()

    def _read_strict() -> list[dict[str, Any]]:
        out_strict: list[dict[str, Any]] = []
        if d.exists():
            try:
                names = sorted(os.listdir(d))
            except FileNotFoundError:
                names = []
            for name in names:
                if not os.path.normcase(name).endswith(".json"):
                    continue
                try:
                    doc = _read_agent(d / name)
                except (FileNotFoundError, ValueError):
                    continue
                if isinstance(doc, dict) and isinstance(doc.get("id"), str) and doc["id"]:
                    out_strict.append(doc)
        ids_strict = {str(doc["id"]) for doc in out_strict}
        out_strict += _read_accounts_strict(ids_strict)
        return out_strict

    if _STRICT_IO.get():                       # 잠긴 파일이 있으면 OSError 다 - 그 답은 기억하지 않는다
        return list(read_scope.once(("roster.list_agents:strict", str(d)), _read_strict))

    def _read_all() -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        out: list[dict[str, Any]] = []
        by_stem: dict[str, dict[str, Any]] = {}
        for p in sorted(d.glob("*.json")):
            try:
                doc = _read_agent(p)
            except (OSError, ValueError):      # JSONDecodeError·UnicodeDecodeError 둘 다 — 한 편이 목록을 죽이지 않게
                continue
            if isinstance(doc, dict) and isinstance(doc.get("id"), str) and doc["id"]:     # 문자열이 아닌 id 는 부를 수 없다
                out.append(doc)
                if p.stem == doc["id"] and _ID_RE.fullmatch(doc["id"]):
                    by_stem[p.stem] = doc
        from backend.accounts import store as accounts
        ids = {doc["id"] for doc in out}
        out += [doc for doc in accounts.list_accounts() if doc["id"] not in ids]
        return out, by_stem

    docs, _ = read_scope.once(("roster.list_agents", str(d)), _read_all)
    return list(docs)


def _agent_path(agent_id: Any, *, must_exist: bool = False) -> Optional[Path]:
    """`agent_path` 의 몸. `must_exist` 가 참이면 실제로 존재하는 보통 파일일 때만 경로를 돌려준다."""
    if not isinstance(agent_id, str) or not _ID_RE.fullmatch(agent_id):
        return None
    from backend.accounts import store as accounts

    d = roster_dir()
    reg_root = storage.registry_dir()
    try:
        if _STRICT_IO.get():
            accounts._validate_managed_dir(d, "Roster", root=reg_root)
        else:
            # 요청 범위 안에서 같은 로스터 폴더 검증을 되풀이하지 않는다(D927)
            read_scope.once(
                ("roster.managed_dir", str(d), str(reg_root)),
                lambda: (accounts._validate_managed_dir(d, "Roster", root=reg_root), True)[1],
            )
    except OSError:
        if _STRICT_IO.get():
            raise
        return None
    p = safepath.child(d, agent_id, ".json")
    if p is None:
        return None
    try:
        info = os.lstat(p)
    except FileNotFoundError:
        return None if must_exist else p
    except OSError:
        if _STRICT_IO.get():
            raise
        return None
    if accounts._is_reparse_or_link(p) or not stat.S_ISREG(info.st_mode):
        return None
    return p


def agent_path(agent_id: Any) -> Optional[Path]:
    """로스터 편의 파일 경로 — id 가 규칙(`_ID_RE`)에 맞고 링크 · reparse point 없이 해석된 경로가 로스터 폴더 안일 때만(D117).

    이 검증이 없던 때는 `GET·DELETE /api/registry/roster/{id}` 에 역슬래시와 `..` 를 실은 id 가 레지스트리 밖
    `.json` 을 읽어 응답으로 내고 지웠다(감사 S-2). 규칙 밖 id 나 링크 경로는 "없는 에이전트" 다 — 호출부는 404 로 답한다.
    """
    return _agent_path(agent_id, must_exist=False)


def get_agent(agent_id: str) -> Optional[dict[str, Any]]:
    p = agent_path(agent_id)
    if p is not None:
        try:
            doc = _read_agent(p)
            return doc if isinstance(doc, dict) else None
        except FileNotFoundError:
            pass
        except ValueError:
            return None
        except OSError:
            if _STRICT_IO.get():
                raise
            return None
    from backend.accounts import store as accounts

    if _STRICT_IO.get():
        ap = accounts.path(agent_id)
        if ap is None:
            return None
        try:
            acc = json.loads(ap.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None
        return acc if isinstance(acc, dict) and acc.get("id") == agent_id and isinstance(acc.get("account"), dict) else None
    return accounts.get(agent_id)


def agent_in_scope(agent_id: str) -> Optional[dict[str, Any]]:
    """`get_agent` 와 같은 문서 - 요청 범위(`read_scope`) 안에서는 편마다 한 번만 읽는다. 받은 것은 읽기만 한다."""
    d = roster_dir()
    strict = _STRICT_IO.get()

    def _lookup() -> Optional[dict[str, Any]]:
        # 같은 범위에서 `list_agents()` 가 이미 읽은 파일 가운데 파일 이름이 id 이고 보통 파일인 편만 재사용한다(D927)
        if not strict and isinstance(agent_id, str):
            listed = read_scope.peek(("roster.list_agents", str(d)))
            if listed is not None:
                hit = listed[1].get(agent_id)
                if hit is not None and _agent_path(agent_id, must_exist=True) is not None:
                    return hit
        return get_agent(agent_id)

    return read_scope.once(("roster.get_agent", str(d), repr(agent_id), strict), _lookup)


def exists(agent_id: str) -> bool:
    p = agent_path(agent_id)
    return p is not None and (p.is_file() or get_agent(agent_id) is not None)


def apply_memory_provider_default(row: dict[str, Any], previous: Optional[dict[str, Any]] = None) -> None:
    """저장할 에이전트에 기존 기억 공급자나 신규 사용자 에이전트의 기본값을 적용한다."""
    if row.get("memory_provider") is not None:
        return
    if previous:
        provider = previous.get("memory_provider")
        if provider in MEMORY_PROVIDERS:
            row["memory_provider"] = provider
    elif row.get("source", USER_SOURCE) == USER_SOURCE:
        row["memory_provider"] = DEFAULT_MEMORY_PROVIDER


def visible_name(value: str) -> bool:
    """공백, 제어 문자, 결합 부호, 한글 채움 문자, 빈 점자와 개체 자리 문자만으로는 이름을 지을 수 없다."""
    return any(unicodedata.category(ch)[0] in "LNPS" and ord(ch) not in (0x115F, 0x1160, 0x2800, 0x3164, 0xFFA0, 0xFFFC)
               for ch in value)


def validate_identity(changes: dict[str, Any]) -> None:
    """Hub 와 Chat 카드가 고칠 이름과 설명만 검사한다. 옛 편의 다른 칸을 고칠 때는 막지 않는다."""
    from backend import agent_specs

    for key, limit in (("name", 80), ("description", 300)):
        if key not in changes:
            continue
        value = changes[key]
        if not isinstance(value, str) or (key == "name" and not visible_name(value)):
            raise ValueError(f"Enter an agent {key}")
        if len(value) > limit or len((value + ".").splitlines()) > 1:
            raise ValueError(f"Keep the {key} on one line, up to {limit} characters")
        problems = agent_specs._text_problems(key.title(), value)
        if problems:
            raise ValueError(problems[0])


@repository_edit.serialized
def save_agent(doc: dict[str, Any], *, base_version: str | None = None, spec_write: bool = False,
               relink: bool = False, pending_slot: bool = False) -> dict[str, Any]:
    """생성·수정. 내장 편은 UI 에서 못 고친다 — `models.json` 과 같은 규칙.

    명세 v2 문서(`schema: 2`)는 쓰기 문 `agent_specs` 만 쓴다(`spec_write`) — 판 · 바인딩 · 켜짐 판정이 그 문에 있다(D195).
    고치기는 기반 · 커스텀 표지를 바꾸지 않는다(D172 §5.5) — 앞 편의 `made_as` 를 잇고, 판정이 바뀌는 고치기는 거절한다.
    로컬 계정의 폴더(`config_dir` · `credentials_ref`)는 바뀌지 않는다 — 폴더를 다시 잇는 문은 `accounts.store.relink` 하나이고
    그 문만 `relink` 를 켠다(D483, 벤더는 그때도 고정이다).
    """
    # `GET /registry/roster` 가 얹어 주는 파생 필드(S1 node-edge-diet) — 화면이 받은 문서를 그대로
    # 되돌려 보내도 스키마(additionalProperties:false)에 안 걸리게 여기서 벗긴다. 저장본에는 없다.
    base_version = base_version if base_version is not None else doc.get("base_version")
    doc = normalize_names(repository_edit.clean_document(doc))
    errs = validate_agent(doc)
    if errs:
        raise ValueError("; ".join(errs))
    aid = doc["id"].strip()
    from backend.accounts import store as accounts
    previous_account = accounts.get(aid)
    if previous_account:
        if doc.get("account") is None:
            raise ValueError("Account metadata cannot be removed from a local registration")
        fixed = ("vendor",) if relink else ("vendor", "config_dir", "credentials_ref")
        if any(doc["account"][k] != previous_account["account"][k] for k in fixed):
            raise ValueError("Register a new account to change its configuration directory")
    p = accounts.path(aid) if doc.get("account") is not None else roster_dir() / f"{aid}.json"
    # 기존 로스터와 같은 ID로 로컬 계정 파일을 만들어 가리면 안 된다.
    if doc.get("account") is not None and (roster_dir() / f"{aid}.json").is_file():
        raise ValueError("An existing roster registration cannot be replaced by an account")
    row = {**doc, "id": aid}
    row.setdefault("source", USER_SOURCE)
    prev = (get_agent(aid) or {}) if p.is_file() else {}
    repository_edit.check_version(row, prev or None, base_version)
    if prev and prev.get("source") != USER_SOURCE and row.get("source") == USER_SOURCE:
        raise ValueError(f"'{aid}' is a built-in agent — cannot be replaced by a user entry")
    if not spec_write and (row.get("schema") == SPEC_VERSION or prev.get("schema") == SPEC_VERSION):
        raise ValueError(f"'{aid}' was built in Studio — edit it there")
    if prev:
        _keep_origin(row, prev)
        if agent_class(prev) == CUSTOM and not spec_write and not is_studio_form(prev):
            validate_identity({key: row[key] for key in ("name", "description") if key in row and row[key] != prev.get(key)})
    apply_memory_provider_default(row, prev)
    _check_new_skills(row, prev)
    _check_catalog_models(row, prev)
    from backend import repository_attachments

    repository_attachments.validate_agent(row, prev)
    verified_keys = accounts.assert_unique_enabled_agent(row, prev=prev or None, pending_slot=pending_slot)
    with accounts.registration_identity_write(row, verified_keys, new=not prev):
        if doc.get("account") is not None:
            _write_atomic(p, row)
        else:
            _save_roster(p, row)
    if row.get("enabled") is not False:
        accounts.clear_recent_duplicate(aid)
    from backend import usage

    usage.notify_poll_config_changed()
    return row


@repository_edit.serialized
def rename_agent(agent_id: str, name: str, label: str) -> dict[str, Any]:
    """저장된 등록의 이름만 바꿔 쓴다(D884) - 계정 파일이면 그 이름표(`account.label`)도 함께다. 이름의 규칙은 `accounts.names.rename` 이 정한다.

    `save_agent` 를 지나지 않는다 - 그 길은 켜진 계정을 저장할 때마다 벤더 CLI 에 누구인지 다시 묻고, 다른 계정의 로그인이 끝나 있으면 저장을 거절한다. 이름은 누구인지를 바꾸지 않는다."""
    from backend import usage
    from backend.accounts import store as accounts

    doc = get_agent(agent_id)
    if doc is None:
        raise ValueError("Unknown account registration")
    row = {**doc, "name": name}
    held = accounts.get(agent_id) is not None and isinstance(doc.get("account"), dict)
    if held:
        row["account"] = {**doc["account"], "label": label}
    errs = validate_agent(row)
    if errs:
        raise ValueError("; ".join(errs))
    p = accounts.path(agent_id) if held else agent_path(agent_id)
    if p is None:
        raise ValueError("Unknown account registration")
    if held:
        _write_atomic(p, row)
    else:
        _save_roster(p, row)
    usage.notify_poll_config_changed()
    return row


def named_like(row: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    """`other` 의 이름과 이름표를 입힌 `row` 의 사본(D884) - `rename_agent` 가 바꾸는 칸 둘이다."""
    out = {**row, "name": other.get("name")}
    if isinstance(row.get("account"), dict) and isinstance(other.get("account"), dict):
        out["account"] = {**row["account"], "label": other["account"].get("label")}
    return out


def _keep_origin(row: dict[str, Any], prev: dict[str, Any]) -> None:
    """고치기는 만든 길의 표지를 지킨다(D172 §5.5) — 앞 편의 `made_as` 를 잇고, 다른 표지를 찍는 고치기는 거절한다. 기반에서
    커스텀으로 가는 길은 새 id 로 짓는 것뿐이다. 요청 본문의 출처는 라우트가 이미 버렸다(`registry_api.create_roster_agent`)."""
    made = (prev.get("provenance") or {}).get("made_as") if isinstance(prev.get("provenance"), dict) else None
    if made not in MADE_AS:
        return
    prov = row.get("provenance") if isinstance(row.get("provenance"), dict) else {}
    if prov.get("made_as") in (None, made):
        row["provenance"] = {**prov, "made_as": made}
    else:
        raise ValueError(f"'{row.get('id')}' can't switch between an installed agent and one built in Studio")


def _check_new_skills(row: dict[str, Any], prev: dict[str, Any]) -> None:
    """새로 붙이는 에이전트 스킬은 저장소에 있고 초안이 아니어야 한다(D157 · K1a-D6). 이미 붙어 있던 편은 묻지 않는다."""
    had = set((prev.get("harness") or {}).get("skills") or [])
    added = [s for s in (row.get("harness") or {}).get("skills") or [] if s not in had]
    if not added:
        return
    from backend import skill_store            # 지연 — skill_store 의 참조 계산이 이 모듈을 부른다

    for name in added:
        ok, reasons = skill_store.attachable(name)
        if ok:
            continue
        if reasons == ("missing",):
            raise ValueError(f"{name} is not in the skill library")
        raise ValueError(f"{name} is a draft and cannot be attached yet — finish it in Skills first")


def _check_catalog_models(row: dict[str, Any], prev: dict[str, Any]) -> None:
    """모델 카탈로그가 **은퇴로 표시한** 모델을 에이전트가 새로 적지 못하게 한다(`engine.submodels` · `engine.submodel`) - 로스터 파일이 없어진 모델의 두 번째 정본이
    되지 않게. 카탈로그가 모르는 이름은 막지 않는다: 벤더 CLI 가 이미 내놓는 새 모델(발견이 얹은 이름)을 고를 수 있어야 하고, 추적된 로스터 파일의 이름이
    카탈로그 목록 안인지는 거버넌스 시험이 잰다. 이미 적혀 있던 이름도 묻지 않는다(프로브 · 기 저장이 그 에이전트를 다시 쓸 수 있게, `_check_new_skills` 와 같은 규칙).
    이름에 강도가 든 벤더(Antigravity)의 모델은 화면이 두 축(`GPT-OSS 120B` + medium)으로 적는다 - 전체 표시명과 같은 판정을 받는다(`discontinued`)."""
    engine, before = row.get("engine") or {}, prev.get("engine") or {}
    named = [*(engine.get("submodels") or []), engine.get("submodel")]
    had = {*(before.get("submodels") or []), before.get("submodel")}
    added = [n for n in named if isinstance(n, str) and n and n not in had]
    moved = engine.get("model_id") != before.get("model_id")
    if not engine.get("model_id") or not (added or moved):
        return
    entry = next((r for r in storage.read_model_rows() if r.get("id") == engine["model_id"]), None)
    if not isinstance(entry, dict) or not entry.get("catalog"):
        return
    effort = (row.get("harness") or {}).get("effort") if isinstance(row.get("harness"), dict) else None
    ended = [hit for n in dict.fromkeys(added) if (hit := discontinued(entry, n, effort if n == engine.get("submodel") else None))]
    if not ended and moved:
        from backend import availability          # 지연 - availability 가 이 모듈을 부른다

        if availability.row_ended(entry):         # 이름을 비워도 도는 것은 은퇴한 기본 모델이다 - 살아 있는 모델이 없는 행은 새로 고르지 못한다
            ended = [discontinued(entry, availability.default_model_name(entry))]
    if ended:
        raise ValueError(f"engine.submodels: {', '.join(dict.fromkeys(ended))} is discontinued according to the model catalog for '{engine['model_id']}'")


def discontinued(entry: dict[str, Any], submodel: Any, effort: Any = None) -> Optional[str]:
    """은퇴 표의 이름과 날짜 한 마디(`GPT-OSS 120B (Medium) (discontinued 2026-11-02)`) - 카탈로그가 은퇴로 표시한 모델이 아니면 None.

    표에 그대로 있는 이름은 그 이름으로, 두 축으로 적힌 이름(base + 강도)은 은퇴 표의 표시명으로 이어 읽는다(`availability.retired_name` - 그 base 의
    변종이 목록에 하나도 남지 않았을 때만). 신규 등록 검사(`_check_catalog_models`)와 Studio 의 정의 검사(`agent_specs.check_definition`)가 같이 쓴다."""
    gone = entry.get("retire_after") if isinstance(entry.get("retire_after"), dict) else {}
    if not isinstance(submodel, str) or not submodel or not gone:
        return None
    name = submodel if submodel in gone else None
    if name is None:
        from backend import availability          # 지연 - availability 가 이 모듈을 부른다

        name = availability.retired_name(entry, submodel, effort)
    return f"{name} (discontinued {gone[name]})" if name and name in gone else None


class AgentNotDeleted(ValueError):
    """지우기 거절 - 그 편의 채팅 엔진 설정 줄(D648)을 걷지 못했다(읽을 수 없는 설정 파일 · 잠금 시간 넘김). 다른 것을 함께 지우는 부름(모델 · 끝점 ·
    하네스 지우기)은 이것을 삼키지 않는다 - 먼저 `check_deletable` 로 재고 아무것도 지우지 않은 채 409 로 답한다(A/P3 재검)."""


class AgentDeleteIncomplete(AgentNotDeleted):
    """등록 파일은 남았지만 삭제 전 상태를 모두 복원하지 못했다."""


def _agent_file(agent_id: str) -> Optional[Path]:
    p = agent_path(agent_id)
    if p is not None and not p.is_file():
        from backend.accounts import store as accounts
        p = accounts.path(agent_id)
    return p if p is not None and p.is_file() else None


def _not_deleted(agent_id: str, exc: Exception) -> AgentNotDeleted:
    import logging
    from backend import chat_engine

    if isinstance(exc, chat_engine.EngineError):
        return AgentNotDeleted(f"'{agent_id}' was not deleted: {exc.message.rstrip('.')}. {exc.hint or 'Fix or remove that file, then delete again'}")
    logging.getLogger("nabla.roster").warning(
        "could not clear chat engine settings (%s)",
        type(exc).__name__,
    )
    return AgentNotDeleted(f"'{agent_id}' was not deleted. Try again.")


def check_deletable(agent_id: str) -> None:
    """지금 `delete_agent(agent_id)` 가 설정 줄 때문에 거절될 것인가 - 그 편이 있고 설정 파일을 쓸 수 없으면 `AgentNotDeleted`. 편이 없거나 다른 까닭
    (내장 편 · Studio 편)이면 아무것도 하지 않는다 - 그 까닭은 부르는 쪽이 전처럼 받는다. 다른 것을 먼저 지우는 부름이 그 앞에서 부른다."""
    if _agent_file(agent_id) is None:
        return
    from backend import chat_engine, chat_engines

    try:
        chat_engine.settings_writable()
        chat_engines.check_settings_for_delete()
    except (chat_engine.EngineError, OSError, ValueError, TimeoutError) as exc:
        raise _not_deleted(agent_id, exc) from None


def _deleted_base_harness_id(doc: dict[str, Any]) -> Optional[str]:
    """삭제 중인 기본 CLI 등록의 카탈로그 harness_id. WSL · 커스텀 · 비-CLI 는 None."""
    if agent_class(doc) != BASE or doc.get("runtime") not in (None, "cli"):
        return None
    if (doc.get("engine") or {}).get("wsl_distro"):
        return None
    row = harness_row(doc, model_entry(doc), command_of(doc))
    hid = row.get("id") if isinstance(row, dict) else None
    return hid if isinstance(hid, str) and hid else None


def _has_other_base_harness(harness_id: str, *, exclude_agent_id: str) -> bool:
    for other in list_agents():
        if other.get("id") == exclude_agent_id:
            continue
        if _deleted_base_harness_id(other) == harness_id:
            return True
    return False


@repository_edit.serialized
def delete_agent(agent_id: str, *, spec_write: bool = False, keep_instructions: bool = False) -> dict[str, Any]:
    if not isinstance(agent_id, str) or not _ID_RE.fullmatch(agent_id) or not safepath.plain_name(agent_id):
        raise KeyError(agent_id)
    from backend import usage
    from backend.accounts import store as accounts

    try:
        roster_file = accounts.validate_managed_file_for_delete(
            roster_dir(), f"{agent_id}.json", root=storage.registry_dir(), label="Roster", missing_ok=True,
        )
        account_file = accounts.validate_managed_file_for_delete(
            accounts.directory(), f"{agent_id}.json", root=storage.root(), label="Accounts", missing_ok=True,
        )
        state_file = accounts.validate_managed_file_for_delete(
            state_root() / "config" / "agent-state", f"{agent_id}.json", root=state_root(), label="Agent state", missing_ok=True,
        )
    except OSError as exc:
        import logging
        logging.getLogger("nabla.roster").warning(
            "could not validate managed registration path (%s)",
            type(exc).__name__,
        )
        raise AgentNotDeleted("Could not finish removing this account's local files. Try again.") from None

    p = roster_file or account_file
    if p is None:
        raise KeyError(agent_id)
    doc = get_agent(agent_id) or {}
    if doc.get("source") != USER_SOURCE:
        raise ValueError(f"'{agent_id}' is a built-in agent — cannot be deleted")
    if doc.get("schema") == SPEC_VERSION and not spec_write:
        # 페르소나 · 바인딩 · 판 기록을 같이 치우는 문은 `agent_specs.delete` 하나다(D195)
        raise ValueError(f"'{agent_id}' was built in Studio — delete it there")
    from backend import agent_pictures, chat_engine, chat_engines, chat_local_agents, chat_yolo, studio_tools

    # 채팅 엔진의 "Use in chat" · 위임 · 상한 · 기반 계정 줄(D648)을 **편보다 먼저** 걷는다(A/P3). 전에는 편을 지운 뒤 걷고 실패(읽을 수 없는 설정 파일의 409 ·
    # 잠금 시간 넘김)를 삼켰다 - 켜진 줄이 없는 편의 이름으로 남아, 파일을 되살린 뒤 같은 id 로 들인 편(Studio · 가져오기)이 그 켜짐 · 상한 · 계정을 물려받았다.
    # 이제 걷지 못하면 지우지 않는다(`AgentNotDeleted` - 아무것도 바뀌지 않았다). 편 지우기가 실패하면 이 줄도 복원한다.
    # 걷기와 편 지우기 사이에 스위치 쓰기가 줄을 새로 쓰지 못하는 것은 두 쓰기 문(`chat_engine.set_switches` · `chat_engines.set_switch`)도 같은 `repository_edit.transaction` 안에서 돌기 때문이다.
    try:
        for settings_file, root in (
            (chat_engine.settings_path(), storage.root()),
            (chat_engine.settings_path().parent / "engine-agents.lock", storage.root()),
            (chat_yolo._path(None), storage.root()),
            (chat_yolo._path(None).with_suffix(".lock"), storage.root()),
            (storage._settings_path(), storage.registry_dir()),
        ):
            accounts.validate_managed_file_for_delete(
                settings_file.parent, settings_file.name, root=root, label="Chat settings", missing_ok=True,
            )
        # 기본값 폴백은 삭제 전 정리의 근거가 아니다. 설정이 깨졌으면 삭제를 거절한다.
        storage._settings_file_doc()
        engine_setting = chat_engine.read_settings().get(agent_id)
        switch_before, switch_after = chat_engines.account_switch_cleanup(agent_id, doc)
    except (chat_engine.EngineError, OSError, ValueError, TimeoutError) as exc:
        raise _not_deleted(agent_id, exc) from None

    had_pending = False
    removed_billing: Optional[str] = None
    state_backup: Optional[bytes] = None
    billing_cleared = False
    pending_cleared = False
    state_cleared = False
    yolo_cleared = False
    default_cleared = False
    native_switches_changed = False
    excluded_vendor: str | None = None

    def _restore_sidecars() -> None:
        # 모든 복원을 시도하되 하나라도 실패하면 원래 상태가 보존됐다고 말하지 않는다.
        failures = []

        def restore(label, action):
            try:
                action()
            except Exception as exc:  # noqa: BLE001 — 나머지 복원을 건너뛰지 않는다
                failures.append(label)
                import logging
                logging.getLogger("nabla.roster").warning(
                    "could not restore %s (%s)", label, type(exc).__name__,
                )

        if pending_cleared and had_pending:
            def restore_pending():
                if accounts._pending_marker_target(agent_id) is None:
                    accounts._mark_pending_signin(agent_id)
            restore("pending sign-in", restore_pending)
        if billing_cleared and removed_billing is not None:
            def restore_billing():
                accounts.check_billing_declaration_cleanup(agent_id)
                if (accounts.declaration(agent_id) or {}).get("billing") != removed_billing:
                    accounts.declare_billing(agent_id, removed_billing)
            restore("billing declaration", restore_billing)
        if state_cleared and state_file is not None and state_backup is not None:
            def restore_state():
                current = accounts.validate_managed_file_for_delete(
                    state_file.parent, state_file.name, root=state_root(), label="Agent state", missing_ok=True,
                )
                if current is None or current.read_bytes() != state_backup:
                    atomic_io.write_bytes(state_file, state_backup)
            restore("agent state", restore_state)
        if engine_setting is not None:
            def restore_engine():
                if chat_engine.read_settings().get(agent_id) != engine_setting:
                    chat_engine.write_setting(
                        agent_id, enabled=engine_setting["enabled"], delegatable=engine_setting.get("delegatable"),
                        ceiling=engine_setting.get("ceiling"), base_agent=engine_setting.get("base_agent"),
                        base_agent_unbound=engine_setting.get("base_agent_unbound"),
                    )
            restore("chat engine setting", restore_engine)
        if native_switches_changed:
            restore("native Chat switches", lambda: chat_engines.apply_account_switches(switch_before))
        if yolo_cleared:
            def restore_yolo():
                if not chat_yolo.checked_enabled(agent_id):
                    chat_yolo.set_enabled(agent_id, True)
            restore("chat switches", restore_yolo)
        if default_cleared:
            def restore_default():
                if (storage.app_settings().get("chat_defaults") or {}).get("agent") != agent_id:
                    storage.save_app_settings({"chat_defaults": {"agent": agent_id}})
            restore("chat default", restore_default)
        if excluded_vendor is not None:
            restore("automatic registration exclusion", lambda: accounts.restore_auto_adopt(excluded_vendor))
        if failures:
            raise AgentDeleteIncomplete("Account was not removed, but some settings could not be restored.") from None

    try:
        chat_engine.forget_setting(agent_id)
    except Exception as exc:  # noqa: BLE001 — 커밋 전의 쓰기 실패는 모두 복원한다
        _restore_sidecars()
        raise _not_deleted(agent_id, exc) from None

    try:
        accounts.check_billing_declaration_cleanup(agent_id)
        accounts.check_pending_signin_cleanup(agent_id)
        accounts.check_isolated_storage_cleanup(agent_id, doc)
        if switch_before != switch_after:
            native_switches_changed = True
            chat_engines.apply_account_switches(switch_after)
        if p == roster_file:
            billing_doc = accounts.declaration(agent_id)
            removed_billing = billing_doc.get("billing") if isinstance(billing_doc, dict) else None
        had_pending = accounts.is_pending_signin(agent_id)
        if state_file is not None:
            state_backup = state_file.read_bytes()
            state_cleared = True
            atomic_io.unlink(state_file, missing_ok=True)
        billing_cleared = removed_billing is not None
        accounts.clear_billing_declaration(agent_id)
        pending_cleared = had_pending
        accounts.clear_pending_signin(agent_id)
        # 변경 전에 복원 대상을 기록한다. 쓰기가 실제로 끝난 뒤 오류가 난 경우도 되돌린다.
        yolo_cleared = chat_yolo.checked_enabled(agent_id)
        chat_yolo.forget(agent_id)
        if (storage.app_settings().get("chat_defaults") or {}).get("agent") == agent_id:
            default_cleared = True
            storage.save_app_settings({"chat_defaults": {"agent": None}})
        # 마지막 네이티브 계정 또는 기본 CLI 하네스 등록을 지운 뜻은 자동 발견에도 남긴다.
        # 매니페스트보다 먼저 기록하고 커밋 실패 시 복원해야 자동 등록이 삭제 직후 되살리지 못한다.
        vendor = accounts.native_account_vendor(doc)
        if vendor is not None:
            if (not accounts.has_native_account(vendor, exclude_agent_id=agent_id)
                    and not accounts.auto_adopt_excluded(vendor)):
                excluded_vendor = vendor
                accounts.exclude_auto_adopt(vendor)
        else:
            hid = _deleted_base_harness_id(doc)
            if (hid is not None and not _has_other_base_harness(hid, exclude_agent_id=agent_id)
                    and not accounts.auto_adopt_excluded(hid)):
                excluded_vendor = hid
                accounts.exclude_auto_adopt(hid)
    except Exception as exc:  # noqa: BLE001 — 커밋 전의 쓰기 실패는 모두 복원한다
        _restore_sidecars()
        import logging
        logging.getLogger("nabla.roster").warning(
            "could not clean managed storage (%s)", type(exc).__name__,
        )
        raise AgentNotDeleted("Could not finish removing this account's local files. Try again.") from None

    eng = doc.get("engine")
    env = eng.get("env") if isinstance(eng, dict) else None
    is_account = isinstance(doc.get("account"), dict) or (
        isinstance(env, dict) and any(env.get(k) for k in accounts.ENV_NAMES.values())
    )
    # 매니페스트 unlink 가 커밋 지점이다. 이후의 실패는 등록이 남아 있다는 뜻이 아니다.
    cleanup_pending = False

    def after_commit(label, action):
        nonlocal cleanup_pending
        try:
            action()
        except Exception as exc:  # noqa: BLE001 — 이미 삭제됐으므로 다른 정리도 계속한다
            cleanup_pending = True
            import logging
            logging.getLogger("nabla.roster").warning(
                "account removed; could not finish %s (%s)", label, type(exc).__name__,
            )

    committed = False
    try:
        if is_account:
            with usage._account_config_guard:
                atomic_io.unlink(p)
                committed = True
                after_commit("account cache", usage._invalidate_account_cache)
        else:
            atomic_io.unlink(p)
            committed = True
    except Exception as exc:
        if not committed:
            try:
                os.lstat(p)
            except FileNotFoundError:
                committed = True
            except OSError:
                pass
        if not committed:
            _restore_sidecars()
            raise
        cleanup_pending = True
        import logging
        logging.getLogger("nabla.roster").warning(
            "registration removed; unlink did not finish cleanly (%s)", type(exc).__name__,
        )
        if is_account:
            with usage._account_config_guard:
                after_commit("account cache", usage._invalidate_account_cache)

    # 격리 파일·세션은 되돌릴 수 없으므로 매니페스트 커밋이 끝난 뒤에만 제거한다.
    after_commit("account identity", lambda: accounts.forget_verified_identity(agent_id))
    after_commit("isolated storage", lambda: accounts.cleanup_isolated_storage(agent_id, doc))
    after_commit("account cleanup", lambda: accounts.finish_deleted_account(agent_id, doc))

    def remove_own_prompt():
        from backend import agent_prompts

        own = agent_prompts.removable(doc, state=state_backup)
        if own is not None:
            atomic_io.unlink(own, missing_ok=True)

    if not spec_write and not keep_instructions and doc.get("id") == agent_id:
        after_commit("agent prompt", remove_own_prompt)
    after_commit("agent picture", lambda: agent_pictures.forget(agent_id))
    after_commit("local model", lambda: chat_local_agents.forget_row(agent_id, doc))
    after_commit("Studio tools", lambda: studio_tools.forget_agent(agent_id))

    def orphan_identity():
        from backend import nostr_identity

        # Nostr 신원은 orphaned 로 남기며 서명 열쇠는 지우지 않는다(D589).
        nostr_identity.orphan(agent_id)

    after_commit("Nostr identity", orphan_identity)
    after_commit("status refresh", usage.notify_poll_config_changed)
    return {"deleted": True, "id": agent_id, **({"cleanup_pending": True} if cleanup_pending else {})}


def permission_enforced(doc: Any) -> bool:
    """로스터 편이 권한 다이얼(full · edits · plan)을 벤더 장치로 거는가 — `capabilities.permission == "enforced"`. 없거나
    `unenforced` 면 거짓이고, 그 에이전트에게 권한은 프롬프트의 부탁일 뿐이다. 위임의 자동 수락과 집행 표시(`backend/tasks.py`)가
    읽는다."""
    caps = doc.get("capabilities") if isinstance(doc, dict) else None
    return isinstance(caps, dict) and (caps.get("permission") == "enforced" or _on_own_harness(declared_entry(doc)))


def _on_own_harness(entry: Optional[dict[str, Any]]) -> bool:
    """Nabla 가 스스로 띄우는 하네스(D880)의 행인가 - 권한은 그 표가 건다. 0.7.6 까지의 등록은 팀에서 돌지 않아 `unenforced` 로 적혔다. 적힌 말이 아니라 지금의 답을 쓴다."""
    from backend import harness_acp

    return harness_acp.of_entry(entry) is not None


def enforces_permission(entry: dict[str, Any]) -> bool:
    """이 실행 선언이 권한 다이얼을 세 단 모두 강제하는가 - 새 등록의 `capabilities.permission` 이 이것이다. ACP 엔트리(D135)는 에이전트마다 달라 어댑터의
    답(`acp.permission_levels` 의 선언, 표의 하네스는 늘 강제)을 읽고, 나머지는 벤더 플래그로 넘기는 어댑터인가로 가른다(D94)."""
    adapter = entry.get("adapter") or entry.get("command") or ""
    if adapter == "acp":
        from backend.executor.adapters import permission_enforcement

        return all(permission_enforcement(entry, name) == "enforced" for name in ("full", "edits", "plan"))
    return adapter in ("claude", "codex", "grok", "agy")


def _http_runtime(entry: dict[str, Any]) -> str:
    fmt = (entry.get("api") or {}).get("format")
    return fmt if fmt in HTTP_RUNTIMES else "openai_compat"


def from_model_entry(entry: dict[str, Any], *, source: str = "form") -> dict[str, Any]:
    """`models.json` 한 행 → 로스터 manifest (D62·D94).

    폼으로 붙인 외부 에이전트(hermes·prime·openclaw …)는 실행 선언만 생기고 정체성이
    없었다 — 그래서 화면 어디에도 안 보였다. 등록이 곧 가져오기가 되게 한다.

    능력·인증은 그 엔트리에서 끌어온다. 손으로 다시 적으면 두 벌이 되고 갈라진다.
    """
    from datetime import datetime

    mid = entry["id"]
    hermes_prof = hermes_profile_of_model(entry)
    display = hermes_display_name(hermes_prof, entry.get("name"), mid) if hermes_prof else (entry.get("name") or mid)
    doc: dict[str, Any] = {
        "id": mid,
        "name": display,
        "description": (entry.get("notes") or "").strip()[:300]
                       or f"Registered external agent ({entry.get('interface', 'cli')}).",
        # 비-CLI 는 api.format 이 런타임을 고른다(S13·D134) — 아는 형식이면 그 낱말, 모르면 openai_compat
        "runtime": ("cli" if entry.get("interface") == "cli" else _http_runtime(entry)),
        # API 엔트리는 모델 이름·목록도 편에 싣는다(S13) — 로고·타일 배지·인스펙터가 로스터 편만으로 그린다(스키마 $defs.engine 에 있는 칸)
        "engine": ({"model_id": mid} if entry.get("interface") == "cli" else {
            "model_id": mid,
            **({"model": str((entry.get("api") or {}).get("model"))} if (entry.get("api") or {}).get("model") else {}),
            **({"submodels": [str(s) for s in entry.get("submodels") if s]} if isinstance(entry.get("submodels"), list) and entry.get("submodels") else {}),
        }),
        "harness": {},
        "capabilities": {
            "agentic": bool(entry.get("agentic", entry.get("interface") == "cli")),
            "supports_session": bool(entry.get("supports_session")),
            "workspace": "optional" if entry.get("agentic") else "none",
            # 권한 다이얼을 벤더 플래그로 실제로 넘기는 어댑터만 enforced.
            # `external` 은 다이얼을 통째로 무시하고 API 는 파일시스템이 없다(D94).
            "permission": "enforced" if enforces_permission(entry) else "unenforced",
        },
        "auth": {},
        # 등록 폼(Command · HTTP · ACP)이 지은 편은 기반이다 — 만든 길이 표지를 찍는다(D172 §5.5 · D195)
        "provenance": {"source": source,
                       "imported_at": datetime.now().isoformat(timespec="seconds"),
                       "origin": entry.get("command") or (entry.get("api") or {}).get("base_url"),
                       "checksum": None,
                       "made_as": BASE},
        "source": USER_SOURCE,
    }
    if entry.get("cli_model"):
        doc["engine"]["submodel"] = entry["cli_model"]
    if entry.get("tier"):
        doc["capabilities"]["tier"] = entry["tier"]
    if entry.get("strengths"):
        doc["capabilities"]["strengths"] = list(entry["strengths"])
    if entry.get("auth_file"):
        doc["auth"]["auth_file"] = entry["auth_file"]
    if (entry.get("api") or {}).get("api_key_env"):
        doc["auth"]["api_key_env"] = entry["api"]["api_key_env"]
    elif (entry.get("endpoint") or {}).get("api_key_env"):
        doc["auth"]["api_key_env"] = entry["endpoint"]["api_key_env"]      # 끝점 행 — 구독 로그인이 아니라 이 키 변수로 돈다
    return doc


def default_harness_mode(doc: dict[str, Any]) -> str:
    """이 에이전트가 기본으로 도는 하네스 모드(D111, S8).

    manifest 에 `harness_mode` 가 있으면 그것. 없으면 **출처**가 정한다 — 이 기계의 CLI 를 스캔해 들인 것
    (`provenance.source: harness-catalog`)은 사용자가 이미 쓰던 비서라 자기 하네스 그대로(`inherit`), 그 밖
    (form·bundle·builtin·dsh 제작)은 격리(`isolated`, 종전 동작). 파일이 아니라 함수가 기본값을 내는 이유는
    옛 manifest 열 편을 손으로 고치지 않기 위해서다 — 노드가 덮어쓸 수 있다.
    """
    mode = doc.get("harness_mode")
    if mode in HARNESS_MODES:
        return str(mode)
    prov = doc.get("provenance") if isinstance(doc.get("provenance"), dict) else {}     # 손편집 파일 - 로스터 목록이 지난다
    return INHERIT if prov.get("source") == "harness-catalog" else ISOLATED


def default_transport(doc: dict[str, Any]) -> str:
    """이 에이전트의 노드가 `transport` 를 안 적었을 때의 전송로(S9, D111).

    manifest 에 `transport` 가 있으면 그것. 없으면 — 자기 하네스 그대로 도는 데스크탑 비서(`default_harness_mode` 가
    `inherit`)이고 하네스 카탈로그에 그 명령의 `launch` 행이 있으면 **pty**(pane 에 진짜 TUI, 답은 세션 저장소),
    그 밖(격리 dsh·form 제작, 카탈로그에 launch 가 없는 것)은 종전대로 headless. `surface` 는 손대지 않는다 —
    그것은 D110 의 "headless 가 없는 에이전트" 표지이지 기본 전송로가 아니다. 함수가 내는 이유는 S8 과 같다:
    실 로스터 파일을 안 고치고, 다른 기계에서 launch 행이 없는 에이전트는 저절로 headless 다.

    D116 — PTY 는 **정확한 답 리더**(`answer_source.spec_for`)가 있는 에이전트에만 기본이다. 리더가 없으면(grok·agy)
    답이 화면 스크랩의 근사라 노드 사이 데이터가 흐려진다(실모델 run 82b3d2feaf65 에서 grok 의 답은 잘린 TUI 화면
    조각이었다) — headless 가 기본이고 pane 은 출력 스트림으로 관전한다. 예외는 D110 의 "headless 가 없는 에이전트"
    (`surface: pty` 이고 측정된 headless argv 가 없음) — headless 로 두면 validator 가 막으므로 pty 그대로다.
    """
    if doc.get("transport") in TRANSPORTS:
        return str(doc["transport"])
    if default_harness_mode(doc) != INHERIT:
        return "headless"
    row = _terminal_row(doc)
    if not (row and row.get("launch")):
        return "headless"
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    if doc.get("surface") == "pty" and not engine.get("headless"):
        return "pty"
    return "pty" if has_terminal_answer_reader(doc, row=row) else "headless"


def _terminal_row(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    try:
        from backend import harness_catalog

        if agent_on_custom_endpoint(doc):
            return None
        return harness_catalog.row_for(doc.get("id"), (doc.get("engine") or {}).get("command"))
    except Exception:  # noqa: BLE001 — 카탈로그가 없으면 pty 도 없다
        return None


def has_terminal_answer_reader(doc: dict[str, Any], *, row: Optional[dict[str, Any]] = None) -> bool:
    """이 에이전트가 터미널(PTY)로 돌 때 **정확한 답 리더**(`answer_source.spec_for`)가 있는가(D116). PTY 기본(`default_transport`)과
    orchestrator 자리의 자격 안내(D194 — `agent_profiles.orchestrator_fit`)가 같은 판정을 쓴다. 하네스 카탈로그의 `launch` 행이 없으면 거짓."""
    row = row if row is not None else _terminal_row(doc)
    if not (row and row.get("launch")):
        return False
    from backend import answer_source              # 지연 — 최상위 모듈끼리의 순환 회피

    command = row.get("detect") or (row.get("launch") or [None])[0]
    return answer_source.spec_for(doc, command=command) is not None


def node_overlay(doc: dict[str, Any], *, harness_mode: Optional[str] = None) -> dict[str, Any]:
    """manifest → 노드에 얹을 인라인 필드.

    `composite` 의 평탄화가 실행 **전에** 이걸로 `agent_ref` 를 해소한다(D95). 여기서
    나오는 키는 전부 Structure JSON 의 node 필드여야 한다 — 스키마가
    `additionalProperties: false` 라서 낯선 키 하나면 저장이 반려된다.
    """
    out: dict[str, Any] = {}
    engine = doc.get("engine") or {}
    harness = doc.get("harness") or {}

    mid = engine.get("model_id") or doc.get("id")
    ref: dict[str, Any] = {"id": mid}
    if engine.get("submodel"):
        ref["submodel"] = engine["submodel"]
    out["model"] = ref

    if harness.get("fallback_models"):
        out["fallback_models"] = list(harness["fallback_models"])
    for key in ("soul", "effort"):
        if harness.get(key) not in (None, ""):
            out[key] = harness[key]
    if harness.get("dynamic_workflow") is not None:
        out["dynamic_workflow"] = harness["dynamic_workflow"]
    if harness.get("raw"):
        out["raw"] = True
    if harness.get("mcp"):
        out["mcp"] = list(harness["mcp"])
    # 에이전트 스킬(D157) — 노드 자기 `skills` 와 다른 칸이다. 조립이 둘을 합산 상한 안에서 싣는다(`prompt_composer._role_sections`).
    if harness.get("skills"):
        out["agent_skills"] = list(harness["skills"])
    for key in ("evals", "repository_bundles"):
        if harness.get(key):
            out["agent_" + key] = list(harness[key])
    # 하네스 모드(D111) — 노드가 안 적었으면 manifest 의 기본. 어댑터가 `harness_mode_of` 로 읽는다.
    out["harness_mode"] = harness_mode if harness_mode in HARNESS_MODES else default_harness_mode(doc)
    # 전송로(S9) — 노드가 안 적었으면 함수가 낸 기본. `composite.resolve_agents` 의 setdefault 라 노드 값이 이긴다.
    # 노드가 격리를 명시하고 전송로를 자동으로 맡기면 상속 에이전트의 기본 PTY를 쓰지 않는다.
    # 명시 transport는 composite의 setdefault가 보존하므로 부적합 조합은 validator가 막는다.
    out["transport"] = "headless" if harness_mode == ISOLATED else default_transport(doc)
    return out


# 가상 모델 항목의 출처 표지 — `models.json` 에 저장된 행(`user` · `builtin` …)과 갈린다.
VIRTUAL_SOURCE = "roster"


def virtual_model_entry(doc: Any) -> Optional[dict[str, Any]]:
    """모델 행이 없는 CLI 에이전트의 `model.id`를 풀 가상 항목.

    `harness_catalog` 가 `launch` 선언만으로 들인 에이전트(`_pty_manifest`, D110)는 `models.json` 행도 `engine.model_id` 도 없다.
    `node_overlay` 는 노드의 `model.id` 를 에이전트 id 로 채우는데 그 id 의 행이 없어서, 행이 하나라도 있는 실제 레지스트리에서는
    평탄 결과의 재검증이 `model id '…' is not in models.json` 으로, 러너의 해석기가 `Model id '…' is not in the registry` 로
    거절했다(2026-10-05 데스크톱 시험판에서 Hermes 채팅이 400 — 공개 씨앗에는 `hermes`·`opencode` 행이 없다).

    행을 **만들어 저장하지 않는다.** 외부 CLI 행은 `{prompt}` 가 든 argv 를 요구하고(`storage.validate_model_entry`) pty 에이전트는
    argv 를 짐작하지 않는 것이 규칙이다(D106 · D110). 실행에 필요한 것 — 명령과 프로브가 잰 argv — 은 로스터 manifest 가 이미 들고
    있어 어댑터는 `engine.headless` 를 그대로 쓴다. 그래서 목록에는 이 호출이 낸 값만 얹고(`virtual: true`) 파일은 건드리지 않는다.

    근거는 `validate_agent` 의 면제와 같은 **카탈로그 파일**이다(`_launch_only`) — `surface: "pty"` 한 줄로는 만들어지지 않는다.
    `engine.model_id` 가 있는 에이전트는 그 행이 정본이라 None 이다.
    명시한 headless transport와 engine.args가 있는 manifest도 같은 경로를 쓴다.
    이 경우 args/env/output/stdin은 manifest 그대로 전달하고 파일에는 쓰지 않는다.
    `transport` 칸이 생기기 전의 인라인 CLI manifest(D62 — `engine.command` + argv 목록, 레포의 `registry/roster/cursor.json` 이 그 꼴이다)도
    같다: 터미널 편(`surface: "pty"`)이 아니고 `validate_agent` 가 받는 argv(`{prompt}` 가 들었거나 `engine.stdin`)면 headless 선언으로 읽는다.
    전에는 이 꼴의 채팅 · 노드가 평탄화 뒤 재검증에서 `model id '<id>' is not in models.json` 으로 거절됐다(2026-10-29 채팅 점검의 Cursor).
    """
    if not isinstance(doc, dict) or doc.get("runtime") != "cli":
        return None
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    if engine.get("model_id"):
        return None
    aid = str(doc.get("id") or "").strip()
    command = str(engine.get("command") or "").strip()
    args = engine.get("args")
    has_args = isinstance(args, list) and bool(args)
    declared_headless = doc.get('transport') == 'headless' and has_args
    legacy_headless = (doc.get("transport") is None and doc.get("surface") != "pty" and has_args
                       and (any("{prompt}" in str(a) for a in args) or bool(engine.get("stdin"))))
    declared_headless = declared_headless or legacy_headless
    if not aid or not command or not (_launch_only(doc, engine) or declared_headless):
        return None
    caps = doc.get("capabilities") if isinstance(doc.get("capabilities"), dict) else {}
    return {
        "id": aid,
        "provider": "external",
        "interface": "cli",
        "adapter": "external",
        "command": "wsl.exe" if engine.get("wsl_distro") else command,
        "cli_model": "agent-default",       # 모델은 그 에이전트 자기 설정이 정한다(다른 external 행과 같다)
        "submodels": ["agent-default"],
        "tier": "custom",
        "agentic": bool(caps.get("agentic", True)),
        "supports_session": bool(caps.get("supports_session")),
        "pricing": None,
        "cli": {k: engine[k] for k in ('args', 'env', 'output', 'stdin') if k in engine} if declared_headless else {},
        "source": VIRTUAL_SOURCE,
        "virtual": True,
    }


def _hermes_env_home_of(target: Any) -> Optional[str]:
    """모델 엔트리나 로스터 에이전트 문서에서 명시된 `HERMES_HOME` 경로를 찾는다."""
    if not isinstance(target, dict):
        return None
    for key in ("cli", "acp", "engine"):
        block = target.get(key)
        if not isinstance(block, dict):
            continue
        env = block.get("env")
        if isinstance(env, dict) and isinstance(env.get("HERMES_HOME"), str) and env["HERMES_HOME"].strip():
            return env["HERMES_HOME"].strip()
        args = block.get("args")
        if isinstance(args, list):
            for item in args:
                if isinstance(item, str) and item.startswith("HERMES_HOME="):
                    val = item[len("HERMES_HOME="):].strip()
                    if val:
                        return val
    return None


def _resolve_hermes_profile_home(
    profile: str,
    *,
    env_home: Optional[str] = None,
    roots: Optional[list[Path]] = None,
) -> tuple[Optional[Path], Path]:
    """`<root>/profiles/<profile>` 디렉터리를 찾는다. `(찾은 경로 | None, 기대 경로)` 를 돌려준다."""
    import os
    from backend.hermes_import import discovery

    if env_home and not env_home.startswith("/"):
        from backend.accounts import store as accounts

        if safepath.network_path(env_home):
            return None, Path("profiles") / profile
        home = Path(os.path.normpath(env_home))
        if home.is_absolute():
            # 프로필 폴더를 바로 적었거나, Hermes 의 집을 적고 프로필은 `--profile` 로 골랐다 - Hermes 도 이렇게 찾는다
            cand = safepath.child_entry(home.parent if home.parent.name.lower() == "profiles" else home / "profiles", profile)
            if cand is None or accounts.leads_to_network(cand):
                return None, Path("profiles") / profile
            if not cand.is_symlink() and not cand.parent.is_symlink() and cand.is_dir():
                return cand, cand

    if roots is not None:
        cand_roots = [Path(r) for r in roots]
    else:
        cand_roots = list(discovery.roots())
        env_override = os.environ.get("HERMES_HOME", "").strip()
        if env_override:
            env_path = Path(env_override)
            if env_path.name.lower() == profile and env_path.parent.name.lower() == "profiles":
                cand_roots.insert(0, env_path.parent.parent)
            else:
                cand_roots.insert(0, env_path)

    for root in cand_roots:
        profiles_dir = root / "profiles"
        pdir = safepath.child_entry(profiles_dir, profile)
        try:
            if pdir is not None and not profiles_dir.is_symlink() and not pdir.is_symlink() and pdir.is_dir():
                return pdir, pdir
        except OSError:
            continue

    first_root = cand_roots[0] if cand_roots else (Path.home() / ".hermes")
    return None, first_root / "profiles" / profile


def _run_hermes_gateway_status(
    binary: str,
    profile: str,
    profile_dir: Path,
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """`hermes --profile <profile> gateway status` 를 실행해 게이트웨이 응답을 확인한다(모델 호출 0)."""
    import logging
    import subprocess
    from backend import _winexec, api_errors
    from backend.executor.adapters.cli_common import clean_env, run_sync
    from backend.hermes_import import probe as hermes_probe

    env = clean_env()
    env["HERMES_HOME"] = str(profile_dir)
    argv = [binary, "--profile", profile, "gateway", "status"]
    try:
        proc = run_sync(argv, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": -1, "output": "", "error": "Hermes gateway status timed out"}
    except (OSError, subprocess.SubprocessError, _winexec.UnsafeShimError) as exc:
        logging.getLogger("nabla.roster").warning("Hermes gateway status did not start (%s): %s", type(exc).__name__, api_errors.redact_log_text(str(exc)))
        return {
            "ok": False,
            "returncode": -1,
            "output": "",
            "error": "Nabla couldn't run Hermes gateway status. Check the Hermes installation.",
        }

    combined = "\n".join(part.strip() for part in (proc.stdout or "", proc.stderr or "") if part and part.strip())
    safe_out = hermes_probe.safe_text(combined, 400).strip()
    if proc.returncode != 0:
        return {
            "ok": False,
            "returncode": proc.returncode,
            "output": safe_out,
            "error": safe_out or f"Hermes gateway status exited with code {proc.returncode}",
        }
    low = safe_out.lower()
    bad_markers = ("gateway is not running", "not running", "not active", "stopped", "stale")
    if any(m in low for m in bad_markers) or any(ln.lstrip().startswith("✗") for ln in safe_out.splitlines()):
        first_bad = next(
            (
                ln.strip()
                for ln in safe_out.splitlines()
                if ln.lstrip().startswith("✗") or any(m in ln.lower() for m in bad_markers)
            ),
            safe_out or "Hermes gateway is not running",
        )
        return {"ok": False, "returncode": proc.returncode, "output": safe_out, "error": first_bad}
    if not safe_out:
        return {"ok": False, "returncode": proc.returncode, "output": "", "error": "Hermes gateway returned empty status"}
    return {"ok": True, "returncode": 0, "output": safe_out, "error": None}


def _hermes_program(cmd: str) -> Optional[str]:
    """연결 시험이 부를 Hermes. 이름만 적었으면 깔린 것, 경로를 적었으면 바로 그 파일이다 - 저장하기 전에 되는지 보는 시험이라 아직 등록하지 않은
    경로도 잰다. 그 자리에 실행 파일이 없으면 없다고 답하고 깔린 다른 Hermes 로 대신 재지 않는다. 다른 컴퓨터로 이어지는 경로는 열지 않는다(D438)."""
    from backend import harness_catalog
    from backend.accounts import store as accounts
    from backend.hermes_import import probe as hermes_probe

    if safepath.plain_name(cmd):
        return harness_catalog.installed_path(cmd) or hermes_probe.hermes_command()
    path = Path(cmd)
    if not path.is_absolute() or safepath.network_path(cmd) or accounts.leads_to_network(path):
        return None
    return harness_catalog.installed_path(cmd)


def check_hermes_health(
    target: dict[str, Any],
    *,
    roots: Optional[list[Path]] = None,
    which: Optional[ Any] = None,
    run_gateway: Optional[Any] = None,
) -> dict[str, Any]:
    """유료 모델 호출 없이 Hermes 실행 파일·프로필·config.yaml·게이트웨이 응답을 검증한다."""
    import logging
    import time
    from backend import api_errors
    from backend.hermes_import import probe as hermes_probe

    t0 = time.monotonic()
    if not isinstance(target, dict):
        return {"ok": False, "stage": "validate", "error": "Invalid Hermes entry", "seconds": 0.0, "command": None}

    linked_entry: Optional[dict[str, Any]] = None
    if isinstance(target.get("engine"), dict):
        eng = target["engine"]
        linked_entry = model_entry(target)
        cmd = str(eng.get("command") or (linked_entry or {}).get("command") or "").strip()
        profile = hermes_profile_of_agent(target, linked_entry)
    else:
        cmd = str(target.get("command") or "").strip()
        profile = hermes_profile_of_model(target)

    if not is_hermes_command(cmd):
        return {
            "ok": False,
            "stage": "validate",
            "error": f"'{cmd}' is not a Hermes command",
            "binary": None,
            "profile": profile,
            "home": None,
            "config": None,
            "gateway": None,
            "seconds": round(time.monotonic() - t0, 2),
            "command": None,
        }

    binary = which(cmd) if which is not None else _hermes_program(cmd)

    if not binary:
        return {
            "ok": False,
            "stage": "binary",
            "error": f"Hermes binary '{cmd}' was not found on PATH",
            "binary": None,
            "profile": profile,
            "home": None,
            "config": None,
            "gateway": None,
            "seconds": round(time.monotonic() - t0, 2),
            "command": None,
        }

    if not profile:
        return {
            "ok": False,
            "stage": "profile",
            "error": "Hermes command requires an explicit profile (e.g. --profile <name> — no silent default)",
            "binary": binary,
            "profile": None,
            "home": None,
            "config": None,
            "gateway": None,
            "seconds": round(time.monotonic() - t0, 2),
            "command": None,
        }

    env_home = _hermes_env_home_of(target) or (_hermes_env_home_of(linked_entry) if linked_entry else None)
    profile_dir, expected_dir = _resolve_hermes_profile_home(profile, env_home=env_home, roots=roots)
    if profile_dir is None:
        return {
            "ok": False,
            "stage": "profile",
            "error": f"Hermes profile '{profile}' does not exist ({expected_dir})",
            "binary": binary,
            "profile": profile,
            "home": str(expected_dir),
            "config": None,
            "gateway": None,
            "seconds": round(time.monotonic() - t0, 2),
            "command": None,
        }

    config_path = profile_dir / "config.yaml"
    if config_path.is_symlink() or not config_path.is_file():
        return {
            "ok": False,
            "stage": "config",
            "error": f"Hermes profile '{profile}' is missing config.yaml ({config_path})",
            "binary": binary,
            "profile": profile,
            "home": str(profile_dir),
            "config": str(config_path),
            "gateway": None,
            "seconds": round(time.monotonic() - t0, 2),
            "command": None,
        }

    try:
        raw_cfg = config_path.read_text(encoding="utf-8")
        cfg_lines = [
            ln.strip() for ln in raw_cfg.splitlines() if ln.strip() and not ln.lstrip().startswith("#")
        ]
        if not cfg_lines or (cfg_lines != ["{}"] and not any(":" in ln and not ln.startswith("-") for ln in cfg_lines)):
            raise ValueError("config.yaml must contain key: value settings")
        summary = hermes_probe.config_summary(profile_dir)
    except (OSError, ValueError) as exc:
        logging.getLogger("nabla.roster").warning("Hermes config.yaml check failed (%s): %s", type(exc).__name__, api_errors.redact_log_text(str(exc)))
        problem = ("Nabla couldn't read config.yaml. Check the file permissions." if isinstance(exc, OSError)
                   else "Check that config.yaml contains valid settings in UTF-8.")
        return {
            "ok": False,
            "stage": "config",
            "error": problem,
            "binary": binary,
            "profile": profile,
            "home": str(profile_dir),
            "config": str(config_path),
            "gateway": None,
            "seconds": round(time.monotonic() - t0, 2),
            "command": None,
        }

    gw_cmd = f"{cmd} --profile {profile} gateway status"
    runner = run_gateway or _run_hermes_gateway_status
    gw = runner(binary, profile, profile_dir)
    if not gw.get("ok"):
        return {
            "ok": False,
            "stage": "gateway",
            "error": gw.get("error") or "Hermes gateway did not respond",
            "text": gw.get("output") or "",
            "binary": binary,
            "profile": profile,
            "home": str(profile_dir),
            "config": str(config_path),
            "gateway": gw,
            "seconds": round(time.monotonic() - t0, 2),
            "command": gw_cmd,
        }

    model_hint = f" ({summary['model']})" if summary.get("model") else ""
    text = f"{hermes_display_name(profile)}{model_hint} · {gw.get('output') or 'gateway running'}"
    return {
        "ok": True,
        "stage": "gateway",
        "error": None,
        "text": text[:400],
        "binary": binary,
        "profile": profile,
        "home": str(profile_dir),
        "config": str(config_path),
        "gateway": gw,
        "seconds": round(time.monotonic() - t0, 2),
        "command": gw_cmd,
    }
