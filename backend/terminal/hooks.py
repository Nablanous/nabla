"""턴 훅 — **호출 주입만** 한다 (S9, D111). 사용자 settings 파일에는 아무것도 쓰지 않는다.

## 왜 파일이 아니라 argv 인가

수신 끝(`POST /api/terminals/{sid}/turn` → `TerminalSession.set_turn`)은 S3 부터 있었고 없던 것은 **보내는 쪽**이다.
분야 01 은 "격리 홈의 사용자 설정에 훅을 쓴다" 를 남겨 뒀지만, S8 뒤 데스크탑 노드는 실홈에서 돈다 — 거기 쓰는 것은
마스터 플랜 Anti-Mission (4) 다. 대신 두 벤더가 **호출 한 번짜리** 설정을 받는다:

- claude: `--settings`의 UserPromptSubmit·PostToolUse·Stop에 exec form 훅을 넣는다.
- codex: 기본은 `-c notify=...`의 턴 종료 신호만 넣는다.
  `NABLA_CODEX_FEEDBACK_HOOKS=1`로 명시한 경우에만 prompt·tool 훅을 추가한다. 새 터미널마다 신뢰 검토 화면이 뜰 수 있다.
  파일은 바꾸지 않으며 Codex의 훅 신뢰 검토도 우회하지 않는다. Stop 이음이 없는 Codex 피드백은 PTY로 보낸다.

이 모듈이 훅을 설정하지 않는 벤더는 `idle.wait_idle`의 유휴 감지 그대로다.

## 훅 명령은 이 파일 자신이다

`<python> -I <hooks.py> <api_base> <sid> <event>`의 스크립트 갈래는 stdlib만 쓴다.
네이티브 훅은 ASCII JSON을 stdout으로 반환하고 flush 뒤에만 전달을 ACK한다. 구판 notify의 추가 argv는 무시한다.
본문을 셸 인자로 보간하지 않는다. 호출 인증은 해당 터미널의 자식 환경에만 있는 훅 키다.

## 폴더 신뢰도 같은 원리다 (S9 design §9.5)

codex 는 `-c 'projects={"<cwd>"={trust_level="trusted"}}'` 인라인 표로 그 cwd 를 **그 호출에만** 신뢰한다(측정 2026-09-07:
점 키 `projects."…".trust_level` 은 안 먹고 인라인 표는 먹는다). 그러면 그 폴더의 설정에 적힌 서버도 시작되므로, 부르는 쪽은 프로젝트가 아무것도
시작하지 않거나 사람이 믿은 때만 `cwd` 를 준다(D890). claude 는 argv 로 줄 길이 없어 스크래치 뿌리를 한 번
신뢰하는 것이 전제다 — 그것은 사용자의 온보딩 행동이고 이 모듈은 관여하지 않는다.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any, Optional

HOOK_SCRIPT = Path(__file__).resolve()
STATES = ("start", "stop")
FEEDBACK_EVENTS = ("UserPromptSubmit", "PostToolUse", "Stop")

_HOOKED = {"claude", "codex"}


def _family(row: dict[str, Any]) -> Optional[str]:
    """카탈로그 행 → 벤더 가족(`launch[0]` 의 명령 이름). 판정은 `answer_source.family_of_command` 한 자리다 —
    지연 임포트인 이유는 스크립트 갈래(`main`)가 stdlib 만 써야 해서이고, `main` 은 이 함수를 안 부른다."""
    from backend.answer_source import family_of_command

    launch = row.get("launch") or []
    return family_of_command(str(launch[0] if launch else row.get("detect") or row.get("id") or ""))


def _windows_command(argv: list[str]) -> str:
    """Codex의 Windows 훅 셸은 가변이다. 고정 ASCII 런처가 리터럴 인자만 가진 PowerShell을 실행한다."""
    script = "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in argv)
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return "powershell.exe -NoProfile -NonInteractive -EncodedCommand " + encoded


def hook_command(api_base: str, terminal_id: str, state: str, *, python: str = sys.executable) -> list[str]:
    """훅이 실행할 argv — 이 파일 자신을 파이썬으로 부른다."""
    if state not in (*STATES, *FEEDBACK_EVENTS):
        raise ValueError("unsupported hook state")
    return [python, "-I", str(HOOK_SCRIPT), api_base.rstrip("/"), terminal_id, state]


def turn_args(row: dict[str, Any], terminal_id: str, *, api_base: Optional[str],
              python: str = sys.executable) -> list[str]:
    """벤더별 턴 훅 argv. `api_base` 가 없으면(`nabla run` CLI 는 서버가 아니다) 빈 목록 — 유휴 감지로 간다."""
    if not api_base:
        return []
    fam = _family(row)
    if fam == "claude":
        # exec form은 셸을 거치지 않는다. 피드백 본문은 이 argv에도 설정에도 들어가지 않는다.
        settings = {"hooks": {event: [{"hooks": [{"type": "command", "command": python,
                     "args": hook_command(api_base, terminal_id, event, python=python)[1:], "timeout": 12}]}]
                     for event in FEEDBACK_EVENTS}}
        return ["--settings", json.dumps(settings)]
    if fam == "codex":
        # TOML 배열 리터럴 — JSON 배열 문자열은 TOML 기본 문자열과 호환(백슬래시는 json.dumps 가 이스케이프).
        # codex 는 턴 완료 이벤트뿐이라 `start` 는 없다.
        args = ["-c", "notify=" + json.dumps(hook_command(api_base, terminal_id, "stop", python=python))]
        # 세션별 정의는 Codex의 대화형 신뢰 검토에서 멈춘다. 기본 실행에는 이 설정을 싣지 않는다.
        if os.environ.get("NABLA_CODEX_FEEDBACK_HOOKS") != "1":
            return args
        # Stop은 새 사용자 프롬프트를 만든다. 저장소 리더의 턴 이음을 실측하기 전에는 설정하지 않는다.
        for event in ("UserPromptSubmit", "PostToolUse"):
            argv = hook_command(api_base, terminal_id, event, python=python)
            handler = {"type": "command", "command": shlex.join(argv),
                       "commandWindows": _windows_command(argv), "timeout": 12}
            args += ["-c", f"hooks.{event}=" + _toml_value([{"hooks": [handler]}])]
        # 신뢰 검토는 사람이 한다. 검토 화면에는 러너·노드 대화가 타이핑하지 않는다.
        return args
    return []


def _toml_basic(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _toml_value(value: Any) -> str:
    """세션 한정 훅 설정의 작은 TOML 값. 셸이 아닌 CLI의 설정 파서에 전달된다."""
    if isinstance(value, dict):
        return "{" + ",".join(f"{key}={_toml_value(item)}" for key, item in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, int):
        return str(value)
    # JSON의 surrogate pair는 TOML에 유효하지 않다. 문자열 문자는 보존하고 설정 argv로 전달한다.
    return json.dumps(str(value), ensure_ascii=False)


def trust_args(row: dict[str, Any], cwd: Optional[Path]) -> list[str]:
    """codex 의 폴더 신뢰를 **argv 로만** — `-c projects={"<cwd>"={trust_level="trusted"}}`. 그 외 벤더는 빈 목록."""
    if cwd is None or _family(row) != "codex":
        return []
    return ["-c", "projects={" + _toml_basic(str(cwd)) + '={trust_level="trusted"}}']


#: 벤더 가족 → 터미널 launch 에 모델 · 강도를 싣는 틀. **실측으로만** 채운다(D130 — 받아들여짐과 먹음을 따로 잰다).
#: 가족 키는 `answer_source.family_of_command` 의 낱말이고, 값은 다이얼 이름 → 틀이다:
#:   "model":  argv 꼬리, `{model}` 자리표시자            예 ["--model", "{model}"]
#:   "effort": {"args": argv 꼬리(`{effort}`), "env": env 이름, "settings_env": claude `--settings` 의 env 이름} 중 실측한 것
#: 줄마다 잰 CLI 판과 날짜를 주석으로 적는다. 여기에 없는 가족의 터미널 노드는 카탈로그 기본을 받지 않는다
#: (`default_model.fill` — 실리지 않을 이름을 화면과 기록이 주장하지 않게).
PTY_DIALS: dict[str, dict[str, Any]] = {
    # claude 2.1.287 · 2026-10-02(ux02-default-model 실측, 프롬프트 없이 띄우고 화면만 읽음) — `--model claude-haiku-4-5` 로 띄우면 머리
    # 상자가 `Haiku 4.5 · Claude Max` 를 말한다(먹음). 없는 이름도 받아들이고 그대로 보인다(이름 검사는 첫 메시지 때). 강도는 올리지
    # 않는다 — `--effort low` + `--settings` env 로 띄운 Haiku 의 머리 상자가 강도를 말하지 않아 먹음을 확인하지 못했다.
    "claude": {"model": ["--model", "{model}"]},
    # codex 0.159.3 — 받아들여짐만 확인(상태줄이 넘긴 이름 · 강도를 그대로 보인다). 유효한 이름으로 띄운 둘째 실행은 업데이트 창
    # (`Update available · 0.159.3 → 0.160.0`)에 막혀 답하지 않고 닫았다 — 미측정이라 올리지 않는다.
    # kimi 2.1.1 — Nabla 스크래치 폴더에서 신뢰 대화상자(`Trust this folder?`)가 떠 답하지 않고 닫았다 — 미측정.
}


def pty_dials(row: Optional[dict[str, Any]]) -> tuple[str, ...]:
    """그 행의 가족이 launch 에 싣는 다이얼(`model` · `effort` 순서). 행이 없거나 표에 없으면 빈 튜플."""
    if not row:
        return ()
    spec = PTY_DIALS.get(_family(row) or "") or {}
    return tuple(d for d in ("model", "effort") if spec.get(d))


def _fill(template: Any, values: dict[str, str]) -> list[str]:
    out: list[str] = []
    for part in template if isinstance(template, list) else []:
        text = str(part)
        for key, val in values.items():
            text = text.replace("{" + key + "}", val)
        out.append(text)
    return out


def launch_dials(row: dict[str, Any], *, model: Optional[str] = None,
                 effort: Optional[str] = None,
                 model_command: Optional[str] = None) -> tuple[list[str], dict[str, str], dict[str, str]]:
    """노드의 모델 · 강도 → (argv 꼬리, launch env, claude `--settings` 의 env). 표에 오른 다이얼만, 값이 있는 것만.

    모델은 노드의 모델 엔트리가 **이 행 자신의 것**일 때만 싣는다 — `model_command`(그 엔트리의 `command`)가 행과 같은 가족이어야
    한다. TUI 는 다른 벤더의 모델 이름을 launch 에 받지 않는다(ux02 덧붙임 7 — 러너가 행을 잘못 고른 길이 남아도 `claude --model
    gpt-…` 꼴로 뜨지 않게 하는 방어선이다). 엔트리를 모르면 싣지 않는다.

    `--settings` 를 두 번 주지 않는다 — 셋째 값은 `turn_args` 가 만드는 같은 JSON 에 합친다(`launch_extra`)."""
    from backend.answer_source import family_of_command

    fam = _family(row)
    spec = PTY_DIALS.get(fam or "") or {}
    tail: list[str] = []
    env: dict[str, str] = {}
    settings_env: dict[str, str] = {}
    if model and spec.get("model") and fam and family_of_command(model_command) == fam:
        tail += _fill(spec["model"], {"model": str(model)})
    eff = spec.get("effort") if isinstance(spec.get("effort"), dict) else {}
    if effort and eff:
        tail += _fill(eff.get("args"), {"effort": str(effort)})
        if eff.get("env"):
            env[str(eff["env"])] = str(effort)
        if eff.get("settings_env"):
            settings_env[str(eff["settings_env"])] = str(effort)
    return tail, env, settings_env


def profile_head(manifest: Optional[dict[str, Any]]) -> list[str]:
    """hermes manifest 가 실측한 `--profile <p>` — `launch[0]` 바로 뒤에 들어갈 전역 옵션. 실측이 없으면 옵션 자체를 뺀다.
    추출은 `answer_source.profile_prefix` 한 자리다(리더의 명령 템플릿과 같은 값이어야 한다)."""
    from backend.answer_source import profile_prefix

    return profile_prefix(manifest)


def launch_env(row: dict[str, Any], *, effort: Optional[str] = None) -> dict[str, str]:
    """env 로 싣는 다이얼(표의 `effort.env` — 예 kimi 의 강도 env). `PtySession` 이 launch env 에 합친다."""
    return launch_dials(row, effort=effort)[1]


def _with_settings_env(tail: list[str], settings_env: dict[str, str]) -> list[str]:
    """claude `--settings` JSON 에 `env` 를 합친다 — 훅이 이미 `--settings` 를 들고 있으면 그 JSON 에, 없으면 새로 하나."""
    if not settings_env:
        return tail
    out = list(tail)
    if "--settings" in out:
        i = out.index("--settings") + 1
        doc = json.loads(out[i])
        doc["env"] = {**(doc.get("env") or {}), **settings_env}
        out[i] = json.dumps(doc)
        return out
    return out + ["--settings", json.dumps({"env": settings_env})]


def launch_extra(row: dict[str, Any], manifest: Optional[dict[str, Any]], terminal_id: str, *,
                 api_base: Optional[str], cwd: Optional[Path] = None,
                 session_uuid: Optional[str] = None,
                 model: Optional[str] = None, effort: Optional[str] = None,
                 model_command: Optional[str] = None,
                 python: str = sys.executable) -> tuple[list[str], list[str]]:
    """TUI launch 에 얹을 argv 둘 — `(head, tail)`.

    `head` 는 `launch[0]` 바로 뒤(hermes `--profile` 처럼 subcommand 앞이어야 하는 전역 옵션), `tail` 은 `yolo` 뒤·구분자
    앞(훅 · claude `--session-id` · codex 신뢰 · `PTY_DIALS` 에 오른 모델 · 강도). `inject.launch_argv(extra_head=, extra=)` 가
    그 자리에 끼운다. 표가 비면 모델 · 강도는 아무것도 더하지 않는다(실측 전의 바이트 그대로).
    """
    fam = _family(row)
    dial_tail, _env, settings_env = launch_dials(row, model=model, effort=effort, model_command=model_command)
    tail = _with_settings_env(turn_args(row, terminal_id, api_base=api_base, python=python), settings_env)
    tail += dial_tail
    if fam == "claude" and session_uuid:
        tail += ["--session-id", session_uuid]
    if fam == "codex":
        tail += trust_args(row, cwd)
    head = profile_head(manifest) if fam == "hermes" else []
    return head, tail


# ── 스크립트 갈래 — stdlib 만 ──────────────────────────────────────────
def _post(base: str, sid: str, body: dict[str, Any]) -> dict[str, Any]:
    """프록시·리다이렉트 없이 리터럴 루프백으로만 훅 키를 보낸다."""
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *_args, **_kwargs):
            return None

    req = urllib.request.Request(f"{base}/api/terminals/{sid}/turn",
                                 data=json.dumps(body, ensure_ascii=True).encode("ascii"), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "X-Nabla-Hook-Key": os.environ.get("NABLA_TERMINAL_HOOK_KEY", "")})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(req, timeout=4) as resp:  # noqa: S310 — main이 리터럴 루프백을 검증한다
        result = json.loads(resp.read(1_048_576))
        return result if isinstance(result, dict) else {}


def main(argv: list[str]) -> int:
    """`python -I hooks.py <api_base> <sid> <event> [무시]` → 턴 신호·피드백 반환·stdout 뒤 ACK.

    실패해도 0 이다 — 훅의 실패가 에이전트의 턴을 방해하면 안 된다(옛 서버가 세션을 모르면 404, 그러면 유휴 감지가 받는다).
    """
    import urllib.error
    from urllib.parse import urlsplit

    if len(argv) < 3 or argv[2] not in (*STATES, *FEEDBACK_EVENTS):
        return 0
    base, sid, state = argv[0].rstrip("/"), argv[1], argv[2]
    try:
        target = urlsplit(base)
        if (target.scheme not in {"http", "https"} or target.hostname not in {"127.0.0.1", "::1"}
                or target.username or target.password or target.path or target.query or target.fragment
                or not re.fullmatch(r"[a-zA-Z0-9_-]+", sid)):
            return 0
    except ValueError:
        return 0
    delivery_id = None
    emitted = False
    try:
        if state in STATES:
            _post(base, sid, {"state": state})
            return 0
        # 하위 에이전트의 도구 훅은 부모 터미널의 피드백을 가로채지 않는다. 입력은 파싱만 하고 저장하지 않는다.
        try:
            # -I에서는 PYTHONUTF8도 무시된다. Windows 코드 페이지와 무관하게 파이프의 UTF-8을 직접 해석한다.
            raw = sys.stdin.buffer.read(1_048_577)
            payload = json.loads(raw.decode("utf-8")) if len(raw) <= 1_048_576 else None
        except (OSError, ValueError, RecursionError):
            # 해독·파싱 실패를 빈 부모 입력으로 취급하면 하위 에이전트가 부모 피드백을 가져갈 수 있다.
            payload = None
        if not isinstance(payload, dict) or payload.get("agent_id"):
            print("{}", flush=True)
            return 0
        reply = _post(base, sid, {"hook_event": state})
        response = reply.get("hook_response")
        delivery_id = reply.get("delivery_id")
        if not isinstance(response, dict):
            return 0
        # Windows 파이프의 기본 인코딩에 의존하지 않는 ASCII JSON. flush 성공 전에는 ACK하지 않는다.
        sys.stdout.write(json.dumps(response, ensure_ascii=True) + "\n")
        sys.stdout.flush()
        emitted = True
        if delivery_id:
            # ACK는 멱등이므로 응답이 유실되면 같은 ID로 한 번만 재시도한다.
            try:
                _post(base, sid, {"feedback_ack": delivery_id})
            except (urllib.error.URLError, OSError, ValueError):
                _post(base, sid, {"feedback_ack": delivery_id})
    except (urllib.error.URLError, OSError, ValueError):
        # 출력 실패는 다음 훅에 돌려준다. 출력 완료·ACK 불명은 claim 기한이 지난 뒤 재시도된다.
        if delivery_id and not emitted:
            try:
                _post(base, sid, {"feedback_release": delivery_id})
            except (urllib.error.URLError, OSError, ValueError):
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
