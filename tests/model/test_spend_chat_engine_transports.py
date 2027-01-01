"""채팅 엔진 비용 문(`backend/spend_chat_engine.py`)의 전송 판정 - 전송 낱말 표는 비용 문이 소유하고, `cli` 가 아닌 낱말은 표에 있든 없든 거절된다.

예전에는 표가 보호되지 않는 `backend/chat_engine.py` 에 있었고 판정은 `api` 만 거절했다. 그래서 그 표에 낱말 하나를 더하는 변경이 하드 스톱 승인 없이
그 낱말의 턴을 종량(`metered`)으로 열 수 있었다. 이 파일은 (1) 지금 흐름(`cli` 허용 · `api` 거절)의 판정이 고침 앞뒤로 같고, (2) 표에 낱말을 더해도
열리지 않으며, (3) 표의 정본이 결제 영역의 보호 경로에만 있다는 것을 잰다.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from backend import chat_engine, hard_stops, spend_chat_engine
from backend.chat_engine import EngineError

from _chat_engine_world import custom, world

REPO = Path(__file__).resolve().parents[2]
BASE = {"phase": "turn.start", "threadId": "t-1", "runId": "r-1", "attemptId": "a-1", "instanceId": "claudeAgent", "driver": "claudeAgent",
        "agentId": None, "model": "claude-sonnet-5-5", "homePath": None, "envNames": ["ANTHROPIC_BASE_URL"], "transport": "cli",
        "runtimeMode": "full-access", "threadCreatedBy": "user", "threadCreationSource": "web", "messageCreatedBy": "user",
        "messageCreationSource": "web", "subagent": False, "parentThreadId": None}

# 판정이 갈라지는 자리(드라이버 · 에이전트 유무 · 목록의 거절 · 위임 · 상한 · 문)마다 한 줄. 값은 BASE 위에 덮는다. 마지막 칸은 문이 걸렸는가다
SCENARIOS = {
    "default": ({}, True),
    "default-codex": ({"instanceId": "codex", "driver": "codex"}, True),
    "specialized-instance-without-agent": ({"instanceId": "nabla-reviewer"}, True),
    "agent": ({"agentId": "reviewer", "instanceId": "nabla-reviewer", "runtimeMode": "auto-accept-edits"}, True),
    "agent-wrong-driver": ({"agentId": "reviewer", "instanceId": "nabla-reviewer", "runtimeMode": "auto-accept-edits", "driver": "codex"}, True),
    "agent-above-ceiling": ({"agentId": "reviewer", "instanceId": "nabla-reviewer", "runtimeMode": "full-access"}, True),
    "agent-started-by-agent": ({"agentId": "reviewer", "instanceId": "nabla-reviewer", "runtimeMode": "auto-accept-edits",
                                "threadCreatedBy": "agent"}, True),
    "delegatable-subagent": ({"agentId": "helper", "instanceId": "nabla-helper", "runtimeMode": "full-access", "model": None,
                              "threadCreatedBy": "agent", "messageCreatedBy": "agent", "subagent": True}, True),
    "disabled-agent": ({"agentId": "off", "instanceId": "nabla-off"}, True),
    "unknown-agent": ({"agentId": "nobody", "instanceId": "nabla-nobody"}, True),
    "door-closed": ({}, False),
}
# 표에 없는 낱말 · 빈 값. `gateway` 는 다음 단계가 열 갈래의 이름이라 일부러 고른다 - 이 PR 은 그것을 열지 않는다
OUTSIDE = ("gateway", "http", "", None)


@pytest.fixture
def agents(tmp_path, monkeypatch):
    root = world(tmp_path, monkeypatch)
    custom("reviewer", engine={"submodel": "claude-sonnet-5-5"})
    chat_engine.write_setting("reviewer", enabled=True, ceiling="edits")
    custom("helper")
    chat_engine.write_setting("helper", enabled=True, delegatable=True)
    custom("off")
    return root


def _request(scenario: str, phase: str, transport) -> tuple[dict, bool]:
    """검사를 지난 요청 - 표 밖 낱말은 검사가 400 으로 막으므로, `decide` 를 직접 재려고 `cli` 로 검사한 뒤 낱말만 바꿔 끼운다."""
    changes, door_open = SCENARIOS[scenario]
    req = spend_chat_engine.admission_request({**BASE, **changes, "phase": phase, "transport": "cli"})
    req["transport"] = transport
    return req, door_open


def observe(scenario: str, phase: str, transport) -> tuple:
    """(판정, 과금 분류, 까닭 코드, 까닭 문장, 힌트, 허가표 꼴) - 허가표는 무작위라 꼴만 적는다."""
    req, door_open = _request(scenario, phase, transport)
    got = spend_chat_engine.decide(req, door_open=door_open)
    reason = got["reason"] or {}
    ticket = got["ticket"]
    shape = None if ticket is None else ("adm" if re.fullmatch(r"adm_[0-9a-f]{24}", ticket) else ticket)
    return got["decision"], got["billingClass"], reason.get("code"), reason.get("message"), reason.get("hint"), shape


def snapshot(transports) -> dict[tuple[str, str, str], tuple]:
    return {(scenario, phase, transport): observe(scenario, phase, transport)
            for scenario in SCENARIOS for phase in spend_chat_engine.PHASES for transport in transports}


# ── 고침 앞뒤로 같은 판정 ───────────────────────────────────────────────────────
# 전송 표를 옮기고 허용 목록으로 바꾸기 전(origin/dev 454ba1d2)의 `decide` 를 위 SCENARIOS × 모든 입구로 불러 적은 값이다. 네 입구 모두 같은 값이었다.
#   (판정, 과금 분류, 까닭 코드, 까닭 문장, 힌트, 허가표 꼴)
UNBOUNDED = ("refuse", "metered", "metered_api_unbounded", "Nabla cannot cap what this API call would spend, so it was not started.",
             "The chat engine runs models through installed CLIs. Turn off API text generation in the engine.", None)
DOOR = "Nabla's cost door for the chat engine is not installed, so this turn was not started."
BEFORE = {
    ("default", "cli"): ("allow", "subscription", None, None, None, "adm"),
    ("default-codex", "cli"): ("allow", "subscription", None, None, None, "adm"),
    ("specialized-instance-without-agent", "cli"): ("refuse", "subscription", "unknown_agent", "A specialized agent's chat instance must name its agent.", None, None),
    ("agent", "cli"): ("allow", "subscription", None, None, None, "adm"),
    ("agent-wrong-driver", "cli"): ("refuse", "subscription", "unknown_agent", "This chat instance does not belong to that specialized agent.", None, None),
    ("agent-above-ceiling", "cli"): ("refuse", "subscription", "runtime_mode_above_ceiling",
                                     "Reviewer may run with at most auto-accept-edits access, and this chat asked for full-access.", None, None),
    ("agent-started-by-agent", "cli"): ("allow", "subscription", None, None, None, "adm"),
    ("delegatable-subagent", "cli"): ("allow", "subscription", None, None, None, "adm"),
    ("disabled-agent", "cli"): ("refuse", "subscription", "disabled", "Turn on Use in chat for this agent in Agent Hub to use it in chat.", None, None),
    ("unknown-agent", "cli"): ("refuse", "subscription", "unknown_agent", "Nabla has no specialized agent with this id.", None, None),
    ("door-closed", "cli"): ("refuse", "subscription", "door_unavailable", DOOR, None, None),
    **{(scenario, "api"): UNBOUNDED for scenario in SCENARIOS if scenario != "door-closed"},
    ("door-closed", "api"): ("refuse", "metered", "door_unavailable", DOOR, None, None),
}


def test_the_cli_and_api_decisions_are_the_same_as_before_the_transport_table_moved(agents):
    got = snapshot(("cli", "api"))
    assert len(got) == len(SCENARIOS) * len(spend_chat_engine.PHASES) * 2
    assert {key: value for key, value in got.items() if value != BEFORE[key[0], key[2]]} == {}


# ── 구멍이 닫혔다 ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("transport", OUTSIDE)
def test_a_transport_outside_the_table_is_refused_before_any_agent_rule(agents, transport):
    """표 밖 낱말 · 빈 값은 검사에서 400 이고, `decide` 를 직접 불러도 어느 줄에서든 거절이다(문이 빠진 줄만 그 까닭이 먼저 선다)."""
    with pytest.raises(EngineError) as refused:
        spend_chat_engine.admission_request({**BASE, "transport": transport})
    assert refused.value.status == 400 and refused.value.code == "invalid_request"
    for (scenario, phase, _), value in snapshot((transport,)).items():
        code = "door_unavailable" if scenario == "door-closed" else spend_chat_engine.TRANSPORT_NOT_ADMITTED
        assert value[:3] == ("refuse", "metered", code) and value[5] is None, (scenario, phase, value)


@pytest.mark.parametrize("instance", ["nabla-helper", "nabla-unknown"])
def test_a_specialized_agent_cannot_use_another_or_unknown_instance(agents, instance):
    req, _ = _request("agent", "turn.start", "cli")
    got = spend_chat_engine.decide({**req, "instanceId": instance})
    assert (got["decision"], got["ticket"], got["reason"]["code"]) == ("refuse", None, "unknown_agent")


def test_adding_a_word_to_the_transport_table_does_not_open_it(agents, monkeypatch):
    """표는 꼴 검사일 뿐이다 - 표에 `gateway` 를 더하면 검사는 지나지만 판정은 그 낱말을 열지 않는다. `cli` · `api` 의 판정도 그대로다."""
    monkeypatch.setattr(spend_chat_engine, "TRANSPORTS", (*spend_chat_engine.TRANSPORTS, "gateway"))
    for scenario, (changes, door_open) in SCENARIOS.items():
        for phase in spend_chat_engine.PHASES:
            req = spend_chat_engine.admission_request({**BASE, **changes, "phase": phase, "transport": "gateway"})
            got = spend_chat_engine.decide(req, door_open=door_open)
            code = "door_unavailable" if scenario == "door-closed" else spend_chat_engine.TRANSPORT_NOT_ADMITTED
            assert (got["decision"], got["ticket"], got["billingClass"], got["reason"]["code"]) == ("refuse", None, "metered", code), (scenario, phase)
    assert {key: value for key, value in snapshot(("cli", "api")).items() if value != BEFORE[key[0], key[2]]} == {}


def test_the_admit_door_records_a_refused_unknown_transport_in_the_audit_ledger(agents, monkeypatch):
    """감사 원장에도 거절로 남는다(판정 5) - 표에 낱말을 더한 판에서 실제 문(`admit`)을 지나 본다."""
    from backend import audit

    lines = []
    monkeypatch.setattr(audit, "record", lambda kind, summary, **kw: lines.append((kind, summary, kw)))
    monkeypatch.setattr(spend_chat_engine, "TRANSPORTS", (*spend_chat_engine.TRANSPORTS, "gateway"))
    got = spend_chat_engine.admit({"id": chat_engine.CONNECTION_ID, "kind": "local"}, {**BASE, "transport": "gateway"})
    assert got["decision"] == "refuse" and got["reason"]["code"] == spend_chat_engine.TRANSPORT_NOT_ADMITTED
    (kind, _, kw), = lines
    assert kind == chat_engine.ENGINE_ADMISSION and kw["decision"] == "refuse"
    assert kw["detail"]["transport"] == "gateway" and kw["detail"]["code"] == spend_chat_engine.TRANSPORT_NOT_ADMITTED


# ── 표의 정본은 결제 영역의 보호 경로에만 있다 ─────────────────────────────────────
def _top_level_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else []
        for target in targets:
            for leaf in ast.walk(target):
                if isinstance(leaf, ast.Name):
                    names.add(leaf.id)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
    return names


def _literal_assignment(path: Path, name: str) -> ast.expr | None:
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return node.value
    return None


def test_the_cost_door_owns_the_transport_table_literally_and_chat_engine_no_longer_defines_it():
    # 재는 범위: 비용 문이 읽는 표가 보호 경로 파일의 글자 그대로의 값이라는 것과, 옛 자리(`chat_engine`)에 표가 없다는 것.
    # 다른 모듈에 같은 표를 베껴 두는 것까지 찾지는 않는다 - 비용 문은 자기 리터럴만 읽으므로 그런 사본은 문을 열지 못한다
    owner = Path(spend_chat_engine.__file__).resolve().relative_to(REPO).as_posix()
    assert owner == "backend/spend_chat_engine.py"
    assert hard_stops.protected_path(owner) == "payment"
    # 그 파일 안에서 글자 그대로의 튜플로 정의된다(다른 모듈에서 가져오지 않는다)
    value = _literal_assignment(REPO / owner, "TRANSPORTS")
    assert isinstance(value, ast.Tuple) and ast.literal_eval(value) == spend_chat_engine.TRANSPORTS
    assert isinstance(_literal_assignment(REPO / owner, "ADMITTED_TRANSPORT"), ast.Constant)
    # 보호되지 않는 `chat_engine` 은 표를 정의하지도, 이름으로 갖지도 않는다
    assert hard_stops.protected_path("backend/chat_engine.py") is None
    assert "TRANSPORTS" not in _top_level_names(REPO / "backend" / "chat_engine.py")
    assert not hasattr(chat_engine, "TRANSPORTS")


# ── D706 - 이 PC 의 루프백 모델 서버로 가는 `local` 전송 ─────────────────────────────────
LOCAL_TURN = {"instanceId": "localModel", "driver": "localModel", "model": "qwen3:4b", "envNames": [], "transport": "local"}


def _local(phase: str = "turn.start", **changes) -> dict:
    return spend_chat_engine.decide(spend_chat_engine.admission_request({**BASE, **LOCAL_TURN, "phase": phase, **changes}))


@pytest.mark.parametrize("endpoint", ["http://127.0.0.1:1234/v1", "http://localhost:11434/v1", "http://[::1]:8080/v1", None])
def test_a_local_models_turn_on_loopback_is_admitted_as_local(agents, endpoint):
    for phase in spend_chat_engine.PHASES:
        got = _local(phase, endpoint=endpoint)
        assert (got["decision"], got["billingClass"], got["reason"]) == ("allow", "local", None), (phase, endpoint)


@pytest.mark.parametrize("endpoint", ["http://192.168.1.20:11434/v1", "https://api.openai.com/v1", "http://user:pass@127.0.0.1:1234/v1",
                                      "ftp://127.0.0.1/v1", "http://127.0.0.1.example.com/v1"])
def test_a_local_call_to_a_server_off_this_computer_is_refused(agents, endpoint):
    for phase in spend_chat_engine.PHASES:
        got = _local(phase, endpoint=endpoint)
        assert (got["decision"], got["ticket"], got["billingClass"], got["reason"]["code"]) == (
            "refuse", None, "local", spend_chat_engine.LOCAL_NOT_LOOPBACK), (phase, endpoint)


def test_only_the_local_models_driver_starts_local_turns(agents):
    """다른 드라이버의 턴이 `local` 로 와서 구독 · 종량 판정을 비켜 가지 않는다 - 루프백 주소를 실어도 그렇다."""
    for phase in ("turn.start", "turn.steer", "model.switch"):
        got = _local(phase, instanceId="claudeAgent", driver="claudeAgent", endpoint="http://127.0.0.1:1234/v1")
        assert (got["decision"], got["reason"]["code"]) == ("refuse", spend_chat_engine.TRANSPORT_NOT_ADMITTED), phase
    # 특화 에이전트의 instance 는 그 에이전트의 기반 드라이버가 아니면 그대로 거절이다
    got = _local("turn.start", agentId="reviewer", instanceId="nabla-reviewer", runtimeMode="auto-accept-edits")
    assert (got["decision"], got["reason"]["code"]) == ("refuse", "unknown_agent")


def test_a_loopback_text_generator_is_admitted_and_one_without_a_server_is_refused(agents):
    generator = {"instanceId": "ollama", "driver": "openaiCompatible", "threadId": None, "runId": None, "attemptId": None,
                 "runtimeMode": None, "messageCreatedBy": None, "messageCreationSource": None, "threadCreatedBy": None,
                 "threadCreationSource": None}
    got = _local("text.generate", **generator, endpoint="http://127.0.0.1:11434/v1")
    assert (got["decision"], got["billingClass"]) == ("allow", "local")
    got = _local("text.generate", **generator, endpoint=None)
    assert (got["decision"], got["reason"]["code"]) == ("refuse", spend_chat_engine.LOCAL_NOT_LOOPBACK)
    got = _local("text.generate", **generator, endpoint="https://openrouter.ai/api/v1")
    assert (got["decision"], got["reason"]["code"]) == ("refuse", spend_chat_engine.LOCAL_NOT_LOOPBACK)
    # 종량 API 글 생성기는 그대로 거절이다
    got = spend_chat_engine.decide(spend_chat_engine.admission_request({**BASE, **generator, "phase": "text.generate", "transport": "api"}))
    assert got["reason"]["code"] == "metered_api_unbounded"


@pytest.mark.parametrize("endpoint", [7, "", " ", "http://127.0.0.1:1234/v1 x", "h" * (spend_chat_engine.ENDPOINT_MAX + 1)])
def test_a_malformed_endpoint_is_a_bad_request(endpoint):
    with pytest.raises(EngineError) as refused:
        spend_chat_engine.admission_request({**BASE, **LOCAL_TURN, "endpoint": endpoint})
    assert refused.value.status == 400 and refused.value.code == "invalid_request"
