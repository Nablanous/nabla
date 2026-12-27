"""노드의 기억 다리가 작업 폴더의 코드를 불러오지 않는가(D175, 2026-10-13 교차 검토 Codex P1-1 · Cursor 보안 검토) — DB 없이, 실제 하위 프로세스.

벤더 CLI 는 다리(`keys.bridge_server` 의 명령)를 노드의 작업 폴더에서 띄운다. 그 폴더에 미끼 `backend` 패키지와, 다리의 진입 파일이 경로를
박기 전에 쓰는 표준 모듈 이름(`runpy` · `pathlib`)의 미끼를 두고, 손대지 않은 다리 명령을 그 폴더에서 띄워 MCP `initialize` · `tools/list` 를
보낸다 — 답한 것이 Nabla 의 다리이고 미끼는 한 줄도 돌지 않았는지 잰다. 적대적인 `PYTHONPATH`(작업 폴더)도 같이 준다 — 격리 모드(`-I`)가
무시해야 한다. 두 요청은 서버를 부르지 않으므로 네트워크가 없다.

대조로, 고치기 전의 기동(`python -m backend.mcp.task_server`)은 같은 폴더의 미끼를 불러온다는 것도 잰다 — 미끼가 실제로 먹히는 꼴이어야 위
시험이 뜻이 있다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from backend.memory import keys

from _paths import REPO_ROOT
from _optional import needs

URL = "http://127.0.0.1:9"              # 부르지 않는 주소 — initialize · tools/list 는 서버에 닿지 않는다
KEY = "memkey-bridge-launch-0123456789abcdefghijklmnop"
REQUESTS = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize",
     "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "bridge-launch-test", "version": "1"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
]
DECOY_EXIT = 97


def _plant(ws: Path, modules: tuple[str, ...]) -> Path:
    """미끼 모듈 — 불리면 표지 파일에 제 모듈 이름을 남기고 끝낸다. `backend` 는 다리가 찾는 경로의 세 파일 모두다. 표지 파일을 돌려준다."""
    marker = ws / "DECOY_RAN.txt"
    body = (f"with open({str(marker)!r}, 'a', encoding='utf-8') as f:\n    f.write(__name__ + '\\n')\n"
            f"raise SystemExit({DECOY_EXIT})\n")
    for name in modules:
        files = ("backend/__init__.py", "backend/mcp/__init__.py", "backend/mcp/task_server.py") if name == "backend" else (f"{name}.py",)
        for rel in files:
            path = ws / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8", newline="\n")
    return marker


def _env(**extra: str) -> dict[str, str]:
    env = {**os.environ, **extra}
    env.pop("PYTHONSAFEPATH", None)      # 셸이 켜 두었으면 대조가 뜻을 잃는다 — 기본 파이썬의 동작으로 잰다
    return env


@pytest.mark.parametrize("access", ["write", "read"])
@needs("backend.mcp")
def test_the_bridge_ignores_a_decoy_backend_package_in_the_working_folder(tmp_path, monkeypatch, access):
    from backend import storage

    monkeypatch.setattr(storage, "root", lambda: tmp_path / "root")
    ws = tmp_path / "노드 작업 폴더"                    # 공백 · 한글이 든 작업 폴더(Windows 의 cwd 처리까지 같이 잰다)
    marker = _plant(ws, ("backend", "runpy", "pathlib"))
    spec = keys.bridge_server(KEY, URL, access=access)
    assert spec["command"] == sys.executable and spec["args"][:2] == ["-I", str(keys.BRIDGE)]
    assert keys.BRIDGE.is_absolute() and keys.BRIDGE.is_file() and "PYTHONPATH" not in spec["env"]

    proc = subprocess.run([spec["command"], *spec["args"]], cwd=ws, env=_env(**spec["env"], PYTHONPATH=str(ws)),
                          input="".join(json.dumps(r) + "\n" for r in REQUESTS).encode("utf-8"), capture_output=True, timeout=60)
    stderr = proc.stderr.decode("utf-8", "replace")
    assert not marker.exists(), "decoy ran: " + marker.read_text(encoding="utf-8")
    assert proc.returncode == 0, stderr[-2000:]
    replies = {m["id"]: m for m in (json.loads(line) for line in proc.stdout.decode("utf-8").splitlines() if line.strip())
               if "id" in m}
    assert replies[1]["result"]["serverInfo"]["name"] == "nabla"            # Nabla 의 다리(`task_server.ToolSession`)가 답했다
    assert {t["name"] for t in replies[2]["result"]["tools"]} == set(keys.tools_for(access))   # 읽기 전용 열쇠면 쓰기 도구가 없다


def test_the_module_launch_it_replaced_loads_the_decoy(tmp_path):
    """대조 — 고치기 전의 기동은 같은 폴더의 미끼를 불러왔다(파이썬은 `-m` 이면 현재 폴더를 경로 맨 앞에 둔다). PYTHONPATH 로 Nabla 의 뿌리를
    주어도 현재 폴더가 먼저다. 이것이 초록이어야 위 시험의 미끼가 진짜 공격 꼴이다."""
    ws = tmp_path / "ws"
    marker = _plant(ws, ("backend",))
    proc = subprocess.run([sys.executable, "-m", "backend.mcp.task_server", "--agent-session", "--server", URL], cwd=ws,
                          env=_env(PYTHONPATH=str(REPO_ROOT), NABLA_ROOT=str(tmp_path / "root"), **{keys.ENV: KEY}),
                          input=b"", capture_output=True, timeout=60)
    assert proc.returncode == DECOY_EXIT and marker.read_text(encoding="utf-8").split() == ["backend"]
