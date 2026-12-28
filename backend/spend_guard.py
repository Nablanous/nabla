"""유료 요청마다의 예약 훅 — 보내기 전에 최악 비용을 예약하고 응답 뒤 실제 사용량으로 정산한다 (Nebula N1 design §6.4 요청 층, #122 CG7 과 한 벌).

공개 이름은 셋이다 — `Guard.reserve(body) -> Reservation | Denied` · `Reservation.settle(usage, finish)` · `Reservation.release()`. 내부판(#122)의 장부도 이 훅 뒤에 걸린다(이름 · 꼴은
그대로, 안에 Lab 낱말 없음). 어댑터는 노드 명세의 비공개 칸 `_spend_guard` 로 훅을 받는다(러너가 `_approval_request` 를 건네는 것과 같은 길) — 어댑터 공장을 감싸지 않는다.
훅이 없으면 어댑터는 지금과 **바이트로 같은** 요청을 보낸다(출력 상한도 싣지 않는다).

예약액 = (입력 토큰 상한 × 입력 단가 + 요청에 **실제로 싣는** 출력 토큰 상한 × 출력 단가) × max(1, 선언된 피크 배수). 입력 토큰 상한은 직렬화한 요청 본문의 바이트 수에 메시지당
고정 여유를 더한 값이다(토큰은 최소 한 바이트다). 캐시 할인은 상한에 쓰지 않는다. 단가는 정산이 고를 수 있는 가장 비싼 값이다(`pricing.bound_rates`) - 지금의 날짜 단계와 하루 안에
시작하는 단계, 입력 상한이 닿을 수 있는 긴 프롬프트 구간 가운데 최댓값이다(정산은 실제 길이로, 그리고 보낸 때와 끝난 때 가운데 비싼 쪽으로 그 가운데 하나를 고른다). 검사는 둘이다
(`spend_ledger.request_reserve`): 그 승인의 남은 몫 `R_a` 와 그날 정산 + 진행 중 + 이 요청이 지금의 하루 상한 이하여야 한다. 예약 줄이 내구로 적히는 순간이 "보냄" 이고(보냄의 경계)
어댑터는 그 뒤 다시 재지 않고 보낸다.

정산은 어댑터가 응답을 D116 의 실패로 바꾸기 **전에** 전송 자리에서 한다 — 벤더가 보고한 원시 토큰 칸과 끝 사유를 그대로 받으므로 출력 상한에서 끊긴 응답도 실제 사용량으로 정산되고
(측정 모드가 그 값을 읽는다), 사용량을 못 읽은 응답 · 보낸 뒤 시간 초과 · 연결 끊김은 예약액을 쓴 것으로 센다. **입력 · 출력 칸이 둘 다 유효하지 않은 사용량과 끝까지 읽지 못한 스트림도 모름이다** -
없는 쪽을 0 으로 채워 정산하면 그 몫이 승인으로 돌아가 같은 응답이 되풀이될수록 하드 상한을 넘겨 보내게 된다. 보내기 전에 실패한 요청만 `release()` 로 돌려준다. 실제가 예약을 넘으면
(벤더가 출력 상한을 어김 · 단가표가 틀림) 실제 값을 적고 그 짝을 그날 닫고 감사를 남긴다 — 보장이 아니라 마지막 경보다. 기한이 지난 대화 승인은 요청마다의 예약에서도 거절한다(`Guard.reserve`) -
기한은 장부 잠금 안에서 예약과 같은 시각으로 잰다(잠금을 기다리는 사이 지난 기한 뒤로는 예약하지 않는다).
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from backend import harness_acp, pricing, spend_gate, spend_ledger, storage

_log = logging.getLogger("nabla.spend")

#: 메시지 하나가 본문의 글자 밖에서 더하는 토큰의 여유(역할 표지 · 대화 틀) — 본문 바이트 수에 더한다
SLACK_PER_MESSAGE = 16
#: 요청 하나의 고정 여유(시스템 틀 · 도구 선언의 틀)
SLACK_FIXED = 64


def _images_apart(body: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """(그림의 바이트를 비운 본문 사본, 그림 수) — 실린 그림(D585: `image_url` 의 data URL · `image` 블록의 base64)은 바이트 수가 아니라 장당 상한
    (`inline_images.tokens_per_image` — 그 끝점이 밝힌 값, 없으면 공용 상한)으로 잰다. base64 를 글처럼 재면 1MB 그림 하나가 130만 토큰이라 하루 상한에 걸린다.
    그림이 없으면 본문 그대로다."""
    messages = body.get("messages")
    if not isinstance(messages, list):
        return body, 0
    count = 0
    out: list[Any] = []
    for m in messages:
        parts = m.get("content") if isinstance(m, dict) else None
        if not isinstance(parts, list):
            out.append(m)
            continue
        kept, seen = _parts_apart(parts)
        count += seen
        out.append({**m, "content": kept})
    return ({**body, "messages": out}, count) if count else (body, 0)


def _parts_apart(parts: list[Any]) -> tuple[list[Any], int]:
    """블록 목록에서 그림의 바이트를 비운다 - 도구의 결과(`tool_result`) 안에 든 그림도 같다(D880, 에이전트가 읽은 그림 파일이 거기 실린다). 비우는 것은 그림의 자료뿐이고,
    그 블록의 나머지 칸은 글로 센다."""
    kept: list[Any] = []
    count = 0
    for part in parts:
        kind = part.get("type") if isinstance(part, dict) else None
        if kind in ("image_url", "image"):
            count += 1
            source = part.get("source")
            if kind == "image_url":                          # 자료가 든 칸은 종류마다 하나다 - 다른 종류의 칸 이름을 빌린 글은 센다
                kept.append({name: value for name, value in part.items() if name != "image_url"})
            else:
                kept.append({**part, "source": {**source, "data": ""}} if isinstance(source, dict) else part)
        elif kind == "tool_result" and isinstance(part.get("content"), list):
            inner, seen = _parts_apart(part["content"])
            count += seen
            kept.append({**part, "content": inner})
        else:
            kept.append(part)
    return kept, count

# 벤더가 보고한 사용량 칸 가운데 장부에 적는 것(숫자만). 그 밖의 칸은 적지 않는다 — 장부는 본문을 싣지 않는다.
USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens", "prompt_cache_hit_tokens", "cached_tokens", "reasoning_tokens",
                "input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
#: Anthropic 형식에서 `input_tokens` 와 따로 와서 입력에 더하는 칸
_ADDED_INPUT = ("cache_creation_input_tokens", "cache_read_input_tokens")
#: 벤더가 과금하는 출력 토큰 칸(추론 토큰 포함) — 측정 결과 행에 이름을 적는다
BILLED_OUTPUT_FIELD = {"openai_compat": "completion_tokens", "anthropic": "output_tokens"}


def _int(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def flatten_usage(raw: Any) -> dict[str, int]:
    """벤더의 `usage` 객체 → 알려진 숫자 칸만 평평하게(`prompt_tokens_details.cached_tokens` 같은 안쪽 칸 포함). 장부에 적는 꼴이다.

    입력에 더하는 캐시 칸이 있는데 토큰 수가 아니면(`"500000"` · `500000.0` · -1) 전체를 모름으로 둔다 - 그 칸만 빼면 0 으로 읽혀 그만큼 적게 정산한다. null 은 없는 것이다."""
    if not isinstance(raw, dict) or any(raw.get(key) is not None and _int(raw[key]) is None for key in _ADDED_INPUT):
        return {}
    out: dict[str, int] = {}
    for key in USAGE_FIELDS:
        if _int(raw.get(key)) is not None:
            out[key] = raw[key]
    for inner in ("prompt_tokens_details", "completion_tokens_details"):
        sub = raw.get(inner)
        if isinstance(sub, dict):
            for key in ("cached_tokens", "reasoning_tokens"):
                if _int(sub.get(key)) is not None and key not in out:
                    out[key] = sub[key]
    return out


def tokens_of(fmt: str, usage: dict[str, int]) -> Optional[dict[str, int]]:
    """평평한 사용량 → 단가 계산에 쓰는 `{input, output, cached}`. **입력 · 출력 칸이 둘 다 유효한 정수로 있을 때만** 값이다 - 한쪽이라도 없거나 틀리면 None(= 사용량을 모른다 → 예약액을
    쓴 것으로 센다). 없는 쪽을 0 으로 채우지 않는다: 출력이 빠진 `usage` 를 입력만으로 정산하면 출력 예약이 승인으로 돌아가고, 같은 응답이 되풀이될수록 하드 상한을 넘겨 보내게 된다.
    입력이 0 인 응답도 모름이다(요청은 늘 한 토큰 이상을 보낸다). `input` 은 캐시 포함 총 입력이다(`pricing` 의 규약)."""
    if fmt == "anthropic":
        if "input_tokens" not in usage or "output_tokens" not in usage:
            return None
        cached = usage.get("cache_read_input_tokens", 0)
        total_in = usage["input_tokens"] + usage.get("cache_creation_input_tokens", 0) + cached
        if total_in <= 0:
            return None
        return {"input": total_in, "output": usage["output_tokens"], "cached": cached}
    if "prompt_tokens" not in usage or "completion_tokens" not in usage or usage["prompt_tokens"] <= 0:
        return None
    return {"input": usage["prompt_tokens"], "output": usage["completion_tokens"],
            "cached": usage.get("prompt_cache_hit_tokens") or usage.get("cached_tokens") or 0}


@dataclass
class Denied:
    """보내지 않는다. `error` 는 호출을 끝내는 오류 문장이다 — 고정 접두 `api: spend limit reached` 로 시작하거나(예산 · 하루 상한) `needs_cost_approval`(날을 넘긴 승인이 새 날에
    들어가지 않았다)이다. 상태 어휘는 늘리지 않는다(불변식 6) — 어댑터는 이것을 `ok=False` 결과의 `error` 로만 돌려준다."""
    code: str
    error: str
    reason: str = ""


_DENY = {
    "approval_exhausted": "the approved budget is used up",
    "daily_cap": "the daily spend cap is reached",
    "approval_not_live": "the cost approval is no longer active",
    "approval_expired": "the cost approval has expired",
    "pair_closed": "this model is closed for today after a billing overrun",
    "ledger_unavailable": "the spend ledger could not be written",
    "output_cap_missing": "the request carries no output cap",
}


def denial(code: str, extra: str = "") -> Denied:
    if code == "day_changed":
        return Denied(code, f"{spend_gate.NEEDS_COST_APPROVAL}: day_changed", "day_changed")
    reason = _DENY.get(code, "the spend gate refused this request")
    return Denied(code, f"{spend_gate.SPEND_LIMIT_PREFIX} ({reason}{extra})", reason)


@dataclass
class Reservation:
    """보낸(예약 줄이 적힌) 요청 하나. `settle` 이나 `release` 중 하나를 한 번 부른다 — 두 번째는 아무것도 하지 않는다."""
    guard: "Guard"
    request_ref: str
    day: str
    usd_milli: int
    at: datetime = field(default_factory=lambda: spend_ledger.now())      # 예약한(= 보낸) 시각
    done: bool = False
    result: dict[str, Any] = field(default_factory=dict)

    def settle(self, usage: Any = None, finish: Optional[str] = None) -> dict[str, Any]:
        """응답이 왔다 — 벤더의 원시 `usage`(없거나 읽을 수 없으면 None = 모름)와 끝 사유로 정산한다. 모르면 예약액을 쓴 것으로 센다. 장부에 못 쓰면 예외 없이
        `{"ok": False}` 를 돌려준다(응답은 이미 왔다 — 예약은 장부에 진행 중으로 남아 쓴 것으로 센다)."""
        if self.done:
            return self.result
        self.done = True
        flat = flatten_usage(usage)
        tokens = tokens_of(self.guard.fmt, flat)
        milli: Optional[int] = None
        if tokens is not None:
            # 시간대 요금의 경계를 넘긴 요청은 보낸 때와 끝난 때 가운데 비싼 쪽으로 센다 - 어느 쪽으로 받는지 밝히지 않는 벤더가 있다(DeepSeek)
            costs = [pricing.cost_usd(self.guard.entry, tokens, at=at, submodel=self.guard.pair.get("model") or None) for at in (self.at, spend_ledger.now())]
            milli = spend_ledger.milli_ceil(max(costs)) if None not in costs else None
        try:
            self.result = spend_ledger.request_settle(self.guard.approval_id, self.request_ref, self.day, usd_milli=milli,
                                                      finish=str(finish or ""), usage=flat if milli is not None else {})
        except (OSError, TimeoutError) as exc:
            _log.warning("spend settle could not be written (%s); the reservation stays counted as spent", type(exc).__name__)
            self.result = {"ok": False}
            return self.result
        if self.result.get("overrun"):
            self.guard.overrun(self, self.result["overrun"])
        return self.result

    def release(self) -> None:
        """보내기 전에 실패했다(로컬 검증 오류 등) — 예약을 돌려준다. 보낸 뒤의 실패에는 부르지 않는다."""
        if self.done:
            return
        self.done = True
        try:
            self.result = spend_ledger.request_settle(self.guard.approval_id, self.request_ref, self.day, usd_milli=0, released=True)
        except (OSError, TimeoutError) as exc:
            _log.warning("spend release could not be written (%s); the reservation stays counted as spent", type(exc).__name__)
            self.result = {"ok": False}


class Guard:
    """한 (실행, 짝) 에 묶인 훅 — 승인 하나의 남은 몫에서 이 짝의 요청마다 예약한다. 같은 승인의 여러 짝이 같은 남은 몫을 나눠 쓴다(짝을 더해도 상한이 커지지 않는다)."""

    def __init__(self, approval_id: str, pair: dict[str, Any], entry: dict[str, Any], *, since: Optional[str] = None, on_overrun: Any = None,
                 output_cap: Optional[int] = None, reserve_output: Optional[int] = None):
        """`output_cap` 는 요청 본문에 싣는 출력 상한(없으면 엔트리의 값)이고, `reserve_output` 는 예약이 출력으로 가정하는 토큰 수다(없으면 본문의 상한). 측정 모드만 둘을 가른다 - 작은
        상한(16)을 싣고 예약은 그 모델의 문맥 창 전체로 잡는다(상한이 지켜진다고 가정하지 않는다, design §6.3)."""
        self.approval_id = approval_id
        self.output_cap = output_cap if _int(output_cap) else None
        self.reserve_output = reserve_output if _int(reserve_output) else None
        self.reservations: list[Reservation] = []        # 이 훅이 낸 예약들 - 측정 모드가 정산 줄을 찾는 열쇠다
        self.pair = dict(pair)
        self.entry = entry
        self.since = since or None
        self.pair_key = spend_gate.pair_key(pair)
        self.fmt = str(harness_acp.api_of(entry).get("format") or "")
        self.cap_field = spend_gate.cap_field_of(entry)
        # 날짜 단계 · 긴 프롬프트 구간을 든 단가표 그대로 쥔다 - 단가는 요청마다 그 요청의 입력 상한과 시각으로 고른다(`bound`)
        self.table = pricing.table_for(entry, str(pair.get("model") or "") or None) or {}
        self.multiplier = max(1.0, spend_gate.declared_peak_multiplier(self.table))
        self._on_overrun = on_overrun

    def _short_rates(self) -> dict[str, Any]:
        """지금 유효한 날짜 단계의 맨 위 단가 - 긴 프롬프트 구간의 문턱 아래인 짧은 요청의 단가다."""
        return pricing.tier_rates(pricing.step_at(self.table, spend_ledger.now()) or {}, 0)

    @property
    def rate_in(self) -> float:
        """짧은 요청의 입력 단가(USD / 1M, 지금의 날짜 단계) - 연결 시험 창의 견적(`spend_diagnostic.describe`)이 읽는다. 예약은 이 값이 아니라 요청마다
        `bound` 가 고른 단가(`pricing.bound_rates`)다."""
        return float(self._short_rates().get("input_per_mtok") or 0)

    @property
    def rate_out(self) -> float:
        """짧은 요청의 출력 단가(USD / 1M, 지금의 날짜 단계) - `rate_in` 과 같은 자리에서 읽는다."""
        return float(self._short_rates().get("output_per_mtok") or 0)

    def bound(self, body: dict[str, Any]) -> int:
        """이 본문이 보낼 수 있는 최악 비용(밀리달러) — 아직 예약하지 않는다. 출력 상한이 본문에 없으면 -1."""
        cap = self.reserve_output or _int(body.get(self.cap_field))
        if not cap:
            return -1
        import json

        from backend import inline_images

        text_body, images = _images_apart(body)
        size = len(json.dumps(text_body, ensure_ascii=False, default=str).encode("utf-8"))
        messages = body.get("messages")
        tokens_in = (size + SLACK_PER_MESSAGE * (len(messages) if isinstance(messages, list) else 1) + SLACK_FIXED
                     + images * inline_images.tokens_per_image(self.entry))
        rates = pricing.bound_rates(self.table, prompt=tokens_in, at=spend_ledger.now())
        usd = (tokens_in / 1e6 * rates["input_per_mtok"] + cap / 1e6 * rates["output_per_mtok"]) * self.multiplier
        return spend_ledger.milli_ceil(usd)

    def _deadline(self) -> tuple[bool, Optional[datetime]]:
        """`(읽었는가, 이 훅의 승인이 기한을 넘기게 되는 시각)` - 요청마다 승인 파일을 읽는다(작은 JSON 한 편). 기한이 걸리지 않은 승인(Task)이면 `(True, None)` 이고, 빈 승인 id(견적용 훅)도 읽을
        파일이 없는 게 정상이라 `(True, None)` 이다. 기한을 **재는** 것은 여기가 아니라 장부 잠금 안의 예약이다(`reserve`).

        **승인 id 가 있는데 파일을 못 읽으면 `(False, None)`** 이다 - 교체되는 순간의 읽기 실패는 한 번 더 읽어 보고, 그래도 못 읽으면 기한을 모르는 것이지 기한이 없는 것이 아니다. 모른다고 기한 검사를
        건너뛰면 기한이 지난 대화 승인이 장부에 살아 있는 동안 계속 요청을 낸다(잠금 밖의 확인이 실패했을 때 열린 채로 지나가는 틈)."""
        if not self.approval_id:
            return True, None
        doc = spend_gate.read_approval(self.approval_id) or spend_gate.read_approval(self.approval_id)
        if doc is None:
            return False, None
        return True, spend_gate.deadline_of(doc)

    def reserve(self, body: dict[str, Any], *, request_ref: Optional[str] = None) -> Reservation | Denied:
        """보내기 전에 부른다 — `body` 는 곧 HTTP 로 보낼 JSON 본문이다. 예약 줄이 적혔으면 `Reservation`(= 보낸 것), 아니면 `Denied` 이고 아무것도 보내지 않는다.

        기한은 새 시작의 판정(`decide`)에서만 재는 것이 아니다 - 이미 만든 훅이 기한을 넘긴 대화 · 노드 대화 승인으로 한 턴의 다음 요청(도구 라운드 · 재시도)을 예약하지 못하게 여기서도 잰다.
        **잰다는 것은 장부 잠금 안에서 예약과 같은 시각으로 잰다는 뜻이다**: 파일에서 읽은 기한을 장부에 넘기고(`request_reserve(deadline=…)`) 장부가 잠금을 얻은 뒤의 시각으로 판정한다 - 잠금 밖에서
        먼저 재면 잠금을 기다리는 사이에 지난 기한 뒤로도 새 유료 요청이 예약된다(2회차 리뷰 P0). 넘겼으면 그 승인을 닫아 남은 몫을 풀고(이미 보낸 요청의 정산은 그대로다) 보내지 않는다.
        Task 승인은 이미 시작한 일을 끊지 않으므로 기한이 없다(`spend_gate.deadline_of`)."""
        b = self.bound(body)
        if b < 0:
            return denial("output_cap_missing")
        ref = request_ref or uuid.uuid4().hex
        readable, deadline = self._deadline()
        if not readable:
            return denial("approval_not_live")
        try:
            got = spend_ledger.request_reserve(self.approval_id, b, ref, self.pair_key, since=self.since, deadline=deadline)
        except (OSError, TimeoutError) as exc:
            _log.warning("spend reserve could not be written (%s); the request is not sent", type(exc).__name__)
            return denial("ledger_unavailable")
        if not got.get("ok"):
            if got.get("code") == "approval_expired":
                try:
                    spend_gate.close_approval(self.approval_id, state="expired", reason="expired")        # 장부 잠금 밖이다 - 닫기는 자기 잠금을 쥔다
                except (OSError, TimeoutError) as exc:
                    _log.warning("an expired spend approval could not be closed (%s); the request is not sent", type(exc).__name__)
            return denial(str(got.get("code") or ""))
        reservation = Reservation(self, ref, str(got["day"]), b)
        self.reservations.append(reservation)
        return reservation

    def overrun(self, reservation: Reservation, over_milli: int) -> None:
        """실제가 예약을 넘었다 — 그 짝은 그날 닫혔다(장부). 감사에 남기고, 알릴 곳이 있으면 알린다."""
        _log.warning("spend overrun: %s exceeded its reservation by %s milli-USD; the pair is closed for today", self.pair_key, over_milli)
        try:
            from backend import audit

            audit.record("spend_overrun", "A paid request cost more than its reservation; the model is closed for today", data_root=storage.root(),
                         detail={"approval_id": self.approval_id, "pair": self.pair, "over_usd_milli": over_milli,
                                 "reserved_usd_milli": reservation.usd_milli}, decision="denied")
        except Exception:  # noqa: BLE001 — 감사가 정산을 막으면 안 된다
            pass
        if callable(self._on_overrun):
            try:
                self._on_overrun(self, reservation, over_milli)
            except Exception:  # noqa: BLE001
                pass


def guard_of(node_spec: Any) -> Optional[Guard]:
    """어댑터가 노드 명세에서 훅을 꺼낸다 — 없으면 None(구독 · 로컬 짝, 지금과 같은 요청)."""
    guard = node_spec.get("_spend_guard") if isinstance(node_spec, dict) else None
    return guard if callable(getattr(guard, "reserve", None)) else None      # 같은 이름의 훅이면 된다(#122 의 장부도 이 꼴이다)
