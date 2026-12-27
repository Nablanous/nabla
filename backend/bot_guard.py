"""비서가 사람에게 물어야 하는 **웹 칸** 동작(D595 · D763) - personal 연결의 클릭 · 입력 · 이동 가운데 결제 · 삭제 · 비밀 · 병합을 가리고, 비서가 제 대화에서 물을 말을 짓는다.

**샌드박스가 아니다.** 이 모듈은 소유자가 꼽은 종류(merge · delete · secrets · payment)의 **흔한 형태**를 알아본다 - 누르는 단추의 이름과 가는 주소다. 키(`browser_press`) ·
대화상자로 하는 제출은 읽지 못한다. 문 아래의 구조적 방어(켜기는 브라우저 세션만 · 구역 있는 연결 불가 · 소유 검사 · 감사)가 따로 있다(PRD `mcp-operate-sessions` §17.5).
순수 모듈이다 - 파일 · 네트워크 · 시간을 쓰지 않고 판정만 한다.

- **터미널에는 문이 없다**(D595 개정 8, owner 결정 `t2110u`). 원격 봇도 일반 에이전트(local 연결)처럼 터미널에 무엇이든 제출한다 - 예전의 화면 판정 문(개정 1 ~ 7)은 걷었다.
- **종류**(`KINDS`, 앞의 것이 이긴다): `secrets` 비밀을 읽거나 꺼낸다 · `payment` 돈이 나간다 · `delete` 되돌리기 어려운 삭제 · `merge` 일을 합치거나 내보낸다.
- **웹 칸**은 누르는 대상의 역할 · 이름과 가는 주소를 읽는다(`classify_web`). 주소의 사용자 정보 · 질의 · 조각과 친 글은 글에도 지문에도 싣지 않는다.
- 답은 판정의 바탕(`Verdict.basis`)에 묶인다 - 같은 칸의 같은 동작에만 한 번 선다(`web_engine/api.py`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

from backend import text_clean

KINDS = ("secrets", "payment", "delete", "merge")
# 물음의 둘째 문장(영어, 한국어) - 왜 묻나
REASONS = {
    "secrets": ("This would read or move a secret.", "비밀을 읽거나 옮기는 일입니다."),
    "payment": ("This could spend money.", "돈이 나갈 수 있습니다."),
    "delete": ("This would delete something that is hard to bring back.", "되돌리기 어려운 삭제입니다."),
    "merge": ("This would merge or publish work.", "작업을 합치거나 내보내는 일입니다."),
}


@dataclass(frozen=True)
class Verdict:
    kind: str
    question: tuple[str, str]     # 사람에게 물을 말(영어, 한국어)
    basis: str                    # 답이 묶이는 동작 하나


def _verdict(kind: str, basis: str, asked: str, asked_ko: str) -> Verdict:
    why, why_ko = REASONS[kind]
    return Verdict(kind, (f"May I {asked}? {why}", f"{asked_ko} {why_ko}"), basis)


def _squash(text: str) -> str:
    return " ".join(text.split())


# ── 웹 칸 ──────────────────────────────────────────────────────────────────────
_CLICK_ROLES = frozenset({"button", "link", "menuitem", "menuitemcheckbox", "menuitemradio", "option", "tab", "checkbox", "switch", "radio", "combobox", "listitem", "treeitem"})
_WEB_NAME = {
    "merge": re.compile(r"\b(?:merge pull request|squash and merge|rebase and merge|confirm (?:squash |rebase )?(?:and )?merge|enable auto-merge|merge when (?:ready|pipeline succeeds))\b|^merge$", re.I),
    "payment": re.compile(r"^(?:pay|buy|subscribe|purchase|donate|upgrade)$|\b(?:pay now|place (?:your )?order|buy now|complete (?:purchase|order|payment)|confirm (?:purchase|payment|order)"
                          r"|submit payment|authorize payment|send (?:payment|money)|start (?:my )?(?:paid )?(?:subscription|plan)|subscribe now|upgrade now|pay \$?[\d.,]+)\b", re.I),
    "delete": re.compile(r"^(?:yes,?\s*)?(?:delete|remove|destroy|erase|terminate|deactivate|discard)\b|\b(?:delete|remove|close|deactivate)\s+(?:this\s+|my\s+|the\s+)?"
                         r"(?:account|repository|repo|project|workspace|organization|team|branch|file|everything|forever|permanently)\b|\b(?:cancel|end)\s+(?:my\s+)?(?:subscription|membership|plan)\b"
                         r"|\bi understand[^.]*\b(?:delete|remove)\b", re.I),
    "secrets": re.compile(r"\b(?:reveal|show)\s+(?:the\s+)?(?:secret|token|key|password|api key)\b|\bgenerate\s+(?:a\s+)?(?:new\s+)?(?:personal access\s+)?(?:token|api key|secret)\b"
                          r"|\bcreate\s+(?:a\s+)?(?:new\s+)?(?:personal access\s+token|token|api key|secret key)\b|\bcopy\s+(?:the\s+)?(?:token|secret|api key)\b|\bregenerate\b", re.I),
}
_WEB_FIELD = re.compile(r"\b(?:card\s*number|credit\s*card|debit\s*card|cvv|cvc|security\s*code|expir(?:y|ation)\s*date|routing\s*number|iban|swift)\b", re.I)
_WEB_SECRET_URL = re.compile(
    r"/settings/(?:tokens?|keys|secrets|security|developers?|applications)\b|/account/(?:security|api|tokens)\b|/(?:api[-_]?keys?|tokens?|credentials|secrets?)(?:/|$|\?)"
    r"|console\.aws\.amazon\.com/iam|portal\.azure\.com/#[^ ]*(?:keys|secrets)|"
    r"myaccount\.google\.com/(?:security|signinoptions)|dashboard\.stripe\.com/(?:test/)?(?:apikeys|settings)", re.I)
_WEB_SECRET_HOST = re.compile(r"(?:^|\.)(?:1password|bitwarden|lastpass)\.com$|^passwords\.google\.com$", re.I)
_WEB_NAME_MAX = 200
_WHERE_MAX = 100          # 물음에 보이는 주소의 길이 - 답이 묶이는 바탕(`basis`)은 자르지 않는다
_GO = {"navigate": ("go to", "페이지로 이동해도 될까요?"), "open": ("open", "페이지를 열어도 될까요?"), "read": ("read", "페이지를 읽어도 될까요?")}


def _web_url_text(url: str) -> tuple[str, str]:
    """주소 → (호스트, 경로). 사용자 정보 · 질의 · 조각은 읽지 않는다(물음에도 싣지 않는다)."""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return "", ""
    return (parts.hostname or "").lower(), parts.path or ""


def classify_web(action: str, *, role: str = "", name: str = "", url: str = "", text: str = "") -> Optional[Verdict]:
    """웹 칸 동작 하나 → 걸리면 판정. `action` 은 click · type · navigate · open · read. click · type 은 누르는 대상의 `role` · `name`, navigate · open · read 는 `url` 을 본다.
    `text`(친 글)는 읽지 않는다 - 카드 번호 같은 글이 물음에 남지 않게."""
    host, path = _web_url_text(url)
    where = f"{host}{path}"
    shown = where if len(where) <= _WHERE_MAX else where[:_WHERE_MAX - 1] + "…"
    page, page_ko = (shown, shown) if where else ("this page", "이 페이지")
    if action in ("navigate", "open", "read"):
        if _WEB_SECRET_HOST.search(host) or _WEB_SECRET_URL.search(where):
            asked, asked_ko = _GO[action]
            return _verdict("secrets", f"{action}|{where}", f"{asked} {shown}", f"{shown} {asked_ko}")
        return None
    label = _squash(name or "")[:_WEB_NAME_MAX]
    said = text_clean.in_quotes(label, _WEB_NAME_MAX)      # 페이지가 지은 이름이라 물음의 따옴표를 닫지 못하게 한다
    if action == "type":
        if _WEB_FIELD.search(label):
            return _verdict("payment", f"type|{role}|{label}|{where}", f'type into "{said}" on {page}', f'{page_ko}의 "{said}" 칸에 입력해도 될까요?')
        return None
    if action == "click" and (role in _CLICK_ROLES or not role) and label:
        for kind in ("secrets", "payment", "delete", "merge"):
            if _WEB_NAME[kind].search(label):
                return _verdict(kind, f"click|{role}|{label}|{where}", f'click "{said}" on {page}', f'{page_ko}에서 "{said}" 항목을 눌러도 될까요?')
    return None
