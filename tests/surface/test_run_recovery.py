"""강제로 끝난 프로세스가 남긴 run 을 재개할 수 있게 닫는다(2차 감사 V2-S-3·V2-E-18).

평가자 재현(`adv_shutdown.py` + :8791 인스턴스 강제 종료): run 이 도는 중에 서버를 TerminateProcess 로 끝내면 run.json 이
없고 live.json 만 남았다. 다시 띄운 서버의 `/api/runs/active` 는 그것을 최대 15분 동안 `source=cli` 로 보였고, 목록에는
없었고, `POST /resume` 은 404 였다. 정상 종료(lifespan)는 `stopped` 로 남는다 — 그 갈래도 같이 잠근다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import hostpath, main as main_mod, procinfo, run_manager, run_recovery, storage
from backend.executor.adapters.mock import MockAdapter

import _serve_env as se
from _paths import REPO_ROOT

DEAD_PID = 4_000_000          # 이 번호의 프로세스는 없다(Windows·Linux 의 pid 상한 근처 밖)


def _solo(node: str = "solo") -> dict:
    return {"meta": {"id": "recov", "name": "recov", "version": 1, "status": "draft"},
            "graph": {"nodes": [{"id": node, "model": {"id": "claude-code"}, "role_prompt": "do"}],
                      "edges": [], "parallel_groups": [], "final_output": node},
            "policy": {"max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 0}}


@pytest.fixture
def root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    (tmp_path / "runs").mkdir()
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    return tmp_path


def _orphan(root: Path, rid: str, *, owner_pid: int = DEAD_PID, owner_started: float = 1.0,
            events: list[dict] | None = None, with_live: bool = True, launch_extra: dict | None = None) -> Path:
    """강제 종료가 남기는 모양 — launch.json·live.json·events.ndjson, run.json 없음. `launch_extra` 는 launch.json 에 더할 칸이다."""
    d = root / "runs" / "2026-09-25" / f"run_{rid}"
    d.mkdir(parents=True)
    (d / "launch.json").write_text(json.dumps({
        "run_id": rid, "owner": {"pid": owner_pid, "started_at": owner_started, "kind": "server"},
        "structure": _solo(), "query": "the whole question", "mode": "manual", "permission": "edits",
        "attachments": [], "workspace": None, "source": "chat", "platform_agent": None, "resumed_from": None,
        **(launch_extra or {}),
    }), encoding="utf-8")
    if with_live:
        (d / "live.json").write_text(json.dumps({
            "pid": owner_pid, "pid_started_at": owner_started, "run_id": rid, "structure_id": "recov",
            "query": "the whole question", "calls": 1, "started_at": time.time() - 5}), encoding="utf-8")
    evs = events if events is not None else [
        {"event": "run_start", "run_id": rid, "node_states": {"solo": {"state": "idle"}}, "ts": "2026-09-25T07:24:08Z"},
        {"event": "node_state", "node": "solo", "state": "running", "iteration": 1, "ts": "2026-09-25T07:24:09Z"},
    ]
    (d / "events.ndjson").write_text("".join(json.dumps(e) + "\n" for e in evs), encoding="utf-8")
    return d


# ── 정상 종료(평가자 adv_shutdown.py) ─────────────────────────────────────
def test_graceful_shutdown_leaves_a_stopped_run_json(root):
    app = main_mod.create_app()
    app.state.adapter_factory = lambda e: MockAdapter(e, hang_nodes={"solo"})
    with TestClient(app) as c:
        rid = c.post("/api/runs", json={"query": "q", "structure": _solo()}).json()["run_id"]
        for _ in range(200):
            runs = c.get("/api/runs/active").json()["runs"]
            if any(r["run_id"] == rid and r["active_nodes"] for r in runs):
                break
            time.sleep(0.02)
        run_dir = Path(app.state.manager.handles[rid].runner.run_dir)
        launch = json.loads((run_dir / "launch.json").read_text(encoding="utf-8"))
        assert launch["owner"]["pid"] == os.getpid() and launch["query"] == "q"
        beat = json.loads((run_dir / "live.json").read_text(encoding="utf-8"))
        assert beat["pid"] == os.getpid() and beat["pid_started_at"] == procinfo.self_started_at()
    doc = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert doc["status"] == "stopped" and "recovered" not in doc


# ── 강제 종료(TerminateProcess) — 진짜 프로세스를 죽인다 ─────────────────────
_CHILD = textwrap.dedent("""
    import json, os, sys, time
    from pathlib import Path
    from backend import hostpath
    hostpath.scratch_root = lambda: Path(os.environ["RECOV_SCRATCH"])
    from starlette.testclient import TestClient
    from backend.executor.adapters.mock import MockAdapter
    from backend.main import create_app
    app = create_app()
    factory = lambda e: MockAdapter(e, hang_nodes={"solo"})
    factory.spends_money = False        # 비용 문(Nebula N1 design §6.8)은 환경 변수가 아니라 공장의 자기 선언으로 비킨다 - 이 자식은 pytest 봉인 밖이다
    app.state.adapter_factory = factory
    with TestClient(app) as c:
        r = c.post("/api/runs", json={"query": "q-killed", "structure": json.loads(os.environ["RECOV_STRUCT"])})
        print(r.json()["run_id"], flush=True)
        time.sleep(300)
""")


def test_a_killed_server_run_is_recovered_and_resumable(root, monkeypatch):
    scratch = Path(hostpath.scratch_root())
    # 실프로세스 시험의 env 한 벌(`tests/_serve_env.py`) — 홈이 tmp 이고 mock 이라 자식의 사용량 예열이 실홈 자격증명으로 벤더를
    # 부르지 않는다(예전 조립은 홈을 그대로 두었다). 어댑터는 자식이 스스로 심는다.
    env = se.serve_env(root, root, scratch / "recov-public", NABLA_ALLOWED_HOSTS="testserver",
                       RECOV_SCRATCH=str(scratch), RECOV_STRUCT=json.dumps(_solo()))
    child = subprocess.Popen([sys.executable, "-c", _CHILD], cwd=str(REPO_ROOT), env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        rid = child.stdout.readline().strip()
        assert rid, "child did not start a run"
        run_dir = next((root / "runs").glob(f"*/run_{rid}"))
        deadline = time.monotonic() + 30
        # 하트비트(live.json)와 노드 스크래치는 순서가 정해져 있지 않다 — 리눅스에서는 하트비트가 먼저 써져서 스크래치를
        # 기다리지 않던 단언이 간헐적으로 빨강이었다(2026-09-25 WSL 재현). 둘 다 생길 때까지 기다린다.
        while time.monotonic() < deadline and not ((run_dir / "live.json").is_file() and (scratch / rid).is_dir()):
            time.sleep(0.05)
        assert (run_dir / "launch.json").is_file() and (run_dir / "live.json").is_file()
        assert (scratch / rid).is_dir(), "the node scratch should exist while the run is going"
    finally:
        child.kill()                                   # TerminateProcess — 정상 종료 코드가 돌지 않는다
        child.wait(timeout=30)
    assert not (run_dir / "run.json").exists()        # 강제 종료가 남기는 모양(감사 재현)

    app = main_mod.create_app()                          # 다시 띄운 서버(기동 복구는 아래에서 따로 잰다)
    app.state.adapter_factory = lambda e: MockAdapter(e)
    c = TestClient(app)
    active = c.get("/api/runs/active").json()["runs"]
    assert rid not in {r["run_id"] for r in active}, "a dead server's run must not look live (was: source=cli, 15 min)"
    doc = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))   # active 가 죽은 소유자를 보고 닫았다
    assert doc["status"] == "stopped" and doc["recovered"]["reason"] == "owner_process_gone"
    assert doc["query"] == "q-killed" and doc["node_states"]["solo"]["state"] == "stopped"
    assert not (scratch / rid).exists(), "the orphan's node scratch is removed like the runner would"
    assert rid in {r["run_id"] for r in c.get("/api/runs").json()["runs"]}
    r = c.post(f"/api/runs/{rid}/resume")
    assert r.status_code == 200, r.text                # 예전엔 404 "Run not found"
    assert r.json()["resumed_from"] == rid


@pytest.mark.parametrize("status", ["evaluating", "unsure", None])
def test_recovery_keeps_decision_checkpoint_without_rewriting_older_records(root, status):
    from backend import atomic_io
    from backend.executor.decision_steps import CHECKPOINT

    d = _orphan(root, "orphan000099")
    if status:
        atomic_io.write_json(d / CHECKPOINT, {"a" * 64: status})
    recovered = run_recovery.recover(d)
    assert recovered["status"] == "stopped"
    if status:
        assert recovered["decision_steps"] == {"a" * 64: status}
    else:
        assert "decision_steps" not in recovered


def test_startup_recovers_orphans_before_serving(root):
    d = _orphan(root, "orphan000001")
    app = main_mod.create_app()
    with TestClient(app):
        pass
    doc = json.loads((d / "run.json").read_text(encoding="utf-8"))
    assert doc["status"] == "stopped" and doc["recovered"]["owner"]["pid"] == DEAD_PID
    assert doc["permission"] == "edits" and doc["plan_mode"] is False and doc["source"] == "chat"


def test_resume_recovers_on_demand(root):
    _orphan(root, "orphan000002")
    app = main_mod.create_app()
    app.state.adapter_factory = lambda e: MockAdapter(e)
    r = TestClient(app).post("/api/runs/orphan000002/resume")
    assert r.status_code == 200, r.text


def test_cli_resume_recovers_on_demand(root, capsys):
    from backend import cli

    _orphan(root, "orphan000003")
    code = cli.main(["resume", "orphan000003", "--mock", "--json"])
    out = capsys.readouterr()
    assert code == 0, out.err
    assert json.loads(out.out)["resumed_from"] == "orphan000003"


# ── Chat 의 권한 칸(D520 · PR #285 6차 리뷰) ──────────────────────────────
CHAT = "20261029-120000-ab12"


def test_the_launch_record_and_the_recovered_run_keep_the_chat_fields(root):
    """강제 종료된 Chat run 의 복구 기록이 Approve everything · 고른 칸 · 대화 id 를 잇는다 — 안 이으면 복구된 run 을 재개할 때 재검사와 승인 좁힘이 사라진다.
    launch.json 은 러너가 가진 칸만 쓴다(그 칸을 모르는 러너는 남기지 않는다)."""
    from types import SimpleNamespace

    d = root / "runs" / "2026-09-25" / "run_launch000001"
    runner = SimpleNamespace(run_dir=d, run_id="launch000001", workspace=None, structure=_solo(), query="q", mode="chat",
                             permission="full", attachments=[], resumed_from=None, approval_mode="all",
                             chat_permission="approve", chat_session_id=CHAT)
    run_recovery.write_launch(runner, kind="server")
    launch = json.loads((d / "launch.json").read_text(encoding="utf-8"))
    assert {k: launch[k] for k in ("approval_mode", "chat_permission", "chat_session_id")} == {
        "approval_mode": "all", "chat_permission": "approve", "chat_session_id": CHAT}
    plain = SimpleNamespace(**{**vars(runner), "run_dir": root / "runs" / "2026-09-25" / "run_launch000002", "run_id": "launch000002"})
    for key in ("approval_mode", "chat_permission", "chat_session_id"):
        delattr(plain, key)
    run_recovery.write_launch(plain, kind="server")
    assert not {"approval_mode", "chat_permission", "chat_session_id"} & set(json.loads(
        (root / "runs" / "2026-09-25" / "run_launch000002" / "launch.json").read_text(encoding="utf-8")))

    o = _orphan(root, "chatorphan01", launch_extra={"approval_mode": "all", "chat_permission": "approve", "chat_session_id": CHAT})
    doc = run_recovery.recover(o)
    assert {k: doc[k] for k in ("approval_mode", "chat_permission", "chat_session_id")} == {
        "approval_mode": "all", "chat_permission": "approve", "chat_session_id": CHAT}


def test_a_recovered_command_turn_resumes_with_the_exact_command(root, capsys):
    """`/` 명령 턴(D533)의 시작 기록과 복구 기록이 그 표지를 잇고, CLI 재개가 프롬프트를 다시 질문 글 그대로 짓는다 — 잇지 않으면 패스스루의 꼬리(여기서는
    계획 모드 안내)가 명령의 인자로 붙는다. 그 칸을 모르는 러너의 시작 기록에는 표지가 없다."""
    from types import SimpleNamespace

    from backend import cli

    d = root / "runs" / "2026-09-25" / "run_launch000003"
    runner = SimpleNamespace(run_dir=d, run_id="launch000003", workspace=None, structure=_solo(), query="/compact", mode="chat",
                             permission="plan", attachments=[], resumed_from=None, cli_command=True)
    run_recovery.write_launch(runner, kind="server")
    assert json.loads((d / "launch.json").read_text(encoding="utf-8"))["cli_command"] is True
    plain = SimpleNamespace(**{**vars(runner), "run_dir": root / "runs" / "2026-09-25" / "run_launch000004", "run_id": "launch000004"})
    del plain.cli_command
    run_recovery.write_launch(plain, kind="server")
    assert "cli_command" not in json.loads((plain.run_dir / "launch.json").read_text(encoding="utf-8"))

    raw = _solo()
    raw["graph"]["nodes"][0]["raw"] = True
    _orphan(root, "cliorphan001", launch_extra={"structure": raw, "query": "/compact", "mode": "chat", "permission": "plan",
                                                "cli_command": True})
    code = cli.main(["resume", "cliorphan001", "--mock", "--json"])
    out = capsys.readouterr()
    assert code == 0, out.err
    resumed = json.loads(out.out)
    assert resumed["resumed_from"] == "cliorphan001" and resumed["cli_command"] is True
    assert [ex["prompt_composed"] for ex in resumed["node_executions"]] == ["/compact"]
    assert storage.get_run("cliorphan001")["cli_command"] is True, "복구 기록이 표지를 잇는다"


def test_a_recovered_approve_everything_run_resumes_bound_to_every_action(root):
    """복구된 Approve everything run 의 웹 재개 — 같은 판정을 다시 하고 새 run 을 승인 대기열에 `all` 로 다시 묶으며 대화도 잇는다. Approve everything 턴은
    권한을 싣지 않아 run 권한이 full 이다. 도우미의 기본(edits)을 그대로 둔 기록은 단을 함께 실은 꼴이라 복구된 것이어도 재개가 거절한다(PR #285 10차 리뷰)."""
    _orphan(root, "chatorphan02", launch_extra={"approval_mode": "all", "chat_permission": "approve", "chat_session_id": CHAT, "permission": "full"})
    _orphan(root, "chatorphan05", launch_extra={"approval_mode": "all", "chat_permission": "approve", "chat_session_id": CHAT})
    app = main_mod.create_app()
    app.state.adapter_factory = lambda e: MockAdapter(e)
    with TestClient(app) as c:
        r = c.post("/api/runs/chatorphan02/resume")
        assert r.status_code == 200, r.text
        new_id = r.json()["run_id"]
        assert app.state.manager.approvals._runs[new_id] == {"mode": "all", "conversation": CHAT}
        c.post(f"/api/runs/{new_id}/stop")
        combined = c.post("/api/runs/chatorphan05/resume")
        assert combined.status_code == 400, combined.text
        assert "can't be combined with a permission mode" in combined.json()["detail"]


def test_cli_resume_refuses_a_recovered_approve_everything_run_and_keeps_the_mode_of_others(root, capsys):
    """CLI 재개 — 복구된 Approve everything run 은 거절하고(종료 코드 2, 웹 재개로 보낸다), 다른 칸으로 시작한 run 은 같은 판정을 다시 한 뒤 돌고, 새 run 의
    기록이 고른 칸과 대화 id 를 남긴다 — 그 run 을 다시 재개해도 같은 판정을 한다(PR #285 6차 리뷰: CLI 재개를 거친 run 의 다음 재개가 검사를 건너뛰었다)."""
    from backend import cli

    _orphan(root, "chatorphan03", launch_extra={"approval_mode": "all", "chat_permission": "approve", "chat_session_id": CHAT})
    assert cli.main(["resume", "chatorphan03", "--mock", "--json"]) == 2
    assert "Run asks for approval before every action" in capsys.readouterr().err
    _orphan(root, "chatorphan04", launch_extra={"chat_permission": "plan", "chat_session_id": CHAT})
    code = cli.main(["resume", "chatorphan04", "--mock", "--json"])
    out = capsys.readouterr()
    assert code == 0, out.err
    resumed = json.loads(out.out)
    assert resumed["resumed_from"] == "chatorphan04"
    assert resumed["chat_permission"] == "plan" and resumed["chat_session_id"] == CHAT
    saved = storage.get_run(resumed["run_id"])
    assert saved["chat_permission"] == "plan" and saved["chat_session_id"] == CHAT


# ── 건드리지 않는 경우 ─────────────────────────────────────────────────
def test_a_live_owner_is_never_recovered_even_with_a_stale_heartbeat(root):
    me = procinfo.self_identity("server")
    d = _orphan(root, "alive0000001", owner_pid=me["pid"], owner_started=me["started_at"])
    old = time.time() - 3600
    os.utime(d / "live.json", (old, old))              # 한 시간 동안 조용한 노드 — 옛 규칙이면 죽은 것으로 봤다
    assert run_recovery.recover(d) is None and not (d / "run.json").exists()
    active = run_manager._disk_live_runs(set())
    assert [r["run_id"] for r in active] == ["alive0000001"]
    assert run_manager._run_is_done("alive0000001", d, {}) is False


def test_an_existing_run_json_is_never_overwritten(root):
    d = _orphan(root, "done00000001")
    (d / "run.json").write_text(json.dumps({"run_id": "done00000001", "status": "completed"}), encoding="utf-8")
    assert run_recovery.recover(d) is None
    assert json.loads((d / "run.json").read_text(encoding="utf-8"))["status"] == "completed"


def test_old_runs_without_a_launch_record_are_left_alone(root):
    d = _orphan(root, "oldrun000001")
    (d / "launch.json").unlink()
    assert run_recovery.recover(d) is None and not (d / "run.json").exists()
    assert run_manager._disk_live_runs(set()) == []    # 죽은 소유자는 도는 run 으로 보이지 않는다
    assert run_manager._run_is_done("oldrun000001", d, {}) is True


def test_a_reused_pid_counts_as_a_dead_owner(root):
    me = procinfo.self_identity("server")
    d = _orphan(root, "reused000001", owner_pid=me["pid"], owner_started=me["started_at"] - 1000)
    assert run_recovery.owner_alive(d) is False
    assert run_recovery.recover(d)["status"] == "stopped"


def test_folded_node_states_close_open_nodes_as_interrupted(root):
    d = _orphan(root, "fold00000001", events=[
        {"event": "run_start", "node_states": {"a": {"state": "idle"}, "b": {"state": "idle"}, "c": {"state": "idle"}}},
        {"event": "node_state", "node": "a", "state": "running", "ts": "2026-09-25T00:00:01Z"},
        {"event": "node_state", "node": "a", "state": "done", "ts": "2026-09-25T00:00:02Z"},
        {"event": "node_state", "node": "b", "state": "queued", "ts": "2026-09-25T00:00:03Z"},
        "not json at all",
    ])
    with (d / "events.ndjson").open("a", encoding="utf-8") as fh:
        fh.write('{"event": "node_state", "node": "c", "sta')     # 쓰는 도중에 죽은 줄
    doc = run_recovery.recover(d)
    states = doc["node_states"]
    assert states["a"]["state"] == "done" and states["a"]["ended_at"] == "2026-09-25T00:00:02Z"
    assert states["b"] == {"state": "stopped", "reason": "interrupted", "ended_at": "2026-09-25T00:00:03Z"}
    assert states["c"]["state"] == "idle"
    assert doc["node_executions"] == [] and doc["totals"]["tokens_complete"] is False


# ── 쓰다 만 하트비트(2026-09-29 main CI ubuntu 간헐 빨강) ──────────────────────────────────
# 러너가 live.json 을 자리에서 잘라 쓰던 시절, 그 사이에 프로세스가 강제로 끝나면 파싱 안 되는 파일이 남았고 `_disk_live_runs`
# 는 그것을 그냥 건너뛰었다 — run.json 이 영영 안 써져서 `test_a_killed_server_run_is_recovered_and_resumable` 가 가끔 run.json 을
# 못 찾고 죽었다(활성 목록 단언은 통과한 뒤였다). 소유자의 신원은 launch.json 도 안다.
TORN_HEARTBEATS = [
    pytest.param("", id="empty-after-truncate"),
    pytest.param('{"pid": 4000000, "pid_started_at": 1.0, "run_id": "torn', id="cut-mid-json"),
    pytest.param("\x00" * 64, id="nul-filled"),
    pytest.param("[]", id="not-an-object"),
]


@pytest.mark.parametrize("torn", TORN_HEARTBEATS)
def test_a_torn_heartbeat_does_not_hide_a_dead_owner(root, torn):
    d = _orphan(root, "torn00000001")
    (d / "live.json").write_text(torn, encoding="utf-8")
    assert run_manager._disk_live_runs(set()) == []
    doc = json.loads((d / "run.json").read_text(encoding="utf-8"))   # launch.json 의 신원이 소유자의 죽음을 알렸다
    assert doc["status"] == "stopped" and doc["recovered"]["reason"] == "owner_process_gone"
    assert doc["query"] == "the whole question"                        # 재개에 필요한 시작 조건은 launch.json 에서 왔다


@pytest.mark.parametrize("torn", TORN_HEARTBEATS)
def test_a_torn_heartbeat_of_a_live_owner_is_left_alone(root, torn):
    me = procinfo.self_identity("server")
    d = _orphan(root, "torn00000002", owner_pid=me["pid"], owner_started=me["started_at"])
    good = (d / "live.json").read_text(encoding="utf-8")
    (d / "live.json").write_text(torn, encoding="utf-8")
    assert run_manager._disk_live_runs(set()) == []            # 이번 조회에서만 빠진다 — 닫지 않는다
    assert not (d / "run.json").exists()
    (d / "live.json").write_text(good, encoding="utf-8")       # 다음 하트비트가 정상이면 다시 도는 run 으로 보인다
    assert [r["run_id"] for r in run_manager._disk_live_runs(set())] == ["torn00000002"]


def test_an_unreadable_heartbeat_does_not_hide_a_dead_owner(root, monkeypatch):
    """Windows 에서는 방금 바꿔 끼운 live.json 을 백신·다른 프로세스가 잠깐 쥐어 열기가 PermissionError 다 — 강제 종료 직후 재던
    반복에서 읽는 쪽이 실제로 그 오류를 봤다(내용은 나중에 온전했다). 못 읽는 것과 잘린 것은 같은 갈래다."""
    d = _orphan(root, "torn00000005")
    real_read = Path.read_text

    def deny(self, *a, **k):
        if self.name == "live.json":
            raise PermissionError(13, "Permission denied")
        return real_read(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", deny)
    assert run_manager._disk_live_runs(set()) == []
    doc = json.loads(real_read(d / "run.json", encoding="utf-8"))
    assert doc["status"] == "stopped" and doc["recovered"]["reason"] == "owner_process_gone"


def test_a_torn_heartbeat_without_a_launch_record_is_left_alone(root):
    d = _orphan(root, "torn00000003")
    (d / "launch.json").unlink()                               # 옛 run — 시작 조건을 몰라 복구할 수 없다
    (d / "live.json").write_text("", encoding="utf-8")
    assert run_manager._disk_live_runs(set()) == []
    assert not (d / "run.json").exists()


def test_a_run_the_server_holds_is_never_closed_from_a_torn_heartbeat(root):
    d = _orphan(root, "torn00000004")                          # 소유자 신원이 죽은 것으로 적혀 있어도
    (d / "live.json").write_text("", encoding="utf-8")
    assert run_manager._disk_live_runs({"torn00000004"}) == []     # 서버 자신의 핸들이 있는 run 은 디스크에서 닫지 않는다
    assert not (d / "run.json").exists()


# ── 신원의 뜻(2026-09-25 CI ubuntu·WSL 재현) ──────────────────────────────────
@pytest.mark.skipif(sys.platform == "win32" or not os.path.isdir("/proc"), reason="리눅스 /proc 갈래")
def test_linux_identity_does_not_read_the_wall_clock_boot_time(monkeypatch):
    """리눅스의 기동 시각은 부팅 뒤 초 그대로다 — `/proc/stat` 의 btime 은 벽시계를 맞출 때마다 움직여서(WSL2 에서 몇 분
    사이 8초), 기동 때 적은 신원과 나중에 잰 신원이 갈라져 살아 있는 run 을 죽은 것으로 복구했다."""
    import builtins

    real_open = builtins.open

    def guarded(path, *a, **k):
        if str(path) == "/proc/stat":
            raise AssertionError("btime 을 읽었다 — 벽시계 보정마다 움직이는 값이다")
        return real_open(path, *a, **k)

    monkeypatch.setattr(builtins, "open", guarded)
    v = procinfo.started_at(os.getpid())
    with real_open("/proc/uptime", encoding="ascii") as fh:
        uptime = float(fh.read().split()[0])
    assert v is not None and 0 < v <= uptime + 1
    assert procinfo.alive(os.getpid(), procinfo.self_started_at(), sys.platform) is True


def test_an_identity_written_on_another_os_is_never_judged_or_recovered(root):
    """WSL 의 CLI 가 적은 run 을 Windows 서버가 볼 때(또는 그 반대) — pid 공간과 기동 시각의 뜻이 달라 판정할 수 없다."""
    other = "linux" if sys.platform == "win32" else "win32"
    assert procinfo.alive(os.getpid(), procinfo.self_started_at(), other) is None
    d = _orphan(root, "foreign00001", owner_pid=DEAD_PID, owner_started=1.0)
    launch = json.loads((d / "launch.json").read_text(encoding="utf-8"))
    launch["owner"]["platform"] = other
    (d / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
    live = json.loads((d / "live.json").read_text(encoding="utf-8"))
    live["pid_platform"] = other
    (d / "live.json").write_text(json.dumps(live), encoding="utf-8")
    assert run_recovery.owner_alive(d) is None
    assert run_recovery.recover(d) is None and not (d / "run.json").exists()


def test_crash_recovery_preserves_worktrees_from_launch_live_and_run_dir(root):
    """비정상 종료 복구 시 launch.json · live.json · run_dir/worktrees/ 의 worktree 연결이 유실되지 않는다."""
    d = _orphan(root, "wtrec0000001")
    wt_inherited = root / "prev_wt"
    wt_live = root / "live_wt"
    wt_disk = d / "worktrees" / "helper"
    wt_inherited.mkdir()
    wt_live.mkdir()
    wt_disk.mkdir(parents=True)

    launch = json.loads((d / "launch.json").read_text(encoding="utf-8"))
    launch["worktrees"] = {"inherited_node": str(wt_inherited)}
    launch["structure"] = {
        "graph": {
            "nodes": [{"id": "worker"}, {"id": "helper"}],
            "edges": [],
            "final_output": "helper",
        },
    }
    (d / "launch.json").write_text(json.dumps(launch), encoding="utf-8")

    live = json.loads((d / "live.json").read_text(encoding="utf-8"))
    live["worktrees"] = {"worker": str(wt_live)}
    (d / "live.json").write_text(json.dumps(live), encoding="utf-8")

    recovered = run_recovery.recover(d)
    assert recovered is not None
    assert recovered["worktrees"]["inherited_node"] == str(wt_inherited)
    assert recovered["worktrees"]["worker"] == str(wt_live)
    assert recovered["worktrees"]["helper"] == str(wt_disk)


def test_crash_recovery_reconstructs_spawn_instance_worktree_id_before_heartbeat(root):
    """첫 heartbeat 전에 종료된 스폰 인스턴스 worktree(`reviewer_0`)가 실제 ID(`reviewer#0`)로 복구된다."""
    d = _orphan(root, "wtspwn000001")
    wt_spawn = d / "worktrees" / "reviewer_0"
    wt_spawn.mkdir(parents=True)

    launch = json.loads((d / "launch.json").read_text(encoding="utf-8"))
    launch["structure"] = {
        "graph": {
            "nodes": [
                {"id": "lead"},
                {"id": "reviewer", "is_template": True, "workspace": {"mode": "worktree"}},
            ],
            "edges": [{"from": "lead", "to": "reviewer", "spawn": {"from": "items"}}],
            "final_output": "reviewer",
        },
    }
    (d / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
    (d / "live.json").write_text(json.dumps({"node_states": {}}), encoding="utf-8")

    recovered = run_recovery.recover(d)
    assert recovered is not None
    assert recovered["worktrees"] == {"reviewer#0": str(wt_spawn)}


def test_crash_recovery_maps_spawn_worktree_over_non_worktree_same_name_node(root):
    """P2-2: 비-worktree 일반 노드(`reviewer_0`)와 이름이 겹쳐도 실제 스폰 worktree(`reviewer#0`)로 복원하고 `live.nodes` 를 읽는다."""
    for case_idx, live_doc in enumerate((
        {"nodes": {"reviewer#0": {"state": "running"}, "reviewer_0": {"state": "idle"}}},
        {},
    )):
        d = _orphan(root, f"wtcol000000{case_idx}")
        wt_spawn = d / "worktrees" / "reviewer_0"
        wt_spawn.mkdir(parents=True)

        launch = json.loads((d / "launch.json").read_text(encoding="utf-8"))
        launch["structure"] = {
            "graph": {
                "nodes": [
                    {"id": "lead"},
                    {"id": "reviewer_0"},  # workspace.mode 없음 (worktree 미사용)
                    {"id": "reviewer", "is_template": True, "workspace": {"mode": "worktree"}},
                ],
                "edges": [{"from": "lead", "to": "reviewer", "spawn": {"from": "items"}}],
                "final_output": "reviewer",
            },
        }
        (d / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
        (d / "live.json").write_text(json.dumps(live_doc), encoding="utf-8")

        recovered = run_recovery.recover(d)
        assert recovered is not None
        assert recovered["worktrees"] == {"reviewer#0": str(wt_spawn)}


def test_crash_recovery_reconstructs_multi_edge_tagged_spawn_worktree_before_heartbeat(root):
    """#937 다중 스폰 엣지 공유 템플릿(`reviewer_lead_a_0`)도 첫 heartbeat 전 크래시 복구 시 `reviewer#lead_a#0` 로 복원된다."""
    d = _orphan(root, "wttag0000001")
    wt_a = d / "worktrees" / "reviewer_lead_a_0"
    wt_b = d / "worktrees" / "reviewer_lead_b_1"
    wt_a.mkdir(parents=True)
    wt_b.mkdir(parents=True)

    launch = json.loads((d / "launch.json").read_text(encoding="utf-8"))
    launch["structure"] = {
        "graph": {
            "nodes": [
                {"id": "lead_a"},
                {"id": "lead_b"},
                {"id": "reviewer", "is_template": True, "workspace": {"mode": "worktree"}},
            ],
            "edges": [
                {"from": "lead_a", "to": "reviewer", "spawn": {"from_field": "items"}},
                {"from": "lead_b", "to": "reviewer", "spawn": {"from_field": "items"}},
            ],
            "final_output": "reviewer",
        },
    }
    (d / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
    (d / "live.json").write_text(json.dumps({}), encoding="utf-8")

    recovered = run_recovery.recover(d)
    assert recovered is not None
    assert recovered["worktrees"] == {
        "reviewer#lead_a#0": str(wt_a),
        "reviewer#lead_b#1": str(wt_b),
    }


def test_write_launch_deferred_pin_skips_sync_scan_and_updates_atomically(root, tmp_path):
    """pin_baseline=False 는 launch.json 기록 중 동기 기준선 스캔을 건너뛰고 사후 업데이트로 반영한다."""
    called = False

    class _DummyRunner:
        run_id = "defer000001"
        run_dir = tmp_path / "run_defer000001"
        workspace = tmp_path
        structure = {"graph": {"nodes": [{"id": "a"}], "edges": [], "final_output": "a"}}
        query = "q"
        mode = "manual"
        permission = "edits"
        attachments = []
        resumed_from = None
        _baseline_initialized = False

        def ensure_verification_baseline(self):
            nonlocal called
            called = True
            return None

    r = _DummyRunner()
    run_recovery.write_launch(r, kind="server", pin_baseline=False)
    assert called is False
    launch_path = r.run_dir / run_recovery.LAUNCH_FILE
    doc = json.loads(launch_path.read_text(encoding="utf-8"))
    assert "verification_baseline" not in doc

    run_recovery.update_launch_baseline(r.run_dir, {"schema": 1, "protected": True, "active_version": 1})
    doc2 = json.loads(launch_path.read_text(encoding="utf-8"))
    assert doc2["verification_baseline"]["active_version"] == 1


def test_p2_2_resume_crash_after_deferred_write_launch_recovers_baseline_lineage(root, tmp_path):
    """P2-2: 재개 run 이 write_launch(pin_baseline=False) 직후 크래시해도 부모 계보로 복구해 sidecar_missing 을 만들지 않는다."""
    from backend import verification_baseline as vb

    ws = tmp_path / "repo"
    (ws / "tests").mkdir(parents=True)
    (ws / "tests" / "test_app.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    reg_dir = root / "registry"
    reg_dir.mkdir(parents=True, exist_ok=True)
    struct = {
        "meta": {"id": "p2_2_team", "name": "P2-2 Team", "status": "verified"},
        "policy": {"workspace": "optional"},
        "graph": {
            "nodes": [
                {"id": "coder", "kind": "agent", "role_prompt": "code"},
                {"id": "verifier", "kind": "agent", "role_prompt": "verify", "task_kind": "verification"},
            ],
            "edges": [{"from": "coder", "to": "verifier", "transfer": {"mode": "relay"}}],
            "final_output": "verifier",
        },
    }

    # 1) 부모 run 의 run.json + sidecar 생성
    parent_id = "parent00001"
    parent_dir = root / "runs" / "2026-12-14" / f"run_{parent_id}"
    parent_dir.mkdir(parents=True, exist_ok=True)
    tracker = vb.BaselineTracker.pin_new(struct, run_id=parent_id, workspace=ws, registry_dir=reg_dir, data_root=root)
    tracker.save_sidecar(parent_dir)
    parent_run = {
        "run_id": parent_id,
        "run_dir": str(parent_dir),
        "structure": struct,
        "status": "stopped",
        "verification_baseline": tracker.to_run_summary(),
    }
    (parent_dir / "run.json").write_text(json.dumps(parent_run, indent=2), encoding="utf-8")

    # 2) 재개 run 이 write_launch(..., pin_baseline=False) 호출 시 sidecar 도 즉시 영속화한다
    child_id = "child000001"
    child_dir = root / "runs" / "2026-12-14" / f"run_{child_id}"

    class _ResumedDummyRunner:
        run_id = child_id
        run_dir = child_dir
        workspace = ws
        structure = struct
        query = "q"
        mode = "manual"
        permission = "edits"
        attachments = []
        resumed_from = parent_id
        _baseline_initialized = True
        _baseline = tracker

    run_recovery.write_launch(_ResumedDummyRunner(), kind="server", pin_baseline=False)
    assert (child_dir / vb.SIDECAR_FILE).is_file()

    # 3) 만약 child sidecar 가 기록되기 전에 죽었더라도 recover() 가 부모 계보에서 복원한다(sidecar_missing 방지)
    (child_dir / vb.SIDECAR_FILE).unlink()
    launch_doc = json.loads((child_dir / run_recovery.LAUNCH_FILE).read_text(encoding="utf-8"))
    launch_doc["owner"] = {"pid": 99999999, "created_at": 1.0, "kind": "server"}
    (child_dir / run_recovery.LAUNCH_FILE).write_text(json.dumps(launch_doc), encoding="utf-8")

    recovered = run_recovery.recover(child_dir)
    assert recovered is not None
    assert recovered["verification_baseline"]["status"] == "intact"
    assert recovered["verification_baseline"]["pinned_hash"] == tracker.pinned_hash
    assert recovered["verification_baseline"]["baseline_intact"] is True
    assert (child_dir / vb.SIDECAR_FILE).is_file()


def test_p2_3_crash_recovery_maps_real_hashed_worktree_safe_names_before_heartbeat(root):
    """P2-3: workspace._worktree_safe_name 이 만든 실제 `.sha1[:8]` 해시 접미사 스폰 worktree 디렉터리를 첫 heartbeat 전에도 복원한다."""
    from backend.workspace import _worktree_safe_name

    d = _orphan(root, "wthash000001")
    single_id = "reviewer#0"
    tagged_a_id = "reviewer_shared#lead_a#0"
    tagged_b_id = "reviewer_shared#lead_b#1"
    long_tmpl_id = "very_long_verification_template_node"
    long_inst_id = f"{long_tmpl_id}#lead_alpha_long#2"

    wt_single = d / "worktrees" / _worktree_safe_name(single_id)
    wt_a = d / "worktrees" / _worktree_safe_name(tagged_a_id)
    wt_b = d / "worktrees" / _worktree_safe_name(tagged_b_id)
    wt_long = d / "worktrees" / _worktree_safe_name(long_inst_id)
    for p in (wt_single, wt_a, wt_b, wt_long):
        assert "." in p.name  # 실제 해시 접미사 형식 검증
        p.mkdir(parents=True)

    launch = json.loads((d / "launch.json").read_text(encoding="utf-8"))
    launch["structure"] = {
        "graph": {
            "nodes": [
                {"id": "lead_single"},
                {"id": "lead_a"},
                {"id": "lead_b"},
                {"id": "lead_alpha_long"},
                {"id": "lead_beta_long"},
                {"id": "reviewer", "is_template": True, "workspace": {"mode": "worktree"}},
                {"id": "reviewer_shared", "is_template": True, "workspace": {"mode": "worktree"}},
                {"id": long_tmpl_id, "is_template": True, "workspace": {"mode": "worktree"}},
            ],
            "edges": [
                {"from": "lead_single", "to": "reviewer", "spawn": {"from_field": "items", "max_instances": 4}},
                {"from": "lead_a", "to": "reviewer_shared", "spawn": {"from_field": "items", "max_instances": 4}},
                {"from": "lead_b", "to": "reviewer_shared", "spawn": {"from_field": "items", "max_instances": 4}},
                {"from": "lead_alpha_long", "to": long_tmpl_id, "spawn": {"from_field": "items", "max_instances": 4}},
                {"from": "lead_beta_long", "to": long_tmpl_id, "spawn": {"from_field": "items", "max_instances": 4}},
            ],
            "final_output": "reviewer",
        },
    }
    (d / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
    (d / "live.json").write_text(json.dumps({}), encoding="utf-8")

    # 실제 TeamRunner._build_spawn_tags 가 만드는 긴 태그도 정확히 복원되는지 확인
    from backend.executor.team_runner import TeamRunner
    spawns = {long_tmpl_id: [(3, launch["structure"]["graph"]["edges"][3]), (4, launch["structure"]["graph"]["edges"][4])]}
    tag_alpha = TeamRunner._build_spawn_tags(spawns, node_ids=[n["id"] for n in launch["structure"]["graph"]["nodes"]])[3]
    actual_long_id = f"{long_tmpl_id}#{tag_alpha}#2"
    wt_long.rmdir()
    wt_long_real = d / "worktrees" / _worktree_safe_name(actual_long_id)
    wt_long_real.mkdir(parents=True)

    recovered = run_recovery.recover(d)
    assert recovered is not None
    assert recovered["worktrees"] == {
        single_id: str(wt_single),
        tagged_a_id: str(wt_a),
        tagged_b_id: str(wt_b),
        actual_long_id: str(wt_long_real),
    }


def test_r2_p2_07_crash_recovery_maps_spawn_worktrees_above_256_without_heartbeat(root):
    """P2-07: max_instances=300 이고 heartbeat 가 비어 있어도 worker#256 · worker#299 · 공유 템플릿 스폰 디렉터리가 원래 id 로 복원된다."""
    from backend.workspace import _worktree_safe_name

    d = _orphan(root, "wt3000000001")
    id_256 = "worker#256"
    id_299 = "worker#299"
    id_shared = "shared_worker#lead_a#275"

    wt_256 = d / "worktrees" / _worktree_safe_name(id_256)
    wt_299 = d / "worktrees" / _worktree_safe_name(id_299)
    wt_shared = d / "worktrees" / _worktree_safe_name(id_shared)
    for p in (wt_256, wt_299, wt_shared):
        assert "." in p.name
        p.mkdir(parents=True)

    launch = json.loads((d / "launch.json").read_text(encoding="utf-8"))
    launch["structure"] = {
        "graph": {
            "nodes": [
                {"id": "lead"},
                {"id": "lead_a"},
                {"id": "lead_b"},
                {"id": "worker", "is_template": True, "workspace": {"mode": "worktree"}},
                {"id": "shared_worker", "is_template": True, "workspace": {"mode": "worktree"}},
            ],
            "edges": [
                {"from": "lead", "to": "worker", "spawn": {"from_field": "items", "max_instances": 300}},
                {"from": "lead_a", "to": "shared_worker", "spawn": {"from_field": "items", "max_instances": 300}},
                {"from": "lead_b", "to": "shared_worker", "spawn": {"from_field": "items", "max_instances": 300}},
            ],
            "final_output": "worker",
        },
    }
    (d / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
    (d / "live.json").write_text(json.dumps({}), encoding="utf-8")

    recovered = run_recovery.recover(d)
    assert recovered is not None
    assert recovered["worktrees"] == {
        id_256: str(wt_256),
        id_299: str(wt_299),
        id_shared: str(wt_shared),
    }


def test_recovery_truncated_spawn_stem_over_4096_before_heartbeat(root):
    from backend.workspace import _worktree_safe_name

    d = _orphan(root, "wt5000000001")
    tid = "worker_template_long_name"
    ids = [f"{tid}#4096", f"{tid}#4999"]
    expected = {}
    for iid in ids:
        path = d / "worktrees" / _worktree_safe_name(iid)
        assert path.name.split(".")[0] == tid[:23]
        path.mkdir(parents=True)
        expected[iid] = str(path)
    launch = json.loads((d / "launch.json").read_text(encoding="utf-8"))
    launch["structure"] = {"graph": {
        "nodes": [{"id": "lead"}, {"id": tid, "is_template": True, "workspace": {"mode": "worktree"}}],
        "edges": [{"from": "lead", "to": tid, "spawn": {"from_field": "items", "max_instances": 5000}}],
        "final_output": tid,
    }}
    (d / "launch.json").write_text(json.dumps(launch), encoding="utf-8")
    (d / "live.json").write_text("{}", encoding="utf-8")
    assert run_recovery.recover(d)["worktrees"] == expected


def test_r4_recovery_shared_stem_limits_candidate_work(root, monkeypatch):
    from backend import workspace

    d = _orphan(root, "wtbig0000001")
    templates = ["worker_template_long_name_a", "worker_template_long_name_b"]
    iid = templates[1] + "#0"
    safe_name = workspace._worktree_safe_name
    path = d / "worktrees" / safe_name(iid)
    path.mkdir(parents=True)
    launch = {"structure": {"graph": {
        "nodes": [{"id": "lead"}, *[
            {"id": tid, "is_template": True, "workspace": {"mode": "worktree"}} for tid in templates
        ]],
        "edges": [{"from": "lead", "to": tid, "spawn": {"from_field": "items", "max_instances": 100000}}
                  for tid in templates],
    }}}
    calls = 0

    def counted(nid):
        nonlocal calls
        calls += 1
        return safe_name(nid)

    monkeypatch.setattr(workspace, "_worktree_safe_name", counted)
    assert run_recovery._recover_worktrees(d, launch, {}) == {iid: str(path)}
    assert calls < 100
    (d / "worktrees" / (path.name.split(".")[0] + ".00000000")).mkdir()
    calls = 0
    assert run_recovery._recover_worktrees(d, launch, {})[iid] == str(path)
    assert calls < 10000


def test_r4_recovery_legacy_truncated_and_large_index_before_heartbeat(root):
    import hashlib

    from backend import workspace

    d = _orphan(root, "wtbig0000002")
    tid = "worker_template_long_name"
    launch = {"structure": {"graph": {
        "nodes": [{"id": "lead"}, {"id": tid, "is_template": True, "workspace": {"mode": "worktree"}}],
        "edges": [{"from": "lead", "to": tid, "spawn": {"from_field": "items", "max_instances": 100000}}],
    }}}
    old = tid + "#4999"
    old_name = tid[:23] + "." + hashlib.sha1(old.encode()).hexdigest()[:8]
    new = tid + "#99999"
    paths = {old: d / "worktrees" / old_name, new: d / "worktrees" / workspace._worktree_safe_name(new)}
    for p in paths.values():
        p.mkdir(parents=True)
    assert run_recovery._recover_worktrees(d, launch, {}) == {k: str(p) for k, p in paths.items()}
