"""설치본의 제3자 고지 묶음을 짓는다(A2-40, Q-27). `desktop/scripts/stage-app.mjs` 가 아카이브한 트리의 이 파일을 동봉 파이썬으로 부른다.

    python scripts/build_third_party_bundle.py --src <트리> --requirements <uv export 출력> --out <폴더>
        [--site-packages <폴더>] [--npm "<이름>=<폴더>" ...] [--commit <SHA>] [--strict]
        [--notice-texts <폴더>] [--runtime <동봉 런타임> --runtime-json <runtime.json>] [--app-builder <app-builder-lib 폴더>]
        [--engine <스테이징한 채팅 엔진 층>] [--runtime-web <화면 묶음의 엔진 웹 고지 목록>] [--target darwin]

`scripts/release.py` 는 설치본에 `resources/app/licenses/THIRD_PARTY_LICENSES.md` 가 없으면 릴리스 draft 를 거절한다(고지 빗장).
저장소의 `THIRD_PARTY_LICENSES.md` 는 파일째 옮긴 코드만 적고 npm · PyPI 의존성은 싣지 않으므로, 그 파일을 복사하는 것만으로는
빗장만 풀릴 뿐 설치본이 싣는 의존성의 고지가 되지 않는다. 그래서 출하물에 실제로 든 의존성을 모은다. 범위는 owner 가 고른
Q-27 추천안(a)이다.

- PyPI: `uv export --locked --no-dev --no-emit-project` 의 목록(`--requirements`, stage-runtime.mjs 가 동봉 런타임에 까는 그 목록)이다.
  전이 의존성이 다 들어 있다. 이 인터프리터 환경에서 표지(marker)가 참인 줄만 깔리므로 같은 규칙으로 고르고, 깔린 `*.dist-info` 의
  판이 잠금과 같은지 대조한 뒤 그 폴더가 싣는 라이선스 파일의 전문을 옮긴다. `--site-packages` 를 주지 않으면 이 인터프리터의 것을 읽는다.
- npm: `--npm` 마다 그 폴더의 `package-lock.json` 에서 dev 가 아닌 꾸러미 전부(전이 포함)다. stage-app 은 화면 묶음(아카이브한 트리의
  `frontend`, 방금 `npm ci` 한 것)과 셸(`desktop`, electron-builder 가 운영 의존성을 싣는 곳)을 넘긴다. 각 꾸러미의 `node_modules` 폴더가
  싣는 라이선스 파일의 전문을 옮긴다. dev 의존성이어도 빌드가 그 꾸러미의 코드 · 글을 출하 파일에 넣으면 함께 싣는다(`SHIPPED_DEV`, 부분마다
  꾸러미와 까닭 한 줄): 셸은 설치본의 실행 파일인 `electron`, 화면 묶음은 스타일시트에 배너와 함께 컴파일되는 `tailwindcss`, 입구 스크립트와
  덩어리에 Vite · Rolldown 의 런타임 조각을 넣는 `vite`(Vite+ 코어의 별칭, D685 M3)다. 표의 이름은 잠금의 폴더 이름이고 묶음의 제목은 꾸러미의
  진짜 이름이다. 실리는지 정하지 못한 dev 꾸러미(`UNSETTLED_DEV`, 지금은 비어 있다)는 싣지 않고 빈칸으로 적는다.
- 꾸러미가 싣지 않아 모으지 못한 글(라이선스 파일이 없는 꾸러미, 실린 글이 함께 실으라고 가리키는 전문 - LGPL-3.0 이 딛는 GPL-3.0 과
  MPL-2.0 고지가 가리키는 MPL-2.0, 휠 수리 도구가 곁에 둔 네이티브 라이브러리의 고지, 잠금과 다르게 깔린 판)은 묶음의 마지막 절에 그대로 적는다. `--strict` 면 그런 것이 하나라도 있을 때 실패하고
  아무것도 쓰지 않는다. stage-app 은 릴리스판에만 `--strict` 를 준다(빈칸 있는 묶음으로 빗장이 풀리지 않게).
- 고지 글 폴더(`--notice-texts`, 추적 폴더 `desktop/notice-texts/` 와 그 `manifest.json`, A2-40 후속): 꾸러미가 싣지 않아 상류에서 그 판의 글을
  가져온 것이다. 목록이 이름을 든 항목에만, 그리고 출하하는 것이 그 항목과 같을 때만 쓴다 - 꾸러미 판(python · npm), 동봉 런타임의 자산
  (`runtime.json` 의 판 · sha256), electron-builder 판과 NSIS 묶음 고정값(app-builder-lib 의 `out/toolsets/windows.js`). 판이 바뀌면 옛 글을
  쓰지 않고 빈칸으로 되돌린다. `open` 이 있는 항목은 글을 싣되 빈칸으로 남는다(사람이 정할 것이 남았다). 어느 빈칸도 메우지 않는 항목은 낡은
  항목이라 빈칸으로 적는다. 목록이 틀리면(모르는 부분, 없는 파일, sha256 어긋남) BundleError 다.
- 동봉 런타임의 CPython 층(`--runtime` · `--runtime-json`): 런타임 뿌리와 `DLLs/` 의 실행 파일(.dll · .pyd · .exe)이 하나도 빠짐없이 목록의 어느
  `runtime` 항목에 들어야 한다. `.pyd` 에 정적으로 들어간 라이브러리처럼 파일로 보이지 않는 부분은 목록이 그 파일 이름으로 적는다.
- 설치 파일 층(`--app-builder`): setup.exe 의 NSIS 스텁 · 플러그인과 `resources/elevate.exe` 는 stage-app 이 볼 수 없는 electron-builder 의
  산출물이라, electron-builder 판과 그것이 고정한 NSIS 묶음(이름 · sha256)이 목록과 같은지로 덮는다. 들어간 플러그인은 지은 설치 파일의 데이터
  블록에서 잰 것이다(A2-40 기록 조각).
- 채팅 엔진 층(`--engine`, D659 · WS14 설계 §10): D648 1 이 데스크톱에 엔진을 묶는 날 넣으라고 한 산출물 단위 고지다. 엔진을 싣는 굽기만 이 인자를
  준다 - 없으면 엔진을 싣지 않는 굽기(지금의 릴리스판)로 보고 엔진 부분도 엔진 빈칸도 적지 않는다. stage-engine 이 굽고 검증한
  `staging/engine`(설치본의 `resources/engine`)의 매니페스트(`.nabla-engine.json`)가 적은 바이트만 인용한다. 넷이다: 엔진이 갈라져 나온 T3 Code 의
  MIT 고지(고지 글 폴더, 그 고지를 잰 포크 커밋의 엔진일 때만), 엔진을 돌리는 Node 의 LICENSE(고지 글 폴더, 그 판이고 층이 싣는 LICENSE 가 그
  상류 바이트일 때만), 포크 빌드가 짓는 엔진의 고지 목록에서 층이 싣는 묶음의 꾸러미(서버만 싣는 층은 굽기가 서버 곁에 쓴 서버 묶음의 목록,
  핀이 그 전의 커밋이면 엔진 웹 곁의 목록에서 서버 · 웹 - ENGINE_NOTICE_LISTS), `server/node_modules` 의 런타임 꾸러미와 그 안의 고지 글
  (글이 없으면 고지 목록의 같은 판 항목, 아니면 같은 저장소의 부모가 그 판으로 묶은 플랫폼 꾸러미의 부모 글). 밝힌 라이선스가 허용 목록 밖인
  꾸러미(비공개 약관 · LGPL 등 - 설계 §15 의 5)는 글을 싣되 빈칸이고, 고지 글 폴더의 그 꾸러미 항목이 주인의 결정 번호를 적고 그 기록
  (`docs/decisions/d<번호>-*.md`)이 그 꾸러미와 그 판의 재배포를 승인하는 주인의 결정 줄(`Owner decision: <이름> <판> approved for
  redistribution`, 줄 전체가 그 꼴이고 렌더된 글에서도 제 문단이나 목록 항목 하나)을 가질 때만 빈칸이 닫힌다 - 이름을 들기만 하는 기록(결정을 미루는
  기록)이나 뒤에 조건이 붙은 줄, 앞뒤 줄과 한 문단으로 이어지는 줄, HTML 주석 · 코드 블록 안의 줄로는 닫히지 않는다. 그 줄은 주인의 결정을 적은
  것이지 법률 검토가 있었다는 뜻이 아니다(D666).
- 화면 묶음의 엔진 웹(`--runtime-web`, D685 M3): 화면 묶음은 엔진 웹(Chat 의 네이티브 런타임)의 소스를 함께 굽고, 그 빌드
  (`runtime/apps/web/vite/nablaNative.ts`)가 런타임의 꾸러미 고지 목록을 `frontend/dist/third-party-licenses.json` 으로 쓴다. 그 목록의 웹 묶음
  항목을 엔진의 목록처럼 인용하고, 허용 목록 밖의 라이선스(pdf.js 의 Liberation Sans 등)는 엔진 꾸러미와 같은 결정 항목(고지 글 폴더의 엔진 꾸러미)으로
  닫는다 - 엔진 층과 화면 묶음이 같은 꾸러미를 싣으면 결정 하나가 두 자리를 다 닫는다. 화면 묶음 자신의 npm 꾸러미는 `--npm` 이 잠금에서 모은다.
- 맥 앱(`--target darwin`, D832): 맥에 실리는 파이썬은 묶음을 짓는 기계에서 돌지 않으므로 표지는 맥의 값으로 재고 깔린 꾸러미의 자리(`--site-packages`)를
  받는다. 두 앱이 함께 싣는 것의 글은 `manifest.json` 에서, 네이티브 라이브러리와 Node 처럼 다른 것의 글은 `manifest-mac.json` 에서 온다. 설치 파일은 없다.

`--out` 에는 셋을 쓴다: 위 목록을 담은 `THIRD_PARTY_LICENSES.md`(맨 앞은 저장소의 같은 이름 파일 글 그대로), 저장소의 `NOTICE` 와
`LICENSE` 사본. 표준 라이브러리만 쓴다(동봉 런타임으로 돈다).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import sys
import sysconfig
from collections.abc import Callable
from dataclasses import dataclass, field
from email.parser import HeaderParser
from pathlib import Path

BUNDLE = "THIRD_PARTY_LICENSES.md"
COPIED = ("NOTICE", "LICENSE")
#: 공식 설치본이 함께 싣는, 공개하지 않은 부분의 조건(D874). 공개 저장소의 트리에는 없고 거기서 굽는 묶음에도 없다
TERMS = "TERMS.txt"
TERMS_SOURCE = f"desktop/{TERMS}"
#: 꾸러미 폴더의 라이선스 파일로 보는 이름(대소문자 무시) - LICENSE · LICENCE · COPYING · NOTICE · AUTHORS · COPYRIGHT · UNLICENSE 와 그 변형
LICENSE_NAME = re.compile(r"^(licen[cs]e|copying|notice|authors|copyright|unlicense)([._-][^/\\]*)?$", re.I)
#: 라이선스 꼴 이름이어도 코드 · 자료 파일이면 글로 옮기지 않는다(`license.js` 같은 모듈)
CODE_SUFFIXES = {".js", ".mjs", ".cjs", ".ts", ".json", ".map", ".py", ".pyc", ".pyd", ".dll", ".so", ".node"}
#: 부분(`--npm` 의 제목, stage-app 이 준다)마다 dev 의존성이지만 빌드가 그 코드 · 글을 출하 파일에 넣는 꾸러미와 그 까닭(묶음의 Note 줄).
#: 잠금의 맨 위 항목(`node_modules/<폴더 이름>` - 별칭이면 별칭)만 본다. 화면 묶음 쪽은 `vite build` 산출물의 배너(`/*!` · `@license`)와 빌드 도구가 넣는
#: 런타임 조각을 꾸러미에 맞대어 고른 것이다(A2-40 기록 조각). 산출물이 입력을 바꾼 결과일 뿐 자기 글을 넣지 않는 도구(`@tailwindcss/vite` ·
#: `lightningcss` · `esbuild` · `@vitejs/plugin-react` · `oxc-transform-react`)는 들지 않는다. 모르는 부분은 BundleError - 새 부분이 이 표를 거치지 않고 지나가지 않게.
SHIPPED_DEV: dict[str, dict[str, str]] = {
    "screen bundle": {
        "tailwindcss": "A development dependency whose text ships: the screen's stylesheet is compiled from this package's preflight "
                       "and theme layers and keeps its `/*! tailwindcss ... | MIT License */` banner.",
        "vite": "A development dependency whose code ships: `vite` is an alias of the Vite+ core, which bundles Vite and Rolldown. The "
                "build puts Vite's modulepreload polyfill and module preload helper into the screen's entry script and Rolldown's "
                "runtime helpers into a `rolldown-runtime-*.js` chunk (the licenses of both are in the package's `LICENSE`).",
    },
    "desktop shell": {
        "electron": "electron-builder ships this package's runtime as the app's executable; the Chromium notices ship next to "
                    "it as `LICENSES.chromium.html`.",
    },
}
#: 부분마다 dev 의존성인데 출하 파일에 든 것이 그 꾸러미의 글인지 정하지 못한 꾸러미와 그 까닭(빈칸 줄). 싣지 않고 빈칸으로 적어(--strict 가
#: 멈춘다) 사람이 SHIPPED_DEV 로 옮기거나 지우게 한다. 지금은 비어 있다(시험은 지어낸 항목으로 이 길을 잰다).
UNSETTLED_DEV: dict[str, dict[str, str]] = {
    "screen bundle": {},
    "desktop shell": {},
}
#: uv export 의 한 줄: `이름[extra]==판 ; 표지 \`
REQUIREMENT = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;\\]+)\s*(?:;\s*(.*?))?\s*\\?\s*$")
#: 휠 수리 도구(delvewheel 등)가 꾸러미 곁 `<이름>.libs` 에 둔 라이브러리 파일의 꼬리 해시
VENDORED_HASH = re.compile(r"-[0-9a-f]{16,}$", re.I)


class BundleError(Exception):
    """입력이 틀려 묶음을 지을 수 없다(빈칸과 달리 --strict 와 상관없이 실패한다)."""


@dataclass
class Package:
    name: str
    version: str
    license: str
    files: list[tuple[str, str]] = field(default_factory=list)   # (보이는 경로, 전문)
    note: str = ""
    details: list[str] = field(default_factory=list)            # Note 아래 줄(덮는 파일, 글의 출처)


@dataclass
class Collected:
    target: str = "win32"                                          # 어느 앱의 묶음인가 - win32 의 설치 파일, darwin 의 맥 앱(D832)
    python: list[Package] = field(default_factory=list)
    npm: list[tuple[str, list[Package]]] = field(default_factory=list)
    runtime: list[Package] = field(default_factory=list)
    runtime_label: str = ""
    installer: list[Package] = field(default_factory=list)
    installer_label: str = ""
    engine: list[Package] = field(default_factory=list)            # 채팅 엔진 자신의 고지(T3 Code · Node)
    engine_bundles: list[Package] = field(default_factory=list)    # 엔진의 서버 · 웹 묶음의 꾸러미(엔진의 고지 목록)
    engine_runtime: list[Package] = field(default_factory=list)    # 엔진 서버 곁의 런타임 꾸러미(server/node_modules)
    engine_label: str = ""                                         # 살폈으면 엔진 빌드의 이름표, 아니면 빈 글자
    engine_notice_list: str = ""                                   # 엔진 층의 고지 목록 자리(ENGINE_NOTICE_LISTS 의 하나)
    runtime_web: list[Package] = field(default_factory=list)       # 화면 묶음이 함께 굽는 엔진 웹의 꾸러미(빌드의 고지 목록)
    runtime_web_listed: bool = False                               # 화면 묶음의 엔진 웹 고지 목록을 살폈는가
    referenced: list[Package] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)


def normalize(name: str) -> str:
    """PyPI 이름 정규화(PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _clean(text: str) -> str:
    """줄 끝을 LF 로 모으고 끝의 빈칸을 걷어 줄바꿈 하나로 끝낸다."""
    return text.replace("\r\n", "\n").replace("\r", "\n").rstrip() + "\n"


def decode_text(raw: bytes) -> str:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return _clean(text)


def read_text(path: Path) -> str:
    return decode_text(path.read_bytes())


# --- 고지 글 폴더(desktop/notice-texts) ----------------------------------------------------------------------------------

NOTICE_MANIFEST = "manifest.json"
#: 맥 앱(D832)이 Windows 와 다르게 싣는 것의 목록 - 휠의 네이티브 라이브러리, 런타임의 부분, 엔진의 Node
NOTICE_MANIFEST_MAC = "manifest-mac.json"
#: 묶음에 글의 자리로 적는 이 저장소의 폴더 이름(stage-app 은 아카이브한 트리의 같은 폴더를 준다)
NOTICE_FOLDER = "desktop/notice-texts"
#: 부분 → 항목이 꼭 가져야 하는 열쇠. referenced: 실린 글이 가리키는 전문(REFERENCED_TEXTS 의 이름), python · npm: 꾸러미(python 은
#: `library` 로 `<이름>.libs/` 의 라이브러리 하나), runtime: 동봉 런타임의 한 부분(`files` 는 런타임 뿌리 기준 경로), installer: 설치 파일의
#: 한 부분(`bundle` 은 electron-builder 가 고정한 NSIS 묶음 이름), engine: 채팅 엔진의 한 갈래(`component`, ENGINE_COMPONENTS)
NOTICE_KEYS = {"referenced": ("name", "version", "license"), "python": ("name", "version", "license"),
               "npm": ("label", "name", "version", "license"), "runtime": ("name", "version", "license", "files"),
               "installer": ("name", "version", "license", "bundle", "components"), "engine": ("component", "name", "version", "license")}
#: 엔진 항목의 갈래 - fork: 엔진이 갈라져 나온 T3 Code 의 고지(`commit` 은 그 고지를 잰 포크 커밋), node: 엔진을 돌리는 Node 의 LICENSE(`files` 는
#: 층 기준 경로, 글의 `upstream_sha256` 은 층이 싣는 그 바이트), package: 주인의 결정을 기다리는(`open`) · 받은(`decision`) 엔진 꾸러미(이름 · 판)
ENGINE_COMPONENTS = ("fork", "node", "package")


@dataclass
class NoticeEntry:
    part: str
    data: dict
    texts: list[tuple[str, str]]          # (보이는 자리, 글)
    used: bool = False

    @property
    def name(self) -> str:
        return self.data["name"]

    @property
    def version(self) -> str:
        return str(self.data["version"])

    def sources(self) -> list[str]:
        lines = []
        for spec in self.data.get("texts", []):
            where = f" ({spec['member']})" if spec.get("member") else ""
            lines_note = f", lines {spec['lines']}" if spec.get("lines") else ""
            lines.append(f"- Text `{NOTICE_FOLDER}/{spec['file']}`: from {spec['source']}{where}{lines_note}, "
                         f"upstream sha256 `{spec.get('upstream_sha256', spec['sha256'])}`")
        return lines


@dataclass
class NoticeTexts:
    runtime: dict
    installer: dict
    entries: list[NoticeEntry]

    def of(self, part: str) -> list[NoticeEntry]:
        return [entry for entry in self.entries if entry.part == part]

    def find(self, part: str, **match: str) -> NoticeEntry | None:
        for entry in self.of(part):
            values = {key: entry.data.get(key, "") for key in match}
            if part == "python" and "name" in values:
                values["name"] = normalize(values["name"])
            if values == match:
                return entry
        return None


def _read_manifest(folder: Path, name: str) -> dict:
    path = folder / name
    if not path.is_file():
        raise BundleError(f"{path} is missing")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BundleError(f"{path} is not JSON: {exc}") from exc


def _native(raw: dict) -> bool:
    """운영체제마다 다른 것의 항목인가 - 휠의 네이티브 라이브러리, 동봉 런타임의 부분, 설치 파일의 부분, 엔진의 Node. 나머지 글은 두 앱이 같이 쓴다."""
    return raw.get("part") in ("runtime", "installer") or bool(raw.get("library")) or raw.get("component") == "node"


def load_notice_texts(folder: Path, target: str = "win32") -> NoticeTexts:
    """고지 글 폴더의 목록을 읽는다. 목록이 틀리면(모르는 부분, 빠진 열쇠, 폴더 밖 · 없는 파일, sha256 어긋남, 겹친 항목) BundleError."""
    data = _read_manifest(folder, NOTICE_MANIFEST)
    listed = [(NOTICE_MANIFEST, raw) for raw in data.get("entries") or []]
    if target == "darwin":
        data = _read_manifest(folder, NOTICE_MANIFEST_MAC)
        listed = [(name, raw) for name, raw in listed if not _native(raw)] + [(NOTICE_MANIFEST_MAC, raw) for raw in data.get("entries") or []]
    entries, seen = [], set()
    for manifest, raw in listed:
        part = raw.get("part")
        if part not in NOTICE_KEYS:
            raise BundleError(f"{NOTICE_FOLDER}/{manifest}: unknown part {part!r} ({raw.get('name')!r}); "
                              f"the parts are {', '.join(NOTICE_KEYS)}")
        missing = [key for key in NOTICE_KEYS[part] if not raw.get(key)]
        if missing:
            raise BundleError(f"{NOTICE_FOLDER}/{manifest}: the {part} entry {raw.get('name')!r} has no {', '.join(missing)}")
        if part == "engine":
            _check_engine_entry(raw, manifest)
        texts = []
        for spec in raw.get("texts") or []:
            name = spec.get("file") or ""
            if Path(name).name != name or name in ("", ".", "..", NOTICE_MANIFEST, NOTICE_MANIFEST_MAC) or not spec.get("source"):
                raise BundleError(f"{NOTICE_FOLDER}/{manifest}: {raw['name']} names the text {name!r} without a file of the "
                                  "folder and its source")
            path = folder / name
            if not path.is_file():
                raise BundleError(f"{NOTICE_FOLDER}/{name} is missing ({raw['name']} {raw['version']})")
            if hashlib.sha256(path.read_bytes()).hexdigest() != spec.get("sha256"):
                raise BundleError(f"{NOTICE_FOLDER}/{name}: the file's sha256 is not the one the manifest records")
            texts.append((f"{NOTICE_FOLDER}/{name}", read_text(path)))
        decided = part == "engine" and raw.get("decision")
        if not texts and not raw.get("shipped") and not raw.get("open") and not decided:
            raise BundleError(f"{NOTICE_FOLDER}/{manifest}: {raw['name']} names no text, no shipped text and nothing open"
                              f"{' or decided' if part == 'engine' else ''}")
        key = (part, raw.get("label", ""), normalize(raw["name"]), raw.get("library", ""), str(raw["version"]))
        if key in seen:
            raise BundleError(f"{NOTICE_FOLDER}/{manifest}: {raw['name']} {raw['version']} is listed twice")
        seen.add(key)
        entries.append(NoticeEntry(part, raw, texts))
    if not entries:
        raise BundleError(f"{NOTICE_FOLDER}/{NOTICE_MANIFEST} lists no entries")
    return NoticeTexts(data.get("runtime") or {}, data.get("installer") or {}, entries)


def _check_engine_entry(raw: dict, manifest: str) -> None:
    """엔진 항목의 꼴 - 아는 갈래이고, fork 는 그 고지를 잰 포크 커밋을, fork · node 는 글을 적고, package 는 글 대신 열린 것이나 결정을 적는다."""
    where = f"{NOTICE_FOLDER}/{manifest}: the engine entry {raw['name']!r}"
    component = raw["component"]
    if component not in ENGINE_COMPONENTS:
        raise BundleError(f"{where} names an unknown engine component {component!r}; the components are {', '.join(ENGINE_COMPONENTS)}")
    if component == "fork" and not re.fullmatch(r"[0-9a-f]{40}", str(raw.get("commit", ""))):
        raise BundleError(f"{where} names no engine commit (the 40-character fork commit its notice was checked for)")
    if component in ("fork", "node") and not raw.get("texts"):
        raise BundleError(f"{where} names no text")
    if component == "node" and not all(isinstance(rel, str) and rel for rel in raw.get("files") or []):
        raise BundleError(f"{where} names its files as something other than paths in the engine layer")
    if component == "package" and raw.get("texts"):
        raise BundleError(f"{where}: an engine package entry records what is open or a decision, not texts")


def _take(entry: NoticeEntry, pkg: Package, gaps: list[str], what: str) -> None:
    """항목의 글 · 출처 · 까닭을 그 꾸러미 절에 붙인다. `open` 이 있으면 글을 싣되 빈칸으로 남긴다."""
    entry.used = True
    pkg.files += entry.texts
    pkg.details += entry.sources()
    note = entry.data.get("note", "")
    if note:
        pkg.note = f"{pkg.note} {note}".strip()
    if entry.data.get("open"):
        gaps.append(f"{what}: {entry.data['open']}")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- 표지(PEP 508 marker)---------------------------------------------------------------------------------------------

_MARKER_TOKEN = re.compile(r"\s*(?:(?P<str>'[^']*'|\"[^\"]*\")|(?P<op>===|==|!=|<=|>=|~=|<|>|\(|\))|(?P<word>[A-Za-z_][A-Za-z0-9_.]*))")
_VERSION_VARS = {"python_version", "python_full_version", "implementation_version"}


def marker_environment() -> dict[str, str]:
    """이 인터프리터의 표지 값(PEP 508). stage-app 은 동봉 런타임으로 부르므로 설치본이 도는 환경과 같다."""
    impl = sys.implementation
    info = impl.version
    impl_version = f"{info.major}.{info.minor}.{info.micro}"
    if info.releaselevel != "final":
        impl_version += info.releaselevel[0] + str(info.serial)
    return {
        "os_name": os.name, "sys_platform": sys.platform, "platform_machine": platform.machine(),
        "platform_python_implementation": platform.python_implementation(), "platform_release": platform.release(),
        "platform_system": platform.system(), "platform_version": platform.version(),
        "python_version": ".".join(platform.python_version_tuple()[:2]), "python_full_version": platform.python_version(),
        "implementation_name": impl.name, "implementation_version": impl_version, "extra": "",
    }


def mac_marker_environment() -> dict[str, str]:
    """맥 앱에 실리는 파이썬의 표지 값(D832). 그 파이썬은 이 기계에서 돌지 않지만 이 인터프리터와 같은 판이다. macOS 의 판을 말하는 두 값은 사람마다
    달라 두지 않는다 - 그런 표지가 잠금에 생기면 묶음이 멈춘다(`evaluate_marker` 의 모르는 값)."""
    env = marker_environment() | {"os_name": "posix", "sys_platform": "darwin", "platform_machine": "arm64", "platform_system": "Darwin"}
    return {key: value for key, value in env.items() if key not in ("platform_release", "platform_version")}


def _version_key(text: str) -> tuple[int, ...]:
    parts = []
    for piece in text.split("."):
        digits = re.match(r"\d+", piece)
        parts.append(int(digits.group(0)) if digits else 0)
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def _compare(left: str, op: str, right: str, versioned: bool) -> bool:
    if op in ("in", "not in"):
        return (left in right) == (op == "in")
    if versioned:
        a, b = _version_key(left), _version_key(right)
    else:
        a, b = left, right
    if op in ("==", "==="):
        return a == b
    if op == "!=":
        return a != b
    if not versioned:
        raise BundleError(f"cannot order non-version marker values: {left!r} {op} {right!r}")
    if op == "~=":
        prefix = _version_key(right)[:-1] or _version_key(right)
        return a >= b and a[:len(prefix)] == prefix
    return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]


def evaluate_marker(marker: str, env: dict[str, str]) -> bool:
    """PEP 508 표지를 잰다(괄호 · and · or · 비교 · in). 모르는 꼴은 BundleError - 조용히 참 · 거짓으로 넘기지 않는다."""
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(marker):
        if marker[pos:].strip() == "":
            break
        m = _MARKER_TOKEN.match(marker, pos)
        if not m:
            raise BundleError(f"cannot read the marker {marker!r}")
        kind = m.lastgroup or ""
        tokens.append((kind, m.group(kind)))
        pos = m.end()
    i = 0

    def peek() -> tuple[str, str] | None:
        return tokens[i] if i < len(tokens) else None

    def take() -> tuple[str, str]:
        nonlocal i
        if i >= len(tokens):
            raise BundleError(f"the marker ends early: {marker!r}")
        i += 1
        return tokens[i - 1]

    def value() -> tuple[str, bool]:
        kind, text = take()
        if kind == "str":
            return text[1:-1], False
        if kind == "word" and text in env:
            return env[text], text in _VERSION_VARS
        raise BundleError(f"unknown marker value {text!r} in {marker!r}")

    def atom() -> bool:
        if peek() == ("op", "("):
            take()
            result = expr()
            if take() != ("op", ")"):
                raise BundleError(f"unbalanced marker {marker!r}")
            return result
        left, left_version = value()
        kind, op = take()
        if kind == "word" and op == "not":
            if take() != ("word", "in"):
                raise BundleError(f"expected 'not in' in {marker!r}")
            op = "not in"
        elif not (kind == "op" or (kind == "word" and op == "in")):
            raise BundleError(f"expected an operator in {marker!r}")
        right, right_version = value()
        return _compare(left, op, right, left_version or right_version)

    def conj() -> bool:
        result = atom()
        while peek() == ("word", "and"):
            take()
            result = atom() and result
        return result

    def expr() -> bool:
        result = conj()
        while peek() == ("word", "or"):
            take()
            result = conj() or result
        return result

    result = expr()
    if i != len(tokens):
        raise BundleError(f"cannot read the end of the marker {marker!r}")
    return result


# --- PyPI ------------------------------------------------------------------------------------------------------------

def read_requirements(path: Path) -> list[tuple[str, str, str]]:
    """uv export(requirements-txt) 출력 → (이름, 판, 표지). 해시 · `# via` 이어짐 줄은 건너뛴다. 읽지 못한 줄은 BundleError."""
    found = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line[:1].isspace() or line.lstrip().startswith("#"):
            continue
        m = REQUIREMENT.match(line)
        if not m:
            raise BundleError(f"cannot read the requirement line {line!r} in {path.name}")
        found.append((m.group(1), m.group(2), (m.group(3) or "").strip()))
    if not found:
        raise BundleError(f"{path} lists no packages")
    return found


def _metadata(dist: Path):
    meta = dist / "METADATA"
    if not meta.is_file():
        raise BundleError(f"{dist.name} has no METADATA")
    return HeaderParser().parsestr(meta.read_text(encoding="utf-8", errors="replace"))


def installed_distributions(site: Path) -> dict[str, list[tuple[str, Path]]]:
    """site-packages 의 `*.dist-info` → 정규화한 이름별 (판, 폴더)."""
    found: dict[str, list[tuple[str, Path]]] = {}
    for dist in sorted(site.glob("*.dist-info")):
        meta = _metadata(dist)
        found.setdefault(normalize(meta.get("Name", "")), []).append((meta.get("Version", ""), dist))
    return found


def python_license(meta) -> str:
    expression = (meta.get("License-Expression") or "").strip()
    if expression:
        return expression
    declared = (meta.get("License") or "").strip()
    if declared and "\n" not in declared and len(declared) <= 80:
        return declared
    classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    return "; ".join(classifiers) or "not stated in the package metadata"


def license_files(folder: Path, *, also: list[Path] = ()) -> list[Path]:
    """한 꾸러미 폴더의 라이선스 파일: 뿌리의 라이선스 꼴 이름과 `licenses/` 아래 전부, 그리고 메타데이터가 이름을 든 파일."""
    files = {p for p in folder.iterdir() if p.is_file() and LICENSE_NAME.match(p.name) and p.suffix.lower() not in CODE_SUFFIXES}
    nested = folder / "licenses"
    if nested.is_dir():
        files.update(p for p in nested.rglob("*") if p.is_file())
    files.update(p for p in also if p.is_file())
    return sorted(files, key=lambda p: p.relative_to(folder).as_posix().lower())


def _library_folders(dist: Path) -> list[Path]:
    """휠 수리 도구가 네이티브 라이브러리를 둔 폴더 - Windows 와 Linux 는 꾸러미 곁의 `<이름>.libs`, 맥은 꾸러미 안의 `.dylibs`. 맥의 폴더는 꾸러미가 아니라
    모듈의 이름을 따르므로 깔린 파일의 목록(`RECORD`)에서 읽는다."""
    record = dist / "RECORD"
    lines = record.read_text(encoding="utf-8").splitlines() if record.is_file() else []
    inside = sorted({line.partition("/.dylibs/")[0] for line in lines if "/.dylibs/" in line})
    folders = [dist.parent / f"{dist.name.split('-')[0]}.libs", *(dist.parent / name / ".dylibs" for name in inside)]
    return [folder for folder in folders if folder.is_dir()]


def _wheel_libraries(pkg: Package, libs: Path, shown: str, notices: NoticeTexts | None, gaps: list[str]) -> None:
    """휠이 `shown` 에 싣는 라이브러리 → 고지 글 폴더가 그 꾸러미 판 · 그 파일(sha256)로 이름을 든 글. 없으면 빈칸."""
    found: dict[str, list[Path]] = {}
    for path in sorted(libs.iterdir()):
        if path.is_file():
            found.setdefault(VENDORED_HASH.sub("", path.stem), []).append(path)
    if not found:
        return
    names = sorted(found)
    left: list[str] = []
    for lib in names:
        entry = notices.find("python", name=normalize(pkg.name), library=lib) if notices else None
        if entry is None:
            left.append(lib)
            continue
        entry.used = True
        if entry.version != pkg.version:
            left.append(f"{lib} ({NOTICE_FOLDER} has its text for {pkg.name} {entry.version}, not {pkg.version})")
        elif [_sha256_file(p) for p in found[lib]] != [entry.data.get("library_sha256")]:
            left.append(f"{lib} (the file is not the one {NOTICE_FOLDER} names by sha256)")
        else:
            note = entry.data.get("note", "")
            pkg.details.append(f"- `{shown}/{found[lib][0].name}` ({entry.data['license']}): {note}".rstrip(": "))
            pkg.details += entry.sources()
            pkg.files += entry.texts
            if entry.data.get("open"):
                gaps.append(f"Python package {pkg.name} {pkg.version}, {lib}: {entry.data['open']}")
    pkg.note = f"The wheel also carries native libraries in `{shown}/` ({', '.join(names)}); their license texts are not in the wheel"
    pkg.note += f", and the texts below for them are from `{NOTICE_FOLDER}`." if len(left) < len(names) else "."
    if left:
        gaps.append(f"Python package {pkg.name} {pkg.version}: native libraries in {shown}/ without their license texts "
                    f"({', '.join(left)})")


def collect_python(requirements: list[tuple[str, str, str]], site: Path, env: dict[str, str], gaps: list[str],
                   notices: NoticeTexts | None = None) -> list[Package]:
    installed = installed_distributions(site)
    packages = []
    for name, version, marker in requirements:
        if marker and not evaluate_marker(marker, env):
            continue                                       # 이 환경에는 깔리지 않는 줄(stage-runtime 의 uv pip install 도 건너뛴다)
        have = installed.get(normalize(name), [])
        match = [dist for got, dist in have if got == version]
        if not match:
            if have:
                gaps.append(f"Python package {name}: the runtime has {', '.join(got for got, _ in have)}, the lock says {version}")
            else:
                gaps.append(f"Python package {name} {version}: not installed in the runtime")
            continue
        dist = match[0]
        meta = _metadata(dist)
        named = []
        for rel in meta.get_all("License-File") or []:
            named += [dist / rel, dist / "licenses" / rel]
        files = license_files(dist, also=named)
        pkg = Package(meta.get("Name", name), version, python_license(meta))
        pkg.files = [(f"{dist.name}/{p.relative_to(dist).as_posix()}", read_text(p)) for p in files]
        if not pkg.files:
            entry = notices.find("python", name=normalize(pkg.name), library="") if notices else None
            if entry is not None and entry.version == version:
                pkg.note = "The package ships no license file."
                _take(entry, pkg, gaps, f"Python package {pkg.name} {version}")
            else:
                if entry is not None:
                    entry.used = True
                have = f"; {NOTICE_FOLDER} has a text for {entry.version}, not this version" if entry is not None else ""
                gaps.append(f"Python package {pkg.name} {version}: the package ships no license file{have}")
        for libs in _library_folders(dist):
            _wheel_libraries(pkg, libs, libs.relative_to(site).as_posix(), notices, gaps)
        packages.append(pkg)
    return sorted(packages, key=lambda p: normalize(p.name))


# --- npm -------------------------------------------------------------------------------------------------------------

def _npm_license(entry: dict, manifest: dict) -> str:
    for source in (entry, manifest):
        value = source.get("license")
        if isinstance(value, dict):
            value = value.get("type")
        if isinstance(value, str) and value.strip():
            return value.strip()
        many = source.get("licenses")
        if isinstance(many, list) and many:
            names = [item.get("type") if isinstance(item, dict) else item for item in many]
            return " OR ".join(str(n) for n in names if n)
    return "not stated in the package"


def collect_npm(folder: Path, gaps: list[str], label: str, notices: NoticeTexts | None = None) -> list[Package]:
    """`package-lock.json`(lockfileVersion 2 이상)의 dev 아닌 꾸러미 전부와 그 부분의 SHIPPED_DEV → node_modules 에서 판과 라이선스 파일을 읽는다."""
    if label not in SHIPPED_DEV or label not in UNSETTLED_DEV:
        raise BundleError(f"unknown npm part {label!r}: SHIPPED_DEV and UNSETTLED_DEV list {', '.join(sorted(SHIPPED_DEV))}")
    shipped_dev, unsettled_dev = SHIPPED_DEV[label], UNSETTLED_DEV[label]
    lock_file = folder / "package-lock.json"
    if not lock_file.is_file():
        raise BundleError(f"{lock_file} is missing")
    lock = json.loads(lock_file.read_text(encoding="utf-8"))
    entries = lock.get("packages")
    if not isinstance(entries, dict):
        raise BundleError(f"{lock_file} has no 'packages' map (lockfileVersion 2 or later is needed)")
    seen: dict[tuple[str, str], Package] = {}
    for key, entry in sorted(entries.items()):
        if not key or "node_modules/" not in key or entry.get("link"):
            continue
        folder_name = key.rsplit("node_modules/", 1)[1]
        name = entry.get("name") or folder_name                 # 별칭(`vite` → Vite+ 코어)은 잠금이 진짜 이름을 따로 적는다
        version = str(entry.get("version", ""))
        top = key == f"node_modules/{folder_name}"
        if entry.get("dev") and top and folder_name in unsettled_dev:
            gaps.append(f"npm package {name} {version} ({label}): a development dependency whose output lands in the bundle - "
                        f"{unsettled_dev[folder_name]}")
            continue
        if entry.get("dev") and not (top and folder_name in shipped_dev):
            continue
        where = folder / key
        if (name, version) in seen:
            continue
        manifest_file = where / "package.json"
        if not manifest_file.is_file():
            if not (entry.get("optional") or entry.get("devOptional")):
                gaps.append(f"npm package {name} {version} ({label}): not installed in {folder.name}/node_modules (run npm ci)")
            continue
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        if str(manifest.get("version", "")) != version:
            gaps.append(f"npm package {name} ({label}): node_modules has {manifest.get('version')}, the lock says {version}")
            continue
        pkg = Package(name, version, _npm_license(entry, manifest), note=shipped_dev.get(folder_name, "") if entry.get("dev") else "")
        pkg.files = [(f"{key}/{p.relative_to(where).as_posix()}", read_text(p)) for p in license_files(where)]
        if not pkg.files:
            what = f"npm package {name} {version} ({label})"
            entry = notices.find("npm", label=label, name=name) if notices else None
            if entry is not None and entry.version == version:
                pkg.note = f"{pkg.note} The package ships no license file.".strip()
                _take(entry, pkg, gaps, what)
            else:
                if entry is not None:
                    entry.used = True
                have = f"; {NOTICE_FOLDER} has a text for {entry.version}, not this version" if entry is not None else ""
                gaps.append(f"{what}: the package ships no license file{have}")
        seen[(name, version)] = pkg
    return sorted(seen.values(), key=lambda p: (p.name.lower(), p.version))


# --- 묶음 ---------------------------------------------------------------------------------------------------------------

def _flat_upper(text: str, limit: int | None = None) -> str:
    return " ".join((text if limit is None else text[:limit]).split()).upper()


def _is_full_text(text: str, title: str, *, unless: str = "") -> bool:
    """글 머리(600자)가 그 라이선스 전문의 제목으로 시작하는가."""
    head = _flat_upper(text, 600)
    return title in head and not (unless and unless in head)


#: 실린 글이 가리키지만 함께 실어야 하는 다른 전문: (고지 글 폴더의 referenced 항목 이름, 이 글을 실은 꾸러미를 고르는 판정, 찾는 전문의 판정,
#: 빈칸 문장의 앞머리). 어느 꾸러미도 그 전문을 싣지 않으면 고지 글 폴더의 같은 이름 항목을 쓰고, 그 글도 전문 판정을 지나야 한다
#: - LGPL-3.0 은 GPL-3.0 에 덧붙인 허가라 둘을 함께 싣는다(LGPL-3.0 4(b)).
#: - MPL-2.0 의 머리 고지(Exhibit A)는 전문이 함께 실리지 않았을 때 받는 곳을 가리킬 뿐이다. 저장소의 THIRD_PARTY_LICENSES.md 의
#:   「Python packages in the desktop installer」 절이 묶음이 MPL-2.0 전문을 실어야 한다고 적는다.
REFERENCED_TEXTS = (
    ("GPL-3.0",
     lambda text: _is_full_text(text, "GNU LESSER GENERAL PUBLIC LICENSE VERSION 3"),
     lambda text: _is_full_text(text, "GNU GENERAL PUBLIC LICENSE VERSION 3", unless="LESSER"),
     "the GNU GPL-3.0 text that the LGPL-3.0 builds on", "the LGPL-3.0", "the GPL-3.0 text"),
    ("MPL-2.0",
     lambda text: "SUBJECT TO THE TERMS OF THE MOZILLA PUBLIC LICENSE, V. 2.0" in _flat_upper(text),
     lambda text: _is_full_text(text, "MOZILLA PUBLIC LICENSE VERSION 2.0"),
     "the MPL-2.0 text that the MPL-2.0 notices point to", "the MPL-2.0 notice", "the MPL-2.0 text"),
)


def check_referenced_texts(collected: Collected, notices: NoticeTexts | None = None) -> None:
    """실린 글이 함께 실으라고 가리키는 전문(REFERENCED_TEXTS)이 출하 꾸러미의 어느 글에도 없으면 고지 글 폴더의 그 이름 항목을 싣고,
    그것도 없으면 빈칸이다. 폴더의 글이 그 전문이 아니면(판정을 지나지 못하면) BundleError."""
    everyone = collected.python + [pkg for _, pkgs in collected.npm for pkg in pkgs]
    texts = [text for pkg in everyone for _, text in pkg.files]
    for lid, needs, full, what, under, missing in REFERENCED_TEXTS:
        users = sorted({pkg.name for pkg in everyone if any(needs(text) for _, text in pkg.files)}, key=str.lower)
        if not users or any(full(text) for text in texts):
            continue
        verb = "carries" if len(users) == 1 else "carry"
        entry = notices.find("referenced", name=lid) if notices else None
        if entry is None:
            collected.gaps.append(f"{what}: {', '.join(users)} {verb} {under} and no shipped package carries {missing}")
            continue
        if not any(full(text) for _, text in entry.texts):
            raise BundleError(f"{NOTICE_FOLDER}: the text listed for {lid} is not {missing}")
        pkg = Package(lid, entry.version, entry.data["license"], note=f"{', '.join(users)} {verb} {under}, which refers to this text.")
        _take(entry, pkg, collected.gaps, what)
        collected.referenced.append(pkg)


# --- 동봉 런타임의 CPython 층 · 설치 파일 층 ------------------------------------------------------------------------------

#: 동봉 런타임에서 목록이 모두 덮어야 하는 파일(뿌리와 `DLLs/` 의 이것들. `Lib/site-packages` 는 PyPI 절이 덮는다)
RUNTIME_BINARIES = (".dll", ".pyd", ".exe")
#: 맥의 실행 파일은 이름에 끝이 없어 맨 앞 네 바이트로 안다(64비트 Mach-O)
MACH_O = b"\xcf\xfa\xed\xfe"
#: app-builder-lib 의 `out/toolsets/windows.js` 가 NSIS 묶음을 고정한 줄: getBinFromUrl)("<묶음>", "<파일>", "<sha256>")
NSIS_PIN = re.compile(r'getBinFromUrl\)\("(nsis[^"]*)", "[^"]*", "([0-9a-f]{64})"\)')


def runtime_identity(runtime_json: Path) -> tuple[str, str]:
    """`desktop/runtime.json` → (CPython 판, 런타임 자산 sha256). 자산이 같으면 그 안의 모든 파일이 같다."""
    try:
        python = json.loads(runtime_json.read_text(encoding="utf-8")).get("python") or {}
    except (OSError, json.JSONDecodeError) as exc:
        raise BundleError(f"cannot read {runtime_json}: {exc}") from exc
    if not python.get("version") or not python.get("sha256"):
        raise BundleError(f"{runtime_json} names no python version and sha256")
    return str(python["version"]), str(python["sha256"])


def _is_mach_o(path: Path) -> bool:
    with path.open("rb") as file:
        return file.read(len(MACH_O)) == MACH_O


def _runtime_binaries(root: Path, target: str) -> list[str]:
    if target == "darwin":
        files = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()}
        return sorted(rel for rel, p in files.items() if not rel.startswith("Lib/site-packages/") and _is_mach_o(p))
    found = [p.name for p in root.iterdir() if p.is_file() and p.suffix.lower() in RUNTIME_BINARIES]
    dlls = root / "DLLs"
    if dlls.is_dir():
        found += [f"DLLs/{p.name}" for p in dlls.iterdir() if p.is_file() and p.suffix.lower() in RUNTIME_BINARIES]
    return sorted(found)


def collect_runtime(root: Path, runtime_json: Path, notices: NoticeTexts | None, gaps: list[str],
                    target: str = "win32") -> tuple[str, list[Package]]:
    """동봉 런타임의 각 부분 → 고지 글 폴더의 runtime 항목. 런타임 자산이 목록과 다르면 모든 항목이 빈칸으로 돌아간다(옛 글을 쓰지 않는다)."""
    if not root.is_dir():
        raise BundleError(f"the bundled runtime {root} is not a folder")
    version, digest = runtime_identity(runtime_json)
    label = f"CPython {version} (runtime asset sha256 `{digest}`)"
    entries = notices.of("runtime") if notices else []
    if not entries:
        gaps.append(f"the bundled runtime (CPython {version}): {NOTICE_FOLDER} names none of its parts")
        return label, []
    want = notices.runtime
    if (str(want.get("python", "")), str(want.get("sha256", ""))) != (version, digest):
        for entry in entries:
            entry.used = True
            gaps.append(f"{entry.name} {entry.version} in the bundled runtime: {NOTICE_FOLDER} has its text for CPython "
                        f"{want.get('python')} (asset sha256 {str(want.get('sha256', ''))[:12]}), this build ships CPython {version} "
                        f"(asset sha256 {digest[:12]})")
        return label, []
    covered: set[str] = set()
    packages = []
    for entry in entries:
        what = f"{entry.name} {entry.version} in the bundled runtime"
        files = list(entry.data["files"])
        covered.update(files)
        absent = [rel for rel in files if not (root / rel).is_file()]
        if absent:
            gaps.append(f"{what}: {NOTICE_FOLDER} names files the runtime does not have ({', '.join(absent)})")
        pkg = Package(entry.name, entry.version, entry.data["license"])
        pkg.details.append("- Files: " + ", ".join(f"`python/{rel}`" for rel in files))
        for shipped in entry.data.get("shipped") or []:
            rel = shipped.get("path", "")
            path = root / rel
            if not rel or not path.is_file():
                gaps.append(f"{what}: the runtime has no {rel or '(unnamed file)'} to quote")
                continue
            text = read_text(path)
            if shipped.get("contains") and shipped["contains"] not in text:
                gaps.append(f"{what}: python/{rel} no longer says {shipped['contains']!r}")
                continue
            pkg.files.append((f"python/{rel}", text))
            pkg.details.append(f"- Text `python/{rel}`: ships in the runtime")
        _take(entry, pkg, gaps, what)
        packages.append(pkg)
    for rel in _runtime_binaries(root, target):
        if rel not in covered:
            gaps.append(f"bundled runtime file python/{rel}: no runtime entry of {NOTICE_FOLDER} names it")
    return label, packages


def installer_identity(app_builder: Path) -> tuple[str, dict[str, str]]:
    """app-builder-lib 폴더 → (판, NSIS 묶음 이름 → sha256). electron-builder 는 그 sha256 으로 받은 묶음을 대조한다."""
    try:
        version = str(json.loads((app_builder / "package.json").read_text(encoding="utf-8"))["version"])
        toolset = (app_builder / "out" / "toolsets" / "windows.js").read_text(encoding="utf-8")
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        raise BundleError(f"cannot read the electron-builder NSIS pins in {app_builder}: {exc}") from exc
    pins = dict(NSIS_PIN.findall(toolset))
    if not pins:
        raise BundleError(f"{app_builder}/out/toolsets/windows.js pins no NSIS bundle")
    return version, pins


def collect_installer(app_builder: Path, notices: NoticeTexts | None, gaps: list[str]) -> tuple[str, list[Package]]:
    """설치 파일의 각 부분 → 고지 글 폴더의 installer 항목. electron-builder 판이나 NSIS 묶음 고정값이 목록과 다르면 모든 항목이 빈칸으로 돌아간다."""
    version, pins = installer_identity(app_builder)
    label = f"electron-builder (app-builder-lib {version}) with " + ", ".join(f"`{name}`" for name in sorted(pins))
    entries = notices.of("installer") if notices else []
    if not entries:
        gaps.append(f"the Windows installer (app-builder-lib {version}): {NOTICE_FOLDER} names none of its parts")
        return label, []
    want = notices.installer
    if str(want.get("app-builder-lib", "")) != version or (want.get("bundles") or {}) != pins:
        for entry in entries:
            entry.used = True
            gaps.append(f"{entry.name} {entry.version} in the Windows installer: {NOTICE_FOLDER} has its text for app-builder-lib "
                        f"{want.get('app-builder-lib')} and its NSIS pins, this build uses app-builder-lib {version} with "
                        f"{', '.join(f'{k} {v[:12]}' for k, v in sorted(pins.items()))}")
        return label, []
    packages = []
    for entry in entries:
        if entry.data["bundle"] not in pins:
            raise BundleError(f"{NOTICE_FOLDER}/{NOTICE_MANIFEST}: {entry.name} names the bundle {entry.data['bundle']!r}, "
                              "which electron-builder does not pin")
        pkg = Package(entry.name, entry.version, entry.data["license"])
        pkg.details.append(f"- In: {'; '.join(entry.data['components'])} (from electron-builder's `{entry.data['bundle']}`)")
        _take(entry, pkg, gaps, f"{entry.name} {entry.version} in the Windows installer")
        packages.append(pkg)
    return label, packages


# --- 채팅 엔진 층(D659, WS14 설계 §10) --------------------------------------------------------------------------------------

#: 엔진 층(`desktop/scripts/stage-engine.mjs` 가 굽는 `staging/engine`, 설치본의 `resources/engine`)의 매니페스트. 포크의
#: `scripts/nabla/stage-engine-bundle.ts` 가 쓴다(포크 interface.md 2a절) - 커밋 · 엔진 판 · Node 판 · 런타임 꾸러미(`packages`) · 파일마다 sha256
ENGINE_MANIFEST = ".nabla-engine.json"
#: 포크 빌드가 짓는 엔진의 고지 목록(항목마다 이름 · 판 · 밝힌 라이선스 · 고지 글 · 출처 · 그 꾸러미가 든 묶음 `bundles`)과 그 목록에서 층이 싣는 묶음.
#: 서버만 싣는 층(D685 M3)은 굽기가 서버 묶음의 목록을 서버 곁에 쓴다. 핀이 그 전의 커밋이면 층은 엔진 웹(`dist/client`)과 웹 빌드의 목록을 싣는다 -
#: 그 웹도 층에 실리므로 그 묶음까지 적는다. T3 의 데스크톱 · 모바일 · 장치 도구 묶음은 싣지 않는다(D648 6 - T3 의 Electron 앱은 배포하지 않는다)
ENGINE_NOTICE_LISTS = (
    ("server/apps/server/dist/third-party-licenses.json", ("server",)),
    ("server/apps/server/dist/client/third-party-licenses.json", ("server", "web")),
)
ENGINE_NODE_LICENSE = "node/LICENSE"
#: 묶음에 보이는 엔진 층의 자리 머리(설치 폴더의 `resources` 기준 - 런타임이 `python/` 이듯 엔진은 `engine/`)
ENGINE_SHOWN = "engine"
#: 고지 목록의 묶음과 묶음에 적는 이름
ENGINE_BUNDLES = {"server": "server bundle", "web": "web bundle"}
#: 화면 묶음이 함께 굽는 엔진 웹(Chat 의 네이티브 런타임, D685 M3)의 고지 목록 - 빌드(`runtime/apps/web/vite/nablaNative.ts`)가 묶음 곁에 쓴다.
#: 그 목록의 웹 묶음 항목을 싣는다. 묶음에 보이는 자리는 설치 폴더의 `resources` 기준이다
RUNTIME_WEB_LIST = "frontend/dist/third-party-licenses.json"
RUNTIME_WEB_SHOWN = f"app/{RUNTIME_WEB_LIST}"
RUNTIME_WEB_PLACE = "the screen bundle's Chat runtime"
#: 런타임 꾸러미(`server/node_modules/<이름>`) 안에서 글로 옮기는 파일 - 이름 어디에든 이 낱말이 든 것(뿌리의 LICENSE 꼴에 더해 묶음 도구가 곁에
#: 둔 `<묶음>.js.LICENSE.txt` · `ThirdPartyNotices.txt`)을 하위 폴더(`lib/` · `vendor/`)까지, 그리고 `licenses/` 폴더의 글 전부
ENGINE_NOTICE_NAME = re.compile(r"licen[cs]e|notice|copying|copyright|authors", re.I)
#: 이름이 고지 꼴이어도 코드 · 자료 · 바이너리면 옮기지 않는다
ENGINE_SKIP_SUFFIXES = CODE_SUFFIXES | {".exe", ".wasm", ".png", ".ico", ".svg", ".woff", ".woff2", ".ttf", ".otf"}
#: 엔진 꾸러미가 밝힌 라이선스 가운데 사람의 결정 없이 싣는 SPDX 식별자(대소문자 무시). 식은 AND 면 모두, OR 면 하나만 이 안에 들면 되고 OR 은
#: 그 하나를 고른다(묶음의 Note 줄). 그 밖 - 비공개 약관(`SEE LICENSE IN …`, `UNLICENSED`), copyleft(LGPL · GPL · AGPL · 단독 MPL), 예외 조항
#: (`WITH`), 모르는 이름, 읽지 못한 식 - 은 주인의 결정 기록 전에는 빈칸이다(WS14 설계 §15 의 5, D648 8, AGENTS.md 의 D511 절)
ENGINE_PERMISSIVE = frozenset(name.lower() for name in (
    "MIT", "MIT-0", "ISC", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "0BSD", "Zlib", "CC0-1.0", "OFL-1.1", "Unlicense",
    "BlueOak-1.0.0", "Python-2.0"))
_SPDX_TOKEN = re.compile(r"\s*(\(|\)|[A-Za-z0-9][A-Za-z0-9.+-]*)")
#: 고지 글 폴더에 그 꾸러미 항목이 없을 때의 빈칸 까닭(항목이 있으면 그 `open` 이 까닭이다)
HELD_REASON = ("its license `{license}` is not on the permissive list, so a release needs the owner's recorded decision before it ships it "
               "(WS14 design section 15 item 5, D648 8)")


class _Unreadable(Exception):
    """읽지 못한 SPDX 식 - 허용으로 넘기지 않는다."""


def permissive_license(expression: str) -> str | None:
    """엔진 꾸러미가 밝힌 SPDX 식 → 사람의 결정 없이 싣는 꼴(OR 이면 고른 하나, AND 면 그 모두). 허용 목록 밖이거나 읽지 못하면 None."""
    tokens, pos, text = [], 0, (expression or "").strip()
    while pos < len(text):
        m = _SPDX_TOKEN.match(text, pos)
        if not m:
            return None
        tokens.append(m.group(1))
        pos = m.end()
    i = 0

    def word(at: int) -> str:
        return tokens[at].upper() if at < len(tokens) else ""

    def take() -> str:
        nonlocal i
        if i >= len(tokens):
            raise _Unreadable
        i += 1
        return tokens[i - 1]

    def atom() -> str | None:
        token = take()
        if token == "(":
            inner = expr()
            if take() != ")":
                raise _Unreadable
            return inner
        if token == ")" or token.upper() in ("AND", "OR", "WITH") or word(i) == "WITH":
            raise _Unreadable                                 # 예외 조항(`WITH`)은 사람이 읽는다
        return token if token.lower() in ENGINE_PERMISSIVE else None

    def conj() -> str | None:
        parts = [atom()]
        while word(i) == "AND":
            take()
            parts.append(atom())
        return None if None in parts else " AND ".join(parts)

    def expr() -> str | None:
        options = [conj()]
        while word(i) == "OR":
            take()
            options.append(conj())
        return next((option for option in options if option is not None), None)

    try:
        chosen = expr()
    except _Unreadable:
        return None
    return chosen if i == len(tokens) else None


@dataclass
class _Held:
    """주인의 결정을 기다리는 엔진 꾸러미 하나(이름 · 판) - 그것이 든 자리와 그 절들."""
    license: str
    places: list[str] = field(default_factory=list)
    packages: list[Package] = field(default_factory=list)


def _engine_manifest(layer: Path) -> dict:
    """엔진 층의 매니페스트. 층이 아니거나 꼴이 틀리면 BundleError(빈칸이 아니다 - stage-engine 이 그런 층을 내지 않는다)."""
    if not layer.is_dir():
        raise BundleError(f"the chat engine layer {layer} is not a folder")
    path = layer / ENGINE_MANIFEST
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BundleError(f"cannot read the chat engine manifest {path}: {exc}") from exc
    if not (isinstance(manifest, dict) and manifest.get("schema") == 1 and re.fullmatch(r"[0-9a-f]{40}", str(manifest.get("commit")))
            and isinstance(manifest.get("version"), str) and isinstance(manifest.get("node"), dict)
            and isinstance(manifest.get("packages"), list) and isinstance(manifest.get("files"), dict)):
        raise BundleError(f"{path} is not a chat engine manifest (schema 1 with commit, version, node, packages and files)")
    return manifest


def _engine_bytes(layer: Path, files: dict, rel: str) -> bytes:
    """층의 파일 하나 - 매니페스트가 같은 sha256 으로 적은 바이트여야 한다(묶음이 인용하는 글이 구운 층의 그 글이다). 아니면 BundleError."""
    want = files.get(rel)
    if not isinstance(want, str):
        raise BundleError(f"the chat engine manifest does not list {rel}")
    try:
        raw = (layer / rel).read_bytes()
    except OSError as exc:
        raise BundleError(f"cannot read {ENGINE_SHOWN}/{rel}: {exc}") from exc
    if hashlib.sha256(raw).hexdigest() != want:
        raise BundleError(f"{ENGINE_SHOWN}/{rel} changed since the engine was baked (its sha256 is not the one the engine manifest records)")
    return raw


def _engine_parts(layer: Path, manifest: dict, notices: NoticeTexts | None, gaps: list[str]) -> list[Package]:
    """엔진 자신의 고지 둘 - 엔진이 갈라져 나온 T3 Code(고지 글 폴더의 글, 그것을 잰 포크 커밋의 엔진일 때만)와 엔진을 돌리는 Node(그 판이고 층이
    싣는 LICENSE 가 고지 글 폴더가 이름을 든 상류 바이트일 때만). 맞지 않으면 옛 글을 쓰지 않고 빈칸이다."""
    files, commit = manifest["files"], manifest["commit"]
    node_version = str(manifest["node"].get("version", ""))
    parts = []
    fork = notices.find("engine", component="fork") if notices else None
    if fork is None:
        gaps.append(f"the chat engine (engine commit {commit[:12]}): {NOTICE_FOLDER} has no notice of the T3 Code fork it is built from")
    elif fork.data["commit"] != commit:
        fork.used = True
        gaps.append(f"{fork.name} {fork.version} in the chat engine: {NOTICE_FOLDER} has its notice checked for engine commit "
                    f"{fork.data['commit'][:12]}, this build ships engine commit {commit[:12]}")
    else:
        pkg = Package(fork.name, fork.version, fork.data["license"])
        pkg.details.append(f"- The engine: build `{manifest['version']}`, engine commit `{commit}`")
        _take(fork, pkg, gaps, f"{fork.name} {fork.version} in the chat engine")
        parts.append(pkg)
    node = notices.find("engine", component="node") if notices else None
    if node is None:
        gaps.append(f"Node.js {node_version} in the chat engine: {NOTICE_FOLDER} has no text of its license")
        return parts
    node.used = True
    shipped = hashlib.sha256(_engine_bytes(layer, files, ENGINE_NODE_LICENSE)).hexdigest()
    named = list(node.data.get("files") or [])
    absent = [rel for rel in named if rel not in files]
    if node.version != node_version:
        gaps.append(f"{node.name} in the chat engine: {NOTICE_FOLDER} has the license of {node.version}, this build ships {node_version}")
    elif shipped not in [spec.get("upstream_sha256") for spec in node.data.get("texts", [])]:
        gaps.append(f"{node.name} {node.version} in the chat engine: the shipped {ENGINE_SHOWN}/{ENGINE_NODE_LICENSE} is not the text "
                    f"{NOTICE_FOLDER} names by its upstream sha256")
    elif absent:
        gaps.append(f"{node.name} {node.version} in the chat engine: {NOTICE_FOLDER} names files the engine does not have "
                    f"({', '.join(absent)})")
    else:
        pkg = Package(node.name, node.version, node.data["license"])
        if named:
            pkg.details.append("- Files: " + ", ".join(f"`{ENGINE_SHOWN}/{rel}`" for rel in named))
        pkg.details.append(f"- Text `{ENGINE_SHOWN}/{ENGINE_NODE_LICENSE}`: ships in the engine, with the same words as the text below")
        _take(node, pkg, gaps, f"{node.name} {node.version} in the chat engine")
        parts.append(pkg)
    return parts


def _notice_list(raw_bytes: bytes, shown: str, carried: tuple[str, ...]) -> list[dict]:
    """포크 빌드가 짓는 고지 목록 → 항목(이름 · 판 · 밝힌 라이선스 · 글 · 출처 · `carried` 가운데 그 항목이 든 묶음). 묶음과 상관없이 모두 돌려준다 -
    글 없는 런타임 꾸러미가 같은 판의 항목을 찾는다. 꼴이 틀리면 BundleError."""
    try:
        data = json.loads(decode_text(raw_bytes))
    except ValueError as exc:
        raise BundleError(f"{shown} is not JSON: {exc}") from exc
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(data, dict) or data.get("schemaVersion") != 1 or not isinstance(entries, list):
        raise BundleError(f"{shown} is not the engine's notice list (schemaVersion 1 with entries)")
    found = []
    for raw in entries:
        if not (isinstance(raw, dict) and isinstance(raw.get("name"), str) and raw["name"].strip()
                and isinstance(raw.get("bundles"), list) and isinstance(raw.get("license"), str) and isinstance(raw.get("noticeText"), str)
                and (raw.get("version") is None or isinstance(raw.get("version"), str))
                and (raw.get("sourceUrl") is None or isinstance(raw.get("sourceUrl"), str)) and raw.get("kind") in ("package", "custom")):
            raise BundleError(f"{shown}: an entry is not a notice with kind, name, version, license, noticeText, sourceUrl and bundles: "
                              f"{str(raw)[:120]}")
        found.append({"name": raw["name"], "version": raw.get("version") or "no version stated", "license": raw["license"],
                      "text": raw["noticeText"], "source": raw.get("sourceUrl") or "", "custom": raw["kind"] == "custom",
                      "bundles": [bundle for bundle in carried if bundle in raw["bundles"]]})
    return found


def _engine_notice_list(layer: Path, files: dict) -> tuple[str, list[dict]]:
    """층이 싣는 고지 목록(ENGINE_NOTICE_LISTS 가운데 매니페스트가 적은 첫 것) → (그 자리, 항목). 하나도 없으면 BundleError."""
    for rel, carried in ENGINE_NOTICE_LISTS:
        if rel in files:
            return rel, _notice_list(_engine_bytes(layer, files, rel), f"{ENGINE_SHOWN}/{rel}", carried)
    raise BundleError("the chat engine manifest lists no notice list (" + " or ".join(rel for rel, _ in ENGINE_NOTICE_LISTS) + ")")


def _license_rule(pkg: Package, places: list[str], held: dict[tuple[str, str], _Held]) -> None:
    """허용 라이선스면 OR 에서 고른 쪽을 Note 로 적고, 아니면 주인의 결정을 기다리는 꾸러미로 모은다(빈칸은 _held_gaps 가 꾸러미마다 하나 적는다)."""
    chosen = permissive_license(pkg.license)
    if chosen is None:
        item = held.setdefault((pkg.name, pkg.version), _Held(pkg.license))
        item.places += [place for place in places if place not in item.places]
        item.packages.append(pkg)
    elif re.search(r"\bOR\b", pkg.license, re.I):
        pkg.note = f"{pkg.note} Offered under `{pkg.license}`; Nabla ships it under {chosen}.".strip()


def _listed_packages(listed: list[dict], gaps: list[str], held: dict[tuple[str, str], _Held], *, shown: str,
                     places_of: Callable[[list[str]], list[str]], where: str) -> list[Package]:
    """고지 목록(`shown`)에서 그 자리가 싣는 묶음의 항목 → 절(`where` 는 든 자리를 적는 줄, `{}` 에 자리 이름). 글이 빈 항목은 빈칸이다."""
    packages = []
    for item in listed:
        if not item["bundles"]:
            continue
        places = places_of(item["bundles"])
        pkg = Package(item["name"], item["version"], item["license"])
        pkg.details.append(where.format(" and ".join(places)))
        if item["custom"]:     # 엔진 빌드가 스스로 적은 항목(옮긴 코드 · 글꼴 · 소리) - 같은 이름의 꾸러미 항목과 가려 읽히게
            pkg.details.append("- Listed by the engine's build for vendored code or an asset, not as an npm package")
        if item["source"]:
            pkg.details.append(f"- Source: {item['source']}")
        if item["text"].strip():
            pkg.files.append((f"{shown}: {item['name']} {item['version']}", _clean(item["text"])))
        else:
            gaps.append(f"Chat engine package {item['name']} {item['version']} ({', '.join(places)}): the engine's notice list has no text "
                        "for it")
        _license_rule(pkg, places, held)
        packages.append(pkg)
    return sorted(packages, key=lambda p: (p.name.lower(), p.version))


def _engine_bundles(listed: list[dict], gaps: list[str], held: dict[tuple[str, str], _Held], rel: str) -> list[Package]:
    """층의 고지 목록에서 층이 싣는 묶음(서버 · 핀이 옛 커밋이면 웹까지)의 항목 → 절."""
    return _listed_packages(listed, gaps, held, shown=f"{ENGINE_SHOWN}/{rel}", where="- In the engine's {}",
                            places_of=lambda bundles: [ENGINE_BUNDLES[bundle] for bundle in bundles])


def collect_runtime_web(list_file: Path, gaps: list[str], held: dict[tuple[str, str], _Held]) -> list[Package]:
    """화면 묶음이 함께 굽는 엔진 웹의 고지 목록(빌드가 `frontend/dist` 에 쓴다) → 그 웹 묶음 꾸러미의 절. 허용 목록 밖의 라이선스는 엔진 꾸러미처럼
    주인의 결정을 기다린다(`held` - 결정은 고지 글 폴더의 엔진 꾸러미 항목이 적는다). 목록이 없거나 꼴이 틀리면 BundleError."""
    try:
        raw = list_file.read_bytes()
    except OSError as exc:
        raise BundleError(f"cannot read the Chat runtime's notice list {list_file}: {exc}") from exc
    listed = _notice_list(raw, RUNTIME_WEB_SHOWN, ("web",))
    return _listed_packages(listed, gaps, held, shown=RUNTIME_WEB_SHOWN, where="- In {}",
                            places_of=lambda _bundles: [RUNTIME_WEB_PLACE])


def _engine_notice_files(files: dict, path: str) -> list[str]:
    """런타임 꾸러미(`server/<path>`) 안의 고지 글 - 매니페스트가 적은 파일 가운데 이름이 고지 꼴인 것과 `licenses/` 폴더의 것. 안에 든 다른
    꾸러미(`node_modules/`)는 그 꾸러미가 따로 센다."""
    prefix = f"server/{path}/"
    found = []
    for rel in files:
        if not rel.startswith(prefix):
            continue
        parts = rel[len(prefix):].split("/")
        folders = [part.lower() for part in parts[:-1]]
        if "node_modules" in folders or Path(parts[-1]).suffix.lower() in ENGINE_SKIP_SUFFIXES:
            continue
        if ENGINE_NOTICE_NAME.search(parts[-1]) or "licenses" in folders:
            found.append(rel)
    return sorted(found, key=str.lower)


def _repository_url(manifest: dict) -> str:
    """package.json 의 저장소 주소를 견줄 꼴로(`git+` · `git://` · `github:` · `.git` 을 걷는다). 없으면 빈 글자."""
    repo = manifest.get("repository")
    url = repo.get("url") if isinstance(repo, dict) else repo
    if not isinstance(url, str):
        return ""
    url = re.sub(r"^git\+", "", url.strip())
    url = re.sub(r"^git://", "https://", url)
    url = re.sub(r"^github:", "https://github.com/", url)
    return re.sub(r"\.git$", "", url).rstrip("/")


def _platform_parent(name: str, version: str, manifest: dict, installed: list[tuple[dict, dict]], files: dict):
    """글 없는 플랫폼 꾸러미의 부모 - 같은 층의 꾸러미 가운데 선택 의존성으로 이 이름을 이 판에 묶고, 같은 저장소 · 같은 라이선스를 밝히고,
    스스로 고지 글을 싣는 것. 넷 가운데 하나라도 아니면 None(부모의 글로 덮지 않는다)."""
    repo, license = _repository_url(manifest).lower(), _npm_license({}, manifest)
    if not repo:
        return None
    for raw, parent in installed:
        if (raw["name"] != name and (parent.get("optionalDependencies") or {}).get(name) == version
                and _repository_url(parent).lower() == repo and _npm_license({}, parent) == license
                and _engine_notice_files(files, raw["path"])):
            return raw, parent
    return None


def _engine_runtime(layer: Path, manifest: dict, listed: list[dict], gaps: list[str], held: dict[tuple[str, str], _Held],
                    notice_list: str) -> list[Package]:
    """런타임 꾸러미(매니페스트의 `packages`, `server/node_modules`) → 절. 꾸러미 안의 고지 글을 옮기고, 없으면 고지 목록의 같은 판 항목, 그것도
    없으면 같은 저장소의 부모가 그 판으로 묶은 플랫폼 꾸러미의 부모 글을 쓴다. 셋 다 아니면 빈칸이다."""
    files = manifest["files"]
    installed = []
    for raw in manifest["packages"]:
        if not (isinstance(raw, dict) and all(isinstance(raw.get(key), str) and raw[key] for key in ("path", "name", "version"))
                and raw["path"].startswith("node_modules/") and ".." not in raw["path"].split("/")):
            raise BundleError(f"the chat engine manifest lists a runtime package without its path, name and version: {str(raw)[:120]}")
        rel = f"server/{raw['path']}/package.json"
        try:
            installed.append((raw, json.loads(decode_text(_engine_bytes(layer, files, rel)))))
        except ValueError as exc:
            raise BundleError(f"{ENGINE_SHOWN}/{rel} is not JSON: {exc}") from exc
    listed_by = {(item["name"], item["version"]): item for item in listed if item["text"].strip()}
    packages = []
    for raw, pkgjson in installed:
        name, version = raw["name"], raw["version"]
        what = f"Chat engine runtime package {name} {version}"
        if pkgjson.get("name") != name or str(pkgjson.get("version")) != version:
            gaps.append(f"{what}: {ENGINE_SHOWN}/server/{raw['path']}/package.json names {pkgjson.get('name')} {pkgjson.get('version')}")
            continue
        pkg = Package(name, version, _npm_license({}, pkgjson))
        pkg.files = [(f"{ENGINE_SHOWN}/{rel}", decode_text(_engine_bytes(layer, files, rel))) for rel in _engine_notice_files(files, raw["path"])]
        if not pkg.files:
            entry = listed_by.get((name, version))
            parent = None if entry else _platform_parent(name, version, pkgjson, installed, files)
            if entry:
                pkg.note = (f"The package ships no license file; the text is its entry in the engine's notice list "
                            f"(`{ENGINE_SHOWN}/{notice_list}`).")
                pkg.files = [(f"{ENGINE_SHOWN}/{notice_list}: {name} {version}", _clean(entry["text"]))]
            elif parent:
                prow, pjson = parent
                pkg.note = (f"The package ships no license file. It is the platform build of {prow['name']} {prow['version']} from the same "
                            f"repository ({_repository_url(pjson)}), which names it as an optional dependency at this version; "
                            f"{prow['name']}'s license files are quoted.")
                pkg.files = [(f"{ENGINE_SHOWN}/{rel}", decode_text(_engine_bytes(layer, files, rel)))
                             for rel in _engine_notice_files(files, prow["path"])]
            else:
                gaps.append(f"{what}: the package ships no license file and the engine's notice list has no entry for this version")
        _license_rule(pkg, [f"{ENGINE_SHOWN}/server/{raw['path']}"], held)
        packages.append(pkg)
    return sorted(packages, key=lambda p: (p.name.lower(), p.version))


#: 결정 기록이 주인의 재배포 승인을 싣는 블록의 이름(펜스 코드 블록의 정보 글, D666 7). 게이트는 이 블록만 읽고 기록의 다른 글은 읽지 않는다
OWNER_BLOCK = "nabla-owner-decisions"
_OWNER_OPEN = "```" + OWNER_BLOCK
_OWNER_CLOSE = "```"
# 블록의 몸 한 줄 - 이름 · 판은 역따옴표 한 쌍으로 싸거나(빈칸이 든 이름) 빈칸 · 역따옴표 없는 한 낱말이다. 줄 전체가 이 꼴이어야 한다
_OWNER_LINE = re.compile(r"Owner decision: (?:`([^`\n]+)`|([^\s`]+)) (?:`([^`\n]+)`|([^\s`]+)) approved for redistribution")
# 블록을 열려는 줄 - 펜스 표지(``` · ~~~) 뒤에 블록 이름이 오면 줄의 어디에 있든(인용 · 목록 · 들여쓰기 · 주석 · 다른 펜스 안) 센다
_OWNER_MENTION = re.compile(rf"(?:`{{3,}}|~{{3,}})[ \t]*{re.escape(OWNER_BLOCK)}")
#: 결정 기록 파일의 정식 이름 - `docs/decisions` 바로 아래의 `d<번호>-<소문자 슬러그>.md`(선행 0 · 밑줄 · 대문자 · 끝 줄바꿈 금지). 게이트와
#: tests/governance/test_decision_refs.py(디스크의 기록 이름을 잰다)가 이 하나를 쓴다(R7-C W4 · R8-C P2)
DECISION_RECORD_NAME = re.compile(r"\Ad([1-9][0-9]*)-[a-z0-9]+(?:-[a-z0-9]+)*\.md\Z")
#: 결정 번호가 가질 수 있는 최대 자릿수 - 지나치게 긴 숫자 글이 `int()` 의 `ValueError` 로 빠지지 않게 막는다(R8-C P3)
_DECISION_NUMBER_MAX_DIGITS = 10
#: nabla-dev 체크아웃에만 있는 분류 매니페스트와 비공개 코드(desktop/scripts/stage-app.mjs 의 checkComposition 과 같은 판별, D663).
#: 공개 저장소(Nablanous/nabla) 체크아웃에는 이 가운데 어느 것도 없다
_DEV_TREE_MARKERS = (
    "scripts/oss_manifest.json",
    "backend/mcp",
    "backend/del_assistant.py",
    "backend/people_api.py",
)


def _path_absent(path: Path) -> bool:
    """경로가 디스크에 아예 없는가(깨진 심볼릭 링크 · 보통 파일은 '없음'으로 보지 않는다)."""
    return not path.exists() and not path.is_symlink()


def _is_open_source_tree(src: Path) -> bool:
    """`src` 가 공개 저장소 체크아웃인지 판별한다(분류 매니페스트도 비공개 코드도 없다 - stage-app.mjs 의 checkComposition 과 같은 기준)."""
    return all(_path_absent(src / rel) for rel in _DEV_TREE_MARKERS)


def _decision_number(decision: str, name: str) -> str:
    """결정 번호(`D<숫자>`)의 꼴을 잰다. 숫자 부분이 없거나 지나치게 길면 BundleError."""
    m = re.fullmatch(r"D([0-9]+)", decision)
    if not m or len(m.group(1)) > _DECISION_NUMBER_MAX_DIGITS:
        raise BundleError(f"{NOTICE_FOLDER}/{NOTICE_MANIFEST}: {name} names the decision {decision!r}, "
                          "which is not a decision number (D and its digits)")
    return m.group(1)


def _decision_record(folder: Path | None, decision: str, name: str, version: str) -> str:
    """결정 번호(`D<번호>`) → 그 꾸러미의 그 판을 재배포해도 된다고 적은 결정 기록(`docs/decisions/d<번호>-*.md`)의 저장소 경로. 없으면 BundleError -
    주인의 결정은 기록으로만 선다(WS14 설계 §15 의 5). 승인은 기록의 승인 블록(`owner_decisions`)에 든 줄 `Owner decision: <이름> <판> approved for
    redistribution` 하나다 - 블록 밖의 같은 줄은 아무것도 승인하지 않는다. 산문은 읽지 않으므로 산문으로 조건을 달 수 없고, 조건이 남은 결정은 블록에
    넣지 않는다. 꾸러미를 이름으로 들기만 하는 기록은 승인이 아니다 - 결정을 미루는 기록(D659 의 「정하지 않은 것」)도 그 꾸러미들을 이름으로 든다.
    판이 다르면 다시 정한다. 이 줄은 법률 검토를 뜻하지 않는다(D666 은 변호사의 검토 없이 주인이 정했다). 이 생성기는 결정을 짓지 않고 기록이
    있는지만 잰다."""
    number = _decision_number(decision, name)
    where = f"{NOTICE_FOLDER}/{NOTICE_MANIFEST}: {name} names the decision {decision!r}"
    if folder is None or not folder.is_dir():
        raise BundleError(f"{where}, and there is no docs/decisions folder to check the decision record in")
    # 그 번호를 이름 머리에 단 바로 아래 항목은 대소문자 · 선행 0 · 꼴과 상관없이 모두 센다(파일 시스템의 글롭에 기대지 않는다, R7-C W4)
    digits = number.lstrip("0") or "0"
    same = re.compile(rf"\Ad0*{digits}(?![0-9])", re.I)
    records = sorted((p for p in folder.iterdir() if same.match(p.name)), key=lambda p: p.name)
    if not records:
        raise BundleError(f"{where}, but docs/decisions has no d{number}-*.md")
    # 번호 하나는 기록 하나다(R6-C 2) - 같은 번호의 둘째 기록이 이름 붙은 결정에 없는 승인을 보태거나, 첫 승인 뒤라 검사 없이 지나가지 않게 한다
    if len(records) > 1:
        raise BundleError(f"{where}, but docs/decisions has {len(records)} records with that number "
                          f"({', '.join(f'docs/decisions/{p.name}' for p in records)}); a decision number names exactly one record")
    path = records[0]
    shown = f"docs/decisions/{path.name}"
    # 하나뿐인 항목도 정식 기록이어야 한다 - 이름이 DECISION_RECORD_NAME 의 꼴이고 번호가 글자 그대로 같으며, 링크가 아닌 보통 파일이다(R7-C W4 · R8-C P2).
    # 이 게이트는 트리를 읽으므로 Git 이 추적하는 기록인지는 가리지 못한다(D668)
    canonical = DECISION_RECORD_NAME.fullmatch(path.name)
    if not canonical or canonical.group(1) != number or path.is_symlink() or not path.is_file():
        raise BundleError(f"{where}, but {shown} is not a decision record: a record is a regular file, not a link, "
                          f"named d<number>-<lowercase-slug>.md directly in docs/decisions")
    # 이름 · 판 그대로만 센다 - `@cursor/sdk` 의 승인은 `@cursor/sdk-win32-x64` 의 줄에 들어 있지 않다
    if (name, version) in owner_decisions(path.read_text(encoding="utf-8", errors="replace"), number, shown):
        return shown
    raise BundleError(f"{where}, but {shown} approves no "
                      f"`Owner decision: {name} {version} approved for redistribution` in its owner decision block "
                      f"(the one fenced {OWNER_BLOCK} block right after the record's title line; an approval line anywhere else counts for nothing)")


def owner_decisions(text: str, number: str, shown: str) -> set[tuple[str, str]]:
    """결정 기록 글 → 그 기록의 승인 블록이 승인한 `(이름, 판)`. 블록을 열려는 줄이 없으면 빈 집합이고, 블록의 꼴이 틀리면 BundleError 다(D666 7).

    블록은 기계가 읽는 닫힌 꼴이다. 산문이 승인 줄 하나를 제 블록으로 세우는지 Markdown 을 흉내 내어 가리던 판(R5 P1 과 그 재검토들)은 리뷰마다
    조건을 다는 새 꼴(빈 줄 뒤의 하위 항목, 같은 항목의 둘째 문단, 부모 항목, 결정 줄을 가리는 HTML 블록)을 놓쳤다. 그래서 자리를 하나로 묶었다:
    기록의 첫 줄이 `## D<번호>.` 제목(`<` 없음), 둘째 줄이 빈 줄, 셋째 줄이 정확히 ```` ```nabla-owner-decisions ```` 이고, 그 뒤 줄마다
    정확히 승인 줄 하나, 그리고 정확히 ```` ``` ```` 한 줄로 닫는다. 그 위에는 제목 한 줄뿐이라 블록은 주석 · HTML 블록 · 다른 코드 블록 안에 들 수
    없고, 줄머리에 서므로 인용 · 목록 안에도 들 수 없다. 블록 이름을 펜스 표지와 함께 든 줄이 그 셋째 줄 밖에 하나라도 있거나(둘째 블록, 들여쓴 ·
    인용한 · 목록 안의 · 주석 안의 블록), 몸에 빈 줄 · 꼴이 다른 줄(조건을 붙인 줄, 목록 표지, 앞뒤 빈칸)이 있거나, 몸이 비었거나, 닫히지 않으면
    블록을 받지 않는다 - 조용히 건너뛰지 않고 멈춘다. 블록 뒤의 글은 읽지 않는다: 그 글의 원시 HTML 이 CSS 를 따르는 렌더러에서 앞의 코드 블록을
    감추는 길은 이 판정 밖이다(D666 7)."""
    lines = text.split("\n")
    opened = [at for at, line in enumerate(lines) if _OWNER_MENTION.search(line)]
    if not opened:
        return set()
    if opened != [2] or lines[2] != _OWNER_OPEN or lines[1] != "" or not re.fullmatch(rf"## D{number}\. [^<]*", lines[0]):
        raise BundleError(f"{shown} opens an owner decision block ({OWNER_BLOCK}) somewhere other than right after its `## D{number}.` title line "
                          "and one blank line, or more than once; the block counts only there, once, as a fence of three backticks at the start of "
                          "its line")
    try:
        end = lines.index(_OWNER_CLOSE, 3)
    except ValueError:
        raise BundleError(f"{shown} does not close its owner decision block with a line of exactly three backticks") from None
    if end == 3:
        raise BundleError(f"{shown} has an empty owner decision block")
    approved: set[tuple[str, str]] = set()
    for line in lines[3:end]:
        found = _OWNER_LINE.fullmatch(line)
        if not found:
            raise BundleError(f"{shown} has a line in its owner decision block that is not exactly "
                              f"`Owner decision: <name> <version> approved for redistribution`: {line[:160]!r}")
        approved.add((found.group(1) or found.group(2), found.group(3) or found.group(4)))
    return approved


def _held_gaps(held: dict[tuple[str, str], _Held], notices: NoticeTexts | None, gaps: list[str], decisions: Path | None, *,
               allow_missing_decisions: bool = False) -> None:
    """주인의 결정을 기다리는 엔진 꾸러미마다 빈칸 하나(이름 순, 든 자리를 모두 적는다). 고지 글 폴더의 그 꾸러미 항목이 열린 것을 적으면 그것이
    까닭이고, 열린 것 없이 결정 번호를 적고 그 기록이 있으면 빈칸 없이 싣는다. 공개 저장소 체크아웃의 비엄격 굽기(`allow_missing_decisions=True`)에서
    `docs/decisions` 자체가 없는 경우에만 BundleError 대신 빈칸으로 남긴다 — `docs/decisions` 가 있거나, `--strict` 이거나, `nabla-dev` 트리이면
    변함없이 `_decision_record` 로 엄격히 검증한다."""
    for (name, version), item in sorted(held.items(), key=lambda pair: (pair[0][0].lower(), pair[0][1])):
        entry = notices.find("engine", component="package", name=name, version=version) if notices else None
        if entry is not None:
            entry.used = True
        if entry is not None and not entry.data.get("open") and entry.data.get("decision"):
            decision = str(entry.data["decision"])
            if allow_missing_decisions and (decisions is None or _path_absent(decisions)):
                _decision_number(decision, name)
                gaps.append(
                    f"Chat engine package {name} {version} ({', '.join(item.places)}): owner decision {decision} is recorded in the "
                    "internal dev repository (`docs/decisions`), which is not included in the open-source checkout, so the decision "
                    "record cannot be verified here"
                )
                for pkg in item.packages:
                    pkg.note = (f"{pkg.note} Owner decision {decision} is recorded in the internal dev repository (`docs/decisions`) "
                                "and could not be verified in this open-source checkout.").strip()
                continue
            record = _decision_record(decisions, decision, name, version)
            for pkg in item.packages:
                pkg.note = f"{pkg.note} Shipped under the owner's decision {decision} (`{record}`).".strip()
            continue
        reason = entry.data["open"] if entry is not None and entry.data.get("open") else HELD_REASON.format(license=item.license)
        gaps.append(f"Chat engine package {name} {version} ({', '.join(item.places)}): {reason}")
        for pkg in item.packages:
            pkg.note = f"{pkg.note} Held for the owner's recorded decision before a release ships it.".strip()


def collect_engine(layer: Path, notices: NoticeTexts | None, gaps: list[str],
                   held: dict[tuple[str, str], _Held]) -> tuple[str, list[Package], list[Package], list[Package], str]:
    """엔진 층 → (이름표, 엔진 자신의 고지, 층이 싣는 묶음의 꾸러미, 런타임 꾸러미, 층의 고지 목록 자리). 주인의 결정을 기다리는 꾸러미는 `held` 에
    모으고 빈칸은 부르는 쪽(`collect`)이 화면 묶음의 것과 함께 적는다."""
    manifest = _engine_manifest(layer)
    label = f"build `{manifest['version']}` (engine commit `{manifest['commit'][:12]}`)"
    parts = _engine_parts(layer, manifest, notices, gaps)
    rel, listed = _engine_notice_list(layer, manifest["files"])
    bundles = _engine_bundles(listed, gaps, held, rel)
    runtime = _engine_runtime(layer, manifest, listed, gaps, held, rel)
    return label, parts, bundles, runtime, rel


#: 맥 앱은 서명할 때 안의 네이티브 파일에도 제 서명을 붙인다(desktop/scripts/mac/seal.py)
MAC_SIGNED = " (but for the app's code signature on native files)"


def _fence(text: str) -> str:
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _section(title: str, intro: str, packages: list[Package], shown: dict[str, str], column: str = "Package") -> list[str]:
    lines = [f"# {title}", "", intro, "", f"| {column} | Version | License |", "|---|---|---|"]
    lines += [f"| `{_cell(p.name)}` | {_cell(p.version)} | {_cell(p.license)} |" for p in packages]
    for pkg in packages:
        lines += ["", f"## {pkg.name} {pkg.version}", "", f"- License: {pkg.license}"]
        if pkg.note:
            lines.append(f"- Note: {pkg.note}")
        lines += pkg.details
        if not pkg.files:
            lines.append("- License file: none in the package")
        for where, text in pkg.files:
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if digest in shown:
                lines += ["", f"`{where}`: the same text as `{shown[digest]}` above."]
                continue
            shown[digest] = where
            fence = _fence(text)
            lines += ["", f"`{where}`:", "", f"{fence}text", text.rstrip("\n"), fence]
    lines.append("")
    return lines


def render(collected: Collected, own: str, commit: str, *, terms: bool = False) -> str:
    mac = collected.target == "darwin"
    total_npm = sum(len(pkgs) for _, pkgs in collected.npm)
    whose = (f"The terms of the app are `{TERMS}` next to this file. The source that Nabla publishes is under `LICENSE`, and its attribution "
             "notice is `NOTICE`." if terms else
             "Nabla's own license is `LICENSE` next to this file, and its attribution notice is `NOTICE`.")
    head = [
        "# Third-party notices of the Nabla desktop app",
        "",
        f"This file ships with the Nabla desktop app{f' built from commit `{commit[:12]}`' if commit else ''}. "
        f"{whose}",
        "",
        "1. Code copied into Nabla's own source, with the full license texts: the repository's `THIRD_PARTY_LICENSES.md`, unchanged, below.",
        f"2. Python packages in the bundled runtime ({len(collected.python)}): every package the locked runtime installs "
        "(`uv export --locked --no-dev`), transitive ones included, with the license files each installed package carries.",
        f"3. npm packages ({total_npm}): every package that is not a development dependency in the lock files of the app's parts, "
        "transitive ones included, and the development dependencies whose code or text the build puts into the shipped files "
        "(each with a note), with the license files each installed package carries.",
    ]
    more = []
    web_in_layer = "web" in dict(ENGINE_NOTICE_LISTS).get(collected.engine_notice_list, ())
    carried = "server and web" if web_in_layer else "server"
    if collected.runtime_web_listed:
        more.append(f"The Chat runtime in the screen bundle ({len(collected.runtime_web)} packages): the chat engine's web, which the screen "
                    "bundle builds from its sources, from the notice list its build writes.")
    if collected.runtime:
        more.append(f"The bundled Python runtime ({len(collected.runtime)} parts): CPython and the libraries built into it.")
    if collected.installer:
        more.append(f"The Windows installer ({len(collected.installer)} parts): what the installer and its uninstaller carry, and the "
                    "elevation helper next to the app.")
    if collected.engine_label:
        more.append(f"The chat engine ({len(collected.engine)} parts, {len(collected.engine_bundles)} packages in its {carried}, "
                    f"{len(collected.engine_runtime)} runtime packages): the T3 Code fork it is built from, the Node.js that runs it and "
                    "every package it ships, from the engine's own notice list and the packages' own files.")
    if collected.referenced:
        more.append(f"License texts the packages refer to ({len(collected.referenced)}).")
    if collected.gaps:
        more.append(f"Notices this bundle could not collect ({len(collected.gaps)}).")
    head += [f"{number}. {text}" for number, text in enumerate(more, start=4)]
    if collected.runtime or collected.installer or collected.engine or collected.referenced:
        head += ["", f"Texts a part does not carry itself were taken from the upstream source of the shipped version; each names its "
                     f"source and the sha256 of the upstream file (`{NOTICE_FOLDER}` in the repository)."]
    out = head + ["", "---", "", own.rstrip("\n"), "", "---", ""]
    shown: dict[str, str] = {}
    out += _section("Python packages in the bundled runtime",
                    f"Installed unmodified{MAC_SIGNED if mac else ''} from the lock into `python/Lib/site-packages`. Each package's `*.dist-info` folder, "
                    "with the license files quoted here, ships too.", collected.python, shown)
    for title, packages in collected.npm:
        out += _section(f"npm packages in the {title}",
                        "Every package that is not a development dependency in the lock file, and the development dependencies "
                        "whose code or text ships (see each note), at the installed version.", packages, shown)
    if collected.runtime_web_listed:
        out += _section("Chat runtime: packages in the screen bundle",
                        f"The screen bundle builds the chat engine's web (the Chat runtime) from its sources. Its build writes this notice "
                        f"list (`{RUNTIME_WEB_SHOWN}`) for the runtime's packages, at the listed versions; the screen bundle's own npm "
                        "packages are listed above.", collected.runtime_web, shown)
    if collected.runtime:
        out += _section("The bundled Python runtime",
                        f"The interpreter under `python/` is {collected.runtime_label}. Each part names the shipped files it covers; "
                        "a library built into a file is listed under that file.", collected.runtime, shown, column="Part")
    if collected.installer:
        out += _section("The Windows installer",
                        f"The installer is made by {collected.installer_label}. These parts are inside the installer and the "
                        "uninstaller it writes, or next to the app.", collected.installer, shown, column="Part")
    if collected.engine_label:
        out += _section("Chat engine",
                        f"The {'app' if mac else 'installer'}'s `{ENGINE_SHOWN}/` folder holds the chat engine, {collected.engine_label}: a fork of T3 Code with "
                        f"its {'server and the web it serves' if web_in_layer else 'server'}, run by its own Node.js. These are the engine's "
                        f"own notices; the next two sections list the packages built into its {carried}, and the runtime packages "
                        "installed next to its server.", collected.engine, shown, column="Part")
        out += _section(f"Chat engine: packages in its {carried}",
                        f"The engine's own notice list (`{ENGINE_SHOWN}/{collected.engine_notice_list}`, written by the engine's build) for "
                        f"its server bundle{' and the web it serves' if web_in_layer else ''}, at the listed versions. Entries for builds "
                        f"the {'app' if mac else 'installer'} does not carry (T3's own desktop, mobile and device tool builds) are left out.",
                        collected.engine_bundles, shown)
        out += _section("Chat engine: runtime packages",
                        f"Installed unmodified{MAC_SIGNED if mac else ''} next to the engine's server in `{ENGINE_SHOWN}/server/node_modules` "
                        f"({'macOS arm64' if mac else 'Windows x64'} only), "
                        "with the notice files each package carries.", collected.engine_runtime, shown)
    if collected.referenced:
        out += _section("License texts the packages refer to",
                        "Full texts that a quoted license builds on or points to, which no shipped package carries itself.",
                        collected.referenced, shown, column="License")
    if collected.gaps:
        out += ["# Notices this bundle could not collect", "",
                "This bundle does not settle the notices below: the packages do not carry these texts, a text was checked against "
                "another version than the one that ships, or what the notice needs is not decided.", ""]
        out += [f"- {gap}" for gap in collected.gaps] + [""]
    return "\n".join(out)


def _stale(notices: NoticeTexts, labels: set[str], layers: set[str], gaps: list[str]) -> None:
    """살핀 부분의 항목 가운데 어느 빈칸도 메우지 않은 것은 낡은 항목이다(지운 꾸러미, 꾸러미가 이제 싣는 글). 목록에서 지우라고 빈칸으로 적는다."""
    for entry in notices.entries:
        if entry.used or entry.part not in layers or (entry.part == "npm" and entry.data["label"] not in labels):
            continue
        where = f" ({entry.data['label']})" if entry.part == "npm" else ""
        library = f" {entry.data['library']}" if entry.data.get("library") else ""
        gaps.append(f"{NOTICE_FOLDER} lists {entry.part} {entry.name}{library} {entry.version}{where}, which fills no gap of this build "
                    "(remove the entry)")


def collect(requirements: Path, site: Path, npm: list[tuple[str, Path]], env: dict[str, str] | None = None, *,
            notices: NoticeTexts | None = None, runtime: Path | None = None, runtime_json: Path | None = None,
            app_builder: Path | None = None, engine: Path | None = None, runtime_web: Path | None = None, decisions: Path | None = None,
            allow_missing_decisions: bool = False, target: str = "win32") -> Collected:
    collected = Collected(target=target)
    collected.python = collect_python(read_requirements(requirements), site, env or marker_environment(), collected.gaps, notices)
    for title, folder in npm:
        collected.npm.append((title, collect_npm(folder, collected.gaps, title, notices)))
    check_referenced_texts(collected, notices)
    layers = {"referenced", "python", "npm"}
    if runtime is not None:
        if runtime_json is None:
            raise BundleError("--runtime needs --runtime-json (the runtime.json the runtime was staged from)")
        collected.runtime_label, collected.runtime = collect_runtime(runtime, runtime_json, notices, collected.gaps, target)
        layers.add("runtime")
    elif notices and notices.of("runtime"):
        collected.gaps.append("the bundled runtime was not inspected (no --runtime), so the notices of its parts were not checked")
    if app_builder is not None:
        collected.installer_label, collected.installer = collect_installer(app_builder, notices, collected.gaps)
        layers.add("installer")
    elif notices and notices.of("installer"):
        collected.gaps.append("the Windows installer was not inspected (no --app-builder), so the notices of its parts were not checked")
    # 런타임 · 설치 파일 층과 달리 엔진은 굽기마다 싣거나 싣지 않는다(엔진이 든 릴리스판은 주인의 결정 전에는 굽지 않는다 - WS14 설계 §15 의 5).
    # `--engine` 이 없으면 엔진을 싣지 않는 굽기로 보고 엔진 부분도 빈칸도 적지 않는다. 엔진을 싣는 굽기가 층을 넘기는 것은 stage-app 이 맡는다
    held: dict[tuple[str, str], _Held] = {}
    if engine is not None:
        (collected.engine_label, collected.engine, collected.engine_bundles, collected.engine_runtime,
         collected.engine_notice_list) = collect_engine(engine, notices, collected.gaps, held)
        layers.add("engine")
    # 화면 묶음은 엔진을 싣든 싣지 않든 엔진 웹(Chat 의 네이티브 런타임)을 굽는다 - 그 꾸러미의 결정도 엔진 꾸러미 항목이 적는다
    if runtime_web is not None:
        collected.runtime_web = collect_runtime_web(runtime_web, collected.gaps, held)
        collected.runtime_web_listed = True
    _held_gaps(held, notices, collected.gaps, decisions, allow_missing_decisions=allow_missing_decisions)
    if notices:
        _stale(notices, {title for title, _ in npm}, layers, collected.gaps)
    return collected


def build(src: Path, requirements: Path, site: Path, npm: list[tuple[str, Path]], out: Path, *, commit: str = "",
          strict: bool = False, env: dict[str, str] | None = None, notice_texts: Path | None = None, runtime: Path | None = None,
          runtime_json: Path | None = None, app_builder: Path | None = None, engine: Path | None = None,
          runtime_web: Path | None = None, target: str = "win32") -> Collected:
    """묶음을 모아 `out` 에 쓴다. --strict 에서 빈칸이 있으면 쓰지 않고 BundleError. 엔진 꾸러미의 주인 결정은 `src` 의 `docs/decisions` 에서 찾는다.
    공개 저장소 체크아웃(`scripts/oss_manifest.json` 과 비공개 코드가 없고 `docs/decisions` 도 없음)의 비엄격(`strict=False`) 굽기에서만
    결정 기록 부재를 빈칸으로 남기고 계속한다(`--strict` 나 `nabla-dev` 트리에서는 늘 BundleError 로 닫힌다)."""
    for name in (BUNDLE, *COPIED):
        if not (src / name).is_file():
            raise BundleError(f"{src / name} is missing")
    terms = src / TERMS_SOURCE
    if strict and not terms.is_file() and not _is_open_source_tree(src):
        raise BundleError(f"{terms} is missing: the official app ships parts that are not published, under those terms (D874)")
    if out.exists() and any(out.iterdir()):
        raise BundleError(f"{out} is not empty")
    notices = load_notice_texts(notice_texts, target) if notice_texts is not None else None
    allow_missing_decisions = not strict and _is_open_source_tree(src)
    collected = collect(requirements, site, npm, env, notices=notices, runtime=runtime, runtime_json=runtime_json,
                        app_builder=app_builder, engine=engine, runtime_web=runtime_web, decisions=src / "docs" / "decisions",
                        allow_missing_decisions=allow_missing_decisions, target=target)
    if strict and collected.gaps:
        raise BundleError("the notices bundle is incomplete:\n  " + "\n  ".join(collected.gaps))
    out.mkdir(parents=True, exist_ok=True)
    text = render(collected, (src / BUNDLE).read_text(encoding="utf-8"), commit, terms=terms.is_file())
    (out / BUNDLE).write_bytes(text.encode("utf-8"))
    for name in COPIED:
        shutil.copyfile(src / name, out / name)
    if terms.is_file():
        shutil.copyfile(terms, out / TERMS)
    return collected


def _npm_arg(value: str) -> tuple[str, Path]:
    title, sep, folder = value.partition("=")
    if not sep or not title.strip() or not folder:
        raise argparse.ArgumentTypeError(f"expected <title>=<folder>, got {value!r}")
    return title.strip(), Path(folder)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the third-party notices bundle of the desktop installer.")
    ap.add_argument("--src", required=True, help="repository-shaped folder holding THIRD_PARTY_LICENSES.md, NOTICE and LICENSE")
    ap.add_argument("--requirements", required=True, help="output of uv export --locked --no-dev --no-emit-project")
    ap.add_argument("--site-packages", help="site-packages the runtime ships (default: this interpreter's)")
    ap.add_argument("--npm", action="append", default=[], type=_npm_arg, metavar="TITLE=FOLDER",
                    help="a folder with package-lock.json and node_modules; repeatable")
    ap.add_argument("--out", required=True, help="folder to write (must be empty or missing)")
    ap.add_argument("--commit", default="", help="commit recorded in the bundle")
    ap.add_argument("--strict", action="store_true", help="fail when a notice cannot be collected")
    ap.add_argument("--notice-texts", help="folder of notice texts the packages do not carry, with its manifest.json")
    ap.add_argument("--runtime", help="the bundled runtime folder (its CPython layer is checked against the notice texts)")
    ap.add_argument("--runtime-json", help="the runtime.json the runtime was staged from")
    ap.add_argument("--app-builder", help="the app-builder-lib package folder electron-builder builds the installer with")
    ap.add_argument("--engine", help="the staged chat engine layer (staging/engine, resources/engine in the installer)")
    ap.add_argument("--runtime-web", help="the notice list the screen bundle's build writes for the Chat runtime it builds in "
                                         "(frontend/dist/third-party-licenses.json)")
    ap.add_argument("--target", choices=("win32", "darwin"), default="win32", help="the app the notices are for (default: the Windows one)")
    args = ap.parse_args(argv)
    mac = args.target == "darwin"
    if mac and not args.site_packages:
        ap.error("--target darwin needs --site-packages: the Python of the macOS app does not run here")
    site = Path(args.site_packages) if args.site_packages else Path(sysconfig.get_paths()["purelib"])
    optional = {name: Path(value) if value else None for name, value in (
        ("notice_texts", args.notice_texts), ("runtime", args.runtime), ("runtime_json", args.runtime_json),
        ("app_builder", args.app_builder), ("engine", args.engine), ("runtime_web", args.runtime_web))}
    try:
        collected = build(Path(args.src), Path(args.requirements), site, args.npm, Path(args.out), commit=args.commit,
                          strict=args.strict, env=mac_marker_environment() if mac else None, target=args.target, **optional)
    except BundleError as exc:
        print(f"notices bundle failed: {exc}", file=sys.stderr)
        return 1
    for gap in collected.gaps:
        print(f"  not collected: {gap}")
    counts = [f"{len(pkgs)} npm ({title})" for title, pkgs in collected.npm]
    counts += [f"{len(parts)} {what}" for what, parts in (("runtime parts", collected.runtime), ("installer parts", collected.installer),
                                                         ("engine parts", collected.engine),
                                                         ("engine bundle packages", collected.engine_bundles),
                                                         ("Chat runtime packages in the screen bundle", collected.runtime_web),
                                                         ("engine runtime packages", collected.engine_runtime),
                                                         ("referenced texts", collected.referenced)) if parts]
    print(f"notices bundle written to {args.out}: {len(collected.python)} Python{''.join(', ' + c for c in counts)}, "
          f"{len(collected.gaps)} not collected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
