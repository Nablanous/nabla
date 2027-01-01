"""2026-12-13 모델 카탈로그 갱신이 이미 저장된 설정을 깨지 않는다 - 갱신 직전에 고를 수 있던 (행, 모델, 강도)를 얼린 표와 지금 레지스트리를 견준다.

얼린 표는 `fixtures/model-names-2026-12-12.json` 이다(갱신 직전 커밋의 `registry/models.json` 을 그 커밋의 `registry/model-catalog.json` 으로 투영한 것).
이 갱신에는 DB 마이그레이션이 없다 - 로스터 편 · 팀 문서 · 노드에 적힌 옛 모델 이름과 옛 강도는 글자 그대로 남는다. 그래서 표의 모든 값은 둘 중 하나여야 한다.

1. 지금도 목록에 있어 그대로 돈다(대체된 모델 · 기본에서 내려온 모델 포함).
2. 은퇴 표(`retire_after`)에 날짜와 함께 있어, 실행 전에 날짜가 든 사유로 멈춘다 - 카탈로그가 모르는 이름이 되어 벤더에서 뜻 모를 오류로 죽지 않는다.
   벤더가 실제로 내린 이름만 여기 온다(`RETIRED_BY_THIS_REFRESH`). 다른 모델로 조용히 바꿔 돌리지는 않는다 - 과금이 다른 모델로 넘어갈 수 있어서다.

표를 다시 굽지 않는다. 이름을 목록에서 빼야 하면 은퇴 표로 옮기고 `RETIRED_BY_THIS_REFRESH` 에 그 근거와 함께 적는다.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from _models import load_models
from _optional import needs, needs_seed_roster
from _paths import REPO_ROOT
from backend import availability, model_catalog, single, storage

BEFORE = json.loads((Path(__file__).parent / "fixtures" / "model-names-2026-12-12.json").read_text(encoding="utf-8"))["rows"]
#: 은퇴일이 2026-12-23 인 이름까지 모두 멈추는 첫날이다(은퇴일 당일은 경고만 낸다)
TODAY = date(2026, 12, 24)

#: 이 갱신이 은퇴로 옮긴 이름 → 은퇴일. Antigravity 의 셋은 공식 종료일(2026-11-02)이 지났고 `agy models` 가 더는 내지 않는다.
#: OpenCode 의 아홉은 2026-12-13 의 `opencode models --refresh` 목록에서 빠졌다.
#: grok-build-0.1 은 2026-12-27 에 옮겼다 - xAI 가 2026-11-19 에 API 에서 내렸다.
#: Codex 의 gpt-5.6-sol · gpt-5.6-terra 는 2026-12-31 에 옮겼다 - 2026-12-23 이후 ChatGPT 로그인 Codex 가 새 실행에서 두 이름을 거절한다.
RETIRED_BY_THIS_REFRESH = {
    "antigravity": {"Claude Sonnet 4.6 (Thinking)": "2026-11-02", "Claude Opus 4.6 (Thinking)": "2026-11-02", "GPT-OSS 120B (Medium)": "2026-11-02"},
    "codex": {"gpt-5.6-sol": "2026-12-23", "gpt-5.6-terra": "2026-12-23"},
    "grok-api": {"grok-build-0.1": "2026-11-19"},
    "openai-deep-research": {"o4-mini-deep-research": "2026-07-23", "o3-deep-research": "2026-07-23"},
    "opencode-acp": {f"opencode/{name}": "2026-12-13" for name in (
        "beam-free", "glm-5.3-flash-free", "longcat-2.5-preview-free", "nemotron-3-ultra-free", "minimax-m3.1-flash-free",
        "ll-alpha-free", "exo-free", "mimo-v2.5-free", "jev-1.13-free")},
}


@pytest.fixture(scope="module")
def now() -> dict[str, dict]:
    """지금 레지스트리의 투영 행(원본 이름 그대로) - 화면이 읽는 두 축 꼴은 `_view` 로 얻는다."""
    return {row["id"]: row for row in load_models()}


def _view(row: dict) -> dict:
    return single.split_submodel_efforts(row)


def _team(rid: str, picks: list[tuple[str, str | None]]) -> dict:
    nodes = [{"id": f"n{i}", "model": {"id": rid, "submodel": name}, **({"effort": effort} if effort else {})}
             for i, (name, effort) in enumerate(picks)]
    return {"graph": {"nodes": nodes}}


def test_the_frozen_table_covers_every_row_that_existed():
    assert len(BEFORE) > 20 and {"claude-code", "codex", "grok-cli", "antigravity", "opencode-acp", "kimi", "hermes"} <= set(BEFORE)
    assert sum(len(row["names"]) for row in BEFORE.values()) > 130


def test_every_row_and_every_name_is_still_listed_or_retired_with_a_date(now):
    assert set(BEFORE) <= set(now)                                            # 행(공급자)은 하나도 빠지지 않았다
    for rid, old in BEFORE.items():
        row = now[rid]
        gone = {name: (row.get("retire_after") or {}).get(name) for name in old["names"] if name not in row["submodels"]}
        assert gone == RETIRED_BY_THIS_REFRESH.get(rid, {}), rid              # 목록에서 빠진 이름은 은퇴 표에 그 날짜로 있다(표에 없으면 None)
        assert all(date.fromisoformat(day) <= TODAY for day in gone.values()), rid
        # 전에 이미 은퇴 표에 있던 이름과 날짜도 그대로다(지우면 그 이름이 카탈로그가 모르는 이름이 된다)
        assert old["retire_after"].items() <= (row.get("retire_after") or {}).items(), rid


#: 벤더가 실제로 받지 않는 과거 미검증 강도를 명시적으로 정리한 예외 — Codex 라이브 모델 캐시(`supported_reasoning_levels`)는 전 모델 low 부터 시작해 none 을 받지 않는다.
DROPPED_UNSUPPORTED_EFFORTS = {
    "codex": {"none"},
}


def test_every_effort_a_model_took_before_is_still_taken(now):
    """화면과 게이트(`single.supported_efforts`)가 읽는 두 축 꼴로 잰다 - 정리된 미지원 예외 밖의 (모델, 강도) 짝이 400 으로 바뀌지 않는다."""
    for rid, old in BEFORE.items():
        view = _view(now[rid])
        dropped = DROPPED_UNSUPPORTED_EFFORTS.get(rid, set())
        assert (set(old["efforts"]) - dropped) <= set(single.supported_efforts(view)), rid  # 모델을 안 고른 노드의 강도
        for name, efforts in old["picks"].items():
            if name in view["submodels"]:
                assert (set(efforts) - dropped) <= set(single.supported_efforts(view, name)), (rid, name)
            else:                                                             # 은퇴한 이름 - 어느 강도로 적혔든 은퇴 표의 이름으로 이어진다
                for effort in (None, *efforts):
                    assert availability.retired_name(now[rid], name, effort) in RETIRED_BY_THIS_REFRESH[rid], (rid, name, effort)


#: 얼린 표 뒤에 카탈로그에 새로 올린 이름 → 그 이름이 받는 강도(벤더가 알린 단계: Codex 는 모델 캐시 low~, Claude 와 Kimi 는 공식 문서)
NEWLY_LISTED = {
    "qwen-local": {"qwen4:35b-a3b": ["low", "high", "xhigh"]},   # 모델 카드의 단계에서 카탈로그의 낱말에 없는 off 를 뺀 것
    "antigravity": {"Gemini Helium": ["low", "medium", "high", "xhigh"]},
    "claude-code": {name: ["low", "medium", "high", "xhigh", "max"] for name in ("claude-fable-5-2", "claude-opus-5-6", "claude-sonnet-5-6")},
    "codex": {"gpt-6.3-astra": ["low", "medium", "high", "xhigh", "max", "ultra", "persistent"],
              **{name: ["low", "medium", "high", "xhigh", "max", "ultra"] for name in ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra")}},
    **{rid: {f"kimi-code/{name}": ["low", "high", "max"] for name in ("k3.2-flash", "k3.1-pro", "k3.1-pro-highspeed")} for rid in ("kimi", "kimi-acp")},
    "claude-api": {name: ["low", "medium", "high", "xhigh", "max"] for name in ("claude-opus-5-6", "claude-sonnet-5-6", "claude-fable-5-2")},
    "openai-api": {"gpt-6.3-astra": ["low", "medium", "high", "xhigh", "max"]},
    "gemini-api": {"gemini-helium": ["minimal", "low", "medium", "high", "xhigh"], "gemini-4-neon": ["low", "medium", "high", "xhigh"],
                   "gemini-4-hydrogen": ["low", "medium", "high", "xhigh"], "gemini-4-carbon": ["low", "medium", "high"]},
    **{rid: {"composer-2.5": ["low", "medium", "high"]} for rid in ("grok-cli", "grok-acp")},   # 문서가 강도를 말하지 않아 행의 공통 강도로 읽힌다
}


def test_a_name_this_refresh_added_takes_every_effort_its_row_took_before(now):
    """새로 올린 이름은 미지원 예외로 걷은 강도를 제외하고 행의 공통 강도를 모두 받는다."""
    found = {}
    for rid, old in BEFORE.items():
        view = _view(now[rid])
        dropped = DROPPED_UNSUPPORTED_EFFORTS.get(rid, set())
        known = set(old["picks"]) | {single.split_effort_suffix(name)[0] for name in old["retire_after"]}
        for name in view["submodels"]:
            if name in known:
                continue
            took = single.supported_efforts(view, name)
            assert (set(old["efforts"]) - dropped) <= set(took), (rid, name)  # 정리된 예외 외 행 공통 강도는 새 이름도 받는다
            assert not (dropped & set(took)), (rid, name)                     # 미지원 강도는 다시 들어오지 않는다
            for mode in ("isolated", "inherit"):                              # 게이트가 읽는 기준(`allowed_efforts`)도 같은 답이다
                assert single.allowed_efforts(view, name, harness_mode=mode) == took, (rid, name, mode)
            if took:
                found.setdefault(rid, {})[name] = took
    assert found == NEWLY_LISTED


def test_the_old_defaults_are_still_listed_and_the_new_default_takes_what_the_old_one_took(now):
    """기본이 바뀐 행(claude-code · codex)에서 옛 기본을 적어 둔 노드는 그대로 돌고, 모델 없이 강도만 적어 둔 상속 노드는 새 기본이 그 강도를 받는다."""
    changed = {}
    for rid, old in BEFORE.items():
        view = _view(now[rid])
        for key in ("default_submodel", "cli_model"):
            if old[key]:
                assert old[key] in view["submodels"], (rid, key, old[key])
        if not old["default_submodel"]:
            assert not view.get("default_submodel"), rid                      # 기본이 없던 행에 기본을 새로 만들지 않았다
            continue
        took = set(old["picks"][old["default_submodel"]])
        assert not old["default_effort"] or old["default_effort"] in took, rid
        assert took <= set(single.supported_efforts(view, view["default_submodel"])), rid
        if (view["default_submodel"], view.get("default_effort")) != (old["default_submodel"], old["default_effort"]):
            changed[rid] = (view["default_submodel"], view.get("default_effort"))
    assert changed == {"claude-code": ("claude-opus-5-6", "medium"), "codex": ("gpt-6.3-astra", "medium")}


def test_a_saved_team_pinned_to_an_old_pick_starts_or_stops_with_the_dated_reason(now):
    """실행 전 검사(`availability.unavailable_models_in`)를 옛 표의 모든 짝으로 돌린다 - 원본 이름으로 적힌 노드와 화면이 저장한 (모델, 강도) 노드 둘 다."""
    models = list(now.values())
    screen = [_view(row) for row in models]
    for rid, old in BEFORE.items():
        retired = RETIRED_BY_THIS_REFRESH.get(rid, {})
        raw = [(name, None) for name in old["names"]]
        want = [f"Node 'n{i}' → {rid}: model retired ({name}, {retired[name]} — {(TODAY - date.fromisoformat(retired[name])).days}d ago). Choose another model"
                for i, (name, _) in enumerate(raw) if name in retired]
        assert sorted(availability.unavailable_models_in(_team(rid, raw), models, today=TODAY)) == sorted(want), rid
        split = [(name, effort) for name, efforts in old["picks"].items() for effort in (efforts or [None])]
        blocked = availability.unavailable_models_in(_team(rid, split), screen, today=TODAY)
        stopped = {i for i, (name, effort) in enumerate(split) if availability.retired_name(now[rid], name, effort)}
        assert {line.split("'")[1] for line in blocked} == {f"n{i}" for i in stopped} and len(blocked) == len(stopped), rid
        assert all("model retired (" in line and "d ago)" in line for line in blocked), rid
        assert bool(stopped) == bool(retired), rid


def test_a_superseded_or_deprecated_model_still_runs_and_names_its_successor(now):
    """대체 표시는 목록에서 빼는 것이 아니다 - 그 이름은 계속 돌고 설계 도구(Del 의 모델 추천)가 후속 모델을 알려 준다.
    Codex 가 새 실행에서 거절하는 `gpt-5.6-sol` · `gpt-5.6-terra` 는 은퇴 표(`retire_after`)로 옮겨 날짜와 함께 시작 전에 멈춘다."""
    codex, claude = now["codex"], now["claude-code"]
    assert {"gpt-6-sol": "gpt-6.2-sol", "gpt-5.6-luna": "gpt-6-luna"}.items() <= codex["superseded_by"].items()
    assert {"claude-fable-5-1": "claude-fable-5-2", "claude-fable-5": "claude-fable-5-2"}.items() <= claude["superseded_by"].items()
    for row in (codex, claude):
        assert set(row["superseded_by"]) <= set(row["submodels"]) and not set(row["superseded_by"]) & set(row.get("retire_after") or {})
        assert row["default_submodel"] not in row["superseded_by"] and set(row["superseded_by"].values()) <= set(row["submodels"])
    # Codex 가 2026-12-23 이후 새 실행에서 거절하는 둘(2026-12-31 확인) - 날짜와 함께 시작 전에 멈추고 다른 모델로 바꿔 돌리지 않는다
    for name in ("gpt-5.6-sol", "gpt-5.6-terra"):
        assert name not in codex["submodels"] and codex["retire_after"][name] == "2026-12-23"
        assert name not in codex["superseded_by"]
    team = _team("codex", [("gpt-5.6-sol", "low"), ("gpt-5.6-terra", "max")])
    for day in (TODAY, date(2026, 12, 31), date(2027, 6, 1)):
        days = (day - date(2026, 12, 23)).days
        assert availability.unavailable_models_in(team, [codex], today=day) == [
            f"Node 'n0' → codex: model retired (gpt-5.6-sol, 2026-12-23 — {days}d ago). Choose another model",
            f"Node 'n1' → codex: model retired (gpt-5.6-terra, 2026-12-23 — {days}d ago). Choose another model",
        ]
    # 남은 대체 표시(`superseded_by`)와 OpenAI API 행의 같은 이름은 계속 돈다
    kept = _team("codex", [("gpt-6-sol", "low"), ("gpt-5.6-luna", "max")])
    assert availability.unavailable_models_in(kept, [codex], today=date(2026, 12, 31)) == []
    assert availability.retirement_warnings_in(kept, [codex], today=date(2026, 12, 31)) == []
    api_team = _team("openai-api", [("gpt-5.6-sol", "low"), ("gpt-5.6-terra", "max")])
    assert availability.unavailable_models_in(api_team, [now["openai-api"]], today=date(2026, 12, 31)) == []


def test_a_version_bump_drops_the_retired_names_from_a_refreshed_list_and_keeps_the_rest(tmp_path, now):
    """판 상승 병합(`bootstrap._merge_models`) - 앞 판에서 '모델 새로 고침'으로 목록을 고정해 둔 설치가 이 판으로 올라온다. 은퇴한 이름은 목록에서 빠지고
    (은퇴 표가 그 이름을 안다), 새로 고침이 더한 이름은 남고, 합친 행이 등록 불변식을 지난다. 파일을 옮겨 쓰는 마이그레이션은 없다."""
    from backend import bootstrap
    from tests.engine.test_bootstrap import _models, _write, make_seed

    tracked = {row["id"]: row for row in json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8"))}
    for rid, extra in (("antigravity", "Gemini 9.9 Flash (High)"), ("codex", "gpt-9-newest"), ("opencode-acp", "opencode/brand-new-free")):
        root = tmp_path / rid / "root"
        old_list = BEFORE[rid]["names"]
        shipped = {**tracked[rid], "submodels": old_list}                      # 앞 판이 출하한 목록 = 얼린 표
        bootstrap.ensure_root(root, make_seed(tmp_path / rid, "0.4.10", models=[shipped]), "0.4.10")
        rows = json.loads((root / "registry" / "models.json").read_text(encoding="utf-8"))
        rows[0]["submodels"] = [*old_list, extra]                              # 사용자가 새로 고침으로 고정한 목록
        _write(root / "registry" / "models.json", json.dumps(rows))
        out = bootstrap.ensure_root(root, make_seed(tmp_path / rid, "0.4.11", models=[tracked[rid]]), "0.4.11")
        assert not [w for w in out.get("warnings") or [] if rid in w], out
        row = model_catalog.project_row(_models(root)[rid])
        retired = RETIRED_BY_THIS_REFRESH.get(rid, {})
        assert row["submodels"] == [*now[rid]["submodels"], extra], rid       # 새 목록 + 사용자가 더한 이름
        assert not set(retired) & set(row["submodels"]) and retired.items() <= (row.get("retire_after") or {}).items(), rid
        assert storage.validate_model_entry(row, projected=True) == [], rid
        assert row.get("default_submodel") == now[rid].get("default_submodel") and row.get("cli_model") == now[rid].get("cli_model")


@needs_seed_roster
def test_an_agent_saved_on_an_old_or_retired_model_still_loads_and_only_a_new_pick_of_a_retired_one_is_refused(tmp_path, monkeypatch):
    """로스터 편은 읽을 때 검사하지 않는다 - 옛 이름을 적은 에이전트가 그대로 읽힌다. 은퇴한 이름은 새로 적을 때만 거절하고, 이미 적혀 있던 것은 다시 저장된다."""
    import shutil

    from backend import roster

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    saved = {"codex": "gpt-6.1-sol", "claude": "claude-sonnet-5-5", "agy": "Claude Opus 4.6 (Thinking)"}
    for base, submodel in saved.items():
        path = tmp_path / "registry" / "roster" / f"{base}.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc.update(id=f"{base}-saved", name=f"{base} saved", engine={**doc["engine"], "submodel": submodel})
        (path.parent / f"{base}-saved.json").write_text(json.dumps(doc), encoding="utf-8")
    for base, submodel in saved.items():
        assert roster.get_agent(f"{base}-saved")["engine"]["submodel"] == submodel
    old = roster.get_agent("agy-saved")
    roster._check_catalog_models(old, old)                                    # 이미 적혀 있던 은퇴 이름 - 묻지 않는다
    with pytest.raises(ValueError, match=r"Claude Opus 4\.6 \(Thinking\) \(discontinued 2026-11-02\)"):
        roster._check_catalog_models(old, {})
    for base in ("codex", "claude"):                                          # 대체되거나 기본에서 내려온 이름은 새로 적어도 된다
        roster._check_catalog_models(roster.get_agent(f"{base}-saved"), {})


#: 화면이 저장하는 두 축 표현(base + 강도)과 은퇴 표의 전체 표시명 - 같은 모델이다
SPLIT_RETIRED = ("GPT-OSS 120B", "medium", "GPT-OSS 120B (Medium)", "2026-11-02")


def test_a_retired_model_is_judged_the_same_in_its_full_name_and_in_two_axes(now):
    """은퇴한 Antigravity 모델을 전체 표시명으로 적든 두 축(base + 강도)으로 적든 같은 판정이다(2026-12-13 감사 P2) - 실행 전 검사 · 강도 문 · 신규
    등록 · Studio 의 정의 검사 넷 다. 두 축으로 적으면 그 base 의 강도 목록이 비어 강도 문구가 먼저 나가고 은퇴 사유 · 날짜가 사라졌다."""
    from backend import roster, runs_api

    base, effort, full, day = SPLIT_RETIRED
    raw, view = now["antigravity"], _view(now["antigravity"])
    days = (TODAY - date.fromisoformat(day)).days
    reason = f"model retired ({full}, {day} — {days}d ago). Choose another model"
    for entry in (raw, view):
        for submodel, level in ((full, None), (base, effort), (base, None), (base, "high")):
            assert availability.retired_reason(entry, submodel, level, today=TODAY) == reason, (submodel, level)
            assert roster.discontinued(entry, submodel, level) == f"{full} (discontinued {day})", (submodel, level)
        for alive in ("Gemini 4 Hydrogen", "Gemini 4 Hydrogen (High)", "Claude Opus 5.5", None, ""):
            assert availability.retired_reason(entry, alive, "high", today=TODAY) is None, alive
            assert roster.discontinued(entry, alive, "high") is None, alive
    # 은퇴일 당일까지는 멈추지 않는다(경고만) - 강도 문도 그날까지는 강도 문구다
    assert availability.retired_reason(view, base, effort, today=date.fromisoformat(day)) is None

    # 강도 문(에이전트 실행) - 두 축으로 적힌 은퇴 모델은 은퇴 사유로, 은퇴 표에 그대로 있는 이름과 살아 있는 모델은 강도 문구로 답한다
    def solo(submodel):
        return {"graph": {"final_output": "n", "nodes": [{"id": "n", "harness_mode": "inherit", "model": {"id": "antigravity", "submodel": submodel}}]}}

    said = runs_api._solo_effort_problem(solo(base), effort, [view])
    assert said is not None and f"model retired ({full}, {day} — " in said and "does not support effort" not in said
    assert "does not support effort 'medium'" in runs_api._solo_effort_problem(solo("Claude Opus 4.6 (Thinking)"), effort, [view])
    assert "does not support effort 'xhigh'" in runs_api._solo_effort_problem(solo("Claude Opus 5.5"), "xhigh", [view])
    assert runs_api._solo_effort_problem(solo("Claude Opus 5.5"), "high", [view]) is None
    # 고치기 전에 나가던 문구의 꼬리 - 그 base 의 강도 목록이 비어 있다
    assert single.effort_problem(view, effort, base, harness_mode="inherit") == "this model takes no reasoning effort"


@needs_seed_roster
def test_a_new_pick_of_a_retired_model_is_refused_in_two_axes_too(tmp_path, monkeypatch):
    """신규 등록 검사는 두 축으로 적은 은퇴 모델도 거절한다 - 전체 표시명만 거절하면 화면이 저장하는 꼴(base + 강도)이 그대로 통과한다(2026-12-13 감사 P2)."""
    import shutil

    from backend import agent_specs, roster

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    base, effort, full, day = SPLIT_RETIRED
    agy = roster.get_agent("agy")
    refusal = rf"engine\.submodels: {full.replace('(', chr(92) + '(').replace(')', chr(92) + ')')} \(discontinued {day}\) is discontinued"

    def pick(submodel, level=None, listed=None):
        engine = {**agy["engine"], "submodel": submodel, **({"submodels": listed} if listed else {})}
        harness = {**(agy.get("harness") or {}), **({"effort": level} if level else {})}
        return {**agy, "engine": engine, "harness": harness}

    for row in (pick(full), pick(base, effort), pick(base), pick(base, "high"), pick("Gemini 4 Hydrogen", "high", listed=[base])):
        with pytest.raises(ValueError, match=refusal):
            roster._check_catalog_models(row, {})
    # 같은 이름을 두 축과 전체 표시명으로 같이 적어도 사유는 한 번만 나온다
    with pytest.raises(ValueError) as both:
        roster._check_catalog_models(pick(base, effort, listed=[full]), {})
    assert str(both.value).count("discontinued 2026-11-02") == 1
    # 이미 적혀 있던 이름은 묻지 않는다(두 축으로 저장된 옛 에이전트를 다시 저장할 수 있다) · 살아 있는 모델은 그대로 통과한다
    roster._check_catalog_models(pick(base, effort), pick(base, effort))
    roster._check_catalog_models(pick("Gemini 4 Hydrogen", "high"), {})
    roster._check_catalog_models(pick("Claude Opus 5.5", "low", listed=["Claude Sonnet 5.5"]), {})

    # Studio 의 정의 검사도 새로 고른 은퇴 모델에 같은 은퇴 문구로 답한다 - 전체 표시명이든 두 축이든, 강도를 같이 주든 아니든(강도 문구가 먼저 나가지 않는다)
    monkeypatch.setattr(roster, "validate_agent", lambda doc: [])
    monkeypatch.setattr(roster, "model_entry", lambda doc: _view(next(r for r in load_models() if r["id"] == "antigravity")))

    def studio(submodel, level=None, stored=None):
        doc = {"engine": {"model_id": "antigravity", "submodel": submodel}, "harness": {"effort": level} if level else {}}
        return agent_specs.check_definition(doc, None, stored=stored)

    def gone(name):
        return f"engine.submodel: {name} (discontinued {day}) is discontinued according to the model catalog for 'antigravity'"

    thinking = "Claude Opus 4.6 (Thinking)"
    assert studio(base, effort) == studio(base) == studio(base, "high") == studio(full) == studio(full, effort) == [gone(full)]
    assert studio(thinking) == studio(thinking, effort) == [gone(thinking)]
    # 살아 있는 모델의 못 받는 강도는 종전 문구 그대로다
    assert studio("Claude Opus 5.5", "xhigh") == ["Effort 'xhigh' isn't available for this model (supported: low, medium, high)"]
    assert studio("Claude Opus 5.5", "high") == []
    # 이미 적혀 있던 이름은 묻지 않는다(저장된 에이전트의 다른 칸을 고칠 수 있다) - 그때 표에 그대로 있는 이름은 제 강도 목록으로, 두 축은 은퇴 문구로 판정한다
    had = {"engine": {"model_id": "antigravity", "submodel": thinking}}
    assert studio(thinking, stored=had) == []
    assert studio(thinking, effort, stored=had) == ["Effort 'medium' isn't available for this model (this model takes no reasoning effort)"]
    assert studio(thinking, stored={"engine": {"model_id": "antigravity", "submodels": [thinking]}}) == []
    assert studio(base, effort, stored={"engine": {"model_id": "antigravity", "submodel": base}}) == [gone(full)]
    assert studio(full, stored=had) == [gone(full)]                           # 다른 은퇴 모델로 바꾸는 것은 새로 고른 것이다


def test_studio_registration_names_the_retirement_over_http(tmp_path, monkeypatch, now):
    """Studio 의 쓰기 문(`/api/registry/agent-specs`)은 은퇴한 모델을 은퇴 표의 이름과 날짜로 거절한다 - 본문 파서를 거치는 HTTP 길로 잰다.

    Antigravity 의 표시명과 그 두 축 표현(base)은 빈칸이 있어 파서의 꼴 검사에 먼저 걸렸고, 은퇴 사유와 날짜가 "받지 않는 이름" 문구에 가려졌다
    (2026-12-13 재감사). 파서를 건너뛰는 `check_definition` 시험은 그것을 못 본다."""
    import shutil

    from starlette.testclient import TestClient

    from backend.main import create_app

    root = tmp_path / "nabla"
    shutil.copytree(REPO_ROOT / "registry", root / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setattr(storage, "root", lambda: root)
    monkeypatch.setattr(storage, "registry_dir", lambda: root / "registry")
    base, effort, full, day = SPLIT_RETIRED
    shape = "engine.submodel must be a model name the harness accepts"

    def gone(name, when, row):
        return f"engine.submodel: {name} (discontinued {when}) is discontinued according to the model catalog for '{row}'"

    with TestClient(create_app()) as client:
        def answer(model_id, submodel, level=None, *, agent_id=None):
            sent = {"name": "Studio pick", "engine": {"model_id": model_id, "submodel": submodel},
                    "harness": {"effort": level} if level else {}, "persona": "You are careful."}
            reply = (client.put(f"/api/registry/agent-specs/{agent_id}", json={**sent, "base_revision": 1}) if agent_id
                     else client.post("/api/registry/agent-specs", json=sent))
            return reply.status_code, reply.json()["detail"]

        # 전체 표시명 · 두 축(base + 강도) · base 만 · base 와 다른 강도 - 넷 다 같은 은퇴 문구다
        for submodel, level in ((full, None), (full, effort), (base, effort), (base, None), (base, "high")):
            assert answer("antigravity", submodel, level) == (400, gone(full, day, "antigravity")), (submodel, level)
        for name, when in RETIRED_BY_THIS_REFRESH["antigravity"].items():      # 이 갱신이 은퇴로 옮긴 셋 모두
            assert answer("antigravity", name) == (400, gone(name, when, "antigravity")), name
        # 고치기(PUT)도 같은 파서를 지난다
        assert answer("antigravity", base, effort, agent_id="studio-pick") == (400, gone(full, day, "antigravity"))
        # 빈칸 없는 이름으로 은퇴한 모델(Codex)은 강도를 같이 줘도 강도 문구가 아니라 은퇴 문구다
        name, when = next(iter(now["codex"]["retire_after"].items()))
        assert answer("codex", name, "ultra") == answer("codex", name) == (400, gone(name, when, "codex"))
        # 살아 있는 이름 · 모르는 하네스의 이름은 종전 문구 그대로다 - 은퇴 판정이 꼴 검사를 대신하지 않고, 본문이 보낸 글자를 되돌려 주지 않는다
        assert answer("antigravity", "Gemini 4 Hydrogen", "high") == (400, shape)
        assert answer("antigravity", "Gemini 4 Hydrogen (High)") == (400, shape)
        assert answer("no-such-harness", full) == (400, shape)
        assert answer("codex", full) == (400, shape)                          # 다른 행의 은퇴 표는 읽지 않는다


@needs("backend.mcp")
def test_the_mcp_effort_field_takes_the_whole_catalog_vocabulary():
    """MCP 도구 스키마의 `effort` 는 코드에 박은 목록이 아니라 카탈로그의 어휘다 - 전에 받던 값은 모두 남고 새 단계(persistent)가 더해졌다."""
    from backend.mcp import chat_tools, task_server

    vocabulary = single.effort_vocabulary()
    assert vocabulary == list(model_catalog.load(use_user=False).efforts)
    assert vocabulary[:len(model_catalog.DEFAULT_EFFORTS)] == list(model_catalog.DEFAULT_EFFORTS) and vocabulary[-1] == "persistent"

    for specs in (chat_tools.tool_specs(), task_server.task_tool_specs()):
        found = {tool.name: tool.input_schema["properties"]["effort"]["enum"] for tool in specs
                 if "effort" in (tool.input_schema.get("properties") or {})}
        assert found and all(enum == vocabulary for enum in found.values()), found
