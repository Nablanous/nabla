"""Nabla 가 띄운 에이전트 세션의 기억 열쇠(D175).

에이전트에게 API 토큰을 주지 않는다(자식 환경에서 `NABLA_API_TOKEN` 을 벗긴다 — AGENTS.md). 그래서 노드의 기억 도구는 — `nabla mcp` 다리든,
서버가 바로 답하든(`TOOLS_PATH`, D853) — 토큰 대신 이 열쇠로 `/api/memory` 만 부른다. 열쇠는 발급할 때의 문맥 — 에이전트 · 묶인 과제 · 세션 ·
run — 에 묶이고, 서버는 그 문맥으로 호출자(`Caller`)를 짓는다. 다리가 주장하는 값은 받지 않는다. D160 의 노드 승인 키(`backend/approvals.py`)와
같은 모양이다: 서버 프로세스의 메모리에만 있고, run 이 끝나면 걷고, 서버가 다시 뜨면 모두 사라진다.

열쇠가 run 보다 오래 살지 않게(교차 검토 P0-3): run 을 걷으면 그 (run, epoch) 는 "닫힘" 으로 남아 늦게 도착한 발급 요청도 거절된다(발급 중
취소된 CLI run). epoch 는 러너 인스턴스마다 새로 짓는 값이다 — `nabla resume` 은 같은 run id 로 다시 돌므로 run id 하나로 닫으면 하루 안에
재개한 run 의 노드가 기억 도구를 잃는다. 회수 요청이 끝내 닿지 않아도 열쇠마다 수명 상한(`MAX_AGE`)이 있다.

열쇠마다 접근 수준(`access`)이 있다 — `read` 열쇠로는 서버가 쓰기 · 잊기를 거절한다(`api.caller_for` · 저장소). 러너는 노드의 허락받은
권한이 plan(읽기 전용)이면 `read` 로 발급한다(2026-10-13 제품 결정 — 그 매핑은 `access_for_permission` 한 곳이라 나중에 설정으로 바꿀 수
있다). 다리는 같은 표지(`ACCESS_ENV`)를 보고 도구 목록에서 쓰기 도구를 숨긴다 — 표지는 화면의 편의이고 경계는 서버다.

이 열쇠는 #37 §5.1 의 "에이전트 세션 토큰" 의 좁은 앞판이다 — 그것이 들어오면 이 자리를 맡는다.
"""
from __future__ import annotations

import logging
import os
import secrets
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

HEADER = "x-nabla-memory-key"
ENV = "NABLA_MEMORY_KEY"
#: 노드에 붙는 MCP 서버의 이름 — claude 에서 도구는 `mcp__nabla-memory__memory_write` 꼴이 된다. 사용자가 자기 설정에 `nabla` 라는
#: 이름으로 연결 모드 다리를 붙여 두었을 수 있어(상속 모드는 사용자 설정에 더해진다) 그 이름과 겹치지 않게 따로 짓는다
SERVER_NAME = "nabla-memory"
READ_TOOLS = ("memory_search", "memory_read", "chat_thread", "session_info",
              "session_agents", "session_teams", "session_tasks", "session_delegate",
              "session_network_team", "session_network_send", "session_network_inbox", "session_network_status")
TOOL_NAMES = (*READ_TOOLS, "memory_write", "memory_forget")
ACCESS_LEVELS = ("read", "write")
#: 다리 프로세스에 읽기 전용을 알리는 env — `read` 이면 다리가 쓰기 도구를 목록에서 뺀다(거절은 서버가 한다)
ACCESS_ENV = "NABLA_MEMORY_ACCESS"
#: 열쇠 하나의 수명 상한 — run 이 끝날 때 걷는 것이 원칙이고 이것은 회수가 닿지 않았을 때의 바닥이다. 하루보다 긴 run 의 노드는 그 뒤
#: 기억 도구를 잃는다(꾸러미는 그대로)
MAX_AGE = 24 * 3600.0
#: 닫힌 run 을 기억하는 시간 — 그 안에 도착한 같은 run 의 발급은 거절된다
CLOSED_FOR = 24 * 3600.0
#: 다리의 진입 파일 — 격리 모드(`-I`) 인터프리터에 절대 경로로 넘긴다(까닭은 그 파일의 머리)
BRIDGE = Path(__file__).resolve().with_name("bridge.py")
#: 서버가 같은 도구를 HTTP 로 바로 내놓는 자리(D853, `mcp/session_transport.py`) — 이 주소에 붙는 CLI 는 다리를 띄우지 않는다
TOOLS_PATH = "/api/memory/session/mcp"
_log = logging.getLogger("nabla.memory")


def access_for_permission(permission: Optional[str]) -> str:
    """노드의 허락받은 권한(`permissions.granted`) → 기억 열쇠의 접근 수준. plan(읽기 전용) 노드는 기억도 읽기만 한다(2026-10-13 제품
    결정 — 기본값). 조사 모드(`research`, D400)도 읽기 전용이라 같다. 다른 매핑이 필요해지면(설정) 여기 한 곳을 바꾼다."""
    return "read" if permission in ("plan", "research") else "write"


def tools_for(access: Optional[str]) -> tuple[str, ...]:
    """그 접근 수준으로 부를 수 있는 기억 도구."""
    return READ_TOOLS if access == "read" else TOOL_NAMES


def bridge_access(spec: Optional[dict[str, Any]]) -> str:
    """러너가 노드에 얹은 다리(`bridge_server` 의 꼴)의 접근 수준 — 어댑터가 도구 허락 목록을 그것에 맞춘다."""
    return "read" if ((spec or {}).get("env") or {}).get(ACCESS_ENV) == "read" else "write"


def bridge_server(key: str, api_base: str, *, access: str = "write") -> dict[str, Any]:
    """노드에 붙일 stdio MCP 서버 — 이 서버의 인터프리터로 `python -I <BRIDGE> --agent-session --server <api_base>`.

    인터프리터와 패키지는 Nabla 의 것이다(에이전트의 격리 홈과 무관). 벤더 CLI 는 다리를 노드의 작업 폴더에서 띄우므로 `-m` 으로 띄우면
    그 폴더의 `backend` 패키지가 Nabla 의 것을 가린다 — 그래서 격리 모드로 진입 파일을 절대 경로로 띄우고 그 파일이 Nabla 의 뿌리를 경로
    맨 앞에 박는다(`bridge.py`, 교차 검토 Codex P1-1). 격리 모드는 `PYTHON*` env 를 읽지 않으므로 `PYTHONPATH` 는 싣지 않는다.
    열쇠는 env 로만 간다. API 토큰 · DB URL 은 싣지 않는다 — 이 다리는 열쇠 하나로 `/api/memory` 만 부른다. 읽기 전용 열쇠면 그 표지도
    env 로 간다(`ACCESS_ENV`).
    """
    from backend import storage

    env = {"NABLA_ROOT": str(storage.root()), ENV: key}
    if access == "read":
        env[ACCESS_ENV] = "read"
    return {"command": sys.executable,
            "args": ["-I", str(BRIDGE), "--agent-session", "--server", api_base],
            "env": env}


def tools_url(store: Any, api_base: str) -> Optional[str]:
    """열쇠를 낸 서버가 기억 도구를 HTTP 로 내놓는 주소(D853). 그 서버가 그렇다고 하지 않았거나(`nabla run` 이 부른 옛 서버) 이 PC 의 평문 HTTP 주소가 아니면 None 이다 —
    그때는 다리(`bridge_server`)로 붙인다."""
    from backend.self_address import loopback_origin

    base = loopback_origin(api_base) if getattr(store, "serves_tools", False) else None
    return base + TOOLS_PATH if base and base.startswith("http://") else None


class MemoryKeyClient:
    """CLI 로 도는 run(`nabla run`)의 열쇠 발급 — 서버의 `POST /api/memory/keys` 를 토큰으로 부른다. 서버가 없으면 None(그 노드는 기억
    도구 없이 돈다 — 꾸러미는 러너가 DB 에서 직접 지어 그대로 실린다)."""

    #: 서버가 열쇠와 함께 "도구를 HTTP 로 내놓는다" 고 답했는가 — 먼저 떠 있던 옛 서버는 그 칸이 없다
    serves_tools = False

    def __init__(self, base_url: Optional[str] = None, *, transport: Any = None):
        self.base_url = (base_url or os.environ.get("NABLA_API_BASE") or "http://127.0.0.1:8000").rstrip("/")
        self.transport = transport

    def _post(self, path: str, body: dict[str, Any]) -> Optional[dict[str, Any]]:
        import httpx

        from backend import api_auth, loopback_peer

        try:
            with httpx.Client(base_url=self.base_url, transport=self.transport, timeout=5, trust_env=False,
                              verify=loopback_peer.verify_for_url(self.base_url, trust_env=False),
                              headers={"Authorization": "Bearer " + api_auth.read_token()}) as client:
                res = client.post(path, json=body)
                res.raise_for_status()
                return res.json()
        except Exception as exc:  # noqa: BLE001 — 서버가 없으면 기억 도구 없이 돈다
            _log.info("memory key request skipped: %s", type(exc).__name__)
            return None

    def issue(self, **context: Any) -> Optional[str]:
        out = self._post("/api/memory/keys", context)
        self.serves_tools = (out or {}).get("tools") == TOOLS_PATH
        key = (out or {}).get("key")
        return key if isinstance(key, str) and key else None

    def revoke_run(self, run_id: str, *, epoch: Optional[str] = None) -> Optional[int]:
        """걷은 수, 서버에 닿지 못했으면 None(러너가 다시 시도한다)."""
        body = {"run_id": run_id, **({"epoch": epoch} if epoch else {})}
        out = self._post("/api/memory/keys/revoke", body)
        return None if out is None else int(out.get("revoked") or 0)


class MemoryKeys:
    serves_tools = True             # 열쇠를 낸 이 서버가 그 라우트도 갖는다

    def __init__(self, *, clock: Optional[Callable[[], float]] = None) -> None:
        self._keys: dict[str, dict[str, Any]] = {}
        self._closed: dict[tuple[str, Optional[str]], float] = {}
        self._lock = threading.Lock()
        self._clock = clock or time.monotonic

    def issue(self, *, run_id: Optional[str], agent_id: Optional[str], task_ids: list[str],
              session_id: Optional[str], owner_id: Optional[str] = None, node: Optional[str] = None,
              epoch: Optional[str] = None, access: str = "write", project_key: Optional[str] = None,
              owner_agent_id: Optional[str] = None, workspace: Optional[str] = None) -> Optional[str]:
        """새 열쇠, 그 (run, epoch) 가 이미 닫혔으면 None — 걷은 뒤에 도착한 발급(취소된 CLI run 의 늦은 요청)이 열쇠를 남기지 않는다.
        문맥은 그 열쇠로 쓰는 기억의 출처가 되므로 표의 열에 들어가는 값만 받는다(형식이 틀리면 `MemoryInvalid` — 교차 검토 Kimi P2-1).
        `access` 는 `read` · `write` 하나다 — `read` 열쇠로는 서버가 쓰기 · 잊기를 거절한다. `project_key` 는 그 run 이 도는 프로젝트다 — 공유 범위(Pro)의
        묶임은 부를 때마다 이 값으로 조직의 배정을 다시 재어 정한다(배정을 풀면 다음 호출부터 닫힌다)."""
        from backend.memory.models import (TASK_FORMS, MemoryInvalid, check_agent, check_owner_agent_id, check_owner_id, check_project_key,
                                           check_run_id, check_session_id, valid_task_id)

        run_id, agent_id, session_id = check_run_id(run_id), check_agent(agent_id), check_session_id(session_id)
        owner_id, project_key = check_owner_id(owner_id), check_project_key(project_key)
        owner_agent_id = check_owner_agent_id(owner_agent_id)
        if not all(valid_task_id(t) for t in task_ids if t):
            raise MemoryInvalid("Each of task_ids must be " + TASK_FORMS)
        # node 는 기억 표의 열이 아니라 열쇠의 메타데이터다 — 길이를 묶지 않는다. 중첩 팀의 노드 id(`<상위>.<하위>.<내부>`)는 160자를
        # 넘을 수 있고, 묶으면 그 노드가 기억 도구를 조용히 잃었다(교차 검토 Codex 8차 R8-P2-1)
        if node is not None and not isinstance(node, str):
            raise MemoryInvalid("node must be a node id")
        if access not in ACCESS_LEVELS:
            raise MemoryInvalid("access must be read or write")
        if workspace is not None and (not isinstance(workspace, str) or len(workspace) > 4096 or any(ch in workspace for ch in ("\x00", "\n", "\r"))):
            raise MemoryInvalid("workspace must be a valid folder path")
        clean_workspace = workspace.strip() if isinstance(workspace, str) and workspace.strip() else None
        key = secrets.token_urlsafe(32)
        now = self._clock()
        with self._lock:
            self._prune(now)
            if run_id and (run_id, epoch) in self._closed:
                return None
            self._keys[key] = {"run_id": run_id, "agent_id": agent_id, "owner_agent_id": owner_agent_id,
                               "task_ids": sorted({t for t in task_ids if t}),
                               "session_id": session_id, "owner_id": owner_id, "node": node, "epoch": epoch,
                               "access": access, "project_key": project_key, "workspace": clean_workspace, "issued": now}
        return key

    def context(self, key: str) -> Optional[dict[str, Any]]:
        if not key:
            return None
        now = self._clock()
        with self._lock:
            ctx = self._keys.get(key)
            if ctx is None:
                return None
            if now - ctx["issued"] > MAX_AGE:
                self._keys.pop(key, None)
                return None
            return {k: v for k, v in ctx.items() if k != "issued"}

    def revoke(self, key: str) -> bool:
        with self._lock:
            return self._keys.pop(key, None) is not None

    def revoke_run(self, run_id: str, *, epoch: Optional[str] = None) -> int:
        """그 run 의 열쇠를 걷고 (run, epoch) 를 닫는다(늦은 발급 거절). epoch 가 없으면 그 run 의 열쇠를 epoch 와 상관없이 모두 걷는다
        (서버가 띄운 run 의 마무리) — 닫히는 것은 epoch 없는 발급뿐이라 같은 run id 의 재개는 새 epoch 로 열쇠를 받는다."""
        now = self._clock()
        with self._lock:
            self._closed[(run_id, epoch)] = now
            gone = [k for k, ctx in self._keys.items()
                    if ctx.get("run_id") == run_id and (epoch is None or ctx.get("epoch") == epoch)]
            for k in gone:
                self._keys.pop(k, None)
            return len(gone)

    def _prune(self, now: float) -> None:
        for k, ctx in list(self._keys.items()):
            if now - ctx["issued"] > MAX_AGE:
                self._keys.pop(k, None)
        for closed, at in list(self._closed.items()):
            if now - at > CLOSED_FOR:
                self._closed.pop(closed, None)
