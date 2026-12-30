"""Kimi Code CLI 어댑터(신형 standalone `kimi`).

헤드리스: `kimi -p <prompt> --output-format stream-json` — print 모드는 auto permission
이 기본이라 승인 프롬프트 없이 도구를 실행한다(정적 deny 규칙은 유효). 격리:
KIMI_CODE_HOME 을 크레덴셜(credentials/ + oauth/) + config 만 담은 throwaway dir 로
지정(개인 sessions/skills 미주입). kimi 는 세션 미지원으로 배선(supports_session:false)
→ memory:session 은 stateless 로 강등.

effort: 노드 effort 는 KIMI_MODEL_THINKING_EFFORT 환경변수로 전달 — wire 의
thinking.effort 를 정한다. 격리 기본인 K3.2 Flash 는 생각하기가 항상 켜지고
low|high|max 를 받는다(기본 high). 모델별 강도는 카탈로그에서 읽는다.
동적 워크플로 값(swarm)만은 강도 축이 아니라 모드라, env 대신 Swarm Mode 리마인더를
프리앰블로 주입한다(_SWARM_REMINDER · registry dynamic_workflow 참조).

모드(실측): auto = cwd 워크스페이스에 실제 파일 작업(진짜 auto). plan = **도구를 뺀다**(D130) — 신형
CLI 는 -p 와 --plan 조합을 기동 시 거부해서(2.1.1 에서도 그대로) 네이티브 plan flag 를 못 쓴다. 대신 읽기 도구만
남긴다: 격리 홈의 `config.toml` 에 전역 허용 목록(`[tools] enabled`)을 쓰고, 새 세션은 같은 목록의 에이전트 파일을
`--agent-file` 로 메인 에이전트에 묶는다(`_PLAN_TOOLS`). edits 는 여전히 프롬프트 꼬리뿐이다 — print 모드는 auto 다.
네이티브 팬아웃을 끄는 것도 같은 길이다 — 자식 도구 둘(`_FANOUT_TOOLS`)을 차단 목록에 넣는다.

토큰: stream-json stdout 에는 usage 이벤트가 없다(assistant 메시지만). 대신 이번 호출이
남긴 세션 wire.jsonl 의 usage.record 이벤트({inputOther, output, inputCacheRead,
inputCacheCreation} — 레코드당 API 1회 실측)를 **전부 합산**해 수거한다. 신형 wire 경로:
sessions/<wd>/session_*/agents/<agent>/wire.jsonl — 서브에이전트 wire 도 함께 합산.

세션 격리(감사 [12]): 공유 홈 하나에 세션이 누적되면 mtime 창(started-1s) 필터가
직전 노드(1초 미만 간격)·동시 호출(병렬 앙상블/spawn)의 wire 까지 통과시켜 토큰이
체계적으로 과대집계된다. 그래서 **호출별 전용 홈** 에 정제한 설정을 복사하고 크레덴셜을 연결해 실행 —
이번 호출의 세션만 그 홈에 생기므로 구조적으로 이번 호출 분만 합산된다. 세션 dir 은 종료 후
base/sessions/ 로 옮겨 usage.kimi_usage 의 일/주 사용량 원장(kimi-code-home*/sessions 스캔)을
보존한다.

⚠️ **크레덴셜만은 복사하지 않고 실홈을 링크한다**(isolation._link_dir). 액세스 토큰 수명이
900초라 노드 하나가 오래 돌면 그 안에서 여러 번 갱신되는데, 사본에 쓴 갱신분은 호출 dir 과
함께 삭제되고 실홈은 옛 토큰 그대로 남는다. 2026-08-05 실측: coder 가 65분 완주하는 동안
토큰이 계속 회전했고, 다음 노드(code_verifier)가 **이미 소비된 refresh_token** 을 든 사본으로
갱신을 시도해 1초 만에 `auth.login_required` 로 죽어 런 전체가 실패했다.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
import time
import tomllib
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from backend import folder_trust
from backend.executor.adapters import progress
from backend.executor.adapters.base import (
    DEFAULT_PERMISSION, Adapter, AdapterResult, engine_hint, fill_args, network_of, tell_status)
from backend.executor.adapters.cli_common import clean_env, preamble_prompt, run_cli, strip_audit_fields
from backend.chat_replay import REPLAY_KEY
from backend.executor.adapters.isolation import (
    INHERIT, KIMI_NO_WATCH, PERSONAL_TOML_ROOT_KEYS, PERSONAL_TOML_TABLES, _copy_if, _link_dir, copy_vendor_config,
    harness_mode_of, home_name, isolated_kimi_code_home, isolation_args, isolation_env)
from backend.single import fanout_limits, native_fanout

# Swarm Mode 진입 리마인더 — **kimi CLI 자신의 enter_reminder 원문**(바이너리 실측 추출).
# 우리가 새로 쓴 지시가 아니라 대화형 `/swarm` 이 주입하는 바로 그 텍스트라, 헤드리스에서도
# 대화형과 같은 행동이 나온다. 임의로 고쳐 쓰지 말 것 — 고치는 순간 두 경로가 갈린다.
_SWARM_REMINDER = """## Swarm Mode

You are now in "agent swarm" mode. The user may send tasks that require a large number of parallel subagents.

## Workflow

You do not need to use TodoList to record this workflow.

1. First, you may need to do a small amount of exploratory work before deciding how to divide the task across subagents. You may not need subagents during this exploratory phase.

2. After exploring, if you are convinced no subagent is needed to complete the task, tell the user why and wait for further instructions; otherwise, continue with the appropriate delegation.

3. Once you have enough context, do not handle the main work yourself. Use AgentSwarm with a `prompt_template` containing the `{{item}}` placeholder and an `items` array for the requested or appropriate number of subagents, partitioning the problem so each item gives one subagent a distinct part of the work. Pass `subagent_type` when the whole swarm should use a non-default subagent profile.

## Coordination

- Give each subagent a distinct scope of work.
- Avoid duplicating work across subagents.
- Avoid assigning conflicting changes or responsibilities to different subagents.
- Remember that subagents have your full capabilities. Do not overload their prompts with excessive detail; only describe the necessary background and each subagent's specific task.
- Unless the user explicitly specifies a lower limit, do not try to conserve the number of agents. AgentSwarm supports up to 128 subagents and queues launches automatically, so decompose work as finely as possible while keeping subagent responsibilities non-conflicting; combine tasks only when they are genuinely inseparable. If the subagents only need to read, inspect, or report back without making changes, their scopes may overlap slightly."""


# plan 의 천장(D130) — 읽기 전용 노드에 남길 도구. 이름은 공식 도구 문서의 것이고 대소문자를 가린다(`read` 는 아무것도
# 안 맞는다). 허용 목록이라 여기 없는 도구(Write·Edit·Bash·Agent·AgentSwarm·Skill·Cron*·MCP)는 전부 빠진다.
_PLAN_TOOLS = ("Read", "Grep", "Glob", "ReadMediaFile", "WebSearch", "FetchURL", "TodoList")
# 네이티브 팬아웃을 끌 때 빼는 도구(D130) — 자식 하나(`Agent`)와 떼(`AgentSwarm`). swarm 을 끄는 공식 스위치는 없다
# (`-p` 는 `/swarm` 을 안 읽고 설정에도 키가 없다) — 도구를 목록에서 빼는 것이 끄는 길이다.
_FANOUT_TOOLS = ("Agent", "AgentSwarm")

# `${base_prompt}` 는 kimi 가 채우는 자리다 — 기본 시스템 프롬프트를 그대로 두고 도구만 줄인다(공식 agents 문서).
_AGENT_HEAD = "---\nname: nabla-node\ndescription: A Nabla node with a reduced tool set.\n"
_AGENT_TAIL = "subagents: []\n---\n\n${base_prompt}\n"


# 네트워크 요청(D402)에 걸리는 도구 — 차단이면 허용 목록(plan)에서 빼고 차단 목록(edits·full)에 넣는다. 허용(True)·정해지지 않음(None)은 종전 그대로다:
# plan 의 허용 목록에는 이미 들어 있고, edits·full 은 도구 전부가 열려 있다.
_WEB_TOOLS = ("WebSearch", "FetchURL")


def _tool_policy(permission: str, fanout: str,
                 network: Optional[bool] = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """이 호출의 도구 정책 — (허용 목록, 차단 목록). 둘 다 비면 벤더 기본이다."""
    if permission == "plan":
        # 허용 목록에 자식 도구가 없다 — 팬아웃도 같이 꺼진다
        return tuple(t for t in _PLAN_TOOLS if network is not False or t not in _WEB_TOOLS), ()
    deny = (_FANOUT_TOOLS if fanout == "off" else ()) + (_WEB_TOOLS if network is False else ())
    return (), deny


def _yaml_list(key: str, names: tuple[str, ...]) -> str:
    return f"{key}:\n" + "".join(f"  - {name}\n" for name in names)


def _agent_file(folder: Path, allow: tuple[str, ...], deny: tuple[str, ...]) -> Path:
    """도구를 줄인 메인 에이전트 정의를 `folder` 에 쓴다 — `--agent-file` 로 이 호출에만 묶는다."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "nabla-node.md"
    body = (_AGENT_HEAD + (_yaml_list("tools", allow) if allow else "")
            + (_yaml_list("disallowedTools", deny) if deny else "") + _AGENT_TAIL)
    path.write_text(body, encoding="utf-8", newline="")
    return path


def _tool_config(src: Path, dst: Path, allow: tuple[str, ...], deny: tuple[str, ...]) -> None:
    """격리 홈의 설정에 전역 도구 스위치(`[tools]`)를 건다 — 재개한 세션과 자식 에이전트에도 걸리는 쪽이다.

    사용자의 `[tools]` 가 있으면 걷고 우리 것을 쓴다(같은 표가 둘이면 TOML 오류로 기동이 안 된다). 정제를 증명하지
    못해 사본이 없으면 도구 스위치만 든 설정이 남는다 — 모델 정의가 없어 기동이 실패한다(천장을 못 거는 채로
    도는 것보다 낫다).
    """
    ok = copy_vendor_config(src, dst, drop_tables=PERSONAL_TOML_TABLES | {"tools"},
                            drop_root_keys=PERSONAL_TOML_ROOT_KEYS | {"tools"})
    text = dst.read_text(encoding="utf-8") if ok and dst.is_file() else ""
    lines = [text.rstrip(), "", "[tools]"]
    if allow:
        lines.append("enabled = [" + ", ".join(json.dumps(name) for name in allow) + "]")
    if deny:
        lines.append("disabled = [" + ", ".join(json.dumps(name) for name in deny) + "]")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join([*lines, ""]).lstrip("\n"), encoding="utf-8", newline="")


#: 쓰는 중이거나 쓰다 만 믿음 기록 - Kimi 도 건너뛴다
_HALF_WRITTEN = re.compile(r".*\.tmp\.\d+\.[0-9a-f]+")


def _trusts(home: Path, folder: str | Path) -> bool:
    """Kimi Code 가 스스로 이 폴더를 믿는가 - 사람이 물음을 꺼 두었거나(`[workspace] requireTrust`, 두 이름 가운데 뒤의 것) 이 프로젝트를 믿은 기록이 있다. 환경으로는 되돌리지
    못한다(2.11.0 실측)."""
    reading = "Kimi Code's config.toml"
    try:
        try:
            said = tomllib.loads((home / "config.toml").read_text(encoding="utf-8-sig")).get("workspace")
        except FileNotFoundError:
            said = None
        asks = [value for name, value in said.items() if name in ("requireTrust", "require_trust")] if isinstance(said, dict) else []
        reading = "Kimi Code's list of trusted projects"
        try:
            kept = [path for path in (home / "workspace-trust").iterdir() if path.is_file() and not _HALF_WRITTEN.fullmatch(path.name)]
        except (FileNotFoundError, NotADirectoryError):
            kept = []
        roots = [json.loads(path.read_text(encoding="utf-8-sig"))["root"] for path in kept]
        return asks[-1:] == [False] or folder_trust.listed(folder, map(str, roots))
    except (OSError, ValueError, KeyError, TypeError):
        raise folder_trust.FolderTrustError(folder_trust.UNREAD.format(what=reading)) from None


def without_project(argv: list[str], env: dict[str, str], folder: str | Path) -> dict[str, str]:
    """프로젝트의 설정 없이 띄우는 환경(D890)."""
    folder_trust.needs(argv[0], "Kimi Code", "2.9")
    if _trusts(Path(os.path.join(folder, env.get("KIMI_CODE_HOME") or Path.home() / ".kimi-code")), folder):
        raise folder_trust.FolderTrustError(folder_trust.ITSELF.format(name="Kimi Code"))
    return {**env, **KIMI_NO_WATCH, "KIMI_CODE_TRUST_WORKSPACE": "0"}


def in_window(env: dict[str, str], folder: str | Path, state: str) -> dict[str, str]:
    """사람이 보는 창을 띄우는 환경(D890).

    Kimi 의 창은 처음 보는 프로젝트마다 믿을지 묻고, 믿지 않으면 끝난다. 믿지 않은 채로 여는 길이 없다(2.0.2 ~ 2.11.1). 시작할 것이 없는 폴더와 사람이 Nabla 에서 믿은 프로젝트에서는
    이 프로그램에만 믿는다고 말해 묻지 않게 한다. Kimi 의 믿음 기록에는 아무것도 적지 않는다. 2.3 보다 오래된 판은 이 말을 몰라 그대로 묻고, 그 답은 사람의 몫이다.
    시작하는 것은 없어도 프로젝트가 묻지 않고 쓰게 한 도구가 있으면 Kimi 의 물음을 사람에게 남긴다 - 믿으면 그 허락이 듣는다."""
    if state in folder_trust.LEFT_OUT:
        raise folder_trust.FolderTrustError(folder_trust.NO_WINDOW.format(name="Kimi Code"))
    if state == "none" and folder_trust.holds(folder, "kimi"):
        return env
    return {**env, "KIMI_CODE_TRUST_WORKSPACE": "1"}


class KimiCLIAdapter(Adapter):
    # manifest `engine.resume`(M1 프로브 실측)를 argv 에 **실제로** 적용한다는 선언. 세션 층은 이것이
    # 있어야 재개 가능으로 내건다 — 토큰을 받기만 하고 버리는 어댑터가 재개를 광고하면 루프 노드가
    # 조용히 기억을 잃는다(검토 루프 2 #1).
    supports_manifest_resume = True
    # 능력 선언(A-13) — 프롬프트는 argv(`-p`), 노드 `mcp` 는 안 씀. 권한은 plan 만 도구 허용 목록으로 걸고(D130)
    # edits 는 프롬프트 꼬리뿐이다(print 모드가 auto) — 그래서 partial.
    prompt_channel = "argv"
    consumes_mcp = False
    enforces_permission = "partial"
    permission_levels = {"full": "enforced", "edits": "prompt-only", "plan": "enforced"}
    # 네트워크(D403) — plan 은 도구 허용 목록에서 웹 도구 둘(WebSearch·FetchURL)을 넣고 빼므로 둘 다 건다. edits·full 의 차단은 그 둘만 빼고
    # 셸 명령의 네트워크는 못 막는다(partial)
    network_levels = {"read": {"allow": "enforced", "deny": "enforced"},
                      "write": {"allow": "enforced", "deny": "partial"}}
    fanout_controls = ("off", "max_concurrent")       # 내장 자식은 더 아래로 위임하지 못한다 — 깊이는 걸 것이 없다

    def __init__(self, model_entry: dict[str, Any]):
        super().__init__(model_entry)
        self.command = model_entry.get("command", "kimi")
        self.cli_model = model_entry.get("cli_model")

    @classmethod
    def resume_keeps_tool_policy(cls, node_spec: dict[str, Any]) -> bool:
        # 격리 모드는 호출별 홈의 전역 도구 스위치(`_tool_config`)가 재개한 세션에도 닿는다. 상속 모드는 실홈에 쓰지 않고(D111) `--agent-file` 은 `-S` 와 못 쓰니,
        # 재개한 세션은 처음 묶인 에이전트의 도구 그대로다 - 이번 호출의 제한이 닿는다고 적으면 거짓이다(D406)
        return harness_mode_of(node_spec) != INHERIT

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
        fanout = native_fanout(self.model_entry, node_spec)
        allow, deny = _tool_policy(permission, fanout, network_of(node_spec))
        # 계정 폴더(D173 · D721) - 세션이 `_account` 로 실은 Kimi 계정. 없으면 기본 계정(KIMI_CODE_HOME 또는 ~/.kimi-code)이다
        from backend.accounts import store as accounts
        selected = accounts.selected(node_spec, "kimi")
        if selected is not None and not selected.is_dir():
            return AdapterResult(text="", duration=0.0, ok=False, error=accounts.MISSING_FOLDER)
        if inherit:
            # D111 — 자기 하네스 그대로: 실 KIMI_CODE_HOME 을 쓰고 거기에 아무것도 쓰지 않는다. 역할은 프리앰블.
            base = home = selected or Path(os.environ.get("KIMI_CODE_HOME") or (Path.home() / ".kimi-code"))
            env = {**clean_env(), **KIMI_NO_WATCH}
            if selected is not None:
                env["KIMI_CODE_HOME"] = str(selected)
            # 작업 폴더의 설정이 스스로 시작하는 것(D890). 격리 홈은 그 폴더를 믿지 않는다(`isolation_env`)
            left_out = await asyncio.to_thread(folder_trust.left_out, workspace_dir, "kimi")
            if left_out:
                try:
                    env = await asyncio.to_thread(without_project, [self.command], env, workspace_dir)
                except folder_trust.FolderTrustError as exc:
                    return AdapterResult(text="", duration=0.0, ok=False, error=exc.detail)
            tell_status(on_progress, node_spec, left_out)
        else:
            # 계정 노드는 계정별 격리 홈(`accounts.isolated_instance`) - 두 계정의 자격 링크가 한 폴더를 두고 다투지 않게
            base = await asyncio.to_thread(
                isolated_kimi_code_home,
                **({"real": selected} if selected is not None else {}),
                instance=accounts.isolated_instance({"id": home_name(node_spec, context_md)}, selected) if selected is not None or context_md else None)
            # 호출별 세션 격리(감사 [12], 모듈 docstring 참조) — base 의 크레덴셜·config 만
            # 전용 홈으로 복사해 실행. 이번 호출의 wire.jsonl 만 여기 남는다.
            home = base.parent / f"{base.name}-call-{uuid.uuid4().hex[:8]}"
            home.mkdir(parents=True, exist_ok=True)
            try:
                _copy_if(base / "device_id", home / "device_id")
                # base 가 이미 정제본이지만(isolated_kimi_code_home) 한 번 더 — 호출별 홈에 개인 훅·MCP 가 실리지 않게(D117)
                copy_vendor_config(base / "config.toml", home / "config.toml")
                if allow or deny:
                    _tool_config(base / "config.toml", home / "config.toml", allow, deny)
                # ⚠️ 크레덴셜은 복사하지 않는다 — base 가 이미 실홈을 가리키는 링크이고, 여기서
                # 한 겹 더 복사하면 이 호출 중에 갱신된 토큰이 **호출 dir 과 함께 삭제**된다.
                # 그게 2026-08-05 사고의 실제 경로였다: coder 가 65분간 토큰을 여러 번 갱신했는데
                # 실홈은 옛 토큰 그대로였고, 다음 노드가 소비된 refresh_token 으로 죽었다.
                _link_dir(base / "credentials", home / "credentials")
                _link_dir(base / "oauth", home / "oauth")
            except BaseException:
                # 준비가 실패하면(링크 불가 등) 호출별 홈이 아래 finally 에 닿기 전이라 남는다(A-21) — 여기서 거둔다.
                # rmtree 는 링크·junction 을 따라 들어가지 않는다(_link_dir 주석).
                shutil.rmtree(home, ignore_errors=True)
                raise
            env = isolation_env("kimi", home=home, env=clean_env())
        # 노드별 추론 강도(effort) — K3 low|high|max. wire thinking.effort 강제(thinking on 한정)
        if node_spec.get("effort"):
            env["KIMI_MODEL_THINKING_EFFORT"] = str(node_spec["effort"])
        # 동적 워크플로(swarm) 는 thinking 강도와 **독립된 축**이다(axis=toggle) — K3 high 로
        # 생각하면서 동시에 스웜을 돌릴 수 있다. 그래서 effort 를 대체하지 않는다.
        # plan 에서는 켜지 않는다 — 자식은 파일을 고칠 수 있고 위에서 자식 도구를 목록에서 뺐다.
        swarm = fanout == "on" and permission != "plan"
        limit = fanout_limits(node_spec).get("max_concurrent") if fanout != "off" else None
        if limit:
            env["KIMI_CODE_AGENT_SWARM_MAX_CONCURRENCY"] = str(limit)     # 기본은 상한 없음(공식 env-vars 문서)

        # 노드별 submodel 이 registry 기본(cli_model)보다 우선
        # 상속 모드는 비우면 자기 설정 — 노드가 안 정하면 `-m` 을 안 보낸다(D111).
        submodel = (node_spec.get("model") or {}).get("submodel") or (None if inherit else self.cli_model)
        args = [self.command]
        if submodel:
            args += ["-m", submodel]
        args += ["--output-format", "stream-json"]
        # 재개(D108): `-S <id>`(2026-09-03 `kimi --help` 실측: "Resume a session"). 실측
        # manifest(engine.resume.args)가 있으면 그것이 이긴다. 토큰은 스트림의 session id 줄.
        session_token = None
        if node_spec.get("memory") == "session" and resume_token:
            hint = engine_hint(node_spec, "resume")
            # `{prompt}` 자리는 비운다(그 값과 앞의 `-p` 는 fill_args 가 뺀다) — 프롬프트는 아래
            # 프리앰블 `-p` 하나로만 나간다. 안 그러면 `-p` 가 두 번 나간다(검토 루프 1 #1).
            tpl = fill_args((hint or {}).get("args"), {"session": resume_token, "prompt": ""},
                            drop_empty=("prompt",))
            if tpl:
                args += tpl
                session_token = resume_token
            elif self.supports_session:
                args += ["-S", resume_token]
                session_token = resume_token
        if not inherit:
            args += isolation_args("kimi", skills_dir=home / "skills-none")
        # permission(D80): 신형 CLI 가 -p 와 --plan/--auto 를 같이 못 받는다 — 네이티브 flag 는 없다.
        # plan 과 팬아웃 끔은 도구를 뺀다(D130). 에이전트는 세션을 만들 때 묶이고 재개하면 그대로 복원된다 —
        # `--agent-file` 은 `-S` 와 같이 못 쓴다(기동 거부). 재개한 세션은 격리 모드에서는 위 설정의 전역 도구 스위치가
        # 막고, 상속 모드에서는 그 세션이 처음 묶인 에이전트에 달렸다(실홈의 설정에는 쓰지 않는다, D111).
        # 파일은 호출이 끝나면 없다 — 격리 모드는 호출별 홈과 함께, 상속 모드는 임시 폴더째 지운다. 상속 모드에서 실홈에도
        # 작업 폴더·산출물 폴더에도 두지 않는 까닭: 앞의 둘은 사용자의 것이고, 뒤의 것에 두면 노드의 산출물로 잡힌다.
        agent_tmp: Optional[Path] = None
        if (allow or deny) and session_token is None:
            if inherit:
                agent_tmp = Path(tempfile.mkdtemp(prefix="nabla-kimi-agent-"))
            args += ["--agent-file", str(_agent_file(agent_tmp or home, allow, deny))]
        # kimi print 모드엔 system 채널이 없어 Nabla 정체성·노드 role 을 프리앰블로 붙인다
        pre = preamble_prompt(prompt, system_prompt, context_md)
        # swarm: `-p` 에는 슬래시 명령이 안 먹는다(2026-08-03 실측 — `/swarm ...` 이 그냥
        # 텍스트로 들어감). CLI 가 `/swarm` 때 하는 일 자체가 이 리마인더 주입이고 AgentSwarm
        # 툴은 헤드리스에서도 살아 있으므로, 같은 텍스트를 맨 앞에 붙여 같은 상태를 만든다.
        if swarm:
            pre = f"{_SWARM_REMINDER}\n\n{pre}"
        args += ["-p", pre]

        # 상속 모드는 실홈에서 돈다 — 재개한 세션의 옛 레코드·동시에 도는 다른 세션까지 합산하지 않게 호출 직전의
        # wire 크기를 적어 두고, 끝나면 이번 세션 id 의 dir 만·늘어난 바이트만 센다(A-17). 격리 모드는 호출별 홈이라 필요 없다.
        before = _wire_sizes(home) if inherit else None
        try:
            started = time.time()  # 이번 호출이 만든 wire.jsonl 만 고르는 기준점
            # stream-json 을 **도는 동안** 진행 이벤트로 바꿔 흘려보낸다(표시용, 결과엔 무영향).
            # on_progress 가 없으면 스트리밍 자체를 켜지 않는다 — 기존 경로 그대로.
            def _line(ln: str) -> None:
                for ev in stream_events(ln, audit=True):
                    on_progress({**ev, "node": node_spec.get("id")})

            res = await run_cli(
                args, cwd=workspace_dir, env=env, input_text=None, timeout=timeout,
                on_line=_line if on_progress is not None else None,
                # Chat 이 다시 실은 앞 대화(D535) — 러너가 노드 사본에 실은 글. 새 세션의 프롬프트에만 있다
                replay=node_spec.get(REPLAY_KEY) if session_token is None else None,
            )
            if res.timed_out:
                return AdapterResult(text="", duration=res.duration, ok=False, error="timeout", raw=res.stderr)

            text = _extract_text(res.stdout)
            tokens = _wire_tokens(home, started, before=before,
                                  session=_session_id(res.stdout) if inherit else None)
            ok = res.returncode == 0 and bool(text)
            err = None
            if not ok:
                err = (res.stderr.strip() or res.stdout.strip() or "kimi: empty response")[:500]
            return AdapterResult(
                text=text, duration=res.duration, tokens=tokens, raw=res.stdout + res.stderr,
                ok=ok, error=err,
                session_token=_session_id(res.stdout) or session_token,
            )
        finally:
            try:
                # 크레덴셜 회수는 더 이상 필요 없다 — 링크라 갱신이 실홈에 직접 쓰인다.
                # (예전엔 여기서 **노드별 base** 로 회수해서, 갱신분이 그 노드에만 남았다.)
                # 세션 원장 보존: usage.kimi_usage 가 kimi-code-home*/sessions 의 wire.jsonl 을
                # 일/주 사용량으로 스캔한다 — 이번 호출 세션을 base 로 옮겨 남긴다.
                # 상속(D111)은 `base is home`(실홈)이라 옮길 것이 없다 — 가드로 못 박는다. 둘이 갈라지는 날
                # 사용자의 실세션을 옮기는 사고가 되기 때문이다(iterate 회차 1, code-analyzer 지적).
                if not inherit:
                    for sess in home.glob("sessions/*/*"):
                        if not sess.is_dir():
                            continue
                        dst = base / sess.relative_to(home)
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        if not dst.exists():
                            shutil.move(str(sess), str(dst))
            except OSError:
                pass  # 원장 보존·토큰 회수 실패가 정상 답을 깨뜨리면 안 된다
            if not inherit:
                shutil.rmtree(home, ignore_errors=True)
            if agent_tmp is not None:
                shutil.rmtree(agent_tmp, ignore_errors=True)


# 도구 인자에서 "어디를 건드리는가"를 찾을 후보 키 — kimi 도구마다 이름이 다르다
# (Read/Edit/Write=path, Grep=pattern, Bash=command). 2026-08-05 stream-json 실측.
_TARGET_KEYS = ("path", "file_path", "notebook_path", "pattern", "command", "url", "query")
# 파일을 **바꾸는** 도구 — 화면에서 읽기와 구분해 표시한다
_WRITE_TOOLS = frozenset({"edit", "write", "multiedit", "notebookedit", "apply_patch", "str_replace"})


def stream_events(line: str, *, audit: bool = False) -> list[dict[str, Any]]:
    """stream-json 한 줄 → 진행 조각들(D533). 표시할 게 없으면 빈 목록. `audit` 이 거짓이면 감사 칸을 뺀다.

    실측 형태(2026-08-05):
      {"role":"assistant","tool_calls":[{"id":…,"function":{"name":"Edit","arguments":"{\\"path\\":…}"}}]}
      {"role":"tool","tool_call_id":…,"content":"Replaced 1 occurrence in a.py"}
      {"role":"assistant","content":"…"}                       # 산문 또는 [{type:think|text}]

    assistant 줄은 글 · 생각을 블록 순서대로 낸 뒤 도구 호출을 **전부**(종전엔 첫 호출 하나) 낸다 — 호출마다 `call_id`(호출 id)와
    그 호출의 감사 칸 하나다. `tool` 줄은 `tool_call_id` 로 그 호출에 잇는 `result` 다(성공 여부는 줄에 없어 싣지 않는다).
    """
    try:
        obj = json.loads(line)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(obj, dict):
        return []
    if obj.get("role") == "tool":
        events = [progress.result(obj.get("tool_call_id"), output=progress.content_text(obj.get("content")))]
    else:
        events = _message_events(obj.get("content")) if obj.get("role") == "assistant" else []
        calls = obj.get("tool_calls") if isinstance(obj.get("tool_calls"), list) else []
        events += [_tool_call(tc) for tc in calls if isinstance(tc, dict)]
    return [strip_audit_fields(event, audit=audit) for event in events]


def _message_events(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        blocks: list[Any] = [{"type": "text", "text": content}]
    else:
        blocks = content if isinstance(content, list) else []
    events = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        # 생각 블록의 글은 `think` 키다(kimi-cli 의 `ThinkPart` — `{"type":"think","think":…}`, D588). 예전엔 `text` 만 읽어 생각이 버려졌다.
        # Kimi Code CLI 는 stream-json 에 생각을 쓰지 않는다(그 판의 문서) — 오면 읽고, 안 오면 Trace 가 "보고하지 않는다" 로 말한다
        event = (progress.think(block.get("think") or block.get("text")) if block.get("type") == "think"
                 else progress.say(block.get("text")) if block.get("type") == "text" else None)
        if event is not None:
            events.append(event)
    return events


def _tool_call(tc: dict[str, Any]) -> dict[str, Any]:
    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
    try:
        args = json.loads(fn.get("arguments") or "{}")
    except (json.JSONDecodeError, TypeError):
        args = {}
    return progress.tool_call(str(fn.get("name") or "?"), args if isinstance(args, dict) else {}, call_id=tc.get("id"),
                              source="kimi", target_keys=_TARGET_KEYS, write_tools=_WRITE_TOOLS, counters={})


def _session_id(stdout: str) -> Optional[str]:
    """stream-json 의 메타 줄에서 세션 id — 키 이름이 벤더마다 흔들려 관용적으로 읽는다."""
    for line in stdout.splitlines():
        if "session" not in line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        for k in ("session_id", "sessionId"):
            if obj.get(k):
                return str(obj[k])
        sess = obj.get("session")
        if isinstance(sess, dict):
            for k in ("id", "session_id"):
                if sess.get(k):
                    return str(sess[k])
    return None


def _extract_text(stdout: str) -> str:
    """stream-json(JSONL)에서 assistant 메시지의 text 블록만 뽑아 최종 답을 만든다.

    각 assistant 메시지의 content 는 문자열 또는 [{type:think|text|...}] 배열 — think 는
    버리고 text 만 취한다. 도구 호출로 assistant 메시지가 여러 개면 마지막 비어있지 않은
    text 가 최종 답. meta 줄(session.resume_hint 등)은 role != assistant 라 자동 제외.
    """
    last = ""
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or obj.get("role") != "assistant":
            continue
        content = obj.get("content")
        parts: list[str] = []
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "text" and b.get("text"):
                    parts.append(str(b["text"]))
        joined = "".join(parts).strip()
        if joined:
            last = joined
    return last


_WIRE_GLOB = "sessions/*/*/agents/*/wire.jsonl"


def _wire_sizes(home: Path) -> dict[Path, int]:
    """호출 직전의 wire.jsonl 크기(바이트). 읽기 실패는 빈 dict — 텔레메트리가 호출을 막으면 안 된다."""
    sizes: dict[Path, int] = {}
    try:
        for p in home.glob(_WIRE_GLOB):
            try:
                sizes[p] = p.stat().st_size
            except OSError:
                continue
    except OSError:
        return {}
    return sizes


def _wire_tokens(home: Path, started: float = 0.0, *, before: Optional[dict[Path, int]] = None,
                 session: Optional[str] = None) -> dict[str, Any]:
    """이번 호출(mtime >= started)의 wire.jsonl usage.record 이벤트를 **전부 합산**.

    usage = {inputOther, output, inputCacheRead, inputCacheCreation} — 레코드당 API 1회
    실측이라 멀티콜 run 은 레코드가 여러 줄(마지막만 취하면 과소집계). 서브에이전트를
    쓰는 run 은 agents/<id>/wire.jsonl 이 여러 개 — 전부 합산한다. 레코드 수를 requests
    로 센다. 실패·부재 시 빈 dict(로컬 집계는 호출 수만 카운트).

    상속 모드(실홈, A-17): `before`(호출 직전 크기)가 있으면 그 뒤에 붙은 바이트만 센다 — 재개한 세션의 옛
    턴을 다시 더하지 않는다. `session` 이 있고 `session_<id>` dir 이 창 안에 있으면 그 dir 만 센다 — 같은 시각에
    도는 사용자의 대화형 kimi·다른 상속 노드를 빼기 위해서다. 그 dir 이 없으면(id 모양이 다르면) 창 전체로 돌아간다.
    """
    try:
        # mtime 초 단위 절사 대비 1s 여유 — 이번 호출 이전의 세션 파일은 제외
        wires = [p for p in home.glob(_WIRE_GLOB)
                 if p.is_file() and p.stat().st_mtime + 1.0 >= started]
        if session:
            own = [p for p in wires if p.parent.parent.parent.name == f"session_{session}"]
            if own:
                wires = own
        if not wires:
            return {}
        inp = out = cached = reqs = 0
        for wire in wires:
            data = wire.read_bytes()
            skip = (before or {}).get(wire, 0)
            if 0 < skip <= len(data):
                data = data[skip:]                # 호출 전부터 있던 레코드는 뺀다(파일이 줄었으면 통째로 센다)
            for line in data.decode("utf-8", errors="replace").splitlines():
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict) or obj.get("type") != "usage.record":
                    continue
                tu = obj.get("usage")
                if not isinstance(tu, dict):
                    continue
                c = sum(int(tu.get(k) or 0) for k in ("inputCacheRead", "inputCacheCreation"))
                reqs += 1
                cached += c
                inp += int(tu.get("inputOther") or 0) + c
                out += int(tu.get("output") or 0)
        if not reqs:
            return {}
        return {"input": inp, "output": out, "total": inp + out,
                "cached": cached, "requests": reqs}
    except (OSError, ValueError, TypeError):
        # 토큰 텔레메트리는 절대 정상 답을 깨뜨리면 안 된다 — int() 강제변환 실패(비정수
        # usage) 등 어떤 예외에도 빈 dict(로컬 집계는 호출 수만). usage.kimi_usage 와 동일 규율.
        return {}
