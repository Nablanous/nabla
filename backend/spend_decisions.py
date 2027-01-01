"""D921. 브라우저에서 정한 공통 하루 한도와 전체 장부의 잔액을 한 잠금 안에서 확인한다."""
from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from backend import spend_ledger
from backend.decision_providers import Provider
from backend.decision_tools import Failure

_ERRORS = {
    "decision_limit_required": "Set a daily limit for Decision APIs in Settings before using this tool.",
    "decision_daily_limit_reached": "Today's shared Decision API limit cannot cover this request. Try again tomorrow.",
    "daily_cap_reached": "Nabla's daily cap cannot cover this request. Try again tomorrow.",
    "cost_bound_unavailable": "This provider's cost could not be bounded. Decision calls to it are paused for today.",
}


@dataclass(frozen=True)
class Reservation:
    provider: Provider
    reference: str
    day: str
    bound: int

    def settle(self, tokens: int | None, *, released: bool = False) -> None:
        exceeded = tokens is not None and tokens > self.bound
        try:
            spend_ledger.request_settle(spend_ledger.DECISION_BUDGET, self.reference, self.day,
                                        usd_milli=self.provider.cost(tokens) if tokens else None, released=released,
                                        finish="bound_exceeded" if exceeded else "",
                                        usage={"input_tokens": tokens} if tokens else {})
        except (OSError, TimeoutError, ValueError):
            # 기록하지 못한 예약은 진행 중으로 남아 계속 상한에 든다.
            raise Failure("ledger_unavailable", "Could not record the decision cost.", 503) from None


def require_limit() -> None:
    # 꺼져 있으면 키를 찾기 전에 설정을 안내한다. 전송 여부는 장부 잠금 안에서 다시 판정한다.
    if not spend_ledger.load_policy()[spend_ledger.DECISION_CAP]:
        raise Failure("decision_limit_required", _ERRORS["decision_limit_required"], 409)


def reserve_decision_cost(provider: Provider, body: bytes, options: int) -> Reservation:
    # 글 하나와 질문 하나만 보낸다. UTF-8 본문 바이트에 내부 서식과 선택지별 답 자리 여유를 더한다.
    # 공급자가 이보다 많이 보고하면 실제 사용량으로 정산하고 그날 그 짝을 닫는다.
    bound = min(provider.window, len(body) + 4096 + 256 * options)
    ref = uuid4().hex
    try:
        held = spend_ledger.reserve_decision(provider.cost(bound), ref, f"decision|{provider.name}|{provider.model}")
    except (OSError, TimeoutError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        raise Failure("ledger_unavailable", "Could not verify the decision budget.", 503) from None
    if "code" in held:
        raise Failure(held["code"], _ERRORS[held["code"]], 409)
    return Reservation(provider, ref, held["day"], bound)
