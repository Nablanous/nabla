"""실행 준비 한 곳 — 서버(`runs_api`)와 CLI(`cli._execute`)가 같은 순서로 구조를 준비한다(감사 리팩터링 2).

검증(조직 조회 포함) → 평탄화(조직 블록 D26·`agent_ref` D95) → 평탄 결과 재검증(평탄기 버그 방어). 예전엔 이 순서를
네 곳이 각자 복제했고 갈라져 있었다: CLI 는 평탄 결과를 재검증하지 않았고, 채팅 턴은 평탄화를 먼저 했고, 서버 재개는
조직 조회 없이 검증만 했다.

재개(`snapshot=True`)는 run.json 의 **이미 평탄한** 구조라 검증과 현재 실행 계정의 자격 판정만 하고 다시 평탄화하지 않는다 — 스냅샷이
실행 당시 해소한 칸을 이미 들고 있고, 재평탄화는 그 사이 바뀐 로스터 값을 스냅샷의 빈 칸에 채울 수 있다(같은 run 의
재개가 다른 설정으로 돈다). 서버 재개의 예전 동작이 이것이었다. 지운 에이전트는 여전히 검증(`agent_ref` 실재)이 막는다.

실패는 예외가 아니라 결과로 돌려준다. 서버는 400 으로, CLI 는 `✗` 줄과 종료 코드 2 로 바꾼다 — 경고 줄을 찍는 쪽이
실패 전에 나온 경고까지 볼 수 있어야 하기 때문이다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from backend import storage
from backend.schema.validator import validate_structure

VALIDATE = "validate"
FLATTEN = "flatten"
REVALIDATE = "revalidate"
REPOSITORY = "repository"


@dataclass
class Preparation:
    structure: Optional[dict[str, Any]]              # 실패면 None
    stage: Optional[str] = None                      # 실패한 단계 — VALIDATE · FLATTEN · REVALIDATE · REPOSITORY, 성공이면 None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)            # 첫 검증의 경고
    flatten_warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.stage is None

    def detail(self) -> str:
        """한 줄 사유(표시 문자열) — 서버 400 의 본문이다. 분할 전 main.py 의 문구 그대로다."""
        if self.stage == REVALIDATE:
            return "Flattened structure invalid: " + "; ".join(self.errors)
        return "; ".join(self.errors)


def prepare_structure(struct: dict[str, Any], *, snapshot: bool = False) -> Preparation:
    from backend import repository_edit

    try:
        with repository_edit.transaction(write=False):
            return _prepare_structure(struct, snapshot=snapshot)
    except (repository_edit.DocumentConflict, TimeoutError) as exc:
        return Preparation(structure=None, stage=REPOSITORY, errors=["Repository preparation failed: " + str(exc)])


def _prepare_structure(struct: dict[str, Any], *, snapshot: bool = False) -> Preparation:
    from backend.composite import CompositeError, flatten_structure
    from backend import repository_edit

    struct = repository_edit.clean_document(struct, preserve_repository=snapshot)

    res = validate_structure(struct, registry_dir=storage.registry_dir(), snapshot=snapshot,
                             structure_lookup=None if snapshot else storage.get_structure)
    out = Preparation(structure=None, warnings=list(res.warnings))
    if not res.valid:
        out.stage, out.errors = VALIDATE, list(res.errors)
        return out
    if snapshot:
        # 스냅샷의 모델/하네스는 고정하되, 로컬 계정의 바인딩은 지금도 유효해야 한다.
        # 풀 담당까지 확인한다. 재평탄화해 옛 실행 정의를 바꾸지는 않는다.
        from backend.composite import check_run_bindings

        try:
            check_run_bindings(struct)
        except CompositeError as e:
            out.stage, out.errors = VALIDATE, [str(e)]
            return out
        out.structure = struct
        return out
    try:
        flat, fw = flatten_structure(struct, storage.get_structure)
    except CompositeError as e:
        out.stage, out.errors = FLATTEN, [str(e)]
        return out
    out.flatten_warnings = list(fw or [])
    if flat is not struct:
        res2 = validate_structure(flat, registry_dir=storage.registry_dir())
        if not res2.valid:
            out.stage, out.errors = REVALIDATE, list(res2.errors)
            return out
    from backend import repository_runtime

    try:
        flat = repository_runtime.pin_structure(flat)
    except repository_runtime.SnapshotError as exc:
        out.stage, out.errors = REPOSITORY, [str(exc)]
        return out
    if repository_edit.has_references(flat):
        res3 = validate_structure(flat, registry_dir=storage.registry_dir())
        if not res3.valid:
            out.stage, out.errors = REVALIDATE, list(res3.errors)
            return out
    out.structure = flat
    out.flatten_warnings.extend(repository_runtime.warnings_for(flat))
    return out
