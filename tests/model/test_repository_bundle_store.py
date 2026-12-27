"""혼합 패키지의 판·설치 원자성·신뢰·배포 내용·아카이브 경계를 시험한다."""
import io
import json
import stat
import struct
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend import atomic_io, skill_store
from backend import repository_bundle_store as bundles
from _optional import needs


def definition(name="quality-kit", **extra):
    return {"schema_version": 1, "name": name, "version": "1.0.0", "revision": 0,
            "description": "Writing and quality checks", "skills": ["./skills/clear_writing.md"],
            "evals": ["./evals/answer_check.json"], **extra}


def members(*, visibility="public"):
    skill = skill_store.compose({"name": "clear_writing", "description": "Write clearly", "when_to_use": "글을 쓸 때",
                                "tools": "None", "title": "Clear writing", "task": "명료하게 쓴다.",
                                "procedure": "문장을 확인한다.", "checks": "중복이 없다.", "visibility": visibility})
    evaluation = {"schema_version": 1, "id": "answer_check", "display_name": "Answer check",
                  "description": "Check output", "kind": "assertion", "checks": [{"op": "contains", "target": "output", "expected": "answer"}],
                  "applies_to": "node_output", "version": 0}
    return {"skills/clear_writing.md": skill, "evals/answer_check.json": json.dumps(evaluation)}


@pytest.fixture(autouse=True)
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    return tmp_path


def create(**extra):
    return bundles.save(definition(**extra), members(), create=True)


def test_preview_has_no_writes_or_processes(root, monkeypatch):
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail("Preview must not start a process"))
    row = bundles.preview(definition(), members())
    assert row["item_type"] == "bundle" and not row["draft"]
    assert not list(root.iterdir())


def test_recovery_without_package_history_leaves_the_root_untouched(root):
    bundles.recover()
    assert not list(root.iterdir())


def test_sharing_near_the_history_limit_preserves_readable_installed_state(root):
    row = create()
    bundles.install(row["id"], base_version=1)
    history = bundles._history(row["id"])
    payload = bundles.load(row["id"])
    digest = bundles.fingerprint(payload, distribution=True)
    for index in range(2000):
        candidate = {**history, "published": {**history["published"], f"2.0.{index}": "f" * 64}}
        with_current = {**candidate, "published": {**candidate["published"], "1.0.0": digest}}
        if len(bundles._json_bytes(with_current)) > bundles.MAX_MANIFEST_BYTES:
            history = candidate
            break
        history = candidate
    else:
        pytest.fail("Fixture did not reach the bounded history")
    record = root / "config" / "repository_bundles" / row["id"] / "history.json"
    before = bundles._json_bytes(history)
    assert len(before) <= bundles.MAX_MANIFEST_BYTES
    atomic_io.write_bytes(record, before)
    with pytest.raises(bundles.BundleConflict, match="version history reached its size limit"):
        bundles.export(row["id"], base_version=1)
    assert record.read_bytes() == before
    assert bundles._history(row["id"]) == history
    assert bundles.detail(row["id"])["enabled"] is True


@pytest.mark.parametrize("directory", ["skills/", "evals/", "./evals/", "evals/nested/"])
def test_common_zip_directory_entries_are_safe_but_traversal_is_refused(directory):
    row = create()
    raw = bundles.export(row["id"], base_version=1)
    with zipfile.ZipFile(io.BytesIO(raw)) as original:
        files = {name: original.read(name) for name in original.namelist()}
    def with_directory(folder):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as out:
            out.writestr(folder, b"")
            for name, content in files.items():
                out.writestr(name, content)
        return buf.getvalue()
    assert bundles.read_archive(with_directory(directory))["manifest"]["name"] == "quality-kit"
    for unsafe in ("../skills/", "../evals/", "evals//", "evals/../skills/", "/evals/", "C:/evals/"):
        with pytest.raises(bundles.BundleError):
            bundles.read_archive(with_directory(unsafe))


def test_install_toggle_uninstall_keeps_definition_and_monotonic_versions():
    row = create()
    assert row["base_version"] == 1 and not row["installed"]
    row = bundles.install(row["id"], base_version=1)
    first = bundles.installed(row["id"])
    assert first["binding"]["enabled"]
    row = bundles.set_enabled(row["id"], enabled=False, base_version=1, installation_version=row["installation_version"])
    with pytest.raises(bundles.BundleConflict, match="disabled"):
        bundles.installed(row["id"])
    assert bundles.installed(row["id"], include_disabled=True)["binding"]["enabled"] is False
    row = bundles.uninstall(row["id"], base_version=1, installation_version=row["installation_version"])
    assert not row["installed"] and bundles.load(row["id"])
    bundles.delete(row["id"], base_version=1)
    assert create()["base_version"] == 2


def test_edit_updates_install_atomically_but_existing_snapshot_stays_fixed():
    row = create()
    bundles.install(row["id"], base_version=1)
    snapshot = bundles.installed(row["id"])
    original = bundles.load(row["id"])
    changed = {**original["manifest"], "description": "Updated writing"}
    row = bundles.save(changed, original["members"], base_version=1)
    assert row["base_version"] == 2 and row["installed"]
    assert bundles.installed(row["id"])["binding"]["definition_hash"] != snapshot["binding"]["definition_hash"]
    assert snapshot["manifest"]["description"] == "Writing and quality checks"


@pytest.mark.parametrize("updated", [False, True])
def test_import_preserves_an_existing_disabled_installation(updated):
    row = create()
    raw = bundles.export(row["id"], base_version=1)
    row = bundles.install(row["id"], base_version=1, config={"skill_budget_chars": 2048})
    row = bundles.set_enabled(row["id"], enabled=False, base_version=1,
                              installation_version=row["installation_version"])
    if updated:
        incoming = bundles.read_archive(raw)
        incoming["manifest"].update(version="1.0.1", description="Updated writing")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("manifest.json", json.dumps(incoming["manifest"]))
            for path, text in incoming["members"].items():
                archive.writestr(path, text)
        raw = buf.getvalue()
    result = bundles.import_archive(raw, base_version=1)
    assert result["installed"] and not result["enabled"]
    snapshot = bundles.installed(row["id"], include_disabled=True)
    assert snapshot["binding"]["config"] == {"skill_budget_chars": 2048}
    assert snapshot["binding"]["installation_version"] > row["installation_version"]
    assert snapshot["manifest"]["version"] == ("1.0.1" if updated else "1.0.0")


@pytest.mark.parametrize("enabled", [False, True])
def test_repeated_install_is_refused_without_resetting_local_state(enabled):
    row = create()
    row = bundles.install(row["id"], base_version=1, config={"skill_budget_chars": 2048})
    if not enabled:
        bundles.set_enabled(row["id"], enabled=False, base_version=1,
                            installation_version=row["installation_version"])
    before = bundles.installed(row["id"], include_disabled=True)
    history = bundles._history(row["id"])
    with pytest.raises(bundles.BundleConflict, match="already installed"):
        bundles.install(row["id"], base_version=1, config={"skill_budget_chars": 4096})
    assert bundles.installed(row["id"], include_disabled=True) == before
    assert bundles._history(row["id"]) == history


def test_failed_definition_publication_restores_old_install(root, monkeypatch):
    create()
    bundles.install("quality-kit", base_version=1)
    old = bundles.installed("quality-kit")
    payload = bundles.load("quality-kit")
    write = atomic_io.write_json
    failed = False
    def interrupt(path, value, **kwargs):
        nonlocal failed
        if path.name == "installation.json" and value["revision"] == 2 and not failed:
            failed = True
            raise OSError("Interrupted publication")
        return write(path, value, **kwargs)
    monkeypatch.setattr(atomic_io, "write_json", interrupt)
    with pytest.raises(OSError, match="Interrupted"):
        bundles.save({**payload["manifest"], "description": "Replacement"}, payload["members"], base_version=1)
    assert bundles.installed("quality-kit") == old
    assert not (root / "config/repository_bundles/quality-kit/edit.json").exists()
    assert bundles.save(payload["manifest"], payload["members"], base_version=1)["base_version"] == 3


def test_rejected_installed_draft_does_not_change_history_or_binding():
    create()
    bundles.install("quality-kit", base_version=1)
    payload = bundles.load("quality-kit")
    before, history = bundles.installed("quality-kit"), bundles._history("quality-kit")
    evaluation = json.loads(payload["members"]["evals/answer_check.json"])
    payload["members"]["evals/answer_check.json"] = json.dumps({**evaluation, "checks": []})
    with pytest.raises(bundles.BundleConflict, match="Finish all Bundle members"):
        bundles.save(**payload, base_version=1)
    assert bundles.installed("quality-kit") == before
    assert bundles._history("quality-kit") == history


@pytest.mark.parametrize("deleted", [False, True])
def test_import_preview_checks_the_published_history_even_without_a_matching_current_version(deleted):
    create()
    raw = bundles.export("quality-kit", base_version=1)
    incoming = bundles.read_archive(raw)
    incoming["manifest"]["description"] = "Different content for the published version"
    if deleted:
        bundles.delete("quality-kit", base_version=1)
    else:
        current = bundles.load("quality-kit")
        bundles.save({**current["manifest"], "version": "1.0.1"}, current["members"], base_version=1)
    history = bundles._history("quality-kit")
    with pytest.raises(bundles.BundleConflict, match="already has different content"):
        bundles.import_preview(archive(incoming["manifest"], incoming["members"]))
    assert bundles._history("quality-kit") == history


def test_corrupt_deflate_is_a_safe_archive_error():
    row = create()
    data = bytearray(archive(row["manifest"], row["members"]))
    with zipfile.ZipFile(io.BytesIO(data)) as zipped:
        member = zipped.getinfo("skills/clear_writing.md")
    name_bytes, extra_bytes = struct.unpack_from("<HH", data, member.header_offset + 26)
    offset = member.header_offset + 30 + name_bytes + extra_bytes
    data[offset] = 0xff  # deflate의 예약된 block type을 심어 압축 해제가 실패하게 한다.
    with pytest.raises(bundles.BundleError, match="read safely"):
        bundles.read_archive(bytes(data))
    assert bundles.detail("quality-kit")["base_version"] == 1


def test_concurrent_edit_has_one_winner():
    create()
    payload = bundles.load("quality-kit")
    def edit(_):
        try:
            return bundles.save(**payload, base_version=1)["base_version"]
        except bundles.BundleConflict:
            return "conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(map(str, pool.map(edit, range(2)))) == ["2", "conflict"]


def test_owned_eval_versions_and_stale_member_are_checked():
    create()
    payload = bundles.load("quality-kit")
    evaluation = json.loads(payload["members"]["evals/answer_check.json"])
    assert evaluation["version"] == 1
    evaluation["description"] = "Updated assertion"
    payload["members"]["evals/answer_check.json"] = json.dumps(evaluation)
    row = bundles.save(**payload, base_version=1)
    assert json.loads(row["members"]["evals/answer_check.json"])["version"] == 2
    payload["manifest"]["revision"] = 2
    with pytest.raises(bundles.BundleConflict, match="member changed"):
        bundles.save(**payload, base_version=2)


def test_used_bundle_cannot_be_uninstalled_or_deleted(root):
    create()
    row = bundles.install("quality-kit", base_version=1)
    atomic_io.write_json(root / "structures/team.json", {"meta": {"id": "team"}, "repository_bundles": ["quality-kit"], "graph": {"nodes": []}})
    assert bundles.references("quality-kit") == [{"item_type": "team", "id": "team"}]
    with pytest.raises(bundles.BundleConflict, match="attached"):
        bundles.uninstall("quality-kit", base_version=1, installation_version=row["installation_version"])
    with pytest.raises(bundles.BundleConflict, match="Uninstall"):
        bundles.delete("quality-kit", base_version=1)


def test_private_member_blocks_whole_share_and_import():
    row = bundles.save(definition(), members(visibility="internal"), create=True)
    assert row["visibility"] == "internal"
    bundles.install("quality-kit", base_version=1)
    with pytest.raises(bundles.BundleConflict, match="internal"):
        bundles.export("quality-kit", base_version=1)
    raw = archive(row["manifest"], row["members"])
    with pytest.raises(bundles.BundleConflict, match="internal"):
        bundles.read_archive(raw)


def test_semver_content_cannot_change_after_sharing():
    create()
    bundles.export("quality-kit", base_version=1)
    payload = bundles.load("quality-kit")
    with pytest.raises(bundles.BundleConflict, match="Increase version"):
        bundles.save({**payload["manifest"], "description": "Edited same version"}, payload["members"], base_version=1)
    assert bundles.load("quality-kit") == payload
    bundles.save({**payload["manifest"], "version": "1.0.1", "description": "Edited new version"}, payload["members"], base_version=1)
    assert bundles.read_archive(bundles.export("quality-kit", base_version=2))["manifest"]["version"] == "1.0.1"


def test_export_import_preserves_independent_members(root, monkeypatch):
    create()
    raw = bundles.export("quality-kit", base_version=1)
    monkeypatch.setenv("NABLA_ROOT", str(root / "other"))
    preview = bundles.import_preview(raw)
    assert preview["existing_base_version"] == 0 and not (root / "other").exists()
    row = bundles.import_archive(raw, base_version=0)
    assert row["installed"] and row["base_version"] == 1
    assert bundles.import_archive(raw, base_version=1)["base_version"] == 1
    assert not (root / "other/registry/skills").exists()


@needs("backend.mcp")
def test_mcp_requires_exact_hash_for_create_install_enable_and_update(monkeypatch):
    server = {"transport": "stdio", "command": "python", "args": ["-m", "synthetic_fixture"], "secret_env": ["FIXTURE_TOKEN"]}
    manifest = definition(mcpServers={"docs": server})
    digest = bundles.mcp_hash(manifest)
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail("State changes must not start MCP"))
    with pytest.raises(bundles.BundleConflict, match="exact"):
        bundles.save(manifest, members(), create=True)
    bundles.save(manifest, members(), create=True, confirmed_mcp_hash=digest)
    with pytest.raises(bundles.BundleConflict, match="exact"):
        bundles.install("quality-kit", base_version=1)
    row = bundles.install("quality-kit", base_version=1, confirmed_mcp_hash=digest)
    assert bundles.secret_names() == {"FIXTURE_TOKEN"}
    row = bundles.set_enabled("quality-kit", enabled=False, base_version=1, installation_version=row["installation_version"])
    with pytest.raises(bundles.BundleConflict, match="exact"):
        bundles.set_enabled("quality-kit", enabled=True, base_version=1, installation_version=row["installation_version"])
    payload = bundles.load("quality-kit")
    payload["manifest"]["mcpServers"]["docs"]["args"] = ["-m", "changed_fixture"]
    with pytest.raises(bundles.BundleConflict, match="exact"):
        bundles.save(**payload, base_version=1, confirmed_mcp_hash=digest)
    assert bundles.installed("quality-kit", include_disabled=True)["binding"]["revision"] == 1


@needs("backend.mcp")
def test_mcp_namespace_is_stable_bounded_and_collision_is_rejected(root):
    logical = bundles.server_id("quality-kit", "docs")
    assert len(logical) == 32 and logical.startswith("rb_")
    assert logical != bundles.server_id("other-kit", "docs")
    atomic_io.write_json(root / "registry/mcp.json", [{"id": logical, "transport": "stdio", "command": "python", "source": "user"}])
    manifest = definition(mcpServers={"docs": {"transport": "stdio", "command": "python"}})
    with pytest.raises(bundles.BundleConflict, match="collides"):
        bundles.save(manifest, members(), create=True, confirmed_mcp_hash=bundles.mcp_hash(manifest))


@pytest.mark.parametrize("extra", [{"version": "01.0.0"}, {"version": "1.0.0-01"}, {"name": "../out"}, {"name": "con"},
                                   {"revision": True}, {"typo": 1}, {"skills": [], "evals": []},
                                   {"skills": ["../out.md"]}, {"config": {"env": {"PATH": "bad"}}},
                                   {"mcpServers": {"docs": {"transport": "stdio", "command": "python", "env": {"USERPROFILE": "bad"}}}},
                                   {"mcpServers": {"docs": {"transport": "stdio", "command": "python", "secret_env": ["HOME"]}}},
                                   {"mcpServers": {"docs": {"transport": "http", "url": "https://fixture.test/?token=bad"}}}])
def test_invalid_manifest_is_rejected_without_writing(root, extra):
    with pytest.raises(bundles.BundleError):
        bundles.preview(definition(**extra), members())
    assert not list(root.iterdir())


def archive(manifest, content, *, extra=None):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("manifest.json", json.dumps(manifest))
        for path, text in content.items():
            out.writestr(path, text)
        if extra:
            out.writestr(*extra)
    return output.getvalue()


@pytest.mark.parametrize("path", ["../escape.md", "/skills/item.md", "skills\\item.md", "skills/nul.md", "./skills/clear_writing.md", "evals/extra.json"])
def test_archive_traversal_alias_duplicate_and_undeclared_are_rejected(root, path):
    row = create()
    raw = archive(row["manifest"], row["members"], extra=(path, "bad"))
    with pytest.raises(bundles.BundleError):
        bundles.import_preview(raw)
    assert not (root / "escape.md").exists()


def test_archive_symlink_is_rejected():
    entry = zipfile.ZipInfo("skills/link.md")
    entry.create_system = 3
    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as out:
        out.writestr(entry, "../../secret")
    with pytest.raises(bundles.BundleError, match="links"):
        bundles.read_archive(raw.getvalue())


def test_interrupted_journal_is_recovered_before_reads(root):
    create()
    payload = bundles.load("quality-kit")
    nonce = "a" * 32
    source = bundles.definition_dir("quality-kit")
    backup = source.with_name(".old-" + nonce)
    atomic_io.rename(source, backup)
    atomic_io.write_json(root / "config/repository_bundles/quality-kit/edit.json",
                         {"nonce": nonce, "new_hash": "b" * 64, "old_state": None, "new_state": None, "had_source": True})
    with pytest.raises(bundles.BundleConflict, match="recovery"):
        bundles.load("quality-kit")
    bundles.recover()
    assert bundles.load("quality-kit") == payload
    assert not backup.exists()


def test_without_mcp_a_bundle_that_declares_servers_is_refused_without_writing(root, monkeypatch):
    """MCP 처리 코드가 없는 설치(공개판, D663)는 꾸러미의 MCP 서버를 받을 등록부가 없다 - import 실패 대신 그렇다고 말하는 BundleError 이고 아무것도 쓰지 않는다.
    MCP 를 적지 않은 꾸러미는 그대로 선다."""
    real = bundles.present
    monkeypatch.setattr(bundles, "present", lambda name: False if name == "backend.mcp.registry" else real(name))
    with pytest.raises(bundles.BundleError, match="MCP servers are not available in this build of Nabla, so mcpServers must be empty"):
        bundles.preview(definition(mcpServers={"docs": {"transport": "stdio", "command": "python"}}), members())
    assert not list(root.iterdir())
    assert bundles.preview(definition(), members())
