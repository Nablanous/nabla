"""계정 메일의 경계(D703) - "바깥에는 없다, 안에는 흐리다" 를 프런트 소스로 잠근다.

  · 바깥 표면(Agent Hub 홈의 카드 · 목록 줄 · 레일과 그 툴팁 · 레일이 여는 사용량 창)을 그리는 파일은 메일을 아예 다루지 않는다 - 데이터 함수
    (`agentCard.cardTip` · `usageBar.accountTag` · `usageAgents.agentRows` · `chatEngines.authTag`)가 메일을 내지 않으므로 소스에 메일 낱말이 없다.
  · 안쪽 표면(사람이 눌러 들어간 화면)에서 메일을 그리는 파일은 `components/PrivateText.jsx` 를 import 한다.
  · 어느 JSX 도 메일 값을 자식으로 바로 그리거나, 문자열 틀에 끼우거나, `title` · `aria-*` · `data-*` · `alt` · `placeholder` 에 싣지 않는다.
    메일을 받는 속성은 메일을 가린 글로 넘기는 부품(`PRIVATE_AWARE`)에만 간다.
  · 드러낸 메일은 화면을 떠나면 DOM 에서도 거둔다. 화면은 하위 화면을 숨긴 채 마운트로 남기므로, 가린 글에 닿는 파일이 `hidden` 으로 화면을 숨기면
    그 자리를 `lib/paneShown.js` 의 `Shown` 으로 감싸 숨었다고 알린다. 좁은 창에서 한 칸을 CSS 로 숨기는 `SplitView` 는 그 경계를 CSS 와 같게 잰다.
사람(멤버 · 초대 · 조직)의 메일은 범위 밖이다(`features/people/*` · `features/team/*` - D703 3). 빈 입력으로 통과하지 않게 읽은 파일 수의 하한을 먼저 잰다.
"""
from __future__ import annotations

import re

from _paths import REPO_ROOT

SRC = REPO_ROOT / "frontend" / "src"

OUTER = (
    "components/app/SidebarUsage.jsx",
    "components/app/RailFooter.jsx",
    "components/layout/ListRow.jsx",
    "features/agent-hub/AgentHub.jsx",
    "features/agent-hub/HubCards.jsx",
    "features/usage/UsageAgents.jsx",
    "features/usage/UsageDialog.jsx",
    "features/usage/UsageLimits.jsx",
    "features/usage/UsageModels.jsx",
    "tabs/Agents.jsx",
)
INNER_CORE = (
    "components/AgentDetail.jsx",
    "components/AgentStatus.jsx",
    "components/UsageParts.jsx",
    "components/settings/ConnectSection.jsx",
    "features/agent-hub/connect/UsageAccounts.jsx",
    "features/agent-hub/connect/ConnectSettings.jsx",
    "features/agent-hub/connect/ConnectParts.jsx",
    "features/agent-hub/PersonalConnectionInfo.jsx",
    "features/accounts/Accounts.jsx",
    "features/profile/AccountMenu.jsx",
)
# Pro 전용 화면(`scripts/oss_manifest.json` `class: "pro"`) - 공개판 트리에는 없으므로 해당 폴더가 있을 때만 검사한다
INNER_PRO = (
    "features/plan/PlanAccount.jsx",
)


def _inner_files() -> tuple[str, ...]:
    return INNER_CORE + (INNER_PRO if (SRC / "features" / "plan").is_dir() else ())
# 메일을 속성으로 받아도 되는 부품 - 받은 메일을 PrivateText 로만 그리거나(배지 · 계정 머리 · 개인 에이전트의 연결 정보) 그 배지로만 넘긴다(실행 기록)
PRIVATE_AWARE = {"UsageLimitBadge": "components/AgentStatus.jsx", "AccountHeading": "components/UsageParts.jsx", "ExecRecord": "components/ExecRecord.jsx",
                 "PersonalConnectionInfo": "features/agent-hub/PersonalConnectionInfo.jsx"}
OUT_OF_SCOPE = ("features/people/", "features/team/")
# 회사의 공개 연락처(`VITE_NABLA_CONTACT_EMAIL`, Settings › Plan 의 연락 단추) - 계정 메일이 아니다
ALLOWED_NAMES = {"CONTACT_EMAIL"}

MAIL = re.compile(r"e-?mail", re.I)
IMPORT = re.compile(r"^import\b[^\n]*$", re.M)
CHILD = re.compile(r"(?<![=\w$])\{\s*([\w$.?]*e-?mail[\w$]*)\s*\}", re.I)
TEMPLATE = re.compile(r"\$\{\s*([\w$.?]*e-?mail(?![\w$(])[\w$.?]*)\s*\}", re.I)
ATTR = re.compile(r"\b(?:title|aria-[\w-]+|data-[\w-]+|alt|placeholder)=\{[^}]*?([\w$.?]*e-?mail(?![\w$(])[\w$.?]*)", re.I)
PROP = re.compile(r"\s([\w$]*e-?mail[\w$]*)=\{", re.I)
TAG = re.compile(r"<([A-Za-z][\w.]*)")
PRIVATE_IMPORT = re.compile(r"^import\s+[^\n]*\bPrivate(?:Text|Inline)\b[^\n]*from\s+'[./]*(?:components/)?PrivateText\.jsx'", re.M)
# 상대 import(정적 · 리엑스포트 · 글자 그대로의 동적 `import()`) - Settings 의 절처럼 늦게 읽는 화면도 가린 글에 닿는다
REL_IMPORT = re.compile(r"^(?:import|export)\s[^;'\"]*?\sfrom\s+'(\.[^']+)'|import\(\s*'(\.[^']+)'\s*\)", re.M)
# 마운트로 남긴 채 숨기는 자리 - `hidden={…}` 속성과 `'hidden'` 쪽 클래스 삼항(`open ? undefined : 'hidden'` 도. aria-hidden · 파일 칸의 `hidden` 은 아니다)
HIDE_TOGGLE = re.compile(r"(?<![\w-])hidden=\{|\?\s*(?:'[^'\n]*'|undefined|null)\s*:\s*'hidden'|\?\s*'hidden'\s*:")
TAKES_CHILDREN = re.compile(r"(?<![\w.])children\b")   # `tree.children` 은 자료의 칸이지 React 의 몸이 아니다


def _read(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


def _swept() -> list[tuple[str, str]]:
    files = []
    for path in sorted(SRC.rglob("*.jsx")):
        rel = path.relative_to(SRC).as_posix()
        if rel.startswith(OUT_OF_SCOPE) or "/__tests__/" in f"/{rel}" or rel == "components/PrivateText.jsx":
            continue
        files.append((rel, IMPORT.sub("", path.read_text(encoding="utf-8"))))
    return files


def _line(src: str, at: int) -> int:
    return src.count("\n", 0, at) + 1


def _import_graph() -> dict[str, set[str]]:
    """프런트 파일마다 그 파일이 상대 경로로 import 하는 파일들"""
    files = {p.relative_to(SRC).as_posix(): p for p in SRC.rglob("*") if p.suffix in (".js", ".jsx") and "__tests__" not in p.parts}
    root = SRC.resolve()
    graph: dict[str, set[str]] = {}
    for rel, path in files.items():
        targets = set()
        for m in REL_IMPORT.finditer(path.read_text(encoding="utf-8")):
            base = (path.parent / (m.group(1) or m.group(2))).resolve()
            for cand in (base, base.with_name(base.name + ".jsx"), base.with_name(base.name + ".js"), base / "index.jsx", base / "index.js"):
                if cand.is_relative_to(root) and cand.relative_to(root).as_posix() in files:
                    targets.add(cand.relative_to(root).as_posix())
                    break
        graph[rel] = targets
    return graph


def _reaches_private_text(graph: dict[str, set[str]] | None = None) -> set[str]:
    """`components/PrivateText.jsx` 에 import 로 닿는 프런트 파일들(그 파일 자신 포함)"""
    graph = graph if graph is not None else _import_graph()
    reach = {"components/PrivateText.jsx"}
    while more := {rel for rel, targets in graph.items() if rel not in reach and targets & reach}:
        reach |= more
    return reach


def test_the_lists_point_at_real_files():
    inner = _inner_files()
    missing = [rel for rel in (*OUTER, *inner, *PRIVATE_AWARE.values()) if not (SRC / rel).is_file()]
    assert not missing, f"표가 가리키는 파일이 없다(옮겼거나 지웠으면 표를 맞춰라): {missing}"
    assert len(OUTER) >= 5 and len(inner) >= len(INNER_CORE)
    assert len(_swept()) > 200, "훑은 JSX 가 너무 적다 - 경로가 바뀌어 빈 목록을 통과시키고 있다"


def test_outer_surfaces_never_name_an_email():
    """바깥 표면의 소스에는 메일 낱말이 하나도 없다 - 데이터 함수가 메일을 내지 않으니 받을 일도 없다(주석 · 속성 · 변수 이름 모두)."""
    hits = [f"{rel}:{_line(src, m.start())}" for rel in OUTER for src in [_read(rel)] for m in MAIL.finditer(src)]
    assert not hits, f"바깥 표면이 메일을 다룬다: {hits}"


def test_inner_surfaces_that_draw_an_email_import_private_text():
    missing = [rel for rel in _inner_files() if not PRIVATE_IMPORT.search(_read(rel))]
    assert not missing, f"메일을 그리는 안쪽 표면이 PrivateText 를 지나지 않는다: {missing}"


def test_no_jsx_puts_an_email_in_the_dom_text_a_template_or_an_attribute():
    """가린 동안 실제 메일은 DOM 에 없어야 한다. 자식으로 바로 그린 `{profile.email}`, 문자열 틀의 `${st.email}`, `title={email}` 은 그 경계를 넘는다."""
    hits = []
    for rel, src in _swept():
        for kind, rx in (("child", CHILD), ("template", TEMPLATE), ("attribute", ATTR)):
            for m in rx.finditer(src):
                if m.group(1).split(".")[-1].strip("?") in ALLOWED_NAMES:
                    continue
                hits.append(f"{kind} {rel}:{_line(src, m.start())} {m.group(0)[:80]}")
    assert not hits, "메일이 가린 글을 지나지 않고 DOM 에 선다:\n  " + "\n  ".join(hits)


def test_email_props_only_reach_components_that_hide_them():
    hits = []
    for rel, src in _swept():
        for m in PROP.finditer(src):
            tag = TAG.match(src, src.rfind("<", 0, m.start()))
            name = tag.group(1) if tag else "?"
            if name not in PRIVATE_AWARE:
                hits.append(f"{rel}:{_line(src, m.start())} <{name} {m.group(1)}=…>")
    assert not hits, f"메일을 가리지 않는 부품이 메일을 받는다: {hits}"
    for rel in ("components/AgentStatus.jsx", "components/UsageParts.jsx", "features/agent-hub/PersonalConnectionInfo.jsx"):
        assert PRIVATE_IMPORT.search(_read(rel)), f"{rel}: 메일을 받는 부품이 PrivateText 를 지나지 않는다"
    assert "<UsageLimitBadge" in _read("components/ExecRecord.jsx")


def test_views_kept_mounted_while_hidden_tell_the_private_text_inside():
    """드러낸 메일은 숨은 하위 화면의 DOM 에도 남지 않는다(D703). 가린 글에 닿는 파일이 `hidden` 으로 화면을 숨긴 채 남기면 그 파일은 숨는 자리를
    `Shown`(lib/paneShown.js)으로 감싼다 - 파일 단위로 잰다. 접는 `<details>` 는 PrivateText 가 스스로 듣고, 좁은 창의 칸은 SplitView 가 알린다."""
    reach = _reaches_private_text()
    assert len(reach) > 30, "가린 글에 닿는 파일이 너무 적다 - import 를 못 읽고 있다"
    assert {"App.jsx", "components/settings/SettingsPane.jsx", "features/agent-hub/AgentHub.jsx", "tabs/Runs.jsx"} <= reach
    hiding = [rel for rel in sorted(reach) if rel.endswith(".jsx") and not rel.startswith(OUT_OF_SCOPE) and HIDE_TOGGLE.search(_read(rel))]
    assert len(hiding) >= 4, f"숨긴 채 남기는 자리를 너무 적게 찾았다 - 검사식이 낡았다: {hiding}"
    missing = [rel for rel in hiding if "<Shown" not in _read(rel)]
    assert not missing, f"화면을 숨긴 채 남기면서 안의 가린 글에 숨었다고 알리지 않는다(Shown 으로 감싼다): {missing}"


def test_wrappers_that_keep_hidden_children_mounted_tell_the_private_text_inside():
    """접어도 몸을 숨긴 채 남기는 부품(`ToolGroup` - `children` 을 받아 `hidden` 으로 숨긴다)은 그 파일이 가린 글에 닿지 않아도, 가린 글에 닿는 파일이
    쓰면 그 가린 글이 children 으로 들어온다 - 드러낸 메일이 접힌 몸의 DOM 에 남지 않게 숨는 자리를 `Shown` 으로 감싼다(D703)."""
    graph = _import_graph()
    reach = _reaches_private_text(graph)
    used = set().union(*(graph[rel] for rel in reach))
    wrappers = [rel for rel in sorted(used - reach) if rel.endswith(".jsx") and not rel.startswith(OUT_OF_SCOPE)
                and TAKES_CHILDREN.search(_read(rel)) and HIDE_TOGGLE.search(_read(rel))]
    assert "features/agent-hub/ToolGroup.jsx" in wrappers, f"알려진 부품을 못 찾는다 - 검사식이 낡았다: {wrappers}"
    missing = [rel for rel in wrappers if "<Shown" not in _read(rel)]
    assert not missing, f"가린 글이 들어오는 몸을 숨긴 채 남기면서 숨었다고 알리지 않는다(Shown 으로 감싼다): {missing}"


def test_split_view_tells_its_hidden_side_at_the_width_the_css_hides_it():
    """좁은 창에서 SplitView 가 한 칸을 CSS 로 숨기는 경계(index.css)와 그 칸에 숨었다고 알리는 경계(SplitView.jsx 의 `WIDE`)가 같다 -
    어긋난 폭에서는 드러낸 메일이 숨은 칸에 남는다."""
    css = _read("index.css")
    hides = [int(m.group(1)) for m in re.finditer(r"@media \(max-width: (\d+)px\) \{", css)
             if '.split[data-pane="list"] > .canvas { display: none; }' in css[m.end(): css.find("\n}", m.end())]]
    wide = re.search(r"const WIDE = '\(min-width: (\d+)px\)'", _read("components/layout/SplitView.jsx"))
    assert len(hides) == 1 and wide, "경계를 못 찾았다 - index.css 의 좁은 창 규칙이나 SplitView.jsx 의 WIDE 가 바뀌었다"
    assert int(wide.group(1)) == hides[0] + 1, f"CSS 는 {hides[0]}px 까지 한 칸을 숨기는데 SplitView 는 {wide.group(1)}px 부터 두 칸이라고 본다"
