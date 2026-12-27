"""Claude PTY 노드의 폴더 신뢰(D450) — 스크래치 판정과 신뢰 표지(env)를 합성 폴더로 잰다.

실제 `~/.claude` · 설정 · 자격은 읽지도 쓰지도 않는다(그럴 코드가 없다). 스크래치 뿌리(`hostpath.scratch_root`)만 `tmp_path` 로 돌린다.
"""
from __future__ import annotations

import pytest

from backend import hostpath, scratch_trust


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    """(스크래치 뿌리, 그 아래 노드 폴더). 뿌리는 conftest 의 세션 폴더 대신 이 시험의 tmp 다."""
    root = tmp_path / "scratch"
    monkeypatch.setattr(hostpath, "scratch_root", lambda: root)
    cwd = root / "run" / "001_node"
    cwd.mkdir(parents=True)
    return root, cwd


def test_only_folders_below_the_scratch_root_are_scratch(scratch, tmp_path):
    root, cwd = scratch
    assert scratch_trust.is_scratch(cwd)
    assert scratch_trust.is_scratch(root / "run")
    assert not scratch_trust.is_scratch(root), "뿌리 자신은 노드 작업 폴더가 아니다"
    user_repo = tmp_path / "user-repo"
    user_repo.mkdir()
    assert not scratch_trust.is_scratch(user_repo), "사용자가 고른 폴더(D16)는 스크래치가 아니다"
    assert not scratch_trust.is_scratch(root.parent), "뿌리의 부모도 아니다"
    assert not scratch_trust.is_scratch(None)


def test_the_trust_marker_is_given_only_to_a_pristine_scratch_folder(scratch, tmp_path):
    root, cwd = scratch
    assert scratch_trust.claude_trust_env(cwd) == {"CLAUDE_CODE_SANDBOXED": "1"}
    assert scratch_trust.claude_trust_env(root) == {}, "뿌리 자신"
    user_repo = tmp_path / "user-repo"
    user_repo.mkdir()
    assert scratch_trust.claude_trust_env(user_repo) == {}, "사용자 폴더는 사람의 몫"
    assert scratch_trust.claude_trust_env(tmp_path / "does-not-exist") == {}


@pytest.mark.parametrize("relative", [".mcp.json", ".claude/settings.json", ".claude/settings.local.json"])
@pytest.mark.parametrize("where", ["cwd", "ancestor"])
def test_project_level_claude_settings_keep_the_decision_with_the_person(scratch, relative, where):
    """신뢰는 그 MCP 서버 · 훅을 함께 켠다 — Nabla 가 비워 만든 폴더가 아니면(조상에 있어도) 표지를 주지 않는다."""
    root, cwd = scratch
    assert not scratch_trust.has_project_config(cwd)
    marker = (cwd if where == "cwd" else cwd.parent) / relative
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("{}", encoding="utf-8")
    assert scratch_trust.has_project_config(cwd)
    assert scratch_trust.claude_trust_env(cwd) == {}
    marker.unlink()
    assert scratch_trust.claude_trust_env(cwd) == {"CLAUDE_CODE_SANDBOXED": "1"}


def test_the_check_stops_at_the_scratch_root_and_never_looks_above_it(scratch):
    """스크래치 밖(뿌리의 조상)에 프로젝트 설정이 있어도 그것은 이 노드의 폴더가 아니다."""
    root, cwd = scratch
    outside = root.parent / ".mcp.json"
    outside.write_text("{}", encoding="utf-8")
    assert not scratch_trust.has_project_config(cwd)
    assert scratch_trust.claude_trust_env(cwd) == {"CLAUDE_CODE_SANDBOXED": "1"}


def test_a_dangling_project_settings_link_counts_as_present(scratch):
    root, cwd = scratch
    link = cwd / ".mcp.json"
    try:
        link.symlink_to(cwd / "nowhere.json")
    except OSError:
        pytest.skip("this machine cannot create symbolic links")
    assert scratch_trust.has_project_config(cwd), "깨진 링크도 사람이 볼 설정의 자리다"
    assert scratch_trust.claude_trust_env(cwd) == {}


def test_without_trust_env_removes_every_spelling_where_names_ignore_case_and_only_the_exact_one_elsewhere():
    """Windows 의 환경변수 이름은 대소문자를 가리지 않는다 — 소문자 · 혼합 표기도 같은 변수라 함께 뺀다. POSIX 에서는 정확한 이름만이다."""
    env = {"CLAUDE_CODE_SANDBOXED": "1", "claude_code_sandboxed": "1", "Claude_Code_Sandboxed": "1", "PATH": "p"}
    assert scratch_trust.without_trust_env(env, fold_case=True) == {"PATH": "p"}
    assert scratch_trust.without_trust_env(env, fold_case=False) == {"claude_code_sandboxed": "1", "Claude_Code_Sandboxed": "1", "PATH": "p"}
    assert set(env) == {"CLAUDE_CODE_SANDBOXED", "claude_code_sandboxed", "Claude_Code_Sandboxed", "PATH"}, "입력은 그대로다"


def test_the_marker_is_one_variable_and_never_moves_the_config_folder_the_home_or_the_login(scratch):
    """표지는 환경변수 하나다(D450) — 설정 폴더 · 홈 · 로그인을 바꾸는 값이 아니다. 사용자의 설정 · 자격은 읽지도 쓰지도 않는다."""
    root, cwd = scratch
    env = scratch_trust.claude_trust_env(cwd)
    assert set(env) == {scratch_trust.TRUST_ENV} == {"CLAUDE_CODE_SANDBOXED"}
    assert not {"CLAUDE_CONFIG_DIR", "HOME", "USERPROFILE", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"} & set(env)
