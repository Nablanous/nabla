"""맥 앱의 묶음에 서명한다 - 서명하지 않은 앱의 zip 을 받아 서명한 앱의 zip 을 낸다(D832).

    python seal.py pack <앱 폴더> <서명 전.zip>
    python seal.py sign <서명 전.zip> <나갈.zip> --rcodesign <실행 파일> [--team <팀 ID> -- <rcodesign 에 넘길 열쇠의 인자>]
    python seal.py staple <공증한.zip> <나갈.zip> --rcodesign <실행 파일> [--feed <latest-mac.yml>]
    python seal.py check <나갈.zip> --team <팀 ID>

맥이 아닌 기계에서 돈다. 묶음 안의 링크와 실행 비트를 디스크에 풀지 않고 zip 의 항목으로만 다루므로 짓는 Linux 와 열쇠가 있는 Windows 가 같은 코드로 같은 결과를 낸다. Mach-O 하나하나의
서명은 `rcodesign`(apple-codesign)이 하고, 묶음의 봉인(`_CodeSignature/CodeResources`)과 순서는 여기서 정한다. 순서는 안에서 밖이다 - 바깥의 봉인이 안의 서명을 담는다. 실행 파일마다의 권한은
곁의 `entitlements.json` 에 있다.

1. `Contents/Resources` 의 낱개 코드(파이썬 · Node · 네이티브 모듈).
2. 묶음의 사슬. 서명이 Node 와 네이티브 모듈의 바이트를 바꾸므로 엔진 매니페스트의 해시를 다시 적고, 그 매니페스트의 sha256 을 app.asar 안의 package.json 에, app.asar 의 머리 해시를
   Info.plist 에 다시 적는다. 자리 수가 같은 16진수만 바꾼다. 서명 전의 사슬이 맞지 않으면 멈춘다.
3. 프레임워크, 도우미 앱, 앱.

팀 ID 를 주지 않으면 ad hoc 서명이다 - Apple 실리콘은 서명이 없는 코드를 아예 켜지 않는다. 그때는 라이브러리 검증을 끄는 권한을 실행 파일마다 더한다. 검증은 같은 팀의 라이브러리만 받는데 ad hoc
서명에는 팀이 없다. 진짜 서명에는 그 권한을 넣지 않는다.

`staple` 은 Apple 이 공증한 뒤의 일이다: 공증 표를 받아 묶음에 넣고, 달라진 zip 의 크기와 해시를 새 판을 알리는 파일에 다시 적는다. `check` 는 그 zip 이 사람에게 나가도 되는지
본다: 코드 하나하나가 우리 팀의 이름으로 서명됐고, 그 앱의 공증 표가 들었는가. 인증서의 사슬은 맥이 본다.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import plistlib
import re
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

EXECUTABLE = 2  # MH_EXECUTE
LC_CODE_SIGNATURE, LC_BUILD_VERSION, LC_VERSION_MIN = 0x1D, 0x32, 0x24
HARDENED, ENTITLEMENTS, CMS = 0x10000, 5, 0x10000  # CodeDirectory 의 깃발, 서명의 칸 둘(권한, 인증서로 한 서명)
TEAM = re.compile(r"[0-9A-Z]{10}")
LIBRARY_VALIDATION_OFF = "com.apple.security.cs.disable-library-validation"
STAMP = (2020, 1, 1, 0, 0, 0)  # 같은 입력이면 같은 바이트
ENGINE_MANIFEST = "Resources/engine/.nabla-engine.json"


class SealError(Exception):
    pass


@dataclass
class Entry:
    mode: int
    data: bytes = b""
    link: str | None = None


Tree = dict[str, Entry]


# ---- zip


def read_zip(path: Path) -> Tree:
    tree: Tree = {}
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            mode = info.external_attr >> 16
            if info.is_dir():
                continue
            if info.filename.startswith("/") or ".." in info.filename.split("/") or "\\" in info.filename:
                raise SealError(f"an entry leaves the archive: {info.filename}")
            data = archive.read(info)
            if stat.S_ISLNK(mode):
                tree[info.filename] = Entry(0o755, link=data.decode())
            else:
                tree[info.filename] = Entry(0o755 if mode & 0o111 else 0o644, data)
    return tree


def read_app(folder: Path) -> Tree:
    """디스크의 앱 묶음. 링크를 따라가지 않는다."""
    tree: Tree = {}
    for at, folders, files in os.walk(folder):
        for name in [*folders, *files]:
            path = Path(at, name)
            inside = path.relative_to(folder.parent).as_posix()
            if path.is_symlink():
                tree[inside] = Entry(0o755, link=os.readlink(path))
            elif path.is_file():
                tree[inside] = Entry(0o755 if path.stat().st_mode & 0o111 else 0o644, path.read_bytes())
    return tree


def write_zip(path: Path, tree: Tree, *, store: bool = False) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for name in sorted(tree):
            entry = tree[name]
            info = zipfile.ZipInfo(name, STAMP)
            info.create_system = 3
            kind = stat.S_IFREG if entry.link is None else stat.S_IFLNK
            info.external_attr = (kind | entry.mode) << 16
            info.compress_type = zipfile.ZIP_STORED if store or entry.link is not None else zipfile.ZIP_DEFLATED
            archive.writestr(info, entry.data if entry.link is None else entry.link.encode())


def only_app(tree: Tree) -> str:
    roots = {name.split("/")[0] for name in tree}
    if len(roots) != 1 or not next(iter(roots)).endswith(".app"):
        raise SealError(f"the archive must hold one app, found {sorted(roots)}")
    return next(iter(roots))


# ---- Mach-O


def slices(data: bytes) -> list[tuple[int, int]]:
    """64비트 Mach-O 의 자리와 크기 - 여러 아키텍처를 담은 파일이면 여럿, 코드가 아니면 빈 목록."""
    if data[:4] == b"\xcf\xfa\xed\xfe":
        return [(0, len(data))]
    if data[:4] == b"\xca\xfe\xba\xbe" and len(data) > 8:
        count = struct.unpack_from(">I", data, 4)[0]
        if 0 < count < 16:
            found = [struct.unpack_from(">IIIII", data, 8 + 20 * i)[2:4] for i in range(count)]
            if all(data[at : at + 4] == b"\xcf\xfa\xed\xfe" for at, _ in found):
                return found
    return []


def load_commands(data: bytes, at: int) -> Iterable[tuple[int, int]]:
    count = struct.unpack_from("<I", data, at + 16)[0]
    offset = at + 32
    for _ in range(count):
        command, size = struct.unpack_from("<II", data, offset)
        yield command, offset
        offset += size


def kind_of(data: bytes) -> int | None:
    found = slices(data)
    return struct.unpack_from("<I", data, found[0][0] + 12)[0] if found else None


def minimum_system(data: bytes) -> tuple[int, int]:
    worst = (0, 0)
    for at, _ in slices(data):
        for command, offset in load_commands(data, at):
            if command in (LC_BUILD_VERSION, LC_VERSION_MIN):
                raw = struct.unpack_from("<I", data, offset + (12 if command == LC_BUILD_VERSION else 8))[0]
                worst = max(worst, (raw >> 16, (raw >> 8) & 0xFF))
    return worst


def signatures(data: bytes) -> list[dict[int, bytes]]:
    """서명의 칸 번호 → 내용. 아키텍처마다 하나이고 순서는 파일 안의 순서다."""
    out = []
    for at, _ in slices(data):
        for command, offset in load_commands(data, at):
            if command != LC_CODE_SIGNATURE:
                continue
            start = at + struct.unpack_from("<I", data, offset + 8)[0]
            slots = {}
            for i in range(struct.unpack_from(">I", data, start + 8)[0]):
                slot, where = struct.unpack_from(">II", data, start + 12 + 8 * i)
                slots[slot] = data[start + where : start + where + struct.unpack_from(">I", data, start + where + 4)[0]]
            out.append(slots)
    return out


def directories(slots: dict[int, bytes]) -> list[bytes]:
    """sha256 으로 적은 CodeDirectory. 옛 macOS 를 위한 sha1 의 것은 보지 않는다."""
    return [blob for slot, blob in slots.items() if (slot == 0 or 0x1000 <= slot < 0x1005) and blob[37] == 2]


def team_of(blob: bytes) -> str | None:
    """CodeDirectory 가 적은 팀. ad hoc 서명에는 없다."""
    at = struct.unpack_from(">I", blob, 48)[0] if struct.unpack_from(">I", blob, 8)[0] >= 0x20200 else 0
    return blob[at : blob.index(b"\0", at)].decode("ascii", "replace") if at else None


def cdhashes(data: bytes) -> list[bytes]:
    """서명의 정체 - CodeDirectory 의 해시 앞 20바이트."""
    return [hashlib.sha256(blob).digest()[:20] for slots in signatures(data) for blob in directories(slots)]


def signing_gaps(data: bytes, entitlements: dict | None, info: bytes | None, resources: bytes | None) -> list[str]:
    """서명에 시킨 것이 정말 들어갔는가. rcodesign 은 못 알아들은 인자를 조용히 지나치고, 파일에 있던 권한은 남긴다."""
    found = [(slots, blob) for slots in signatures(data) for blob in directories(slots)]
    gaps = [] if found and len(found) == len(slices(data)) else ["no sha256 signature"]
    for slots, blob in found:
        flags, hashes, _, special = struct.unpack_from(">IIII", blob, 12)
        if not flags & HARDENED:
            gaps.append("the hardened runtime is off")
        for slot, name, content in ((1, "Info.plist", info), (3, "CodeResources", resources)):
            held = blob[hashes - 32 * slot : hashes - 32 * (slot - 1)] if slot <= special else b""
            if content is not None and held != hashlib.sha256(content).digest():
                gaps.append(f"{name} is not bound")
        rights = plistlib.loads(slots[ENTITLEMENTS][8:]) if ENTITLEMENTS in slots else {}
        if rights != (entitlements or {}):
            gaps.append(f"it holds the rights {sorted(rights)}")
    return gaps


# ---- 묶음의 봉인. 규칙은 Apple 의 codesign 이 적는 것과 같다


def _rule(weight: int | None = None, **flags: bool) -> bool | dict:
    return {**flags, **({"weight": float(weight)} if weight else {})} or True


RULES = {
    "^Resources/": True,
    "^Resources/.*\\.lproj/": _rule(1000, optional=True),
    "^Resources/.*\\.lproj/locversion.plist$": _rule(1100, omit=True),
    "^Resources/Base\\.lproj/": _rule(1010),
    "^version.plist$": True,
}
RULES2 = {
    ".*\\.dSYM($|/)": _rule(11),
    "^(.*/)?\\.DS_Store$": _rule(2000, omit=True),
    "^(Frameworks|SharedFrameworks|PlugIns|Plug-ins|XPCServices|Helpers|MacOS|Library/(Automator|Spotlight|LoginItems))/": _rule(10, nested=True),
    "^.*": True,
    "^Info\\.plist$": _rule(20, omit=True),
    "^PkgInfo$": _rule(20, omit=True),
    "^Resources/": _rule(20),
    "^Resources/.*\\.lproj/": _rule(1000, optional=True),
    "^Resources/.*\\.lproj/locversion.plist$": _rule(1100, omit=True),
    "^Resources/Base\\.lproj/": _rule(1010),
    "^[^/]+$": _rule(10, nested=True),
    "^embedded\\.provisionprofile$": _rule(20),
    "^version\\.plist$": _rule(20),
}


def match_rule(rules: dict, path: str) -> dict | None:
    best: dict | None = None
    for pattern, rule in rules.items():
        if re.search(pattern, path):
            found = {"weight": 1.0, **(rule if isinstance(rule, dict) else {})}
            if best is None or found["weight"] > best["weight"]:
                best = found
    return best


def code_resources(tree: Tree, base: str, executable: str, nested: dict[str, dict]) -> bytes:
    """`base` 아래의 봉인. `nested` 는 이미 서명한 안쪽 코드의 경로 → `{cdhash, requirement}` 이고, 그 아래의 파일은 안쪽의 봉인이 맡는다."""
    files: dict = {}
    files2: dict = dict(nested)
    for name in sorted(tree):
        if not name.startswith(base):
            continue
        path = name[len(base) :]
        if path == executable or path.startswith("_CodeSignature/") or path in nested or any(path.startswith(f"{inner}/") for inner in nested):
            continue
        entry = tree[name]
        rule, rule2 = match_rule(RULES, path), match_rule(RULES2, path)
        if rule and not rule.get("omit") and entry.link is None:
            digest = hashlib.sha1(entry.data, usedforsecurity=False).digest()
            files[path] = {"hash": digest, "optional": True} if rule.get("optional") else digest
        if rule2 and not rule2.get("omit"):
            if entry.link is not None:
                files2[path] = {"symlink": entry.link}
                continue
            if rule2.get("nested"):
                raise SealError(f"{base}{path} sits where macOS expects signed code")
            files2[path] = {"hash2": hashlib.sha256(entry.data).digest(), **({"optional": True} if rule2.get("optional") else {})}
    return plistlib.dumps({"files": files, "files2": files2, "rules": RULES, "rules2": RULES2})


# ---- 서명


@dataclass(frozen=True)
class Signer:
    """rcodesign 으로 파일 하나에 서명한다. `team` 이 없으면 ad hoc 이고 `options` 는 열쇠를 가리키는 rcodesign 의 인자다."""

    tool: str
    team: str | None = None
    options: tuple[str, ...] = ()

    def __call__(self, data: bytes, identifier: str, entitlements: dict | None = None, info: bytes | None = None, resources: bytes | None = None) -> bytes:
        with tempfile.TemporaryDirectory(prefix="nabla-seal-") as folder:
            at = Path(folder)
            args = [self.tool, "sign", "--code-signature-flags", "runtime", "--binary-identifier", identifier, *self.options]
            if self.team:
                args.append("--for-notarization")
            extras = [("--entitlements-xml-file", plistlib.dumps(entitlements) if entitlements else None), ("--info-plist-file", info), ("--code-resources-file", resources)]
            for i, (option, content) in enumerate(extras):
                if content is not None:
                    (at / f"extra{i}").write_bytes(content)
                    args += [option, f"@main:{at / f'extra{i}'}"]  # 범위를 적지 않으면 Windows 의 `C:` 를 범위로 읽는다
            (at / "in").write_bytes(data)
            done = subprocess.run([*args, str(at / "in"), str(at / "out")], capture_output=True, text=True, encoding="utf-8", errors="replace")
            if done.returncode != 0:
                raise SealError(f"signing {identifier} failed ({done.returncode}): {done.stderr.strip()[-2000:]}")
            signed = (at / "out").read_bytes()
        if gaps := signing_gaps(signed, entitlements, info, resources):
            raise SealError(f"the signature of {identifier} is not what was asked for: {'; '.join(gaps)}")
        return signed


Sign = Callable[..., bytes]


@dataclass
class Sealer:
    tree: Tree
    sign: Sign
    entitlements: dict[str, dict]
    team: str | None = None
    app: str = field(init=False)
    app_id: str = field(init=False)

    def __post_init__(self) -> None:
        self.app = only_app(self.tree)
        self.app_id = self.info(f"{self.app}/Contents/Info.plist")["CFBundleIdentifier"]

    def info(self, name: str) -> dict:
        return plistlib.loads(self.tree[name].data)

    def rights(self, name: str, kind: int | None) -> dict | None:
        """실행 파일의 권한 - 권한은 프로세스의 것이라 라이브러리에는 붙이지 않는다."""
        if kind != EXECUTABLE:
            return None
        relative = name.split("/Contents/", 1)[1]
        wanted = next((given for pattern, given in self.entitlements.items() if re.fullmatch(pattern, relative)), {})
        return {**wanted, **({} if self.team else {LIBRARY_VALIDATION_OFF: True})}

    def requirement(self, identifier: str, hashes: list[bytes]) -> str:
        if not self.team:
            return " or ".join(f'cdhash H"{found.hex()}"' for found in hashes)
        return (
            f'identifier "{identifier}" and anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] /* exists */ '
            f"and certificate leaf[field.1.2.840.113635.100.6.1.13] /* exists */ and certificate leaf[subject.OU] = {self.team}"
        )

    def sealed(self, identifier: str, data: bytes) -> dict:
        hashes = cdhashes(data)
        if not hashes:
            raise SealError(f"{identifier} carries no sha256 signature")
        return {"cdhash": hashes[0], "requirement": self.requirement(identifier, hashes)}

    def sign_loose(self, names: Iterable[str]) -> dict[str, dict]:
        """묶음이 아닌 코드. 실행 파일이면 실행 비트를 세운다. 이름 → 바깥의 봉인에 적을 것."""

        def one(name: str) -> tuple[str, dict]:
            entry = self.tree[name]
            kind = kind_of(entry.data)
            file = name.rsplit("/", 1)[1]
            identifier = f"{self.app_id}.{file if kind == EXECUTABLE else file.split('.', 1)[0]}"
            entry.data = self.sign(entry.data, identifier, self.rights(name, kind))
            entry.mode = 0o755 if kind == EXECUTABLE else 0o644
            return name, self.sealed(identifier, entry.data)

        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
            return dict(pool.map(one, names))

    def sign_bundle(self, base: str, plist: str, executable: str, nested: dict[str, dict]) -> dict:
        resources = code_resources(self.tree, base, executable, nested)
        self.tree[f"{base}_CodeSignature/CodeResources"] = Entry(0o644, resources)
        entry = self.tree[base + executable]
        identifier = self.info(plist)["CFBundleIdentifier"]
        entry.data = self.sign(entry.data, identifier, self.rights(base + executable, kind_of(entry.data)), self.tree[plist].data, resources)
        entry.mode = 0o755
        return self.sealed(identifier, entry.data)

    def code_under(self, prefix: str) -> list[str]:
        return [name for name in sorted(self.tree) if name.startswith(prefix) and self.tree[name].link is None and slices(self.tree[name].data)]

    def check_system(self) -> None:
        """앱이 적은 최소 macOS 보다 새 것을 요구하는 코드가 없는가."""
        wanted = tuple(int(part) for part in self.info(f"{self.app}/Contents/Info.plist")["LSMinimumSystemVersion"].split(".")[:2])
        newer = {name: minimum_system(self.tree[name].data) for name in self.code_under(f"{self.app}/")}
        newer = {name: needs for name, needs in newer.items() if needs > wanted}
        if newer:
            raise SealError("the app says it runs on macOS " + ".".join(map(str, wanted)) + ", but: " + "; ".join(f"{name} needs {major}.{minor}" for name, (major, minor) in newer.items()))

    def rebind(self) -> None:
        """엔진 매니페스트 → app.asar 안의 package.json → app.asar 의 머리 → Info.plist."""
        contents = f"{self.app}/Contents/"
        manifest = self.tree.get(contents + ENGINE_MANIFEST)
        asar, plist = self.tree[f"{contents}Resources/app.asar"], self.tree[f"{contents}Info.plist"]
        if manifest is None:
            raise SealError("the app carries no chat engine")
        before = hashlib.sha256(manifest.data).hexdigest()
        listed = json.loads(manifest.data)
        layer = f"{contents}Resources/engine/"
        for path in listed["files"]:
            listed["files"][path] = hashlib.sha256(self.tree[layer + path].data).hexdigest()
        listed["node"]["sha256"] = listed["files"]["node/node"]
        listed["totals"]["bytes"] = sum(len(self.tree[layer + path].data) for path in listed["files"])
        manifest.data = (json.dumps(listed, indent=2, ensure_ascii=False) + "\n").encode()
        old, new = pin_in_asar(asar, before, hashlib.sha256(manifest.data).hexdigest())
        plist.data = replace_once(plist.data, old, new, "Info.plist")

    def run(self) -> None:
        contents = f"{self.app}/Contents/"
        for name in [name for name in self.tree if "/_CodeSignature/" in name]:
            del self.tree[name]
        self.check_system()
        self.sign_loose(self.code_under(f"{contents}Resources/"))
        self.rebind()

        nested: dict[str, dict] = {}
        inside = {"/".join(name[len(contents) :].split("/")[:2]) for name in self.tree if name.startswith(f"{contents}Frameworks/")}
        for framework in sorted(name for name in inside if name.endswith(".framework")):
            base = f"{contents}{framework}/Versions/A/"
            executable = framework.rsplit("/", 1)[1].removesuffix(".framework")
            loose = self.sign_loose(name for name in self.code_under(base) if name != base + executable)
            helpers = {name[len(base) :]: seal for name, seal in loose.items() if (match_rule(RULES2, name[len(base) :]) or {}).get("nested")}
            nested[framework] = self.sign_bundle(base, f"{base}Resources/Info.plist", executable, helpers)
        for helper in sorted(name for name in inside if name.endswith(".app")):
            base = f"{contents}{helper}/Contents/"
            nested[helper] = self.sign_bundle(base, f"{base}Info.plist", f"MacOS/{self.info(f'{base}Info.plist')['CFBundleExecutable']}", {})
        if strays := inside - nested.keys():
            raise SealError(f"unknown code in Contents/Frameworks: {sorted(strays)}")
        plist = f"{contents}Info.plist"
        self.sign_bundle(contents, plist, f"MacOS/{self.info(plist)['CFBundleExecutable']}", nested)


# ---- app.asar


def replace_once(data: bytes, old: str, new: str, where: str) -> bytes:
    if len(old) != len(new) or data.count(old.encode()) != 1:
        raise SealError(f"{where} does not name {old} exactly once")
    return data.replace(old.encode(), new.encode())


def pin_in_asar(asar: Entry, old: str, new: str) -> tuple[str, str]:
    """app.asar 안의 package.json 이 고정한 매니페스트 해시를 바꾸고 머리의 무결성 칸을 다시 적는다. 머리의 해시 (앞, 뒤)를 돌려준다."""
    data = bytearray(asar.data)
    size = struct.unpack_from("<I", data, 4)[0]
    length = struct.unpack_from("<I", data, 12)[0]
    head = bytes(data[16 : 16 + length])
    listed = json.loads(head)["files"]["package.json"]
    start = 8 + size + int(listed["offset"])
    content = replace_once(bytes(data[start : start + listed["size"]]), old, new, "app.asar's package.json")
    block = listed["integrity"]["blockSize"]
    if len(content) > block:
        raise SealError("app.asar's package.json spans several integrity blocks")
    # 한 블록짜리 파일은 파일의 해시와 블록의 해시가 같다
    was, now = listed["integrity"]["hash"], hashlib.sha256(content).hexdigest()
    if listed["integrity"]["blocks"] != [was] or head.count(was.encode()) != 2:
        raise SealError("app.asar's header does not describe package.json as expected")
    header = head.replace(was.encode(), now.encode())
    data[start : start + len(content)] = content
    data[16 : 16 + length] = header
    asar.data = bytes(data)
    return hashlib.sha256(head).hexdigest(), hashlib.sha256(header).hexdigest()


# ---- 공증 표


def staple(tree: Tree, tool: str) -> None:
    """공증 표를 받아 묶음에 넣는다 - 표가 든 앱은 인터넷이 없는 맥에서도 공증한 앱으로 열린다. zip 자체에는 붙일 자리가 없고, 묶음을 Windows 에 풀면 링크와 실행 비트를 잃는다. 그래서 표를 찾는 데
    드는 세 파일만 풀어 rcodesign 에 보인다. 표의 자리는 봉인의 밖이라 서명은 그대로다."""
    app = only_app(tree)
    info = f"{app}/Contents/Info.plist"
    program = f"{app}/Contents/MacOS/{plistlib.loads(tree[info].data)['CFBundleExecutable']}"
    with tempfile.TemporaryDirectory(prefix="nabla-staple-") as folder:
        for name in (info, program, f"{app}/Contents/_CodeSignature/CodeResources"):
            at = Path(folder, name)
            at.parent.mkdir(parents=True, exist_ok=True)
            at.write_bytes(tree[name].data)
        done = subprocess.run([tool, "staple", str(Path(folder, app))], capture_output=True, text=True, encoding="utf-8", errors="replace")
        ticket = Path(folder, app, "Contents", "CodeResources")
        if done.returncode != 0 or not ticket.is_file():
            raise SealError(f"no notarization ticket for {app} ({done.returncode}): {done.stderr.strip()[-2000:]}")
        tree[f"{app}/Contents/CodeResources"] = Entry(0o644, ticket.read_bytes())


def check(tree: Tree, team: str) -> str:
    """나가도 되는 앱인가. 서명하지 않은 앱과 ad hoc 으로 서명한 앱은 사람의 맥에서 열리지 않고, 표가 없는 앱은 인터넷이 없으면 열리지 않는다."""
    if not TEAM.fullmatch(team):
        raise SealError("an Apple team ID is ten capital letters and digits")
    app = only_app(tree)
    code = [name for name in sorted(tree) if tree[name].link is None and slices(tree[name].data)]
    wrong = {}
    for name in code:
        data = tree[name].data
        found = [(slots, blob) for slots in signatures(data) for blob in directories(slots)]
        if len(found) != len(slices(data)):
            wrong[name] = "it has no sha256 signature"
        elif any(team_of(blob) != team or len(slots.get(CMS, b"")) <= 8 for slots, blob in found):
            wrong[name] = f"it is not signed by the team {team}"
        elif any(not struct.unpack_from(">I", blob, 12)[0] & HARDENED for _, blob in found):
            wrong[name] = "the hardened runtime is off"
    if wrong:
        raise SealError(f"{len(wrong)} of {len(code)} programs are not ready to go out: " + "; ".join(f"{name}: {why}" for name, why in list(wrong.items())[:5]))
    program = f"{app}/Contents/MacOS/{plistlib.loads(tree[f'{app}/Contents/Info.plist'].data)['CFBundleExecutable']}"
    ticket = tree.get(f"{app}/Contents/CodeResources")
    # 표는 공증한 코드의 cdhash 를 바이트 그대로 담는다
    if ticket is None or program not in code or not all(found in ticket.data for found in cdhashes(tree[program].data)):
        raise SealError(f"{app} carries no notarization ticket of its own")
    return f"{app}: {len(code)} programs signed by {team}, notarized"


def announce(feed: Path, archive: Path) -> None:
    """새 판을 알리는 파일(`build.mjs` 가 JSON 으로 적는다)의 크기와 해시를 나갈 zip 의 것으로 고친다."""
    data = archive.read_bytes()
    file = {"url": archive.name, "sha512": base64.b64encode(hashlib.sha512(data).digest()).decode(), "size": len(data)}
    told = {**json.loads(feed.read_text(encoding="utf-8")), "files": [file], "path": file["url"], "sha512": file["sha512"]}
    feed.write_text(json.dumps(told, indent=2) + "\n", encoding="utf-8", newline="\n")


def rights_file() -> dict[str, dict]:
    listed = json.loads(Path(__file__).with_name("entitlements.json").read_text(encoding="utf-8"))
    return {pattern: given for pattern, given in listed.items() if not pattern.startswith("_")}


def main(argv: list[str]) -> int:
    options: list[str] = []
    if "--" in argv:
        argv, options = argv[: argv.index("--")], argv[argv.index("--") + 1 :]
    parser = argparse.ArgumentParser(description="Pack and sign the macOS app without a Mac.")
    jobs = parser.add_subparsers(dest="job", required=True)
    job = jobs.add_parser("pack")
    job.add_argument("source", type=Path)
    job.add_argument("target", type=Path)
    job = jobs.add_parser("sign")
    job.add_argument("source", type=Path)
    job.add_argument("target", type=Path)
    job.add_argument("--rcodesign", required=True)
    job.add_argument("--team", help="Apple team ID of the Developer ID certificate the options after -- point at; ad hoc without it")
    job = jobs.add_parser("staple")
    job.add_argument("source", type=Path)
    job.add_argument("target", type=Path)
    job.add_argument("--rcodesign", required=True)
    job.add_argument("--feed", type=Path, help="latest-mac.yml to rewrite for the stapled archive")
    job = jobs.add_parser("check")
    job.add_argument("source", type=Path)
    job.add_argument("--team", required=True)
    args = parser.parse_args(argv)
    if args.job == "pack":
        tree = read_app(args.source.resolve())
        write_zip(args.target, tree, store=True)
        print(f"packed {args.source.name}: {len(tree)} entries, {args.target.stat().st_size} bytes")
        return 0
    if args.job == "check":
        print(check(read_zip(args.source), args.team))
        return 0
    if args.job == "staple":
        tree = read_zip(args.source)
        staple(tree, args.rcodesign)
        write_zip(args.target, tree)
        if args.feed:
            announce(args.feed, args.target)
        print(f"stapled {only_app(tree)}: {len(tree)} entries, {args.target.stat().st_size} bytes")
        return 0
    if bool(args.team) != bool(options):
        parser.error("--team and the rcodesign options after -- go together")
    tree = read_zip(args.source)
    sealer = Sealer(tree, Signer(args.rcodesign, args.team, tuple(options)), rights_file(), args.team)
    sealer.run()
    write_zip(args.target, tree)
    print(f"signed {sealer.app} ({f'team {args.team}' if args.team else 'ad hoc'}): {len(tree)} entries, {args.target.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except SealError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
