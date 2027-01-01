"""종량 비용 장부 — 하루 상한 · 승인 층 · 요청 층의 전이식 (Nebula N1 design §6.4 · §6.5).

돈이 나가는 길의 하드 상한은 이 파일 하나가 지킨다. 장부는 `config/spend/<로컬 날짜>.jsonl` 에 줄을 덧붙이기만 하고(`atomic_io.append_jsonl` 의
내구 갈래 — flush + fsync, 못 적으면 보내지 않는다), 상태(`S`·`P`·`R_a`·`T`)는 그 줄들을 처음부터 접어 얻는다. 저장하는 합계가 없으므로 재시작도
자정 사이의 재시작도 같은 상태가 나온다. 모든 판정은 **프로세스 사이 잠금**(`filelock.exclusive`) 안에서 한 동기 함수로 끝난다 — 정책 읽기 · 접기 · 검사 ·
덧붙이기 사이에 `await` 가 없다(불변식 2 의 `_charge` 와 같은 까닭). 서버는 이 함수들을 `asyncio.to_thread` 로 부르고, 상한은 프로세스가 붙들지 않고
잠금 안에서 정책 파일로 읽는다. 그래서 서버 · CLI(N1b-1b) · 정책 PUT 이 같은 장부에서 차례로 판정된다.

용어(식은 design §6.5): `C` 하루 상한 · `S(d)` d 에 **보낸** 요청의 정산 합 · `P(d)` 진행 중 예약 합 · `R_a` 승인 a 의 남은 몫 ·
`T(d) = S + P + d 에 걸린 살아 있는 승인의 R_a`. 불변 `T(d) <= C` 는 상한을 바꾸지 않는 동안 늘 참이다 — 예외는 벤더가 출력 상한을 어긴 정산과, 이미 나간 몫보다
낮게 내린 상한(그날은 더 보내지 않는다) 둘이다. 금액은 밀리달러 정수다(부동소수 표기 차이가 비교를 흔들지 않게). 비용은 올림, 상한은 내림으로 환산한다 —
둘 다 덜 쓰는 쪽으로 틀리게 하는 방향이다.

요청 층의 걸음(예약 · 정산)은 같은 프로세스에서 함께 기다리면 잠금 한 번에 차례로 판정되고 디스크 쓰기 한 번을 나눠 쓴다(`_together`). 판정은 그대로 하나씩이고, 답은 줄이 디스크에 간 뒤에 나간다.

**보냄의 경계.** 요청은 그 `request.reserve` 줄이 잠금 안에서 내구로 적히는 순간 보낸 것이다. 어댑터는 잠금을 놓은 뒤 다시 재지 않고 곧바로 보낸다 — 그 사이 다른
프로세스가 상한을 낮춰도 이미 적힌 예약은 되부르지 않는다. 요청의 날은 예약 줄이 적힌 날이다.

**닫힘 표지.** 승인 파일과 장부는 잠금이 따로라서(승인 파일 잠금 · 장부 잠금) 파일을 읽고 장부에 거는 사이에 승인이 닫힐 수 있다. 그래서 돈이 걸리는지는 늘 이 장부의 잠금 안에서 정한다:
닫는 쪽은 승인 파일을 닫기 **전에** `release` 표지를 적고(예약이 없는 승인도), 첫 예약 `approve_reserve` 는 같은 잠금 안에서 그 표지를 보고 거절한다. 둘 중 하나가 이기고 진 쪽은 이긴 쪽을
본다 - 닫힘이 먼저면 예약이 거절되고, 예약이 먼저면 닫힘이 그 예약을 푼다. 기한도 같은 잠금 안에서 같은 시각으로 잰다(`approve_reserve(deadline=…)` · `request_reserve(deadline=…)`).

**첫 예약의 멱등은 같은 금액일 때만이다.** 승인마다 `reserve` 줄은 하나라 되풀이는 줄을 쓰지 않고 성공하지만, 이미 걸린 예약과 다른 금액이면 거절한다(`reservation_differs`) - 요청 층은 이 장부의 몫(`R_a`)만 보므로 호출자가 믿는
금액과 장부의 금액이 갈리면 승인한 최대와 다른 몫으로 돈이 나간다. 비교 기준은 처음 건 금액(`status` 의 `reserved_milli`)이다. 승인 파일 쪽에서 그 두 금액이 갈리지 않게 하는 것은 부르는 쪽의 몫이다 -
`spend_gate.approve_simple` 이 장부 예약과 파일 쓰기를 승인 파일 잠금 하나로 묶는다.
"""
from __future__ import annotations

import json
import math
import threading
from collections import deque
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from backend import atomic_io, filelock, storage

MILLI = 1000
POLICY_SCHEMA = "nabla.spend_policy/1"
DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA, "daily_cap_usd": 5.0, "reapprove_growth_percent": 20, "approval_ttl_hours": 24,
    "nebula_session_budget_usd": 0.5, "day_boundary": "local", "decision_daily_cap_usd": 0.0,
}
#: 정책 값의 범위 — 이 밖의 값은 저장 전에 거절하고, 읽을 때는 그 칸만 기본값으로 읽는다(깨진 파일이 상한을 키우지 않는다)
LIMITS = {"daily_cap_usd": (0.0, 1000.0), "reapprove_growth_percent": (0, 500), "approval_ttl_hours": (1, 168),
          "nebula_session_budget_usd": (0.0, 2.0)}
BOUNDARIES = ("local", "utc")
# 일반 비용 설정의 limits 는 옛 화면도 읽는다. Decision 의 별도 칸만 같은 달러 범위로 검증한다.
DECISION_CAP = "decision_daily_cap_usd"
DECISION_BUDGET = "decision_daily"
LOCK_TIMEOUT = 30.0
#: 승인의 집(예약이 걸린 날)을 찾을 때 시작일을 모르면 거슬러 올라갈 날 수
SCAN_DAYS = 8
MAX_SCAN_DAYS = 60

#: 시험이 바꿔 끼우는 시계 — 경계의 날짜 계산은 이 시계의 시간대 기준이다(`datetime.now().astimezone()` 이라 실제로는 로컬)
clock: Callable[[], datetime] = lambda: datetime.now().astimezone()    # noqa: E731 — 모듈 전역이라 시험이 대입한다


def now() -> datetime:
    value = clock()
    return value if value.tzinfo is not None else value.astimezone()


def day_of(moment: datetime, boundary: str = "local") -> str:
    """장부의 날짜 — `local` 은 시계가 가진 시간대의 달력 날짜, `utc` 는 UTC 날짜."""
    if boundary == "utc":
        return moment.astimezone(timezone.utc).date().isoformat()
    return moment.date().isoformat()


def _decimal(value: Any) -> Optional[Decimal]:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    try:
        out = Decimal(str(value))
    except InvalidOperation:
        return None
    return out if out.is_finite() else None


def milli_ceil(usd: Any) -> int:
    """USD → 밀리달러 정수, 올림(비용은 더 세는 쪽으로 틀린다). 수가 아니거나 음수면 0."""
    d = _decimal(usd)
    if d is None or d <= 0:
        return 0
    return int((round(d, 9) * MILLI).to_integral_value(rounding=ROUND_CEILING))


def milli_floor(usd: Any) -> int:
    """USD → 밀리달러 정수, 내림(상한은 덜 쓰는 쪽으로 틀린다)."""
    d = _decimal(usd)
    if d is None or d <= 0:
        return 0
    return int((round(d, 9) * MILLI).to_integral_value(rounding=ROUND_FLOOR))


def usd_of(milli: int) -> float:
    return round(int(milli) / MILLI, 6)


# ── 자리 ────────────────────────────────────────────────────────────────
def spend_dir() -> Path:
    return storage.root() / "config" / "spend"


def approvals_dir() -> Path:
    return spend_dir() / "approvals"


def policy_path() -> Path:
    return storage.root() / "config" / "spend_policy.json"


def day_path(day: str) -> Path:
    return spend_dir() / f"{day}.jsonl"


def lock_path() -> Path:
    return spend_dir() / "ledger.lock"


@contextmanager
def locked(timeout: float = LOCK_TIMEOUT) -> Iterator[None]:
    """장부 잠금 — 프로세스 사이와 스레드 사이를 함께 막는다. 안에서 다시 `locked` 를 부르지 않는다(재진입 불가)."""
    spend_dir().mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(lock_path(), timeout=timeout):
        yield


# ── 정책 ────────────────────────────────────────────────────────────────
def _in_range(name: str, value: Any) -> bool:
    lo, hi = LIMITS[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    if name in ("reapprove_growth_percent", "approval_ttl_hours") and int(value) != value:
        return False
    return lo <= value <= hi


def _valid_decision_limit(amount: Any) -> bool:
    return _in_range("daily_cap_usd", amount) and usd_of(milli_floor(amount)) == amount


def load_policy() -> dict[str, Any]:
    """`config/spend_policy.json` — 없거나 깨지면 기본값이고, 칸 하나가 틀리면 그 칸만 기본값이다(깨진 파일이 상한을 키우지 않는다)."""
    out = dict(DEFAULT_POLICY)
    try:
        raw = json.loads(policy_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return out
    if not isinstance(raw, dict) or raw.get("schema") != POLICY_SCHEMA:
        return out
    for name in LIMITS:
        if name in raw and _in_range(name, raw[name]):
            out[name] = raw[name] if name == "daily_cap_usd" or name == "nebula_session_budget_usd" else int(raw[name])
    if raw.get("day_boundary") in BOUNDARIES:
        out["day_boundary"] = raw["day_boundary"]
    if _valid_decision_limit(raw.get(DECISION_CAP)):
        out[DECISION_CAP] = raw[DECISION_CAP]
    return out


def cap_milli(policy: Optional[dict[str, Any]] = None) -> int:
    return milli_floor((policy or load_policy())["daily_cap_usd"])


def validate_policy_update(body: Any, current: dict[str, Any]) -> dict[str, Any]:
    """`PUT /api/spend/policy` 의 본문 → 저장할 정책. 아는 칸만, 범위 안에서만(아니면 ValueError). 빠진 칸은 지금 값을 잇는다."""
    if not isinstance(body, dict) or not body:
        raise ValueError("Send a JSON object with the policy fields to change")
    unknown = set(body) - set(LIMITS) - {"day_boundary", DECISION_CAP}
    if unknown:
        raise ValueError("Unknown policy field: " + ", ".join(sorted(unknown)))
    out = dict(current)
    if DECISION_CAP in body:
        amount = body[DECISION_CAP]
        if not _valid_decision_limit(amount):
            raise ValueError("Set a daily limit from $0 to $1000 in steps of $0.001.")
        out[DECISION_CAP] = amount
    for name in LIMITS:
        if name in body:
            if not _in_range(name, body[name]):
                lo, hi = LIMITS[name]
                raise ValueError(f"{name} must be a number from {lo:g} to {hi:g}")
            out[name] = body[name] if name in ("daily_cap_usd", "nebula_session_budget_usd") else int(body[name])
    if "day_boundary" in body:
        if body["day_boundary"] not in BOUNDARIES:
            raise ValueError("day_boundary must be local or utc")
        out["day_boundary"] = body["day_boundary"]
    out["schema"] = POLICY_SCHEMA
    return out


# ── 접기 ────────────────────────────────────────────────────────────────
@dataclass
class _Appr:
    seen_reserve: bool = False
    hung: bool = False              # 이 날에 걸려 있다(reserve · rollover_in 뒤, rollover_out 전)
    R: int = 0
    M: int = 0                      # 처음 건 금액(첫 `reserve` 줄) - 요청이 몫을 쓰거나 날 넘김으로 옮겨 가도 변하지 않는다. 멱등한 되풀이가 같은 금액인지 가리는 기준
    released: bool = False
    settled: Optional[dict[str, Any]] = None
    order: int = -1                 # 이 파일에서 건 순서(클수록 늦게 건 것 — 상한을 낮출 때 늦은 것부터 덜어 낸다)
    out_to: str = ""


@dataclass
class _Req:
    approval_id: str
    b: int
    pair: str
    settled: bool = False
    c: int = 0
    returned: int = 0
    take: int = 0
    unknown: bool = False
    overrun: int = 0
    released: bool = False
    finish: str = ""
    usage: dict[str, Any] = field(default_factory=dict)


@dataclass
class DayState:
    day: str
    S: int = 0
    P: int = 0
    n: int = 0
    approvals: dict[str, _Appr] = field(default_factory=dict)
    requests: dict[str, _Req] = field(default_factory=dict)
    closed_pairs: set[str] = field(default_factory=set)
    decision_spent: int = 0
    decision_reserved: int = 0

    def appr(self, approval_id: str) -> _Appr:
        return self.approvals.setdefault(approval_id, _Appr())

    def live_total(self) -> int:
        return sum(a.R for a in self.approvals.values() if a.hung)

    def T(self) -> int:
        return self.S + self.P + self.live_total()

    def view(self) -> dict[str, int]:
        return {"S": self.S, "P": self.P, "live": self.live_total(), "T": self.T()}


def _int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, int(value))


def _apply(st: DayState, line: dict[str, Any]) -> None:
    kind = line.get("kind")
    aid = str(line.get("approval_id") or "")
    amount = _int(line.get("usd_milli"))
    st.n += 1
    if kind == "reserve":
        a = st.appr(aid)
        if a.seen_reserve or a.released:
            return                                        # 승인마다 예약은 한 번 — 둘째 줄은 세지 않는다(멱등). 닫힘 표지가 앞선 id 는 몫을 얻지 못한다(확인을 비껴 적힌 줄이 죽은 승인의 예산을 걸지 않게)
        a.seen_reserve, a.hung, a.R, a.M, a.order = True, True, amount, amount, st.n
    elif kind == "rollover_in":
        a = st.appr(aid)
        a.hung, a.R, a.order, a.out_to = True, amount, st.n, ""
    elif kind == "rollover_out":
        a = st.appr(aid)
        a.hung, a.R, a.out_to = False, 0, str(line.get("to_day") or "")
    elif kind == "shrink":
        a = st.appr(aid)
        a.R = max(0, a.R - amount)
    elif kind == "release":
        a = st.appr(aid)
        a.released, a.R = True, 0
    elif kind == "settle":
        st.appr(aid).settled = {k: line.get(k) for k in ("measured_usd_milli", "final_usd_milli", "cost_measured") if k in line}
    elif kind == "request.reserve":
        ref = str(line.get("request_ref") or "")
        if not ref or ref in st.requests:
            return
        st.requests[ref] = _Req(aid, amount, str(line.get("pair") or ""))
        a = st.appr(aid)
        if a.hung:
            a.R = max(0, a.R - amount)
        st.P += amount
        if aid == DECISION_BUDGET:
            st.decision_reserved += amount
    elif kind == "request.settle":
        ref = str(line.get("request_ref") or "")
        if not ref:
            return
        a = st.appr(aid)
        r = st.requests.get(ref)
        if r is None:                                     # 예약 줄이 없는 정산(비정상) — 쓴 것으로만 센다
            r = st.requests[ref] = _Req(aid, 0, "")
        elif r.settled:                                   # 같은 요청의 정산이 또 오면 마지막 줄이 이긴다 — 앞 효과를 되돌린다
            st.S -= r.c
            if aid == DECISION_BUDGET:
                st.decision_spent -= r.c
            if a.hung:
                a.R = max(0, a.R - r.returned) + r.take
        else:
            st.P -= r.b
            if aid == DECISION_BUDGET:
                st.decision_reserved -= r.b
        c, returned = amount, _int(line.get("returned_usd_milli"))
        r.settled, r.c, r.returned = True, c, returned
        r.unknown, r.released = bool(line.get("unknown")), bool(line.get("released"))
        r.finish = str(line.get("finish") or "")[:40]
        r.usage = line.get("usage") if isinstance(line.get("usage"), dict) else {}
        st.S += c
        if aid == DECISION_BUDGET:
            st.decision_spent += c
            if r.finish == "bound_exceeded":
                st.closed_pairs.add(r.pair)
        if a.hung:
            a.R += returned
        if c > r.b and not r.unknown and not r.released:  # 벤더가 상한을 어겼다 — 넘은 몫은 승인의 남은 몫에서 먼저 덜고, 그 짝을 그날 닫는다
            over = c - r.b
            r.overrun = over
            r.take = min(over, a.R) if a.hung else 0
            a.R -= r.take
            if r.pair:
                st.closed_pairs.add(r.pair)
        else:
            r.overrun = r.take = 0


# 날 파일별 증분 접기 — (읽은 바이트 수, 상태). 잠금 안에서만 쓴다(잠금이 프로세스 사이 · 스레드 사이를 모두 막는다).
_CACHE: dict[str, tuple[int, DayState]] = {}
_CACHE_LOCK = threading.RLock()


def reset_caches() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def load_day(day: str) -> DayState:
    """그날의 접은 상태. 새로 덧붙은 완결된 줄만 이어 접는다 — 개행 없이 끝난 끝줄(쓰다 끊긴 것)은 다음에 닫힐 때까지 읽지 않는다."""
    path = day_path(day)
    key = str(path)
    with _CACHE_LOCK:
        try:
            size = path.stat().st_size
        except OSError:
            _CACHE.pop(key, None)
            return DayState(day)
        offset, st = _CACHE.get(key, (0, None))
        if st is None or size < offset:
            offset, st = 0, DayState(day)
        if size > offset:
            with path.open("rb") as handle:
                handle.seek(offset)
                data = handle.read(size - offset)
            end = data.rfind(b"\n")
            if end >= 0:
                for raw in data[:end + 1].split(b"\n"):
                    if not raw.strip():
                        continue
                    try:
                        line = json.loads(raw)
                    except (ValueError, UnicodeDecodeError):
                        continue                          # 끊겼다 닫힌 줄 — 보내지 않은 요청의 줄이다(예약은 내구로 적은 뒤에 보낸다)
                    if isinstance(line, dict):
                        _apply(st, line)
                offset += end + 1
        _CACHE[key] = (offset, st)
        return st


def _follow(day: str, line: dict[str, Any], before: int, after: int) -> None:
    """방금 적은 줄을 접은 상태에 바로 얹는다 — 다시 읽어 접은 것과 같다. 파일을 다시 열면 Windows 에서 8ms 가 든다(백신이 방금 바뀐 파일을 여는 순간 훑는다). 그 앞까지 접어 둔 것이
    없거나 그사이 다른 스레드가 이미 읽어 접었으면(`peek_status`) 그대로 둔다."""
    key = str(day_path(day))
    with _CACHE_LOCK:
        offset, st = _CACHE.get(key, (0, None))
        if st is None and before == 0:
            st = DayState(day)
        if st is not None and offset == before:
            _apply(st, json.loads(json.dumps(line)))
            _CACHE[key] = (after, st)


def _append(day: str, kind: str, **fields: Any) -> None:
    """내구 덧붙이기 — 못 적으면 예외가 그대로 나가고 호출자는 보내지 않는다. 함께 판정하는 걸음(`_together`)의 줄은 파일에만 적고, 디스크까지 내리는 것은 그 묶음이 답하기 전에 한 번 한다."""
    line = {"ts": now().isoformat(timespec="milliseconds"), "kind": kind, **fields}
    if _batch is not None:
        _batch.write(day, line)
    else:
        atomic_io.append_jsonl(day_path(day), line, durable=True)


# ── 함께 기다리는 요청들 ─────────────────────────────────────────────────
#: 잠금 한 번에 판정하는 걸음의 상한 — 다른 프로세스와 정책 바꿈이 그사이에 들어온다
TOGETHER = 64
_queue: deque[tuple["Future[dict[str, Any]]", Callable[[dict[str, Any]], dict[str, Any]]]] = deque()
_door = threading.Lock()
_batch: Optional["_Batch"] = None       # 지금 묶음 — 장부 잠금을 쥔 스레드만 세우고 지운다. 다른 쓰기는 그 잠금 밖이라 이것을 보지 못한다


class _Batch:
    """잠금 한 번에 판정하는 걸음들이 적는 파일. 줄은 적는 대로 파일에 있어 다음 걸음이 읽는다."""

    def __init__(self) -> None:
        self.policy = load_policy()     # 이 잠금 안에서 읽은 것이라 묶음이 끝날 때까지 바뀌지 않는다 — 바꾸는 쪽도 같은 잠금을 쥔다(`set_policy`)
        self._tails: dict[str, atomic_io.JsonlTail] = {}
        self.days: set[str] = set()     # 지금 판정하는 걸음이 적은 날

    def write(self, day: str, line: dict[str, Any]) -> None:
        self.days.add(day)
        tail = self._tails.get(day)
        if tail is None:
            tail = self._tails[day] = atomic_io.JsonlTail(day_path(day))
        before = tail.size
        tail.write(line)
        _follow(day, line, before, tail.size)

    def sync(self) -> dict[str, Exception]:
        """디스크까지 내린다 — 못 내린 날과 그 까닭. 새 날부터다: 날 넘김은 새 날의 줄이 먼저 남아야 한다."""
        lost: dict[str, Exception] = {}
        for day in sorted(self._tails, reverse=True):
            try:
                self._tails[day].sync()
            except OSError as exc:
                lost[day] = exc
        return lost

    def close(self) -> None:
        for tail in self._tails.values():
            tail.close()


def _together(step: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """요청 층의 한 걸음(예약 · 정산)을 장부 잠금 안에서 판정한다. 이 프로세스에서 함께 기다리던 걸음들은 잠금 한 번과 디스크 쓰기 한 번을 나눠 쓴다(D851) — 일꾼 수백이 API 키로 일하면 걸음이
    1초에 수백인데, 저마다 잠금을 잡고 디스크를 기다리면 백 남짓에서 막힌다.

    판정은 걸음마다 따로다: 온 차례대로 하나씩, 앞 걸음이 적은 줄까지 읽고, 제 차례의 시각과 정책으로 잰다. **답은 그 줄이 디스크에 간 뒤에만 나간다** — 못 내렸으면 그 파일에 적은 걸음은
    모두 예외를 받아 아무도 보내지 않는다."""
    answer: Future[dict[str, Any]] = Future()
    _queue.append((answer, step))
    try:
        while not answer.done():
            if _door.acquire(timeout=LOCK_TIMEOUT):
                try:
                    if not answer.done():
                        _turn()
                finally:
                    _door.release()
            elif answer.cancel():
                raise TimeoutError("the spend ledger stayed busy")
    except BaseException:
        answer.cancel()             # 부른 쪽이 떠난 걸음을 나중에 다른 묶음이 적지 않게
        raise
    return answer.result()


def _turn() -> None:
    """줄 선 걸음들을 한 묶음 판정하고 답한다. `_door` 를 쥔 채 부른다."""
    global _batch
    steps = []
    while _queue and len(steps) < TOGETHER:
        answer, step = _queue.popleft()
        if answer.set_running_or_notify_cancel():
            steps.append((answer, step))
    judged: list[tuple[Future, Any, Optional[Exception], set[str]]] = []
    try:
        with locked():
            _batch = batch = _Batch()
            try:
                for answer, step in steps:
                    batch.days = set()
                    try:
                        judged.append((answer, step(batch.policy), None, batch.days))
                    except Exception as exc:  # noqa: BLE001 — 그 걸음의 실패다. 부른 쪽이 받는다
                        judged.append((answer, None, exc, batch.days))
                lost = batch.sync()
            finally:
                _batch = None
                batch.close()
    except BaseException as exc:                    # 잠금을 못 잡았다 — 아무도 판정받지 못했다
        for answer, _ in steps:
            answer.set_exception(exc if isinstance(exc, Exception) else OSError("the spend ledger was interrupted"))
        if not isinstance(exc, Exception):
            raise
        return
    for answer, got, wrong, days in judged:
        wrong = wrong or next((lost[day] for day in days if day in lost), None)
        if wrong is not None:
            answer.set_exception(wrong)
        else:
            answer.set_result(got)


def _days_between(since: Optional[str], today: str) -> list[str]:
    """`since` 부터 `today` 까지의 날짜(오름차순). 시작일을 모르면 `SCAN_DAYS` 만큼 거슬러 간다."""
    try:
        end = date.fromisoformat(today)
        start = date.fromisoformat(since) if since else end - timedelta(days=SCAN_DAYS - 1)
    except ValueError:
        return [today]
    start = max(min(start, end), end - timedelta(days=MAX_SCAN_DAYS))
    return [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]


# ── 승인의 상태 ─────────────────────────────────────────────────────────
def status(approval_id: str, *, since: Optional[str] = None, today: Optional[str] = None) -> dict[str, Any]:
    """접은 장부에서 본 이 승인의 상태. 잠금을 쥔 채 부른다.

    `state`: `released`(`release` 표지가 있다 — 남은 몫이 0 이었어도, 예약을 가진 적이 없어도: 닫는 쪽이 첫 예약보다 먼저 이겨 표지만 남긴 id 는 다시 몫을 얻지 못한다) ·
    `never_reserved`(`reserve` 줄도 표지도 없다) · `live`(예약이 있고 남은 몫이 있다) · `depleted`(예약이 있었고 `release` 는 없는데 남은 몫이 0 — 요청이 다 썼거나 상한 낮추기가
    덜었다). 첫 예약을 얻을 수 있는 것은 `never_reserved` 하나뿐이고, 회복 · 되돌림은 줄이 있었다는 사실이나 `R_a = 0` 이 아니라 이 상태로 판정한다. `home` 은 지금 걸려 있는 날(없으면 None)이다.
    `reserved_milli` 는 **처음 건 금액**(첫 `reserve` 줄, 없으면 0)이다 - `R` 과 달리 요청이 몫을 쓰거나 날 넘김이 있어도 변하지 않는다. 같은 승인의 둘째 `reserve` 가 같은 금액인지 가리는 기준이다."""
    today = today or day_of(now(), load_policy()["day_boundary"])
    has_reserve = has_release = False
    reserved_milli = 0
    home: Optional[str] = None
    remaining = 0
    reserved_day: Optional[str] = None
    settled: Optional[dict[str, Any]] = None
    for day in _days_between(since, today):
        a = load_day(day).approvals.get(approval_id)
        if a is None:
            continue
        if a.seen_reserve and not has_reserve:
            has_reserve, reserved_day, reserved_milli = True, day, a.M
        has_release = has_release or a.released
        settled = a.settled or settled
        if a.hung:
            home, remaining = day, a.R
    if has_release:
        state = "released"
    elif not has_reserve:
        state = "never_reserved"
    elif remaining > 0:
        state = "live"
    else:
        state = "depleted"
    return {"state": state, "home": home, "R": remaining if state == "live" else 0, "has_reserve": has_reserve,
            "has_release": has_release, "reserved_day": reserved_day, "reserved_milli": reserved_milli, "settled": settled}


def peek_status(approval_id: str, *, since: Optional[str] = None) -> dict[str, Any]:
    """`status` 를 장부 잠금 없이 읽는다 — 완결된 줄만 접으므로 읽기에는 잠금이 필요 없다(쓰기 판정은 늘 `locked()` 안이다). 이벤트 루프 위의 확인용이다."""
    with _CACHE_LOCK:
        return status(approval_id, since=since)


def approval_spend(approval_id: str, *, since: Optional[str] = None, today: Optional[str] = None) -> dict[str, int]:
    """이 승인의 요청 층 합 — 정산된 몫 · 진행 중(정산 줄이 없는 것, 보낸 뒤 끊긴 것 포함) · 요청 수 · 사용량을 몰라 예약액으로 센 수. 잠금을 쥔 채 부른다."""
    today = today or day_of(now(), load_policy()["day_boundary"])
    settled = inflight = count = unknown = 0
    for day in _days_between(since, today):
        for r in load_day(day).requests.values():
            if r.approval_id != approval_id:
                continue
            count += 1
            if r.settled:
                settled += r.c
                unknown += 1 if r.unknown else 0
            else:
                inflight += r.b
    return {"settled": settled, "inflight": inflight, "requests": count, "unknown": unknown, "spent": settled + inflight}


# ── 승인 층 ─────────────────────────────────────────────────────────────
def approve_reserve(approval_id: str, usd_milli: int, *, since: Optional[str] = None, deadline: Optional[datetime] = None) -> dict[str, Any]:
    """승인의 최대 지출 전부를 오늘 장부에 건다(`R_a = M_a`). 이미 그 승인의 `reserve` 줄이 있으면 아무것도 쓰지 않는다(멱등). 오늘 합계 `T(d) + M_a` 가 상한을
    넘으면 쓰지 않고 `daily_cap_reached` 다 — 승인이 있어도 거부.

    **닫힌 승인은 몫을 얻지 못한다**(`approval_closed`) — `release` 표지가 있으면(예약을 가진 적이 없어도) 쓰지 않는다. 닫는 쪽(`close_approval`)은 승인 파일을 닫기 **전에** 이 잠금 안에서 표지를
    적으므로, 확인과 첫 예약 사이에 철회 · 거절 · 기한 닫힘이 끼어들어도 둘 중 하나가 이긴다: 닫힘이 먼저면 여기서 거절되고, 예약이 먼저면 닫힘이 그 예약을 푼다(PR #158 리뷰 3회차 P0).
    `deadline` 은 호출자가 승인 파일에서 읽은 기한이다 - **이 잠금 안에서, 날 · 상한을 재는 같은 시각으로** 잰다(`approval_expired`). 파일 잠금이나 이 잠금을 기다리는 사이에 지난 기한 뒤로는
    처음 건지 못한다. 이미 건 예약의 멱등한 되풀이는 기한을 다시 묻지 않는다.

    **멱등한 되풀이는 같은 금액일 때만이다**(PR #158 4회차 P1). 이미 걸린 예약과 **다른 금액**이면 아무것도 쓰지 않고 `reservation_differs` 와 걸린 금액(`reserved_usd_milli`)을 돌려준다 -
    금액을 대조하지 않고 성공시키면 호출자는 자기가 고른 금액이 걸렸다고 믿는데 장부에는 먼저 온 쪽의 금액이 남아, 요청 층(`R_a`)이 승인 파일에 적힌 최대와 다른 몫으로 돈을 보낸다.
    비교 기준은 남은 몫(`R`)이 아니라 처음 건 금액이다(`status` 의 `reserved_milli`). 닫힘이 먼저다 - 닫힌 승인은 어떤 금액이든 `approval_closed` 다."""
    with locked():
        moment = now()
        policy = load_policy()
        today = day_of(moment, policy["day_boundary"])
        st = status(approval_id, since=since, today=today)
        if st["has_release"]:
            return {"ok": False, "code": "approval_closed", "state": st["state"]}
        if st["has_reserve"]:
            if st["reserved_milli"] != int(usd_milli):
                return {"ok": False, "code": "reservation_differs", "reserved_usd_milli": st["reserved_milli"], "state": st["state"], "day": st["reserved_day"]}
            return {"ok": True, "already": True, "state": st["state"], "day": st["reserved_day"]}
        if deadline is not None and moment >= deadline:
            return {"ok": False, "code": "approval_expired"}
        cap = cap_milli(policy)
        ds = load_day(today)
        if ds.T() + usd_milli > cap:
            return {"ok": False, "code": "daily_cap_reached", "cap": cap, "T": ds.T(), "day": today}
        _append(today, "reserve", approval_id=approval_id, usd_milli=int(usd_milli))
        return {"ok": True, "already": False, "state": "live", "day": today}


def release_approval(approval_id: str, *, since: Optional[str] = None) -> dict[str, Any]:
    """남은 몫을 풀고 이 id 를 닫는다 — 접은 장부에서 이미 `released` 일 때만 아무것도 쓰지 않는다. 남은 몫이 0 이어도(상한 낮추기가 0 으로 덜었어도) 적는다: 이 줄이 되돌림의
    내구 표지다. **예약을 가진 적이 없는 승인도 표지를 적는다**(풀 몫은 0) - 안 적으면 닫는 쪽이 `never_reserved` 를 확인하고 승인 파일을 닫기 전에 끼어든 첫 예약이 닫힌 승인에 살아 있는
    예산을 걸고 요청이 나간다(PR #158 리뷰 3회차 P0). 표지가 앞선 id 는 첫 예약도 얻지 못한다(`approve_reserve`)."""
    with locked():
        policy = load_policy()
        today = day_of(now(), policy["day_boundary"])
        st = status(approval_id, since=since, today=today)
        if st["has_release"]:
            return {"written": False, "state": "released"}
        _append(st["home"] or st["reserved_day"] or today, "release", approval_id=approval_id, usd_milli=st["R"])
        return {"written": True, "state": "released", "freed": st["R"], "reserved": st["has_reserve"]}


def settle_approval(approval_id: str, *, final_milli: int, measured_milli: int, cost_measured: bool,
                    since: Optional[str] = None) -> dict[str, Any]:
    """승인을 마무리한다 — 요청 층 정산의 합을 `final` 로 적고 남은 몫을 돌려준다(`settle` 뒤 `release`). 이미 마무리된 승인은 다시 쓰지 않는다."""
    with locked():
        st = status(approval_id, since=since)
        if not st["has_reserve"]:
            # 정산할 것은 없지만 이 id 는 끝났다 - 승인 파일이 끝 상태가 되기 전에는 늘 장부에 닫힘 표지가 앞선다(`release_approval`). 뒤늦은 첫 예약이 끝난 승인에 걸리지 않게
            closed = not st["has_release"]
            if closed:
                _append(day_of(now(), load_policy()["day_boundary"]), "release", approval_id=approval_id, usd_milli=0)
            return {"written": False, "state": "never_reserved", "closed": closed}
        day = st["home"] or st["reserved_day"]
        if st["settled"] is None:
            _append(day, "settle", approval_id=approval_id, measured_usd_milli=int(measured_milli),
                    final_usd_milli=int(final_milli), cost_measured=bool(cost_measured))
        freed = 0
        if not st["has_release"]:
            _append(day, "release", approval_id=approval_id, usd_milli=st["R"])
            freed = st["R"]
        return {"written": True, "freed": freed}


# ── 요청 층 ─────────────────────────────────────────────────────────────
def reserve_decision(usd_milli: int, request_ref: str, pair_key: str) -> dict[str, Any]:
    """사람이 정한 하루 한도 안에서 한 요청만 잡는다. 다른 승인에 묶인 몫까지 뺀 T 를 본다."""
    def judge(policy):
        limit = milli_floor(policy[DECISION_CAP])
        if not limit:
            return {"code": "decision_limit_required"}
        day = day_of(now(), policy["day_boundary"])
        ds = load_day(day)
        if pair_key in ds.closed_pairs or usd_milli <= 0:
            return {"code": "cost_bound_unavailable"}
        if ds.decision_spent + ds.decision_reserved + usd_milli > limit:
            return {"code": "decision_daily_limit_reached"}
        if ds.T() + usd_milli > cap_milli(policy):
            return {"code": "daily_cap_reached"}
        _append(day, "request.reserve", approval_id=DECISION_BUDGET, request_ref=request_ref,
                usd_milli=usd_milli, pair=pair_key)
        return {"day": day}

    return _together(judge)


def request_reserve(approval_id: str, usd_milli: int, request_ref: str, pair_key: str, *,
                    since: Optional[str] = None, deadline: Optional[datetime] = None) -> dict[str, Any]:
    """요청 하나의 예약 — 보내기 전에 부른다. 둘을 잰다: (1) `b <= R_a` (2) `S(d) + P(d) + b <= C`(지금의 상한, 이 잠금 안에서 읽은 것).
    하루 장부의 남은 몫 `C - T(d)` 와는 견주지 않는다 — 승인의 몫은 이미 `T(d)` 안에 있다(견주면 하루 상한을 통째로 승인한 run 의 첫 요청부터 거절된다).
    승인이 걸린 날보다 뒤의 날에 처음 온 요청은 먼저 날 넘김이다 — `T(e) + R_a <= C` 이면 `rollover_in` 을 먼저 적고 `rollover_out` 을 적어 새 날에 걸고,
    아니면 보내지 않고 `day_changed` 다. 성공하면 `request.reserve` 줄이 적힌 것이 곧 "보냄" 이다.

    `deadline` 은 호출자가 승인 파일에서 읽은 기한이다(`spend_gate.deadline_of` - 기한이 걸리지 않은 승인이면 None). **이 잠금 안에서, 날 · 상한을 재는 같은 시각으로** 잰다 -
    잠금 밖에서 먼저 재면 잠금을 기다리는 사이에 기한이 지나도 그 뒤의 예약 줄이 적힌다(2회차 리뷰 P0). 기한을 넘겼으면 줄을 쓰지 않고 `approval_expired` 다. 이미 예약 줄이 적힌
    요청의 정산은 기한과 상관없다(`request_settle` 는 이 인자를 모른다)."""
    return _together(lambda policy: _judge_reserve(policy, approval_id, usd_milli, request_ref, pair_key, since, deadline))


def _judge_reserve(policy: dict[str, Any], approval_id: str, usd_milli: int, request_ref: str, pair_key: str, since: Optional[str],
                   deadline: Optional[datetime]) -> dict[str, Any]:
    """`request_reserve` 의 판정 — 장부 잠금 안에서, 그 잠금 안에서 읽은 정책으로 부른다."""
    moment = now()
    if deadline is not None and moment >= deadline:
        return {"ok": False, "code": "approval_expired"}
    today = day_of(moment, policy["day_boundary"])
    cap = cap_milli(policy)
    st = status(approval_id, since=since, today=today)
    if st["state"] in ("never_reserved", "released"):
        return {"ok": False, "code": "approval_not_live", "state": st["state"]}
    if st["state"] == "depleted" or st["R"] <= 0:
        return {"ok": False, "code": "approval_exhausted", "R": 0}
    home, remaining = st["home"], st["R"]
    day = home
    if home < today:
        if load_day(today).T() + remaining > cap:
            return {"ok": False, "code": "day_changed", "R": remaining, "home": home}
        _append(today, "rollover_in", approval_id=approval_id, from_day=home, usd_milli=remaining)    # 먼저 새 날에 건다 — 사이에서 끊기면 더 세는 쪽으로 틀린다
        _append(home, "rollover_out", approval_id=approval_id, to_day=today, usd_milli=remaining)
        day = today
    ds = load_day(day)
    if pair_key and pair_key in ds.closed_pairs:
        return {"ok": False, "code": "pair_closed", "day": day}
    if usd_milli > remaining:
        return {"ok": False, "code": "approval_exhausted", "R": remaining, "b": usd_milli}
    if ds.S + ds.P + usd_milli > cap:
        return {"ok": False, "code": "daily_cap", "cap": cap, "S": ds.S, "P": ds.P, "b": usd_milli}
    _append(day, "request.reserve", approval_id=approval_id, request_ref=request_ref, usd_milli=int(usd_milli), pair=pair_key)
    return {"ok": True, "day": day, "R": remaining - usd_milli}


def _returnable(ds: DayState, approval_id: str, b: int, c: int, cap: int) -> int:
    """정산이 승인의 남은 몫으로 돌려줄 몫 `x = min(r, max(0, C - (T(d) - r)))`, `r = b - c`(T(d) 는 정산 전의 합계). 승인이 그날에 걸려 있지 않으면(날을 넘겼거나
    마무리됐다) 돌려줄 곳이 없으므로 0 이다 — 나머지는 푼다."""
    a = ds.approvals.get(approval_id)
    if a is None or not a.hung or a.released:
        return 0
    r = max(0, b - c)
    return min(r, max(0, cap - (ds.T() - r)))


def request_settle(approval_id: str, request_ref: str, day: str, *, usd_milli: Optional[int], finish: str = "",
                   usage: Optional[dict[str, Any]] = None, released: bool = False) -> dict[str, Any]:
    """요청 하나의 정산 — `usd_milli` 가 None 이면 사용량을 모르는 것이라 예약액을 쓴 것으로 센다(보낸 뒤 시간 초과 · 연결 끊김도 같다). `released` 는 보내기 전에 실패한
    요청의 반환이다(쓴 몫 0). 요청은 보낸(예약 줄이 적힌) 날 `day` 에 정산한다 — 그 사이 날이 넘어갔어도 `b - c` 는 승인으로 돌아오지 않는다(걸린 날이 달라졌다)."""
    return _together(lambda policy: _judge_settle(policy, approval_id, request_ref, day, usd_milli, finish, usage, released))


def _judge_settle(policy: dict[str, Any], approval_id: str, request_ref: str, day: str, usd_milli: Optional[int], finish: str,
                  usage: Optional[dict[str, Any]], released: bool) -> dict[str, Any]:
    """`request_settle` 의 판정 — 장부 잠금 안에서, 그 잠금 안에서 읽은 정책으로 부른다."""
    cap = cap_milli(policy)
    ds = load_day(day)
    req = ds.requests.get(request_ref)
    b = req.b if req is not None else 0
    unknown = usd_milli is None and not released
    c = 0 if released else (b if usd_milli is None else max(0, int(usd_milli)))
    returned = _returnable(ds, approval_id, b, c, cap) if c <= b else 0
    line: dict[str, Any] = {"approval_id": approval_id, "request_ref": request_ref, "usd_milli": c, "unknown": unknown,
                            "returned_usd_milli": returned, "finish": str(finish or "")[:40], "usage": usage or {}}
    if released:
        line["released"] = True
    over = max(0, c - b)
    _append(day, "request.settle", **line)
    return {"ok": True, "c": c, "b": b, "returned": returned, "overrun": over if not unknown and not released else 0,
            "unknown": unknown}


def request_view(request_ref: str, day: str) -> Optional[dict[str, Any]]:
    """한 요청의 접은 모양 — 측정 모드가 정산 줄의 끝 사유 · 사용량을 읽는다."""
    with locked():
        r = load_day(day).requests.get(request_ref)
        if r is None:
            return None
        return {"approval_id": r.approval_id, "b": r.b, "settled": r.settled, "c": r.c, "unknown": r.unknown, "released": r.released,
                "finish": r.finish, "usage": dict(r.usage), "overrun": r.overrun}


# ── 정책 바꿈 ───────────────────────────────────────────────────────────
def shrink_plan(new_cap: int, *, day: Optional[str] = None) -> list[dict[str, Any]]:
    """상한을 `new_cap` 으로 낮출 때 오늘 걸린 살아 있는 승인의 남은 몫을 늦게 건 것부터 덜어 낼 계획 — 화면의 확인 창이 쓴다. 잠금을 쥔 채 부른다."""
    policy = load_policy()
    day = day or day_of(now(), policy["day_boundary"])
    ds = load_day(day)
    excess = ds.T() - new_cap
    plan: list[dict[str, Any]] = []
    for aid, a in sorted(((k, v) for k, v in ds.approvals.items() if v.hung and v.R > 0), key=lambda kv: -kv[1].order):
        if excess <= 0:
            break
        y = min(a.R, excess)
        plan.append({"approval_id": aid, "usd_milli": y, "from": a.R})
        excess -= y
    return plan


def preview_policy_change(update: Any) -> dict[str, Any]:
    """정책을 바꿀 때 줄어들 승인의 수와 몫 — 쓰지 않는다."""
    with locked():
        current = load_policy()
        new = validate_policy_update(update, current)
        old_cap, new_cap = cap_milli(current), cap_milli(new)
        plan = shrink_plan(new_cap) if new_cap < old_cap else []
        return {"policy": new, "cap_usd_milli": new_cap, "was_usd_milli": old_cap, "shrinks": plan,
                "shrunk_usd_milli": sum(p["usd_milli"] for p in plan)}


def set_policy(update: Any) -> dict[str, Any]:
    """정책을 바꾼다 — 상한 바꿈은 장부 전이다. 올리기는 줄이 없고(살아 있는 몫은 그대로, 늘어난 틈은 다음 승인부터), 낮추기는 `T(d) - C'` 가 0 보다 클 때 오늘 걸린
    살아 있는 승인의 남은 몫을 늦게 건 것부터 `shrink` 로 덜어 낸다. 감소는 거절하지 않는다 — 이미 나간 몫은 되돌릴 수 없고, 그것이 `C'` 보다 크면 그날의 남은 몫은 모두 0 이
    되며 요청 검사의 둘째 조건이 그날의 전송을 모두 막는다. `shrink` 줄을 먼저 적고 정책 파일을 쓴다 — 사이에서 끊기면 남은 몫만 줄어 있고 상한은 옛 값이라 덜 쓰는 쪽으로
    틀린다(PUT 은 성공을 돌려주지 않았으니 사람이 다시 누른다)."""
    with locked():
        current = load_policy()
        new = validate_policy_update(update, current)
        old_cap, new_cap = cap_milli(current), cap_milli(new)
        today = day_of(now(), current["day_boundary"])
        written: list[dict[str, Any]] = []
        if new_cap < old_cap:
            for step in shrink_plan(new_cap, day=today):
                _append(today, "shrink", approval_id=step["approval_id"], usd_milli=step["usd_milli"], cap_usd_milli=new_cap)
                written.append(step)
        atomic_io.write_json(policy_path(), new)
        return {"policy": new, "cap_usd_milli": new_cap, "was_usd_milli": old_cap, "shrinks": written,
                "shrunk_usd_milli": sum(s["usd_milli"] for s in written)}


# ── 읽기 ────────────────────────────────────────────────────────────────
def today_summary() -> dict[str, Any]:
    """`GET /api/spend/today` 의 몸 — `spent` 는 오늘 정산된 몫, `reserved` 는 `T(d) - spent` 다."""
    with locked():
        policy = load_policy()
        day = day_of(now(), policy["day_boundary"])
        ds = load_day(day)
        cap = cap_milli(policy)
        decisions = {"limit_usd": policy[DECISION_CAP], "spent_usd": usd_of(ds.decision_spent),
                     "reserved_usd": usd_of(ds.decision_reserved)}
        return {"day": day, "decisions": decisions, "cap_usd_milli": cap, "spent_usd_milli": ds.S, "reserved_usd_milli": ds.T() - ds.S,
                "remaining_usd_milli": max(0, cap - ds.T()), "cap_usd": usd_of(cap), "spent_usd": usd_of(ds.S),
                "reserved_usd": usd_of(ds.T() - ds.S), "remaining_usd": usd_of(max(0, cap - ds.T()))}
