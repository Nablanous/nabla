"""이 PC 의 모델 서버(Ollama · Nabla Labs)를 흉내 내는 시험 도우미 - 실제 포트에는 아무것도 묻지 않는다."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from backend import labs_descriptor, local_models

CASES = Path(__file__).resolve().parents[1] / "runtime" / "apps" / "server" / "src" / "nabla" / "labsEndpointCases.ndjson"
OLLAMA = local_models.DEFAULT_OLLAMA_ROOT
LABS = local_models.DEFAULT_LABS_ROOT


def labs_doc(revision: int = 7, *, weights: str | None = None, **capabilities: Any) -> dict[str, Any]:
    """판정을 지나는 Labs descriptor. 판이나 가중치를 바꾸면 주소와 이름과 digest 도 따라 바뀐다."""
    doc = next(case["doc"] for line in CASES.read_text(encoding="utf-8").splitlines()
               if (case := json.loads(line)).get("name") == "sound")
    doc.update(revision=revision, model_name=f"{doc['alias']}@r{revision}",
               base_url=f"{LABS}/serve/{doc['endpoint_id']}@r{revision}/v1")
    doc["capabilities"].update(capabilities)
    if weights is not None:
        doc["pin"]["weights_digest"] = doc["status"]["local_evidence"]["weights"]["digest"] = weights
    content = {k: v for k, v in doc.items() if k not in ("status", "descriptor_digest", "use")}
    doc["descriptor_digest"] = labs_descriptor.digest_of(content)
    return doc


class Servers:
    """이 PC 의 모델 서버들. 답과 받은 요청을 함께 든다."""

    def __init__(self) -> None:
        self.ollama: list[dict[str, Any]] | None = [{"name": "local-writer:4b"}]
        self.shows: dict[str, dict[str, Any]] = {"local-writer:4b": {"capabilities": ["completion", "tools", "thinking"]}}
        self.labs: list[dict[str, Any]] | None = None
        self.answer: Any = {"choices": [{"message": {"content": "BILLING"}, "finish_reason": "stop"}]}
        self.status = 200
        self.asked: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/chat/completions"):
            assert "authorization" not in request.headers
            self.asked.append((url, json.loads(request.content)))
            if isinstance(self.answer, Exception):
                raise self.answer
            return httpx.Response(self.status, json=self.answer)
        if url == f"{OLLAMA}/api/tags" and self.ollama is not None:
            return httpx.Response(200, json={"models": self.ollama})
        if url == f"{OLLAMA}/api/show":
            return httpx.Response(200, json=self.shows.get(json.loads(request.content)["name"], {}))
        if url == f"{LABS}/published/v1/endpoints" and self.labs is not None:
            return httpx.Response(200, json=self.labs)
        raise httpx.ConnectError(f"refused: {url}")


def install(monkeypatch) -> Servers:
    """`httpx.Client` 가 가짜 서버에만 묻게 한다."""
    fake, client = Servers(), httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(**{**kw, "transport": httpx.MockTransport(fake)}))
    monkeypatch.setattr("backend.loopback_ports.nobody_listens", lambda host, port: False)
    return fake
