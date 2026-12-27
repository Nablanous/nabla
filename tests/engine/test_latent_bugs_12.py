"""docs/domains/12 '알려진 잠복 버그' 6건 회귀 (2026-08-02 수정).

여섯 개가 한 성질을 공유한다 — **조용히 틀린다.** 예외도 로그도 없이 기본값으로
떨어지거나(①⑤), 사용자가 끈 설정이 되살아나거나(③), 선언한 폴백이 스킵된다(⑥).
그래서 번호까지 붙여 분류해두고도 오래 방치됐다. 여기서 각각을 잠근다.
"""
from __future__ import annotations

import argparse
import select
from typing import Any

import pytest

from backend import cli, sessions, storage
from backend.executor.team_runner import _fb_key


# ① `nabla ask` 에 --workspace 가 없어서 workspace=required 구조로 라우팅되면 무조건
#    exit 2 였다. 어느 구조로 갈지는 **라우터가** 정하므로 사용자가 피할 방법이 없었다.
def _doc(**over: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"id": "s1", "history": [["q", "a"]], "messages": []}
    d.update(over)
    return d


def test_cli_turn_preserves_web_mode_and_agent(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    sessions.save_doc(_doc(mode="agent", agent="phi"))    # 웹이 만든 세션
    sessions.save_doc(_doc())                              # CLI 한 턴 — 키 자체가 없다
    got = sessions.load_doc("s1")
    assert got["mode"] == "agent" and got["agent"] == "phi"


def test_explicit_web_clear_is_respected(tmp_path, monkeypatch):
    """키가 있고 null = '껐다'. 되살리면 사용자가 끈 설정이 부활한다(D34 계약).
    보존 규칙의 기준이 값이 아니라 **키의 존재**여야 하는 이유가 이 두 테스트다."""
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path)
    sessions.save_doc(_doc(mode="agent", agent="phi"))
    sessions.save_doc(_doc(mode="nabla", agent=None))      # 웹 PUT — agent 해제
    got = sessions.load_doc("s1")
    assert got["mode"] == "nabla" and got["agent"] is None


# ④ CSI 는 최종 바이트(0x40~0x7E)까지 이어진다. 숫자만 보던 픽커 파서는 Ctrl-→
#    (`\x1b[1;5C`)에서 `;` 를 만나 멈춰 꼬리 `5C` 를 검색어로 누출했다.
#    lineedit 은 같은 이유로 이미 고쳐져 있었다 — 파서가 두 벌이라 한쪽만 남았다.
@pytest.mark.parametrize("plan_mode", [True, False])
def test_resume_carries_plan_mode(monkeypatch, plan_mode):
    seen: dict[str, Any] = {}

    async def fake_execute(struct, query, args, routing=None, resume_from=None):
        seen["plan"] = getattr(args, "permission", "full") == "plan"
        return 0

    monkeypatch.setattr(cli, "_execute", fake_execute)
    monkeypatch.setattr(storage, "get_run", lambda rid: {
        "run_id": rid, "query": "q", "plan_mode": plan_mode, "status": "stopped",
        "structure": {"meta": {"id": "s"}, "graph": {"nodes": [], "edges": []}}})
    assert cli._cmd_resume(argparse.Namespace(run_id="r1", mock=True, json=False)) == 0
    assert seen["plan"] is plan_mode


# ⑥ 폴백 동일성 키가 모델 id 뿐이라, 같은 프로바이더 안의 강등
#    (claude-code:fable-5 → claude-code:sonnet-5)이 '동일 모델' 로 스킵됐다.
def test_fallback_key_distinguishes_submodels():
    cur = _fb_key("claude-code", {"id": "claude-code", "submodel": "claude-fable-5"})
    down = _fb_key("claude-code", {"id": "claude-code", "submodel": "claude-sonnet-5"})
    assert cur != down, "같은 프로바이더 안의 강등이 동일 모델로 취급되면 폴백이 죽는다"
    # submodel 미지정은 '어댑터 기본으로' 라는 별개 선언 — 실명과 같게 볼 이유가 없다
    assert _fb_key("codex", {"id": "codex"}) != _fb_key("codex", {"id": "codex",
                                                                  "submodel": "gpt-5.5"})
    assert _fb_key("codex", {"id": "codex"}) == _fb_key("codex", None)


def test_declared_fallbacks_are_reachable():
    """폴백을 **선언한** 노드는 첫 후보가 주 모델과 달라야 한다 — 같으면 무용이다.
    (delta 의 planner 가 `claude-fable-5 → claude-sonnet-5` 라 첫 폴백이 무용이던 사례.)

    ⚠️ 폴백 선언 자체는 강제하지 않는다. Δ 는 2026-08-05 에 **의도적으로 폴백을 뺐다** —
    실패 원인이 시간 초과였는데 모델을 갈아타 봐야 같은 일을 다른 모델에게 같은 조건으로
    다시 시키는 셈이라 비용만 두 배였다. 그 결정은 test_delta_sticks_to_its_configured_models
    가 잠근다.
    """
    # 예전엔 이름을 박은 구조(delta·psi·chi·phi·epsilon·nabla)만 storage 로 찾았는데 그 구조들은 이 레포에 없어
    # 한 노드도 안 보고 `or True` 로 통과했다. 이제 레포가 추적하는 팀 전부를 훑는다 — 출하 팀(프리셋 · 패턴 빌더)과 예시 팀
    # (`examples/`)이 없어져(2026-10-11) 시험 팀(`tests/_teams.py`)과 그래프 코퍼스(`tests/fixtures/graphs/`)만 남았다.
    # 검사 자체가 무용 폴백을 잡는지는 합성 노드로 잰다 — 선언이 하나도 없어도 공허하지 않다.
    import json

    from _paths import REPO_ROOT
    from _teams import ALL

    def useless(n: dict[str, Any]) -> bool:
        fbs = n.get("fallback_models") or []
        model = n.get("model") or {}
        return bool(fbs) and "id" in model and _fb_key(model["id"], model) == _fb_key(fbs[0]["id"], fbs[0])

    tracked: dict[str, dict[str, Any]] = {f"team:{build.__name__}": build() for build in ALL}
    for p in sorted((REPO_ROOT / "tests" / "fixtures" / "graphs").glob("*.json")):
        tracked[f"graph:{p.stem}"] = json.loads(p.read_text(encoding="utf-8"))
    assert tracked, "훑을 추적 팀을 못 찾았다 — 경로가 바뀌었나"
    bad = [f"{sid}.{n['id']}" for sid, s in tracked.items() for n in s["graph"]["nodes"] if useless(n)]
    assert not bad, f"첫 폴백이 주 모델과 같아 무용: {bad}"

    same = {"id": "x", "model": {"id": "claude-code", "submodel": "claude-sonnet-5"},
            "fallback_models": [{"id": "claude-code", "submodel": "claude-sonnet-5"}]}
    down = {**same, "fallback_models": [{"id": "claude-code", "submodel": "claude-haiku-4-5"}]}
    assert useless(same) and not useless(down)
