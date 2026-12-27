"""결정론적 픽스처 기반 Skill Eval Runner MVP (실제 부수효과 없음 · 모델 호출 없음 · DB 마이그레이션 없음).

- **실행 모드 고정**: `execution_mode = "fixture_only"`, `real_model = False`. 외부 프로세스 · 네트워크 ·
  모델 호출을 일절 수행하지 않으며, 종량 비용 문을 우회하지 않는다. 어떤 훅에서도 자동 실행되지 않는다.
- **닫힌 픽스처 스키마**: `eval_ids`(1..16)와 `fixtures`(1..32, 각 항목 `{id, input?, output}`)만 허용하며
  전체 페이로드는 128 KB, 개별 출력은 16 KB 로 제한한다.
- **명확한 상태 구분**:
  - `skill_validated`: `skill_store.load()` 로 실제 적재한 스킬이 비초안(`draft == False`, `reasons == ()`)이고 비어 있지 않은 `Checks` 절(`parts["checks"]`)을 가지는가(파일명·frontmatter 불일치 포함 감지).
  - `evals_defined`: 평가 대상에 포함된 등록 Eval 수.
  - `evals_executed`: 결정론적 채점이 실제로 실행된 Eval 수(`assertion` 및 문자 그대로 비교하는 `reference(exact)`).
  - `evals_skipped_requires_model`: 모델/심사자 없이 채점할 수 없어 건너뛴 Eval 수(`rubric`, `reference(semantic)`, 에이전트가 답해야 하는 `tasks` — 절대 통과로 위장하지 않음).
- **CLI 종료 코드 규약(`CLI_EXIT_CODES`)**: `0` = `passed`(전량 결정론적 통과), `1` = `failed`, `2` = 입력·파일·검증·대상 누락 오류, `3` = `incomplete_requires_model`(실패는 없으나 모델 심사가 필요한 Eval 이 건너뛰어짐).
- **비덮어쓰기 파일 아티팩트**: 매 실행은 고유한 `config/skill_eval_runs/ser_<32hex>.json` 에 기록되어 이전 실행을
  덮어쓰지 않으며, 저장되는 출력 발췌는 `redact_secrets` 후 240자로 잘라 크기를 제한한다.
"""
from __future__ import annotations

import json
import math
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend import atomic_io, eval_store, filelock, safepath, skill_store, storage
from backend.usage_limit import redact_secrets

RUN_ID_RE = re.compile(r"^ser_[0-9a-f]{32}$")
FIXTURE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
MAX_EVALS_PER_RUN = 16
MAX_FIXTURES_PER_RUN = 32
MAX_PAYLOAD_BYTES = 128 * 1024
MAX_OUTPUT_CHARS = 16 * 1024
MAX_INPUT_CHARS = 4 * 1024
EXCERPT_CHARS = 240
LIST_MAX = 200
CLI_EXIT_CODES: dict[str, int] = {
    "passed": 0,
    "failed": 1,
    "incomplete_requires_model": 3,
}

_TOP_KEYS = frozenset({"eval_ids", "fixtures"})
_FIXTURE_KEYS = frozenset({"id", "input", "output"})


class SkillEvalRunError(ValueError):
    status = 400


class SkillEvalRunMissing(SkillEvalRunError):
    status = 404


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_run_id() -> str:
    return f"ser_{uuid.uuid4().hex}"


def _dir() -> Path:
    return storage.root() / "config" / "skill_eval_runs"


def _lock_path() -> Path:
    folder = _dir()
    folder.mkdir(parents=True, exist_ok=True)
    return folder / ".lock"


def _run_path(run_id: Any) -> Path:
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise SkillEvalRunError("Invalid skill eval run id")
    path = safepath.child(_dir(), f"{run_id}.json")
    if path is None or path.is_symlink():
        raise SkillEvalRunError("Invalid skill eval run path")
    return path


def _excerpt(text: str) -> str:
    cleaned = redact_secrets(text)
    if len(cleaned) <= EXCERPT_CHARS:
        return cleaned
    return cleaned[:EXCERPT_CHARS] + "..."


def _validate_request(body: Any) -> tuple[list[str], list[dict[str, str]]]:
    if not isinstance(body, dict):
        raise SkillEvalRunError("Eval run body must be a JSON object")
    extra = set(body) - _TOP_KEYS
    if extra:
        raise SkillEvalRunError(f"Unsupported fields: {', '.join(sorted(extra))}")
    try:
        raw_bytes = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise SkillEvalRunError("Eval run body must be valid finite JSON") from None
    if len(raw_bytes) > MAX_PAYLOAD_BYTES:
        raise SkillEvalRunError(f"Eval run payload exceeds {MAX_PAYLOAD_BYTES} bytes")

    raw_eval_ids = body.get("eval_ids")
    if not isinstance(raw_eval_ids, list) or not raw_eval_ids or len(raw_eval_ids) > MAX_EVALS_PER_RUN:
        raise SkillEvalRunError(f"eval_ids must be a list of 1 to {MAX_EVALS_PER_RUN} eval ids")
    eval_ids: list[str] = []
    seen_evals: set[str] = set()
    for eid in raw_eval_ids:
        if not isinstance(eid, str) or not eid.strip():
            raise SkillEvalRunError("Each eval_id must be a nonempty string")
        eid = eid.strip()
        if eid in seen_evals:
            raise SkillEvalRunError(f"Duplicate eval_id '{eid}'")
        seen_evals.add(eid)
        eval_ids.append(eid)

    raw_fixtures = body.get("fixtures")
    if not isinstance(raw_fixtures, list) or not raw_fixtures or len(raw_fixtures) > MAX_FIXTURES_PER_RUN:
        raise SkillEvalRunError(f"fixtures must be a list of 1 to {MAX_FIXTURES_PER_RUN} cases")
    fixtures: list[dict[str, str]] = []
    seen_fixtures: set[str] = set()
    for idx, item in enumerate(raw_fixtures):
        if not isinstance(item, dict):
            raise SkillEvalRunError(f"fixtures[{idx}] must be an object")
        f_extra = set(item) - _FIXTURE_KEYS
        if f_extra:
            raise SkillEvalRunError(f"fixtures[{idx}] has unsupported fields: {', '.join(sorted(f_extra))}")
        fid = item.get("id")
        if not isinstance(fid, str) or not FIXTURE_ID_RE.fullmatch(fid):
            raise SkillEvalRunError(f"fixtures[{idx}].id must match {FIXTURE_ID_RE.pattern}")
        if fid in seen_fixtures:
            raise SkillEvalRunError(f"Duplicate fixture id '{fid}'")
        seen_fixtures.add(fid)
        out_val = item.get("output")
        if not isinstance(out_val, str) or len(out_val) > MAX_OUTPUT_CHARS:
            raise SkillEvalRunError(f"fixtures[{idx}].output must be text of at most {MAX_OUTPUT_CHARS} chars")
        in_val = item.get("input", "")
        if in_val is None:
            in_val = ""
        if not isinstance(in_val, str) or len(in_val) > MAX_INPUT_CHARS:
            raise SkillEvalRunError(f"fixtures[{idx}].input must be text of at most {MAX_INPUT_CHARS} chars")
        fixtures.append({"id": fid, "input": in_val, "output": out_val})
    return eval_ids, fixtures


def _resolve_json_path(doc: Any, dotted_target: str) -> tuple[bool, Any]:
    cur = doc
    for segment in dotted_target.split("."):
        if not isinstance(cur, dict) or segment not in cur:
            return False, None
        cur = cur[segment]
    return True, cur


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON key: {key}")
        out[key] = value
    return out


def _reject_non_finite_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant: {token}")


def _parse_finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"Non-finite JSON number: {token}")
    return value


def parse_strict_json(text: str) -> Any:
    """유한 JSON 정책으로 파싱한다(비표준 상수 · 오버플로 부동소수 · 중복 키 전부 거절)."""
    return json.loads(
        text,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=_reject_non_finite_constant,
        parse_float=_parse_finite_float,
    )


def _strict_equal(actual: Any, expected: Any) -> bool:
    """재귀적 JSON 타입 보존 동등 비교(중첩 객체·배열 내부의 bool 과 int/float 구분 포함)."""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(
            _strict_equal(a, b) for a, b in zip(actual, expected)
        )
    if isinstance(actual, dict) and isinstance(expected, dict):
        if actual.keys() != expected.keys():
            return False
        return all(_strict_equal(actual[k], expected[k]) for k in actual)
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        return actual == expected
    return type(actual) is type(expected) and actual == expected


def _eval_assertion_check(check: dict[str, Any], output: str) -> dict[str, Any]:
    op = check["op"]
    target = check["target"]
    expected = check["expected"]
    if op == "contains":
        passed = isinstance(expected, str) and expected in output
        return {
            "op": op,
            "target": target,
            "passed": passed,
            "reason": "matched" if passed else "substring_not_found",
        }
    if op == "equals":
        passed = isinstance(expected, str) and output == expected
        return {
            "op": op,
            "target": target,
            "passed": passed,
            "reason": "matched" if passed else "output_mismatch",
        }
    if op == "json_field_equal":
        try:
            parsed = parse_strict_json(output)
        except (ValueError, RecursionError):
            return {"op": op, "target": target, "passed": False, "reason": "output_not_json"}
        found, actual = _resolve_json_path(parsed, target)
        if not found:
            return {"op": op, "target": target, "passed": False, "reason": "field_missing"}
        try:
            passed = _strict_equal(actual, expected)
        except RecursionError:
            passed = False
        return {
            "op": op,
            "target": target,
            "passed": passed,
            "reason": "matched" if passed else "field_mismatch",
        }
    return {"op": str(op), "target": str(target), "passed": False, "reason": "unsupported_op"}


def _evaluate_one_eval(ev: dict[str, Any], fixtures: list[dict[str, str]]) -> dict[str, Any]:
    kind = ev["kind"]
    base = {
        "eval_id": ev["id"],
        "eval_version": int(ev["version"]),
        "kind": kind,
        "execution_mode": "fixture_only",
        "real_model": False,
    }
    if kind == "rubric":
        return {
            **base,
            "status": "skipped_requires_model",
            "executed": False,
            "passed_cases": 0,
            "failed_cases": 0,
            "cases": [],
            "note": "Rubric evals require a model or human judge and are not scored in fixture_only mode.",
        }
    if kind == "tasks":                         # 적어 둔 출력이 아니라 에이전트에게 문제를 준다(D806)
        return {
            **base,
            "status": "skipped_requires_model",
            "executed": False,
            "passed_cases": 0,
            "failed_cases": 0,
            "cases": [],
            "note": "An agent has to answer these tasks. Test one with this eval in Evals or with `nabla evals run`.",
        }
    if kind == "reference":
        ref = ev.get("reference") or {}
        method = ref.get("method")
        if method != "exact":
            return {
                **base,
                "status": "skipped_requires_model",
                "executed": False,
                "passed_cases": 0,
                "failed_cases": 0,
                "cases": [],
                "note": "Semantic reference evals require a model judge and are not scored in fixture_only mode.",
            }
        raw_expected = ref.get("text")
        expected_text = raw_expected if isinstance(raw_expected, str) else ""
        cases = []
        passed_cases = 0
        for fx in fixtures:
            ok = fx["output"] == expected_text
            if ok:
                passed_cases += 1
            cases.append({
                "fixture_id": fx["id"],
                "passed": ok,
                "checks": [{"op": "reference_exact", "target": "output", "passed": ok,
                            "reason": "matched" if ok else "exact_reference_mismatch"}],
                "output_excerpt": _excerpt(fx["output"]),
            })
        failed_cases = len(fixtures) - passed_cases
        return {
            **base,
            "status": "passed" if failed_cases == 0 else "failed",
            "executed": True,
            "passed_cases": passed_cases,
            "failed_cases": failed_cases,
            "cases": cases,
        }
    # kind == "assertion"
    checks = list(ev.get("checks") or [])
    cases = []
    passed_cases = 0
    for fx in fixtures:
        check_results = [_eval_assertion_check(chk, fx["output"]) for chk in checks]
        ok = bool(check_results) and all(c["passed"] for c in check_results)
        if ok:
            passed_cases += 1
        cases.append({
            "fixture_id": fx["id"],
            "passed": ok,
            "checks": check_results,
            "output_excerpt": _excerpt(fx["output"]),
        })
    failed_cases = len(fixtures) - passed_cases
    return {
        **base,
        "status": "passed" if failed_cases == 0 else "failed",
        "executed": True,
        "passed_cases": passed_cases,
        "failed_cases": failed_cases,
        "cases": cases,
    }


def run_fixture_eval(skill_name: str, body: Any) -> dict[str, Any]:
    """등록된 스킬과 Eval 정의들을 결정론적 픽스처로 실행하고 덮어쓰지 않는 결과 아티팩트를 남긴다."""
    try:
        skill = skill_store.load(skill_name)
    except skill_store.SkillError as exc:
        raise SkillEvalRunError(str(exc)) from exc
    if skill is None:
        raise SkillEvalRunMissing(f"Skill '{skill_name}' not found")

    eval_ids, fixtures = _validate_request(body)
    loaded_evals: list[dict[str, Any]] = []
    for eid in eval_ids:
        try:
            ev = eval_store.load(eid)
        except eval_store.EvalError as exc:
            raise SkillEvalRunError(str(exc)) from exc
        if ev is None:
            raise SkillEvalRunMissing(f"Eval '{eid}' not found")
        if eval_store.reasons(ev):
            raise SkillEvalRunError(f"Eval '{eid}' is incomplete: {'; '.join(eval_store.reasons(ev))}")
        loaded_evals.append(ev)

    checks_section = str(skill.parts.get("checks") or "").strip()
    skill_validated = (skill.draft is False) and (not skill.reasons) and bool(checks_section)

    eval_results = [_evaluate_one_eval(ev, fixtures) for ev in loaded_evals]
    executed = sum(1 for r in eval_results if r["executed"])
    skipped_model = sum(1 for r in eval_results if r["status"] == "skipped_requires_model")
    failed = sum(1 for r in eval_results if r["status"] == "failed")
    if failed > 0:
        overall = "failed"
    elif executed > 0 and skipped_model == 0:
        overall = "passed"
    else:
        overall = "incomplete_requires_model"

    run_id = _new_run_id()
    record: dict[str, Any] = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": _now(),
        "execution_mode": "fixture_only",
        "real_model": False,
        "skill": {
            "name": skill.name,
            "file": skill.file,
            "version": skill_store.text_version(skill.text),
            "validated": skill_validated,
        },
        "skill_validated": skill_validated,
        "evals_defined": len(loaded_evals),
        "evals_executed": executed,
        "evals_skipped_requires_model": skipped_model,
        "fixture_count": len(fixtures),
        "overall_status": overall,
        "results": eval_results,
    }

    with filelock.exclusive(_lock_path()):
        path = _run_path(run_id)
        if path.exists():
            raise SkillEvalRunError("Generated duplicate skill eval run id")
        atomic_io.write_json(path, record)

    return record


def get_run(skill_name: str, run_id: str) -> Optional[dict[str, Any]]:
    try:
        canonical_skill = skill_store.stem(skill_name)
    except skill_store.SkillError as exc:
        raise SkillEvalRunError(str(exc)) from exc
    path = _run_path(run_id)
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or (doc.get("skill") or {}).get("name") != canonical_skill:
        return None
    return doc


def list_runs(skill_name: str, *, limit: int = 50) -> dict[str, Any]:
    try:
        canonical_skill = skill_store.stem(skill_name)
    except skill_store.SkillError as exc:
        raise SkillEvalRunError(str(exc)) from exc
    capped = max(1, min(int(limit), LIST_MAX))
    folder = _dir()
    if not folder.is_dir():
        return {"skill": canonical_skill, "runs": []}
    rows: list[dict[str, Any]] = []
    for path in sorted(folder.glob("ser_*.json")):
        if path.is_symlink() or not RUN_ID_RE.fullmatch(path.stem):
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict) or (doc.get("skill") or {}).get("name") != canonical_skill:
            continue
        rows.append({
            "run_id": doc.get("run_id"),
            "created_at": doc.get("created_at"),
            "execution_mode": doc.get("execution_mode"),
            "real_model": doc.get("real_model"),
            "skill_validated": doc.get("skill_validated"),
            "evals_defined": doc.get("evals_defined"),
            "evals_executed": doc.get("evals_executed"),
            "evals_skipped_requires_model": doc.get("evals_skipped_requires_model"),
            "fixture_count": doc.get("fixture_count"),
            "overall_status": doc.get("overall_status"),
        })
    rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"skill": canonical_skill, "runs": rows[:capped]}
