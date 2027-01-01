"""Codex CLI 어댑터.

헤드리스: `codex exec --ignore-user-config --json -o <lastmsg>`. 격리: CODEX_HOME 를 auth.json 만
담은 throwaway dir 로 지정(개인 AGENTS.md 미주입) + --ignore-user-config. 프롬프트는 stdin,
최종 메시지는 --output-last-message 파일로 수거. 권한 프롬프트 회피를 위해 승인/샌드박스 우회.
토큰: --json stdout 의 마지막 token_count 이벤트(세션 누적 실측) — rate_limits 는
usage.update_codex_rate_limits 훅으로 게이지에 실시간 반영.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import tempfile
import threading
import time
import tomllib
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from backend import answer_source, api_errors, folder_trust, safepath
from backend.adapter_trace import InvocationTrace
from backend.executor.adapters import progress
from backend.executor.adapters.base import (
    DEFAULT_PERMISSION, Adapter, AdapterResult, engine_hint, fill_args, has_token_counts, human_cli_error, network_of, tell_status)
from backend.executor.adapters.cli_common import clean_env, memory_url, run_cli, strip_audit_fields
from backend.executor.adapters.isolation import (
    INHERIT, harness_mode_of, home_name, isolated_codex_home, isolation_args, isolation_env,
)
from backend.executor.output_parser import native_schema
from backend.single import fanout_limits
from backend.approval_actions import arguments_action
from backend.executor.adapters.progress_redaction import ProgressRedactor

# 진행 조각(D108 · D533) — `codex exec --json` 의 JSONL 이벤트를 화면용 조각으로. 형태는 2026-07-20
# 실측(`turn.completed` 의 usage)과 같은 파일이고, item 이벤트는 **관용적으로** 읽는다 —
# 벤더가 항목 이름을 바꿔도 조용히 빈 목록을 낼 뿐 답 추출(-o 파일)은 무영향이다.
# 항목의 필드는 `codex-rs` 의 exec 이벤트 정의 기준이다. 호출은 `item.started` 에서 한 번만 내고(감사도 한 번), 끝은 같은 항목의
# `item.completed` 가 `result` 로 낸다 — 둘을 항목 id(`call_id`)가 잇는다.
_WRITE_ITEMS = {"file_change", "patch", "apply_patch", "file_edit"}


def stream_events(line: str, *, audit: bool = False) -> list[dict[str, Any]]:
    """`--json` 한 줄 → 진행 조각들. 표시할 게 없으면 빈 목록. `audit` 이 거짓이면 감사 칸을 뺀다."""
    try:
        obj = json.loads(line)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(obj, dict):
        return []
    t = str(obj.get("type") or "")
    item = obj.get("item") if isinstance(obj.get("item"), dict) else None
    if item is None or not t.startswith("item."):
        return []
    return [strip_audit_fields(event, audit=audit) for event in _item_events(t, item)]


class _ProgressStream:
    """호출 하나의 항목 수명. 갱신은 스냅숏으로 바꾸고 완료 때 같은 글을 다시 붙이지 않는다.

    순수한 `stream_events` 는 옛 완성 블록 계약을 유지한다. 실제 스트리밍 호출은 이 판독기를 한 번 만들어
    reasoning · agent_message 의 중간 글과 command_execution 의 제한된 출력 미리보기도 전달한다.
    """

    def __init__(self, redaction_values=()):
        self.blocks: dict[str, tuple[str, str, bool]] = {}
        self.calls: set[str] = set()
        self.outputs: dict[str, dict[str, Any]] = {}
        self.results: dict[str, list[dict[str, Any]]] = {}
        self.redactor = ProgressRedactor(redaction_values)

    def feed(self, line: str, *, audit: bool = False) -> list[dict[str, Any]]:
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            return []
        if not isinstance(obj, dict) or obj.get("type") not in {"item.started", "item.updated", "item.completed"}:
            return []
        item = obj.get("item")
        if not isinstance(item, dict):
            return []
        event_type, item_type, ident = obj["type"], item.get("type"), item.get("id")
        if not isinstance(ident, str) or not ident:
            return stream_events(line, audit=audit)
        done = event_type == "item.completed"
        if item_type in {"reasoning", "agent_message"}:
            text = item.get("text")
            if text is None and event_type == "item.started":
                text = ""
            if not isinstance(text, str):
                return []
            text = self.redactor.snapshot(text, complete=done)
            if item_type == "reasoning" and len(text) > progress.THOUGHT_CHARS:
                text = text[:progress.THOUGHT_CHARS - 1] + "…"
            kind = "think" if item_type == "reasoning" else "say"
            state = (kind, text, done)
            previous = self.blocks.get(ident)
            if previous == state or (previous and previous[2] and not done):
                return []
            self.blocks[ident] = state
            append = previous is None or text.startswith(previous[1])
            piece = text[len(previous[1]):] if previous and append else text
            return [{"kind": kind, "text": piece, "block_id": ident, "text_mode": "append" if append else "replace", "block_done": done}]

        if item_type == "command_execution" and event_type == "item.updated":
            if ident in self.results or not isinstance(item.get("aggregated_output"), str):
                return []
            output = {**progress.result(ident, output=self.redactor.snapshot(item["aggregated_output"])),
                      "kind": "tool_output", "text_mode": "replace"}
            if self.outputs.get(ident) == output:
                return []
            self.outputs[ident] = output
            return [output]

        events = _item_events(event_type, item)
        if event_type == "item.started" and item_type in _CALL_ITEMS:
            if ident in self.calls or ident in self.results:
                return []
            self.calls.add(ident)
            for event in events:
                if event.get("kind") == "tool":
                    event["tool_status"] = "running"
                    if item_type == "command_execution":
                        from backend.redact import audit_text

                        command = item.get("command")
                        event["target"] = audit_text(self.redactor.snapshot(command if isinstance(command, str) else "", complete=True),
                                                   data_root=Path("."))[:120]
        for event in events:
            if event.get("kind") == "result" and isinstance(event.get("text"), str):
                event["text"] = self.redactor.snapshot(event["text"], complete=True)
        if done and item_type in _CALL_ITEMS:
            if self.results.get(ident) == events:
                return []
            self.results[ident] = events
        return [strip_audit_fields(event, audit=audit) for event in events]


def _item_events(t: str, item: dict[str, Any]) -> list[dict[str, Any]]:
    it = str(item.get("type") or "")
    started, done = t == "item.started", t == "item.completed"
    call = {"call_id": item["id"]} if isinstance(item.get("id"), str) and item["id"] else {}
    if it in ("reasoning", "agent_message"):
        event = (progress.think if it == "reasoning" else progress.say)(item.get("text")) if done else None
        return [event] if event else []
    if it in _WRITE_ITEMS:
        # 파일 변경은 어느 `item.*` 에서든 낸다(종전 그대로) — 화면은 같은 `call_id` 를 한 줄로 접는다
        changes = item.get("changes") if isinstance(item.get("changes"), list) else []
        target = ", ".join(str((c or {}).get("path") or "") for c in changes[:3] if isinstance(c, dict))
        write = {"kind": "write", "tool": "patch", "target": (target or str(item.get("path") or ""))[:120], **call, "detail": item,
                 "action": {"source": "codex", "tool": "patch", "paths": [str(c.get("path")) for c in changes if isinstance(c, dict)]}}
        return [write, progress.result(call.get("call_id"), ok=item.get("status") != "failed", output=_error_of(item))] if done else [write]
    if it == "todo_list":
        # 계획(update_plan)은 체크 목록이 결과다 — 갱신마다 같은 `call_id` 의 결과로 다시 낸다
        steps = [s for s in item.get("items") or [] if isinstance(s, dict)]
        checklist = "\n".join(("✔ " if s.get("completed") else "□ ") + str(s.get("text") or "") for s in steps)
        plan = progress.result(call.get("call_id"), output=checklist)
        return [{"kind": "tool", "tool": "update_plan", "target": "", **call}, plan] if started else [plan]
    if started:
        event = _call_started(it, item)
        return [{**event, **call}] if event else []
    if done:
        return [_call_finished(it, item, call.get("call_id"))] if it in _CALL_ITEMS else []
    return []


# 호출 항목(D130 이전엔 버려졌다 — 노드 안에서 자식을 띄웠는지·웹을 뒤졌는지·MCP 를 불렀는지가 답에 섞여 사라졌다)
_CALL_ITEMS = ("command_execution", "collab_tool_call", "web_search", "mcp_tool_call")


def _call_started(it: str, item: dict[str, Any]) -> Optional[dict[str, Any]]:
    if it == "command_execution":
        return {"kind": "tool", "tool": "shell", "target": str(item.get("command") or "")[:120], "detail": item.get("command"),
                "action": {"source": "codex", "tool": "shell", "command": item.get("command")}}
    if it == "collab_tool_call":
        tool = str(item.get("tool") or "collab")
        return {"kind": "tool", "tool": tool, "target": " ".join(str(item.get("prompt") or "").split())[:120], "detail": item.get("prompt")}
    if it == "web_search":
        return {"kind": "tool", "tool": "web_search", "target": str(item.get("query") or "")[:120], "detail": item.get("query")}
    if it == "mcp_tool_call":
        name = ".".join(str(item.get(k)) for k in ("server", "tool") if item.get(k)) or "mcp"
        return {"kind": "tool", "tool": name, "target": "", "detail": item, "action": {"source": "codex", "tool": name,
                **arguments_action(item.get("arguments") or {})}}
    return None


def _call_finished(it: str, item: dict[str, Any], call_id: Optional[str]) -> dict[str, Any]:
    """호출 항목의 `item.completed` → `result`. 셸은 종료 코드가 있으면 그것으로, 없으면 상태로 성공을 가른다."""
    status, error = item.get("status"), _error_of(item)
    if it == "command_execution":
        code = item.get("exit_code")
        known = isinstance(code, int) and not isinstance(code, bool)
        output = item.get("aggregated_output")
        return progress.result(call_id, ok=code == 0 if known else status == "completed",
                               output=output if isinstance(output, str) else None, **({"exit_code": code} if known else {}))
    output = error
    if it == "mcp_tool_call" and error is None and isinstance(item.get("result"), dict):
        output = progress.content_text(item["result"].get("content"))
    return progress.result(call_id, ok=error is None and status != "failed", output=output)


def _error_of(item: dict[str, Any]) -> Optional[str]:
    """항목의 `error`(`{message}` 또는 글) — 없으면 None."""
    error = item.get("error")
    message = error.get("message") if isinstance(error, dict) else error
    return message if isinstance(message, str) and message else None


# codex 0.179.0의 event_processor_with_jsonl_output.rs가 만드는 오류 항목의 문장만 읽는다. 괄호 안은 사유의 이름이고 지금은 HighRiskCyberActivity 하나다.
_REROUTED = re.compile(r"model rerouted: ([A-Za-z0-9._-]+) -> ([A-Za-z0-9._-]+) \(\w+\)")


def native_facts(stdout: str, *, requested: Optional[str] = None, answered: bool = True) -> dict[str, Any]:
    """`--json` 스트림에서 codex 가 스스로 보고한 실행 사실(`AdapterResult.native`) — 자식 세션, 웹 검색, 답한 모델.

    자식은 `collab_tool_call` 항목의 `tool: spawn_agent` 다. 같은 항목이 started·updated·completed 로 여러 번 오므로
    항목 id 로 한 번만 센다(id 가 없으면 completed 만 센다). 하나도 없으면 빈 dict — 0 으로 채우지 않는다.
    """
    spawned: set[str] = set()
    failed: set[str] = set()
    searches: set[str] = set()
    anon = 0
    asked, actual = requested, None
    for ln in stdout.splitlines():
        if '"collab_tool_call"' not in ln and '"web_search"' not in ln and "rerouted" not in ln:
            continue
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("type") == "model/rerouted":  # 스웜이 나눠 쓰는 app-server
            old, new = obj.get("fromModel"), obj.get("toModel")
            if all(isinstance(m, str) and m and m.isprintable() for m in (old, new)):
                asked, actual = asked or old, new
            continue
        item = obj.get("item")
        if not isinstance(item, dict):
            continue
        done = obj.get("type") == "item.completed"
        key = str(item.get("id") or "")
        if item.get("type") == "collab_tool_call" and item.get("tool") == "spawn_agent":
            if key:
                spawned.add(key)
                if done and item.get("status") == "failed":
                    failed.add(key)
            elif done:
                anon += 1
        elif item.get("type") == "web_search" and (key or done):
            searches.add(key or f"#{len(searches)}")
        elif done and item.get("type") == "error" and not item.get("severity"):
            if match := _REROUTED.fullmatch(str(item.get("message"))):
                asked, actual = asked or match[1], match[2]
    facts: dict[str, Any] = {}
    if answered and asked and actual and asked != actual:
        facts["answered_by"] = actual
        if not requested:
            facts["requested_model"] = asked
    if spawned or anon:
        facts["subagents"] = {"spawned": len(spawned) + anon, "failed": len(failed)}
    if searches:
        facts["web_searches"] = len(searches)
    return facts


def _last_agent_message(stdout: str) -> Optional[str]:
    """`--json` 스트림의 마지막 `item.completed`/`agent_message` 텍스트 — `-o` 를 못 쓰는 재개 경로용."""
    last = None
    for ln in stdout.splitlines():
        if '"agent_message"' not in ln:
            continue
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            continue
        item = obj.get("item") if isinstance(obj, dict) else None
        if (isinstance(item, dict) and obj.get("type") == "item.completed"
                and item.get("type") == "agent_message" and item.get("text")):
            last = str(item["text"])
    return last


def _event_message(value: Any) -> Optional[str]:
    """`error` 이벤트의 `message`, 또는 `turn.failed` 의 `error: {message}` — 비었으면 None."""
    if isinstance(value, dict):
        value = value.get("message")
    if not isinstance(value, str):
        return None
    return value.strip() or None


def turn_failure(stdout: str) -> Optional[str]:
    """`--json` 스트림이 턴을 실패로 닫았으면 그 문면, 아니면 None (V2-A-2, D116).

    codex 는 치명 오류를 `{"type":"error","message":…}` 로 알리고 턴을 `{"type":"turn.failed","error":{"message":…}}`
    로 닫는다. 예전엔 이것을 안 봐서, 한도 초과로 끝난 턴의 **중간 서술**(`agent_message` "먼저 레포 구조를 읽겠습니다")이
    `ok` 답이 되고 폴백도 돌지 않았다. 재연결 안내 같은 일시 오류도 `error` 로 오지만 그 뒤에 `turn.completed` 가 오면
    복구된 것이다 — 그래서 마지막 턴 종결이 `turn.failed` 이거나, 종결 없이 `error` 로 끝났을 때만 실패로 본다.
    """
    pending: Optional[str] = None
    failed: Optional[str] = None
    for ln in stdout.splitlines():
        if '"error"' not in ln and '"turn.' not in ln:
            continue
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        kind = obj.get("type")
        if kind == "error":
            pending = _event_message(obj) or "codex: error event without a message"
        elif kind == "turn.failed":
            failed = _event_message(obj.get("error")) or pending or "codex: the turn failed"
            pending = None
        elif kind == "turn.completed":
            failed = pending = None
    return failed or pending


def _sandbox_mode(permission: str) -> str:
    """재개 경로용 `-c sandbox_mode=` 값 — `_perm_args` 와 같은 표(win32 edits 는 danger-full-access)."""
    args = _perm_args(permission)
    if "--dangerously-bypass-approvals-and-sandbox" in args:
        return "danger-full-access"
    return args[args.index("--sandbox") + 1] if "--sandbox" in args else "workspace-write"


def thread_id_from(stdout: str) -> Optional[str]:
    """`{"type":"thread.started","thread_id":…}` — 재개 토큰. 없으면 None."""
    for ln in stdout.splitlines():
        if '"thread.started"' not in ln:
            continue
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "thread.started" and obj.get("thread_id"):
            return str(obj["thread_id"])
    return None

# 실행 권한(D80) → codex 네이티브 플래그. `--sandbox` 는 read-only|workspace-write|
# danger-full-access 를 받는다(2026-08-04 `codex exec --help` 실측).
# ⚠️ edits(workspace-write)는 **네트워크도 막는다** — pip install·git push 가 필요한 작업은
# full 이어야 한다. 그래서 기본은 full 로 둔다(D80 사용자 결정).
_PERM_ARGS: dict[str, list[str]] = {
    "full": ["--dangerously-bypass-approvals-and-sandbox"],
    "edits": ["--sandbox", "workspace-write"],
    "plan": ["--sandbox", "read-only"],
}


def _perm_args(permission: str) -> list[str]:
    """권한 → codex 플래그. Windows 의 `edits` 는 아래 실측 때문에 한 단 더 연다.

    2026-09-03 실측(어댑터 경로, `codex exec --sandbox workspace-write`): 모델이 `python --version`
    을 돌리려 하자 `exec_command failed … CreateProcess { Rejected("… powershell.exe … blocked by
    policy") }` — Windows 샌드박스가 셸 프로세스 생성 자체를 막는다. 실팀(run 7c5736f803d8)의
    codex 디버거가 "powershell.exe 및 cmd.exe 실행이 정책상 거부" 로 테스트를 못 돌린 원인이다.
    같은 실측에서 `--sandbox danger-full-access` 는 명령이 돈다. 그래서 win32 의 edits 는
    샌드박스를 푼다(`--dangerously-bypass-approvals-and-sandbox` 가 아니다 - 승인 정책은 부르는 쪽이 `never` 로 적는다, #1874).
    POSIX 는 workspace-write 가 명령을 허용하므로 표 그대로다.
    """
    if permission == "edits" and sys.platform == "win32":
        return ["--sandbox", "danger-full-access"]
    return list(_PERM_ARGS[permission])


# 노드의 네트워크 요청(D402)을 codex 설정으로 — 2026-10-19 실측(codex-cli 0.163.0, `--ignore-user-config`, Windows):
#  · 웹은 두 길이다. 벤더가 호스팅하는 웹 검색·열람 도구(`web_search = disabled|cached|indexed|live`)와 샌드박스 안 셸 명령의 네트워크.
#    둘은 설정이 따로다 — 공식 문서도 "web search has its own setting" 이라 적는다.
#  · `--sandbox read-only` 만 주면 셸 네트워크는 막히고(`codex sandbox` 의 curl: 죽은 프록시로 연결 실패) 웹 도구는 기본값으로 돈다
#    (`open_page` 가 example.com 을 열었다). `-c web_search="disabled"` 면 웹 도구가 없어 열람이 막혔다(모델이 "가져오지 못했다" 고 답했다).
#  · 읽기 전용 + 셸 네트워크는 `sandbox_workspace_write.network_access` 로 안 된다(그 키는 workspace-write 전용이다). 권한 프로필이 길이다 —
#    `default_permissions` + `[permissions.<이름>] extends = ":read-only"` + `network.enabled = true`. `codex debug prompt-input` 이 모델에게
#    "sandbox_mode is read-only … Network access is enabled" 로 보였고, 같은 프로필 아래 `codex sandbox` 의 python·node HTTPS 가 200 을 받았다
#    (Schannel 을 쓰는 curl.exe·PowerShell 은 제한 토큰 샌드박스에서 TLS 인증 핸들을 못 얻어 실패 — 도구 쪽 한계다). 프로필은 config.toml 의
#    `sandbox_mode` 를 이긴다(상속 모드에서도 충돌 없이 읽기 전용 + 네트워크로 뜬다).
#  · 이 기계에서는 읽기 전용 샌드박스가 모델의 셸 명령 자체를 막았다(`CreateProcess … blocked by policy`) — 그래서 Windows 읽기 전용의 실질 웹 길은
#    호스팅 도구다. 셸 네트워크 설정은 POSIX 와 셸이 열린 상속 설정을 위한 것이다.
#  · `--sandbox read-only` 는 프로필과 같이 둔다 — 프로필을 모르는 옛 판은 읽기 전용 샌드박스(네트워크 없음)로 떨어진다. 넓어지지 않는다.
_NET_PROFILE = "nabla_net"


def _network_flags(permission: str, network: Optional[bool]) -> list[str]:
    """네트워크 요청 → `-c` 덮어쓰기 목록. `-c` 는 호출에만 걸리고 사용자의 config.toml 을 고치지 않는다(D111). None 이면 종전 그대로다."""
    # 값은 따옴표 없이 쓴다 — TOML 로 못 읽으면 글 그대로 받는다(`codex exec --help` 의 `-c` 설명)는 규칙이라 이 파일의 다른 `-c`(model · sandbox_mode …)와
    # 같고, 따옴표가 든 인자를 거부하는 Windows 의 cmd shim(`_winexec`)에도 걸리지 않는다. 2026-10-19 실측: 맨 낱말 `web_search=bogus` 는 거절되고
    # `live`·`disabled` 는 받아들여졌다 — 글 그대로 읽힌다.
    if network is None:
        return []
    if not network:
        flags = ["-c", "web_search=disabled"]
        if permission == "edits" and sys.platform != "win32":
            # workspace-write 의 기본은 네트워크 차단이지만 상속 모드에서는 사용자의 config 가 켰을 수 있다 — 명시해서 끈다
            flags += ["-c", "sandbox_workspace_write.network_access=false"]
        return flags
    flags = ["-c", "web_search=live"]
    if permission == "plan":
        flags += ["-c", f"default_permissions={_NET_PROFILE}",
                  "-c", f"permissions.{_NET_PROFILE}.extends=:read-only",
                  "-c", f"permissions.{_NET_PROFILE}.network.enabled=true"]
    elif permission == "edits" and sys.platform != "win32":
        flags += ["-c", "sandbox_workspace_write.network_access=true"]
    return flags


def _folder_names(folder: str) -> list[str]:
    """Codex 의 `projects` 에 적는 폴더 이름. Windows 에서는 소문자로 적힌 것이 다른 표기를 이긴다(0.179.0 실측)."""
    if not re.match(r"[A-Za-z]:|[\\/]{2}", folder):
        return [folder]
    return [folder, re.sub(r"[A-Z]+", lambda found: found[0].lower(), folder), folder.lower()]


def left_out_args(folder: str | Path) -> list[str]:
    """Codex 가 이 프로젝트를 믿지 않게 하는 인자(D890). 사람의 Codex 가 이 폴더를 믿어 두었으면 거기 적힌 서버가 시작된다.

    작업 폴더만 적으면 위 폴더의 서버가 남고, worktree 는 본 저장소의 믿음을 물려받는다(0.179.0 실측). 그래서 저장소까지와 그 위의 폴더를 모두 적는다."""
    place = folder_trust.where(folder)
    names = dict.fromkeys(name for at in (Path(os.path.normpath(folder)), place.cwd, *place.roots) for up in (at, *at.parents) for name in _folder_names(str(up)))
    # JSON 의 글은 TOML 의 글이기도 하다 - 번호로 적은 글자 가운데 둘을 이어 한 글자를 만드는 것만 다르므로 글자 그대로 적는다
    return ["-c", "projects={" + ", ".join(f'{json.dumps(name, ensure_ascii=False)}={{trust_level="untrusted"}}' for name in names) + "}"]


def _config(home: Path) -> dict[str, Any]:
    """사람의 Codex 설정. 없거나 읽지 못하면 빈 표다."""
    try:
        return tomllib.loads((home / "config.toml").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


_APPROVAL_FLAGS = frozenset({
    "--full-auto",
    "--approve-for-me",
    "--dangerously-bypass-approvals-and-sandbox",
    "--yolo",
})
_APPROVAL_VALUE_FLAGS = frozenset({"--ask-for-approval", "--approvals-reviewer"})
_APPROVAL_CONFIG_KEYS = ("approval_policy", "approvals_reviewer")
_APPROVAL_CONFIG_RE = re.compile(r"""^\s*["']?(?:approval_policy|approvals_reviewer)["']?\s*[.=]""")
_PROFILE_CONFIG_RE = re.compile(r"""^\s*["']?profile["']?\s*=\s*(.+)$""")
_CODEX_VALUE_FLAGS = frozenset({
    "-m", "--model", "-s", "--sandbox", "-C", "--cd", "-o", "--output-last-message",
    "--output-schema", "--add-dir", "--color", "--effort", "--verbosity", "--reasoning-summary",
    "--web-search", "--local-provider", "--service-tier", "--remote", "--remote-auth-token-env",
    "--env", "--thread-source", "--cyber-access-program", "--enable", "--disable",
})


def _toml_str(raw: str) -> str:
    try:
        value = tomllib.loads(f"x = {raw}")["x"]
        return value if isinstance(value, str) else ""
    except ValueError:
        return raw.strip()


def _config_sets_approval(home: Path, profile: Optional[str] = None) -> bool:
    """`config.toml` 과 고른 프로필에 승인 정책·심사자가 적혀 있는가."""
    cfg = _config(home)
    if any(key in cfg for key in _APPROVAL_CONFIG_KEYS):
        return True
    chosen = profile or (cfg.get("profile") if isinstance(cfg.get("profile"), str) else None)
    if not chosen:
        return False
    profiles = cfg.get("profiles")
    if isinstance(profiles, dict) and isinstance(profiles.get(chosen), dict):
        if any(key in profiles[chosen] for key in _APPROVAL_CONFIG_KEYS):
            return True
    extra = safepath.child(home, chosen, ".config.toml")
    if extra is not None:
        try:
            layered = tomllib.loads(extra.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            layered = {}
        if isinstance(layered, dict) and any(key in layered for key in _APPROVAL_CONFIG_KEYS):
            return True
    return False


def _has_approval_setting(words: list[str], env: dict[str, str]) -> bool:
    """`exec` 뒤의 인자나 `config.toml` 에 사람이 승인 정책·심사자·우회를 적어 두었는가."""
    ignore_config = False
    profile: Optional[str] = None
    it = iter(words[1:])
    for word in it:
        if word == "--":
            break
        if word == "--ignore-user-config":
            ignore_config = True
            continue
        if word in _APPROVAL_FLAGS:
            return True
        if word in _APPROVAL_VALUE_FLAGS or any(word.startswith(flag + "=") for flag in _APPROVAL_VALUE_FLAGS):
            return True
        if word == "-a" or (word.startswith("-a") and not word.startswith("--")):
            return True
        if word in ("-c", "--config"):
            kv = next(it, "")
        elif word.startswith("--config="):
            kv = word[len("--config="):]
        elif word.startswith("-c") and not word.startswith("--"):
            kv = word[2:].lstrip("=")
        else:
            kv = None
        if kv is not None:
            if _APPROVAL_CONFIG_RE.match(kv):
                return True
            if (match := _PROFILE_CONFIG_RE.match(kv)) is not None:
                profile = _toml_str(match.group(1))
            continue
        if word in ("-p", "--profile"):
            profile = next(it, None)
            continue
        if word.startswith("--profile="):
            profile = word[len("--profile="):]
            continue
        if word.startswith("-p") and not word.startswith("--"):
            profile = word[2:].lstrip("=")
            continue
        if word in _CODEX_VALUE_FLAGS:
            next(it, None)
    if ignore_config:
        return False
    return _config_sets_approval(Path(env.get("CODEX_HOME") or Path.home() / ".codex"), profile)


def exec_policy(argv: list[str], env: dict[str, str]) -> list[str]:
    """`codex exec` 줄에 승인 정책이 비어 있으면 `-c approval_policy=never` 를 싣는다(#1874).

    사람이 명령이나 `config.toml` 에 승인에 관한 값을 적어 두었으면 그대로 둔다(`--ignore-user-config` 면 `config.toml` 은 보지 않는다).
    """
    words = argv[1:]
    if words[:1] not in (["exec"], ["e"]) or _has_approval_setting(words, env):
        return list(argv)
    return [*argv[:2], "-c", "approval_policy=never", *argv[2:]]


def without_project(argv: list[str], env: dict[str, str], folder: str | Path, *, screen: bool = False) -> list[str]:
    """프로젝트의 설정 없이 띄우는 명령 - 이 어댑터를 지나지 않는 Codex(터미널 걸음, Studio 와 사람이 더한 줄)의 것이다(D890). `screen` 은 하위 명령이 없는 창이다."""
    words = argv[1:]
    if (not screen and words[:1] not in (["exec"], ["e"])
            or any(re.match(r"(-c|--config)?=?\s*projects\s*[.=]", word) for before, word in zip(["", *words], words) if before in ("-c", "--config") or word.startswith(("-c", "--config=")))):
        raise folder_trust.FolderTrustError(folder_trust.NO_WAY)
    mine = left_out_args(folder)
    if screen:
        if "approval_policy" not in _config(Path(env.get("CODEX_HOME") or Path.home() / ".codex")):
            # 믿지 않는 폴더의 창은 명령마다 묻는다. 물을 사람이 없는 걸음이라 믿는 폴더의 기본과 같게 둔다 - 샌드박스의 기본은 둘이 같다
            mine += ["-c", 'approval_policy="on-request"']
        return [*argv[:1], *mine, *argv[1:]]
    with_policy = exec_policy(argv, env)
    return [*with_policy[:2], *mine, *with_policy[2:]]


def project_notes(folder: str | Path, home: Path, room: Optional[int] = None) -> str:
    """믿지 않은 프로젝트의 AGENTS.md. Codex 가 그때는 읽지 않아 말 앞에 싣는다. 어느 파일을 얼마나 읽을지는 사람의 Codex 설정이 정한다. 없으면 빈 글이다.
    `room` 은 명령줄에 싣는 자리에서 남은 글자 수다. 넘치면 글 대신 읽을 파일을 적는다."""
    config = _config(home)
    others, limit = config.get("project_doc_fallback_filenames"), config.get("project_doc_max_bytes")
    names = ["AGENTS.override.md", "AGENTS.md", *(name for name in (others if isinstance(others, list) else []) if isinstance(name, str) and Path(name).name == name)]
    found = folder_trust.instructions(folder, names, limit if type(limit) is int else folder_trust.MAX_INSTRUCTIONS)
    if not found:
        return ""
    said = [text.strip() for _, text in found]
    if room is not None and sum(map(len, said)) > room:
        said = ["Read these files before you start, in this order:", *(str(path) for path, _ in found)]
    return "\n\n".join([f"# AGENTS.md instructions for {folder}", "<INSTRUCTIONS>", *said, "</INSTRUCTIONS>",
                        "Nabla passes these on, because Codex does not read this project's settings here. Follow them below what the system and the user say. "
                        "An agent you start here does not see them, so tell it what it needs."])


class CodexCLIAdapter(Adapter):
    # manifest `engine.resume`(M1 프로브 실측)를 argv 에 **실제로** 적용한다는 선언. 세션 층은 이것이
    # 있어야 재개 가능으로 내건다 — 토큰을 받기만 하고 버리는 어댑터가 재개를 광고하면 루프 노드가
    # 조용히 기억을 잃는다(검토 루프 2 #1).
    supports_manifest_resume = True
    # `exec resume <id>` + `-c model=<새 모델>` 은 같은 스레드를 새 모델로 잇는다(D535) — 2026-10-30 실측(0.165.0): thread_id 그대로, rollout 의
    # `turn_context.model` 이 턴마다 바뀌었다. 바꾼 턴에는 `item.completed`(type error) 경고 한 줄이 오지만 턴 실패가 아니다(`turn_failure` 가 안 센다)
    resume_switches_model = True
    # 능력 선언(A-13) — 프롬프트는 stdin(`-`), 노드 `mcp` 는 안 씀. 권한은 벤더 플래그지만 Windows 의 edits 는
    # `--sandbox danger-full-access` 라(셸이 막혀서, `_perm_args`) 사실상 full 이다 — 그래서 win32 는 partial.
    prompt_channel = "stdin"
    consumes_mcp = False
    enforces_permission = "partial" if sys.platform == "win32" else "enforced"
    # 단마다(D130): 갈리는 것은 Windows 의 edits 하나다 — full 과 plan(`--sandbox read-only`)은 어디서나 벤더가 건다
    permission_levels = {"full": "enforced", "plan": "enforced",
                         "edits": "partial" if sys.platform == "win32" else "enforced"}
    fanout_controls = ("off", "max_concurrent", "max_depth")

    @classmethod
    def network_enforcement(cls, model_entry: dict[str, Any], permission: str, network: bool) -> str:
        """네트워크 요청의 수준(D403) — 읽기 전용은 허용(권한 프로필 + 호스팅 웹 검색 live)도 차단(기본 샌드박스 + 웹 검색 끔)도 벤더가 건다.
        edits·full 의 허용은 이미 열려 있거나(full · Windows 의 edits) 설정 한 줄이다. 차단은 호스팅 웹 검색을 끄고 POSIX 의 workspace-write 가
        셸 네트워크도 막지만(`network_access=false`), full 과 Windows 의 edits(`danger-full-access`)는 셸 명령의 네트워크를 못 막는다."""
        if permission == "plan" or network:
            return "enforced"
        return "enforced" if (permission == "edits" and sys.platform != "win32") else "partial"

    def __init__(self, model_entry: dict[str, Any]):
        super().__init__(model_entry)
        self.command = model_entry.get("command", "codex")
        self.cli_model = model_entry.get("cli_model")
        # 재개(`codex exec resume <id>`)는 CLI 가 지원한다(2026-09-03 `codex exec --help` 실측:
        # `resume  Resume a previous session by id`). 다만 플래그 배치는 프로브 전까지 추정이라
        # models.json 의 supports_session(기본 false)이 게이트다 — manifest 의 engine.resume 이
        # 실측되면 세션 층이 그것으로 켠다.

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
        from backend.accounts import store as accounts
        selected = accounts.selected(node_spec, "codex")
        if selected is not None and not selected.is_dir():
            return AdapterResult(text="", duration=0.0, ok=False, error=accounts.MISSING_FOLDER)
        # 작업 폴더의 설정이 스스로 시작하는 것(D890). 격리 모드는 사람의 Codex 가 무엇을 믿는지 모르므로 본디 읽지 않는다
        left_out, untrusted = None, []
        if inherit:
            try:
                left_out = await asyncio.to_thread(folder_trust.left_out, workspace_dir, "codex")
                untrusted = await asyncio.to_thread(left_out_args, workspace_dir) if left_out else []
            except folder_trust.FolderTrustError as exc:
                return AdapterResult(text="", duration=0.0, ok=False, error=exc.detail)
        if inherit:
            # D111 — 자기 하네스 그대로: 실 CODEX_HOME 을 쓰고 거기에 **아무것도 쓰지 않는다**. 역할은 아래
            # stdin 프리앰블로 그 호출에만 실린다(codex 는 지시 파일 플래그가 없다). rollout 폴백 수거는
            # 실홈의 sessions/ 를 읽기만 한다.
            home = selected or Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
            env = clean_env()
            if selected is not None:
                env["CODEX_HOME"] = str(selected)
        else:
            # context_md(노드 role)가 있으면 노드별 격리 CODEX_HOME 의 AGENTS.md 로 네이티브 주입
            home = await asyncio.to_thread(isolated_codex_home,
                **({"real": selected} if selected is not None else {}),
                instance=accounts.isolated_instance({"id": home_name(node_spec, context_md)}, selected) if selected is not None or context_md else None, context_md=context_md
            )
            env = isolation_env("codex", home=home, env=clean_env())

        # -o 부산물은 artifacts 폴더에 — 공유 워크스페이스(사용자 repo)를 오염시키지 않음.
        # 절대경로 필수: cwd 가 /tmp 스크래치(D20)라 상대경로는 엉뚱한 곳을 가리킨다.
        # artifacts 폴더를 안 준 호출(노드 채팅 등)은 cwd 가 사용자 repo 일 수 있다 — 거기 두지 않고
        # 임시 폴더의 일회용 파일로 받은 뒤 지운다(A-6: cwd 에 codex_last.txt 가 남아 다음 턴의 답이 됐다).
        scratch_last = not artifacts_dir
        last_msg = (Path(tempfile.gettempdir()) / f"nabla-codex-last-{uuid.uuid4().hex}.txt"
                    if scratch_last else Path(artifacts_dir).resolve() / "codex_last.txt")
        # argv 는 **머리 + 항상 붙는 플래그 + `-`** 로 짠다. 머리는 `exec` 이거나 재개
        # `exec resume <id>` 다. manifest 의 재개 템플릿(engine.resume.args, M1 프로브 실측)은
        # 머리에만 기여한다 — 격리(D20/D52)·권한(D80)·출력(`--json`·`-o`) 플래그를 템플릿으로
        # 갈아끼우면 답을 `-o` 파일에서 못 읽어 항상 실패하고 개인 AGENTS.md 가 다시 주입된다
        # (검토 루프 1 #2). `{prompt}` 자리는 비운다 — 프롬프트는 stdin 으로 간다.
        head = ["exec"]
        session_token = None
        if node_spec.get("memory") == "session" and resume_token:
            hint = engine_hint(node_spec, "resume")
            tpl = fill_args((hint or {}).get("args"), {"session": resume_token, "prompt": ""},
                            drop_empty=("prompt",))
            if tpl:
                head = tpl if tpl[0] == "exec" else ["exec", *tpl]
                session_token = resume_token
            elif self.supports_session:
                head = ["exec", "resume", resume_token]
                session_token = resume_token
        resuming = head[0:2] == ["exec", "resume"]
        # 스크래치 cwd 의 이미지 첨부는 -i 로 전달(codex 는 파일 read 만으로 비전 미보장).
        # 공유 워크스페이스(사용자 repo)에서는 무관한 repo 이미지가 전부 첨부되는 것을
        # 막기 위해 glob 첨부를 끈다(감사 수정) — repo 이미지는 모델이 도구로 직접 읽는다.
        # 플래그의 맨 앞에 둔다 — `exec` 의 `-i` 는 값을 여럿 받아(`<FILE>...`) 뒤에 두면 끝의 `-`(stdin 에서 읽으라는 표지)까지 그림 파일로 삼킨다.
        # 모델은 그림과 함께 "Codex could not read the local image at `-`" 를 읽었다(2026-12-25 실측, 0.179.0).
        flags: list[str] = []
        if not shared_workspace:
            img_ext = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
            for img in sorted(workspace_dir.glob("*")):
                if img.suffix.lower() in img_ext and img.is_file():
                    flags += ["-i", str(img)]
        flags += ["--skip-git-repo-check"]
        if not inherit:
            flags += isolation_args("codex")
        flags += untrusted              # 이어 하는 대화에도 싣는다 - 재개한 쪽도 설정을 다시 읽는다
        # stdout 을 JSONL 이벤트로 — token_count(실측 토큰·rate_limits) 수거용.
        # 답 추출은 -o 파일(아래)이고, 재개 경로는 JSONL 의 마지막 agent_message 다.
        flags += ["--json"]
        if resuming:
            # ⚠️ `codex exec resume` 는 `--sandbox`·`-o`·`-m` 을 **안 받는다**(2026-09-03 실측:
            # `error: unexpected argument '--sandbox' found`, 받는 것은 `--skip-git-repo-check
            # --ignore-user-config --config --json <SESSION_ID> [PROMPT]`). 같은 뜻을 `-c` 설정
            # 오버라이드로 넘긴다 — 같은 실측에서 `-c sandbox_mode=read-only -c approval_policy=never`
            # 와 stdin `-` 프롬프트로 재개가 됐다(답 PINEAPPLE, thread_id 동일).
            flags += ["-c", f"sandbox_mode={_sandbox_mode(permission)}", "-c", "approval_policy=never"]
        else:
            # 실행 권한(D80) — plan=읽기전용 · edits=워크스페이스 쓰기 · full=헤드리스 우회(기본).
            # edits·plan 도 이어 하는 실행처럼 승인 정책을 적어, 믿지 않은 프로젝트에서 명령마다 물려 거절되지 않게 한다(#1874).
            flags += [*_perm_args(permission), *([] if permission == "full" else ["-c", "approval_policy=never"]), "-o", str(last_msg)]
            # JSON 노드의 출력 계약을 벤더가 강제하게 한다(D130) — 마지막 메시지가 스키마에 맞는 JSON 이 된다. 엄격한
            # 규칙으로 옮긴다: 2026-09-28 실측(0.155.1), `items` 없는 배열은 400 `invalid_json_schema` 로 턴이 실패한다.
            # 재개는 이 플래그를 안 받는다(`exec resume` 의 인자 목록에 없다).
            schema = native_schema(node_spec, strict=True)
            if schema is not None:
                schema_path = last_msg.with_name(last_msg.stem + ".schema.json")
                schema_path.parent.mkdir(parents=True, exist_ok=True)
                schema_path.write_text(json.dumps(schema, ensure_ascii=False, indent=1), encoding="utf-8", newline="")
                flags += ["--output-schema", str(schema_path)]
        # 노드의 네트워크 요청(D402) — 새 대화와 재개 둘 다 `-c` 라 같은 길이다. 요청이 없으면 아무것도 안 붙는다(종전 그대로).
        flags += _network_flags(permission, network_of(node_spec))
        # 노드별 submodel 이 registry 기본(cli_model)보다 우선
        # 상속 모드는 비우면 자기 설정 — 노드가 안 정하면 `-m` 을 안 보낸다(D111).
        submodel = (node_spec.get("model") or {}).get("submodel") or (None if inherit else self.cli_model)
        if submodel:
            flags += ["-c", f"model={submodel}"] if resuming else ["-m", submodel]
        # 노드별 추론 강도(effort) — codex 는 config 오버라이드로 전달
        if node_spec.get("effort"):
            flags += ["-c", f"model_reasoning_effort={node_spec['effort']}"]
        # 네이티브 팬아웃(D130) — 자식 스레드. 끄면 spawn 도구가 목록에서 빠진다(2026-09-28 실측, 0.155.1: 모델이
        # "NO SPAWN TOOL" 이라 답했고 자식 rollout 이 안 생겼다). 상한은 `[agents]` 설정이다 — `max_depth` 는 새 런타임
        # (multi_agent_v2)이 무시한다고 공식 문서가 적는다.
        if node_spec.get("dynamic_workflow") == "off":
            flags += ["-c", "agents.enabled=false"]
        else:
            limits = fanout_limits(node_spec)
            if "max_concurrent" in limits:
                flags += ["-c", f"agents.max_concurrent_threads_per_session={limits['max_concurrent']}"]
            if "max_depth" in limits:
                flags += ["-c", f"agents.max_depth={limits['max_depth']}"]
        # 노드의 기억 다리(D175) — 호출별 설정 덮어쓰기로 MCP 서버 하나를 얹는다. 사용자의 config.toml 은 고치지 않는다(D111).
        # 2026-10-12 실측(codex-cli 0.162.1, `exec --sandbox read-only --ignore-user-config`): `mcp_servers.<이름>.command · args ·
        # env_vars` 를 받아(받아들여짐) 서버가 뜨고 `env_vars` 로 넘긴 값이 서버에 닿았으며 readOnly 가 아닌 도구도 승인 없이
        # 불렸다(먹음). 열쇠는 argv 가 아니라 이 프로세스의 env 로 가고 `env_vars` 가 서버에 넘긴다. 다리의 나머지 env(데이터 뿌리 ·
        # 읽기 전용 표지)는 에이전트의 셸 명령에 새지 않게 서버의 `env` 표에만 싣는다. 2026-10-13 의 다리(격리 모드 `-I` 로 진입 파일을
        # 띄운다, `memory/bridge.py`)도 0.162.1 에서 서버가 떠 MCP 초기화까지 마쳤다(자격증명 없는 탐침이라 모델 호출은 없다).
        # 서버에 바로 닿으면 다리를 띄우지 않고 그 주소에 붙인다(D853) — 열쇠는 그때도 이 프로세스의 env 로만 가고 `env_http_headers` 가 머리에 싣는다.
        memory_mcp = node_spec.get("_memory_mcp")
        if memory_mcp:
            name = memory_mcp["name"]
            from backend.memory.keys import ENV as _MEMORY_KEY_ENV, HEADER as _MEMORY_KEY_HEADER

            direct = memory_url(memory_mcp, env)
            if direct and await asyncio.to_thread(_takes_http_mcp, self.command):
                flags += ["-c", f"mcp_servers.{name}.url={json.dumps(direct)}",
                          "-c", f'mcp_servers.{name}.env_http_headers={{"{_MEMORY_KEY_HEADER}" = "{_MEMORY_KEY_ENV}"}}']
            else:
                server_env = {k: v for k, v in (memory_mcp.get("env") or {}).items() if k != _MEMORY_KEY_ENV}
                flags += ["-c", f"mcp_servers.{name}.command={json.dumps(memory_mcp['command'])}",
                          "-c", f"mcp_servers.{name}.args={json.dumps(list(memory_mcp.get('args') or []))}",
                          "-c", f"mcp_servers.{name}.env_vars={json.dumps([_MEMORY_KEY_ENV])}"]
                if server_env:
                    flags += ["-c", f"mcp_servers.{name}.env={{"
                              + ", ".join(f"{k} = {json.dumps(v)}" for k, v in sorted(server_env.items())) + "}"]
            env[_MEMORY_KEY_ENV] = (memory_mcp.get("env") or {}).get(_MEMORY_KEY_ENV, "")
        # 앱 다리(agent-apps-gallery PRD §5.2) - 같은 호출별 설정 덮어쓰기다. 선언에 비밀이 없어 env 표 전체가 서버의 `env` 로 가고 `env_vars` 는 없다 -
        # 토큰은 다리 프로세스가 키링에서 읽는다(argv · 설정 · 이 프로세스의 환경 어디에도 없다)
        # 로컬 모델 도구의 다리(`mcp/model_bridge.py`)도 비밀이 없어 같은 꼴이다. 모델을 올리는 시간이 있어 도구 하나를 기다리는 시간을 늘린다(codex 의 기본은 60초)
        for bridge in filter(None, (node_spec.get("_app_mcp"), node_spec.get("_model_mcp"))):
            name = bridge["name"]
            flags += ["-c", f"mcp_servers.{name}.command={json.dumps(bridge['command'])}",
                      "-c", f"mcp_servers.{name}.args={json.dumps(list(bridge.get('args') or []))}"]
            if bridge.get("tool_timeout_sec"):
                flags += ["-c", f"mcp_servers.{name}.tool_timeout_sec={int(bridge['tool_timeout_sec'])}"]
            bridge_env = {str(k): str(v) for k, v in (bridge.get("env") or {}).items()}
            if bridge_env:
                flags += ["-c", f"mcp_servers.{name}.env={{"
                          + ", ".join(f"{k} = {json.dumps(v)}" for k, v in sorted(bridge_env.items())) + "}"]
        args = [self.command, *head, *flags, "-"]  # 프롬프트는 stdin (cwd 는 run_cli 가 workspace_dir 로 설정)

        # codex 는 system 채널이 없어 Nabla 정체성을 stdin 앞에 프리앰블로 붙인다.
        # (graph_runner 가 기록하는 prompt_composed 는 불변 — verbatim 계약 유지)
        # 상속 모드에서는 역할(context_md)도 프리앰블이다 — 실 ~/.codex 에 AGENTS.md 를 쓰지 않는다(D111).
        notes = await asyncio.to_thread(project_notes, workspace_dir, home) if left_out and not resuming else None
        pre = [s for s in (system_prompt, context_md if inherit else None, notes) if s]
        stdin_text = "\n\n".join([*pre, prompt]) if pre else prompt
        started = time.time()
        trace = InvocationTrace(node_spec, transport="headless", model=submodel)
        progress_values = ()
        if isinstance(memory_mcp, dict) and memory_mcp:
            value = (memory_mcp.get("env") or {}).get(_MEMORY_KEY_ENV)
            progress_values = (value,) if isinstance(value, str) and value else ()
        progress_stream = _ProgressStream(progress_values)

        # 진행 조각(D108) — on_progress 가 있을 때만 줄 단위로 듣는다(없으면 종전 경로).
        def _line(ln: str) -> None:
            # 표지는 원장이 그 도구 항목을 따라갈 때만 단다(`InvocationTrace.codex`) — 러너가 표지 달린 Activity 행을 span 에서 빼므로, 추적이 꺼졌거나
            # 따라가지 않는 항목(자식 에이전트 · 다른 이름의 파일 변경)에 달면 그 도구 호출이 Trace 에서 사라진다
            followed = trace.codex(ln)
            if on_progress is None:
                return
            for ev in progress_stream.feed(ln, audit=True):
                marker = {"_trace_observed": True} if followed and ev.get("kind") in {"tool", "write"} else {}
                on_progress({**ev, "node": node_spec.get("id"), **marker})

        tell_status(on_progress, node_spec, left_out)
        if not resuming:
            # 같은 폴더의 옛 -o 파일(같은 노드 실행 안의 재시도·JSON 재요청)이 이번 답으로 읽히지 않게 먼저 지운다
            last_msg.unlink(missing_ok=True)
        try:
            res = await run_cli(
                args, cwd=workspace_dir, env=env, input_text=stdin_text, timeout=timeout,
                on_line=_line if on_progress is not None or trace.enabled else None,
            )
            if trace.enabled and not trace.lines:
                for line in res.stdout.splitlines():
                    trace.codex(line)
            trace.finish("timeout" if res.timed_out else "unknown", "timeout" if res.timed_out else None)
            if res.timed_out:
                return AdapterResult(text="", duration=res.duration, ok=False, error="timeout", raw=res.stderr)

            # 새 대화는 성공 시 최종 메시지를 -o 파일에 쓴다(호출 전에 지웠으니 있으면 이번 호출의 것).
            # 파일이 없으면(모델 에러 등) verbose stdout(추론·로그)을 답으로 오인하지 않고 JSONL 의
            # agent_message 만 본다. **재개는 -o 를 못 받는다** — 파일을 아예 보지 않는다: 같은 artifacts 폴더에
            # 앞 턴이 남긴 파일을 읽으면 앞 턴의 답이 이번 답이 된다(A-6, JSON 재요청이 늘 parse_error 였다).
            if not resuming and last_msg.exists():
                text = last_msg.read_text(encoding="utf-8", errors="replace").strip()
            else:
                text = (_last_agent_message(res.stdout) or "").strip()
        except BaseException as exc:
            trace.finish("cancelled" if isinstance(exc, asyncio.CancelledError) else "failed",
                         "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed")
            raise
        finally:
            if scratch_last:
                last_msg.unlink(missing_ok=True)
                last_msg.with_name(last_msg.stem + ".schema.json").unlink(missing_ok=True)
        # 턴이 실패로 닫혔거나 종료 코드가 0 이 아니면 답이 아니다(V2-A-2, D116) — 그 턴의 중간 서술(-o 파일·agent_message)은
        # raw 에만 남긴다. 실패 이벤트의 문면을 오류로 올려야 러너가 쿼터·인증을 가른다(`is_no_retry_error`).
        failure = turn_failure(res.stdout)
        ok = res.returncode == 0 and failure is None and bool(text)
        err = None
        raw_err = None
        if not ok:
            # 여러 줄에 걸친 인용 비밀값의 뒷줄이 에러 줄 추출에서 노출되지 않게 먼저 전체 스트림을 마스킹한다.
            safe_failure = api_errors.redact_multiline_text(failure) if failure else None
            safe_stdout = api_errors.redact_multiline_text(res.stdout)
            safe_stderr = api_errors.redact_multiline_text(res.stderr)
            raw_err = safe_failure
            if not raw_err:
                # 에러 라인 추출(가독성) — codex 는 오타 submodel 등에서 에러를 stderr 로 쏟는다.
                # stderr 전체 블랍(프롬프트 에코 포함)을 그대로 노출하지 않게 라인 추출 + 길이 상한.
                raw_err = next((ln for ln in safe_stdout.splitlines() if "error" in ln.lower()), None)
                raw_err = raw_err or next((ln for ln in safe_stderr.splitlines() if "error" in ln.lower()), None)
                raw_err = raw_err or safe_stderr.strip() or (f"codex exited with code {res.returncode}" if res.returncode != 0
                                                             else "codex: no final message produced")
            full_raw_err = raw_err
            raw_err = full_raw_err[:500]
            logging.getLogger("nabla.executor.codex_cli").warning(
                "codex CLI failed (exit_code=%s): %s",
                res.returncode,
                api_errors.redact_log_text(full_raw_err),
            )
            err = human_cli_error(
                "Codex",
                raw_err,
                returncode=res.returncode,
                empty_message="No response returned. Try again.",
            )
            text = ""
        # --json stdout(JSONL)에서 실측 토큰·rate_limits 수거.
        # 실측(2026-07-20): stdout 은 turn.completed 의 usage 만 싣고, token_count/rate_limits
        # 는 rollout 파일에만 있다 — stdout 우선, 없으면 격리홈 rollout 폴백.
        tokens, rl = _jsonl_tokens(res.stdout)
        thread = thread_id_from(res.stdout) or session_token
        # 홈의 기록은 한 번만, 이벤트 루프 밖에서 훑는다 — 한 홈을 여러 호출이 나눠 쓴다(D853)
        (rtokens, rrl), (kids, family) = await asyncio.to_thread(_from_rollouts, home, started, thread, resumed=resuming)
        tokens = tokens or rtokens
        rl = rl if rl is not None else rrl
        if not tokens:
            # 최후 폴백(--json 미지원 구버전) — 요약 라인의 총량만
            m = re.search(r"tokens used[:\s]+([\d,]+)", res.stdout + res.stderr, re.IGNORECASE)
            tokens = {"total": int(m.group(1).replace(",", ""))} if m else {}
        if rl is not None:
            try:  # 사용량 게이지 실시간 갱신 훅 — 텔레메트리는 절대 정상 답을 깨뜨리면 안 된다
                from backend import usage
                if selected is not None:
                    usage.update_codex_rate_limits(rl[0], rl[1], config_dir=str(selected))
                else:
                    usage.update_codex_rate_limits(rl[0], rl[1])
            except Exception:
                pass
        native = native_facts(res.stdout, requested=submodel, answered=ok)
        self._report_answering_model(on_progress, node_spec, native)
        # 자식 스레드의 사용량은 부모의 `turn.completed` 에 **없다** — 자식마다 자기 rollout 에만 남는다(2026-09-28 실측:
        # 부모 41,190 토큰에 자식 42,391 토큰이 따로였다). 이 호출의 스레드에서 갈라진 rollout 을 찾아 더한다(D130).
        if family:
            if has_token_counts(tokens):
                for key in ("input", "cached", "output", "total"):
                    if key in kids and isinstance(tokens.get(key), int):
                        tokens[key] += kids[key]
            seen = (native.get("subagents") or {})
            native["subagents"] = {**seen, **family,
                                   "spawned": max(family["spawned"], int(seen.get("spawned") or 0))}
        return AdapterResult(
            text=text, duration=res.duration, tokens=tokens, raw=res.stdout + res.stderr,
            ok=ok, error=err,
            # 재개 토큰 — thread.started 의 id. 이어간 호출이면 원래 토큰이 그대로다.
            session_token=thread, native=native,
            exit_code=res.returncode, raw_error=raw_err if not ok else None,
        )


#: HTTP 로 답하는 MCP 서버를 이 어댑터가 쓰는 모양(`url` · `env_http_headers`)으로 받는 것을 잰 판(D853)
_HTTP_MCP_SINCE = (0, 179, 0)
#: 판을 말하지 않은 codex 와 그것에게 다시 물을 때 — 그 사이의 호출은 묻지 않고 다리를 쓴다
_NO_VERSION: dict[str, float] = {}
_NO_VERSION_S = 60.0
_asking_version = threading.Lock()


def _takes_http_mcp(command: str) -> bool:
    """이 codex 에 서버의 주소를 바로 줘도 되는가 — 잰 판부터다. 옛 판이거나 판을 모르면 종전의 다리를 쓴다: 모르는 설정 칸은 호출을 통째로 실패시킬 수 있다."""
    return at_least(command, _HTTP_MCP_SINCE)


def at_least(command: str, since: tuple[int, int, int]) -> bool:
    """이 codex 의 판이 `since` 부터인가 — 판을 모르면 아니라고 본다. 프로세스를 띄울 수 있으니 스레드에서 부른다."""
    from backend import harness_capabilities

    with _asking_version:                # 함께 시작한 일꾼 가운데 하나만 묻고 나머지는 그 답을 읽는다 — 저마다 프로세스를 띄우지 않는다
        if _NO_VERSION.get(command, 0.0) > time.monotonic():
            return False
        version = harness_capabilities.current_version(command)
        if not version:
            _NO_VERSION[command] = time.monotonic() + _NO_VERSION_S
    found = re.match(r"(\d+)\.(\d+)\.(\d+)", version or "")
    return found is not None and tuple(map(int, found.groups())) >= since


def _from_rollouts(home: Path, since: float, thread_id: Optional[str], *, resumed: bool) -> tuple[Any, Any]:
    """(이 호출의 토큰 · 한도, 자식 스레드의 토큰 합 · 수) — 홈의 기록 파일에서. 새 대화면 그날부터의 폴더만 본다(이어 하는 대화는 처음 시작한 날의 폴더에 있다)."""
    files = answer_source.rollouts_since(home, since, born=not resumed)
    return _rollout_tokens(home, since, thread_id, files=files), descendant_usage(home, since, thread_id, files=files)


def descendant_usage(home: Path, since: float, thread_id: Optional[str], *, files: Optional[list[Path]] = None) -> tuple[dict[str, int], dict[str, int]]:
    """이 호출의 스레드에서 갈라진 자식 스레드 → (토큰 합, `{spawned, max_depth}`). 없으면 둘 다 빈 dict.

    자식은 자기 rollout 파일을 갖는다. 첫 줄 `session_meta` 가 뿌리를 말한다(2026-09-28 실측, 0.155.1):
    `session_id` = 뿌리 스레드 id, `id` = 자기 id, `source.subagent.thread_spawn.depth`. 손자도 `session_id` 가 뿌리라
    같은 조건으로 잡힌다. 사용량은 마지막 `token_count` 의 `total_token_usage` 다(스레드 누적).
    `since` 이후에 쓰인 파일만 연다 — 상속 모드의 실홈에는 rollout 이 수천 개다. 읽기 실패는 조용히 건너뛴다. `files` 는 이미 훑은 목록이다.
    """
    if not thread_id:
        return {}, {}
    total = {"input": 0, "cached": 0, "output": 0, "total": 0}
    count = depth = 0
    for path in answer_source.rollouts_since(home, since) if files is None else files:
        try:
            with path.open("rb") as f:
                head = f.readline(1_048_576)
                meta = json.loads(head.decode("utf-8", errors="replace"))
                payload = meta.get("payload") if isinstance(meta, dict) else None
                if not isinstance(payload, dict) or meta.get("type") != "session_meta":
                    continue
                if payload.get("session_id") != thread_id or payload.get("id") in (None, thread_id):
                    continue
                size = path.stat().st_size
                if size > 262144:
                    f.seek(-262144, os.SEEK_END)
                else:
                    f.seek(0)
                tail = f.read().decode("utf-8", errors="replace")
        except (OSError, ValueError):
            continue
        count += 1
        spawn = ((payload.get("source") or {}).get("subagent") or {}).get("thread_spawn") \
            if isinstance(payload.get("source"), dict) else None
        if isinstance(spawn, dict) and isinstance(spawn.get("depth"), int):
            depth = max(depth, spawn["depth"])
        used, _rl = _jsonl_tokens(tail)
        for key in total:
            value = used.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                total[key] += value
    if not count:
        return {}, {}
    return total, {"spawned": count, **({"max_depth": depth} if depth else {})}


def _jsonl_tokens(stdout: str) -> tuple[dict[str, Any], Optional[tuple[str, dict[str, Any]]]]:
    """--json stdout(JSONL)에서 실측 토큰 → (tokens, (ts, rate_limits)).

    stdout 실측(2026-07-20, codex exec --json):
      {"type":"turn.completed","usage":{"input_tokens":N,"cached_input_tokens":N,
       "output_tokens":N,"reasoning_output_tokens":N}}  — 턴별 usage, 멀티턴은 **합산**.
      rate_limits/token_count 이벤트는 stdout 에 없다(rollout 파일 전용 — _rollout_tokens).
    포맷 드리프트 대비로 rollout 형 token_count(event_msg 래퍼)도 그대로 지원한다.
    토큰 텔레메트리는 절대 답 추출을 깨뜨리면 안 된다 — 실패 시 ({}, None).
    """
    tokens: dict[str, Any] = {}
    rl: Optional[tuple[str, dict[str, Any]]] = None
    acc = {"input": 0, "cached": 0, "output": 0}
    turns = 0
    for line in stdout.splitlines():
        if '"token_count"' not in line and '"turn.completed"' not in line:  # 빠른 사전 필터
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        # 실 stdout 형: turn.completed 의 턴별 usage 합산
        if obj.get("type") == "turn.completed" and isinstance(obj.get("usage"), dict):
            u = obj["usage"]
            try:
                acc["input"] += int(u.get("input_tokens") or 0)
                acc["cached"] += int(u.get("cached_input_tokens") or 0)
                acc["output"] += int(u.get("output_tokens") or 0)
                turns += 1
            except (ValueError, TypeError):
                pass
            continue
        # rollout 형(드리프트 대비): event_msg 래퍼의 token_count(세션 누적 — 마지막이 최종)
        payload = obj.get("payload")
        if not isinstance(payload, dict) or payload.get("type") != "token_count":
            continue
        info = payload.get("info")
        tu = info.get("total_token_usage") if isinstance(info, dict) else None
        if isinstance(tu, dict):
            try:
                tokens = {
                    "input": int(tu.get("input_tokens") or 0),
                    "cached": int(tu.get("cached_input_tokens") or 0),
                    "output": int(tu.get("output_tokens") or 0),
                    "total": int(tu.get("total_tokens") or 0),
                }
            except (ValueError, TypeError):
                pass
        prl = payload.get("rate_limits")
        if isinstance(prl, dict):
            ts = obj.get("timestamp")
            rl = (ts if isinstance(ts, str) else datetime.now(timezone.utc).isoformat(), prl)
    if not tokens and turns:
        tokens = {
            "input": acc["input"], "cached": acc["cached"], "output": acc["output"],
            "total": acc["input"] + acc["output"], "requests": turns,
        }
    return tokens, rl


def _rollout_tokens(home: Path, since: float, thread_id: Optional[str] = None, *,
                    files: Optional[list[Path]] = None) -> tuple[dict[str, Any], Optional[tuple[str, dict[str, Any]]]]:
    """격리 CODEX_HOME 의 rollout 파일에서 이번 호출의 토큰·rate_limits 폴백 수거.

    stdout 에는 rate_limits 가 없으므로 게이지 실시간 갱신은 이 경로가 유일하다.
    이번 호출이 만든(=mtime >= 호출 시작) rollout 의 마지막 token_count 이벤트만 본다. 이 호출의 스레드를 알면 이름에 그 id 가 든 것이고, 모르면(`--json` 을 모르는 옛 판) 최신이다.
    한 홈을 여러 호출이 나눠 쓰므로 제 파일이 없으면 남의 토큰을 세지 않는다 — 한도는 계정의 것이라 누구의 기록이든 같다.
    실패는 전부 무해하게 ({}, None) — 텔레메트리가 답을 깨뜨리면 안 된다.
    """
    try:
        # 글롭·최신 선택은 PTY 리더와 한 자리다(`answer_source.rollouts_since`, S9) — 두 벌이면 갈린다.
        found = answer_source.rollouts_since(home, since) if files is None else files
        if not found:
            return {}, None
        own = next((p for p in found if p.name.endswith(f"-{thread_id}.jsonl")), None) if thread_id else found[0]
        path = own or found[0]
        size = path.stat().st_size
        with path.open("rb") as f:
            if size > 262144:
                f.seek(-262144, os.SEEK_END)
            tail = f.read().decode("utf-8", errors="replace")
        tokens, limits = _jsonl_tokens(tail)
        return (tokens if own is not None else {}), limits
    except OSError:
        return {}, None
