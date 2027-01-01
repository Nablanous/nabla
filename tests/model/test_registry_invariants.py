"""카탈로그 정합성 회귀 잠금 — 실 registry 를 읽어 '조용히 깨지는' 드리프트를 잡는다.

이 파일이 있었다면 2026-07-31 감사에서 나온 것들이 자동으로 잡혔다:
  · deepseek 별칭 퇴역 후 settings.json 의 ingest_model 이 죽은 모델을 가리키던 것
  · codex entry efforts 의 'max' 가 xhigh 까지만 되는 gpt-5.5 에 새던 것
  · 추적되는 팀 문서(예전엔 출하 프리셋과 예제, 지금은 시험 팀)가 카탈로그에서 사라진 submodel 을 참조하는 것

다른 테스트들은 대부분 합성 픽스처를 쓰므로 registry 가 낡아도 초록으로 통과한다 —
여기만 실 파일을 본다.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.availability import default_model_name, retire_map
from backend.single import split_submodel_efforts, supported_efforts

import _teams
from _paths import REPO_ROOT
from _models import load_models
from _optional import has, withheld


ROOT = REPO_ROOT
REGISTRY = ROOT / "registry"
MODELS = load_models(REGISTRY)
BY_ID = {m["id"]: m for m in MODELS}


def _submodels(entry: dict) -> set[str]:
    # 저장된 팀은 원본 CLI 표시명 또는 UI의 모델/강도 분리 표현을 쓴다.
    # 실 실행 경로와 같은 정규화를 적용해 유효한 AGY base 모델을 고아로 오인하지 않는다.
    normalized = split_submodel_efforts(entry)
    return {s for s in [*(entry.get("submodels") or []), *(normalized.get("submodels") or [])]
            if isinstance(s, str)}


#: 살아 있는 모델이 하나도 없는 행 → 끝난 날. 여기 없는 행은 기본 모델이 목록 안에 있어야 한다
ENDED_ROWS = {"openai-deep-research": "2026-07-23"}


# ── 엔트리 내부 정합성 ──────────────────────────────────────────────
def test_default_model_is_in_submodels():
    """submodel 미지정 시 실제로 도는 모델(cli_model / api.model)이 목록에 있어야 한다.

    없으면 UI 는 submodels[0] 을 '기본'으로 표시하는데 실행은 다른 모델로 가서
    사용자가 비싼 모델인 줄 알고 싼 모델을 돌린다(또는 그 반대).
    """
    for m in MODELS:
        default = default_model_name(m)
        assert default, f"{m['id']}: cli_model/api.model 미지정"
        if m["id"] in ENDED_ROWS:
            # 모델이 모두 은퇴한 행 - 고르는 목록이 비었고, 기본 모델은 끝난 날과 함께 은퇴 표에 있다
            assert not _submodels(m) and m["retire_after"][default] == ENDED_ROWS[m["id"]], m["id"]
            continue
        assert default in _submodels(m), (
            f"{m['id']}: 기본모델 {default!r} 이 submodels 에 없음 — 픽커 표시와 실행이 어긋난다")


def test_submodel_efforts_keys_are_known_submodels():
    """고아 submodel_efforts 키 = 아무 데도 안 쓰이는 죽은 선언."""
    for m in MODELS:
        orphans = set((m.get("submodel_efforts") or {})) - _submodels(m)
        assert not orphans, f"{m['id']}: submodels 에 없는 submodel_efforts 키 {sorted(orphans)}"


# 엔트리 수준 efforts 가 어떤 모델의 명시 선언 밖이어도 되는 값(현재 예외 없음 — Codex 의 미지원 `none` 제거).
# 새 예외는 이유와 함께 여기에만 더한다 — 아래 `test_an_entry_only_effort_never_reaches_a_model_that_declares_without_it` 이 새지 않음을 잰다.
ENTRY_ONLY_EFFORTS: dict[str, set[str]] = {}


def test_entry_efforts_supported_by_default_model():
    """entry efforts 는 submodel 미지정 경로에서 쓰인다 — 기본모델이 못 받는 값이면 안 된다.

    발견 병합이 (캐시값 ∪ entry efforts)라서, entry 에 과한 값을 두면 그 값이 캐시가
    명시적으로 배제한 submodel 에까지 새어 나가 픽커가 실행 불가한 값을 제시한다.
    """
    for m in MODELS:
        eff = [e for e in (m.get("efforts") or []) if isinstance(e, str)]
        if not eff:
            continue
        default = default_model_name(m)
        declared = (m.get("submodel_efforts") or {}).get(default)
        if not isinstance(declared, list):
            continue  # 기본모델에 대한 명시 선언이 없으면 판정 근거가 없다
        extra = set(eff) - set(declared) - ENTRY_ONLY_EFFORTS.get(m["id"], set())
        assert not extra, (
            f"{m['id']}: entry efforts 의 {sorted(extra)} 를 기본모델 {default!r} 이 지원하지 않음")


def test_an_entry_only_effort_never_reaches_a_model_that_declares_without_it():
    """`ENTRY_ONLY_EFFORTS` 의 예외가 안전한 까닭 — 엔트리 수준의 값은 선언이 그 값을 뺀 모델의 강도 목록에 닿지 않는다(게이트 · 픽커 · 발견 병합 셋 다)."""
    from backend import model_discovery
    from backend.single import allowed_efforts

    for mid, names in ENTRY_ONLY_EFFORTS.items():
        m = BY_ID[mid]
        guarded = [name for name, declared in m["submodel_efforts"].items() if not (names & set(declared))]
        assert guarded, mid                                                   # 지키는 모델이 하나도 없으면 예외가 죽은 선언이다
        for name in guarded:
            declared = m["submodel_efforts"][name]
            assert supported_efforts(m, name) == declared
            for mode in ("isolated", "inherit"):
                assert allowed_efforts(m, name, harness_mode=mode) == declared, (mid, name, mode)
            # 발견이 그 모델에 캐시 목록을 얹어도 엔트리 수준 값은 선언이 이긴다
            merged = model_discovery._merge_entry(m, {"submodels": [name], "efforts": {name: ["low", "medium"]}})
            assert merged["submodel_efforts"][name] == declared
        # 고르지 않은 격리 노드는 기본모델의 선언 그대로를 본다 — 엔트리 수준 목록으로 떨어지지 않는다
        assert allowed_efforts(m, None, harness_mode="isolated") == m["submodel_efforts"][default_model_name(m)]


def test_effort_aliases_fold_into_real_levels_of_the_same_list():
    """강도 별칭(`effort_aliases` — 받아 주지만 다른 단계로 접히는 이름)과 벤더 기본(`effort_vendor_default`)의 정합성.

    픽커는 별칭을 목록에서 빼고 지금 값일 때만 "→ 실제 단계" 로 보인다. 별칭이 목록에 없으면 아무도 안 읽는 죽은 선언이고,
    대상이 목록 밖이거나 또 다른 별칭이면 "→" 가 가리키는 단계를 고를 수 없다. 벤더 기본도 고를 수 있는 실제 단계여야 한다.
    """
    for m in MODELS:
        eff = [e for e in (m.get("efforts") or []) if isinstance(e, str)]
        aliases = m.get("effort_aliases")
        if aliases is not None:
            assert isinstance(aliases, dict) and aliases, f"{m['id']}: effort_aliases 는 비지 않은 객체여야 한다"
            for name, target in aliases.items():
                assert isinstance(target, str), f"{m['id']}: 별칭 {name!r} 의 대상이 문자열이 아니다"
                assert name in eff, f"{m['id']}: 별칭 {name!r} 이 efforts 에 없다"
                assert target in eff and target not in aliases, (
                    f"{m['id']}: 별칭 {name!r} 의 대상 {target!r} 이 efforts 안의 실제 단계가 아니다")
        default = m.get("effort_vendor_default")
        if default is not None:
            assert default in eff and default not in (aliases or {}), (
                f"{m['id']}: effort_vendor_default {default!r} 가 efforts 안의 실제 단계가 아니다")


def test_deepseek_keeps_seven_names_and_says_which_ones_fold():
    """DeepSeek 의 공식 단계는 none·low·high·max 이고 나머지 이름은 접힌다(2026-09-28·29 실측). 목록은 줄이지 않는다(D128) —
    저장된 팀이 medium·xhigh 를 쓴다. ultra 는 서버 enum 에 있지만 목록에 없으므로 별칭에도 없다."""
    m = BY_ID["deepseek-api"]
    assert m["efforts"] == ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
    assert m["effort_aliases"] == {"minimal": "low", "medium": "high", "xhigh": "high"}
    assert m["effort_vendor_default"] == "high"
    real = [e for e in m["efforts"] if e not in m["effort_aliases"]]
    assert real == ["none", "low", "high", "max"]


def test_retired_models_are_not_offered():
    """retire_after 에 적힌 모델이 동시에 선택지로 남아 있으면 자기모순 카탈로그다."""
    for m in MODELS:
        clash = set(retire_map(m)) & _submodels(m)
        assert not clash, (
            f"{m['id']}: {sorted(clash)} 가 retire_after 에 있으면서 submodels 에도 있음")


def test_submodel_price_rows_name_offered_models_and_never_the_default():
    """서브모델별 단가 행(`pricing.submodels`, `backend/pricing.py`)의 정합성.

    목록에 없는 이름의 행은 아무도 안 읽는 죽은 선언이고, 기본 모델의 행은 맨 위 단가와 **두 벌**이 된다 —
    노드가 기본 모델을 이름으로 골랐을 때와 비워 뒀을 때의 비용이 갈린다.
    """
    for m in MODELS:
        pricing = m.get("pricing")
        rows = pricing.get("submodels") if isinstance(pricing, dict) else None
        if rows is None:
            continue
        assert isinstance(rows, dict) and rows, f"{m['id']}: pricing.submodels 는 비지 않은 객체여야 한다"
        orphans = set(rows) - _submodels(m)
        assert not orphans, f"{m['id']}: submodels 에 없는 단가 행 {sorted(orphans)}"
        assert default_model_name(m) not in rows, (
            f"{m['id']}: 기본모델 {default_model_name(m)!r} 의 단가는 pricing 맨 위가 말한다 — 행을 두면 두 벌이 된다")
        local = (m.get("catalog") or {}).get("auth_type") == "none" and (m.get("catalog") or {}).get("metered") is False
        for name, row in rows.items():
            for key in ("input_per_mtok", "output_per_mtok"):
                value = row.get(key)
                # 카탈로그는 모델마다 단가 행을 둔다 — 로컬(키 없는 끝점)의 0 은 진짜 0 이다. 유료 끝점의 0 은 오타다
                assert isinstance(value, (int, float)) and not isinstance(value, bool) and (value > 0 or (local and value == 0)), (
                    f"{m['id']}: {name} 의 {key} 가 양수가 아니다({value!r})")
            cached = row.get("cached_input_per_mtok")
            if cached is not None and not local:
                assert 0 < cached < row["input_per_mtok"], f"{m['id']}: {name} 의 캐시 단가가 입력 단가보다 싸지 않다"


def test_submodel_marks_name_offered_models_and_successors_are_current():
    """`billing_notes`(과금 경고)·`superseded_by`(더 새 빌드)는 설계 도구(`model_tasks`)가 서브모델 이름으로 읽는다.

    목록에 없는 이름은 아무도 안 읽는 죽은 선언이고, 옛 빌드가 가리키는 새 빌드는 목록 안의 현행 빌드(자기도 대체되지 않은 것)여야 한다 —
    사슬이면 어느 쪽을 권해야 하는지 흐려진다. 지금 실 카탈로그에서 Fable 의 usage credits 경고와 Claude 옛 세대의 대체가 여기 걸려 있다.
    """
    for m in MODELS:
        offered = _submodels(m)
        notes = m.get("billing_notes")
        if notes is not None:
            assert isinstance(notes, dict) and notes, f"{m['id']}: billing_notes 는 비지 않은 객체여야 한다"
            assert set(notes) <= offered, f"{m['id']}: submodels 에 없는 billing_notes 키 {sorted(set(notes) - offered)}"
            assert all(isinstance(v, str) and v.strip() for v in notes.values()), f"{m['id']}: billing_notes 문구가 비었다"
        successors = m.get("superseded_by")
        if successors is not None:
            assert isinstance(successors, dict) and successors, f"{m['id']}: superseded_by 는 비지 않은 객체여야 한다"
            for old, new in successors.items():
                assert old in offered and new in offered, f"{m['id']}: {old!r} -> {new!r} 는 submodels 안의 이름이어야 한다"
                assert new != old and new not in successors, f"{m['id']}: {old!r} -> {new!r} 새 빌드는 현행이어야 한다(사슬 금지)"
    claude = BY_ID["claude-code"]
    # 헤드리스 -p 가 동의 창 없이 usage credits 로 과금할 수 있다 - 2026-12-13 에 더한 Fable 5.2 도 같다
    assert {"claude-fable-5-2", "claude-fable-5-1", "claude-fable-5"} <= set(claude["billing_notes"])
    assert claude["superseded_by"]["claude-opus-5"] == claude["superseded_by"]["claude-opus-5-5"] == "claude-opus-5-6"


def test_catalog_defaults_are_offered_current_and_quota_safe():
    """상속 에이전트의 카탈로그 기본(`default_submodel` · `default_effort`, ux02-default-model) — 평탄화가 노드에 그대로 싣는다.

    목록 안 · 대체 대상 아님 · 과금 표시 없음 · 강도는 그 서브모델이 받는 값 · 목록 없는 엔트리(`agent-default`)에는 없음.
    판정은 등록 문(`storage.validate_model_entry`)과 같은 함수(`default_model.entry_problems`)다. 값은 2026-10-02 사용자가 고른 것이고,
    codex 는 2026-12-13, claude-code 는 2026-12-22 지시(참조 플랫폼의 기본 모델 · 기본 강도와 맞춘다)로 옮겼다."""
    from backend.default_model import entry_problems

    for m in MODELS:
        assert entry_problems(m) == [], f"{m['id']}: {entry_problems(m)}"
    chosen = {m["id"]: (m.get("default_submodel"), m.get("default_effort")) for m in MODELS if m.get("default_submodel")}
    assert chosen == {"claude-code": ("claude-opus-5-6", "medium"), "codex": ("gpt-6.3-astra", "medium"),
                      "kimi": ("kimi-code/k3", "high"), "grok-cli": ("grok-4.7", "high"),
                      "antigravity": ("Gemini 4 Hydrogen (High)", None),
                      # 하네스 자신의 기본이다(D880) - 격리 노드가 도는 `cli_model` 과 같다
                      "dsh-acp": ("deepseek-official/deepseek-flash", "high")}


def test_a_bad_default_is_refused_at_registration():
    """다섯 거절 — 등록 폼 · 번들 · 목록 새로 고침이 같은 문을 지난다(새로 고침은 기본이 빠진 목록을 파일에 쓰지 않는다)."""
    from backend.storage import validate_model_entry

    claude = BY_ID["claude-code"]
    cases = {
        "default_submodel 'claude-sonnet-9' is not in submodels": {**claude, "default_submodel": "claude-sonnet-9"},
        "is superseded by 'claude-opus-5-6'": {**claude, "default_submodel": "claude-opus-5", "default_effort": None},
        "has a billing note": {**claude, "default_submodel": "claude-fable-5-1", "default_effort": None},
        "lets the agent pick its own model": {**BY_ID["opencode"], "default_submodel": "agent-default"},
        "default_effort 'max' is not an effort 'kimi-code/kimi-for-coding-highspeed' takes":
            {**BY_ID["kimi"], "default_submodel": "kimi-code/kimi-for-coding-highspeed", "default_effort": "max"},
        "the effort is part of the model name here": {**BY_ID["antigravity"], "default_effort": "high"},
        "default_effort needs default_submodel": {**{k: v for k, v in claude.items() if k != "default_submodel"}},
    }
    for needle, entry in cases.items():
        errs = validate_model_entry(entry)
        assert any(needle in e for e in errs), (needle, errs)
    narrowed = {**claude, "submodels": [s for s in claude["submodels"] if s != claude["default_submodel"]]}
    assert any("default_submodel" in e and "submodels" in e for e in validate_model_entry(narrowed)), \
        "목록 새로 고침(`set_submodels`)의 필터가 잡는 문구 — 'submodels' 가 들어 있어야 한다"


# ── 카탈로그를 참조하는 다른 파일들 ─────────────────────────────────
def _resolves(ref: str) -> bool:
    """'id' 또는 'id:submodel' 이 현행 카탈로그로 해석되는가."""
    entry_id, _, sub = ref.partition(":")
    entry = BY_ID.get(entry_id)
    if entry is None:
        return False
    return not sub or sub in _submodels(entry)


@pytest.mark.skipif(withheld("registry/settings.json"), reason="the tracked settings file is not in the open-source build (D663)")
def test_settings_agent_memory_models_resolve():
    """야간 자동 파이프라인(ingest·distill·graphify)이 죽은 모델을 가리키면 조용히 전멸한다.

    이번 사고의 실제 경로: deepseek 별칭이 퇴역했는데 ingest_model 이 그대로여서
    auto_memory ingest 가 전량 실패했다.
    """
    settings = json.loads((REGISTRY / "settings.json").read_text(encoding="utf-8"))
    mem = settings.get("agent_memory") or {}
    for key in ("ingest_model", "distill_model"):
        ref = mem.get(key)
        if not ref:
            continue
        assert _resolves(ref), f"settings.json agent_memory.{key} = {ref!r} 이 카탈로그에 없음"
    # graphify_model 만 형식이 다르다(원시 CLI 모델명 — claude --model 로 직행)
    gm = mem.get("graphify_model")
    if gm:
        assert gm in _submodels(BY_ID["claude-code"]), (
            f"graphify_model {gm!r} 은 claude-code 의 실모델명이어야 한다"
            " (형제 키와 달리 'id:submodel' 형식이 아니다)")


def _tracked_teams() -> list[tuple[str, dict]]:
    """추적되는 팀 문서 — 그래프 시험 코퍼스(`tests/fixtures/graphs/`)와 엔진 시험 팀(`tests/_teams.py`).

    출하 프리셋(`structures/presets/`)과 예제(`examples/`)는 2026-10-11 에 없어졌다. 예전처럼 `structures/` 를 훑으면 CI 에서는
    0건이 되고, 개발 기계에서는 gitignore 된 개인 저장 팀을 읽어 결과가 기계마다 갈린다 — 그래서 추적 파일만 읽는다."""
    out: list[tuple[str, dict]] = []
    folder = ROOT / "tests" / "fixtures" / "graphs"
    for p in sorted(folder.glob("*.json")):
        out.append((p.relative_to(ROOT).as_posix(), json.loads(p.read_text(encoding="utf-8"))))
    out += [(f"tests/_teams.py:{build.__name__}", build()) for build in _teams.ALL]
    return out


def test_tracked_teams_reference_live_models():
    """추적되는 팀이 사라진 모델/실모델을 참조하면 실행 시점에 CLI 404 로 죽는다."""
    teams = _tracked_teams()
    assert any(name.startswith("tests/fixtures/graphs/") for name, _ in teams), "그래프 코퍼스가 없다 — 경로가 틀렸나"
    bad: list[str] = []
    for name, doc in teams:
        for node in ((doc.get("graph") or {}).get("nodes") or []):
            ref = node.get("model") or {}
            mid = ref.get("id")
            if not mid:
                continue  # 레거시 tier 배정 — 실행 시 자동 배정
            entry = BY_ID.get(mid)
            if entry is None:
                bad.append(f"{name}:{node.get('id')} → 없는 모델 {mid!r}")
                continue
            sub = ref.get("submodel")
            if sub and sub not in _submodels(entry):
                bad.append(f"{name}:{node.get('id')} → {mid} 에 없는 실모델 {sub!r}")
    assert not bad, "끊긴 모델 참조:\n" + "\n".join(bad)


def test_supported_efforts_never_offers_unsupported_value():
    """픽커가 제시하는 값은 전부 그 실모델의 선언 안에 있어야 한다(양방향 거짓 안내 방지)."""
    for m in MODELS:
        for sub in _submodels(m):
            offered = supported_efforts(m, sub)
            declared = (m.get("submodel_efforts") or {}).get(sub)
            if isinstance(declared, list):
                assert offered == [str(e) for e in declared], (
                    f"{m['id']}:{sub} — submodel_efforts 선언과 픽커 제시가 다름")


def test_benchmarks_reference_live_models():
    """벤치마크 행이 카탈로그에 없는 실모델을 가리키면 '유령 모델'이 목록에 남는다.

    validate_benchmarks 는 model_id(엔트리)만 경고하고 submodel 은 아예 안 본다 —
    그래서 2026-08-02 감사 시점에 12행 중 6행이 카탈로그에서 사라진 실모델을 가리키고 있었다
    (claude-opus-4-8·claude-sonnet-4-6·gemini-2.5-pro/flash·grok-4.3·deepseek-chat).
    엔트리 검증만으로는 절대 안 잡히므로 여기서 submodel 까지 본다.
    """
    doc = json.loads((REGISTRY / "benchmarks.json").read_text(encoding="utf-8"))
    bad: list[str] = []
    for i, row in enumerate(doc.get("models") or []):
        mid = row.get("model_id")
        entry = BY_ID.get(mid)
        if entry is None:
            bad.append(f"models[{i}]: 없는 모델 {mid!r}")
            continue
        sub = row.get("submodel")
        if sub and sub not in _submodels(entry):
            bad.append(f"models[{i}]: {mid} 에 없는 실모델 {sub!r} ({row.get('label')})")
    assert not bad, "벤치마크가 유령 모델을 참조:\n" + "\n".join(bad)


def test_structures_pin_a_real_model_not_a_tier():
    """구조 노드는 tier 가 아니라 실제 모델 id 를 지목해야 한다.

    tier 배정은 resolver 가 여전히 지원하지만(D11), 캔버스 타일이 **모델 로고를 못 그린다** —
    providerOf 가 provider 를 못 정해 회색 폴백 칩이 뜨고, 어떤 벤더가 도는지 화면에서 사라진다.
    게다가 라운드로빈이라 같은 구조가 실행마다 다른 벤더로 갈 수 있어 재현이 안 된다.
    """
    teams = _tracked_teams()
    assert teams
    bad: list[str] = []
    for name, doc in teams:
        for node in ((doc.get("graph") or {}).get("nodes") or []):
            ref = node.get("model") or {}
            if ref.get("tier") and not ref.get("id"):
                bad.append(f"{name}:{node.get('id')} → tier {ref['tier']!r} 만 지목(실모델 미지정)")
    assert not bad, "레거시 tier 배정:\n" + "\n".join(bad)


def test_codex_and_openai_api_register_gpt_6_1_sol_and_retire_gpt_5_5():
    """OR0b — codex · openai-api 의 gpt-6.1-sol 등재(강도·단가·출처)와 gpt-5.5 은퇴(2026-10-14), Del 계획 검사 통과."""
    codex = BY_ID["codex"]
    openai_api = BY_ID["openai-api"]
    assert "gpt-6.1-sol" in codex["submodels"]              # 2026-12-13 부터 구독 CLI 목록의 첫 항목은 gpt-6.3-astra 다(벤더 목록 순서)
    assert openai_api["submodels"][0] == "gpt-6.1-sol"
    assert codex["submodel_efforts"]["gpt-6.1-sol"] == ["low", "medium", "high", "xhigh", "max", "ultra"]
    assert supported_efforts(codex, "gpt-6.1-sol") == ["low", "medium", "high", "xhigh", "max", "ultra"]
    assert openai_api["submodel_efforts"]["gpt-6.1-sol"] == ["low", "medium", "high", "xhigh", "max"]
    sol = openai_api["pricing"]["submodels"]["gpt-6.1-sol"]
    assert {k: sol[k] for k in ("input_per_mtok", "output_per_mtok", "cached_input_per_mtok")} == {
        "input_per_mtok": 2.0,
        "output_per_mtok": 10.0,
        "cached_input_per_mtok": 0.1,
    }
    # 272K 초과 프롬프트는 요청 전체가 긴 프롬프트 단가다(2026-10-28 조사, OpenAI 가격 페이지)
    assert sol["tiers"] == [{"prompt_tokens_over": 272000, "input_per_mtok": 4.0, "output_per_mtok": 15.0, "cached_input_per_mtok": 0.2}]
    for entry in (codex, openai_api):
        assert "https://platform.openai.com/docs/models/gpt-6.1-sol" in entry["notes"]
        assert "2026-10-14" in entry["notes"]
    assert "gpt-5.5" not in codex["submodels"]
    assert codex["retire_after"]["gpt-5.5"] == "2026-10-14"

    base_plan = {
        "kind": "team",
        "title": "Codex Sol review team",
        "goal": "Run a single-step review with gpt-6.1-sol",
        "requirements": ["Use codex gpt-6.1-sol"],
        "deliverables": ["Review report"],
        "success_criteria": ["Clean check"],
        "constraints": ["Single step"],
        "open_questions": [],
        "steps": [{
            "id": "reviewer",
            "purpose": "Review code changes",
            "agent_id": "codex",
            "model_id": "codex",
            "submodel": "gpt-6.1-sol",
            "domain": "coding",
            "rationale": "Priority 1 workhorse model in Codex",
            "tools": [],
        }],
        "tradeoffs": ["Single-node latency vs coverage"],
        "budget": {"max_calls": 2, "max_parallel": 1},
        "approval_question": "이 계획으로 제작할까요?",
    }
    if not has("backend.platform_agents"):           # Del 의 계획 검사 - 공개판에는 Del 이 없다(D663)
        return
    from backend import platform_agents

    ok = platform_agents.validate_plan("del", base_plan)
    assert ok["valid"] is True and ok["ready"] is True, ok["errors"]

    retired_plan = {
        **base_plan,
        "steps": [{**base_plan["steps"][0], "submodel": "gpt-5.5"}],
    }
    bad = platform_agents.validate_plan("del", retired_plan)
    assert bad["valid"] is False
    assert any("must select a registered model variant" in e for e in bad["errors"]), bad["errors"]


# ── 2026-10-19 카탈로그 갱신 — 근거로 든 것이 레지스트리에 그대로 있는가 ───────────────────────────────────────
# `agy models`(agy 1.3.4)가 이 계정에서 낸 둘째 열(표시명) 전량 — 순서도 CLI 의 것이다
AGY_MODELS_2026_10_19 = [
    "Gemini 4 Argon (Medium)", "Gemini 4 Argon (High)", "Gemini 4 Argon (Low)",
    "Gemini 3.8 Flash (High)", "Gemini 3.8 Flash (Medium)", "Gemini 3.8 Flash (Low)",
    "Claude Opus 5.5 (Low)", "Claude Opus 5.5 (Medium)", "Claude Opus 5.5 (High)",
    "Claude Sonnet 5.5 (Low)", "Claude Sonnet 5.5 (Medium)", "Claude Sonnet 5.5 (High)",
    "GPT-OSS 120B (Medium)",
]
# opencode 1.19.2 의 ACP `session/new` 가 광고한 모델(configOptions category=model, 모델 호출 없이 읽음) — `opencode models` 와 같은 열 개.
# 2026-10-20 정정: 공식 무료 목록(https://opencode.ai/docs/zen/)에서 `space-bunny-free` 가 내려갔고 다섯 개가 올라왔다 — 앞의 아홉 개는 그대로다
OPENCODE_ACP_MODELS_2026_10_19 = [
    "opencode/beam-free", "opencode/big-pickle", "opencode/deepseek-v4.1-flash-free", "opencode/glm-5.3-flash-free",
    "opencode/longcat-2.5-preview-free", "opencode/mimo-v2.6-flash-free", "opencode/nemotron-3-ultra-free",
    "opencode/nemotron-3.5-lightning-free", "opencode/nemotron-3.5-super-vl-free",
    "opencode/minimax-m3.1-flash-free", "opencode/ll-alpha-free", "opencode/exo-free", "opencode/mimo-v2.5-free",
    "opencode/jev-1.13-free",
]


def test_the_2026_10_19_refresh_keeps_what_its_evidence_says():
    """로컬 CLI 출력(agy · codex · grok · kimi · opencode)과 공식 문서의 값이 카탈로그에 그대로 있다 — 지우지 않은 것도 이름으로 잠근다."""
    from backend.default_model import entry_problems

    # Claude: Haiku 5.5 (구독 CLI 와 API 둘 다), 앞 세대 haiku-4-5 는 남기고 새 빌드를 가리킨다
    cc, ca = BY_ID["claude-code"], BY_ID["claude-api"]
    for entry in (cc, ca):
        assert "claude-haiku-5-5" in entry["submodels"] and "claude-haiku-4-5" in entry["submodels"], entry["id"]
        assert "https://platform.claude.com/docs/en/models/haiku-5-5/overview" in entry["notes"], entry["id"]
    assert cc["submodel_efforts"]["claude-haiku-5-5"] == ["low", "medium", "high", "xhigh", "max"]   # 공식 effort 문서: 다섯 단계 전부
    # 2026-10-20 정정: 공식 model-config 문서가 Haiku 4.5 는 effort 미지원이라 적는다("Models not listed here do not support effort") — API 엔트리와 같다
    assert cc["submodel_efforts"]["claude-haiku-4-5"] == [] == ca["submodel_efforts"]["claude-haiku-4-5"]
    assert cc["superseded_by"]["claude-haiku-4-5"] == "claude-haiku-5-5"
    haiku = ca["pricing"]["submodels"]["claude-haiku-5-5"]
    assert {k: haiku[k] for k in ("input_per_mtok", "output_per_mtok", "cached_input_per_mtok")} == {
        "input_per_mtok": 0.1, "output_per_mtok": 0.5, "cached_input_per_mtok": 0.01}              # 프롬프트 100k 이하 구간
    assert haiku["tiers"] == [{"prompt_tokens_over": 100000, "input_per_mtok": 0.5, "output_per_mtok": 2.5,
                               "cached_input_per_mtok": 0.05}]                                     # 100k 초과 구간(2026-10-28 조사)

    # Codex: 그때의 일곱 이름 중 새 실행에서 거절되는 sol · terra 만 2026-12-31 에 retired(2026-12-23)로 옮겼다. 기본은 2026-12-13 에
    # gpt-6.1-sol 에서 gpt-6.3-astra(벤더 목록의 첫 항목)로 옮겼고 강도는 medium 그대로다 - 순서 · 새 이름은 `test_model_catalog` 가 잠근다
    codex = BY_ID["codex"]
    assert codex["cli_model"] == codex["default_submodel"] == codex["submodels"][0] == "gpt-6.3-astra"
    assert codex["default_effort"] == "medium" and "medium" in codex["submodel_efforts"]["gpt-6.3-astra"]
    assert {"gpt-6.1-sol", "gpt-6-astra", "gpt-6-sol", "gpt-6-luna", "gpt-5.6-luna"} <= set(codex["submodels"])
    assert {"gpt-5.6-sol": "2026-12-23", "gpt-5.6-terra": "2026-12-23"}.items() <= codex["retire_after"].items()
    assert not {"gpt-5.6-sol", "gpt-5.6-terra"} & set(codex["submodels"])
    assert entry_problems(codex) == []

    # Antigravity: 그때 CLI 가 낸 13개 중 제거 예고가 지난 GPT-OSS 만 목록에서 빠졌다(2026-12-13 에 retired). 기본은 Gemini 4 Hydrogen (High) 다
    agy = BY_ID["antigravity"]
    gone = {"Claude Sonnet 4.6 (Thinking)", "Claude Opus 4.6 (Thinking)", "GPT-OSS 120B (Medium)"}   # 2026-11-02 제거 예고 - 그날이 지났다
    assert set(AGY_MODELS_2026_10_19) - gone <= set(agy["submodels"])
    assert agy["cli_model"] == agy["default_submodel"] == "Gemini 4 Hydrogen (High)" and agy["cli_model"] in agy["submodels"]
    for kept in ("Gemini 3.7 Flash (High)", "Gemini 3.6 Flash (High)", "Gemini 3.1 Pro (High)"):     # Enterprise 전용(공식 문서)
        assert kept in agy["submodels"], kept
    assert set(agy["retire_after"]) == gone and not gone & set(agy["submodels"])                    # 이름은 계속 안다 - 은퇴일과 함께
    assert agy["superseded_by"] == {
        "Gemini 3.7 Flash (High)": "Gemini 3.8 Flash (High)", "Gemini 3.7 Flash (Medium)": "Gemini 3.8 Flash (Medium)",
        "Gemini 3.7 Flash (Low)": "Gemini 3.8 Flash (Low)"}
    assert set(agy["superseded_by"].values()) <= set(AGY_MODELS_2026_10_19)                         # 대체 대상은 실제로 제공되는 이름
    assert "Will be removed on November 2, 2026" in agy["notes"]                                    # 정리의 근거를 남겼다
    assert entry_problems(agy) == []

    # Gemini API: Argon (종량) — 가격 · 강도 · 폐기된 3.7 / 3.5 Flash 의 후속
    gemini = BY_ID["gemini-api"]
    assert gemini["api"]["model"] == "gemini-3.8-flash" and gemini["submodels"][0] == "gemini-4-argon"
    argon = gemini["pricing"]["submodels"]["gemini-4-argon"]
    assert {k: argon[k] for k in ("input_per_mtok", "output_per_mtok", "cached_input_per_mtok")} == {
        "input_per_mtok": 2.0, "output_per_mtok": 10.0, "cached_input_per_mtok": 0.1}              # 2026-11-30 까지의 가격
    assert argon["steps"] == [{"from": "2026-12-01", "input_per_mtok": 4.0, "output_per_mtok": 20.0,
                               "cached_input_per_mtok": 0.2}]                                      # 두 배가 되는 날부터의 가격(날짜 단계)
    assert "2026-12-01" in gemini["notes"] and "$4.00 / $20.00 / $0.20" in gemini["notes"]         # 값이 두 배 되는 날의 경고
    assert gemini["submodel_efforts"]["gemini-4-argon"] == ["low", "medium", "high"]
    assert gemini["superseded_by"] == {"gemini-3.7-flash": "gemini-3.8-flash", "gemini-3.5-flash": "gemini-3.6-flash",
                                       "gemini-4-argon": "gemini-4-carbon"}                        # Argon 은 2026-12-26 에 붙었다

    # DeepSeek: 새 ID 없음 — 라벨만 새 빌드를 말한다
    deepseek = BY_ID["deepseek-api"]
    assert deepseek["submodels"] == ["deepseek-flash", "deepseek-v4-pro", "deepseek-v4-flash"]
    assert deepseek["submodel_labels"]["deepseek-flash"] == "DeepSeek Flash (V4.1-Flash-1214)"
    assert deepseek["submodel_labels"]["deepseek-v4-flash"] == "DeepSeek V4 Flash (old name, routed to V4.1-Flash-1214)"

    # Grok: 구독 CLI 가 이 계정에 grok-4.7 만 내도 ID 는 지우지 않는다(은퇴가 확인되지 않았고 API 문서에 4.6 · 4.5 가 있다)
    assert BY_ID["grok-cli"]["submodels"] == BY_ID["grok-acp"]["submodels"] == [
        "grok-4.7", "grok-4.7-build-fast", "grok-4.6", "grok-4.5", "composer-2.5"]                  # Composer 는 2026-12-26 에 붙었다
    grok_api = BY_ID["grok-api"]
    # 2026-10-20: 공식 모델 목록(https://docs.x.ai/developers/models)에 있는 grok-4.3 · grok-build-0.1 을 더했다 — 단가는 확인 전이라 모른다(null).
    # 2026-10-28: 같은 문서로 단가를 채웠다(`test_model_catalog.test_the_2026_10_28_price_research_is_in_the_catalog`)
    # 2026-12-27: grok-build-0.1 은 2026-11-19 에 끝나 은퇴 표로 옮겼다
    assert grok_api["submodels"] == ["grok-4.7", "grok-4.6", "grok-4.5", "grok-4.3"]
    assert grok_api["retire_after"] == {"grok-build-0.1": "2026-11-19"}
    assert (grok_api["pricing"]["input_per_mtok"], grok_api["pricing"]["output_per_mtok"],
            grok_api["pricing"]["cached_input_per_mtok"]) == (2.0, 6.0, 0.5)                       # 기본 모델(grok-4.7)의 단가가 맨 위 칸이다
    assert "grok-4.7" not in grok_api["pricing"]["submodels"]                                       # 기본 모델 행은 두 벌이 된다

    # Kimi: 그때의 넷은 그대로이고 2026-12-26 에 셋이 붙었다
    for mid in ("kimi", "kimi-acp"):
        assert BY_ID[mid]["submodels"] == ["kimi-code/kimi-for-coding", "kimi-code/kimi-for-coding-highspeed",
                                           "kimi-code/k3", "kimi-code/k3-256k", "kimi-code/k3.2-flash",
                                           "kimi-code/k3.1-pro", "kimi-code/k3.1-pro-highspeed"], mid

    # opencode: ACP 는 광고된 모델을 싣고(agent-default 가 첫 항목 · 기본), argv 엔트리는 인자에 모델이 없어 그대로다. 무료 목록은 돌아가며 바뀐다 -
    # 그때의 열넷 중 2026-12-13 에 내려가 있던 아홉은 지우지 않고 retired 로 옮겼다(이름은 목록 아니면 은퇴 표에 있다)
    acp, argv = BY_ID["opencode-acp"], BY_ID["opencode"]
    assert acp["cli_model"] == "agent-default" == acp["submodels"][0]
    known = set(acp["submodels"]) | set(acp["retire_after"])
    assert set(OPENCODE_ACP_MODELS_2026_10_19) <= known and not set(acp["submodels"]) & set(acp["retire_after"])
    assert set(acp["submodel_labels"]) == set(acp["submodels"])
    assert argv["submodels"] == ["agent-default"]


