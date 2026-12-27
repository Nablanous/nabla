"""계측 스크립트(`scripts/load_bench.py`)는 인자 없이 돌려도 실제 데이터 뿌리 · 실제 계정 폴더를 읽지 않는다(D642, PR #558 교차 검토 1차 P2).

하위 프로세스에서 모든 프로필 변수(정본 표 `agent_login._PROFILE_ENV` · `accounts.store.ENV_NAMES` · `accounts.identity._ENV` 와 판독기가 따로 읽는 것)와
데이터 뿌리 · 홈을 "실제" 표지 폴더로 채운 뒤 `_isolate` 를 부르고, backend 의 판독기들이 가리키는 경로가 전부 계측의 임시 폴더 안인지 잰다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from _paths import REPO_ROOT

PROBE = r"""
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
import load_bench as b
base = Path(sys.argv[1])
b._isolate(base, {k: 0.01 for k in b.DEFAULT_DELAYS})
from backend import agent_identity, storage
from backend.accounts import identity
from backend.executor.adapters import isolation
names = sorted(b._profile_names() | {"NABLA_ROOT", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"})
print(json.dumps({
    "env": {k: os.environ.get(k) for k in names},
    "root": str(storage.root()), "home": str(Path.home()),
    "sources": {k: str(v) for k, v in agent_identity.default_sources().items()},
    "folders": [str(identity._default_folder(v)) for v in ("claude", "codex")],
    "cli_home": str(isolation.cli_home_root()),
}))
"""

# 판독기가 읽는 이름 - 정본 표에 든 것은 하위 프로세스에서 `_profile_names()` 가 다시 더한다(이 목록이 모자라도 그쪽이 잡는다)
NAMES = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "KIMI_CODE_HOME", "HERMES_HOME", "OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_DB",
         "XDG_CONFIG_HOME", "XDG_DATA_HOME", "PRIME_AGENT_CODING_AGENT_DIR", "DSH_HOME", "NABLA_CLI_HOME", "NABLA_HERMES_ROOT",
         "NABLA_USAGE_HISTORY_ROOT", "NABLA_SEED_DIR", "NABLA_ROOT", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA")


def _inside(path: str, base: Path) -> bool:
    try:
        Path(path).resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def test_the_bench_points_every_reader_into_its_temporary_folder(tmp_path):
    real, base = tmp_path / "real", tmp_path / "bench"
    real.mkdir()
    script = tmp_path / "probe.py"
    script.write_text(PROBE, encoding="utf-8")
    env = {**os.environ, **{name: str(real / name.lower()) for name in NAMES}}
    done = subprocess.run([sys.executable, str(script), str(base), str(real), str(REPO_ROOT / "scripts")], cwd=REPO_ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
    got = json.loads(done.stdout.strip().splitlines()[-1])
    leaked = {k: v for k, v in got["env"].items() if v and not _inside(v, base)}
    assert not leaked, f"profile variables still point outside the bench folder: {leaked}"
    for label in ("root", "home", "cli_home"):
        assert _inside(got[label], base), (label, got[label])
    for name, path in {**got["sources"], **{f"folder{i}": f for i, f in enumerate(got["folders"])}}.items():
        assert _inside(path, base), (name, path)
    assert not any(str(real) in json.dumps(got) for _ in [0]), "a reader still names the real folder"


def test_copied_roster_declarations_lose_outside_profile_paths(tmp_path, monkeypatch):
    import importlib.util

    spec = importlib.util.spec_from_file_location("nabla_load_bench_under_test", REPO_ROOT / "scripts" / "load_bench.py")
    load_bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(load_bench)
    roster_dir = tmp_path / "registry" / "roster"
    roster_dir.mkdir(parents=True)
    doc = {"id": "claude-2", "runtime": "cli", "account": "second", "engine": {"model_id": "claude-code",
           "env": {"CLAUDE_CONFIG_DIR": "C:/real/.claude-second", "KEEP_ME": "1"}}}
    (roster_dir / "claude-2.json").write_text(json.dumps(doc), encoding="utf-8")
    load_bench._strip_outside_profiles(tmp_path)
    after = json.loads((roster_dir / "claude-2.json").read_text(encoding="utf-8"))
    assert "account" not in after and after["engine"]["env"] == {"KEEP_ME": "1"}


LATER = r"""
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[2])
sys.path.insert(0, sys.argv[3])
from backend import agent_login
agent_login._PROFILE_ENV["later-vendor"] = ("LATER_VENDOR_HOME",)       # 표에 나중에 더해진 프로필 변수
import load_bench as b
b._isolate(Path(sys.argv[1]), {k: 0.01 for k in b.DEFAULT_DELAYS})
print(json.dumps({"later": os.environ.get("LATER_VENDOR_HOME")}))
"""


def test_a_profile_variable_added_to_a_table_later_is_cleared_too(tmp_path):
    """고정 목록에 없는 이름도 정본 표(`agent_login._PROFILE_ENV` 등)에서 읽어 지운다 - 표가 늘어도 계측이 따라간다."""
    script = tmp_path / "later.py"
    script.write_text(LATER, encoding="utf-8")
    env = {**os.environ, "LATER_VENDOR_HOME": str(tmp_path / "real-later")}
    done = subprocess.run([sys.executable, str(script), str(tmp_path / "bench"), str(REPO_ROOT), str(REPO_ROOT / "scripts")], cwd=REPO_ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
    assert json.loads(done.stdout.strip().splitlines()[-1])["later"] is None
