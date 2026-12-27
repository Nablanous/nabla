"""Phase 2 검증: graph_runner 를 mock 어댑터로 결정론적으로 실행.

팀은 `tests/_teams.py` 의 인라인 빌더가 짓는다(출하 프리셋은 없어졌다). 빌더의 노드는 전부 인라인 `model` 을 들고 있어
`agent_ref` 해소(D95)가 필요 없다 — 러너를 직접 만들어도 model 없는 노드가 실행기까지 가지 않는다.
"""
from __future__ import annotations

import asyncio
import json

from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import TeamRunner

from _paths import REPO_ROOT
from _models import load_models
from _teams import best_of_n, debate, hierarchy, pipeline, solo, unbounded_pipeline


ROOT = REPO_ROOT
REGISTRY = ROOT / "registry"
MODELS = load_models(REGISTRY)


def _run(struct, tmp_path, query="9.8 m/s^2 에서 2초 낙하 거리는?", **mock_kwargs):
    def factory(entry):
        return MockAdapter(entry, **mock_kwargs)

    runner = TeamRunner(
        struct, query,
        registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=factory, models=MODELS, timeout_grace=0.0,
    )
    return asyncio.run(runner.run())


def _nodes_run(run: dict) -> list[str]:
    return [f"{e['node']}#it{e['iteration']}" for e in run["node_executions"]]


# ── solo ────────────────────────────────────────────────────────────
def test_solo(tmp_path):
    run = _run(solo(), tmp_path)
    assert run["status"] == "completed"
    assert run["totals"]["calls"] == 1
    assert run["final_output"].strip()
    assert run["final_output_node"] == "solver"
    # run.json 파일이 디스크에 기록됨 — 날짜 폴더 이름에 기대지 않고 찾는다(예전엔 `or True` 로 공허했다)
    saved = list(tmp_path.glob(f"*/run_{run['run_id']}/run.json"))
    assert len(saved) == 1, list(tmp_path.rglob("run.json"))
    on_disk = json.loads(saved[0].read_text(encoding="utf-8"))
    assert on_disk["run_id"] == run["run_id"] and on_disk["status"] == "completed"


# ── pipeline (검증 루프 1회) ─────────────────────────────────────────
def test_pipeline_loop_runs_once(tmp_path):
    run = _run(pipeline(max_it=3), tmp_path)
    assert run["status"] == "completed"
    # verifier 1회차 fail → worker 재실행 → verifier pass
    assert run["loop_counts"].get("verifier->worker") == 1
    labels = _nodes_run(run)
    assert "worker#it1" in labels and "worker#it2" in labels
    assert "verifier#it1" in labels and "verifier#it2" in labels
    # 최종 = worker **2회차**의 final_answer(display_field) — 예전 단언은 "비어 있지 않음" 이라 반려된 1회차 답이나
    # JSON 덤프가 최종으로 나가도 통과했다
    assert run["final_output_node"] == "worker"
    worker = [e for e in run["node_executions"] if e["node"] == "worker"]
    last = worker[-1]
    assert last["iteration"] == 2 and last["output_parsed"]["final_answer"]
    assert run["final_output"] == last["output_parsed"]["final_answer"]
    verdicts = [e["output_parsed"]["verdict"] for e in run["node_executions"] if e["node"] == "verifier"]
    assert verdicts == ["fail", "pass"]
    assert run["totals"]["calls"] == 5


def test_pipeline_budget_abort(tmp_path):
    s = pipeline(max_it=3)
    s["policy"]["max_total_calls"] = 2
    run = _run(s, tmp_path)
    assert run["status"] == "aborted_budget"
    assert run["totals"]["calls"] <= 3


def test_loop_condition_unbounded_until_pass(tmp_path):
    # D15: max_iterations 없는 조건 루프 = 통과할 때까지 반복(5회 fail 후 pass)
    s = unbounded_pipeline()
    fail = json.dumps({"verdict": "fail", "failed_items": ["x"], "feedback": "다시"}, ensure_ascii=False)
    ok = json.dumps({"verdict": "pass", "failed_items": [], "feedback": "통과"}, ensure_ascii=False)
    run = _run(s, tmp_path, scripted={"verifier": [fail] * 5 + [ok]})
    assert run["status"] == "completed"
    assert run["loop_counts"]["verifier->worker"] == 5
    # 상한 없음: thinker+worker+verifier(3) + 5회 재시도 * (worker+verifier)
    assert run["totals"]["calls"] == 3 + 5 * 2


def test_loop_without_condition_or_max_runs_once(tmp_path):
    # validator 가 거부하는 형태지만 runner 는 방어적으로 1회만 돈다(무한 방지)
    struct = {
        "meta": {"id": "t", "name": "t", "status": "draft"},
        "graph": {
            "nodes": [
                {"id": "a", "model": {"tier": "frontier"}, "role_prompt": "a"},
                {"id": "b", "model": {"tier": "frontier"}, "role_prompt": "b"},
            ],
            "edges": [
                {"from": "a", "to": "b", "transfer": {"mode": "relay"}},
                {"from": "b", "to": "a", "transfer": {"mode": "relay"}},
            ],
            "final_output": "b",
        },
        "policy": {},
    }
    run = _run(struct, tmp_path)
    assert run["status"] == "completed"
    assert run["loop_counts"].get("b->a") == 1


def test_stop_request_mid_loop(tmp_path):
    # 항상 fail 인 verifier → 무제한 루프 → request_stop 으로 'stopped' 종료
    s = unbounded_pipeline()
    fail = json.dumps({"verdict": "fail", "failed_items": ["x"], "feedback": "다시"}, ensure_ascii=False)
    holder: dict = {}

    def cb(event_type, data):
        if event_type == "node_end" and data.get("calls", 0) >= 6:
            holder["runner"].request_stop()

    runner = TeamRunner(
        s, "q", registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=lambda e: MockAdapter(e, scripted={"verifier": [fail]}),
        models=MODELS, timeout_grace=0.0, event_cb=cb,
    )
    holder["runner"] = runner
    run = asyncio.run(runner.run())
    assert run["status"] == "stopped"
    assert run["totals"]["calls"] <= 8  # 중지 요청 직후 다음 호출 전에 멈춤


def test_stop_at_checker_records_stopped(tmp_path):
    # 리뷰 확정 버그 회귀: 루프 바디 마지막 노드(checker=verifier) 직후 중지가
    # while 조건에서 조용히 탈출해 'completed' 로 오기록되던 문제
    s = pipeline(max_it=3)
    fail = json.dumps({"verdict": "fail", "failed_items": ["x"], "feedback": "다시"}, ensure_ascii=False)
    holder: dict = {}

    def cb(event_type, data):
        if event_type == "node_end" and data.get("node") == "verifier" and data.get("calls", 0) >= 5:
            holder["runner"].request_stop()

    runner = TeamRunner(
        s, "q", registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=lambda e: MockAdapter(e, scripted={"verifier": [fail]}),
        models=MODELS, timeout_grace=0.0, event_cb=cb,
    )
    holder["runner"] = runner
    run = asyncio.run(runner.run())
    # 아직 미해결(fail)인 채 멈췄으므로 completed 가 아니라 stopped 여야 함
    assert run["status"] == "stopped"


def test_stop_preserves_inflight_sibling_records(tmp_path):
    # 리뷰 확정 버그 회귀: 병렬 그룹에서 중지 시 bare gather 가 인플라이트 형제를
    # 고아로 남겨 실행 기록이 run.json 에서 유실되던 문제
    s = debate()
    s["policy"]["max_parallel"] = 2
    s["policy"]["retry_per_node"] = 0  # 재시도가 stop 체크에 걸려 기록을 지우지 않게
    # a(1초)·b(2초) 둘 다 실제로 시간이 걸리게 해 'a 끝날 때 b 가 인플라이트' 상황을 강제
    for n in s["graph"]["nodes"]:
        if n["id"] == "debater_a":
            n["timeout_seconds"] = 1
        if n["id"] == "debater_b":
            n["timeout_seconds"] = 2

    holder: dict = {}

    def cb(event_type, data):
        if event_type == "node_end" and not holder.get("armed"):
            holder["armed"] = True
            holder["runner"].request_stop()

    runner = TeamRunner(
        s, "q", registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=lambda e: MockAdapter(e, hang_nodes={"debater_a", "debater_b"}),
        models=MODELS, timeout_grace=0.0, event_cb=cb,
    )
    holder["runner"] = runner
    run = asyncio.run(runner.run())
    assert run["status"] == "stopped"
    # 중지 시점에 진행 중이던 형제(debater_b)의 기록이 보존됨
    assert any(e["node"] == "debater_b" for e in run["node_executions"])


# ── debate (병렬 3인 × 2라운드 → 합류) ──────────────────────────────
def test_debate_rounds_and_join(tmp_path):
    run = _run(debate(), tmp_path)
    assert run["status"] == "completed"
    labels = _nodes_run(run)
    # 각 debater 가 라운드 1·2 실행
    for d in ("debater_a", "debater_b", "debater_c"):
        assert f"{d}#it1" in labels and f"{d}#it2" in labels
    # synthesizer 합류
    assert any(e["node"] == "synthesizer" for e in run["node_executions"])
    assert run["final_output_node"] == "synthesizer"
    assert run["totals"]["calls"] == 7  # 3*2 + 1
    # 구체 모델 지정: debater_c = claude-code + sonnet 서브모델
    assert run["model_resolution"]["debater_c"] == "claude-code:claude-sonnet-5"
    # submodel 미지정 = registry cli_model 로 실명화 — 실제 실행 모델과 라벨 일치. 이름은 카탈로그에서 읽는다
    # (리터럴로 박으면 벤더가 기본 모델을 바꿀 때마다 이 잠금이 같이 빨개진다)
    codex_default = next(m for m in MODELS if m["id"] == "codex")["cli_model"]
    assert run["model_resolution"]["debater_b"] == f"codex:{codex_default}"


# ── hierarchy (스포너 fan-out → 집계) ───────────────────────────────
def test_hierarchy_spawn_and_aggregate(tmp_path):
    run = _run(hierarchy(), tmp_path)
    assert run["status"] == "completed"
    labels = [e["node"] for e in run["node_executions"]]
    # 2개 subtask → worker 인스턴스 2개
    assert "worker#0" in labels and "worker#1" in labels
    # leader 2회(분해+통합)
    assert labels.count("leader") == 2
    assert run["loop_counts"].get("worker->leader") == 1
    assert run["final_output_node"] == "leader"
    assert run["final_output"].strip()
    assert run["totals"]["calls"] == 4  # leader + 2 workers + leader


# ── best_of_n (병렬 독립 → judge) ───────────────────────────────────
def test_best_of_n(tmp_path):
    run = _run(best_of_n(), tmp_path)
    assert run["status"] == "completed"
    for g in ("gen_a", "gen_b", "gen_c"):
        assert any(e["node"] == g for e in run["node_executions"])
    assert run["final_output_node"] == "judge"
    assert run["totals"]["calls"] == 4


# ── 실패/타임아웃 경로 ──────────────────────────────────────────────
def test_on_node_failure_abort(tmp_path):
    s = pipeline(max_it=3)  # on_node_failure = abort
    assert s["policy"]["on_node_failure"] == "abort"
    run = _run(s, tmp_path, fail_nodes={"thinker"})
    assert run["status"] == "failed"


def test_on_node_failure_skip(tmp_path):
    s = debate()  # on_node_failure = skip
    assert s["policy"]["on_node_failure"] == "skip"
    run = _run(s, tmp_path, fail_nodes={"debater_b"})
    # skip 이면 실행 계속 → 완료
    assert run["status"] == "completed"
    assert any(e["node"] == "debater_b" and e["status"] == "failed" for e in run["node_executions"])


def test_parse_error_on_structured(tmp_path):
    # 최소 구조: 단일 structured 노드가 JSON 아닌 출력 → parse_error → abort
    struct = {
        "meta": {"id": "t", "name": "t", "status": "draft"},
        "graph": {
            "nodes": [
                {
                    "id": "n",
                    "model": {"tier": "frontier"},
                    "role_prompt": "역할",
                    "output_contract": "structured_json",
                    "output_schema": {"x": "str"},
                }
            ],
            "edges": [],
            "final_output": "n",
        },
        "policy": {"max_total_calls": 5, "max_parallel": 1, "on_node_failure": "abort"},
    }
    run = _run(struct, tmp_path, scripted={"n": ["이건 JSON 이 아니다", "여전히 JSON 아님"]})
    assert run["status"] == "failed"
    assert run["node_executions"][-1]["status"] == "parse_error"


def test_timeout(tmp_path):
    s = solo()
    s["graph"]["nodes"][0]["timeout_seconds"] = 1
    run = _run(s, tmp_path, hang_nodes={"solver"})
    assert run["node_executions"][0]["status"] == "timeout"


def test_budget_race_with_async_cb(tmp_path):
    # 병렬 그룹 + 예산 1 + async event_cb(yield 발생) → 예산 원자 차감으로 1회만 허용
    s = debate()
    assert len(s["graph"]["parallel_groups"][0]["nodes"]) == 3   # 세 멤버가 한꺼번에 예산을 다툰다 — 이게 전제다
    s["policy"]["max_total_calls"] = 1
    s["policy"]["max_parallel"] = 3

    async def cb(event_type, data):
        await asyncio.sleep(0)  # node_start emit 에서 yield → race 유발 시도

    runner = TeamRunner(
        s, "q", registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=lambda e: MockAdapter(e), models=MODELS,
        timeout_grace=0.0, event_cb=cb,
    )
    run = asyncio.run(runner.run())
    assert run["status"] == "aborted_budget"
    assert run["totals"]["calls"] <= 1


def test_retry_does_not_exceed_budget(tmp_path):
    # 실패 노드 재시도가 예산을 넘지 않아야
    struct = {
        "meta": {"id": "t", "name": "t", "status": "draft"},
        "graph": {
            "nodes": [{"id": "n", "model": {"tier": "frontier"}, "role_prompt": "r", "output_contract": "prose"}],
            "edges": [], "final_output": "n",
        },
        "policy": {"max_total_calls": 1, "max_parallel": 1, "on_node_failure": "abort", "retry_per_node": 3},
    }
    run = _run(struct, tmp_path, fail_nodes={"n"})
    assert run["totals"]["calls"] <= 1
    assert run["status"] in ("aborted_budget", "failed")


# ── 진전 없는 반복 (2026-08-12) ──────────────────────────────────────
# 이 구조의 의도는 "해결될 때까지 돈다"(D15)라 **횟수 상한을 두지 않는다**. 대신 같은 자리를
# 다시 지나오면 끊는다 — 검증자가 이미 낙제시킨 텍스트를 다시 판정해도 결과가 같기 때문이다.
_FAIL_JSON = json.dumps(
    {"verdict": "fail", "failed_items": ["numerical_check"], "feedback": "다시 계산해라"},
    ensure_ascii=False,
)
_PASS_JSON = json.dumps(
    {"verdict": "pass", "failed_items": [], "feedback": "통과"}, ensure_ascii=False,
)


def _attempt(solution: str) -> str:
    """worker 의 output_schema(solution/final_answer)에 맞는 시도 하나.

    평문을 넣으면 parse_error 로 죽고 policy.on_node_failure='abort' 가 run 을 끝내서
    루프가 아예 안 돈다 — 정체 감지가 아니라 파서를 시험하게 된다."""
    return json.dumps({"solution": solution, "final_answer": "19.6 m"}, ensure_ascii=False)


def _loop_edge(struct: dict) -> dict:
    return next(e for e in struct["graph"]["edges"] if e.get("condition"))


def test_unbounded_loop_is_still_unbounded(tmp_path):
    """명시적 무제한 fixture(`unbounded_pipeline`)에는 횟수·호출 상한이 없다 — 위의 D15 테스트가 이 전제에 기댄다."""
    struct = unbounded_pipeline()
    assert _loop_edge(struct).get("max_iterations") is None
    assert (struct.get("policy") or {}).get("max_total_calls") is None


def test_a_capped_rework_loop_ends_unresolved_at_the_cap(tmp_path):
    """계속 개선되는 산출물도 되돌림 엣지의 수정 한도(max_iterations)에 닿으면 미해결로 남는다 — 정체가 아니라 상한이다."""
    struct = pipeline(max_it=3)
    limit = _loop_edge(struct)["max_iterations"]
    assert limit == 3
    run = _run(struct, tmp_path, scripted={"verifier": [_FAIL_JSON]})
    assert run["loop_counts"]["verifier->worker"] == limit
    assert run["outcome"]["unresolved"][0]["max_iterations"] == limit
    # mock worker 의 답은 회차마다 달라서(call#N) 정체 감지에 걸리지 않는다
    assert not run["outcome"]["unresolved"][0].get("stalled", False)


def test_loop_stops_when_output_repeats(tmp_path):
    """worker 가 검증 피드백을 받고도 같은 답을 다시 내면 그 자리에서 끊는다."""
    run = _run(unbounded_pipeline(), tmp_path,
               scripted={"worker": [_attempt("같은 풀이")], "verifier": [_FAIL_JSON]})

    # 무한히 안 돈다. 진입 전 산출물을 0회차로 넣어 두므로 첫 재시도에서 잡힌다.
    assert run["loop_counts"]["verifier->worker"] == 1
    u = run["outcome"]["unresolved"]
    assert len(u) == 1 and u[0]["stalled"] is True
    assert u[0]["edge"] == "verifier->worker"
    assert u[0]["max_iterations"] is None          # 상한으로 끊긴 게 아니다
    assert "no progress" in u[0]["gap"]
    # 낙제한 산출물이 성공처럼 납품되지 않게 미해결 표식이 outcome 까지 올라온다
    assert run["outcome"]["unresolved"]


def test_loop_keeps_going_while_output_changes(tmp_path):
    """새 시도를 계속 내놓는 동안에는 안 끊는다 — 이게 '상한이 아니다' 의 뜻이다."""
    attempts = [_attempt(f"시도 {i}") for i in range(1, 5)]
    verdicts = [_FAIL_JSON, _FAIL_JSON, _FAIL_JSON, _PASS_JSON]
    run = _run(unbounded_pipeline(), tmp_path,
               scripted={"worker": attempts, "verifier": verdicts})

    # worker 가 매번 다른 답을 내는 동안 3회 더 돌고, verifier 가 pass 를 내야 끝난다
    assert run["loop_counts"]["verifier->worker"] == 3
    assert not run["outcome"]["unresolved"]
    assert run["status"] == "completed"
