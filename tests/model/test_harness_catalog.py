"""하네스 카탈로그 — 이 기계에서 무엇을 에이전트로 쓸 수 있나 (D106).

**실기계를 안 읽는다.** `shutil.which` 와 registry 뿌리를 전부 갈아끼운다 — 안 그러면
"이 기계에 무엇이 깔려 있느냐"로 테스트가 갈린다(`tests/conftest.py` 가 막아 둔 그 병).

여기서 잠그는 것은 상태 판정이다. 다섯 상태가 각각 **화면에서 다른 버튼**이 되므로,
하나라도 틀리면 사용자가 누를 수 없거나 눌러도 안 되는 자리가 생긴다.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading

import pytest

from backend import harness_catalog as hc
from backend import agent_status, hostpath, roster, storage

ROWS = [
    # 내장 어댑터가 있는 벤더 CLI — models.json 의 `command` 로 조인된다
    {"id": "claude", "name": "Claude", "detect": "claude", "launch": ["claude"],
     "inject": "argv", "orca_hosted": False, "headless": None, "measured": False},
    # 깔려 있는데 실행 선언이 없다 — 프로브가 필요하다
    {"id": "ghostly", "name": "Ghostly", "detect": "ghostly", "launch": ["ghostly"],
     "inject": "stdin-after-start", "orca_hosted": False, "headless": None, "measured": False},
    # 프로브가 이미 argv 를 실측했다
    {"id": "measured-one", "name": "Measured", "detect": "measured-one",
     "launch": ["measured-one"], "inject": "argv", "orca_hosted": False,
     "headless": ["measured-one", "run", "{prompt}"], "measured": True,
     "measured_on": "2026-08-26"},
    # Orca 자신이 있어야 뜬다
    {"id": "teams", "name": "Teams", "detect": "orca", "launch": [],
     "inject": "stdin-after-start", "orca_hosted": True, "headless": None, "measured": False},
    # 안 깔렸다
    {"id": "absent", "name": "Absent", "detect": "absent", "launch": ["absent"],
     "inject": "argv", "orca_hosted": False, "headless": None, "measured": False,
     "docs_url": "https://example.invalid/install"},
]

INSTALLED = {"claude": "/bin/claude", "ghostly": "/bin/ghostly",
             "measured-one": "/bin/measured-one", "orca": "/bin/orca"}


@pytest.fixture
def reg(tmp_path, monkeypatch):
    d = tmp_path / "registry"
    (d / "roster").mkdir(parents=True)
    # ⚠️ `auth_file` 은 **이 테스트가 소유한 경로**여야 한다. 로그인 판정은 그 경로가 실제로
    # 있는지를 보므로(`Path.is_file`), 실홈 아래를 가리키면 "이 기계에 그 파일이 있느냐" 로
    # 결과가 갈린다 — `tests/conftest.py` 가 막아 둔 그 병이다. tmp 안이면 우리가 켜고 끈다.
    models = [
        {"id": "claude-code", "provider": "anthropic", "interface": "cli", "command": "claude",
         "cli_model": "claude-opus-5", "submodels": ["claude-opus-5"], "tier": "frontier",
         "agentic": True, "auth_file": str(tmp_path / "claude-auth.json")},
    ]
    (d / "models.json").write_text(json.dumps(models), encoding="utf-8")
    (d / hc.CATALOG_FILE).write_text(
        json.dumps({"harnesses": ROWS}), encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: d)
    monkeypatch.setattr(hc.shutil, "which", lambda n: INSTALLED.get(n))
    monkeypatch.setattr(hc.hostpath, "resolve_exe", lambda n: n)
    return d


def _by_id(rows):
    return {r["id"]: r for r in rows}


# ── 상태 판정 ─────────────────────────────────────────────────────────
def test_scan_carries_install_login_and_set_key_for_the_platform(reg, monkeypatch):
    """S12 — 행에 이 플랫폼의 설치 명령·로그인 명령·키 파일 명령이 실린다. 표에 없는 행은 None 이고 `set_key` 는 dsh 만(경로 정본은 `dsh_home`)."""
    rows = [dict(r) for r in ROWS]
    rows[-1] = {**rows[-1], "install": {"win32": "npm i -g absent", "linux": "npm i -g absent", "darwin": "npm i -g absent"},
                "login": "absent login"}
    rows.append({"id": "dsh", "name": "DeepSeek Harness", "detect": "dsh", "launch": [], "inject": "argv", "orca_hosted": False,
                 "headless": None, "measured": False, "source": "local"})
    (reg / hc.CATALOG_FILE).write_text(json.dumps({"harnesses": rows}), encoding="utf-8")
    monkeypatch.setenv("DSH_HOME", str(reg / "dsh-home"))
    by = _by_id(hc.scan(include_missing=True))
    assert by["absent"]["status"] == hc.NOT_FOUND
    assert by["absent"]["install"] == "npm i -g absent" and by["absent"]["login"] == "absent login" and by["absent"]["set_key"] is None
    assert by["claude"]["install"] is None and by["claude"]["login"] is None and by["claude"]["set_key"] is None
    assert str(reg / "dsh-home") in by["dsh"]["set_key"] and by["dsh"]["set_key"].endswith('.env"')


def test_what_is_not_installed_is_hidden_by_default(reg):
    """서른여섯 줄 중 서른이 '없음'이면 찾은 것이 안 보인다."""
    assert "absent" not in _by_id(hc.scan())
    assert "absent" in _by_id(hc.scan(include_missing=True))


def test_a_vendor_cli_with_a_run_declaration_is_ready(reg):
    row = _by_id(hc.scan())["claude"]
    assert row["status"] == hc.READY
    assert row["model_id"] == "claude-code"      # command 로 조인됐다


@pytest.mark.parametrize("signed_in", [False, True])
def test_scan_checks_roster_and_harness_auth_without_model_rows(reg, monkeypatch, signed_in):
    from backend import availability

    devin = {"command": ["devin", "auth", "status"], "unauthenticated_marker": "Not logged in"}
    cursor = {"command": ["cursor-agent", "status"], "unauthenticated_marker": "Not logged in"}
    rows = [
        {"id": "devin", "detect": "devin", "launch": ["devin"], "auth": {"auth_probe": devin}},
        {"id": "cursor", "detect": "cursor-agent", "launch": ["cursor-agent"]},
    ]
    (reg / hc.CATALOG_FILE).write_text(json.dumps({"harnesses": rows}), encoding="utf-8")
    for name, command, auth in (("devin", "devin", {}), ("cursor", "cursor-agent", {"auth_probe": cursor})):
        roster.save_agent({"id": name, "name": name, "runtime": "cli", "surface": "pty",
                           "engine": {"command": command}, "provenance": {"source": "harness-catalog"}, "auth": auth})
    monkeypatch.setattr(hc, "installed_path", lambda command: f"/bin/{command}")
    monkeypatch.setattr(availability, "_run_auth_probe", lambda cmd, *, timeout=None: subprocess.CompletedProcess(
        cmd, 0, "Logged in" if signed_in else "Not logged in", ""))
    availability.clear_cache()
    found = _by_id(hc.scan())
    for name in ("cursor", "devin"):
        assert found[name]["model_id"] is None and found[name]["logged_in"] is signed_in


def test_installed_without_a_run_declaration_asks_for_a_probe(reg):
    """옛 상태 이름은 `needs_form` 이었다 — 사람이 argv 를 손으로 적으라는 뜻이었다."""
    assert _by_id(hc.scan())["ghostly"]["status"] == hc.INSTALLED


def test_a_measured_argv_makes_it_ready_without_any_models_json_row(reg):
    assert _by_id(hc.scan())["measured-one"]["status"] == hc.READY


def test_an_orca_hosted_harness_is_shown_not_hidden(reg):
    """숨기면 '왜 이건 목록에 없나'를 설명할 자리가 사라진다."""
    assert _by_id(hc.scan())["teams"]["status"] == hc.ORCA_HOSTED


def test_already_adopted_shows_as_in_roster(reg):
    roster.save_agent({"id": "claude", "name": "Claude", "runtime": "cli",
                       "engine": {"model_id": "claude-code"}, "source": "user"})
    assert _by_id(hc.scan())["claude"]["status"] == hc.IN_ROSTER
    assert _by_id(hc.scan())["claude"]["suggested_id"] is None


def test_login_state_comes_from_models_json_not_a_second_table(reg, tmp_path, monkeypatch):
    """같은 경로를 두 벌로 두면 화면과 프리플라이트가 다른 말을 한다."""
    assert _by_id(hc.scan())["claude"]["logged_in"] is None      # 상태 명령이 답하지 못했다 - 파일이 없다고 로그아웃이라 하지 않는다(D864)
    monkeypatch.setattr(agent_status, "official_asks", lambda doc: False)
    rows = _by_id(hc.scan())
    assert rows["claude"]["logged_in"] is False      # 물을 명령이 없는 CLI 는 auth_file 이 말한다 - 아직 없다
    # ⚠️ 모르는 것은 False 가 아니라 None 이다 — 두 말은 다르다.
    assert rows["ghostly"]["logged_in"] is None
    # 그 파일이 생기면 판정이 뒤집힌다 — 세 값이 전부 이 테스트의 손 안에 있다
    (tmp_path / "claude-auth.json").write_text("{}", encoding="utf-8")
    assert _by_id(hc.scan())["claude"]["logged_in"] is True


def test_the_join_uses_the_user_override_command(reg):
    """사용자가 Orca 에서 명령 이름을 바꾼 행(`command_override`)도 같은 조인에 걸린다.

    ⚠️ `scan` 은 `_commands` 로 찾는데 `row_for` 가 목록을 따로 세면, 그 행으로 들인
    에이전트가 나중에 조인에서 사라져 이유 없이 args 를 요구받는다(code-analyzer 가 잡았다).
    """
    doc = json.loads((reg / hc.CATALOG_FILE).read_text(encoding="utf-8"))
    next(r for r in doc["harnesses"] if r["id"] == "ghostly")["command_override"] = "spooky"
    (reg / hc.CATALOG_FILE).write_text(json.dumps(doc), encoding="utf-8")
    assert hc.row_for(None, "spooky")["id"] == "ghostly"


def test_a_broken_catalog_file_does_not_kill_the_scan(reg):
    (reg / hc.CATALOG_FILE).write_text("{ not json", encoding="utf-8")
    assert hc.scan() == []


def test_a_missing_catalog_file_is_an_empty_table_not_a_crash(reg):
    (reg / hc.CATALOG_FILE).unlink()
    assert hc.scan() == []


# ── 들이기 ────────────────────────────────────────────────────────────
def test_adopting_a_vendor_cli_points_at_the_existing_run_declaration(reg):
    saved = hc.adopt("claude")
    assert saved["engine"]["model_id"] == "claude-code"
    assert saved["runtime"] == "cli"
    # 내장 어댑터는 권한 다이얼을 벤더 플래그로 실제로 넘긴다(D94)
    assert saved["capabilities"]["permission"] == "enforced"


def test_adopting_a_measured_harness_writes_its_run_declaration_first(reg):
    saved = hc.adopt("measured-one")
    entry = next(m for m in storage.list_models() if m["id"] == saved["engine"]["model_id"])
    assert entry["adapter"] == "external"
    assert entry["command"] == "measured-one"
    assert entry["cli"]["args"] == ["run", "{prompt}"]
    # `external` 어댑터는 권한 다이얼을 통째로 무시한다 — 그렇게 적는다
    assert saved["capabilities"]["permission"] == "unenforced"


def test_adopting_without_a_measured_argv_is_refused(reg):
    """정체성만 있고 실행 선언이 없으면 '있는데 안 도는' 항목이 된다."""
    with pytest.raises(ValueError, match="probe it first"):
        hc.adopt("ghostly")


def test_adopting_an_unmeasured_harness_as_pty_is_allowed(reg):
    """`installed` 은 "실행 선언이 없다" 가 아니라 "**한 번 묻기** 선언이 없다" 다 (D110).

    Orca 표의 `launch` 는 TUI 를 띄우는 실재하는 선언이므로, 그것만으로 만든 에이전트는
    "있는데 안 도는" 항목이 아니다 — 터미널에 뜬다. argv 는 여전히 짐작하지 않는다.
    """
    saved = hc.adopt("ghostly", allow_pty=True)
    assert saved["surface"] == "pty"
    assert saved["engine"] == {"command": "ghostly"}, "argv 를 지어내지 않는다"
    assert saved["capabilities"]["permission"] == "unenforced"
    # models.json 에 행을 만들지 않았다 — 실행 선언이 카탈로그의 launch 뿐이기 때문이다
    assert not any(m["id"] == "ghostly" for m in storage.list_models())


def test_a_harness_with_no_launch_cannot_even_be_adopted_as_pty(reg):
    """띄울 argv 조차 없으면 그 문도 안 열린다."""
    doc = json.loads((reg / hc.CATALOG_FILE).read_text(encoding="utf-8"))
    next(r for r in doc["harnesses"] if r["id"] == "ghostly")["launch"] = []
    (reg / hc.CATALOG_FILE).write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="cannot start it"):
        hc.adopt("ghostly", allow_pty=True)


def test_an_orca_hosted_harness_cannot_be_adopted(reg):
    with pytest.raises(ValueError, match="inside Orca"):
        hc.adopt("teams")


def test_something_not_installed_cannot_be_adopted(reg):
    with pytest.raises(ValueError, match="not installed"):
        hc.adopt("absent")


def test_an_unknown_harness_id_is_a_key_error(reg):
    with pytest.raises(KeyError):
        hc.adopt("no-such-thing")


def test_the_suggested_id_avoids_a_collision(reg):
    roster.save_agent({"id": "claude", "name": "x", "runtime": "cli",
                       "engine": {"model_id": "other"}, "source": "user"})
    assert _by_id(hc.scan())["claude"]["suggested_id"] == "claude-2"


# ── 둘째 계정만 남은 CLI · 같은 Add 두 번 · 띄울 선언 (D518) ──────────────────────
def _second_account(root, monkeypatch, aid="claude-work"):
    """`config/agent-accounts/<id>.json` 한 편(D173) — 기본 등록과 같은 `claude-code` 를 가리키는 둘째 로그인."""
    monkeypatch.setenv("NABLA_ROOT", str(root))
    folder = root / "work"
    doc = {"id": aid, "name": "Claude · Work", "runtime": "cli", "source": "user", "harness_mode": "inherit",
           "engine": {"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": str(folder)}},
           "account": {"vendor": "claude", "label": "Work", "config_dir": str(folder),
                       "credentials_ref": str(folder / ".credentials.json")}}
    target = root / "config" / "agent-accounts" / f"{aid}.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(doc), encoding="utf-8")
    assert any(a["id"] == aid for a in roster.list_agents())       # 로스터 목록에 섞여 든다 — 그게 이 판정의 까닭이다
    return doc


def test_an_extra_account_alone_keeps_the_row_added_but_lets_add_bring_the_default_back(reg, tmp_path, monkeypatch):
    """2026-10-28 실측: 기본 Claude Code 를 지우자 둘째 계정이 같은 `claude-code` 를 가리켜 행이 `Added ✓` 에 머물렀고 Add 가 없었다.
    상태는 그대로 `in_roster`(앱이 열릴 때의 자동 등록이 기본 등록을 되살리지 않는다 — D173) 이고, `default_missing` 이 사람의 Add 를 연다."""
    from backend.accounts import identity
    monkeypatch.setattr(identity, "status", lambda *a, **kw: {"logged_in": False})
    _second_account(tmp_path, monkeypatch)
    row = _by_id(hc.scan())["claude"]
    assert row["status"] == hc.IN_ROSTER and row["default_missing"] is True
    assert row["suggested_id"] == "claude"
    assert "claude" not in {a["id"] for a in hc.adopt_all()["added"]}           # 자동 등록은 건너뛴다
    saved = hc.import_harness("claude", once=True)["agent"]
    assert saved["id"] == "claude" and saved["engine"]["model_id"] == "claude-code"
    after = _by_id(hc.scan())["claude"]
    assert after["default_missing"] is False and after["suggested_id"] is None


def test_an_added_row_names_the_registration_that_runs_the_cli(reg, tmp_path, monkeypatch):
    """Add agent 의 Sign in 은 로그인 창을 그 CLI 의 기본 등록으로 연다 — 행이 그 id 를 싣는다. 들이지 않은 행 · 계정만 남은 행 · 같은 id 의 다른 편은 None."""
    from backend.accounts import identity
    monkeypatch.setattr(identity, "status", lambda *a, **kw: {"logged_in": False})
    assert _by_id(hc.scan())["claude"]["agent_id"] is None
    _second_account(tmp_path, monkeypatch)
    assert _by_id(hc.scan())["claude"]["agent_id"] is None
    roster.save_agent({"id": "ghostly", "name": "Mine", "runtime": "cli", "engine": {"model_id": "claude-code"}, "source": "user"})
    rows = _by_id(hc.scan())
    assert rows["claude"]["agent_id"] == "ghostly"                                # 실행 선언으로 잇는다 — id 가 달라도
    assert rows["ghostly"]["status"] == hc.IN_ROSTER and rows["ghostly"]["agent_id"] is None
    pty = hc.adopt("ghostly", allow_pty=True)
    assert _by_id(hc.scan())["ghostly"]["agent_id"] == pty["id"] == "ghostly-2"   # pty 등록은 명령으로 잇는다


def test_with_several_registrations_of_one_cli_the_row_names_the_plain_local_one(reg, monkeypatch):
    """같은 CLI 를 띄우는 기본 등록이 여럿이면 로그인 창을 열 수 있는 것을 고른다 — 행과 같은 id, 그다음 WSL 이 아닌 것, 그다음 환경을 덧대지 않은 것.
    로스터 파일의 순서는 같은 조건끼리만 가른다."""
    import os
    from backend.accounts import identity
    monkeypatch.setattr(identity, "status", lambda *a, **kw: {"logged_in": False})
    wsl = {"runtime": "cli", "source": "user", "surface": "pty", "harness_mode": "inherit", "engine": {"command": "claude", "wsl_distro": "Ubuntu"}}
    roster.save_agent({"id": "in-wsl", "name": "WSL", **wsl})
    roster.save_agent({"id": "tuned", "name": "Tuned", "runtime": "cli", "source": "user",
                       "engine": {"model_id": "claude-code", "env": {"CLAUDE_CONFIG_DIR": "C:/somewhere" if os.name == "nt" else "/somewhere"}}})
    assert _by_id(hc.scan())["claude"]["agent_id"] == "tuned"                     # WSL 등록에는 로그인 창이 없다
    roster.save_agent({"id": "mine", "name": "Mine", "runtime": "cli", "source": "user", "engine": {"model_id": "claude-code"}})
    assert _by_id(hc.scan())["claude"]["agent_id"] == "mine"
    roster.save_agent({"id": "claude", "name": "Claude Code", **wsl})
    assert _by_id(hc.scan())["claude"]["agent_id"] == "claude"                    # 행과 같은 id 가 먼저다


def test_with_the_default_registration_present_an_account_changes_nothing(reg, tmp_path, monkeypatch):
    hc.adopt("claude")
    _second_account(tmp_path, monkeypatch)
    row = _by_id(hc.scan())["claude"]
    assert row["status"] == hc.IN_ROSTER and row["default_missing"] is False and row["suggested_id"] is None


def test_a_second_add_of_an_added_cli_is_refused_only_when_asked(reg):
    """Add agent 는 행이 다시 그려지기 전 몇 초 동안 한 번 더 눌릴 수 있었다 — 그때마다 `<id>-2` 가 생겼다. `once` 가 그 문을 닫고,
    부르지 않는 길(계정 등록의 `_plan` · 일반 CLI 의 옛 호출)은 예전 그대로이며, 다중 계정 제공자(claude)의 같은 기본 폴더 중복은 차단된다."""
    from backend.accounts import store as accounts

    hc.adopt("claude")
    with pytest.raises(hc.AlreadyAdded, match="Claude Code is already in your agents"):
        hc.import_harness("claude", once=True, dry_run=True)
    with pytest.raises(hc.AlreadyAdded):
        hc.import_harness("claude", once=True)
    assert [a["id"] for a in roster.list_agents()] == ["claude"]
    assert issubclass(hc.AlreadyAdded, ValueError)                             # ValueError 를 잡는 자리(자동 등록)는 그대로 돈다
    with pytest.raises(accounts.DuplicateAccountError, match="already connected"):
        hc.import_harness("claude")
    hc.adopt("measured-one")
    with pytest.raises(hc.AlreadyAdded):
        hc.import_harness("measured-one", once=True)
    assert hc.import_harness("measured-one")["agent"]["id"] == "measured-one-2"  # 다중 계정 제공자 밖 일반 CLI 는 once 없이는 옛 동작


def test_once_still_lets_a_cli_in_beside_another_agent_with_the_same_id(reg):
    """같은 id 의 다른 편 때문에 `in_roster` 인 행은 이 CLI 의 등록이 아니다 — `ghostly-2` 로 들어가야 한다(아래 명령 조인 시험과 같은 갈래)."""
    roster.save_agent({"id": "ghostly", "name": "x", "runtime": "cli",
                       "engine": {"model_id": "claude-code"}, "source": "user"})
    saved = hc.import_harness("ghostly", allow_pty=True, once=True)["agent"]
    assert saved["id"] == "ghostly-2" and saved["surface"] == "pty"


def test_an_add_that_meets_the_auto_register_registers_the_cli_once(reg, monkeypatch):
    """분야 05 의 잔여 — Add 의 단건 들이기는 자동 등록 잠금 밖이라, 앱이 열릴 때의 자동 등록이 목록을 읽은 뒤 Add 가 끼어들면 둘 다
    "아직 없다" 로 계산해 `claude-2` 가 생겼다. `once` 들이기는 같은 잠금 안에서 계산하고 쓴다 — 자동 등록이 끝난 뒤 Add 는 409 갈래다."""
    real_scan = hc.scan
    listed, add_done = threading.Event(), threading.Event()

    def scan(*a, **k):
        rows = real_scan(*a, **k)
        if not k.get("include_missing") and not listed.is_set():          # 자동 등록의 목록 읽기
            listed.set()
            add_done.wait(timeout=1.0)                                     # 잠금이 없으면 Add 가 이 사이에 끝난다
        return rows

    monkeypatch.setattr(hc, "scan", scan)
    results: dict[str, object] = {}

    def auto():
        results["auto"] = hc.adopt_all()

    def add():
        listed.wait(timeout=5)
        try:
            results["add"] = hc.import_harness("claude", once=True)
        except Exception as exc:  # noqa: BLE001 — 스레드의 예외를 시험이 본다
            results["add"] = exc
        finally:
            add_done.set()

    threads = [threading.Thread(target=auto), threading.Thread(target=add)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not any(t.is_alive() for t in threads)
    assert isinstance(results["add"], hc.AlreadyAdded), results            # 자동 등록이 먼저 들였다 — Add 는 두 번째를 만들지 않는다
    assert sorted(a["id"] for a in roster.list_agents()) == ["claude", "ghostly", "measured-one"]


def test_scan_says_which_rows_have_anything_to_launch(reg):
    """dsh 처럼 실측 argv 도 터미널 launch 도 없는 행은 Add 가 들일 길이 없다 — 화면이 Add 대신 Create agent 를 가리킨다."""
    doc = json.loads((reg / hc.CATALOG_FILE).read_text(encoding="utf-8"))
    next(r for r in doc["harnesses"] if r["id"] == "ghostly")["launch"] = []
    (reg / hc.CATALOG_FILE).write_text(json.dumps(doc), encoding="utf-8")
    rows = _by_id(hc.scan(include_missing=True))
    assert rows["ghostly"]["status"] == hc.INSTALLED and rows["ghostly"]["launchable"] is False
    assert rows["claude"]["launchable"] is True                                # models.json 행이 있다
    assert rows["measured-one"]["launchable"] is True                          # 실측 argv 가 있다
    assert rows["absent"]["launchable"] is True                                # launch 가 있다(안 깔렸을 뿐)


# ── 자동 등록 (D110) ──────────────────────────────────────────────────
def test_adopt_all_brings_in_everything_that_is_not_in_the_roster_yet(reg):
    """빈 로스터에서 한 번 부르면 이 기계의 것이 다 들어온다 — 사람이 안 누른다."""
    out = hc.adopt_all()
    got = {a["id"]: a for a in out["added"]}
    assert set(got) == {"claude", "ghostly", "measured-one"}
    assert got["claude"]["engine"]["model_id"] == "claude-code"     # 내장 어댑터를 가리킨다
    assert got["measured-one"]["engine"]["model_id"] == "measured-one"  # 실측 argv
    assert got["ghostly"]["surface"] == "pty"                        # 미측정 → 터미널
    # Orca 가 있어야 뜨는 것과 이미 있는 것은 건너뛴다 — 실패가 아니다
    assert {s["id"] for s in out["skipped"]} == {"teams"}
    assert out["errors"] == []


def test_an_expected_refusal_stays_quiet_on_the_screen(reg):
    """띄우는 선언이 없는 행(dsh)은 앱을 열 때마다 · Rescan 마다 같은 말을 한다 - 화면은 그 문장으로 가려 오류를 띄우지 않는다(`agentsCopy.js`)."""
    from _paths import REPO_ROOT

    source = (REPO_ROOT / "frontend" / "src" / "lib" / "agentsCopy.js").read_text(encoding="utf-8")
    expected = re.search(r"EXPECTED_ADOPT_ERROR = '([^']+)'", source).group(1)
    quiet = {"id": "quiet", "name": "Quiet", "detect": "ghostly", "launch": [], "inject": "argv", "orca_hosted": False, "headless": None, "measured": False}
    (reg / hc.CATALOG_FILE).write_text(json.dumps({"harnesses": [quiet]}), encoding="utf-8")
    out = hc.adopt_all()
    assert out["added"] == [] and [e["id"] for e in out["errors"]] == ["quiet"]
    assert expected in out["errors"][0]["error"]


def test_an_unexpected_failure_keeps_its_reason_in_the_log(reg, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise ValueError("private storage diagnostic")

    monkeypatch.setattr(roster, "save_agent", broken)
    with caplog.at_level("WARNING"):
        errors = hc.adopt_all()["errors"]
    assert len(errors) == 3 and {e["error"] for e in errors} == {"Check the installation and try adding this agent manually."}
    assert "private storage diagnostic" in caplog.text


def test_adopt_all_skips_what_is_already_there(reg):
    hc.adopt("claude")
    out = hc.adopt_all()
    assert "claude" not in {a["id"] for a in out["added"]}
    assert {"id": "claude", "status": hc.IN_ROSTER} in out["skipped"]


def test_adopt_all_is_idempotent(reg):
    """시작할 때마다 도는 경로다 — 두 번째부터는 아무것도 안 들여야 한다.

    ⚠️ pty 로 들인 편은 `models.json` 행이 없어 `model_id` 가 비어 있다. 조인을 그것만으로
    하면 `ghostly-2`·`ghostly-3` 이 매번 새로 생긴다(실측으로 잡혔다).
    """
    first = hc.adopt_all()
    second = hc.adopt_all()
    assert len(first["added"]) == 3 and second["added"] == []
    assert len(roster.list_agents()) == 3


def test_a_pty_agent_is_recognised_by_its_command_not_its_id(reg):
    """id 가 겹쳐 `ghostly-2` 로 들어갔어도 그 하네스는 이미 로스터에 있다."""
    roster.save_agent({"id": "ghostly", "name": "x", "runtime": "cli",
                       "engine": {"model_id": "claude-code"}, "source": "user"})
    saved = hc.adopt("ghostly", allow_pty=True)
    assert saved["id"] == "ghostly-2"
    assert _by_id(hc.scan())["ghostly"]["status"] == hc.IN_ROSTER
    assert _by_id(hc.scan())["ghostly"]["suggested_id"] is None


def test_adopt_all_never_calls_a_model(reg, monkeypatch):
    """⚠️ 프로브는 과금이다 — 자동 등록은 그 문을 절대 안 연다."""
    import backend.harness_probe as hp

    def boom(*a, **k):
        raise AssertionError("adopt_all 이 프로브를 불렀다 — 과금이 붙는다")

    monkeypatch.setattr(hp, "probe_agent_async", boom)
    monkeypatch.setattr(hp, "probe_agent", boom)
    assert len(hc.adopt_all()["added"]) == 3


def test_two_adopt_alls_at_once_register_each_cli_once(reg, monkeypatch):
    """S19 — Agents 띠의 `Rescan` 이 진입의 자동 등록과 겹쳐도 같은 CLI 가 두 번(`claude-2`) 들어오지 않는다(`_ADOPT_LOCK`).

    앞 호출이 목록을 읽은 뒤 뒤 호출이 끝날 때까지(최대 1초) 기다리게 해 겹침을 만든다. 잠금이 없으면 뒤 호출이 셋을 들이고, 앞
    호출이 낡은 목록으로 셋을 `-2` 로 한 번 더 들인다(`_plan` 에 IN_ROSTER 거절이 없다). 잠금이 있으면 뒤 호출은 앞 호출이 끝난 뒤에
    목록을 읽고 셋 다 `in_roster` 로 건너뛴다."""
    real_scan = hc.scan
    first_listed, second_done = threading.Event(), threading.Event()

    def scan(*a, **k):
        rows = real_scan(*a, **k)
        if not k.get("include_missing") and not first_listed.is_set():     # adopt_all 의 목록 읽기(들이기 안의 스캔은 아니다)
            first_listed.set()
            second_done.wait(timeout=1.0)
        return rows

    monkeypatch.setattr(hc, "scan", scan)
    results: dict[str, object] = {}

    def first():
        try:
            results["first"] = hc.adopt_all()
        except Exception as exc:  # noqa: BLE001 — 스레드의 예외를 시험이 본다
            results["first"] = exc

    def second():
        first_listed.wait(timeout=5)
        try:
            results["second"] = hc.adopt_all()
        except Exception as exc:  # noqa: BLE001
            results["second"] = exc
        finally:
            second_done.set()

    threads = [threading.Thread(target=first), threading.Thread(target=second)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not any(t.is_alive() for t in threads)
    assert all(isinstance(r, dict) for r in results.values()) and len(results) == 2, results
    added = [a["id"] for r in results.values() for a in r["added"]]
    assert sorted(added) == ["claude", "ghostly", "measured-one"]
    assert sorted(a["id"] for a in roster.list_agents()) == ["claude", "ghostly", "measured-one"]
    assert [m["id"] for m in storage.list_models()].count("measured-one") == 1     # 실측 argv 의 모델 행도 한 번


def test_scan_sees_a_cli_added_to_the_user_path_after_start(reg, monkeypatch):
    """S19 — 앱을 켠 뒤 깐 CLI. 설치기는 사용자 PATH(레지스트리)에 폴더를 더하고, 이 프로세스의 PATH 는 켤 때의 사본이다. 스캔이
    맨 앞에서 저장된 PATH 를 다시 읽으므로(`hostpath.refresh_path`, 셸 스위치) 백엔드를 다시 켜지 않고 그 CLI 가 보이고, 자동 등록이
    한 편 더 들인다. 레지스트리는 가짜 리더, `which` 는 이 프로세스의 PATH 를 보는 가짜다 — 실기계를 안 읽는다."""
    npm = r"C:\Users\u\AppData\Roaming\npm"
    saved_user = [r"C:\Users\u\AppData\Local\Microsoft\WindowsApps"]
    monkeypatch.setenv(hostpath.PATH_REFRESH_ENV, "1")
    monkeypatch.setenv("PATH", r"C:\WINDOWS\system32;C:\Users\u\AppData\Local\Microsoft\WindowsApps")    # 끝에 되돌린다
    monkeypatch.setattr(hostpath, "read_persisted_path", lambda: ([r"C:\WINDOWS\system32"], list(saved_user)))

    def which(name):
        on_path = {hostpath._path_key(e) for e in os.environ["PATH"].split(";")}
        if name == "fresh-cli":
            return npm + r"\fresh-cli.cmd" if hostpath._path_key(npm) in on_path else None
        return INSTALLED.get(name)

    monkeypatch.setattr(hc.shutil, "which", which)
    doc = json.loads((reg / hc.CATALOG_FILE).read_text(encoding="utf-8"))
    doc["harnesses"].append({"id": "fresh-cli", "name": "Fresh", "detect": "fresh-cli", "launch": ["fresh-cli"],
                             "inject": "argv", "orca_hosted": False, "headless": None, "measured": False})
    (reg / hc.CATALOG_FILE).write_text(json.dumps(doc), encoding="utf-8")

    assert "fresh-cli" not in _by_id(hc.scan())                           # 켤 때의 PATH 에는 없다
    saved_user.append(npm)                                                # 설치기가 사용자 PATH 에 npm 폴더를 더했다
    row = _by_id(hc.scan())["fresh-cli"]
    assert row["status"] == hc.INSTALLED and row["path"] == npm + r"\fresh-cli.cmd"
    assert os.environ["PATH"].split(";")[-1] == npm                       # 저장 순서 — 사용자 항목은 시스템 뒤
    assert "fresh-cli" in {a["id"] for a in hc.adopt_all()["added"]}       # Rescan → +1


def test_the_join_is_one_function(reg):
    """`row_for` — 로스터 id → 카탈로그 id → 명령 이름. 이 계산은 한 곳에만 있다."""
    assert hc.row_for("measured-one", None)["id"] == "measured-one"
    assert hc.row_for(None, "claude")["id"] == "claude"       # detect 로 조인
    assert hc.row_for("no-such", "no-such") is None


# ── 실측 기록 ─────────────────────────────────────────────────────────
def test_recording_a_measured_argv_survives_a_reload(reg):
    hc.record_headless("ghostly", ["ghostly", "-p", "{prompt}"], when="2026-08-26")
    row = hc.get("ghostly")
    assert row["headless"] == ["ghostly", "-p", "{prompt}"]
    assert row["measured"] is True and row["measured_on"] == "2026-08-26"
    assert _by_id(hc.scan())["ghostly"]["status"] == hc.READY


def test_the_catalog_file_stays_lf(reg):
    """git 추적 파일이고 이 레포의 HEAD 는 순수 LF 다."""
    hc.record_headless("ghostly", ["ghostly", "-p", "{prompt}"], when="2026-08-26")
    assert b"\r\n" not in (reg / hc.CATALOG_FILE).read_bytes()


def test_model_entry_refuses_to_invent_an_argv(reg):
    with pytest.raises(ValueError, match="no measured headless argv"):
        hc.model_entry(hc.get("ghostly"), agent_id="ghostly")


def test_scan_asks_the_declared_probe_before_the_auth_file(reg, tmp_path, monkeypatch):
    """S7 — 카드와 스캔이 같은 규칙(`availability.login_state`)을 쓴다. 파일 추측이 틀린 agy 는
    `auth_probe`(`agy models`)가 답한다. 실 CLI 는 안 띄운다 — 이음매를 갈아끼운다."""
    import subprocess

    from backend import availability

    models = json.loads((reg / "models.json").read_text(encoding="utf-8"))
    models.append({"id": "antigravity", "interface": "cli", "command": "agy", "agentic": True,
                   "auth_file": str(tmp_path / "never-there"),
                   "auth_probe": {"command": ["agy", "models"],
                                  "unauthenticated_marker": "not logged into Antigravity"}})
    (reg / "models.json").write_text(json.dumps(models), encoding="utf-8")
    doc = json.loads((reg / hc.CATALOG_FILE).read_text(encoding="utf-8"))
    doc["harnesses"].append({"id": "antigravity", "name": "Antigravity", "detect": "agy",
                             "launch": ["agy"], "inject": "flag-prompt-interactive",
                             "orca_hosted": False, "headless": None, "measured": False})
    (reg / hc.CATALOG_FILE).write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(hc.shutil, "which", lambda n: {**INSTALLED, "agy": "/bin/agy"}.get(n))

    monkeypatch.setattr(availability, "_run_auth_probe",
                        lambda cmd, *, timeout=None: subprocess.CompletedProcess(cmd, 0, "gemini\tGemini\n", ""))
    availability.clear_cache()
    assert _by_id(hc.scan())["antigravity"]["logged_in"] is True, "파일이 없어도 CLI 가 로그인됐다고 하면 True"

    monkeypatch.setattr(availability, "_run_auth_probe",
                        lambda cmd, *, timeout=None: subprocess.CompletedProcess(cmd, 1, "", "not logged into Antigravity"))
    availability.clear_cache()
    assert _by_id(hc.scan())["antigravity"]["logged_in"] is False
    # 프로브도 상태 명령도 없는 행은 파일이 말한다
    monkeypatch.setattr(agent_status, "official_asks", lambda doc: False)
    assert _by_id(hc.scan())["claude"]["logged_in"] is False


# ── S10 build-canvas — 사용자가 부르는 이름 ─────────────────────────────────────────────
def test_adopt_uses_the_display_name_table_over_the_catalog_name(reg):
    """카탈로그 `name`(`Claude`)은 D106 동결본이라 안 고친다 — 새 기계의 기본은 `DISPLAY_NAMES` 가 낸다(`Claude Code`)."""
    assert hc.display_name({"id": "claude", "name": "Claude"}) == "Claude Code"
    assert hc.display_name({"id": "codex", "name": "Codex"}) == "Codex"
    assert hc.display_name({"id": "ghost"}) == "ghost"
    saved = hc.adopt("claude")
    assert saved["name"] == "Claude Code" and saved["description"].startswith("Claude Code on this machine")


def test_scan_shows_the_same_display_name(reg):
    rows = _by_id(hc.scan(include_missing=True))
    assert rows["claude"]["name"] == "Claude Code"


def test_deleting_non_account_base_harness_excludes_auto_adopt_but_allows_manual_readd(reg):
    """계정 폴더가 없는 기본 CLI 하네스(예: cursor · ghostly)도 삭제하면 adopt_all 이 되살리지 않고, 수동 추가는 그대로 된다."""
    from backend.accounts import store

    adopted = hc.adopt_all()
    assert "ghostly" in {a["id"] for a in adopted["added"]}
    roster.delete_agent("ghostly")
    assert not roster.exists("ghostly")
    assert store.auto_adopt_excluded("ghostly")

    second = hc.adopt_all()
    assert "ghostly" not in {a["id"] for a in second["added"]}
    assert {"id": "ghostly", "status": "excluded"} in second["skipped"]
    assert not roster.exists("ghostly")

    # 수동 추가(adopt)는 자동 제외 표지와 무관하게 다시 들인다.
    readded = hc.adopt("ghostly", allow_pty=True)
    assert readded["id"] == "ghostly"
    assert roster.exists("ghostly")


