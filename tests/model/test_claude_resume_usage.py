"""재개한 claude 세션의 토큰·비용은 그 호출 몫만 싣는다 — 세션 누계를 다시 세지 않는다.

`--resume` 한 호출의 결과에서 `usage` 는 그 호출 몫이지만 `modelUsage` 와 `total_cost_usd` 는 **세션 누계**다(2026-09-29 실측,
claude 2.1.284, 격리 플래그를 단 실제 어댑터 경로). 어댑터는 `modelUsage` 합이 `usage` 보다 크면 그 합을 쓰는 규칙(D130)과
`total_cost_usd` 를 그대로 싣는 규칙 때문에, 이어 말한 호출(A2)을 입력 58,322·출력 549·$0.0226 으로 적었다 — 이번 몫은
29,458·95·$0.0045584 였다. 실 run 15cd146ebcc2 에서 관리자의 둘째 호출이 첫 호출 몫을 다시 실어 비용이 45%, 토큰 합계가
23% 부풀었다.

표본 A1·A2 는 그 실측 기록의 결과 객체에서 계량에 쓰는 칸만 옮겼다(수는 그대로).
"""
from __future__ import annotations

import asyncio
import json
import os
import uuid
from pathlib import Path

import pytest

from backend.executor.adapters import claude_cli
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult

from _paths import REPO_ROOT

SID = "970a98b2-d224-4ceb-bf32-646ce0c864c7"      # 실측 세션 id
HAIKU, SONNET = "claude-haiku-4-5", "claude-sonnet-5"


def _result(text: str, usage: dict, model_usage: dict, total: float, sid: str = SID) -> dict:
    return {"type": "result", "subtype": "success", "is_error": False, "result": text, "session_id": sid,
            "num_turns": 1, "total_cost_usd": total, "usage": usage, "modelUsage": model_usage}


def _row(inp: int, read: int, created: int, out: int, cost: float) -> dict:
    return {"inputTokens": inp, "cacheReadInputTokens": read, "cacheCreationInputTokens": created,
            "outputTokens": out, "costUSD": cost}


def _usage(inp: int, read: int, created: int, out: int) -> dict:
    return {"input_tokens": inp, "cache_read_input_tokens": read, "cache_creation_input_tokens": created,
            "output_tokens": out}


# 새 세션(`--session-id`) — 누계가 곧 이번 몫이다
A1 = _result("ALPHA", _usage(10, 22064, 6790, 454), {HAIKU: _row(10, 22064, 6790, 454, 0.0180664)}, 0.0180664)
# 같은 세션을 `--resume` — usage 는 이번 몫, modelUsage·total_cost_usd 는 A1 을 더한 누계
A2 = _result("BETA", _usage(10, 28854, 594, 95), {HAIKU: _row(20, 50918, 7384, 549, 0.0226248)}, 0.0226248)
A2_SHARE = {"input": 10 + 28854 + 594, "output": 95, "cached": 28854 + 594, "requests": 1}   # 29,458 · 95 · 29,448
A2_COST = 0.0226248 - 0.0180664                                                               # 0.0045584
# 가를 수 없는 재개 — 주 루프(`usage`)만 싣고, 자식·보조 모델 몫을 모르므로 하한 표지를 단다
A2_FLOOR = {**A2_SHARE, "incomplete": True}

AD = ClaudeCLIAdapter({"id": "claude-code", "command": "claude"})


@pytest.fixture
def home(monkeypatch, tmp_path) -> Path:
    """이 테스트만의 CLI 격리 홈 — 표본들이 실측 세션 id 하나를 나눠 쓰므로 테스트끼리 커서가 섞이지 않게 한다."""
    root = tmp_path / "cli-home"
    monkeypatch.setenv("NABLA_CLI_HOME", str(root))
    return root


def _parse(obj: dict, session, *, resumed: bool, tracked: bool = True):
    return AD._parse(ProcResult(0, json.dumps(obj), "", 0.1, False), session, resumed=resumed, tracked=tracked)


def _cursor(root: Path, sid: str = SID) -> Path:
    return root / "usage-cursors" / "claude" / f"{sid}.json"


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_a_new_session_reads_as_before_and_leaves_the_cumulative_cursor(home):
    res = _parse(A1, SID, resumed=False)
    assert res.tokens == {"input": 28864, "output": 454, "cached": 28854, "requests": 1}
    assert res.cost_usd == pytest.approx(0.0180664)
    cur = _read(_cursor(home))
    assert cur["tokens"] == {"input": 28864, "output": 454, "cached": 28854}
    assert cur["cost_usd"] == pytest.approx(0.0180664)
    assert cur["models"] == {HAIKU: {"input": 28864, "output": 454, "cost_usd": 0.0180664}}


def test_a_resumed_call_records_only_its_own_share(home):
    _parse(A1, SID, resumed=False)
    res = _parse(A2, SID, resumed=True)
    assert res.ok and res.text == "BETA"
    assert res.tokens == A2_SHARE
    assert res.cost_usd == pytest.approx(A2_COST, abs=1e-9)
    assert "models" not in res.native
    cur = _read(_cursor(home))                      # 커서는 새 누계로 — 다음 재개는 A2 에서 뺀다
    assert cur["tokens"] == {"input": 58322, "output": 549, "cached": 58302}
    assert cur["cost_usd"] == pytest.approx(0.0226248)


def test_a_resumed_call_without_a_cursor_records_the_main_loop_and_an_unknown_cost(home):
    """커서 전의 세션·지운 커서·다른 CLI 홈 — 누계를 가를 수 없다. 이번 호출의 `usage`(주 루프)를 하한으로 싣고 비용은 미상이다."""
    res = _parse(A2, SID, resumed=True)
    assert res.tokens == A2_FLOOR
    assert res.cost_usd is None                     # 모른다 — 0 원이 아니다
    assert "models" not in res.native
    assert _cursor(home).is_file()                  # 그리고 커서를 남겨 다음 호출은 정확하다
    a3 = _result("GAMMA", _usage(10, 29448, 200, 60),
                 {HAIKU: _row(30, 50918 + 29448, 7384 + 200, 549 + 60, 0.0266248)}, 0.0266248)
    res3 = _parse(a3, SID, resumed=True)
    assert res3.tokens == {"input": 10 + 29448 + 200, "output": 60, "cached": 29448 + 200, "requests": 1}
    assert res3.cost_usd == pytest.approx(0.004, abs=1e-9)


@pytest.mark.parametrize("sid", ["not-a-uuid", "..\\..\\escape", "../escape", SID.upper(), SID + "\n", ""])
def test_a_session_id_that_is_not_a_canonical_uuid_gets_no_cursor(home, tmp_path, sid):
    """이름으로 경로를 만드는 자리다(D117) — 정규형 uuid 가 아니면 읽지도 쓰지도 않는다(폴백으로 싣는다)."""
    res = _parse({**A2, "session_id": sid}, sid, resumed=True)
    assert res.tokens == A2_FLOOR and res.cost_usd is None
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


@pytest.mark.parametrize("ahead", ["output", "cost", "model"])
def test_a_cumulative_that_went_down_falls_back_and_rewrites_the_cursor(home, ahead):
    """누계가 줄었다 = CLI 가 새로 셌거나 커서가 다른 것의 것이다. 차를 믿지 않고 커서 없는 재개처럼 싣는다.
    경우마다 한 칸만 커서가 앞선다(나머지는 A2 의 누계와 같다)."""
    rows = {HAIKU: _row(20, 50918, 7384, 9999 if ahead == "output" else 549, 0.0226248)}
    if ahead == "model":
        rows[SONNET] = _row(0, 0, 0, 0, 0.0)          # 커서에만 있는 모델 — 누계에서 행이 사라졌다
    _parse(_result("OLD", _usage(1, 0, 0, 1), rows, 0.5 if ahead == "cost" else 0.0226248), SID, resumed=False)
    res = _parse(A2, SID, resumed=True)
    assert res.tokens == A2_FLOOR and res.cost_usd is None
    cur = _read(_cursor(home))
    assert cur["tokens"]["output"] == 549 and cur["cost_usd"] == pytest.approx(0.0226248)
    assert set(cur["models"]) == {HAIKU}


def test_a_share_smaller_than_the_main_loop_is_not_trusted(home):
    """누계의 차는 이번 호출의 주 루프(`usage`)보다 작을 수 없다. 작으면 CLI 가 이번 몫만 냈거나(2026-09-08 의 재개 기록은
    비용이 이번 몫이었다) 커서가 틀린 것이다 — 그 차로 적으면 덜 센다. 여기서는 누계가 주 루프와 똑같으니 CLI 가 앞 누계를
    되살리지 않은 판이다: 이번 몫을 그대로 싣고 비용도 믿는다."""
    _parse(_result("1", _usage(10, 28854, 0, 50), {HAIKU: _row(10, 28854, 0, 50, 0.001)}, 0.001), SID, resumed=False)
    own = _result("2", _usage(10, 39990, 0, 100), {HAIKU: _row(10, 39990, 0, 100, 0.01)}, 0.01)   # 이번 몫만 낸 판
    res = _parse(own, SID, resumed=True)
    assert res.tokens == {"input": 40000, "output": 100, "cached": 39990, "requests": 1}
    assert res.cost_usd == pytest.approx(0.01)       # 차($0.009)가 아니라 이번 몫($0.01)
    assert _read(_cursor(home))["cost_usd"] == pytest.approx(0.01)


def test_a_share_smaller_than_the_main_loop_with_a_larger_cumulative_is_a_floor(home):
    """차가 주 루프보다 작은데 누계는 주 루프보다 크다 — 커서가 틀렸다. 주 루프를 하한으로 싣고 비용은 미상이다."""
    _parse(_result("1", _usage(10, 50000, 0, 500), {HAIKU: _row(10, 50000, 0, 500, 0.05)}, 0.05), SID, resumed=False)
    grown = _result("2", _usage(10, 39990, 0, 100), {HAIKU: _row(20, 60000, 0, 520, 0.06)}, 0.06)   # 차 10,010 < 주 루프 40,000
    res = _parse(grown, SID, resumed=True)
    assert res.tokens == {"input": 40000, "output": 100, "cached": 39990, "requests": 1, "incomplete": True}
    assert res.cost_usd is None


@pytest.mark.parametrize("bad", [{"cost_usd": float("nan")}, {"cost_usd": -0.5}, {"cost_usd": float("inf")},
                                 {"v": True}, {"models": {HAIKU: {"input": 1, "output": 1, "cost_usd": -1.0}}}])
def test_a_cursor_with_an_impossible_amount_is_treated_as_no_cursor(home, bad):
    """금액은 유한한 0 이상의 수여야 하고 판 번호는 정수 1 이다(`True == 1` 이라도 불리언은 받지 않는다)."""
    doc = {"v": 1, "tokens": {"input": 28864, "output": 454, "cached": 28854},
           "models": {HAIKU: {"input": 28864, "output": 454, "cost_usd": 0.0180664}}, "cost_usd": 0.0180664, **bad}
    _cursor(home).parent.mkdir(parents=True)
    _cursor(home).write_text(json.dumps(doc), encoding="utf-8")
    res = _parse(A2, SID, resumed=True)
    assert res.tokens == A2_FLOOR and res.cost_usd is None


def test_a_stateless_call_reads_as_before_and_leaves_no_cursor(home):
    res = _parse(A1, None, resumed=False, tracked=False)
    assert res.tokens == {"input": 28864, "output": 454, "cached": 28854, "requests": 1}
    assert res.cost_usd == pytest.approx(0.0180664)
    assert not (home / "usage-cursors").exists()


def test_per_model_shares_are_deltas_and_rows_without_a_share_are_dropped(home):
    """자식이 다른 모델로 돈 세션 — 모델별 몫(`native.models`)도 누계라 차로 싣는다. 이번 호출에 안 쓴 모델의 행(차 0)은 뺀다."""
    sid = "5974c645-ae93-4a33-950e-2e18e28c62ae"
    first = _result("1", _usage(100, 900, 0, 50),
                    {SONNET: _row(100, 900, 0, 50, 0.01), HAIKU: _row(4000, 1000, 0, 700, 0.02)}, 0.03, sid)
    res1 = _parse(first, sid, resumed=False)
    assert res1.native["models"] == {SONNET: {"input": 1000, "output": 50, "cost_usd": 0.01},
                                     HAIKU: {"input": 5000, "output": 700, "cost_usd": 0.02}}   # 새 세션은 종전 그대로
    # 둘째: 주 루프(sonnet)만 돌았다 — haiku 의 차는 0 이라 행이 빠지고, 한 모델만 남으면 모델별 몫을 싣지 않는다
    second = _result("2", _usage(10, 1000, 0, 30),
                     {SONNET: _row(110, 1900, 0, 80, 0.015), HAIKU: _row(4000, 1000, 0, 700, 0.02)}, 0.035, sid)
    res2 = _parse(second, sid, resumed=True)
    assert res2.tokens == {"input": 1010, "output": 30, "cached": 1000, "requests": 1}
    assert res2.cost_usd == pytest.approx(0.005, abs=1e-9)
    assert "models" not in res2.native
    # 셋째: 자식(haiku)도 돌았다 — 합계는 주 루프(usage)보다 크고, 모델별 몫은 둘 다 차다
    third = _result("3", _usage(10, 1000, 0, 20),
                    {SONNET: _row(120, 2900, 0, 100, 0.02), HAIKU: _row(5000, 2000, 0, 900, 0.03)}, 0.05, sid)
    res3 = _parse(third, sid, resumed=True)
    assert res3.tokens == {"input": 3010, "output": 220, "cached": 2000, "requests": 1}
    assert res3.cost_usd == pytest.approx(0.015, abs=1e-9)
    shares = res3.native["models"]
    assert set(shares) == {SONNET, HAIKU}
    assert (shares[SONNET]["input"], shares[SONNET]["output"]) == (1010, 20)
    assert (shares[HAIKU]["input"], shares[HAIKU]["output"]) == (2000, 200)
    assert shares[SONNET]["cost_usd"] == pytest.approx(0.005, abs=1e-9)
    assert shares[HAIKU]["cost_usd"] == pytest.approx(0.01, abs=1e-9)


def test_a_broken_cursor_is_treated_as_no_cursor(home):
    _cursor(home).parent.mkdir(parents=True)
    _cursor(home).write_text("{not json", encoding="utf-8")
    res = _parse(A2, SID, resumed=True)
    assert res.tokens == A2_FLOOR and res.cost_usd is None
    assert _read(_cursor(home))["tokens"]["input"] == 58322      # 새 누계로 갈아 둔다


def _without(obj: dict, *keys: str) -> dict:
    return {k: v for k, v in obj.items() if k not in keys}


# A2 뒤의 셋째 재개 — 누계는 A1+A2+A3, 이번 몫은 29,658·60·$0.004
A3 = _result("GAMMA", _usage(10, 29448, 200, 60), {HAIKU: _row(30, 50918 + 29448, 7384 + 200, 549 + 60, 0.0266248)},
             0.0266248)
A3_FLOOR = {"input": 10 + 29448 + 200, "output": 60, "cached": 29448 + 200, "requests": 1, "incomplete": True}


def test_a_resume_that_reports_no_totals_drops_the_cursor_so_the_next_one_does_not_recount_it(home):
    """누계(`modelUsage`·`total_cost_usd`)가 없는 재개는 주 루프를 하한으로 적는다. 옛 커서를 두면 다음 재개의 차가 그 몫을
    한 번 더 센다 — A3 가 A2+A3 를 적었다(검토 재현: 29,458·95 가 두 번). 커서를 지워 다음 재개도 하한으로 보낸다."""
    _parse(A1, SID, resumed=False)
    res2 = _parse(_without(A2, "modelUsage", "total_cost_usd"), SID, resumed=True)
    assert res2.tokens == A2_FLOOR and res2.cost_usd is None
    assert not _cursor(home).exists()
    res3 = _parse(A3, SID, resumed=True)
    assert res3.tokens == A3_FLOOR and res3.cost_usd is None       # A2 의 몫이 다시 실리지 않는다
    assert _read(_cursor(home))["tokens"]["input"] == 28864 + 29458 + 29658   # 그리고 다음 재개부터 정확하다


@pytest.mark.parametrize("usage", [None, _usage(0, 0, 0, 0)], ids=["no-usage", "zero-usage"])
def test_an_error_result_that_reports_nothing_keeps_the_cursor(home, usage):
    """아무것도 적지 못한 호출은 커서를 둔다 — 그 몫은 다음 재개의 차에 한 번 실린다. `usage` 가 없는 결과도, CLI 가 도중에
    죽을 때처럼 0 으로 채운 결과도 같다(러너도 0 만 든 호출을 "토큰 모름" 으로 센다). 예전엔 `modelUsage: {}` · `total_cost_usd: 0`
    인 오류 결과가 토큰 없는 커서로 좋은 커서를 덮어 다음 재개가 하한으로 떨어졌다."""
    _parse(A1, SID, resumed=False)
    err = {"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "", "session_id": SID,
           "modelUsage": {}, "total_cost_usd": 0, **({"usage": usage} if usage is not None else {})}
    res = _parse(err, SID, resumed=True)
    assert not res.ok and not res.tokens.get("input")
    assert _read(_cursor(home))["cost_usd"] == pytest.approx(0.0180664)     # A1 그대로
    res2 = _parse(A2, SID, resumed=True)
    assert res2.tokens == A2_SHARE and res2.cost_usd == pytest.approx(A2_COST, abs=1e-9)


def test_an_error_result_with_a_main_loop_but_no_totals_drops_the_cursor(home):
    """하한을 적은 오류 결과도 누계를 모르기는 같다 — 커서를 지운다(두면 다음 차가 그 하한을 다시 센다)."""
    _parse(A1, SID, resumed=False)
    err = {"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "", "session_id": SID,
           "usage": _usage(10, 100, 0, 5), "modelUsage": {}, "total_cost_usd": 0}
    res = _parse(err, SID, resumed=True)
    assert res.tokens["input"] == 110 and res.tokens["incomplete"] is True and res.cost_usd is None
    assert not _cursor(home).exists()
    assert _parse(A2, SID, resumed=True).tokens == A2_FLOOR


@pytest.mark.parametrize("body", [
    json.dumps({"v": 1, "tokens": {"input": 1, "output": 1, "cached": 0}, "models": {}, "cost_usd": 10 ** 400}),
    json.dumps({"v": 1, "tokens": None, "models": {HAIKU: {"input": 1, "output": 1, "cost_usd": 10 ** 400}},
                "cost_usd": None}),
    "[" * 200_000 + "]" * 200_000,
], ids=["huge-int-cost", "huge-int-model-cost", "deep-nesting"])    # 본문이 id 가 되면 PYTEST_CURRENT_TEST 가 env 한도를 넘는다
def test_a_cursor_that_cannot_be_read_never_fails_the_call(home, body):
    """float 로 못 바꾸는 큰 정수(OverflowError)·깊게 중첩된 JSON(RecursionError) — 예전엔 검사 도중의 예외가 `_parse` 밖으로
    나가 값을 받은 호출이 실패로 기록되고, 재시도가 같은 파일을 다시 읽었다. 커서가 없는 재개와 같게 싣고 새 누계로 갈아 둔다."""
    _cursor(home).parent.mkdir(parents=True)
    _cursor(home).write_text(body, encoding="utf-8")
    res = _parse(A2, SID, resumed=True)
    assert res.ok and res.tokens == A2_FLOOR and res.cost_usd is None
    assert _read(_cursor(home))["tokens"]["input"] == 58322


def test_the_adapter_resumes_with_the_cursor_it_left(monkeypatch, tmp_path, home):
    """배선 — `call` 이 새 세션이면 `--session-id` 로 커서를 남기고, 그 토큰으로 다시 부르면 `--resume` 으로 이어 차를 싣는다."""
    fake_home = tmp_path / "home"                    # 격리 설정이 실홈의 자격증명을 복사하지 않게
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: fake_home))
    seen: list[list[str]] = []

    async def fake(args, *, cwd, env, input_text=None, timeout=None, **_kw):
        seen.append(list(args))
        if "--resume" in args:
            obj = {**A2, "session_id": args[args.index("--resume") + 1]}
        else:                                        # 새 세션이면 준 id, 세션 없는 호출이면 CLI 가 고른 id
            obj = {**A1, "session_id": args[args.index("--session-id") + 1] if "--session-id" in args
                   else str(uuid.uuid4())}
        return ProcResult(0, json.dumps(obj), "", 0.1, False)

    monkeypatch.setattr(claude_cli, "run_cli", fake)
    ad = ClaudeCLIAdapter({"id": "claude-code", "command": "claude", "supports_session": True})
    node = {"id": "n", "memory": "session"}
    ws = tmp_path / "ws"
    ws.mkdir()
    first = asyncio.run(ad.call("p", node, ws))
    assert first.tokens["input"] == 28864 and first.cost_usd == pytest.approx(0.0180664)
    second = asyncio.run(ad.call("p", node, ws, resume_token=first.session_token))
    assert seen[1][seen[1].index("--resume") + 1] == first.session_token
    assert second.tokens == A2_SHARE
    assert second.cost_usd == pytest.approx(A2_COST, abs=1e-9)
    assert _cursor(home, first.session_token).is_file()
    # 세션 기억이 없는 노드는 이어 말할 수 없다 — 커서도 없다
    before = sorted(p.name for p in (home / "usage-cursors" / "claude").iterdir())
    asyncio.run(ad.call("p", {"id": "n"}, ws))
    assert "--no-session-persistence" in seen[2]
    assert sorted(p.name for p in (home / "usage-cursors" / "claude").iterdir()) == before


def test_cursors_land_in_the_sealed_cli_home_not_the_repo():
    """conftest 가 `NABLA_CLI_HOME` 을 세션 tmp 로 봉인한다 — 커서도 그 안에 생기고 레포의 `.cli-home` 에는 안 생긴다."""
    sid = str(uuid.uuid4())
    _parse({**A1, "session_id": sid}, sid, resumed=False)
    sealed = Path(os.environ["NABLA_CLI_HOME"]).resolve()
    path = _cursor(sealed, sid)
    try:
        assert path.is_file()
        assert (REPO_ROOT / ".cli-home").resolve() not in path.parents
        assert not _cursor(REPO_ROOT / ".cli-home", sid).exists()
    finally:
        path.unlink(missing_ok=True)                 # 세션 뿌리는 테스트끼리 나눠 쓴다
