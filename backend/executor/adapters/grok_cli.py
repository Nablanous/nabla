"""Grok Build CLI 어댑터(xAI 공식 `grok`, 1.x 와 2.x).

2026-11-30 에 Cursor CLI 와 Grok CLI 가 `grok` 2.x 하나로 합쳐졌다(https://docs.grok.com/build/whats-new, 2026-12-25 확인). 두 판의 헤드리스 플래그는 같고
(1.0.116 · 2.0.25 의 `--help` 가 같다) 아래 인자는 1.0.13 · 1.0.116 · 2.0.25 에서 가짜 모델로 하나씩 쟀다(D862). 모델이 보는 도구 이름은 2.x 에서 바뀌었지만(`Shell` · `Write`
· `StrReplace` …) `--tools` 는 옛 id 를 받고 스트림도 옛 id 로 낸다. 판을 보고 가르는 것은 둘뿐이다 - 편집을 허락하는 규칙(2.x 만)과, 자식을 끌 때 함께 빼는 예약 도구(1.x 만).
⚠️ 2.x 에만 있는 하위 명령(`whoami` · `agent-host` …)을 1.x 에 보내면 그 낱말을 **프롬프트로** 받는다. 판을 확인하기 전에는 부르지 않는다.

헤드리스: `grok -p <prompt> --output-format json`, 관전(`on_progress`)이 있으면 `streaming-messages-json`
(Messages wire 형식 — claude 의 stream-json 과 같은 모양이라 줄마다 생각·도구·편집을 흘려보낸다).
격리: GROK_HOME 을 크레덴셜(auth.json)만 담은 throwaway dir 로 지정(개인 rules/skills/memory 미주입) +
HOME 격리 + 호환 층 스위치 + --no-memory.

토큰(공식 headless 문서의 규약, 2026-09-28 실측과 일치): `usage.input_tokens` 는 **캐시를 뺀** 입력이고
캐시 적중·생성은 따로 온다. 어댑터 공통 규약(`tokens.input` = 캐시 포함 총 입력, `tokens.cached` = 그 부분집합)에
맞춰 더한다 — 안 더하면 캐시가 걸린 호출의 입력이 절반 아래로 보인다(실측: 28,555 + 캐시 22,016).
비용은 CLI 가 말한 `total_cost_usd` 다(구독이라 단가표가 없다). 턴이 `end_turn` 이 아닌 사유로 끝났으면 답이 아니다.

effort: `--reasoning-effort`. 동적 워크플로(workflow 도구)는 강도와 **독립된 축**이라
`--rules` 로 따로 켠다(_WORKFLOW_RULES · registry dynamic_workflow 참조).
"""
from __future__ import annotations

import asyncio
import json
import os
import tomllib
from collections.abc import Iterable, MutableMapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Optional

from backend import folder_trust
from backend.executor.adapters import grok_settings, progress
from backend.executor.adapters.base import (
    DEFAULT_PERMISSION, Adapter, AdapterResult, engine_hint, fill_args, network_of, tell_status)
from backend.executor.adapters.cli_common import (
    clean_env, grok_env, nonneg_int as _count, preamble_prompt, run_cli, strip_audit_fields)
from backend.executor.adapters.isolation import (
    INHERIT, grok_binary, harness_mode_of, isolated_grok_home, isolation_args, isolation_env, person_grok_home)
from backend.chat_replay import REPLAY_KEY
from backend.executor.output_parser import native_schema
from backend.harness_capabilities import current_version
from backend.single import fanout_limits, native_fanout

# 실행 권한(D80) → grok `--permission-mode` 값(2026-08-04 `grok --help` 실측)
_PERM_MODE: dict[str, str] = {
    "full": "bypassPermissions", "edits": "acceptEdits", "plan": "plan",
}

# plan 의 천장(D130). `--permission-mode plan` 은 공식 표가 "Accepted for compatibility" 라고 적는 호환용 값이고,
# plan 모드가 켜져도 막는 것은 편집 도구뿐이다 — 문서 원문 "Bash commands are not inspected for file writes", 그리고
# 자식 세션은 부모의 편집 게이트에 걸리지 않는다. 그래서 plan 은 **도구를 목록에서 뺀다**: 읽기 도구만 남기고
# (`--tools`, 허용 목록) 자식 세션을 끈다. 이름은 스트림 `init` 줄의 `tools` 에서 읽은 내부 id 다(2026-09-28, 1.0.13 —
# 셸은 `run_terminal_command`, 쓰기는 `write`·`search_replace`, 자식은 `spawn_subagent`·`workflow`). 같은 날 실측:
# 이 플래그로 돈 세션은 셸·쓰기 도구가 없다고 답했고 작업 폴더에 파일이 생기지 않았다. 플래그 없이
# `--permission-mode plan` 만 준 세션은 파일을 못 만들었지만 턴이 `cancelled` 로 끝났다(승인을 물을 사람이 없다).
# `--tools` 는 내장 도구만 거른다 — MCP 도구는 메타 도구 `use_tool`·`search_tool` 로 불리고 그 둘은 허용 목록을 줘도
# 남는다(실측). 무엇을 쓰는 도구인지 알 수 없으니 plan 에서는 같이 뺀다(상속 노드의 개인 MCP 서버가 그 길이다).
# 2026-12-25(2.0.25): 같은 인자로 모델에게 남는 도구는 `Glob` · `Grep` · `Read` 셋이고, 나머지(`Shell` · `Write` · `StrReplace` · `Delete` · `Execute` · `Task` ·
# `SwitchMode`)를 불러도 "Tool not found" 였다. 도구 이름이 판마다 바뀔 수 있어 거절 규칙(`_PLAN_DENY`)을 둘째 줄로 함께 건다 - `--tools` 의 옛 id 를 받지 않는
# 판이 나와도 명령 · 편집 · MCP 는 벤더의 규칙이 막는다.
_PLAN_TOOLS = ("read_file", "grep", "list_dir", "web_search", "web_fetch")
_PLAN_BLOCKED = ("Agent", "use_tool", "search_tool")
_PLAN_DENY = ("Bash", "Edit", "MCPTool")
# 네트워크 요청(D402)에 걸리는 도구 — plan 의 허용 목록에는 이미 들어 있다(요청이 허용이거나 없으면 종전 그대로). 차단이면 목록에서 빼고, 벤더의 전용 스위치
# `--disable-web-search`("Disable web search and web fetch tools", grok 1.0.13 `--help`)를 같이 건다. edits·full 의 차단은 이 스위치 하나다 —
# 셸 명령(`run_terminal_command`)의 네트워크는 못 막는다(partial, D403).
_WEB_TOOLS = ("web_search", "web_fetch")


def _deny_args(rules: tuple[str, ...]) -> list[str]:
    return [arg for rule in rules for arg in ("--deny", rule)]


def plan_args(network: Optional[bool] = None, *, tools: Iterable[str] = (), blocked: Iterable[str] = ()) -> list[str]:
    """plan 의 인자. Studio 에서 만든 grok 하네스(`backend/studio_harness_builders.py`)도 이것으로 돈다 - 그쪽은 사람이 고른 도구(`tools`, 읽기 도구 안에서만 남는다)와 뺀 도구
    (`blocked`)를 넘긴다."""
    picked = set(tools) or set(_PLAN_TOOLS)
    kept = [t for t in _PLAN_TOOLS if t in picked and (network is not False or t not in _WEB_TOOLS)] or [_PLAN_TOOLS[0]]      # 빈 목록은 제한이 없다는 뜻이 된다
    return ["--tools", ",".join(kept), "--disallowed-tools", ",".join(dict.fromkeys((*_PLAN_BLOCKED, *blocked))), "--no-subagents", *_deny_args(_PLAN_DENY)]


# edits = **작업 폴더 안의 편집만** 허락하고 명령은 거절한다(ACP 의 edits 와 같은 뜻, `acp_cli.decide`). `--permission-mode acceptEdits` 하나로는 되지 않는다 -
# 헤드리스에는 물을 사람이 없어 첫 쓰기에서 턴이 `cancelled` 로 끝났다(2026-12-25 실측, 1.0.13 · 1.0.116 · 2.0.25 모두: "permission required: Write `…` was not run").
# 거절 규칙이 있어야 턴이 산다: `--deny Bash` 가 없으면 명령 하나에 턴이 끝나고, 있으면 "Denied by permission policy" 를 돌려받고 이어 간다. 2.x 의 JavaScript 칸
# (`Execute` 의 `host.run` · `host.write`)과 `Delete` 도 같은 규칙에 걸리고, 자식 에이전트는 부모의 규칙을 물려받는다(같은 실측).
_EDITS_ARGS: list[str] = _deny_args(("Bash", "MCPTool"))
# 허락은 폴더를 적어야 한다: `Edit(./**)` 는 폴더 밖(절대 경로 · `../` · `sub/../../`)과 `.git/hooks` · `.grok/config.toml` 을 거절했고, `Edit` 나 `Edit(**)` 는 밖에도 썼다.
# **2.x 에만 건다.** 1.x 에서는 같은 규칙이 밖으로 샜다: `spawn_subagent` 의 `cwd` 로 다른 폴더에서 시작한 자식은 그 폴더를 `./` 로 읽었고, 작업 폴더 안의 링크를 따라 밖에 썼으며,
# 1.0.13 은 빈칸이나 따옴표를 앞세운 절대 경로도 안으로 보았다. 2.0.25 는 넷 다 거절했다(2026-12-25 실측). 그래서 1.x 와 판을 못 읽은 grok 은 첫 쓰기에서 멈춘다 - 전과 같다.
_EDITS_ALLOW: list[str] = ["--allow", "Edit(./**)"]
# 자식 에이전트 띄우기도 acceptEdits 에서는 승인을 묻는다. 규칙 이름은 `Task` 다 - `Agent` · `Subagent` · `spawn_subagent` 는 듣지 않았다(2.0.25). 띄운 자식의 폴더 밖 쓰기와 명령은
# 거절됐다(2026-12-25 실측)
_EDITS_FANOUT_ARGS: list[str] = ["--allow", "Task"]
# 1.x 의 예약 도구. 자식 에이전트를 껐어도 예약한 일이 새 에이전트로 돌며 파일을 썼다. 셋을 함께 뺀다 - `scheduler_create` 하나만 빼면 1.0.13 이 시작하지 못한다. 2.x 에는 없고, 없는
# 이름을 빼라고 해도 돈다(2026-12-25 실측)
SCHEDULER_TOOLS = ("scheduler_create", "scheduler_list", "scheduler_delete")
#: 자식 에이전트와 워크플로를 끄는 환경 스위치 - ACP 어댑터도 쓴다(그쪽은 `--no-subagents` 를 줄 자리가 없다)
NO_FANOUT_ENV = {"GROK_SUBAGENTS": "0", "GROK_WORKFLOWS": "0"}


def edits_args(version: Optional[str], *, fanout: bool) -> list[str]:
    """헤드리스 `acceptEdits` 와 함께 보내는 규칙. 편집을 허락하는 것은 2.x 뿐이고 판을 모르면 옛 판이다. Studio 에서 만든 grok 하네스(`backend/studio_harness_builders.py`)도 같은
    규칙으로 돈다."""
    return [*_EDITS_ALLOW, *_EDITS_ARGS, *(_EDITS_FANOUT_ARGS if fanout else [])] if _is_2x(version) else [*_EDITS_ARGS]


def _is_2x(version: Optional[str]) -> bool:
    major = (version or "").split(".", 1)[0]
    return major.isdigit() and int(major) >= 2


def fence_models(env: MutableMapping[str, str], home: Path, model: Optional[str]) -> None:
    """이 실행과 그 자식이 Grok Build 의 플랜에 든 모델과 이 실행의 모델(`model`, 없으면 사람의 기본)만 쓰게 한다(D320 · D862)."""
    from backend.model_catalog import GROK_PLAN_HEADS, GROK_PLAN_NAMES

    grok_settings.fence_models(env, home, heads=GROK_PLAN_HEADS, names=GROK_PLAN_NAMES, model=model)


def _trusts(home: Path, folder: str | Path) -> bool:
    """Grok 이 스스로 이 폴더를 믿는가. 드라이브는 통째로 믿고, 나머지는 제 홈에 적힌 폴더다. 환경으로는 되돌리지 못한다(1.0.121 · 2.0.25 실측)."""
    def text(name: str) -> str:
        try:
            return (home / name).read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return ""

    try:
        kept = tomllib.loads(text("trusted_folders.toml")).get("folders", {})
        names = [name for name, said in kept.items() if not (isinstance(said, dict) and said.get("trusted") is False)]
        names += text("trusted-hook-projects").splitlines()
    except (OSError, ValueError, AttributeError):
        raise folder_trust.FolderTrustError(folder_trust.UNREAD.format(what="Grok Build's trusted_folders.toml")) from None
    cwd = folder_trust.where(folder).cwd
    return cwd.parent == cwd or folder_trust.listed(folder, names)


def without_project(argv: list[str], env: dict[str, str], folder: str | Path, *, screen: bool = False) -> tuple[list[str], dict[str, str]]:
    """프로젝트의 설정 없이 띄우는 (명령, 환경)(D890). `screen` 은 창이다. 창과 `agent stdio` 는 사람이 띄워 둔 Grok 에 얹힐 수 있고 거기에는 이 환경이 닿지 않으므로 제 프로세스를 쓰게 한다."""
    folder_trust.needs(argv[0], "Grok Build", "1.0")
    if _trusts(Path(os.path.join(folder, env.get("GROK_HOME") or person_grok_home())), folder):
        raise folder_trust.FolderTrustError(folder_trust.ITSELF.format(name="Grok Build"))
    words = [word for word in argv[1:] if word not in ("--leader", "--no-leader", "--trust")]
    if screen:
        words.insert(0, "--no-leader")
    elif words[-1:] == ["stdio"] and "agent" in words:
        words.insert(words.index("agent") + 1, "--no-leader")
    return [argv[0], *words], {**env, "GROK_FOLDER_TRUST": "1"}


_PLAN_ARGS: list[str] = plan_args()

# grok 의 동적 워크플로 = **`workflow` 도구**(2026-08-03 실측: 헤드리스 도구 목록에 있음). 2.x 에서는 그 자리가 `Execute` 도구다(D862) - JavaScript 칸에서
# `host.agent()` 로 자식을 띄우고, 저장된 워크플로도 Rhai 가 아니라 JavaScript 모듈이다(공식 build/features/workflows, 2026-12-25). 아래 지시는 두 판에 같이 맞게 적는다.
# Rhai 스크립트로 팬아웃·검증 단계를 결정론적으로 짜고 agent()/parallel() 로 자식 에이전트를
# 돌린다(기본 agent_budget 128). 저작 가이드는 CLI 내장 `create-workflow` 스킬이 갖고 있다.
#
# ⚠️ 켜는 플래그가 없다 — **기본이 켜짐**이라서다(도구는 항상 떠 있고 "쓸지 말지"를 모델이 정한다).
# 그래서 `--rules`(헤드리스 정식 시스템 프롬프트 채널)로 상시 오케스트레이션을
# 지시한다. 프롬프트 본문은 건드리지 않는다(verbatim 계약 유지). 끄는 쪽은 스위치가 있다(`call` 의 off 갈래).
#
# 이력: 직전 버전엔 `--best-of-n N` 플래그가 있었으나 0.2.118 에서 사라졌고(헬프·바이너리
# 양쪽 확인), best-of-n 은 이제 `best-of-n-runner` 서브에이전트 타입 = **여러 패턴 중 하나**다.
# 대응물을 그쪽으로 잡으면 grok 이 실제로 가진 오케스트레이션 층을 통째로 놓친다.
_WORKFLOW_RULES = """## Dynamic Workflow Mode

For any non-trivial task, orchestrate it with a workflow instead of doing all the work in this single agent loop. Use the one you have: the `workflow` tool runs Rhai scripts, and the `Execute` tool runs JavaScript that starts agents with `host.agent()`.

1. Do only the minimal exploration needed to state the task and discover the work list.
2. Then run a workflow: prefer a registered one when it fits, otherwise author a script in the language of your tool. Read the `create-workflow` skill's SKILL.md before writing or editing a script, and smoke-check it first when the tool offers a check (`validate_only: true` on `workflow`).
3. Use the workflow for bounded fan-out over a known work list, staged research and verification, or several independent perspectives. Keep fan-out proportionate to the task and stay well inside the agent budget.
4. If the task is trivial or has a single obvious answer, say so and answer directly — do not spin up a workflow for its own sake."""


class GrokCLIAdapter(Adapter):
    # manifest `engine.resume`(M1 프로브 실측)를 argv 에 **실제로** 적용한다는 선언. 세션 층은 이것이
    # 있어야 재개 가능으로 내건다 — 토큰을 받기만 하고 버리는 어댑터가 재개를 광고하면 루프 노드가
    # 조용히 기억을 잃는다(검토 루프 2 #1).
    supports_manifest_resume = True
    # 능력 선언(A-13) — 프롬프트는 argv(`-p`), 노드 `mcp` 는 안 씀, 권한은 `--permission-mode` 로 세 단 모두
    prompt_channel = "argv"
    consumes_mcp = False
    enforces_permission = "enforced"
    # 네트워크(D403) — plan 은 읽기 도구 허용 목록에 웹 도구가 들고 빠져 둘 다 건다(셸 도구가 없다). edits·full 의 차단은 벤더 스위치가 웹 도구만 끈다
    network_levels = {"read": {"allow": "enforced", "deny": "enforced"},
                      "write": {"allow": "enforced", "deny": "partial"}}
    fanout_controls = ("off", "max_concurrent")       # 깊이는 벤더가 1 로 고정한다

    def __init__(self, model_entry: dict[str, Any]):
        super().__init__(model_entry)
        self.command = model_entry.get("command", "grok")
        self.cli_model = model_entry.get("cli_model")

    async def call(
        self,
        prompt: str,
        node_spec: dict[str, Any],
        workspace_dir: Path,
        *,
        resume_token: Optional[str] = None,
        timeout: Optional[float] = None,
        artifacts_dir: Optional[Path] = None,
        shared_workspace: bool = False,
        context_md: Optional[str] = None,
        permission: str = DEFAULT_PERMISSION,
        system_prompt: Optional[str] = None,
        on_progress: Optional[Callable[[dict], None]] = None,
    ) -> AdapterResult:
        inherit = harness_mode_of(node_spec) == INHERIT
        env = clean_env()  # .env API 키 미상속(감사 수정)
        command, home = await asyncio.to_thread(grok_binary, self.command), person_grok_home()
        # 판마다 막는 길이 다르다(`_EDITS_ALLOW` · `SCHEDULER_TOOLS`). plan 은 세 판이 같은 인자로 지켜 판을 묻지 않는다
        version = None if permission == "plan" else await asyncio.to_thread(current_version, command)
        if inherit:
            command = self.command
        else:                                                                 # `command` 는 `grok_binary` 의 것이다 - 격리 홈이 판을 바꾸지 않게(D862)
            try:
                home = await asyncio.to_thread(isolated_grok_home, instance=node_spec.get("id") if context_md else None)
                env = await asyncio.to_thread(isolation_env, "grok", home=home, env=env)
            except grok_settings.Unreadable as error:                         # 사람이 건 제한을 다 옮기지 못했다 - 제한 없이 돌지 않는다
                return AdapterResult(text="", duration=0.0, ok=False, error=str(error)[:500])
        grok_env(env)
        # 상속 모드(D111)는 실홈 그대로다 — 개인 CLAUDE.md·스킬·MCP·메모리가 곧 그 에이전트의 하네스다.

        # 관전이 있으면 Messages wire 스트림으로 돌려 **도는 동안**의 생각·도구·편집을 흘려보낸다(claude 와 같은 규칙).
        # 없으면 끝에 객체 하나(`json`) — 표시 대상이 아닌 호출에서 스트림을 켤 이유가 없다.
        streaming = on_progress is not None
        args = [
            command,
            "--output-format", "streaming-messages-json" if streaming else "json",
            "--no-alt-screen",
            # 격리: cross-session 개인 메모리 미주입/미축적 · 상속: 자기 메모리 그대로(D111)
            *([] if inherit else isolation_args("grok")),
            # 실행 권한(D80) — plan=읽기전용 · edits=작업 폴더 안의 편집만 · full=권한 우회(헤드리스 기본).
            # grok --permission-mode 는 default|acceptEdits|auto|dontAsk|bypassPermissions|plan
            # 을 받는다(2026-08-04 `grok --help` 실측).
            "--permission-mode", _PERM_MODE[permission],
        ]
        network = network_of(node_spec)
        fanout = native_fanout(self.model_entry, node_spec)
        if permission == "plan":
            args += plan_args(network)
        elif permission == "edits":
            args += edits_args(version, fanout=fanout != "off")
        if network is False:
            args += ["--disable-web-search"]        # 웹 검색·열람 도구를 벤더 스위치로 끈다(D402) — 셸 명령의 네트워크는 못 막는다
        # 노드별 submodel 이 registry 기본(cli_model)보다 우선
        # 상속 모드는 비우면 자기 설정 — 노드가 안 정하면 `-m` 을 안 보낸다(D111).
        submodel = (node_spec.get("model") or {}).get("submodel") or (None if inherit else self.cli_model)
        if submodel:
            args += ["-m", submodel]
        await asyncio.to_thread(fence_models, env, home, submodel)
        # 동적 워크플로(workflow) = 강도 축이 아니라 실행 방식이다. **강도와 독립**이라
        # (axis=toggle) `--rules` 와 `--reasoning-effort` 를 함께 보낼 수 있다:
        # 팬아웃한 자식들을 각각 high 로 굴리는 식.
        # plan 에서는 켜지 않는다 — 워크플로의 자식은 파일을 고칠 수 있고 위에서 `workflow` 도구를 목록에서 뺐다.
        if fanout == "on" and permission != "plan":
            args += ["--rules", _WORKFLOW_RULES]
        if fanout == "off" or permission == "plan":
            # 자식 세션과 워크플로는 **기본이 켜짐**이다(공식 subagents·configuration 문서) — 안 켠 노드도 그 안에서
            # 팬아웃할 수 있었다. 끄는 스위치 셋을 같이 건다(D130). 2026-09-28 실측(1.0.13, 스트림 init 의 tools):
            # `spawn_subagent`·`workflow` 가 목록에서 빠진다. 2.0.25 에서는 `--no-subagents` 만으로 모자랐다 - `Task` 는 빠지지만 `Execute` 의
            # `host.agent()` 가 남는다. `GROK_WORKFLOWS=0` 이 `Execute` 를 뺀다(2026-12-25 실측). plan 도 같은 셋을 건다(둘째 줄).
            if permission != "plan":
                args += ["--no-subagents", *([] if _is_2x(version) else ["--disallowed-tools", ",".join(SCHEDULER_TOOLS)])]
            env.update(NO_FANOUT_ENV)
        if fanout != "off":
            limit = fanout_limits(node_spec).get("max_concurrent")
            if limit:
                # 자식의 동시 샘플링 호출 상한(설정 `[subagents] sampling_limit` 의 env). 설정 덮어쓰기(`GROK_CONFIG`)는
                # 이 판에서 `subagents`·`workflows` 절을 받지 않는다 — `grok inspect` 가 "set but ignored" 라고 답한다.
                env["GROK_SUBAGENT_SAMPLING_LIMIT"] = str(limit)
                # 2.0.25 는 위 이름을 듣지 않았다(상한 1 에 자식 넷이 함께 돌았다). 1.0.116 과 2.x 는 이 이름을 듣고, 1.0.13 은 위의 이름만 안다(2026-12-25 실측)
                env["GROK_MAX_CONCURRENT_SUBAGENTS"] = str(limit)
        if node_spec.get("effort"):
            args += ["--reasoning-effort", str(node_spec["effort"])]
        # JSON 노드의 출력 계약을 벤더가 강제하게 한다(D130). 2026-09-28 실측(1.0.13): 두 출력 형식 모두에서 답(`text`·
        # `result`)이 스키마에 맞는 JSON 글로 오고 객체는 `structuredOutput`·`structured_output` 에 따로 실린다.
        # 상한은 싣지 않는다 — xAI 의 구조화 출력은 글의 `maxLength` 를 받지 않는다(docs.x.ai, Structured Outputs). Claude Code 는 스스로 재고 고쳐 답한다(2026-12-25 실측, 2.1.355).
        schema = native_schema(node_spec, limits=False)
        if schema is not None:
            args += ["--json-schema", json.dumps(schema, ensure_ascii=False)]
        # 재개(D108): `--resume <id>`(2026-09-03 `grok --help` 실측: `--resume`/`--continue`/
        # `--session-id`). 실측 manifest(engine.resume.args)가 있으면 그것이 이긴다.
        session_token = None
        if node_spec.get("memory") == "session" and resume_token:
            hint = engine_hint(node_spec, "resume")
            tpl = fill_args((hint or {}).get("args"), {"session": resume_token, "prompt": ""},
                            drop_empty=("prompt",))
            if tpl:
                args += tpl
                session_token = resume_token
            elif self.supports_session:
                args += ["--resume", resume_token]
                session_token = resume_token
        # grok 은 print 모드에 system 채널이 없어 Nabla 정체성·노드 role 을 프리앰블로 붙인다
        args += ["-p", preamble_prompt(prompt, system_prompt, context_md)]

        def _line(ln: str) -> None:
            for ev in stream_events(ln, audit=True):
                on_progress({**ev, "node": node_spec.get("id")})

        # 작업 폴더의 설정이 스스로 시작하는 것(D890). 격리 홈에는 믿는 폴더가 없어 본디 읽지 않지만, 1.0 앞의 판은 묻지 않고 시작하고 드라이브는 늘 믿는다
        left_out = await asyncio.to_thread(folder_trust.left_out, workspace_dir, "grok")
        if left_out:
            try:
                args, env = await asyncio.to_thread(without_project, args, env, workspace_dir)
            except folder_trust.FolderTrustError as exc:
                return AdapterResult(text="", duration=0.0, ok=False, error=exc.detail)
        tell_status(on_progress, node_spec, left_out if inherit else None)

        res = await run_cli(
            args, cwd=workspace_dir, env=env, input_text=None, timeout=timeout,
            on_line=_line if streaming else None,
            # Chat 이 다시 실은 앞 대화(D535) — 러너가 노드 사본에 실은 글. 새 세션의 프롬프트에만 있다
            replay=node_spec.get(REPLAY_KEY) if session_token is None else None,
        )
        if res.timed_out:
            return AdapterResult(text="", duration=res.duration, ok=False, error="timeout", raw=res.stderr)
        out = self._parse(res)
        refused = _refusal(res.stderr) or (out.error if "stop reason 'cancelled'" in (out.error or "") else "")
        if permission == "edits" and not _is_2x(version) and not out.ok and refused:
            out = replace(out, error=(                        # 새로 지어야 재시도 판정도 이 글로 다시 선다
                f"Editing files without full access needs Grok Build 2.x, and this is {f'Grok {version}' if version else 'a version Nabla could not read'}."
                f" Update Grok Build, or give this agent full access. ({refused})")[:500])
        if out.session_token is None:
            out.session_token = session_token
        return out

    def _parse(self, res) -> AdapterResult:
        raw = res.stdout + res.stderr
        obj = _final_object(res.stdout)
        if obj is None:
            err = (res.stderr.strip() or res.stdout.strip() or "grok failed")[:500]
            return AdapterResult(text="", duration=res.duration, ok=False, error=err, raw=raw)
        tokens, cost = _spend(obj)
        session = obj.get("sessionId") or obj.get("session_id")
        if obj.get("type") == "error":
            # 기동·프롬프트 실패는 `{"type":"error","message":…}` 다(모르는 모델 id 등, 2026-09-28 실측) — 예전엔
            # `text` 가 없다는 것만 보고 "grok: empty response" 로 읽어 사유를 잃었다. 쓴 토큰이 있으면 같이 온다.
            msg = str(obj.get("message") or obj.get("error") or "grok failed").strip()
            return AdapterResult(text="", duration=res.duration, tokens=tokens, cost_usd=cost, raw=raw,
                                 ok=False, error=msg[:500], session_token=session)
        # `json` 은 text·stopReason, 스트림의 result 줄은 result·stop_reason 이다
        text = str(obj.get("text") or obj.get("result") or "").strip()
        structured = obj.get("structuredOutput") if "structuredOutput" in obj else obj.get("structured_output")
        if not text and isinstance(structured, dict):
            text = json.dumps(structured, ensure_ascii=False)
        err = obj.get("error")
        if err is None and (obj.get("is_error") or str(obj.get("subtype") or "").startswith("error")):
            errors = obj.get("errors")
            said = "; ".join(str(e) for e in errors) if isinstance(errors, list) and errors else text
            err = said or f"grok error ({obj.get('subtype') or 'unknown'})"
        stop = obj.get("stopReason") or obj.get("stop_reason")
        if err is None and stop and stop != "end_turn":
            # 턴이 끝까지 가지 못했다(D116) — `cancelled`(승인이 필요한 호출을 물을 사람이 없다)·`max_tokens`·
            # `max_turn_requests`·`refusal`. 그 턴의 text 는 중간 서술이다("I'll run the shell command…", 실측).
            err = f"grok: the turn ended with stop reason '{stop}'" + (f" — {text[:300]}" if text else "")
        refused = _refusal(res.stderr)
        if err is not None and refused:
            err = f"{str(err)[:200]} ({refused})"
        ok = res.returncode == 0 and err is None and bool(text)
        return AdapterResult(
            text=text if ok else "", duration=res.duration, tokens=tokens, cost_usd=cost, raw=raw,
            ok=ok, error=(str(err)[:500] if err else (None if ok else "grok: empty response")),
            session_token=session,
        )


# 도구 인자에서 "어디를 건드리는가"를 찾을 후보 키(2026-09-28 스트림 실측: read_file=target_file, write=file_path)
_TARGET_KEYS = ("target_file", "file_path", "path", "target_directory", "command", "pattern", "query", "url")
# 파일을 **바꾸는** 도구 — 화면에서 읽기와 구분해 표시한다. `Delete` 는 2.x 에서 생겼고 스트림에도 이 이름으로 온다(2026-12-25)
_WRITE_TOOLS = frozenset({"write", "search_replace", "Delete"})
# 바뀐 줄 수를 인자에서 셀 수 있는 도구 — `write` 는 파일 전체(`content`, 같은 실측). `search_replace` 의 인자는 재지 않아 세지 않는다
_LINE_COUNTERS = {"write": progress.written}


def _refusal(stderr: str) -> str:
    """턴이 승인 때문에 끊겼으면 CLI 가 말한 까닭 한 줄(1.0.116 · 2.x 의 stderr: "permission required: Write `a.txt` was not run, as …"). 없으면 빈 글."""
    for line in reversed((stderr or "").splitlines()):
        at = line.find("permission required:")
        if at >= 0:
            return line[at:].strip()[:260]
    return ""


def stream_events(line: str, *, audit: bool = False) -> list[dict[str, Any]]:
    """`streaming-messages-json` 한 줄 → 진행 조각들(블록 순서대로, D533). 표시할 게 없으면 빈 목록.

    모양은 claude 의 stream-json 과 같다(`assistant` 줄의 `message.content[]` 에 thinking·tool_use·text, `user` 줄의 tool_result).
    도구 이름과 인자 키가 달라 표만 따로 둔다.
    """
    try:
        obj = json.loads(line)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(obj, dict):
        return []
    events = progress.messages_events(obj, source="grok", target_keys=_TARGET_KEYS, write_tools=_WRITE_TOOLS,
                                      counters=_LINE_COUNTERS)
    return [strip_audit_fields(event, audit=audit) for event in events]


def _final_object(stdout: str) -> Optional[dict[str, Any]]:
    """답이 든 객체 — `json` 은 stdout 전체, 스트림은 마지막 `result`(또는 `error`) 줄. 없으면 None.

    형식을 플래그로 가르지 않고 **출력으로** 가른다: 관전이 있는 호출에도 기동 실패는 객체 하나로 끝난다.
    """
    try:
        obj = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        obj = None
    if isinstance(obj, dict) and obj.get("type") not in ("system", "assistant", "user"):
        return obj
    for ln in reversed(stdout.splitlines()):
        ln = ln.strip()
        if not ln.startswith("{") or '"type"' not in ln:
            continue
        try:
            row = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("type") in ("result", "error"):
            return row
    return None


def _spend(obj: dict[str, Any]) -> tuple[dict[str, Any], Optional[float]]:
    """결과 객체 → (tokens, cost_usd). 규약은 모듈 독스트링 — 입력은 캐시를 더해 총 입력으로 맞춘다.

    캐시 칸이 아예 없는 usage(옛 판)는 옛 모양 그대로 둔다 — 없는 값을 0 으로 지어내지 않는다.
    """
    usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
    tokens: dict[str, Any] = {"input": usage.get("input_tokens"), "output": usage.get("output_tokens"),
                              "total": usage.get("total_tokens")}
    uncached, out = _count(usage.get("input_tokens")), _count(usage.get("output_tokens"))
    has_cache = "cache_read_input_tokens" in usage or "cache_creation_input_tokens" in usage
    if has_cache and uncached is not None:
        cached = (_count(usage.get("cache_read_input_tokens")) or 0) + (_count(usage.get("cache_creation_input_tokens")) or 0)
        tokens["input"] = uncached + cached
        tokens["cached"] = cached
    if _count(tokens["total"]) is None and _count(tokens["input"]) is not None and out is not None:
        tokens["total"] = tokens["input"] + out          # 스트림의 result.usage 에는 total_tokens 가 없다
    turns = _count(obj.get("num_turns"))
    if turns:
        tokens["requests"] = turns
    if obj.get("usage_is_incomplete"):
        # 자식 세션의 사용량을 다 못 모았다(공식 문서) — 합계는 하한이다
        tokens["incomplete"] = True
    cost = obj.get("total_cost_usd")
    # 스트림은 비용을 모르면 0 을 싣는다("fail-closed-to-zero") — 0 은 공짜가 아니라 모른다는 뜻이다
    cost = float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0 else None
    return tokens, cost
