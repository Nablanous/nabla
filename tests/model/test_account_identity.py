"""공식 로그인 상태 명령 · 새 계정 폴더의 안전장치 · 카드의 상태 점(D198) — 실제 CLI · 자격 · 로그인은 쓰지 않는다.

`claude auth status --json` · `codex login status` 는 `identity._run_status` 를 가짜로 바꿔 답하게 하고(conftest 가 기본으로 봉인한다),
계정 폴더는 tmp 다. 메일은 example.test 의 지어낸 값이다.
"""
from __future__ import annotations
from _optional import needs_seed_roster

import builtins
import json
import subprocess
from pathlib import Path

import pytest

from backend import agent_readiness, harness_catalog, roster, usage
from backend.accounts import identity, store
from backend.agent_installers import LOGIN_COMMANDS

EMAIL = "second@example.test"


class FakeCli:
    """`_run_status` 자리 — 폴더마다 로그인 표지 파일이 있으면 로그인이다. 부른 (벤더, 폴더)를 남긴다."""

    def __init__(self, *, org="Example Org", plan="pro", email=EMAIL, leak="sk-test-redacted-tail"):
        self.calls: list[tuple[str, object]] = []
        self.org, self.plan, self.email, self.leak = org, plan, email, leak

    def __call__(self, vendor, exe, folder):
        self.calls.append((vendor, folder))
        base = folder if folder is not None else identity._default_folder(vendor)
        logged = (Path(base) / ".fake-login").exists()
        if vendor == "codex":
            # 진짜 codex 처럼 API 키의 가린 꼬리를 말한다 — 결과에 실리면 안 된다
            text = f"Logged in using an API key - {self.leak}" if logged else "Not logged in"
            return subprocess.CompletedProcess([exe], 0 if logged else 1, "", text)
        doc = {"loggedIn": logged, "authMethod": "claude.ai" if logged else "none", "apiProvider": "firstParty",
               "configDirectory": str(base)}
        if logged:
            doc.update(email=self.email, orgId="org-fake", orgName=self.org, subscriptionType=self.plan)
        return subprocess.CompletedProcess([exe], 0 if logged else 1, json.dumps(doc), "")


@pytest.fixture
def cli(monkeypatch, tmp_path):
    fake = FakeCli()
    monkeypatch.setattr(identity, "_run_status", fake)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: f"C:/fake/{cmd}.exe")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    (tmp_path / "home").mkdir(exist_ok=True)
    identity.clear_cache()
    return fake


def _sign_in(folder: Path) -> None:
    """로그인이 끝난 모습 — 자격 파일이 생기고(stamp 가 바뀐다) 가짜 CLI 의 표지가 선다. 자격 파일 내용은 지어낸 값이다."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".fake-login").write_text("1", encoding="utf-8")
    (folder / ".credentials.json").write_text('{"synthetic": "not-a-token"}', encoding="utf-8")


# ── 공식 상태 명령 ─────────────────────────────────────────────────────
def test_claude_status_reads_only_the_official_json_for_that_folder(cli, tmp_path):
    folder = tmp_path / "home" / ".claude-second"
    folder.mkdir()
    before = identity.status("claude", str(folder))
    assert before == {**before, "logged_in": False, "email": None, "org": None, "plan": None}
    assert cli.calls == [("claude", folder)]
    _sign_in(folder)
    after = identity.status("claude", str(folder))
    assert after["logged_in"] is True and after["email"] == EMAIL and after["org"] == "Example Org"
    assert after["plan"] == "pro" and after["auth_method"] == "claude.ai" and after["checked_at"]
    assert len(cli.calls) == 2           # 자격 파일 stamp 가 바뀌어 캐시를 건너뛰었다


def test_status_never_opens_the_credential_file(cli, tmp_path, monkeypatch):
    folder = tmp_path / "home" / ".claude-guarded"
    _sign_in(folder)
    cred = (folder / ".credentials.json").resolve()
    real_open, real_read = builtins.open, Path.read_text

    def guard_open(file, *a, **kw):
        try:
            if Path(file).resolve() == cred:
                pytest.fail("the credential file was opened")
        except (TypeError, OSError):
            pass
        return real_open(file, *a, **kw)

    def guard_read(self, *a, **kw):
        if self.resolve() == cred:
            pytest.fail("the credential file was read")
        return real_read(self, *a, **kw)

    monkeypatch.setattr(builtins, "open", guard_open)
    monkeypatch.setattr(Path, "read_text", guard_read)
    assert identity.status("claude", str(folder))["email"] == EMAIL


def test_cache_ttl_cached_only_and_fresh_floor(cli, tmp_path, monkeypatch):
    folder = tmp_path / "home" / ".claude-cache"
    _sign_in(folder)
    clock = [1000.0]
    monkeypatch.setattr(identity.time, "monotonic", lambda: clock[0])
    assert identity.status("claude", str(folder), cached_only=True) is None          # 아직 안 쟀으면 모름
    assert identity.status("claude", str(folder))["logged_in"] is True
    assert identity.status("claude", str(folder), cached_only=True)["email"] == EMAIL
    clock[0] += 5
    identity.status("claude", str(folder), fresh=True)                                 # 바닥(10초) 안의 fresh 는 다시 안 잰다
    assert len(cli.calls) == 1
    clock[0] += 6
    identity.status("claude", str(folder), fresh=True)
    assert len(cli.calls) == 2
    clock[0] += 300
    identity.status("claude", str(folder))                                             # TTL(600초) 안이면 그대로
    assert len(cli.calls) == 2
    (folder / ".credentials.json").write_text('{"synthetic": "rotated"}', encoding="utf-8")   # 다시 로그인 → stamp 변화
    assert identity.status("claude", str(folder), cached_only=True) is None
    identity.status("claude", str(folder))
    assert len(cli.calls) == 3


def test_a_sign_in_that_writes_only_the_settings_file_wakes_a_signed_out_answer(cli, tmp_path, monkeypatch):
    """자격을 OS 자격 증명 저장소에 두는 Claude 는 `.credentials.json` 없이 `.claude.json` 만 고쳐 쓴다 - 로그아웃으로 잰 답은 그 파일이 바뀌면 바로 다시 잰다.
    로그인된 답은 그 파일을 보지 않는다(도는 세션마다 바뀐다)."""
    folder = tmp_path / "home" / ".claude-keyring"
    folder.mkdir(parents=True)
    settings = folder / ".claude.json"
    settings.write_text('{"numStartups": 1}', encoding="utf-8")
    clock = [1000.0]
    monkeypatch.setattr(identity.time, "monotonic", lambda: clock[0])
    assert identity.status("claude", str(folder))["logged_in"] is False
    (folder / ".fake-login").write_text("1", encoding="utf-8")                        # 브라우저에서 로그인을 마쳤다
    settings.write_text('{"numStartups": 1, "oauthAccount": {}}', encoding="utf-8")
    assert identity.status("claude", str(folder), cached_only=True) is None
    assert identity.status("claude", str(folder))["logged_in"] is True and len(cli.calls) == 2
    settings.write_text('{"numStartups": 2, "oauthAccount": {}}', encoding="utf-8")   # 로그인된 뒤의 평소 쓰기
    assert identity.status("claude", str(folder), cached_only=True)["logged_in"] is True
    identity.status("claude", str(folder))
    assert len(cli.calls) == 2


def test_the_default_claude_registration_also_watches_the_home_settings_file(cli, tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert identity.status("claude")["logged_in"] is False
    (tmp_path / "home" / ".claude.json").write_text('{"oauthAccount": {}}', encoding="utf-8")
    assert identity.status("claude", cached_only=True) is None


def test_file_stamp_never_stats_a_remote_linked_settings_file(cli, tmp_path, monkeypatch):
    from backend.accounts import store

    folder = tmp_path / "home" / ".claude-linked"
    folder.mkdir(parents=True)
    linked = folder / ".claude.json"
    home_linked = tmp_path / "home" / ".claude.json"
    monkeypatch.setattr(store, "_link_target", lambda p: r"\\?\UNC\remote.invalid\share" if Path(p) in (linked, home_linked) else None)
    real_stat = Path.stat

    def guarded_stat(self, *args, **kwargs):
        assert self not in (linked, home_linked), f"stat() must not touch remote link {self}"
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", guarded_stat)
    assert identity._file_stamp(linked) is None
    assert identity._file_stamp(home_linked) is None
    assert identity.status("claude", str(folder))["logged_in"] is False


def test_a_signed_out_answer_has_a_shorter_fresh_floor_for_the_login_poll(cli, tmp_path, monkeypatch):
    """로그인 카드는 3초마다 fresh 로 읽는다 - 로그아웃으로 잰 답은 그 폴링마다 다시 재고(바닥 2.5초), 로그인된 답의 바닥은 그대로 10초다."""
    folder = tmp_path / "home" / ".claude-poll"
    folder.mkdir(parents=True)
    clock = [1000.0]
    monkeypatch.setattr(identity.time, "monotonic", lambda: clock[0])
    identity.status("claude", str(folder), fresh=True)
    clock[0] += 2
    identity.status("claude", str(folder), fresh=True)
    assert len(cli.calls) == 1
    clock[0] += 1
    identity.status("claude", str(folder), fresh=True)
    assert len(cli.calls) == 2
    _sign_in(folder)
    identity.status("claude", str(folder), fresh=True)
    assert len(cli.calls) == 3
    clock[0] += 3
    assert identity.status("claude", str(folder), fresh=True)["logged_in"] is True and len(cli.calls) == 3


def test_inconsistent_or_garbled_answers_are_unknown(cli, tmp_path, monkeypatch):
    folder = tmp_path / "home" / ".claude-odd"
    folder.mkdir()
    monkeypatch.setattr(identity, "_run_status", lambda v, e, f: subprocess.CompletedProcess([e], 0, '{"loggedIn": false}', ""))
    assert identity.status("claude", str(folder)) is None          # 종료 코드 0 인데 loggedIn false — 문서의 계약과 어긋난다
    identity.clear_cache()
    monkeypatch.setattr(identity, "_run_status", lambda v, e, f: subprocess.CompletedProcess([e], 1, "not json", ""))
    assert identity.status("claude", str(folder)) is None
    identity.clear_cache()

    def boom(v, e, f):
        raise subprocess.TimeoutExpired(e, 15)

    monkeypatch.setattr(identity, "_run_status", boom)
    assert identity.status("claude", str(folder)) is None


def test_codex_uses_only_the_exit_code_and_never_keeps_its_output(cli, tmp_path):
    home = tmp_path / "home" / ".codex-work"
    home.mkdir()
    assert identity.status("codex", str(home))["logged_in"] is False
    (home / ".fake-login").write_text("1", encoding="utf-8")
    (home / "auth.json").write_text("{}", encoding="utf-8")
    value = identity.status("codex", str(home))
    assert value["logged_in"] is True and value["email"] is None
    assert cli.leak not in json.dumps(value)


def test_default_registration_keeps_the_env_untouched(cli, tmp_path):
    _sign_in(tmp_path / "home" / ".claude")
    value = identity.status("claude", None)
    assert value["email"] == EMAIL and cli.calls == [("claude", None)]   # 폴더를 env 로 덮지 않았다(D173)


def test_mock_instances_and_bad_paths_never_ask(cli, monkeypatch):
    assert identity.status("claude", "relative/folder") is None
    assert identity.status("claude", "\\\\server\\share\\claude") is None
    monkeypatch.setenv("NABLA_MOCK", "1")
    assert identity.status("claude", None) is None
    assert cli.calls == []


def test_target_finds_the_account_or_default_profile(tmp_path):
    claude_entry = {"id": "claude-code", "command": "claude", "interface": "cli"}
    codex_entry = {"id": "codex", "command": "codex", "interface": "cli"}
    usage._catalog.cache_clear() if hasattr(usage._catalog, "cache_clear") else None
    orig = usage._catalog
    usage._catalog = lambda: {"claude-code": claude_entry, "codex": codex_entry}
    try:
        folder = str(tmp_path / "acct")
        account = {"vendor": "claude", "label": "Second", "config_dir": folder,
                   "credentials_ref": str(Path(folder) / ".credentials.json")}
        assert identity.target({"id": "claude", "runtime": "cli", "engine": {"model_id": "claude-code"}}) == ("claude", None)
        assert identity.target({"id": "x", "runtime": "cli", "engine": {"model_id": "claude-code"},
                                "account": account}) == ("claude", folder)
        assert identity.target({"id": "c", "runtime": "cli", "engine": {"model_id": "codex"}}) == ("codex", None)
        assert identity.target({"id": "w", "runtime": "cli", "engine": {"model_id": "claude-code", "wsl_distro": "U"}}) is None
        assert identity.target({"id": "h", "runtime": "openai_compat", "engine": {"model_id": "claude-code"}}) is None
    finally:
        usage._catalog = orig


# ── 로그인 명령 ─────────────────────────────────────────────────────────
def test_claude_login_is_the_official_subcommand_the_catalog_also_types():
    argv, docs = LOGIN_COMMANDS["claude"]
    assert argv == ("claude", "auth", "login") and docs.startswith("https://code.claude.com/")
    catalog = json.loads((Path(__file__).resolve().parents[2] / "registry" / "harnesses.json").read_text(encoding="utf-8"))
    row = next(r for r in catalog["harnesses"] if r.get("id") == "claude")
    assert row["login"] == " ".join(argv)        # Sign in(타이핑) 과 Login(콘솔)이 같은 명령이다


# ── 새 계정 폴더의 안전장치 ─────────────────────────────────────────────
@pytest.fixture
def accounts(tmp_path, monkeypatch):
    from backend import agent_catalog, atomic_io, storage
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    (tmp_path / "home").mkdir(exist_ok=True)
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "isolated"))
    reg = tmp_path / "registry"
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    models = [{"id": "claude-code", "command": "claude", "interface": "cli", "adapter": "claude", "cli_model": "test-model"}]
    atomic_io.write_json(reg / "models.json", models)
    atomic_io.write_json(reg / "harnesses.json", {"harnesses": [
        {"id": "claude", "name": "claude", "detect": "claude", "launch": ["claude"], "inject": "argv"}]})
    roster.save_agent({"id": "claude", "name": "Claude", "runtime": "cli", "source": "user", "enabled": True,
                       "harness_mode": "inherit", "engine": {"model_id": "claude-code", "command": "claude"},
                       "harness": {}, "capabilities": {"supports_session": True}})
    monkeypatch.setattr(agent_catalog, "detections", lambda *a: {"installed": [
        {"id": "claude", "name": "Claude", "distro": None, "location": "Local", "binary": "claude", "path": "/fake/claude"}],
        "distros": [], "errors": []})
    monkeypatch.setattr(usage, "_catalog", lambda: {m["id"]: m for m in models})
    return tmp_path / "home"


def test_a_suggested_folder_that_already_holds_a_profile_is_refused(accounts):
    personal = accounts / ".claude-personal"        # 이 PC 의 쓰던 프로필과 같은 이름 — 라벨 'Personal' 의 제안 폴더
    personal.mkdir()
    (personal / ".credentials.json").write_text('{"synthetic": "someone else"}', encoding="utf-8")
    with pytest.raises(ValueError, match=r"already exists and is not empty.*\.claude-personal-2"):
        store.register("claude", {"id": "claude-personal", "label": "Personal", "config_dir": str(personal)})
    assert not store.path("claude-personal").exists()
    assert sorted(p.name for p in personal.iterdir()) == [".credentials.json"]


def test_existing_flag_registers_a_signed_in_folder_as_is(accounts, monkeypatch):
    folder = accounts / ".claude-old"
    folder.mkdir()
    (folder / "settings.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(identity, "status", lambda vendor, config=None, **kwargs: (
        {"logged_in": True, "auth_method": "claude.ai", "email": "existing@example.test"}
        if config == str(folder) else {"logged_in": False}
    ))
    doc = store.register("claude", {"id": "claude-old", "label": "Old", "config_dir": str(folder), "existing": True})
    assert doc["account"]["config_dir"] == str(folder)
    with pytest.raises(ValueError, match="does not exist"):
        store.register("claude", {"id": "claude-gone", "label": "Gone", "config_dir": str(accounts / "missing"),
                                  "existing": True})


def test_new_folder_is_created_and_an_empty_existing_one_is_fine(accounts):
    doc = store.register("claude", {"id": "claude-second", "label": "Second", "config_dir": str(accounts / ".claude-second")})
    assert (accounts / ".claude-second").is_dir() and doc["harness_mode"] == "inherit"
    empty = accounts / ".claude-empty"
    empty.mkdir()
    store.register("claude", {"id": "claude-empty", "label": "Empty", "config_dir": str(empty)})


@pytest.mark.parametrize("body", [
    {"id": "claude-x", "label": "X", "config_dir": "C:/x", "existing": "yes"},
    {"id": "claude-x", "label": "X", "config_dir": "C:/x", "extra": True},
])
def test_register_body_shape(accounts, body):
    with pytest.raises(ValueError):
        store.register("claude", body)


# ── 카드의 상태 점 ──────────────────────────────────────────────────────
CLI_DOC = {"id": "claude-second", "runtime": "cli", "engine": {"model_id": "claude-code"}}


@pytest.fixture(autouse=True)
def _tmp_home(monkeypatch, tmp_path):
    """상태 점의 재로그인 판정(`_auth_changed_at`)이 이 기계의 실제 홈을 stat 하지 않게 — 홈은 늘 tmp 다."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setattr(Path, "home", lambda: home)
OFFICIAL = {"logged_in": True, "email": EMAIL, "org": "Example Org", "auth_method": "claude.ai",
            "plan": "pro", "checked_at": "2026-10-16T10:00:00"}


def _ready(doc, status, *, official=None, runs=()):
    return agent_readiness.readiness(doc, status, official=official, runs=list(runs))


def _run(agent_id, status, ts, run_id="r1", **extra):
    return {"run_id": run_id, "structure_id": f"agent_{agent_id}", "status": status, "timestamp": ts, **extra}


def test_readiness_gray_when_not_connected(monkeypatch):
    monkeypatch.setattr(roster, "model_entry", lambda doc: {})
    assert _ready(CLI_DOC, {"installed": False})["state"] == "offline"
    assert _ready(CLI_DOC, {"installed": True, "logged_in": False})["reason"].startswith("Not signed in")
    http = {"id": "api", "runtime": "openai_compat", "engine": {"model_id": "nope"}}
    assert _ready(http, {"installed": True})["reason"] == "No endpoint configured"
    monkeypatch.setattr(roster, "model_entry", lambda doc: {"api": {"base_url": "https://api.example.test/v1"}})
    assert _ready(http, {"installed": True, "key": "missing", "key_name": "EXAMPLE_KEY"})["reason"] == "API key missing (EXAMPLE_KEY)"
    unverified = _ready(http, {"installed": True, "key": "present"})
    assert unverified["state"] == "offline" and unverified["reason"].startswith("Not verified yet")


def test_readiness_green_from_the_official_check_or_a_successful_turn(monkeypatch):
    monkeypatch.setattr(roster, "model_entry", lambda doc: {})
    ok = _ready(CLI_DOC, {"installed": True, "logged_in": True}, official=OFFICIAL)
    assert ok["state"] == "ready" and ok["reason"].startswith(f"Signed in as {EMAIL} (Example Org)")
    probed = _ready({**CLI_DOC, "auth": {"auth_probe": {"command": ["x"]}}}, {"installed": True, "logged_in": True})
    assert probed["state"] == "ready" and probed["source"] == "check"
    turned = _ready(CLI_DOC, {"installed": True, "logged_in": None}, runs=[_run("claude-second", "completed", "2026-10-16T09:00:00")])
    assert turned["state"] == "ready" and turned["reason"].startswith("Last chat turn succeeded")


def test_an_auth_file_check_can_make_a_cli_ready(monkeypatch, tmp_path):
    from backend import availability

    monkeypatch.setattr(roster, "model_entry", lambda doc: {})
    evidence = tmp_path / "synthetic-login-marker"
    evidence.touch()
    auth = {"auth_file": str(evidence)}
    state = _ready({"id": "kimi", "runtime": "cli", "auth": auth},
                   {"installed": True, "logged_in": availability.login_state(auth)})
    assert state["state"] == "ready" and state["source"] == "check"


def test_cursor_identity_uses_only_the_official_status_and_rechecks_after_login(cli, monkeypatch):
    from backend import usage

    calls = []

    def cursor(vendor, exe, folder):
        assert (vendor, exe, folder) == ("cursor", "C:/fake/cursor-agent.exe", None)
        calls.append(vendor)
        signed_in = len(calls) > 1
        payload = {"isAuthenticated": signed_in, "userInfo": {"email": EMAIL}, "unrelated": "ignore this"}
        return subprocess.CompletedProcess([exe], 0, json.dumps(payload), "")

    monkeypatch.setattr(identity, "_run_status", cursor)
    monkeypatch.setattr(usage, "_identity_sources", lambda: pytest.fail("Cursor should use its own status output"))
    doc = {"id": "cursor", "runtime": "cli", "engine": {"command": "cursor-agent"}}
    assert identity.for_agent(doc)["logged_in"] is False
    assert usage.agent_identity(doc)["email"] is None
    assert identity.for_agent(doc, fresh=True)["logged_in"] is False
    identity.invalidate("cursor")
    fresh = identity.for_agent(doc, fresh=True)
    assert fresh["logged_in"] is True and fresh["email"] == EMAIL
    assert "userInfo" not in fresh and "unrelated" not in fresh
    assert usage.agent_identity(doc, cached_only=True)["email"] == EMAIL
    assert len(calls) == 2


def test_readiness_red_when_the_last_turn_or_probe_failed(monkeypatch):
    from backend import storage
    monkeypatch.setattr(roster, "model_entry", lambda doc: {})
    monkeypatch.setattr(storage, "get_run", lambda rid: {"node_executions": [
        {"status": "failed", "error": "HTTP 401 — re-login required"}]})
    agent_readiness._reasons.clear()
    runs = [_run("claude-second", "failed", "2026-10-16T09:30:00", "r2"),
            _run("claude-second", "completed", "2026-10-16T09:00:00", "r1")]
    red = _ready(CLI_DOC, {"installed": True, "logged_in": True}, official=OFFICIAL, runs=runs)
    assert red["state"] == "failing" and red["reason"].startswith("Last chat turn failed: sign-in rejected or expired")
    # 더 늦은 성공이 실패를 덮는다
    later_ok = [_run("claude-second", "completed", "2026-10-16T10:00:00", "r3"), *runs]
    assert _ready(CLI_DOC, {"installed": True, "logged_in": True}, official=OFFICIAL, runs=later_ok)["state"] == "ready"
    probe_fail = {**CLI_DOC, "last_probe": {"ok": False, "at": "2026-10-16T11:00:00", "warnings": ["timed out after 60s"]}}
    red_probe = _ready(probe_fail, {"installed": True, "logged_in": True}, official=OFFICIAL, runs=later_ok)
    assert red_probe["state"] == "failing" and red_probe["reason"].startswith("Last probe failed: timed out")
    limited = _ready(CLI_DOC, {"installed": True, "logged_in": True, "usage_limit": {"reset_at": "15:00"}}, official=OFFICIAL)
    assert limited["state"] == "failing" and limited["reason"] == "Usage limit reached — resets 15:00"


def test_a_sign_in_failure_before_a_new_login_is_history(monkeypatch, tmp_path):
    from backend import storage
    monkeypatch.setattr(roster, "model_entry", lambda doc: {})
    monkeypatch.setattr(storage, "get_run", lambda rid: {"node_executions": [{"status": "failed", "error": "401 unauthorized"}]})
    agent_readiness._reasons.clear()
    monkeypatch.setattr(agent_readiness, "_auth_changed_at", lambda doc: "2026-10-16T12:00:00")   # 실패 뒤에 다시 로그인했다
    runs = [_run("claude-second", "failed", "2026-10-16T09:30:00", "r9")]
    again = _ready(CLI_DOC, {"installed": True, "logged_in": True}, official=OFFICIAL, runs=runs)
    assert again["state"] == "ready"


def test_last_chat_run_reads_agent_chat_runs_and_skips_stopped_ones():
    runs = [{"structure_id": "agent_claude-second", "status": "stopped", "timestamp": "2026-10-16T10:00:00", "run_id": "s"},
            {"structure_id": "agent_other", "status": "failed", "timestamp": "2026-10-16T09:50:00", "run_id": "o"},
            {"structure_id": "agent_claude-second", "status": "completed", "timestamp": "2026-10-16T09:40:00", "run_id": "c"}]
    turn = agent_readiness.last_chat_run("claude-second", runs)
    assert turn == {"ok": True, "at": "2026-10-16T09:40:00", "run_id": "c", "reason": None}


# ── 사용량 · 상태 응답의 신원 ───────────────────────────────────────────
def test_usage_identity_prefers_the_official_answer_and_hides_stale_mail(cli, tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "_catalog", lambda: {"claude-code": {"id": "claude-code", "command": "claude", "interface": "cli"}})
    folder = tmp_path / "home" / ".claude-second"
    folder.mkdir()
    # 로그아웃 뒤에도 프로필에 옛 메일이 남아 있을 수 있다 — 공식 답이 로그아웃이면 보이지 않는다
    (folder / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "stale@example.test"}}), encoding="utf-8")
    account = {"vendor": "claude", "label": "Second", "config_dir": str(folder),
               "credentials_ref": str(folder / ".credentials.json")}
    doc = {"id": "claude-second", "runtime": "cli", "engine": {"model_id": "claude-code",
           "env": {"CLAUDE_CONFIG_DIR": str(folder)}}, "account": account}
    assert usage.agent_identity(doc)["email"] is None
    _sign_in(folder)
    assert usage.agent_identity(doc) == {"email": EMAIL, "identity_kind": "email"}
    # 공식 명령을 못 물으면(봉인) 예전의 프로필 판독으로 내려간다(그 판독기의 봉인만 이 시험의 tmp 로 연다)
    monkeypatch.setattr(usage, "_identity_sources", lambda: {"claude": tmp_path / "home" / ".claude.json"})
    identity.clear_cache()
    monkeypatch.setattr(identity, "_run_status", lambda *a: (_ for _ in ()).throw(RuntimeError("sealed")))
    assert usage.agent_identity(doc)["email"] == "stale@example.test"


# ── 지운 출하 시드 ─────────────────────────────────────────────────────
@needs_seed_roster
def test_removed_legacy_seeds_stay_removed():
    root = Path(__file__).resolve().parents[2] / "registry"
    for rel in ("roster/delp.json", "roster/first-dsh-agent.json", "roster/research_reviewer_demo.json",
                "harness/delp.yml", "harness/first-dsh-agent.yml"):
        assert not (root / rel).exists(), rel
    ids = {m.get("id") for m in json.loads((root / "models.json").read_text(encoding="utf-8"))}
    assert not ids & {"delp", "first-dsh-agent"}
    assert (root / "roster" / "hermes.json").is_file()        # 다른 시드(Hermes · personal)는 그대로다


def test_status_endpoint_carries_the_official_sign_in_and_the_dot(accounts, cli):
    """등록 → 로그인 전(회색, Login) → 공식 상태가 로그인으로 바뀌면 메일 · 조직 · 초록 점까지 한 응답에 온다."""
    from backend import roster_api
    folder = accounts / ".claude-second"
    doc = store.register("claude", {"id": "claude-second", "label": "Second", "config_dir": str(folder)})
    before = roster_api.agent_status(doc)
    assert before["logged_in"] is False and before["readiness"]["state"] == "offline"
    assert before["email"] is None and "org" not in before
    _sign_in(folder)
    after = roster_api.agent_status(roster.get_agent("claude-second"), fresh=True)
    assert after["logged_in"] is True and after["email"] == EMAIL and after["org"] == "Example Org"
    assert after["readiness"]["state"] == "ready" and EMAIL in after["readiness"]["reason"]
    assert ("claude", folder) in cli.calls          # 그 계정 폴더로만 물었다


def test_a_failed_answer_is_remembered_briefly_so_status_reads_do_not_wait_each_time(cli, tmp_path, monkeypatch):
    folder = tmp_path / "home" / ".claude-slow"
    folder.mkdir()
    clock = [500.0]
    monkeypatch.setattr(identity.time, "monotonic", lambda: clock[0])
    runs = []

    def slow(vendor, exe, f):
        runs.append(f)
        raise subprocess.TimeoutExpired(exe, 15)

    monkeypatch.setattr(identity, "_run_status", slow)
    assert identity.status("claude", str(folder)) is None
    assert identity.status("claude", str(folder)) is None
    assert len(runs) == 1                                   # 60초 안에는 다시 띄우지 않는다
    _sign_in(folder)                                         # 자격 파일이 생기면(로그인) 바로 다시 묻는다
    monkeypatch.setattr(identity, "_run_status", cli)
    assert identity.status("claude", str(folder))["logged_in"] is True
    (folder / ".fake-login").unlink()
    (folder / ".credentials.json").unlink()
    monkeypatch.setattr(identity, "_run_status", slow)
    clock[0] += 1000
    assert identity.status("claude", str(folder)) is None and len(runs) == 2
    clock[0] += 61
    assert identity.status("claude", str(folder)) is None and len(runs) == 3   # 60초가 지나면 다시 묻는다
