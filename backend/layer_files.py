"""채팅 엔진 층의 파일을 훑고 sha256 을 잰다 - 부른 프로세스 안에서도(`measure`), 따로 뜬 프로세스로도 돈다(D781).

    python -I -S -B layer_files.py <층 폴더> <뺄 이름>    표준 입력: 잴 파일의 `/` 상대 경로 목록(JSON) · 표준 출력: `measure` 의 답(JSON)

서버는 켜지는 동안 엔진의 파일(600개 · 150 MB)을 맞댄다. 한 프로세스에서 하면 폴더 칸과 파일 조각마다 기동의 다른 일이 쥔 GIL 을 기다려 0.15초 일이
0.8초가 되고 그 일도 늦어진다. 이 파일은 표준 라이브러리만 부르고 아무것도 쓰지 않는다. 판정은 부른 쪽(`chat_engine_supervisor.read_layer`)이 한다.
"""
import hashlib
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

_REPARSE_POINT = 0x400


def walk(layer, skip):
    """층 아래 모든 파일(뿌리의 `skip` 만 빼고)의 `/` 상대 경로 → (크기, 경로)와, 만난 링크의 상대 경로(없으면 None). 링크를 만나면 그만 훑는다.

    `os.walk(followlinks=False)` 와 같은 갈래를 `os.scandir` 한 번으로 잰다 - Windows 의 칸은 찾기 결과에 속성 · 크기를 실어 오므로 칸마다 `lstat` 을 다시
    부르지 않는다. 폴더 갈래(링크를 따라 폴더로 보이는 칸 - 링크 폴더 · junction 포함)는 심볼릭 링크이거나 재해석 지점 속성이 있으면 링크고, 나머지 칸(파일 ·
    끊긴 링크)은 심볼릭 링크면 링크다. 열 수 없는 폴더는 `os.walk` 처럼 건너뛴다(그 아래 파일이 빠져 매니페스트와 어긋난다)."""
    found = {}
    pending = [(layer, "")]
    while pending:
        here, prefix = pending.pop()
        try:
            with os.scandir(here) as entries:
                listed = list(entries)
        except OSError:
            continue
        for entry in listed:
            rel = prefix + entry.name
            try:
                is_dir = entry.is_dir()
            except OSError:
                is_dir = False
            if is_dir:
                # `Path.is_junction` 은 3.12 부터다(프로젝트는 3.11 이상) - 재해석 지점 속성으로 잰다(junction · 심볼릭 링크 모두)
                if entry.is_symlink() or getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & _REPARSE_POINT:
                    return found, rel
                pending.append((entry.path, rel + "/"))
                continue
            if entry.is_symlink():
                return found, rel
            if rel != skip:
                try:
                    size = entry.stat(follow_symlinks=False).st_size
                except OSError:
                    size = 0
                found[rel] = (size, entry.path)
    return found, None


def sha256(path):
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _or_none(path):
    try:
        return sha256(path)
    except OSError:
        return None                      # 까닭은 부른 쪽이 그 파일을 스스로 읽어 안다


def measure(layer, listed, skip):
    """`{"link": 만난 링크 | None, "found": 층에 있는 모든 파일, "hashes": 그 가운데 `listed` 에 든 것의 sha256(읽지 못했으면 None)}`.
    링크가 있으면 아무 파일도 읽지 않는다. `listed` 밖의 파일은 이름만 센다."""
    found, link = walk(layer, skip)
    if link is not None:
        return {"link": link, "found": [], "hashes": {}}
    # 큰 파일(node.exe 등)부터다 - 작은 파일 뒤에 줄 서면 그것 하나가 끝을 늦춘다
    present = sorted((rel for rel in listed if rel in found), key=lambda rel: found[rel][0], reverse=True)
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
        hashes = dict(zip(present, pool.map(_or_none, [found[rel][1] for rel in present])))
    return {"link": None, "found": list(found), "hashes": hashes}


if __name__ == "__main__":
    json.dump(measure(sys.argv[1], json.load(sys.stdin.buffer), sys.argv[2]), sys.stdout)
