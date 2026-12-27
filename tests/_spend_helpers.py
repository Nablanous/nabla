"""종량 비용 문 시험의 공용 고정물 (Nebula N1 design §6) - 합성 단가의 종량 모델 · 에이전트 · 증거 행 · 고정 시계.

전부 합성 숫자다 - 실제 벤더의 단가를 싣지 않고, 모든 주소는 `*.example.test` 이며(보내지 않는다) 전송은 `httpx.MockTransport` 로 가로챈다.
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from _paths import REPO_ROOT

ZONE = timezone(timedelta(hours=9))
PAID_BASE = "https://paid.example.test/v1"
PAID_ID = "paid-test-api"
PAID_MODEL = "paid-model"
PRICE_IN, PRICE_OUT = 1.0, 4.0                       # USD per Mtok - 합성


def paid_entry(entry_id: str = PAID_ID, *, model: str = PAID_MODEL, price: tuple[float, float] | None = (PRICE_IN, PRICE_OUT),
               fmt: str = "openai_compat", max_tokens: int | None = 1000, base_url: str = PAID_BASE, peak: dict | None = None,
               **extra: Any) -> dict[str, Any]:
    """돈이 나가는 API 모델 행 하나. `price=None` 이면 단가표가 없다. `fmt` 는 `openai_compat` 또는 `anthropic`."""
    api: dict[str, Any] = {"format": fmt, "model": model, "api_key_env": "PAID_TEST_API_KEY"}
    if fmt == "openai_compat":
        api["base_url"] = base_url
    if max_tokens is not None:
        api["max_tokens"] = max_tokens
    entry: dict[str, Any] = {"id": entry_id, "provider": "paidco", "interface": "api", "api": api, "tier": "mid", "supports_session": False,
                             "agentic": False, "submodels": [model]}
    if price is not None:
        entry["pricing"] = {"input_per_mtok": price[0], "output_per_mtok": price[1], "currency": "USD", **({"peak": peak} if peak else {})}
    entry.update(extra)
    return entry


def local_entry(entry_id: str = "local-test-api", *, model: str = "local-model") -> dict[str, Any]:
    """루프백 주소 + 입출력 단가 0 - 돈이 나가지 않는 로컬 API 행."""
    return {"id": entry_id, "provider": "local", "interface": "api", "tier": "low", "supports_session": False, "agentic": False,
            "api": {"format": "openai_compat", "base_url": "http://127.0.0.1:9/v1", "model": model},
            "pricing": {"input_per_mtok": 0, "output_per_mtok": 0, "currency": "USD"}}


def cli_entry(entry_id: str = "cli-test", command: str = "claude", **extra: Any) -> dict[str, Any]:
    return {"id": entry_id, "interface": "cli", "command": command, "cli_model": "cli-model", "submodels": ["cli-model"], "tier": "high", **extra}


def evidence_row(entry: dict[str, Any], *, model: Optional[str] = None, effort: str = "*") -> dict[str, Any]:
    """`spend_gate.row_valid` 를 통과하는 증거 행 - 측정이 바란 모양(상한에서 끊김 · 출력 사용량이 상한 이하 · 문맥 창과 출처)이다."""
    from backend import spend_gate

    api = entry.get("api") or {}
    fmt = api.get("format")
    field = "completion_tokens" if fmt == "openai_compat" else "output_tokens"
    return {"pair": {"harness": entry["id"], "model": model or api.get("model") or "", "effort": effort},
            "measured_on": "2026-10-20", "api_version": f"{fmt} synthetic", "method": "synthetic test row", "output_cap": 16,
            "cap_field": spend_gate.cap_field_of(entry), "finish_reason": "length" if fmt == "openai_compat" else "max_tokens",
            "usage_field": field, "usage": {field: 16}, "context_window": {"tokens": 100000, "source_url": "https://docs.example.test/context",
                                                                          "read_on": "2026-10-20"},
            "result": "capped"}


def agent_doc(agent_id: str = "paid-agent", model_id: str = PAID_ID, *, model: str = PAID_MODEL, name: str = "Paid Agent") -> dict[str, Any]:
    """OpenAI 호환 API 모델을 쓰는 로스터 에이전트 한 편."""
    return {"id": agent_id, "name": name, "description": "synthetic paid agent", "runtime": "openai_compat",
            "engine": {"model_id": model_id, "model": model, "submodels": [model], "submodel": model}, "harness": {},
            "capabilities": {"agentic": False, "supports_session": False, "workspace": "none", "permission": "unenforced", "tier": "mid", "strengths": []},
            "auth": {"api_key_env": "PAID_TEST_API_KEY"},
            "provenance": {"source": "form", "imported_at": "2026-10-20T00:00:00", "origin": PAID_BASE, "checksum": None},
            "source": "user", "harness_mode": "isolated", "transport": "headless"}


ENDPOINT_ROW_ID = "claude-code-deepseek-anthropic"        # 카탈로그가 합성하는 행 - Claude Code CLI 를 DeepSeek 의 API 키 끝점에 향하게 한다(인터페이스는 cli, 과금은 종량)


def endpoint_agent_doc(agent_id: str = "endpoint-agent", *, name: str = "Endpoint Agent") -> dict[str, Any]:
    """카탈로그의 끝점 행(`ENDPOINT_ROW_ID`)을 쓰는 로스터 에이전트 한 편 - 사람이 Settings > Spend 에서 과금을 선언할 수 있는 대상이다."""
    return {"id": agent_id, "name": name, "description": "synthetic agent on a catalog endpoint row", "runtime": "cli",
            "engine": {"model_id": ENDPOINT_ROW_ID}, "harness": {},
            "capabilities": {"agentic": True, "supports_session": False, "workspace": "optional", "permission": "enforced", "tier": "mid", "strengths": []},
            "provenance": {"source": "form", "imported_at": "2026-10-21T00:00:00", "origin": "synthetic", "checksum": None},
            "source": "user", "harness_mode": "isolated", "transport": "headless"}


def copy_registry(root: Path) -> Path:
    """실 `registry/` 의 사본을 tmp 뿌리에 둔다 - 시험이 모델 · 로스터 · 증거 표를 마음대로 고친다."""
    shutil.copytree(REPO_ROOT / "registry", root / "registry")
    return root / "registry"


def install(root: Path, *, entries: list[dict[str, Any]] | None = None, agents: list[dict[str, Any]] | None = None,
            evidence: list[dict[str, Any]] | None = None) -> None:
    """tmp 뿌리의 registry 에 합성 모델 · 에이전트 · 증거 행을 더한다(없으면 registry 사본도 만든다)."""
    registry = root / "registry"
    if not registry.exists():
        copy_registry(root)
    models_path = registry / "models.json"
    models = json.loads(models_path.read_text(encoding="utf-8"))
    ids = {m["id"] for m in entries or []}
    models = [m for m in models if m.get("id") not in ids] + list(entries or [])
    models_path.write_text(json.dumps(models, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for doc in agents or []:
        (registry / "roster" / f"{doc['id']}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if evidence is not None:
        (registry / "spend_bounds.json").write_text(json.dumps({"schema": "nabla.spend_bounds/1", "rows": evidence}, indent=2) + "\n", encoding="utf-8")


def chat_ok(content: str = "ok", *, prompt: int = 10, completion: int = 5, finish: str = "stop", extra_usage: dict | None = None) -> dict[str, Any]:
    """OpenAI 호환 `chat/completions` 의 JSON 응답 한 편."""
    return {"choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": completion, **(extra_usage or {})}}


class Wire:
    """`httpx.MockTransport` 의 처리기 - 보낸 본문을 모두 기록한다. `replies` 는 요청마다 차례로 돌려줄 응답(함수 또는 dict)이다."""

    def __init__(self, *replies: Any):
        self.requests: list[dict[str, Any]] = []
        self._replies = list(replies) or [chat_ok()]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        self.requests.append(body)
        reply = self._replies[min(len(self.requests) - 1, len(self._replies) - 1)]
        if callable(reply):
            return reply(request, body)
        if body.get("stream") and isinstance(reply.get("choices"), list):
            return self._as_sse(reply)                  # 러너가 부르는 어댑터는 진행 콜백이 있어 스트림으로 보낸다 - 같은 답을 SSE 로 돌려준다
        return httpx.Response(200, json=reply)

    @staticmethod
    def _as_sse(reply: dict[str, Any]) -> httpx.Response:
        choice = (reply.get("choices") or [{}])[0] or {}
        events = [{"choices": [{"index": 0, "delta": {"content": (choice.get("message") or {}).get("content") or ""}}]},
                  {"choices": [{"index": 0, "delta": {}, "finish_reason": choice.get("finish_reason")}], "usage": reply.get("usage")}]
        body = "".join("data: " + json.dumps(e) + chr(10) * 2 for e in events) + "data: [DONE]" + chr(10) * 2
        return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    @property
    def sent(self) -> int:
        return len(self.requests)


class Clock:
    """고정 시계 - `spend_ledger.clock` 에 대입한다."""

    def __init__(self, *when: int):
        self.now = datetime(*when, tzinfo=ZONE)

    def __call__(self) -> datetime:
        return self.now

    def set(self, *when: int) -> None:
        self.now = datetime(*when, tzinfo=ZONE)

    def advance(self, **delta: float) -> None:
        self.now = self.now + timedelta(**delta)


def make_approval(*, scope: str = "run", state: str = "approved", entry: Optional[dict[str, Any]] = None, agent_id: str = "paid-agent",
                  approved_milli: int = 1000, estimate_milli: int = 100, key: str = "k1", reserve: bool = True,
                  task_id: str = "", chat_id: str = "", role: str = "start") -> dict[str, Any]:
    """장부에 건 승인 하나(기본은 `approved` + 예약됨) - 훅 · 러너 시험이 쓴다. 승인 파일을 만들고 `approved_milli` 만큼 오늘 장부에 건다."""
    from backend import spend_gate, spend_ledger

    entry = entry or paid_entry()
    pair = spend_gate.make_pair(agent_id=agent_id, harness=entry["id"], model=spend_gate.effective_model(entry), effort="")
    item = {"pair": pair, "role": role, "node": "n1", "task_kind": "general", "class": spend_gate.METERED, "basis": "api_row",
            "entry_id": entry["id"], "bound": {"bounded": True, "reason": "", "fix": ""}, "estimate": {"usd_milli": estimate_milli}}
    doc = spend_gate.new_approval(scope=scope, owner=key, fingerprint=spend_gate.sha("t", scope, key), items=[item],
                                  estimate_doc={"usd_milli": estimate_milli}, task_id=task_id, chat_id=chat_id,
                                  approved_milli=approved_milli if state == "approved" else 0)
    doc["state"] = state
    stored, _ = spend_gate.create_approval(doc)
    if state == "approved" and reserve:
        got = spend_ledger.approve_reserve(stored["approval_id"], approved_milli, since=spend_gate.since_day(stored) or None)
        assert got["ok"], got
    return stored
