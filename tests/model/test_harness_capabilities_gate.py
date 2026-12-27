"""켜짐 판정 한 곳(D195 · agent-profiles PRD §7.3 · §12.1 의 「켜짐 판정」 줄).

표지(`D` · `F` · `NB` · `P` · `L`) × 측정 상태(빈 · `applied` · `failed` · 다른 판 · 판 모름)의 표를 잰다 — 지금 판에서 `applied` 인
`D` · `F` · `NB` · `P` 만 켜진다. 저장(`agent_specs`)과 실행 준비(`run_prep.prepare_structure` — Chat 의 즉석 구조)가 같은 함수로 같은
까닭을 내는지, 판이 바뀌어 꺼진 저장값은 저장을 막지 않고 실행이 거절하는지, `Clean` 이 꺼진 판에서 `Inherit` 으로 떨어지지 않는지도.
실 CLI 를 띄우지 않는다 — 지금 판은 `_agent_specs.make_world` 가 갈아 끼운다.
"""
from __future__ import annotations

import os

import pytest

from backend import agent_specs, harness_capabilities as caps, harness_catalog, harness_probe, roster, run_prep

from _agent_specs import VERSION, body, make_world, measured, real_matrix, set_status

MEASURES = [  # (상태 이름, (결과, 잰 판) 또는 None, 지금 판, 기대 까닭 — None 이면 켜진다)
    ("empty", None, VERSION, caps.NOT_VERIFIED),
    ("applied on this version", (caps.APPLIED, VERSION), VERSION, None),
    ("failed on this version", (caps.FAILED, VERSION), VERSION, caps.DID_NOT_APPLY),
    ("applied on another version", (caps.APPLIED, "2.0.0"), VERSION, caps.NOT_VERIFIED),
    ("failed on another version", (caps.FAILED, "2.0.0"), VERSION, caps.NOT_VERIFIED),
    ("version unknown", (caps.APPLIED, VERSION), None, caps.NOT_VERIFIED),
]


def _skeleton() -> dict:
    """추적 행렬에서 측정 칸을 모두 비운 뼈대 — 뒤 단계가 측정을 채워도 이 시험은 AP1 의 뼈대를 잰다."""
    matrix = real_matrix()
    for cell in matrix["cells"]:
        cell["measured"] = None
    return matrix


@pytest.mark.parametrize("status", caps.STATUSES)
@pytest.mark.parametrize("state, measure, now, reason", MEASURES, ids=[m[0] for m in MEASURES])
def test_a_cell_is_on_only_when_it_applied_on_the_version_installed_now(tmp_path, monkeypatch, status, state, measure,
                                                                        now, reason):
    matrix = set_status(_skeleton(), "claude", "model", status, limit="Fixture limit")
    if measure is not None:
        matrix = measured(matrix, "claude", ["model"], result=measure[0], version=measure[1])
    make_world(tmp_path, monkeypatch, matrix=matrix)
    verdict = caps.enabled("claude", "model", now)
    if status == "L":
        assert verdict == caps.Verdict(False, "Fixture limit")       # 측정과 무관하게 꺼진다 — 까닭은 행렬의 한 줄
    elif reason is None:
        assert verdict.enabled and verdict.reason is None
        assert verdict.note == ("Fixture limit" if status == "P" else None)   # 켜진 P 칸은 남는 자리를 한 줄로
    else:
        assert verdict == caps.Verdict(False, reason)


def test_the_skeleton_keeps_every_cell_off_including_partial_ones(tmp_path, monkeypatch):
    """AP1 의 뼈대(측정 칸이 빈 채)에서는 `P` 를 포함한 모든 칸이 꺼진다 — 측정 없이 켜지는 표지는 없다."""
    make_world(tmp_path, monkeypatch, matrix=_skeleton())
    statuses = set()
    for harness in caps.HARNESSES:
        for field in caps.FIELD_IDS:
            verdict = caps.enabled(harness, field, VERSION)
            status = caps.cell(harness, field)["status"]
            statuses.add(status)
            assert not verdict.enabled, (harness, field)
            assert verdict.reason == (caps.cell(harness, field)["limit_reason"] if status == "L" else caps.NOT_VERIFIED)
    assert statuses == set(caps.STATUSES)            # 다섯 표지가 모두 실제로 쓰이는 행렬로 잰다


def test_the_installed_version_is_read_only_when_a_measured_cell_could_turn_on(tmp_path, monkeypatch):
    make_world(tmp_path, monkeypatch, matrix=_skeleton())
    calls = []
    version = lambda: calls.append(1) or VERSION        # noqa: E731
    assert not any(v.enabled for v in caps.judge("claude", caps.FIELD_IDS, version).values())
    assert calls == []                                   # 측정이 하나도 없으면 실행 파일을 부르지 않는다
    make_world(tmp_path, monkeypatch, matrix=measured(_skeleton(), "claude", ["model"]))
    verdicts = caps.judge("claude", caps.FIELD_IDS, version)
    assert calls == [1] and verdicts["model"].enabled and not verdicts["effort"].enabled


def test_harness_level_refusals(tmp_path, monkeypatch):
    make_world(tmp_path, monkeypatch, overlay=())
    assert caps.available("claude") == caps.NOT_AVAILABLE           # 이 판의 Nabla 에 덮개 함수가 없다(AP1 전부)
    assert caps.available("antigravity") == caps.NOT_AVAILABLE      # D682 차단 해제 — 덮개 함수가 생길 때까지는 다른 하네스와 같다
    monkeypatch.setattr(caps, "OVERLAY_HARNESSES", frozenset(caps.HARNESSES))
    assert caps.available("claude") is None
    assert caps.available("antigravity") is None
    assert caps.available("grok") == caps.available(None) == "Agents can't be built on this harness yet"
    # 하네스 단 `blocked` 사유가 행렬에 적혀 있으면 덮개가 있더라도 그 문구로 거절한다
    blocked_doc = _skeleton()
    next(h for h in blocked_doc["harnesses"] if h["id"] == "prime-agent")["blocked"] = "Blocked by harness fixture policy"
    make_world(tmp_path / "blocked", monkeypatch, matrix=blocked_doc, overlay=caps.HARNESSES)
    assert caps.available("prime-agent") == "Blocked by harness fixture policy"


def test_the_shipped_build_has_no_overlay_yet():
    """AP1 은 덮개 함수가 없다 — 하네스마다의 단계(AP2 ~ AP8)가 더할 때까지 모든 프로필이 `Not available on this version` 이다."""
    assert caps.OVERLAY_HARNESSES == frozenset()


def test_the_installed_version_is_read_once_per_executable_file(tmp_path, monkeypatch):
    exe = tmp_path / "bin" / "claude.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"fixture binary")
    monkeypatch.setattr(harness_catalog, "installed_path", lambda command: str(exe) if command == "claude" else None)
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    seen = []

    def version_text(command, env, cwd):
        seen.append(command)
        return "2.1.300 (Claude Code)\n" if len(seen) < 3 else ""

    monkeypatch.setattr(harness_probe, "_version_text", version_text)
    monkeypatch.setattr(caps, "_versions", {})
    assert caps.current_version("claude") == caps.current_version("claude") == "2.1.300"
    assert seen == [str(exe)]                          # 경로 · 크기 · 수정 시각이 같으면 앞서 읽은 값
    exe.write_bytes(b"fixture binary, upgraded")
    os.utime(exe, (1, 1))
    assert caps.current_version("claude") == "2.1.300" and len(seen) == 2   # 실행 파일이 바뀌면 다시 읽는다
    exe.write_bytes(b"fixture binary, broken")
    assert caps.current_version("claude") is None and caps.current_version("claude") is None
    assert len(seen) == 4                              # 못 읽은 것은 기억하지 않는다
    assert caps.current_version("not-installed") is None


def _chat_refusal(agent_id: str) -> str:
    """Chat 의 즉석 구조(`runs_api._agent_solo_structure`)를 실행 준비에 넣었을 때의 거절 — 서버와 CLI 가 같은 한 곳을 지난다."""
    from backend import runs_api

    prepared = run_prep.prepare_structure(runs_api._agent_solo_structure(agent_id, roster.get_agent(agent_id)))
    assert not prepared.ok
    return prepared.detail()


def test_saving_and_running_refuse_with_the_same_reason(tmp_path, monkeypatch):
    from _agent_specs import write_matrix

    make_world(tmp_path, monkeypatch)
    made = agent_specs.create(body(engine={"model_id": "claude-code", "submodel": "claude-opus-5-5"}))
    aid = made["agent"]["id"]
    assert made["run_refusal"] is None                 # 덮개가 있는 판(시험의 OVERLAY)에서 실린 칸이 다 켜졌다
    write_matrix(measured(measured(_skeleton(), "claude"), "claude", ["model"], result=caps.FAILED))
    reason = "Model: Didn't apply on this version"
    assert agent_specs.run_refusal(roster.get_agent(aid)) == reason
    assert _chat_refusal(aid) == f"Agent '{aid}' can't run: {reason}"
    with pytest.raises(agent_specs.SpecError) as refused:
        agent_specs.create(body(name="Another assistant", engine={"model_id": "claude-code", "submodel": "claude-sonnet-5-5"}))
    assert str(refused.value) == reason
    other = agent_specs.create(body(name="Model left to the harness"))   # 모델 칸을 비우면 판정할 것이 없다
    assert other["run_refusal"] is None


def test_a_stored_value_switched_off_by_a_new_version_saves_but_does_not_run(tmp_path, monkeypatch):
    make_world(tmp_path, monkeypatch)
    made = agent_specs.create(body(engine={"model_id": "claude-code", "submodel": "claude-opus-5-5"},
                                   harness={"effort": "high"}))
    aid = made["agent"]["id"]
    monkeypatch.setattr(caps, "current_version", lambda command: "2.1.301")    # 하네스가 스스로 판을 올렸다
    kept = agent_specs.update(aid, {**body(name="Personal assistant (kept)", engine={"model_id": "claude-code",
                                                                                     "submodel": "claude-opus-5-5"},
                                           harness={"effort": "high"}), "base_revision": made["revision"]})
    assert kept["revision"] == made["revision"] + 1    # 값이 그대로인 칸은 저장을 막지 않는다(§4.4 의 2)
    why = agent_specs.run_refusal(roster.get_agent(aid))
    for label in ("Account sign-in", "Persona (append)", "Model", "Effort", "Clean base"):
        assert f"{label}: {caps.NOT_VERIFIED}" in why
    assert f"Agent '{aid}' can't run: " in _chat_refusal(aid)
    with pytest.raises(agent_specs.SpecError, match="Effort: Not verified on this version yet"):
        agent_specs.update(aid, {**body(name="Personal assistant (kept)", engine={"model_id": "claude-code",
                                                                                  "submodel": "claude-opus-5-5"},
                                        harness={"effort": "low"}), "base_revision": kept["revision"]})


def test_clean_never_falls_back_to_inherit(tmp_path, monkeypatch):
    matrix = measured(measured(_skeleton(), "claude"), "claude", ["base_clean"], result=caps.FAILED)
    make_world(tmp_path, monkeypatch, matrix=matrix)
    with pytest.raises(agent_specs.SpecError, match="^Clean base: Didn't apply on this version$"):
        agent_specs.create(body())                     # 바탕을 적지 않으면 Clean 이다 — 조용히 Inherit 으로 짓지 않는다
    inherit = agent_specs.create(body(name="Uses my settings", harness={"base_layer": "inherit"}))
    assert inherit["run_refusal"] is None              # 사람이 고른 Inherit 은 끄는 칸을 싣지 않는다
    make_world(tmp_path / "again", monkeypatch)
    clean = agent_specs.create(body())
    matrix = measured(measured(_skeleton(), "claude"), "claude", ["base_clean"], result=caps.FAILED)
    from _agent_specs import write_matrix

    write_matrix(matrix)
    assert agent_specs.run_refusal(roster.get_agent(clean["agent"]["id"])) == "Clean base: Didn't apply on this version"


def test_every_profile_is_refused_while_no_overlay_ships(tmp_path, monkeypatch):
    """AP1 그대로(덮개 함수 없음) — 행렬의 측정과 무관하게 만들기가 거절되고 이유는 하네스 단의 한 줄이다."""
    make_world(tmp_path, monkeypatch, overlay=())
    with pytest.raises(agent_specs.SpecError, match="^Claude Code: Not available on this version$"):
        agent_specs.create(body())
    with pytest.raises(agent_specs.SpecError, match="^Antigravity: Not available on this version$"):
        agent_specs.create(body(engine={"model_id": "antigravity"}, base_agent="agy"))
