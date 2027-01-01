"""스킬 저장소(Skills Repository, D157) — `registry/skills/<name>.md` 한 편이 스킬 하나다(K1a 설계 §3.2).

**폴더가 정본이다**(Del 의 스킬은 manifest 가 정본 — 소비자가 달라 규칙도 다르다). 저장소는 쓰는 사람과 무관한 도서관 하나이고,
에이전트(`harness.skills`)와 노드(`skills`)는 여기 있는 편의 **파일 이름**을 붙인다 — 붙이는 화면에서 스킬을 만들지 않는다.

한 편의 꼴: 머리(`backend/frontmatter.py` 의 문법) 넷 — name · description · when_to_use · tools — 와 본문의 제목 줄
`# Skill: <제목>` · 세 절(`## 수행할 업무` · `## 작업 절차` · `## 검증 기준`). 다섯 요소 가운데 적용 조건 · 필요한 도구는 머리
칸이고 나머지 셋이 절이다. 꼴이 어긋난 편은 **초안**이다 — 읽고 보이고 고칠 수 있지만 새로 붙일 수 없다(`attachable`). 이미 붙은
초안은 지금처럼 프롬프트에 실리고 validator 도 막지 않는다(K1a-D6). 초안은 저장하는 칸이 아니라 파일에서 매번 판정하는 값이다.

머리 칸 `tags`(쉼표로 가른 한 줄)는 Skills 탭의 분류다 — K1a 의 넷에 없어서 정규형에서는 넷 뒤에 온다.

쓰기(만들기 · 고치기 · 지우기 · 가져오기)도 이 모듈을 지난다. 경로는 `safepath.child` 로만, 쓰기는 `atomic_io`(LF)로만. 쓰기는
언제나 데이터 뿌리의 `registry/skills` 에 한다(`storage.registry_dir`) — 읽기만 시험 · 스크립트가 폴더를 고를 수 있다.
"""
from __future__ import annotations

import hashlib
import os
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

from backend import atomic_io, frontmatter, repository_edit, safepath, skill_origin
from backend.executor.prompt_composer import REGISTRY_FILE_CAP

HEAD_KEYS = ("name", "description", "when_to_use", "tools")         # 정규형의 칸 순서
TAGS_KEY = "tags"
VISIBILITY_KEY = "visibility"
MARKDOWN_FORMAT = "studio_markdown"
LIMITS = {"name": 64, "description": 200, "when_to_use": 300, "tools": 200, TAGS_KEY: 200}
PARTS = ("task", "conditions", "tools", "procedure", "checks")      # 다섯 요소의 코드 이름 — API · 화면이 이 키를 쓴다
PART_TITLES = {"task": "수행할 업무", "procedure": "작업 절차", "checks": "검증 기준"}
TITLE_PREFIX = "# Skill: "
NAME_RE = re.compile(r"[a-z0-9_]{1,64}")
MAX_FILE_BYTES = 256 * 1024
# 가져오기 한 번의 상한 — 폴더 하나를 통째로 고른 요청이 서버를 붙잡지 않게
MAX_IMPORT_FILES = 500
MAX_IMPORT_BYTES = 8 * 1024 * 1024

_BODY_PARTS = ("task", "procedure", "checks")
_PART_LINES = {f"## {title}": key for key, title in PART_TITLES.items()}
_FENCE_RE = re.compile(r" {0,3}(`{3,}|~{3,})")
_HEADING_RE = re.compile(r" {0,3}(#{1,6})(\s|$)")
_GRAMMAR_NOTES = ("bom", "crlf", "unsafe_plain")


@dataclass(frozen=True)
class Skill:
    name: str                      # 파일 이름 줄기
    file: str                      # f"{name}.md" — 노드 · 에이전트의 `skills` 배열에 들어가는 값
    head: dict[str, str]           # 모르는 칸 포함 — 다시 쓸 때 보존
    title: str                     # `# Skill: ` 뒤, 없으면 ""
    parts: dict[str, str]          # PARTS → 글. conditions · tools 는 머리 값, 나머지 셋은 절의 글(절 제목 줄 제외)
    body: str
    draft: bool
    reasons: tuple[str, ...]       # 초안의 까닭(K1a §2.5)
    notes: tuple[str, ...]         # 초안은 아니지만 정규형이 아님
    chars: int                     # 파일 전체 글자 수 — 노드 프롬프트에 실리는 크기
    tags: tuple[str, ...] = ()
    text: str = ""                 # 줄바꿈을 맞춘 파일 글 — 편집기가 고치는 것


class SkillError(ValueError):
    """쓰기 거절 — 화면에 그대로 보이는 영어 문장이다."""


class SkillExists(SkillError):
    pass


class SkillInUse(SkillError):
    def __init__(self, name: str, used_by: dict[str, list[dict[str, Any]]]):
        self.used_by = used_by
        bits = [f"{label}: " + ", ".join(e["name"] for e in used_by.get(kind) or [])
                for kind, label in (("agents", "agents"), ("teams", "teams"))
                if used_by.get(kind)]
        super().__init__(f"{name} is attached to " + "; ".join(bits) + " — detach it there first")


# ── 읽기 ───────────────────────────────────────────────────────────────────
def _normalize_text(text: str) -> str:
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def _tags(value: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(t.strip().lower() for t in value.split(",") if t.strip()))


def _has_text(lines: Iterable[str]) -> bool:
    return any(line.strip() and not _HEADING_RE.match(line) for line in lines)


def _read_body(body: str) -> tuple[str, dict[str, str], list[str], list[str]]:
    """본문 → (제목, 세 절의 글, 까닭, 노트). 절 제목은 코드 펜스 밖에서만 연다."""
    lines = body.split("\n")
    reasons: list[str] = []
    notes: list[str] = []
    first = lines[0]
    titled = first.startswith(TITLE_PREFIX)
    title = first[len(TITLE_PREFIX):].strip() if titled else ""
    if not title:
        reasons.append("no_title")
    seen: list[str] = []
    current: Optional[str] = None
    texts: dict[str, list[str]] = {key: [] for key in _BODY_PARTS}
    before: list[str] = []
    fence: Optional[str] = None
    for line in lines[1:] if titled else lines:
        m = _FENCE_RE.match(line)
        if fence is not None:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line[m.end():].strip():
                fence = None
        elif m:
            fence = m.group(1)
        elif line in _PART_LINES:
            key = _PART_LINES[line]
            if key in seen:
                reasons.append(f"duplicate_part:{key}")
            else:
                seen.append(key)
            current = key
            continue
        elif line.startswith("## "):
            notes.append(f"extra_h2:{line[3:].strip()}")
        (texts[current] if current else before).append(line)
    for key in _BODY_PARTS:
        if key not in seen:
            reasons.append(f"missing_part:{key}")
        elif not _has_text(texts[key]):
            reasons.append(f"empty_part:{key}")
    if seen != [k for k in _BODY_PARTS if k in seen]:
        reasons.append("part_order")
    if "task" in seen and _has_text(before):
        notes.append("text_before_task")
    return title, {key: "\n".join(texts[key]).strip() for key in _BODY_PARTS}, reasons, notes


def parse(name: str, text: str) -> Skill:
    """파일 이름 줄기 · 글 → Skill. 순수하다(파일 · 시계 없음) — 예외 없음, 깨진 것은 까닭과 노트로 돌려준다."""
    text = text if isinstance(text, str) else ""
    name = name if isinstance(name, str) else ""
    doc = frontmatter.read(text)
    head = dict(doc.head)
    markdown = head.get("skill_format") == MARKDOWN_FORMAT
    reasons: list[str] = []
    notes: list[str] = [p for p in doc.problems if p in _GRAMMAR_NOTES]
    if not doc.has_head:
        reasons.append("no_head")
    else:
        reasons += [f"head:{p}" for p in doc.problems if p not in _GRAMMAR_NOTES]
        for key in (("name", "description") if markdown else HEAD_KEYS):
            value = head.get(key)
            if value is None:
                reasons.append(f"missing:{key}")
            elif not value.strip():
                reasons.append(f"empty:{key}")
            elif len(value) > LIMITS[key]:
                reasons.append(f"too_long:{key}")
        known = (TAGS_KEY, VISIBILITY_KEY, "icon", "skill_format", "display_name")
        notes += [f"unknown_key:{k}" for k in head if k not in HEAD_KEYS and k not in known]
        if head.get(VISIBILITY_KEY, "public") not in ("public", "internal"):
            notes.append("bad_visibility")
        if len(head.get(TAGS_KEY, "")) > LIMITS[TAGS_KEY]:
            notes.append(f"too_long:{TAGS_KEY}")
    if not NAME_RE.fullmatch(name):
        reasons.append("bad_name")
    elif head.get("name", "").strip() and head["name"] != name:
        reasons.append("name_mismatch")
    title, sections, body_reasons, body_notes = _read_body(doc.body)
    if markdown:
        # 카드의 자유 형식 본문에는 다섯 칸짜리 폼의 절을 만들지 않는다. 기존 문서의 초안 판정은 그대로다.
        title = head.get("display_name", "").strip()
        if not title:
            reasons.append("no_title")
        if not doc.body.strip():
            reasons.append("empty_body")
    else:
        reasons += body_reasons
        notes += body_notes
    normalized = _normalize_text(text)
    chars = len(normalized.strip())
    if chars > REGISTRY_FILE_CAP:
        notes.append("over_prompt_cap")
    if doc.has_head:
        try:
            canonical = render(head, doc.body) == normalized
        except ValueError:
            canonical = False
        if not canonical:
            notes.append("not_canonical")
    parts = {"task": sections["task"], "conditions": head.get("when_to_use", ""), "tools": head.get("tools", ""),
             "procedure": sections["procedure"], "checks": sections["checks"]}
    reasons = list(dict.fromkeys(reasons))
    return Skill(name=name, file=f"{name}.md", head=head, title=title, parts=parts, body=doc.body,
                 draft=bool(reasons), reasons=tuple(reasons), notes=tuple(dict.fromkeys(notes)), chars=chars,
                 tags=_tags(head.get(TAGS_KEY, "")), text=normalized)


def _too_large(name: str) -> Skill:
    return Skill(name=name, file=f"{name}.md", head={}, title="", parts={k: "" for k in PARTS}, body="",
                 draft=True, reasons=("too_large",), notes=(), chars=0)


def _dir(registry_dir: Optional[Path]) -> Path:
    if registry_dir is None:
        from backend import storage

        registry_dir = storage.registry_dir()
    return Path(registry_dir) / "skills"


def stem(name: Any) -> str:
    name = name if isinstance(name, str) else ""
    return name[:-3] if name.endswith(".md") else name


def path_of(name: Any, *, registry_dir: Optional[Path] = None) -> Optional[Path]:
    """`x` · `x.md` → `registry/skills/x.md`. 한 조각 이름이 아니면 None(D117)."""
    base = stem(name)
    return safepath.child(_dir(registry_dir), base, ".md") if base else None


def load(name: Any, *, registry_dir: Optional[Path] = None) -> Optional[Skill]:
    """`x` · `x.md` 둘 다 받는다. 없거나 열지 못하면(OSError · UTF-8 아님) None."""
    base = stem(name)
    p = path_of(base, registry_dir=registry_dir)
    if p is None or not p.is_file():
        return None
    try:
        # NTFS의 대소문자 별칭을 새 스킬의 이름으로 보고하지 않는다. 실제 대문자 옛 파일은 그대로 읽는다.
        if not any(entry.name == p.name for entry in p.parent.iterdir()):
            return None
        if p.stat().st_size > MAX_FILE_BYTES:
            return _too_large(base)
        text = p.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return parse(base, text)


def names(*, registry_dir: Optional[Path] = None) -> list[str]:
    """폴더의 `*.md` 줄기, 정렬."""
    d = _dir(registry_dir)
    if not d.is_dir():
        return []
    return sorted({p.stem for p in d.glob("*.md") if p.is_file()})


def list_skills(*, registry_dir: Optional[Path] = None) -> list[Skill]:
    return [s for s in (load(n, registry_dir=registry_dir) for n in names(registry_dir=registry_dir)) if s is not None]


def attachable(name: Any, *, registry_dir: Optional[Path] = None) -> tuple[bool, tuple[str, ...]]:
    """새로 붙일 수 있는가 — 있음 · 한 조각 이름 · 초안 아님. 아니면 (False, 까닭). 붙이는 자리(에이전트 manifest · 노드 픽커)의 정본."""
    base = stem(name)
    if not NAME_RE.fullmatch(base):
        return False, ("bad_name",)
    skill = load(base, registry_dir=registry_dir)
    if skill is None:
        return False, ("missing",)
    return (not skill.draft), skill.reasons


def render(head: Mapping[str, str], body: str) -> str:
    return frontmatter.render(head, body, order=(*HEAD_KEYS, TAGS_KEY, VISIBILITY_KEY))


# ── 편집기의 칸 ────────────────────────────────────────────────────────────
# 화면의 폼은 칸을 보내고 글은 서버가 짓는다(정규형을 화면이 다시 짓지 않는다). 한 줄 칸 여섯 · 절 셋.
_LINE_FIELDS = (*HEAD_KEYS, TAGS_KEY, VISIBILITY_KEY, "title")
FIELD_KEYS = (*_LINE_FIELDS, *_BODY_PARTS)
_FIELD_LABELS = {"name": "Name", "description": "Description", "when_to_use": "When to use", "tools": "Tools",
                 TAGS_KEY: "Tags", VISIBILITY_KEY: "Visibility", "title": "Title", "task": "Task", "procedure": "Procedure", "checks": "Checks"}


def fields_of(skill: Skill) -> dict[str, str]:
    return {**{k: skill.head.get(k, "") for k in (*HEAD_KEYS, TAGS_KEY)}, "title": skill.title,
            VISIBILITY_KEY: "public" if visibility_of(skill) == "public" else "internal",
            **{k: skill.parts[k] for k in _BODY_PARTS}}


def compose(fields: Mapping[str, Any], base_head: Optional[Mapping[str, str]] = None) -> str:
    """칸 → 정규형 글. `base_head`(고칠 때의 원래 머리)의 모르는 칸은 그대로 남긴다. 빈 꼬리표는 칸째 뺀다. 빈 칸도 짓는다 —
    그 편은 초안으로 저장된다(까닭은 `parse` 가 말한다)."""
    def text_of(key: str) -> str:
        value = fields.get(key)
        if value is None:
            return ""
        if not isinstance(value, str):
            raise SkillError(f"{_FIELD_LABELS[key]} must be text")
        return _normalize_text(value).strip()

    line = {key: text_of(key) for key in _LINE_FIELDS}
    for key, value in line.items():
        if "\n" in value:
            raise SkillError(f"{_FIELD_LABELS[key]} must be one line")
    head = {key: line[key] for key in HEAD_KEYS}
    if line[TAGS_KEY]:
        head[TAGS_KEY] = line[TAGS_KEY]
    for key, value in (base_head or {}).items():
        if key not in HEAD_KEYS and key not in (TAGS_KEY, VISIBILITY_KEY):
            head[key] = value
    visibility = line[VISIBILITY_KEY] or (base_head or {}).get(VISIBILITY_KEY, "public")
    if visibility not in ("public", "internal"):
        if line[VISIBILITY_KEY]:
            raise SkillError("Visibility must be public or internal")
        visibility = "internal"
    if visibility == "internal":
        head[VISIBILITY_KEY] = visibility
    blocks = [f"{TITLE_PREFIX}{line['title']}".rstrip()]
    for key in _BODY_PARTS:
        blocks.append(f"## {PART_TITLES[key]}")
        if text_of(key):
            blocks.append(text_of(key))
    try:
        return render(head, "\n\n".join(blocks))
    except ValueError as e:
        raise SkillError(str(e)) from None


def form_ok(skill: Skill, base_head: Optional[Mapping[str, str]]) -> bool:
    """칸으로 고쳐도 잃는 것이 없는가 — 칸과 `base_head`(칸으로 저장할 때 남는 머리: 고치기면 지금 파일의 머리, 새 편이면 없음)로
    다시 지은 글이 이 글과 같다. 아니면(옛 꼴 · 절 밖의 글 · 정규형 아님 · 칸에 없는 머리) 편집기는 글로 연다."""
    if not skill.text:
        return False
    try:
        return compose(fields_of(skill), base_head) == skill.text
    except SkillError:
        return False


# ── 누가 붙였나 ────────────────────────────────────────────────────────────
def _skill_names(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


def reference_key(file: str) -> str:
    """파일 시스템과 같은 참조 식별 규칙 — Windows 는 대소문자를 접고 POSIX 는 그대로 둔다."""
    return os.path.normcase(file)


def _empty_used_by() -> dict[str, list[dict[str, Any]]]:
    return {"agents": [], "teams": []}


def references() -> dict[str, dict[str, list[dict[str, Any]]]]:
    """스킬 파일 이름 → 그것을 붙인 것 `{agents, teams}`. 지우기 거절과 상세 화면의 Used by 가 읽는다.

    agents = 로스터의 `harness.skills`, teams = 저장한 팀(옛 `structures/generated/` 포함)의 노드 `skills` · `agent_skills`.
    중첩 팀(`org_ref`)은 그 팀 자기 줄로 센다. 출하 팀(패턴)이 없으므로 그 몫의 칸도 없다.
    """
    from backend import builder_library, roster, storage

    out: dict[str, dict[str, list[dict[str, Any]]]] = {}

    def add(file: str, kind: str, entry: dict[str, Any]) -> None:
        bucket = out.setdefault(reference_key(file), _empty_used_by())
        if entry not in bucket[kind]:
            bucket[kind].append(entry)

    for doc in roster.list_agents():
        for server in (doc.get("harness") or {}).get("mcp") or []:
            if isinstance(server, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", server):
                name = builder_library.PREFIX + builder_library.preset_key(server)
                preset = load(name)
                if preset and "studio-mcp" in preset.tags:
                    add(name + ".md", "agents", {"id": doc["id"], "name": str(doc.get("name") or doc["id"])})
        for tool_id in doc.get("studioToolIds") or []:
            add(f"studio_tool_{tool_id}.md", "agents", {"id": doc["id"], "name": str(doc.get("name") or doc["id"])})
        for file in _skill_names((doc.get("harness") or {}).get("skills")):
            add(file, "agents", {"id": doc["id"], "name": str(doc.get("name") or doc["id"])})
    # 화면 목록의 id 우선순위와 달리, 삭제 보호는 가려진 원본도 전부 센다.
    for folder in (storage.structures_dir() / "generated", storage.structures_dir()):
        for path in sorted(folder.glob("*.json")):
            struct = storage._structure_file(path)
            if struct is None:
                continue
            sid = struct["meta"]["id"]
            entry = {"id": sid, "name": str(struct["meta"].get("name") or sid)}
            for node in repository_edit.nodes_of(struct):
                if isinstance(node, dict):
                    for file in _skill_names(node.get("skills")) + _skill_names(node.get("agent_skills")):
                        add(file, "teams", entry)
    return out


# ── 화면이 받는 모양 ───────────────────────────────────────────────────────
def summary(skill: Skill) -> dict[str, Any]:
    return {"name": skill.name, "file": skill.file, "title": skill.title, "description": skill.head.get("description", ""), "when_to_use": skill.head.get("when_to_use", ""),
            "tools": skill.head.get("tools", ""), "tags": list(skill.tags), "visibility": visibility_of(skill), "draft": skill.draft,
            "reasons": list(skill.reasons), "notes": list(skill.notes), "chars": skill.chars}


def legacy_form(skill: Skill) -> dict[str, Any]:
    """옛 본문을 폼에 담는 순수 변환. 제목 밖의 글은 절차로 두고 h2만 한 단계 내린다."""
    fields = {key: "" for key in FIELD_KEYS}
    fields.update(name=skill.name, title=skill.title,
                  visibility="public" if visibility_of(skill) == "public" else "internal")
    lines = skill.body.split("\n")
    fence, found_title, out = None, False, []
    for line in lines:
        match = _FENCE_RE.match(line)
        if fence:
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence) and not line[match.end():].strip():
                fence = None
        elif match:
            fence = match.group(1)
        elif not found_title and line.startswith(TITLE_PREFIX):
            found_title = True
            continue
        elif line.startswith("## "):
            line = "#" + line
        out.append(line)
    fields["procedure"] = "\n".join(out)
    head = dict(skill.head)
    if visibility_of(skill) != "public":
        head["visibility"] = "internal"
        fields[VISIBILITY_KEY] = "internal"
    return {"fields": fields, "form_ok": True, "name": skill.name, "head": head,
            "content": compose(fields, head)}


def visibility_of(skill: Optional[Skill]) -> str:
    """출하·공유·외부 읽기가 함께 쓰는 세 판정. 내부 호출과 부착은 막지 않는다."""
    if skill is None or skill.reasons == ("too_large",):
        return "unknown"
    try:
        if len(skill.text.encode("utf-8")) > MAX_FILE_BYTES:
            return "unknown"
    except UnicodeError:
        return "unknown"
    doc = frontmatter.read(skill.text)
    if any(p not in ("bom", "crlf", "unsafe_plain") for p in doc.problems):
        return "unknown"
    if not doc.has_head and skill.text.lstrip("\ufeff").startswith("---\n"):
        return "unknown"
    if re.search(r"(?m)^visibility:", doc.body):
        return "unknown"
    default = "internal" if doc.head.get("skill_format") == MARKDOWN_FORMAT else "public"
    return "public" if doc.head.get("visibility", default) == "public" else "internal"


def visibility_bytes(data: bytes, *, name: str = "export_check") -> str:
    """씨앗·패키지의 원본 바이트도 같은 판정으로 읽는다. 잘못된 UTF-8은 공개로 승격하지 않는다."""
    if not isinstance(data, bytes) or len(data) > MAX_FILE_BYTES:
        return "unknown"
    try:
        return visibility_of(parse(stem(name), data.decode("utf-8")))
    except UnicodeError:
        return "unknown"


def _matches(skill: Skill, q: str, tag: str) -> bool:
    if tag and tag.strip().lower() not in skill.tags:
        return False
    if not q.strip():
        return True
    hay = " ".join([skill.name, skill.title, *(skill.head.get(k, "") for k in HEAD_KEYS[1:]), *skill.tags]).lower()
    return all(word in hay for word in q.lower().split())


def library(*, q: str = "", tag: str = "", include_activity: bool = False, public_only: bool = False) -> dict[str, Any]:
    """목록 — 찾기(`q`, 낱말마다 이름 · 제목 · 머리 · 꼬리표에서) · 꼬리표 거르기. `tags` 는 거르기 전 전체의 꼬리표다.
    `public_only` 면 공개 편만 남긴 뒤에 찾기 · 꼬리표를 잰다."""
    skills = [s for s in list_skills() if not public_only or visibility_of(s) == "public"]
    def row(skill):
        out = summary(skill)
        if include_activity:
            try:
                out["updated_at"] = path_of(skill.name).stat().st_mtime
            except OSError:
                out["updated_at"] = 0
        return out
    return {"skills": [row(s) for s in skills if _matches(s, q, tag)],
            "tags": sorted({t for s in skills for t in s.tags})}


def text_version(text: str) -> str:
    """편 하나의 판 — 줄바꿈을 맞춘 글(`Skill.text`)의 sha256. 고치기가 `base_version` 으로 대조한다."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def detail(name: Any, *, public_only: bool = False) -> Optional[dict[str, Any]]:
    """`public_only` 면 공개가 아닌 편도 없는 편과 같은 None 이다(D566)."""
    skill = load(name)
    if skill is None or (public_only and visibility_of(skill) != "public"):
        return None
    used = references().get(reference_key(skill.file)) or _empty_used_by()
    return {**summary(skill), "head": skill.head, "parts": skill.parts, "content": skill.text,
            "fields": fields_of(skill), "form_ok": form_ok(skill, skill.head), "version": text_version(skill.text),
            "path": f"registry/skills/{skill.file}", "too_large": skill.reasons == ("too_large",), "used_by": used}


# ── 쓰기 ───────────────────────────────────────────────────────────────────
def _clean(text: Any) -> str:
    if not isinstance(text, str):
        raise SkillError("The skill content must be text")
    text = _normalize_text(text).rstrip("\n") + "\n"
    if not text.strip():
        raise SkillError("The skill is empty")
    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        raise SkillError("A skill file is limited to 256 KB")
    return text


def _check_new_name(name: str) -> None:
    if not NAME_RE.fullmatch(name):
        raise SkillError("The name may use lowercase letters, digits and _ only (64 at most)")
    if safepath.reserved_device_name(name):
        raise SkillError(f"{name} is a name Windows reserves — choose another")


def preview(text: Any, base_head: Optional[Mapping[str, str]] = None) -> dict[str, Any]:
    """쓰지 않고 판정만 — 편집기가 저장 전에 초안의 까닭을 보이고, 폼 ↔ 글을 바꿀 때 서로의 모양을 받는다. 이름은 머리의 `name`.
    `base_head` 는 고치는 편의 지금 머리다(`form_ok` 가 저장 때와 같은 기준으로 잰다)."""
    text = _clean(text)
    doc = frontmatter.read(text)
    skill = parse(doc.head.get("name", "").strip() if doc.has_head else "", text)
    return {**summary(skill), "content": skill.text, "fields": fields_of(skill), "form_ok": form_ok(skill, base_head)}


@repository_edit.serialized
def create(text: Any, *, author: Optional[skill_origin.Author] = skill_origin.USER) -> Skill:
    """새 편 — 이름은 머리의 `name` 이다. 이미 있으면 SkillExists(덮지 않는다)."""
    text = _clean(text)
    doc = frontmatter.read(text)
    name = doc.head.get("name", "").strip() if doc.has_head else ""
    if not name:
        raise SkillError("Start the skill with a header that names it — a name: line between two --- lines")
    _check_new_name(name)
    p = path_of(name)
    if p is None:
        raise SkillError("The name may use lowercase letters, digits and _ only (64 at most)")
    try:
        atomic_io.create_text(p, text)
    except FileExistsError:
        raise SkillExists(f"A skill named {name} already exists")
    if author is not None:
        skill_origin.record(name, text_version(text), author)
    return parse(name, text)


@repository_edit.serialized
def update(name: Any, text: Any, base_version: Optional[str] = None, *,
           author: Optional[skill_origin.Author] = skill_origin.USER) -> Skill:
    """고치기 — 파일 이름은 그대로다(이름 바꾸기 없음 — 붙인 곳이 파일 이름으로 가리킨다). 없으면 KeyError.

    `base_version` 을 주면 지금 파일의 판(`text_version`)과 쓰기 전에 대조하고, 다르면 DocumentConflict(409)다 — 열어 둔 사이 다른 곳이
    고친 글을 덮지 않는다. 안 주면 예전처럼 나중에 쓴 쪽이 이긴다(Repository 의 편집기)."""
    base = stem(name)
    p = path_of(base)
    if p is None or not p.is_file():
        raise KeyError(base)
    current = load(base)
    if base_version is not None:
        if current is None or text_version(current.text) != base_version:
            raise repository_edit.DocumentConflict("This skill changed since you opened it. Reload it and try again.")
    text = _clean(text)
    doc = frontmatter.read(text)
    head_name = doc.head.get("name", "").strip() if doc.has_head else ""
    if head_name and head_name != base:
        raise SkillError(f"The name in the header must stay {base} — a skill cannot be renamed")
    if base.startswith("studio_tool_"):
        from backend import builder_library

        prior = load(base)
        if prior is not None and builder_library.TAG in prior.tags:
            try:
                tool = builder_library.definition(parse(base, text))
                if "studio-mcp" in prior.tags and (
                    tool.get("serverId") != fields_of(prior)["tools"] or tool["template"] != fields_of(prior)["procedure"]
                ):
                    raise SkillError("Keep the approved server and operation")
            except ValueError as exc:
                raise SkillError(str(exc)) from None
    atomic_io.write_text(p, text)
    if author is not None:
        skill_origin.record(base, text_version(text), author, previous=text_version(current.text) if current else "")
    return parse(base, text)


@repository_edit.serialized
def delete(name: Any) -> None:
    """지우기 — 에이전트 · 팀이 붙이고 있으면 SkillInUse(그대로 둔다). 없으면 KeyError. 설치본의 출하 편도 지울 수 있고
    다음 판이 되살리지 않는다(`bootstrap._merge_doc`)."""
    base = stem(name)
    p = path_of(base)
    if p is None or not p.is_file():
        raise KeyError(base)
    used = references().get(reference_key(f"{base}.md"))
    if used and any(used.values()):
        raise SkillInUse(base, used)
    atomic_io.unlink(p)
    skill_origin.forget(base)


# ── 가져오기 ───────────────────────────────────────────────────────────────
# 바깥 글에서 경고할 것 — 키 · 토큰처럼 보이는 줄과 이 기계의 절대 경로. 화면은 줄 번호만 보인다(값을 다시 띄우지 않는다).
_SECRET_RES = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:sk|rk)-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    # 이름이 키 · 비밀번호인 칸에 글자와 숫자가 섞인 12자 이상의 값 — `max_tokens: 4000` 같은 설정 숫자는 아니다
    re.compile(r"(?i)\b\w*(?:api[_-]?key|secret|token|password|passwd)\w*\b\s*[:=]\s*['\"]?"
               r"(?=[^\s'\"<>{}$]*\d)(?=[^\s'\"<>{}$]*[a-z])[^\s'\"<>{}$]{12,}"),
)
_ABS_PATH_RES = (
    re.compile(r"(?<![\w/])[A-Za-z]:[\\/][^\s`'\"<>|]+"),
    re.compile(r"(?<![\w.~])/(?:Users|home|root)/[^\s`'\"<>|/]+"),
    re.compile(r"\\\\[A-Za-z0-9._-]+\\[^\s`'\"<>|]+"),
)
_LOOSE_KEY_RE = re.compile(r"([A-Za-z][\w-]*)\s*:\s*(.*)")
_BLOCK_MARKS = ("|", ">", "|-", ">-", "|+", ">+")


def contains_secret(text: str) -> bool:
    """경로와 경고 개수 제한에 관계없이 모든 줄에서 비밀을 찾는다."""
    return any(pattern.search(line) for line in text.splitlines() for pattern in _SECRET_RES)


def warnings_in(text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, line in enumerate(text.split("\n"), 1):
        if any(r.search(line) for r in _SECRET_RES):
            out.append({"kind": "secret", "line": i})
        if any(r.search(line) for r in _ABS_PATH_RES):
            out.append({"kind": "absolute_path", "line": i})
    return out[:20]


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value


def _loose_head(text: str) -> tuple[dict[str, str], str]:
    """바깥 하네스(Claude · Codex 의 SKILL.md)의 머리는 온전한 YAML 이다 — 옮길 거리로만 느슨하게 읽는다(하이픈 키 ·
    목록 · 접힌 값). 이 저장소의 머리 문법이 아니다: 결과는 `render` 를 다시 지나 정규형으로 쓰인다."""
    lines = text.split("\n")
    if lines[0] != "---":
        return {}, text
    close = next((i for i in range(1, min(len(lines), frontmatter.MAX_HEAD_LINES + 2)) if lines[i] == "---"), None)
    if close is None:
        return {}, text
    head: dict[str, str] = {}
    extra: dict[str, list[str]] = {}
    key: Optional[str] = None
    for line in lines[1:close]:
        if not line.strip() or line.startswith("#"):
            continue
        m = None if line[0] in " \t-" else _LOOSE_KEY_RE.fullmatch(line)
        if m:
            key = m.group(1).lower().replace("-", "_")
            head[key], extra[key] = _unquote(m.group(2)), []
        elif key is not None:
            s = line.strip()
            extra[key].append(_unquote(s[2:]) if s.startswith("- ") else s)
    for k, more in extra.items():
        if not more:
            continue
        if head[k] in _BLOCK_MARKS:
            head[k] = " ".join(more)                   # 접힌 · 그대로 블록 → 한 줄
        elif not head[k]:
            head[k] = ", ".join(more)                  # 목록 → 쉼표
        else:
            head[k] = " ".join([head[k], *more])       # 이어지는 줄
    for k, v in head.items():
        if v.startswith("[") and v.endswith("]"):      # 흐름 목록
            head[k] = ", ".join(_unquote(x.strip()) for x in v[1:-1].split(",") if x.strip())
    return head, "\n".join(lines[close + 1:])


def _one_line(value: str, limit: int = frontmatter.MAX_VALUE_CHARS) -> str:
    return " ".join(str(value).split())[:limit]


def normalize_name(value: str) -> str:
    """바깥 이름 → 이 저장소의 이름 규칙(`[a-z0-9_]`, 64자)."""
    name = re.sub(r"[^a-z0-9_]+", "_", str(value).strip().lower())
    name = re.sub(r"_+", "_", name).strip("_")[:64].strip("_")
    return name or "imported_skill"


def _demote(body: str) -> str:
    """바깥 본문의 제목을 `###` 아래로 내린다 — 이 꼴의 `#` · `##` 는 제목 줄과 세 절의 자리다. 코드 펜스 안은 그대로."""
    lines = body.split("\n")
    fence: Optional[str] = None
    levels = []
    for line in lines:
        m = _FENCE_RE.match(line)
        if fence is not None:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line[m.end():].strip():
                fence = None
        elif m:
            fence = m.group(1)
        elif (h := _HEADING_RE.match(line)) is not None:
            levels.append(len(h.group(1)))
    shift = max(0, 3 - min(levels)) if levels else 0
    if not shift:
        return body
    out, fence = [], None
    for line in lines:
        m = _FENCE_RE.match(line)
        if fence is not None:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line[m.end():].strip():
                fence = None
        elif m:
            fence = m.group(1)
        elif (h := _HEADING_RE.match(line)) is not None:
            level = len(h.group(1))
            line = "#" * min(6, level + shift) + line.lstrip(" ")[level:]
        out.append(line)
    return "\n".join(out)


def convert(content: str, fallback_name: str) -> tuple[str, str, bool]:
    """가져온 글 → (이름, 이 저장소의 글, 옮겼는가). 이미 이 꼴(머리 + `# Skill:` 제목)이거나 옛 Nabla 꼴(제목만)이면 글을 그대로
    두고, 그 밖(Claude · Codex 의 SKILL.md, 머리 없는 md)은 머리 넷과 세 절로 옮긴다 — 본문은 작업 절차에 넣고 비는 절(수행할 업무 ·
    검증 기준)은 비워 둔다. 빈 절이 있으면 초안이라 사람이 채우기 전에는 붙일 수 없다."""
    text = _normalize_text(content)
    doc = frontmatter.read(text)
    visibility = visibility_of(parse(normalize_name(fallback_name), text))
    titled = doc.body.split("\n", 1)[0].startswith(TITLE_PREFIX)
    if titled:
        name = normalize_name(doc.head.get("name") or fallback_name) if doc.has_head else normalize_name(fallback_name)
        if doc.has_head and doc.head.get("name") != name:
            kept_head = {**doc.head, "name": name}
            if visibility != "public":
                kept_head["visibility"] = "internal"
            text = render(kept_head, doc.body)
        return name, text, False
    head, body = _loose_head(text)
    name = normalize_name(head.get("name") or fallback_name)
    lines = body.strip("\n").split("\n")
    title = ""
    if lines and lines[0].startswith("# "):
        title, lines = lines[0][2:].strip(), lines[1:]
    title = _one_line(title or head.get("title") or name.replace("_", " ").strip().capitalize(), 200)
    new_head = {"name": name, "description": _one_line(head.get("description", "")),
                "when_to_use": _one_line(head.get("when_to_use") or head.get("when") or ""),
                "tools": _one_line(head.get("allowed_tools") or head.get("tools") or "")}
    if head.get("tags"):
        new_head[TAGS_KEY] = _one_line(head["tags"])
    # 느슨한 외부 머리를 정규형으로 옮겨도 내부·판독 불가 판정은 공개로 승격하지 않는다.
    if visibility != "public":
        new_head["visibility"] = "internal"
    procedure = _demote("\n".join(lines).strip("\n"))
    sections = [f"{TITLE_PREFIX}{title}", f"## {PART_TITLES['task']}", f"## {PART_TITLES['procedure']}",
                *([procedure] if procedure.strip() else []), f"## {PART_TITLES['checks']}"]
    return name, render(new_head, "\n\n".join(sections)), True


def _clean_path(value: Any) -> str:
    path = str(value or "").replace("\\", "/").strip()
    parts = [p for p in path.split("/") if p not in ("", ".", "..")]
    return "/".join(parts)[:400]


def _looks_like_skill(text: str) -> bool:
    doc = frontmatter.read(text)
    if doc.body.split("\n", 1)[0].startswith(TITLE_PREFIX):
        return True
    head, _ = _loose_head(_normalize_text(text))
    return bool(head.get("name") or head.get("description"))


def import_files(files: list[Mapping[str, Any]], *, confirm: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """파일 · 폴더 가져오기 — 화면이 고른 파일들(`{path, content}`, 경로는 고른 폴더 안의 상대 경로)을 스킬 편으로 옮겨 쓴다.

    폴더 안의 `SKILL.md` 는 그 폴더가 스킬 하나이고(이름은 머리의 name, 없으면 폴더 이름) 같은 폴더의 다른 파일은 옮기지 않고
    목록으로만 보인다. 그 밖의 md 는 한 편씩 — 스킬처럼 보이는 것(머리의 name · description, 또는 `# Skill:` 제목)만, 파일 하나를
    골랐으면 그 하나를. 원본은 읽기만 한다(서버는 원본 경로를 모른다).

    있는 이름은 덮지 않는다(`exists`). 키처럼 보이는 줄이나 절대 경로가 든 편이 있으면 `confirm` 없이는 아무것도 쓰지 않고
    `needs_confirm` 을 돌려준다. `dry_run` 은 쓰지 않고 미리 보기만 한다.
    """
    if not isinstance(files, list) or not files:
        raise SkillError("Choose a skill file or a folder to import")
    if len(files) > MAX_IMPORT_FILES:
        raise SkillError(f"An import is limited to {MAX_IMPORT_FILES} files — choose a smaller folder")
    rows = [{"path": _clean_path(f.get("path")), "content": f.get("content")} for f in files if isinstance(f, Mapping)]
    if sum(len(r["content"].encode("utf-8")) for r in rows if isinstance(r["content"], str)) > MAX_IMPORT_BYTES:
        raise SkillError("An import is limited to 8 MB of text — choose a smaller folder")
    md = [r for r in rows if r["path"].lower().endswith(".md") and isinstance(r["content"], str)]
    skill_dirs = {posixpath.dirname(r["path"]) for r in md if posixpath.basename(r["path"]).lower() == "skill.md"}

    def owner(path: str) -> Optional[str]:
        folder = posixpath.dirname(path)
        return next((d for d in sorted(skill_dirs, key=len, reverse=True)
                     if folder == d or (d and folder.startswith(d + "/")) or d == ""), None)

    existing = set(names())
    taken: set[str] = set()
    items: list[dict[str, Any]] = []
    for r in md:
        base = posixpath.basename(r["path"])
        is_skill_md = base.lower() == "skill.md"
        if not is_skill_md and owner(r["path"]) is not None:
            continue                                   # 스킬 폴더의 딸린 글 — 그 폴더의 목록에 보인다
        if not is_skill_md and len(rows) > 1 and not _looks_like_skill(r["content"]):
            continue                                   # 스킬로 보이지 않는 md — `ignored` 로 센다
        folder = posixpath.dirname(r["path"])
        fallback = posixpath.basename(folder) if is_skill_md else base[:-3]
        supporting = sorted(x["path"] for x in rows
                            if is_skill_md and x is not r and owner(x["path"]) == folder) if is_skill_md else []
        item: dict[str, Any] = {"source": r["path"], "supporting": supporting}
        if len(r["content"].encode("utf-8")) > MAX_FILE_BYTES:
            items.append({**item, "name": normalize_name(fallback), "status": "invalid", "draft": True,
                          "reasons": ["too_large"], "warnings": [], "converted": False})
            continue
        name, text, converted = convert(r["content"], fallback or "imported_skill")
        skill = parse(name, text)
        reserved = safepath.reserved_device_name(name)
        status = ("invalid" if reserved else "exists" if name in existing
                  else "duplicate" if name in taken else "new")
        taken.add(name)
        items.append({**item, "name": name, "title": skill.title, "status": status, "draft": skill.draft,
                      "reasons": ["reserved_name"] * bool(reserved) + list(skill.reasons),
                      "warnings": warnings_in(text), "converted": converted, "_text": text})
    listed = {i["source"] for i in items} | {s for i in items for s in i["supporting"]}
    ignored = sum(1 for r in rows if r["path"] not in listed)
    needs_confirm = any(i["status"] == "new" and i["warnings"] for i in items)
    blocked = needs_confirm and not confirm
    imported: list[str] = []
    if not dry_run and not blocked:
        with repository_edit.transaction():
            for i in items:
                if i["status"] != "new":
                    continue
                p = path_of(i["name"])
                if p is None:
                    i["status"] = "exists"
                    continue
                try:
                    atomic_io.create_text(p, i["_text"])
                except FileExistsError:
                    i["status"] = "exists"
                    continue
                i["status"] = "imported"
                skill_origin.record(i["name"], text_version(i["_text"]), skill_origin.Author("user", "import"))
                imported.append(i["name"])
    for i in items:
        i.pop("_text", None)
    return {"items": items, "imported": imported, "needs_confirm": needs_confirm and (dry_run or blocked),
            "ignored": ignored}


# ── Del 의 노드 스킬 카탈로그 ──────────────────────────────────────────────
# `agents/del/skills/node-skills-catalog.md` 안의 생성 구역 한 쌍(K1a 설계 §3.4). 구역 밖의 글은 사람이 쓰고, 구역 안의 표는
# `scripts/build_skill_catalog.py` 가 저장소의 머리로 다시 쓴다 — 거버넌스 시험이 추적 파일과의 일치를 잰다.
CATALOG_BEGIN = "<!-- generated: node skills -->"
CATALOG_END = "<!-- /generated -->"
