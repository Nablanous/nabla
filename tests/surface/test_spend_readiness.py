"""길마다 비용 문이 걸렸는가 - 상수가 아니라 이 프로세스의 배선에서 계산한 값 (Nebula N1 design §6.8 「준비 상태」, CLI PRD §7.10, 모두 밀폐).

계획된 CLI(CLI PRD §7.10)는 시작을 보내기 전에 서버에 그 길의 문이 걸렸는지를 물을 예정이다. 그 CLI 쪽은 아직 없고, 지금은 `GET /api/spend/readiness` 를 부르는 소비자도 없다.
값은 `spend_gate.readiness()` 하나가 내고, 길마다 그 길의 **모든** 시작 문이 걸렸을 때만 참이다 - 줄 하나를 걷으면 그 길의 칸만
거짓이 된다. 이 파일은 공개 앱에서 둘(`tasks` · `runs`)이 모두 참인 것, 그리고 배선을 하나씩 걷으면 그 칸만 거짓이 되는 것을 잰다. Nabla 의 채팅 턴 칸은
그 입구와 함께 D651 3단계에 걷혔다 - 에이전트 하나의 run 은 `runs` 칸의 `run.create` 가 덮는다.
"""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from backend import spend_gate as gate
from backend import tasks
from backend.main import create_app
from conftest import TEST_API_TOKEN

pytestmark = pytest.mark.spend_gate  # 비용 문을 재는 파일 - 시험의 기본은 문이 잠들어 있다(tests/conftest.py `_hermetic_spend_gate`)

READ = ("tasks", "runs")
LOCAL = {"base_url": "http://localhost:8100", "client": ("127.0.0.1", 50000)}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    return create_app()


def test_the_public_app_has_every_door_installed(app):
    flags = gate.readiness(app)
    assert all(flags[name] for name in READ), flags
    assert set(flags) == set(gate.READINESS_ROWS) and all(flags.values()), flags             # 길 여덟이 모두 걸렸다 - 노드 대화 · 진단 · 러너 · 임베딩 · 루틴 · 채팅 엔진(D649)까지
    assert len(flags) == 8                                                                   # Nabla 의 채팅 턴 칸은 D651 3단계에 걷혔다


def test_the_route_returns_the_same_computed_flags(app):
    client = TestClient(app, headers={"Authorization": f"Bearer {TEST_API_TOKEN}"}, **LOCAL)
    got = client.get("/api/spend/readiness")
    assert got.status_code == 200 and got.json() == gate.readiness(app)


def test_the_value_comes_from_the_wiring_so_removing_one_line_makes_only_that_path_false(app, monkeypatch):
    for line, path in (("run.create", "runs"), ("run.resume", "runs"), ("task.submit", "tasks"), ("task.report", "tasks"),
                       ("task.request_run", "tasks"), ("task.follow_up", "tasks"), ("routine.tick", "routines"), ("node.chat", "node_chat"),
                       ("diagnostic.model", "diagnostics"), ("diagnostic.agent", "diagnostics"), ("runner.send", "runner"), ("memory.embeddings", "embeddings"),
                       ("engine.turn", "engine"), ("engine.text", "engine")):
        trimmed = {k: v for k, v in gate.ENTRANCES.items() if k != line}
        with monkeypatch.context() as scoped:
            scoped.setattr(gate, "ENTRANCES", trimmed)
            flags = gate.readiness(app)
        assert flags[path] is False, (line, flags)
        assert [name for name, ok in flags.items() if not ok] == [path], (line, flags)        # 그 길의 칸만 거짓이다


def test_removing_the_start_seam_makes_runs_and_routines_false_but_not_tasks(app):
    del app.state.run_admission
    flags = gate.readiness(app)
    assert flags["runs"] is False and flags["routines"] is False and flags["tasks"] is True


def test_removing_the_task_door_makes_tasks_false(app, monkeypatch):
    monkeypatch.setattr(tasks, "COST_DOOR", None)
    flags = gate.readiness(app)
    assert flags["tasks"] is False and flags["runs"] is True and flags["routines"] is True


def test_a_lab_style_app_with_its_own_refusing_door_counts_as_installed(app):
    app.state.run_admission = lambda **kw: (_ for _ in ()).throw(RuntimeError("refuse every start"))
    flags = gate.readiness(app)
    assert flags["runs"] is True and flags["routines"] is True                                # 문이 공개 기본이든 Lab 의 자기 문이든 심겼으면 참이다


def test_a_runner_without_the_boundary_flag_makes_the_runner_path_false(app, monkeypatch):
    from backend.executor import team_runner

    monkeypatch.setattr(team_runner, "SPEND_BOUNDARY", False)
    assert gate.readiness(app)["runner"] is False


def test_removing_the_chat_engine_door_makes_only_the_engine_path_false(app, monkeypatch):
    """채팅 엔진의 비용 문(D649)은 라우트 모듈의 칸(`chat_engine_api.COST_DOOR`)이 걸렸는지로 잰다 - 빼면 엔진 칸만 거짓이다."""
    from backend import chat_engine_api

    monkeypatch.setattr(chat_engine_api, "COST_DOOR", None)
    flags = gate.readiness(app)
    assert [name for name, ok in flags.items() if not ok] == ["engine"]


def test_the_paid_embedding_switch_off_makes_the_embeddings_path_false(app, monkeypatch):
    from backend.memory import embeddings

    monkeypatch.setattr(embeddings, "CLOSE_PAID_PROVIDERS", False)
    assert gate.readiness(app)["embeddings"] is False


def test_readiness_is_computed_every_time_and_not_stored(app, monkeypatch):
    first = gate.readiness(app)
    monkeypatch.setattr(tasks, "COST_DOOR", None)
    assert gate.readiness(app)["tasks"] is False and first["tasks"] is True


def test_an_app_that_was_never_bound_reads_the_last_bound_app_and_an_unbound_process_says_false():
    gate.bind_app(None)
    flags = gate.readiness()
    assert flags["runs"] is False and flags["routines"] is False


def test_the_server_info_route_carries_the_same_flags_when_it_exists(app):
    """계획된 `GET /api/server`(CLI PRD §9.2 · §10 의 CL1)가 `readiness()` 와 같은 깃발을 싣는가 - 그 라우트가 없는 동안은 건너뛴다.

    있는지는 인증한 요청이 라우터의 기본 404(`{"detail": "Not Found"}`)를 받는지로 가린다. `app.routes` 의 경로로는 못 가린다 -
    FastAPI 0.142 는 `include_router` 한 라우터를 `_IncludedRouter` 하나로 넣어 `/api` 아래 경로가 그 집합에 보이지 않고
    (`test_route_order_golden.py` 의 `_walk`), 그래서 라우트가 생겨도 이 시험은 계속 건너뛰었다. 그 밖의 응답(401 · 403 · 500, 처리기가 낸 404)은 실패다.
    """
    client = TestClient(app, headers={"Authorization": f"Bearer {TEST_API_TOKEN}"}, **LOCAL)
    got = client.get("/api/server")
    if got.status_code == 404 and got.json() == {"detail": "Not Found"}:
        pytest.skip("GET /api/server (CL1) answers 404 - the route is not in this tree yet; this test runs the day CL1 adds it")
    assert got.status_code == 200, (got.status_code, got.text[:300])
    body = got.json()
    flags = body.get("cost_gate") or body.get("spend") or {}
    assert all(flags.get(name) is gate.readiness(app)[name] for name in READ), (flags, gate.readiness(app))
