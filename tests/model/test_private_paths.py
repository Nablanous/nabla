"""민감한 저장소는 샌드박스 계정 ACE를 제거하고 새 원자 쓰기에도 제한을 유지한다."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from _paths import REPO_ROOT
from backend import api_auth, atomic_io, hostpath, private_paths
from backend.executor.adapters import isolation


def _sddl(path: Path) -> str:
    import ctypes
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    vp = ctypes.c_void_p
    advapi.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD,
                                           vp, vp, vp, vp, ctypes.POINTER(vp)]
    advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [vp, wintypes.DWORD, wintypes.DWORD,
                                                                           ctypes.POINTER(vp), vp]
    advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [vp]
    sd, text = vp(), vp()
    error = advapi.GetNamedSecurityInfoW(str(path), 1, 4, None, None, None, None, ctypes.byref(sd))
    assert error == 0
    try:
        assert advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, 4, ctypes.byref(text), None)
        return ctypes.wstring_at(text.value)
    finally:
        kernel.LocalFree(text)
        kernel.LocalFree(sd)


def assert_private(path: Path) -> None:
    if os.name == "nt":
        sddl = _sddl(path)
        trustees = set(re.findall(r"\([^;]+;[^;]*;[^;]*;[^;]*;[^;]*;([^;)]+)\)", sddl))
        assert trustees == {hostpath._current_sid(), "SY", "BA"}, sddl
        # 새 파일은 보호된 부모의 안전한 ACE를 상속하므로 자체 보호 비트는 필수가 아니다.
    else:
        assert path.stat().st_mode & 0o777 == (0o700 if path.is_dir() else 0o600)


def assert_private_under(path: Path, parent: Path) -> None:
    """Windows 는 NTFS ACE 상속을 직접 재고, POSIX 는 상속이 없으므로 소유자 전용(`0o700`) 부모 폴더 경계를 잰다."""
    if os.name == "nt":
        assert_private(path)
    else:
        assert_private(parent)


def test_token_and_sessions_live_under_a_private_config_even_with_an_environment_token(tmp_path):
    store = api_auth.AuthStore(tmp_path)
    store.initialize()
    raw = store.bootstrap("private storage test")
    assert store.session(raw)
    assert_private(tmp_path / "config")
    assert_private(store.sessions_path)
    assert_private_under(store.lock_path, tmp_path / "config")


def test_rotation_and_atomic_replacements_keep_credentials_private(tmp_path, monkeypatch):
    monkeypatch.delenv("NABLA_API_TOKEN")
    store = api_auth.AuthStore(tmp_path)
    store.initialize()
    raw = store.bootstrap("test")
    api_auth.ensure_token(tmp_path, rotate=True)
    assert store.session(raw) is None
    for name in ("api-token", "sessions.json"):
        assert_private(tmp_path / "config" / name)
    assert_private_under(tmp_path / "config" / "auth.lock", tmp_path / "config")
    atomic_io.write_json(store.sessions_path, {})
    assert_private_under(store.sessions_path, tmp_path / "config")


@pytest.mark.skipif(os.name != "nt", reason="Windows sandbox account ACL")
def test_existing_explicit_and_inherited_sandbox_aces_are_removed(tmp_path):
    # 이식 가능한 기본 Users 그룹으로 샌드박스 그룹과 같은 넓은 읽기·쓰기 ACE를 재현한다.
    sandbox_sid = "S-1-5-32-545"
    root = tmp_path / "config"
    root.mkdir()
    child = root / "sessions.json"
    atomic_io.write_json(child, {})
    for path, flags in ((root, "(OI)(CI)"), (child, "")):
        result = subprocess.run([hostpath._icacls(), str(path), "/grant", f"*{sandbox_sid}:{flags}M"],
                                capture_output=True, timeout=15)
        assert result.returncode == 0
        assert ";BU)" in _sddl(path)
    # 보호 비트만 켜진 기존 폴더도 명시 ACE가 남을 수 있다.
    result = subprocess.run([hostpath._icacls(), str(root), "/inheritance:d"], capture_output=True, timeout=15)
    assert result.returncode == 0
    private_paths.private_directory(root)
    assert hostpath._security(root)[1] is True
    assert_private(root)
    assert_private(child)
    assert ";BU)" not in _sddl(child)
    new = root / "api-token"
    atomic_io.write_text(new, "synthetic-test-token", mode=0o600)
    assert_private(new)


def test_cli_home_repairs_existing_credentials_and_secures_future_copies(tmp_path, monkeypatch):
    root = tmp_path / ".cli-home"
    credentials = root / "vendor" / "auth.json"
    credentials.parent.mkdir(parents=True)
    credentials.write_text("synthetic-test-credentials", encoding="utf-8")
    monkeypatch.setenv("NABLA_CLI_HOME", str(root))
    assert isolation.cli_home_root() == root
    for path in (root, credentials.parent, credentials):
        assert_private(path)
    source = tmp_path / "source.json"
    source.write_text("synthetic-copy", encoding="utf-8")
    copied = credentials.parent / "copied.json"
    isolation._copy_if(source, copied)
    assert_private(copied)


def _link(target: Path, at: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(at))
    else:
        at.symlink_to(target, target_is_directory=True)


def test_private_root_links_are_rejected_without_changing_the_target(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "config"
    _link(target, link)
    before = _sddl(target) if os.name == "nt" else target.stat().st_mode
    try:
        with pytest.raises(OSError, match="link or junction"):
            private_paths.private_directory(link)
        assert (_sddl(target) if os.name == "nt" else target.stat().st_mode) == before
    finally:
        os.rmdir(link) if os.name == "nt" else link.unlink()


def test_shared_vendor_links_are_not_followed_when_restricting_cli_homes(tmp_path):
    target = tmp_path / "real-vendor"
    target.mkdir()
    root = tmp_path / ".cli-home"
    root.mkdir()
    link = root / "vendor"
    _link(target, link)
    before = _sddl(target) if os.name == "nt" else target.stat().st_mode
    try:
        private_paths.private_directory(root, allow_child_links=True)
        assert_private(root)
        assert (_sddl(target) if os.name == "nt" else target.stat().st_mode) == before
    finally:
        os.rmdir(link) if os.name == "nt" else link.unlink()


def test_failed_protection_prevents_token_issuance_and_credential_copy(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("Cannot secure private storage")

    monkeypatch.setattr(private_paths, "private_directory", fail)
    monkeypatch.delenv("NABLA_API_TOKEN")
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / ".cli-home"))
    with pytest.raises(OSError, match="Cannot secure"):
        api_auth.ensure_token(tmp_path)
    with pytest.raises(OSError, match="Cannot secure"):
        isolation.cli_home_root()
    assert not api_auth.token_path(tmp_path).exists()
    assert not (tmp_path / ".cli-home").exists()


def test_concurrent_refresh_removing_a_child_does_not_block_private_storage(tmp_path, monkeypatch):
    root = tmp_path / "config"
    root.mkdir()
    temporary = root / "sessions.refresh.tmp"
    temporary.write_text("synthetic-refresh", encoding="utf-8")
    is_link = hostpath._is_link

    def removed_during_check(path):
        if path == temporary:
            temporary.unlink()
        return is_link(path)

    monkeypatch.setattr(hostpath, "_is_link", removed_during_check)
    private_paths.private_directory(root)
    assert_private(root)
    assert not temporary.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows owner lookup races")
def test_deletion_inside_security_lookup_is_not_misreported_as_foreign_ownership(tmp_path, monkeypatch):
    root = tmp_path / "config"
    root.mkdir()
    child = root / "refresh.tmp"
    child.write_text("synthetic-refresh", encoding="utf-8")
    security = hostpath._security

    def deleted_during_owner_lookup(path):
        if path == child:
            child.unlink()
        return security(path)

    monkeypatch.setattr(hostpath, "_security", deleted_during_owner_lookup)
    private_paths.private_directory(root)
    assert_private(root)
    assert not child.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows DACL races")
@pytest.mark.parametrize("error", [FileNotFoundError("removed"), PermissionError("delete pending")])
def test_deletion_during_acl_write_is_benign(tmp_path, monkeypatch, error):
    root = tmp_path / "config"
    root.mkdir()
    child = root / "refresh.tmp"
    child.write_text("synthetic-refresh", encoding="utf-8")
    protect = private_paths._windows_private

    def deleted_during_acl_write(path, **kwargs):
        if path == child:
            child.unlink()
            raise error
        return protect(path, **kwargs)

    monkeypatch.setattr(private_paths, "_windows_private", deleted_during_acl_write)
    private_paths.private_directory(root)
    assert_private(root)
    assert not child.exists()


def test_existing_foreign_child_is_rejected_before_changing_any_acl(tmp_path, monkeypatch):
    root = tmp_path / "config"
    root.mkdir()
    child = root / "foreign"
    child.touch()
    owned = private_paths._owned
    monkeypatch.setattr(private_paths, "_owned", lambda path, **kw: path != child and owned(path, **kw))
    before = _sddl(root) if os.name == "nt" else root.stat().st_mode
    with pytest.raises(OSError, match="belong to this account"):
        private_paths.private_directory(root)
    assert (_sddl(root) if os.name == "nt" else root.stat().st_mode) == before


def _owned_by_administrators(monkeypatch, *paths: Path) -> None:
    """관리자 권한으로 켠 프로세스가 만든 것처럼 보이게 한다 - 이 시험은 관리자 권한 없이 돌아 그런 파일을 만들지 못한다. 자리를 주지 않으면 모두 그렇다."""
    security = hostpath._security

    def seen(path):
        owner, protected = security(path)
        return ("S-1-5-32-544" if owner and (not paths or path in paths) else owner), protected

    monkeypatch.setattr(hostpath, "_security", seen)


@pytest.mark.skipif(os.name != "nt", reason="Windows owners")
@pytest.mark.parametrize("in_charge", [True, False])
def test_a_child_that_administrators_own_is_ours_when_this_account_rules_it(tmp_path, monkeypatch, in_charge):
    root = tmp_path / "config"
    root.mkdir()
    child = root / "api-token"
    child.write_text("synthetic-credential", encoding="utf-8")
    _owned_by_administrators(monkeypatch, root, child)
    if in_charge:
        private_paths.private_directory(root)
        assert_private(child)
        return
    monkeypatch.setattr(private_paths, "_in_charge", lambda path: False)
    before = _sddl(root), _sddl(child)
    with pytest.raises(OSError, match="belong to this account"):
        private_paths.private_directory(root)
    assert (_sddl(root), _sddl(child)) == before


@pytest.mark.skipif(os.name != "nt", reason="Windows owners")
def test_a_data_folder_made_with_administrator_rights_opens(tmp_path, monkeypatch):
    """셸이 만든 데이터 폴더와 씨앗이 `Administrators` 의 것이어도 서버가 뜬다. 0.7.4 까지는 첫 실행이 여기서 끝났다."""
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "seeded.json").write_text("{}", encoding="utf-8")
    monkeypatch.delenv("NABLA_API_TOKEN")
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / ".cli-home"))
    _owned_by_administrators(monkeypatch)
    store = api_auth.AuthStore(tmp_path)
    store.initialize()
    assert store.session(store.bootstrap("administrator"))
    assert isolation.cli_home_root() == tmp_path / ".cli-home"
    for path in (tmp_path / "config", tmp_path / "config" / "seeded.json", api_auth.token_path(tmp_path), tmp_path / ".cli-home"):
        assert_private(path)


@pytest.mark.skipif(os.name != "nt", reason="Windows owners")
def test_a_folder_that_this_account_does_not_rule_is_not_ours(tmp_path, monkeypatch):
    system = Path(os.environ["SystemRoot"])
    assert private_paths._in_charge(tmp_path) and not private_paths._in_charge(system) and not private_paths._in_charge(tmp_path / "missing")
    _owned_by_administrators(monkeypatch, system)
    assert not private_paths._ours(system)


@pytest.mark.skipif(os.name != "nt", reason="Windows owners")
def test_what_nabla_and_its_children_make_belongs_to_the_account(tmp_path):
    """관리자 권한의 토큰은 새 파일을 `Administrators` 의 것으로 적는다. 보통의 토큰에서는 전후가 같다."""
    made = tmp_path / "made-by-a-child"
    code = ("import subprocess, sys; from backend import hostpath; assert hostpath.make_files_mine(); "
            "subprocess.run([sys.executable, '-c', 'import pathlib, sys; pathlib.Path(sys.argv[1]).mkdir()', sys.argv[1]], check=True)")
    subprocess.run([sys.executable, "-c", code, str(made)], cwd=REPO_ROOT, check=True, timeout=60)
    assert hostpath._security(made)[0] == hostpath._current_sid()


def test_the_start_and_the_cli_set_the_owner_before_they_write(monkeypatch, tmp_path):
    from backend import _winjob, cli, ground, storage

    calls = []
    monkeypatch.setattr(_winjob, "install", lambda: calls.append("job"))
    monkeypatch.setattr(hostpath, "make_files_mine", lambda: calls.append("owner"))
    monkeypatch.setattr(ground, "_seed", lambda root: calls.append("seed"))
    monkeypatch.setattr(ground, "tenancy", lambda: None)
    ground.prepare()
    assert calls == ["job", "owner", "seed"]
    calls.clear()
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "missing")
    assert cli._initialize(["run"]) is False
    assert calls == ["job", "owner"]


def test_foreign_parent_cannot_receive_an_account_private_config(tmp_path, monkeypatch):
    monkeypatch.setattr(private_paths, "_owned", lambda *a, **kw: False)
    with pytest.raises(OSError, match="parent must belong"):
        private_paths.private_directory(tmp_path / "new-root" / "config")
    assert not (tmp_path / "new-root").exists()


def test_hard_links_are_rejected_before_inheritance_can_change_the_outside_file(tmp_path):
    root = tmp_path / ".cli-home"
    root.mkdir()
    target = tmp_path / "outside"
    target.write_text("synthetic-outside", encoding="utf-8")
    linked = root / "hard-link"
    os.link(target, linked)
    before = _sddl(target) if os.name == "nt" else target.stat().st_mode
    try:
        with pytest.raises(OSError, match="hard links"):
            private_paths.private_directory(root, allow_child_links=True)
        assert (_sddl(target) if os.name == "nt" else target.stat().st_mode) == before
    finally:
        linked.unlink()


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable permissions")
def test_private_storage_preserves_vendor_executable_owner_permissions(tmp_path):
    root = tmp_path / ".cli-home"
    root.mkdir()
    executable = root / "helper"
    executable.write_text("synthetic-script", encoding="utf-8")
    executable.chmod(0o755)
    private_paths.private_directory(root, allow_child_links=True)
    assert executable.stat().st_mode & 0o777 == 0o700


def test_cli_home_repairs_once_and_new_children_inherit_private_permissions(tmp_path, monkeypatch):
    root = tmp_path / ".cli-home"
    monkeypatch.setenv("NABLA_CLI_HOME", str(root))
    protect = private_paths.private_directory
    calls = []

    def counted(path, **kwargs):
        calls.append(path)
        return protect(path, **kwargs)

    monkeypatch.setattr(private_paths, "private_directory", counted)
    # 사용량 조회와 병렬 노드 준비가 겹쳐도 최초 수리는 한 번뿐이다.
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(lambda _: isolation.cli_home_root(), range(8))) == [root] * 8
    child = root / "new-vendor" / "auth.json"
    child.parent.mkdir()
    atomic_io.write_text(child, "synthetic-new-credential", mode=0o600)
    assert isolation.cli_home_root() == root
    assert calls == [root]
    assert_private(child)
    assert_private_under(child.parent, root)
    # 경로가 같아도 새로 만든 루트는 다시 보호한다.
    root.rename(tmp_path / "old-cli-home")
    root.mkdir()
    assert isolation.cli_home_root() == root
    assert calls == [root, root]
    assert_private(root)


def test_environment_token_does_not_resolve_or_touch_the_data_root(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Environment token initialization touched private storage")

    monkeypatch.setattr(api_auth, "root", forbidden)
    monkeypatch.setattr(private_paths, "private_directory", forbidden)
    assert api_auth.ensure_token() == os.environ[api_auth.TOKEN_ENV]
    assert api_auth.ensure_token(tmp_path) == os.environ[api_auth.TOKEN_ENV]
    api_auth.AuthStore(tmp_path).initialize()
    assert not (tmp_path / "config").exists()
    with pytest.raises(api_auth.TokenError, match="Cannot rotate an environment token"):
        api_auth.ensure_token(tmp_path, rotate=True)
