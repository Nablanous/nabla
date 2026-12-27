"""기억이 비어 보이는 까닭을 보이게 한다(D470) — 로컬 기억 파일의 기동 예열, 건너뛴 기억 단계의 run 경고, 상태 라우트의 `exists`, 그리고
`nabla run` 이 기억에 닿는 길. 새 표 · 열 · 마이그레이션은 없다 — 첫 기억 호출이 하던 일을 앞당기고 흔적을 남길 뿐이다.

DB 서버 없이 시험 폴더의 SQLite 파일로 돈다(`db` 마커 없음). 러너 시험은 기억 단계를 가짜로 멈추거나 던지게 해서 경고가 run.json 에 남는지를 잰다.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from backend import cli, db, storage
from backend.executor import team_runner
from backend.executor.team_runner import TeamRunner
from backend.main import create_app
from backend.memory import database as memory_database
from backend.memory import injection
from backend.memory import store as store_mod
from backend.memory.models import MemoryUnavailable

from _m2_helpers import make_runner, node, run, team


def _wait(predicate, seconds: float = 30.0) -> None:
    """배경 작업이 끝나기를 기다린다 — 벽시계가 아니라 조건을 본다."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("the background work did not finish in time")


@pytest.fixture
def local_memory(monkeypatch, tmp_path, memory_on):
    """데이터 뿌리를 시험 폴더로 돌린 로컬 SQLite 기억 — 파일은 **아직 없다**(견본의 사본이 아니라 첫 생성을 그대로 잰다)."""
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv(db.ENV_URL, "")
    db.reset()
    memory_database.reset()
    monkeypatch.setattr(store_mod, "_store", None)
    yield tmp_path / "memory" / "memory.sqlite"
    memory_database.reset()
    db.reset()


@pytest.fixture
def ready_memory(monkeypatch, tmp_path, memory_on, tmp_path_factory):
    """이미 열 수 있는 기억 — 마이그레이션을 마친 견본의 사본. 러너 시험이 첫 생성의 시간을 기다리지 않게 한다."""
    from _memory_template import fresh_memory_db

    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setenv(db.ENV_URL, "")
    db.reset()
    memory_database.reset()
    monkeypatch.setattr(store_mod, "_store", None)
    fresh_memory_db(tmp_path_factory, tmp_path)
    yield tmp_path
    memory_database.reset()
    db.reset()


@pytest.fixture
def slots(monkeypatch):
    """기억 스레드 슬롯을 시험마다 새로 — 앞 시험이 멈춰 둔 스레드가 슬롯을 쥐고 있어도 이 시험은 영향이 없다. 정리 때 멈췄던 스레드가 슬롯을
    돌려줄 때까지 기다린다: 스레드는 끝날 때 **그 순간의** 모듈 전역에 release 하므로, 바꿔 낀 세마포어를 되돌린 뒤에 끝나면 원래 세마포어를
    넘치게 해 스레드가 `ValueError` 로 죽는다."""
    fresh = threading.BoundedSemaphore(team_runner.MEMORY_MAX_WORKERS)
    monkeypatch.setattr(team_runner, "_MEMORY_SLOTS", fresh)
    yield fresh
    _wait(lambda: fresh._value == team_runner.MEMORY_MAX_WORKERS, 10)


# ── 상태 칸: 파일이 있는가 ─────────────────────────────────────────────────
def test_describe_says_whether_the_local_file_exists(local_memory):
    assert memory_database.describe() == {"backend": "sqlite", "path": str(local_memory), "exists": False}
    memory_database.engine()                                     # 처음 부를 때 만든다
    assert memory_database.describe() == {"backend": "sqlite", "path": str(local_memory), "exists": True}


def test_describe_survives_a_folder_it_cannot_look_into(local_memory, monkeypatch):
    """폴더에 접근할 수 없으면(Windows 권한 등) `Path.is_file()` 이 `PermissionError` 를 던진다 — 상태 라우트가 500 이 되지 않는다. 볼 수 없다는 것은
    없다는 증거가 아니므로 `False` 가 아니라 모른다(`None`)고 말한다 — 화면이 파일이 없다고 단정하지 않게(교차 검토 P2)."""
    class Locked:
        def is_file(self):
            raise PermissionError(13, "access denied")

        def __str__(self):
            return "C:/locked/memory/memory.sqlite"

    monkeypatch.setattr(memory_database, "local_path", lambda: Locked())
    shown = memory_database.describe()
    assert shown == {"backend": "sqlite", "path": "C:/locked/memory/memory.sqlite", "exists": None}
    assert shown["exists"] is not False                          # 거짓이 아니다 — 모른다
    assert json.loads(json.dumps(shown))["exists"] is None       # 상태 라우트의 JSON 에서는 null


def test_describe_for_a_team_database_has_no_path_and_never_the_password(local_memory, monkeypatch):
    monkeypatch.setenv(db.ENV_URL, "postgresql+psycopg://nabla:hunter2@127.0.0.1:5432/nabla")
    shown = memory_database.describe()
    assert shown == {"backend": "postgresql", "path": None}
    assert "hunter2" not in json.dumps(shown)


def test_status_measures_the_file_after_opening_it(local_memory):
    """첫 호출이 "아직 없다" 를 말하고 바로 다음 호출이 "있다" 를 말하면 거짓말이다 — 엔진을 열어 본 뒤에 잰다(`engine()` 이 파일을 만든다)."""
    store = store_mod.MemoryStore(embedder=None)
    assert not local_memory.exists()
    first = store.status()
    assert first["available"] is True and first["entries"] == 0
    assert first["storage"] == {"backend": "sqlite", "path": str(local_memory), "exists": True}
    assert store.status()["storage"]["exists"] is True


def test_status_for_a_file_that_cannot_be_opened_says_why_and_that_it_does_not_exist(local_memory):
    local_memory.mkdir(parents=True)                           # 파일 자리에 폴더 — SQLite 가 열지 못한다
    st = store_mod.MemoryStore(embedder=None).status()
    assert st["available"] is False and re.search(r"(could not|cannot) be opened", st["reason"])
    assert st["storage"]["exists"] is False


def test_the_status_route_carries_the_storage_state(local_memory, monkeypatch):
    monkeypatch.setenv("NABLA_MOCK", "1")
    with TestClient(create_app()) as client:
        body = client.get("/api/memory/status").json()
    assert body["storage"]["backend"] == "sqlite" and body["storage"]["exists"] is True
    assert body["storage"]["path"] == str(local_memory)


# ── 예열: 첫 생성을 앞당긴다 ───────────────────────────────────────────────
async def test_prewarm_creates_and_migrates_the_local_file(local_memory):
    assert not local_memory.exists()
    assert await team_runner.prewarm_memory() is True
    assert local_memory.is_file()
    assert memory_database._revision(memory_database.engine()) == db.head_revision()      # 같은 Alembic 마이그레이션이 head 까지 올랐다
    assert await team_runner.prewarm_memory() is True                                      # 이미 열려 있으면 바로 돌아온다


async def test_prewarm_leaves_a_team_database_alone(local_memory, monkeypatch):
    """PostgreSQL 은 `db.startup` 이 이미 올린다 — 예열은 저장소를 열지도, 로컬 파일을 만들지도 않는다."""
    opened: list[int] = []

    def record(self, bound=None):
        opened.append(1)                    # `prewarm_memory` 는 예외를 삼키므로 증거는 던지기가 아니라 이 기록이다
        raise MemoryUnavailable("opened")

    monkeypatch.setattr(store_mod.MemoryStore, "engine", record)
    monkeypatch.setenv(db.ENV_URL, "postgresql+psycopg://nabla:hunter2@127.0.0.1:1/never")
    assert await team_runner.prewarm_memory() is False
    assert opened == [] and not local_memory.parent.exists()
    # 대조 — 같은 탐침이 Team 데이터베이스가 아닐 때는 저장소를 연 것을 잡는다(이 시험이 공허하지 않다는 증거)
    monkeypatch.setenv(db.ENV_URL, "")
    assert await team_runner.prewarm_memory() is False          # 연 시도가 거절돼 False 다
    assert opened == [1]


async def test_prewarm_swallows_a_failure_and_never_prints_its_text(local_memory, monkeypatch, caplog):
    def broken(self, bound=None):
        raise OSError("disk full: C:\\Users\\someone\\secret-folder")

    monkeypatch.setattr(store_mod.MemoryStore, "engine", broken)
    with caplog.at_level(logging.WARNING, logger="nabla.memory"):
        assert await team_runner.prewarm_memory() is False
    shown = " ".join(r.getMessage() for r in caplog.records if r.name == "nabla.memory")
    assert "warm-up skipped" in shown and "OSError" in shown
    assert "secret-folder" not in shown                          # 예외 문장은 경로 · 주소를 담을 수 있다 — 클래스 이름만


async def test_prewarm_stops_waiting_after_its_own_bound(local_memory, monkeypatch, caplog, slots):
    release = threading.Event()

    def hangs(self, bound=None):
        release.wait(20)

    monkeypatch.setattr(store_mod.MemoryStore, "engine", hangs)
    monkeypatch.setattr(team_runner, "MEMORY_OPEN_TIMEOUT", 0.05)
    started = time.monotonic()
    try:
        with caplog.at_level(logging.WARNING, logger="nabla.memory"):
            assert await team_runner.prewarm_memory() is False
        assert time.monotonic() - started < 5
    finally:
        release.set()
    assert any("did not answer in time" in r.getMessage() for r in caplog.records if r.name == "nabla.memory")


def test_startup_opens_the_memory_file_without_any_request(local_memory, monkeypatch):
    """서버가 뜨면 요청이 없어도 파일이 만들어지고 마이그레이션이 끝난다 — 안 하면 첫 노드의 기억 단계가 그 일을 10초 상한 안에서 한다."""
    monkeypatch.setenv("NABLA_MOCK", "1")
    with TestClient(create_app()) as client:
        assert client.get("/health").status_code == 200
        _wait(lambda: memory_database._local is not None)
        assert local_memory.is_file()
        assert memory_database._revision(memory_database._local) == db.head_revision()


def test_a_failing_warmup_does_not_stop_startup(local_memory, monkeypatch, caplog):
    monkeypatch.setenv("NABLA_MOCK", "1")

    def broken(self, bound=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(store_mod.MemoryStore, "engine", broken)
    with caplog.at_level(logging.WARNING, logger="nabla.memory"):
        with TestClient(create_app()) as client:
            assert client.get("/health").status_code == 200
            _wait(lambda: any("warm-up skipped" in r.getMessage() for r in caplog.records))


def test_a_stuck_warmup_does_not_hold_the_health_check(local_memory, monkeypatch, slots):
    """예열이 멈춘 호출 **안에** 있는 채로 서버가 응답한다 — 증거는 시간 여유가 아니라 구성이다: `entered` 가 서 있고 `release` 는 아직 안 풀렸는데
    `/health` 가 200 이다. 예열이 기동을 기다리게 했다면 `TestClient` 진입이 멈춘 호출(60초)이 끝나길 기다려 아래 한도(30초)를 넘는다."""
    release, entered = threading.Event(), threading.Event()

    def hangs(self, bound=None):
        entered.set()
        release.wait(60)

    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setattr(store_mod.MemoryStore, "engine", hangs)
    started = time.monotonic()
    try:
        with TestClient(create_app()) as client:
            _wait(entered.is_set, 30)                             # 예열이 정말 멈춘 호출 안에 있다(공허한 통과가 아니다)
            assert not release.is_set()
            assert client.get("/health").status_code == 200
        assert time.monotonic() - started < 30
    finally:
        release.set()


# ── 건너뛴 기억 단계는 run 의 경고다 ───────────────────────────────────────
def test_a_store_check_that_does_not_answer_is_a_run_warning(monkeypatch, tmp_path, slots):
    release = threading.Event()
    monkeypatch.setattr(team_runner, "MEMORY_STEP_TIMEOUT", 0.05)
    monkeypatch.setattr(TeamRunner, "_memory_store_problem", lambda self: release.wait(10))
    try:
        out, _ = run(team([node("n", "x")], [], "n"), tmp_path / "runs")
    finally:
        release.set()
    assert out["status"] == "completed"                         # 기억은 노드를 막지 않는다
    assert out["warnings"] == [{"kind": "memory_skipped", "node": "n", "reason": "the memory store did not answer in time"}]


def test_busy_memory_workers_are_a_run_warning(monkeypatch, tmp_path):
    taken = threading.BoundedSemaphore(1)
    assert taken.acquire(blocking=False)                       # 슬롯을 다 쥔 앞선 작업들
    monkeypatch.setattr(team_runner, "_MEMORY_SLOTS", taken)
    out, _ = run(team([node("n", "x")], [], "n"), tmp_path / "runs")
    assert out["status"] == "completed"
    assert out["warnings"] == [{"kind": "memory_skipped", "node": "n", "reason": "memory workers are busy"}]


def test_a_store_that_is_not_ready_is_a_run_warning_with_the_stores_own_sentence(monkeypatch, tmp_path, slots):
    def down(self, bound=None):
        raise MemoryUnavailable("The Nabla database is not reachable right now")

    monkeypatch.setattr(store_mod.MemoryStore, "engine", down)
    out, _ = run(team([node("n", "x")], [], "n"), tmp_path / "runs")
    assert out["status"] == "completed"
    assert out["warnings"] == [{"kind": "memory_skipped", "node": "n", "reason": "The Nabla database is not reachable right now"}]


def test_an_empty_reason_still_means_the_store_is_not_ready(monkeypatch, tmp_path, slots):
    """준비 여부는 참 거짓이 아니라 `None` 인가로 가른다 — 빈 문장도 "준비 안 됨" 이다(준비된 노드로 오인해 기억 없이 가고 흔적을 안 남기지 않는다)."""
    def blank(self, bound=None):
        raise MemoryUnavailable("")

    monkeypatch.setattr(store_mod.MemoryStore, "engine", blank)
    out, _ = run(team([node("n", "x")], [], "n"), tmp_path / "runs")
    assert out["warnings"] == [{"kind": "memory_skipped", "node": "n", "reason": ""}]


def test_an_unexpected_store_failure_names_only_the_exception_class(monkeypatch, tmp_path, slots):
    """DB 오류 문장은 주소 · 경로 · SQL 을 담을 수 있다 — 사유에는 클래스 이름만 싣는다."""
    def leaky(self, bound=None):
        raise sa.exc.OperationalError("SELECT 1", {}, Exception("connection to postgresql://nabla:hunter2@10.0.0.5/nabla failed"))

    monkeypatch.setattr(store_mod.MemoryStore, "engine", leaky)
    out, _ = run(team([node("n", "x")], [], "n"), tmp_path / "runs")
    (warning,) = out["warnings"]
    assert warning["reason"] == "the memory store could not be opened (OperationalError)"
    assert "hunter2" not in json.dumps(out["warnings"])


def test_a_failing_section_build_is_a_run_warning(ready_memory, monkeypatch, slots):
    def broken(*args, **kwargs):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(injection, "session_pack", broken)
    out, _ = run(team([node("n", "x", model={"id": "qwen-local"})], [], "n"), ready_memory / "runs")
    assert out["status"] == "completed" and "## Memory" not in out["node_executions"][0]["prompt_composed"]
    assert out["warnings"] == [{"kind": "memory_skipped", "node": "n",
                                "reason": "the memory section could not be built (RuntimeError)"}]
    assert "secret detail" not in json.dumps(out["warnings"])


def test_a_pack_the_store_refuses_is_a_run_warning_not_an_empty_pack(ready_memory, monkeypatch, slots):
    """`session_pack` 은 저장소의 거절을 `(None, [])` 로 삼킨다 — 보여 줄 기억이 없는 것과 같은 모양이다. 못 지은 것은 `on_skip` 으로 알려
    run 의 경고가 된다(DB 가 문장 시간 제한을 넘기면 예전엔 아무 흔적 없이 기억 없이 갔다)."""
    def refuses(self, *args, **kwargs):
        raise MemoryUnavailable("The memory database did not answer in time")

    monkeypatch.setattr(store_mod.MemoryStore, "pack", refuses)
    out, _ = run(team([node("n", "x", model={"id": "qwen-local"})], [], "n"), ready_memory / "runs")
    assert out["status"] == "completed"
    assert out["warnings"] == [{"kind": "memory_skipped", "node": "n", "reason": "The memory database did not answer in time"}]


def test_a_healthy_run_has_no_warnings_key(ready_memory, slots):
    """경고가 없으면 키를 싣지 않는다 — 옛 run 과 같은 모양이고, 읽는 쪽은 `.get("warnings")` 폴백이다(불변식 5)."""
    out, _ = run(team([node("n", "x")], [], "n"), ready_memory / "runs")
    assert out["status"] == "completed" and "warnings" not in out
    assert json.loads((_run_json_path(ready_memory / "runs", out["run_id"])).read_text(encoding="utf-8")).get("warnings") is None


def _run_json_path(runs_root, run_id):
    (path,) = list(runs_root.glob(f"*/run_{run_id}/run.json"))
    return path


def test_the_same_skip_is_recorded_once_and_the_list_is_capped(tmp_path):
    r = make_runner(team([node("n", "x")], [], "n"), tmp_path)
    for _ in range(3):                                          # 루프 · 재시도가 같은 줄을 늘리지 않는다
        r._memory_skipped({"id": "n"}, "memory workers are busy")
    r._memory_skipped({"id": "n"}, "the memory store did not answer in time")
    r._memory_skipped("other", "memory workers are busy")
    assert r.run_warnings == [
        {"kind": "memory_skipped", "node": "n", "reason": "memory workers are busy"},
        {"kind": "memory_skipped", "node": "n", "reason": "the memory store did not answer in time"},
        {"kind": "memory_skipped", "node": "other", "reason": "memory workers are busy"},
    ]
    for i in range(team_runner.RUN_WARNINGS_CAP + 20):
        r._memory_skipped(f"node-{i}", "memory workers are busy")
    assert len(r.run_warnings) == team_runner.RUN_WARNINGS_CAP


def test_a_reason_never_carries_a_credential_url(tmp_path):
    """사유를 만드는 쪽이 조심해도 기록이 들어가는 자리에서 한 번 더 거른다 — 자격이 든 주소가 run.json 에 한 번 남으면 되돌릴 수 없다."""
    assert "hunter2" not in team_runner._scrub("failed: postgresql://nabla:hunter2@10.0.0.5:5432/nabla then retried")
    assert "hunter2" not in team_runner._memory_reason(MemoryUnavailable("see postgresql://u:hunter2@h/db for details"))
    assert team_runner._memory_reason(MemoryUnavailable("x" * 500)) == "x" * (team_runner.REASON_CAP - 3) + "..."      # 잘리면 말줄임으로 끝난다
    from backend import hosted_db

    assert len(hosted_db.REFUSAL) <= team_runner.REASON_CAP                                                           # 호스티드 DB 거절 문장은 잘리지 않는다
    assert team_runner._memory_reason(MemoryUnavailable(hosted_db.REFUSAL)) == hosted_db.REFUSAL
    r = make_runner(team([node("n", "x")], [], "n"), tmp_path)
    r._memory_skipped({"id": "n"}, "bad url https://user:hunter2@example.com/path?token=abc")
    assert "hunter2" not in json.dumps(r.run_warnings) and "token=abc" not in json.dumps(r.run_warnings)


# ── session_pack 의 on_skip: 못 지은 것과 보여 줄 게 없는 것 ──────────────────
class _Store:
    def __init__(self, behaviour):
        self.behaviour = behaviour

    def pack(self, *args, **kwargs):
        if isinstance(self.behaviour, BaseException):
            raise self.behaviour
        return self.behaviour


def _caller():
    from backend.memory.models import Caller

    return Caller(kind="agent", agent_id="claude", session_id="s")


@pytest.fixture
def pack_only():
    from backend.memory import settings

    settings.save({"core": False})


def test_on_skip_hears_about_a_store_refusal_and_an_unexpected_failure(pack_only):
    seen: list[str] = []
    assert injection.session_pack(_caller(), "q", store=_Store(MemoryUnavailable("The memory database did not answer in time")),
                                  on_skip=seen.append) == (None, [])
    assert injection.session_pack(_caller(), "q", store=_Store(RuntimeError("password=hunter2")), on_skip=seen.append) == (None, [])
    assert seen == ["The memory database did not answer in time", "the memory section could not be built (RuntimeError)"]
    assert "hunter2" not in " ".join(seen)


@pytest.mark.parametrize("failure, reason", [(MemoryUnavailable("The memory database did not answer in time"), "The memory database did not answer in time"),
                                             (RuntimeError("password=hunter2"), "the memory section could not be built (RuntimeError)")])
def test_a_note_that_could_not_be_built_says_why_in_the_same_words(monkeypatch, failure, reason):
    from backend.memory import brief

    def fails(*a, **kw):
        raise failure

    monkeypatch.setattr(brief, "start", fails)
    seen: list[str] = []
    assert injection.session_note(_caller(), "q", tools="write", store=object(), on_skip=seen.append) == (None, []) and seen == [reason]


def test_on_skip_is_silent_when_there_is_simply_nothing_to_show(pack_only):
    from backend.memory.store import Pack

    seen: list[str] = []
    assert injection.session_pack(_caller(), "q", store=_Store(Pack()), on_skip=seen.append) == (None, [])
    assert seen == []


def test_a_failing_on_skip_never_breaks_the_pack_path(pack_only):
    def explodes(reason):
        raise RuntimeError("callback failed")

    assert injection.session_pack(_caller(), "q", store=_Store(MemoryUnavailable("busy")), on_skip=explodes) == (None, [])


# ── nabla run 이 기억에 닿는 길 ────────────────────────────────────────────
def _cli_team(tmp_path):
    from _teams import solo

    path = tmp_path / "team.json"
    path.write_text(json.dumps(solo(), ensure_ascii=False), encoding="utf-8")
    return str(path)


@pytest.fixture
def cli_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    return tmp_path


def test_a_cli_run_warms_the_store_before_its_first_node_and_asks_the_server_for_keys(cli_isolated, monkeypatch, capsys):
    """`nabla run` 은 서버가 열어 둔 기억 열쇠 발급(`POST /api/memory/keys`)을 청하는 클라이언트를 러너에 주고, 러너를 만들기 전에 로컬 기억 파일의
    첫 생성을 끝낸다(D470). 서버가 없으면 클라이언트가 None 을 돌려줘 그 노드는 도구 없이 꾸러미만 받는다."""
    from backend.memory.keys import MemoryKeyClient

    order: list[str] = []
    captured: dict = {}

    async def warm():
        order.append("warm")
        return True

    class Spy(TeamRunner):
        def __init__(self, *args, **kwargs):
            order.append("runner")
            captured.update(kwargs)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(team_runner, "prewarm_memory", warm)    # `_execute` 가 부를 때 읽는 이름이다(지역 import — 맨 위 import 줄을 건드리지 않는다)
    monkeypatch.setattr("backend.executor.team_runner.TeamRunner", Spy)
    monkeypatch.setenv("NABLA_MOCK", "1")                       # 어댑터는 mock 이지만 `--mock` 플래그는 없다 — 실제 `nabla run` 의 배선이다
    assert cli.main(["run", _cli_team(cli_isolated), "q", "--json"]) == 0
    capsys.readouterr()
    assert order == ["warm", "runner"]
    assert isinstance(captured["memory_keys"], MemoryKeyClient)


def test_a_mock_cli_run_warms_nothing_and_asks_the_server_for_no_keys(cli_isolated, monkeypatch, capsys):
    """`--mock` 은 서버에 열쇠를 청하지도, 저장소를 데우지도 않는다(꾸러미는 러너가 저장소에서 읽을 수 있다 — 그건 이 시험이 재는 것이 아니다)."""
    order: list[str] = []
    captured: dict = {}

    async def warm():
        order.append("warm")
        return True

    class Spy(TeamRunner):
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(team_runner, "prewarm_memory", warm)
    monkeypatch.setattr("backend.executor.team_runner.TeamRunner", Spy)
    assert cli.main(["run", _cli_team(cli_isolated), "q", "--mock", "--json"]) == 0
    capsys.readouterr()
    assert order == [] and captured["memory_keys"] is None


def test_a_server_started_run_gets_the_servers_key_store():
    """서버가 띄우는 run 은 프로세스 안의 `MemoryKeys` 를 러너에 받는다(`RunManager`) — 도구 다리의 열쇠는 서버 메모리에만 있다."""
    from backend.memory.keys import MemoryKeys

    assert isinstance(create_app().state.manager.memory_keys, MemoryKeys)
