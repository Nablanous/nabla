"""Build 의 그래프 편집 규칙 — `frontend/src/lib/graphEdit.js` 의 최종 노드 보정(`autoFinalAfter` · `removeNodes`)과 엣지 지우기
(`deleteEdgeAt`)를 실제 모듈로 잰다(2026-10-11, 출하 프리셋을 지운 뒤 빈 캔버스에서 짓는 흐름의 검토 지적).

최종 노드는 팀의 답이다. 엣지 편집 하나 뒤의 자동 이동이 틀리면 run 은 성공으로 끝나는데 엉뚱한 노드의 출력을 돌려준다 — 검증기는
의도까지 고칠 수는 없다(최종이 판정자나 워커 템플릿이면 경고한다). 그래서 모양마다 기대하는 최종 노드를 여기서 고정한다:
사슬의 끝, 검증 루프의 작업 노드, 스폰의 리더, 지운 뒤에도 템플릿이 아닌 리더. 스폰 엣지를 지우면 그 집계 루프도 같이 걷혀야 한다 —
남으면 워커가 사용자 과제를 먼저 받는 진입 노드가 된다.

graphEdit.js 는 npm import 가 없는 순수 ESM 이라(상대 import 는 `./graph.js` 와 그 너머의 `./edgeRouting.js`) `node` 로 그대로 import 한다.
node 가 없으면 skip — CI 의 프런트 단계(`NABLA_REQUIRE_FRONTEND_TOOLS=1`)에서는 실패다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

GRAPH_EDIT_JS = REPO_ROOT / "frontend" / "src" / "lib" / "graphEdit.js"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, casesPath] = process.argv.slice(2)
const { autoFinalAfter, finalNeedsPick, removeNodes, deleteEdgeAt } = await import(pathToFileURL(modPath).href)
const cases = JSON.parse(readFileSync(casesPath, 'utf8'))
const out = cases.map((c) => {
  try {
    if (c.op === 'auto') return { got: autoFinalAfter(c.before, c.after) }
    if (c.op === 'needsPick') return { got: finalNeedsPick(c.before, c.after) }
    if (c.op === 'remove') { removeNodes(c.graph, c.ids); return { got: c.graph.final_output } }
    if (c.op === 'removeState') {
      removeNodes(c.graph, c.ids)
      return { got: { final: c.graph.final_output, templates: c.graph.nodes.filter((n) => n.is_template).map((n) => n.id) } }
    }
    if (c.op === 'deleteEdge') {
      deleteEdgeAt(c.graph, c.index)
      return { got: { edges: c.graph.edges.map((e) => `${e.from}>${e.to}`),
                      templates: c.graph.nodes.filter((n) => n.is_template).map((n) => n.id) } }
    }
    return { error: `unknown op ${c.op}` }
  } catch (e) { return { error: String(e && e.message || e) } }
})
process.stdout.write(JSON.stringify(out))
"""


def _e(src: str, dst: str, **extra) -> dict:
    return {"from": src, "to": dst, "transfer": {"mode": "relay", "payload": "full"}, **extra}


SPAWN = {"from_field": "subtasks", "max_instances": 3}
VERDICT = {"condition": "output.verdict != 'pass'", "max_iterations": 2}
# 판정만 내는 노드 — Build 의 Reviewer 프리셋(frontend/src/lib/roles.js)과 같은 칸. 답 칸(display_field · final_answer · answer · solution)이 없다.
CHECK = {"output_contract": "structured_json", "output_schema": {"verdict": "pass|fail", "issues": "list"}}


def _reviewer_writes(field: str) -> dict:
    """판정과 함께 실행기의 기본 답 칸(`field`)을 내는 검토자 — display_field 는 비었다(실행기가 그 칸을 답으로 읽는다)."""
    return {"nodes": [{"id": "planner"},
                      {"id": "reviewer", "output_contract": "structured_json",
                       "output_schema": {"verdict": "approve|replan", field: "str"}}],
            "edges": [_e("planner", "reviewer")], "final_output": "reviewer"}


def _prebuilt_cases() -> list[tuple[str, dict, object]]:
    """루프·스폰을 먼저 지은 뒤 현재 최종에서 잇는 순서도 같은 답을 골라야 한다."""
    shapes = [
        ("verdict loop", [{"id": "writer"}, {"id": "reviewer", **CHECK}],
         [_e("writer", "reviewer"), _e("reviewer", "writer", **VERDICT)], "writer", "writer"),
        *[(f"spawn with merge={merge}", [{"id": "leader"}, {"id": "worker", "is_template": True}],
           [_e("leader", "worker", spawn=SPAWN), *([_e("worker", "leader", max_iterations=1)] if merge else [])],
           "leader", "leader") for merge in (False, True)],
        ("supervisor", [{"id": "sup", "dispatch": True}, {"id": "worker"}],
         [_e("sup", "worker"), _e("worker", "sup", max_iterations=3)], "sup", "sup"),
        ("text loop", [{"id": "a"}, {"id": "b"}],
         [_e("a", "b"), _e("b", "a", condition="text not contains 'DONE'", max_iterations=3)], "a", None),
        ("unconditional loop", [{"id": "a"}, {"id": "b"}],
         [_e("a", "b"), _e("b", "a", max_iterations=3)], "a", None),
    ]
    cases = []
    for name, nodes, edges, entry, answer in shapes:
        before = {"nodes": [{"id": "planner"}, *nodes], "edges": edges, "final_output": "planner"}
        after = {**before, "edges": [*edges, _e("planner", entry)]}
        cases.extend([
            (f"connecting to a prebuilt {name} chooses its answer",
             {"op": "auto", "before": before, "after": after}, answer),
            (f"connecting to a prebuilt {name} asks only when ambiguous",
             {"op": "needsPick", "before": before, "after": after}, answer is None),
        ])
    return cases


def _cases() -> list[tuple[str, dict, object]]:
    """(이름, 입력, 기대값)."""
    chain0 = {"nodes": [{"id": "a"}, {"id": "b"}], "edges": [], "final_output": "a"}
    verify0 = {"nodes": [{"id": "writer"}, {"id": "checker", **CHECK}], "edges": [_e("writer", "checker")],
               "final_output": "checker"}
    pipe0 = {"nodes": [{"id": "plan"}, {"id": "build"}, {"id": "verify", **CHECK}],
             "edges": [_e("plan", "build"), _e("build", "verify")], "final_output": "verify"}
    blind0 = {"nodes": [{"id": "writer"}, {"id": "checker", "output_contract": "structured_json"}],
              "edges": [_e("writer", "checker")], "final_output": "checker"}
    approve = {"condition": "output.verdict != 'approve'", "max_iterations": 3}
    fan0 = {"nodes": [{"id": "lead"}, {"id": "worker"}], "edges": [_e("lead", "worker")], "final_output": "worker"}
    camel0 = {"nodes": [{"id": "instructor"},
                        {"id": "assistant", "output_contract": "structured_json",
                         "output_schema": {"done": "bool", "final_answer": "str"}, "display_field": "final_answer"}],
              "edges": [_e("instructor", "assistant")], "final_output": "assistant"}
    review0 = {"nodes": [{"id": "planner"},
                         {"id": "reviewer", "output_contract": "structured_json",
                          "output_schema": {"verdict": "approve|replan", "final_answer": "str"},
                          "display_field": "final_answer"}],
               "edges": [_e("planner", "reviewer")], "final_output": "reviewer"}
    sup0 = {"nodes": [{"id": "supervisor", "dispatch": True}, {"id": "builder"}],
            "edges": [_e("supervisor", "builder", condition="output.next == 'builder'")], "final_output": "builder"}
    fan_spawned = {"nodes": [{"id": "lead"}, {"id": "worker", "is_template": True}],
                   "edges": [_e("lead", "worker", spawn=SPAWN)], "final_output": "worker"}
    return [
        *_prebuilt_cases(),
        ("a forward edge from the final moves it to the chain end",
         {"op": "auto", "before": chain0, "after": {**chain0, "edges": [_e("a", "b")]}}, "b"),
        ("a verdict loop back from the checker returns the final to the writer",
         {"op": "auto", "before": verify0,
          "after": {**verify0, "edges": [*verify0["edges"], _e("checker", "writer", **VERDICT)]}}, "writer"),
        ("a verdict loop back to the planner returns the final to the node that feeds the checker",
         {"op": "auto", "before": pipe0,
          "after": {**pipe0, "edges": [*pipe0["edges"], _e("verify", "plan", **VERDICT)]}}, "build"),
        ("a plain loop back from the final (no verdict, no supervisor) leaves the final where it is",
         {"op": "auto", "before": verify0,
          "after": {**verify0, "edges": [*verify0["edges"], _e("checker", "writer", max_iterations=2)]}}, None),
        ("... and asks for the final to be checked",
         {"op": "needsPick", "before": verify0,
          "after": {**verify0, "edges": [*verify0["edges"], _e("checker", "writer", max_iterations=2)]}}, True),
        ("a verdict loop needs no check",
         {"op": "needsPick", "before": verify0,
          "after": {**verify0, "edges": [*verify0["edges"], _e("checker", "writer", **VERDICT)]}}, False),
        ("a worker that reports completion as JSON (output.done) is not a checker — the final stays on it",
         {"op": "auto", "before": camel0,
          "after": {**camel0, "edges": [*camel0["edges"], _e("assistant", "instructor", condition="output.done != true",
                                                             max_iterations=3)]}}, None),
        ("... and the final is to be checked",
         {"op": "needsPick", "before": camel0,
          "after": {**camel0, "edges": [*camel0["edges"], _e("assistant", "instructor", condition="output.done != true",
                                                             max_iterations=3)]}}, True),
        ("a verdict from a node that also writes the answer (display_field) keeps the final on that node",
         {"op": "auto", "before": review0,
          "after": {**review0, "edges": [*review0["edges"], _e("reviewer", "planner", **VERDICT)]}}, None),
        *[(f"a verdict from a node whose JSON has the default answer field {field!r} (no display_field) keeps the final on it",
           {"op": "auto", "before": _reviewer_writes(field),
            "after": {**_reviewer_writes(field),
                      "edges": [*_reviewer_writes(field)["edges"], _e("reviewer", "planner", **approve)]}}, None)
          for field in ("final_answer", "answer", "solution")],
        ("... and the final is to be checked",
         {"op": "needsPick", "before": _reviewer_writes("final_answer"),
          "after": {**_reviewer_writes("final_answer"),
                    "edges": [*_reviewer_writes("final_answer")["edges"], _e("reviewer", "planner", **approve)]}}, True),
        ("a verdict from a node whose JSON fields are not declared leaves the final where it is",
         {"op": "auto", "before": blind0,
          "after": {**blind0, "edges": [*blind0["edges"], _e("checker", "writer", **VERDICT)]}}, None),
        ("... and asks for the final to be checked",
         {"op": "needsPick", "before": blind0,
          "after": {**blind0, "edges": [*blind0["edges"], _e("checker", "writer", **VERDICT)]}}, True),
        ("a worker reporting back to a supervisor hands the final to the supervisor",
         {"op": "auto", "before": sup0,
          "after": {**sup0, "edges": [*sup0["edges"], _e("builder", "supervisor", max_iterations=3)]}}, "supervisor"),
        ("a final that becomes a fan-out worker hands the final to its leader",
         {"op": "auto", "before": fan0, "after": fan_spawned}, "lead"),
        ("a plain loop back from a worker that is not a template yet leaves the final alone",
         {"op": "auto", "before": fan0,
          "after": {**fan0, "edges": [*fan0["edges"], _e("worker", "lead", max_iterations=1)]}}, None),
        ("a branching team (final_outputs) is left alone",
         {"op": "auto", "before": {**chain0, "final_outputs": ["a"]},
          "after": {**chain0, "final_outputs": ["a"], "edges": [_e("a", "b")]}}, None),
        ("deleting the end of a chain picks the node before it",
         {"op": "remove", "ids": ["c"],
          "graph": {"nodes": [{"id": "a"}, {"id": "b"}, {"id": "c"}], "edges": [_e("a", "b"), _e("b", "c")],
                    "final_output": "c"}}, "b"),
        ("deleting the only spawn leader releases the surviving worker before picking the final",
         {"op": "removeState", "ids": ["lead"],
          "graph": {"nodes": [{"id": "lead"}, {"id": "worker", "is_template": True}],
                    "edges": [_e("lead", "worker", spawn=SPAWN)], "final_output": "lead"}}, {"final": "worker", "templates": []}),
        ("deleting the report of a fan-out team picks the leader, not the worker template",
         {"op": "remove", "ids": ["report"],
          "graph": {"nodes": [{"id": "lead"}, {"id": "worker", "is_template": True}, {"id": "report"}],
                    "edges": [_e("lead", "worker", spawn=SPAWN), _e("worker", "lead", max_iterations=1), _e("lead", "report")],
                    "final_output": "report"}}, "lead"),
        ("deleting the report of a verification loop picks the worker, not the verifier",
         {"op": "remove", "ids": ["report"],
          "graph": {"nodes": [{"id": "thinker"}, {"id": "worker"}, {"id": "verifier", **CHECK}, {"id": "report"}],
                    "edges": [_e("thinker", "worker"), _e("worker", "verifier"),
                              _e("verifier", "worker", condition="output.verdict != 'pass'", max_iterations=3),
                              _e("verifier", "report")],
                    "final_output": "report"}}, "worker"),
        ("deleting the report after a worker that finishes with a text marker keeps that worker (camel)",
         {"op": "remove", "ids": ["report"],
          "graph": {"nodes": [{"id": "instructor"}, {"id": "assistant"}, {"id": "report"}],
                    "edges": [_e("instructor", "assistant"),
                              _e("assistant", "instructor", condition="text not contains '<<TASK_DONE>>'", max_iterations=3),
                              _e("assistant", "report")],
                    "final_output": "report"}}, "assistant"),
        ("deleting the report after a reviewer that writes the default answer field keeps the reviewer",
         {"op": "remove", "ids": ["report"],
          "graph": {"nodes": [*_reviewer_writes("final_answer")["nodes"], {"id": "report"}],
                    "edges": [*_reviewer_writes("final_answer")["edges"], _e("reviewer", "planner", **approve),
                              _e("reviewer", "report")],
                    "final_output": "report"}}, "reviewer"),
        ("deleting the report after a worker that reports completion as JSON keeps that worker",
         {"op": "remove", "ids": ["report"],
          "graph": {"nodes": [*camel0["nodes"], {"id": "report"}],
                    "edges": [*camel0["edges"],
                              _e("assistant", "instructor", condition="output.done != true", max_iterations=3),
                              _e("assistant", "report")],
                    "final_output": "report"}}, "assistant"),
        ("deleting the report of a supervisor team picks the supervisor, not a worker that reports back",
         {"op": "remove", "ids": ["report"],
          "graph": {"nodes": [{"id": "supervisor", "dispatch": True}, {"id": "builder"}, {"id": "report"}],
                    "edges": [_e("supervisor", "builder", condition="output.next == 'builder'"),
                              _e("builder", "supervisor", max_iterations=3), _e("supervisor", "report")],
                    "final_output": "report"}}, "supervisor"),
        ("deleting the spawn edge also removes the merge loop and the template flag",
         {"op": "deleteEdge", "index": 0,
          "graph": {"nodes": [{"id": "lead"}, {"id": "worker", "is_template": True}],
                    "edges": [_e("lead", "worker", spawn=SPAWN), _e("worker", "lead", max_iterations=1)],
                    "final_output": "lead"}}, {"edges": [], "templates": []}),
        ("a conditioned retry loop survives the spawn edge's deletion",
         {"op": "deleteEdge", "index": 0,
          "graph": {"nodes": [{"id": "lead"}, {"id": "worker", "is_template": True}],
                    "edges": [_e("lead", "worker", spawn=SPAWN),
                              _e("worker", "lead", condition="text contains 'RETRY'", max_iterations=2)],
                    "final_output": "lead"}}, {"edges": ["worker>lead"], "templates": []}),
    ]


def test_graph_edit_rules_pick_the_teams_answer_and_clean_up_spawn_edges(tmp_path):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node not found — the graph edit rules are read from the real frontend module")
    cases = _cases()
    runner = tmp_path / "graph_edit_runner.mjs"
    runner.write_text(RUNNER, encoding="utf-8")
    payload = tmp_path / "cases.json"
    payload.write_text(json.dumps([c for _, c, _ in cases]), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(GRAPH_EDIT_JS), str(payload)],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    results = json.loads(proc.stdout)
    assert len(results) == len(cases)
    wrong = [f"{name}: got {res.get('got', res.get('error'))!r}, want {want!r}"
             for (name, _, want), res in zip(cases, results) if "error" in res or res["got"] != want]
    assert not wrong, "\n".join(wrong)


# ── orchestrator 기본값(D194) — 감독자 · 풀 리더가 되면 벤더 안 팬아웃을 끈다(`offWhenOrchestrating`) ─────────────
OFF_RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, casesPath] = process.argv.slice(2)
const { offWhenOrchestrating, spawnLeaders } = await import(pathToFileURL(modPath).href)
const cases = JSON.parse(readFileSync(casesPath, 'utf8'))
process.stdout.write(JSON.stringify(cases.map((c) => {
  const ids = c.ids ?? spawnLeaders(c.graph, c.template)
  const changed = offWhenOrchestrating(c.graph, ids)
  return { changed, flows: Object.fromEntries(c.graph.nodes.map((n) => [n.id, n.dynamic_workflow ?? null])) }
})))
"""


def test_a_node_that_becomes_an_orchestrator_gets_its_sub_agents_off(tmp_path):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node not found — the graph edit rules are read from the real frontend module")
    pooled = {"is_template": True, "pool": ["a"]}
    cases = [
        # 감독자를 켰다 — 정하지 않은 노드만 끈다
        {"ids": ["sup"], "graph": {"nodes": [{"id": "sup", "dispatch": True}, {"id": "w"}],
                                   "edges": [_e("sup", "w", condition="output.next == 'w'"), _e("w", "sup", max_iterations=2)]}},
        # 이미 무엇이든 정해 둔 감독자는 그대로
        {"ids": ["sup"], "graph": {"nodes": [{"id": "sup", "dispatch": True, "dynamic_workflow": "on"}], "edges": []}},
        # 풀이 생겼다 — 그 템플릿을 띄우는 리더들
        {"template": "t", "graph": {"nodes": [{"id": "l1"}, {"id": "l2"}, {"id": "t", **pooled}, {"id": "other"}],
                                    "edges": [_e("l1", "t", spawn=SPAWN), _e("l2", "t", spawn=SPAWN)]}},
        # orchestrator 가 아닌 노드는 건드리지 않는다
        {"ids": ["plain"], "graph": {"nodes": [{"id": "plain"}], "edges": []}},
    ]
    runner = tmp_path / "off_runner.mjs"
    runner.write_text(OFF_RUNNER, encoding="utf-8")
    payload = tmp_path / "off_cases.json"
    payload.write_text(json.dumps(cases), encoding="utf-8")
    proc = subprocess.run([node, str(runner), str(GRAPH_EDIT_JS), str(payload)],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    assert got[0] == {"changed": ["sup"], "flows": {"sup": "off", "w": None}}
    assert got[1] == {"changed": [], "flows": {"sup": "on"}}
    assert got[2] == {"changed": ["l1", "l2"], "flows": {"l1": "off", "l2": "off", "t": None, "other": None}}
    assert got[3] == {"changed": [], "flows": {"plain": None}}
