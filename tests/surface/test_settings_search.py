"""Settings 의 찾기(D879)의 표가 화면과 같은 말을 하는가.

찾기는 Nabla 가 그리는 설정을 그 줄이나 묶음의 제목 글로 찾아간다(`frontend/src/components/settings/settingsSearch.js`). 화면의 제목만 바꾸면 결과를 눌러도
그 줄이 드러나지 않으므로, 표의 제목이 그 절을 그리는 파일에 그대로 있는지 잰다. 거꾸로 그 파일들에 새로 선 제목은 표에 넣거나 `NOT_A_SETTING` 에 까닭과 함께 적는다.
엔진 페이지의 설정은 엔진의 시험이 잰다(`runtime/apps/web/src/nabla/nablaSettingsPage.browser.test.tsx`)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

SRC = REPO_ROOT / "frontend" / "src"
SEARCH = SRC / "components" / "settings" / "settingsSearch.js"

# 절마다 그 줄을 그리는 파일(frontend/src 아래)
DRAWN_IN = {
    "account": ["components/settings/SettingsPane.jsx"],
    "appearance": ["components/settings/SettingsParts.jsx"],
    "notifications": ["components/NotificationChannels.jsx"],
    "privacy": ["components/settings/PrivacySection.jsx"],
    "shortcuts": ["components/settings/SettingsPane.jsx", "features/quick-window/QuickWindowRow.jsx"],
    "approvals": ["components/ApprovalSettings.jsx"],
    "spend": ["components/SpendSettings.jsx"],
    "agent-access": ["components/settings/SettingsParts.jsx", "components/settings/AgentTrustSettings.jsx", "features/agent-hub/connect/ConnectSettings.jsx",
                     "features/connections/ConnectionKeys.jsx", "features/wake/WakeSettings.jsx", "features/agent-hub/AgentIdentities.jsx"],
    "memory": ["tabs/Memory.jsx", "features/memory/MemoryAutomation.jsx", "components/settings/SettingsParts.jsx"],
    "power": ["components/app/KeepAwake.jsx"],
    "browser": ["features/browser/BrowserSettings.jsx"],
    "connect": ["components/settings/ConnectSection.jsx", "components/settings/ConnectPairing.jsx"],
    "maintenance": ["components/settings/SettingsParts.jsx"],
    "about": ["components/settings/SettingsPane.jsx", "components/settings/SettingsParts.jsx"],
}

# 화면에 제목으로 서지만 찾을 설정은 아닌 것 - 상태를 말하는 줄, 다른 이름으로 이미 찾는 묶음
NOT_A_SETTING = {
    "Waiting for review": "확인할 신고가 있을 때만 서는 상태다",
    "Sent": "보낸 신고가 있을 때만 서는 기록이다",
    "Your access": "멤버가 무엇을 할 수 있는지 알리는 글이다",
    "Chat": "About 의 Chat 판 번호",
    "Version": "About 의 Chat 판 번호",
    "Help": "그 안의 줄이 저마다 결과다",
    "Nabla shortcuts": "Shortcuts 절 그 자체다",
    "Chat shortcuts": "엔진의 단축키는 엔진의 표가 하나씩 준다",
    "Chat threads": "엔진의 알림 줄은 엔진의 표가 준다",
    "Connected environments": "엔진의 표가 준다",
    "Appearance": "절의 이름이다",
    "Check interval": "Usage polling 의 두 번째 줄이다",
    "Plans": "그 안의 한 줄이 결과다",
    "Limits and approvals": "그 안의 줄이 저마다 결과다",
    "Output cap measurements": "잰 결과의 표다",
    "Before starting work": "연결 하나를 펼친 안의 줄이다",
    "Paired with": "연결 하나를 펼친 안의 줄이다",
    "Webhook": "Personal agent wake 안의 줄이다",
    "MCP Events": "Personal agent wake 안의 줄이다",
    "This computer": "그 안의 줄이 저마다 결과다",
    "Pending device approvals": "기다리는 것이 있을 때만 선다",
    "Nabla Connect is unavailable": "상태다",
    "Waiting for browser sign-in": "상태다",
    "Nabla Account": "Account & relay 안의 줄이다",
    "Self-hosted relay (advanced)": "Account & relay 안의 줄이다",
    "Direct HTTPS pairing link": "Advanced 안의 줄이다",
    "Direct offline pairing": "Advanced 안의 줄이다",
    "Pair with code": "Advanced 안의 줄이다",
    "Use this computer from another device": "Pair a device 안의 줄이다",
    "Use another computer from here": "Pair a device 안의 줄이다",
    "API key": "Search by meaning 안의 줄이다",
    "Connection key": "한 에이전트의 창 안이다",
    "Add a channel": "Notification channels 안의 줄이다",
    "Engine MCP URL": "터널이 이어진 동안만 서는 주소다",
    "Revoking": "상태다",
    "Check vendor usage every minute while Nabla is open": "Usage polling 의 한 줄이다",
    "Refresh model and benchmark data daily": "Model & benchmark data 의 한 줄이다",
    "OAuth sign-in": "Remote MCP 안의 줄이다",
}


@pytest.fixture(scope="module")
def table() -> list[dict]:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node is required to read the table")
    script = ("import { pathToFileURL } from 'node:url';"
              "const m = await import(pathToFileURL(process.argv[1]).href);"
              "console.log(JSON.stringify(m.NABLA_SETTINGS))")
    done = subprocess.run([node, "--input-type=module", "-e", script, str(SEARCH)], capture_output=True, text=True, encoding="utf-8", timeout=60,
                          env={**os.environ, "NODE_NO_WARNINGS": "1"}, check=True)
    return json.loads(done.stdout)


def _source(path: str) -> str:
    return (SRC / path).read_text(encoding="utf-8").replace("&amp;", "&")


def test_every_title_in_the_table_stands_on_its_page(table):
    assert table and {row["section"] for row in table} == set(DRAWN_IN)
    missing = [f"{row['section']}: {row['title']}" for row in table if not any(row["title"] in _source(path) for path in DRAWN_IN[row["section"]])]
    assert missing == []


def test_every_title_on_those_pages_can_be_found_or_is_named_here(table):
    titles = {row["title"] for row in table}
    literal = re.compile(r"""<h3[^>]*>([^<{]+)</h3>|className="settings-row-title[^"]*"[^>]*>\s*(?:<label[^>]*>)?([^<{]+?)\s*[<{]|<SwitchRow\s+title="([^"]+)"|<Sub\s+title="([^"]+)\"""")
    drawn = {next(filter(None, found)).strip() for paths in DRAWN_IN.values() for path in paths for found in literal.findall(_source(path)) if any(part.strip() for part in found)}
    assert len(drawn) > 40
    assert sorted(drawn - titles - set(NOT_A_SETTING)) == []
    assert sorted(set(NOT_A_SETTING) & titles) == []
