"""`nabla engine setup | status`(D648) — 멱등 준비와 열쇠를 찍지 않는 출력.

서버 없이 자기 `NABLA_ROOT`(= tmp)의 파일을 읽고 쓴다. 열쇠는 전부 시험 안에서 만든 가짜이고, 시험은 열쇠 파일을 읽어 그 값이 출력에 없는지만 잰다.
엔진 서버의 출처는 닫힌 포트다 - `status` 의 생존 확인이 실제 엔진에 닿지 않는다.
"""
from __future__ import annotations

import json
import os
import re

import pytest

from backend import audit, chat_engine, chat_engine_cli, cli, connection_keys, http_guard, tasks
from backend import connection_capabilities as groups                # 연결 능력 표는 코어다(D663)

from _chat_engine_world import dead_origin
from _paths import REPO_ROOT

pytestmark = pytest.mark.no_api_auth


@pytest.fixture
def root(tmp_path, monkeypatch):
    (tmp_path / "registry").mkdir()
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv(chat_engine.SERVER_ORIGIN_ENV, dead_origin())
    monkeypatch.delenv(chat_engine.WEB_ORIGIN_ENV, raising=False)
    monkeypatch.delenv(chat_engine.EMBED_SECRET_ENV, raising=False)
    return tmp_path


def run(capsys, *argv):
    code = cli.main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def key_on_disk(root) -> str:
    return connection_keys.read_key_file(root / "config" / "engine" / "connection.key")


def test_setup_creates_the_connection_key_file_and_secret_and_prints_only_paths_and_env_lines(root, capsys):
    code, out, err = run(capsys, "engine", "setup", "--server", "http://127.0.0.1:8100")
    assert code == 0, err
    key_path, secret_path = root / "config" / "engine" / "connection.key", root / "config" / "engine" / "embed-secret"
    key = key_on_disk(root)
    assert key not in out and key not in err
    assert chat_engine.read_embed_secret() not in out + err
    assert out.splitlines() == [
        f"Connection key file: {key_path}", f"Embed secret file: {secret_path}", "",
        "NABLA_CONTROL_PLANE_URL=http://127.0.0.1:8100", "NABLA_CONNECTION_ID=chat-engine",
        f"NABLA_CONNECTION_KEY_FILE={key_path}", f"NABLA_EMBED_SECRET_FILE={secret_path}",
        "NABLA_APP_ORIGINS=" + " ".join(["http://127.0.0.1:8100", *http_guard.ALLOWED_ORIGINS])]
    conn = tasks.get_connection("chat-engine")
    assert conn["kind"] == "local" and [name for name, on in conn["can"].items() if on] == ["chat_engine"]   # 엔진 연결은 이 능력 하나만
    assert connection_keys.verify(key)["id"] == "chat-engine"
    assert len(chat_engine.read_embed_secret()) == 64


def test_setup_names_every_origin_the_app_opens_on(root, capsys, monkeypatch):
    """엔진의 브라우저는 이 줄의 주소를 열지 않는다(D822) - 제어면과, 이 PC 의 브라우저가 자동 로그인을 받을 수 있는 허용 출처 전부(개발 화면 · tailnet)다."""
    allowed = ["http://localhost:5173", "https://my-pc.synthetic.ts.net", "http://127.0.0.1:8100"]
    monkeypatch.setattr(http_guard, "ALLOWED_ORIGINS", allowed)
    code, out, err = run(capsys, "engine", "setup", "--server", "http://127.0.0.1:8100")
    assert code == 0, err
    assert out.splitlines()[-1] == "NABLA_APP_ORIGINS=http://127.0.0.1:8100 http://localhost:5173 https://my-pc.synthetic.ts.net"


def test_setup_is_idempotent_and_rotate_key_replaces_only_the_key(root, capsys):
    assert run(capsys, "engine", "setup")[0] == 0
    first_key, first_secret = key_on_disk(root), chat_engine.read_embed_secret()
    first_conn = tasks.get_connection("chat-engine")
    code, out, _ = run(capsys, "engine", "setup")
    assert code == 0 and first_key not in out
    assert key_on_disk(root) == first_key and chat_engine.read_embed_secret() == first_secret
    assert tasks.get_connection("chat-engine") == first_conn
    assert run(capsys, "engine", "setup", "--rotate-key")[0] == 0
    rotated = key_on_disk(root)
    assert rotated != first_key and connection_keys.verify(first_key) is None and connection_keys.verify(rotated)["id"] == "chat-engine"
    assert chat_engine.read_embed_secret() == first_secret


def audit_summaries(root, kind: str) -> list[str]:
    audit.flush()
    rows = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [row["summary"] for row in rows if row.get("kind") == kind]


def test_setup_repairs_a_missing_key_file_and_turns_the_capability_back_on(root, capsys):
    assert run(capsys, "engine", "setup")[0] == 0
    old = key_on_disk(root)
    (root / "config" / "engine" / "connection.key").unlink()
    conn = tasks.get_connection("chat-engine")
    tasks.put_connection("chat-engine", {**conn, "can": {**conn["can"], "chat_engine": False}})
    code, _, err = run(capsys, "engine", "setup")
    assert code == 0, err
    assert connection_keys.verify(old) is None and connection_keys.verify(key_on_disk(root))["id"] == "chat-engine"
    assert groups.capability_on(tasks.get_connection("chat-engine")["can"], "local", "chat_engine")
    # 사람이 손으로 돌린 setup 이 넓힌 것은 화면(stderr)과 감사 줄이 따로 말한다 - 보통의 연결 저장과 섞이지 않는다
    assert "Turned the chat engine routes back on" in err and "Wrote a new connection key" in err
    assert chat_engine.REENABLED in audit_summaries(root, "connection_saved")


def test_setup_refuses_a_revoked_connection_and_a_remote_server(root, capsys):
    code, _, err = run(capsys, "engine", "setup", "--server", "http://192.168.1.20:8000")
    assert code == 1 and "loopback" in err
    assert run(capsys, "engine", "setup")[0] == 0
    tasks.revoke_connection("chat-engine")
    code, out, err = run(capsys, "engine", "setup")
    assert code == 1 and "revoked" in err and out == ""


# ── `--no-repair`: 사람 없이 도는 상주 띄우개(`serve-engine.ps1`)의 setup ── 사람이 좁힌 문을 다시 열지 않는다
def test_setup_without_repair_still_creates_a_missing_connection_and_its_first_key(root, capsys):
    code, out, err = run(capsys, "engine", "setup", "--no-repair")
    assert code == 0, err
    conn = tasks.get_connection("chat-engine")
    assert [name for name, on in conn["can"].items() if on] == ["chat_engine"]
    assert connection_keys.verify(key_on_disk(root))["id"] == "chat-engine"
    assert "NABLA_CONNECTION_ID=chat-engine" in out.splitlines()


def test_setup_without_repair_refuses_a_connection_a_person_turned_off(root, capsys):
    assert run(capsys, "engine", "setup")[0] == 0
    key = key_on_disk(root)
    conn = tasks.get_connection("chat-engine")
    tasks.put_connection("chat-engine", {**conn, "can": {**conn["can"], "chat_engine": False}})
    saved = len(audit_summaries(root, "connection_saved"))
    code, out, err = run(capsys, "engine", "setup", "--no-repair")
    assert code == chat_engine_cli.EXIT_REFUSED and out == "" and "turned off" in err
    assert not groups.capability_on(tasks.get_connection("chat-engine")["can"], "local", "chat_engine")     # 다시 켜지 않았다
    assert len(audit_summaries(root, "connection_saved")) == saved                                          # 아무것도 저장하지 않았다
    assert key_on_disk(root) == key and connection_keys.verify(key)["id"] == "chat-engine"


def test_setup_without_repair_does_not_issue_a_key_after_a_revoke(root, capsys):
    assert run(capsys, "engine", "setup")[0] == 0
    old = key_on_disk(root)
    connection_keys.revoke("chat-engine")
    code, out, err = run(capsys, "engine", "setup", "--no-repair")
    assert code == chat_engine_cli.EXIT_REFUSED and out == "" and "no key" in err
    assert connection_keys.status("chat-engine") is None and key_on_disk(root) == old                     # 새 열쇠도 새 파일도 없다
    assert audit_summaries(root, "connection_key_issued") == ["Connection key issued"]                       # 처음 setup 의 한 줄뿐이다
    # 사람이 손으로 돌리는 setup 은 지금처럼 새 열쇠를 낸다
    assert run(capsys, "engine", "setup")[0] == 0
    assert connection_keys.verify(key_on_disk(root))["id"] == "chat-engine"


def test_setup_without_repair_goes_on_where_a_first_run_ended_before_the_key(root, capsys, monkeypatch):
    """관리자 권한으로 켠 0.7.4 는 연결을 쓴 뒤 열쇠의 폴더에서 막혔다. 어떤 열쇠도 낸 적이 없으니 사람이 거둔 것이 아니고, 다음 준비가 첫 열쇠를 낸다."""
    def not_ours(path, **kwargs):
        raise OSError("Private storage must belong to this account")

    with monkeypatch.context() as refused:
        refused.setattr("backend.private_paths.private_directory", not_ours)
        with pytest.raises(OSError):
            chat_engine.setup(repair=False)
    made = tasks.get_connection("chat-engine")
    assert made is not None and connection_keys.status("chat-engine") is None and not connection_keys.store_path().exists()
    code, _, err = run(capsys, "engine", "setup", "--no-repair")
    assert code == 0, err
    assert tasks.get_connection("chat-engine") == made
    assert connection_keys.verify(key_on_disk(root))["id"] == "chat-engine"
    assert audit_summaries(root, "connection_key_issued") == ["Connection key issued"]


def test_the_resident_launcher_runs_setup_without_repair_and_refuses_on_its_refusal():
    """상주 띄우개(`scripts/windows/serve-engine.ps1`)는 사람 없이 돈다(`register-tasks.ps1 -IncludeEngine` - 로그온 + 1분 keep-alive). 그 setup 은 `--no-repair` 이고,
    setup 의 거절 코드(`EXIT_REFUSED`)를 스크립트가 같은 수로 읽어 엔진을 띄우지 않는 거절로 기록한다."""
    script = (REPO_ROOT / "scripts" / "windows" / "serve-engine.ps1").read_text(encoding="utf-8-sig")
    args = re.search(r"^\$setupArgs = @\((.*)\)$", script, re.M)
    assert args and "'setup'" in args.group(1) and "'--no-repair'" in args.group(1)
    assert re.search(rf"^\$setupRefused = {chat_engine_cli.EXIT_REFUSED}$", script, re.M)
    assert re.search(r"if \(\$setup\.Code -eq \$setupRefused\) \{ Stop-Refused ", script)


def test_setup_without_repair_restores_the_key_file_of_a_key_a_person_issued(root, capsys):
    assert run(capsys, "engine", "setup")[0] == 0
    issued = connection_keys.status("chat-engine")["issued_at"]
    (root / "config" / "engine" / "connection.key").unlink()
    code, _, err = run(capsys, "engine", "setup", "--no-repair")
    assert code == 0, err
    assert connection_keys.verify(key_on_disk(root))["id"] == "chat-engine"
    assert connection_keys.status("chat-engine")["issued_at"] == issued                                      # 회전이지 새 발급이 아니다


def test_setup_writes_the_secret_where_the_engine_was_told_to_read_it(root, capsys, tmp_path_factory, monkeypatch):
    folder = tmp_path_factory.mktemp("engine-secret")
    monkeypatch.setenv(chat_engine.EMBED_SECRET_ENV, str(folder / "embed.secret"))
    code, out, _ = run(capsys, "engine", "setup")
    assert code == 0 and f"NABLA_EMBED_SECRET_FILE={folder / 'embed.secret'}" in out
    assert len((folder / "embed.secret").read_text(encoding="utf-8").strip()) == 64
    assert not (root / "config" / "engine" / "embed-secret").exists()


def test_status_reports_the_setup_and_never_prints_the_key(root, capsys):
    code, out, _ = run(capsys, "engine", "status", "--json")
    state = json.loads(out)
    assert code == 0 and state["configured"] is False and state["reachable"] is False and state["problems"]
    code, out, _ = run(capsys, "engine", "status")
    assert code == 0 and "Engine server: not checked until setup is done" in out   # 갖추기 전에는 엔진을 두드리지 않는다(플랫폼 N7)
    assert run(capsys, "engine", "setup")[0] == 0
    code, out, _ = run(capsys, "engine", "status", "--json")
    state = json.loads(out)
    assert state["configured"] is True and state["problems"] == [] and state["webOrigin"] == chat_engine.DEFAULT_WEB_ORIGIN
    code, out, err = run(capsys, "engine", "status")
    assert code == 0 and out.startswith("Chat engine: set up") and "Engine server: not answering" in out
    assert key_on_disk(root) not in out + err


def test_status_after_setup_with_a_bad_web_origin_says_the_dead_server_is_not_answering(root, capsys, monkeypatch):
    """플랫폼 N7 수정 2 - 갖추기 전의 `status` 는 엔진을 두드리지 않는다. 갖춘 뒤 웹 출처만 틀리면 `configured` 는 거짓이지만 서버 출처는 두드렸다 -
    그 줄은 "확인하지 않음" 이 아니라 "답하지 않음" 이다."""
    probes = []
    real = chat_engine.probe_health
    monkeypatch.setattr(chat_engine, "probe_health", lambda origin, **kw: probes.append(origin) or real(origin, **kw))
    code, out, _ = run(capsys, "engine", "status")
    assert code == 0 and "Engine server: not checked until setup is done" in out and probes == []
    assert run(capsys, "engine", "setup")[0] == 0
    for web in ("https://synthetic.example", "http://localhost:43733"):                   # 루프백이 아님 · 서버와 다른 호스트
        monkeypatch.setenv(chat_engine.WEB_ORIGIN_ENV, web)
        code, out, _ = run(capsys, "engine", "status")
        assert code == 0 and out.startswith("Chat engine: not set up"), out
        assert "Engine server: not answering" in out and "not checked" not in out, out
    assert len(probes) == 2


def test_the_key_file_folder_is_private_to_this_account(root, capsys):
    from backend.private_paths import check_private

    assert run(capsys, "engine", "setup")[0] == 0
    check_private(root / "config" / "engine")
    if os.name != "nt":
        assert (root / "config" / "engine" / "connection.key").stat().st_mode & 0o077 == 0
