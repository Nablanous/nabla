"""레포 루트 한 곳 — 테스트가 어느 깊이에 있어도 같은 값을 준다.

`Path(__file__).resolve().parents[1]` 을 파일마다 적으면 테스트를 하위 폴더로 옮기는 순간
전부 `tests/` 를 가리킨다. 그리고 **에러가 아니라 조용히 틀린다** — 없는 경로를 뒤지다
빈 목록을 얻고, 검사가 0건을 통과시킨다. 그래서 깊이를 세지 않고 마커 파일로 찾는다.

`tests/conftest.py` 가 이 폴더를 sys.path 에 넣어 주므로 하위 폴더에서도 `from _paths import …`
가 된다(pytest 는 테스트 파일 자기 폴더만 sys.path 에 넣는다).
"""
from pathlib import Path


def _find_repo_root() -> Path:
    for p in Path(__file__).resolve().parents:
        if (p / "pyproject.toml").is_file():
            return p
    raise RuntimeError("pyproject.toml 을 못 찾았다 — 레포 밖에서 테스트를 돌리고 있나")


find_repo_root = _find_repo_root
REPO_ROOT = _find_repo_root()
TESTS_ROOT = REPO_ROOT / "tests"
FIXTURES_ROOT = TESTS_ROOT / "fixtures"
GRAPHS_DIR = FIXTURES_ROOT / "graphs"
