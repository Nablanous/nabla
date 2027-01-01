"""범용 외부 CLI 어댑터 — **선언만으로** 외부 에이전트를 Nabla 모델로 붙인다(D62).

기존 CLI 어댑터 5종(claude·codex·kimi·grok·agy)은 벤더마다 파이썬 파일이 하나씩 필요했다.
그런데 그 다섯의 차이는 결국 **인자 배열·출력 파싱** 뿐이다. 그래서 그 둘을 registry 엔트리로
빼면 사람이 UI 에서 등록만 해도 새 에이전트가 붙는다 — hermes·openclaw 가 정확히 이 경우다.

registry 엔트리 예(hermes):
    {
      "id": "hermes", "interface": "cli", "adapter": "external",
      "command": "hermes",
      "cli": {
        "args": ["--profile", "personal", "-z", "{prompt}"],
        "model_args": ["-m", "{model}"],
        "output": "text"
      }
    }

openclaw:
      "cli": {
        "args": ["agent", "--agent", "main", "--json", "--message", "{prompt}"],
        "model_args": ["--model", "{model}"],
        "effort_args": ["--thinking", "{effort}"],
        "output": "json", "text_path": "text"
      }

플레이스홀더: {prompt} {model} {effort} {session}. 값이 없는 묶음(model_args 등)은 통째로 생략된다.
`stdin: true` 면 프롬프트를 argv 대신 표준입력으로 넘긴다(긴 프롬프트·인자 길이 제한 회피).

사용량 보고서(D130): 답을 글로만 내는 에이전트는 토큰을 stdout 에 싣지 않는다. 파일로 내주는 에이전트는
`"usage_file_args": ["--usage-file", "{usage_file}"]` 로 선언한다 — 어댑터가 호출마다 임시 파일 경로를 넣고, 끝나면
읽어 토큰·비용·세션 id 를 싣고 지운다(hermes 의 `--usage-file`, 2026-09-28 실측).

⚠️ 신뢰 경계: 이 어댑터는 **레지스트리에 적힌 명령을 실행한다**. registry 는 원래도
`claude`·`codex` 를 권한 우회 플래그로 실행하던 파일이라 신뢰 경계 자체는 안 바뀌지만,
이제 UI 폼이 그 파일을 쓴다. 그래서 (1) 셸을 안 거치고(`create_subprocess_exec`) (2) 등록
시점에 명령이 PATH 에 실재하는지 확인하고 (3) 인자는 배열로만 받는다 — 문자열 한 줄을
받아 쪼개면 그 순간 셸 인젝션과 같은 표면이 된다.
"""
from __future__ import annotations

import asyncio

import json
import re
import shlex
import tempfile
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from backend import folder_trust, harness_acp
from backend.chat_replay import REPLAY_KEY
from backend.executor.adapters.base import (
    DEFAULT_PERMISSION, Adapter, AdapterResult, engine_hint, fill_args, has_token_counts, placeholders_in,
    substitute_placeholders, tell_status)
from backend.executor.adapters.cli_common import (
    clean_env, dig_path as _dig, nonneg_int as _whole, preamble_prompt, run_cli, strip_ansi)

PROMPT = "{prompt}"
# token_path:last — 벤더가 "가장 최근 세션" 만 이어갈 수 있을 때 세션 층이 내는 토큰(sessions.py 와 같은 값)
LAST_SESSION = "__last__"

# 진행 이벤트 한 줄의 상한. 벤더 어댑터가 접어 내는 생각 줄(`progress.THINK_CHARS`)과 같게 둔다 —
# 이 어댑터의 조각은 언제나 출력 한 줄이라 어댑터마다 길이가 다르면 줄이 들쭉날쭉해진다.
_LINE_CAP = 200

# ANSI 는 `cli_common` 이 정의한 것을 쓴다 — 두 벌로 두었더니 같은 버그를
# 두 벌로 갖고 있었다(파라미터 바이트를 좁게 잡아 ` [>0q` 를 못 벗겼다).
#
# ⚠️ **표시 계층에서만 벗긴다. 답에는 손대지 않는다.** 2026-08-26 실측(opencode)에서
#    둘이 정확히 갈렸다 — stdout(=답)은 깨끗했고 ANSI 는 stderr(=곁말)에만 있었다.
#    답까지 정규화하면 우리가 그 CLI 의 출력을 해석해 다시 쓰는 것이 되고, 그 해석이
#    틀리면 아래 노드가 먹는 값이 조용히 달라진다.


def stream_progress(line: str) -> Optional[dict[str, Any]]:
    """외부 CLI 의 출력 한 줄 → 화면에 띄울 진행 이벤트. 띄울 게 없으면 None.

    벤더 어댑터(claude·kimi)의 `stream_events` 와 **조각의 계약이 같고 입력이 다르다.** 저쪽은
    stream-json 을 읽어 `tool`·`think`·`say` 로 가르지만, 범용 외부 에이전트에는 구조가
    없다 — 있는 것은 사람이 읽으라고 낸 텍스트뿐이라 전부 `say` 다. 구조가 없는데
    있는 척 가르면 그 분류가 곧 거짓말이 된다.

    ⚠️ **JSON 처럼 생긴 줄은 안 낸다.** `output: "json"` 어댑터의 결과 봉투가 그대로
    화면에 쏟아지는 것을 막는다 — 그 줄은 답이고, 답은 `_parse` 가 낼 몫이다.

    이벤트 하나가 한 줄이므로 줄 끝 개행을 **여기서** 싣는다(D451). 표시 계층은 `say` 조각을 이어 붙이는데(토큰 단위로
    오는 에이전트의 조각과 러너의 400자 분할 조각이 같은 `say` 다) 줄을 아는 것은 이 어댑터뿐이라, 안 실으면 Hermes 의
    줄들이 한 줄로 이어져 보였다.
    """
    text = " ".join(strip_ansi(line).split())
    if not text:
        return None
    if text[0] in "{[":
        try:
            json.loads(line)
            return None                # 결과 봉투다 — 진행 상황이 아니다
        except (json.JSONDecodeError, TypeError):
            pass                       # 그냥 대괄호로 시작하는 산문이었다
    return {"kind": "say", "text": text[:_LINE_CAP] + "\n"}


def _fill(template: Any, values: dict[str, Optional[str]]) -> Optional[list[str]]:
    """인자 묶음 치환. 묶음이 쓰는 플레이스홀더 중 하나라도 값이 없으면 None(=묶음 생략).

    묶음 단위로 생략하는 이유: `["-m", "{model}"]` 에서 model 이 없을 때 "-m" 만 남으면
    CLI 가 다음 인자를 모델명으로 먹는다. 값이 없는지는 **템플릿 원문**의 자리표시로만 판단하고, 치환은
    한 번에 한다 — 프롬프트 속 `{model}`·`{session}` 을 다시 자리표시로 읽지 않는다(A-9, base.substitute_placeholders).
    """
    if not isinstance(template, list) or not template:
        return None
    out: list[str] = []
    for raw in template:
        s = str(raw)
        keys = placeholders_in(s, values)
        if any(values.get(k) is None or values.get(k) == "" for k in keys):
            return None
        out.append(substitute_placeholders(s, values) if keys else s)
    return out


def full_flags(command: Optional[str]) -> list[str]:
    """이 명령의 Full 단이 싣는 승인 우회 플래그 — 하네스 카탈로그 행의 `yolo`(대화형 터미널과 같은 정본). 카탈로그에 없는 명령(폼 · dsh 로 들인 CLI)은 빈 목록이고
    권한은 그대로 프롬프트의 부탁이다. `--yolo`(cursor · hermes) · `--auto`(opencode) 는 각 CLI 의 도움말에 있는 공식 플래그다(2026-11-02 읽음)."""
    from backend import harness_catalog

    row = harness_catalog.row_for(None, command) if command else None
    flags = (row or {}).get("yolo")
    return [str(flag) for flag in flags] if isinstance(flags, list) else []


def run_argv(command: str, cli: dict[str, Any], node_spec: dict[str, Any], values: dict[str, Optional[str]], *,
             resume_token: Optional[str], use_stdin: bool, workspace_dir: Any, permission: Optional[str] = None) -> Optional[list[str]]:
    """실행 직전의 argv — `ExternalCLIAdapter.call` 이 띄우는 그대로다. 기본 argv 를 채우지 못하면 None.

    연결 방식의 과금 판정(`backend.agent_billing`, D527)이 같은 함수로 호출 형태를 그린다 — 판정이 이 조립을 흉내 내면
    둘이 갈라진다(PR #294 리뷰 2회차 P1: 값이 없으면 빠지는 묶음을 판정은 늘 넣었고, 덧붙는 재개의 자리도 달랐다).
    `permission` 은 **사람이 고르고 러너가 낮추지 않은** 단이다(`call` 이 가른다) — `full` 이면 승인 우회 플래그를 맨 뒤에 붙인다(`full_flags`). 앞에 두면 `hermes -z <글>` 처럼 값을
    받는 옵션과 그 값 사이로 끼어든다.
    """
    args: list[str] = [command]
    # 실측 manifest(engine.headless.args)가 있으면 선언 argv 대신 그것을 쓴다(M1 프로브가 채운다)
    headless = engine_hint(node_spec, "headless")
    base = (fill_args((headless or {}).get("args"), values) if headless else None) or _fill(cli.get("args"), values)
    if base is None:
        return None
    # 재개(D108): 선언식 session_args 가 없어도 manifest engine.resume.args 로 켤 수 있다.
    # 템플릿이 `{prompt}` 를 품으면 **호출 형태 전체**(hermes 의 `--in {cwd} --resume latest -z
    # {prompt}`)라 headless argv 를 대체하고, 안 품으면 뒤에 덧붙인다. `{cwd}` 는 작업 폴더.
    # `{session}` 이 있는데 토큰이 "가장 최근 세션" 표식(LAST_SESSION)이면 재개할 수 없다.
    resume_tpl = None
    if resume_token and node_spec.get("memory") == "session" and not cli.get("session_args"):
        r_args = (engine_hint(node_spec, "resume") or {}).get("args")
        needs_id = any("{session}" in str(a) for a in (r_args or []))
        if r_args and not (needs_id and resume_token == LAST_SESSION):
            resume_tpl = fill_args(
                r_args,
                {**values, "session": resume_token,
                 "cwd": str(Path(workspace_dir).resolve())},
                drop_empty=("prompt",) if use_stdin else (),
            )
            if resume_tpl is not None and any("{prompt}" in str(a) for a in r_args):
                base = resume_tpl          # 호출 형태를 통째로 갈아끼운다
                resume_tpl = None
    args += base
    for key in ("model_args", "effort_args", "session_args", "usage_file_args"):
        group = _fill(cli.get(key), values)
        if group:
            args += group
    if resume_tpl:
        args += resume_tpl
    if permission == "full":
        args += full_flags(command)
    return args


def sent_model(cli: dict[str, Any], model: Optional[str]) -> Optional[str]:
    """이 줄이 CLI 에 주는 모델 이름. 인자에 박아 둔 이름(Studio 의 줄)이 먼저이고, `{model}` 자리가 없는 줄에는 고른 이름(`model`)이 가지 않는다."""
    args = [str(arg) for arg in (*(cli.get("args") or []), *(cli.get("model_args") or []))]
    fixed = next((value for flag, value in zip(args, args[1:]) if flag in ("-m", "--model") and value != "{model}"), None)
    return fixed or (model if any("{model}" in arg for arg in args) else None)


def own_definition(cli: dict[str, Any]) -> dict[str, str]:
    """이 줄이 스스로 적은 OpenCode 정의 - Studio 는 에이전트의 지시문 · 도구 규칙 · 앱을 `cli.env` 의 `OPENCODE_CONFIG_CONTENT` 에 적는다. 격리가 벗기는 것은 사람의 설정이라
    (D721) 이것은 다시 얹는다. 없으면 막아 둔 도구까지 쥔 기본 에이전트로 돈다(1.19.6 실측). 파일과 폴더를 가리키는 두 이름은 사람의 설정이라 벗긴 채다."""
    content = (cli.get("env") or {}).get("OPENCODE_CONFIG_CONTENT") if cli.get("family") == "opencode" else None
    return {"OPENCODE_CONFIG_CONTENT": str(content)} if content else {}


def run_env(cli: dict[str, Any]) -> dict[str, str]:
    """실행의 자식 환경 — `ExternalCLIAdapter.call` 이 띄우는 그대로다. 과금 판정(`backend.agent_billing`, D527)이 같은 함수로 Hermes 홈을 푼다
    (PR #294 리뷰 3회차 P1 — 판정이 어댑터가 쓰지 않는 환경으로 홈을 풀면 다른 프로필의 증거를 읽는다)."""
    env = clean_env()  # .env API 키 미상속 — 외부 CLI 는 자기 크레덴셜을 쓴다(감사 규약)
    for k, v in (cli.get("env") or {}).items():
        env[str(k)] = str(v)
    return env


#: 프로젝트의 무엇을 읽는지 재 둔 프로그램 -> `folder_trust.AGENTS` 의 낱말
_MEASURED = {"agy": "antigravity", **{name: name for name in ("antigravity", "claude", "codex", "gemini", "grok", "hermes", "kimi", "opencode")}}


def project_agent(command: Any) -> str:
    """이 명령이 프로젝트의 무엇을 읽는지 가르는 낱말. 감싼 스크립트와 `npx` 는 무엇을 띄우는지 몰라 `other` 다."""
    return _MEASURED.get(re.sub(r"\.(exe|cmd|bat|ps1)$", "", re.split(r"[/\\]", str(command or ""))[-1].lower()), "other")


def in_project(state: str, agent: str, argv: list[str], env: dict[str, str], folder: Path, *,
               granted: Optional[Callable[[str], bool]] = None, screen: bool = False) -> tuple[list[str], dict[str, str]]:
    """프로젝트가 스스로 시작하는 것에 대한 사람의 답(`state`, `folder_trust.state`)대로 띄우는 (명령, 환경)이다(D890). 제 어댑터가 없는 길(이 어댑터, ACP, 터미널 걸음)이 함께
    쓴다. 믿지 않은 프로젝트의 설정을 뺄 길이 없으면 `FolderTrustError` 다. 판을 묻고 파일을 읽으므로 블로킹이다.

    `granted` 는 OpenCode 가 물었을 때 이 호출이 허락하는 도구인가이고, `screen` 은 사람이 보는 창이다."""
    from backend import opencode_cli
    from backend.executor.adapters import claude_cli, codex_cli, grok_cli, kimi_cli
    from backend.executor.adapters.isolation import KIMI_NO_WATCH, hermes_source_home
    from backend.hermes_import.wsl_run import plugins_on

    if agent == "kimi":
        env = {**env, **KIMI_NO_WATCH}
        if screen:
            return argv, kimi_cli.in_window(env, folder, state)
    if state not in folder_trust.LEFT_OUT:
        if agent == "claude":
            return claude_cli.holding(argv), env
        if agent == "codex" and not screen:
            return codex_cli.exec_policy(argv, env), env
        # Gemini CLI 는 제가 모르는 폴더에서 `-p` 로는 시작하지도 않는다(0.74.1, 종료 코드 55). 믿는다는 답을 그대로 건넨다
        return argv, {**env, "GEMINI_CLI_TRUST_WORKSPACE": "true"} if (agent, state) == ("gemini", "trusted") else env
    if agent == "claude":
        return claude_cli.without_project(argv, env, folder)
    if agent == "codex":
        return codex_cli.without_project(argv, env, folder, screen=screen), env
    if agent == "opencode":
        return argv, opencode_cli.without_project(argv, env, folder, granted)
    if agent == "grok":
        return grok_cli.without_project(argv, env, folder, screen=screen)
    if agent == "kimi":
        return argv, kimi_cli.without_project(argv, env, folder)
    if agent == "hermes":
        home, _ = hermes_source_home(env, argv[1:])
        try:
            if home is not None and plugins_on(home):  # 제 `.env` 의 값이 아래 환경을 이긴다
                raise folder_trust.FolderTrustError(folder_trust.ITSELF.format(name="Hermes"))
        except OSError:
            raise folder_trust.FolderTrustError(folder_trust.UNREAD.format(what="Hermes' .env")) from None
        return argv, {**env, "HERMES_ENABLE_PROJECT_PLUGINS": "0"}
    if agent == "gemini" and "--acp" in argv:
        folder_trust.needs(argv[0], "Gemini CLI", "0.57")
        words = [word for word in argv if not re.match(r"(?i)--skip-?trust(=|$)", word)]
        return words, {**env, "GEMINI_CLI_TRUST_WORKSPACE": "false"}
    raise folder_trust.FolderTrustError(folder_trust.NO_WAY)


class ExternalCLIAdapter(Adapter):
    # manifest `engine.resume`(M1 프로브 실측)를 argv 에 **실제로** 적용한다는 선언. 세션 층은 이것이
    # 있어야 재개 가능으로 내건다 — 토큰을 받기만 하고 버리는 어댑터가 재개를 광고하면 루프 노드가
    # 조용히 기억을 잃는다(검토 루프 2 #1).
    supports_manifest_resume = True
    # 능력 선언(A-13) — 프롬프트는 선언에 따라 argv(기본) 또는 stdin(`cli.stdin: true`), 노드 `mcp` 는 안 씀
    # (dsh 는 MCP 를 패치에 굽는다 — 노드 선택이 아니다), 권한 다이얼은 프롬프트 꼬리뿐이고 Full 단만 카탈로그의 승인 우회 플래그로 건다(`full_flags`).
    prompt_channel = "argv"
    consumes_mcp = False
    enforces_permission = "prompt-only"
    # 외부 에이전트는 자기 프로필·도구로 돈다(D62) — 격리 모드도 `clean_env` 뿐이고 HOME 은 사용자의 것이다.
    # 격리 홈을 재 둔 하네스(`cli.family` - hermes · opencode, D721)만 예외다(`isolates_for`)
    isolates_home = False

    @classmethod
    def isolates_for(cls, model_entry: dict[str, Any]) -> bool:
        """격리 모드에 격리 홈을 주는 엔트리인가 - `cli.family` 가 격리 환경을 아는 가족일 때다(`isolation.SOURCE_ENV_FAMILIES`)."""
        from backend.executor.adapters.isolation import SOURCE_ENV_FAMILIES

        cli = (model_entry or {}).get("cli")
        return isinstance(cli, dict) and cli.get("family") in SOURCE_ENV_FAMILIES

    @classmethod
    def capabilities_for(cls, model_entry: dict[str, Any]) -> dict[str, Any]:
        caps = super().capabilities_for(model_entry)
        if ((model_entry or {}).get("cli") or {}).get("stdin"):
            caps["prompt_channel"] = "stdin"
        return caps

    @classmethod
    def permission_enforcement_for(cls, model_entry: dict[str, Any], permission: str) -> str:
        if permission == "full" and full_flags((model_entry or {}).get("command")):
            return "enforced"
        return super().permission_enforcement_for(model_entry, permission)

    def __init__(self, model_entry: dict[str, Any]):
        super().__init__(model_entry)
        self.command = model_entry.get("command") or ""
        self.cli = model_entry.get("cli") or {}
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
        if node_spec.get("memory") == "session" and resume_token == LAST_SESSION:
            from backend.executor.adapters.isolation import AMBIGUOUS_RESUME_ERROR
            return AdapterResult(text="", duration=0.0, ok=False, error=AMBIGUOUS_RESUME_ERROR)
        if not self.command:
            return AdapterResult(text="", duration=0.0, ok=False,
                                 error="external_cli: no command specified")
        if why := harness_acp.teams_refusal(self.model_entry):                # 표의 하네스를 표와 다르게 띄우는 행(D880) - 고르는 자리의 판정이 지났어도 띄우지 않는다
            return AdapterResult(text="", duration=0.0, ok=False, error=why)

        # 상속 모드(D111)는 비우면 자기 설정 — 노드가 안 정하면 `model_args` 묶음이 통째로 빠진다
        # (hermes 의 `-m {model}` 처럼). 격리 모드는 카탈로그 `cli_model` 기본 그대로.
        from backend.executor.adapters.isolation import INHERIT, harness_mode_of

        inherit = harness_mode_of(node_spec) == INHERIT
        isolated = not inherit and self.isolates_for(self.model_entry)
        if isolated and self.cli.get("family") == "hermes":
            # Studio 가 지은 Hermes 에이전트의 지시문은 그 프로필의 SOUL.md 다 - 격리 프로필은 SOUL 을 읽지 않으므로 앞에 붙인다
            from backend import studio_harness_builders

            own = await asyncio.to_thread(studio_harness_builders.hermes_instructions, self.model_entry)
            system_prompt = "\n\n".join(part for part in (own, system_prompt) if part) or None
        # 작업 폴더의 설정이 스스로 시작하는 것(D890). 격리 홈이 있는 두 가족은 본디 읽지 않는다
        agent = project_agent(self.command)
        state = "none" if isolated else await asyncio.to_thread(folder_trust.state, workspace_dir, agent)
        left_out = folder_trust.LEFT_OUT.get(state)
        if left_out and agent == "codex" and not resume_token and "project_doc_max_bytes=0" not in (self.cli.get("args") or ()):
            from backend.executor.adapters import codex_cli

            home = Path(run_env(self.cli).get("CODEX_HOME") or Path.home() / ".codex")
            notes = await asyncio.to_thread(codex_cli.project_notes, workspace_dir, home, None if self.cli.get("stdin") else 16_000)
            context_md = "\n\n".join(part for part in (context_md, notes) if part) or None
        # 외부 에이전트는 print 모드에 system 채널이 없다고 가정 — 정체성·역할을 프리앰블로.
        # (grok·kimi·agy 어댑터와 같은 규약)
        body = preamble_prompt(prompt, system_prompt, context_md)
        use_stdin = bool(self.cli.get("stdin"))
        # 사용량 보고서 파일 — 작업 폴더(사용자 repo 일 수 있다)가 아니라 임시 폴더에 두고 읽은 뒤 지운다
        usage_file = (Path(tempfile.gettempdir()) / f"nabla-usage-{uuid.uuid4().hex}.json"
                      if self.cli.get("usage_file_args") else None)
        values: dict[str, Optional[str]] = {
            "prompt": "" if use_stdin else body,
            "model": (node_spec.get("model") or {}).get("submodel") or (None if inherit else self.cli_model),
            "effort": str(node_spec["effort"]) if node_spec.get("effort") else None,
            "session": resume_token if self.supports_session else None,
            "usage_file": str(usage_file) if usage_file else None,
        }

        # 승인 우회는 두 조건이 다 맞을 때만이다 — 사람이 노드에 적었고(run 단이 full 이어도 고르지 않았으면 안 붙는다), 이 호출의 유효 단이 full 이다. Plan · 조사 실행과 상한(D195)은
        # 러너가 낮춘 `permission` 으로 내려오므로 노드에 적힌 글자가 그것을 넘지 못한다.
        chosen = node_spec.get("permission") if permission == "full" else None
        args = run_argv(self.command, self.cli, node_spec, values, resume_token=resume_token, use_stdin=use_stdin,
                        workspace_dir=workspace_dir, permission=chosen)
        if args is None:
            return AdapterResult(text="", duration=0.0, ok=False,
                                 error="external_cli: cli.args substitution failed (missing required value)")

        env = run_env(self.cli)
        if isolated:
            # 격리 홈(D721)은 원래 환경 위에 얹는다 - 실제 프로필(`cli.env` 의 HERMES_HOME · argv 의 `--profile`)에서 자격 · 모델 키만 잇는다.
            # 과금 판정(`run_env`)은 격리 전 환경을 읽는다 - 격리 홈이 그 프로필의 자격을 그대로 쓰므로 판정이 같다
            from backend.executor.adapters.isolation import isolation_env
            from backend.opencode_cli import BrokenSettings

            try:
                env = await asyncio.to_thread(isolation_env, str(self.cli["family"]), env=env, argv=args[1:],
                                              instance=node_spec.get("id"))
            except BrokenSettings as e:
                return AdapterResult(text="", duration=0.0, ok=False, error=str(e))
            env.update(own_definition(self.cli))
        from backend import default_model, model_catalog

        if model_catalog.runs_grok(self.model_entry):                         # Studio 에서 지은 줄도 자식의 모델을 같은 울타리 안에 둔다(D862)
            from backend.executor.adapters import grok_cli
            from backend.executor.adapters.isolation import person_grok_home

            sent = sent_model(self.cli, values["model"])
            await asyncio.to_thread(grok_cli.fence_models, env, Path(env.get("GROK_HOME") or person_grok_home()),
                                    None if sent == default_model.AGENT_DEFAULT else sent)

        from backend import opencode_cli

        try:
            args, env = await asyncio.to_thread(in_project, state, agent, args, env, workspace_dir)
            args, env = await opencode_cli.launch_async(args, env, workspace_dir)
        except folder_trust.FolderTrustError as e:
            return AdapterResult(text="", duration=0.0, ok=False, error=e.detail)
        except ValueError as e:
            return AdapterResult(text="", duration=0.0, ok=False, error=str(e))
        tell_status(on_progress, node_spec, left_out)

        # 도는 동안 흘려보낸다(표시용, 결과엔 무영향). `on_progress` 가 없으면 스트리밍
        # 자체를 안 켠다 — 기존 경로 그대로다.
        #
        # ⚠️ **stderr 도 듣는다.** 여기가 벤더 어댑터와 갈리는 지점이다: claude·kimi 는
        #    구조화 스트림을 stdout 으로 내지만 외부 에이전트는 진행 상황을 stderr 로 내는
        #    쪽이 흔하다. 한쪽만 들으면 "끝날 때까지 깜깜한" 상태가 그대로 남는다.
        def _line(ln: str) -> None:
            ev = stream_progress(ln)
            if ev is not None:
                on_progress({**ev, "node": node_spec.get("id")})

        try:
            res = await run_cli(
                args, cwd=workspace_dir, env=env,
                input_text=body if use_stdin else None,
                timeout=timeout,  # None = 무제한(노드 timeout_seconds: null)
                on_line=_line if on_progress is not None else None,
                on_stderr_line=_line if on_progress is not None else None,
                # Chat 이 다시 실은 앞 대화(D535) — 러너가 노드 사본에 실은 글. 새 세션의 프롬프트에만 있다 — 잇는 호출은 재개 인자를 싣는 그
                # 조건이다(`run_argv`)
                replay=None if resume_token and node_spec.get("memory") == "session" else node_spec.get(REPLAY_KEY),
            )
            report = usage_report(usage_file)
        finally:
            if usage_file is not None:
                usage_file.unlink(missing_ok=True)
        if res.timed_out:
            return AdapterResult(text="", duration=res.duration, ok=False,
                                 error="timeout", raw=res.stderr)
        out = self._parse(res)
        if report:
            # 보고서는 실패한 실행에도 쓰인다(벤더 문서) — 쓴 토큰은 답이 없어도 센다
            if not has_token_counts(out.tokens):
                out.tokens, out.tokens_estimated = report["tokens"], not has_token_counts(report["tokens"])
            if out.cost_usd is None:
                out.cost_usd = report["cost_usd"]
            if out.session_token is None:
                out.session_token = report["session"]
        return out

    def _parse(self, res) -> AdapterResult:
        raw = (res.stdout or "") + (res.stderr or "")
        if (self.cli.get("output") or "text") == "json":
            try:
                obj = json.loads(res.stdout)
            except (json.JSONDecodeError, TypeError):
                obj = None
            if obj is None:
                # 무엇이 나왔는지도 같이 보여 준다 — 사유만 있으면 등록 폼에서 원인을 못 좁힌다
                got = (res.stderr.strip() or res.stdout.strip() or "(empty output)")[:400]
                return AdapterResult(text="", duration=res.duration, ok=False,
                                     error=f"JSON parse failed — {got}", raw=raw)
            text = str(_dig(obj, self.cli.get("text_path") or "text") or "").strip()
            usage = _dig(obj, self.cli.get("usage_path") or "usage")
            tokens = {}
            if isinstance(usage, dict):
                tokens = {
                    "input": usage.get("input_tokens") or usage.get("prompt_tokens"),
                    "output": usage.get("output_tokens") or usage.get("completion_tokens"),
                    "total": usage.get("total_tokens"),
                }
            session = _dig(obj, self.cli.get("session_path") or "") if self.cli.get("session_path") else None
            ok = res.returncode == 0 and bool(text)
            return AdapterResult(
                text=text, duration=res.duration, tokens=tokens, raw=raw, ok=ok,
                error=None if ok else (res.stderr.strip()[:500] or "empty response"),
                session_token=str(session) if session else None,
            )
        # output=text — stdout 전체가 답이다(hermes -z 규약: "print ONLY the final response text")
        text = (res.stdout or "").strip()
        ok = res.returncode == 0 and bool(text)
        return AdapterResult(
            text=text, duration=res.duration, raw=raw, ok=ok,
            error=None if ok else ((res.stderr or "").strip()[:500] or "empty response"),
        )


def usage_report(path: Optional[Path]) -> Optional[dict[str, Any]]:
    """에이전트가 쓴 사용량 보고서 → `{tokens, cost_usd, session}`. 파일이 없거나 못 읽으면 None.

    모양은 hermes 의 것이다(2026-09-28 실측, 0.20.2): `input_tokens` 는 **캐시를 뺀** 입력이고 캐시 읽기·쓰기가 따로 온다
    (`input_tokens 4 · cache_write_tokens 53,529 · total_tokens 53,538`). 어댑터 공통 규약(`tokens.input` = 캐시 포함)으로
    더한다. 비용은 벤더가 안다고 말했을 때만 싣는다 — `cost_status: unknown` 의 0 은 공짜가 아니다.
    """
    if path is None:
        return None
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    uncached, out = _whole(doc.get("input_tokens")), _whole(doc.get("output_tokens"))
    tokens: dict[str, Any] = {}
    if uncached is not None or out is not None:
        cached = (_whole(doc.get("cache_read_tokens")) or 0) + (_whole(doc.get("cache_write_tokens")) or 0)
        tokens = {"input": (uncached or 0) + cached, "output": out or 0, "cached": cached}
        total = _whole(doc.get("total_tokens"))
        tokens["total"] = total if total is not None else tokens["input"] + tokens["output"]
        calls = _whole(doc.get("api_calls"))
        if calls:
            tokens["requests"] = calls
    cost = doc.get("estimated_cost_usd")
    known = str(doc.get("cost_status") or "").lower() not in ("unknown", "none", "")
    cost = float(cost) if (isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0 and known) else None
    session = doc.get("session_id")
    return {"tokens": tokens, "cost_usd": cost, "session": str(session) if session else None}


def preview_command(model_entry: dict[str, Any]) -> str:
    """등록 폼이 보여 줄 '이렇게 실행됩니다' 문자열 — 실행은 안 한다(셸 미경유임을 명시)."""
    cli = model_entry.get("cli") or {}
    vals = {"prompt": "<prompt>", "model": model_entry.get("cli_model") or "<model>",
            "effort": "<effort>", "session": "<session>", "usage_file": "<usage file>"}
    args = [model_entry.get("command") or "<command>"]
    for key in ("args", "model_args", "effort_args", "session_args", "usage_file_args"):
        group = _fill(cli.get(key), vals)
        if group:
            args += group
    return " ".join(shlex.quote(a) for a in args)
