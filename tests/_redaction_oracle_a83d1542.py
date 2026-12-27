"""잣대: a83d1542(PR #663 의 재검토 머리 13250ee7 의 트리)의 `app_connections` 수집기를 바이트 그대로 옮긴 것이다(R6-B 2).

하드 스톱의 비밀 경로(`backend/app_connections.py`)는 더 엄하게만 바꾼다 - 지금의 수집기가 이 잣대보다 덜 모으면 느슨해진 것이다
(`test_app_connections.py` 의 차분 시험이 견준다). 고치지 않는다. 키링을 읽는 `redaction_values` 는 옮기지 않았다(정의 하나를 읽는 `_redact_definition` 과
JSON 칸의 `_redact_json` 이 잣대다).
"""
# ruff: noqa
from __future__ import annotations

import json
import re
from typing import Any, NamedTuple as _NamedTuple, Optional
from urllib.parse import urlsplit

#: Custom 정의에서 값을 지우는 인자 · 머리 · env · 질의 · DSN 의 이름표 - 이 낱말은 이름표 어디에 들어도 비밀 꼴이다(다리의 `app_server._SECRETISH` 의 낱말에
#: `passphrase` · `passcode` · `creds` · `bearer` · `session` · `cookie` 를 더했다 - `--api-key=<값>` · `--api-key <값>` 꼴)
_REDACT_ARG = re.compile(r"(token|key|secret|passw|passphrase|passcode|creds|auth|credential|bearer|session|cookie)", re.IGNORECASE)
#: 값 자체가 인증 머리의 꼴(`Bearer <토큰>` · `Basic <b64>`) - 머리 · env 의 이름이 비밀 꼴이 아니어도(`X-Upstream: Bearer <토큰>`) 그 값은 자격이다
_AUTH_SCHEME = re.compile(r"\s*(?:bearer|basic|token|digest|bot|apikey)\s+\S", re.IGNORECASE)
#: 짧아서 낱말로 설 때만 비밀 꼴인 이름표 낱말(`DB_PASS` · `--pw` · `GITHUB_PAT` · `githubPat` · SAS 질의의 `sig`) - `PATH` · `bypass` · `SIGNAL` 은 아니다.
#: `pwd` 는 낱말의 끝이어도 된다(`PGPWD`)
_REDACT_WORDS = frozenset({"pass", "pwd", "pw", "pat", "sig"})
_LABEL_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
#: 다른 글 안의 주소(env 값 · 인자 - `postgres://<사용자>:<암호>@<호스트>/<db>` 같은 DSN 도 이 꼴이다)
_URL_IN = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^\s\"'<>]+")
#: 주소의 머리에서 사용자 정보의 암호를 `@` 까지 그대로 읽는 꼴 - 암호에 싸지 않은 `/` · `?` · `#` 가 들면 `urlsplit` 은 사용자 정보를 보지 못한다
_RAW_USERINFO = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^:/?#@\s]*:([^@\s]*)@")
#: 인자 가운데 흘림표 이름(`--read-only` · `-y`) - 소문자 낱말을 `-` 로 이은 꼴이라 무작위 키 꼴로 읽지 않는다
_FLAG = re.compile(r"--?[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
#: 뿌리가 있는 경로(드라이브 `C:\` · `C:/`, `/`, UNC `\\`, `~/`, `./` · `../`)
_ROOTED = re.compile(r"(?:[A-Za-z]:[\\/]|[\\/]|~(?:[\\/]|\Z)|\.\.?[\\/])")
#: 판 이름과 판(`mcp-server-kubernetes@2.1.0` · `@scope/server@latest` · `mcp-server-git==2024.1.15`) - 무작위 키가 아니다
_PACKAGE = re.compile(r"(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*"
                      r"(?:@(?:[~^]?\d[\w.+-]*|latest|next|beta|alpha|canary|rc)|(?:==|>=|<=|~=)\d[\w.+-]*)")
#: 경로의 끝 구간이 확장자를 단 파일 이름인 꼴(`token2024.json`)
_FILE_NAME = re.compile(r"[^\\/]*[^\\/.]\.[A-Za-z][A-Za-z0-9]{0,7}")
#: `이름=값` 짝의 꼴 - base64 끝의 `=` 채움(`<키>==`)은 짝이 아니다
_PAIR = re.compile(r"[^=]+=(?!=|$).*", re.DOTALL)
#: JSON 칸(OAuth 토큰 · client 자격)에서 값을 지우는 열쇠 - 이름이 비밀로 끝나는 것(`access_token` · `refresh_token` · `client_secret` · `api_key` …).
#: `token_type` · `token_endpoint` 같은 비밀 아닌 칸은 고르지 않는다(그 값 `Bearer` · 주소를 지우면 설명이 망가진다)
_REDACT_JSON_KEY = re.compile(r"(?:^|_)(?:token|secret|password|passwd|key)$", re.IGNORECASE)
#: 조각(공백으로 나눈 값 · URL 의 경로 구간 · 질의 값)과 Custom 정의의 값은 이 길이부터 지운다 - 짧은 조각은 글에 흔한 낱말이다(다리의 `_Secrets.add` 와 같은 기준).
#: 자격 값(`Redactions.names`)도 이 길이부터다
REDACT_PIECE_MIN = 8
#: 이름표 없는 Custom 정의 값(머리 · env 값, 주소의 경로 구간 · 질의 값)을 자격으로 읽는 꼴 - 이만큼 길고 글자와 숫자가 섞였다(무작위 키의 꼴).
#: `production` · `application/json` · 앱의 호스트 같은 낱말은 자격이 아니다
CREDENTIAL_SHAPE_MIN = 16


class Redactions(_NamedTuple):
    """엔진 Chat 의 중계가 지울 값. `text` 는 글(설명 · 스키마의 값 · 결과)에서 지우는 값 전부 - 다리의 결과 거르개와 같이 Custom 정의의 머리 · env 값과 주소도
    든다(그 가운데 무엇이 비밀인지 Nabla 는 모른다). `names` 는 그 가운데 자격으로 읽히는 값이다 - 이름은 호출의 길이라 지울 수 없어 그 값이 든 도구를 빼야
    하는데, 낱말(`production`)이나 호스트(`context7`)로 멀쩡한 도구를 빼지 않으려고 따로 둔다(R3-660 1 의 재검토). 두 집합 모두 값과 그 JSON escape 꼴이다."""
    text: frozenset
    names: frozenset

    def __or__(self, other: "Redactions") -> "Redactions":              # type: ignore[override]
        return Redactions(self.text | other.text, self.names | other.names)


class _Collected:
    def __init__(self) -> None:
        self.text: set[str] = set()
        self.names: set[str] = set()


def _credential_shaped(value: str) -> bool:
    return len(value) >= CREDENTIAL_SHAPE_MIN and any(c.isalpha() for c in value) and any(c.isdigit() for c in value)


def _secret_label(name: Any) -> bool:
    """이름표(머리 · env 의 이름, 흘림표, 질의 · DSN · JSON 의 이름)가 비밀 꼴인가 - `_REDACT_ARG` 의 낱말이 어디에 들었거나 `_REDACT_WORDS` 가 낱말로 섰다."""
    text = str(name)
    if _REDACT_ARG.search(text):
        return True
    return any(word in _REDACT_WORDS or word.endswith("pwd") for word in (w.lower() for w in _LABEL_WORD.findall(text)))


def _path_shaped(value: str) -> bool:
    """파일 경로의 꼴 - 구분자가 있고 마지막 구간이 확장자를 단 파일 이름이다(`C:\\keys\\token.json` · `./server.py` · `/srv/app/index.js`). 주소는 아니다.
    무작위 키(base64 의 `/` 를 품어도)는 확장자로 끝나지 않는다."""
    if "://" in value:
        return False
    parts = re.split(r"[\\/]", value)
    return len(parts) > 1 and _FILE_NAME.fullmatch(parts[-1]) is not None


def _rooted(value: str) -> bool:
    return "://" not in value and _ROOTED.match(value) is not None


def _path_like(value: str) -> bool:
    """경로 꼴(파일이든 폴더든) - 뿌리가 있거나(`_ROOTED`), 확장자로 끝나거나(`_path_shaped`), 구분자가 있고 어느 구간도 무작위 키 꼴이 아니며 base64 의 표지
    (`+` · 끝의 `=`)가 없다(`owner/repo-2024-tools`). 폴더 경로(`C:\\Users\\<사용자>\\projects` - 사용자 이름에 숫자가 든다)는 통째로는 무작위 키 꼴이라도 자격이
    아니다(merge1 census 1 · 66 의 재검사 - 파일 시스템 · git 앱의 결과 경로가 `[redacted]` 가 되고 도구가 빠졌다). 그 구간은 `_key_segments` 가 따로 본다."""
    if "://" in value:
        return False
    if _rooted(value) or _path_shaped(value):
        return True
    parts = re.split(r"[\\/]", value)
    return len(parts) > 1 and "+" not in value and not value.endswith("=") and not any(_credential_shaped(part) for part in parts)


def _key_segments(out: _Collected, value: str) -> None:
    """경로 꼴 값의 구간 가운데 무작위 키 꼴인 것(`/home/<사용자>/.keys/<키>`)은 자격이다 - 확장자를 단 파일 이름과 판 이름은 아니다."""
    for part in re.split(r"[\\/]", value):
        if _credential_shaped(part) and not _FILE_NAME.fullmatch(part) and not _PACKAGE.fullmatch(part):
            _redact_forms(out, part, REDACT_PIECE_MIN, True)


def _redact_forms(out: _Collected, value: Any, minimum: int, credential: Optional[bool]) -> None:
    """값 하나와 그 꼴들을 더한다 - 퍼센트로 푼 꼴과 퍼센트로 싼 꼴(`quote` · `quote_plus` - 주소의 질의 · 사용자 정보는 싼 채 정의에 들고 앱은 어느 쪽으로든
    되비춘다, merge1 census 59), 그리고 그 각각이 JSON 글 안에 들어갔을 때의 꼴(따옴표 · 역슬래시 · 제어 문자 · 비 ASCII 를 escape 한 것)이다. 꼴도 `minimum`
    자부터다. `credential` 이 참이면(이름표 · 자격 칸) 자격에도, `None` 이면(이름표 없는 정의 값) 꼴이 자격일 때만 자격에도, 거짓이면 글에만 더한다."""
    from urllib.parse import quote, quote_plus, unquote, unquote_plus

    if not isinstance(value, str) or len(value) < max(1, minimum):
        return
    plain = {value, unquote(value), unquote_plus(value)}
    # 짝 없는 서러게이트(JSON 의 `\ud800`)도 UTF-8 로 싸지 못해 오류를 내지 않게 `surrogatepass` 로 싼다 - 그 오류는 그 에이전트의 앱 전부를 503 으로 닫았다
    wrapped = {form for base in plain for form in (base, quote(base, safe="", errors="surrogatepass"), quote(base, errors="surrogatepass"),
                                                   quote_plus(base, safe="", errors="surrogatepass"), quote_plus(base, errors="surrogatepass"))}
    forms = {escaped for form in wrapped for escaped in (form, json.dumps(form)[1:-1], json.dumps(form, ensure_ascii=False)[1:-1])
             if len(escaped) >= max(1, minimum)}
    out.text.update(forms)
    if len(value) >= REDACT_PIECE_MIN and (credential is True or (credential is None and _credential_shaped(value))):
        out.names.update(forms)


def _redact_pieces(out: _Collected, value: Any, credential: Optional[bool]) -> None:
    if isinstance(value, str):
        for part in value.split():
            if part != value:
                _redact_forms(out, part, REDACT_PIECE_MIN, credential)


#: 머리 꼴의 글(`Authorization: Bearer <값>` · `Authorization:Bearer <값>`)의 이름 - 값은 콜론 뒤를 `strip` 한 것이다(값을 정규식으로 잡으면 안쪽 공백이
#: 길 때 게으른 수량자가 제곱으로 돈다 - 32000 칸에 3.8초였다)
_HEADER_NAME = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9_-]*)\s*:(?!//)")


def _redact_header(out: _Collected, value: Any) -> None:
    """머리 꼴의 글(인자 · env 값) - 이름이 비밀 꼴이거나 값이 인증 머리의 꼴(`_AUTH_SCHEME`)이면 값 전체와 그 조각이 자격이다(`Bearer` 같은 짧은 낱말은 조각의
    길이 기준에서 빠진다). 값의 `이름=값` 짝(`Cookie: a=1; sid=<값>`)의 값도 자격이다."""
    shaped = _HEADER_NAME.match(value) if isinstance(value, str) else None
    rest = value[shaped.end():].strip() if shaped is not None else ""
    if not rest or not (_secret_label(shaped.group(1)) or _AUTH_SCHEME.match(rest)):
        return
    _redact_forms(out, rest, REDACT_PIECE_MIN, True)
    _redact_pieces(out, rest, True)
    _redact_pairs(out, rest, True)


def _redact_shaped(out: _Collected, value: Any) -> None:
    """이름표 없는 정의 글(인자)과 그 조각 가운데 무작위 키 꼴인 것만 자격으로 더한다 - 흘림표 이름 · 경로(`_path_like` - 그 구간은 `_key_segments`) · 주소 ·
    `이름=값` 짝 · 판 이름(`<패키지>@2.1.0`)은 아니다(주소는 `_redact_urls_in`, 짝은 `_redact_pairs`). 낱말 · 패키지 이름은 더하지 않는다(글에서도 지우지 않는다)."""
    if not isinstance(value, str):
        return
    for part in {value, *value.split()}:
        if not _credential_shaped(part) or _FLAG.fullmatch(part) or "://" in part or _PAIR.fullmatch(part) or _PACKAGE.fullmatch(part):
            continue
        if _path_like(part):
            _key_segments(out, part)
        else:
            _redact_forms(out, part, REDACT_PIECE_MIN, True)


def _redact_pairs(out: _Collected, value: Any, credential: bool = False) -> None:
    """DSN · 질의 꼴의 `이름=값` 짝(`host=db password=<값>` · `Server=x;Password=<값>;` · `--pat=<값>`) - 글 전체가 자격이면(`Cookie: sid=<값>`) 값은 자격이고,
    이름이 비밀 꼴이면 흘림표의 값과 같이 무엇이든 자격이고(`_redact_flag_value`), 아니면 값이 무작위 키 꼴일 때 자격이다."""
    if not isinstance(value, str) or "=" not in value:
        return
    # 공백으로도 나눈 짝(`host=db password=<값>`)과 `;` · `&` 로만 나눈 짝(`Password=a b c;` · `Authorization=Bearer <값>` - 값에 공백이 든다)을 모두 본다
    chunks = set(re.split(r"[;&\s]+", value)) | {chunk.strip() for chunk in re.split(r"[;&]", value)}
    for chunk in chunks:
        name, eq, piece = chunk.partition("=")
        name = name.strip()
        if not eq:
            continue
        piece = piece.strip("\"'")
        if credential:
            _redact_forms(out, piece, REDACT_PIECE_MIN, True)
        elif _secret_label(name):
            _redact_flag_value(out, piece)
        else:
            _redact_shaped(out, piece)


def _redact_secret_tree(out: _Collected, value: Any, depth: int = 0) -> None:
    """비밀 꼴 열쇠 밑의 값 전부 - 글과 숫자(그 글)는 깊이와 상관없이 자격이다(`{"credentials": [{"value": <값>}]}`)."""
    if depth > 16:
        return
    if isinstance(value, str):
        _redact_forms(out, value, REDACT_PIECE_MIN, True)
        _redact_pieces(out, value, True)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        _redact_forms(out, str(value), REDACT_PIECE_MIN, True)
    elif isinstance(value, dict):
        for item in value.values():
            _redact_secret_tree(out, item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _redact_secret_tree(out, item, depth + 1)


def _redact_secret_json(out: _Collected, value: Any) -> None:
    """비밀 꼴 이름표(env · 머리의 이름, 흘림표)의 값이 JSON 글이면 그 안의 글과 숫자도 모두 자격이다(`--credentials '{"value": <값>}'`) - 비밀 꼴 열쇠 밑과 같다."""
    if isinstance(value, str) and value.lstrip()[:1] in ("{", "["):
        try:
            _redact_secret_tree(out, json.loads(value))
        except (ValueError, RecursionError):
            pass


#: 이름 · 값 짝 객체(`[{"name": "Authorization", "value": <값>}]` - 머리 목록의 흔한 꼴)에서 이름을 싣는 열쇠와 값을 싣는 열쇠. 열쇠의 대소문자는 가리지 않는다
#: (`{"Name": …, "Value": …}` · `{"key": …, "val": …}` 도 같은 짝이다, merge1 독립 검사 P3) - 더 모으기만 한다
_PAIR_NAME_KEYS = ("name", "key", "header")
_PAIR_VALUE_KEYS = ("value", "val")


def _redact_leaves(out: _Collected, items: list, depth: int) -> None:
    """JSON 안의 글 잎(비밀 꼴이 아닌 열쇠 밑 · 목록의 글)은 맨 인자와 같은 규칙을 지난다(`_redact_args` - 주소 · `이름=값` 짝 · 머리 꼴 글 · 무작위 키 꼴 ·
    그 안의 JSON · 목록 안 비밀 꼴 흘림표의 다음 글). 값이 인증 머리의 꼴(`Bearer <값>`)이면 머리 · env 값과 같이 그 값과 조각이 자격이다(merge1 census k1 의
    마지막 재검사 P2 - 비밀 꼴 열쇠 밑만 보아 `{"value": <무작위 키>}` · `{"upstream": "Bearer <값>"}` 이 어디에도 모이지 않았다)."""
    _redact_args(out, items, depth)
    for item in items:
        if isinstance(item, str) and _AUTH_SCHEME.match(item):
            _redact_forms(out, item, REDACT_PIECE_MIN, True)
            _redact_pieces(out, item, True)


def _redact_embedded(out: _Collected, value: Any, depth: int = 0) -> None:
    """env · 머리 값과 인자(`--config '{"braveApiKey": …}'` · `--config=<JSON>` - Smithery CLI 의 문서 꼴)에 든 JSON(서비스 계정 JSON 도) - 이름이 비밀 꼴인
    열쇠 밑의 값은 글이든 목록 · 객체 안이든 자격이다(`_redact_secret_tree`, merge1 census 재검사 P1). 그 밖의 글 잎은 맨 인자와 같은 규칙을 지나고
    (`_redact_leaves`), 이름 칸이 비밀 꼴인 이름 · 값 짝 객체(`{"name": "X-Api-Key", "value": <값>}`)의 값은 비밀 꼴 열쇠 밑과 같다."""
    if depth > 16:
        return
    if isinstance(value, str):
        if value.lstrip()[:1] not in ("{", "["):
            return
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return
    if isinstance(value, dict):
        for name, item in value.items():
            if _secret_label(name):
                _redact_secret_tree(out, item, depth + 1)
            elif isinstance(item, str):
                _redact_leaves(out, [item], depth + 1)
            elif isinstance(item, (dict, list)):
                _redact_embedded(out, item, depth + 1)
        if any(isinstance(key, str) and key.casefold() in _PAIR_NAME_KEYS and isinstance(label, str) and _secret_label(label)
               for key, label in value.items()):
            for key, item in value.items():
                if isinstance(key, str) and key.casefold() in _PAIR_VALUE_KEYS:
                    _redact_secret_tree(out, item, depth + 1)
    elif isinstance(value, list):
        _redact_leaves(out, value, depth + 1)
        for item in value:
            if isinstance(item, (dict, list)):
                _redact_embedded(out, item, depth + 1)


def _redact_url(out: _Collected, value: Any, *, embedded: bool = False) -> None:
    """주소 전체는 글에서만 지운다(호스트 · 경로의 낱말로 도구를 빼지 않는다). 경로 구간 · 질의 값은 조각이다 - 질의의 이름이 비밀 꼴이면 자격이다. 사용자 정보의
    암호(`https://<사용자>:<암호>@` · DSN `postgres://<사용자>:<암호>@`)는 자격이고, 사용자 칸은 무작위 키 꼴일 때만 자격이다(`https://<토큰>@github.com` -
    `postgres` 같은 사용자 이름은 지우지 않는다). `embedded` 는 env 값 · 인자 안의 주소다 - 경로 구간은 무작위 키 꼴일 때만 더한다(정의의 `url` 은 다리와 같이
    조각을 모두 글에서 지운다). 이름표 없는 질의 값은 어느 주소에서든 글에서 지우고 무작위 키 꼴이면 자격이다."""
    from urllib.parse import parse_qsl

    if not isinstance(value, str):
        return
    _redact_forms(out, value, REDACT_PIECE_MIN, False)
    try:
        parts = urlsplit(value)
        segments = [seg for seg in parts.path.split("/") if seg]
        query = parse_qsl(parts.query) + parse_qsl(parts.fragment)
        user, password = parts.username, parts.password
    except ValueError:
        return
    if password:
        _redact_forms(out, password, REDACT_PIECE_MIN, True)
    raw = _RAW_USERINFO.match(value)                                      # 싸지 않은 `/` · `?` · `#` 가 든 암호(`postgres://u:ab/cd@h`) - `urlsplit` 은 그것을 경로로 읽는다
    if raw and any(mark in raw.group(1) for mark in "/?#"):
        _redact_forms(out, raw.group(1), REDACT_PIECE_MIN, True)
    _redact_shaped(out, user)
    for piece in segments:
        if embedded:
            _redact_shaped(out, piece)
        else:
            _redact_forms(out, piece, REDACT_PIECE_MIN, None)
    for name, piece in query:                                             # 이름표 없는 질의 값은 어디의 주소든 글에서 지운다(무작위 키 꼴이면 자격)
        if not _secret_label(name):
            _redact_forms(out, piece, REDACT_PIECE_MIN, None)
    for name, piece in query:
        if _secret_label(name):
            _redact_forms(out, piece, REDACT_PIECE_MIN, True)


def _redact_urls_in(out: _Collected, value: Any) -> None:
    """글(env · 머리 값, 인자) 안의 주소마다 `_redact_url`."""
    if isinstance(value, str) and "://" in value:
        for found in _URL_IN.findall(value):
            _redact_url(out, found, embedded=True)


def _redact_flag_value(out: _Collected, value: str) -> None:
    """비밀 꼴 흘림표의 값(`--api-key <값>` · `--api-key=<값>` · 짝 `password=<값>`)과 그 조각은 무엇이든 자격이다 - 경로(`--token-file <경로>`) · 방식 낱말
    (`--auth-mode interactive`) · 흘림표 꼴(`--api-key -hunterword`)도 그렇다. 하드 스톱의 비밀 경로라 `feat/release-stack`(769ad356)의 규칙보다 느슨하게 하지
    않는다(그 규칙이 이 값을 자격으로 읽었다 - 경로 · 낱말을 자격에서 빼는 것은 주인의 승인을 기다린다, D661 「남은 것」). 값이 JSON 이면 그 안의 글과
    숫자도 모두 자격이다(`--credentials '{"key": <값>}'`)."""
    _redact_forms(out, value, REDACT_PIECE_MIN, True)
    _redact_pieces(out, value, True)
    _redact_secret_json(out, value)


def _redact_definition(out: _Collected, raw: str) -> None:
    """Custom MCP 정의(키링의 `definition`) - 무엇이 비밀인지는 정의가 말하지 않으므로 꼴로 고른다(merge1 census 1).

    - 머리 · env 값은 모두 글에서 지운다(다리의 결과 거르개와 같다). 이름이 비밀 꼴이면(`_secret_label` - `DB_PASS` · `PGPWD` · `GITHUB_PAT` · `X-Session` …)
      그 값과 조각이 자격이고, 값이 인증 머리의 꼴(`Bearer <값>`)이어도 그렇다. 아니면 무작위 키 꼴인 것만 자격이다. 값 안의 주소(사용자 정보의 암호 · 경로
      구간 · 질의), DSN 꼴의 `이름=값` 짝, 머리 꼴의 글(그 안의 쿠키 짝도), JSON(비밀 꼴 열쇠 밑과 맨 인자처럼 읽는 그 밖의 글 잎 - `_redact_embedded`)도 본다.
    - 정의의 주소(`url`)는 `_redact_url` 이다.
    - 인자마다 그 안의 주소 · `이름=값` 짝 · 머리 꼴의 글(`--header "Authorization: Bearer <값>"`)을 보고, 무작위 키 꼴인 인자(이름표 없는 자리 인자 ·
      흘림표가 무엇이든 그 다음 인자)와 조각은 자격이다 - 경로 꼴의 인자(`_path_like`, 폴더도)와 판 이름은 통째로는 아니고 무작위 키 꼴인 구간만 자격이다.
      비밀 꼴 인자(다리와 같은 낱말이 든 인자 · 비밀 꼴 흘림표 `--pat` · `--pw`)의 `=` 뒤는 자격이고, `=` 가 없으면 인자 자체는 글에서 지우고(다리와 같다) 다음
      인자를 무엇이든 자격으로 지운다(`--api-key <값>` - 다리의 `_bind` 는 그 꼴을 놓친다, D661 「남은 것」). 경로 · 방식 낱말 · 흘림표 꼴의 다음 인자도
      그렇다 - 769ad356 의 규칙이고 하드 스톱의 비밀 경로라 느슨하게 하지 않는다(`_redact_flag_value`).
    - 정의의 나머지(명령 · 패키지 이름 · 흘림표 이름 · 경로)는 비밀이 아니다. 무작위 키 꼴이 아닌 이름표 없는 자리 인자는 알아볼 수 없다(D661 「남은 것」)."""
    try:
        server = json.loads(raw)
    except ValueError:
        _redact_forms(out, raw, REDACT_PIECE_MIN, None)
        return
    if not isinstance(server, dict):
        return
    for container in ("headers", "env"):
        values = server.get(container)
        for name, value in (values.items() if isinstance(values, dict) else ()):
            credential = True if _secret_label(name) or (isinstance(value, str) and _AUTH_SCHEME.match(value)) else None   # `X-Upstream: Bearer <값>` 도
            _redact_forms(out, value, REDACT_PIECE_MIN, credential)
            _redact_pieces(out, value, credential)
            _redact_urls_in(out, value)
            _redact_pairs(out, value, credential is True)
            _redact_header(out, value)
            _redact_embedded(out, value)
            if credential is True:
                _redact_secret_json(out, value)
    _redact_url(out, server.get("url"))
    _redact_args(out, server.get("args") if isinstance(server.get("args"), list) else [])


def _redact_args(out: _Collected, args: list, depth: int = 0) -> None:
    """인자 목록(정의의 `args`, JSON 안의 글 목록 · 글 잎 - `_redact_leaves`)의 규칙 - `_redact_definition` 의 셋째 항목이다. `depth` 는 JSON 안의 깊이다."""
    for index, arg in enumerate(args):
        if not isinstance(arg, str):
            continue
        _redact_urls_in(out, arg)
        _redact_pairs(out, arg)
        _redact_header(out, arg)                                          # `Authorization: Bearer <값>`(mcp-remote 의 `--header` 꼴) - 머리 값과 그 조각은 자격이다
        _redact_shaped(out, arg)
        _redact_embedded(out, arg, depth)                                 # `--config '{"braveApiKey": <값>}'` - 인자 자체가 JSON 이다
        _redact_embedded(out, arg.partition("=")[2], depth)               # `--config={"apiKey": <값>}`
        if not (_REDACT_ARG.search(arg) or (arg.startswith("-") and _secret_label(arg.partition("=")[0]))):
            continue
        if "=" in arg:                                                    # `--api-key=<값>`
            _redact_flag_value(out, arg.partition("=")[2])
            continue
        _redact_forms(out, arg, REDACT_PIECE_MIN, None)                   # 다리와 같이 이름표 자체도 글에서 지운다 - 무작위 키 꼴이면(경로여도) 자격이다(769ad356 과 같다)
        _redact_pieces(out, arg, None)
        following = args[index + 1] if index + 1 < len(args) else None   # `--api-key <값>` · `--pat <값>` - 값이 다음 인자다(비밀 꼴 경로의 다음 인자 · 흘림표 꼴도 같다)
        if isinstance(following, str):
            _redact_flag_value(out, following)


def _redact_json(out: _Collected, value: Any, key: str = "", depth: int = 0) -> None:
    """JSON 칸(OAuth 토큰 · client 자격)에서 이름이 비밀 꼴인 열쇠의 글 값 - 그 꼴(`access_token` · `refresh_token` · `client_secret` …)은 짧아도 지운다."""
    if depth > 16:
        return
    if isinstance(value, dict):
        for name, item in value.items():
            _redact_json(out, item, str(name), depth + 1)
    elif isinstance(value, list):
        for item in value:
            _redact_json(out, item, key, depth + 1)
    elif isinstance(value, str) and _REDACT_JSON_KEY.search(key):
        _redact_forms(out, value, 1, True)
        _redact_pieces(out, value, True)

