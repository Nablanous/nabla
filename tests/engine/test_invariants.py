"""AGENTS.md 불변식 1·2·3 을 소스에서 잰다 (M2 이식 회귀망).

1. `_run_node` 의 **첫 문장**이 `await asyncio.sleep(0)` 이다.
2. `_charge` 안에 `await` 가 없다(검사+증가가 원자적).
3. `_do_retry_loop` 의 while 절에 `stop_requested` 가 없고, 정지는 본문에서 raise 한다.
"""
from __future__ import annotations

import ast
import inspect

from backend.executor import team_runner


def _func(name: str) -> ast.AsyncFunctionDef | ast.FunctionDef:
    tree = ast.parse(inspect.getsource(team_runner))
    for n in ast.walk(tree):
        if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef)) and n.name == name:
            return n
    raise AssertionError(f"{name} not found")


def test_invariant_1_run_node_yields_first():
    fn = _func("_run_node")
    first = fn.body[0]
    assert isinstance(first, ast.Expr) and isinstance(first.value, ast.Await)
    call = first.value.value
    assert isinstance(call, ast.Call) and ast.unparse(call) == "asyncio.sleep(0)", ast.unparse(first)


def test_invariant_2_charge_has_no_await():
    fn = _func("_charge")
    assert not isinstance(fn, ast.AsyncFunctionDef)
    assert not any(isinstance(n, ast.Await) for n in ast.walk(fn))
    src = ast.unparse(fn)
    assert "self.call_count += 1" in src


def test_invariant_3_retry_loop_while_clause_has_no_stop_flag():
    fn = _func("_do_retry_loop")
    whiles = [n for n in ast.walk(fn) if isinstance(n, ast.While)]
    assert whiles, "재시도 루프의 while 이 없다"
    for w in whiles:
        assert "stop_requested" not in ast.unparse(w.test)
        body_src = "\n".join(ast.unparse(s) for s in w.body)
        assert "raise RunAborted(STOPPED_ERROR)" in body_src


def test_scratch_root_and_identity_layering_survive_the_port():
    src = inspect.getsource(team_runner)
    assert "hostpath.scratch_root()" in src
    assert ('system_prompt=identity_for(node.get("model"), harness_mode=node.get("harness_mode"))'
            in src), "정체성은 노드마다, 그리고 상속 노드(D111)에는 얹지 않는다"
