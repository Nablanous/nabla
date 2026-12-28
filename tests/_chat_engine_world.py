"""채팅 엔진 제어 평면(D648 · D649) 시험의 공용 세계 — Studio 시험의 세계(`_agent_specs.make_world`) 위에 특화 에이전트 · 스킬 · 계정 등록 · 엔진 연결을 깐다.

임시 데이터 뿌리 하나에 기반 등록 넷(`claude` · `claude-work` · `codex` · `agy`)이 있고 soul 은 없다. 실 `~/.claude` · `~/.codex` 를 읽지 않고, 엔진 서버의 출처는
늘 닫힌 포트를 가리킨다(`dead_origin`) — 어떤 시험도 실제 엔진에 닿지 않는다. 비밀 꼴 글자는 실행 중에 이어 붙여 짓는다(파일에 그 꼴이 남지 않게).
"""
from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

from backend import (agent_status, atomic_io, chat_engine, chat_engines, connection_keys, engine_threads, harness_acp, harness_catalog, roster, skill_store,
                     storage, tasks)
from backend import connection_capabilities as groups                # 연결 능력 표는 코어다(D663)

from _agent_specs import base_doc, make_world
from _fake_harness import install, on_path
from _paths import REPO_ROOT

SKILL_BODY = "# Skill: {title}\n\n## 수행할 업무\n\n일.\n\n## 작업 절차\n\n1. 한다.\n\n## 검증 기준\n\n- 확인.\n"


def dead_origin() -> str:
    """아무도 듣지 않는 루프백 포트 하나 — 운영체제가 고른 빈 포트를 잡았다 놓는다(고정 포트를 쓰지 않는다)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}"


def world(tmp_path: Path, monkeypatch) -> Path:
    root = make_world(tmp_path, monkeypatch)
    monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, dead_origin())
    monkeypatch.setenv(chat_engine.WEB_ORIGIN_ENV, "http://127.0.0.1:43733")
    monkeypatch.delenv(chat_engine.EMBED_SECRET_ENV, raising=False)
    monkeypatch.setattr(agent_status, "installation", lambda doc, **kwargs: (True, None))
    monkeypatch.setattr(agent_status, "auth_status", lambda *args, **kwargs: agent_status.AuthEvidence(
        agent_status.AuthStatus("unknown", "none")))
    # 일반 엔진 시험의 등록은 서로 다른 합성 계정이다. 신원 검증 자체를 재는 시험은
    # 이 증거를 바꿔 미확정 · 중복 · 대기 표지를 실제 판정에 통과시킨다.
    from backend.accounts import store as accounts
    monkeypatch.setattr(accounts, "_probe_agent_identity", lambda doc, **kwargs: (
        frozenset({("email", f"{doc['id']}@example.test")}), True,
    ))
    # 일반 시험은 이미 고유성이 확인되어 지문이 저장된 계정을 전제로 한다.
    for doc in roster.list_agents():
        if accounts.native_account_vendor(doc) is not None:
            accounts.remember_verified_identity(doc, frozenset({("email", f"{doc['id']}@example.test")}))
    return root


#: 지어낸 OpenRouter 열쇠 - 낱말 `synthetic` 을 품는다(실제 열쇠가 아니다)
SYNTHETIC_OPENROUTER_KEY = "sk-or-synthetic-" + "k7" * 16


def del_on_openrouter(monkeypatch, *, key: str | None = SYNTHETIC_OPENROUTER_KEY) -> None:
    """엔진의 Del 이 서는 세계(D673) - 이 저장소 카탈로그의 OpenRouter 행(Del 의 고정 모델)을 시험 세계의 모델 목록에 더하고 지어낸 열쇠를 프로세스 환경에 둔다.
    `key=None` 이면 열쇠를 지운다(`key_missing`)."""
    import json

    from _paths import REPO_ROOT

    real = json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8"))
    rows = real if isinstance(real, list) else real.get("models", [])
    row = next(r for r in rows if r.get("id") == "openrouter-api")
    path = storage.registry_dir() / "models.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    listed = doc if isinstance(doc, list) else doc.setdefault("models", [])
    if not any(isinstance(r, dict) and r.get("id") == row["id"] for r in listed):
        listed.append(row)
    atomic_io.write_json(path, doc)
    if key is None:
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    else:
        monkeypatch.setenv("OPENROUTER_API_KEY", key)


def skill(name: str, *, title: str = "Review", description: str = "Review a change", body: str = SKILL_BODY) -> str:
    folder = storage.registry_dir() / "skills"
    folder.mkdir(parents=True, exist_ok=True)
    head = {"name": name, "description": description, "when_to_use": "필요할 때", "tools": "없음"}
    (folder / f"{name}.md").write_bytes(skill_store.render(head, body.format(title=title)).encode("utf-8"))
    return f"{name}.md"


def custom(aid: str, *, model_id: str = "claude-code", soul: str | None = "You review diffs carefully.", harness: dict | None = None,
           harness_mode: str | None = "inherit", engine: dict | None = None, **extra: Any) -> dict[str, Any]:
    """Agent Hub · Del 이 짓는 꼴의 v1 커스텀 편 — 만든 길의 표지는 `custom` 이다."""
    spec = dict(harness or {})
    if soul is not None:
        (storage.registry_dir() / "souls" / f"{aid}.md").write_text(soul + "\n", encoding="utf-8")
        spec["soul"] = f"{aid}.md"
    doc = {"id": aid, "name": extra.pop("name", aid.replace("_", " ").title()), "description": extra.pop("description", "A test agent"),
           "runtime": "cli", "engine": {"model_id": model_id, **(engine or {})}, "harness": spec,
           "capabilities": {"agentic": True, "permission": "enforced"}, "source": "user",
           "provenance": {"source": "form", "imported_at": None, "origin": "Agent Hub", "checksum": None, "made_as": "custom"}}
    if harness_mode is not None:
        doc["harness_mode"] = harness_mode
    doc.update(extra)
    return roster.save_agent(doc)


def saved_team(sid: str, name: str, *, lead: str = "claude") -> str:
    """저장된 팀 하나 - 엔진이 그 팀의 스레드에 적는 id(`team--<토큰>`)를 돌려준다."""
    atomic_io.write_json(storage.structures_dir() / f"{sid}.json", {
        "meta": {"id": sid, "name": name}, "graph": {"nodes": [{"id": "lead", "kind": "agent", "agent_ref": lead}], "edges": []}})
    return f"team--{sid}"


def account(aid: str, root: Path, *, vendor: str = "claude") -> Path:
    """D173 계정 등록 하나(`config/agent-accounts/<id>.json`) — 계정 폴더는 데이터 뿌리 밖의 임시 폴더다. 자격 파일은 만들지 않는다."""
    folder = root.parent / f"{aid}-home"
    folder.mkdir(parents=True, exist_ok=True)
    model_id = "claude-code" if vendor == "claude" else "codex"
    env_name = "CLAUDE_CONFIG_DIR" if vendor == "claude" else "CODEX_HOME"
    cred = ".credentials.json" if vendor == "claude" else "auth.json"
    doc = {"id": aid, "name": f"{vendor.title()} · {aid}", "runtime": "cli", "harness_mode": "inherit", "enabled": True,
           "account": {"vendor": vendor, "label": aid, "config_dir": str(folder), "credentials_ref": str(folder / cred)},
           "engine": {"model_id": model_id, "env": {env_name: str(folder)}}, "harness": {},
           "capabilities": {"agentic": True, "permission": "enforced"}, "source": "user",
           "provenance": {"source": "harness-catalog", "imported_at": None, "origin": model_id, "checksum": None, "made_as": "base"}}
    atomic_io.write_json(storage.root() / "config" / "agent-accounts" / f"{aid}.json", doc)
    from backend.accounts import store as accounts
    accounts.remember_verified_identity(doc, frozenset({("email", f"{aid}@example.test")}))
    return folder


def engine_connection(*, on: bool = True) -> str:
    """`nabla engine setup` 이 짓는 연결(능력은 `chat_engine` 하나)과 그 열쇠 — 열쇠는 시험 안에서 서버가 만든 것이다."""
    can = {name: (name == chat_engine.CAPABILITY and on) for name in groups.CAPABILITIES}
    tasks.put_connection(chat_engine.CONNECTION_ID, {"kind": "local", "service": "other", "can": can, "allow": {}}, create_only=True)
    return connection_keys.issue(chat_engine.CONNECTION_ID)["key"]


def fake_openai_key() -> str:
    return "sk-" + "Q7x" * 12


def fake_connection_key() -> str:
    return connection_keys.PREFIX + "Z9_" * 14 + "a"


REAL_AUTH, REAL_INSTALLATION = agent_status.auth_status, agent_status.installation      # 세계가 봉인하기 전의 제품 함수
DEEPSEEK_KEY = "sk-test-NOT-A-REAL-KEY-" + "71aa"


def repo_row(file: str, key: str | None, hid: str) -> dict:
    doc = json.loads((REPO_ROOT / "registry" / file).read_text(encoding="utf-8"))
    return next(row for row in (doc[key] if key else doc) if row["id"] == hid)


def deepseek_pc(tmp_path: Path, monkeypatch) -> Path:
    """DeepSeek(D880)이 깔리고 키가 있고 켜진 PC - 위의 세계에 저장소의 진짜 `dsh` 행 둘을 더한 것이다. 설치본은 가짜 npm 패키지이고 키는 지어낸 글이다. 엔진 · dsh · Node 는
    뜨지 않는다. 시험은 여기서 하나씩 뺀다."""
    root = world(tmp_path, monkeypatch)
    monkeypatch.setattr(engine_threads, "_call", engine_down)
    models = storage.registry_dir() / "models.json"
    models.write_text(json.dumps([*json.loads(models.read_text(encoding="utf-8")), repo_row("models.json", None, "dsh-acp")]), encoding="utf-8")
    table = storage.registry_dir() / harness_catalog.CATALOG_FILE
    rows = json.loads(table.read_text(encoding="utf-8"))["harnesses"]
    table.write_text(json.dumps({"harnesses": [*rows, repo_row("harnesses.json", "harnesses", "dsh")]}), encoding="utf-8")
    command = install(tmp_path / "npm")
    on_path(monkeypatch, dsh=command, node=str(tmp_path / "node"))
    monkeypatch.setattr(harness_acp, "engine_node", lambda: None)
    monkeypatch.setattr(harness_acp, "_node_version", lambda node, environ=None: (26, 13, 1))
    ours = ("deepseek", "dsh-acp")                                          # 그 등록과, 에이전트 없이 묻는 모델 행
    monkeypatch.setattr(agent_status, "installation", lambda doc, **kwargs: REAL_INSTALLATION(doc, **kwargs) if doc["id"] in ours else (True, None))
    monkeypatch.setattr(agent_status, "auth_status", lambda doc, *args, **kwargs: REAL_AUTH(doc, *args, **kwargs) if doc["id"] in ours
                        else agent_status.AuthEvidence(agent_status.AuthStatus("unknown", "none")))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    save_deepseek_key(root)
    roster.save_agent(base_doc("deepseek", "dsh-acp", name="DeepSeek"))
    return root


def engine_down(method, path, **kwargs):
    raise chat_engine.EngineError(503, "engine_unreachable", engine_threads.ENGINE_DOWN)


def save_deepseek_key(root: Path, value: str | None = DEEPSEEK_KEY) -> None:
    (root / ".env").write_text(f"DEEPSEEK_API_KEY={value}\n" if value else "", encoding="utf-8")


def deepseek_engine(monkeypatch, *, harnesses: bool, instances=()) -> dict[str, Any]:
    """그 엔진이 답하는 목록(계약 6c) - `harnesses` 가 거짓이면 D880 앞의 엔진이다."""
    doc = {"drivers": [{"driver": d, "displayName": d, "defaultInstanceId": None if d == "acpRegistry" else d, "secondAccounts": False,
                        **({"harnesses": True} if harnesses and d == "acpRegistry" else {})} for d in (*chat_engines.DEFAULT_DRIVERS, "acpRegistry")],
           "instances": list(instances), "keepAwake": True, "runningKnown": True, "appliedRevision": "r1"}
    monkeypatch.setattr(engine_threads, "_call", lambda method, path, **kwargs: doc)
    chat_engines.read_engine()
    return doc
