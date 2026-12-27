"""도구 밖으로 나가는 모든 자유 글에 대한 최선 노력 비밀 가리기와 익명 꼬리표.

인벤토리는 Windows 작업 명령줄이나 Hermes 프롬프트를 아예 보내지 않는다. 이 모듈은
보내는 몇 안 되는 자유 글 필드를 위한 두 번째 방어선이고, 환경에서 읽은 식별자(프로필 ·
배포판 · 스크립트 경로 …)를 꼬리표로 바꾸는 한 곳이다."""

from __future__ import annotations

import hashlib
import re
import unicodedata

from backend.private_text import email_spans

# 민감 키 판정의 정본. 키 이름을 NFKC · 소문자로 맞추고 영숫자만 남긴 꼴(normalize_key)에 아래
# 낱말이 하나라도 들어 있으면 민감 키다 — access_token · client_secret · OPENAI_API_KEY ·
# x-api-key · Auth 같은 접두 · 접미 · 구분자 변형이 다 걸린다. dict 키(model._sanitize_dict)와
# 글 속 key=value · --flag value(아래 _KV · _FLAG)가 이 한 판정(is_sensitive_key)을 같이 쓴다.
# 넘치게 가리는 쪽을 택한다: auth 는 author · oauth 까지, token 은 tokenizer 까지 건다
SENSITIVE_KEY_WORDS = (
    "password",
    "passwd",
    "passphrase",
    "pwd",
    "secret",
    "token",
    "apikey",
    "accesskey",
    "privatekey",
    "auth",
    "bearer",
    "jwt",
    "credential",
    "cookie",
    "session",
)
# 부분 문자열로 보면 monkey · ping · footprint 같은 무해한 키까지 걸리는 짧은 낱말 — 정규화한 키
# 전체가 이것과 같을 때만 민감하다("key", "API Key" 의 Key, "--key", "pass")
SENSITIVE_KEY_EXACT = frozenset({"key", "pass", "pin", "otp", "ssn"})


def normalize_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKC", key).casefold())


def is_sensitive_key(key: object) -> bool:
    """키 이름만으로 그 값을 통째로 가려야 하는지 본다(문자열이 아닌 키는 아니다)."""
    if not isinstance(key, str):
        return False
    norm = normalize_key(key)
    return norm in SENSITIVE_KEY_EXACT or any(word in norm for word in SENSITIVE_KEY_WORDS)


# 값 하나의 문법 — 셸 낱말 하나로 읽는다:
# - 따옴표 쌍은 백슬래시 이스케이프를 존중한다(\" 나 백슬래시+실제 개행에서 값이 잘리지 않게.
#   . 는 개행을 못 잡으므로 이스케이프 쪽은 [\s\S] 다)
# - 따옴표 밖의 백슬래시는 다음 한 글자를 삼킨다 — head\ tail 은 셸에서 한 인자다
# - 맞붙은 조각("a"b'c'd, $'…')은 공백이 나올 때까지 한 낱말로 잇는다. 낱말을 끊는 공백은 셸의
#   IFS 처럼 ASCII 공백뿐이다 — NBSP 같은 유니코드 공백은 셸에서 인자를 나누지 않는다
# 해석이 불확실하면 남은 글 전체를 값으로 본다: 닫히지 않은 따옴표, { · [ 로 여는 구조 값
_DQ = r'"(?:\\[\s\S]|[^"\\])*"'
_SQ = r"'(?:\\[\s\S]|[^'\\])*'"
_REST = r"[\s\S]*\Z"
_WORD = rf"(?:\\[\s\S]|{_DQ}|{_SQ}|[^ \t\n\r\f\v\\\"'])+"
_VALUE = rf"(?:[\[{{]{_REST}|{_WORD}(?:[\"']{_REST})?|[\"']{_REST})"

# 키 후보는 낱말 문자(유니코드 — 전각 ＰＡＳＳＷＯＲＤ 도 is_sensitive_key 의 NFKC 가 맞춘다) ·
# . · - 덩어리 하나다(덩어리 중간에서 시작하지 않는다)
_KEY_START = r"(?<![\w.\-])"

# key=value · key: value · JSON 의 "key": "value" — 따옴표로 감싼 JSON 키는 키와 구분자 사이에
# 닫는 따옴표가 오고, 글 속에 한 번 더 이스케이프된 JSON 은 그 따옴표 앞에 백슬래시가 붙는다
# ({\"api_key\": \"…\"}). URL 인코딩된 구분자(%3D · %3A)도 구분자다. 이미 가린 인증
# 스킴("Bearer ***")은 다시 가리지 않아 스킴 낱말을 남긴다
_KV = re.compile(
    rf"{_KEY_START}(?P<key>[\w.\-]+)(?P<sep>(?:\\?[\"'])?\s*(?:[=:]|%3[DdAa])\s*)(?!(?i:bearer|basic) \*\*\*)(?P<val>{_VALUE})"
)
# --flag value · --flag=value · --flag = value
_FLAG = re.compile(rf"{_KEY_START}(?P<key>--?\w[\w.\-]*)(?P<sep>\s*=\s*|\s+)(?P<val>{_VALUE})")

# 인증 스킴의 토큰은 길이와 무관하게 통째로 가린다 — 짧은 토큰을 남기면 그대로 샌다.
# 키 판정보다 먼저 돌아야 "Authorization: Bearer X" 에서 Bearer 낱말이 아니라 X 가 가려진다
_AUTH_SCHEME = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+")

# URL 안의 자격 증명 - 메일 가리기보다 먼저다(먼저 가리지 않으면 `user:pass@host` 의 `pass@host` 를 주소로 읽어 `user` 가 남는다)
_URL_CREDENTIALS = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/:@]+:[^\s/@]+@")
# 위 꼴이 가린 자리(`scheme://***:***@host`) - 그 `***@host` 만 사람의 주소가 아니라 호스트를 남긴다. 맨 `***@example.test` 는 주소째 가린다
_URL_MASKED = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://\*\*\*:\*\*\*@")
# 아래 옛 꼴이 도메인으로 읽던 꼬리(`codex@0.120.0` 의 `.0` · 호스트 라벨의 `_`) - 주소와 함께 가려 그 꼴의 예전 결과(`***`)와 같게 한다
_DOMAIN_TAIL = re.compile(r"[\w-]*(?:\.[\w-]+)*")
# 주소 자리 맨 앞의 키와 구분자(`key=alice@example.com` 의 `key=`)
_KEY_PREFIX = re.compile(r"(?P<key>[\w.\-]+)(?:=|%3[DdAa])")


def _address_spans(text: str) -> list[tuple[int, int]]:
    """가릴 주소 자리 - 판정은 화면과 같은 `backend.private_text.email_spans`(RFC 5322 atext · 따옴표 로컬 부분 · 국제화 도메인)다(D703).
    옛 꼴만 쓰면 `review-owner!private@example.test` 의 `private@example.test` 만 가려 `review-owner!***` 가 남았다.
    주소 자리 맨 앞에 민감 키가 붙어 있으면(`key=alice@example.com`) 키 · 값 쌍의 키라 남긴다(`key=***`) - 민감하지 않은 앞머리(`alice=bob@…`)와
    주소 가운데의 키(`review-owner!token=private@…`)는 로컬 부분일 수 있어 통째로 가린다. URL 자격 증명을 가린 `scheme://***:***@host` 는 호스트를 남긴다."""
    hosts = {m.end() - len("***@") for m in _URL_MASKED.finditer(text)}
    spans = []
    for start, end in email_spans(text):
        if start in hosts:
            continue
        key = _KEY_PREFIX.match(text, start, end)
        spans.append((key.end() if key and is_sensitive_key(key.group("key")) else start, _DOMAIN_TAIL.match(text, end).end()))
    return spans


_PATTERNS: list[re.Pattern[str]] = [
    # 메일 주소 - 주소 전체는 `_address_spans` 가 잡는다. 이 꼴은 그 판정이 주소로 보지 않는 자리(끝자리 한 글자 `pkg@1.2.3` · 호스트 라벨의 `_`)를 더한다
    re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    # 잘 알려진 토큰 접두사
    re.compile(r"\b(sk-[A-Za-z0-9_-]{8,}|sk-ant-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{16,}|xox[abprs]-[A-Za-z0-9-]{8,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,})"),
    # 긴 불투명 블롭: 32+ 자리 hex, 또는 40+ 자리 문자+숫자 혼합 (슬래시는 빼서 경로는 살린다)
    re.compile(r"\b[0-9a-fA-F]{32,}\b"),
    re.compile(r"\b(?=[A-Za-z0-9+_-]*\d)(?=[A-Za-z0-9+_-]*[A-Za-z])[A-Za-z0-9+_-]{40,}={0,2}"),
]

# 출력 필드의 기본 길이 상한: 자를 때는 마지막 한 자를 생략 부호(…)로 쓴다
DEFAULT_LIMIT = 240
# 이보다 긴 글은 식별자도 짧은 설명도 아니다 — 패턴을 돌리지 않고 통째로 가린다
# (값 안의 쌍을 다시 찾는 _pair_spans 는 쌍이 빽빽한 입력에서 길이의 제곱으로 느려진다 —
# 4096 자에서 0.3 초 남짓이다)
MAX_SCAN = 4096


def _pair_spans(pattern: re.Pattern[str], text: str) -> list[tuple[int, int]]:
    """pattern 이 찾은 key · 값 쌍 가운데 키가 민감한 것의 값 자리.

    민감하지 않은 키의 값 안에도 쌍이 숨어 있을 수 있어(foo=password=x, url=…?token=x)
    그 값의 첫 글자부터 다시 찾는다 — 값을 통째로 건너뛰면 그 안의 비밀이 샌다."""
    spans = []
    at = 0
    while (m := pattern.search(text, at)) is not None:
        if is_sensitive_key(m.group("key")):
            spans.append((m.start("val"), m.end()))
            at = m.end()
        else:
            at = m.start("val")
    return spans


def _inert_quoted_locals(text: str, addresses: list[tuple[int, int]]) -> str:
    """키 · 값 판정이 읽을 같은 길이의 글 - 따옴표 로컬 부분(`"review token=west"@…` 의 `"review token=west"`)을 `a` 로 덮는다. 그 안의 `token=` 과
    닫는 따옴표를 키 · 값으로 읽으면 닫히지 않은 따옴표 값이 글 끝까지 이어져 뒤 문장까지 가렸다. 도메인과 그 뒤는 그대로 둔다(자리가 같아 모은 자리를 원문에 쓴다)."""
    out, at = [], 0
    for start, end in addresses:
        if start >= at and text[start] == '"':
            local_end = text.rfind("@", start, end)
            out += [text[at:start], "a" * (local_end - start)]
            at = local_end
    out.append(text[at:])
    return "".join(out)


def _mask_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """겹치거나 맞닿은 자리를 하나로 합쳐 자리마다 `***` 하나로 바꾼다."""
    merged: list[list[int]] = []
    for start, end in sorted(s for s in spans if s[1] > s[0]):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    out, at = [], 0
    for start, end in merged:
        out += [text[at:start], "***"]
        at = end
    out.append(text[at:])
    return "".join(out)


def sanitize_field(text: str, limit: int = DEFAULT_LIMIT) -> str:
    """모든 가리기 패턴을 적용하고, 공백을 한 칸으로 접고, 길이를 limit 으로 자른다.

    가릴 자리(주소 · 민감 키의 값 · 토큰 · 블롭)는 한 글에서 모두 모아 겹치거나 맞닿은 자리를 합친 뒤 한 번에 바꾼다(D703) - 차례대로 바꾸면 앞의
    가리기가 뒤 판정의 실마리를 지운다. 주소를 먼저 바꾸면 `config=token=alice@example.test/opaque-suffix` 의 `token=` 이 사라져 값의 꼬리
    `/opaque-suffix` 가 남고, 키 · 값을 먼저 바꾸면 `review-owner!token=private@example.test` 의 앞머리 `review-owner!token=` 가 남는다."""
    out = str(text)
    if len(out) > MAX_SCAN:
        return "***"
    out = _URL_CREDENTIALS.sub(r"\1***:***@", _AUTH_SCHEME.sub(r"\1 ***", out))
    addresses = _address_spans(out)
    pairs_view = _inert_quoted_locals(out, addresses)
    spans = addresses + _pair_spans(_KV, pairs_view) + _pair_spans(_FLAG, pairs_view)
    spans += [m.span() for pat in _PATTERNS for m in pat.finditer(out)]
    out = _mask_spans(out, spans)
    out = " ".join(out.split())
    if len(out) > limit:
        out = out[: limit - 1] + "…"
    return out


def anon_tag(kind: str, value: str) -> str:
    """환경에서 읽은 식별자를 `<kind>-<sha1 앞 8자리>` 꼬리표로 바꾼다.

    같은 값은 언제나 같은 꼬리표라(실행이 달라도) 화면이 키로 쓰고 오류 항목과 줄을 맞춰 볼 수
    있다. kind 도 해시에 넣는다 — 같은 이름의 프로필과 배포판이 같은 꼬리표로 묶여 보이지 않게.
    소금 없는 해시라 원래 이름을 짐작하는 사람은 후보를 해시해 맞춰 볼 수 있다 — 감추기가
    아니라 익명 라벨이다(문서 §8)."""
    digest = hashlib.sha1(f"{kind}\x00{value}".encode("utf-8", "surrogatepass")).hexdigest()[:8]
    return f"{kind}-{digest}"
