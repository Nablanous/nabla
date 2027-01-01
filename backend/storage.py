"""파일 기반 저장소 — structures / registry / runs 의 IO.

DB 없음. 구조는 JSON, registry 는 Markdown/JSON, run 은 runs/<date>/run_<id>/run.json.
구조 전적(stats)은 파일을 변형하지 않고 runs/ 를 스캔해 on-demand 로 집계한다.
"""
from __future__ import annotations

import functools
import json
import logging
import os
import re
import stat
import threading
import time
import unicodedata
import uuid
from collections.abc import Container, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple, Optional

from backend import atomic_io, design_assistant, model_catalog, read_scope, repository_edit, run_record, run_notes
from backend.optional_modules import lazy
from backend.schema.validator import load_schema, validate_structure

_db = lazy("backend.db")

_log = logging.getLogger("nabla.storage")


# 기본 뿌리는 한 번만 푼다 - `root()` 는 요청 하나에 천 번 넘게 불리고 Windows 의 realpath 는 호출마다 시스템 콜 둘이다.
_DEFAULT_ROOT = Path(__file__).resolve().parents[1]
_root_override: ContextVar[Optional[Path]] = ContextVar("nabla_storage_root", default=None)


@contextmanager
def using_root(data_root: Optional[Path | str]) -> Iterator[None]:
    """서버 없이 지정한 데이터 뿌리 하나만 읽는 호출이 이 스레드 안에서만 `root()` 를 옮긴다."""
    if data_root is None:
        yield
        return
    token = _root_override.set(Path(data_root))
    try:
        yield
    finally:
        _root_override.reset(token)


def root() -> Path:
    return _root_override.get() or Path(os.environ.get("NABLA_ROOT", _DEFAULT_ROOT))


def registry_dir() -> Path:
    return root() / "registry"


def structures_dir() -> Path:
    return root() / "structures"


def runs_dir() -> Path:
    return root() / "runs"


def _read_json(p: Path) -> Any:
    return json.loads(atomic_io.read_text(p))


def mcp_rows_for_edit(path: Path) -> list[dict[str, Any]]:
    """등록표를 바꿀 때는 조회용 빈 목록을 신뢰하지 않는다. 파일이 없을 때만 새로 시작한다."""
    try:
        rows = _read_json(path)
    except FileNotFoundError:
        if not path.is_symlink():
            return []
    except (ValueError, OSError, RecursionError):
        pass
    else:
        if isinstance(rows, list) and all(isinstance(r, dict) and isinstance(r.get("id"), str)
                                          and r["id"].strip() for r in rows):
            if len({r["id"] for r in rows}) == len(rows):
                return rows
    raise OSError("Cannot read the existing MCP server list. Check mcp.json before editing")


def _write_json_atomic(p: Path, obj: Any) -> None:
    """JSON 원자적 쓰기 — tmp + os.replace.

    이 리포의 저장은 대부분 **읽는 쪽이 동시에 도는** 파일이다(레지스트리는 매 list_models
    마다, run.json 은 완료 훅이 쓰는 동안 UI 가 폴링). 직접 write_text 면 잘린 파일을 읽는
    창이 열린다(2026-08-02 run.json 에서 JSONDecodeError 실측). tmp 이름은 작성자별
    유일(pid+uuid) — 고정 이름이면 동시 갱신이 서로의 tmp 를 가로챈다.

    ⚠️ **newline 인자를 빼지 마라**(2026-08-24). 여기를 지나는 `structures/`·
    `registry/models.json`·`registry/settings.json` 은 전부 **git 추적 대상**인데,
    Windows 의 기본 `write_text` 는 개행을 CRLF 로 번역한다. HEAD 가 순수 LF 이므로
    저장 한 번에 파일 전량이 뒤집혀 diff 가 통째로 뜬다 — `registry/settings.json` 이
    실제로 그 상태로 커밋 대기 중이었다. 이 모듈의 다른 write_text 도 같은 이유로 전부
    newline 을 고정한다.

    구현은 `backend/atomic_io.py` 한 곳이다 — Windows 공유 위반(읽는 쪽이 대상을 열고 있는 몇 밀리초)을 짧게 재시도하고
    실패하면 tmp 를 지운다(감사 S-10).
    """
    if p.name == "mcp.json" and p == registry_dir() / p.name:
        # 조회 중 일시적인 오류로 기존 행이 빠졌어도 한 건 편집이 다른 서버까지 지울 수 없다.
        before = {r["id"]: r for r in mcp_rows_for_edit(p)}
        after = {r["id"]: r for r in obj}
        changes = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
        if len(changes) > 1 or any(before[k].get("source") != USER_SOURCE for k in changes & before.keys()):
            raise OSError("The MCP server list changed. Reload before editing")
    atomic_io.write_json(p, obj)


# ── 구조(structures) ────────────────────────────────────────────────
# meta.group 은 표시값이자 저장값이다 — 라이브러리에서 사용자가 자유 텍스트로 편집하고,
# 그 문자열이 그대로 structure JSON 에 들어간다. 표기 정본은 영어로 옮겼지만 예전 한글 값으로
# 저장된 구조가 사용자 NABLA_ROOT 아래 남아 있을 수 있어, 판정은 양쪽을 모두 인정한다.
# 프런트 짝은 frontend/src/lib/groups.js — 한쪽만 고치면 숨긴 구조가 다른 표면에서 되살아난다.
_INTERNAL_GROUPS = {"Internal", "내부 구조"}


def _structure_file(p: Path) -> Optional[dict[str, Any]]:
    """구조 파일 하나 — 못 읽거나(UTF-8 아님 포함) 모양이 어긋나면 None. 한 편이 카탈로그 전체와 모든 run 의 검증
    (`get_structure` 가 이 함수를 지난다)을 죽이지 않게 한다(감사 S-12)."""
    try:
        s = _read_json(p)
    except (OSError, ValueError):
        return None
    meta = s.get("meta") if isinstance(s, dict) else None
    if not isinstance(meta, dict) or not isinstance(meta.get("id"), str) or not meta["id"]:
        return None
    # 초안 소유권과 기존 실행 승인에 쓰는 지문은 파일에 저장된 모양으로 잰다.
    return s


def _load_all_structures() -> dict[str, dict[str, Any]]:
    """id -> structure. 사용자가 저장한 팀(`structures/<id>.json`, source `saved`)과 옛 자동 생성 구조(`generated/` — D108 이전,
    source `generated`)뿐이고 같은 id 면 저장본이 이긴다. 출하 팀(옛 `structures/presets/`)은 읽지 않는다 — 설치본에 남은 그 폴더는
    판 병합이 걷는다(`bootstrap._merge_presets`)."""
    from backend import team_compat

    out: dict[str, dict[str, Any]] = {}
    for p, source in _team_files():
        s = _structure_file(p)
        if s is not None:
            out[s["meta"]["id"]] = {"struct": team_compat.upgrade_structure(s), "source": source, "path": str(p)}
    _warn_generated_missing(out)
    return out


def _team_files() -> list[tuple[Path, str]]:
    """팀 파일과 출처 — 옛 자동 생성이 먼저고 저장한 팀이 나중이다(같은 id 면 나중 것이 이긴다)."""
    gen = structures_dir() / "generated"
    old = sorted(gen.glob("*.json")) if gen.is_dir() else []
    return [*((p, "generated") for p in old), *((p, "saved") for p in sorted(structures_dir().glob("*.json")))]


# structures/generated/ 소실 경고 상태 — 루트 경로별로 **한 번만** 짖는다.
# `_load_all_structures` 는 get_structure 마다 도는 뜨거운 경로라 매 호출 경고는 스팸이다.
# tmp 루트를 쓰는 테스트가 실루트의 몫을 미리 소진하지 않도록 키를 루트로 잡는다.
_gen_missing_checked: set[str] = set()


def _warn_generated_missing(loaded: Container[str]) -> None:
    """`structures/generated/` 가 없어졌다는 사실을 **근거와 함께** 한 번 남긴다.

    `_load_all_structures` 는 이 디렉터리를 `if gen.is_dir():` 로 감싸 무음으로 건너뛴다.
    옛 자동 설계(Stage C — 생성기 자체는 D108 에서 걷혔다)가 만든 구조는
    오직 여기에만 산다 — 앱 밖에서 폴더를 지우면 그 구조들이 신호 없이 사라지고, 그
    구조로 완주한 run 은 `get_structure` 가 None 을 돌려주는 유령이 된다(라이브러리에도
    안 뜨고 재실행도 안 된다).

    실측 2026-08-11: 실 runs/ 에 meta.group='generated' 로 완주(status=completed)한 run 이
    2건 남아 있는데(gen-a08c0d79 · gen-f114c334) 두 구조 파일 모두 디스크에 없다.

    ⚠️ 무조건 짖지 않는다 — 갓 설치한 루트에는 generated/ 가 원래 없어서 그건 손실이
    아니다. runs/ 를 훑어 **해석 불가능한 생성 구조를 실제로 참조하는 run** 이 있을 때만
    경고한다(실측 319건 전수 스캔 0.03초, 프로세스당 루트별 1회).
    """
    root_key = str(structures_dir())
    if root_key in _gen_missing_checked or (structures_dir() / "generated").is_dir():
        return
    _gen_missing_checked.add(root_key)   # 스캔 실패해도 재시도하지 않는다(뜨거운 경로 보호)
    orphans: dict[str, str] = {}
    try:
        for key, st in iter_run_stats(runs_dir()):
            stat = _run_stat(key, st)
            # group='generated' 는 옛 자동 설계(D108 에서 걷힘)가 박던 값 = 그 산물의 표식
            if stat is not None and stat[4] == "generated" and stat[0] and stat[0] not in loaded:
                orphans.setdefault(str(stat[0]), os.path.basename(os.path.dirname(key)))
    except OSError:
        return
    if not orphans:
        return
    sample = ", ".join(f"{sid}({d})" for sid, d in sorted(orphans.items())[:5])
    _log.warning(
        "structures/generated/ is missing — %d generated structure(s) referenced by finished "
        "runs can no longer be resolved: %s%s",
        len(orphans), sample, " …" if len(orphans) > 5 else "")


def list_structures() -> list[dict[str, Any]]:
    """팀 목록 — 화면마다 3초에 한 번 부른다. 줄 안의 `graph` 는 다음 부름과 나눠 쓰니 고치지 않는다(`_listed_team`)."""
    stats = _aggregate_stats_by_structure()
    files = _team_files()
    listed = dict(row for p, source in files if (row := _listed_team(p, source)) is not None)
    _warn_generated_missing(listed)
    for gone in _listed_teams.keys() - {str(p) for p, _source in files}:
        _listed_teams.pop(gone, None)
    # agent 전용 내부 실행체는 get_structure(id)로 해석 가능하게 유지하되 공개 카탈로그
    # (웹·CLI·오케스트레이터)에서는 숨긴다. 사용자는 공개 agent 진입점만 선택한다.
    result = [{**row, "meta": {**row["meta"], "stats": stats.get(sid, row["meta"].get("stats") or _empty_stats())}}
              for sid, row in listed.items() if row["meta"].get("group") not in _INTERNAL_GROUPS]
    return sorted(result, key=lambda r: r["meta"]["name"])


# 팀 파일 → (장치 · 번호 · 수정 시각 · 크기, 그 팀의 id, 전적을 뺀 목록의 줄)
_listed_teams: dict[str, tuple[tuple[int, int, int, int], str, dict[str, Any]]] = {}
_TEAM_SETTLED_NS = 3 * 1_000_000_000


def _listed_team(path: Path, source: str) -> Optional[tuple[str, dict[str, Any]]]:
    """(팀의 id, 전적을 뺀 목록의 줄). 파일이 그대로면 다시 읽지 않는다(D827) — 팀마다 파일을 풀고, 칸을 스키마에 대고, 지문을 재는 것이 목록의 절반이었다.
    못 읽은 파일과 방금 바뀐 파일은 남기지 않는다 — 저장하는 순간의 거절이 굳거나, 시계 눈금 하나 안의 두 번째 저장을 놓치지 않게."""
    from backend import team_compat

    key = str(path)
    try:
        st = os.stat(path)
    except OSError:
        return None
    stamp, known = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size), _listed_teams.get(key)
    if known is not None and known[0] == stamp:
        return known[1], known[2]
    s = _structure_file(path)
    if s is None:
        return None
    struct = team_compat.upgrade_structure(s)
    # graph 포함 — 라이브러리 카드의 토폴로지 미리보기용(로컬 파일 기반이라 부담 없음). 그렇게 읽을 수 없는 손편집 그래프는 그래프 없는 편처럼
    # 미리보기 없이 낸다 — 그 팀은 목록에 남아 지울 수 있다
    graph = struct.get("graph")
    row = {"meta": _listed_meta(struct["meta"]), "source": source, "graph": graph if graph_readable(graph) else None,
           "base_version": repository_edit.version_of(struct)}
    # 도는 방식(D644)만 policy 의 꼴 그대로 싣는다 - Studio › Workflows 가 고정 흐름만 고르고(D698) 화면이 문서와 같은 판정(`isDynamic`)을 쓴다. 나머지 policy 는 목록에 없다
    policy = struct.get("policy")
    orchestration = policy.get("orchestration") if isinstance(policy, dict) else None
    if isinstance(orchestration, dict):
        row["policy"] = {"orchestration": orchestration}
    if time.time_ns() - st.st_mtime_ns > _TEAM_SETTLED_NS:
        _listed_teams[key] = (stamp, struct["meta"]["id"], row)
    return struct["meta"]["id"], row


@functools.lru_cache(maxsize=1)
def _meta_rules() -> dict[str, Any]:
    """meta 칸마다 스키마의 그 칸 정의 — 칸 정의가 다른 `$defs` 를 가리켜도 풀리게 스키마의 `$defs` 를 둔 채 가리킨다."""
    from jsonschema import Draft202012Validator

    defs = load_schema()["$defs"]
    return {key: Draft202012Validator({"$defs": defs, "$ref": f"#/$defs/meta/properties/{key}"}) for key in defs["meta"]["properties"]}


def _listed_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """목록이 내는 meta — 저장 파일은 손으로 고칠 수 있어 칸이 스키마의 꼴이 아닐 수 있다(null · 숫자 이름, 목록인 그룹 …). 그런 칸은 없는
    칸으로 읽고 이름이 없으면 id 를 이름으로 보인다 — 목록의 정렬 · 그룹 거름과 목록을 읽는 화면 · Del · CLI 가 그 한 편으로 죽지 않는다. 파일은 그대로다."""
    rules = _meta_rules()
    out = {key: value for key, value in meta.items() if key not in rules or rules[key].is_valid(value)}
    out.setdefault("name", meta["id"])
    return out


def graph_readable(graph: Any) -> bool:
    """카드 · 캔버스 · Del · CLI 가 기대는 그래프의 꼴 — 객체이고 스키마의 목록 칸(노드 · 엣지 · 병렬 그룹 · 최종 후보)이 목록이다. 노드는 스키마가
    요구하는 칸이라 없거나 null 이어도 안 된다 — 상세 화면 · 캔버스는 그것을 기본값 없이 읽는다. 나머지는 없거나 null 이면 화면의 `x || []` 가 빈
    목록으로 읽는다. 빈 객체 `{}` 는 목록이 아니다 — JS 에서 참이라 `x || []` 가 그대로 쓴다. 노드 · 엣지의 원소는 객체이고 병렬 그룹은 노드 목록을
    든 객체다 — 카드와 Studio 가 원소의 칸(`e.from` · `n.id` · `p.nodes.forEach`)을 바로 읽는다. 저장 파일은 손으로 고칠 수 있어 아닐 수 있다 —
    목록은 그 미리보기를 빼고 단건 읽기(`GET /api/structures/{id}`)는 거절한다."""
    if not (isinstance(graph, dict) and isinstance(graph.get("nodes"), list)
            and all(graph.get(key) is None or isinstance(graph.get(key), list) for key in ("edges", "parallel_groups", "final_outputs"))):
        return False
    return (all(isinstance(item, dict) for item in [*graph["nodes"], *(graph.get("edges") or [])])
            and all(isinstance(group, dict) and isinstance(group.get("nodes"), list) for group in graph.get("parallel_groups") or []))


def get_structure(structure_id: str) -> Optional[dict[str, Any]]:
    rec = _load_all_structures().get(structure_id)
    return rec["struct"] if rec else None


def structure_snapshot(ids: Iterable[str]) -> dict[str, dict[str, Any] | None]:
    """미리보기 한 번에 쓰는 구조들만 한 판에서 꺼낸다. 다음 요청까지 보관하지 않는다."""
    catalog = _load_all_structures()
    return {sid: catalog[sid]["struct"] if sid in catalog else None for sid in ids}


_SID_LIMIT = 80
_SID_RE = re.compile(rf"^[A-Za-z0-9가-힣_\-.]{{1,{_SID_LIMIT}}}$")


# ── 파일명·페이지명 공통 규칙 ───────────────────────────────────────
# 같은 문자셋이 storage._MD_STEM_RE · brain._RAW_STEM_RE · brain._INGEST_PAGE_RE ·
# brain._MAINTAIN_PAGE_RE · memory._PAGE_RE 다섯 곳에 복제돼 있었다. 한 곳에서 정의해
# 전부 같이 넓어지게 한다 — raw 이름만 넓히면 서버가 쓰는 `summaries/<원본명>.md` 가
# ingest 페이지 가드에 걸려 인제스트가 조용히 실패한다(첨부는 올라가는데 위키가 안 생김).
NAME_CHARS = r"A-Za-z0-9가-힣ㄱ-ㅎㅏ-ㅣ_.()\[\],&'+#%@!~;=·–—’ \-"
NAME_MAX_BYTES = 200            # ext4 파일명 255바이트 한계 - '.md' 접미 - 여유
_NAME_RE = re.compile(rf"^[{NAME_CHARS}]{{1,220}}$")
NAME_ERROR = ("Invalid file name — only letters, Hangul, digits and "
              "_ - . space ( ) [ ] , & ' + # % @ ! ~ ; = are allowed, "
              f"within {NAME_MAX_BYTES} UTF-8 bytes")


def normalize_name(name: str) -> str:
    """유니코드 NFC 정규화. macOS·일부 동기화 클라이언트가 만드는 NFD 분해형 한글은
    조합 자모(U+11xx)라 `가-힣` 범위에 걸리지 않아 '논문.pdf' 조차 거부됐다."""
    return unicodedata.normalize("NFC", name)


def name_ok(stem: str, *, max_bytes: int = NAME_MAX_BYTES) -> bool:
    """문자셋 + 길이 검사. 길이를 문자 수가 아니라 UTF-8 바이트로 재는 이유: 한글은
    3바이트라 220자면 660바이트가 되어 ext4 의 255바이트 한계에서 OSError 가 된다."""
    if not _NAME_RE.fullmatch(stem) or not stem.strip(" ."):
        return False
    return len(stem.encode("utf-8")) <= max_bytes




def _check_sid(structure_id: str) -> str:
    """구조 id 정제 — 경로 구분자·탈출(`../`) 차단. 파일 경로에 쓰이는 모든 곳의 가드.

    '..' 은 정규식(점 허용)도 Path.name 도 통과하므로 명시 거부(적대리뷰 2026-07-11).
    """
    sid = structure_id or ""
    if sid in (".", "..") or Path(sid).name != sid or not _SID_RE.fullmatch(sid):
        raise ValueError(
            f"Invalid structure id: {structure_id!r} "
            "(letters, Hangul, digits, - _ . only; 80 chars max)")
    return sid


def _structure_for_edit(sid: str) -> tuple[Path, dict[str, Any] | None]:
    """편집 잠금 안에서 목록의 문서와 실제 대상이 같은지 확인한다. 못 읽는 저장본도 이름을 점유한다."""
    rec = _load_all_structures().get(sid)
    saved = structures_dir() / f"{sid}.json"
    for path in (saved, saved.parent / "generated" / saved.name):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        # Windows Path 비교는 대소문자를 접는다. 목록이 읽은 실제 파일명의 철자까지 대조한다.
        if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or rec is None or rec["path"] != str(path)):
            raise repository_edit.DocumentConflict("The team file is unreadable or its name and ID do not match")
        return path, rec["struct"]
    if rec is not None:
        raise repository_edit.DocumentConflict("The team file moved or its name and ID do not match")
    return saved, None


@repository_edit.serialized
def save_structure(struct: dict[str, Any], *, base_version: str | None = None) -> dict[str, Any]:
    """검증 후 structures/<id>.json 에 저장."""
    base_version = base_version if base_version is not None else struct.get("base_version")
    from backend import team_compat

    struct = team_compat.upgrade_structure(repository_edit.clean_document(struct))
    sid = _check_sid((struct.get("meta") or {}).get("id"))
    source, previous = _structure_for_edit(sid)
    repository_edit.check_version(struct, previous, base_version)
    res = validate_structure(struct, registry_dir=registry_dir(), structure_lookup=get_structure)
    if not res.valid:
        raise ValueError("; ".join(res.errors))
    sid = _check_sid(struct["meta"]["id"])  # 경로 탈출로 프로젝트 밖 임의 쓰기 차단(감사 수정)
    if sid.startswith("single_"):
        # 단일 모델 모드(D27)의 휘발성 run 이 meta.id 'single_<model>' 을 쓴다 — 동명 저장
        # 구조가 있으면 라이브러리 stats 집계·Runs 필터가 오염되므로 접두어를 예약한다.
        raise ValueError("'single_' prefix is reserved for single-model mode — use another id")
    if sid.startswith("method_"):
        # 같은 이유로 옛 기법 모드(D59 — 빌더와 함께 없어졌다)의 휘발성 구조 id 'method_<기법>' 도 예약. 그 run 들이 디스크에
        # 남아 있어 예약을 풀면 동명 저장 팀이 그 집계를 오염시킨다.
        raise ValueError("'method_' prefix is reserved for runs of the old pattern mode — use another id")
    if sid.startswith("component_"):
        # D66 개명 전 이름. 디스크에 meta.id 'component_<기법>' 인 run 이 남아 있으므로
        # 예약을 풀면 동명 저장 구조가 그 run 들의 집계를 오염시킨다 — 계속 막는다.
        raise ValueError("'component_' prefix is reserved for the old method mode — use another id")
    # 'nabla' 구조 id 예약은 D52 에서 해제됐다. 그 예약이 지키던 나머지(named MoA 의 ∇ 항목·라우터의 자기 제외)는
    # D108 에서 그 표면과 함께 없어졌다. (구 예약 id 'del' 도 D34 에서 해제.)
    _check_new_node_skills(struct, previous or {})
    from backend import repository_attachments

    repository_attachments.validate_team(struct, previous or {})
    # 원자적 쓰기(D114) — Build 가 저장하는 동안 목록 조회가 잘린 파일을 읽지 않게. 내용·LF 는 그대로다.
    target = structures_dir() / f"{sid}.json"
    try:
        # 옛 generated 사본 위에 처음 저장할 때도 빈 이름만 차지한다.
        atomic_io.write_json(target, struct, create_only=previous is None or source != target)
    except FileExistsError as exc:
        raise repository_edit.DocumentConflict("A team file already exists here. Reload before saving") from exc
    return struct


def _check_new_node_skills(struct: dict[str, Any], previous: dict[str, Any]) -> None:
    """새 노드 스킬만 attachable 로 검사한다. 이미 저장본/generated 팀에 붙은 초안과 실행 검증은 그대로다."""
    from backend import skill_store

    # 저장본은 손편집 파일일 수 있다 — 읽히는 노드의 읽히는 스킬만 이미 붙은 것으로 센다
    old_nodes = {n["id"]: n for n in repository_edit.nodes_of(previous) if isinstance(n, dict) and isinstance(n.get("id"), str)}
    for node in struct["graph"]["nodes"]:
        old = old_nodes.get(node["id"], {}).get("skills")
        had = {skill_store.reference_key(s) for s in old if isinstance(s, str)} if isinstance(old, list) else set()
        for name in node.get("skills") or []:
            if skill_store.reference_key(name) in had:
                continue
            ok, reasons = skill_store.attachable(name, registry_dir=registry_dir())
            if ok:
                continue
            if reasons == ("missing",):
                raise ValueError(f"{name} is not in the skill library")
            raise ValueError(f"{name} is a draft and cannot be attached yet — finish it in Skills first")


def fork_structure(structure_id: str, new_name: Optional[str] = None) -> dict[str, Any]:
    src = get_structure(structure_id)
    if src is None:
        raise KeyError(structure_id)
    new = json.loads(json.dumps(src))  # deep copy
    new["meta"]["parent_id"] = structure_id
    new["meta"]["version"] = int(src["meta"].get("version", 1)) + 1
    new["meta"]["status"] = "draft"
    if new_name:
        new["meta"]["name"] = new_name
    for _ in range(16):
        suffix = f"-fork-{uuid.uuid4().hex[:4]}"
        new["meta"]["id"] = structure_id[:_SID_LIMIT - len(suffix)] + suffix
        try:
            return save_structure(new, base_version=repository_edit.NEW_DOCUMENT_VERSION)
        except repository_edit.DocumentConflict:
            continue
    raise repository_edit.DocumentConflict("Could not find an unused team ID. Try duplicating again")


@repository_edit.serialized
def delete_structure(structure_id: str) -> dict[str, Any]:
    """저장본(없으면 옛 generated/ 구조) 삭제 → `{"deleted": True}`. 없으면 KeyError."""
    structure_id = _check_sid(structure_id)
    path, previous = _structure_for_edit(structure_id)
    if previous is None:
        raise KeyError(structure_id)
    # 지우기는 쓰기와 같은 재시도를 지난다 — 다른 프로세스가 잠깐 쥐면 WinError 32 로 500 이 났다(프런트 e2e). 끝내 쥐여 있으면
    # atomic_io.FileBusy → API 는 409(main 의 처리기).
    atomic_io.unlink(path)
    return {"deleted": True}


# ── 레지스트리 ──────────────────────────────────────────────────────
def list_models() -> list[dict[str, Any]]:
    """models.json + 모델 카탈로그 투영 + 가용성 자동 감지(available/availability_reason 계산 필드 부여).

    모델 목록 · 강도 · 단가 · 은퇴 표지의 정본은 `registry/model-catalog.json` 이다(`backend/model_catalog.py`) — 행은 실행 선언
    (명령 · 어댑터 · 인증 파일)만 들고 카탈로그가 나머지를 채운다. 등록된 끝점의 합성 행도 여기서 나온다."""
    from backend.availability import display_only, enrich_models

    def read() -> list[dict[str, Any]]:
        rows = read_model_rows()
        return enrich_models(rows) if rows else []

    # 표시용 읽기 범위(D642 - 낡은 프로브 값을 받는다)의 목록은 판정용과 다른 열쇠에 기억한다 - 같은 요청 범위의 판정이 그 목록을 받지 않게
    return read_scope.once("storage.list_models:display" if display_only() else "storage.list_models", read)


def read_model_rows() -> list[dict[str, Any]]:
    """`models.json` 행 + 카탈로그 투영 — 가용성 · 발견 계산이 **없는** 읽기(프로브를 안 띄우는 경로의 공용 문). 파일이 없으면 빈 목록,
    못 읽거나 모양이 틀리면 예외(`list_models` 와 같다). 객체가 아닌 행은 건너뛴다."""
    p = registry_dir() / "models.json"

    def _load() -> list[dict[str, Any]]:
        if not p.exists():
            return []
        rows = _read_json(p)
        if not isinstance(rows, list):
            raise ValueError("registry/models.json format error (not a list)")
        return [r for r in model_catalog.project_rows(rows) if isinstance(r, dict)]

    # 요청 범위 안에서 카탈로그 투영을 한 번만 돌리고 얕은 사본을 돌려준다(D927)
    return [dict(r) for r in read_scope.once(("storage.read_model_rows", str(p)), _load)]


def _drop_unlisted_successors(row: dict[str, Any]) -> dict[str, Any]:
    """새 목록에 없는 이름이 낀 `superseded_by` 행을 뺀 행(없으면 그대로) — 옛 이름이 목록에서 빠졌으면 그 표지를 읽을 곳이 없고,
    새 빌드가 빠졌으면 가리킬 곳이 없다.

    새로 고침은 벤더 CLI 가 말한 목록을 옮겨 적는 것이고 그 목록은 플랜마다 다르다(같은 이름이 어느 계정에는 없다). 대체 표지가 그 목록을
    막아서면 안 된다. `submodel_efforts` · 단가 · `billing_notes` 는 값이 있는 선언이라 건드리지 않는다 — 목록 밖이 되면 거절이 맞다.
    """
    marks = row.get("superseded_by")
    if not isinstance(marks, dict):
        return row
    listed = set(row.get("submodels") or [])

    def stale(old: Any, new: Any) -> bool:      # 문자열이 아닌 값은 그대로 두어 검증이 말하게 한다
        return isinstance(old, str) and isinstance(new, str) and (old not in listed or new not in listed)

    kept = {old: new for old, new in marks.items() if not stale(old, new)}
    if len(kept) == len(marks):
        return row
    return {k: (kept if k == "superseded_by" else v) for k, v in row.items() if k != "superseded_by" or kept}


def set_submodels(model_id: str, submodels: list[str], *, submodel_efforts: Optional[dict[str, list[str]]] = None,
                  cli_names: Optional[dict[str, tuple[str, str]]] = None) -> dict[str, Any]:
    """`models.json` 엔트리 하나의 `submodels` **한 칸만** 다시 쓴다(S10 모델 목록 새로 고침).

    `save_model` 이 내장 편(`source != user`)의 수정을 거부하는 것은 폼 하나가 카탈로그를 망가뜨리지 않게 한 규칙이고 옳다.
    새로 고침은 폼이 아니라 **벤더 CLI · 로컬 서버의 말**을 한 칸에 옮겨 적는 것이라 그 칸만 여는 문을 따로 둔다. 불변식
    (`validate_model_entry` 의 셋 — 기본 모델은 목록 안 · `submodel_efforts` 키는 목록 안 · `retire_after` 는 목록 밖)을 새
    목록으로 재검사해 어긋나면 파일에 손대지 않고 `ValueError`. 반환은 갱신된 원본 행(계산 필드 없음). 새 목록에 없는 이름이 낀
    `superseded_by` 행은 거절하지 않고 같이 뺀다(`_drop_unlisted_successors`).
    `submodel_efforts` 를 명시적으로 넘기면 로컬 추론 모델의 감지된 강도 표도 함께 갱신한다.
    `cli_names`(`{이름: (CLI 의 지금 이름, ID)}`, D814)는 카탈로그가 말하는 것과 다른 것만 `submodel_labels` · `submodel_ids` 로 행에 남긴다.
    """
    p = registry_dir() / "models.json"
    models = _read_json(p) if p.exists() else []
    if not isinstance(models, list):
        raise ValueError("registry/models.json format error (not a list)")
    listed: list[str] = []
    for s in submodels:                       # 중복은 한 번만, 순서는 그대로
        name = str(s).strip()
        if name and name not in listed:
            listed.append(name)
    if not listed:
        raise ValueError("submodels is empty")
    for i, m in enumerate(models):
        if m.get("id") != model_id:
            continue
        updated = {**m, "submodels": listed}
        if submodel_efforts is not None:
            cleaned = {
                str(k): [str(e) for e in v if isinstance(e, str) and e]
                for k, v in submodel_efforts.items()
                if str(k) in listed and isinstance(v, list) and v
            }
            if cleaned:
                updated["submodel_efforts"] = cleaned
            else:
                updated.pop("submodel_efforts", None)
        if cli_names:
            for key in ("submodel_ids", "submodel_labels"):
                updated.pop(key, None)
            shipped = model_catalog.project_row(updated)
            ids, labels = shipped.get("submodel_ids") or {}, shipped.get("submodel_labels") or {}
            said = {"submodel_ids": {name: ident for name, (_shown, ident) in cli_names.items() if ids.get(name) != ident},
                    "submodel_labels": {name: shown for name, (shown, _ident) in cli_names.items() if labels.get(name, name) != shown}}
            updated.update({key: rows for key, rows in said.items() if rows})
        row = _drop_unlisted_successors(updated)
        # 카탈로그가 채우는 칸(은퇴 표지 · 모델별 강도)까지 보고 검사한다 — 원본 행에는 그 칸이 없다
        errs = [e for e in validate_model_entry(model_catalog.project_row(row), projected=True)
                if "submodels" in e or "retiring model" in e or "default model" in e]
        if errs:
            raise ValueError("; ".join(errs))
        models[i] = row
        _write_json_atomic(p, models)
        return row
    raise KeyError(model_id)


# 목록·새로 고침이 팀 실행 **없이** 띄우는 명령 선언 — `availability` 의 `auth_probe`(모델 목록을 읽을 때마다), `model_refresh` 의
# `models_command`(새로 고침). 검토 전의 번들 모델에서는 뺀다(2차 감사 V2-S-5).
UNATTENDED_COMMAND_FIELDS = ("auth_probe", "models_command")


def model_declaration(row: dict[str, Any]) -> dict[str, Any]:
    """모델 선언 한 행 → 사람이 검토할 실행 선언(있는 칸만, 사본). 가져오기 미리보기의 `risks.models[]` 한 칸이다 — 번들(V2-S-5)과
    로스터 가져오기(하네스 카탈로그의 실측 argv)가 같은 모양을 낸다. CLI 는 명령·어댑터·`cli` 전부(인자·env·세션·강도 인자), ACP
    에이전트는 `acp` 전부(D135 — 띄우는 인자·env·세션에 싣는 값), API 는 `api` 전부(주소·키 변수 이름), 셋 다 팀 실행 없이 도는 명령
    선언(`UNATTENDED_COMMAND_FIELDS`)."""
    out: dict[str, Any] = {"id": row.get("id"), "interface": row.get("interface")}
    for key in ("adapter", "command", "cli", "acp", "api", *UNATTENDED_COMMAND_FIELDS):
        if row.get(key) not in (None, "", {}, []):
            out[key] = json.loads(json.dumps(row[key]))
    return out


def _mark_disabled(row: dict[str, Any], reason: str) -> None:
    """검토 전이라 꺼진 행으로 — `available: false`·사유를 달고 팀 실행 없이 도는 명령 선언을 뺀다(`merge_models`·`save_model` 공용).
    `check_availability` 가 가장 먼저 읽는 수동 비활성 표지라 CLI 탐색·`auth_probe`·API 포트 프로브가 안 돌고, 실행 프리플라이트가
    그 모델 노드를 막고, 러너의 폴백 후보에서도 빠진다. 켜는 길은 폼 저장이다 — `_model_defaults` 가 두 표지를 걷는다."""
    for key in UNATTENDED_COMMAND_FIELDS:
        row.pop(key, None)
    row["available"] = False
    row["unavailable_reason"] = reason


@repository_edit.serialized
def merge_models(entries: list[dict[str, Any]], *, disabled_reason: Optional[str] = None) -> list[str]:
    """models.json 에 없는 id 만 append — 기존 항목은 절대 변경하지 않음(번들 import 전용).

    반환: 추가된 model id 목록. **새로 들이는 항목은 폼 등록(`save_model`)과 같은 검증을 지난다**(D117) —
    번들은 남이 만든 파일이다. 검증 없이 붙이면 `command`·`cli.args` 가 아무 실행 선언이나 카탈로그에 들어가고,
    그 모델을 가리키는 팀을 돌리는 순간 그 명령이 뜬다. 하나라도 어긋나면 **아무것도 쓰지 않고** ValueError 다.
    들인 항목은 `source: user` 로 표시한다 — 화면에서 고치고 지울 수 있어야 한다(내장 표시를 번들이 주장하지 못한다).

    `disabled_reason` 을 주면 새 행을 **꺼진 채** 들인다(2차 감사 V2-S-5, `_mark_disabled`) — `available: false` 와 그 사유, 그리고
    팀 실행 없이 도는 명령 선언(`UNATTENDED_COMMAND_FIELDS`)은 뺀다. 켜는 길은 폼 저장(`save_model`)이다 — 검토하고 저장한 것이
    곧 승인이다.
    """
    if not entries:
        return []
    p = registry_dir() / "models.json"
    models = _models_for_merge(p)
    rows, problems = _merge_rows(models, entries)
    if problems:
        raise ValueError(MERGE_ERROR + " | ".join(problems))
    if disabled_reason:
        for row in rows:
            _mark_disabled(row, disabled_reason)
    if rows:
        _write_json_atomic(p, models + rows)
    return [r["id"] for r in rows]


MERGE_ERROR = "models_required.json has entries that cannot be registered — "


def merge_problems(entries: list[dict[str, Any]]) -> list[str]:
    """`merge_models` 가 거절할 항목들(쓰기 없음) — 번들이 **자산을 쓰기 전에** 부른다(반쪽 import 방지)."""
    if not entries:
        return []
    return _merge_rows(_models_for_merge(registry_dir() / "models.json"), entries)[1]


def models_to_add(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`merge_models` 가 **새로 붙일** 행(쓰기 없음) — 번들 미리보기가 이 기계의 새 실행 선언을 보여 주는 자리(V2-S-5).
    같은 `_merge_rows` 를 지나므로 보여 준 것과 쓰는 것이 갈라지지 않는다."""
    if not entries:
        return []
    return _merge_rows(_models_for_merge(registry_dir() / "models.json"), entries)[0]


def _models_for_merge(p: Path) -> list[Any]:
    try:
        models = _read_json(p) if p.exists() else []
    except json.JSONDecodeError as e:
        raise ValueError(f"registry/models.json parse failed — repair it before touching: {e}")
    if not isinstance(models, list):
        raise ValueError("registry/models.json format error (not a list)")
    return models


def _merge_rows(models: list[Any], entries: list[Any]) -> tuple[list[dict[str, Any]], list[str]]:
    known = {m.get("id") for m in models if isinstance(m, dict)}
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    for e in entries:
        mid = e.get("id") if isinstance(e, dict) else None
        if not isinstance(mid, str) or not mid.strip() or mid in known:
            continue
        errs = validate_model_entry(e)
        if errs:
            problems.append(f"'{mid}': " + "; ".join(errs))
            continue
        row = _model_defaults({**e, "id": mid.strip()})
        rows.append(row)
        known.add(row["id"])
    return rows, problems


# ── 사용자 등록 모델(D62) ───────────────────────────────────────────
# 내장 카탈로그(벤더 CLI·API)는 리포가 관리하고, 사용자가 UI 로 붙인 외부 에이전트는
# 같은 파일에 `"source": "user"` 표시로 함께 산다. 표시가 있는 항목만 API 로 고치고
# 지울 수 있다 — 그래야 폼 하나가 내장 엔트리를 망가뜨리는 일이 없다.
USER_SOURCE = "user"


def _default_model_of(entry: dict[str, Any]) -> Optional[str]:
    """submodel 미지정 시 실제로 도는 모델명 — CLI 는 cli_model, API 는 api.model."""
    return entry.get("cli_model") or ((entry.get("api") or {}).get("model"))


def validate_model_entry(entry: dict[str, Any], *, projected: bool = False, today: Optional[date] = None) -> list[str]:
    """등록 폼 입력 검증 — 오류 목록(빈 리스트 = 통과).

    tests/test_registry_invariants.py 가 카탈로그 전체에 강제하는 불변식을 **등록 시점에**
    미리 건다. 안 그러면 사용자가 UI 로 넣은 엔트리 하나가 리포 테스트를 깨뜨린다.

    `projected` 는 카탈로그 투영을 마친 행을 검사하는 믿는 길(씨앗 굽기 · 새로 고침 · 병합)의 표지다. 아니면(기본) `endpoint` ·
    `catalog` 칸을 거절한다 — 그 칸은 카탈로그가 채우는 계산 값이고, 사용자 입력이 `endpoint` 를 적으면 어댑터가 그 주소로 키를
    싣고 나가는 길이 되기 때문이다(끝점은 `POST /registry/model-catalog/endpoints` 의 검증을 지나야만 생긴다).
    `today` 는 시험이 넣는 날이다(기본은 오늘).
    """
    from backend import availability
    from backend.executor.adapters import adapter_target

    errs: list[str] = []
    if not projected:
        for key in model_catalog.COMPUTED_KEYS:
            if key in entry:
                errs.append(f"'{key}' is filled in from the model catalog and cannot be set on a model")
    mid = (entry.get("id") or "").strip()
    if not mid:
        errs.append("id is empty")
    elif not _SID_RE.fullmatch(mid):
        errs.append(f"id '{mid}': letters, Hangul, digits, - _ . only; 80 chars max")
    elif not projected and mid in model_catalog.synthesized_row_ids():
        # 끝점 행(내장 DeepSeek 행 · 사용자 끝점의 `<하네스>-<끝점>`)은 카탈로그가 만든다 - 같은 id 의 물리 행이 끼면 끝점 선언 없는 행이 그 자리를 차지한다
        errs.append(f"id '{mid}' belongs to a model catalog endpoint row and cannot be used for a model")
    iface = entry.get("interface")
    if iface not in ("cli", "api"):
        errs.append("interface must be 'cli' or 'api'")
    if adapter_target(entry) is None:
        errs.append("no adapter can run this declaration — CLI needs adapter='external' or 'acp', "
                    "API needs api.format='openai_compat' or 'anthropic'")
    if iface == "cli":
        if not (entry.get("command") or "").strip():
            errs.append("command is empty")
        if entry.get("adapter") == "acp":
            # ACP(D135) — 프롬프트는 세션으로 가므로 `{prompt}` 가 없다. 묶음(리스트)은 값이 없을 때 빠지는 선택 인자다
            spec = entry.get("acp")
            args = spec.get("args") if isinstance(spec, dict) else None
            if not isinstance(args, list) or not args:
                errs.append("acp.args array required — the arguments that start the agent's ACP server")
            elif not all(isinstance(a, str) or (isinstance(a, list) and a and all(isinstance(x, str) for x in a))
                         for a in args):
                errs.append("acp.args items must be strings, or arrays of strings for an optional group")
        cli = entry.get("cli")
        if entry.get("adapter") == "external":
            if not isinstance(cli, dict) or not isinstance(cli.get("args"), list) or not cli["args"]:
                errs.append("cli.args array required — it must contain {prompt} "
                            "for the prompt to be passed")
            elif not any("{prompt}" in str(a) for a in cli["args"]) and not cli.get("stdin"):
                errs.append("cli.args has no {prompt} (or set cli.stdin=true to use stdin)")
            from backend import roster

            if roster.is_hermes_command(entry.get("command")) and not roster.hermes_profile_of_model(entry):
                errs.append("hermes command requires an explicit profile (e.g. --profile <name> in cli.args — no silent default)")
    if iface == "api":
        api = entry.get("api") or {}
        base = api.get("base_url")
        if not isinstance(base, str) or not base.startswith(("http://", "https://")):
            errs.append("api.base_url must start with http(s)://")
        elif re.search(r"[\s\x00-\x1f\x7f]", base):
            errs.append("api.base_url must not contain spaces or control characters")
        else:
            from urllib.parse import urlsplit
            from backend import local_models

            try:
                parts = urlsplit(base)
                host = parts.hostname
                _ = parts.port                                          # 숫자가 아닌 포트 · 범위 밖 포트는 여기서 ValueError
            except (ValueError, UnicodeError):
                errs.append("api.base_url is not a valid URL")
            else:
                if not host:
                    errs.append("api.base_url needs a host name")
                elif local_models.parse_url(base) is None:
                    errs.append("api.base_url is not a valid URL")
        from backend.env import is_private_name

        if is_private_name(api.get("api_key_env")):
            # 알림 채널의 웹훅 주소 · 비밀(D182)과 Nabla 자신의 비밀(API 토큰 · DB 주소 …)은 키가 아니다 — 받으면 그 값이 이 끝점의 키로 나간다
            errs.append(f"api.api_key_env cannot name {api['api_key_env']}: it is a Nabla-owned secret")
    # 불변식(tests/test_registry_invariants.py::test_default_model_is_in_submodels):
    # **모든** 엔트리는 "submodel 미지정 시 실제로 도는 모델"을 갖고, 그게 submodels 안에
    # 있어야 한다. 없으면 픽커가 submodels[0] 을 기본처럼 보여 주는데 실행은 다른 데로 간다.
    # 조건부로 걸면 안 된다 — 리포 테스트는 submodels 가 비어 있어도 실패시킨다.
    subs = entry.get("submodels") or []
    default = _default_model_of(entry)
    if not default:
        errs.append("no default model — CLI needs cli_model, API needs api.model")
    elif default not in subs and not (projected and not subs and availability.row_ended(entry, today=today)):
        # 예외는 모델이 모두 은퇴한 출하 행 하나뿐이다: 목록이 비었고 기본 모델의 은퇴일이 지났다. 고르는 자리에는 나오지 않고, 이미 적은 곳에 끝난 날을 말하려고 남는다
        errs.append(f"default model '{default}' is not in submodels")
    for name in (entry.get("submodel_efforts") or {}):
        if name not in subs:
            errs.append(f"submodel_efforts '{name}' is not in submodels")
    for name in (entry.get("retire_after") or {}):
        if name in subs:
            errs.append(f"retiring model '{name}' is still in submodels")
    # 서브모델별 단가(backend/pricing.py)는 목록 안의 이름에만 건다 — 목록에서 빠진 모델의 단가가 남으면 아무도 안 읽는다
    pricing = entry.get("pricing")
    rows = pricing.get("submodels") if isinstance(pricing, dict) else None
    for name in (rows if isinstance(rows, dict) else {}):
        if name not in subs:
            errs.append(f"pricing.submodels '{name}' is not in submodels")
    # 서브모델별 표시(설계 도구가 읽는다): `billing_notes`(과금 경고 문구)·`superseded_by`(더 새 빌드). 이름은 목록 안이어야 하고,
    # 새 빌드는 목록 안의 현행 빌드여야 한다(자기 자신이나 또 다른 대체 대상을 가리키는 사슬은 어느 쪽이 현행인지 흐린다)
    for field in ("billing_notes", "superseded_by"):
        table = entry.get(field)
        if table is None:
            continue
        if not isinstance(table, dict):
            errs.append(f"{field} must be an object (submodel -> text)")
            continue
        for name, value in table.items():
            if name not in subs:
                errs.append(f"{field} '{name}' is not in submodels")
            elif not isinstance(value, str) or not value.strip():
                errs.append(f"{field} '{name}' must be a non-empty string")
    successors = entry.get("superseded_by") if isinstance(entry.get("superseded_by"), dict) else {}
    for name, newer in successors.items():
        if not isinstance(newer, str) or not newer.strip() or name not in subs:
            continue
        if newer not in subs:
            errs.append(f"superseded_by '{name}' points at '{newer}', which is not in submodels")
        elif newer == name or newer in successors:
            errs.append(f"superseded_by '{name}' -> '{newer}': the newer build must be current (no self reference, no chains)")
    # 상속 에이전트의 카탈로그 기본(default_submodel · default_effort) — 규칙 한 벌은 backend/default_model.py
    from backend import default_model

    errs += default_model.entry_problems(entry)
    return errs


def _model_defaults(entry: dict[str, Any]) -> dict[str, Any]:
    """폼이 안 채운 필드를 카탈로그 공통 형태로 메운다(전 엔트리 공통 10필드)."""
    from backend import roster

    out = dict(entry)
    out.setdefault("provider", "external")
    out.setdefault("tier", "mid")
    out.setdefault("strengths", [])
    out.setdefault("supports_session", False)
    out.setdefault("agentic", False)
    out.setdefault("pricing", None)
    out.setdefault("submodels", [])
    out.setdefault("notes", "")
    hermes_prof = roster.hermes_profile_of_model(out)
    if hermes_prof:
        out["name"] = roster.hermes_display_name(hermes_prof, out.get("name"), out.get("id"))
    out[  # 계산 필드는 저장하지 않는다 — list_models 가 매번 다시 얹는다
        "source"] = USER_SOURCE
    # `unavailable_reason` 도 걷는다 — 검토 전 번들 모델의 꺼짐 표지(`merge_models(disabled_reason=)`)는 폼 저장이 푸는 것이고,
    # 표지 없이 사유만 남으면 다음 수동 비활성의 사유로 잘못 읽힌다(V2-S-5).
    for k in ("available", "availability_reason", "unavailable_reason", "model_disabled", "submodel_variants", "fanout_controls", "recommended",
              *model_catalog.COMPUTED_KEYS):
        out.pop(k, None)
    return out


@repository_edit.serialized
def save_model(entry: dict[str, Any], *, disabled_reason: Optional[str] = None) -> dict[str, Any]:
    """사용자 등록 모델 저장(생성·수정). 내장 엔트리는 건드리지 않는다.

    `disabled_reason` — 사람이 보지 않은 선언을 저장하는 자리(로스터 가져오기가 하네스 카탈로그의 실측 argv 로 새 행을 만들 때)는
    꺼진 채 쓴다(`_mark_disabled`, 번들의 `merge_models` 와 같은 표지). 폼 저장은 이 인자 없이 부르므로 저장이 곧 켜기다."""
    errs = validate_model_entry(entry)
    if errs:
        raise ValueError("; ".join(errs))
    mid = entry["id"].strip()
    p = registry_dir() / "models.json"
    models = _read_json(p) if p.exists() else []
    if not isinstance(models, list):
        raise ValueError("registry/models.json format error (not a list)")
    row = _model_defaults({**entry, "id": mid})
    # 캐릭터 슬롯(`sprite_seq`)은 D118 에서 화면과 함께 걷혔다 — 옛 화면이 보내 와도 저장하지 않는다.
    row.pop("sprite_seq", None)
    if disabled_reason:
        _mark_disabled(row, disabled_reason)
    for i, m in enumerate(models):
        if isinstance(m, dict) and m.get("id") == mid:
            if m.get("source") != USER_SOURCE:
                raise ValueError(f"'{mid}' is a built-in model — cannot be edited from the UI")
            models[i] = row
            break
    else:
        models.append(row)
    _write_json_atomic(p, models)
    return row


@repository_edit.serialized
def delete_model(model_id: str) -> dict[str, Any]:
    """사용자 등록 모델 삭제. 내장 엔트리는 거부."""
    p = registry_dir() / "models.json"
    models = _read_json(p) if p.exists() else []
    if not isinstance(models, list):
        raise ValueError("registry/models.json format error (not a list)")
    for i, m in enumerate(models):
        if isinstance(m, dict) and m.get("id") == model_id:
            if m.get("source") != USER_SOURCE:
                raise ValueError(f"'{model_id}' is a built-in model — cannot be deleted")
            models.pop(i)
            _write_json_atomic(p, models)
            return {"deleted": True, "id": model_id}
    raise KeyError(model_id)


# 벤더 사용량 폴링 주기(초) — 설정 키 `usage_poll_interval_s` 와 env `NABLA_USAGE_POLL_INTERVAL` 의 기본 · 허용 범위.
USAGE_POLL_INTERVAL_DEFAULT_S = 60
USAGE_POLL_INTERVAL_MIN_S = 30
USAGE_POLL_INTERVAL_MAX_S = 3600
_POLL_INTERVAL_ERROR = (
    f"usage_poll_interval_s must be an integer from {USAGE_POLL_INTERVAL_MIN_S} to {USAGE_POLL_INTERVAL_MAX_S}"
)

# ── 앱 설정(registry/settings.json) — orchestrator_config 와 같은 defaults+merge 패턴 ──
# 코어 절의 기본값. 설계 어시스턴트의 절은 공급자가 가진다(`design_assistant.SettingsSection`, `_settings_defaults` 가 제자리에 끼운다)
_CORE_SETTINGS_DEFAULTS: dict[str, Any] = {
    # 실행 중 모델 폴리백 — 노드 fallback_models 후보로 자동 전환.
    # proactive_threshold: usage 스냅샷 window% 가 이 값 이상이면 첫 시도부터 폴리백.
    "model_fallback": {"enabled": True, "proactive_threshold": 95},
    # 벤더 사용량 폴링(S19) — 백엔드가 주기마다 실홈 자격증명으로 벤더 사용량 API 를 부를지(Settings › Usage polling). 기본 켬이고
    # env `NABLA_USAGE_POLL` 이 있으면 그것이 이긴다(`usage_poll_override`). 저장 순서가 이 dict 순서라 추적 settings.json 도 이 자리다.
    "usage_poll": True,
    # 벤더 사용량 폴링 주기(초, 정수 30~3600, 기본 60). env `NABLA_USAGE_POLL_INTERVAL` 이 있으면 그것이 이긴다.
    "usage_poll_interval_s": USAGE_POLL_INTERVAL_DEFAULT_S,
    # 끝난 세션의 유예(초, 정수 0부터 600) — 끝난 노드의 터미널 · 주인 잃은 run 의 터미널 · 보는 사람 없이 일이 끝난 에이전트 터미널이 이만큼 지난 뒤
    # 닫힌다(`terminal.api.finished_grace`). 0 은 끄기가 아니라 곧바로 닫기다. 일하는 중이거나 누가 보는 세션을 시간으로 닫는 칸은 없다(D559).
    # 화면 취향이 아닌 실행 설정이다.
    "session_cleanup": {"finished_grace_s": 30},
    # 채팅 기본 선택 — **웹과 CLI 가 공유하는 단일 출처**(D77).
    # mode: model | agent | method. agent 는 mode='agent' 일 때의 로스터 에이전트 id.
    # D108: ∇ 는 없어졌다. 기본은 단일 모델(항상 뜨는 쪽)이고, 로스터 에이전트를 고르면
    # 그 선택이 여기 남는다. 웹은 로스터가 비면 model 로 내려온다.
    # ⚠️ 여기 없는 하위 키는 save_app_settings 가 조용히 버린다(화이트리스트) — 새 항목을
    # 추가할 때 이 dict 를 같이 늘릴 것.
    "chat_defaults": {"mode": "model", "model_id": "claude-code",
                      "submodel": "claude-fable-5-1", "effort": None,
                      "dynamic_workflow": False, "agent": None},
    # (이 자리 - `_SECTIONS_AFTER` 바로 뒤 - 에 설계 어시스턴트 공급자의 절이 선다)
    # 모델 · 벤치마크 데이터 일일 갱신(OR2 · D174 · PRD §3.5) — 백엔드가 하루마다 모델 카탈로그와 공개 벤치마크를 새로 받을지
    # (Settings › Refresh model and benchmark data daily). 기본 켬이고 env `NABLA_SOURCES_REFRESH` 가 있으면 그것이 이긴다.
    "refresh_sources_daily": True,
    # Chat 의 한 차례가 요금제의 한도에 닿으면 다음 구독으로 이어 가는가(D849, `chat_next_plan`). Settings › Spend 의 스위치다.
    "chat_next_plan": True,
}
#: 설계 어시스턴트 공급자의 설정 절(`design_assistant.SettingsSection` - 기본값 · 검사)이 서는 자리 - 이 코어 키 바로 뒤. 저장 순서가 dict 순서라
#: 추적 settings.json 의 자리도 그대로다
_SECTIONS_AFTER = "chat_defaults"
#: 그 절을 가진 공급자가 없어도 읽기 · 저장이 지우지 않는 절(F1) - 설계 어시스턴트 Del 의 고정 실행체 · 켜짐 · 한도. Del 이 없는 판이 저장해도 파일의
#: 값 그대로 남아, 같은 데이터 뿌리를 Del 이 있는 판으로 다시 열면 그 값이 그대로다. 공급자가 없으면 검사하지도 조각으로 고치지도 않는다. 그 밖의 모르는
#: 최상위 키는 버린다
_KEPT_SECTIONS = ("platform_agents", "design_assistant")


def _settings_sections() -> tuple[Any, ...]:
    """지금 공급자의 설정 절 - 이음매는 맨 위가 아니라 여기서 묻는다(Del 공급자가 이 모듈을 import 한다). 공급자가 없으면 빈 튜플이다."""
    return tuple(design_assistant.current().settings_sections())


def _placed(base: dict[str, Any], slot: dict[str, Any]) -> dict[str, Any]:
    """`base` 의 `_SECTIONS_AFTER` 바로 뒤에 `slot` 의 절을 끼운 새 dict(값은 그대로 나눠 쓴다)."""
    out: dict[str, Any] = {}
    for key, value in base.items():
        out[key] = value
        if key == _SECTIONS_AFTER:
            out.update(slot)
    return out


def _settings_defaults(sections: tuple[Any, ...]) -> dict[str, Any]:
    """기본값 - 코어 절에 공급자 절의 기본값을 제자리에 끼운 것. 값은 원본과 나눠 쓰므로 읽기만 한다(고칠 사본은 부르는 쪽이 뜬다)."""
    return _placed(_CORE_SETTINGS_DEFAULTS, {section.key: section.default for section in sections})


def _setting_checks(sections: tuple[Any, ...]) -> dict[str, Any]:
    """절마다의 칸 검사 - 코어 검사와 공급자 절의 검사."""
    return {**_SETTING_CHECKS, **{section.key: section.check for section in sections if section.check is not None}}


def __getattr__(name: str) -> Any:
    """옛 이름 `_SETTINGS_DEFAULTS` - 지금 공급자의 절을 넣은 기본값의 새 사본이다. 공급자가 바뀔 수 있어(시험이 `register` 로 고른다) 상수로 두지 않는다."""
    if name == "_SETTINGS_DEFAULTS":
        return json.loads(json.dumps(_settings_defaults(_settings_sections())))
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ── 화면 취향(config/ui.json) — 추적 registry/settings.json 이 아니다 ──
# 판은 이 기계를 쓰는 사람의 취향이라 git 이 지킬 값이 아니다 — 추적 파일에 두면 판을 고를 때마다 레포가 dirty 다(사용량 계정이
# gitignore 된 config/ 에 사는 것과 같은 까닭, settings_api). GET·PUT /api/settings 는 이 칸을 설정과 한 몸으로 싣는다.
UI_PREFS_DEFAULTS: dict[str, Any] = {
    # 화면 테마(Settings › Appearance) — light · dark · system(OS 설정을 따른다). 화면은 같은 값을 localStorage 에도 비춰 두고
    # 첫 그림 전에 입힌다(frontend/src/lib/theme.js) — 이 파일이 정본이다.
    "theme": "light",
}
THEMES = ("light", "dark", "system")
_UI_PREFS_LOCK = threading.Lock()


def _ui_prefs_path() -> Path:
    return root() / "config" / "ui.json"


def ui_prefs() -> dict[str, Any]:
    """화면 취향. 없거나 깨졌으면 기본값으로 선다 — 판 하나라 고정 실행체처럼 지켜야 할 값이 없다(경고만 남긴다)."""
    out = dict(UI_PREFS_DEFAULTS)
    p = _ui_prefs_path()
    try:
        data = _read_json(p) if p.exists() else {}
    except (OSError, ValueError) as exc:
        _log.warning("config/ui.json cannot be read (%s) — using defaults until it is fixed", exc)
        data = {}
    if not isinstance(data, dict):
        _log.warning("config/ui.json is not a JSON object — using defaults until it is fixed")
        data = {}
    theme = data.get("theme")
    if theme in THEMES:
        out["theme"] = theme
    elif theme is not None:
        _log.warning("config/ui.json theme must be one of %s — using the default until it is fixed", ", ".join(THEMES))
    return out


def _save_ui_prefs(patch: dict[str, Any]) -> dict[str, Any]:
    with _UI_PREFS_LOCK:
        prefs = {**ui_prefs(), **{k: v for k, v in patch.items() if k in UI_PREFS_DEFAULTS}}
        atomic_io.write_json(_ui_prefs_path(), prefs)
    return prefs


# 설정 read-modify-write 직렬화 — 라우트가 스레드풀에서 돌아 두 저장이 겹치면 한쪽이 사라진다(감사 S-18).
# 재진입 가능(RLock)이라 같은 스레드의 복합 트랜잭션(예: 계정 재바인딩)이 검사+저장을 한 잠금으로 묶을 수 있다.
_SETTINGS_LOCK = threading.RLock()


class SettingsUnreadable(ValueError):
    """`registry/settings.json` 이 깨져 있다 — 저장이 기본값으로 덮어쓰지 않게 거절한다."""


def _settings_path() -> Path:
    return registry_dir() / "settings.json"


def _settings_file_doc() -> Optional[dict[str, Any]]:
    """설정 파일 본문. 없으면 None, 깨졌으면 SettingsUnreadable."""
    p = _settings_path()
    if not p.exists():
        return None
    try:
        data = _read_json(p)
    except (OSError, ValueError) as exc:
        raise SettingsUnreadable(f"registry/settings.json cannot be read: {exc}") from exc
    if not isinstance(data, dict):
        raise SettingsUnreadable("registry/settings.json is not a JSON object")
    return data


def _fallback_setting_error(key: str, value: Any) -> Optional[str]:
    """폴백 입력과 옛 저장값이 같은 자료형·범위 계약을 따른다."""
    if key == "enabled" and not isinstance(value, bool):
        return "model_fallback.enabled must be true or false"
    if key == "proactive_threshold" and (type(value) is not int or not 0 <= value <= 100):
        return "model_fallback.proactive_threshold must be an integer from 0 to 100"
    return None


def _cleanup_setting_error(key: str, value: Any) -> Optional[str]:
    """bool 은 정수가 아니다. 알 수 없는 하위 키는 기존 설정의 화이트리스트가 버린다."""
    if key == "finished_grace_s" and (type(value) is not int or not 0 <= value <= 600):
        return "session_cleanup.finished_grace_s must be an integer from 0 to 600"
    return None


#: 코어 절의 칸 검사 - 공급자 절의 검사는 그 절이 가진다(`_setting_checks`)
_SETTING_CHECKS = {"model_fallback": _fallback_setting_error, "session_cleanup": _cleanup_setting_error}


def _valid_poll_interval(value: Any) -> bool:
    """bool 을 제외한 허용 범위 정수(초)인가."""
    return type(value) is int and USAGE_POLL_INTERVAL_MIN_S <= value <= USAGE_POLL_INTERVAL_MAX_S


def _validate_settings_patch(cfg: dict[str, Any], defaults: dict[str, Any], checks: dict[str, Any]) -> None:
    """쓰기 전에 조각 전체를 검증한다 — 한 칸이 잘못돼도 나머지를 저장하지 않는다."""
    for key, value in cfg.items():
        if isinstance(defaults.get(key), dict) and not isinstance(value, dict):
            raise ValueError(f"{key} must be an object")
    if "usage_poll" in cfg and not isinstance(cfg["usage_poll"], bool):
        raise ValueError("usage_poll must be true or false")
    if "usage_poll_interval_s" in cfg and not _valid_poll_interval(cfg["usage_poll_interval_s"]):
        raise ValueError(_POLL_INTERVAL_ERROR)
    if "refresh_sources_daily" in cfg and not isinstance(cfg["refresh_sources_daily"], bool):
        raise ValueError("refresh_sources_daily must be true or false")
    if "chat_next_plan" in cfg and not isinstance(cfg["chat_next_plan"], bool):
        raise ValueError("chat_next_plan must be true or false")
    if "theme" in cfg and cfg["theme"] not in THEMES:
        raise ValueError(f"theme must be one of {', '.join(THEMES)}")
    for section, check in checks.items():
        for key, value in cfg.get(section, {}).items():
            error = check(key, value)
            if error:
                raise ValueError(error)


def _merge_settings(data: Optional[dict[str, Any]], sections: Optional[tuple[Any, ...]] = None) -> dict[str, Any]:
    sections = _settings_sections() if sections is None else sections
    defaults, checks = _settings_defaults(sections), _setting_checks(sections)
    cfg = json.loads(json.dumps(defaults))  # 중첩 dict 오염 방지 딥카피
    for k, v in (data or {}).items():
        if k not in defaults:
            continue
        if isinstance(defaults[k], dict) and not isinstance(v, dict):
            _log.warning("settings.%s must be an object — using defaults until it is fixed", k)
            continue
        if k in checks:
            for key, value in v.items():
                error = checks[k](key, value)
                if error:
                    _log.warning("%s — using the default until it is fixed", error)
                elif k == "model_fallback" or key in defaults[k]:
                    cfg[k][key] = value
        elif isinstance(defaults[k], dict):
            cfg[k].update(v)
        elif isinstance(defaults[k], bool):
            if isinstance(v, bool):
                cfg[k] = v
            else:
                _log.warning("settings.%s must be true or false — using the default until it is fixed", k)
        elif k == "usage_poll_interval_s":
            if _valid_poll_interval(v):
                cfg[k] = v
            else:
                _log.warning("%s — using the default until it is fixed", _POLL_INTERVAL_ERROR)
        else:
            cfg[k] = v
    # 그 절을 가진 공급자가 없으면 파일의 값을 그대로 공급자 절 자리에 싣는다 - 저장이 이 몸을 쓰므로 지워지지 않는다
    kept = {k: data[k] for k in _KEPT_SECTIONS if data and k in data and k not in defaults}
    return _placed(cfg, json.loads(json.dumps(kept))) if kept else cfg


def app_settings() -> dict[str, Any]:
    """읽기는 깨진 파일이어도 기본값으로 선다 — 대신 **경고를 남긴다**(조용한 기본값은 고정 실행체를 사라지게 한다)."""
    try:
        data = _settings_file_doc()
    except SettingsUnreadable as exc:
        _log.warning("%s — using defaults until it is fixed", exc)
        data = None
    return _merge_settings(data)


def save_app_settings(cfg: dict[str, Any]) -> dict[str, Any]:
    """병합 저장 — 설정 칸은 registry/settings.json 에, 화면 취향은 config/ui.json 에 가른다. 돌려주는 몸은 둘을 합친 것이다.

    기존 설정 파일이 깨져 있으면 **덮어쓰지 않고** SettingsUnreadable 이다(감사 S-18) — 읽기가 기본값으로
    폴백한 것을 저장이 그대로 영속하면 고정 실행체·채팅 기본값이 조용히 지워진다. 설정 칸이 하나도 없는 조각(판만 고른 저장)은
    설정 파일을 열지도 쓰지도 않는다."""
    cfg = cfg or {}
    sections = _settings_sections()
    defaults = _settings_defaults(sections)
    _validate_settings_patch(cfg, defaults, _setting_checks(sections))
    if any(k in defaults for k in cfg):
        with _SETTINGS_LOCK:
            merged = _merge_settings(_settings_file_doc(), sections)
            for k, v in cfg.items():
                if k not in defaults:   # 모르는 키 · 공급자 없이 보존만 하는 절(`_KEPT_SECTIONS`)은 조각이 고치지 못한다
                    continue
                if isinstance(defaults[k], dict) and isinstance(v, dict):
                    merged[k] = {**merged[k], **{kk: vv for kk, vv in v.items() if kk in defaults[k]}}
                else:
                    merged[k] = v
            _write_json_atomic(_settings_path(), merged)
    else:
        merged = app_settings()
    ui = {k: v for k, v in cfg.items() if k in UI_PREFS_DEFAULTS}
    return {**merged, **(_save_ui_prefs(ui) if ui else ui_prefs())}


# 사용량 폴링을 강제하는 env(S19) — 셸이 시험판 · 개발 실행에 `0` 을 준다. 설정 키보다 세다. 폴링 주기 · 일일 출처 갱신(OR2)의 env 도 같은 규칙이다.
USAGE_POLL_ENV = "NABLA_USAGE_POLL"
USAGE_POLL_INTERVAL_ENV = "NABLA_USAGE_POLL_INTERVAL"
SOURCES_REFRESH_ENV = "NABLA_SOURCES_REFRESH"


# 끔으로 읽는 env 값(대소문자 무시). `0` 만 받으면 끄려고 `false` 를 적은 사람에게 거꾸로 켜진다.
_POLL_OFF_WORDS = frozenset({"0", "false", "off", "no"})


def _env_switch(name: str) -> Optional[bool]:
    """설정 키보다 센 켬/끔 env 하나 - 없거나 비었으면 None(설정을 따른다), `0` · `false` · `off` · `no`(대소문자 무시)면 False, 그 밖의 값이면
    True(강제 켬). 두 override 가 이 판정 하나를 쓴다 - 한쪽만 고치면 같은 값이 폴링과 출처 갱신에서 거꾸로 읽힌다."""
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    return value.casefold() not in _POLL_OFF_WORDS


def usage_poll_override() -> Optional[bool]:
    """env `NABLA_USAGE_POLL` 이 정한 사용량 폴링(`_env_switch` 의 규칙)."""
    return _env_switch(USAGE_POLL_ENV)


def usage_poll_choice() -> Optional[bool]:
    """설정 파일이 말하는 사용량 폴링 — 키가 없거나 bool 이 아니면 기본(켬).

    파일이 깨졌거나 잠깐 못 읽으면(`SettingsUnreadable` — Windows 공유 위반 포함) None 이다. 부르는 쪽(예열 루프)이 앞 값을 쓴다 —
    `app_settings` 처럼 기본값으로 서면 공유 위반 한 번에 이 기계의 "끔" 이 한 주기 켜지고, 매 주기 경고가 쌓인다."""
    try:
        data = _settings_file_doc()
    except SettingsUnreadable:
        return None
    value = (data or {}).get("usage_poll")
    return value if isinstance(value, bool) else True


def usage_poll_interval_override() -> Optional[int]:
    """env `NABLA_USAGE_POLL_INTERVAL` 이 정한 사용량 폴링 주기(초) — 범위 안의 정수만 인정하고, 비었거나 틀리면 None."""
    raw = os.environ.get(USAGE_POLL_INTERVAL_ENV, "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        _log.warning("%s=%r is invalid — %s; ignoring override", USAGE_POLL_INTERVAL_ENV, raw, _POLL_INTERVAL_ERROR)
        return None
    if not _valid_poll_interval(value):
        _log.warning("%s=%r is out of range — %s; ignoring override", USAGE_POLL_INTERVAL_ENV, raw, _POLL_INTERVAL_ERROR)
        return None
    return value


def usage_poll_interval_choice() -> Optional[int]:
    """설정 파일이 말하는 사용량 폴링 주기(초) — 키가 없거나 유효 정수가 아니면 기본(60).

    파일이 깨졌거나 잠깐 못 읽으면(`SettingsUnreadable`) None 이다 — 예열 루프가 앞 값을 쓴다."""
    try:
        data = _settings_file_doc()
    except SettingsUnreadable:
        return None
    value = (data or {}).get("usage_poll_interval_s")
    return value if _valid_poll_interval(value) else USAGE_POLL_INTERVAL_DEFAULT_S


def usage_poll_interval() -> int:
    """지금 효력이 있는 사용량 폴링 주기(초) — env > 설정 파일 > 기본값(60)."""
    forced = usage_poll_interval_override()
    if forced is not None:
        return forced
    choice = usage_poll_interval_choice()
    return choice if choice is not None else USAGE_POLL_INTERVAL_DEFAULT_S


def sources_refresh_override() -> Optional[bool]:
    """env `NABLA_SOURCES_REFRESH` 가 정한 일일 출처 갱신(`_env_switch` 의 규칙)."""
    return _env_switch(SOURCES_REFRESH_ENV)


def sources_refresh_choice() -> Optional[bool]:
    """설정 파일이 말하는 일일 모델·벤치마크 갱신(`refresh_sources_daily`) — 키가 없거나 bool 이 아니면 기본(켬)."""
    try:
        data = _settings_file_doc()
    except SettingsUnreadable:
        return None
    value = (data or {}).get("refresh_sources_daily")
    return value if isinstance(value, bool) else True


def list_registry(kind: str) -> list[dict[str, str]]:
    """kind in REGISTRY_KINDS(skills·souls·rubrics·prompts). 파일명+본문 목록.

    여기엔 게이트가 없다 — 없는 디렉터리는 그냥 빈 목록이다. 호출부(번들 내보내기)는 REGISTRY_KINDS 만 넘긴다.
    """
    d = registry_dir() / kind
    if not d.exists():
        return []
    out = []
    for p in sorted(d.glob("*.md")):
        out.append({"name": p.name, "content": p.read_text(encoding="utf-8")})
    return out


# 번들이 동봉하는 역할 자산 세 종. D101/D108 이 `adapters/`(모델별 지침 채널) 를 걷어냈다.
REGISTRY_KINDS = ("skills", "souls", "rubrics", "prompts")   # prompts = 역할 md 파일(D111, S8)


def _check_md_name(name: str) -> str:
    """registry md 파일명 검증(경로 탈출·제어문자·이상 문자 차단) — 정규화된 이름 반환."""
    name = normalize_name(name)
    if Path(name).name != name:
        raise ValueError("file names must not contain a path separator")
    if not name.endswith(".md"):
        raise ValueError("file name must end with .md")
    # name_ok 의 fullmatch: `$` 가 개행 앞에서 매칭되는 re.match 함정 회피(개행 포함 이름 차단)
    if not name_ok(name[:-3]):
        raise ValueError(f"{NAME_ERROR}: {name!r}")
    return name


@repository_edit.serialized
def save_registry(kind: str, name: str, content: str, *, create_only: bool = False) -> None:
    if kind not in REGISTRY_KINDS:
        raise ValueError(f"Unknown registry kind: {kind}")
    name = _check_md_name(name)   # NFC 정규화된 이름으로 저장(NFD 원본과 이중 파일 방지)
    write = atomic_io.create_text if create_only else atomic_io.write_text
    write(registry_dir() / kind / name, content)


@repository_edit.serialized
def delete_registry(kind: str, name: str) -> None:
    if kind not in REGISTRY_KINDS:
        raise ValueError(f"Unknown registry kind: {kind}")
    name = _check_md_name(name)
    p = registry_dir() / kind / name
    if not p.is_file():
        raise KeyError(name)
    atomic_io.unlink(p)


def uploads_dir() -> Path:
    d = runs_dir() / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ── 실행(runs) ──────────────────────────────────────────────────────
def _subdirs(path: Path | str) -> list[os.DirEntry]:
    found: list[os.DirEntry] = []
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if entry.is_dir():
                        found.append(entry)
                except OSError:
                    continue
    except OSError:
        pass
    return found


def iter_run_json(runs: Path) -> Iterator[Path]:
    """`runs/<날짜>/run_<id>/run.json` 을 찾는다. 경로 객체를 칸마다 짓는 `Path.glob` 보다 열 배 빠르다(폴링이 훑는 자리다). 이름 비교는 glob 처럼 Windows 에서만 대소문자를 가리지 않는다."""
    for day in _subdirs(runs):
        for row in _subdirs(day.path):
            if os.path.normcase(row.name).startswith("run_"):
                path = os.path.join(row.path, "run.json")
                if os.path.exists(path):
                    yield Path(path)


def iter_run_stats(runs: Path) -> Iterator[tuple[str, os.stat_result]]:
    """`runs/<날짜>/run_<id>/run.json` 의 경로와 그 stat - `iter_run_json` 과 같은 훑기 · 같은 순서인데 파일마다 stat 을 한 번만 한다(D642).
    있는지 보고(`exists`) 나중에 다시 stat 하면 run 하나에 두 번이다 - 목록 · 폴링이 run 수만큼 되풀이하는 자리다. 훑은 뒤 사라진 파일은 빠진다.
    화면 하나를 열면 실행 목록 · 사용량 · 전적 · 보드가 한꺼번에 훑는다 - 함께 온 곳들은 훑기 한 번을 나눈다. 끝난 지 오랜 실행은 파일을 다시 재지 않는다(`_day_run_stats`)."""
    return iter(read_scope.together(("storage.run_stats", str(runs)), lambda: [
        found for day in _subdirs(runs) for found in _day_run_stats(day.path)]))


class _Day(NamedTuple):
    """날짜 폴더 하나에서 지난번에 잰 것(`_day_run_stats`)."""

    stamp: tuple[int, int, int]                     # 폴더의 장치 · 번호 · 수정 시각
    at: int                                         # 잰 때
    found: dict[str, Optional[os.stat_result]]      # run.json → stat, 아직 없으면 None
    loose: tuple[str, ...]                          # 아직 run.json 이 없거나 끝난 지 얼마 안 된 것 - 매번 다시 잰다


_days: dict[str, _Day] = {}
_DAYS_MAX = 4096
_DAY_RECHECK_NS = 30 * 1_000_000_000
_DAY_SETTLED_NS = 3 * 1_000_000_000                 # 폴더의 시각은 시계 눈금 하나 안에 두 번 바뀌면 그대로다
_RUN_SETTLED_NS = 600 * 1_000_000_000
_RUN_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _day_run_stats(day: str) -> list[tuple[str, os.stat_result]]:
    """날짜 폴더 하나의 몫(`iter_run_stats`). 화면들이 몇 초마다 되풀이하는 훑기라, 지난 날짜의 폴더가 그대로면 그 안의 끝난 실행은 지난번의 stat 을 쓴다(D827). 끝난 run.json 을
    고쳐 쓰는 것은 평점 · 작업 폴더 기록뿐이고 그때 폴더의 시각도 바꾼다(`run_rewritten` - CLI 가 고쳐도 서버가 바로 본다). Nabla 가 아닌 손이 파일만 고친 것은 30초 안에 본다."""
    now = time.time_ns()
    try:
        folder = os.stat(day)
    except OSError:
        return []
    stamp, known = (folder.st_dev, folder.st_ino, folder.st_mtime_ns), _days.get(day)
    if (known is None or known.stamp != stamp or folder.st_mtime_ns > known.at - _DAY_SETTLED_NS
            or not 0 <= now - known.at < _DAY_RECHECK_NS or not _is_past(day)):
        paths = [os.path.join(row.path, "run.json") for row in _subdirs(day) if os.path.normcase(row.name).startswith("run_")]
        found = {path: _stat_of(path) for path in paths}
        if len(_days) >= _DAYS_MAX:
            _days.clear()
        _days[day] = _Day(stamp, now, found, tuple(path for path, st in found.items() if st is None or st.st_mtime_ns > now - _RUN_SETTLED_NS))
    elif known.loose:
        found = {**known.found, **{path: _stat_of(path) for path in known.loose}}
    else:
        found = known.found
    return [(path, st) for path, st in found.items() if st is not None]


def _stat_of(path: str) -> Optional[os.stat_result]:
    try:
        return os.stat(path)
    except OSError:
        return None


def _is_past(day: str) -> bool:
    """이제 새 실행이 생기지 않을 날짜의 폴더인가. 새 실행은 오늘 폴더에 생기므로, 폴더의 시각을 저절로 고치지 않는 파일 시스템(FAT)에서도 바로 보이게 오늘부터 이틀 전까지와
    날짜가 아닌 폴더는 늘 다시 잰다."""
    name = os.path.basename(day)
    return _RUN_DAY.fullmatch(name) is not None and name < time.strftime("%Y-%m-%d", time.localtime(time.time() - 2 * 86_400))


def run_rewritten(run_json: str | Path) -> None:
    """run.json 을 고쳐 썼거나 지웠다 - 이 프로세스의 요약을 버리고, 날짜 폴더의 시각을 바꿔 어느 프로세스든 그 날짜를 다시 재게 한다."""
    key = str(run_json)
    _runs_cache.pop(key, None)
    _stats_cache.pop(key, None)
    day = os.path.dirname(os.path.dirname(key))
    _days.pop(day, None)
    try:
        os.utime(day)
    except OSError:                                 # 시각을 못 바꾸는 폴더 - 다른 프로세스는 30초 안에 본다
        pass


def _iter_run_files():
    yield from iter_run_json(runs_dir())


@functools.lru_cache(maxsize=16_384)
def _run_id_of(run_json: str | Path) -> str:
    """runs/<날짜>/run_<id>/run.json → <id>. 디렉토리명이 run 의 유일한 신원이다
    (_find_run_file 이 이미 같은 규칙을 쓴다) — 파일을 열지 않고 집계에서 뺄 수 있다."""
    name = os.path.basename(os.path.dirname(run_json))
    return name[4:] if name.startswith("run_") else ""


# 요약행 mtime 캐시 — run.json 은 종료 후 (rating 갱신 외) 불변이라 안전.
# 기록이 수백 건으로 늘면 매 목록 조회가 전 파일 파싱이 되는 것을 막는다(감사 R13).
_runs_cache: dict[str, tuple[float, dict[str, Any]]] = {}
# run id → run.json 경로 캐시(파일 모드) — 단건 조회가 매번 디렉터리 전체를 글롭하지 않게(D114).
# 파일이 실재할 때만 답하므로 지워진 run 을 가리키는 항목은 조회 시점에 걸러진다.
_run_path_cache: dict[str, Path] = {}
# 구조별 전적 캐시(파일 모드) — (mtime, (structure_id, rating, calls, seconds, group)). _runs_cache 와 같은 규칙.
_stats_cache: dict[str, tuple[float, tuple[Any, Any, Any, Any, Any, bool]]] = {}


def _workspace_path_of(r: dict[str, Any]) -> Optional[str]:
    """run.json 의 workspace 메타는 시대별로 dict(`{path, …}`) 이거나 없다 — 전부 .get 폴백(불변식 5)."""
    ws = r.get("workspace")
    if isinstance(ws, dict):
        p = ws.get("path")
        return str(p) if p else None
    return str(ws) if isinstance(ws, str) and ws else None


_QUESTION_MARKER = "[현재 질문]"
_SNIPPET_LENGTH = 80


def query_snippet(q: str) -> str:
    """목록용 질문 — 첫 구분자 뒤의 개행만 걷고 80자. 인덱스 조회는 같은 규칙을 SQL 로 적용한다."""
    if _QUESTION_MARKER in q:
        q = q.split(_QUESTION_MARKER, 1)[1].lstrip("\n")
    return q[:_SNIPPET_LENGTH]


def _obj(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def unresolved_count(v: Any) -> Optional[int]:
    """`outcome.unresolved` 의 개수 — 키가 없거나 배열이 아니면 None(빈 배열의 0 과 다르다)."""
    return len(v) if isinstance(v, list) else None


def recovered_flag(v: Any) -> bool:
    """`recovered` — 기동 복구가 쓴 종결 기록인가(2차 감사 V2-S-3: 죽은 서버가 남긴 run 을 stopped 로 닫는다). 목록의 "Recovered"
    표지. 복구 기록은 `{at, reason, owner, …}` 객체를 싣고, 옛 run·정상 종결에는 키가 없다(False)."""
    return isinstance(v, dict) and bool(v)


def unknown_calls(v: Any) -> Optional[int]:
    """`totals.tokens_unknown_calls` — 토큰을 못 받은 호출 수(분야 09). 옛 run·이상한 값은 None.

    완전성은 이 수 하나로 싣는다(0 이면 완전). 불리언 `tokens_complete` 를 싣지 않는 이유: SQLite 의 JSON 경로가
    참을 1 로 돌려줘 파일 모드와 글자가 갈린다.
    """
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


_PUBLIC_USAGE_LIMIT_MESSAGE = "Usage limit reached. Try again later."


def _sanitize_public_usage_limit(ul: Any) -> Optional[dict[str, Any]]:
    if not isinstance(ul, dict):
        return None
    out = dict(ul)
    out["message"] = _PUBLIC_USAGE_LIMIT_MESSAGE
    return out


def _run_summary_query(dialect: str):
    """목록의 열 순서는 파일 모드와 같다. 긴 질문과 미해결 목록은 DB 에서만 읽는다."""
    import sqlalchemy as sa

    r = _db.runs.c
    if dialect == "sqlite":
        pos = sa.func.instr(r.query, _QUESTION_MARKER)
        path = "$.outcome.unresolved"
        is_array = sa.func.json_type(r.doc, path) == "array"
        length = sa.func.json_array_length(r.doc, path)
    else:
        pos = sa.func.strpos(r.query, _QUESTION_MARKER)
        unresolved = r.doc["outcome"]["unresolved"]
        is_array = sa.func.jsonb_typeof(unresolved) == "array"
        length = sa.func.jsonb_array_length(unresolved)
    current = sa.func.ltrim(sa.func.substr(r.query, pos + len(_QUESTION_MARKER)), "\n")
    question = sa.case((pos > 0, current), else_=sa.func.coalesce(r.query, ""))
    # Postgres 는 배열이 아닌 값에 길이 함수를 부르면 실패하므로 CASE 안에서만 센다.
    return sa.select(
        r.run_id, r.ts.label("timestamp"), r.mode, r.structure_name, r.structure_id, r.status,
        sa.func.substr(question, 1, _SNIPPET_LENGTH).label("query"),
        r.calls, r.seconds, r.tokens_total.label("tokens"), r.cost_usd, r.rating, r.workspace,
        sa.case((is_array, length)).label("unresolved"),
        r.doc["totals"]["tokens_unknown_calls"].label("tokens_unknown_calls"),
        r.doc["totals"]["cost_unknown_calls"].label("cost_unknown_calls"),
        r.doc["recovered"].label("recovered"), r.doc["status_detail"].label("status_detail"),
        r.doc["usage_limit"].label("usage_limit"),
    ).order_by(r.ts.desc(), r.run_id)


def _indexed_runs(limit: Optional[int] = None, offset: int = 0,
                  structure_id: Optional[str] = None) -> tuple[int, list[dict[str, Any]]]:
    """전체 목록과 페이지가 같은 사영과 작업 공간 검사를 거친다. 전체 조회는 별도 COUNT 가 필요 없다."""
    import sqlalchemy as sa

    with _db.begin() as conn:
        query = _run_summary_query(conn.dialect.name)
        if limit is not None:
            count = sa.select(sa.func.count()).select_from(_db.runs)
            if structure_id is not None:
                condition = _db.runs.c.structure_id == structure_id
                query, count = query.where(condition), count.where(condition)
            total = conn.scalar(count)
            query = query.limit(limit).offset(offset)
        rows = []
        for item in conn.execute(query.execution_options(yield_per=256)).mappings():
            row = dict(item)
            row["tokens_unknown_calls"] = unknown_calls(row["tokens_unknown_calls"])
            row["cost_unknown_calls"] = unknown_calls(row["cost_unknown_calls"])
            row["recovered"] = recovered_flag(row["recovered"])
            if not isinstance(row["status_detail"], str):
                row["status_detail"] = None
            row["usage_limit"] = _sanitize_public_usage_limit(row["usage_limit"])
            rows.append(row)
        return (len(rows) if limit is None else total), rows


def _summarize_run(r: dict[str, Any]) -> dict[str, Any]:
    """목록 한 줄. 시대별로 키 모양이 다르므로(불변식 5) dict 가 아닌 값은 빈 것으로 읽는다 — 파일 하나가 목록 전체를
    죽이지 않게(감사 S-12). 최상위가 객체가 아니면 ValueError(호출부가 그 파일만 건너뛴다)."""
    if not isinstance(r, dict):
        raise ValueError("run.json is not a JSON object")
    from backend.usage_limit import USAGE_LIMITED_STATUS, run_usage_limit

    meta = _obj(_obj(r.get("structure")).get("meta"))
    totals = _obj(r.get("totals"))
    q = r.get("query")
    ul = _sanitize_public_usage_limit(run_usage_limit(r))
    return {
        "run_id": r.get("run_id"),
        "timestamp": r.get("timestamp"),
        "mode": r.get("mode"),
        "structure_name": meta.get("name"),
        "structure_id": meta.get("id"),
        "status": r.get("status"),
        "query": query_snippet(q if isinstance(q, str) else ""),
        "calls": totals.get("calls"),
        "seconds": totals.get("seconds"),
        "tokens": _obj(totals.get("tokens")).get("total"),
        "cost_usd": totals.get("cost_usd"),
        "rating": r.get("rating"),
        # 작업 폴더(D16)의 경로 — 폴더 피커의 '최근' 목록이 읽는다(옛 run 은 없어 None)
        "workspace": _workspace_path_of(r),
        # 추가 필드(V2-F-2·V2-F-5, 옛 run 은 None) — 검증 미통과 개수와 토큰을 못 받은 호출 수
        "unresolved": unresolved_count(_obj(r.get("outcome")).get("unresolved")),
        "tokens_unknown_calls": unknown_calls(totals.get("tokens_unknown_calls")),
        "cost_unknown_calls": unknown_calls(totals.get("cost_unknown_calls")),      # 종량 호출 가운데 비용을 모르는 수(옛 run 은 None)
        # 추가 필드(V2-S-3 의 화면 몫) — 기동 복구가 닫은 run 인가
        "recovered": recovered_flag(r.get("recovered")),
        "status_detail": USAGE_LIMITED_STATUS if ul else None,
        "usage_limit": ul,
    }


def list_runs() -> list[dict[str, Any]]:
    """실행 목록(최신순). DB 가 설정돼 있고 닿으면 인덱스 표에서, 아니면 `runs/` 스캔(D114)."""
    if _db.available():
        try:
            return _indexed_runs()[1]
        except Exception as exc:  # noqa: BLE001 — DB 가 죽으면 파일로 내려간다(모듈 db 의 규칙 1)
            _db._mark_down(exc)
    return list(read_scope.together(("storage.list_runs", str(runs_dir())), _read_runs))


def _read_runs() -> list[dict[str, Any]]:
    out = []
    seen: set[str] = set()
    for key, st in iter_run_stats(runs_dir()):
        seen.add(key)
        row = _run_row(key, st)
        if row is not None:
            out.append(row)
    for key in list(_runs_cache):
        if key not in seen:
            _runs_cache.pop(key, None)  # pop: 동시 목록 조회의 KeyError 경합 차단(적대리뷰)
    return sorted(out, key=_run_time, reverse=True)


def _run_time(row: dict[str, Any]) -> str:
    return row.get("timestamp") or ""


def _run_row(key: str, st: os.stat_result) -> Optional[dict[str, Any]]:
    """run 하나의 요약 - 파일이 그대로면 기억한 것이다. 읽히지 않는 파일은 None.

    파일마다 stat 한 번, 바뀌지 않은 run 에는 경로 객체도 짓지 않는다(`iter_run_stats`) - 에이전트 상태 · 실행 목록이 run 수만큼 되풀이하는 훑기다.
    열쇠는 예전의 `str(Path)` 와 같은 글자다(`runs_dir()` 이 Path 라 이어 붙인 경로가 이미 그 꼴이다) - 다른 자리의 무효화(`_runs_cache.pop(str(f))`)가 그대로 맞는다"""
    run_id = _run_id_of(key)
    known = _run_path_cache.get(run_id)
    if known is None or str(known) != key:
        _run_path_cache[run_id] = Path(key)
    mtime = st.st_mtime
    hit = _runs_cache.get(key)
    if hit and hit[0] == mtime:
        return hit[1]
    with run_notes.turn:
        hit = _runs_cache.get(key)
        if hit and hit[0] == mtime:
            return hit[1]
        try:
            return _take_row(key, st, run_notes.parse(key, st, mine=_take_row))
        except (OSError, ValueError, TypeError, AttributeError):   # UnicodeDecodeError 도 ValueError 다
            return None


@run_notes.also
def _take_row(key: str, st: os.stat_result, doc: dict[str, Any]) -> dict[str, Any]:
    """뽑은 것을 돌려준다 - 기억에서 다시 꺼내면 그 사이 다른 목록이 지웠을 수 있다(사용량 · 전적도 같다)."""
    row = _summarize_run(doc)
    _runs_cache[key] = (st.st_mtime, row)
    return row


def _run_stat(key: str, st: os.stat_result) -> Optional[tuple[Any, Any, Any, Any, Any, bool]]:
    """run 하나의 (구조 id, 별점, 호출, 초, 구조의 묶음, 모형으로 돌았는가). 읽히지 않거나 객체가 아니면 None."""
    hit = _stats_cache.get(key)
    if hit and hit[0] == st.st_mtime:
        return hit[1]
    with run_notes.turn:
        hit = _stats_cache.get(key)
        if hit and hit[0] == st.st_mtime:
            return hit[1]
        try:
            doc = run_notes.parse(key, st, mine=_take_stat)
        except (OSError, ValueError):          # UnicodeDecodeError 포함 — 한 파일이 카탈로그를 죽이지 않게(S-12)
            return None
        if not isinstance(doc, dict):
            return None
        return _take_stat(key, st, doc)


@run_notes.also
def _take_stat(key: str, st: os.stat_result, doc: dict[str, Any]) -> tuple[Any, Any, Any, Any, Any, bool]:
    meta = _obj(_obj(doc.get("structure")).get("meta"))
    totals = _obj(doc.get("totals"))
    stat = (meta.get("id"), doc.get("rating"), totals.get("calls"), totals.get("seconds"), meta.get("group"), bool(doc.get("mock_run")))
    _stats_cache[key] = (st.st_mtime, stat)
    return stat


RECENT_RUNS = 400                                   # 에이전트 상태가 거슬러 보는 실행의 수(`agent_readiness.last_chat_run`)


def recent_runs() -> list[dict[str, Any]]:
    """`list_runs()[:RECENT_RUNS]` - 다 훑지 않고 새 날짜의 폴더부터 읽는다. 요청 범위(`read_scope`) 안에서는 한 번만 읽는다. 받은 목록은 읽기만 한다.

    에이전트 상태 한 편이 최근 실행을 두 번 본다(사용량 한도 `roster_api._agent_usage_limit` · 준비 점 `agent_readiness.last_chat_run`). 예전에는 그때마다 run 폴더를
    다 훑어, run 2,000건에 에이전트 35명이면 Agent Hub 를 여는 CPU 14.9초 가운데 8.3초가 그것이었다(2026-12-24 실측)."""
    return read_scope.once("storage.recent_runs", _read_recent_runs)


def _read_recent_runs() -> list[dict[str, Any]]:
    if _db.available():
        try:
            return _indexed_runs(RECENT_RUNS)[1]
        except Exception as exc:  # noqa: BLE001 — DB 가 죽으면 파일로 내려간다(모듈 db 의 규칙 1)
            _db._mark_down(exc)
    return read_scope.together(("storage.recent_runs", str(runs_dir())), _recent_run_files)


def _recent_run_files() -> list[dict[str, Any]]:
    """폴더는 시작한 날이고 줄의 시각은 끝난 때라, 다 모인 뒤에도 이틀치를 더 본다 - 밤을 넘겨 끝난 실행이 빠지지 않는다."""
    days = sorted(_subdirs(runs_dir()), key=lambda day: (_RUN_DAY.fullmatch(day.name) is None, day.name), reverse=True)
    rows: list[dict[str, Any]] = []
    spare = 2
    for day in days:                                 # 날짜가 아닌 이름의 폴더가 먼저 선다(보통은 run 이 없다)
        if len(rows) >= RECENT_RUNS:
            if spare == 0:
                break
            spare -= 1
        rows.extend(row for key, st in _day_run_stats(day.path) if (row := _run_row(key, st)) is not None)
    return sorted(rows, key=_run_time, reverse=True)[:RECENT_RUNS]


def list_runs_page(limit: int, offset: int,
                   structure_id: Optional[str] = None) -> tuple[int, list[dict[str, Any]]]:
    """`GET /api/runs` 의 한 페이지 + 총 건수 — DB 모드는 SQL LIMIT/OFFSET, 파일 모드는 목록을 자른다."""
    if _db.available():
        try:
            return _indexed_runs(limit, offset, structure_id)
        except Exception as exc:  # noqa: BLE001
            _db._mark_down(exc)
    rows = list_runs()
    if structure_id is not None:
        rows = [row for row in rows if row.get("structure_id") == structure_id]
    return len(rows), rows[offset: offset + limit]


def runs_summary() -> dict[str, Any]:
    """누적 비용·토큰·호출 + 오늘·구조별 breakdown(스펜드 트래킹, 감사 R6)."""
    from datetime import date

    today = date.today().isoformat()
    if _db.available():
        try:
            return _db.runs_summary(today)
        except Exception as exc:  # noqa: BLE001
            _db._mark_down(exc)
    rows = list_runs()
    total = {"runs": len(rows), "calls": 0, "tokens": 0, "cost_usd": 0.0}
    today_agg = {"runs": 0, "calls": 0, "tokens": 0, "cost_usd": 0.0}
    by_struct: dict[str, dict[str, Any]] = {}
    for r in rows:
        c, tk, cu = r.get("calls") or 0, r.get("tokens") or 0, r.get("cost_usd") or 0.0
        total["calls"] += c
        total["tokens"] += tk
        total["cost_usd"] += cu
        if str(r.get("timestamp") or "").startswith(today):
            today_agg["runs"] += 1
            today_agg["calls"] += c
            today_agg["tokens"] += tk
            today_agg["cost_usd"] += cu
        b = by_struct.setdefault(r.get("structure_id") or "?",
                                 {"runs": 0, "calls": 0, "tokens": 0, "cost_usd": 0.0})
        b["runs"] += 1
        b["calls"] += c
        b["tokens"] += tk
        b["cost_usd"] += cu
    total["cost_usd"] = round(total["cost_usd"], 4)
    today_agg["cost_usd"] = round(today_agg["cost_usd"], 4)
    for b in by_struct.values():
        b["cost_usd"] = round(b["cost_usd"], 4)
    return {"total": total, "today": today_agg, "by_structure": by_struct}


def usage_records(run: dict[str, Any]) -> list[dict[str, Any]]:
    """새 호출 원장이 있으면 우선하고, 과거 실행은 노드 원장을 그대로 읽는다."""
    calls = run.get("call_executions")
    return calls if isinstance(calls, list) else run.get("node_executions") or []


def delete_run(run_id: str) -> dict[str, Any]:
    """run_<id> 디렉토리 삭제(기록 무한 증식 대응, 감사 R13)."""
    f = _find_run_file(run_id)
    if f is None:
        raise KeyError(run_id)
    # 먼저 옮기고 지운다 — Windows 는 안의 파일(run.json·events.ndjson)을 누가 열고 있으면 rmtree 가 **반쯤** 지우고 멈춘다
    # (run.json 만 남거나 run.json 만 사라져 목록에서 유령이 된다). 폴더 이름 바꾸기는 그때 아예 실패하므로(WinError 5)
    # 옮기기가 성공하면 목록에서 한 번에 사라지고, 끝내 실패하면 아무것도 안 지운 채 FileBusy(409)다. `.deleting-` 은
    # `run_*` 글롭 밖이라 지우다 남은 조각이 run 으로 읽히지 않는다.
    trash = f.parent.with_name(f".deleting-{f.parent.name}-{uuid.uuid4().hex[:6]}")
    try:
        atomic_io.rename(f.parent, trash)
    except FileNotFoundError:  # 동시 이중 삭제 → 500 이 아니라 404 로
        raise KeyError(run_id)
    try:
        atomic_io.rmtree(trash)
    except OSError as e:
        _log.warning("run %s: moved aside but not fully removed (%s) — %s is left to delete", run_id, e, trash)
    run_rewritten(f)
    _run_path_cache.pop(run_id, None)
    _db.delete_run_row(run_id)
    return {"deleted": True, "run_id": run_id}


# run id 꼴 — 러너·CLI 가 만드는 id 는 uuid4 hex 12자다. 이 규칙은 **글롭 패턴에 넣어도 되는가**를 가른다:
# `*`·`?`·`[` 나 경로 구분자가 든 id 로 `*/run_<id>` 를 글롭하면 다른 run 의 폴더를 집는다(감사 S-17).
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def valid_run_id(run_id: Any) -> bool:
    return isinstance(run_id, str) and bool(_RUN_ID_RE.fullmatch(run_id))


def _find_run_file(run_id: str) -> Optional[Path]:
    """run.json 경로 — DB 인덱스 → 프로세스 캐시 → 디렉터리 글롭 순. 셋 다 파일이 실재할 때만 답한다(D114)."""
    if not run_id:
        return None
    if _db.available():
        try:
            d = _db.run_location(run_id)
            if d is not None and (d / "run.json").is_file():
                return d / "run.json"
        except Exception as exc:  # noqa: BLE001
            _db._mark_down(exc)
    hit = _run_path_cache.get(run_id)
    # 캐시는 지금의 runs 뿌리 안일 때만 믿는다 — 뿌리가 바뀐 뒤(테스트의 tmp 뿌리, NABLA_ROOT)의 옛 경로로 읽거나 **지우면**
    # 다른 뿌리의 같은 id 폴더를 건드린다(전체 스위트에서 앞 테스트의 run_abc123def456 을 지운 것을 실측).
    if hit is not None and hit.is_file() and hit.is_relative_to(runs_dir()):
        return hit
    for f in _iter_run_files():
        if f.parent.name == f"run_{run_id}":
            _run_path_cache[run_id] = f
            return f
    _run_path_cache.pop(run_id, None)
    return None


def _read_run_doc(f: Path) -> Optional[dict[str, Any]]:
    """run.json 한 편 — 못 읽거나(UTF-8 아님·잘림) 객체가 아니면 None(2차 감사 V2-S-7). 목록은 그런 파일을 건너뛰고
    (S-12), 단건 읽기는 "없는 run" 으로 답한다 — 예전엔 cp949 파일이 500, 배열 파일은 배열을 그대로 냈다."""
    try:
        doc = run_record.read(f)
    except (OSError, ValueError):                 # JSONDecodeError·UnicodeDecodeError 는 ValueError 다
        return None
    return doc if isinstance(doc, dict) else None


def get_run(run_id: str) -> Optional[dict[str, Any]]:
    f = _find_run_file(run_id)
    doc = _read_run_doc(f) if f else None
    if isinstance(doc, dict):
        from backend.usage_limit import USAGE_LIMITED_STATUS, classify_usage_limit, recorded_time, run_usage_limit

        recorded_at = recorded_time(doc.get("timestamp"))
        if "usage_limit" in doc:
            sanitized_ul = _sanitize_public_usage_limit(doc.get("usage_limit"))
            if sanitized_ul is not None:
                doc["usage_limit"] = sanitized_ul
        else:
            ul = _sanitize_public_usage_limit(run_usage_limit(doc, now=recorded_at))
            if ul is not None:
                doc["status_detail"] = USAGE_LIMITED_STATUS
                doc["usage_limit"] = ul
        for ex in doc.get("node_executions") or []:
            if not isinstance(ex, dict):
                continue
            if "usage_limit" in ex:
                sanitized_ex_ul = _sanitize_public_usage_limit(ex.get("usage_limit"))
                if sanitized_ex_ul is not None:
                    ex["usage_limit"] = sanitized_ex_ul
            elif ex.get("status") not in ("ok", "completed"):
                ex_ul = _sanitize_public_usage_limit(classify_usage_limit(ex, now=recorded_at))
                if ex_ul is not None:
                    ex["status_detail"] = USAGE_LIMITED_STATUS
                    ex["usage_limit"] = ex_ul
    return doc


# run 의 종결 status 어휘 — `main._run_is_done` 과 `node_chat.run_is_terminal` 이 같은 집합을 본다(S11). 노드 status(`timeout`·`error` …)와 다른 축이다(불변식 6).
# `verification_failed`(D410)가 빠지면 `tasks.derive` 가 끝난 run 을 "아직 도는 중"으로 읽는다 — 모르는 status 는 running 으로 떨어진다.
DONE_RUN_STATUSES = frozenset({"completed", "failed", "stopped", "aborted_budget", "verification_failed"})


def run_dir(run_id: str) -> Optional[Path]:
    """run 폴더(`runs/<date>/run_<id>`) — run.json 이 `run_dir` 를 안 적은 옛 run 의 폴백(S11 노드 대화). 없으면 None."""
    f = _find_run_file(run_id)
    return f.parent if f else None


def _write_run_json(f: Path, r: dict[str, Any]) -> None:
    """run.json 원자적 쓰기 — 완료 후 갱신은 UI·API 가 **동시에 읽는 중**에 일어난다."""
    atomic_io.write_text(f, run_record.dumps(r) + "\n")


# run.json 사후 갱신(update_run·set_rating)의 read-modify-write 직렬화 — 완료 훅의 workspace 기록과 사용자의 평점이
# 겹치면 한쪽이 사라진다(감사 S-18). 같은 프로세스 안의 경합만 닫는다(서버는 한 프로세스다).
_RUN_JSON_LOCK = threading.Lock()


def _patch_run(run_id: str, apply) -> dict[str, Any]:
    with _RUN_JSON_LOCK:
        f = _find_run_file(run_id)
        r = _read_run_doc(f) if f is not None else None
        if r is None:
            raise KeyError(run_id)             # 없거나 깨진 run.json — 고쳐 쓰지 않는다(불변식 5), 호출부는 404
        apply(r)
        _write_run_json(f, r)
        run_rewritten(f)
    _db.index_run(run_id, force=True)  # best-effort — 실패해도 파일이 정본이라 sync 가 메꾼다(D114)
    return r


def update_run(run_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    """run.json 에 필드 병합(실행 후 워크스페이스 diff·기억 액션 기록 등)."""
    return _patch_run(run_id, lambda r: r.update(fields))


def set_rating(run_id: str, rating: Optional[int], comment: Optional[str]) -> dict[str, Any]:
    return _patch_run(run_id, lambda r: r.update(rating=rating, rating_comment=comment))


# ── 전적 집계 ───────────────────────────────────────────────────────
def _empty_stats() -> dict[str, Any]:
    return {"runs": 0, "avg_rating": None, "avg_calls": None, "avg_seconds": None}


def _aggregate_stats_by_structure() -> dict[str, dict[str, Any]]:
    """구조별 전적. 모형으로 돈 실행(`mock_run`)은 세지 않는다 - 진짜 모델이 일한 횟수 · 별점 · 시간이 아니다(Usage 장부와 같은 규칙).

    DB 모드는 GROUP BY 한 번이다. 파일 모드는 `_runs_cache` 와 같은 mtime 캐시를 쓴다 — 이 함수는
    `list_structures` 가 부르는 뜨거운 경로인데 캐시 없이 매번 run.json 전량을 파싱하고 있었다
    (547건에 92ms, 2026-09-11 실측 — 기록 수에 비례한다).
    """
    if _db.available():
        try:
            return _db.stats_by_structure()
        except Exception as exc:  # noqa: BLE001
            _db._mark_down(exc)
    acc: dict[str, dict[str, list]] = {}
    seen: set[str] = set()
    for key, st in iter_run_stats(runs_dir()):
        seen.add(key)
        rec = _run_stat(key, st)
        if rec is None:
            continue
        sid, rating, calls, seconds, _group, mock = rec
        if not sid or mock:
            continue
        a = acc.setdefault(sid, {"ratings": [], "calls": [], "seconds": []})
        if rating is not None:
            a["ratings"].append(rating)
        if calls is not None:
            a["calls"].append(calls)
        if seconds is not None:
            a["seconds"].append(seconds)
        a.setdefault("_n", [0])
        a["_n"][0] += 1
    for key in list(_stats_cache):
        if key not in seen:
            _stats_cache.pop(key, None)

    def _avg(xs):
        return round(sum(xs) / len(xs), 2) if xs else None

    out = {}
    for sid, a in acc.items():
        out[sid] = {
            "runs": a.get("_n", [0])[0],
            "avg_rating": _avg(a["ratings"]),
            "avg_calls": _avg(a["calls"]),
            "avg_seconds": _avg(a["seconds"]),
        }
    return out
