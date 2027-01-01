"""구조 아키텍처의 zip 번들 export/import — `<id>.nabla.zip`.

구조 JSON 은 로컬 registry(skill/soul/rubric md·models.json)를 참조하는 비자립형이라,
원본 JSON 만 다른 인스턴스로 옮기면 참조 검증(validator §7)이 깨진다. 번들은 구조가
실제 참조하는 자산과 필요 모델 정의를 함께 담아 다른 Nabla 에서 무손실 복원한다.
포맷 규격 문서: docs/PORTABLE_FORMAT.md (외부 플랫폼 재구현 계약).

레이아웃:
  manifest.json          envelope(kind/format_version/nabla_version/exported_at/source_id/includes)
  structure.json         순수 구조(meta/graph/policy) — 풀면 그대로 `nabla run structure.json` 가능
  models_required.json   참조 모델의 raw 정의(models.json 항목 그대로 — env 키 이름만, 비밀 없음)
  registry/<kind>/<name> 참조된 skill/soul/rubric md 만(전체 덤프 금지)
  (brain/… 두뇌 동봉은 D108 에서 걷어냈다 — 기억 계층이 이 레포 밖으로 나갔다.
   옛 번들의 brain/ 멤버는 '알 수 없는 멤버' 로 경고 후 무시된다.)

import 안전 규칙: extractall 금지 — 멤버별 arcname 화이트리스트(zip-slip 차단),
멤버 수·해제 크기 상한(zip bomb 차단), 자산은 write-if-absent(로컬 레지스트리 비파괴),
모델은 append-if-absent, 구조는 save_structure 경유 재검증.

신뢰 규칙(2차 감사 V2-S-5): 번들이 이 기계에 들이는 **실행 선언**은 확인(`confirm=True`) 없이 켜지지 않는다 —
새 모델 선언은 꺼진 채(`available: false`, 목록 조회만으로 도는 `auth_probe`·`models_command` 제거), 노드의 권한 상향
다이얼(`ESCALATION_DIALS`)은 빠진 채 들어온다. dry_run 이 무엇이 그렇게 되는지 `risks` 로 먼저 보여 준다.
번들의 글에서 사람에게는 안 보이고 AI 만 읽는 글자는 걷고 들인다(D866).
"""
from __future__ import annotations

import io
import json
import uuid
import zipfile
import zlib
from datetime import datetime, timezone
from typing import Any, Optional

from backend import repository_edit, repository_portable, roster, storage, text_clean


class ExportBlocked(ValueError):
    """참조를 조용히 빼서 다른 팀으로 내보내지 않기 위한 공유 거절."""

# 리더 상한(이 Nabla 가 읽을 수 있는 최고 버전). 라이터는 조건부:
# 중첩 조직(nested) 미포함 = 1(구버전 호환 유지), 포함 = 2 — 구버전이 하위 조직을
# '알 수 없는 멤버 무시'로 버려 반쪽 import 되는 사고를 fv 게이트로 원천 차단(M4).
# 3·4 는 옛 패턴 블록(kind component · method)이 든 번들의 판이다 — 라이터는 더 쓰지 않는다. 리더는 계속 받아서
# "판을 모른다" 대신 "패턴 블록이 들었다" 를 말하고 쓰기 전에 거절한다(`_legacy_pattern_problem`).
FORMAT_VERSION = 5
_SCHEMA_ID = "https://orchestra.local/structure.schema.json"

# zip bomb 상한(첨부 상한 20MB 와 정합)
MAX_MEMBERS = 500
MAX_MEMBER_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 100 * 1024 * 1024

_TOP_FILES = ("manifest.json", "structure.json", "models_required.json")
_JUNK_BASENAMES = {".DS_Store", "Thumbs.db"}
MISSING_SHOWN = 5                            # 거절하는 글이 이름을 드는 에이전트의 수

# 노드가 run·로스터의 기본을 이기고 권한을 올리는 다이얼 — 설계 하네스 승인 검사(`platform_api.check_plan_scope`, D117)와 같은
# 다섯이다(웹을 여는 `network: true` 는 D406 이 더했다). 빼면 로컬 기본(run 의 permission, 로스터의 하네스 모드·전송로·raw, 네트워크는 정책·조사 모드의 기본 차단)이 대신한다 —
# 뺀다고 넓어지는 값은 없다(`edits`·`plan`·`research`·`isolated`·`headless`·`network: false` 는 제한일 수 있어 건드리지 않는다).
# 노드 `mcp` 는 일부러 이 넷에 없다(D117 — 빼지 않는다). 빼면 좁아지는 것이 아니라 빈자리를 로스터 편의
# `harness.mcp` 가 채운다: `composite.resolve_agents` 가 `roster.node_overlay` 를 setdefault 로 얹으므로, 번들 노드가 좁게 고른
# 목록을 지우면 그 에이전트 자체 목록(더 넓을 수 있다)으로 떨어진다. 번들은 MCP 서버 정의를 싣지 않는다 — 노드 `mcp` 는 이 기계의
# 등록 서버와 플랫폼 가상 서버(`platform:<플랫폼>:<대화>`) 이름 중에서만 고르고 없는 이름은 건너뛴다(`mcp.registry.resolve`).
ESCALATION_DIALS = (("permission", "full"), ("harness_mode", "inherit"), ("transport", "pty"), ("raw", True), ("network", True))
# 구조 전체의 기본으로 웹을 여는 `policy.network: true` 도 같은 상향이다(D406) — 노드가 안 적은 노드 전부가 웹을 받는다. 노드 행과 같은 모양의 행으로 알리고
# (`node` 칸이 이 표지), 빼면 로컬 기본(조사 모드면 차단, 아니면 벤더의 종전 동작)이 대신한다. `policy.permission` 은 일부러 없다 — 가장 넓은 값(full)이 어차피 호출자 기본이다
POLICY_ROW = "(policy)"
# 검토 전 번들 모델의 꺼짐 사유 — 모델 목록·실행 프리플라이트가 그대로 보여 준다(표시 문자열)
# 화면은 앞부분(`Imported from a bundle`, `frontend/src/lib/models.js` BUNDLE_DISABLED_PREFIX)으로 알아본다. 켜는 곳은 가져오기
# 결과 창과 그 모델을 쓰는 노드의 인스펙터다 — 화면에 "Models" 라는 자리는 없다(통합 검토에서 문구를 동선에 맞췄다).
DISABLED_REASON = ("Imported from a bundle and not reviewed yet — select a node that uses it and choose "
                   "Review and enable")


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def _nabla_version() -> str:
    from backend.version import app_version  # 판의 정본 한 곳(D145) — 미설치(레포 직실행)여도 판을 말한다

    return app_version()


# ── export ──────────────────────────────────────────────────────────
def _expanded_nodes(struct: dict[str, Any], *, include_roster: bool = False) -> list[dict[str, Any]]:
    """구조의 노드 중 자산·모델을 직접 드는 것 — 조직 블록(중첩 팀은 자기 줄로 센다)과 옛 패턴 블록은 뺀다."""
    from backend.composite import LEGACY_PATTERN_KINDS

    rows = []
    for node in (struct.get("graph") or {}).get("nodes") or []:
        if not isinstance(node, dict) or node.get("kind") in ("org", *LEGACY_PATTERN_KINDS):
            continue
        # 판 1/2는 agent_ref의 id만 옮긴다. 로스터 자산 폐포는 에이전트 정의가 동봉되는 판 5에만 쓴다.
        if not include_roster:
            rows.append(node)
            continue
        rows.append(node)
        for aid in [node.get("agent_ref"), *(node.get("pool") or [])]:
            candidate = roster.get_agent(aid)
            if candidate:
                # 로컬 실행 선언·개인 soul은 옮기지 않는다. 공유하는 Repository 기본값의 Skill만 더한다.
                rows.append({"skills": (candidate.get("harness") or {}).get("skills") or []})
    return rows


def _base_version(base_versions: Optional[dict[str, Any]], sid: str) -> Any:
    """가져오기 확인이 돌려보낸 기준 판 - 새 키 `team:<id>`, 옛 미리보기가 준 `squad:<id>` 도 받는다(D501, 열려 있던 가져오기 창)."""
    versions = base_versions or {}
    return versions.get("team:" + sid) if ("team:" + sid) in versions else versions.get("squad:" + sid)


def _legacy_pattern_problem(teams: list[tuple[str, dict[str, Any]]]) -> Optional[str]:
    """옛 패턴 블록(kind method · component)이 든 구조가 있으면 거절 문구(화면에 보이는 영어), 없으면 None.

    빌더가 없어 그런 블록은 어느 Nabla 에서도 저장 · 실행되지 않는다 — 내보내면 가져올 수 없는 번들이 되고, 가져오면 자산 ·
    모델을 반쯤 쓴 뒤에야 구조 검증이 거절한다. 그래서 두 쪽 다 쓰기 전에 여기서 막는다. `teams` 는 (id, 구조) 짝의 목록이다 —
    id 를 키로 한 dict 로 받으면 같은 id 의 하위 팀이 메인을 덮어 메인의 블록이 검사를 빠져나간다(교차 검토 P2-1).
    문구는 저장 · 실행의 거절과 **같은 한 줄 그대로**다(`legacy_pattern_error` — 첫 짝인 메인 팀의 블록은 덧붙임 없이). 하위 팀의 블록만
    어느 팀인지 앞에 붙인다(검증기가 중첩 팀의 오류에 접두를 붙이는 것과 같은 꼴). 여럿이면 평탄기처럼 `; ` 로 잇는다.
    """
    from backend.composite import legacy_pattern_error, legacy_pattern_nodes

    hits = [legacy_pattern_error(nid) if i == 0 else f"Team '{sid}': {legacy_pattern_error(nid)}"
            for i, (sid, s) in enumerate(teams) for nid in legacy_pattern_nodes(s)]
    return "; ".join(hits) if hits else None


def _doc_shape_problem(doc: Any, where: str) -> Optional[str]:
    """번들 안 팀 문서의 뼈대가 틀렸으면 그 까닭(화면에 보이는 영어), 아니면 None. 뒤의 검사들(옛 패턴 블록 · 위험 다이얼)이
    `graph.nodes` 를 목록으로 읽으므로 그보다 먼저 거절한다 — 그대로 두면 숫자 · 불리언 nodes 가 500 이 됐다(교차 검토 P2-2)."""
    graph = doc.get("graph") if isinstance(doc, dict) else None
    if not isinstance(graph, dict):
        return f"{where} malformed: graph must be an object"
    if not isinstance(graph.get("nodes"), list):
        return f"{where} malformed: graph.nodes must be a list"
    if "edges" in graph and not isinstance(graph.get("edges"), list):
        return f"{where} malformed: graph.edges must be a list"
    return None


def _referenced_assets(struct: dict[str, Any], *, include_roster: bool = False) -> dict[str, set[str]]:
    refs: dict[str, set[str]] = {"skills": set(), "souls": set(), "rubrics": set(), "prompts": set()}
    for n in _expanded_nodes(struct, include_roster=include_roster):
        for sk in n.get("skills") or []:
            refs["skills"].add(sk)
        for sk in n.get("agent_skills") or []:
            refs["skills"].add(sk)
        if n.get("soul"):
            refs["souls"].add(n["soul"])
        if n.get("rubric"):
            refs["rubrics"].add(n["rubric"])
        if n.get("role_file"):
            refs["prompts"].add(n["role_file"])       # 역할 파일(D111)도 참조 폐포에 든다
    return refs


def _referenced_models(struct: dict[str, Any], *, include_roster: bool = False) -> tuple[set[str], set[str]]:
    ids: set[str] = set()
    tiers: set[str] = set()
    for n in _expanded_nodes(struct, include_roster=include_roster):
        m = n.get("model") or {}
        if m.get("id"):
            ids.add(m["id"])
        if m.get("tier"):
            tiers.add(m["tier"])
    return ids, tiers


def _referenced_structures(struct: dict[str, Any], lookup) -> dict[str, dict[str, Any]]:
    """조직 블록(org_ref) 재귀 폐포 — 자신 제외. 순환·소실 참조는 ValueError(M4)."""
    out: dict[str, dict[str, Any]] = {}

    def walk(s: dict[str, Any], stack: tuple) -> None:
        for n in (s.get("graph") or {}).get("nodes") or []:
            if n.get("kind") != "org":
                continue
            ref = n.get("org_ref")
            if not ref:
                continue
            if ref in stack:
                raise ValueError("Circular organization reference: " + " → ".join(stack + (ref,)))
            if ref in out:
                continue
            sub = lookup(ref)
            if sub is None:
                raise ValueError(f"Referenced organization '{ref}' not found — cannot build bundle")
            out[ref] = json.loads(json.dumps(sub))
            walk(out[ref], stack + (ref,))

    walk(struct, (str((struct.get("meta") or {}).get("id") or ""),))
    return out


def _strip_for_cmp(s: dict[str, Any]) -> dict[str, Any]:
    """구조 동일성 비교용 — 내보낼 때 빼는 칸과 시각 제거."""
    s = json.loads(json.dumps(s))
    _drop_local_meta(s)
    (s.get("meta") or {}).pop("created_at", None)
    return s


def _drop_local_meta(struct: dict[str, Any]) -> None:
    """실행 전적과 만든 비서의 연결 정보는 이 PC에만 둔다."""
    meta = struct.get("meta") or {}
    for key in ("stats", "created_by"):
        meta.pop(key, None)


@repository_edit.reading
def build_bundle_zip(structure_id: str) -> bytes:
    """구조 + 참조 자산(skills·souls·rubrics md·필요 모델)을 .nabla.zip 바이트로 조립."""
    struct = storage.get_structure(structure_id)
    if struct is None:
        raise KeyError(structure_id)
    struct = json.loads(json.dumps(struct))  # deep copy — 원본 불변
    _drop_local_meta(struct)

    # 조직 블록 재귀 폐포(M4) — 하위 조직 없이는 번들이 대상 인스턴스에서 즉사
    nested = _referenced_structures(struct, storage.get_structure)
    for s in nested.values():
        _drop_local_meta(s)
    all_structs = [struct] + list(nested.values())
    try:
        repository_assets = repository_portable.export(all_structs)
    except ValueError as exc:
        raise ExportBlocked(str(exc)) from None
    # 옛 패턴 블록이 든 팀은 내보내지 않는다 — 어디서도 가져올 수 없는 번들이 된다
    problem = _legacy_pattern_problem([(structure_id, struct), *nested.items()])
    if problem:
        raise ValueError(problem)

    # 자산·모델은 폐포 전체 합집합 — 하위 조직의 skill/soul/rubric/model 누락 방지
    refs = {"skills": set(), "souls": set(), "rubrics": set(), "prompts": set()}
    ids: set = set()
    tiers: set = set()
    for s in all_structs:
        r = _referenced_assets(s, include_roster=bool(repository_assets))
        for k in refs:
            refs[k] |= r[k]
        i2, t2 = _referenced_models(s, include_roster=bool(repository_assets))
        ids |= i2
        tiers |= t2
    assets: dict[str, list[dict[str, str]]] = {}
    from backend import skill_store

    blocked = []
    skill_assets = []
    for name in sorted(refs["skills"]):
        skill = skill_store.load(name)
        visibility = skill_store.visibility_of(skill)
        if visibility != "public":
            if skill is None:
                path = skill_store.path_of(name)
                try:
                    if path is not None and not path.exists():
                        visibility = "missing"
                except OSError:
                    pass
            blocked.append(f"{name} ({visibility})")
        else:
            skill_assets.append({"name": skill.file, "content": skill.text})
    if blocked:
        raise ExportBlocked("Cannot export skills: " + ", ".join(blocked))
    for kind in storage.REGISTRY_KINDS:
        # `.get` 폴백 — refs 는 **노드가 이름으로 고르는** 자산(skills·souls·rubrics)만 모은다.
        # adapters 처럼 모델 id 로 자동 부착되는 kind 는 참조 폐포에 담을 게 없어 키가 아예 없다.
        # 예전엔 `refs[kind]` 라 REGISTRY_KINDS 에 kind 를 하나 늘리는 순간 번들 export 전체가
        # KeyError 로 죽었다(2026-08-11 실측). 빈 집합이 의미상으로도 정확하다.
        wanted = refs.get(kind, set())
        assets[kind] = skill_assets if kind == "skills" else (
            [a for a in storage.list_registry(kind) if a["name"] in wanted] if wanted else []
        )

    # 참조 모델은 raw 정의 그대로(가용성 계산 필드 없음). tier 참조는 그 tier 전 멤버 —
    # 대상 인스턴스에서 tier 검증(validator)이 통과하려면 최소 1개가 필요하다.
    models_path = storage.registry_dir() / "models.json"
    raw_models: list[dict[str, Any]] = []
    if models_path.exists():
        try:
            parsed = json.loads(models_path.read_text(encoding="utf-8"))
            if isinstance(parsed, list):
                raw_models = [m for m in parsed if isinstance(m, dict)]
        except json.JSONDecodeError:
            raw_models = []
    required = [m for m in raw_models if m.get("id") in ids or m.get("tier") in tiers]

    manifest = {
        "kind": "architecture",
        # 구버전 Nabla 가 읽을 수 있는 최소 버전을 고른다(하위호환): fv=1 단순 · fv=2 중첩 조직 포함.
        # fv=3·4 는 옛 패턴 블록이 든 번들의 판이라 쓰지 않는다(FORMAT_VERSION 주석).
        "format_version": 5 if repository_assets else 2 if nested else 1,
        "nabla_version": _nabla_version(),
        "schema": _SCHEMA_ID,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_id": structure_id,
        "includes": {
            "registry": {k: sorted(a["name"] for a in v) for k, v in assets.items()},
            "models": sorted(m["id"] for m in required if m.get("id")),
            "nested_structures": sorted(nested),
            "brain": False,
            **({"repository": {key: sorted(repository_assets[key]) for key in ("evals", "bundles", "agents")}} if repository_assets else {}),
        },
    }

    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", _dumps(manifest))
        zf.writestr("structure.json", _dumps(struct))
        zf.writestr("models_required.json", _dumps(required))
        if repository_assets:
            zf.writestr(repository_portable.FILE, _dumps(repository_assets))
        for sid, s in sorted(nested.items()):
            zf.writestr(f"structures/{sid}.json", _dumps(s))
        for kind, items in assets.items():
            for a in items:
                zf.writestr(f"registry/{kind}/{a['name']}", a["content"])
    out = bio.getvalue()
    # 자가 검증: import 상한과 동일 기준 — '가져올 수 없는 번들' 생산 방지(적대리뷰 2026-07-12)
    with zipfile.ZipFile(io.BytesIO(out)) as check:
        _scan_members(check)
    return out


# ── import ──────────────────────────────────────────────────────────
def _scan_members(zf: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """zip-slip·bomb 1차 방어 — 위험 경로는 전체 거부(스킵 아님), 상한 초과도 거부."""
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if len(infos) > MAX_MEMBERS:
        raise ValueError(f"Too many zip members ({len(infos)} > {MAX_MEMBERS})")
    total = 0
    out: dict[str, zipfile.ZipInfo] = {}
    for i in infos:
        name = i.filename
        base = name.rsplit("/", 1)[-1]
        # macOS 재압축 등 정크는 조용히 스킵(사용자가 풀었다 다시 묶는 흐름 허용)
        if name.startswith("__MACOSX/") or base in _JUNK_BASENAMES or base.startswith("._"):
            continue
        parts = name.split("/")
        if name.startswith("/") or "\\" in name or ".." in parts or any(p in ("", ".") for p in parts):
            raise ValueError(f"Rejected member with unsafe path: {name!r}")
        if name in out:
            raise ValueError(f"Duplicate zip member: {name!r}")
        if i.file_size > MAX_MEMBER_BYTES:
            raise ValueError(f"Member '{name}' exceeds the unpacked size cap ({i.file_size} bytes)")
        total += i.file_size
        if total > MAX_TOTAL_BYTES:
            raise ValueError(f"Total unpacked size cap exceeded (>{MAX_TOTAL_BYTES} bytes)")
        out[name] = i
    return out


def _read_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """헤더를 신뢰하지 않는 캡 읽기 — 선언 크기와 다른 조작 zip 방어.

    central directory 는 멀쩡한데 멤버 데이터만 파손/암호화된 zip 은 생성자를 통과하고
    여기 read 에서 터진다(BadZipFile=CRC, zlib.error=deflate 파손, RuntimeError=암호화)
    — ValueError 로 변환해 400 경로에 태운다(적대리뷰 2026-07-12).
    """
    try:
        with zf.open(info) as f:
            data = f.read(MAX_MEMBER_BYTES + 1)
            if len(data) > MAX_MEMBER_BYTES:
                raise ValueError(f"Member '{info.filename}' exceeds the unpacked size cap")
    except (zipfile.BadZipFile, zlib.error, RuntimeError) as e:
        raise ValueError(
            f"Member '{info.filename}' unreadable — zip corrupt or encrypted: {e}")
    return data


def _json_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, label: str) -> Any:
    try:
        return repository_portable.packages.decode_json(_read_member(zf, info), limit=MAX_MEMBER_BYTES)
    except (ValueError, UnicodeDecodeError) as e:
        raise ValueError(f"Failed to parse {label}: {e}")


def _in_plain_sight(value: Any, hidden: list[int]) -> Any:
    """번들의 값에서 보이지 않는 글자를 걷은 사본(D866) — 남이 만든 팀의 지침이나 명령에 사람은 못 보고 AI 만 읽는 말을 숨길 수 없게 한다. 걷은 수를 `hidden[0]` 에 더한다."""
    if isinstance(value, str):
        text, gone = text_clean.strip_unseen(value)
        hidden[0] += gone
        return text
    if isinstance(value, list):
        return [_in_plain_sight(item, hidden) for item in value]
    return {key: _in_plain_sight(item, hidden) for key, item in value.items()} if isinstance(value, dict) else value


def _missing_agents(teams: list[dict[str, Any]], models_required: list[dict[str, Any]]) -> list[str]:
    """이 팀들이 가리키지만 이 PC 에 없는 에이전트의 id(처음 나온 차례) — 번들은 id 만 옮긴다(D183). 풀에는 모델의 이름도 올 수 있다."""
    nodes = [n for team in teams for n in (team.get("graph") or {}).get("nodes") or [] if isinstance(n, dict)]
    named = [n["agent_ref"] for n in nodes if isinstance(n.get("agent_ref"), str) and n["agent_ref"]]
    pooled = [who for n in nodes if isinstance(n.get("pool"), list) for who in n["pool"] if isinstance(who, str) and who]
    models = {row.get("id") for row in (*(roster.model_rows() if pooled else ()), *models_required)}
    return [who for who in dict.fromkeys((*named, *(p for p in pooled if p not in models))) if roster.get_agent(who) is None]


def _known_agents(ids: list[str]) -> dict[str, dict[str, str]]:
    """그 가운데 우리가 아는 CLI 의 이름(`name`)과, 다른 CLI 로 이어졌으면 그 이름(`now`) - Cursor 는 이제 새로 들일 수 없으니 만든 사람이 옮겨야 한다(D862)."""
    from backend import grok_build, harness_catalog

    rows = {who: row for who in ids if (row := harness_catalog.get(who))}
    return {who: {"name": harness_catalog.display_name(row),
                  **({"now": harness_catalog.display_name(after)} if (after := grok_build.successor(who)) else {})} for who, row in rows.items()}


def _node_escalations(node: dict[str, Any]) -> dict[str, Any]:
    """노드 하나가 명시한 권한 상향 다이얼 — `{다이얼: 값}`(없으면 빈 dict). raw 는 참이면 센다(스키마 밖 값은 검증이 거절한다)."""
    out: dict[str, Any] = {}
    for key, value in ESCALATION_DIALS:
        v = node.get(key)
        if (bool(v) if value is True else v == value):
            out[key] = v
    return out


def _structure_escalations(sid: str, struct: dict[str, Any]) -> list[dict[str, Any]]:
    """구조 한 편에서 상향 다이얼을 적은 노드들 — `[{structure, node, dials}]`. 블록 노드도 센다(적힌 것은 적힌 것이다)."""
    rows: list[dict[str, Any]] = []
    for n in (struct.get("graph") or {}).get("nodes") or []:
        if isinstance(n, dict):
            dials = _node_escalations(n)
            if dials:
                rows.append({"structure": sid, "node": str(n.get("id") or ""), "dials": dials})
    if _policy_opens_network(struct):
        rows.append({"structure": sid, "node": POLICY_ROW, "dials": {"network": True}})
    return rows


def _policy_opens_network(struct: dict[str, Any]) -> bool:
    policy = struct.get("policy")
    return isinstance(policy, dict) and policy.get("network") is True


def _drop_escalations(struct: dict[str, Any]) -> None:
    """상향 다이얼을 제자리에서 뺀다 — 로컬 기본이 대신한다(`ESCALATION_DIALS` 주석)."""
    for n in (struct.get("graph") or {}).get("nodes") or []:
        if isinstance(n, dict):
            for key in _node_escalations(n):
                n.pop(key, None)
    if _policy_opens_network(struct):
        struct["policy"].pop("network", None)


def _dial_label(dials: dict[str, Any]) -> str:
    names = {"permission": "full permission", "harness_mode": "the personal harness (inherit)",
             "transport": "an interactive terminal (pty)", "raw": "raw passthrough", "network": "web access (network)"}
    return ", ".join(names.get(k, k) for k in dials)


def import_bundle_zip(
    zip_bytes: bytes, on_conflict: str = "fork", dry_run: bool = False, *, confirm: bool = False,
    base_versions: dict | None = None, replace_agent_defaults: bool = False,
) -> dict[str, Any]:
    if dry_run:
        return _import_bundle_zip(zip_bytes, on_conflict, True, confirm=confirm, base_versions=base_versions,
                                  replace_agent_defaults=replace_agent_defaults)
    # 검증부터 마지막 복구까지 같은 잠금 안에서 진행한다.
    with repository_edit.transaction():
        rollback = repository_portable.Rollback()
        try:
            return _import_bundle_zip(zip_bytes, on_conflict, False, confirm=confirm, base_versions=base_versions,
                                      replace_agent_defaults=replace_agent_defaults, rollback=rollback)
        except Exception:
            rollback.restore()
            raise


def _import_bundle_zip(
    zip_bytes: bytes,
    on_conflict: str = "fork",
    dry_run: bool = False,
    *,
    confirm: bool = False,
    base_versions: dict | None = None,
    replace_agent_defaults: bool = False,
    rollback: repository_portable.Rollback | None = None,
) -> dict[str, Any]:
    """번들을 이 인스턴스로 가져온다.

    쓰기 순서: 자산 → 모델 → 구조(재검증). 구조 검증 실패 시 이번에 쓴 자산·모델은 롤백.
    dry_run=True 면 파싱·검증만 하고 아무것도 쓰지 않는다(충돌 미리보기용).
    옛 번들의 brain/ 멤버는 경고 후 무시된다(D108).

    `confirm` — 번들의 실행 선언(`risks`: 새 모델 선언·노드의 상향 다이얼)을 그대로 들인다. 없으면(기본) 새 모델은 꺼진 채,
    다이얼은 빠진 채 들어오고 경고가 그 목록을 말한다(2차 감사 V2-S-5). dry_run 도 같은 인자를 받아 그 가져오기를 미리 본다.
    로컬과 내용이 같은 하위 조직은 새로 들이는 것이 아니라 재사용이라 `risks` 에 안 세고 손대지 않는다.
    """
    if on_conflict not in ("fork", "overwrite"):
        raise ValueError(f"on_conflict must be fork|overwrite: {on_conflict!r}")
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        raise ValueError("Not a zip file — pick a .nabla.zip bundle")

    warnings: list[str] = []
    hidden = [0]
    repository_assets = None
    with zf:
        members = _scan_members(zf)

        if "manifest.json" not in members:
            raise ValueError("manifest.json missing — not a Nabla architecture bundle (.nabla.zip)")
        manifest = _json_member(zf, members["manifest.json"], "manifest.json")
        if not isinstance(manifest, dict) or manifest.get("kind") != "architecture":
            raise ValueError("Unsupported bundle kind: "
                             f"{manifest.get('kind') if isinstance(manifest, dict) else '?'}")
        fv = manifest.get("format_version")
        if not isinstance(fv, int) or fv < 1 or fv > FORMAT_VERSION:
            raise ValueError(
                f"Unsupported format_version: {fv!r} — this Nabla reads ≤{FORMAT_VERSION} only"
            )
        if (fv == 5) != (repository_portable.FILE in members):
            raise ValueError("Repository dependencies require team format_version 5")

        if "structure.json" not in members:
            raise ValueError("structure.json missing")
        struct = _in_plain_sight(_json_member(zf, members["structure.json"], "structure.json"), hidden)
        if not isinstance(struct, dict) or not isinstance(struct.get("meta"), dict):
            raise ValueError("structure.json malformed (no meta)")
        shape = _doc_shape_problem(struct, "structure.json")
        if shape:
            raise ValueError(shape)
        _drop_local_meta(struct)

        models_required: list[dict[str, Any]] = []
        if "models_required.json" in members:
            mr = _in_plain_sight(_json_member(zf, members["models_required.json"], "models_required.json"), hidden)
            if isinstance(mr, list):
                models_required = [m for m in mr if isinstance(m, dict)]

        # 멤버 라우팅 — 화이트리스트 밖은 경고 후 무시(비파괴), 경로 탈출은 _scan 에서 이미 거부
        asset_entries: list[tuple[str, str, str]] = []   # (kind, name, content)
        nested_entries: dict[str, dict[str, Any]] = {}   # sid -> 하위 조직 구조(M4)
        for name, info in members.items():
            if name in _TOP_FILES:
                continue
            if name == repository_portable.FILE:
                repository_assets = _in_plain_sight(_json_member(zf, info, name), hidden)
                continue
            if name.startswith("structures/"):
                parts = name.split("/")
                if len(parts) != 2 or not parts[1].endswith(".json"):
                    warnings.append(f"Ignored unknown member: {name}")
                    continue
                sid = parts[1][:-5]
                try:
                    storage._check_sid(sid)
                except ValueError as e:
                    raise ValueError(f"Member '{name}' rejected: {e}")
                sub = _in_plain_sight(_json_member(zf, info, name), hidden)
                if not isinstance(sub, dict) or not isinstance(sub.get("meta"), dict):
                    raise ValueError(f"Member '{name}' malformed (no meta)")
                shape = _doc_shape_problem(sub, f"Member '{name}'")
                if shape:
                    raise ValueError(shape)
                # 메인 팀과 같은 id 의 하위 팀은 받지 않는다 — 팀은 자기를 중첩할 수 없고(순환) 정상 라이터는 그런 번들을 쓰지 않는다.
                # 받으면 하위 사본이 메인과 같은 파일 이름을 두고 다툰다(검사 · 충돌 판정 · 쓰기가 서로 다른 것을 본다)
                if sid == str(struct["meta"].get("id") or ""):
                    raise ValueError(f"Member '{name}' has the same id as the bundle's main team")
                # 파일명 sid == 내부 meta.id 강제 — 불일치 번들은 충돌 검사·fork·dry_run 이
                # 전부 우회되어 로컬 구조를 조용히 덮어쓸 수 있다(적대리뷰 2026-07-13).
                # 정상 라이터(build_bundle_zip)는 항상 일치시키므로 정상 번들 무영향.
                if str(sub["meta"].get("id") or "") != sid:
                    raise ValueError(
                        f"Member '{name}': meta.id '{sub['meta'].get('id')}' does not match "
                        "the file name")
                _drop_local_meta(sub)
                nested_entries[sid] = sub
                continue
            if name.startswith("registry/"):
                parts = name.split("/")
                if len(parts) != 3 or parts[1] not in storage.REGISTRY_KINDS:
                    warnings.append(f"Ignored unknown registry member: {name}")
                    continue
                kind, fname = parts[1], parts[2]
                try:
                    # 반환값(NFC 정규화 이름)을 반드시 받아야 한다 — 버리면 zip 안 NFD
                    # 이름으로 존재 검사를 하고(miss) save_registry 는 NFC 로 쓰므로
                    # 로컬 자산이 경고 없이 덮인다(적대리뷰 2026-07-31)
                    fname = storage._check_md_name(fname)  # 경로 탈출·확장자·문자셋 가드
                except ValueError as e:
                    raise ValueError(f"Registry member '{name}' rejected: {e}")
                asset_entries.append(
                    (kind, fname, _in_plain_sight(_read_member(zf, info).decode("utf-8", errors="replace"), hidden))
                )
            else:
                warnings.append(f"Ignored unknown member: {name}")

    original_id = str(struct["meta"].get("id") or "")
    # 옛 패턴 블록이 든 번들은 미리보기에서도, 무엇을 쓰기 전에 거절한다(fv 3 · 4 번들은 늘 여기 걸린다)
    problem = _legacy_pattern_problem([(original_id or "structure.json", struct), *nested_entries.items()])
    if problem:
        raise ValueError(problem)
    storage._check_sid(original_id)  # 쓰기 전에 id 가드(ValueError)
    # 충돌 · 재사용 · 기준 판이 같은 로컬 사본을 본다. 실제 저장은 잠금 안에서 대상과 기준 판을 다시 확인한다.
    local_teams = storage.structure_snapshot([original_id, *nested_entries])
    fresh_nested = sorted(sid for sid, s in nested_entries.items()
                          if local_teams[sid] is None or _strip_for_cmp(local_teams[sid]) != _strip_for_cmp(s))
    # 저장이 거절할 것을 미리보기가 아무것도 묻기 전에 말한다 — 예전에는 검토와 덮어쓰기에 답한 뒤에야 실패했다(D866)
    missing = _missing_agents([struct, *(nested_entries[sid] for sid in fresh_nested)], models_required)
    known = _known_agents(missing)
    if missing and dry_run:
        return {"dry_run": True, "meta": struct["meta"], "missing_agents": missing, "known_agents": known, "hidden_removed": hidden[0], "warnings": warnings}
    if missing:
        names = ", ".join(missing[:MISSING_SHOWN]) + (f" and {len(missing) - MISSING_SHOWN} more" if len(missing) > MISSING_SHOWN else "")
        moved = next((known[who] for who in missing if "now" in known.get(who, {})), None)
        raise ValueError(f"This team needs {'an agent' if len(missing) == 1 else 'agents'} you don't have: {names}. "
                         + (f"{moved['name']} is now {moved['now']}. Ask who made the team to move it" if moved else
                            f"Add {'it' if len(missing) == 1 else 'them'} in Agent Hub, then import the team again"))
    repository_info = None
    if repository_assets is not None:
        repository_assets = repository_portable.validate(repository_assets, [struct, *nested_entries.values()])
        repository_info = repository_portable.preview(repository_assets, local_teams, base_versions=base_versions)
    conflict = local_teams[original_id] is not None
    # 새로 들일 모델 선언은 폼 등록과 같은 검증을 지난다(D117). 자산을 쓰기 **전에**, 미리보기에서도 판정한다 —
    # 뒤에서 거절하면 앞서 쓴 자산이 반쪽 import 로 남는다.
    model_problems = storage.merge_problems(models_required)
    if model_problems:
        raise ValueError(storage.MERGE_ERROR + " | ".join(model_problems))

    # 이 기계에 새로 들어오는 실행 선언(V2-S-5) — 새 모델 선언과, 새로 쓰일 구조(메인 + 로컬과 다른·없는 하위 조직)의 상향 다이얼.
    # 판정은 번들 원문으로 한다(로컬과 같은 하위 조직은 재사용 — 사용자가 이미 가진 것이다).
    risks: dict[str, list[dict[str, Any]]] = {
        "models": [storage.model_declaration(r) for r in storage.models_to_add(models_required)],   # 로스터 가져오기와 같은 모양
        "nodes": _structure_escalations(original_id, struct)
        + [row for sid in fresh_nested for row in _structure_escalations(sid, nested_entries[sid])],
    }
    needs_review = bool(risks["models"] or risks["nodes"])
    if repository_info:
        risks["repository_bundles"] = repository_info["risks"]
        # 에이전트 실행 설정은 현지 것을 쓴다. 공유 기본값 변경은 현재/수신 배열을 명시적으로 검토한다.
        risks["agents"] = repository_info["agent_defaults"]
        needs_review = needs_review or bool(risks["repository_bundles"] or risks["agents"])
    if not confirm:
        # 확인 없이 들이면 다이얼은 빠진다 — 하위 조직의 '같음' 판정(재사용·fork)은 뺀 뒤의 내용으로 한다: 앞서 확인 없이 들인
        # 사본은 다이얼이 없으니 같은 번들을 다시 들이면 재사용된다.
        _drop_escalations(struct)
        for sid in fresh_nested:
            _drop_escalations(nested_entries[sid])

    if dry_run:
        nested_info = []
        for sid, s in sorted(nested_entries.items()):
            local = local_teams[sid]
            nested_info.append({
                "id": sid,
                "exists": local is not None,
                "identical": local is not None and _strip_for_cmp(local) == _strip_for_cmp(s),
            })
        return {
            "dry_run": True,
            "meta": struct["meta"],
            "conflict": conflict,
            "assets": [f"{k}/{n}" for k, n, _ in asset_entries],
            "models": [m.get("id") for m in models_required if m.get("id")],
            "nested": nested_info,
            "risks": risks,
            "needs_review": needs_review,
            "confirmed": confirm,
            "missing_agents": missing,
            "hidden_removed": hidden[0],
            "warnings": warnings,
            "base_versions": repository_info["base_versions"] if repository_info else {
                "team:" + sid: repository_edit.version_of(doc) for sid, doc in local_teams.items()},
        }

    if repository_info and repository_info["agent_defaults"] and replace_agent_defaults:
        if not confirm:
            raise ValueError("Review and confirm changes to local agent Repository defaults before importing this team")
        if any(not row["can_replace"] for row in repository_info["agent_defaults"]):
            raise ValueError("Built-in agent Repository defaults cannot be replaced. Keep local defaults to import this team")
    assert rollback is not None
    models_path = storage.registry_dir() / "models.json"
    rollback.add(models_path, track=True)
    for kind, fname, _ in asset_entries:
        rollback.add(storage.registry_dir() / kind / fname, track=True)
    if repository_assets is not None:
        rollback.repository(repository_assets)

    id_remapped = False
    new_id = original_id
    if conflict and on_conflict == "fork":
        # 접미 12자("-import-XXXX")를 감안해 원본 id 절단 — _check_sid 80자 상한 준수
        new_id = f"{original_id[:68]}-import-{uuid.uuid4().hex[:4]}"
        struct["meta"]["parent_id"] = original_id
        struct["meta"]["id"] = new_id
        struct["meta"]["status"] = "draft"
        struct["meta"]["name"] = f"{struct['meta'].get('name') or original_id} (imported)"
        id_remapped = True

    # 1) 자산 — write-if-absent. 같은 이름·다른 내용이면 로컬 유지 + 경고(레지스트리 비파괴)
    added_assets: list[str] = []
    skipped_assets: list[str] = []
    for kind, fname, content in asset_entries:
        existing = storage.registry_dir() / kind / fname
        if existing.is_file():
            try:
                same = existing.read_text(encoding="utf-8") == content
            except (OSError, UnicodeDecodeError):
                same = False
            if not same:
                warnings.append(
                    f"{kind}/{fname}: differs from the local copy — kept local (bundle "
                    "content ignored)")
            skipped_assets.append(f"{kind}/{fname}")
            continue
        try:
            storage.save_registry(kind, fname, content, create_only=True)
        except FileExistsError as exc:
            raise repository_edit.DocumentConflict("A registry file appeared during import. Preview again") from exc
        rollback.written(existing, content.encode("utf-8"))
        added_assets.append(f"{kind}/{fname}")

    # 2) 모델 — append-if-absent(기존 카탈로그 절대 미변경). 확인 없이는 꺼진 채(V2-S-5)
    added_models = storage.merge_models(models_required, disabled_reason=None if confirm else DISABLED_REASON)
    if added_models:
        rollback.written(models_path, models_path.read_bytes())
    added_set = set(added_models)
    for m in models_required:
        if m.get("id") not in added_set:
            continue
        if not confirm:
            what = (f"runs the CLI command '{m.get('command', '?')}'" if m.get("interface", "cli") == "cli"
                    else f"calls {(m.get('api') or {}).get('base_url', '?')}")
            warnings.append(f"Model '{m['id']}' {what} — imported disabled; review it in Models and save it to enable")
        elif m.get("interface", "cli") == "cli":
            warnings.append(
                f"Added model '{m['id']}' runs the CLI command '{m.get('command', '?')}' — "
                "check it in registry/models.json before use"
            )
    if not confirm:
        for row in risks["nodes"]:
            if row["node"] == POLICY_ROW:
                where, editor = f"Team '{row['structure']}' policy", "the team policy"
            else:
                where, editor = f"Node '{row['structure']}/{row['node']}'", "the node editor"
            warnings.append(f"{where}: removed {_dial_label(row['dials'])} — "
                            f"imported without confirm; set it again in {editor} if you trust this bundle")

    if repository_assets is not None:
        repository_portable.install(repository_assets, confirm=confirm, base_versions=base_versions,
                                    replace_agent_defaults=replace_agent_defaults)

    added_structures: list[str] = []
    overwritten_structs: set[str] = set()

    # 2b) 중첩 조직들(M4) — 충돌 처리 + org_ref 재작성 + 의존순 저장
    remap: dict[str, str] = {}
    pending: dict[str, dict[str, Any]] = {}
    reused: dict[str, dict[str, Any]] = {}

    def _fork_sub(sid: str, s: dict[str, Any]) -> None:
        new_sid = f"{sid[:68]}-import-{uuid.uuid4().hex[:4]}"
        remap[sid] = new_sid
        s["meta"]["parent_id"] = sid
        s["meta"]["id"] = new_sid
        s["meta"]["status"] = "draft"
        pending[new_sid] = s

    for sid, s in nested_entries.items():
        local = local_teams[sid]
        if local is None:
            pending[sid] = s
        elif _strip_for_cmp(local) == _strip_for_cmp(s):
            reused[sid] = s  # 내용 동일 → 로컬 재사용(단, 아래 고정점에서 승격될 수 있음)
        elif on_conflict == "fork":
            _fork_sub(sid, s)
        else:
            overwritten_structs.add(sid)
            warnings.append(f"Sub-organization '{sid}': differs from local — overwritten")
            pending[sid] = s

    # 고정점 승격(적대리뷰 2026-07-13): '재사용' 멤버가 fork 된 하위를 (직·간접) 참조하면
    # 로컬 재사용이 소스와 다른 의미가 되므로 그 멤버도 fork 로 전환 — 안정될 때까지 반복.
    changed = True
    while changed:
        changed = False
        for sid in list(reused):
            s = reused[sid]
            refs = [n.get("org_ref") for n in (s.get("graph") or {}).get("nodes") or []
                    if n.get("kind") == "org"]
            if any(r in remap for r in refs):
                del reused[sid]
                _fork_sub(sid, s)
                changed = True

    if remap:
        # 개명된 하위를 가리키는 모든 가져온 구조의 참조 재작성(잠복 참조 버그 방지)
        for s in list(pending.values()) + [struct]:
            for n in (s.get("graph") or {}).get("nodes") or []:
                if n.get("kind") == "org" and n.get("org_ref") in remap:
                    n["org_ref"] = remap[n["org_ref"]]
        warnings.append(
            "Sub-organizations renamed (fork): "
            + ", ".join(f"{a}→{b}" for a, b in sorted(remap.items())))
    # 의존순 저장 — 하위가 하위를 참조하므로 저장 가능한 것부터 반복(leaf-first 수렴).
    last_err: Optional[Exception] = None
    for _ in range(len(pending) + 1):
        progressed = False
        for sid in list(pending):
            try:
                base = _base_version(base_versions, sid) if sid in overwritten_structs else repository_edit.NEW_DOCUMENT_VERSION
                rollback.save_structure(pending[sid], base_version=base)
            except repository_edit.DocumentConflict:
                raise
            except ValueError as e:
                last_err = e  # 의존 미충족 가능 — 다음 라운드 재시도
                continue
            added_structures.append(sid)
            del pending[sid]
            progressed = True
        if not pending or not progressed:
            break
    if pending:
        raise ValueError(
            f"Failed to save sub-organizations ({', '.join(sorted(pending))}): {last_err}")

    # 3) 메인과 하위의 실패 모두 바깥에서 한 번만 복구한다. fork 이름은 항상 새 문서다.
    base = _base_version(base_versions, new_id) if conflict and not id_remapped else repository_edit.NEW_DOCUMENT_VERSION
    saved = rollback.save_structure(struct, base_version=base)

    return {
        "structure": {**saved, "base_version": repository_edit.version_of(saved)},
        "id_remapped": id_remapped,
        "original_id": original_id,
        "added_assets": added_assets,
        "skipped_assets": skipped_assets,
        "added_models": added_models,
        "added_structures": [s for s in added_structures if s not in overwritten_structs],
        "overwritten_structures": sorted(overwritten_structs),
        # V2-S-5 — 번들이 선언한 실행 선언(`risks`, dry_run 과 같은 모양)과 그 처분. confirmed 면 그대로 들였다.
        "risks": risks,
        "confirmed": confirm,
        "disabled_models": [] if confirm else list(added_models),
        "neutralized_nodes": [] if confirm else risks["nodes"],
        "hidden_removed": hidden[0],                 # 걷은 보이지 않는 글자의 수(D866)
        "warnings": warnings,
    }
