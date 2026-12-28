"""계정 등록·기존 등록 이행·쿼터·실행 환경을 임시 루트에서 검사한다."""
import asyncio
import copy
import json
import os
import stat
import threading
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from starlette.testclient import TestClient

from backend import agent_catalog, atomic_io, composite, roster, storage, usage
from backend.accounts import store

_REAL_IDENTITY_SOURCES = usage._identity_sources
from backend.executor.adapters import claude_cli, codex_cli, isolation, kimi_cli
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.sessions import HeadlessSession, PtySession
from backend.main import create_app
from _optional import needs


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "isolated"))
    reg = tmp_path / "registry"
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    models = [{"id": "claude-code", "command": "claude", "interface": "cli", "adapter": "claude", "cli_model": "test-model"},
              {"id": "codex", "command": "codex", "interface": "cli", "adapter": "codex", "cli_model": "test-model"},
              {"id": "kimi", "command": "kimi", "interface": "cli", "adapter": "kimi", "cli_model": "test-model"}]
    model_of = {"claude": "claude-code", "codex": "codex", "kimi": "kimi"}
    atomic_io.write_json(reg / "models.json", models)
    atomic_io.write_json(reg / "harnesses.json", {"harnesses": [
        {"id": vendor, "name": vendor, "detect": vendor, "launch": [vendor], "inject": "argv"}
        for vendor in store.ENV_NAMES]})
    for vendor in store.ENV_NAMES:
        roster.save_agent({"id": vendor, "name": vendor.title(), "runtime": "cli", "source": "user", "enabled": True,
                           "harness_mode": "inherit", "engine": {"model_id": model_of[vendor], "command": vendor},
                           "harness": {}, "capabilities": {"supports_session": True}})
    monkeypatch.setattr(agent_catalog, "detections", lambda *args: {"installed": [
        {"id": vendor, "name": vendor.title(), "distro": None, "location": "Local", "binary": vendor, "path": "/fake/" + vendor}
        for vendor in store.ENV_NAMES], "distros": [], "errors": []})
    monkeypatch.setattr(usage, "_catalog", lambda: {m["id"]: m for m in models})
    # 일반 등록/삭제 테스트는 제공자 CLI 에서 확정 로그아웃을 받은 상황을 사용한다.
    # 신원 조회 실패가 관심사인 테스트는 이 응답을 별도로 바꾼다.
    from backend.accounts import identity
    monkeypatch.setattr(identity, "_run_status", lambda vendor, exe, folder: ProcResult(
        returncode=1,
        stdout=json.dumps({"loggedIn": False}) if vendor == "claude" else "Not logged in",
        stderr="", duration=0.0,
    ))
    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda name: f"/fake/{name}")
    return tmp_path


def register(world, vendor="claude", ident="personal"):
    (world / ident).mkdir(exist_ok=True)
    return store.register(vendor, {"id": ident, "label": ident.title(), "config_dir": str(world / ident)})


def test_account_toggle_and_registration_preserve_repository_defaults(world):
    from backend import eval_store, repository_edit
    from tests.model.test_repository_bundle_store import members

    eval_store.save(json.loads(members()["evals/answer_check.json"]), create=True)
    original = roster.get_agent("claude")
    roster.save_agent({**original, "harness": {"evals": ["answer_check"]}},
                      base_version=repository_edit.version_of(original))
    selected = register(world)
    assert selected["harness"]["evals"] == ["answer_check"]
    store.set_enabled("personal", False)
    assert not roster.get_agent("personal")["enabled"]
    assert roster.get_agent("personal")["harness"]["evals"] == ["answer_check"]
    assert not roster.agent_path("personal").exists()


def test_portable_import_restores_native_account_file_on_failure(world, monkeypatch):
    from backend import bundle, eval_store, repository_edit
    from tests.model.test_repository_bundle_store import members

    selected = register(world)
    eval_store.save(json.loads(members()["evals/answer_check.json"]), create=True)
    roster.save_agent({**selected, "harness": {"evals": ["answer_check"]}},
                      base_version=repository_edit.version_of(selected))
    team = {"meta": {"id": "account-team", "name": "Account team", "version": 1, "status": "draft"},
            "graph": {"nodes": [{"id": "a", "agent_ref": "personal", "role_prompt": "검사한다."}],
                      "edges": [], "final_output": "a"}, "policy": {}}
    storage.save_structure(team)
    raw = bundle.build_bundle_zip("account-team")
    current = roster.get_agent("personal")
    roster.save_agent({**current, "harness": {}}, base_version=repository_edit.version_of(current))
    before = store.path("personal").read_bytes()
    probe = bundle.import_bundle_zip(raw, dry_run=True)
    assert probe["risks"]["agents"][0]["id"] == "personal"
    def fail(*args, **kwargs):
        assert roster.get_agent("personal")["harness"]["evals"] == ["answer_check"]
        raise RuntimeError("Team write failed")
    monkeypatch.setattr(storage, "save_structure", fail)
    with pytest.raises(RuntimeError, match="Team write failed"):
        bundle.import_bundle_zip(raw, confirm=True, replace_agent_defaults=True, on_conflict="overwrite", base_versions=probe["base_versions"])
    assert store.path("personal").read_bytes() == before
    assert not roster.agent_path("personal").exists()


@pytest.mark.parametrize("replace_defaults", [False, True])
def test_team_import_preserves_native_account_auth_and_probe_in_both_choices(world, replace_defaults):
    from backend import bundle, eval_store, repository_edit
    from tests.model.test_repository_bundle_store import members

    selected = register(world)
    eval_store.save(json.loads(members()["evals/answer_check.json"]), create=True)
    roster.save_agent({**selected, "harness": {"evals": ["answer_check"]}}, base_version=repository_edit.version_of(selected))
    team = {"meta": {"id": "account-team", "name": "Account team", "version": 1, "status": "draft"},
            "graph": {"nodes": [{"id": "a", "agent_ref": "personal", "role_prompt": "검사한다."}],
                      "edges": [], "final_output": "a"}, "policy": {}}
    storage.save_structure(team)
    raw = bundle.build_bundle_zip("account-team")
    current = roster.get_agent("personal")
    credentials = Path(current["account"]["credentials_ref"])
    atomic_io.write_text(credentials, '{"fixture": true}\n')
    local = roster.save_agent({**current, "harness": {"effort": "low"}, "auth": {"auth_file": str(credentials)},
                               "last_probe": {"ok": True, "at": "2026-10-13T19:30:00"}},
                              base_version=repository_edit.version_of(current))
    before = store.path("personal").read_bytes()
    probe = bundle.import_bundle_zip(raw, dry_run=True)
    bundle.import_bundle_zip(raw, confirm=True, replace_agent_defaults=replace_defaults, on_conflict="overwrite",
                             base_versions=probe["base_versions"])
    after = roster.get_agent("personal")
    assert {key: value for key, value in after.items() if key != "harness"} == {key: value for key, value in local.items() if key != "harness"}
    assert after["harness"]["effort"] == "low"
    assert after["harness"].get("evals", []) == (["answer_check"] if replace_defaults else [])
    if not replace_defaults:
        assert store.path("personal").read_bytes() == before
    assert credentials.read_text(encoding="utf-8") == '{"fixture": true}\n'
    assert not roster.agent_path("personal").exists()


def test_single_registration_migration_is_lossless_and_idempotent(world):
    p = roster.agent_path("claude")
    before = p.read_bytes()
    legacy = roster.get_agent("claude")
    for _ in range(2):
        data = agent_catalog.snapshot()
        old = next(r for r in data["installed"] if r["id"] == "claude")["agents"][0]
        assert old["id"] == "claude" and old["account"]["config_dir"] == str(world / "home" / ".claude")
        assert old["account"]["credentials_ref"].endswith(".credentials.json")
        assert old["account_explicit"] is False
    register(world)
    assert p.read_bytes() == before and roster.get_agent("claude") == legacy
    assert {a["id"] for a in roster.list_agents()} == set(store.ENV_NAMES) | {"personal"}
    assert store.path("personal").is_file() and not roster.agent_path("personal").exists()


async def test_legacy_default_session_keeps_native_profile_locations(world):
    from backend.executor.adapters.base import AdapterResult
    class Capture:
        async def call(self, prompt, node_spec, workspace, **kwargs):
            assert "_account" not in node_spec
            return AdapterResult(text="OK", duration=0, ok=True)
    doc = roster.get_agent("claude")
    assert store.launch_env(doc) == {}
    await HeadlessSession(Capture(), manifest=doc).send("p", {"id": "n"}, world)


@pytest.mark.parametrize("vendor", store.ENV_NAMES)
def test_two_accounts_are_registered_and_independently_enabled(world, vendor):
    a, b = register(world, vendor, "work"), register(world, vendor, "personal")
    assert a["engine"]["model_id"] == b["engine"]["model_id"]
    assert store.launch_env(a) != store.launch_env(b)
    store.set_enabled("work", False)
    assert roster.get_agent("personal")["enabled"] is True
    agent_catalog.set_default("personal")
    assert storage.app_settings()["chat_defaults"]["agent"] == "personal"
    assert next(r for r in agent_catalog.snapshot()["installed"] if r["id"] == vendor)["agent_id"] == "personal"
    store.set_enabled("personal", False)
    assert storage.app_settings()["chat_defaults"]["agent"] is None


def test_an_account_that_is_the_only_registration_of_its_cli_is_the_install_rows_agent(world):
    """PR #730 Codex 재확인 #5 - 그 CLI 의 등록이 사람이 이름 지은 계정 하나뿐이면 설치 표가 그 계정을 구독 줄의 대표(`agent_id`)로 고른다(`_agents_for` 는
    계정을 거르지 않는다). Providers 는 설치 표를 기다리는 동안 이런 등록도 Other providers 에서 늦춘다(`connectModel.otherProviderRows` 의 `subs: null`) -
    늦추지 않으면 설치 표가 온 뒤 그 줄이 Subscriptions 로 옮겨 가 그 줄이 쥔 초점이 BODY 로 떨어진다."""
    register(world, "claude", "claude-work")
    atomic_io.unlink(roster.agent_path("claude"))
    found = next(r for r in agent_catalog.snapshot()["installed"] if r["id"] == "claude")
    assert found["agent_id"] == "claude-work" and [a["id"] for a in found["agents"]] == ["claude-work"]


@pytest.mark.parametrize("vendor", store.ENV_NAMES)
def test_duplicate_paths_and_ids_are_rejected_without_overwriting(world, vendor):
    register(world, vendor)
    before = store.path("personal").read_bytes()
    for body in [dict(id="personal", label="New", config_dir=str(world / "other")),
                 dict(id="other", label="New", config_dir=str(world / "personal"))]:
        with pytest.raises(ValueError, match="already"):
            store.register(vendor, body)
    assert store.path("personal").read_bytes() == before
    assert store.path("../outside") is None


@pytest.mark.parametrize("bad", ["relative", "//remote/share/profile", "../escape", "C:/account\nsecret"])
def test_bad_paths_never_touch_credentials(world, bad, monkeypatch):
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: pytest.fail("must validate before reading any file"))
    with pytest.raises(ValueError, match="absolute local"):
        store.register("claude", dict(id="personal", label="Personal", config_dir=bad))


def test_account_schema_and_reference_validation(world):
    import jsonschema
    doc = register(world)
    jsonschema.validate(doc, json.loads(roster.schema_path().read_text(encoding="utf-8")))
    invalid = copy.deepcopy(doc)
    invalid["account"]["credentials_ref"] = "secret-value"
    assert roster.validate_agent(invalid)
    invalid = copy.deepcopy(doc)
    invalid["engine"]["env"]["CLAUDE_CONFIG_DIR"] = str(world / "another")
    assert roster.validate_agent(invalid)


def test_api_registration_and_roster_roundtrip(world):
    with TestClient(create_app()) as client:
        for ident in ("work", "personal"):
            (world / ident).mkdir()
            resp = client.post("/api/agent-catalog/claude/accounts", json={
                "id": ident, "label": ident.title(), "config_dir": str(world / ident)})
            assert resp.status_code == 200, resp.text
        docs = client.get("/api/registry/roster").json()
        assert {d["id"] for d in docs} >= {"work", "personal"}
        assert client.put("/api/agent-catalog/accounts/work/enabled", json={"enabled": False}).status_code == 200
        assert client.delete("/api/registry/roster/work").status_code == 200
        assert roster.get_agent("work") is None and roster.get_agent("personal")


def test_first_account_does_not_register_or_enable_a_default_profile(world, monkeypatch):
    from backend import harness_catalog
    base = roster.get_agent("claude")
    roster.delete_agent("claude")
    monkeypatch.setattr(harness_catalog, "_plan", lambda *a, **kw: {"agent": base, "new_model": None})
    monkeypatch.setattr(agent_catalog, "set_enabled", lambda *a: pytest.fail("must not enable another profile"))
    register(world)
    assert {d["id"] for d in roster.list_agents()} == set(store.ENV_NAMES) - {"claude"} | {"personal"}
    assert not roster.exists("claude")


@pytest.mark.parametrize("vendor", store.ADVERTISED)
@pytest.mark.parametrize("extra", [False, True])
def test_removing_last_provider_account_excludes_automatic_discovery_but_allows_reconnect(world, vendor, extra):
    from backend import harness_catalog

    native = store.default_folder(vendor)
    native.mkdir(parents=True, exist_ok=True)
    native_sentinel = native / "keep.txt"
    native_sentinel.write_text("keep native profile", encoding="utf-8")
    if extra:
        aid = f"{vendor}-extra"
        extra_doc = register(world, vendor, aid)
        extra_sentinel = Path(extra_doc["account"]["config_dir"]) / "keep.txt"
        extra_sentinel.write_text("keep external profile", encoding="utf-8")
        roster.delete_agent(vendor)
        assert not store.auto_adopt_excluded(vendor)
        assert roster.get_agent(aid) is not None
        assert vendor not in {a["id"] for a in harness_catalog.adopt_all()["added"]}
    else:
        aid = vendor

    with TestClient(create_app()) as client:
        response = client.delete(f"/api/registry/roster/{aid}")
        assert response.status_code == 200
        # 앱을 새로 열거나 Rescan 을 눌러도 서버의 영속 표지가 자동 들이기를 막는다.
        for _ in range(2):
            adopted = client.post("/api/registry/roster/adopt-all", json={})
            assert adopted.status_code == 200
            assert {"id": vendor, "status": "excluded"} in adopted.json()["skipped"]
            assert not roster.exists(vendor)
            assert not roster.exists(aid)
        assert store.auto_adopt_excluded(vendor)
        assert native_sentinel.read_text(encoding="utf-8") == "keep native profile"
        if extra:
            assert extra_sentinel.read_text(encoding="utf-8") == "keep external profile"
        # 의도적인 등록은 자동 제외 표지와 별개다.
        assert client.put(f"/api/agent-catalog/{vendor}/enabled", json={"enabled": True}).status_code == 200
        assert roster.exists(vendor)
        assert roster.get_agent(vendor)["enabled"] is True
        assert client.delete(f"/api/registry/roster/{vendor}").status_code == 200
    assert not roster.exists(vendor)
    assert {"id": vendor, "status": "excluded"} in harness_catalog.adopt_all()["skipped"]
    # 기본 등록을 되살리지 않고 명시적 계정 추가도 가능하다.
    made = store.register(vendor, {"id": f"{vendor}-reconnect", "label": "Reconnect",
                                  "config_dir": str(native), "existing": True})
    assert made["id"] == f"{vendor}-reconnect"
    assert not roster.exists(vendor)


@pytest.mark.parametrize("failure", ["marker_write", "manifest_unlink"])
def test_last_account_exclusion_rolls_back_if_removal_does_not_commit(world, monkeypatch, failure):
    aid = "claude"
    doc = roster.get_agent(aid)
    marker = store._auto_adopt_marker(aid)
    manifest = roster.agent_path(aid)
    if failure == "marker_write":
        write_text = atomic_io.write_text

        def fail_after_write(path, *args, **kwargs):
            write_text(path, *args, **kwargs)
            if path == marker:
                raise OSError("synthetic marker write failure")

        monkeypatch.setattr(atomic_io, "write_text", fail_after_write)
        expected = roster.AgentNotDeleted
    else:
        unlink = atomic_io.unlink

        def fail_manifest(path, *args, **kwargs):
            if path == manifest:
                raise atomic_io.FileBusy("synthetic manifest lock")
            unlink(path, *args, **kwargs)

        monkeypatch.setattr(atomic_io, "unlink", fail_manifest)
        expected = atomic_io.FileBusy

    with pytest.raises(expected):
        roster.delete_agent(aid)
    assert roster.get_agent(aid) == doc
    assert not store.auto_adopt_excluded(aid)


def test_automatic_discovery_rechecks_exclusion_after_a_stale_scan(world, monkeypatch):
    from backend import harness_catalog

    scan = harness_catalog.scan
    listed, continue_adopt = Event(), Event()

    def stale_scan(*args, **kwargs):
        rows = scan(*args, **kwargs)
        if not kwargs.get("include_missing"):
            # 이전 스캔이 마지막 계정을 아직 등록하지 않은 상태로 보고 왔다고 가정한다.
            for row in rows:
                if row["id"] == "claude":
                    row["status"] = harness_catalog.READY
            listed.set()
            assert continue_adopt.wait(10)
        return rows

    monkeypatch.setattr(harness_catalog, "scan", stale_scan)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(harness_catalog.adopt_all)
        try:
            assert listed.wait(10)
            assert roster.delete_agent("claude")["deleted"] is True
        finally:
            continue_adopt.set()
        result = pending.result(timeout=10)
    assert {"id": "claude", "status": "excluded"} in result["skipped"]
    assert not roster.exists("claude")


def test_missing_directory_and_unrelated_enable_are_rejected(world):
    with pytest.raises(ValueError, match="does not exist"):
        store.register("claude", {"id": "missing", "label": "Missing", "config_dir": str(world / "missing")})
    roster.save_agent({"id": "other", "name": "Other", "runtime": "cli", "engine": {"command": "custom", "args": ["{prompt}"]}})
    with pytest.raises(ValueError, match="local Claude Code, Codex and Kimi Code"):
        store.set_enabled("other", True)


async def test_same_cli_fallback_keeps_account_but_discards_original_argv(world):
    from backend.executor.team_runner import TeamRunner
    from backend.executor.adapters.base import AdapterResult
    register(world)
    runner = object.__new__(TeamRunner)
    runner._sessions, runner.session_tokens, runner.mock_headless = {}, {}, False
    runner._session_key = lambda *a: "fallback"
    class Capture:
        async def call(self, prompt, node_spec, workspace, **kw):
            assert store.selected(node_spec, "claude") == world / "personal"
            assert "_engine" not in node_spec
            return AdapterResult(text="OK", duration=0, ok=True)
    entry = {"id": "claude-fallback", "interface": "cli", "command": "claude"}
    session = runner._session_for("n", {"id": "n", "agent_ref": "personal"}, entry, Capture(), fallback=True)
    await session.send("p", {"id": "n"}, world)
    assert store.manifest_for_entry(roster.get_agent("personal"), {"id": "codex", "command": "codex"}) is None


@needs("backend.platform_api")
def test_del_saved_target_checks_local_registration_file(world):
    from backend.platform_api import _saved_target_missing
    register(world)
    assert not _saved_target_missing("agent", "personal")
    roster.delete_agent("personal")
    assert _saved_target_missing("agent", "personal")


@pytest.mark.parametrize("corruption", ["reference", "metadata", "json"])
def test_corrupt_account_cannot_launch_as_default_or_break_setup(world, monkeypatch, corruption):
    from backend.executor.team_runner import TeamRunner
    from backend import roster_api
    doc = register(world)
    if corruption == "reference":
        doc["account"]["credentials_ref"] = str(world / "wrong-ref")
    elif corruption == "metadata":
        doc.pop("account")
    atomic_io.write_json(store.path("personal"), doc)
    if corruption == "json":
        atomic_io.write_text(store.path("personal"), "{invalid synthetic JSON")
    runner = object.__new__(TeamRunner)
    runner._sessions, runner.session_tokens, runner.mock_headless = {}, {}, False
    runner._session_key = lambda *a: "corrupt"
    with pytest.raises(ValueError, match="Credential reference|Account registration"):
        runner._session_for("n", {"id": "n", "agent_ref": "personal"}, usage._catalog()["claude-code"], object())
    assert not runner._sessions
    if corruption == "reference":
        assert roster_api._logged_in(doc, usage._catalog()["claude-code"]) is None
        account = next(a for r in agent_catalog.snapshot()["installed"] for a in r["agents"] if a["id"] == "personal")
        assert account["account"] is None and account["account_explicit"] is True
    monkeypatch.setattr(roster_api, "_node_version", lambda: None)
    monkeypatch.setattr(roster_api, "_git_version", lambda: None)
    with TestClient(create_app()) as client:
        response = client.get("/api/registry/setup")
        assert response.status_code == 200, response.text


def test_local_accounts_validate_save_and_prepare_as_team_nodes(world):
    from backend.run_prep import prepare_structure
    from backend.schema.validator import validate_structure
    for ident in ("work", "personal"):
        register(world, ident=ident)
    team = {"meta": {"id": "accounts", "name": "Accounts", "status": "draft"},
            "graph": {"nodes": [{"id": "a", "agent_ref": "work", "role_prompt": "p"},
                                 {"id": "b", "agent_ref": "personal", "role_prompt": "p"}],
                      "edges": [{"from": "a", "to": "b", "transfer": {"mode": "relay", "payload": "full"}}], "final_output": "b"},
            "policy": {"max_parallel": 1}}
    valid = validate_structure(team, registry_dir=storage.registry_dir())
    assert valid.valid, valid.errors
    with TestClient(create_app()) as client:
        response = client.post("/api/structures", json=team)
        assert response.status_code == 200, response.text
    prepared = prepare_structure(team)
    assert prepared.structure is not None, prepared.errors
    isolated_registry = world / "unrelated-registry"
    isolated_registry.mkdir()
    other = validate_structure(team, registry_dir=isolated_registry)
    assert any("agent_ref" in error for error in other.errors)


@pytest.mark.parametrize("vendor", store.ENV_NAMES)
@pytest.mark.parametrize("mode", ["inherit", "isolated"])
async def test_concurrent_headless_sessions_launch_the_selected_account(world, monkeypatch, vendor, mode):
    docs = [register(world, vendor, ident) for ident in ("work", "personal")]
    module = {"claude": claude_cli, "codex": codex_cli, "kimi": kimi_cli}[vendor]
    adapter_type = {"claude": claude_cli.ClaudeCLIAdapter, "codex": codex_cli.CodexCLIAdapter, "kimi": kimi_cli.KimiCLIAdapter}[vendor]
    calls = []
    async def run(args, *, env, **kwargs):
        calls.append((args, dict(env)))
        if "-o" in args:
            Path(args[args.index("-o") + 1]).write_text("OK", encoding="utf-8")
        return ProcResult(0, json.dumps({"result": "OK", "usage": {}, "session_id": "synthetic-session"}), "", 0.1, False)
    monkeypatch.setattr(module, "run_cli", run)
    monkeypatch.setattr(isolation, "_copy_if", lambda *a: None)
    monkeypatch.setattr(isolation, "_share_file", lambda *a: None)
    entry = usage._catalog()[docs[0]["engine"]["model_id"]]
    sessions = [HeadlessSession(adapter_type(entry), manifest=doc) for doc in docs]
    await asyncio.gather(*(s.send("p", {"id": "same-node", "harness_mode": mode}, world, use_session=True) for s in sessions))
    assert len(calls) == 2
    paths = [env[store.ENV_NAMES[vendor]] for _, env in calls]
    assert len(set(paths)) == 2
    if mode == "inherit":
        assert set(paths) == {d["account"]["config_dir"] for d in docs}
    else:
        assert all(Path(p).is_relative_to(world / "isolated") for p in paths)
        if vendor == "claude":
            assert all("--setting-sources" in args for args, _ in calls)
        elif vendor == "kimi":
            assert all("--skills-dir" in args for args, _ in calls)
        else:
            assert all("project_doc_max_bytes=0" in args for args, _ in calls)
    assert "NABLA_API_TOKEN" not in calls[0][1]


def test_node_selection_survives_flattening(world):
    register(world, "claude", "work")
    register(world, "claude", "personal")
    team = {"graph": {"nodes": [{"id": "a", "agent_ref": "work"}, {"id": "b", "agent_ref": "personal"}]}}
    flat = composite.resolve_agents(team)
    assert [n["agent_ref"] for n in flat["graph"]["nodes"]] == ["work", "personal"]
    assert [store.launch_env(roster.get_agent(n["agent_ref"]))["CLAUDE_CONFIG_DIR"] for n in flat["graph"]["nodes"]] == [str(world / "work"), str(world / "personal")]


@pytest.mark.parametrize("vendor", store.ENV_NAMES)
async def test_pty_and_interactive_terminal_pass_the_selected_directory(world, monkeypatch, vendor):
    from backend.terminal import session as term, hooks
    docs = [register(world, vendor, ident) for ident in ("work", "personal")]
    captured = []
    def refuse_spawn(argv, **kwargs):
        captured.append(kwargs["env"])
        raise term.SessionError("Synthetic spawn boundary")
    monkeypatch.setattr(term, "open_session", refuse_spawn)
    monkeypatch.setattr(hooks, "launch_extra", lambda *a, **kw: ([], []))
    row = {"id": vendor, "detect": vendor, "launch": [vendor], "inject": "argv"}
    for doc in docs:
        session = PtySession(row, manifest=doc)
        result = await session.send("synthetic prompt", {"id": "n"}, world)
        assert not result.ok and "Synthetic spawn boundary" in result.error
    assert [env[store.ENV_NAMES[vendor]] for env in captured] == [d["account"]["config_dir"] for d in docs]
    captured.clear()
    with TestClient(create_app()) as client:
        for doc in docs:
            response = client.post("/api/terminals", json={"agent_id": doc["id"]})
            assert response.status_code == 400 and "Synthetic spawn boundary" in response.text
    assert [env[store.ENV_NAMES[vendor]] for env in captured] == [d["account"]["config_dir"] for d in docs]


def test_codex_push_is_not_assigned_to_the_default_or_another_account(world, monkeypatch):
    monkeypatch.setattr(usage, "_codex_pushed", None)
    monkeypatch.setattr(usage, "_codex_account_pushed", {})
    usage.update_codex_rate_limits("2026-10-12T10:00:00Z", {"primary": {"used_percent": 88}}, config_dir=str(world / "work"))
    assert usage._codex_pushed is None
    assert usage._norm(world / "personal") not in usage._codex_account_pushed
    assert usage._codex_account_pushed[usage._norm(world / "work")][2]["primary"]["used_percent"] == 88


def test_probe_isolates_the_selected_native_account(world, monkeypatch):
    from backend import harness_probe
    doc = register(world)
    seen = []
    monkeypatch.setattr(isolation, "isolated_claude_config", lambda **kw: seen.append(kw) or world / "probe-home")
    env = harness_probe._family_env("claude", doc)
    assert seen[0]["real"] == world / "personal"
    assert "account-" in seen[0]["instance"]
    assert env["CLAUDE_CONFIG_DIR"] == str(world / "probe-home")


def test_usage_is_merged_by_source_and_agent_quota_is_account_specific(world, monkeypatch, unsealed_usage_snapshot):
    register(world, "claude", "work")
    register(world, "claude", "personal")
    usage.save_account_config([dict(id="legacy-work", vendor="claude", path=str(world / "work"), label="Work")])
    monkeypatch.setattr(usage, "_mock_sealed", lambda: False)
    monkeypatch.setattr(usage, "_identity_sources", lambda: {})
    monkeypatch.setattr(usage, "_row_identity", lambda row: (None, None))
    monkeypatch.setattr(usage, "agent_identity", lambda *a, **kw: {"email": None, "identity_kind": "unknown"})
    def value(vendor, path):
        pct = 10 if Path(path).name == "work" else 80
        return {"status": "ok", "as_of": usage._now_iso(), "windows": [{"id": "session", "percent": pct, "label": "Session", "resets_at": None}]}
    monkeypatch.setattr(usage, "_extra_account_value", value)
    providers = {"claude": {"status": "ok", "as_of": usage._now_iso(), "windows": [{"percent": 99}]}}
    cards = usage._accounts(providers, refresh=True, cached_only=False)
    assert len([a for a in cards if a["vendor"] == "claude" and not a["default"]]) == 2
    assert {a["id"] for a in cards} >= {"claude:legacy-work", "claude:agent-personal"}
    monkeypatch.setattr(usage, "_cache", {**usage._cache, "claude": (usage.time.monotonic(), providers["claude"])})
    snap = usage.snapshot(cached_only=True)
    by_agent = {a["id"]: a for a in snap["agents"]}
    assert by_agent["work"]["quota"]["remaining_percent"] == 90
    assert by_agent["personal"]["quota"]["remaining_percent"] == 20
    assert by_agent["personal"]["account_id"] == "claude:agent-personal"


def test_display_account_id_collision_does_not_share_usage_cache(world):
    doc = register(world)
    usage.save_account_config([dict(id="agent-personal", vendor="claude", path=str(world / "display"), label="Display")])
    rows = store.usage_rows()
    assert len({r["id"] for r in rows}) == 2
    assert store.usage_id(doc, rows) == "claude:agent-personal-2"


def test_registering_a_reused_id_clears_account_cache_only(world, monkeypatch):
    monkeypatch.setattr(usage, "_cache", {"acct:claude:agent-personal-2": (0, {}), "claude": (0, {})})
    register(world)
    assert set(usage._cache) == {"claude"}


@pytest.mark.parametrize("vendor", store.ENV_NAMES)
@pytest.mark.parametrize("old_rate_limited", [False, True])
def test_inflight_usage_cannot_repopulate_a_replaced_registration(world, monkeypatch, vendor, old_rate_limited):
    register(world, vendor)
    monkeypatch.setattr(usage, "_mock_sealed", lambda: False)
    monkeypatch.setattr(usage, "_identity_sources", lambda: {})
    monkeypatch.setattr(usage, "_row_identity", lambda row: (None, None))
    monkeypatch.setattr(usage, "_cache", {vendor: (0, {"status": "ok"})})
    monkeypatch.setattr(usage, "_rate_limit_streaks", {})
    monkeypatch.setattr(usage, "_rate_limit_pacing", {})
    started, finish = Event(), Event()
    calls = []

    def lookup(kind, path):
        calls.append(path)
        if path == str(world / "personal"):
            started.set()
            assert finish.wait(timeout=10)
            if old_rate_limited:
                return {"status": "error", "failure_kind": "rate-limited", "windows": []}
            return {"status": "ok", "windows": [{"id": "session", "percent": 11}]}
        return {"status": "ok", "windows": [{"id": "session", "percent": 88}]}

    monkeypatch.setattr(usage, "_extra_account_value", lookup)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(usage._accounts, {}, refresh=False, cached_only=False)
        try:
            assert started.wait(timeout=10)
            roster.delete_agent("personal")
            replacement = world / "replacement"
            replacement.mkdir()
            store.register(vendor, dict(id="personal", label="Replacement", config_dir=str(replacement)))
        finally:
            finish.set()
        old = next(row for row in pending.result(timeout=15) if not row["default"])
    assert old["windows"] == [] and "last_ok" not in old
    assert set(usage._cache) == {vendor}
    assert not usage._rate_limit_streaks and not usage._rate_limit_pacing
    cached = next(row for row in usage._accounts({}, refresh=False, cached_only=True) if not row["default"])
    assert cached["label"] == "Replacement" and cached["windows"] == []
    current = next(row for row in usage._accounts({}, refresh=False, cached_only=False) if not row["default"])
    assert current["windows"][0]["percent"] == 88 and "last_ok" not in current
    assert calls == [str(world / "personal"), str(replacement)]


def test_proactive_quota_check_uses_selected_account(monkeypatch):
    from backend.executor.team_runner import TeamRunner
    runner = object.__new__(TeamRunner)
    runner._fb_threshold = 95
    monkeypatch.setattr(usage, "snapshot", lambda **kw: {
        "providers": {"claude": {"windows": [{"percent": 99}]}},
        "agents": [{"id": "personal", "provider_id": "claude", "account_id": "claude:personal"}],
        "accounts": [{"id": "claude:personal", "windows": [{"percent": 10}]}]})
    entry = {"id": "claude-code", "provider": "anthropic"}
    assert runner._provider_over_threshold(entry)
    assert not runner._provider_over_threshold(entry, "personal")


def test_usage_failure_never_borrows_default_account_quota(world, monkeypatch, unsealed_usage_snapshot):
    register(world)
    monkeypatch.setattr(usage, "_accounts", lambda *a, **kw: (_ for _ in ()).throw(ValueError("Synthetic unavailable account cards")))
    monkeypatch.setattr(usage, "_cache", {"claude": (usage.time.monotonic(), {
        "status": "ok", "as_of": usage._now_iso(), "windows": [{"percent": 99}]})})
    snap = usage.snapshot(cached_only=True)
    agent = next(a for a in snap["agents"] if a["id"] == "personal")
    assert agent["quota"]["remaining_percent"] is None


def test_new_folder_under_home_is_created_empty_and_signed_out(world):
    from backend import roster_api
    home = Path.home()
    home.mkdir(exist_ok=True)
    target = home / ".claude-work"
    assert not target.exists()
    doc = store.register("claude", {"id": "claude-work", "label": "Work", "config_dir": str(target)})
    assert target.is_dir() and list(target.iterdir()) == []
    assert doc["auth"]["auth_file"] == str(target / ".credentials.json")
    assert doc["harness_mode"] == "inherit"
    assert roster_api._logged_in(doc, usage._catalog()["claude-code"]) is False


def test_missing_parent_outside_home_and_file_paths_are_rejected(world):
    home = Path.home()
    home.mkdir(exist_ok=True)
    with pytest.raises(ValueError, match="parent folder is missing"):
        store.register("claude", {"id": "claude-work", "label": "Work", "config_dir": str(home / "no-parent" / "work")})
    assert not (home / "no-parent").exists()
    outside = world / "outside-new"
    with pytest.raises(ValueError, match="does not exist"):
        store.register("claude", {"id": "claude-work", "label": "Work", "config_dir": str(outside)})
    assert not outside.exists()
    file_path = home / "not-a-dir"
    file_path.write_text("file", encoding="utf-8")
    with pytest.raises(ValueError, match="must be a folder"):
        store.register("claude", {"id": "claude-work", "label": "Work", "config_dir": str(file_path)})


def test_failed_save_removes_only_the_folder_it_created(world, monkeypatch):
    home = Path.home()
    home.mkdir(exist_ok=True)
    new_dir = home / ".claude-rollback"
    existing_dir = home / ".claude-existing"
    existing_dir.mkdir()
    marker = existing_dir / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(roster, "save_agent", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("Synthetic save failure")))
    with pytest.raises(RuntimeError, match="Synthetic save failure"):
        store.register("claude", {"id": "claude-rollback", "label": "Rollback", "config_dir": str(new_dir)})
    assert not new_dir.exists()
    with pytest.raises(RuntimeError, match="Synthetic save failure"):
        store.register("claude", {"id": "claude-existing", "label": "Existing", "config_dir": str(existing_dir),
                                  "existing": True})
    assert existing_dir.is_dir() and marker.read_text(encoding="utf-8") == "keep"


def test_duplicate_folder_names_the_registration_that_holds_it(world):
    register(world, "claude", "personal")
    with pytest.raises(store.DuplicateAccountError, match="already connected") as exc_info:
        store.register("claude", {"id": "personal-2", "label": "Another", "config_dir": str(world / "personal")})
    assert exc_info.value.existing_id == "personal"


def test_duplicate_label_is_rejected_per_cli(world):
    register(world, "claude", "work")
    other = world / "work-2"
    other.mkdir()
    before = store.path("work").read_bytes()
    with pytest.raises(ValueError, match="already registered"):
        store.register("claude", {"id": "claude-work-2", "label": "work", "config_dir": str(other)})
    assert store.path("work").read_bytes() == before
    codex_dir = world / "codex-work"
    codex_dir.mkdir()
    codex_doc = store.register("codex", {"id": "codex-work", "label": "Work", "config_dir": str(codex_dir)})
    assert codex_doc["id"] == "codex-work"


def test_a_quick_add_takes_the_first_number_free_on_disk_and_in_the_registry(world):
    """빈 몸통은 이름표 · 아이디 · 폴더를 서버가 고른다 - 디스크에 있는 폴더, 쓰인 아이디, 이 CLI 에 있는 이름표, 지워졌어도 등록이 쥔 폴더의 번호를 건너뛴다."""
    home = Path.home()
    home.mkdir(exist_ok=True)
    (home / ".claude-account-2").mkdir()
    (world / "three").mkdir()
    store.register("claude", {"id": "claude-3", "label": "Three", "config_dir": str(world / "three")})
    (world / "four").mkdir()
    store.register("claude", {"id": "four", "label": "Account 4", "config_dir": str(world / "four")})
    gone = home / ".claude-account-5"
    store.register("claude", {"id": "five", "label": "Five", "config_dir": str(gone)})
    gone.rmdir()

    doc = store.register("claude", {"auto": True})
    target = home / ".claude-account-6"
    assert (doc["id"], doc["account"]["label"], doc["name"]) == ("claude-6", "Account 6", "Claude · Account 6")
    assert doc["account"]["config_dir"] == str(target) and target.is_dir() and list(target.iterdir()) == []
    assert doc["auth"]["auth_file"] == str(target / ".credentials.json")
    assert doc["engine"]["env"] == {"CLAUDE_CONFIG_DIR": str(target)} and doc["harness_mode"] == "inherit"
    assert store.register("claude", {})["id"] == "claude-7"
    codex = store.register("codex", {"label": "Side"})
    assert (codex["id"], codex["account"]["label"]) == ("codex-2", "Side")
    assert codex["account"]["credentials_ref"] == str(home / ".codex-account-2" / "auth.json")


@pytest.mark.parametrize("body", [{"auto": False}, {"auto": "yes"}, {"auto": True, "extra": 1}, {"auto": True, "id": "x"}])
def test_a_quick_add_takes_only_auto_and_a_label(world, body):
    home = Path.home()
    home.mkdir(exist_ok=True)
    with pytest.raises(ValueError):
        store.register("claude", body)
    assert list(home.iterdir()) == []


def test_a_quick_add_keeps_the_label_rule_of_the_cli(world):
    Path.home().mkdir(exist_ok=True)
    store.register("claude", {"label": "Work"})
    with pytest.raises(ValueError, match="already registered"):
        store.register("claude", {"label": "work"})


def test_the_quick_add_route_names_the_account_it_made(world):
    Path.home().mkdir(exist_ok=True)
    with TestClient(create_app()) as client:
        resp = client.post("/api/agent-catalog/claude/accounts", json={"auto": True})
        assert resp.status_code == 200, resp.text
        assert resp.json()["account_id"] == "claude-2"
        assert any(a["id"] == "claude-2" for row in resp.json()["installed"] for a in row.get("agents") or [])


@pytest.mark.parametrize("how", ["mapped-drive", "remote-link"])
def test_a_quick_add_refuses_a_home_that_is_not_local_before_touching_a_candidate(world, monkeypatch, how):
    """홈이 네트워크 드라이브 위이거나 원격 공유로 가는 링크면 후보 폴더를 `lexists` · `resolve` 하기 전에 거절한다 - 둘은 링크를 따라가 서버에 닿을 수 있다."""
    home = Path.home()
    home.mkdir(exist_ok=True)
    if how == "mapped-drive":
        monkeypatch.setattr(store, "_drive_is_remote", lambda p: str(p).startswith(str(home)))
    else:
        _fake_link(monkeypatch, home, EXTENDED_UNC)
    candidate = home / ".claude-account-2"
    followed = _record_folder_access(monkeypatch, candidate)
    looked = []
    real_lexists = os.path.lexists
    monkeypatch.setattr(os.path, "lexists", lambda p: looked.append(Path(p)) or real_lexists(p))
    with pytest.raises(ValueError, match="home folder is not a local directory"):
        store.register("claude", {"auto": True})
    assert followed == [] and candidate not in looked and list(home.iterdir()) == []


def test_a_quick_add_never_takes_a_folder_made_after_it_was_picked(world, monkeypatch):
    """고른 폴더를 다른 프로세스가 그새 만들면(비었어도) 그 폴더를 쓰지 않고 다음 번호로 간다 - 빠른 추가는 폴더를 배타적으로 만든다."""
    home = Path.home()
    home.mkdir(exist_ok=True)
    raced = home / ".claude-account-2"
    real_mkdir = Path.mkdir

    def racing_mkdir(self, *a, **kw):
        if self == raced and not raced.exists():
            real_mkdir(raced)
        return real_mkdir(self, *a, **kw)

    monkeypatch.setattr(Path, "mkdir", racing_mkdir)
    doc = store.register("claude", {"auto": True})
    assert (doc["id"], doc["account"]["config_dir"]) == ("claude-3", str(home / ".claude-account-3"))
    assert raced.is_dir() and list(raced.iterdir()) == []
    assert store.get("claude-2") is None and not roster.exists("claude-2")


def test_isolated_base_registration_still_yields_an_inherit_account(world):
    from backend import repository_edit
    first = roster.get_agent("claude")
    roster.save_agent({**first, "harness_mode": "isolated"}, base_version=repository_edit.version_of(first))
    doc = register(world, "claude", "work")
    assert doc["harness_mode"] == "inherit"


def test_registration_never_reads_or_copies_credentials(world, monkeypatch):
    import builtins
    import shutil as _shutil
    cred_dir = world / "with-creds"
    cred_dir.mkdir()
    cred_file = cred_dir / ".credentials.json"
    secret = '{"synthetic_token":"never-read-me"}\n'
    cred_file.write_text(secret, encoding="utf-8")
    orig_read_text = Path.read_text
    orig_read_bytes = Path.read_bytes
    orig_open = builtins.open

    def guard_read_text(self, *a, **kw):
        if self.resolve() == cred_file.resolve():
            pytest.fail("must not read credential file")
        return orig_read_text(self, *a, **kw)

    def guard_read_bytes(self, *a, **kw):
        if self.resolve() == cred_file.resolve():
            pytest.fail("must not read credential file bytes")
        return orig_read_bytes(self, *a, **kw)

    def guard_open(file, *a, **kw):
        try:
            if Path(file).resolve() == cred_file.resolve():
                pytest.fail("must not open credential file")
        except (TypeError, OSError):
            pass
        return orig_open(file, *a, **kw)

    monkeypatch.setattr(Path, "read_text", guard_read_text)
    monkeypatch.setattr(Path, "read_bytes", guard_read_bytes)
    monkeypatch.setattr(builtins, "open", guard_open)
    monkeypatch.setattr(_shutil, "copy2", lambda *a, **kw: pytest.fail("must not copy credential file"))

    doc = store.register("claude", {"id": "claude-creds", "label": "Creds", "config_dir": str(cred_dir), "existing": True})
    raw_manifest = orig_read_text(store.path("claude-creds"), encoding="utf-8")
    assert "never-read-me" not in raw_manifest
    assert orig_read_text(cred_file, encoding="utf-8") == secret
    assert doc["account"]["credentials_ref"] == str(cred_file)


def test_scan_and_snapshot_offer_account_setup_only_for_account_clis(world, monkeypatch):
    from backend import harness_catalog
    reg = storage.registry_dir()
    atomic_io.write_json(reg / "harnesses.json", {"harnesses": [
        {"id": "claude", "name": "Claude Code", "detect": "claude", "launch": ["claude"], "inject": "argv"},
        {"id": "codex", "name": "Codex", "detect": "codex", "launch": ["codex"], "inject": "argv"},
        {"id": "kimi", "name": "Kimi", "detect": "kimi", "launch": ["kimi"], "inject": "argv"},
        {"id": "gemini", "name": "Gemini CLI", "detect": "gemini", "launch": ["gemini"], "inject": "argv"},
    ]})
    monkeypatch.setattr(agent_catalog, "detections", lambda *args: {"installed": [
        {"id": "claude", "name": "Claude Code", "distro": None, "location": "Local", "binary": "claude", "path": "/fake/claude"},
        {"id": "codex", "name": "Codex", "distro": None, "location": "Local", "binary": "codex", "path": "/fake/codex"},
        {"id": "kimi", "name": "Kimi", "distro": None, "location": "Local", "binary": "kimi", "path": "/fake/kimi"},
        {"id": "gemini", "name": "Gemini CLI", "distro": None, "location": "Local", "binary": "gemini", "path": "/fake/gemini"},
    ], "distros": [], "errors": []})
    register(world, "kimi", "kimi-work")
    scan_by_id = {r["id"]: r for r in harness_catalog.scan(include_missing=True)}
    assert set(scan_by_id["claude"]["account_setup"]) == {"env", "dir_prefix", "login"}
    assert scan_by_id["claude"]["account_setup"]["dir_prefix"] == str(Path.home() / ".claude-")
    assert set(scan_by_id["codex"]["account_setup"]) == {"env", "dir_prefix", "login"}
    assert set(scan_by_id["kimi"]["account_setup"]) == {"env", "dir_prefix", "login"}
    assert scan_by_id["kimi"]["account_setup"]["env"] == "KIMI_CODE_HOME"
    assert scan_by_id["kimi"]["account_setup"]["dir_prefix"] == str(Path.home() / ".kimi-code-")
    assert scan_by_id["gemini"]["account_setup"] is None
    snap_by_id = {r["id"]: r for r in agent_catalog.snapshot()["installed"]}
    assert snap_by_id["claude"]["accounts_supported"] is True
    assert snap_by_id["claude"]["account_setup"]["dir_prefix"] == str(Path.home() / ".claude-")
    assert snap_by_id["codex"]["accounts_supported"] is True
    assert snap_by_id["kimi"]["accounts_supported"] is True
    assert snap_by_id["kimi"]["account_setup"]["env"] == "KIMI_CODE_HOME"
    assert snap_by_id["kimi"]["account_setup"]["dir_prefix"] == str(Path.home() / ".kimi-code-")
    kimi_agents = {a["id"]: a for a in snap_by_id["kimi"]["agents"]}
    assert kimi_agents["kimi"]["account_explicit"] is False and kimi_agents["kimi"]["relinkable"] is False
    assert kimi_agents["kimi-work"]["account_explicit"] is True and kimi_agents["kimi-work"]["relinkable"] is True
    assert kimi_agents["kimi-work"]["account"]["vendor"] == "kimi"
    assert snap_by_id["gemini"]["accounts_supported"] is False
    assert snap_by_id["gemini"]["account_setup"] is None


# ── 폴더 다시 잇기(relink, D483) ──────────────────────────────────────────────────────────────────
# 쓰던 로그인이 다른 폴더에 있는 계정을 위한 길이다. 자격은 가짜 값으로만 깔고, 진짜 자격 파일은 어디서도 열지 않는다.
CRED_FILES = (".credentials.json", "auth.json")


def _sign_in(folder, token="synthetic-token"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".credentials.json").write_text(
        json.dumps({"claudeAiOauth": {"accessToken": token, "subscriptionType": "max"}}), encoding="utf-8")
    return folder


def _relink(ident, folder):
    return store.relink(ident, {"config_dir": str(folder), "existing": True})


def test_relink_rewrites_only_the_folder_fields_and_never_touches_credentials(world, monkeypatch):
    import builtins
    import shutil as _shutil
    from backend import repository_edit
    doc = register(world, "claude", "personal")
    old = world / "personal"
    (old / "keep.txt").write_text("keep", encoding="utf-8")
    new = world / "signed-in"
    new.mkdir()
    cred = new / ".credentials.json"
    secret = '{"synthetic_token":"never-read-me"}\n'
    cred.write_text(secret, encoding="utf-8")
    roster.save_agent({**doc, "last_probe": {"ok": False, "at": "2026-10-18T09:00:00"}},
                      base_version=repository_edit.version_of(doc))
    before = store.get("personal")
    assert "last_probe" in before
    orig_read_text, orig_read_bytes, orig_open = Path.read_text, Path.read_bytes, builtins.open

    def touches_credentials(path):
        try:
            return Path(path).name in CRED_FILES
        except (TypeError, OSError):
            return False

    def guard_text(self, *a, **kw):
        if touches_credentials(self):
            pytest.fail("must not read credential file")
        return orig_read_text(self, *a, **kw)

    def guard_bytes(self, *a, **kw):
        if touches_credentials(self):
            pytest.fail("must not read credential file bytes")
        return orig_read_bytes(self, *a, **kw)

    def guard_open(file, *a, **kw):
        if touches_credentials(file):
            pytest.fail("must not open credential file")
        return orig_open(file, *a, **kw)

    monkeypatch.setattr(Path, "read_text", guard_text)
    monkeypatch.setattr(Path, "read_bytes", guard_bytes)
    monkeypatch.setattr(builtins, "open", guard_open)
    monkeypatch.setattr(_shutil, "copy2", lambda *a, **kw: pytest.fail("must not copy credential file"))
    monkeypatch.setattr(_shutil, "move", lambda *a, **kw: pytest.fail("must not move credential file"))

    saved = _relink("personal", new)

    after = store.get("personal")
    assert saved["account"] == after["account"] == {
        "vendor": "claude", "label": "Personal", "config_dir": str(new), "credentials_ref": str(cred)}
    assert after["engine"]["env"] == {"CLAUDE_CONFIG_DIR": str(new)}
    assert after["auth"] == {"auth_file": str(cred)}
    assert "last_probe" not in after
    changed = {"account", "engine", "auth", "last_probe"}
    assert {k: v for k, v in after.items() if k not in changed} == {k: v for k, v in before.items() if k not in changed}
    assert {k: v for k, v in after["engine"].items() if k != "env"} == {k: v for k, v in before["engine"].items() if k != "env"}
    assert store.launch_env(after) == {"CLAUDE_CONFIG_DIR": str(new)}
    assert orig_read_text(cred, encoding="utf-8") == secret
    assert orig_read_text(old / "keep.txt", encoding="utf-8") == "keep" and old.is_dir()
    assert not roster.agent_path("personal").exists()


@pytest.mark.parametrize("vendor", store.ENV_NAMES)
def test_relink_keeps_the_cli_and_follows_its_native_credential_name(world, vendor):
    register(world, vendor, "work")
    new = world / "other-login"
    new.mkdir()
    doc = _relink("work", new)
    assert doc["account"]["vendor"] == vendor and doc["account"]["credentials_ref"] == str(new / store.CREDENTIAL_FILES[vendor])
    assert store.launch_env(doc) == {store.ENV_NAMES[vendor]: str(new)}


@pytest.mark.parametrize("bad", ["relative", "//remote/share/profile", "../escape", "C:/account\nsecret"])
def test_relink_refuses_unsafe_paths_before_looking_at_the_folder(world, bad, monkeypatch):
    import os
    register(world)
    before = store.path("personal").read_bytes()
    inside = os.path.normcase(os.path.realpath(world))
    touched = []

    def watch(original):
        def watching(self, *a, **kw):
            if not os.path.normcase(os.path.realpath(self)).startswith(inside):
                touched.append(str(self))          # 던지지 않고 적어 둔다 — pytest 자신의 보고도 이 메서드를 부른다
            return original(self, *a, **kw)
        return watching

    with monkeypatch.context() as watching:
        watching.setattr(Path, "exists", watch(Path.exists))
        watching.setattr(Path, "is_dir", watch(Path.is_dir))
        with pytest.raises(ValueError, match="absolute local"):
            _relink("personal", bad)
    assert touched == []                              # 테스트 루트 밖의 폴더는 들여다보지도 않았다
    assert store.path("personal").read_bytes() == before


def test_relink_rejections_leave_the_registration_untouched(world):
    register(world, "claude", "work")
    register(world, "claude", "personal")
    (world / "a-file").write_text("not a folder", encoding="utf-8")
    inside_isolated = isolation.cli_home_root() / "claude-account"
    inside_isolated.mkdir(parents=True)
    before = {i: store.path(i).read_bytes() for i in ("work", "personal")}
    ok = {"config_dir": str(world / "work"), "existing": True}
    cases = [
        ({"config_dir": str(world / "missing"), "existing": True}, "does not exist"),
        ({"config_dir": str(world / "a-file"), "existing": True}, "must be a folder"),
        ({"config_dir": str(world / "work"), "existing": True}, "already connected"),
        ({"config_dir": str(world / "personal"), "existing": True}, "already uses that folder"),
        ({"config_dir": str(inside_isolated), "existing": True}, "isolated homes"),
        ({"config_dir": 5, "existing": True}, "absolute local"),
        ({"config_dir": str(world / "work")}, "config_dir and existing"),
        ({**ok, "existing": False}, "existing must be true"),
        ({**ok, "existing": "true"}, "existing must be true"),
        ({**ok, "label": "Renamed"}, "config_dir and existing"),
        ([ok], "config_dir and existing"),
    ]
    for body, message in cases:
        with pytest.raises(ValueError, match=message):
            store.relink("personal", body)
    assert {i: store.path(i).read_bytes() for i in ("work", "personal")} == before
    assert not (world / "missing").exists()


def test_relink_refuses_registrations_that_have_no_local_account_file(world):
    elsewhere = world / "elsewhere"
    elsewhere.mkdir()
    tracked = roster.agent_path("claude").read_bytes()
    with pytest.raises(ValueError, match="Unknown account registration"):
        _relink("no-such-account", elsewhere)
    with pytest.raises(ValueError, match="Unknown account registration"):
        _relink("../outside", elsewhere)
    with pytest.raises(ValueError, match="CLI's own profile"):
        _relink("claude", elsewhere)
    assert roster.agent_path("claude").read_bytes() == tracked
    assert not (world / "config" / "agent-accounts" / "claude.json").exists()


def test_relink_cannot_verify_uniqueness_with_a_damaged_neighbour(world):
    register(world, "claude", "personal")
    signed_in = world / "signed-in"
    signed_in.mkdir()
    # 손상된 다른 등록의 제공자와 신원을 확인할 수 없다.
    atomic_io.write_json(store.path("broken"), {"id": "broken", "account": {"vendor": "claude", "label": "Broken"},
                                                "engine": ["not", "a", "mapping"]})
    assert store.get("broken") is not None
    with pytest.raises(store.AccountVerificationError):
        _relink("personal", signed_in)
    assert store.get("personal")["account"]["config_dir"] == str(world / "personal")


def test_only_relink_may_change_an_account_folder(world):
    from backend import repository_edit
    doc = register(world)
    elsewhere = world / "elsewhere"
    elsewhere.mkdir()
    moved = copy.deepcopy(doc)
    moved["account"] = {**doc["account"], "config_dir": str(elsewhere), "credentials_ref": str(elsewhere / ".credentials.json")}
    moved["engine"]["env"]["CLAUDE_CONFIG_DIR"] = str(elsewhere)
    with pytest.raises(ValueError, match="Register a new account"):
        roster.save_agent(moved, base_version=repository_edit.version_of(doc))
    assert store.get("personal")["account"]["config_dir"] == str(world / "personal")
    roster.save_agent(moved, base_version=repository_edit.version_of(doc), relink=True)
    assert store.get("personal")["account"]["config_dir"] == str(elsewhere)


def test_relink_moves_the_usage_row_and_drops_only_account_cache(world, monkeypatch):
    register(world)
    new = world / "signed-in"
    new.mkdir()
    (before_row,) = store.usage_rows()
    assert before_row["path"] == str(world / "personal")
    account_key = "acct:config:7:claude:agent-personal:source"
    monkeypatch.setattr(usage, "_cache", {account_key: (0, {"status": "auth_expired"}), "claude": (0, {"status": "ok"})})
    monkeypatch.setattr(usage, "_rate_limit_streaks", {account_key: 2, "claude": 1})
    monkeypatch.setattr(usage, "_rate_limit_pacing", {account_key: (0, 0), "claude": (0, 0)})
    generation = usage._account_generation
    _relink("personal", new)
    (after_row,) = store.usage_rows()
    assert after_row == {**before_row, "path": str(new)}          # 같은 계정 id · 이름표 — 폴더만 옮겨 갔다
    assert usage._account_generation == generation + 1
    assert set(usage._cache) == set(usage._rate_limit_streaks) == set(usage._rate_limit_pacing) == {"claude"}


def test_login_expired_account_recovers_after_relinking_to_a_signed_in_folder(world, monkeypatch):
    import urllib.error
    register(world, "claude", "personal")
    _sign_in(world / "personal", "expired-fixture")
    signed_in = _sign_in(world / "signed-in", "fresh-fixture")
    lookups = []

    def fetch(token):
        lookups.append(token)
        if token == "expired-fixture":
            raise urllib.error.HTTPError("https://example.invalid/usage", 401, "Unauthorized", {}, None)
        return {"five_hour": {"utilization": 12, "resets_at": None}}

    monkeypatch.setattr(usage, "_mock_sealed", lambda: False)
    monkeypatch.setattr(usage, "_identity_sources", lambda: {})
    monkeypatch.setattr(usage, "_row_identity", lambda row: (None, None))
    monkeypatch.setattr(usage, "_fetch_claude_usage", fetch)

    def card():
        return next(a for a in usage._accounts({}, refresh=False, cached_only=False) if a["id"] == "claude:agent-personal")

    expired = card()
    assert expired["status"] == "auth_expired" and expired["failure_kind"] == "stale-token" and not expired["windows"]
    assert card()["status"] == "auth_expired" and lookups == ["expired-fixture"]      # 두 번째 읽기는 캐시다
    _relink("personal", signed_in)
    healthy = card()                                    # refresh 없이도 — 캐시가 비워져 새 폴더를 바로 읽는다
    assert healthy["status"] == "ok" and healthy["windows"][0]["percent"] == 12
    assert lookups == ["expired-fixture", "fresh-fixture"]
    # 옛 폴더는 그대로 남는다 — 지우지도 고치지도 않는다
    assert json.loads((world / "personal" / ".credentials.json").read_text(encoding="utf-8"))["claudeAiOauth"]["accessToken"] == "expired-fixture"


def test_inflight_usage_cannot_repopulate_a_relinked_account(world, monkeypatch):
    register(world)
    old, new = world / "personal", world / "signed-in"
    new.mkdir()
    monkeypatch.setattr(usage, "_mock_sealed", lambda: False)
    monkeypatch.setattr(usage, "_identity_sources", lambda: {})
    monkeypatch.setattr(usage, "_row_identity", lambda row: (None, None))
    monkeypatch.setattr(usage, "_cache", {})
    monkeypatch.setattr(usage, "_rate_limit_streaks", {})
    monkeypatch.setattr(usage, "_rate_limit_pacing", {})
    started, finish = Event(), Event()
    calls = []

    def lookup(kind, path):
        calls.append(path)
        if path == str(old):
            started.set()
            assert finish.wait(timeout=10)
            return {"status": "auth_expired", "failure_kind": "stale-token", "windows": []}
        return {"status": "ok", "windows": [{"id": "session", "percent": 33}]}

    monkeypatch.setattr(usage, "_extra_account_value", lookup)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(usage._accounts, {}, refresh=False, cached_only=False)
        try:
            assert started.wait(timeout=10)
            _relink("personal", new)
        finally:
            finish.set()
        stale = next(row for row in pending.result(timeout=15) if not row["default"])
    assert stale["windows"] == [] and stale["status"] != "ok"
    assert usage._cache == {}                                    # 옛 폴더의 결과가 캐시에 남지 않았다
    current = next(row for row in usage._accounts({}, refresh=False, cached_only=False) if not row["default"])
    assert current["status"] == "ok" and current["windows"][0]["percent"] == 33
    assert calls == [str(old), str(new)]


@pytest.mark.human_api            # 실제 브라우저 세션 - 기본 Bearer 주입 대신 쿠키로 요청한다
@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_a_session_relinks_in_every_approval_mode_and_a_token_never_does(world, mode):
    """D483 - 이 문은 승인 정책과 무관하게 브라우저 세션만 연다. 실제 등록 계정으로 세션은 200 으로 폴더가 바뀌고, 같은 요청을 토큰으로 보내면 403 이며 매니페스트는 그대로다."""
    from backend import approval_policy
    from tests.conftest import TEST_API_TOKEN
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})
    (world / "work").mkdir()
    new = _sign_in(world / "signed-in")
    url, body = "/api/agent-catalog/accounts/work/config_dir", {"config_dir": str(new), "existing": True}
    with TestClient(create_app()) as client:
        assert client.post("/api/agent-catalog/claude/accounts", json={
            "id": "work", "label": "Work", "config_dir": str(world / "work")}).status_code == 200
        before = store.path("work").read_bytes()
        refused = client.put(url, json=body, headers={"Authorization": "Bearer " + TEST_API_TOKEN})
        assert refused.status_code == 403 and refused.json()["needs"] == "session", refused.text
        assert store.path("work").read_bytes() == before                      # 토큰 요청은 아무것도 바꾸지 못했다
        done = client.put(url, json=body)                                     # 세션 쿠키 요청
        assert done.status_code == 200, done.text
    assert store.get("work")["account"]["config_dir"] == str(new)


@pytest.mark.human_api            # 폴더를 바꾸는 문은 승인 정책과 무관하게 브라우저 세션만 연다(D483) - 토큰이 아니라 실제 세션으로 잰다
def test_api_relink_returns_the_catalog_and_reports_validation_errors(world):
    (world / "work").mkdir()
    new = _sign_in(world / "signed-in")
    with TestClient(create_app()) as client:
        assert client.post("/api/agent-catalog/claude/accounts", json={
            "id": "work", "label": "Work", "config_dir": str(world / "work")}).status_code == 200
        done = client.put("/api/agent-catalog/accounts/work/config_dir", json={"config_dir": str(new), "existing": True})
        assert done.status_code == 200, done.text
        rows = {a["id"]: a for r in done.json()["installed"] if r["id"] == "claude" for a in r["agents"]}
        assert rows["work"]["account"]["config_dir"] == str(new) and rows["work"]["relinkable"] is True
        assert rows["claude"]["relinkable"] is False                    # CLI 의 기본 프로필을 쓰는 등록은 바꿀 폴더가 없다
        assert client.get("/api/registry/roster").json()  # 로스터도 같은 문서를 읽는다
        for body, message in [({"config_dir": "relative", "existing": True}, "absolute local"),
                              ({"config_dir": str(new), "existing": True}, "already uses that folder"),
                              ({"config_dir": str(world / "missing"), "existing": True}, "does not exist"),
                              ({"config_dir": str(new)}, "existing: true")]:
            bad = client.put("/api/agent-catalog/accounts/work/config_dir", json=body)
            assert bad.status_code == 400 and message in bad.json()["detail"], bad.text
        gone = client.put("/api/agent-catalog/accounts/ghost/config_dir", json={"config_dir": str(new), "existing": True})
        assert gone.status_code == 400 and "Unknown account registration" in gone.json()["detail"]
        assert store.get("work")["account"]["config_dir"] == str(new)




# ── 로컬 표기의 경로가 원격으로 이어지는 경우(D483 리뷰 P2) ──────────────────────────────────────
# 입력 문자열이 `C:\...` 처럼 로컬이어도 길 위의 링크(junction · symlink)나 네트워크 드라이브가 원격 공유로 이어질 수 있다. 원격 서버에 닿는 것은 `exists` · `resolve`
# 같은 호출이므로, 판정은 링크를 따라가기 전에(드라이브 종류와 링크의 원본 대상 문자열만 읽어) 하고 해석된 경로에도 같은 경계를 건다. 원격 대상은 모의한다 - 실제 공유에 접속하지 않는다.
def _bs(text):
    """슬래시로 적은 경로를 Windows 표기로 - 겹친 백슬래시(`\\서버\공유`)를 소스에 직접 적지 않는다(도구가 줄이는 일이 있어 시험이 거짓 초록이 될 수 있다)."""
    return text.replace("/", chr(92))


REMOTE = _bs("//audit.invalid/share/profile")                  # \\audit.invalid\share\profile
EXTENDED_UNC = _bs("//?/UNC/audit.invalid/share/profile")      # readlink 가 주는 \\?\UNC\서버\공유
NT_UNC = _bs("/??/UNC/audit.invalid/share/profile")            # 커널 표기 \??\UNC\서버\공유


def _record_folder_access(monkeypatch, folder):
    """`folder` 를 따라가는 호출(`resolve` · `exists` · `is_dir`)을 적어 둔다 - 던지지 않는다(pytest 자신의 보고도 이 메서드를 부른다)."""
    seen = []
    for name in ("resolve", "exists", "is_dir"):
        original = getattr(Path, name)

        def watching(self, *a, _original=original, _name=name, **kw):
            if self == folder:
                seen.append(_name)
            return _original(self, *a, **kw)

        monkeypatch.setattr(Path, name, watching)
    return seen


def _fake_link(monkeypatch, folder, target):
    monkeypatch.setattr(store, "_link_target", lambda p: target if Path(p) == folder else None)


@pytest.mark.parametrize("how", ["register", "relink"])
def test_a_local_looking_path_that_resolves_to_a_network_share_is_refused(world, monkeypatch, how):
    register(world, "claude", "personal")
    folder = world / "linked"
    folder.mkdir()
    before = store.path("personal").read_bytes()
    real_resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, *a, **kw: Path(REMOTE) if self == folder else real_resolve(self, *a, **kw))
    with pytest.raises(ValueError, match="absolute local"):
        if how == "relink":
            _relink("personal", folder)
        else:
            store.register("claude", {"id": "claude-linked", "label": "Linked", "config_dir": str(folder), "existing": True})
    assert store.path("personal").read_bytes() == before and store.get("claude-linked") is None


@pytest.mark.parametrize("target", [EXTENDED_UNC, NT_UNC, REMOTE], ids=["extended-unc", "nt-unc", "plain-unc"])
@pytest.mark.parametrize("how", ["register", "relink"])
def test_a_link_to_a_network_share_is_refused_before_anything_follows_it(world, monkeypatch, how, target):
    register(world, "claude", "personal")
    folder = world / "linked"
    folder.mkdir()
    _fake_link(monkeypatch, folder, target)
    followed = _record_folder_access(monkeypatch, folder)
    with pytest.raises(ValueError, match="absolute local"):
        if how == "relink":
            _relink("personal", folder)
        else:
            store.register("claude", {"id": "claude-linked", "label": "Linked", "config_dir": str(folder), "existing": True})
    assert followed == []                     # 링크를 따라가는 호출(원격 서버에 닿을 수 있다)보다 먼저 거절했다


def test_a_link_in_a_parent_folder_counts_too(world, monkeypatch):
    register(world, "claude", "personal")
    parent = world / "profiles"
    folder = parent / "work"
    folder.mkdir(parents=True)
    _fake_link(monkeypatch, parent, _bs("//?/UNC/audit.invalid/share"))
    followed = _record_folder_access(monkeypatch, folder)
    with pytest.raises(ValueError, match="absolute local"):
        _relink("personal", folder)
    assert followed == []


def test_a_network_drive_is_refused_before_anything_follows_it(world, monkeypatch):
    register(world, "claude", "personal")
    folder = world / "on-a-mapped-drive"
    folder.mkdir()
    monkeypatch.setattr(store, "_drive_is_remote", lambda p: str(p).lower().startswith(str(folder).lower()[:2]))
    followed = _record_folder_access(monkeypatch, folder)
    with pytest.raises(ValueError, match="absolute local"):
        _relink("personal", folder)
    assert followed == []


@pytest.mark.parametrize("target, remote", [
    (_bs("//?/UNC/audit.invalid/share/x"), True), (_bs("/??/UNC/audit.invalid/share/x"), True), (_bs("//audit.invalid/share/x"), True),
    (_bs("//?/C:/somewhere/local"), False), (_bs("/??/C:/somewhere/local"), False), (_bs("../sibling"), False),
])
def test_link_targets_are_read_without_following_them(world, monkeypatch, target, remote):
    folder = world / "linked"
    folder.mkdir()
    _fake_link(monkeypatch, folder, target)
    monkeypatch.setattr(store, "_drive_is_remote", lambda p: False)
    assert store.leads_to_network(str(folder)) is remote


def test_a_link_loop_is_not_trusted(world, monkeypatch):
    folder = world / "loop"
    folder.mkdir()
    monkeypatch.setattr(store, "_link_target", lambda p: str(folder) if Path(p) == folder else None)
    assert store.leads_to_network(str(folder)) is True


# ── 루트에서 아래로 - 원격 링크의 부모 아래는 한 번도 건드리지 않는다(D483 2차 리뷰 P2) ────────────────────────
# `os.lstat(path)` 는 마지막 구성요소만 안 따라가고 **중간 디렉터리 링크는 따라간다.** 끝에서부터(자식 먼저) 재면 부모가 원격 공유로 가는 링크일 때 그 링크를 찾아 거절하기 전에
# 자식에 대한 `lstat` 이 이미 공유에 닿는다. 위의 시험들은 `_link_target` 을 바꿔 끼워서 이 접근이 보이지 않았다 - 여기서는 그 밑의 `os.lstat` · `os.readlink` 경계를 지켜본다.
class _FsSpy:
    """`store` 가 보는 `os` 를 대신해 `os.lstat` · `os.readlink` 호출을 순서대로 적는다.

    `links` 는 가짜 링크(경로 -> `readlink` 가 줄 원본 대상 문자열)이고 그 밖의 경로는 실제 파일시스템으로 넘긴다. OS 가 하는 대로, 부모 경로를 끝까지 따라가면 원격에 닿는 호출은
    `touched_remote` 에 적는다 - 실제라면 그 호출이 원격 서버에 접속한다(링크 **자신** 에 대한 `lstat` · `readlink` 는 따라가지 않으므로 닿지 않는다)."""

    def __init__(self, links):
        self.links = {Path(p): target for p, target in links.items()}
        self.calls, self.touched_remote = [], []

    def _resolves_to_remote(self, path, depth=0):
        if depth > 8:
            return False
        for candidate in (path, *path.parents):
            target = self.links.get(candidate)
            if target is not None and ("audit.invalid" in target or self._resolves_to_remote(Path(target), depth + 1)):
                return True
        return False

    def _note(self, kind, path):
        path = Path(path)
        self.calls.append((kind, path))
        if self._resolves_to_remote(path.parent):
            self.touched_remote.append((kind, path))
        return path

    def lstat(self, path):
        if self._note("lstat", path) in self.links:
            return types.SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_file_attributes=0)
        return os.lstat(path)

    def readlink(self, path):
        path = self._note("readlink", path)
        return self.links[path] if path in self.links else os.readlink(path)

    def __getattr__(self, name):                  # `os.name` · `os.path` 등은 실제 os 의 것
        return getattr(os, name)


def _spy_on_the_filesystem(monkeypatch, links):
    spy = _FsSpy(links)
    monkeypatch.setattr(store, "os", spy)
    monkeypatch.setattr(store, "_drive_is_remote", lambda p: False)
    return spy


@pytest.mark.parametrize("target", [EXTENDED_UNC, NT_UNC, REMOTE], ids=["extended-unc", "nt-unc", "plain-unc"])
@pytest.mark.parametrize("below", ["work", "a/b/work"], ids=["child", "grandchild"])
def test_nothing_below_a_remote_link_parent_is_touched_before_it_is_refused(world, monkeypatch, target, below):
    linked = world / "profiles" / "linked"
    submitted = linked / Path(below)
    spy = _spy_on_the_filesystem(monkeypatch, {linked: target})
    assert store.leads_to_network(str(submitted)) is True
    assert spy.touched_remote == []                                   # 원격 링크 아래의 경로에는 `lstat` 도 `readlink` 도 닿지 않았다
    assert all(path != submitted and linked not in path.parents for _, path in spy.calls)
    assert spy.calls[-2:] == [("lstat", linked), ("readlink", linked)]    # 링크를 만난 자리에서 멈췄다
    depths = [len(path.parts) for kind, path in spy.calls if kind == "lstat"]
    assert depths == sorted(depths)                                   # 루트에서 아래로 한 구성요소씩


def test_a_link_target_through_a_remote_link_is_refused_before_anything_below_it_is_touched(world, monkeypatch):
    linked = world / "profiles" / "linked"
    detour = world / "detour"
    submitted = detour / "work"
    # `detour` 는 로컬로 보이는 곳을 가리키지만 그 길의 부모(`linked`)가 원격 공유로 가는 링크다
    spy = _spy_on_the_filesystem(monkeypatch, {linked: REMOTE, detour: str(linked / "sub")})
    assert store.leads_to_network(str(submitted)) is True
    assert spy.touched_remote == []
    touched = {path for _, path in spy.calls}
    assert submitted not in touched and linked / "sub" not in touched
    assert ("readlink", linked) in spy.calls                           # 원격임은 링크 자신의 원본 대상 문자열에서 알았다


def test_a_local_link_is_followed_only_after_its_target_was_checked(world, monkeypatch):
    real = world / "real-profile"
    real.mkdir()
    link = world / "local-link"
    submitted = link / "work"
    spy = _spy_on_the_filesystem(monkeypatch, {link: str(real)})
    assert store.leads_to_network(str(submitted)) is False
    assert spy.touched_remote == []
    # 링크의 대상을 같은 규칙으로 확인한 **뒤에** 남은 하위 경로를 본다
    assert spy.calls.index(("readlink", link)) < spy.calls.index(("lstat", real)) < spy.calls.index(("lstat", submitted))


@pytest.mark.parametrize("how", ["register", "relink"])
def test_register_and_relink_refuse_a_remote_link_parent_before_looking_below_it(world, monkeypatch, how):
    register(world, "claude", "personal")
    linked = world / "profiles" / "linked"
    folder = linked / "work"
    before = store.path("personal").read_bytes()
    spy = _spy_on_the_filesystem(monkeypatch, {linked: _bs("//?/UNC/audit.invalid/share")})
    followed = _record_folder_access(monkeypatch, folder)
    with pytest.raises(ValueError, match="absolute local"):
        if how == "relink":
            _relink("personal", folder)
        else:
            store.register("claude", {"id": "claude-linked", "label": "Linked", "config_dir": str(folder), "existing": True})
    assert spy.touched_remote == [] and followed == []
    assert store.path("personal").read_bytes() == before and store.get("claude-linked") is None


# 저장된 옛 폴더는 등록 때만 `validate` 를 지났다. 그 뒤에 원격 공유로 가는 링크가 됐다면, 다시 이을 때 "이미 그 폴더를 쓰는가" 비교의 `resolve` 가 그 링크를 따라 서버에 닿는다.
# 바로 그런 등록을 고치려고 쓰는 문이므로, 옛 폴더가 원격으로 이어지면 따라가지 않고 "같은 폴더가 아니다" 로 보되 다시 잇기는 막지 않는다.
@pytest.mark.parametrize("became_a_link", ["the folder itself", "its parent"])
def test_relinking_away_from_a_folder_that_became_a_remote_link_never_follows_it(world, monkeypatch, became_a_link):
    old = world / "profiles" / "work"
    old.mkdir(parents=True)
    store.register("claude", {"id": "personal", "label": "Personal", "config_dir": str(old), "existing": True})     # 등록 때는 로컬이었다
    new = _sign_in(world / "signed-in")
    link = old if became_a_link == "the folder itself" else old.parent
    spy = _spy_on_the_filesystem(monkeypatch, {link: _bs("//?/UNC/audit.invalid/share")})
    followed = _record_folder_access(monkeypatch, old)
    saved = _relink("personal", new)
    assert followed == []                                          # 옛 폴더를 `resolve` 하지 않았다 - 원격 서버에 인증이 나가지 않는다
    assert spy.touched_remote == []                                # 원격 링크 아래의 경로에는 `lstat` 도 닿지 않았다
    assert saved["account"]["config_dir"] == str(new) == store.get("personal")["account"]["config_dir"]    # 그리고 그 등록은 이 문으로 고칠 수 있다


@pytest.mark.skipif(os.name != "nt", reason="directory junctions are a Windows feature")
def test_a_junction_to_a_local_folder_stays_accepted(world):
    import subprocess
    register(world, "claude", "personal")
    real, link = world / "real-profile", world / "junction-profile"
    real.mkdir()
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)], capture_output=True, text=True)
    if made.returncode != 0:
        pytest.skip("could not create a junction here")
    try:
        assert store.leads_to_network(str(link)) is False
        assert _relink("personal", link)["account"]["config_dir"] == str(link)
    finally:
        os.rmdir(link)                        # 링크만 지운다 - 대상 폴더는 건드리지 않는다


@pytest.mark.skipif(os.name != "nt", reason="directory junctions are a Windows feature")
def test_a_junction_in_a_parent_folder_to_a_local_folder_stays_accepted(world):
    """진짜 파일시스템에서도 부모가 로컬 junction 이면 루트에서 내려가며 받는다 - 위의 감시 시험은 가짜 링크라 이 길을 실제 `lstat` 로 한 번 더 본다."""
    import subprocess
    register(world, "claude", "personal")
    real_parent, link = world / "real-parent", world / "junction-parent"
    (real_parent / "work").mkdir(parents=True)
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real_parent)], capture_output=True, text=True)
    if made.returncode != 0:
        pytest.skip("could not create a junction here")
    try:
        through = link / "work"
        assert store.leads_to_network(str(through)) is False
        assert _relink("personal", through)["account"]["config_dir"] == str(through)
    finally:
        os.rmdir(link)                        # 링크만 지운다 - 대상 폴더는 건드리지 않는다


@pytest.mark.parametrize("vendor,module,cls,filename,harness_mode", [
    ("claude", "claude_cli", "ClaudeCLIAdapter", ".credentials.json", "isolated"), ("claude", "claude_cli", "ClaudeCLIAdapter", ".credentials.json", "inherit"),
    ("codex", "codex_cli", "CodexCLIAdapter", "auth.json", "isolated"), ("codex", "codex_cli", "CodexCLIAdapter", "auth.json", "inherit"),
])
async def test_a_missing_account_folder_stops_before_the_cli_starts(tmp_path, monkeypatch, vendor, module, cls, filename, harness_mode):
    """등록된 계정 폴더가 사라지면 격리 사본에 자격이 없다 — CLI 를 띄워 벤더의 막연한 로그인 오류를 받는 대신 까닭을 말한다."""
    import importlib

    adapter_module = importlib.import_module(f"backend.executor.adapters.{module}")

    async def no_cli(*args, **kwargs):
        raise AssertionError("the CLI must not start")

    monkeypatch.setattr(adapter_module, "run_cli", no_cli)
    gone = tmp_path / "gone"
    node = {"id": "n", "harness_mode": harness_mode, "_account": {"vendor": vendor, "label": "Work", "config_dir": str(gone), "credentials_ref": str(gone / filename)}}
    adapter = getattr(adapter_module, cls)({"id": vendor, "interface": "cli", "command": vendor})
    result = await adapter.call("hello", node, tmp_path)
    assert result.ok is False and result.error == store.MISSING_FOLDER


def _fake_jwt(claims: dict) -> str:
    """테스트 전용 가짜 서명 없는 JWT 조각 - 실제 토큰이 아니다."""
    import base64

    def b64(obj: dict) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    return f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64(claims)}.fake"


def _seed_vendor_identity(
    vendor: str,
    folder: Path,
    *,
    email: str | None = None,
    sub: str | None = None,
    expires_offset: int = 3600,
    access_expires_offset: int | None = None,
    include_access_token: bool = True,
    refresh_token: str | None = None,
) -> None:
    import time

    now = int(time.time())
    exp_sec = now + expires_offset
    acc_exp_sec = now + (expires_offset if access_expires_offset is None else access_expires_offset)
    folder.mkdir(parents=True, exist_ok=True)
    if vendor == "claude":
        acct = {}
        if email is not None:
            acct["emailAddress"] = email
        if sub is not None:
            acct["accountUuid"] = sub
        atomic_io.write_json(folder / ".claude.json", {"oauthAccount": acct})
        atomic_io.write_json(
            folder / ".credentials.json",
            {"claudeAiOauth": {"accessToken": "synthetic-access", "expiresAt": exp_sec * 1000}},
        )
    elif vendor == "codex":
        claims = {"exp": exp_sec}
        if email is not None:
            claims["email"] = email
        if sub is not None:
            claims["sub"] = sub
        tokens = {"id_token": _fake_jwt(claims)}
        if include_access_token:
            tokens["access_token"] = _fake_jwt({"exp": acc_exp_sec, "sub": sub or "codex-access"})
        atomic_io.write_json(folder / "auth.json", {"tokens": tokens})
    elif vendor == "kimi":
        claims = {"exp": exp_sec}
        if email is not None:
            claims["email"] = email
        if sub is not None:
            claims["sub"] = sub
        payload = {"access_token": _fake_jwt(claims), "expires_at": exp_sec}
        if refresh_token is not None:
            payload["refresh_token"] = refresh_token
        atomic_io.write_json(folder / "credentials" / "kimi-code.json", payload)


def _enable_claude_official_status(monkeypatch, *, default_folder: Path | None = None) -> None:
    """테스트에서 Claude · Codex 공식 상태 명령을 폴더의 모의 파일 기준으로 응답하게 한다."""
    from backend.accounts import identity

    def fake_status(vendor, exe, folder):
        if vendor == "claude":
            target = Path(folder) if folder is not None else default_folder
            profile = (target / ".claude.json") if target is not None else None
            if profile is None or not profile.is_file():
                return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
            doc = json.loads(profile.read_text(encoding="utf-8"))
            acct = doc.get("oauthAccount") if isinstance(doc, dict) else None
            email = acct.get("emailAddress") if isinstance(acct, dict) else None
            payload = {"loggedIn": True, "authMethod": "claude.ai"}
            if email:
                payload["email"] = email
            return ProcResult(returncode=0, stdout=json.dumps(payload), stderr="", duration=0.0)
        if vendor == "codex":
            target = Path(folder) if folder is not None else default_folder
            auth_file = (target / "auth.json") if target is not None else None
            if auth_file is None or not auth_file.is_file():
                return ProcResult(returncode=1, stdout="Not logged in\n", stderr="", duration=0.0)
            return ProcResult(returncode=0, stdout="Logged in using ChatGPT\n", stderr="", duration=0.0)
        raise OSError(f"unsupported vendor {vendor}")

    monkeypatch.setattr(identity, "_run_status", fake_status)
    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda name: f"/fake/{name}")
    identity.clear_cache()


@pytest.mark.parametrize("vendor", store.ADVERTISED)
def test_duplicate_identity_is_rejected_on_register_and_relink(world, monkeypatch, vendor):
    """같은 이메일(대소문자 무관)을 가진 기존 폴더 등록과 폴더 다시 잇기는 거절되고 기존 계정은 그대로 남는다."""
    if vendor in ("claude", "codex"):
        _enable_claude_official_status(monkeypatch)
    first = world / f"{vendor}-first"
    second = world / f"{vendor}-second"
    other = world / f"{vendor}-other"
    _seed_vendor_identity(vendor, first, email="Alice@Example.Test")
    _seed_vendor_identity(vendor, second, email="alice@example.test")
    _seed_vendor_identity(vendor, other, email="bob@example.test")

    store.register(vendor, {"id": f"{vendor}-one", "label": "One", "config_dir": str(first), "existing": True})
    before = store.path(f"{vendor}-one").read_bytes()

    with pytest.raises(store.DuplicateAccountError, match="already connected"):
        store.register(vendor, {"id": f"{vendor}-dup", "label": "Dup", "config_dir": str(second), "existing": True})
    assert store.path(f"{vendor}-dup") is None or not store.path(f"{vendor}-dup").exists()
    assert roster.get_agent(f"{vendor}-dup") is None
    assert store.path(f"{vendor}-one").read_bytes() == before

    # 다른 이메일은 정상 등록되고, 이미 연결된 계정 폴더로의 relink 는 거절된다
    store.register(vendor, {"id": f"{vendor}-two", "label": "Two", "config_dir": str(other), "existing": True})
    before_two = store.path(f"{vendor}-two").read_bytes()
    with pytest.raises(store.DuplicateAccountError, match="already connected"):
        store.relink(f"{vendor}-two", {"config_dir": str(second), "existing": True})
    assert store.path(f"{vendor}-two").read_bytes() == before_two


@pytest.mark.parametrize("vendor", store.ADVERTISED)
def test_duplicate_fallback_subject_identity_and_case_sensitivity(world, monkeypatch, vendor):
    """이메일과 제공자 불투명 식별자(accountUuid / sub)를 모두 유지·비교하며, 불투명 식별자는 대소문자를 구분한다."""
    if vendor in ("claude", "codex"):
        _enable_claude_official_status(monkeypatch)
    both = world / f"{vendor}-both"
    sub_only_same = world / f"{vendor}-sub-same"
    sub_only_diff_case = world / f"{vendor}-sub-diff-case"
    _seed_vendor_identity(vendor, both, email="alice@example.test", sub="AcctCase42")
    _seed_vendor_identity(vendor, sub_only_same, sub="AcctCase42")
    _seed_vendor_identity(vendor, sub_only_diff_case, sub="acctcase42")

    store.register(vendor, {"id": f"{vendor}-both", "label": "Both", "config_dir": str(both), "existing": True})

    # 이메일+식별자 등록 뒤 같은 식별자만 가진 슬롯(예: Kimi 토큰 회전 뒤)은 중복으로 차단된다
    with pytest.raises(store.DuplicateAccountError, match="already connected"):
        store.register(vendor, {"id": f"{vendor}-sub-dup", "label": "Dup", "config_dir": str(sub_only_same), "existing": True})
    assert roster.get_agent(f"{vendor}-sub-dup") is None

    # 대소문자가 다른 불투명 식별자는 서로 다른 계정으로 유지된다
    distinct = store.register(vendor, {"id": f"{vendor}-sub-other", "label": "Other", "config_dir": str(sub_only_diff_case), "existing": True})
    assert distinct["id"] == f"{vendor}-sub-other"


@pytest.mark.human_api
def test_same_folder_returns_409_already_connected_on_register_and_relink_signed_in_or_unsigned(world):
    """이미 연결된 계정과 정확히 같은 폴더를 등록 · 다시 잇기에 고르면 로그인 정보가 있든 없든 400 이 아니라 409 와 동일한 안내를 낸다."""
    first = world / "claude-same-folder"
    other = world / "claude-other-folder"
    empty_first = world / "claude-empty-registered"
    empty_other = world / "claude-empty-other"
    _seed_vendor_identity("claude", first, email="same@example.test")
    _seed_vendor_identity("claude", other, email="other@example.test")
    empty_first.mkdir()
    empty_other.mkdir()

    store.register("claude", {"id": "claude-first", "label": "First", "config_dir": str(first), "existing": True})
    store.register("claude", {"id": "claude-other", "label": "Other", "config_dir": str(other), "existing": True})
    store.register("claude", {"id": "claude-empty-1", "label": "Empty 1", "config_dir": str(empty_first), "existing": True})
    store.register("claude", {"id": "claude-empty-2", "label": "Empty 2", "config_dir": str(empty_other), "existing": True})

    with TestClient(create_app()) as client:
        for target_id, target_dir, relink_id in [
            ("claude-same-dup", first, "claude-other"),
            ("claude-empty-dup", empty_first, "claude-empty-2"),
        ]:
            resp = client.post("/api/agent-catalog/claude/accounts", json={
                "id": target_id, "label": f"Dup {target_id}", "config_dir": str(target_dir), "existing": True,
            })
            assert resp.status_code == 409
            assert resp.json()["detail"] == store.DUPLICATE_ACCOUNT_MSG

            relink_resp = client.put(
                f"/api/agent-catalog/accounts/{relink_id}/config_dir",
                json={"config_dir": str(target_dir), "existing": True},
            )
            assert relink_resp.status_code == 409
            assert relink_resp.json()["detail"] == store.DUPLICATE_ACCOUNT_MSG


def test_backend_enforces_duplicate_removal_for_pending_slot_and_preserves_established_accounts(world, monkeypatch):
    """백엔드가 UI 없이도 중복을 집행한다: 신규 대기 슬롯은 자동 제거하고, 기존 확정 계정은 삭제하지 않고 비활성화만 하며, 재활성화도 409 로 막는다."""
    from backend import agent_login, roster_api
    from backend.accounts import identity

    default_claude = world / "home" / ".claude"
    _seed_vendor_identity("claude", default_claude, email="owner@example.test")
    monkeypatch.setattr(usage, "_identity_sources", lambda: {"claude": default_claude / ".claude.json"})
    _enable_claude_official_status(monkeypatch, default_folder=default_claude)

    dup_dir = world / "claude-dup-folder"
    _seed_vendor_identity("claude", dup_dir, email="owner@example.test")

    with TestClient(create_app()) as client:
        resp = client.post("/api/agent-catalog/claude/accounts", json={
            "id": "claude-dup", "label": "Dup", "config_dir": str(dup_dir), "existing": True,
        })
        assert resp.status_code == 409
        assert resp.json()["detail"] == store.DUPLICATE_ACCOUNT_MSG
        assert roster.get_agent("claude-dup") is None

        # 1) 빈 새 폴더 슬롯(pending)이 로그인 종료 후 UI 호출 없이도 백엔드에서 자동 제거되고 status 가 duplicate_of 를 보고한다
        slot_dir = world / "claude-slot-2"
        slot_dir.mkdir()
        created = client.post("/api/agent-catalog/claude/accounts", json={
            "id": "claude-slot-2", "label": "Account 2", "config_dir": str(slot_dir),
        })
        assert created.status_code == 200
        assert store.is_pending_signin("claude-slot-2") is True
        _seed_vendor_identity("claude", slot_dir, email="owner@example.test")
        identity.clear_cache()
        agent_login._enforce_after_login("claude-slot-2", None)
        assert roster.get_agent("claude-slot-2") is None
        assert store.path("claude-slot-2").exists() is False
        # 백엔드가 이미 지운 뒤에도 UI 의 다음 fresh 상태 조회가 404 대신 duplicate_of 를 받는다
        after = client.get("/api/registry/roster/claude-slot-2/status?fresh=1")
        assert after.status_code == 200
        assert after.json()["duplicate_of"] == {"id": "claude", "name": "Claude"}
        assert after.json()["duplicate_removed"] is True

        # 2) 또 다른 pending 슬롯은 agent_status(fresh=True) 경로에서도 백엔드가 즉시 제거한다
        slot_dir_3 = world / "claude-slot-3"
        slot_dir_3.mkdir()
        assert client.post("/api/agent-catalog/claude/accounts", json={
            "id": "claude-slot-3", "label": "Account 3", "config_dir": str(slot_dir_3),
        }).status_code == 200
        _seed_vendor_identity("claude", slot_dir_3, email="owner@example.test")
        identity.clear_cache()
        st = roster_api.agent_status(roster.get_agent("claude-slot-3"), fresh=True)
        assert st["duplicate_of"] == {"id": "claude", "name": "Claude"}
        assert st["duplicate_removed"] is True
        assert roster.get_agent("claude-slot-3") is None

        # 3) 기존 확정 계정이 재인증으로 중복 이메일을 받으면 삭제되지 않고 비활성화만 되며 기존 계정은 유지된다
        est_dir = world / "claude-established"
        _seed_vendor_identity("claude", est_dir, email="second@example.test")
        monkeypatch.setattr(identity, "_run_status", lambda vendor, exe, folder: ProcResult(
            returncode=0,
            stdout=json.dumps({
                "loggedIn": True, "authMethod": "claude.ai",
                "email": "second@example.test" if folder is not None and Path(folder).resolve() == est_dir.resolve() else "owner@example.test",
            }) if vendor == "claude" else "",
            stderr="",
            duration=0.0,
        ))
        identity.clear_cache()
        assert client.post("/api/agent-catalog/claude/accounts", json={
            "id": "claude-est", "label": "Established", "config_dir": str(est_dir), "existing": True,
        }).status_code == 200
        assert store.is_pending_signin("claude-est") is False

        # 이제 확정 계정 claude-est 의 폴더가 owner@example.test 로 재인증됐다고 가정
        _seed_vendor_identity("claude", est_dir, email="owner@example.test")
        monkeypatch.setattr(identity, "_run_status", lambda vendor, exe, folder: ProcResult(
            returncode=0,
            stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"}) if vendor == "claude" else "",
            stderr="",
            duration=0.0,
        ))
        identity.clear_cache()
        st_est = roster_api.agent_status(roster.get_agent("claude-est"), fresh=True)
        assert st_est["duplicate_of"] == {"id": "claude", "name": "Claude"}
        assert st_est["duplicate_removed"] is False
        assert st_est["duplicate_disabled"] is True
        kept = roster.get_agent("claude-est")
        assert kept is not None and kept["enabled"] is False
        assert roster.get_agent("claude")["enabled"] is True

        # 중복 상태인 비활성 계정을 다시 켜려 해도 409 로 막는다
        reenable = client.put("/api/agent-catalog/accounts/claude-est/enabled", json={"enabled": True})
        assert reenable.status_code == 409
        assert reenable.json()["detail"] == store.DUPLICATE_ACCOUNT_MSG


def test_concurrent_pending_signins_never_delete_both_slots(world):
    """두 신규 대기 슬롯이 동시에 같은 계정으로 로그인해도 정확히 하나만 살아남고 둘 다 지워지지 않는다."""
    d1, d2 = world / "kimi-race-1", world / "kimi-race-2"
    d1.mkdir()
    d2.mkdir()
    store.register("kimi", {"id": "kimi-race-1", "label": "Race 1", "config_dir": str(d1)})
    store.register("kimi", {"id": "kimi-race-2", "label": "Race 2", "config_dir": str(d2)})
    _seed_vendor_identity("kimi", d1, email="carol@example.test", sub="KimiCarol99")
    _seed_vendor_identity("kimi", d2, email="carol@example.test", sub="KimiCarol99")

    barrier = Event()

    def worker(aid):
        barrier.wait(timeout=5)
        return store.enforce_unique_account(aid, fresh=True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(worker, "kimi-race-1")
        f2 = pool.submit(worker, "kimi-race-2")
        barrier.set()
        r1, r2 = f1.result(), f2.result()

    alive = [aid for aid in ("kimi-race-1", "kimi-race-2") if roster.get_agent(aid) is not None]
    assert len(alive) == 1
    assert roster.get_agent(alive[0])["enabled"] is True
    assert store.is_pending_signin(alive[0]) is False
    removed = [r for r in (r1, r2) if r and r.get("removed")]
    assert len(removed) == 1


def test_signed_out_account_is_ignored_but_unavailable_status_blocks_existing_folder(world, monkeypatch):
    """공식 상태가 loggedIn:false 이거나(명시적 로그아웃) 응답이 없을 때(unavailable) 자격 파일 없는 낡은 .claude.json 은 중복으로 막지 않는다."""
    from backend.accounts import identity

    old_dir = world / "claude-old"
    stale_dir = world / "claude-stale"
    new_dir = world / "claude-new"
    _seed_vendor_identity("claude", old_dir, email="owner@example.test")
    # stale_dir 에는 로그아웃 뒤 남은 .claude.json 만 있고 .credentials.json 은 없다
    stale_dir.mkdir(parents=True, exist_ok=True)
    atomic_io.write_json(stale_dir / ".claude.json", {"oauthAccount": {"emailAddress": "stale@example.test"}})
    _seed_vendor_identity("claude", new_dir, email="owner@example.test")

    store.register("claude", {"id": "claude-old", "label": "Old", "config_dir": str(old_dir), "existing": True})
    store.register("claude", {"id": "claude-stale", "label": "Stale", "config_dir": str(stale_dir), "existing": True})

    def fake_status(vendor, exe, folder):
        if folder is None or Path(folder).resolve() == old_dir.resolve():
            return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
        if Path(folder).resolve() == stale_dir.resolve():
            raise OSError("claude cli unavailable for stale")
        return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"}), stderr="", duration=0.0)

    monkeypatch.setattr(identity, "_run_status", fake_status)
    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda name: f"/fake/{name}")
    identity.clear_cache()

    # 활성 피어(stale_dir)의 공식 상태가 unavailable(미확정)이면 중복으로 오판하지 않고 고유성 미확인(AccountVerificationError)으로 거절한다
    with pytest.raises(store.AccountVerificationError):
        store.register("claude", {"id": "claude-new", "label": "New", "config_dir": str(new_dir), "existing": True})
    assert roster.get_agent("claude-new") is None

    # 미확정 피어를 끄면 명시적으로 로그아웃된 old_dir(loggedIn:false)의 낡은 .claude.json 은 새 계정 등록을 막지 않는다
    store.set_enabled("claude-stale", False)
    saved = store.register("claude", {"id": "claude-new", "label": "New", "config_dir": str(new_dir), "existing": True})
    assert saved["id"] == "claude-new"

    # 공식 상태 명령이 아예 실패(None)해도 자격 파일이 없는 stale_dir 는 같은 이메일의 새 계정을 막지 않는다
    def unavailable_status(*args, **kwargs):
        raise OSError("claude cli unavailable")

    monkeypatch.setattr(identity, "_run_status", unavailable_status)
    identity.clear_cache()
    fresh_stale_email_dir = world / "claude-fresh-stale-email"
    _seed_vendor_identity("claude", fresh_stale_email_dir, email="stale@example.test")
    with pytest.raises(store.AccountVerificationError):
        store.register("claude", {"id": "claude-fresh-stale", "label": "Fresh Stale", "config_dir": str(fresh_stale_email_dir), "existing": True})
    assert roster.get_agent("claude-fresh-stale") is None


@pytest.mark.parametrize("vendor,iso_prefix", [
    ("claude", "claude"),
    ("codex", "codex"),
    ("kimi", "kimi-code-home"),
])
def test_delete_account_cleans_only_nabla_managed_config_and_leaves_external_storage(world, vendor, iso_prefix):
    """계정 삭제는 Nabla 관리 파일과 격리 홈 사본만 지우고 외부 config_dir · 기본 CLI 홈 · junction 대상은 절대 건드리지 않는다."""
    import hashlib
    import subprocess

    default_home = world / "home" / store.DEFAULT_FOLDERS[vendor]
    default_home.mkdir(parents=True, exist_ok=True)
    default_sentinel = default_home / "user-owned-note.txt"
    default_sentinel.write_text("keep-default\n", encoding="utf-8")

    slot_dir = world / f"{vendor}-slot-config"
    _seed_vendor_identity(vendor, slot_dir, email="user@example.test")
    slot_sentinel = slot_dir / "user-config-note.txt"
    slot_sentinel.write_text("keep-slot\n", encoding="utf-8")

    aid = f"{vendor}-del"
    store.register(vendor, {"id": aid, "label": "Delete Me", "config_dir": str(slot_dir), "existing": True})
    agent_catalog.set_default(aid)
    assert storage.app_settings()["chat_defaults"]["agent"] == aid

    state_file = roster.state_path(aid)
    atomic_io.write_json(state_file, {"enabled": True})

    # Nabla 관리 격리 홈(.cli-home)에 이 슬롯의 격리 사본과 다른 슬롯의 사본을 만든다
    digest = hashlib.sha256(os.fsencode(str(slot_dir.resolve()))).hexdigest()[:16]
    iso_root = isolation.cli_home_path()
    iso_slot = iso_root / f"{iso_prefix}-account-{digest}-node1"
    iso_slot.mkdir(parents=True, exist_ok=True)
    (iso_slot / "settings.json").write_text("{}\n", encoding="utf-8")
    iso_other = iso_root / f"{iso_prefix}-account-0000000000000000-node1"
    iso_other.mkdir(parents=True, exist_ok=True)
    (iso_other / "settings.json").write_text("{}\n", encoding="utf-8")

    # Windows junction / symlink 생성이 실제로 성공했는지 검증하고, 대상 파일은 절대 지워지지 않아야 한다
    outside_target = world / f"{vendor}-outside-linked"
    outside_target.mkdir(parents=True, exist_ok=True)
    outside_sentinel = outside_target / "do-not-delete.txt"
    outside_sentinel.write_text("keep-outside\n", encoding="utf-8")
    link_inside = iso_slot / "linked-creds"
    if os.name == "nt":
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link_inside), str(outside_target)], capture_output=True, text=True)
        assert made.returncode == 0, made.stderr or made.stdout
    else:
        os.symlink(outside_target, link_inside)
    assert store._is_reparse_or_link(link_inside) is True

    with TestClient(create_app()) as client:
        resp = client.delete(f"/api/registry/roster/{aid}")
        assert resp.status_code == 200
        assert resp.json() == {"deleted": True, "id": aid}

    # Nabla 관리 자원은 모두 제거된다
    assert not store.path(aid).exists()
    assert not state_file.exists()
    assert roster.get_agent(aid) is None
    assert storage.app_settings()["chat_defaults"]["agent"] is None
    assert not iso_slot.exists()
    assert iso_other.exists()

    # 외부 저장소(기본 CLI 홈 · 계정의 config_dir · 링크 대상 폴더)는 그대로 보존된다
    assert default_sentinel.read_text(encoding="utf-8") == "keep-default\n"
    assert slot_sentinel.read_text(encoding="utf-8") == "keep-slot\n"
    assert outside_sentinel.read_text(encoding="utf-8") == "keep-outside\n"


def test_delete_account_reports_postcommit_cleanup_error_and_refuses_unclassified_reparse_point(world, monkeypatch):
    """커밋 뒤 unlink 실패는 부분 정리로 알리고, 미분류 reparse point 는 커밋 전 거절한다."""
    import hashlib

    slot_dir = world / "claude-fail-closed"
    _seed_vendor_identity("claude", slot_dir, email="failclosed@example.test")
    store.register("claude", {"id": "claude-fc", "label": "Fail Closed", "config_dir": str(slot_dir), "existing": True})

    digest = hashlib.sha256(os.fsencode(str(slot_dir.resolve()))).hexdigest()[:16]
    iso_slot = isolation.cli_home_path() / f"claude-account-{digest}-node1"
    iso_slot.mkdir(parents=True, exist_ok=True)
    locked = iso_slot / "locked.json"
    locked.write_text("{}\n", encoding="utf-8")

    # 1) 일반 파일 unlink 는 커밋 뒤에만 시도한다 - 실패해도 등록이 남았다고 답하지 않는다.
    orig_unlink = Path.unlink

    def deny_locked(self, *args, **kwargs):
        if self == locked:
            raise PermissionError("file in use")
        return orig_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", deny_locked)
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-fc")
        assert resp.status_code == 200
        assert resp.json() == {"deleted": True, "id": "claude-fc", "cleanup_pending": True}
        assert roster.get_agent("claude-fc") is None
        assert locked.exists()

    monkeypatch.setattr(Path, "unlink", orig_unlink)
    store.register("claude", {"id": "claude-fc", "label": "Fail Closed", "config_dir": str(slot_dir), "existing": True})

    # 2) readlink 가 실패하는 미분류 Windows reparse point 는 절대 내려가지 않고 fail-closed 로 거절한다
    reparse_dir = iso_slot / "mystery-reparse"
    reparse_dir.mkdir()
    inside_sentinel = reparse_dir / "must-stay.txt"
    inside_sentinel.write_text("untouched\n", encoding="utf-8")
    real_lstat = os.lstat
    real_readlink = os.readlink
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    monkeypatch.setattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", reparse_flag, raising=False)

    def fake_lstat(p, *args, **kwargs):
        info = real_lstat(p, *args, **kwargs)
        if Path(p) == reparse_dir:
            return types.SimpleNamespace(st_mode=info.st_mode, st_file_attributes=reparse_flag)
        return info

    def fail_readlink(p, *args, **kwargs):
        if Path(p) == reparse_dir:
            raise OSError("unclassified reparse tag")
        return real_readlink(p, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", fake_lstat)
    monkeypatch.setattr(os, "readlink", fail_readlink)
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-fc")
        assert resp.status_code == 409
        assert roster.get_agent("claude-fc") is not None
        assert inside_sentinel.read_text(encoding="utf-8") == "untouched\n"


def test_roster_save_agent_and_catalog_set_enabled_enforce_uniqueness_atomically(world, monkeypatch):
    """권위 있는 쓰기 경계(roster.save_agent · POST /api/registry/roster · agent_catalog.set_enabled)가 단일 트랜잭션 안에서 중복 활성화를 막는다."""
    from backend import repository_edit
    from backend.accounts import identity

    _enable_claude_official_status(monkeypatch)
    d1, d2, d3 = world / "codex-a1", world / "codex-a2", world / "codex-a3"
    _seed_vendor_identity("codex", d1, email="owner@example.test")
    _seed_vendor_identity("codex", d2, email="second@example.test")
    _seed_vendor_identity("codex", d3, email="third@example.test")

    store.register("codex", {"id": "codex-a1", "label": "A1", "config_dir": str(d1), "existing": True})
    store.register("codex", {"id": "codex-a2", "label": "A2", "config_dir": str(d2), "existing": True})
    store.register("codex", {"id": "codex-a3", "label": "A3", "config_dir": str(d3), "existing": True})

    # codex-a2 를 끈 뒤 폴더의 자격이 codex-a1 과 같은 이메일로 바뀌었다고 가정
    store.set_enabled("codex-a2", False)
    _seed_vendor_identity("codex", d2, email="owner@example.test")
    identity.clear_cache()

    # 1) 일반 roster.save_agent 및 POST /api/registry/roster 로도 중복 계정을 다시 켤 수 없다(409)
    disabled_doc = roster.get_agent("codex-a2")
    with pytest.raises(store.DuplicateAccountError, match="already connected"):
        roster.save_agent({**disabled_doc, "enabled": True}, base_version=repository_edit.version_of(disabled_doc))
    assert roster.get_agent("codex-a2")["enabled"] is False

    with TestClient(create_app()) as client:
        resp = client.post("/api/registry/roster", json={
            **disabled_doc, "enabled": True, "base_version": repository_edit.version_of(disabled_doc),
        })
        assert resp.status_code == 409
        assert resp.json()["detail"] == store.DUPLICATE_ACCOUNT_MSG
        assert roster.get_agent("codex-a2")["enabled"] is False

    # 2) agent_catalog.set_enabled 로 여러 계정을 한꺼번에 켤 때 하나라도 충돌하면 트랜잭션 안에서 전부 거절되고 부분 활성화되지 않는다
    store.set_enabled("codex-a1", False)
    store.set_enabled("codex-a3", False)
    with pytest.raises(store.DuplicateAccountError, match="already connected"):
        agent_catalog.set_enabled("codex", None, True)
    assert roster.get_agent("codex-a1")["enabled"] is False
    assert roster.get_agent("codex-a2")["enabled"] is False
    assert roster.get_agent("codex-a3")["enabled"] is False


def test_stale_status_evidence_never_deletes_pending_slot(world, monkeypatch):
    """등록 버전 · 설정 폴더가 바뀌었거나 디스크 자격이 바뀐 뒤 낡은 상태 증거가 도착해도 대기 슬롯을 삭제하지 않는다."""
    from backend import repository_edit
    from backend.accounts import identity

    _enable_claude_official_status(monkeypatch)
    existing_dir = world / "claude-existing-fresh"
    pending_dir = world / "claude-pending-fresh"
    relinked_dir = world / "claude-relinked-fresh"
    _seed_vendor_identity("claude", existing_dir, email="owner@example.test")
    pending_dir.mkdir()
    _seed_vendor_identity("claude", relinked_dir, email="relinked-unique@example.test")

    store.register("claude", {"id": "claude-keep", "label": "Keep", "config_dir": str(existing_dir), "existing": True})
    slot = store.register("claude", {"id": "claude-pend", "label": "Pend", "config_dir": str(pending_dir)})
    assert store.is_pending_signin("claude-pend") is True

    stale_version = repository_edit.version_of(slot)
    stale_config_dir = store.registration_config_dir(slot)
    stale_official = {"logged_in": True, "auth_method": "claude.ai", "email": "owner@example.test"}

    # 1) 버전이 바뀐 뒤 낡은 증거가 도착하면 아무 것도 지우지 않는다
    roster.save_agent({**slot, "name": "Claude · Renamed"}, base_version=stale_version)
    assert store.enforce_unique_account(
        "claude-pend",
        official=stale_official,
        email_hint="owner@example.test",
        fresh=True,
        expected_version=stale_version,
        expected_config_dir=stale_config_dir,
    )["unverified"] is True
    assert roster.get_agent("claude-pend") is not None

    # 2) 버전과 폴더가 같더라도 낡은 official(owner)이 현재 디스크 프로필(unique)과 어긋나면 모순 증거로 보류해 삭제하지 않으며,
    #    뒤이어 최신 상태로 다시 확인할 때 고유 계정으로 승격된다
    cur = roster.get_agent("claude-pend")
    _seed_vendor_identity("claude", pending_dir, email="unique@example.test")
    identity.clear_cache()
    outcome = store.enforce_unique_account(
        "claude-pend",
        official=stale_official,
        email_hint="owner@example.test",
        fresh=True,
        expected_version=repository_edit.version_of(cur),
        expected_config_dir=store.registration_config_dir(cur),
    )
    assert outcome == {"duplicate_of": None, "removed": False, "disabled": False, "unverified": True}
    assert roster.get_agent("claude-pend") is not None
    assert store.is_pending_signin("claude-pend") is True
    assert store.enforce_unique_account("claude-pend", fresh=True) is None
    assert store.is_pending_signin("claude-pend") is False

    # 3) 설정 폴더가 바뀐 뒤 이전 폴더 기준의 _enforce_after_login 이 와도 삭제하지 않는다
    pending_dir_2 = world / "claude-pending-2"
    pending_dir_2.mkdir()
    slot2 = store.register("claude", {"id": "claude-pend-2", "label": "Pend 2", "config_dir": str(pending_dir_2)})
    old_dir_fp = store.registration_config_dir(slot2)
    _seed_vendor_identity("claude", pending_dir_2, email="owner@example.test")
    identity.clear_cache()
    store.relink("claude-pend-2", {"config_dir": str(relinked_dir), "existing": True})
    assert store.enforce_unique_account("claude-pend-2", fresh=True, expected_config_dir=old_dir_fp)["unverified"] is True
    assert roster.get_agent("claude-pend-2") is not None


def test_established_duplicate_disabled_in_background_still_reports_duplicate_to_next_status_poll(world, monkeypatch):
    """백그라운드 로그인 종료 처리가 기존 확정 계정을 먼저 비활성화해도 다음 fresh 상태 조회가 duplicate_of 를 놓치지 않는다."""
    from backend import agent_login
    from backend.accounts import identity

    _enable_claude_official_status(monkeypatch)
    first_dir = world / "claude-bg-first"
    est_dir = world / "claude-bg-est"
    _seed_vendor_identity("claude", first_dir, email="owner@example.test")
    _seed_vendor_identity("claude", est_dir, email="second@example.test")

    store.register("claude", {"id": "claude-bg-1", "label": "First", "config_dir": str(first_dir), "existing": True})
    store.register("claude", {"id": "claude-bg-2", "label": "Established", "config_dir": str(est_dir), "existing": True})

    # 기존 확정 계정 claude-bg-2 가 재인증으로 owner@example.test 를 받았고, 프런트 폴링보다 백그라운드 정리가 먼저 실행됐다
    _seed_vendor_identity("claude", est_dir, email="owner@example.test")
    identity.clear_cache()

    agent_login._enforce_after_login(
        "claude-bg-2",
        None,
        expected_config_dir=store.normalize_expected_config_dir(str(est_dir)),
    )
    assert roster.get_agent("claude-bg-2")["enabled"] is False

    with TestClient(create_app()) as client:
        resp = client.get("/api/registry/roster/claude-bg-2/status?fresh=1")
        assert resp.status_code == 200
        body = resp.json()
        assert body["duplicate_of"] == {"id": "claude-bg-1", "name": "Claude · First"}
        assert body["duplicate_removed"] is False
        assert body["duplicate_disabled"] is True
        assert "duplicate_removal_failed" not in body


@pytest.mark.parametrize("registered_first", ["keeper", "duplicate"])
@pytest.mark.parametrize("check_keeper", [False, True])
@pytest.mark.parametrize("known_owner", [True, False])
def test_established_identity_owner_is_kept_regardless_of_registration_and_poll_order(world, monkeypatch, registered_first, check_keeper, known_owner):
    from backend import chat_engines
    from backend.accounts import identity

    _enable_claude_official_status(monkeypatch)
    keeper_dir = world / "keeper-profile"
    other_dir = world / "other-profile"
    _seed_vendor_identity("claude", keeper_dir, email="owner@example.test")
    _seed_vendor_identity("claude", other_dir, email="other@example.test")
    # id 정렬이나 등록 순서는 재인증으로 바뀐 신원의 원래 소유자를 결정하지 않는다.
    registrations = {
        "keeper": {"id": "z-keeper", "label": "Keeper", "config_dir": str(keeper_dir), "existing": True},
        "duplicate": {"id": "a-duplicate", "label": "Other", "config_dir": str(other_dir), "existing": True},
    }
    for who in (registered_first, "duplicate" if registered_first == "keeper" else "keeper"):
        store.register("claude", registrations[who])
    keeper_id, duplicate_id = "z-keeper", "a-duplicate"
    if not known_owner:
        # 기존 지문이 없던 레거시 등록도 앱 안의 재로그인 시도 순서로 구별한다.
        store.forget_verified_identity(keeper_id)
        store.forget_verified_identity(duplicate_id)
        store.note_login_attempt(roster.get_agent(duplicate_id))
    else:
        # 두 이전 메모리 자료가 모두 비어 있고 새 로그인 시도도 없는 재시작을 재현한다.
        monkeypatch.setattr(store, "_VERIFIED_IDENTITIES", {}, raising=False)
        monkeypatch.setattr(store, "_LOGIN_ATTEMPTS", {}, raising=False)
        assert "attempt" not in store._identity_state(roster.get_agent(duplicate_id))
        assert store._identity_state(roster.get_agent(keeper_id))["verified"]
    _seed_vendor_identity("claude", other_dir, email="owner@example.test")
    identity.clear_cache()
    # Chat의 읽기 전용 판정도 백그라운드 집행보다 앞서 원래 계정만 준비됐다고 한다.
    identity.status("claude", str(keeper_dir), fresh=True)
    identity.status("claude", str(other_dir), fresh=True)
    identity.status("claude", None, fresh=True)
    if known_owner:
        assert chat_engines.setup_refusal(roster.get_agent(keeper_id)) is None
    else:
        assert chat_engines.setup_refusal(roster.get_agent(keeper_id))["code"] == "account_unverified"
    assert chat_engines.setup_refusal(roster.get_agent(duplicate_id))["code"] == "duplicate_account"

    outcome = store.enforce_unique_account(keeper_id if check_keeper else duplicate_id, fresh=True)
    if check_keeper:
        assert outcome is None
    else:
        assert outcome["duplicate_of"]["id"] == keeper_id
        assert outcome["disabled"] is True
    assert roster.get_agent(keeper_id)["enabled"] is True
    assert roster.get_agent(duplicate_id)["enabled"] is False
    assert store.recent_duplicate_outcome(keeper_id) is None
    assert store.recent_duplicate_outcome(duplicate_id)["duplicate_of"]["id"] == keeper_id
    assert chat_engines.setup_refusal(roster.get_agent(keeper_id)) is None


@pytest.mark.parametrize("check_keeper", [False, True])
def test_restart_keeps_explicit_identity_owner_over_reauthenticated_default(world, monkeypatch, check_keeper):
    from backend import chat_engines
    from backend.accounts import identity

    default = world / "home" / ".claude"
    _seed_vendor_identity("claude", default, email="other@example.test")
    monkeypatch.setattr(usage, "_identity_sources", lambda: {"claude": default / ".claude.json"})
    _enable_claude_official_status(monkeypatch, default_folder=default)
    assert store.enforce_unique_account("claude", fresh=True) is None
    keeper_dir = world / "explicit-owner"
    _seed_vendor_identity("claude", keeper_dir, email="owner@example.test")
    keeper = store.register("claude", {"id": "explicit-owner", "label": "Owner", "config_dir": str(keeper_dir), "existing": True})
    # 지속 파일에는 계정 원문이 아닌 신원 지문만 있다.
    saved = store._read_identity_file(keeper["id"])
    assert saved["verified"] == store._identity_fingerprints(frozenset({("email", "owner@example.test")}))
    assert "attempt" not in saved
    # 재인증은 앱 바깥에서 이루어져 새 로그인 시도 기록도 없다.
    monkeypatch.setattr(store, "_VERIFIED_IDENTITIES", {}, raising=False)
    monkeypatch.setattr(store, "_LOGIN_ATTEMPTS", {}, raising=False)
    _seed_vendor_identity("claude", default, email="owner@example.test")
    identity.clear_cache()
    identity.status("claude", None, fresh=True)
    identity.status("claude", str(keeper_dir), fresh=True)
    assert chat_engines.setup_refusal(roster.get_agent(keeper["id"])) is None
    assert chat_engines.setup_refusal(roster.get_agent("claude"))["code"] == "duplicate_account"
    outcome = store.enforce_unique_account(keeper["id"] if check_keeper else "claude", fresh=True)
    if check_keeper:
        assert outcome is None
    else:
        assert outcome["duplicate_of"]["id"] == keeper["id"]
        assert outcome["disabled"] is True
    assert roster.get_agent(keeper["id"])["enabled"] is True
    assert roster.get_agent("claude")["enabled"] is False


def test_identity_fingerprints_are_keyed_stable_and_local(world, monkeypatch):
    import hashlib
    from backend import chat_engines

    _enable_claude_official_status(monkeypatch)
    folder = world / "keyed-profile"
    _seed_vendor_identity("claude", folder, email="owner@example.test")
    doc = store.register("claude", {"id": "keyed-owner", "label": "Owner", "config_dir": str(folder), "existing": True})
    keys = frozenset({("email", "owner@example.test")})
    record = store._read_identity_file_raw(doc["id"])
    assert record["schema"] == 2
    fingerprint = record["verified"][0]
    assert fingerprint != hashlib.sha256(json.dumps(next(iter(keys)), ensure_ascii=False).encode()).hexdigest()
    assert record["verified"] == store._identity_fingerprints(keys)
    key_path = store.directory() / ".identity" / ".key"
    assert key_path.is_file()
    if os.name == "nt":
        assert key_path.stat().st_size > 32  # Windows 사용자 범위 보호 파일이지 원문 키가 아니다.
    else:
        assert key_path.stat().st_size == 32
        assert stat.S_IMODE(key_path.stat().st_mode) & 0o077 == 0
    # 별개의 관리 뿌리는 같은 신원도 다른 지문을 갖는다. 키 원문은 읽거나 표시하지 않는다.
    with monkeypatch.context() as other_root:
        isolated = world / "second-install"
        other_root.setenv("NABLA_ROOT", str(isolated))
        store._identity_key(create=True)
        assert store._identity_fingerprints(keys)[0] != fingerprint
    assert store._identity_fingerprints(keys)[0] == fingerprint
    assert chat_engines.setup_refusal(roster.get_agent(doc["id"])) is None
    # 키를 잃으면 기존 지문을 새 키로 덮어 다른 슬롯을 소유자로 선택하지 않는다.
    atomic_io.unlink(key_path)
    assert store.enforce_unique_account(doc["id"], fresh=True)["unverified"] is True
    assert not key_path.exists()
    assert store._read_identity_file_raw(doc["id"]) == record
    outside = world / "outside-key-placeholder"
    atomic_io.write_text(outside, "preserve\n")
    try:
        key_path.symlink_to(outside)
    except OSError:
        return  # Windows 호스트의 링크 지원 여부와 무관하게 위 키 유실 시험은 수행한다.
    assert store.enforce_unique_account(doc["id"], fresh=True)["unverified"] is True
    assert key_path.is_symlink()
    assert outside.read_text(encoding="utf-8") == "preserve\n"


@pytest.mark.skipif(os.name != "nt", reason="Windows protects the key file with DPAPI")
def test_opening_the_identity_key_again_leaves_no_new_windows_types_behind():
    """ctypes 는 `POINTER` 를 만든 구조체 클래스를 끝까지 붙잡는다. 부를 때마다 새로 정의하면 켜 둔 서버의 메모리가 끝없이 는다."""
    import ctypes
    import gc

    sealed = store._windows_identity_key(b"k" * 32)
    assert sealed != b"k" * 32 and store._windows_identity_key(sealed, decrypt=True) == b"k" * 32
    gc.collect()
    before = len(ctypes.Structure.__subclasses__())
    for _ in range(20):
        assert store._windows_identity_key(sealed, decrypt=True) == b"k" * 32
        store._windows_identity_key(b"k" * 32)
    gc.collect()
    assert len(ctypes.Structure.__subclasses__()) == before


def test_one_request_opens_the_identity_key_once(world, monkeypatch):
    """계정 목록 하나가 지문을 열 번 넘게 짓는다 - 요청 안에서는 키를 한 번만 열고, 요청 밖에서는 늘 파일에서 연다."""
    from backend import read_scope

    store._identity_key(create=True)
    opened, real = [], store._identity_key
    monkeypatch.setattr(store, "_identity_key", lambda **kwargs: opened.append(1) or real(**kwargs))
    keys = frozenset({("email", "owner@example.test"), ("sub", "made-up")})
    with read_scope.scope():
        inside = store._identity_fingerprints(keys)
        assert store._identity_fingerprints(keys) == inside and len(opened) == 1
    assert store._identity_fingerprints(keys) == inside and len(opened) == 3
    atomic_io.unlink(store.directory() / ".identity" / ".key")
    with read_scope.scope(), pytest.raises(OSError):
        store._identity_fingerprints(keys)


def test_legacy_unkeyed_identity_is_reprotected_without_losing_ownership(world, monkeypatch):
    import hashlib
    from backend.accounts import identity

    _enable_claude_official_status(monkeypatch)
    default = world / "home" / ".claude"
    _seed_vendor_identity("claude", default, email="owner@example.test")
    monkeypatch.setattr(usage, "_identity_sources", lambda: {"claude": default / ".claude.json"})
    _enable_claude_official_status(monkeypatch, default_folder=default)
    doc = roster.get_agent("claude")
    digest = lambda val: hashlib.sha256(json.dumps(val, ensure_ascii=False).encode()).hexdigest()
    old = {"schema": 1, "scope": digest(store._claim_scope(doc)), "verified": [digest(("email", "owner@example.test"))], "claimed_at": 1}
    key_path = store.directory() / ".identity" / ".key"
    if key_path.exists():
        atomic_io.unlink(key_path)
    atomic_io.write_json(store._identity_state_path("claude", for_write=True), old)
    identity.clear_cache()
    assert store.enforce_unique_account("claude", fresh=True) is None
    saved = store._read_identity_file_raw("claude")
    assert saved["schema"] == 2 and saved["claimed_at"] == 1
    assert saved["verified"] != old["verified"]
    assert saved["verified"] == store._identity_fingerprints(frozenset({("email", "owner@example.test")}))


@pytest.mark.parametrize("resume_via", ["keeper", "inactive_status"])
def test_interrupted_identity_conversion_resumes_for_disabled_accounts(world, monkeypatch, resume_via):
    import hashlib
    from backend import roster_api
    from backend.accounts import identity

    default = world / "home" / ".claude"
    _seed_vendor_identity("claude", default, email="owner@example.test")
    monkeypatch.setattr(usage, "_identity_sources", lambda: {"claude": default / ".claude.json"})
    _enable_claude_official_status(monkeypatch, default_folder=default)
    inactive = roster.save_agent({**roster.get_agent("codex"), "enabled": False})
    digest = lambda val: hashlib.sha256(json.dumps(val, ensure_ascii=False).encode()).hexdigest()
    old = {"schema": 1, "scope": digest(store._claim_scope(inactive)),
           "verified": [digest(("email", "inactive@example.test"))], "claimed_at": 2}
    active_old = {"schema": 1, "scope": digest(store._claim_scope(roster.get_agent("claude"))),
                  "verified": [digest(("email", "owner@example.test"))], "claimed_at": 1}
    key_path = store.directory() / ".identity" / ".key"
    if key_path.exists():
        atomic_io.unlink(key_path)
    active_path = store._identity_state_path("claude", for_write=True)
    inactive_path = store._identity_state_path("codex", for_write=True)
    atomic_io.write_json(active_path, active_old)
    atomic_io.write_json(inactive_path, old)
    write_json = atomic_io.write_json
    failures = []

    def interrupted(path, row, *a, **kw):
        if path == inactive_path and row.get("schema") == 2:
            failures.append(True)
            raise atomic_io.FileBusy("legacy identity record locked")
        return write_json(path, row, *a, **kw)

    identity.clear_cache()
    with monkeypatch.context() as locked:
        locked.setattr(atomic_io, "write_json", interrupted)
        assert store.enforce_unique_account("claude", fresh=True)["unverified"] is True
        # 첫 파일은 이미 변환됐고 키가 있는 상태에서 둘째 파일 쓰기가 실패했다.
        assert key_path.is_file()
        confirmed = store._read_identity_file_raw("claude")
        assert confirmed["schema"] == 2 and confirmed["claimed_at"] == 1
        assert store._read_identity_file_raw("codex") == old
        assert store.enforce_unique_account("claude", fresh=True) is None
        assert len(failures) >= 2
        assert store._read_identity_file_raw("codex") == old

    # 키를 다시 만들거나 꺼진 계정에 로그인할 필요 없이 일반 확인으로 변환을 이어간다.
    if resume_via == "keeper":
        assert store.enforce_unique_account("claude", fresh=True) is None
    else:
        roster_api.agent_status(roster.get_agent("codex"), fresh=True)
    saved = store._read_identity_file_raw("codex")
    assert saved["schema"] == 2 and saved["claimed_at"] == 2
    assert saved["verified"] != old["verified"]
    assert saved["verified"] == store._identity_fingerprints(frozenset({("email", "inactive@example.test")}))
    assert store._read_identity_file_raw("claude") == confirmed
    assert roster.get_agent("codex")["enabled"] is False


def test_chat_waits_for_a_saved_identity_claim_and_pending_promotion_is_atomic(world, monkeypatch):
    from backend import chat_engines
    from backend.accounts import identity

    default = world / "home" / ".claude"
    _seed_vendor_identity("claude", default, email="default@example.test")
    monkeypatch.setattr(usage, "_identity_sources", lambda: {"claude": default / ".claude.json"})
    _enable_claude_official_status(monkeypatch, default_folder=default)
    identity.status("claude", None, fresh=True)
    doc = roster.get_agent("claude")
    assert not store._identity_state(doc)
    assert chat_engines.setup_refusal(doc)["code"] == "account_unverified"
    assert store.enforce_unique_account("claude", fresh=True) is None
    assert store._identity_state(doc)["verified"]
    assert chat_engines.setup_refusal(doc) is None

    pending = register(world, "claude", "identity-write-pending")
    aid = pending["id"]
    _seed_vendor_identity("claude", Path(pending["account"]["config_dir"]), email="distinct@example.test")
    identity.clear_cache()
    target = store._identity_state_path(aid, for_write=True)
    write_json = atomic_io.write_json

    def busy(path, *a, **kw):
        if path == target:
            raise atomic_io.FileBusy("identity state locked")
        return write_json(path, *a, **kw)

    with monkeypatch.context() as locked:
        locked.setattr(atomic_io, "write_json", busy)
        assert store.enforce_unique_account(aid, fresh=True)["unverified"] is True
        assert store.is_pending_signin(aid)
        assert chat_engines.setup_refusal(roster.get_agent(aid))["code"] == "account_unverified"
    assert store.enforce_unique_account(aid, fresh=True) is None
    assert not store.is_pending_signin(aid)
    assert store._identity_state(roster.get_agent(aid))["verified"]


def test_verified_identity_file_rolls_back_with_relink_and_is_cleared_on_delete(world, monkeypatch):
    _enable_claude_official_status(monkeypatch)
    original, replacement = world / "original-profile", world / "replacement-profile"
    _seed_vendor_identity("claude", original, email="original@example.test")
    _seed_vendor_identity("claude", replacement, email="replacement@example.test")
    doc = store.register("claude", {"id": "identity-owner", "label": "Owner", "config_dir": str(original), "existing": True})
    aid = doc["id"]
    before = store._read_identity_file(aid)
    manifest = store.path(aid)
    write_json = atomic_io.write_json

    def busy(path, *a, **kw):
        if path == manifest:
            raise atomic_io.FileBusy("manifest locked")
        return write_json(path, *a, **kw)

    with monkeypatch.context() as locked:
        locked.setattr(atomic_io, "write_json", busy)
        with pytest.raises(OSError):
            _relink(aid, replacement)
    assert store._read_identity_file(aid) == before
    assert roster.get_agent(aid)["account"]["config_dir"] == str(original)
    assert roster.delete_agent(aid) == {"deleted": True, "id": aid}
    assert store._identity_state_path(aid) is None
    assert original.is_dir() and replacement.is_dir()


def test_identity_cleanup_failure_is_postcommit_and_reused_id_does_not_inherit_claim(world, monkeypatch):
    _enable_claude_official_status(monkeypatch)
    original = world / "first-profile"
    _seed_vendor_identity("claude", original, email="original@example.test")
    aid = "reusable-identity"
    store.register("claude", {"id": aid, "label": "First", "config_dir": str(original), "existing": True})
    claim_path = store._identity_state_path(aid)
    unlink = atomic_io.unlink

    def busy(path, *a, **kw):
        if path == claim_path:
            raise atomic_io.FileBusy("identity state locked")
        return unlink(path, *a, **kw)

    with monkeypatch.context() as locked:
        locked.setattr(atomic_io, "unlink", busy)
        assert roster.delete_agent(aid) == {"deleted": True, "id": aid, "cleanup_pending": True}
    assert roster.get_agent(aid) is None
    assert claim_path.is_file()
    new_doc = register(world, "claude", aid)
    assert store._identity_state_path(aid) is None
    assert not store._identity_state(new_doc)
    assert store.is_pending_signin(aid)


def test_linked_identity_state_is_not_read_or_deleted(world, monkeypatch):
    from backend import chat_engines

    _enable_claude_official_status(monkeypatch)
    folder = world / "identity-link-profile"
    _seed_vendor_identity("claude", folder, email="owner@example.test")
    aid = "identity-link"
    doc = store.register("claude", {"id": aid, "label": "Link", "config_dir": str(folder), "existing": True})
    claim = store._identity_state_path(aid)
    outside = world / "outside-account-storage.json"
    atomic_io.write_text(outside, "preserve\n")
    atomic_io.unlink(claim)
    try:
        claim.symlink_to(outside)
    except OSError:
        pytest.skip("File symlinks are unavailable on this host")
    assert chat_engines.setup_refusal(doc)["code"] == "account_unverified"
    assert roster.delete_agent(aid) == {"deleted": True, "id": aid, "cleanup_pending": True}
    assert claim.is_symlink()
    assert outside.read_text(encoding="utf-8") == "preserve\n"


def test_restart_preserves_new_owner_when_a_former_owner_reauthenticates(world, monkeypatch):
    from backend import chat_engines
    from backend.accounts import identity

    _enable_claude_official_status(monkeypatch)
    first, second = world / "first-owner-profile", world / "second-owner-profile"
    _seed_vendor_identity("claude", first, email="owner@example.test")
    former = store.register("claude", {"id": "a-former", "label": "Former", "config_dir": str(first), "existing": True})
    # 옛 슬롯이 로그아웃된 뒤 다른 슬롯을 같은 신원으로 연결하는 것은 허용된다.
    atomic_io.unlink(first / ".claude.json")
    _seed_vendor_identity("claude", second, email="owner@example.test")
    keeper = store.register("claude", {"id": "z-current", "label": "Current", "config_dir": str(second), "existing": True})
    assert store._identity_state(keeper)["verified"]
    assert not store._identity_state(former).get("verified")
    _seed_vendor_identity("claude", first, email="owner@example.test")
    identity.clear_cache()
    identity.status("claude", None, fresh=True)
    identity.status("claude", str(first), fresh=True)
    identity.status("claude", str(second), fresh=True)
    assert chat_engines.setup_refusal(roster.get_agent(keeper["id"])) is None
    assert store.enforce_unique_account(keeper["id"], fresh=True) is None
    assert roster.get_agent(keeper["id"])["enabled"] is True
    assert roster.get_agent(former["id"])["enabled"] is False


@pytest.mark.parametrize("damage", ["malformed", "unreadable", "invalid_engine", "missing_engine_fields", "missing_engine", "unknown_provider"])
@pytest.mark.parametrize("location", ["account", "roster"])
def test_unreadable_peer_cannot_confirm_or_promote_an_account(world, monkeypatch, damage, location):
    from backend import chat_engines, roster_api
    from backend.accounts import identity

    _enable_claude_official_status(monkeypatch)
    existing = register(world, "claude", "other-peer")
    pending = register(world, "claude", "pending-peer-check")
    _seed_vendor_identity("claude", Path(pending["account"]["config_dir"]), email="incoming@example.test")
    identity.clear_cache()
    damaged = store.path(existing["id"]) if location == "account" else roster.agent_path("claude")
    if damage == "malformed":
        atomic_io.write_text(damaged, "{broken")
    elif damage in ("invalid_engine", "missing_engine_fields", "missing_engine", "unknown_provider"):
        raw = roster.get_agent(existing["id"] if location == "account" else "claude")
        if damage == "missing_engine":
            raw.pop("engine")
        elif damage == "unknown_provider":
            raw["engine"] = {"model_id": "unrecognized-model", "command": "unrecognized-cli"}
        else:
            raw["engine"] = [] if damage == "invalid_engine" else {"args": []}
        atomic_io.write_json(damaged, raw)
    else:
        read_text = Path.read_text

        def unreadable(path, *args, **kwargs):
            if path == damaged:
                raise PermissionError("registration locked")
            return read_text(path, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", unreadable)

    aid = pending["id"]
    assert store.enforce_unique_account(aid, fresh=True)["unverified"] is True
    assert store.is_pending_signin(aid)
    doc = roster.get_agent(aid)
    assert store.account_uniqueness(doc, cached_only=True) == (None, False)
    status = roster_api.agent_status(doc, fresh=True)
    assert status["uniqueness_verified"] is False
    assert status["logged_in"] is None
    assert chat_engines.setup_refusal(doc)["code"] == "account_unverified"
    folder = world / "new-existing"
    _seed_vendor_identity("claude", folder, email="distinct@example.test")
    with pytest.raises(store.AccountVerificationError):
        store.register("claude", {"id": "new-existing", "label": "New",
                                  "config_dir": str(folder), "existing": True})
    assert roster.get_agent("new-existing") is None


@pytest.mark.parametrize("restore_failed", [False, True])
@pytest.mark.parametrize("check_keeper", [False, True])
def test_failed_automatic_duplicate_removal_reports_retained_registration(world, monkeypatch, restore_failed, check_keeper):
    from backend.accounts import identity

    keeper_dir = world / "failure-keeper"
    _seed_vendor_identity("claude", keeper_dir, email="owner@example.test")
    _enable_claude_official_status(monkeypatch)
    keeper = store.register("claude", {"id": "failure-keeper", "label": "Keeper",
                                      "config_dir": str(keeper_dir), "existing": True})
    pending = register(world, "claude", "failure-pending")
    _seed_vendor_identity("claude", Path(pending["account"]["config_dir"]), email="owner@example.test")
    identity.clear_cache()

    if restore_failed:
        def fail_removal(*args, **kwargs):
            raise roster.AgentDeleteIncomplete("Some settings could not be restored.")

        monkeypatch.setattr(roster, "delete_agent", fail_removal)
    else:
        def fail_precommit(*args, **kwargs):
            raise OSError("managed storage unavailable")

        monkeypatch.setattr(store, "check_isolated_storage_cleanup", fail_precommit)

    aid = pending["id"]
    with TestClient(create_app()) as client:
        if check_keeper:
            store.enforce_unique_account(keeper["id"], fresh=True)
        else:
            response = client.get(f"/api/registry/roster/{aid}/status?fresh=1")
            assert response.status_code == 200
            assert response.json()["duplicate_removal_failed"] is True
        # 최초 응답뿐 아니라 후속 fresh 및 화면 상태 조회에도 실패 영수증이 남는다.
        for suffix in ("?fresh=1", ""):
            response = client.get(f"/api/registry/roster/{aid}/status{suffix}")
            assert response.status_code == 200
            body = response.json()
            assert body["duplicate_of"]["id"] == keeper["id"]
            assert body["duplicate_removed"] is False
            assert body["duplicate_disabled"] is True
            assert body["duplicate_removal_failed"] is True
            assert body.get("cleanup_pending", False) is restore_failed
            assert body["logged_in"] is False
    assert store.recent_duplicate_outcome(aid)["removal_failed"] is True
    assert roster.get_agent(aid)["enabled"] is False
    assert store.is_pending_signin(aid)
    assert roster.get_agent(keeper["id"])["enabled"] is True


def test_a_signed_out_check_still_answers_when_the_storage_lock_cannot_be_used(world, monkeypatch):
    """로그아웃된 계정의 상태를 물으면 남은 기록의 복구도 덤으로 해 본다. 저장소의 잠금 자리를 쓸 수 없어도 그 물음은 답하고, 이미 확정한 중복 안내도 그대로다
    (#895). 등록을 고치는 길은 같은 잠금에서 여전히 거절한다."""
    from backend import repository_edit
    from backend.accounts import identity

    keeper_dir = world / "lock-keeper"
    _seed_vendor_identity("claude", keeper_dir, email="owner@example.test")
    _enable_claude_official_status(monkeypatch)
    keeper = store.register("claude", {"id": "lock-keeper", "label": "Keeper", "config_dir": str(keeper_dir), "existing": True})
    pending, plain = register(world, "claude", "lock-pending"), register(world, "claude", "lock-plain")
    aid, folder = pending["id"], Path(pending["account"]["config_dir"])
    _seed_vendor_identity("claude", folder, email="owner@example.test")
    identity.clear_cache()

    def unavailable(*args, **kwargs):
        raise OSError("managed storage unavailable")

    def conflict():
        raise repository_edit.DocumentConflict("The Repository lock folder cannot contain links")

    def told(ident, suffix=""):
        response = client.get(f"/api/registry/roster/{ident}/status{suffix}")
        assert response.status_code == 200, response.text
        body = response.json()
        return {key: body.get(key) for key in ("logged_in", "duplicate_of", "duplicate_removed", "duplicate_disabled", "duplicate_removal_failed")}

    with TestClient(create_app()) as client:
        with monkeypatch.context() as busy:
            busy.setattr(store, "check_isolated_storage_cleanup", unavailable)
            confirmed = told(aid, "?fresh=1")
        assert confirmed["duplicate_of"]["id"] == keeper["id"] and confirmed["duplicate_removal_failed"] is True
        # 그 뒤 그 폴더에서 로그아웃했고, 저장소의 잠금 자리를 믿을 수 없게 되었다
        (folder / ".claude.json").unlink()
        identity.clear_cache()
        monkeypatch.setattr(repository_edit, "_lock_path", conflict)
        saved = store.path(aid).read_bytes()
        assert told(aid, "?fresh=1") == told(aid) == confirmed
        with store._RECENT_LOCK:
            store._RECENT_DUPLICATES.clear()                        # 최근 영수증이 만료돼도 남은 기록에서 같은 안내가 나온다
        assert told(aid, "?fresh=1") == confirmed
        assert told(plain["id"], "?fresh=1") == {**dict.fromkeys(confirmed), "logged_in": False}
        with pytest.raises(repository_edit.DocumentConflict):
            store.enforce_unique_account(aid, fresh=True)
        refused = client.delete(f"/api/registry/roster/{aid}")
        assert refused.status_code == 400 and refused.json()["detail"] == "The Repository lock folder cannot contain links"
        assert store.path(aid).read_bytes() == saved


@pytest.mark.parametrize("check_keeper", [False, True])
@pytest.mark.parametrize("disable_result,persist_failed,repair_via", [
    ("failed", False, "keeper"), ("committed_error", False, "keeper"),
    ("failed", True, "keeper"), ("committed_error", True, "keeper"),
    ("success", True, "keeper"), ("success", True, "rejected"),
    ("committed_error", True, "rejected"), ("committed_error", True, "outcome"),
    ("success", True, "recent"), ("success", True, "signedout_status"),
    ("success", True, "registration"),
])
def test_locked_duplicate_manifest_reports_removal_and_deactivation_results(world, monkeypatch, check_keeper, disable_result, persist_failed, repair_via):
    from backend import chat_engines, roster_api
    from backend.accounts import identity
    write_committed = disable_result != "failed"
    cleanup_pending = disable_result == "committed_error"

    keeper_dir = world / "locked-keeper"
    _seed_vendor_identity("claude", keeper_dir, email="owner@example.test")
    _enable_claude_official_status(monkeypatch)
    keeper = store.register("claude", {"id": "locked-keeper", "label": "Keeper",
                                      "config_dir": str(keeper_dir), "existing": True})
    pending = register(world, "claude", "locked-pending")
    aid = pending["id"]
    _seed_vendor_identity("claude", Path(pending["account"]["config_dir"]), email="owner@example.test")
    identity.clear_cache()
    manifest = store.path(aid)
    rejection_path = store._identity_state_path(aid, for_write=True)
    unlink, write_json = atomic_io.unlink, atomic_io.write_json
    attempts = []
    rejection_writes = []
    rejection_locked = persist_failed

    def locked_unlink(path, *args, **kwargs):
        if path == manifest:
            attempts.append("remove")
            # 확인 결정이 기록돼도 실제 제거 결과가 나오기 전에는 실패 안내를 만들지 않는다.
            assert store.recovered_duplicate_outcome(roster.get_agent(aid)) is None
            raise atomic_io.FileBusy("manifest locked")
        return unlink(path, *args, **kwargs)

    def locked_write(path, doc, *args, **kwargs):
        if path == rejection_path and doc.get("rejected"):
            rejection_writes.append(True)
            if rejection_locked and (repair_via != "outcome" or "outcome" in doc["rejected"]):
                raise atomic_io.FileBusy("identity decision locked")
        if path == manifest:
            attempts.append("disable")
            assert doc["enabled"] is False
            if write_committed:
                write_json(path, doc, *args, **kwargs)
            if disable_result == "success":
                return
            raise atomic_io.FileBusy("manifest replacement failed")
        return write_json(path, doc, *args, **kwargs)

    monkeypatch.setattr(atomic_io, "unlink", locked_unlink)
    monkeypatch.setattr(atomic_io, "write_json", locked_write)
    with TestClient(create_app()) as client:
        if check_keeper:
            store.enforce_unique_account(keeper["id"], fresh=True)
        else:
            response = client.get(f"/api/registry/roster/{aid}/status?fresh=1")
            assert response.status_code == 200
            assert response.json()["duplicate_removal_failed"] is True
            assert response.json().get("duplicate_disabled", False) is write_committed
        assert attempts == ["remove", "disable"]
        assert rejection_writes
        assert roster.get_agent(aid)["enabled"] is not write_committed
        assert store.is_pending_signin(aid)
        recent = store.recent_duplicate_outcome(aid)
        assert recent["removed"] is False
        assert recent["disabled"] is write_committed
        assert recent["removal_failed"] is True
        assert recent.get("cleanup_pending", False) is cleanup_pending
        assert chat_engines.setup_refusal(roster.get_agent(keeper["id"])) is None

        # 그 뒤 신원 조회가 불확실해져도 확인된 실패 영수증을 fresh/화면 상태에서 받는다.
        probe = store._probe_agent_identity
        monkeypatch.setattr(store, "_probe_agent_identity", lambda doc, *a, **kw:
                            (frozenset(), False) if doc["id"] == aid else probe(doc, *a, **kw))
        for suffix in ("?fresh=1", ""):
            response = client.get(f"/api/registry/roster/{aid}/status{suffix}")
            assert response.status_code == 200
            body = response.json()
            assert body["duplicate_of"]["id"] == keeper["id"]
            assert body["duplicate_removed"] is False
            assert body.get("duplicate_disabled", False) is write_committed
            assert body["duplicate_removal_failed"] is True
            assert body["logged_in"] is False
            assert body["readiness"]["reason"] == "Already connected"
        assert chat_engines.setup_refusal(roster.get_agent(aid))["code"] == "duplicate_account"
        assert chat_engines.setup_refusal(roster.get_agent(keeper["id"])) is None
        # 공유 위반으로 등록 파일 자체가 잠시 읽히지 않는 경우에도 영수증은 요청할 수 있다.
        get_agent = roster.get_agent
        with monkeypatch.context() as locked_read:
            locked_read.setattr(roster, "get_agent", lambda ident: None if ident == aid else get_agent(ident))
            response = client.get(f"/api/registry/roster/{aid}/status?fresh=1")
            assert response.status_code == 200
            assert response.json()["duplicate_removal_failed"] is True
            assert response.json().get("duplicate_disabled", False) is write_committed
        assert attempts == ["remove", "disable"]
        persisted = not persist_failed
        if persist_failed and repair_via == "recent":
            # 최근 영수증을 곧바로 돌려주는 길도 쓰기 복구를 건너뛰지 않는다.
            rejection_locked = False
            assert store.enforce_unique_account(aid, fresh=True)["removal_failed"] is True
            assert store._read_identity_file(aid)["rejected"]["outcome"]["removal_failed"] is True
            persisted = True
        # UI 영수증보다 차단 판정은 오래 살아야 한다. 재시작한 경우와 같이 영수증을 만료시킨다.
        import time
        with store._RECENT_LOCK:
            _, saved_receipt = store._RECENT_DUPLICATES[aid]
            store._RECENT_DUPLICATES[aid] = (time.monotonic() - store._RECENT_DUPLICATE_TTL - 1, saved_receipt)
        assert store.recent_duplicate_outcome(aid) is None
        if not persisted:
            on_disk = store._read_identity_file(aid).get("rejected")
            if repair_via == "outcome":
                assert on_disk and "outcome" not in on_disk
            else:
                assert not on_disk
        else:
            # 서버 재시작처럼 디스크 기록만 남겨 영수증 복구를 확인한다.
            with store._RECENT_LOCK:
                store._REJECTED_FALLBACK.clear()
        assert store._identity_state(roster.get_agent(aid)).get("rejected")
        assert chat_engines.setup_refusal(roster.get_agent(keeper["id"])) is None
        assert chat_engines.setup_refusal(roster.get_agent(aid))["code"] == "duplicate_account"
        assert store.enforce_unique_account(keeper["id"], fresh=True) is None
        assert store.enforce_unique_account(aid, fresh=True)["removal_failed"] is True
        for suffix in ("?fresh=1", ""):
            body = client.get(f"/api/registry/roster/{aid}/status{suffix}").json()
            assert body["duplicate_of"]["id"] == keeper["id"]
            assert body["duplicate_removal_failed"] is True
            assert body["duplicate_removed"] is False
            assert body.get("duplicate_disabled", False) is write_committed
            assert body.get("cleanup_pending", False) is cleanup_pending
        # 화면의 공식 로그인 캐시 자체가 없어도 저장된 결과가 복구된다.
        # 직전 화면 상태 요청이 띄운 백그라운드 갱신 스레드가 invalidate 뒤 캐시를 다시 채우지 않게 기다린다. 중복으로 꺼진 편의 것은 `_status_refresh` 에서 이미
        # 빠졌으므로(`invalidate_status_refresh`) 그 목록이 아니라 스레드를 본다.
        for refreshing in [t for t in threading.enumerate() if t.name.startswith("nabla-status:")]:
            refreshing.join(30.0)
        identity.invalidate("claude", pending["account"]["config_dir"])
        cold = roster_api.agent_status(roster.get_agent(aid), cached_only=True)
        assert cold["snapshot"]["auth"]["status"] == "unknown"
        assert cold["duplicate_of"]["id"] == keeper["id"]
        assert cold["duplicate_removal_failed"] is True
        assert cold.get("cleanup_pending", False) is cleanup_pending
        identity.status("claude", pending["account"]["config_dir"], fresh=True)
        assert attempts == ["remove", "disable"]
        if not persisted:
            # 상태 쓰기가 복구된 뒤에는 켜진 keeper, 꺼진 슬롯 자체 또는 로그아웃 상태의
            # 조회 중 어느 쪽에서도 확정된 제거 실패/정리 결과를 디스크에 남긴다.
            rejection_locked = False
            if repair_via == "keeper":
                assert store.enforce_unique_account(keeper["id"], fresh=True) is None
            elif repair_via in ("rejected", "outcome"):
                assert store.enforce_unique_account(aid, fresh=True)["removal_failed"] is True
            elif repair_via == "registration":
                # 별개 계정 등록의 fresh 대조도 꺼진 피어를 건너뛰기 전에 남은 쓰기를 복구한다.
                other = world / "repair-distinct"
                _seed_vendor_identity("claude", other, email="distinct@example.test")
                store.register("claude", {"id": "repair-distinct", "label": "Other",
                                          "config_dir": str(other), "existing": True})
            else:
                assert repair_via == "signedout_status"
                run_status = identity._run_status
                with monkeypatch.context() as signedout:
                    def status_without_login(vendor, exe, folder):
                        if folder is not None and Path(folder) == Path(pending["account"]["config_dir"]):
                            return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
                        return run_status(vendor, exe, folder)

                    signedout.setattr(identity, "_run_status", status_without_login)
                    identity.invalidate("claude", pending["account"]["config_dir"])
                    body = roster_api.agent_status(roster.get_agent(aid), fresh=True)
                    assert body["snapshot"]["auth"]["status"] == "unauthenticated"
                    assert body["duplicate_removal_failed"] is True
                identity.status("claude", pending["account"]["config_dir"], fresh=True)
            saved_outcome = store._read_identity_file(aid)["rejected"]["outcome"]
            assert saved_outcome == {"disabled": write_committed, "cleanup_pending": cleanup_pending, "removal_failed": True}
            with store._RECENT_LOCK:
                store._REJECTED_FALLBACK.clear()
            assert chat_engines.setup_refusal(roster.get_agent(keeper["id"])) is None
            recovered = store.recovered_duplicate_outcome(roster.get_agent(aid))
            assert recovered["removed"] is False and recovered["disabled"] is write_committed
            assert recovered["removal_failed"] is True
            assert recovered.get("cleanup_pending", False) is cleanup_pending
            for suffix in ("?fresh=1", ""):
                body = client.get(f"/api/registry/roster/{aid}/status{suffix}").json()
                assert body["duplicate_of"]["id"] == keeper["id"]
                assert body["duplicate_removal_failed"] is True
                assert body.get("duplicate_disabled", False) is write_committed
                assert body.get("cleanup_pending", False) is cleanup_pending
            assert attempts == ["remove", "disable"]
        if not write_committed:
            # 새 시도에는 옛 영수증을 보내지 않되 아직 확인되지 않은 슬롯의 차단은 유지한다.
            store.note_login_attempt(roster.get_agent(aid))
            store.clear_recent_duplicate(aid)
            assert store.recovered_duplicate_outcome(roster.get_agent(aid)) is None
            assert chat_engines.setup_refusal(roster.get_agent(aid))["code"] == "account_unverified"
            assert chat_engines.setup_refusal(roster.get_agent(keeper["id"])) is None
            # 원래 슬롯이 다른 신원으로 바뀌면 옛 중복 증거는 그 신원의 예외가 아니다.
            _seed_vendor_identity("claude", keeper_dir, email="changed@example.test")
            assert store.enforce_unique_account(keeper["id"], fresh=True)["unverified"] is True
            _seed_vendor_identity("claude", keeper_dir, email="owner@example.test")
            assert store.enforce_unique_account(keeper["id"], fresh=True) is None
            # 차단된 슬롯도 나중에 실제로 다른 신원으로 로그인하면 새 검증을 거쳐 복구된다.
            monkeypatch.setattr(store, "_probe_agent_identity", probe)
            _seed_vendor_identity("claude", Path(pending["account"]["config_dir"]), email="different@example.test")
            assert store.enforce_unique_account(aid, fresh=True) is None
            assert not store.is_pending_signin(aid)
            assert not store._identity_state(roster.get_agent(aid)).get("rejected")
            assert attempts == ["remove", "disable"]
    assert roster.get_agent(keeper["id"])["enabled"] is True


def test_invalid_or_expired_credentials_are_not_verified_when_official_status_is_unavailable(world, monkeypatch):
    """공식 상태가 없을 때 비어 있지 않기만 한 자격 파일 · 만료된 토큰 · 형식이 깨진 자격은 로그인 증거로 치지 않는다."""
    from backend.accounts import identity

    monkeypatch.setattr(identity, "_run_status", lambda *a, **kw: (_ for _ in ()).throw(OSError("unavailable")))
    identity.clear_cache()

    # 1) Claude: 공식 상태가 없으면 .credentials.json 이 비어 있지 않거나 낡은 .claude.json 이 있어도 막지 않는다
    for idx, creds_payload in enumerate([
        {"synthetic": True},
        {"claudeAiOauth": {"expiresAt": 9999999999000}},
        {"claudeAiOauth": {"accessToken": "tok-no-exp"}},
        {"claudeAiOauth": {"accessToken": "tok-expired", "expiresAt": 1000000000000}},
    ]):
        bad_dir = world / f"claude-bad-cred-{idx}"
        bad_dir.mkdir(parents=True)
        atomic_io.write_json(bad_dir / ".claude.json", {"oauthAccount": {"emailAddress": f"stale{idx}@example.test"}})
        atomic_io.write_json(bad_dir / ".credentials.json", creds_payload)
        with pytest.raises(store.AccountVerificationError):
            store.register("claude", {"id": f"claude-bad-{idx}", "label": f"Bad {idx}", "config_dir": str(bad_dir), "existing": True})

        good_dir = world / f"claude-good-cred-{idx}"
        _seed_vendor_identity("claude", good_dir, email=f"stale{idx}@example.test")
        with pytest.raises(store.AccountVerificationError):
            store.register("claude", {"id": f"claude-good-{idx}", "label": f"Good {idx}", "config_dir": str(good_dir), "existing": True})

    # 2) Codex: 공식 상태가 없으면 만료 여부와 무관하게 미검증 JWT 클레임(미래 만료 포함)만으로는 막지 않는다
    codex_cases = [
        ("exp-id", {"expires_offset": -600, "access_expires_offset": 3600, "include_access_token": True}),
        ("no-acc", {"expires_offset": 3600, "include_access_token": False}),
        ("exp-acc", {"expires_offset": 3600, "access_expires_offset": -600, "include_access_token": True}),
        ("unverified-future-jwt", {"expires_offset": 3600, "access_expires_offset": 3600, "include_access_token": True}),
    ]
    for tag, opts in codex_cases:
        c_bad = world / f"codex-bad-{tag}"
        _seed_vendor_identity("codex", c_bad, email=f"codex-{tag}@example.test", **opts)
        with pytest.raises(store.AccountVerificationError):
            store.register("codex", {"id": f"codex-old-{tag}", "label": f"Old {tag}", "config_dir": str(c_bad), "existing": True})
        c_good = world / f"codex-good-{tag}"
        _seed_vendor_identity("codex", c_good, email=f"codex-{tag}@example.test", expires_offset=3600)
        with pytest.raises(store.AccountVerificationError):
            store.register("codex", {"id": f"codex-new-{tag}", "label": f"New {tag}", "config_dir": str(c_good), "existing": True})


@pytest.mark.parametrize("expiry_source", ["file", "jwt", "both"])
@pytest.mark.parametrize("refresh_present", [False, True])
def test_expired_kimi_peer_keeps_uniqueness_unverified_until_identity_is_resolved(world, expiry_source, refresh_present):
    import time

    email = "kimi-expired@example.test"
    keeper_folder = world / "kimi-expired"
    _seed_vendor_identity("kimi", keeper_folder, email=email)
    keeper = store.register("kimi", {"id": "kimi-expired", "label": "Existing", "config_dir": str(keeper_folder), "existing": True})
    creds = keeper_folder / "credentials" / "kimi-code.json"
    now = int(time.time())
    claims = {"email": email, "exp": now - 600 if expiry_source in ("jwt", "both") else now + 600}
    payload = {"access_token": _fake_jwt(claims), "expires_at": now - 600 if expiry_source in ("file", "both") else now + 600}
    if refresh_present:
        payload["refresh_token"] = "synthetic-fixture-only"
    atomic_io.write_json(creds, payload)
    assert store._probe_agent_identity(keeper, fresh=True) == (frozenset(), False)

    # 기존 로그인은 만료만으로 로그아웃이 아니다. 새 기존 폴더도, 대기 슬롯도 이 상태에서 승격할 수 없다.
    candidate_folder = world / "kimi-candidate"
    _seed_vendor_identity("kimi", candidate_folder, email=email)
    candidate = {"id": "kimi-candidate", "label": "Candidate", "config_dir": str(candidate_folder), "existing": True}
    with pytest.raises(store.AccountVerificationError):
        store.register("kimi", candidate)
    assert roster.get_agent(candidate["id"]) is None

    pending = register(world, "kimi", "kimi-pending-expired")
    _seed_vendor_identity("kimi", Path(pending["account"]["config_dir"]), email=email)
    assert store.enforce_unique_account(pending["id"], fresh=True)["unverified"] is True
    assert store.is_pending_signin(pending["id"])
    assert store.account_uniqueness(pending, cached_only=True)[1] is False

    # CLI/사용량의 갱신으로 신원이 다시 확인되면 실제 중복을 차단한다.
    _seed_vendor_identity("kimi", keeper_folder, email=email)
    with pytest.raises(store.DuplicateAccountError):
        store.register("kimi", candidate)
    assert store.enforce_unique_account(pending["id"], fresh=True)["removed"] is True
    assert roster.get_agent(keeper["id"]) is not None
    assert roster.get_agent(pending["id"]) is None

    # 실제 로그아웃으로 자격이 없어진 경우에는 그 등록이 후보를 막지 않는다.
    atomic_io.write_json(creds, {})
    assert store.register("kimi", candidate)["id"] == candidate["id"]


def test_kimi_missing_access_with_refresh_evidence_is_not_conclusively_signed_out(world):
    folder = world / "kimi-refresh-only"
    atomic_io.write_json(folder / "credentials" / "kimi-code.json", {"refresh_token": "synthetic-fixture-only"})
    with pytest.raises(store.AccountVerificationError):
        store.register("kimi", {"id": "kimi-refresh-only", "label": "Refresh", "config_dir": str(folder), "existing": True})
    assert roster.get_agent("kimi-refresh-only") is None


def test_destructive_enforcement_revalidates_both_accounts_before_removal(world, monkeypatch):
    """파괴적 대기 슬롯 삭제 직전에 양쪽 계정의 신원 캐시를 모두 비우고 최신 상태를 재검증한다."""
    from backend import repository_edit
    from backend.accounts import identity

    # 1) self_pending 분기: 유지될 기존 계정이 캐시에서는 같은 이메일이었으나 실제 상태는 로그아웃됐으면 대기 슬롯을 지우지 않고 승격한다
    keep_dir = world / "claude-reval-keep"
    pend_dir = world / "claude-reval-pend"
    _seed_vendor_identity("claude", keep_dir, email="owner@example.test")
    pend_dir.mkdir()

    state = {"keep_logged_in": True, "keep_email": "owner@example.test", "pend_email": "owner@example.test"}

    def fake_status(vendor, exe, folder):
        if vendor != "claude" or folder is None:
            return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
        resolved = Path(folder).resolve()
        if resolved == keep_dir.resolve():
            if not state["keep_logged_in"]:
                return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": state["keep_email"]}), stderr="", duration=0.0)
        if resolved == pend_dir.resolve() and (pend_dir / ".claude.json").is_file():
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": state["pend_email"]}), stderr="", duration=0.0)
        return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)

    monkeypatch.setattr(identity, "_run_status", fake_status)
    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda name: f"/fake/{name}")
    identity.clear_cache()

    store.register("claude", {"id": "claude-reval-keep", "label": "Keep", "config_dir": str(keep_dir), "existing": True})
    # 기존 계정의 공식 상태를 캐시에 올려 둔다
    assert identity.status("claude", str(keep_dir), fresh=True)["logged_in"] is True
    pend_doc = store.register("claude", {"id": "claude-reval-pend", "label": "Pend", "config_dir": str(pend_dir)})
    _seed_vendor_identity("claude", pend_dir, email="owner@example.test")

    # 기존 계정이 파일 스탬프 변화 없이(예: OS 키체인에서) 로그아웃됐다고 가정 -> 캐시에는 아직 owner@example.test 가 남아 있다
    state["keep_logged_in"] = False
    outcome = store.enforce_unique_account(
        "claude-reval-pend",
        official={"logged_in": True, "auth_method": "claude.ai", "email": "owner@example.test"},
        email_hint="owner@example.test",
        fresh=True,
        expected_version=repository_edit.version_of(pend_doc),
        expected_config_dir=store.registration_config_dir(pend_doc),
    )
    assert outcome is None
    assert roster.get_agent("claude-reval-pend") is not None
    assert store.is_pending_signin("claude-reval-pend") is False

    # 2) dup_pending 분기: 확정 계정이 낡은 official 증거로 enforce 를 불러도 확정 계정 자신을 재검증해 실제 신원이 다르면 대기 슬롯을 지우지 않는다
    pend2_dir = world / "claude-reval-pend-2"
    pend2_dir.mkdir()
    state["keep_logged_in"] = True
    state["keep_email"] = "second@example.test"
    _seed_vendor_identity("claude", keep_dir, email="second@example.test")
    identity.clear_cache()
    store.register("claude", {"id": "claude-reval-pend-2", "label": "Pend 2", "config_dir": str(pend2_dir)})
    _seed_vendor_identity("claude", pend2_dir, email="owner@example.test")

    def fake_status_2(vendor, exe, folder):
        if vendor != "claude" or folder is None:
            return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
        resolved = Path(folder).resolve()
        if resolved == keep_dir.resolve():
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "second@example.test"}), stderr="", duration=0.0)
        if resolved == pend2_dir.resolve():
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"}), stderr="", duration=0.0)
        return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)

    monkeypatch.setattr(identity, "_run_status", fake_status_2)
    identity.clear_cache()
    keep_doc = roster.get_agent("claude-reval-keep")
    # 호출자가 낡은 official(owner@example.test)을 넘겨도 dup_pending 삭제 전 keep_doc 을 재검증해 second@example.test 임을 확인하고 삭제하지 않는다
    assert store.enforce_unique_account(
        "claude-reval-keep",
        official={"logged_in": True, "auth_method": "claude.ai", "email": "owner@example.test"},
        email_hint="owner@example.test",
        fresh=True,
        expected_version=repository_edit.version_of(keep_doc),
        expected_config_dir=store.registration_config_dir(keep_doc),
    ) == {"duplicate_of": None, "removed": False, "disabled": False, "unverified": True}
    assert roster.get_agent("claude-reval-pend-2") is not None


def test_legacy_and_default_folder_uniqueness_enforced_at_save_agent_boundary(world):
    """account 메타가 없는 레거시 engine.env 등록과 기본 폴더 등록도 로그인 정보 없이 roster.save_agent · POST /api/registry/roster 에서 폴더 중복(409)으로 차단된다."""
    from backend import repository_edit

    empty_dir = world / "claude-legacy-empty"
    empty_dir.mkdir()
    store.register("claude", {"id": "claude-acct-1", "label": "Acct 1", "config_dir": str(empty_dir), "existing": True})

    base_claude = roster.get_agent("claude")
    assert base_claude is not None

    # 1) engine.env 만 가진 레거시 등록이 이미 등록된 빈 폴더를 가리키면 save_agent 와 POST /api/registry/roster 모두 409 로 차단한다
    legacy_env_doc = {
        **base_claude,
        "id": "claude-legacy-env",
        "name": "Claude Legacy Env",
        "source": "user",
        "enabled": True,
        "engine": {**base_claude["engine"], "env": {"CLAUDE_CONFIG_DIR": str(empty_dir)}},
    }
    legacy_env_doc.pop("account", None)
    with pytest.raises(store.DuplicateAccountError, match="already connected"):
        roster.save_agent(legacy_env_doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)
    assert roster.get_agent("claude-legacy-env") is None

    with TestClient(create_app()) as client:
        resp = client.post("/api/registry/roster", json=legacy_env_doc)
        assert resp.status_code == 409
        assert resp.json()["detail"] == store.DUPLICATE_ACCOUNT_MSG

        # 2) 레거시 engine.env 등록이 기본 폴더(~/.claude)를 가리키면 기존 기본 등록 claude 와 같은 폴더이므로 409 로 차단한다
        legacy_default_env_doc = {
            **base_claude,
            "id": "claude-legacy-default-env",
            "name": "Claude Legacy Default Env",
            "source": "user",
            "enabled": True,
            "engine": {**base_claude["engine"], "env": {"CLAUDE_CONFIG_DIR": str(store.default_folder("claude"))}},
        }
        legacy_default_env_doc.pop("account", None)
        resp2 = client.post("/api/registry/roster", json=legacy_default_env_doc)
        assert resp2.status_code == 409
        assert resp2.json()["detail"] == store.DUPLICATE_ACCOUNT_MSG

        # 3) 두 암묵적 기본 폴더 기반 등록(둘 다 account · engine.env 없음)도 로그인 정보 없이 같은 기본 폴더이므로 차단한다
        implicit_default_doc = {
            **base_claude,
            "id": "claude-implicit-default-2",
            "name": "Claude Implicit Default 2",
            "source": "user",
            "enabled": True,
            "provenance": {"source": "harness-catalog", "made_as": roster.BASE},
            "engine": {k: v for k, v in base_claude["engine"].items() if k != "env"},
        }
        implicit_default_doc.pop("account", None)
        with pytest.raises(store.DuplicateAccountError, match="already connected"):
            roster.save_agent(implicit_default_doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)
        assert roster.get_agent("claude-implicit-default-2") is None

        # 3b) 기존 등록이 비활성(enabled: false)이어도 같은 폴더를 쓰는 암묵적 기반 등록과 레거시 engine.env 등록 모두 409 로 차단한다
        store.set_enabled("claude", False)
        with pytest.raises(store.DuplicateAccountError, match="already connected"):
            roster.save_agent(implicit_default_doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)
        store.set_enabled("claude-acct-1", False)
        resp_disabled_env = client.post("/api/registry/roster", json=legacy_env_doc)
        assert resp_disabled_env.status_code == 409
        assert resp_disabled_env.json()["detail"] == store.DUPLICATE_ACCOUNT_MSG

        # 4) 반대 방향 대칭 검사: 기본 폴더를 명시한 계정이 이미 있을 때 기본 기반 등록(account/env 없음)을 저장해도 차단한다
        roster.delete_agent("claude")
        default_dir = store.default_folder("claude")
        default_dir.mkdir(parents=True, exist_ok=True)
        store.register("claude", {"id": "claude-explicit-default", "label": "Default Slot", "config_dir": str(default_dir), "existing": True})
        incoming_default_doc = {
            **base_claude,
            "id": "claude-incoming-default",
            "name": "Claude Incoming Default",
            "source": "user",
            "enabled": True,
            "provenance": {"source": "harness-catalog", "made_as": roster.BASE},
            "engine": {k: v for k, v in base_claude["engine"].items() if k != "env"},
        }
        incoming_default_doc.pop("account", None)
        with pytest.raises(store.DuplicateAccountError, match="already connected"):
            roster.save_agent(incoming_default_doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)
        # 5) 새 비활성(enabled: False) 제공자 등록도 기존 폴더와 겹치면 409 로 차단한다
        with pytest.raises(store.DuplicateAccountError, match="already connected"):
            roster.save_agent({**incoming_default_doc, "enabled": False}, base_version=repository_edit.NEW_DOCUMENT_VERSION)
        resp_new_disabled_env = client.post("/api/registry/roster", json={**legacy_env_doc, "enabled": False})
        assert resp_new_disabled_env.status_code == 409
        assert resp_new_disabled_env.json()["detail"] == store.DUPLICATE_ACCOUNT_MSG

        # 6) 이미 디스크에 존재하던 같은 제공자의 중복 등록을 구제(remediation) 목적으로 끄는 것은 허용되고, 다시 켜려 할 때만 409 로 차단한다
        legacy_preexisting_path = roster.roster_dir() / "claude-incoming-default.json"
        atomic_io.write_json(legacy_preexisting_path, {**incoming_default_doc, "enabled": True})
        pre = roster.get_agent("claude-incoming-default")
        disabled_default = roster.save_agent({**pre, "enabled": False}, base_version=repository_edit.version_of(pre))
        assert disabled_default["enabled"] is False
        resp3 = client.post("/api/registry/roster", json={**disabled_default, "enabled": True, "base_version": repository_edit.version_of(disabled_default)})
        assert resp3.status_code == 409
        assert resp3.json()["detail"] == store.DUPLICATE_ACCOUNT_MSG

        # 7) 다른 제공자(codex)의 기본 등록을 끄면서 동시에 대상 제공자(claude)로 바꾸는 저장은 구제 예외에 해당하지 않아 409 로 차단한다
        codex_base = roster.get_agent("codex")
        assert codex_base is not None
        switched_to_claude_off = {
            **codex_base,
            "enabled": False,
            "engine": {k: v for k, v in base_claude["engine"].items() if k != "env"},
        }
        with pytest.raises(store.DuplicateAccountError, match="already connected"):
            roster.save_agent(switched_to_claude_off, base_version=repository_edit.version_of(codex_base))
        resp_switch = client.post("/api/registry/roster", json={
            **switched_to_claude_off, "base_version": repository_edit.version_of(codex_base),
        })
        assert resp_switch.status_code == 409
        assert resp_switch.json()["detail"] == store.DUPLICATE_ACCOUNT_MSG
        assert roster.get_agent("codex")["engine"]["model_id"] == codex_base["engine"]["model_id"]


def test_legacy_custom_agent_does_not_block_catalog_set_enabled(world):
    """기본 CLI 프로필을 공유하는 레거시 Del/커스텀 에이전트가 있어도 제공자 켜기(agent_catalog.set_enabled)를 막지 않는다."""
    base_claude = roster.get_agent("claude")
    assert base_claude is not None
    del_custom = {
        **base_claude,
        "id": "writer-custom",
        "name": "Writer",
        "source": "user",
        "enabled": True,
        "provenance": {"source": "form", "origin": "Del design assistant", "made_as": roster.CUSTOM},
        "engine": {k: v for k, v in base_claude["engine"].items() if k != "env"},
    }
    del_custom.pop("account", None)
    roster.save_agent(del_custom)
    store.set_enabled("claude", False)
    snap = agent_catalog.set_enabled("claude", None, True)
    row = next(r for r in snap["installed"] if r["id"] == "claude")
    assert row["enabled"] is True
    assert roster.get_agent("claude")["enabled"] is True


def test_delete_account_fails_closed_when_peer_storage_ownership_is_uncertain(world, monkeypatch):
    """다른 같은 벤더 등록의 폴더 검증·해석이 실패하면 공유 저장소 소유권을 단정할 수 없으므로 fail-closed(409)로 격리 홈 정리를 막는다."""
    import hashlib

    slot_dir = world / "claude-del-own"
    peer_dir = world / "claude-peer-own"
    _seed_vendor_identity("claude", slot_dir, email="delown@example.test")
    _seed_vendor_identity("claude", peer_dir, email="peerown@example.test")
    store.register("claude", {"id": "claude-del-own", "label": "Del Own", "config_dir": str(slot_dir), "existing": True})
    store.register("claude", {"id": "claude-peer-own", "label": "Peer Own", "config_dir": str(peer_dir), "existing": True})

    digest = hashlib.sha256(os.fsencode(str(slot_dir.resolve()))).hexdigest()[:16]
    iso_slot = isolation.cli_home_path() / f"claude-account-{digest}-node1"
    iso_slot.mkdir(parents=True, exist_ok=True)
    sentinel = iso_slot / "keep.json"
    sentinel.write_text("{}\n", encoding="utf-8")

    # 1) 같은 벤더 peer 의 resolve() 가 OSError 를 내면 공유 여부를 알 수 없어 409 로 실패하고 격리 사본을 지우지 않는다
    real_resolve = Path.resolve

    def fail_peer_resolve(self, *args, **kwargs):
        if self == peer_dir:
            raise OSError("cannot resolve peer dir")
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", fail_peer_resolve)
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-del-own")
        assert resp.status_code == 409
        assert roster.get_agent("claude-del-own") is not None
        assert sentinel.exists()
    monkeypatch.setattr(Path, "resolve", real_resolve)

    # 2) 같은 벤더 peer 의 account 메타가 네트워크 링크로 검증 실패(effective 예외)해도 409 로 실패하고 격리 사본을 지우지 않는다
    orig_leads = store.leads_to_network
    monkeypatch.setattr(store, "leads_to_network", lambda p, _depth=0: str(p) == str(peer_dir))
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-del-own")
        assert resp.status_code == 409
        assert roster.get_agent("claude-del-own") is not None
        assert sentinel.exists()
    monkeypatch.setattr(store, "leads_to_network", orig_leads)

    # 3) 다른 벤더(codex)의 손상된 등록은 claude 삭제의 소유권 확인을 막지 않는다
    codex_dir = world / "codex-other-vendor"
    codex_dir.mkdir()
    store.register("codex", {"id": "codex-damaged", "label": "Codex Damaged", "config_dir": str(codex_dir), "existing": True})
    monkeypatch.setattr(store, "leads_to_network", lambda p, _depth=0: str(p) == str(codex_dir))
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-del-own")
        assert resp.status_code == 200
        assert roster.get_agent("claude-del-own") is None
        assert not iso_slot.exists()
    monkeypatch.setattr(store, "leads_to_network", orig_leads)


def test_delete_account_fails_closed_on_initial_path_validation_errors(world, monkeypatch):
    """cleanup_isolated_storage 의 초기 경로 검증(네트워크 링크 · resolve 실패 · 격리 홈이 파일)도 예외를 삼키지 않고 409 로 거절한다."""
    slot_dir = world / "claude-init-fail"
    _seed_vendor_identity("claude", slot_dir, email="initfail@example.test")
    store.register("claude", {"id": "claude-init-fc", "label": "Init FC", "config_dir": str(slot_dir), "existing": True})

    # 1) config_dir 의 resolve() 가 OSError 를 내면 fail-closed 409
    real_resolve = Path.resolve

    def fail_resolve(self, *args, **kwargs):
        if self == slot_dir:
            raise OSError("cannot resolve config_dir")
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", fail_resolve)
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-init-fc")
        assert resp.status_code == 409
        assert roster.get_agent("claude-init-fc") is not None
    monkeypatch.setattr(Path, "resolve", real_resolve)

    # 2) config_dir 이 네트워크 링크로 바뀌어 validate() 가 거절하면 describe() 처럼 삼키지 않고 409
    orig_leads = store.leads_to_network
    monkeypatch.setattr(store, "leads_to_network", lambda p, _depth=0: str(p) == str(slot_dir))
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-init-fc")
        assert resp.status_code == 409
        assert roster.get_agent("claude-init-fc") is not None
    monkeypatch.setattr(store, "leads_to_network", orig_leads)

    # 3) 격리 홈(.cli-home) 경로 자체가 디렉터리가 아닌 일반 파일이면 409
    iso_root = isolation.cli_home_path()
    if iso_root.is_dir():
        iso_root.rmdir()
    iso_root.parent.mkdir(parents=True, exist_ok=True)
    iso_root.write_text("not-a-dir\n", encoding="utf-8")
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-init-fc")
        assert resp.status_code == 409
        assert roster.get_agent("claude-init-fc") is not None


def test_contradictory_claude_official_and_profile_identity_is_inconclusive(world, monkeypatch):
    """Claude 공식 이메일과 `.claude.json` 프로필 이메일이 서로 어긋나면 결론을 보류해 차단 · 자동 삭제하지 않는다."""
    from backend import repository_edit
    from backend.accounts import identity

    existing_dir = world / "claude-existing-consistent"
    conflict_dir = world / "claude-contradictory-profile"
    _seed_vendor_identity("claude", existing_dir, email="bob@example.test", sub="uuid-bob")
    # 폴더의 .claude.json 은 낡은 bob@example.test + uuid-bob 이지만 공식 상태는 새 alice@example.test 를 보고한다
    _seed_vendor_identity("claude", conflict_dir, email="bob@example.test", sub="uuid-bob")

    def fake_status(vendor, exe, folder):
        if vendor != "claude" or folder is None:
            return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
        resolved = Path(folder).resolve()
        if resolved == existing_dir.resolve():
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "bob@example.test"}), stderr="", duration=0.0)
        if resolved == conflict_dir.resolve():
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "alice@example.test"}), stderr="", duration=0.0)
        return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)

    monkeypatch.setattr(identity, "_run_status", fake_status)
    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda name: f"/fake/{name}")
    identity.clear_cache()

    store.register("claude", {"id": "claude-bob", "label": "Bob", "config_dir": str(existing_dir), "existing": True})
    assert store.identity_keys_for_folder("claude", conflict_dir) == frozenset()

    # 모순 증거를 가진 대기 슬롯은 자동 삭제되지 않는다
    pend_dir = world / "claude-contradictory-pend"
    pend_dir.mkdir()
    pend_doc = store.register("claude", {"id": "claude-pend-mix", "label": "Mix", "config_dir": str(pend_dir)})
    _seed_vendor_identity("claude", pend_dir, email="bob@example.test", sub="uuid-bob")

    def fake_status_pend(vendor, exe, folder):
        if folder is not None and Path(folder).resolve() == pend_dir.resolve():
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "alice@example.test"}), stderr="", duration=0.0)
        return fake_status(vendor, exe, folder)

    monkeypatch.setattr(identity, "_run_status", fake_status_pend)
    identity.clear_cache()
    outcome = store.enforce_unique_account(
        "claude-pend-mix",
        official={"logged_in": True, "auth_method": "claude.ai", "email": "alice@example.test"},
        email_hint="bob@example.test",
        fresh=True,
        expected_version=repository_edit.version_of(pend_doc),
        expected_config_dir=store.registration_config_dir(pend_doc),
    )
    assert outcome == {"duplicate_of": None, "removed": False, "disabled": False, "unverified": True}
    assert roster.get_agent("claude-pend-mix") is not None
    assert store.is_pending_signin("claude-pend-mix") is True


def test_default_claude_ignores_stale_nested_profile_and_verifies_both_accounts(world, monkeypatch):
    """기본 Claude 는 `~/.claude.json` 이 활성 프로필이므로 낡은 `~/.claude/.claude.json` 이 남아 있어도 본인·둘째 계정 모두 정상 확정된다."""
    from backend import repository_edit
    from backend.accounts import identity

    home = Path.home()
    default_dir = home / ".claude"
    second_dir = world / "claude-second"
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: default_dir / ".credentials.json")
    monkeypatch.setattr(usage, "_identity_sources", _REAL_IDENTITY_SOURCES)

    # 기본 계정은 ~/.claude.json 에 alice@example.test 로 로그인돼 있고,
    # ~/.claude/.claude.json 에는 예전 bob@example.test 프로필이 남아 있다.
    atomic_io.write_json(home / ".claude.json", {"oauthAccount": {"emailAddress": "alice@example.test", "accountUuid": "uuid-alice"}})
    _seed_vendor_identity("claude", default_dir, email="bob@example.test", sub="uuid-bob")
    # 둘째 계정은 bob@example.test 로 별도 폴더에 로그인돼 있다.
    _seed_vendor_identity("claude", second_dir, email="bob@example.test", sub="uuid-bob")

    def fake_status(vendor, exe, folder):
        if vendor != "claude":
            return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
        if folder is None:
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "alice@example.test"}), stderr="", duration=0.0)
        if Path(folder).resolve() == second_dir.resolve():
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "bob@example.test"}), stderr="", duration=0.0)
        return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)

    monkeypatch.setattr(identity, "_run_status", fake_status)
    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda name: f"/fake/{name}")
    identity.clear_cache()

    second_doc = store.register("claude", {"id": "claude-second", "label": "Second", "config_dir": str(second_dir), "existing": True})
    default_doc = roster.get_agent("claude")
    assert default_doc is not None

    default_outcome = store.enforce_unique_account(
        "claude",
        official={"logged_in": True, "auth_method": "claude.ai", "email": "alice@example.test"},
        fresh=True,
        expected_version=repository_edit.version_of(default_doc),
        expected_config_dir=store.registration_config_dir(default_doc),
    )
    second_outcome = store.enforce_unique_account(
        "claude-second",
        official={"logged_in": True, "auth_method": "claude.ai", "email": "bob@example.test"},
        fresh=True,
        expected_version=repository_edit.version_of(second_doc),
        expected_config_dir=store.registration_config_dir(second_doc),
    )
    assert default_outcome is None
    assert second_outcome is None
    assert store.account_uniqueness(default_doc) == (None, True)
    assert store.account_uniqueness(second_doc) == (None, True)


def test_established_duplicate_disable_revalidates_both_accounts_fresh(world, monkeypatch):
    """기존 확정 계정끼리의 자동 비활성화도 직전에 양쪽 신원 캐시를 비우고 최신 상태로 재검증해 낡은 캐시로 유효 계정을 끄지 않는다."""
    from backend import repository_edit
    from backend.accounts import identity

    dir_a = world / "claude-est-a"
    dir_b = world / "claude-est-b"
    _seed_vendor_identity("claude", dir_a, email="owner@example.test")
    _seed_vendor_identity("claude", dir_b, email="second@example.test")

    state = {"a_logged_in": True, "a_email": "owner@example.test", "b_email": "second@example.test"}

    def fake_status(vendor, exe, folder):
        if vendor != "claude" or folder is None:
            return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
        resolved = Path(folder).resolve()
        if resolved == dir_a.resolve():
            if not state["a_logged_in"]:
                return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": state["a_email"]}), stderr="", duration=0.0)
        if resolved == dir_b.resolve():
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": state["b_email"]}), stderr="", duration=0.0)
        return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)

    monkeypatch.setattr(identity, "_run_status", fake_status)
    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda name: f"/fake/{name}")
    identity.clear_cache()

    store.register("claude", {"id": "claude-est-a", "label": "Est A", "config_dir": str(dir_a), "existing": True})
    doc_b = store.register("claude", {"id": "claude-est-b", "label": "Est B", "config_dir": str(dir_b), "existing": True})
    # Est A 의 공식 상태를 캐시에 올려 둔다
    assert identity.status("claude", str(dir_a), fresh=True)["logged_in"] is True

    # 이제 Est A 는 실제 로그아웃됐지만 캐시에는 owner@example.test 가 남아 있고, Est B 가 owner@example.test 로 재인증했다
    state["a_logged_in"] = False
    state["b_email"] = "owner@example.test"
    _seed_vendor_identity("claude", dir_b, email="owner@example.test")

    outcome = store.enforce_unique_account(
        "claude-est-b",
        official={"logged_in": True, "auth_method": "claude.ai", "email": "owner@example.test"},
        email_hint="owner@example.test",
        fresh=True,
        expected_version=repository_edit.version_of(doc_b),
        expected_config_dir=store.registration_config_dir(doc_b),
    )
    assert outcome is None
    assert roster.get_agent("claude-est-b")["enabled"] is True


def test_delete_account_fails_closed_when_strict_ownership_inventory_has_unreadable_or_corrupt_peer(world, monkeypatch):
    """격리 홈 정리 전 엄격한 등록 목록 조회가 스캔 오류 · 깨진 JSON · 파일명-ID 불일치 · 중복 ID 를 모두 409 로 중단하며, 과금 선언 전용 파일은 허용한다."""
    import hashlib

    slot_dir = world / "claude-strict-inv"
    _seed_vendor_identity("claude", slot_dir, email="strict@example.test")
    store.register("claude", {"id": "claude-strict", "label": "Strict", "config_dir": str(slot_dir), "existing": True})

    digest = hashlib.sha256(os.fsencode(str(slot_dir.resolve()))).hexdigest()[:16]
    iso_slot = isolation.cli_home_path() / f"claude-account-{digest}-node1"
    iso_slot.mkdir(parents=True, exist_ok=True)
    sentinel = iso_slot / "keep.json"
    sentinel.write_text("{}\n", encoding="utf-8")

    # 1) 깨진 로스터 JSON 이 있으면 fail-closed 409 로 격리 홈과 매니페스트 모두 보존한다
    corrupt_roster = roster.roster_dir() / "corrupt-peer.json"
    corrupt_roster.write_text("{not valid json", encoding="utf-8")
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-strict")
        assert resp.status_code == 409
        assert roster.get_agent("claude-strict") is not None
        assert sentinel.exists()
    corrupt_roster.unlink()

    # 2) 로스터 파일명과 내부 id 가 불일치하면 fail-closed 409 로 중단한다
    mismatch_roster = roster.roster_dir() / "wrong-stem.json"
    atomic_io.write_json(mismatch_roster, {"id": "different-id", "name": "Mismatch", "runtime": "cli", "engine": {"model_id": "claude-code"}})
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-strict")
        assert resp.status_code == 409
        assert roster.get_agent("claude-strict") is not None
        assert sentinel.exists()
    mismatch_roster.unlink()

    # 3) 깨진 계정 manifest JSON 이 있어도 fail-closed 409 로 격리 홈과 매니페스트 모두 보존한다
    corrupt_acct = store.directory() / "corrupt-account.json"
    corrupt_acct.write_text('{"id": "corrupt-account"}', encoding="utf-8")
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-strict")
        assert resp.status_code == 409
        assert roster.get_agent("claude-strict") is not None
        assert sentinel.exists()
    corrupt_acct.unlink()

    # 4) 로스터와 계정 디렉터리에 같은 ID 문서가 중복 존재해 소유권이 모호하면 누락하지 않고 fail-closed 409 로 중단한다
    shadow_dir = world / "claude-shadow-dir"
    shadow_dir.mkdir()
    shadow_roster = roster.roster_dir() / "shadow-dup.json"
    shadow_acct = store.directory() / "shadow-dup.json"
    atomic_io.write_json(shadow_roster, {"id": "shadow-dup", "name": "Shadow", "runtime": "cli", "engine": {"model_id": "claude-code"}})
    atomic_io.write_json(shadow_acct, {
        "id": "shadow-dup", "name": "Shadow Account", "runtime": "cli",
        "engine": {"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(shadow_dir)}},
        "account": {"vendor": "claude", "label": "Shadow", "config_dir": str(shadow_dir), "credentials_ref": store.credential_ref("claude", str(shadow_dir))},
    })
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-strict")
        assert resp.status_code == 409
        assert roster.get_agent("claude-strict") is not None
        assert sentinel.exists()
    shadow_roster.unlink()
    shadow_acct.unlink()

    # 5) 디렉터리 스캔(`os.scandir`) 중 PermissionError 가 나도 숨기지 않고 fail-closed 409 로 중단한다
    real_scandir = os.scandir

    def fail_scandir(path, *args, **kwargs):
        if Path(path) == roster.roster_dir():
            raise PermissionError("cannot scan roster dir")
        return real_scandir(path, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", fail_scandir)
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-strict")
        assert resp.status_code == 409
        assert roster.get_agent("claude-strict") is not None
        assert sentinel.exists()
    monkeypatch.setattr(os, "scandir", real_scandir)

    # 5b) Windows 에서는 대문자 .JSON 확장자도 일반 glob 과 동일하게 엄격 목록에 포함해 fail-closed 409 로 중단한다
    if os.name == "nt":
        upper_corrupt = roster.roster_dir() / "corrupt-upper.JSON"
        upper_corrupt.write_text("{broken upper json", encoding="utf-8")
        with TestClient(create_app()) as client:
            resp = client.delete("/api/registry/roster/claude-strict")
            assert resp.status_code == 409
            assert roster.get_agent("claude-strict") is not None
            assert sentinel.exists()
        upper_corrupt.unlink()

    # 5c) 과금 선언 전용 파일이라도 파일명과 내부 id 가 불일치하면 예외 대상이 아니므로 fail-closed 409 로 중단한다
    mismatch_billing = store.directory() / "wrong-billing-stem.json"
    atomic_io.write_json(mismatch_billing, {"id": "claude", "billing": "subscription"})
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-strict")
        assert resp.status_code == 409
        assert roster.get_agent("claude-strict") is not None
        assert sentinel.exists()
    mismatch_billing.unlink()

    # 6) 파일명-ID 가 일치하는 정상적인 과금 선언 전용 파일({id, billing})은 삭제를 막지 않는다
    store.declare_billing("claude", "subscription")
    with TestClient(create_app()) as client:
        resp = client.delete("/api/registry/roster/claude-strict")
        assert resp.status_code == 200
        assert roster.get_agent("claude-strict") is None
        assert not iso_slot.exists()


@pytest.mark.parametrize("vendor", ["claude", "codex", "kimi"])
def test_delete_legacy_env_account_cleans_isolated_storage_and_preserves_user_dirs(world, vendor):
    """account 메타 없이 engine.env 폴더만 가진 레거시 계정(Claude · Codex · Kimi)을 삭제해도 Nabla 격리 사본은 정리되고 사용자 홈 · config_dir · 링크 대상은 보존된다."""
    import subprocess
    from backend import repository_edit

    base_doc = roster.get_agent(vendor)
    assert base_doc is not None

    default_dir = store.default_folder(vendor)
    default_dir.mkdir(parents=True, exist_ok=True)
    default_sentinel = default_dir / "keep-default.txt"
    default_sentinel.write_text("keep-default\n", encoding="utf-8")

    slot_dir = world / f"{vendor}-legacy-slot"
    _seed_vendor_identity(vendor, slot_dir, email=f"{vendor}-legacy@example.test")
    slot_sentinel = slot_dir / "keep-slot.txt"
    slot_sentinel.write_text("keep-slot\n", encoding="utf-8")
    if vendor == "kimi":
        (slot_dir / "oauth").mkdir(parents=True, exist_ok=True)
        (slot_dir / "oauth" / "keep-oauth.txt").write_text("keep-oauth\n", encoding="utf-8")

    aid = f"{vendor}-legacy-env"
    legacy_doc = {
        **base_doc,
        "id": aid,
        "name": f"{vendor.title()} Legacy",
        "source": "user",
        "enabled": True,
        "engine": {**base_doc["engine"], "env": {store.ENV_NAMES[vendor]: str(slot_dir)}},
    }
    legacy_doc.pop("account", None)
    roster.save_agent(legacy_doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)
    assert store.path(aid) is None or not store.path(aid).exists()

    snap = agent_catalog.snapshot()
    row = next(r for r in snap["installed"] if r["id"] == vendor and r["distro"] is None)
    listed = next(a for a in row["agents"] if a["id"] == aid)
    assert listed["account_explicit"] is True

    # 실제 실행 어댑터와 같은 경로로 격리 저장소를 생성한다(Codex 파일 링크 · Kimi 디렉터리 링크 포함)
    instance = store.isolated_instance({"id": "node1"}, slot_dir)
    if vendor == "claude":
        iso_slot = isolation.isolated_claude_config(real=slot_dir, instance=instance)
    elif vendor == "codex":
        iso_slot = isolation.isolated_codex_home(real=slot_dir, instance=instance)
    else:
        iso_slot = isolation.isolated_kimi_code_home(real=slot_dir, instance=instance)
    assert iso_slot.is_dir()

    iso_other = isolation.cli_home_path() / f"{store._ISOLATED_PREFIX[vendor]}-account-ffffffffffffffff-other"
    iso_other.mkdir(parents=True, exist_ok=True)
    (iso_other / "keep.json").write_text("{}\n", encoding="utf-8")

    outside_target = world / f"{vendor}-legacy-outside"
    outside_target.mkdir(parents=True, exist_ok=True)
    outside_sentinel = outside_target / "keep-outside.txt"
    outside_sentinel.write_text("keep-outside\n", encoding="utf-8")
    link_inside = iso_slot / "linked-outside"
    if os.name == "nt":
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link_inside), str(outside_target)], capture_output=True, text=True)
        assert made.returncode == 0, made.stderr or made.stdout
    else:
        os.symlink(outside_target, link_inside)
    assert store._is_reparse_or_link(link_inside) is True

    with TestClient(create_app()) as client:
        resp = client.delete(f"/api/registry/roster/{aid}")
        assert resp.status_code == 200
        assert resp.json() == {"deleted": True, "id": aid}

    assert roster.get_agent(aid) is None
    assert not iso_slot.exists()
    assert iso_other.exists()
    assert default_sentinel.read_text(encoding="utf-8") == "keep-default\n"
    assert slot_sentinel.read_text(encoding="utf-8") == "keep-slot\n"
    assert (slot_dir / store.CREDENTIAL_FILES[vendor]).is_file()
    if vendor == "kimi":
        assert (slot_dir / "oauth" / "keep-oauth.txt").read_text(encoding="utf-8") == "keep-oauth\n"
    assert outside_sentinel.read_text(encoding="utf-8") == "keep-outside\n"


def test_delete_legacy_env_account_preserves_shared_storage_and_fails_closed_on_unsafe_path(world):
    """레거시 engine.env 계정도 다른 등록과 공유 중인 격리 홈은 보존하고, 안전 경계 위반 · 손상 peer 가 있으면 fail-closed(409)로 중단한다."""
    import hashlib

    base_claude = roster.get_agent("claude")
    assert base_claude is not None

    # 1) 기본 폴더(~/.claude)를 공유하는 레거시 등록을 지우면 기존 기본 등록 claude 가 남아 있으므로 격리 사본과 ~/.claude 모두 보존한다
    default_dir = store.default_folder("claude")
    default_dir.mkdir(parents=True, exist_ok=True)
    default_sentinel = default_dir / "keep-default-shared.txt"
    default_sentinel.write_text("keep-default-shared\n", encoding="utf-8")

    shared_aid = "claude-legacy-shared"
    atomic_io.write_json(roster.roster_dir() / f"{shared_aid}.json", {
        **base_claude,
        "id": shared_aid,
        "name": "Claude Legacy Shared",
        "source": "user",
        "enabled": False,
        "engine": {**base_claude["engine"], "env": {"CLAUDE_CONFIG_DIR": str(default_dir)}},
    })
    digest_default = hashlib.sha256(os.fsencode(str(default_dir.resolve()))).hexdigest()[:16]
    iso_shared = isolation.cli_home_path() / f"claude-account-{digest_default}-node1"
    iso_shared.mkdir(parents=True, exist_ok=True)
    (iso_shared / "shared.json").write_text("{}\n", encoding="utf-8")

    with TestClient(create_app()) as client:
        resp = client.delete(f"/api/registry/roster/{shared_aid}")
        assert resp.status_code == 200
        assert roster.get_agent(shared_aid) is None
        assert iso_shared.exists()
        assert default_sentinel.read_text(encoding="utf-8") == "keep-default-shared\n"

    # 2) 레거시 engine.env 폴더가 네트워크 경로이거나 격리 홈 내부를 가리키면 409 로 실패하고 등록을 지우지 않는다
    unsafe_aid = "claude-legacy-unsafe"
    inside_iso = isolation.cli_home_path() / "escape-attempt"
    inside_iso.mkdir(parents=True, exist_ok=True)
    for bad_dir in (r"\\server\share\claude-bad", str(inside_iso)):
        atomic_io.write_json(roster.roster_dir() / f"{unsafe_aid}.json", {
            **base_claude,
            "id": unsafe_aid,
            "name": "Claude Legacy Unsafe",
            "source": "user",
            "enabled": False,
            "engine": {**base_claude["engine"], "env": {"CLAUDE_CONFIG_DIR": bad_dir}},
        })
        with TestClient(create_app()) as client:
            resp = client.delete(f"/api/registry/roster/{unsafe_aid}")
            assert resp.status_code == 409
            assert roster.get_agent(unsafe_aid) is not None
    (roster.roster_dir() / f"{unsafe_aid}.json").unlink()

    # 3) 깨진 peer 파일이 있으면 레거시 계정의 격리 홈 정리를 fail-closed(409)로 중단한다
    own_dir = world / "claude-legacy-peer-fail"
    own_dir.mkdir(parents=True, exist_ok=True)
    own_aid = "claude-legacy-own"
    atomic_io.write_json(roster.roster_dir() / f"{own_aid}.json", {
        **base_claude,
        "id": own_aid,
        "name": "Claude Legacy Own",
        "source": "user",
        "enabled": True,
        "engine": {**base_claude["engine"], "env": {"CLAUDE_CONFIG_DIR": str(own_dir)}},
    })
    digest_own = hashlib.sha256(os.fsencode(str(own_dir.resolve()))).hexdigest()[:16]
    iso_own = isolation.cli_home_path() / f"claude-account-{digest_own}-node1"
    iso_own.mkdir(parents=True, exist_ok=True)
    (iso_own / "keep.json").write_text("{}\n", encoding="utf-8")

    corrupt_peer = roster.roster_dir() / "corrupt-legacy-peer.json"
    corrupt_peer.write_text("{broken", encoding="utf-8")
    with TestClient(create_app()) as client:
        resp = client.delete(f"/api/registry/roster/{own_aid}")
        assert resp.status_code == 409
        assert roster.get_agent(own_aid) is not None
        assert iso_own.exists()
    corrupt_peer.unlink()

    with TestClient(create_app()) as client:
        resp = client.delete(f"/api/registry/roster/{own_aid}")
        assert resp.status_code == 200
        assert roster.get_agent(own_aid) is None
        assert not iso_own.exists()


def test_delete_legacy_account_removes_billing_declaration_and_blocks_inheritance_on_id_reuse(world):
    """레거시 계정을 삭제하면 config/agent-accounts/<id>.json 의 과금 선언 전용 파일도 함께 지워져, 같은 ID 를 재사용해도 이전 과금 선언을 물려받지 않는다."""
    from backend import repository_edit, spend_gate

    base_claude = roster.get_agent("claude")
    assert base_claude is not None

    slot_dir_1 = world / "claude-legacy-bill-1"
    slot_dir_1.mkdir(parents=True, exist_ok=True)
    slot_sentinel = slot_dir_1 / "keep-slot.txt"
    slot_sentinel.write_text("keep-slot\n", encoding="utf-8")

    aid = "claude-legacy-bill"
    legacy_doc = {
        **base_claude,
        "id": aid,
        "name": "Claude Legacy Bill",
        "source": "user",
        "enabled": True,
        "engine": {**base_claude["engine"], "env": {"CLAUDE_CONFIG_DIR": str(slot_dir_1)}},
    }
    legacy_doc.pop("account", None)
    roster.save_agent(legacy_doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)

    # 레거시 등록에 별도의 과금 선언 파일(config/agent-accounts/<id>.json)을 쓴다
    store.declare_billing(aid, "subscription")
    billing_path = store.path(aid)
    assert billing_path is not None and billing_path.is_file()
    assert store.declaration(aid) == {"id": aid, "billing": "subscription"}
    assert spend_gate.evidence_for(aid, {}, cached_only=True)["account"] == {"id": aid, "billing": "subscription"}

    # 삭제 시 로스터 문서와 과금 선언 파일이 함께 정리되고 사용자 config_dir 은 보존된다
    with TestClient(create_app()) as client:
        resp = client.delete(f"/api/registry/roster/{aid}")
        assert resp.status_code == 200
        assert resp.json() == {"deleted": True, "id": aid}

    assert roster.get_agent(aid) is None
    assert not billing_path.exists()
    assert store.declaration(aid) is None
    assert slot_sentinel.read_text(encoding="utf-8") == "keep-slot\n"

    # 같은 ID 를 새 등록으로 재사용해도 이전 계정의 과금 선언을 물려받지 않는다
    slot_dir_2 = world / "claude-legacy-bill-2"
    slot_dir_2.mkdir(parents=True, exist_ok=True)
    reused_doc = {
        **base_claude,
        "id": aid,
        "name": "Claude Legacy Bill Reused",
        "source": "user",
        "enabled": True,
        "engine": {**base_claude["engine"], "env": {"CLAUDE_CONFIG_DIR": str(slot_dir_2)}},
    }
    reused_doc.pop("account", None)
    roster.save_agent(reused_doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)
    assert store.declaration(aid) is None
    assert spend_gate.evidence_for(aid, {}, cached_only=True)["account"] is None

    # 과금 선언 경로가 비정규/ID 불일치 파일이면 삭제를 fail-closed(409)로 중단하고 외부 경로를 건드리지 않는다
    atomic_io.write_json(billing_path, {"id": "other-agent", "billing": "subscription"})
    with TestClient(create_app()) as client:
        resp = client.delete(f"/api/registry/roster/{aid}")
        assert resp.status_code == 409
        assert roster.get_agent(aid) is not None
    billing_path.unlink()

    # 과금 선언 경로가 심볼릭 링크(지원 시)여도 링크 대상을 따라가거나 지우지 않고 fail-closed(409)로 중단한다
    outside_billing = world / "outside-billing.json"
    atomic_io.write_json(outside_billing, {"id": aid, "billing": "subscription"})
    try:
        os.symlink(outside_billing, billing_path)
    except OSError:
        pass
    else:
        with TestClient(create_app()) as client:
            resp = client.delete(f"/api/registry/roster/{aid}")
            assert resp.status_code == 409
            assert roster.get_agent(aid) is not None
            assert outside_billing.is_file()
        billing_path.unlink()

    with TestClient(create_app()) as client:
        resp = client.delete(f"/api/registry/roster/{aid}")
        assert resp.status_code == 200
        assert roster.get_agent(aid) is None


@pytest.mark.human_api
def test_concurrent_billing_declaration_and_delete_never_leaves_orphaned_declaration(world, monkeypatch):
    """과금 선언 PUT 과 에이전트 삭제 DELETE 가 동시에 경합해도 repository_edit 트랜잭션으로 직렬화되어 고아 과금 선언이 남지 않는다."""
    import threading
    from backend import repository_edit, spend_gate

    base_claude = roster.get_agent("claude")
    assert base_claude is not None

    def _make_legacy(aid: str, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        doc = {
            **base_claude,
            "id": aid,
            "name": f"Legacy {aid}",
            "source": "user",
            "enabled": True,
            "engine": {**base_claude["engine"], "env": {"CLAUDE_CONFIG_DIR": str(folder)}},
        }
        doc.pop("account", None)
        roster.save_agent(doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)

    class _TrackedRLock:
        def __init__(self) -> None:
            self._inner = threading.RLock()
            self.holder_tid: int | None = None
            self.waiter_attempting = threading.Event()
            self.waiter_entered = threading.Event()

        def acquire(self, *args, **kwargs):
            is_competing = self.holder_tid is not None and threading.get_ident() != self.holder_tid
            if is_competing:
                self.waiter_attempting.set()
            ok = self._inner.acquire(*args, **kwargs)
            if ok and is_competing:
                self.waiter_entered.set()
            return ok

        def release(self):
            return self._inner.release()

    def _install_tracked_lock() -> _TrackedRLock:
        lock_key = os.path.normcase(str(repository_edit._lock_path().resolve()))
        tracked = _TrackedRLock()
        with repository_edit._locks_guard:
            repository_edit._locks[lock_key] = tracked
        return tracked

    # 1) 과금 선언 쓰기가 실제 repository_edit 락을 점유한 상태에서, 삭제 요청이 같은 락의 acquire 에 진입해 대기함을 결정적으로 검증한다
    aid1 = "claude-race-bill-1"
    _make_legacy(aid1, world / "claude-race-1")
    tracked_1 = _install_tracked_lock()
    orig_declare = store.declare_billing
    billing_in = threading.Event()
    order: list[str] = []

    def slow_declare(agent_id, billing):
        tracked_1.holder_tid = threading.get_ident()
        billing_in.set()
        assert tracked_1.waiter_attempting.wait(timeout=5.0), "competing DELETE never entered repository_edit lock.acquire()"
        assert not tracked_1.waiter_entered.is_set(), "DELETE acquired repository_edit lock while PUT was still inside transaction"
        order.append("declare_write")
        return orig_declare(agent_id, billing)

    monkeypatch.setattr(store, "declare_billing", slow_declare)
    results: dict[str, object] = {}
    with TestClient(create_app()) as client:
        def run_billing():
            results["billing"] = client.put(f"/api/spend/billing/{aid1}", json={"billing": "subscription"})

        def run_delete():
            assert billing_in.wait(timeout=5.0)
            # PUT 이 실제 repository_edit 락을 쥐고 있지 않으면 여기서 즉시 실패한다(비차단 프로브 — sleep 없음)
            got = tracked_1._inner.acquire(blocking=False)
            if got:
                tracked_1._inner.release()
            assert not got, "PUT /api/spend/billing is not holding repository_edit.transaction() lock"
            results["delete"] = client.delete(f"/api/registry/roster/{aid1}")
            order.append("delete_done")

        t1 = threading.Thread(target=run_billing)
        t2 = threading.Thread(target=run_delete)
        t1.start()
        t2.start()
        t1.join(timeout=10.0)
        t2.join(timeout=10.0)
    monkeypatch.setattr(store, "declare_billing", orig_declare)

    assert results["billing"].status_code == 200
    assert results["delete"].status_code == 200
    assert tracked_1.waiter_entered.is_set()
    assert order == ["declare_write", "delete_done"]
    assert roster.get_agent(aid1) is None
    assert store.declaration(aid1) is None
    assert not (store.directory() / f"{aid1}.json").exists()

    # 2) 삭제가 먼저 실제 repository_edit 락을 점유한 상태에서, 과금 선언 PUT 이 같은 락에 막혔다가 삭제 완료 후 404 로 거절됨을 결정적으로 검증한다
    aid2 = "claude-race-bill-2"
    _make_legacy(aid2, world / "claude-race-2")
    tracked_2 = _install_tracked_lock()
    orig_cleanup = store.cleanup_isolated_storage
    delete_in = threading.Event()

    def slow_cleanup(agent_id, doc):
        if agent_id == aid2:
            tracked_2.holder_tid = threading.get_ident()
            delete_in.set()
            assert tracked_2.waiter_attempting.wait(timeout=5.0), "competing PUT never entered repository_edit lock.acquire()"
            assert not tracked_2.waiter_entered.is_set(), "PUT acquired repository_edit lock while DELETE was still inside transaction"
        return orig_cleanup(agent_id, doc)

    monkeypatch.setattr(store, "cleanup_isolated_storage", slow_cleanup)
    results2: dict[str, object] = {}
    with TestClient(create_app()) as client:
        def run_delete_2():
            results2["delete"] = client.delete(f"/api/registry/roster/{aid2}")

        def run_billing_2():
            assert delete_in.wait(timeout=5.0)
            got = tracked_2._inner.acquire(blocking=False)
            if got:
                tracked_2._inner.release()
            assert not got, "DELETE /api/registry/roster is not holding repository_edit.transaction() lock"
            results2["billing"] = client.put(f"/api/spend/billing/{aid2}", json={"billing": "subscription"})

        t1 = threading.Thread(target=run_delete_2)
        t2 = threading.Thread(target=run_billing_2)
        t1.start()
        t2.start()
        t1.join(timeout=10.0)
        t2.join(timeout=10.0)
    monkeypatch.setattr(store, "cleanup_isolated_storage", orig_cleanup)

    assert results2["delete"].status_code == 200
    assert results2["billing"].status_code == 404
    assert tracked_2.waiter_entered.is_set()
    assert roster.get_agent(aid2) is None
    assert store.declaration(aid2) is None
    assert not (store.directory() / f"{aid2}.json").exists()

    # 같은 ID 를 재사용해도 이전 과금 선언을 물려받지 않는다
    _make_legacy(aid2, world / "claude-race-2-reused")
    assert spend_gate.evidence_for(aid2, {}, cached_only=True)["account"] is None


def test_pending_signin_marker_enforces_directory_and_link_safety_boundary(world):
    """대기 로그인 표지(.pending) 정리가 링크 · Windows junction · 비정규 파일에 대해 fail-closed(409)로 중단하고 외부 사용자 파일을 건드리지 않는다."""
    import subprocess

    slot_dir = world / "claude-pend-safe-slot"
    slot_dir.mkdir(parents=True, exist_ok=True)
    aid = "claude-pend-safe"
    store.register("claude", {"id": aid, "label": "Pend Safe", "config_dir": str(slot_dir)})
    assert store.is_pending_signin(aid) is True

    # 외부 사용자 폴더에 같은 이름의 파일이 있다고 가정한다
    outside_home = world / "user-owned-home"
    outside_home.mkdir(parents=True, exist_ok=True)
    outside_file = outside_home / f"{aid}.marker"
    outside_file.write_text("user-file\n", encoding="utf-8")

    # 1) .pending 디렉터리가 외부 폴더를 가리키는 링크/junction 이면 따라가지 않고 409 로 실패하며 외부 파일을 보존한다
    pdir = store._pending_dir()
    (pdir / f"{aid}.marker").unlink()
    pdir.rmdir()
    if os.name == "nt":
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(pdir), str(outside_home)], capture_output=True, text=True)
        assert made.returncode == 0, made.stderr or made.stdout
    else:
        os.symlink(outside_home, pdir)

    assert store.is_pending_signin(aid) is False
    with pytest.raises(OSError):
        store._mark_pending_signin(aid)
    with TestClient(create_app()) as client:
        resp = client.delete(f"/api/registry/roster/{aid}")
        assert resp.status_code == 409
        assert roster.get_agent(aid) is not None
    assert outside_file.read_text(encoding="utf-8") == "user-file\n"

    if os.name == "nt":
        os.rmdir(pdir)
    else:
        pdir.unlink()

    # 2) .pending/<id>.marker 가 비정규 파일(디렉터리)이면 fail-closed(409)로 중단한다
    pdir.mkdir(parents=True, exist_ok=True)
    bad_marker_dir = pdir / f"{aid}.marker"
    bad_marker_dir.mkdir()
    (bad_marker_dir / "keep.txt").write_text("keep\n", encoding="utf-8")
    with TestClient(create_app()) as client:
        resp = client.delete(f"/api/registry/roster/{aid}")
        assert resp.status_code == 409
        assert roster.get_agent(aid) is not None
        assert (bad_marker_dir / "keep.txt").read_text(encoding="utf-8") == "keep\n"
    (bad_marker_dir / "keep.txt").unlink()
    bad_marker_dir.rmdir()

    # 3) .pending/<id>.marker 가 외부 파일을 가리키는 심볼릭 링크(지원 시)여도 409 로 실패하고 외부 파일을 보존한다
    marker_path = pdir / f"{aid}.marker"
    try:
        os.symlink(outside_file, marker_path)
    except OSError:
        pass
    else:
        with TestClient(create_app()) as client:
            resp = client.delete(f"/api/registry/roster/{aid}")
            assert resp.status_code == 409
            assert roster.get_agent(aid) is not None
            assert outside_file.read_text(encoding="utf-8") == "user-file\n"
        marker_path.unlink()

    # 4) 정상적인 정규 표지 파일은 삭제 시 안전하게 정리되고 외부 파일은 그대로 남는다
    store._mark_pending_signin(aid)
    assert store.is_pending_signin(aid) is True
    with TestClient(create_app()) as client:
        resp = client.delete(f"/api/registry/roster/{aid}")
        assert resp.status_code == 200
        assert roster.get_agent(aid) is None
    assert not marker_path.exists()
    assert outside_file.read_text(encoding="utf-8") == "user-file\n"


def test_register_and_relink_ignore_custom_agent_sharing_native_profile(world):
    """커스텀 에이전트(Del · Studio)가 기본 CLI 프로필을 공유하고 있어도 register 와 relink 가 계정 등록을 잘못 막지 않으며, 실제 계정 등록과의 충돌은 계속 409 로 차단한다."""
    roster.delete_agent("claude")
    default_dir = store.default_folder("claude")
    default_dir.mkdir(parents=True, exist_ok=True)

    # 기본 프로필을 공유하는 Del 커스텀 에이전트 등록(account · engine.env 없음)
    custom_del = {
        "id": "writer-custom",
        "name": "Writer Custom",
        "source": "user",
        "runtime": "cli",
        "enabled": True,
        "provenance": {"source": "form", "origin": "Del design assistant", "made_as": roster.CUSTOM},
        "engine": {"model_id": "claude-code", "command": "claude"},
    }
    roster.save_agent(custom_del)

    # 1) register: 커스텀 에이전트가 있어도 기본 프로필(~/.claude)을 쓰는 실제 계정 등록이 허용된다
    reg = store.register("claude", {"id": "claude-native", "label": "Native", "config_dir": str(default_dir), "existing": True})
    assert reg["id"] == "claude-native"
    assert reg["account"]["config_dir"] == str(default_dir)
    assert (reg.get("provenance") or {}).get("origin") != "Del design assistant"

    # 실제 계정 등록이 기본 프로필을 점유한 상태에서는 다른 계정 등록이 DuplicateAccountError 로 차단된다
    with pytest.raises(store.DuplicateAccountError):
        store.register("claude", {"id": "claude-native-dup", "label": "Dup", "config_dir": str(default_dir), "existing": True})

    # 2) relink: 실제 계정 등록을 삭제한 뒤 다른 폴더의 계정을 ~/.claude 로 relink 할 때도 커스텀 에이전트가 막지 않는다
    roster.delete_agent("claude-native")
    other_dir = world / "claude-relink-src"
    other_dir.mkdir(parents=True, exist_ok=True)
    store.register("claude", {"id": "claude-relink-src", "label": "Relink Src", "config_dir": str(other_dir), "existing": True})
    moved = store.relink("claude-relink-src", {"config_dir": str(default_dir), "existing": True})
    assert moved["account"]["config_dir"] == str(default_dir)

    # 실제 계정이 이미 ~/.claude 를 점유하면 또 다른 계정의 relink 는 DuplicateAccountError 로 차단된다
    third_dir = world / "claude-relink-third"
    third_dir.mkdir(parents=True, exist_ok=True)
    store.register("claude", {"id": "claude-relink-third", "label": "Relink Third", "config_dir": str(third_dir), "existing": True})
    with pytest.raises(store.DuplicateAccountError):
        store.relink("claude-relink-third", {"config_dir": str(default_dir), "existing": True})


@pytest.mark.human_api
def test_register_and_relink_are_atomic_when_pending_marker_fails(world, monkeypatch):
    """대기 표지(.pending) 쓰기·정리가 실패하면 register 와 relink 모두 원래 등록 상태를 그대로 두고 반쪽 커밋을 남기지 않는다."""
    import subprocess

    # 1) .pending 디렉터리가 외부 링크/junction 이면 register 가 저장 전에 실패하고 새 폴더도 남기지 않는다
    Path.home().mkdir(parents=True, exist_ok=True)
    outside = world / "unsafe-pending-target"
    outside.mkdir(parents=True, exist_ok=True)
    store.directory().mkdir(parents=True, exist_ok=True)
    pdir = store._pending_dir()
    new_folder = Path.home() / ".claude-atomic-reg"
    with TestClient(create_app()) as client:
        if os.name == "nt":
            made = subprocess.run(["cmd", "/c", "mklink", "/J", str(pdir), str(outside)], capture_output=True, text=True)
            assert made.returncode == 0, made.stderr or made.stdout
        else:
            os.symlink(outside, pdir)
        try:
            resp = client.post("/api/agent-catalog/claude/accounts", json={
                "id": "claude-atomic-reg", "label": "Atomic Reg", "config_dir": str(new_folder),
            })
            assert resp.status_code == 409
        finally:
            if os.name == "nt":
                os.rmdir(pdir)
            else:
                pdir.unlink()
    assert roster.get_agent("claude-atomic-reg") is None
    assert not new_folder.exists()
    assert not (outside / "claude-atomic-reg.marker").exists()

    # 2) _mark_pending_signin 중 I/O 오류(PermissionError)가 나도 register 가 저장되지 않고 새 폴더를 되돌린다
    orig_mark = store._mark_pending_signin
    monkeypatch.setattr(store, "_mark_pending_signin", lambda aid: (_ for _ in ()).throw(PermissionError("readonly pending")))
    with pytest.raises(PermissionError):
        store.register("claude", {"id": "claude-atomic-io", "label": "Atomic IO", "config_dir": str(new_folder)})
    assert roster.get_agent("claude-atomic-io") is None
    assert not new_folder.exists()
    monkeypatch.setattr(store, "_mark_pending_signin", orig_mark)

    # 3) relink 도 .pending 표지 정리가 실패(I/O 오류 또는 링크)하면 원래 계정 폴더와 대기 상태를 그대로 보존한다
    src_dir = world / "claude-relink-atomic-src"
    dst_dir = world / "claude-relink-atomic-dst"
    src_dir.mkdir(parents=True, exist_ok=True)
    dst_dir.mkdir(parents=True, exist_ok=True)
    store.register("claude", {"id": "claude-relink-atomic", "label": "Relink Atomic", "config_dir": str(src_dir)})
    assert store.is_pending_signin("claude-relink-atomic") is True

    orig_clear = store._clear_pending_signin
    monkeypatch.setattr(store, "_clear_pending_signin", lambda aid: (_ for _ in ()).throw(PermissionError("locked marker")))
    with TestClient(create_app()) as client:
        resp = client.put("/api/agent-catalog/accounts/claude-relink-atomic/config_dir", json={
            "config_dir": str(dst_dir), "existing": True,
        })
        assert resp.status_code == 409
    assert roster.get_agent("claude-relink-atomic")["account"]["config_dir"] == str(src_dir)
    assert store.is_pending_signin("claude-relink-atomic") is True
    monkeypatch.setattr(store, "_clear_pending_signin", orig_clear)

    # 4) 표지 정리 후 roster.save_agent 가 실패하면 대기 표지를 복원하고 원래 등록을 보존한다
    orig_save = roster.save_agent
    monkeypatch.setattr(roster, "save_agent", lambda *a, **kw: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        store.relink("claude-relink-atomic", {"config_dir": str(dst_dir), "existing": True})
    assert roster.get_agent("claude-relink-atomic")["account"]["config_dir"] == str(src_dir)
    assert store.is_pending_signin("claude-relink-atomic") is True
    monkeypatch.setattr(roster, "save_agent", orig_save)


def test_stale_negative_peer_cache_never_promotes_duplicate_pending_slot(world, monkeypatch):
    """기존 계정의 낡은 부정 신원 캐시(logged_in=False)가 남아 있더라도, 대기 슬롯 승격 전에 피어 신원을 fresh 재검증해 중복을 제거한다."""
    from backend.accounts import identity

    keep_dir = world / "claude-stale-neg-keep"
    pend_dir = world / "claude-stale-neg-pend"
    keep_dir.mkdir(parents=True, exist_ok=True)
    pend_dir.mkdir(parents=True, exist_ok=True)

    state = {"keep_logged_in": False, "pend_logged_in": False}

    def fake_status(vendor, exe, folder):
        if vendor != "claude" or folder is None:
            return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
        resolved = Path(folder).resolve()
        if resolved == keep_dir.resolve() and state["keep_logged_in"]:
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"}), stderr="", duration=0.0)
        if resolved == pend_dir.resolve() and state["pend_logged_in"]:
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"}), stderr="", duration=0.0)
        return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)

    monkeypatch.setattr(identity, "_run_status", fake_status)
    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda name: f"/fake/{name}")
    identity.clear_cache()

    store.register("claude", {"id": "claude-neg-keep", "label": "Keep", "config_dir": str(keep_dir), "existing": True})
    # 기존 계정의 부정 상태(logged_in=False)를 60초 캐시에 올려 둔다
    assert identity.status("claude", str(keep_dir), fresh=True)["logged_in"] is False

    store.register("claude", {"id": "claude-neg-pend", "label": "Pend", "config_dir": str(pend_dir)})
    assert store.is_pending_signin("claude-neg-pend") is True

    # 기존 계정은 파일 스탬프 변화 없이(예: OS 키체인 로그인) 로그인되고, 대기 슬롯은 디스크에 로그인 파일이 생긴 상태다
    state["keep_logged_in"] = True
    state["pend_logged_in"] = True
    _seed_vendor_identity("claude", pend_dir, email="owner@example.test")

    outcome = store.enforce_unique_account("claude-neg-pend", fresh=True)
    assert outcome == {
        "duplicate_of": {"id": "claude-neg-keep", "name": "Claude · Keep"},
        "removed": True,
        "disabled": False,
    }
    assert roster.get_agent("claude-neg-pend") is None
    assert roster.get_agent("claude-neg-keep") is not None


def test_strict_inventory_and_roster_delete_reject_linked_registration_paths(world):
    """로스터 · 계정 · 상태 디렉터리나 등록 파일이 링크 · Windows junction 일 때 인벤토리 읽기와 삭제가 모두 fail-closed(409)로 중단하고 외부 파일을 보존한다."""
    import hashlib
    import shutil
    import subprocess

    slot_dir = world / "claude-link-guard-slot"
    _seed_vendor_identity("claude", slot_dir, email="linkguard@example.test")
    store.register("claude", {"id": "claude-link-guard", "label": "Link Guard", "config_dir": str(slot_dir), "existing": True})

    digest = hashlib.sha256(os.fsencode(str(slot_dir.resolve()))).hexdigest()[:16]
    iso_slot = isolation.cli_home_path() / f"claude-account-{digest}-node1"
    iso_slot.mkdir(parents=True, exist_ok=True)
    (iso_slot / "keep.json").write_text("{}\n", encoding="utf-8")

    outside_dir = world / "user-owned-outside-reg"
    outside_dir.mkdir(parents=True, exist_ok=True)
    outside_json = outside_dir / "linked-peer.json"
    atomic_io.write_json(outside_json, {
        "id": "linked-peer", "name": "Outside", "source": "user", "runtime": "cli",
        "engine": {"model_id": "claude-code"},
    })

    # 1) registry/roster 안에 외부 JSON 을 가리키는 심볼릭 링크(지원 시)가 있으면 인벤토리 검사와 해당 ID 삭제 모두 409 로 중단한다
    linked_peer = roster.roster_dir() / "linked-peer.json"
    try:
        os.symlink(outside_json, linked_peer)
    except OSError:
        pass
    else:
        assert roster.agent_path("linked-peer") is None
        with TestClient(create_app()) as client:
            assert client.delete("/api/registry/roster/claude-link-guard").status_code == 409
            assert client.delete("/api/registry/roster/linked-peer").status_code == 409
        assert outside_json.is_file()
        assert iso_slot.exists()
        linked_peer.unlink()

    # 2) config/agent-state 디렉터리가 외부 폴더로의 링크/junction 이면 삭제를 409 로 중단하고 외부 파일을 보존한다
    state_dir = roster.state_root() / "config" / "agent-state"
    outside_state = world / "outside-state-dir"
    outside_state.mkdir(parents=True, exist_ok=True)
    outside_state_file = outside_state / "claude-link-guard.json"
    outside_state_file.write_text('{"keep": true}\n', encoding="utf-8")
    if state_dir.exists():
        shutil.rmtree(state_dir)
    if os.name == "nt":
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(state_dir), str(outside_state)], capture_output=True, text=True)
        assert made.returncode == 0, made.stderr or made.stdout
    else:
        os.symlink(outside_state, state_dir)

    with TestClient(create_app()) as client:
        assert client.delete("/api/registry/roster/claude-link-guard").status_code == 409
    assert roster.get_agent("claude-link-guard") is not None
    assert outside_state_file.read_text(encoding="utf-8") == '{"keep": true}\n'
    if os.name == "nt":
        os.rmdir(state_dir)
    else:
        state_dir.unlink()

    # 3) registry/roster 디렉터리 자체가 외부 폴더로의 링크/junction 이면 agent_path 는 None 이고 삭제는 409 로 중단하며 외부 파일을 보존한다
    roster_d = roster.roster_dir()
    backup_roster = world / "roster-backup"
    shutil.move(str(roster_d), str(backup_roster))
    if os.name == "nt":
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(roster_d), str(outside_dir)], capture_output=True, text=True)
        assert made.returncode == 0, made.stderr or made.stdout
    else:
        os.symlink(outside_dir, roster_d)

    assert roster.agent_path("linked-peer") is None
    with TestClient(create_app()) as client:
        assert client.delete("/api/registry/roster/linked-peer").status_code == 409
        assert client.delete("/api/registry/roster/claude-link-guard").status_code == 409
    assert outside_json.is_file()
    assert iso_slot.exists()

    if os.name == "nt":
        os.rmdir(roster_d)
    else:
        roster_d.unlink()
    shutil.move(str(backup_roster), str(roster_d))

    # 4) 정상 디렉터리로 되돌리면 삭제가 성공한다
    with TestClient(create_app()) as client:
        assert client.delete("/api/registry/roster/claude-link-guard").status_code == 200
    assert roster.get_agent("claude-link-guard") is None
    assert not iso_slot.exists()


def test_write_boundary_uses_fresh_identity_for_stale_negative_and_stale_positive_caches(world, monkeypatch):
    """register · relink · roster.save_agent 쓰기 경계는 낡은 부정/긍정 캐시를 모두 비우고 최신 신원으로 대조한다."""
    from backend import repository_edit
    from backend.accounts import identity

    keep_dir = world / "claude-wb-keep"
    cand_dir = world / "claude-wb-cand"
    relink_src = world / "claude-wb-relink-src"
    keep_dir.mkdir(parents=True, exist_ok=True)
    cand_dir.mkdir(parents=True, exist_ok=True)
    relink_src.mkdir(parents=True, exist_ok=True)

    # 각 폴더의 공식 상태가 파일 스탬프 변화 없이(OS 키체인 등) 바뀐다고 가정한다
    live: dict[Path, dict] = {
        keep_dir.resolve(): {"loggedIn": False},
        cand_dir.resolve(): {"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"},
        relink_src.resolve(): {"loggedIn": True, "authMethod": "claude.ai", "email": "other@example.test"},
    }

    def fake_status(vendor, exe, folder):
        if vendor != "claude" or folder is None:
            return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
        payload = live.get(Path(folder).resolve(), {"loggedIn": False})
        return ProcResult(returncode=0 if payload.get("loggedIn") else 1, stdout=json.dumps(payload), stderr="", duration=0.0)

    monkeypatch.setattr(identity, "_run_status", fake_status)
    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda name: f"/fake/{name}")
    identity.clear_cache()

    store.register("claude", {"id": "claude-wb-keep", "label": "WB Keep", "config_dir": str(keep_dir), "existing": True})
    store.register("claude", {"id": "claude-wb-src", "label": "WB Src", "config_dir": str(relink_src), "existing": True})
    # keep_dir 의 낡은 부정 캐시(logged_in=False)를 채운 뒤 실제 상태를 owner@example.test 로 바꾼다
    assert identity.status("claude", str(keep_dir), fresh=True)["logged_in"] is False
    live[keep_dir.resolve()] = {"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"}

    # 1) Stale negative: register(existing=True) · relink · roster.save_agent(enable) 모두 최신 신원으로 중복 차단한다
    with pytest.raises(store.DuplicateAccountError):
        store.register("claude", {"id": "claude-wb-dup", "label": "WB Dup", "config_dir": str(cand_dir), "existing": True})
    assert roster.get_agent("claude-wb-dup") is None

    with pytest.raises(store.DuplicateAccountError):
        store.relink("claude-wb-src", {"config_dir": str(cand_dir), "existing": True})
    assert roster.get_agent("claude-wb-src")["account"]["config_dir"] == str(relink_src)

    base_claude = roster.get_agent("claude")
    disabled_dup = {
        **base_claude,
        "id": "claude-wb-disabled",
        "name": "WB Disabled",
        "source": "user",
        "enabled": False,
        "engine": {**base_claude["engine"], "env": {"CLAUDE_CONFIG_DIR": str(cand_dir)}},
    }
    disabled_dup.pop("account", None)
    saved_off = roster.save_agent(disabled_dup, base_version=repository_edit.NEW_DOCUMENT_VERSION)
    with pytest.raises(store.DuplicateAccountError):
        roster.save_agent({**saved_off, "enabled": True}, base_version=repository_edit.version_of(saved_off))
    assert roster.get_agent("claude-wb-disabled")["enabled"] is False
    roster.delete_agent("claude-wb-disabled")

    # 2) Stale positive: keep_dir 캐시에 owner@example.test 가 남아 있지만 실제로는 distinct@example.test 로 바뀌었다
    assert identity.status("claude", str(keep_dir), fresh=True)["email"] == "owner@example.test"
    live[keep_dir.resolve()] = {"loggedIn": True, "authMethod": "claude.ai", "email": "distinct@example.test"}

    # register(existing=True) 가 낡은 긍정 캐시에 막히지 않고 성공한다
    ok_reg = store.register("claude", {"id": "claude-wb-ok", "label": "WB Ok", "config_dir": str(cand_dir), "existing": True})
    assert ok_reg["id"] == "claude-wb-ok"
    roster.delete_agent("claude-wb-ok")

    # relink 도 낡은 긍정 캐시에 막히지 않고 성공한다
    live[keep_dir.resolve()] = {"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"}
    identity.invalidate("claude", str(keep_dir))
    assert identity.status("claude", str(keep_dir), fresh=True)["email"] == "owner@example.test"
    live[keep_dir.resolve()] = {"loggedIn": False}
    moved = store.relink("claude-wb-src", {"config_dir": str(cand_dir), "existing": True})
    assert moved["account"]["config_dir"] == str(cand_dir)


def test_inconclusive_peer_lookup_does_not_promote_pending_slot(world, monkeypatch):
    """활성 피어의 신원 조회가 일시적으로 실패하거나(unavailable) 미확정(logged_in=True 이나 이메일 없음)이면 대기 슬롯을 조기 승격하지 않는다."""
    from backend.accounts import identity

    keep_dir = world / "claude-inc-keep"
    pend_dir = world / "claude-inc-pend"
    keep_dir.mkdir(parents=True, exist_ok=True)
    pend_dir.mkdir(parents=True, exist_ok=True)

    mode = {"keep": "signed_out", "pend_signed_in": False}

    def fake_status(vendor, exe, folder):
        if vendor != "claude" or folder is None:
            return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
        resolved = Path(folder).resolve()
        if resolved == pend_dir.resolve():
            if not mode["pend_signed_in"]:
                return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"}), stderr="", duration=0.0)
        if resolved == keep_dir.resolve():
            if mode["keep"] == "unavailable":
                raise OSError("temporary cli timeout")
            if mode["keep"] == "no_email":
                return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai"}), stderr="", duration=0.0)
            if mode["keep"] == "same":
                return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"}), stderr="", duration=0.0)
            if mode["keep"] == "different":
                return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "other@example.test"}), stderr="", duration=0.0)
        return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)

    monkeypatch.setattr(identity, "_run_status", fake_status)
    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda name: f"/fake/{name}")
    identity.clear_cache()

    store.register("claude", {"id": "claude-inc-keep", "label": "Inc Keep", "config_dir": str(keep_dir), "existing": True})
    store.register("claude", {"id": "claude-inc-pend", "label": "Inc Pend", "config_dir": str(pend_dir)})
    assert store.is_pending_signin("claude-inc-pend") is True
    mode["pend_signed_in"] = True
    mode["keep"] = "unavailable"
    identity.clear_cache()

    # 1) 피어 조회 실패(unavailable) -> 중복으로 오판하지도, 확정 계정으로 조기 승격하지도 않으며 unverified 를 돌려준다
    assert store.enforce_unique_account("claude-inc-pend", fresh=True) == {
        "duplicate_of": None,
        "removed": False,
        "disabled": False,
        "unverified": True,
    }
    assert roster.get_agent("claude-inc-pend") is not None
    assert store.is_pending_signin("claude-inc-pend") is True

    # 2) 피어가 logged_in=True 이지만 신원 열쇠가 비어 있어 미확정(inconclusive) -> 역시 조기 승격하지 않는다
    mode["keep"] = "no_email"
    assert store.enforce_unique_account("claude-inc-pend", fresh=True) == {
        "duplicate_of": None,
        "removed": False,
        "disabled": False,
        "unverified": True,
    }
    assert store.is_pending_signin("claude-inc-pend") is True

    # 3) 피어가 복구돼 같은 이메일임이 확인되면 대기 슬롯이 그대로 남아 있었으므로 정상 제거된다
    mode["keep"] = "same"
    outcome = store.enforce_unique_account("claude-inc-pend", fresh=True)
    assert outcome == {
        "duplicate_of": {"id": "claude-inc-keep", "name": "Claude · Inc Keep"},
        "removed": True,
        "disabled": False,
    }
    assert roster.get_agent("claude-inc-pend") is None
    assert roster.get_agent("claude-inc-keep") is not None

    # 4) 반대로 모든 피어가 확정적으로 다른 신원(different)이면 대기 슬롯이 정상 승격된다
    pend_dir_2 = world / "claude-inc-pend-2"
    pend_dir_2.mkdir(parents=True, exist_ok=True)
    mode["keep"] = "different"
    store.register("claude", {"id": "claude-inc-pend-2", "label": "Inc Pend 2", "config_dir": str(pend_dir_2)})
    assert store.is_pending_signin("claude-inc-pend-2") is True
    # fake_status 에서 pend_dir_2 도 owner@example.test 로 응답하게 추가
    orig_fake = fake_status

    def fake_status_2(vendor, exe, folder):
        if vendor == "claude" and folder is not None and Path(folder).resolve() == pend_dir_2.resolve():
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"}), stderr="", duration=0.0)
        return orig_fake(vendor, exe, folder)

    monkeypatch.setattr(identity, "_run_status", fake_status_2)
    _seed_vendor_identity("claude", pend_dir_2, email="owner@example.test")
    assert store.enforce_unique_account("claude-inc-pend-2", fresh=True) is None
    assert store.is_pending_signin("claude-inc-pend-2") is False


def test_failed_delete_restores_pending_marker_and_billing_declaration(world, monkeypatch):
    """등록 파일 unlink 가 실패하면(Windows 파일 잠금 등) 미리 제거한 대기 표지와 과금 선언을 복원해 슬롯 분류가 틀어지지 않게 한다."""
    from backend import repository_edit

    # 1) 대기 슬롯의 등록 파일 unlink 가 FileBusy 로 실패하면 대기 표지가 복원된다
    pend_dir = world / "claude-del-fail-pend"
    pend_dir.mkdir(parents=True, exist_ok=True)
    store.register("claude", {"id": "claude-del-fail", "label": "Del Fail", "config_dir": str(pend_dir)})
    assert store.is_pending_signin("claude-del-fail") is True
    acct_file = store.path("claude-del-fail")
    assert acct_file is not None

    orig_unlink = atomic_io.unlink

    def fail_manifest_unlink(p, *args, **kwargs):
        if Path(p) == acct_file:
            raise atomic_io.FileBusy("manifest locked")
        return orig_unlink(p, *args, **kwargs)

    monkeypatch.setattr(atomic_io, "unlink", fail_manifest_unlink)
    with pytest.raises(atomic_io.FileBusy):
        roster.delete_agent("claude-del-fail")
    assert roster.get_agent("claude-del-fail") is not None
    assert store.is_pending_signin("claude-del-fail") is True
    monkeypatch.setattr(atomic_io, "unlink", orig_unlink)

    # 2) 레거시 등록의 로스터 파일 unlink 가 FileBusy 로 실패하면 과금 선언도 복원된다
    base_claude = roster.get_agent("claude")
    legacy_dir = world / "claude-del-fail-legacy"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    legacy_doc = {
        **base_claude,
        "id": "claude-del-fail-legacy",
        "name": "Del Fail Legacy",
        "source": "user",
        "enabled": True,
        "engine": {**base_claude["engine"], "env": {"CLAUDE_CONFIG_DIR": str(legacy_dir)}},
    }
    legacy_doc.pop("account", None)
    roster.save_agent(legacy_doc, base_version=repository_edit.NEW_DOCUMENT_VERSION)
    store.declare_billing("claude-del-fail-legacy", "subscription")
    roster_file = roster.agent_path("claude-del-fail-legacy")
    assert roster_file is not None

    def fail_roster_unlink(p, *args, **kwargs):
        if Path(p) == roster_file:
            raise atomic_io.FileBusy("roster locked")
        return orig_unlink(p, *args, **kwargs)

    monkeypatch.setattr(atomic_io, "unlink", fail_roster_unlink)
    with pytest.raises(atomic_io.FileBusy):
        roster.delete_agent("claude-del-fail-legacy")
    assert roster.get_agent("claude-del-fail-legacy") is not None
    assert store.declaration("claude-del-fail-legacy") == {"id": "claude-del-fail-legacy", "billing": "subscription"}
    monkeypatch.setattr(atomic_io, "unlink", orig_unlink)

    # 3) clear_pending_signin 이 clear_billing_declaration 이후에 실패해도 과금 선언이 복원된다
    store._mark_pending_signin("claude-del-fail-legacy")
    orig_clear_pending = store.clear_pending_signin
    monkeypatch.setattr(store, "clear_pending_signin", lambda aid: (_ for _ in ()).throw(PermissionError("pending locked")))
    with pytest.raises(roster.AgentNotDeleted):
        roster.delete_agent("claude-del-fail-legacy")
    assert roster.get_agent("claude-del-fail-legacy") is not None
    assert store.declaration("claude-del-fail-legacy") == {"id": "claude-del-fail-legacy", "billing": "subscription"}
    assert store.is_pending_signin("claude-del-fail-legacy") is True
    monkeypatch.setattr(store, "clear_pending_signin", orig_clear_pending)

    # 4) agent-state 파일 unlink 가 실패하면 등록 파일이 지워지지 않고 재시도가 가능하며,
    #    반대로 등록 파일 unlink 가 실패하면 미리 지운 agent-state 파일 내용도 그대로 복원된다
    st_path = roster.state_path("claude-del-fail-legacy")
    assert st_path is not None
    atomic_io.write_json(st_path, {"enabled": True, "last_probe": {"ok": True}})

    def fail_state_unlink(p, *args, **kwargs):
        if Path(p) == st_path:
            raise atomic_io.FileBusy("state locked")
        return orig_unlink(p, *args, **kwargs)

    monkeypatch.setattr(atomic_io, "unlink", fail_state_unlink)
    with pytest.raises(roster.AgentNotDeleted):
        roster.delete_agent("claude-del-fail-legacy")
    assert roster.get_agent("claude-del-fail-legacy") is not None
    assert st_path.is_file()
    assert store.declaration("claude-del-fail-legacy") == {"id": "claude-del-fail-legacy", "billing": "subscription"}
    monkeypatch.setattr(atomic_io, "unlink", orig_unlink)

    monkeypatch.setattr(atomic_io, "unlink", fail_roster_unlink)
    with pytest.raises(atomic_io.FileBusy):
        roster.delete_agent("claude-del-fail-legacy")
    assert roster.get_agent("claude-del-fail-legacy") is not None
    assert st_path.is_file() and json.loads(st_path.read_text(encoding="utf-8")) == {"enabled": True, "last_probe": {"ok": True}}
    assert store.declaration("claude-del-fail-legacy") == {"id": "claude-del-fail-legacy", "billing": "subscription"}
    assert store.is_pending_signin("claude-del-fail-legacy") is True
    monkeypatch.setattr(atomic_io, "unlink", orig_unlink)

    # 5) 자동 중복 제거 경로(enforce_unique_account)에서도 delete_agent 가 FileBusy 를 내면 500 대신 비활성화 폴백으로 처리한다
    from backend.accounts import identity

    _enable_claude_official_status(monkeypatch)
    keep_dir = world / "claude-busy-keep"
    _seed_vendor_identity("claude", keep_dir, email="busy@example.test")
    identity.clear_cache()
    store.register("claude", {"id": "claude-busy-keep", "label": "Busy Keep", "config_dir": str(keep_dir), "existing": True})
    # 기존 확정 계정이 연결된 뒤 대기 슬롯에 같은 계정으로 로그인됐다고 가정한다
    _seed_vendor_identity("claude", pend_dir, email="busy@example.test")
    identity.clear_cache()

    monkeypatch.setattr(atomic_io, "unlink", fail_manifest_unlink)
    outcome = store.enforce_unique_account("claude-del-fail", fresh=True)
    monkeypatch.setattr(atomic_io, "unlink", orig_unlink)
    assert outcome == {
        "duplicate_of": {"id": "claude-busy-keep", "name": "Claude · Busy Keep"},
        "removed": False,
        "disabled": True,
        "removal_failed": True,
    }
    assert roster.get_agent("claude-del-fail")["enabled"] is False
    assert store.is_pending_signin("claude-del-fail") is True


def test_cleanup_isolated_storage_rejects_linked_ancestor_above_cli_home(world, monkeypatch):
    """NABLA_CLI_HOME 의 조상 디렉터리에 링크 · Windows junction 이 있으면(Windows 및 POSIX /tmp · /var 포함) 격리 홈 정리를 fail-closed 로 중단한다."""
    import hashlib
    import subprocess

    slot_dir = world / "claude-anc-slot"
    _seed_vendor_identity("claude", slot_dir, email="anclink@example.test")
    store.register("claude", {"id": "claude-anc-link", "label": "Anc Link", "config_dir": str(slot_dir), "existing": True})

    digest = hashlib.sha256(os.fsencode(str(slot_dir.resolve()))).hexdigest()[:16]
    outside_root = world / "outside-user-root"
    outside_slot = outside_root / "isolated" / f"claude-account-{digest}-node1"
    outside_slot.mkdir(parents=True, exist_ok=True)
    outside_sentinel = outside_slot / "user-sentinel.txt"
    outside_sentinel.write_text("keep-me\n", encoding="utf-8")

    linked_parent = world / "linked-parent"
    if os.name == "nt":
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(linked_parent), str(outside_root)], capture_output=True, text=True)
        assert made.returncode == 0, made.stderr or made.stdout
    else:
        os.symlink(outside_root, linked_parent)

    monkeypatch.setenv("NABLA_CLI_HOME", str(linked_parent / "isolated"))
    try:
        with TestClient(create_app()) as client:
            resp = client.delete("/api/registry/roster/claude-anc-link")
            assert resp.status_code == 409
        assert roster.get_agent("claude-anc-link") is not None
        assert outside_sentinel.read_text(encoding="utf-8") == "keep-me\n"
    finally:
        if os.name == "nt":
            os.rmdir(linked_parent)
        else:
            linked_parent.unlink()

    # POSIX(Linux) 에서 /tmp · /var · /etc 가 심볼릭 링크일 때도 예외 없이 fail-closed 로 거절한다
    import sys as _sys
    from pathlib import PurePosixPath

    class _FakePosixPath:
        def __init__(self, raw: str):
            self._p = PurePosixPath(raw)
        @property
        def name(self) -> str:
            return self._p.name
        @property
        def parent(self):
            return _FakePosixPath(str(self._p.parent))
        @property
        def parents(self):
            return tuple(_FakePosixPath(str(x)) for x in self._p.parents)
        def is_absolute(self) -> bool:
            return True
        def __str__(self) -> str:
            return str(self._p)
        def __eq__(self, other) -> bool:
            return isinstance(other, _FakePosixPath) and self._p == other._p

    with monkeypatch.context() as mp:
        mp.setattr(os, "name", "posix")
        mp.setattr(_sys, "platform", "linux")
        mp.setattr(store, "leads_to_network", lambda *a, **kw: False)
        for bad_root in ("/tmp", "/var", "/etc"):
            mp.setattr(os, "lstat", lambda p, _bad=bad_root: types.SimpleNamespace(
                st_mode=stat.S_IFLNK if str(p) == _bad else stat.S_IFDIR, st_file_attributes=0,
            ))
            mp.setattr(store, "_is_reparse_or_link", lambda p, _bad=bad_root: str(p) == _bad)
            with pytest.raises(OSError, match="cannot be a link"):
                store._validate_isolated_storage_root(_FakePosixPath(f"{bad_root}/nabla/.cli-home"))


def test_inconclusive_write_boundary_status_and_uncomparable_key_types(world, monkeypatch):
    """활성 피어 조회가 미확정(unavailable)이거나 비교 불가 열쇠 종류(email 전용 vs subject 전용)만 있으면 쓰기 입구 · 승격 · 상태 응답 모두 확정으로 취급하지 않는다."""
    from backend import repository_edit
    from backend.accounts import identity

    keep_dir = world / "claude-cmp-keep"
    cand_dir = world / "claude-cmp-cand"
    pend_dir = world / "claude-cmp-pend"
    keep_dir.mkdir(parents=True, exist_ok=True)
    cand_dir.mkdir(parents=True, exist_ok=True)
    pend_dir.mkdir(parents=True, exist_ok=True)

    # keep_dir 는 accountUuid 만 있고 emailAddress 가 없는 subject-only 프로필, cand_dir / pend_dir 는 email-only 로 응답한다
    atomic_io.write_json(keep_dir / ".claude.json", {"oauthAccount": {"accountUuid": "uuid-subject-only-1"}})

    mode = {"keep": "subject_only"}

    def fake_status(vendor, exe, folder):
        if vendor != "claude" or folder is None:
            return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)
        resolved = Path(folder).resolve()
        if resolved in (cand_dir.resolve(), pend_dir.resolve()):
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"}), stderr="", duration=0.0)
        if resolved == keep_dir.resolve():
            if mode["keep"] == "unavailable":
                raise OSError("cli timeout")
            if mode["keep"] == "subject_only":
                return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai"}), stderr="", duration=0.0)
            if mode["keep"] == "distinct_email":
                return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "other@example.test"}), stderr="", duration=0.0)
        return ProcResult(returncode=1, stdout=json.dumps({"loggedIn": False}), stderr="", duration=0.0)

    monkeypatch.setattr(identity, "_run_status", fake_status)
    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda name: f"/fake/{name}")
    identity.clear_cache()

    store.register("claude", {"id": "claude-cmp-keep", "label": "Cmp Keep", "config_dir": str(keep_dir), "existing": True})

    # 1) subject-only 피어 vs email-only 신규 계정 -> 공통 열쇠 종류가 없어 쓰기 경계(register · roster.save_agent)가 409 로 거절한다
    with pytest.raises(store.AccountVerificationError):
        store.register("claude", {"id": "claude-cmp-cand", "label": "Cmp Cand", "config_dir": str(cand_dir), "existing": True})
    assert roster.get_agent("claude-cmp-cand") is None

    with TestClient(create_app()) as client:
        resp = client.post("/api/agent-catalog/claude/accounts", json={
            "id": "claude-cmp-cand", "label": "Cmp Cand", "config_dir": str(cand_dir), "existing": True,
        })
        assert resp.status_code == 409

    # 2) 대기 슬롯(email-only)이 subject-only 피어만 있을 때 승격되지 않으며, status?fresh=1 이 uniqueness_verified: False 를 실어 UI 가 로그인을 확정하지 못하게 한다
    empty_pend = world / "claude-cmp-pend-empty"
    empty_pend.mkdir(parents=True, exist_ok=True)
    # 등록 시에는 로그아웃 상태(빈 슬롯)로 만든 뒤 pend_dir 의 fake_status 로 전환한다
    store.register("claude", {"id": "claude-cmp-pend", "label": "Cmp Pend", "config_dir": str(empty_pend)})
    assert store.is_pending_signin("claude-cmp-pend") is True

    # 이제 빈 슬롯이 email-only 로 로그인됐다고 가정한다
    orig_fake = fake_status

    def fake_status_with_pend(vendor, exe, folder):
        if vendor == "claude" and folder is not None and Path(folder).resolve() == empty_pend.resolve():
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "owner@example.test"}), stderr="", duration=0.0)
        return orig_fake(vendor, exe, folder)

    monkeypatch.setattr(identity, "_run_status", fake_status_with_pend)
    identity.clear_cache()

    with TestClient(create_app()) as client:
        st = client.get("/api/registry/roster/claude-cmp-pend/status?fresh=1")
        assert st.status_code == 200
        body = st.json()
        assert body["logged_in"] is None
        assert body["uniqueness_verified"] is False
        assert body["readiness"]["state"] != "ready"
        assert "duplicate_of" not in body
    assert store.is_pending_signin("claude-cmp-pend") is True

    # 3) 피어가 unavailable 일 때도 status?fresh=1 이 uniqueness_verified: False 를 내고 대기 슬롯을 승격하지 않는다
    mode["keep"] = "unavailable"
    identity.clear_cache()
    with TestClient(create_app()) as client:
        st2 = client.get("/api/registry/roster/claude-cmp-pend/status?fresh=1")
        assert st2.status_code == 200
        assert st2.json()["uniqueness_verified"] is False
    assert store.is_pending_signin("claude-cmp-pend") is True

    # 4) 피어가 확정적으로 다른 이메일(distinct_email)을 보고하면 비로소 승격되고 status?fresh=1 이 uniqueness_verified: False 없이 성공을 확인한다
    mode["keep"] = "distinct_email"
    atomic_io.write_json(keep_dir / ".claude.json", {"oauthAccount": {"emailAddress": "other@example.test", "accountUuid": "uuid-subject-only-1"}})
    identity.clear_cache()
    with TestClient(create_app()) as client:
        st3 = client.get("/api/registry/roster/claude-cmp-pend/status?fresh=1")
        assert st3.status_code == 200
        body3 = st3.json()
        assert body3["logged_in"] is True
        assert body3.get("uniqueness_verified") is not False
    assert store.is_pending_signin("claude-cmp-pend") is False

    # 같은 조건에서 서로 다른 이메일을 가진 제3 폴더의 register(existing=True) 도 정상 허용된다
    third_dir = world / "claude-cmp-third"
    third_dir.mkdir(parents=True, exist_ok=True)
    orig_fake_2 = fake_status_with_pend

    def fake_status_with_third(vendor, exe, folder):
        if vendor == "claude" and folder is not None and Path(folder).resolve() == third_dir.resolve():
            return ProcResult(returncode=0, stdout=json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "third@example.test"}), stderr="", duration=0.0)
        return orig_fake_2(vendor, exe, folder)

    monkeypatch.setattr(identity, "_run_status", fake_status_with_third)
    identity.clear_cache()
    ok = store.register("claude", {"id": "claude-cmp-ok", "label": "Cmp Ok", "config_dir": str(third_dir), "existing": True})
    assert ok["id"] == "claude-cmp-ok"


@pytest.mark.parametrize("vendor", ["claude", "codex"])
@pytest.mark.parametrize("incoming_state", [None, {"logged_in": True}])
@pytest.mark.parametrize("peer_enabled", [True, False])
def test_unverified_incoming_identity_cannot_be_admitted_at_any_write_boundary(
    world, monkeypatch, vendor, incoming_state, peer_enabled,
):
    from backend import repository_edit
    from backend.accounts import identity

    candidate = world / "unverified-candidate"
    candidate.mkdir()
    source = register(world, vendor, "unverified-source")
    store.set_enabled(source["id"], False)
    if not peer_enabled:
        store.set_enabled(vendor, False)
    before = store.path(source["id"]).read_bytes()
    monkeypatch.setattr(identity, "status", lambda *a, **kw: incoming_state)

    with pytest.raises(store.AccountVerificationError):
        store.register(vendor, {"id": "unverified-new", "label": "New",
                                "config_dir": str(candidate), "existing": True})
    assert roster.get_agent("unverified-new") is None
    assert not store.is_pending_signin("unverified-new")

    with pytest.raises(store.AccountVerificationError):
        store.relink(source["id"], {"config_dir": str(candidate), "existing": True})
    with pytest.raises(store.AccountVerificationError):
        store.set_enabled(source["id"], True)
    disabled = roster.get_agent(source["id"])
    with pytest.raises(store.AccountVerificationError):
        roster.save_agent({**disabled, "enabled": True}, base_version=repository_edit.version_of(disabled))
    assert store.path(source["id"]).read_bytes() == before
    assert store.is_pending_signin(source["id"])

    base = roster.get_agent(vendor)
    legacy = {**base, "id": "unverified-direct", "name": "Direct", "enabled": True,
              "engine": {**base["engine"], "env": {store.ENV_NAMES[vendor]: str(candidate)}}}
    with pytest.raises(store.AccountVerificationError):
        roster.save_agent(legacy, base_version=repository_edit.NEW_DOCUMENT_VERSION)
    assert roster.get_agent("unverified-direct") is None

    # 명시적인 로그아웃은 unavailable 과 다르다. 활성 피어를 확인하지 못해도
    # 현재 로그아웃된 등록 자체는 충돌할 신원이 없다.
    monkeypatch.setattr(identity, "status", lambda v, folder=None, **kw: (
        {"logged_in": False} if folder in (str(candidate), source["account"]["config_dir"]) else None
    ))
    assert store.register(vendor, {"id": "unverified-new", "label": "New",
                                   "config_dir": str(candidate), "existing": True})["id"] == "unverified-new"
    store.set_enabled(source["id"], True)
    assert roster.get_agent(source["id"])["enabled"] is True


@pytest.mark.parametrize("target_disabled", [False, True])
@pytest.mark.parametrize("peer_pending", [False, True])
def test_inconclusive_peer_revalidation_never_confirms_an_established_account(
    world, monkeypatch, target_disabled, peer_pending,
):
    from backend import roster_api
    from backend.accounts import identity

    target_dir, peer_dir = world / "verify-target", world / "verify-peer"
    target_dir.mkdir()
    peer_dir.mkdir()
    target = store.register("claude", {"id": "verify-target", "label": "Target",
                                        "config_dir": str(target_dir), "existing": True})
    store.register("claude", {"id": "verify-peer", "label": "Peer",
                             "config_dir": str(peer_dir), "existing": not peer_pending})
    if target_disabled:
        store.set_enabled(target["id"], False)
    live = {"peer": "target@example.test"}

    def fake_status(vendor, exe, folder):
        if folder == target_dir:
            payload = {"loggedIn": True, "authMethod": "claude.ai", "email": "target@example.test"}
        elif folder == peer_dir:
            if live["peer"] is None:
                raise OSError("provider unavailable")
            payload = {"loggedIn": True, "authMethod": "claude.ai", "email": live["peer"]}
        else:
            payload = {"loggedIn": False}
        return ProcResult(returncode=0 if payload["loggedIn"] else 1, stdout=json.dumps(payload),
                          stderr="", duration=0.0)

    monkeypatch.setattr(identity, "_run_status", fake_status)
    identity.clear_cache()
    # 낡은 긍정 캐시가 남아도 피어의 fresh 재검증이 실패하면 삭제/비활성화/확인하지 않는다.
    assert identity.status("claude", str(peer_dir))["logged_in"] is True
    live["peer"] = None
    doc = roster.get_agent(target["id"])
    status = roster_api.agent_status(doc, fresh=True)
    assert status["uniqueness_verified"] is False
    assert status["logged_in"] is None
    assert status["readiness"]["state"] != "ready"
    assert "duplicate_of" not in status
    assert roster.get_agent("verify-peer") is not None
    assert roster.get_agent("verify-target")["enabled"] is not target_disabled

    cached = roster_api.agent_status(doc, cached_only=True)
    assert cached["uniqueness_verified"] is False
    assert cached["readiness"]["state"] != "ready"

    live["peer"] = "distinct@example.test"
    identity.clear_cache()
    recovered = roster_api.agent_status(doc, fresh=True)
    assert recovered["logged_in"] is True
    assert recovered.get("uniqueness_verified") is not False


@pytest.mark.parametrize("partial", ["pending", "billing", "state"])
def test_delete_rollback_failure_is_explicit_and_other_settings_are_restored(world, monkeypatch, partial):
    from backend import chat_engine, chat_yolo, repository_edit

    aid = "rollback-test"
    folder = world / aid
    folder.mkdir()
    base = roster.get_agent("claude")
    doc = roster.save_agent({**base, "id": aid, "name": "Rollback",
                            "engine": {**base["engine"], "env": {"CLAUDE_CONFIG_DIR": str(folder)}}},
                           base_version=repository_edit.NEW_DOCUMENT_VERSION)
    manifest = roster.agent_path(aid)
    store._mark_pending_signin(aid)
    store.declare_billing(aid, "subscription")
    state = roster.state_path(aid)
    atomic_io.write_json(state, {"enabled": True})
    chat_engine.write_setting(aid, enabled=True, delegatable=True, ceiling="edits")
    chat_yolo.set_enabled(aid, True)
    storage.save_app_settings({"chat_defaults": {"agent": aid}})
    original_unlink = atomic_io.unlink

    def fail_manifest(p, *args, **kwargs):
        if p == manifest:
            raise atomic_io.FileBusy("locked")
        return original_unlink(p, *args, **kwargs)

    def fail_restore(*args, **kwargs):
        raise OSError("restore failed")

    monkeypatch.setattr(atomic_io, "unlink", fail_manifest)
    if partial == "pending":
        monkeypatch.setattr(store, "_mark_pending_signin", fail_restore)
    elif partial == "billing":
        monkeypatch.setattr(store, "declare_billing", fail_restore)
    else:
        original_write = atomic_io.write_bytes

        def fail_state_restore(p, *args, **kwargs):
            if p == state:
                raise OSError("state restore failed")
            return original_write(p, *args, **kwargs)

        monkeypatch.setattr(atomic_io, "write_bytes", fail_state_restore)

    with pytest.raises(roster.AgentDeleteIncomplete, match="some settings could not be restored"):
        roster.delete_agent(aid)
    assert roster.get_agent(aid)["id"] == doc["id"]
    if partial != "pending":
        assert store.is_pending_signin(aid)
    if partial != "billing":
        assert store.declaration(aid)["billing"] == "subscription"
    if partial != "state":
        assert state.is_file()
    assert chat_engine.read_settings()[aid] == {"enabled": True, "delegatable": True, "ceiling": "edits"}
    assert chat_yolo.enabled(aid)
    assert storage.app_settings()["chat_defaults"]["agent"] == aid


@pytest.mark.parametrize("failure", [
    "chat_switch", "chat_default", "account_cleanup", "account_cache", "after_unlink", "corrupt_chat_switch",
    "after_chat_switch", "after_chat_default", "after_engine_setting", "after_pending",
])
def test_delete_distinguishes_precommit_and_postcommit_failures(world, monkeypatch, failure):
    from backend import chat_engine, chat_yolo

    aid = "delete-phase-test"
    doc = register(world, "claude", aid)
    chat_engine.write_setting(aid, enabled=True, delegatable=True, ceiling="edits")
    chat_yolo.set_enabled(aid, True)
    storage.save_app_settings({"chat_defaults": {"agent": aid}})

    def fail(*args, **kwargs):
        raise OSError("synthetic cleanup failure")

    if failure == "chat_switch":
        monkeypatch.setattr(chat_yolo, "forget", fail)
    elif failure == "chat_default":
        monkeypatch.setattr(storage, "save_app_settings", fail)
    elif failure == "account_cleanup":
        monkeypatch.setattr(store, "finish_deleted_account", fail)
    elif failure == "account_cache":
        monkeypatch.setattr(usage, "_invalidate_account_cache", fail)
    elif failure == "corrupt_chat_switch":
        chat_yolo._path(None).write_text("{broken", encoding="utf-8")
    elif failure == "after_chat_switch":
        forget = chat_yolo.forget

        def fail_after_switch(*args, **kwargs):
            forget(*args, **kwargs)
            fail()

        monkeypatch.setattr(chat_yolo, "forget", fail_after_switch)
    elif failure == "after_chat_default":
        save = storage.save_app_settings

        def fail_after_default(patch):
            result = save(patch)
            if patch.get("chat_defaults", {}).get("agent") is None:
                fail()
            return result

        monkeypatch.setattr(storage, "save_app_settings", fail_after_default)
    elif failure == "after_engine_setting":
        forget_engine = chat_engine.forget_setting

        def fail_after_engine(*args, **kwargs):
            forget_engine(*args, **kwargs)
            fail()

        monkeypatch.setattr(chat_engine, "forget_setting", fail_after_engine)
    elif failure == "after_pending":
        clear = store.clear_pending_signin

        def fail_after_pending(*args, **kwargs):
            clear(*args, **kwargs)
            fail()

        monkeypatch.setattr(store, "clear_pending_signin", fail_after_pending)
    else:
        unlink = atomic_io.unlink

        def fail_after_unlink(p, *args, **kwargs):
            unlink(p, *args, **kwargs)
            if p == store.path(aid):
                raise OSError("unlink completed but wrapper failed")

        monkeypatch.setattr(atomic_io, "unlink", fail_after_unlink)

    with TestClient(create_app()) as client:
        response = client.delete(f"/api/registry/roster/{aid}")
    if failure in ("chat_switch", "chat_default", "corrupt_chat_switch", "after_chat_switch",
                   "after_chat_default", "after_engine_setting", "after_pending"):
        assert response.status_code == 409
        assert roster.get_agent(aid) == doc
        assert store.is_pending_signin(aid)
        assert chat_engine.read_settings()[aid]["enabled"] is True
        if failure == "corrupt_chat_switch":
            assert chat_yolo._path(None).read_text(encoding="utf-8") == "{broken"
        else:
            assert chat_yolo.enabled(aid)
        assert storage.app_settings()["chat_defaults"]["agent"] == aid
    else:
        assert response.status_code == 200
        assert response.json() == {"deleted": True, "id": aid, "cleanup_pending": True}
        assert roster.get_agent(aid) is None
        assert not store.is_pending_signin(aid)
        assert aid not in chat_engine.read_settings()
        assert not chat_yolo.enabled(aid)
        assert storage.app_settings()["chat_defaults"]["agent"] is None


@pytest.mark.parametrize("check_keeper", [False, True])
def test_duplicate_removal_never_resaves_a_committed_deleted_registration(world, monkeypatch, check_keeper):
    from backend.accounts import identity

    keeper_dir = world / "delete-keeper"
    _seed_vendor_identity("claude", keeper_dir, email="owner@example.test")
    _enable_claude_official_status(monkeypatch)
    store.register("claude", {"id": "delete-keeper", "label": "Keeper",
                              "config_dir": str(keeper_dir), "existing": True})
    pending = register(world, "claude", "delete-pending")
    _seed_vendor_identity("claude", world / pending["id"], email="owner@example.test")
    identity.clear_cache()

    def fail_cleanup(*args, **kwargs):
        raise OSError("post-commit failure")

    monkeypatch.setattr(store, "finish_deleted_account", fail_cleanup)
    original_save = roster.save_agent

    def no_resave(doc, *args, **kwargs):
        assert doc["id"] != pending["id"], "a removed registration must not be saved again"
        return original_save(doc, *args, **kwargs)

    monkeypatch.setattr(roster, "save_agent", no_resave)
    outcome = store.enforce_unique_account("delete-keeper" if check_keeper else pending["id"], fresh=True)
    assert roster.get_agent(pending["id"]) is None
    recent = store.recent_duplicate_outcome(pending["id"])
    assert recent["removed"] is True and recent["disabled"] is False and recent["cleanup_pending"] is True
    assert "removal_failed" not in recent
    if not check_keeper:
        assert outcome == recent
    with TestClient(create_app()) as client:
        response = client.get(f"/api/registry/roster/{pending['id']}/status?fresh=1")
    assert response.status_code == 200
    assert response.json()["duplicate_removed"] is True
    assert response.json()["cleanup_pending"] is True
    assert "duplicate_removal_failed" not in response.json()


def test_unavailable_third_peer_keeps_surviving_duplicate_slot_pending(world, monkeypatch):
    from backend.accounts import identity

    other_dir = world / "other-peer"
    other_dir.mkdir()
    store.register("claude", {"id": "other-peer", "label": "Other",
                             "config_dir": str(other_dir), "existing": True})
    first = register(world, "claude", "first-slot")
    second = register(world, "claude", "second-slot")
    for slot in (first, second):
        _seed_vendor_identity("claude", Path(slot["account"]["config_dir"]), email="same@example.test")

    def fake_status(vendor, folder=None, **kwargs):
        if folder == str(other_dir):
            return None
        if folder in (first["account"]["config_dir"], second["account"]["config_dir"]):
            return {"logged_in": True, "email": "same@example.test", "auth_method": "claude.ai"}
        return {"logged_in": False}

    monkeypatch.setattr(identity, "status", fake_status)
    outcome = store.enforce_unique_account(first["id"], fresh=True)
    # 두 슬롯 모두 대기 중이면 먼저 등록한 슬롯을 남기되 아직 승격하지 않는다.
    assert outcome["unverified"] is True
    assert roster.get_agent(second["id"]) is None
    assert store.recent_duplicate_outcome(second["id"])["removed"] is True
    assert store.is_pending_signin(first["id"])
    assert store.enforce_unique_account(first["id"], fresh=True)["unverified"] is True


@pytest.mark.parametrize("malformed", ["opaque", "no_expiry", "invalid_expiry"])
def test_kimi_unreadable_identity_is_not_a_signed_out_account(world, malformed):
    folder = world / "kimi-unverified"
    cfg = folder / "credentials" / "kimi-code.json"
    claims = {"sub": "subject"}
    if malformed == "invalid_expiry":
        claims["exp"] = "unknown"
    atomic_io.write_json(cfg, {"access_token": "synthetic-opaque" if malformed == "opaque" else _fake_jwt(claims)})
    with pytest.raises(store.AccountVerificationError):
        store.register("kimi", {"id": "kimi-unverified", "label": "Unverified",
                               "config_dir": str(folder), "existing": True})
    assert roster.get_agent("kimi-unverified") is None


@pytest.mark.parametrize("failure", ["manifest", "settings", "native_switch", "unexpected_settings"])
def test_precommit_delete_failure_keeps_isolated_files_and_login_session(world, monkeypatch, failure):
    import hashlib
    from backend import chat_engines
    from backend.terminal import registry as terminal_registry

    aid = "precommit-storage"
    doc = register(world, "claude", aid)
    digest = hashlib.sha256(os.fsencode(str(Path(doc["account"]["config_dir"]).resolve()))).hexdigest()[:16]
    slot = isolation.cli_home_path() / f"claude-account-{digest}-node1"
    slot.mkdir(parents=True)
    sentinel = slot / "managed.json"
    sentinel.write_bytes(b"keep this file")
    manifest = store.path(aid)
    storage.save_app_settings({"chat_defaults": {"agent": aid}})
    chat_engines.apply_account_switches({chat_engines.hub_instance_id(aid): False})
    closed = []
    monkeypatch.setattr(terminal_registry, "close_login", lambda target: closed.append(target) or 1)

    if failure == "manifest":
        unlink = atomic_io.unlink

        def fail_manifest(p, *args, **kwargs):
            if p == manifest:
                raise atomic_io.FileBusy("manifest busy")
            return unlink(p, *args, **kwargs)

        monkeypatch.setattr(atomic_io, "unlink", fail_manifest)
    elif failure in ("settings", "unexpected_settings"):
        save = storage.save_app_settings

        def fail_setting(patch):
            if patch.get("chat_defaults", {}).get("agent") is None:
                if failure == "unexpected_settings":
                    save(patch)
                    raise RuntimeError("settings write was interrupted")
                raise OSError("settings busy")
            return save(patch)

        monkeypatch.setattr(storage, "save_app_settings", fail_setting)
    else:
        apply = chat_engines.apply_account_switches
        def fail_native(values):
            apply(values)
            if values.get(chat_engines.hub_instance_id(aid)) is None:
                raise OSError("native switch changed but write wrapper failed")
        monkeypatch.setattr(chat_engines, "apply_account_switches", fail_native)

    with TestClient(create_app()) as client:
        response = client.delete(f"/api/registry/roster/{aid}")
    assert response.status_code == 409
    assert roster.get_agent(aid) is not None
    assert sentinel.read_bytes() == b"keep this file"
    assert closed == []
    assert storage.app_settings()["chat_defaults"]["agent"] == aid
    assert chat_engines.read_store()["engines"][chat_engines.hub_instance_id(aid)] == {"enabled": False}


def test_login_session_closure_failure_is_reported_as_committed_partial_cleanup(world, monkeypatch):
    import hashlib
    from backend.terminal import registry as terminal_registry

    aid = "close-failure"
    doc = register(world, "claude", aid)
    digest = hashlib.sha256(os.fsencode(str(Path(doc["account"]["config_dir"]).resolve()))).hexdigest()[:16]
    slot = isolation.cli_home_path() / f"claude-account-{digest}-node1"
    slot.mkdir(parents=True)
    sentinel = slot / "managed.json"
    sentinel.write_bytes(b"keep this file")

    def fail_close(target):
        assert target == aid and roster.get_agent(aid) is None
        raise OSError("login session could not be closed")

    monkeypatch.setattr(terminal_registry, "close_login", fail_close)
    with TestClient(create_app()) as client:
        response = client.delete(f"/api/registry/roster/{aid}")
    assert response.status_code == 200
    assert response.json() == {"deleted": True, "id": aid, "cleanup_pending": True}
    assert roster.get_agent(aid) is None
    assert sentinel.read_bytes() == b"keep this file"


@pytest.mark.parametrize("change", ["delete", "relink"])
def test_login_route_refuses_a_plan_prepared_before_registration_change(world, monkeypatch, change):
    import sys as _sys
    from backend import agent_login, harness_catalog
    from backend.terminal import session as term

    aid = "login-race"
    (world / "home").mkdir(exist_ok=True)
    register(world, "claude", aid)
    planned, release = Event(), Event()
    original_plan = agent_login.plan
    opened = []

    def pause_plan(doc):
        result = original_plan(doc)
        planned.set()
        assert release.wait(10)
        return result

    monkeypatch.setattr(agent_login, "WINDOWS", True)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: _sys.executable)
    monkeypatch.setattr(agent_login, "plan", pause_plan)
    monkeypatch.setattr(term, "open_session", lambda *args, **kwargs: opened.append(1))
    with TestClient(create_app(), base_url="http://localhost:8000", client=("127.0.0.1", 50000)) as client:
        with ThreadPoolExecutor(max_workers=1) as pool:
            login = pool.submit(client.post, f"/api/registry/roster/{aid}/login", json={},
                                headers={"Origin": "http://localhost:5173", "Sec-Fetch-Site": "same-origin"})
            try:
                assert planned.wait(10), f"Login did not prepare; status={login.result(timeout=1).status_code}"
                if change == "delete":
                    assert roster.delete_agent(aid)["deleted"] is True
                else:
                    new_folder = world / "relinked"
                    new_folder.mkdir()
                    store.relink(aid, {"config_dir": str(new_folder), "existing": True})
            finally:
                release.set()
            response = login.result(timeout=10)
    assert response.status_code == (404 if change == "delete" else 409)
    assert opened == []
    assert not any(s.get("login") == aid for s in term.registry.list(include_login=True))


def test_login_open_and_registration_are_one_transaction_with_deletion(world, monkeypatch):
    import sys as _sys
    from backend import agent_login, harness_catalog, repository_edit
    from backend.terminal import session as term

    aid = "login-first"
    (world / "home").mkdir(exist_ok=True)
    register(world, "claude", aid)
    opening, release, deleting = Event(), Event(), Event()
    opened = []

    def pause_open(argv, **kwargs):
        assert kwargs["loop"].is_running()
        opening.set()
        assert release.wait(10)
        session = term.TerminalSession(argv, **kwargs)
        opened.append(term.registry.add(session))
        return session

    def delete():
        deleting.set()
        return roster.delete_agent(aid)

    monkeypatch.setattr(agent_login, "WINDOWS", True)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: _sys.executable)
    monkeypatch.setattr(term, "open_session", pause_open)
    with TestClient(create_app(), base_url="http://localhost:8000", client=("127.0.0.1", 50000)) as client:
        with ThreadPoolExecutor(max_workers=2) as pool:
            login = pool.submit(client.post, f"/api/registry/roster/{aid}/login", json={},
                                headers={"Origin": "http://localhost:5173", "Sec-Fetch-Site": "same-origin"})
            try:
                assert opening.wait(10), f"Login did not open; status={login.result(timeout=1).status_code}"
                # PTY 를 아직 대장에 넣지 않았어도 삭제와 같은 락을 쥐고 있어야 한다.
                lock = repository_edit._locks[os.path.normcase(str(repository_edit._lock_path().resolve()))]
                acquired = lock.acquire(blocking=False)
                if acquired:
                    lock.release()
                assert not acquired
                removal = pool.submit(delete)
                assert deleting.wait(10)
            finally:
                release.set()
            assert login.result(timeout=10).status_code == 200
            assert removal.result(timeout=10)["deleted"] is True
    assert roster.get_agent(aid) is None
    session, = opened
    assert term.registry.get(session.id) is None and session._closed
