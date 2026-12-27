"""검증 기준선 전용 HMAC 키. 저장소 밖에는 서명만 돌려준다."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import stat
from pathlib import Path

from backend import app_secrets, atomic_io, hostpath, private_paths

_SERVICE = "nabla.verification_baseline.hmac"
KEY_DIR = "verification-baseline-keys"


class KeyUnavailable(RuntimeError):
    """저장소 예외에서 경로나 열쇠가 밖으로 새지 않도록 한다."""


def _private_key(path: Path, *, create: bool) -> bytes:
    # ACL 을 상속하는 임시 파일도 생성 시점부터 전용 폴더 안에만 둔다.
    if not path.exists() and create:
        private_paths.private_directory(path.parent)
        atomic_io.write_bytes(path, secrets.token_bytes(32), mode=0o600, create_only=True)
        if os.name == "nt":
            private_paths.private_directory(path.parent)
    for item in (path.parent, path):
        if hostpath._is_link(item) or not hostpath._owned_by_me(item):
            raise KeyUnavailable
        private_paths.check_private(item)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != 32:
        raise KeyUnavailable
    with path.open("rb") as handle:
        if not os.path.samestat(info, os.fstat(handle.fileno())):
            raise KeyUnavailable
        key = handle.read(33)
    if len(key) != 32:
        raise KeyUnavailable
    return key


def _load(root: Path, scope: str, *, create: bool) -> bytes:
    user = f"v2:{scope}"
    try:
        backend = app_secrets._load_backend()
        stored = backend.get_password(_SERVICE, user)
    except Exception:  # 키링이 없는 서버에서도 전용 파일로 재시작을 견딘다.
        backend = stored = None
    if stored is not None:
        if not isinstance(stored, str) or not re.fullmatch(r"[0-9a-f]{64}", stored):
            raise KeyUnavailable
        return bytes.fromhex(stored)

    path = root / "config" / KEY_DIR / "signing.key"
    # 처음에 파일을 쓴 설치본은 나중에 키링이 생겨도 같은 키를 쓴다.
    if not create or path.exists():
        return _private_key(path, create=False)
    if backend is not None:
        key = secrets.token_bytes(32)
        try:
            backend.set_password(_SERVICE, user, key.hex())
        except Exception:
            pass
        else:
            if backend.get_password(_SERVICE, user) != key.hex():
                raise KeyUnavailable
            return key
    return _private_key(path, create=True)


def mac(root: Path, payload: bytes, *, create: bool = False) -> str:
    """새 고정·요청에서만 키를 발급한다. 검증 중 키가 없거나 손상돼도 재발급하지 않는다."""
    try:
        root = Path(root).resolve()
        config = root / "config"
        if config.is_symlink() or (config.exists() and hostpath._is_link(config)):
            raise KeyUnavailable
        scope = app_secrets.root_id(root)
        if create:
            # 여러 프로세스가 동시에 최초 서명해도 키링과 파일 중 한 곳에만 발급한다.
            with app_secrets.lock("verification-baseline", root=root):
                key = _load(root, scope, create=True)
        else:
            key = _load(root, scope, create=False)
        return hmac.new(key, scope.encode("ascii") + b"\0" + payload, hashlib.sha256).hexdigest()
    except Exception:
        raise KeyUnavailable("Verification signing key unavailable. Restore private storage and retry.") from None
