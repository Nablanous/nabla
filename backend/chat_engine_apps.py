"""채팅 엔진(D648)의 앱 중계(D661 2 · 3) — 엔진의 특화 에이전트 세션에 그 에이전트의 Apps 를 Nabla 쪽에서 돌려 준다.

엔진이 띄우는 프로세스에는 앱 토큰이 없다(D661 2). 오버레이(`chat_engine.overlay`)는 켜지고 연결된 앱이 있는 특화 에이전트에 중계 `nabla-apps` 를 싣는다 -
`backend/mcp/engine_launch.py --server apps`(인자는 스레드 · 에이전트 · 제어면 주소 · 연결 id · 열쇠 파일의 경로뿐, 환경은 계약 4.2 의 셋뿐)다. 중계는 이 모듈의 두 길
(`tools` · `call` - 라우트는 `chat_engine_api.py` 의 `/engine/apps/tools*`)로 도구를 나열하고 부른다. 그 뒤에서 이 모듈이 지금의 앱 다리(`python -I backend/mcp/app_bridge.py`,
선언은 `app_server.bridge_server` 가 짓는 `NABLA_APPS_*` 환경)를 (연결, 에이전트, 스레드)마다 돌린다. 그래서 토큰은 여전히 다리가 Nabla 쪽에서 키링에서 읽고, 읽기 전용 ·
네트워크 정책과 호출마다의 감사(`apps.call`)도 다리가 그대로 한다. `app_server.py` · `app_bridge.py` 는 바이트 그대로다(하드 스톱).

- **누가 닿나.** 엔진에서 돌 수 있는 특화 에이전트(`chat_engine.find` 의 줄에 거절이 없다)이고, 그 에이전트의 오버레이가 중계를 실어 준 스레드를 그 오버레이를 받아 간
  연결로만이다 - (연결, 에이전트, 스레드)의 장부(`config/engine/apps-threads.json`, `remember`)가 그 증거다. 다리는 그 에이전트 하나의 기록과 키링 항목만 읽는다
  (`NABLA_APPS_AGENT`) - 다른 에이전트의 연결은 닿지 않는다. Del · 로스터의 기본 에이전트에는 중계가 없다(기본 instance 에는 오버레이가 없다 - 계약 8).
- **접근 단은 에이전트의 상한이다**(`access_of`) - plan · research 면 읽기, 아니면 쓰기. 엔진은 오버레이를 스레드마다 담고 모드마다 담지 않으므로 그 오버레이를 받아 온
  요청의 `runtimeMode` 를 따르지 않는다(계약 4.2). 그 스레드가 Nabla 의 위임 Task 의 것(또는 그 Task 가 위임한 일)이면 그 Task 가 승인된 권한으로 더 좁힌다(`task_access` -
  상한이 edits · full 인 에이전트에 맡긴 plan · research Task 의 다리는 읽기다, R3). 네트워크는 열려 있다(엔진의 세션은 스스로 웹에 닿는다).
- **요청 도구는 켜지 않는다**(`request=False`) - 연결 요청을 쓰는 `app_requests` 의 출처 낱말에 `engine` 이 없고 그 파일은 보호 경로다(D661 2). 출처는 `{kind: "engine", thread}` 다.
- **작업 폴더.** 다리는 `{workspace}`(Filesystem 의 허락 폴더)를 장부에 적힌 그 스레드의 작업 폴더로 채운다 - 오버레이 요청의 `cwd` 다. 엔진은 오버레이를 폴더마다 담지
  않으므로 스레드가 다른 worktree 로 옮기면 다음 오버레이까지 옛 폴더다. 폴더를 모르면(절대 경로가 아니다 · 제어 문자 · 너무 길다) 그 (연결, 에이전트, 스레드)만의 빈
  스크래치 폴더다(`_scratch`). 빈 실행 폴더(`config/apps/run`)는 `{workspace}` 로 내주지 않는다 - 모든 다리가 로컬 앱을 npx 로 띄우는 자리라, 쓰기 도구가 거기 둔
  `node_modules` 가 뒤의 모든 실행(Runs · Test 포함)에서 공식 패키지를 가린다. 다리 자신은 그대로 그 폴더에서 뜬다.
- **다리의 수명 - 작은 풀이다.** (연결, 에이전트, 스레드)마다 다리 하나를 띄워 두고, 쉰 지 `IDLE_SECONDS` 가 지나면 닫고, `MAX_SESSIONS` 를 넘으면 가장 오래 쉰 것을 닫는다(모두
  바쁘면 거절 - 띄우는 중인 다리도 센다). 호출마다 띄우면 도구 목록 · 호출마다 앱이 모두 다시 뜨고(npx 의 node · Playwright 의 브라우저는 몇 초씩이다) 같은 차례 안의 호출 사이에 앱 쪽 상태(브라우저의
  열린 쪽)가 사라진다. 다리는 호출마다 연결 기록을 다시 읽으므로(끊김 · 끔 · 세대) 오래 사는 다리도 기록을 놓치지 않는다. 다리들은 이 모듈의 이벤트 루프 하나(제 스레드)에
  산다 - 라우트의 스레드가 일을 넘기고 기다린다(`_Manager.run`). 백엔드가 끝나면 모두 닫는다(`shutdown`, `atexit`) - 백엔드가 죽어도 다리는 입력이 닫혀 스스로 끝난다.
- **키링 봉인은 다리에도 간다.** 백엔드가 `PYTHON_KEYRING_BACKEND` 로 봉인돼 떴으면(개발 · 미리보기 스택, 시험) 다리도 같은 봉인으로 뜬다(`_KEYRING_ENV`) - 다리는 띄운 쪽과
  같은 키링만 읽는다.
- **엔진으로 나가는 것은 묶고 지운다(R3-660 1).** 다리의 `tools/list` 는 앱이 지은 설명 · 입력 스키마를 그대로 옮기고 지우기가 없다 - 그 목록이 이 중계로 승인 전에
  엔진과 모델에 간다. 그래서 라우트가 넘기기 전에 그 에이전트의 연결이 쥔 비밀 값 가운데 Nabla 가 알아보는 것(`app_connections.redaction_values`, 일의 앞뒤로 읽는다 -
  Custom 정의의 자격은 꼴로 고르므로 알아보지 못하는 꼴이 남는다, D661 「남은 것」)을 목록의 설명 · 스키마의 값과 호출 결과의 글 · 숫자 · 구조 결과(값과 열쇠)에서 지우고,
  이름 · 스키마 열쇠(와 `required` · `dependentRequired` · 옛 `dependencies` 의 인자 이름)에 자격이 든 도구는 뺀다. 스키마의 `enum` · `const` · `default` · `examples` 에서는 자격만
  지우고 인자 이름은 그대로 둔다(정의의 낱말을 지우면 모델이 그 인자를 보내지 못한다). 구조 글(`$ref` · `$id` · `$anchor` …)은 고쳐 쓰지 않는다 - 그대로 두거나 그 도구를 뺀다. 목록은 도구 수 · 설명 · 스키마의 깊이와 크기 · 전체 크기를 묶는다(`_tool_rows`). 비밀을 읽지 못하면 503 - 지우지 못한 것을 넘기지 않는다.
- **Custom 앱은 엔진에 가지 않는다(R7-B, D661 「R7-B 뒤」).** 정의(명령 · 인자 · env · 머리 - 사람이 쓴 것)의 자격을 꼴로 고르는 지우기가 검토를 세 번 넘지 못해,
  이 판의 중계는 베어러 토큰 · OAuth 토큰처럼 Nabla 가 값으로 쥔 자격의 앱만 넘긴다. Custom 앱의 도구는 목록에서 빼고 그 이름의 호출은 `CUSTOM_UNAVAILABLE` 로
  거절하며(`_owned`), 그 정의는 지울 값으로 읽지 않는다(`redaction_values(custom=False)`). 다리는 하드 스톱이라 그 앱에도 그대로 붙는다 - 그 도구가 이 문을
  넘지 못할 뿐이다. Runs · 팀의 다리 길은 그대로 Custom 앱을 쓴다.
- **한 요청에 예산 하나(R3-660 4).** 첫 키링 읽기 · 다리 띄우기 · 그 자리의 차례 · 다리의 발견(앱마다 붙기 + 도구 목록) · 호출이 모두 `LIST_BUDGET` · `CALL_BUDGET` 하나 안이다 - 단계마다
  따로 재면 단계마다는 상한 안인 멀쩡한 앱이 합으로 실패한다. 예산이 다하면 그 초를 말하는 `SLOW` 이고 다리에는 취소를 알린다. 띄우개(`engine_launch`)의 HTTP 상한은
  예산보다 길다.
- **판(`live_apps`).** 켜지고 연결되고 그 접근 단에서 붙을 수 있는 앱의 `[앱, 세대]` 목록 - 비밀이 없다. `chat_engine._fingerprint` 가 접어 넣어 앱이 바뀌면 엔진이 담아 둔
  오버레이를 버린다(다리는 `tools.listChanged: false` 라 오래 사는 세션은 판이 바뀌어야 새 앱을 본다).

화면 · 엔진에 가는 문장은 영어이고 값(경로 · 열쇠 · 토큰)을 되비추지 않는다.
"""
from __future__ import annotations

import asyncio
import atexit
import contextlib
import hashlib
import importlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from backend import atomic_io, chat_engine, filelock, hostpath, roster, storage
from backend.chat_engine import EngineError
from backend import optional_modules

# 다리 세션은 MCP 처리 코드다(`backend/mcp/client.py`) - 공개판에는 없다(2026-11-14 결정). 모듈 맨 위에서 부르면 MCP 없는 설치에서 이 모듈(과 이것을 부르는
# `chat_engine_api` 의 시험)이 import 부터 넘어지므로 이름으로 읽는다(D663). 없으면 자리 표시 둘이 서고, 다리를 지으려는 길(`_target`)은 503 으로 멈춘다 -
# 그 설치에는 Apps 가 없어 오버레이가 중계를 싣지 않으므로 보통은 닿지 않는다
if optional_modules.present("backend.mcp.client"):
    _client = importlib.import_module("backend.mcp.client")
    MCPError, StdioSession, _stdio_env = _client.MCPError, _client.StdioSession, _client._stdio_env
else:
    class MCPError(Exception):
        """MCP 처리 코드가 없는 설치의 자리 표시 - 다리를 띄우지 않으므로 생기지 않는다."""

    class StdioSession:
        """MCP 처리 코드가 없는 설치의 자리 표시 - 띄울 다리가 없다."""

        def __init__(self, *args: Any, **kwargs: Any):
            raise EngineError(503, "apps_unavailable", "This Nabla build has no Apps relay")

    def _stdio_env(server: Any) -> dict[str, str]:
        raise EngineError(503, "apps_unavailable", "This Nabla build has no Apps relay")


SERVER = "nabla-apps"                         # 오버레이의 서버 이름 = 다리의 이름(`app_server.SERVER_NAME`) - 도구는 엔진에서 `mcp__nabla-apps__<앱>__<도구>` 다
ORIGIN_KIND = "engine"
LEDGER_FILE = "apps-threads.json"
LEDGER_SCHEMA = 1
LEDGER_KEEP = 256                             # 장부에 남기는 (연결, 에이전트, 스레드) 줄 - 가장 최근 것부터
LEDGER_DAYS = 30                              # 이보다 오래 오버레이를 받지 않은 스레드는 중계에 닿지 않는다(그새 엔진이 다시 받아 가면 다시 선다)
WORKSPACE_MAX = 1024
#: 작업 폴더를 모르는 스레드의 스크래치 폴더 이름의 머리(`_scratch`) - `.` 이 들어 run id(`storage._RUN_ID_RE`)의 꼴이 아니므로 run 의 스크래치를 치우는 길과 섞이지 않는다
SCRATCH_PREFIX = "engine-apps."
IDLE_SECONDS = 600.0                          # 쉰 다리를 닫는 시간 - 사람이 Chat 에서 다음 차례를 보내는 사이를 견딘다
MAX_SESSIONS = 8                              # 한꺼번에 띄워 두는 다리의 상한(다리마다 그 에이전트의 로컬 앱 프로세스가 딸린다)
REAP_SECONDS = 30.0
START_TIMEOUT = 30.0                          # 다리를 띄우고 initialize 를 받기까지(그 요청의 예산 안에서)
# 다리 안의 단계 상한 - `app_server` 는 하드 스톱이라 값을 옮겨 적는다(`test_engine_apps_relay` 가 그 파일의 값과 맞춘다). 다리는 첫 목록 · 첫 호출에서 켜진 앱들에
# 나란히 붙고(`_sync` 의 gather) 앱 하나는 붙기(initialize · 토큰, `CONNECT_TIMEOUT` + 5초)와 도구 목록(같은 상한)을 차례로 지난다
BRIDGE_CONNECT = 30.0                         # `app_server.CONNECT_TIMEOUT`(25초) + 5초
BRIDGE_LIST = 30.0                            # 같은 상한 - 그 앱의 tools/list
BRIDGE_CALL = 120.0                           # `app_server.CALL_TIMEOUT` - 앱의 tools/call
BUDGET_MARGIN = 10.0                          # 기록 · 키링 읽기 · 프로세스 사이 왕복
#: 한 요청의 예산 하나(R3-660 4) - 다리 띄우기 · 그 자리의 차례 · 다리의 발견(앱마다 붙기 + 목록) · 호출이 모두 이 안이다. 단계마다 따로 재면 단계마다는 상한 안인데
#: 합이 중계의 상한을 넘어 멀쩡한 앱의 첫 목록이 실패한다. 넘으면 `SLOW`(그 예산의 초를 말한다)이고 다리에는 취소를 알린다
LIST_BUDGET = START_TIMEOUT + BRIDGE_CONNECT + BRIDGE_LIST + BUDGET_MARGIN                 # 100초
CALL_BUDGET = START_TIMEOUT + BRIDGE_CONNECT + BRIDGE_LIST + BRIDGE_CALL + BUDGET_MARGIN   # 220초 - 새 다리의 첫 호출은 발견까지 한다
RUN_GRACE = 5.0                               # 라우트의 스레드가 예산보다 더 기다리는 시간 - 다리의 루프가 예산 끝의 오류를 먼저 낸다(`_Manager.run`)
SHUTDOWN_TIMEOUT = 30.0
#: 다리에 물려주는 키링 자리의 이름(값은 비밀이 아니다) - 봉인(`PYTHON_KEYRING_BACKEND`)과 Linux Secret Service 의 세션 버스 · 설정 자리
_KEYRING_ENV = ("PYTHON_KEYRING_BACKEND", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME")
#: 중계의 인자로 실을 수 있는 스레드 id - 엔진 스레드 id(`chat_engine._THREAD_RE`)에서 `%` 를 뺀 꼴이다(`engine_launch.APPS_THREAD_RE` 와 같다). 엔진이 지은
#: 스레드(`thread:project:<id>:<id>`)도 들고, 셸이 풀어 읽을 글자가 없다. 이 꼴 밖의 스레드에는 중계를 싣지 않는다
RELAY_THREAD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,152}$")
_TOOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")         # 다리가 내는 도구 이름(`app_server.qualify` - `[A-Za-z0-9_-]`, 접두까지 64자 안)
_CONNECTION_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")             # 연결 id(`engine_launch` 의 `--connection-id` 와 같은 꼴)

# 화면 · 엔진에 가는 영어
CHAT_BASE = "In Chat, installed agents run without Nabla's apps"
CHAT_UNKNOWN = "Chat can't run this agent"
CHAT_LOCAL = "In Chat, an agent on a local model can't use apps yet"
CHAT_UNCHECKED = "Nabla couldn't check Chat for this agent. Reload to try again"
UNKNOWN_AGENT = "Nabla has no specialized agent with this id."
NO_SESSION = "This chat did not load this agent's apps. Start a new chat with the agent"
BUSY = "Too many chats are using apps right now. Try again in a minute"
UNREACHABLE = "Nabla could not reach this agent's apps. Try again"
NO_FOLDER = "Nabla could not make a private work folder for this agent's apps"
SLOW = "This agent's apps did not answer within {seconds} seconds. Try again"
REFUSED = "The app call was refused"
SECRETS_UNREAD = "Nabla could not read this agent's app sign-ins, so it did not pass the apps on"
CUSTOM_UNAVAILABLE = "Custom apps are not available in Chat yet."
APPS_IN_USE = "Another chat is using this agent's apps. Try again in a minute."
APP_CHANGED = "This app's connection changed while the request was running. Try again."
APP_UNAVAILABLE = "This app is not available in Chat."

# 엔진으로 나가는 도구 목록의 상한(R3-660 1) - 앱이 지은 설명 · 스키마가 엔진과 모델에 가는 길이라 크기와 꼴을 묶는다
TOOLS_MAX = 256                               # 목록의 도구 수 - 넘는 것은 뺀다(다리의 순서 그대로 앞에서부터)
DESCRIPTION_MAX = 1500                        # 다리의 설명 상한(`app_server._DESCRIPTION_MAX`)과 같다 - 지운 뒤에 다시 자른다
SCHEMA_MAX_BYTES = 65536                      # 도구 하나의 입력 스키마(JSON)
SCHEMA_DEPTH_MAX = 32
LISTING_MAX_BYTES = 2 * 1024 * 1024           # 목록 전체
RESULT_DEPTH_MAX = 64                         # 호출 결과를 훑는 깊이 - 넘는 조각은 고정 글로 바꾼다
REDACTED = "[redacted]"
SECRET_TAIL_MIN = 4                           # 다리가 자른 자리(상한의 설명 끝 · 해시 꼬리 앞의 이름)에 남은 비밀의 앞 조각은 이 길이부터 본다
_NAME_UNSAFE = re.compile(r"[^A-Za-z0-9_-]")   # 다리가 도구 이름에서 바꾸는 글자(`app_server._NAME_UNSAFE`)
#: 다리가 잘랐거나 비켜 세운 이름(`app_server.qualify` - `<앞>_<sha256 6자>`) - 잘린 자리는 `<앞>` 의 끝이다
_CUT_NAME = re.compile(r"^(.+)_[0-9a-f]{6}$")
#: 다리가 자른 이름에 남기는 앞 글자 수(`app_server.NAME_MAX - 7` - 하드 스톱이라 옮겨 적고 시험이 그 값과 맞춘다)
BRIDGE_NAME_KEEP = 40


def access_of(ceiling: Optional[str]) -> str:
    """에이전트의 권한 상한 → 다리의 접근 단(D661 2). plan · research 면 읽기다."""
    from backend import permissions

    return "read" if ceiling in permissions.READ_ONLY else "write"


def task_access(thread: Any) -> Optional[str]:
    """그 스레드가 Nabla 의 위임 Task 의 스레드(기록의 호출자 task)이거나 그 Task 가 위임한 일(비용 문이 적는 혈통 - `engine_threads.read_lineage`)이면 그 Task 가
    승인된 권한(`runner.permission` - 승인 카드가 보인 것)의 접근 단, 아니면 None(사람의 대화 - 에이전트의 상한만 건다). 기록 · 혈통이 깨졌거나 Task · 권한을 읽지 못하면
    읽기다(닫힌 쪽 - 좁히기만 한다)."""
    from backend import engine_threads, task_threads, tasks

    if not isinstance(thread, str) or not thread:
        return None
    found, record = engine_threads.admission_record(thread)
    if found == "broken" or (found == "ok" and record is None):
        return "read"
    if found == "ok":
        if record["caller"]["kind"] != "task":
            return None
        task_id = record["caller"]["key"]
    else:
        found, line = engine_threads.read_lineage(thread)
        if found == "absent":
            return None
        if found != "ok" or line is None:
            return "read"
        task_id = line["task_id"]
    permission = (task_threads.runner_of(tasks.read_task(task_id)) or {}).get("permission")
    return access_of(permission) if permission in chat_engine.CEILING_MODES else "read"


def relay_thread(thread: Any) -> bool:
    return isinstance(thread, str) and RELAY_THREAD_RE.fullmatch(thread) is not None


def _existing_app_agent_stems() -> Optional[frozenset[str]]:
    """요청 범위 안에서 `config/apps/agents/*.json` 목록을 한 번만 훑는다(D927)."""
    from backend import storage

    folder = Path(storage.root()) / "config" / "apps" / "agents"
    try:
        return frozenset(p.stem for p in folder.iterdir() if p.name.endswith(".json"))
    except FileNotFoundError:
        return frozenset()
    except OSError:
        return None


def live_apps(agent_id: str, access: str, *, catalog: Optional[dict[str, dict]] = None) -> list[list[Any]]:
    """그 에이전트의 앱 가운데 Chat 의 다리가 실을 것 - `[[앱, 세대], ...]`(앱 이름 순, 비밀 없음). 켜졌고 연결됐고(기록의 `state` - 키링은 부르지 않는다) 그 접근 단에서
    다리에 붙을 수 있는 것만이다(`app_connections.attach_problem`). 기록을 못 읽으면 빈 목록 - 앱이 없는 에이전트로 읽는다. 오버레이(중계를 싣는가)와 판(`_fingerprint`)이 읽는다."""
    from backend import app_connections, read_scope, storage

    if isinstance(agent_id, str):
        stems = read_scope.once(("chat_engine_apps.stems", str(storage.root())), _existing_app_agent_stems)
        if stems is not None and agent_id not in stems:
            return []
    try:
        record = app_connections.read(agent_id)
    except (app_connections.AppError, OSError, ValueError):
        return []
    live = [c for c in record["connections"] if c.get("enabled") is True and c.get("state") == "connected"]
    if not live:
        return []
    try:
        catalog = app_connections.catalog_index() if catalog is None else catalog
    except (OSError, ValueError, KeyError):                             # 카탈로그를 못 읽으면 다리도 앱을 못 붙인다 - 엔진의 목록(`/agents`)까지 막지 않는다
        return []
    generations = record.get("generations") if isinstance(record.get("generations"), dict) else {}
    return sorted([c["app"], int(generations.get(c["app"], 0))] for c in live
                  if app_connections.attach_problem(c, read_only=access == "read", catalog=catalog) is None)


# ── Agent Hub 의 Chat 판정(D661 1) ─────────────────────────────────────────────
def engine_index() -> Optional[dict[str, Any]]:
    """특화 에이전트 id → 엔진 목록의 줄(`chat_engine.engine_agents`, Del 은 뺀다). 목록을 짓지 못하면 None - 특화 에이전트의 Chat 판정은 `CHAT_UNCHECKED`(확인하지
    못했다)이고 Apps 화면은 그대로 선다. 닿는다고도, Chat 이 그 에이전트를 못 돌린다고도 넘겨짚지 않는다(D661 1 - 있는 그대로가 먼저다)."""
    try:
        return {item.agent_id: item for item in chat_engine.engine_agents() if item.assistant is None}
    except Exception:  # noqa: BLE001 - 엔진 목록의 고장이 Apps 화면 전체를 막지 않게
        return None


def chat_reach(doc: dict, index: Optional[dict[str, Any]], *, runs: Optional[dict] = None) -> dict[str, Any]:
    """이 에이전트의 앱이 엔진 Chat 에 닿는가 - `{reachable, reason, measured, access, delivery}`. 파일만 읽는다(키링을 부르지 않는다).

    닿는 것은 엔진에서 돌 수 있는 특화 에이전트뿐이다(`index` 의 줄에 거절이 없다 - 그 오버레이가 중계를 싣는다). 로스터의 기본 에이전트는 엔진의 기본 instance 로 돌아 오버레이가
    없다(계약 8). 거절된 특화 에이전트는 그 거절의 문장이 까닭이다(`Use in chat` 꺼짐 · 격리 · 기반 …). `index` 가 None 이면 엔진 목록을 짓지 못한 것이다(`engine_index`) -
    특화 에이전트는 `CHAT_UNCHECKED` 다. `measured` 는 그 기반 드라이버의 Chat 길을 실제 CLI 로 쟀는가(`app_delivery.CHAT`, D661 6), `access` 는 Chat 의 접근 단이다
    (`surfaces` 가 앱마다의 읽기 판정에 쓴다)."""
    from backend import app_delivery, chat_local_agents

    off = {"reachable": False, "measured": False, "access": None, "delivery": None}
    if roster.agent_class(doc) != roster.CUSTOM:
        outside = doc.get("agent_type") == "personal" or doc.get("runtime") == "external"
        return {**off, "reason": (runs or {}).get("reason") if outside and (runs or {}).get("reason") else CHAT_BASE}
    if index is None:
        return {**off, "reason": CHAT_UNCHECKED}
    item = index.get(doc.get("id"))
    if item is None:
        return {**off, "reason": CHAT_UNKNOWN}
    driver = item.summary.get("baseDriver")
    delivery = app_delivery.chat_public(app_delivery.chat_key(item.summary))
    blocked = item.structural or item.refusal
    undelivered = CHAT_LOCAL if driver == chat_local_agents.DRIVER else CHAT_UNKNOWN
    reason = str(blocked.get("message") or CHAT_UNKNOWN) if blocked else (None if delivery is not None else undelivered)
    return {"reachable": reason is None, "reason": reason, "measured": reason is None and bool(delivery and delivery["measured"]),
            "access": access_of(item.ceiling), "delivery": delivery}


def unusable_apps(doc: dict, view: dict, index: Optional[dict[str, Any]], catalog: dict[str, dict]) -> dict[str, str]:
    """이 특화 에이전트가 쓸 수 없는 카탈로그 앱과 그 까닭. Chat 에서 돌지 않는 에이전트는 Runs 로 잰다 - 팀에서는 앱을 쓴다."""
    from backend import app_connections

    chat = chat_reach(doc, index)
    place = "chat" if chat["reachable"] else "runs"
    own = {connection["app"]: connection for connection in view["connections"]}
    out: dict[str, str] = {}
    for app, row in catalog.items():
        connection = own.get(app) or {"app": app, "source": "catalog", "scopes": row.get("default_scopes") or []}
        reason = app_connections.surfaces(connection, view, chat, catalog=catalog)[place]["reason"]
        if reason is not None:
            out[app] = reason
    return out


# ── 오버레이를 받아 간 스레드의 장부 ──────────────────────────────────────────────
def _ledger_path() -> Path:
    return chat_engine.engine_dir() / LEDGER_FILE


def _workspace(cwd: Any) -> Optional[str]:
    """오버레이 요청의 `cwd` → 다리의 작업 폴더. 절대 경로 하나(제어 문자 없이 `WORKSPACE_MAX` 자까지)만 받고 아니면 None - 그 스레드는 제 스크래치 폴더를 받는다(`_scratch`)."""
    if not isinstance(cwd, str) or not cwd.strip() or len(cwd) > WORKSPACE_MAX or any(ord(char) < 32 for char in cwd):
        return None
    path = Path(cwd.strip())
    return str(path) if path.is_absolute() else None


def _scratch(connection: str, agent_id: str, thread: str) -> str:
    """작업 폴더를 모르는 스레드의 `{workspace}` - 그 (데이터 뿌리, 연결, 에이전트, 스레드)만의 빈 폴더다. 다시 불러도 같은 폴더라 그 스레드가 쓴 것이 다음 호출 · 다음 다리에
    남는다. 자리는 Nabla 의 실행이 작업 폴더 없는 노드에 주는 것과 같은 홈 밖의 이 계정 전용 스크래치 뿌리다(`hostpath.scratch_root`, D20 · D147). 빈 실행 폴더
    (`config/apps/run`)는 쓰지 않는다 - 모든 다리가 로컬 앱을 npx 로 띄우는 자리라 쓰기 도구가 거기 둔 `node_modules` 가 공식 패키지를 가린다. 데이터 뿌리의 `config` 밑도
    아니다 - 그 나무는 열쇠를 지키는 쪽(`private_paths.private_directory`)이 통째로 훑는다. 만들지 못했거나 그 이름에 링크 · 정션이 서 있으면 OSError."""
    digest = hashlib.sha256("\n".join((str(storage.root()), connection, agent_id, thread)).encode("utf-8")).hexdigest()[:16]
    folder = Path(hostpath.scratch_root()) / f"{SCRATCH_PREFIX}{digest}"
    folder.mkdir(mode=0o700, exist_ok=True)
    if hostpath._is_link(folder) or not folder.is_dir():
        raise OSError("The apps work folder is not a plain folder")
    return str(folder)


def _ledger_time(row: dict[str, Any]) -> Optional[datetime]:
    try:
        when = datetime.fromisoformat(str(row["at"]).replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    return when if when.tzinfo is not None else None


def _fresh(row: dict[str, Any], now: datetime) -> bool:
    when = _ledger_time(row)
    return when is not None and now - when <= timedelta(days=LEDGER_DAYS)


def _read_ledger(*, for_edit: bool = False) -> list[dict[str, Any]]:
    """조회는 읽히는 연결만 돌려준다. 갱신은 장부 전체를 읽은 경우와 처음 만드는 경우에만 허용한다."""
    path = _ledger_path()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if for_edit and path.is_symlink():
            raise
        return []
    except (OSError, ValueError, RecursionError):
        if for_edit:
            raise OSError("Could not read the app thread ledger") from None
        return []
    rows = doc.get("threads") if isinstance(doc, dict) and type(doc.get("schema")) is int and doc["schema"] == LEDGER_SCHEMA else None
    if not isinstance(rows, list):
        if for_edit:
            raise OSError("Unsupported app thread ledger format")
        return []
    valid = [row for row in rows if isinstance(row, dict) and isinstance(row.get("connection"), str) and _CONNECTION_RE.fullmatch(row["connection"])
             and isinstance(row.get("agent"), str) and roster._ID_RE.fullmatch(row["agent"])
             and isinstance(row.get("thread"), str) and chat_engine._THREAD_RE.fullmatch(row["thread"])
             and (row.get("workspace") is None or isinstance(row.get("workspace"), str)) and isinstance(row.get("at"), str)]
    if for_edit and (len(valid) != len(rows) or any(_ledger_time(row) is None for row in valid)):
        raise OSError("Invalid entry in the app thread ledger")
    return valid


def _ledger_key(row: dict[str, Any]) -> tuple[str, str, str]:
    return row["connection"], row["agent"], row["thread"]


def remember(connection: str, agent_id: str, thread: str, cwd: Any) -> None:
    """오버레이가 그 연결로 그 스레드에 중계를 실어 줬다 - (연결, 에이전트, 스레드)와 그 작업 폴더를 장부에 적는다(이미 있으면 폴더 · 시각을 새로 쓴다). 쓰기는 파일
    잠금 안의 `atomic_io` 다."""
    now = datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds").replace("+00:00", "Z")
    chat_engine._private_engine_dir()                                   # 열쇠 파일과 같은 이 계정만 여는 폴더
    path = _ledger_path()
    with filelock.exclusive(path.with_name("apps-threads.lock")):
        rows = [row for row in _read_ledger(for_edit=True) if _ledger_key(row) != (connection, agent_id, thread) and _fresh(row, now)]
        rows.append({"connection": connection, "agent": agent_id, "thread": thread, "workspace": _workspace(cwd), "at": stamp})
        atomic_io.write_json(path, {"schema": LEDGER_SCHEMA, "threads": rows[-LEDGER_KEEP:]})


def session_of(connection: str, agent_id: str, thread: str) -> Optional[dict[str, Any]]:
    """그 (연결, 에이전트, 스레드)의 장부 줄 - 그 연결로 오버레이가 중계를 실어 준 적이 없거나 `LEDGER_DAYS` 넘게 다시 받지 않았으면 None."""
    now = datetime.now(timezone.utc)
    return next((row for row in reversed(_read_ledger()) if _ledger_key(row) == (connection, agent_id, thread) and _fresh(row, now)), None)


# ── 다리 하나와의 세션 ─────────────────────────────────────────────────────────
class _Refused(MCPError):
    """다리가 JSON-RPC 오류로 답했다(읽기 전용 · 끊김 · 모르는 도구 …) - 다리의 문장은 값이 없는 고정 글이다(`app_server._refuse`)."""

    def __init__(self, message: Any):
        self.text = (message.strip()[:300] if isinstance(message, str) and message.strip() else REFUSED)
        super().__init__(self.text)


class _Slow(MCPError):
    """다리가 시간 안에 답하지 않았다 - 다리에는 취소를 알렸다."""


class _BridgeSession(StdioSession):
    """다리 하나와의 stdio 세션. `MCPSession.call_tool` 은 결과를 글로 접고 다리의 거절을 `MCP error` 글로 바꾸므로, 답을 MCP 결과의 꼴 그대로 받는 `request` 를 쓴다."""

    def _dispatch(self, msg: dict[str, Any]) -> None:
        rid, error = msg.get("id"), msg.get("error")
        if isinstance(rid, int) and isinstance(error, dict) and rid in self._pending:
            future = self._pending.pop(rid)
            if not future.done():
                future.set_exception(_Refused(error.get("message")))
            return
        super()._dispatch(msg)

    @property
    def alive(self) -> bool:
        return not self._closed and self._proc is not None and self._proc.returncode is None

    async def close(self) -> None:
        """닫고 그 하위 프로세스의 전송까지 닫는다 - 먼저 끝난 다리(죽음)는 `StdioSession.close` 가 전송을 그대로 두어, 루프가 닫힌 뒤 거둬질 때 경고가 난다."""
        proc = self._proc
        try:
            await super().close()
        finally:
            transport = getattr(proc, "_transport", None)
            if transport is not None:
                transport.close()

    async def request(self, method: str, params: dict[str, Any], *, timeout: float) -> dict[str, Any]:
        """요청 하나 → MCP 결과. 시간이 지나면 다리에 `notifications/cancelled` 를 보내(다리가 그 호출을 끊는다) `_Slow` 다."""
        rid = self._rpc_id()
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = future
        try:
            await self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        except BaseException:
            self._pending.pop(rid, None)
            raise
        try:
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            self._pending.pop(rid, None)
            with contextlib.suppress(MCPError):
                await self._notify("notifications/cancelled", {"requestId": rid, "reason": "Nabla stopped waiting"})
            raise _Slow(f"{method} did not answer") from None
        except asyncio.CancelledError:
            self._pending.pop(rid, None)
            raise


async def _quiet_close(session: Optional[StdioSession]) -> None:
    if session is not None:
        try:
            await session.close()
        except Exception:  # noqa: BLE001 - 닫는 길의 실패가 다른 다리를 막지 않게
            pass


@dataclass(frozen=True)
class _Target:
    """다리 하나의 자리 - `key` 로 풀에서 찾고 `launch` 가 다르면 다시 띄운다. 선언(`command` · `args` · `env` · `cwd`)은 라우트의 스레드에서 짓는다(데이터 뿌리를 그때 읽는다)."""
    key: tuple[str, str, str, str]            # (데이터 뿌리, 연결, 에이전트, 스레드)
    launch: tuple[str, Optional[str]]         # (접근 단, 작업 폴더 - 라우트의 자리는 늘 폴더 하나다: 오버레이의 `cwd` 또는 그 스레드의 스크래치)
    agent: str
    thread: str
    command: str
    args: tuple[str, ...]
    env: dict[str, str] = field(hash=False, compare=False)
    cwd: str = ""


@dataclass
class _Bridge:
    session: _BridgeSession
    launch: tuple[str, Optional[str]]
    busy: int = 0
    used: float = field(default_factory=time.monotonic)

    def hold(self) -> None:
        self.busy += 1
        self.used = time.monotonic()

    def release(self) -> None:
        self.busy = max(0, self.busy - 1)
        self.used = time.monotonic()


@dataclass
class _Slot:
    """한 자리(`_Target.key`)의 차례 - 그 자리의 다리를 여닫는 일을 줄 세운다. `users` 는 잠금을 쥔 이와 기다리는 이의 수이고, 0 이 되면 풀이 그 자리를 지운다(스레드마다
    잠금이 쌓이지 않게). 모두 다리의 루프 한 스레드에서만 만지므로 세기와 지우기 사이에 끼어드는 이가 없다."""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    users: int = 0


def slow_text(seconds: float) -> str:
    return SLOW.format(seconds=f"{seconds:g}")


_monotonic = time.monotonic


@dataclass(frozen=True)
class _Budget:
    """한 요청의 예산 하나(R3-660 4) - 중계의 일(`_relay`)이 시작될 때부터 잰다: 첫 키링 읽기(지울 값) · 다리 띄우기 · 차례 · 목록 · 호출이 그 안이고 단계는
    남은 시간만 쓴다. 그 앞의 문(`_target` - 장부 · 기록 읽기)과 일 뒤의 키링 읽기는 예산 밖이다 - 띄우개의 HTTP 상한이 예산 + `RUN_GRACE` 보다 10초 넘게 길어
    그것을 덮는다(`test_the_relay_budget_mirrors_the_bridge_limits_and_the_launcher_outwaits_it`)."""
    seconds: float
    deadline: float

    @classmethod
    def start(cls, seconds: float) -> "_Budget":
        return cls(seconds, _monotonic() + seconds)

    def left(self) -> float:
        return self.deadline - _monotonic()

    def spent(self) -> bool:
        return self.left() <= 0.25                                        # 루프의 타이머는 시계 해상도만큼 일찍 깰 수 있다

    def slow(self) -> EngineError:
        return EngineError(503, "apps_unavailable", slow_text(self.seconds))


# ── 엔진으로 나가는 것을 묶고 비밀을 지운다(R3-660 1) ───────────────────────────────
# 다리는 앱이 지은 도구의 설명 · 입력 스키마를 그대로 목록에 옮기고 그 목록에는 비밀 지우기가 없다(`app_server.list_tools` - 하드 스톱이라 고치지 않는다). 그 목록이 이
# 중계로 엔진과 모델에 승인 전에 간다. 그래서 Nabla 가 엔진에 넘기는 이 자리에서 그 에이전트의 연결이 쥔 비밀 값(`app_connections.redaction_values`)을 지우고
# 크기 · 꼴을 묶는다. 값은 파싱한 글에서 지운다(JSON 글의 escape 에 기대지 않는다). 호출 결과도 같은 값으로 다시 지운다 - 다리의 결과 거르개는 짧은 값을 건너뛰고
# 구조 결과를 JSON 글로 지워 escape 된 값을 놓친다.
class _Unfit(Exception):
    """스키마가 상한을 넘었거나 열쇠에 비밀이 있다 - 그 도구를 뺀다."""


def _known_secrets(agent_id: str, *, forget: bool = False) -> "app_connections.Redactions":
    """그 에이전트의 연결이 쥔 비밀 값(글에서 지울 것 · 그 가운데 자격) - 못 읽으면 503(무엇을 지울지 모르면 아무것도 넘기지 않는다). `forget` 은 `_first_read` 만 쓴다."""
    from backend import app_connections

    try:
        return app_connections.redaction_values(agent_id, custom=False, forget=forget)          # Custom 정의는 읽지 않는다 - 그 앱은 엔진에 가지 않는다(R7-B, `_owned`)
    except (app_connections.AppError, OSError, ValueError):
        raise EngineError(503, "apps_unavailable", SECRETS_UNREAD) from None


def _scrub(text: str, secrets: frozenset[str]) -> str:
    for value in sorted(secrets, key=len, reverse=True):
        if value in text:
            text = text.replace(value, REDACTED)
    return text


def _overlap(text: str, value: str) -> int:
    """`text` 의 끝이 `value` 의 앞 조각(온전한 값보다 짧은 것)인 가장 긴 길이 - KMP 의 실패 함수로 값의 길이에 비례해 잰다(조각마다 `endswith` 를 부르면 제곱이다).
    `text` 가 짧으면 그 길이까지다."""
    head = value[:-1]
    if not head:
        return 0
    fail = [0] * len(head)
    k = 0
    for i in range(1, len(head)):
        while k and head[i] != head[k]:
            k = fail[k - 1]
        if head[i] == head[k]:
            k += 1
        fail[i] = k
    k = 0
    for char in text[-len(head):]:                                        # 끝의 `len(head)` 자만 본다 - 더 긴 겹침은 없다
        while k and char != head[k]:
            k = fail[k - 1]
        if char == head[k]:
            k += 1
    return k


def _scrub_tail(text: str, secrets: frozenset[str]) -> str:
    """글 끝에 남은 비밀의 앞 조각을 지운다 - 다리가 설명을 상한에서 자르면 비밀이 반쯤 남는다. 잘린 설명(`DESCRIPTION_MAX` 에 닿은 것)에만 부른다. 모든 값 가운데
    가장 긴 겹침을 지운다(먼저 맞은 값의 짧은 조각을 지우고 더 긴 조각의 앞을 남기지 않게, merge1 census 19). 표지를 단 글이 `DESCRIPTION_MAX` 를 넘으면 표지
    앞을 줄인다 - 뒤의 자름이 표지를 `[redac` 로 자르지 않게 한다."""
    size = max((_overlap(text, value) for value in secrets), default=0)
    if size < SECRET_TAIL_MIN:
        return text
    return text[:-size][:max(0, DESCRIPTION_MAX - len(REDACTED))] + REDACTED


def _owned(name: Any, apps: frozenset[str]) -> bool:
    """도구 이름이 그 앱들 가운데 하나의 것일 수 있는가 - 다리의 이름은 `<앱>__<도구>`(바꾸는 글자는 `_`)이고 길면 앞 `BRIDGE_NAME_KEEP` 자에 해시 꼬리를
    단다(`app_server.qualify`). 그래서 `<앱>__` 의 앞 `BRIDGE_NAME_KEEP` 자로 시작하는 이름은 그 앱의 것으로 친다 - 다른 앱의 도구가 드물게 같이 걸리는 쪽으로
    틀린다(닫힌 쪽). 목록과 호출의 허용 · 제외 문(R7-B · R8-B)이 같이 쓴다."""
    if not isinstance(name, str):
        return False
    return any(name.startswith((_NAME_UNSAFE.sub("_", app) + "__")[:BRIDGE_NAME_KEEP]) for app in apps)


def _name_leaks(name: str, credentials: frozenset[str]) -> bool:
    """도구 이름에 자격 값이 든다 - 값 전체(그대로이거나 다리가 바꾸는 글자를 `_` 로 바꾼 꼴)가 이름에 있거나, 다리가 자른 이름(`_CUT_NAME`)의 잘린 끝이 자격의
    앞 조각(`SECRET_TAIL_MIN` 자부터)이다. 이름은 호출의 길이라 지울 수 없어 그 도구를 뺀다. 창을 밀어 조각을 찾지 않는다 - 그러면 호스트의 낱말(`context7`)이 앱 id
    와 겹쳐 멀쩡한 도구가 빠진다(R3-660 1 의 재검토). 견주는 값은 자격(`Redactions.names`)뿐이다."""
    cut = _CUT_NAME.fullmatch(name)
    head = cut.group(1) if cut else None
    for value in credentials:
        for form in {value, _NAME_UNSAFE.sub("_", value)}:
            if form in name:
                return True
            if head is not None and _overlap(head, form) >= SECRET_TAIL_MIN:
                return True
    return False


#: 스키마에서 값이 글이 아니라 인자의 값 자체인 낱말(merge1 census 20) - 그 값은 자격만 지운다. 정의의 낱말(`production`)을 지우면 모델이 그 인자를 보내지 못한다
_SCHEMA_LITERALS = frozenset({"enum", "const", "default", "examples"})
#: 스키마에서 열쇠가 인자 · 정의의 이름인 낱말 - 그 밑의 열쇠는 위 낱말로 읽지 않는다(`default` 라는 인자의 스키마는 그대로 스키마다)
_SCHEMA_MAPS = frozenset({"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"})
#: 스키마에서 값이 인자의 이름(목록 · 이름별 목록)인 낱말 - 그 글은 `properties` 의 열쇠와 같이 다룬다(merge1 census 재검사 P3 - `required: ["production"]` 이
#: `["[redacted]"]` 가 되면 스키마가 제 열쇠와 어긋났다)
_SCHEMA_NAME_LISTS = frozenset({"required", "dependentRequired"})
#: 스키마의 구조 글(R6-B 7) - 그 값은 지우면 스키마가 깨진다(`#/$defs/production` 을 `#/$defs/[redacted]` 로 바꾸면 그 정의는 남고 참조만 허공을 가리킨다).
#: 그래서 고쳐 쓰지 않는다: 지울 글(`text`)이나 자격(`names`) 어느 쪽이든 들면 그 도구를 빼고, 둘 다 들지 않을 때만 그대로 둔다(R7-B N2 - 같은 문서 안의
#: 참조 · 닻을 자격으로만 보던 판은 `text` 에만 든 값을 그대로 넘겼다). 지원하는 판의 참조 · 주소(2019-09 의 `$recursiveRef`, draft-04 의 `id`)와 검사 글
#: (`pattern` · `format` - 고쳐 쓰면 그 인자의 검사가 바뀐다)도 같다(R6-B 7 의 남은 몫)
_SCHEMA_STRUCTURAL = frozenset({"$ref", "$dynamicRef", "$recursiveRef", "$id", "id", "$schema", "$anchor", "$dynamicAnchor", "pattern", "format"})
#: 옛 판의 `dependencies` - 이름별로 인자 이름 목록(`dependentRequired` 의 꼴)이거나 스키마(`dependentSchemas` 의 꼴)다
_SCHEMA_DEPENDENCIES = "dependencies"
#: 이 낱말 밑의 스키마에서 `enum` · `const` 는 인자 이름이다(`propertyNames`)
_SCHEMA_PROPERTY_NAMES = "propertyNames"


def _structural(value: str, secrets: frozenset[str], credentials: frozenset[str]) -> str:
    """스키마의 구조 글 하나(`_SCHEMA_STRUCTURAL`) - 두 집합 어디에도 든 값이 없으면 그대로, 하나라도 들면 `_Unfit`(그 도구를 뺀다). 고쳐 쓰지 않는다."""
    if any(item in value for item in secrets) or any(item in value for item in credentials):
        raise _Unfit()
    return value


def _clean(value: Any, secrets: frozenset[str], depth: int, *, limit: int, keys: str, credentials: frozenset[str] = frozenset(),
           literal: bool = False, named: bool = False, argnames: bool = False, property_names: bool = False) -> Any:
    """JSON 값 하나를 훑어 글(값 · 열쇠)의 비밀을 지운다. `keys` 가 `scrub` 이면 열쇠의 비밀도 지운다(결과 - 지운 열쇠가 겹치면 앞의 것이 남는다). `drop` 이면(스키마)
    열쇠는 인자의 이름이라 지울 수 없다 - 자격(`credentials`)이 든 열쇠는 `_Unfit` 이고 다른 열쇠는 그대로 둔다(도구 이름과 같다 - `production` 같은 정의의 낱말로
    도구를 빼지 않는다). 스키마의 `enum` · `const` · `default` · `examples` 밑(`literal`)은 인자의 값이라 자격만 지운다 - 설명 같은 글은 그대로 `secrets` 전부다.
    `named` 는 열쇠가 이름인 자리(`properties` 의 밑)다. `required` · `dependentRequired` 밑(`argnames`)의 글은 인자의 이름이라 열쇠와 같다 - 자격이 들면
    `_Unfit`, 아니면 그대로다. 숫자는 그 글(`str`)이 지울 값을 품으면 `REDACTED` 다(JSON 숫자로 되비춘 비밀, merge1 census 19). 구조 글(`$ref` · `$id` ·
    `$anchor` …)은 고쳐 쓰지 않고 그대로 두거나 그 도구를 빼고(`_structural`), 옛 판의 `dependencies` 의 이름 목록과 `propertyNames` 의 `enum` · `const` 는
    인자 이름으로 다룬다(R6-B 7 - 지운 참조가 남은 정의를 가리키지 못하게)."""
    if depth > limit:
        raise _Unfit()
    pool = credentials if literal and keys == "drop" else secrets
    if isinstance(value, str) and argnames:
        if any(credential in value for credential in credentials):
            raise _Unfit()
        return value
    if isinstance(value, str):
        return _scrub(value, pool)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        raise _Unfit()
    if isinstance(value, (int, float)):
        text = repr(value) if isinstance(value, float) else str(value)
        return REDACTED if _scrub(text, pool) != text else value
    if isinstance(value, list):
        return [_clean(item, secrets, depth + 1, limit=limit, keys=keys, credentials=credentials, literal=literal, argnames=argnames) for item in value]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise _Unfit()
            if keys == "drop":
                if any(credential in key for credential in credentials):
                    raise _Unfit()
                clean = key
            else:
                clean = _scrub(key, secrets)
            keyword = keys == "drop" and not literal and not named and not argnames
            if clean in out:
                continue
            if keyword and key in _SCHEMA_STRUCTURAL and isinstance(item, str):
                out[clean] = _structural(item, secrets, credentials)
                continue
            if keyword and key == _SCHEMA_DEPENDENCIES and isinstance(item, dict):
                out[clean] = _dependencies(item, secrets, depth + 1, limit=limit, credentials=credentials)
                continue
            names_here = property_names and key in ("enum", "const")    # `propertyNames` 의 `enum` · `const` 는 인자 이름이다
            out[clean] = _clean(item, secrets, depth + 1, limit=limit, keys=keys, credentials=credentials,
                                literal=literal or (keyword and key in _SCHEMA_LITERALS and not names_here), named=keyword and key in _SCHEMA_MAPS,
                                argnames=argnames or (keyword and (key in _SCHEMA_NAME_LISTS or names_here)),
                                property_names=keyword and key == _SCHEMA_PROPERTY_NAMES)
        return out
    raise _Unfit()


def _dependencies(value: dict, secrets: frozenset[str], depth: int, *, limit: int, credentials: frozenset[str]) -> dict:
    """옛 판의 `dependencies`(R6-B 7) - 열쇠는 인자 이름이고, 값은 인자 이름 목록(그대로 - 자격이 들면 `_Unfit`)이거나 스키마(여느 스키마처럼)다."""
    if depth > limit:
        raise _Unfit()
    out: dict[str, Any] = {}
    for name, item in value.items():
        if not isinstance(name, str) or any(credential in name for credential in credentials):
            raise _Unfit()
        if isinstance(item, list):
            out[name] = [_clean(entry, secrets, depth + 1, limit=limit, keys="drop", credentials=credentials, argnames=True) for entry in item]
        else:
            out[name] = _clean(item, secrets, depth + 1, limit=limit, keys="drop", credentials=credentials)
    return out


#: 짧아서 지우지 못하는 알아본 비밀(`Redactions.guard`, R6-B 2)이 든 도구의 설명 · 결과를 대신하는 글 - 엔진과 모델이 읽는다
GUARDED_DESCRIPTION = "Nabla left out this tool's description because it could not check it"
GUARDED_RESULT = "Nabla left out the app's answer because it could not check it"
#: 스키마의 글 칸 - `guard` 가 든 도구는 이 칸을 걷고 넘긴다(구조 칸은 그대로다)
_SCHEMA_FREE_TEXT = frozenset({"description", "title", "$comment", "examples", "default"})


def _guarded(value: Any, guard: frozenset[str]) -> bool:
    """JSON 값 안의 글(열쇠 · 값 · 숫자의 글)에 `guard` 의 값이 하나라도 드는가."""
    if not guard:
        return False
    if isinstance(value, str):
        return any(item in value for item in guard)
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        return _guarded(repr(value) if isinstance(value, float) else str(value), guard)
    if isinstance(value, list):
        return any(_guarded(item, guard) for item in value)
    if isinstance(value, dict):
        return any(_guarded(key, guard) or _guarded(item, guard) for key, item in value.items())
    return True                                                           # 모르는 꼴은 든 것으로 친다


def _bare(value: Any, *, named: bool = False) -> Any:
    """스키마에서 글 칸(`_SCHEMA_FREE_TEXT`)을 걷는다 - 이름 자리(`properties` 의 열쇠 …)와 값 · 이름 목록 · 구조 글은 그대로 둔다."""
    if isinstance(value, list):
        return [_bare(item) for item in value]
    if not isinstance(value, dict):
        return value
    out: dict[str, Any] = {}
    for key, item in value.items():
        if named:
            out[key] = _bare(item)
        elif key in _SCHEMA_FREE_TEXT:
            continue
        elif key in _SCHEMA_LITERALS or key in _SCHEMA_NAME_LISTS or key in _SCHEMA_STRUCTURAL:
            out[key] = item
        else:
            out[key] = _bare(item, named=key in _SCHEMA_MAPS or key == _SCHEMA_DEPENDENCIES)
    return out


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _call_result(raw: Any, secrets: frozenset[str] = frozenset(), guard: frozenset[str] = frozenset()) -> dict[str, Any]:
    """다리의 `tools/call` 결과 → 계약의 꼴 `{content, isError, structuredContent?}`(설계 도구의 길과 같다). 글 · 구조 결과의 값과 열쇠에서 비밀을 지운다 - 너무 깊은
    조각은 고정 글로 바꾼다(지우지 못한 것을 넘기지 않는다). 지운 뒤에도 `guard`(짧아서 지우지 못하는 알아본 비밀, R6-B 2)가 어디든 들면 결과를 통째로
    `GUARDED_RESULT` 로 바꾼다(`isError` 만 남긴다)."""
    out = _scrubbed_result(raw, secrets)
    if _guarded(out.get("content"), guard) or _guarded(out.get("structuredContent"), guard):
        return {"content": [{"type": "text", "text": GUARDED_RESULT}], "isError": out["isError"]}
    return out


def _scrubbed_result(raw: Any, secrets: frozenset[str]) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    parts = raw.get("content") if isinstance(raw.get("content"), list) else []
    content = []
    for part in parts:
        try:
            content.append(_clean(part, secrets, 0, limit=RESULT_DEPTH_MAX, keys="scrub"))
        except (_Unfit, RecursionError):
            content.append({"type": "text", "text": "Nabla left out a part of the app's answer that it could not check"})
    out: dict[str, Any] = {"content": content, "isError": bool(raw.get("isError"))}
    if "structuredContent" in raw:
        try:
            out["structuredContent"] = _clean(raw["structuredContent"], secrets, 0, limit=RESULT_DEPTH_MAX, keys="scrub")
        except (_Unfit, RecursionError):
            pass
    return out


def _tool_rows(raw: Any, secrets: frozenset[str] = frozenset(), credentials: Optional[frozenset[str]] = None,
               guard: frozenset[str] = frozenset(), *, withheld: frozenset[str] = frozenset(),
               allowed: Optional[frozenset[str]] = None) -> list[dict[str, Any]]:
    """다리의 `tools/list` → 계약의 줄 `{name, description, inputSchema}`. annotation 은 옮기지 않는다(D661 3) - 읽기 전용이라 적힌 도구는 Claude 의 plan 모드도 Codex 의
    `auto` 도 묻지 않고 돌리므로, 그 표지는 미리 허락과 같다. 다리가 그것을 싣게 되더라도 이 길이 엔진에 넘기지 않는다.

    묶음(R3-660 1): 이름은 호출 길의 꼴(`_TOOL_RE`)이고 자격(`credentials` - 주지 않으면 `secrets`)이 들어 있지 않다(`_name_leaks`) - 아니면 그 도구를 뺀다.
    설명은 비밀(`secrets`)을 지우고 `DESCRIPTION_MAX` 로 자른다 - 다리의 상한에 닿은 설명은 잘린 끝에 남은 비밀의 앞 조각도 지운다(상한보다 짧은 설명의 끝은
    다리가 자르지 않았다). 스키마는 값 · 열쇠를 훑어 값의 비밀을 지우고, 열쇠에 자격이 있거나(열쇠는 인자의 이름이라 이름처럼 자격만 본다) `SCHEMA_DEPTH_MAX` · `SCHEMA_MAX_BYTES` 를 넘으면 그 도구를 뺀다.
    도구는 `TOOLS_MAX` 개 · 목록 전체 `LISTING_MAX_BYTES` 까지다.

    `guard`(짧아서 지우지 못하는 알아본 비밀, R6-B 2): 이름에 들면 그 도구를 빼고, 지운 뒤의 설명 · 스키마에 들면 설명을 `GUARDED_DESCRIPTION` 으로 바꾸고 스키마의
    글 칸을 걷는다(`_bare`) - 걷은 뒤에도 스키마(열쇠 · `enum` · 구조 글)에 들면 그 도구를 뺀다.

    `withheld`(Custom 앱 · 이력이 넘친 앱 · 요청 중 `record_id` 나 세대가 바뀐 앱, R7-B · R8-B P1)의 도구는 통째로 뺀다(`_owned`). `allowed` 가 주어지면
    그 허용 앱에 속하는 도구만 남긴다(둘이 앞 40 자로 겹쳐도 `withheld` 가 먼저다 - 닫힌 쪽)."""
    credentials = secrets if credentials is None else credentials
    tools = raw.get("tools") if isinstance(raw, dict) else None
    rows: list[dict[str, Any]] = []
    total = 0
    for tool in tools if isinstance(tools, list) else []:
        if len(rows) >= TOOLS_MAX:
            break
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not _TOOL_RE.fullmatch(tool["name"]):
            continue
        name = tool["name"]
        if _owned(name, withheld) or (allowed is not None and not _owned(name, allowed)) or _name_leaks(name, credentials):
            continue
        try:
            schema = _clean(tool["inputSchema"], secrets, 0, limit=SCHEMA_DEPTH_MAX, keys="drop", credentials=credentials) \
                if isinstance(tool.get("inputSchema"), dict) \
                else {"type": "object"}
        except (_Unfit, RecursionError):
            continue
        if _size(schema) > SCHEMA_MAX_BYTES:
            continue
        given = str(tool.get("description") or "")
        description = _scrub(given, secrets)
        if len(given) >= DESCRIPTION_MAX:                                # 다리(또는 앞의 이 함수)가 상한에서 잘랐을 수 있다 - 잘린 끝의 앞 조각을 지운다
            description = _scrub_tail(description, secrets)
        description = description[:DESCRIPTION_MAX]                      # 지운 뒤에 자른다 - 온전한 비밀은 이미 지워졌으니 이 자름이 앞 조각을 새로 남기지 않는다
        if guard and (_guarded(name, guard) or _guarded(description, guard) or _guarded(schema, guard)):
            if _guarded(name, guard):
                continue
            description, schema = GUARDED_DESCRIPTION, _bare(schema)
            if _guarded(schema, guard):
                continue
        row = {"name": name, "description": description, "inputSchema": schema}
        total += _size(row)
        if total > LISTING_MAX_BYTES:
            break
        rows.append(row)
    return rows


class _Runtime:
    """다리들이 사는 이벤트 루프 하나와 그 스레드 - 다리의 세션은 이 루프에서만 만진다. Windows 의 하위 프로세스는 Proactor 루프가 띄운다."""

    def __init__(self) -> None:
        self.loop = asyncio.ProactorEventLoop() if os.name == "nt" else asyncio.new_event_loop()
        self.bridges: dict[tuple[str, str, str, str], _Bridge] = {}
        self.slots: dict[tuple[str, str, str, str], _Slot] = {}
        self.opening = 0                                                   # 띄우는 중인 다리 - 아직 `bridges` 에 없지만 상한(`MAX_SESSIONS`)은 센다
        self.reaper: Optional[asyncio.Task] = None
        self.thread = threading.Thread(target=self._serve, name="nabla-engine-apps", daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_forever()
        finally:
            try:                                                           # `asyncio.run` 의 끝과 같다 - 남은 과제(읽기 · 거두기)를 끊고 끝나기를 기다린 뒤 닫는다
                pending = asyncio.all_tasks(self.loop)
                for task in pending:
                    task.cancel()
                if pending:
                    self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                self.loop.run_until_complete(self.loop.shutdown_asyncgens())
            finally:
                self.loop.close()

    # ── 풀 ──
    async def _bridge(self, target: _Target, budget: _Budget) -> _Bridge:
        slot = self.slots.setdefault(target.key, _Slot())
        slot.users += 1
        try:
            async with slot.lock:
                bridge = self.bridges.get(target.key)
                if bridge is not None and (bridge.launch != target.launch or not bridge.session.alive):
                    # 상한 · 작업 폴더가 바뀌었거나 다리가 죽었다 - 다시 띄운다. 옛 다리에서 아직 도는 호출도 끊긴다(좁아진 상한을 옛 다리가 계속 쓰지 않게)
                    await self._drop(target.key)
                    bridge = None
                if bridge is None:
                    bridge = self.bridges[target.key] = _Bridge(await self._open(target, budget), target.launch)
                    if self.reaper is None or self.reaper.done():
                        self.reaper = asyncio.get_running_loop().create_task(self._reap())
                bridge.hold()
                return bridge
        finally:
            slot.users -= 1
            if slot.users == 0 and self.slots.get(target.key) is slot:
                del self.slots[target.key]

    async def _open(self, target: _Target, budget: _Budget) -> _BridgeSession:
        """다리 하나를 띄워 initialize 까지 받는다 - `START_TIMEOUT` 과 요청의 남은 예산 가운데 짧은 것 안에서다. 자리는 띄우기 전에 잡는다 - 띄워 둔 다리와 띄우는 중인
        다리를 함께 세므로, 다른 자리의 첫 호출들이 한꺼번에 와도 `MAX_SESSIONS` 를 넘지 않는다(넘으면 가장 오래 쉰 다리를 닫고, 쉬는 다리가 없으면 `busy`)."""
        while len(self.bridges) + self.opening >= MAX_SESSIONS:
            if not await self._evict():
                raise EngineError(503, "busy", BUSY)
        if budget.spent():
            raise budget.slow()
        session = _BridgeSession(SERVER, target.command, list(target.args), dict(target.env), cwd=target.cwd or None)
        self.opening += 1                                                  # 센 뒤 여기까지 기다림이 없다 - 같은 루프의 다른 첫 호출이 그 사이에 같은 자리를 세지 못한다
        try:
            await session.start()
            await session.initialize(timeout=max(0.001, min(START_TIMEOUT, budget.left())))
        except (MCPError, OSError, ValueError):
            await _quiet_close(session)
            if budget.spent():                                             # 다리가 아니라 요청의 예산이 다했다
                raise budget.slow() from None
            raise EngineError(503, "apps_unavailable", UNREACHABLE) from None
        except BaseException:
            await _quiet_close(session)
            raise
        finally:
            self.opening -= 1
        return session

    async def _drop(self, key: tuple[str, str, str, str]) -> None:
        bridge = self.bridges.pop(key, None)
        if bridge is not None:
            await _quiet_close(bridge.session)

    async def _discard(self, key: tuple[str, str, str, str], bridge: _Bridge) -> None:
        """실패한 호출의 다리를 닫는다 - 그 다리가 아직 그 자리에 있을 때만이다(그새 다른 호출이 다시 띄운 다리를 닫지 않게)."""
        if self.bridges.get(key) is bridge:
            await self._drop(key)

    async def _evict(self) -> bool:
        idle = [(bridge.used, key) for key, bridge in self.bridges.items() if bridge.busy == 0]
        if not idle:
            return False
        await self._drop(min(idle)[1])
        return True

    async def _reap(self) -> None:
        while self.bridges:
            await asyncio.sleep(REAP_SECONDS)
            now = time.monotonic()
            for key, bridge in list(self.bridges.items()):
                if bridge.busy == 0 and (now - bridge.used > IDLE_SECONDS or not bridge.session.alive):
                    await self._drop(key)

    async def retire(self, root: str, agent: str) -> None:
        """그 에이전트의 다리를 모두 닫는다 - 부르는 쪽이 그 에이전트의 하나뿐인 요청일 때만이다(`_first_read`). 그러면 모두 쉬는 다리다."""
        its = [self.bridges.pop(key) for key in list(self.bridges) if key[0] == root and key[2] == agent]
        await asyncio.gather(*(_quiet_close(bridge.session) for bridge in its))

    async def close_all(self) -> None:
        if self.reaper is not None:
            self.reaper.cancel()
            await asyncio.gather(self.reaper, return_exceptions=True)
        for key in list(self.bridges):
            await self._drop(key)

    # ── MCP ──
    async def _ask(self, bridge: _Bridge, budget: _Budget, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """다리에 요청 하나 - 요청의 남은 예산이 그 상한이다(다리 띄우기 · 차례에 쓴 시간을 뺀 것). 남은 것이 없으면 보내지 않는다."""
        if budget.spent():
            raise _Slow(f"{method} had no time left")
        return await bridge.session.request(method, params, timeout=budget.left())

    async def list_tools(self, target: _Target, budget: Optional[_Budget] = None) -> list[dict[str, Any]]:
        """도구 목록의 꼴(`_tool_rows`) - 비밀 지우기는 라우트가 그 에이전트의 값으로 한 번 더 한다(`tools`)."""
        budget = budget or _Budget.start(LIST_BUDGET)
        bridge = await self._bridge(target, budget)
        try:
            return _tool_rows(await self._ask(bridge, budget, "tools/list", {}))
        except _Slow:
            raise budget.slow() from None
        except MCPError:                                                   # 다리가 죽었거나 목록에서 내부 오류를 냈다 - 다음 호출이 다시 띄운다
            await self._discard(target.key, bridge)
            raise EngineError(503, "apps_unavailable", UNREACHABLE) from None
        finally:
            bridge.release()

    async def call_tool(self, target: _Target, name: str, arguments: dict[str, Any], budget: Optional[_Budget] = None) -> dict[str, Any]:
        budget = budget or _Budget.start(CALL_BUDGET)
        bridge = await self._bridge(target, budget)
        try:
            return _call_result(await self._ask(bridge, budget, "tools/call", {"name": name, "arguments": arguments}))
        except _Refused as exc:                                            # 다리의 거절은 모델이 읽는 도구 오류다(엔진의 세션은 이어 간다)
            return {"content": [{"type": "text", "text": exc.text}], "isError": True}
        except _Slow:
            raise budget.slow() from None
        except MCPError:
            await self._discard(target.key, bridge)
            raise EngineError(503, "apps_unavailable", UNREACHABLE) from None
        finally:
            bridge.release()


class _Manager:
    """지금의 `_Runtime` 하나를 쥔다 - 처음 쓸 때 띄우고 `shutdown` 이 닫는다(시험마다 새 루프다)."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._runtime: Optional[_Runtime] = None

    def _current(self) -> _Runtime:
        with self._guard:
            if self._runtime is None or not self._runtime.thread.is_alive():
                self._runtime = _Runtime()
            return self._runtime

    def run(self, work: Any, timeout: float, *, budget: Optional[_Budget] = None) -> Any:
        """라우트의 스레드에서 - `work(runtime)` 의 코루틴을 다리의 루프에 넘기고 끝나기를 기다린다. 시간이 지나면 그 코루틴을 끊고 `SLOW` 다(그 요청의 예산이
        있으면 그 초를 말한다 - 보통은 루프가 예산 끝에서 먼저 낸다)."""
        runtime = self._current()
        future = asyncio.run_coroutine_threadsafe(work(runtime), runtime.loop)
        try:
            return future.result(timeout)
        except TimeoutError:
            future.cancel()
            raise EngineError(503, "apps_unavailable", slow_text(budget.seconds if budget is not None else timeout)) from None

    def holds(self, root: str, agent: str) -> bool:
        """그 에이전트의 다리가 떠 있는가."""
        runtime = self._runtime
        return runtime is not None and any(key[0] == root and key[2] == agent for key in list(runtime.bridges))

    def sessions(self) -> list[tuple[str, str, str]]:
        """띄워 둔 다리의 (연결, 에이전트, 스레드) - 상태를 보는 쪽(시험 · 진단)이 읽는다."""
        runtime = self._runtime
        return sorted(key[1:] for key in list(runtime.bridges)) if runtime is not None else []

    def shutdown(self, timeout: float = SHUTDOWN_TIMEOUT) -> None:
        with self._guard:
            runtime, self._runtime = self._runtime, None
        if runtime is None or not runtime.thread.is_alive():
            return
        with contextlib.suppress(Exception):
            asyncio.run_coroutine_threadsafe(runtime.close_all(), runtime.loop).result(timeout)
        runtime.loop.call_soon_threadsafe(runtime.loop.stop)
        runtime.thread.join(timeout)


_MANAGER = _Manager()
atexit.register(_MANAGER.shutdown)


def sessions() -> list[tuple[str, str, str]]:
    return _MANAGER.sessions()


def shutdown() -> None:
    """띄워 둔 다리를 모두 닫고 루프를 멈춘다 - 백엔드가 끝날 때(`atexit`)와 시험이 부른다. 다음 호출이 새로 띄운다."""
    _MANAGER.shutdown()


# ── 중계의 두 길(계약 4.2 의 Apps relay, D661 2) ─────────────────────────────────
def _target(connection: str, agent: Any, thread: Any) -> _Target:
    """중계의 문 - 엔진 스레드 id 의 꼴, 엔진에서 돌 수 있는 특화 에이전트(거절이면 그 낱말로 403), 그 연결로 그 에이전트의 오버레이가 중계를 실어 준 스레드(장부). 다리의 선언은
    `app_server.bridge_server` 가 짓는 그대로이고(요청 도구 없음, 출처 엔진), 환경은 시스템 최소 변수(`_stdio_env`) + 그 선언 + 키링 자리다. `{workspace}` 는 늘 폴더 하나로
    채운다 - 장부의 작업 폴더, 모르면 그 스레드의 스크래치(`_scratch`). 비워 두면 다리가 제 현재 폴더(빈 실행 폴더)로 채운다."""
    from backend import app_connections

    if not optional_modules.present("backend.mcp.app_server"):
        raise EngineError(503, "apps_unavailable", "This Nabla build has no Apps relay")     # 공개판(D663) - 다리가 없다
    from backend.mcp import app_server

    if not isinstance(thread, str) or not chat_engine._THREAD_RE.fullmatch(thread):
        raise chat_engine._invalid("threadId must be the engine thread id")
    item = chat_engine.find(agent)
    if item is None or item.assistant is not None:
        raise EngineError(403, "unknown_agent", UNKNOWN_AGENT)
    if item.refusal is not None:
        raise EngineError(403, item.refusal["code"], item.refusal["message"])
    entry = session_of(connection, item.agent_id, thread)
    if entry is None:
        raise EngineError(403, "no_app_session", NO_SESSION)
    try:
        cwd = str(app_connections._run_folder())                        # 다리 자신이 뜨는 빈 폴더 - 다리가 로컬 앱을 npx 로 띄우는 자리와 같다(`{workspace}` 로는 내주지 않는다)
    except app_connections.AppError:
        raise EngineError(503, "apps_unavailable", UNREACHABLE) from None
    workspace = _workspace(entry["workspace"])                           # 장부의 폴더도 오버레이 때와 같은 꼴 검사를 다시 지난다
    if workspace is None:
        try:
            workspace = _scratch(connection, item.agent_id, thread)
        except OSError:
            raise EngineError(503, "apps_unavailable", NO_FOLDER) from None
    # 접근 단은 에이전트의 상한과, 그 스레드가 Nabla 의 위임 Task 의 것이면 그 Task 가 승인된 권한의 좁은 쪽이다(R3 - 읽기 Task 에 쓰기 도구가 실리지 않게)
    access = access_of(item.ceiling)
    if task_access(thread) == "read":
        access = "read"
    spec = app_server.bridge_server(item.agent_id, access=access, network=None, origin={"kind": ORIGIN_KIND, "thread": thread},
                                    request=False, workspace=workspace)
    env = _stdio_env({"env": spec["env"]})
    env.update({name: os.environ[name] for name in _KEYRING_ENV if os.environ.get(name)})
    root = str(storage.root())
    return _Target(key=(root, connection, item.agent_id, thread), launch=(access, workspace), agent=item.agent_id, thread=thread,
                   command=str(spec["command"]), args=tuple(str(arg) for arg in spec["args"]), env=env, cwd=cwd)


#: `_relay` 가 다리에 닿기 전에 그 요청을 거절했다(`refuse`) - 결과 자리에 선다
_REFUSED = object()


def _allowed_apps(snap: "app_connections.Redactions") -> frozenset[str]:
    """한 읽기에서 엔진 Chat 에 내놓을 수 있는 앱 id - Custom 이 아니고 넘침 표지가 없는 연결."""
    return frozenset(app for app, _ in snap.generations) - snap.custom - snap.overflow


def _stable_apps(before: "app_connections.Redactions", after: "app_connections.Redactions") -> tuple[frozenset[str], frozenset[str]]:
    """일의 앞뒤 읽기에서 `(그대로 내놓을 수 있는 앱, 뺄 앱)`.

    Custom 앱 · 이력이 넘친 앱(앞뒤 어느 읽기든)과, `record_id` 나 세대가 바뀌었거나 앞뒤 한쪽에만 있는 앱은 모두 뺀다(R8-B P1 · P2).
    `all_generations`(Custom · 지운 앱 포함)에서 나타나거나 사라지거나 세대가 바뀐 앱도 모두 빼, 요청 중 더해졌다 지워진 앱의 응답도 막는다.
    두 집합을 함께 넘겨, 앞 40 자가 겹치는 앱이 있을 때도 닫힌 쪽(뺄 앱 우선)으로 판정한다."""
    blocked = before.custom | after.custom | before.overflow | after.overflow
    before_apps = frozenset(app for app, _ in before.generations)
    after_apps = frozenset(app for app, _ in after.generations)
    before_all = frozenset(app for app, _ in before.all_generations)
    after_all = frozenset(app for app, _ in after.all_generations)
    if before.record_id != after.record_id:
        return frozenset(), blocked | before_apps | after_apps | before_all | after_all
    unchanged = frozenset(app for app, _ in (before.generations & after.generations))
    changed = (before_apps | after_apps) - unchanged
    all_changed = frozenset(app for app, _ in (before.all_generations ^ after.all_generations))
    withheld = blocked | changed | all_changed
    return unchanged - withheld, withheld


def _call_refusal(name: str, before: "app_connections.Redactions",
                  after: Optional["app_connections.Redactions"] = None) -> Optional[str]:
    """도구 호출의 거절 문장 - 없으면 None.
    - 일 앞(`after is None`): Custom · 넘침 앱이거나 앞 읽기의 허용 앱에 속하지 않는 이름은 다리에 닿기 전에 거절한다(R8-B P1 · P2).
    - 일 뒤(`after` 있음): 앞뒤 어느 쪽이든 Custom · 넘침이면 거절하고, `record_id` · 세대가 바뀌었거나 앞뒤 모두의 허용 앱에 속하지 않으면 결과를 넘기지 않는다."""
    if after is None:
        if _owned(name, before.custom):
            return CUSTOM_UNAVAILABLE
        if _owned(name, before.overflow):
            return APPS_IN_USE
        if not _owned(name, _allowed_apps(before)):
            return APP_UNAVAILABLE
        return None
    if _owned(name, before.custom | after.custom):
        return CUSTOM_UNAVAILABLE
    if _owned(name, before.overflow | after.overflow):
        return APPS_IN_USE
    allowed, withheld = _stable_apps(before, after)
    if _owned(name, withheld) or not _owned(name, allowed):
        return APP_CHANGED
    return None


class _Door:
    """한 에이전트의 중계 요청들이 지나는 문(D867) - `users` 는 지금 도는 요청 수(앞의 키링 읽기부터 뒤의 키링 읽기까지), `turn` 은 앞의 읽기를 한 번에 하나로 세운다."""

    def __init__(self) -> None:
        self.turn = threading.Lock()
        self.users = 0


_DOORS: dict[tuple[str, str], _Door] = {}
_DOORS_GUARD = threading.Lock()


@contextlib.contextmanager
def _through(root: str, agent: str) -> Iterator[_Door]:
    with _DOORS_GUARD:
        door = _DOORS.setdefault((root, agent), _Door())
        door.users += 1
    try:
        yield door
    finally:
        with _DOORS_GUARD:
            door.users -= 1
            if door.users == 0:
                del _DOORS[(root, agent)]


def _first_read(target: _Target, door: _Door, budget: _Budget, name: Optional[str]) -> "app_connections.Redactions":
    """일 앞의 지울 값 - 그 에이전트의 다리가 하나도 없으면 지난 자격의 이력을 먼저 비운다(D867). 이력은 다리가 들고 있는 도구 목록 때문에만 두기 때문이다.

    안전한 까닭: 다리는 앞의 읽기를 마친 요청만 띄우고, 그 읽기는 문의 차례(`door.turn`)를 쥔다. 그래서 차례를 쥔 요청이 하나뿐인 요청이면(`users == 1`) 다리를 쥐었거나
    띄우는 요청도, 결과를 지우기 전인 요청도 없고, 비우는 동안 생기지도 않는다.
    이미 넘친 앱의 도구를 부르거나 목록을 읽는 요청이면 쉬는 다리를 닫고 비운다 - 쉬지 않고 쓰인 에이전트도 다시 연결하지 않고 이어 간다. 다른 앱의 호출은 다리를 닫지
    않는다(로컬 앱이 연 창과 상태가 그 다리에 산다)."""
    root, agent = target.key[0], target.agent
    if not door.turn.acquire(timeout=max(0.0, budget.left())):
        raise budget.slow()
    try:
        alone = door.users == 1
        if alone and not _MANAGER.holds(root, agent):
            return _known_secrets(agent, forget=True)
        before = _known_secrets(agent)
        if alone and before.overflow and (name is None or _owned(name, before.overflow)):
            _MANAGER.run(lambda runtime: runtime.retire(root, agent), budget.left() + RUN_GRACE, budget=budget)
            return _known_secrets(agent, forget=True)
        return before
    finally:
        door.turn.release()


def _relay(target: _Target, seconds: float, work: Any, *,
           name: Optional[str] = None) -> tuple[Any, "app_connections.Redactions", "app_connections.Redactions"]:
    """예산 하나(`seconds`)로 다리의 일을 돌리고 그 결과와 일 앞뒤의 지울 비밀 값(`before`, `after`)을 낸다. 뒤는 다리가 그 요청에서 새로 고친 토큰을, 앞은 그것이
    바꾼 토큰을 담는다. 예산은 앞의 키링 읽기부터다 - 그 읽기가 예산을 다 쓰면 다리에 닿지 않고 `SLOW` 다(merge1 census 18). 부를 도구(`name`)를 앞의 값으로 거절해야
    하면 다리에 닿지 않고 결과 자리에 `_REFUSED` 를 낸다(Custom 앱 · 넘침 앱 · 앞 읽기의 허용 앱 밖의 이름, R7-B · R8-B). `name` 이 없으면 목록이다.

    다리는 한 세대 동안 처음 지은 도구 목록을 들고 있으므로, 그 세대 안에서 갈아 끼운 자격도 지운다 - 키링의 지우기 이력이 값에 든다(R6-B 1,
    `app_connections._remember_replaced`, 비우는 때는 `_first_read`). 이력이 넘친 앱(`Redactions.overflow`, 앞뒤 어느 읽기든)과 일 도중 `record_id` 나 세대가 바뀐 앱은 목록에서
    도구를 모두 빼고 호출은 거절하거나 결과를 버린다(R8-B P1)."""
    budget = _Budget.start(seconds)
    with _through(target.key[0], target.agent) as door:
        before = _first_read(target, door, budget, name)
        if name is not None and _call_refusal(name, before) is not None:
            return _REFUSED, before, before
        if budget.spent():
            raise budget.slow()
        result = _MANAGER.run(lambda runtime: work(runtime, budget), budget.left() + RUN_GRACE, budget=budget)
        return result, before, _known_secrets(target.agent)


def tools(query: Any, *, connection: str) -> dict[str, Any]:
    """`GET /apps/tools` `?agentId=&threadId=` → `{tools: [{name, description, inputSchema}]}` - 그 스레드의 다리가 낸 목록을 묶고 그 에이전트의 연결이 쥔 비밀을 지운
    것이다(이름은 `<앱>__<도구>`, `_tool_rows`). 다리 띄우기부터 목록까지가 예산 `LIST_BUDGET` 하나다."""
    query = query if isinstance(query, dict) else {}
    target = _target(connection, query.get("agentId"), query.get("threadId"))
    rows, before, after = _relay(target, LIST_BUDGET, lambda runtime, budget: runtime.list_tools(target, budget))
    secrets = before | after
    allowed, withheld = _stable_apps(before, after)
    return {"tools": _tool_rows({"tools": rows}, secrets.text, secrets.names, secrets.guard, withheld=withheld, allowed=allowed)}


def call(name: Any, body: Any, *, connection: str) -> dict[str, Any]:
    """`POST /apps/tools/{name}` `{threadId, agentId, arguments}` → MCP 의 `tools/call` 결과 `{content, isError, structuredContent?}`. 다리의 거절(읽기 전용 · 끊김 ·
    모르는 도구)은 `isError` 결과이고, 다리를 띄우지 못했거나 예산 `CALL_BUDGET`(다리 띄우기 · 첫 호출의 발견 · 호출) 안에 답이 없으면 503 이다. 결과의 글 · 구조
    결과에서 그 에이전트의 연결이 쥔 비밀을 지운다(`_call_result`)."""
    body = chat_engine._object(body)
    if set(body) - {"threadId", "agentId", "arguments"}:
        raise chat_engine._invalid("An app tool call holds threadId, agentId and arguments")
    arguments = body.get("arguments", {})
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise chat_engine._invalid("arguments must be a JSON object")
    if not isinstance(name, str) or not _TOOL_RE.fullmatch(name):
        raise chat_engine._invalid("The tool name must be one that tools/list gave")
    target = _target(connection, body.get("agentId"), body.get("threadId"))
    # 일 앞 읽기의 허용 앱(Custom · 넘침 아닌 연결)에 속하지 않으면 다리에 닿지 않고 거절한다 - 일 뒤 읽기에서 넘침 · Custom · 세대/기록 바뀜이 보이면 결과를 넘기지 않는다(R7-B · R8-B)
    result, before, after = _relay(target, CALL_BUDGET, lambda runtime, budget: runtime.call_tool(target, name, arguments, budget),
                                   name=name)
    reason = _call_refusal(name, before) if result is _REFUSED else _call_refusal(name, before, after)
    if reason is not None:
        return {"content": [{"type": "text", "text": reason}], "isError": True}
    secrets = before | after
    return _call_result(result, secrets.text, secrets.guard)


def call_route(name: Any) -> str:
    """앱 도구 호출의 감사 길 이름 - 꼴이 맞는 도구 이름이면 `apps.call.<이름>`, 아니면 `apps.call`(요청의 아무 글이나 원장에 남기지 않는다)."""
    return f"apps.call.{name}" if isinstance(name, str) and _TOOL_RE.fullmatch(name) else "apps.call"
