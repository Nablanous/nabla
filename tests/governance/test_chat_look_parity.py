"""Chat(채팅 엔진)과 Nabla 의 색 · 그림자가 두 판 모두 같은 값인가 (D698 - 설계 1.7).

엔진의 겉(`runtime/apps/web/src/nabla/nablaLook.css`)과 엔진의 테마 표(`runtime/packages/shared/src/themePalettes.ts` 의 `NABLA_THEME`)는 `frontend/src/index.css` 의
토큰 값을 옮겨 적는다. 옮겨 적은 벌은 아무도 대조하지 않으면 조용히 갈라진다. 이 시험이 그 대조다.

1. 엔진 변수 -> Nabla 토큰의 짝(설계 1.1 의 표)이 밝은 판 · 어두운 판에서 같은 색이다. Nabla 의 토큰은 `test_contrast_tokens._tokens` 와 같은 읽기로 읽는다.
2. 그림자 넷(`popover` · `modal` · `raised` · 스위치 손잡이 `knob`, D748)이 같은 글이다 - 빈칸과 소수의 끝 0(`0.10` 과 `0.1`)은 가리지 않고, 어두운 판의 `var(--color-*)` 는 그 판의 값으로 푼다.
3. `NABLA_THEME` 의 밝은 색과 `variants.dark` 도 같은 짝을 잰다. 그 파일이나 그 상수가 옮겨 가면 까닭을 말하고 건너뛴다.
"""
from __future__ import annotations

import re

import pytest

from _paths import REPO_ROOT
from .test_contrast_tokens import _tokens

LOOK = REPO_ROOT / "runtime" / "apps" / "web" / "src" / "nabla" / "nablaLook.css"
PALETTES = REPO_ROOT / "runtime" / "packages" / "shared" / "src" / "themePalettes.ts"
INDEX = REPO_ROOT / "frontend" / "src" / "index.css"

# 엔진의 CSS 변수 -> Nabla 의 `--color-*` 토큰(설계 1.1)
LOOK_PAIRS = {
    "background": "bg", "card": "panel", "popover": "panel", "muted": "panel2",
    "accent": "hover",
    "border": "line", "input": "line2", "nabla-line3": "line3", "nabla-edge": "edge",
    "foreground": "ink", "secondary-label": "mut", "muted-foreground": "dim", "placeholder": "dim", "nabla-head": "head",
    "primary": "inv", "message-action": "inv", "message-action-hover": "inv2", "primary-foreground": "on-inv",
    "ring": "blue", "nabla-acc": "acc", "nabla-acc2": "acc2",
    "success": "ok", "error": "err", "warning": "warn", "nabla-live": "live",
    "code-background": "field", "sidebar": "sidebar",
    "sidebar-row-active": "sidebar-sel", "sidebar-row-selected": "sidebar-sel", "sidebar-row-hover": "sidebar-hover",
}
# 그림자 - 떠 있는 판 둘 · 결정을 기다리는 카드 · 스위치 손잡이(D748)
SHADOWS = ("shadow-popover", "shadow-modal", "shadow-raised", "shadow-knob")
# 단추의 덧칠(D742) - 엔진 변수 -> Nabla 의 `:root` 변수. 툴바 단추는 쉴 때 면이 없고(`--toolbar-control: transparent`) 포인터의 면은 단추 덧칠이다
WASH_PAIRS = {"nabla-btn-hover": "btn-hover", "nabla-btn-on": "btn-on", "nabla-btn-press": "btn-press", "toolbar-control-hover": "btn-hover"}
# `NABLA_THEME` 의 색 이름 -> Nabla 의 `--color-*` 토큰
THEME_PAIRS = {
    "canvas": "bg", "surface": "panel", "muted": "panel2", "accentSurface": "hover", "toolbarControlHover": "hover",
    "border": "line", "input": "line2", "text": "ink", "secondaryLabel": "mut", "textMuted": "dim", "mutedForeground": "dim",
    "placeholder": "dim", "iconMuted": "dim", "focus": "blue", "accent": "acc",
    "messageAction": "inv", "messageActionHover": "inv2", "messageActionForeground": "on-inv",
    "error": "err", "warning": "warn", "codeBackground": "field", "sidebar": "sidebar",
    "sidebarRowHover": "sidebar-hover", "sidebarRowActive": "sidebar-sel", "sidebarRowSelected": "sidebar-sel",
}
DECL = re.compile(r"--([a-z0-9-]+):\s*([^;]+);", re.S)


def _block(css: str, selector: str) -> str:
    """`selector` 로 시작하는 규칙의 몸통(첫 `{` 부터 줄 맨 앞의 `}` 까지)."""
    i = css.index(selector)
    start = css.index("{", i)
    return css[start + 1:css.index("\n}", start)]


def _look() -> dict[str, dict[str, str]]:
    css = LOOK.read_text(encoding="utf-8")
    light = dict(DECL.findall(_block(css, ':root[data-nabla-look]:not([data-theme="dark"]),')))
    dark = dict(DECL.findall(_block(css, ':root[data-nabla-look][data-theme="dark"],')))
    assert light and dark, "nablaLook.css 의 밝은 판 · 어두운 판 블록을 못 찾았다"
    return {"light": light, "dark": dark}


def _nabla_declarations() -> dict[str, dict[str, str]]:
    """Nabla 의 모든 변수 - 밝은 판은 `@theme` · `@theme static` · 맨 바깥 `:root` 블록, 어두운 판은 그 위에 `:root[data-theme="dark"]` 블록 전부를 차례로 덮는다."""
    css = re.sub(r"/\*.*?\*/", "", INDEX.read_text(encoding="utf-8"), flags=re.S)
    light: dict[str, str] = {}
    for body in re.findall(r"^(?:@theme(?:\s+static)?|:root)\s*\{(.*?)\n\}", css, re.S | re.M):
        light.update(DECL.findall(body))
    dark = dict(light)
    for body in re.findall(r'^:root\[data-theme="dark"\]\s*\{(.*?)\n\}', css, re.S | re.M):
        dark.update(DECL.findall(body))
    return {"light": light, "dark": dark}


def _normal(value: str, scope: dict[str, str]) -> str:
    value = re.sub(r"var\(--([a-z0-9-]+)\)", lambda m: scope.get(m.group(1), m.group(0)), value)
    value = re.sub(r"(?<![\w#.])(\d*\.\d+)", lambda m: format(float(m.group(1)), "g"), value)
    return re.sub(r"\s+", " ", value).strip().lower()


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_chat_engine_colors_are_nabla_tokens(theme):
    look = _look()[theme]
    tok = _tokens()[theme]
    missing = sorted(name for name in LOOK_PAIRS if name not in look)
    assert not missing, f"{theme}: nablaLook.css 에 없는 엔진 변수 - {missing}"
    off = [f"--{name} = {look[name].strip()} but --color-{token} = {tok.get(token)}"
           for name, token in LOOK_PAIRS.items() if look[name].strip().lower() != str(tok.get(token, "")).lower()]
    assert not off, f"{theme}: Chat 과 Nabla 의 색이 갈렸다(둘 중 하나만 고쳤다):\n  " + "\n  ".join(off)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_shadows_match(theme):
    look = _look()[theme]
    nabla = _nabla_declarations()[theme]
    off = []
    for name in SHADOWS:
        assert name in look and name in nabla, f"{theme}: --{name} 이 한쪽에 없다"
        engine, ours = _normal(look[name], look), _normal(nabla[name], nabla)
        if engine != ours:
            off.append(f"--{name}\n    engine: {engine}\n    nabla:  {ours}")
    assert not off, f"{theme}: 그림자가 갈렸다:\n  " + "\n  ".join(off)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_button_wash_matches(theme):
    """D742 - Chat 의 단추 덧칠과 툴바 단추의 포인터 면이 Nabla 의 단추 덧칠과 같은 글이고, 툴바 단추는 쉴 때 면이 없다."""
    look = _look()[theme]
    nabla = _nabla_declarations()[theme]
    assert look.get("toolbar-control", "").strip() == "transparent", f"{theme}: Chat 툴바 단추가 쉴 때 면을 칠한다: {look.get('toolbar-control')}"
    off = []
    for engine_name, ours in WASH_PAIRS.items():
        assert engine_name in look and ours in nabla, f"{theme}: --{engine_name} 또는 --{ours} 가 없다"
        if _normal(look[engine_name], look) != _normal(nabla[ours], nabla):
            off.append(f"--{engine_name} = {look[engine_name].strip()} but --{ours} = {nabla[ours].strip()}")
    assert not off, f"{theme}: 단추 덧칠이 갈렸다:\n  " + "\n  ".join(off)


def test_the_shadow_normalizer_only_forgives_spelling():
    scope = {"color-line2": "#2a2a2f"}
    assert _normal("0 0 0 1px var(--color-line2),\n  0 8px rgb(0 0 0 / 0.10)", scope) == _normal("0 0 0 1px #2a2a2f, 0 8px rgb(0 0 0 / 0.1)", scope)
    assert _normal("0 0 0 0.5px rgb(0 0 0 / 0.1)", {}) != _normal("0 0 0 1px rgb(0 0 0 / 0.1)", {})


def _theme_colors() -> dict[str, dict[str, str]]:
    if not PALETTES.is_file():
        pytest.fail(f"{PALETTES.relative_to(REPO_ROOT)} 이 없다 - 엔진의 테마 표가 옮겨 갔으면 이 시험의 경로를 맞춘다")
    text = PALETTES.read_text(encoding="utf-8")
    start = text.find("export const NABLA_THEME")
    if start < 0:
        pytest.fail("themePalettes.ts 에 NABLA_THEME 이 없다 - 상수가 옮겨 갔으면 이 시험의 경로를 맞춘다")
    body = text[start:text.index("\n};", start)]
    split = body.index("variants:")
    pair = re.compile(r'(\w+):\s*"(#[0-9a-fA-F]{6})"')
    return {"light": dict(pair.findall(body[:split])), "dark": dict(pair.findall(body[split:]))}


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_engine_theme_table_matches_nabla_tokens(theme):
    colors = _theme_colors()[theme]
    tok = _tokens()[theme]
    missing = sorted(name for name in THEME_PAIRS if name not in colors)
    assert not missing, f"{theme}: NABLA_THEME 에 없는 색 - {missing}"
    off = [f"{name} = {colors[name]} but --color-{token} = {tok.get(token)}"
           for name, token in THEME_PAIRS.items() if colors[name].lower() != str(tok.get(token, "")).lower()]
    assert not off, f"{theme}: NABLA_THEME 과 Nabla 의 색이 갈렸다:\n  " + "\n  ".join(off)
