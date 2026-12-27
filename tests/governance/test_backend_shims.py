"""옛 이름 shim 의 꼴(리팩토링 A0-07) - `backend/` 의 모듈을 옮기고 옛 자리에 남기는 shim 은 `sys.modules` 별칭 하나뿐이어야 한다.

shim 은 옛 점 이름이 새 모듈 객체 그 자체를 돌려주게 하는 파일이다: 독스트링(있어도 없어도 된다), `import sys`, 대상 import 하나,
맨 끝의 `sys.modules[__name__] = <대상>`. 시험이 모듈 속성을 바꿔 끼우므로(`monkeypatch.setattr(storage, ...)`) 옛 이름으로 건 패치가
실코드에 닿아야 하는데, 그것은 별칭일 때만 그렇다. `from <새 모듈> import *` 로 지은 shim 은 이름을 복사할 뿐이라 패치가 새 모듈에 닿지
않는다(아래 합성 실험이 잰다). 그래서 `backend` 아래에는 `import *` 가 하나도 없어야 한다.

옛 자리에 남은 shim 은 보호 경로 글롭(`backend/spend*` 같은)과 비공개 모듈 꼴(`backend.tenancy*` 같은)을 계속 맞춘다. 옮긴 본문이
보호와 OSS 경계에서 조용히 빠지지 않게, shim 과 대상의 보호 영역(`hard_stops.protected_path`)과 비공개 낱말
(`check_import_boundaries.py_private`)이 같아야 한다. 대상은 추적 트리에 실재하는 본문이어야 하고 그 자체가 shim 이면 안 된다.

지금 트리에는 shim 이 하나도 없다. 그래서 꼴 검사가 무엇을 잡는지는 임시 폴더의 합성 꾸러미로 잰다. 레포 밖이 글자로 부르는 진입
모듈(콘솔 스크립트 · 서버 진입 · 경로 실행 파일)이 shim 이면 안 된다는 것은 `test_entry_points.py` 가 이 파일의 판정을 빌려 잰다.
못 보는 것: 글로 지은 코드(`exec`), `importlib` 로 `sys.modules` 를 꺼내 쓰는 꼴, 추적하지 않은 파일.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from _paths import REPO_ROOT
from _optional import withheld
from backend import hard_stops
from scripts import check_import_boundaries as boundaries

PACKAGE = "backend"
# 별칭 대입 말고 `sys.modules` 를 바꾸는 메서드 - 이것으로 자기 이름을 바꿔도 shim 으로 센다
_SWAP_METHODS = frozenset({"__setitem__", "update", "setdefault"})


def backend_python(files) -> list[str]:
    """추적 파일 가운데 `backend/` 아래 Python 파일(하위 꾸러미 포함)."""
    return sorted(rel for rel in files if rel.startswith(f"{PACKAGE}/") and rel.endswith(".py"))


def parse_tree(root: Path, files) -> dict[str, ast.Module]:
    """`backend/` Python 파일마다 구문 트리. 읽지 못하는 파일은 시험이 빨갛게 알린다(빈 입력으로 통과하지 않게)."""
    return {rel: ast.parse((root / rel).read_text(encoding="utf-8"), filename=rel) for rel in backend_python(files)}


def module_file(dotted: str, tracked) -> str | None:
    """점 이름 → 추적 트리의 모듈 파일(`a/b.py` 또는 꾸러미 `a/b/__init__.py`). 없으면 None."""
    path = dotted.replace(".", "/")
    for candidate in (f"{path}.py", f"{path}/__init__.py"):
        if candidate in tracked:
            return candidate
    return None


def _package_of(rel: str) -> str:
    """그 파일이 든 꾸러미의 점 이름 - 상대 import 의 기준."""
    name = boundaries.module_name(rel)
    return name if rel.endswith("/__init__.py") else name.rsplit(".", 1)[0]


def _absolute(rel: str, module: str | None, level: int) -> str:
    if not level:
        return module or ""
    parts = _package_of(rel).split(".")
    parts = parts[:len(parts) - (level - 1)] if level > 1 else parts
    return ".".join(parts + ([module] if module else []))


def _dotted(node: ast.AST) -> str | None:
    """`a` · `a.b.c` 꼴의 이름 사슬을 점 이름으로. 그 밖의 식은 None."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        head = _dotted(node.value)
        return f"{head}.{node.attr}" if head else None
    return None


def _sys_bindings(tree: ast.Module) -> tuple[set[str], set[str]]:
    """`sys` 에 묶인 이름(`import sys as s` 포함)과 `sys.modules` 에 묶인 이름(`from sys import modules`)."""
    sys_names: set[str] = set()
    modules_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            sys_names |= {alias.asname or "sys" for alias in node.names if alias.name == "sys"}
        elif isinstance(node, ast.ImportFrom) and node.module == "sys" and not node.level:
            modules_names |= {alias.asname or "modules" for alias in node.names if alias.name == "modules"}
    return sys_names, modules_names


def _is_modules(node: ast.AST, sys_names: set[str], modules_names: set[str]) -> bool:
    if isinstance(node, ast.Name):
        return node.id in modules_names
    return (isinstance(node, ast.Attribute) and node.attr == "modules" and isinstance(node.value, ast.Name)
            and node.value.id in sys_names)


def _is_dunder_name(node: ast.AST) -> bool:
    return isinstance(node, ast.Name) and node.id == "__name__"


def _alias_target(node: ast.stmt, sys_names: set[str], modules_names: set[str]) -> bool:
    """`sys.modules[__name__] = ...` 꼴의 대입인가(대입문 하나에 표적 하나)."""
    return (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Subscript)
            and _is_modules(node.targets[0].value, sys_names, modules_names) and _is_dunder_name(node.targets[0].slice))


def swaps_own_module(tree: ast.Module) -> bool:
    """이 모듈이 `sys.modules[__name__]` 를 바꾸는가 - 어느 깊이의 대입이든, `__setitem__` · `update` · `setdefault` 든."""
    sys_names, modules_names = _sys_bindings(tree)
    if not sys_names and not modules_names:
        return False
    for node in ast.walk(tree):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else []
        if any(isinstance(t, ast.Subscript) and _is_modules(t.value, sys_names, modules_names) and _is_dunder_name(t.slice)
               for t in targets):
            return True
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _SWAP_METHODS
                and _is_modules(node.func.value, sys_names, modules_names)
                and any(_is_dunder_name(n) for arg in [*node.args, *(kw.value for kw in node.keywords)] for n in ast.walk(arg))):
            return True
    return False


@dataclass
class Shim:
    path: str
    target: str | None = None                 # 대상 모듈의 점 이름(꼴이 그것을 읽어 낼 만큼 바를 때)
    problems: list[str] = field(default_factory=list)


def read_shim(rel: str, tree: ast.Module) -> Shim:
    """꼴: 독스트링(선택) · `import sys` · 대상 import 하나 · 맨 끝의 별칭 대입. 그 밖의 문장이 하나라도 있으면 문제다."""
    shim = Shim(rel)
    sys_names, modules_names = _sys_bindings(tree)
    body = list(tree.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]
    imports_sys, targets, aliases = [], [], []
    for node in body:
        if isinstance(node, ast.Import) and [(a.name, a.asname) for a in node.names] == [("sys", None)]:
            imports_sys.append(node)
        elif isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names):
            shim.problems.append(f"{node.lineno}줄: `import *` 는 이름을 복사할 뿐이라 옛 이름으로 건 패치가 새 모듈에 닿지 않는다")
        elif isinstance(node, (ast.Import, ast.ImportFrom)) and not (isinstance(node, ast.ImportFrom) and node.module == "__future__"):
            targets.append(node)
        elif _alias_target(node, sys_names, modules_names):
            aliases.append(node)
        else:
            shim.problems.append(f"{node.lineno}줄: 독스트링 · `import sys` · 대상 import · 별칭 대입 밖의 문장"
                                 f" `{ast.unparse(node).splitlines()[0][:80]}`")
    if len(imports_sys) != 1:
        shim.problems.append(f"`import sys` 가 {len(imports_sys)}번이다(별칭 없이 한 번)")
    if len(aliases) != 1:
        shim.problems.append(f"`sys.modules[__name__] = <대상>` 대입이 {len(aliases)}번이다(한 번)")
    elif body and body[-1] is not aliases[0]:
        shim.problems.append(f"{aliases[0].lineno}줄: 별칭 대입이 맨 끝 문장이 아니다")
    if len(targets) != 1 or len(targets[0].names) != 1:
        shim.problems.append(f"대상 import 가 정확히 하나가 아니다({sum(len(t.names) for t in targets)}개 이름)")
        return shim
    node, name = targets[0], targets[0].names[0]
    if isinstance(node, ast.Import):
        dotted, expected = name.name, (name.asname or name.name)
    else:
        dotted, expected = f"{_absolute(rel, node.module, node.level)}.{name.name}", (name.asname or name.name)
    if aliases:
        value = _dotted(aliases[0].value)
        if value != expected:
            shim.problems.append(f"{aliases[0].lineno}줄: 별칭 값 `{ast.unparse(aliases[0].value)[:80]}` 이 대상 import 가 묶은"
                                 f" `{expected}` 가 아니다")
    shim.target = dotted
    return shim


def _private_word(rel: str) -> str | None:
    found = boundaries.py_private(boundaries.module_name(rel))
    return found[1] if found else None


def shim_report(trees: dict[str, ast.Module], tracked) -> dict[str, list[str]]:
    """shim 마다 문제 목록(바른 shim 은 빈 목록). shim 이 아닌 파일은 싣지 않는다."""
    tracked = set(tracked)
    shims = {rel: read_shim(rel, tree) for rel, tree in trees.items() if swaps_own_module(tree)}
    report = {}
    for rel, shim in shims.items():
        problems = list(shim.problems)
        target = shim.target
        if target is not None:
            target_file = module_file(target, tracked)
            if not target.startswith(f"{PACKAGE}."):
                problems.append(f"대상 `{target}` 이 backend 밖이다")
            elif target_file is None:
                problems.append(f"대상 `{target}` 의 모듈 파일이 추적 트리에 없다")
            elif target_file == rel:
                problems.append("자기 자신을 가리킨다")
            else:
                if target_file in shims:
                    problems.append(f"대상 `{target_file}` 도 shim 이다(shim 은 본문을 가리킨다)")
                old_area, new_area = hard_stops.protected_path(rel), hard_stops.protected_path(target_file)
                if old_area != new_area:
                    problems.append(f"보호 영역이 다르다: shim {old_area!r}, 대상 `{target_file}` {new_area!r}"
                                    " - 옛 자리의 글롭이 보호를 쥔 채 본문이 빠진다")
                old_private, new_private = _private_word(rel), _private_word(target_file)
                if old_private != new_private:
                    problems.append(f"비공개 모듈 꼴이 다르다: shim {old_private!r}, 대상 `{target_file}` {new_private!r}")
        report[rel] = problems
    return report


def star_imports(trees: dict[str, ast.Module]) -> list[str]:
    return sorted(f"{rel}:{node.lineno}" for rel, tree in trees.items() for node in ast.walk(tree)
                  if isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names))


@pytest.fixture(scope="module")
def tracked():
    return boundaries.tracked_files(REPO_ROOT)


@pytest.fixture(scope="module")
def trees(tracked):
    return parse_tree(REPO_ROOT, tracked)


# ---- 지금 트리 ----

def test_the_scan_reads_the_whole_backend_tree(trees):
    # 빈 입력으로 초록이 되지 않게: 하위 꾸러미까지 읽었는가(MCP 처리 코드는 공개판에 없으니 그때는 다른 하위 꾸러미로 잰다, D663)
    nested = "backend/executor/adapters/mock.py" if withheld("backend/mcp/task_server.py") else "backend/mcp/task_server.py"
    assert len(trees) >= 200 and {"backend/hard_stops.py", "backend/executor/team_runner.py", nested} <= set(trees)


def test_every_backend_shim_is_a_bare_alias_to_a_real_body_in_the_same_area(trees, tracked):
    report = shim_report(trees, tracked)
    assert {rel: problems for rel, problems in report.items() if problems} == {}, \
        "옛 이름 shim 은 `import sys` · 대상 import · `sys.modules[__name__] = <대상>` 만 두고, 대상과 보호 영역 · 비공개 꼴이 같아야 한다"


def test_no_backend_module_uses_star_import(trees):
    assert star_imports(trees) == [], "`import *` 는 밑줄 이름을 빼고 패치를 잃는다 - 이름을 하나씩 적어 다시 내보낸다"


# ---- 합성 꾸러미: 꼴 검사가 무엇을 잡는가 ----

BODY = {
    "backend/__init__.py": "",
    "backend/parts/__init__.py": "",
    "backend/parts/new_name.py": "VALUE = 5\n\n\ndef read():\n    return VALUE\n",
    "backend/spend_meter.py": "TOTAL = 0\n",
    "backend/org/__init__.py": "",
    "backend/org/core.py": "ROOT = 1\n",
}


def synthetic(tmp_path: Path, files: dict[str, str]) -> dict[str, list[str]]:
    tree = {**BODY, **files}
    for rel, text in tree.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(textwrap.dedent(text).encode("utf-8"))
    listed = boundaries.tracked_files(tmp_path)
    assert set(tree) <= set(listed)
    return shim_report(parse_tree(tmp_path, listed), listed)


GOOD = {
    "import as": '"""옛 자리(synthetic)."""\nimport sys\n\nimport backend.parts.new_name as _target\n\nsys.modules[__name__] = _target\n',
    "from import": "import sys\nfrom backend.parts import new_name\nsys.modules[__name__] = new_name\n",
    "relative": "import sys\nfrom .parts import new_name as _target  # noqa: F401\nsys.modules[__name__] = _target\n",
    "plain import": "import sys\nimport backend.parts.new_name\nsys.modules[__name__] = backend.parts.new_name\n",
}


@pytest.mark.parametrize("form", sorted(GOOD))
def test_a_bare_alias_shim_passes(tmp_path, form):
    assert synthetic(tmp_path, {"backend/old_name.py": GOOD[form]}) == {"backend/old_name.py": []}


BAD = {
    "extra statement": ("import sys\nimport backend.parts.new_name as _t\nLEGACY = 1\nsys.modules[__name__] = _t\n", "밖의 문장"),
    "extra function": ("import sys\nimport backend.parts.new_name as _t\n\n\ndef helper():\n    return 1\n\n\nsys.modules[__name__] = _t\n",
                       "밖의 문장"),
    "call value": ("import sys\nimport importlib\nsys.modules[__name__] = importlib.import_module('backend.parts.new_name')\n",
                   "별칭 값"),
    "alias not last": ("import sys\nimport backend.parts.new_name as _t\nsys.modules[__name__] = _t\nimport os\n", "맨 끝"),
    "renamed sys": ("import sys as _sys\nimport backend.parts.new_name as _t\n_sys.modules[__name__] = _t\n", "`import sys`"),
    "star with alias": ("import sys\nfrom backend.parts.new_name import *\nimport backend.parts.new_name as _t\nsys.modules[__name__] = _t\n",
                        "`import *`"),
    "two targets": ("import sys\nimport backend.parts.new_name as _t\nimport backend.org.core as _o\nsys.modules[__name__] = _o\n",
                    "정확히 하나"),
    "wrong value": ("import sys\nimport backend.parts.new_name as _t\nsys.modules[__name__] = sys\n", "별칭 값"),
    "two names": ("import sys\nfrom backend.parts import new_name, other\nsys.modules[__name__] = new_name\n", "정확히 하나"),
    "setitem": ("import sys\nimport backend.parts.new_name as _t\nsys.modules.__setitem__(__name__, _t)\n", "대입이 0번"),
    "inside function": ("import sys\n\n\ndef install():\n    import backend.parts.new_name as _t\n    sys.modules[__name__] = _t\n",
                        "밖의 문장"),
}


@pytest.mark.parametrize("case", sorted(BAD))
def test_a_shim_that_is_not_a_bare_alias_is_reported(tmp_path, case):
    source, expected = BAD[case]
    report = synthetic(tmp_path, {"backend/old_name.py": source})
    assert list(report) == ["backend/old_name.py"], "`sys.modules[__name__]` 를 바꾸는 파일을 shim 으로 찾지 못했다"
    assert any(expected in problem for problem in report["backend/old_name.py"]), report


TARGETS = {
    "missing": ({"backend/old_name.py": "import sys\nimport backend.gone as _t\nsys.modules[__name__] = _t\n"}, "추적 트리에 없다"),
    "outside": ({"backend/old_name.py": "import sys\nimport json as _t\nsys.modules[__name__] = _t\n"}, "backend 밖"),
    "chain": ({"backend/old_name.py": "import sys\nimport backend.middle as _t\nsys.modules[__name__] = _t\n",
               "backend/middle.py": "import sys\nimport backend.parts.new_name as _t\nsys.modules[__name__] = _t\n"}, "도 shim 이다"),
    "self": ({"backend/old_name.py": "import sys\nimport backend.old_name as _t\nsys.modules[__name__] = _t\n"}, "자기 자신"),
    "protected area": ({"backend/spend_old.py": "import sys\nimport backend.parts.new_name as _t\nsys.modules[__name__] = _t\n"},
                       "보호 영역이 다르다"),
    "private module": ({"backend/tenancy_old.py": "import sys\nimport backend.org.core as _t\nsys.modules[__name__] = _t\n"},
                       "비공개 모듈 꼴이 다르다"),
}


@pytest.mark.parametrize("case", sorted(TARGETS))
def test_a_shim_must_point_at_a_real_body_in_the_same_area(tmp_path, case):
    files, expected = TARGETS[case]
    report = synthetic(tmp_path, files)
    shim = next(iter(files))
    assert any(expected in problem for problem in report[shim]), report


def test_a_protected_shim_may_point_at_a_body_in_the_same_area(tmp_path):
    # 옛 자리와 새 자리가 같은 보호 영역(둘 다 `backend/spend*`)이면 맑다
    assert hard_stops.protected_path("backend/spend_old.py") == hard_stops.protected_path("backend/spend_meter.py") == "payment"
    assert synthetic(tmp_path, {"backend/spend_old.py": "import sys\nimport backend.spend_meter as _t\nsys.modules[__name__] = _t\n"}) \
        == {"backend/spend_old.py": []}


def test_a_star_import_anywhere_in_backend_is_reported(tmp_path):
    files = {**BODY, "backend/parts/again.py": "from backend.parts.new_name import *  # noqa: F403\n"}
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(text.encode("utf-8"))
    assert star_imports(parse_tree(tmp_path, boundaries.tracked_files(tmp_path))) == ["backend/parts/again.py:1"]


# ---- 합성 실험: 왜 별칭이어야 하는가 ----

LAB = {
    "shimlab/__init__.py": "",
    "shimlab/new.py": "VALUE = 5\n\n\ndef read():\n    return VALUE\n",
    "shimlab/old.py": "import sys\n\nimport shimlab.new as _target\n\nsys.modules[__name__] = _target\n",
    "shimlab/star.py": "from shimlab.new import *  # noqa: F403\n",
}

PROBE = textwrap.dedent("""
    import importlib, json
    import shimlab.new as new
    import shimlab.old as old
    from shimlab import old as old_from
    same = old is new and old_from is new and importlib.import_module("shimlab.old") is new
    old.VALUE = 7
    via_alias = new.read()
    new.VALUE = 5
    import shimlab.star as star
    star.VALUE = 7
    via_star = new.read()
    print(json.dumps({"same": same, "via_alias": via_alias, "via_star": via_star, "name": old.__name__}))
""")


def lab(tmp_path: Path) -> Path:
    for rel, text in LAB.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(text.encode("utf-8"))
    return tmp_path


def run_lab(root: Path, *args: str) -> subprocess.CompletedProcess:
    # -E · -s: PYTHONPATH 와 사용자 site 를 읽지 않는다. `-c` · `-m` 은 현재 폴더(합성 꾸러미)를 경로 맨 앞에 둔다
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    return subprocess.run([sys.executable, "-E", "-s", *args], cwd=root, env=env, capture_output=True, text=True, timeout=60)


def test_an_alias_shim_shares_the_module_and_its_patches_but_a_star_shim_does_not(tmp_path):
    result = run_lab(lab(tmp_path), "-c", PROBE)
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout)
    assert seen["same"] is True                       # 옛 이름의 세 꼴이 모두 새 모듈 객체다
    assert seen["via_alias"] == 7                     # 옛 이름으로 건 패치가 실코드에 닿는다
    assert seen["via_star"] == 5                      # `import *` shim 에 건 패치는 잃는다
    assert seen["name"] == "shimlab.new"              # 별칭 모듈의 `__name__` 은 새 이름이다(이름 검사 · 막는 표는 새 이름으로도 건다)
