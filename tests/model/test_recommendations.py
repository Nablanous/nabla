"""OR2 Recommended 표지 계산 · 공통 자격 술어 · 출처 허락 게이트 시험(N3 · PRD §5.6)."""
from __future__ import annotations

import ast
import copy
import json
import subprocess
from pathlib import Path

import pytest

from backend import agent_profiles as ap

from _paths import REPO_ROOT
from _optional import needs_seed_roster

ROOT = REPO_ROOT
CHAT_MODEL_JS = (ROOT / "frontend/src/lib/chatModel.js").as_uri()
MODELS_JS = (ROOT / "frontend/src/lib/models.js").as_uri()


def _make_profile(
    agent_id: str,
    submodel: str,
    *,
    score: float = 80.0,
    source: str = "epoch",
    fetched_at: str = "2026-10-12T00:00:00Z",
    state: str = "fresh",
    low_coverage: bool = False,
    enabled: bool = True,
    installed: bool = True,
    signed_in: str = "yes",
    available: bool = True,
    cap_state: str = "normal",
    billing: str = "subscription",
    billing_note: str | None = None,
    superseded_by: str | None = None,
    retire_after: str | None = None,
    runtime: str = "cli",
    transport: str = "headless",
    capabilities: dict | None = None,
    outcomes_by_tk: dict | None = None,
) -> dict:
    caps = {
        "exact_answer": "NB",
        "structured_output": "D",
        "resume": "D",
        "native_fanout": "D",
        "mcp_selected": "D",
        "schedule": "D",
        "notify": "D",
        "permission": "D",
        "supports_mcp": True,
        "enforces_plan": True,
        "long_running": False,
        "source": "harness_capabilities",
        "computed_at": "2026-10-14T00:00:00Z",
    }
    if capabilities:
        caps.update(capabilities)

    benchmarks = [
        {
            "metric": "intelligence_index",
            "domain": "general",
            "value": score,
            "unit": "index",
            "higher_is_better": True,
            "source": source,
            "attribution": ap.SOURCES_META[source]["attribution"],
            "row": submodel,
            "submodel": submodel,
            "effort": "high",
            "fetched_at": fetched_at,
            "state": state,
            **({"low_coverage": True} if low_coverage else {}),
        },
        {
            "metric": "coding_index",
            "domain": "coding",
            "value": score,
            "unit": "index",
            "higher_is_better": True,
            "source": source,
            "attribution": ap.SOURCES_META[source]["attribution"],
            "row": submodel,
            "submodel": submodel,
            "effort": "high",
            "fetched_at": fetched_at,
            "state": state,
            **({"low_coverage": True} if low_coverage else {}),
        },
    ]

    return {
        "schema": 1,
        "agent_id": agent_id,
        "name": f"Agent {agent_id}",
        "agent_type": "standard",
        "base": {
            "harness": agent_id,
            "transport": transport,
            "adapter": "cli",
            "harness_mode": "isolated",
            "runtime": runtime,
            "source": "roster",
            "computed_at": "2026-10-14T00:00:00Z",
        },
        "status": {
            "enabled": enabled,
            "installed": installed,
            "signed_in": signed_in,
            "available": available,
            "reason": "Ready" if available else "Unavailable",
            "probe": {"ok": available, "version": "1.0", "at": "2026-10-14T00:00:00Z"},
            "source": "availability",
            "fetched_at": "2026-10-14T00:00:00Z",
            "computed_at": "2026-10-14T00:00:00Z",
        },
        "models": [
            {
                "model": agent_id,
                "submodel": submodel,
                "efforts": ["low", "medium", "high"],
                "default_effort": "high",
                "effort_aliases": {},
                "maker": "synth-maker",
                "billing": billing,
                "billing_note": billing_note,
                "superseded_by": superseded_by,
                "retire_after": retire_after,
                "source": "registry",
                "computed_at": "2026-10-14T00:00:00Z",
            }
        ],
        "capacity": {
            "state": cap_state,
            "pool_group": 1,
            "windows": [],
            "remaining_percent": 80.0,
            "as_of": "2026-10-14T00:00:00Z",
            "fresh": True,
            "why": None,
            "source": "usage",
            "fetched_at": "2026-10-14T00:00:00Z",
            "computed_at": "2026-10-14T00:00:00Z",
            "account_id": None,
            "account_label": None,
            "account_email": None,
            "account_plan": None,
        },
        "speed": {
            "observed": {},
            "public": None,
            "source": "nabla",
            "fetched_at": None,
            "computed_at": "2026-10-14T00:00:00Z",
        },
        "cost": {
            "list_price": {"input_per_mtok": 2.0, "output_per_mtok": 8.0, "source": "registry", "attribution": "Nabla", "as_of": "2026-10-01"},
            "observed": {},
            "source": "registry",
            "fetched_at": "2026-10-01",
            "computed_at": "2026-10-14T00:00:00Z",
        },
        "benchmarks": benchmarks,
        "capabilities": caps,
        "persona": {
            "summary": "Synthetic persona",
            "declared_task_kinds": ["coding"],
            "private_instructions": False,
            "soul_text": None,
            "source": "roster",
            "computed_at": "2026-10-14T00:00:00Z",
        },
        "skills": {
            "agent_skills": [],
            "bundles": [],
            "hidden_count": 0,
            "source": "roster",
            "computed_at": "2026-10-14T00:00:00Z",
        },
        "mcp": {
            "attached": [],
            "agent_config": {"count": 0, "checked_at": None, "servers": []},
            "source": "roster",
            "computed_at": "2026-10-14T00:00:00Z",
        },
        "outcomes": {
            "window_days": 90,
            "by_task_kind": outcomes_by_tk or {},
            "source": "outcomes",
            "computed_at": "2026-10-14T00:00:00Z",
        },
        "recommended": [],
        "provenance": {
            "source": "roster",
            "imported_at": None,
            "computed_at": "2026-10-14T00:00:00Z",
            "rev": "synthrev0001",
        },
    }


FOUR_BADGES = ("frontier_model", "coding", "orchestrator_eligible", "personal_agent_base")


@pytest.mark.parametrize(
    "case_name,mutator",
    [
        ("disabled", lambda p: p["status"].update({"enabled": False})),
        ("not_installed", lambda p: p["status"].update({"installed": False})),
        ("signed_out", lambda p: p["status"].update({"signed_in": "no"})),
        ("capacity_exhausted", lambda p: p["capacity"].update({"state": "exhausted"})),
        ("capacity_critical", lambda p: p["capacity"].update({"state": "critical"})),
        ("metered_without_consent", lambda p: p["capacity"].update({"state": "metered"})),
        ("fable_submodel", lambda p: p["models"][0].update({"submodel": "claude-fable-5-1"})),
        ("best_alias", lambda p: p["models"][0].update({"submodel": "best"})),
        ("billing_note_present", lambda p: p["models"][0].update({"billing_note": "may bill usage credits"})),
        ("superseded_by_connected", lambda p: p["models"][0].update({"superseded_by": "fallback-sub-1"})),
        ("retired_already", lambda p: p["models"][0].update({"retire_after": "2026-10-10"})),
        ("retiring_within_30_days", lambda p: p["models"][0].update({"retire_after": "2026-11-05"})),
        ("cloud_runtime", lambda p: p["base"].update({"runtime": "cloud"})),
    ],
)
def test_common_eligibility_predicate_across_all_four_badges(case_name, mutator):
    """N3: 공통 술어 하나가 네 표지(`frontier_model`, 과제 종류 `coding`, `orchestrator_eligible`, `personal_agent_base`) 모두에서 부적격 후보를 뺀다."""
    candidate = _make_profile("top-agent", "top-sub-1", score=95.0)
    fallback = _make_profile("fallback-agent", "fallback-sub-1", score=70.0)

    mutator(candidate)

    ok, reason = ap.is_eligible_for_recommendation(
        candidate,
        candidate["models"][0],
        allow_metered=False,
        today="2026-10-14",
        connected_submodels={"top-sub-1", "fallback-sub-1"},
    )
    assert ok is False, f"{case_name} should fail common eligibility predicate"
    assert reason is not None

    recs = ap.recommendations(
        [candidate, fallback],
        audience="owner",
        installed_build=False,
        allow_metered=False,
        domains=FOUR_BADGES,
        today="2026-10-14",
    )
    for badge_key in FOUR_BADGES:
        assert badge_key in recs, f"{case_name}: {badge_key} missing fallback recommendation"
        assert recs[badge_key]["agent_id"] == "fallback-agent", (
            f"{case_name}: disqualified top-agent leaked into {badge_key}"
        )


def test_stale_or_low_coverage_public_benchmarks_excluded_from_public_badges():
    """공개 지표 데이터가 7일보다 낡았거나 `low_coverage` 이면 공개 추천에서 빠진다(PRD §5.6)."""
    stale_top = _make_profile(
        "stale-agent",
        "stale-sub",
        score=96.0,
        fetched_at="2026-10-01T00:00:00Z",  # today=2026-10-14 기준 13일 경과 (> 7일)
    )
    low_cov_top = _make_profile(
        "lowcov-agent",
        "lowcov-sub",
        score=94.0,
        fetched_at="2026-10-13T00:00:00Z",
        low_coverage=True,
    )
    fresh_runner = _make_profile(
        "fresh-agent",
        "fresh-sub",
        score=75.0,
        fetched_at="2026-10-13T00:00:00Z",
    )

    recs = ap.recommendations(
        [stale_top, low_cov_top, fresh_runner],
        audience="owner",
        domains=("frontier_model", "coding", "orchestrator_eligible"),
        today="2026-10-14",
    )
    for key in ("frontier_model", "coding", "orchestrator_eligible"):
        assert recs[key]["agent_id"] == "fresh-agent"


def test_badge_specific_capability_gates_for_orchestrator_and_personal_agent():
    """orchestrator_eligible 은 exact_answer·structured_output 을, personal_agent_base 는 schedule·notify 를 요구한다."""
    no_exact = _make_profile(
        "scrape-only",
        "scrape-sub",
        score=95.0,
        capabilities={"exact_answer": "N", "structured_output": "D", "schedule": "N", "notify": "N"},
    )
    full_caps = _make_profile(
        "capable-agent",
        "capable-sub",
        score=72.0,
        capabilities={"exact_answer": "NB", "structured_output": "D", "schedule": "D", "notify": "F"},
    )

    recs = ap.recommendations(
        [no_exact, full_caps],
        audience="owner",
        domains=("orchestrator_eligible", "personal_agent_base"),
        today="2026-10-14",
    )
    assert recs["orchestrator_eligible"]["agent_id"] == "capable-agent"
    assert recs["personal_agent_base"]["agent_id"] == "capable-agent"


def test_source_permission_gating_across_owner_agent_and_installed_build():
    """AA 는 개발판 owner 에서만 허용되고, agent 청중이나 설치본(`installed_build=True`)에서는 0건이며 Epoch/Arena 로 폴백한다."""
    aa_only = _make_profile("aa-winner", "aa-sub", score=92.0, source="aa")
    epoch_runner = _make_profile("epoch-winner", "epoch-sub", score=81.0, source="epoch")
    or_only = _make_profile("or-agent", "or-sub", score=99.0, source="openrouter")

    # 1. 개발 체크아웃 owner 화면: AA 허용 (OpenRouter 는 selection_guidance=False 라 언제나 제외)
    owner_dev = ap.recommendations(
        [aa_only, epoch_runner, or_only],
        audience="owner",
        installed_build=False,
        domains=("frontier_model", "coding"),
        today="2026-10-14",
    )
    assert owner_dev["coding"]["agent_id"] == "aa-winner"
    assert owner_dev["coding"]["source"] == "aa"

    # 2. 설치본(`installed_build=True`) owner 화면: AA 차단 -> Epoch 선택
    owner_installed = ap.recommendations(
        [aa_only, epoch_runner, or_only],
        audience="owner",
        installed_build=True,
        domains=("frontier_model", "coding"),
        today="2026-10-14",
    )
    assert owner_installed["coding"]["agent_id"] == "epoch-winner"
    assert owner_installed["coding"]["source"] == "epoch"

    # 3. agent 청중: 개발판이어도 AA 차단 -> Epoch 선택
    agent_recs = ap.recommendations(
        [aa_only, epoch_runner, or_only],
        audience="agent",
        installed_build=False,
        domains=("frontier_model", "coding"),
        today="2026-10-14",
    )
    assert agent_recs["coding"]["agent_id"] == "epoch-winner"
    assert agent_recs["coding"]["source"] == "epoch"

    # 4. project(profile, "agent") 에서 AA 출처의 recommended · benchmarks 가 0건인지 확인
    aa_with_rec = copy.deepcopy(aa_only)
    aa_with_rec["recommended"] = [
        {
            "for": "coding",
            "basis": "public",
            "source": "aa",
            "as_of": "2026-10-12T00:00:00Z",
            "computed_at": "2026-10-14T00:00:00Z",
            "submodel": "aa-sub",
            "effort": "high",
            "metric": "coding_index",
            "value": 92.0,
            "rank": 1,
            "badge": "Recommended",
            "tooltip": "Top on coding_index",
        }
    ]
    projected_agent = ap.project(aa_with_rec, audience="agent")
    assert projected_agent["benchmarks"] == []
    assert projected_agent["recommended"] == []


def test_measured_overrides_public_is_false_by_default_and_requires_n_ge_10():
    """기본값(`measured_overrides_public=False`)에서는 내부 측정이 공개 벤치마크를 덮지 않는다."""
    pub_leader = _make_profile(
        "pub-leader",
        "pub-sub",
        score=88.0,
        source="epoch",
        outcomes_by_tk={
            "coding": {
                "n": 15,
                "state": "measured",
                "first_review_clean": {"rate": 0.50, "n": 15, "low_95": 0.30, "high_95": 0.70},
                "failure_rate": {"rate": 0.10, "n": 15, "low_95": 0.02, "high_95": 0.30},
                "median_seconds": 20.0,
            }
        },
    )
    meas_leader = _make_profile(
        "meas-leader",
        "meas-sub",
        score=74.0,
        source="epoch",
        outcomes_by_tk={
            "coding": {
                "n": 20,
                "state": "measured",
                "first_review_clean": {"rate": 0.90, "n": 20, "low_95": 0.70, "high_95": 0.97},
                "failure_rate": {"rate": 0.05, "n": 20, "low_95": 0.01, "high_95": 0.24},
                "median_seconds": 12.0,
            }
        },
    )

    # 1. 기본값 measured_overrides_public=False -> 공개 벤치마크 1위(pub-leader) 선택
    default_recs = ap.recommendations([pub_leader, meas_leader], domains=("coding",), today="2026-10-14")
    assert default_recs["coding"]["agent_id"] == "pub-leader"
    assert default_recs["coding"]["basis"] == "public"

    # 2. measured_overrides_public=True -> n >= 10 내부 측정 1위(meas-leader) 선택
    override_recs = ap.recommendations(
        [pub_leader, meas_leader],
        measured_overrides_public=True,
        domains=("coding",),
        today="2026-10-14",
    )
    assert override_recs["coding"]["agent_id"] == "meas-leader"
    assert override_recs["coding"]["basis"] == "measured"
    assert override_recs["coding"]["source"] == "nabla"

    # 3. n < 10 인 내부 측정은 measured_overrides_public=True 여도 자격 미달이라 공개 벤치마크로 폴백
    meas_leader["outcomes"]["by_task_kind"]["coding"]["n"] = 8
    meas_leader["outcomes"]["by_task_kind"]["coding"]["state"] = "unmeasured"
    pub_leader["outcomes"]["by_task_kind"]["coding"]["n"] = 5
    pub_leader["outcomes"]["by_task_kind"]["coding"]["state"] = "unmeasured"
    small_n_recs = ap.recommendations(
        [pub_leader, meas_leader],
        measured_overrides_public=True,
        domains=("coding",),
        today="2026-10-14",
    )
    assert small_n_recs["coding"]["agent_id"] == "pub-leader"
    assert small_n_recs["coding"]["basis"] == "public"


def test_frontend_model_pickers_read_computed_recommendations():
    """프론트엔드 `recommendedBadge` 와 `rosterChoices` 가 서버 `recommended` 배열을 읽어 표지를 그린다."""
    script = f"""
    import {{ recommendedBadge }} from '{MODELS_JS}';
    import {{ rosterChoices }} from '{CHAT_MODEL_JS}';

    const agent = {{
      id: 'codex',
      name: 'Codex',
      enabled: true,
      engine: {{ model_id: 'codex', submodel: 'gpt-5-4' }},
      recommended: [
        {{
          for: 'coding',
          basis: 'public',
          source: 'epoch',
          submodel: 'gpt-5-4',
          effort: 'high',
          metric: 'coding_index',
          value: 82.0,
          rank: 1,
          badge: 'Recommended',
          tooltip: 'Recommended for coding · coding_index=82.0 (source: epoch)'
        }}
      ]
    }};
    const models = [{{
      id: 'codex',
      available: true,
      submodels: ['gpt-5-4', 'gpt-5-4-mini', 'claude-fable-5-1'],
      billing_notes: {{ 'claude-fable-5-1': 'usage credits' }}
    }}];

    const b1 = recommendedBadge(agent, 'gpt-5-4', 'coding', models[0]);
    const b2 = recommendedBadge(agent, 'gpt-5-4-mini', 'coding', models[0]);
    const bFable = recommendedBadge(agent, 'claude-fable-5-1', 'coding', models[0]);
    const choices = rosterChoices(agent, models[0]);
    console.log(JSON.stringify({{ b1, b2, bFable, options: choices.model.options }}));
    """
    r = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    out = json.loads(r.stdout.strip())
    assert out["b1"]["badge"] == "Recommended"
    assert "coding_index=82.0" in out["b1"]["tooltip"]
    assert out["b2"] is None
    assert out["bFable"] is None
    opts_by_val = {o["value"]: o for o in out["options"] if o.get("value")}
    assert opts_by_val["gpt-5-4"].get("note") == "Recommended"
    assert "coding_index=82.0" in (opts_by_val["gpt-5-4"].get("title") or "")
    assert "Recommended" not in (opts_by_val["gpt-5-4-mini"].get("note") or "")
    assert opts_by_val["claude-fable-5-1"].get("note") == "may bill usage credits"


def test_recommendation_functions_contain_no_hardcoded_model_or_agent_literals():
    """N3: 추천 계산 함수 안에 에이전트·모델 이름 리터럴이 박혀 있지 않아야 한다."""
    src = (ROOT / "backend/agent_profiles.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    target_fns = {
        "is_eligible_for_recommendation",
        "_compute_recommendations_for_profiles",
        "recommendations",
    }
    forbidden_substrings = (
        "claude-sonnet",
        "claude-opus",
        "claude-fable",
        "gpt-5",
        "gpt-6",
        "kimi-k2",
        "grok-4",
        "gemini-2",
        "deepseek",
    )
    found_fns = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in target_fns:
            found_fns.add(node.name)
            for child in ast.walk(node):
                if isinstance(child, ast.Constant) and isinstance(child.value, str):
                    low = child.value.lower()
                    for bad in forbidden_substrings:
                        assert bad not in low, f"Hardcoded model literal {child.value!r} found in {node.name}"
    assert found_fns == target_fns


def test_registry_roster_and_models_attach_recommendations(monkeypatch, tmp_path):
    """`/api/registry/roster` 와 `/api/registry/models` 가 파생 `recommended` 칸을 붙여 UI 픽커로 전달한다."""
    from backend import profile_sources as ps, registry_api, roster, storage

    reg_dir = tmp_path / "registry"
    roster_d = reg_dir / "roster"
    roster_d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(storage, "registry_dir", lambda: reg_dir)
    monkeypatch.setattr(roster, "roster_dir", lambda: roster_d)

    models_doc = [
        {
            "id": "codex",
            "name": "Codex CLI",
            "provider": "openai",
            "interface": "cli",
            "adapter": "codex",
            "command": "codex",
            "cli_model": "gpt-5-4",
            "submodels": ["gpt-5-4", "gpt-5-4-mini"],
            "efforts": ["low", "medium", "high"],
            "available": True,
        }
    ]
    (reg_dir / "models.json").write_text(json.dumps(models_doc), encoding="utf-8")
    agent_doc = {
        "id": "codex",
        "name": "Codex",
        "description": "Coding agent",
        "runtime": "cli",
        "engine": {"model_id": "codex", "submodel": "gpt-5-4"},
        "harness": {"effort": "high"},
        "capabilities": {"agentic": True, "supports_session": True, "workspace": "optional", "permission": "enforced"},
        "auth": {},
        "provenance": {"source": "form", "imported_at": "2026-10-14T00:00:00", "origin": "codex", "checksum": None},
        "source": "user",
    }
    (roster_d / "codex.json").write_text(json.dumps(agent_doc), encoding="utf-8")

    ps.write_cache(
        "epoch",
        [
            {"slug": "gpt-5-4", "name": "GPT-5.4", "intelligence_index": 85.0, "coding_index": 76.5, "evals": {"eci": 152.0, "swe_bench": 76.5}},
            {"slug": "gpt-5-4-mini", "name": "GPT-5.4 Mini", "intelligence_index": 72.0, "coding_index": 64.0, "evals": {"eci": 138.0, "swe_bench": 64.0}},
        ],
    )
    monkeypatch.setattr(
        ap.availability,
        "cached_entry_status",
        lambda _e, _a, **_kw: {"installed": True, "signed_in": "yes", "available": True, "reason": "Connected"},
    )
    monkeypatch.setattr(ap.availability, "check_availability", lambda _m: (True, "Connected"))

    roster_rows = registry_api.registry_roster()
    assert len(roster_rows) == 1
    assert isinstance(roster_rows[0].get("recommended"), list)
    assert any(r.get("for") == "coding" and r.get("submodel") == "gpt-5-4" for r in roster_rows[0]["recommended"])

    single_row = registry_api.registry_roster_one("codex")
    assert any(r.get("for") == "coding" and r.get("submodel") == "gpt-5-4" for r in single_row["recommended"])

    model_rows = registry_api.registry_models()
    assert len(model_rows) == 1
    assert isinstance(model_rows[0].get("recommended"), list)
    assert any(r.get("for") == "coding" and r.get("submodel") == "gpt-5-4" for r in model_rows[0]["recommended"])

    # 저장 시 파생 칸 `recommended` 가 스키마 오류를 일으키거나 파일에 굳지 않아야 한다
    saved = roster.save_agent(single_row, base_version=single_row["base_version"])
    assert "recommended" not in saved
    saved_disk = json.loads((roster_d / "codex.json").read_text(encoding="utf-8"))
    assert "recommended" not in saved_disk

    # D194 — orchestrator 자리의 표지(`orchestrator_eligible`)와 자격 칸(`eligibility`)도 응답에만 있다
    assert any(r.get("for") == "orchestrator_eligible" for r in roster_rows[0]["recommended"])
    elig = roster_rows[0]["eligibility"]
    assert isinstance(elig["orchestrator"]["ok"], bool) and isinstance(elig["orchestrator"]["reasons"], list)
    assert set(elig["auto_worker"]) == {"headless", "pty"}
    fresh = registry_api.registry_roster_one("codex")
    assert "eligibility" in fresh
    resaved = roster.save_agent(fresh, base_version=fresh["base_version"])
    assert "eligibility" not in resaved
    assert "eligibility" not in json.loads((roster_d / "codex.json").read_text(encoding="utf-8"))


@needs_seed_roster
def test_roster_eligibility_explains_without_blocking():
    """N4 — 자격이 모자란 에이전트도 고를 수 있고 까닭 한 줄이 보인다: 문장은 검증기 · 화면이 같이 쓰는 한 벌이다.
    설치 · 로그인은 이 칸이 읽지 않는다(구조적인 까닭만 — 실행 시점에 러너가 다시 잰다)."""
    from backend import roster

    hermes = ap.roster_eligibility(roster.get_agent("hermes"))
    assert hermes["orchestrator"]["ok"] is False
    assert ap.ORCHESTRATOR_FIT_MESSAGES["personal_profile"] in hermes["orchestrator"]["reasons"]
    assert hermes["auto_worker"]["headless"]["ok"] is False and hermes["auto_worker"]["headless"]["reason"]
    codex = ap.roster_eligibility(roster.get_agent("codex"))
    assert codex["auto_worker"]["headless"] == {"ok": True, "reason": None, "code": None}
    assert codex["auto_worker"]["pty"]["code"] == "capability_missing", "터미널 자리에서는 자체 하위 에이전트를 끌 길이 없다"
    grok = ap.orchestrator_fit(roster.get_agent("grok"), None, transport="pty")
    assert [r["code"] for r in grok] == ["exact_answer", "structured_output"]

