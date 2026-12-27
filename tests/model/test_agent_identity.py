"""외부 에이전트 신원은 가짜 파일·상태 명령으로만 잰다. 실홈과 자격 갱신은 사용하지 않는다."""
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from backend import agent_identity as identity, roster, roster_api, usage

_SECRET = "SENTINEL-secret-do-not-return"
_DEFAULT_SOURCES = identity.default_sources


def write(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def agent(command, *, env=None, args=None, model=None):
    engine = {"command": command, "env": env or {}}
    if args is not None:
        engine["headless"] = {"args": args}
    if model:
        engine["model_id"] = model
    return {"id": "test-agent", "runtime": "cli", "engine": engine}


@pytest.fixture
def sources(tmp_path, monkeypatch, unsealed_usage_snapshot):
    values = {"hermes": tmp_path / "hermes/auth.json", "devin": tmp_path / "devin/credentials.toml",
              "prime-agent": tmp_path / "prime/auth.json", "opencode": tmp_path / "opencode/opencode.db",
              "opencode_legacy": tmp_path / "opencode/auth.json", "codebuff": tmp_path / "codebuff/credentials.json"}
    monkeypatch.setattr(usage, "_identity_sources", lambda: values)
    monkeypatch.setattr(identity, "_status_cache", {})
    monkeypatch.delenv("HERMES_HOME", raising=False)
    return values


@pytest.mark.parametrize("profile", ["default", "personal", "nabla-worker", "epsillon", "librarian"])
def test_hermes_profiles_select_their_own_saved_oauth_label(sources, profile):
    root = sources["hermes"].parent
    home = root if profile == "default" else root / "profiles" / profile
    write(root / "auth.json", {"credential_pool": {"anthropic": [{"auth_type": "oauth", "label": "other@example.com"}]}})
    path = write(home / "auth.json", {"credential_pool": {"anthropic": [
        {"auth_type": "oauth", "label": "user@example.com", "token": _SECRET, "refresh_token": _SECRET}]}})
    before = path.read_bytes()
    assert usage.agent_identity(agent("hermes", args=["--profile", profile, "-z", "{prompt}"]), {}) == identity.result("user@example.com")
    assert path.read_bytes() == before


def test_hermes_env_catalog_args_provider_and_sticky_profile(sources):
    root = sources["hermes"].parent
    home = root / "profiles" / "personal"
    write(home / "auth.json", {"credential_pool": {
        "openrouter": [{"auth_type": "api_key", "label": "not-an-account@example.com", "token": _SECRET}],
        "anthropic": [{"auth_type": "oauth", "label": "user@example.com", "token": _SECRET}]}})
    (home / "config.yaml").write_text("model:\n  provider: openrouter\n", encoding="utf-8")
    a = agent("hermes", env={"HERMES_HOME": str(home)})
    assert usage.agent_identity(a, {}) == identity.result(kind="api_key")
    assert usage.agent_email(agent("hermes", env={"HERMES_HOME": str(home)}, args=["--provider", "anthropic"]), {}) == "user@example.com"
    (root / "active_profile").write_text("personal\n", encoding="utf-8")
    assert usage.agent_identity(agent("hermes"), {}) == identity.result(kind="api_key")
    assert usage.agent_identity(agent("hermes", env={"HERMES_HOME": str(root)}), {}) == identity.result(kind="api_key")
    a = {"runtime": "cli", "engine": {"model_id": "my-hermes"}}
    catalog = {"my-hermes": {"command": "hermes", "cli": {"args": ["--profile=personal"]}}}
    assert usage.agent_identity(a, catalog) == identity.result(kind="api_key")


@pytest.mark.parametrize("entries,kind", [
    ([{"auth_type": "api_key", "label": "user@example.com"}], "api_key"),
    ([{"auth_type": "oauth", "label": "Claude Code"}], "unknown"),
    ([{"auth_type": "oauth", "label": "user@example.com"}, {"auth_type": "oauth", "label": "other@example.com"}], "unknown"),
    ([{"auth_type": "oauth", "label": "user@example.com"}, {"auth_type": "api_key"}], "unknown"),
])
def test_hermes_does_not_guess_from_tokens_api_labels_or_multiple_accounts(sources, entries, kind):
    for row in entries:
        row["token"] = _SECRET
    write(sources["hermes"], {"credential_pool": {"anthropic": entries}})
    assert usage.agent_identity(agent("hermes"), {}) == identity.result(kind=kind)


@pytest.mark.parametrize("profile", ["../personal", "..\\personal", "/personal", "", "a/b", "con", "nul", "com1"])
def test_hermes_profile_path_cannot_escape(sources, monkeypatch, profile):
    monkeypatch.setattr(identity, "_json", lambda *a: pytest.fail("must not open an escaped profile"))
    assert usage.agent_identity(agent("hermes", args=["--profile", profile]), {}) == identity.result()


def test_hermes_root_environment_still_follows_sticky_profile(sources, monkeypatch):
    root = sources["hermes"].parent
    write(root / "auth.json", {"credential_pool": {"openrouter": [{"auth_type": "api_key"}]}})
    write(root / "profiles/personal/auth.json", {"credential_pool": {"anthropic": [
        {"auth_type": "oauth", "label": "user@example.com"}]}})
    (root / "active_profile").write_text("personal\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(root))
    assert usage.agent_email(agent("hermes"), {}) == "user@example.com"
    assert usage.agent_identity(agent("hermes", env={"HERMES_S6_SUPERVISED_CHILD": "1"}), {}) == identity.result(kind="api_key")
    assert usage.agent_identity(agent("hermes", args=["--profile", "default"]), {}) == identity.result(kind="api_key")


def test_hermes_profile_symlink_cannot_escape(sources, tmp_path, monkeypatch):
    profiles = sources["hermes"].parent / "profiles"
    profiles.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (profiles / "personal").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Creating symlinks is unavailable on this host")
    monkeypatch.setattr(identity, "_json", lambda *a: pytest.fail("must not open an escaped profile"))
    assert usage.agent_identity(agent("hermes", args=["--profile", "personal"]), {}) == identity.result()


def opencode_db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE account (id TEXT, email TEXT, access_token TEXT)")
    conn.execute("CREATE TABLE account_state (active_account_id TEXT)")
    conn.execute("CREATE TABLE credential (active INTEGER, value TEXT)")
    conn.commit()
    return conn


def test_opencode_reads_only_the_active_email_and_tracks_wal(sources, monkeypatch):
    with opencode_db(sources["opencode"]) as conn:
        conn.execute("INSERT INTO account VALUES ('one', 'user@example.com', ?)", (_SECRET,))
        conn.execute("INSERT INTO account VALUES ('two', 'other@example.com', ?)", (_SECRET,))
        conn.execute("INSERT INTO account_state VALUES ('one')")
        conn.commit()
        assert usage.agent_email(agent("opencode"), {}) == "user@example.com"
        conn.execute("UPDATE account_state SET active_account_id='two'")
        conn.commit()
        found = usage.agent_identity(agent("opencode"), {})
        assert found == identity.result("other@example.com")
        assert _SECRET not in json.dumps(found)


@pytest.mark.parametrize("values,expected", [
    ([], identity.result(kind="none")),
    ([{"type": "key", "key": _SECRET, "metadata": {"email": "ignored@example.com"}}], identity.result(kind="api_key")),
    ([{"type": "oauth", "access": _SECRET, "metadata": {"email": "user@example.com"}}], identity.result("user@example.com")),
    ([{"type": "oauth", "access": _SECRET}], identity.result()),
    ([{"type": "oauth", "metadata": {"email": "user@example.com"}}, {"type": "oauth", "metadata": {"email": "other@example.com"}}], identity.result()),
])
def test_opencode_sql_extracts_only_non_secret_fields(sources, values, expected):
    with opencode_db(sources["opencode"]) as conn:
        for value in values:
            conn.execute("INSERT INTO credential VALUES (1, ?)", (json.dumps(value),))
        conn.execute("INSERT INTO credential VALUES (0, ?)", (json.dumps({"type": "oauth", "metadata": {"email": "inactive@example.com"}}),))
        conn.commit()
        assert usage.agent_identity(agent("opencode"), {}) == expected


def test_opencode_xdg_override_and_legacy_types(sources, tmp_path):
    data = tmp_path / "data"
    write(data / "opencode/auth.json", {"openrouter": {"type": "api", "key": _SECRET}})
    assert usage.agent_identity(agent("opencode", env={"XDG_DATA_HOME": str(data)}), {}) == identity.result(kind="api_key")
    write(sources["opencode_legacy"], {"anthropic": {"type": "oauth", "access": _SECRET}})
    assert usage.agent_identity(agent("opencode"), {}) == identity.result()


@pytest.mark.parametrize("provider,type_,expected", [
    ("openrouter", "api_key", identity.result(kind="api_key")),
    ("anthropic", "oauth", identity.result()),
])
def test_prime_uses_saved_provider_types_without_decoding_tokens(sources, provider, type_, expected):
    path = write(sources["prime-agent"], {provider: {"type": type_, "key": _SECRET, "access": _SECRET},
                                                "mcp:server": {"type": "oauth", "access": _SECRET}})
    write(path.parent / "settings.json", {"defaultProvider": provider})
    assert usage.agent_identity(agent("prime-agent"), {}) == expected


def test_prime_home_override_does_not_borrow_another_provider(sources, tmp_path):
    home = tmp_path / "prime-override"
    write(home / "auth.json", {"anthropic": {"type": "api_key", "key": _SECRET}})
    a = agent("prime-agent", env={"PRIME_AGENT_CODING_AGENT_DIR": str(home)}, args=["--provider", "openai-codex"])
    assert usage.agent_identity(a, {}) == identity.result()
    a["engine"]["headless"]["args"] = ["--provider", "anthropic"]
    assert usage.agent_identity(a, {}) == identity.result(kind="api_key")


def test_devin_uses_only_the_official_status_email_caches_and_invalidates(sources, monkeypatch):
    calls = []
    clock = [1000.0]
    monkeypatch.setattr(identity.time, "monotonic", lambda: clock[0])
    path = sources["devin"]
    path.parent.mkdir(parents=True)
    path.write_text("fake credentials", encoding="utf-8")
    before = path.read_bytes()

    def cli(args, **kwargs):
        calls.append((args, kwargs["timeout"]))
        return subprocess.CompletedProcess(args, 0, f"User:\n  Name: Example\n  Email: user@example.com\nAPI key: {_SECRET}", _SECRET)

    monkeypatch.setattr(identity, "run_sync", cli)
    assert usage.agent_email(agent("devin"), {}) == "user@example.com"
    assert usage.agent_email(agent("devin"), {}) == "user@example.com"
    assert calls == [(["devin", "auth", "status"], 5)]
    assert path.read_bytes() == before
    assert _SECRET not in repr(identity._status_cache)
    clock[0] += 3600
    assert usage.agent_email(agent("devin"), {}) == "user@example.com"
    assert len(calls) == 1
    path.write_text("replacement fake credentials", encoding="utf-8")
    assert usage.agent_email(agent("devin"), {}) == "user@example.com"
    assert len(calls) == 2


@pytest.mark.parametrize("changed", [False, True])
def test_devin_unknown_or_changed_credentials_retry_at_most_every_300_seconds(sources, monkeypatch, changed):
    clock = [1000.0]
    calls = []
    path = sources["devin"]
    path.parent.mkdir(parents=True)
    path.write_text("fake credentials", encoding="utf-8")
    monkeypatch.setattr(identity.time, "monotonic", lambda: clock[0])

    def cli(args, **kwargs):
        calls.append(clock[0])
        email = "old@example.com" if changed and len(calls) == 1 else "user@example.com"
        output = f"Email: {email}" if changed or len(calls) > 1 else "No email available"
        return subprocess.CompletedProcess(args, 0, output, "")

    monkeypatch.setattr(identity, "run_sync", cli)
    assert usage.agent_identity(agent("devin"), {}) == identity.result("old@example.com" if changed else None)
    if changed:
        path.write_text("replacement fake credentials", encoding="utf-8")
    for elapsed in (30, 60, 120, 180, 240, 299):
        clock[0] = 1000.0 + elapsed
        assert usage.agent_identity(agent("devin"), {}) == identity.result()
        assert usage.agent_identity(agent("devin"), {}, cached_only=True) == identity.result()
    assert calls == [1000.0]
    clock[0] = 1300.0
    assert usage.agent_identity(agent("devin"), {}) == identity.result("user@example.com")
    assert calls == [1000.0, 1300.0]


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("disabled", [False, True])
def test_devin_cached_or_disabled_reads_never_probe_or_wait_for_status_lock(sources, monkeypatch, cached, disabled):
    clock = [1000.0]
    monkeypatch.setattr(identity.time, "monotonic", lambda: clock[0])
    a = agent("devin")
    if cached:
        monkeypatch.setattr(identity, "run_sync", lambda args, **kw:
                            subprocess.CompletedProcess(args, 0, "Email: user@example.com", ""))
        assert usage.agent_identity(a, {}) == identity.result("user@example.com")
    clock[0] += 3600
    calls = []
    monkeypatch.setattr(identity, "run_sync", lambda *a, **kw: calls.append(a))

    class BusyLock:
        def __enter__(self):
            pytest.fail("A cache-only identity read attempted to wait for the status lock")

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(identity, "_STATUS_LOCK", BusyLock())
    if disabled:
        a["enabled"] = False
    expected = identity.result("user@example.com" if cached else None)
    assert usage.agent_identity(a, {}, cached_only=not disabled) == expected
    assert calls == []


@pytest.mark.parametrize("failure", ["error", "timeout", "missing", "unlabelled", "invalid"])
def test_devin_status_failure_does_not_leak_or_guess(sources, monkeypatch, caplog, failure):
    def cli(args, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired(args, 5, output=_SECRET)
        if failure == "missing":
            raise OSError(_SECRET)
        return subprocess.CompletedProcess(args, 1 if failure == "error" else 0,
                                           "user@example.com" if failure == "unlabelled" else "Email: <script>@example.com", _SECRET)
    monkeypatch.setattr(identity, "run_sync", cli)
    assert usage.agent_identity(agent("devin"), {}) == identity.result()
    assert _SECRET not in caplog.text and _SECRET not in repr(identity._status_cache)


def test_codebuff_reads_only_its_default_profile_email(sources):
    write(sources["codebuff"], {"default": {"email": "user@example.com", "authToken": _SECRET},
                              "other": {"email": "other@example.com"}})
    assert usage.agent_identity(agent("codebuff"), {}) == identity.result("user@example.com")


@pytest.mark.parametrize("command", ["hermes", "opencode", "prime-agent", "codebuff"])
@pytest.mark.parametrize("contents", ["not-json", "[]", '{"access_token":'])
def test_corrupt_auth_documents_fail_closed(sources, command, contents):
    path = sources["opencode_legacy"] if command == "opencode" else sources[command]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents + _SECRET, encoding="utf-8")
    assert usage.agent_identity(agent(command), {}) == identity.result()


def test_unsupported_home_override_does_not_run_default_devin_status(sources, monkeypatch):
    monkeypatch.setattr(identity, "run_sync", lambda *a, **kw: pytest.fail("must not borrow the server login"))
    assert usage.agent_identity(agent("devin", env={"HOME": str(sources["devin"].parent)}), {}) == identity.result()


@pytest.mark.parametrize("command,env", [("hermes", {"HERMES_HOME": "//remote/share"}),
                                         ("opencode", {"OPENCODE_DB": "\\\\remote\\share\\db"}),
                                         ("prime-agent", {"PRIME_AGENT_CODING_AGENT_DIR": "relative"})])
def test_network_and_relative_overrides_are_rejected_before_io(sources, monkeypatch, command, env):
    monkeypatch.setattr(Path, "stat", lambda *a, **kw: pytest.fail("must not stat a network path"))
    assert usage.agent_identity(agent(command, env=env), {}) == identity.result()


def test_api_unknown_wsl_mock_and_hermetic_boundaries(sources, monkeypatch):
    assert usage.agent_identity({"runtime": "dsh"}, {}) == identity.result(kind="api_key")
    assert usage.agent_identity({"runtime": "openai_compat"}, {}) == identity.result(kind="api_key")
    assert usage.agent_identity(agent("custom-cli"), {}) == identity.result()
    assert usage.agent_identity({"runtime": "platform"}, {}) == identity.result(kind="none")
    a = agent("devin")
    monkeypatch.setattr(identity, "run_sync", lambda *a, **kw: pytest.fail("must not run a vendor CLI"))
    assert usage.agent_identity({**a, "engine": {**a["engine"], "wsl_distro": "Ubuntu"}}, {}) == identity.result()
    monkeypatch.setattr(usage, "_identity_sources", dict)
    assert usage.agent_identity(a, {}) == identity.result()
    monkeypatch.setenv("NABLA_MOCK", "1")
    assert usage.agent_identity(a, {}) == identity.result()


def test_status_and_usage_share_display_only_metadata(sources, monkeypatch):
    write(sources["hermes"], {"credential_pool": {"openrouter": [{"auth_type": "api_key", "token": _SECRET}]}})
    a = agent("hermes")
    monkeypatch.setattr(roster_api, "_logged_in", lambda *a, **kw: True)
    monkeypatch.setattr(roster_api.harness_catalog, "installed_path", lambda *a: None)
    assert roster_api.agent_status(a)["identity_kind"] == "api_key"
    monkeypatch.setattr(roster, "list_agents", lambda: [a])
    snap = usage.snapshot(cached_only=True)
    assert snap["agents"][0]["identity_kind"] == "api_key"
    assert snap["agents"][0]["email"] is None
    assert _SECRET not in json.dumps(snap)


def test_default_source_paths_respect_native_homes_and_overrides(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for name in ("HERMES_HOME", "XDG_DATA_HOME", "OPENCODE_DB", "PRIME_AGENT_CODING_AGENT_DIR", "LOCALAPPDATA", "APPDATA"):
        monkeypatch.delenv(name, raising=False)
    sources = _DEFAULT_SOURCES()
    native = tmp_path / "AppData/Local/hermes" if identity.os.name == "nt" else tmp_path / ".hermes"
    assert sources["hermes"] == native / "auth.json"
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "custom-hermes"))
    monkeypatch.setenv("OPENCODE_DB", str(tmp_path / "custom.db"))
    assert _DEFAULT_SOURCES()["hermes"] == tmp_path / "custom-hermes/auth.json"
    assert _DEFAULT_SOURCES()["opencode"] == tmp_path / "custom.db"
