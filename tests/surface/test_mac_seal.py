"""맥 앱의 서명과 봉인(D832, `desktop/scripts/mac/seal.py`)을 맥 없이 잰다 - 작은 앱 묶음을 지어 가짜 서명 도구로 끝까지 서명해 본다.

재는 것: 봉인이 파일 하나하나와 안쪽 코드의 서명을 담는가, 서명이 바꾼 바이트를 따라 엔진 매니페스트 → app.asar → Info.plist 의 사슬이 다시 맞는가, 권한이 실행 파일에만 붙는가, 그리고 어긋난 것
(끊긴 사슬 · 더 새 macOS 를 요구하는 코드 · 시킨 것이 빠진 서명)에서 멈추는가. 진짜 `codesign` 이 받아들이는지는 맥 러너의 스모크가 잰다.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import plistlib
import struct
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from _paths import REPO_ROOT

SCRIPT = REPO_ROOT / "desktop" / "scripts" / "mac" / "seal.py"
APP = "Nabla.app/Contents/"
HELPER = "Frameworks/Nabla Helper.app"
FRAMEWORK = "Frameworks/Thing.framework"
PROGRAM, LIBRARY, MODULE = 2, 6, 8


def load():
    spec = importlib.util.spec_from_file_location("mac_seal_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    # 포장은 `desktop/scripts` 에 커밋하지 않은 파일이 있으면 멈춘다 - 바이트코드를 그 옆에 남기지 않는다
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


seal = load()


def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def macho(kind: int, body: bytes = b"code", system: tuple[int, int] = (12, 0)) -> bytes:
    """arm64 Mach-O 의 뼈대 - 머리와 최소 macOS 를 적은 명령 하나."""
    build = struct.pack("<IIIIII", 0x32, 24, 1, system[0] << 16 | system[1] << 8, 0, 0)
    return struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, kind, 1, len(build), 0, 0) + build + body


def fat(*slices: bytes) -> bytes:
    at, table, body = 4096, b"", b""
    for data in slices:
        table += struct.pack(">IIIII", 0x0100000C, 0, at + len(body), len(data), 12)
        body += data.ljust(4096, b"\0")
    return (struct.pack(">II", 0xCAFEBABE, len(slices)) + table).ljust(at, b"\0") + body


def fake_sign(data, identifier, entitlements=None, info=None, resources=None, flags=0x10002):
    """rcodesign 이 하는 것의 꼴만 - 명령 하나를 더하고 끝에 CodeDirectory(sha256)와 권한을 붙인다."""
    if data[:4] == b"\xca\xfe\xba\xbe":
        return fat(*[fake_sign(data[at : at + size].rstrip(b"\0"), identifier, entitlements, info, resources, flags) for at, size in seal.slices(data)])
    count, size = struct.unpack_from("<II", data, 16)
    name = identifier.encode() + b"\0"
    rights = plistlib.dumps(entitlements) if entitlements else b""
    rights = struct.pack(">II", 0xFADE7171, 8 + len(rights)) + rights if rights else b""
    special = [sha256(part) if part else bytes(32) for part in (rights, None, resources, None, info)]
    length = 44 + len(name) + 32 * 6
    index = 12 + 8 * (2 if rights else 1)
    start = len(data) + 16
    head = data[:16] + struct.pack("<II", count + 1, size + 16) + data[24 : 32 + size] + struct.pack("<IIII", 0x1D, 16, start, index + length + len(rights)) + data[32 + size :]
    directory = struct.pack(">IIIIIIIIIBBBBI", 0xFADE0C02, length, 0x20100, flags, 44 + len(name) + 32 * 5, 44, 5, 1, start, 32, 2, 0, 12, 0) + name + b"".join([*special, sha256(head)])
    table = struct.pack(">II", 0, index) + (struct.pack(">II", 5, index + length) if rights else b"")
    return head + struct.pack(">III", 0xFADE0CC0, index + length + len(rights), 2 if rights else 1) + table + directory + rights


def asar(package: dict) -> bytes:
    content = json.dumps(package).encode()
    digest = sha256(content).hex()
    listed = {"size": len(content), "offset": "0", "integrity": {"algorithm": "SHA256", "hash": digest, "blockSize": 4194304, "blocks": [digest]}}
    header = json.dumps({"files": {"package.json": listed}}).encode()
    padded = header.ljust(len(header) + -len(header) % 4, b"\0")
    return struct.pack("<IIII", 4, 8 + len(padded), 4 + len(padded), len(header)) + padded + content


def header_hash(data: bytes) -> str:
    return sha256(data[16 : 16 + struct.unpack_from("<I", data, 12)[0]]).hex()


def packaged(data: bytes) -> dict:
    return json.loads(data[8 + struct.unpack_from("<I", data, 4)[0] :])


def build_app(**changes: bytes) -> dict:
    """서명하기 전의 앱. `changes` 는 `Contents` 아래의 파일을 갈아 끼운다."""
    engine = {"node/node": macho(PROGRAM, b"node"), "server/bin.mjs": b"// the engine\n", "server/native.node": macho(MODULE, b"native")}
    manifest = json.dumps({
        "files": {path: sha256(data).hex() for path, data in engine.items()},
        "node": {"version": "26.13.1", "sha256": sha256(engine["node/node"]).hex()},
        "totals": {"files": len(engine), "bytes": sum(map(len, engine.values()))},
    }, indent=2).encode() + b"\n"
    archive = asar({"name": "nabla", "nablaDesktop": {"engineLayer": {"manifestSha256": sha256(manifest).hex()}}})
    info = {
        "CFBundleIdentifier": "test.nabla", "CFBundleExecutable": "Nabla", "LSMinimumSystemVersion": "13.5",
        "ElectronAsarIntegrity": {"Resources/app.asar": {"algorithm": "SHA256", "hash": header_hash(archive)}},
    }
    files = {
        "Info.plist": plistlib.dumps(info), "PkgInfo": b"APPL????", "MacOS/Nabla": macho(PROGRAM, b"shell"),
        "Resources/app.asar": archive, "Resources/icon.icns": b"icon", "Resources/ko.lproj/InfoPlist.strings": b"words",
        "Resources/python/python3.12": macho(PROGRAM, b"python"), "Resources/python/Lib/fast.so": fat(macho(MODULE, b"one"), macho(MODULE, b"two")), "Resources/python/Lib/json.py": b"",
        "Resources/engine/.nabla-engine.json": manifest, **{f"Resources/engine/{path}": data for path, data in engine.items()},
        f"{FRAMEWORK}/Versions/A/Thing": macho(LIBRARY, b"thing"), f"{FRAMEWORK}/Versions/A/Libraries/libpart.dylib": macho(LIBRARY, b"part"),
        f"{FRAMEWORK}/Versions/A/Helpers/handler": macho(PROGRAM, b"handler"), f"{FRAMEWORK}/Versions/A/Resources/Info.plist": plistlib.dumps({"CFBundleIdentifier": "test.thing"}),
        f"{HELPER}/Contents/Info.plist": plistlib.dumps({"CFBundleIdentifier": "test.nabla.helper", "CFBundleExecutable": "Nabla Helper"}),
        f"{HELPER}/Contents/MacOS/Nabla Helper": macho(PROGRAM, b"helper"), f"{HELPER}/Contents/PkgInfo": b"APPL????",
        # 다른 도구가 남긴 서명 - 지우고 새로 적는다
        f"{HELPER}/Contents/_CodeSignature/CodeResources": b"stale",
        **changes,
    }
    tree = {APP + name: seal.Entry(0o755 if name.startswith("MacOS/") else 0o644, data) for name, data in files.items()}
    for name, link in {"Thing": "Versions/Current/Thing", "Resources": "Versions/Current/Resources", "Versions/Current": "A"}.items():
        tree[f"{APP}{FRAMEWORK}/{name}"] = seal.Entry(0o755, link=link)
    return tree


RIGHTS = {"MacOS/[^/]+": {"shell": True}, "Resources/engine/node/node": {"jit": True}}


def signed(tree=None, team=None, sign=fake_sign) -> dict:
    tree = build_app() if tree is None else tree
    seal.Sealer(tree, sign, RIGHTS, team).run()
    return tree


def rights_of(tree: dict, name: str) -> dict:
    [slots] = seal.signatures(tree[APP + name].data)
    return plistlib.loads(slots[5][8:]) if 5 in slots else {}


def test_the_seal_covers_every_file_and_the_code_inside():
    tree = signed()
    sealed = plistlib.loads(tree[f"{APP}_CodeSignature/CodeResources"].data)
    files = sealed["files2"]
    plain = {name for name in files if "hash2" in files[name]}
    assert plain == {name[len(APP) :] for name in tree if name.startswith(f"{APP}Resources/")}
    assert all(files[name]["hash2"] == sha256(tree[APP + name].data) for name in plain)
    assert files["Resources/ko.lproj/InfoPlist.strings"]["optional"] is True
    # 안쪽 코드는 파일이 아니라 그 서명으로 담는다. 앱의 실행 파일 · Info.plist · PkgInfo 는 서명이 따로 묶거나 규칙이 뺀다
    assert set(files) - plain == {FRAMEWORK, HELPER}
    assert files[HELPER]["cdhash"] == seal.cdhashes(tree[f"{APP}{HELPER}/Contents/MacOS/Nabla Helper"].data)[0]
    assert files[FRAMEWORK]["cdhash"] == seal.cdhashes(tree[f"{APP}{FRAMEWORK}/Versions/A/Thing"].data)[0]
    assert files[HELPER]["requirement"] == f'cdhash H"{files[HELPER]["cdhash"].hex()}"'
    inner = plistlib.loads(tree[f"{APP}{FRAMEWORK}/Versions/A/_CodeSignature/CodeResources"].data)["files2"]
    assert {name: set(entry) for name, entry in inner.items()} == {"Helpers/handler": {"cdhash", "requirement"}, "Libraries/libpart.dylib": {"hash2"}, "Resources/Info.plist": {"hash2"}}


def test_the_main_program_is_bound_to_the_seal_and_the_info_plist():
    tree = signed()
    for base, plist, program in (
        (APP, "Info.plist", "MacOS/Nabla"),
        (f"{APP}{HELPER}/Contents/", "Info.plist", "MacOS/Nabla Helper"),
        (f"{APP}{FRAMEWORK}/Versions/A/", "Resources/Info.plist", "Thing"),
    ):
        data = tree[base + program].data
        info, resources = tree[base + plist].data, tree[f"{base}_CodeSignature/CodeResources"].data
        rights = rights_of(tree, (base + program)[len(APP) :]) or None
        assert seal.signing_gaps(data, rights, info, resources) == []
        assert seal.signing_gaps(data, rights, info + b" ", resources) == ["Info.plist is not bound"]


def test_signing_rebinds_the_engine_to_the_app():
    before = build_app()
    tree = signed(build_app())
    layer = f"{APP}Resources/engine/"
    manifest = json.loads(tree[f"{layer}.nabla-engine.json"].data)
    assert tree[f"{layer}node/node"].data != before[f"{layer}node/node"].data
    assert manifest["files"] == {path: sha256(tree[layer + path].data).hex() for path in ("node/node", "server/bin.mjs", "server/native.node")}
    assert manifest["node"]["sha256"] == manifest["files"]["node/node"]
    assert manifest["totals"] == {"files": 3, "bytes": sum(len(tree[layer + path].data) for path in manifest["files"])}
    archive = tree[f"{APP}Resources/app.asar"].data
    package = packaged(archive)
    assert package["nablaDesktop"]["engineLayer"]["manifestSha256"] == sha256(tree[f"{layer}.nabla-engine.json"].data).hex()
    listed = json.loads(archive[16 : 16 + struct.unpack_from("<I", archive, 12)[0]])["files"]["package.json"]["integrity"]
    assert listed["hash"] == listed["blocks"][0] == sha256(json.dumps(package).encode()).hex()
    assert plistlib.loads(tree[f"{APP}Info.plist"].data)["ElectronAsarIntegrity"]["Resources/app.asar"]["hash"] == header_hash(archive)


def test_a_chain_that_was_already_broken_is_refused():
    with pytest.raises(seal.SealError, match="package.json does not name"):
        signed(build_app(**{"Resources/app.asar": asar({"nablaDesktop": {"engineLayer": {"manifestSha256": "0" * 64}}})}))
    tree = build_app()
    info = plistlib.loads(tree[f"{APP}Info.plist"].data)
    info["ElectronAsarIntegrity"]["Resources/app.asar"]["hash"] = "0" * 64
    tree[f"{APP}Info.plist"].data = plistlib.dumps(info)
    with pytest.raises(seal.SealError, match="Info.plist does not name"):
        signed(tree)


def test_rights_go_to_programs_only():
    tree = signed()
    off = {seal.LIBRARY_VALIDATION_OFF: True}
    assert rights_of(tree, "MacOS/Nabla") == {"shell": True, **off}
    assert rights_of(tree, "Resources/engine/node/node") == {"jit": True, **off}
    assert rights_of(tree, "Resources/python/python3.12") == rights_of(tree, f"{FRAMEWORK}/Versions/A/Helpers/handler") == off
    assert rights_of(tree, "Resources/engine/server/native.node") == rights_of(tree, f"{FRAMEWORK}/Versions/A/Thing") == {}
    # 팀이 있는 진짜 서명은 라이브러리 검증을 켜 둔다
    tree = signed(team="ABCDE12345")
    assert rights_of(tree, "MacOS/Nabla") == {"shell": True}
    assert rights_of(tree, "Resources/python/python3.12") == {}
    requirement = plistlib.loads(tree[f"{APP}_CodeSignature/CodeResources"].data)["files2"][HELPER]["requirement"]
    assert requirement.startswith('identifier "test.nabla.helper" and anchor apple generic') and requirement.endswith("certificate leaf[subject.OU] = ABCDE12345")


def test_code_for_a_newer_macos_than_the_app_says_is_refused():
    with pytest.raises(seal.SealError, match=r"macOS 13\.5, but: .*fast\.so needs 14\.0"):
        signed(build_app(**{"Resources/python/Lib/fast.so": fat(macho(MODULE), macho(MODULE, system=(14, 0)))}))


def test_code_in_a_place_the_seal_does_not_know_is_refused():
    with pytest.raises(seal.SealError, match="unknown code in Contents/Frameworks"):
        signed(build_app(**{"Frameworks/loose.dylib": macho(LIBRARY)}))
    with pytest.raises(seal.SealError, match="MacOS/notes.txt sits where macOS expects signed code"):
        signed(build_app(**{"MacOS/notes.txt": b"hello"}))


def test_a_signature_without_what_was_asked_for_is_refused(monkeypatch):
    """rcodesign 은 범위를 잘못 읽은 인자를 조용히 지나친다 - `C:\\…` 를 `C` 라는 범위로 읽어 권한 없이 서명한 적이 있다."""
    asked = []

    def tool(drop: bool):
        def run(args, **_options):
            asked.append(args)
            given = {option: Path(args[args.index(option) + 1].removeprefix("@main:")).read_bytes() for option in ("--entitlements-xml-file", "--info-plist-file", "--code-resources-file")}
            rights = {} if drop else plistlib.loads(given["--entitlements-xml-file"])
            Path(args[-1]).write_bytes(fake_sign(Path(args[-2]).read_bytes(), "x", rights, given["--info-plist-file"], given["--code-resources-file"]))
            return SimpleNamespace(returncode=0, stderr="")
        return run

    sign = seal.Signer("rcodesign")
    monkeypatch.setattr(seal.subprocess, "run", tool(drop=False))
    assert seal.slices(sign(macho(PROGRAM), "x", {"jit": True}, b"info", b"files"))
    assert all(asked[0][asked[0].index(option) + 1].startswith("@main:") for option in ("--entitlements-xml-file", "--info-plist-file", "--code-resources-file"))
    monkeypatch.setattr(seal.subprocess, "run", tool(drop=True))
    with pytest.raises(seal.SealError, match="not what was asked for: it holds the rights"):
        sign(macho(PROGRAM), "x", {"jit": True}, b"info", b"files")

    kept = fake_sign(macho(PROGRAM), "x", {"com.apple.security.get-task-allow": True})
    assert seal.signing_gaps(kept, None, None, None) == ["it holds the rights ['com.apple.security.get-task-allow']"]
    assert seal.signing_gaps(fake_sign(macho(PROGRAM), "x", flags=2), None, None, None) == ["the hardened runtime is off"]
    assert seal.signing_gaps(macho(PROGRAM), None, None, None) == ["no sha256 signature"]


def test_the_same_app_gives_the_same_archive(tmp_path):
    first, second = tmp_path / "first.zip", tmp_path / "second.zip"
    seal.write_zip(first, signed())
    seal.write_zip(second, signed(dict(reversed(build_app().items()))))
    assert first.read_bytes() == second.read_bytes()
    again = seal.read_zip(first)
    assert again == signed()
    # 실행 파일이면 무엇이 담았든 실행 비트를 세운다
    modes = {name[len(APP) :]: entry.mode for name, entry in again.items() if entry.link is None}
    assert {name for name, mode in modes.items() if mode == 0o755} == {
        "MacOS/Nabla", f"{HELPER}/Contents/MacOS/Nabla Helper", f"{FRAMEWORK}/Versions/A/Thing", f"{FRAMEWORK}/Versions/A/Helpers/handler", "Resources/python/python3.12", "Resources/engine/node/node",
    }


def test_an_archive_that_writes_outside_itself_is_refused(tmp_path):
    path = tmp_path / "bad.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Nabla.app/../../outside", b"x")
    with pytest.raises(seal.SealError, match="leaves the archive"):
        seal.read_zip(path)


def test_a_folder_packs_into_the_archive_that_gets_signed(tmp_path):
    for name, entry in build_app().items():
        if entry.link is None:
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).write_bytes(entry.data)
    if sys.platform != "win32":  # Windows 는 보통 사용자가 링크를 못 만든다 - 짓기는 Linux 에서 돈다
        (tmp_path / f"{APP}{FRAMEWORK}/Versions/Current").symlink_to("A")
        (tmp_path / f"{APP}MacOS/Nabla").chmod(0o755)
    assert seal.main(["pack", str(tmp_path / "Nabla.app"), str(tmp_path / "unsigned.zip")]) == 0
    tree = seal.read_zip(tmp_path / "unsigned.zip")
    assert {name for name, entry in tree.items() if entry.link is None} == {name for name, entry in build_app().items() if entry.link is None}
    if sys.platform != "win32":
        assert (tree[f"{APP}{FRAMEWORK}/Versions/Current"].link, tree[f"{APP}MacOS/Nabla"].mode, tree[f"{APP}PkgInfo"].mode) == ("A", 0o755, 0o644)


# ---- 공증 표

def test_the_ticket_goes_into_the_archive_and_the_feed_follows(tmp_path, monkeypatch):
    """표를 받는 데는 세 파일이면 된다(공증한 공개 앱으로 재 봤다). 나갈 zip 은 표 하나만 다르고, 새 판을 알리는 파일은 그 zip 의 크기와 해시를 말한다."""
    notarized, out, feed = tmp_path / "notarized.zip", tmp_path / "nabla-mac-arm64.zip", tmp_path / "latest-mac.yml"
    seal.write_zip(notarized, signed())
    feed.write_text(json.dumps({"version": "1.2.3", "files": [{"url": "old.zip", "sha512": "x", "size": 1}], "path": "old.zip", "sha512": "x", "releaseDate": "2026-12-24"}), encoding="utf-8")
    seen = []

    def apple(argv, **_):
        folder = Path(argv[2])
        seen.append((argv[:2], sorted(path.relative_to(folder.parent).as_posix() for path in folder.rglob("*") if path.is_file())))
        (folder / "Contents" / "CodeResources").write_bytes(b"ticket")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(seal.subprocess, "run", apple)
    assert seal.main(["staple", str(notarized), str(out), "--rcodesign", "tool", "--feed", str(feed)]) == 0
    assert seen == [(["tool", "staple"], [APP + "Info.plist", APP + "MacOS/Nabla", APP + "_CodeSignature/CodeResources"])]
    before, after = seal.read_zip(notarized), seal.read_zip(out)
    assert after.pop(APP + "CodeResources") == seal.Entry(0o644, b"ticket") and after == before
    told, data = json.loads(feed.read_text(encoding="utf-8")), out.read_bytes()
    digest = base64.b64encode(hashlib.sha512(data).digest()).decode()
    assert told == {"version": "1.2.3", "files": [{"url": out.name, "sha512": digest, "size": len(data)}], "path": out.name, "sha512": digest, "releaseDate": "2026-12-24"}


def test_an_app_apple_does_not_know_gets_no_archive(tmp_path, monkeypatch):
    notarized, out = tmp_path / "notarized.zip", tmp_path / "out.zip"
    seal.write_zip(notarized, signed())
    monkeypatch.setattr(seal.subprocess, "run", lambda *_, **__: SimpleNamespace(returncode=1, stderr="no ticket"))
    with pytest.raises(seal.SealError, match="no notarization ticket"):
        seal.main(["staple", str(notarized), str(out), "--rcodesign", "tool"])
    assert not out.exists()


def developer_sign(team: str = "ABCDE12345", flags: int = 0x10000, cms: bytes = b"certificates", version: int = 0x20500):
    """Developer ID 로 한 서명의 꼴 - CodeDirectory 가 팀을 적고, 인증서로 한 서명이 곁에 있다."""
    def sign(data, identifier, entitlements=None, info=None, resources=None):
        if data[:4] == b"\xca\xfe\xba\xbe":
            return fat(*[sign(data[at : at + size].rstrip(b"\0"), identifier, entitlements, info, resources) for at, size in seal.slices(data)])
        count, size = struct.unpack_from("<II", data, 16)
        start = len(data) + 16
        head = data[:16] + struct.pack("<II", count + 1, size + 16) + data[24 : 32 + size] + struct.pack("<IIII", 0x1D, 16, start, 0) + data[32 + size :]
        names = identifier.encode() + b"\0" + team.encode() + b"\0"
        length = 52 + len(names) + 32
        directory = struct.pack(">IIIIIIIIIBBBBIII", 0xFADE0C02, length, version, flags, 52 + len(names), 52, 0, 1, start, 32, 2, 0, 12, 0, 0, 52 + len(identifier) + 1) + names + sha256(head)
        proof = struct.pack(">II", 0xFADE0B01, 8 + len(cms)) + cms
        return head + struct.pack(">IIIIIII", 0xFADE0CC0, 28 + length + len(proof), 2, 0, 28, 0x10000, 28 + length) + directory + proof
    return sign


def notarized(sign, code=None) -> dict:
    """서명한 앱에 그 앱의 표를 넣은 것. 표는 cdhash 를 바이트 그대로 담는다(공증한 공개 앱으로 확인했다)."""
    tree = build_app()
    for name in [name for name in tree if tree[name].link is None and seal.slices(tree[name].data)]:
        tree[name].data = sign(tree[name].data, name.rsplit("/", 1)[1])
    [found] = seal.cdhashes(tree[APP + "MacOS/Nabla"].data)
    tree[APP + "CodeResources"] = seal.Entry(0o644, b"s8ch" + (code or found) + b"rest")
    return tree


def test_an_app_signed_by_our_team_with_its_own_ticket_may_go_out(tmp_path, capsys):
    out = tmp_path / "nabla-mac-arm64.zip"
    seal.write_zip(out, notarized(developer_sign()))
    assert seal.main(["check", str(out), "--team", "ABCDE12345"]) == 0
    assert "Nabla.app: 9 programs signed by ABCDE12345, notarized" in capsys.readouterr().out
    with pytest.raises(seal.SealError, match="9 of 9 programs .* not signed by the team ZZZZZ99999"):
        seal.main(["check", str(out), "--team", "ZZZZZ99999"])
    with pytest.raises(seal.SealError, match="ten capital letters"):
        seal.main(["check", str(out), "--team", "Nabla Inc."])


@pytest.mark.parametrize("sign, why", [
    (fake_sign, "not signed by the team"),                              # ad hoc - 짓는 기계가 하는 서명
    (developer_sign(cms=b""), "not signed by the team"),                # 팀만 적고 인증서로 서명하지 않았다
    (developer_sign(flags=0), "the hardened runtime is off"),
    (lambda data, *_: data, "no sha256 signature"),
])
def test_an_app_that_would_not_open_on_a_persons_mac_is_refused(sign, why):
    tree = build_app()
    for name in [name for name in tree if tree[name].link is None and seal.slices(tree[name].data)]:
        tree[name].data = sign(tree[name].data, "x")
    with pytest.raises(seal.SealError, match=why):
        seal.check(tree, "ABCDE12345")


def test_one_unsigned_file_deep_inside_stops_the_app():
    tree = notarized(developer_sign())
    tree[APP + "Resources/engine/server/native.node"].data = macho(MODULE, b"native")
    with pytest.raises(seal.SealError, match="1 of 9 programs .*native.node: it has no sha256 signature"):
        seal.check(tree, "ABCDE12345")


def test_a_missing_ticket_or_one_of_another_app_is_refused():
    for tree in (notarized(developer_sign(), code=b"x" * 20), notarized(developer_sign())):
        if b"x" * 20 not in tree[APP + "CodeResources"].data:
            del tree[APP + "CodeResources"]
        with pytest.raises(seal.SealError, match="no notarization ticket of its own"):
            seal.check(tree, "ABCDE12345")
