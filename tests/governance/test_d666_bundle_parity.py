"""D666 의 지킨 글꼴 검사는 두 자리에서 돈다 - 스테이징의 포크 검사(`runtime/scripts/nabla/public-tree.ts` 의 `bundleKeptFindings`)와 후보 잡의
`scripts/release.py bundle-fonts`. 같은 묶음에는 같은 판정이어야 한다 - 한쪽만 지나가는 묶음이 있으면 그 검사 하나는 없는 셈이다.
같은 합성 묶음 · 같은 기록을 두 검사에 넣어, 막는 파일과 없다고 하는 기록 파일이 같은지 맞댄다(`.br` 로 싼 `LICENSE_LIBERATION` 을 포함한다).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _paths import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import release  # noqa: E402

PUBLIC_TREE = REPO_ROOT / "runtime" / "scripts" / "nabla" / "public-tree.ts"
PINNED = {"LiberationSans-Regular.ttf": b"gpl-regular", "LICENSE_LIBERATION": b"the licence text"}
OFL = b"ofl-regular"

PROBE = r"""
import fs from 'node:fs'
import { pathToFileURL } from 'node:url'
const [module, dist, recipe] = process.argv.slice(1)
const { bundleKeptFindings } = await import(pathToFileURL(module).href)
console.log(JSON.stringify(bundleKeptFindings(dist, JSON.parse(fs.readFileSync(recipe, 'utf8')).kept)))
"""


@pytest.fixture(scope="module")
def node():
    stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
    exe = shutil.which("node")
    if not exe:
        stop("node is required to run the fork's kept-file check")
    probe = subprocess.run([exe, "--input-type=module", "-e", f"await import({json.dumps(PUBLIC_TREE.as_uri())})"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if probe.returncode != 0:
        stop(f"this node cannot load the fork's TypeScript: {probe.stderr.strip()[:300]}")
    return exe


def _recipe(folder: Path) -> Path:
    item = {"id": release.LIBERATION_KEPT, "title": "fonts", "fontNames": ["Liberation*.ttf"],
            "files": [{"path": f"pdfjs/{name}", "size": len(body), "sha256": hashlib.sha256(body).hexdigest()} for name, body in PINNED.items()],
            "oflBytes": [hashlib.sha256(OFL).hexdigest()]}
    path = folder / "public-tree.json"
    path.write_text(json.dumps({"kept": [item]}), encoding="utf-8")
    return path


def _bundle(folder: Path, files: dict[str, bytes]) -> Path:
    for rel, body in {"index.html": b"<!doctype html>", **files}.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_bytes(body)
    return folder


def _verdict(findings: list[str], flagged: str) -> tuple[list[str], list[str]]:
    """(막은 묶음 파일, 그 바이트를 든 파일이 없는 기록 파일) - 두 검사의 문구는 달라도 이 둘은 같아야 한다."""
    return (sorted(m.group(1) for f in findings if (m := re.match(flagged, f))),
            sorted(m.group(1) for f in findings if (m := re.search(r"no file has the bytes of (\S+) \(", f))))


@pytest.fixture(scope="module")
def brotli():
    try:
        import brotli
    except ImportError as exc:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop(f"Brotli is required for the bundle parity check ({exc}). Install it with python -m pip install brotli.")
    return brotli


CASES = {
    "the licence stored as .br": ({"assets/LiberationSans-Regular-ab12.ttf": PINNED["LiberationSans-Regular.ttf"],
                                   "assets/LICENSE_LIBERATION-cd34.br": "licence"}, ([], [])),
    "an altered licence stored as .br": ({"assets/LiberationSans-Regular-ab12.ttf": PINNED["LiberationSans-Regular.ttf"],
                                          "assets/LICENSE_LIBERATION-cd34.br": b"the licence texT"}, ([], ["pdfjs/LICENSE_LIBERATION"])),
    "an altered font stored as .br beside an allowed OFL face": (
        {"assets/LiberationSans-Regular-ab12.ttf.br": b"gpl-regulaR", "assets/LiberationSans-Regular-ef56.ttf.br": OFL,
         "assets/LICENSE_LIBERATION-cd34": PINNED["LICENSE_LIBERATION"]},
        (["assets/LiberationSans-Regular-ab12.ttf"], ["pdfjs/LiberationSans-Regular.ttf"])),
    "everything kept, the font stored as .br": ({"assets/LiberationSans-Regular-ab12.ttf.br": "font",
                                                 "assets/LICENSE_LIBERATION-cd34": PINNED["LICENSE_LIBERATION"]}, ([], [])),
}


@pytest.mark.parametrize("case", list(CASES))
def test_the_fork_check_and_the_release_audit_give_one_verdict(brotli, node, tmp_path, case):
    files, expected = CASES[case]
    resolved = {}
    for rel, body in files.items():
        raw = PINNED["LICENSE_LIBERATION"] if body == "licence" else PINNED["LiberationSans-Regular.ttf"] if body == "font" else body
        resolved[rel] = brotli.compress(raw) if rel.endswith(".br") else raw
    dist = _bundle(tmp_path / "dist", resolved)
    recipe = _recipe(tmp_path)
    audit = release.bundle_font_findings(dist, required=True, recipe=recipe)
    done = subprocess.run([node, "--input-type=module", "-e", PROBE, str(PUBLIC_TREE), str(dist), str(recipe)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert done.returncode == 0, done.stderr
    fork = json.loads(done.stdout.strip().splitlines()[-1])
    assert _verdict(audit, r"^(\S+) is a ") == _verdict(fork, r"^\S+: (\S+) \(a ") == expected, (audit, fork)
