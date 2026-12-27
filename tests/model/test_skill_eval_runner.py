"""PR D 결정론적 픽스처 기반 Skill Eval Runner MVP 단위 · 모델 테스트."""
from __future__ import annotations

import json
import pytest

from backend import eval_store, skill_eval_runner, skill_store, storage


@pytest.fixture
def isolated_root(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "registry" / "skills").mkdir(parents=True, exist_ok=True)
    (tmp_path / "registry" / "evals").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _register_skill(name: str = "json_report_skill") -> None:
    text = skill_store.compose({
        "name": name,
        "title": "JSON Report Skill",
        "description": "Emits structured JSON review reports",
        "when_to_use": "When generating a structured review report",
        "tools": "git",
        "task": "Return JSON with status and count fields.",
        "procedure": "1. Analyze diff.\n2. Emit JSON.",
        "checks": "- Output JSON includes status='ok' and count as integer.",
    })
    skill_store.create(text)


def _register_evals() -> None:
    eval_store.save({
        "schema_version": 1,
        "id": "assert_json_ok",
        "display_name": "JSON Assertion",
        "description": "Checks status and count fields plus substring",
        "kind": "assertion",
        "applies_to": "node_output",
        "version": 0,
        "checks": [
            {"op": "contains", "target": "output", "expected": "\"status\""},
            {"op": "json_field_equal", "target": "meta.ok", "expected": True},
            {"op": "json_field_equal", "target": "count", "expected": 1},
        ],
    }, create=True)
    eval_store.save({
        "schema_version": 1,
        "id": "ref_exact_ok",
        "display_name": "Exact Reference",
        "description": "Exact text match",
        "kind": "reference",
        "applies_to": "node_output",
        "version": 0,
        "reference": {"text": "READY", "method": "exact"},
    }, create=True)
    eval_store.save({
        "schema_version": 1,
        "id": "ref_semantic_judge",
        "display_name": "Semantic Reference",
        "description": "Needs a model judge",
        "kind": "reference",
        "applies_to": "node_output",
        "version": 0,
        "reference": {"text": "Clear summary", "method": "semantic"},
    }, create=True)
    eval_store.save({
        "schema_version": 1,
        "id": "rubric_quality",
        "display_name": "Rubric Quality",
        "description": "Needs a model or human judge",
        "kind": "rubric",
        "applies_to": "node_output",
        "version": 0,
        "criteria": [{"id": "clarity", "description": "Output is clear and concise"}],
    }, create=True)


def test_deterministic_assertion_eval_passes_and_enforces_bool_vs_int(isolated_root):
    _register_skill()
    _register_evals()

    passed = skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["assert_json_ok"],
        "fixtures": [{"id": "case_1", "output": '{"status":"ok","meta":{"ok":true},"count":1}'}],
    })
    assert passed["execution_mode"] == "fixture_only"
    assert passed["real_model"] is False
    assert passed["skill_validated"] is True
    assert passed["evals_defined"] == 1
    assert passed["evals_executed"] == 1
    assert passed["evals_skipped_requires_model"] == 0
    assert passed["overall_status"] == "passed"

    # Python에서 True == 1 이지만 strict equality 는 bool vs int 불일치를 실패로 잡는다
    failed = skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["assert_json_ok"],
        "fixtures": [{"id": "case_bool_int", "output": '{"status":"ok","meta":{"ok":1},"count":true}'}],
    })
    assert failed["overall_status"] == "failed"
    assert failed["results"][0]["failed_cases"] == 1

    # 두 실행이 서로 덮어쓰지 않고 모두 파일 아티팩트로 보존된다
    listed = skill_eval_runner.list_runs("json_report_skill")
    assert len(listed["runs"]) == 2
    assert {r["run_id"] for r in listed["runs"]} == {passed["run_id"], failed["run_id"]}
    assert skill_eval_runner.get_run("json_report_skill", passed["run_id"])["overall_status"] == "passed"
    assert skill_eval_runner.get_run("json_report_skill", failed["run_id"])["overall_status"] == "failed"


def test_rubric_and_semantic_reference_never_falsely_pass_in_fixture_mode(isolated_root):
    _register_skill()
    _register_evals()

    res = skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["ref_exact_ok", "ref_semantic_judge", "rubric_quality"],
        "fixtures": [{"id": "case_exact", "output": "READY"}],
    })
    assert res["execution_mode"] == "fixture_only"
    assert res["real_model"] is False
    assert res["evals_defined"] == 3
    assert res["evals_executed"] == 1
    assert res["evals_skipped_requires_model"] == 2
    assert res["overall_status"] == "incomplete_requires_model"
    by_id = {r["eval_id"]: r for r in res["results"]}
    assert by_id["ref_exact_ok"]["status"] == "passed" and by_id["ref_exact_ok"]["executed"] is True
    assert by_id["ref_semantic_judge"]["status"] == "skipped_requires_model" and by_id["ref_semantic_judge"]["executed"] is False
    assert by_id["rubric_quality"]["status"] == "skipped_requires_model" and by_id["rubric_quality"]["executed"] is False


def test_closed_fixture_schema_rejects_extra_fields_and_missing_targets(isolated_root):
    _register_skill()
    _register_evals()

    with pytest.raises(skill_eval_runner.SkillEvalRunError, match="Unsupported fields"):
        skill_eval_runner.run_fixture_eval("json_report_skill", {
            "eval_ids": ["ref_exact_ok"],
            "fixtures": [{"id": "c1", "output": "READY"}],
            "run_model": True,
        })

    with pytest.raises(skill_eval_runner.SkillEvalRunError, match="unsupported fields"):
        skill_eval_runner.run_fixture_eval("json_report_skill", {
            "eval_ids": ["ref_exact_ok"],
            "fixtures": [{"id": "c1", "output": "READY", "shell_cmd": "rm -rf /"}],
        })

    with pytest.raises(skill_eval_runner.SkillEvalRunMissing, match="Skill"):
        skill_eval_runner.run_fixture_eval("missing_skill", {
            "eval_ids": ["ref_exact_ok"],
            "fixtures": [{"id": "c1", "output": "READY"}],
        })


def test_cli_skills_eval_run_and_eval_runs(isolated_root, tmp_path, capsys):
    from backend import cli

    _register_skill()
    _register_evals()
    fx = tmp_path / "fixtures.json"
    fx.write_text(json.dumps({"eval_ids": ["ref_exact_ok"], "fixtures": [{"id": "c1", "output": "READY"}]}), encoding="utf-8")

    assert cli.main(["skills", "eval-run", "json_report_skill", str(fx), "--json"]) == 0
    ran = json.loads(capsys.readouterr().out)
    assert ran["execution_mode"] == "fixture_only" and ran["real_model"] is False
    assert ran["overall_status"] == "passed"

    assert cli.main(["skills", "eval-runs", "json_report_skill", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [r["run_id"] for r in listed["runs"]] == [ran["run_id"]]

    # fail -> exit 1
    fx_fail = tmp_path / "fixtures_fail.json"
    fx_fail.write_text(json.dumps({"eval_ids": ["ref_exact_ok"], "fixtures": [{"id": "c_fail", "output": "NOT_READY"}]}), encoding="utf-8")
    assert cli.main(["skills", "eval-run", "json_report_skill", str(fx_fail), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["overall_status"] == "failed"

    # mixed pass + skipped_requires_model -> exit 3 (distinct from exit 0 all-pass)
    fx_mixed = tmp_path / "fixtures_mixed.json"
    fx_mixed.write_text(json.dumps({
        "eval_ids": ["ref_exact_ok", "ref_semantic_judge", "rubric_quality"],
        "fixtures": [{"id": "c_mix", "output": "READY"}],
    }), encoding="utf-8")
    assert cli.main(["skills", "eval-run", "json_report_skill", str(fx_mixed), "--json"]) == 3
    mixed = json.loads(capsys.readouterr().out)
    assert mixed["overall_status"] == "incomplete_requires_model"
    assert mixed["evals_executed"] == 1 and mixed["evals_skipped_requires_model"] == 2

    # all-skipped -> exit 3 (never exit 0)
    fx_all_skip = tmp_path / "fixtures_skip.json"
    fx_all_skip.write_text(json.dumps({
        "eval_ids": ["ref_semantic_judge", "rubric_quality"],
        "fixtures": [{"id": "c_skip", "output": "READY"}],
    }), encoding="utf-8")
    assert cli.main(["skills", "eval-run", "json_report_skill", str(fx_all_skip), "--json"]) == 3
    all_skip = json.loads(capsys.readouterr().out)
    assert all_skip["overall_status"] == "incomplete_requires_model"
    assert all_skip["evals_executed"] == 0 and all_skip["evals_skipped_requires_model"] == 2

    # text output includes skipped_requires_model and missing run_id exits 1
    assert cli.main(["skills", "eval-run", "json_report_skill", str(fx_all_skip)]) == 3
    text_out = capsys.readouterr().out
    assert "status=incomplete_requires_model" in text_out and "skipped_requires_model=2" in text_out
    assert cli.main(["skills", "eval-runs", "json_report_skill", "ser_" + "0" * 32]) == 1
    capsys.readouterr()

    # invalid JSON / missing file / missing skill / missing eval -> exit 2
    assert cli.main(["skills", "eval-run", "json_report_skill", str(tmp_path / "missing.json")]) == 2
    capsys.readouterr()

    fx_malformed = tmp_path / "malformed.json"
    fx_malformed.write_text("{not valid json", encoding="utf-8")
    assert cli.main(["skills", "eval-run", "json_report_skill", str(fx_malformed)]) == 2
    capsys.readouterr()

    fx_nan = tmp_path / "nan.json"
    fx_nan.write_text('{"eval_ids": ["ref_exact_ok"], "fixtures": [{"id": "c1", "output": "READY"}], "bad": NaN}', encoding="utf-8")
    assert cli.main(["skills", "eval-run", "json_report_skill", str(fx_nan)]) == 2
    capsys.readouterr()

    fx_dup = tmp_path / "dup.json"
    fx_dup.write_text('{"eval_ids": ["ref_exact_ok"], "eval_ids": ["ref_exact_ok"], "fixtures": [{"id": "c1", "output": "READY"}]}', encoding="utf-8")
    assert cli.main(["skills", "eval-run", "json_report_skill", str(fx_dup)]) == 2
    capsys.readouterr()

    assert cli.main(["skills", "eval-run", "no_such_skill", str(fx)]) == 2
    capsys.readouterr()

    fx_missing_eval = tmp_path / "missing_eval.json"
    fx_missing_eval.write_text(json.dumps({"eval_ids": ["no_such_eval"], "fixtures": [{"id": "c1", "output": "READY"}]}), encoding="utf-8")
    assert cli.main(["skills", "eval-run", "json_report_skill", str(fx_missing_eval)]) == 2
    capsys.readouterr()


def test_recursive_json_equality_and_literal_exact_reference(isolated_root):
    _register_skill()
    eval_store.save({
        "schema_version": 1,
        "id": "assert_nested_types",
        "display_name": "Nested JSON Types",
        "description": "Checks nested dict, list, and scalar equality",
        "kind": "assertion",
        "applies_to": "node_output",
        "version": 0,
        "checks": [
            {"op": "json_field_equal", "target": "obj", "expected": {"flag": True, "zero": False, "n": 1}},
            {"op": "json_field_equal", "target": "arr", "expected": [True, False, [1, 0]]},
            {"op": "json_field_equal", "target": "scalar", "expected": "ok"},
        ],
    }, create=True)
    eval_store.save({
        "schema_version": 1,
        "id": "assert_equals_scalar",
        "display_name": "Scalar Equals",
        "description": "Checks literal output equality",
        "kind": "assertion",
        "applies_to": "node_output",
        "version": 0,
        "checks": [{"op": "equals", "target": "output", "expected": "DONE"}],
    }, create=True)
    eval_store.save({
        "schema_version": 1,
        "id": "ref_exact_literal",
        "display_name": "Literal Exact Reference",
        "description": "Exact literal reference without stripping",
        "kind": "reference",
        "applies_to": "node_output",
        "version": 0,
        "reference": {"text": "READY", "method": "exact"},
    }, create=True)
    eval_store.save({
        "schema_version": 1,
        "id": "ref_exact_ws",
        "display_name": "Whitespace Exact Reference",
        "description": "Preserves expected whitespace literally",
        "kind": "reference",
        "applies_to": "node_output",
        "version": 0,
        "reference": {"text": "  READY\n", "method": "exact"},
    }, create=True)

    # Nested dict & list matching exact JSON types (1.0 == 1 numeric equality kept, bool distinct)
    ok_nested = skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["assert_nested_types"],
        "fixtures": [{"id": "n_ok", "output": '{"obj":{"flag":true,"zero":false,"n":1.0},"arr":[true,false,[1,0]],"scalar":"ok"}'}],
    })
    assert ok_nested["overall_status"] == "passed"

    # Nested object bool vs int mismatch must FAIL
    bad_obj = skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["assert_nested_types"],
        "fixtures": [{"id": "n_bad_obj", "output": '{"obj":{"flag":1,"zero":0,"n":true},"arr":[true,false,[1,0]],"scalar":"ok"}'}],
    })
    assert bad_obj["overall_status"] == "failed"
    assert bad_obj["results"][0]["cases"][0]["checks"][0]["passed"] is False

    # Nested list bool vs int mismatch must FAIL
    bad_arr = skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["assert_nested_types"],
        "fixtures": [{"id": "n_bad_arr", "output": '{"obj":{"flag":true,"zero":false,"n":1},"arr":[1,0,[true,false]],"scalar":"ok"}'}],
    })
    assert bad_arr["overall_status"] == "failed"
    assert bad_arr["results"][0]["cases"][0]["checks"][1]["passed"] is False

    # Scalar equals is literal (whitespace fails)
    assert skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["assert_equals_scalar"],
        "fixtures": [{"id": "eq_ok", "output": "DONE"}],
    })["overall_status"] == "passed"
    assert skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["assert_equals_scalar"],
        "fixtures": [{"id": "eq_ws", "output": "DONE\n"}],
    })["overall_status"] == "failed"

    # Exact reference is literal: surrounding whitespace MUST FAIL
    ws_fail = skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["ref_exact_literal"],
        "fixtures": [
            {"id": "lead_space", "output": " READY"},
            {"id": "trail_nl", "output": "READY\n"},
            {"id": "both_ws", "output": "  READY  "},
        ],
    })
    assert ws_fail["overall_status"] == "failed"
    assert ws_fail["results"][0]["passed_cases"] == 0
    assert ws_fail["results"][0]["failed_cases"] == 3

    # Exact reference with whitespace in expected text matches literally and rejects stripped form
    assert skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["ref_exact_ws"],
        "fixtures": [{"id": "lit_ok", "output": "  READY\n"}],
    })["overall_status"] == "passed"
    assert skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["ref_exact_ws"],
        "fixtures": [{"id": "lit_stripped", "output": "READY"}],
    })["overall_status"] == "failed"


def test_skill_validated_uses_loaded_skill_and_detects_name_mismatch_and_draft(isolated_root):
    _register_evals()
    # 1. File stem / frontmatter name mismatch -> skill_store.load() marks draft=True with name_mismatch
    mismatched_text = skill_store.compose({
        "name": "frontmatter_other_name",
        "title": "Mismatched Skill",
        "description": "Frontmatter name does not match filename stem",
        "when_to_use": "Testing mismatch",
        "tools": "git",
        "task": "Emit READY.",
        "procedure": "1. Emit READY.",
        "checks": "- Output is READY.",
    })
    (isolated_root / "registry" / "skills" / "registered_stem.md").write_text(mismatched_text, encoding="utf-8")
    loaded = skill_store.load("registered_stem")
    assert loaded is not None and loaded.draft is True and "name_mismatch" in loaded.reasons

    res_mismatch = skill_eval_runner.run_fixture_eval("registered_stem", {
        "eval_ids": ["ref_exact_ok"],
        "fixtures": [{"id": "c1", "output": "READY"}],
    })
    assert res_mismatch["overall_status"] == "passed"
    assert res_mismatch["skill_validated"] is False
    assert res_mismatch["skill"]["validated"] is False
    assert res_mismatch["skill"]["name"] == "registered_stem"
    assert res_mismatch["skill"]["version"] == skill_store.text_version(loaded.text)

    # 2. Draft skill missing checks section -> skill_validated=False even when fixture passes
    draft_text = skill_store.compose({
        "name": "draft_no_checks",
        "title": "Draft Skill",
        "description": "Missing checks section",
        "when_to_use": "Testing draft",
        "tools": "git",
        "task": "Emit READY.",
        "procedure": "1. Emit READY.",
        "checks": "",
    })
    (isolated_root / "registry" / "skills" / "draft_no_checks.md").write_text(draft_text, encoding="utf-8")
    res_draft = skill_eval_runner.run_fixture_eval("draft_no_checks", {
        "eval_ids": ["ref_exact_ok"],
        "fixtures": [{"id": "c1", "output": "READY"}],
    })
    assert res_draft["overall_status"] == "passed"
    assert res_draft["skill_validated"] is False
    assert res_draft["skill"]["validated"] is False


def test_boundaries_duplicates_malformed_recursion_redaction_collision_and_skill_scoping(isolated_root, monkeypatch):
    _register_skill("skill_alpha")
    _register_skill("skill_beta")
    _register_evals()
    for i in range(skill_eval_runner.MAX_EVALS_PER_RUN + 1):
        eval_store.save({
            "schema_version": 1,
            "id": f"bulk_eval_{i:02d}",
            "display_name": f"Bulk {i}",
            "description": "Exact READY check",
            "kind": "reference",
            "applies_to": "node_output",
            "version": 0,
            "reference": {"text": "READY", "method": "exact"},
        }, create=True)

    # Empty lists & over-cap counts
    for bad_body in (
        "not-a-dict",
        {"eval_ids": [], "fixtures": [{"id": "c1", "output": "READY"}]},
        {"eval_ids": ["ref_exact_ok"], "fixtures": []},
        {"eval_ids": [f"bulk_eval_{i:02d}" for i in range(skill_eval_runner.MAX_EVALS_PER_RUN + 1)],
         "fixtures": [{"id": "c1", "output": "READY"}]},
        {"eval_ids": ["ref_exact_ok"],
         "fixtures": [{"id": f"c_{i}", "output": "READY"} for i in range(skill_eval_runner.MAX_FIXTURES_PER_RUN + 1)]},
        {"eval_ids": ["ref_exact_ok", "ref_exact_ok"], "fixtures": [{"id": "c1", "output": "READY"}]},
        {"eval_ids": ["ref_exact_ok"], "fixtures": [{"id": "dup", "output": "READY"}, {"id": "dup", "output": "READY"}]},
        {"eval_ids": [123], "fixtures": [{"id": "c1", "output": "READY"}]},
        {"eval_ids": ["ref_exact_ok"], "fixtures": ["bad_case"]},
        {"eval_ids": ["ref_exact_ok"], "fixtures": [{"id": "../escape", "output": "READY"}]},
        {"eval_ids": ["ref_exact_ok"], "fixtures": [{"id": "c1", "output": 123}]},
        {"eval_ids": ["ref_exact_ok"], "fixtures": [{"id": "c1", "input": 123, "output": "READY"}]},
        {"eval_ids": ["ref_exact_ok"], "fixtures": [{"id": "c1", "output": "x" * (skill_eval_runner.MAX_OUTPUT_CHARS + 1)}]},
        {"eval_ids": ["ref_exact_ok"], "fixtures": [{"id": "c1", "input": "x" * (skill_eval_runner.MAX_INPUT_CHARS + 1), "output": "READY"}]},
        {"eval_ids": ["ref_exact_ok"], "fixtures": [{"id": f"big_{i}", "output": "x" * skill_eval_runner.MAX_OUTPUT_CHARS} for i in range(9)]},
    ):
        with pytest.raises(skill_eval_runner.SkillEvalRunError):
            skill_eval_runner.run_fixture_eval("skill_alpha", bad_body)

    # Exact cap acceptance: 16 evals and 32 fixtures, plus exact max output/input chars
    exact_cap = skill_eval_runner.run_fixture_eval("skill_alpha", {
        "eval_ids": [f"bulk_eval_{i:02d}" for i in range(skill_eval_runner.MAX_EVALS_PER_RUN)],
        "fixtures": [{"id": f"c_{i}", "output": "READY"} for i in range(skill_eval_runner.MAX_FIXTURES_PER_RUN)],
    })
    assert exact_cap["overall_status"] == "passed"
    assert exact_cap["evals_executed"] == skill_eval_runner.MAX_EVALS_PER_RUN
    assert exact_cap["fixture_count"] == skill_eval_runner.MAX_FIXTURES_PER_RUN

    exact_lens = skill_eval_runner.run_fixture_eval("skill_alpha", {
        "eval_ids": ["assert_json_ok"],
        "fixtures": [{
            "id": "max_chars",
            "input": "a" * skill_eval_runner.MAX_INPUT_CHARS,
            "output": "b" * skill_eval_runner.MAX_OUTPUT_CHARS,
        }],
    })
    assert exact_lens["overall_status"] == "failed"

    # Non-finite outer request values (NaN / +Inf / -Inf) -> SkillEvalRunError
    for bad_float in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(skill_eval_runner.SkillEvalRunError, match="valid finite JSON"):
            skill_eval_runner.run_fixture_eval("skill_alpha", {
                "eval_ids": ["ref_exact_ok"],
                "fixtures": [{"id": "c1", "output": bad_float}],
            })

    # Exact serialized-byte boundary: exactly MAX_PAYLOAD_BYTES passes, +1 byte is rejected
    base_fixtures = [{"id": f"b_{i:02d}", "output": "x" * 16000} for i in range(8)]
    probe_body = {"eval_ids": ["ref_exact_ok"], "fixtures": [*base_fixtures, {"id": "pad", "output": ""}]}
    overhead = len(json.dumps(probe_body, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    pad_len = skill_eval_runner.MAX_PAYLOAD_BYTES - overhead
    assert 0 <= pad_len <= skill_eval_runner.MAX_OUTPUT_CHARS
    exact_bytes_body = {"eval_ids": ["ref_exact_ok"], "fixtures": [*base_fixtures, {"id": "pad", "output": "p" * pad_len}]}
    assert len(json.dumps(exact_bytes_body, ensure_ascii=False, allow_nan=False).encode("utf-8")) == skill_eval_runner.MAX_PAYLOAD_BYTES
    exact_bytes_res = skill_eval_runner.run_fixture_eval("skill_alpha", exact_bytes_body)
    assert exact_bytes_res["fixture_count"] == 9

    over_bytes_body = {"eval_ids": ["ref_exact_ok"], "fixtures": [*base_fixtures, {"id": "pad", "output": "p" * (pad_len + 1)}]}
    assert len(json.dumps(over_bytes_body, ensure_ascii=False, allow_nan=False).encode("utf-8")) == skill_eval_runner.MAX_PAYLOAD_BYTES + 1
    with pytest.raises(skill_eval_runner.SkillEvalRunError, match=f"exceeds {skill_eval_runner.MAX_PAYLOAD_BYTES} bytes"):
        skill_eval_runner.run_fixture_eval("skill_alpha", over_bytes_body)

    # Cyclic and deeply nested JSON-like bodies -> SkillEvalRunError (normalized ValueError/RecursionError)
    cyclic: dict[str, object] = {"eval_ids": ["ref_exact_ok"], "fixtures": []}
    cyclic["fixtures"].append(cyclic)  # type: ignore[union-attr]
    with pytest.raises(skill_eval_runner.SkillEvalRunError, match="valid finite JSON"):
        skill_eval_runner.run_fixture_eval("skill_alpha", cyclic)

    deep_obj: object = "leaf"
    for _ in range(12000):
        deep_obj = [deep_obj]
    with pytest.raises(skill_eval_runner.SkillEvalRunError, match="valid finite JSON"):
        skill_eval_runner.run_fixture_eval("skill_alpha", {"eval_ids": ["ref_exact_ok"], "fixtures": deep_obj})

    # Deeply nested JSON inside fixture output -> graceful output_not_json failure (no RecursionError crash)
    # Linux CPython 3.12's C recursion limit (~10,000) exceeds default MAX_OUTPUT_CHARS/2, so widen the cap locally.
    deep_json = "[" * 12000 + "]" * 12000
    with monkeypatch.context() as mp:
        mp.setattr(skill_eval_runner, "MAX_OUTPUT_CHARS", 30_000)
        deep_res = skill_eval_runner.run_fixture_eval("skill_alpha", {
            "eval_ids": ["assert_json_ok"],
            "fixtures": [{"id": "deep", "output": deep_json}],
        })
    assert deep_res["overall_status"] == "failed"
    assert deep_res["results"][0]["cases"][0]["checks"][1]["reason"] == "output_not_json"

    # All-skipped run (model-level) -> incomplete_requires_model with 0 executed, 0 passed
    all_skipped = skill_eval_runner.run_fixture_eval("skill_alpha", {
        "eval_ids": ["ref_semantic_judge", "rubric_quality"],
        "fixtures": [{"id": "c1", "output": "READY"}],
    })
    assert all_skipped["overall_status"] == "incomplete_requires_model"
    assert all_skipped["evals_executed"] == 0 and all_skipped["evals_skipped_requires_model"] == 2
    assert all(r["passed_cases"] == 0 and r["executed"] is False for r in all_skipped["results"])

    # Repeat-result equivalence: identical runs yield distinct run_ids and identical judgments/results
    body = {"eval_ids": ["ref_exact_ok"], "fixtures": [{"id": "rep", "output": "READY"}]}
    rep1 = skill_eval_runner.run_fixture_eval("skill_alpha", body)
    rep2 = skill_eval_runner.run_fixture_eval("skill_alpha", body)
    assert rep1["run_id"] != rep2["run_id"]
    assert rep1["overall_status"] == rep2["overall_status"] == "passed"
    assert rep1["results"] == rep2["results"]

    # Redaction + truncation + no raw input/expected persistence
    expected_sentinel = "EXPECTED_SENTINEL_NEVER_PERSIST"
    eval_store.save({
        "schema_version": 1,
        "id": "expected_sentinel_eval",
        "display_name": "Sentinel Check",
        "description": "Checks output equals sentinel",
        "kind": "assertion",
        "applies_to": "node_output",
        "version": 0,
        "checks": [{"op": "contains", "target": "output", "expected": expected_sentinel}],
    }, create=True)
    synth_key = "sk-synthetic_fixture_token_1234567890"
    synth_bearer = "Bearer synthetic_bearer_value_123456"
    raw_secret_input = "INPUT_SHOULD_NOT_BE_STORED"
    redacted_run = skill_eval_runner.run_fixture_eval("skill_alpha", {
        "eval_ids": ["expected_sentinel_eval"],
        "fixtures": [{
            "id": "redact_case",
            "input": raw_secret_input,
            "output": f"token={synth_key} auth={synth_bearer} " + ("Z" * 400),
        }],
    })
    excerpt = redacted_run["results"][0]["cases"][0]["output_excerpt"]
    assert synth_key not in excerpt and "synthetic_bearer_value_123456" not in excerpt
    assert "[REDACTED]" in excerpt
    assert excerpt.endswith("...") and len(excerpt) <= skill_eval_runner.EXCERPT_CHARS + 3
    artifact_text = (isolated_root / "config" / "skill_eval_runs" / f"{redacted_run['run_id']}.json").read_text(encoding="utf-8")
    assert synth_key not in artifact_text and "synthetic_bearer_value_123456" not in artifact_text
    assert raw_secret_input not in artifact_text
    assert expected_sentinel not in artifact_text

    # Collision / non-overwrite under contention: colliding run_id fails closed and preserves existing artifact
    monkeypatch.setattr(skill_eval_runner, "_new_run_id", lambda: rep1["run_id"])
    with pytest.raises(skill_eval_runner.SkillEvalRunError, match="duplicate"):
        skill_eval_runner.run_fixture_eval("skill_alpha", {
            "eval_ids": ["ref_exact_ok"],
            "fixtures": [{"id": "overwrite_attempt", "output": "WRONG"}],
        })
    preserved = skill_eval_runner.get_run("skill_alpha", rep1["run_id"])
    assert preserved is not None and preserved["overall_status"] == "passed"

    # Skill-scoped historical lookup: alpha's runs never leak into beta's list or get_run
    assert skill_eval_runner.get_run("skill_beta", rep1["run_id"]) is None
    assert skill_eval_runner.list_runs("skill_beta")["runs"] == []


def test_json_field_equal_rejects_non_finite_and_duplicate_keys_while_text_stays_literal(isolated_root):
    _register_skill()
    eval_store.save({
        "schema_version": 1,
        "id": "assert_count_one",
        "display_name": "Count Equals One",
        "description": "Checks finite JSON count == 1",
        "kind": "assertion",
        "applies_to": "node_output",
        "version": 0,
        "checks": [{"op": "json_field_equal", "target": "count", "expected": 1}],
    }, create=True)
    eval_store.save({
        "schema_version": 1,
        "id": "assert_text_literal_nan",
        "display_name": "Literal Text NaN",
        "description": "Text assertions remain literal",
        "kind": "assertion",
        "applies_to": "node_output",
        "version": 0,
        "checks": [
            {"op": "contains", "target": "output", "expected": "NaN"},
            {"op": "equals", "target": "output", "expected": "NaN Infinity 1e999"},
        ],
    }, create=True)
    eval_store.save({
        "schema_version": 1,
        "id": "ref_exact_literal_nan",
        "display_name": "Exact Ref NaN",
        "description": "Exact reference remains literal",
        "kind": "reference",
        "applies_to": "node_output",
        "version": 0,
        "reference": {"text": "NaN Infinity 1e999", "method": "exact"},
    }, create=True)

    # Valid finite JSON passes
    ok = skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["assert_count_one"],
        "fixtures": [{"id": "valid", "output": '{"count":1,"measurement":2.5}'}],
    })
    assert ok["overall_status"] == "passed"

    # Non-finite constants, overflowed numeric literals, and duplicate keys (inside or outside target) MUST FAIL
    invalid_outputs = [
        ("nan_sibling", '{"count":1,"measurement":NaN}'),
        ("pos_inf_sibling", '{"count":1,"measurement":Infinity}'),
        ("neg_inf_sibling", '{"count":1,"measurement":-Infinity}'),
        ("overflow_pos", '{"count":1,"measurement":1e999}'),
        ("overflow_neg", '{"count":1,"measurement":-1e999}'),
        ("dup_target", '{"count":0,"count":1}'),
        ("dup_nested", '{"count":1,"meta":{"a":1,"a":2}}'),
    ]
    bad = skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["assert_count_one"],
        "fixtures": [{"id": fid, "output": out} for fid, out in invalid_outputs],
    })
    assert bad["overall_status"] == "failed"
    assert bad["results"][0]["passed_cases"] == 0
    assert bad["results"][0]["failed_cases"] == len(invalid_outputs)
    for case in bad["results"][0]["cases"]:
        assert case["passed"] is False
        assert case["checks"][0]["reason"] == "output_not_json"

    # Ordinary text and exact-reference scoring stay literal
    literal = skill_eval_runner.run_fixture_eval("json_report_skill", {
        "eval_ids": ["assert_text_literal_nan", "ref_exact_literal_nan"],
        "fixtures": [{"id": "lit", "output": "NaN Infinity 1e999"}],
    })
    assert literal["overall_status"] == "passed"


def test_concurrent_two_thread_collision_preserves_winner_and_rejects_loser(isolated_root, monkeypatch):
    import threading

    _register_skill("concurrent_skill")
    _register_evals()
    forced_run_id = "ser_" + "a" * 32
    barrier = threading.Barrier(2)

    def colliding_run_id():
        barrier.wait(timeout=5)
        return forced_run_id

    monkeypatch.setattr(skill_eval_runner, "_new_run_id", colliding_run_id)
    successes: list[dict[str, object]] = []
    errors: list[Exception] = []
    lock = threading.Lock()

    def worker(output: str):
        try:
            rec = skill_eval_runner.run_fixture_eval("concurrent_skill", {
                "eval_ids": ["ref_exact_ok"],
                "fixtures": [{"id": "c1", "output": output}],
            })
            with lock:
                successes.append(rec)
        except Exception as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    t1 = threading.Thread(target=worker, args=("READY",))
    t2 = threading.Thread(target=worker, args=("WRONG",))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert not t1.is_alive() and not t2.is_alive()

    assert len(successes) == 1
    assert len(errors) == 1
    assert isinstance(errors[0], skill_eval_runner.SkillEvalRunError)
    assert "duplicate" in str(errors[0]).lower()
    winner = successes[0]
    readback = skill_eval_runner.get_run("concurrent_skill", str(winner["run_id"]))
    assert readback == winner
    listed = skill_eval_runner.list_runs("concurrent_skill")
    assert [row["run_id"] for row in listed["runs"]] == [winner["run_id"]]
