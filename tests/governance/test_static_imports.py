"""정적 import 해석 검사(`scripts/check_static_imports.py`)가 지금 트리에서 깨끗하고, 깨진 것을 하나씩 잡는지 잰다.

지금 트리 쪽은 문제 0 과 셈의 바닥을 함께 본다 - `git ls-files` 가 비거나 훑는 뿌리가 바뀌어 빈 입력으로 초록이 되는 일을 막는다.
잡는 쪽은 임시 git 저장소에 작은 `backend` · `tests` · `scripts` · `frontend` 를 지어 한 가지씩 깨뜨린다: 없는 모듈 · 이름, 시험 도우미와
다른 시험 모듈의 import, 밑줄 없는 맨 이름 도우미의 이름 바꾸기와 표에 없는 맨 이름, 상대 import, `TYPE_CHECKING` 에서만 묶인 이름,
별칭 shim(모듈 · 꾸러미, 하위 모듈까지), 이름 공간 조각, 문자열 표적, 추적하지 않은 파일과 대소문자, 프런트의 상대 import(여러 줄 꼴,
절 안의 주석, `;` 뒤 포함)와 순환, 같은 이름의 시험. 스크립트가 표준 라이브러리만 쓰는지(`-I -S` 로 띄워) 아무것도 쓰지 않는지도 본다.
허용 표는 늘지 않게 크기를 잰다 - 새 가짜 이름 · 새 순환을 더하려면 이 파일의 상한도 까닭과 함께 고친다.
"""
from __future__ import annotations

import ast
import atexit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import pytest

from _git_template import copy_empty_repo
from _paths import REPO_ROOT

SCRIPT = REPO_ROOT / "scripts" / "check_static_imports.py"
# 허용 표의 상한 - 늘리지 않는다(줄이는 것은 언제나 된다). 8: 조사의 6 + A0-02(#472)의 `backend.widget` + A0-04(#471)의
# `backend.js`(데스크톱 셸 파일 이름). 가짜 모듈 이름이 필요한 새 시험은 `"backend." + 이름` 처럼 떼어 적어 표를 키우지 않는다
MAX_INTENDED_FAKES = 8
MAX_KNOWN_CYCLE_FILES = 5


def _load_script():
    spec = importlib.util.spec_from_file_location("check_static_imports_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass 가 지연 표지를 풀 때 모듈을 sys.modules 에서 찾는다
    spec.loader.exec_module(module)
    return module


check = _load_script()


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout.decode("utf-8").strip()


def dedent(text):
    return textwrap.dedent(text).lstrip("\n")


# 깨끗한 작은 저장소. 고칠 때는 `build(tmp_path, {경로: 글})` 로 덮어쓴다
BASE = {
    "backend/__init__.py": "",
    "backend/storage.py": dedent("""
        ROOT = 1


        def root():
            return ROOT
        """),
    "backend/pkg/__init__.py": "from .inner import helper\n",
    "backend/pkg/inner.py": "def helper():\n    return 1\n",
    "backend/typed.py": dedent("""
        from typing import TYPE_CHECKING

        if TYPE_CHECKING:
            from backend.pkg.inner import helper as Typed
        """),
    "migrations/env.py": "from backend.storage import root\n",
    "tests/__init__.py": "",
    "tests/conftest.py": "TOKEN = 'x'\n",
    "tests/_helpers.py": "def make():\n    return 1\n",
    "tests/surface/__init__.py": "",
    "tests/surface/test_shared.py": dedent("""
        import pytest


        @pytest.fixture
        def market():
            return 1


        def test_one():
            pass
        """),
    "tests/surface/test_uses.py": dedent("""
        from __future__ import annotations

        import json
        from typing import TYPE_CHECKING

        import backend.storage
        import pytest
        from backend import pkg, storage
        from backend.pkg import helper, inner
        from backend.storage import ROOT, root
        from _helpers import make
        from conftest import TOKEN
        from tests.surface.test_shared import market
        from scripts import tool
        from . import test_shared

        if TYPE_CHECKING:
            from backend.typed import Typed


        def test_patch(monkeypatch):
            from backend.storage import root as late
            monkeypatch.setattr("backend.storage.root", lambda: 2)
            adapter = "backend.pkg.inner:helper"
            module = "backend.pkg"
            name = "x"
            dynamic = f"backend.storage.{name}"
            assert late and adapter and module and dynamic and json and pytest
        """),
    "scripts/tool.py": "VALUE = 1\n",
    # `python scripts/run_tool.py` 는 scripts/ 를 sys.path 맨 앞에 둔다. 밑줄 없는 맨 이름은 BARE_REPO_MODULES 에 있어야 하므로 밑줄 이름을 쓴다
    "scripts/_shared.py": "SHARED = 1\n",
    "scripts/run_tool.py": "import _shared\nfrom scripts.tool import VALUE\n",
    "frontend/src/main.jsx": dedent("""
        import { a } from './lib/a.js'
        import {
          b,
          c as d,
        } from './lib/b'
        import './side.css'
        export { a } from './lib/a.js'
        // import gone from './lib/gone.js'
        const Lazy = () => import('./lazy.jsx')
        """),
    "frontend/src/lazy.jsx": "export default function Lazy() { return null }\n",
    "frontend/src/lib/a.js": "export const a = 1\n",
    "frontend/src/lib/b.js": "export const b = 2\nexport const c = 3\n",
    "frontend/src/lib/index.js": "export * from './a.js'\n",
    "frontend/src/side.css": "",
    "frontend/tests/a.spec.js": dedent("""
        import { a } from '../src/lib/a.js'
        import { b } from '../src/lib'
        const later = await import('./not-resolved-in-tests.js')
        """),
}


_BASE_STAGED: Path | None = None


def _base_staged_repo() -> Path:
    global _BASE_STAGED
    if _BASE_STAGED is not None and _BASE_STAGED.exists():
        return _BASE_STAGED
    root = Path(tempfile.mkdtemp(prefix="nabla-static-imp-tpl-"))
    atexit.register(shutil.rmtree, root, True)
    copy_empty_repo(root, config=(("core.autocrlf", "false"), ("core.ignorecase", "false")))
    for name, text in BASE.items():
        if text is None:
            continue
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    git(root, "add", "-A")
    _BASE_STAGED = root
    return root


def build(path, overrides=None, *, stage=True):
    if stage:
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(_base_staged_repo(), path, dirs_exist_ok=path.exists())
        if overrides:
            added = []
            removed = []
            for name, text in overrides.items():
                target = path / name
                if text is None:
                    if target.exists():
                        target.unlink()
                    if name in BASE:
                        removed.append(name)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(text, encoding="utf-8", newline="\n")
                    added.append(name)
            if removed:
                git(path, "rm", "-q", "--cached", "--ignore-unmatch", "--", *removed)
            if added:
                git(path, "add", "--", *added)
        return path
    files = {**BASE, **(overrides or {})}
    copy_empty_repo(path, config=(("core.autocrlf", "false"), ("core.ignorecase", "false")))
    for name, text in files.items():
        if text is None:
            continue
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    return path


def found(report):
    return sorted((p.kind, p.path) for p in report.problems)


def details(report):
    return "\n".join(p.text() for p in report.problems)


def test_the_tree_resolves_with_no_problems():
    report = check.check(REPO_ROOT)
    assert not report.problems, "static imports that no longer resolve:\n" + details(report)
    counts = report.counts
    # 바닥: 훑기가 실제로 돌았는지(빈 입력으로 초록이 되지 않게). 지금 값의 절반쯤이다
    assert counts["python_files_backend"] > 200 and counts["python_files_tests"] > 400
    assert counts["imports_backend"] > 2500
    assert counts["imports_tests_helper"] > 400 and counts["imports_tests_module"] > 40
    assert counts["string_targets"] > 120
    assert counts["frontend_files_src"] > 250 and counts["frontend_relative_imports_src"] > 1200
    assert counts["frontend_relative_imports_tests"] > 250
    assert counts["test_modules"] > 400
    assert counts["frontend_cycles"] <= check.MAX_FRONTEND_CYCLES


def test_a_clean_small_repository_has_no_problems(tmp_path):
    report = check.check(build(tmp_path))
    assert not report.problems, details(report)
    assert report.counts["imports_backend"] == 9 and report.counts["imports_relative"] == 2
    assert report.counts["imports_tests_helper"] == 1 and report.counts["imports_tests_module"] == 3
    assert report.counts["imports_scripts"] == 3 and report.counts["imports_bare_listed"] == 1  # `from conftest import TOKEN`
    assert report.counts["string_targets"] == 3 and report.counts["string_targets_names"] == 2
    assert report.counts["frontend_relative_imports_src"] == 5 and report.counts["frontend_dynamic_imports"] == 1
    assert report.counts["frontend_relative_imports_tests"] == 2


_BROKEN_PY_IMPORTS = [
    ("from backend.storage import does_not_exist", "missing_name"),
    ("from backend.nonexist import x", "missing_module"),
    ("from backend import storage, not_a_module", "missing_name"),
    ("import backend.nope", "missing_module"),
    ("import backend.storage.deeper", "missing_module"),
    ("from .gone import x", "missing_module"),
    ("from ... import too_far", "missing_module"),
    ("from _gone_helper import x", "missing_module"),
    ("import _gone_helper", "missing_module"),
    ("from conftest import NOPE", "missing_name"),
    ("from tests.surface.test_shared import no_fixture", "missing_name"),
    ("from tests.surface.test_gone import market", "missing_module"),
    ("from scripts import missing_tool", "missing_name"),
    ("from backend.typed import Typed", "missing_name"),
    ("def later():\n    from backend.pkg.inner import gone\n", "missing_name"),
    ("try:\n    from backend.optional import thing\nexcept ImportError:\n    thing = None\n", "missing_module"),
]


def test_a_broken_python_import_is_caught(tmp_path):
    repo = build(tmp_path, {"tests/surface/test_broken.py": "pass\n"})
    target = repo / "tests/surface/test_broken.py"
    for line, kind in _BROKEN_PY_IMPORTS:
        target.write_text(line + "\n", encoding="utf-8", newline="\n")
        report = check.check(repo)
        assert found(report) == [(kind, "tests/surface/test_broken.py")], f"{line!r}: {details(report)}"


def test_the_tool_base_is_checked_when_it_is_there_and_not_missed_when_it_is_not(tmp_path):
    """공개판에는 `toolbase/` 와 그것을 부르는 시험이 없다(D857) - 폴더가 없어도 깨끗해야 하고, 있으면 그 안의 import 도 풀려야 한다."""
    without = check.check(build(tmp_path / "public"))
    assert not without.problems, details(without)
    assert without.counts["python_files_toolbase"] == 0 and without.counts["imports_toolbase"] == 0
    files = {"toolbase/__init__.py": "", "toolbase/rows.py": "def load():\n    return 1\n", "toolbase/build.py": "from toolbase import rows\nfrom toolbase.rows import load\n",
             "tests/surface/test_base.py": "from toolbase import build, rows\n"}
    whole = check.check(build(tmp_path / "whole", files))
    assert not whole.problems, details(whole)
    assert whole.counts["python_files_toolbase"] == 3 and whole.counts["imports_toolbase"] == 3
    broken = check.check(build(tmp_path / "broken", {**files, "toolbase/build.py": "from toolbase.rows import gone\n", "tests/surface/test_base.py": "from toolbase import lost\n"}))
    assert sorted(found(broken)) == [("missing_name", "tests/surface/test_base.py"), ("missing_name", "toolbase/build.py")], details(broken)


def test_outside_imports_and_the_standard_library_are_left_alone(tmp_path):
    source = "import os.path\nimport _thread\nimport _pytest.monkeypatch\nfrom yaml import safe_load\nimport fastapi\n"
    report = check.check(build(tmp_path, {"tests/surface/test_outside.py": source, "backend/outside.py": source}))
    assert not report.problems, details(report)


def test_a_bare_helper_that_is_renamed_is_caught(tmp_path, monkeypatch):
    # 리뷰가 찾은 꼴: 밑줄 없는 맨 이름 도우미를 `git mv` 하고 import 는 그대로 둔다. 표에 든 이름은 꼭 풀려야 하므로 잡힌다
    monkeypatch.setattr(check, "BARE_REPO_MODULES", frozenset({"conftest", "stub_world", "seed_tool"}))
    repo = build(tmp_path, {
        "tests/stub_world.py": "def make_stub():\n    return 1\n",
        "scripts/seed_tool.py": "def build():\n    return 1\n",  # 시험이 scripts/ 를 sys.path 에 넣고 부르는 꼴
        "tests/surface/test_bare.py": "from stub_world import make_stub\nimport seed_tool\n",
    })
    report = check.check(repo)
    assert not report.problems, details(report)
    assert report.counts["imports_bare_listed"] == 3
    git(repo, "mv", "tests/stub_world.py", "tests/world_fake.py")
    git(repo, "mv", "scripts/seed_tool.py", "scripts/tool_for_seeds.py")
    report = check.check(repo)
    assert found(report) == [("missing_module", "tests/surface/test_bare.py")] * 2, details(report)


def test_an_unlisted_bare_repository_module_is_caught(tmp_path):
    report = check.check(build(tmp_path, {
        "tests/new_fake.py": "VALUE = 1\n",
        "tests/surface/test_new.py": "from new_fake import VALUE\n",
        "scripts/run_other.py": "import tool\n",
    }))
    assert found(report) == [("unlisted_bare_module", "scripts/run_other.py"),
                             ("unlisted_bare_module", "tests/surface/test_new.py")], details(report)
    assert all("BARE_REPO_MODULES" in p.detail for p in report.problems)


def test_a_bare_module_entry_nobody_imports_is_only_noted(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "BARE_REPO_MODULES", frozenset({"conftest", "gone_helper"}))
    report = check.check(build(tmp_path))
    assert not report.problems, details(report)
    stale = [note for note in report.notes if "BARE_REPO_MODULES" in note]
    assert len(stale) == 1 and "gone_helper" in stale[0]


def test_the_bare_module_table_is_well_formed():
    for name in check.BARE_REPO_MODULES:
        assert name.isidentifier() and not name.startswith("_"), name
        assert name not in check.REPO_PACKAGES and name not in sys.stdlib_module_names, name


def test_namespace_portions_lose_to_a_real_package_and_merge_with_each_other(tmp_path):
    portions = {"tests/_ns/a.py": "A = 1\n", "scripts/_ns/b.py": "B = 1\n"}
    good = build(tmp_path / "good", {
        # 시험 쪽 자료 폴더가 sys.path 의 앞 자리(tests/)에 같은 이름으로 있어도 뒤 자리의 진짜 꾸러미 · 이름 공간 꾸러미를 가리지 않는다
        "tests/backend/data.json": "{}\n",
        "tests/scripts/notes.txt": "x\n",
        # 조각만 있는 이름은 모든 자리(tests/ · scripts/)의 조각을 합친다
        **portions,
        "tests/surface/test_ns.py": "from _ns import a, b\nimport _ns.b\nfrom _ns.a import A\n",
    })
    report = check.check(good)
    assert not report.problems, details(report)
    bad = build(tmp_path / "bad", {**portions, "tests/surface/test_ns.py": "from _ns import c\nimport _ns.d\n"})
    assert found(check.check(bad)) == [("missing_module", "tests/surface/test_ns.py"), ("missing_name", "tests/surface/test_ns.py")]


def test_an_alias_shim_lends_its_target_submodules(tmp_path):
    shim = "import sys\n\nfrom backend import pkg as _target\n\nsys.modules[__name__] = _target\n"
    good = build(tmp_path / "good", {
        "backend/old/__init__.py": shim,  # 꾸러미 shim
        "backend/oldmod.py": shim,  # 모듈 shim 이 꾸러미를 가리킨다
        "backend/user.py": dedent("""
            import backend.old.inner
            from backend.old.inner import helper
            from backend.old import inner, helper as again
            from backend.oldmod.inner import helper as once_more
            """),
    })
    report = check.check(good)
    assert not report.problems, details(report)
    # 실행 중의 부모는 대상이라 하위 모듈도 대상의 `__path__` 에서 찾는다 - shim 폴더에 남은 파일은 import 되지 않는다
    bad = build(tmp_path / "bad", {
        "backend/old/__init__.py": shim,
        "backend/old/leftover.py": "X = 1\n",
        "backend/user.py": "import backend.old.gone\nfrom backend.old.leftover import X\n",
    })
    assert found(check.check(bad)) == [("missing_module", "backend/user.py")] * 2


def test_an_alias_cycle_ends_as_unverifiable(tmp_path):
    files = {"backend/a.py": "import sys\n\nfrom backend import b as _t\n\nsys.modules[__name__] = _t\n",
             "backend/b.py": "import sys\n\nfrom backend import a as _t\n\nsys.modules[__name__] = _t\n",
             "backend/user.py": "from backend.a import anything\n"}
    report = check.check(build(tmp_path, files))
    assert not report.problems, details(report)
    assert report.counts["names_unverifiable"] == 1


def test_a_name_bound_only_for_type_checkers_says_so(tmp_path):
    report = check.check(build(tmp_path, {"backend/user.py": "from backend.typed import Typed\n"}))
    assert found(report) == [("missing_name", "backend/user.py")]
    assert "only under TYPE_CHECKING" in report.problems[0].detail


def test_files_are_seen_only_when_tracked_and_with_their_exact_case(tmp_path):
    repo = build(tmp_path / "untracked", {"backend/user.py": "from backend import later\nfrom backend.storage import root\n"})
    (repo / "backend" / "later.py").write_text("X = 1\n", encoding="utf-8")
    assert found(check.check(repo)) == [("missing_name", "backend/user.py")]
    git(repo, "add", "backend/later.py")
    assert not check.check(repo).problems

    cased = build(tmp_path / "cased", {"backend/Storage2.py": "X = 1\n", "backend/user.py": "from backend.storage2 import X\n"})
    assert found(check.check(cased)) == [("missing_module", "backend/user.py")]


def test_a_tracked_file_deleted_from_the_work_tree_is_a_problem(tmp_path):
    repo = build(tmp_path)
    (repo / "scripts" / "tool.py").unlink()
    assert ("missing_on_disk", "scripts/tool.py") in found(check.check(repo))


def test_a_file_that_does_not_parse_is_a_problem(tmp_path):
    report = check.check(build(tmp_path, {"backend/broken.py": "def oops(:\n"}))
    assert found(report) == [("syntax_error", "backend/broken.py")]


def test_an_alias_shim_answers_with_its_target_names(tmp_path):
    shim = "import sys\n\nfrom backend import storage as _target\n\nsys.modules[__name__] = _target\n"
    good = build(tmp_path / "good", {"backend/old.py": shim, "backend/user.py": "from backend.old import root, ROOT\n"})
    assert not check.check(good).problems
    bad = build(tmp_path / "bad", {"backend/old.py": shim, "backend/user.py": "from backend.old import gone\n"})
    assert found(check.check(bad)) == [("missing_name", "backend/user.py")]


def test_star_imports_and_dunder_all_are_followed(tmp_path):
    overrides = {
        "backend/facade.py": "from backend.storage import *\nfrom backend.pkg.inner import *\n",
        "backend/pkg/inner.py": "__all__ = ['helper']\n\ndef helper():\n    return 1\n\ndef hidden():\n    return 2\n",
        "backend/user.py": "from backend.facade import root, helper\n",
    }
    assert not check.check(build(tmp_path / "good", overrides)).problems
    overrides["backend/user.py"] = "from backend.facade import hidden\n"
    assert found(check.check(build(tmp_path / "bad", overrides))) == [("missing_name", "backend/user.py")]


def test_a_module_with_getattr_is_not_name_checked(tmp_path):
    overrides = {"backend/lazy.py": "def __getattr__(name):\n    return name\n", "backend/user.py": "from backend.lazy import anything\n"}
    report = check.check(build(tmp_path, overrides))
    assert not report.problems
    assert report.counts["names_unverifiable"] == 1


# 머리 `backend.` 를 떼어 적는다 - 이 파일도 지금 트리 검사가 훑으므로 글자 그대로 적으면 이 파일의 문자열 표적이 된다
def test_a_string_target_that_no_longer_resolves_is_caught(tmp_path):
    repo = build(tmp_path, {"tests/surface/test_strings.py": "pass\n"})
    target = repo / "tests/surface/test_strings.py"
    for tail in ("storage.gone", "pkg.inner:nope", "missing_mod.x"):
        text = "backend." + tail
        source = f"def test_patch(monkeypatch):\n    monkeypatch.setattr({text!r}, None)\n"
        target.write_text(source, encoding="utf-8", newline="\n")
        report = check.check(repo)
        assert found(report) == [("missing_string_target", "tests/surface/test_strings.py")], f"{tail!r}: {details(report)}"


def test_intended_fakes_pass_and_stale_entries_are_only_noted(tmp_path, monkeypatch):
    source = "def test_patch(monkeypatch):\n    monkeypatch.setattr(" + repr("backend." + "made_up_mod") + ", None)\n"
    repo = build(tmp_path, {"tests/surface/test_strings.py": source})
    fakes = {("tests/surface/test_strings.py", "backend." + "made_up_mod"): "synthetic",
             ("tests/surface/test_gone.py", "backend." + "old_fake"): "synthetic"}
    monkeypatch.setattr(check, "INTENDED_FAKES", fakes)
    report = check.check(repo)
    assert not report.problems, details(report)
    assert report.counts["string_targets_intended_fakes"] == 1
    assert any("test_gone.py" in note for note in report.notes)


_BROKEN_FE_IMPORTS = [
    ("frontend/src/extra.jsx", "import { a } from './lib/missing.js'\n"),
    ("frontend/src/extra.jsx", "import {\n  a,\n  b,\n} from './lib/missing'\n"),
    ("frontend/src/extra.jsx", "import { a } from './lib/A.js'\n"),
    ("frontend/src/extra.jsx", "export * from './gone.js'\n"),
    ("frontend/src/extra.jsx", "import './gone.css'\n"),
    ("frontend/src/extra.jsx", "const Tab = lazy(() => import('./tabs/Gone.jsx'))\n"),
    ("frontend/tests/b.spec.js", "import { a } from '../src/lib/gone.js'\n"),
    # 절 안의 주석, 같은 줄의 `;` · `*/` 뒤에서 시작하는 문
    ("frontend/src/extra.jsx", "import {\n  a, // note\n} from './lib/missing.js'\n"),
    ("frontend/src/extra.jsx", "import { a /* note */ } from './lib/missing.js'\n"),
    ("frontend/src/extra.jsx", "import { a } from './lib/a.js'; import { b } from './lib/missing.js'\n"),
    ("frontend/src/extra.jsx", "/* eslint-disable */ import './gone.css'\n"),
]


def test_a_broken_frontend_relative_import_is_caught(tmp_path):
    repos: dict[str, Path] = {}
    for idx, (name, text) in enumerate(_BROKEN_FE_IMPORTS):
        repo = repos.get(name)
        if repo is None:
            repo = build(tmp_path / f"r{idx}", {name: text})
            repos[name] = repo
        else:
            (repo / name).write_text(text, encoding="utf-8", newline="\n")
        report = check.check(repo)
        assert found(report) == [("missing_frontend_file", name)], f"{name} / {text!r}: {details(report)}"


def test_a_comment_inside_a_frontend_import_clause_is_skipped_whole(tmp_path):
    text = "import {\n  a, // from './gone.js'\n  /* from './gone2.js' */\n} from './lib/a.js'\n"
    report = check.check(build(tmp_path, {"frontend/src/extra.jsx": text}))
    assert not report.problems, details(report)
    assert report.counts["frontend_relative_imports_src"] == 6  # 작은 저장소의 5 + 이 문 하나


def test_comment_runs_after_an_export_without_from_stay_fast(tmp_path):
    # 주석을 원자 묶음으로 두지 않으면 `from` 없는 export 뒤의 주석 줄을 되짚느라 주석 50쌍에 2분을 넘겼다(liveData.js 는 3.7초).
    # 되돌아가면 멈추지 않고 끝나지 않으므로, 이 저장소의 명령 줄을 시간 상한을 걸어 띄운다
    comments = "".join(f"// note {i} about things\n/* block {i} */\n" for i in range(200))
    text = "export { a as b }\n" + comments + "export function f() {}\nimport { a } from './lib/a.js'\n"
    repo = build(tmp_path, {"frontend/src/extra.jsx": text})
    result = subprocess.run([sys.executable, "-I", "-X", "utf8", str(SCRIPT), "--repo", str(repo)], capture_output=True, text=True,
                            encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_frontend_cycles_beyond_the_known_one_are_caught(tmp_path, monkeypatch):
    cycle = {"frontend/src/x.js": "import { y } from './y.js'\nexport const x = 1\n",
             "frontend/src/y.js": "import { x } from './x.js'\nexport const y = 2\n"}
    known = frozenset({"frontend/src/x.js", "frontend/src/y.js"})
    monkeypatch.setattr(check, "KNOWN_FRONTEND_CYCLE", known)
    monkeypatch.setattr(check, "MAX_FRONTEND_CYCLES", 1)
    report = check.check(build(tmp_path / "known", cycle))
    assert not report.problems and report.cycles == [sorted(known)]

    second = {**cycle, "frontend/src/p.js": "import './q.js'\n", "frontend/src/q.js": "import './p.js'\n"}
    report = check.check(build(tmp_path / "second", second))
    assert ("frontend_import_cycle", "frontend/src/p.js") in found(report)
    assert any("at most 1" in p.detail for p in report.problems)

    grown = {**cycle, "frontend/src/y.js": "import { z } from './z.js'\nexport const y = 2\n",
             "frontend/src/z.js": "import { x } from './x.js'\nexport const z = 3\n"}
    assert found(check.check(build(tmp_path / "grown", grown))) == [("frontend_import_cycle", "frontend/src/x.js")]

    gone = check.check(build(tmp_path / "gone"))
    assert not gone.problems and any("FE-STRUCT-21" in note for note in gone.notes)


def test_a_lazy_import_does_not_make_a_cycle(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "KNOWN_FRONTEND_CYCLE", frozenset())
    monkeypatch.setattr(check, "MAX_FRONTEND_CYCLES", 0)
    files = {"frontend/src/x.js": "import { y } from './y.js'\nexport const x = 1\n",
             "frontend/src/y.js": "export const y = () => import('./x.js')\n"}
    report = check.check(build(tmp_path, files))
    assert not report.problems and report.cycles == []


def test_the_same_test_defined_twice_is_caught(tmp_path):
    source = dedent("""
        import sys


        def test_a():
            pass


        def test_a():
            pass


        class TestGroup:
            def test_b(self):
                pass

            async def test_b(self):
                pass


        class TestOther:
            def test_b(self):
                pass


        if sys.platform == "win32":
            def test_c():
                pass
        else:
            def test_c():
                pass
        """)
    report = check.check(build(tmp_path, {"tests/surface/test_twice.py": source}))
    assert found(report) == [("duplicate_test", "tests/surface/test_twice.py")] * 2, details(report)
    assert {p.detail.split(" ")[0] for p in report.problems} == {"test_a", "TestGroup.test_b"}


def test_the_command_line_exit_codes_and_json(tmp_path):
    repo = build(tmp_path / "repo")
    # -S: 깔린 꾸러미 없이 표준 라이브러리만으로 돈다. -X utf8: 파이프 출력의 인코딩을 셸 코드 페이지에 맡기지 않는다
    command = [sys.executable, "-I", "-S", "-X", "utf8", str(SCRIPT), "--repo", str(repo)]
    clean = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert "static imports OK" in clean.stdout and "not checked:" in clean.stdout

    broken = build(tmp_path / "broken", {"backend/user.py": "from backend.storage import does_not_exist\n"})
    result = subprocess.run([*command[:-1], str(broken), "--json"], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 1, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["ok"] is False and [p["kind"] for p in payload["problems"]] == ["missing_name"]
    assert payload["not_checked"] == list(check.NOT_CHECKED)

    outside = tmp_path / "not-a-repo"
    outside.mkdir()
    # 임시 폴더의 위쪽이 어쩌다 git 저장소여도 그쪽을 찾지 않게 천장을 둔다
    ceiling = {**os.environ, "GIT_CEILING_DIRECTORIES": str(tmp_path)}
    result = subprocess.run([*command[:-1], str(outside)], capture_output=True, text=True, encoding="utf-8", env=ceiling)
    assert result.returncode == 2 and "not inside a Git work tree" in result.stderr


def test_the_check_writes_nothing(tmp_path):
    repo = build(tmp_path)
    before = git(repo, "status", "--porcelain", "--ignored", "--untracked-files=all")
    subprocess.run([sys.executable, "-I", str(SCRIPT), "--repo", str(repo)], capture_output=True, check=True)
    assert git(repo, "status", "--porcelain", "--ignored", "--untracked-files=all") == before


def test_the_script_uses_only_the_standard_library():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    tops = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            tops.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert not node.level
            tops.add(node.module.split(".")[0])
    assert tops <= set(sys.stdlib_module_names), sorted(tops - set(sys.stdlib_module_names))


def test_the_allow_tables_do_not_grow():
    assert len(check.INTENDED_FAKES) <= MAX_INTENDED_FAKES
    assert all(reason.strip() for reason in check.INTENDED_FAKES.values())
    # 문자열 표적은 다섯 뿌리 모두에서 훑으므로(backend/ 의 어댑터 표 · `-m` 이름도) 가짜도 그 어디에나 둘 수 있다
    assert all(path.split("/", 1)[0] in check.PY_ROOTS for path, _ in check.INTENDED_FAKES)
    assert check.MAX_FRONTEND_CYCLES <= 1
    assert len(check.KNOWN_FRONTEND_CYCLE) <= MAX_KNOWN_CYCLE_FILES
    assert all(path.startswith(check.FRONTEND_GRAPH_ROOT + "/") for path in check.KNOWN_FRONTEND_CYCLE)


_PRIVATE_OR_OPTIONAL_SOURCES = [
    "def later():\n    from backend.mcp import registry\n",
    "def later():\n    from backend import platform_agents\n",
    "def later():\n    from backend.task_delegation import TaskDelegation\n",
    "TARGET = 'backend.mcp.oauth_scopes'\n",
]


def test_a_private_or_optional_module_missing_from_the_whole_tree_is_counted_not_a_problem(tmp_path):
    """공개판(D663)처럼 비공개 · 선택 꾸러미(`check_import_boundaries.py` 의 `PY_PRIVATE` · `PY_OPTIONAL`)가 트리에 아예 없으면 그 모듈을 가리키는 늦은
    import · 문자열 표적은 설계된 부재라 `withheld_targets` 셈이다. 그 모듈이 트리에 있으면(dev) 그 안의 없는 이름은 그대로 문제다."""
    repo = build(tmp_path / "absent", {"backend/core_bit.py": "pass\n"})
    target = repo / "backend/core_bit.py"
    for source in _PRIVATE_OR_OPTIONAL_SOURCES:
        target.write_text(source, encoding="utf-8", newline="\n")
        report = check.check(repo)
        assert not report.problems, f"{source!r}: {details(report)}"
        assert report.counts["withheld_targets"] >= 1, source
    present = check.check(build(tmp_path / "with", {"backend/core_bit.py": "def later():\n    from backend.mcp import registyr\n",
                                                    "backend/mcp/__init__.py": "", "backend/mcp/registry.py": "X = 1\n"}))
    assert found(present) == [("missing_name", "backend/core_bit.py")], details(present)


def test_a_withheld_helper_is_excused_only_while_its_file_is_absent(tmp_path):
    line = "def f():\n    from scripts import export_oss\n"
    absent = check.check(build(tmp_path / "a", {"scripts/tool_bit.py": line}))
    assert not absent.problems and absent.counts["withheld_targets"] == 1, details(absent)
    there = check.check(build(tmp_path / "b", {"scripts/tool_bit.py": "def f():\n    from scripts.export_oss import Nope\n", "scripts/export_oss.py": "X = 1\n"}))
    assert found(there) == [("missing_name", "scripts/tool_bit.py")], details(there)
