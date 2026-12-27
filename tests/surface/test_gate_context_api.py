"""게이트 전문 라우트(V2-F-1) — `GET /api/runs/{run_id}/gates/{node}/{iteration}`.

`approval_required` 는 인계의 앞 2,000자(`context_preview`)만 싣고 전문은 `<run_dir>/gates/<node>-<회차>.md` 에 쓴다(E-21).
웹 승인자가 머리 2k 만 보고 승인하지 않게 화면이 전문을 받아 올 길이 이 라우트다. 지키는 것:

- 대기 중(run.json 이 아직 없다)에도 메모리 핸들의 `run_dir` 로 찾아 **전문**을 준다 — 2,000자를 넘어도 다 온다.
- 파일 이름 규칙은 러너의 것(`safepath.node_segment` — 정상 id 는 `#` → `_`)을 그대로 쓴다. 테스트도 러너의
  `_write_gate_context` 로 파일을 만든다 — 규칙을 여기서 따로 흉내 내지 않는다.
- 노드 이름으로 폴더 밖을 읽지 못한다(`..`·역슬래시·`%2F`·드라이브 문자). 옛 규칙(`#` 만 바꾼 이름)으로 풀리는 파일이
  gates 안에 있어도 그런 id 로는 닿지 않는다. 응답에 절대 경로가 없다.
- 없는 run·파일은 404, 회차는 1 이상.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from backend import main as main_mod
from backend import run_manager, runs_api, storage
from backend.executor.team_runner import TeamRunner

SECRET = "TOP-SECRET-OUTSIDE-GATES"


@pytest.fixture
def runs(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    return tmp_path / "runs"


def _waiting_run(app, run_dir, rid="r1"):
    """대기 중인 run — 메모리 핸들만 있고 run.json 은 없다(러너가 아직 안 끝났다)."""
    run_dir.mkdir(parents=True, exist_ok=True)
    runner = SimpleNamespace(run_dir=run_dir, _gate_asks={})    # 러너 __init__ 이 만드는 재질문 계수
    h = run_manager.RunHandle(rid)
    h.runner = runner
    app.state.manager.handles[rid] = h
    return runner


def test_waiting_gate_returns_the_whole_context_beyond_the_preview(runs, tmp_path):
    app = main_mod.create_app()
    run_dir = runs / "2026-09-25" / "run_r1"
    runner = _waiting_run(app, run_dir)
    context = "handoff line\n" * 400 + "LAST-LINE-OF-THE-HANDOFF"      # 5,000자가 넘는다
    assert len(context) > 2000
    assert TeamRunner._write_gate_context(runner, "review", 1, "Approve the design?", context)
    assert not (run_dir / "run.json").exists()

    r = TestClient(app).get("/api/runs/r1/gates/review/1")
    assert r.status_code == 200
    body = r.json()
    assert body["node"] == "review" and body["iteration"] == 1 and body["truncated"] is False
    assert context in body["text"] and body["text"].rstrip().endswith("LAST-LINE-OF-THE-HANDOFF")
    assert "Approve the design?" in body["text"]
    assert body["chars"] == len(body["text"]) > 2000
    assert str(tmp_path) not in r.text and str(tmp_path).replace("\\", "/") not in r.text   # 절대 경로를 싣지 않는다


def test_instance_node_ids_follow_the_runner_file_rule(runs):
    app = main_mod.create_app()
    runner = _waiting_run(app, runs / "2026-09-25" / "run_r1")
    TeamRunner._write_gate_context(runner, "worker#2", 3, "ask", "instance handoff")
    c = TestClient(app)
    r = c.get("/api/runs/r1/gates/worker%232/3")                  # `#` 는 경로 조각에서 %23 이다
    assert r.status_code == 200 and r.json()["node"] == "worker#2" and "instance handoff" in r.json()["text"]
    assert c.get("/api/runs/r1/gates/worker%232/2").status_code == 404   # 다른 회차는 없다


def test_finished_run_is_found_on_disk(runs):
    d = runs / "2026-01-01" / "run_abc123"
    (d / "gates").mkdir(parents=True)
    (d / "run.json").write_text("{}", encoding="utf-8")
    (d / "gates" / "check-2.md").write_text("finished gate text", encoding="utf-8")
    r = TestClient(main_mod.create_app()).get("/api/runs/abc123/gates/check/2")
    assert r.status_code == 200 and r.json()["text"] == "finished gate text"


@pytest.mark.parametrize("node", [
    "..",                    # `..-1.md` 는 gates 안의 없는 파일일 뿐이다
    "..%5Csecret",           # 역슬래시
    "..%2Fsecret",           # 인코딩된 슬래시 — 라우터가 조각을 나눠 어느 라우트에도 안 맞는다
    "%2E%2E%2F%2E%2E%2Fsecret",
    "C%3Asecret",            # 드라이브 문자
    "C%3A%5Csecret",
    "gates%5C..%5C..%5Csecret",
])
def test_node_names_cannot_leave_the_gates_folder(runs, node):
    app = main_mod.create_app()
    run_dir = runs / "2026-09-25" / "run_r1"
    _waiting_run(app, run_dir)
    (run_dir / "gates").mkdir()
    for p in (run_dir / "secret-1.md", runs / "secret-1.md", runs / "2026-09-25" / "secret-1.md"):
        p.write_text(SECRET, encoding="utf-8")
    r = TestClient(app).get(f"/api/runs/r1/gates/{node}/1")
    assert r.status_code == 404 and SECRET not in r.text


@pytest.mark.parametrize("node, legacy_name", [
    ("..", "..-1.md"),
    ("..%5Csecret", "..\\secret-1.md"),
    ("a%5Cb", "a\\b-1.md"),
])
def test_unsafe_ids_do_not_reach_files_named_by_the_old_rule(runs, node, legacy_name):
    """`..`·역슬래시 id 는 `node_segment` 가 해시를 붙인 이름으로 바꾼다 — 예전 규칙의 파일 이름으로는 닿지 않는다(404)."""
    app = main_mod.create_app()
    run_dir = runs / "2026-09-25" / "run_r1"
    _waiting_run(app, run_dir)
    gates = run_dir / "gates"
    gates.mkdir()
    try:
        (gates / legacy_name).write_text(SECRET, encoding="utf-8")   # Windows 는 `\\` 든 이름을 못 만든다 — 그러면 건너뛴다
    except OSError:
        pass
    r = TestClient(app).get(f"/api/runs/r1/gates/{node}/1")
    assert r.status_code == 404 and SECRET not in r.text


def test_unsafe_ids_written_by_the_runner_are_served_under_their_hashed_name(runs):
    """러너가 검증을 안 지난 id(인라인 구조·옛 기록)로 쓴 게이트도 같은 함수로 이름을 만들어 찾는다."""
    app = main_mod.create_app()
    runner = _waiting_run(app, runs / "2026-09-25" / "run_r1")
    TeamRunner._write_gate_context(runner, "a\\b", 1, "ask", "odd handoff")        # 역슬래시 — 정상 id 가 아니다
    assert not (runner.run_dir / "gates" / "a").exists()                            # 폴더를 가로지르지 않았다
    r = TestClient(app).get("/api/runs/r1/gates/a%5Cb/1")
    assert r.status_code == 200 and "odd handoff" in r.json()["text"] and r.json()["node"] == "a\\b"


def test_missing_run_file_and_bad_iteration(runs):
    app = main_mod.create_app()
    runner = _waiting_run(app, runs / "2026-09-25" / "run_r1")
    TeamRunner._write_gate_context(runner, "review", 1, "ask", "text")
    c = TestClient(app)
    assert c.get("/api/runs/nope/gates/review/1").status_code == 404        # 없는 run
    assert c.get("/api/runs/%2A/gates/review/1").status_code == 404         # 글롭 문자 run id
    assert c.get("/api/runs/r1/gates/other/1").status_code == 404           # 없는 파일
    assert c.get("/api/runs/r1/gates/review/0").status_code == 422          # 회차는 1 부터
    assert c.get("/api/runs/r1/gates/review/x").status_code == 422


def test_huge_files_are_capped_and_flagged(runs, monkeypatch):
    monkeypatch.setattr(runs_api, "GATE_TEXT_CAP", 100)
    app = main_mod.create_app()
    run_dir = runs / "2026-09-25" / "run_r1"
    _waiting_run(app, run_dir)
    (run_dir / "gates").mkdir()
    (run_dir / "gates" / "review-1.md").write_text("가" * 300, encoding="utf-8")   # 900바이트, 3바이트 글자
    body = TestClient(app).get("/api/runs/r1/gates/review/1").json()
    assert body["truncated"] is True and body["bytes"] == 900
    assert body["text"] == "가" * 33 and body["chars"] == 33                      # 반쪽 글자는 버린다


def test_a_re_asked_gate_serves_the_latest_question_by_default(runs):
    """거절 되돌리기 뒤 같은 회차에 다시 물으면 파일이 따로 남는다(V2-E-19) — 승인자는 기본으로 **지금** 묻는 인계를 본다."""
    app = main_mod.create_app()
    runner = _waiting_run(app, runs / "2026-09-25" / "run_r1")
    TeamRunner._write_gate_context(runner, "review", 1, "Approve?", "FIRST-DRAFT")
    TeamRunner._write_gate_context(runner, "review", 1, "Approve?", "SECOND-DRAFT")
    c = TestClient(app)
    latest = c.get("/api/runs/r1/gates/review/1").json()
    assert "SECOND-DRAFT" in latest["text"] and latest["ask"] == 2
    first = c.get("/api/runs/r1/gates/review/1", params={"ask": 1}).json()
    assert "FIRST-DRAFT" in first["text"] and first["ask"] == 1
    assert c.get("/api/runs/r1/gates/review/1", params={"ask": 3}).status_code == 404
    assert c.get("/api/runs/r1/gates/review/1", params={"ask": 0}).status_code == 422


def test_re_ask_files_never_collide_with_another_nodes_first_question(runs):
    """노드 `a` 1회차의 두 번째 질문과 노드 `a-1` 2회차의 첫 질문 — `-<번호>` 규칙이면 둘 다 `a-1-2.md` 였다(통합 검토)."""
    app = main_mod.create_app()
    runner = _waiting_run(app, runs / "2026-09-25" / "run_r1")
    TeamRunner._write_gate_context(runner, "a", 1, "Approve?", "A-FIRST")
    TeamRunner._write_gate_context(runner, "a", 1, "Approve?", "A-SECOND")
    TeamRunner._write_gate_context(runner, "a-1", 2, "Approve?", "A1-ITER2")
    c = TestClient(app)
    assert "A-SECOND" in c.get("/api/runs/r1/gates/a/1").json()["text"]
    assert "A1-ITER2" in c.get("/api/runs/r1/gates/a-1/2").json()["text"]
    assert "A-FIRST" in c.get("/api/runs/r1/gates/a/1", params={"ask": 1}).json()["text"]
