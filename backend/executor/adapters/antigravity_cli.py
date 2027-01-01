"""Antigravity CLI 어댑터(Google `agy`).

헤드리스: `agy -p <prompt> --dangerously-skip-permissions`(JSON/NDJSON 출력). 격리: agy 는
HOME/.gemini/antigravity-cli 를 읽으므로 격리 HOME 을 지정한다(Windows는 USERPROFILE과
HOMEDRIVE/HOMEPATH도 일치시킨다). 로그인·온보딩 캐시만 담고
개인 brain/knowledge/conversations 는 미주입(실측: 실홈에선 개인 '[DONE]' 규칙이 응답에
누수됐으나 격리 홈에선 사라짐). agy 는 자체 멀티모델 게이트웨이(Gemini/Claude/GPT-OSS)라
submodel은 카탈로그가 쥔 이름이고 `--model` 에는 그 이름의 ID 를 보낸다(D814 — 화면의 이름은 Google 이 바꾸고 ID 는 그대로다). ID 를 모르는 이름은 적힌 그대로 간다.
강도 없는 ID(`gemini-4-hydrogen`)를 적은 노드는 effort 를 별도 플래그로 전달한다.
재개는 manifest를 따르되 실제 대화 ID를 우선한다.

모드(실측): auto = --add-dir 로 노드 워크스페이스를 스코프에 넣어 실제 파일 작업이 cwd 에
남는다(없으면 agy 자체 scratch 로 격리돼 워크스페이스가 비어 보임). plan = --mode plan 이
--add-dir(쓰기 접근)이 있어도 파일 수정을 hard-block(계획만 반환) — grok/claude 급 강제.

토큰: JSON 결과의 usage를 실측한다. 구형 plain text 응답은 실측 없음으로 보존한다.

기억 도구(D799): agy 는 작업 폴더로 준 폴더마다 `.agents/mcp_config.json` 을 읽는다. 러너가 기억 다리(`_memory_mcp`)를 얹은 호출에는 그 파일 하나만 든 임시 폴더를
둘째 `--add-dir` 로 주고 끝나면 지운다 — 사용자의 설정(`~/.gemini`)에도 작업 폴더에도 쓰지 않는다.
"""
from __future__ import annotations

import asyncio
import functools
import json
import ntpath
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from backend import _winexec, folder_trust, hostpath
from backend.executor.adapters import progress
from backend.executor.adapters.base import (
    DEFAULT_PERMISSION, Adapter, AdapterResult, engine_hint, fill_args)
from backend.executor.adapters.cli_common import (
    AGY_SELF_UPDATE_ENV, agy_env, clean_env, preamble_prompt, run_cli, run_sync, strip_ansi)
from backend.executor.adapters.isolation import (
    AMBIGUOUS_RESUME_ERROR, INHERIT, harness_mode_of, isolated_antigravity_home, isolation_env)
from backend.memory.keys import SERVER_NAME
from backend.single import default_variant

# 무제한 노드(timeout_seconds: null)에서 agy `--print-timeout` 에 넘길 값(초). agy 는 이
# 플래그에 유한한 수만 받으므로 '사실상 무제한'인 24시간을 준다 — 실제 종료 판단은
# run_cli(무제한 대기)와 사용자 Ctrl-C 가 한다.
_AGY_UNBOUNDED_PRINT_TIMEOUT = 86_400


def _result_object(stdout: str) -> tuple[Optional[dict], bool]:
    """최종 결과만 읽는다. 끝나지 않은 NDJSON을 답으로 승격하지 않는다."""
    try:
        obj = json.loads(stdout)
    except (ValueError, TypeError):
        obj = None
    if isinstance(obj, dict) and not obj.get("event"):
        result = obj.get("result", obj)
        return (result if isinstance(result, dict) else None), False
    is_stream = False
    for line in reversed(stdout.splitlines()):
        try:
            event = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(event, dict) or not event.get("event"):
            continue
        is_stream = True
        if event["event"] == "result":
            result = event.get("result")
            return (result if isinstance(result, dict) else None), True
    return None, is_stream


@functools.lru_cache(maxsize=8)
def _own_server(command: str, _changed: int, _size: int) -> bool:
    """이 판이 `--no-server` 를 아는가(1.6.0 부터) — 파일이 바뀌지 않는 한 한 번 본다. 못 띄우면 예외이고, 그 실패는 기억하지 않는다."""
    said = run_sync([command, "--help"], timeout=20, env=agy_env(clean_env()))
    return "--no-server" in said.stdout + said.stderr            # 1.6.3 은 도움말을 stderr 로 낸다


def _memory_folder(bridge: dict[str, Any]) -> Path:
    """기억 다리의 선언 하나만 든 임시 폴더 — 열쇠가 들어 있으므로 부른 쪽이 호출이 끝나는 대로 지운다."""
    folder = Path(tempfile.mkdtemp(prefix="nabla-agy-"))
    (folder / ".agents").mkdir()
    config = folder / ".agents" / "mcp_config.json"
    server = {"command": bridge["command"], "args": list(bridge.get("args") or ()), "env": dict(bridge.get("env") or {}),
              # 이 둘은 이름 그대로 모델의 도구가 된다. 나머지는 agy 가 설명 파일을 먼저 읽어야 부른다
              "tools": {name: {"eager": True} for name in ("memory_search", "memory_read")}}
    config.write_text(json.dumps({"mcpServers": {bridge["name"]: server}}), encoding="utf-8")
    hostpath.harden_file(config)
    return folder


def _mcp_call(name: str, params: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """agy 가 MCP 도구를 부르는 두 꼴을 다른 CLI 와 같은 이름(`mcp__<서버>__<도구>`)과 그 도구의 인자로."""
    if name == "call_mcp_tool" and params.get("ServerName") and params.get("ToolName"):
        given = params.get("Arguments")
        return f"mcp__{params['ServerName']}__{params['ToolName']}", given if isinstance(given, dict) else {}
    ours = f"mcp_{SERVER_NAME}_"
    return (f"mcp__{SERVER_NAME}__{name[len(ours):]}" if name.startswith(ours) else name), params


# 파일을 **바꾸는** 도구 — 화면에서 읽기와 구분해 표시한다. 옛 이름 셋은 옛 `agy` 와 저장된 기록을 위해 남긴다.
_WRITE_TOOLS = frozenset({
    "write_file", "edit_file", "sed_file", "notebook_edit",
    "write_to_file", "replace_file_content", "multi_replace_file_content",
})


class _ProgressStream:
    """진행 표시와 이번 호출의 단계 계량을 모은다. 대화 누적 usage와 합치지 않는다.

    도구 단계는 단계 번호가 호출 id(`call_id`)다(D533) — 같은 단계가 상태를 바꿔 여러 번 와도 호출 조각과 결과 조각은 한 번씩만 낸다."""
    def __init__(self, emit: Optional[Callable[[dict], None]]):
        self.emit = emit
        self.tools_seen: set[tuple] = set()
        self.tools_done: set[tuple] = set()
        self.tool_outputs: dict[tuple, dict] = {}
        self.has_text = False
        self.step_usage: dict[tuple, dict] = {}

    def _emit(self, event: dict) -> None:
        if self.emit is not None:
            self.emit(event)

    def current_usage(self) -> dict:
        """같은 DONE 단계는 한 번만 센다. 일부 단계에서 빠진 항목을 0으로 채우지 않는다."""
        if not self.step_usage:
            return {}
        rows = list(self.step_usage.values())
        keys = set.intersection(*(set(row) for row in rows))
        return ({key: sum(row[key] for row in rows) for key in keys}
                if keys.intersection(("input", "output", "total")) else {})

    def line(self, line: str) -> None:
        try:
            event = json.loads(line)
        except (ValueError, TypeError):
            return
        if not isinstance(event, dict):
            return
        if event.get("event") == "init":
            self._emit({"kind": "status", "text": "Antigravity connected; waiting for response."})
            return
        step = event.get("step_update")
        if event.get("event") != "step_update" or not isinstance(step, dict):
            return
        if step.get("state") == "DONE" and isinstance(step.get("usage"), dict):
            from backend.usage_ledger import number
            index = number(step.get("step_index"))
            if index is not None and int(index) == index:
                key = (str(step.get("conversation_id") or ""), index)
                self.step_usage[key] = _usage_tokens(step["usage"])
        if step.get("step_type") == "agent_response":
            delta = step.get("text_delta")
            if isinstance(delta, str) and delta:
                self.has_text = True
                self._emit({"kind": "say", "text": delta})
        elif step.get("step_type") == "tool":
            info = step.get("tool_info")
            info = info if isinstance(info, dict) else {}
            name = str(step.get("tool_name") or info.get("name") or "tool")
            key = (str(step.get("step_index")), name)
            call = {"call_id": key[0]} if step.get("step_index") is not None else {}
            if key not in self.tools_seen:
                self.tools_seen.add(key)
                params = info.get("parameters")
                name, params = _mcp_call(name, params if isinstance(params, dict) else {})
                target = next((str(params[k]) for k in (
                    "AbsolutePath", "TargetFile", "FilePath", "Path", "Url", "URL", "Query",
                    "SearchQuery", "CommandLine", "path", "url", "query", "command",
                ) if params.get(k)), "")
                kind = "write" if name in _WRITE_TOOLS else "tool"
                from backend.approval_actions import arguments_action

                action = {"source": "agy", "tool": name, **arguments_action(params)}
                action["paths"] = action["paths"] or ([target] if target else [])
                action["command"] = action["command"] or target
                phase = {"tool_status": "running"} if step.get("state") == "ACTIVE" else {}
                self._emit({"kind": kind, "tool": name, "target": target[:120], **call, **phase, "detail": params, "action": action})
            error, output = info.get("error"), info.get("output")
            if key not in self.tools_done and (step.get("state") == "DONE" or error or output is not None):
                if output is not None:
                    text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False, default=str)
                elif error:
                    text = (error.get("message") if isinstance(error, dict) else str(error)) or "Tool error"
                else:
                    text = None
                if step.get("state") == "DONE" or error:
                    # 출력이 먼저 생겨도 완료는 아니다. 명시적인 종료나 실패만 호출을 닫는다.
                    self.tools_done.add(key)
                    self._emit(progress.result(call.get("call_id"), ok=not error, output=text))
                else:
                    preview = {**progress.result(call.get("call_id"), output=text), "kind": "tool_output", "text_mode": "replace"}
                    if self.tool_outputs.get(key) != preview:
                        self.tool_outputs[key] = preview
                        self._emit(preview)

    def stderr(self, line: str) -> None:
        text = strip_ansi(line).strip()
        if text:
            self._emit({"kind": "status", "text": text[:400]})


class AntigravityCLIAdapter(Adapter):
    # manifest `engine.resume`(M1 프로브 실측)를 argv 에 **실제로** 적용한다는 선언. 세션 층은 이것이
    # 있어야 재개 가능으로 내건다 — 토큰을 받기만 하고 버리는 어댑터가 재개를 광고하면 루프 노드가
    # 조용히 기억을 잃는다(검토 루프 2 #1).
    supports_manifest_resume = True
    # `--conversation <id> --model <새 모델>` 은 같은 대화를 새 모델로 잇는다(D535) — 2026-10-30 실측(1.3.4, Gemini → Gemini · Claude · GPT-OSS):
    # conversation_id 그대로 둘째 답이 첫 답을 되풀이했고, 대화 DB `gen_metadata` 가 턴마다 새 모델을 적었다
    resume_switches_model = True
    # 능력 선언(A-13) — 기본은 argv(`-p`), Windows 한도 초과 시 stdin으로 보낸다. 노드 `mcp`는 안 쓴다.
    # 권한은 `--mode`가 edits·plan을 걸지만 `--dangerously-skip-permissions`가 늘 같이 붙는다 — partial.
    prompt_channel = "argv"
    consumes_mcp = False
    enforces_permission = "partial"
    # `/` 명령을 글 그대로(D533) — print 모드는 `/` 로 시작하는 프롬프트를 펼치고(`--disable-slash-commands` 를 달지 않는다), 정체성 · 역할이
    # 없는 raw 노드의 `preamble_prompt` 는 프롬프트 그대로다(긴 프롬프트를 stdin 사건으로 옮겨도 본문은 같다)
    passes_slash_commands = True
    # 네트워크(D403) — `network_levels` 를 적지 않는다(전부 prompt-only). 2026-10-19 실측(agy 1.3.4 `--help`): 검색·브라우저·네트워크를 켜고 끄는 플래그가
    # 없다(`--mode`·`--sandbox`·`--dangerously-skip-permissions` 가 전부) — `--sandbox` 가 무엇을 막는지는 재지 않았다. 읽기 전용(plan·조사 모드)은 `--mode plan`
    # 으로 지키고, 네트워크는 agy 자기 도구에 맡기며 프롬프트 꼬리로만 부탁한다. 걸었다고 믿게 두지 않으려고 러너가 그 사실을 기록과 CLI 에 남긴다.

    def __init__(self, model_entry: dict[str, Any]):
        super().__init__(model_entry)
        self.command = model_entry.get("command", "agy")
        self.cli_model = model_entry.get("cli_model")
        # base → 원래 표시명들. list_models(=split_submodel_efforts)가 채운다.
        self.variants: dict[str, list[str]] = model_entry.get("submodel_variants") or {}
        # 저장된 이름 → 변하지 않는 ID, 화면에 보이는 지금 이름 → 저장된 이름(D814). 한 이름을 둘이 쓰면 먼저 있던 모델이다 - 나중에 온 모델이 가로채지 않는다
        self.ids: dict[str, str] = model_entry.get("submodel_ids") or {}
        self.stored: dict[str, str] = {}
        for name, label in (model_entry.get("submodel_labels") or {}).items():
            self.stored.setdefault(label, name)

    def _display_name(self, submodel: Optional[str], effort: Optional[str]) -> Optional[str]:
        """(base, effort) → 카탈로그가 쥔 이름.

        submodel 이 이미 강도까지 든 이름이면(예전 구조 JSON) 그대로 쓴다 — 하위호환. 화면에서 본 지금 이름으로 적은 것은 그 모델의 저장된 이름으로 읽는다.
        강도를 적지 않았거나 요청한 강도의 변종이 없으면 그 base 의 기본 변종으로 떨어진다(조용한 미실행 방지). 기본 변종은 목록 순서가 아니라
        정해진 차례로 고른다(`single.default_variant`) — 목록을 새로 고친 것만으로 같은 노드가 다른 강도로 돌지 않는다.
        """
        if not submodel:
            return None
        if submodel not in self.variants and submodel not in self.ids:
            submodel = self.stored.get(submodel, submodel)
        variants = self.variants.get(submodel)
        if not variants:
            return submodel  # 쪼개지지 않은 이름(=이미 강도가 들었거나 강도 없는 모델)
        if effort:
            want = f"({str(effort).strip().lower()})"
            for v in variants:
                if v.lower().endswith(want):
                    return v
        return default_variant(submodel, variants)

    def takes_lookup(self, node_spec: dict[str, Any]) -> bool:
        """기억 다리를 호출마다 붙일 수 있는 판인가 — 1.6.0 앞의 agy 는 둘째 `--add-dir` 를 작업 폴더로 삼기도 해서(1.5.32 에서 고쳤다) 결과물이 지울 폴더로 갈 수 있다."""
        found = hostpath.which(self.command) or self.command
        try:
            info = os.stat(found)
            return _own_server(found, info.st_mtime_ns, info.st_size)
        except Exception:  # noqa: BLE001 — 없거나 못 띄우는 CLI 의 실패는 호출이 말한다. 여기서는 기억 도구 없이 간다
            return False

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
        if node_spec.get("memory") == "session" and resume_token == _LAST_SESSION:
            return AdapterResult(text="", duration=0.0, ok=False, error=AMBIGUOUS_RESUME_ERROR)
        # 작업 폴더의 `.agents` 에 적힌 훅과 서버를 뺄 스위치가 없고, 격리한 홈도 그것을 막지 못한다(D890). 믿지 않은 프로젝트에서는 시작하지 않는다
        if await asyncio.to_thread(folder_trust.left_out, workspace_dir, "antigravity"):
            return AdapterResult(text="", duration=0.0, ok=False, error=folder_trust.NO_WAY)
        inherit = harness_mode_of(node_spec) == INHERIT
        # .env API 키 미상속(감사 수정) + 자기 업데이트 끄기(S19 — 업데이터가 새 콘솔 창을 띄운다). 업데이트 끄기는 격리가 아니라
        # `NO_WINDOW` 와 같은 프로세스 위생이라 상속 모드(D111)에도 싣는다
        env = agy_env(clean_env())
        if not inherit:
            home = (await asyncio.to_thread(isolated_antigravity_home,
                                            instance=node_spec.get("id") if context_md else None)).resolve()
            env = isolation_env("agy", home=home, env=env)
        # 상속 모드(D111)는 모든 홈 변수를 실홈 그대로 전달한다.

        # 무제한(timeout=None)이어도 **플래그는 반드시 넘긴다.** agy 자체 print 대기 상한은
        # 기본 5분이라, 안 넘기면 "끝날 때까지"가 조용히 5분으로 되돌아간다. CLI 플래그라
        # 유한한 수가 필요하므로 사실상 무제한인 값을 준다.
        to = _AGY_UNBOUNDED_PRINT_TIMEOUT if timeout is None else int(timeout) + 30
        streaming = on_progress is not None
        body = preamble_prompt(prompt, system_prompt, context_md)
        args = [
            self.command, "-p", body,
            "--dangerously-skip-permissions",
            # agy 는 기본적으로 파일 작업을 자체 scratch(~/.gemini/antigravity-cli/scratch)에
            # 격리한다(실측). --add-dir 로 노드 워크스페이스를 스코프에 넣어야 실제 auto 모드처럼
            # cwd(격리 스크래치 또는 공유 워크스페이스)에 산출물을 남긴다. 절대경로 필수.
            "--add-dir", str(Path(workspace_dir).resolve()),
            # agy 자체 print 대기 상한(기본 5m)이 우리 타임아웃보다 짧으면 조기 종료 —
            # 우리 타임아웃에 맞춰 넉넉히 준다(run_cli 가 실제 kill 을 담당).
            "--print-timeout", f"{to}s",
            "--output-format", "stream-json" if streaming else "json",
        ]
        # 실행 권한(D80) — agy `--mode` 는 accept-edits|plan 만 받는다(2026-08-04 `agy --help`
        # 실측). full 은 위의 --dangerously-skip-permissions 가 이미 담당하므로 플래그 없음.
        # plan 은 --add-dir 이 있어도 hard-block 이다(실측).
        if permission in ("edits", "plan"):
            args += ["--mode", "accept-edits" if permission == "edits" else "plan"]
        # 노드별 submodel + effort → 강도까지 든 이름 → 그 ID. agy 는 강도를 모델에 담으므로
        # ("Gemini 3.6 Flash", "low") 는 "Gemini 3.6 Flash (Low)" 의 ID `gemini-3.6-flash-low` 로 나간다.
        # 상속 모드는 비우면 자기 설정 — 노드가 안 정하면 `--model` 을 안 보낸다(D111).
        submodel = (node_spec.get("model") or {}).get("submodel") or (None if inherit else self.cli_model)
        picked = self._display_name(submodel, node_spec.get("effort"))
        if picked:
            args += ["--model", self.ids.get(picked, picked)]
            # 노드가 강도 없는 ID 를 직접 적었을 때만 별도 --effort 를 전달한다 - 이름에서 온 ID 는 강도를 이미 품는다.
            if node_spec.get("effort") and re.fullmatch(r"[a-z0-9][a-z0-9._:-]*", picked):
                args += ["--effort", str(node_spec["effort"]).strip().lower()]
        # 옛 manifest는 -c(가장 최근 대화)를 쓴다. JSON이 준 실제 conversation_id가 있으면
        # --conversation으로 지정해야 다른 노드·외부 CLI가 만든 최근 대화를 잘못 잇지 않는다.
        # 토큰이 없는 구형 __last__는 위에서 차단한다. 노드 대화는 기록 문맥으로 새로 시작한다.
        session_token = None
        if node_spec.get("memory") == "session" and resume_token:
            r_args = (engine_hint(node_spec, "resume") or {}).get("args")
            needs_id = any("{session}" in str(a) for a in (r_args or []))
            if r_args and not (needs_id and resume_token == _LAST_SESSION):
                tpl = fill_args(r_args, {"session": resume_token, "prompt": ""},
                                drop_empty=("prompt",))
                if resume_token != _LAST_SESSION and any(flag in tpl for flag in ("-c", "--continue")):
                    tpl = [arg for arg in tpl if arg not in ("-c", "--continue")]
                    if "--conversation" not in tpl:
                        tpl += ["--conversation", resume_token]
                if tpl:
                    args += tpl
                    session_token = resume_token

        resuming = session_token is not None
        if resuming:
            # -c도 별도 프로세스의 result.usage가 이전 턴까지 누적된다. 표시가 없어도
            # 이번 프로세스의 DONE 단계만 수집해야 재시도·루프가 이전 토큰을 또 세지 않는다.
            streaming = True
            args[args.index("--output-format") + 1] = "stream-json"
        input_text = None
        # 기억 다리(D799) — 함께 쓰는 agy 서버에 붙으면 다리가 이 호출보다 오래 살 수 있어 이 호출만의 것으로 띄운다
        memory = await asyncio.to_thread(_memory_folder, node_spec["_memory_mcp"]) if node_spec.get("_memory_mcp") else None
        if memory is not None:
            args += ["--add-dir", str(memory), "--no-server"]
        # 긴 대화는 CreateProcess 한도 전에 stdin으로 옮긴다. 짧은 호출은 기존 print 모드를 유지한다.
        # agy의 text 입력은 stdin을 읽지 않으므로 user 이벤트 하나를 보내고 파이프를 닫는다.
        if _winexec.command_line_problem([hostpath.resolve_exe(args[0]), *args[1:]]):
            args[1:3] = ["--input-format", "stream-json"]
            args[args.index("--output-format") + 1] = "stream-json"
            streaming = True
            input_text = json.dumps({"event": "user", "message": {"content": body}}, ensure_ascii=False) + "\n"
        progress = _ProgressStream(on_progress) if streaming else None
        try:
            res = await run_cli(
                args, cwd=workspace_dir, env=env, input_text=input_text, timeout=timeout,
                on_line=progress.line if progress else None,
                on_stderr_line=progress.stderr if progress else None,
            )
        finally:
            if memory is not None:
                shutil.rmtree(memory, ignore_errors=True)
        if res.timed_out:
            return AdapterResult(text="", duration=res.duration, ok=False, error="timeout", raw=res.stderr)

        obj, is_stream = _result_object(res.stdout)
        requires_result = streaming or is_stream
        response = obj.get("response") if obj is not None else None
        text = _strip_done(response if isinstance(response, str)
                           else "" if obj is not None or requires_result else res.stdout.strip())
        tokens = progress.current_usage() if resuming else _usage_tokens(obj.get("usage")) if obj else {}
        status = obj.get("status") if obj else None
        ok = res.returncode == 0 and bool(text) and (
            status == "SUCCESS" or (not requires_result and status is None))
        err = None
        if not ok:
            err = (str(obj.get("error") or "") if obj else "")
            if not err and status and status != "SUCCESS":
                err = f"antigravity: {status}"
            err = (err or res.stderr.strip() or (res.stdout.strip() if not obj and not requires_result else "")
                   or ("antigravity: stream ended without a successful result"
                   if requires_result else "antigravity: empty response"))[:500]
        elif on_progress is not None and progress and not progress.has_text:
            # 일부 CLI 버전은 중간 응답 없이 최종 결과만 보낸다. 이때도 답은 한 번 표시한다.
            try:
                on_progress({"kind": "say", "text": text})
            except Exception:  # 표시용 콜백 실패가 정상 결과를 뒤집지 않는다.
                pass
        return AdapterResult(
            text=text if ok else "", duration=res.duration, tokens=tokens, tokens_estimated=not bool(tokens),
            raw=res.stdout + res.stderr,
            ok=ok, error=err, session_token=(obj.get("conversation_id") if obj else None) or session_token,
        )


# 세션 층의 "가장 최근 세션" 표식(sessions.LAST_SESSION 과 같은 값) — 순환 임포트를 피하려고 값만 든다.
_LAST_SESSION = "__last__"


def _usage_tokens(value: Any) -> dict[str, int | float]:
    """입력에 이미 포함된 캐시와 출력에 포함된 추론을 두 번 더하지 않는다."""
    from backend.usage_ledger import number
    if not isinstance(value, dict):
        return {}
    names = {"input": "input_tokens", "output": "output_tokens", "total": "total_tokens",
             "cached": "cache_read_tokens", "reasoning": "thinking_tokens"}
    tokens = {key: number(value.get(source)) for key, source in names.items()}
    tokens = {key: count for key, count in tokens.items() if count is not None}
    if "total" not in tokens and "input" in tokens and "output" in tokens:
        tokens["total"] = tokens["input"] + tokens["output"]
    return tokens if any(key in tokens for key in ("total", "input", "output")) else {}


def _strip_done(text: str) -> str:
    """말미의 단독 '[DONE]' 마커 제거(개인 컨텍스트 누수 방어 — 격리 홈에선 안 나오지만 방어적)."""
    lines = text.splitlines()
    while lines and lines[-1].strip() in ("[DONE]", ""):
        lines.pop()
    return "\n".join(lines).strip()


# T3 Code 엔진 포크(`antigravityAuthSupport.ts`)와 같은 ACP 앱 데이터 하위 폴더명(D682).
ACP_APP_DATA_DIR = "antigravity-acp"
# `AcpCLIAdapter` 전용 격리 가족 이름 — 기존 print 경로의 `isolated_antigravity_home()`(실홈 OAuth 복사)을 타지 않는다(D682).
ACP_FAMILY = "agy-acp"
_APP_DATA_SEGMENT_RE = re.compile(r"[A-Za-z0-9._-]+")
# T3 Code (`antigravityAuthSupport.ts`) 와 같이 격리된 `agy acp` 자식에서 걷어 내는 주변 프로필·인증 환경 변수(D682).
_ACP_STRIP_ENV = frozenset({
    "GEMINI_HOME",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_LOCATION",
    "GOOGLE_CLOUD_QUOTA_PROJECT",
    "GOOGLE_GENAI_USE_VERTEXAI",
    "GCLOUD_PROJECT",
    "CLOUDSDK_CORE_PROJECT",
    "AGY_ACP_CCPA_PROJECT",
    "AGY_ACP_ENABLE_OAUTH",
    "AGY_ACP_FORCE_FILE_STORAGE",
    "ANTIGRAVITY_HARNESS_PATH",
    "CHROME_CRASHPAD_PIPE_NAME",
})


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _validate_app_data_dir(name: str) -> str:
    """`--app-data-dir` 는 `agy acp` 가 프로필 아래에 붙이는 안전한 상대 폴더명만 받는다."""
    if not isinstance(name, str):
        raise TypeError("app_data_dir must be a string")
    if not name or not name.strip():
        raise ValueError("app_data_dir must be a non-empty relative path")
    if _has_control_chars(name):
        raise ValueError(f"app_data_dir must not contain control characters: {name!r}")
    if name.startswith(("/", "\\")) or ntpath.splitdrive(name)[0]:
        raise ValueError(f"app_data_dir must be relative: {name!r}")
    if name.startswith(("-", "~")):
        raise ValueError(f"app_data_dir must not start with '-' or '~': {name!r}")
    if "{" in name or "}" in name:
        raise ValueError(f"app_data_dir must not contain placeholder braces: {name!r}")
    if ":" in name:
        raise ValueError(f"app_data_dir must not contain ':': {name!r}")
    parts = re.split(r"[\\/]", name)
    if not parts:
        raise ValueError("app_data_dir must be a non-empty relative path")
    for seg in parts:
        if (
            not seg
            or seg in (".", "..")
            or seg.startswith("-")
            or seg.endswith((" ", "."))
            or not _APP_DATA_SEGMENT_RE.fullmatch(seg)
        ):
            raise ValueError(f"app_data_dir contains invalid path segment {seg!r}: {name!r}")
    return "/".join(parts)


def _resolve_dir_arg(value: str | os.PathLike[str], name: str) -> str:
    """`--gemini-dir` · `--add-dir` 경로 인자를 검증하고 절대 경로 문자열로 정규화한다.

    ACP 인자 템플릿(`_argv` · `_mentions`)과 충돌하는 자리표시 중괄호(`{` · `}`)는 입력과 정규화 결과 양쪽에서 거절한다.
    """
    if isinstance(value, (bytes, bytearray)) or not isinstance(value, (str, os.PathLike)):
        raise TypeError(f"{name} must be a path string or os.PathLike")
    raw = os.fspath(value)
    if not isinstance(raw, str):
        raise TypeError(f"{name} must resolve to a str path")
    if not raw.strip():
        raise ValueError(f"{name} must not be empty or whitespace")
    if _has_control_chars(raw):
        raise ValueError(f"{name} must not contain control characters: {raw!r}")
    if "{" in raw or "}" in raw:
        raise ValueError(f"{name} must not contain placeholder braces: {raw!r}")
    resolved = str(Path(raw).resolve())
    if _has_control_chars(resolved):
        raise ValueError(f"{name} must not contain control characters: {resolved!r}")
    if "{" in resolved or "}" in resolved:
        raise ValueError(f"{name} must not contain placeholder braces: {resolved!r}")
    return resolved


def _has_gemini_dir_arg(args: Any) -> bool:
    """`acp.args` 에 항상 전달되는 비어 있지 않은 `--gemini-dir` 인자가 있는지 확인한다."""
    if not isinstance(args, list):
        return False
    for index, item in enumerate(args):
        if isinstance(item, str):
            if item == "--gemini-dir" and index + 1 < len(args) and isinstance(args[index + 1], str) and args[index + 1].strip():
                return True
            if item.startswith("--gemini-dir=") and item.split("=", 1)[1].strip():
                return True
    return False


def acp_isolated_env(spec: dict[str, Any]) -> dict[str, str]:
    """`agy-acp` 전용 격리 환경(D682).

    기존 print 경로의 `isolated_antigravity_home()`(실홈 OAuth 토큰 복사)을 절대 호출하지 않는다.
    상속된 `GEMINI_HOME` 과 주변 Google/Antigravity ACP 환경 변수를 제거하고, 빈 격리 HOME 과
    관리되는 프로필만 사용한다. 명세에 `--gemini-dir` 도 `acp.env.GEMINI_HOME` 도 없으면
    실홈에서 복사하지 않는 빈 Nabla 관리 프로필(`cli_home_root()/agy-acp-home`)로 `GEMINI_HOME` 을 고정한다.
    """
    from backend.executor.adapters import isolation

    env = {k: v for k, v in clean_env().items() if k.upper() not in _ACP_STRIP_ENV}
    empty_home = isolation.isolated_empty_home(ACP_FAMILY).resolve()
    isolation.set_shell_home(env, empty_home)
    extra = spec.get("env") if isinstance(spec.get("env"), dict) else {}
    has_explicit_gemini_home = any(str(k).upper() == "GEMINI_HOME" and str(v).strip() for k, v in extra.items())
    if not has_explicit_gemini_home and not _has_gemini_dir_arg(spec.get("args")):
        managed_profile = (isolation.cli_home_root() / "agy-acp-home").resolve()
        managed_profile.mkdir(parents=True, exist_ok=True)
        env["GEMINI_HOME"] = str(managed_profile)
    agy_env(env)
    return env


def acp_launch_args(
    *,
    gemini_dir: Optional[str | os.PathLike[str]] = None,
    app_data_dir: Optional[str] = None,
    add_dirs: Optional[Iterable[str | os.PathLike[str]]] = None,
    process_per_session: bool = False,
    sandbox: bool = False,
    dangerously_skip_permissions: bool = False,
) -> list[str]:
    """Google 공식 `agy acp` 기동 인자를 T3 Code 엔진 포크(`antigravityAuthSupport.ts`)와 같은 꼴로 조립한다(D682).

    - `gemini_dir` 가 있으면 `--gemini-dir <절대경로>` 와 `--app-data-dir <상대경로>`(기본 `antigravity-acp`)를 붙인다.
    - `process_per_session=True` 는 HTTP MCP 서버에 필요한 `--process-per-session` 을 켠다.
    """
    args = ["acp"]
    if gemini_dir is not None:
        args += ["--gemini-dir", _resolve_dir_arg(gemini_dir, "gemini_dir")]
        resolved_app_data = ACP_APP_DATA_DIR if app_data_dir is None else app_data_dir
        args += ["--app-data-dir", _validate_app_data_dir(resolved_app_data)]
    elif app_data_dir is not None:
        args += ["--app-data-dir", _validate_app_data_dir(app_data_dir)]
    if add_dirs is not None:
        if isinstance(add_dirs, (str, bytes, bytearray, os.PathLike)):
            raise TypeError("add_dirs must be an iterable of directory paths, not a single path or string")
        for directory in add_dirs:
            args += ["--add-dir", _resolve_dir_arg(directory, "add_dirs entry")]
    if process_per_session:
        args.append("--process-per-session")
    if sandbox:
        args.append("--sandbox")
    if dangerously_skip_permissions:
        args.append("--dangerously-skip-permissions")
    return args


def acp_model_spec(
    *,
    command: str = "agy",
    model_id: str = "antigravity-acp",
    cli_model: str = "agent-default",
    gemini_dir: Optional[str | os.PathLike[str]] = None,
    app_data_dir: Optional[str] = None,
    add_dirs: Optional[Iterable[str | os.PathLike[str]]] = None,
    process_per_session: bool = False,
    sandbox: bool = False,
    dangerously_skip_permissions: bool = False,
    extra_env: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """`AcpCLIAdapter` 가 바로 실행할 수 있는 Antigravity ACP 모델 명세를 만든다(D682).

    - `adapter: "acp"` → `consumes_mcp=True`(`session/new` `mcpServers` 전달).
    - `acp.family: "agy-acp"` → 격리 모드에서 print용 `isolated_antigravity_home()` 을 호출하지 않고
      `acp_isolated_env` 로 상속된 `GEMINI_HOME` · 주변 프로필 변수를 제거한 뒤 관리되는 프로필과 빈 격리 HOME 만 쓴다.
    - `AGY_CLI_DISABLE_AUTO_UPDATE=true` 는 상속 모드에서도 자기 업데이트 콘솔 창을 막는다(S19).
    """
    resolved_gemini_dir = _resolve_dir_arg(gemini_dir, "gemini_dir") if gemini_dir is not None else None
    env = {AGY_SELF_UPDATE_ENV: "true"}
    if resolved_gemini_dir is not None:
        env["GEMINI_HOME"] = resolved_gemini_dir
    if extra_env:
        for key, value in extra_env.items():
            k = str(key)
            if k.upper() == "GEMINI_HOME":
                if resolved_gemini_dir is not None:
                    if _resolve_dir_arg(str(value), "extra_env['GEMINI_HOME']") != resolved_gemini_dir:
                        raise ValueError("extra_env['GEMINI_HOME'] conflicts with gemini_dir")
                    continue
                if not str(value).strip():
                    raise ValueError("extra_env['GEMINI_HOME'] must not be empty or whitespace")
                env["GEMINI_HOME"] = str(value)
                continue
            env[k] = str(value)
    args = acp_launch_args(
        gemini_dir=resolved_gemini_dir,
        app_data_dir=app_data_dir,
        add_dirs=add_dirs,
        process_per_session=process_per_session,
        sandbox=sandbox,
        dangerously_skip_permissions=dangerously_skip_permissions,
    )
    return {
        "id": model_id,
        "interface": "cli",
        "adapter": "acp",
        "command": command,
        "agentic": True,
        "cli_model": cli_model,
        "submodels": [cli_model],
        "supports_session": True,
        "acp": {
            "args": args,
            "family": ACP_FAMILY,
            "env": env,
        },
    }
