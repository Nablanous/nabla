"""휠에는 파이썬 파일만 저절로 실린다 - 코드가 읽는 `backend/` 아래의 JSON 과 안내서(`backend/guides/` 의 글), 코딩 에이전트를 띄울 때 붙이는 설정(`backend/harness_patches/`)은 `pyproject.toml` 의 package-data 가 이름으로 실어야 한다.
빠지면 설치본이 그 파일을 import 때 읽는 모듈(`mcp_oauth` 의 믿는 되돌림 주소, D578)에서 멈추거나, 채팅이 안내서를 찾지 못한다(D807). 편집 설치(`pip install -e .`)의 CI 는 이것을 보지 못한다.
꾸러미 자체는 `[tool.setuptools.packages.find]` 가 찾고, 찾은 것이 `__init__.py` 폴더 전부인지도 여기서 잰다."""
from __future__ import annotations

import fnmatch
import subprocess
import tomllib

from _paths import REPO_ROOT


def test_every_file_the_backend_reads_ships_in_the_wheel():
    rules = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]["package-data"]
    tracked = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files", "-z", "--", "backend"], capture_output=True, check=True).stdout.decode("utf-8").split("\0")
    packages = {name.rpartition("/")[0] for name in tracked if name.endswith("/__init__.py")}
    missing = []
    for path in sorted(name for name in tracked if name.endswith(".json") or (name.startswith("backend/guides/") and name.endswith(".md"))
                       or name.startswith("backend/harness_patches/")):
        folder = path.rpartition("/")[0]
        while folder not in packages:   # 안내서는 꾸러미가 아닌 폴더에 있다 - 규칙은 가장 가까운 꾸러미에서 잰 경로로 적는다
            folder = folder.rpartition("/")[0]
        inside = path[len(folder) + 1:]
        # setuptools 의 글롭에서 별표는 폴더를 넘지 않는다
        if not any(fnmatch.fnmatch(inside, pattern) and inside.count("/") == pattern.count("/") for pattern in rules.get(folder.replace("/", "."), ())):
            missing.append(path)
    assert missing == [], missing


def _discovered(find: dict) -> set[str]:
    """`[tool.setuptools.packages.find]` 이 찾는 꾸러미 - setuptools 의 `find_packages`(`namespaces = false`)와 같은 규칙으로 판다:
    `where` 에서 `__init__.py` 가 있고 이름에 점이 없는 폴더로만 내려가며, 점 이름이 `include` 에 맞고 `exclude` 에 안 맞으면 싣는다.
    시험 환경에 setuptools 가 있다고 기대하지 않으므로(빌드는 격리 환경에서 받는다) 그 규칙을 여기서 그대로 쓴다."""
    include, exclude = find.get("include", ["*"]), find.get("exclude", [])
    found: set[str] = set()

    def walk(folder, prefix):
        for child in sorted(folder.iterdir()):
            if not child.is_dir() or "." in child.name or not (child / "__init__.py").is_file():
                continue
            name = prefix + child.name
            if any(fnmatch.fnmatchcase(name, p) for p in include) and not any(fnmatch.fnmatchcase(name, p) for p in exclude):
                found.add(name)
            walk(child, name + ".")

    for where in find.get("where", ["."]):
        walk(REPO_ROOT / where, "")
    return found


def test_setuptools_finds_every_backend_package():
    """꾸러미 목록은 손으로 적지 않는다 - 찾은 꾸러미가 `backend/` 아래 `__init__.py` 폴더와 같아야 한다. 비공개 꾸러미가 빠진 공개판
    트리에서는 양쪽에서 같이 빠지므로 이 시험은 두 트리에서 다 선다(손으로 적은 목록은 공개판에서 설치를 세웠다)."""
    setuptools = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]
    find = setuptools["packages"]["find"]
    assert find.get("namespaces") is False, "a folder without __init__.py must not become a package"
    folders = {".".join(p.parent.relative_to(REPO_ROOT).parts) for p in (REPO_ROOT / "backend").rglob("__init__.py")
               if "__pycache__" not in p.parts}
    assert "backend" in folders
    assert _discovered(find) == folders
