"""`nabla run` 의 검증 미통과 — 요약 줄 · 종료 코드 3 · `--json` · 재개 (D410 · D411).

종료 코드 0 · 1 · 2 는 그대로다(rocket-designer 가 0 이 아니면 실패로 읽는다). 검증 미통과만 3 이라, 스크립트가 "일이 안 됐다" 와
"일은 됐는데 검증이 안 됐다" 를 갈라 읽을 수 있다. 모델 호출 0 — mock 어댑터에 판정을 스크립트로 준다.
"""
from __future__ import annotations

import json
import re
import shutil

import pytest

from backend import cli, storage
from backend.executor.adapters.base import AdapterResult
from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import REGISTRY, edge, node, team

V = {"verdict": "pass|fail", "failed_items": "list", "feedback": "str", "verified_summary": "str"}
# 레포 밖 소비자(rocket-designer)가 정규식으로 파싱하는 동결 계약 — 새 줄은 이 셋에 걸리면 안 된다(불변식 6)
_CONTRACT = [re.compile(r"^▸\s+(\S+)\s+(?:시작|start)\b"),
             re.compile(r"^[✓✗]\s+(\S+)\s+(ok|failed|timeout|parse_error|stopped)(?:\s|$)"),
             re.compile(r"^↺\s+(?:루프\s+|loop\s+)?(\S+)")]


def _fail(*items: str) -> str:
    return json.dumps({"verdict": "fail", "failed_items": list(items), "feedback": "redo", "verified_summary": ""})


def _pass(report: str) -> str:
    return json.dumps({"verdict": "pass", "failed_items": [], "feedback": "", "verified_summary": report})


def _scan() -> dict:
    judge = node("fact_check", output_contract="structured_json", output_schema=dict(V), display_field="verified_summary")
    return team([node("web_research"), node("summarize"), judge],
                [edge("web_research", "summarize"), edge("summarize", "fact_check"),
                 edge("fact_check", "summarize", condition="output.verdict != 'pass'", max_iterations=2)],
                "fact_check")


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    shutil.copytree(REGISTRY, tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir()
    return tmp_path


def _script(monkeypatch, scripted: dict, factory=None):
    monkeypatch.setattr(cli, "_factory", lambda mock: (factory or (lambda e: MockAdapter(e, scripted=scripted))))


def _team_file(tmp_path, struct: dict):
    path = tmp_path / "team.json"
    path.write_text(json.dumps(struct, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _run(cli_env, capsys, *extra):
    code = cli.main(["run", _team_file(cli_env, _scan()), "research it", "--mock", *extra])
    out = capsys.readouterr()
    return code, out.out, out.err


FAILING = {"fact_check": [_fail("claim A is unverifiable", "claim B is wrong")] * 3,
           "summarize": ["draft 1", "draft 2", "draft 3"]}


def test_exit_code_three_is_verification_failed_and_the_other_codes_stay(cli_env, capsys, monkeypatch):
    assert cli.EXIT_VERIFICATION_FAILED == 3
    _script(monkeypatch, FAILING)
    code, out, err = _run(cli_env, capsys)
    assert code == 3
    assert out.startswith("⚠ UNVERIFIED"), "stdout 의 첫 줄이 검증되지 않았다고 말한다"
    assert out.rstrip().endswith("draft 3")
    _script(monkeypatch, {"fact_check": [_fail("x"), _pass("THE REPORT")]})
    code, out, _ = _run(cli_env, capsys)
    assert (code, out.strip()) == (0, "THE REPORT"), "통과하면 보고서 본문이 stdout 이고 종료 코드는 0 이다"
    _script(monkeypatch, {}, factory=lambda e: _Dies(e, "summarize"))
    code, out, _ = _run(cli_env, capsys)
    assert code == 1, "노드가 실패한 run 은 종전대로 1 이다 — 3 과 갈린다"
    assert cli.main(["run", "no-such-team", "q", "--mock"]) == 2


class _Dies(MockAdapter):
    def __init__(self, entry, dead):
        super().__init__(entry)
        self._dead = dead

    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == self._dead:
            return AdapterResult(text="", duration=0.0, ok=False, error="boom")
        return await super().call(prompt, node_spec, ws, **kw)


def test_the_summary_line_names_the_status_and_counts_the_failed_items(cli_env, capsys, monkeypatch):
    _script(monkeypatch, FAILING)
    _, _, err = _run(cli_env, capsys)
    lines = err.splitlines()
    summary = [ln for ln in lines if ln.startswith("— ")]
    assert len(summary) == 1
    assert re.fullmatch(r"— verification_failed · 7 calls · [\d.]+s(?: · \$[\d.]+)? · 2 failed items · run_id=[0-9a-f]{12}", summary[0]), summary[0]
    assert any(ln.startswith("⚠ Verification not passed — 'fact_check' verdict unresolved after 2/2 rework rounds") for ln in lines)
    # 동결된 줄(▸ ✓ ✗ ↺)은 그대로이고 새 줄은 그 정규식에 걸리지 않는다
    assert [ln for ln in lines if _CONTRACT[0].match(ln)], "노드 시작 줄이 그대로 나온다"
    assert not any(rx.match(summary[0]) for rx in _CONTRACT)


def test_the_summary_line_says_so_when_no_failed_item_was_listed(cli_env, capsys, monkeypatch):
    none = json.dumps({"verdict": "fail", "failed_items": [], "feedback": "no", "verified_summary": ""})
    _script(monkeypatch, {"fact_check": [none] * 3})
    _, _, err = _run(cli_env, capsys)
    assert " · no failed items listed · run_id=" in err


def test_json_output_carries_the_status_and_the_marked_final(cli_env, capsys, monkeypatch):
    _script(monkeypatch, FAILING)
    code, out, _ = _run(cli_env, capsys, "--json")
    run = json.loads(out)
    assert code == 3 and run["status"] == "verification_failed"
    assert run["final_output"].startswith("⚠ UNVERIFIED") and run["outcome"]["unresolved"][0]["checker"] == "fact_check"


def test_resume_is_not_refused_and_does_not_forgive_the_failure(cli_env, capsys, monkeypatch):
    _script(monkeypatch, FAILING)
    code, out, _ = _run(cli_env, capsys, "--json")
    first = json.loads(out)
    assert code == 3
    _script(monkeypatch, {"fact_check": [_pass("SHOULD NOT BE ASKED")]})
    code = cli.main(["resume", first["run_id"], "--mock", "--json"])
    resumed = capsys.readouterr()
    assert code == 3, resumed.err[-400:]
    assert "already completed" not in resumed.err
    run = json.loads(resumed.out)
    assert run["resumed_from"] == first["run_id"] and run["totals"]["calls"] == 0 and run["status"] == "verification_failed"


def _two_judges() -> dict:
    """작성자 → 판정 1 → 판정 2, 둘 다 작성자에게 되돌린다 — 두 판정자가 같은 지적을 하면 같은 항목이 겹친다."""
    judge = dict(output_contract="structured_json", output_schema=dict(V))
    return team([node("w"), node("j1", **judge), node("j2", **judge)],
                [edge("w", "j1"), edge("j1", "j2"),
                 edge("j1", "w", condition="output.verdict != 'pass'", max_iterations=1),
                 edge("j2", "w", condition="output.verdict != 'pass'", max_iterations=1)], "j2")


def test_the_summary_counts_what_the_final_result_lists(cli_env, capsys, monkeypatch):
    same = _fail("claim A is wrong")
    _script(monkeypatch, {"j1": [same] * 4, "j2": [same] * 4})
    code = cli.main(["run", _team_file(cli_env, _two_judges()), "q", "--mock"])
    out = capsys.readouterr()
    assert code == 3
    assert " · 1 failed item · run_id=" in out.err and "Failed items (1):" in out.out, "같은 지적은 두 판정자가 해도 한 번이다"
