"""Studio 다중 하네스 에이전트 빌더(`backend/studio_harness_builders.py`)의 REST · 검증 · 롤백 · 보안 경계 시험."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from backend import repository_edit, roster, storage, studio_harness_builders as builders
from backend.main import create_app
from conftest import TEST_API_TOKEN

from _chat_engine_world import world
from _optional import has, needs


@pytest.fixture
def env(tmp_path, monkeypatch):
    world(tmp_path, monkeypatch)
    hermes_root = tmp_path / "hermes-home"
    hermes_root.mkdir()
    monkeypatch.setenv("NABLA_HERMES_ROOT", str(hermes_root))
    (storage.registry_dir() / "souls").mkdir(parents=True, exist_ok=True)
    (storage.registry_dir() / "souls" / "analyst.md").write_text("You are an analyst.", encoding="utf-8")
    (storage.registry_dir() / "skills").mkdir(parents=True, exist_ok=True)
    (storage.registry_dir() / "skills" / "triage.md").write_text("# Triage\nCheck severity first.", encoding="utf-8")
    (storage.registry_dir() / "mcp.json").write_text(
        json.dumps([{"id": "docs", "command": "docs-mcp", "args": ["--read-only"], "enabled": True}]),
        encoding="utf-8",
    )
    client = TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("127.0.0.1", 50000))
    store = client.app.state.api_auth
    _, raw = store.login(TEST_API_TOKEN, "pytest studio owner")

    def call(method: str, path: str, body=None, *, status=(200, 201)):
        resp = client.request(method, path, headers={"Cookie": f"{store.cookie_name}={raw}"}, json=body)
        assert resp.status_code in status, f"{method} {path} -> {resp.status_code}: {resp.text}"
        return resp.json()

    return SimpleNamespace(client=client, call=call, hermes_root=hermes_root, tmp_path=tmp_path)


def test_catalog_lists_all_ten_harnesses_and_knowledge(env, monkeypatch):
    installed = {"dsh", "hermes", "claude", "codex", "opencode", "kimi", "grok", "pi", "prime-agent"}
    monkeypatch.setattr(builders.shutil, "which", lambda cmd: f"/bin/{cmd}" if cmd in installed else None)
    cat = env.call("GET", "/api/registry/studio-harnesses/catalog")
    ids = [row["id"] for row in cat["harnesses"]]
    assert ids == ["dsh", "hermes", "claude", "codex", "opencode", "kimi", "grok", "gemini", "pi", "prime-agent"]
    by_id = {row["id"]: row for row in cat["harnesses"]}
    assert by_id["hermes"]["installed"] is True
    assert by_id["gemini"]["installed"] is False
    assert all(isinstance(m, str) for row in cat["harnesses"] for m in row["models"])
    assert "analyst.md" in cat["knowledge"]["souls"]
    assert "triage.md" in cat["knowledge"]["skills"]
    assert "web" in cat["options"]["hermes"]["toolsets"]
    assert "bash" in cat["options"]["opencode"]["tools"]


def test_hermes_profile_create_autoregister_connect_edit_and_rollback(env, monkeypatch):
    monkeypatch.setattr(builders.shutil, "which", lambda cmd: "/bin/hermes" if cmd == "hermes" else None)
    commands: list[list[str]] = []

    def fake_run(cmd, *, timeout=None, env=None, **_kw):
        commands.append(list(cmd))
        assert "HERMES_YOLO_MODE" not in (env or {})
        assert "HERMES_ACCEPT_HOOKS" not in (env or {})
        name = cmd[3]
        pdir = env_obj.hermes_root / "profiles" / name
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "config.yaml").write_text("model:\n  default: old-model\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    env_obj = env
    linked: list[str] = []

    def fake_connect(*, profile=None, **_kw):
        linked.append(profile)
        return {"state": "connected"}

    monkeypatch.setattr(builders, "run_sync", fake_run)
    from backend import hermes_connect
    monkeypatch.setattr(hermes_connect, "connect_hermes", fake_connect)

    created = env.call("POST", "/api/registry/studio-harnesses", {
        "harness": "hermes",
        "id": "my_hermes",
        "name": "My Hermes",
        "description": "Personal Hermes assistant",
        "instructions": "Be crisp and reliable.",
        "knowledge": {"soul": "analyst.md", "skills": ["triage.md"], "rubric": None},
        "settings": {
            "source_profile": "personal",
            "provider": "nous",
            "model": "hermes-4",
            "effort": "high",
            "toolsets": ["web", "terminal", "file", "memory"],
            "max_turns": 15,
            "connect_personal": True,
        },
        "base_version": repository_edit.NEW_DOCUMENT_VERSION,
    })
    assert created["id"] == "my_hermes"
    assert created["personal_connected"] is True
    assert linked == ["my_hermes"]
    assert commands[0][:5] == ["hermes", "profile", "create", "my_hermes", "--no-alias"]
    assert "--clone-from" in commands[0] and "personal" in commands[0]

    profile_dir = env.hermes_root / "profiles" / "my_hermes"
    soul_text = (profile_dir / "SOUL.md").read_text(encoding="utf-8")
    assert "Be crisp and reliable." in soul_text and "You are an analyst." in soul_text and "Check severity first." in soul_text
    cfg_text = (profile_dir / "config.yaml").read_text(encoding="utf-8")
    assert "hermes-4" in cfg_text and "nous" in cfg_text and "high" in cfg_text

    # models.json 과 roster 가 자동으로 들어갔고 불변식 검증도 통과한다
    model_entry = next(m for m in storage.list_models() if m["id"] == "my_hermes")
    assert storage.validate_model_entry(model_entry) == []
    assert model_entry["cli"]["env"]["HERMES_HOME"].endswith("my_hermes")
    assert "-t" in model_entry["cli"]["args"] and "web,terminal,file,memory" in model_entry["cli"]["args"]
    assert roster.get_agent("my_hermes") is not None

    # get_spec 라운드트립 + 충돌(409) + 업데이트 + 삭제
    spec = env.call("GET", "/api/registry/studio-harnesses/my_hermes")
    assert spec["harness"] == "hermes"
    assert spec["instructions"] == "Be crisp and reliable."
    assert spec["settings"]["max_turns"] == 15

    env.call("POST", "/api/registry/studio-harnesses", {
        **spec,
        "name": "Stale Edit",
        "base_version": repository_edit.NEW_DOCUMENT_VERSION,
    }, status=(409,))

    updated = env.call("POST", "/api/registry/studio-harnesses", {
        **spec,
        "name": "My Hermes v2",
        "settings": {**spec["settings"], "connect_personal": False, "max_turns": 25},
    })
    assert updated["name"] == "My Hermes v2"
    assert len(commands) == 1  # 기존 프로필 수정 시 profile create 를 다시 부르지 않는다

    removed = env.call("DELETE", "/api/registry/studio-harnesses/my_hermes")
    assert "roster" in removed["removed"] and "model" in removed["removed"]
    assert roster.get_agent("my_hermes") is None

    # 저장 중 실패하면 새로 만든 Hermes 프로필까지 롤백한다
    def fail_save(_doc, **_kw):
        raise ValueError("Simulated roster write failure")

    monkeypatch.setattr(roster, "save_agent", fail_save)
    env.call("POST", "/api/registry/studio-harnesses", {
        "harness": "hermes",
        "id": "rollback_hermes",
        "name": "Rollback Hermes",
        "instructions": "Will roll back",
        "settings": {"toolsets": ["web"], "connect_personal": False},
        "base_version": repository_edit.NEW_DOCUMENT_VERSION,
    }, status=(400,))
    assert not (env.hermes_root / "profiles" / "rollback_hermes").exists()
    assert not any(m["id"] == "rollback_hermes" for m in storage.list_models())


@pytest.mark.parametrize("harness_id,settings,expected_in_args,expected_env_key", [
    pytest.param("claude", {"model": "claude-sonnet-5-5", "effort": "high", "permission_mode": "plan",
                "allowed_tools": ["Read", "Grep"], "disallowed_tools": ["Bash"],
                "disable_slash_commands": True, "mcp": ["docs"], "prompt_mode": "append"},
     ["--permission-mode", "plan", "--allowedTools", "Read,Grep", "--disallowedTools", "Bash",
      "--disable-slash-commands", "--append-system-prompt-file", "--mcp-config", "--strict-mcp-config"],
     None, marks=needs("backend.mcp")),
    ("codex", {"model": "gpt-6.3-astra", "effort": "high", "sandbox": "read-only", "web_search": "disabled",
               "disable_subagents": True, "max_concurrent_agents": 4, "max_depth": 2,
               "ignore_user_config": True, "prompt_mode": "replace"},
     ["exec", "--ignore-user-config", "--sandbox", "read-only", "-c", "agents.enabled=false"],
     None),
    pytest.param("opencode", {"mode": "primary", "model": "openai/gpt-6", "variant": "high",
                  "permissions": {"bash": "deny", "read": "allow"}, "pure": True,
                  "disable_claude_code": True, "mcp": ["docs"], "prompt_mode": "append"},
     ["run", "--agent", "studio_opencode", "--pure", "--model", "openai/gpt-6", "--variant", "high"],
     "OPENCODE_CONFIG_CONTENT", marks=needs("backend.mcp")),
    ("kimi", {"model": "kimi-k3", "effort": "max", "permission_mode": "yolo",
              "allowed_tools": ["Read", "Grep"], "disable_fanout": True,
              "max_swarm_concurrency": 8, "prompt_mode": "append"},
     ["--agent-file", "-m", "kimi-k3", "--yolo", "-p", "{prompt}"],
     "KIMI_MODEL_THINKING_EFFORT"),
    ("grok", {"model": "grok-4", "effort": "high", "permission_mode": "acceptEdits",
              "allowed_tools": ["read_file", "grep"], "disallowed_tools": ["run_terminal_command"],
              "disable_web_search": True, "disable_subagents": True, "disable_memory": True,
              "max_turns": 12, "prompt_mode": "replace"},
     ["--reasoning-effort", "high", "--permission-mode", "acceptEdits", "--tools", "read_file,grep",
      "--disable-web-search", "--no-subagents", "--no-memory", "--max-turns", "12", "--system-prompt-file"],
     None),
    ("gemini", {"model": "gemini-4-neon", "approval_mode": "auto_edit",
                "disable_extensions": True, "allowed_mcp_servers": ["docs"]},
     ["-m", "gemini-4-neon", "--approval-mode", "auto_edit", "-e", "none", "--allowed-mcp-server-names", "docs"],
     "GEMINI_SYSTEM_MD"),
    ("pi", {"provider": "openai", "model": "gpt-6", "thinking": "high", "no_builtin_tools": True,
            "tools": ["read"], "exclude_tools": ["bash"], "no_extensions": True, "no_mcp": True,
            "no_skills": True, "no_context_files": True, "offline": True, "prompt_mode": "append"},
     ["-p", "--no-session", "--provider", "openai", "--model", "gpt-6", "--thinking", "high",
      "--no-builtin-tools", "--tools", "read", "--exclude-tools", "bash", "--no-extensions",
      "--no-mcp", "--no-skills", "--no-context-files", "--offline", "--append-system-prompt"],
     None),
    ("prime-agent", {"provider": "anthropic", "model": "claude-sonnet-5-5", "thinking": "medium",
                     "tools": ["read", "grep"], "no_extensions": True, "offline": True,
                     "autonomous": True, "autonomous_max_turns": 10, "prompt_mode": "append"},
     ["-p", "--no-session", "--provider", "anthropic", "--thinking", "medium",
      "--autonomous", "--autonomous-max-turns", "10", "--append-system-prompt"],
     None),
])
def test_all_cli_harness_builders_roundtrip(env, monkeypatch, harness_id, settings, expected_in_args, expected_env_key):
    monkeypatch.setattr(builders.shutil, "which", lambda cmd: f"/bin/{cmd}")
    aid = f"studio_{harness_id.replace('-', '_')}"
    saved = env.call("POST", "/api/registry/studio-harnesses", {
        "harness": harness_id,
        "id": aid,
        "name": f"Studio {harness_id}",
        "description": f"Configured {harness_id} agent",
        "instructions": "Follow the checklist carefully.",
        "settings": settings,
        "base_version": repository_edit.NEW_DOCUMENT_VERSION,
    })
    assert saved["id"] == aid
    model = next(m for m in storage.list_models() if m["id"] == aid)
    assert storage.validate_model_entry(model) == []
    args = model["cli"]["args"]
    for token in expected_in_args:
        assert token in args, f"{token!r} missing from {args}"
    if expected_env_key:
        assert expected_env_key in (model["cli"].get("env") or {})
    if harness_id == "opencode":
        cfg = json.loads(model["cli"]["env"]["OPENCODE_CONFIG_CONTENT"])
        assert cfg["agent"][aid]["permission"] == {"bash": "deny", "read": "allow"}
        assert "docs" in cfg["mcp"]
    if harness_id == "kimi":
        md = builders.artifact_path("kimi", aid, ".md").read_text(encoding="utf-8")
        assert "AgentSwarm" in md and "${base_prompt}" in md
    if harness_id == "claude":
        mcp_json = json.loads(builders.artifact_path("claude", aid, ".mcp.json").read_text(encoding="utf-8"))
        assert "docs" in mcp_json["mcpServers"]

    # 조회 및 삭제까지 깔끔하게 동작한다
    got = env.call("GET", f"/api/registry/studio-harnesses/{aid}")
    assert got["harness"] == harness_id and got["instructions"] == "Follow the checklist carefully."
    deleted = env.call("DELETE", f"/api/registry/studio-harnesses/{aid}")
    assert "roster" in deleted["removed"] and "model" in deleted["removed"]
    assert roster.get_agent(aid) is None


@pytest.mark.parametrize("harness_id,settings", [
    ("opencode", {"permissions": {"bash": "deny"}}), ("hermes", {"toolsets": ["web"], "connect_personal": False})])
def test_a_team_runs_the_agent_with_what_the_form_saved(env, monkeypatch, harness_id, settings):
    """OpenCode 와 Hermes 는 격리 홈을 갖는다(D721). 그 홈에는 사람의 설정이 없을 뿐, 폼에 적은 지시문과 막아 둔 도구는 실행과 Test connection 에 그대로 있어야 한다."""
    from backend import harness_probe, opencode_cli
    from backend.executor.adapters import external_cli
    from backend.executor.adapters.cli_common import ProcResult

    def make_profile(cmd, **_kw):
        (env.hermes_root / "profiles" / cmd[3]).mkdir(parents=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setenv("NABLA_CLI_HOME", str(env.tmp_path / "cli-home"))
    monkeypatch.setattr(builders.shutil, "which", lambda cmd: f"/bin/{cmd}")
    monkeypatch.setattr(builders, "run_sync", make_profile)
    env.call("POST", "/api/registry/studio-harnesses", {
        "harness": harness_id, "id": "reviewer", "name": "Reviewer", "instructions": "Follow the checklist.", "settings": settings,
        "base_version": repository_edit.NEW_DOCUMENT_VERSION})
    doc, calls = roster.get_agent("reviewer"), []

    async def run(args, *, env, **_kw):
        calls.append((args, env))
        return ProcResult(0, "done", "", 0.1, False)

    monkeypatch.setattr(external_cli, "run_cli", run)
    node = {"id": "n", **roster.node_overlay(doc)}
    assert node["harness_mode"] == roster.ISOLATED
    asyncio.run(external_cli.ExternalCLIAdapter(roster.model_entry(doc)).call("Look at this change.", node, env.tmp_path))
    args, ran = calls[0]
    probed = harness_probe._family_env(harness_id, doc)
    if harness_id == "hermes":
        assert args[args.index("-q") + 1] == "Follow the checklist.\n\nLook at this change."
        assert Path(probed["HERMES_HOME"]).name == Path(ran["HERMES_HOME"]).name == "reviewer"          # 두 길 모두 그 에이전트의 프로필에서 로그인을 잇는다
        return
    assert ran["OPENCODE_CONFIG_CONTENT"] == opencode_cli.launch(args, probed)[1]["OPENCODE_CONFIG_CONTENT"]      # 두 길 모두 띄우기 직전에 깔린 판의 말로 옮긴다
    own = json.loads(ran["OPENCODE_CONFIG_CONTENT"])
    assert own["agent"]["reviewer"]["permission"] == {"bash": "deny"}
    assert Path(own["instructions"][0]).read_text(encoding="utf-8").strip() == "Follow the checklist."


@pytest.mark.parametrize("harness_id", ["claude", "opencode"])
def test_the_agents_page_shows_what_the_form_says(env, monkeypatch, harness_id):
    """에이전트 화면의 Instructions 는 폼에 적은 글이다. 빈 칸으로 보이면 사람은 지시를 잃은 줄 알고 다시 적는다. 고치는 곳은 그 폼이라 여기서는 읽기만 한다."""
    monkeypatch.setattr(builders.shutil, "which", lambda cmd: f"/bin/{cmd}")
    env.call("POST", "/api/registry/studio-harnesses", {
        "harness": harness_id, "id": "reviewer", "name": "Reviewer", "instructions": "Follow the checklist.\nThen say what is left.",
        "settings": {}, "base_version": repository_edit.NEW_DOCUMENT_VERSION})
    page = "/api/registry/roster/reviewer/system-prompt"
    view = env.call("GET", page)
    assert (view["text"], view["editable"], view["file"]) == ("Follow the checklist.\nThen say what is left.", False, None)
    assert view["reason"] == "These instructions are part of its Studio settings. Choose Edit to change them."
    refused = env.call("PUT", page, {"text": "Something else.", "base_version": view["version"]}, status=(400,))
    assert refused["detail"] == view["reason"]


def test_text_added_on_the_agents_page_before_can_still_be_taken_away(env, monkeypatch):
    """이 칸이 비어 보이던 때 적어 둔 글(soul)은 팀에서 역할로 함께 실린다. 고치고 지울 수 있어야 하고, 지우면 폼의 글이 보인다."""
    monkeypatch.setattr(builders.shutil, "which", lambda cmd: f"/bin/{cmd}")
    env.call("POST", "/api/registry/studio-harnesses", {
        "harness": "claude", "id": "reviewer", "name": "Reviewer", "instructions": "Follow the checklist.", "settings": {},
        "base_version": repository_edit.NEW_DOCUMENT_VERSION})
    doc = roster.get_agent("reviewer")
    (storage.registry_dir() / "souls" / "reviewer.md").write_text("Added on the page.\n", encoding="utf-8")
    roster.save_agent({**doc, "harness": {**doc["harness"], "soul": "reviewer.md"}}, base_version=repository_edit.version_of(doc))
    page = "/api/registry/roster/reviewer/system-prompt"
    view = env.call("GET", page)
    assert (view["text"], view["editable"]) == ("Added on the page.", True)
    after = env.call("PUT", page, {"text": "", "base_version": view["version"]})
    assert (after["text"], after["editable"]) == ("Follow the checklist.", False)


def _studio_grok(env, monkeypatch, settings, version="2.0.25") -> dict:
    monkeypatch.setattr(builders.shutil, "which", lambda cmd: f"/bin/{cmd}")
    monkeypatch.setattr(builders.harness_capabilities, "current_version", lambda command: version)
    env.call("POST", "/api/registry/studio-harnesses", {
        "harness": "grok", "id": "studio_grok", "name": "Studio Grok", "description": "Works on files", "instructions": "Work.",
        "settings": settings, "base_version": repository_edit.NEW_DOCUMENT_VERSION})
    return next(m for m in storage.list_models() if m["id"] == "studio_grok")["cli"]


def _values(args, flag):
    return [args[i + 1] for i, a in enumerate(args) if a == flag]


SCHEDULER = "scheduler_create,scheduler_list,scheduler_delete"
NO_CHILDREN = {"GROK_SUBAGENTS": "0", "GROK_WORKFLOWS": "0"}


@pytest.mark.parametrize("settings,version,allow", [
    ({}, "2.0.25", ["Edit(./**)"]),                                                          # 폼의 처음 값이 acceptEdits 다
    ({"disable_subagents": True, "disallowed_tools": ["web_fetch"]}, "2.0.25", ["Edit(./**)"]),
    ({}, "1.0.116", []), ({}, None, []),                                                     # 1.x 에서는 같은 규칙이 작업 폴더 밖을 열었다
])
def test_a_grok_agent_that_edits_stays_inside_the_folder(env, monkeypatch, settings, version, allow):
    """`grok -p --permission-mode acceptEdits` 하나로는 첫 쓰기에서 턴이 취소된다(D862, 1.0.13 · 1.0.116 · 2.0.25 실측) - 물을 사람이 없다. 작업 폴더 안의 편집만 여는 규칙을 함께 보낸다.
    인자는 저장할 때의 판으로 적히므로 자식은 늘 끈다 - 1.x 로 돌아간 PC 에서 자식은 다른 폴더에서 시작해 거기에 쓴다."""
    cli = _studio_grok(env, monkeypatch, settings, version)
    args = cli["args"]
    assert _values(args, "--allow") == allow and _values(args, "--deny") == ["Bash", "MCPTool"]
    assert args.count("--no-subagents") == 1 and cli["env"] == NO_CHILDREN
    assert _values(args, "--disallowed-tools") == [",".join([*settings.get("disallowed_tools", []), SCHEDULER])]


def test_a_grok_agent_that_plans_gets_the_built_in_limits(env, monkeypatch):
    """`--permission-mode plan` 하나로는 명령을 돌렸다(`mkdir`, 1.0.116 실측). 고른 도구는 읽기 도구 안에서만 남는다."""
    cli = _studio_grok(env, monkeypatch, {"permission_mode": "plan", "allowed_tools": ["read_file", "run_terminal_command"], "disallowed_tools": ["grep"]})
    args = cli["args"]
    assert _values(args, "--tools") == ["read_file"] and _values(args, "--disallowed-tools") == ["Agent,use_tool,search_tool,grep"]
    assert _values(args, "--deny") == ["Bash", "Edit", "MCPTool"] and _values(args, "--allow") == []
    assert args.count("--no-subagents") == 1 and cli["env"] == NO_CHILDREN


@pytest.mark.parametrize("mode", ["default", "bypassPermissions"])
def test_other_grok_agents_get_no_rules_and_children_off_means_off(env, monkeypatch, mode):
    cli = _studio_grok(env, monkeypatch, {"permission_mode": mode})
    assert not {"--allow", "--deny", "--disallowed-tools", "--no-subagents"} & set(cli["args"]) and "env" not in cli
    env.call("DELETE", "/api/registry/studio-harnesses/studio_grok")
    cli = _studio_grok(env, monkeypatch, {"permission_mode": mode, "disable_subagents": True})
    # 2.x 는 `--no-subagents` 뒤에도 `Execute` 로 자식을 띄우고 1.x 는 예약 도구로 띄운다
    assert "--no-subagents" in cli["args"] and _values(cli["args"], "--disallowed-tools") == [SCHEDULER] and cli["env"] == NO_CHILDREN


def test_security_and_validation_reject_unsafe_inputs(env, monkeypatch):
    monkeypatch.setattr(builders.shutil, "which", lambda cmd: "/bin/claude" if cmd == "claude" else None)
    # 미설치 CLI 거부
    env.call("POST", "/api/registry/studio-harnesses", {
        "harness": "gemini", "id": "my_gem", "name": "My Gem", "settings": {},
    }, status=(400,))
    # 경로 탈출 · 예약 id 거부
    for bad_id in ("../escape", "del", "CON", "BadUpper"):
        env.call("POST", "/api/registry/studio-harnesses", {
            "harness": "claude", "id": bad_id, "name": "Bad", "settings": {},
        }, status=(400,))
    # 비밀값 포함 지침 거부
    env.call("POST", "/api/registry/studio-harnesses", {
        "harness": "claude", "id": "leak_agent", "name": "Leak",
        "instructions": "Use " + "sk-" + "synthetic" + "0" * 24,
        "settings": {},
    }, status=(400,))
    # 알 수 없는 도구명 거부
    env.call("POST", "/api/registry/studio-harnesses", {
        "harness": "claude", "id": "bad_tools", "name": "Bad Tools",
        "settings": {"allowed_tools": ["NotARealTool"]},
    }, status=(400,))
    # 승인 정책이 켜진 상태에서 브라우저 세션 없는 토큰 호출은 require_human 이 거부한다
    from backend import approval_policy
    approval_policy.save(
        {**approval_policy.DEFAULT, "mode": "all"},
        {"by": "session", "session": "pytest", "at": "2026-12-15T00:00:00Z"},
    )
    env.client.cookies.clear()
    resp = env.client.post(
        "/api/registry/studio-harnesses",
        headers={"Authorization": f"Bearer {TEST_API_TOKEN}"},
        json={"harness": "claude", "id": "no_human", "name": "No Human", "settings": {}},
    )
    assert resp.status_code == 403


def test_kimi_without_instructions_keeps_agent_file_and_hermes_refuses_unmanaged_overwrite(env, monkeypatch):
    monkeypatch.setattr(builders.shutil, "which", lambda cmd: f"/bin/{cmd}")
    # P1 #1: Kimi 에이전트는 지침이 비어 있어도 --agent-file 대상 .md 를 유지해야 한다
    saved = env.call("POST", "/api/registry/studio-harnesses", {
        "harness": "kimi",
        "id": "kimi_no_prompt",
        "name": "Kimi Minimal",
        "instructions": "",
        "settings": {"allowed_tools": ["Read", "Grep"], "disable_fanout": True},
        "base_version": repository_edit.NEW_DOCUMENT_VERSION,
    })
    assert saved["id"] == "kimi_no_prompt"
    md_path = builders.artifact_path("kimi", "kimi_no_prompt", ".md")
    assert md_path.is_file()
    assert "allowed_tools" not in md_path.read_text(encoding="utf-8") and "Read" in md_path.read_text(encoding="utf-8")

    # P1 #2: Nabla 가 관리하지 않는 기존 Hermes 프로필 폴더가 디스크에 있으면 덮어쓰기를 거부한다
    native_dir = env.hermes_root / "profiles" / "native_existing"
    native_dir.mkdir(parents=True, exist_ok=True)
    (native_dir / "SOUL.md").write_text("Original user soul\n", encoding="utf-8")
    (native_dir / "config.yaml").write_text("# user comment\nmodel:\n  default: custom-model\n", encoding="utf-8")
    env.call("POST", "/api/registry/studio-harnesses", {
        "harness": "hermes",
        "id": "native_existing",
        "name": "Should Not Overwrite",
        "instructions": "Overwritten soul",
        "settings": {"model": "other-model", "toolsets": ["web"]},
        "base_version": repository_edit.NEW_DOCUMENT_VERSION,
    }, status=(400,))
    assert (native_dir / "SOUL.md").read_text(encoding="utf-8") == "Original user soul\n"
    assert "# user comment" in (native_dir / "config.yaml").read_text(encoding="utf-8")

    # P2: delete() 중 roster.delete_agent 가 AgentNotDeleted 로 거절되면 모델과 아티팩트가 그대로 남는다
    def block_delete(_aid):
        raise roster.AgentNotDeleted("blocked by test")

    monkeypatch.setattr(roster, "delete_agent", block_delete)
    with pytest.raises(roster.AgentNotDeleted):
        builders.delete("kimi_no_prompt")
    assert md_path.is_file()
    assert any(m["id"] == "kimi_no_prompt" for m in storage.read_model_rows())


def test_a_studio_agent_is_specialized_and_chat_does_not_open_a_plain_cli_for_it(env, monkeypatch):
    """Studio 의 폼이 지은 편은 분류(`agent_class`)로는 기반이지만 사람이 역할을 준 에이전트다(D769) - Agent Hub 홈에 서고 얼굴이 있으며, Chat 은 그것을 기본 CLI 로 바꿔 열지 않는다."""
    from backend import chat_engines

    monkeypatch.setattr(builders.shutil, "which", lambda cmd: f"/bin/{cmd}")
    env.call("POST", "/api/registry/studio-harnesses", {
        "harness": "claude", "id": "studio-reviewer", "name": "Code reviewer", "instructions": "Review changes.", "settings": {},
        "base_version": repository_edit.NEW_DOCUMENT_VERSION,
    })
    doc = env.call("GET", "/api/registry/roster/studio-reviewer")
    assert doc["agent_class"] == roster.BASE and doc["specialized"] is True
    assert doc["profile_icon"] == "review" and doc["profile_color"] and doc["profile_head"]
    assert "specialized" not in roster.get_agent("studio-reviewer")
    listed = {row["id"]: row["specialized"] for row in env.call("GET", "/api/registry/roster")}
    assert listed["studio-reviewer"] is True and listed["claude"] is False

    refusal = chat_engines.engine_driver(roster.get_agent("studio-reviewer"))["refusal"]
    assert refusal["code"] == "unsupported_base" and refusal["message"] == chat_engines.OWN_COMMAND_WHY
    assert chat_engines.engine_driver(roster.get_agent("claude"))["refusal"] is None

    # 모델을 고르지 않았다 - CLI 의 기본이고, 그 표지(와 D769 전의 이름 `claude-studio-reviewer`)는 고를 모델이 아니다
    entry = next(row for row in storage.list_models() if row["id"] == "studio-reviewer")
    assert entry["cli_model"] == "agent-default" and storage.validate_model_entry(entry) == []
    storage.save_model({**entry, "cli_model": "claude-studio-reviewer", "submodels": ["claude-studio-reviewer"]})
    models = next(row["models"] for row in env.call("GET", "/api/registry/studio-harnesses/catalog")["harnesses"] if row["id"] == "claude")
    assert "claude-studio-reviewer" not in models and "agent-default" not in models


@pytest.mark.parametrize(("harness_id", "settings", "alone"), [
    ("opencode", {}, True), ("claude", {}, False), ("claude", {"strict_mcp": True}, True), ("codex", {}, False), ("codex", {"ignore_user_config": True}, True),
    pytest.param("opencode", {"mcp": ["docs"]}, True, marks=needs("backend.mcp")), pytest.param("claude", {"mcp": ["docs"]}, True, marks=needs("backend.mcp")),
])
def test_the_page_knows_which_servers_reach_the_agent(env, monkeypatch, harness_id, settings, alone):
    """OpenCode 는 격리 홈에서 돌아 사람의 MCP 서버가 안 가고, Claude Code · Codex 는 사람의 홈에서 돌아(D62) 그대로 간다 - 그 폼이 제 명령줄로 막은 때만 안 간다.
    폼에서 붙인 서버는 어느 편이든 간다."""
    from backend import native_apps
    from backend.harness_inventory import context

    monkeypatch.setattr(builders.shutil, "which", lambda cmd: f"/bin/{cmd}")
    monkeypatch.setattr(context, "run_command", lambda argv, **_kw: SimpleNamespace(returncode=0, stdout="{}", stderr=""))
    env.call("POST", "/api/registry/studio-harnesses", {
        "harness": harness_id, "id": "stock-checker", "name": "Stock checker", "instructions": "Count twice.", "settings": settings,
        "base_version": repository_edit.NEW_DOCUMENT_VERSION,
    })
    body = env.call("GET", "/api/registry/roster/stock-checker/inventory")
    assert (body["supported"], body["isolated"], body["attached"]) == (True, alone, settings.get("mcp", []))
    assert native_apps.view("stock-checker")["isolation"] == ("strips" if alone else "keeps")


def test_a_dsh_agent_opens_with_the_values_it_was_saved_with(env, monkeypatch):
    from backend import harness

    servers = ["docs"] if has("backend.mcp") else []
    monkeypatch.setattr(harness, "plugin_stack", lambda *_a, **_k: {"available": True, "profile": "headless", "plugins": [], "reason": ""})
    monkeypatch.setenv("DSH_HOME", str(env.tmp_path / "dsh-home"))
    env.call("POST", "/api/registry/studio-harnesses", {
        "harness": "dsh", "id": "digger", "name": "Digger", "description": "Finds things out", "provider": "deepseek-official", "model": "deepseek-v4-flash",
        "permission": "read-only", "plugins": {}, "knowledge": {"soul": "analyst.md", "skills": [], "rubric": None}, "mcp": servers,
        "base_version": repository_edit.NEW_DOCUMENT_VERSION,
    })
    spec = env.call("GET", "/api/registry/studio-harnesses/digger")
    assert (spec["name"], spec["description"], spec["harness"]) == ("Digger", "Finds things out", "dsh")
    assert spec["settings"]["permission"] == "read-only" and spec["settings"]["mcp"] == servers and spec["knowledge"]["soul"] == "analyst.md"
    again = env.call("POST", "/api/registry/studio-harnesses", {
        "harness": "dsh", "id": "digger", "name": "Digger", "description": "Digs deeper", **spec["settings"], "knowledge": spec["knowledge"], "base_version": spec["base_version"],
    })
    assert again["description"] == "Digs deeper"
    # 폼의 값이 없는(전에 만든) 에이전트는 패치만 보인다
    harness.settings_path("digger").unlink()
    spec = env.call("GET", "/api/registry/studio-harnesses/digger")
    assert spec["settings"] is None and "deepseek-v4-flash" in spec["patch"]
