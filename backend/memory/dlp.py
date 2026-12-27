"""기억에 들어가기 전의 DLP 거름망(D717) — 비밀 · 자격 · 민감한 개인정보를 가리고, 가린 뒤에도 남으면 저장하지 않게 알린다.

run 끝 자동 저장(`capture.py`)은 모델의 출력과 사람의 질문을 사람이 보기 전에 기억으로 옮긴다. 기억은 다음 세션의 프롬프트로 다시 실리고 고른 임베딩
끝점으로 나갈 수 있으므로, 그 길에 비밀이 한 번 들어가면 여러 곳으로 퍼진다. 그래서 세 겹으로 막는다.

1. **가리기(`scrub`).** 이 모듈의 높은 확신 패턴(공급자 토큰 · 개인 열쇠 · 환경변수 꼴의 비밀 대입 · 주민등록번호 · 카드 번호(Luhn) · 메일 · 전화)을
   먼저 `<redacted:종류>` 로 바꾸고, 이어 감사 거름망(`backend/redact.audit_text` - Bearer · `key=value` 비밀 · 연결 열쇠 · 긴 무작위 토큰 · URL 자격 ·
   이 PC 의 절대 경로)을 지난다.
2. **다시 재기(`findings`).** 가린 글을 같은 탐지기로 한 번 더 잰다. 무엇이든 남으면 그 글은 저장하지 않는다(`Scrubbed.clean` 이 거짓) — 패턴끼리 겹쳐 하나가
   다른 것을 덜 가린 경우를 닫는 쪽으로 받는다.
3. **비밀이 많은 글.** 높은 확신 비밀을 `SECRET_HEAVY` 개 넘게 가린 글은 저장하지 않는다 — 그런 글은 설정 파일 · 자격 목록을 옮긴 것이고 가린 나머지에
   남길 뜻이 적다.

넓게 잡는 쪽이다 — 놓친 비밀은 퍼지지만 더 가린 낱말은 기억의 한 줄을 덜 정확하게 할 뿐이다. 값 자체는 어디에도 적지 않는다(가린 종류와 개수만 돌려준다).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

#: 이보다 많은 높은 확신 비밀을 가린 글은 저장하지 않는다
SECRET_HEAVY = 8

# 낱말의 왼쪽 끝. `\b` 는 한글도 글자로 세어 `키는sk-…를` 처럼 조사나 앞말에 붙은 열쇠를 놓친다
_L = r"(?<![A-Za-z0-9_])"
_VALUE = r"""("[^"\n]{4,}"|'[^'\n]{4,}'|[^\s,;'"}\]]{6,})"""

#: 높은 확신 비밀 — (종류, 패턴). 순서대로 가린다(개인 열쇠 블록이 그 안의 긴 글자열보다 먼저다). 끝을 재지 않는다 — `-` 로 끝나는 열쇠와 뒤에 `_` 가 붙은 열쇠도 열쇠다
_SECRETS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)"
                               r"|PuTTY-User-Key-File-\d.*?(?:Private-MAC:\s*[0-9a-fA-F]+|\Z)", re.S)),
    ("aws_key", re.compile(_L + r"(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA)[A-Z0-9]{16}(?![A-Za-z0-9])")),
    ("google_key", re.compile(_L + r"(?:AIza[0-9A-Za-z_-]{35}|ya29\.[A-Za-z0-9_-]{20,})")),
    ("github_token", re.compile(_L + r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("gitlab_token", re.compile(_L + r"glpat-[A-Za-z0-9_-]{20,}")),
    ("slack_token", re.compile(_L + r"(?:xox[a-z]|xapp)-[A-Za-z0-9-]{10,}")),
    ("telegram_token", re.compile(_L + r"(?:bot)?\d{8,12}:[A-Za-z0-9_-]{30,}")),
    ("webhook", re.compile(r"(?i)https://(?:hooks\.slack(?:-gov)?\.com/(?:services|workflows|triggers)"
                           r"|(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks|[a-z0-9-]+\.webhook\.office\.com)/[^\s\"'<>)]+")),
    ("stripe_key", re.compile(_L + r"(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("api_key", re.compile(_L + r"sk-(?:ant-|proj-|or-)?[A-Za-z0-9_-]{16,}")),
    ("npm_token", re.compile(_L + r"npm_[A-Za-z0-9]{36}")),
    ("hf_token", re.compile(_L + r"hf_[A-Za-z0-9]{30,}")),
    ("jwt", re.compile(_L + r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("nabla_key", re.compile(_L + r"(?:(?:nck|niv)_[A-Za-z0-9_-]{43}|nbo_(?:at|rt|cs)_[A-Za-z0-9]{48})")),
    ("nostr_key", re.compile(r"(?i)" + _L + r"(?:nsec|ncryptsec)1[02-9ac-hj-np-z]{20,}")),
    ("url_credentials", re.compile(r"(?i)" + _L + r"[a-z][a-z0-9+.-]{1,20}://[^\s/@:]+:[^\s/@]+@")),
    ("bearer", re.compile(r"(?i)" + _L + r"(?:Bearer\s+[A-Za-z0-9._~+/=-]{12,}|Authorization[\"'`*]*\s*[:=]\s*[\"']?(?:Basic|Digest|Token)\s+[^\s,;\"']+)")),
    # 사람이 적는 꼴 — `비밀번호: …` · `**Password:** …` · `PIN 번호 = 1234`. 짧은 값도 비밀이다. 이름과 값이 한 줄에 있다
    ("password", re.compile(
        r"""(?i)(?:비밀\s?번호|비번|패스워드|암호|パスワード|暗証番号|密码|口令|(?<![A-Z0-9_.-])(?:password|passwd|passcode|pwd|pin(?=[^\S\n]*(?:번호|code|number)?[^\S\n]*[:：=＝][^\S\n]*\d{4})))"""
        r"""(?:[^\S\n]*(?:번호|code|number))?["'`*_]{0,3}[^\S\n]*[:：=＝][^\S\n]*[`*_]{0,3}[^\S\n]*(?!<redacted)("[^"\n]+"|'[^'\n]+'|[^\s,;"'`]{4,})""")),
    # 명령줄의 인자 — `--password hunter2`
    ("argument", re.compile(r"""(?i)(?<![\w-])--?(?:password|passwd|pwd|api[_-]?key|access[_-]?token|token|secret)[^\S\n]+(?![-<])("[^"\n]+"|'[^'\n]+'|[^\s"']+)""")),
    # 환경변수 · 설정 꼴의 대입 — 이름에 KEY · TOKEN · SECRET · PASSWORD 가 든 칸의 값(`OPENAI_API_KEY=…`, `"db_password": "…"`). 이름은 그 앞머리에서만 읽기 시작한다 —
    # 띄어쓰기 없는 긴 줄에서 자리마다 다시 읽으면 64KB 에 몇 초가 걸린다
    ("assignment", re.compile(
        r"""(?i)(?<![A-Z0-9_.-])[A-Z0-9_.-]*(?:api[_-]?key|access[_-]?key|secret|token|passwd|password|pwd|credentials?|private[_-]?key|client[_-]?secret)"""
        r"""["'`*_]{0,3}\s*[:=]\s*[`*_]{0,3}\s*(?!<redacted)""" + _VALUE)),
)

#: 민감한 개인정보 — (종류, 패턴, 추가 검사)
_RRN = re.compile(r"(?<!\d)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\s?-?\s?[1-8]\d{6}(?!\d)")      # 줄표 없이 이어 쓴 것도
_CARD = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")
_EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})*\.[A-Za-z]{2,24}\b")
_PHONE = re.compile(r"(?<![\w+])(?:\+82[-.\s]?1[016789]|01[016789])[-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)"
                    r"|(?<![\w+])\+\d{1,3}[-.\s]\(?\d{1,4}\)?(?:[-.\s]\d{2,4}){2,3}(?!\d)")


def _luhn(text: str) -> bool:
    digits = [int(c) for c in text if c.isdigit()]
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


_PII: tuple[tuple[str, re.Pattern[str], Optional[Callable[[str], bool]]], ...] = (
    ("national_id", _RRN, None),
    ("card_number", _CARD, _luhn),
    ("email", _EMAIL, None),
    ("phone", _PHONE, None),
)


@dataclass(frozen=True)
class Scrubbed:
    """가린 글과 가린 종류(같은 종류는 한 번) · 가린 높은 확신 비밀의 수. `clean` 이 거짓이면 저장하지 않는다."""
    text: str
    kinds: tuple[str, ...]
    secrets: int
    residual: tuple[str, ...]

    @property
    def clean(self) -> bool:
        return not self.residual and self.secrets <= SECRET_HEAVY


def _mark(kind: str) -> str:
    return f"<redacted:{kind}>"


def findings(text: Optional[str]) -> list[str]:
    """그 글에 남은 비밀 · 개인정보의 종류(같은 종류는 한 번). 가린 표시(`<redacted…>`)는 다시 잡지 않는다."""
    if not text:
        return []
    out: list[str] = []
    for kind, pattern in _SECRETS:
        if kind not in out and pattern.search(text):
            out.append(kind)
    for kind, pattern, check in _PII:
        if kind not in out and any(check is None or check(m.group(0)) for m in pattern.finditer(text)):
            out.append(kind)
    return out


def _hide(kind: str, pattern: re.Pattern[str], text: str, check: Optional[Callable[[str], bool]] = None) -> tuple[str, int]:
    """그 종류를 가린 글과 가린 개수."""
    hidden = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal hidden
        if check is not None and not check(m.group(0)):
            return m.group(0)
        hidden += 1
        # 값을 묶은 패턴(대입)은 이름을 남기고 값만 가린다 — `OPENAI_API_KEY=<redacted:assignment>`
        keep = m.group(0)[: m.start(1) - m.start(0)] if pattern.groups else ""
        return keep + _mark(kind)

    return pattern.sub(repl, text), hidden


_LONG_WORD = re.compile(r"https?://[^\s<>\"']+|(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{32,}")


def _random(word: str) -> bool:
    """이름 없이 적은 열쇠로 보이는 긴 글자열인가 — 32자 넘는 16진수이거나, 대문자 · 소문자 · 숫자가 섞인 20자 넘는 토막이 있다. 줄표로 이은 제목
    (`2026-12-23-Weekly-Review-of-the-Project`)과 주소는 아니다."""
    if word.startswith("http"):
        return False
    if re.fullmatch(r"[0-9a-fA-F]+", word):
        return not word.isdigit()
    return any(len(part) >= 20 and part.upper() != part != part.lower() and any(c.isdigit() for c in part) for part in re.split("[-_]", word))


def hide_secrets(text: str) -> str:
    """비밀 · 주민등록번호 · 카드 번호만 가린 글. 저장하지 않고 주인에게 자기 글을 찾아 주는 쪽(`notes.py`)이 쓴다 — 메일 · 전화 · 주소는 남긴다."""
    for kind, pattern in _SECRETS:
        text = _hide(kind, pattern, text)[0]
    for kind, pattern, check in _PII:
        if kind not in ("email", "phone"):
            text = _hide(kind, pattern, text, check)[0]
    return _hide("token", _LONG_WORD, text, _random)[0]


def scrub(text: Optional[str], *, data_root: Optional[Path] = None, workspace: Optional[str] = None) -> Scrubbed:
    """가린 글(모듈 설명의 1 · 2 · 3). `data_root` 를 주면 감사 거름망이 이 PC 의 경로(데이터 뿌리 · 작업 폴더 · 홈)를 별칭으로 바꾼다."""
    text = (text or "").replace("\x00", "")
    kinds: list[str] = []
    secrets = 0
    for kind, pattern in _SECRETS:
        text, hidden = _hide(kind, pattern, text)
        secrets += hidden
        if hidden:
            kinds.append(kind)
    for kind, pattern, check in _PII:
        text, hidden = _hide(kind, pattern, text, check)
        if hidden:
            kinds.append(kind)
    if data_root is not None:
        from backend import redact

        # 감사 거름망은 긴 hex(커밋 SHA · 기억 id)도 가린다 — 가린 것으로 적되 "비밀이 많은 글" 의 수에는 넣지 않는다
        before = text
        text = redact.audit_text(text, data_root=data_root, workspace=workspace)
        if text.count("<redacted>") > before.count("<redacted>") and "masked" not in kinds:
            kinds.append("masked")
    return Scrubbed(text=text, kinds=tuple(kinds), secrets=secrets, residual=tuple(findings(text)))
