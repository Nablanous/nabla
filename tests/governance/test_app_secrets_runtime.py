"""설치본이 앱 토큰 저장소(`backend/app_secrets.py`)의 키링을 싣는가 — `keyring` 과 그 Windows 백엔드(`pywin32-ctypes`).

설치본의 런타임 층은 그 커밋의 `uv.lock` 을 `uv export --locked --no-dev` 로 뽑아 해시 검증으로 깐다(`desktop/scripts/stage-runtime.mjs`,
D145). 그래서 잠금 그래프에서 Windows 의 설치 목록을 다시 풀어 키링 묶음이 드는지 잰다 — uv 없이 tomllib 로만(CI 의 시험 잡에는 uv
가 없다, `test_python_lock.py` 와 같은 까닭). 하나라도 빠지면 설치본에서는 `app_secrets` 가 백엔드를 못 골라 모든 로그인 앱이
`Secure storage is not available on this computer` 로 막힌다 — 개발 체크아웃에서는 보이지 않는 고장이다.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib

import pytest
from packaging.markers import Marker

from _paths import REPO_ROOT

# 키링 묶음 — keyring 과 그 Windows 백엔드, 그리고 Windows 에서 keyring 이 읽는 것들(25.7 기준).
_KEYRING_ON_WINDOWS = {"keyring", "pywin32-ctypes", "jaraco-classes", "jaraco-context", "jaraco-functools", "more-itertools"}


def _lock() -> dict:
    return tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _bundled_python() -> str:
    return json.loads((REPO_ROOT / "desktop" / "runtime.json").read_text(encoding="utf-8"))["python"]["version"]


def _windows_env(extra: str | None = None) -> dict:
    """설치본이 도는 자리(Windows · 번들 CPython)의 표지 — 잠금의 표지를 이 값으로 푼다."""
    version = _bundled_python()
    env = {"sys_platform": "win32", "platform_system": "Windows", "os_name": "nt", "platform_machine": "AMD64",
           "implementation_name": "cpython", "platform_python_implementation": "CPython",
           "python_version": ".".join(version.split(".")[:2]), "python_full_version": version}
    if extra is not None:
        env["extra"] = extra
    return env


def _windows_closure() -> set[str]:
    """잠금 그래프에서 `nabla` 의 런타임 의존성을 Windows 표지로 따라간 집합 — `uv export --no-dev` 를 Windows 에서 깐 것과 같다."""
    packages = {_norm(p["name"]): p for p in _lock()["package"]}
    seen: set[str] = set()
    todo = ["nabla"]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        for dep in packages[name].get("dependencies", []):
            marker = dep.get("marker")
            if marker and not Marker(marker).evaluate(_windows_env()):
                continue
            todo.append(_norm(dep["name"]))
            # extras 가 붙은 의존성(`uvicorn[standard]` 따위)은 그 extra 의 의존성까지 따라간다.
            for extra in dep.get("extra", []):
                for item in packages[_norm(dep["name"])].get("optional-dependencies", {}).get(extra, []):
                    item_marker = item.get("marker")
                    if item_marker and not Marker(item_marker).evaluate(_windows_env(extra)):
                        continue
                    todo.append(_norm(item["name"]))
    seen.discard("nabla")
    return seen


def test_the_lock_root_requires_keyring_on_every_platform():
    root = next(p for p in _lock()["package"] if p["name"] == "nabla")
    entries = [d for d in root["metadata"]["requires-dist"] if _norm(d["name"]) == "keyring"]
    assert len(entries) == 1, "pyproject.toml 의 dependencies 에 keyring 이 한 줄 있어야 한다 — `uv lock` 을 다시 돌려라"
    assert not entries[0].get("marker"), "keyring 에 플랫폼 표지를 달면 어떤 설치본에서는 앱 토큰 저장소가 빠진다"


def test_the_windows_install_set_carries_keyring_and_its_windows_backend():
    closure = _windows_closure()
    missing = _KEYRING_ON_WINDOWS - closure
    assert not missing, f"Windows 설치본의 런타임 층에 빠진 키링 묶음: {sorted(missing)}"
    # 리눅스 전용(Secret Service)은 Windows 설치본에 실리지 않는다 — 표지가 그대로 걸러 내는지 본다.
    assert not {"secretstorage", "jeepney"} & closure


def test_the_keyring_set_installs_from_hashed_wheels():
    """설치는 `--require-hashes --no-deps` 다 — 잠금의 각 판에 해시 달린 순수 파이썬 휠이 있어야 빌드 기계에서 무엇도 짓지 않는다."""
    packages = {_norm(p["name"]): p for p in _lock()["package"]}
    for name in sorted(_KEYRING_ON_WINDOWS):
        wheels = packages[name].get("wheels", [])
        assert any(w["url"].endswith("-py3-none-any.whl") and w.get("hash", "").startswith("sha256:") for w in wheels), name


def test_the_runtime_builder_keeps_locked_dependencies_and_only_strips_unused_parts():
    source = (REPO_ROOT / "desktop" / "scripts" / "stage-runtime.mjs").read_text(encoding="utf-8")
    export = re.search(r"const EXPORT_ARGS = \[([^\]]*)\]", source)
    strip = re.search(r"const STRIP = \[([^\]]*)\]", source, re.S)
    assert export and strip, "stage-runtime.mjs 의 EXPORT_ARGS · STRIP 를 못 찾았다 — 이 시험의 읽기를 고쳐라"
    args = re.findall(r"'([^']*)'", export.group(1))
    assert args[:1] == ["export"] and "--locked" in args and "--no-dev" in args
    assert not {"--no-deps", "--only-dev", "--only-group", "--no-default-groups", "--package"} & set(args), args
    stripped = re.findall(r"'([^']*)'", strip.group(1))
    assert stripped, "STRIP 목록이 비었다 — 읽기가 틀렸다"
    site_paths = {p.replace("\\", "/").lower() for p in stripped}
    assert {p for p in site_paths if p.startswith("lib/site-packages")} == {
        "lib/site-packages/sqlalchemy/dialects/mysql",
        "lib/site-packages/sqlalchemy/dialects/mssql",
        "lib/site-packages/sqlalchemy/dialects/oracle",
        "lib/site-packages/sqlalchemy/testing",
        "lib/site-packages/httpx/_main.py",          # httpx 의 명령줄 도구 - httpx 가 없이도 돈다(아래 시험)
    }


def test_httpx_works_without_its_command_line_tool(tmp_path):
    """설치본에는 `httpx/_main.py` 가 없다(D781) - httpx 가 그 파일이 없을 때 스스로 건너뛰는지 잰다. 잠근 판이 바뀌어 건너뛰지 않으면 앱이 뜨지 않는다."""
    import httpx

    code = ("import sys\n"
            "class Hidden:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'httpx._main': raise ModuleNotFoundError(\"No module named 'httpx._main'\", name=name)\n"
            "sys.meta_path.insert(0, Hidden())\n"
            "import httpx\n"
            "assert 'rich' not in sys.modules and 'click' not in sys.modules\n"
            "print(httpx.Client().build_request('GET', 'http://127.0.0.1/').url)\n")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tmp_path)
    assert done.returncode == 0, f"httpx {httpx.__version__}: {done.stderr}"
    assert done.stdout.strip() == "http://127.0.0.1/"


def test_the_app_layer_ships_the_app_secrets_module():
    hygiene = json.loads((REPO_ROOT / "desktop" / "release-hygiene.json").read_text(encoding="utf-8"))
    assert "backend" in hygiene["app_layer"]
    assert (REPO_ROOT / "backend" / "app_secrets.py").is_file()


@pytest.mark.skipif(sys.platform != "win32", reason="the Credential Manager backend exists only on Windows")
def test_the_windows_backend_is_viable_in_this_environment():
    """CI 의 Windows 러너도 설치본과 같은 잠금을 깐다 — 여기서 백엔드가 서면 설치본에서도 선다. 저장소는 읽지도 쓰지도 않는다."""
    from keyring.backends import Windows
    from win32ctypes.pywin32 import win32cred

    assert not Windows.missing_deps, "pywin32-ctypes 를 못 읽었다 — keyring 의 Windows 백엔드가 서지 않는다"
    assert Windows.WinVaultKeyring.priority == 5
    assert win32cred.CRED_PERSIST_LOCAL_MACHINE == 2
