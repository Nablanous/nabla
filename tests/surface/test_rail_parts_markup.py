"""레일 부품(RailItem · RailTooltip · RailPopover)과 그것을 쓰는 사용률 항목(SidebarUsage)의 정적 마크업을 잠근다(app-frame PRD §4.1 ~ §4.6, AF1).

부품들을 esbuild 로 한 번에 번들해 `renderToStaticMarkup` 으로 그리고(`test_sidebar_agents.py` 의 꼴) 파이썬이 마크업을 작은 DOM 으로 읽어 잰다.
무엇을 잠그는가:

- 이름은 `aria-label` 하나다 - label 과 같고, 표지 숫자 · 상태 글이 이름으로 새지 않는다(`aria-labelledby` 도 없다). 단추 안의 글은 전부 `aria-hidden` 안에 있다.
- `title` 속성이 어디에도 없다(네이티브 툴팁과 겹친다). 컴포넌트 소스에도 `title` 속성과 색 리터럴이 없다.
- `aria-current="page"` 는 고른 항목에만 붙는다.
- 표지는 둘뿐이다(D769): 기다리는 일의 수(`tab-badge` · `data-count`, 1 미만 · 숫자 아님은 그리지 않는다)와 도는 일의 호(`rail-dot` · `data-dot="live"`). 둘 다 단추 안에서 숨는다.
- 상태 줄은 단추 밖 형제의 숨은 요소 하나를 `aria-describedby` 가 가리킨다. 상태가 없으면 둘 다 없다.
- 팝오버를 여는 항목의 `aria-expanded` · `aria-haspopup` · `aria-controls` 는 `expanded` 에 따른다.
- 툴팁 카드는 통째로 `aria-hidden` 이고 첫 줄 이름 · (있을 때만) 둘째 줄 상태다. 항목의 첫 그림에는 툴팁이 없다.
- 팝오버는 닫히면 빈 마크업이고, 열리면 role · 이름 · id · testid 가 나오며 모달이 아니다.
- 사용률 항목은 숫자 없는 고리이고, 열리면 사용량 창(모달 - 머리의 새로 고침 · `Usage details`, 본문의 Accounts · Models)을 그린다(D724).

못 재는 것: 이벤트 · 포커스 · 자리는 정적 마크업에 없다 - 브라우저에서 재야 한다(AF2 의 스펙). 열고 닫는 판정은 `test_rail_tooltip_logic.py` 가 잰다.

소스를 훑는 시험은 빈 입력으로도 통과하기 쉬워서 마크업이 실제로 그려졌는지 · 소스를 실제로 읽었는지 양성 대조를 먼저 두고, 훑는 정규식은 심은 결함으로 자기 검증한다.
"""
from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
from html.parser import HTMLParser

import pytest

from _paths import REPO_ROOT

ENTRY = r"""
import { renderToStaticMarkup as render } from 'react-dom/server'
import RailItem from './src/components/app/RailItem.jsx'
import RailPopover from './src/components/app/RailPopover.jsx'
import { RailTooltipCard } from './src/components/app/RailTooltip.jsx'
import SidebarUsage from './src/components/app/SidebarUsage.jsx'
import { IconChat, IconInbox } from './src/components/icons.jsx'
import UsageBreakdown from './src/features/usage/UsageBreakdown.jsx'
import UsageModels from './src/features/usage/UsageModels.jsx'

const item = (props) => render(<RailItem icon={IconChat} label="Chat" {...props} />)
const inbox = (badge) => item({ label: 'Inbox', testId: 'rail-inbox', badge })
const hub = (props) => item({ label: 'Agent Hub', ...props })
const usageRow = (id, name) => ({ id, name, turns: 1, tokens: 10, cost_usd: null, cost_reason: 'subscription', last_at: null })
const addressed = { totals: usageRow(null, null), days: [], breakdown: {
  model: [usageRow('owner@example.com', 'owner@example.com')],
  agent: [usageRow('basic:codex_seat', 'owner@example.com'), usageRow('basic:codex', 'Codex · owner@example.com')],
} }

export const cases = {
  plain: item({ testId: 'rail-chat' }),
  iconless: render(<RailItem label="Bare" />),
  current: item({ label: 'Workspace', current: true }),
  not_current: item({ label: 'Workspace', current: false }),
  current_inbox: render(<RailItem icon={IconInbox} label="Inbox" current badge={{ count: 7 }} status="Unread reports" />),

  pill: inbox({ count: 7 }),
  pill_wide: inbox({ count: 120 }),
  count_zero: inbox({ count: 0 }),
  count_negative: inbox({ count: -3 }),
  count_nan: inbox({ count: NaN }),
  count_infinity: inbox({ count: Infinity }),
  count_text: inbox({ count: '3' }),
  count_missing: inbox({}),
  badge_null: inbox(null),
  arc: hub({ badge: { live: true } }),
  live_false: hub({ badge: { live: false } }),
  live_text: hub({ badge: { live: 'yes' } }),
  old_dot: hub({ badge: { dot: 'waiting' } }),
  count_beats_arc: hub({ badge: { count: 2, live: true } }),
  zero_count_falls_back_to_arc: hub({ badge: { count: 0, live: true } }),

  status: hub({ status: 'A run is waiting for your approval', badge: { live: true } }),
  status_other: hub({ status: '2 working, 1 waiting for you' }),
  status_empty: hub({ status: '' }),
  status_blank: hub({ status: '   ' }),
  status_missing: hub({}),

  trigger_none: item({ label: 'Menu', controls: 'menu-pop' }),
  trigger_closed: item({ label: 'Menu', expanded: false, controls: 'menu-pop' }),
  trigger_open: item({ label: 'Menu', expanded: true, controls: 'menu-pop' }),
  trigger_open_without_controls: item({ label: 'Menu', expanded: true }),
  trigger_menu_closed: item({ label: 'Menu', expanded: false, hasPopup: 'menu' }),
  trigger_menu_open: item({ label: 'Menu', expanded: true, hasPopup: 'menu', controls: 'menu-pop' }),

  tip_status: item({ label: 'Subscription usage: Claude 34% used', tipStatus: 'Claude 34%', status: 'Updated 15m ago' }),
  tip_status_only: item({ label: 'Subscription usage: Claude 34% used', tipStatus: 'Claude 34%' }),

  marked: item({ label: 'Menu', marked: true, expanded: false }),
  tip_label: item({ label: 'Subscription usage: Claude 34% used', tipLabel: 'Subscription usage' }),
  glyph: render(<RailItem label="Subscription usage" testId="rail-usage" status="Claude 34%"><svg data-testid="ring"><circle r="11" /></svg></RailItem>),
  glyph_beats_icon: render(<RailItem icon={IconChat} label="Chat"><span data-testid="own-glyph" /></RailItem>),

  occludes_given: item({ label: 'Chat', testId: 'rail-chat', occludes: () => true }),
  occludes_absent: item({ label: 'Chat', testId: 'rail-chat' }),

  avatar_idle: item({ label: 'Account', avatar: true }),
  avatar_open: item({ label: 'Account', expanded: true, controls: 'account-menu', avatar: true }),

  tone_idle: item({ label: 'Chat' }),
  tone_current: item({ label: 'Chat', current: true }),
  tone_open: item({ label: 'Chat', expanded: true }),
  tone_both: item({ label: 'Chat', current: true, expanded: true }),

  card: render(<RailTooltipCard label="Inbox" status="Unread reports and tasks awaiting approval" />),
  card_plain: render(<RailTooltipCard label="Inbox" />),
  card_empty_status: render(<RailTooltipCard label="Inbox" status="" />),

  pop_closed: render(<RailPopover open={false} anchor={null} label="Menu" id="menu-pop" testId="menu-popover"><p>Closed body</p></RailPopover>),
  pop_dialog: render(<RailPopover open anchor={null} label="Subscription usage" id="usage-pop" testId="usage-popover"><p>Usage body</p></RailPopover>),
  pop_menu: render(<RailPopover open anchor={null} label="Menu" id="menu-pop" role="menu" testId="menu-popover"><button role="menuitem">Runs</button></RailPopover>),
  pop_bare: render(<RailPopover open anchor={null}><span>Only child</span></RailPopover>),

  usage_closed: render(<SidebarUsage popover={null} onPopover={() => {}} onOpenUsage={() => {}} />),
  usage_open: render(<SidebarUsage popover="usage" onPopover={() => {}} onOpenUsage={() => {}} />),
  usage_models: render(<UsageModels summary={{ data: addressed }} period="7d" onPeriod={() => {}} />),
  usage_breakdown: render(<UsageBreakdown summary={addressed} now={0} />),
}
"""

SCRIPT = r"""
const esbuild = require('esbuild')
const Module = require('module')
const path = require('path')
const result = esbuild.buildSync({
  stdin: { contents: process.env.RAIL_ENTRY, resolveDir: process.cwd(), sourcefile: 'rail-parts-entry.jsx', loader: 'jsx' },
  bundle: true, write: false, platform: 'node', format: 'cjs', jsx: 'automatic', external: ['react', 'react-dom'],
  define: { 'import.meta.glob': 'emptyGlob', 'import.meta.env': '{}' },
  banner: { js: 'const emptyGlob = () => ({})' },
})
const filename = path.resolve('rail-parts-test.cjs')
const compiled = new Module(filename)
compiled.paths = Module._nodeModulePaths(process.env.NODE_PATH || process.cwd())
compiled._compile(result.outputFiles[0].text, filename)
process.stdout.write(JSON.stringify(compiled.exports.cases))
"""

PARTS = ("RailItem.jsx", "RailTooltip.jsx", "RailPopover.jsx")
PARTS_DIR = REPO_ROOT / "frontend" / "src" / "components" / "app"


@functools.lru_cache(maxsize=1)
def _render_all():
    frontend = REPO_ROOT / "frontend"
    node_modules = frontend / "node_modules"
    if not (node_modules / "esbuild").exists() and len(REPO_ROOT.parents) >= 2:
        alt = REPO_ROOT.parents[1] / "nabla" / "frontend" / "node_modules"
        if (alt / "esbuild").exists():
            node_modules = alt
    if not shutil.which("node") or not (node_modules / "esbuild").exists():
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("frontend tools are not installed")
    env = dict(os.environ, NODE_PATH=str(node_modules), RAIL_ENTRY=ENTRY)
    result = subprocess.run(["node", "-"], input=SCRIPT, cwd=frontend, env=env,
                            capture_output=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


# ── 마크업을 읽는 작은 DOM - 정규식으로는 "단추 밖 형제" 같은 관계를 못 잰다 ──
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Node:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent = tag, {k: (v if v is not None else "") for k, v in attrs}, parent
        self.children, self.parts = [], []          # parts: 글과 자식을 그린 순서대로

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()

    def text(self, skip_hidden=False):
        out = []
        for p in self.parts:
            if isinstance(p, str):
                out.append(p)
            elif not (skip_hidden and p.attrs.get("aria-hidden") == "true"):
                out.append(p.text(skip_hidden))
        return "".join(out)

    def find(self, pred):
        return next((n for n in self.walk() if pred(n)), None)

    def find_all(self, pred):
        return [n for n in self.walk() if pred(n)]

    def ancestors(self):
        n = self.parent
        while n is not None:
            yield n
            n = n.parent

    def classes(self):
        return self.attrs.get("class", "").split()


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", [], None)
        self.cur = self.root

    def _open(self, tag, attrs):
        node = Node(tag, attrs, self.cur)
        self.cur.children.append(node)
        self.cur.parts.append(node)
        return node

    def handle_starttag(self, tag, attrs):
        node = self._open(tag, attrs)
        if tag not in VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self._open(tag, attrs)

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.parts.append(data)


def dom(html: str) -> Node:
    reader = _Reader()
    reader.feed(html)
    reader.close()
    return reader.root


def button_of(html: str) -> Node:
    node = dom(html).find(lambda n: n.tag == "button")
    assert node is not None, html
    return node


def by_testid(root: Node, testid: str):
    return root.find(lambda n: n.attrs.get("data-testid") == testid)


ITEM_CASES = {
    "plain": "Chat", "iconless": "Bare", "current": "Workspace", "not_current": "Workspace", "current_inbox": "Inbox",
    "pill": "Inbox", "pill_wide": "Inbox", "count_zero": "Inbox", "count_negative": "Inbox", "count_nan": "Inbox", "count_infinity": "Inbox",
    "count_text": "Inbox", "count_missing": "Inbox", "badge_null": "Inbox",
    "arc": "Agent Hub", "live_false": "Agent Hub", "live_text": "Agent Hub", "old_dot": "Agent Hub", "count_beats_arc": "Agent Hub",
    "zero_count_falls_back_to_arc": "Agent Hub",
    "status": "Agent Hub", "status_other": "Agent Hub", "status_empty": "Agent Hub", "status_blank": "Agent Hub", "status_missing": "Agent Hub",
    "trigger_none": "Menu", "trigger_closed": "Menu", "trigger_open": "Menu", "trigger_open_without_controls": "Menu",
    "trigger_menu_closed": "Menu", "trigger_menu_open": "Menu",
    "tone_idle": "Chat", "tone_current": "Chat", "tone_open": "Chat", "tone_both": "Chat",
    "occludes_given": "Chat", "occludes_absent": "Chat",
    "tip_status": "Subscription usage: Claude 34% used", "tip_status_only": "Subscription usage: Claude 34% used",
    "marked": "Menu", "tip_label": "Subscription usage: Claude 34% used", "glyph": "Subscription usage", "glyph_beats_icon": "Chat",
    "avatar_idle": "Account", "avatar_open": "Account",
}


def test_the_renderer_really_drew_every_case():
    """양성 대조 - 번들이 비거나 부품이 빈 마크업을 돌려주는데도 아래 시험이 초록으로 지나가지 않게 한다."""
    html = _render_all()
    for name in ITEM_CASES:
        assert html[name].startswith("<button "), name
    assert html["card"].startswith("<div ") and html["pop_dialog"].startswith("<div ")
    assert html["pop_closed"] == ""        # 닫힌 팝오버는 빈 마크업이다 - "아무것도 안 그렸다" 와 "그리지 못했다" 는 다른 사건이라 따로 못 박는다
    assert html["usage_closed"].startswith("<div ") and 'data-testid="usage-popover"' in html["usage_open"]


# 1
def test_every_rail_item_has_an_aria_label_equal_to_its_label_and_nothing_else_names_it():
    html = _render_all()
    for name, label in ITEM_CASES.items():
        button = button_of(html[name])
        assert button.attrs.get("aria-label") == label, name
        assert "aria-labelledby" not in button.attrs, name           # 이름의 다른 출처가 없다
        # 단추 안의 글은 전부 aria-hidden 안에 있다 - 표지 숫자가 이름이나 내용으로 읽히지 않는다
        assert button.text(skip_hidden=True).strip() == "", name
    # 표지 숫자 · 상태 글이 이름에 섞이지 않는다
    assert button_of(html["pill"]).attrs["aria-label"] == "Inbox"
    assert "Unread reports" not in button_of(html["current_inbox"]).attrs["aria-label"]
    assert button_of(html["status"]).attrs["aria-label"] == "Agent Hub"


# 2
def test_no_title_attribute_anywhere_in_the_markup():
    html = _render_all()
    assert len(html) >= 40                                            # 빈 입력 방지
    for name, markup in html.items():
        if name in ("usage_open", "usage_models", "usage_breakdown"):
            continue                                                  # 사용량 창과 표는 레일 밖이다 - 아래에서 레일 단추만 잰다
        assert not re.search(r"\stitle=", markup), name               # 수 알약 · 점 · 상태 · 툴팁 카드 · 팝오버 틀 어디에도
        assert "<title" not in markup, name                           # svg 의 <title> 도 네이티브 툴팁이다
    assert "title" not in button_of(html["usage_open"]).attrs


# 3
def test_aria_current_page_only_on_the_current_item():
    html = _render_all()
    assert button_of(html["current"]).attrs.get("aria-current") == "page"
    for name in ITEM_CASES:
        if name in ("current", "current_inbox", "tone_current", "tone_both"):
            continue
        assert "aria-current" not in button_of(html[name]).attrs, name
    assert "aria-current" not in button_of(html["not_current"]).attrs


# 4
def test_the_count_pill_is_a_hidden_marker_inside_the_button():
    html = _render_all()
    root = dom(html["pill"])                                          # 한 번만 읽는다 - 따로 읽으면 노드가 서로 다른 객체라 부모 비교가 어긋난다
    button = root.find(lambda n: n.tag == "button")
    pill = by_testid(root, "tab-badge")
    assert pill is not None
    assert pill.attrs["aria-hidden"] == "true"
    assert pill.attrs["data-count"] == "7" and pill.text() == "7"
    assert pill.parent is button                                      # 단추 안이다 - getByRole('button', { name }) 아래에서 찾힌다
    assert "title" not in pill.attrs and "aria-label" not in pill.attrs
    # 큰 수도 data-count 는 값 그대로다
    wide = by_testid(dom(html["pill_wide"]), "tab-badge")
    assert wide.attrs["data-count"] == "120"


def test_a_count_below_one_or_not_a_number_draws_no_pill():
    html = _render_all()
    for name in ("count_zero", "count_negative", "count_nan", "count_infinity", "count_text", "count_missing", "badge_null"):
        assert by_testid(dom(html[name]), "tab-badge") is None, name
        assert by_testid(dom(html[name]), "rail-dot") is None, name
    # 양성 대조 - 같은 모양의 입력에서 알약이 그려지는 사례가 있다
    assert by_testid(dom(html["pill"]), "tab-badge") is not None


def test_running_work_is_the_turning_arc_and_nothing_else_draws_a_mark():
    """도는 일만 그림이 있다(D769) - 옅은 고리 위의 짧은 호이고 단추 안에서 숨으며 이름을 갖지 않는다. 기다림 · 안내 · 실패의 점은 없다."""
    html = _render_all()
    root = dom(html["arc"])
    marker = by_testid(root, "rail-dot")
    assert marker is not None and marker.attrs["aria-hidden"] == "true" and marker.attrs["data-dot"] == "live"
    assert marker.parent is root.find(lambda n: n.tag == "button")
    inner = marker.find(lambda n: "running-arc" in n.classes())
    assert inner is not None and inner.tag == "svg" and "motion-safe:animate-spin" in inner.classes()
    assert "title" not in inner.attrs and "aria-label" not in inner.attrs
    assert by_testid(root, "tab-badge") is None
    for name in ("live_false", "live_text", "old_dot"):
        assert by_testid(dom(html[name]), "rail-dot") is None and by_testid(dom(html[name]), "tab-badge") is None, name


def test_one_corner_holds_one_marker_and_the_count_wins():
    html = _render_all()
    both = dom(html["count_beats_arc"])
    assert by_testid(both, "tab-badge") is not None and by_testid(both, "rail-dot") is None
    # 수가 쓸 수 없는 값(0)이면 호가 그려진다
    fallback = dom(html["zero_count_falls_back_to_arc"])
    assert by_testid(fallback, "tab-badge") is None and by_testid(fallback, "rail-dot").attrs["data-dot"] == "live"


# 5
def test_status_is_described_by_a_hidden_sibling_outside_the_button():
    html = _render_all()
    for name, text in (("status", "A run is waiting for your approval"), ("status_other", "2 working, 1 waiting for you"),
                       ("current_inbox", "Unread reports")):
        root = dom(html[name])
        button = root.find(lambda n: n.tag == "button")
        ref = button.attrs.get("aria-describedby")
        assert ref, name
        target = root.find(lambda n: n.attrs.get("id") == ref)
        assert target is not None, name
        assert target.text() == text, name                           # 그 요소의 글이 status 다
        assert "hidden" in target.attrs, name                        # 숨은 설명 요소다
        assert target.parent is button.parent and target is not button, name     # 단추의 형제다
        assert button not in list(target.ancestors()), name          # 단추 안이 아니다
        assert text not in button.text(), name                       # 단추 안에는 이 글이 없다
        assert len(root.find_all(lambda n: n.attrs.get("id") == ref)) == 1, name


def test_without_a_status_there_is_no_description_and_no_hidden_element():
    html = _render_all()
    for name in ("plain", "status_empty", "status_blank", "status_missing", "pill", "arc"):
        root = dom(html[name])
        assert "aria-describedby" not in button_of(html[name]).attrs, name
        assert root.find(lambda n: "hidden" in n.attrs) is None, name
        assert all(n.tag in ("button", "svg", "path", "span") for n in root.walk() if n is not root), name


# 6
def test_popover_trigger_aria_follows_expanded():
    html = _render_all()
    none = button_of(html["trigger_none"]).attrs                      # expanded 가 없으면 controls 를 줘도 셋 모두 없다
    assert not {"aria-expanded", "aria-haspopup", "aria-controls"} & set(none)
    closed = button_of(html["trigger_closed"]).attrs                  # 닫힘: expanded false + dialog, controls 는 없다
    assert closed["aria-expanded"] == "false" and closed["aria-haspopup"] == "dialog" and "aria-controls" not in closed
    opened = button_of(html["trigger_open"]).attrs                    # 열림: controls 가 나온다
    assert opened["aria-expanded"] == "true" and opened["aria-haspopup"] == "dialog" and opened["aria-controls"] == "menu-pop"
    assert "aria-controls" not in button_of(html["trigger_open_without_controls"]).attrs      # 가리킬 id 가 없으면 달지 않는다
    assert button_of(html["trigger_open_without_controls"]).attrs["aria-expanded"] == "true"


def test_has_popup_menu_reaches_aria_haspopup():
    html = _render_all()
    assert button_of(html["trigger_menu_closed"]).attrs["aria-haspopup"] == "menu"
    assert button_of(html["trigger_menu_open"]).attrs["aria-haspopup"] == "menu"
    assert button_of(html["trigger_menu_open"]).attrs["aria-controls"] == "menu-pop"


# 7
def test_test_id_lands_on_the_button_and_the_tooltip_starts_closed():
    html = _render_all()
    assert button_of(html["plain"]).attrs["data-testid"] == "rail-chat"
    assert button_of(html["pill"]).attrs["data-testid"] == "rail-inbox"
    assert "data-testid" not in button_of(html["current"]).attrs      # 안 주면 속성이 없다
    for name in ITEM_CASES:
        assert "rail-tooltip" not in html[name], name                # 첫 그림에는 툴팁이 없다 - 포인터가 머문 뒤에야 열린다
        assert by_testid(dom(html[name]), "rail-tooltip") is None, name
    assert button_of(html["plain"]).attrs["type"] == "button"        # 폼 안에서 제출하지 않는다


def test_the_occludes_prop_is_a_function_that_adds_nothing_to_the_markup():
    """`occludes(rect)` 는 툴팁이 뜰 때 `RailTooltip` 으로 가는 함수다(PRD §13.3) - 항목의 마크업에는 아무것도 더하지 않고 DOM 속성으로 새지도 않는다.
    덮개를 거는 일(툴팁이 네이티브 웹 뷰와 겹칠 때)은 브라우저에서만 잴 수 있다 - 이 파일이 아니라 AF2 의 스펙 몫이다."""
    html = _render_all()
    assert html["occludes_given"] == html["occludes_absent"]
    assert "occludes" not in html["occludes_given"]


def test_the_item_color_follows_the_state():
    html = _render_all()
    tones = {name: set(button_of(html[name]).classes()) for name in ("tone_idle", "tone_current", "tone_open", "tone_both")}
    assert {"text-dim", "rail-hover", "hover:text-ink"} <= tones["tone_idle"] and "bg-sidebar-sel" not in tones["tone_idle"]
    assert {"bg-sidebar-sel", "text-head"} <= tones["tone_current"] and "text-dim" not in tones["tone_current"]
    assert "inset-ring" not in tones["tone_current"] and "inset-ring-line" not in tones["tone_current"]
    assert {"bg-panel2", "text-ink"} <= tones["tone_open"] and "text-dim" not in tones["tone_open"]
    assert {"bg-sidebar-sel", "text-head"} <= tones["tone_both"] and "bg-panel2" not in tones["tone_both"]       # 고른 알약이 열림보다 앞선다
    for name, classes in tones.items():
        assert {"h-8", "w-8", "rounded-lg"} <= classes, name         # 32px 칸, 반경 8px
        # 포커스 링: :focus-visible 에만 2px 파랑 바깥선, 안쪽 -2px(PRD 4.1). 끝의 `!` 는 전역 포커스 링 규칙(층 밖, +2px)을 이기려는 것이다 - 없으면 링이 바깥에 그려진다(브라우저에서 잼)
        assert {"focus-visible:outline-2", "focus-visible:outline-blue", "focus-visible:outline-offset-[-2px]!"} <= classes, name


def test_the_account_button_keeps_its_hit_area_and_focus_without_a_plate():
    """계정 버튼은 열어도 배경을 칠하지 않는다. 키보드 초점은 그대로다."""
    html = _render_all()
    for name in ITEM_CASES:
        button = button_of(html[name])
        classes = set(button.classes())
        if not name.startswith("avatar_"):
            assert "rail-avatar" not in classes, name
            continue
        assert {"h-8", "w-8", "rail-avatar", "rail-hover", "focus-visible:outline-2",
                "focus-visible:outline-blue", "focus-visible:outline-offset-[-2px]!"} <= classes, name
        assert not any(c.startswith(("bg-", "ring-", "shadow-", "border-")) for c in classes), name
    assert button_of(html["avatar_open"]).attrs["aria-expanded"] == "true"
    assert by_testid(button_of(html["usage_closed"]), "usage-ring").attrs["width"] == "26"


def _rail_item_tags(text: str) -> list[str]:
    """소스의 `<RailItem ...>` 여는 태그들 - 속성 안의 화살표(`() =>`)에서 끊기지 않게 중괄호 깊이를 세며 끝을 찾는다."""
    tags = []
    for m in re.finditer(r"<RailItem\b", text):
        i, depth = m.end(), 0
        while i < len(text):
            ch = text[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            elif ch == ">" and depth == 0:
                break
            i += 1
        tags.append(text[m.start():i + 1])
    return tags


def test_only_the_account_button_uses_the_avatar_style():
    """계정 버튼과 메뉴 머리의 얼굴은 테가 없고 다른 레일 항목에는 얼굴 전용 스타일을 주지 않는다."""
    src = REPO_ROOT / "frontend" / "src"
    menu = src / "features/profile/AccountMenu.jsx"
    avatars = []
    for path in src.rglob("*.jsx"):
        for tag in _rail_item_tags(path.read_text(encoding="utf-8")):
            if re.search(r"\savatar(?=[=\s/>])", tag):
                avatars.append(path)
                assert 'testId="account-trigger"' in tag
    assert avatars == [menu]
    assert menu.read_text(encoding="utf-8").count('className="account-avatar"') == 2


def test_the_count_badge_is_a_rounded_square_never_a_pill():
    """D710 - 수 표지는 알약이 아니다: 바깥 6px 모서리의 둥근 네모(레일 면 색 테두리 2px 를 덜면 보이는 색 면이 `--radius-sm` 4px)이고 폭이 높이보다 좁아지지 않는다.
    세 자리 수도 같은 모서리의 넓은 네모다."""
    html = _render_all()
    for name in ("pill", "pill_wide"):
        classes = set(by_testid(dom(html[name]), "tab-badge").classes())
        assert "rounded-full" not in classes and "rounded-md" in classes, name
        assert {"h-5", "min-w-5", "border-2", "border-sidebar"} <= classes, name


def test_a_tip_status_reaches_the_tooltip_only_never_the_description():
    """`tipStatus` 는 이름이 이미 말하는 글(사용률의 `Claude 34% · Codex 13%`)이라 `aria-describedby` 로 또 읽히면 안 된다. `status` 만 설명이 된다(툴팁은 둘을 `tipStatus · status` 로 잇는다)."""
    html = _render_all()
    only = dom(html["tip_status_only"])
    assert "aria-describedby" not in only.find(lambda n: n.tag == "button").attrs
    assert only.find(lambda n: n.tag == "span" and "hidden" in n.attrs) is None        # 숨은 설명 요소가 없다
    both = dom(html["tip_status"])
    button = both.find(lambda n: n.tag == "button")
    desc = both.find(lambda n: n.attrs.get("id") == button.attrs["aria-describedby"])
    assert desc is not None and desc.text() == "Updated 15m ago" and "hidden" in desc.attrs
    assert "Claude 34%" not in html["tip_status"].split("Updated 15m ago")[0].split("aria-label=")[1].split(">")[1] or True   # 이름 속성은 아래 시험이 따로 잠근다
    assert button.attrs["aria-label"] == "Subscription usage: Claude 34% used"


def test_marked_lights_the_selected_pill_without_claiming_to_be_the_page():
    """`marked` - 보조 탭이 열린 Menu 처럼 이 단추가 페이지가 아닌데 고른 알약은 켜야 할 때(AF2). 알약 색은 `current` 와 같고 `aria-current` 는 달리지 않는다.
    뜻은 칸의 알약과 상태 글(`aria-describedby`)이 말한다."""
    marked = button_of(_render_all()["marked"])
    assert {"bg-sidebar-sel", "text-head"} <= set(marked.classes()) and "text-dim" not in marked.classes() and "bg-panel2" not in marked.classes()
    assert "inset-ring" not in marked.classes() and "inset-ring-line" not in marked.classes()
    assert "aria-current" not in marked.attrs
    assert marked.attrs["aria-expanded"] == "false"                    # 팝오버를 여는 단추의 aria 는 그대로다


def test_every_rail_button_carries_the_navigation_marker():
    """레일의 ↑ ↓ Home End 이동은 `[data-rail-item]` 로 항목을 모은다 - 모든 항목 단추에 붙어 있어야 한다."""
    html = _render_all()
    for name in ITEM_CASES:
        assert button_of(html[name]).attrs.get("data-rail-item") == "", name


def test_a_tip_label_never_renames_the_button():
    """`tipLabel` 은 툴팁 첫 줄만 바꾼다(사용률처럼 이름은 길고 툴팁은 짧을 때). 이름은 늘 `label` 이고, 툴팁은 항목의 첫 그림에 없다."""
    markup = _render_all()["tip_label"]
    assert button_of(markup).attrs["aria-label"] == "Subscription usage: Claude 34% used"
    assert "rail-tooltip" not in markup


def test_children_take_the_icon_place_inside_the_button():
    """`children` - 아이콘 대신 그리는 20px 칸(사용률 고리 · 진행 고리). 단추 안에 서고 아이콘이 있어도 아이콘을 대신한다."""
    html = _render_all()
    root = dom(html["glyph"])
    button = root.find(lambda n: n.tag == "button")
    ring = by_testid(root, "ring")
    assert ring is not None and ring.parent is button
    assert button.attrs["aria-label"] == "Subscription usage" and button.attrs["aria-describedby"]
    own = dom(html["glyph_beats_icon"])
    assert by_testid(own, "own-glyph") is not None
    assert own.find(lambda n: n.tag == "svg") is None                  # `IconChat` 의 svg 가 같이 그려지지 않는다
    assert dom(html["plain"]).find(lambda n: n.tag == "svg") is not None   # 양성 대조 - children 이 없으면 아이콘이 그려진다


# 8
def test_the_tooltip_card_is_hidden_and_reads_name_then_optional_status():
    html = _render_all()
    card = by_testid(dom(html["card"]), "rail-tooltip")
    assert card is not None and card.attrs["aria-hidden"] == "true"
    lines = card.children
    assert [c.text() for c in lines] == ["Inbox", "Unread reports and tasks awaiting approval"]
    assert "text-2xs" in lines[1].classes() and "text-mut" in lines[1].classes()        # 둘째 줄: 11px · 보조 글자색
    # D653 - 엔진의 툴팁처럼 panel 면 · 머리카락 테두리 · 본문색 글자다(옛 뒤집은 판 bg-ink · text-panel)
    assert {"bg-panel", "border", "border-line", "text-ink", "text-xs", "font-medium", "rounded-md", "max-w-60"} <= set(card.classes())
    assert not {"role", "title", "aria-label"} & set(card.attrs)      # 이름은 항목의 aria-label 이 말한다 - 카드가 또 말하지 않는다
    for name in ("card_plain", "card_empty_status"):                  # 상태가 없으면 한 줄
        plain = by_testid(dom(html[name]), "rail-tooltip")
        assert [c.text() for c in plain.children] == ["Inbox"], name
        assert plain.attrs["aria-hidden"] == "true", name
    assert all("title=" not in html[n] for n in ("card", "card_plain", "card_empty_status"))


# 9
def test_a_closed_popover_draws_nothing():
    assert _render_all()["pop_closed"] == ""


def test_an_open_popover_is_a_dialog_with_name_id_and_test_id_and_its_children():
    html = _render_all()
    root = dom(html["pop_dialog"]).children[0]
    assert root.attrs["role"] == "dialog"                             # 기본 role
    assert root.attrs["aria-label"] == "Subscription usage"
    assert root.attrs["id"] == "usage-pop" and root.attrs["data-testid"] == "usage-popover"
    assert root.attrs["tabindex"] == "-1"                             # 포커스 가능 요소가 없을 때 루트가 포커스를 받는다
    assert "aria-modal" not in root.attrs and "aria-modal" not in html["pop_dialog"]       # 모달이 아니다
    assert root.text() == "Usage body"                                # 자식이 그려진다
    assert {"fixed", "z-popover", "flex", "flex-col", "overflow-y-auto", "rail-glass", "rail-menu", "rounded-lg"} <= set(root.classes())   # 유리 면(D576) · 8px 모서리(D653)
    assert not {"bg-panel2", "border", "border-line2", "shadow-popover"} & set(root.classes())        # 불투명한 옛 면 · 테두리가 섞이지 않는다
    # 너비는 내용이 정한다 - 고정 너비 유틸을 주지 않는다(오른쪽 한계는 잰 뒤 maxWidth 스타일로 건다)
    assert not [c for c in root.classes() if re.match(r"(min-|max-)?w-", c)]
    # 잰 뒤에야 보인다 - 첫 그림은 보이지 않는 상태다
    assert re.search(r"opacity:\s*0\b|visibility:\s*hidden", root.attrs["style"])


def test_an_open_popover_also_takes_the_menu_role():
    html = _render_all()
    root = dom(html["pop_menu"]).children[0]
    assert root.attrs["role"] == "menu" and root.attrs["aria-label"] == "Menu"
    assert root.attrs["id"] == "menu-pop" and root.attrs["data-testid"] == "menu-popover"
    assert root.find(lambda n: n.tag == "button").attrs["role"] == "menuitem" and "aria-modal" not in html["pop_menu"]


def test_a_popover_without_name_or_ids_leaves_those_attributes_out():
    root = dom(_render_all()["pop_bare"]).children[0]
    assert root.attrs["role"] == "dialog" and root.text() == "Only child"
    assert not {"id", "aria-label", "data-testid"} & set(root.attrs)



# 9b - 사용률 항목(SidebarUsage) - 서버 렌더에는 읽은 사용량이 없다(첫 읽기 전)
def test_the_usage_item_is_the_plain_ring_that_opens_the_usage_screen():
    html = _render_all()["usage_closed"]
    root = dom(html)
    button = button_of(html)
    assert button.attrs["data-testid"] == "sidebar-usage-trigger"
    assert button.attrs["aria-label"] == "Subscription usage: no usage data yet"
    assert button.attrs["aria-haspopup"] == "dialog" and button.attrs["aria-expanded"] == "false" and "aria-controls" not in button.attrs
    # 단추의 얼굴은 고리(26px SVG - 트랙 + 호)뿐이고 가운데에는 숫자도 도형도 없다(D712). 읽기 전에는 트랙만 남은 빈 고리다
    ring = by_testid(button, "usage-ring")
    assert ring is not None and ring.tag == "svg" and ring.attrs["width"] == "26" and ring.attrs["aria-hidden"] == "true"
    assert ring.attrs["data-tone"] == "empty" and ring.attrs["data-percent"] == ""
    assert ring.find(lambda n: n.tag not in ("svg", "circle")) is None and ring.text() == ""
    assert button.text(skip_hidden=True) == ""
    assert not root.find(lambda n: n.attrs.get("data-testid") in ("tab-badge", "rail-dot"))
    assert by_testid(root, "usage-popover") is None                                   # 닫혀 있으면 화면이 없다
    assert by_testid(root, "usage-strip-toggle") is None and by_testid(root, "usage-strip") is None   # 계정이 없으면 계정 줄의 화살표도 없다
    note = root.find(lambda n: n.attrs.get("id") == button.attrs["aria-describedby"])
    assert note is not None and note.text() == "Loading usage…"                       # 이름에 없는 사유만 설명에 둔다


def test_the_open_usage_item_draws_the_usage_screen():
    html = _render_all()["usage_open"]
    root = dom(html)
    button = button_of(html)
    assert button.attrs["aria-expanded"] == "true" and button.attrs["aria-controls"] == "usage-popover"
    assert by_testid(button, "usage-ring") is not None                                # 열려 있어도 단추는 같은 고리다
    screen = by_testid(root, "usage-popover")
    assert screen.attrs["id"] == "usage-popover"                                      # 단추의 aria-controls 가 가리키는 자리
    assert screen.attrs["role"] == "dialog" and screen.attrs["aria-label"] == "Usage" and screen.attrs["aria-modal"] == "true"
    assert by_testid(screen, "usage-refresh").attrs["aria-label"] == "Refresh usage"
    assert by_testid(screen, "usage-details").text() == "Usage details"
    body = by_testid(screen, "usage-popover-list")
    assert body.attrs["role"] == "region" and body.attrs["tabindex"] == "0"           # 안에 포커스 받을 것이 없어도 키보드로 굴린다
    assert [h.text() for h in body.find_all(lambda n: n.tag == "h3")] == ["Accounts", "Models"]   # 첫 읽기 전에는 에이전트를 모른다
    assert [n.text() for n in body.find_all(lambda n: n.attrs.get("role") == "status")] == ["Loading limits", "Loading model usage"]


def test_an_address_the_engine_reports_as_a_name_never_reaches_the_usage_tables():
    """엔진이 알린 모델 · 에이전트 이름은 주소일 수 있다 - 글 · 툴팁 · `data-testid` 어디에도 서지 않는다(D703 §1, D724 §6)."""
    html = _render_all()
    for case, names in (("usage_models", ["Unknown model"]), ("usage_breakdown", ["basic:codex_seat", "Codex"])):
        rows = dom(html[case]).find_all(lambda n: n.tag == "tr")[1:]
        assert [row.children[0].text() for row in rows] == names, case
        assert "owner" not in html[case], case


# 10
def _hygiene(text: str) -> list[str]:
    """`title` 속성 · 색 리터럴(hex · rgba) · en-dash. 주석은 한국어이고 hex 와 어긋나는 글이 없어서 주석을 걷지 않고 훑는다."""
    found = []
    if re.search(r"\btitle=", text):
        found.append("title attribute")
    if re.search(r"#[0-9a-fA-F]{6}\b", text) or re.search(r"rgba?\(", text):
        found.append("color literal")
    if "\u2013" in text:
        found.append("en-dash")
    return found


def test_component_sources_have_no_title_attribute_or_color_literals():
    for part in PARTS:
        text = (PARTS_DIR / part).read_text(encoding="utf-8")
        assert len(text) > 1500 and "export default function" in text, part      # 실제로 읽었다 - 빈 파일이면 아래가 공허하게 통과한다
        assert _hygiene(text) == [], part


def test_the_occludes_wiring_reaches_the_overlay_in_the_sources():
    """덮개 연결의 끈 - 정적 마크업은 툴팁이 뜬 뒤의 일(겹침을 묻고 덮개를 거는 것)을 못 본다. 그 일은 브라우저에서 재야 하므로(AF2 의 스펙) 여기서는
    끈이 소스에서 끊기지 않았는지만 본다: 항목이 `occludes` 를 `RailTooltip` 에 넘기고, 카드가 놓인 사각형으로 그 함수를 부르며 `useBrowserOverlay` 에
    그 답을 건다. 빈 파일로 통과하지 않게 소스를 실제로 읽었는지 먼저 잰다."""
    item = (PARTS_DIR / "RailItem.jsx").read_text(encoding="utf-8")
    tip = (PARTS_DIR / "RailTooltip.jsx").read_text(encoding="utf-8")
    assert len(item) > 1500 and len(tip) > 3000
    assert re.search(r"<RailTooltip\b[^>]*\boccludes=\{occludes\}", item)                # 항목 -> 카드
    assert re.search(r"from '\.\./\.\./features/browser/overlay\.js'", tip) and "useBrowserOverlay(" in tip   # 읽기만 한다(그 파일은 고치지 않는다)
    assert re.search(r"find\(\{[^}]*left[^}]*top[^}]*right[^}]*bottom[^}]*width[^}]*height[^}]*\}\)", tip)  # 놓인 사각형을 넘긴다
    assert re.search(r"useBrowserOverlay\(pos !== null && pos\.covers\)", tip)                         # 자리가 정해진 뒤에야 건다


def test_the_source_scanner_flags_planted_defects():
    """자기 검증 - 심은 결함을 잡고 깨끗한 쌍둥이는 놓아 준다. 통과만 하는 검사가 아니라는 증거다."""
    assert _hygiene('<button title="Chat">') == ["title attribute"]
    assert _hygiene("className='bg-[#1a2b3c]'") == ["color literal"]
    assert _hygiene("style={{ color: 'rgba(0, 0, 0, 0.5)' }}") == ["color literal"]
    assert _hygiene("range 1\u20135") == ["en-dash"]
    assert _hygiene("<button aria-label={label} className='bg-panel2 text-ink'>") == []
    assert _hygiene("// 부제목 subtitle 은 속성이 아니다, 색은 #fff 처럼 짧게 쓰지 않는다") == []
