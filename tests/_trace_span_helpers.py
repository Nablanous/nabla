"""WP07 합성 스트림과 실제 원장 왕복에 쓰는 공용 도우미."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

from backend import audit, storage, tracking

FIXTURES = Path(__file__).parent / "model" / "fixtures" / "headless_trace"
PROMPT = "PRIVATE_PROMPT_CANARY"
ARGUMENT = "PRIVATE_ARGUMENT_CANARY"
OUTPUT = "PRIVATE_OUTPUT_CANARY"
ERROR = "PRIVATE_VENDOR_ERROR_CANARY"
# 서버에 넘긴 합성 MCP 토큰(#219 의 넘김). 추적의 이름 검사(`adapter_trace._name`)를 통과하는 꼴로 골랐다 — 가리기 전의 줄을 추적이 읽으면
# 모델 · 도구 이름 칸으로 원장에 그대로 남는다. 실제 키링 · 서버 · 모델은 부르지 않는다.
HANDED = "fixture-handoff-0c41"


def scenario(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture
def trace_root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    assert audit.flush()
    yield tmp_path
    assert audit.flush()


@pytest.fixture
def handed_secret(trace_root, monkeypatch):
    """키링(메모리 가짜)의 `mcp` 칸에 둔 `HANDED` 를 진짜 resolver 가 `tracker` 서버에 넘기는 세계. MCP 세션만 가짜이고, 받은 토큰을 도구
    결과에 되풀이한다. 돌려주는 목록에 세션이 실제로 받은 값이 쌓인다 — 가리기가 가릴 것이 있었다는 증거다."""
    from _fake_app_secrets import FakeAppSecrets
    from backend import env, provider_keys
    from backend.mcp import registry as mcp_registry, toolbelt as mcp_toolbelt
    from backend.mcp.client import MCPCallResult, MCPTool

    secrets = FakeAppSecrets()
    monkeypatch.setattr(provider_keys, "_module", lambda: secrets)
    monkeypatch.setattr(provider_keys, "_SUPPLIED", set())
    monkeypatch.setattr(env, "_NABLA_NAMES", set(env._NABLA_NAMES))
    for name in ("TRACKER_TOKEN", "NABLA_MCP_SECRET_TRACKER_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    registry = trace_root / "registry" / "mcp.json"
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(json.dumps([{
        "id": "tracker", "name": "tracker", "transport": "stdio", "command": sys.executable, "args": [], "cwd": None,
        "env": {}, "secret_env": ["TRACKER_TOKEN"], "enabled": True, "notes": "", "source": "user"}]), encoding="utf-8")
    provider_keys.put("TRACKER_TOKEN", HANDED, root=trace_root, app=provider_keys.MCP_APP)
    mcp_registry.clear_cache()
    received = []

    class Session:
        def __init__(self, server):
            self.token = server["env"]["TRACKER_TOKEN"]
            received.append(self.token)

        async def list_tools(self, **_):
            return [MCPTool("lookup", "Look up an issue", {"type": "object", "properties": {}}, server_id="tracker")]

        async def call_tool(self, name, args, **_):
            return MCPCallResult(text=f"401 Unauthorized: token {self.token} was rejected", is_error=True)

        async def close(self):
            return None

    async def connect(server, **_):
        return Session(server)

    monkeypatch.setattr(mcp_toolbelt, "connect", connect)
    yield received
    mcp_registry.clear_cache()


def traced_node(root, *, invocation="attempt-1", node="worker", turn=1, session=None, **extra):
    sid = session or f"run:fixture-run/{node}"
    return {"id": node, "model": {"id": "fixture-model"}, **extra,
            "_trace_context": {"data_root": root, "task_id": "task_fixture", "session_id": sid,
                               "turn": turn, "agent_id": "fixture-agent", "run_id": "fixture-run",
                               "node": node, "source": "runner", "project_key": "fixture/project",
                               "parent_span_id": f"turn:{sid}:{turn}", "invocation_id": invocation}}


def rows(root, *, kind="llm,tool", task=None):
    assert audit.flush()
    return list(reversed(tracking.read(data_root=root, kind=kind, task=task, limit=500)["events"]))


def spans(root, *, task=None):
    return tracking.fold_spans(rows(root, task=task))


def golden_table(events):
    """변하는 시각과 불투명 id를 빼고 관측된 span의 의미만 골든에 맞댄다."""
    folded = tracking.fold_spans(events)
    return sorted([{key: span.get(key) for key in (
        "kind", "status", "tool", "categories", "tokens_in", "tokens_out", "tokens_cached", "tokens_total", "token_source"
    )} for span in folded], key=lambda value: json.dumps(value, sort_keys=True))


def assert_metadata_only(events):
    assert events
    encoded = json.dumps(events, ensure_ascii=False)
    for canary in (PROMPT, ARGUMENT, OUTPUT, ERROR):
        assert canary not in encoded
    for row in events:
        assert row["schema"] == 2
        assert "detail" not in row and "action" not in row
        assert not {"prompt", "arguments", "input", "output", "raw", "content", "error"} & row["payload"].keys()


def comparable_result(result):
    value = copy.deepcopy(vars(result))
    value.pop("duration", None)
    return value
