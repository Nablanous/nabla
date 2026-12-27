"""Task 의 종량 비용 문 - 승인 없이는 시작하지 않고, 승인은 정확히 한 번 돈다 (Nebula N1 design §6.4 의 Task 흐름, 모두 밀폐).

실제 앱(`create_app()`)에 `/api/tasks` · `/api/spend/*` 를 부른다. run 시작은 `RunManager.start` 를 가로채 러너에 넘어간 (구조, 인자)만 담는다 - 모델 · CLI 는 하나도 뜨지 않고 어댑터 호출은 0 이다.
종량 대상은 합성 단가의 API 에이전트(`paid-agent`)이고 상한 증거 행을 깔아 `bounded` 로 만든다(증거 표는 출하 때 비어 있다). mock 인스턴스에서 문을 시험하려고 `NABLA_SPEND_GATE=on` 을 켠다.
"""
from __future__ import annotations

import json
import shutil
from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest

pytestmark = [pytest.mark.human_api, pytest.mark.spend_gate]
from httpx import ASGITransport, AsyncClient

from backend import spend_gate as gate
from backend import spend_ledger as ledger
from backend import reports, storage, task_cost, tasks
from backend.accounts import identity
from backend.main import RunManager, create_app
from _paths import REPO_ROOT
from _spend_helpers import PAID_ID, PAID_MODEL, Clock, agent_doc, evidence_row, install, paid_entry
from _optional import needs_seed_roster

CONN = "local-bot"
ENTRY = paid_entry(max_tokens=1000)


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """registry 사본 · 합성 종량 에이전트 · 증거 행 · tmp 뿌리 · mock + 문 켬 · 시작 가로채기. 가로챈 시작은 예약을 돌려준다(그 run 이 곧 끝난 것처럼)."""
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    install(tmp_path, entries=[ENTRY], agents=[agent_doc("paid-agent"), agent_doc("paid-two", name="Paid Two")], evidence=[evidence_row(ENTRY)])
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setenv("NABLA_SPEND_GATE", "on")                      # mock 인스턴스에서도 Task 문을 켠다
    monkeypatch.setenv("PAID_TEST_API_KEY", "sk-test-not-a-real-key")
    started: list[dict] = []

    def start(self, struct, query, mode, **kwargs):
        started.append({"struct": struct, "query": query, "mode": mode, **kwargs})
        kwargs["reservation"].release()
        return kwargs["run_id"]

    monkeypatch.setattr(RunManager, "start", start)
    clock = Clock(2026, 10, 20, 9, 0, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    # Task 의 시각도 같은 시계를 따른다 - 두 시계가 갈리면 "방금 시작한 의도" 판정이 틀어진다
    monkeypatch.setattr(tasks, "_now", lambda: clock.now.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"))
    connect()
    return SimpleNamespace(root=tmp_path, started=started, clock=clock)


@pytest.fixture
async def api(hub):
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        client.app = app
        yield client


def connect(conn_id=CONN, *, agents=("paid-agent", "paid-two", "codex", "claude"), max_permission="edits"):
    return tasks.put_connection(conn_id, {"kind": "local", "service": "claude", "transport": "stdio",
                                          "allow": {"agents": list(agents), "teams": [], "workspace_roots": [], "max_permission": max_permission},
                                          "auto_accept": []})


def body(rid="r-1", agent="paid-agent", **kw):
    out = {"connection": CONN, "request_id": rid, "agent_id": agent, "task": "Check the leads", "permission": "plan"}
    out.update(kw)
    return out


async def delegate(api, rid="r-1", **kw):
    return await api.post("/api/tasks", json=body(rid, **kw))


async def waiting(api, rid="r-1", **kw):
    """종량 대상을 맡기고 비용 승인 대기를 돌려받는다 - (Task, 승인 id)."""
    reply = await delegate(api, rid, **kw)
    assert reply.status_code == 202, reply.text
    out = reply.json()
    return out["task"], out["approval_id"]


async def approve(api, approval_id, **kw):
    return await api.post(f"/api/spend/approvals/{approval_id}/approve", json=kw or None)


def approvals(state="open"):
    docs = gate.list_approvals(states=None if state == "all" else gate.OPEN_STATES)
    return sorted(docs, key=lambda d: (d["key"], d["seq"]))


def reserve_lines(root):
    day = ledger.day_path(ledger.day_of(ledger.now()))
    rows = [json.loads(raw) for raw in day.read_text(encoding="utf-8").splitlines() if raw.strip()] if day.exists() else []
    return [r for r in rows if r["kind"] == "reserve"]


def task_files(root):
    return sorted((root / "inbox" / "tasks").glob("task_*.json"))


# ═══ ① 승인 없이는 시작하지 않는다 ══════════════════════════════════════════
async def test_a_paid_target_without_approval_waits_and_nothing_starts(hub, api):
    reply = await delegate(api)
    assert reply.status_code == 202
    out = reply.json()
    assert out["status"] == "needs_cost_approval" and out["approval_id"].startswith("spa_") and out["task_id"] == out["task"]["id"]
    assert out["estimate"]["usd_milli"] > 0 and out["pairs"][0]["agent_id"] == "paid-agent" and out["daily"]["cap_usd"] == 5.0
    task = out["task"]
    assert task["status"] == "requested" and task["approval"]["state"] == "pending" and task["runs"] == []
    assert task["cost"]["state"] == "needs_cost_approval" and task["cost"]["approval_id"] == out["approval_id"]
    assert hub.started == []                                                                       # run 0 - 어댑터 호출 0
    docs = approvals()
    assert [d["state"] for d in docs] == ["pending"] and docs[0]["scope"] == "task" and docs[0]["task_id"] == task["id"]
    assert ledger.today_summary()["reserved_usd_milli"] == 0                                        # 승인 전에는 돈을 걸지 않는다


async def test_replaying_the_same_request_returns_the_same_waiting_task(hub, api):
    first, aid = await waiting(api)
    again = await delegate(api)
    assert again.status_code == 202 and again.json()["task"]["id"] == first["id"] and again.json()["approval_id"] == aid
    assert len(task_files(hub.root)) == 1 and len(approvals()) == 1 and hub.started == []


async def test_a_paid_target_whose_cap_cannot_be_proved_is_refused_before_anything_is_written(hub, api):
    install(hub.root, evidence=[])                                                                  # 상한 증거 표가 비었다(출하 상태)
    reply = await delegate(api)
    assert reply.status_code == 422
    out = reply.json()
    assert out["code"] == "cost_bound_unavailable" and out["reason"] == "output_cap" and out["fix"] and out["detail"].startswith("Nabla cannot cap")
    assert out["pair"]["agent_id"] == "paid-agent" and out["unbounded"][0]["reason"] == "output_cap"
    assert task_files(hub.root) == [] and approvals("all") == [] and hub.started == []              # Task 도 승인 기록도 없다 - 승인으로 열리지 않는다


@needs_seed_roster
async def test_an_unknown_billing_cli_agent_is_treated_as_metered_and_refused(hub, api):
    reply = await delegate(api, agent="codex")
    assert reply.status_code == 422 and reply.json()["code"] == "cost_bound_unavailable" and reply.json()["reason"] == "transport"
    assert task_files(hub.root) == [] and approvals("all") == [] and hub.started == []


@needs_seed_roster
async def test_a_subscription_cli_agent_starts_immediately_as_before(hub, api, monkeypatch):
    monkeypatch.setattr(identity, "status", lambda vendor, folder=None, **kw: {"logged_in": True, "auth_method": "claude.ai", "plan": "max", "email": None, "org": None})
    reply = await delegate(api, agent="claude")
    assert reply.status_code == 200 and reply.json()["status"] == "running" and len(hub.started) == 1      # D165 그대로 - 승인 없이 바로 시작
    assert approvals("all") == []


@needs_seed_roster
async def test_a_declared_subscription_opens_an_unknown_cli_agent(hub, api):
    from backend.accounts import store

    store.declare_billing("codex", "subscription")
    reply = await delegate(api, agent="codex")
    assert reply.status_code == 200 and reply.json()["status"] == "running"
    store.declare_billing("codex", None)


# ═══ ② 승인은 정확히 한 번 돈다 ═════════════════════════════════════════════
async def test_approving_starts_the_task_once_and_a_second_press_is_refused(hub, api):
    task, aid = await waiting(api)
    ok = await approve(api, aid)
    assert ok.status_code == 200, ok.text
    started = ok.json()
    assert started["status"] == "running" and len(started["runs"]) == 1 and started["cost"]["state"] == "approved"
    assert len(hub.started) == 1 and hub.started[0]["origin"]["task_id"] == task["id"]
    doc = gate.read_approval(aid)
    assert doc["state"] == "approved" and doc["approved_usd_milli"] > 0 and doc["decided_by"] and doc["decided_by"] != "session"
    again = await approve(api, aid)
    assert again.status_code == 409 and len(hub.started) == 1                                      # 두 번 눌러도 run 은 하나다
    assert len(reserve_lines(hub.root)) == 1                                                       # 예약도 정확히 한 번


async def test_the_replayed_request_after_approval_returns_the_running_task_without_a_second_run(hub, api):
    task, aid = await waiting(api)
    await approve(api, aid)
    again = await delegate(api)
    assert again.status_code == 200 and again.json()["id"] == task["id"] and len(hub.started) == 1


async def test_the_approved_maximum_is_what_the_person_typed_and_it_is_reserved_in_full(hub, api):
    task, aid = await waiting(api)
    ok = await approve(api, aid, approved_usd=1.25)
    assert ok.status_code == 200
    assert gate.read_approval(aid)["approved_usd_milli"] == 1250 and ledger.status(aid)["R"] == 1250
    assert ledger.today_summary()["reserved_usd_milli"] == 1250
    assert ok.json()["cost"]["approved_usd"] == 1.25


async def test_the_default_maximum_is_the_estimate_plus_the_reapproval_margin(hub, api):
    task, aid = await waiting(api)
    doc = gate.read_approval(aid)
    await approve(api, aid)
    assert gate.read_approval(aid)["approved_usd_milli"] == doc["estimate"]["usd_milli"] * 120 // 100


async def test_a_bad_approval_body_is_a_400_and_changes_nothing(hub, api):
    task, aid = await waiting(api)
    for bad in ({"approved_usd": 0}, {"approved_usd": -1}, {"approved_usd": True}, {"approved_usd": "5"}, {"approved_usd": 100000}, {"unknown": 1}, {"share_result": True}):
        reply = await approve(api, aid, **bad)
        assert reply.status_code in (400, 422), (bad, reply.text)
    assert gate.read_approval(aid)["state"] == "pending" and hub.started == [] and reserve_lines(hub.root) == []


async def test_a_missing_approval_is_a_404_and_a_conversation_approval_is_decided_by_its_own_flow(hub, api):
    assert (await approve(api, "spa_" + "0" * 24)).status_code == 404
    assert (await api.post("/api/spend/approvals/spa_" + "0" * 24 + "/reject", json={})).status_code == 404
    chat = gate.create_approval(gate.new_approval(scope="chat_session", owner="c", fingerprint="f", items=[], estimate_doc={"usd_milli": 100}))[0]
    ok = await approve(api, chat["approval_id"], approved_usd=0.2)                                  # 대화 예산은 같은 라우트로 눌리지만 Task 를 시작하지 않는다
    assert ok.status_code == 200 and ok.json()["state"] == "approved" and hub.started == [] and ledger.today_summary()["reserved_usd_milli"] == 200


# ═══ ③ 견적이 크게 자랐다 ═══════════════════════════════════════════════════
async def test_an_estimate_that_grew_past_the_margin_refuses_and_rewrites_the_card_then_a_second_press_works(hub, api):
    task, aid = await waiting(api)
    before = gate.read_approval(aid)["estimate"]["usd_milli"]
    install(hub.root, entries=[paid_entry(max_tokens=1000, price=(3.0, 12.0))], evidence=[evidence_row(ENTRY)])      # 단가가 세 배가 됐다
    storage.clear_model_cache() if hasattr(storage, "clear_model_cache") else None
    grew = await approve(api, aid)
    assert grew.status_code == 409 and grew.json()["code"] == "estimate_grew" and grew.json()["estimate"]["usd_milli"] > before * 12 // 10
    assert hub.started == [] and gate.read_approval(aid)["state"] == "pending" and gate.read_approval(aid)["estimate"]["usd_milli"] == grew.json()["estimate"]["usd_milli"]
    refreshed = (await api.get(f"/api/tasks/{task['id']}")).json()
    assert refreshed["cost"]["estimate"]["usd_milli"] == grew.json()["estimate"]["usd_milli"]        # 카드의 견적도 새 값이다
    ok = await approve(api, aid)                                                                      # 새 견적을 보고 다시 누른다
    assert ok.status_code == 200 and len(hub.started) == 1


async def test_an_estimate_that_grew_because_the_clock_entered_a_peak_window_refuses_then_a_second_press_works(hub, api):
    """(3) 견적이 허용 폭을 넘게 자랐다 - 요청한 뒤 시계가 피크 시간대로 들어갔다(같은 일의 값이 두 배다). 20% 는 다시 승인하는 문턱이지 지출의 허용 초과가 아니다."""
    peaky = paid_entry(max_tokens=1000, peak={"multiplier": 2.0, "utc_windows": [["10:00", "11:00"]], "weekdays": [0, 1, 2, 3, 4, 5, 6]})
    install(hub.root, entries=[peaky], evidence=[evidence_row(peaky)])
    hub.clock.set(2026, 10, 20, 9, 0, 0)                                                                  # 00:00 UTC - 창 밖이고 견적이 보는 앞 10분에도 닿지 않는다
    task, aid = await waiting(api)
    quiet = gate.read_approval(aid)["estimate"]
    assert quiet["peak_applied"] is False
    hub.clock.set(2026, 10, 20, 19, 30, 0)                                                                # 10:30 UTC - 피크 창 안이다
    grew = await approve(api, aid)
    body = grew.json()
    assert grew.status_code == 409 and body["code"] == "estimate_grew" and body["estimate"]["peak_applied"] is True
    assert body["estimate"]["usd_milli"] == quiet["usd_milli"] * 2 and hub.started == [] and reserve_lines(hub.root) == []
    assert gate.read_approval(aid)["state"] == "pending" and gate.read_approval(aid)["estimate"]["peak_applied"] is True
    ok = await approve(api, aid)                                                                           # 새 견적을 보고 다시 누른다
    assert ok.status_code == 200 and len(hub.started) == 1


# ═══ ④ 하루 상한 ════════════════════════════════════════════════════════════
async def test_an_approval_above_what_is_left_of_the_day_is_refused_even_with_the_press(hub, api):
    task, aid = await waiting(api)
    over = await approve(api, aid, approved_usd=6.0)
    assert over.status_code == 409 and over.json()["code"] == "daily_cap_reached" and over.json()["daily"]["cap_usd"] == 5.0
    assert gate.read_approval(aid)["state"] == "pending" and hub.started == [] and ledger.today_summary()["reserved_usd_milli"] == 0
    stored = (await api.get(f"/api/tasks/{task['id']}")).json()
    assert "start_intent" not in stored and stored["status"] == "requested"                          # 열었던 의도는 닫혔다
    ok = await approve(api, aid, approved_usd=2.0)                                                     # 몫을 줄이면 눌린다
    assert ok.status_code == 200 and len(hub.started) == 1


async def test_a_full_day_refuses_every_new_approval_and_the_next_day_opens_again(hub, api):
    ledger.set_policy({"daily_cap_usd": 0.5})
    task, aid = await waiting(api)
    assert (await approve(api, aid, approved_usd=0.5)).status_code == 200
    second, aid2 = await waiting(api, "r-2")
    blocked = await approve(api, aid2, approved_usd=0.1)
    assert blocked.status_code == 409 and blocked.json()["code"] == "daily_cap_reached" and len(hub.started) == 1
    assert gate.read_approval(aid2)["state"] == "pending"
    hub.clock.advance(hours=24)                                                                        # 다음 날 - 새 날의 장부는 비어 있다
    third, aid3 = await waiting(api, "r-3", task="Another one")
    assert (await approve(api, aid3, approved_usd=0.1)).status_code == 200 and len(hub.started) == 2
    assert ledger.today_summary()["reserved_usd_milli"] == 100                                         # 어제의 승인은 어제 날에 걸려 있다


# ═══ ⑧ 승인은 다른 Task 로 새지 않는다 ═══════════════════════════════════════
async def test_an_approval_belongs_to_its_own_task_only(hub, api):
    first, aid1 = await waiting(api, "r-1")
    second, aid2 = await waiting(api, "r-2", task="Check the leads again")
    assert aid1 != aid2 and first["id"] != second["id"]
    await approve(api, aid1)
    other = (await api.get(f"/api/tasks/{second['id']}")).json()
    assert other["status"] == "requested" and other["cost"]["state"] == "needs_cost_approval" and len(hub.started) == 1
    # 같은 request_id 에 다른 내용을 보내면 새 Task 도 새 승인도 아니다(멱등 키 충돌)
    clash = await api.post("/api/tasks", json=body("r-1", task="A different instruction"))
    assert clash.status_code == 409 and len(approvals("all")) == 2


# ═══ ⑩ 지금의 승인 경로는 비용 대기 Task 를 시작하지 못한다 ═════════════════════
async def test_the_plain_task_approval_cannot_start_a_task_that_waits_for_its_cost(hub, api):
    task, aid = await waiting(api)
    plain = await api.post(f"/api/tasks/{task['id']}/approve", json={})
    assert plain.status_code == 409 and "cost approval" in plain.json()["detail"] and hub.started == []
    assert gate.read_approval(aid)["state"] == "pending"
    ok = await approve(api, aid)
    assert ok.status_code == 200 and len(hub.started) == 1


# ═══ 거절 · 철회 · 만료 ═════════════════════════════════════════════════════
async def test_rejecting_the_cost_approval_rejects_the_task_and_never_reserves(hub, api):
    task, aid = await waiting(api)
    done = await api.post(f"/api/spend/approvals/{aid}/reject", json={})
    assert done.status_code == 200 and done.json()["action"] == "rejected" and done.json()["task"]["status"] == "rejected"
    assert gate.read_approval(aid)["state"] == "denied" and hub.started == [] and ledger.today_summary()["reserved_usd_milli"] == 0
    assert (await approve(api, aid)).status_code == 409


async def test_withdrawing_an_approved_task_that_never_started_frees_the_reservation(hub, api, monkeypatch):
    task, aid = await waiting(api)

    async def cut_before_start(self, task_id, *a, **k):
        raise Killed("cut after the approval file, before the body wrote a run")

    real = tasks.TaskService._approve_locked
    monkeypatch.setattr(tasks.TaskService, "_approve_locked", cut_before_start)
    with pytest.raises(Killed):
        await approve(api, aid, approved_usd=1.0)
    monkeypatch.setattr(tasks.TaskService, "_approve_locked", real)
    assert gate.read_approval(aid)["state"] == "approved" and ledger.today_summary()["reserved_usd_milli"] == 1000 and hub.started == []
    assert (await approve(api, aid)).status_code == 409                                                 # 커밋 뒤 · 시작 전의 다시 누름은 409 다(영수증이 없어 이을 수 없다)
    cards = (await api.get("/api/spend/approvals")).json()["approvals"]
    assert [c["not_started"] for c in cards if c["approval_id"] == aid] == [True]                         # 카드가 "Approved · not started" 로 보인다
    done = await api.post(f"/api/spend/approvals/{aid}/reject", json={})                               # Withdraw
    assert done.status_code == 200 and done.json()["action"] == "withdrawn" and done.json()["task"]["status"] == "withdrawn"
    assert gate.read_approval(aid)["state"] == "withdrawn" and ledger.today_summary()["reserved_usd_milli"] == 0


async def test_an_expired_waiting_approval_closes_the_task_when_it_is_read(hub, api):
    task, aid = await waiting(api)
    hub.clock.advance(hours=25)
    seen = (await api.get(f"/api/tasks/{task['id']}")).json()
    assert seen["status"] == "withdrawn" and seen["approval"]["reason"] == "expired" and seen["cost"]["state"] == "withdrawn"
    assert gate.read_approval(aid)["state"] == "expired" and hub.started == []
    late = await approve(api, aid)
    assert late.status_code == 409


async def test_the_startup_sweep_closes_expired_waits_and_orphans(hub, api):
    task, aid = await waiting(api)
    other, aid2 = await waiting(api, "r-2", task="Second one")
    (hub.root / "inbox" / "tasks" / f"{other['id']}.json").unlink()                                  # Task 가 사라졌다
    hub.clock.advance(hours=25)
    stats = task_cost.sweep()
    assert stats["closed"] >= 1 and stats["expired"] >= 1
    assert gate.read_approval(aid)["state"] == "expired" and gate.read_approval(aid2)["state"] in ("withdrawn", "denied")
    assert tasks.read_task(task["id"])["status"] == "withdrawn"


# ═══ 정산 ═══════════════════════════════════════════════════════════════════
async def test_a_finished_run_settles_the_task_s_approval_and_frees_the_unused_share(hub, api):
    task, aid = await waiting(api)
    ok = (await approve(api, aid, approved_usd=2.0)).json()
    run_id = hub.started[0]["run_id"]
    folder = hub.root / "runs" / "2026-10-20" / f"run_{run_id}"
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({"run_id": run_id, "status": "completed", "final_output": "done", "call_executions": []}), encoding="utf-8")
    seen = (await api.get(f"/api/tasks/{ok['id']}")).json()
    assert seen["status"] in ("completed", "done") or seen["status"] in tasks.TERMINAL
    assert gate.read_approval(aid)["state"] in ("settled", "exhausted")
    assert ledger.today_summary()["reserved_usd_milli"] == 0                                         # 쓰지 않은 몫은 돌아왔다
    assert seen["cost"]["state"] == "settled" and seen["cost"]["measured_usd"] == 0.0


# ═══ ⑨ 상한 셈은 재시작을 넘는다 ═════════════════════════════════════════════
async def test_the_ledger_survives_a_restart_and_unsettled_requests_count_as_spent(hub, api):
    task, aid = await waiting(api)
    await approve(api, aid, approved_usd=2.0)
    from backend import spend_guard

    entry = next(m for m in storage.list_models() if m["id"] == PAID_ID)
    guard = spend_guard.Guard(aid, gate.make_pair(agent_id="paid-agent", harness=PAID_ID, model=PAID_MODEL), entry, since=gate.since_day(gate.read_approval(aid)))
    sent = guard.reserve({"model": PAID_MODEL, "max_tokens": 1000, "messages": [{"role": "user", "content": "hi"}]})   # 보내고 정산 줄이 없다(프로세스가 죽었다)
    assert isinstance(sent, spend_guard.Reservation)
    before = ledger.today_summary()
    ledger.reset_caches()                                                                             # 재시작 - 줄을 처음부터 다시 접는다
    app2 = create_app()
    async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://test") as fresh:
        today = (await fresh.get("/api/spend/today")).json()
    assert today["reserved_usd_milli"] == before["reserved_usd_milli"] == 2000 and today["remaining_usd_milli"] == before["remaining_usd_milli"]
    assert ledger.approval_spend(aid)["inflight"] == sent.usd_milli                                   # 정산 없는 요청 예약은 쓴 것으로 센다


# ═══ ⑬ 커밋의 회복 ══════════════════════════════════════════════════════════
class Killed(RuntimeError):
    pass


async def test_a_press_cut_after_the_intent_leaves_no_run_and_the_next_press_finishes_the_commit_once(hub, api, monkeypatch):
    task, aid = await waiting(api)
    real = ledger.approve_reserve
    monkeypatch.setattr(ledger, "approve_reserve", lambda *a, **k: (_ for _ in ()).throw(Killed("cut before the reservation")))
    with pytest.raises(Killed):
        await approve(api, aid, approved_usd=1.0)
    monkeypatch.setattr(ledger, "approve_reserve", real)
    cut = tasks.read_task(task["id"])
    assert cut["start_intent"]["approval_id"] == aid and cut["runs"] == [] and gate.read_approval(aid)["state"] == "pending" and reserve_lines(hub.root) == []
    assert hub.started == []                                                                          # 재시작만으로는 시작 0
    ok = await approve(api, aid)                                                                      # 다시 누르면 커밋이 마저 된다
    assert ok.status_code == 200 and len(hub.started) == 1 and len(reserve_lines(hub.root)) == 1 and ledger.status(aid)["R"] == 1000


async def test_a_press_cut_after_the_reservation_does_not_reserve_twice(hub, api, monkeypatch):
    task, aid = await waiting(api)
    real = gate.set_state

    def cut(approval_id, state, **kw):
        if state == "approved":
            raise Killed("cut before the approval file")
        return real(approval_id, state, **kw)

    monkeypatch.setattr(gate, "set_state", cut)
    with pytest.raises(Killed):
        await approve(api, aid, approved_usd=1.0)
    monkeypatch.setattr(gate, "set_state", real)
    assert len(reserve_lines(hub.root)) == 1 and gate.read_approval(aid)["state"] == "pending" and hub.started == []
    ok = await approve(api, aid)
    assert ok.status_code == 200 and len(hub.started) == 1 and len(reserve_lines(hub.root)) == 1     # 예약은 정확히 한 번 · run 은 한 번


async def test_a_cut_commit_that_is_never_pressed_again_expires_and_frees_the_reservation(hub, api, monkeypatch):
    task, aid = await waiting(api)
    real = gate.set_state
    monkeypatch.setattr(gate, "set_state", lambda approval_id, state, **kw: (_ for _ in ()).throw(Killed("cut")) if state == "approved" else real(approval_id, state, **kw))
    with pytest.raises(Killed):
        await approve(api, aid, approved_usd=1.0)
    monkeypatch.setattr(gate, "set_state", real)
    assert ledger.today_summary()["reserved_usd_milli"] == 1000
    hub.clock.advance(hours=25)
    task_cost.sweep()                                                                                  # 기동 훑기
    assert gate.read_approval(aid)["state"] == "expired" and ledger.today_summary()["reserved_usd_milli"] == 0 and hub.started == []
    assert tasks.read_task(task["id"])["status"] == "withdrawn"


async def test_a_cut_commit_when_the_day_got_full_closes_the_intent_and_keeps_the_approval_pending(hub, api, monkeypatch):
    task, aid = await waiting(api)
    real = ledger.approve_reserve
    monkeypatch.setattr(ledger, "approve_reserve", lambda *a, **k: (_ for _ in ()).throw(Killed("cut before the reservation")))
    with pytest.raises(Killed):
        await approve(api, aid, approved_usd=3.0)
    monkeypatch.setattr(ledger, "approve_reserve", real)
    assert tasks.read_task(task["id"])["start_intent"]["approval_id"] == aid
    assert real("someone-else", 4800)["ok"]                                                            # 그 사이 하루 상한이 거의 찼다
    full = await approve(api, aid)
    assert full.status_code == 409 and full.json()["code"] == "daily_cap_reached"
    assert "start_intent" not in tasks.read_task(task["id"]) and gate.read_approval(aid)["state"] == "pending" and hub.started == []
    ledger.release_approval("someone-else")                                                              # 하루에 틈이 생겼다
    ok = await approve(api, aid, approved_usd=1.0)
    assert ok.status_code == 200 and len(hub.started) == 1 and len(reserve_lines(hub.root)) == 2         # someone-else 의 예약과 이 승인의 예약


async def test_a_cut_commit_whose_task_was_closed_meanwhile_is_released_by_the_sweep(hub, api, monkeypatch):
    task, aid = await waiting(api)
    real = gate.set_state
    monkeypatch.setattr(gate, "set_state", lambda approval_id, state, **kw: (_ for _ in ()).throw(Killed("cut")) if state == "approved" else real(approval_id, state, **kw))
    with pytest.raises(Killed):
        await approve(api, aid, approved_usd=1.0)
    monkeypatch.setattr(gate, "set_state", real)
    stopped = await api.post(f"/api/tasks/{task['id']}/stop", json={})
    assert stopped.status_code == 200
    task_cost.sweep()
    assert gate.read_approval(aid)["state"] in ("withdrawn", "denied") and ledger.today_summary()["reserved_usd_milli"] == 0


async def test_a_reservation_that_a_cap_lowering_drained_is_replaced_by_a_new_approval(hub, api, monkeypatch):
    """고갈된 예약 - 끊긴 커밋의 예약을 상한 낮추기가 0 으로 덜면 같은 승인을 다시 눌러도 커밋을 마저 하지 않고 `seq + 1` 의 새 승인으로 잇는다."""
    task, aid = await waiting(api)
    real = gate.set_state
    monkeypatch.setattr(gate, "set_state", lambda approval_id, state, **kw: (_ for _ in ()).throw(Killed("cut")) if state == "approved" else real(approval_id, state, **kw))
    with pytest.raises(Killed):
        await approve(api, aid, approved_usd=1.0)
    monkeypatch.setattr(gate, "set_state", real)
    ledger.set_policy({"daily_cap_usd": 0.0})                                                          # 상한 낮추기가 그 예약을 0 으로 덜었다
    assert ledger.status(aid)["state"] == "depleted"
    ledger.set_policy({"daily_cap_usd": 5.0})                                                          # 상한을 되돌린다
    replaced = await approve(api, aid)
    assert replaced.status_code == 409 and replaced.json()["code"] == "approval_replaced" and hub.started == []
    new_id = replaced.json()["approval_id"]
    assert new_id and new_id != aid and gate.read_approval(new_id)["seq"] == 1 and gate.read_approval(new_id)["state"] == "pending"
    assert gate.read_approval(aid)["state"] == "withdrawn" and gate.read_approval(new_id)["replaces"] == aid
    ok = await approve(api, new_id, approved_usd=1.0)
    assert ok.status_code == 200 and len(hub.started) == 1 and ledger.status(new_id)["R"] == 1000


# ═══ ⑭ 풀린 승인 ════════════════════════════════════════════════════════════
async def test_a_start_the_body_refused_releases_the_approval_and_a_new_one_carries_on(hub, api, monkeypatch):
    task, aid = await waiting(api)
    real = tasks.TaskService._approve_locked
    calls = {"n": 0}

    async def flaky(self, task_id, *a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise tasks.StartRefused(409, "the connection could not be re-checked")
        return await real(self, task_id, *a, **k)

    monkeypatch.setattr(tasks.TaskService, "_approve_locked", flaky)
    first = await approve(api, aid, approved_usd=1.0)
    assert first.status_code == 409 and hub.started == []
    old, new = gate.read_approval(aid), next(d for d in approvals() if d["state"] == "pending")
    assert old["state"] == "withdrawn" and new["seq"] == 1 and new["replaces"] == aid and new["approval_id"] != aid
    assert ledger.today_summary()["reserved_usd_milli"] == 0 and "start_intent" not in tasks.read_task(task["id"])
    assert tasks.read_task(task["id"])["cost"]["approval_id"] == new["approval_id"]
    assert (await approve(api, aid)).status_code == 409                                                # 옛 승인을 다시 누르면 409
    ok = await approve(api, new["approval_id"], approved_usd=1.0)                                      # 거절 사유를 고친 뒤 새 승인을 누른다
    assert ok.status_code == 200 and len(hub.started) == 1
    live = [r for r in reserve_lines(hub.root)]
    assert len(live) == 2 and ledger.status(new["approval_id"])["R"] == 1000                           # 옛 예약은 풀렸고 새 예약 하나가 살아 있다


async def _cut_rollback(hub, api, monkeypatch, cut_after, *, shrink_to_zero):
    """본문이 시작 전에 거절하고(`StartRefused`) 롤백이 `cut_after` 단계 직후에 끊긴다 - ⓐ `release`(장부) · ⓑ 승인 `withdrawn` · ⓒ 새 승인 만들기. `shrink_to_zero` 면 본문이 거절하기 전에
    상한 낮추기가 이 승인의 남은 몫을 0 으로 덜었다(남은 몫 0 이어도 `release` 가 되돌림의 표지로 적혀야 한다). 끊긴 뒤의 상태를 돌려준다."""
    task, aid = await waiting(api)
    since = gate.since_day(gate.read_approval(aid)) or None
    real_release, real_set_state, real_create = ledger.release_approval, gate.set_state, gate.create_approval
    real_body = tasks.TaskService._approve_locked

    async def refuse(self, task_id, *a, **k):
        if shrink_to_zero:
            ledger.set_policy({"daily_cap_usd": 0.0})                                                    # 상한 낮추기가 이 승인의 남은 몫을 0 으로 덜었다
        raise tasks.StartRefused(409, "refused before the start")

    def after_release(*a, **k):
        out = real_release(*a, **k)
        if cut_after == "release":
            raise Killed("cut right after the release line")
        return out

    def after_withdrawn(approval_id, state, **kw):
        out = real_set_state(approval_id, state, **kw)
        if cut_after == "withdrawn" and state == "withdrawn":
            raise Killed("cut right after the approval file was withdrawn")
        return out

    def after_successor(doc):
        out = real_create(doc)
        if cut_after == "successor":
            raise Killed("cut right after the new approval was created")
        return out

    monkeypatch.setattr(tasks.TaskService, "_approve_locked", refuse)
    monkeypatch.setattr(ledger, "release_approval", after_release)
    monkeypatch.setattr(gate, "set_state", after_withdrawn)
    monkeypatch.setattr(gate, "create_approval", after_successor)
    with pytest.raises(Killed):
        await approve(api, aid, approved_usd=1.0)
    for owner, name, real in ((ledger, "release_approval", real_release), (gate, "set_state", real_set_state), (gate, "create_approval", real_create),
                              (tasks.TaskService, "_approve_locked", real_body)):
        monkeypatch.setattr(owner, name, real)                                                             # 시작을 거절하던 원인이 고쳐졌다 - 끊긴 프로세스가 다시 떴다
    return task, aid, since


@pytest.mark.parametrize("shrink_to_zero", [False, True], ids=["with-budget", "zero-balance"])
@pytest.mark.parametrize("cut_after", ["release", "withdrawn", "successor"])
async def test_a_rollback_cut_after_any_step_is_finished_by_the_sweep_and_ends_in_the_same_place(hub, api, monkeypatch, cut_after, shrink_to_zero):
    """되돌림의 네 단계(ⓐ release · ⓑ 승인 withdrawn · ⓒ 새 승인 · ⓓ Task 쓰기) 사이마다 끊고 재시작해도 끝은 같다: 옛 승인은 `withdrawn`, `seq + 1` 의 새 승인이 `pending`, 의도는 닫히고 걸린 몫은 0.
    남은 몫이 0 이던 승인(상한 낮추기가 덜었다)도 같다 - `release` 줄이 되돌림의 내구 표지라 훑기가 진행 중인 롤백을 알아본다."""
    task, aid, since = await _cut_rollback(hub, api, monkeypatch, cut_after, shrink_to_zero=shrink_to_zero)
    assert ledger.status(aid, since=since)["state"] == "released"                                         # ⓐ 는 끝났다 - 남은 몫이 0 이었어도 표지가 적혔다
    assert tasks.read_task(task["id"])["start_intent"]["approval_id"] == aid and hub.started == []         # ⓓ 는 아직이다 - 의도가 열려 있다
    stats = task_cost.sweep()                                                                              # 재시작 - 훑기가 롤백을 마저 한다
    assert stats["rolled_back"] == 1
    old = gate.read_approval(aid)
    stored = tasks.read_task(task["id"])
    fresh = gate.read_approval(stored["cost"]["approval_id"])
    assert old["state"] == "withdrawn" and old["reason"] in ("start_refused", "shrunk")
    assert fresh["approval_id"] != aid and fresh["seq"] == 1 and fresh["state"] == "pending" and fresh["replaces"] == aid
    assert "start_intent" not in stored and stored["status"] == "requested" and stored["cost"]["state"] == "needs_cost_approval"
    assert ledger.today_summary()["reserved_usd_milli"] == 0 and hub.started == []
    assert task_cost.sweep()["rolled_back"] == 0                                                           # 다시 훑어도 아무것도 더하지 않는다
    assert [d["state"] for d in sorted(approvals("all"), key=lambda d: d["seq"])] == ["withdrawn", "pending"]       # 새 승인이 둘이 되지 않았다
    assert (await approve(api, aid)).status_code == 409                                                    # 옛 승인을 다시 누르면 409
    if shrink_to_zero:
        ledger.set_policy({"daily_cap_usd": 5.0})                                                          # 상한을 되돌린다
    ok = await approve(api, fresh["approval_id"], approved_usd=1.0)
    assert ok.status_code == 200 and len(hub.started) == 1
    assert ledger.status(fresh["approval_id"])["R"] == 1000 and len(reserve_lines(hub.root)) == 2           # 옛 예약(풀림) 하나 + 새 예약 하나가 살아 있다


async def test_a_rollback_that_was_never_cut_leaves_nothing_for_the_sweep(hub, api, monkeypatch):
    task, aid = await waiting(api)

    async def refuse(self, task_id, *a, **k):
        raise tasks.StartRefused(409, "refused before the start")

    monkeypatch.setattr(tasks.TaskService, "_approve_locked", refuse)
    assert (await approve(api, aid, approved_usd=1.0)).status_code == 409
    assert task_cost.sweep() == {"closed": 0, "rolled_back": 0, "expired": 0, "settled": 0}
    stored = tasks.read_task(task["id"])
    assert "start_intent" not in stored and gate.read_approval(stored["cost"]["approval_id"])["state"] == "pending"


# ═══ 보고에서의 위임 ════════════════════════════════════════════════════════
REPORT_CONN = "grok-ops"
REPORT_AGENT = "grokbot-ops"


def personal_reporter(*agents):
    """Personal 연결 + 그 보고하는 에이전트 - 사람이 보고에서 위임할 때의 범위(허용 목록)는 연결이 정한다."""
    tasks.put_connection(REPORT_CONN, {"kind": "personal", "service": "grok-bot",
                                       "allow": {"agents": list(agents or ("paid-agent", "codex")), "teams": [], "workspace_roots": [], "max_permission": "edits"}})
    return reports.put_agent(REPORT_AGENT, {"name": "Grok Bot (ops)", "service": "grok-bot", "connection": REPORT_CONN, "duties": [
        {"id": "daily-leads", "title": "Daily leads", "instructions": "Find five new leads and report them.", "cadence": "P1D", "expected_at": "09:00"}]},
        now=reports.utc_now())


async def submit_report(api):
    reply = await api.post("/api/inbox/reports", json={"connection": REPORT_CONN, "report_key": "2026-10-20:daily-leads", "duty": "daily-leads",
                                                       "title": "Five new leads", "body": "Found five leads."})
    assert reply.status_code == 200, reply.text
    return reply.json()["report"]


async def test_a_report_delegation_to_a_paid_target_waits_for_the_cost_approval_and_a_replay_does_not_start_it(hub, api):
    """보고에서의 위임은 `{task, report}` 모양 그대로 비용 대기 Task 를 돌려준다 - 사람의 누름은 실행의 승인이지 비용의 승인이 아니다. 같은 누름은 같은 Task · 같은 승인이고 일반 Task 승인 경로는 시작하지 못한다."""
    personal_reporter()
    report = await submit_report(api)
    path = f"/api/inbox/reports/{report['id']}/delegate"
    press = {"agent_id": "paid-agent", "task": "Call the leads", "permission": "plan"}
    first = await api.post(path, json=press)
    assert first.status_code == 200, first.text
    task, updated = first.json()["task"], first.json()["report"]
    assert task["status"] == "requested" and task["source"] == {"kind": "report", "report_id": report["id"]}
    assert task["cost"]["state"] == "needs_cost_approval" and task["runs"] == [] and hub.started == []
    assert [a["task_id"] for a in updated["actions"]] == [task["id"]]                                  # 보고에는 위임이 적혔다
    aid = task["cost"]["approval_id"]
    assert gate.read_approval(aid)["state"] == "pending" and gate.read_approval(aid)["task_id"] == task["id"] and reserve_lines(hub.root) == []
    again = await api.post(path, json=press)                                                           # 같은 누름 - 같은 Task · 같은 승인, 시작하지 않는다
    assert again.status_code == 200 and again.json()["task"]["id"] == task["id"] and again.json()["task"]["cost"]["approval_id"] == aid
    assert hub.started == [] and len(task_files(hub.root)) == 1 and len(approvals()) == 1 and len(again.json()["report"]["actions"]) == 1
    plain = await api.post(f"/api/tasks/{task['id']}/approve", json={})                                # 일반 Task 승인으로는 시작하지 못한다
    assert plain.status_code == 409 and "cost approval" in plain.json()["detail"] and hub.started == []
    ok = await approve(api, aid, approved_usd=1.0)
    assert ok.status_code == 200 and ok.json()["status"] == "running" and len(hub.started) == 1
    assert hub.started[0]["origin"]["task_id"] == task["id"]
    assert (await approve(api, aid, approved_usd=1.0)).status_code == 409                              # 두 번째 누름은 거절


async def test_a_report_delegation_whose_cap_cannot_be_proved_is_a_422_and_leaves_no_task_or_action(hub, api):
    """상한을 못 구한 종량 대상은 승인으로도 열리지 않는다 - 422 와 닫힌 사유, Task · 승인 · 보고의 위임 기록이 하나도 남지 않는다."""
    personal_reporter()
    report = await submit_report(api)
    install(hub.root, evidence=[])                                                                     # 상한 증거 표가 비었다(출하 상태)
    reply = await api.post(f"/api/inbox/reports/{report['id']}/delegate", json={"agent_id": "paid-agent", "task": "Call the leads", "permission": "plan"})
    assert reply.status_code == 422 and reply.json()["code"] == "cost_bound_unavailable"
    assert task_files(hub.root) == [] and approvals("all") == [] and hub.started == []
    assert (await api.get(f"/api/inbox/reports/{report['id']}")).json()["actions"] == []


@needs_seed_roster
async def test_a_report_delegation_to_an_unknown_billing_cli_agent_is_refused_the_same_way(hub, api):
    personal_reporter()
    report = await submit_report(api)
    reply = await api.post(f"/api/inbox/reports/{report['id']}/delegate", json={"agent_id": "codex", "task": "Call the leads", "permission": "plan"})
    assert reply.status_code == 422 and reply.json()["code"] == "cost_bound_unavailable" and reply.json()["reason"] == "transport"
    assert task_files(hub.root) == [] and approvals("all") == [] and hub.started == []


# ═══ 알림 · 감사 ════════════════════════════════════════════════════════════
async def test_the_audit_log_names_the_request_and_the_approval_without_the_task_text(hub, api):
    from backend import audit

    task, aid = await waiting(api)
    await approve(api, aid, approved_usd=1.0)
    audit.flush()
    rows = audit.read(data_root=hub.root, limit=500)
    kinds = [r["kind"] for r in rows]
    assert "spend_approval_requested" in kinds and "spend_approved" in kinds
    approved = next(r for r in rows if r["kind"] == "spend_approved")
    detail = json.loads(approved["detail"])                                                             # 감사의 detail 은 JSON 글이다
    assert detail["approval_id"] == aid and detail["approved_usd_milli"] == 1000
    assert "Check the leads" not in json.dumps(rows)                                                   # 지시 본문은 감사에 실리지 않는다


async def test_a_follow_up_on_a_paid_target_waits_for_its_own_cost_approval(hub, api):
    task, aid = await waiting(api)
    await approve(api, aid, approved_usd=1.0)
    run_id = hub.started[0]["run_id"]
    folder = hub.root / "runs" / "2026-10-20" / f"run_{run_id}"
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({"run_id": run_id, "status": "completed", "final_output": "done", "call_executions": []}), encoding="utf-8")
    await api.get(f"/api/tasks/{task['id']}")                                                          # 끝난 것을 적는다
    follow = await api.post(f"/api/tasks/{task['id']}/follow-up", json={"connection": CONN, "request_id": "f-1", "message": "And then?"})
    assert follow.status_code == 202 and follow.json()["status"] == "needs_cost_approval" and len(hub.started) == 1
    assert follow.json()["task"]["parent_task"] == task["id"] and follow.json()["approval_id"] != aid


async def test_a_handoff_to_another_paid_target_waits_for_its_own_cost_approval_and_closes_the_old_one(hub, api):
    """담당 인계(D609)도 같은 비용 문을 지난다 - 새 담당의 자식은 자기 비용 승인을 기다리고(202), 기다리던 원 Task 의 비용 승인은 철회로 닫힌다. 아무것도 시작하지 않는다."""
    task, aid = await waiting(api)
    res = await api.post(f"/api/task-board/{task['id']}/assignee", json={"assignee": {"kind": "agent", "id": "paid-two"}})
    assert res.status_code == 202, res.text
    out = res.json()
    assert out["status"] == "needs_cost_approval" and out["approval_id"] != aid and out["task_id"] == out["task"]["id"]
    assert out["task"]["parent_task"] == task["id"] and out["task"]["assignee"]["agent_id"] == "paid-two"
    assert out["from"]["id"] == task["id"] and out["from"]["status"] == "withdrawn"
    assert gate.read_approval(aid)["state"] == "withdrawn" and [d["task_id"] for d in approvals()] == [out["task"]["id"]]
    assert hub.started == [] and ledger.today_summary()["reserved_usd_milli"] == 0


# ═══ 닫힘 · 기한과 첫 예약의 경합 (PR #158 리뷰 3회차 P0 와 같은 부류) ══════════════════════════
async def test_a_press_whose_approval_was_closed_just_before_its_reservation_reserves_nothing_and_starts_nothing(hub, api, monkeypatch):
    """누름이 승인을 읽은 뒤 · 예약 앞에서 닫는 쪽이 `release` 를 먼저 적었다(예약이 없어 표지만 남는다) - 첫 예약은 거절되고 시작은 없다. 닫힌 승인에 예산이 걸리면 안 된다."""
    task, aid = await waiting(api)
    real = ledger.approve_reserve

    def closed_first(approval_id, *args, **kw):
        ledger.release_approval(approval_id, since=gate.since_day(gate.read_approval(approval_id)) or None)           # 닫는 쪽이 먼저 이겼다
        return real(approval_id, *args, **kw)

    monkeypatch.setattr(ledger, "approve_reserve", closed_first)
    reply = await approve(api, aid, approved_usd=1.0)
    assert reply.status_code == 409 and hub.started == []
    assert reserve_lines(hub.root) == [] and ledger.today_summary()["reserved_usd_milli"] == 0
    assert "start_intent" not in tasks.read_task(task["id"])                                              # 의도도 닫혔다 - 끊긴 커밋으로 남지 않는다


async def test_a_press_whose_approval_expires_while_it_waits_for_the_ledger_reserves_nothing_and_starts_nothing(hub, api, monkeypatch):
    """기한 확인과 첫 예약은 잠금이 다르다 - 장부 잠금을 얻고 보니 24 시간 기한이 지났으면 예약하지 않는다(승인은 `expired` · Task 는 철회)."""
    task, aid = await waiting(api)
    real = ledger.approve_reserve

    def late(approval_id, *args, **kw):
        hub.clock.advance(hours=25)                                                                         # 기한 확인 뒤 · 장부 잠금 앞에서 기한이 지났다
        return real(approval_id, *args, **kw)

    monkeypatch.setattr(ledger, "approve_reserve", late)
    reply = await approve(api, aid, approved_usd=1.0)
    assert reply.status_code == 409 and hub.started == []
    assert reserve_lines(hub.root) == [] and ledger.today_summary()["reserved_usd_milli"] == 0
    stored = tasks.read_task(task["id"])
    assert gate.read_approval(aid)["state"] == "expired" and stored["status"] == "withdrawn" and "start_intent" not in stored
