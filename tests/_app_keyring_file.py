"""파일로 상태를 나누는 가짜 OS 키링(MK5 시험) - 시험 프로세스와 그것이 띄운 다리가 같은 키링을 본다.

실제 키링이 아니다. `tests/conftest.py` 의 `_HermeticKeyring` 은 메모리라 프로세스를 넘지 못하므로, 프로세스를 넘는 경합 시험(`test_app_bridge_processes.py`)
만 이것을 쓴다. 읽기 · 쓰기 · 지우기는 파일 잠금 하나 안에서 통째로 읽고 원자적으로 다시 쓴다 - 서로 다른 에이전트의 쓰기가 한 파일에서 서로를 덮지 않는다.
`app_secrets` 가 부르는 면(`get_password` · `set_password` · `delete_password`)만 흉내 낸다.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from backend import filelock


class FileKeyring:
    hermetic = True

    def __init__(self, path) -> None:
        self.path = Path(path)

    def _lock(self):
        return filelock.exclusive(self.path.with_suffix(".lock"))

    def _read(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def _write(self, data: dict) -> None:
        tmp = self.path.with_suffix(f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.path)

    def get_password(self, service, username):
        with self._lock():
            found = self._read().get(service.lower())
        return found[1] if found and (not username or found[0] == username) else None

    def set_password(self, service, username, password):
        if not isinstance(password, str):
            raise TypeError("the password must be a str")
        with self._lock():
            data = self._read()
            data[service.lower()] = [username, password]
            self._write(data)

    def delete_password(self, service, username):
        from keyring.errors import PasswordDeleteError

        with self._lock():
            data = self._read()
            found = data.get(service.lower())
            if not found or found[0] != username:
                raise PasswordDeleteError(service)
            del data[service.lower()]
            self._write(data)

    def targets(self, contains: str = "nabla") -> list[str]:
        with self._lock():
            return sorted(t for t in self._read() if contains in t)


def install(app_secrets_module, keyring: FileKeyring) -> None:
    """`app_secrets` 가 이 키링을 쓰게 한다(시험 봉인이 하는 것과 같은 자리 - `_load_backend`)."""
    def backend():
        return keyring

    backend._nabla_hermetic = True
    app_secrets_module._load_backend = backend
