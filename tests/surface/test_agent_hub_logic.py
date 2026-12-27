"""Agent Hub › Agent Teams 의 순수 판정(Workspace PRD §11.2, WP10) — `features/agent-hub/teamCard.js` 와 `orgChart.js` 를 node 로 불러 잰다.

카드 쪽은 멤버 줄(순서 · 이름표) · 준비 상태 · 마지막 run · 사람 말 시각 · 팀 아이콘(`lib/teamIcon.js`, D739 - 상자 크기별 자리 ·
접근 이름)이고, 조직도 쪽은 세 가지다.
1. 엣지 종류가 캔버스(`graph.js` 의 buildLayout)와 같다 — 루프 판정은 loopEdgeIndices 를 받기만 한다(불변식 4).
2. 세로 배치 — 층이 위에서 아래로 서고, 같은 줄의 카드는 겹치지 않는다.
3. 경로가 카드를 지나지 않는다 — 전치한 라우터가 낸 꺾은선을 파이썬이 따로 잰다(모듈의 hitsRect 를 믿지 않는다, test_edge_routing.py 와 같은 원칙).
코퍼스는 추적 그래프(`tests/fixtures/graphs/`)와 시드 고정 무작위 둘이다. node 가 없으면 skip — CI 의 프런트 단계는 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 로 실패로 바꾼다.
"""
from __future__ import annotations

import itertools
import json
import math
import os
import re
import shutil
import subprocess

import pytest

from _graph_gen import flow_graphs, iter_tracked_graphs, random_parity_graphs
from _paths import REPO_ROOT

FEATURE = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub"
TEAM_CARD = FEATURE / "teamCard.js"
ORG_CHART = FEATURE / "orgChart.js"
GRAPH_JS = REPO_ROOT / "frontend" / "src" / "lib" / "graph.js"
TEAM_ICON = REPO_ROOT / "frontend" / "src" / "lib" / "teamIcon.js"

HANDLE_OUT = 4   # edgeRouting 의 ROUTE_DEFAULTS.handleOut — 핸들 바깥 가장자리
# 꺾은선이 카드를 이만큼 부풀린 상자의 안쪽도 지나지 않아야 한다. 조직도의 틈(열 32 · 행 72)은 라우터의 좁은 벽(tight 2)이 필요 없을 만큼 넓다
CLEARANCE = 2

CALLS_RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const calls = JSON.parse(readFileSync(callsPath, 'utf8'))
process.stdout.write(JSON.stringify(calls.map(([fn, args]) => {
  const out = mod[fn](...args)
  return out instanceof Map ? Object.fromEntries(out) : (out ?? null)
})))
"""

CORPUS_RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [orgPath, graphPath, dataPath] = process.argv.slice(2)
const oc = await import(pathToFileURL(orgPath).href)
const g = await import(pathToFileURL(graphPath).href)
const graphs = JSON.parse(readFileSync(dataPath, 'utf8'))
const slim = (lay) => ({
  width: lay.width, height: lay.height,
  nodes: lay.nodes.map((n) => ({ id: n.id, x: n.x, y: n.y, w: n.w, h: n.h, row: n.row, layer: n.layer, entry: n.entry, final: n.final, orchestrator: n.orchestrator })),
  edges: lay.edges.map((e) => ({ index: e.index, from: e.from, to: e.to, kind: e.kind, label: e.label, approval: e.approval, routed: e.routed, points: e.points, path: e.path, labelAt: e.labelAt })),
})
process.stdout.write(JSON.stringify(graphs.map((graph) => {
  const kinds = oc.edgeKinds(graph.nodes, graph.edges)
  const canvas = g.buildLayout({ graph }).rfEdges.map((e) => e.data.kind)
  const first = slim(oc.orgChartLayout(graph))
  const again = slim(oc.orgChartLayout(JSON.parse(JSON.stringify(graph))))
  return { kinds, canvas, layout: first, same: JSON.stringify(first) === JSON.stringify(again) }
})))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _run(node: str, args: list[str]) -> list:
    proc = subprocess.run([node, *args], capture_output=True, text=True, encoding="utf-8", timeout=180)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def _calls(tmp_path, module, *calls):
    node = _node()
    runner = tmp_path / "calls.mjs"
    runner.write_text(CALLS_RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps([[fn, args] for fn, args in calls], ensure_ascii=False), encoding="utf-8")
    return _run(node, [str(runner), str(module), str(data)])


def _corpus() -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = [(path.stem, graph) for path, graph in iter_tracked_graphs()]
    out += [(g["name"], {"nodes": g["nodes"], "edges": g["edges"]}) for g in random_parity_graphs(120)]
    out += [(g["name"], g["graph"]) for g in flow_graphs(120)]
    out.append(("precedence", PRECEDENCE))
    return out


def _layouts(tmp_path, graphs: list[dict]) -> list[dict]:
    node = _node()
    runner = tmp_path / "corpus.mjs"
    runner.write_text(CORPUS_RUNNER, encoding="utf-8")
    data = tmp_path / "graphs.json"
    data.write_text(json.dumps(graphs, ensure_ascii=False), encoding="utf-8")
    return _run(node, [str(runner), str(ORG_CHART), str(GRAPH_JS), str(data)])


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    """코퍼스 전체를 node 한 번에 — 종류 · 배치 두 시험이 같은 결과를 나눠 읽는다."""
    named = _corpus()
    return named, _layouts(tmp_path_factory.mktemp("org-chart"), [g for _, g in named])


# 종류의 우선순위(loop > spawn > branch > relay)를 가르는 엣지 — 무작위 코퍼스에는 스폰 표지가 붙은 되돌림 · 라벨만 있는 분기가 없다
PRECEDENCE = {
    "nodes": [{"id": "a"}, {"id": "b"}, {"id": "c"}, {"id": "d"}],
    "edges": [
        {"from": "a", "to": "b", "label": "simple"},
        {"from": "a", "to": "c", "spawn": {"over": "items"}, "approval": True},
        {"from": "b", "to": "d", "condition": "output.verdict == 'pass'", "approval": True},
        {"from": "c", "to": "d", "approval": True},
        {"from": "d", "to": "a", "spawn": {"over": "items"}, "label": "again", "max_iterations": 2, "approval": True},
    ],
}

# 카드 시험의 팀 — 감독자(dispatch) 하나, 에이전트 둘, raw 모델 하나, 사람, 함수, 빈 슬롯
TEAM = {
    "nodes": [
        {"id": "lead", "agent_ref": "claude", "dispatch": True, "role": {"title": "Orchestrator"}},
        {"id": "research", "agent_ref": "codex"},
        {"id": "code", "model": {"id": "deepseek", "submodel": "deepseek/deepseek-v4"}},
        {"id": "review", "agent_ref": "kimi", "role": {"title": "Reviewer"}},
        {"id": "vote", "kind": "function", "function": {"name": "vote", "field": "answer"}},
        {"id": "gate", "kind": "human"},
        {"id": "blank"},
    ],
    "edges": [
        {"from": "lead", "to": "research"}, {"from": "lead", "to": "code"},
        {"from": "research", "to": "review"}, {"from": "code", "to": "review"},
        {"from": "review", "to": "lead", "condition": "output.verdict != 'pass'"},
        {"from": "review", "to": "vote"}, {"from": "vote", "to": "gate"},
        {"from": "lead", "to": "blank"}, {"from": "blank", "to": "gate"},
    ],
    "final_output": "gate",
}
AGENTS = {
    "claude": {"id": "claude", "name": "Claude Code", "engine": {"submodel": "claude-fable-5-1"}},
    "codex": {"id": "codex", "name": "Codex"},
}


def test_members_put_the_orchestrator_first_and_label_role_and_model(tmp_path):
    # 접수 노드가 감독자보다 위층인 팀 — 층 순서만으로는 감독자가 둘째다
    intake_first = {
        "nodes": [{"id": "intake", "agent_ref": "codex"}, {"id": "boss", "agent_ref": "claude", "dispatch": True},
                  {"id": "worker", "agent_ref": "codex"}],
        "edges": [{"from": "intake", "to": "boss"}, {"from": "boss", "to": "worker"}],
    }
    members, unknown_roster, boss_first = _calls(
        tmp_path, TEAM_CARD,
        ("teamMembers", [TEAM, {"agents": AGENTS}]),
        ("teamMembers", [TEAM, {}]),
        ("teamMembers", [intake_first, {"agents": AGENTS}]),
    )
    assert [m["id"] for m in boss_first] == ["boss", "intake", "worker"]
    got = [(m["role"], m["label"], m["kind"], m["warn"]) for m in members]
    assert got == [
        ("Orchestrator", "Claude Fable 5.1", "agent", False),   # 감독자가 먼저 · 로스터의 기본 모델
        ("Research", "Codex", "agent", False),                  # 다음 층 — 캔버스의 세로 순서 그대로(이웃이 같으면 적힌 순서, D552) · 모델을 모르면 에이전트 이름
        ("Code", "deepseek-v4", "model", False),                # raw 모델은 슬러그의 끝
        ("Blank", "Choose an agent", "unassigned", True),
        ("Reviewer", "kimi", "agent", True),                    # 로스터에 없는 에이전트는 경고
        ("Gate", "You", "human", False),
    ]
    assert members[0]["orchestrator"] == "supervisor"
    assert "vote" not in [m["id"] for m in members]             # 함수 노드는 멤버가 아니다
    # 로스터를 모르면(null) 없는 에이전트로 세지 않는다
    assert [m["warn"] for m in unknown_roster if m["kind"] == "agent"] == [False, False, False]


def test_readiness_comes_from_what_a_run_needs(tmp_path):
    ok = {"nodes": [{"id": "a", "agent_ref": "codex"}, {"id": "b", "model": {"id": "deepseek"}}], "edges": []}
    cases = [
        ({"nodes": [], "edges": []}, {}, ("draft", "Add at least one node")),
        ({"nodes": [{"id": "x", "kind": "method"}]}, {}, ("draft", "Has a removed pattern block")),
        ({"nodes": [{"id": "x"}]}, {}, ("draft", "1 node needs an agent")),
        ({"nodes": [{"id": "x"}, {"id": "y", "kind": "agent"}]}, {}, ("draft", "2 nodes need an agent")),
        (ok, {"agents": {"claude": {}}}, ("draft", "Uses an agent that is not registered here")),
        (ok, {}, ("ready", "Ready to run")),                                  # 로스터를 모르면 막지 않는다
        (ok, {"agents": {"codex": {}}}, ("ready", "Ready to run")),
        ({"nodes": [{"id": "t", "kind": "org", "org_ref": "gone"}]}, {"teams": {"other": "Other"}},
         ("draft", "Uses an agent team that no longer exists")),
        ({"nodes": [{"id": "t", "kind": "org", "org_ref": "kept"}]}, {"teams": {"kept": "Kept"}}, ("ready", "Ready to run")),
        ({"nodes": [{"id": "h", "kind": "human"}, {"id": "f", "kind": "function"}]}, {}, ("ready", "Ready to run")),
    ]
    out = _calls(tmp_path, TEAM_CARD, *[("teamReadiness", [graph, ctx]) for graph, ctx, _ in cases])
    assert [(o["state"], o["reason"]) for o in out] == [want for _, _, want in cases]


def test_last_run_per_team_and_human_dates(tmp_path):
    now = "2026-10-22T18:00:00"
    runs = [
        {"run_id": "r1", "structure_id": "alpha", "timestamp": "2026-10-20T09:00:00", "status": "completed"},
        {"run_id": "r2", "structure_id": "alpha", "timestamp": "2026-10-22T14:02:00", "status": "failed"},
        {"run_id": "r3", "structure_id": "beta", "timestamp": "2026-10-21T10:00:00", "status": "completed"},
        {"run_id": "r4", "structure_id": None, "timestamp": "2026-10-22T17:00:00", "status": "completed"},
        {"run_id": "r5", "structure_id": "beta", "timestamp": "not a date", "status": "failed"},
    ]
    (last, *dates) = _calls(
        tmp_path, TEAM_CARD,
        ("lastRunsByTeam", [runs]),
        ("whenLabel", ["2026-10-22T14:02:00", _ms(now)]),
        ("whenLabel", ["2026-10-21T23:59:00", _ms(now)]),
        ("whenLabel", ["2026-10-02T09:00:00", _ms(now)]),
        ("whenLabel", ["2025-12-31T09:00:00", _ms(now)]),
        ("whenLabel", ["", _ms(now)]),
        ("whenLabel", ["garbage", _ms(now)]),
    )
    assert {k: v["run_id"] for k, v in last.items()} == {"alpha": "r2", "beta": "r3"}
    assert dates == ["Today 14:02", "Yesterday", "Oct 2", "Dec 31, 2025", "", ""]


def test_run_summary_words(tmp_path):
    now = _ms("2026-10-22T18:00:00")
    out = _calls(
        tmp_path, TEAM_CARD,
        ("runSummary", [{"runs": 0}, None, now]),
        ("runSummary", [{"runs": 1}, {"timestamp": "2026-10-22T14:02:00", "status": "completed"}, now]),
        ("runSummary", [{"runs": 3}, {"timestamp": "2026-10-22T14:02:00", "status": "failed"}, now]),
        ("runSummary", [{"runs": 4}, {"timestamp": "", "status": "failed"}, now]),
        ("runSummary", [None, None, now]),
        ("runSummary", [{"runs": 2}, {"timestamp": "2026-10-21T08:00:00", "status": "usage_limited"}, now]),
    )
    assert out == [
        {"text": "0 runs", "outcome": "", "status": ""},                     # D143 의 카드 시험이 이 글을 본다
        {"text": "1 run · Last run Today 14:02", "outcome": "", "status": ""},
        {"text": "3 runs · Last run Today 14:02", "outcome": "Failed", "status": "failed"},
        {"text": "4 runs", "outcome": "", "status": ""},                     # 시각을 모르면 상태 낱말도 걸지 않는다
        {"text": "0 runs", "outcome": "", "status": ""},
        # 사용량 한도는 영어 한 벌로 그린다 - 한국어 상수를 그리지 않는다(ui-overhaul C13 · S26)
        {"text": "2 runs · Last run Yesterday", "outcome": "Usage limit reached", "status": "usage_limited"},
    ]


# 팀 아이콘(D739)이 서는 상자 - 루틴 · 받은함 20, Tasks 줄 24, 캔버스 머리 · Studio 의 팀 목록 28, Task 상세 · 대화 기록 32, 도서관의 쓰는 이 40, Agent Hub 카드 72, 팀 상세 머리 88
ICON_SIZES = (20, 24, 28, 32, 40, 60, 72, 88)


def _circle(seat):
    return seat["x"] + seat["d"] / 2, seat["y"] + seat["d"] / 2, seat["d"] / 2


def test_the_team_icon_seats_four_in_a_large_box_three_in_a_row_and_two_in_the_smallest(tmp_path):
    counts = (0, 1, 2, 3, 4, 6)
    sizes = (16, 23, 24, 39, 40, 60)
    out = iter(_calls(tmp_path, TEAM_ICON, *[("teamSeats", [n, size]) for size in sizes for n in counts]))
    seated = {size: [len(next(out)) for _ in counts] for size in sizes}
    assert seated[60] == seated[40] == [1, 1, 2, 3, 4, 4]       # 빈 팀은 표지 자리 하나, 넷이 넘는 멤버는 앉지 않는다(`+n` 칩이 없다)
    assert seated[39] == seated[24] == [1, 1, 2, 3, 3, 3]       # 40px 아래는 리드를 앞세운 단체 사진이다(D855)
    assert seated[23] == seated[16] == [1, 1, 2, 2, 2, 2]       # 셋째 얼굴을 알아볼 수 없게 작은 상자


def test_team_icon_seats_stay_in_the_box_and_nothing_hides_a_face(tmp_path):
    """자리는 상자 안에 들고 어느 크기에서도 서로 닿지 않는다 - 판도 도려낸 틈도 없이 멤버가 모두 온전히 보인다(D769 · D855)."""
    cases = [(size, n) for size in (*ICON_SIZES, 36) for n in (1, 2, 3, 4)]
    out = _calls(tmp_path, TEAM_ICON, *[("teamSeats", [n, size]) for size, n in cases])
    for (size, n), seats in zip(cases, out):
        for s in seats:
            assert -0.01 <= min(s["x"], s["y"]) and max(s["x"], s["y"]) + s["d"] <= size + 0.01, (size, n, s)
            assert s["d"] >= 10.8 and 10 <= s["logo"] <= s["d"], (size, n, s)      # 로고는 자리를 채운다(D813) - 알아볼 수 있는 크기 아래로 줄지 않는다
        for (ax, ay, a), (bx, by, b) in itertools.combinations(map(_circle, seats), 2):
            assert math.dist((ax, ay), (bx, by)) >= a + b - 0.01, (size, n)
        if size < 40:
            assert all(seats[0]["d"] > s["d"] for s in seats[1:]), (size, n)       # 단체 사진에서는 앞에 선 리드가 가장 크다
    assert max(len(seats) for seats in out) == 4 and any(len(seats) == 2 for seats in out)


def test_a_one_member_team_in_a_row_is_the_same_face_as_an_agent(tmp_path):
    """그려진 로고의 크기는 화면에서 잰다(frontend/tests/agent-logos.spec.js)."""
    sizes = (20, 24, 28, 32)
    out = _calls(tmp_path, TEAM_ICON, *[("teamSeats", [n, size]) for size in sizes for n in (0, 1)])
    for seats, size in zip(out, [s for s in sizes for _ in (0, 1)]):
        assert [(s["x"], s["y"], s["d"]) for s in seats] == [(0, 0, size)]


def test_the_team_icon_label_reads_the_seated_names_and_counts_the_rest(tmp_path):
    lead, coder, reviewer, docs = ({"id": i, "name": n} for i, n in (("claude-code", "Lead"), ("codex", "Coder"), ("kimi", "Reviewer"), ("grok", "Docs")))
    out = _calls(
        tmp_path, TEAM_ICON,
        ("teamIconLabel", [[lead, coder, reviewer, docs], 2]),
        ("teamIconLabel", [[lead, coder, reviewer], 3]),
        ("teamIconLabel", [[lead, coder], 2]),
        ("teamIconLabel", [[lead], 1]),
        ("teamIconLabel", [[], 1]),
        ("teamIconLabel", [[{"id": ""}, {"id": ""}, {"id": ""}], 2]),
        ("teamIconLabel", [[{"id": "scout", "name": "ops@example.com"}, {"id": "codex", "name": "Coder · dev@example.com"}], 2]),
        ("teamIconLabel", [["claude-code", "codex", "kimi"], 2]),
    )
    assert out == [
        "Lead, Coder and 2 more",
        "Lead, Coder and Reviewer",
        "Lead and Coder",
        "Lead",
        "",
        "3 agents",                     # 이름을 하나도 모르면 수만
        "scout and Coder",              # 주소는 툴팁에 서지 않는다(D703)
        "claude-code, codex and 1 more",
    ]


def test_the_team_icon_seats_the_lead_first_with_role_names(tmp_path):
    nested = {"nodes": [{"id": "squad", "kind": "org", "org_ref": "research-scan"}, {"id": "named", "kind": "org", "org_ref": "x", "role": {"title": "Data team"}}, {"id": "old", "kind": "method", "method_id": "debate"}],
              "edges": [{"from": "squad", "to": "named"}, {"from": "named", "to": "old"}]}
    faces, nested_faces = _calls(tmp_path, TEAM_CARD, ("iconMembers", [TEAM, AGENTS]), ("iconMembers", [nested, AGENTS]))
    assert [f["name"] for f in faces] == ["Orchestrator", "Research", "Code", "Blank", "Reviewer", "Gate"]
    assert faces[0] == {**AGENTS["claude"], "name": "Orchestrator"}               # 로스터 문서 그대로이고 이름만 역할
    assert faces[2] == {"name": "Code", "engine": {"model_id": "deepseek", "submodel": "deepseek/deepseek-v4"}}
    assert faces[4] == {"id": "kimi", "harness_id": "kimi", "name": "Reviewer"}   # 로스터에 없으면 id 로 로고를 찾는다
    assert faces[3] == {"name": "Blank"}                                          # 빈 슬롯은 이름만 - 중립 얼굴이다
    assert faces[5] == {"name": "Gate", "step": "person"}                         # 사람과 중첩 팀은 동그라미 안의 아이콘으로 선다(D769)
    assert nested_faces == [{"name": "Research Scan", "step": "team"}, {"name": "Data team", "step": "team"}, {"name": "Old"}]


def test_org_chart_edge_kinds_match_the_canvas(corpus):
    named, results = corpus
    seen = set()
    for (name, _graph), r in zip(named, results):
        assert r["kinds"] == r["canvas"], name
        assert [e["kind"] for e in r["layout"]["edges"]] == [r["kinds"][e["index"]] for e in r["layout"]["edges"]], name
        seen.update(r["kinds"])
    # 양성 대조 — 코퍼스가 네 종류를 다 지난다(빈 비교로 초록이 되지 않게)
    assert seen == {"relay", "loop", "spawn", "branch"}
    prec = results[-1]
    assert prec["kinds"] == ["branch", "spawn", "branch", "relay", "loop"]
    by_index = {e["index"]: e for e in prec["layout"]["edges"]}
    assert by_index[0]["label"] == "simple" and by_index[4]["label"] == "again"
    assert [by_index[i]["approval"] for i in range(5)] == [False, False, True, True, False]   # 루프 · 스폰에는 게이트 표지가 없다


def test_org_chart_is_a_top_down_tree_whose_lines_avoid_cards(corpus):
    named, results = corpus
    unrouted = 0
    checked = 0
    for (name, graph), r in zip(named, results):
        assert r["same"], f"{name}: same graph, different layout"
        lay = r["layout"]
        boxes = {n["id"]: n for n in lay["nodes"]}
        ids = [n["id"] for n in graph["nodes"]]
        assert sorted(boxes) == sorted(set(ids)), name
        # 줄마다 위에서 아래로 — 층이 곧 줄이고, 같은 줄의 카드는 겹치지 않는다
        for n in lay["nodes"]:
            assert n["y"] == pytest.approx(lay["nodes"][0]["y"] + (n["row"] - lay["nodes"][0]["row"]) * (64 + 72)), name
            assert 0 <= n["x"] and n["x"] + n["w"] <= lay["width"] and 0 <= n["y"] and n["y"] + n["h"] <= lay["height"], name
        for a in lay["nodes"]:
            for b in lay["nodes"]:
                if a["id"] < b["id"]:
                    apart = a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"] or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"]
                    assert apart, f"{name}: {a['id']} overlaps {b['id']}"
        for e in lay["edges"]:
            s, t = boxes[e["from"]], boxes[e["to"]]
            if e["kind"] != "loop" and e["from"] != e["to"]:
                assert t["row"] > s["row"], f"{name}: forward edge {e['from']}→{e['to']} does not go down"
            pts = e["points"]
            assert e["path"].startswith("M "), name
            for x, y in pts:
                assert 0 <= x <= lay["width"] and 0 <= y <= lay["height"], name
            if not e["routed"]:
                unrouted += 1
                continue
            checked += 1
            # 출발 카드 아래 변 가운데 → 도착 카드 위 변 가운데(핸들 바깥만큼 떨어져)
            assert pts[0] == pytest.approx([s["x"] + s["w"] / 2, s["y"] + s["h"] + HANDLE_OUT]), name
            assert pts[-1] == pytest.approx([t["x"] + t["w"] / 2, t["y"] - HANDLE_OUT]), name
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                assert abs(x0 - x1) < 1e-6 or abs(y0 - y1) < 1e-6, f"{name}: a diagonal segment"
                for box in lay["nodes"]:
                    assert not _crosses((x0, y0), (x1, y1), box, CLEARANCE), (
                        f"{name}: edge {e['from']}→{e['to']} crosses {box['id']}")
    # 조직도는 겹친 배치가 없으므로 라우터가 다 푼다 — 폴백이 생기면 그 그래프를 본다
    assert unrouted == 0
    assert checked > 1000


def test_org_chart_marks_entry_final_and_orchestrator(tmp_path):
    (lay,) = _layouts(tmp_path, [TEAM])
    boxes = {n["id"]: n for n in lay["layout"]["nodes"]}
    assert boxes["lead"]["row"] == 0 and boxes["lead"]["entry"] and boxes["lead"]["orchestrator"] == "supervisor"
    assert boxes["gate"]["final"] and not boxes["gate"]["entry"]
    assert max(n["row"] for n in boxes.values()) == boxes["gate"]["row"]
    kinds = {(e["from"], e["to"]): e["kind"] for e in lay["layout"]["edges"]}
    assert kinds[("review", "lead")] == "loop"
    # 루프는 오른쪽으로 돈다(라우터의 "루프는 아래" 가 전치 뒤 오른쪽) — 되돌림이 위층 카드들 사이를 가로지르지 않는다
    loop = next(e for e in lay["layout"]["edges"] if e["kind"] == "loop")
    assert max(x for x, _ in loop["points"]) > boxes["review"]["x"] + boxes["review"]["w"]


def test_labels_sit_on_their_own_line(corpus, tmp_path):
    """라벨 · 승인 표지 자리는 그 엣지의 경로 위이고, 그 엣지만 쓰는 가로 구간이 있으면 그중 가장 긴 것의 가운데다.
    라우터의 자리는 가로 흐름 기준이라 전치하면 세로 줄기를 골라, 한 출발지에서 갈라지는 분기 둘이 같은 줄기에 라벨을 얹었다."""
    named, results = corpus
    on_own_horizontal = 0
    for (name, _graph), r in zip(named, results):
        edges = r["layout"]["edges"]
        for e in edges:
            x, y = e["labelAt"]
            assert any(_on_segment((x, y), a, b) for a, b in zip(e["points"], e["points"][1:])), f"{name}: label off its line"
            mine = _exclusive_horizontals(e, edges)
            if mine:
                y0, a, b = max(mine, key=lambda h: h[2] - h[1])
                assert (x, y) == pytest.approx(((a + b) / 2, y0)), f"{name}: label not on its longest own horizontal"
                on_own_horizontal += 1
    assert on_own_horizontal > 500   # 양성 대조 — 가로 구간이 있는 엣지가 실제로 잰 대상이다

    fork = {
        "nodes": [{"id": "lead", "agent_ref": "claude"}, {"id": "coder", "agent_ref": "codex"}, {"id": "scout", "agent_ref": "codex"}],
        "edges": [{"from": "lead", "to": "coder", "label": "build"}, {"from": "lead", "to": "scout", "label": "research"}],
    }
    (one,) = _layouts(tmp_path, [fork])
    spots = {e["label"]: e["labelAt"] for e in one["layout"]["edges"]}
    boxes = {n["id"]: n for n in one["layout"]["nodes"]}
    lead = boxes["lead"]
    trunk_x = lead["x"] + lead["w"] / 2
    assert spots["build"] != spots["research"]
    for label, (x, _y) in spots.items():
        assert abs(x - trunk_x) > 5, f"{label} sits on the shared trunk"


def test_empty_graph_has_no_chart(tmp_path):
    (empty, missing) = _calls(tmp_path, ORG_CHART, ("orgChartLayout", [{"nodes": [], "edges": []}]), ("orgChartLayout", [None]))
    assert empty == missing == {"nodes": [], "edges": [], "width": 0, "height": 0}


def _crosses(a, b, box, clearance) -> bool:
    """축에 나란한 선분 a→b 가 box 를 clearance 만큼 부풀린 상자의 열린 안쪽을 지나는가."""
    left, top = box["x"] - clearance, box["y"] - clearance
    right, bottom = box["x"] + box["w"] + clearance, box["y"] + box["h"] + clearance
    (x0, y0), (x1, y1) = a, b
    if abs(y0 - y1) < 1e-6:   # 가로
        return top < y0 < bottom and max(x0, x1) > left and min(x0, x1) < right
    return left < x0 < right and max(y0, y1) > top and min(y0, y1) < bottom


def _horizontals(points) -> list[tuple[float, float, float]]:
    return [(y0, min(x0, x1), max(x0, x1)) for (x0, y0), (x1, y1) in zip(points, points[1:])
            if abs(y0 - y1) < 1e-6 and abs(x0 - x1) > 1]


def _exclusive_horizontals(edge, edges) -> list[tuple[float, float, float]]:
    """다른 엣지의 가로 구간과 같은 높이에서 1px 넘게 겹치지 않는 가로 구간."""
    others = [h for o in edges if o is not edge for h in _horizontals(o["points"])]
    return [(y, a, b) for y, a, b in _horizontals(edge["points"])
            if not any(abs(oy - y) < 0.5 and min(b, ob) - max(a, oa) > 1 for oy, oa, ob in others)]


def _on_segment(p, a, b, tol=0.5) -> bool:
    (x, y), (x0, y0), (x1, y1) = p, a, b
    return min(x0, x1) - tol <= x <= max(x0, x1) + tol and min(y0, y1) - tol <= y <= max(y0, y1) + tol and (
        abs(x0 - x1) < 1e-6 and abs(x - x0) <= tol or abs(y0 - y1) < 1e-6 and abs(y - y0) <= tol)


def _ms(local_iso: str) -> int:
    """로컬 시각 문자열 → node 의 Date.parse 와 같은 밀리초(시간대 없는 ISO 는 로컬로 읽힌다)."""
    from datetime import datetime

    return int(datetime.fromisoformat(local_iso).timestamp() * 1000)
