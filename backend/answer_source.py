"""세션 저장소 리더 — PTY 노드의 답을 화면이 아니라 **에이전트 자기 세션 저장소**에서 읽는다 (S9, D111).

## 왜 여기인가

D107 이 PTY 를 들일 때 "화면은 근사" 라고 적은 것은 그때 답을 읽을 다른 자리가 없어서였다. S8 이 상속 모드를
열어 데스크탑 노드가 **실홈**에서 돌게 됐으므로 그 턴은 그 에이전트의 자기 세션 저장소에 정확한 텍스트로 남는다.
이 모듈이 그것을 읽고, 못 읽으면 `None` 을 내 `PtySession` 이 스크랩으로 떨어진다.

소비자가 여럿이라 터미널 층이 아니라 최상위다 — `executor/sessions.PtySession`(답), `executor/turn_steps`(그 턴이 한 일, D790),
`harness_probe`(명령 하나를 부르는 도우미), `executor/adapters/codex_cli`(rollout 글롭 공유). AGENTS.md 「backend/ 최상위는 평면이다」.

## 계약은 하나다 — 예외 0, 못 찾으면 `None`, 찾았으면 턴의 상태

저장소 형식은 전부 벤더 내부 것이라 판올림이 모양을 바꿀 수 있다(마스터 플랜 §8-4). 폴백이 있는 층에서 예외는
정보가 아니라 사고다 — `OSError`·`JSONDecodeError`·`KeyError`·서브프로세스 실패·시작 시각 이전의 것뿐 전부 `None`
이다. 빈 텍스트도 `None` 이다("읽었는데 비었다" 는 `exact` 가 아니다) — 단 턴 표지(`nonce`)가 맞은 턴이 텍스트 없이
끝났으면 그 턴의 끝은 사실이므로 `error`(`EMPTY_TURN`)다.

턴 표지(V2-E-5): PTY 가 타이핑하는 본문 끝의 `<!-- nabla turn <12 hex> -->` 한 줄. `read(nonce=…)` 는 그 표지가 든
프롬프트의 턴만 이 턴으로 읽는다 — 같은 작업 폴더의 사용자 대화는 표지가 없어 떨어진다.

이 턴의 세션을 **찾았으면** 그 상태를 `Answer` 로 말한다(실팀 4회차, 2026-09-07): `complete`(text 가 답) ·
`in_progress`(턴이 시작됐고 아직 안 끝났다 — text 없음) · `error`(벤더가 턴을 오류로 닫았다: claude 의
`isApiErrorMessage`, kimi 의 `turn.ended reason=failed|cancelled`). 정적·훅은 추정이지만 저장소의 상태는 사실이다 — codex 의 `notify` 는 첫 assistant 메시지
뒤에 이미 `stop` 을 보냈고 그때 rollout 에는 `task_complete` 가 없었다. `PtySession` 은 `in_progress` 면 기다리고,
`error` 면 노드를 실패시키며, `None` 이면 유예 뒤 스크랩으로 간다.

## 어디를 읽는가 (2026-09-07 이 기계 실측 — S9 design §2.1·§2.2)

| kind | 저장소 | 답 |
|---|---|---|
| `claude-jsonl` | `~/.claude/projects/<cwd-slug>/<session>.jsonl` | `stop_reason == end_turn` 인 마지막 `type=assistant` 줄의 마지막 `text` 조각(`tool_use` 로 끝난 중간 서술은 답이 아니다) |
| `codex-rollout` | `~/.codex/sessions/**/rollout-*.jsonl`(첫 줄 `session_meta.payload.cwd`) | 마지막 assistant `response_item/message`, 뒤에 `event_msg/task_complete` 가 있어야 |
| `hermes-export` | `hermes sessions list --workspace <cwd 이름>` → `sessions export --session-id <id> --format jsonl - --yes` | JSON 한 줄의 `messages` 중 마지막 `role=assistant` 의 `content` |
| `opencode-export` | `opencode session list` → `opencode export <id>`(2.x 는 `session export`) | `messages` 중 마지막 `info.role=assistant` 의 `parts[type=text]`(2.x 는 `type=assistant` 의 `content`) |
| `kimi-wire` | `~/.kimi-code/session_index.jsonl` → `…/agents/main/wire.jsonl` | 마지막 `turn.prompt` 뒤 마지막 step 의 `content.part[text]`, `turn.ended` 가 있어야 |

agy(SQLite 블롭)·grok 은 리더가 없다 — 스크랩 폴백. 템플릿의 `{config_dir}`·`{codex_home}`·`{kimi_home}` 은 **env 가
먼저**고 없으면 실홈이다 — 그래서 격리 홈에서 도는 프로브가 잰 템플릿이 실홈에서 도는 상속 노드에도 그대로 맞는다.
"""
from __future__ import annotations

import contextlib
import functools
import glob as _glob
import json
import os
import re
import subprocess
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional

from backend import opencode_cli

KINDS = ("claude-jsonl", "codex-rollout", "hermes-export", "opencode-export", "kimi-wire")
EXACT = "exact"

# ── 턴 표지(V2-E-5, D116) ─────────────────────────────────────────────
# 워크스페이스 모드에서는 같은 작업 폴더에 사용자의 kimi·codex 대화(Orca 등)가 동시에 있을 수 있다. 폴더·시각만으로 고르면
# 그 대화가 노드의 exact 답이자 판정이 됐다(2차 감사: 합성 저장소에서 "USER'S …" 가 exact 로 읽혔다). 그래서 PTY 로
# 타이핑하는 본문 끝에 턴마다 새 표지를 붙이고, 저장소에서 **그 표지가 든 프롬프트의 턴**만 이 턴으로 읽는다.
# 모양은 HTML 주석 한 줄이다 — 모델이 내용이 아니라 표지로 읽고, 답에 섞일 일이 거의 없다(섞이면 스크랩에서 벗긴다).
TURN_MARK_RE = re.compile(r"<!-- nabla turn ([0-9a-f]{12}) -->")


def new_turn_nonce() -> str:
    return uuid.uuid4().hex[:12]


def turn_mark(nonce: str) -> str:
    return f"<!-- nabla turn {nonce} -->"


def with_turn_mark(body: str, nonce: str) -> str:
    """본문 끝에 표지를 붙인다. 한 줄 본문은 같은 줄에 붙인다 — 줄이 늘면 타이핑이 bracketed paste 로 바뀐다(`inject.keystrokes`)."""
    mark = turn_mark(nonce)
    return f"{body}\n\n{mark}" if "\n" in (body or "") else f"{body}  {mark}"


def strip_turn_marks(text: str) -> str:
    """답에 섞여 든 표지를 벗긴다(스크랩이 되비친 표지 줄 등)."""
    return TURN_MARK_RE.sub("", text or "").strip()

#: 가족 → 기본 spec. 프로브는 이것을 **확인해 굳히거나 `null` 로 부정한다** — 지어내지 않는 방향이 `null` 이다.
DEFAULTS: dict[str, dict[str, Any]] = {
    "claude": {"kind": "claude-jsonl", "token": "argv",
               "path": "{config_dir}/projects/{cwd_slug}/{session}.jsonl"},
    "codex": {"kind": "codex-rollout", "token": "newest",
              "path": "{codex_home}/sessions/**/rollout-*.jsonl"},
    "hermes": {"kind": "hermes-export", "token": "list",
               "list": ["hermes", "sessions", "list", "--workspace", "{cwd_name}", "--limit", "5"],
               "command": ["hermes", "sessions", "export", "--session-id", "{session}",
                           "--format", "jsonl", "-", "--yes"]},
    "opencode": {"kind": "opencode-export", "token": "list",
                 "list": ["opencode", "session", "list"],
                 "command": ["opencode", "export", "{session}"]},
    "kimi": {"kind": "kimi-wire", "token": "newest",
             "path": "{kimi_home}/sessions/wd_*/session_{session}/agents/main/wire.jsonl"},
}

_FAMILY_OF_COMMAND = {"claude": "claude", "codex": "codex", "hermes": "hermes",
                      "opencode": "opencode", "kimi": "kimi"}

#: 명령 kind 의 후보 세션을 몇 개까지 export 해 보나 — 같은 워크스페이스 이름의 옛 세션이 위에 있을 수 있다.
LIST_LIMIT = 5


COMPLETE, IN_PROGRESS, ERROR = "complete", "in_progress", "error"


@dataclass
class Answer:
    text: str
    kind: str
    session: Optional[str] = None
    path: Optional[str] = None
    confidence: str = EXACT
    state: str = COMPLETE                    # complete · in_progress · error
    error: Optional[str] = None              # state == error 일 때 벤더의 문면
    raw: Optional[str] = None                # 명령 kind 가 방금 받은 export 글 — 그 턴의 조각도 이 글에서 읽는다(명령을 또 부르지 않는다)
    model: Optional[str] = None              # 답으로 고른 줄에 적힌 모델

    @property
    def complete(self) -> bool:
        return self.state == COMPLETE


# ── 자리표시자 ────────────────────────────────────────────────────────
def cwd_slug(cwd: Path | str) -> str:
    """claude 의 `projects/<slug>` 규칙 — 경로의 영숫자 아닌 글자를 전부 `-` 로(`C:\\Users\\alice\\nabla` → `C--Users-alice-nabla`)."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def family_of_command(command: Optional[str]) -> Optional[str]:
    """실행 명령 이름 → 리더 가족. 모르면 None(리더 없음)."""
    if not command:
        return None
    base = os.path.basename(str(command)).lower()
    base = re.sub(r"\.(exe|cmd|bat|ps1)$", "", base)
    return _FAMILY_OF_COMMAND.get(base)


def profile_prefix(manifest: Optional[dict[str, Any]]) -> list[str]:
    """hermes manifest 의 실측 `--profile <p>` — 명령 템플릿(여기)과 TUI launch(`terminal.hooks`)가 같은 자리를 쓴다."""
    from backend import roster

    eng = (manifest or {}).get("engine") or {}
    headless = eng.get("headless") if isinstance(eng.get("headless"), dict) else {}
    prof = roster.hermes_profile_from_args(headless.get("args")) or roster.hermes_profile_from_args(eng.get("args"))
    return ["--profile", prof] if prof else []


def spec_for(manifest: Optional[dict[str, Any]], *, command: Optional[str]) -> Optional[dict[str, Any]]:
    """manifest → 리더 spec. `engine.answer_source` 가 dict 면 그것, `null` 이면 None(스크랩), 키가 없으면 가족 기본."""
    eng = (manifest or {}).get("engine") or {}
    if "answer_source" in eng:
        spec = eng.get("answer_source")
        return dict(spec) if isinstance(spec, dict) and spec.get("kind") in KINDS else None
    fam = family_of_command(command)
    base = DEFAULTS.get(fam or "")
    if base is None:
        return None
    spec = json.loads(json.dumps(base))          # 깊은 복사 — 호출자가 고쳐도 기본은 그대로
    prefix = profile_prefix(manifest) if fam == "hermes" else []
    if prefix:
        for key in ("list", "command"):
            spec[key] = [spec[key][0], *prefix, *spec[key][1:]]
    return spec


def _vals(*, env: dict[str, str], home: Path, cwd: Path, session: Optional[str]) -> dict[str, str]:
    env = env or {}
    return {
        "config_dir": env.get("CLAUDE_CONFIG_DIR") or str(Path(home) / ".claude"),
        "codex_home": env.get("CODEX_HOME") or str(Path(home) / ".codex"),
        "kimi_home": env.get("KIMI_CODE_HOME") or str(Path(home) / ".kimi-code"),
        "cwd": str(cwd),
        "cwd_name": Path(cwd).name,
        "cwd_slug": cwd_slug(cwd),
        "session": session if session else "*",
    }


def resolve_path(template: str, *, env: dict[str, str], home: Path, cwd: Path,
                 session: Optional[str]) -> list[Path]:
    """템플릿 → 실재하는 파일 목록(글롭). 없으면 빈 목록."""
    filled = template.format(**_vals(env=env, home=home, cwd=cwd, session=session))
    return [Path(p) for p in sorted(_glob.glob(filled, recursive=True)) if Path(p).is_file()]


def _fill_argv(argv: list[str], **vals: str) -> list[str]:
    return [a.format(**vals) for a in argv]


def _run_command(argv: list[str], *, cwd: Optional[Path] = None, timeout: float = 60.0,
                 env: Optional[dict[str, str]] = None) -> str:
    """명령 kind 의 서브프로세스 — stdout 문자열. 실패는 빈 문자열이다(예외를 밖으로 안 낸다).

    실행은 `cli_common.run_sync` 한 벌이다(V2-A-3) — 예전엔 `subprocess.run` 을 따로 불러 `opencode.CMD` 가 cmd.exe 로 떴고,
    타임아웃에 트리를 안 끝냈고, env 를 안 주면 서버 환경 전체(`.env` 의 DB URL·키)가 벤더 CLI 에 실렸다. env 를 안 준
    호출은 `clean_env()` 로 돈다(D117). OpenCode 의 명령은 깔린 판의 말로 옮긴다.
    """
    from backend.executor.adapters.cli_common import clean_env, run_sync

    try:
        argv, env = opencode_cli.launch(argv, env if env is not None else clean_env(), cwd)
        res = run_sync(argv, timeout=timeout, env=env, cwd=cwd)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return ""
    return (res.stdout or "") if res.returncode == 0 else ""


def _newest(paths: list[Path], since: float) -> Optional[Path]:
    found = _written_since(((p, p.stat) for p in paths), since)
    return found[0] if found else None


def _written_since(rows: Iterable[tuple[Path, Callable[[], os.stat_result]]], since: float) -> list[Path]:
    """`since` 이후에 쓰인 파일, 새것부터."""
    out = []
    for path, stat in rows:
        try:
            at = stat().st_mtime
        except OSError:
            continue
        if at >= since - 1.0:
            out.append((at, path))
    return [path for _at, path in sorted(out, key=lambda row: row[0], reverse=True)]


def _days(sessions: Path, since: float) -> Iterator[tuple[Path, Callable[[], os.stat_result]]]:
    """`since` 의 날부터 오늘까지의 날짜 폴더에 든 rollout. 앞뒤로 하루씩 넉넉히 본다 — 폴더 이름의 날짜가 어느 시간대의 것인지는 벤더가 정한다."""
    day, last = date.fromtimestamp(since) - timedelta(days=1), date.today() + timedelta(days=1)
    while day <= last:
        with contextlib.suppress(FileNotFoundError, NotADirectoryError), os.scandir(sessions / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}") as entries:
            for entry in entries:
                if entry.name.startswith("rollout-") and entry.name.endswith(".jsonl"):
                    yield Path(entry.path), entry.stat
        day += timedelta(days=1)


def rollouts_since(home: Path | str, since: float, *, born: bool = False) -> list[Path]:
    """codex 의 `sessions/**/rollout-*.jsonl` 중 `since`(epoch) 이후에 쓰인 것, 새것부터.

    `born` — 그때 새로 연 대화와 그 자식만 찾는다. Codex 는 대화를 시작한 날의 폴더(`sessions/<년>/<월>/<일>`)에 두므로 그날부터의 폴더만 보면 된다. 한 홈을 조각 수천이 나눠
    쓰므로(D853) 호출이 끝날 때마다 지난 기록을 다 훑지 않는다. 거기에 하나도 없으면(폴더 모양이 다른 판) 전체를 본다."""
    root = Path(home)
    try:
        found = _written_since(_days(root / "sessions", since), since) if born else []
        return found or _written_since(((p, p.stat) for p in root.glob("sessions/**/rollout-*.jsonl")), since)
    except (OSError, OverflowError, ValueError):
        return []


def newest_rollout(home: Path | str, since: float) -> Optional[Path]:
    """`rollouts_since` 의 첫째."""
    return next(iter(rollouts_since(home, since)), None)


def _same_dir(a: Any, b: Path | str) -> bool:
    try:
        return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))
    except (TypeError, ValueError):
        return False


def _iso_epoch(s: Any) -> Optional[float]:
    if not isinstance(s, str) or not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _text_of(content: Any) -> str:
    """`content` 가 문자열이면 그것, 조각 목록이면 text 조각을 잇는다."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [str(c.get("text") or "") for c in content
                 if isinstance(c, dict) and c.get("type") in ("text", "output_text")]
        return "\n\n".join(p for p in parts if p)
    return ""


def _user_text(content: Any) -> str:
    """프롬프트 쪽 글자 — 문자열이거나 text·input_text 조각들(도구 결과는 뺀다). 턴 표지를 찾는 자리다."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(c.get("text") or "") for c in content
                         if isinstance(c, dict) and c.get("type") in ("text", "input_text"))
    return ""


def _marked(text: str, nonce: Optional[str]) -> bool:
    return bool(nonce) and turn_mark(str(nonce)) in (text or "")


# ── 형식별 파서 — 전부 "이 턴의 마지막 assistant 텍스트" ───────────────
# `nonce` 를 주면(PtySession, V2-E-5) 그 턴 표지가 든 프롬프트부터가 이 턴이다 — 표지가 없는 세션(사용자의 동시 대화)은
# "none" 이고, 표지 뒤에 다음 프롬프트가 오면 거기서 끊는다. `nonce` 가 없으면(프로브의 `measure`) 종전 규칙 그대로다.
def _read_claude_jsonl(path: Path, *, since: float, nonce: Optional[str] = None) -> tuple[str, str]:
    state, text, _ = _claude_answer(path, since=since, nonce=nonce)
    return state, text


def _claude_answer(path: Path, *, since: float, nonce: Optional[str]) -> tuple[str, str, Optional[str]]:
    """이 턴의 user 줄이 있으면 시작된 것, `end_turn` assistant 가 있으면 끝난 것, `isApiErrorMessage` 는 오류."""
    state, text = "none", ""
    model = None
    started = nonce is None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(d, dict) or d.get("isSidechain"):
            continue
        ts = _iso_epoch(d.get("timestamp"))
        if ts is not None and ts < since - 1.0:
            continue
        if d.get("type") == "attachment":
            attachment = d.get("attachment")
            if started and isinstance(attachment, dict) and attachment.get("type") == "hook_blocking_error":
                state, text = IN_PROGRESS, ""
            continue
        if d.get("type") not in ("user", "assistant"):
            # stop_hook_summary는 빈 최종 Stop에도 남는다. 완료를 만들거나 이미 낸 답을 지우지 않는다.
            continue
        message = d.get("message") or {}
        if d.get("type") == "user":
            content = message.get("content")
            tool_result = isinstance(content, list) and any(
                isinstance(c, dict) and c.get("type") == "tool_result" for c in content)
            if not started:
                if _marked(_user_text(content), nonce):
                    started, state, text = True, IN_PROGRESS, ""
                continue
            if d.get("isMeta") is True and _user_text(content).startswith("Stop hook feedback:"):
                # 차단형 Stop의 이음은 같은 턴이다. 다음 assistant가 오기 전에는 앞 답을 반환하지 않는다.
                state, text = IN_PROGRESS, ""
                continue
            if nonce is not None and state == COMPLETE and not tool_result:
                break                               # 다음 턴의 프롬프트다 — 이 턴은 이미 닫혔다
            if state == "none" or (state == COMPLETE and not tool_result):
                # 이 턴의 프롬프트가 실렸다 — 답은 아직. **완료 뒤에 새 프롬프트가 오면 그 턴은 새로 시작한다**(E-15):
                # 타임아웃된 앞 턴의 늦은 end_turn 이 `since` 뒤에 찍히고 그다음에 이번 프롬프트가 실리면, 예전엔
                # 앞 턴의 답을 이번 턴의 답(exact)으로 집었다. 도구 결과(user 줄의 tool_result)는 새 턴이 아니다.
                state, text = IN_PROGRESS, ""
            continue
        if not started:
            continue
        # 로그인 만료 같은 합성 메시지(`model: <synthetic>`, `isApiErrorMessage: true`)는 답이 아니라 벤더의 오류다
        # (실팀 4회차: "Login expired · Please run /login" 이 exact 로 넘어갔다).
        if d.get("isApiErrorMessage") or (message.get("model") == "<synthetic>" and d.get("error")):
            content = message.get("content")
            msg = " ".join(str(c.get("text") or "") for c in (content or []) if isinstance(c, dict)).strip()
            return ERROR, str(d.get("error") or msg or "api error") + (f": {msg}" if msg and d.get("error") else ""), None
        # 턴의 끝은 `stop_reason == end_turn` 이다 — 도구를 부르기 전의 서술(`tool_use`)은 답이 아니다(실팀 3회차: 구현자가
        # "먼저 읽고 …하겠습니다" 를 답으로 넘겨 노드가 12초 만에 끝났다).
        if message.get("stop_reason") not in ("end_turn", "stop_sequence"):
            state = IN_PROGRESS
            continue
        content = message.get("content")
        texts = [str(c.get("text") or "") for c in (content or [])
                 if isinstance(c, dict) and c.get("type") == "text" and c.get("text")]
        if texts:
            state, text = COMPLETE, texts[-1]   # 여러 조각이면 마지막 — headless 의 result 와 같은 뜻
            model = message.get("model")
    return state, text, model if state == COMPLETE and isinstance(model, str) else None


def _codex_user_text(t: Any, payload: dict) -> Optional[str]:
    """rollout 한 줄이 사용자 프롬프트면 그 글자, 아니면 None — `response_item/message(role=user)` 또는 `event_msg/user_message`."""
    if t == "response_item" and payload.get("type") == "message" and payload.get("role") == "user":
        return _user_text(payload.get("content"))
    if t == "event_msg" and payload.get("type") == "user_message":
        return str(payload.get("message") or "")
    return None


def _read_codex_rollout(path: Path, *, since: float, cwd: Optional[Path],
                        nonce: Optional[str] = None) -> tuple[str, str]:
    """(state, text). `task_started` 가 있으면 시작, 마지막 assistant `message` 뒤에 `task_complete` 가 있어야 끝이다."""
    state, last = "none", ""
    started = nonce is None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(d, dict):
            continue
        t, payload = d.get("type"), d.get("payload") or {}
        if t == "session_meta" and cwd is not None and payload.get("cwd") and not _same_dir(payload["cwd"], cwd):
            return "none", ""                # 같은 시각의 다른 codex 세션이다
        ts = _iso_epoch(d.get("timestamp"))
        if ts is not None and ts < since - 1.0:
            continue
        prompt = _codex_user_text(t, payload) if isinstance(payload, dict) else None
        if not started:
            # 표지가 든 프롬프트부터 이 턴이다 — 옛 형식은 프롬프트가 task_started 앞, 새 형식(0.155)은 뒤에 온다
            if prompt is not None and _marked(prompt, nonce):
                started, state, last = True, IN_PROGRESS, ""
            continue
        if nonce is not None and prompt is not None and state == COMPLETE:
            break                            # 다음 턴의 프롬프트다
        if t == "event_msg" and payload.get("type") == "task_started":
            state, last = IN_PROGRESS, ""
        elif t == "response_item" and payload.get("type") == "message" and payload.get("role") == "assistant":
            text = _text_of(payload.get("content"))
            if text:
                last, state = text, IN_PROGRESS
        elif t == "event_msg" and payload.get("type") == "task_complete" and last:
            state = COMPLETE
        elif t == "event_msg" and payload.get("type") in ("turn_aborted", "error") and state == IN_PROGRESS:
            return ERROR, str(payload.get("message") or payload.get("type"))
    return state, (last if state == COMPLETE else "")


def _turn_slice(msgs: list[dict], is_user: Callable[[dict], bool], text_of: Callable[[dict], str],
                nonce: str) -> Optional[tuple[list[dict], bool]]:
    """메시지 목록에서 표지가 든 user 메시지 **뒤**부터 다음 user 메시지 앞까지 — (그 구간, 다음 턴이 이미 시작됐나).
    표지가 없으면 None(이 세션은 이 턴이 아니다)."""
    start = next((i for i, m in enumerate(msgs) if is_user(m) and _marked(text_of(m), nonce)), None)
    if start is None:
        return None
    after = msgs[start + 1:]
    nxt = next((j for j, m in enumerate(after) if is_user(m)), None)
    return (after if nxt is None else after[:nxt]), nxt is not None


# ── 이 턴이 어디서 시작하는가 — 답과 조각(`executor/turn_steps`, D790)이 같은 표지 규칙을 쓴다 ──
def opens_turn(kind: str, row: dict[str, Any], nonce: str) -> bool:
    """파일 kind 의 한 줄이 이 턴의 표지가 든 프롬프트인가."""
    if kind == "claude-jsonl":
        return row.get("type") == "user" and _marked(_user_text((row.get("message") or {}).get("content")), nonce)
    if kind == "codex-rollout":
        return _marked(_codex_user_text(row.get("type"), row.get("payload") or {}) or "", nonce)
    return kind == "kimi-wire" and row.get("type") == "turn.prompt" and _marked(_kimi_prompt_text(row), nonce)


def turn_messages(kind: str, raw: str, nonce: str) -> list[dict[str, Any]]:
    """명령 kind 의 export 글에서 이 턴의 메시지들 — 표지가 든 프롬프트 뒤부터 다음 프롬프트 앞까지. 없으면 빈 목록."""
    at = raw.find("{")
    if at < 0:
        return []
    doc, _ = json.JSONDecoder().raw_decode(raw[at:])
    if kind == "opencode-export":
        cut = _turn_slice(_opencode_messages(doc), lambda m: _opencode_role(m) == "user", _opencode_text, nonce)
    else:
        msgs = [m for m in (doc.get("messages") or []) if isinstance(m, dict)]
        cut = _turn_slice(msgs, lambda m: m.get("role") == "user", lambda m: _user_text(m.get("content")), nonce)
    return cut[0] if cut else []


def _read_hermes_export(raw: str, *, since: float, cwd: Optional[Path],
                        nonce: Optional[str] = None) -> tuple[str, str]:
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        d = json.loads(line)
        if cwd is not None and d.get("cwd") and not _same_dir(d["cwd"], cwd):
            return "none", ""
        started = d.get("started_at")
        if nonce is None and isinstance(started, (int, float)) and started < since - 1.0:
            return "none", ""                # 옛 세션을 고른 것이다(표지가 있으면 표지가 이 턴을 가린다 — 이어 쓰는 TUI 세션)
        msgs = [m for m in (d.get("messages") or []) if isinstance(m, dict)]
        closed = False
        if nonce is not None:
            cut = _turn_slice(msgs, lambda m: m.get("role") == "user", lambda m: _user_text(m.get("content")), nonce)
            if cut is None:
                return "none", ""
            msgs, closed = cut
            if not msgs:
                return IN_PROGRESS, ""
        last = ""
        for m in msgs:
            if m.get("role") == "assistant":
                text = _text_of(m.get("content"))
                if text:
                    last = text
        if not msgs:
            return IN_PROGRESS, ""
        if closed:
            return COMPLETE, last            # 다음 턴이 이미 시작됐다 — 이 턴은 여기서 닫혔다(텍스트가 없으면 빈 완료)
        if msgs[-1].get("role") != "assistant" or not last:
            return IN_PROGRESS, ""           # 마지막이 user 거나 assistant 텍스트가 아직 없다
        return COMPLETE, last
    return "none", ""


def _opencode_messages(doc: dict) -> list[dict]:
    """export 의 메시지들을 1.x 의 꼴(`info` 와 `parts`)로. 답을 읽는 쪽과 조각을 읽는 쪽(`turn_steps`)은 이 꼴 하나만 안다.

    2.x(2.6.7, 2026-12-27 실측)는 메시지에 `type` 이 붙는다: `user` 의 글은 `text`, `assistant` 의 조각은 `content` 이고, 턴이 끝나면 `idle` 이 온다."""
    out = []
    for m in doc.get("messages") or []:
        if not isinstance(m, dict):
            continue
        kind = m.get("type")
        if "info" in m or "parts" in m:
            out.append(m)
        elif kind == "user":
            out.append({"info": {"role": "user"}, "parts": [{"type": "text", "text": str(m.get("text") or "")}]})
        elif kind in ("assistant", "idle"):
            info = {"role": kind, **{key: m[key] for key in ("finish", "outcome", "error") if m.get(key)}}
            parts = [_opencode_part(p, f"{m.get('id')}:{at}") for at, p in enumerate(m.get("content") or []) if isinstance(p, dict)]
            out.append({"info": info, "parts": parts})
    return out


def _opencode_part(part: dict, ident: str) -> dict:
    """2.x 의 조각 하나를 1.x 의 꼴로 - 글 조각은 id 가 없어 메시지 id 와 차례로 짓는다. 인자는 다 적힌 뒤에만 옮긴다(`streaming` 의 `input` 은 쓰다 만 JSON 글이다)."""
    if part.get("type") != "tool":
        return {**part, "id": ident}
    state = part.get("state") if isinstance(part.get("state"), dict) else {}
    error = state.get("error")
    return {"type": "tool", "id": ident, "callID": part.get("id") or ident, "tool": part.get("name"), "state": {
        "status": state.get("status"), "input": None if state.get("status") == "streaming" else state.get("input"),
        "output": state.get("content"), "error": error.get("message") if isinstance(error, dict) else error}}


def _opencode_role(m: dict) -> Any:
    return (m.get("info") or {}).get("role")


def _opencode_text(m: dict) -> str:
    return "\n".join(str(p.get("text") or "") for p in (m.get("parts") or [])
                     if isinstance(p, dict) and p.get("type") == "text")


def _read_opencode_export(raw: str, *, since: float, cwd: Optional[Path],
                          nonce: Optional[str] = None) -> tuple[str, str]:
    i = raw.find("{")
    if i < 0:
        return "none", ""
    d = json.loads(raw[i:])
    info = d.get("info") or {}
    folder = info.get("directory") or (info.get("location") or {}).get("directory")
    if cwd is not None and folder and not _same_dir(folder, cwd):
        return "none", ""
    updated = (info.get("time") or {}).get("updated")
    if isinstance(updated, (int, float)) and updated / 1000.0 < since - 1.0:
        return "none", ""
    msgs = _opencode_messages(d)
    closed = False
    if nonce is not None:
        cut = _turn_slice(msgs, lambda m: _opencode_role(m) == "user", _opencode_text, nonce)
        if cut is None:
            return "none", ""
        msgs, closed = cut
    if msgs and _opencode_role(msgs[-1]) == "idle":       # 2.x 가 턴을 닫았다 - `outcome` 은 succeeded · failed · interrupted 다
        closed, end = True, msgs[-1]["info"]
        if end.get("outcome") in ("failed", "interrupted"):
            error = end.get("error")
            return ERROR, str((error.get("message") if isinstance(error, dict) else error) or f"turn {end['outcome']}")
    last, finished = "", False
    for m in msgs:
        info = m.get("info") or {}
        if info.get("role") != "assistant":
            continue
        parts = [p for p in m.get("parts") or [] if isinstance(p, dict)]
        texts = [str(p.get("text") or "") for p in parts if p.get("type") == "text" and p.get("text")]
        if texts:
            last = "\n\n".join(texts)
        # `tool-calls` 로 끝난 메시지 뒤에는 도구의 결과를 읽은 다음 메시지가 온다 - 그 앞의 글은 답이 아니라 서술이다
        ends = [p.get("reason") or "stop" for p in parts if p.get("type") == "step-finish"] + [info.get("finish")]
        finished = any(end and end != "tool-calls" for end in ends)
    if not msgs:
        return IN_PROGRESS, ""
    if closed:
        return COMPLETE, last                # 다음 턴이 이미 시작됐거나 벤더가 닫았다 — 이 턴은 여기서 끝났다
    if msgs[-1].get("info", {}).get("role") != "assistant" or not last or not finished:
        return IN_PROGRESS, ""
    return COMPLETE, last


def _kimi_prompt_text(row: dict) -> str:
    """`turn.prompt` 의 `input: [{type, text}]`(2026-09-25 이 기계 실측) — 턴 표지를 찾는 자리."""
    inp = row.get("input")
    if isinstance(inp, str):
        return inp
    return _user_text(inp)


def _read_kimi_wire(path: Path, *, since: float, nonce: Optional[str] = None) -> tuple[str, str]:
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(d, dict):
            rows.append(d)
    prompts = [i for i, d in enumerate(rows) if d.get("type") == "turn.prompt"]
    if nonce is None:
        prompt_at = max(prompts, default=None)
    else:
        prompt_at = next((i for i in prompts if _marked(_kimi_prompt_text(rows[i]), nonce)), None)
    if prompt_at is None:
        return "none", ""
    t = rows[prompt_at].get("time")
    if isinstance(t, (int, float)) and t / 1000.0 < since - 1.0:
        return "none", ""
    end_at = next((i for i in prompts if i > prompt_at), len(rows))    # 다음 턴의 프롬프트 앞까지
    tail = rows[prompt_at + 1:end_at]
    ended = [d for d in tail if d.get("type") == "turn.ended"]
    if not ended:
        return IN_PROGRESS, ""               # 턴이 아직 안 끝났다
    # 벤더가 턴을 오류로 닫았다(D116) — `reason` 은 completed·failed·cancelled 셋이다(2026-09-25 이 기계 실측).
    # 실모델 run 82b3d2feaf65 에서 kimi 가 403(`provider.auth_error`)으로 턴을 닫았는데 여기서 "텍스트 없는 완료" 로
    # 읽혀 스크랩으로 떨어졌고, 스크랩이 되비친 프롬프트 속 스키마 JSON 을 판정으로 넘겼다. 오류는 답이 아니라 실패다.
    last = ended[-1]
    reason = str(last.get("reason") or "")
    err = last.get("error")
    if reason in ("failed", "cancelled") or err:
        if isinstance(err, dict):
            code = str(err.get("code") or err.get("name") or "error")
            msg = str(err.get("message") or "").strip()
            return ERROR, f"{code}: {msg}" if msg else code
        return ERROR, f"turn {reason or 'failed'}"
    steps: dict[Any, list[str]] = {}
    order: list[Any] = []
    for d in tail:
        ev = d.get("event") or {}
        if d.get("type") != "context.append_loop_event" or ev.get("type") != "content.part":
            continue
        part = ev.get("part") or {}
        if part.get("type") != "text" or not part.get("text"):
            continue
        key = ev.get("step")
        if key not in steps:
            steps[key] = []
            order.append(key)
        steps[key].append(str(part["text"]))
    if not order:
        return COMPLETE, ""
    return COMPLETE, "".join(steps[order[-1]])   # 마지막 step 의 텍스트 조각 — 스트리밍 조각이라 붙여 쓴다


# ── 세션 찾기·읽기 ─────────────────────────────────────────────────────
# spec["token"] 이 후보를 고르는 규칙이다(S9 design §6): `argv` = 띄울 때 준 id 의 파일이 먼저(없으면 최신), `newest` =
# 시작 시각 이후 최신, `list` = 목록 명령의 id 를 위에서부터. kind 는 파일을 **읽는 법**이고 token 은 **고르는 법**이다.
TOKENS = ("argv", "newest", "list")
_SES_RE = re.compile(r"\bses_[A-Za-z0-9]+\b")
_HERMES_ID_RE = re.compile(r"[A-Za-z0-9_]+$")


def _hermes_ids(table: str) -> list[str]:
    ids = []
    for line in table.splitlines():
        line = line.rstrip()
        if not line or line.startswith("Title") or set(line) <= set("─- "):
            continue
        m = _HERMES_ID_RE.search(line)
        if m and (m.group(0)[:1].isdigit() or m.group(0).startswith("cron_")):
            ids.append(m.group(0))
    return ids


_KIMI_WD_RE = re.compile(r"^wd_(?P<name>.+)_[0-9a-f]{8,}$")


def _kimi_wd_name(wire: Path) -> str:
    """`…/sessions/wd_<이름>_<해시>/session_<id>/agents/main/wire.jsonl` → `<이름>`(못 찾으면 빈 문자열)."""
    for part in wire.parts:
        m = _KIMI_WD_RE.match(part)
        if m:
            return m.group("name")
    return ""


def _kimi_dir_key(name: str) -> str:
    """kimi 가 작업 폴더 이름을 폴더 이름으로 바꾸는 규칙(공백 → 하이픈 등)을 흉내 내지 않고, 양쪽을 같은 모양으로 접는다."""
    return re.sub(r"[^0-9a-z]+", "-", name.lower()).strip("-")


def _recent(paths: list[Path], since: float, limit: int) -> list[Path]:
    """`since` 이후에 쓰인 것을 최신순으로 `limit` 개까지(중복 없이)."""
    seen: dict[str, tuple[float, Path]] = {}
    for p in paths:
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        if mtime >= since - 1.0:
            seen.setdefault(os.path.normcase(str(p)), (mtime, p))
    return [p for _, p in sorted(seen.values(), key=lambda x: x[0], reverse=True)][:limit]


def _candidates(spec: dict[str, Any], *, env: dict[str, str], home: Path, cwd: Path,
                since: float, session: Optional[str], run: Callable[..., str],
                nonce: Optional[str] = None) -> list[Any]:
    """읽어 볼 후보(파일 경로 또는 세션 id) — `token` 이 고르는 법을, `kind` 가 어디를 뒤질지를 정한다.

    턴 표지가 있으면(`nonce`) 최신 하나가 아니라 최신 몇 개를 낸다 — 같은 폴더의 더 새 세션(사용자의 동시 대화)이 표지가
    없어 떨어지면 그다음 후보가 이 노드의 세션이다(V2-E-5, 2차 감사 `v2_store_crosstalk2`).
    """
    kind = spec.get("kind")
    token = spec.get("token") if spec.get("token") in TOKENS else None
    vals = _vals(env=env, home=home, cwd=cwd, session=None)
    if token == "list" or kind in ("hermes-export", "opencode-export"):
        table = run(_fill_argv(list(spec.get("list") or []), **vals))
        ids = _hermes_ids(table) if kind == "hermes-export" else _SES_RE.findall(table)
        if session and session not in ids:
            ids.insert(0, session)
        return ids[:LIST_LIMIT]
    template = str(spec.get("path") or "")
    if not template:
        return []
    if token == "argv" and session:
        # 띄울 때 준 id 의 파일이 먼저 — 아직 없으면(TUI 가 첫 메시지 뒤에야 만든다) 최신으로 떨어진다
        exact = resolve_path(template, env=env, home=home, cwd=cwd, session=session)
        if exact:
            return exact[:1]
    if kind == "claude-jsonl":
        found = resolve_path(template, env=env, home=home, cwd=cwd, session=None)
        if nonce:
            return _recent(found, since, LIST_LIMIT)
        newest = _newest(found, since)
        return [newest] if newest else []
    if kind == "codex-rollout":
        root = Path(vals["codex_home"])
        try:
            paths = [p for p in root.glob("sessions/**/rollout-*.jsonl") if p.stat().st_mtime >= since - 1.0]
        except OSError:
            return []
        if session:
            paths = [p for p in paths if session in p.name] or paths
        return sorted(paths, key=lambda p: p.stat().st_mtime, reverse=True)[:LIST_LIMIT]
    if kind == "kimi-wire":
        index = Path(vals["kimi_home"]) / "session_index.jsonl"
        picks: list[Path] = []
        if index.is_file():
            for line in index.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(d, dict) and _same_dir(d.get("workDir"), cwd) and d.get("sessionDir"):
                    picks.append(Path(str(d["sessionDir"])) / "agents" / "main" / "wire.jsonl")
        picks = [p for p in picks if p.is_file()]

        def _this_folder() -> list[Path]:
            # 색인에 아직 이 세션이 없다(kimi 가 늦게 적는다) — 글롭으로 떨어지되 **이 작업 폴더의 세션 폴더만** 본다.
            # kimi 는 세션 폴더를 `wd_<작업 폴더 이름>_<해시>` 로 만든다. 예전엔 `wd_*` 전부의 최신 파일을 골라, 사용자가
            # 다른 곳(Orca 등)에서 쓰던 kimi 대화를 이 노드의 답으로 읽을 수 있었다(2026-09-25 실모델 run 4ad8626a2503 —
            # 첫 턴이 오류로 닫혔는데 남의 세션을 보고 45초 유예를 다 쓴 뒤 오류 화면을 스크랩했다).
            mine = _kimi_dir_key(Path(cwd).name)
            return [p for p in resolve_path(template, env=env, home=home, cwd=cwd, session=session)
                    if _kimi_dir_key(_kimi_wd_name(p)) == mine]

        if nonce:
            # 색인에 있는 같은 폴더의 세션이 남의 것일 수 있다 — 색인과 글롭을 합쳐 최신 몇 개를 표지로 가린다
            return _recent(picks + _this_folder(), since, LIST_LIMIT)
        newest = _newest(picks, since) if picks else None
        if newest is None:
            newest = _newest(_this_folder(), since)
        return [newest] if newest else []
    return []


#: 표지가 맞은 턴이 텍스트 없이 끝났을 때의 사유(V2-E-12) — kimi 가 턴을 '빈 완료'로 닫는 경우.
EMPTY_TURN = "the turn ended without a text answer"


def read(spec: Optional[dict[str, Any]], *, env: dict[str, str], home: Path, cwd: Path, since: float,
         session: Optional[str] = None, run: Optional[Callable[..., str]] = None,
         nonce: Optional[str] = None) -> Optional[Answer]:
    """이 턴의 마지막 assistant 텍스트를 저장소에서. **어떤 예외도 밖으로 안 나간다** — 못 읽으면 `None`.

    명령 kind 는 그 턴이 돈 폴더(`cwd`)와 환경(`env`)에서 묻는다. OpenCode 의 `session list` 는 서 있는 폴더의 프로젝트 것만 내서, 서버의
    폴더에서 물으면 Git 저장소에서 돈 턴을 못 찾고 유예 45초 뒤에 화면을 긁었다(1.19.6 · 2.6.7 실측 2026-12-27).

    `nonce`(턴 표지, V2-E-5)를 주면 그 표지가 든 프롬프트의 턴만 이 턴이다 — 같은 폴더의 남의 세션은 후보에서 떨어진다.
    표지가 맞은 턴이 **텍스트 없이 끝났으면** 스크랩으로 넘기지 않고 오류로 낸다(V2-E-12): 저장소가 턴 종료를 확정했는데
    화면으로 떨어지면 벤더의 오류 문면("Error: model returned an empty response")이 ok 답이 됐다.
    """
    if not spec or spec.get("kind") not in KINDS:
        return None
    kind = str(spec["kind"])
    try:
        cwd = Path(cwd)
        run = run or functools.partial(_run_command, cwd=cwd, env=env or None)
        cands = _candidates(spec, env=env, home=home, cwd=cwd, since=since, session=session, run=run, nonce=nonce)
    except Exception:  # noqa: BLE001 — 폴백이 있는 층에서 예외는 정보가 아니라 사고다
        return None
    for cand in cands:
        # 후보 하나가 깨져 있어도(export 가 JSON 이 아니다, 파일이 반쯤 쓰였다) 다음 후보는 본다
        try:
            state, text = "none", ""
            where: Optional[str] = None
            raw: Optional[str] = None
            model = None
            if kind == "claude-jsonl":
                state, text, model = _claude_answer(cand, since=since, nonce=nonce)
                where = str(cand)
            elif kind == "codex-rollout":
                (state, text), where = _read_codex_rollout(cand, since=since, cwd=cwd, nonce=nonce), str(cand)
            elif kind == "kimi-wire":
                (state, text), where = _read_kimi_wire(cand, since=since, nonce=nonce), str(cand)
            else:
                vals = _vals(env=env, home=home, cwd=cwd, session=str(cand))
                argv = _fill_argv(list(spec.get("command") or []), **vals)
                raw = run(argv)
                where = " ".join(argv)
                if raw:
                    state, text = (_read_hermes_export(raw, since=since, cwd=cwd, nonce=nonce) if kind == "hermes-export"
                                   else _read_opencode_export(raw, since=since, cwd=cwd, nonce=nonce))
            sess = str(cand) if kind in ("hermes-export", "opencode-export") else (
                session or (Path(where).stem if where else None))
            text = (text or "").strip()
            if state == COMPLETE and text:
                return Answer(text=text, kind=kind, session=sess, path=where, raw=raw, model=model)
            if state == ERROR:
                return Answer(text="", kind=kind, session=sess, path=where, state=ERROR, error=text or "error", raw=raw)
            if state == IN_PROGRESS:
                return Answer(text="", kind=kind, session=sess, path=where, state=IN_PROGRESS, raw=raw)
            if state == COMPLETE and nonce is not None:
                return Answer(text="", kind=kind, session=sess, path=where, state=ERROR, error=EMPTY_TURN, raw=raw)
            # complete 인데 텍스트가 비었다(표지 없는 읽기) — "읽었는데 비었다" 는 exact 가 아니라 폴백이다(설계 §5). 다음 후보로.
        except Exception:  # noqa: BLE001
            continue
    return None


__all__ = ["KINDS", "TOKENS", "DEFAULTS", "EXACT", "COMPLETE", "IN_PROGRESS", "ERROR", "EMPTY_TURN", "Answer", "cwd_slug",
           "family_of_command", "profile_prefix", "TURN_MARK_RE", "new_turn_nonce", "turn_mark", "with_turn_mark",
           "strip_turn_marks", "spec_for", "resolve_path", "newest_rollout", "rollouts_since", "opens_turn", "turn_messages", "read"]
