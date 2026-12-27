"""릴리스 워크플로의 판정과 배포(S18, D149 · D150 · D734) — `.github/workflows/release.yml` 이 부른다.

    python scripts/release.py guard                   # 모드를 정하고 검사한다 → $GITHUB_OUTPUT
    python scripts/release.py draft --dir <폴더>      # draft 잡: 후보 아티팩트를 그 판의 draft 로 (다시) 올린다
    python scripts/release.py mac --dir <폴더>        # 사람이 배포 앞에: 서명하고 공증한 맥의 두 파일을 그 판의 draft 에 붙인다(D832)
    python scripts/release.py publish                 # 배포 잡: draft 를 확인해 Latest 로 낸다(공개 뒤 실패의 재개도 여기)
    python scripts/release.py font-source --engine <층> --out <폴더>   # 후보 잡(받은 엔진 층, R4): 층이 싣는 GPL 글꼴의 원본 소스(D666)
    python scripts/release.py runtime-source --out <폴더>              # guard 잡(D685 M2): 핀 커밋과 같은 모노레포 runtime/ 만 아카이브로 내보낸다
    python scripts/release.py check-engine-pin [--ref HEAD] [--warn-only] [--json]  # 승격 전 엔진 핀 · runtime/ · 고지 목록 정합성 검사

승격(D149)이 모드를 정한다 — `stage/platform` 은 후보(굽기 · 위생 · 러너 스모크), `deploy/platform` 은 배포, 그 밖의 ref 로 손으로 띄우면
dry run. 배포는 저장소 변수 `NABLA_RELEASE_PUBLISH` 가 `true` 일 때만 돈다(첫 publish 보류, 마스터 플랜 §4-15b).

판정 `decide` 는 순수 함수다 — 시험은 사실(`Facts`)만 넣어 부른다. 릴리스 레포 이름은 `desktop/flavors.json` 의 release.publish 에서 읽는다 — 여기
다시 적지 않는다. 인증 경계는 셋으로 나눈다(D734):
- 비공개 소스 레포 조회(`source_api`)와 주석 태그 push(`tag_source`): 워크플로의 내장 `GITHUB_TOKEN`.
- 공개 릴리스 읽기(`public_api`) · 업데이터 피드(`assert_feed`) · 글꼴 원본(`fetch_font_source`): 인증 없는 익명 HTTPS. 익명 한도가 찼을 때만
  `public_api` 가 같은 읽기를 실행기의 `gh` 로그인으로 다시 묻는다.
- 릴리스 레포 쓰기 · draft 읽기(`release_api` · `upload_asset` · `download_asset`): 자체 실행기에 로그인된 `gh` CLI. 토큰 원문을 읽거나 출력 · 전달하지
  않으며, 쓰기 · draft 조작 전에 `require_gh_auth` 로 로그인 상태를 먼저 확인한다.

**쓰는 자리에서 다시 잰다.** GitHub 의 "Re-run failed jobs" 는 guard 를 다시 돌리지 않고 앞 실행의 출력을 그대로 쓴다. 그래서 draft · publish 는
스위치와 "이 판이 아직 안 나갔고 Latest 보다 높다" 를 스스로 다시 확인한다. 공개는 확인한 그 릴리스의 id 로만 한다 — 태그로 다시 찾으면 그 사이
다른 커밋의 draft 로 바뀌었을 수 있다(draft 잡과 publish 잡은 같은 동시성 그룹에서 줄을 서지만, 한 겹 더).
"""
from __future__ import annotations

import argparse
import base64
import fnmatch
import gzip
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, Callable, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.internal_skills import (  # noqa: E402
    ascii_lower as _ascii_lower,
    hygiene_hits as _byte_hygiene_hits,
    hygiene_rules,
)

STAGE, DEPLOY = "stage/platform", "deploy/platform"
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
MARK = "<!-- nabla-source: {sha} -->"
MARK_RE = re.compile(r"<!-- nabla-source: ([0-9a-f]{40}) -->")
NOTICES = Path("win-unpacked", "resources", "app", "licenses", "THIRD_PARTY_LICENSES.md")
API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
UPLOADS = "https://uploads.github.com"

# D666 - 채팅 엔진의 PDF 보기(pdf.js `standard_fonts`)가 싣는 Liberation Sans 1.07.4 넷은 GPLv2 와 Red Hat 의 글꼴 예외다. 그 글꼴을 싣는
# 릴리스에는 원본 소스(Debian 이 보관한 상류 tarball)를 자산으로 붙인다. 엔진 웹은 화면 묶음이 굽는다(D685 M3) - 이 커밋의 런타임 고지 설정이 그 글꼴을
# 웹 묶음에 적거나 엔진 잡이 구운 층(핀이 그 전의 커밋이면 엔진 웹을 싣는다)에서 그 네 파일의 바이트를 찾으면 받아 잰다(font-source),
# draft 는 고지 묶음이 그 글꼴을 들 때 그 파일을 요구하고 붙이며, publish 는 그 커밋의 빗장 · 고지 목록이 그 글꼴을 들 때(`font_source_required`)
# 표지와 그 파일을 요구해 다시 잰다 - 본문의 표지만으로 정하지 않는다(R5 P2). 이 판(1.07.4)과 이
# 바이트만 D666 의 예외다 - 다른 판의 글꼴이나 다른 tarball 은 이 상수와 맞지 않아 릴리스가 멈춘다.
FONT_SOURCE = "fonts-liberation_1.07.4.orig.tar.gz"
FONT_SOURCE_SIZE = 2_937_949
FONT_SOURCE_SHA1 = "4201f3b77fd61608088f96aab9f2dd28388c8e55"
FONT_SOURCE_URLS = ("https://deb.debian.org/debian/pool/main/f/fonts-liberation/fonts-liberation_1.07.4.orig.tar.gz",
                    f"https://snapshot.debian.org/file/{FONT_SOURCE_SHA1}")
#: pdfjs-dist 6.4.299 `standard_fonts` 의 LiberationSans-Regular · -Bold · -Italic · -BoldItalic.ttf(포크 public-tree.json 의 kept 항목과 같은 sha256)
LIBERATION_FONTS = frozenset({
    "f8ace1f892b2bd9dc1792ba7f097fa7588f84fed48321480e04de5390828221f",
    "361c61b82d575c5c35fd9157fda8b0194bcfcd0d88ea8521a4fb5dd53d33dddc",
    "832b4406dbef23628800d3aaad21048534ac84d7e3ad955be83b8172ed8ef512",
    "a224075ac17495ad0a3af3bc0a419ac0704a8b3fd1095456201fb9b095fc281d",
})
#: 고지 묶음이 그 글꼴을 싣는 절의 머리 줄(엔진 웹 고지 목록의 항목 이름 · 판, desktop/notice-texts 의 D666 항목)
FONT_NOTICE = re.compile(r"^## Liberation Sans \(pdf\.js standard fonts\) 1\.07\.4$", re.M)
FONT_MARK = f"<!-- nabla-font-source: {FONT_SOURCE} -->"
FONT_NOTE = (f"The chat engine's PDF viewer ships Liberation Sans 1.07.4, licensed under the GNU GPL v2 with the Liberation font "
             f"exception. Its corresponding source is attached to this release as `{FONT_SOURCE}`.")
#: 후보 잡이 내는 아티팩트 폴더 이름(draft 의 --dir 아래에 받는다)과 그 안의 진술 파일
ENGINE_SOURCES = "engine-sources"
SOURCES_STATEMENT = "engine-sources.json"
#: GitHub Releases API body hard limit (characters). Notes longer than this are cleanly line-truncated while preserving markers.
RELEASE_BODY_LIMIT = 125_000
#: guard 잡이 engine 잡으로 넘기는 모노레포 runtime/ 아카이브와 진술 파일(D685 M2)
RUNTIME_ARCHIVE = "runtime.tar"
RUNTIME_SOURCE_STATEMENT = "runtime-source.json"
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
ENGINE_VERSION_RE = re.compile(r"^(\d+\.\d+\.\d+)-nabla\.([0-9a-f]{40})$")
ENGINE_REPOSITORY_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
ENGINE_REPOSITORY_PENDING = "pending the owner's choice"


class ReleaseError(RuntimeError):
    pass


def parse_version(v: Optional[str]) -> tuple[int, int, int]:
    m = SEMVER.match(v or "")
    if not m:
        raise ReleaseError(f"not a release version: {v!r}")
    return tuple(int(x) for x in m.groups())


# ── 레포 안의 사실 ──────────────────────────────────────────────────────
def version_sites(root: Path = ROOT) -> dict[str, Optional[str]]:
    """판을 말하는 자리 — `bump_version.py` 가 올리는 자리와 같다(README · CHANGELOG 는 따로 본다)."""
    sites: dict[str, Optional[str]] = {
        "pyproject.toml": tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"].get("version")}
    for folder in ("frontend", "desktop"):
        pkg = json.loads((root / folder / "package.json").read_text(encoding="utf-8"))
        lock = json.loads((root / folder / "package-lock.json").read_text(encoding="utf-8"))
        sites[f"{folder}/package.json"] = pkg.get("version")
        sites[f"{folder}/package-lock.json"] = lock.get("version")
        sites[f'{folder}/package-lock.json packages[""]'] = ((lock.get("packages") or {}).get("") or {}).get("version")
    uv = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    sites["uv.lock"] = next((p.get("version") for p in uv.get("package", []) if p.get("name") == "nabla"), None)
    return sites


def changelog_section(version: str, root: Path = ROOT) -> Optional[str]:
    """CHANGELOG 의 `## [X.Y.Z]` 절 본문(머리 줄 다음부터 다음 `## ` 앞까지, 끝의 링크 정의는 뺀다). 없으면 None."""
    text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    m = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    if not m:
        return None
    body = re.sub(r"^\[\d+\.\d+\.\d+\]: \S+\n?", "", m.group(1), flags=re.M)
    return body.strip()


def release_repo(root: Path = ROOT) -> str:
    pub = json.loads((root / "desktop" / "flavors.json").read_text(encoding="utf-8"))["release"]["publish"]
    if pub.get("provider") != "github" or not pub.get("owner") or not pub.get("repo") or "PROVISIONAL" in json.dumps(pub):
        raise ReleaseError(f"desktop/flavors.json release.publish is not a GitHub release repository: {pub}")
    return f"{pub['owner']}/{pub['repo']}"


def asset_names(root: Path = ROOT) -> tuple[str, str, str]:
    """(설치 파일, blockmap, latest.yml) — 자산 이름은 판이 없는 고정 이름이다(랜딩의 Download 가 이 이름을 쓴다)."""
    artifact = json.loads((root / "desktop" / "flavors.json").read_text(encoding="utf-8"))["release"]["artifactName"]
    exe = artifact.replace("${ext}", "exe")
    return exe, f"{exe}.blockmap", "latest.yml"


#: electron-updater 가 맥에서 찾는 이름. `build.mjs` 가 JSON 으로 적는다
MAC_FEED = "latest-mac.yml"


def mac_asset_names(root: Path = ROOT) -> list[str]:
    """맥 앱의 두 파일(D832). 함께 나가거나 하나도 나가지 않는다 - 이름은 `desktop/scripts/mac/builder-config.cjs` 의 `artifactFor` 와 같다."""
    name = json.loads((root / "desktop" / "flavors.json").read_text(encoding="utf-8"))["release"]["name"]
    return [f"{name}-mac-arm64.zip", MAC_FEED]


def carries_mac(rel: dict, root: Path = ROOT) -> bool:
    names, assets = mac_asset_names(root), rel.get("assets")
    return isinstance(assets, list) and any(isinstance(asset, dict) and asset.get("name") in names for asset in assets)


def hygiene_hits(text: str, root: Path = ROOT) -> list[str]:
    """공개 본문(릴리스 노트)에 실리면 안 되는 개인 식별자 — 설치 파일 검사와 같은 목록(`desktop/release-hygiene.json`), 같은 규칙
    (UTF-8 바이트, ASCII 대소문자만 무시)."""
    return _byte_hygiene_hits(text.encode("utf-8"), hygiene_rules(root)["forbidden_strings"])


def latest_yml(text: str) -> dict[str, Any]:
    """electron-builder 의 latest.yml 에서 version 과 첫 파일(url · sha512 · size)만 읽는다 — 모양이 고정이라 YAML 해석기 없이."""
    def top(key: str) -> Optional[str]:
        m = re.search(rf"^{key}:\s*(.+?)\s*$", text, re.M)
        return m.group(1).strip("'\"") if m else None
    first = re.search(r"^files:\s*\n\s*-\s*url:\s*(\S+)\s*\n\s*sha512:\s*(\S+)\s*\n\s*size:\s*(\d+)", text, re.M)
    return {"version": top("version"), "path": top("path"), "sha512": top("sha512"),
            "url": first.group(1).strip("'\"") if first else None,
            "file_sha512": first.group(2).strip("'\"") if first else None,
            "size": int(first.group(3)) if first else None}


def check_assets(exe: Path, yml: Path, version: str) -> None:
    """올리기 전 · 공개하기 전에 — latest.yml 이 이 판이고 이 설치 파일을 가리키며 해시 · 크기가 맞는가.

    내려받은 메타데이터의 원시 필드는 에러에 싣지 않고 고정 진단과 기대 상수만 남긴다(D734).
    """
    try:
        text = yml.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ReleaseError("latest.yml is not valid UTF-8") from None
    info = latest_yml(text)
    with exe.open("rb") as installer:
        digest = base64.b64encode(hashlib.file_digest(installer, "sha512").digest()).decode()
    expected_size = exe.stat().st_size
    problems = []
    if info["version"] != version:
        problems.append(f"latest.yml version mismatch (expected {version})")
    if info["url"] != exe.name or info["path"] != exe.name:
        problems.append(f"latest.yml target mismatch (expected {exe.name})")
    if info["file_sha512"] != digest or info["sha512"] != digest:
        problems.append("latest.yml's sha512 does not match the installer")
    if info["size"] != expected_size:
        problems.append(f"latest.yml size mismatch (expected {expected_size} B)")
    if problems:
        raise ReleaseError("; ".join(problems))


def check_blockmap(exe: Path, blockmap: Path) -> None:
    """electron-builder 의 외부 v2 지도는 설치본 하나를 8~32 KiB 블록(마지막은 더 작아도 됨)으로 나눈다."""
    size = exe.stat().st_size
    limit = 1024 + 64 * (size // 8192 + 1)
    try:
        with gzip.open(blockmap, "rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ReleaseError("blockmap exceeds the expected size")
        doc = json.loads(data.decode("utf-8"))
    except (OSError, EOFError, zlib.error, ValueError, RecursionError):
        raise ReleaseError("invalid gzip or JSON in blockmap") from None
    files = doc.get("files") if isinstance(doc, dict) else None
    if not isinstance(files, list) or len(files) != 1 or doc.get("version") != "2" or not isinstance(files[0], dict):
        raise ReleaseError("invalid blockmap structure")
    entry = files[0]
    sizes, sums = entry.get("sizes"), entry.get("checksums")
    if (entry.get("name") != "file" or not _is_real_int(entry.get("offset")) or entry["offset"] != 0
            or not isinstance(sizes, list) or not sizes or not isinstance(sums, list) or len(sums) != len(sizes)):
        raise ReleaseError("invalid blockmap file or checksum list")
    if (any(not _is_real_int(n) or not 0 < n <= 32768 for n in sizes)
            or any(n < 8192 for n in sizes[:-1]) or sum(sizes) != size):
        raise ReleaseError("blockmap block sizes do not match the installer")
    with exe.open("rb") as installer:
        for length, expected in zip(sizes, sums):
            chunk = installer.read(length)
            digest = hashlib.blake2b(chunk, digest_size=18).digest()
            if len(chunk) != length or base64.b64encode(digest).decode() != expected:
                raise ReleaseError("blockmap checksum does not match the installer")


def check_mac(archive: Path, feed: Path, version: str, sha: str, root: Path = ROOT) -> None:
    """맥의 두 파일(D832)이 이 커밋의 앱이고, 우리 팀의 이름으로 서명되고 공증됐고, 새 판을 알리는 파일과 맞는가. 붙일 때와 공개하기 전에 같은 것을 잰다.
    팀은 비밀이 아니라 `desktop/mac.json` 에 있다. 그 칸이 비어 있는 동안은 맥 파일이 나가지 않는다."""
    team = json.loads((root / "desktop" / "mac.json").read_text(encoding="utf-8")).get("team")
    if not isinstance(team, str) or not re.fullmatch(r"[0-9A-Z]{10}", team):
        raise ReleaseError("desktop/mac.json names no Apple team - the Mac app goes out signed and notarized, or not at all")
    try:
        told = json.loads(feed.read_text(encoding="utf-8"))
        with zipfile.ZipFile(archive) as packed:
            marks = [entry for entry in packed.infolist() if re.fullmatch(r"[^/]+\.app/Contents/Resources/app/\.nabla-app\.json", entry.filename)]
            # 커밋 곁에 바이트코드 파일마다의 해시도 있다(0.6.0 에서 15 KB) - 파일이 늘면 같이 는다
            built = json.loads(packed.read(marks[0])) if len(marks) == 1 and marks[0].file_size <= 16 * 2**20 else None
    except (OSError, ValueError, RecursionError, NotImplementedError, RuntimeError, zlib.error, zipfile.BadZipFile):
        raise ReleaseError(f"{archive.name} or {feed.name} is not readable") from None
    with archive.open("rb") as stream:
        digest = base64.b64encode(hashlib.file_digest(stream, "sha512").digest()).decode()
    file = {"url": archive.name, "sha512": digest, "size": archive.stat().st_size}
    if not isinstance(told, dict) or told.get("version") != version:
        raise ReleaseError(f"{feed.name} version mismatch (expected {version})")
    if told.get("files") != [file] or told.get("path") != archive.name or told.get("sha512") != digest:
        raise ReleaseError(f"{feed.name} does not describe this {archive.name}")
    if not isinstance(built, dict) or built.get("commit") != sha:
        raise ReleaseError(f"{archive.name} was not built from {sha} - build and sign the Mac app of this commit")
    seal = root / "desktop" / "scripts" / "mac" / "seal.py"
    done = subprocess.run([sys.executable, "-X", "utf8", "-B", str(seal), "check", str(archive), "--team", team], capture_output=True, timeout=900)
    if done.returncode != 0:
        raise ReleaseError(f"{archive.name} is not signed by {team} and notarized throughout - `seal.py check` says where")


def source_marks(body: Optional[str]) -> list[str]:
    return MARK_RE.findall(body or "")


# ── 엔진이 싣는 GPL 글꼴의 원본 소스(D666) ────────────────────────────────
def layer_ships_liberation(layer: Path) -> bool:
    """구운 엔진 층이 pdf.js 의 Liberation Sans 1.07.4 를 싣는가 - 매니페스트(`.nabla-engine.json`)가 적은 파일 해시로 잰다(Vite 가 이름에
    해시를 붙이므로 이름으로 찾지 않는다). 매니페스트가 없거나 꼴이 틀리면 멈춘다."""
    try:
        files = json.loads((layer / ".nabla-engine.json").read_text(encoding="utf-8")).get("files")
    except (OSError, ValueError):
        raise ReleaseError(f"cannot read the engine manifest in {layer.name}") from None
    if not isinstance(files, dict):
        raise ReleaseError(f"{layer.name}/.nabla-engine.json lists no files")
    return any(digest in LIBERATION_FONTS for digest in files.values())


#: 엔진 웹의 고지 설정 - 그 빌드(엔진의 웹 빌드와 화면 묶음의 빌드 모두)가 웹 묶음의 사용자 항목으로 그 글꼴을 고지 목록에 싣는다
RUNTIME_NOTICE_CONFIG = Path("runtime") / "third-party-licenses.config.json"


def tree_ships_liberation(root: Path) -> bool:
    """그 트리의 화면 묶음이 pdf.js 의 Liberation Sans 1.07.4 를 싣는가 - 화면 묶음이 굽는 엔진 웹의 고지 설정(`runtime/third-party-licenses.config.json`)이
    그 글꼴(D666 의 이름 · 판)을 웹 묶음의 사용자 항목으로 적는가로 잰다. 빌드 도구가 돌기 전(R4)의 후보 잡이 커밋에 든 파일만 읽어 정한다 - 묶음이
    실제로 그 항목을 싣는지는 `--strict` 고지 묶음과 draft 의 `engine_sources` 가 맞댄다. 설정이 없으면(엔진 웹이 없는 트리) 아니다."""
    config = _json_or_none(root / RUNTIME_NOTICE_CONFIG)
    notices = config.get("customNotices") if isinstance(config, dict) else None
    if not isinstance(notices, list):
        return False
    for notice in notices:
        if not isinstance(notice, dict) or (notice.get("name"), notice.get("version")) != LIBERATION_ENTRY:
            continue
        bundles = notice.get("includeInBundles", notice.get("bundles"))
        if bundles is None or (isinstance(bundles, list) and "web" in bundles):
            return True
    return False


def font_source_problems(path: Path) -> list[str]:
    """그 파일이 D666 이 적은 원본 소스가 아닌 까닭(크기 · SHA-1). 맞으면 빈 목록."""
    raw = path.read_bytes()
    problems = []
    if len(raw) != FONT_SOURCE_SIZE:
        problems.append(f"size {len(raw)} B, expected {FONT_SOURCE_SIZE} B")
    if hashlib.sha1(raw).hexdigest() != FONT_SOURCE_SHA1:
        problems.append(f"SHA-1 {hashlib.sha1(raw).hexdigest()}, expected {FONT_SOURCE_SHA1}")
    return problems


def _safe_url_label(url: str) -> str:
    """오류 메시지에 쿼리 · 자격정보 · 깨진 URL 원문이 실리지 않게 scheme/host/path 만 남긴다."""
    if not isinstance(url, str) or any(ch in url for ch in ("\r", "\n")):
        return "<invalid-url>"
    try:
        parsed = urllib.parse.urlsplit(url)
        _ = parsed.port
    except ValueError:
        return "<invalid-url>"
    host = parsed.hostname or ""
    if parsed.scheme and host:
        return f"{parsed.scheme}://{host}{parsed.path}"
    if parsed.scheme:
        return f"{parsed.scheme}:{parsed.path}"
    return "<invalid-url>"


def _safe_unlink(path: Path, *, ignore_errors: bool = False) -> None:
    """임시/부분 파일 삭제 — 실패해도 이전 예외 체인을 노출하지 않고 고정 오류로 전환(또는 무시)한다."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        if ignore_errors:
            return
        raise ReleaseError(f"failed to clean up temporary file {path.name}") from None


def fetch_font_source(out: Path, urls: tuple[str, ...] = FONT_SOURCE_URLS) -> Path:
    """원본 소스를 주소마다 차례로 받아 크기 · SHA-1 이 맞는 것만 그 이름으로 둔다. 토큰은 싣지 않는다(공개 주소). 모두 실패하면 멈춘다."""
    out.mkdir(parents=True, exist_ok=True)
    target = out / FONT_SOURCE
    if target.exists():
        problems = font_source_problems(target)
        if problems:
            raise ReleaseError(f"{target} exists and is not the font source: {'; '.join(problems)}")
        return target
    failures = []
    partial = out / f"{FONT_SOURCE}.partial"
    for url in urls:
        label = _safe_url_label(url)
        err_note: Optional[str] = None
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "nabla-release"}), timeout=120) as res, \
                    partial.open("wb") as fh:
                while chunk := res.read(1 << 20):
                    fh.write(chunk)
        except urllib.error.HTTPError as err:
            try:
                code = err.code if _is_real_int(err.code) else 0
                err_note = f"{label}: HTTP {code}"
            finally:
                try:
                    err.close()
                except Exception:
                    pass
        except (urllib.error.URLError, http.client.HTTPException, ValueError, OSError):
            err_note = f"{label}: network error"
        if err_note is not None:
            failures.append(err_note)
            _safe_unlink(partial)
            continue
        problems = font_source_problems(partial)
        if problems:
            failures.append(f"{label}: {'; '.join(problems)}")
            _safe_unlink(partial)
            continue
        partial.replace(target)
        return target
    raise ReleaseError(f"could not fetch {FONT_SOURCE}: " + " | ".join(failures)) from None


#: 고지 목록(desktop/notice-texts/manifest.json)에서 그 글꼴의 엔진 항목 - D666 이 정한 이름 · 판
LIBERATION_ENTRY = ("Liberation Sans (pdf.js standard fonts)", "1.07.4")


def _refuse_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _json_or_none(path: Path) -> Any:
    """JSON 파일 → 값, 읽지 못하면 None. `NaN` · `Infinity` · `-Infinity` 는 JSON 이 아니다 - 파이썬의 해석기는 받지만 진짜 빗장의 `JSON.parse` 는
    파일을 거절하므로 여기서도 거절한다(R6-C 4, 두 빗장이 같은 파일에 다른 답을 내지 않게)."""
    try:
        return json.loads(path.read_text(encoding="utf-8"), parse_constant=_refuse_constant)
    except (OSError, ValueError):
        return None


def engine_ships(root: Path) -> bool:
    """그 트리의 릴리스판이 채팅 엔진을 싣는가 - `desktop/scripts/builder-config.cjs` 의 `engineGateFor('release')` 를 그대로 옮겼다(engine 잡이 부르는
    빗장). 커밋에 든 두 파일만 읽는다: `engine.json` 이 공개 엔진 저장소를 정했고(`repository` 가 글이고 `repository_status` 가 없다) 고지 목록의 엔진
    항목마다 갈래가 `fork` · `node` · `package` 가운데 하나이고 `open` 이 없고 포크 소스 · Node 런타임이 아닌 엔진 항목마다 결정 번호가 있어야 열린다. 읽지 못하면 닫힌다. publish 의 토큰을 든 단계에서
    node 를 돌리지 않으려고 옮겼고, 두 판정이 갈리면 `tests/governance/test_engine_gate_parity.py` 가 진짜 빗장과 맞대어 깨진다."""
    pin = _json_or_none(root / "desktop" / "engine.json")
    notices = _json_or_none(root / "desktop" / "notice-texts" / "manifest.json")
    if not isinstance(pin, dict) or not isinstance(pin.get("repository"), str) or "repository_status" in pin:
        return False
    entries = notices.get("entries") if isinstance(notices, dict) else None
    if not isinstance(entries, list):
        return False
    # 진짜 빗장처럼 갈래가 닫힌 목록(builder-config 의 `ENGINE_COMPONENTS`) 밖이면 결정을 보기 전에 닫는다(R6-C 3). 엔진 꾸러미 항목은 `open` 이 없어도
    # 결정 번호(D 와 ASCII 숫자 - builder-config 의 `DECISION_NUMBER`)를 적어야 연다(R4). 결정 없이 여는 것은 포크 소스 · Node 런타임 항목뿐이다
    return not any(isinstance(entry, dict) and entry.get("part") == "engine"
                   and (not _engine_component(entry.get("component")) or "open" in entry
                        or (entry.get("component") not in UNDECIDED_COMPONENTS and not _decision_number(entry.get("decision"))))
                   for entry in entries)


#: 결정 번호 없이 엔진 빗장을 여는 고지 항목의 갈래(builder-config 의 `UNDECIDED_COMPONENTS`) - 포크 소스와 Node 런타임
UNDECIDED_COMPONENTS = ("fork", "node")
#: 엔진 항목의 닫힌 갈래 목록 - 고지 묶음의 `ENGINE_COMPONENTS`(scripts/build_third_party_bundle.py)와 builder-config 의 `ENGINE_COMPONENTS` 와 같다
ENGINE_COMPONENTS = ("fork", "node", "package")


def _engine_component(value: Any) -> bool:
    # 글자 그대로만 받는다 - JS 의 Set.has 처럼 글이 아닌 값(목록 · None · 숫자)은 어느 갈래도 아니다
    return isinstance(value, str) and value in ENGINE_COMPONENTS


def _decision_number(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"D[0-9]+", value) is not None


@dataclass(frozen=True)
class EnginePinReport:
    """`HEAD:runtime` · `desktop/engine.json` · `desktop/notice-texts/manifest.json` 정합성 판정 결과."""

    ships: bool
    ref: str
    pin_commit: Optional[str] = None
    pin_version: Optional[str] = None
    head_runtime_tree: Optional[str] = None
    pin_runtime_tree: Optional[str] = None
    manifest_fork_commit: Optional[str] = None
    errors: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "ships": self.ships,
            "ref": self.ref,
            "pin_commit": self.pin_commit,
            "pin_version": self.pin_version,
            "head_runtime_tree": self.head_runtime_tree,
            "pin_runtime_tree": self.pin_runtime_tree,
            "manifest_fork_commit": self.manifest_fork_commit,
            "errors": list(self.errors),
        }


def check_engine_pin(root: Path = ROOT, *, ref: str = "HEAD") -> EnginePinReport:
    """소스 트리(`<ref>:runtime`), 엔진 핀(`desktop/engine.json`), 고지 목록(`desktop/notice-texts/manifest.json`)의 일치를 잰다.

    엔진 빗장이 의도적으로 닫혀 있으면(`repository_status` 가 보류 표지이거나 엔진 항목에 `open` 이 남음) `ships=False, errors=()` 로 통과한다.
    반대로 핀 · 고지 목록 자체가 없거나 깨진 JSON · 잘못된 스키마이면 닫힌 빗장으로 넘기지 않고 오류를 돌려준다.
    """
    errors: list[str] = []
    pin_path = root / "desktop" / "engine.json"
    notice_dir = root / "desktop" / "notice-texts"
    manifest_path = notice_dir / "manifest.json"

    pin: Optional[dict[str, Any]] = None
    if not pin_path.is_file():
        errors.append("desktop/engine.json is missing")
    else:
        raw_pin = _json_or_none(pin_path)
        if not isinstance(raw_pin, dict):
            errors.append("desktop/engine.json is malformed JSON (expected a JSON object)")
        else:
            pin = raw_pin

    notices: Optional[dict[str, Any]] = None
    if not manifest_path.is_file():
        errors.append("desktop/notice-texts/manifest.json is missing")
    else:
        raw_notices = _json_or_none(manifest_path)
        if not isinstance(raw_notices, dict) or not isinstance(raw_notices.get("entries"), list):
            errors.append("desktop/notice-texts/manifest.json is malformed JSON (expected an object with an entries list)")
        else:
            notices = raw_notices

    pin_commit = pin.get("commit") if isinstance(pin, dict) and isinstance(pin.get("commit"), str) else None
    pin_version = pin.get("version") if isinstance(pin, dict) and isinstance(pin.get("version"), str) else None

    if pin is not None:
        repo = pin.get("repository")
        if not isinstance(repo, str) or not ENGINE_REPOSITORY_RE.fullmatch(repo) or repo.split("/", 1)[1].startswith("."):
            errors.append(f"desktop/engine.json repository must look like <owner>/<repo>, got {repo!r}")
        if "repository_status" in pin and pin["repository_status"] != ENGINE_REPOSITORY_PENDING:
            errors.append(
                f"desktop/engine.json repository_status must be absent or {ENGINE_REPOSITORY_PENDING!r}, "
                f"got {pin['repository_status']!r}"
            )

    engine_entries: list[dict[str, Any]] = []
    if notices is not None:
        for idx, entry in enumerate(notices["entries"]):
            if not isinstance(entry, dict):
                errors.append(f"desktop/notice-texts/manifest.json entries[{idx}] must be an object")
                continue
            if entry.get("part") != "engine":
                continue
            engine_entries.append(entry)
            comp = entry.get("component")
            if not _engine_component(comp):
                errors.append(
                    f"desktop/notice-texts/manifest.json engine entry {entry.get('name')!r} has invalid component {comp!r}"
                )
            elif comp not in UNDECIDED_COMPONENTS and "open" not in entry and not _decision_number(entry.get("decision")):
                errors.append(
                    f"desktop/notice-texts/manifest.json engine package entry {entry.get('name')!r} "
                    "needs either 'open' or a valid decision number"
                )

    if errors:
        return EnginePinReport(ships=False, ref=ref, pin_commit=pin_commit, pin_version=pin_version, errors=tuple(errors))

    if not engine_ships(root):
        return EnginePinReport(ships=False, ref=ref, pin_commit=pin_commit, pin_version=pin_version, errors=())

    assert pin is not None and notices is not None
    commit = pin.get("commit")
    valid_commit = isinstance(commit, str) and HEX40_RE.fullmatch(commit) is not None
    if not valid_commit:
        errors.append(f"desktop/engine.json commit must be 40 lowercase hex characters, got {commit!r}")

    version = pin.get("version")
    ver_match = ENGINE_VERSION_RE.fullmatch(version) if isinstance(version, str) else None
    pin_server_version = ver_match.group(1) if ver_match else None
    if valid_commit:
        if not ver_match or ver_match.group(2) != commit:
            errors.append(f"desktop/engine.json version must be <x.y.z>-nabla.{commit}, got {version!r}")
    elif not ver_match:
        errors.append(f"desktop/engine.json version must look like <x.y.z>-nabla.<40-hex>, got {version!r}")

    recipe = pin.get("recipe")
    if not (isinstance(recipe, int) and not isinstance(recipe, bool) and recipe >= 1):
        errors.append(f"desktop/engine.json recipe must be a whole number >= 1, got {recipe!r}")

    manifest_fork_commit: Optional[str] = None
    fork_entries = [entry for entry in engine_entries if entry.get("component") == "fork"]
    fork_entry: Optional[dict[str, Any]] = None
    if len(fork_entries) != 1:
        errors.append(f"desktop/notice-texts/manifest.json must contain exactly one engine fork entry, found {len(fork_entries)}")
    else:
        fork_entry = fork_entries[0]
        fork_commit = fork_entry.get("commit")
        if not isinstance(fork_commit, str) or not HEX40_RE.fullmatch(fork_commit):
            errors.append(f"desktop/notice-texts/manifest.json engine fork entry has invalid commit: {fork_commit!r}")
        else:
            manifest_fork_commit = fork_commit
            if valid_commit and fork_commit != commit:
                errors.append(
                    f"desktop/notice-texts/manifest.json engine fork commit ({fork_commit[:12]}) differs from "
                    f"desktop/engine.json commit ({commit[:12]}) - update both together"
                )
        texts = fork_entry.get("texts")
        if not isinstance(texts, list) or not texts:
            errors.append("desktop/notice-texts/manifest.json engine fork entry lists no notice texts")
        else:
            for spec in texts:
                if not isinstance(spec, dict):
                    errors.append("desktop/notice-texts/manifest.json engine fork text entry must be an object")
                    continue
                fname = spec.get("file")
                want_sha = spec.get("sha256")
                if not isinstance(fname, str) or Path(fname).name != fname or fname in ("", ".", "..", "manifest.json"):
                    errors.append(f"desktop/notice-texts/manifest.json engine fork entry names invalid text file {fname!r}")
                    continue
                text_path = notice_dir / fname
                if not text_path.is_file():
                    errors.append(f"desktop/notice-texts/{fname} is missing")
                    continue
                if not isinstance(want_sha, str) or not HEX64_RE.fullmatch(want_sha):
                    errors.append(f"desktop/notice-texts/manifest.json engine fork text {fname} has invalid sha256")
                    continue
                got_sha = hashlib.sha256(text_path.read_bytes()).hexdigest()
                if got_sha != want_sha:
                    errors.append(
                        f"desktop/notice-texts/{fname} sha256 ({got_sha[:12]}) differs from manifest ({want_sha[:12]})"
                    )
                if "upstream_sha256" in spec and (
                    not isinstance(spec["upstream_sha256"], str) or not HEX64_RE.fullmatch(spec["upstream_sha256"])
                ):
                    errors.append(f"desktop/notice-texts/manifest.json engine fork text {fname} has invalid upstream_sha256")

    runtime_json_path = root / "desktop" / "runtime.json"
    if runtime_json_path.is_file():
        runtime_cfg = _json_or_none(runtime_json_path)
        if not isinstance(runtime_cfg, dict):
            errors.append("desktop/runtime.json is malformed JSON")
        else:
            node_cfg = runtime_cfg.get("node")
            node_ver = node_cfg.get("version") if isinstance(node_cfg, dict) else None
            if isinstance(node_ver, str) and node_ver:
                node_entries = [entry for entry in engine_entries if entry.get("component") == "node"]
                if not any(entry.get("version") == node_ver for entry in node_entries):
                    errors.append(
                        f"desktop/notice-texts/manifest.json has no engine node entry for Node.js {node_ver} (desktop/runtime.json)"
                    )

    def _git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")

    def _git_bytes(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=root, capture_output=True)

    head_runtime_tree: Optional[str] = None
    pin_runtime_tree: Optional[str] = None
    if _git("rev-parse", "--verify", f"{ref}^{{commit}}").returncode != 0:
        errors.append(f"git ref {ref!r} does not resolve to a commit")
    else:
        head_tree_res = _git("rev-parse", "--verify", f"{ref}:runtime")
        head_type_res = _git("cat-file", "-t", f"{ref}:runtime") if head_tree_res.returncode == 0 else head_tree_res
        if head_tree_res.returncode != 0 or head_type_res.stdout.strip() != "tree":
            errors.append(f"{ref}:runtime tree is missing")
        else:
            head_runtime_tree = head_tree_res.stdout.strip()

        if valid_commit:
            assert isinstance(commit, str)
            if _git("cat-file", "-e", f"{commit}^{{commit}}").returncode != 0:
                errors.append(f"pinned engine commit {commit} is not in this git checkout (fetch-depth: 0 is required)")
            else:
                if _git("merge-base", "--is-ancestor", commit, ref).returncode != 0:
                    errors.append(f"pinned engine commit {commit} is not an ancestor of {ref}")
                pin_tree_res = _git("rev-parse", "--verify", f"{commit}:runtime")
                pin_type_res = _git("cat-file", "-t", f"{commit}:runtime") if pin_tree_res.returncode == 0 else pin_tree_res
                if pin_tree_res.returncode != 0 or pin_type_res.stdout.strip() != "tree":
                    errors.append(f"runtime/ tree is missing at pinned commit {commit}")
                else:
                    pin_runtime_tree = pin_tree_res.stdout.strip()
                    if head_runtime_tree and head_runtime_tree != pin_runtime_tree:
                        errors.append(
                            f"{ref}:runtime ({head_runtime_tree[:12]}) differs from desktop/engine.json commit "
                            f"{commit[:12]} ({pin_runtime_tree[:12]}) - "
                            "update desktop/engine.json and desktop/notice-texts/manifest.json together"
                        )

        if head_runtime_tree:
            srv_res = _git("show", f"{ref}:runtime/apps/server/package.json")
            if srv_res.returncode == 0:
                try:
                    srv_pkg = json.loads(srv_res.stdout, parse_constant=_refuse_constant)
                except ValueError:
                    errors.append(f"{ref}:runtime/apps/server/package.json is not valid JSON")
                else:
                    srv_ver = srv_pkg.get("version") if isinstance(srv_pkg, dict) else None
                    if isinstance(srv_ver, str) and pin_server_version and srv_ver != pin_server_version:
                        errors.append(
                            f"desktop/engine.json version prefix ({pin_server_version}) differs from "
                            f"{ref}:runtime/apps/server/package.json ({srv_ver})"
                        )
            lic_res = _git_bytes("show", f"{ref}:runtime/LICENSE")
            if lic_res.returncode == 0 and fork_entry is not None and isinstance(fork_entry.get("texts"), list):
                lic_sha = hashlib.sha256(lic_res.stdout).hexdigest()
                listed_shas = {
                    spec.get("upstream_sha256") for spec in fork_entry["texts"] if isinstance(spec, dict)
                } | {
                    spec.get("sha256") for spec in fork_entry["texts"] if isinstance(spec, dict)
                }
                if lic_sha not in listed_shas:
                    errors.append(
                        f"{ref}:runtime/LICENSE sha256 ({lic_sha[:12]}) does not match "
                        "desktop/notice-texts/manifest.json engine fork entry"
                    )

    return EnginePinReport(
        ships=True,
        ref=ref,
        pin_commit=pin_commit,
        pin_version=pin_version,
        head_runtime_tree=head_runtime_tree,
        pin_runtime_tree=pin_runtime_tree,
        manifest_fork_commit=manifest_fork_commit,
        errors=tuple(errors),
    )


def font_source_required(root: Path) -> bool:
    """그 커밋의 설치 파일이 Liberation Sans 1.07.4 를 싣는가(D666) - draft 의 본문(고칠 수 있다)과 따로, 커밋에 든 것에서 낸다. 화면 묶음이 그 글꼴을
    굽는 트리(`tree_ships_liberation` - 엔진을 싣든 싣지 않든)이거나, 빗장이 열렸고 고지 목록이 그 글꼴의 엔진 항목을 든다는 것이다(핀이 그 전의
    커밋이면 층도 그 글꼴을 싣는다): 후보의 `--strict` 고지 묶음이 묶음 · 층의 글꼴과 그 항목을 짝짓는다(싣는데 항목이 없으면 기다리는 꾸러미, 항목이
    있는데 싣지 않으면 쓸모없는 항목 - 둘 다 빈칸이라 후보가 서지 않는다)."""
    if tree_ships_liberation(root):
        return True
    if not engine_ships(root):
        return False
    entries = _json_or_none(root / "desktop" / "notice-texts" / "manifest.json")["entries"]     # 빗장이 열렸으면 읽힌 목록이다
    return any(isinstance(entry, dict) and entry.get("part") == "engine" and (entry.get("name"), entry.get("version")) == LIBERATION_ENTRY
               for entry in entries)


def engine_sources(folder: Path) -> list[Path]:
    """draft 가 설치 파일 곁에 붙일 원본 소스. 고지 묶음(`NOTICES`)이 그 글꼴의 절을 들면 `<folder>/engine-sources/` 에 맞는 원본 소스가
    있어야 하고, 들지 않는데 원본 소스가 있으면 층과 고지가 어긋난 것이다 - 어느 쪽이든 멈춘다."""
    named = bool(FONT_NOTICE.search((folder / NOTICES).read_text(encoding="utf-8")))
    archive = folder / ENGINE_SOURCES / FONT_SOURCE
    if not named:
        if archive.exists():
            raise ReleaseError(f"the candidate carries {FONT_SOURCE}, but its third-party notices name no Liberation Sans fonts - "
                               "the engine layer and the notices disagree")
        return []
    if not archive.is_file():
        raise ReleaseError(f"the installer ships Liberation Sans 1.07.4 (GPL-2.0 with the font exception), but the candidate has no "
                           f"{ENGINE_SOURCES}/{FONT_SOURCE} - the candidate job fetches it (D666)")
    problems = font_source_problems(archive)
    if problems:
        raise ReleaseError(f"{ENGINE_SOURCES}/{FONT_SOURCE} is not the font source: {'; '.join(problems)}")
    return [archive]


# ── 판정 ────────────────────────────────────────────────────────────────
@dataclass
class Facts:
    event: str                                    # push | workflow_dispatch
    ref: str                                      # 브랜치 이름(refs/heads/ 없이)
    sha: str
    versions: dict[str, Optional[str]]
    has_changelog_section: bool
    on_main: bool = False
    on_stage: bool = False
    main_ci_green: bool = False
    publish_enabled: bool = False
    latest: Optional[str] = None                  # 릴리스 레포의 Latest 판 — 없으면 None
    tag_in_source: bool = False
    published_in_release_repo: bool = False
    published_from_this_commit: bool = False      # 이 판이 이미 이 커밋에서 공개됐다(공개 뒤 실패의 재개)
    release_repo_has_commit: bool = False
    engine_pin_errors: tuple[str, ...] = ()       # HEAD:runtime · desktop/engine.json · notice manifest 불일치 목록(비면 통과)


@dataclass
class Decision:
    mode: str                                     # candidate | release | dry-run | none
    version: str
    build: bool = False
    draft: bool = False
    publish: bool = False
    notes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def mode_of(event: str, ref: str) -> str:
    if ref == STAGE:
        return "candidate"
    if ref == DEPLOY:
        return "release"
    return "dry-run" if event == "workflow_dispatch" else "none"


def decide(f: Facts) -> Decision:
    mode = mode_of(f.event, f.ref)
    version = f.versions.get("pyproject.toml") or ""
    d = Decision(mode, version)
    if mode == "none":
        d.errors.append(f"release.yml runs for pushes to {STAGE} and {DEPLOY}, not to {f.ref}")
        return d
    if len(set(f.versions.values())) != 1 or None in f.versions.values():
        d.errors.append("the version sites disagree (" + ", ".join(f"{k}={v}" for k, v in f.versions.items())
                        + ") - raise it with scripts/bump_version.py")
    try:
        parse_version(version)
    except ReleaseError as err:
        d.errors.append(str(err))
    if not f.has_changelog_section:
        (d.notes if mode == "dry-run" else d.errors).append(f"CHANGELOG.md has no ## [{version}] section")
    if mode != "dry-run":
        if not f.on_main:
            d.errors.append(f"{f.sha} is not on main - only commits already on main are promoted (D149)")
        if mode == "release" and not f.on_stage:
            d.errors.append(f"{f.sha} is not on {STAGE} - promote it there first")
        if not f.main_ci_green:
            d.errors.append(f"tests.yml has no green run for {f.sha} on main - promote a commit CI tested (the tip of a push to main)")
    if f.engine_pin_errors:
        d.errors.extend(f.engine_pin_errors)
    if d.errors:
        return d
    if mode == "dry-run":
        d.build = True
        d.notes.append("dry run: build, hygiene scan and runner smoke only - nothing is uploaded but a one-day artifact")
        return d
    if not f.publish_enabled:
        if mode == "candidate":
            d.build = True
            d.notes.append("publishing is on hold (NABLA_RELEASE_PUBLISH is not true): the candidate is kept as a one-day artifact")
        else:
            d.notes.append("publishing is on hold (NABLA_RELEASE_PUBLISH is not true): nothing was deployed")
        return d
    if not f.release_repo_has_commit:
        d.errors.append("the release repository has no commit (or does not exist) - create it with a README first")
        return d
    if f.published_from_this_commit:
        if mode == "candidate":
            d.build = True
            d.notes.append(f"v{version} is already published from this commit - building without a draft")
        else:
            d.publish = True
            d.notes.append(f"v{version} is already published from this commit - finishing it (source tag, feed check)")
        return d
    try:
        newer = f.latest is None or parse_version(version) > parse_version(f.latest)
    except ReleaseError:
        d.errors.append("the release repository's latest release is not a valid semver version")
        return d
    new = newer and not f.tag_in_source and not f.published_in_release_repo
    if mode == "candidate":
        d.build = True
        d.draft = new
        if not new:
            d.notes.append(f"v{version} is not newer than the published v{f.latest} or is already tagged - raise the version to "
                           "release it; the candidate is built without a draft")
    elif new:
        d.publish = True
    else:
        d.notes.append(f"nothing new to release: v{version} (latest published: v{f.latest})")
    return d


# ── GitHub (D734: 소스 저장소 내장 토큰 / 공개 익명 / 릴리스 저장소 gh 로그인 분리) ──
GhRunner = Callable[..., subprocess.CompletedProcess]
GH_RUNNER: GhRunner = subprocess.run
GH_HOST = "github.com"


def _source_token(explicit: Optional[str] = None) -> Optional[str]:
    if explicit is not None:
        return explicit
    return os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")


def _send_source(url: str, *, method: str = "GET", body: Optional[dict] = None, data: Any = None,
                 headers: Optional[dict[str, str]] = None, token: Optional[str] = None, timeout: float = 60):
    """비공개 소스 저장소 전용 REST 요청 — 내장 `GITHUB_TOKEN` 만 싣는다."""
    req = urllib.request.Request(url, method=method,
                                 data=json.dumps(body).encode() if body is not None else data)
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    auth = _source_token(token)
    if auth:
        # 리다이렉트(서명된 외부 주소)로는 넘기지 않는다
        req.add_unredirected_header("Authorization", f"Bearer {auth}")
    return urllib.request.urlopen(req, timeout=timeout)


def _send_public(url: str, *, method: str = "GET", headers: Optional[dict[str, str]] = None, timeout: float = 60):
    """공개 릴리스 저장소 읽기 전용 익명 REST 요청 — 어떤 인증 헤더도 붙이지 않는다."""
    req = urllib.request.Request(url, method=method)
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    return urllib.request.urlopen(req, timeout=timeout)


def _read_json_response(opener: Callable[[], Any]) -> tuple[int, Any]:
    try:
        with opener() as res:
            raw = res.read()
            return res.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as err:
        status = err.code if _is_real_int(err.code) else 0
        try:
            raw = err.read()
        except (urllib.error.URLError, http.client.HTTPException, UnicodeDecodeError, ValueError, OSError):
            raise ReleaseError(f"GitHub API error response read failed (HTTP {status})") from None
        finally:
            try:
                err.close()
            except Exception:
                pass
        try:
            return status, json.loads(raw) if raw else None
        except (UnicodeDecodeError, ValueError):
            return status, None
    except (urllib.error.URLError, http.client.HTTPException, UnicodeDecodeError, ValueError, OSError):
        raise ReleaseError("GitHub API request failed (network or malformed HTTP response)") from None


def _expect_status(path: str, status: int, data: Any, allowed: tuple[int, ...] = (200, 404)) -> tuple[int, Any]:
    """정해진 응답이 아니면 멈춘다 — 403(한도) · 5xx 를 "없음" 으로 읽어 새 판이라고 판정하지 않게.

    원시 API 응답 본문/메시지는 에러 문자열에 그대로 싣지 않고 상태 코드와 경로만 남긴다(D734).
    """
    if status not in allowed:
        raise ReleaseError(f"GitHub answered HTTP {status} for {path} - not deciding on it")
    return status, data


def source_api(path: str, *, method: str = "GET", body: Optional[dict] = None,
               token: Optional[str] = None) -> tuple[int, Any]:
    return _read_json_response(
        lambda: _send_source(API + path, method=method, body=body,
                             headers={"Accept": "application/vnd.github+json"}, token=token)
    )


def source_api_expect(path: str, allowed: tuple[int, ...] = (200, 404), **kw: Any) -> tuple[int, Any]:
    status, data = source_api(path, **kw)
    return _expect_status(path, status, data, allowed)


def public_api(path: str) -> tuple[int, Any]:
    """공개 릴리스 저장소 읽기 — 익명으로 묻고, 한도(403 · 429)에 걸렸을 때만 같은 읽기를 실행기의 `gh` 로그인으로 다시 묻는다(D734).

    익명 한도는 IP 하나에 시간당 60 번이고 실행기가 도는 PC 의 다른 프로그램이 함께 쓴다. 다 쓰이면 출시가 한 시간까지 막힌다.
    """
    status, data = _read_json_response(
        lambda: _send_public(API + path, headers={"Accept": "application/vnd.github+json"})
    )
    if status in (403, 429):
        print(f"release.py: the anonymous GitHub limit is used up (HTTP {status}) - reading {path} with the runner's gh login")
        return release_api(path)
    return status, data


def public_api_expect(path: str, allowed: tuple[int, ...] = (200, 404)) -> tuple[int, Any]:
    status, data = public_api(path)
    return _expect_status(path, status, data, allowed)


def _gh_env() -> dict[str, str]:
    """교차 저장소 `gh` 호출 환경 — 같은 저장소의 `GITHUB_TOKEN`/`GH_TOKEN` 이 러너 로그인을 가리지 않게 벗긴다."""
    env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")}
    env["GH_PROMPT_DISABLED"] = "1"
    env["NO_COLOR"] = "1"
    return env


def _parse_gh_http(raw: bytes) -> tuple[int, bytes]:
    """`gh api --include` 바이트 출력에서 최종 HTTP 상태 코드와 본문 바이트를 분리한다."""
    rest = raw
    while True:
        m = re.match(rb"^HTTP/\S+\s+(\d{3})\b[^\r\n]*\r?\n", rest)
        if not m:
            raise ReleaseError("unexpected gh api response (missing HTTP status line)")
        status = int(m.group(1))
        sep = re.search(rb"\r?\n\r?\n", rest)
        if sep is None:
            raise ReleaseError(f"incomplete gh api response (missing HTTP header terminator for HTTP {status})")
        body = rest[sep.end():]
        if 100 <= status < 200:
            if not body.startswith(b"HTTP/"):
                raise ReleaseError(f"incomplete gh api response (interim HTTP {status} without final response)")
            rest = body
            continue
        return status, body


def run_gh(args: Sequence[str], *, input_bytes: Optional[bytes] = None,
           stdout_file: Optional[BinaryIO] = None, timeout: float = 120,
           runner: Optional[GhRunner] = None) -> subprocess.CompletedProcess:
    """주입 가능한 `gh` CLI 실행기 — 토큰을 읽거나 출력하지 않고 바이너리 출력으로 코드페이지 의존을 없앤다."""
    cmd = ["gh", *args]
    call = runner or GH_RUNNER
    try:
        if stdout_file is not None:
            return call(cmd, input=input_bytes, stdout=stdout_file, stderr=subprocess.PIPE,
                        env=_gh_env(), timeout=timeout)
        return call(cmd, input=input_bytes, capture_output=True, env=_gh_env(), timeout=timeout)
    except FileNotFoundError:
        raise ReleaseError("gh CLI is not installed or not on PATH - install GitHub CLI and sign in with 'gh auth login' "
                           "on the release runner") from None
    except subprocess.TimeoutExpired:
        label = " ".join(args[:3])
        raise ReleaseError(f"gh {label} timed out after {timeout}s") from None


def require_gh_auth(*, runner: Optional[GhRunner] = None) -> None:
    """릴리스 레포를 건드리기 전에 러너의 `gh` 로그인을 확인한다 — 로그인이 없으면 부분 변경 없이 즉시 실패한다."""
    res = run_gh(["auth", "status", "--hostname", GH_HOST], timeout=30, runner=runner)
    if res.returncode != 0:
        raise ReleaseError(
            f"gh CLI is not authenticated for {GH_HOST} on this runner (exit {res.returncode}) "
            "- sign in with 'gh auth login' on the release runner before publishing"
        )


def release_api(path: str, *, method: str = "GET", body: Optional[dict] = None,
                timeout: float = 120, runner: Optional[GhRunner] = None) -> tuple[int, Any]:
    """교차 저장소 릴리스 API 호출 — 러너의 인증된 `gh` 로그인을 `github.com` 으로 고정해 쓴다(D734).

    2xx 응답에서 프로세스 종료 코드가 0 이 아니거나, 헤더가 잘리거나, JSON 이 기대되는 응답이 비어 있거나 깨졌으면
    `None` 으로 흘리지 않고 즉시 `ReleaseError` 로 중단한다. 원시 CLI stderr/stdout 은 에러에 싣지 않는다.
    """
    args = [
        "api",
        "--hostname", GH_HOST,
        "--include",
        "--method", method,
        "-H", "Accept: application/vnd.github+json",
        "-H", "X-GitHub-Api-Version: 2022-11-28",
    ]
    input_bytes: Optional[bytes] = None
    if body is not None:
        args += ["-H", "Content-Type: application/json", "--input", "-"]
        input_bytes = json.dumps(body).encode("utf-8")
    args.append(path)
    res = run_gh(args, input_bytes=input_bytes, timeout=timeout, runner=runner)
    stdout = res.stdout or b""
    if not stdout.startswith(b"HTTP/"):
        raise ReleaseError(f"gh api {method} {path} failed (exit {res.returncode})")
    status, raw_body = _parse_gh_http(stdout)
    if status < 400 and res.returncode != 0:
        raise ReleaseError(
            f"gh api {method} {path} exited {res.returncode} despite HTTP {status} - refusing incomplete response"
        )
    if status == 204:
        if raw_body.strip():
            raise ReleaseError(f"gh api {method} {path} returned unexpected body for HTTP 204")
        return status, None
    if 200 <= status < 300:
        if not raw_body.strip():
            raise ReleaseError(f"gh api {method} {path} returned an empty body for HTTP {status}")
        try:
            return status, json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ReleaseError(f"gh api {method} {path} returned malformed JSON for HTTP {status}") from None
    if status == 404:
        try:
            parsed = json.loads(raw_body.decode("utf-8")) if raw_body.strip() else None
        except (UnicodeDecodeError, ValueError):
            parsed = None
        if not isinstance(parsed, dict):
            raise ReleaseError(f"gh api {method} {path} returned non-JSON HTTP 404 - refusing to treat as absent")
        return status, parsed
    if not raw_body.strip():
        return status, None
    try:
        return status, json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return status, None


def release_api_expect(path: str, allowed: tuple[int, ...] = (200, 404), **kw: Any) -> tuple[int, Any]:
    status, data = release_api(path, **kw)
    return _expect_status(path, status, data, allowed)


def git(*args: str, check: bool = False) -> subprocess.CompletedProcess:
    res = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and res.returncode != 0:
        sub = args[0] if args else ""
        raise ReleaseError(f"git {sub} failed (exit {res.returncode})")
    return res


def is_ancestor(sha: str, ref: str) -> bool:
    return git("merge-base", "--is-ancestor", sha, ref).returncode == 0


def published_release(repo: str, version: str) -> Optional[dict]:
    """그 판의 공개 릴리스(익명 읽기 — 기대한 태그와 `draft=False` 인 객체만 인정한다)."""
    tag = f"v{version}"
    status, data = public_api_expect(f"/repos/{repo}/releases/tags/{tag}")
    if status != 200:
        return None
    return _validate_release(data, context=f"published release {tag} in {repo}", expected_tag=tag, expected_draft=False)


def latest_version(repo: str) -> Optional[str]:
    """공개 릴리스 레포의 Latest 판(익명 읽기 — `draft=False` 이고 유효 semver 태그인 릴리스만 인정한다)."""
    status, data = public_api_expect(f"/repos/{repo}/releases/latest")
    if status != 200:
        return None
    rel = _validate_release(data, context=f"latest release in {repo}", expected_draft=False)
    tag = rel["tag_name"]
    ver = tag.removeprefix("v")
    if not tag.startswith("v") or not SEMVER.match(ver):
        raise ReleaseError(f"latest release in {repo}: invalid semver tag_name")
    return ver


def collect(event: str, ref: str, sha: str, source: str, publish_enabled: bool) -> Facts:
    versions = version_sites()
    version = versions.get("pyproject.toml") or ""
    f = Facts(event=event, ref=ref, sha=sha, versions=versions,
              has_changelog_section=bool(SEMVER.match(version)) and changelog_section(version) is not None,
              publish_enabled=publish_enabled)
    mode = mode_of(event, ref)
    if mode != "none":
        f.engine_pin_errors = check_engine_pin(ROOT, ref="HEAD").errors
    if mode in ("candidate", "release"):
        f.on_main = is_ancestor(sha, "origin/main")
        f.on_stage = is_ancestor(sha, f"origin/{STAGE}")
        _, data = source_api_expect(f"/repos/{source}/actions/workflows/tests.yml/runs"
                                    f"?head_sha={sha}&branch=main&event=push&status=success&per_page=1", allowed=(200,))
        total_count = data.get("total_count") if isinstance(data, dict) else None
        f.main_ci_green = _is_real_int(total_count) and total_count > 0
    if publish_enabled and SEMVER.match(version):
        repo = release_repo()
        f.latest = latest_version(repo)
        published = published_release(repo, version)
        f.published_in_release_repo = published is not None
        f.published_from_this_commit = published is not None and source_marks(published.get("body")) == [sha]
        f.tag_in_source = source_api_expect(f"/repos/{source}/git/ref/tags/v{version}")[0] == 200
        status, data = public_api_expect(f"/repos/{repo}/commits?per_page=1", allowed=(200, 404, 409))   # 409: 빈 레포
        f.release_repo_has_commit = status == 200 and isinstance(data, list) and len(data) > 0
    return f


def write_outputs(d: Decision) -> None:
    lines = [f"mode={d.mode}", f"version={d.version}", f"build={str(d.build).lower()}",
             f"draft={str(d.draft).lower()}", f"publish={str(d.publish).lower()}"]
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    report = [f"### Release guard: {d.mode} {d.version}", ""] + [f"- {n}" for n in d.notes] + [f"- **error:** {e}" for e in d.errors]
    if summary:
        with open(summary, "a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(report) + "\n")
    print("\n".join(lines + report))


def cmd_guard(_args: argparse.Namespace) -> int:
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    ref = os.environ.get("GITHUB_REF_NAME", "")
    sha = os.environ.get("GITHUB_SHA", "")
    source = os.environ.get("GITHUB_REPOSITORY", "")
    if os.environ.get("GITHUB_REF_TYPE", "branch") != "branch":
        print(f"release.py: {ref} is not a branch", file=sys.stderr)
        return 1
    d = decide(collect(event, ref, sha, source, publish_switch()))
    write_outputs(d)
    return 1 if d.errors else 0


# ── 배포 ────────────────────────────────────────────────────────────────
def publish_switch() -> bool:
    return os.environ.get("NABLA_RELEASE_PUBLISH", "").strip().lower() == "true"


def require_fresh(repo: str, version: str, sha: str) -> Optional[dict]:
    """쓰는 자리의 재확인 — 스위치가 켜져 있고, 이 판이 Latest 보다 높으며 아직 공개되지 않았는가. 이 커밋에서 이미 공개된 판이면
    그 릴리스를 돌려준다(재개). 재실행은 앞 실행의 guard 출력을 그대로 쓰므로 그것을 믿지 않는다."""
    if not publish_switch():
        raise ReleaseError("publishing is on hold (NABLA_RELEASE_PUBLISH is not true) - nothing is uploaded or published")
    published = published_release(repo, version)
    if published is not None:
        _validate_release(published, context=f"published release v{version} in {repo}",
                          expected_tag=f"v{version}", expected_draft=False)
        if source_marks(published.get("body")) == [sha]:
            return published
        raise ReleaseError(f"v{version} is already published from another commit - a release is never replaced, raise the version")
    latest = latest_version(repo)
    if latest is not None and parse_version(version) <= parse_version(latest):
        raise ReleaseError(f"v{version} is not newer than the published v{latest} - raise the version")
    return None


def _is_real_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_release(
    rel: Any,
    *,
    context: str,
    expected_id: Optional[int] = None,
    expected_tag: Optional[str] = None,
    expected_draft: Optional[bool] = None,
    expected_name: Optional[str] = None,
) -> dict:
    """릴리스 객체의 형 · 정체성(`id` · `tag_name` · `draft` · `prerelease` · `name`)을 변경 전에 엄격히 검증한다."""
    if not isinstance(rel, dict):
        raise ReleaseError(f"{context}: unexpected release payload (expected JSON object)")
    rid = rel.get("id")
    if not _is_real_int(rid) or rid <= 0:
        raise ReleaseError(f"{context}: release payload missing valid integer id")
    tag_name = rel.get("tag_name")
    if not isinstance(tag_name, str) or not tag_name:
        raise ReleaseError(f"{context}: release {rid} missing valid string tag_name")
    draft_flag = rel.get("draft")
    if not isinstance(draft_flag, bool):
        raise ReleaseError(f"{context}: release {rid} has non-boolean draft field")
    if "prerelease" in rel and not isinstance(rel["prerelease"], bool):
        raise ReleaseError(f"{context}: release {rid} has non-boolean prerelease field")
    if "name" in rel and rel["name"] is not None and not isinstance(rel["name"], str):
        raise ReleaseError(f"{context}: release {rid} has non-string name field")
    if "body" in rel and rel["body"] is not None and not isinstance(rel["body"], str):
        raise ReleaseError(f"{context}: release {rid} has non-string body field")
    if expected_id is not None and rid != expected_id:
        raise ReleaseError(f"{context}: release id mismatch (expected {expected_id})")
    if expected_tag is not None and tag_name != expected_tag:
        raise ReleaseError(f"{context}: release tag_name mismatch (expected {expected_tag!r})")
    if expected_draft is not None and draft_flag is not expected_draft:
        raise ReleaseError(f"{context}: expected draft={expected_draft}, got draft={draft_flag}")
    if expected_name is not None and rel.get("name") != expected_name:
        raise ReleaseError(f"{context}: release name mismatch (expected {expected_name!r})")
    return rel


def find_releases(repo: str, tag: str, *, runner: Optional[GhRunner] = None) -> list[dict]:
    """그 태그의 릴리스 전부(draft 포함 — 러너의 `gh` 로그인으로 읽는다)."""
    found, page = [], 1
    while True:
        _, data = release_api_expect(f"/repos/{repo}/releases?per_page=100&page={page}",
                                     allowed=(200,), runner=runner)
        if not isinstance(data, list):
            raise ReleaseError(f"unexpected releases list payload from {repo} (page {page}): expected JSON list")
        validated = [_validate_release(r, context=f"releases list for {repo} (page {page})") for r in data]
        found += [r for r in validated if r["tag_name"] == tag]
        if len(data) < 100:
            return found
        page += 1


def release_by_id(repo: str, rid: int, *, runner: Optional[GhRunner] = None) -> Optional[dict]:
    if not _is_real_int(rid) or rid <= 0:
        raise ReleaseError(f"release lookup in {repo} failed: invalid integer release id")
    status, data = release_api_expect(f"/repos/{repo}/releases/{rid}", runner=runner)
    if status != 200:
        return None
    return _validate_release(data, context=f"release {rid} in {repo}", expected_id=rid)


def upload_asset(repo: str, rid: int, path: Path, *, runner: Optional[GhRunner] = None) -> dict:
    if not _is_real_int(rid) or rid <= 0:
        raise ReleaseError(f"uploading {path.name} failed: invalid integer release id")
    size = path.stat().st_size
    url = f"{UPLOADS}/repos/{repo}/releases/{rid}/assets?name={urllib.parse.quote(path.name)}"
    args = [
        "api",
        "--hostname", GH_HOST,
        "--include",
        "--method", "POST",
        "-H", "Accept: application/vnd.github+json",
        "-H", "X-GitHub-Api-Version: 2022-11-28",
        "-H", "Content-Type: application/octet-stream",
        "--input", str(path),
        url,
    ]
    res = run_gh(args, timeout=900, runner=runner)
    stdout = res.stdout or b""
    if not stdout.startswith(b"HTTP/"):
        raise ReleaseError(f"uploading {path.name} to release {rid} failed (exit {res.returncode})")
    status, raw_body = _parse_gh_http(stdout)
    if status not in (200, 201):
        raise ReleaseError(f"uploading {path.name} to release {rid} failed (HTTP {status})")
    if res.returncode != 0:
        raise ReleaseError(f"uploading {path.name} to release {rid} exited {res.returncode} despite HTTP {status}")
    try:
        made = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ReleaseError(f"uploading {path.name} returned unreadable JSON") from None
    if (
        not isinstance(made, dict)
        or made.get("name") != path.name
        or not _is_real_int(made.get("size"))
        or made.get("size") != size
        or ("id" in made and (not _is_real_int(made["id"]) or made["id"] <= 0))
        or ("state" in made and not isinstance(made["state"], str))
    ):
        raise ReleaseError(f"uploading {path.name} returned unexpected asset metadata")
    return made


def download_asset(repo: str, asset_id: int, dest: Path, *, runner: Optional[GhRunner] = None) -> None:
    if not _is_real_int(asset_id) or asset_id <= 0:
        raise ReleaseError("downloading asset failed: invalid integer asset id")
    partial = dest.with_name(f"{dest.name}.partial")
    args = [
        "api",
        "--hostname", GH_HOST,
        "-H", "Accept: application/octet-stream",
        "-H", "X-GitHub-Api-Version: 2022-11-28",
        f"/repos/{repo}/releases/assets/{asset_id}",
    ]
    try:
        with partial.open("wb") as fh:
            res = run_gh(args, stdout_file=fh, timeout=900, runner=runner)
        if res.returncode != 0:
            _safe_unlink(partial, ignore_errors=True)
            raise ReleaseError(f"downloading asset {asset_id} failed (exit {res.returncode})")
        partial.replace(dest)
    except ReleaseError:
        _safe_unlink(partial, ignore_errors=True)
        raise
    except OSError:
        _safe_unlink(partial, ignore_errors=True)
        raise ReleaseError(f"downloading asset {asset_id} failed (local file error)") from None
    except BaseException:
        _safe_unlink(partial, ignore_errors=True)
        raise


def _validate_asset(
    asset: Any,
    *,
    context: str,
    expected_names: Optional[set[str]] = None,
    expected_state: Optional[str] = None,
) -> tuple[int, str, int, str]:
    """릴리스 자산 객체의 `id` · `name` · `size` · `state` 를 `gh` 호출 전에 엄격히 검증한다."""
    if not isinstance(asset, dict):
        raise ReleaseError(f"{context}: unexpected asset payload (expected JSON object)")
    aid = asset.get("id")
    if not _is_real_int(aid) or aid <= 0:
        raise ReleaseError(f"{context}: asset payload missing valid integer id")
    name = asset.get("name")
    if not isinstance(name, str) or not name:
        raise ReleaseError(f"{context}: asset {aid} missing valid string name")
    size = asset.get("size")
    if not _is_real_int(size) or size < 0:
        raise ReleaseError(f"{context}: asset {aid} missing valid non-negative integer size")
    state = asset.get("state")
    if not isinstance(state, str) or not state:
        raise ReleaseError(f"{context}: asset {aid} missing valid string state")
    if expected_names is not None and name not in expected_names:
        raise ReleaseError(f"{context}: asset {aid} name is not in expected assets")
    if expected_state is not None and state != expected_state:
        raise ReleaseError(f"{context}: asset {aid} is not in expected state {expected_state!r}")
    return aid, name, size, state


def _assets(
    rel: dict,
    *,
    context: str = "release assets",
    expected_names: Optional[set[str]] = None,
    expected_state: Optional[str] = None,
) -> list[tuple[int, str, int]]:
    raw = rel.get("assets")
    if not isinstance(raw, list):
        raise ReleaseError(f"{context}: unexpected assets payload (expected JSON list)")
    out: list[tuple[int, str, int]] = []
    seen_names: set[str] = set()
    for item in raw:
        aid, name, size, _state = _validate_asset(
            item, context=context, expected_names=expected_names, expected_state=expected_state
        )
        if name in seen_names:
            raise ReleaseError(f"{context}: duplicate asset entry")
        seen_names.add(name)
        out.append((aid, name, size))
    return sorted(out)


def format_release_body(notes: str, *, version: str, sha: str, has_font_source: bool,
                        limit: int = RELEASE_BODY_LIMIT) -> str:
    """릴리스 본문을 GitHub Releases API 길이 상한(125,000자) 안에 맞추며 글꼴 고지와 출처 표지를 끝에 보존한다."""
    trailer_parts = []
    if has_font_source:
        trailer_parts.extend([FONT_NOTE, FONT_MARK])
    trailer_parts.append(MARK.format(sha=sha))
    trailer = "\n\n".join(trailer_parts) + "\n"
    full = f"{notes}\n\n{trailer}"
    if len(full) <= limit:
        return full
    notice = f"*(Additional v{version} release notes were truncated to fit GitHub's {limit:,}-character release body limit.)*"
    suffix = f"\n\n{notice}\n\n{trailer}"
    budget = limit - len(suffix)
    if budget < 0:
        raise ReleaseError(f"release body trailer ({len(suffix)} chars) exceeds GitHub limit ({limit})")
    clipped_lines: list[str] = []
    used = 0
    for line in notes.splitlines():
        add = len(line) + (1 if clipped_lines else 0)
        if used + add > budget:
            break
        clipped_lines.append(line)
        used += add
    clipped = "\n".join(clipped_lines).rstrip()
    if not clipped:
        body = f"{notice}\n\n{trailer}"
    else:
        body = f"{clipped}{suffix}"
    if len(body) > limit:
        raise ReleaseError(f"formatted release body ({len(body)} chars) exceeds GitHub limit ({limit})")
    return body


def _draft_snapshot(repo: str, rid: int, tag: str) -> dict:
    current = _validate_release(release_by_id(repo, rid), context=f"draft {rid} in {repo}", expected_id=rid, expected_tag=tag)
    if not current["draft"]:
        raise ReleaseError(f"{repo} {tag} is already published - a release is never replaced, raise the version")
    return current


def _retag_draft(repo: str, draft: dict, tag: str) -> dict:
    """응답이 끊겨도 같은 id 를 다시 읽어서 실제로 바뀐 경우에만 다음 단계로 간다."""
    rid = draft["id"]
    try:
        release_api_expect(f"/repos/{repo}/releases/{rid}", method="PATCH", body={"tag_name": tag}, allowed=(200,))
    except ReleaseError as err:
        print(f"rechecking draft {rid} after a failed tag update: {err}", file=sys.stderr)
    after = _draft_snapshot(repo, rid, tag)
    if after.get("body") != draft.get("body") or _assets(after) != _assets(draft):
        raise ReleaseError(f"draft {rid} changed during promotion")
    return after


def _asset_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()


def _candidate_assets(draft: dict, body: str, expected: dict[str, tuple[int, str]], *, resume_repo: str = "") -> set[str]:
    if draft.get("body") != body:
        raise ReleaseError("candidate draft body changed")
    _assets(draft, expected_names=set(expected))
    names = set()
    for asset in draft["assets"]:
        name = asset["name"]
        if asset["state"] != "uploaded" or (asset["size"], asset.get("digest")) != expected[name]:
            # 중단된 업로드는 같은 이름의 starter 를 남길 수 있다. 재개하는 임시 후보의 불완전한 자산만 다시 올린다.
            if resume_repo and asset["state"] in ("starter", "uploaded"):
                release_api_expect(f"/repos/{resume_repo}/releases/assets/{asset['id']}", method="DELETE", allowed=(204,))
                continue
            raise ReleaseError(f"candidate asset {name} does not match the build")
        names.add(name)
    return names


def cmd_draft(args: argparse.Namespace) -> int:
    version = version_sites()["pyproject.toml"] or ""
    sha = os.environ["GITHUB_SHA"]
    repo, tag = release_repo(), f"v{version}"
    folder = Path(args.dir)
    files = [folder / name for name in asset_names()]
    missing = [str(p) for p in files if not p.is_file()]
    if missing:
        raise ReleaseError(f"missing build output: {missing}")
    # 고지 빗장 — 고지 묶음(마스터 플랜 4-15b, 첫 publish 와 같이 보류)이 없는 설치 파일은 draft 도 되지 않는다
    if not (folder / NOTICES).is_file():
        raise ReleaseError(f"the installer ships no third-party notices ({NOTICES.as_posix()}) - "
                           "build the notices bundle before publishing (master plan 4-15b)")
    check_assets(files[0], files[2], version)
    check_blockmap(files[0], files[1])
    # 엔진이 GPL 글꼴(D666)을 싣는 판이면 그 원본 소스를 같이 붙이고, 본문에 한 줄과 표지를 남긴다(publish 가 표지로 그 자산을 요구한다)
    sources = engine_sources(folder)
    notes = changelog_section(version)
    if notes is None:
        raise ReleaseError(f"CHANGELOG.md has no [{version}] section")
    # 잘라내기 전 전체 본문과 최종 본문 모두 위생 검사를 지난 뒤에만 GitHub 에 닿는다.
    hits = hygiene_hits(notes)
    if hits:
        raise ReleaseError(f"the release notes (CHANGELOG [{version}]) contain {hits} - they become public")
    font_trailer = (FONT_NOTE, FONT_MARK) if sources else ()
    body = format_release_body(notes, version=version, sha=sha, has_font_source=bool(font_trailer))
    body_hits = hygiene_hits(body)
    if body_hits:
        raise ReleaseError(f"the release notes (CHANGELOG [{version}]) contain {body_hits} - they become public")
    if require_fresh(repo, version, sha) is not None:
        print(f"v{version} is already published from this commit - no draft needed")
        return 0
    require_gh_auth()
    listed = find_releases(repo, tag)
    if len(listed) > 1:
        raise ReleaseError(f"multiple releases tagged {tag} - refusing to replace an ambiguous draft")
    old = _draft_snapshot(repo, listed[0]["id"], tag) if listed else None
    expected = {p.name: (p.stat().st_size, _asset_digest(p)) for p in files + sources}
    if old and _version_file(repo)[1] == version:
        raise ReleaseError(f"VERSION already prepared for {tag} - resume publishing the existing draft")
    # 후보 태그와 서버의 자산 목록이 재개 기록이다. 같은 빌드만 재사용하고 다른 빌드와 섞지 않는다.
    fingerprint = hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
    candidate = f"{tag}-candidate-{sha}-{fingerprint}"
    release_name = f"Nabla {version}"
    pending = find_releases(repo, candidate)
    if len(pending) > 1:
        raise ReleaseError(f"multiple drafts for candidate {candidate}")
    if pending:
        made = _draft_snapshot(repo, pending[0]["id"], candidate)
    else:
        status, made = release_api(f"/repos/{repo}/releases", method="POST",
                                   body={"tag_name": candidate, "name": release_name, "draft": True, "body": body})
        if status != 201:
            raise ReleaseError(f"could not create the draft {tag} at /repos/{repo}/releases (HTTP {status})")
    _validate_release(made, context=f"candidate in {repo}", expected_tag=candidate, expected_draft=True, expected_name=release_name)
    rid = made["id"]
    print(f"candidate {candidate} (id {rid}) in {repo} - rerun draft with the same build to resume")
    ready = _candidate_assets(made, body, expected, resume_repo=repo if pending else "")
    for path in files + sources:
        if path.name not in ready:
            upload_asset(repo, rid, path)
    check = _draft_snapshot(repo, rid, candidate)
    if _candidate_assets(check, body, expected) != set(expected):
        raise ReleaseError(f"the draft {tag} does not have the assets {sorted(expected)}")
    # 기존 draft 는 후보 검증이 끝난 뒤에만 비켜 둔다. 교체에 실패하면 원래 태그로 돌려놓는다.
    backup = f"{tag}-previous-{rid}"
    if old:
        if _draft_snapshot(repo, old["id"], tag) != old or _version_file(repo)[1] == version:
            raise ReleaseError(f"the earlier draft {tag} changed or is being published")
        old = _retag_draft(repo, old, backup)
    elif pending:
        # 이전 실행이 두 태그 변경 사이에서 끊겼으면 보관해 둔 draft 로 복구 절차까지 이어 간다.
        saved = find_releases(repo, backup)
        if len(saved) == 1:
            old = _draft_snapshot(repo, saved[0]["id"], backup)
    try:
        _retag_draft(repo, check, tag)
    except ReleaseError:
        if old:
            _draft_snapshot(repo, rid, candidate)
            _draft_snapshot(repo, old["id"], backup)
            _retag_draft(repo, old, tag)
        raise
    if old and carries_mac(old):
        print("the earlier draft carried the Mac app - run `release.py mac` again for this one")
    if old and _draft_snapshot(repo, old["id"], backup) == old:
        release_api_expect(f"/repos/{repo}/releases/{old['id']}", method="DELETE", allowed=(204, 404))
    print(f"draft {tag} (id {rid}) is ready in {repo} for {sha}")
    return 0


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return None


def _location(url: str) -> Optional[str]:
    try:
        with urllib.request.build_opener(_NoRedirect).open(urllib.request.Request(url, method="HEAD"), timeout=20):
            return None
    except urllib.error.HTTPError as err:
        try:
            if err.code not in (301, 302, 303, 307, 308) or not err.headers:
                return None
            loc = err.headers.get("Location")
            return loc if isinstance(loc, str) else None
        except (ValueError, KeyError, TypeError, AttributeError):
            return None
        finally:
            try:
                err.close()
            except Exception:
                pass


def _status(url: str) -> int:
    """리다이렉트를 따라간 끝의 응답 — 바이트 하나만 달라고 한다(설치 파일 전체를 받지 않게). 206 도 받아진 것이다."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Range": "bytes=0-0"}), timeout=20) as res:
            return 200 if res.status in (200, 206) else res.status
    except urllib.error.HTTPError as err:
        try:
            return err.code if _is_real_int(err.code) else 0
        finally:
            try:
                err.close()
            except Exception:
                pass


def _allowed_feed_redirect(loc: Any, repo: str, version: str, feed: str = "latest.yml") -> bool:
    """`releases/latest/download/<피드>` 의 리다이렉트 대상이 같은 저장소의 기대 태그 경로인지 확인한다."""
    if not isinstance(loc, str) or not loc or any(ch in loc for ch in ("\r", "\n")):
        return False
    try:
        parsed = urllib.parse.urlsplit(loc)
        _ = parsed.port
    except ValueError:
        return False
    expected_path = f"/{repo}/releases/download/v{version}/{feed}"
    if parsed.scheme or parsed.netloc:
        if parsed.scheme != "https" or parsed.netloc.lower() != GH_HOST:
            return False
    return parsed.path == expected_path


def _feed_version(text: str, feed: str) -> Any:
    if feed != MAC_FEED:
        return latest_yml(text).get("version")
    try:
        told = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return told.get("version") if isinstance(told, dict) else None


def assert_feed(repo: str, version: str, exe: str, attempts: int = 10, wait: float = 10.0, feed: str = "latest.yml") -> None:
    """공개 직후 — 익명 요청이 Latest 로 새 판을 받는가(설치본의 업데이터와 랜딩의 Download 가 보는 그 주소). 한 번에 20초, 열 번까지
    — 잡의 상한(20분) 안에 끝난다. 네트워크 오류도 다시 해 본다. 원시 리다이렉트 URL · 내려받은 메타데이터는 에러에 싣지 않는다(D734)."""
    base = f"https://github.com/{repo}/releases/latest/download"
    last = "no response"
    for _ in range(attempts):
        try:
            loc = _location(f"{base}/{feed}") or ""
            if _allowed_feed_redirect(loc, repo, version, feed):
                with urllib.request.urlopen(f"{base}/{feed}", timeout=20) as res:
                    raw = res.read()
                got = _feed_version(raw.decode("utf-8"), feed)
                if got == version and _status(f"{base}/{exe}") == 200:
                    print(f"{feed} serves v{version}")
                    return
                if got != version:
                    last = f"{feed} version mismatch (expected {version})"
                else:
                    last = f"installer {exe} download unavailable"
            else:
                last = f"redirect target not allowed for v{version}"
        except UnicodeDecodeError:
            last = f"{feed} is not valid UTF-8"
        except (http.client.InvalidURL, ValueError):
            last = f"redirect target not allowed for v{version}"
        except (urllib.error.URLError, http.client.HTTPException, OSError):
            last = "network error"
        time.sleep(wait)
    raise ReleaseError(
        f"published, but the feed does not serve v{version} yet ({last}) - check the release page, "
        "then run the deploy again (it only re-checks)"
    ) from None


def check_source_tag(version: str, sha: str) -> tuple[Optional[str], bool]:
    """로컬은 주석 태그를 커밋까지 벗기고 원격은 ls-remote 의 ^{} 행을 우선한다. 조회 실패는 부재가 아니다."""
    parse_version(version)
    if not HEX40_RE.fullmatch(sha):
        raise ReleaseError("invalid source SHA")
    ref = f"refs/tags/v{version}"
    local = git("rev-parse", "--verify", "-q", ref)
    oid = None
    if local.returncode == 0:
        oid = local.stdout.strip()
        if not HEX40_RE.fullmatch(oid) or git("rev-parse", "--verify", f"{oid}^{{commit}}", check=True).stdout.strip() != sha:
            raise ReleaseError(f"local source tag v{version} does not point to {sha}")
    elif local.returncode != 1:
        raise ReleaseError(f"could not check local source tag v{version}")
    peeled = ref + "^{}"
    remote = git("ls-remote", "--exit-code", "--tags", "origin", ref, peeled)
    if remote.returncode == 2 and not remote.stdout:
        return oid, False
    rows = {}
    for line in remote.stdout.splitlines():
        value, _, name = line.partition("\t")
        if name not in (ref, peeled) or name in rows or not HEX40_RE.fullmatch(value):
            raise ReleaseError(f"invalid remote source tag v{version}")
        rows[name] = value
    if remote.returncode != 0 or ref not in rows:
        raise ReleaseError(f"could not check remote source tag v{version}")
    if rows.get(peeled, rows[ref]) != sha:
        raise ReleaseError(f"remote source tag v{version} does not point to {sha}")
    return oid, True


def tag_source(version: str, sha: str) -> None:
    """공개 후 재개할 때도 양쪽을 대조하고, 검사한 객체만 올린다."""
    tag = f"v{version}"
    oid, exists = check_source_tag(version, sha)
    if exists:
        print(f"the source tag {tag} already exists")
        return
    if oid is None:
        git("-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "tag", "-a", tag, sha, "-m", f"Nabla {version}", check=True)
        oid, exists = check_source_tag(version, sha)
        if exists:
            return
        if oid is None:
            raise ReleaseError(f"the new source tag {tag} disappeared")
    git("push", "origin", f"{oid}:refs/tags/{tag}", check=True)
    print(f"tagged {sha} as {tag}")


def _version_file(repo: str, ref: str = "") -> tuple[Optional[str], Optional[str]]:
    path = f"/repos/{repo}/contents/VERSION" + (f"?ref={ref}" if ref else "")
    status, data = release_api_expect(path)
    if status == 404:
        return None, None
    blob = data.get("sha") if isinstance(data, dict) else None
    if not isinstance(blob, str) or not HEX40_RE.fullmatch(blob) or not isinstance(data.get("content"), str):
        raise ReleaseError(f"unexpected VERSION payload in {repo}")
    try:
        value = base64.b64decode(data["content"].replace("\n", ""), validate=True).decode("ascii").strip()
    except ValueError:
        raise ReleaseError(f"invalid VERSION encoding in {repo}") from None
    if not SEMVER.fullmatch(value):
        raise ReleaseError(f"invalid VERSION in {repo}")
    return blob, value


def _version_message(version: str, sha: str, rid: int) -> str:
    return f"Nabla {version}\n\nNabla-Source: {sha}\nNabla-Draft: {rid}"


def _verify_version(repo: str, version: str, sha: str, rid: int, *, target: str = "") -> str:
    """재실행은 VERSION 을 마지막으로 바꾼 커밋을 찾고, 이미 공개됐으면 그 릴리스의 정확한 커밋을 본다."""
    if target:
        if not isinstance(target, str) or not HEX40_RE.fullmatch(target):
            raise ReleaseError("invalid published VERSION target")
        _, row = release_api_expect(f"/repos/{repo}/commits/{target}", allowed=(200,))
    else:
        _, rows = release_api_expect(f"/repos/{repo}/commits?path=VERSION&per_page=1", allowed=(200,))
        row = rows[0] if isinstance(rows, list) and len(rows) == 1 else None
    commit = row.get("sha") if isinstance(row, dict) else None
    if (not isinstance(commit, str) or not HEX40_RE.fullmatch(commit) or (target and target != commit)
            or not isinstance(row.get("commit"), dict)
            or row["commit"].get("message") != _version_message(version, sha, rid)
            or _version_file(repo, commit)[1] != version):
        raise ReleaseError("VERSION commit does not match the release, draft id and source SHA")
    return commit


#: 공개 저장소의 VERSION 커밋에 남는 주소. 적지 않으면 GitHub 이 토큰 주인의 개인 메일을 저자로 싣는다(D877)
VERSION_AUTHOR_EMAIL = "oss@nablanous.com"


def _prepare_version(repo: str, version: str, sha: str, rid: int) -> str:
    blob, current = _version_file(repo)
    if current == version:
        return _verify_version(repo, version, sha, rid)
    if current and parse_version(current) >= parse_version(version):
        raise ReleaseError("refusing to roll back VERSION")
    body = {"message": _version_message(version, sha, rid), "content": base64.b64encode(f"{version}\n".encode()).decode(),
            **{who: {"name": repo.split("/")[0], "email": VERSION_AUTHOR_EMAIL} for who in ("author", "committer")}}
    if blob:
        body["sha"] = blob
    status, made = release_api(f"/repos/{repo}/contents/VERSION", method="PUT", body=body)
    commit = made.get("commit") if isinstance(made, dict) else None
    oid = commit.get("sha") if isinstance(commit, dict) else None
    if status not in (200, 201) or not isinstance(oid, str) or not HEX40_RE.fullmatch(oid):
        raise ReleaseError(f"could not write VERSION at /repos/{repo}/contents/VERSION (HTTP {status})")
    return oid


def _release_draft(repo: str, tag: str, sha: str) -> dict:
    """이 커밋에서 지은 그 판의 하나뿐인 draft."""
    listed = [_validate_release(r, context=f"listed release in {repo}", expected_tag=tag) for r in find_releases(repo, tag)]
    drafts = [r for r in listed if r["draft"] is True]
    if len(drafts) != 1:
        raise ReleaseError(f"{len(drafts)} drafts tagged {tag} in {repo} - promote this commit to {STAGE} first "
                           "(and remove stray drafts by hand)")
    draft = _validate_release(drafts[0], context=f"draft {tag} in {repo}", expected_tag=tag, expected_draft=True)
    if source_marks(draft.get("body")) != [sha]:
        raise ReleaseError(f"the draft {tag} was built from {source_marks(draft.get('body')) or 'an unknown commit'}, not {sha} - "
                           f"promote {sha} to {STAGE} first")
    return draft


def cmd_mac(args: argparse.Namespace) -> int:
    """draft 를 만든 다음, 배포 앞: 열쇠가 있는 PC 가 서명하고 공증한 맥의 두 파일을 그 판의 draft 에 붙인다. 다시 돌리면 앞의 것을 갈아 끼운다.
    나간 릴리스에는 파일을 더하지 못한다 - 맥 앱이 늦으면 그 판은 Windows 만 나간다."""
    version = version_sites()["pyproject.toml"] or ""
    sha = git("rev-parse", "--verify", "HEAD^{commit}", check=True).stdout.strip()
    repo, tag = release_repo(), f"v{version}"
    files = [Path(args.dir) / name for name in mac_asset_names()]
    missing = [str(path) for path in files if not path.is_file()]
    if missing:
        raise ReleaseError(f"missing Mac files: {missing}")
    check_mac(files[0], files[1], version, sha)
    require_gh_auth()
    draft = _release_draft(repo, tag, sha)
    names = {path.name for path in files}
    for aid, name, _size in _assets(draft, context=f"draft {tag} in {repo}"):
        if name in names:
            release_api_expect(f"/repos/{repo}/releases/assets/{aid}", method="DELETE", allowed=(204, 404))
    for path in files:
        upload_asset(repo, draft["id"], path)
    again = _draft_snapshot(repo, draft["id"], tag)
    held = {asset["name"]: (asset["size"], asset.get("digest"), asset["state"]) for asset in again["assets"] if asset["name"] in names}
    if held != {path.name: (path.stat().st_size, _asset_digest(path), "uploaded") for path in files} or again.get("body") != draft.get("body"):
        raise ReleaseError(f"the draft {tag} does not hold the Mac files as they are here - run this again")
    print(f"draft {tag} (id {draft['id']}) carries the Mac app of {sha}")
    return 0


def _published_target(rel: dict, sha: str) -> str:
    target = rel.get("target_commitish")
    if (not isinstance(target, str) or not HEX40_RE.fullmatch(target) or source_marks(rel.get("body")) != [sha]
            or rel.get("prerelease", False)):
        raise ReleaseError("published release does not match the expected source and VERSION target")
    return target


def cmd_publish(_args: argparse.Namespace) -> int:
    version = version_sites()["pyproject.toml"] or ""
    sha = os.environ["GITHUB_SHA"]
    repo, tag = release_repo(), f"v{version}"
    exe_name, blockmap, yml_name = asset_names()
    mac = mac_asset_names()
    done = require_fresh(repo, version, sha)
    if done is not None:
        _validate_release(done, context=f"published release {tag} in {repo}",
                          expected_tag=tag, expected_draft=False)
        require_gh_auth()
        _verify_version(repo, version, sha, done["id"], target=_published_target(done, sha))
        print(f"v{version} is already published from this commit - finishing: source tag and feed check")
        tag_source(version, sha)
        assert_feed(repo, version, exe_name)
        if carries_mac(done):
            assert_feed(repo, version, mac[0], feed=MAC_FEED)
        return 0
    require_gh_auth()
    draft = _release_draft(repo, tag, sha)
    # GPL 글꼴(D666)의 원본 소스가 필요한지는 이 커밋(빗장 · 고지 목록)이 정한다 - 고칠 수 있는 본문의 표지는 그 답과 같아야 하고,
    # 답이 예면 그 자산이 있어야 하며 아니면 없어야 한다. 표지와 자산이 함께 빠진 draft 도 여기서 멈춘다(R5 P2)
    font_source = font_source_required(ROOT)
    if (FONT_MARK in (draft.get("body") or "")) != font_source:
        raise ReleaseError(f"this commit's installer {'ships' if font_source else 'ships no'} Liberation Sans 1.07.4 (D666), but the draft "
                           f"{tag} {'lacks' if font_source else 'carries'} the font-source mark - run the draft again from {STAGE}")
    # 맥의 두 파일은 있어도 되고 없어도 된다. 하나라도 있으면 둘이 다 있어야 한다
    has_mac = carries_mac(draft)
    expected = [exe_name, blockmap, yml_name] + ([FONT_SOURCE] if font_source else []) + (mac if has_mac else [])
    verified = _assets(draft, context=f"draft {tag} in {repo}", expected_names=set(expected), expected_state="uploaded")
    by_name = {name: aid for aid, name, _ in verified}
    if set(by_name) != set(expected):
        raise ReleaseError(f"the draft {tag} does not match expected assets {sorted(expected)} (found {len(by_name)})")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for name in (exe_name, blockmap, yml_name):
            download_asset(repo, by_name[name], Path(tmp) / name)
        check_assets(Path(tmp) / exe_name, Path(tmp) / yml_name, version)
        check_blockmap(Path(tmp) / exe_name, Path(tmp) / blockmap)
        if font_source:
            download_asset(repo, by_name[FONT_SOURCE], Path(tmp) / FONT_SOURCE)
            problems = font_source_problems(Path(tmp) / FONT_SOURCE)
            if problems:
                raise ReleaseError(f"the draft {tag}'s {FONT_SOURCE} is not the font source: {'; '.join(problems)}")
        if has_mac:
            for name in mac:
                download_asset(repo, by_name[name], Path(tmp) / name)
            check_mac(Path(tmp) / mac[0], Path(tmp) / mac[1], version, sha)
    # 공개 직전에 같은 릴리스인지 다시 — id 로 읽어 draft 그대로이고 자산(id · 이름 · 크기)과 본문 전체가 확인한 것과 같아야 한다(본문에는
    # 커밋 표지와 글꼴의 줄 · 표지가 든다 - R5 P2). 공개는 확인한 그 본문을 다시 실어 그 뒤의 편집도 공개되지 않게 한다
    again = release_by_id(repo, draft["id"])
    if not again:
        raise ReleaseError(f"the draft {tag} changed while it was being checked - run the deploy again")
    _validate_release(again, context=f"re-checked draft {tag} in {repo}", expected_id=draft["id"], expected_tag=tag)
    again_assets = _assets(again, context=f"re-checked draft {tag} in {repo}", expected_names=set(expected), expected_state="uploaded")
    if again["draft"] is not True or again_assets != verified or (again.get("body") or "") != (draft.get("body") or ""):
        raise ReleaseError(f"the draft {tag} changed while it was being checked - run the deploy again")
    check_source_tag(version, sha)
    # 판마다 릴리스 레포에 커밋 하나 — 태그가 서로 다른 커밋을 가리켜야 created_at 이 갈린다(Latest 판정, 마스터 플랜 R4)
    commit_sha = _prepare_version(repo, version, sha, draft["id"])
    try:
        _, out = release_api_expect(f"/repos/{repo}/releases/{draft['id']}", method="PATCH", allowed=(200,),
                                    body={"tag_name": tag, "target_commitish": commit_sha, "draft": False, "make_latest": "true",
                                          "body": draft.get("body") or ""})
    except ReleaseError:
        # PATCH 응답 유실은 실패와 다르다. 같은 id 를 다시 읽기 전에는 두 번째 쓰기를 하지 않는다.
        out = release_by_id(repo, draft["id"])
        if not out or out["draft"]:
            raise
        _verify_version(repo, version, sha, draft["id"], target=commit_sha)
    _validate_release(out, context=f"published {tag} in {repo}", expected_id=draft["id"], expected_tag=tag, expected_draft=False)
    if _published_target(out, sha) != commit_sha or out.get("body") != draft.get("body"):
        raise ReleaseError(f"published {tag} does not match the checked draft and VERSION commit")
    # 공개는 됐다 — 태그를 먼저 찍고 피드를 본다(피드 확인이 늦어져 잡이 끊겨도 태그는 남는다)
    tag_source(version, sha)
    assert_feed(repo, version, exe_name)
    if has_mac:
        assert_feed(repo, version, mac[0], feed=MAC_FEED)
    print(f"published {tag} from {sha} ({'Windows and Mac' if has_mac else 'Windows only'})")
    return 0


def cmd_font_source(args: argparse.Namespace) -> int:
    """후보 잡(R4 - engine 잡은 비공개 체크아웃이 없다): 이 커밋의 화면 묶음이나 받은 층(`--engine`, 엔진을 싣는 판만)이 pdf.js 의 Liberation Sans 1.07.4 를
    실으면 그 원본 소스를 `--out` 에 받아 잰다(D666). 늘 진술 파일을 쓴다 - 아티팩트가 비지 않게, 그리고 무엇을 붙이는지 남기게. 싣지 않으면 아무것도 받지 않는다."""
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ships = tree_ships_liberation(ROOT) or bool(args.engine and layer_ships_liberation(Path(args.engine)))
    attach = []
    if ships:
        path = fetch_font_source(out)
        attach.append({"name": path.name, "size": FONT_SOURCE_SIZE, "sha1": FONT_SOURCE_SHA1})
    (out / SOURCES_STATEMENT).write_text(json.dumps({"liberation_fonts": ships, "attach": attach}, indent=2) + "\n", encoding="utf-8")
    print(f"the installer ships Liberation Sans 1.07.4 - {FONT_SOURCE} is ready to attach" if ships
          else "the installer ships no Liberation Sans 1.07.4 - no font source to attach")
    return 0


#: 포크가 그 꾸러미의 바이트 그대로 싣는 파일의 기록(D666) - 그 `kept` 항목이 네 글꼴 · LICENSE_LIBERATION 의 sha256 과 허용한 OFL 판을 든다
KEPT_RECIPE = Path("runtime") / "scripts" / "nabla" / "public-tree.json"
LIBERATION_KEPT = "pdfjs-liberation-fonts"


def _decoded(file: Path) -> bytes:
    try:
        import brotli
    except ImportError:
        raise ReleaseError(f"{file.name} is stored as .br - checking it needs the brotli package") from None
    try:
        return brotli.decompress(file.read_bytes())
    except brotli.error:
        raise ReleaseError(f"{file.name} does not decode (invalid brotli stream)") from None


def bundle_font_findings(dist: Path, *, required: bool, recipe: Optional[Path] = None) -> list[str]:
    """화면 묶음(`resources/app/frontend/dist`)이 D666 을 지키는가 - 그 이름(`fontNames`)을 단 글꼴은 모두 pdf.js 의 고치지 않은 바이트이거나 허용한
    OFL 판이고, `required` 이면 기록한 파일마다 그 바이트를 든 파일이 있다. 포크의 `bundleKeptFindings`(`decodedLayerFiles` + `keptFindings`)와 같은
    규칙으로 같은 기록을 읽는다 - `.br` 은 모두 풀어 그 이름 · 크기 · 바이트로 잰다(`LICENSE_LIBERATION-*.br` 도 두 검사가 같은 답을 낸다)."""
    data = _json_or_none(recipe or ROOT / KEPT_RECIPE)
    kept = data.get("kept") if isinstance(data, dict) else None
    item = next((k for k in kept or () if isinstance(k, dict) and k.get("id") == LIBERATION_KEPT), None)
    if item is None:
        raise ReleaseError(f"{KEPT_RECIPE.as_posix()} records no {LIBERATION_KEPT} item")
    pinned = {entry["sha256"]: entry for entry in item["files"]}
    allowed = set(pinned) | set(item.get("oflBytes") or ())
    sizes = {entry["size"] for entry in item["files"]}
    found: set[str] = set()
    findings: list[str] = []
    for file in sorted(path for path in dist.rglob("*") if path.is_file()):
        rel = file.relative_to(dist).as_posix()
        stored = rel.endswith(".br")
        shown = rel[: -len(".br")] if stored else rel
        glob = next((g for g in item["fontNames"] if fnmatch.fnmatchcase(shown.rsplit("/", 1)[-1], g)), None)
        body = _decoded(file) if stored else None
        if glob is None and (len(body) if body is not None else file.stat().st_size) not in sizes:
            continue
        digest = hashlib.sha256(body if body is not None else file.read_bytes()).hexdigest()
        found.add(digest)
        if glob is not None and digest not in allowed:
            findings.append(f"{shown} is a {glob} file that is neither the unmodified pdf.js copy nor an allowed OFL face")
    if required:
        findings += [f"no file has the bytes of {entry['path']} ({entry['size']} B, sha256 {digest})"
                     for digest, entry in pinned.items() if digest not in found]
    return findings


def cmd_bundle_fonts(args: argparse.Namespace) -> int:
    """후보 잡의 빌드 뒤: 설치 폴더의 화면 묶음을 D666 의 기록과 맞댄다. 그 커밋의 런타임 고지 설정이 그 글꼴을 싣는다고 하면(`tree_ships_liberation`)
    기록한 파일마다 그 바이트가 있어야 한다. 이름을 단 다른 글꼴은 언제나 허용한 바이트여야 한다."""
    dist = Path(args.dist)
    if not (dist / "index.html").is_file():
        raise ReleaseError(f"{dist} holds no built screen bundle (no index.html)")
    required = tree_ships_liberation(ROOT)
    findings = bundle_font_findings(dist, required=required)
    if findings:
        raise ReleaseError("the screen bundle does not keep the D666 fonts as pdf.js ships them:\n  " + "\n  ".join(findings[:50]))
    print("the screen bundle ships the pdf.js Liberation Sans 1.07.4 files and LICENSE_LIBERATION unmodified (D666)" if required
          else "the screen bundle ships no pdf.js Liberation Sans 1.07.4, and no altered Liberation face")
    return 0


def export_runtime_source(out: Path, root: Path = ROOT) -> Path:
    """모노레포 `runtime/` 을 핀 커밋(`desktop/engine.json`)과 대조해 아카이브로 내보낸다(D685 M2).

    `engine` 잡은 비공개 체크아웃 없이(`permissions: {}`) 이 아카이브와 아홉 파일만 받는다.
    빗장이 의도적으로 닫혀 있으면 아카이브를 만들지 않고 진술 파일(`ships: false`)만 남긴다.
    """
    out.mkdir(parents=True, exist_ok=True)
    statement_path = out / RUNTIME_SOURCE_STATEMENT
    report = check_engine_pin(root, ref="HEAD")
    if not report.ok:
        raise ReleaseError("; ".join(report.errors))
    if not report.ships:
        (out / RUNTIME_ARCHIVE).unlink(missing_ok=True)
        statement_path.write_text(json.dumps({"schema": 1, "ships": False}, indent=2) + "\n", encoding="utf-8")
        return statement_path
    assert report.pin_commit is not None and report.pin_runtime_tree is not None
    commit = report.pin_commit
    pin_tree = report.pin_runtime_tree

    def _git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")

    archive_path = out / RUNTIME_ARCHIVE
    arch_res = _git("archive", "--format=tar", "-o", str(archive_path), f"{commit}:runtime")
    if arch_res.returncode != 0 or not archive_path.is_file():
        raise ReleaseError(f"git archive of {commit}:runtime failed (exit {arch_res.returncode})")
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    statement = {
        "schema": 1,
        "ships": True,
        "commit": commit,
        "tree": pin_tree,
        "archive": RUNTIME_ARCHIVE,
        "archive_sha256": digest,
    }
    statement_path.write_text(json.dumps(statement, indent=2) + "\n", encoding="utf-8")
    return statement_path


def cmd_check_engine_pin(args: argparse.Namespace) -> int:
    """엔진 핀(`desktop/engine.json`) · `runtime/` 트리 · 고지 목록(`desktop/notice-texts/manifest.json`) 정합성을 검사한다."""
    report = check_engine_pin(ROOT, ref=args.ref)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
        return 0 if (report.ok or args.warn_only) else 1
    if not report.ships and report.ok:
        print("engine gate is closed - skipping engine pin check")
        return 0
    if report.ok:
        print(
            f"engine pin OK: {report.ref}:runtime ({(report.head_runtime_tree or '')[:12]}) "
            f"matches desktop/engine.json ({(report.pin_commit or '')[:12]}) and notice manifest"
        )
        return 0
    if args.warn_only:
        gh_actions = os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true"
        for err in report.errors:
            safe = " ".join(err.split()).replace("::", ": :")
            if gh_actions:
                print(f"::warning title=Engine pin mismatch::{safe}")
            else:
                print(f"release.py: warning: {safe}", file=sys.stderr)
        return 0
    for err in report.errors:
        print(f"release.py: {err}", file=sys.stderr)
    return 1


def cmd_runtime_source(args: argparse.Namespace) -> int:
    out = Path(args.out)
    statement_path = export_runtime_source(out, ROOT)
    doc = json.loads(statement_path.read_text(encoding="utf-8"))
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(f"runtime_archive_sha256={doc.get('archive_sha256', '')}\n")
            fh.write(f"runtime_tree={doc.get('tree', '')}\n")
    if doc.get("ships"):
        print(f"exported monorepo runtime/ for {doc['commit'][:12]} (tree {doc['tree'][:12]}, sha256 {doc['archive_sha256'][:12]})")
    else:
        print("engine gate is closed - wrote runtime-source statement with ships=false")
    return 0


def _source_repo_slug() -> str:
    env_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if env_repo and ENGINE_REPOSITORY_RE.fullmatch(env_repo):
        return env_repo
    url = git("remote", "get-url", "origin", check=True).stdout.strip()
    m = re.search(r"github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$", url)
    if not m or not ENGINE_REPOSITORY_RE.fullmatch(m.group(1)):
        raise ReleaseError("cannot determine GitHub owner/repo from GITHUB_REPOSITORY or origin remote")
    return m.group(1)


def _check_workflow_green(source: str, workflow: str, branch: str, sha: str) -> bool:
    query = f"/repos/{source}/actions/workflows/{workflow}/runs?head_sha={sha}&branch={branch}&event=push&status=success&per_page=1"
    if os.environ.get("GITHUB_TOKEN"):
        _, data = source_api_expect(query, allowed=(200,))
    else:
        _, data = release_api_expect(query, allowed=(200,))
    total_count = data.get("total_count") if isinstance(data, dict) else None
    return _is_real_int(total_count) and total_count > 0


def cmd_promote(args: argparse.Namespace) -> int:
    """Fast-forward `stage/platform` or `deploy/platform` after verifying promotion invariants (D149 · D734)."""
    target = STAGE if args.to == "stage" else DEPLOY
    source = _source_repo_slug()
    default_ref = "origin/main" if target == STAGE else f"origin/{STAGE}"
    raw_ref = (args.sha or "").strip() or default_ref
    if args.sha and not HEX40_RE.fullmatch(raw_ref.lower()):
        raise ReleaseError(f"--sha must be a 40-char commit SHA: {raw_ref!r}")
    sha = git("rev-parse", f"{raw_ref}^{{commit}}", check=True).stdout.strip().lower()
    if not HEX40_RE.fullmatch(sha):
        raise ReleaseError(f"could not resolve commit for {raw_ref!r}")

    if not is_ancestor(sha, "origin/main"):
        raise ReleaseError(f"{sha[:12]} is not on origin/main")
    if target == DEPLOY and not is_ancestor(sha, f"origin/{STAGE}"):
        raise ReleaseError(f"{sha[:12]} is not on origin/{STAGE} - promote to stage first")

    cur_res = git("rev-parse", f"origin/{target}^{{commit}}")
    if cur_res.returncode == 0:
        cur_tip = cur_res.stdout.strip().lower()
        if cur_tip == sha:
            print(f"{target} is already at {sha[:12]}")
            return 0
        if not is_ancestor(cur_tip, sha):
            raise ReleaseError(f"refusing non-fast-forward promotion of {target} ({cur_tip[:12]} -> {sha[:12]})")

    if not _check_workflow_green(source, "tests.yml", "main", sha):
        raise ReleaseError(f"tests.yml has no green push run on main for {sha[:12]}")
    if target == DEPLOY and not _check_workflow_green(source, "release.yml", STAGE, sha):
        raise ReleaseError(f"release.yml has no green push run on {STAGE} for {sha[:12]}")

    # Only check working-tree engine pin when promoting the exact checked-out commit;
    # older main/stage commits were already verified by tests.yml/release.yml on their own tree.
    head_res = git("rev-parse", "HEAD^{commit}")
    if head_res.returncode == 0 and head_res.stdout.strip().lower() == sha:
        pin_report = check_engine_pin(ROOT, ref=sha)
        if not pin_report.ok:
            raise ReleaseError("; ".join(pin_report.errors))

    require_gh_auth()
    release_api_expect(
        f"/repos/{source}/git/refs/heads/{target}",
        allowed=(200,),
        method="PATCH",
        body={"sha": sha, "force": False},
    )
    print(f"promoted {target} -> {sha[:12]}")
    return 0


def cmd_prepare(args: argparse.Namespace) -> int:
    """Unified release preparation: verify clean tree & engine pin, bump all 8 version sites + CHANGELOG."""
    import datetime as dt
    from scripts import bump_version

    parse_version(args.version)
    dirty = git("status", "--porcelain", check=True).stdout.strip()
    if dirty:
        raise ReleaseError("working tree is not clean; commit or stash changes before prepare")
    pin_report = check_engine_pin(ROOT, ref="HEAD")
    if not pin_report.ok:
        raise ReleaseError("; ".join(pin_report.errors))

    release_date = args.date or dt.date.today().isoformat()
    originals: dict[Path, bytes] = {}
    try:
        changes = bump_version.plan(ROOT, args.version, release_date, originals=originals)
        bump_version.apply_changes(ROOT, changes, originals)
    except bump_version.BumpError as exc:
        raise ReleaseError(str(exc)) from None

    sites = version_sites(ROOT)
    if any(v != args.version for v in sites.values()):
        raise ReleaseError(f"version sites disagree after bump: {sites}")
    if changelog_section(args.version, ROOT) is None:
        raise ReleaseError(f"CHANGELOG.md missing [{args.version}] section after bump")

    if args.commit:
        rel_paths = [p.relative_to(ROOT).as_posix() for p in changes]
        git("add", "--", *rel_paths, check=True)
        msg = f"chore(release): bump version to {args.version}\n\n판 올림 스크립트로 버전 8개 자리와 CHANGELOG를 {args.version}로 갱신한다.\n"
        res = subprocess.run(
            ["git", "commit", "-F", "-"],
            cwd=ROOT,
            input=msg,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode != 0:
            raise ReleaseError(f"git commit failed (exit {res.returncode})")
    print(f"prepared release v{args.version} ({len(changes)} files updated)")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Release guard and publishing for release.yml.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("guard")
    p = sub.add_parser("draft")
    p.add_argument("--dir", required=True)
    p = sub.add_parser("mac")
    p.add_argument("--dir", required=True, help="holds the signed and notarized zip and latest-mac.yml")
    sub.add_parser("publish")
    p = sub.add_parser("font-source")
    p.add_argument("--engine", default="", help="the baked engine layer, when the build ships the engine")
    p.add_argument("--out", required=True)
    p = sub.add_parser("runtime-source")
    p.add_argument("--out", required=True)
    p = sub.add_parser("check-engine-pin")
    p.add_argument("--ref", default="HEAD", help="git commit/ref to compare against desktop/engine.json (default: HEAD)")
    p.add_argument("--warn-only", action="store_true", help="emit warnings and exit 0 instead of failing on mismatch")
    p.add_argument("--json", action="store_true", help="print the check report as JSON")
    p = sub.add_parser("bundle-fonts")
    p.add_argument("--dist", required=True, help="the installed screen bundle (win-unpacked/resources/app/frontend/dist)")
    p = sub.add_parser("promote")
    p.add_argument("--to", required=True, choices=("stage", "deploy"), help="promotion branch target")
    p.add_argument("--sha", default="", help="optional 40-char commit SHA (default: origin/main or origin/stage/platform)")
    p = sub.add_parser("prepare")
    p.add_argument("version", help="next semver version X.Y.Z")
    p.add_argument("--date", default="", help="release date YYYY-MM-DD (default: today)")
    p.add_argument("--commit", action="store_true", help="commit the version bump automatically")
    args = ap.parse_args(argv)
    try:
        return {
            "guard": cmd_guard,
            "draft": cmd_draft,
            "mac": cmd_mac,
            "publish": cmd_publish,
            "font-source": cmd_font_source,
            "runtime-source": cmd_runtime_source,
            "check-engine-pin": cmd_check_engine_pin,
            "bundle-fonts": cmd_bundle_fonts,
            "promote": cmd_promote,
            "prepare": cmd_prepare,
        }[args.cmd](args)
    except ReleaseError as err:
        print(f"release.py: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
