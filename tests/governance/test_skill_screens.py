"""Repository의 스킬 화면은 예외만 짧게 보이고 원문 변환을 저장 전으로 둔다."""
from _paths import REPO_ROOT


def test_skill_detail_owns_one_short_status_without_warning_background():
    folder = REPO_ROOT / "frontend/src/features/repository"
    detail = (folder / "SkillDetail.jsx").read_text(encoding="utf-8")
    assert detail.count("<SkillStatus ") == 1
    assert "Ready to attach" not in detail
    assert '<BoardRow title="Text" text testId="skill-content">' in detail      # 세 절이 없는 옛 꼴은 파일 글을 통째로 그린다(D769)
    assert all("bg-warn/10" not in p.read_text(encoding="utf-8") for p in folder.glob("Skill*.jsx"))


def test_repository_has_no_unimplemented_bundle_controls():
    """Skills 보기(D698)의 사이드바 `+` 는 고른 보기의 새 항목을 연다 - Bundles 의 `New bundle` 은 Bundles 보기가 번들 편집기를 여는 신호(`newNonce`)로 잇는다."""
    folder = REPO_ROOT / "frontend/src/features/repository"
    text = (folder / "Repository.jsx").read_text(encoding="utf-8")
    assert "label: 'Skills'" in text and "label: 'Evals'" in text
    assert "Add eval" not in text
    if "New bundle" in text:
        assert "newNonce={fresh.bundles}" in text
        bundles = (folder / "Bundles.jsx").read_text(encoding="utf-8")
        assert "useEffect(() => { if (newNonce) begin() }, [newNonce])" in bundles
        assert "const begin = () => { setDraftKey((n) => n + 1); setMaking(true);" in bundles
