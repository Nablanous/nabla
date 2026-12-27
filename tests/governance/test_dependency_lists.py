"""런타임 의존성 두 목록이 같은가 — `pyproject.toml` 의 `dependencies` 와 `backend/requirements.txt`(감사 T-16).

README 는 `pip install -e .`(pyproject)를, CI 는 `requirements-dev.txt → backend/requirements.txt` 를 따른다. 둘이
갈라진 동안 pyproject 에는 pyte·pywinpty·tzdata 가 없어서 README 대로 깐 기계에서만 터미널 화면 읽기·ConPTY·usage 의
일일 창이 깨졌다 — CI 는 다른 목록을 깔아 초록이었다.
"""
from __future__ import annotations

import tomllib

from packaging.requirements import Requirement

from _paths import REPO_ROOT


def _norm(spec: str) -> tuple:
    r = Requirement(spec)
    return (r.name.lower(), tuple(sorted(r.extras)), str(r.specifier), str(r.marker or ""))


def test_pyproject_and_backend_requirements_match():
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    lines = (REPO_ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8").splitlines()
    reqs = [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith(("#", "-"))]
    a, b = {_norm(x) for x in project}, {_norm(x) for x in reqs}
    assert a == b, "pyproject 에만: %s / requirements.txt 에만: %s" % (sorted(a - b), sorted(b - a))


def test_dev_requirements_do_not_redeclare_runtime_ones():
    dev = [ln.strip() for ln in (REPO_ROOT / "requirements-dev.txt").read_text(encoding="utf-8").splitlines()
           if ln.strip() and not ln.strip().startswith(("#", "-"))]
    runtime = {Requirement(x).name.lower() for x in
               tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]}
    dup = sorted(Requirement(x).name for x in dev if Requirement(x).name.lower() in runtime)
    assert not dup, f"requirements-dev.txt 가 런타임 의존성을 다시 적었다: {dup}"


def test_requirements_dev_declares_core_test_runner_packages():
    """개발·시험 의존성은 `requirements-dev.txt` 정본에 모이고(`test_ci_parallel.py` 가 잠금 분리 잠금), pytest · pytest-asyncio · pytest-xdist 를 모두 선언한다."""
    lines = (REPO_ROOT / "requirements-dev.txt").read_text(encoding="utf-8").splitlines()
    names = {Requirement(ln.strip()).name.lower() for ln in lines if ln.strip() and not ln.strip().startswith(("#", "-"))}
    assert {"pytest", "pytest-asyncio", "pytest-xdist"} <= names


def test_starlette_state_setitem_restores_api_auth_across_monkeypatch():
    """Starlette State 의 동적 속성(`_state`)을 `setitem` 으로 덮으면 undo 뒤 원래 객체가 남는다(conftest `_hermetic_approval_storage`)."""
    import pytest
    from starlette.datastructures import State

    state = State()
    original = object()
    state.api_auth = original
    mp = pytest.MonkeyPatch()
    mp.setitem(state._state, "api_auth", object())
    assert state.api_auth is not original
    mp.undo()
    assert state.api_auth is original
