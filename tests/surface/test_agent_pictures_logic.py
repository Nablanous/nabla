from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

STORE = REPO_ROOT / "frontend" / "src" / "lib" / "agentPictures.js"
REACT_STUB = "export const useSyncExternalStore = (_subscribe, getSnapshot) => getSnapshot()\n"

SCENARIO = r"""
const p = await import('./agentPictures.mjs')
const pen = { icon: 'pen', color: 'violet', head: 'egg' }
const photo = { image: 'data:image/webp;base64,AAAA' }
const roster = [{ id: 'a', harness_id: 'claude' }, { id: 'codex', harness_id: 'codex' }]
const faces = (ids) => ids.map(p.agentPicture)
const agents = (ids) => ids.map(p.picturedAgent)
const out = {}
p.publishAgentPictures({ a: pen, c: photo }, roster)
out.published = faces(['a', 'b', 'c', 'unknown'])
out.agents = agents(['a', 'codex', 'c'])
out.others = [p.otherFaces(), p.otherFaces(['a']), p.otherFaces(['a', 'c'])]
p.showAgentPicture('b', pen)
p.showAgentPicture('c', null)
out.shown = faces(['a', 'b', 'c'])
out.othersAfterPick = p.otherFaces(['a'])
out.agentsAfterPick = agents(['a'])
p.publishAgentPictures({ b: photo })
out.republished = faces(['a', 'b', 'c'])
out.agentsRepublished = agents(['a'])
p.publishAgentPictures(null)
out.emptied = faces(['b'])
out.othersEmptied = p.otherFaces()
console.log(JSON.stringify(out))
"""

PEN = {"icon": "pen", "color": "violet", "head": "egg"}
PHOTO = {"image": "data:image/webp;base64,AAAA"}


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    work = tmp_path_factory.mktemp("agent-pictures")
    source = STORE.read_text(encoding="utf-8")
    assert source.count("from 'react'") == 1, "agentPictures.js no longer imports react once - update the stub"
    source = source.replace("from 'react'", "from './react-stub.mjs'")
    unstubbed = [spec for spec in re.findall(r"""from\s+['"]([^'"]+)['"]""", source) if spec != "./react-stub.mjs"]
    assert not unstubbed, f"agentPictures.js imports {unstubbed}, which this test has no stub for"
    (work / "react-stub.mjs").write_text(REACT_STUB, encoding="utf-8")
    (work / "agentPictures.mjs").write_text(source, encoding="utf-8")
    runner = work / "scenario.mjs"
    runner.write_text(SCENARIO, encoding="utf-8")
    proc = subprocess.run([node, "scenario.mjs"], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


def test_the_server_list_decides_every_face(result):
    assert result["published"] == [PEN, None, PHOTO, None]
    assert result["republished"] == [None, PHOTO, None], "새 목록에 없는 사진이 남았다"
    assert result["emptied"] == [None]


def test_a_picked_face_shows_before_the_roster_is_read_again(result):
    assert result["shown"] == [PEN, PEN, None]


def test_the_harness_logo_reads_the_roster_that_came_with_the_faces(result):
    """얼굴 옆 하네스 로고는 id 만 아는 자리(대화 기록 · 받은 일)에서도 서야 한다(D769) - 목록과 함께 온 로스터의 문서를 준다."""
    assert result["agents"] == [{"id": "a", "harness_id": "claude"}, {"id": "codex", "harness_id": "codex"}, None]
    assert result["agentsAfterPick"] == [{"id": "a", "harness_id": "claude"}], "얼굴 하나를 고르는 동안 로스터를 잃었다"
    assert result["agentsRepublished"] == [None], "새 목록에 없는 로스터가 남았다"


def test_a_new_face_avoids_the_faces_of_the_others_only(result):
    """새 얼굴이 피할 얼굴들(`agentFaces.newFace`)에는 고치는 자신과 되돌린 얼굴(null)이 없다."""
    assert result["others"] == [[PEN, PHOTO], [PHOTO], []]
    assert result["othersAfterPick"] == [PEN]                       # b 만 남는다 - c 는 되돌렸고 a 는 자신이다
    assert result["othersEmptied"] == []
