"""설치 마무리(D875) - 설치 파일이 싣지 않는 것을 그 PC 에서 만든다.

설치 파일은 다시 만들 수 있는 것을 싣지 않는다. 바이트코드 꾸러미(`code.pack`, D781) 둘은 곁에 싣는 소스에서 나오고, 미리 압축한 화면(`<파일>.br`, D685 M3)은 푼
파일로 싣는 편이 설치 파일 안에서 더 작다. 그래서 설치 파일은 재료와 지시서(`resources/finish.json`)를 싣고, 설치 프로그램이 다 푼 뒤 이 파일을 돌린다.

    python install_finish.py finish <resources>          마무리한다 - 다 하면 지시서를 지운다
    python install_finish.py unfinish <resources> <곳>   (포장) 마무리된 `resources` 의 재료와 지시서를 `<곳>` 에 쓰고, 싣지 않을 파일을 JSON 으로 낸다
    python install_finish.py screens <화면 묶음>          (포장) 표준 입력의 파일들(JSON 배열)을 `<파일>.br` 로 바꾸고 크기를 JSON 으로 낸다

- **마무리하지 못해도 앱은 뜬다.** 꾸러미가 없으면 파이썬이 소스를 읽고, `.br` 이 없으면 백엔드가 푼 파일을 낸다 - 느릴 뿐 같은 앱이다. 지시서가 남아 있으면 셸이 다음에
  켤 때 백엔드를 띄우기 전에 다시 부른다(`desktop/src/finish.js`)
- **도중에 전원이 꺼져도 앱은 온전하다.** 새 파일은 곁의 이름에 쓰고 디스크에 내린 뒤 제 이름으로 바꾼다. 푼 화면 파일은 그 `.br` 이 제 이름으로 선 뒤에만 지운다. 지시서는
  맨 끝에 지운다. 다시 돌리면 지난번이 쓰다 만 것을 걷고 남은 일만 한다
- **우리만의 기술(D801)은 여기서도 소스가 없다.** 소스를 싣지 않는 모듈은 컴파일된 `x.pyc` 로 실리고, 꾸러미에는 그 바이트코드가 그대로 들어간다. 이 PC 가 컴파일하는 것은 소스를
  싣는 모듈뿐이다
- 포장도 같은 함수로 만든다 - 굽기가 설치 파일을 다시 풀어 마무리한 것과 `win-unpacked` 를 맞댄다(`desktop/scripts/build.mjs`)

설치 직후와 기동 전에 도는 길이라 표준 라이브러리와 `brotli` 만 쓴다. `backend` 꾸러미를 import 하지 않고 파일 경로로 돈다.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import marshal
import os
import sys
import warnings
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

ORDER = "finish.json"                            #: 지시서 - `resources` 바로 아래. 있으면 마무리가 남은 설치본이다. `desktop/src/finish.js` 의 같은 이름과 맞다
LAYERS = ("python", "app")                       # 꾸러미를 지닌 두 층
SCREENS = "app/frontend/dist"
SCREENS_META = ".nabla-br-meta.json"             # 화면 묶음의 크기 표(`backend/static_ui.py` 의 PRECOMPRESS_META)
# 화면을 다시 누르는 세기. 글은 9 - 다른 기기로 가는 바이트가 가장 센 11 보다 9 % 많고 걸리는 시간은 1/16 이다. 이미 빽빽한 것은 5 면 된다
QUALITY, DENSE = 9, dict.fromkeys((".wasm", ".ttf", ".otf"), 5)
MOST_WORKERS = 4
HALF = ".new"                                    # 다 쓰기 전의 이름이 끝나는 꼴


def _codepack():
    """형식은 읽는 쪽이 정한다. `backend` 를 import 하면 지금 없는 꾸러미를 찾으므로 파일로 부른다"""
    spec = importlib.util.spec_from_file_location("nabla_codepack", Path(__file__).with_name("codepack.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def workers() -> int:
    return max(1, min(MOST_WORKERS, os.cpu_count() or 1))


@contextlib.contextmanager
def _whole(path: Path):
    """다 쓴 뒤에만 `path` 에 나타나는 파일 - 곁의 이름에 쓰고, 디스크에 내리고, 이름을 바꾼다"""
    part = path.with_name(f"{path.name}.{os.getpid()}{HALF}")
    try:
        with part.open("wb") as f:
            yield f
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def write_pack(folder: Path, where: list, found: dict) -> tuple[int, int]:
    """`found`(모듈 이름 → (뿌리 번호, 꾸러미인가, 바이트코드 또는 묶음 안의 (시작, 끝)))를 `folder` 의 꾸러미로 쓴다. 모듈 수와 바이트를 돌려준다"""
    layout = _codepack()
    rows, codes, at = {}, [], 0
    for name in sorted(found):
        number, package, code = found[name]
        if isinstance(code, tuple):
            rows[name] = (number, package, *code)
            continue
        rows[name] = (number, package, at, at + len(code))
        codes.append(code)
        at += len(code)
    index = marshal.dumps((tuple(where), rows), 2)          # 2 판은 참조를 적지 않아 같은 색인이면 같은 바이트다
    total = layout.HEAD + len(index) + at
    with _whole(folder / layout.NAME) as f:
        f.write(layout.FORMAT + importlib.util.MAGIC_NUMBER + total.to_bytes(8, "little") + len(index).to_bytes(4, "little"))
        f.write(index)
        f.writelines(codes)
    return len(rows), total


def _compile(jobs):
    """`(소스, 추적에 찍힐 이름)` 들의 바이트코드 - `compileall` 이 `.pyc` 에 적는 것과 같은 코드다"""
    warnings.simplefilter("ignore")
    out = []
    for file, name in jobs:
        with open(file, "rb") as f:
            out.append(marshal.dumps(compile(f.read(), name, "exec", dont_inherit=True)))
    return out


def _shares(jobs: list, count: int) -> list[list]:
    """일감을 크기가 비슷한 `count` 몫으로 - 큰 소스 하나가 끝을 늦추지 않게 큰 것부터 가장 가벼운 몫에 넣는다"""
    piles = [[0, []] for _ in range(count)]
    for size, job in sorted(((os.path.getsize(job[0]), job) for job in jobs), key=lambda row: (-row[0], row[1])):
        lightest = min(piles, key=lambda pile: pile[0])
        lightest[0] += size
        lightest[1].append(job)
    return [pile for _size, pile in piles if pile]


def _compile_all(jobs: list, count: int) -> dict:
    """모든 일감을 컴파일해 `소스 → 바이트코드`. 자식을 띄우지 못하면(막힌 PC) 이 프로세스가 혼자 한다"""
    shares = _shares(jobs, count * 4)
    done = None
    if count > 1:
        try:
            with ProcessPoolExecutor(count) as pool:
                done = list(pool.map(_compile, shares))
        except (OSError, RuntimeError) as e:                # RuntimeError 는 자식이 죽은 것(BrokenProcessPool)까지다
            print(f"nabla: compiling without helpers ({type(e).__name__}: {e})", file=sys.stderr)
    if done is None:
        done = [_compile(share) for share in shares]
    return {file: code for share, codes in zip(shares, done) for (file, _name), code in zip(share, codes)}


def _module(folder: Path, root: str, name: str, package: bool) -> Path:
    """꾸러미의 한 모듈이 가리키는 소스의 자리"""
    stem = folder.joinpath(*filter(None, root.split("/")), *name.split("."))
    return stem / "__init__.py" if package else stem.with_name(stem.name + ".py")


def _packs(resources: Path, order: dict, count: int) -> None:
    layout = _codepack()
    waiting = {}                                            # 층 → (뿌리들, 모듈 이름 → 자리)
    for layer, pack in order["packs"].items():
        with contextlib.suppress(OSError, ValueError):      # 이미 만든 것 - 지난 마무리가 여기까지 했다
            layout.read(str(resources / layer))
            continue
        waiting[layer] = pack
    jobs, alone = [], {}
    for layer, pack in waiting.items():
        for name, (number, package, *span) in pack["rows"].items():
            if span:
                continue
            source = _module(resources / layer, pack["roots"][number][0], name, package)
            if source.is_file():
                jobs.append((str(source), os.path.join(f"nabla/{layer}", str(source.relative_to(resources / layer)))))
            else:
                alone[str(source)] = source.with_suffix(".pyc").read_bytes()[16:]       # 소스 없이 싣는 모듈(D801)
    codes = {**(_compile_all(jobs, count) if jobs else {}), **alone}
    for layer, pack in waiting.items():
        found = {name: (number, bool(package), tuple(span) or codes[str(_module(resources / layer, pack["roots"][number][0], name, package))])
                 for name, (number, package, *span) in pack["rows"].items()}
        modules, total = write_pack(resources / layer, [tuple(root) for root in pack["roots"]], found)
        print(f"{layer}: {modules} modules, {total / 1e6:.1f} MB")


def _squeeze(file: Path, smaller_only: bool = False) -> list[int] | None:
    """화면 파일 하나를 `<파일>.br` 로 바꾼다 - `[.br 바이트, 푼 바이트]`. `smaller_only` 면 줄지 않는 파일은 그대로 두고 `None`"""
    import brotli

    raw = file.read_bytes()
    data = brotli.compress(raw, quality=DENSE.get(file.suffix.lower(), QUALITY))
    if smaller_only and len(data) >= len(raw):
        return None
    with _whole(file.with_name(file.name + ".br")) as f:
        f.write(data)
    file.unlink()
    return [len(data), len(raw)]


def _in_threads(jobs: list, one, count: int) -> list:
    with ThreadPoolExecutor(count) as pool:                 # 압축과 쓰기는 GIL 을 놓는다
        return list(pool.map(one, jobs))


def _screens(dist: Path, count: int) -> None:
    sizes = json.loads((dist / SCREENS_META).read_text(encoding="utf-8"))["files"]
    left = [rel for rel in sorted(sizes, key=lambda rel: -sizes[rel][1]) if (dist / rel).is_file()]
    for rel, got in zip(left, _in_threads([dist / rel for rel in left], _squeeze, count)):
        if got != sizes[rel]:
            raise ValueError(f"{rel} came out as {got}, not {sizes[rel]}")
    print(f"screens: {len(left)} files")


def finish(resources: Path, count: int | None = None) -> bool:
    """지시서대로 마무리한다. 지시서가 없으면(이미 마무리했다) 아무 일도 하지 않고 `False`"""
    count = count or workers()
    try:
        order = json.loads((resources / ORDER).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    for half in [*resources.glob(f"*/*{HALF}"), *(resources / SCREENS).rglob(f"*{HALF}")]:
        with contextlib.suppress(OSError):
            half.unlink()
    with ThreadPoolExecutor(1) as beside:                   # 컴파일은 자식 프로세스가 하므로 화면은 그 곁에서 누른다
        screens = beside.submit(_screens, resources / SCREENS, count)
        _packs(resources, order, count)
        screens.result()
    (resources / ORDER).unlink()
    return True


def unfinish(resources: Path, out: Path) -> list[str]:
    """마무리의 거꾸로(포장) - 마무리된 `resources` 는 그대로 두고, 설치 파일이 대신 실을 푼 화면과 지시서를 `out` 에 쓴다. 싣지 않을 파일(`resources` 안의 경로)을 돌려준다"""
    import brotli

    layout = _codepack()
    order, left_out = {"schema": 1, "packs": {}}, []
    for layer in LAYERS:
        pack = layout.whole(str(resources / layer))
        roots, rows, _code = layout.index(pack)
        order["packs"][layer] = {"roots": roots, "rows": {name: [number, int(package), *((start, end) if roots[number][1] else ())]
                                                          for name, (number, package, start, end) in rows.items()}}
        left_out.append(f"{layer}/{layout.NAME}")
    dist = resources / SCREENS
    for rel, (_packed, raw) in json.loads((dist / SCREENS_META).read_text(encoding="utf-8"))["files"].items():
        data = brotli.decompress((dist / f"{rel}.br").read_bytes())
        if len(data) != raw:
            raise ValueError(f"{rel}.br holds {len(data)} bytes, not the {raw} its size table says")
        (out / SCREENS / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / SCREENS / rel).write_bytes(data)
        left_out.append(f"{SCREENS}/{rel}.br")
    (out / ORDER).write_text(json.dumps(order, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    return left_out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    jobs = parser.add_subparsers(dest="job", required=True)
    job = jobs.add_parser("finish")
    job.add_argument("resources", type=Path)
    job.add_argument("--workers", type=int, default=0)
    job = jobs.add_parser("unfinish")
    job.add_argument("resources", type=Path)
    job.add_argument("out", type=Path)
    job = jobs.add_parser("screens")
    job.add_argument("dist", type=Path)
    args = parser.parse_args()
    if args.job == "finish":
        finish(args.resources.resolve(), args.workers)
    elif args.job == "unfinish":
        print(json.dumps(unfinish(args.resources.resolve(), args.out.resolve())))
    else:
        files = json.load(sys.stdin)
        sizes = _in_threads(files, lambda rel: _squeeze(args.dist / rel, smaller_only=True), workers())
        print(json.dumps({rel: size for rel, size in zip(files, sizes) if size}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
