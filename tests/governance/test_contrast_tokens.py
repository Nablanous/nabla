"""글자 대비 AA(4.5:1)를 기계로 세운다 — D118 의 "대비 AA" 주장과 2차 감사 V2-F-15.

D118 은 `--color-dim` 을 올려 bg·panel·panel2 위에서 AA 를 넘겼다. 그런데 반투명 억양 면(`bg-acc/10` — 선택된 행)·
`--color-hover`·`bg-line` 위에서는 4.2~4.45 였다(ChatSessionList 활성 행의 11px 메타 줄이 실제 예). dim 을 전역으로
`#8692a2` 까지 올리면 mut(#94a1b2)과의 차이가 1.2:1 로 줄어 힌트와 보조 글자의 위계가 사라진다. 그래서 토큰은 두고
**그 면 위에서는 mut 을 쓴다** — 이 테스트가 그 약속을 지킨다.

1. 토큰은 `frontend/src/index.css` 에서 읽는다 — 밝은 판(기본)은 @theme, 어두운 판은 @theme 위에 `:root[data-theme="dark"]`
   를 덮은 것이다(2026-10-10 ux 개편 — 화면 테마 Light · Dark · System). **두 판을 다 잰다.** D124 부터 두 플랫폼이 한
   테마다 — Del 의 앰버 덮어쓰기(`:root[data-platform="delp"]`)는 없어야 하고 `test_one_theme_for_both_platforms` 가 그것을
   지킨다. 토큰을 바꾸면 이 테스트가 다시 계산한다.
2. 반투명 면은 아래 면과 **알파 합성**한 색으로 잰다(Tailwind v4 의 `bg-x/10` 은 x 를 10% 알파로 칠한다).
3. 쓰이는 조합만 잰다: 기본 면(bg·panel·panel2·field) 위의 읽는 글자(ink·mut·dim)와, 아래 표의 특수 면 조합.
   표의 각 줄은 소스의 한 조각(needle)을 가리킨다 — 코드가 바뀌어 그 조각이 사라지면 표가 낡은 것이라 실패한다.
4. 같은 className 문자열 안에 `text-dim` 과 배경 유틸이 함께 있으면 그 조합을 계산한다(정적 검사 — 부모·자식 관계는
   못 본다, 그 자리는 표가 맡는다).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from _paths import REPO_ROOT

SRC = REPO_ROOT / "frontend" / "src"
CSS = SRC / "index.css"
AA = 4.5


THEMES = ["light", "dark"]


def _tokens() -> dict[str, dict[str, str]]:
    css = CSS.read_text(encoding="utf-8")
    # 밝은 판은 `@theme { … }` 와 `@theme static { … }`(ui-overhaul — Tailwind 가 쓰이지 않는 변수를 걷지 않게 하는 새 색 토큰) 블록들이다
    themes = re.findall(r"@theme(?:\s+static)?\s*\{(.*?)\n\}", css, re.S)
    assert themes and re.search(r"@theme\s*\{", css), "index.css 의 @theme 블록을 못 찾았다"
    dark = re.search(r':root\[data-theme="dark"\]\s*\{(.*?)\n\}', css, re.S)
    assert dark, 'index.css 의 어두운 판(:root[data-theme="dark"])을 못 찾았다'
    pat = re.compile(r"--color-([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\b")
    # 두 플랫폼이 같은 토큰을 쓴다(D124). 어두운 판은 밝은 판 위에 덮는다 — 덮지 않은 토큰(터미널 면 등)은 두 판이 같다
    light = {k: v for block in themes for k, v in pat.findall(block)}
    return {"light": light, "dark": {**light, **dict(pat.findall(dark.group(1)))}}


def test_one_theme_for_both_platforms():
    """D124 — Del 은 자기 억양(앰버)·브랜드색을 갖지 않는다. 옛 덮어쓰기 블록이나 Del 브랜드 토큰이 돌아오면 빨강이다."""
    css = CSS.read_text(encoding="utf-8")
    assert not re.search(r':root\[data-platform="delp"\]\s*\{', css), "Del 억양 덮어쓰기가 다시 생겼다"
    assert "--color-brand-del" not in css, "Del 브랜드 토큰이 다시 생겼다"


def _rgb(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _lum(rgb) -> float:
    def lin(c: float) -> float:
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def _ratio(a, b) -> float:
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _surface(tok: dict[str, str], stack: list) -> tuple:
    """['panel', ('acc', 0.10)] → panel 위에 acc 10% 를 합성한 색."""
    base = _rgb(tok[stack[0]])
    for name, alpha in stack[1:]:
        top = _rgb(tok[name])
        base = tuple(round(t * alpha + u * (1 - alpha)) for t, u in zip(top, base))
    return base


BASE_SURFACES = ["bg", "panel", "panel2", "field"]
READING = ["ink", "mut", "dim"]

# (글자 토큰, 면 스택, 파일, 소스 조각, 어디) — 특수 면 위의 실제 조합
COMBOS = [
    ("dim", ["hover"], "components/inspector/NodeEditor.jsx", "{line && <div className=\"text-xs text-dim truncate\">{line}</div>}", "picked agent row subtitle"),
    ("head", ["glass", ("ink", 0.09)], "features/profile/AccountMenu.jsx", "const ROW_ON = 'text-head font-medium'", "open tab row on the account menu glass"),
    ("err", ["panel"], "components/build/RunPanels.jsx", "text-err", "approval error line under the canvas"),

    # ── wp10-agent-hub(Workspace PRD §11.2) ── 이 표지 아래에만 행을 더한다. 끝에 덧붙이는 UX 스프린트 블록과 겹치지 않게 이 자리에 둔다
    # 카드(.card)와 조직도 창은 panel 면이다 — 의미색 글자가 그 위에 선다
    # 조직도 노드는 AgentCard compact 다 — 부제의 warn 은 그 부품이 text-warn 으로 칠한다. Orchestrator 는 캔버스와 같은 판 없는 흐린 글(mut, 기본 면)이다
    ("warn", ["panel"], "features/agent-hub/OrgChart.jsx", "tone: facts.warn ? 'warn' : 'dim'", "org chart node sub-line that needs attention"),
    ("warn", ["panel"], "features/agent-hub/OrgChart.jsx", "rounded-sm border border-warn bg-panel text-warn", "approval badge on an org chart edge (4px corners - D710)"),
    # 개인 에이전트의 얼굴(D746 - D524 의 얼굴 판을 걷었다)은 판 없이 놓인다 — 그림이 없는 줄의 머리글자가 페이지 면(Agent Hub)과 카드 · 줄의 면 위에 head 로 선다
    ("head", ["bg"], "index.css", ".personal-face {", "personal agent monogram, bare on the page"),
    ("head", ["panel2"], "index.css", ".personal-face {", "personal agent monogram, bare on a card or row"),

    # ═══ Nabla UX 개편: sprint 표지. 각 sprint 는 자기 표지 바로 아래에만 행을 더한다(마스터 플랜 §2.3). ═══
    # ── ux03-chat-composer ──

    # ── ux06-canvas-nodes ──
    # UI2(ui-overhaul §8.1) — 캔버스 카드의 부제가 경고 글자일 때(빈 자리 `Choose an agent`)와 오류 글자일 때(`Team not found`) — 카드 면은 panel
    ("warn", ["panel"], "components/cards/AgentCard.jsx", "warn: 'text-warn'", "canvas card subtitle, warn (Choose an agent)"),
    ("err", ["panel"], "components/cards/AgentCard.jsx", "err: 'text-err'", "canvas card subtitle, error (Team not found)"),

    # ── ux07-inspector-diet ──

    # ── ux08-sidebar-usage ──
    # 사용량 창(D724) — 레일의 고리가 여는 창의 면은 panel 이다(레일에는 글자가 없다, D712). 위험인 퍼센트와 `All limits used` · 읽지 못한 계정의 글, 계정의 상태 한 줄이 그 위에 선다
    ("err", ["panel"], "features/usage/usageModel.js", "severity === 'critical' ? 'text-err'", "usage screen percent, critical"),
    ("err", ["panel"], "features/usage/UsageLimits.jsx", "truncate text-err", "usage screen All limits used"),
    ("err", ["panel"], "features/usage/UsageLimits.jsx", "PROBLEM_LABEL.unavailable ? 'text-err'", "usage screen account that could not be read"),
    ("mut", ["panel"], "features/usage/UsageLimits.jsx", "text-xs text-mut", "usage screen account state line"),

    # ── ux12-traycer-extras ──
    # D197 — 레일은 panel 이 아니라 위에서 아래로 번지는 sidebar 면이다(`.sidebar-material`). AF2 부터 탭 줄 · 사이드바 개수 알약은 없다 - 레일 항목은 RailItem 의 `app frame` 행이 맡는다
    # (계정 메뉴 Runs 줄의 기다림 수는 줄의 글자색을 따른다 - 메뉴 줄 위의 글자는 아래 `GLASS_ROW_TEXT` 가 덧칠까지 잰다)

    # ── ux-usage-theme ──
    ("head", ["panel"], "components/SegTabs.jsx", "bg-panel text-head shadow-card", "selected segment (Used/Left, theme picker)"),

    # ── ui-overhaul UI1 ── 공용 부품의 특수 면. 이 표지 아래에만 행을 더한다(UI2 ~ UI8 도 같다)
    # 안내(`.notice`, D723): 상자와 떠 있는 알림은 panel, 띠는 panel2 다. 본문은 ink, 설명은 mut, 오류의 제목만 err 다
    ("ink", ["panel"], "index.css", '.notice[data-surface="box"] { padding: 0.375rem 0.5rem 0.375rem 0.75rem; background: var(--color-panel)', "notice text, box and toast"),
    ("mut", ["panel"], "index.css", ".notice-detail { font-size: var(--text-xs); line-height: var(--text-xs--line-height); color: var(--color-mut)", "notice detail, box and toast"),
    ("err", ["panel"], "index.css", '.notice[data-tone="err"] .notice-title { color: var(--color-err)', "error notice title, box and toast"),
    ("ink", ["panel2"], "index.css", '.notice[data-surface="strip"] { padding: 0.375rem 1rem; background: var(--color-panel2)', "notice text, strip"),
    ("mut", ["panel2"], "index.css", ".notice-detail { font-size: var(--text-xs); line-height: var(--text-xs--line-height); color: var(--color-mut)", "notice detail, strip"),
    ("err", ["panel2"], "index.css", '.notice[data-tone="err"] .notice-title { color: var(--color-err)', "error notice title, strip"),

    # ── app frame (AF2) ── 이 표지 아래에만 행을 더한다. 레일 항목은 RailItem 하나가 그리고 이름이 없어 아이콘이 이름을 대신하므로, 아이콘도 글자 기준(4.5:1)으로 잰다.
    # 레일 면은 위(sidebar-top)에서 아래(sidebar)로 번진다 - 쉼은 두 끝을 모두 재고, 호버와 팝오버가 열린 칸은 panel2, 고른 칸(과 보조 탭이 열린 Menu)은 sidebar-sel 이다.
    # (App.jsx 의 옛 `chip text-acc border-acc/40` 행은 Menu 트리거의 이름 칩과 함께 없어졌고, 고른 알약 행(acc on sidebar-sel)이 그 자리를 잇는다)
    ("dim", ["sidebar"], "components/app/RailItem.jsx", "const IDLE = 'text-dim rail-hover hover:text-ink'", "rail item at rest (lower end of the rail face)"),
    ("dim", ["sidebar-top"], "components/app/RailItem.jsx", "const IDLE = 'text-dim rail-hover hover:text-ink'", "rail item at rest (upper end of the rail face)"),
    ("ink", ["sidebar", ("ink", 0.055)], "components/app/RailItem.jsx", "const IDLE = 'text-dim rail-hover hover:text-ink'", "rail item hovered (rail-hover tint)"),
    ("ink", ["panel2"], "components/app/RailItem.jsx", "const OPEN = 'bg-panel2 text-ink'", "rail item while its panel is open"),
    ("head", ["sidebar-sel"], "components/app/RailItem.jsx", "const ON = 'bg-sidebar-sel text-head'", "selected rail item, and Menu while an aux tab is open (pill)"),
    # 표지: 수 알약은 warn 면 위의 panel 글자(밝은 판 흰 글자 · 어두운 판 어두운 글자), 가장자리의 레일 면 색 테두리는 장식이다
    ("panel", ["warn"], "components/app/RailItem.jsx", "bg-warn text-[10px] font-semibold leading-none tabular-nums text-panel", "rail badge count pill"),
    # 펼친 계정 줄의 쟁반에는 글자가 없다(D703 - 고리 밑 메일 · 이름표 줄, D576 9 의 예외를 걷었다). 그래서 쟁반 위 글자의 행도 없다
    # Needs you 의 아이콘은 늘 warn 이다(단추의 호버 글자색을 아이콘이 이긴다) - 쉼은 레일 면의 두 끝, 호버와 팝오버가 열린 칸은 panel2. 팝오버 머리의 수는 panel2 위의 12px 글자다
    ("warn", ["sidebar"], "components/app/SidebarNeedsYou.jsx", '<IconAlertCircle size={20} className="text-warn" />', "Needs you icon at rest (lower end of the rail face)"),
    ("warn", ["sidebar-top"], "components/app/SidebarNeedsYou.jsx", '<IconAlertCircle size={20} className="text-warn" />', "Needs you icon at rest (upper end of the rail face)"),
    ("warn", ["panel2"], "components/app/SidebarNeedsYou.jsx", '<IconAlertCircle size={20} className="text-warn" />', "Needs you icon hovered or while its panel is open"),
    ("warn", ["panel2"], "components/app/SidebarNeedsYou.jsx", "ml-auto text-xs tabular-nums text-warn", "Needs you count in its panel"),
    # 툴팁은 panel 면 위의 ink 글자다(D653 - 엔진의 툴팁처럼 뒤집지 않는다). 둘째 줄은 아래 `test_the_rail_tooltip_second_line_is_aa` 가 잰다
    ("ink", ["panel"], "components/app/RailTooltip.jsx", "border border-line bg-panel px-2 py-1 text-xs font-medium text-ink", "rail tooltip card"),

    # ── app frame (AF3) ── 이 표지 아래에만 행을 더한다. 대화 기록 판(ChatHistoryPanel · ChatSessionList)의 행은 Nabla 의 Chat 화면과 함께 걷었다(D654).
    # 공용 SegTabs 의 쉬는 칸과 손이 온 칸 - 틀은 테두리 있는 panel2 면이다(D197). 고른 칸은 위의 ux-usage-theme 행
    ("mut", ["panel2"], "components/SegTabs.jsx", "'text-mut hover:text-ink'", "segment at rest"),
    ("ink", ["panel2"], "components/SegTabs.jsx", "'text-mut hover:text-ink'", "segment hovered"),
    # 목록의 제목과 메타는 공용 list-row 행에서 잰다. 이 행은 예약 상세의 글자를 잰다.
    ("ink", ["panel"], "components/automations/RoutineList.jsx", 'className="text-sm text-ink" data-testid="routine-facts-schedule"', "routine schedule in detail"),
    ("ink", ["panel"], "components/automations/RoutineList.jsx", "link-btn text-left", "routine agent link in detail"),

    # ── D786 state words ── 이 표지 아래에만 행을 더한다. 상태 낱말(components/StateWord.jsx)은 점 없이 글자색이 말한다 - 실패(err) · 사람이 볼 일과 도는 중(ink) · 그 밖(mut)이
    # 서는 면마다 잰다: 사이드바의 줄(sidebar · 고른 줄), 캔버스와 방의 줄(bg · 포인터 panel2 · 고른 줄 hover), 카드(panel)
    *[("err", [face], "index.css", '.status-text[data-look="err"] { color: var(--color-err); }', f"failed word on {face}") for face in ("sidebar", "sidebar-sel", "bg", "panel", "panel2", "hover")],
    *[("ink", [face], "index.css", '.status-text[data-look="attention"] { color: var(--color-ink); font-weight: 500; }', f"word that needs a person on {face}") for face in ("sidebar", "bg", "panel", "panel2", "hover")],
    *[("mut", [face], "index.css", "font-size: var(--text-xs); line-height: var(--text-xs--line-height); color: var(--color-mut);\n}\n.status-text[data-look", f"calm state word on {face}") for face in ("sidebar", "bg", "panel", "panel2", "hover")],

    # ── chat-session-mac-polish ── 이 표지 아래에만 행을 더한다. 답 아래 한 줄의 동작(`.tail-action`)은 D742 부터 단추 덧칠이라 `WASHED_TEXT` 가 잰다

    # ── D662 visual language ── 이 표지 아래에만 행을 더한다. 공용 메뉴(`.menu` - panel 판)의 줄은 기본 면 위의 글자이고(쉼 panel · 손이 닿음 panel2, 묶음 이름은
    # panel 위의 mut) 특수 면은 위험한 줄 하나다 - 쉼은 판 위의 빨간 글자, 손이 닿거나 키보드가 닿으면 위험색 10% 를 판에 섞은 불투명 면이다
    ("err", ["panel"], "index.css", ".menu-item.danger { color: var(--color-err); }", "destructive menu item at rest"),
    ("err", ["panel", ("err", 0.10)], "index.css",
     ".menu-item.danger:focus-visible { background-color: color-mix(in srgb, var(--color-err) 10%, var(--color-panel)); }", "destructive menu item hovered or focused"),

    # ── chat-first layout ── 이 표지 아래에만 행을 더한다(D698). 사이드바(`.split-nav` - sidebar 면)의 보기 줄 · 목록 줄은 쉼이 sidebar, 포인터가 sidebar-hover,
    # 고른 줄이 sidebar-sel 이다. 줄 위의 글자는 제목(ink · 고르면 head) · 메타(dim) · 수(dim) · 상태 낱말(warn)이고, 줄 아래 펼친 칸(`.inline-panel`)은 panel2 면이다
    ("mut", ["sidebar"], "index.css", "text-align: left; transition: background-color var(--dur-fast), color var(--dur-fast);", "nav row at rest"),
    ("dim", ["sidebar"], "index.css", ".list-row-meta { font-size: var(--text-xs); line-height: var(--text-xs--line-height); color: var(--color-dim);", "list row meta at rest"),
    ("ink", ["sidebar-hover"], "index.css", ".nav-row:hover { background-color: var(--color-sidebar-hover); color: var(--color-ink); }", "nav row hovered"),
    ("ink", ["sidebar-hover"], "index.css", ".list-row:hover { --row-bg: var(--color-sidebar-hover); background-color: var(--row-bg); }", "list row title hovered"),
    ("dim", ["sidebar-hover"], "index.css", ".list-row:hover { --row-bg: var(--color-sidebar-hover); background-color: var(--row-bg); }", "list row meta and count hovered"),
    ("warn", ["sidebar-hover"], "index.css", ".list-row:hover { --row-bg: var(--color-sidebar-hover); background-color: var(--row-bg); }", "status word that needs attention on a hovered row"),
    ("head", ["sidebar-sel"], "index.css", '.nav-row[aria-current="page"] { background-color: var(--color-sidebar-sel); color: var(--color-head); font-weight: 500; }', "current nav row"),
    ("head", ["sidebar-sel"], "index.css", '.list-row[aria-current="true"] .list-row-title { color: var(--color-head); }', "selected list row title"),
    ("dim", ["sidebar-sel"], "index.css", '.list-row[aria-current="true"] { --row-bg: var(--color-sidebar-sel); background-color: var(--row-bg); }', "selected list row meta"),
    ("dim", ["sidebar-sel"], "index.css", ".nav-row-count { margin-left: auto; font-size: var(--text-2xs); font-weight: 400; color: var(--color-dim);", "count on the current nav row"),
    ("ink", ["panel2"], "index.css", ".inline-panel {", "inline panel text"),
    ("mut", ["panel2"], "index.css", ".inline-panel {", "inline panel secondary text"),
    # 캔버스 위의 목록 줄은 bg 면이고 고른 줄은 hover 면이다
    ("head", ["hover"], "index.css", ':is(.canvas, .sessions-list, [data-under-head]) .list-row[aria-current="true"] { --row-bg: var(--color-hover); }', "selected list row title on the canvas"),
    ("dim", ["hover"], "index.css", ':is(.canvas, .sessions-list, [data-under-head]) .list-row[aria-current="true"] { --row-bg: var(--color-hover); }', "selected list row meta on the canvas"),
    # D701 - 남은 탭이 공용 줄로 옮겨 왔다. Tasks 의 프로젝트 칸 · Runs 의 목록은 사이드바(`.split-nav`)의 줄이고(위의 행이 잰다), Inbox 의 보고 · 봇 대화 줄과
    # Tasks 의 일 줄은 캔버스의 줄이다(위의 캔버스 행). 여기는 그 줄 위에 따로 서는 글자다: Runs 의 사람이 볼 표지 낱말(warn)은 사이드바의 세 면 위에 서고,
    # 고른 run 의 머리의 `Interrupted` 는 상태 낱말(위의 `.status-text`)이다. 봇 대화 줄 끝의 상태 낱말은 `.status-text`(mut)이고 캔버스의 세 면 위에 선다
    ("warn", ["sidebar"], "tabs/Runs.jsx", '<span className="text-warn" data-testid="unresolved-chip"', "unresolved word on a run row at rest"),
    ("warn", ["sidebar-sel"], "tabs/Runs.jsx", '<span className="text-warn" data-testid="unresolved-chip"', "unresolved word on the selected run row"),
    ("warn", ["sidebar"], "tabs/Runs.jsx", '<span className="text-warn whitespace-nowrap" data-testid="recovered-chip"', "Interrupted word on a run row at rest"),
    ("warn", ["sidebar-sel"], "tabs/Runs.jsx", '<span className="text-warn whitespace-nowrap" data-testid="recovered-chip"', "Interrupted word on the selected run row"),
    ("dim", ["bg"], "features/bot-chats/BotChats.jsx", '<span className="list-row-meta" data-testid="inbox-bot-chat-line">', "bot chat line at rest"),
    ("dim", ["panel2"], "features/bot-chats/BotChats.jsx", '<span className="list-row-meta" data-testid="inbox-bot-chat-line">', "bot chat line hovered"),
    ("dim", ["bg"], "components/inbox/ReportRow.jsx", '<span className="list-row-trail self-start pt-0.5">', "report time at rest"),
    ("dim", ["hover"], "components/inbox/ReportRow.jsx", '<span className="list-row-trail self-start pt-0.5">', "report time on the chosen row"),

    # ── D710 icon tiles · glass · Chat look ── 이 표지 아래에만 행을 더한다. 채팅 엔진의 결로 옮긴 공용 부품의 면(index.css)이다: 고스트 단추 · 아이콘 단추 · 메뉴 줄은 호버(메뉴 줄은
    # 키보드 포커스 · 목록의 커서도)가 hover 면이고 누름이 line2 면이다 - 누름의 글자는 ink 로 돌아온다(색 글자는 line2 위에서 AA 아래라 그 면에 세우지 않는다). 세그먼트의 틀은 line2 를
    # 40% 로 깐 면이라 틀이 놓이는 면(bg · panel2)마다 잰다(포인터의 옅은 면은 밝은 판의 틀을 더 밝게 하고 어두운 판의 틀은 거의 바꾸지 않는다). 사람의 얼굴(`.avatar`)의 머리글자는
    # hover 면 위의 ink 다(레일 24px · 메뉴 머리 28px).
    ("ink", ["hover"], "index.css", ".menu-item[data-active] { background-color: var(--color-hover); }", "menu row under the pointer, keyboard focus or list cursor"),
    ("mut", ["hover"], "index.css", ".menu-item[data-active] { background-color: var(--color-hover); }", "menu row secondary text under the pointer"),
    ("dim", ["hover"], "index.css", ".menu-item[data-active] { background-color: var(--color-hover); }", "menu row hint text under the pointer"),
    ("mut", ["bg", ("line2", 0.40)], "index.css", "background-color: color-mix(in srgb, var(--color-line2) 40%, transparent);", "segment at rest on its tinted track, on the page"),
    ("mut", ["panel2", ("line2", 0.40)], "index.css", "background-color: color-mix(in srgb, var(--color-line2) 40%, transparent);", "segment at rest on its tinted track, on a panel2 face"),
    ("ink", ["panel2", ("line2", 0.40)], "index.css", "background-color: color-mix(in srgb, var(--color-line2) 40%, transparent);", "segment hovered on its tinted track (the --seg-hover overlay is test_the_segment_hover_face_keeps_ink_aa)"),
    # 어두운 판의 고른 칸은 틀 위에 line2 72% 를 얹은 면이다(밝은 판에는 이 규칙이 없지만 같은 면을 재도 지난다)
    ("head", ["panel", ("line2", 0.40), ("line2", 0.72)], "index.css", ':root[data-theme="dark"] .seg-tab:is([aria-checked="true"], [aria-pressed="true"]) { background-color: color-mix(in srgb, var(--color-line2) 72%, transparent); }', "selected segment, dark face over its track on a panel"),
    ("head", ["panel2", ("line2", 0.40), ("line2", 0.72)], "index.css", ':root[data-theme="dark"] .seg-tab:is([aria-checked="true"], [aria-pressed="true"]) { background-color: color-mix(in srgb, var(--color-line2) 72%, transparent); }', "selected segment, dark face over its track on a panel2 face"),
    ("ink", ["hover"], "index.css", "background: var(--color-hover);\n  color: var(--color-ink);\n  font-weight: 600; line-height: 1; letter-spacing: 0.02em;", "initials on a person's face (rail and account menu)"),

    # ── D713 settings and buttons ── 이 표지 아래에만 행을 더한다. 공용 글자 단추(`.link-btn` 본문색 중간 굵기 · `.link-btn-quiet` 흐린 글자에 밑줄)가 서는 면 - 본문(bg) · 카드(panel) ·
    # 사이드바(sidebar - Runs 의 거르기 줄) · 회색 면(panel2 - 인스펙터)이다
    ("ink", ["bg"], "index.css", ".link-btn { color: var(--color-ink);", "text link on the page"),
    ("ink", ["panel"], "index.css", ".link-btn { color: var(--color-ink);", "text link on a card"),
    ("ink", ["sidebar"], "index.css", ".link-btn { color: var(--color-ink);", "text link on the sidebar (Runs filter line)"),
    ("ink", ["panel2"], "index.css", ".link-btn { color: var(--color-ink);", "text link on a panel2 face"),
    ("mut", ["panel"], "index.css", ".link-btn-quiet { color: var(--color-mut);", "quiet text link at rest"),
    ("mut", ["panel2"], "index.css", ".link-btn-quiet { color: var(--color-mut);", "quiet text link at rest on a panel2 face"),
    ("ink", ["panel2"], "index.css", ".link-btn-quiet:hover:not(:disabled) { color: var(--color-ink); }", "quiet text link hovered"),

    # ── D733 neutral controls ── 이 표지 아래에만 행을 더한다. 고른 단추 · 고른 칩의 면은 D742 부터 덧칠이라 `WASHED_TEXT` 가 잰다
    ("on-inv", ["inv"], "index.css", '.switch[aria-checked="true"]::after { background: var(--color-on-inv);', "knob of a switch that is on"),

    # ── D748 pill switch ── 이 표지 아래에만 행을 더한다. 켜진 스위치에 포인터가 오면 트랙이 한 단 짙은 inv2 가 되고 손잡이는 그대로 on-inv 다
    ("on-inv", ["inv2"], "index.css", '.switch[aria-checked="true"]:hover:not(:disabled, [aria-disabled="true"], [aria-busy="true"]) { background-color: var(--color-inv2); }',
     "knob of a switch that is on, hovered"),

    # ── D769 faces without plates ── 이 표지 아래에만 행을 더한다. 카드 · 상세 · Studio 도서관의 글이 쉴 때 서는 면이다. 포인터 · 누름의 덧칠은 아래 `CARD_TEXT` 가 잰다
    ("ink", ["panel2"], "index.css", ".tool-output { position: relative; padding: 0.625rem 2.5rem 0.625rem 0.75rem; border-radius: 0.625rem; background-color: var(--color-panel2);", "tool output in Studio"),
    ("ink", ["panel2"], "index.css", ".exact-text { max-height: 24rem; overflow: auto; margin: 0; padding: 0.75rem 0.875rem; border-radius: 0.625rem; background-color: var(--color-panel2);", "exact text of a proposal"),
    ("mut", ["panel2"], "index.css", ".equip-panel { grid-column: 1 / -1; margin: 0.25rem 0.5rem 0.5rem 0; padding: 0.5rem 0.875rem; border-radius: 0.625rem; background-color: var(--color-panel2); }", "opened equipment row, secondary text"),
    ("mut", ["panel"], "index.css", "transform: translate(-50%, -50%); background-color: var(--color-panel); font-size: var(--text-2xs); line-height: 1rem; color: var(--color-mut); }", "note on a team line"),
    ("mut", ["hover"], "index.css", ".pick-row:hover:not(:disabled), .pick-row:focus-visible { background-color: var(--color-hover); }", "picker row secondary text under the pointer"),
    ("dim", ["hover"], "index.css", ".pick-row:hover:not(:disabled), .pick-row:focus-visible { background-color: var(--color-hover); }", "picker row hint text under the pointer"),
    ("mut", ["panel", ("head", 0.06)], "index.css", '.app-icon[data-ground="plain"] { background-color: color-mix(in srgb, var(--color-head) 6%, transparent); color: var(--color-mut); }', "app letters on the plain ground, light"),
    ("mut", ["panel", ("head", 0.12)], "index.css", ':root[data-theme="dark"] .app-icon[data-logo="letters"] { background-color: color-mix(in srgb, var(--color-head) 12%, transparent); }', "app letters on the plain ground, dark"),
    ("mut", ["panel2", ("head", 0.12)], "index.css", ':root[data-theme="dark"] .app-icon[data-logo="letters"] { background-color: color-mix(in srgb, var(--color-head) 12%, transparent); }', "app letters on the plain ground over a grey face, dark"),
]

# 클래스 한 조각 — 변형 접두어(hover:·group-hover:·disabled: …)와 본체
CLASS = re.compile(r"(?<![\w\-:\[])((?:[a-z][\w-]*(?:\[[^\]\s]*\])?:)*)((?:text|bg)-[a-z0-9]+(?:/\d+)?)(?![\w-])")
QUOTED = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"")
# 비활성 요소는 대비 요건 밖이다(WCAG 1.4.3 — inactive UI components)
EXEMPT_VARIANTS = {"disabled"}


def _templates(text: str):
    """백틱 템플릿마다 (시작 위치, 고정 부분, [분기 문자열…]) — `${…}` 안의 따옴표 문자열은 서로 배타인 분기로 본다."""
    i = 0
    while True:
        i = text.find("`", i)
        if i < 0:
            return
        j, depth, static, expr = i + 1, 0, [], []
        while j < len(text):
            c = text[j]
            if depth == 0 and c == "`":
                break
            if depth == 0 and text.startswith("${", j):
                depth, j = 1, j + 2
                expr.append(" ")
                continue
            if depth > 0:
                if c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        continue
                expr.append(c)
            else:
                static.append(c)
            j += 1
        branches = [next(g for g in m.groups() if g is not None) for m in QUOTED.finditer("".join(expr))]
        yield i, j + 1, "".join(static), branches
        i = j + 1


def _class_strings(text: str):
    """(줄 번호, 한 요소에 함께 붙을 수 있는 클래스 문자열) — 템플릿은 고정 부분 + 분기 하나씩, 그 밖은 따옴표 문자열 하나."""
    spans = []
    for start, end, static, branches in _templates(text):
        spans.append((start, end))
        line = text.count("\n", 0, start) + 1
        yield line, static
        for b in branches:
            yield line, static + " " + b
    masked = list(text)
    for start, end in spans:
        for k in range(start, min(end, len(masked))):
            if masked[k] != "\n":
                masked[k] = " "
    rest = "".join(masked)
    for m in QUOTED.finditer(rest):
        yield rest.count("\n", 0, m.start()) + 1, next(g for g in m.groups() if g is not None)


def _text_backgrounds(classes: str, text: str):
    """그 글자색(`text-<토큰>`)이 실제로 얹히는 배경 유틸 — (배경 토큰, 알파 또는 None, 원문)."""
    want = f"text-{text}"
    parsed = [(frozenset(v.rstrip(":").split(":")) - {""} if v else frozenset(), body) for v, body in CLASS.findall(classes)]
    marks = [v for v, body in parsed if body == want and not (v & EXEMPT_VARIANTS)]
    if not marks:
        return []
    out = []
    for v, body in parsed:
        if not body.startswith("bg-") or v & EXEMPT_VARIANTS:
            continue
        # 이 변형에서 글자색이 바뀌면(hover:text-ink) 그 배경 위의 글자는 그 색이 아니다
        if v and any(tv == v and tb.startswith("text-") and tb != want for tv, tb in parsed):
            continue
        if not any(mv <= v for mv in marks):
            continue
        name, _, alpha = body[3:].partition("/")
        out.append((name, int(alpha) / 100 if alpha else None, ":".join(sorted(v)) + (":" if v else "") + body))
    return out


def _dim_backgrounds(classes: str):
    """dim 글자가 실제로 얹히는 배경 유틸 — (배경 토큰, 알파 또는 None, 원문)."""
    return _text_backgrounds(classes, "dim")


@pytest.mark.parametrize("theme", THEMES)
def test_reading_text_is_aa_on_the_base_surfaces(theme):
    tok = _tokens()[theme]
    low = [(t, s, round(_ratio(_rgb(tok[t]), _surface(tok, [s])), 2)) for t in READING for s in BASE_SURFACES
           if _ratio(_rgb(tok[t]), _surface(tok, [s])) < AA]
    assert not low, f"{theme}: AA 미만 — {low}"


# ── D742 단추 덧칠 ── 단추는 쉴 때 투명하고 포인터 · 고름 · 누름에 덧칠(밝은 판 검정 · 어두운 판 흰빛의 몇 %)이 선다. 덧칠은 아래 면을 따르므로 단추가 서는 면 일곱 모두에서 잰다 -
# 본문 · 카드 · 회색 면 · 사이드바의 두 끝, 그리고 단추를 품은 줄이 포인터 아래이거나(`hover`) 골라졌을 때(`sidebar-sel`)
BUTTON_FACES = ["bg", "panel", "panel2", "sidebar", "sidebar-top", "hover", "sidebar-sel"]
# 위험 단추는 상세 창 · 대화상자 · 설정 · 인스펙터 · 레일의 면에 서고 줄 안에는 두지 않는다(D742 7). 밝은 판에서 줄의 두 면(`hover` · `sidebar-sel`)은 빨강 6% 물만
# 얹어도 err 가 약 4.4 · 4.2 로 AA 아래라, 그 자리의 지우기는 메뉴 항목(`.menu-item.danger`)이나 상세 창의 단추다
DANGER_FACES = ["bg", "panel", "panel2", "sidebar", "sidebar-top"]
BTN_WASH = re.compile(r"--btn-(hover|on|press):\s*rgb\((\d+) (\d+) (\d+) / ([\d.]+)\);")


def _btn_wash(theme: str) -> dict[str, tuple[tuple[int, int, int], float]]:
    """단추 덧칠 - 밝은 판은 맨 바깥 `:root`, 어두운 판은 `:root[data-theme="dark"]` 의 `--btn-hover` · `--btn-on` · `--btn-press`."""
    css = CSS.read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r'(?m)^(:root(?:\[data-theme="dark"\])?)\s*\{([^}]*)\}', css):
        if ("dark" in m.group(1)) == (theme == "dark"):
            for name, r, g, b, a in BTN_WASH.findall(m.group(2)):
                out[name] = ((int(r), int(g), int(b)), float(a))
    assert set(out) == {"hover", "on", "press"}, f"{theme}: 단추 덧칠 셋을 못 읽었다: {out}"
    return out


# 덧칠 위에 서는 글자 - (글자 토큰, 덧칠, 소스 조각, 어디). 조각이 사라지면 표가 낡은 것이라 실패한다. 합성은 파일 아래의 `_over(top, base, alpha)` 다.
# `rest` 는 덧칠 없는 쉼이다 - 기본 면 밖의 단추 면(사이드바 · 포인터 아래의 줄 · 고른 줄)에서도 재야 하는 쉼 글자(홀로 선 보조 동작의 흐린 글자)만 적는다
WASHED_TEXT = [
    ("head", "hover", ".btn-primary:hover:not(:disabled) { background: var(--btn-hover); }", "primary button hovered"),
    ("head", "press", ".btn-primary:active:not(:disabled) { background: var(--btn-press); }", "primary button pressed"),
    ("ink", "hover", ".btn-secondary:hover:not(:disabled) { background: var(--btn-hover); }", "secondary button hovered"),
    ("ink", "press", ".btn-secondary:active:not(:disabled) { background: var(--btn-press); }", "secondary button pressed"),
    ("ink", "hover", ".btn-ghost:hover:not(:disabled) { background: var(--btn-hover); color: var(--color-ink); }", "ghost button hovered"),
    ("ink", "press", ".btn-ghost:active:not(:disabled) { background: var(--btn-press); color: var(--color-ink); }", "ghost button pressed"),
    ("head", "on", ':is(.btn-secondary, .btn-ghost)[aria-pressed="true"], :is(.btn-secondary, .btn-ghost)[aria-pressed="true"]:hover:not(:disabled) { background: var(--btn-on);',
     "pressed (selected) secondary or ghost button"),
    ("ink", "hover", '.icon-btn:hover:not(:disabled), .icon-btn:focus-visible, .icon-btn[aria-expanded="true"] { color: var(--color-ink); background: var(--btn-hover); }', "icon button hovered or open"),
    ("ink", "press", ".icon-btn:active:not(:disabled) { color: var(--color-ink); background: var(--btn-press); }", "icon button pressed"),
    ("head", "on", '.icon-btn[aria-pressed="true"] { color: var(--color-head); background: var(--btn-on); }', "pressed icon button"),
    ("ink", "hover", ".chip-button:hover:not(:disabled), .chip-button:focus-visible { background: var(--btn-hover); color: var(--color-ink); }", "chip button hovered"),
    ("warn", "press", ".chip-button:active:not(:disabled) { background: var(--btn-press); }", "chip button with warning text pressed (Review)"),
    ("head", "on", '.chip-button[aria-pressed="true"] { background: var(--btn-on); color: var(--color-head); }', "pressed chip button"),
    ("ink", "hover", '.tail-action:hover, .tail-action:focus-visible, .tail-action[aria-expanded="true"] { background-color: var(--btn-hover); color: var(--color-ink); }', "answer tail action hovered"),
    ("ink", "press", ".tail-action:active { background-color: var(--btn-press); color: var(--color-ink); }", "answer tail action pressed"),
    ("mut", "rest", ".btn-secondary.btn-solo { color: var(--color-mut); font-weight: 400; }", "lone secondary action at rest"),
    ("ink", "hover", '.btn-secondary.btn-solo:is(:hover, :focus-visible, :active, [aria-expanded="true"]):not(:disabled) { color: var(--color-ink); }',
     "lone secondary action hovered, focused or open"),
    ("ink", "press", '.btn-secondary.btn-solo:is(:hover, :focus-visible, :active, [aria-expanded="true"]):not(:disabled) { color: var(--color-ink); }',
     "lone secondary action pressed"),
    ("head", "on", ':is(.btn-secondary, .btn-ghost)[aria-current="true"], :is(.btn-secondary, .btn-ghost)[aria-current="true"]:hover:not(:disabled) { background: var(--btn-on);',
     "current view tab"),
]


@pytest.mark.parametrize("theme", THEMES)
def test_button_text_is_aa_on_the_wash_over_every_surface(theme):
    """D742 - 덧칠 위 글자가 단추가 서는 면 일곱(본문 · 카드 · 회색 면 · 사이드바의 두 끝 · 포인터 아래의 줄 · 고른 줄) 모두에서 AA 다. 쉼의 글자는 대개 기본 면 위의 글자라
    `test_reading_text_is_aa_on_the_base_surfaces` 와 같은 조합이고(head · ink 는 mut 보다 진하다), 흐린 쉼 글자(홀로 선 보조 동작)는 표의 `rest` 줄이 일곱 면에서 잰다."""
    tok = _tokens()[theme]
    wash = _btn_wash(theme)
    css = CSS.read_text(encoding="utf-8")
    low = []
    for text, state, needle, where in WASHED_TEXT:
        assert needle in css, f"표가 낡았다 - index.css 에 `{needle}` 이 없다({where})"
        top, alpha = ((0, 0, 0), 0.0) if state == "rest" else wash[state]
        for face in BUTTON_FACES:
            ratio = _ratio(_rgb(tok[text]), _over(top, _rgb(tok[face]), alpha))
            if ratio < AA:
                low.append(f"{where}: {text} on {face}+{state} = {ratio:.2f}")
    assert not low, f"{theme}: 덧칠 위 글자가 AA 아래다:\n  " + "\n  ".join(low)


# D769 - 카드 · 장착판 · 팀 그림 · 시작 화면의 칸은 단추와 같은 덧칠을 칸 전체에 입는다. 칸 안의 글은 색을 바꾸지 않으므로 쉼의 글자색 그대로 덧칠 위에 선다.
# (글자 토큰, 칸이 서는 면, 서는 덧칠들, 글자색을 정하는 조각 - index.css 의 글이거나 (파일, 글), 덧칠을 까는 index.css 조각, 어디)
CARD_TEXT = [
    ("mut", ["bg"], ("rest", "hover", "press"), "line-height: var(--text-xs--line-height); color: var(--color-mut); pointer-events: none; }",
     ".hub-card:has(> .hub-card-open:active) { background-color: var(--btn-press); }", "model line of a hub card"),
    ("ink", ["panel"], ("rest", "hover", "on", "press"), "border-radius: inherit; font-size: var(--text-sm); text-align: left; color: var(--color-ink); }",
     '.equip-item:has(> button.equip-line[aria-expanded="true"]) { background-color: var(--btn-on); }', "attached tool, skill or server"),
    ("mut", ["panel"], ("rest", "hover", "press"), ".equip-line[data-add] { color: var(--color-mut); }",
     ".equip-item:has(> button.equip-line:not(:disabled):active) { background-color: var(--btn-press); }", "Add row of the equipment board"),
    ("mut", ["panel"], ("rest", "hover", "press"), ".equip-tile > [data-add] .app-tile-name { color: var(--color-mut); }",
     ".equip-tile:has(> button.app-tile:not(:disabled):active) { background-color: var(--btn-press); }", "Add tile of the equipment board"),
    ("mut", ["panel"], ("rest", "hover", "on", "press"), ".equip-word { flex: none; font-size: var(--text-xs); color: var(--color-mut); }",
     ".equip-item:has(> button.equip-line:not(:disabled):active) { background-color: var(--btn-press); }", "state word on an attached row"),
    ("ink", ["panel"], ("rest", "hover", "press"), "font-weight: 500; color: var(--color-ink); word-break: keep-all; overflow-wrap: anywhere; }",
     ".shape-cell:has(> .shape-open:active) { background-color: var(--btn-press); }", "name of a team cell"),
    ("mut", ["panel"], ("rest", "hover", "press"), "white-space: nowrap; font-size: var(--text-xs); line-height: 1rem; color: var(--color-mut); }",
     ".shape-cell:has(> .shape-open:active) { background-color: var(--btn-press); }", "role line of a team cell"),
    ("mut", ["bg"], ("rest", "hover", "press"), ("features/studio/ToolsView.jsx", '<span className="text-xs text-mut">{starter.description}</span>'),
     ".starter:active { background-color: var(--btn-press); }", "starter line of an empty library"),
]


@pytest.mark.parametrize("theme", THEMES)
def test_card_text_is_aa_on_the_wash_it_wears(theme):
    tok = _tokens()[theme]
    wash = _btn_wash(theme)
    css = CSS.read_text(encoding="utf-8")
    low, measured = [], 0
    for text, faces, states, colour, painted, where in CARD_TEXT:
        rel, needle = colour if isinstance(colour, tuple) else ("index.css", colour)
        assert needle in (SRC / rel).read_text(encoding="utf-8"), f"표가 낡았다 - {rel} 에 `{needle}` 이 없다({where})"
        assert painted in css, f"표가 낡았다 - index.css 에 `{painted}` 이 없다({where})"
        for face in faces:
            for state in states:
                top, alpha = ((0, 0, 0), 0.0) if state == "rest" else wash[state]
                ratio = _ratio(_rgb(tok[text]), _over(top, _rgb(tok[face]), alpha))
                measured += 1
                if ratio < AA:
                    low.append(f"{where}: {text} on {face}+{state} = {ratio:.2f}")
    assert measured >= 25, "표를 다 돌지 않았다"
    assert not low, f"{theme}: 칸의 덧칠 위 글자가 AA 아래다:\n  " + "\n  ".join(low)


@pytest.mark.parametrize("theme", THEMES)
def test_button_icons_hold_three_to_one_on_the_wash(theme):
    """흐린 아이콘(dim)은 그림이라 덧칠 위에서도 3:1(WCAG 1.4.11)을 지킨다 - 포인터가 오면 아이콘은 글자색이 되지만 열린 메뉴 · 고른 칸 옆의 아이콘은 dim 이 남는다."""
    tok = _tokens()[theme]
    wash = _btn_wash(theme)
    low = []
    for face in BUTTON_FACES:
        for state in ("hover", "on", "press"):
            ratio = _ratio(_rgb(tok["dim"]), _over(wash[state][0], _rgb(tok[face]), wash[state][1]))
            if ratio < 3.0:
                low.append(f"dim on {face}+{state} = {ratio:.2f}")
    assert not low, f"{theme}: " + ", ".join(low)


@pytest.mark.parametrize("theme", THEMES)
def test_the_danger_button_is_aa_on_its_red_wash(theme):
    """위험 단추는 쉴 때 면 없는 빨간 글자이고, 포인터 · 포커스는 빨강 7%, 누름은 8% 의 반투명 물이다(D742). 물은 아래 면을 따르므로 위험 단추가 서는 면마다
    쉼 · 포인터 · 누름을 모두 잰다 - 9% 였던 누름은 밝은 판 회색 면(panel2) 위에서 4.48 이라 8%(4.54)로 내렸다."""
    tok = _tokens()[theme]
    css = CSS.read_text(encoding="utf-8")
    assert ".btn-danger:hover:not(:disabled), .btn-danger:focus-visible { background: color-mix(in srgb, var(--color-err) 7%, transparent);" in css, "위험 단추의 포인터 물이 빨강 7% 가 아니다"
    assert ".btn-danger:active:not(:disabled) { background: color-mix(in srgb, var(--color-err) 8%, transparent);" in css, "위험 단추의 누름 물이 빨강 8% 가 아니다"
    low = []
    for face in DANGER_FACES:
        for state, alpha in (("rest", 0.0), ("hover", 0.07), ("active", 0.08)):
            ratio = _ratio(_rgb(tok["err"]), _over(_rgb(tok["err"]), _rgb(tok[face]), alpha))
            if ratio < AA:
                low.append(f"err on {face}+{state} = {ratio:.2f}")
    assert not low, f"{theme}: " + ", ".join(low)


@pytest.mark.parametrize("theme", THEMES)
def test_the_special_surfaces_in_use_are_aa(theme):
    tok = _tokens()[theme]
    low, stale = [], []
    for text, stack, rel, needle, where in COMBOS:
        src = (SRC / rel).read_text(encoding="utf-8")
        if needle not in src:
            stale.append(f"{rel}: '{needle}' ({where})")
            continue
        r = _ratio(_rgb(tok[text]), _surface(tok, stack))
        if r < AA:
            low.append(f"{text} on {stack} = {r:.2f} — {where} ({rel})")
    assert not stale, "표가 가리키는 소스 조각이 없다(코드가 바뀌었다 — 표를 맞춰라):\n  " + "\n  ".join(stale)
    assert not low, f"{theme}: AA 미만 조합:\n  " + "\n  ".join(low)


@pytest.mark.parametrize("theme", THEMES)
def test_dim_is_aa_even_on_the_tinted_surfaces(theme):
    """두 판 모두 dim 이 억양 칠·hover·line 위에서 AA 를 넘는다 — 어두운 판(D124 의 중립 검정 + 푸른 회색 글자)도, 밝은 판(흰 면 +
    중립 회색 글자, 가장 낮은 것이 line 위 약 5.0)도.

    D118 때는 이 면들에서 4.2~4.45 라 표의 자리들이 mut 으로 우회했다(V2-F-15). 우회는 해가 없어 그대로 두고, 이 테스트가
    새 사실을 못 박는다 — 토큰을 바꿔 빨개지면 우회가 다시 필요하다는 뜻이다.
    """
    tok = _tokens()[theme]
    assert _ratio(_rgb(tok["dim"]), _surface(tok, ["panel", ("acc", 0.10)])) >= AA
    assert _ratio(_rgb(tok["dim"]), _surface(tok, ["hover"])) >= AA
    assert _ratio(_rgb(tok["dim"]), _surface(tok, ["line"])) >= AA


@pytest.mark.parametrize("theme", THEMES)
def test_mut_stays_a_step_darker_than_dim(theme):
    """D653 4 · D662 2 - 보조 글자(mut)는 힌트 글자(dim)보다 한 단 진하다. D662 2 가 밝은 판의 mut 을 엔진의 보조 글자 쪽으로 옅혀(zinc-700 → zinc-600) 둘 사이가
    1.73 에서 1.28 로 줄었다(어두운 판도 1.28). 이 파일 머리의 D118 이야기처럼 1.2 남짓이면 두 단이 하나로 읽힌다 - mut 을 더 옅히려면 dim 과의 위계를 다시 정한다."""
    tok = _tokens()[theme]
    step = _ratio(_rgb(tok["mut"]), _rgb(tok["dim"]))
    assert step >= 1.25, f"{theme}: mut 과 dim 의 대비가 {step:.2f} 이다 - 보조 글자와 힌트 글자가 한 단으로 읽힌다"
    for surface in BASE_SURFACES:
        assert _ratio(_rgb(tok["mut"]), _surface(tok, [surface])) > _ratio(_rgb(tok["dim"]), _surface(tok, [surface])), f"{theme}: {surface} 위에서 mut 이 dim 보다 옅다"


def _rgb_triples(block: str) -> dict[str, tuple[int, int, int]]:
    return {name: (int(r), int(g), int(b)) for name, r, g, b in re.findall(r"--([a-z0-9]+)-rgb:\s*(\d+),\s*(\d+),\s*(\d+)\s*;", block)}


@pytest.mark.parametrize("theme", THEMES)
def test_each_rgb_triple_is_its_color_token(theme):
    """`--<이름>-rgb` 는 `--color-<이름>` 의 삼원색이다(투명도를 얹는 자리 - 건너뛴 엣지의 화살표 · 링 · 선택 칠). 색을 바꾸고 삼원색을 놓치면 그 자리만 옛 색으로 남는다 -
    D662 2 가 밝은 판의 mut 과 `--mut-rgb` 를 같은 커밋에서 옮긴 까닭이다. 밝은 판은 @theme 블록, 어두운 판은 `:root[data-theme="dark"]` 블록에서 읽는다."""
    css = CSS.read_text(encoding="utf-8")
    if theme == "light":
        block = "\n".join(re.findall(r"@theme(?:\s+static)?\s*\{(.*?)\n\}", css, re.S))
    else:
        block = re.search(r':root\[data-theme="dark"\]\s*\{(.*?)\n\}', css, re.S).group(1)
    triples = _rgb_triples(block)
    assert {"mut", "acc", "blue", "ok", "err", "warn"} <= set(triples), f"{theme}: 삼원색 토큰을 못 찾았다 - {sorted(triples)}"
    tok = _tokens()[theme]
    wrong = {name: (rgb, tok[name]) for name, rgb in triples.items() if name in tok and rgb != _rgb(tok[name])}
    assert not wrong, f"{theme}: 삼원색이 그 색 토큰과 다르다 — {wrong}"


def test_the_rgb_triple_check_would_catch_a_stale_triple():
    """자기 검증 - 색만 옮기고 삼원색을 옛 값(D653 의 mut 63, 63, 70)에 둔 블록이면 위 시험의 비교가 어긋남을 잡는다."""
    stale = _rgb_triples("  --color-mut: #52525c;\n  --mut-rgb: 63, 63, 70;\n")
    assert stale == {"mut": (63, 63, 70)} and stale["mut"] != _rgb("#52525c")


def _glass_alpha(css: str, selector: str, token: str) -> float:
    rule = re.search(r"(?m)^\." + re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert rule, f"index.css 에 `.{selector}` 규칙이 없다 - 표를 맞춰라"
    mix = re.search(rf"background-color:\s*color-mix\(in srgb, var\(--color-{token}\) (\d+)%, transparent\)", rule.group(1))
    assert mix, f"`.{selector}` 의 면이 {token} 의 반투명 섞임이 아니다 - 표를 맞춰라"
    return int(mix.group(1)) / 100


# 레일(D197 의 사이드바 면 — app-frame AF2 부터 48px 레일) — 위(sidebar-top)에서 아래(sidebar)로 번지는 면(`.sidebar-material`)과 그 위의 고른 항목 알약(sidebar-sel)
SIDEBAR_SURFACES = ["sidebar", "sidebar-top"]
SIDEBAR_SEMANTIC = ["warn", "err"]       # 레일 안의 의미색 — Needs you 아이콘 · 사용률 고리의 숫자와 호


@pytest.mark.parametrize("theme", THEMES)
def test_sidebar_surfaces_are_aa(theme):
    """D197 · app-frame — 레일 면 위의 읽는 색(ink·mut·dim)과 의미색(warn·err)은 번지는 면의 **두 끝 모두**에서 AA 이고, 고른 항목 알약(sidebar-sel)
    위의 아이콘색(head — 고른 탭과 보조 탭이 열린 Menu)도 AA 다.

    그라디언트는 두 색의 보간이라 중간 어디서든 대비가 두 끝 사이의 값이다 — 끝만 재면 된다(라이트 판은 어두운 아래 끝이, 다크 판은 밝은 위 끝이 더
    불리하다). 이 판 토큰을 바꿔 빨개지면 `sidebar*` 값을 한 단 옮기거나 그 면 위의 색을 한 단 진한 토큰으로 바꾼다.
    """
    tok = _tokens()[theme]
    for name in (*SIDEBAR_SURFACES, "sidebar-sel"):
        assert name in tok, f"--color-{name} 토큰이 없다({theme})"
    # 재는 면이 화면이 실제로 쓰는 면인가 — 클래스가 다른 토큰으로 옮겨 가거나 레일이 클래스를 떼면 이 테스트만 초록으로 남는다
    css = CSS.read_text(encoding="utf-8")
    assert re.search(r"\.sidebar-material\s*\{[^}]*var\(--color-sidebar-top\)[^}]*var\(--color-sidebar\)", css), \
        ".sidebar-material 이 sidebar-top → sidebar 면을 쓰지 않는다 — 테스트가 재는 면과 화면이 어긋났다"
    assert "sidebar-material" in (SRC / "components" / "app" / "Rail.jsx").read_text(encoding="utf-8"), "Rail.jsx 의 레일이 .sidebar-material 을 쓰지 않는다"
    low = [(t, s, round(_ratio(_rgb(tok[t]), _surface(tok, [s])), 2)) for t in READING + SIDEBAR_SEMANTIC for s in SIDEBAR_SURFACES
           if _ratio(_rgb(tok[t]), _surface(tok, [s])) < AA]
    assert not low, f"{theme}: 레일 면 위 AA 미만 — {low}"
    pill = {t: round(_ratio(_rgb(tok[t]), _surface(tok, ["sidebar-sel"])), 2) for t in ("head",)}
    assert all(r >= AA for r in pill.values()), f"{theme}: 고른 항목 알약 위 AA 미만 — {pill}"


@pytest.mark.parametrize("theme", THEMES)
def test_the_blue_accent_is_aa_on_the_base_surfaces(theme):
    """D126 — 옛 Nabla 파랑은 하나의 토큰이고 기본 면 위에서 AA 다(두 판 모두). 플랫폼마다 바뀌는 색으로 돌아오지 않는다."""
    tok = _tokens()[theme]
    assert "blue" in tok, "--color-blue 토큰이 없다"
    css = CSS.read_text(encoding="utf-8")
    assert "--color-brand-nabla" not in css, "플랫폼 브랜드 토큰이 다시 생겼다 — 파랑은 --color-blue 하나다"
    for surface in BASE_SURFACES:
        assert _ratio(_rgb(tok["blue"]), _surface(tok, [surface])) >= AA, surface


def test_the_class_scanner_pairs_only_what_can_meet():
    """자기검증 — 배타 분기는 짝짓지 않고, 고정 부분과 분기는 짝짓고, disabled·hover 글자 덮어쓰기는 뺀다."""
    got = lambda s: [b[2] for _, c in _class_strings(s) for b in _dim_backgrounds(c)]  # noqa: E731
    assert got("x = `a ${on ? 'text-dim' : 'bg-acc/10'}`") == []                       # 배타 분기
    assert got("x = `text-dim ${on ? 'bg-acc/10' : ''}`") == ["bg-acc/10"]             # 고정 + 분기
    assert got("x = 'bg-acc text-bg disabled:bg-panel2 disabled:text-dim'") == []      # 비활성은 밖
    assert got("x = 'text-dim hover:bg-line hover:text-ink'") == []                    # hover 에서 글자가 바뀐다
    assert got("x = 'text-dim hover:bg-line'") == ["hover:bg-line"]


def test_no_class_string_puts_dim_text_on_a_failing_background():
    toks = _tokens()
    hits = []
    for f in sorted(SRC.rglob("*.jsx")):
        text = f.read_text(encoding="utf-8")
        for line, classes in _class_strings(text):
            for name, alpha, raw in _dim_backgrounds(classes):
                for theme, tok in toks.items():
                    if name not in tok:
                        continue          # bg-transparent 같은 비토큰
                    stacks = [[name]] if alpha is None else [[b, (name, alpha)] for b in ("bg", "panel", "panel2")]
                    worst = min(_ratio(_rgb(tok["dim"]), _surface(tok, s)) for s in stacks)
                    if worst < AA:
                        hits.append(f"{f.relative_to(SRC).as_posix()}:{line}  text-dim + {raw} ({theme} {worst:.2f})")
    assert not hits, "같은 요소에서 dim 글자가 AA 미만 배경 위에 있다 — 그 면에서는 text-mut 을 쓴다:\n  " + "\n  ".join(sorted(set(hits)))


# D710 - hover 면(옛 panel2 에서 한 단 짙어졌다)과 line2 누름 위의 색 글자. 밝은 판의 line2 위에서는 err · warn · acc · blue · ok 가, hover 위에서는 ok 가
# AA 아래다 - 그 조합이 생기면 여기가 잡는다. 클래스 문자열의 배경 유틸과 함께, 공용 부품이 포인터 · 누름에 스스로 까는 면(아래 `PART_FACES`)도 본다.
# `.icon-btn` 의 색은 아이콘(그래픽, 3:1)이라 글자가 아니다
COLORED_TEXT = ("ok", "live", "warn", "err", "acc", "blue")
# 이 시험이 보는 면 - 포인터 · 고름 · 누름의 회색 면이다(색 글자를 제 색의 옅은 칠 위에 둔 자리는 이 시험의 몫이 아니다 - 그 면은 위 COMBOS 의 행이 하나씩 잰다)
HOVER_FACES = {"hover", "line", "line2"}
PART_FACES = {"btn-ghost": (("hover", AA), ("line2", AA)), "menu-item": (("hover", AA),), "tail-action": (("hover", AA), ("line2", AA)),
              "icon-btn": (("hover", 3.0), ("line2", 3.0))}


def _part_faces(classes: str, text: str) -> list[tuple[str, float, str]]:
    """그 글자색을 단 공용 부품(`.btn-ghost` · `.menu-item` · `.tail-action` · `.icon-btn`)이 포인터 · 누름에 까는 면 — (면 토큰, 기준, 원문)"""
    tokens = classes.split()
    if f"text-{text}" not in tokens:
        return []
    return [(face, floor, f"{part} ({face})") for part, faces in PART_FACES.items() if part in tokens for face, floor in faces]


def test_no_class_string_puts_colored_text_on_a_failing_background():
    toks = _tokens()
    hits = []
    for f in sorted(SRC.rglob("*.jsx")):
        text = f.read_text(encoding="utf-8")
        for line, classes in _class_strings(text):
            for color in COLORED_TEXT:
                checks = [(name, alpha, raw, AA) for name, alpha, raw in _text_backgrounds(classes, color) if name in HOVER_FACES]
                checks += [(face, None, raw, floor) for face, floor, raw in _part_faces(classes, color)]
                for name, alpha, raw, floor in checks:
                    for theme, tok in toks.items():
                        if name not in tok:
                            continue
                        stacks = [[name]] if alpha is None else [[b, (name, alpha)] for b in ("bg", "panel", "panel2")]
                        worst = min(_ratio(_rgb(tok[color]), _surface(tok, st)) for st in stacks)
                        if worst < floor:
                            hits.append(f"{f.relative_to(SRC).as_posix()}:{line}  text-{color} + {raw} ({theme} {worst:.2f} < {floor})")
    assert not hits, "같은 요소에서 색 글자가 기준 미만 배경 위에 있다 — 그 면에서는 ink · mut 을 쓰거나 면을 바꾼다:\n  " + "\n  ".join(sorted(set(hits)))


def test_the_colored_text_scanner_catches_what_it_should():
    """자기 검증 - 배경 유틸과 공용 부품의 면을 다 읽고, 그 변형에서 글자색이 바뀌면 넘어간다. 밝은 판의 line2 위 err 는 실제로 AA 아래다"""
    assert [b[2] for b in _text_backgrounds("text-err hover:bg-line2", "err")] == ["hover:bg-line2"]
    assert _text_backgrounds("text-err hover:bg-line2 hover:text-ink", "err") == []
    assert [raw for _f, _l, raw in _part_faces("menu-item text-warn", "warn")] == ["menu-item (hover)"]
    assert _part_faces("icon-btn text-dim", "err") == []
    light = _tokens()["light"]
    assert _ratio(_rgb(light["err"]), _surface(light, ["line2"])) < AA


# ── ui-overhaul UI1 — 뜻을 실은 그래픽(엣지 · 에이전트 범주색)은 글자(4.5:1)가 아니라 3:1 이다(WCAG 1.4.11) ──
GRAPHIC = 3.0
GRAPHIC_SURFACES = ["bg", "panel", "panel2"]
AGENT_SERIES = [f"agent-{n}" for n in range(1, 9)]
# 범주색이 같아 보이면 안 되는 색 — 의미색 넷과 억양 · 파랑(`--color-chart-*` 의 규칙 그대로)
NOT_CATEGORICAL = ["ok", "err", "warn", "live", "acc", "blue"]


@pytest.mark.parametrize("theme", THEMES)
def test_the_edge_color_is_a_3_to_1_graphic_on_the_base_surfaces(theme):
    """캔버스 엣지 · 축소판 선 · 손잡이 테두리(`--color-edge`)는 bg · panel · panel2 위에서 3:1 이상이면서 `mut`(글자색, 8:1 남짓)보다 옅다.

    옛 엣지는 `mut` 을 써서 선이 굵고 짙어 보였다. 선 굵기를 1px 로 줄여도 3:1 을 못 지키면 선이 사라지므로 두 조건을 같이 못 박는다.
    """
    tok = _tokens()[theme]
    assert "edge" in tok, f"--color-edge 토큰이 없다({theme})"
    low = {s: round(_ratio(_rgb(tok["edge"]), _surface(tok, [s])), 2) for s in GRAPHIC_SURFACES
           if _ratio(_rgb(tok["edge"]), _surface(tok, [s])) < GRAPHIC}
    assert not low, f"{theme}: 엣지가 3:1 미만 — {low}"
    for s in GRAPHIC_SURFACES:
        assert _ratio(_rgb(tok["edge"]), _surface(tok, [s])) < _ratio(_rgb(tok["mut"]), _surface(tok, [s])),             f"{theme}: 엣지가 mut 보다 옅지 않다({s}) — 엣지가 다시 굵고 짙어 보인다"


@pytest.mark.parametrize("theme", THEMES)
def test_the_agent_palette_is_eight_distinct_colors_that_hold_3_to_1(theme):
    """에이전트 · 모델 범주색 여덟(`--color-agent-1` ~ `8`): 1 ~ 4 는 차트 범주색(`chart-1` ~ `4`)과 같은 값이고, 여덟 모두 서로 다르며,
    의미색 · 억양색과 값이 같지 않고, 기본 면 위에서 3:1 이다. 인접 쌍의 색각 이상 차이는 dataviz 검증기로 확인한 값만 둔다는 규칙이라
    기계가 잴 수 있는 것(대비 · 중복)만 여기서 잰다.
    """
    tok = _tokens()[theme]
    missing = [n for n in AGENT_SERIES if n not in tok]
    assert not missing, f"--color-{missing} 토큰이 없다({theme})"
    for n in range(1, 5):
        assert tok[f"agent-{n}"] == tok[f"chart-{n}"], f"{theme}: agent-{n} 이 chart-{n} 과 다르다"
    assert len({tok[n].lower() for n in AGENT_SERIES}) == len(AGENT_SERIES), f"{theme}: 같은 값이 겹친다"
    taken = {tok[n].lower() for n in NOT_CATEGORICAL}
    assert not [n for n in AGENT_SERIES if tok[n].lower() in taken], f"{theme}: 의미색 · 억양색과 같은 값이 있다"
    low = [(n, s, round(_ratio(_rgb(tok[n]), _surface(tok, [s])), 2)) for n in AGENT_SERIES for s in GRAPHIC_SURFACES
           if _ratio(_rgb(tok[n]), _surface(tok, [s])) < GRAPHIC]
    assert not low, f"{theme}: 3:1 미만 — {low}"


# 안내의 앞 아이콘(D723) - 색은 여기에만 있으므로 글이 아니어도 놓이는 면 위에서 3:1 이다
NOTICE_ICONS = {
    "dim": ".notice-icon { display: inline-flex; flex: none; align-items: center; height: var(--control-sm); color: var(--color-dim); }",
    "ok": '.notice[data-tone="ok"] > .notice-icon { color: var(--color-ok); }',
    "warn": '.notice[data-tone="warn"] > .notice-icon { color: var(--color-warn); }',
    "err": '.notice[data-tone="err"] > .notice-icon, .notice[data-tone="err"] .notice-title { color: var(--color-err); }',
}


@pytest.mark.parametrize("theme", THEMES)
def test_the_notice_icons_hold_3_to_1_on_their_surfaces(theme):
    tok = _tokens()[theme]
    css = (SRC / "index.css").read_text(encoding="utf-8")
    low = []
    for color, needle in NOTICE_ICONS.items():
        assert needle in css, f"index.css 에 `{needle}` 이 없다 — 표를 맞춰라"
        for base in ("panel", "panel2"):
            r = _ratio(_rgb(tok[color]), _surface(tok, [base]))
            if r < GRAPHIC:
                low.append(f"{color} icon on {base} = {r:.2f}")
    assert not low, f"{theme}: 안내 아이콘이 3:1 미만:\n  " + "\n  ".join(low)


# ── 키보드 포커스 링(D118 · D197) ── 전역 링은 층 밖의 `:where(...):focus-visible` 하나다(파랑 2px, 요소 바깥 +2px).
# 바깥 링은 컨트롤 둘레의 바탕 면(bg · panel · panel2) 위에 그려져 칠한 컨트롤(주 동작 단추 · 켜진 스위치)에서도 3:1 을 넘는다(WCAG 2.4.7 · 1.4.11).
# 스크롤 · 테두리 안쪽에 놓이는 `.menu-item` 등 잘리는 영역만 안쪽(-2px)으로 덮는다. 링이 안쪽(offset < 0)이면 컨트롤의 면 위에, 바깥이면 기본 면 위에 그려진다고 잰다
FILLED_CONTROLS = [
    # (선택자, 칠한 면 토큰들 - 쉼과 호버, 그 면을 칠하는 소스 조각). 주 동작 단추는 D742 부터 칠하지 않는다 - 그 링은 바탕 면 위의 전역 링이다
    (".switch", ["inv", "inv2"], ('.switch[aria-checked="true"] { background: var(--color-inv)',    # 켜진 스위치의 트랙 - 쉼 inv, 포인터 inv2(D748)
                                  '.switch[aria-checked="true"]:hover:not(:disabled, [aria-disabled="true"], [aria-busy="true"]) { background-color: var(--color-inv2); }')),
]


def _unlayered_head(css: str) -> str:
    """첫 `@layer components {` 앞 - 전역 링과, 그것을 이겨야 하는 컨트롤별 링이 사는 층 밖 자리"""
    head, sep, _ = css.partition("@layer components {")
    assert sep, "index.css 에 `@layer components {` 가 없다"
    return head


def _focus_ring(css: str, selector: str) -> tuple[str, float]:
    """그 컨트롤의 키보드 포커스 링 `(색 토큰, offset px)` - 층 밖의 전역 링에 층 밖의 `<선택자>:focus-visible` 규칙을 덮은 값"""
    head = _unlayered_head(css)
    ring = re.search(r":where\([^)]*\):focus-visible\s*\{([^}]*)\}", head)
    assert ring, "층 밖에 전역 키보드 포커스 링(:where(...):focus-visible)이 없다"
    color = re.search(r"outline:\s*2px solid var\(--color-([a-z0-9-]+)\)", ring.group(1)).group(1)
    offset = float(re.search(r"outline-offset:\s*(-?[\d.]+)px", ring.group(1)).group(1))
    own = re.search(re.escape(selector) + r":focus-visible\s*\{([^}]*)\}", head)
    if own:
        own_color = re.search(r"outline-color:\s*var\(--color-([a-z0-9-]+)\)", own.group(1))
        own_offset = re.search(r"outline-offset:\s*(-?[\d.]+)px", own.group(1))
        color = own_color.group(1) if own_color else color
        offset = float(own_offset.group(1)) if own_offset else offset
    return color, offset


def _ring_faces(fills: list[str], offset: float) -> list[str]:
    return fills if offset < 0 else GRAPHIC_SURFACES


@pytest.mark.parametrize("theme", THEMES)
def test_the_keyboard_focus_ring_stands_out_on_filled_controls(theme):
    """켜진 스위치(inv 면)에 키보드로 닿으면 링이 보인다 - 바깥 +2px 링이 바탕 면 위에서 3:1 이상이고, 잘리는 메뉴 줄의 안쪽 -2px 링도 panel2 위에서 3:1 이상이다.
    단추는 D742 부터 칠하지 않으므로 그 둘레의 전역 링은 이 표의 바탕 면(GRAPHIC_SURFACES) 위에 선다."""
    tok = _tokens()[theme]
    css = CSS.read_text(encoding="utf-8")
    low = []
    for selector, fills, needles in FILLED_CONTROLS:
        stale = [needle for needle in needles if needle not in css]
        assert not stale, f"표가 가리키는 면 조각이 없다(코드가 바뀌었다 - 표를 맞춰라): {stale}"
        ring, offset = _focus_ring(css, selector)
        assert offset > 0, f"{selector}:focus-visible 은 바깥 링(+2px)이어야 한다(지금 {offset:g}px)"
        for face in _ring_faces(fills, offset):
            r = _ratio(_rgb(tok[ring]), _rgb(tok[face]))
            if r < GRAPHIC:
                low.append(f"{selector}:focus-visible - {ring} ring on {face} = {r:.2f} (offset {offset:g}px)")
    menu_ring, menu_offset = _focus_ring(css, ".menu-item")
    assert menu_offset < 0, f".menu-item:focus-visible 은 잘리지 않게 안쪽(-2px) 링이어야 한다(지금 {menu_offset:g}px)"
    for face in ("panel", "panel2"):
        r = _ratio(_rgb(tok[menu_ring]), _rgb(tok[face]))
        if r < GRAPHIC:
            low.append(f".menu-item:focus-visible - {menu_ring} ring on {face} = {r:.2f} (offset {menu_offset:g}px)")
    assert not low, f"{theme}: 포커스 링이 3:1 미만:\n  " + "\n  ".join(low)


def test_an_inset_global_ring_alone_would_vanish_on_filled_controls():
    """자기 검증 - 전역 링을 안쪽(-2px)으로 되돌리고 컨트롤별 덮어쓰기가 없으면 위 시험이 빨갛다: 파란 링이 켜진 스위치(두 판의 inv 면) 위에서 3:1 아래로 묻힌다.
    이것이 전역 바깥 +2px 링이 필요한 까닭이다."""
    toks = _tokens()
    css = CSS.read_text(encoding="utf-8")
    inset = re.sub(
        r"(:where\([^)]*\):focus-visible\s*\{[^}]*outline-offset:\s*)[\d.]+px",
        r"\g<1>-2px",
        css,
        count=1,
    )
    for selector, fills, _ in FILLED_CONTROLS:
        ring, offset = _focus_ring(inset, selector)
        assert offset < 0, f"{selector}: 자기 검증 치환이 안쪽 링을 만들지 못했다"
        worst = min(_ratio(_rgb(toks[theme][ring]), _rgb(toks[theme][face])) for theme in THEMES for face in _ring_faces(fills, offset))
        assert worst < GRAPHIC, f"{selector}: 안쪽 파란 링만으로도 3:1 이다 - 자기 검증 전제를 다시 본다"


# ── app frame (AF2) — 레일의 그래픽(3:1)과 툴팁 둘째 줄 ──
# (1) 도는 호(components/RunningArc.jsx - D769): 짧은 호가 ink 이고 레일 면 · 본문 바탕 · 목록 줄의 면 위에 판 없이 선다. 글이 아니라 모양으로 말하는 그래픽이라 3:1 이다
ARC_FACES = ["sidebar", "bg", "panel", "panel2", "sidebar-sel"]
# (2) 고리의 호: 사용률 고리(SidebarUsage 의 RAIL_ARC_TONE - 무채색 ink, D712) · 계정 칸 고리(ARC_TONE)와 업데이트 진행 고리(UpdateBanner 의 호 ink)는 호가 트랙(`text-line2`)과 갈려야 남은 몫이 읽히고,
#     호가 놓이는 면(레일 면 - 쉼, panel2 - 호버 · 팝오버가 열림) 위에서도 읽혀야 한다. 트랙 자체(line2 대 면, 약 1.4:1)는 빈 몫이라 장식이다
RAIL_ARCS = ["ink", "warn", "err", "dim"]
RAIL_ARC_FACES = [["sidebar"], ["panel2"]]


@pytest.mark.parametrize("theme", THEMES)
def test_the_rail_graphics_hold_3_to_1(theme):
    tok = _tokens()[theme]
    arc = (SRC / "components" / "RunningArc.jsx").read_text(encoding="utf-8")
    assert 'stroke="var(--color-ink)"' in arc, "도는 호의 색이 ink 가 아니다 - 표를 맞춰라"
    usage = (SRC / "components" / "app" / "SidebarUsage.jsx").read_text(encoding="utf-8")
    update = (SRC / "components" / "app" / "UpdateBanner.jsx").read_text(encoding="utf-8")
    assert "{ normal: 'text-ink', warning: 'text-warn', critical: 'text-err', stale: 'text-dim' }" in usage, "계정 칸 고리의 호 색 표가 바뀌었다 - 표를 맞춰라"
    assert "const RAIL_ARC_TONE = { normal: 'text-ink', warning: 'text-ink', critical: 'text-err', stale: 'text-dim' }" in usage, "레일 사용률 고리의 호 색 표가 바뀌었다 - 표를 맞춰라"
    assert 'className="text-line2"' in usage and 'className="text-line2"' in update, "고리의 트랙이 text-line2 가 아니다 - 표를 맞춰라"
    assert 'className="text-ink transition-[stroke-dasharray]"' in update, "업데이트 진행 고리의 호가 text-ink 가 아니다 - 표를 맞춰라"
    low = []
    for face in ARC_FACES:
        r = _ratio(_rgb(tok["ink"]), _surface(tok, [face]))
        if r < GRAPHIC:
            low.append(f"running arc on {face} = {r:.2f}")
    for color in RAIL_ARCS:
        for base in (["line2"], *RAIL_ARC_FACES):
            r = _ratio(_rgb(tok[color]), _surface(tok, base))
            if r < GRAPHIC:
                low.append(f"{color} ring arc on {base[0]} = {r:.2f}")
    assert not low, f"{theme}: 레일 그래픽이 3:1 미만:\n  " + "\n  ".join(low)


@pytest.mark.parametrize("theme", THEMES)
def test_the_rail_tooltip_second_line_is_aa(theme):
    """툴팁 첫 줄은 COMBOS 의 `ink on panel` 행이 재고, 둘째 줄(`text-2xs font-normal text-mut`)은 panel 면 위의 mut 글자다 - 작은 글자라 AA 를 넘어야 한다.
    (D653 전에는 뒤집은 판 - ink 면 위의 panel 글자를 80% 로 비춘 색 - 이었다)"""
    tok = _tokens()[theme]
    card = (SRC / "components" / "app" / "RailTooltip.jsx").read_text(encoding="utf-8")
    assert "text-2xs font-normal text-mut" in card, "툴팁 둘째 줄의 글자색이 바뀌었다 - 이 테스트를 맞춰라"
    r = _ratio(_rgb(tok["mut"]), _rgb(tok["panel"]))
    assert r >= AA, f"{theme}: 레일 툴팁 둘째 줄 {r:.2f} < AA"


def test_the_new_color_tokens_are_emitted_even_when_nothing_uses_them_yet():
    """Tailwind 는 어디서도 쓰이지 않는 `@theme` 변수를 빌드에서 걷는다(2026-10-22 실측 - 밝은 판의 `--color-agent-1` 이 번들 CSS 에 없었다).
    엣지와 에이전트 범주색은 쓰는 화면이 뒤따르는 묶음에서 생기므로 밝은 판 값은 `@theme static` 블록에 있어야 한다 - 일반 `@theme` 에 두면 쓰는 첫
    화면이 밝은 판에서만 깨진다. 어두운 판 블록은 층 밖의 일반 CSS 라 늘 남는다."""
    css = CSS.read_text(encoding="utf-8")
    static = re.search(r"@theme\s+static\s*\{(.*?)\n\}", css, re.S)
    assert static, "index.css 에 `@theme static` 블록이 없다"
    names = set(re.findall(r"--color-([a-z0-9-]+):", static.group(1)))
    wanted = {"edge", *AGENT_SERIES}
    assert wanted <= names, f"`@theme static` 에 빠진 토큰: {sorted(wanted - names)}"
    plain = re.search(r"@theme\s*\{(.*?)\n\}", css, re.S).group(1)
    stray = [n for n in sorted(wanted) if f"--color-{n}:" in plain]
    assert not stray, f"일반 `@theme` 에 있으면 쓰이기 전까지 빌드에서 걷힌다: {stray}"


# ── 레일 팝오버 · 사용량 창의 유리 면(D576) ── 면은 `--color-glass` 를 `.rail-glass` 의 비율로 깔고 뒤를 흐린다. 뒤에 무엇이 비칠지 모르므로 가장
# 나쁜 두 경우 - 순검정(밝은 판의 터미널 위) · 순흰색(어두운 판의 밝은 그림 위) - 에 실제로 섞은 면에서 잰다. 흐림은 넓은 면의 색을 지우지 못하니 계산에서
# 덜어 주지 않는다. 면 위의 읽는 글자는 모두 AA 이고, 계정 메뉴 줄 위의 글자는 그 줄이 놓일 수 있는 상태(쉼 · 포인터와 키보드 포커스의 덧칠 · 열린 탭 줄의
# 덧칠)마다 AA 다 - 덧칠 값은 index.css 의 `--rail-menu-hover` · `--rail-menu-sel` 을 판마다 읽는다. 비율은 떠 있는 판의 시험과 같은 `_glass_alpha` 로 읽는다
# (같은 이름의 인자 없는 도우미를 따로 두면 모듈에서 뒤의 것이 앞의 것을 덮어 그쪽 시험이 TypeError 로 깨진다).
def _rail_glass_alpha() -> float:
    return _glass_alpha(CSS.read_text(encoding="utf-8"), "rail-glass", "glass")


def _over(top, base, alpha):
    return tuple(round(t * alpha + b * (1 - alpha)) for t, b in zip(top, base))


def _row_tints() -> dict[str, dict[str, tuple[tuple[int, int, int], float]]]:
    """판마다 메뉴 줄의 덧칠 `{'hover': (rgb, 알파), 'sel': (rgb, 알파)}` - 밝은 판은 `:root`, 어두운 판은 `:root[data-theme="dark"]` 블록에서 읽는다."""
    css = CSS.read_text(encoding="utf-8")
    blocks = {"light": re.search(r"\n:root\s*\{(.*?)\n\}", css, re.S), "dark": re.search(r':root\[data-theme="dark"\]\s*\{(.*?)\n\}', css, re.S)}
    out = {}
    for theme, block in blocks.items():
        assert block, f"index.css 의 {theme} 판 :root 블록을 못 찾았다"
        found = dict((name, ((int(r), int(g), int(b)), float(a))) for name, r, g, b, a in
                     re.findall(r"--rail-menu-(hover|sel):\s*rgb\((\d+) (\d+) (\d+) / ([\d.]+)\)", block.group(1)))
        assert set(found) == {"hover", "sel"}, f"{theme} 판의 --rail-menu-hover · --rail-menu-sel 을 못 찾았다"
        out[theme] = found
    return out


@pytest.mark.parametrize("theme", THEMES)
def test_the_segment_hover_face_keeps_ink_aa(theme):
    """D710 - 쉬는 세그먼트 칸에 포인터가 오면 틀(line2 40%) 위에 `--seg-hover` 덧칠이 선다. 그 덧칠은 색 토큰이 아니라 `rgb(R G B / A)` 라 COMBOS 가 셈하지 못한다 -
    판마다 첫 `:root` · 어두운 판 블록에서 읽어(메뉴 줄의 `_row_tints` 와 같은 자리) 칸의 글자(ink)를 페이지 · panel · panel2 위에서 잰다."""
    css = CSS.read_text(encoding="utf-8")
    block = re.search(r"\n:root\s*\{(.*?)\n\}", css, re.S) if theme == "light" else re.search(r':root\[data-theme="dark"\]\s*\{(.*?)\n\}', css, re.S)
    hover = re.search(r"--seg-hover:\s*rgb\((\d+) (\d+) (\d+) / ([\d.]+)\)", block.group(1))
    assert hover, f"{theme} 판의 --seg-hover 를 못 읽었다"
    assert ".seg-tab:not([aria-checked=\"true\"]):not([aria-pressed=\"true\"]):not(:disabled):hover { background-color: var(--seg-hover); }" in css, \
        "쉬는 세그먼트 칸의 포인터 면이 --seg-hover 가 아니다 - 이 시험의 면을 맞춰라"
    tok = _tokens()[theme]
    top, alpha = tuple(int(hover.group(i)) for i in (1, 2, 3)), float(hover.group(4))
    for base in ("bg", "panel", "panel2"):
        face = _over(top, _surface(tok, [base, ("line2", 0.40)]), alpha)
        r = _ratio(_rgb(tok["ink"]), face)
        assert r >= AA, f"{theme}: ink on the hovered segment over {base} = {r:.2f}"


# 계정 메뉴 줄 위에 실제로 서는 글자 - (줄 상태, 글자 토큰, 소스 조각, 어디). 줄 상태: `face` 쉼 · `hover` 포인터와 키보드 포커스 · `sel` 열린 탭(Runs ·
# Usage)의 줄. 줄에 새 글자색을 올리면 여기에 더한다 - 조각이 소스에서 사라지면 아래 시험이 빨갛다(표가 낡지 않게)
MENU = "features/profile/AccountMenu.jsx"
GLASS_ROW_TEXT = [
    ("face", "ink", "const ROW_IDLE = 'text-ink'", "menu row label"),
    ("hover", "ink", "const ROW_IDLE = 'text-ink'", "menu row label under the pointer or keyboard focus"),
    ("sel", "head", "const ROW_ON = 'text-head font-medium'", "open tab row label"),
    ("hover", "ink", 'data-count={count} className="text-2xs tabular-nums">', "Runs waiting count (takes the row color) under the pointer"),
    ("sel", "head", 'data-count={count} className="text-2xs tabular-nums">', "Runs waiting count (takes the row color) while Runs is open"),
    ("hover", "mut", 'font-sans text-xs text-mut">{shortcut.text}', "Settings shortcut"),
    ("hover", "mut", 'ml-auto text-2xs tabular-nums text-mut">{updateTag(s)}', "Update status"),
]
# 줄의 16px 그림은 이름 옆의 장식이라 글자가 아니라 그림 기준(3:1)이다
GLASS_ROW_GRAPHICS = [
    ("hover", "mut", '<item.icon size={16} className="shrink-0 text-mut" />', "row icon under the pointer"),
    ("sel", "mut", '<item.icon size={16} className="shrink-0 text-mut" />', "open tab row icon"),
]


def _row_ratio(theme: str, backdrop: tuple, state: str, text: str) -> float:
    tok = _tokens()[theme]
    face = _over(_rgb(tok["glass"]), backdrop, _rail_glass_alpha())
    if state != "face":
        color, alpha = _row_tints()[theme][state]
        face = _over(color, face, alpha)
    return _ratio(_rgb(tok[text]), face)


BACKDROPS = (("black", (0, 0, 0)), ("white", (255, 255, 255)))


@pytest.mark.parametrize("theme", THEMES)
def test_the_rail_glass_keeps_reading_text_aa_over_any_backdrop(theme):
    tok = _tokens()[theme]
    assert "glass" in tok, "유리 면 토큰이 @theme static 과 어두운 판에 없다"
    low = [f"{t} over {name} = {_row_ratio(theme, back, 'face', t):.2f}"
           for name, back in BACKDROPS for t in ("ink", "mut", "dim", "warn", "err") if _row_ratio(theme, back, "face", t) < AA]
    assert not low, f"{theme}: 유리 면(불투명도 {_rail_glass_alpha():.0%}) 위 AA 미만 — {low}"


@pytest.mark.parametrize("theme", THEMES)
def test_text_on_the_account_menu_rows_is_aa_in_every_row_state_over_any_backdrop(theme):
    source = (SRC / MENU).read_text(encoding="utf-8")
    missing = [snippet for _, _, snippet, _ in GLASS_ROW_TEXT + GLASS_ROW_GRAPHICS if snippet not in source]
    assert not missing, f"표의 소스 조각이 {MENU} 에 없다 - 줄의 글자색이 바뀌었으면 표를 고친다: {missing}"
    low = []
    for name, back in BACKDROPS:
        for state, text, _, where in GLASS_ROW_TEXT:
            r = _row_ratio(theme, back, state, text)
            if r < AA:
                low.append(f"{where}: {text} on {state} over {name} = {r:.2f}")
        for state, text, _, where in GLASS_ROW_GRAPHICS:
            r = _row_ratio(theme, back, state, text)
            if r < 3:
                low.append(f"{where}: {text} on {state} over {name} = {r:.2f} (graphic, 3:1)")
    assert not low, f"{theme}: 계정 메뉴 줄 위 대비 미만 — {low}"


def test_the_glass_checks_would_catch_a_thin_glass_or_a_colored_count():
    """자기 검증 - 옛 82% 유리였다면 면 시험이 빨갛다(밝은 판 err 3.5 · 어두운 판 dim 2.95). Runs 기다림 수가 색 글자(`text-err`)라면 밝은 판
    순검정 위 포인터 줄 4.10 · 열린 탭 줄 3.83 으로 줄 시험이 빨갛다. 이 사실이 바뀌면 두 시험의 최악 배경을 다시 볼 때다."""
    for theme, t, backdrop in (("light", "err", (0, 0, 0)), ("dark", "dim", (255, 255, 255))):
        tok = _tokens()[theme]
        assert _ratio(_rgb(tok[t]), _over(_rgb(tok["glass"]), backdrop, 0.82)) < AA, theme
    assert _row_ratio("light", (0, 0, 0), "hover", "err") < AA
    assert _row_ratio("light", (0, 0, 0), "sel", "err") < AA
    runs_mark = (SRC / MENU).read_text(encoding="utf-8").split("function RunsMark", 1)[1].split("\n}", 1)[0]
    assert not re.search(r"text-(err|ok|acc|live)\b", runs_mark), "Runs 줄의 기다림 수가 색 글자다 - 덧칠 줄 위에서 AA 아래다"


@pytest.mark.parametrize("theme", THEMES)
def test_account_keyboard_focus_contrasts_with_the_rail_and_hover(theme):
    """계정 얼굴의 포커스는 레일 면과 포인터가 함께 올라온 면에서 모두 구별된다."""
    css = CSS.read_text(encoding="utf-8")
    block = re.search(r"\n:root\s*\{(.*?)\n\}", css, re.S) if theme == "light" else re.search(r':root\[data-theme="dark"\]\s*\{(.*?)\n\}', css, re.S)
    hover = re.search(r"--rail-hover:\s*rgb\((\d+) (\d+) (\d+) / ([\d.]+)\)", block.group(1))
    assert hover and 0 < float(hover.group(4)) <= 0.1
    tok = _tokens()[theme]
    rail = _rgb(tok["sidebar"])
    tinted = _over(tuple(map(int, hover.groups()[:3])), rail, float(hover.group(4)))
    for face in (rail, tinted):
        assert _ratio(_rgb(tok["blue"]), face) >= 3, (theme, face)
