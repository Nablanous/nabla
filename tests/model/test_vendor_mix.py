"""이종 벤더 한 팀 — claude·codex·grok 병렬 제안 → kimi 합류 → agy 검증 루프 (2026-09-25 어댑터 감사 후속).

어댑터는 `build_adapter` 가 만든 **진짜 어댑터**이고, 각 어댑터 모듈의 `run_cli` 만 벤더 모양의 가짜로
갈아끼운다(테스트 관례 — 55곳이 같은 자리를 패치한다). TeamRunner·mock 은 고치지 않고 공개 동작만 본다:
run.json 의 `call_executions`(벤더 태그·상태·오류)·`model_fallbacks`·`node_executions`·최종 출력, 그리고 가짜가
받은 프롬프트(합류 입력·루프 피드백).

여기서 잠그는 것:
- 합류 노드가 세 벤더의 답(폴백이 대신 낸 답 포함)을 전부 받는다.
- 검증 루프의 fail 피드백이 다음 회차 합류 프롬프트에 실리고 pass 에서 닫힌다.
- 호출 기록이 벤더별로 남는다 — 실패한 호출(grok 인증)도.
- 벤더마다 다른 실패 모양(JSON result 오류·JSONL 오류 줄·stderr·ERROR status·타임아웃·비JSON)이 상태 어휘
  `failed|timeout|parse_error` 와 쿼터/인증 분류로 떨어진다.
실 CLI·LLM·네트워크 0. 격리 홈과 실홈은 tmp 로 돌린다.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Optional

import pytest

from _paths import REPO_ROOT
from _models import load_models
from backend.composite import resolve_agents
from backend.executor.adapters import (antigravity_cli, build_adapter, claude_cli, codex_cli, grok_cli,
                                       kimi_cli)
from backend.executor.adapters.base import is_auth_error, is_quota_error
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.team_runner import TeamRunner

REGISTRY = REPO_ROOT / "registry"
MODELS = load_models(REGISTRY)
MARK = re.compile(r"ROLE:(\w+)")


@pytest.fixture(autouse=True)
def _hermetic_homes(monkeypatch, tmp_path):
    """격리 홈(NABLA_CLI_HOME)과 실홈(크레덴셜 원본)을 tmp 로 — 이 기계의 .cli-home·~/.claude 를 안 건드린다."""
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))


# ── 벤더 모양의 stdout ──────────────────────────────────────────────────
def _claude(text: str, *, is_error: bool = False) -> str:
    return json.dumps({"type": "result", "subtype": "success", "is_error": is_error, "result": text,
                       "usage": {"input_tokens": 11, "output_tokens": 7}, "session_id": "s-claude",
                       "total_cost_usd": 0.001})


def _codex(text: Optional[str] = None, *, error: Optional[str] = None, failed: bool = False) -> str:
    """`codex exec --json` 모양. `failed` 면 실제 실패 턴처럼 중간 서술 뒤에 `error` 와 `turn.failed` 로 닫는다(V2-A-2)."""
    lines = [json.dumps({"type": "thread.started", "thread_id": "thr-1"})]
    if error and not failed:
        lines.append(json.dumps({"type": "error", "message": error}))
    if text:
        lines.append(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}}))
    if failed:
        lines.append(json.dumps({"type": "error", "message": error}))
        lines.append(json.dumps({"type": "turn.failed", "error": {"message": error}}))
    else:
        lines.append(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 20, "output_tokens": 9}}))
    return "\n".join(lines)


def _kimi(text: str) -> str:
    return json.dumps({"role": "assistant", "content": [{"type": "text", "text": text}]})


def _agy(response: str, *, status: str = "SUCCESS", error: Optional[str] = None) -> str:
    result: dict[str, Any] = {"conversation_id": "c-1", "status": status, "response": response,
                              "usage": {"input_tokens": 3, "output_tokens": 4}}
    if error:
        result["error"] = error
    return "\n".join([json.dumps({"event": "init", "conversation_id": "c-1"}),
                      json.dumps({"event": "result", "result": result})])


def _prompt_of(args: list[str], input_text: Optional[str]) -> str:
    if input_text is not None:
        return input_text
    return args[args.index("-p") + 1] if "-p" in args else ""


class Vendors:
    """벤더 모듈 다섯의 `run_cli` 를 가짜로 — 노드는 프롬프트 속 `ROLE:<id>` 로 가른다."""

    def __init__(self, monkeypatch, script: dict[tuple[str, str], Any]):
        # script[(vendor, node)] = 호출마다 부를 함수(prompt, args) -> ProcResult (리스트면 차례로, 마지막 것 반복)
        self.script = script
        self.prompts: dict[tuple[str, str], list[str]] = {}
        for vendor, mod in (("claude", claude_cli), ("codex", codex_cli), ("kimi", kimi_cli),
                            ("grok", grok_cli), ("agy", antigravity_cli)):
            monkeypatch.setattr(mod, "run_cli", self._fake(vendor))

    def _fake(self, vendor: str):
        async def run(args, *, cwd, env, input_text=None, timeout=None, on_line=None, on_stderr_line=None, replay=None):
            prompt = _prompt_of(list(args), input_text)
            m = MARK.search(prompt)
            node = m.group(1) if m else "?"
            seen = self.prompts.setdefault((vendor, node), [])
            seen.append(prompt)
            step = self.script.get((vendor, node))
            if step is None:
                return ProcResult(1, "", f"unscripted call: {vendor}/{node}", 0.01)
            fn = step[min(len(seen) - 1, len(step) - 1)] if isinstance(step, list) else step
            return fn(prompt, list(args))
        return run


def _ok(stdout: str):
    return lambda _p, _a: ProcResult(0, stdout, "", 0.05)


def _codex_answer(text: str):
    def run(_p, args):
        if "-o" in args:
            Path(args[args.index("-o") + 1]).write_text(text, encoding="utf-8")
        return ProcResult(0, _codex(text), "", 0.05)
    return run


def _node(nid: str, model: dict, **kw) -> dict:
    return {"id": nid, "model": model, "role_prompt": f"ROLE:{nid} 맡은 일을 하라.",
            "output_contract": kw.pop("output_contract", "prose"), "memory": "stateless",
            "timeout_seconds": 30, **kw}


def _run(struct: dict, tmp_path: Path) -> dict:
    runner = TeamRunner(resolve_agents(struct), "로켓 노즐 팽창비를 추정하라",
                        registry_dir=REGISTRY, runs_root=tmp_path / "runs",
                        adapter_factory=build_adapter, models=MODELS, timeout_grace=0.0)
    return asyncio.run(runner.run())


# ── 한 팀: 병렬 제안(claude·codex·grok) → 합류(kimi) → 검증 루프(agy) ─────────
def _team() -> dict:
    edge = {"transfer": {"mode": "relay", "payload": "full", "visibility": {"source_identity": True}}}
    return {
        "meta": {"id": "vendor-mix", "name": "vendor-mix", "status": "draft"},
        "graph": {
            "nodes": [
                _node("p_claude", {"id": "claude-code"}),
                _node("p_codex", {"id": "codex"}),
                _node("p_grok", {"id": "grok-cli"}, fallback_models=[{"id": "codex"}]),
                _node("synth", {"id": "kimi"}),
                _node("check", {"id": "antigravity"}, output_contract="structured_json",
                      output_schema={"verdict": "pass|fail", "feedback": "str"}),
            ],
            "edges": [
                {"from": "p_claude", "to": "synth", **edge},
                {"from": "p_codex", "to": "synth", **edge},
                {"from": "p_grok", "to": "synth", **edge},
                {"from": "synth", "to": "check", **edge},
                {"from": "check", "to": "synth", "condition": "output.verdict != 'pass'",
                 "max_iterations": 3, **edge},
            ],
            "parallel_groups": [{"id": "proposals", "nodes": ["p_claude", "p_codex", "p_grok"], "rounds": 1}],
            "final_output": "synth",
        },
        "policy": {"max_parallel": 3, "retry_per_node": 1},
    }


def test_a_mixed_vendor_team_joins_every_answer_and_closes_its_loop(monkeypatch, tmp_path):
    grok_auth = lambda _p, _a: ProcResult(1, "", "You are not authenticated. Run `grok login`.", 0.05)  # noqa: E731

    def synth(prompt, _a):
        n = len(v.prompts[("kimi", "synth")])
        return ProcResult(0, _kimi(f"SYNTH v{n}: joined"), "", 0.05)

    v = Vendors(monkeypatch, {
        ("claude", "p_claude"): _ok(_claude("ANSWER-A from claude")),
        ("codex", "p_codex"): _codex_answer("ANSWER-B from codex"),
        ("grok", "p_grok"): grok_auth,
        ("codex", "p_grok"): _codex_answer("ANSWER-G via codex fallback"),
        ("kimi", "synth"): synth,
        ("agy", "check"): [
            _ok(_agy(json.dumps({"verdict": "fail", "feedback": "FEEDBACK-add-units"}))),
            _ok(_agy(json.dumps({"verdict": "pass", "feedback": "ok"}))),
        ],
    })
    run = _run(_team(), tmp_path)

    assert run["status"] == "completed", run.get("error")
    assert "SYNTH v2" in (run["final_output"] or "")
    # 합류: 첫 합류 프롬프트에 세 벤더의 답(폴백이 대신 낸 grok 자리 포함)이 다 있다
    first_join = v.prompts[("kimi", "synth")][0]
    for answer in ("ANSWER-A from claude", "ANSWER-B from codex", "ANSWER-G via codex fallback"):
        assert answer in first_join, answer
    # 루프: agy 의 fail 피드백이 다음 회차 합류 프롬프트에 실리고, pass 에서 닫힌다
    assert len(v.prompts[("kimi", "synth")]) == 2 and len(v.prompts[("agy", "check")]) == 2
    assert "FEEDBACK-add-units" in v.prompts[("kimi", "synth")][1]
    # 호출 기록은 벤더별로 — 실패한 grok 호출까지 남는다
    calls = run["call_executions"]
    assert {c["model"] for c in calls} == {"claude-code", "codex", "grok-cli", "kimi", "antigravity"}
    grok_calls = [c for c in calls if c["model"] == "grok-cli"]
    assert grok_calls and all(c["status"] == "failed" for c in grok_calls)
    assert all(is_auth_error(c.get("error")) and not is_quota_error(c.get("error")) for c in grok_calls)
    assert [c["node"] for c in calls if c["model"] == "codex"].count("p_grok") == 1
    # 폴백: grok → codex, 사유는 쿼터가 아니다
    fb = run["model_fallbacks"]
    assert len(fb) == 1 and fb[0]["node"] == "p_grok" and fb[0]["from"] == "grok-cli" and fb[0]["to"] == "codex"
    # 인증 실패는 같은 모델로 재시도하지 않고(`is_no_retry_error`) 사유를 `auth` 로 남긴다 — 쿼터로 적으면 사용자가 잔량을 보러 간다
    assert fb[0]["reason"] == "auth"
    assert len(grok_calls) == 1
    # 계량: 사용량을 준 벤더는 실측, 안 준 벤더(kimi 는 wire 파일이 없다)는 추정
    measured = {c["model"]: c["tokens_estimated"] for c in calls if c["status"] == "ok"}
    assert measured["claude-code"] is False and measured["codex"] is False and measured["antigravity"] is False
    assert measured["kimi"] is True


# ── 벤더별 실패 모양 → 상태 어휘·분류 ─────────────────────────────────────
def _solo(model: dict, **kw) -> dict:
    return {"meta": {"id": "solo-fail", "name": "solo-fail", "status": "draft"},
            "graph": {"nodes": [_node("n", model, **kw)], "edges": [], "final_output": "n"},
            "policy": {"retry_per_node": 1}}


def _codex_failure(error: str):
    return lambda _p, _a: ProcResult(1, _codex(error=error), "", 0.05)   # -o 를 못 썼다


def _codex_failed_turn(error: str, *, rc: int):
    """실패로 닫힌 턴 — 중간 서술(agent_message)이 있고 -o 파일에도 그 서술이 남은 모양(V2-A-2)."""
    narration = "I will start by reading the repository layout."

    def run(_p, args):
        if "-o" in args:
            Path(args[args.index("-o") + 1]).write_text(narration, encoding="utf-8")
        return ProcResult(rc, _codex(narration, error=error, failed=True), "", 0.05)
    return run


FAILURES = [
    # (벤더 키, 모델, 가짜, 기대 상태, 분류)
    ("claude", {"id": "claude-code"},
     _ok(_claude("Claude AI usage limit reached|1760000000", is_error=True)), "failed", "quota"),
    ("claude", {"id": "claude-code"},
     _ok(_claude("Invalid API key · Please run /login", is_error=True)), "failed", "auth"),
    ("codex", {"id": "codex"}, _codex_failure("You've hit your usage limit."), "failed", "quota"),
    # 턴이 실패로 닫혔는데 중간 서술이 있다 — 종료 코드가 1 이든 0 이든 답이 아니다(V2-A-2)
    ("codex", {"id": "codex"}, _codex_failed_turn("You've hit your usage limit. Try again later.", rc=1),
     "failed", "quota"),
    ("codex", {"id": "codex"}, _codex_failed_turn("You've hit your usage limit. Try again later.", rc=0),
     "failed", "quota"),
    ("codex", {"id": "codex"}, _codex_failed_turn("401 Unauthorized: your access token could not be refreshed", rc=1),
     "failed", "auth"),
    ("kimi", {"id": "kimi"}, lambda _p, _a: ProcResult(1, "", "auth.login_required", 0.05), "failed", "auth"),
    ("grok", {"id": "grok-cli"},
     lambda _p, _a: ProcResult(1, "", "You are not authenticated. Run `grok login`.", 0.05), "failed", "auth"),
    ("agy", {"id": "antigravity"},
     _ok(_agy("", status="ERROR", error="You are not logged into Antigravity.")), "failed", "auth"),
    ("codex", {"id": "codex"}, lambda _p, _a: ProcResult(-1, "", "timeout", 30.0, timed_out=True), "timeout", None),
]


@pytest.mark.parametrize("vendor,model,fake,status,kind", FAILURES,
                         ids=[f"{f[0]}-{f[3]}-{f[4]}" for f in FAILURES])
def test_each_vendor_failure_shape_lands_in_the_status_vocabulary(monkeypatch, tmp_path, vendor, model, fake,
                                                                  status, kind):
    Vendors(monkeypatch, {(vendor, "n"): fake})
    run = _run(_solo(model), tmp_path)
    assert run["status"] == "failed"
    last = run["node_executions"][-1]
    assert last["status"] == status
    err = last.get("error") or ""
    if kind == "quota":
        assert is_quota_error(err), err
    elif kind == "auth":
        assert is_auth_error(err) and not is_quota_error(err), err
    else:
        assert err == "timeout"


def test_a_quota_failure_falls_back_with_the_quota_reason(monkeypatch, tmp_path):
    Vendors(monkeypatch, {
        ("codex", "n"): _codex_failure("You've hit your usage limit."),
        ("kimi", "n"): _ok(_kimi("KIMI took over")),
    })
    run = _run(_solo({"id": "codex"}, fallback_models=[{"id": "kimi"}]), tmp_path)
    assert run["status"] == "completed" and "KIMI took over" in run["final_output"]
    fb = run["model_fallbacks"]
    assert len(fb) == 1 and fb[0]["reason"] == "quota" and fb[0]["to"] == "kimi"
    # 쿼터는 같은 모델 재시도가 없다 — codex 호출은 한 번
    assert [c["model"] for c in run["call_executions"]].count("codex") == 1


def test_a_verdict_that_is_not_json_is_a_parse_error_not_a_pass(monkeypatch, tmp_path):
    Vendors(monkeypatch, {("agy", "n"): _ok(_agy("Looks good to me, ship it."))})
    run = _run(_solo({"id": "antigravity"}, output_contract="structured_json",
                     output_schema={"verdict": "pass|fail", "feedback": "str"}), tmp_path)
    assert run["node_executions"][-1]["status"] == "parse_error"
    assert run["status"] == "failed"
