"""kimi OAuth 크레덴셜이 노드 간에 **공유**되는가 — 토큰 회전 사고(2026-08-05) 회귀."""
from __future__ import annotations

import json
import os
import shutil
import tomllib
from pathlib import Path

import pytest

from _models import load_models
from backend import model_catalog
from backend.executor.adapters import isolation


def _real(tmp_path: Path) -> Path:
    real = tmp_path / "real"
    (real / "credentials").mkdir(parents=True)
    (real / "oauth").mkdir(parents=True)
    (real / "credentials" / "kimi-code.json").write_text(json.dumps({"access_token": "T1"}))
    (real / "config.toml").write_text("x=1\n")
    return real


FLASH = "kimi-code/k3.2-flash"
MANAGED = b'[providers."managed:kimi-code"]\n'


def test_old_login_gets_flash_only_in_the_sanitized_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(isolation, "cli_home_root", lambda: tmp_path / "cli")
    src = tmp_path / "config.toml"
    original = (b'[thinking]\nenabled = false\n[hooks]\npersonal = true\n' + MANAGED
                + b'[models."kimi-code/k3"]\nmodel = "k3"')
    src.write_bytes(original)
    dst = isolation.isolated_kimi_code_home(tmp_path) / "config.toml"
    config = tomllib.loads(dst.read_text(encoding="utf-8"))
    assert "hooks" not in config and config["thinking"] == {"enabled": False}
    assert set(config["models"]) == {"kimi-code/k3", FLASH}
    rows = {m["id"]: m for m in load_models()}
    assert rows["kimi"]["cli_model"] == rows["kimi-acp"]["cli_model"] == FLASH
    combo = next(c for c in model_catalog.load(use_user=False).combos
                 if c["endpoint"] == "moonshot-subscription" and c["model"] == FLASH)
    assert config["models"][FLASH] == {
        "provider": "managed:kimi-code", "model": FLASH.split("/")[1],
        "max_context_size": combo["context"], "support_efforts": combo["efforts"],
        "default_effort": combo["effort_default"],
        "capabilities": ["thinking", "always_thinking", "image_in", "video_in", "tool_use"],
    }
    os.utime(dst, (1000000000, 1000000000))
    before = dst.stat().st_mtime_ns
    isolation.isolated_kimi_code_home(tmp_path)
    assert dst.stat().st_mtime_ns == before
    assert src.read_bytes() == original


@pytest.mark.parametrize("original, copied", [
    (MANAGED + b'[models."kimi-code/k3.2-flash"] # custom\r\nmodel="custom"\r\n', True),
    (b'[providers.other]\n', True),
    (b'models = {}\n' + MANAGED, True),
    (None, False),
    (MANAGED + b'[broken', False),
], ids=["existing", "other-provider", "inline-models", "missing", "invalid"])
def test_kimi_config_without_backfill(tmp_path, monkeypatch, original, copied):
    monkeypatch.setattr(isolation, "cli_home_root", lambda: tmp_path / "cli")
    src = tmp_path / "config.toml"
    if original is not None:
        src.write_bytes(original)
    if original is not None and not copied:
        dst = tmp_path / "cli" / "kimi-code-home" / "config.toml"
        dst.parent.mkdir(parents=True)
        dst.write_bytes(MANAGED)
    dst = isolation.isolated_kimi_code_home(tmp_path) / "config.toml"
    if copied:
        assert dst.read_bytes() == original
    else:
        assert not dst.exists()
    assert (src.read_bytes() if src.exists() else None) == original


def test_missing_kimi_source_only_sanitizes_a_leftover_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(isolation, "cli_home_root", lambda: tmp_path / "cli")
    dst = isolation.isolated_kimi_code_home(tmp_path) / "config.toml"
    dst.write_bytes(MANAGED + b"[hooks]\npersonal = true\n")
    isolation.isolated_kimi_code_home(tmp_path)
    assert dst.read_bytes() == MANAGED
    assert not (tmp_path / "config.toml").exists()


def test_node_homes_share_one_credential_store(tmp_path, monkeypatch):
    """노드마다 사본을 두면 토큰 회전이 사본들을 갈라놓는다 — 링크로 한 곳만 본다."""
    monkeypatch.setattr(isolation, "cli_home_root", lambda: tmp_path / "cli")
    real = _real(tmp_path)
    a = isolation.isolated_kimi_code_home(real, instance="coder")
    b = isolation.isolated_kimi_code_home(real, instance="code_verifier")
    assert (a / "credentials").is_symlink() and (b / "credentials").is_symlink()
    # 한 노드 홈에서 갱신된 토큰이 다른 노드 홈에 즉시 보인다
    (a / "credentials" / "kimi-code.json").write_text(json.dumps({"access_token": "T2"}))
    assert json.loads((b / "credentials" / "kimi-code.json").read_text())["access_token"] == "T2"
    assert json.loads((real / "credentials" / "kimi-code.json").read_text())["access_token"] == "T2"


def test_call_dir_cleanup_never_deletes_real_credentials(tmp_path, monkeypatch):
    """호출 dir 정리(shutil.rmtree)가 링크를 따라 실홈 크레덴셜을 지우면 계정이 죽는다."""
    monkeypatch.setattr(isolation, "cli_home_root", lambda: tmp_path / "cli")
    real = _real(tmp_path)
    base = isolation.isolated_kimi_code_home(real, instance="coder")
    call = base.parent / f"{base.name}-call-deadbeef"
    call.mkdir(parents=True)
    isolation._link_dir(base / "credentials", call / "credentials")
    shutil.rmtree(call, ignore_errors=True)
    assert not call.exists()
    assert (real / "credentials" / "kimi-code.json").exists(), "실홈 크레덴셜이 삭제됐다"


def test_link_dir_is_idempotent(tmp_path):
    """같은 대상으로 다시 걸어도 깨지지 않는다(호출마다 불린다)."""
    src = tmp_path / "s"; src.mkdir()
    (src / "f").write_text("v")
    dst = tmp_path / "d"
    for _ in range(3):
        isolation._link_dir(src, dst)
    assert dst.is_symlink() and (dst / "f").read_text() == "v"


def test_link_dir_replaces_a_stale_copy(tmp_path):
    """예전 실행이 남긴 **실제 디렉터리 사본**이 있으면 링크로 갈아끼운다."""
    src = tmp_path / "s"; src.mkdir(); (src / "f").write_text("new")
    dst = tmp_path / "d"; dst.mkdir(); (dst / "f").write_text("stale")
    isolation._link_dir(src, dst)
    assert dst.is_symlink() and (dst / "f").read_text() == "new"


def test_kimi_adapter_does_not_copy_credentials():
    """어댑터가 크레덴셜을 다시 복사하면 갱신분이 호출 dir 과 함께 사라진다 — 소스로 잠근다."""
    src = Path(isolation.__file__).with_name("kimi_cli.py").read_text(encoding="utf-8")
    assert "_copy_dir_if" not in src, "크레덴셜 복사 부활"
    assert "_link_dir(base / \"credentials\"" in src


# ── codex(단일 파일 auth.json) — 같은 사고, 다른 모양 (2026-08-06) ──────
def _codex_real(tmp_path: Path) -> Path:
    real = tmp_path / "codex-real"
    real.mkdir(parents=True)
    (real / "auth.json").write_text(json.dumps({"tokens": {"refresh_token": "R1"}}))
    (real / "version.json").write_text("{}")
    return real


def test_codex_node_homes_share_one_auth_file(tmp_path, monkeypatch):
    """codex 는 크레덴셜이 파일 하나(`CODEX_HOME/auth.json`)라 디렉터리 링크가 안 통한다.
    복사하면 노드 안에서 갱신된 토큰이 그 사본에 갇히고, 다음 노드는 **소비된 refresh_token**
    을 든 옛 파일을 복사해 와서 즉사한다(2026-08-06 run_ca6eb5b42c78)."""
    monkeypatch.setattr(isolation, "cli_home_root", lambda: tmp_path / "cli")
    real = _codex_real(tmp_path)
    a = isolation.isolated_codex_home(real, instance="designer")
    b = isolation.isolated_codex_home(real, instance="design_critic")
    assert (a / "auth.json").is_symlink() and (b / "auth.json").is_symlink()
    # 한 노드에서 회전한 토큰이 다른 노드와 실홈에 즉시 보인다
    (a / "auth.json").write_text(json.dumps({"tokens": {"refresh_token": "R2"}}))
    assert json.loads((b / "auth.json").read_text())["tokens"]["refresh_token"] == "R2"
    assert json.loads((real / "auth.json").read_text())["tokens"]["refresh_token"] == "R2"
    # 크레덴셜이 아닌 파일은 종전대로 복사본이다(회전하지 않는 값)
    assert (a / "version.json").is_file() and not (a / "version.json").is_symlink()


def test_codex_self_heals_a_token_trapped_in_a_copy(tmp_path, monkeypatch):
    """CLI 가 temp+rename 으로 쓰면 링크가 실파일로 바뀐다 — 그 갱신분을 실홈으로 회수한다.
    회수하지 않으면 실홈이 영영 옛 토큰으로 남아 다음 노드가 계속 죽는다(실제로 그랬다)."""
    monkeypatch.setattr(isolation, "cli_home_root", lambda: tmp_path / "cli")
    real = _codex_real(tmp_path)
    d = isolation.isolated_codex_home(real, instance="verifier")
    trapped = d / "auth.json"
    trapped.unlink()                                   # 링크 제거 = rename 으로 갈아끼운 상황
    trapped.write_text(json.dumps({"tokens": {"refresh_token": "R_NEW"}}))
    os.utime(trapped, (9e9, 9e9))                      # 실홈보다 확실히 새것

    isolation.isolated_codex_home(real, instance="verifier")   # 다음 진입에서 자가 치유
    assert json.loads((real / "auth.json").read_text())["tokens"]["refresh_token"] == "R_NEW"
    assert (d / "auth.json").is_symlink()

    # 반대로 격리 사본이 더 오래됐으면 실홈을 덮어쓰지 않는다(옛 토큰 복원 금지)
    stale = isolation.isolated_codex_home(real, instance="other")
    stale_file = stale / "auth.json"
    stale_file.unlink()
    stale_file.write_text(json.dumps({"tokens": {"refresh_token": "R_OLD"}}))
    os.utime(stale_file, (1, 1))
    isolation.isolated_codex_home(real, instance="other")
    assert json.loads((real / "auth.json").read_text())["tokens"]["refresh_token"] == "R_NEW"


def test_codex_cleanup_never_deletes_real_auth(tmp_path, monkeypatch):
    monkeypatch.setattr(isolation, "cli_home_root", lambda: tmp_path / "cli")
    real = _codex_real(tmp_path)
    d = isolation.isolated_codex_home(real, instance="designer")
    shutil.rmtree(d, ignore_errors=True)
    assert (real / "auth.json").exists(), "실홈 크레덴셜이 삭제됐다"


# ── 심볼릭 링크 권한이 없는 Windows — junction 으로 건다 (A-21) ──────────────
_windows_only = pytest.mark.skipif(os.name != "nt", reason="junction 은 Windows 전용")


def _no_symlink_privilege(monkeypatch):
    def refuse(self, target, target_is_directory=False):
        raise OSError(22, "A required privilege is not held by the client", str(self), 1314)

    monkeypatch.setattr(Path, "symlink_to", refuse)


@_windows_only
def test_link_dir_falls_back_to_a_junction_without_symlink_privilege(tmp_path, monkeypatch):
    """개발자 모드가 꺼진 기계에서 kimi 격리가 매 호출 WinError 1314 로 죽지 않는다 — 복사가 아니라 junction."""
    _no_symlink_privilege(monkeypatch)
    src = tmp_path / "real-credentials"; src.mkdir(); (src / "kimi-code.json").write_text("T1")
    call = tmp_path / "call"
    dst = call / "credentials"
    for _ in range(3):                                   # 호출마다 불린다 — 두 번째부터는 그대로 둔다
        isolation._link_dir(src, dst)
    assert dst.is_junction() and not dst.is_symlink()
    (dst / "kimi-code.json").write_text("T2")            # 회전한 토큰이 실홈에 바로 쓰인다
    assert (src / "kimi-code.json").read_text() == "T2"
    shutil.rmtree(call, ignore_errors=True)              # 호출 dir 정리가 실홈을 지우지 않는다
    assert not call.exists() and (src / "kimi-code.json").read_text() == "T2"


@_windows_only
def test_link_dir_replaces_a_junction_that_points_elsewhere(tmp_path):
    import _winapi

    src = tmp_path / "s"; src.mkdir(); (src / "f").write_text("new")
    other = tmp_path / "other"; other.mkdir(); (other / "f").write_text("keep")
    dst = tmp_path / "d"
    _winapi.CreateJunction(str(other), str(dst))
    isolation._link_dir(src, dst)
    assert (dst / "f").read_text() == "new"
    assert (other / "f").read_text() == "keep"           # 옛 junction 의 대상은 건드리지 않는다


def test_kimi_call_home_is_removed_when_setup_fails(tmp_path, monkeypatch):
    """준비(링크)가 실패하면 호출별 홈이 finally 에 닿기 전이라 남았다 — 예외는 올리고 홈은 거둔다."""
    import asyncio

    from backend.executor.adapters import kimi_cli

    base = tmp_path / "kimi-code-home"
    (base / "credentials").mkdir(parents=True)
    monkeypatch.setattr(kimi_cli, "isolated_kimi_code_home", lambda **kw: base)

    def boom(src, dst):
        raise OSError(22, "A required privilege is not held by the client", str(dst), 1314)

    async def never(*a, **k):
        raise AssertionError("run_cli must not be reached")

    monkeypatch.setattr(kimi_cli, "_link_dir", boom)
    monkeypatch.setattr(kimi_cli, "run_cli", never)
    with pytest.raises(OSError):
        asyncio.run(kimi_cli.KimiCLIAdapter({"id": "kimi", "command": "kimi"}).call("Q", {"id": "n"}, tmp_path))
    assert not list(tmp_path.glob("kimi-code-home-call-*"))
