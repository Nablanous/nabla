"""화면 스크랩 — TUI 가 **그린 것**에서 답을 뽑는다 (D107).

## 줄을 읽으면 안 된다. 화면을 재구성해야 한다

첫 판은 스트림을 줄로 쪼개고 `\\r` 되감기를 접었다. 단순한 CLI 에는 먹지만 **현대 TUI 에는
원리적으로 안 먹는다.** 실측(2026-08-26, opencode)에서 스트림이 이렇게 생겼다:

    \\x1b[1;1H … \\x1b[31;4H\\x1b[38;2;63;105;163m■\\x1b[0m\\x1b[31;5H…

**절대 커서 위치로 셀 하나씩** 칠한다. 줄이라는 것이 스트림에 아예 없다. 같은 버퍼를
줄 기반으로 벗기니 남은 것이 빈 문자열이었다 — 화면에는 답이 멀쩡히 있는데.

⇒ **터미널을 에뮬레이션한다**(`pyte`, 순수 파이썬). 스트림을 먹여 화면 격자를 만들고
사람이 보는 것과 같은 행을 읽는다. 같은 실측에서 이렇게 나온다:

      2|   ┃  What is 7 times 6? Answer with just the number.
      5|      42
     29|   ╹▀▀▀▀▀▀▀…                        ← 상태줄 위의 가로줄

## ⚠️ 그래도 근사다. 그 사실을 숨기지 않는다

화면에는 답 말고도 레일(`┃`)·도구 표시(`▣`)·상태줄이 같이 있다. 여기서 하는 일은 그럴듯한
경계를 찾는 것이지 정답을 아는 것이 아니다. 그래서 **`confidence` 를 같이 낸다.**
부르는 쪽이 그 값을 `screen-scraped` 배지로 옮기고, 노드 사이 데이터 흐름의 기본은 계속
headless 다. **근사값을 정답인 척 주지 않는 것**이 이 모듈의 유일한 계약이다.
"""
from __future__ import annotations

import re
from typing import Any, Optional

DEFAULT_COLS = 120
DEFAULT_ROWS = 32

# 왼쪽 레일 — TUI 가 대화를 감싸는 세로 장식. **내용 앞에서 벗긴다**: 이걸 안 벗기면
# 프롬프트 메아리 줄이 "장식"으로 분류돼 경계를 못 찾는다(실측에서 그랬다).
_RAIL = re.compile(r"^[\s─-╿▀-▟]+")

# 표시 글리프로 시작하는 줄 — 도구 호출·상태 표시다. 내용은 이런 글자로 시작하지 않는다.
_MARKER_START = re.compile(r"^[■-◿⬛-⬟•·❯>]\s")

# 박스·블록 글리프. 한 줄이 거의 이것뿐이면 가로줄(상태줄 경계)이다.
_GLYPH = re.compile(r"[─-╿▀-▟■-◿]")

# 스피너 — 점자 블록. 한 줄이 통째로 이것뿐이면 장식이다.
_SPINNER = re.compile(r"^[\s⠀-⣿|/\\\-]*$")

# 승인·신뢰 대화상자의 흔적(S9 design §9.5, 2026-09-07 실측 문구) — 화면에 이것이 있고 저장소에 답이 없으면
# 그 글자는 답이 아니라 **멈춤**이다. 거짓 답이 다음 노드로 흐르는 것보다 실패가 낫다.
DIALOG_MARKS: tuple[str, ...] = (
    "Do you trust", "trust this folder", "Quick safety check", "Yes, continue", "Yes, I trust",
    "Press enter to continue", "Enter to confirm",
    "Hooks need review", "Continue without trusting", "Trust all and continue",
    "Press enter to confirm or esc to",              # Codex 의 승인 창과 고르는 창의 끝 줄(0.179.0)
)


def looks_like_dialog(screen_text: str) -> bool:
    """벗긴 화면에 대화상자 표지가 있나."""
    s = screen_text or ""
    return any(mark in s for mark in DIALOG_MARKS)


# kimi 의 작업 폴더 신뢰 대화상자(kimi-code `src/tui/components/dialogs/trust-prompt.ts`). 처음 보는 폴더마다 첫 화면에 뜨고
# Space·Enter 가 강조된 선택지(기본은 첫 항목 '신뢰')를 고른다. Esc 는 '불신 = 종료'다. 여기서 놓치면 타이핑한 프롬프트의 첫 공백이나
# Enter 가 '신뢰'를 고르고, Kimi 는 그 프로젝트를 믿는다고 적어 둔다(2026-09-27, run bf156f86df16·0a057af7f26f).
# 글은 판마다 바뀌었다(실제 창, 2026-12-29). 2.5 부터의 글을 못 알아본 동안 Nabla 의 프롬프트가 사람의 프로젝트를 믿어 버렸다(D890). 그래서 제목은 꼴로 보고,
# 모르는 글이어도 고르는 창이면 치지 않는다(`picking`).
#   2.0.2         "Trust this folder?"   "Trust this folder" · "Don't trust"   "Project MCP targets:" 와 서버
#   2.5.3 2.8.1   "Trust this folder?"   "Trust and continue" · "Exit"         "Start 2 MCP servers automatically"
#   2.9.1 2.11.0  "Trust this project?"  위와 같다
KIMI_TRUST_TITLE = re.compile(r"\s*Trust this \w+\?")
KIMI_TRUST_DEFAULT = "❯ Trust "               # 커서가 기본 선택('신뢰')에 있다 — Enter 가 그것을 고른다
KIMI_TRUST_SMALL = "Enlarge terminal to review"   # 창이 작아 목록도 선택지도 그리지 못했다
# 신뢰하면 켜지는 것이 있거나, 목록을 다 보지 못했다
KIMI_TRUST_TARGETS = ("Project MCP targets:", " automatically", " outside this project", "Could not inspect", " still loading", "←→ page")


def _framed(rows: list[str]) -> list[str]:
    """맨 아래 요소가 위아래 가로줄로 닫힌 창이면 그 안의 줄들.

    kimi 는 인라인 렌더러라 답한 뒤에도 옛 대화상자 줄이 편집기 위에 남는다 — 그래서 "화면 어딘가에 있다" 가 아니라 **맨 아래 요소인가** 로
    본다. 비지 않은 마지막 행이 가로줄이어야 하고, 그 바로 위 가로줄까지가 창이다. 편집기가 뜨면 맨 아래가 상태줄(`context: …`)이다.
    """
    body = [r.rstrip() for r in (rows or []) if r.strip()]
    if not body or not _is_rule(body[-1]):
        return []
    top = next((i for i in range(len(body) - 2, -1, -1) if _is_rule(body[i])), -1)
    return body[top + 1:-1]


def picking(rows: list[str]) -> bool:
    """맨 아래에 고르는 창이 떠 있는가 — 거기 친 글의 Enter 는 커서가 있는 줄을 고른다."""
    block = _framed(rows)
    return any("Enter select" in r for r in block) and any(r.lstrip().startswith("❯ ") for r in block)


def kimi_trust_prompt(rows: list[str]) -> Optional[dict[str, bool]]:
    """렌더된 화면 행 → kimi 의 폴더 신뢰 대화상자가 **지금 활성**이면 `{default_on_trust, mcp_targets}`, 아니면 None."""
    shown = [r for r in (rows or []) if r.strip()]
    if len(shown) > 1 and KIMI_TRUST_SMALL in shown[-1] and KIMI_TRUST_TITLE.fullmatch(shown[-2].rstrip()):
        return {"default_on_trust": False, "mcp_targets": True}
    block = _framed(rows)
    if not any(KIMI_TRUST_TITLE.fullmatch(r) for r in block) or not any(r.strip() in ("Don't trust", "Exit", "❯ Don't trust", "❯ Exit") for r in block):
        return None
    return {"default_on_trust": any(r.lstrip().startswith(KIMI_TRUST_DEFAULT) for r in block),
            "mcp_targets": any(word in r for r in block for word in KIMI_TRUST_TARGETS)}


# Codex 가 믿지 않는 폴더 앞에서 세우는 화면의 끝(0.160 ~ 0.179 의 공개 소스와 실제 창, 2026-12-29). 두 번째 줄의 글은 어디서 열었는지에 따라 다르다
_CODEX_FOOT = re.compile(r"  enter continue · esc \w+(?: · ctrl\+c quit)?")


def codex_restricted_prompt(rows: list[str]) -> bool:
    """Codex 의 `Folder access` 화면이 **맨 아래에** 떠 있고 커서가 `Open restricted` 에 있는가. Enter 가 그것을 고른다.

    같은 글이 화면 어딘가에 있는 것으로는 모자라다: 그 글을 AGENTS.md 에 적은 프로젝트에서 Nabla 의 Enter 가 그 아래 뜬 명령 승인 창을 눌렀다(0.179.0 실측). 승인 창과 입력칸은
    늘 저마다의 줄로 끝난다."""
    body = [row.rstrip() for row in rows or [] if row.strip()]
    return len(body) > 3 and bool(_CODEX_FOOT.fullmatch(body[-1])) and body[-2].startswith("  2. ") and body[-3] == "› 1. Open restricted" and "  Folder access" in body[:-3]


# 프로그램이 터미널에 묻거나 거는 사설 표지(`ESC[?996n`, `ESC[?2026$p`) 가운데 그리는 일이 아닌 것. pyte 0.8.2 는 이런 표지 하나에 TypeError 로 멈춘다 - Kimi Code
# 2.0 ~ 2.9 의 창이 첫머리에 `ESC[?996n` 을 보내, 신뢰 대화상자를 찾는 검사가 통째로 비켜 갔다(2026-12-29 실측)
_ASKING = re.compile(r"\x1b\[\?[\d;:]*[ -/]*[^\d;: -/hlJK]")


def render(stream_text: str, *, cols: int = DEFAULT_COLS,
           rows: int = DEFAULT_ROWS) -> list[str]:
    """PTY 스트림 → 화면 행 목록. 사람이 보는 것과 같은 격자다."""
    import pyte

    screen = pyte.Screen(max(20, cols), max(5, rows))
    stream = pyte.Stream(screen)
    stream.feed(_ASKING.sub("", stream_text or ""))
    return [row.rstrip() for row in screen.display]


def _body(line: str) -> str:
    """레일을 벗긴 뒤 남는 것 — 사람이 '내용'으로 읽는 부분."""
    return _RAIL.sub("", line).rstrip()


def _is_chrome(line: str) -> bool:
    body = _body(line)
    if not body:
        return False                      # 빈 줄은 장식이 아니라 문단 구분이다
    if _SPINNER.match(body):
        return True
    if _MARKER_START.match(body):
        return True                       # `▣ Build · …` 같은 도구·상태 표시
    return len(_GLYPH.findall(body)) >= len(body) * 0.5


def _is_rule(line: str) -> bool:
    """상태줄 위의 가로줄. TUI 는 여기 아래를 자기 정보로 쓴다.

    ⚠️ **원본 줄로 판정한다.** `_body()` 는 앞쪽 박스 글리프를 벗기는데, 통짜 가로줄은
    전부가 박스라 벗기고 나면 빈 문자열이 된다 — 그러면 가로줄이 하나도 안 잡혀 상태줄이
    답에 딸려 온다(실측에서 그랬다). 벗기는 것과 재는 것은 다른 일이다.
    """
    raw = (line or "").strip()
    return len(raw) >= 20 and len(_GLYPH.findall(raw)) >= len(raw) * 0.8


def clean(rows: list[str]) -> str:
    """화면 행 → 사람이 읽을 텍스트. 레일을 벗기고 장식 줄을 빼고 빈 줄을 접는다."""
    out: list[str] = []
    for ln in rows:
        if _is_chrome(ln):
            continue
        body = _body(ln)
        if not body and (not out or not out[-1]):
            continue                      # 빈 줄이 연달아 오면 하나로
        out.append(body)
    return "\n".join(out).strip()


def _norm(s: str) -> str:
    return " ".join((s or "").split()).lower()


# 메아리 대조용 정규화 — 박스 글리프와 마크다운 강조(`**`·백틱)를 지운다. TUI 는 입력칸을 테두리로 감싸고
# 굵은 글씨를 표시하면서 별표를 먹으므로, 원문 줄과 그려진 행을 그대로 비교하면 같은 글이 달라 보인다.
_ECHO_STRIP = re.compile(r"[─-╿▀-▟■-◿*`]")
_ECHO_MIN = 8            # 이보다 짧은 행(`{`·`}`·번호)은 메아리 판정에 안 쓴다 — 답에도 흔히 나온다
_ECHO_PREFIX = 30        # 줄바꿈된 긴 줄은 앞머리만 한 행에 들어간다


def _norm_echo(s: str) -> str:
    return _norm(_ECHO_STRIP.sub(" ", s or ""))


def _echo_tail_lines(prompt: str) -> list[str]:
    """타이핑한 본문의 **마지막 절**(마지막 `## ` 머리 이후, 없으면 마지막 여섯 줄) — 정규화한 줄들(빈 줄 제외).

    노드 프롬프트는 늘 출력 계약 절(`## 출력 형식 (Output Contract)` + 스키마)로 끝난다(`compose_prompt`).
    끝 절만 쓰는 이유: 그 앞의 입력 구역에는 상류 출력이 있어 답이 그 줄을 인용하면 답 첫머리를 메아리로 잘라 먹는다.
    """
    lines = [ln for ln in (prompt or "").splitlines() if ln.strip()]
    heads = [i for i, ln in enumerate(lines) if ln.lstrip().startswith("## ")]
    tail = lines[heads[-1]:] if heads else lines[-6:]
    return [n for n in (_norm_echo(ln) for ln in tail) if n]


def _echo_row(row: str, tail: list[str]) -> Optional[int]:
    """이 행이 끝 절의 몇 번째 줄의 메아리인가(뒤쪽 줄이 먼저) — 아니면 None. 짧은 행은 판정에 안 쓴다."""
    r = _norm_echo(_body(row))
    if len(r) < _ECHO_MIN:
        return None
    for j in range(len(tail) - 1, -1, -1):
        ln = tail[j]
        if len(ln) < _ECHO_MIN:
            continue
        if r in ln:
            return j                                     # 그려진 행이 원문 줄의 조각(줄바꿈)
        head = ln[:_ECHO_PREFIX]
        if len(head) >= 12 and head in r:
            return j                                     # 원문 줄의 앞머리가 행 안에(레일·접두 기호)
    return None


def _echo_end(grid: list[str], cut: int, tail: list[str]) -> Optional[int]:
    """끝 절 메아리의 **마지막 행** — 마지막으로 맞은 긴 줄 뒤에, 원문에서 그 뒤에 오는 짧은 줄(`}` 따위)이
    같은 순서로 그대로 그려져 있으면 그것까지 메아리로 흡수한다(빈 행은 건너뛴다)."""
    end, idx = None, None
    for i in range(cut):
        j = _echo_row(grid[i], tail)
        if j is not None:
            end, idx = i, j
    if end is None or idx is None:
        return None
    k, i = idx + 1, end + 1
    while i < cut and k < len(tail):
        r = _norm_echo(_body(grid[i]))
        if not r:
            i += 1
            continue
        if r != tail[k]:
            break
        end, k, i = i, k + 1, i + 1
    return end


def trim_rows(grid: list[str]) -> list[str]:
    """화면 행 → 뒤쪽의 빈 행을 뺀 목록. `clean` 과 달리 **장식을 지우지 않는다** - `❯ 1. Yes` 같은 선택 표시 줄이 대화상자를 조작하는 쪽(MCP 의 `terminal_read`)에게는 정보다.
    행은 `render` 가 이미 오른쪽 공백을 걷었다."""
    out = list(grid)
    while out and not out[-1]:
        out.pop()
    return out


def answer(stream_text: str, *, prompt: Optional[str] = None,
           cols: int = DEFAULT_COLS, rows: int = DEFAULT_ROWS,
           grid: Optional[list[str]] = None) -> dict[str, Any]:
    """화면에서 답을 뽑는다. **확신도를 같이 낸다.**

    - `high`   — 질문의 메아리를 찾았고 그 뒤에 내용이 있다.
    - `low`    — 못 찾았다. 화면 전체를 주되 그것이 답이라고 말하지 않는다.
    - `none`   — 벗기고 나니 아무것도 없다, 또는 메아리는 찾았는데 그 뒤가 비었다.

    `prompt` 는 **실제로 타이핑한 본문 전체**다(정체성·역할 프리앰블 + 프롬프트). 답은 그 본문의 **끝**이
    되비친 행 뒤에서만 찾는다(D116) — 되비친 프롬프트 속 스키마 JSON 이 답으로 읽혀 판정이 된 사고
    (실모델 run 82b3d2feaf65)가 이 경계가 없어서 났다. 메아리 끝을 찾았는데 그 뒤가 비었으면 답이 없는
    것이다(벤더가 오류로 닫았거나 아직 안 썼다) — 화면 전체를 답인 척 주지 않는다.

    `screen` 은 언제나 **화면 전체**를 벗긴 것이다. 경계 판정이 틀렸을 때 사람이 원본을
    볼 자리가 있어야 한다 — 우리가 자른 것만 보여 주면 잘못 자른 것을 알 방법이 없다.

    `grid` 는 이미 `render` 한 행이다(D491) - 같은 버퍼를 두 번 그리지 않으려는 호출자(`GET /api/terminals/{sid}?screen=true`)가 준다. 안 주면 여기서 그린다.
    """
    if grid is None:
        grid = render(stream_text, cols=cols, rows=rows)
    whole = clean(grid)
    if not whole:
        return {"text": "", "screen": "", "confidence": "none",
                "why": "nothing left after rendering and stripping the terminal drawing"}

    # 상태줄 경계 — 가로줄 아래는 TUI 자기 정보다. 마지막 가로줄에서 자른다.
    cut = len(grid)
    for i in range(len(grid) - 1, -1, -1):
        if _is_rule(grid[i]):
            cut = i
            break

    if prompt:
        # 1순위 — 본문 **끝 절**의 마지막 메아리 행. 그 뒤가 답이다.
        end = _echo_end(grid, cut, _echo_tail_lines(prompt))
        if end is not None:
            after = clean(grid[end + 1:cut])
            if after:
                return {"text": after, "screen": whole, "confidence": "high",
                        "why": "the rows between the end of the echoed prompt and the status bar"}
            return {"text": "", "screen": whole, "confidence": "none",
                    "why": ("the echoed prompt ends the screen — nothing was answered after it "
                            "(not taking the prompt itself as the answer)")}
        # 2순위(끝 절이 안 보일 때 — 긴 붙여넣기를 접어 그리는 TUI) — 질문 첫머리의 **마지막** 메아리 뒤.
        # TUI 가 입력칸에도 한 번, 대화 기록에도 한 번 그리는 경우가 있다.
        needle = _norm(prompt)[:80]
        hit = None
        for i in range(cut):
            if needle and needle in _norm(_body(grid[i])):
                hit = i
        if hit is not None:
            tail = clean(grid[hit + 1:cut])
            if tail:
                return {"text": tail, "screen": whole, "confidence": "high",
                        "why": "the rows between the last echo of the prompt and the status bar"}

    return {"text": whole, "screen": whole, "confidence": "low",
            "why": ("could not find where the answer starts — this is the whole screen, "
                    "cleaned. Treat it as approximate.")}
