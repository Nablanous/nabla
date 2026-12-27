"""공개판 분류표는 하드 스톱 보호 경로가 아니다 - 주인의 Q-56 (A)(2026-11-12)와 C2-48 의 완료 기준("매니페스트는 넣지 않는다")을 잠근다.

`scripts/export_oss.py check` 는 분류 없는 추적 경로를 빨갛게 하므로 새 추적 파일을 더하는 PR 은 모두 `scripts/oss_manifest.json` 을 고친다. 분류표를 보호 경로에 넣으면 그 PR 이
모두 주인 승인이 된다 - 주인이 그것을 알고 뺐다. PR #663 보안 검토(P2-2)의 권고로 한때 넣었다가 되돌렸다(D663 의 2026-11-20 절). 주인이 Q-56 의 그 부분을 다시 열어 넣기로
하면 이 파일을 지운다. 도구(`scripts/export_oss.py`) 자체의 보호는 `test_hard_stops_oss_export.py` 가 잰다.
"""
from __future__ import annotations

from backend import hard_stops as stops

MANIFEST = "scripts/oss_manifest.json"


def test_the_manifest_is_not_a_protected_path():
    assert stops.protected_path(MANIFEST) is None
    assert all(MANIFEST not in patterns for patterns in stops.PROTECTED_PATHS.values())


def test_adding_a_classification_line_is_not_a_protected_path_change():
    """새 추적 파일의 분류 한 줄을 더하는 흔한 PR - 보호 경로 이유가 붙지 않는다(다른 규칙이 따로 무엇을 재든 이 파일이 보호 경로라서는 아니다)."""
    before = b'{"entries": [{"glob": "backend/a.py", "class": "open"}]}\n'
    after = b'{"entries": [{"glob": "backend/a.py", "class": "open"}, {"glob": "backend/b.py", "class": "open"}]}\n'
    result = stops.assess_changes([stops.Change(MANIFEST, before, after)])
    assert not any(reason.get("code") == "protected_path" for reason in result["reasons"]), result
