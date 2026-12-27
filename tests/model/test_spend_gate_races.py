"""승인의 상태 · 기한 · 예산을 잠금 밖에서 확인하고 잠금 안에서 커밋하던 틈의 회귀 시험 (PR #158 리뷰 3회차 P0 둘과 같은 부류의 훑기, Nebula N1 design §6.4 · §6.5, 모두 밀폐 · 고정 시계).

두 잠금이 따로 있다 - 승인 파일의 읽고-고치고-쓰기를 지키는 잠금과 돈을 지키는 장부 잠금. 확인은 한쪽에서, 커밋은 다른 쪽에서 하면 그 사이에 기한이 지나거나 승인이 닫혀도 커밋이 이긴다.
이 파일은 그 사이를 **배리어와 주입 시계로 정확히 끼워 넣는다**(`sleep` 으로 운에 맡기지 않는다): 시계는 `spend_ledger.clock`, 잠금 대기는 잠금을 얻은 직후 시계를 옮기는 대역,
"닫는 쪽이 release 와 파일 닫기 사이에 멈춘다" 는 `threading.Event` 두 개다. 모든 시험은 마지막에 **돈이 나갔는가**(MockTransport 의 전송 횟수)로 판정한다.

4회차 P1 은 같은 부류의 마지막 틈이다 - 대화 범위 `approve_simple` 이 장부 예약(첫 예약만 남는 멱등한 줄)과 승인 파일 커밋을 따로 잠가서, 서로 다른 금액으로 동시에 누른 두 요청 가운데 진 쪽의
금액이 장부에 남고 이긴 쪽의 금액이 파일에 적혔다. 맨 아래 절이 그 틈을 두 순서(큰 금액이 먼저 예약 · 작은 금액이 먼저 예약)와 세 범위(`chat_session` · `nebula_session` · `node_chat`)로 재현한다.
"""
from __future__ import annotations

import asyncio
import json
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import filelock
from backend import spend_gate as gate
from backend import spend_guard as sg
from backend import spend_ledger as ledger
from backend import storage
from backend.executor.adapters.openai_compat import OpenAICompatAdapter
from backend.run_manager import RunRefused
from backend.single import solo_structure
from _spend_helpers import PAID_ID, PAID_MODEL, ZONE, Clock, Wire, chat_ok, evidence_row, install, make_approval, paid_entry
from _surface_helpers import isolate_storage

pytestmark = pytest.mark.spend_gate  # 비용 문을 재는 파일 - 시험의 기본은 문이 잠들어 있다(tests/conftest.py `_hermetic_spend_gate`)

ENTRY = paid_entry(max_tokens=300)
UNDECLARED = lambda entry: OpenAICompatAdapter(entry)          # noqa: E731 - 돈이 나간다고 밝히지 않은 공장 (면제되지 않는다)
BODY = {"model": PAID_MODEL, "max_tokens": 100, "messages": [{"role": "user", "content": "hi"}]}
WS = Path(".")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """합성 단가의 종량 모델 하나 · 상한 증거 행 · 09:00 에 멈춘 시계 · 승인 기한 1 시간(10:00)."""
    isolate_storage(tmp_path, monkeypatch, set_root=True)
    install(tmp_path, entries=[ENTRY], evidence=[evidence_row(ENTRY)])
    monkeypatch.setenv("PAID_TEST_API_KEY", "sk-test-not-a-real-key")
    clock = Clock(2026, 10, 20, 9, 0, 0)
    monkeypatch.setattr(ledger, "clock", clock)
    ledger.set_policy({"daily_cap_usd": 5.0, "approval_ttl_hours": 1})
    return SimpleNamespace(root=tmp_path, clock=clock, wire=Wire(chat_ok("ok", prompt=10, completion=5)), models=storage.list_models())


# ── 도우미 ──────────────────────────────────────────────────────────────
def paid_struct():
    return solo_structure(PAID_ID)


def door(world, phase="check", **kw):
    kw.setdefault("models", world.models)
    return gate.admit(structure=paid_struct(), query="q", mode="manual", adapter_factory=UNDECLARED, phase=phase, **kw)


def pressed(world, milli=50):
    """승인 대기를 만들고 사람이 누른다(run 범위는 예산을 시작 때 건다) - 승인 id."""
    with pytest.raises(RunRefused) as raised:
        door(world)
    aid = raised.value.payload["approval_id"]
    gate.approve_simple(aid, approved_milli=milli, session="s1")
    return aid


def try_start(world, admitted, run_id):
    """확인을 마친 시작을 이어 부른다 - (비용 문맥 또는 None, 거절 또는 None)."""
    try:
        return door(world, "start", admitted=admitted, run_id=run_id), None
    except RunRefused as exc:
        return None, exc


def paid_calls(world, spend) -> int:
    """시작이 돌려준 비용 문맥으로 유료 요청을 한 번 보내 본다 - 러너가 하는 것과 같은 판정(`judge`)과 훅을 지난다. 문맥이 없으면(시작이 거절됐다) 0, 아니면 지금까지의 전송 횟수."""
    if spend is None:
        return 0
    node = paid_struct()["graph"]["nodes"][0]
    verdict = spend.judge(ENTRY, spend.pair_of(node, ENTRY))
    if not verdict["ok"]:
        return 0
    adapter = OpenAICompatAdapter(ENTRY, transport=world.wire.transport)
    asyncio.run(adapter.call("hi", {"id": "n", "model": {"id": PAID_ID}, "_spend_guard": verdict["guard"]}, WS, timeout=10))
    return world.wire.sent


def guard_for(doc):
    pair = gate.make_pair(agent_id="paid-agent", harness=ENTRY["id"], model=gate.effective_model(ENTRY), effort="")
    return sg.Guard(doc["approval_id"], pair, ENTRY, since=gate.since_day(doc) or None)


def day_lines(kind=None):
    path = ledger.day_path(ledger.day_of(ledger.now()))
    rows = [json.loads(raw) for raw in path.read_text(encoding="utf-8").splitlines() if raw.strip()] if path.exists() else []
    return [r for r in rows if kind is None or r["kind"] == kind]


def ledger_state(aid):
    return ledger.status(aid, since=gate.since_day(gate.read_approval(aid)) or None)["state"]


def in_thread(fn):
    """`fn` 을 스레드에서 돌리고 (스레드, 결과 상자)를 돌려준다 - 예외도 상자에 담아 메인 스레드가 본다."""
    box: dict = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - 시험이 판정한다
            box["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, box


# ═══ P0 (a) - 확인 뒤에 기한이 지난 run 승인은 소비되지 않는다 ══════════════════════════════
def test_a_run_approval_that_lapsed_between_the_check_and_the_start_is_not_consumed(world):
    """리뷰의 재현 - 09:59:59 에 확인을 통과한 승인(기한 10:00:00)이 시작 때(10:00:01)는 지났다. 작업 공간 확인 · 예약 · 브랜치 준비가 그 사이에 든다."""
    aid = pressed(world)
    world.clock.set(2026, 10, 20, 9, 59, 59)
    admitted = door(world)                                                         # 기한 1 초 전의 확인은 통과한다
    assert isinstance(admitted, gate.Admission) and admitted.approval["approval_id"] == aid
    world.clock.set(2026, 10, 20, 10, 0, 1)
    spend, refused = try_start(world, admitted, "late-run")
    assert paid_calls(world, spend) == 0                                           # 돈이 나가지 않았다
    assert refused is not None and refused.code == gate.NEEDS_COST_APPROVAL and refused.payload["reason"] == "expired"
    doc = gate.read_approval(aid)
    assert not doc["run_id"] and not doc["consumed_at"] and doc["state"] == "expired"
    assert day_lines("reserve") == [] and ledger.today_summary()["reserved_usd_milli"] == 0


def test_a_run_approval_whose_deadline_passes_while_the_start_waits_for_the_approval_lock_is_not_consumed(world, monkeypatch):
    """소비하는 자리의 시각은 **승인 파일 잠금을 얻은 뒤**의 시각이다 - 잠금을 기다리는 사이에 지난 기한은 놓치지 않는다."""
    aid = pressed(world)
    world.clock.set(2026, 10, 20, 9, 59, 59)
    admitted = door(world)
    real_enter, armed = gate._Lock.__enter__, {"on": True}

    def slow_enter(self):
        out = real_enter(self)
        if armed["on"]:
            armed["on"] = False
            world.clock.set(2026, 10, 20, 10, 0, 1)                                # 잠금을 기다리느라 기한(10:00:00)이 지났다
        return out

    monkeypatch.setattr(gate._Lock, "__enter__", slow_enter)
    spend, refused = try_start(world, admitted, "waited-run")
    assert paid_calls(world, spend) == 0
    assert refused is not None and refused.payload["reason"] == "expired"
    assert not gate.read_approval(aid)["run_id"] and day_lines("reserve") == []


def test_a_run_approval_whose_deadline_passes_between_the_consumption_and_the_first_reservation_reserves_nothing(world, monkeypatch):
    """소비(승인 파일 잠금)와 첫 예약(장부 잠금)은 잠금이 둘이다 - 장부 잠금을 기다리는 사이에 기한이 지나도 첫 예약은 같은 시각으로 기한을 잰다."""
    aid = pressed(world)
    world.clock.set(2026, 10, 20, 9, 59, 59)
    admitted = door(world)
    real_locked, armed = ledger.locked, {"on": True}

    @contextmanager
    def late_locked(*args, **kw):
        with real_locked(*args, **kw):
            if armed["on"]:
                armed["on"] = False
                world.clock.set(2026, 10, 20, 10, 0, 1)                            # 장부 잠금을 얻고 보니 기한이 지났다
            yield

    monkeypatch.setattr(ledger, "locked", late_locked)
    spend, refused = try_start(world, admitted, "ledger-wait-run")
    assert paid_calls(world, spend) == 0
    assert refused is not None and refused.payload["reason"] == "expired"
    doc = gate.read_approval(aid)
    assert not doc["run_id"] and doc["state"] == "expired" and day_lines("reserve") == []


def test_a_run_approval_marked_consumed_at_or_after_its_expiry_funds_no_request_but_a_run_started_in_time_keeps_going(world):
    """요청 층은 소비 시각이 기한을 넘긴 run 승인으로는 예약하지 않는다(소비 자리가 놓친 승인의 마지막 방어). 기한 안에 소비된 run 은 기한이 지나도 계속 돈다(기존 예외)."""
    late = make_approval(scope="run", entry=ENTRY, approved_milli=500, key="late")             # 09:00 에 만든 승인 - 기한은 10:00:00
    in_time = make_approval(scope="run", entry=ENTRY, approved_milli=500, key="in-time")
    legacy = make_approval(scope="run", entry=ENTRY, approved_milli=500, key="legacy")
    at = lambda *when: gate._stamp(datetime(*when, tzinfo=ZONE))                                 # noqa: E731
    gate.patch_approval(late["approval_id"], run_id="late-run", consumed_at=at(2026, 10, 20, 10, 0, 1))        # 기한 뒤에 소비됐다고 적힌 승인
    gate.patch_approval(in_time["approval_id"], run_id="ok-run", consumed_at=at(2026, 10, 20, 9, 30, 0))        # 기한 안에 시작한 run
    gate.patch_approval(legacy["approval_id"], run_id="old-run")                                # 소비 시각을 적지 않은 옛 기록 - 끊지 않는다
    world.clock.set(2026, 10, 20, 12, 0, 0)                                                     # 셋 모두 기한(10:00:00)이 한참 지났다
    refused = guard_for(late).reserve(BODY)
    assert isinstance(refused, sg.Denied) and refused.code == "approval_expired" and day_lines("request.reserve") == []
    assert gate.read_approval(late["approval_id"])["state"] == "expired"                        # 닫고 남은 몫을 풀었다
    assert isinstance(guard_for(in_time).reserve(BODY), sg.Reservation)
    assert isinstance(guard_for(legacy).reserve(BODY), sg.Reservation)


# ═══ P0 (b) - 철회가 첫 예산 예약과 겹쳐도 닫힌 승인으로는 돈이 나가지 않는다 ═══════════════════
def test_a_withdrawal_between_its_release_and_its_file_close_cannot_be_undone_by_the_first_reservation(world, monkeypatch):
    """리뷰의 재현 - run 범위는 승인을 눌러도 예산을 걸지 않고 시작 때 처음 건다. 철회가 `release` 를 마치고(예약이 없어 표지도 안 남았다) 승인 파일을 닫기 전에 시작이 소비 · 예약하면
    철회가 끝난 뒤에도 예산이 살아 있었다."""
    aid = pressed(world)
    admitted = door(world)
    real_release, released, go = ledger.release_approval, threading.Event(), threading.Event()

    def release_then_wait(*args, **kw):
        out = real_release(*args, **kw)
        released.set()
        assert go.wait(10)
        return out

    monkeypatch.setattr(ledger, "release_approval", release_then_wait)
    thread, box = in_thread(lambda: gate.reject_simple(aid))                       # 사람의 철회
    assert released.wait(10)                                                        # 철회는 release 를 마쳤고 아직 승인 파일을 닫지 않았다
    spend, refused = try_start(world, admitted, "race-run")                         # 그 사이에 시작이 승인을 소비하려 한다
    go.set()
    thread.join(10)
    assert not thread.is_alive() and "error" not in box
    assert paid_calls(world, spend) == 0                                            # 철회가 끝난 뒤 유료 요청이 나가면 안 된다
    assert gate.read_approval(aid)["state"] == "withdrawn"
    assert ledger_state(aid) != "live" and ledger.today_summary()["reserved_usd_milli"] == 0
    assert refused is not None and refused.code == gate.NEEDS_COST_APPROVAL and refused.payload["reason"] == "closed"
    assert not gate.read_approval(aid)["run_id"]                                    # 거절된 소비는 되돌려졌다


def test_a_start_that_meets_an_already_withdrawn_approval_says_it_is_closed_not_used(world):
    aid = pressed(world)
    admitted = door(world)
    gate.reject_simple(aid)                                                         # 확인 뒤 · 시작 앞에서 철회됐다
    spend, refused = try_start(world, admitted, "after-withdrawal")
    assert spend is None and refused is not None and refused.payload["reason"] == "closed" and refused.status == 409
    assert day_lines("reserve") == [] and not gate.read_approval(aid)["run_id"]


def test_a_rejection_between_the_approval_check_and_the_reservation_keeps_a_conversation_budget_free(world, monkeypatch):
    """같은 부류 - 대화 범위는 승인을 누를 때 예산을 통째로 건다. 누름이 상태를 읽은 뒤 거절이 끼어들면 `denied` 승인에 살아 있는 예약이 남아 요청이 나갔다.

    누름은 상태 확인 · 금액 정하기 · 장부 예약 · 파일 쓰기를 승인 파일 잠금 하나로 묶어 쥔다(4회차 P1). 그래서 끼어든 거절의 **파일 닫기**는 누름이 구역을 나올 때까지 기다리고, 장부의 닫힘 표지(`release`)만
    그 사이에 적힌다 - 표지는 파일을 닫기 전에, 승인 파일 잠금 없이 적는 순서이기 때문이다. 이 시험은 그 표지가 누름의 예약보다 먼저 이기는 순서를 정확히 만든다."""
    doc = make_approval(scope="chat_session", state="pending", entry=ENTRY, key="c1")
    aid = doc["approval_id"]
    real_summary, real_release, mark = ledger.today_summary, ledger.release_approval, threading.local()
    at_check, marker_written, go = threading.Event(), threading.Event(), threading.Event()

    def summary_then_wait():
        out = real_summary()
        if getattr(mark, "pressing", False) and not at_check.is_set():
            at_check.set()
            assert go.wait(10)                                                      # 누름은 상태를 읽고 기한도 쟀다 - 이제 예약하려는 참이다
        return out

    def release_then_signal(*args, **kw):
        out = real_release(*args, **kw)
        marker_written.set()                                                         # 닫힘 표지가 장부에 적혔다
        return out

    def press():
        mark.pressing = True                                                        # 이 스레드만 멈춘다
        return gate.approve_simple(aid, approved_milli=500, session="s1")

    monkeypatch.setattr(ledger, "today_summary", summary_then_wait)
    monkeypatch.setattr(ledger, "release_approval", release_then_signal)
    pressing, box = in_thread(press)
    assert at_check.wait(10)
    rejecting, rejection = in_thread(lambda: gate.reject_simple(aid))                # 파일 닫기는 누름의 구역이 끝나길 기다린다
    assert marker_written.wait(10)                                                  # 그 사이에 닫힘 표지는 먼저 적혔다
    go.set()
    pressing.join(10)
    rejecting.join(10)
    assert not pressing.is_alive() and not rejecting.is_alive()
    sent = guard_for(gate.read_approval(aid)).reserve(BODY)
    assert isinstance(sent, sg.Denied)                                              # 거절된 승인으로 요청이 나가면 안 된다
    assert gate.read_approval(aid)["state"] == "denied" and ledger.today_summary()["reserved_usd_milli"] == 0
    assert isinstance(box.get("error"), gate.SpendError) and box["error"].code == "not_waiting"      # 누른 쪽은 성공 응답이 아니라 409 를 받는다
    assert rejection.get("value", {}).get("state") == "denied"


def test_a_conversation_approval_that_expires_between_the_check_and_the_commit_is_not_approved(world, monkeypatch):
    doc = make_approval(scope="chat_session", state="pending", entry=ENTRY, key="c2")
    aid = doc["approval_id"]
    real_summary, armed = ledger.today_summary, {"on": True}

    def summary_then_expire():
        out = real_summary()
        if armed["on"]:
            armed["on"] = False
            world.clock.set(2026, 10, 20, 10, 0, 1)                                 # 기한 확인 뒤 · 예약 앞에서 기한(10:00:00)이 지났다
        return out

    monkeypatch.setattr(ledger, "today_summary", summary_then_expire)
    with pytest.raises(gate.SpendError) as raised:
        gate.approve_simple(aid, approved_milli=500, session="s1")
    assert raised.value.code == "expired" and raised.value.status == 409
    assert gate.read_approval(aid)["state"] == "expired" and ledger.today_summary()["reserved_usd_milli"] == 0
    assert isinstance(guard_for(gate.read_approval(aid)).reserve(BODY), sg.Denied)


# ═══ 같은 부류의 훑기 - 읽지 못한 승인은 기한 검사를 건너뛰는 근거가 아니다 ═══════════════════════
def test_a_guard_that_cannot_read_its_approval_file_does_not_skip_the_deadline_check(world, monkeypatch):
    """`Guard._deadline` 은 장부 잠금 밖에서 승인 파일을 읽는다. 읽지 못하면(교체되는 순간의 읽기 실패 · 파일이 없다) 기한을 모른다 - 모른다고 기한이 없는 것으로 읽으면 기한이 지난 대화 승인이
    장부에 살아 있는 동안 계속 요청을 낸다. 모르면 보내지 않는다."""
    doc = make_approval(scope="chat_session", entry=ENTRY, approved_milli=500, key="unreadable")
    guard = guard_for(doc)
    world.clock.set(2026, 10, 20, 11, 0, 0)                                         # 기한(10:00:00)이 지났다 - 파일을 읽었다면 거절될 요청이다
    monkeypatch.setattr(gate, "read_approval", lambda approval_id: None)            # 승인 파일을 읽지 못한다
    denied = guard.reserve(BODY)
    assert isinstance(denied, sg.Denied) and denied.code == "approval_not_live" and day_lines("request.reserve") == []


def test_one_failed_read_of_the_approval_file_is_retried_once_before_the_request_is_refused(world, monkeypatch):
    doc = make_approval(scope="chat_session", entry=ENTRY, approved_milli=500, key="flaky")
    guard = guard_for(doc)
    real, calls = gate.read_approval, {"n": 0}

    def flaky(approval_id):
        calls["n"] += 1
        return None if calls["n"] == 1 else real(approval_id)                       # 파일이 교체되는 순간의 한 번뿐인 실패

    monkeypatch.setattr(gate, "read_approval", flaky)
    assert isinstance(guard.reserve(BODY), sg.Reservation) and calls["n"] == 2


# ═══ 같은 부류의 훑기 - 다른 run 이 쓰는 승인은 새 시작의 낡은 판정으로 닫히지 않는다 ═══════════════════
def test_a_second_start_that_sees_a_grown_estimate_does_not_close_the_approval_a_running_run_is_using(world):
    """`_check` 는 승인을 읽고 판정한 뒤 닫는다 - 읽은 승인이 다른 run 에 소비된 것이라면 닫으면 도는 run 의 남은 몫이 풀려 그 run 이 끊긴다(돈은 더 나가지 않지만 run 이 끊긴다)."""
    aid = pressed(world)
    spend, refused = try_start(world, door(world), "run-a")
    assert refused is None and gate.read_approval(aid)["run_id"] == "run-a"
    install(world.root, entries=[paid_entry(price=(4.0, 16.0), max_tokens=300)], evidence=[evidence_row(ENTRY)])     # 단가가 올라 견적이 승인 기준의 1.2 배를 넘는다
    with pytest.raises(RunRefused) as raised:
        door(world, models=storage.list_models())                                   # 같은 계획의 둘째 시작
    assert gate.read_approval(aid)["state"] == "approved" and ledger_state(aid) == "live"        # 도는 run 의 승인은 그대로다
    assert paid_calls(world, spend) == 1                                            # run-a 는 자기 몫으로 계속 보낸다
    assert raised.value.code == gate.NEEDS_COST_APPROVAL and raised.value.status == 409 and raised.value.payload["reason"] == "consumed"


# ═══ 소비와 첫 예약은 하나의 트랜잭션이다 ═══════════════════════════════════════════════════
def test_a_ledger_failure_during_the_first_reservation_gives_the_consumption_back(world, monkeypatch):
    """소비(승인 파일)와 첫 예약(장부)은 잠금이 둘이다 - 둘째 단계가 예외로 끝나면(장부 쓰기 실패 · 잠금 시간 초과) 승인이 소비된 채 예약 없이 남아 그 계획은 다시 시작할 수 없다."""
    aid = pressed(world)
    admitted = door(world)
    real = ledger.approve_reserve
    monkeypatch.setattr(ledger, "approve_reserve", lambda *a, **k: (_ for _ in ()).throw(TimeoutError("ledger lock busy")))
    with pytest.raises(TimeoutError):
        door(world, "start", admitted=admitted, run_id="cut-run")
    doc = gate.read_approval(aid)
    assert doc["state"] == "approved" and not doc["run_id"] and not doc["consumed_at"] and day_lines("reserve") == []        # 소비를 되돌렸다
    monkeypatch.setattr(ledger, "approve_reserve", real)
    spend, refused = try_start(world, admitted, "retry-run")                        # 같은 승인으로 다시 시작할 수 있다
    assert refused is None and gate.read_approval(aid)["run_id"] == "retry-run" and paid_calls(world, spend) == 1


def test_a_start_that_consumes_the_approval_between_anothers_decision_and_its_replacement_keeps_it(world, monkeypatch):
    """위 시험은 이미 소비된 승인을 읽은 경우다. 이쪽은 `_check` 가 **소비되기 전**의 승인을 읽고 교체하려는 사이에 다른 시작이 그것을 소비 · 예약하는 경우 - 닫기는 소비와 같은 승인 파일 잠금 안에서
    아직 소비되지 않았을 때만 하므로 도는 run 의 승인은 닫히지 않는다."""
    aid = pressed(world)
    admitted_a = door(world)                                                        # 단가가 오르기 전에 확인을 마친 시작 A
    install(world.root, entries=[paid_entry(price=(4.0, 16.0), max_tokens=300)], evidence=[evidence_row(ENTRY)])      # 견적이 승인 기준의 1.2 배를 넘는다
    real_decide, ran = gate.decide, {}

    def decide_then_let_a_start(**kw):
        out = real_decide(**kw)
        if out["action"] == gate.ESTIMATE_GREW and "a" not in ran:                   # B 가 '교체한다' 고 판정한 직후 · 닫기 직전에 A 가 소비 · 예약한다
            ran["a"] = try_start(world, admitted_a, "run-a")
        return out

    monkeypatch.setattr(gate, "decide", decide_then_let_a_start)
    with pytest.raises(RunRefused) as raised:
        door(world, models=storage.list_models())                                   # 시작 B
    spend_a, refused_a = ran["a"]
    assert refused_a is None and gate.read_approval(aid)["run_id"] == "run-a"
    assert gate.read_approval(aid)["state"] == "approved" and ledger_state(aid) == "live"        # B 의 교체가 A 의 승인을 닫지 않았다
    assert paid_calls(world, spend_a) == 1                                          # A 는 자기 몫으로 계속 보낸다
    assert raised.value.code == gate.NEEDS_COST_APPROVAL and raised.value.payload["reason"] == "consumed"


def test_close_unused_closes_only_what_no_run_has_consumed(world):
    """`close_unused` 의 계약 - 닫았으면 True(장부 표지가 파일보다 먼저), 이미 소비됐으면 False(건드리지 않는다), 없거나 이미 끝났으면 None."""
    waiting = make_approval(scope="run", state="pending", entry=ENTRY, key="waiting")
    assert gate.close_unused(waiting["approval_id"], state="withdrawn", reason="plan_changed") is True
    closed = gate.read_approval(waiting["approval_id"])
    assert closed["state"] == "withdrawn" and closed["reason"] == "plan_changed" and closed["decided_at"]
    assert ledger_state(waiting["approval_id"]) == "released"                         # 예약이 없어도 닫힘 표지가 남았다 - 뒤늦은 첫 예약은 거절된다
    assert ledger.approve_reserve(waiting["approval_id"], 100)["code"] == "approval_closed"
    unused = make_approval(scope="run", entry=ENTRY, approved_milli=400, key="unused")
    assert gate.close_unused(unused["approval_id"], state="expired", reason="expired") is True
    assert gate.read_approval(unused["approval_id"])["state"] == "expired" and ledger.today_summary()["reserved_usd_milli"] == 0         # 건 몫도 풀렸다
    used = make_approval(scope="run", entry=ENTRY, approved_milli=400, key="used")
    gate.patch_approval(used["approval_id"], run_id="running")
    assert gate.close_unused(used["approval_id"]) is False
    assert gate.read_approval(used["approval_id"])["state"] == "approved" and ledger_state(used["approval_id"]) == "live"
    assert gate.close_unused(waiting["approval_id"]) is None and gate.close_unused("spa_missing") is None


# ═══ 4회차 P1 - 같은 대기 승인을 서로 다른 금액으로 동시에 누른다 ════════════════════════════════
SESSION_SCOPES = ("chat_session", "nebula_session", "node_chat")      # 예산을 승인 때 통째로 걸고 같은 분기(`approve_simple` 의 `SESSION_SCOPES`)를 지나는 세 범위
BIG_BODY = {"model": PAID_MODEL, "max_tokens": 12500, "messages": [{"role": "user", "content": "hi"}]}   # 예약 약 51 밀리달러 - 승인한 최대가 10 이면 나가면 안 되고 1000 이면 나가도 된다


def approvals_lock_is_busy() -> bool:
    """승인 파일 잠금을 비차단으로 한 번 잡아 본다 - 못 잡으면 누군가(이 시험에서는 멈춰 선 누름)가 쥐고 있다."""
    try:
        with filelock.exclusive(ledger.approvals_dir() / ".lock", timeout=0):
            return False
    except TimeoutError:
        return True


def ledger_reserved(aid):
    """장부가 이 승인에 걸어 둔 남은 몫 `R_a` - 요청 층이 실제로 쓰는 값이다(요청이 없으면 처음 건 금액과 같다)."""
    return ledger.status(aid, since=gate.since_day(gate.read_approval(aid)) or None)["R"]


def race_two_presses(monkeypatch, aid, first_milli, second_milli):
    """같은 대기 승인을 서로 다른 금액으로 누르는 두 스레드 - (첫째의 결과 상자, 둘째의 결과 상자).

    첫째는 **장부 예약을 마친 직후 · 승인 파일을 쓰기 전**에 멈춰 선다(옛 코드에서는 아무 잠금도 쥐지 않은 틈, 고친 코드에서는 승인 파일 잠금 안). 둘째는 그 사이에 시작해서 끝까지 가거나(옛 코드)
    승인 파일 잠금에서 막힌다(고친 코드). 둘째의 어느 쪽이든 이벤트가 알려 준 뒤에야 첫째를 풀어 주므로 `sleep` 도 운도 없다: 막힘은 **잠금을 비차단으로 한 번 시도해 실패한 것**으로 알린다."""
    mark = threading.local()
    parked, go, second_settled = threading.Event(), threading.Event(), threading.Event()
    real_reserve, real_acquire = ledger.approve_reserve, filelock._acquire

    def reserve_then_park(*args, **kw):
        out = real_reserve(*args, **kw)
        if getattr(mark, "first", False):
            parked.set()
            assert go.wait(10)
        return out

    def acquire_or_report_the_wait(handle, timeout=None):
        if getattr(mark, "second", False):
            try:
                return real_acquire(handle, 0)                                        # 비차단으로 한 번
            except TimeoutError:
                second_settled.set()                                                  # 잠금이 쥐어져 있다 - 둘째는 기다려야 한다
        return real_acquire(handle, timeout)

    def first():
        mark.first = True
        return gate.approve_simple(aid, approved_milli=first_milli, session="s1")

    def second():
        mark.second = True
        try:
            return gate.approve_simple(aid, approved_milli=second_milli, session="s2")
        finally:
            second_settled.set()                                                      # 막히지 않고 끝까지 갔다

    monkeypatch.setattr(ledger, "approve_reserve", reserve_then_park)
    monkeypatch.setattr(filelock, "_acquire", acquire_or_report_the_wait)
    one, box_one = in_thread(first)
    assert parked.wait(10)                                                            # 첫째는 예약을 마쳤고 아직 승인 파일을 쓰지 않았다
    two, box_two = in_thread(second)
    assert second_settled.wait(10)                                                    # 둘째는 끝났거나 승인 파일 잠금에서 막혔다
    go.set()
    one.join(10)
    two.join(10)
    assert not one.is_alive() and not two.is_alive()
    return box_one, box_two


@pytest.mark.parametrize("scope", SESSION_SCOPES)
def test_the_ledger_reservation_and_the_file_commit_of_a_conversation_approval_share_one_approval_lock(world, monkeypatch, scope):
    """구조의 성질 - 장부 예약을 마친 지금, 이 구역은 승인 파일 잠금을 쥔 채 파일을 쓰러 간다. 쥐고 있지 않으면 그 틈에 다른 누름이 들어와 파일을 먼저 쓴다(리뷰의 재현)."""
    aid = make_approval(scope=scope, state="pending", entry=ENTRY, key="one-section")["approval_id"]
    real_reserve, seen = ledger.approve_reserve, {}

    def reserve_then_look(*args, **kw):
        out = real_reserve(*args, **kw)
        seen["busy"] = approvals_lock_is_busy()
        return out

    monkeypatch.setattr(ledger, "approve_reserve", reserve_then_look)
    gate.approve_simple(aid, approved_milli=500, session="s1")
    assert seen["busy"] is True, "the approval file lock was free between the ledger reservation and the file write"


@pytest.mark.parametrize("scope", SESSION_SCOPES)
@pytest.mark.parametrize("first,second", [(1000, 10), (10, 1000)], ids=["big-reserves-first", "small-reserves-first"])
def test_two_presses_of_one_pending_approval_with_different_amounts_leave_the_ledger_equal_to_the_winners_maximum(world, monkeypatch, scope, first, second):
    """리뷰의 재현 - 먼저 예약한 쪽(`first`)이 파일 커밋 전에 멈춘 사이 다른 금액의 누름(`second`)이 들어온다. 옛 코드는 둘째의 멱등한 예약이 금액을 대조하지 않고 성공해, 파일은 둘째의 금액을 적고
    장부는 첫째의 금액을 쥔 채 남았다(요청 층은 장부를 쓰므로 승인한 최대를 넘겨 나갔다). 고친 코드는 구역이 하나라서 먼저 든 쪽이 이기고 진 쪽은 409 이며, 장부의 예약은 언제나 이긴 쪽의 금액이다."""
    aid = make_approval(scope=scope, state="pending", entry=ENTRY, key="two-presses")["approval_id"]
    box_first, box_second = race_two_presses(monkeypatch, aid, first, second)
    approved = gate.read_approval(aid)
    amount = approved["approved_usd_milli"]
    assert approved["state"] == "approved"
    assert ledger_reserved(aid) == amount, f"the ledger holds {ledger_reserved(aid)} but the approval file says {amount}"
    assert ledger.today_summary()["reserved_usd_milli"] == amount                      # 하루 합계에는 이긴 금액 하나만 걸려 있다
    assert ledger_state(aid) == "live" and len(day_lines("reserve")) == 1               # 진 쪽은 이긴 쪽의 예산을 풀지도 다시 걸지도 않았다
    guard = guard_for(approved)
    needs = guard.bound(BIG_BODY)
    sent = guard.reserve(BIG_BODY)
    assert isinstance(sent, sg.Reservation) == (needs <= amount), f"a request of {needs} milli-USD against an approved maximum of {amount}"      # 승인한 최대가 곧 쓸 수 있는 상한
    assert box_first.get("value", {}).get("approved_usd_milli") == first                # 먼저 구역에 든 쪽이 이긴다
    assert isinstance(box_second.get("error"), gate.SpendError)
    assert box_second["error"].status == 409 and box_second["error"].code == "not_waiting"


@pytest.mark.parametrize("scope", SESSION_SCOPES)
def test_a_press_that_arrives_after_the_decision_is_refused_without_touching_the_winners_budget(world, scope):
    """진 요청은 이긴 쪽의 예산을 풀지 않는다 - 결정이 난 승인에 다른 금액으로 늦게 오는 누름은 몇 번이어도 409 이고 장부 · 승인 파일은 그대로다."""
    aid = make_approval(scope=scope, state="pending", entry=ENTRY, key="late-press")["approval_id"]
    assert gate.approve_simple(aid, approved_milli=700, session="s1")["approved_usd_milli"] == 700
    for late in (10, 700, 3000):
        with pytest.raises(gate.SpendError) as raised:
            gate.approve_simple(aid, approved_milli=late, session="s2")
        assert raised.value.status == 409 and raised.value.code == "not_waiting"
        assert gate.read_approval(aid)["approved_usd_milli"] == 700 and gate.read_approval(aid)["state"] == "approved"
        assert ledger_reserved(aid) == 700 and ledger_state(aid) == "live" and ledger.today_summary()["reserved_usd_milli"] == 700


@pytest.mark.parametrize("scope", SESSION_SCOPES)
@pytest.mark.parametrize("stale,retry", [(1000, 10), (10, 1000)], ids=["stale-big", "stale-small"])
def test_a_press_that_finds_the_reservation_of_an_interrupted_press_must_repeat_its_amount(world, monkeypatch, scope, stale, retry):
    """구역이 하나여도 장부 예약과 파일 쓰기 사이에 프로세스가 죽거나 파일 쓰기가 실패하면 승인 파일은 `pending` 인데 장부에 그 승인의 예약이 남는다(장부는 승인마다 예약을 한 번만 받는다).
    다른 금액으로 다시 누르면 그 예약을 몰래 승인 금액으로 바꾸거나 두 금액이 갈리게 두지 않고 **거절**한다(409 `reservation_differs`, 걸린 금액을 싣는다). 거절은 남은 예약을 풀지 않는다 -
    같은 금액으로 누르면 마저 끝나고, 사람이 거절하거나 기한이 되면 그때 풀린다."""
    aid = make_approval(scope=scope, state="pending", entry=ENTRY, key="interrupted")["approval_id"]
    real_write, armed = gate._write_approval, {"on": True}

    def crash_once(doc):
        if armed["on"] and doc.get("state") == "approved":
            armed["on"] = False
            raise OSError("disk full")                                                 # 예약은 적혔고 승인 파일은 쓰지 못했다
        return real_write(doc)

    monkeypatch.setattr(gate, "_write_approval", crash_once)
    with pytest.raises(OSError):
        gate.approve_simple(aid, approved_milli=stale, session="s1")
    assert gate.read_approval(aid)["state"] == "pending" and ledger_reserved(aid) == stale      # 끊긴 누름이 남긴 것
    with pytest.raises(gate.SpendError) as raised:
        gate.approve_simple(aid, approved_milli=retry, session="s2")                   # 다른 금액으로 다시 누른다
    err = raised.value
    assert err.status == 409 and err.code == "reservation_differs" and err.payload["reserved_usd_milli"] == stale
    assert err.body()["code"] == "reservation_differs" and err.body()["reserved_usd_milli"] == stale
    assert gate.read_approval(aid)["state"] == "pending" and gate.read_approval(aid)["approved_usd_milli"] == 0       # 승인 파일은 그대로
    assert ledger_state(aid) == "live" and ledger_reserved(aid) == stale and len(day_lines("reserve")) == 1           # 거절이 예약을 풀지도 다시 걸지도 않았다
    done = gate.approve_simple(aid, approved_milli=stale, session="s1")                # 걸린 금액으로 마저 한다
    assert done["state"] == "approved" and done["approved_usd_milli"] == stale
    assert ledger_reserved(aid) == stale and ledger.today_summary()["reserved_usd_milli"] == stale and len(day_lines("reserve")) == 1


# ═══ 소유자 결정(2026-10-20 21:26, PM 이 전함) - 이미 시작한 run 은 승인의 기한이 지나도 계속 돈다 ═══════════════
def test_a_run_that_started_before_its_approval_expired_keeps_running_while_a_conversation_budget_stops_at_its_deadline(world):
    """기한(승인 24시간, 이 시험의 세계에서는 1시간)은 **새 시작**과 **대화 예산의 요청마다**에만 걸린다. 기한 안에 소비되어 첫 예약을 얻은 run 은 기한이 지나도 끝까지 돌고(요청이 계속 예약되고 정산도
    정상으로 끝난다), 훑기도 그 승인을 닫지 않는다. Task 승인에는 애초에 기한이 없다. 대화 · 노드 대화 예산은 기한에 멈춘다 - 사람이 읽는 규칙은 설계 §6.4 와 D320 에 같은 말로 적혀 있다."""
    aid = pressed(world)                                                              # run 승인 - 최대 50 밀리달러, 기한 10:00:00
    chat = make_approval(scope="chat_session", entry=ENTRY, approved_milli=500, key="budget")
    task = make_approval(scope="task", entry=ENTRY, approved_milli=500, key="task")
    spend, refused = try_start(world, door(world), "run-in-time")                     # 09:00 - 기한 안의 소비 · 첫 예약
    assert refused is None and paid_calls(world, spend) == 1
    world.clock.set(2026, 10, 20, 15, 0, 0)                                           # 기한을 다섯 시간 넘겼다
    assert gate.sweep()["expired"] == 1                                               # 훑기가 닫은 것은 기한 지난 대화 예산 하나뿐이다
    assert gate.read_approval(chat["approval_id"])["state"] == "expired"
    run_doc = gate.read_approval(aid)
    assert run_doc["state"] == "approved" and not gate.lapsed(run_doc) and gate.deadline_of(run_doc) is None
    assert paid_calls(world, spend) == 2 and paid_calls(world, spend) == 3            # run 은 기한이 지난 뒤에도 계속 보낸다
    assert isinstance(guard_for(task).reserve(BODY), sg.Reservation)                  # Task 승인은 기한이 없다
    denied = guard_for(chat).reserve(BODY)
    assert isinstance(denied, sg.Denied)                                              # 대화 예산은 기한에 멈춘다
    spend.finish()
    assert gate.read_approval(aid)["state"] in ("settled", "exhausted") and ledger_state(aid) == "released"      # 정산도 기한과 상관없이 정상으로 끝난다
