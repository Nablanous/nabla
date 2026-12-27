"""트리 전체의 비밀 · 식별자 검사 — 폴더 하나나 커밋 하나를 통째로 잰다(리팩터 계획 15절 C2-11).

    python scripts/tree_secret_scan.py <폴더>  --gitleaks <gitleaks> [--config-ref origin/dev]   # 내보낸 트리 같은 폴더
    python scripts/tree_secret_scan.py <커밋>  --gitleaks <gitleaks> [--config-ref origin/dev]   # 커밋(기본 HEAD)의 git archive 를 스스로 푼다
    python scripts/tree_secret_scan.py HEAD --no-gitleaks --summary-only                        # gitleaks 없이, 건수만

하나라도 걸리면 종료 코드 1, 설정 오류는 2 다. 재는 것:
  (1) gitleaks `dir` 0건 — 설정은 검사받는 트리가 아니라 `--config-ref` 커밋의 `.gitleaks.toml` 에서 꺼낸다(없으면 기본 규칙). 트리 안의
      `.gitleaksignore` 는 그 자체로 실패이고 gitleaks 에도 읽히지 않는다.
  (2) 공급자 꼴 리터럴 0 — 키 꼴의 글자가 소스에 이어 붙어 있으면 걸린다. 시험은 값을 쪼갠 리터럴로 런타임에 지어 바이트까지 같게 만든다.
      값의 꼴이 목적인 줄(사양의 공개 시험 벡터)만 그 줄의 `gitleaks:allow` 와 까닭으로 빠진다. 까닭 없는 표지는 그 자체로 걸린다.
  (3) 식별자 — 해시 표(`scripts/oss_identifiers.json`, dev 전용)의 ASCII 낱말 해시와 한글 2~4자 부분 문자열 해시, 표의 꼴 규칙(개인 메일 주소 ·
      비공개 저장소 주소). 파일 내용과 상대 경로의 이름 조각을 같이 댄다. 표가 없거나 비거나 범주가 빠지면 설정 오류다(`--no-identifiers` 로만 건너뛴다).
  (4) 실제 tailnet 꼴(`tail0000` 같은 자리표시는 통과)과 표의 이름이 든 홈 경로 꼴
  (5) 워크플로 파일의 `self-hosted`
  (6) 공개판에 싣지 않기로 한 경로(`EXCLUDED_EXPORT_PATHS` — MCP 처리 코드 `backend/mcp/`, owner 2026-11-14 19:02 결정)가 내보내는 쪽에 있다
(3)~(6) 의 범위는 폴더면 그 안의 모든 파일, 커밋이면 그 커밋의 매니페스트가 내보내는 경로(`open` 과 `overlay` 원본)다(매니페스트가 없는 커밋은 전부).
(1)·(2) 와 `.gitleaksignore` 는 늘 트리 전체다.

값은 어디에도 찍지 않는다 — 출력은 `경로:줄: 규칙` 뿐이고 gitleaks 도 `--redact` 로 돌려 그 보고서에서 경로 · 줄 · 규칙 이름만 읽는다.
표준 라이브러리 · git · 받은 gitleaks 만 쓴다(공개판에도 실린다).
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

REPO = Path(__file__).resolve().parents[1]
IDENTIFIERS_NAME = "scripts/oss_identifiers.json"
MANIFEST_NAME = "scripts/oss_manifest.json"
GITLEAKS_CONFIG_NAME = ".gitleaks.toml"
DEFAULT_GITLEAKS_CONFIG = "[extend]\nuseDefault = true\n"
GITLEAKS_FLAGS = ("--redact", "--no-banner", "--no-color", "--exit-code", "0", "--log-level", "error")
IGNORE_FILE_NAME = ".gitleaksignore"
WORKFLOW_DIR = ".github/workflows/"
# (6) 공개판으로 나가면 안 되는 경로의 앞 조각 — MCP 처리 코드는 공개판에 싣지 않는다(owner 2026-11-14 19:02 결정, 매니페스트는 dev_only)
EXCLUDED_EXPORT_PATHS = ("backend/mcp/",)

# 식별자 표가 빠짐없이 가져야 하는 범주(F12): 개인 계정(GitHub 로그인 · 메일 주소 · Windows 사용자 이름), PC 이름, 실제 tailnet, 관리자 실명, 비공개 저장소 주소
REQUIRED_CATEGORIES = ("account-github", "account-email", "account-windows", "pc-name", "tailnet-host", "admin-name", "private-repo")

# (2) 공급자 꼴 — 이어 붙은 리터럴만 잡는다. 정규식 소스(`[A-Za-z0-9]{16,}` 꼴)는 `[` 에서 끊겨 걸리지 않는다.
# (이름, 꼴, 그 꼴에 반드시 드는 글자) — 그 글자가 하나도 없는 파일에는 꼴을 돌리지 않는다(트리 전체를 꼴마다 훑으면 느리다)
PROVIDER_SHAPES = (
    ("anthropic-key", r"sk-ant-(?:api|admin|oat)\d{2}-[A-Za-z0-9_-]{8,}", ("sk-ant-",)),
    ("openai-key", r"\bsk-(?:proj|svcacct|admin)-[A-Za-z0-9_-]{16,}|\bsk-[A-Za-z0-9]{32,}\b", ("sk-",)),
    ("openrouter-key", r"\bsk-or-v1-[0-9a-f]{32,}", ("sk-or-",)),
    ("github-token", r"\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}", ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_")),
    ("aws-access-key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", ("AKIA", "ASIA")),
    ("google-api-key", r"\bAIza[0-9A-Za-z_-]{35}", ("AIza",)),
    ("slack-token", r"\bxox[abprs]-[A-Za-z0-9-]{10,}", ("xox",)),
    ("stripe-key", r"\b[rs]k_(?:live|test)_[A-Za-z0-9]{16,}", ("k_live_", "k_test_")),
    ("supabase-key", r"\bsb_(?:secret|publishable)_[A-Za-z0-9_-]{16,}", ("sb_secret_", "sb_publishable_")),
    ("jwt", r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}", ("eyJ",)),
    ("huggingface-token", r"\bhf_[A-Za-z0-9]{30,}", ("hf_",)),
    ("gitlab-token", r"\bglpat-[A-Za-z0-9_-]{20,}", ("glpat-",)),
    ("npm-token", r"\bnpm_[A-Za-z0-9]{36}\b", ("npm_",)),
    ("xai-key", r"\bxai-[A-Za-z0-9]{40,}", ("xai-",)),
    ("webhook-secret", r"\bwhsec_[A-Za-z0-9+/=]{20,}", ("whsec_",)),
    ("nabla-connection-key", r"nck_[A-Za-z0-9_-]{43}", ("nck_",)),
    ("nabla-invite-link", r"niv_[A-Za-z0-9_-]{43}", ("niv_",)),
    ("nostr-secret-key", r"\bnsec1[02-9ac-hj-np-z]{58}\b", ("nsec1",)),
    ("private-key-block", r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----", ("PRIVATE KEY-----",)),
)
_PROVIDER = tuple((name, re.compile(pattern), hints) for name, pattern, hints in PROVIDER_SHAPES)

# (4) 실제 tailnet — `tail` 뒤 16진 넷 이상. 한 글자 되풀이(`tail0000`)나 차례로 이은 글자(`tail1234` · `tailabcdef`)는 자리표시로 본다
_TAILNET = re.compile(r"(?i)\btail([0-9a-f]{4,12})\.ts\.net\b")
# ASCII 대소문자만 접어 `".ts.net" in text.lower()` 와 모든 유니코드 코드포인트에서 완전히 같은 판정을 유지한다(`re.I` 단독은 ſ 등을 접어 달라진다)
_TS_NET_HINT = re.compile(r"\.ts\.net", re.IGNORECASE | re.ASCII)
_HOME = re.compile(r"(?i)(?:\b[a-z]:[\\/]+users[\\/]+|(?<![\w.])/home/|(?<![\w.])/mnt/[a-z]/users/|(?<![\w.])/users/)([A-Za-z0-9._-]+)")
# `"users" in text.lower()` · `"/home/" in text.lower()` 와 모든 유니코드 코드포인트에서 100% 동등한 무할당 ASCII 힌트
_HOME_USERS_HINT = re.compile(r"users", re.IGNORECASE | re.ASCII)
_HOME_SLASH_HOME_HINT = re.compile(r"/home/", re.IGNORECASE | re.ASCII)
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_PIECE = re.compile(r"[A-Za-z0-9]+")
_HANGUL = re.compile(r"[가-힣]{2,}")
_ALLOW = "gitleaks" + ":allow"    # 쪼개 쓴다 — 이 줄 자체가 까닭 없는 표지로 읽히지 않게
_REASON = re.compile(r"[^\W\d_]{2,}")


def is_placeholder_tailnet(hex_part: str) -> bool:
    digits = [int(ch, 16) for ch in hex_part.lower()]
    return len(set(digits)) == 1 or all(b - a == 1 for a, b in zip(digits, digits[1:]))


def allow_reason_ok(line: str) -> bool:
    """`gitleaks:allow` 뒤에 까닭(글자 둘 이상의 낱말)이 있는가."""
    return _REASON.search(line.split(_ALLOW, 1)[1]) is not None


@dataclass(frozen=True, order=True)
class Finding:
    path: str
    line: int
    rule: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}"


class SetupError(RuntimeError):
    pass


# ── 식별자 표 ──────────────────────────────────────────────────────────
@dataclass
class Identifiers:
    words: dict[str, str]               # sha256(소문자 낱말) → 범주
    hangul: dict[str, str]              # sha256(한글 2~4자) → 범주
    shapes: list[tuple[str, str, re.Pattern]] = field(default_factory=list)   # (규칙 이름, 범주, 꼴)
    # 꼴에 걸려도 통과하는 값 하나하나의 sha256(소문자) — 상류 고지 원문의 저자 주소처럼 그대로 실어야 하는 글. 경로가 아니라 값 단위다
    shape_allow: frozenset = frozenset()
    # 이름이 있어야 하는 줄 하나하나의 (경로, 그 줄 그대로의 sha256) — 저작권 표시처럼 권리자의 이름을 적는 자리다. 같은 이름도 다른 줄 · 다른 파일에서는 걸린다
    line_allow: frozenset = frozenset()

    @classmethod
    def from_data(cls, data: dict) -> "Identifiers":
        if not isinstance(data, dict) or data.get("schema") != 1:
            raise SetupError("the identifier table needs `schema: 1`")
        words, hangul, shapes = {}, {}, []
        for key, into in (("words", words), ("hangul", hangul)):
            for entry in data.get(key, []):
                digest, category = entry.get("sha256"), entry.get("category")
                if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or not category:
                    raise SetupError(f"identifier table: a `{key}` entry needs a sha256 and a category")
                into[digest] = category
        allow = set()
        for entry in data.get("shapes", []):
            name, category, regex = entry.get("id"), entry.get("category"), entry.get("regex")
            if not (name and category and regex):
                raise SetupError("identifier table: a shape needs an id, a category and a regex")
            shapes.append((name, category, re.compile(regex)))
        for entry in data.get("shape_allow", []):
            digest, why = entry.get("sha256"), entry.get("why")
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or not why:
                raise SetupError("identifier table: a shape_allow entry needs a sha256 and a why")
            allow.add(digest)
        lines = set()
        for entry in data.get("line_allow", []):
            path, digest, why = entry.get("path"), entry.get("sha256"), entry.get("why")
            if not path or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or not why:
                raise SetupError("identifier table: a line_allow entry needs a path, a sha256 and a why")
            lines.add((path, digest))
        table = cls(words, hangul, shapes, frozenset(allow), frozenset(lines))
        if not words or not hangul:
            raise SetupError("the identifier table is empty; an empty list would pass every tree")
        missing = [c for c in REQUIRED_CATEGORIES if c not in table.categories()]
        if missing:
            raise SetupError(f"the identifier table has no entry for: {', '.join(missing)}")
        return table

    @classmethod
    def load(cls, path: Path) -> "Identifiers":
        if not path.is_file():
            raise SetupError(f"the identifier table {path.name} is missing; pass --no-identifiers to skip the identifier checks on purpose")
        return cls.from_data(json.loads(path.read_text(encoding="utf-8")))

    def categories(self) -> Counter:
        return Counter([*self.words.values(), *self.hangul.values(), *(category for _, category, _ in self.shapes)])


def _sha(word: str) -> str:
    return hashlib.sha256(word.lower().encode("utf-8")).hexdigest()


def line_sha(line: str) -> str:
    """`line_allow` 의 줄 해시 — 글자 그대로다(대소문자를 가린다)."""
    return hashlib.sha256(line.rstrip("\r").encode("utf-8")).hexdigest()


def word_candidates(token: str) -> Iterable[str]:
    """낱말 하나 → 대조할 글자들: 낱말 전체와, `.` `_` `-` 로 가른 조각을 넷까지 이은 창(`a.b-c` 의 `b-c` · `a.b`)."""
    yield token
    pieces = [(m.start(), m.end()) for m in _PIECE.finditer(token)]
    for i in range(len(pieces)):
        for j in range(i, min(i + 4, len(pieces))):
            yield token[pieces[i][0]:pieces[j][1]]


_MISS = object()
_PREFILTER_CASE_FLAGS = re.IGNORECASE | re.ASCII
try:
    import re._parser as _re_parser
except ImportError:  # pragma: no cover - Python <3.11 폴백(프리필터 없이 원본 정규식 실행)
    _re_parser = None


def _pure_literal_prefix(nodes) -> tuple[str, bool]:
    """`nodes` 의 모든 일치 경로가 최상위 플래그 변경 없이 반드시 시작하는 리터럴 접두를 뽑는다.
    범위 플래그(`(?i:...)` · `(?a:...)` · `(?u:...)` 등)가 붙은 그룹을 만나면 보수적으로 멈춘다."""
    buf: list[str] = []
    for op, av in nodes:
        if op is _re_parser.LITERAL:
            buf.append(chr(av))
        elif op is _re_parser.SUBPATTERN:
            _, add_f, del_f, inner = av
            if add_f or del_f:
                return "".join(buf), False
            prefix, complete = _pure_literal_prefix(inner)
            buf.append(prefix)
            if not complete:
                return "".join(buf), False
        else:
            return "".join(buf), False
    return "".join(buf), True


def _required_literal_candidates(nodes) -> list[tuple[str, tuple[str, ...]]]:
    """정규식 AST(`re._parser`)에서 구조 귀납으로 보수적 필요조건 리터럴 후보 `(prefix, alts)` 를 수집한다.
    범위 플래그(`add_flags`/`del_flags`) · 선택 수량자(`?`/`*`/`{0,n}`) · 부정 전후방탐색 · 문자집합 ·
    와일드카드 등 최상위 플래그 동등성이 보장되지 않는 노드는 모두 건너뛰어 false negative 가 구조적으로
    생길 수 없게 한다."""
    out: list[tuple[str, tuple[str, ...]]] = []
    lit_buf: list[str] = []
    repeat_ops = (_re_parser.MAX_REPEAT, _re_parser.MIN_REPEAT, getattr(_re_parser, "POSSESSIVE_REPEAT", None))
    atomic_op = getattr(_re_parser, "ATOMIC_GROUP", None)

    def flush_lit() -> None:
        if lit_buf:
            s = "".join(lit_buf)
            lit_buf.clear()
            if len(s) >= 2:
                out.append((s, ()))

    def handle_branch(branches) -> None:
        prefix = "".join(lit_buf)
        lit_buf.clear()
        if branches:
            branch_prefixes = [_pure_literal_prefix(b)[0] for b in branches]
            if all(branch_prefixes):
                uniq = tuple(dict.fromkeys(branch_prefixes))
                if len(prefix) >= 1:
                    out.append((prefix, uniq))
                elif len(uniq) == 1 and len(uniq[0]) >= 2:
                    out.append((uniq[0], ()))
                elif len(uniq) <= 16 and min(len(a) for a in uniq) >= 2:
                    out.append(("", uniq))
        if len(prefix) >= 2:
            out.append((prefix, ()))

    for op, av in nodes:
        if op is _re_parser.LITERAL:
            lit_buf.append(chr(av))
            continue
        if op is _re_parser.BRANCH:
            handle_branch(av[1])
            continue
        if op is _re_parser.SUBPATTERN:
            _, add_f, del_f, inner = av
            if add_f or del_f:
                flush_lit()
                continue
            if len(inner) == 1 and inner[0][0] is _re_parser.BRANCH:
                handle_branch(inner[0][1][1])
                continue
            flush_lit()
            out.extend(_required_literal_candidates(inner))
            continue
        flush_lit()
        if op in repeat_ops:
            min_count, _, inner = av
            if min_count >= 1:
                out.extend(_required_literal_candidates(inner))
        elif atomic_op is not None and op is atomic_op:
            out.extend(_required_literal_candidates(av))
    flush_lit()
    return out


def _shape_prefilter(pattern: re.Pattern | str) -> Optional[re.Pattern]:
    """정규식 AST 에서 최상위 플래그 변경 없이 모든 일치에 반드시 나타나는 보수적 필요조건 리터럴 앵커를 뽑는다.
    플래그 동등성이나 필요조건을 보장할 수 없으면 `None` 을 돌려 원본 정규식을 그대로 실행한다."""
    if _re_parser is None:
        return None
    compiled = re.compile(pattern) if isinstance(pattern, str) else pattern
    if compiled.flags & re.LOCALE:
        return None
    try:
        parsed = _re_parser.parse(compiled.pattern, compiled.flags)
    except Exception:
        return None
    top_flags = parsed.state.flags
    if (top_flags & re.LOCALE) or ((top_flags & re.ASCII) and (top_flags & re.UNICODE)):
        return None
    candidates = _required_literal_candidates(parsed)
    if not candidates:
        return None

    def score(item: tuple[str, tuple[str, ...]]) -> tuple[int, int, int]:
        prefix, alts = item
        min_len = len(prefix) + (min(len(a) for a in alts) if alts else 0)
        return (1 if prefix else 0, min_len, -len(alts))

    prefix, alts = max(candidates, key=score)
    expr = re.escape(prefix) + ("(?:" + "|".join(re.escape(a) for a in alts) + ")" if alts else "")
    return re.compile(expr, top_flags & _PREFILTER_CASE_FLAGS)


class Matcher:
    def __init__(self, table: Identifiers):
        self.table = table
        self._hangul_cache: dict[str, Optional[str]] = {}
        self._word_cache: dict[str, Optional[str]] = {}
        self._low_cache: dict[str, Optional[str]] = {}
        self._clean_tokens: set[str] = set()
        self._dirty_tokens: dict[str, str] = {}
        self._clean_hangul: set[str] = set()
        self._dirty_hangul: dict[str, str] = {}
        self._shapes = tuple((category, pattern, _shape_prefilter(pattern)) for _, category, pattern in table.shapes)
        self._hangul = self._lookup_hangul
        self._token = self._token_category

    def _lookup_hangul(self, word: str) -> Optional[str]:
        cached = self._hangul_cache.get(word, _MISS)
        if cached is not _MISS:
            return cached
        found = self.table.hangul.get(_sha(word))
        self._hangul_cache[word] = found
        return found

    def _lookup_word(self, lowered: str) -> Optional[str]:
        cached = self._word_cache.get(lowered, _MISS)
        if cached is not _MISS:
            return cached
        found = self.table.words.get(hashlib.sha256(lowered.encode("utf-8")).hexdigest())
        self._word_cache[lowered] = found
        return found

    def _token_category(self, token: str) -> Optional[str]:
        """낱말 하나의 범주 — 낱말과 그 조각 창 가운데 처음 걸리는 것. 같은 낱말과 조각은 캐시가 한 번만 해시한다."""
        lowered = token.lower()
        cached = self._low_cache.get(lowered, _MISS)
        if cached is not _MISS:
            return cached
        category = self._lookup_word(lowered)
        if not category and ("." in lowered or "_" in lowered or "-" in lowered):
            pieces = [(m.start(), m.end()) for m in _PIECE.finditer(lowered)]
            for i in range(len(pieces)):
                start = pieces[i][0]
                for j in range(i, min(i + 4, len(pieces))):
                    candidate = lowered[start:pieces[j][1]]
                    if candidate == lowered:
                        continue
                    category = self._lookup_word(candidate)
                    if category:
                        break
                if category:
                    break
        self._low_cache[lowered] = category
        return category

    def _hangul_run(self, run: str) -> Optional[str]:
        length = len(run)
        for i in range(length):
            for n in (2, 3, 4):
                if i + n <= length:
                    found = self._lookup_hangul(run[i:i + n])
                    if found:
                        return found
        return None

    def text(self, text: str) -> list[tuple[int, str]]:
        """(글자 위치, 범주) — 낱말 해시 · 한글 부분 문자열 해시 · 꼴 규칙."""
        hits = []
        clean = self._clean_tokens
        dirty = self._dirty_tokens
        has_token_hit = False
        for tok in set(_TOKEN.findall(text)) - clean:
            if tok in dirty:
                has_token_hit = True
            else:
                category = self._token_category(tok)
                if category:
                    dirty[tok] = category
                    has_token_hit = True
                else:
                    clean.add(tok)
        if has_token_hit:
            for m in _TOKEN.finditer(text):
                category = dirty.get(m.group(0))
                if category:
                    hits.append((m.start(), category))
        if not text.isascii():
            h_clean = self._clean_hangul
            h_dirty = self._dirty_hangul
            has_hangul_hit = False
            for run in set(_HANGUL.findall(text)) - h_clean:
                if run in h_dirty:
                    has_hangul_hit = True
                else:
                    found = self._hangul_run(run)
                    if found:
                        h_dirty[run] = found
                        has_hangul_hit = True
                    else:
                        h_clean.add(run)
            if has_hangul_hit:
                for m in _HANGUL.finditer(text):
                    found = h_dirty.get(m.group(0))
                    if found:
                        hits.append((m.start(), found))
        for category, pattern, prefilter in self._shapes:
            if prefilter is not None and prefilter.search(text) is None:
                continue
            hits += [(m.start(), category) for m in pattern.finditer(text) if _sha(m.group(0)) not in self.table.shape_allow]
        return hits

    def home_names(self, text: str) -> list[int]:
        if _HOME_USERS_HINT.search(text) is None and ("/" not in text or _HOME_SLASH_HOME_HINT.search(text) is None):
            return []
        return [m.start() for m in _HOME.finditer(text) if self._token_category(m.group(1))]


# ── 트리 ───────────────────────────────────────────────────────────────
@dataclass
class Tree:
    root: Path
    files: list[str]                      # 트리 기준 상대 경로(슬래시)
    identifier_scope: set[str]            # (3)·(4) 를 잴 파일
    export_paths: dict[str, str]          # 파일 → 공개판에서의 경로((5) 의 워크플로 판정)
    blobs: dict[str, bytes] = field(default_factory=dict)   # 커밋 모드의 파일 내용(아카이브에서 바로 — 푼 파일을 다시 열지 않는다)

    def read(self, rel: str) -> bytes:
        return self.blobs[rel] if rel in self.blobs else (self.root / rel).read_bytes()


def walk(root: Path) -> list[str]:
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        base = Path(dirpath).relative_to(root).as_posix()
        for name in filenames:
            rel = name if base == "." else f"{base}/{name}"
            if not (Path(dirpath) / name).is_symlink():
                found.append(rel)
    return sorted(found)


def folder_tree(root: Path, blobs: Optional[dict[str, bytes]] = None) -> Tree:
    """`blobs` 를 주면 이미 읽은 바이트를 그대로 써서 디스크를 다시 훑지 않는다."""
    if blobs is not None:
        files = sorted(blobs)
        return Tree(root, files, set(files), {f: f for f in files}, blobs)
    files = walk(root)
    return Tree(root, files, set(files), {f: f for f in files})


def _safe_member(member: tarfile.TarInfo, dest: str) -> Optional[tarfile.TarInfo]:
    member = tarfile.data_filter(member, dest)
    return None if member.issym() or member.islnk() else member


def extract_commit(repo: Path, ref: str, dest: Path, blobs: Optional[dict[str, bytes]] = None) -> str:
    """`git archive` 를 표준 라이브러리 tarfile 의 `data` 거르개로 푼다(밖으로 나가는 경로 · 링크를 거절한다). 푼 커밋의 SHA 를 돌려준다.
    `blobs` 를 주면 푼 파일의 내용도 거기에 담는다(검사가 디스크에서 다시 읽지 않게)."""
    sha = subprocess.run(["git", "rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=repo, capture_output=True, text=True)
    if sha.returncode != 0:
        raise SetupError(f"{ref} is neither a folder nor a commit in {repo}")
    archive = subprocess.run(["git", "archive", "--format=tar", sha.stdout.strip()], cwd=repo, capture_output=True)
    if archive.returncode != 0:
        raise SetupError(f"git archive {ref} failed: {archive.stderr.decode('utf-8', 'replace').strip()}")
    with tarfile.open(fileobj=io.BytesIO(archive.stdout), mode="r:") as tar:
        tar.extractall(dest, filter=_safe_member)
        if blobs is not None:
            for member in tar.getmembers():
                if member.isfile():
                    blobs[member.name] = tar.extractfile(member).read()
    return sha.stdout.strip()


def commit_tree(root: Path, blobs: Optional[dict[str, bytes]] = None) -> Tree:
    """푼 커밋 — 매니페스트가 있으면 식별자 범위는 그것이 내보내는 경로(`open` 과 `overlay` 원본)다."""
    files = walk(root)
    on_disk = set(files)
    blobs = {rel: data for rel, data in (blobs or {}).items() if rel in on_disk}
    manifest_file = root / MANIFEST_NAME
    if not manifest_file.is_file():
        return Tree(root, files, set(files), {f: f for f in files}, blobs)
    sys.path.insert(0, str(REPO))
    try:
        from scripts.export_oss import Manifest   # dev 전용 — 매니페스트가 있는 커밋에만 있다
    finally:
        sys.path.remove(str(REPO))
    exported = Manifest.load(manifest_file).export_map(files)
    sources = {source: target for target, source in exported.items()}
    return Tree(root, files, set(sources), sources, blobs)


# ── 검사 ───────────────────────────────────────────────────────────────
class _LineStarts:
    """줄 번호 — 처음 물을 때만 줄 머리 자리를 센다(걸린 것이 없는 파일이 대부분이다)."""

    def __init__(self, text: str):
        self.text = text
        self._starts: Optional[list[int]] = None

    def line(self, pos: int) -> int:
        if self._starts is None:
            self._starts = [0] + [m.end() for m in re.finditer("\n", self.text)]
        return bisect.bisect_right(self._starts, pos)


def _line_of(starts: _LineStarts, pos: int) -> int:
    return starts.line(pos)


def decode(data: bytes) -> str:
    if b"\0" in data[:8192]:
        return data.decode("latin-1")          # 그림 · 바이너리: ASCII 낱말과 꼴만 읽힌다
    return data.decode("utf-8", errors="replace")


def content_findings(tree: Tree, matcher: Optional[Matcher]) -> tuple[list[Finding], Counter]:
    findings: list[Finding] = []
    info: Counter = Counter()
    for rel in tree.files:
        if rel.rsplit("/", 1)[-1] == IGNORE_FILE_NAME:
            findings.append(Finding(rel, 0, "gitleaksignore"))
        text = decode(tree.read(rel))
        starts = _LineStarts(text)
        allowed = set()
        if _ALLOW in text:
            for number, line in enumerate(text.split("\n"), 1):
                if _ALLOW in line:
                    info[_ALLOW + " lines"] += 1
                    if allow_reason_ok(line):
                        allowed.add(number)
                    else:
                        findings.append(Finding(rel, number, "gitleaks-allow-without-reason"))
        for name, pattern, hints in _PROVIDER:
            for hint in hints:
                if hint in text:
                    for m in pattern.finditer(text):
                        number = _line_of(starts, m.start())
                        if number not in allowed:
                            findings.append(Finding(rel, number, f"provider-literal:{name}"))
                    break
        if rel in tree.identifier_scope:
            if _TS_NET_HINT.search(text) is not None:
                for m in _TAILNET.finditer(text):
                    if not is_placeholder_tailnet(m.group(1)):
                        findings.append(Finding(rel, _line_of(starts, m.start()), "tailnet-host"))
            if matcher is not None:
                hits = [(_line_of(starts, pos), category) for pos, category in matcher.text(text)]
                named = {digest for path, digest in matcher.table.line_allow if path == rel}
                if hits and named:
                    lines = text.split("\n")
                    hits = [(number, category) for number, category in hits if line_sha(lines[number - 1]) not in named]
                findings += [Finding(rel, number, f"identifier:{category}") for number, category in hits]
                findings += [Finding(rel, _line_of(starts, pos), "home-path") for pos in matcher.home_names(text)]
                findings += [Finding(rel, 0, f"identifier-in-path:{category}") for _, category in matcher.text(rel)]
            exported_as = tree.export_paths.get(rel, rel)
            for prefix in EXCLUDED_EXPORT_PATHS:
                if exported_as.startswith(prefix):
                    findings.append(Finding(rel, 0, f"excluded-path:{prefix.rstrip('/')}"))
            if tree.export_paths.get(rel, rel).startswith(WORKFLOW_DIR):
                findings += [Finding(rel, number, "self-hosted-workflow")
                             for number, line in enumerate(text.split("\n"), 1) if "self-hosted" in line]
    return findings, info


def trusted_gitleaks_config(repo: Path, ref: str, dest: Path) -> Path:
    """`ref` 커밋의 `.gitleaks.toml`(없으면 기본 규칙) — 검사받는 트리의 설정은 믿지 않는다."""
    resolved = subprocess.run(["git", "rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=repo, capture_output=True, text=True)
    if resolved.returncode != 0:
        raise SetupError(f"--config-ref {ref} does not resolve in {repo}")
    shown = subprocess.run(["git", "show", f"{resolved.stdout.strip()}:{GITLEAKS_CONFIG_NAME}"], cwd=repo, capture_output=True)
    config = dest / "trusted-gitleaks.toml"
    config.write_bytes(shown.stdout if shown.returncode == 0 else DEFAULT_GITLEAKS_CONFIG.encode())
    return config


def gitleaks_findings(gitleaks: str, root: Path, config: Path, work: Path) -> list[Finding]:
    report = work / "gitleaks-report.json"
    empty = work / "no-ignore-file"
    empty.mkdir(exist_ok=True)
    done = subprocess.run([gitleaks, "dir", str(root), "--config", str(config), "--gitleaks-ignore-path", str(empty), *GITLEAKS_FLAGS,
                           "--report-format", "json", "--report-path", str(report)], capture_output=True, text=True)
    if done.returncode != 0 or not report.is_file():
        raise SetupError(f"gitleaks exited {done.returncode} without a report")
    findings = []
    for item in json.loads(report.read_text(encoding="utf-8") or "[]"):
        path = Path(item["File"])
        rel = (path.relative_to(root) if path.is_absolute() else path).as_posix()
        findings.append(Finding(rel, int(item.get("StartLine") or 0), f"gitleaks:{item.get('RuleID', '?')}"))
    report.unlink()
    return findings


@dataclass
class Result:
    findings: list[Finding]
    info: Counter
    files: int
    scoped: int


def scan(tree: Tree, *, gitleaks: Optional[str], config_repo: Path, config_ref: str, identifiers: Optional[Identifiers]) -> Result:
    matcher = Matcher(identifiers) if identifiers is not None else None
    findings, info = content_findings(tree, matcher)
    if gitleaks:
        with tempfile.TemporaryDirectory(prefix="nabla-tree-scan-gitleaks-", ignore_cleanup_errors=True) as tmp:
            work = Path(tmp)
            findings += gitleaks_findings(gitleaks, tree.root, trusted_gitleaks_config(config_repo, config_ref, work), work)
    return Result(sorted(set(findings)), info, len(tree.files), len(tree.identifier_scope))


def family(rule: str) -> str:
    return rule.split(":", 1)[0]


def report(result: Result, *, summary_only: bool, out=None) -> None:
    out = out or sys.stdout
    if not summary_only:
        for finding in result.findings:
            print(finding, file=out)
    counts = Counter(family(f.rule) for f in result.findings)
    detail = Counter(f.rule for f in result.findings)
    print(f"tree_secret_scan: {len(result.findings)} finding(s) in {result.files} files ({result.scoped} in the identifier scope)", file=out)
    for name, count in sorted(counts.items()):
        parts = ", ".join(f"{rule.split(':', 1)[1]} {n}" for rule, n in sorted(detail.items()) if family(rule) == name and ":" in rule)
        print(f"  {name}: {count}" + (f" ({parts})" if parts else ""), file=out)
    for name, count in sorted(result.info.items()):
        print(f"  info: {name}: {count}", file=out)


def without_home(message: str) -> str:
    """오류 글에서 사용자 홈 경로를 `~` 로 — 설정 오류도 계정 이름을 찍지 않는다. Windows `OSError` 글은 경로를 repr 로 적어
    역슬래시가 두 겹이므로 그 꼴도 지운다(긴 꼴부터)."""
    slash = os.path.expanduser("~").replace("\\", "/")
    back = slash.replace("/", "\\")
    for form in sorted({slash, back, back.replace("\\", "\\\\")}, key=len, reverse=True):
        message = re.sub(re.escape(form), "~", message, flags=re.I)
    return message


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Scan a whole folder or commit for secrets, provider-shaped literals, identifiers, real tailnet "
                                                 "names and self-hosted workflows. Prints only path:line: rule, never a value.")
    parser.add_argument("target", nargs="?", default="HEAD", help="a folder, or a commit of --repo (default: HEAD)")
    parser.add_argument("--repo", type=Path, default=REPO, help="the repository for a commit target and for --config-ref (default: this checkout)")
    gl = parser.add_mutually_exclusive_group(required=True)
    gl.add_argument("--gitleaks", help="a pinned, hash-checked gitleaks executable")
    gl.add_argument("--no-gitleaks", action="store_true", help="skip the gitleaks step on purpose (it is reported as skipped)")
    parser.add_argument("--config-ref", default="origin/dev", help="commit whose .gitleaks.toml is trusted (default: origin/dev, never the scanned tree)")
    ids = parser.add_mutually_exclusive_group()
    ids.add_argument("--identifiers", type=Path, help=f"identifier hash table (default: {IDENTIFIERS_NAME} of this checkout)")
    ids.add_argument("--no-identifiers", action="store_true", help="skip the identifier hashes on purpose (a public checkout has no table)")
    parser.add_argument("--summary-only", action="store_true", help="print the counts only")
    args = parser.parse_args(argv)
    try:
        identifiers = None if args.no_identifiers else Identifiers.load(args.identifiers or REPO / IDENTIFIERS_NAME)
        with tempfile.TemporaryDirectory(prefix="nabla-tree-scan-", ignore_cleanup_errors=True) as tmp:
            target = Path(args.target)
            if target.is_dir():
                tree = folder_tree(target.resolve())
                where = f"folder {target.resolve().name}"   # 이름만 — 절대 경로는 사용자 홈을 드러낸다
            else:
                root = Path(tmp) / "tree"
                root.mkdir()
                blobs: dict[str, bytes] = {}
                sha = extract_commit(args.repo.resolve(), args.target, root, blobs)
                tree = commit_tree(root, blobs)
                where = f"commit {sha[:12]}"
            result = scan(tree, gitleaks=args.gitleaks, config_repo=args.repo.resolve(), config_ref=args.config_ref, identifiers=identifiers)
    except (SetupError, OSError, ValueError) as exc:
        print(f"error: {without_home(str(exc))}")
        return 2
    print(f"scanned {where}" + ("" if args.gitleaks else "; gitleaks: skipped (--no-gitleaks)")
          + ("; identifiers: skipped (--no-identifiers)" if identifiers is None else ""))
    report(result, summary_only=args.summary_only)
    return 1 if result.findings else 0


if __name__ == "__main__":
    sys.exit(main())
