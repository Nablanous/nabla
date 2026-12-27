"""원자 쓰기와 사후 기록의 견고함(감사 S-10·S-18, 2026-09-25).

Windows 의 `os.replace` 는 대상 파일을 다른 핸들이 열고 있으면 PermissionError 로 실패한다(스크래치 재현). 재시도가
없어서 완주한 run 이 WS 결과로 `failed` 가 됐고, `nabla run --workspace --json` 은 stdout JSON 없이 exit 1 로
끝났다(rocket-designer 계약, 불변식 6). 설정 저장은 깨진 파일을 기본값으로 덮어써 고정 실행체를 지웠다.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time

import pytest
from starlette.testclient import TestClient

from backend import atomic_io, cli, storage

from _paths import REPO_ROOT
from _teams import solo

windows_only = pytest.mark.skipif(os.name != "nt", reason="공유 위반은 Windows 의 의미론이다")


@windows_only
def test_replace_waits_out_a_short_lived_reader(tmp_path):
    dst = tmp_path / "run.json"
    dst.write_text("{}", encoding="utf-8")
    fh = open(dst, "r", encoding="utf-8")          # 목록 조회가 run.json 을 읽는 그 몇 밀리초

    def release():
        time.sleep(0.3)
        fh.close()

    t = threading.Thread(target=release)
    t.start()
    atomic_io.write_json(dst, {"a": 1})
    t.join()
    assert json.loads(dst.read_text(encoding="utf-8")) == {"a": 1}
    assert not list(tmp_path.glob("*.tmp")), "tmp 가 남았다"


@windows_only
def test_a_reader_that_never_lets_go_fails_loudly_and_leaves_no_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(atomic_io, "RETRY_SECONDS", 0.2)
    dst = tmp_path / "x.json"
    dst.write_text("{}", encoding="utf-8")
    with open(dst, "r", encoding="utf-8"):
        with pytest.raises(PermissionError):
            atomic_io.write_json(dst, {"a": 1})
    assert not list(tmp_path.glob("*.tmp"))


@windows_only
def test_a_read_only_tmp_that_cannot_replace_is_still_removed(tmp_path, monkeypatch):
    import stat

    monkeypatch.setattr(atomic_io, "RETRY_SECONDS", 0.2)
    dst = tmp_path / "x.json"
    dst.write_text("{}", encoding="utf-8")
    dst.chmod(stat.S_IREAD)
    try:
        with pytest.raises(PermissionError):
            atomic_io.write_bytes(dst, b'{"a": 1}', mode=0o444)
        assert sorted(p.name for p in tmp_path.iterdir()) == ["x.json"]
    finally:
        for p in tmp_path.iterdir():
            p.chmod(stat.S_IREAD | stat.S_IWRITE)


def test_written_files_are_lf(tmp_path):
    p = tmp_path / "a.json"
    atomic_io.write_json(p, {"k": "v"})
    assert b"\r\n" not in p.read_bytes() and p.read_bytes().endswith(b"\n")


def test_create_only_publishes_complete_lf_text_and_never_replaces(tmp_path):
    path = tmp_path / "skills" / "probe.md"
    atomic_io.create_text(path, "첫 줄\n둘째 줄\n")
    before = path.read_bytes()
    assert before == "첫 줄\n둘째 줄\n".encode("utf-8")
    with pytest.raises(FileExistsError):
        atomic_io.create_text(path, "다른 내용\n")
    assert path.read_bytes() == before
    assert sorted(p.name for p in path.parent.iterdir()) == ["probe.md"]


def test_failed_create_only_publication_leaves_no_file_or_tmp(tmp_path, monkeypatch):
    path = tmp_path / "probe.md"

    def fail(*args):
        raise OSError("Synthetic link failure")

    monkeypatch.setattr(atomic_io.os, "link", fail)
    with pytest.raises(OSError, match="Synthetic"):
        atomic_io.create_text(path, "내용\n")
    assert list(tmp_path.iterdir()) == []


# ── CLI 계약: 사후 기록이 실패해도 run.json 과 종료 코드 ────────────────
def _git_repo(path):
    path.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"],
                   cwd=path, check=True)
    return path


def test_cli_prints_the_run_even_when_run_json_update_fails(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    team = solo()                                  # 노드 하나 — 지운 solo 프리셋과 같은 모양(`tests/_teams.py`)
    team["policy"]["workspace"] = "optional"
    path = tmp_path / "team.json"
    path.write_text(json.dumps(team, ensure_ascii=False), encoding="utf-8")
    repo = _git_repo(tmp_path / "ws")

    def boom(run_id, fields):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(storage, "update_run", boom)
    code = cli.main(["run", str(path), "q", "--mock", "--json", "--workspace", str(repo), "--no-branch"])
    out = capsys.readouterr()
    assert code == 0, out.err
    run = json.loads(out.out)                      # stdout 은 여전히 run.json 하나다
    assert run["status"] == "completed" and run["workspace"]["path"]
    assert "Could not record the workspace diff" in out.err


# ── 서버: 사후 기록 실패가 run 결과를 바꾸지 않는다 ──────────────────────
def test_server_run_stays_completed_when_the_post_run_record_fails(tmp_path, monkeypatch):
    import shutil

    from backend.executor.adapters.mock import MockAdapter
    from backend.main import create_app

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    storage.save_structure(solo())                 # 출하 팀이 없다 — 실행할 팀을 tmp 뿌리에 저장해 둔다
    real = storage.update_run

    def flaky(run_id, fields):
        if "source" in fields:
            raise PermissionError(5, "Access is denied")
        return real(run_id, fields)

    monkeypatch.setattr(storage, "update_run", flaky)
    app = create_app()
    app.state.adapter_factory = lambda e: MockAdapter(e)
    with TestClient(app) as c:
        rid = c.post("/api/runs", json={"query": "q", "structure_id": "solo", "source": "chat"}).json()["run_id"]
        for _ in range(200):
            r = c.get(f"/api/runs/{rid}").json()
            if r.get("status") != "running":
                break
            time.sleep(0.05)
    assert r["status"] == "completed", r
    result = app.state.manager.handles[rid].result      # WS `result` 로 나가는 것
    assert result["status"] == "completed"
    assert result.get("source") == "chat"               # 파일에 못 적은 필드는 메모리 결과에 얹는다


# ── 설정: 깨진 파일을 기본값으로 덮어쓰지 않는다 ──────────────────────────
def test_settings_save_refuses_to_overwrite_a_broken_file(tmp_path, monkeypatch):
    from backend.main import create_app

    reg = tmp_path / "registry"
    reg.mkdir()
    (reg / "settings.json").write_text("{ broken", encoding="utf-8")
    monkeypatch.setattr(storage, "registry_dir", lambda: reg)
    c = TestClient(create_app())
    r = c.put("/api/settings", json={"chat_defaults": {"mode": "agent"}})
    assert r.status_code == 409
    assert (reg / "settings.json").read_text(encoding="utf-8") == "{ broken"
    assert c.get("/api/settings").json()["chat_defaults"]["mode"] == "model"   # 읽기는 기본값으로 선다


def test_concurrent_run_json_patches_do_not_lose_each_other(tmp_path, monkeypatch):
    rd = tmp_path / "runs" / "2026-09-25" / "run_abc123def456"
    rd.mkdir(parents=True)
    (rd / "run.json").write_text(json.dumps({"run_id": "abc123def456", "status": "completed"}), encoding="utf-8")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    real_write = storage._write_run_json

    def slow_write(f, r):
        time.sleep(0.15)                             # 읽기와 쓰기 사이를 넓혀 경합을 확실히 만든다
        real_write(f, r)

    monkeypatch.setattr(storage, "_write_run_json", slow_write)
    t1 = threading.Thread(target=storage.update_run, args=("abc123def456", {"workspace": {"path": "x"}}))
    t2 = threading.Thread(target=storage.set_rating, args=("abc123def456", 5, "good"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    doc = json.loads((rd / "run.json").read_text(encoding="utf-8"))
    assert doc["workspace"] == {"path": "x"} and doc["rating"] == 5


@windows_only
def test_read_text_and_load_doc_absorb_transient_windows_sharing_violation(tmp_path, monkeypatch):
    from pathlib import Path

    from backend import sessions

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    sid = "20261124-220000-abcd"
    path = sessions.sessions_dir() / f"{sid}.json"
    atomic_io.write_json(path, {"id": sid, "visibility": sessions.SHARED, "project_key": "pk_1"})
    real_read_text = Path.read_text
    calls = {"n": 0}

    def flaky_read_text(self, *args, **kwargs):
        if self == path and calls["n"] < 2:
            calls["n"] += 1
            raise PermissionError(5, "Access is denied", str(self))
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky_read_text)
    loaded = sessions.load_doc(sid)
    assert loaded is not None and loaded["id"] == sid and calls["n"] == 2


@windows_only
def test_update_doc_propagates_file_busy_and_preserves_existing_session(tmp_path, monkeypatch):
    from pathlib import Path

    from backend import sessions

    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(atomic_io, "RETRY_SECONDS", 0.05)
    sid = "20261124-220100-beef"
    path = sessions.sessions_dir() / f"{sid}.json"
    original = {"id": sid, "visibility": sessions.SHARED, "project_key": "pk_keep", "messages": [{"role": "user", "text": "keep"}]}
    atomic_io.write_json(path, original)
    before = path.read_bytes()
    real_read_text = Path.read_text

    def locked_read_text(self, *args, **kwargs):
        if self == path:
            raise PermissionError(32, "Sharing violation", str(self))
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked_read_text)
    called = False

    def mutate(prev):
        nonlocal called
        called = True
        return {"id": sid, "visibility": sessions.SHARED, "project_key": "pk_overwrite", "messages": []}

    with pytest.raises(atomic_io.FileBusy):
        sessions.update_doc(sid, mutate)
    assert called is False
    assert path.read_bytes() == before


@windows_only
def test_what_an_agent_is_never_reads_as_missing_while_its_file_is_being_saved(tmp_path, monkeypatch):
    """저장이 파일을 갈아 끼우는 몇 밀리초에 겹친 읽기(F58) - 첫 화면의 500 이 되거나, 예외를 잡는 자리에서는 있는 것이 없는 것이 됐다: 꺼진 에이전트, 지시문 없는 턴, 계정 없음."""
    from pathlib import Path

    from backend import agent_bindings, agent_profiles, agent_prompts, agent_specs, chat_engine, chat_engines, chat_yolo, default_model, projects, roster

    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    agent = {"id": "a1", "name": "A1", "runtime": "cli", "engine": {"model_id": "m1"}, "harness": {"soul": "a1.md"}}
    for rel, doc in {"registry/models.json": [{"id": "m1", "interface": "cli", "command": "x"}], "registry/roster/a1.json": agent, "config/agent-state/a1.json": {"enabled": False},
                     "config/projects.json": {"schema": 1, "projects": []}, "config/agent-bindings/a1.json": {"agent": "a1", "base_agent": "base"},
                     "config/engine-agents.json": {"schema": 1, "agents": {"a1": {"enabled": True}}}, "config/chat-engines.json": {"schema": 1, "engines": {"codex": {"enabled": False}}},
                     "config/chat-yolo.json": {"schema": 1, "agents": ["a1"]}, "registry/settings.json": {"x": 1}}.items():
        atomic_io.write_json(tmp_path / rel, doc)
    atomic_io.write_text(tmp_path / "registry/souls/a1.md", "Be brief.\n")
    held: set[Path] = set()

    def busy_once(real):
        def read(self, *args, **kwargs):
            if tmp_path in self.parents and self not in held:
                held.add(self)
                raise PermissionError(5, "Access is denied", str(self))
            return real(self, *args, **kwargs)
        return read

    monkeypatch.setattr(Path, "read_text", busy_once(Path.read_text))
    monkeypatch.setattr(Path, "read_bytes", busy_once(Path.read_bytes))

    def fresh(read):
        held.clear()
        got = read()
        assert held, "nothing was read"
        return got

    for rows in (storage.read_model_rows, roster.model_rows):
        assert [m["id"] for m in fresh(rows)] == ["m1"]
    assert list(fresh(default_model.raw_catalog)) == ["m1"]
    assert fresh(lambda: roster.get_agent("a1"))["enabled"] is False
    assert fresh(lambda: agent_specs.read_persona(agent)) == fresh(lambda: agent_profiles._read_soul_text("a1.md")) == "Be brief.\n"
    assert fresh(lambda: agent_prompts._read_soul("a1.md")) == "Be brief."
    assert fresh(lambda: agent_bindings.get("a1"))["base_agent"] == "base"
    assert fresh(lambda: projects._read(projects._registry_path()))["projects"] == []
    assert fresh(chat_engine.settings_state)[1] is None and fresh(chat_engines.store_state)[1] is None
    assert fresh(lambda: chat_yolo.enabled("a1", root=tmp_path)) is True
    assert fresh(storage._settings_file_doc) == {"x": 1}


# ── 적을 수 있는가(서버의 건강 확인) ──────────────────────────────────────
def test_a_folder_with_room_can_store_and_keeps_nothing_behind(tmp_path):
    assert atomic_io.can_store(tmp_path) is True
    assert list(tmp_path.iterdir()) == []


def test_a_nearly_full_disk_a_refused_write_and_a_missing_folder_cannot_store(tmp_path, monkeypatch):
    assert atomic_io.can_store(tmp_path / "gone") is False
    assert atomic_io.can_store(tmp_path, room=1 << 62) is False

    def refused(*_a, **_k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(atomic_io, "write_bytes", refused)
    assert atomic_io.can_store(tmp_path) is False
