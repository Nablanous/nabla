"""종량 입구 대장과 코드의 대조 - 모델에 닿는 새 자리는 대장에 오르기 전까지 빨갛다 (Nebula N1 design §6.8, HARD RULE).

돈이 나가는 길은 모두 한 문을 지나야 한다. 문은 둘이다 - Task 의 문과 공통 시작 이음매 `app.state.run_admission` - 그리고 그 이음매를 지나지 않는 자리(터미널의 run · 노드 대화 · 연결 시험 · 프로브)는
각자 같은 판정을 부른다. 이 시험은 `backend/` 안(러너는 뺀다 - 승인 경계 하나가 맡는다)에서 **어댑터를 만들거나 부르거나 run 을 시작하는 호출부**를 AST 로 센다: `build_adapter(` · 어댑터의 `.call(` ·
`manager.start(` · 러너와 세션 만들기(`TeamRunner(` · `HeadlessSession(` · `PtySession(`). 그 호출부가 `spend_gate.ENTRANCES` 의 어느 줄에도 속하지 않으면 빨갛다 - 대장이 코드와 어긋나면 그 입구의
이름을 내며 알려 준다. 반대로 대장이 가리키는 (파일, 함수)가 사라졌으면 그것도 빨갛다(대장이 낡았다). 러너가 모델에 보내는 자리(`session.send(`)는 `_invoke` 안에 하나뿐이어야 한다.
"""
from __future__ import annotations

import ast
from pathlib import Path

from backend import spend_gate
from _optional import withheld
from _paths import REPO_ROOT

BACKEND = REPO_ROOT / "backend"
_MADE = {"TeamRunner", "HeadlessSession", "PtySession"}


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


def call_sites(source: str, rel: str) -> set[tuple[str, str, str]]:
    """(파일, 감싸는 가장 안쪽 함수, 호출 꼴) - 어댑터 · 세션을 만들거나 부르거나 run 을 시작하는 자리."""
    found: set[tuple[str, str, str]] = set()

    def visit(node: ast.AST, stack: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, stack + [child.name])
                continue
            if isinstance(child, ast.Call):
                func, name = child.func, _dotted(child.func)
                kind = None
                if name.split(".")[-1] == "build_adapter":
                    kind = "build_adapter"
                elif isinstance(func, ast.Attribute) and func.attr == "start" and _dotted(func.value).split(".")[-1] in ("manager", "_manager"):
                    kind = "manager.start"
                elif isinstance(func, ast.Attribute) and func.attr == "call" and "adapter" in _dotted(func.value).lower():
                    kind = "adapter.call"
                elif name.split(".")[-1] in _MADE:
                    kind = name.split(".")[-1]
                if kind:
                    function = next((s for s in reversed(stack) if s != "<locals>"), "<module>")
                    found.add((rel, function, kind))
            visit(child, stack)

    visit(ast.parse(source), [])
    return found


def backend_sites() -> set[tuple[str, str, str]]:
    found: set[tuple[str, str, str]] = set()
    for path in sorted(BACKEND.rglob("*.py")):
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel.startswith("backend/executor/"):
            continue
        found |= call_sites(path.read_text(encoding="utf-8"), rel)
    return found


def ledger_sites() -> dict[tuple[str, str], str]:
    return {site: key for key, row in spend_gate.ENTRANCES.items() for site in row.sites}


def test_every_place_that_builds_an_adapter_calls_one_or_starts_a_run_belongs_to_an_entrance_line():
    covered = ledger_sites()
    stray = sorted((rel, function, kind) for rel, function, kind in backend_sites() if (rel, function) not in covered)
    assert stray == [], ("a new place that reaches a model is not in `spend_gate.ENTRANCES` - add a line for it (or call the cost door) before it can merge: "
                         f"{stray}")


def test_every_function_the_ledger_points_at_still_exists():
    stale = []
    for (rel, function), key in sorted(ledger_sites().items()):
        if withheld(rel):
            continue
        path = REPO_ROOT / rel
        tree = ast.parse(path.read_text(encoding="utf-8")) if path.is_file() else None
        names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))} if tree else set()
        if function not in names:
            stale.append((key, rel, function))
    assert stale == [], f"the entrance ledger points at a function that is gone: {stale}"


def test_the_scanner_sees_every_kind_including_the_ones_a_new_pr_would_add():
    """양성 대조 - 스캐너가 헛돌면 위 시험이 늘 통과한다."""
    source = ("class A:\n    def go(self):\n        adapter = build_adapter(entry)\n        adapter.call('q', {}, ws)\n"
              "def other(app):\n    app.state.manager.start(struct, 'q', 'm')\n    mod.PtySession(x)\n    HeadlessSession(a)\n    TeamRunner(struct, 'q')\n"
              "def harmless():\n    self.manager.reserve(1)\n    session.send('x')\n    unrelated.call(1)\n")
    assert call_sites(source, "backend/x.py") == {
        ("backend/x.py", "go", "build_adapter"), ("backend/x.py", "go", "adapter.call"), ("backend/x.py", "other", "manager.start"),
        ("backend/x.py", "other", "PtySession"), ("backend/x.py", "other", "HeadlessSession"), ("backend/x.py", "other", "TeamRunner")}


def test_a_site_nobody_listed_would_be_caught():
    """음성 대조 - 대장에 없는 (파일, 함수)는 위 시험의 걸림이 된다."""
    covered = ledger_sites()
    assert ("backend/brand_new.py", "go") not in covered
    assert {("backend/runs_api.py", "_launch"), ("backend/node_chat.py", "_node_turn"), ("backend/registry_api.py", "probe_model"),
            ("backend/automations/scheduler.py", "fire"), ("backend/harness_probe.py", "_probe_acp"), ("backend/spend_diagnostic.py", "run"),
            ("backend/cli.py", "_execute")} <= set(covered)


def test_the_terminal_run_asks_the_door_before_it_makes_a_runner():
    """대장의 줄은 자리만 가리킨다 - 터미널의 run 이 정말 그 문을 지나는지는 코드의 차례로 본다(D842). 실제로 거절하는지는 `tests/surface/test_spend_terminal.py` 가 잰다."""
    tree = ast.parse((BACKEND / "cli.py").read_text(encoding="utf-8"))
    [run] = [n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "_execute"]
    at = {_dotted(n): n.lineno for n in ast.walk(run) if isinstance(n, ast.Attribute)}
    [made] = [n.lineno for n in ast.walk(run) if isinstance(n, ast.Call) and _dotted(n.func) == "TeamRunner"]
    assert at["door.check"] < made < at["door.open"] < at["runner.run"] and at["runner.spend"] == at["door.open"]


def test_the_runner_has_exactly_one_send_to_a_model_and_it_sits_next_to_the_approval_boundary():
    source = (BACKEND / "executor" / "team_runner.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    sends: list[tuple[str, ...]] = []

    def visit(node: ast.AST, stack: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, stack + [child.name])
                continue
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) and child.func.attr == "send" and _dotted(child.func.value) == "session":
                sends.append(tuple(stack))
            visit(child, stack)

    visit(tree, [])
    assert len(sends) == 1 and "_invoke" in sends[0], f"the runner must hand a prompt to a model in exactly one place (inside `_invoke`), found {sends}"
    # 그 바로 앞의 승인 경계가 같은 함수 안에 있고 비용 판정(`spend.judge`)을 부른다 - 판정이 지워지면 빨갛다
    boundary = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "_authorized_dispatch"]
    assert len(boundary) == 1
    named = {_dotted(n) for n in ast.walk(boundary[0]) if isinstance(n, ast.Attribute)}               # `asyncio.to_thread(self.spend.judge, …)` - 판정은 인자로 넘어간다
    assert "self.spend.judge" in named and "asyncio.to_thread" in named
    assert "SPEND_BOUNDARY = True" in source


def test_every_entrance_line_names_its_door_and_a_probe_the_readiness_can_read():
    for key, row in spend_gate.ENTRANCES.items():
        assert row.door in ("task", "seam", "direct", "diagnostic", "runner", "source_closed", "exempt"), key
        assert row.note and isinstance(row.sites, tuple), key
        if row.door != "exempt":
            assert row.probe is not None and len(row.probe) == 2, f"{key} has no probe, so readiness() could not tell whether its door is installed"
    assert set(spend_gate.READINESS_ROWS["tasks"]) | set(spend_gate.READINESS_ROWS["runs"]) <= set(spend_gate.ENTRANCES)
    # 예외 줄은 없다 - Del 의 설계 턴 예외(`design.del`)는 Nabla 실행기 위의 그 턴과 함께 D651 3단계에 걷혔다
    assert [key for key, row in spend_gate.ENTRANCES.items() if row.door == "exempt"] == []
