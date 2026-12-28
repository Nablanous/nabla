"""이 PC 의 절대 경로 거름망 — 서버(`reports`)와 MCP 다리(`task_delegation`)가 같은 것을 쓴다(hub02-task-core 의 H2 · I1, hub08 K7).

원래 다리 모듈에 있었다. 서버의 보고 요약도 이 거름망이 필요해서 서버가 다리를 import 해야 했고, 다리는 httpx 를 읽는다. 이 모듈은 중립이다 —
`textcut` 옆에 있고 httpx 를 읽지 않으며(`import backend.reports` 가 `backend.task_delegation` 을 끌어오지 않는다는 시험이 있다), 서버와 다리가 서로를
import 하지 않는다. 클라우드 모델에게 가는 글에 로컬 경로를 남기지 않으려는 마지막 거름망이다.
"""
from __future__ import annotations

import functools
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import unquote

from backend import connection_reach, hostpath
from backend.textcut import cut_at_token

_ORIG_KNOWN_SCRATCH_ROOTS = hostpath.known_scratch_roots
_ORIG_SCRATCH_BASES = hostpath.scratch_bases
_ORIG_SCRATCH_FOLDER_NAME = hostpath.scratch_folder_name
_ORIG_INSIDE_HOME = hostpath._inside_home
_ORIG_IS_WINDOWS = hostpath.IS_WINDOWS
_ALIAS_END_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-")

_RE_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_RE_KV_SECRET = re.compile(
    r'''(?ix)(["']?(?:password|passwd|api[_-]?key|access[_-]?(?:token|key)|refresh[_-]?token|token|(?:private|secret)[_-]?key|secret|authorization)["']?\s*[:=]\s*)("[^"]*"|'[^']*'|[^\s,;}]+)'''
)
_RE_AUTH_SCHEME = re.compile(r"(?i)\b(authorization[\"']?\s*[:=]\s*[\"']?)(?:basic|digest|token|negotiate)\s+[^\s\"',;]+")
_RE_CLI_SECRET = re.compile(r"(?i)((?:--?|/)\b(?:password|api[_-]?key|token|secret)\s+)(\"[^\"]*\"|'[^']*'|\S+)")
_RE_NCK = re.compile(r"nck_[A-Za-z0-9_-]{43}")
_RE_NIV = re.compile(r"niv_[A-Za-z0-9_-]{43}")
_RE_NOSTR = re.compile(r"(?i)\b(?:nsec|ncryptsec)1[02-9ac-hj-np-z]{20,}")
_RE_TOKEN_PREFIX = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{12,}|(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{12,}|xox[baprs]-[A-Za-z0-9-]{12,}|AKIA[A-Z0-9]{16}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b"
)
_RE_MIXED_32 = re.compile(
    r"\b(?=[A-Za-z0-9_-]{32,}\b)(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[0-9])[A-Za-z0-9_-]+\b"
)
_RE_HEX_32 = re.compile(r"\b[a-fA-F0-9]{32,}\b")
_RE_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S)
# `https://열쇠@…` · `https://아이디:비밀번호@…`. 비밀번호에 든 `/` 도 읽되 `localhost:5173/@vite` 의 문 번호는 비밀번호가 아니다
_RE_URL_CRED = re.compile(r'''(?i)(https?://)(?:[^\s/?#"'<>]+|[^\s/?#:"'<>\[]+:(?!\d{1,5}(?:[/?#\s"'<>]|$))[^\s@]*)@''')
# 빈칸 없이 이어진 글에서 마지막 `@` 까지. 위의 꼴은 여기서만 찾는다 - `@` 가 없는 자리에서는 주소마다 이어진 글을 끝까지 다시 읽어 길이의 제곱으로 느려진다
_RE_NONSPACE = re.compile(r"\S+")
# 별칭 뒤(`<home>/a/b`)와 `./` · `@/` 뒤는 상대 경로라 남긴다. JSON 에 적힌 글은 줄바꿈이 `\n` 두 글자이고 구분자가 `\\` 둘이다 - 서버 경로(`\\서버\공유`)는 거기서 넷으로 시작한다
_AFTER_ALIAS = "(?<!<workspace>)(?<!<home>)(?<!<data>)(?<!<scratch>)"
# 드라이브. 붙어 적힌 것(`-IC:\sdk` · `docC:\x`)도 읽되, 낱말의 끝 글자는 JSON 의 줄바꿈(`See:\n`)과 별칭을 가리키는 주소(`file:///<home>/a`) 앞에서 드라이브가 아니다
_DRIVE = r"[a-z](?=:[\\/])(?:(?<![a-z][a-z])|(?<=[-/][a-z][a-z])|(?-i:(?<=[a-z][A-Z]))|(?=:(?:/(?!/{1,2}<)|\\(?![nrt])))):[\\/]"
_RE_ABS_PATH = re.compile(rf'''(?i)(?:{_DRIVE}|{_AFTER_ALIAS}(?:(?<![:/\w.@])|(?<=\\[nrt]))/(?!dev/null\b)[a-z0-9._-]+/'''
                          r'''|(?<!\\)(?:\\\\[a-z0-9._$-]+\\(?!\\)|\\{4,}[a-z0-9._$-]+\\))[^\n\r"'<>;,}]*''')
_RE_DRIVE = re.compile(r"([A-Za-z]):/(.+)")

# 웹 주소, 그리고 이 앱의 대화를 가리키는 주소 하나. 글자가 주소에 흔한 것뿐이라 뒤에 붙은 `,C:\…` · `)/home/…` 는 들지 않는다. 앞에서 가린 자리는 주소의 일부로 읽는다
_RE_WEB_LINK = re.compile(r"(?i)(?:(?<![a-z0-9])|(?<=\\[nrt]))(?:https?|nabla-engine-thread)://(?:<redacted>@)?(?:\[[0-9a-f:]+\]|[\w.-]+)(?::\d{1,5})?"
                          r"(?:[/?#](?:[\w.~:/?#@$&+%=-]|<(?:redacted(?::\w+)?|workspace|home|data|scratch)>)*)?")
_RE_HTTP_PATH = re.compile(r"(?i)^(https?://([\w.-]+)(?::\d+)?/).+")
_RE_HOOK_HOST = re.compile(r"(?i)^(?:[\w-]+\.)*(?:web)?hooks?\.(?=.)")
_RE_LINK_SECRET = re.compile(r"(?i)((?:key|sig|signature|credential|auth|otp|pin|pass|pwd|passwd|password|secret|token|jwt|hmac|cookie|assertion|invite)(?:=|%(?:25)*3d))[^&#<]+")
_RE_LINK_WORD = re.compile(r"[A-Za-z0-9_-]{12,}")
_RE_RUN = re.compile(r"[A-Za-z0-9]+")
_RE_RUN_PART = re.compile(r"[A-Z]?[a-z]+|[A-Z]+|\d+")

# 토큰 · 웹훅 · 경로의 꼴 가운데 `audit_text` 가 글 전체에는 대지 않는 것. 웹 주소를 남길지와 기억 동기화의 판정(`pc_home.looks_sensitive`)이 읽는다
_RE_EXTRA_TOKENS = re.compile(
    r"(?i)(?:"
    r"(?<![A-Za-z0-9])(?:sk-[A-Za-z0-9_-]{12,}"
    r"|(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{12,}"
    r"|xox[baprs]-[A-Za-z0-9-]{12,}"
    r"|xapp-[A-Za-z0-9-]{12,}"
    r"|(?:AKIA|ASIA)[A-Za-z0-9]{16}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|nck_[A-Za-z0-9_-]{43}"
    r"|niv_[A-Za-z0-9_-]{43}"
    r"|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"
    r"|AIza[0-9A-Za-z_-]{35}"
    r"|glpat-[A-Za-z0-9_-]{20,}"
    r"|hf_[A-Za-z0-9]{24,}"
    r"|npm_[A-Za-z0-9]{24,}"
    r"|(?:bot)?\d{8,12}:[A-Za-z0-9_-]{30,}"
    r"|ya29\.[A-Za-z0-9_-]{20,}"
    r"|(?:nsec|ncryptsec)1[02-9ac-hj-np-z]{20,})(?![A-Za-z0-9_-])"
    r"|(?<![A-Za-z0-9])Bearer\s+[A-Za-z0-9._~+/=-]{8,}"
    r"|(?:비번|비밀\s*번호|패스워드|암호|API\s*키|접근\s*토큰|액세스\s*토큰|리프레시\s*토큰|비밀\s*키|시크릿\s*키"
    r"|パスワード|暗証番号|APIキー|アクセストークン|シークレットキー|秘密鍵|密码|口令|密钥|访问令牌)\s*[:=：＝]\s*(\"[^\"]+\"|'[^']+'|[^\s,;}\"']+)"
    r"|(?<![A-Za-z0-9_])(?:password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|authorization)\s*[：＝]\s*(\"[^\"]+\"|'[^']+'|[^\s,;}\"']+)"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|(?<![A-Za-z0-9_-])(?:https?://)?(?:"
    r"(?:[\w-]+\.)?hooks\.slack(?:-gov)?\.com\.?(?::\d+)?/(?:services|workflows|triggers)/\S+"
    r"|(?:(?:www|ptb|canary)\.)?discord(?:app)?\.com\.?(?::\d+)?/api/(?:v\d+/)?webhooks/\S+"
    r"|(?:[\w.-]+\.webhook\.office\.com\.?(?::\d+)?/|outlook\.office(?:365)?\.com\.?(?::\d+)?/webhook/)\S+"
    r"|[\w.-]+\.(?:logic\.azure\.com|(?:environment\.)?api\.powerplatform\.com)\.?(?::\d+)?/\S*[?&]sig=[^\s\"'<>]+"
    r")"
    r")"
)
_RE_RAW_GLUED_PATH = re.compile(
    r"(?:"
    r"(?<![A-Za-z])[A-Za-z]:\\(?:[^\x00-\x7f\s\\]|[\w. -]{2,}|[\w. -]+\\[\w.-])"
    r"|(?<=[a-z0-9])[A-Z]:\\(?:[^\x00-\x7f\s\\]|[\w.-]{2,})"
    r"|(?<=[A-Za-z0-9])[a-z]:\\(?i:users|windows|program files(?: \(x86\))?|programdata|temp|tmp|home|data|inetpub|opt|var|etc)\\"
    r"|\\{2,}[\w.-]+\\[\w.$-]+"
    r"|(?i:file:///)"
    r"|(?<![A-Za-z])[A-Za-z]:/(?!/)"
    r"|(?<=[a-z0-9])[A-Z]:/(?!/)"
    r"|(?<![A-Za-z0-9_~/-])~[A-Za-z0-9_.-]{0,32}/[\w.-]+"
    r"|(?i:(?:\$HOME|\$\{HOME\}|%USERPROFILE%|%APPDATA%|%LOCALAPPDATA%)[\\/][\w.-]+)"
    r")"
)
_URL_FILE_EXTS = (
    r"pem|key|p8|p12|pfx|crt|cer|der|asc|gpg|pgp|ppk|pub|jks|keystore|kdbx"
    r"|env|ini|cfg|conf|config|ya?ml|json[cl]?|toml|xml|properties|plist|tfstate|tfvars|hcl|lock"
    r"|netrc|npmrc|pypirc|pgpass|kubeconfig|ovpn|creds|secrets?|tokens?"
    r"|txt|md|rst|log|csv|tsv|sql|sqlite3?|db|bak|old|orig|swp|har|dmp|pcap(?:ng)?"
    r"|tar|gz|tgz|bz2|xz|zst|zip|7z|rar|iso|dmg|pkg|msi|exe|dll"
    r"|sh|bash|zsh|fish|ps1|bat|cmd|py|rb|pl|m?js|cjs|ts"
    r"|pdf|hwpx?|docx?|xlsx?|pptx?|rtf|odt|ods|odp|pages|numbers|keynote"
    r"|jpe?g|png|gif|webp|heic|svg|bmp|tiff?|ico|eml|msg|vcf|ics|mbox|pst|ost|parquet"
)
_URL_SECRET_FILENAMES = (
    r"id_rsa|id_ed25519|id_ecdsa|id_dsa|authorized_keys|known_hosts"
    r"|credentials|shadow|passwd|sudoers|master\.key|kubeconfig"
)
_RE_URL_EMBEDDED_OS_PATH = re.compile(
    r"(?:"
    r"[?&](?i:file|filepath|filename|path|dir|folder|realpath|localpath)=/[\w.-]+"
    r"|/@fs/(?!<)"                                                                 # Vite 가 파일을 내주는 자리
    r"|[#?=]/(?:"
    r"(?i:(?:etc|root|var|opt|srv|tmp|private|mnt|proc|sys|Library|Volumes))/[\w.-]+"
    r"|Users/[\w.-]+"
    r"|(?:[\w.-]+/)*\.[\w-]{2,}(?![A-Za-z0-9_-])"
    rf"|(?i:[\w.-]+/(?:[\w.-]+/)*[\w.-]+\.(?:{_URL_FILE_EXTS})(?![A-Za-z0-9_]))"
    rf"|(?i:(?:[\w.-]+/)*(?:{_URL_SECRET_FILENAMES})(?![A-Za-z0-9_]))"
    r"))"
)


def _keep_prefix(m: re.Match[str]) -> str:
    return m[1] + "<redacted>"


def _replace_alias_fast(text: str, low: str, forms_desc: tuple[str, ...], alias: str) -> str:
    """단일 별칭 폼을 `re.compile` 없이 대소문자 무시 + `_ALIAS_END` 경계로 치환한다.
    호출자는 `len(low) == len(text)` 를 보장한다(유니코드 소문자 길이 확장 문자는 정규식 경로로 우회)."""
    for form in forms_desc:
        idx = low.find(form)
        if idx == -1:
            continue
        flen = len(form)
        out_parts: list[str] = []
        pos = 0
        n = len(text)
        while idx != -1:
            end = idx + flen
            if end == n or text[end] not in _ALIAS_END_CHARS:
                out_parts.append(text[pos:idx])
                out_parts.append(alias)
                pos = end
                idx = low.find(form, end)
            else:
                idx = low.find(form, idx + 1)
        if pos:
            out_parts.append(text[pos:])
            text = "".join(out_parts)
            low = text.lower()
    return text


def audit_text(text: str, *, data_root: Path, workspace=None) -> str:
    """감사 문자열은 자르기 전에 경로·인자 비밀을 가린다. 원본 도구 인자는 디스크에 쓰지 않는다."""
    if not text:
        return text
    has_sep = ("/" in text) or ("\\" in text)
    ws = workspace if isinstance(workspace, str) and workspace else None
    data_str = str(data_root)
    if not has_sep:
        if ws is None or "/" in ws or "\\" in ws:
            redactor = _audit_redactor(data_str, None)
        else:
            redactor = _audit_redactor(data_str, ws)
        if not redactor._slash_only:
            text = redactor(text)
        if (
            len(text) < 15
            and ":" not in text
            and "=" not in text
            and "@" not in text
            and "eyJ" not in text
            and not any(ch.isspace() for ch in text)
        ):
            return text
    else:
        if ws is not None:
            ws_forms = _ws_forms_lower(ws)
            if ws_forms:
                low = text.lower()
                if len(low) != len(text):
                    # 유니코드 소문자 변환 시 길이가 달라지는 문자(예: 'İ')가 있으면 원문 기준 정규식 경로를 사용한다.
                    text = _audit_redactor(data_str, ws)(text)
                elif any(f in low for f in ws_forms):
                    fixed = _fixed_pairs_tuple()
                    # data_root 나 fixed 중 하나가 ws 의 하위 경로가 아니면(대부분의 실행) ws 를 먼저 치환해도 최장 매칭 우선순위가 완전히 동일하다.
                    ws_norm = ws.replace("\\", "/").lower()
                    if any(
                        len(p) > len(ws) and ws_norm in p.replace("\\", "/").lower()
                        for p in (data_str, *(fp for fp, _ in fixed))
                    ):
                        text = _audit_redactor(data_str, ws)(text)
                    else:
                        text = _replace_alias_fast(text, low, ws_forms, "<workspace>")
                        text = _audit_redactor(data_str, None)(text)
                else:
                    text = _audit_redactor(data_str, None)(text)
            else:
                text = _audit_redactor(data_str, None)(text)
        else:
            text = _audit_redactor(data_str, None)(text)
    n = len(text)
    has_ws = any(ch.isspace() for ch in text) if n >= 8 else False
    if has_ws:
        low = text.lower()
        if "bearer" in low:
            text = _RE_BEARER.sub("Bearer <redacted>", text)
        if "authorization" in low:
            text = _RE_AUTH_SCHEME.sub(_keep_prefix, text)      # 아래 규칙은 `Authorization: Basic abc` 에서 `Basic` 만 가린다
    if ":" in text or "=" in text:
        text = _RE_KV_SECRET.sub(_keep_prefix, text)
    if has_ws and ("-" in text or "/" in text):
        text = _RE_CLI_SECRET.sub(_keep_prefix, text)
    # 연결 열쇠(D201)는 길이가 고정이라 아래 목록의 끝 `\b` 와 함께 두면 `-` 로 끝나는 열쇠(64개 중 하나)가 경계를 못 만들어 새어 나간다 — 경계 없이 따로 가린다
    if "nck_" in text:
        text = _RE_NCK.sub("<redacted>", text)
    if "niv_" in text:
        text = _RE_NIV.sub("<redacted>", text)
    # Nostr 비밀 열쇠(NIP-19 의 `nsec1…`)와 그 암호 백업(NIP-49 의 `ncryptsec1…`)은 대소문자를 섞지 않는 bech32 라 아래의 섞인 글자 규칙에
    # 걸리지 않는다(D589). 글자 묶음은 bech32 의 서른둘(1 · b · i · o 가 없다)이다
    if n >= 25 and "1" in text and "sec1" in text.lower():
        text = _RE_NOSTR.sub("<redacted>", text)
    if n >= 15 and ("-" in text or "_" in text or "AKIA" in text or "eyJ" in text):
        text = _RE_TOKEN_PREFIX.sub("<redacted>", text)
    if len(text) >= 32:
        text = _RE_MIXED_32.sub("<redacted>", text)
        text = _RE_HEX_32.sub("<redacted>", text)
    if "-----BEGIN" in text:
        text = _RE_PEM.sub("<redacted>", text)
    if "@" in text and "://" in text:
        text = hide_url_cred(text)
    # 알려진 별칭 밖의 절대 경로도 가린다. 웹 주소와 상대 경로는 남긴다.
    if "/" in text or "\\" in text:
        text = _hide_paths(text)
    return text


def hide_url_cred(text: str) -> str:
    """웹 주소에 든 열쇠와 비밀번호(`https://아이디:비밀번호@…`)를 가린다."""
    def hide_run(run: re.Match[str]) -> str:
        word = run[0]
        end = word.rfind("@") + 1
        if not end:
            return word
        return _RE_URL_CRED.sub(r"\1<redacted>@", word[:end]) + word[end:]

    return _RE_NONSPACE.sub(hide_run, text) if "@" in text else text


def carries_url_cred(text: str) -> bool:
    if "@" not in text:
        return False
    for run in _RE_NONSPACE.finditer(text):
        end = text.rfind("@", run.start(), run.end()) + 1
        if end and _RE_URL_CRED.search(text, run.start(), end):
            return True
    return False


def carries_local_path(text: str) -> bool:
    """이 PC 의 경로가 주소에 실렸거나(`?file=/etc/x`) 뒤에 붙었는가(`…/docsC:\\Users`). 퍼센트로 두 번까지 싼 것도 풀어 본다."""
    for _ in range(3):
        if _RE_RAW_GLUED_PATH.search(text) or _RE_URL_EMBEDDED_OS_PATH.search(text):
            return True
        plain = unquote(text.replace("%20", "_").replace("%2520", "%20"))
        if plain == text:
            return False
        text = plain
    return False


def _hide_paths(text: str) -> str:
    """아는 별칭 밖의 절대 경로를 그 줄의 끝까지 가린다. 웹 주소는 출처이므로 남기고, 웹훅이나 이 PC 의 경로가 든 주소는 경로와 똑같이 가린다."""
    out, at = [], 0
    for m in _RE_WEB_LINK.finditer(text) if "://" in text else ():
        glued = _RE_RAW_GLUED_PATH.search(text, m.start(), m.end() + 40)      # `https://…/docC:\Users` 는 주소의 글자가 `:` 에서 끝난다
        if not (len(m[0]) > 1000 or (glued and glued.start() < m.end()) or _RE_EXTRA_TOKENS.search(m[0]) or carries_local_path(m[0])):
            out += [_RE_ABS_PATH.sub("<path>", text[at:m.start()]), _shown_link(m[0])]
            at = m.end()
    return "".join([*out, _RE_ABS_PATH.sub("<path>", text[at:])])


def _shown_link(link: str) -> str:
    """남기는 주소에서 열쇠를 뺀 것. 이름이 열쇠인 칸(`?sig=…`)과 만든 값을 가린다: 주소 자체가 열쇠인 초대 · 재설정 · 공유 링크가 있다."""
    path = _RE_HTTP_PATH.match(link)
    if path and _RE_HOOK_HOST.match(path[2]):
        link = _keep_prefix(path)
    link = _RE_LINK_SECRET.sub(_keep_prefix, link)
    return _RE_LINK_WORD.sub(_hide_made, link)


def _made(run: str) -> bool:
    """만든 값은 글자의 종류가 자주 바뀐다. `Qwen3` · `256gb` · `KakaoTalk` 같은 이름은 그렇지 않다."""
    turns = len(_RE_RUN_PART.findall(run)) - 1
    return turns >= 2 and turns * 5 >= len(run)


def _hide_made(m: re.Match[str]) -> str:
    runs = [run for run in _RE_RUN.finditer(m[0]) if _made(run[0])]
    if sum(len(run[0]) for run in runs) < 12:
        return m[0]
    return m[0][:runs[0].start()] + "<redacted>" + m[0][runs[-1].end():]


_RE_LINK = re.compile(r"(?i)https?://\S+")
_SPOKEN = ((_RE_PEM, "<redacted>"), (_RE_BEARER, "Bearer <redacted>"), (_RE_KV_SECRET, _keep_prefix), (_RE_CLI_SECRET, _keep_prefix), (_RE_NCK, "<redacted>"), (_RE_NIV, "<redacted>"),
           (_RE_NOSTR, "<redacted>"), (_RE_TOKEN_PREFIX, "<redacted>"))


def spoken_text(text: str) -> str:
    """사람이 팀에게 직접 쓴 글(D780)에서 열쇠 꼴만 가린다. 링크 · 경로 · 커밋 id 는 그 사람이 보이려고 쓴 것이라 그대로 둔다 - `audit_text` 는 경로를 가리고 링크 안의 만든 값도 가린다."""
    for pattern, shown in _SPOKEN:
        text = pattern.sub(shown, text)
    text = hide_url_cred(text)
    # 이름 모를 열쇠(글자가 섞인 서른두 자 이상)는 링크 밖에서만 가린다 - 문서 링크의 id 가 같은 꼴이다
    out, at = [], 0
    for link in _RE_LINK.finditer(text):
        out += [_RE_MIXED_32.sub("<redacted>", text[at:link.start()]), link[0]]
        at = link.end()
    return "".join([*out, _RE_MIXED_32.sub("<redacted>", text[at:])])


def _path_forms(path: str) -> list[str]:
    """한 경로가 출력에 나타날 수 있는 꼴 — 그대로 · 슬래시 · JSON 이스케이프, 드라이브 경로면 Git Bash(`/c/…`) · WSL(`/mnt/c/…`)도."""
    slash = path.replace("\\", "/")
    forms = [path, slash, path.replace("\\", "\\\\")]
    drive = _RE_DRIVE.fullmatch(slash)
    if drive:
        letter, rest = drive.group(1).lower(), drive.group(2)
        forms += [f"/{letter}/{rest}", f"/mnt/{letter}/{rest}"]
    return forms


@functools.lru_cache(maxsize=256)
def _ws_forms_lower(path: str) -> tuple[str, ...]:
    seen: list[str] = []
    for form in _path_forms(path):
        key = form.lower()
        if len(key) >= 3 and key not in seen:
            seen.append(key)
    seen.sort(key=len, reverse=True)
    return tuple(seen)


def _compute_fixed_pairs() -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = []
    try:
        home = Path.home()
        if home != Path(home.anchor):
            pairs.append((str(home), "<home>"))
    except (RuntimeError, OSError, KeyError):
        pass
    try:
        pairs.extend((str(root), "<scratch>") for root in hostpath.known_scratch_roots())
    except Exception:  # noqa: BLE001 — 스크래치를 못 정해도 거름망은 돌아야 한다
        pass
    return tuple(pairs)


@functools.lru_cache(maxsize=32)
def _fixed_pairs_cached(_env_key: tuple) -> tuple[tuple[str, str], ...]:
    return _compute_fixed_pairs()


def _fixed_pairs_tuple() -> tuple[tuple[str, str], ...]:
    if (
        getattr(Path.home, "__qualname__", None) != "Path.home"
        or getattr(Path.home, "__module__", None) != "pathlib"
        or hostpath.known_scratch_roots is not _ORIG_KNOWN_SCRATCH_ROOTS
        or hostpath.scratch_bases is not _ORIG_SCRATCH_BASES
        or hostpath.scratch_folder_name is not _ORIG_SCRATCH_FOLDER_NAME
        or hostpath._inside_home is not _ORIG_INSIDE_HOME
        or hostpath.IS_WINDOWS is not _ORIG_IS_WINDOWS
    ):
        return _compute_fixed_pairs()
    env = os.environ
    key = (
        tuple(str(r) for r in hostpath._ROOT),
        tempfile.tempdir,
        env.get("USERPROFILE"),
        env.get("HOME"),
        env.get("HOMEDRIVE"),
        env.get("HOMEPATH"),
        env.get("PUBLIC"),
        env.get("ProgramData"),
        env.get("TEMP"),
        env.get("TMP"),
        env.get("TMPDIR"),
        env.get("USERNAME"),
        env.get("USER"),
    )
    return _fixed_pairs_cached(key)


def _fixed_pairs() -> list[tuple[str, str]]:
    """어느 Task 에나 거는 고정 짝 — 홈 폴더는 `<home>`, 에이전트 스크래치 뿌리는 `<scratch>`. 못 정하면 그 짝만 건너뛴다.
    스크래치는 만들지 않고 아는 뿌리만 쓴다(`hostpath.known_scratch_roots`, D613) — 결과를 가리는 CLI(`nabla mcp call`)가 폴더를 만들지 않게."""
    return list(_fixed_pairs_tuple())


# 별칭 짝의 뒤쪽 경계 — 뿌리 `…\work` 가 이웃 폴더 `…\work2` 의 앞 조각으로 맞아 `work2\x.py`(없는 별칭처럼 읽힌다)가 되지 않게.
# 고정 짝(홈 · 스크래치)에는 두지 않는다 — `C:\Users\someone2` 같은 이웃 이름에서도 앞 조각(사용자 이름)을 가려야 한다
_ALIAS_END = r"(?![A-Za-z0-9._-])"


class Redactor:
    """`path_redactor` 가 만든 거름망 — 부르면 글의 경로를 바꾸고, `cut` 은 가린 뒤 자른다."""

    def __init__(self, forms: dict[str, str], bounded: set[str]):
        self.forms = forms
        self._slash_only = all(("/" in f or "\\" in f) for f in forms)
        parts = [re.escape(f) + (_ALIAS_END if f in bounded else "") for f in sorted(forms, key=len, reverse=True)]
        self.pattern = re.compile("|".join(parts), re.IGNORECASE) if parts else None

    def __call__(self, text: str) -> str:
        if self.pattern is None:
            return text
        return self.pattern.sub(lambda m: self.forms.get(m.group(0).lower(), "<workspace>"), text)

    def cut(self, text: str, limit: int) -> str:
        """가린 뒤 자른다. 여기서 잘렸으면 끝의 미완 토큰(마지막 공백 뒤)을 떼고(`textcut`), 끝이 알려진 경로의 앞 조각(세 글자
        이상)이면 그것도 뗀다 — 서버가 앞에서 잘라 반 토막이 된 경로는 통째 꼴로 맞지 않고, 공백이 든 경로(`C:\\Users\\John Smith`)는
        토큰 규칙만으로는 공백 앞 조각이 남는다. 다리는 서버가 잘랐는지 다 알 수 없어 앞 조각 검사는 늘 한다."""
        out, _ = cut_at_token(self(text), limit)
        low = out.lower()
        longest = 0
        for form in self.forms:
            for k in range(min(len(form) - 1, len(low)), max(longest, 2), -1):
                if low.endswith(form[:k]):
                    longest = k
                    break
        return out[:-longest] if longest else out


@functools.lru_cache(maxsize=256)
def _build_redactor(aliases: tuple[tuple[str, str], ...], fixed: tuple[tuple[str, str], ...]) -> Redactor:
    forms: dict[str, str] = {}
    bounded: set[str] = set()
    for (path, alias), is_alias in [*((pair, True) for pair in aliases), *((pair, False) for pair in fixed)]:
        for form in _path_forms(path):
            key = form.lower()
            if len(key) >= 3 and key not in forms:
                forms[key] = alias
                if is_alias:
                    bounded.add(key)
    return Redactor(forms, bounded)


def _audit_redactor(data_root: str, workspace: str | None) -> Redactor:
    aliases: tuple[tuple[str, str], ...] = (
        ((data_root, "<data>"), (workspace, "<workspace>"))
        if workspace is not None
        else ((data_root, "<data>"),)
    )
    return _build_redactor(aliases, _fixed_pairs_tuple())


def path_redactor(conn: dict, task: dict) -> Redactor:
    """에이전트 출력에 섞인 이 PC 의 절대 경로 → 별칭(연결의 뿌리 이름 · Task 의 별칭 꼴), 홈 폴더 → `<home>`, 스크래치 뿌리 →
    `<scratch>`. 꼴은 역슬래시 · 슬래시 · JSON 이스케이프와 드라이브 경로의 Git Bash · WSL 꼴이다(`_path_forms`). 대소문자는 가리지 않고
    (Windows 에서는 같은 폴더다 — 다른 OS 에서는 더 가리는 쪽이라 안전하다) 긴 것부터 바꾼다 — 홈 안의 뿌리는 뿌리 이름이 이긴다.
    별칭 짝은 뒤쪽 경계가 있어야 맞는다(`_ALIAS_END`). 클라우드 모델에게 가는 글에 로컬 경로를 남기지 않으려는 마지막 거름망이다."""
    aliases = [(root["path"], root["name"]) for root in connection_reach.folders(conn)]
    if isinstance(task.get("workspace"), str) and isinstance(task.get("workspace_ref"), str):
        aliases.append((task["workspace"], task["workspace_ref"]))
    return _build_redactor(tuple(aliases), _fixed_pairs_tuple())
