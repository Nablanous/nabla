"""Windows 자료형(ctypes 구조체)은 프로세스당 한 번만 만든다(D797).

ctypes 는 `POINTER` 를 만든 구조체 클래스를 끝까지 붙잡는다. 함수 안에서 부를 때마다 클래스를 정의하면 부를 때마다 메모리가 남고, 몇 초마다 부르는
함수라면 켜 둔 서버가 하루에 1GB 넘게 커진다(2026-12-23, 계정 키를 여는 함수).
"""
import ast

from _paths import REPO_ROOT

#: 한 번만 불리는 함수와, 보호 영역이라 따로 고치는 함수(PR #1126)
ONCE = {("backend/_winjob.py", "_create_kill_on_close_job"), ("backend/accounts/store.py", "_windows_identity_key")}


def _made_per_call(tree: ast.AST) -> list[str]:
    """구조체 클래스를 정의하면서 결과를 기억하지 않는 함수의 이름. 기억하는 꼴은 `functools` 의 캐시 장식이거나 모듈 변수(`global`)다."""
    found = []
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        inside = list(ast.walk(function))
        makes = any(isinstance(node, ast.ClassDef) and any(ast.unparse(base).endswith(("Structure", "Union")) for base in node.bases)
                    for node in inside)
        kept = any("cache" in ast.unparse(mark) for mark in function.decorator_list) or any(isinstance(node, ast.Global) for node in inside)
        if makes and not kept:
            found.append(function.name)
    return found


def test_windows_structures_are_made_once_per_process():
    loose = {(path.relative_to(REPO_ROOT).as_posix(), name)
             for path in (REPO_ROOT / "backend").rglob("*.py")
             for name in _made_per_call(ast.parse(path.read_text(encoding="utf-8")))}
    assert loose <= ONCE, f"Make these Windows structures once per process: {sorted(loose - ONCE)}"


def test_the_check_sees_a_structure_made_on_every_call():
    each = "def f():\n    class Blob(ctypes.Structure):\n        pass\n"
    assert _made_per_call(ast.parse(each)) == ["f"]
    assert _made_per_call(ast.parse("@functools.cache\n" + each)) == []
