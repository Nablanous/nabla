"""Builder Studio 가 짓는 에이전트의 저장소 — 로스터 명세 v2 · 판 · 바인딩 · 저장 거절 · 실행 준비 거절(D195 · AP1).

화면은 `Agent`, 문서의 낱말은 agent profile, 코드는 로스터의 명세 v2 다(⟨결정 7⟩ — `profile` 이라는 새 코드 이름을 짓지 않는다.
`backend/agent_profiles.py` 는 D174 의 **계산되는** 읽기 모델이라 다른 것이다). 한 편은 넷으로 산다.

| 무엇 | 자리 | 성격 |
|---|---|---|
| 정의 | `registry/roster/<id>.json`(`schema: 2` · `revision`) | 옮길 수 있다 — 경로 · 이메일 · 비밀 · 키 이름 · 계정 · 명령이 없다 |
| 페르소나 | `registry/souls/<id>.md` | 정의의 일부(8,000자) |
| 바인딩 | `config/agent-bindings/<id>.json` | 이 PC 의 것 — 어느 기반 등록(계정)으로 도는가(`agent_bindings`) |
| 판 기록 | `config/agent_revisions/<id>/r<n>.json` | 저장마다 앞 판 하나 — Undo 는 그것을 새 판으로 쓴다 |

쓰기 문은 여기 하나다 — 만들기(이름에서 id) · 고치기(`base_revision` 대조, 어긋나면 409) · Undo · 지우기가 모두 한
`repository_edit.transaction` 안에서 돈다. 판 번호는 저장소만 매기고 지우고 다시 만들어도 되풀이하지 않는다(이름마다 가장 큰 판을 남긴다).

저장 때 거절하는 것(PRD §4.4) — 정의에 절대 경로 · 이메일 · 비밀 꼴 · 키 이름, 기반 등록이 가질 칸(계정 · 인증 · 명령 · 전송로 · 하네스 모드),
`engine` 의 `model_id` · `submodel` 밖의 칸, 바인딩의 기반이 없거나 꺼졌거나 하네스가 다르거나 WSL 등록인 것, 그리고 꺼진 칸에 들어오는 새 값
(켜짐 판정 — `harness_capabilities`, 조용히 버리지 않는다). 이미 저장된 값이 CLI 판이 바뀌어 꺼진 것은 저장을 막지 않고 실행 준비
(`run_refusal` — `composite.resolve_agents` · 풀 배정)가 거절한다. AP1 에는 덮개 함수가 없으므로 범위의 하네스 모두가
`Not available on this version` 이다 — 실행 길은 AP2 부터 하네스마다 열린다(PRD §11).

거절 문구는 화면에 그대로 뜨는 표시 문자열이라 영어다.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

from backend import agent_bindings, agent_ids, atomic_io, repository_edit, roster, safepath, storage
from backend import harness_capabilities as caps

NAME_CAP = 80
DESCRIPTION_CAP = 300
PERSONA_CAP = 8000              # `prompt_composer.REGISTRY_FILE_CAP` — 그보다 긴 페르소나는 실행이 잘라 읽는다
HISTORY_KEEP = 50
REVISIONS_DIRNAME = "agent_revisions"
BODY_KEYS = ("name", "description", "engine", "harness", "enabled", "persona", "base_agent")
# 정의가 갖는 harness 칸(PRD §4.2). `soul` 은 저장소가 `<id>.md` 로 채운다 — 페르소나는 본문의 `persona` 글로 받는다.
HARNESS_FIELDS = ("soul_mode", "effort", "permission", "base_layer", "tool_rules", "skills", "mcp", "repository_bundles",
                  "harness_plugins", "hooks", "subagents", "dynamic_workflow", "fanout_limits")
FANOUT = ("off", "default", "on")
_REVISION_RE = re.compile(r"r(\d{1,9})\.json")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
#: 시험 자료로 쓰라고 비워 둔 이름(RFC 2606 · 6761)의 주소는 누구의 계정도 아니다
_MADE_UP_EMAIL_RE = re.compile(r"@(?:[A-Za-z0-9-]+\.)*(?:example(?:\.(?:com|net|org))?|test|invalid|localhost)$", re.I)
_KEY_NAME_RE = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_(?:API_KEY|SECRET_KEY|SECRET|AUTH_TOKEN|ACCESS_TOKEN)\b")


class SpecError(ValueError):
    """사람이 고칠 수 있는 거절(400). 메시지는 화면에 그대로 뜬다."""


class SpecMissing(LookupError):
    """그 id 의 Builder Studio 에이전트가 없다(404)."""


# ── 자리 ───────────────────────────────────────────────────────────────────────
def souls_dir() -> Path:
    return storage.registry_dir() / "souls"


def soul_path(agent_id: str) -> Optional[Path]:
    return safepath.child(souls_dir(), agent_id, ".md")


def revisions_dir(agent_id: str) -> Optional[Path]:
    if not isinstance(agent_id, str) or not roster._ID_RE.fullmatch(agent_id):
        return None
    return safepath.child(storage.root() / "config" / REVISIONS_DIRNAME, agent_id)


def read_persona(doc: dict[str, Any]) -> Optional[str]:
    soul = (doc.get("harness") or {}).get("soul") if isinstance(doc.get("harness"), dict) else None
    p = safepath.child(souls_dir(), soul) if isinstance(soul, str) else None
    try:
        return atomic_io.read_text(p) if p is not None and p.is_file() else None
    except OSError:
        return None


# ── id ─────────────────────────────────────────────────────────────────────────
def id_from_name(name: str) -> str:
    """이름에서 id 의 바탕 — 로스터 id 꼴(`[a-z][a-z0-9_-]{0,31}`)로 줄인다. 겹침은 `_free_id` 가 `-2` … 로 푼다."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9_-]+", "_", text)
    text = re.sub(r"^[^a-z]+", "", text)
    text = re.sub(r"_{2,}", "_", text)[:32].rstrip("_-")
    return text or "agent"


def _reserved() -> set[str]:
    return set(agent_ids.RESERVED)         # 설계 어시스턴트 몫의 예약 id 한 벌(코어 이름표)


def _taken(agent_id: str) -> bool:
    """로스터 · 계정 등록 · Del 의 예약 · Windows 장치 이름, 남의 페르소나 파일(공용 soul), 그리고 지운 에이전트가 남긴 Apps 기록(`apps_left`)과 겹치면
    쓸 수 없다."""
    sp = soul_path(agent_id)
    return (agent_id in _reserved() or safepath.reserved_device_name(agent_id) or roster.exists(agent_id)
            or sp is None or sp.exists() or apps_left(agent_id))


def apps_left(agent_id: str) -> bool:
    """그 id 에 앞선 에이전트의 Apps 기록이 남았는가 - 새 에이전트는 빈 채로 시작해야 하는데, 앱 연결(과 키링의 앱 자격)은 에이전트 id 로 찾으므로 같은 id 로 만든
    에이전트가 그것을 물려받는다. 기록을 읽을 수 없으면(링크가 든 Apps 폴더) 남은 것으로 본다 - 모르면 남의 것이다."""
    from backend import app_connections

    try:
        return app_connections.has_record(agent_id)
    except app_connections.AppError:
        return True


def _free_id(name: str, *, also: Iterable[Any] = ()) -> str:
    """이름에서 지은, 아직 아무도 쓰지 않는 id. `also` 는 함께 피할 id 다."""
    base = id_from_name(name)
    if not _taken(base) and base not in also:
        return base
    for n in range(2, 1000):
        suffix = f"-{n}"
        candidate = (base[:32 - len(suffix)].rstrip("_-") or "agent") + suffix
        if roster._ID_RE.fullmatch(candidate) and not _taken(candidate) and candidate not in also:
            return candidate
    raise SpecError("Choose a different name")


# ── 판 기록 ────────────────────────────────────────────────────────────────────
def _history(agent_id: str) -> list[tuple[int, Path]]:
    d = revisions_dir(agent_id)
    if d is None or not d.is_dir():
        return []
    out = []
    for p in d.glob("r*.json"):
        m = _REVISION_RE.fullmatch(p.name)
        if m:
            out.append((int(m.group(1)), p))
    return sorted(out)


def _max_revision(agent_id: str) -> int:
    hist = _history(agent_id)
    return hist[-1][0] if hist else 0


def revision_of(doc: dict[str, Any]) -> int:
    """지금 판 — 명세 v2 가 아닌 옛 파일은 0 이다(Studio 에서 처음 저장할 때 v2 가 된다, D172 §5.5)."""
    rev = doc.get("revision")
    return rev if doc.get("schema") == roster.SPEC_VERSION and isinstance(rev, int) and not isinstance(rev, bool) else 0


def _keep(agent_id: str, doc: dict[str, Any], persona: Optional[str]) -> None:
    """앞 판 하나를 판 기록에 남긴다(D172 §5.3). 오래된 판부터 지우되 가장 큰 판은 늘 남는다 — 판 번호가 되풀이되지 않게."""
    d = revisions_dir(agent_id)
    if d is None:
        raise SpecError("Invalid agent id")
    rev = revision_of(doc)
    atomic_io.write_json(d / f"r{rev}.json", {"revision": rev, "saved_at": datetime.now().isoformat(timespec="seconds"),
                                              "agent": doc, "persona": persona})
    for _, p in _history(agent_id)[:-HISTORY_KEEP]:
        atomic_io.unlink(p, missing_ok=True)


# ── 본문 → 정의 ────────────────────────────────────────────────────────────────
def _one_line(value: Any, cap: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= cap and not any(ord(c) < 32 for c in value)


def _retired_pick(entry: Optional[dict[str, Any]], submodel: Any, effort: Any) -> Optional[str]:
    """고른 모델이 카탈로그가 은퇴로 표시한 것이면 그 거절 문장(은퇴 표의 이름과 날짜), 아니면 None.

    전체 표시명(`GPT-OSS 120B (Medium)`)과 화면이 저장하는 두 축 표현(`GPT-OSS 120B` + medium)이 같은 답이다(`roster.discontinued` - 로스터의
    신규 등록 검사와 같은 판정). 쓰기 문은 이것을 꼴 검사(`_parse`)와 강도 검사(`check_definition`)보다 먼저 읽는다 - 은퇴한 모델이 "받지 않는 이름" 이나
    "받지 않는 강도" 로 거절되면 은퇴 사유와 날짜가 사라진다. 문장에는 카탈로그의 이름만 실린다(본문이 보낸 글자를 되돌려 주지 않는다)."""
    if entry is None:
        return None
    ended = roster.discontinued(entry, submodel, effort if isinstance(effort, str) else None)
    return f"engine.submodel: {ended} is discontinued according to the model catalog for '{entry.get('id')}'" if ended else None


def _parse(body: Any, *, create: bool) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise SpecError("Send the agent as a JSON object")
    allowed = set(BODY_KEYS) | (set() if create else {"base_revision"})
    extra = sorted(set(body) - allowed)
    if extra:
        hint = " — Nabla chooses the id from the name" if "id" in extra else ""
        raise SpecError("Unknown fields: " + ", ".join(extra) + hint)
    name = body.get("name")
    if not isinstance(name, str) or not _one_line(name.strip(), NAME_CAP):
        raise SpecError(f"Name must be 1-{NAME_CAP} characters on one line")
    description = body.get("description")
    if description not in (None, "") and not _one_line(description, DESCRIPTION_CAP):
        raise SpecError(f"Description must be one line of up to {DESCRIPTION_CAP} characters")
    engine = body.get("engine")
    if not isinstance(engine, dict) or set(engine) - {"model_id", "submodel"}:
        raise SpecError("engine takes model_id and submodel only — the command and its arguments come from the account's "
                        "installed agent")
    if not _one_line(engine.get("model_id"), 128):
        raise SpecError("engine.model_id names the harness")
    submodel = engine.get("submodel")
    if submodel not in (None, "") and not (isinstance(submodel, str) and roster._ARGV_VALUE_RE.fullmatch(submodel)):
        # 은퇴한 모델은 꼴 문구가 아니라 은퇴 사유와 날짜로 답한다 - Antigravity 의 표시명과 그 두 축 표현은 빈칸이 있어 이 꼴 검사에 먼저 걸렸다(2026-12-13 재감사)
        stated = body.get("harness")
        raise SpecError(_retired_pick(roster.model_entry({"engine": engine}), submodel,
                                      stated.get("effort") if isinstance(stated, dict) else None)
                        or "engine.submodel must be a model name the harness accepts")
    harness = body.get("harness") if body.get("harness") is not None else {}
    if not isinstance(harness, dict):
        raise SpecError("harness must be an object")
    if "soul" in harness:
        raise SpecError("Send the persona text as persona — Nabla keeps it in the agent's own file")
    stray = sorted(set(harness) - set(HARNESS_FIELDS))
    if stray:
        raise SpecError("harness." + ", harness.".join(stray) + " isn't part of agents built in Studio")
    if harness.get("dynamic_workflow") is not None and harness["dynamic_workflow"] not in FANOUT:
        raise SpecError("harness.dynamic_workflow must be off, default or on")
    persona = body.get("persona")
    if persona is not None and (not isinstance(persona, str) or len(persona) > PERSONA_CAP or "\x00" in persona):
        raise SpecError(f"Persona must be text of up to {PERSONA_CAP} characters")
    persona = persona if isinstance(persona, str) and persona.strip() else None
    if "enabled" in body and not isinstance(body["enabled"], bool):
        raise SpecError("enabled must be true or false")
    base_agent = body.get("base_agent")
    if base_agent is not None and not isinstance(base_agent, str):
        raise SpecError("base_agent names an installed agent")
    out = {"name": name.strip(), "description": description or None,
           "engine": {"model_id": engine["model_id"], **({"submodel": submodel} if submodel else {})},
           "harness": {k: v for k, v in harness.items() if v is not None}, "persona": persona}
    if "enabled" in body:
        out["enabled"] = body["enabled"]
    if "base_agent" in body:
        out["base_agent"] = base_agent
    return out


def _build(parsed: dict[str, Any], *, agent_id: str, revision: int, provenance: dict[str, Any]) -> dict[str, Any]:
    harness = dict(parsed["harness"])
    if parsed["persona"]:
        harness["soul"] = f"{agent_id}.md"
    doc: dict[str, Any] = {"schema": roster.SPEC_VERSION, "revision": revision, "id": agent_id, "name": parsed["name"]}
    if parsed.get("description"):
        doc["description"] = parsed["description"]
    doc.update(runtime="cli", engine=dict(parsed["engine"]), harness=harness)
    if "enabled" in parsed:
        doc["enabled"] = parsed["enabled"]
    doc.update(source=roster.USER_SOURCE, provenance=provenance)
    return doc


def _studio_provenance() -> dict[str, Any]:
    return {"source": "form", "imported_at": datetime.now().isoformat(timespec="seconds"),
            "origin": roster.STUDIO_ORIGIN, "checksum": None, "made_as": roster.CUSTOM}


# ── 정의 위생 · 바인딩 ─────────────────────────────────────────────────────────
def _text_problems(label: str, text: Any) -> list[str]:
    """정의의 글 한 칸 — 비밀 꼴 · 절대 경로(`skill_store.warnings_in` 과 같은 판정) · 이메일 · 키 이름. 값을 다시 띄우지 않는다."""
    if not isinstance(text, str) or not text:
        return []
    from backend import skill_store

    out: list[str] = []
    multi = "\n" in text
    for w in skill_store.warnings_in(text):
        where = f"{label} line {w['line']}" if multi else label
        if w["kind"] == "secret":
            out.append(f"{where} looks like a secret — an agent definition can't hold secrets")
        elif w["kind"] == "absolute_path":
            out.append(f"{where} names a folder on this computer — an agent definition can't hold absolute paths")
    if any(not _MADE_UP_EMAIL_RE.search(found.group()) for found in _EMAIL_RE.finditer(text)):
        out.append(f"{label} has an email address — accounts are chosen on each PC, not written in the agent")
    if _KEY_NAME_RE.search(text):
        out.append(f"{label} names an API key — keys are chosen on each PC, not written in the agent")
    return out


def check_definition(doc: dict[str, Any], persona: Optional[str], *, stored: Optional[dict[str, Any]] = None) -> list[str]:
    """정의 하나의 거절 사유(PRD §4.4 의 1 · 4 와 칸 모양). 바인딩 · 켜짐 판정은 따로다. `stored` 는 고치는 편의 지금 저장본이다(만들기는 None) -
    거기 이미 적혀 있던 모델 이름은 은퇴했어도 묻지 않는다."""
    harness = doc.get("harness") or {}
    shaped = {**doc, "harness": {k: v for k, v in harness.items() if k != "soul"}}
    problems = list(roster.validate_agent(shaped))
    if harness.get("soul_mode") == "replace" and not persona:
        problems.append("Replacing the harness's instructions needs a persona")
    texts: list[tuple[str, Any]] = [("Name", doc.get("name")), ("Description", doc.get("description")),
                                    ("Persona", persona)]
    rules = harness.get("tool_rules") if isinstance(harness.get("tool_rules"), dict) else {}
    texts += [(label, line) for side, label in (("allow", "Allowed tool rule"), ("deny", "Denied tool rule"))
              for line in (rules.get(side) or []) if isinstance(line, str)]
    for i, sub in enumerate(harness.get("subagents") or [], 1):
        if isinstance(sub, dict):
            texts += [(f"Subagent {i} {key}", sub.get(key)) for key in ("description", "prompt")]
    for i, hook in enumerate(harness.get("hooks") or [], 1):
        if isinstance(hook, dict):
            texts += [(f"Hook {i} matcher", hook.get("matcher"))]
            texts += [(f"Hook {i} command", arg) for arg in hook.get("command") or [] if isinstance(arg, str)]
    for label, text in texts:
        problems += _text_problems(label, text)
    entry = roster.model_entry(doc)
    submodel = (doc.get("engine") or {}).get("submodel")
    # 새로 고른 모델이 은퇴한 것이면 은퇴 사유와 날짜로 답하고 강도는 묻지 않는다 - 로스터의 신규 등록 검사(`roster._check_catalog_models`)와 같은 판정이다.
    # 이미 적혀 있던 이름은 묻지 않는다(같은 규칙의 `had`): 저장된 에이전트의 다른 칸을 고칠 수 있어야 한다
    before = stored.get("engine") if isinstance(stored, dict) and isinstance(stored.get("engine"), dict) else {}
    listed = before.get("submodels") if isinstance(before.get("submodels"), list) else []
    kept = not submodel or submodel == before.get("submodel") or submodel in listed
    retired = None if kept else _retired_pick(entry, submodel, harness.get("effort"))
    if retired:
        problems.append(retired)
    elif entry is not None and harness.get("effort"):
        from backend import single

        hint = single.effort_problem(entry, harness["effort"], submodel, harness_mode="inherit")
        if hint:
            # 여기 오는 은퇴 모델은 이미 적혀 있던 이름뿐이다. 두 축(base + 강도)으로 적힌 것은 그 base 의 강도 목록이 비어 강도 문구가 나가므로 은퇴 사유와
            # 날짜로 답하고, 표에 그대로 있는 이름은 제 강도 목록으로 판정한다(실행 문 `runs_api._retired_refusal` 과 같은 규칙)
            direct = isinstance(entry.get("retire_after"), dict) and submodel in entry["retire_after"]
            ended = None if direct else _retired_pick(entry, submodel, harness["effort"])
            problems.append(ended or f"Effort '{harness['effort']}' isn't available for this model ({hint})")
    if harness.get("mcp"):
        from backend import optional_modules

        if not optional_modules.present("backend.mcp.registry"):
            # MCP 처리 코드가 없는 설치(공개판, D663) - 고를 서버가 없다(harness.validate 와 같은 글)
            problems.append("MCP servers are not available in this build of Nabla, so mcp must be empty")
            return list(dict.fromkeys(problems))
        from backend.mcp import registry as mcp_registry

        known = {row["id"] for row in mcp_registry.list_servers(include_state=False)}
        missing = sorted(set(harness["mcp"]) - known)
        if missing:
            problems.append("Unregistered MCP servers: " + ", ".join(missing))
    return list(dict.fromkeys(problems))


def base_model_id(base: dict[str, Any]) -> Optional[str]:
    """기반 등록이 도는 모델 행 — 모델 행이 없는 터미널 등록(D110)은 가상 행의 id(= 에이전트 id, D153)다."""
    engine = base.get("engine") if isinstance(base.get("engine"), dict) else {}
    return engine.get("model_id") or (base.get("id") if roster.virtual_model_entry(base) else None)


def check_binding(doc: dict[str, Any], base_id: Any) -> tuple[Optional[dict[str, Any]], list[str]]:
    """바인딩의 기반 등록이 쓸 수 있는가(PRD §4.4 의 3) — 있고 · 기반이고 · 켜졌고 · CLI 이고 · WSL 이 아니고 · 같은 하네스."""
    if not isinstance(base_id, str) or not base_id:
        return None, ["Needs an account — choose one of the installed agents"]
    base = roster.get_agent(base_id)
    if base is None:
        return None, [f"Account '{base_id}' isn't registered on this computer"]
    if roster.agent_class(base) != roster.BASE:
        return None, [f"'{base_id}' isn't an installed agent — choose an account to run on"]
    if base.get("enabled") is False:
        return None, [f"Account '{base_id}' is turned off — turn it on in Agent Hub"]
    if base.get("runtime") != "cli":
        return None, [f"'{base_id}' isn't a CLI harness"]
    if (base.get("engine") or {}).get("wsl_distro"):
        return None, ["WSL agents can't be used as an account here yet"]
    if base_model_id(base) != (doc.get("engine") or {}).get("model_id"):
        return None, [f"Account '{base_id}' runs a different harness"]
    return base, []


def harness_of(doc: dict[str, Any], base: Optional[dict[str, Any]]) -> Optional[str]:
    """이 에이전트의 하네스 — 카탈로그 id(`registry/harnesses.json`). 바인딩이 있으면 그 기반의 행(로스터와 같은 조인), 없으면 모델
    행의 명령으로 찾는다. 프로필 id 로 먼저 찾지 않는다 — 이름에서 지은 id 가 우연히 카탈로그 id 와 같을 수 있다."""
    from backend import harness_catalog

    if base is not None:
        row = roster.harness_row(base, roster.model_entry(base), roster.command_of(base))
    else:
        entry = roster.model_entry(doc) or {}
        cmd = str(entry.get("command") or "").strip()
        row = harness_catalog.row_for(None, cmd) if cmd else harness_catalog.get((doc.get("engine") or {}).get("model_id"))
    return row.get("id") if isinstance(row, dict) else None


def _harness_name(harness: Optional[str]) -> str:
    row = caps.harness_row(harness)
    return str((row or {}).get("name") or harness or "This harness")


def _command(base: Optional[dict[str, Any]], harness: Optional[str]) -> Optional[str]:
    if base is not None:
        return roster.command_of(base)
    from backend import harness_catalog

    row = harness_catalog.get(harness) if harness else None
    return (row or {}).get("detect") or ((row or {}).get("launch") or [None])[0]


# ── 켜짐 판정을 정의에 ──────────────────────────────────────────────────────────
def field_values(doc: dict[str, Any], persona: Optional[str]) -> dict[str, Any]:
    """칸마다 이 정의가 싣는 값 — 비거나 하네스 그대로(`Default`)면 None(덮개가 싣는 것이 없어 판정할 것이 없다). `account_reuse` 는
    모든 프로필이 싣고, `base_clean` 은 바탕이 기본 `Clean` 이면 싣는다(PRD §7.3)."""
    h = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    mode = h.get("soul_mode") or "append"
    rules = h.get("tool_rules") if isinstance(h.get("tool_rules"), dict) else {}
    dw = h.get("dynamic_workflow")
    return {
        "account_reuse": True,
        "persona_append": persona if persona and mode == "append" else None,
        "persona_replace": persona if persona and mode == "replace" else None,
        "model": (doc.get("engine") or {}).get("submodel") or None,
        "effort": h.get("effort") or None,
        "permission": h.get("permission") or None,
        "tool_rules": rules if rules.get("allow") or rules.get("deny") else None,
        "base_clean": True if (h.get("base_layer") or "clean") == "clean" else None,
        "skills": h.get("skills") or None,
        "mcp": h.get("mcp") or None,
        "hooks": h.get("hooks") or None,
        "harness_plugins": h.get("harness_plugins") or None,
        "nabla_plugins": h.get("repository_bundles") or None,
        "subagents": h.get("subagents") or None,
        "fanout_off": True if dw == "off" else None,
        "fanout_on": True if dw == "on" else None,
        "fanout_limits": h.get("fanout_limits") or None,
    }


def carried(values: dict[str, Any]) -> list[str]:
    return [f for f in caps.FIELD_IDS if values.get(f) is not None]


def gate_refusals(doc: dict[str, Any], persona: Optional[str], base: Optional[dict[str, Any]], *,
                  previous: Optional[dict[str, Any]] = None, previous_persona: Optional[str] = None) -> list[str]:
    """켜짐 판정(PRD §7.3)을 정의에 — 하네스 단(`harness_capabilities.available`)이 먼저, 그다음 칸마다. `previous` 를 주면 저장의
    판정이다: 값이 그대로인 칸은 묻지 않는다(판이 바뀌어 꺼진 저장값은 저장을 막지 않고 실행 준비가 거절한다, §4.4 의 2)."""
    harness = harness_of(doc, base)
    why = caps.available(harness)
    if why:
        return [f"{_harness_name(harness)}: {why}"]
    values = field_values(doc, persona)
    fields = carried(values)
    # 같은 하네스(= 같은 모델 행 — 바인딩은 그 행을 도는 기반이어야 한다) 안의 고치기만 앞 값과 견준다. 하네스를 바꾸면 모든 칸이 새 값이다
    if previous is not None and (previous.get("engine") or {}).get("model_id") == (doc.get("engine") or {}).get("model_id"):
        old = field_values(previous, previous_persona)
        fields = [f for f in fields if values[f] != old.get(f)]
    verdicts = caps.judge(harness, fields, lambda: caps.current_version(_command(base, harness)))
    return [f"{caps.LABELS[f]}: {v.reason}" for f, v in verdicts.items() if not v.enabled]


def execution_base(doc: dict[str, Any]) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """실행 계정의 정본을 읽는다. 명시 바인딩을 잃으면 원래 편으로 폴백하지 않는다."""
    if roster.is_custom_spec(doc):
        binding = agent_bindings.get(doc.get("id"))
        if binding is None:
            return None, "Needs an account — choose one in Studio"
        base, problems = check_binding(doc, binding["base_agent"])
        return base, problems[0] if problems else None
    if roster.agent_class(doc) == roster.CUSTOM and isinstance(doc.get("id"), str):
        from backend import chat_engine

        settings, problem = chat_engine.settings_state()
        if problem:
            return None, "Agent account settings could not be read; repair them before running"
        setting = settings.get(doc["id"]) or {}
        if setting.get("base_agent_unbound") is True:
            return None, "Needs an account — choose one in Agent Hub"
        if setting.get("base_agent"):
            base, problems = check_binding(doc, setting["base_agent"])
            return base, problems[0] if problems else None
    return doc, None


def run_refusal(doc: Any) -> Optional[str]:
    """지금 이 에이전트를 돌릴 수 없는 까닭 — 명시 바인딩과 명세 v2의 실행 가능 여부를 함께 판정한다.

    바인딩(`Needs an account`) · 기반 등록의 상태 · 하네스 단 · 저장된 칸 전부의 켜짐 판정을 지금 판으로 잰다. 실행 준비의 평탄화
    (`composite.resolve_agents` — 템플릿 자신과 풀 담당), 풀 배정(리더의 이름 `TeamRunner._pool_assignee` · 자동 배정의 자격 거름
    `cannot_run`), 풀 인스턴스를 부르기 직전(`TeamRunner._dispatch_refusal`)이 부른다 — 꺼진 칸을 조용히 버리고 돌지 않는다.

    명세 v2 의 표지나 칸을 싣고도 쓰기 문이 지은 꼴이 아닌 정의(손으로 쓴 파일 — `schema` 없이 v2 칸만 있거나 `made_as: base` 를
    단 v2)도 거절한다 — 거절하지 않으면 그 칸(권한 상한 · 도구 규칙 · 훅 …)을 조용히 버리고 기반처럼 돈다."""
    if not isinstance(doc, dict):
        return None
    why = _shape_refusal(doc)
    if why:
        return why
    base, why = execution_base(doc)
    if why or not roster.is_custom_spec(doc):
        return why
    refusals = gate_refusals(doc, read_persona(doc), base)
    return "; ".join(refusals) or None


def execution_manifest(doc: dict[str, Any], entry: dict[str, Any], *, fallback: bool = False
                       ) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """선택된 기반 편을 기존 세션 manifest 인터페이스에 전달한다.

    명시 계정이 있는 특화 편의 다른 모델 폴백은 동일 계정으로 실행할 수 있을 때만 허용한다.
    계정의 저장·환경 주입 방식은 세션과 계정 저장소의 기존 계약 그대로다.
    """
    from backend.accounts import store as accounts

    base, why = execution_base(doc)
    if why:
        raise ValueError(why)
    assert base is not None
    bound_id = base["id"] if base is not doc or base.get("account") or accounts.launch_env(base) else None
    matching = (base.get("engine") or {}).get("model_id") in (None, entry.get("id"))
    manifest = accounts.manifest_for_entry(base, entry)
    if matching:
        # 원본의 실측 argv는 폴백 모델로 옮기지 않는다. 명시 계정은 그대로 잇는다.
        return (manifest if fallback and (manifest is not None or not bound_id) else base), bound_id
    if bound_id and (manifest is None or roster.on_custom_endpoint(entry)):
        raise ValueError("The selected model cannot run on this agent's assigned account")
    return manifest, bound_id


def _shape_refusal(doc: dict[str, Any]) -> Optional[str]:
    """명세 v2 의 표지(`schema: 2` · `revision`)나 v2 칸(`roster.SPEC_HARNESS_KEYS`)이 있는 정의가 쓰기 문이 지은 꼴인가 — 아니면 그 까닭.
    표지도 칸도 없는 옛 정의(기반 등록 전부)는 None 이다 — 지금처럼 돈다."""
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    if not (doc.get("schema") == roster.SPEC_VERSION or doc.get("revision") is not None
            or any(key in harness for key in roster.SPEC_HARNESS_KEYS)):
        return None
    problems = roster._spec_problems(doc)
    if problems:
        return "Agent definition is invalid: " + problems[0]
    if roster.agent_class(doc) != roster.CUSTOM:
        return f"Agent definition is invalid: schema {roster.SPEC_VERSION} is only for agents built in Studio"
    return None


# ── 쓰기 문 ────────────────────────────────────────────────────────────────────
def _check_revision(current: dict[str, Any], base_revision: Any) -> None:
    """판 대조(D172 §5.3) — 쓰기 문은 늘 `base_revision` 을 요구한다. 빠지면 400, 지금 판과 다르면 409(누가 먼저 고쳤다)."""
    if base_revision is None:
        raise SpecError("base_revision is required — reload the agent and save again")
    if not roster._whole(base_revision, 0, 10**9) or base_revision != revision_of(current):
        raise repository_edit.DocumentConflict("This agent changed. Reload it before saving")


def _current(agent_id: str) -> dict[str, Any]:
    doc = roster.get_agent(agent_id)
    if doc is None:
        raise SpecMissing(agent_id)
    if roster.agent_class(doc) != roster.CUSTOM:
        raise SpecError(f"'{agent_id}' is an installed agent — build a new agent on it instead")
    return doc


def _check(doc: dict[str, Any], persona: Optional[str], base_id: Any, *, previous: Optional[dict[str, Any]] = None,
           previous_persona: Optional[str] = None, stored: Optional[dict[str, Any]] = None) -> tuple[Optional[dict[str, Any]], list[str]]:
    problems = check_definition(doc, persona, stored=stored)
    base = None
    if base_id is not None:
        base, errs = check_binding(doc, base_id)
        problems += errs
    elif roster.model_entry(doc) is None:
        problems.append("engine.model_id must name a registered harness")
    if not problems:
        problems = gate_refusals(doc, persona, base, previous=previous, previous_persona=previous_persona)
    return base, problems


def _write(doc: dict[str, Any], persona: Optional[str], *, previous: Optional[dict[str, Any]],
           binding: tuple[bool, Optional[str]]) -> None:
    """페르소나 → 정의와 상태 → 바인딩. 하나라도 실패하면 앞 바이트로 되돌린다."""
    aid = doc["id"]
    roster_file, own_soul, binding_file = roster.agent_path(aid), soul_path(aid), agent_bindings.path(aid)
    state_file = roster.state_path(aid)
    if roster_file is None or state_file is None or own_soul is None or binding_file is None:
        raise SpecError("Invalid agent id")
    before = {p: (p.read_bytes() if p.is_file() else None) for p in (roster_file, state_file, own_soul, binding_file)}
    old_soul = ((previous or {}).get("harness") or {}).get("soul")
    try:
        if persona:
            atomic_io.write_text(own_soul, persona)
        elif old_soul == own_soul.name and own_soul.is_file():
            atomic_io.unlink(own_soul)
        base_version = repository_edit.version_of(previous) if previous else repository_edit.NEW_DOCUMENT_VERSION
        roster.save_agent(doc, base_version=base_version, spec_write=True)
        change, base_agent = binding
        if change and base_agent:
            agent_bindings.write(aid, base_agent)
        elif change:
            agent_bindings.remove(aid)
    except BaseException:
        for p, data in before.items():
            if data is None:
                atomic_io.unlink(p, missing_ok=True)
            else:
                atomic_io.write_bytes(p, data)
        raise


def create(body: Any) -> dict[str, Any]:
    """만들기 — 이름에서 id 를 짓고(겹치면 `-2` …) 판은 그 이름의 가장 큰 판 다음이다."""
    parsed = _parse(body, create=True)
    with repository_edit.transaction():
        aid = _free_id(parsed["name"])
        doc = _build(parsed, agent_id=aid, revision=_max_revision(aid) + 1, provenance=_studio_provenance())
        _, problems = _check(doc, parsed["persona"], parsed.get("base_agent"))
        if problems:
            raise SpecError("; ".join(problems))
        _write(doc, parsed["persona"], previous=None, binding=("base_agent" in parsed, parsed.get("base_agent")))
        return read(aid)


def _save_over(agent_id: str, parsed: dict[str, Any], base_revision: Any) -> dict[str, Any]:
    """고치기 · Undo 가 같이 지나는 문 — `base_revision` 이 지금 판이 아니면 409, 앞 판을 판 기록에 남기고 다음 판으로 쓴다."""
    current = _current(agent_id)
    _check_revision(current, base_revision)
    persona_now = read_persona(current)
    binding = agent_bindings.get(agent_id)
    base_id = parsed.get("base_agent") if "base_agent" in parsed else (binding or {}).get("base_agent")
    prov = {**(current.get("provenance") if isinstance(current.get("provenance"), dict) else {}), "made_as": roster.CUSTOM}
    revision = max(revision_of(current), _max_revision(agent_id)) + 1
    doc = _build(parsed, agent_id=agent_id, revision=revision, provenance=prov)
    own = soul_path(agent_id)
    old_soul = (current.get("harness") or {}).get("soul")
    if parsed["persona"] and own is not None and own.exists() and old_soul != own.name:
        raise SpecError(f"Another persona file is named {own.name} — rename that file first")
    # 옛 커스텀 편(v1)을 처음 v2 로 쓰면 칸이 모두 덮개의 길로 처음 들어온다 — 만들기처럼 모든 칸을 판정한다
    was_spec = current.get("schema") == roster.SPEC_VERSION
    _, problems = _check(doc, parsed["persona"], base_id, previous=current if was_spec else None,
                         previous_persona=persona_now, stored=current)
    if problems:
        raise SpecError("; ".join(problems))
    _keep(agent_id, current, persona_now)
    _write(doc, parsed["persona"], previous=current, binding=("base_agent" in parsed, parsed.get("base_agent")))
    return read(agent_id)


def update(agent_id: str, body: Any) -> dict[str, Any]:
    """고치기 — 본문이 정의 전체다(빠진 칸은 지운다). `base_agent` 를 빼면 바인딩은 그대로, `null` 이면 푼다."""
    parsed = _parse(body, create=False)
    with repository_edit.transaction():
        return _save_over(agent_id, parsed, body.get("base_revision"))


def _body_of(doc: dict[str, Any], persona: Optional[str]) -> dict[str, Any]:
    engine = doc.get("engine") if isinstance(doc.get("engine"), dict) else {}
    harness = doc.get("harness") if isinstance(doc.get("harness"), dict) else {}
    body: dict[str, Any] = {"name": doc.get("name"), "engine": {k: engine[k] for k in ("model_id", "submodel") if k in engine},
                            "harness": {k: harness[k] for k in HARNESS_FIELDS if k in harness}, "persona": persona}
    if doc.get("description"):
        body["description"] = doc["description"]
    if "enabled" in doc:
        body["enabled"] = doc["enabled"]
    return body


def undo(agent_id: str, base_revision: Any) -> dict[str, Any]:
    """Undo — 바로 앞 판의 정의와 페르소나를 **새 판**으로 쓴다(v1 → v2 → Undo → v3, D172 §5.3). 바인딩은 이 PC 의 것이라 그대로다."""
    with repository_edit.transaction():
        current = _current(agent_id)
        _check_revision(current, base_revision)
        older = [p for rev, p in _history(agent_id) if rev < revision_of(current)]
        if not older:
            raise SpecError("Nothing to undo")
        try:
            saved = json.loads(older[-1].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise SpecError("The previous revision can't be read") from None
        if not isinstance(saved, dict) or not isinstance(saved.get("agent"), dict):
            raise SpecError("The previous revision can't be read")
        parsed = _parse(_body_of(saved["agent"], saved.get("persona")), create=False)
        return _save_over(agent_id, parsed, base_revision)


def delete(agent_id: str, base_revision: Any) -> dict[str, Any]:
    """지우기 — 정의 · 자기 페르소나 파일 · 바인딩을 치우고 판 기록은 남긴다(다시 만들어도 판이 되풀이되지 않게)."""
    with repository_edit.transaction():
        current = _current(agent_id)
        _check_revision(current, base_revision)
        persona = read_persona(current)
        _keep(agent_id, current, persona)
        roster.delete_agent(agent_id, spec_write=True)
        own = soul_path(agent_id)
        if own is not None and (current.get("harness") or {}).get("soul") == own.name:
            atomic_io.unlink(own, missing_ok=True)
        agent_bindings.remove(agent_id)
    return {"deleted": True, "id": agent_id}


def read(agent_id: str) -> dict[str, Any]:
    """한 편 — 정의 · 페르소나 글 · 바인딩의 기반 · 판 · 하네스 · 지금 돌 수 없는 까닭. Builder Studio 가 지은 편(과 옛 커스텀 편)만."""
    doc = roster.get_agent(agent_id)
    if doc is None or roster.agent_class(doc) != roster.CUSTOM:
        raise SpecMissing(agent_id)
    binding = agent_bindings.get(agent_id)
    base = roster.get_agent(binding["base_agent"]) if binding else None
    return {"agent": doc, "persona": read_persona(doc), "base_agent": (binding or {}).get("base_agent"),
            "revision": revision_of(doc), "harness": harness_of(doc, base), "run_refusal": run_refusal(doc)}
