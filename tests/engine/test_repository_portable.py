"""형식 판 5가 첨부·기본값을 옮기고 실패한 전체 가져오기를 되돌리는지 시험한다."""
import io
import json
import zipfile

import pytest

from backend import atomic_io, bundle, eval_store, repository_bundle_store as packages, repository_edit, roster, skill_store, storage
from tests.model.test_repository_bundle_store import definition, members
from _optional import needs


@pytest.fixture
def roots(tmp_path, monkeypatch):
    src, dst = tmp_path / "src", tmp_path / "dst"
    def use(path):
        monkeypatch.setenv("NABLA_ROOT", str(path))
        return path
    use(src)
    return src, dst, use


def setup(*, agent=False, mcp=False):
    model = {"id": "test-http", "provider": "test", "interface": "api", "tier": "mid", "submodels": ["test"],
             "api": {"format": "openai_compat", "base_url": "http://localhost:9", "api_key_env": "TEST_KEY", "model": "test"}}
    storage.save_model(model)
    doc = json.loads(members()["evals/answer_check.json"])
    eval_store.save(doc, create=True)
    manifest = definition()
    if mcp:
        manifest["mcpServers"] = {"tools": {"transport": "stdio", "command": "echo", "args": ["tools"], "secret_env": ["TEST_TOOL_TOKEN"]}}
    trust = packages.mcp_hash(manifest) if mcp else None
    row = packages.save(manifest, members(), create=True, confirmed_mcp_hash=trust)
    packages.install(row["id"], base_version=row["base_version"], confirmed_mcp_hash=trust)
    node = {"id": "writer", "kind": "agent", "model": {"id": "test-http"}, "evals": ["answer_check"], "role_prompt": "Write an answer"}
    if agent:
        skill_store.create(members()["skills/clear_writing.md"])
        roster.save_agent({"id": "writer-agent", "name": "Writer", "runtime": "openai_compat", "source": "user", "engine": {"model_id": "test-http"},
                           "harness": {"skills": ["clear_writing.md"], "repository_bundles": ["quality-kit"], "evals": ["answer_check"]}}, base_version=repository_edit.NEW_DOCUMENT_VERSION)
        node = {"id": "writer", "kind": "agent", "agent_ref": "writer-agent", "role_prompt": "Write an answer"}
    else:
        node["repository_bundles"] = ["quality-kit"]
    team = {"meta": {"id": "portable", "name": "Portable", "version": 1, "status": "draft"}, "graph": {"nodes": [node], "edges": [], "final_output": "writer"}, "policy": {}}
    storage.save_structure(team, base_version=repository_edit.NEW_DOCUMENT_VERSION)
    return bundle.build_bundle_zip("portable")


def inspect(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def register_local_agent():
    storage.save_model({"id": "test-http", "provider": "test", "interface": "api", "tier": "mid", "submodels": ["test"],
                        "api": {"format": "openai_compat", "base_url": "http://localhost:9", "api_key_env": "TEST_KEY", "model": "test"}})
    return roster.save_agent({"id": "writer-agent", "name": "Local writer", "runtime": "openai_compat", "source": "user",
                              "description": r"Local writer at C:\Users\bob\bin\writer.exe",
                              "provenance": {"source": "harness-catalog", "origin": r"C:\Users\bob\bin\writer.exe"},
                              "last_probe": {"ok": True, "at": "2026-10-13T14:00:00"},
                              "engine": {"model_id": "test-http"}, "harness": {"effort": "low"}},
                             base_version=repository_edit.NEW_DOCUMENT_VERSION)


@pytest.mark.parametrize("visibility", ["public", "internal"])
def test_legacy_export_keeps_agent_harness_assets_out_of_the_archive(roots, visibility):
    storage.save_model({"id": "test-http", "provider": "test", "interface": "api", "tier": "mid",
                        "submodels": ["test"], "api": {"format": "openai_compat", "base_url": "http://localhost:9",
                                                        "api_key_env": "TEST_KEY", "model": "test"}})
    text = skill_store.compose({"name": "agent_writing", "description": "Agent writing", "when_to_use": "글을 쓸 때",
                               "tools": "None", "title": "Writing", "task": "명료하게 쓴다.",
                               "procedure": "문장을 확인한다.", "checks": "중복 없음.", "visibility": visibility})
    skill_store.create(text)
    skill_store.create(members()["skills/clear_writing.md"])
    storage.save_registry("souls", "agent_persona.md", "# Persona\n에이전트의 개인 지시문\n")
    roster.save_agent({"id": "legacy-agent", "name": "Legacy agent", "runtime": "openai_compat", "source": "user",
                       "engine": {"model_id": "test-http"},
                       "harness": {"skills": ["agent_writing.md"], "soul": "agent_persona.md"}},
                      base_version=repository_edit.NEW_DOCUMENT_VERSION)
    node = {"id": "writer", "kind": "agent", "agent_ref": "legacy-agent", "role_prompt": "Write",
            "skills": ["clear_writing.md"]}
    team = {"meta": {"id": "legacy", "name": "Legacy", "version": 1, "status": "draft"},
            "graph": {"nodes": [node], "edges": [], "final_output": "writer"}, "policy": {}}
    storage.save_structure(team, base_version=repository_edit.NEW_DOCUMENT_VERSION)
    files = inspect(bundle.build_bundle_zip("legacy"))
    assert json.loads(files["manifest.json"])["format_version"] == 1
    assert set(files) == {"manifest.json", "structure.json", "models_required.json", "registry/skills/clear_writing.md"}
    assert json.loads(files["models_required.json"]) == []


@pytest.mark.parametrize("repository_refs", [False, True])
def test_missing_agent_only_blocks_export_of_new_repository_dependencies(roots, repository_refs):
    setup()
    team = storage.get_structure("portable")
    node = team["graph"]["nodes"][0]
    node["pool"] = ["missing-agent"]
    if not repository_refs:
        node.pop("evals")
        node.pop("repository_bundles")
    atomic_io.write_json(storage.structures_dir() / "portable.json", team)
    if repository_refs:
        with pytest.raises(bundle.ExportBlocked, match="missing agent"):
            bundle.build_bundle_zip("portable")
    else:
        assert json.loads(inspect(bundle.build_bundle_zip("portable"))["manifest.json"])["format_version"] == 1


@pytest.mark.parametrize("replace_defaults", [False, True])
def test_format_five_moves_members_and_keeps_agent_defaults_unless_replaced(roots, replace_defaults):
    src, dst, use = roots
    data = setup(agent=True)
    files = inspect(data)
    assert json.loads(files["manifest.json"])["format_version"] == 5
    assets = json.loads(files["repository_assets.json"])
    assert set(assets["agents"]) == {"writer-agent"}
    assert assets["agents"]["writer-agent"] == {"id": "writer-agent", "harness": {
        "skills": ["clear_writing.md"], "evals": ["answer_check"], "repository_bundles": ["quality-kit"]}}
    assert "registry/skills/clear_writing.md" in files
    use(dst)
    original = register_local_agent()
    before = {str(path): path.read_bytes() for path in dst.rglob("*") if path.is_file()}
    probe = bundle.import_bundle_zip(data, dry_run=True)
    assert {str(path): path.read_bytes() for path in dst.rglob("*") if path.is_file()} == before
    assert probe["needs_review"] and probe["risks"]["agents"][0]["incoming"]["repository_bundles"] == ["quality-kit"]
    with pytest.raises(ValueError, match="confirm changes to local agent Repository defaults"):
        bundle.import_bundle_zip(data, replace_agent_defaults=True, base_versions=probe["base_versions"])
    assert {str(path): path.read_bytes() for path in dst.rglob("*") if path.is_file()} == before
    row = bundle.import_bundle_zip(data, confirm=replace_defaults, replace_agent_defaults=replace_defaults, base_versions=probe["base_versions"])
    assert row["structure"]["graph"]["nodes"][0]["agent_ref"] == "writer-agent"
    assert eval_store.load("answer_check")
    current = roster.get_agent("writer-agent")
    assert {key: value for key, value in current.items() if key != "harness"} == {key: value for key, value in original.items() if key != "harness"}
    assert current["harness"]["effort"] == "low"
    if replace_defaults:
        assert current["harness"]["repository_bundles"] == ["quality-kit"]
    else:
        assert current == original
    assert packages.installed("quality-kit")["members"] == packages.load("quality-kit")["members"]


def test_rollback_restores_all_dependencies_after_late_team_failure(roots, monkeypatch):
    src, dst, use = roots
    data = setup(agent=True)
    use(dst)
    original = register_local_agent()
    models = (dst / "registry/models.json").read_bytes()
    probe = bundle.import_bundle_zip(data, dry_run=True)
    monkeypatch.setattr(storage, "save_structure", lambda *a, **k: (_ for _ in ()).throw(OSError("simulated team failure")))
    with pytest.raises(OSError, match="simulated"):
        bundle.import_bundle_zip(data, confirm=True, replace_agent_defaults=True, base_versions=probe["base_versions"])
    assert roster.get_agent("writer-agent") == original and eval_store.load("answer_check") is None
    assert packages.load("quality-kit") is None
    assert not (dst / "config/repository_bundles/quality-kit/installation.json").exists()
    assert (dst / "registry/models.json").read_bytes() == models
    assert not (dst / "registry/skills/clear_writing.md").exists()
    assert not list((dst / "structures").glob("*.json"))


def test_export_omits_machine_metadata_and_probe_drift_does_not_change_dependencies(roots):
    src, dst, use = roots
    setup(agent=True)
    current = roster.get_agent("writer-agent")
    current.update(description=r"Writer at C:\Users\alice\bin\writer.exe",
                   provenance={"source": "harness-catalog", "origin": r"C:\Users\alice\bin\writer.exe"},
                   last_probe={"ok": False, "at": "2026-10-01T00:00:00"})
    atomic_io.write_json(roster.agent_path("writer-agent"), current)
    data = bundle.build_bundle_zip("portable")
    assert b"alice" not in b"".join(inspect(data).values())
    current["last_probe"] = {"ok": True, "at": "2026-10-13T14:00:00"}
    roster.save_agent(current, base_version=repository_edit.version_of(roster.get_agent("writer-agent")))
    probe = bundle.import_bundle_zip(data, dry_run=True)
    assert not probe["risks"]["agents"]
    bundle.import_bundle_zip(data, on_conflict="overwrite", base_versions=probe["base_versions"])
    assert roster.get_agent("writer-agent")["last_probe"] == current["last_probe"]


def test_new_agent_registration_is_required_before_import_not_copied_from_the_archive(roots):
    src, dst, use = roots
    data = setup(agent=True)
    use(dst)
    assert bundle.import_bundle_zip(data, dry_run=True)["missing_agents"] == ["writer-agent"]
    assert not list(dst.rglob("*"))


def test_import_does_not_match_an_agent_by_display_name(roots):
    src, dst, use = roots
    data = setup(agent=True)
    use(dst)
    local = register_local_agent()
    changed = {**repository_edit.clean_document(local), "id": "different-id", "name": "Writer"}
    atomic_io.write_json(roster.agent_path("different-id"), changed)
    roster.agent_path("writer-agent").unlink()
    assert bundle.import_bundle_zip(data, dry_run=True)["missing_agents"] == ["writer-agent"]
    with pytest.raises(ValueError, match="you don't have: writer-agent"):
        bundle.import_bundle_zip(data)
    assert roster.get_agent("different-id")["name"] == "Writer"
    assert packages.load("quality-kit") is None


def test_builtin_agent_defaults_can_be_kept_but_not_replaced(roots):
    src, dst, use = roots
    data = setup(agent=True)
    use(dst)
    original = register_local_agent()
    original["source"] = "builtin"
    atomic_io.write_json(roster.agent_path("writer-agent"), original)
    probe = bundle.import_bundle_zip(data, dry_run=True)
    assert probe["risks"]["agents"][0]["can_replace"] is False
    before = {str(path): path.read_bytes() for path in dst.rglob("*") if path.is_file()}
    with pytest.raises(ValueError, match="Built-in agent Repository defaults cannot be replaced"):
        bundle.import_bundle_zip(data, confirm=True, replace_agent_defaults=True, base_versions=probe["base_versions"])
    assert {str(path): path.read_bytes() for path in dst.rglob("*") if path.is_file()} == before
    bundle.import_bundle_zip(data, confirm=True, base_versions=probe["base_versions"])
    assert roster.get_agent("writer-agent") == original


def test_probe_change_after_preview_requires_a_fresh_import_preview(roots):
    src, dst, use = roots
    data = setup(agent=True)
    use(dst)
    register_local_agent()
    probe = bundle.import_bundle_zip(data, dry_run=True)
    current = roster.get_agent("writer-agent")
    roster.save_agent({**current, "last_probe": {"ok": False}}, base_version=repository_edit.version_of(current))
    with pytest.raises(repository_edit.DocumentConflict, match="agent dependency changed"):
        bundle.import_bundle_zip(data, confirm=True, base_versions=probe["base_versions"])
    assert packages.load("quality-kit") is None and eval_store.load("answer_check") is None


def test_stale_team_overwrite_is_conflict_and_rolls_back(roots):
    src, dst, use = roots
    data = setup()
    use(dst)
    probe = bundle.import_bundle_zip(data, dry_run=True)
    bundle.import_bundle_zip(data, confirm=True, base_versions=probe["base_versions"])
    preview = bundle.import_bundle_zip(data, dry_run=True)
    old = storage.get_structure("portable")
    changed = json.loads(json.dumps(old)); changed["meta"]["name"] = "New local name"
    storage.save_structure(changed, base_version=repository_edit.version_of(old))
    with pytest.raises(repository_edit.DocumentConflict):
        bundle.import_bundle_zip(data, on_conflict="overwrite", confirm=True, base_versions=preview["base_versions"])
    assert storage.get_structure("portable")["meta"]["name"] == "New local name"
    assert packages.installed("quality-kit")


def test_importing_a_team_preserves_a_locally_disabled_dependency(roots):
    src, dst, use = roots
    data = setup()
    use(dst)
    probe = bundle.import_bundle_zip(data, dry_run=True)
    bundle.import_bundle_zip(data, confirm=True, base_versions=probe["base_versions"])
    row = packages.detail("quality-kit")
    packages.set_enabled("quality-kit", enabled=False, base_version=row["base_version"],
                         installation_version=row["installation_version"])
    probe = bundle.import_bundle_zip(data, dry_run=True)
    bundle.import_bundle_zip(data, on_conflict="overwrite", confirm=True, base_versions=probe["base_versions"])
    assert not packages.detail("quality-kit")["enabled"]
    with pytest.raises(packages.BundleConflict, match="disabled"):
        packages.installed("quality-kit")


@needs("backend.mcp")
def test_mcp_requires_exact_declaration_review_before_any_dependency_write(roots):
    src, dst, use = roots
    data = setup(mcp=True)
    use(dst)
    preview = bundle.import_bundle_zip(data, dry_run=True)
    assert preview["risks"]["repository_bundles"][0]["manifest"]["mcpServers"]["tools"]["command"] == "echo"
    with pytest.raises(ValueError, match="confirm Bundle MCP"):
        bundle.import_bundle_zip(data, base_versions=preview["base_versions"])
    assert not (dst / "registry/models.json").exists()
    assert packages.load("quality-kit") is None


@pytest.mark.parametrize("privacy", ["global", "owned"])
def test_internal_eval_or_member_blocks_whole_team_export(roots, privacy):
    setup()
    if privacy == "global":
        current = eval_store.load("answer_check")
        eval_store.save({**current, "visibility": "internal"}, base_version=current["version"])
    else:
        current = packages.load("quality-kit")
        content = dict(current["members"])
        content["skills/clear_writing.md"] = members(visibility="internal")["skills/clear_writing.md"]
        packages.save({**current["manifest"], "version": "1.0.1"}, content, base_version=current["manifest"]["revision"])
    with pytest.raises(bundle.ExportBlocked):
        bundle.build_bundle_zip("portable")


def test_wrong_team_reader_rejects_standalone_bundle_before_writes(roots):
    setup()
    raw = packages.export("quality-kit", base_version=1)
    src, dst, use = roots; use(dst)
    with pytest.raises(ValueError, match="Unsupported bundle kind"):
        bundle.import_bundle_zip(raw)
    assert not (dst / "registry").exists()
