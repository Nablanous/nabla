"""맥 앱 확인의 파이썬 조각(D832) - `smoke.mjs` 가 앱에 든 파이썬으로 돌린다. 답은 JSON 한 줄이다.

    python3.12 -X utf8 -B smoke_pieces.py modules            앱에 든 확장 모듈을 모두 불러 본다
    python3.12 -X utf8 -B smoke_pieces.py path               로그인 셸의 PATH 를 읽은 뒤의 PATH
    python3.12 -X utf8 -B smoke_pieces.py machine            이 프로세스의 신원과 기계의 부하, 이 맥의 이름
    python3.12 -X utf8 -B smoke_pieces.py display            화면을 앱의 창이 다 드는 크기로 바꾼다(러너는 1024x768 로 켜진다)
    python3.12 -X utf8 -B smoke_pieces.py keychain           키체인에 시험 값을 넣고 읽고 지운다
    python3.12 -X utf8 -B smoke_pieces.py door <포트> ...    그 포트에 이어 상대의 주인을 재고, 비밀을 싣는 클라이언트로 부른다
"""
import importlib
import json
import os
import socket
import sys
import time
from pathlib import Path

SECRET = "smoke-secret-that-must-not-leave"


def modules():
    lib = Path(sys.prefix) / "Lib"
    found = {}
    for file in sorted(lib.rglob("*.so")):
        root = next(base for base in (lib / "lib-dynload", lib / "site-packages") if file.is_relative_to(base))
        name = ".".join((*file.relative_to(root).parent.parts, file.name.split(".", 1)[0]))
        try:
            if name.startswith("psycopg_binary."):
                importlib.import_module("psycopg")          # 이 꾸러미의 모듈은 psycopg 가 부르는 차례로만 뜬다
            importlib.import_module(name)
            found[name] = None
        except Exception as exc:  # noqa: BLE001 - 하나가 뜨지 않아도 나머지를 잰다
            found[name] = f"{type(exc).__name__}: {exc}"[:300]
    import decimal
    import pyexpat
    import sqlite3
    import ssl

    # 뒤의 넷은 고지 글(`desktop/notice-texts/manifest-mac.json`)이 말하는 판과 눈으로 맞대라고 적는다
    return {"loaded": sorted(name for name, problem in found.items() if problem is None),
            "problems": {name: problem for name, problem in found.items() if problem}, "openssl": ssl.OPENSSL_VERSION, "sqlite": sqlite3.sqlite_version,
            "expat": pyexpat.EXPAT_VERSION, "mpdecimal": decimal.__libmpdec_version__}


def path():
    from backend import hostpath

    before, started = os.environ.get("PATH", ""), time.monotonic()
    answer = hostpath.refresh_path()
    return {"before": before, "after": os.environ.get("PATH", ""), "answer": answer, "refreshed": hostpath.path_refreshed(),
            "ms": round((time.monotonic() - started) * 1000)}


def machine():
    from backend import _macos, connect_store, procinfo, system_load
    from backend.labs.hosts import local

    alive, started = _macos.process(os.getpid())
    return {"alive": alive, "age": round(time.time() - (started or 0), 1), "image": _macos.image(os.getpid()), "executable": sys.executable,
            "other_user": _macos.process(1), "identity": procinfo.self_identity("smoke"), "load": system_load.snapshot(),
            "names": {"host": socket.gethostname(), "device": connect_store._default_device_name(), "labs": local.computer_name(), "chip": local._cpu_model()}}


def display(width=1440, height=900):
    import ctypes
    from ctypes import byref, c_int32, c_long, c_size_t, c_uint32, c_void_p

    screens = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    lists = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    for call, answer, *given in ((screens.CGMainDisplayID, c_uint32), (screens.CGDisplayCopyAllDisplayModes, c_void_p, c_uint32, c_void_p),
                                 (screens.CGDisplayModeGetWidth, c_size_t, c_void_p), (screens.CGDisplayModeGetHeight, c_size_t, c_void_p),
                                 (screens.CGBeginDisplayConfiguration, c_int32, c_void_p),
                                 (screens.CGConfigureDisplayWithDisplayMode, c_int32, c_void_p, c_uint32, c_void_p, c_void_p),
                                 (screens.CGCompleteDisplayConfiguration, c_int32, c_void_p, c_uint32),
                                 (lists.CFArrayGetCount, c_long, c_void_p), (lists.CFArrayGetValueAtIndex, c_void_p, c_void_p, c_long)):
        call.restype, call.argtypes = answer, given
    main = screens.CGMainDisplayID()
    modes = screens.CGDisplayCopyAllDisplayModes(main, None)
    sizes = {}
    for index in range(lists.CFArrayGetCount(modes) if modes else 0):
        mode = lists.CFArrayGetValueAtIndex(modes, index)
        sizes.setdefault((screens.CGDisplayModeGetWidth(mode), screens.CGDisplayModeGetHeight(mode)), mode)
    wanted = min((size for size in sizes if size[0] >= width and size[1] >= height), default=None)
    answers = []
    if wanted:
        change = c_void_p()
        answers = [screens.CGBeginDisplayConfiguration(byref(change)), screens.CGConfigureDisplayWithDisplayMode(change, main, sizes[wanted], None),
                   screens.CGCompleteDisplayConfiguration(change, 1)]          # 1 은 로그인해 있는 동안이다 - 그보다 짧은 것은 이 프로세스와 함께 끝난다
    return {"sizes": sorted(sizes), "wanted": wanted, "answers": answers}


def keychain():
    import keyring

    backend = keyring.get_keyring()
    name, value = "local.nabla.desktop.smoke", f"smoke-{os.getpid()}"
    keyring.set_password(name, "smoke", value)
    try:
        same = keyring.get_password(name, "smoke") == value
    finally:
        keyring.delete_password(name, "smoke")
    return {"backend": f"{type(backend).__module__}.{type(backend).__name__}", "same": same, "gone": keyring.get_password(name, "smoke") is None}


def door(*ports):
    from backend import connect_client, loopback_peer

    answers = {}
    for port in ports:
        row = {}
        with socket.create_connection(("127.0.0.1", int(port)), timeout=5) as sock:
            started = time.monotonic()
            row["owned"], row["ms"] = loopback_peer.owned_by_me(sock), round((time.monotonic() - started) * 1000, 1)
            row["pid"] = loopback_peer.peer_pid(sock)
            # 다른 컴퓨터에서 오는 연결(`connect_client`)이 엔진의 포트를 못 박고 이을 때마다 다시 재는 길
            row["listener"] = pinned = connect_client._resolve_owned_loopback_listener_identity("127.0.0.1", int(port))
            row["pinned"] = pinned and connect_client._verify_loopback_peer(sock, expected_pid=pinned[0], expected_process_token=pinned[1])
        try:
            with loopback_peer.owned_client(5) as client:
                row["client"] = client.get(f"http://127.0.0.1:{port}/", headers={"x-smoke-secret": SECRET}).status_code
        except Exception as exc:  # noqa: BLE001 - 거절의 이름이 답이다
            row["client"] = type(exc).__name__
        answers[port] = row
    return answers


if __name__ == "__main__":
    jobs = {"modules": modules, "path": path, "machine": machine, "display": display, "keychain": keychain, "door": door}
    print(json.dumps(jobs[sys.argv[1]](*sys.argv[2:]), default=str), flush=True)
