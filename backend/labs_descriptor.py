"""Nabla Labs 가 게시한 endpoint descriptor(`nabla.endpoint/1`)를 읽어 Local models 에서 이을 수 있는지 판정한다(D720). 네트워크와 파일을 모르는 순수 모듈이다.

- **경계에서 한 번 거른다.** `loads` 는 엄격한 JSON 이고, `parse_descriptor` 는 칸의 모양까지 Labs 계약(`endpoint-descriptor-v1.md`)대로 재서
  `Descriptor` 로 바꾼다. 모르는 칸, 빠진 칸, 틀린 타입은 `SchemaInvalid` 다. Labs 의 게시 라우트는 모든 칸을 늘 실으므로 빠진 칸을 기본값으로 메우지
  않는다 - 메우면 digest 가 Labs 가 계산한 것과 달라진다. 이 안쪽은 `Descriptor` 를 믿는다.
- **digest 는 Core 가 다시 계산한다.** 정규형은 Labs 계약의 것이고 `status` · `use` · `descriptor_digest` 를 뺀 나머지가 대상이다.
- **`use` 는 제안이다.** 이름 · 쓰임 · 지시문 · 에이전트인지 도구인지는 등록 창을 미리 채우는 데만 쓰고 판정에는 들어가지 않는다.
- **판정은 `judge` 하나다.** 까닭 코드는 `REASONS` 표 하나가 닫힌 집합이고 사용자 문장도 그 표에 있다. 판정은 까닭을 표의 차례로 모두 모은다.
- **다른 컴퓨터의 모델도 잇는다(D811).** 이 PC 의 모델은 `local`, 다른 컴퓨터(내 것이든 빌린 것이든)의 모델은 `compute` 이고 둘 다 토큰마다 드는 값이 없다. 다른 컴퓨터의
  모델도 이 PC 에 있는 Labs 의 앞단이 받아 넘기므로 주소는 루프백이다. **주소만 보고 이 PC 에서 돈다고 읽지 않는다** - 어디서 도는지는 `locality` 가 말한다.
- **엔진이 같은 판정을 한다.** `runtime/apps/server/src/nabla/labsEndpointJudge.ts` 가 이 모듈의 짝이고, 두 쪽은 같은 사례 표
  (`runtime/apps/server/src/nabla/labsEndpointCases.ndjson`)로 같은 답을 내는지 잰다. 한쪽을 고치면 다른 쪽과 표를 같은 커밋에서 고친다.
- **앞단 프로세스는 재지 않는다.** 붙은 소켓의 리스너가 `status.front.process` 인지(PID · 생성 시각)는 운영체제에 물어야 하고, Local models 는 다른
  루프백 모델 서버와 같은 신뢰(D706)로 탐지한다. 주소는 `base_url` 과 `status.front` 가 Core 가 실제로 붙은 루프백 출처(호스트 · 포트)와 정확히 같은지만 본다.
"""
from __future__ import annotations

import calendar
import hashlib
import ipaddress
import json
import math
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlsplit

SCHEMA_ID = "nabla.endpoint/1"

ENDPOINT_ID = re.compile(r"ep_[0-9a-f]{16}")
_SHA256 = re.compile(r"sha256:[0-9a-f]{64}")
_ALIAS = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")
_CREDENTIAL_REF = re.compile(r"keyring:[A-Za-z0-9._-]+/[A-Za-z0-9._@-]+")
# 시각은 Labs 가 내는 확장 ISO 8601 꼴 하나다(시간대 필수, 소수 초는 여섯 자리까지). Python `datetime.fromisoformat` 은 기본형 · 공백 구분 · 시간대 없는
# 시각 등을 받고 JS `Date.parse` 는 `24:00:00` 같은 꼴을 받아 두 쪽이 갈리므로 양쪽 모두 칸마다 범위를 직접 잰다. `\d` 는 유니코드 숫자도 받으므로 쓰지 않는다
_STAMP = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.[0-9]{1,6})?(?:Z|[+-]([0-9]{2}):([0-9]{2}))")
_DAY = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_LOOPBACK_HOST = "127.0.0.1"
# Labs 계약(`parse_endpoint_ref`)은 판 번호를 1~9자리 양의 정수(`1..999_999_999`)로 제한한다
REVISION_MIN, REVISION_MAX = 1, 999_999_999
#: Labs 의 JSON 에서 받는 정수의 크기와 중첩의 깊이 - 넘으면 계약의 꼴이 아니다(큰 정수 · 깊은 중첩이 500 이 되지 않게)
_INT_MAX = 2**53 - 1
_DEPTH_MAX = 32
_SURROGATE = re.compile(r"[\ud800-\udfff]")

# ── 까닭 표 ───────────────────────────────────────────────────────────────────
REASONS: Mapping[str, str] = MappingProxyType({
    "schema_invalid": "Labs described this model in a form Nabla can't read.",
    "digest_mismatch": "This model's description doesn't match its fingerprint.",
    "not_ready": "This model isn't running in Labs.",
    "metered": "Models paid per token can't be added as local models.",
    "locality_mismatch": "Labs' description of where this model runs doesn't add up.",
    "billing_mismatch": "Labs' description of what this model costs doesn't add up.",
    "auth_not_none": "This model asks for credentials, so it can't be added as a local model.",
    "evidence_missing": "Labs didn't show how this model is served.",
    "store_not_dedicated": "This model reads a model store that other apps share.",
    "weights_unverified": "Labs hasn't verified the weights this model serves.",
    "weights_mismatch": "The weights being served aren't the pinned weights.",
    "front_mismatch": "This model isn't served by the Labs that Nabla found on this computer.",
    "path_mismatch": "This model's address doesn't match its name and version.",
})


class SchemaInvalid(ValueError):
    """Labs 가 낸 문서가 계약의 꼴이 아니다. 까닭 글은 Core 가 지은 것만 싣는다(상류 원문을 옮기지 않는다)."""


# ── 엄격한 JSON ───────────────────────────────────────────────────────────────
def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise SchemaInvalid("duplicate key")
        out[key] = value
    return out


def _no_constant(name: str) -> Any:
    raise SchemaInvalid("non-finite number")


def _bounded_int(text: str) -> int:
    if len(text.lstrip("-")) > 16 or abs(int(text)) > _INT_MAX:
        raise SchemaInvalid("integer out of range")
    return int(text)


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):                     # `1e400` 은 NaN 표기가 아니어도 무한이 된다
        raise SchemaInvalid("non-finite number")
    return value


def _sound(value: Any) -> None:
    """짝 없는 surrogate(UTF-8 로 쓸 수 없다)와 너무 깊은 중첩을 거른다. 되부르지 않고 쌓아서 돈다."""
    stack = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        if depth > _DEPTH_MAX:
            raise SchemaInvalid("nested too deep")
        if isinstance(item, str):
            if _SURROGATE.search(item):
                raise SchemaInvalid("unpaired surrogate")
        elif isinstance(item, dict):
            for key, inner in item.items():
                if _SURROGATE.search(key):
                    raise SchemaInvalid("unpaired surrogate")
                stack.append((inner, depth + 1))
        elif isinstance(item, list):
            stack.extend((inner, depth + 1) for inner in item)


def loads(raw: bytes) -> Any:
    """UTF-8 JSON 하나 - BOM, 같은 칸 두 번, NaN · Infinity · 무한이 되는 수, 2^53 을 넘는 정수, 짝 없는 surrogate, 32단을 넘는 중첩은 거절한다.
    digest 의 `allow_nan=False` 와 UTF-8 정규형이 받지 못하는 값이 경계 안으로 들어오지 않게 한다."""
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates, parse_constant=_no_constant,
                           parse_int=_bounded_int, parse_float=_finite_float)
    except SchemaInvalid:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:      # JSONDecodeError 도 ValueError 다
        raise SchemaInvalid("not JSON") from exc
    _sound(value)
    return value


def digest_of(value: Any) -> str:
    """Labs 계약의 정규형 SHA-256. Labs 가 이 꼴을 바꾸려면 스키마 id 를 올린다."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


# ── 칸의 모양 ─────────────────────────────────────────────────────────────────
Check = Callable[[Any], bool]


def _text(pattern: Optional[re.Pattern[str]] = None, *, nonempty: bool = False) -> Check:
    return lambda v: isinstance(v, str) and (not nonempty or bool(v)) and (pattern is None or pattern.fullmatch(v) is not None)


def _integer(low: int, high: Optional[int] = None) -> Check:
    return lambda v: type(v) is int and v >= low and (high is None or v <= high)


def _sized(low: int, high: int) -> Check:
    return lambda v: isinstance(v, str) and low <= len(v) <= high


def _number(low: float, high: Optional[float] = None) -> Check:
    return lambda v: type(v) in (int, float) and math.isfinite(v) and v >= low and (high is None or v <= high)


def _one_of(*values: Any) -> Check:
    return lambda v: isinstance(v, str) and v in values


def _flag(v: Any) -> bool:
    return type(v) is bool


def _maybe(check: Check) -> Check:
    return lambda v: v is None or check(v)


def _items(check: Check, *, at_least: int = 0) -> Check:
    return lambda v: isinstance(v, list) and len(v) >= at_least and all(check(item) for item in v)


def _object(fields: Mapping[str, Check], *, optional: Mapping[str, Check] = MappingProxyType({})) -> Check:
    required = frozenset(fields)
    allowed = required | frozenset(optional)

    def _check(v: Any) -> bool:
        if not isinstance(v, dict):
            return False
        keys = v.keys()
        if not (required <= keys <= allowed):
            return False
        return (all(check(v[key]) for key, check in fields.items())
                and all(optional[key](v[key]) for key in keys - required))

    return _check


def _calendar_day(year: str, month: str, day: str) -> bool:
    y, m, d = int(year), int(month), int(day)
    return y >= 1 and 1 <= m <= 12 and 1 <= d <= calendar.monthrange(y, m)[1]


def _timestamp(v: Any) -> bool:
    match = _STAMP.fullmatch(v) if isinstance(v, str) else None
    if match is None:
        return False
    year, month, day, hour, minute, second, off_hour, off_minute = match.groups()
    return (_calendar_day(year, month, day) and int(hour) <= 23 and int(minute) <= 59 and int(second) <= 59
            and (off_hour is None or (int(off_hour) <= 23 and int(off_minute) <= 59)))


def _day(v: Any) -> bool:
    match = _DAY.fullmatch(v) if isinstance(v, str) else None
    return match is not None and _calendar_day(*match.groups())


_SHA = _text(_SHA256)
_LISTENER = _object({"host": _one_of("127.0.0.1", "::1"), "port": _integer(1, 65535)})
_PROCESS = {"pid": _integer(1), "created_at": _timestamp, "executable": _text(nonempty=True)}

_DESCRIPTOR = _object({
    "schema_id": _one_of(SCHEMA_ID),
    "endpoint_id": _text(ENDPOINT_ID),
    "alias": _text(_ALIAS),
    "revision": _integer(REVISION_MIN, REVISION_MAX),
    "model_name": _text(),
    "protocols": _items(_one_of("openai_chat"), at_least=1),
    "base_url": _text(),
    "auth": _object({"scheme": _one_of("none", "bearer"), "credential_ref": _maybe(_text(_CREDENTIAL_REF))}),
    "cost_class": _one_of("local", "compute", "metered"),
    "locality": _one_of("local", "remote"),
    "billing": _object({
        "compute": _maybe(_object({"basis": _one_of("owned", "rented")})),
        "per_token": _maybe(_object({"input_usd_per_mtok": _number(0), "output_usd_per_mtok": _number(0)})),
    }),
    "pin": _object({
        "model_id": _text(re.compile(r"mdl_[0-9a-f]{16}")),
        "weights_digest": _SHA,
        "format": _text(nonempty=True),
        "quantization": _maybe(_text()),
        "base_model": _maybe(_text()),
        "adapter_digests": _items(_SHA),
        "template_digest": _maybe(_SHA),
        "params_digest": _maybe(_SHA),
        "context": _integer(1),
        "runtime": _object({"kind": _one_of("llamacpp", "ollama", "vllm"), "version": _text(nonempty=True)}),
        "weights_verified": _flag,
    }),
    "capabilities": _object({
        "context": _integer(1),
        "max_output": _maybe(_integer(1)),
        "tool_calling": _one_of("native", "none", "unknown"),
        "parallel_tools": _maybe(_flag),
        "structured_output": _maybe(_flag),
        "vision": _maybe(_flag),
        "thinking": _maybe(_flag),
        "tool_validity": _maybe(_object({"score": _number(0, 1), "n": _integer(1), "suite": _text(nonempty=True), "measured_on": _day})),
    }, optional={
        "role": _maybe(_one_of("agent", "utility_text", "embedding", "stt", "ocr_parsing", "vision", "other")),
        "embedding": _maybe(_flag),
    }),
    "limits": _object({"max_concurrency": _integer(1)}),
    "owner": _object({
        "product": _one_of("nabla-labs"),
        "instance_id": _text(re.compile(r"labs_[0-9a-f]{16}")),
        "deployment_id": _text(re.compile(r"dep_[0-9a-f]{16}")),
        "host_id": _text(re.compile(r"host_[0-9a-z_]{1,32}")),
    }),
    "open_url": _maybe(_text()),
    "descriptor_digest": _SHA,
    "status": _object({
        "state": _one_of("created", "starting", "ready", "stopped", "failed"),
        "since": _timestamp,
        "reason": _maybe(_text()),
        "runs_on": _maybe(_sized(1, 80)),
        "front": _maybe(_object({"listener": _LISTENER, "process": _object(_PROCESS)})),
        "local_evidence": _maybe(_object({
            "listener": _LISTENER,
            "serving_process": _object({**_PROCESS, "launched_by": _one_of("nabla-labs")}),
            "upstream": _one_of("none"),
            "weights": _object({"location": _one_of("local-file"), "digest": _SHA}),
            "model_store": _one_of("dedicated", "shared"),
        })),
        "checked_at": _maybe(_timestamp),
    }),
}, optional={
    "use": _maybe(_object({"kind": _one_of("agent", "tool"), "title": _sized(1, 80), "summary": _maybe(_sized(0, 500)),
                           "instructions": _maybe(_sized(0, 8000))})),
})
#: digest 가 덮지 않는 칸 - `status` 는 그때그때 바뀌고 `use` 는 사람이 고치는 글이라 판과 무관하다
_OUTSIDE_DIGEST = frozenset({"status", "descriptor_digest", "use"})


# ── 내부 타입 ─────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Listener:
    host: str
    port: int


@dataclass(frozen=True)
class Evidence:
    weights_digest: str
    model_store: str


@dataclass(frozen=True)
class SuggestedUse:
    """Labs 에서 사람이 적은 글이다. 화면 · 모델 문맥에서는 남이 쓴 글로 다룬다."""

    kind: str
    title: str
    summary: Optional[str]
    instructions: Optional[str]


@dataclass(frozen=True)
class Descriptor:
    endpoint_id: str
    revision: int
    alias: str
    model_name: str
    base_url: str
    cost_class: str
    locality: str
    runs_on: Optional[str]
    auth_scheme: str
    compute_basis: Optional[str]
    per_token: bool
    weights_digest: str
    weights_verified: bool
    quantization: Optional[str]
    base_model: Optional[str]
    context: int
    tool_calling: str
    thinking: bool
    vision: bool
    descriptor_digest: str
    content_digest: str
    state: str
    front: Optional[Listener]
    evidence: Optional[Evidence]
    role: Optional[str] = None
    embedding: Optional[bool] = None
    use: Optional[SuggestedUse] = None


def parse_descriptor(doc: Any) -> Descriptor:
    if not _DESCRIPTOR(doc):
        raise SchemaInvalid("not an endpoint descriptor")
    auth, pin, caps, status = doc["auth"], doc["pin"], doc["capabilities"], doc["status"]
    # Labs 의 검증기가 거절하는 칸 사이의 규칙 가운데 판정 표에 까닭이 없는 셋 - 이것을 어긴 문서는 descriptor 가 아니다
    if (auth["scheme"] == "bearer") != (auth["credential_ref"] is not None):
        raise SchemaInvalid("auth scheme and credential reference disagree")
    if caps["context"] != pin["context"]:
        raise SchemaInvalid("capabilities.context must equal pin.context")
    front, evidence = status["front"], status["local_evidence"]
    # 이 PC 의 것에는 다른 컴퓨터의 이름이 없고, 다른 컴퓨터의 것에는 이 PC 에서 돈다는 근거가 없다
    if (status["runs_on"] if doc["cost_class"] == "local" else evidence) is not None:
        raise SchemaInvalid("status names a computer the cost class rules out")
    billing = doc["billing"]
    return Descriptor(
        endpoint_id=doc["endpoint_id"], revision=doc["revision"], alias=doc["alias"], model_name=doc["model_name"],
        base_url=doc["base_url"], cost_class=doc["cost_class"], locality=doc["locality"], runs_on=status["runs_on"], auth_scheme=auth["scheme"],
        compute_basis=billing["compute"]["basis"] if billing["compute"] is not None else None, per_token=billing["per_token"] is not None,
        weights_digest=pin["weights_digest"], weights_verified=pin["weights_verified"], quantization=pin["quantization"],
        base_model=pin["base_model"], context=pin["context"], tool_calling=caps["tool_calling"], thinking=caps["thinking"] is True, vision=caps["vision"] is True,
        descriptor_digest=doc["descriptor_digest"],
        content_digest=digest_of({key: value for key, value in doc.items() if key not in _OUTSIDE_DIGEST}),
        state=status["state"],
        front=Listener(front["listener"]["host"], front["listener"]["port"]) if front is not None else None,
        evidence=Evidence(evidence["weights"]["digest"], evidence["model_store"]) if evidence is not None else None,
        role=caps.get("role"),
        embedding=caps.get("embedding"),
        use=SuggestedUse(**doc["use"]) if doc.get("use") is not None else None,
    )


def descriptor_or_none(doc: Any) -> Optional[Descriptor]:
    """목록의 한 항목 - 계약의 꼴이 아니면 None(판정은 `schema_invalid`)."""
    try:
        return parse_descriptor(doc)
    except SchemaInvalid:
        return None


# ── 판정 ──────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Verdict:
    reasons: tuple[str, ...] = field(default_factory=tuple)

    @property
    def acceptable(self) -> bool:
        return not self.reasons

    def to_json(self) -> dict[str, Any]:
        return {"acceptable": self.acceptable, "reasons": [{"code": code, "detail": REASONS[code]} for code in self.reasons]}


def _parse_labs_origin(origin: str) -> Optional[tuple[str, str, int]]:
    """Core 가 실제로 붙은 Labs 출처(`http://127.0.0.1:47600` · `http://[::1]:47600` 등) → `(scheme, host, port)`."""
    try:
        parts = urlsplit(origin.strip())
        port = parts.port
    except ValueError:
        return None
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or parts.path not in ("", "/")
    ):
        return None
    host = parts.hostname.lower()
    try:
        host = str(ipaddress.ip_address(host))
    except ValueError:
        pass
    resolved_port = port if port is not None else (443 if parts.scheme == "https" else 80)
    if not (1 <= resolved_port <= 65535):
        return None
    return parts.scheme.lower(), host, resolved_port


def judge(descriptor: Optional[Descriptor], *, labs_port: Optional[int] = None, labs_origin: Optional[str] = None) -> Verdict:
    """Local models 에서 이을 수 있는가. `labs_origin` (없으면 `http://127.0.0.1:<labs_port>`)은 Core 가 실제로 붙은 Labs 의 루프백 출처다.
    호스트와 포트를 모두 대조해 다른 루프백 주소(`127.0.0.2` 등)에서 읽은 목록이 `127.0.0.1` endpoint 를 승인하지 못하게 한다."""
    if descriptor is None:
        return Verdict(("schema_invalid",))
    d = descriptor
    local, metered = d.cost_class == "local", d.cost_class == "metered"
    if labs_origin is not None:
        parsed = _parse_labs_origin(labs_origin)
    elif type(labs_port) is int and 1 <= labs_port <= 65535:
        parsed = ("http", _LOOPBACK_HOST, labs_port)
    else:
        parsed = None
    if parsed is None:
        origin: Optional[str] = None
        expected_listener: Optional[Listener] = None
    else:
        scheme, host, port = parsed
        host_part = f"[{host}]" if ":" in host else host
        origin = f"{scheme}://{host_part}:{port}/"
        expected_listener = Listener(host, port)
    failed = {
        "digest_mismatch": d.content_digest != d.descriptor_digest,
        "not_ready": d.state != "ready",
        "metered": metered,
        "locality_mismatch": local != (d.locality == "local"),
        "billing_mismatch": not metered and (d.per_token or (d.compute_basis is None) != local),
        "auth_not_none": not metered and d.auth_scheme != "none",
        "evidence_missing": not metered and (d.front is None or (local and d.evidence is None)),
        "store_not_dedicated": d.evidence is not None and d.evidence.model_store != "dedicated",
        "weights_unverified": not metered and not d.weights_verified,
        "weights_mismatch": d.evidence is not None and d.evidence.weights_digest != d.weights_digest,
        "front_mismatch": (
            origin is None
            or not d.base_url.startswith(origin)
            or (d.front is not None and d.front != expected_listener)
        ),
        "path_mismatch": (
            origin is None
            or d.base_url != f"{origin}serve/{d.endpoint_id}@r{d.revision}/v1"
            or d.model_name != f"{d.alias}@r{d.revision}"
        ),
    }
    return Verdict(tuple(code for code in REASONS if failed.get(code)))
