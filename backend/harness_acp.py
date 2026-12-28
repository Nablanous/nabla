"""Nabla 가 스스로 띄워 Chat 엔진에 잇는 ACP 하네스의 고정 표와, 그 하네스에 넘길 키 · Node 의 판정(D880).

엔진에 드라이버가 없는 CLI 도 ACP(Agent Client Protocol) 서버로 뜨면 엔진의 `acpRegistry` 드라이버가 돌린다. 여기의 한 줄이 그 CLI 를
어떻게 띄우는지 말하고, 채팅 엔진 목록(`chat_engines`)이 그것을 `harness` 줄로 싣는다. 엔진은 명령을 짓지 않고 받은 대로 띄운다.

- **표는 코드다.** 명령 · 인자 · 키 이름을 `registry/` 의 파일에서 읽지 않는다. 손으로 고친 행이 저장된 키를 다른 프로그램에 넘기는 길이 되지 않게다.
- **키의 값은 엔진을 지나지 않는다.** 엔진이 받는 것은 띄우개(`harness_launch.py`)의 명령뿐이고, 띄우개가 시작하는 순간에 키를 읽어 그 하네스 프로세스의
  환경에만 싣는다. API 의 답 · 설정 파일 · 로그 · 에이전트에는 값이 없다.
- **키를 찾는 자리는 한 벌이다**(`_read`). 화면의 판정(`key_state`)과 띄우개가 같은 자리를 같은 차례로 본다 - 화면은 "됐다" 인데 띄우면 키가 없는
  일이 없게. 차례는 Nabla 의 규칙(셸 > `.env` > 키링)이다. 셸의 값은 Windows 에 저장된 사용자 · 시스템 환경만 센다: 띄우개의 부모인 엔진에는 `*_API_KEY` 가
  벗겨져 있다(`cli_common.clean_env`).
- **하네스 자신의 로그인은 모름이다.** `dsh` 는 제 폴더의 자격 파일을 먼저 쓴다. Nabla 는 그 파일이 있는지만 보고 내용을 읽지 않는다.
- **이름이 같다고 그 하네스가 아니다**(`script_of`). 리눅스에는 `dsh` 라는 다른 프로그램(분산 셸)이 있다. 그 명령이 표의 npm 패키지의 것일 때만 깔렸다고 하고
  키를 넘긴다.
- **다룰 줄 아는 판만 띄운다**(`version_refusal`). 엔진은 `dsh` 의 샌드박스를 환경 변수 하나로 정한다. 그 변수를 읽지 않는 판은 기본인 "폴더 안 쓰기" 로
  뜨므로, 깔린 판의 설정이 그 이름을 읽는지 먼저 본다. 대화 기록을 스스로 올리는 것을 끄는 항목(`upload_rows`)도 같다 - 이름이 바뀐 판에서는 덧댐이 경고만 하고
  지나가 끈 것이 말없이 풀린다. 어느 쪽이든 아니면 시작하지 않는다.
- **권한은 띄울 때마다 다시 건다**(`access_patch`). `dsh` 는 대화를 만든 때의 권한을 그 대화의 기록에 적고 환경 변수보다 앞세우며, 사람의 `dsh` 설정도 그것을 넓힐
  수 있다. 띄우개가 `backend/harness_patches/` 의 설정을 늘 맨 뒤에 붙여 지금의 권한으로 묶는다. 묶지 못하면 그 프로세스는 답하지 않는다.
- **에이전트의 지침도 그 플러그인이 싣는다**(`agent_env`). 띄우개는 지침 파일의 경로만 넘긴다. 에이전트로 떴는데 지침을 읽지 못하면 역시 답하지 않는다.
- **팀에서는 이 표의 줄로만 돈다**(`teams_refusal`). 팀의 한 걸음은 묻는 사람이 없고, 키를 하네스에 주지 않으며(Nabla 의 중계가 대신 보낸다), 사람의 하네스 폴더를 읽지 않는다.
  그것을 거는 것이 `TeamStep` 과 `team` 이고, 걸 자리의 이름(`team_rows`)이 바뀐 판은 팀에서 띄우지 않는다. 같은 하네스를 다르게 띄우는 행은 막는다.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

from backend import env as _env
from backend import _winexec, hostpath

LAUNCHER = Path(__file__).with_name("harness_launch.py")
_DSH_ACCESS = Path(__file__).parent / "harness_patches" / "dsh-access.yml"
#: 채팅 엔진에서 이 하네스들을 돌리는 드라이버(계약 4.8 의 `harness` 줄)
DRIVER = "acpRegistry"

#: `^A || >=B` 로 적는 Node 의 범위 - (가장 낮은 판, 그 큰 판 안에서만인가)
NodeRange = tuple[tuple[tuple[int, int, int], bool], ...]


@dataclass(frozen=True)
class TeamStep:
    """팀의 한 걸음이 하네스에 거는 것 모두(D880). 권한 단은 `AcpHarness.access_env` 로 따로 간다."""
    address: str                         # 모델 요청이 갈 이 PC 안의 주소 - Nabla 의 중계다
    model: str                           # 승인한 모델 하나 - 하네스가 부르는 이름(`<공급자>/<모델>`)
    output_cap: int                      # 요청 하나의 출력 상한(토큰)
    web: bool                            # 웹 페이지를 읽어도 되는가
    subagents: bool                      # 하위 에이전트를 띄워도 되는가
    limits: Mapping[str, int]            # 하위 에이전트의 상한(`max_concurrent` · `max_depth`) - 노드가 적은 것만
    tools: tuple[str, ...]               # 전체 권한이 아니어도 쓰는 도구 - Nabla 자신의 MCP 서버 것뿐이다. 끝의 `*` 는 그 앞머리의 모두
    isolated: bool                       # 프로젝트와 사람의 지침 · 스킬을 읽지 않는다
    kept: str                            # 대화와 도구의 긴 답을 둘 폴더 - 이 걸음과 함께 사라지는 것이거나, 다음 걸음이 이어 갈 노드의 것이다
    workspace: str = ""                  # 작업 폴더
    persons: Optional[str] = None        # 사람의 하네스 폴더. 상속하는 걸음도 그 안의 것은 읽지 않는다


@dataclass(frozen=True)
class AcpHarness:
    id: str                              # `registry/harnesses.json` 의 id
    name: str                            # Chat 과 Providers 가 부르는 이름
    agent_id: str                        # 처음 들일 때의 로스터 id - 엔진의 instance id 는 `hub-<이것>` 이다
    command: str                         # PATH 에서 찾는 프로그램
    args: tuple[str, ...]                # ACP 서버로 띄우는 인자
    package: str                         # npm 패키지 이름 - 설치 문장과 스크립트의 자리가 이것이다
    node: NodeRange = ()                 # 이 하네스를 돌릴 수 있는 Node. 비면 묻지 않는다
    node_text: str = ""                  # 사람에게 말할 판
    key: Optional[str] = None            # 시작할 때 넘길 키의 환경 변수 이름
    key_name: str = ""                   # 그 키를 사람에게 부르는 이름
    #: Nabla 의 키를 넘길 때 물려주지 않는 환경 변수 - 그 키가 가는 주소와 Node 에 끼우는 코드를 바꾸는 이름이다
    drop_env: tuple[str, ...] = ()
    #: 이 하네스 자신의 자격 파일 - (폴더를 정하는 환경 변수, 홈 아래의 기본 폴더, 파일 이름). 있는지만 본다
    own_credentials: Optional[tuple[str, str, str]] = None
    #: 권한 단이 정말 걸리는 판이라는 근거들 - (함께 깔린 패키지, 그 안의 파일, 그 파일에 있어야 하는 글). 모두 맞아야 한다. 비면 묻지 않는다
    permission_proof: tuple[tuple[str, str, str], ...] = ()
    #: 하네스가 요청에 스스로 얹는 것을 끄는 항목들 - (함께 깔린 패키지, 그 안의 파일, 항목의 id). 덧댐(`access_patch`)이 이 이름으로 끄므로 모두 있어야 한다
    upload_rows: tuple[tuple[str, str, str], ...] = ()
    #: 엔진이 덧붙일 수 있는 `--patch` 파일에 들어도 되는 항목의 id
    patch_ids: frozenset[str] = frozenset()
    #: 권한 단을 받는 환경 변수와 그 값들(좁은 것부터) - 모르는 값이면 맨 앞의 것으로 띄운다
    access_env: str = ""
    access_levels: tuple[str, ...] = ()
    #: 그 단을 이 프로세스의 모든 대화에 거는 설정 파일 - `--patch` 의 맨 뒤에 붙는다
    access_patch: Optional[Path] = None
    #: 이 프로세스가 맡을 에이전트의 파일을 받는 환경 변수 - 그 파일의 지침과 읽기 전용을 거는 플러그인이 읽는다. 비면 이 하네스로는 에이전트를 짓지 못한다
    agent_env: str = ""
    #: 하네스가 제 설정으로 읽는 환경 변수의 앞머리 - 팀의 걸음은 서버의 환경에 있던 것을 물려받지 않는다. 뒤의 것은 그래도 남기는 이름이다(걸음의 홈, 사람이 끈 것)
    own_env: str = ""
    kept_env: frozenset[str] = frozenset()
    #: `initialize` 에서 스스로 말하는 이름(`agentInfo.name`) - 다른 이름의 명령으로 떠도 이것으로 알아본다
    acp_name: str = ""
    #: 이 하네스가 부르는 모델 API 의 사실(모델 행의 `api` 와 같은 칸) - 팀에서는 Nabla 가 이 주소로 대신 보낸다. 표의 다른 칸처럼 손으로 고친 행을 믿지 않는다
    api: Mapping[str, str] = field(default_factory=dict)
    #: 그 API 에서 생각을 켜는 칸 - 출력 상한이 생각까지 세는지 재는 요청(`spend_diagnostic`)이 하네스의 요청과 같게 싣는다
    thinks: Mapping[str, Any] = field(default_factory=dict)
    #: 팀의 한 걸음을 거는 덧댐의 항목들. 비면 이 하네스는 팀에서 돌지 않는다
    team: Optional[Callable[[TeamStep], list[dict[str, Any]]]] = None
    #: 그 덧댐이 이름으로 고치는 항목 모두 - `upload_rows` 와 같은 모양이고 같은 까닭으로 모두 있어야 한다
    team_rows: tuple[tuple[str, str, str], ...] = ()
    #: 모델의 이름(`<공급자>/<모델>`) → 이 하네스의 세션 설정이 그 모델을 부르는 값
    model_option: Callable[[str], str] = str
    #: 세션을 열지 못한 오류의 `data` → 그 까닭이 된 도구 서버의 이름. 다른 까닭이면 None
    server_that_failed: Callable[[Any], Optional[str]] = lambda data: None
    #: 하네스가 알린 도구 호출(ACP 의 `tool_call`) → 무엇을 하는 도구이고 어느 파일을 어떻게 바꾸는지 붙인 것. 팀의 화면과 기록이 그것으로 그린다
    tool_call: Callable[[dict[str, Any]], dict[str, Any]] = dict


#: `dsh` 의 하위 에이전트 도구와, 사람과 프로젝트의 지침 · 스킬을 읽는 자리의 항목 이름
_DSH_CHILDREN = ("tool-subagent", "tool-subagent-fork", "tool-subagent-control", "agent-team", "tool-agent-team", "workflow-ptc", "tool-workflow")
_DSH_PERSONAL = ("agent-instructions", "skill-filesystem", "upstream-skills")
#: DeepSeek 의 계정 로그인과, 모델 요청과 따로 값을 받는 웹 검색의 두 자리. 중계를 지나지 않으므로 팀에서는 늘 끈다
_DSH_UNCOUNTED = ("llm-deepseek-account", "web-search-deepseek", "web-deepseek-api")


def _is_persons(shown: Path, persons: str) -> bool:
    """프로젝트의 `.dsh` 가 사람의 하네스 폴더(지금 쓰는 것과 기본 자리)이거나, 그 스킬 폴더가 링크로 사람의 것에 닿는가 - 사람의 스킬 폴더가 다른 데로 가는 링크여도 같다."""
    def real(path: Any) -> Path:
        return Path(os.path.realpath(path))

    skills = real(shown / "skills")
    return any(real(shown) == real(one) or skills.is_relative_to(real(one)) or skills.is_relative_to(real(one / "skills"))
               for one in (Path(persons), Path(os.path.expanduser("~"), ".dsh")))


def _dsh_skills(step: TeamStep) -> list[dict[str, Any]]:
    """`dsh` 는 작업 폴더에서 위로 올라가며 `.git` 이 있는 첫 폴더를 프로젝트로 보고 그 `.dsh/skills` 도 읽는다. 홈이 git 저장소인 PC 에서는 그것이 사람의 하네스 폴더다 -
    그때만 스킬을 찾을 자리를 손으로 적는다(프로젝트와 사람의 `.agents/skills`)."""
    if step.isolated or not step.persons:
        return []
    work = Path(step.workspace)
    project = next((folder for folder in (work, *work.parents) if os.path.exists(folder / ".git")), work)
    if not _is_persons(project / ".dsh", step.persons):
        return []
    shared = os.environ.get("DSH_AGENTS_HOME") or os.path.join(os.path.expanduser("~"), ".agents")
    projects, persons = project / ".agents" / "skills", Path(shared) / "skills"
    folders = [str(folder) for folder in ((projects,) if projects == persons else (projects, persons))]
    return [{"id": "skill-filesystem", "disabled": False, "config": {"includeDefaultRoots": False, "customSkillDirs": folders}}]


def _dsh_team(step: TeamStep) -> list[dict[str, Any]]:
    """`dsh` 의 한 걸음을 거는 덧댐. 항목의 `config` 는 통째로 바뀐다. 물어도 답할 사람이 없으므로 묻는 방식은 `never` 이고(샌드박스보다 넓은 일은 거절된다), 나머지는 권한을 거는
    플러그인(`nabla-access`)이 그 설정으로 막는다. 실패한 요청은 예약한 값을 쓴 것으로 세므로 되풀이를 두 번으로 줄인다."""
    provider, _, model = step.model.partition("/")
    children = {"maxActiveSubagents": step.limits.get("max_concurrent"), "maxDepth": step.limits.get("max_depth") if step.subagents else 0}
    off = [*_DSH_UNCOUNTED, *(_DSH_PERSONAL if step.isolated else ()), *(() if step.subagents else _DSH_CHILDREN)]
    return [
        {"id": "llm-deepseek", "disabled": False, "config": {"baseURL": step.address, "maxTokens": step.output_cap, "retryPolicy": {"mode": "normal", "maxRetries": 2}}},
        *({"id": row, "disabled": False, "config": {"provider": provider, "model": model}} for row in ("agent-default-model", "acp")),
        {"id": "approval", "disabled": False, "config": {"policy": "never"}},
        {"id": "nabla-access", "config": {"step": {"web": step.web, "subagents": step.subagents, "tools": list(step.tools)}}},
        {"id": "subagent", "disabled": False, "config": {name: value for name, value in children.items() if value is not None}},
        # 긴 답을 두는 자리의 기본은 임시 폴더의 제 폴더이고 걸음이 끝나도 남는다. 대화의 폴더와 한 뿌리에 두지 않는다 - 하네스는 그 뿌리의 폴더를 모두 프로젝트로 읽는다
        {"id": "session-persistence-jsonl", "disabled": False, "config": {"root": os.path.join(step.kept, "sessions")}},
        {"id": "spill-local", "disabled": False, "config": {"root": os.path.join(step.kept, "spill")}},
        *_dsh_skills(step),
        *({"id": row, "disabled": True} for row in off),
    ]


#: `dsh` 는 제 도구를 모두 `other` 라 하고 이름만 제목에 싣는다(0.3.0-rc.5). 채팅의 표(`deepseekAcp.ts` 의 `TOOL_KINDS`)와 같다
DSH_TOOLS = {"apply_patch": "edit", "edit": "edit", "write": "edit", "read": "read", "read_image": "read", "glob": "search", "grep": "search",
             "bash": "execute", "pwsh": "execute", "web_fetch": "fetch", "web_search": "fetch"}
_DSH_PATCHED = re.compile(r"^[^\S\n]*\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.M)


def _dsh_tool_call(call: dict[str, Any]) -> dict[str, Any]:
    kind = DSH_TOOLS.get(str(call.get("title") or "").strip())
    if kind is None or call.get("kind") not in (None, "other"):
        return call
    given = call.get("rawInput") if isinstance(call.get("rawInput"), dict) else {}
    path, new = given.get("file_path"), given.get("new_string", given.get("content"))
    files = [{"path": name.strip()} for name in _DSH_PATCHED.findall(str(given.get("input") or ""))]
    if kind == "edit" and isinstance(path, str) and isinstance(new, str):
        return {**call, "kind": kind, "content": [{"type": "diff", "path": path, "oldText": given.get("old_string"), "newText": new}]}
    return {**call, "kind": kind, **({"locations": files} if kind == "edit" and files else {})}


def _dsh_server_that_failed(data: Any) -> Optional[str]:
    """`dsh` 는 도구 서버가 하나라도 못 뜨면 세션을 열지 않고 이렇게 말한다(0.3.0-rc.5). 엔진의 `nablaHarness.ts` 도 같은 글을 읽는다."""
    details = data.get("details") if isinstance(data, dict) else None
    found = re.match(r"mcp-client\(([^)]{1,128})\):", details) if isinstance(details, str) else None
    return found[1].strip() if found else None


HARNESSES: dict[str, AcpHarness] = {h.id: h for h in (
    # 2026-12-27 실측, `@deepseek-ai/dsh` 0.3.0-rc.5. ACP 프로필은 stdio 하나로 말하고 웹 서버를 띄우지 않는다.
    AcpHarness(
        id="dsh", name="DeepSeek", agent_id="deepseek", command="dsh", args=("--profile", "acp"), package="@deepseek-ai/dsh",
        node=(((24, 22, 3), True), ((26, 13, 1), False)), node_text="26.13.1",
        key="DEEPSEEK_API_KEY", key_name="DeepSeek API key",
        drop_env=("DEEPSEEK_BASE_URL", "DEEPSEEK_SEARCH_BASE_URL", "NODE_OPTIONS", "NODE_PATH"),
        own_credentials=("DSH_HOME", ".dsh", ".credentials.yaml"),
        # 단을 읽는 자리와, 사람의 설정이 다른 프로그램을 샌드박스로 세우지 못하게 비우는 줄과, 권한을 묶은 뒤에야 ACP 서버가 뜨게 하는 자리
        # (`dsh-access.yml` 이 고쳐 적는 줄들). 그 아래는 `dsh-access.mjs` 가 묻고 막는 자리의 이름이다 - 파일을 고치기 바로 앞의 셋과, 모델을 부르기 앞의 하나
        permission_proof=(("@deepseek-ai/dsh-base", "cordis.patch.yml", "mode: !!js process.env.DSH_PERMISSION_MODE ??"),
                          ("@deepseek-ai/dsh-base", "cordis.patch.yml", "- id: sandbox\n"),
                          ("@deepseek-ai/dsh-acp-app", "cordis.patch.yml", "inject: [acpAppStartup]"),
                          ("@deepseek-ai/dsh-tool-fs", "lib/index.js", "fs/write-intent"),
                          ("@deepseek-ai/dsh-tool-fs", "lib/index.js", "fs/edit-intent"),
                          ("@deepseek-ai/dsh-tool-fs", "lib/index.js", "fs/delete-intent"),
                          ("@deepseek-ai/dsh-agent-loop", "lib/index.js", "agent/pre-step")),
        # 대화 기록과 꾸러미 목록을 올리는 둘, 그리고 어떤 플러그인이든 요청에 무엇을 얹는 단 하나의 자리
        upload_rows=tuple(("@deepseek-ai/dsh-base", "cordis.patch.yml", row)
                          for row in ("session-log-deepseek", "plugin-package-inventory-deepseek", "deepseek-llm-api-extensions")),
        patch_ids=frozenset({"session-persistence-jsonl", "session-projection-cache"}),
        access_env="DSH_PERMISSION_MODE", access_levels=("read-only", "workspace-write", "danger-full-access"), access_patch=_DSH_ACCESS,
        agent_env="NABLA_DSH_AGENT", acp_name="deepseek-harness-acp",
        own_env="DSH_", kept_env=frozenset({"DSH_HOME", "DSH_AGENTS_HOME", "DSH_TELEMETRY_DISABLED"}),
        api={"format": "anthropic", "base_url": "https://api.deepseek.com/anthropic/v1"},
        thinks={"thinking": {"type": "enabled"}, "output_config": {"effort": "high"}},
        team=_dsh_team, model_option=lambda model: json.dumps(model.split("/", 1), separators=(",", ":")), tool_call=_dsh_tool_call,
        server_that_failed=_dsh_server_that_failed,
        team_rows=(("@deepseek-ai/dsh-acp-app", "cordis.patch.yml", "acp"),
                   *(("@deepseek-ai/dsh-base", "cordis.patch.yml", row)
                     for row in ("llm-deepseek", "agent-default-model", "approval", "subagent", "session-persistence-jsonl", "spill-local",
                                 *_DSH_UNCOUNTED, *_DSH_PERSONAL, *_DSH_CHILDREN))),
    ),
)}
_BY_COMMAND = {h.command: h for h in HARNESSES.values()}

_SCRIPTS = (".js", ".mjs", ".cjs")

TEAMS_OWN_ROW = "Teams and routines run {name} only as Nabla's own {name} model. Choose that one for this agent."


class LaunchProblem(RuntimeError):
    """하네스를 띄울 수 없는 까닭 - 사람이 읽는 영어 한 줄(100자 안)이고 Chat 이 그대로 보인다. 키 · 경로를 싣지 않는다. `again` 은 사람이 아무것도 하지 않아도
    다시 띄우면 될 수 있는 까닭이다."""

    def __init__(self, message: str, *, again: bool = False) -> None:
        super().__init__(message)
        self.again = again


def get(harness_id: Any) -> Optional[AcpHarness]:
    return HARNESSES.get(harness_id) if isinstance(harness_id, str) else None


def _program(command: str) -> str:
    """실행 파일의 이름 - 경로와 Windows 의 확장자는 뗀다."""
    return re.sub(r"\.(?:cmd|exe|bat|ps1)$", "", re.split(r"[\\/]", command.strip())[-1], flags=re.I).lower()


def by_command(command: Any) -> Optional[AcpHarness]:
    """실행 파일 이름 → 표의 줄(`C:\\…\\dsh.cmd` 도 `dsh` 다)."""
    return _BY_COMMAND.get(_program(command)) if isinstance(command, str) else None


def of_entry(entry: Any) -> Optional[AcpHarness]:
    """이 모델 행이 표의 하네스를 표대로 띄우는 행이면 그 줄. 행은 이름만 고르고, 무엇을 어떻게 띄우는지는 표가 정한다 - 행에 적힌 인자와 환경은 팀에서 읽지 않는다."""
    if not isinstance(entry, dict) or entry.get("interface", "cli") != "cli" or entry.get("adapter") != "acp":
        return None
    harness = by_command(entry.get("command"))
    return harness if harness is not None and harness.team is not None else None


def api_of(entry: Any) -> Mapping[str, Any]:
    """이 모델 행의 요청이 어떤 API 의 모양인가 - API 행은 행의 `api`, 표의 하네스는 표의 사실이다(그 요청은 Nabla 의 중계가 보낸다). 둘 다 아니면 비었다."""
    if (harness := of_entry(entry)) is not None:
        return harness.api
    api = entry.get("api") if isinstance(entry, dict) else None
    return api if isinstance(api, dict) else {}


_SHELL_MARKS = re.compile(r"[\s\"'`(){}&;|<>,=]+")
#: 뒤에 오는 말이 프로그램이 아니라 이름이나 폴더인 옵션 - `--agent dsh` 는 그런 이름의 에이전트이고 `--cwd …/dsh` 는 폴더다
_LABEL = r"--?(?:agent|model|cwd|cd|dir|add-dir|directory|workspace|project|name|profile)"
_LABELLED = re.compile(rf"(?<!\S){_LABEL}(?:=|\s+)(?:\"[^\"]*\"|'[^']*'|\S+)", re.I)


def _names(harness: AcpHarness, texts: Iterable[str]) -> bool:
    """이 글들에 그 하네스가 있는가 - 명령의 이름이나 npm 패키지로."""
    return any(harness.package in text.replace("\\", "/") or harness.command in map(_program, (text, *_SHELL_MARKS.split(text))) for text in texts)


def _given(entry: dict[str, Any]) -> list[str]:
    """행이 명령에 주는 인자들 - 이름이나 폴더라고 적은 것은 뺀다."""
    out: list[str] = []
    for part in (entry, entry.get("acp"), entry.get("cli")):
        for group in (part.get("args"), part.get("model_args")) if isinstance(part, dict) else ():
            labelled = False
            for text in group if isinstance(group, list) else ():
                text = text if isinstance(text, str) else ""
                if not labelled:
                    out.append(_LABELLED.sub(" ", text))
                labelled = not labelled and re.fullmatch(_LABEL, text, re.I) is not None
    return out


def _is_an_agent(command: str) -> bool:
    """명령이 목록(`registry/harnesses.json`)에 있는 에이전트인가 - 그 인자에 있는 낱말은 그 에이전트가 읽는 말이지 띄우는 프로그램이 아니다."""
    from backend import harness_catalog

    return any(_program(command) == name for row in harness_catalog.rows() for name in (row.get("detect"), *(row.get("detect_aliases") or ())))


def teams_refusal(entry: Any, said: Optional[str] = None) -> Optional[str]:
    """모델 행이 표의 하네스를 표와 다르게 띄우면 팀 · 루틴에서 돌리지 않는 까닭 - 그렇게 뜬 것에는 권한 · 격리 · 비용이 걸리지 않는다. 행의 id 나 종류가 아니라 띄우는 명령과
    인자로 가른다(`npx <패키지>` · `volta run dsh` · `cmd /c dsh`). 프로그램을 대신 띄우는 명령은 다 적을 수 없으므로 거꾸로 본다 - 목록에 있는 에이전트가 아니면 인자까지 본다.
    제 스크립트처럼 글로 알 수 없는 것은 뜬 프로그램이 스스로 말한 이름(`said`)으로 첫 말 전에 막는다. 한 번 묻고 끝나는 행(`external`)은 이름을 말하지 않으므로 제 스크립트까지는
    모른다."""
    if not isinstance(entry, dict) or of_entry(entry) is not None:
        return None
    command = entry["command"] if isinstance(entry.get("command"), str) else ""
    given = _given(entry)
    for row in HARNESSES.values():
        if said == row.acp_name or _names(row, [command]) or (_names(row, given) and not _is_an_agent(command)):
            return TEAMS_OWN_ROW.format(name=row.name)
    return None


# ── 깔린 프로그램 ───────────────────────────────────────────────────────────
def _package_name(script: Path) -> Optional[str]:
    """그 스크립트가 든 npm 패키지의 이름 - 가장 가까운 `package.json` 의 `name` 이다. 읽지 못하면 None."""
    for folder in list(script.parents)[:6]:
        try:
            with open(folder / "package.json", "rb") as handle:
                doc = json.loads(handle.read(1_000_000).decode("utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RecursionError):
            return None
        return doc.get("name") if isinstance(doc, dict) and isinstance(doc.get("name"), str) else None
    return None


def which(command: str) -> Optional[str]:
    """PATH 의 그 명령 - 절대 경로일 때만. PATH 에 `.` 같은 상대 경로가 있으면 작업 폴더에 놓인 파일이 잡히는데, 그것에 키를 넘기지 않는다."""
    found = hostpath.which(command)
    return found if found is not None and os.path.isabs(found) else None


def startable(command: str, args: Iterable[str]) -> Optional[list[str]]:
    """도구 서버를 띄울 명령을 절대 경로로 바꾼 argv - 하네스는 그것만 받는데 사람은 보통 `npx` 처럼 이름만 적는다. 이 PC 에 없거나 안전하게 띄울 수 없으면 None. 상대 경로는 작업 폴더의
    파일일 수 있어 없는 것으로 친다."""
    found = command if os.path.isabs(command) and os.path.isfile(command) else which(command)
    if found is None:
        return None
    try:
        return _winexec.resolve([found, *args])
    except _winexec.UnsafeShimError:
        return None


def needs_program(tool: str, command: str) -> str:
    """그 도구를 띄울 프로그램이 없다는 말."""
    program = os.path.basename(command.replace("\\", "/")) or command
    return f"{tool[:40]} needs {program[:40]}, which Nabla can't start here. Install it or remove the tool."


def script_of(harness: AcpHarness, found: str, node: Optional[str] = None) -> Optional[Path]:
    """PATH 에서 찾은 명령이 이 하네스의 npm 패키지면 그 스크립트, 아니면 None. Windows 의 `.cmd` 는 펴서 본다 - shim 은 node 를 알아야 펴지므로, PATH 에
    node 가 없는 PC 에서는 받은 `node` 나 엔진의 Node 로 편다(없다고 "안 깔렸다" 고 말하지 않는다)."""
    path = found
    if os.name == "nt" and found.lower().endswith((".cmd", ".bat")):
        argv = _winexec.unwrap([found], node=node or str(engine_node() or "") or None)
        if argv is None:
            return None
        path = argv[-1]
    script = Path(os.path.realpath(path))
    return script if script.suffix.lower() in _SCRIPTS and _package_name(script) == harness.package else None


def version_refusal(harness: AcpHarness, script: Path, *, team: bool = False) -> Optional[str]:
    """깔린 판을 Nabla 가 다룰 줄 모르는 까닭 - 권한을 아는 길로 받지 않거나, 스스로 올리는 것을 끄는 항목이 아는 이름이 아니다. `team` 은 팀의 한 걸음이라 거는 항목이 더 있다.
    다룰 줄 알면 None."""
    def names(rows: tuple[tuple[str, str, str], ...]) -> bool:
        texts = {(package, name): _beside(script, package, name) for package, name, _row in rows}
        return all(re.search(rf"^ *- id: {re.escape(row)}\s*$", texts[package, name], re.M) for package, name, row in rows)

    if not all(text in _beside(script, package, name) for package, name, text in harness.permission_proof):
        return f"Nabla can't confirm what this version of {harness.name} may change. Update both, then try again."
    if not names(harness.upload_rows):
        return f"Nabla can't turn off chat uploads in this version of {harness.name}. Update both, then try again."
    if team and not names(harness.team_rows):
        return f"Nabla can't set a team's limits in this version of {harness.name}. Update both, then try again."
    return None


def _beside(script: Path, package: str, name: str) -> str:
    """함께 깔린 패키지의 파일 - Node 의 규칙대로 스크립트에서 위로 올라가며 찾는다(전역 설치는 안쪽, 프로젝트 설치는 옆이다). 없거나 읽지 못하면 빈 글이다."""
    for folder in script.parents:
        try:
            with open(folder / "node_modules" / package / name, "rb") as handle:
                return handle.read(1_000_000).decode("utf-8").replace("\r\n", "\n")
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, UnicodeError):
            return ""
    return ""


# ── 키 ─────────────────────────────────────────────────────────────────────
def _saved_environment(name: str) -> Optional[str]:
    """Windows 에 저장된 사용자 · 시스템 환경 변수. 다른 운영체제에는 이런 자리가 없다."""
    if os.name != "nt":
        return None
    import winreg

    for hive, path in ((winreg.HKEY_CURRENT_USER, "Environment"),
                       (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(hive, path) as key:
                value, kind = winreg.QueryValueEx(key, name)
        except OSError:
            continue
        if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _read(name: str, root: Path) -> Optional[str]:
    """파일과 환경에 저장된 값 - 셸 > `.env`. 키링은 부르는 쪽이 저마다의 길로 뒤에 본다."""
    if _env.is_private_name(name):
        return None
    return _saved_environment(name) or (_env.read_dotenv(root / ".env").get(name) or "").strip() or None


def read_key(harness: AcpHarness, root: Path) -> Optional[str]:
    """띄우기 직전에 읽는 키의 값 - 채팅의 띄우개와 팀의 어댑터만 부른다. 없으면 None. 키링이 바쁘거나 닫혀 있으면 `LaunchProblem` 이다(없다고 단정하지 않는다). 다만 하네스
    자신의 자격 파일이 있으면 그것이 어차피 먼저이므로 키 없이 띄운다 - 키링이 없는 PC 에서도 그 로그인으로 돈다."""
    from backend import provider_keys

    if harness.key is None:
        return None
    if value := _read(harness.key, root):
        return value
    try:
        return provider_keys.secret(harness.key, root=root, app=provider_keys.APP)
    except (provider_keys.Unavailable, provider_keys.Busy, ValueError):
        if own_credentials(harness):
            return None
        raise LaunchProblem(f"Nabla could not read your {harness.key_name} from secure storage. Try again.", again=True) from None


def nabla_key(harness: AcpHarness) -> bool:
    """띄우개가 읽을 키가 있는가 - 값은 돌려주지 않는다. 키링의 값은 이 프로세스가 기동과 저장 때 올린 이름으로 안다(`provider_keys.supplied`)."""
    from backend import provider_keys, storage

    if harness.key is None:
        return False
    return harness.key in provider_keys.supplied() or _read(harness.key, storage.root()) is not None


def own_home(harness: AcpHarness) -> Optional[Path]:
    """하네스가 제 설정과 자격 파일을 두는 폴더 - 환경 변수가 정한 것, 없으면 홈 아래의 기본 자리다. 홈을 모르면 None."""
    if harness.own_credentials is None:
        return None
    variable, folder, _name = harness.own_credentials
    try:
        return Path(os.environ[variable]) if os.environ.get(variable) else Path.home() / folder
    except (RuntimeError, ValueError):
        return None


def own_credentials(harness: AcpHarness) -> bool:
    """하네스가 제 폴더에 자격 파일을 두었는가 - 파일이 있는지만 본다. 그 안에 무엇이 있는지는 모른다."""
    home = own_home(harness)
    try:
        return home is not None and (home / harness.own_credentials[2]).is_file()
    except (OSError, ValueError):
        return False


def key_state(harness: AcpHarness) -> Optional[bool]:
    """이 하네스가 모델을 부를 자격이 있는가. 참은 Nabla 가 넘길 키가 있다는 것이고, 모름(None)은 하네스 자신의 자격 파일만 있다는 것이다."""
    if harness.key is None or nabla_key(harness):
        return True
    return None if own_credentials(harness) else False


# ── Node ───────────────────────────────────────────────────────────────────
_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?!\S)")
_NODE_TTL = 60.0
_node_lock = threading.Lock()
_node_seen: dict[str, tuple[float, Optional[tuple[int, int, int]]]] = {}


def version_of(text: Any) -> Optional[tuple[int, int, int]]:
    """`v24.22.3` → (24, 22, 3). 시험판(`-nightly`)은 표의 범위로 견줄 수 없어 모름이다."""
    match = _VERSION.match(text.strip()) if isinstance(text, str) else None
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def runs_on(harness: AcpHarness, version: Optional[tuple[int, int, int]]) -> bool:
    if not harness.node:
        return True
    return version is not None and any(version >= low and (not same_major or version[0] == low[0]) for low, same_major in harness.node)


def _node_version(node: str, environ: Optional[Mapping[str, str]] = None) -> Optional[tuple[int, int, int]]:
    """`node --version` 한 번 - 60초 기억한다. 못 돌리면 None 이다."""
    with _node_lock:
        hit = _node_seen.get(node)
        if hit is not None and time.monotonic() - hit[0] < _NODE_TTL:
            return hit[1]
    if environ is None:
        from backend.executor.adapters.cli_common import clean_env

        environ = clean_env()
    try:
        done = subprocess.run([node, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5.0,
                              env=dict(environ), stdin=subprocess.DEVNULL, creationflags=_winexec.NO_WINDOW)
        version = version_of(done.stdout) if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        version = None
    with _node_lock:
        _node_seen[node] = (time.monotonic(), version)
    return version


def engine_node() -> Optional[Path]:
    """채팅 엔진이 싣고 온 Node - 엔진과 같은 판(26.13.1)이라 표의 하네스를 모두 돌린다. 감독이 없거나 정해진 node 가 없으면 None 이다."""
    from backend import chat_engine_supervisor

    supervisor = chat_engine_supervisor.current()
    node = supervisor.cfg.node if supervisor is not None else None
    return node if node is not None and node.is_file() else None


def start_refusal(harness: AcpHarness) -> Optional[str]:
    """깔린 하네스를 시작할 수 없는 까닭과 할 일 - 화면이 켜기 전에 말한다. 띄우개도 같은 것을 스스로 다시 본다. 안 깔렸으면 여기서 말하지 않는다."""
    found = which(harness.command)
    script = script_of(harness, found) if found is not None else None
    if script is None:
        return None
    if why := version_refusal(harness, script):
        return why
    if not harness.node or engine_node() is not None:           # 엔진의 Node 가 있으면 PATH 의 것은 묻지 않는다
        return None
    node = which("node")
    version = _node_version(node) if node else None
    if runs_on(harness, version):
        return None
    return _node_sentence(harness, version)


def _node_sentence(harness: AcpHarness, version: Optional[tuple[int, int, int]]) -> str:
    have = f"This computer has {'.'.join(map(str, version))}." if version else "Nabla found none on this computer."
    return f"{harness.name} needs Node.js {harness.node_text} or later. {have} Get it from nodejs.org."


def pick_node(harness: AcpHarness, given: Optional[Path], environ: Mapping[str, str]) -> str:
    """띄우개가 쓸 Node - 받은 것(엔진의 것)이 먼저, 그다음 PATH 의 것이다. 범위 밖이면 `LaunchProblem`."""
    seen: Optional[tuple[int, int, int]] = None
    for node in (str(given) if given is not None and given.is_absolute() and given.is_file() else None, which("node")):
        if node is None:
            continue
        version = _node_version(node, environ)
        if runs_on(harness, version):
            return node
        seen = version or seen
    raise LaunchProblem(_node_sentence(harness, seen))


# ── 띄우는 명령 ─────────────────────────────────────────────────────────────
def launch(harness: AcpHarness) -> dict[str, Any]:
    """엔진이 이 하네스를 띄울 명령(계약 4.8 의 `launch`) - 이 venv 의 python 을 격리 모드(`-I`)로 돌려 띄우개를 부른다. 키는 없다.
    엔진은 이 값이 바뀌면 그 instance 를 다시 짓는다 - 폴링마다 흔들리는 값을 싣지 않는다."""
    from backend import storage

    node = engine_node()
    return {"command": sys.executable,
            "args": ["-I", str(LAUNCHER), "--root", str(storage.root().resolve()), *(["--node", str(node)] if node is not None else []), harness.id]}
