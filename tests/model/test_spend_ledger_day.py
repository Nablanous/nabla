"""하루 장부의 전이식 — 승인 층 · 요청 층 · 날 넘김 · 상한 바꿈 · 프로세스 사이 경합 (Nebula N1 design §6.5, 모두 밀폐 · 고정 시계).

장부는 `config/spend/<날짜>.jsonl` 에 줄을 덧붙이기만 하고 상태는 줄을 처음부터 접어 얻는다. 이 파일은 그 접기와 두 검사(`b <= R_a` · `S + P + b <= C`)가 상한을 지키는지를
돈이 나가지 않는 합성 숫자(밀리달러 정수)로 잰다. 시계는 `spend_ledger.clock` 을 바꿔 끼워 고정하고, 장부 폴더는 conftest 의 `_hermetic_spend` 가 tmp 로 돌린다.
"""
from __future__ import annotations

import json
import random
import subprocess
import sys
import textwrap
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from backend import spend_ledger as led
from _paths import REPO_ROOT

pytestmark = pytest.mark.spend_gate  # 비용 문을 재는 파일 - 시험의 기본은 문이 잠들어 있다(tests/conftest.py `_hermetic_spend_gate`)

ZONE = timezone(timedelta(hours=9))
CAP = 5000                                   # 5 USD (밀리달러)
PAIR = "agent|harness|model"


class Clock:
    def __init__(self, *when: int):
        self.now = datetime(*when, tzinfo=ZONE)

    def __call__(self) -> datetime:
        return self.now

    def set(self, *when: int) -> None:
        self.now = datetime(*when, tzinfo=ZONE)


@pytest.fixture
def clock(monkeypatch):
    c = Clock(2026, 10, 20, 12, 0, 0)
    monkeypatch.setattr(led, "clock", c)
    return c


@pytest.fixture(autouse=True)
def cap5(clock):
    led.set_policy({"daily_cap_usd": CAP / 1000})
    yield


def reserve(aid: str, milli: int) -> dict:
    return led.approve_reserve(aid, milli)


def send(aid: str, b: int, ref: str, *, since: str | None = None, pair: str = PAIR) -> dict:
    return led.request_reserve(aid, b, ref, pair, since=since)


def settle(aid: str, ref: str, day: str, cost: int | None, **kw) -> dict:
    return led.request_settle(aid, ref, day, usd_milli=cost, **kw)


def summary() -> dict:
    return led.today_summary()


def lines(day: str) -> list[dict]:
    path = led.day_path(day)
    return [json.loads(raw) for raw in path.read_text(encoding="utf-8").splitlines() if raw.strip()] if path.exists() else []


def total(day: str) -> int:
    return led.load_day(day).T()


# ═══ 승인 층 + 요청 층 ═════════════════════════════════════════════════════
def test_one_approval_for_the_whole_day_still_sends_its_first_request():
    """상한 전부를 한 승인에 걸어도 그 승인의 요청은 나간다 - 승인의 몫은 이미 T(d) 안에 있어 두 번 빼지 않는다."""
    assert reserve("a", CAP)["ok"] and summary()["remaining_usd_milli"] == 0
    got = send("a", 700, "r1")
    assert got["ok"] and got["R"] == CAP - 700
    st = led.load_day("2026-10-20")
    assert st.T() == CAP and st.P == 700                       # 몫이 승인에서 진행 중으로 옮겨 갈 뿐 합계는 그대로다


def test_several_approvals_split_the_cap_and_each_goes_inside_its_own_range():
    assert reserve("a", 2000)["ok"] and reserve("b", 2000)["ok"] and reserve("c", 1000)["ok"]
    assert not reserve("d", 1)["ok"] and reserve("d", 1)["code"] == "daily_cap_reached"      # 상한이 찼다 - 승인이 있어도 거부
    assert send("a", 2000, "ra")["ok"] and send("b", 1500, "rb")["ok"] and send("c", 1000, "rc")["ok"]
    assert total("2026-10-20") <= CAP
    assert send("a", 1, "ra2")["code"] == "approval_exhausted"                                # 자기 범위를 넘으면 나가지 않는다
    assert send("b", 600, "rb2")["code"] == "approval_exhausted" and send("b", 500, "rb3")["ok"]


def test_a_request_dearer_than_the_approval_remainder_is_not_sent():
    reserve("a", 500)
    got = send("a", 501, "r1")
    assert got["ok"] is False and got["code"] == "approval_exhausted"
    assert not [x for x in lines("2026-10-20") if x["kind"] == "request.reserve"]            # 전송 0 - 예약 줄도 없다


def test_a_request_is_refused_while_the_approval_is_not_live():
    assert send("never", 10, "r1")["code"] == "approval_not_live"
    reserve("a", 500)
    assert led.release_approval("a")["written"]
    assert send("a", 10, "r2")["code"] == "approval_not_live"


def test_settle_returns_the_unused_share_to_the_approval_and_the_last_settle_wins():
    reserve("a", 2000)
    assert send("a", 800, "r1")["ok"]
    out = settle("a", "r1", "2026-10-20", 300, finish="stop", usage={"completion_tokens": 5})
    assert out["c"] == 300 and out["returned"] == 500
    st = led.load_day("2026-10-20")
    assert (st.S, st.P, st.approvals["a"].R) == (300, 0, 1700)                                # 쓴 몫 300, 돌려받은 몫이 남은 몫으로
    settle("a", "r1", "2026-10-20", 450)                                                       # 같은 요청의 정산이 또 오면 마지막 줄이 이긴다
    st = led.load_day("2026-10-20")
    assert st.S == 450 and st.P == 0
    assert st.T() <= CAP


def test_unknown_usage_counts_the_reservation_as_spent_and_a_pre_send_failure_gives_it_back():
    reserve("a", 2000)
    send("a", 800, "r1")
    out = settle("a", "r1", "2026-10-20", None)                                                # 사용량을 모른다 -> 예약액을 쓴 것으로
    assert out["unknown"] and out["c"] == 800 and out["returned"] == 0
    send("a", 700, "r2")
    freed = settle("a", "r2", "2026-10-20", 0, released=True)                                  # 보내기 전에 실패 -> 돌려받는다
    assert freed["c"] == 0 and freed["returned"] == 700
    assert led.load_day("2026-10-20").S == 800


def test_a_send_that_never_settled_stays_counted_as_in_flight():
    """보낸 뒤 끊긴 요청(정산 줄 없음)은 예약액 그대로 진행 중으로 남고 승인의 요청 층 합에 든다."""
    reserve("a", 2000)
    send("a", 600, "r1")
    spent = led.approval_spend("a")
    assert spent["inflight"] == 600 and spent["settled"] == 0 and spent["spent"] == 600
    assert total("2026-10-20") == 2000                                                         # 합계는 변하지 않는다(P 600 + 남은 몫 1400)


def test_an_overrun_settle_closes_the_pair_for_the_day_and_takes_the_excess_from_the_remainder():
    reserve("a", 2000)
    send("a", 500, "r1")
    out = settle("a", "r1", "2026-10-20", 700, finish="length")                                # 벤더가 상한을 어겼다
    assert out["overrun"] == 200
    st = led.load_day("2026-10-20")
    assert PAIR in st.closed_pairs and st.S == 700
    assert send("a", 100, "r2")["code"] == "pair_closed"                                       # 그 짝은 그날 닫혔다
    assert send("a", 100, "r3", pair="other|pair|x")["ok"]                                     # 다른 짝은 그대로


def test_a_torn_last_line_is_ignored_until_it_is_closed():
    reserve("a", 1000)
    path = led.day_path("2026-10-20")
    with path.open("ab") as handle:
        handle.write(b'{"kind":"request.reserve","approval_id":"a","request_ref":"zz","usd_milli":900')       # 개행 없이 끊겼다
    led.reset_caches()
    assert led.load_day("2026-10-20").P == 0
    assert send("a", 100, "r1")["ok"]                                                          # 끊긴 줄은 보내지 않은 요청이다 - 다음 덧붙이기가 줄을 닫는다
    led.reset_caches()
    assert led.load_day("2026-10-20").P == 100


def test_a_broken_policy_file_reads_as_the_defaults_and_never_raises_the_cap():
    led.policy_path().write_text("{ not json", encoding="utf-8")
    assert led.load_policy()["daily_cap_usd"] == 5.0
    led.policy_path().write_text(json.dumps({"schema": led.POLICY_SCHEMA, "daily_cap_usd": 99999, "approval_ttl_hours": 0, "reapprove_growth_percent": 30}), encoding="utf-8")
    policy = led.load_policy()
    assert policy["daily_cap_usd"] == 5.0 and policy["approval_ttl_hours"] == 24 and policy["reapprove_growth_percent"] == 30
    for bad in ({"daily_cap_usd": -1}, {"daily_cap_usd": float("nan")}, {"daily_cap_usd": True}, {"unknown": 1}, {"day_boundary": "mars"}, {}, "x"):
        with pytest.raises(ValueError):
            led.validate_policy_update(bad, led.load_policy())


def test_the_milli_dollar_conversions_round_toward_spending_less():
    assert led.milli_ceil(0.0001) == 1 and led.milli_ceil("0.0011") == 2 and led.milli_ceil(-3) == 0 and led.milli_ceil(True) == 0
    assert led.milli_floor(4.9999) == 4999 and led.milli_floor(float("inf")) == 0


# ═══ 날 넘김 ═══════════════════════════════════════════════════════════════
def test_a_request_after_midnight_carries_the_remainder_into_the_new_day_when_it_fits(clock):
    clock.set(2026, 10, 20, 23, 59, 0)
    reserve("a", 2000)
    since = "2026-10-20"
    clock.set(2026, 10, 21, 0, 1, 0)
    got = send("a", 500, "r1", since=since)
    assert got["ok"] and got["day"] == "2026-10-21"
    kinds = [x["kind"] for x in lines("2026-10-21")]
    assert kinds == ["rollover_in", "request.reserve"] and [x["kind"] for x in lines("2026-10-20")][-1] == "rollover_out"
    assert led.load_day("2026-10-20").live_total() == 0 and led.load_day("2026-10-21").T() == 2000      # 걸린 날이 옮겨 갔다 - 두 날에 겹쳐 걸리지 않는다


def test_a_request_after_midnight_is_refused_when_the_new_day_is_full(clock):
    clock.set(2026, 10, 20, 23, 59, 0)
    reserve("a", 2000)
    clock.set(2026, 10, 21, 0, 1, 0)
    assert reserve("b", CAP - 1000)["ok"]                                                       # 새 날은 먼저 온 승인이 차지했다
    got = send("a", 100, "r1", since="2026-10-20")
    assert got["ok"] is False and got["code"] == "day_changed"
    assert not [x for x in lines("2026-10-21") if x["kind"].startswith("request")]               # 전송 0
    assert led.load_day("2026-10-20").approvals["a"].R == 2000                                  # 옛 날에 그대로 걸려 있다(잘못 풀리지 않는다)


def test_the_midnight_carry_is_atomic_against_a_concurrent_approval_on_the_new_day(clock):
    """새 날의 동시 승인과 날 넘김이 겹쳐도 새 날 합계는 상한을 넘지 않는다."""
    clock.set(2026, 10, 20, 23, 59, 0)
    reserve("a", 3000)
    clock.set(2026, 10, 21, 0, 1, 0)
    barrier = threading.Barrier(2)
    results: dict[str, dict] = {}

    def carry():
        barrier.wait()
        results["carry"] = send("a", 100, "r1", since="2026-10-20")

    def approve():
        barrier.wait()
        results["new"] = reserve("b", 3000)

    threads = [threading.Thread(target=carry), threading.Thread(target=approve)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert total("2026-10-21") <= CAP
    assert [results["carry"]["ok"], results["new"]["ok"]].count(True) == 1, results      # 3000 + 3000 은 5000 에 둘 다 들어가지 못하고, 어느 쪽이든 하나는 들어간다


def test_a_restart_across_midnight_refolds_the_ledger_to_the_same_decision(clock):
    clock.set(2026, 10, 20, 23, 58, 0)
    reserve("a", 2000)
    send("a", 400, "r1")
    before = led.status("a", since="2026-10-20")
    led.reset_caches()                                                                          # 재시작 - 줄을 처음부터 다시 접는다
    assert led.status("a", since="2026-10-20") == before
    clock.set(2026, 10, 21, 0, 2, 0)
    led.reset_caches()
    assert send("a", 100, "r2", since="2026-10-20")["ok"]
    led.reset_caches()
    again = led.status("a", since="2026-10-20")
    assert again["home"] == "2026-10-21" and again["state"] == "live"


def test_a_settle_for_a_request_sent_yesterday_does_not_flow_back_to_the_carried_approval(clock):
    clock.set(2026, 10, 20, 23, 59, 55)
    reserve("a", 2000)
    assert send("a", 800, "r1")["ok"]
    clock.set(2026, 10, 21, 0, 0, 5)
    assert send("a", 100, "r2", since="2026-10-20")["ok"]                                       # 승인은 오늘로 넘어갔다
    out = settle("a", "r1", "2026-10-20", 200)                                                  # 어제 보낸 요청이 오늘 정산된다
    assert out["returned"] == 0                                                                  # 걸린 날이 달라 돌려줄 곳이 없다 - 남은 몫을 부풀리지 않는다
    assert led.status("a", since="2026-10-20")["R"] == 2000 - 800 - 100                           # r1 의 쓰지 않은 600 은 승인으로 돌아오지 않았다
    assert led.load_day("2026-10-20").S == 200


def test_the_request_belongs_to_the_day_its_reserve_line_was_written(clock):
    """23:59:59 에 예약하고 00:00:01 에 보내도 어제의 요청이다 - 정산도 어제 날에 적힌다."""
    clock.set(2026, 10, 20, 23, 59, 59)
    reserve("a", 1000)
    got = send("a", 300, "r1")
    clock.set(2026, 10, 21, 0, 0, 1)
    assert got["day"] == "2026-10-20"
    settle("a", "r1", got["day"], 250)
    assert led.load_day("2026-10-20").S == 250 and led.load_day("2026-10-21").S == 0


# ═══ 상한 바꿈 ═════════════════════════════════════════════════════════════
def test_lowering_the_cap_after_one_approval_holds_it_all_sends_nothing_outside_the_new_cap():
    reserve("a", CAP)
    out = led.set_policy({"daily_cap_usd": 2.0})
    assert out["shrunk_usd_milli"] == 3000 and out["shrinks"] == [{"approval_id": "a", "usd_milli": 3000, "from": CAP}]
    assert led.status("a")["R"] == 2000
    assert send("a", 2000, "r1")["ok"]
    assert send("a", 1, "r2")["ok"] is False
    assert total("2026-10-20") <= 2000


def test_lowering_shrinks_the_newest_approvals_first():
    reserve("old", 2000)
    reserve("mid", 2000)
    reserve("new", 1000)
    plan = led.preview_policy_change({"daily_cap_usd": 3.0})["shrinks"]
    assert [p["approval_id"] for p in plan] == ["new", "mid"] and [p["usd_milli"] for p in plan] == [1000, 1000]
    led.set_policy({"daily_cap_usd": 3.0})
    assert (led.status("old")["R"], led.status("mid")["R"], led.status("new")["state"]) == (2000, 1000, "depleted")


def test_lowering_with_requests_in_flight_returns_a_settle_only_up_to_the_new_cap():
    reserve("a", 4000)
    send("a", 1500, "r0")
    settle("a", "r0", "2026-10-20", 1500)                                                         # S=1500 R=2500
    send("a", 1500, "r1")                                                                         # P=1500 R=1000
    led.set_policy({"daily_cap_usd": 2.0})                                                        # T 4000 -> 새 상한 2000 : 남은 몫은 1000 뿐이라 0 으로 덜리고 T 는 3000 이다
    assert led.status("a")["state"] == "depleted" and total("2026-10-20") == 3000
    out = settle("a", "r1", "2026-10-20", 100)                                                    # 1400 을 돌려줄 수 있어도 새 상한까지만 - x = min(1400, 2000 - (3000 - 1400)) = 400
    assert out["returned"] == 400
    assert total("2026-10-20") == 2000


def test_lowering_below_what_is_already_spent_is_accepted_and_nothing_more_is_sent_that_day():
    """정산된 몫만으로 새 상한을 넘는 경우(S=4000 · P=200 · C'=1000)에도 넘는 몫은 max(0, S + P - C') = 3200 을 넘지 않고 그 뒤 예약은 0."""
    reserve("a", 4800)
    send("a", 4000, "r1")
    settle("a", "r1", "2026-10-20", 4000)
    send("a", 200, "r2")                                                                           # P=200 (정산 없음)
    st = led.load_day("2026-10-20")
    assert (st.S, st.P) == (4000, 200)
    led.set_policy({"daily_cap_usd": 1.0})
    st = led.load_day("2026-10-20")
    assert st.S + st.P - 1000 == 3200                                                              # 이미 나간 몫은 되돌릴 수 없다 - 넘는 몫은 이것뿐이다
    assert max(0, st.T() - 1000) <= 3200
    assert led.status("a")["state"] in ("depleted", "released") or led.status("a")["R"] == 0        # 남은 몫은 모두 덜렸다
    assert send("a", 1, "r3")["ok"] is False


def test_raising_the_cap_leaves_live_remainders_alone_and_admits_new_approvals():
    reserve("a", 2000)
    led.set_policy({"daily_cap_usd": 20.0})
    assert led.status("a")["R"] == 2000
    assert not [x for x in lines("2026-10-20") if x["kind"] == "shrink"]
    assert reserve("b", 15000)["ok"]


def test_a_crash_between_the_shrink_lines_and_the_policy_write_errs_toward_spending_less(monkeypatch):
    reserve("a", CAP)
    real = led.atomic_io.write_json
    monkeypatch.setattr(led.atomic_io, "write_json", lambda *a, **k: (_ for _ in ()).throw(OSError("killed")))
    with pytest.raises(OSError):
        led.set_policy({"daily_cap_usd": 2.0})
    monkeypatch.setattr(led.atomic_io, "write_json", real)
    assert led.load_policy()["daily_cap_usd"] == CAP / 1000                                          # 정책은 옛 값 그대로
    led.reset_caches()
    assert led.status("a")["R"] == 2000                                                              # 남은 몫만 줄어 있다 - 덜 쓰는 쪽으로 틀렸다
    out = led.set_policy({"daily_cap_usd": 2.0})                                                     # 사람이 다시 누르면 같은 끝에 닿는다
    assert out["shrunk_usd_milli"] == 0 and led.load_policy()["daily_cap_usd"] == 2.0


def test_thousands_of_random_orders_never_trip_the_second_condition_while_the_cap_is_unchanged():
    rng = random.Random(20261020)
    approvals = ["a", "b", "c", "d"]
    for aid in approvals:
        reserve(aid, 1000)
    live: list[tuple[str, str, int]] = []
    sent = 0
    for n in range(3000):
        pick = rng.random()
        if pick < 0.55 and approvals:
            aid = rng.choice(approvals)
            b = rng.randint(1, 60)
            got = send(aid, b, f"r{n}")
            assert got.get("code") != "daily_cap", got                                              # 승인 범위 안의 요청은 하루 상한 검사에서 걸리지 않는다
            if got["ok"]:
                live.append((aid, f"r{n}", b))
                sent += 1
        elif live:
            aid, ref, b = live.pop(rng.randrange(len(live)))
            settle(aid, ref, "2026-10-20", rng.choice([None, 0, 0, b // 4, b // 2]))
        assert total("2026-10-20") <= CAP
    assert sent > 100


# ═══ 프로세스 사이 ═════════════════════════════════════════════════════════
CHILD = textwrap.dedent("""
    import json, sys, time
    from datetime import datetime
    from pathlib import Path
    sys.path.insert(0, sys.argv[4])
    from backend import spend_ledger as led
    aid, count, flag = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3])
    frozen = datetime.fromisoformat(sys.argv[5])
    led.clock = lambda: frozen                    # 부모가 고정한 시각 그대로 - 실제 시계를 읽으면 시험이 달력 날짜에 묶인다
    (flag / f"ready-{aid}").write_text("1")
    while not (flag / "go").exists():
        time.sleep(0.002)
    out = []
    for n in range(count):
        got = led.request_reserve(aid, 300, f"{aid}-{n}", "p|h|m")
        out.append(bool(got.get("ok")))
    print(json.dumps(out))
""")


def _child(root, flag, aid: str, count: int, instant: datetime) -> subprocess.Popen:
    import os

    env = {**os.environ, "NABLA_ROOT": str(root)}
    return subprocess.Popen([sys.executable, "-I", "-c", CHILD, aid, str(count), str(flag), str(REPO_ROOT), instant.isoformat()], env=env, stdout=subprocess.PIPE, text=True)


@pytest.mark.parametrize("when", [(2026, 10, 20, 12, 0, 0), (2020, 2, 29, 12, 0, 0)], ids=["fixture-day", "long-before-today"])
def test_child_processes_and_a_policy_put_never_leave_a_reservation_outside_the_new_cap(tmp_path, monkeypatch, clock, when):
    """같은 장부 함수를 부르는 자식 프로세스 둘과 상한 낮추기 PUT 이 겹쳐도, 낮춘 뒤에 적힌 예약은 모두 새 상한 안이다(모델 · 네트워크 없음).

    자식도 부모의 고정 시각을 쓴다 - 실제 시계를 읽으면 시험이 달력에 묶인다(실제 날짜가 고정일과 달라진 2026-10-21 00:00 KST 부터 자식의 줄이 다른 날 파일로 갔고, 8일 넘게 지나면 `SCAN_DAYS` 밖이라
    자식이 승인을 못 보고 0건으로 공허하게 통과한다). 두 고정일 모두 실제 날짜보다 과거라 그 의존이 돌아오면 어느 날에나 아래 두 단언 가운데 하나가 잡는다."""
    import time

    from backend import storage

    clock.set(*when)
    monkeypatch.setattr(storage, "root", lambda: tmp_path)                                         # 자식은 NABLA_ROOT 로 같은 뿌리를 본다
    monkeypatch.setattr(led, "spend_dir", lambda: tmp_path / "config" / "spend")
    monkeypatch.setattr(led, "policy_path", lambda: tmp_path / "config" / "spend_policy.json")
    led.reset_caches()
    led.set_policy({"daily_cap_usd": CAP / 1000})
    assert led.approve_reserve("p1", 2400)["ok"] and led.approve_reserve("p2", 2400)["ok"]
    flag = tmp_path / "flag"
    flag.mkdir()
    approvals = ("p1", "p2")
    procs = []
    try:
        for aid in approvals:
            procs.append(_child(tmp_path, flag, aid, 40, clock.now))
        ready = [flag / f"ready-{aid}" for aid in approvals]
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and not all(path.exists() for path in ready):
            time.sleep(0.05)
        assert all(path.exists() for path in ready), "the child processes never became ready"
        (flag / "go").write_text("1")
        led.set_policy({"daily_cap_usd": 1.5})                                                     # 자식이 보내는 사이 낮춘다
        sent = [json.loads(proc.communicate(timeout=120)[0]) for proc in procs]
        assert all(proc.returncode == 0 for proc in procs)
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdout.close()
    assert sum(sum(s) for s in sent) >= 5, "the child processes sent nothing - they do not see the approvals (their clock is not the parent's?)"     # 1.5 USD / 0.3 USD: 어떤 순서로 겹쳐도 낮춘 상한이 허락하는 만큼은 나간다
    led.reset_caches()
    day = spend_ledger_today(led)
    assert sorted(path.name for path in (tmp_path / "config" / "spend").glob("*.jsonl")) == [f"{day}.jsonl"], "a child wrote on another day - its clock is not the parent's"
    rows = lines(day)
    st = led.DayState(day)
    first_shrink = None
    after_lowering = 0
    for index, line in enumerate(rows):
        led._apply(st, line)
        if line["kind"] == "shrink" and first_shrink is None:
            first_shrink = index
        if first_shrink is not None and line["kind"] == "request.reserve":
            after_lowering += 1
            assert st.S + st.P <= 1500, (index, st.S, st.P)                                         # 낮춘 뒤에 적힌 예약은 새 상한 밖에 하나도 없다
    assert st.T() <= 4800 and sum(sum(s) for s in sent) == len([x for x in rows if x["kind"] == "request.reserve"])
    assert led.load_policy()["daily_cap_usd"] == 1.5


def spend_ledger_today(module) -> str:
    return module.day_of(module.now(), module.load_policy()["day_boundary"])


# ═══ 보냄의 경계 ═══════════════════════════════════════════════════════════
def test_a_reservation_written_before_a_lowering_still_goes_out_and_counts_on_its_own_day(clock):
    """예약 줄을 적은 직후 · HTTP 직전에 멈춘 사이 낮추기가 성공하고 전송을 재개한다 - 그 요청은 나가 예약한 날 진행 중으로 셈되고, 다음 예약부터 새 상한을 따른다."""
    reserve("a", 3000)
    got = send("a", 1000, "paused")                                                                 # 여기서 멈춘다(HTTP 직전)
    assert got["ok"]
    led.set_policy({"daily_cap_usd": 0.5})                                                           # 다른 프로세스의 낮추기가 성공한다
    st = led.load_day("2026-10-20")
    assert st.P == 1000 and "paused" in st.requests                                                  # 적힌 예약은 되부르지 않는다
    assert max(0, st.S + st.P - 500) == 500                                                          # 넘는 몫은 멈춘 그 예약뿐이다(정산된 몫 0)
    assert send("a", 1, "next")["ok"] is False                                                       # 다음 예약부터 새 상한을 따른다
    out = settle("a", "paused", "2026-10-20", 900)
    assert out["ok"] and led.load_day("2026-10-20").S == 900


def test_two_threads_racing_for_the_last_share_cannot_both_send():
    reserve("a", 1000)
    barrier = threading.Barrier(8)
    won: list[bool] = []

    def go(n: int):
        barrier.wait()
        won.append(bool(send("a", 400, f"r{n}")["ok"]))

    threads = [threading.Thread(target=go, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(won) == 2 and total("2026-10-20") <= CAP                                              # 1000 / 400 = 2 개만


def test_four_concurrent_runs_keep_the_sum_of_reservations_under_the_cap():
    """동시 run 넷(스레드)의 예약 합이 상한을 바꾸지 않는 동안 어느 순간에도 상한 이하다."""
    for name in "wxyz":
        assert reserve(name, 1250)["ok"]
    peak: list[int] = []
    barrier = threading.Barrier(4)

    def run(name: str):
        barrier.wait()
        for n in range(30):
            got = send(name, 100, f"{name}{n}")
            peak.append(total("2026-10-20"))
            if got["ok"]:
                settle(name, f"{name}{n}", "2026-10-20", 60)

    threads = [threading.Thread(target=run, args=(name,)) for name in "wxyz"]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert max(peak) <= CAP and total("2026-10-20") <= CAP


# ═══ 닫힘과 첫 예약의 경합 (PR #158 리뷰 3회차 P0) ═══════════════════════════════
def test_a_release_before_the_first_reservation_writes_a_closing_marker_and_the_id_never_gets_budget():
    """예약이 없는 승인의 `release` 도 표지를 남긴다 - 안 남기면 닫힘이 확인한 `never_reserved` 와 닫힘 사이에 끼어든 첫 예약이 닫힌 승인에 살아 있는 예산을 건다."""
    out = led.release_approval("a")
    assert out["written"] and out["state"] == "released" and out["freed"] == 0 and out["reserved"] is False
    assert led.status("a")["state"] == "released" and led.status("a")["has_reserve"] is False
    got = reserve("a", 500)
    assert got["ok"] is False and got["code"] == "approval_closed"
    assert not [x for x in lines("2026-10-20") if x["kind"] == "reserve"] and summary()["reserved_usd_milli"] == 0
    assert send("a", 10, "r1")["code"] == "approval_not_live"
    assert led.release_approval("a")["written"] is False                                         # 표지는 한 번이면 된다


def test_a_closing_marker_is_not_counted_even_if_a_reserve_line_somehow_follows_it():
    """접기는 닫힘 표지 뒤의 `reserve` 줄을 세지 않는다 - 어떤 쓰는 쪽이 확인을 비껴 줄을 적어도 하루 합계에 죽은 승인의 예산이 걸리지 않는다."""
    led.release_approval("dead")
    led._append("2026-10-20", "reserve", approval_id="dead", usd_milli=700)
    led.reset_caches()
    assert led.load_day("2026-10-20").T() == 0 and led.status("dead")["state"] == "released"
    assert send("dead", 10, "r1")["code"] == "approval_not_live"


def test_a_reserved_approval_that_was_released_cannot_be_reserved_again():
    assert reserve("b", 500)["ok"] and led.release_approval("b")["freed"] == 500
    again = reserve("b", 500)
    assert again["ok"] is False and again["code"] == "approval_closed" and summary()["reserved_usd_milli"] == 0
    assert reserve("c", 500)["ok"] and reserve("c", 500)["already"] is True                       # 닫히지 않은 승인의 되풀이는 그대로 멱등이다


def test_a_second_reservation_of_the_same_approval_is_idempotent_only_for_the_same_amount(clock):
    """승인마다 `reserve` 줄은 하나라 멱등하지만 **같은 금액일 때만**이다(PR #158 4회차 P1) - 다른 금액이면 거절하고 줄을 쓰지 않는다. 멱등으로 성공시키면 호출자는 자기가 고른 금액이 걸렸다고
    믿는데 장부에는 먼저 온 쪽의 금액이 남는다. 비교 대상은 **처음 건 금액**이다 - 요청이 몫 일부를 쓴 뒤의 남은 몫도, 날 넘김으로 옮겨 간 몫도 아니다."""
    assert reserve("d", 1000)["ok"]
    before = lines("2026-10-20")
    for other in (10, 999, 1001, 1500):
        got = reserve("d", other)
        assert got["ok"] is False and got.get("code") == "reservation_differs" and got.get("reserved_usd_milli") == 1000, (other, got)
    assert lines("2026-10-20") == before and summary()["reserved_usd_milli"] == 1000                   # 거절은 아무것도 쓰지 않았다
    assert led.status("d")["R"] == 1000 and led.status("d")["state"] == "live" and led.status("d")["reserved_milli"] == 1000
    assert reserve("d", 1000) == {"ok": True, "already": True, "state": "live", "day": "2026-10-20"}
    assert send("d", 400, "r1")["ok"]                                                                    # 요청이 몫을 쓴다 - 남은 몫은 600 이다
    assert led.status("d")["R"] == 600 and led.status("d")["reserved_milli"] == 1000
    assert reserve("d", 600)["code"] == "reservation_differs"                                            # 남은 몫과 같은 금액도 처음 건 금액이 아니면 다르다
    assert reserve("d", 1000)["already"] is True
    clock.set(2026, 10, 21, 0, 5, 0)
    assert send("d", 100, "r2")["ok"] and led.status("d")["home"] == "2026-10-21"                       # 날 넘김으로 몫이 새 날에 걸렸다
    assert led.status("d")["reserved_milli"] == 1000 and reserve("d", 900)["code"] == "reservation_differs"
    assert reserve("d", 1000)["already"] is True


def test_a_closed_approval_stays_closed_whatever_amount_is_asked(clock):
    """닫힘이 금액 대조보다 먼저다 - 닫힌 승인에 어떤 금액으로 다시 걸어도 `approval_closed` 이고 `reservation_differs` 가 아니다(되풀이한 쪽이 닫힌 것을 알아야 한다)."""
    assert reserve("e", 500)["ok"] and led.release_approval("e")["freed"] == 500
    for amount in (500, 10, 900):
        assert reserve("e", amount)["code"] == "approval_closed"


def test_the_first_reservation_measures_the_approvals_deadline_with_the_ledger_clock_inside_the_lock(clock):
    """첫 예약도 요청 예약처럼 기한을 **장부 잠금 안에서 같은 시각으로** 잰다 - 잠금 밖의 확인과 커밋 사이에 지난 기한을 놓치지 않는다."""
    deadline = clock.now + timedelta(minutes=10)
    assert reserve("on-time", 300) == {"ok": True, "already": False, "state": "live", "day": "2026-10-20"}
    clock.now = deadline                                                                         # 기한과 같은 시각은 이미 지난 것이다
    late = led.approve_reserve("late", 300, deadline=deadline)
    assert late["ok"] is False and late["code"] == "approval_expired"
    assert not [x for x in lines("2026-10-20") if x["kind"] == "reserve" and x["approval_id"] == "late"]
    clock.now = deadline - timedelta(seconds=1)
    assert led.approve_reserve("in-time", 300, deadline=deadline)["ok"] is True
    assert led.approve_reserve("in-time", 300, deadline=deadline - timedelta(hours=1))["already"] is True      # 이미 건 예약의 멱등한 되풀이는 기한을 다시 묻지 않는다


@pytest.mark.parametrize("order", ["close-first", "reserve-first"])
def test_a_close_and_a_first_reservation_end_closed_in_either_order(order):
    """두 순서가 모두 안전하다 - 닫힘이 먼저면 첫 예약이 거절되고, 예약이 먼저면 닫힘이 그 예약을 푼다. 어느 쪽이든 닫힌 승인에 살아 있는 몫은 없다."""
    if order == "close-first":
        led.release_approval("x")
        assert reserve("x", 400)["ok"] is False
    else:
        assert reserve("x", 400)["ok"] is True
        assert led.release_approval("x")["freed"] == 400
    assert led.status("x")["state"] == "released" and led.load_day("2026-10-20").T() == 0
    assert send("x", 10, "r1")["code"] == "approval_not_live"


def test_two_threads_closing_and_reserving_the_same_approval_never_leave_live_budget_behind():
    """같은 승인 id 로 닫는 스레드와 처음 거는 스레드가 배리어에서 동시에 출발한다(40 번) - 어떤 순서가 이겨도 끝은 닫힘이고 걸린 몫은 0 이다."""
    for n in range(40):
        aid = f"race-{n}"
        barrier = threading.Barrier(2)
        out: dict = {}

        def closer():
            barrier.wait()
            out["close"] = led.release_approval(aid)

        def reserver():
            barrier.wait()
            out["reserve"] = led.approve_reserve(aid, 250)

        threads = [threading.Thread(target=closer), threading.Thread(target=reserver)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert led.status(aid)["state"] == "released", (n, out)
        assert led.load_day("2026-10-20").T() == 0, (n, out)


def test_settling_an_approval_that_never_reserved_closes_the_id_too():
    """승인 파일이 끝 상태가 되기 전에는 늘 장부에 닫힘 표지가 앞선다 - 마무리(`settle`)도 예외가 아니다. 예약 없이 마무리된 id 에 뒤늦은 첫 예약이 걸리면 안 된다."""
    out = led.settle_approval("done", final_milli=0, measured_milli=0, cost_measured=True)
    assert out["written"] is False and out["state"] == "never_reserved" and out["closed"] is True
    assert led.status("done")["state"] == "released"
    got = reserve("done", 300)
    assert got["ok"] is False and got["code"] == "approval_closed" and summary()["reserved_usd_milli"] == 0
    assert led.settle_approval("done", final_milli=0, measured_milli=0, cost_measured=True)["closed"] is False        # 표지는 한 번이면 된다


# ═══ 함께 기다리는 요청들 (D851) ═══════════════════════════════════════════════
class Crowd:
    """장부 잠금을 쥔 채 걸음 여럿을 줄 세웠다가 한꺼번에 푼다 - 묶음이 어떻게 갈리든 답은 하나씩 판정한 것과 같아야 한다."""

    def __init__(self, monkeypatch):
        self.turns = 0                  # 잠금을 잡은 횟수
        self.writes = 0                 # 디스크까지 내린 횟수
        self.out: dict[str, object] = {}
        real_locked, real_sync = led.locked, led.atomic_io.JsonlTail.sync
        self._locked = real_locked

        @contextmanager
        def counted(*args, **kw):
            with real_locked(*args, **kw):
                self.turns += 1
                yield

        def sync(tail):
            self.writes += 1
            real_sync(tail)

        monkeypatch.setattr(led, "locked", counted)
        monkeypatch.setattr(led.atomic_io.JsonlTail, "sync", sync)

    def go(self, steps: dict[str, object]) -> dict[str, object]:
        """`steps` 는 이름 → 걸음. 답이나 예외를 이름마다 돌려준다."""
        def run(name, step):
            try:
                self.out[name] = step()
            except Exception as exc:  # noqa: BLE001 - 예외도 답이다
                self.out[name] = exc

        threads = [threading.Thread(target=run, args=item) for item in steps.items()]
        with self._locked():
            for n, thread in enumerate(threads):                # 하나씩 줄을 세운다 - 온 차례가 곧 판정하는 차례다. 첫 걸음은 잠금 앞에서 기다린다
                thread.start()
                deadline = time.monotonic() + 10
                while not (led._door.locked() and len(led._queue) >= n):
                    assert time.monotonic() < deadline, "the steps did not queue up"
                    time.sleep(0.002)
        for thread in threads:
            thread.join(30)
        assert not any(thread.is_alive() for thread in threads)
        return self.out


def refolded(day: str) -> led.DayState:
    """파일을 처음부터 다시 접은 상태 - 도는 동안 들고 있던 것과 같아야 한다."""
    kept = led.load_day(day)
    led.reset_caches()
    fresh = led.load_day(day)
    assert (kept.view(), kept.n, kept.approvals, kept.requests, kept.closed_pairs) == (fresh.view(), fresh.n, fresh.approvals, fresh.requests, fresh.closed_pairs)
    return fresh


def test_steps_that_wait_together_share_one_lock_and_one_write(monkeypatch):
    reserve("a", 3000)
    crowd = Crowd(monkeypatch)
    out = crowd.go({f"r{n}": lambda n=n: send("a", 100, f"r{n}") for n in range(20)})
    assert all(out[f"r{n}"]["ok"] for n in range(20))
    assert crowd.turns <= 3 and crowd.writes == crowd.turns                     # 먼저 온 하나가 잠금을 기다리는 동안 나머지가 줄을 섰다
    assert len([x for x in lines("2026-10-20") if x["kind"] == "request.reserve"]) == 20
    day = refolded("2026-10-20")
    assert (day.P, day.approvals["a"].R, day.T()) == (2000, 1000, 3000)


def test_each_step_is_judged_after_the_lines_of_the_ones_before_it(monkeypatch):
    """남은 몫이 셋을 견디면 셋만 나간다 - 묶어 판정해도 같은 몫을 둘이 쓰지 않는다."""
    reserve("a", 1000)
    crowd = Crowd(monkeypatch)
    out = crowd.go({f"r{n}": lambda n=n: send("a", 300, f"r{n}") for n in range(10)})
    won = [n for n in range(10) if out[f"r{n}"]["ok"]]
    assert len(won) == 3 and {out[f"r{n}"]["code"] for n in range(10) if n not in won} == {"approval_exhausted"}
    assert crowd.turns <= 3 and refolded("2026-10-20").P == 900


def test_a_settle_and_the_reservation_it_makes_room_for_fit_in_one_turn(monkeypatch):
    reserve("a", 500)
    assert send("a", 500, "first")["ok"]
    crowd = Crowd(monkeypatch)
    out = crowd.go({"early": lambda: send("a", 400, "early"), "settle": lambda: settle("a", "first", "2026-10-20", 100), "late": lambda: send("a", 400, "late")})
    assert out["early"]["code"] == "approval_exhausted" and out["settle"]["returned"] == 400 and out["late"]["ok"]
    day = refolded("2026-10-20")
    assert (day.S, day.P, day.T()) == (100, 400, 500)


def test_nobody_sends_when_the_lines_cannot_reach_the_disk(monkeypatch):
    """디스크까지 못 내린 묶음에서는 줄을 적은 걸음이 모두 예외를 받는다 - 거절은 적은 것이 없으니 그대로 거절이다. 파일에 남은 줄은 쓴 것으로 센다(더 세는 쪽)."""
    reserve("a", 1000)
    crowd = Crowd(monkeypatch)

    def full(_tail):
        raise OSError(28, "no space left on device")

    monkeypatch.setattr(led.atomic_io.JsonlTail, "sync", full)
    out = crowd.go({"one": lambda: send("a", 300, "one"), "two": lambda: send("a", 300, "two"), "dear": lambda: send("a", 5000, "dear"),
                    "gone": lambda: send("nobody", 1, "gone")})
    assert isinstance(out["one"], OSError) and isinstance(out["two"], OSError)
    assert out["dear"]["code"] == "approval_exhausted" and out["gone"]["code"] == "approval_not_live"
    assert refolded("2026-10-20").P == 600


def test_after_one_line_fails_nothing_more_is_written_in_that_turn(monkeypatch):
    """줄 하나를 못 적은 파일은 어디까지 갔는지 모른다 - 같은 묶음의 뒤 걸음도 보내지 않고, 다음 묶음은 새로 연다."""
    reserve("a", 1000)
    crowd = Crowd(monkeypatch)
    real = led.atomic_io.JsonlTail.write
    seen: list[str] = []

    def write(tail, obj):
        seen.append(obj["request_ref"])
        if obj["request_ref"] == "two":
            tail._lost = OSError(28, "no space left on device")
        real(tail, obj)

    with monkeypatch.context() as broken:
        broken.setattr(led.atomic_io.JsonlTail, "write", write)
        out = crowd.go({name: lambda name=name: send("a", 100, name) for name in ("zero", "one", "two", "three")})
    failed = {name for name, got in out.items() if isinstance(got, OSError)}
    assert "two" in failed and all(out[name]["ok"] for name in out if name not in failed)
    assert seen.index("two") < seen.index("three") and ("three" in failed or crowd.turns > 2)
    assert {x["request_ref"] for x in lines("2026-10-20") if x["kind"] == "request.reserve"} == set(out) - failed
    assert send("a", 100, "after")["ok"] and refolded("2026-10-20").P == 100 * (len(out) - len(failed) + 1)


def test_steps_waiting_over_midnight_carry_the_approval_once(clock, monkeypatch):
    clock.set(2026, 10, 20, 23, 59, 0)
    reserve("a", 2000)
    assert send("a", 200, "old", since="2026-10-20")["ok"]
    clock.set(2026, 10, 21, 0, 1, 0)
    crowd = Crowd(monkeypatch)
    out = crowd.go({"r1": lambda: send("a", 500, "r1", since="2026-10-20"), "settle": lambda: settle("a", "old", "2026-10-20", 50),
                    "r2": lambda: send("a", 500, "r2", since="2026-10-20")})
    assert out["r1"]["day"] == out["r2"]["day"] == "2026-10-21" and out["settle"]["returned"] == 0
    assert [x["kind"] for x in lines("2026-10-21")] == ["rollover_in", "request.reserve", "request.reserve"]
    assert [x["kind"] for x in lines("2026-10-20")] == ["reserve", "request.reserve", "rollover_out", "request.settle"]
    assert refolded("2026-10-21").T() == 1800 and refolded("2026-10-20").T() == 50


def test_the_new_day_reaches_the_disk_before_the_old_one(clock, monkeypatch):
    """날 넘김이 사이에서 끊기면 두 날에 다 세는 쪽이어야 한다."""
    clock.set(2026, 10, 20, 23, 59, 0)
    reserve("a", 2000)
    clock.set(2026, 10, 21, 0, 1, 0)
    order: list[str] = []
    real = led.atomic_io.JsonlTail
    where: dict[int, str] = {}

    class Tail(real):
        def __init__(self, path):
            super().__init__(path)
            where[id(self)] = path.stem

        def sync(self):
            order.append(where[id(self)])
            super().sync()

    monkeypatch.setattr(led.atomic_io, "JsonlTail", Tail)
    assert send("a", 500, "r1", since="2026-10-20")["ok"]
    assert order == ["2026-10-21", "2026-10-20"]


def test_a_torn_line_is_closed_before_the_next_turn_writes(monkeypatch):
    reserve("a", 1000)
    with led.day_path("2026-10-20").open("ab") as handle:
        handle.write(b'{"kind":"request.reserve","approval_id":"a","request_ref":"zz","usd_milli":900')
    out = Crowd(monkeypatch).go({f"r{n}": lambda n=n: send("a", 100, f"r{n}") for n in range(4)})
    assert all(got["ok"] for got in out.values())
    assert refolded("2026-10-20").P == 400


def test_a_step_gives_up_when_the_ledger_stays_locked(monkeypatch):
    reserve("a", 1000)
    monkeypatch.setattr(led, "LOCK_TIMEOUT", 0.2)
    real = led.locked
    monkeypatch.setattr(led, "locked", lambda timeout=None: real(0.2 if timeout is None else timeout))
    out: list[object] = []

    def ask(ref: str) -> None:
        try:
            out.append(send("a", 100, ref))
        except TimeoutError as exc:
            out.append(exc)

    with real():                                                                # 다른 쓰기가 잠금을 놓지 않는다
        threads = [threading.Thread(target=ask, args=(f"r{n}",)) for n in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
    assert len(out) == 6 and all(isinstance(got, TimeoutError) for got in out)
    assert send("a", 100, "after")["ok"] and not led._queue                      # 포기한 걸음은 줄에 남아 있다가 다음 묶음이 치운다
    assert [x["request_ref"] for x in lines("2026-10-20") if x["kind"] == "request.reserve"] == ["after"]      # 나중에 혼자 적히지 않는다


def test_what_is_kept_in_memory_always_equals_the_file(clock):
    """여러 스레드가 뒤섞어 예약하고 정산하는 동안 들고 있는 상태는 파일을 처음부터 다시 접은 것과 같다."""
    for name in "xyz":
        assert reserve(name, 1500)["ok"]
    rnd = random.Random(851)
    plans = {name: [(rnd.randrange(20, 200), rnd.choice([None, 0.5, 1.0, 1.7])) for _ in range(25)] for name in "xyz"}
    seen: list[int] = []

    def run(name: str) -> None:
        for n, (b, share) in enumerate(plans[name]):
            got = send(name, b, f"{name}{n}", pair=f"{name}|{n}")
            if got["ok"] and n % 7:
                settle(name, f"{name}{n}", got["day"], None if share is None else int(b * share), finish="stop", usage={"prompt_tokens": n})
            seen.append(led.peek_status(name)["R"])

    threads = [threading.Thread(target=run, args=(name,)) for name in "xyz"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    day = refolded("2026-10-20")
    assert len(seen) == 75 and len(day.requests) > 30 and all(value >= 0 for value in seen)
