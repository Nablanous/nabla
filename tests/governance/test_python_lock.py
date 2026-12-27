"""`uv.lock` 이 pyproject 와 맞는가(D145) — 설치본의 런타임 층은 이 잠금 그대로 깔린다.

uv 없이 tomllib 로만 잰다(CI 의 테스트 잡에는 uv 가 없다). 잠금은 `uv lock` 으로 만들고, 설치본 빌드는 `uv export --locked`
로 읽어 잠금이 pyproject 와 어긋나면 실패한다 — 여기서는 그 어긋남을 테스트 단계에서 먼저 본다.
"""
from __future__ import annotations

import tomllib

from packaging.markers import Marker
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version

from _paths import REPO_ROOT


def _project() -> dict:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def _lock() -> dict:
    return tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))


def _root(lock: dict) -> dict:
    roots = [p for p in lock["package"] if p["name"] == "nabla"]
    assert len(roots) == 1, "잠금에 nabla 루트가 하나여야 한다"
    return roots[0]


def _key(name: str, extras, specifier: str, marker: str | None) -> tuple:
    return (name.lower().replace("_", "-"), tuple(sorted(extras or ())), SpecifierSet(specifier or ""),
            str(Marker(marker)) if marker else "")


def test_lock_root_version_matches_pyproject():
    assert _root(_lock())["version"] == _project()["version"]


def test_lock_requires_dist_matches_pyproject_dependencies():
    project = set()
    for spec in _project()["dependencies"]:
        r = Requirement(spec)
        project.add(_key(r.name, r.extras, str(r.specifier), str(r.marker) if r.marker else None))
    locked = {_key(d["name"], d.get("extras"), d.get("specifier", ""), d.get("marker"))
              for d in _root(_lock())["metadata"]["requires-dist"]}
    assert project == locked, f"pyproject 에만: {project - locked} / 잠금에만: {locked - project} — `uv lock` 을 다시 돌려라"


def test_every_locked_version_satisfies_its_range():
    lock = _lock()
    versions: dict[str, list[str]] = {}
    for p in lock["package"]:
        versions.setdefault(p["name"].lower(), []).append(p["version"])
    bad = []
    for d in _root(lock)["metadata"]["requires-dist"]:
        spec = SpecifierSet(d.get("specifier", ""))
        for v in versions.get(d["name"].lower(), []):
            if Version(v) not in spec:
                bad.append(f"{d['name']} {v} !{spec}")
    assert not bad, f"잠금의 판이 범위를 벗어났다: {bad}"
