"""결정론적 지식 그래프 추출 · 유사도 엔진(A-MEM · LightRAG · Obsidian 그래프 설계).

외부 LLM · 임베딩 호출 없이 기억 본문과 태그에서 개념 · 개체 · 파일 · 주제를 추출하고,
서로 다른 길이의 기억(짧은 사실 ↔ 긴 Chat/Run 에피소드)도 높은 정밀도로 연결한다.
비밀 · 내부 ID(`mem_` · `usr_` · `ws_` · `org_` …) · 가림 표지(`<redacted>`)는 추출에서 제외한다.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Any, Iterable, Optional, Sequence

#: 시스템이 자동으로 붙이는 형식 태그 — 개념 허브나 유사도 링크의 근거로 쓰지 않는다
BOILERPLATE_TAGS = frozenset({
    "auto-capture", "run-episode", "chat-episode", "auto-curated",
    "personal", "task", "agent", "workspace", "org",
    "category:decision", "category:fact", "category:procedure",
})

_WORD_RE = re.compile(r"[0-9A-Za-z가-힣_]+")
_HANGUL_WORD = re.compile(r"[가-힣]{2,24}")
_BACKTICK_RE = re.compile(r"`([A-Za-z0-9가-힣_./:-]{2,40})`")
_FILE_RE = re.compile(
    r"(?<![A-Za-z0-9_@])([A-Za-z0-9_.-]{1,64}\.(?:py|js|jsx|ts|tsx|mjs|cjs|json|ya?ml|toml|md|sql|sqlite|db|css|html|sh|ps1|rs|go|java|kt|cpp|c|h))\b",
    re.IGNORECASE,
)
_CAMEL_RE = re.compile(r"\b(?:[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*|[a-z]+[A-Z][A-Za-z0-9]+)\b")
_ACRONYM_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,7}\b")
_PROPER_RE = re.compile(r"(?<!^)(?<![.!?\n]\s)\b([A-Z][a-z]{2,24}(?:[.-][A-Z][a-z0-9]{1,20})?)\b")
_HEX_OR_ID_RE = re.compile(
    r"^(?:(?:mem|lnk|usr|ws|org|task|cap|blk|rev|job|run|chat|engine|nck|niv|sk|rk|ghp|gho|ghu|ghs|ghr|xox)[_:-].*|[0-9a-f]{12,}|\d+)$",
    re.IGNORECASE,
)
_REDACTED_RE = re.compile(r"<redacted(?::[a-z_]+)?>|<path>", re.IGNORECASE)
_EPISODE_HEAD_RE = re.compile(r'^(?:Run|Chat)\s+episode(?::\s*"([^"]+)")?(?:\s+completed\.)?\s*', re.IGNORECASE)
_SECTION_PREFIX_RE = re.compile(r"^(?:Task|Result|Summary|Decisions|Changed files)\s*:\s*", re.IGNORECASE)

_KOREAN_LOCATIVES = ("에", "에는", "에서", "에서는", "에게", "에게는")
_KOREAN_PARTICLES = (
    *_KOREAN_LOCATIVES, "으로는", "로는", "으로", "로", "은", "는", "이", "가", "을", "를", "의", "과", "와", "도", "만", "부터", "까지",
)
_KOREAN_SUFFIXES = sorted(_KOREAN_PARTICLES, key=len, reverse=True)

_EN_STOPWORDS = frozenset("""
i me my myself we our ours ourselves you your yours yourself yourselves he him his himself she her hers herself
it its itself they them their theirs themselves what which who whom this that these those am is are was were be
been being have has had having do does did doing a an the and but if or because as until while of at by for with
about against between into through during before after above below to from up down in out on off over under again
further then once here there when where why how all any both each few more most other some such no nor not only
own same so than too very can will just should now would could also may might must shall still even well back
""".split())

_GENERIC_WORDS = frozenset("""
fact facts note notes memory memories episode episodes completed result results summary task tasks decision decisions
changed file files line lines item items entry entries thing things stuff info information detail details
uses used using make makes made making need needs needed work works worked working keep keeps kept run runs running
goes went gone says said saying sits sat sitting takes took taken gives gave given shows showed shown
gets got getting sets set setting puts put putting lets let letting sees saw seen looks looked looking
first second third another other number value values type types kind kinds name names default always never every
today yesterday tomorrow monday tuesday wednesday thursday friday saturday sunday morning afternoon evening noon night
""".split())

_ACRONYM_SKIP = frozenset({"OK", "ID", "IDS", "UI", "UX", "US", "AM", "PM", "NO", "OR", "TO", "IN", "ON", "AT", "BY", "OF", "AS", "IS", "IT", "IF"})

_KO_STOPWORDS = frozenset({
    "그리고", "하지만", "그러나", "그래서", "또는", "또한", "이번", "이전", "다음", "관련", "작업", "내용", "확인",
    "사용", "진행", "완료", "결과", "요약", "결정", "기본", "경우", "때문", "통해", "대한", "위해", "있다", "없다",
    "한다", "했다", "된다", "됐다", "하는", "되는", "있는", "없는", "항상", "계속", "모두", "전체", "부분", "기준",
    "방식", "형태", "상태", "문제", "이유", "사항", "목록", "항목", "메모리", "기억", "에이전트", "사용자",
})

# 기술 · 도메인 소문자 키워드(길이가 3자이거나 일반 단어 목록과 구분되어야 하는 핵심어)
_TECH_SHORT = frozenset({
    "sql", "wal", "fts", "api", "mcp", "cli", "git", "ssh", "tls", "ssl", "dns", "vpc", "aws", "gcp", "k8s",
    "llm", "rag", "ppr", "dlp", "rls", "sso", "jwt", "npm", "pip", "css", "dom", "svg", "pdf", "csv", "xml",
})

_KIND_PRIORITY = {"tag": 0, "file": 1, "entity": 2, "topic": 3}


def _korean_particles(stem: str) -> tuple[str, ...]:
    final = (ord(stem[-1]) - ord("가")) % 28
    direction = "로" if final in (0, 8) else "으로"
    case = ("은", "이", "을", "과") if final else ("는", "가", "를", "와")
    return (*case, *_KOREAN_LOCATIVES, direction, direction + "는", "의", "도", "만", "부터", "까지")


def korean_stem(word: str) -> str:
    for suffix in _KOREAN_SUFFIXES:
        if len(word) >= len(suffix) + 2 and word.endswith(suffix):
            stem = word[:-len(suffix)]
            if suffix in _korean_particles(stem):
                return stem
    return word


def _scrub_for_extract(text: Optional[str]) -> str:
    if not text:
        return ""
    cleaned = _REDACTED_RE.sub(" ", unicodedata.normalize("NFC", text))
    return cleaned


def _slug(label: str) -> str:
    norm = unicodedata.normalize("NFKC", label).strip().casefold()
    norm = re.sub(r"[^a-z0-9가-힣._+-]+", "-", norm).strip("-")
    return norm[:48]


def concept_id(label: str) -> str:
    return "concept:" + _slug(label)


def _safe_token(token: str) -> bool:
    s = token.strip()
    if not s or len(s) < 2 or len(s) > 48:
        return False
    if _HEX_OR_ID_RE.fullmatch(s):
        return False
    if "@" in s or "://" in s or "\\" in s:
        return False
    return True


def content_terms(text: Optional[str]) -> set[str]:
    """유사도 비교에 쓰는 정제 어휘 집합 — 불용어 · 일반 동사 · 내부 ID 제외, 한글 조사 정규화."""
    cleaned = _scrub_for_extract(text)
    out: set[str] = set()
    for raw in _WORD_RE.findall(cleaned.lower()):
        if not _safe_token(raw):
            continue
        if _HANGUL_WORD.fullmatch(raw):
            stem = korean_stem(raw)
            if len(stem) >= 2 and stem not in _KO_STOPWORDS:
                out.add(stem)
        elif raw not in _EN_STOPWORDS and raw not in _GENERIC_WORDS:
            if len(raw) >= 3 or raw in _TECH_SHORT:
                out.add(raw)
    return out


def extract_concepts(body: Optional[str], tags: Sequence[str] = (), *, max_concepts: int = 12) -> list[dict[str, str]]:
    """본문과 태그에서 지식 그래프용 개념 · 개체 · 파일 · 주제를 결정론적으로 추출한다."""
    cleaned = _scrub_for_extract(body)
    found: dict[str, dict[str, Any]] = {}

    def add(raw_label: str, kind: str, weight: float = 1.0) -> None:
        label = unicodedata.normalize("NFC", raw_label).strip().strip(".,;:!?()[]{}'\"")
        if not _safe_token(label):
            return
        slug = _slug(label)
        if not slug or len(slug) < 2 or _HEX_OR_ID_RE.fullmatch(slug):
            return
        if kind != "tag":
            low = slug
            if low in _EN_STOPWORDS or low in _GENERIC_WORDS or low in _KO_STOPWORDS or low in BOILERPLATE_TAGS:
                return
            if kind == "topic" and low.isascii() and len(low) < 4 and low not in _TECH_SHORT:
                return
        entry = found.get(slug)
        if entry is None:
            found[slug] = {"id": f"concept:{slug}", "slug": slug, "label": label, "kind": kind, "score": weight}
        else:
            entry["score"] += weight
            if _KIND_PRIORITY[kind] < _KIND_PRIORITY[entry["kind"]]:
                entry["kind"] = kind
                entry["label"] = label

    # 1. 명시 태그(형식 태그 제외)
    for raw_tag in tags or ():
        tag = unicodedata.normalize("NFKC", str(raw_tag or "")).strip().casefold().lstrip("#")
        if tag and tag not in BOILERPLATE_TAGS:
            add(tag, "tag", weight=5.0)

    if cleaned:
        # 2. 파일 · 모듈 이름
        for m in _FILE_RE.finditer(cleaned):
            name = m.group(1).rsplit("/", 1)[-1]
            if not re.fullmatch(r"v?\d+\.\d+", name, re.IGNORECASE):
                add(name.lower(), "file", weight=3.2)

        # 3. 인라인 코드 심볼(`sqlite`, `memory_write` 등)
        for m in _BACKTICK_RE.finditer(cleaned):
            sym = m.group(1).strip()
            if "/" in sym and "." in sym.rsplit("/", 1)[-1]:
                sym = sym.rsplit("/", 1)[-1]
            if _FILE_RE.fullmatch(sym):
                add(sym.lower(), "file", weight=3.2)
            elif re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{1,35}", sym) and sym.lower() not in _EN_STOPWORDS and sym.lower() not in _GENERIC_WORDS:
                add(sym, "entity", weight=2.8)

        # 4. CamelCase / 약어 / 문장 내 고유명사
        for m in _CAMEL_RE.finditer(cleaned):
            add(m.group(0), "entity", weight=2.6)
        for m in _ACRONYM_RE.finditer(cleaned):
            tok = m.group(0)
            if tok not in _ACRONYM_SKIP and len(tok) >= 2:
                add(tok, "entity", weight=2.4)
        for m in _PROPER_RE.finditer(cleaned):
            word = m.group(1)
            if word.lower() not in _EN_STOPWORDS and word.lower() not in _GENERIC_WORDS:
                add(word, "entity", weight=2.0)

        # 5. 본문 핵심 주제어(빈도 기반)
        counts: Counter[str] = Counter()
        for raw in _WORD_RE.findall(cleaned.lower()):
            if not _safe_token(raw):
                continue
            if _HANGUL_WORD.fullmatch(raw):
                stem = korean_stem(raw)
                if len(stem) >= 2 and stem not in _KO_STOPWORDS:
                    counts[stem] += 1
            elif raw not in _EN_STOPWORDS and raw not in _GENERIC_WORDS:
                if len(raw) >= 4 or raw in _TECH_SHORT:
                    counts[raw] += 1
        for term, cnt in counts.most_common(12):
            add(term, "topic", weight=1.0 + min(cnt, 4) * 0.35)

    ranked = sorted(found.values(), key=lambda item: (-item["score"], _KIND_PRIORITY[item["kind"]], item["slug"]))
    return [{"id": item["id"], "label": item["label"], "kind": item["kind"]} for item in ranked[:max_concepts]]


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _overlap_coeff(a: set[str], b: set[str]) -> float:
    denom = min(len(a), len(b))
    return len(a & b) / denom if denom else 0.0


def similarity(body_a: Optional[str], tags_a: Sequence[str], body_b: Optional[str], tags_b: Sequence[str]) -> float:
    """두 기억 사이의 결정론적 복합 유사도(0.0 ~ 1.0).

    - 정제 어휘 Jaccard(`lex_sim`)
    - 개념/개체 겹침(공유 개념이 2개 이상이면 Jaccard + Szymkiewicz–Simpson 계수 혼합 → 짧은 사실과 긴 에피소드도 연결)
    - 명시 태그(형식 태그 제외) 겹침
    공유 핵심어가 1개뿐인 우연한 일치는 낮게 유지해 오탐 링크를 막는다.
    """
    terms_a, terms_b = content_terms(body_a), content_terms(body_b)
    lex_shared = len(terms_a & terms_b)
    lex_sim = _jaccard(terms_a, terms_b) if lex_shared >= 2 else 0.0

    concepts_a = {c["id"] for c in extract_concepts(body_a, tags_a, max_concepts=16)}
    concepts_b = {c["id"] for c in extract_concepts(body_b, tags_b, max_concepts=16)}
    shared_concepts = len(concepts_a & concepts_b)
    if shared_concepts >= 2:
        concept_sim = 0.55 * _jaccard(concepts_a, concepts_b) + 0.45 * _overlap_coeff(concepts_a, concepts_b)
    else:
        concept_sim = 0.0

    clean_tags_a = {str(t).strip().casefold() for t in (tags_a or ()) if str(t).strip().casefold() not in BOILERPLATE_TAGS}
    clean_tags_b = {str(t).strip().casefold() for t in (tags_b or ()) if str(t).strip().casefold() not in BOILERPLATE_TAGS}
    shared_tags = len(clean_tags_a & clean_tags_b)
    if shared_tags >= 2:
        tag_sim = 0.65 * _jaccard(clean_tags_a, clean_tags_b) + 0.35 * _overlap_coeff(clean_tags_a, clean_tags_b)
    elif shared_tags == 1 and (lex_shared >= 1 or shared_concepts >= 2):
        tag_sim = 0.45 * _jaccard(clean_tags_a, clean_tags_b) + 0.55 * max(lex_sim, concept_sim)
    else:
        tag_sim = 0.0

    return max(lex_sim, concept_sim, tag_sim)


def short_label(body: Optional[str], max_len: int = 44) -> str:
    """Obsidian 그래프 노드의 간결한 표시 제목 — 에피소드 머리말을 걷어 핵심 한 줄을 뽑는다."""
    raw = str(body or "").strip()
    if not raw:
        return "Deleted memory"
    lines = [ln.strip() for ln in raw.replace("\r\n", "\n").split("\n") if ln.strip()]
    picked = ""
    if lines:
        head_match = _EPISODE_HEAD_RE.match(lines[0])
        if head_match and head_match.group(1):
            picked = head_match.group(1).strip()
        elif head_match:
            for ln in lines[1:]:
                stripped = _SECTION_PREFIX_RE.sub("", ln).strip()
                if stripped:
                    picked = stripped
                    break
        if not picked:
            picked = _SECTION_PREFIX_RE.sub("", lines[0].lstrip("#*-• ").strip())
    picked = re.sub(r"\s+", " ", picked or raw).strip()
    if len(picked) <= max_len:
        return picked
    cut = picked[: max_len - 1]
    sp = cut.rfind(" ")
    return (cut[:sp] if sp > max_len * 0.55 else cut).rstrip(".,;:- ") + "…"


def build_concept_hubs(memory_nodes: Iterable[dict[str, Any]], *, max_hubs: int = 60) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """가시 기억 노드 묶음에서 Obsidian 스타일 개념 · 태그 허브 노드와 `mentions` 엣지를 만든다.

    호출자가 읽을 수 있는 노드만 입력으로 받으므로 읽지 못하는 기억의 개념은 절대 드러나지 않는다.
    명시 `#tag` 는 1건 이상(기억이 2건 이상일 때), 자동 추출 파일 · 개체 · 주제는 2건 이상 공유될 때 허브로 승격한다.
    """
    nodes = list(memory_nodes)
    if not nodes:
        return [], []
    by_concept: dict[str, dict[str, Any]] = {}
    for node in nodes:
        mid = node["id"]
        seen_in_node: set[str] = set()
        for c in node.get("concepts") or ():
            cid = c["id"]
            if cid in seen_in_node:
                continue
            seen_in_node.add(cid)
            bucket = by_concept.get(cid)
            if bucket is None:
                bucket = {"id": cid, "label": c["label"], "kind": c["kind"], "members": []}
                by_concept[cid] = bucket
            elif _KIND_PRIORITY[c["kind"]] < _KIND_PRIORITY[bucket["kind"]]:
                bucket["kind"] = c["kind"]
                bucket["label"] = c["label"]
            bucket["members"].append(mid)

    eligible = [
        b for b in by_concept.values()
        if len(b["members"]) >= 2 or (b["kind"] == "tag" and len(nodes) >= 1 and len(b["members"]) >= 1)
    ]
    # 2건 이상 이어주는 개념을 우선하고, 동점이면 명시 태그 > 파일 > 개체 > 주제 순
    eligible.sort(key=lambda b: (len(b["members"]) < 2, -len(b["members"]), _KIND_PRIORITY[b["kind"]], b["id"]))
    chosen = eligible[:max_hubs]

    concept_nodes: list[dict[str, Any]] = []
    concept_links: list[dict[str, Any]] = []
    for b in chosen:
        concept_nodes.append({
            "id": b["id"],
            "node_type": "concept",
            "label": b["label"],
            "kind": b["kind"],
            "scope": "concept",
            "degree": len(b["members"]),
        })
        for mid in b["members"]:
            concept_links.append({
                "id": f"mention:{mid}:{b['id']}",
                "source": mid,
                "target": b["id"],
                "relation": "mentions",
                "origin": "auto",
                "edge_type": "concept",
            })
    return concept_nodes, concept_links
