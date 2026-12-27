"""원자적 파일 쓰기 — tmp + `os.replace`, Windows 공유 위반 재시도, tmp 정리, LF 고정.

감사 S-10·S-18(2026-09-25): Windows 에서 `os.replace` 는 대상 파일을 다른 핸들이 열고 있으면 PermissionError
(WinError 5·32)로 실패한다 — 파이썬 `open()` 은 FILE_SHARE_DELETE 없이 열기 때문에, 목록 조회가 run.json 을 읽는
그 몇 밀리초가 곧 실패 창이다(스크래치 재현). 재시도가 없어서 (1) 완주한 run 이 WS 결과로는 `failed` 가 됐고
(2) `nabla run --workspace --json` 이 stdout JSON 없이 exit 1 로 끝났으며(rocket-designer 는 성공을 실패로 읽는다)
(3) `.tmp` 가 run 폴더에 남았다. 같은 헬퍼가 storage·roster·sessions·platform_api·aa_bench 에 여러 벌이었다.

규칙 셋. tmp 이름은 작성자별 유일(pid+uuid — 고정 이름이면 동시 쓰기가 서로의 tmp 를 가로챈다), 개행은 LF 고정
(`newline="\\n"` — Windows 기본은 CRLF 로 뒤집어 git 추적 파일 전량이 바뀐다, AGENTS.md 「코드 규칙」), 실패하면 tmp 를
지운다.

지우기·옮기기도 같은 재시도를 지난다(`unlink`·`rename`·`rmtree`) — 프런트 e2e 에서 `DELETE /api/structures/…` 가 WinError 32 로
500 이 났다. 재시도 뒤에도 쥐여 있으면 `FileBusy`(PermissionError 의 하위라 기존 `except PermissionError/OSError` 는 그대로
잡는다)이고, API 는 그것을 500 이 아니라 409 와 이유 문구로 답한다(`main` 의 예외 처리기).
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional, TypeVar

# 재시도 상한(초). 읽는 쪽은 수 밀리초 열고 닫는다 — 2초면 백신·색인기의 짧은 점유까지 넘는다.
RETRY_SECONDS = 2.0

T = TypeVar("T")


class FileBusy(PermissionError):
    """재시도(`RETRY_SECONDS`) 뒤에도 다른 프로세스가 파일을 쥐고 있다(Windows 공유 위반) — 서버의 잘못이 아니라 잠깐의 충돌이다."""


def _retrying(op: Callable[..., T], *args: Any) -> T:
    """Windows 의 PermissionError 를 짧은 백오프로 다시 시도한다 — 끝내 안 되면 `FileBusy`. 그 밖의 OS 는 한 번이다
    (POSIX 의 PermissionError 는 공유 위반이 아니라 진짜 권한 문제다)."""
    deadline = time.monotonic() + RETRY_SECONDS
    delay = 0.01
    while True:
        try:
            return op(*args)
        except FileBusy:
            raise
        except PermissionError as e:
            if os.name != "nt":
                raise
            if time.monotonic() >= deadline:
                raise FileBusy(e.errno, e.strerror, e.filename) from e
            time.sleep(delay)
            delay = min(delay * 2, 0.2)


def replace(tmp: Path, dst: Path) -> None:
    """`os.replace` — Windows 의 PermissionError 는 짧은 백오프로 다시 시도한다. 그 밖의 OS 는 한 번이다."""
    _retrying(os.replace, tmp, dst)


def unlink(path: Path, *, missing_ok: bool = False) -> None:
    """파일 지우기 — `replace` 와 같은 재시도. 없으면 FileNotFoundError(`missing_ok` 면 조용히)."""
    try:
        _retrying(os.unlink, path)
    except FileNotFoundError:
        if not missing_ok:
            raise


def rename(src: Path, dst: Path) -> None:
    """이름 바꾸기 — 같은 재시도. Windows 는 안의 파일을 누가 열고 있으면 폴더 이름도 못 바꾼다(WinError 5) — 그래서 폴더를
    지우기 전에 먼저 옮기면 '반쯤 지워진 폴더' 대신 '아무것도 안 지워짐' 이 된다(`storage.delete_run`)."""
    _retrying(os.rename, src, dst)


def rmtree(path: Path) -> None:
    """폴더 통째로 지우기 — 같은 재시도(매번 남은 것부터 다시). 루트가 없으면 FileNotFoundError."""
    _retrying(shutil.rmtree, path)


def write_bytes(path: Path, data: bytes, *, mode: int | None = None, create_only: bool = False) -> None:
    """바이트 그대로 — 해시로 대조하는 파일(설치본 씨앗, D147)은 개행 하나도 바뀌면 안 된다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        # 비밀 파일은 tmp 생성 순간부터 제한한다. Windows 는 사용자 폴더의 ACL 을 상속한다.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode if mode is not None else 0o666)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        if mode is not None and os.name != "nt":
            tmp.chmod(mode)
        if create_only:
            # 완성된 tmp를 기존 이름을 바꾸지 않고 공개한다.
            _retrying(os.link, tmp, path)
        else:
            replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                if os.name == "nt" and mode is not None and not mode & stat.S_IWRITE:
                    tmp.chmod(stat.S_IREAD | stat.S_IWRITE)     # 읽기 전용으로 만든 tmp 는 Windows 가 지우지 못한다
                tmp.unlink()
            except OSError:
                pass


#: 서버가 이보다 적게 남으면 적지 못한다고 답한다 - 로그인 문서 하나와 데이터베이스의 여유 몫보다 넉넉한 값이다
STORE_ROOM = 64 * 1024 * 1024


def can_store(folder: Path, *, room: int = STORE_ROOM) -> bool:
    """그 폴더에 적을 수 있는가 — 남은 자리가 `room` 바이트보다 적거나 작은 파일 하나를 적지 못하면 거짓이다.

    서버의 건강 확인이 부른다. 2026-12-27 에 원격 MCP 서버의 디스크가 차서 아무도 로그인을 갱신하지 못했는데 건강 확인은 200 이었다.
    답이 거짓이어도 아무것도 막지 않는다 — 자리가 적은 개인 PC 의 앱은 그대로 뜬다."""
    try:
        if shutil.disk_usage(folder).free < room:
            return False
        probe = Path(folder) / f".can-store.{os.getpid()}.{uuid.uuid4().hex[:6]}"
        write_bytes(probe, b"1")
        unlink(probe, missing_ok=True)
        return True
    except OSError:
        return False


def read_text(path: Path, *, encoding: str = "utf-8") -> str:
    """텍스트 읽기 — Windows 에서 동시 `os.replace` 와 겹쳐 나는 짧은 PermissionError 를 흡수한다. Nabla 가 도는 동안 갈아 끼우는 파일은 이것으로 읽는다:
    그냥 읽으면 그 순간의 읽기가 500 이 되거나, 예외를 잡는 자리에서는 있는 것이 없는 것이 된다. 쓰는 쪽에서는 막을 수 없다 — 이름을 바꾸는 손잡이가 읽는 쪽을 막는다."""
    target = Path(path)
    return _retrying(lambda: target.read_text(encoding=encoding))


def read_bytes(path: Path) -> bytes:
    """바이트 읽기 — `read_text` 와 같은 재시도."""
    return _retrying(Path(path).read_bytes)


def write_text(path: Path, text: str, *, encoding: str = "utf-8", mode: int | None = None) -> None:
    # 개행을 바꾸지 않는다 — `newline="\n"` 으로 쓰던 것과 같은 바이트다(Windows 기본 CRLF 로 뒤집지 않는다)
    write_bytes(path, text.encode(encoding), mode=mode)


def keep_text(path: Path, text: str, *, mode: int | None = None) -> None:
    """그 글이 이미 있으면 건드리지 않고, 없거나 다르면 한 번에 바꿔 넣는다 — 도는 프로세스 여럿이 함께 읽는 파일의 자리."""
    if not Path(path).is_file() or read_text(path) != text:
        write_text(path, text, mode=mode)


def create_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """새 파일만 원자적으로 공개한다(LF). 경합의 패자는 FileExistsError, 기존 내용은 그대로다."""
    write_bytes(path, text.encode(encoding), create_only=True)


def json_bytes(obj: Any, *, indent: Optional[int] = 2, trailing_newline: bool = True) -> bytes:
    text = json.dumps(obj, ensure_ascii=False, indent=indent)
    return (text + ("\n" if trailing_newline else "")).encode("utf-8")


def write_json(path: Path, obj: Any, *, indent: Optional[int] = 2, trailing_newline: bool = True,
               mode: int | None = None, create_only: bool = False) -> None:
    data = json_bytes(obj, indent=indent, trailing_newline=trailing_newline)
    write_bytes(path, data, mode=mode, create_only=create_only)


def append_jsonl(path: Path, obj: Any, *, durable: bool = False, lock_timeout: Optional[float] = None) -> None:
    """감사 로그에 LF 한 줄을 덧붙인다. 기존 파일을 교체하거나 재작성하지 않는다.

    `durable=True` 는 "적었다" 가 디스크까지 갔다는 뜻이다(Nebula N1 design §6.5 · §4.3) — flush 뒤 `os.fsync` 를 하고, 쓰다 끊겨 개행 없이 끝난
    마지막 줄이 있으면 그 줄을 개행으로 닫은 뒤 이어 쓴다(안 그러면 새 줄이 끊긴 줄에 붙어 둘 다 못 읽는다). 쓰지 못하면 예외가 그대로 나간다 —
    비용 장부는 못 적은 요청을 보내지 않고, 원장은 그 단계를 진행하지 않는다. 기본(False)은 종전 그대로라 감사 로그의 동작이 바뀌지 않는다.
    """
    append_jsonl_many(path, (obj,), durable=durable, lock_timeout=lock_timeout)


def append_jsonl_bytes(path: Path, data: bytes, *, durable: bool = False, lock_timeout: Optional[float] = None) -> None:
    """이미 UTF-8 직렬화한 JSONL 바이트를 잠금·열기 한 번으로 덧붙인다."""
    from backend import filelock

    if not data:
        return
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_kwargs = {"timeout": lock_timeout} if lock_timeout is not None else {}
    with filelock.exclusive(path.with_suffix(path.suffix + ".lock"), **lock_kwargs):
        def append():
            with path.open("ab") as handle:
                if durable and os.fstat(handle.fileno()).st_size > 0:
                    with path.open("rb") as peek:
                        peek.seek(-1, os.SEEK_END)
                        if peek.read(1) != b"\n":
                            handle.write(b"\n")
                handle.write(data)
                handle.flush()
                if durable:
                    os.fsync(handle.fileno())
        _retrying(append)


class JsonlTail:
    """JSONL 파일 하나의 끝 — 줄을 여러 번에 나눠 적고 디스크에는 `sync` 로 한 번 내린다. 적은 줄은 바로 다른 핸들에 보인다. 끊긴 마지막 줄은 먼저 닫는다(`append_jsonl` 의 `durable` 과 같다).
    한 번 못 적은 끝에는 더 적지 않는다 — 무엇이 어디까지 갔는지 모른다. 잠금은 부르는 쪽이 이미 쥐고 있다."""

    def __init__(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = _retrying(path.open, "ab+")
        self._torn = False
        try:
            self.size = self._handle.seek(0, os.SEEK_END)       # 다음 줄이 시작하는 자리
            if self.size:
                self._handle.seek(-1, os.SEEK_END)
                self._torn = self._handle.read(1) != b"\n"
        except BaseException:
            self._handle.close()
            raise
        self._lost: Optional[OSError] = None

    def write(self, obj: Any) -> None:
        if self._lost is not None:
            raise OSError(self._lost.errno, f"an earlier line could not be written: {self._lost}")
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        if self._torn:
            data = b"\n" + data
        try:
            self._handle.write(data)
            self._handle.flush()
        except OSError as exc:
            self._lost = exc
            raise
        self._torn = False
        self.size += len(data)

    def sync(self) -> None:
        os.fsync(self._handle.fileno())

    def close(self) -> None:
        try:
            self._handle.close()
        except OSError:
            pass                    # 못 적은 줄을 닫으면서 다시 적으려다 난 것이다 — 그 줄의 주인은 이미 예외를 받았다


def append_jsonl_many(path: Path, objs: Any, *, durable: bool = False, lock_timeout: Optional[float] = None) -> None:
    """같은 JSONL 파일에 여러 줄을 잠금·열기 한 번으로 덧붙인다 — `append_jsonl` 의 묶음판."""
    lines = [json.dumps(obj, ensure_ascii=False) + "\n" for obj in objs]
    if not lines:
        return
    append_jsonl_bytes(path, "".join(lines).encode("utf-8"), durable=durable, lock_timeout=lock_timeout)
