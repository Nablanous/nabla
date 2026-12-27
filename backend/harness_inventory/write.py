"""스위치(D693)의 쓰기 안전 — 에이전트 CLI 자기 설정 파일을 고치는 한 자리와, 벤더 명령을 띄우는 한 자리.

`MCP & plugins` 의 스위치가 가족 모듈의 `set_mcp` · `set_plugin` 을 거쳐 부른다. 파일은 그 CLI 의 공식 끄기 칸 하나만 바꾼다.

- **앞 파일.** 바꾸기 전 파일을 `<NABLA_ROOT>/backups/harness-config/<에이전트>/<UTC 시각>-<파일 이름>` 에 남긴다. 소유자만 읽고(0600),
  에이전트마다 새것 `MAX_BACKUPS` 개만 둔다. 설정 파일은 서버의 env 값 같은 비밀을 실을 수 있어 그 폴더는 git 이 무시한다(`/backups/`).
- **바꾸기.** 같은 폴더의 임시 파일에 쓰고 `os.replace` 로 바꾼다(`atomic_io`). 지금 파일의 권한 비트를 지킨다. 링크(심볼릭 링크 · 정션)와
  읽기 전용 파일은 고치지 않는다 - 교체가 링크를 보통 파일로 바꾸고, 읽기 전용이면 교체가 실패한다. 앞 파일을 남긴 뒤 다시 읽어 처음 읽은
  바이트와 다르면 새 내용에서 한 번 더 하고, 그래도 바뀌면 409 다. 그 마지막 대조 뒤에는 교체 하나만 온다 — 그 사이의 틈은 남아, CLI 가
  그 틈에 저장하면 그 저장이 진다. Nabla 안의 쓰기는 파일마다 잠근다(같은 홈을 나눠 쓰는 에이전트 둘).
- **JSON 값.** 다시 쓸 때 `1e400` 이 `Infinity` 로, 짝 없는 서로게이트가 UTF-8 오류로 바뀌므로 그런 값이 든 파일은 409 로 그대로 둔다.
- **JSON.** 평범한 객체만 받는다 — 주석(JSONC) · 중복 키 · NaN 이면 고치지 않는다(주석을 걷어 다시 쓰면 사람이 적은 주석이 사라진다).
  들여쓰기 · 줄 끝(LF · CRLF) · 끝 줄바꿈 · BOM 은 읽은 대로 둔다. 키 순서는 그대로다.
- **TOML · YAML.** 의존성에 형식을 지키는 편집기(tomlkit · ruamel)가 없다. 그래서 그 칸의 글자 하나만 고치거나 한 줄을 더하고, `tomllib` ·
  `yaml.safe_load` 로 읽은 새 문서가 그 칸 말고는 앞 문서와 같다는 것을 증명한다 — 증명이 안 되면 아무것도 쓰지 않는다. 주석은 다른 글자에 있어
  그대로 남는다.
- **명령.** 벤더 명령은 `Ctx.run`(문 `command_admission`, 그 에이전트의 환경, 빈 스크래치 폴더, 시간 한도)으로만 띄운다. argv 에 싣는
  이름은 안전한 글자만 받는다 — `.cmd` shim 은 cmd.exe 를 지나고, 앞자리 `-` 는 플래그로 읽힌다.
"""
from __future__ import annotations

import codecs
import copy
import json
import os
import re
import stat
import threading
import time
import tomllib
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, ContextManager, Iterator, Optional

from backend import atomic_io
from backend.harness_inventory.context import Ctx, InventoryError

MAX_BACKUPS = 20
MAX_BYTES = 4 * 1024 * 1024
_OWNER_ONLY = 0o600
_ARGV_NAME = re.compile(r"^[A-Za-z0-9_@][A-Za-z0-9_.:@/+-]{0,127}$")
_AGENT_FOLDER = re.compile(r"[^A-Za-z0-9_.-]")

_GUARD = threading.Lock()
_files: dict[str, threading.Lock] = {}


class SwitchError(Exception):
    """화면에 그대로 나가는 영어 한 줄과 HTTP 상태. 만드는 쪽이 이미 가린 글만 싣는다."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


#: 그 CLI 가 그 파일을 쓸 때 잡는 잠금 - 부를 때마다 새로 잡는 맥락 관리자를 낸다(Prime Agent 의 `settings.json.lock`)
Guard = Optional[Callable[[], ContextManager[None]]]


@dataclass(frozen=True)
class Edited:
    """한 번의 파일 편집 — 확인이 실패하면 `restore` 가 이것으로 되돌린다. `before` 가 None 이면 새로 만든 파일이다.
    편집과 되돌리기가 같은 `guard` 안에서 돈다."""

    path: Path
    before: Optional[bytes]
    after: bytes
    backup: Optional[Path]
    guard: Guard = None


# ── 파일 ─────────────────────────────────────────────────────────────────────

@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    with _GUARD:
        lock = _files.setdefault(os.path.normcase(os.path.abspath(path)), threading.Lock())
    if not lock.acquire(timeout=30):
        raise SwitchError(409, "Another change to this file is still running. Try again")
    try:
        yield
    finally:
        lock.release()


_LINK_TAGS = frozenset(getattr(stat, name) for name in ("IO_REPARSE_TAG_SYMLINK", "IO_REPARSE_TAG_MOUNT_POINT") if hasattr(stat, name))


def _is_link(path: Path) -> bool:
    """마지막 이름이 심볼릭 링크이거나 Windows 정션이다 - `os.replace` 가 링크 자리에 보통 파일을 놓아 링크를 끊는다."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) in _LINK_TAGS


def _read(path: Path) -> Optional[bytes]:
    try:
        if _is_link(path):
            raise SwitchError(409, "This file is a link. Change it where it points.")
        if not path.exists():
            return None
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            raise SwitchError(409, f"Nabla can't safely edit {path.name}")
        if path.stat().st_nlink > 1:
            # 하드 링크 - `os.replace` 가 이 이름에만 새 파일을 놓아 다른 이름은 옛 내용으로 남는다(심볼릭 링크와 같은 갈라짐)
            raise SwitchError(409, "This file has another name (a hard link). Change it with its own tool.")
        return path.read_bytes()
    except OSError:
        raise SwitchError(409, f"Nabla couldn't read {path.name}") from None


def _mode(path: Path) -> int:
    try:
        return stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return _OWNER_ONLY


def _backup(agent_id: str, path: Path, data: bytes) -> Path:
    from backend import storage

    folder = storage.root() / "backups" / "harness-config" / (_AGENT_FOLDER.sub("_", agent_id) or "agent")
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc)
    target = folder / f"{stamp:%Y%m%dT%H%M%S%fZ}-{path.name}"
    while target.exists():      # Windows 시계는 몇 ms 마다 움직인다 - 같은 이름이면 1 µs 씩 민다(이름순이 곧 시간순이다)
        stamp += timedelta(microseconds=1)
        target = folder / f"{stamp:%Y%m%dT%H%M%S%fZ}-{path.name}"
    atomic_io.write_bytes(target, data, mode=_OWNER_ONLY)
    for old in sorted(p for p in folder.iterdir() if p.is_file())[:-MAX_BACKUPS]:
        try:
            atomic_io.unlink(old)
        except OSError:
            pass        # 지우지 못한 앞 파일은 다음 쓰기가 다시 지운다
    return target


def _plan(ctx: Ctx, path: Path, transform: Callable[[Optional[bytes]], Optional[bytes]]) -> tuple[Optional[bytes], Optional[bytes]]:
    """(지금 바이트, 새 바이트). 바꿀 것이 없으면 새 바이트가 None 이다. 고칠 수 없으면 `SwitchError`."""
    before = _read(path)
    after = transform(before)
    if after is None or after == before:
        return before, None
    if before is not None and not os.access(path, os.W_OK):
        raise SwitchError(409, f"{ctx.label(path)} is read-only, so Nabla won't change it")
    return before, after


def edit(ctx: Ctx, path: Path, transform: Callable[[Optional[bytes]], Optional[bytes]], *,
         dry_run: bool = False, guard: Guard = None) -> Optional[Edited]:
    """`transform(지금 바이트 또는 None) -> 새 바이트` 를 적용한다. `transform` 이 None 이나 같은 바이트를 내면 바꾼 것이 없어 None 이다.
    거절은 `transform` 이 `SwitchError` 로 낸다. `dry_run` 은 같은 읽기 · 변환 · 거절만 하고 아무것도 쓰지 않는다(목록이 그 줄의 스위치를
    미리 끄려고 부른다). `guard` 는 편집 내내 잡는 그 CLI 의 잠금이고, `restore` 도 같은 잠금을 잡는다."""
    if dry_run:
        _plan(ctx, path, transform)
        return None
    with guard() if guard else nullcontext(), _file_lock(path):
        for _ in range(2):
            before, after = _plan(ctx, path, transform)
            if after is None:
                return None
            backup = _backup(ctx.agent_id, path, before) if before is not None else None
            mode = _mode(path) if before is not None else _OWNER_ONLY
            if _read(path) != before:       # 마지막 대조 - 그 뒤에는 교체 하나만 온다
                continue
            atomic_io.write_bytes(path, after, mode=mode)
            return Edited(path, before, after, backup, guard)
    raise SwitchError(409, f"{ctx.label(path)} kept changing while Nabla edited it. Try again")


def restore(edited: Edited) -> bool:
    """편집을 되돌린다. 그 사이 누가 파일을 또 바꿨거나(지금 바이트가 Nabla 가 쓴 것이 아니면) 그 CLI 가 잠금을 쥐고 있으면 덮지 않고 False 다."""
    try:
        with edited.guard() if edited.guard else nullcontext(), _file_lock(edited.path):
            if _read(edited.path) != edited.after:
                return False
            if edited.before is None:
                atomic_io.unlink(edited.path, missing_ok=True)
            else:
                atomic_io.write_bytes(edited.path, edited.before, mode=_mode(edited.path))
    except SwitchError:
        return False
    return True


#: `proper-lockfile` 4.1.2 의 기본 `stale`(10000 ms) - prime-agent 0.9.6 의 `settings-manager.js` 는 `lockSync(path, {realpath: false,
#: onCompromised})` 로 기본값을 쓴다. 잠금을 쥔 쪽은 `stale / 2` 마다 폴더의 mtime 을 새로 하고, 남은 쪽은 mtime 이 그보다 낡으면 그 폴더를
#: 지우고 한 번 더 잡는다(`lib/lockfile.js` 의 `isLockStale` · `acquireLock`)
PROPER_LOCKFILE_STALE = 10.0


@contextmanager
def lock_dir(ctx: Ctx, lock: Path, busy: str) -> Iterator[None]:
    """`proper-lockfile` 과 같은 잠금 — 폴더 하나를 원자적으로 만든다. 이미 있고 mtime 이 `PROPER_LOCKFILE_STALE` 안이면 다른 쓰기가
    도는 중이라 `busy` 로 409 다. 그보다 낡았으면 죽은 쓰기가 남긴 것이라 proper-lockfile 처럼 지우고 한 번 더 잡는다."""
    def take() -> bool:
        try:
            lock.mkdir()
            return True
        except FileExistsError:
            return False
        except OSError:
            raise SwitchError(409, f"Nabla couldn't lock {ctx.label(lock)}") from None

    if not take():
        try:
            if lock.stat().st_mtime >= time.time() - PROPER_LOCKFILE_STALE:
                raise SwitchError(409, busy)
            lock.rmdir()
        except FileNotFoundError:
            pass                            # 그 사이 풀렸다
        except OSError:
            raise SwitchError(409, busy) from None
        if not take():                      # proper-lockfile 처럼 두 번째는 낡음을 보지 않는다
            raise SwitchError(409, busy)
    try:
        yield
    finally:
        try:
            lock.rmdir()
        except OSError:
            pass


# ── JSON ─────────────────────────────────────────────────────────────────────

def _strict(pairs: list) -> dict:
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _no_constant(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant {name}")


def load_json(ctx: Ctx, path: Path, raw: Optional[bytes]) -> dict:
    """평범한 JSON 객체만. 비었거나 없으면 {}. 아니면 `SwitchError`."""
    if raw is None:
        return {}
    try:
        text = raw.decode("utf-8-sig")
        doc = json.loads(text, object_pairs_hook=_strict, parse_constant=_no_constant) if text.strip() else {}
    except ValueError:
        raise SwitchError(409, f"{ctx.label(path)} has comments or isn't plain JSON, so Nabla won't rewrite it") from None
    if not isinstance(doc, dict):
        raise SwitchError(409, f"{ctx.label(path)} isn't a JSON object, so Nabla won't rewrite it")
    return doc


def _dump_json(doc: dict, raw: Optional[bytes]) -> bytes:
    text = raw.decode("utf-8-sig") if raw else ""
    newline = "\r\n" if "\r\n" in text else "\n"
    body = text.rstrip("\r\n")
    if "\n" in body:
        m = re.search(r"\n([ \t]+)\S", body)
        indent: Any = (m[1] if "\t" in m[1] else len(m[1])) if m else 2
        out = json.dumps(doc, ensure_ascii=False, allow_nan=False, indent=indent)
    elif body:
        compact = not re.search(r'[,:] ', body)
        out = json.dumps(doc, ensure_ascii=False, allow_nan=False, separators=(",", ":") if compact else None)
    else:
        out = json.dumps(doc, ensure_ascii=False, allow_nan=False, indent=2)
    if newline != "\n":
        out = out.replace("\n", newline)
    if not text or text.endswith("\n"):
        out += newline
    bom = codecs.BOM_UTF8 if raw and raw.startswith(codecs.BOM_UTF8) else b""
    return bom + out.encode("utf-8")


def edit_json(ctx: Ctx, path: Path, change: Callable[[dict], None], *, guard: Guard = None) -> Optional[Edited]:
    """JSON 객체 하나를 읽어 `change(doc)` 로 그 자리에서 고친다. 거절은 `change` 가 `SwitchError` 로 낸다."""
    def transform(raw: Optional[bytes]) -> Optional[bytes]:
        doc = load_json(ctx, path, raw)
        snapshot = copy.deepcopy(doc)
        change(doc)
        if doc == snapshot:
            return None
        try:
            return _dump_json(doc, raw)
        except (ValueError, UnicodeEncodeError):     # 1e400 은 Infinity 로, 짝 없는 서로게이트는 UTF-8 로 쓸 수 없다
            raise SwitchError(409, f"{ctx.label(path)} has a value Nabla can't write back exactly, so it changed nothing") from None

    return edit(ctx, path, transform, guard=guard)


def read_json(ctx: Ctx, path: Path) -> Optional[dict]:
    """읽기만 — 쓰기와 같은 엄격한 규칙(평범한 JSON 객체). 없으면 None."""
    raw = _read(path)
    return None if raw is None else load_json(ctx, path, raw)


def set_field(ctx: Ctx, path: Path, keys: tuple[str, ...], field: str, value: Any, *, guard: Guard = None) -> Optional[Edited]:
    """`doc[keys…][field] = value` 하나. 그 항목이 파일에 없으면 409 다(새 항목을 만들지 않는다)."""
    return edit_json(ctx, path, lambda doc: entry(ctx, path, doc, *keys).__setitem__(field, value), guard=guard)


def entry(ctx: Ctx, path: Path, doc: dict, *keys: str) -> dict:
    """`doc[k1][k2]…` 의 객체. 없거나 객체가 아니면 그 파일에 그 항목이 없다는 409 다."""
    node: Any = doc
    for key in keys:
        node = node.get(key) if isinstance(node, dict) else None
    if not isinstance(node, dict):
        raise SwitchError(409, f"{ctx.label(path)} has no entry for {keys[-1]}, so Nabla can't switch it there")
    return node


# ── TOML ─────────────────────────────────────────────────────────────────────

_HEADER = re.compile(r"^\s*\[(?!\[)(?P<key>[^\[\]]+)\]\s*(?:#.*)?$")
_ANY_HEADER = re.compile(r"^\s*\[")


def _header_path(key: str) -> Optional[tuple[str, ...]]:
    """`[a."b c"]` 의 키 경로 — 머리 하나를 tomllib 으로 읽어 푼다(따옴표 · 점 규칙을 다시 짜지 않는다)."""
    try:
        node = tomllib.loads(f"[{key}]\n")
    except tomllib.TOMLDecodeError:
        return None
    path: list[str] = []
    while isinstance(node, dict) and len(node) == 1:
        (name, node), = node.items()
        path.append(name)
    return tuple(path) if node == {} else None


def _quoted(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name)


def toml_set_bool(text: str, table: tuple[str, ...], key: str, value: bool, *, create: bool) -> Optional[str]:
    """`[table]` 의 `key = <bool>` 한 줄을 고치거나 더한 글. 표 머리가 없으면 `create` 일 때 끝에 표를 더하고, 아니면 None(고칠 수 없다)."""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    word = "true" if value else "false"
    start = next((i for i, line in enumerate(lines) if (m := _HEADER.match(line.rstrip("\r\n"))) and _header_path(m["key"]) == table), None)
    if start is None:
        if not create:
            return None
        tail = "" if not text or text.endswith(("\n", "\r\n")) else newline
        return f"{text}{tail}{newline if text.strip() else ''}[{'.'.join(_quoted(p) for p in table)}]{newline}{key} = {word}{newline}"
    end = next((i for i in range(start + 1, len(lines)) if _ANY_HEADER.match(lines[i])), len(lines))
    pattern = re.compile(rf"^(?P<lead>\s*{re.escape(key)}\s*=\s*)(?:true|false)(?P<rest>\s*(?:#.*)?(?:\r?\n)?)$")
    for i in range(start + 1, end):
        m = pattern.match(lines[i])
        if m:
            lines[i] = f"{m['lead']}{word}{m['rest']}"
            return "".join(lines)
    last = start
    for i in range(start + 1, end):
        if lines[i].strip() and not lines[i].lstrip().startswith("#"):
            last = i
    if not lines[last].endswith(("\n", "\r\n")):
        lines[last] += newline
    lines.insert(last + 1, f"{key} = {word}{newline}")
    return "".join(lines)


def _expected(before: Any, keys: tuple[str, ...], key: str, value: bool, *, create: bool) -> Optional[dict]:
    """앞 문서에서 `keys…[key]` 하나만 `value` 로 바꾼 문서 - 한 줄 편집의 증명이 새 글을 읽은 문서와 맞춰 본다. 그 자리가 매핑이 아니면 None."""
    expected = copy.deepcopy(before)
    node = expected
    for part in keys:
        if not isinstance(node, dict):
            return None
        node = node.setdefault(part, {}) if create else node.get(part)
    if not isinstance(node, dict):
        return None
    node[key] = value
    return expected


def edit_toml_bool(ctx: Ctx, path: Path, table: tuple[str, ...], key: str, value: bool, *, create: bool = False,
                   dry_run: bool = False) -> Optional[Edited]:
    """TOML 의 칸 하나를 한 줄로 바꾸고, 새 문서가 그 칸 말고는 앞 문서와 같다는 것을 `tomllib` 으로 증명한 뒤에만 쓴다."""
    refused = SwitchError(409, f"Nabla can't safely edit {ctx.label(path)}, so it changed nothing")

    def transform(raw: Optional[bytes]) -> bytes:
        if raw is None:
            raise SwitchError(409, f"{ctx.label(path)} doesn't exist")
        try:
            text = raw.decode("utf-8")
            before = tomllib.loads(text)
        except (UnicodeDecodeError, tomllib.TOMLDecodeError):
            raise SwitchError(409, f"{ctx.label(path)} isn't valid TOML, so Nabla won't rewrite it") from None
        new = toml_set_bool(text, table, key, value, create=create)
        expected = _expected(before, table, key, value, create=True)
        if new is None or expected is None:
            raise refused
        try:
            if tomllib.loads(new) != expected:
                raise refused
        except tomllib.TOMLDecodeError:
            raise refused from None
        return raw if new == text else new.encode("utf-8")

    return edit(ctx, path, transform, dry_run=dry_run)


def toml_table(ctx: Ctx, path: Path, *keys: str) -> Optional[dict]:
    """읽기만 — `keys` 의 표. 파일이 없거나 그 표가 없으면 None, 못 읽으면 `InventoryError`."""
    text = ctx.read_text(path)
    if text is None:
        return None
    try:
        node: Any = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        raise InventoryError(f"{ctx.label(path)} isn't valid TOML") from None
    for key in keys:
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else None


# ── YAML ─────────────────────────────────────────────────────────────────────

def _yaml_child(node: Any, name: str) -> Any:
    """매핑 노드에서 `name` 키의 값 노드. 같은 키가 여럿이면 `safe_load` 처럼 마지막 것이다."""
    import yaml

    if not isinstance(node, yaml.MappingNode):
        return None
    found = [v for k, v in node.value if isinstance(k, yaml.ScalarNode) and k.value == name]
    return found[-1] if found else None


def yaml_set_bool(text: str, keys: tuple[str, ...], key: str, value: bool) -> Optional[str]:
    """`keys` 의 블록 매핑에서 `key` 의 값 글자만 바꾸거나, 없으면 그 매핑 첫 키 앞에 `key: <bool>` 한 줄을 더한 글.

    자리는 PyYAML 의 노드 표지(`start_mark` · `end_mark`)로 찾는다 - 들여쓰기 · 따옴표 규칙을 다시 짜지 않는다. 흐름 꼴(`{…}`)이나
    찾지 못한 자리는 None(고칠 수 없다)."""
    import yaml

    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError:
        return None
    for part in keys:
        node = _yaml_child(node, part)
    if not isinstance(node, yaml.MappingNode) or node.flow_style or not node.value:
        return None
    word = "true" if value else "false"
    current = _yaml_child(node, key)
    if current is not None:
        if not isinstance(current, yaml.ScalarNode):
            return None
        return text[:current.start_mark.index] + word + text[current.end_mark.index:]
    first = node.value[0][0]
    start = text.rfind("\n", 0, first.start_mark.index) + 1
    lead = text[start:first.start_mark.index]
    if lead.strip(" "):
        return None         # 첫 키가 줄머리에 있지 않다(같은 줄에 다른 노드가 있다)
    newline = "\r\n" if "\r\n" in text else "\n"
    return f"{text[:start]}{lead}{key}: {word}{newline}{text[start:]}"


def edit_yaml_bool(ctx: Ctx, path: Path, keys: tuple[str, ...], key: str, value: bool, *,
                   dry_run: bool = False) -> Optional[Edited]:
    """YAML 의 칸 하나를 한 자리로 바꾸고, 새 문서가 그 칸 말고는 앞 문서와 같다는 것을 `yaml.safe_load` 로 증명한 뒤에만 쓴다.
    주석은 다른 글자에 있어 그대로 남는다(벤더 명령은 파일을 주석 없이 다시 쓴다 - Hermes)."""
    import yaml

    refused = SwitchError(409, f"Nabla can't safely edit {ctx.label(path)}, so it changed nothing")

    def transform(raw: Optional[bytes]) -> bytes:
        if raw is None:
            raise SwitchError(409, f"{ctx.label(path)} doesn't exist")
        try:
            bom = codecs.BOM_UTF8 if raw.startswith(codecs.BOM_UTF8) else b""
            body = raw[len(bom):].decode("utf-8")
            before = yaml.safe_load(body)
        except (UnicodeDecodeError, yaml.YAMLError):
            raise SwitchError(409, f"{ctx.label(path)} isn't valid YAML, so Nabla won't rewrite it") from None
        # 별칭(`*a`)이 있으면 앵커가 붙은 한 자리를 고쳐도 별칭마다 같이 바뀐다 - `safe_load` 의 비교는 공유된 참조를 같이 바꿔 이것을 못 잡는다
        if any(isinstance(event, yaml.AliasEvent) for event in yaml.parse(body)):
            raise SwitchError(409, f"{ctx.label(path)} uses YAML aliases, so one change could switch several entries. "
                                   "Nabla changed nothing.")
        new = yaml_set_bool(body, keys, key, value)
        expected = _expected(before, keys, key, value, create=False)
        if new is None or expected is None:
            raise refused
        try:
            if yaml.safe_load(new) != expected:
                raise refused
        except yaml.YAMLError:
            raise refused from None
        return raw if new == body else bom + new.encode("utf-8")

    return edit(ctx, path, transform, dry_run=dry_run)


# ── 명령 ─────────────────────────────────────────────────────────────────────

def name_refusal(name: str) -> Optional[str]:
    """명령 줄에 실을 수 없는 이름이면 그 까닭."""
    return None if _ARGV_NAME.match(name) else "Nabla won't put this name on a command line"


def run(ctx: Ctx, *args: str, names: tuple[str, ...], timeout: float = 60.0,
        extra_env: Optional[dict[str, Optional[str]]] = None) -> None:
    """벤더 명령 하나. `names` 는 argv 에 실은 항목 이름이다 — 안전한 글자만 받는다. 실패는 가린 이유의 502 다."""
    for name in names:
        why = name_refusal(name)
        if why:
            raise SwitchError(409, why)
    try:
        ctx.run(*args, timeout=timeout, extra_env=extra_env)
    except InventoryError as e:
        raise SwitchError(502, str(e)) from None
