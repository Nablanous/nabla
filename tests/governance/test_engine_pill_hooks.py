"""채팅 엔진 쪽의 알약 없음(D710 8) - 포크의 결 층이 고르는 표지가 엔진 웹의 실제 컴포넌트에 달려 있는가.

`runtime/apps/web/src/nabla/nablaLook.css` 의 "No pill shapes" 묶음은 `:root[data-nabla-look]` 아래에서 상류가 그리는 알약에 크기의 모서리를 준다. 고르는 길은
상류의 data 속성(`data-scroll-to-end` 따위)이거나 포크가 상류 파일에 단 짧은 표지(`data-nabla-*`, `runtime/FORK_PATCHES.md` 의 줄)다. 브라우저 시험
(`nablaLook.browser.test.tsx`)의 몇 경우는 표지를 단 대역 요소를 그리므로, 실제 컴포넌트가 표지를 잃어도 초록으로 남는다 - 이 시험이 그 자리를 잡는다:
묶음이 고르는 표지마다 그것을 다는 엔진 웹 소스(시험 · 포크의 `src/nabla/` 밖의 컴포넌트)가 하나 이상 있어야 한다. 상류가 속성 이름을 바꾸면 여기가 빨갛다.
"""
from __future__ import annotations

import re

from _paths import REPO_ROOT

WEB = REPO_ROOT / "runtime" / "apps" / "web" / "src"
LOOK = WEB / "nabla" / "nablaLook.css"
# 묶음이 고르지만 컴포넌트의 표지가 아닌 것 - 결 층의 문(`data-nabla-look`)과 UI 키트의 칸 이름(`data-slot`, 키트가 늘 단다)
NOT_HOOKS = {"data-nabla-look", "data-slot"}
HEAD = "/* No pill shapes (Nabla D710)."
# 스위치 절(D748) - 키트의 알약 스위치에 Nabla 스위치의 면을 준다. 메뉴의 스위치 표시는 포크의 표지(`data-nabla-switch`)로 고른다
SWITCHES = "/* Switches (Nabla D748)."
# 묶음의 끝 - 빈 줄 뒤의 다음 절 주석(묶음 안의 주석은 빈 줄 없이 규칙 사이에 선다)
NEXT_SECTION = re.compile(r"\n[ \t]*\n/\* ")


def _block_of(css: str, head: str = HEAD) -> str:
    start = css.index(head)
    after = NEXT_SECTION.search(css, start)
    return css[start:after.start()] if after else css[start:]


def _hooks(block: str) -> set[str]:
    return set(re.findall(r"\[(data-[a-z-]+)", block)) - NOT_HOOKS


def _component_texts() -> list[tuple[str, str]]:
    """포크의 결 층(`src/nabla/`)과 시험 파일을 뺀 엔진 웹 소스(.ts · .tsx)를 한 번만 읽는다."""
    sources: list[tuple[str, str]] = []
    for path in WEB.rglob("*"):
        if path.suffix not in {".ts", ".tsx"}:
            continue
        rel = path.relative_to(WEB).as_posix()
        if rel.startswith("nabla/") or ".test." in rel:
            continue
        sources.append((rel, path.read_text(encoding="utf-8", errors="replace")))
    return sources


def _carried(hook: str, sources: list[tuple[str, str]] | None = None) -> list[str]:
    """그 표지를 다는 엔진 웹 소스(.ts · .tsx) - 포크의 결 층(`src/nabla/`)과 시험 파일은 빼고 센다"""
    return [rel for rel, text in (sources if sources is not None else _component_texts()) if hook in text]


def test_every_no_pill_hook_is_carried_by_a_real_engine_component():
    hooks = _hooks(_block_of(LOOK.read_text(encoding="utf-8")))
    assert len(hooks) >= 20, f"알약 없음 묶음에서 표지를 {len(hooks)}개만 읽었다 - 묶음을 끝까지 못 읽고 있다: {sorted(hooks)}"
    sources = _component_texts()
    lost = sorted(hook for hook in hooks if not _carried(hook, sources))
    assert not lost, ("결 층이 고르는 표지를 다는 엔진 컴포넌트가 없다 - 상류가 속성을 바꿨거나 포크의 표지가 빠졌다. 그 컴포넌트에 표지를 다시 달고 "
                      f"runtime/FORK_PATCHES.md 의 줄을 맞춘다: {lost}")


def test_every_switch_fork_hook_is_carried_by_a_real_engine_component():
    """D748 - 스위치 절이 고르는 포크 표지(`data-nabla-*` - 메뉴의 스위치 표시)도 실제 컴포넌트에 달려 있다. 키트의 상태 속성(`data-checked` 따위)은 base-ui 가 단다"""
    block = _block_of(LOOK.read_text(encoding="utf-8"), SWITCHES)
    hooks = {hook for hook in _hooks(block) if hook.startswith("data-nabla-")}
    assert "data-nabla-switch" in hooks, f"스위치 절이 메뉴의 스위치 표시를 고르지 않는다: {sorted(hooks)}"
    sources = _component_texts()
    lost = sorted(hook for hook in hooks if not _carried(hook, sources))
    assert not lost, f"스위치 절이 고르는 표지를 다는 엔진 컴포넌트가 없다 - 표지를 다시 달고 runtime/FORK_PATCHES.md 의 줄을 맞춘다: {lost}"


def test_the_hook_reader_sees_the_whole_block_and_skips_the_gate():
    """자기 검증 - 묶음 안의 주석은 넘어가고 빈 줄 뒤의 다음 절 주석에서 끊으며, 결 층의 문과 키트의 칸 이름은 표지로 세지 않는다"""
    planted = (HEAD + " x */\n:root[data-nabla-look] [data-slot=\"badge\"], [data-nabla-chip] { border-radius: 4px; }\n"
               "/* inner note */\n[data-scroll-to-end] { border-radius: 8px; }\n\n/* next section */\n[data-other] {}")
    assert _hooks(_block_of(planted)) == {"data-nabla-chip", "data-scroll-to-end"}
