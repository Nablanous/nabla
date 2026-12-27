"""공개판 내보내기의 문이 하드 스톱 보호 경로다(D663, PR #663 보안 검토 P2-2 - 2026-11-20).

`scripts/export_oss.py` 의 `sync` 는 공개 저장소에 push 하는 되돌릴 수 없는 공개다. 그 어떤 변경도 판정기(`hard_stops.assess_changes`)가 `irreversible` 의
`protected_path` 로 승인을 요구해야 한다 - 내용과 상관없이(맨 줄 하나를 더해도) 그렇다. 공개판에는 그 파일이 없으므로(`dev_only`) 실제 내용을 읽는 줄은 그 트리에서
이유를 단 skip 이다(`test_hard_stops._real` 과 같은 규칙).
"""
from __future__ import annotations

import pytest

from _paths import REPO_ROOT
from backend import hard_stops as stops

EXPORT_GATE = ("scripts/export_oss.py",)


def _real(path: str) -> bytes:
    target = REPO_ROOT / path
    if not target.is_file():
        pytest.skip(f"{path} is not in this tree (open-source build, D663)")
    return target.read_bytes()


def _protected(result: dict, path: str) -> bool:
    return any(reason["code"] == "protected_path" and reason["path"] == path and reason["area"] == "irreversible"
               for reason in result["reasons"])


@pytest.mark.parametrize("path", EXPORT_GATE)
def test_the_export_gate_is_an_irreversible_protected_path(path):
    assert path in stops.PROTECTED_PATHS["irreversible"]
    assert stops.protected_path(path) == "irreversible"


@pytest.mark.parametrize("path", EXPORT_GATE)
@pytest.mark.parametrize("status", ["M", "A", "D"])
def test_any_change_to_the_export_gate_needs_the_owners_approval(path, status):
    """고치기 · 새로 만들기 · 지우기 - 어느 쪽이든 승인이다. 내용을 읽어 맑음을 증명하는 규칙(`CONTENT_RULES`)도 여기에는 없다."""
    assert path not in stops.CONTENT_RULES
    before = None if status == "A" else b"x = 1\n"
    after = None if status == "D" else b"x = 2\n"
    result = stops.assess_changes([stops.Change(path, before, after, status=status)])
    assert result["status"] == "approval_required" and _protected(result, path), result


def test_a_one_line_change_to_the_export_tool_needs_approval():
    """도구 끝에 주석 한 줄을 더하는 것도 승인이다 - 보호 경로는 파일 전체가 경계다."""
    path = "scripts/export_oss.py"
    source = _real(path)
    result = stops.assess_changes([stops.Change(path, source, source + b"# synthetic change\n")])
    assert result["status"] == "approval_required" and _protected(result, path), result
