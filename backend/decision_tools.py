"""Studio Decision 도구. 한 번에 글 하나와 질문 하나만 보낸다. 주소, 모델과 비용은 서버가 정한다."""
from __future__ import annotations

import json
import math
import re
from typing import Annotated, Any, Callable, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend import provider_keys, skill_store
from backend.decision_providers import PROVIDERS

OPERATION = "decision"


Option = Annotated[str, Field(min_length=1, max_length=128)]


def _unsafe(text: str) -> bool:
    # 오류 글의 경로는 허용한다. 짧은 비밀번호와 따옴표로 감싼 JSON 자격도 밖으로 내보내지 않는다.
    return (not text.strip() or "\x00" in text or skill_store.contains_secret(text)
            or bool(re.search(r"""(?i)\b(?:(?:[\w-]*[_-])?(?:api[_-]?key|secret|token|password|passwd)["']?\s*[:=]\s*\S|bearer\s+\S)""", text)))


class Example(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    input: str = Field(min_length=1, max_length=8192)
    expect: bool | str | float | None


class Decision(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    provider: str
    model: str
    type: Literal["predicate", "choice", "score"]
    question: str = Field(min_length=1, max_length=4096)
    threshold: float = Field(ge=0, le=1)
    options: list[Option] = Field(default_factory=list, max_length=255)
    examples: list[Example] = Field(default_factory=list, min_length=1, max_length=20)

    @model_validator(mode="after")
    def valid(self):
        provider = PROVIDERS.get(self.provider)
        if not provider or provider.model != self.model:
            raise ValueError("Choose a supported decision provider and model")
        count = len(self.options)
        if ((self.type == "predicate" and count) or (self.type == "choice" and count < 2)
                or (self.type == "score" and not 2 <= count <= 10)
                or len(set(self.options)) != count or any(not s.strip() or s != s.strip() for s in self.options)):
            raise ValueError("Use distinct options, 2 to 255 for choice, 2 to 10 for score and none for yes or no")
        for example in self.examples:
            value = example.expect
            if value is not None and not (
                (self.type == "predicate" and isinstance(value, bool))
                or (self.type == "choice" and value in self.options)
                or (self.type == "score" and isinstance(value, float) and 0 <= value <= count - 1)
            ):
                raise ValueError("Use a valid expected answer or null for unsure")
        for text in (self.question, *self.options, *(ex.input for ex in self.examples)):
            if _unsafe(text):
                raise ValueError("Use non-empty text without credentials")
        return self

    def body(self, text: str) -> dict[str, Any]:
        question = {"type": self.type, "instructions": self.question}
        if PROVIDERS[self.provider].wire == "openai":
            if self.type == "choice":
                question["choices"] = [{"value": s, "description": s} for s in self.options]
            elif self.type == "score":
                question["levels"] = [{"label": str(i), "description": s} for i, s in enumerate(self.options)]
            return {"model": self.model, "input": text, "questions": [{"name": "result", **question}],
                    "prompt_cache_options": {"mode": "explicit"}}
        if self.type == "predicate":
            question["type"] = "noul"
        else:
            question["criteria"] = {s: s for s in self.options} if self.type == "choice" else self.options
        field = "input" if PROVIDERS[self.provider].wire == "google" else "state"
        return {"model": self.model, field: text, "questions": {"result": question}}


class Failure(skill_store.SkillError):
    """바깥에서 온 문장, 키와 입력은 오류에 싣지 않는다."""

    def __init__(self, code: str, message: str, status: int = 502, **details: Any):
        super().__init__(f"{code}: {message}")
        self.status = status
        self.detail = {"code": code, "message": message, **details}


def _number(value: Any, maximum: int = 1) -> float:
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        raise ValueError
    return float(value)


def _answer(spec: Decision, data: dict[str, Any]) -> dict[str, Any]:
    openai = PROVIDERS[spec.provider].wire == "openai"
    answers = data["answers"]
    if len(answers) != 1:
        raise ValueError
    answer = answers[0] if openai else answers["result"]
    if openai and answer["name"] != "result":
        raise ValueError
    if answer["type"] == "refusal":
        raise Failure("refusal", "The provider declined this question.")
    kind = "noul" if spec.type == "predicate" and not openai else spec.type
    if answer["type"] != kind:
        raise ValueError
    if spec.type == "predicate":
        yes = _number(answer["probability" if openai else "noul"])
        confidence = max(yes, 1 - yes)
        value = yes > 0.5
        unsure = yes == 0.5
    else:
        confidence = _number(answer["confidence"])
        raw = answer["probabilities"]
        if openai:
            probs = {str(p["value"]): _number(p["probability"]) for p in raw}
        else:
            probs = {k: _number(v) for k, v in raw.items()}
        keys = spec.options if kind == "choice" else [str(i) for i in range(len(spec.options))]
        if len(raw) != len(keys) or set(probs) != set(keys) or not math.isclose(sum(probs.values()), 1, abs_tol=0.005):
            raise ValueError
        if kind == "choice":
            value = answer["choice"]
            if probs[value] != max(probs.values()):
                raise ValueError
            unsure = list(probs.values()).count(probs[value]) > 1
        else:
            value = _number(answer["score"], len(keys) - 1)
            unsure = False
    if unsure or confidence < spec.threshold:
        return {"status": "unsure", "value": None, "confidence": confidence}
    return {"status": "answered", "value": value, "confidence": confidence}


class StoppedBeforeSend(Exception):
    """요청이 나가지 않아 다음 실행에서 다시 판정할 수 있다."""


def run(spec: Decision, text: str, *, stop_requested: Callable[[], bool] | None = None) -> dict[str, Any]:
    """예약 뒤 전송 한 번. 시간 초과, 알 수 없는 사용량은 예약액 전부를 쓴 것으로 센다."""
    from backend import spend_decisions

    if _unsafe(text):
        raise Failure("invalid_input", "Give the tool text without credentials.", 400)
    spend_decisions.require_limit()
    provider = PROVIDERS[spec.provider]
    body = json.dumps(spec.body(text), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    try:
        key = provider_keys.secret(provider.slot, app=provider_keys.APP)
    except (provider_keys.Unavailable, provider_keys.Busy):
        key = None
    if not key:
        raise Failure("key_required", f"Save a key for {provider.name} in Settings.", 409)
    google = provider.wire == "google"
    auth = {"x-goog-api-key": key} if google else {"Authorization": f"Bearer {key}"}
    usage = None
    released = False
    if stop_requested and stop_requested():
        raise StoppedBeforeSend
    reservation = spend_decisions.reserve_decision_cost(provider, body, len(spec.options))
    try:
        with httpx.Client(timeout=20, trust_env=False, follow_redirects=False) as client:
            if stop_requested and stop_requested():
                released = True
                raise StoppedBeforeSend
            response = client.post(provider.endpoint, content=body, headers={**auth, "Content-Type": "application/json"})
            if response.status_code != 200:
                raise Failure("provider_error", "The decision provider did not accept the request.")
            data = response.json()
        # Google 은 요청에만 모델을 싣는다. 다른 모델을 명시한 답은 받지 않는다.
        matches = data.get("model", spec.model if google else None) == spec.model
        counts = data.get("usage") or {}
        tokens = counts.get("total_input_tokens" if google else "input_tokens")
        if type(tokens) is int and tokens > 0 and (tokens > reservation.bound or matches):
            usage = tokens
            if tokens > reservation.bound:
                raise Failure("cost_bound_exceeded", "The provider exceeded the reserved token bound. Calls to it are paused for today.")
        if not matches or (google and counts.get("total_output_tokens", 0) != 0):
            raise ValueError
        return _answer(spec, data)
    except Failure:
        raise
    except httpx.TimeoutException:
        raise Failure("timeout", "The decision provider timed out.", 504) from None
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError, OSError):
        raise Failure("provider_error", "Could not get a valid decision from the provider.") from None
    finally:
        reservation.settle(usage, released=released)


def check_examples(spec: Decision) -> dict[str, Any]:
    """예시 실행을 명시했을 때만 한 건씩 보낸다. 중간에 실패하면 더 보내지 않는다."""
    results = []
    for example in spec.examples:
        output = run(spec, example.input)
        value = output["value"]
        matches = (abs(value - example.expect) <= 0.05 if isinstance(example.expect, float) and value is not None
                   else value == example.expect)
        results.append({"output": output, "matched": matches})
    return {"results": results, "matched": sum(r["matched"] for r in results), "total": len(results)}
