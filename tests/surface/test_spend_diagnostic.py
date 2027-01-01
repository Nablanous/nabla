"""연결 시험 · 측정 모드 · Agents 의 Probe - 증거 표를 비운 채 출하하는 비용 문의 유일한 예외 (Nebula N1 design §6.3 「재는 길」, 모두 밀폐 · `MockTransport`).

Add model 의 연결 시험은 모델을 실제로 한 번 부른다. 종량 API 면 **누르기 전의 창**(짝 · 고정 요청 · 견적 · 최악 예약액 · 그날의 남은 몫)이 먼저이고, 브라우저 세션의 누름이 그 승인이다 - 토큰 · 연결은 403,
상한을 구할 수 없으면 거절이다. 증거 행만 없는 짝은 측정 모드로 열린다: 문맥 창을 사람이 옮겨 적어야 하고(출처 주소 · 읽은 날 함께), 예약은 그 문맥 창 전체로 잡으며, 결과는 어댑터의 `ok` 가 아니라
장부의 원시 정산 줄로 판정한다. 후보 행은 저절로 증거 표에 들지 않고, 사람이 Save 를 누르면 이 서버가 잰 그 행이 든다(D835). Agents 의 Probe 는 벤더 CLI 라 상한을 못 구하므로 구독 · 로컬만 지난다.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
from urllib.parse import urlsplit

import httpx
import pytest
from starlette.testclient import TestClient

from backend import audit, harness_acp, model_catalog, repository_edit
from backend import spend_diagnostic as diag
from backend import spend_gate as gate
from backend import spend_ledger as ledger
from backend.executor.adapters.acp_cli import HarnessAcpAdapter
from backend.executor.adapters.openai_compat import OpenAICompatAdapter
from backend.main import create_app
from _paths import REPO_ROOT
from _spend_helpers import PAID_ID, Wire, chat_ok, cli_entry, evidence_row, install, local_entry, paid_entry
from _optional import needs_seed_roster

pytestmark = [pytest.mark.no_api_auth, pytest.mark.spend_gate]

ENTRY = paid_entry(max_tokens=400)
WINDOW = {"tokens": 100_000, "source_url": "https://docs.example.test/context", "read_on": "2026-10-20"}


def token() -> dict:
    return {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}


def person(client) -> dict:
    store = client.app.state.api_auth
    status, raw = store.login(os.environ["NABLA_API_TOKEN"], "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


@pytest.fixture
def world(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    install(tmp_path, entries=[ENTRY, local_entry()], evidence=[])
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setenv("NABLA_SPEND_GATE", "on")
    monkeypatch.setenv("PAID_TEST_API_KEY", "sk-test-not-a-real-key")
    wire = Wire(chat_ok("OK", prompt=12, completion=2))
    monkeypatch.setattr("backend.executor.adapters.build_adapter", lambda entry: OpenAICompatAdapter(entry, transport=wire.transport))
    with TestClient(create_app()) as client:
        yield type("World", (), {"root": tmp_path, "wire": wire, "client": client})()


def probe(world, entry=None, press=None, headers=None):
    body = copy.deepcopy(entry or ENTRY)
    if press is not None:
        body["_spend"] = press
    return world.client.post("/api/registry/models/probe", json=body, headers=headers if headers is not None else person(world.client))


# ═══ 일반 진단 ═════════════════════════════════════════════════════════════
def test_a_proven_paid_model_shows_the_window_first_and_sends_nothing_until_pressed(world):
    install(world.root, evidence=[evidence_row(ENTRY)])
    shown = probe(world).json()
    assert shown["ok"] is False and shown["stage"] == "cost" and shown["code"] == "needs_cost_approval" and shown["needs"] == "cost_press"
    cost = shown["cost"]
    assert cost["mode"] == "general" and cost["pair"]["harness"] == PAID_ID and cost["request"]["output_cap"] == 400 and cost["request"]["prompt"] == diag.GENERAL_PROMPT
    assert cost["reservation_usd_milli"] > 0 and cost["estimate_usd_milli"] > 0 and cost["can_press"] is True and cost["needs_context_window"] is False
    assert cost["remaining_usd_milli"] == ledger.cap_milli() and cost["daily"]["cap_usd"] == 5.0
    assert world.wire.sent == 0 and gate.list_approvals(scope="diagnostic") == []


def test_only_a_browser_session_press_sends_and_it_sends_exactly_once(world):
    install(world.root, evidence=[evidence_row(ENTRY)])
    window = probe(world).json()["cost"]
    press = {"confirm": True, "reservation_usd_milli": window["reservation_usd_milli"]}
    refused = probe(world, press=press, headers=token())
    assert refused.status_code == 403 and refused.json()["needs"] == "session" and world.wire.sent == 0          # 토큰은 누를 수 없다
    done = probe(world, press=press).json()
    assert done["ok"] is True and done["stage"] == "call" and done["text"] == "OK" and world.wire.sent == 1
    assert world.wire.requests[0]["max_tokens"] == 400 and world.wire.requests[0]["messages"][-1]["content"] == diag.GENERAL_PROMPT
    spent = ledger.milli_ceil((12 * 1.0 + 2 * 4.0) / 1e6)
    assert done["cost"]["spent_usd_milli"] == spent and done["cost"]["reservation_usd_milli"] == window["reservation_usd_milli"]
    only = gate.list_approvals(scope="diagnostic", states=None)
    assert len(only) == 1 and only[0]["state"] in ("settled", "exhausted") and ledger.today_summary()["reserved_usd_milli"] == 0 and ledger.today_summary()["spent_usd_milli"] == spent
    again = probe(world, press=press).json()                                                                       # 눌러야만 한 번씩 나간다
    assert again["ok"] is True and world.wire.sent == 2


def test_a_press_with_a_stale_number_is_refused_and_a_full_day_closes_the_button(world):
    install(world.root, evidence=[evidence_row(ENTRY)])
    window = probe(world).json()["cost"]
    stale = probe(world, press={"confirm": True, "reservation_usd_milli": window["reservation_usd_milli"] + 1}).json()
    assert stale["ok"] is False and stale["code"] == "stale" and world.wire.sent == 0
    ledger.set_policy({"daily_cap_usd": 0.0001})
    shown = probe(world).json()["cost"]
    assert shown["can_press"] is False and shown["remaining_usd_milli"] == 0
    full = probe(world, press={"confirm": True, "reservation_usd_milli": shown["reservation_usd_milli"]}).json()
    assert full["code"] == gate.DAILY_CAP_REACHED and world.wire.sent == 0


def test_a_model_without_a_price_or_through_a_vendor_cli_is_refused_with_no_window(world):
    no_price = paid_entry("no-price-api", model="no-price", price=None)
    install(world.root, entries=[no_price], evidence=[evidence_row(no_price)])
    refused = probe(world, entry=no_price).json()
    assert refused["ok"] is False and refused["code"] == "cost_bound_unavailable" and refused["reason"] == "price" and refused["fix"] and "cost" not in refused
    assert world.wire.sent == 0
    cli = cli_entry("vendor-cli", command="claude")
    refused_cli = probe(world, entry=cli).json()
    assert refused_cli.get("code") == "cost_bound_unavailable" and refused_cli["reason"] == "transport" and world.wire.sent == 0


def test_a_local_model_is_probed_as_before_without_a_window(world):
    result = probe(world, entry={**local_entry(), "submodels": ["local-model"]}).json()
    assert result["stage"] == "call" and gate.list_approvals(scope="diagnostic") == []


@pytest.mark.parametrize("stage", ["adapter", "call"])
def test_a_failed_local_probe_reports_only_the_stage_and_public_guidance(world, monkeypatch, caplog, stage):
    class Broken:
        async def call(self, *args, **kwargs):
            raise RuntimeError("private model diagnostic")

    def build(entry):
        if stage == "adapter":
            raise ValueError("private adapter diagnostic")
        return Broken()

    monkeypatch.setattr("backend.executor.adapters.build_adapter", build)
    with caplog.at_level("WARNING"):
        result = probe(world, entry={**local_entry(), "submodels": ["local-model"]}).json()
    assert result["ok"] is False and result["stage"] == stage and result["error"]
    assert "private" not in result["error"] and world.wire.sent == 0
    assert f"private {'adapter' if stage == 'adapter' else 'model'} diagnostic" in caplog.text


def test_a_model_no_adapter_can_run_says_which(world, monkeypatch):
    from backend.executor import adapters

    def build(entry):
        raise adapters.NoAdapter("Unsupported CLI command: my-tool")

    monkeypatch.setattr(adapters, "build_adapter", build)
    result = probe(world, entry={**local_entry(), "submodels": ["local-model"]}).json()
    assert (result["stage"], result["error"]) == ("adapter", "Unsupported CLI command: my-tool")


# ═══ 측정 모드 ═════════════════════════════════════════════════════════════
def measure_window(world, window=None):
    press = {"context_window": window} if window else None
    return probe(world, press=press).json()


def test_without_evidence_the_model_opens_the_measurement_mode_and_asks_for_the_context_window_first(world):
    shown = measure_window(world)
    cost = shown["cost"]
    assert shown["code"] == "needs_cost_approval" and cost["mode"] == "measure" and cost["needs_context_window"] is True
    assert cost["reservation_usd_milli"] is None and cost["can_press"] is False and cost["request"]["output_cap"] == diag.MEASURE_CAP and cost["request"]["prompt"] == diag.MEASURE_PROMPT
    pressed = probe(world, press={"confirm": True, "reservation_usd_milli": 1}).json()
    assert pressed["code"] == "context_window_required" and world.wire.sent == 0
    bad = measure_window(world, {"tokens": 100000, "source_url": "http://insecure.example.test", "read_on": "2026-10-20"})
    assert bad["cost"]["needs_context_window"] is True                                                           # https 가 아니면 값으로 치지 않는다
    for broken in ({"tokens": 0, "source_url": WINDOW["source_url"], "read_on": "2026-10-20"}, {"tokens": 5, "source_url": WINDOW["source_url"], "read_on": "yesterday"},
                   {"tokens": True, "source_url": WINDOW["source_url"], "read_on": "2026-10-20"}, {"tokens": 5, "source_url": "", "read_on": "2026-10-20"}):
        assert measure_window(world, broken)["cost"]["needs_context_window"] is True


def test_the_measurement_reserves_the_whole_context_window_but_sends_the_small_cap(world):
    shown = measure_window(world, WINDOW)["cost"]
    assert shown["needs_context_window"] is False and shown["context_window"] == WINDOW
    assert shown["reservation_usd_milli"] >= ledger.milli_ceil(WINDOW["tokens"] / 1e6 * 4.0)                      # 상한이 지켜진다고 가정하지 않는다 - 문맥 창 전체가 출력이다
    world.wire._replies = [chat_ok("x" * 3, prompt=20, completion=16, finish="length")]
    done = probe(world, press={"confirm": True, "reservation_usd_milli": shown["reservation_usd_milli"], "context_window": WINDOW}).json()
    assert world.wire.sent == 1 and world.wire.requests[0]["max_tokens"] == diag.MEASURE_CAP
    assert done["ok"] is False                                                                                    # 상한에서 끊긴 응답은 D116 의 실패다 - 어댑터의 판정은 그대로다
    candidate = done["measurement"]["candidate"]
    assert candidate is not None and gate.row_valid(candidate) and done["measurement"]["inconclusive"] == ""
    assert candidate["pair"] == {"harness": PAID_ID, "model": ENTRY["api"]["model"], "effort": "*"} and candidate["result"] == "capped"
    assert candidate["finish_reason"] == "length" and candidate["usage"] == {"prompt_tokens": 20, "completion_tokens": 16} and candidate["output_cap"] == diag.MEASURE_CAP
    assert candidate["context_window"] == WINDOW and candidate["usage_field"] == "completion_tokens" and candidate["cap_field"] == "max_tokens"
    # 후보는 저절로 표에 들지 않는다 - 사람이 저장하기 전에는 이 짝에 여전히 상한 증거가 없다
    assert gate.load_bounds() == [] and gate.bounded(gate.make_pair(harness=PAID_ID, model=ENTRY["api"]["model"]), ENTRY)["reason"] == "output_cap"
    assert ledger.today_summary()["reserved_usd_milli"] == 0


@pytest.mark.parametrize("reply,reason", [
    (chat_ok("x", prompt=20, completion=17, finish="length"), "over_the_cap"),               # 벤더가 보낸 상한보다 많이 과금했다 - 이 모델은 bounded 가 아니다
    (chat_ok("x", prompt=20, completion=5, finish="stop"), "stopped_before_the_cap"),
    ({"choices": [{"index": 0, "message": {"role": "assistant", "content": "x"}, "finish_reason": "length"}]}, "failed_or_unreadable"),   # 사용량이 없다 - 예약액을 쓴 것으로 센다
    (lambda request, body: httpx.Response(500, text="boom"), "failed_or_unreadable"),
    (lambda request, body: httpx.Response(200, text="<html>"), "failed_or_unreadable"),
])
def test_a_measurement_that_does_not_prove_the_cap_makes_no_candidate(world, reply, reason):
    shown = measure_window(world, WINDOW)["cost"]
    world.wire._replies = [reply]
    done = probe(world, press={"confirm": True, "reservation_usd_milli": shown["reservation_usd_milli"], "context_window": WINDOW}).json()
    assert done["measurement"]["candidate"] is None and done["measurement"]["inconclusive"] == reason, done["measurement"]
    if reason == "over_the_cap":
        assert "not bounded" in done["measurement"]["note"]


def test_the_measurement_reads_the_ledger_not_the_adapters_verdict(world):
    """어댑터가 실패로 바꾼 응답(`ok: false`)이 후보를 만들고, 어댑터가 성공으로 본 응답(`ok: true`)이 후보를 못 만든다 - 판정은 장부의 원시 줄이다."""
    shown = measure_window(world, WINDOW)["cost"]
    world.wire._replies = [chat_ok("fine", prompt=9, completion=3, finish="stop")]
    ok_but_not_capped = probe(world, press={"confirm": True, "reservation_usd_milli": shown["reservation_usd_milli"], "context_window": WINDOW}).json()
    assert ok_but_not_capped["ok"] is True and ok_but_not_capped["measurement"]["candidate"] is None
    world.wire._replies = [chat_ok("cut", prompt=9, completion=16, finish="length")]
    failed_but_capped = probe(world, press={"confirm": True, "reservation_usd_milli": shown["reservation_usd_milli"], "context_window": WINDOW}).json()
    assert failed_but_capped["ok"] is False and failed_but_capped["measurement"]["candidate"] is not None


def test_a_measurement_press_is_a_session_press_and_the_window_must_fit_in_what_is_left_of_the_day(world):
    shown = measure_window(world, WINDOW)["cost"]
    press = {"confirm": True, "reservation_usd_milli": shown["reservation_usd_milli"], "context_window": WINDOW}
    assert probe(world, press=press, headers=token()).status_code == 403 and world.wire.sent == 0
    ledger.set_policy({"daily_cap_usd": 0.01})                                                                   # 문맥 창 전체의 최악 비용(0.4 USD)이 오늘 남은 몫보다 크다
    tight = measure_window(world, WINDOW)["cost"]
    assert tight["can_press"] is False
    refused = probe(world, press={**press, "reservation_usd_milli": tight["reservation_usd_milli"]}).json()
    assert refused["code"] == gate.DAILY_CAP_REACHED and world.wire.sent == 0


# ═══ 제 프로그램으로 도는 에이전트 - DeepSeek (D880) ══════════════════════════════
@pytest.fixture
def deepseek(world, monkeypatch):
    """화면이 보내는 행 - 모델 목록의 행에서 계산 칸 둘만 뺀 것이다. 키는 지어낸 글이고 벤더는 가짜다. 하네스를 띄우려 하면 시험이 깨진다."""
    calls = []

    def vendor(request, body):
        calls.append(request)
        return httpx.Response(200, json={"content": [{"type": "thinking", "thinking": "zero"}], "stop_reason": "max_tokens", "usage": {"input_tokens": 24, "output_tokens": 16}})

    wire = Wire(vendor)
    monkeypatch.setattr(harness_acp, "read_key", lambda harness, root: "sk-test-made-up")
    monkeypatch.setattr("backend.executor.adapters.acp_cli.AcpCLIAdapter.call", lambda *a, **kw: pytest.fail("the harness was started"))
    monkeypatch.setattr("backend.executor.adapters.build_adapter", lambda entry: HarnessAcpAdapter(entry, transport=wire.transport))
    row = next(m for m in world.client.get("/api/registry/models", headers=token()).json() if m["id"] == "dsh-acp")
    return {k: v for k, v in row.items() if k not in ("catalog", "endpoint")}, calls


def test_the_window_of_a_model_in_the_catalog_is_filled_in_and_what_a_person_types_still_wins(world, deepseek):
    row, calls = deepseek
    known = {c["model"]: c for c in model_catalog.load().row_combos("dsh-acp")}
    for model, combo in known.items():
        shown = probe(world, entry={**row, "cli_model": model}).json()
        cost = shown["cost"]
        assert (shown["code"], cost["mode"], cost["pair"]["model"], cost["needs_context_window"], cost["can_press"]) == ("needs_cost_approval", "measure", model, False, True)
        assert cost["context_window"] == {"tokens": combo["context"], "source_url": combo["sources"][0], "read_on": combo["verified"]}
        source_url = urlsplit(cost["context_window"]["source_url"])
        assert source_url.scheme == "https" and source_url.hostname == "api-docs.deepseek.com"          # 사람이 눌러 확인할 자리다
        assert cost["reservation_usd_milli"] >= ledger.milli_ceil(combo["context"] / 1e6 * combo["price"]["output"] * 2)      # 문맥 창 전체 · 피크 배수
    typed = probe(world, entry=row, press={"context_window": WINDOW}).json()["cost"]
    assert typed["context_window"] == WINDOW and typed["reservation_usd_milli"] < cost["reservation_usd_milli"]
    broken = probe(world, entry=row, press={"context_window": {**WINDOW, "tokens": 0}}).json()["cost"]
    assert broken["needs_context_window"] is True and broken["can_press"] is False                       # 틀리게 적은 값을 아는 값으로 조용히 바꾸지 않는다
    assert calls == []


def test_a_window_nobody_verified_is_not_filled_in(world, monkeypatch):
    pair, real = gate.make_pair(harness="dsh-acp", model="deepseek-official/deepseek-flash"), model_catalog.Catalog.row_combos
    assert diag.known_window(pair) is not None and diag.known_window({**pair, "model": "another"}) is None and diag.known_window({**pair, "harness": PAID_ID}) is None
    for change in ({"unverified": ["context"]}, {"origin": "user"}, {"sources": []}, {"verified": None}, {"context": None}):
        monkeypatch.setattr(model_catalog.Catalog, "row_combos", lambda self, row_id: [{**c, **change} for c in real(self, row_id)])
        assert diag.known_window(pair) is None, change


def test_measuring_deepseek_sends_one_plain_request_and_never_starts_its_program(world, deepseek):
    """재는 요청은 사람이 창에서 본 그 하나다. 하네스의 요청과 같은 주소로, 생각을 켠 채 보내야 상한이 생각까지 세는지 드러난다."""
    from backend import roster

    row, calls = deepseek
    shown = probe(world, entry=row).json()["cost"]
    press = {"confirm": True, "reservation_usd_milli": shown["reservation_usd_milli"], "context_window": shown["context_window"]}
    assert probe(world, entry=row, press=press, headers=token()).status_code == 403 and calls == []
    done = probe(world, entry=row, press=press).json()
    sent = json.loads(calls[0].content)
    assert len(calls) == 1 and str(calls[0].url) == "https://api.deepseek.com/anthropic/v1/messages" and calls[0].headers["x-api-key"] == "sk-test-made-up"
    assert sent == {"model": "deepseek-flash", "max_tokens": diag.MEASURE_CAP, "messages": [{"role": "user", "content": diag.MEASURE_PROMPT}],
                    "thinking": {"type": "enabled"}, "output_config": {"effort": "high"}}
    got = done["measurement"]
    assert got["candidate"]["pair"] == {"harness": "dsh-acp", "model": "deepseek-official/deepseek-flash", "effort": "*"} and "sk-test-made-up" not in json.dumps(done)
    pairs = [gate.make_pair(agent_id="deepseek", harness="dsh-acp", model=f"deepseek-official/{model}", effort="max") for model in ("deepseek-flash", "deepseek-v4-pro")]
    assert [gate.bounded(pair, row)["reason"] for pair in pairs] == ["output_cap", "output_cap"]            # 재기만 한 것은 저장이 아니다
    assert save(world, {"measurement": got["id"]}).status_code == 200
    assert [gate.bounded(pair, row)["bounded"] for pair in pairs] == [True, False]                          # 잰 모델만 열린다
    assert probe(world, entry=row).json()["cost"]["mode"] == "general" and len(calls) == 1
    # Agents 의 Probe 는 프로그램을 바로 띄운다 - 잰 뒤에도 승인 없이 부르지 않는다
    doc = {"id": "deepseek", "name": "DeepSeek", "runtime": "cli", "engine": {"model_id": "dsh-acp"}}
    assert diag.agent_refusal(doc, roster.model_entry(doc)) == "Nabla won't run this probe because it would start DeepSeek without a cost approval."
    # 끝난 실행의 DeepSeek 과 나누는 대화도 승인부터 묻는다. 한마디에도 파일을 읽고 도구를 쓰므로, 한 번 묻고 답하는 일의 견적을 보이지 않는다
    asked = gate.node_chat_door(run_id="r1", node_id="n1", spec={"agent_ref": "deepseek", "model": {"id": "dsh-acp"}}, entry=row)
    assert asked["code"] == gate.NEEDS_COST_APPROVAL and asked["payload"]["estimate"]["usd_milli"] == gate.estimate(row, pairs[0], task_kind="agentic")["usd_milli"]
    assert gate.task_kind_of(row, {}) == "agentic" and gate.task_kind_of(row, {"task_kind": "verification"}) == "verification" and gate.task_kind_of(ENTRY, {}) == "general"


# ═══ 잰 것을 저장하기 (D835) ═══════════════════════════════════════════════════
def measure(world, completion=16):
    """측정 창에서 Run test 를 한 번 누른다 - `completion` 이 상한(16) 이하이면 후보가 서고 번호가 붙는다."""
    shown = measure_window(world, WINDOW)["cost"]
    world.wire._replies = [chat_ok("x", prompt=20, completion=completion, finish="length")]
    return probe(world, press={"confirm": True, "reservation_usd_milli": shown["reservation_usd_milli"], "context_window": WINDOW}).json()["measurement"]


def save(world, body, headers=None):
    return world.client.post("/api/spend/bounds", json=body, headers=headers if headers is not None else person(world.client))


def table(world):
    return world.root / "registry" / "spend_bounds.json"


def test_a_saved_measurement_takes_the_same_model_to_the_cost_approval(world):
    """설치본에서 종량 API 모델을 여는 길 전부 - 막힘 → 잰다 → Save → 비용 승인. 전에는 잰 행을 사람이 데이터 폴더의 파일에 손으로 붙여야 했다."""
    world.client.app.state.adapter_factory = lambda entry: OpenAICompatAdapter(entry, transport=world.wire.transport)      # 돈이 나가는 공장이라야 시작 문이 켜진다

    def start():
        return world.client.post("/api/runs", json={"model_id": PAID_ID, "query": "hello"}, headers=person(world.client))

    closed = start()
    assert closed.status_code == 422 and closed.json()["reason"] == "output_cap"
    assert "save the result" in closed.json()["fix"] and "spend_bounds" not in closed.json()["fix"]                 # 고치는 길이 파일이 아니라 단추를 가리킨다
    got = measure(world)
    assert start().status_code == 422                                                                              # 재기만 한 것은 저장이 아니다
    saved = save(world, {"measurement": got["id"]})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"harness": PAID_ID, "model": ENTRY["api"]["model"], "cap_field": "max_tokens", "output_cap": diag.MEASURE_CAP, "replaced": False}
    assert gate.load_bounds() == [got["candidate"]]
    sent = world.wire.sent
    waiting = start()
    assert waiting.status_code == 202 and waiting.json()["status"] == "needs_cost_approval" and waiting.json()["pairs"][0]["harness"] == PAID_ID
    assert world.wire.sent == sent == 1                                                                            # 저장은 시작의 허락이 아니다 - 승인 전에는 측정 한 번뿐이다
    assert probe(world).json()["cost"]["mode"] == "general"                                                        # 다시 재라고 하지 않는다
    kept = audit.read(kind="spend_bound_saved", data_root=world.root, limit=10)
    assert [(r["decision"], json.loads(r["detail"])) for r in kept] == [("allowed", saved.json())]


def test_the_screen_sends_a_number_and_never_a_row(world):
    got, before = measure(world), table(world).read_bytes()
    forged = {**got["candidate"], "pair": {"harness": "another-api", "model": "never-measured", "effort": "*"}}
    for body in ({"measurement": got["id"], "candidate": forged}, {"measurement": got["id"], "row": forged}, {"candidate": forged}, {"measurement": forged},
                 {"measurement": [got["id"]]}, {"measurement": None}, {}, [got["id"]], got["id"], forged):
        assert save(world, body).status_code == 400, body
    assert table(world).read_bytes() == before
    got["candidate"]["pair"]["model"] = "never-measured"                                                           # 화면이 쥔 사본을 고쳐도 서버가 잰 행은 그대로다
    assert save(world, {"measurement": got["id"]}).json()["model"] == ENTRY["api"]["model"]
    assert [r["pair"]["model"] for r in gate.load_bounds()] == [ENTRY["api"]["model"]]


def test_only_a_measurement_this_server_still_holds_can_be_saved(world):
    before = table(world).read_bytes()
    assert "id" not in measure(world, completion=17)                                                               # 결과가 애매하면 저장할 번호가 없다
    got = measure(world)
    diag._MEASURED.clear()                                                                                         # 서버가 다시 켜졌다
    for gone in (got["id"], "", "0" * 32):
        reply = save(world, {"measurement": gone})
        assert reply.status_code == 404 and "Measure the model again" in reply.json()["detail"]
    assert table(world).read_bytes() == before and audit.read(kind="spend_bound_saved", data_root=world.root, limit=10) == []


def test_saving_replaces_the_row_of_the_same_model_and_cap_field_only(world):
    first, second = measure(world), measure(world, completion=15)
    others = [evidence_row(ENTRY, model="other-model"), {**evidence_row(ENTRY), "cap_field": "max_completion_tokens"}, {"pair": "hand-made"}, "junk"]
    narrow = evidence_row(ENTRY, effort="high")                                                                    # 강도를 적은 옛 행 - 새 행은 모든 강도의 것이라 대신한다
    table(world).write_text(json.dumps({"schema": gate.BOUNDS_SCHEMA, "note": "mine", "rows": [narrow, *others]}), encoding="utf-8")

    def saved(got):
        reply = save(world, {"measurement": got["id"]})
        assert reply.status_code == 200, reply.text
        return reply.json()["replaced"], json.loads(table(world).read_text(encoding="utf-8"))

    assert saved(first) == (True, {"schema": gate.BOUNDS_SCHEMA, "note": "mine", "rows": [*others, first["candidate"]]})
    assert saved(second)[1]["rows"] == [*others, second["candidate"]]
    assert saved(second)[1]["rows"] == [*others, second["candidate"]]                                              # 두 번 눌러도 한 줄이다


@pytest.mark.parametrize("damage", ["{ \"rows\": [", json.dumps({"schema": "another/1", "rows": []}), json.dumps({"schema": gate.BOUNDS_SCHEMA, "rows": {}}), "[]"])
def test_a_table_broken_by_hand_is_set_aside_and_does_not_block_the_save(world, damage):
    got = measure(world)
    table(world).write_text(damage, encoding="utf-8")
    assert save(world, {"measurement": got["id"]}).status_code == 200
    assert gate.load_bounds() == [got["candidate"]]
    assert table(world).with_name("spend_bounds.json.broken").read_text(encoding="utf-8") == damage                # 사람이 적은 것은 남는다


def test_a_missing_table_is_made_and_a_busy_one_is_reported(world, monkeypatch):
    got = measure(world)
    table(world).unlink()

    def busy(**_):
        raise TimeoutError("This Repository is being edited. Try again")

    with monkeypatch.context() as held:
        held.setattr(repository_edit, "transaction", busy)
        reply = save(world, {"measurement": got["id"]})
    assert reply.status_code == 409 and "Try again" in reply.json()["detail"] and not table(world).exists()
    assert save(world, {"measurement": got["id"]}).status_code == 200                                              # 같은 번호로 다시 누르면 된다
    assert gate.load_bounds() == [got["candidate"]] and not table(world).with_name("spend_bounds.json.broken").exists()


# ═══ Agents 의 Probe ═══════════════════════════════════════════════════════
@needs_seed_roster
def test_the_agent_probe_refuses_an_agent_whose_billing_is_not_known_to_be_a_subscription(world):
    reply = world.client.post("/api/registry/roster/codex/probe", json={}, headers=person(world.client))
    text = json.dumps(reply.json(), ensure_ascii=False)
    assert reply.status_code >= 400 and "does not know how" in text and "Settings › Spend" in text, reply.text


@needs_seed_roster
def test_the_agent_refusal_is_decided_by_the_billing_class_only(world, monkeypatch):
    from backend import roster
    from backend.accounts import identity

    doc = roster.get_agent("codex")
    entry = roster.model_entry(doc)
    assert diag.agent_refusal(doc, entry).startswith("Nabla does not know how Codex is billed")
    assert diag.agent_refusal(doc, None).startswith("Nabla does not know how Codex is billed")                                  # 모델 행이 없다는 것은 무료라는 증거가 아니다
    monkeypatch.setattr(identity, "status", lambda vendor, folder=None, **kw: {"logged_in": True, "auth_method": "chatgpt", "plan": None, "email": None, "org": None})
    assert diag.agent_refusal(doc, entry) is None                                                                  # 구독이면 그대로 지난다
    assert diag.agent_refusal(doc, None) is None                                                                   # 증거는 에이전트에서 모은다 - 행의 유무가 아니라 구독 증거가 문을 연다


# ═══ 모델 행이 없는 등록 CLI 의 Probe 도 같은 문을 지난다 (2회차 리뷰 P0) ═══════════════════════════════════
# `runtime: cli` 에 `engine.command` · `engine.args` 만 있는 등록은 `roster.model_entry` 가 정상적으로 None 이다. 예전에는 `agent_refusal` 이 행이 없으면 곧바로 통과시켜, API 키로 과금되는
# command CLI 도 과금 증거가 전혀 없는 command CLI 도 승인 · 증거 · 하루 장부 없이 실제로 띄워졌다. 행이 없다는 사실은 무료라는 증거가 아니다.
REGISTERED_CLI = "regcli"


def registered_cli_doc(agent_id: str = REGISTERED_CLI) -> dict:
    """모델 행 없이 명령만 선언한 CLI 등록 - 로스터 검증은 통과하고 `model_entry` 는 None 이다."""
    return {"id": agent_id, "name": "Registered CLI", "description": "synthetic command-only registration", "runtime": "cli",
            "engine": {"command": "regcli-bin", "args": ["-p", "{prompt}"]}, "harness": {},
            "capabilities": {"agentic": False, "supports_session": False, "workspace": "none", "permission": "unenforced", "tier": "mid", "strengths": []},
            "provenance": {"source": "form", "imported_at": "2026-10-20T00:00:00", "origin": "", "checksum": None}, "source": "user"}


@pytest.mark.parametrize("billing", [None, "metered", "subscription"])
@pytest.mark.parametrize("mock", [False, True])
def test_acp_probe_checks_billing_before_calling_the_adapter(tmp_path, monkeypatch, billing, mock):
    """ACP 분기를 문 앞으로 옮겨도 실패한다. 구독 대조군만 합성 어댑터를 한 번 부른다."""
    from backend import harness_probe
    from backend.accounts import store

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.delenv("NABLA_SPEND_GATE", raising=False)
    if mock:
        monkeypatch.setenv("NABLA_MOCK", "1")
    else:
        monkeypatch.delenv("NABLA_MOCK", raising=False)
    doc = registered_cli_doc("probe-acp-test")
    entry = cli_entry("probe-acp-harness", command="regcli-bin", adapter="acp")
    monkeypatch.setattr(harness_probe.roster, "get_agent", lambda ident: copy.deepcopy(doc))
    monkeypatch.setattr(harness_probe, "_model_entry_of", lambda doc: entry)
    calls = []

    async def observed_acp(doc, entry):
        calls.append(doc["id"])
        return {"ok": True}

    monkeypatch.setattr(harness_probe, "_probe_acp", observed_acp)
    assert harness_probe.COST_DOOR is diag
    if billing is not None:
        store.declare_billing(doc["id"], billing)
    if billing == "subscription":
        assert harness_probe.probe_agent(doc["id"]) == {"ok": True}
        assert calls == [doc["id"]]
    else:
        with pytest.raises(harness_probe.ProbeError, match="does not know how" if billing is None else "won't run this probe"):
            harness_probe.probe_agent(doc["id"])
        assert calls == []


@pytest.fixture
def launches(world, monkeypatch):
    """Probe 가 실제로 띄우려는 CLI 호출의 대역 - 불린 횟수를 센다(실제 프로세스는 어떤 경우에도 뜨지 않는다)."""
    from backend import harness_probe

    calls: list[list[str]] = []

    async def fake_run(self, tail, **kw):
        calls.append(list(tail))
        return False, "", None

    monkeypatch.setattr("backend.harness_catalog.installed_path", lambda command: f"C:/fake/{command}")
    monkeypatch.setattr(harness_probe._Runner, "run", fake_run)
    install(world.root, agents=[registered_cli_doc()])
    return calls


def test_a_registered_command_cli_has_no_model_row_and_is_still_classified(world):
    from backend import roster

    doc = registered_cli_doc()
    assert roster.model_entry(doc) is None
    refusal = diag.agent_refusal(doc, None)
    assert refusal.startswith(f"Nabla does not know how {doc['name']} is billed, so it did not run this check. ") and "Settings › Spend" in refusal


def test_the_probe_route_refuses_a_command_cli_without_a_model_row_before_it_launches_anything(world, launches):
    reply = world.client.post(f"/api/registry/roster/{REGISTERED_CLI}/probe", json={}, headers=person(world.client))
    assert reply.status_code == 400 and "does not know how" in json.dumps(reply.json()), reply.text
    assert launches == [] and world.wire.sent == 0                                                              # CLI 는 한 번도 불리지 않았다


def test_a_person_declared_subscription_opens_the_probe_of_a_command_cli_without_a_row(world, launches):
    from backend.accounts import store

    store.declare_billing(REGISTERED_CLI, "subscription")                                                       # 사람의 선언(브라우저 세션이 쓰는 칸)
    reply = world.client.post(f"/api/registry/roster/{REGISTERED_CLI}/probe", json={}, headers=person(world.client))
    assert "did not run this check" not in reply.text and "won't run this probe" not in reply.text and len(launches) == 1                                      # 거절 없이 후보 하나를 시도했다


def test_a_declared_metered_command_cli_stays_refused(world, launches):
    from backend.accounts import store

    store.declare_billing(REGISTERED_CLI, "metered")
    reply = world.client.post(f"/api/registry/roster/{REGISTERED_CLI}/probe", json={}, headers=person(world.client))
    assert reply.status_code == 400 and "won't run this probe" in reply.text and launches == []


# ═══ mock 인스턴스도 진단 문을 비키지 않는다 (1회차 리뷰 P0) ═══════════════════════════════════════
# 두 진단은 앱의 어댑터 공장이 아니라 `build_adapter(entry)` 로 실제 어댑터(HTTP 어댑터 · 벤더 CLI)를 직접 만들어 부른다. 그래서 "mock 이면 돈이 나갈 수 없다" 는 전제가 서지 않는다 -
# 환경 변수(`NABLA_MOCK`)만으로 문을 비키면 mock 서버에서도 브라우저 세션도 승인도 상한 증거도 없이 유료 요청이 나갔다.
@pytest.fixture
def mock_world(world, monkeypatch):
    monkeypatch.delenv("NABLA_SPEND_GATE")                  # 문을 켜는 스위치를 뗀다 - 이 인스턴스는 NABLA_MOCK 만 있는 mock 인스턴스다
    assert gate.inert() is True
    return world


def test_a_mock_instance_stops_a_paid_connection_test_until_a_browser_session_presses(mock_world):
    world = mock_world
    window = probe(world).json()                                                                                    # 증거 표가 비어 있다 -> 측정 창이다(누르기 전)
    assert window["ok"] is False and window["code"] == "needs_cost_approval" and window["cost"]["mode"] == "measure" and world.wire.sent == 0
    install(world.root, evidence=[evidence_row(ENTRY)])
    shown = probe(world).json()["cost"]
    assert shown["mode"] == "general" and world.wire.sent == 0
    press = {"confirm": True, "reservation_usd_milli": shown["reservation_usd_milli"]}
    assert probe(world, press=press, headers=token()).status_code == 403 and world.wire.sent == 0                 # 토큰은 mock 인스턴스에서도 누를 수 없다
    assert probe(world, press=press, headers={}).status_code in (401, 403) and world.wire.sent == 0               # 인증 없음도 마찬가지다
    done = probe(world, press=press).json()
    assert done["ok"] is True and world.wire.sent == 1 and world.wire.requests[0]["max_tokens"] == ENTRY["api"]["max_tokens"]      # 누른 한 번만 나가고 훅이 달렸다
    assert len(gate.list_approvals(scope="diagnostic", states=None)) == 1


def test_a_mock_instance_refuses_a_paid_connection_test_it_cannot_cap(mock_world):
    world = mock_world
    no_price = paid_entry("no-price-api", model="no-price", price=None)
    install(world.root, entries=[no_price], evidence=[evidence_row(no_price)])
    refused = probe(world, entry=no_price).json()
    assert refused["code"] == "cost_bound_unavailable" and refused["reason"] == "price" and world.wire.sent == 0
    cli = probe(world, entry=cli_entry("vendor-cli", command="claude")).json()
    assert cli["code"] == "cost_bound_unavailable" and cli["reason"] == "transport" and world.wire.sent == 0


@needs_seed_roster
def test_a_mock_instance_refuses_the_agent_probe_of_an_agent_that_is_not_known_to_be_a_subscription(mock_world):
    """함수로만 잰다 - 문이 비키는 옛 동작에서는 이 판정이 None 이라 실제 벤더 CLI 를 띄웠을 것이다(그 길을 시험으로 걷지 않는다)."""
    from backend import roster

    doc = roster.get_agent("codex")
    assert diag.agent_refusal(doc, roster.model_entry(doc)).startswith("Nabla does not know how Codex is billed")
