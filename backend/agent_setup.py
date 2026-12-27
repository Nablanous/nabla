"""설치 · 갱신 창 — 공식 고정 문장을 사람이 그 창에서 Enter 를 누른 뒤에만 앱 안 PTY 세션으로 실행한다(D519).

로그인 창(D474, `agent_login`)과 같은 모양이다. 문장은 `agent_installers` 의 고정 표에서만 고르고 요청 · manifest · 카탈로그 오버라이드에서
받지 않는다. 환경은 `clean_env()` 이고(`.env` 가 심은 키가 설치 프로그램에 실리지 않게) 화면은 `backend/terminal` 의 PTY 세션이 로컬 UI 에
중계한다. 다른 점은 셋이다.

1. 문장은 셸 한 줄이다. 공식 설치 문서가 `irm … | iex` · `npm install -g …` 처럼 셸에 칠 문장으로 적기 때문이다. 그래서 S12 의 셸 모드와
   같은 셸(`terminal.session.shell_argv` — Windows 는 사용자의 PowerShell 5.1)에 `-Command <문장>` 으로 넘긴다. 실행 정책을 바꾸는 플래그는
   붙이지 않는다 — 사람이 그 셸에 직접 칠 때와 같은 조건이다. S12 가 같은 문장을 **타이핑만** 하던 것과 다른 점은 Enter 를 이 창의 단추가
   누른다는 것과, 셸이 그 문장 하나만 돌고 끝나서 종료 코드가 성공 · 실패를 말한다는 것이다.
2. 자격을 다루지 않는다. 세션은 보통 터미널 세션이다(로그인 표지가 없다). 설치 프로그램이 묻는 것(확인 · 경로)은 사람이 그 창에서 답한다.
3. 갱신은 그 CLI 의 공식 자기 갱신 명령이다(`agent_installers.UPDATE_COMMANDS`). 판을 바꾸는 것은 벤더 CLI 이고, Nabla 는 그 전후의
   `--version` 만 읽는다(`version` — 모델 호출 없음). 단 그 하위 명령이 없는 옛 판은 그 낱말을 첫 프롬프트로 받아 모델 대화를 시작할 수 있다
   (Codex v0.100 의 파서가 그렇다 — PR #284 리뷰 P1, 그 길에는 비용 문도 없다). 그래서 갱신 문장은 깔린 CLI 의 `--help` 가 그 하위 명령을 그 CLI 의
   명령 절(대개 `Commands:`) 안의 항목으로 적었을 때만 실행한다(`update_supported`). 도움말을 못 읽었거나(0 이 아닌 종료 코드 포함) 그 절에 없으면 실행하지
   않고 공식 문서로 보낸다 — 절 밖의 갱신 안내 한 줄(`Update available: …`)을 근거로 세지 않는다(PR #284 병합 뒤 리뷰 P1).
4. 갈아타기(`switch`, D862)는 다른 CLI 로 이어진 옛 판을 그 CLI 자신의 공식 명령으로 옮긴다(`agent_installers.SWITCH_COMMANDS`). 에이전트는 바꾸지 않는다.

끝난 창의 결과(화면 · 종료 코드)는 창을 닫거나(DELETE) `EXIT_KEEP` 이 지날 때까지 터미널 대장에 남는다(`keep_exited`). 보통 터미널은 끝나는 대로
목록 읽기 · 주기 회수가 거둬서, 스트림이 끊긴 사이에 끝난 설치의 결과를 창의 Reconnect 가 다시 읽지 못했다(PR #284 리뷰).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from backend import harness_catalog
from backend.agent_installers import CATALOG, SWITCH_COMMANDS, SWITCH_NOTE, UPDATE_COMMANDS

if TYPE_CHECKING:
    from backend.terminal.session import TerminalSession

INSTALL, UPDATE, SWITCH = "install", "update", "switch"
ACTIONS = (INSTALL, UPDATE, SWITCH)
VERBS = {INSTALL: "Install", UPDATE: "Update", SWITCH: "Switch"}
WINDOWS = os.name == "nt"
#: `npm` 으로 까는 행인데 이 PC 에 `npm` 이 없다 - 누르면 "npm 을 찾을 수 없다" 로 끝난다
NEEDS_NODE = "Needs Node.js, which isn't installed. Get it from nodejs.org first."


@dataclass(frozen=True)
class SetupPlan:
    """띄우기 직전의 모양 — 시험이 argv · cwd · env 를 읽는 자리이고, 라우트가 스레드에서 만들어 이벤트 루프에서 연다."""

    harness_id: str
    action: str
    command: str              # 창이 Enter 전에 보인 문장 그대로
    source: str               # 그 문장을 적은 공식 문서
    argv: tuple[str, ...]
    cwd: Path
    env: dict[str, str]
    label: str


def row_of(harness_id: Any) -> Optional[dict[str, Any]]:
    return next((r for r in CATALOG if r["id"] == harness_id), None) if isinstance(harness_id, str) else None


def binary_of(row: dict[str, Any]) -> Optional[str]:
    bins = row.get("bins") or []
    return bins[0] if bins else None


def command_for(harness_id: Any, action: Any, *, windows: Optional[bool] = None) -> Optional[tuple[str, str]]:
    """(문장, 출처) — 표에 없으면 None. 설치는 이 운영체제 쪽 문장(`windows` · `unix`, `agent_catalog.installer` 와 같은 고름)이고
    갱신은 `UPDATE_COMMANDS`, 갈아타기는 `SWITCH_COMMANDS` 다. `windows` 를 안 주면 부를 때의 `WINDOWS` 다(시험이 갈아끼운다)."""
    row = row_of(harness_id)
    if row is None or action not in ACTIONS:
        return None
    if action == INSTALL:
        text = row.get("windows") if (WINDOWS if windows is None else windows) else row.get("unix")
        return (text, row["source"]) if text else None
    found = (UPDATE_COMMANDS if action == UPDATE else SWITCH_COMMANDS).get(row["id"])
    return (found[0], found[1]) if found else None


def installed_path(row: dict[str, Any]) -> Optional[str]:
    binary = binary_of(row)
    return harness_catalog.installed_path(binary) if binary else None


def offer(harness_id: Any) -> Optional[dict[str, Any]]:
    """화면이 단추를 그릴 근거 — 이 행에 설치 · 갱신 문장이 있는가와 그 문장(창이 Enter 전에 그대로 보인다). 실행 · 파일 읽기 없음(`npm` 이 PATH 에 있는지만 본다)."""
    row = row_of(harness_id)
    if row is None:
        return None
    install, update = command_for(row["id"], INSTALL), command_for(row["id"], UPDATE)
    # note — 그 행의 한 줄 경고(먼저 깔 것 · 설치 프로그램이 하는 일, D523). 창이 Enter 전에 문장과 함께 보인다
    no_npm = bool(install) and install[0].startswith("npm ") and not harness_catalog.installed_path("npm")
    return {"harness_id": row["id"], "name": row["name"],
            "install": install[0] if install else None, "update": update[0] if update else None,
            "guide": row.get("source"), "note": NEEDS_NODE if no_npm else row.get("note")}


def switch_offer(harness_id: Any) -> Optional[dict[str, str]]:
    """갈아타기 단추의 근거 - 창이 누르기 전에 보일 문장 · 공식 문서 · 먼저 알아야 할 것. 실행 없음. 옛 판인지는 부르는 쪽이 본다(`grok_build.annotate`)."""
    found = command_for(harness_id, SWITCH)
    return {"command": found[0], "docs": found[1], "note": SWITCH_NOTE} if found else None


def _argv(command: str, *, windows: Optional[bool] = None) -> list[str]:
    """셸에 문장 하나를 넘기는 argv — PowerShell 은 `-Command`, 그 밖의 셸은 로그인 셸의 `-lc`. 둘 다 문장 하나를 돌고 그 종료 코드로 끝난다.
    문장 고름(`command_for`)과 같은 `WINDOWS` 를 본다 — 둘이 다른 운영체제를 보면 PowerShell 에 유닉스 문장이 간다."""
    from backend.terminal.session import shell_argv

    win = WINDOWS if windows is None else windows
    base = shell_argv("win32" if win else "posix")
    return [*base, "-Command", command] if win else [*base, "-lc", command]


HELP_TIMEOUT = 20.0
# 갱신 하위 명령의 근거가 되는 도움말의 절 — 그 행이 따로 적지 않으면 이것이다(`UPDATE_COMMANDS` 의 셋째 칸, argparse 의 Hermes 는 `positional arguments:`)
HELP_SECTION = "Commands:"
# argparse 의 고름 목록 `{chat,model,…,update}` — 그 절의 첫 줄(최상위 하위 명령 목록의 자리)에서만 센다
_CHOICES = re.compile(r"\{([\w,\s-]+)\}(?=\s|$)")


def _help_text(path: str, env: dict[str, str], args: tuple[str, ...] = ()) -> str:
    """`<CLI> [args] --help` 의 stdout + stderr — 실패 · 시간 초과 · 0 이 아닌 종료 코드는 빈 문자열. 모델을 부르지 않는 고정 argv 다. 폴더는 프로브의 도움말
    읽기처럼 홈 트리 밖의 스크래치다(불변식 7 — 처음 만나는 CLI 가 조상의 개인 컨텍스트를 읽지 않게). 시험은 이 이음매를 갈아끼운다(실 CLI 를 띄우지 않는다).
    실패한 도움말의 출력(알 수 없는 플래그의 오류 · 사용법 줄)은 그 판이 무엇을 지원하는지의 근거가 아니다 — 열 CLI 모두 `--help` 를 0 으로 끝낸다(2026-10-29)."""
    import subprocess

    from backend.executor.adapters import isolation
    from backend.executor.adapters.cli_common import run_sync

    try:
        with isolation.scratch_workspace("setup-help") as cwd:
            res = run_sync([path, *args, "--help"], timeout=HELP_TIMEOUT, env=env, cwd=cwd)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return ""
    if res.returncode != 0:
        return ""
    return (res.stdout or "") + "\n" + (res.stderr or "")


def _help_sections(help_text: str, header: str) -> list[list[str]]:
    """도움말에서 `header`(들여쓰기 없는 머리 줄, 대소문자 무시) 아래의 절마다 그 줄들 — 다음의 들여쓰기 없는 줄 앞까지다. 그런 머리가 없으면 빈 목록."""
    want = header.strip().lower()
    lines = help_text.expandtabs(4).splitlines()
    sections: list[list[str]] = []
    for i, line in enumerate(lines):
        if line[:1].isspace() or line.strip().lower() != want:
            continue
        body: list[str] = []
        for nxt in lines[i + 1:]:
            if nxt.strip() and not nxt[:1].isspace():
                break
            body.append(nxt)
        sections.append(body)
    return sections


def update_supported(help_text: str, binary: str, word: str, section: str | tuple[str, ...] = HELP_SECTION) -> bool:
    """도움말이 그 하위 명령을 **그 CLI 의 명령 절**(`section`, 판마다 머리가 다르면 여럿) 안의 항목으로 적었는가. 항목은 그 절의 첫 항목과 같은 들여쓰기의 줄 머리에
    선택적인 프로그램 이름(`opencode upgrade [target]`) · 별칭 묶음(`upgrade|update` · `upgrade, update`)이 오고, 그 뒤가 줄 끝 · 두 칸 넘는 띄움 · 인자 표기(` [` · ` <`)인 꼴이다.
    argparse 는 그 절의 첫 줄인 고름 목록(`{…,update,…}` — argparse 가 최상위 하위 명령 목록을 두는 자리)도 센다. 절 밖의 줄(갱신 안내
    `Update available: …` · 예시 · 사용법 줄), 그 절 안이라도 들여쓰기가 다른 줄(줄바꿈한 설명), 첫 줄이 아닌 자리의 `{…}`(설명을 줄바꿈한 다음 줄의
    `{new,update}` 따위)는 근거가 아니다(PR #284 병합 뒤 리뷰 P1 · PR #291 리뷰 P1). 짐작하지 않는 쪽으로 기운다 — 못 찾으면 거짓이고, 그때 창은 문장을 실행하지 않는다."""
    if not help_text or not word:
        return False
    w = word.lower()
    entry = re.compile(r"(?:" + re.escape(binary.lower()) + r"[ \t]+)?(?P<names>[\w-]+(?:(?:\||, )[\w-]+)*)(?=$|[ \t]{2,}|[ \t]+[\[<])")
    headers = (section,) if isinstance(section, str) else section
    for body in [body for header in headers for body in _help_sections(help_text.lower(), header)]:
        indent: Optional[int] = None
        first = True
        for line in body:
            text = line.strip()
            if not text:
                continue
            here = len(line) - len(line.lstrip(" "))
            # argparse 의 고름 목록은 그 절의 첫 줄일 때만 센다 — argparse 가 최상위 하위 명령 목록(`{chat,…,update}`)을 두는 자리다. 다른 자리의 `{…}`
            # (설명을 줄바꿈한 다음 줄의 `{new,update}` 따위)는 하위 명령이 아니라 그 설명의 글이다(PR #291 리뷰 P1)
            if first:
                first = False
                choices = _CHOICES.match(text)
                if choices:
                    if w in [part.strip() for part in choices.group(1).split(",")]:
                        return True
                    continue
            if indent is None:
                indent = here
            if here != indent:
                continue
            m = entry.match(text)
            if m and w in re.split(r"\||, ", m.group("names")):
                return True
    return False


def switch_supported(help_text: str, word: str) -> bool:
    """`<CLI> <갈아타기 인자> --help` 의 답이 그 하위 명령 자신의 도움말인가 - 사용법 줄이 그 낱말을 하위 명령으로 적는다. 모르는 인자는 0 이 아닌 코드로 끝나
    빈 글이 된다(`_help_text`). 하위 명령이 없는 판은 최상위 도움말을 찍으므로 사용법 줄에 그 낱말이 없다."""
    return bool(re.search(r"^\s*usage:\s+\S+\s+" + re.escape(word) + r"\b", help_text, re.IGNORECASE | re.MULTILINE))


def plan(harness_id: Any, action: Any) -> SetupPlan:
    """고정 표로 띄울 모양을 만든다. PATH 를 다시 읽고 파일을 보므로 블로킹이다(라우트는 스레드에서 부른다).

    없는 행은 KeyError, 문장이 없거나 띄울 수 없는 요청은 ValueError(사람이 읽는 영어 한 줄)다."""
    if action not in ACTIONS:
        raise ValueError("action must be install, update or switch")
    row = row_of(harness_id)
    if row is None:
        raise KeyError(harness_id)
    found = command_for(row["id"], action)
    if not found:
        if action == SWITCH:
            raise ValueError(f"{row['name']} has nothing to switch to")
        if action == UPDATE:
            raise ValueError(f"{row['name']} has no documented update command — use its official guide")
        raise ValueError(f"{row['name']} has no documented install command for this computer — use its official guide")
    command, source = found
    if any(ord(c) < 32 for c in command):
        raise ValueError("Invalid setup command")
    from backend import hostpath
    from backend.executor.adapters.cli_common import clean_env

    # 저장된 PATH 를 다시 읽는다(S19 의 셸 모드와 같다) — Setup 띠의 Install 이 방금 깐 node 의 npm 을, 방금 깐 CLI 의 갱신 명령을 셸이 찾게
    hostpath.refresh_path()
    path = installed_path(row) if action != INSTALL else None
    if action != INSTALL and not path:
        raise ValueError(f"Install {row['name']} first")
    if action == SWITCH:
        words = command.split()
        if not switch_supported(_help_text(path, clean_env(), tuple(words[1:])), words[1]):
            raise ValueError(f"Nabla couldn't confirm that this version of {row['name']} can switch. Update it first, then try again.")
    if action == UPDATE:
        # 옛 판은 하위 명령이 없어 그 낱말을 프롬프트로 받을 수 있다 — 깔린 CLI 의 도움말이 그 명령 절에 적었을 때만 실행한다(리뷰 P1)
        words = command.split()
        text = _help_text(path, clean_env())
        if not text.strip():
            raise ValueError(f"Nabla could not read {row['name']}'s help to confirm its update command — use its official guide")
        entry = UPDATE_COMMANDS.get(row["id"]) or ()
        section = entry[2] if len(entry) > 2 else HELP_SECTION
        if len(words) < 2 or not update_supported(text, binary_of(row) or words[0], words[1], section):
            raise ValueError(f"This version of {row['name']} has no `{' '.join(words[1:2])}` command — "
                             "install the latest version from its official guide")
    return SetupPlan(harness_id=row["id"], action=action, command=command, source=source,
                     argv=tuple(_argv(command)), cwd=Path.home(), env=clean_env(), label=f"{VERBS[action]} · {row['name']}")


# 끝난 창의 결과를 남겨 두는 시간(초) — 15분이다. 프로세스는 이미 끝났고 남는 것은 화면 글뿐이라 시간으로 닫는 세션이 아니다(D559).
# 그 안에 Reconnect 하면 출력과 종료 코드를 다시 읽고, 지나면 다음 회수가 거둔다(그 뒤의 Reconnect 는 "Terminal not found").
EXIT_KEEP = 900.0


def start(setup: SetupPlan, *, cols: Optional[int] = None, rows: Optional[int] = None) -> "TerminalSession":
    """PTY 세션으로 연다. 이벤트 루프 위에서 불러야 한다 — 세션이 루프를 잡아야 구독자에게 출력이 밀려 간다.
    끝난 뒤에도 `EXIT_KEEP` 동안 결과를 남긴다 — 창이 닫히면 그 자리에서 닫힌다(TerminalView 가 자기가 연 세션을 거둔다)."""
    from backend.terminal import session as term

    return term.open_session(list(setup.argv), cwd=setup.cwd, env=dict(setup.env), label=setup.label,
                             cols=cols or term.DEFAULT_COLS, rows=rows or term.DEFAULT_ROWS, keep_exited=EXIT_KEEP, keep_background=True,
                             load_exempt=True)


def version(harness_id: Any) -> dict[str, Any]:
    """깔린 판 — `<CLI> --version` 의 첫 줄에서 읽은 번호(못 읽으면 None). 캐시하지 않는다: 창이 갱신 전후에 한 번씩 부른다.

    실행은 프로브의 판 조회 이음매(`harness_probe._version_text` — `clean_env()` · 시간 상한, 시험이 봉인한다)를 그대로 쓴다. 없는 행은 KeyError.
    찾기 전에 저장된 PATH 를 다시 읽는다(`plan` · `harness_catalog.scan` 과 같다) — 설치 프로그램이 PATH 에 새 폴더를 더했으면 설치 뒤의 이 읽기가
    그 CLI 를 찾아야 창의 "깔렸다" 와 Add agent 의 다시 읽은 목록이 같은 답을 한다."""
    row = row_of(harness_id)
    if row is None:
        raise KeyError(harness_id)
    from backend import hostpath

    hostpath.refresh_path()
    path = installed_path(row)
    out: dict[str, Any] = {"harness_id": row["id"], "installed": bool(path), "path": path, "version": None}
    if not path:
        return out
    from backend import grok_build, harness_probe
    from backend.executor.adapters.cli_common import clean_env

    grok_build.forget_versions()          # 창이 판을 바꾼 앞뒤다 - 설치 표도 새로 잰 판을 싣는다
    out["version"] = harness_probe.parse_version(harness_probe._version_text(path, clean_env(), Path.home()))
    return out
