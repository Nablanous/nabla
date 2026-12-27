"""설치본의 바이트코드 꾸러미(D781) - 짓는 쪽(`desktop/scripts/code_pack.py`)과 읽는 쪽(`backend/codepack.py`)을 함께 잰다.

임시 앱 층을 포장과 같은 인자로 컴파일해 묶고, 자식 파이썬으로 낱개일 때와 묶었을 때에 같은 것을 물어 맞댄다 - 모듈이 가리키는 자리, 추적(traceback), 소스 읽기,
확장 모듈의 우선. 꾸러미가 상했거나 이 파이썬의 것이 아니면 한 줄을 남기고 낱개 소스로 돈다. 두 층을 모두 실은 진짜 앱은 포장이 스스로 잰다(`code_pack.py check`).
우리만의 기술(D801)은 소스 없이 실린다 - 설치본의 어디에도 그 소스 · 주석 · 독스트링이 없고, 꾸러미가 없어도 돈다.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import marshal
import os
import py_compile
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from backend import codepack
from _paths import REPO_ROOT

BUILDER = REPO_ROOT / "desktop" / "scripts" / "code_pack.py"
EXTENSION = importlib.machinery.EXTENSION_SUFFIXES[0]
SOURCES = {
    "backend/tool.py": "def fail():\n    raise RuntimeError('from the tool')\n",
    "backend/part/__init__.py": "from backend.part.inner import VALUE\n",
    "backend/part/inner.py": "VALUE = 7\n",
    "backend/both.py": "KIND = 'module'\n",                  # 같은 이름의 모듈과 꾸러미가 함께 있으면 파이썬은 꾸러미를 고른다
    "backend/both/__init__.py": "KIND = 'package'\n",
    "backend/fast.py": "KIND = 'source'\n",                  # 같은 이름의 확장 모듈이 곁에 있으면 파이썬은 확장 모듈을 고른다
}
# 꾸러미에 드는 모듈 - 확장 모듈이 곁에 있는 `fast` 만 빠진다
BOTH, *OTHERS = sorted({name.removesuffix(".py").removesuffix("/__init__").replace("/", ".") for name in SOURCES if "fast" not in name})
# Windows 에서 `backend/__init__.py` 가 꾸러미를 건 다음에 부르는 둘
STARTERS = ("_program_lookup", "_winpair")
PROBE = """
import importlib.util, inspect, json, sys, traceback
import backend, backend.both, backend.part, backend.tool

def about(module):
    spec = module.__spec__
    return [module.__name__, module.__file__, list(getattr(module, "__path__", [])), module.__package__, spec.origin, spec.has_location, spec.parent]

try:
    backend.tool.fail()
except RuntimeError:
    trace = traceback.format_exc()
print(json.dumps({
    "same": {"modules": [about(sys.modules[name]) for name in ("backend", "backend.both", "backend.part", "backend.part.inner", "backend.tool")],
             "trace": trace, "source": inspect.getsource(backend.tool), "value": [backend.part.VALUE, backend.both.KIND],
             "fast": importlib.util.find_spec("backend.fast").origin},
    "packed": sorted(name for name, module in sys.modules.items() if type(getattr(module, "__loader__", None)).__module__ == "backend.codepack")}))
"""


def python(*args, cwd: Path) -> subprocess.CompletedProcess:
    env = {name: value for name, value in os.environ.items() if name != "PYTHONPATH"}
    return subprocess.run([sys.executable, "-X", "utf8", "-B", *map(str, args)], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)


def build(*args, cwd: Path) -> str:
    done = python(*args, cwd=cwd)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


@pytest.fixture
def app(tmp_path) -> Path:
    """꾸러미를 걸 진짜 두 파일과 시험용 모듈 몇이 든 앱 층 - 포장처럼 컴파일까지 했다."""
    layer = tmp_path / "app"
    for name, text in SOURCES.items():
        path = layer / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for name in ("__init__", "codepack", *STARTERS):
        shutil.copyfile(REPO_ROOT / "backend" / f"{name}.py", layer / "backend" / f"{name}.py")
    (layer / "backend" / f"fast{EXTENSION}").write_bytes(b"an extension module of this Python")
    # `desktop/scripts/bytecode.mjs` 의 `compileLayer` 와 같은 인자
    build("-m", "compileall", "-f", "-q", "-s", ".", "-p", "nabla/app", "--invalidation-mode", "unchecked-hash", os.path.join(".", "backend"), cwd=layer)
    return layer


def pack(app: Path, *hidden: str) -> Path:
    build(BUILDER, "pack", ".", ".", "--keep", "backend", "--keep", "backend.codepack",
          *(part for pattern in hidden for part in ("--compiled-only", pattern)), cwd=app)
    return app / codepack.NAME


def ask(app: Path) -> tuple[dict, str]:
    done = python("-c", PROBE, cwd=app)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout), done.stderr


def test_a_packed_layer_answers_like_the_loose_files(app):
    loose, _ = ask(app)
    assert loose["packed"] == [] and loose["same"]["fast"].endswith(EXTENSION)
    pack(app)
    packed, errors = ask(app)
    assert packed["same"] == loose["same"] and errors == ""
    assert [name for name in packed["packed"] if name.removeprefix("backend.") not in STARTERS] == [BOTH, *OTHERS]
    assert "raise RuntimeError('from the tool')" in packed["same"]["trace"]             # 추적이 진짜 소스의 줄을 보인다


def test_the_pack_replaces_the_loose_bytecode_and_leaves_the_sources(app):
    sources = {path.relative_to(app) for path in app.rglob("*.py")}
    pack(app)
    left = {path.name.split(".")[0] for path in app.rglob("*.pyc")}
    assert left == {"__init__", "codepack"} and len(list(app.rglob("*.pyc"))) == 2      # 꾸러미를 걸기 전에 읽히는 둘
    assert {path.relative_to(app) for path in app.rglob("*.py")} == sources
    rows, _roots = codepack.read(str(app))
    assert set(rows) == {"backend", "backend.codepack", BOTH, *OTHERS, *(f"backend.{name}" for name in STARTERS)} and rows[BOTH][1]    # `both` 는 꾸러미(`__init__`) 쪽이다


METHOD = {
    "backend/method/__init__.py": "",
    "backend/method/rank.py": '"""a docstring about our method"""\n\n\ndef rank(rows):\n    """another word on it"""\n    # a comment on why\n    return sorted(rows)\n\n\ndef fail():\n    raise RuntimeError("from our method")\n',
    "backend/method_kit.py": "from backend.method.rank import rank\nFIRST = rank([3, 1])[0]\n",
}
WORDS = (b"a docstring about our method", b"another word on it", b"a comment on why")
METHOD_PROBE = """
import json, sys, traceback
import backend.method_kit
from backend.method import rank

try:
    rank.fail()
except RuntimeError:
    trace = traceback.format_exc()
print(json.dumps([backend.method_kit.FIRST, rank.__doc__, rank.rank.__doc__, trace, type(rank.__loader__).__name__]))
"""


@pytest.fixture
def app_with_our_method(app) -> Path:
    for name, text in METHOD.items():
        path = app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    build("-m", "compileall", "-f", "-q", "-s", ".", "-p", "nabla/app", "--invalidation-mode", "unchecked-hash", os.path.join(".", "backend"), cwd=app)
    return app


def test_our_own_methods_ship_without_their_source_and_words(app_with_our_method):
    app = app_with_our_method
    file = pack(app, "backend/method/*", "backend/method_*.py")
    left = {path.relative_to(app).as_posix() for path in app.rglob("*") if path.is_file() and "method" in path.as_posix().removeprefix(app.as_posix())}
    assert left == {name + "c" for name in METHOD}                                    # 소스 자리에 바이트코드만 남는다
    assert [path for path in app.rglob("*") if path.is_file() for word in WORDS if word in path.read_bytes()] == []
    assert (app / "backend/tool.py").is_file()                                        # 다른 모듈의 소스는 그대로다
    # 꾸러미로도, 꾸러미가 상했을 때 낱개로도 같은 답을 한다. 추적은 자리를 말하지만 줄의 글은 없다
    for loader in ("_Source", "SourcelessFileLoader"):
        done = python("-c", METHOD_PROBE, cwd=app)
        assert done.returncode == 0, done.stderr
        first, module_doc, function_doc, trace, used = json.loads(done.stdout)
        assert (first, module_doc, function_doc, used) == (1, None, None, loader)
        assert "rank.py" in trace and "RuntimeError: from our method" in trace and "raise" not in trace
        file.write_bytes(b"")


@pytest.mark.parametrize("hidden, why", [
    (("backend/gone_*.py",), "matches no source"),
    (("backend/method/*", "backend/method_kit.py", "backend/not-a-module.py"), "would ship as source"),
], ids=["a pattern that matches nothing", "a source that no module replaces"])
def test_packing_stops_before_a_hidden_source_could_ship(app_with_our_method, hidden, why):
    app = app_with_our_method
    (app / "backend" / "not-a-module.py").write_text("", encoding="utf-8")
    done = python(BUILDER, "pack", ".", ".", *(part for pattern in hidden for part in ("--compiled-only", pattern)), cwd=app)
    assert done.returncode != 0 and why in done.stderr
    assert not (app / codepack.NAME).exists()


def test_the_same_bytecode_makes_the_same_pack(app, tmp_path):
    twin = tmp_path / "twin" / "app"
    shutil.copytree(app, twin)
    assert pack(app).read_bytes() == pack(twin).read_bytes()


@pytest.mark.parametrize("damage", [
    lambda data: b"",
    lambda data: data[:-1],
    lambda data: data + b"\0",
    lambda data: b"OTHERPK9" + data[8:],
    lambda data: data[:8] + bytes(4) + data[12:],
], ids=["empty", "cut short", "too long", "another format", "another Python"])
def test_a_pack_that_cannot_be_used_leaves_the_app_to_its_sources(app, damage):
    loose, _ = ask(app)
    file = pack(app)
    file.write_bytes(damage(file.read_bytes()))
    seen, errors = ask(app)
    assert seen["same"] == loose["same"] and seen["packed"] == []
    assert errors.count("\n") == 1 and f"{codepack.NAME} is not used" in errors


def test_a_part_of_the_same_name_from_another_place_is_not_mixed_in(app, tmp_path):
    """부모 꾸러미가 다른 폴더의 것이면 그 하위 모듈도 그 폴더에서 온다."""
    other = tmp_path / "other" / "part"
    other.mkdir(parents=True)
    (other / "__init__.py").write_text("", encoding="utf-8")
    (other / "inner.py").write_text("VALUE = 'the other one'\n", encoding="utf-8")
    pack(app)
    code = ("import importlib.util, sys\n"
            "import backend\n"
            f"spec = importlib.util.spec_from_file_location('backend.part', {str(other / '__init__.py')!r}, submodule_search_locations=[{str(other)!r}])\n"
            "part = sys.modules['backend.part'] = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(part)\n"
            "from backend.part import inner\n"
            "print(inner.VALUE)\n")
    assert build("-c", code, cwd=app).strip() == "the other one"


@pytest.fixture
def library(tmp_path) -> Path:
    """표준 라이브러리 묶음만 있는 파이썬 층 - 소스 없이 바이트코드만 압축하지 않고 담는다(`stage-runtime.mjs` 의 `ZIP_STDLIB`)."""
    layer = tmp_path / "python"
    layer.mkdir()
    with zipfile.ZipFile(layer / "lib.zip", "w") as archive:
        for name, text in {"zipped.py": "KIND = 'zipped'\n", "zipkit/__init__.py": "", "zipkit/part.py": "def where():\n    return __file__\n"}.items():
            source, compiled = tmp_path / "source.py", tmp_path / "source.pyc"
            source.write_text(text, encoding="utf-8")
            py_compile.compile(str(source), cfile=str(compiled), dfile=f"nabla/stdlib/{name}", doraise=True, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
            archive.writestr(zipfile.ZipInfo(name + "c"), compiled.read_bytes(), zipfile.ZIP_STORED)
    return layer


def test_the_standard_library_is_read_in_place_inside_its_archive(app, library):
    pack(app)                                                # 앱 층의 꾸러미가 있어야 읽는 쪽이 걸린다
    code = ("import json, sys\n"
            f"sys.prefix = {str(library)!r}\n"
            f"sys.path.append({str(library / 'lib.zip')!r})\n"
            "import backend, zipped, zipkit.part\n"
            "print(json.dumps([[m.__name__, m.__file__, list(getattr(m, '__path__', [])), m.__package__] for m in (zipped, zipkit, zipkit.part)] + [zipkit.part.where()]))\n"
            "print(type(zipped.__loader__).__name__)\n")
    from_zip = build("-c", code, cwd=app).splitlines()
    before = (library / "lib.zip").read_bytes()
    build(BUILDER, "pack", ".", "lib.zip", cwd=library)
    from_pack = build("-c", code, cwd=app).splitlines()
    assert (library / "lib.zip").read_bytes() == before
    assert from_pack[0] == from_zip[0]
    assert from_zip[1] == "zipimporter" and from_pack[1] == "_Archived"
    # 다시 만든 묶음은 색인이 가리키는 자리와 다르다 - 그 층의 꾸러미를 쓰지 않는다
    with zipfile.ZipFile(library / "lib.zip", "a") as archive:
        archive.writestr("note.txt", "later")
    done = python("-c", code, cwd=app)
    assert done.stdout.splitlines()[1] == "zipimporter" and "is not used" in done.stderr


def test_a_running_app_does_not_keep_an_update_from_moving_its_folder(app, library):
    """업데이트는 설치 폴더의 `resources` 를 통째로 옮긴 뒤 새 판을 푼다. 그때 도는 파이썬이 꾸러미를 걸어 두고 있어도 옮겨지고, 그 파이썬은 끝까지 제 코드로 돈다."""
    pack(app)
    build(BUILDER, "pack", ".", "lib.zip", cwd=library)
    code = (f"import sys\nsys.prefix = {str(library)!r}\n"
            f"sys.path.append({str(library / 'lib.zip')!r})\n"
            "import backend\n"
            "print('running', flush=True)\n"
            "sys.stdin.read()\n"
            "import backend.tool, zipped\n"
            "print(type(backend.tool.__loader__).__module__, type(zipped.__loader__).__module__, zipped.KIND)\n")
    env = {name: value for name, value in os.environ.items() if name != "PYTHONPATH"}
    running = subprocess.Popen([sys.executable, "-X", "utf8", "-B", "-c", code], cwd=app.parent, env={**env, "PYTHONPATH": str(app)},
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert running.stdout.readline().strip() == "running"
        for layer in (app, library):
            (layer / codepack.NAME).rename(layer / "renamed.pack")
            layer.rename(layer.with_name(layer.name + "-old"))
        answer, _ = running.communicate(timeout=30)
        assert answer.split() == ["backend.codepack", "backend.codepack", "zipped"]
    finally:
        running.kill()


@pytest.mark.skipif(os.name != "nt", reason="only Windows keeps an open file from being moved")
def test_a_confined_process_that_may_not_name_things_still_reads_the_pack(app, monkeypatch):
    import _winapi

    def refused(*args):
        raise PermissionError(13, "Access is denied")

    pack(app)
    expected = sorted(codepack.read(str(app))[0])
    monkeypatch.setattr(_winapi, "CreateFileMapping", refused)
    assert sorted(codepack.read(str(app))[0]) == expected


def test_a_compressed_archive_cannot_be_packed(library):
    with zipfile.ZipFile(library / "lib.zip", "a") as archive:
        archive.writestr(zipfile.ZipInfo("late.pyc"), importlib.util.MAGIC_NUMBER + bytes([1, 0, 0, 0]) + bytes(8) + marshal.dumps(compile("", "late", "exec")), zipfile.ZIP_DEFLATED)
    done = python(BUILDER, "pack", ".", "lib.zip", cwd=library)
    assert done.returncode != 0 and "is compressed" in done.stderr
    assert not (library / codepack.NAME).exists()


def test_a_checkout_without_a_pack_does_not_load_the_reader():
    assert not (REPO_ROOT / codepack.NAME).exists()
    assert build("-c", "import sys, backend; print('backend.codepack' in sys.modules)", cwd=REPO_ROOT).strip() == "False"


def test_packaging_builds_and_requires_the_file_the_app_reads():
    scripts = REPO_ROOT / "desktop" / "scripts"
    assert f"export const CODE_PACK = '{codepack.NAME}'" in (scripts / "bytecode.mjs").read_text(encoding="utf-8")
    required = (scripts / "before-pack.cjs").read_text(encoding="utf-8")
    for layer in ("app", "python"):
        assert f"['staging', '{layer}', '{codepack.NAME}']" in required
    assert f'"{codepack.NAME}"' in (REPO_ROOT / "backend" / "__init__.py").read_text(encoding="utf-8")


# ── 설치 마무리(D875) - 설치 파일은 꾸러미와 미리 압축한 화면 대신 재료와 지시서를 싣고, 그 PC 가 만든다 ─────────────────────
FINISHER = REPO_ROOT / "backend" / "install_finish.py"
SCREENS = {"assets/main-0123abcd.js": b"export const one = 1\n" * 400, "assets/office-0123abcd.wasm": b"\0asm" + bytes(range(256)) * 20}


@pytest.fixture
def resources(tmp_path, app_with_our_method, library) -> Path:
    """다 구운 앱의 `resources` - 꾸러미를 지닌 두 층과 미리 압축한 화면."""
    pack(app_with_our_method, "backend/method/*", "backend/method_*.py")
    build(BUILDER, "pack", ".", "lib.zip", cwd=library)
    whole = tmp_path / "resources"
    whole.mkdir()
    for layer in ("app", "python"):
        (tmp_path / layer).rename(whole / layer)
    dist = whole / "app" / "frontend" / "dist"
    for name, data in {**SCREENS, "assets/noise-0123abcd.js": os.urandom(2000)}.items():
        (dist / name).parent.mkdir(parents=True, exist_ok=True)
        (dist / name).write_bytes(data)
    done = subprocess.run([sys.executable, "-X", "utf8", "-B", str(FINISHER), "screens", str(dist)], capture_output=True, text=True, check=True,
                          input=json.dumps([*SCREENS, "assets/noise-0123abcd.js"]))
    sizes = json.loads(done.stdout)
    assert set(sizes) == set(SCREENS)                                                 # 줄지 않는 파일은 그대로 둔다
    (dist / ".nabla-br-meta.json").write_text(json.dumps({"schema": 1, "files": sizes}), encoding="utf-8")
    return whole


@pytest.fixture
def carried(resources, tmp_path) -> Path:
    """설치 프로그램이 막 다 푼 모양."""
    extra, unpacked = tmp_path / "extra", tmp_path / "unpacked"
    extra.mkdir()
    left = json.loads(build(FINISHER, "unfinish", resources, extra, cwd=tmp_path))
    shutil.copytree(resources, unpacked)
    for name in left:
        (unpacked / name).unlink()
    shutil.copytree(extra, unpacked, dirs_exist_ok=True)
    assert not list(unpacked.rglob(codepack.NAME)) and not list(unpacked.rglob("*.br"))
    return unpacked


def assert_same_app(got: Path, want: Path) -> None:
    """꾸러미 둘은 코드로, 나머지는 바이트로 같다."""
    files = [{path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file() and path.name != codepack.NAME} for root in (got, want)]
    assert files[0] == files[1]
    for layer in ("app", "python"):
        hidden = [part for pattern in ("backend/method/*", "backend/method_*.py") for part in ("--compiled-only", pattern)] if layer == "app" else []
        assert "the same" in build(BUILDER, "compare", got / layer, want / layer, *hidden, cwd=want)


def test_a_finished_installation_is_the_app_that_was_packed(carried, resources):
    build(FINISHER, "finish", carried, cwd=carried)
    assert_same_app(carried, resources)
    before = {path: path.stat().st_mtime_ns for path in carried.rglob("*") if path.is_file()}
    build(FINISHER, "finish", carried, cwd=carried)                                   # 다시 불러도 할 일이 없다
    assert {path: path.stat().st_mtime_ns for path in carried.rglob("*") if path.is_file()} == before


def test_an_installation_that_lost_its_power_starts_and_is_finished_the_next_time(carried, resources, tmp_path):
    """새 파일이 제 이름을 얻는 순간마다 끊어 본다 - 그때마다 앱은 온전하고, 다시 부르면 끝까지 간다."""
    import brotli
    from backend import install_finish

    cut = ("import os, runpy, sys\n"
           "left, real = [int(sys.argv.pop(1))], os.replace\n"
           "def replace(*args):\n"
           "    if not left[0]: os._exit(9)\n"
           "    left[0] -= 1\n"
           "    real(*args)\n"
           "os.replace = replace\n"
           "sys.argv.pop(0)\n"
           "runpy.run_path(sys.argv[0], run_name='__main__')\n")
    stops = 0
    while True:
        tree = tmp_path / f"cut-{stops}"
        shutil.copytree(carried, tree)
        done = python("-c", cut, stops, FINISHER, "finish", tree, "--workers", "1", cwd=tmp_path)
        if done.returncode == 0:
            break
        assert done.returncode == 9 and (tree / install_finish.ORDER).is_file(), done.stderr
        for name, data in SCREENS.items():
            plain, small = tree / "app/frontend/dist" / name, tree / "app/frontend/dist" / f"{name}.br"
            assert (plain.read_bytes() if plain.is_file() else brotli.decompress(small.read_bytes())) == data
        method = python("-c", METHOD_PROBE, cwd=tree / "app")
        assert method.returncode == 0 and method.stderr == "" and json.loads(method.stdout)[0] == 1
        assert len(list(tree.rglob(f"*{install_finish.HALF}"))) in (1, 2)             # 쓰다 만 것 - 꾸러미와 화면을 나란히 쓰므로 하나나 둘이다
        build(FINISHER, "finish", tree, cwd=tmp_path)
        assert_same_app(tree, resources)
        stops += 1
    assert stops == 4                                                                 # 꾸러미 둘 · 화면 둘


def test_an_installation_is_finished_where_no_helper_process_may_start(carried, resources, monkeypatch, capsys):
    from backend import install_finish

    def blocked(_count):
        raise PermissionError("blocked by policy")

    monkeypatch.setattr(install_finish, "ProcessPoolExecutor", blocked)
    assert install_finish.finish(carried, 2) is True
    assert "compiling without helpers" in capsys.readouterr().err
    assert_same_app(carried, resources)


def test_the_installer_check_notices_a_shipped_source_or_docstring(resources, tmp_path):
    ask_for = ("--compiled-only", "backend/method/*")
    leaked = tmp_path / "leaked"
    shutil.copytree(resources / "app", leaked)
    (leaked / "backend/method/rank.py").write_text(METHOD["backend/method/rank.py"], encoding="utf-8")
    done = python(BUILDER, "compare", leaked, resources / "app", *ask_for, cwd=tmp_path)
    assert done.returncode != 0 and "rank.py" in done.stderr
    # 소스는 없어도 독스트링이 남은 바이트코드
    py_compile.compile(str(leaked / "backend/method/rank.py"), cfile=str(leaked / "backend/method/rank.pyc"), dfile="nabla/app/backend/method/rank.py", doraise=True,
                       invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    (leaked / "backend/method/rank.py").unlink()
    done = python(BUILDER, "compare", leaked, resources / "app", *ask_for, cwd=tmp_path)
    assert done.returncode != 0 and "rank" in done.stderr
