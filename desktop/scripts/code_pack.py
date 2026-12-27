"""스테이징한 층의 바이트코드를 `code.pack` 하나로 모은다(D781). 읽는 쪽은 `backend/codepack.py` 이고, 형식(머리 · 색인)도 그 파일이 정한다.

    python code_pack.py pack <층> <모듈 뿌리>... [--keep <모듈 이름의 꼴>]... [--compiled-only <층 안의 경로의 꼴>]...
    python code_pack.py check <앱 층>
    python code_pack.py compare <층> <층> [--compiled-only <층 안의 경로의 꼴>]...

`pack` 은 `compileall` 이 끝난 층에서 그 층의 파이썬으로 돈다(`bytecode.mjs` 의 `packLayer`). 모듈 뿌리는 import 가 시작하는 폴더(층 안의 상대 경로, 층
자체면 `.`)이거나 표준 라이브러리 묶음(`.zip`)이고, `sys.path` 와 같은 차례로 준다 - 같은 이름이 둘이면 앞의 것이 이긴다.

- **폴더**의 `__pycache__/*.pyc` 는 꾸러미로 옮기고 지운다. `--keep` 에 맞는 모듈만 낱개로도 남긴다 - 꾸러미를 걸기 전에 읽히는 것들이다(`backend` 를 부르지
  않는 훅이 쓰는 표준 라이브러리, `backend` 보다 먼저 부르는 `httpx`). 소스는 건드리지 않는다
- **우리만의 기술**(`--compiled-only`, D801)은 소스를 싣지 않는다. 설치본은 누구나 받는 공개물이다. 독스트링과 `assert` 를 뺀 바이트코드를 꾸러미에 넣고 같은 것을
  소스가 있던 자리에 `x.pyc` 로 둔다 - 꾸러미를 못 쓸 때 파이썬이 소스 없이 읽는 자리다. 소스가 하나라도 남거나 꼴에 맞는 것이 없으면 멈춘다
- **묶음**은 옮기지 않는다. 파이썬이 뜨는 데 그 파일이 필요하므로, 압축하지 않은 묶음 안의 자리만 색인에 적는다
- 같은 이름의 확장 모듈(`.pyd` · `.so`)이 곁에 있으면 파이썬은 늘 그쪽을 고른다(`sqlalchemy` 의 `*_cy`). 그런 바이트코드는 꾸러미에 넣지 않는다

색인은 이름순이고 같은 바이트코드면 같은 바이트다 - 업데이트의 차등 다운로드가 바뀌지 않은 층을 건너뛴다.

`check` 는 싣는 앱을 실제로 import 해서 두 층의 꾸러미가 걸리는지, 든 모듈이 모두 그 자리의 파일을 가리키고 코드로 풀리는지 잰다.

`compare` 는 설치 파일을 풀어 마무리한 층(D875, `backend/install_finish.py`)의 꾸러미가 포장이 만든 것과 같은 코드인지 잰다. `marshal` 의 바이트는 프로세스마다 다를 수 있어
(참조 표시) 풀어서 맞댄다. `--compiled-only` 를 주면 첫 층에 우리만의 기술의 소스와 독스트링이 하나도 없는지도 잰다.
"""
import argparse
import importlib.machinery
import importlib.util
import inspect
import marshal
import py_compile
import sys
import types
import zipfile
from fnmatch import fnmatchcase
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
UNCHECKED = (1).to_bytes(4, "little")            # PEP 552 - 소스를 재지 않는 바이트코드. 포장이 짓는 것은 이것뿐이다
CACHE_TAIL = f".{sys.implementation.cache_tag}.pyc"


def beside(name):
    """이 커밋의 `backend/<name>.py` - 런타임 층을 구울 때는 앱 층이 아직 없어 파일로 부른다"""
    spec = importlib.util.spec_from_file_location(f"nabla_{name}", BACKEND / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def body(data, where):
    """`.pyc` 의 머리를 확인하고 코드만"""
    if data[:4] != importlib.util.MAGIC_NUMBER or data[4:8] != UNCHECKED:
        raise SystemExit(f"not unchecked-hash bytecode of this Python: {where}")
    return data[16:]


def importable(parts):
    return bool(parts) and all(part.isidentifier() for part in parts)


def folder_modules(root):
    """폴더 뿌리의 `(모듈 이름, 꾸러미인가, .pyc)`. import 할 수 없는 이름은 건너뛴다(낱개로 남는다)"""
    for cached in sorted(root.rglob("__pycache__/*" + CACHE_TAIL)):
        name = cached.name[:-len(CACHE_TAIL)]
        folder = cached.parent.parent
        package = name == "__init__"
        parts = folder.relative_to(root).parts + (() if package else (name,))
        if importable(parts):
            if not (folder / f"{name}.py").is_file():
                raise SystemExit(f"bytecode without its source: {cached}")
            yield ".".join(parts), package, cached


def compile_alone(source, cached):
    """소스 없이 싣는 모듈의 바이트코드를 `x.py` 곁의 `x.pyc` 로. 추적에 찍힐 이름은 `compileall` 이 적은 것을 잇는다"""
    alone = source.with_suffix(".pyc")
    name = marshal.loads(body(cached.read_bytes(), cached)).co_filename
    py_compile.compile(str(source), cfile=str(alone), dfile=name, doraise=True, optimize=2,
                       invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    return body(alone.read_bytes(), alone)


def shadowed(cached):
    """같은 이름의 확장 모듈이 곁에 있는가 - 파이썬은 소스보다 확장 모듈을 먼저 고른다"""
    stem = cached.name[:-len(CACHE_TAIL)]
    return any((cached.parent.parent / (stem + tail)).is_file() for tail in importlib.machinery.EXTENSION_SUFFIXES)


def archive_modules(path):
    """압축하지 않은 묶음의 `(모듈 이름, 꾸러미인가, 코드의 시작, 끝)`"""
    raw = path.read_bytes()
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if info.compress_type != zipfile.ZIP_STORED:
                raise SystemExit(f"{path.name} is compressed: {info.filename}")
            parts = info.filename.removesuffix(".pyc").split("/")
            package = parts[-1] == "__init__"
            if package:
                parts.pop()
            if not info.filename.endswith(".pyc") or not importable(parts):
                continue
            # 이름 · 덧붙임의 길이는 그 항목 앞의 머리에서 읽는다 - 목록의 것과 다를 수 있다
            head = info.header_offset
            start = head + 30 + int.from_bytes(raw[head + 26:head + 28], "little") + int.from_bytes(raw[head + 28:head + 30], "little")
            code = body(raw[start:start + info.file_size], info.filename)
            yield ".".join(parts), package, start + 16, start + 16 + len(code)


def pack(layer, roots, keep, compiled_only=()):
    finisher = beside("install_finish")
    hidden = {}                                  # 싣지 않을 소스 → 바이트코드를 지었는가
    for pattern in compiled_only:
        hits = [source for source in layer.rglob("*.py") if fnmatchcase(source.relative_to(layer).as_posix(), pattern)]
        if not hits:
            raise SystemExit(f"--compiled-only {pattern} matches no source in {layer}")
        hidden.update(dict.fromkeys(hits, False))
    found = {}                                   # 모듈 이름 → (뿌리 번호, 꾸러미인가, 코드 또는 (시작, 끝))
    where = []
    spent = []
    for number, root in enumerate(roots):
        path = layer if root == "." else layer / root
        if path.suffix == ".zip":
            where.append((root, path.stat().st_size))
            for name, package, start, end in archive_modules(path):
                found.setdefault(name, (number, package, (start, end)))
            continue
        where.append(("" if root == "." else root, 0))
        mine = {}
        for name, package, cached in folder_modules(path):
            source = cached.parent.parent / (cached.name[:-len(CACHE_TAIL)] + ".py")
            if source in hidden:
                code = compile_alone(source, cached)
                hidden[source] = True
                spent += [cached, source]
            else:
                code = body(cached.read_bytes(), cached)
                if not any(fnmatchcase(name, pattern) for pattern in keep):
                    spent.append(cached)
            # 한 폴더에 `x.py` 와 `x/` 가 함께 있으면 파이썬은 꾸러미를 고른다
            if not shadowed(cached) and (package or name not in mine):
                mine[name] = (number, package, code)
        for name, row in mine.items():
            found.setdefault(name, row)

    if not all(hidden.values()):
        raise SystemExit(f"would ship as source: {sorted(str(source) for source, done in hidden.items() if not done)}")

    modules, total = finisher.write_pack(layer, where, found)

    for cached in spent:
        cached.unlink()
    for folder in {cached.parent for cached in spent if cached.parent.name == "__pycache__"}:
        if not any(folder.iterdir()):
            folder.rmdir()
    print(f"{layer.name}: {modules} modules, {total / 1e6:.1f} MB; {len(spent) - len(hidden)} loose bytecode files removed, {len(hidden)} modules without their source")


def check(app):
    sys.path.insert(0, str(app))
    sys.modules.pop("backend", None)
    from backend import codepack

    finders = [finder for finder in sys.meta_path if isinstance(finder, codepack.Finder)]
    if len(finders) != 1 or len(finders[0].layers) != 2:
        raise SystemExit(f"the shipped app does not read both packs (app {app}, Python {sys.prefix})")
    count = 0
    for rows, _roots in finders[0].layers:
        for name in rows:
            parent = name.rpartition(".")[0]
            spec = finders[0].find_spec(name)
            file = Path(spec.origin)
            if file.suffix == ".py" and not file.is_file() and not file.with_suffix(".pyc").is_file():
                raise SystemExit(f"{name} points at a file that is not there: {file}")
            if spec.loader.get_code(name) is None or (parent and spec.parent != (name if spec.submodule_search_locations else parent)):
                raise SystemExit(f"{name} does not load from its pack")
            count += 1
    print(f"both packs are in use: {count} modules")


def walk_code(code):
    yield code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from walk_code(const)


def documented(code):
    """독스트링이 남은 코드의 이름들 - 모듈 · 클래스는 `__doc__` 에 담고, 함수는 첫 상수가 글이다(이름이 `<` 로 시작하는 것은 독스트링을 가질 수 없다)"""
    return [part.co_name for part in walk_code(code)
            if "__doc__" in part.co_names or (part.co_flags & inspect.CO_OPTIMIZED and not part.co_name.startswith("<") and isinstance(part.co_consts[0], str))]


def compare(one, two, compiled_only):
    layout = beside("codepack")
    packs = [layout.index(layout.whole(str(layer))) for layer in (one, two)]
    if packs[0][0] != packs[1][0] or list(packs[0][1]) != list(packs[1][1]):
        raise SystemExit(f"{one} and {two} do not pack the same modules")
    for name, (number, package, start, end) in packs[0][1].items():
        other = packs[1][1][name]
        if (number, bool(package)) != (other[0], bool(other[1])):
            raise SystemExit(f"{name} is in another place in {two}")
        if packs[0][0][number][1]:                          # 묶음(python312.zip) 안의 자리 - 묶음은 층의 파일로 따로 맞댄다
            if (start, end) != tuple(other[2:]):
                raise SystemExit(f"{name} points elsewhere in {two}")
            continue
        mine, theirs = marshal.loads(packs[0][2][start:end]), marshal.loads(packs[1][2][other[2]:other[3]])
        if mine != theirs or [part.co_filename for part in walk_code(mine)] != [part.co_filename for part in walk_code(theirs)]:
            raise SystemExit(f"{name} is other code in {two}")
    closed = 0
    for pattern in compiled_only:
        if left := [source.name for source in one.rglob("*.py") if fnmatchcase(source.relative_to(one).as_posix(), pattern)]:
            raise SystemExit(f"{pattern} is there as source: {left[:5]}")
        files = [file for file in one.rglob("*.pyc") if fnmatchcase(file.relative_to(one).as_posix(), pattern + "c" if pattern.endswith(".py") else pattern)]
        if not files:
            raise SystemExit(f"nothing of {pattern} is in {one}")
        for file in files:
            module = ".".join(file.relative_to(one).with_suffix("").parts).removesuffix(".__init__")
            _number, _package, start, end = packs[0][1][module]
            for where, code in ((file, body(file.read_bytes(), file)), (module, packs[0][2][start:end])):
                if left := documented(marshal.loads(code)):
                    raise SystemExit(f"{where} still carries docstrings: {left[:5]}")
        closed += len(files)
    print(f"{one.name}: the same {len(packs[0][1])} modules" + (f"; {closed} modules have neither source nor docstrings" if compiled_only else ""))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    jobs = parser.add_subparsers(dest="job", required=True)
    job = jobs.add_parser("pack")
    job.add_argument("layer", type=Path)
    job.add_argument("roots", nargs="+")
    job.add_argument("--keep", action="append", default=[])
    job.add_argument("--compiled-only", action="append", default=[])
    job = jobs.add_parser("check")
    job.add_argument("app", type=Path)
    job = jobs.add_parser("compare")
    job.add_argument("one", type=Path)
    job.add_argument("two", type=Path)
    job.add_argument("--compiled-only", action="append", default=[])
    args = parser.parse_args()
    if args.job == "compare":
        compare(args.one.resolve(), args.two.resolve(), args.compiled_only)
    elif args.job == "pack":
        pack(args.layer.resolve(), args.roots, args.keep, args.compiled_only)
    else:
        check(args.app.resolve())


if __name__ == "__main__":
    main()
