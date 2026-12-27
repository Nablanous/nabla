"""스크래치 모드(작업 폴더 없음)의 재작업 회차는 자기 앞 회차의 파일을 보고, 기록 복사는 캐시·사본을 뺀다 (E-17).

  - 예전엔 회차마다 새 빈 스크래치 폴더라 검증자가 "main.py 를 고쳐라" 해도 코더에게 그 파일이 없었다.
  - 스크래치 → `nodes/<slug>/` 기록 복사가 `artifacts` 만 빼서 node_modules·.venv·캐시·상류 사본이 회차마다 run 폴더로
    통째 복제됐다. 사용자 첨부는 남긴다 — 스크래치가 지워진 뒤 노드가 무엇을 보고 일했는지의 유일한 기록이다.
"""
from __future__ import annotations

import json
from pathlib import Path

from backend.executor.adapters.mock import MockAdapter

from _m2_helpers import edge, node, run, team

V = {"verdict": "pass|fail", "feedback": "str"}
F = json.dumps({"verdict": "fail", "feedback": "fix main.py"})


class Coder(MockAdapter):
    seen: list[list[str]] = []

    async def call(self, prompt, node_spec, ws, **kw):
        if node_spec["id"] == "coder":
            ws = Path(ws)
            type(self).seen.append(sorted(p.relative_to(ws).as_posix() for p in ws.rglob("*")
                                          if p.is_file() and "node_modules" not in p.parts))
            (ws / "artifacts").mkdir(exist_ok=True)
            (ws / "artifacts" / "main.py").write_text("print('v')\n", encoding="utf-8")
            (ws / "helper.py").write_text("x = 1\n", encoding="utf-8")
            nm = ws / "node_modules" / "leftpad"
            nm.mkdir(parents=True, exist_ok=True)
            (nm / "big.bin").write_bytes(b"\0" * 200_000)
            (ws / "__pycache__").mkdir(exist_ok=True)
            (ws / "__pycache__" / "m.cpython-312.pyc").write_bytes(b"\0" * 1000)
        return await super().call(prompt, node_spec, ws, **kw)


def _team():
    return team([node("coder", "code"), node("v", output_contract="structured_json", output_schema=dict(V))],
                [edge("coder", "v"), edge("v", "coder", condition="output.verdict != 'pass'", max_iterations=1)],
                "coder")


def test_the_rework_round_sees_its_own_previous_files(tmp_path):
    Coder.seen = []
    out, _ = run(_team(), tmp_path, factory=lambda e: Coder(e, scripted={"v": [F]}))
    assert Coder.seen[0] == []
    assert "helper.py" in Coder.seen[1] and "artifacts/main.py" in Coder.seen[1], Coder.seen[1]
    cwds = [e["cwd"] for e in out["node_executions"] if e["node"] == "coder"]
    assert len(set(cwds)) == 1, "회차마다 다른 스크래치 폴더를 썼다"


def test_the_record_copy_skips_caches_and_runner_copies(tmp_path):
    Coder.seen = []
    out, r = run(_team(), tmp_path, factory=lambda e: Coder(e, scripted={"v": [F]}))
    for rec in (Path(r.nodes_dir)).iterdir():
        assert not (rec / "node_modules").exists(), rec.name
        assert not (rec / "__pycache__").exists(), rec.name
        assert not (rec / "inputs").exists(), rec.name
    coder_recs = [p for p in Path(r.nodes_dir).iterdir() if p.name.endswith("_coder")]
    assert all((p / "helper.py").exists() for p in coder_recs), "에이전트가 만든 일반 파일은 기록에 남아야 한다"
