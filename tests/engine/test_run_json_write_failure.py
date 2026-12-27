"""run.json 원자 쓰기가 실패해도 tmp 가 run 폴더에 남지 않고, 나머지 정리는 끝낸 뒤 오류를 올린다 (2차 감사 V2-S-10 의 러너 몫).

예전엔 `run.json.<pid>.<id>.tmp` 를 쓰고 `os.replace` 하다 실패하면(Windows 공유 위반 — 목록 조회가 run.json 을 읽는 몇 밀리초)
tmp 가 남았고, 예외가 그대로 올라가 스크래치·이벤트 파일·하트비트(live.json) 정리도 건너뛰었다.
"""
from __future__ import annotations

import asyncio

import pytest

from _m2_helpers import make_runner, node, team


def test_a_failed_run_json_write_leaves_no_tmp_and_still_cleans_up(tmp_path, monkeypatch):
    import os

    real_replace = os.replace

    def refuse(src, dst, *a, **k):
        if str(dst).endswith("run.json"):
            raise OSError(18, "Invalid cross-device link")    # 재시도하지 않는 실패(공유 위반은 헬퍼가 2초 다시 시도한다)
        return real_replace(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", refuse)
    r = make_runner(team([node("solo")], [], "solo"), tmp_path)
    with pytest.raises(OSError):
        asyncio.run(r.run())
    assert not list(r.run_dir.glob("*.tmp")), list(r.run_dir.iterdir())
    assert not (r.run_dir / "run.json").exists()
    assert not (r.run_dir / "live.json").exists(), "하트비트가 남아 끝난 run 이 도는 것으로 보인다"
    assert not r._scratch_root.exists()
    events = (r.run_dir / "events.ndjson").read_text(encoding="utf-8")
    assert '"run_error"' in events and "run.json could not be written" in events
    assert '"run_end"' in events
